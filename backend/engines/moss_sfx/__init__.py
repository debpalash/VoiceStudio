"""MOSS-SoundEffect v2.0 sidecar package (issue #3577) — text to sound effects.

OpenMOSS's 1.3B flow-matching DiT (Apache-2.0 code and weights, bilingual
English/Chinese prompts, mono 48 kHz, up to 30 s per clip). It is NOT a speech
engine: it is deliberately absent from the TTS engine registry
(``tts_backend._BACKEND_REGISTRY``), so no voice or engine picker lists it. Only
``POST /api/sfx/generate`` drives it.

It runs in its own subprocess **and its own venv**: upstream pins
``numpy==1.26.4`` and ``transformers==4.57.1`` (``moss_soundeffect_v2/
pyproject.toml``), which cannot share an interpreter with the app. The venv and
the ~11 GB of weights are installed only when the user clicks Install (never by
default) through the shared sidecar installer.

Two runtimes, chosen by the host when the app starts:

* NVIDIA: upstream's own pipeline and weights (a CUDA 12.8 build of PyTorch).
* Apple Silicon: the community MLX port ``xocialize/moss-soundeffect-mlx``
  (Apache-2.0, reviewed at the pinned commit) with its 4-bit conversion.

Upstream has no AMD, Intel Mac or CPU path, so no install is offered there.
"""
from __future__ import annotations

import math
import os
import platform
import sys
import threading
from pathlib import Path

from services.subprocess_backend import SubprocessBackend

#: Apple Silicon runs the MLX port; every other host runs upstream's pipeline.
MLX = sys.platform == "darwin" and platform.machine().lower() == "arm64"

#: Pinned weights: (repository, revision, sum of its file sizes).
CUDA_WEIGHTS = (
    "OpenMOSS-Team/MOSS-SoundEffect-v2.0",
    "e35df4d82fbe87fcd5d14e5d100e349c0c3c076d",
    11_230_170_282,
)
MLX_WEIGHTS = (
    "mlx-community/MOSS-SoundEffect-v2.0-4bit",
    "51d53e8b51bb5f7eff1ac28ca6faf8d14557dfcb",
    6_396_875_902,
)
MODEL_REPO, MODEL_REVISION, SFX_WEIGHTS_BYTES = MLX_WEIGHTS if MLX else CUDA_WEIGHTS

#: Smallest Mac the MLX model is offered on.
MIN_MAC_MEMORY_BYTES = 16 * 1024 ** 3
#: Longest clip upstream supports per call (model_index.json max_inference_seconds).
MAX_SECONDS = 30.0
MIN_SECONDS = 1.0
DEFAULT_SECONDS = 10.0
#: Longest prompt accepted; the text encoder truncates far below this anyway.
MAX_PROMPT_CHARS = 500


def _total_memory_bytes() -> int:
    import psutil

    return int(psutil.virtual_memory().total)


def host_support() -> tuple[bool, str]:
    """(ok, reason): can this machine run the engine at all."""
    if MLX:
        release = platform.mac_ver()[0]
        if release and int(release.split(".")[0]) < 14:
            return False, "Sound effects need macOS 14 or newer on a Mac (the MLX runtime)."
        if _total_memory_bytes() < MIN_MAC_MEMORY_BYTES:
            return False, "Sound effects need a Mac with at least 16 GB of memory."
        return True, ""
    try:
        from core.device_caps import detect_host_caps

        family = str(detect_host_caps().family)
    except Exception:  # noqa: BLE001 - a failed probe must not break the status page
        family = "cpu"
    if family == "cuda":
        return True, ""
    return False, (
        "Sound effects need an NVIDIA GPU or an Apple Silicon Mac: the model has "
        "no AMD, Intel Mac or CPU version. Your other engines are unaffected."
    )


class MossSfxBackend(SubprocessBackend):
    """MOSS-SoundEffect v2.0 behind the shared length-prefixed JSON sidecar."""

    asks_hub_when_loading = True
    id = "moss-soundeffect"
    display_name = "MOSS-SoundEffect v2.0 (sound effects, 48 kHz, Apache-2.0)"
    supports_voice_design = False
    gpu_compat = ("cuda", "mps")
    _DEFAULT_SAMPLE_RATE = 48000

    @classmethod
    def availability(cls) -> tuple[str, str]:
        """(code, reason). ``code`` is stable and machine-readable ("ok" when usable);
        ``reason`` is English for logs and API clients, never shown as-is by the app."""
        ok, reason = host_support()
        if not ok:
            return "host_unsupported", reason
        from engines.moss_sfx.bootstrap import (
            SFX_SIDECAR_SCRIPT,
            is_sfx_installed,
            sfx_weights_present,
            venv_python,
        )

        if not is_sfx_installed():
            if venv_python() is not None and not sfx_weights_present():
                return "weights_missing", (
                    "The sound-effects weights are missing or incomplete. Use "
                    "Repair to download them; generation never downloads."
                )
            return "not_installed", "Sound effects are not installed yet."
        if not SFX_SIDECAR_SCRIPT.exists():
            return "sidecar_missing", "The sound-effects sidecar script is missing; reinstall VoiceStudio."
        return "ok", "ok"

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        code, reason = cls.availability()
        return code == "ok", reason

    @classmethod
    def venv_python(cls) -> Path:
        from engines.moss_sfx.bootstrap import venv_python

        py = venv_python()
        if py is None:
            raise RuntimeError(
                "The sound-effects environment is missing. Install it again from "
                "Tools > Sound effects."
            )
        return py

    @classmethod
    def sidecar_python_hint(cls) -> "Path | None":
        from engines.moss_sfx.bootstrap import venv_python

        return venv_python()

    @classmethod
    def sidecar_script(cls) -> Path:
        from engines.moss_sfx.bootstrap import SFX_SIDECAR_SCRIPT

        return SFX_SIDECAR_SCRIPT

    @property
    def recv_timeout_s(self) -> float:
        # Cold load of 6 to 11 GB plus 100 flow-matching steps; progress frames
        # re-arm this deadline, so it only bounds silence.
        try:
            v = float(os.environ.get("OMNIVOICE_MOSS_SFX_RECV_TIMEOUT_S", "900"))
        except (TypeError, ValueError):
            return 900.0
        return max(30.0, v) if math.isfinite(v) else 900.0

    @property
    def sample_rate(self) -> int:
        return self._DEFAULT_SAMPLE_RATE

    @property
    def supported_languages(self) -> list[str]:
        return ["multi"]


_backend: "MossSfxBackend | None" = None
_backend_lock = threading.Lock()


def get_backend() -> MossSfxBackend:
    """The process-wide sound-effects backend (one sidecar, spawned lazily)."""
    global _backend
    with _backend_lock:
        if _backend is None:
            _backend = MossSfxBackend()
        return _backend


__all__ = [
    "DEFAULT_SECONDS", "MAX_PROMPT_CHARS", "MAX_SECONDS", "MIN_SECONDS",
    "MLX", "MODEL_REPO", "MODEL_REVISION", "MossSfxBackend", "SFX_WEIGHTS_BYTES", "get_backend", "host_support",
]
