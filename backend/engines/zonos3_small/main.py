"""ZONOS3-Small sidecar: runs in the engine's own venv, never in the parent.

Wire protocol: 4-byte big-endian length + JSON, over stdin/stdout. Loads only
the local snapshot the parent names (a directory path, so mlx-audio never
resolves a repo id) with the Hub offline.
"""
from __future__ import annotations

import base64
import contextlib
import json
import os
import struct
import sys
import threading
import traceback
from pathlib import Path

if __package__:  # imported by the app's tests
    from . import zonos3_limits as limits
else:  # run as the sidecar script: its own directory is on sys.path
    import zonos3_limits as limits

MAX_FRAME_BYTES = 64 * 1024 * 1024
_HEARTBEAT_S = 5.0
_send_lock = threading.Lock()
_model = None


def _send(stream, obj: dict) -> None:
    body = json.dumps(obj, separators=(",", ":")).encode("utf-8")
    with _send_lock:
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


@contextlib.contextmanager
def _heartbeating(stdout, stage: str):
    """Emit ``progress`` frames while a long native call runs, so the parent's
    silence watchdog only kills a sidecar that has really stopped."""
    stop = threading.Event()

    def _beat() -> None:
        while not stop.wait(_HEARTBEAT_S):
            _send(stdout, {"op": "progress", "stage": stage})

    _send(stdout, {"op": "progress", "stage": stage})
    thread = threading.Thread(target=_beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


def _memory() -> tuple[int, int]:
    import psutil

    vm = psutil.virtual_memory()
    return int(vm.total), int(vm.available)


def _load_model(stdout):
    global _model
    if _model is not None:
        return _model
    # Refuse before loading 38 GB, rather than letting the Mac swap or crash.
    error = limits.memory_error(*_memory())
    if error:
        raise MemoryError(error)
    snapshot = os.environ.get("OMNIVOICE_ZONOS3_SMALL_MODEL_DIR", "")
    if not snapshot or not Path(snapshot).is_dir():
        raise RuntimeError("ZONOS3-Small weights are not downloaded.")
    with _heartbeating(stdout, "loading_model"):
        from mlx_audio.tts import load

        # A Path, never a string: mlx-audio downloads unknown strings.
        _model = load(Path(snapshot))
    return _model


def _handle_synthesize(msg: dict, stdout) -> None:
    text = msg.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("synthesize: missing or empty 'text'")
    model = _load_model(stdout)
    kwargs: dict = {}
    for key in ("ref_audio", "ref_text", "instruct"):
        if msg.get(key):
            kwargs[key] = msg[key]
    if "ref_audio" in kwargs and not Path(kwargs["ref_audio"]).is_file():
        raise ValueError("The reference audio file is missing.")
    if msg.get("seed") is not None:
        kwargs["seed"] = int(msg["seed"]) % (2**63)

    import mlx.core as mx
    import numpy as np

    with _heartbeating(stdout, "generating"):
        result = next(iter(model.generate(text, **kwargs)))
        audio = np.asarray(result.audio.astype(mx.float32), dtype=np.float32)
    mx.clear_cache()  # hand the generation's buffers back to macOS
    sample_rate = int(result.sample_rate)
    if sample_rate != limits.SAMPLE_RATE:
        raise RuntimeError(
            f"ZONOS3-Small returned {sample_rate} Hz, expected {limits.SAMPLE_RATE}."
        )
    audio = audio.reshape(-1)
    if audio.size == 0:
        raise RuntimeError("ZONOS3-Small produced no audio.")
    audio = np.clip(audio, -1.0, 1.0)
    if msg.get("audio_format") == "f32le":
        audio_format, pcm = "f32le", audio.astype("<f4").tobytes()
    else:
        audio_format, pcm = "s16le", (audio * 32767.0).astype("<i2").tobytes()
    _send(stdout, {
        "op": "audio",
        "audio_pcm_b64": base64.b64encode(pcm).decode("ascii"),
        "audio_format": audio_format,
        "sample_rate": sample_rate,
        "n_samples": int(audio.size),
    })


def main() -> int:
    stdin = sys.stdin.buffer
    # Frames go down a private fd and fd 1 points at stderr, so library output
    # cannot corrupt the protocol (#1428).
    _frame_fd = os.dup(1)
    os.dup2(2, 1)
    stdout = os.fdopen(_frame_fd, "wb")

    # Ready before any heavy import.
    _send(stdout, {"op": "ready", "engine": "zonos3-small",
                   "sample_rate": limits.SAMPLE_RATE})
    while True:
        try:
            msg = _recv(stdin)
        except Exception as exc:  # noqa: BLE001
            _send(stdout, {"op": "error", "stage": "recv",
                           "message": f"{type(exc).__name__}: {exc}"})
            return 1
        if msg is None:
            return 0
        op = msg.get("op") if isinstance(msg, dict) else None
        try:
            if op == "ping":
                _send(stdout, {"op": "pong", "vram_mb": 0.0})
            elif op == "synthesize":
                _handle_synthesize(msg, stdout)
            elif op == "shutdown":
                return 0
            else:
                _send(stdout, {"op": "error", "stage": "dispatch",
                               "message": f"unknown op: {op!r}"})
        except Exception as exc:  # noqa: BLE001
            _send(stdout, {
                "op": "error",
                "stage": op or "unknown",
                "message": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(),
            })


if __name__ == "__main__":
    sys.exit(main())
