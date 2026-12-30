"""moss-tts-nano-subprocess: MOSS-TTS-Nano from its own venv (one-click install).

The in-process engine needs ``moss_tts_nano`` installed into VoiceStudio's own
environment, with upstream's exact pins (torch 2.7.0, transformers 4.57.1)
landing there too. It also looks for a model class the package no longer
exports: at the commit pinned here, ``moss_tts_nano`` exports only
``__version__``, and the entry point is the top-level
``moss_tts_nano_runtime.NanoTTSService``. The one-click installer clones that
reviewed commit into ``DATA_DIR/engines/moss-tts-nano/`` with its own venv,
and this class runs upstream's runtime there in a sidecar.

The engine id stays ``moss-tts-nano``. ``tts_backend._effective_backend_class``
resolves to this class once that venv exists, and to the in-process
``MossTTSNanoBackend`` otherwise.
"""
from __future__ import annotations

import contextlib
import logging
import math
import os
import threading
import time
from pathlib import Path

from services.inference_cancellation import (
    InferenceCancelled, current_cancellation, raise_if_cancelled,
)
from services.subprocess_backend import SubprocessBackend
from services.tts_backend import MossTTSNanoBackend

logger = logging.getLogger("omnivoice.moss_tts_nano")

VENV_ENV_VAR = "OMNIVOICE_MOSS_TTS_NANO_DIR"

# A second take starts only this soon after the request, and is stopped after as
# long again, so that a stuck one cannot cost the caller the first take.
_RETRY_WITHIN_S = 60.0
# Not worth starting with less time than this left.
_RETRY_NEEDS_S = 10.0
# While a second take runs on this thread: ``ends_at``, the moment it must be over,
# waiting included, and ``proc``, the loaded engine process that must speak it.
_retry = threading.local()


def _spoken_seconds(text: str) -> tuple[float, float]:
    """Least and most seconds the text should take at a normal pace.

    A digit may be read as a short or a long word, so the two differ.
    """
    dense = sum("\u3040" <= ch <= "\u30ff" or "\u3400" <= ch <= "\u9fff"
                or "\uac00" <= ch <= "\ud7a3" for ch in text)
    digits = sum(ch.isdigit() for ch in text)
    base = dense / 4.5 + (len(text) - dense - digits) / 14.0
    return base + digits / 14.0, base + digits * 6 / 14.0


def _wrong_length(text: str, seconds: float) -> bool:
    """Whether the model surely rambled on or stopped early.

    In 155 takes of five sentences the good ones stayed below 1.5 times the
    normal pace plus 3.5 s; the takes that rambled ran for 6.6 to 11.5 s on a
    sentence of 2 s, and one that stopped early kept 0.27 of its length.
    """
    least, most = _spoken_seconds(text)
    return seconds > 1.5 * most + 3.5 or (least > 4.0 and seconds < 0.4 * least)


def own_venv_python() -> "Path | None":
    """The venv the one-click installer made for MOSS-TTS-Nano, if any."""
    from services.sidecar_install import engine_venv_python

    return engine_venv_python(VENV_ENV_VAR)


#: What the Models page downloads. The Hub renamed the repository to it.
CHECKPOINT = "OpenMOSS-Team/MOSS-TTS-Nano-100M"
_FORMER_CHECKPOINT = "OpenMOSS-Team/MOSS-TTS-Nano"


def checkpoint_for_engine() -> str:
    """The model to load: the user's choice, the Models page's copy, a copy fetched under
    the repository's former name, or the name to download."""
    chosen = os.environ.get("OMNIVOICE_MOSS_TTS_MODEL")
    if chosen:
        return chosen
    from api.routers.setup.models import installed_snapshot_path
    from huggingface_hub import try_to_load_from_cache

    # The exact folder: a pinned download records no "main" for the name to resolve to.
    installed = installed_snapshot_path(CHECKPOINT)
    if installed:
        return installed

    def cached(repo: str) -> bool:
        path = try_to_load_from_cache(repo, "pytorch_model.bin")
        return isinstance(path, str) and os.path.isfile(path)

    if not cached(CHECKPOINT) and cached(_FORMER_CHECKPOINT):
        return _FORMER_CHECKPOINT
    return CHECKPOINT


