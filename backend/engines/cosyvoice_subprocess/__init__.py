"""cosyvoice-subprocess: CosyVoice 3 from its own venv (one-click install).

The in-process engine needs CosyVoice importable from VoiceStudio's own
interpreter, which upstream's setup (its own Python 3.10 environment, pins
that conflict with the app's) never provides. The one-click installer clones a
reviewed CosyVoice commit and the Matcha-TTS code it vendors as a submodule
into ``DATA_DIR/engines/cosyvoice/``, builds a Python 3.11 venv from a trimmed
requirements list (``requirements.txt`` beside this file), downloads the
CosyVoice 3 weights, and this class runs the model there in a sidecar.

The engine id stays ``cosyvoice``. ``tts_backend._effective_backend_class``
resolves to this class once that venv exists, and to the in-process
``CosyVoiceBackend`` otherwise, so an existing source installation keeps
working as it did.
"""
from __future__ import annotations

import math
import os
from pathlib import Path

from services.expression import COSYVOICE_INLINE_TAGS, COSYVOICE_LANGUAGE_CODES
from services.subprocess_backend import SubprocessBackend

VENV_ENV_VAR = "OMNIVOICE_COSYVOICE_DIR"
#: Where the installer puts the CosyVoice 3 weights, inside the checkout.
MANAGED_MODEL_SUBDIR = "pretrained_models/Fun-CosyVoice3-0.5B"


def own_venv_python() -> "Path | None":
    """The venv the one-click installer made for CosyVoice, if any."""
    from services.sidecar_install import engine_venv_python

    return engine_venv_python(VENV_ENV_VAR)


class CosyVoiceSubprocessBackend(SubprocessBackend):
    """CosyVoice in a killable sidecar running the engine's own venv."""

    id = "cosyvoice"
    honours_speed = False  # generate() never reads speed
    display_name = "CosyVoice 3 (9 langs, zero-shot, instruct, Apache-2.0)"
    # The sidecar speaks the same protocol as the in-process backend, whose
    # generate() reads language/ref/instruct only — no quality knobs (#3654).
    supports_num_step = False
    supports_guidance_scale = False
    gpu_compat = ("cuda", "rocm", "cpu")
    catalogue_language_codes = COSYVOICE_LANGUAGE_CODES
    # prepare_cosyvoice_reference keeps the first 25 s of a reference (#4559).
    max_ref_seconds = 25.0
    ref_strategy = "head"
    # instruct + reference → inference_instruct2 (emotion, dialect, pace).
    instruct_directs_delivery = True
    # Without a reference the sidecar clones the bundled (female) prompt
    # clip; an instruct cannot change that timbre, so design is refused (#4723).
    supports_voice_design = False
    inline_tags = COSYVOICE_INLINE_TAGS
    _DEFAULT_SAMPLE_RATE = 24_000
    # The sidecar seeds its own torch RNG from the request (#3413): the
    # parent's torch.manual_seed never reaches another process.
    supports_generation_seed = True
    # Upstream's inference_vc: the source recording's speech tokens are kept
    # as they are and re-rendered with the reference voice, so timing and
    # rhythm stay the speaker's own (#3421).
    supports_voice_conversion = True
    #: Upstream's speech tokenizer refuses clips longer than 30 s; callers
    #: split longer sources (services.voice_conversion).
    max_vc_source_seconds = 30.0

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        if own_venv_python() is None:
            return False, (
                "cosyvoice package not installed. Install it from "
                "Model Catalogue → Engines."
            )
        return True, "ready"

    @classmethod
    def venv_python(cls) -> Path:
        py = own_venv_python()
        if py is None:
            raise RuntimeError(
                "CosyVoice's environment is missing. Reinstall it from "
                "Model Catalogue → Engines."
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
        # Loading the model and its text normalizers takes a while on a cold
        # start; the sidecar heartbeats progress frames meanwhile.
        try:
            v = float(os.environ.get("OMNIVOICE_COSYVOICE_RECV_TIMEOUT_S", "900"))
        except (TypeError, ValueError):
            return 900.0
        if not math.isfinite(v):  # reject inf/nan so the deadline can't be disabled
            return 900.0
        return max(30.0, v)

    @property
    def sample_rate(self) -> int:
        # The sidecar resamples to this rate if a model ever reports another.
        return self._DEFAULT_SAMPLE_RATE

    @property
    def supported_languages(self) -> list[str]:
        from services.tts_backend import CosyVoiceBackend

        return CosyVoiceBackend.supported_languages.fget(self)

    def generate(self, text: str, **kw):
        # Upstream refuses prompt audio over 30 s (#4559); cap it here, as the
        # in-process backend does, and drop the now-mismatched transcript.
        from services.tts_backend import prepare_cosyvoice_reference

        prepare_cosyvoice_reference(kw)
        return super().generate(text, **kw)

    def convert_voice(self, source_audio: str, *, ref_audio: str, seed=None):
        msg = {"op": "convert", "source_audio": str(source_audio), "ref_audio": str(ref_audio)}
        if seed is not None:
            msg["seed"] = int(seed)
        return self._exchange(msg, deadline_text="")

    @staticmethod
    def _resolved_model_dir() -> str:
        """The folder the sidecar loads: the same rule as ``main.py``."""
        return os.environ.get("OMNIVOICE_COSYVOICE_MODEL") or os.path.join(
            os.environ[VENV_ENV_VAR], *MANAGED_MODEL_SUBDIR.split("/")
        )

    def default_reference(self) -> str:
        # The sidecar's _DEFAULT_PROMPT_CLIP, in the checkout's own assets.
        return os.path.join(os.environ[VENV_ENV_VAR], "asset", "zero_shot_prompt.wav")

    def model_folder(self) -> str:
        return self._resolved_model_dir()

    def model_identity(self) -> str:
        # v1/v2/v3 share the one "cosyvoice" id; the folder name tells them
        # apart, as it does for the in-process engine.
        model_dir = os.environ.get("OMNIVOICE_COSYVOICE_MODEL") or MANAGED_MODEL_SUBDIR
        return os.path.basename(os.path.normpath(model_dir))


__all__ = [
    "CosyVoiceSubprocessBackend",
    "MANAGED_MODEL_SUBDIR",
    "VENV_ENV_VAR",
    "own_venv_python",
]
