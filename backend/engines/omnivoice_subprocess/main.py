"""omnivoice-subprocess sidecar entry point (#730/#1190).

Runs the resident OmniVoice TTS model in a child process under the parent's own
interpreter (same pins), so a wedged generate can be hard-killed by the parent
to reclaim VRAM/device, the thing the in-process ``ThreadPoolExecutor`` worker
structurally cannot do.

Wire protocol: length-prefixed JSON over stdin/stdout, byte-identical to
``services/subprocess_backend.py`` and ``engines/dots_tts/main.py``::

    [ 4-byte big-endian uint32 length ][ N bytes UTF-8 JSON ]

Op flow:
    1. sidecar -> parent: {"op":"ready","engine":"omnivoice-subprocess",
                            "sample_rate":24000}
    2. parent -> sidecar: {"op":"ping"} -> {"op":"pong","vram_mb":N}
       parent -> sidecar: {"op":"load"} -> {"op":"progress",...} then the same pong
    3. parent -> sidecar: {"op":"synthesize","text":"...",
                            "ref_audio":"/path","ref_text":"...",
                            "language":"...","num_step":16,
                            "guidance_scale":2.0,"speed":1.0,...}
       -> {"op":"progress",...} (cold load) then
       -> {"op":"audio","audio_pcm_b64":"...","sample_rate":24000,
           "n_samples":N,"model_proof":{"folder":"...","digest":"..."}}
    4. parent -> sidecar: {"op":"shutdown"} -> exit 0

Stdlib-only at import time; torch + the OmniVoice model are imported lazily on
the first synthesize so the ``ready`` frame fits the parent's 30s spawn
handshake even on a cold filesystem.
"""
from __future__ import annotations

import base64
import contextlib
import json
import logging
import os
import struct
import sys
import threading
import traceback

# Mirrors backend/services/subprocess_backend.py::MAX_FRAME_BYTES (T-02-01).
MAX_FRAME_BYTES = 64 * 1024 * 1024

#: OmniVoice's canonical output rate. The real value is re-read from the loaded
#: model on each generate.
OMNIVOICE_SAMPLE_RATE = 24000

#: kwargs model.generate accepts. The parent forwards JSON-safe kwargs from
#: backend.generate(); allowlist the known surface so an unexpected key never
#: reaches model.generate (it has an explicit signature and TypeErrors on
#: unknown kwargs). cache_ref is a parent-side cache marker, not a model param.
_GEN_KW_ALLOWLIST = (
    "language", "instruct", "duration", "num_step", "guidance_scale",
    "speed", "denoise", "postprocess_output", "preprocess_prompt",
    "t_shift", "layer_penalty_factor", "position_temperature",
    "class_temperature", "audio_chunk_duration", "audio_chunk_threshold",
)

_model = None
#: Identity of the files the loaded model came from; {} when unproven.
_loaded_proof: dict = {}
_SEND_LOCK = threading.Lock()
# Orders progress snapshots with their transmission: a heartbeat must not read
# a percent, pause, and send it after a newer value (100 included) went out.
_PROGRESS_LOCK = threading.Lock()
_LOAD_HEARTBEAT_S = 5.0


