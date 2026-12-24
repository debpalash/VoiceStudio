"""IndexTTS 2.5/2 sidecar entry point (Phase 2 Plan 02-03).

Runs inside ``engines/indextts/.venv`` (or the user's existing
``${OMNIVOICE_INDEXTTS_DIR}/.venv``) with ``transformers<5``, isolated
from the VoiceStudio parent process which pins ``transformers>=5.3``.
Closes issue #42 — the canonical ``OffloadedCache`` ImportError that
results from running both libraries inside one Python interpreter.

This script is stdlib-only at import time. It imports the indextts
library lazily on the first synthesize op so the sidecar can emit a
``ready`` frame within the parent's 30 s spawn handshake even when the
model itself takes ~20 s cold-load (RESEARCH.md Pitfall 8). Any import
failure surfaces as an ``error`` frame with full traceback before the
sidecar exits 1 — the parent's stderr drain + the operator's logs will
also have the underlying ImportError text.

Wire protocol — length-prefixed JSON over stdin/stdout, byte-identical
to ``backend/services/subprocess_backend.py``::

    [ 4-byte big-endian uint32 length ][ N bytes UTF-8 JSON ]

Op flow expected by the parent:

    1. Sidecar -> parent: {"op": "ready", "engine": "indextts2",
                           "sample_rate": 24000}
       (Model NOT yet loaded — that happens on the first synthesize op
       per Pitfall 8. The ready frame is just the handshake.)

    2. Optional: parent -> sidecar: {"op": "ping"} ->
                   sidecar -> parent: {"op": "pong"}

    3. Parent -> sidecar: {"op": "synthesize", "text": "...",
                            "ref_audio": "/path/to/spk.wav",
                            "emo_vector": [..], "emo_audio": "...",
                            "emo_text": "...", "emo_alpha": 1.0,
                            "use_random": false, "duration": 3.4}
       Sidecar emits one or more {"op": "progress",
                                  "stage": "loading_model",
                                  "percent": N} frames during the cold
       model construction, then:
                   sidecar -> parent: {"op": "audio",
                                       "audio_pcm_b64": "<base64 int16>",
                                       "sample_rate": 24000,
                                       "n_samples": N}

    4. Parent -> sidecar: {"op": "shutdown"} -> exit 0
    5. Unknown op -> {"op": "error", "stage": "dispatch",
                      "message": "unknown op: <op>"} and continue.

Restrictions:

  * NO imports from ``backend.services``, ``backend.engines`` (other
    than this package), or any VoiceStudio parent code. The sidecar runs
    under a venv where those modules may not resolve.
  * NO logging of ``os.environ`` contents or env-var values. Defense in
    depth against accidental token-bytes-on-stderr (T-02-08); the
    parent's stderr drainer additionally pipes everything through the
    Phase 1 ``HFTokenRedactor`` filter.
  * Single-frame DoS cap matches the parent's ``MAX_FRAME_BYTES`` so a
    malformed inbound frame surfaces as a clean IOError instead of an
    OOM.
"""
from __future__ import annotations

import base64
import contextlib
import json
import math
import ntpath
import os
import struct
import subprocess
import sys
import tempfile
import threading
import traceback


# Mirrors backend/services/subprocess_backend.py::MAX_FRAME_BYTES.
MAX_FRAME_BYTES = 64 * 1024 * 1024


def _measure_vram_mb() -> float:
    """This sidecar's own GPU memory in MB, for the loaded-models panel
    (MM2-08). The parent can't see a child's VRAM, so we self-report it in the
    pong. Degrades to 0 on CPU / when torch isn't loaded yet — never raises."""
    try:
        # A ping must stay cheap: importing torch here can take a long time on a cold
        # start (#2837). Until the model has loaded, nothing is allocated.
        torch = sys.modules.get("torch")
        if torch is None:
            return 0.0
        if torch.cuda.is_available():
            return round(torch.cuda.memory_allocated() / (1024 ** 2), 1)
        mps = getattr(torch.backends, "mps", None)
        if mps is not None and mps.is_available():
            drv = getattr(torch.mps, "driver_allocated_memory", None)
            if drv:
                return round(drv() / (1024 ** 2), 1)
    except Exception:
        pass
    return 0.0

