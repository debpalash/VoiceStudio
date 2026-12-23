"""ZONOS3-Small (MLX, nvfp4): opt-in speech engine for 64 GB Apple Silicon Macs.

Zyphra's ZONOS3-Small (Apache-2.0), run through the MLX port in the open
upstream pull request Neywa-Labs/mlx-audio#1360. No mlx-audio release has it,
so the engine gets its own environment, installed on click at one reviewed
commit; the app's own mlx-audio is untouched. The 40 GB of weights come only
from the Model Catalogue row the user starts, and the sidecar loads that pinned
snapshot with the Hub offline: generation never downloads.

Scope: speech, voice cloning and voice description. The model's transcription,
translation, chat and sound generation are not exposed.

Apple Silicon only, so it is strictly opt-in and never a default or a fallback.
"""
from __future__ import annotations

import logging
import math
import os
import platform
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from services.subprocess_backend import SubprocessBackend

from . import zonos3_limits as limits

if TYPE_CHECKING:
    import torch  # noqa: F401

logger = logging.getLogger("omnivoice.zonos3_small")

ENGINE_ID = "zonos3-small"
VENV_ENV_VAR = "OMNIVOICE_ZONOS3_SMALL_DIR"
#: How the parent tells the sidecar which local snapshot to load.
MODEL_DIR_ENV = "OMNIVOICE_ZONOS3_SMALL_MODEL_DIR"


def _total_memory_bytes() -> int:
    import psutil

    return int(psutil.virtual_memory().total)


def host_support() -> tuple[bool, str]:
    """Whether this machine can run the engine at all."""
    if sys.platform != "darwin" or platform.machine().lower() != "arm64":
        return False, (
            "ZONOS3-Small runs on Apple Silicon Macs only (MLX). It is not "
            "available on Windows, Linux or Intel Macs."
        )
    release = platform.mac_ver()[0]
    if release and int(release.split(".")[0]) < 14:
        return False, "ZONOS3-Small needs macOS 14 or newer (its MLX runtime)."
    error = limits.memory_error(_total_memory_bytes())
    return (False, error) if error else (True, "")


def model_dir() -> Optional[Path]:
    """The complete pinned snapshot in the local Hub cache, or None. No network."""
    try:
        from huggingface_hub import try_to_load_from_cache

        config = try_to_load_from_cache(
            limits.REPO_ID, "config.json", revision=limits.REVISION
        )
        if not isinstance(config, str):
            return None
        root = Path(config).parent
        if all((root / name).is_file() for name in limits.REQUIRED_FILES):
            return root
    except Exception:  # noqa: BLE001 — an unreadable cache is "not installed"
        logger.warning("ZONOS3-Small model cache could not be read", exc_info=True)
    return None


def own_venv_python() -> Optional[Path]:
    """The interpreter of a completed one-click install, if there is one."""
    from services.sidecar_install import engine_venv_python

    return engine_venv_python(VENV_ENV_VAR)


class Zonos3SmallBackend(SubprocessBackend):
    """ZONOS3-Small in a killable sidecar running the engine's own venv.

    Cancellation, the idle reaper, unload and the receive watchdog are the
    :class:`SubprocessBackend` ones.
    """

    id = ENGINE_ID
    display_name = (
        "ZONOS3-Small (MLX nvfp4, Apple Silicon 64 GB, clone + design, "
        "44.1 kHz, Apache-2.0)"
    )
    supports_voice_design = True
    instruct_directs_delivery = True
    supports_generation_seed = True
    supports_float_transport = True
    supports_num_step = False
    supports_guidance_scale = False
    gpu_compat = ("mps",)
    max_ref_seconds = 240.0  # upstream's limit; the runtime reads no further
    ref_strategy = "head"
    _DEFAULT_SAMPLE_RATE = limits.SAMPLE_RATE
    # Nothing here talks to the Hub, so the child gets no token.
    parent_owned_env = ("HF_TOKEN", "YOUR_HF_TOKEN")

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        ok, why = host_support()
        if not ok:
            return False, why
        if own_venv_python() is None:
            return False, (
                "ZONOS3-Small is not installed. Install it from Model Catalogue."
            )
        if model_dir() is None:
            return False, (
                "ZONOS3-Small weights (40 GB) are not downloaded. Download them "
                "from the ZONOS3-Small row in Model Catalogue; generation never "
                "downloads."
            )
        return True, "ok (Apple Silicon, MLX)"

    @classmethod
    def venv_python(cls) -> Path:
        py = own_venv_python()
        if py is None:
            raise RuntimeError(
                "ZONOS3-Small's environment is missing. Reinstall it from "
                "Model Catalogue."
            )
        return py

    @classmethod
    def sidecar_python_hint(cls) -> "Path | None":
        return own_venv_python()

    @classmethod
    def sidecar_script(cls) -> Path:
        return Path(__file__).resolve().parent / "main.py"

    def extra_spawn_env(self) -> dict[str, str]:
        ok, why = host_support()
        if not ok:
            raise RuntimeError(why)
        snapshot = model_dir()
        if snapshot is None:
            raise RuntimeError(
                "ZONOS3-Small weights are not downloaded. Download them from "
                "Model Catalogue, then try again."
            )
        return {
            MODEL_DIR_ENV: str(snapshot),
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "PYTHONNOUSERSITE": "1",
            "PYTHONPATH": "",
        }

    @property
    def recv_timeout_s(self) -> float:
        """Silence tolerated from the sidecar, which heartbeats while it works."""
        try:
            v = float(os.environ.get("OMNIVOICE_ZONOS3_SMALL_RECV_TIMEOUT_S", "900"))
        except (TypeError, ValueError):
            return 900.0
        if not math.isfinite(v):
            return 900.0
        return max(30.0, v)

    @property
    def sample_rate(self) -> int:
        return self._DEFAULT_SAMPLE_RATE

    @property
    def supported_languages(self) -> list[str]:
        # The model reads the language from the text; it takes no language code.
        return ["multi"]

    def generate(self, text: str, **kw) -> "torch.Tensor":
        """Synthesize one utterance.

        Honoured: ``ref_audio`` (clone; 1 to 240 s), ``ref_text`` (optional),
        ``instruct``/``description`` (voice or delivery in words), ``seed``
        and ``speed`` (applied afterwards: the model has no speed control).
        """
        self._check_language(kw.get("language"))
        forwarded: dict = {}
        if kw.get("ref_audio"):
            forwarded["ref_audio"] = os.path.abspath(os.fspath(kw["ref_audio"]))
            if kw.get("ref_text"):
                forwarded["ref_text"] = kw["ref_text"]
        instruct = kw.get("instruct") or kw.get("description")
        if instruct:
            forwarded["instruct"] = str(instruct)
        if kw.get("seed") is not None:
            forwarded["seed"] = int(kw["seed"])
        # Checked before synthesis: a bad ``speed`` must not cost a full take.
        from services.tts_backend import _apply_speed, _speech_rate

        rate = _speech_rate(kw.get("speed"))
        audio = super().generate(text, **forwarded)
        return _apply_speed(audio, self.sample_rate, rate)


__all__ = ["Zonos3SmallBackend"]