class MossTTSNanoSubprocessBackend(SubprocessBackend):
    """MOSS-TTS-Nano in a killable sidecar running the engine's own venv."""

    asks_hub_when_loading = True
    id = "moss-tts-nano"
    honours_speed = False  # generate() never reads speed
    display_name = "MOSS-TTS-Nano (20 langs, CPU realtime, 48 kHz)"
    supports_voice_design = False  # strictly reference-cloning
    catalogue_language_codes = MossTTSNanoBackend.catalogue_language_codes
    # The sidecar reads text/ref_audio/language only — no quality knobs (#3654).
    supports_num_step = False
    supports_guidance_scale = False
    gpu_compat = ("cuda", "rocm", "cpu")
    _DEFAULT_SAMPLE_RATE = 48_000

    def extra_spawn_env(self) -> dict[str, str]:
        return {"OMNIVOICE_MOSS_TTS_MODEL": checkpoint_for_engine()}

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        if own_venv_python() is None:
            return False, (
                "moss_tts_nano package not installed. Install it from "
                "Model Catalogue."
            )
        return True, "ready"

    @classmethod
    def venv_python(cls) -> Path:
        py = own_venv_python()
        if py is None:
            raise RuntimeError(
                "MOSS-TTS-Nano's environment is missing. Reinstall it from "
                "Model Catalogue."
            )
        return py

    def generate(self, text: str, **kw):
        """One take, and one more when its length shows the first went wrong."""
        started = time.monotonic()
        first = super().generate(text, **kw)
        proc = getattr(self, "_proc", None)
        seconds = first.shape[-1] / self.sample_rate
        if not _wrong_length(text, seconds):
            return first
        spent = time.monotonic() - started
        limit = self._second_take_limit(text, spent)
        if spent > _RETRY_WITHIN_S or limit < _RETRY_NEEDS_S:
            return first
        raise_if_cancelled()
        logger.warning("MOSS-TTS-Nano spoke %.1f s for %d characters; trying once more", seconds, len(text))
        try:
            _retry.ends_at, _retry.proc = time.monotonic() + limit, proc
            second = super().generate(text, **kw)
        except InferenceCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - the first take is still speech
            # Cancelling stops the engine, which reads as an ordinary failure.
            raise_if_cancelled()
            logger.warning("The second take failed (%s); keeping the first", type(exc).__name__)
            return first
        finally:
            _retry.ends_at = _retry.proc = None
        expected = max(0.1, sum(_spoken_seconds(text)) / 2)

        def off(take) -> float:
            return abs(math.log(max(take.shape[-1] / self.sample_rate, 0.01) / expected))

        return second if off(second) < off(first) else first

    @contextlib.contextmanager
    def _turn(self):
        if getattr(_retry, "ends_at", None) is None:
            with super()._turn():
                yield
            return
        # Another request may be speaking; do not wait for it past the limit.
        if not self._lock.acquire(timeout=max(0.0, _retry.ends_at - time.monotonic())):
            raise TimeoutError("the engine stayed busy")
        try:
            if self._proc is not _retry.proc or self._proc is None or self._proc.poll() is not None:
                raise RuntimeError("the engine was restarted and would have to load again")
            yield
        finally:
            self._lock.release()

    def _second_take_limit(self, text: str, spent: float) -> float:
        """Seconds a second take may use, leaving time to return the first."""
        job = current_cancellation()
        if job is not None and job.ends_at is not None:
            # One job may speak many lines, such as an audiobook chapter.
            left = job.ends_at - time.monotonic()
        else:
            from services.model_manager import generate_timeout_s

            left = generate_timeout_s(text, engine=self) - spent
        return min(_RETRY_WITHIN_S, left - 5.0)

    @classmethod
    def sidecar_script(cls) -> Path:
        return Path(__file__).resolve().parent / "main.py"

    @classmethod
    def sidecar_python_hint(cls) -> "Path | None":
        """Expose only the bootstrap-selected interpreter for routing metadata."""
        return own_venv_python()

    @property
    def recv_timeout_s(self) -> float:
        ends_at = getattr(_retry, "ends_at", None)
        if ends_at is not None:
            left = ends_at - time.monotonic()
            if left <= 0:
                raise TimeoutError("no time left for a second take")
            return left
        # A cold load downloads the model and its audio tokenizer; the sidecar
        # heartbeats progress frames meanwhile, and each re-arms this deadline.
        try:
            v = float(os.environ.get("OMNIVOICE_MOSS_TTS_NANO_RECV_TIMEOUT_S", "900"))
        except (TypeError, ValueError):
            return 900.0
        if not math.isfinite(v):  # reject inf/nan so the deadline can't be disabled
            return 900.0
        return max(30.0, v)

    @property
    def sample_rate(self) -> int:
        # The sidecar resamples to this rate if upstream ever returns another.
        return self._DEFAULT_SAMPLE_RATE

    @property
    def supported_languages(self) -> list[str]:
        return list(self.catalogue_language_codes)


__all__ = ["MossTTSNanoSubprocessBackend", "VENV_ENV_VAR", "own_venv_python"]