# Sample rate IndexTTS-2 emits natively. Advertised in the ready frame so
# the parent doesn't have to import IndexTTS just to learn the rate.
INDEXTTS_SAMPLE_RATE = 24000

# Allowlist of kwargs we forward to ``IndexTTS2.infer``. Mirrors the old
# in-process ``IndexTTS2Backend.generate`` body at
# ``backend/services/tts_backend.py::IndexTTS2Backend.generate`` so the
# emotion / duration / random kwargs survive the migration verbatim.
# Anything not in this set is silently dropped before the call.
EMOTION_KWARGS_ALLOWLIST = frozenset({
    "emo_vector",       # list[float] len=8
    "emo_audio_prompt", # path to emotion ref wav
    "emo_alpha",        # float, emotion blend strength
    "emo_text",         # str, natural-language emotion
    "use_emo_text",     # bool — set by parent when emo_text supplied
    "use_random",       # bool
    "target_tokens",    # int — duration control
    "duration_factor",  # float — IndexTTS 2.5 duration scaling
    "lang",             # IndexTTS 2.5 language token
})


# ── wire protocol ─────────────────────────────────────────────────────────


#: Seconds between keep-alive progress frames during a long blocking call.
_HEARTBEAT_S = 5.0

#: Serializes _send across threads (the heartbeat below + the main loop) so
#: concurrent length+body writes can't interleave and corrupt the framing.
_send_lock = threading.Lock()


def _send(stream, obj: dict) -> None:
    body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    with _send_lock:
        stream.write(struct.pack("!I", len(body)))
        stream.write(body)
        stream.flush()


@contextlib.contextmanager
def _heartbeat(stdout, stage: str):
    """Emit a progress frame every ~5s for the duration of the block.

    IndexTTS spends the whole of a cold load and the whole of ``infer()``
    inside one blocking upstream call, saying nothing on the wire. The parent
    reads that silence two ways, and BOTH kill a perfectly healthy synthesis
    of a long passage (#1611):

      * ``SubprocessBackend.generate`` re-arms its recv watchdog on every
        frame, so with no frames it hard-kills the sidecar at recv_timeout_s;
      * each frame also reports activity to the GPU pool's execution clock
        (#1367), so with no frames the outer generate budget expires and
        blames the hardware.

    Raising the deadline alone therefore does not fix long-text generation —
    the sidecar has to prove it is alive. Percent climbs 1..99 because the
    upstream call exposes no real progress; it is a liveness signal, not a
    measurement.
    """
    stop = threading.Event()

    def _beat() -> None:
        pct = 1
        while not stop.wait(_HEARTBEAT_S):
            pct = min(pct + 1, 99)
            try:
                _send(stdout, {"op": "progress", "stage": stage, "percent": pct})
            except Exception:
                return  # pipe gone — the main loop will surface it
    hb = threading.Thread(target=_beat, name=f"indextts-{stage}-heartbeat", daemon=True)
    hb.start()
    try:
        yield
    finally:
        stop.set()
        hb.join(timeout=_HEARTBEAT_S + 1)


def _recv(stream):
    header = stream.read(4)
    if len(header) < 4:
        return None  # EOF
    (n,) = struct.unpack("!I", header)
    if n > MAX_FRAME_BYTES:
        raise IOError(f"frame too large: {n}")
    body = bytearray()
    while len(body) < n:
        chunk = stream.read(n - len(body))
        if not chunk:
            raise IOError("short read")
        body.extend(chunk)
    return json.loads(bytes(body).decode("utf-8"))


# ── model loading (lazy, on first synthesize) ─────────────────────────────


