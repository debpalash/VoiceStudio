"""Crash-isolated ASR backends (Wave 4.2 / Spec 7).

Native ASR engines (the whisper.cpp / CTranslate2 class) can segfault on GPU
teardown — a process-level crash that takes the whole backend down with it.
Running them in a child process turns that segfault into a *failed job*: the
sidecar dies, the parent surfaces a decorated error, and the next request
respawns a fresh sidecar.

This reuses ``SubprocessBackend``'s wire protocol + lifecycle (spawn, ready
handshake, length-prefixed JSON, GPU-slot acquire, and — critically —
respawn-on-dead-process: ``_spawn`` relaunches whenever the previous child
isn't alive). We add a ``transcribe`` op alongside the TTS ``synthesize`` op;
the TTS ``generate`` surface is stubbed since an ASR sidecar never synthesizes.

The base is engine-agnostic; concrete subclasses point ``sidecar_script()`` at
an engine runner. ``IsolatedFasterWhisperBackend`` wraps faster-whisper (the
CTranslate2 engine with the documented GPU-teardown crash) using the parent
venv — faster-whisper is already a dependency, so no separate venv is needed,
only process isolation.
"""

from __future__ import annotations

import contextlib
import logging
import math
import os
import threading

from services.subprocess_backend import (
    SubprocessBackend,
)

logger = logging.getLogger("omnivoice.asr.subprocess")

# A model load + transcription can take a while on CPU for a long clip; give
# the transcribe round-trip more headroom than the TTS default. Configurable via
# OMNIVOICE_ASR_RECV_TIMEOUT_S (#2103).
ASR_RECV_TIMEOUT_S = 600.0