@contextlib.contextmanager
def _heartbeating(stdout, stage: str, progress: dict | None = None):
    """Send {"op":"progress"} every few seconds while the body runs.

    The parent re-arms its recv watchdog on every frame, so slow-but-alive work
    (imports on a cold disk, reference transcription, a long synthesis) is not
    killed as a silent wedge (#4228). Stage "loading_model" also counts as
    cold-load evidence for the parent's GPU-pool clock; "generating" does not.
    """
    stop = threading.Event()

    def beat() -> None:
        while not stop.wait(_LOAD_HEARTBEAT_S):
            with _PROGRESS_LOCK:
                _send(stdout, {
                    "op": "progress",
                    "stage": stage,
                    "percent": (progress or {}).get("percent", 0),
                })

    thread = threading.Thread(target=beat, name=f"omnivoice-{stage}-heartbeat", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


# ── wire protocol ─────────────────────────────────────────────────────────


def _send(stream, obj: dict) -> None:
    body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    # Progress callbacks and the cold-load heartbeat can write from different
    # threads. Keep each frame atomic or their header/body pairs can interleave.
    with _SEND_LOCK:
        stream.write(struct.pack("!I", len(body)))
        stream.write(body)
        stream.flush()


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


def _measure_vram_mb() -> float:
    """This sidecar's own GPU memory in MB. 0 on CPU. Never raises."""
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
            return round(torch.mps.driver_allocated_memory() / (1024 ** 2), 1)
    except Exception:
        pass
    return 0.0


# Share of Metal's recommended memory that may be held outside tensors before the
# parent is asked for a fresh process. The weights need about 3 GB on top.
_MPS_RESTART_FRACTION = 1 / 3


def _mps_restart_fraction() -> float:
    raw = os.environ.get("OMNIVOICE_MPS_RESTART_FRACTION", "").strip()
    try:
        value = float(raw) if raw else _MPS_RESTART_FRACTION
    except ValueError:
        return _MPS_RESTART_FRACTION
    return value if 0 <= value < float("inf") else _MPS_RESTART_FRACTION


def _mps_memory_to_reclaim() -> dict | None:
    """``{"held_mb", "limit_mb"}`` once this process should be replaced, else None.

    Before torch 2.13, MPS keeps a compiled graph for every input shape and
    ``empty_cache()`` does not release them (pytorch/pytorch#181213). Long
    narration brings a new shape with nearly every passage, so only ending the
    process gives the memory back (#5120). Never raises; None off MPS.
    """
    try:
        torch = sys.modules.get("torch")
        backend = getattr(getattr(torch, "backends", None), "mps", None)
        if backend is None or not backend.is_available():
            return None
        fraction = _mps_restart_fraction()
        limit = fraction * torch.mps.recommended_max_memory()
        if limit <= 0:
            return None

        def held() -> int:
            return torch.mps.driver_allocated_memory() - torch.mps.current_allocated_memory()

        if held() <= limit:
            return None
        # Freed buffers kept for reuse count as driver memory too. Return them
        # first, so only memory that cannot be released asks for a restart.
        torch.mps.empty_cache()
        over = held()
        if over <= limit:
            return None
        return {"held_mb": round(over / 1024 ** 2), "limit_mb": round(limit / 1024 ** 2)}
    except Exception:  # noqa: BLE001 - bookkeeping must never fail a synthesis
        return None


# ── model loading (lazy, on first synthesize) ─────────────────────────────


def _ensure_backend_on_path() -> None:
    """The sidecar is launched as ``<python> main.py``, so sys.path[0] is this
    script's directory, not ``backend/``. Add ``backend/`` so ``services`` is
    importable, letting us reuse the parent's load primitives verbatim."""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if root and root not in sys.path:
        sys.path.insert(0, root)


def _prefetch_weights(checkpoint: str, stop: threading.Event) -> None:
    """Read the installed checkpoint's weight files so the kernel caches them.

    The ~8 s of torch/transformers imports leave the disk idle, and on a cold
    cache the 3 GB of weights are read serially right after. Reading them
    during the imports overlaps the two. Installed files only; never downloads,
    never raises, and stops as soon as the real load starts.
    """
    try:
        if os.path.isdir(checkpoint):
            root = checkpoint
        else:
            from huggingface_hub import snapshot_download  # noqa: PLC0415

            from services.omnivoice_checkpoint import omnivoice_pin_kwargs  # noqa: PLC0415

            # None only for an uncurated custom repo; installed files only.
            revision = omnivoice_pin_kwargs(checkpoint).get("revision")
            root = snapshot_download(checkpoint, revision=revision, local_files_only=True)
        for folder, _dirs, names in os.walk(root):
            for name in sorted(names):
                if not name.endswith(".safetensors"):
                    continue
                with open(os.path.join(folder, name), "rb", buffering=0) as handle:
                    while not stop.is_set() and handle.read(8 * 1024 * 1024):
                        pass
            if stop.is_set():
                return
    except Exception:  # noqa: BLE001 - a warm-up hint must never fail a synthesis
        return


@contextlib.contextmanager
def _skip_unused_heavy_imports():
    """Keep transformers from importing sklearn and torchvision.

    transformers imports sklearn (an assisted-decoding helper) and torchvision
    (image utils) whenever they are installed. Speech synthesis uses neither,
    and together they cost ~2 s of every cold start. They are blocked only for
    the omnivoice import, then unblocked, so later code can still import them.

    transformers decides once per process whether each optional package is
    installed and caches the answer. If it is already imported (the reference
    ASR probe imports it before a clone without reference text), it may have
    cached "installed" and would then import a blocked stub and fail every
    later synthesis, so nothing is blocked in that case (#3551).
    """
    if "transformers" in sys.modules:
        yield
        return
    blocked = [m for m in ("sklearn", "torchvision") if m not in sys.modules]
    for module in blocked:
        sys.modules[module] = None
    try:
        yield
    finally:
        for module in blocked:
            if sys.modules.get(module, False) is None:
                del sys.modules[module]


def _guard_tokenizer_fallback(repo_id: str) -> None:
    """Allow the Hub fallback tokenizer only when the parent confirmed acceptance."""
    if os.environ.get("OMNIVOICE_TOKENIZER_FALLBACK_ACCEPTED") != "1":
        raise RuntimeError(
            f"The licence for {repo_id} has not been accepted. Accept it in "
            "Model Catalogue, then retry."
        )


def _load_model(stdout):
    """Cold-construct the OmniVoice model, reusing the parent's load path."""
    if _model is not None:
        return _model
    progress = {"percent": 0}
    # Heartbeat across the WHOLE cold load, imports and weight prefetch
    # included: those used to be silent, and on a slow Windows disk they alone
    # could outlast the parent's recv deadline (#4228).
    with _heartbeating(stdout, "loading_model", progress):
        return _construct_model(stdout, progress)


def _model_proof(proof_folder, checkpoint: str, pin: dict) -> dict:
    """Which model files are on disk now, or {} when that cannot be proven."""
    try:
        from core.model_fingerprint import fingerprint_digest, tree_fingerprint  # noqa: PLC0415

        folder = proof_folder(checkpoint, pin)
        digest = fingerprint_digest(tree_fingerprint(folder)) if folder else None
        return {"folder": folder, "digest": digest} if digest else {}
    except Exception:  # noqa: BLE001 - optional proof; speech works without it
        return {}


def _construct_model(stdout, progress: dict):
    global _model
    with _PROGRESS_LOCK:
        _send(stdout, {"op": "progress", "stage": "loading_model", "percent": 0})

    _ensure_backend_on_path()
    # Reuse the parent's own load primitives (same interpreter): the checkpoint
    # resolver, device probe, and ASR-preload policy are exactly what the
    # in-process engine uses, so this sidecar loads the identical model.
    from services.model_manager import (  # noqa: PLC0415
        _lazy_omnivoice,
        _lazy_torch,
        get_best_device,
        resolve_omnivoice_checkpoint,
        should_preload_tts_asr,
    )
    from services.omnivoice_checkpoint import (  # noqa: PLC0415
        checkpoint_proof_folder,
        omnivoice_asr_pin_kwargs,
        omnivoice_pin_kwargs,
    )
    from utils.hf_progress import register_listener, unregister_listener  # noqa: PLC0415

    # Forward real HF download/weight progress so the parent's recv loop keeps
    # its watchdog alive across a slow cold load (the parent consumes these
    # {"op": "progress"} frames and re-arms its deadline on each one).
    def _on_progress(ev):
        pct = ev.get("pct", 0.0)
        if pct:
            with _PROGRESS_LOCK:
                progress["percent"] = min(round(pct * 100), 99)
                _send(stdout, {"op": "progress", "stage": "loading_model",
                               "percent": progress["percent"]})

    checkpoint = resolve_omnivoice_checkpoint()
    stop_prefetch = threading.Event()
    threading.Thread(
        target=_prefetch_weights,
        args=(checkpoint, stop_prefetch),
        name="omnivoice-weight-prefetch",
        daemon=True,
    ).start()
    torch = _lazy_torch()
    with _skip_unused_heavy_imports():
        OmniVoice = _lazy_omnivoice()
    device = get_best_device()
    from omnivoice.utils.dtype import tts_dtype_name

    preload_asr = should_preload_tts_asr()
    # A clone without a transcript may load a recognizer: only while the
    # speech-to-text switch is on (#4959).
    from services.asr_switch import asr_enabled

    OmniVoice.reference_asr_allowed = staticmethod(asr_enabled)

    stop_prefetch.set()
    pin = omnivoice_pin_kwargs(checkpoint)
    before = _model_proof(checkpoint_proof_folder, checkpoint, pin)
    lid = register_listener(_on_progress)
    try:
        _model = OmniVoice.from_pretrained(
            checkpoint, device_map=device,
            dtype=getattr(torch, tts_dtype_name(device)), load_asr=preload_asr,
            tokenizer_fallback_guard=_guard_tokenizer_fallback,
            **pin,
            **{f"asr_{k}": v for k, v in omnivoice_asr_pin_kwargs().items()},
        )
    finally:
        unregister_listener(lid)
    # Files that changed while they were being read prove nothing.
    global _loaded_proof
    _loaded_proof = before if before == _model_proof(checkpoint_proof_folder, checkpoint, pin) else {}
    # Record completion before announcing it: the heartbeat thread repeats
    # progress["percent"] until the load context exits, and a stale 0 sent
    # after this frame would move the reported progress backwards.
    with _PROGRESS_LOCK:
        progress["percent"] = 100
        _send(stdout, {"op": "progress", "stage": "loading_model", "percent": 100})
    return _model


def _tensor_to_pcm_b64(audio, sample_rate: int, audio_format="s16le") -> tuple[str, int, int]:
    """Convert a torch waveform tensor (1, N) in [-1, 1] to base64 int16 PCM."""
    import numpy as np

    arr = audio.detach().to("cpu").float().numpy()
    arr = np.asarray(arr, dtype=np.float32).squeeze()
    while arr.ndim > 1:
        # Downmix along whichever axis is the channel axis. Hardcoded to axis 0
        # this averaged across TIME for a channels-last (N, 2) array -- every
        # output sample became the mean of two neighbouring samples, which is
        # not a downmix but a destroyed waveform. (#1328)
        arr = arr.mean(axis=int(np.argmin(arr.shape)))
    arr = np.clip(arr, -1.0, 1.0)
    if audio_format not in ("s16le", "f32le"):
        raise ValueError("Unsupported audio transport format")
    pcm = (arr.astype("<f4").tobytes() if audio_format == "f32le"
           else (arr * 32767.0).astype("<i2").tobytes())
    return base64.b64encode(pcm).decode("ascii"), int(sample_rate), int(arr.shape[0])


def _handle_synthesize(msg: dict, stdout) -> None:
    """Dispatch one synthesize request. Emits the audio frame or raises."""
    text = msg.get("text")
    if not text or not isinstance(text, str):
        raise ValueError("synthesize: missing or non-string 'text'")

    ref_audio = msg.get("ref_audio") or None
    ref_text = msg.get("ref_text") or None
    # Outcome of the transcription below when it ran and found nothing, so the
    # cached-prompt path does not run the same recognizers a second time.
    reference_asr = None
    if isinstance(ref_audio, str) and not (ref_text or "").strip():
        # Keep native ASR inside the same killable process and synthesize
        # deadline as TTS, rather than holding the API's GPU worker forever.
        _ensure_backend_on_path()
        from omnivoice.utils.audio import CLONE_REF_TEXT_MAX_SECONDS
        from services.tts_backend import (
            has_unresolved_clone_prompt,
            reference_duration_s,
        )

        duration = reference_duration_s(ref_audio)
        if (duration is None or duration <= CLONE_REF_TEXT_MAX_SECONDS) and not (
            has_unresolved_clone_prompt(ref_audio, msg.get("preprocess_prompt", True))
        ):
            from services.asr_backend import transcribe_reference

            ref_text = None
            try:
                # Loads a Whisper model: silent for minutes on a cold disk. Not
                # a "loading_model" stage: the parent credits that as cold-load
                # progress, and a stalled transcription must not earn it.
                with _heartbeating(stdout, "reference_asr"):
                    ref_text = transcribe_reference(ref_audio, release_after=True)
                reference_asr = None if ref_text else "empty"
            except Exception:  # noqa: BLE001 — preserve installed-only model fallback
                reference_asr = "failed"
                logging.getLogger(__name__).warning("reference transcript resolution failed")

    model = _load_model(stdout)
    gen_kw = {k: msg[k] for k in _GEN_KW_ALLOWLIST if k in msg}

    seed = msg.get("seed")
    if seed is not None:
        import torch

        torch.manual_seed(int(seed))

    # One reference encode per sidecar lifetime, not per request: a long
    # reference otherwise reloads the passage-selection Whisper on every
    # line, and on 8 GB Macs that phase alone can outlast the recv deadline.
    # Any reference still without a transcript takes this path, whatever its
    # length: when resolution found no words, plain generate() would load the
    # model's own ASR and (now) release it again on every line.
    untranscribed = isinstance(ref_audio, str) and not (ref_text or "").strip()
    # The first synthesis also pays one-time kernel compilation / warm-up; keep
    # proving liveness so a slow render is not mistaken for a hang (#4228).
    with _heartbeating(stdout, "generating"):
        if untranscribed:
            _ensure_backend_on_path()
            from services.tts_backend import generate_with_cached_ref  # noqa: PLC0415

            audios = generate_with_cached_ref(
                model, text=text, ref_audio=ref_audio, ref_text=None,
                release_reference_asr=True, reference_asr=reference_asr, **gen_kw,
            )
        else:
            audios = model.generate(
                text=text, ref_audio=ref_audio, ref_text=ref_text, **gen_kw
            )
    audio = audios[0] if isinstance(audios, (list, tuple)) else audios
    sample_rate = int(getattr(model, "sampling_rate", OMNIVOICE_SAMPLE_RATE))

    audio_format = msg.get("audio_format", "s16le")
    pcm_b64, sr, n_samples = _tensor_to_pcm_b64(audio, sample_rate, audio_format)
    _send(stdout, {
        "op": "audio",
        "audio_pcm_b64": pcm_b64,
        "audio_format": audio_format,
        "sample_rate": sr,
        "n_samples": n_samples,
        "model_proof": _loaded_proof,
        "replace_process": _mps_memory_to_reclaim(),
    })


def _drop_recognizer_if_off() -> None:
    """Free a preloaded recognizer when speech to text went off during a render:
    the switch does not unload a busy helper. Never raises, because the reply to
    the request was already sent and a second frame would desync the stream."""
    try:
        if getattr(_model, "_asr_pipe", None) is None:
            return
        from services.asr_switch import asr_enabled

        if not asr_enabled():
            _model.release_reference_asr()
    except Exception:  # noqa: BLE001
        logging.getLogger(__name__).warning("could not free the recognizer", exc_info=True)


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

    # Ready handshake fires BEFORE any heavy import.
    _send(stdout, {
        "op": "ready",
        "engine": "omnivoice-subprocess",
        "sample_rate": OMNIVOICE_SAMPLE_RATE,
    })

    while True:
        try:
            msg = _recv(stdin)
        except Exception as exc:
            _send(stdout, {
                "op": "error",
                "stage": "recv",
                "message": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(),
            })
            return 1
        if msg is None:
            return 0

        op = msg.get("op") if isinstance(msg, dict) else None
        try:
            if op == "ping":
                _send(stdout, {"op": "pong", "vram_mb": _measure_vram_mb()})
            elif op == "load":
                _load_model(stdout)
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
            _send(stdout, {
                "op": "error",
                "stage": op or "unknown",
                "message": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(),
                # A process that ran out of MPS memory stays full.
                "replace_process": "MPS backend out of memory" in str(exc),
            })
        _drop_recognizer_if_off()


if __name__ == "__main__":
    sys.exit(main())
