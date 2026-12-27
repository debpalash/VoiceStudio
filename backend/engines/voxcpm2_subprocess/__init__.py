"""voxcpm2-subprocess: VoxCPM2 from its own venv (one-click install).

VoxCPM2 used to run only in-process, which meant installing ``voxcpm``, and a
torch of its choosing, into VoiceStudio's own environment. The one-click
installer now gives it a venv under ``DATA_DIR/engines/voxcpm2/``, and this
class runs the model there in a sidecar, so nothing it installs can touch the
app or another engine.

The engine id stays ``voxcpm2``. ``tts_backend._effective_backend_class``
resolves to this class once that venv exists and to the in-process
``VoxCPM2Backend`` otherwise, so an install made with ``pip install voxcpm``
keeps working as it always has. What the app sees is the same: voice design,
48 kHz output, its own mastering, the same languages. The parent still
prepares the reference clip and trims the silent tail, as the in-process
engine does.
"""
from __future__ import annotations

import math
import os
from pathlib import Path
from typing import TYPE_CHECKING

from services.subprocess_backend import SubprocessBackend
from services.tts_backend import VoxCPM2Backend

if TYPE_CHECKING:
    import torch  # noqa: F401

VENV_ENV_VAR = "OMNIVOICE_VOXCPM2_DIR"


def own_venv_python() -> "Path | None":
    """The venv the one-click installer made for VoxCPM2, if any."""
    from services.sidecar_install import engine_venv_python

    return engine_venv_python(VENV_ENV_VAR)


class VoxCPM2SubprocessBackend(SubprocessBackend):
    """VoxCPM2 in a killable sidecar running the engine's own venv."""
    supports_float_transport = True
    supports_generation_seed = True

    id = "voxcpm2"
    honours_speed = False  # generate() never reads speed
    display_name = "VoxCPM2 (30 langs, studio 48 kHz, voice design)"
    supports_voice_design = True
    catalogue_language_codes = VoxCPM2Backend.catalogue_language_codes
    # Same [1, 64] inference_timesteps clamp as the in-process backend (#3654).
    num_step_range: tuple[int, int] = (1, 64)
    # Controllable cloning: instruct becomes the "(control)text" prefix.
    instruct_directs_delivery = True
    applies_own_mastering = True  # Its finished 48 kHz output bypasses apply_mastering().
    gpu_compat = ("cuda", "rocm", "mps", "cpu")
    _DEFAULT_SAMPLE_RATE = 48_000
    # Same reference handling as VoxCPM2Backend (prepare_voxcpm_reference caps
    # the clip to its first 30 s), so the same advertised truth (#2281). A
    # parity test pins every sidecar to its in-process class.
    max_ref_seconds = 30.0
    ref_strategy = "head"

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        if own_venv_python() is None:
            return False, (
                "voxcpm package not installed. Install it from Model Catalogue."
            )
        return True, "ready"

    @classmethod
    def venv_python(cls) -> Path:
        py = own_venv_python()
        if py is None:
            raise RuntimeError(
                "VoxCPM2's environment is missing. Reinstall it from "
                "Model Catalogue."
            )
        return py

    @classmethod
    def sidecar_script(cls) -> Path:
        return Path(__file__).resolve().parent / "main.py"

    @classmethod
    def sidecar_python_hint(cls) -> "Path | None":
        """Expose only the bootstrap-selected interpreter for routing metadata."""
        return own_venv_python()

    @property
    def recv_timeout_s(self) -> float:
        # A cold load downloads several GB of weights; the sidecar heartbeats
        # progress frames meanwhile (also while generating, so a slow CPU render is
        # not mistaken for a hang), and each one re-arms this deadline.
        try:
            v = float(os.environ.get("OMNIVOICE_VOXCPM2_RECV_TIMEOUT_S", "900"))
        except (TypeError, ValueError):
            return 900.0
        if not math.isfinite(v):  # reject inf/nan so the deadline can't be disabled
            return 900.0
        return max(30.0, v)

    @property
    def sample_rate(self) -> int:
        return self._DEFAULT_SAMPLE_RATE

    @property
    def supported_languages(self) -> list[str]:
        return list(self.catalogue_language_codes)

    def model_folder(self) -> "str | None":
        from .main import _DEFAULT_CHECKPOINT, cached_checkpoint

        return cached_checkpoint(os.environ.get("OMNIVOICE_VOXCPM_MODEL", _DEFAULT_CHECKPOINT))

    def first_use_models(self):
        from services.hf_revisions import revision_for
        from .main import _DEFAULT_CHECKPOINT

        if os.environ.get("OMNIVOICE_VOXCPM_MODEL", _DEFAULT_CHECKPOINT) != _DEFAULT_CHECKPOINT:
            return ()
        # The catalogue's copy, which cached_checkpoint() accepts too.
        return ((_DEFAULT_CHECKPOINT, revision_for(_DEFAULT_CHECKPOINT)),)

    def generate(self, text: str, **kw) -> "torch.Tensor":
        # The same preparation and finishing as VoxCPM2Backend.generate: the
        # reference clip is trimmed and capped here (the model no longer does
        # it), and the output's long silent tail is cut.
        self._check_language(kw.get("language"))
        from services.audio_dsp import trim_trailing_silence
        from services.tts_backend import prepare_voxcpm_reference

        prepare_voxcpm_reference(kw)
        wav = super().generate(text, **kw)
        return trim_trailing_silence(wav, self.sample_rate)


__all__ = ["VENV_ENV_VAR", "VoxCPM2SubprocessBackend", "own_venv_python"]