# Module-level singleton — populated on the first synthesize op and reused
# for every subsequent request in this sidecar's lifetime.
_model = None
_model_version = None
#: Identity of the files the loaded model came from; {} when unproven.
_LOADED_PROOF: dict = {}


#: Child-process bf16 probe budget: one torch import plus one GEMM. The
#: fault this guards against is instant; the timeout only has to outlast a
#: cold first import on a heavily loaded host.
_BF16_PROBE_TIMEOUT_S = 120

#: The probe runs after the 50% frame and BEFORE ``_heartbeat``'s first beat
#: (the beat thread waits one full period before its first send), so a probe
#: longer than the parent's silence deadline would have the parent's recv
#: watchdog kill a healthy sidecar mid-probe — the closed-pipe death #2372
#: exists to prevent. This mirrors IndexTTS2Backend.recv_timeout_s's env
#: contract exactly (default 900 s, unparseable/non-finite → 900 s, floor
#: 30 s); the sidecar cannot import the parent's engine module, so
#: tests/test_indextts_bf16_rocm_2372.py pins the two together.
_PARENT_RECV_ENV = "OMNIVOICE_INDEXTTS_RECV_TIMEOUT_S"
_PARENT_RECV_DEFAULT_S = 900.0
_PARENT_RECV_FLOOR_S = 30.0
#: Probe end → the first frame the parent sees after it: the remaining
#: kwargs work plus one full heartbeat period before the beat thread's
#: first send, plus slack.
_PROBE_DEADLINE_MARGIN_S = _HEARTBEAT_S + 5.0


def _parent_recv_deadline_s() -> float:
    """The silence deadline the parent applies to this sidecar (#1611)."""
    try:
        v = float(os.environ.get(_PARENT_RECV_ENV, "900"))
    except (ValueError, TypeError):
        return _PARENT_RECV_DEFAULT_S
    if not math.isfinite(v):
        return _PARENT_RECV_DEFAULT_S
    return max(_PARENT_RECV_FLOOR_S, v)


def _bf16_probe_timeout_s() -> float:
    """The child's budget: never the fixed cap, never the parent deadline.

    A short deadline only shrinks the budget, which makes a slow probe time
    out — the safe direction: TimeoutExpired → fp32, not a killed sidecar.
    """
    return max(
        1.0,
        min(_BF16_PROBE_TIMEOUT_S, _parent_recv_deadline_s() - _PROBE_DEADLINE_MARGIN_S),
    )

#: A minimal bfloat16 GEMM — exactly the operation rocBLAS/Tensile dies on
#: when it loads its bf16 kernel library (gfx1030, #2372). Runs as
#: ``python -c`` inside this same venv, so it sees the same torch and GPU.
_BF16_PROBE_CODE = (
    "import torch\n"
    "x = torch.randn(64, 64, device='cuda', dtype=torch.bfloat16)\n"
    # .sum().item() synchronizes, so a deferred fault still lands in the child.
    "torch.matmul(x, x).sum().item()\n"
)


