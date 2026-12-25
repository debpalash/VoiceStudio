"""qwen3-tts sidecar: Qwen3-TTS Base on CUDA in the engine's own venv (#4694).

Launched as ``<engine venv python> main.py`` by QwenCUDASubprocessBackend. It
imports nothing from the app: the venv holds only ``faster-qwen3-tts`` and
what it depends on, so this file must stay importable with the standard
library plus those. The model work mirrors ``services.qwen_cuda`` (the
in-process engine an operator-provisioned install still uses).

Wire protocol: length-prefixed JSON over stdio, identical to the other
sidecars (engines/voxcpm2_subprocess/main.py). A ``ready`` frame comes first,
then one ``audio`` (or ``error``) frame per ``synthesize``, with ``progress``
frames while a cold load or a render runs so the parent's watchdog stays armed.
The parent always sends a local ``model_dir``: generation never downloads.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import re
import struct
import sys
import threading
import traceback
from collections import OrderedDict

# Mirrors services/subprocess_backend.py::MAX_FRAME_BYTES.
MAX_FRAME_BYTES = 64 * 1024 * 1024
SAMPLE_RATE = 24_000
_HEARTBEAT_S = 5.0
_URL_RE = re.compile(r"^[a-z][a-z0-9+.\-]*://", re.IGNORECASE)

#: Declared language code -> the name Qwen3-TTS takes. Same table as
#: services.qwen_cuda.QwenCUDABackend.languages (a test keeps them equal).
LANGUAGES = {
    "en": "English", "de": "German", "fr": "French", "es": "Spanish",
    "it": "Italian", "pt": "Portuguese", "ru": "Russian", "zh": "Chinese",
    "ja": "Japanese", "ko": "Korean",
}

_MODEL = None
#: Identity of the files the loaded model came from; {} when unproven.
_LOADED_PROOF: dict = {}
_MODEL_DIR = None
_PROMPTS: "OrderedDict[tuple, object]" = OrderedDict()
_send_lock = threading.Lock()


def _send(stream, obj: dict) -> None:
    body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    with _send_lock:
        stream.write(struct.pack("!I", len(body)))
        stream.write(body)
        stream.flush()


def _recv(stream):
    header = stream.read(4)
    if len(header) < 4:
        return None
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
    try:
        torch = sys.modules.get("torch")
        if torch is not None and torch.cuda.is_available():
            return float(torch.cuda.memory_allocated()) / (1024 * 1024)
    except Exception:  # noqa: BLE001 -- a probe, never fatal
        pass
    return 0.0


@contextlib.contextmanager
def _heartbeating(stdout, stage: str):
    stop = threading.Event()

    def _beat() -> None:
        pct = 1
        while not stop.wait(_HEARTBEAT_S):
            pct = min(pct + 1, 99)
            _send(stdout, {"op": "progress", "stage": stage, "percent": pct})

    thread = threading.Thread(target=_beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=_HEARTBEAT_S + 1)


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


def _load_model(model_dir: str, stdout):
    global _MODEL, _MODEL_DIR, _LOADED_PROOF
    if _MODEL is not None and _MODEL_DIR == model_dir:
        return _MODEL
    if not os.path.isfile(os.path.join(model_dir, "config.json")):
        raise FileNotFoundError(f"No Qwen3-TTS checkpoint at {model_dir}")
    import torch  # noqa: PLC0415

    if not torch.cuda.is_available():
        raise RuntimeError("Qwen3-TTS Base needs an NVIDIA CUDA GPU; this venv's torch sees none.")
    _send(stdout, {"op": "progress", "stage": "loading_model", "percent": 0})
    with _heartbeating(stdout, "loading_model"):
        from faster_qwen3_tts import FasterQwen3TTS  # type: ignore[import-not-found]  # noqa: PLC0415

        before = _model_proof(model_dir)
        engine = FasterQwen3TTS.from_pretrained(model_dir, local_files_only=True)
        model = engine.model.model
        # The prompt encoder receives mel features in the main model dtype.
        model.speaker_encoder.to(dtype=model.dtype)
    _MODEL, _MODEL_DIR = engine, model_dir
    # Files that changed while they were being read prove nothing.
    _LOADED_PROOF = before if before == _model_proof(model_dir) else {}
    _PROMPTS.clear()
    _send(stdout, {"op": "progress", "stage": "loading_model", "percent": 100})
    return _MODEL


def _to_pcm_b64(samples, audio_format: str) -> tuple[str, int]:
    import numpy as np  # noqa: PLC0415

    arr = np.clip(np.asarray(samples, dtype=np.float32).reshape(-1), -1.0, 1.0)
    if audio_format == "f32le":
        pcm = arr.astype("<f4").tobytes()
    elif audio_format == "s16le":
        pcm = (arr * 32767.0).astype("<i2").tobytes()
    else:
        raise ValueError("Unsupported audio transport format")
    return base64.b64encode(pcm).decode("ascii"), int(arr.shape[0])


def blended_speaker_prompt(engine, first_path: str, second_path: str, weight: float,
                           cache: OrderedDict):
    """Interpolate native Qwen speaker embeddings without mixing waveforms."""
    import math
    import soundfile as sf
    import torch

    if not math.isfinite(weight) or not 0 < weight < 1:
        raise ValueError("Voice blend strength must be between zero and one.")

    def embedding(path):
        if not path or _URL_RE.match(str(path)):
            raise ValueError("Voice blending requires two local recordings.")
        with open(path, "rb") as handle:
            if os.fstat(handle.fileno()).st_size > 128 * 1024 * 1024:
                raise ValueError("Voice blend reference is too large.")
            digest = hashlib.sha256()
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
            key = ("speaker-embedding", digest.digest())
            if key not in cache:
                handle.seek(0)
                with sf.SoundFile(handle) as source:
                    rate, frames = source.samplerate, len(source)
                    if (not 8000 <= rate <= 192000 or not 1 <= source.channels <= 8
                            or not rate <= frames <= 75 * rate
                            or frames * source.channels * 4 > 128 * 1024 * 1024):
                        raise ValueError("Each voice blend reference must be between 1 and 75 seconds at a supported sample rate.")
                    samples = source.read(frames, dtype="float32", always_2d=True)
                    if len(samples) != frames:
                        raise ValueError("Voice blend reference is truncated.")
                with torch.inference_mode():
                    prompts = engine.model.create_voice_clone_prompt(
                        ref_audio=(samples.mean(axis=1), rate), x_vector_only_mode=True,
                    )
                cache[key] = prompts[0].ref_spk_embedding
                if len(cache) > 8:
                    cache.popitem(last=False)
        cache.move_to_end(key)
        return cache[key]

    left, right = embedding(first_path), embedding(second_path)
    if left.shape != right.shape or not (left.isfinite().all() and right.isfinite().all()):
        raise ValueError("The two speaker embeddings are incompatible.")
    vector = torch.lerp(left.float(), right.float(), weight).to(left)
    if not vector.isfinite().all() or vector.norm() == 0:
        raise ValueError("The blended speaker embedding is invalid.")
    return {"ref_spk_embedding": [vector], "x_vector_only_mode": [True],
            "icl_mode": [False], "ref_code": [None]}


def _handle_synthesize(msg: dict, stdout) -> None:
    import numpy as np  # noqa: PLC0415
    import soundfile as sf  # noqa: PLC0415
    import torch  # noqa: PLC0415

    text = msg.get("text")
    if not text or not isinstance(text, str):
        raise ValueError("synthesize: missing or non-string 'text'")
    ref_audio, ref_text = msg.get("ref_audio"), msg.get("ref_text")
    secondary = msg.get("blend_ref_audio")
    if not ref_audio or (not ref_text and not secondary):
        raise ValueError("Qwen3-TTS Base requires a voice reference and transcript.")
    if _URL_RE.match(str(ref_audio)):
        raise ValueError("ref_audio must be a local file path; URLs are not accepted (local-first).")
    model_dir = msg.get("model_dir")
    if not model_dir or not isinstance(model_dir, str):
        raise ValueError("synthesize: missing 'model_dir'")
    engine = _load_model(model_dir, stdout)
    if secondary:
        with _heartbeating(stdout, "generating"):
            prompt = blended_speaker_prompt(engine, ref_audio, secondary, float(msg["blend_weight"]), _PROMPTS)
    else:
        with open(ref_audio, "rb") as handle:
            audio_bytes = handle.read()
        key = (hashlib.sha256(audio_bytes).digest(), ref_text)
        if key not in _PROMPTS:
            import io  # noqa: PLC0415

            samples, rate = sf.read(io.BytesIO(audio_bytes), dtype="float32", always_2d=True)
            _PROMPTS[key] = engine.model.create_voice_clone_prompt(
                ref_audio=(samples.mean(axis=1), rate), ref_text=ref_text,
            )
            if len(_PROMPTS) > 8:
                _PROMPTS.popitem(last=False)
        _PROMPTS.move_to_end(key)
        prompt = _PROMPTS[key]
    seed = msg.get("seed")
    parts = []
    with _heartbeating(stdout, "generating"), torch.random.fork_rng(devices=[0], enabled=seed is not None):
        if seed is not None:
            torch.manual_seed(int(seed))
        chunks = engine.generate_voice_clone_streaming(
            text=text, language=LANGUAGES.get(str(msg.get("language") or ""), "Auto"),
            voice_clone_prompt=prompt, chunk_size=8, non_streaming_mode=True,
        )
        with contextlib.closing(chunks):
            for audio, rate, _ in chunks:
                if rate != SAMPLE_RATE:
                    raise RuntimeError(f"Unexpected Qwen sample rate {rate}")
                if len(audio):
                    # A copy: the runtime may reuse its buffer for the next chunk.
                    parts.append(np.array(audio, dtype=np.float32).reshape(-1))
    if not parts:
        raise RuntimeError("Qwen3-TTS Base produced no audio.")
    audio_format = msg.get("audio_format", "s16le")
    pcm_b64, n_samples = _to_pcm_b64(np.concatenate(parts), audio_format)
    _send(stdout, {
        "op": "audio",
        "audio_pcm_b64": pcm_b64,
        "audio_format": audio_format,
        "sample_rate": SAMPLE_RATE,
        "n_samples": n_samples,
        "model_proof": _LOADED_PROOF,
    })


def main() -> int:
    stdin = sys.stdin.buffer
    # Library prints must never corrupt the framed stdout channel.
    _frame_fd = os.dup(1)
    os.dup2(2, 1)
    stdout = os.fdopen(_frame_fd, "wb")
    _send(stdout, {"op": "ready", "engine": "qwen3-tts", "sample_rate": SAMPLE_RATE})
    while True:
        try:
            msg = _recv(stdin)
        except Exception as exc:  # noqa: BLE001
            _send(stdout, {"op": "error", "stage": "recv", "message": f"{type(exc).__name__}: {exc}",
                           "traceback": traceback.format_exc()})
            return 1
        if msg is None:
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
                _send(stdout, {"op": "error", "stage": "dispatch", "message": f"unknown op: {op!r}"})
        except Exception as exc:  # noqa: BLE001
            _send(stdout, {"op": "error", "stage": op or "unknown",
                           "message": f"{type(exc).__name__}: {exc}",
                           "traceback": traceback.format_exc()})


if __name__ == "__main__":
    sys.exit(main())