class SubprocessASRBackend(SubprocessBackend):
    """Crash-isolated ASR over the SubprocessBackend protocol.

    Concrete subclasses set ``id`` / ``display_name`` and override
    ``venv_python()`` / ``sidecar_script()``. They are registered in the ASR
    registry (``services.asr_backend._REGISTRY``); the registry uses
    ``is_available()`` + ``transcribe()`` duck-typed, so subclassing the TTS
    ``SubprocessBackend`` is fine.
    """

    # ── TTS surface stubs (an ASR sidecar never synthesizes) ───────────────
    @property
    def sample_rate(self) -> int:  # pragma: no cover - unused
        return self._DEFAULT_SAMPLE_RATE

    @property
    def supported_languages(self) -> list[str]:  # pragma: no cover - unused
        return ["multi"]

    def generate(self, text: str, **kw):  # pragma: no cover - unused
        raise NotImplementedError("ASR sidecar does not synthesize speech")

    def ensure_loaded(self) -> None:
        """Prove the lazy ASR sidecar is ready for the shared loader."""
        with self._lock:
            self._spawn()

    def _supervise(self):
        """What watches the child while it answers; an engine may let a
        cancelled request stop it (inference_cancellation.supervise_child)."""
        return contextlib.nullcontext()

    # ── ASR surface ────────────────────────────────────────────────────────
    @staticmethod
    def _device() -> str:
        try:
            import torch
            if torch.cuda.is_available():
                return "cuda"
            if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
                return "mps"
        except Exception:
            # Optional device discovery may fail; CPU remains the safe fallback.
            pass
        return "cpu"

    @property
    def recv_timeout_s(self) -> float:
        """Wall-clock timeout in seconds waiting for an ASR sidecar response (#2103)."""
        try:
            v = float(os.environ.get("OMNIVOICE_ASR_RECV_TIMEOUT_S", str(ASR_RECV_TIMEOUT_S)))
        except (ValueError, TypeError):
            return ASR_RECV_TIMEOUT_S
        if not math.isfinite(v):
            return ASR_RECV_TIMEOUT_S
        return max(30.0, v)

    def supports_translation(self) -> bool:
        # Same model resolution as the sidecar (_asr_sidecar/main.py).
        from services.asr_backend import faster_whisper_model_id, whisper_checkpoint_translates
        return whisper_checkpoint_translates(
            os.environ.get("ASR_MODEL_FW") or faster_whisper_model_id()
        )

    def transcribe(self, audio_path: str, *, word_timestamps: bool = True,
                   language: str | None = None, initial_prompt: str | None = None,
                   temperature: float | None = None,
                   task: str = "transcribe") -> dict:
        """Transcribe ``audio_path`` in the sidecar. Returns the engine's
        result dict ({"segments": [...], "language": ...}).

        A sidecar crash mid-transcription raises a RuntimeError decorated with
        the engine id + device (so the failure is attributable, not a bare
        broken-pipe) — and the *next* call respawns a fresh sidecar via
        ``_spawn``'s dead-process check. Acquires a GPU-pool slot for the
        duration, released even if the child dies (the base's try/finally)."""
        # On-pool callers (run_transcribe_guarded dispatches via run_in_executor
        # on the GPU pool) already own a pool slot; re-acquiring would
        # self-deadlock on a 1-worker (MPS) pool, so skip it. Off-pool callers
        # hold a real slot for the whole transcription via _occupy. Mirrors
        # SubprocessBackend.generate()'s path-aware slot block.
        from services.model_manager import running_on_gpu_pool
        from services.asr_timing import remaining_s
        from services.asr_backend import ASRTimeoutError, file_transcribe_deadline
        from services.inference_cancellation import current_cancellation

        deadline = file_transcribe_deadline(audio_path, floor_s=self.recv_timeout_s)
        cancellation = current_cancellation()
        _held = None
        slot_future = None
        if not running_on_gpu_pool():
            from services.model_manager import _get_gpu_pool
            pool = _get_gpu_pool()
            _held = threading.Event()
            _acquired = threading.Event()

            def _occupy():
                _acquired.set()
                _held.wait()

            slot_future = pool.submit(_occupy)

        try:
            if _held is not None and not _acquired.wait(timeout=min(10, remaining_s(deadline))):
                if slot_future is not None:
                    slot_future.cancel()
                raise TimeoutError("timed out waiting for a free GPU worker")
            # Short waits stay below threading.TIMEOUT_MAX even for a very
            # large valid budget, and let abandoned queued work leave promptly.
            while True:
                remaining = remaining_s(deadline)
                if remaining <= 0 or (cancellation and cancellation.cancelled.is_set()):
                    raise ASRTimeoutError("ASR deadline expired or cancelled waiting for the engine")
                if self._lock.acquire(timeout=min(remaining, 0.05)):
                    break
            try:
                if remaining_s(deadline) <= 0 or (cancellation and cancellation.cancelled.is_set()):
                    raise ASRTimeoutError("ASR deadline expired before transcription")
                self._spawn()
                # The sidecar loads its model on the first transcription.
                self._make_room_before_first_request(self._proc)
                from services.performance_profiles import asr_decode_defaults
                from services.asr_backend import whisper_request_options
                request = whisper_request_options(
                    language, initial_prompt, temperature, task)
                with self._supervise():
                    self._send({
                        "op": "transcribe",
                        "audio_path": str(audio_path),
                        "word_timestamps": bool(word_timestamps),
                        "decode_options": asr_decode_defaults(),
                        # Sent only when set, so a frame without them is
                        # byte-identical to before.
                        **({"request_options": request} if request else {}),
                    })
                    timeout_s = remaining_s(deadline)
                    reply = self._recv_with_timeout(timeout_s)
                    timed_out = self._last_recv_timed_out
                if not reply:
                    # EOF can arrive before Windows updates poll(); retire the
                    # stale handle so an immediate retry respawns the sidecar.
                    self.shutdown()
                    if timed_out:
                        raise RuntimeError(
                            f"{self.id} ASR sidecar exceeded receive timeout "
                            f"({timeout_s:g}s); killed mid-transcription "
                            f"(device={self._device()}) — retry or raise "
                            f"OMNIVOICE_ASR_RECV_TIMEOUT_S."
                        )
                    # Pipe closed mid-transcription → the child crashed.
                    raise RuntimeError(
                        f"{self.id} ASR sidecar crashed mid-transcription "
                        f"(device={self._device()}); the job failed but the backend "
                        f"stayed up — retry to respawn a fresh sidecar."
                    )
            finally:
                self._lock.release()
            if reply.get("op") == "error":
                raise RuntimeError(
                    f"{self.id} ASR sidecar error (device={self._device()}): "
                    f"{reply.get('message')!r}"
                )
            if reply.get("op") != "segments":
                raise RuntimeError(
                    f"{self.id} ASR sidecar returned unexpected op: {reply.get('op')!r}"
                )
            result = reply.get("result") or {"segments": [], "language": "unknown"}
            # The sidecar returns only `segments`; callers such as Dub read
            # `chunks`, so normalise like the in-process backends do (#2786).
            if "chunks" not in result:
                result["chunks"] = [
                    {"text": seg.get("text", ""),
                     "timestamp": (seg.get("start"), seg.get("end"))}
                    for seg in result.get("segments") or []
                ]
            return result
        finally:
            if _held is not None:
                _held.set()