def _bf16_probe() -> bool:
    """True when one tiny bf16 GEMM survives in a child process.

    ``torch.cuda.is_bf16_supported()`` claims True on ROCm parts whose
    rocBLAS then segfaults on the first bfloat16 GEMM (gfx1030 / RDNA2,
    #2372) — below Python, so the whole sidecar died with ``closed pipe
    mid-generate`` on every synthesis. Running the probe in a child converts
    that crash into a non-zero exit we can fall back from.
    """
    try:
        proc = subprocess.run(
            [sys.executable, "-c", _BF16_PROBE_CODE],
            capture_output=True,
            # Never outlast the parent's silence deadline: the heartbeat that
            # re-arms the watchdog only starts after this returns (#2424 review).
            timeout=_bf16_probe_timeout_s(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def _rocm_rdna2(torch):
    """RDNA 2 bf16 GEMM can crash rocBLAS even when Torch claims support (#2372)."""
    if not getattr(getattr(torch, "version", None), "hip", None):
        return False
    try:
        return str(torch.cuda.get_device_properties(0).gcnArchName).lower().startswith("gfx103")
    except Exception:  # noqa: BLE001 - unknown ROCm architecture uses safe precision
        return True


def _torch_bf16_supported() -> bool:
    """Return whether this sidecar can safely enable IndexTTS 2.5 BF16."""
    try:
        import torch

        supported = getattr(torch.cuda, "is_bf16_supported", None)
        if not (torch.cuda.is_available() and supported and supported()):
            return False
        if getattr(torch.version, "hip", None):
            if _rocm_rdna2(torch):
                return False
            # ROCm: the claim is necessary but not sufficient — verify it in
            # a child so a Tensile segfault fails only the probe (#2372) and
            # the model falls back to fp32 (the verified workaround was
            # OMNIVOICE_INDEXTTS_FP16=0).
            return _bf16_probe()
        return True
    except Exception:
        return False


#: Model-config filenames to look for, most-preferred first, per version.
#: IndexTeam/IndexTTS-2.5 ships ``config.yaml``; VoiceStudio used to demand
#: ``config_v2_5.yaml``, a name that exists in no upstream revision, so the
#: install failed until the user hand-renamed the file (#1611). Both names are
#: accepted now — the hand-renamed installs must keep working untouched — and
#: the renamed one wins, because a user who created it did so deliberately.
_CFG_NAMES = {
    "2.5": ("config_v2_5.yaml", "config.yaml"),
    "2": ("config.yaml",),
}


def _resolve_cfg_path(model_dir: str, *, version: str) -> str:
    """First accepted config that exists in ``model_dir``.

    Falls back to the last candidate when none exist, so the failure surfaces
    as upstream's own "no such file" naming a real expected path rather than
    a name no upstream release has ever shipped.
    """
    names = _CFG_NAMES.get(version, _CFG_NAMES["2"])
    for name in names:
        candidate = os.path.join(model_dir, name)
        if os.path.isfile(candidate):
            return candidate
    return os.path.join(model_dir, names[-1])


@contextlib.contextmanager
def _local_checkpoint_config(cfg_path: str, model_dir: str):
    """Repair foreign training paths in memory, never in installed assets."""
    from omegaconf import OmegaConf  # already required by upstream IndexTTS

    config = OmegaConf.load(cfg_path)
    changed = False
    for key, filename in (("gpt_checkpoint", "gpt.pth"), ("s2mel_checkpoint", "s2mel.pth")):
        value = config.get(key)
        # Recognize both Windows and POSIX paths on every host. Valid custom
        # paths (including relative ones) keep their existing meaning.
        if (
            isinstance(value, str)
            and (os.path.isabs(value) or ntpath.isabs(value))
            and not os.path.isfile(os.path.join(model_dir, value))
            and os.path.isfile(os.path.join(model_dir, filename))
        ):
            config[key] = filename
            changed = True
    if not changed:
        yield cfg_path
        return

    # Close before upstream reopens it: Windows does not allow reopening an
    # open NamedTemporaryFile. Keep it alive for the whole constructor.
    with tempfile.NamedTemporaryFile(suffix=".yaml", mode="w", encoding="utf-8", delete=False) as tmp:
        temporary = tmp.name
    try:
        OmegaConf.save(config, temporary, resolve=False)
        yield temporary
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)


def _model_init_kwargs(
    repo_dir: str, *, version: str, reduced_precision: bool,
) -> dict:
    """Build version-specific constructor arguments for IndexTTS 2.5 or 2."""
    model_dir = os.path.join(repo_dir, "checkpoints")
    kwargs = {
        "cfg_path": _resolve_cfg_path(model_dir, version=version),
        "model_dir": model_dir,
        "use_cuda_kernel": False,
        "use_deepspeed": False,
    }
    if version == "2.5":
        kwargs.update(
            use_bf16=reduced_precision and _torch_bf16_supported(),
            use_qwen_emo=True,
        )
    else:
        kwargs["use_fp16"] = reduced_precision
    return kwargs


def _model_proof(folder: str) -> dict:
    """Which model files are on disk now, or {} when that cannot be proven.

    Uses the app's own fingerprint code, a standard-library file loaded by path:
    this process runs in the engine's environment and imports nothing from the app.
    """
    try:
        from importlib.util import module_from_spec, spec_from_file_location  # noqa: PLC0415

        backend = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        spec = spec_from_file_location(
            "_voicestudio_model_fingerprint", os.path.join(backend, "core", "model_fingerprint.py"))
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.model_proof(folder)
    except Exception:  # noqa: BLE001 - optional proof; speech works without it
        return {}


#: Config entries upstream joins to the model folder; an absolute one escapes it.
_CFG_FILE_KEYS = (
    "gpt_checkpoint", "s2mel_checkpoint", "w2v_stat", "emo_matrix", "spk_matrix", "qwen_emo_path",
)
#: Helper models IndexTTS 2.5 keeps in its own folder. An older checkout reads
#: them from the shared download cache instead, which the folder cannot prove.
_HELPER_MODELS = ("w2v-bert-2.0", "campplus_cn_common.bin", "bigvgan")


def _checkpoint_proof(cfg_path: str, model_dir: str, version: "str | None") -> dict:
    """Proof of every file the load reads, or {} when one may lie elsewhere."""
    if version != "2.5" or not all(
        os.path.exists(os.path.join(model_dir, "hf_cache", name)) for name in _HELPER_MODELS
    ):
        return {}
    try:
        from omegaconf import OmegaConf

        config = OmegaConf.load(cfg_path)
        root = os.path.abspath(model_dir)
        for key in _CFG_FILE_KEYS:
            value = config.get(key)
            if value and os.path.commonpath((root, os.path.abspath(os.path.join(root, value)))) != root:
                return {}
    except Exception:  # an unreadable config proves nothing; the load reports it
        return {}
    return _model_proof(model_dir)


def _load_model(stdout) -> object:
    """Cold-construct IndexTTS2 from OMNIVOICE_INDEXTTS_DIR/checkpoints/.

    Emits ``progress`` frames at 0/50/100% so the parent can surface the
    20+ second model-load latency in the Compat Matrix UI (T-02-10). On
    failure raises — the caller emits an ``error`` frame for the
    in-flight synthesize op and continues the dispatch loop (the next
    request retries the load).
    """
    global _model, _model_version, _LOADED_PROOF
    if _model is not None:
        return _model

    _send(stdout, {"op": "progress", "stage": "loading_model", "percent": 0})

    # Imported lazily so a missing dep doesn't block the ready handshake.
    # A user-managed IndexTTS-2 checkout remains supported; app-managed
    # installs use the reviewed 2.5 branch and take this first path.
    try:
        from indextts.infer_v2_5 import IndexTTS2  # type: ignore[import-not-found]
        _model_version = "2.5"
    except ModuleNotFoundError as exc:
        if exc.name != "indextts.infer_v2_5":
            raise
        from indextts.infer_v2 import IndexTTS2  # type: ignore[import-not-found,no-redef]
        _model_version = "2"

    _send(stdout, {"op": "progress", "stage": "loading_model", "percent": 50})

    repo_dir = os.environ.get("OMNIVOICE_INDEXTTS_DIR", ".")
    reduced_precision = os.environ.get("OMNIVOICE_INDEXTTS_FP16", "1") == "1"
    model_kw = _model_init_kwargs(
        repo_dir, version=_model_version, reduced_precision=reduced_precision,
    )
    with _heartbeat(stdout, "loading_model"):
        with _local_checkpoint_config(model_kw["cfg_path"], model_kw["model_dir"]) as cfg_path:
            before = _checkpoint_proof(cfg_path, model_kw["model_dir"], _model_version)
            _model = IndexTTS2(**{**model_kw, "cfg_path": cfg_path})
            # Files that changed while they were being read prove nothing.
            after = _checkpoint_proof(cfg_path, model_kw["model_dir"], _model_version)
            _LOADED_PROOF = before if before == after else {}

    _send(stdout, {"op": "progress", "stage": "loading_model", "percent": 100})
    return _model


def _wav_to_pcm_b64(wav_path: str) -> tuple[str, int, int]:
    """Read a WAV file, downmix to mono, return base64 int16 PCM.

    Returns (b64_pcm, sample_rate, n_samples). Uses torchaudio because
    the sidecar's venv already has torch as a dep of indextts — no extra
    install cost.
    """
    import numpy as np
    import torchaudio  # type: ignore[import-not-found]

    try:
        wav, sr = torchaudio.load(wav_path)
    except (ImportError, RuntimeError) as exc:
        if isinstance(exc, RuntimeError) and "could not load libtorchcodec" not in str(exc).lower():
            raise
        # Sidecars cannot import parent services; keep decoding self-contained.
        import soundfile as sf
        import torch

        samples, sr = sf.read(wav_path, dtype="float32", always_2d=True)
        wav = torch.from_numpy(samples.T.copy())
    # Downmix multi-channel to mono.
    if wav.ndim == 2 and wav.shape[0] > 1:
        wav = wav.mean(dim=0, keepdim=True)
    if wav.ndim == 1:
        wav = wav.unsqueeze(0)

    # Resample to IndexTTS's advertised rate if the model emitted something
    # different (it shouldn't, but defensive — the parent caches our
    # advertised sample_rate from the ready frame and decodes accordingly).
    if int(sr) != INDEXTTS_SAMPLE_RATE:
        wav = torchaudio.functional.resample(wav, sr, INDEXTTS_SAMPLE_RATE)
        sr = INDEXTTS_SAMPLE_RATE

    arr = wav.squeeze(0).cpu().numpy()
    arr = np.clip(arr, -1.0, 1.0)
    pcm = (arr * 32767.0).astype(np.int16).tobytes()
    return base64.b64encode(pcm).decode("ascii"), int(sr), int(arr.shape[0])


def _handle_synthesize(msg: dict, stdout) -> None:
    """Dispatch one synthesize request. Emits the audio frame or raises."""
    text = msg.get("text")
    if not text:
        raise ValueError("synthesize: missing 'text' field")
    ref_audio = msg.get("ref_audio")
    if not ref_audio:
        raise ValueError(
            "synthesize: IndexTTS2 requires a 'ref_audio' path for voice cloning"
        )

    model = _load_model(stdout)

    # Build infer_kwargs by filtering through the allowlist. The parent
    # has already done any vector-vs-audio-vs-text emotion priority
    # arbitration; we just forward whichever keys it sent.
    infer_kw = _build_infer_kwargs(msg, ref_audio, is_v25=_model_version == "2.5")
    if msg.get("seed") is not None:
        # The parent's RNG state does not cross the process boundary. Seed
        # after model loading so initialization cannot consume this request's RNG.
        import random

        import numpy as np
        import torch

        seed = int(msg["seed"])
        random.seed(seed)
        np.random.seed(seed % 2**32)
        torch.manual_seed(seed)

    # IndexTTS2.infer() writes to a file; we route through tempfile so
    # cleanup is automatic on success and on exit.
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp_path = tmp.name
    try:
        infer_kw["output_path"] = tmp_path
        # A long passage keeps infer() busy for minutes with nothing on the
        # wire; without this the parent kills the sidecar mid-synthesis (#1611).
        with _heartbeat(stdout, "synthesizing"):
            model.infer(**infer_kw)
        pcm_b64, sr, n_samples = _wav_to_pcm_b64(tmp_path)
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            # T-02-11 — failure to unlink is logged-as-debug at most; the
            # OS will reap the temp file at process exit. Never break the
            # response on a cleanup error.
            pass

    _send(stdout, {
        "op": "audio",
        "audio_pcm_b64": pcm_b64,
        "sample_rate": sr,
        "n_samples": n_samples,
        "model_proof": _LOADED_PROOF,
    })


def _build_infer_kwargs(msg: dict, ref_audio: str, *, is_v25: bool) -> dict:
    """Translate the stable VoiceStudio wire payload to either upstream API."""
    infer_kw: dict = {
        "spk_audio_prompt": ref_audio,
        "text": msg.get("text"),
        "verbose": False,
    }
    for k, v in msg.items():
        if k in EMOTION_KWARGS_ALLOWLIST and v is not None:
            infer_kw[k] = v
    if is_v25:
        # 2.5 requires language and replaced exact AR target_tokens with an
        # S2M duration factor. Dubbing's fit stage remains the exact timeline
        # authority, so an obsolete target_tokens kwarg must not leak into the
        # upstream transformers generate call.
        infer_kw.pop("target_tokens", None)
        infer_kw["lang"] = str(infer_kw.get("lang") or "en").lower()
    else:
        infer_kw.pop("lang", None)
        infer_kw.pop("duration_factor", None)
    return infer_kw


# ── main loop ─────────────────────────────────────────────────────────────


def main() -> int:
    stdin = sys.stdin.buffer
    # Frames go down a PRIVATE fd, and fd 1 is pointed at stderr (#1428).
    #
    # This sidecar's protocol is length-prefixed binary on stdout, but it is
    # not the only thing writing there: the libraries it loads print freely to
    # fd 1 — wetextprocessing's FST logs, tqdm bars, native prints from torch
    # and ONNX runtime. Those bytes interleave with frames, and the parent
    # then reads four bytes of log text as a length prefix, which is how a
    # generation dies with `OSError: frame too large: 1044258881` (that number
    # is ASCII). Worse, it desyncs the stream, so every later request on the
    # same sidecar reads stale bytes and no retry can recover.
    #
    # Duplicating fd 1 first keeps a clean channel only this module can write
    # to; redirecting fd 1 to fd 2 sends the library noise to stderr, which
    # the parent already drains into its own log (through the HF-token
    # redactor). Nothing is lost and the frame stream cannot be corrupted.
    _frame_fd = os.dup(1)
    os.dup2(2, 1)
    stdout = os.fdopen(_frame_fd, "wb")

    # The ready handshake fires BEFORE any heavy import. SubprocessBackend's
    # SPAWN_READY_TIMEOUT_S is 30 s; we comfortably make that even on a
    # cold filesystem because nothing above this line touches indextts.
    _send(stdout, {
        "op": "ready",
        "engine": "indextts2",
        "sample_rate": INDEXTTS_SAMPLE_RATE,
    })

    while True:
        try:
            msg = _recv(stdin)
        except Exception as exc:
            # Wire-level failure — we can't trust further reads. Surface
            # the error frame, then exit 1 so the parent respawns next time.
            _send(stdout, {
                "op": "error",
                "stage": "recv",
                "message": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(),
            })
            return 1
        if msg is None:
            # Clean EOF — parent closed stdin (shutdown path bypassed
            # because the shutdown op already triggered our return).
            return 0

        op = msg.get("op") if isinstance(msg, dict) else None
        try:
            if op == "ping":
                _send(stdout, {"op": "pong", "vram_mb": _measure_vram_mb()})
            elif op == "synthesize":
                _handle_synthesize(msg, stdout)
            elif op == "shutdown":
                return 0
            else:
                _send(stdout, {
                    "op": "error",
                    "stage": "dispatch",
                    "message": f"unknown op: {op!r}",
                })
        except Exception as exc:
            # Per-op failure is recoverable — emit the error frame and
            # stay alive so the parent can retry without paying the
            # ~20 s respawn cost.
            _send(stdout, {
                "op": "error",
                "stage": op or "unknown",
                "message": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(),
            })


if __name__ == "__main__":
    sys.exit(main())
