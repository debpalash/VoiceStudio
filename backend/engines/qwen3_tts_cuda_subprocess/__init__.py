"""qwen3-tts on CUDA from its own venv (one-click install, #4694).

The CUDA Qwen3-TTS Base engine (``services.qwen_cuda``) used to run only
in-process, which meant installing ``faster-qwen3-tts`` into VoiceStudio's own
environment. That package pins its own ``transformers``/``accelerate``/torch,
so a manual install shadowed the server's stack and could break every other
engine. The Model Catalogue installer now gives it a venv under
``DATA_DIR/engines/qwen3-tts/``, and this class runs the model there in a
sidecar, so nothing it installs can touch the app.

The engine id stays ``qwen3-tts``. ``tts_backend._effective_backend_class``
resolves to this class once that venv exists and to the in-process
``QwenCUDABackend`` otherwise, so an existing manual install keeps working.

Weights: ``Qwen/Qwen3-TTS-12Hz-1.7B-Base`` at its pinned revision, downloaded
from its Model Catalogue row (generation never downloads), or a local
checkpoint folder in ``VOICESTUDIO_QWEN_CUDA_MODEL``.
"""
from __future__ import annotations

import math
import os
from pathlib import Path
from typing import TYPE_CHECKING

from services.subprocess_backend import SubprocessBackend

if TYPE_CHECKING:
    import torch  # noqa: F401

VENV_ENV_VAR = "OMNIVOICE_QWEN3_TTS_DIR"
MODEL_ENV_VAR = "VOICESTUDIO_QWEN_CUDA_MODEL"
DEFAULT_REPO = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"


def own_venv_python() -> "Path | None":
    """The venv the one-click installer made for Qwen3-TTS, if any."""
    from services.sidecar_install import engine_venv_python

    return engine_venv_python(VENV_ENV_VAR)


def local_model_dir() -> "str | None":
    """The checkpoint folder the sidecar will load, or None when absent.

    ``VOICESTUDIO_QWEN_CUDA_MODEL`` wins (an operator-provisioned folder).
    Otherwise the pinned catalogue download in the Hugging Face cache, looked
    up offline only.
    """
    configured = os.environ.get(MODEL_ENV_VAR, "").strip()
    if configured:
        return configured if (Path(configured) / "config.json").is_file() else None
    try:
        from huggingface_hub import snapshot_download

        from services.hf_revisions import revision_for

        path = snapshot_download(
            repo_id=DEFAULT_REPO, revision=revision_for(DEFAULT_REPO),
            local_files_only=True,
        )
    except Exception:  # noqa: BLE001 -- not downloaded (or unpinned): unavailable
        return None
    root = Path(path)
    needed = ("config.json", "model.safetensors", "speech_tokenizer/model.safetensors")
    return str(root) if all((root / name).is_file() for name in needed) else None


def _host_has_cuda() -> bool:
    try:
        from core.device_caps import detect_host_caps

        return str(detect_host_caps().family) == "cuda"
    except Exception:  # noqa: BLE001 -- a failed probe must not offer an engine that can only fail
        return False


class QwenCUDASubprocessBackend(SubprocessBackend):
    """Qwen3-TTS Base in a killable sidecar running the engine's own venv."""

    supports_float_transport = True
    supports_generation_seed = True

    id = "qwen3-tts"
    display_name = "Qwen3-TTS Base"
    supports_voice_design = False
    honours_speed = False
    supports_num_step = False
    supports_guidance_scale = False
    gpu_compat = ("cuda",)
    _DEFAULT_SAMPLE_RATE = 24_000

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        if own_venv_python() is None:
            return False, "Install Qwen3-TTS from Model Catalogue."
        if not _host_has_cuda():
            return False, "Qwen3-TTS Base needs an NVIDIA CUDA GPU."
        if local_model_dir() is None:
            return False, (
                "Qwen3-TTS weights not downloaded. Download the Qwen3-TTS 1.7B "
                f"Base row in Model Catalogue, or set {MODEL_ENV_VAR} to a local "
                "checkpoint folder."
            )
        return True, "ready"

    @classmethod
    def venv_python(cls) -> Path:
        py = own_venv_python()
        if py is None:
            raise RuntimeError(
                "Qwen3-TTS's environment is missing. Reinstall it from Model Catalogue."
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
        # A cold load reads ~4.3 GB; the sidecar heartbeats meanwhile.
        try:
            v = float(os.environ.get("OMNIVOICE_QWEN3_TTS_RECV_TIMEOUT_S", "900"))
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
        from services.qwen_cuda import QwenCUDABackend

        return list(QwenCUDABackend.languages)

    def model_folder(self) -> "str | None":
        return local_model_dir()

    def generate(self, text: str, **kw) -> "torch.Tensor":
        from services.tts_backend import TTSInputError

        if kw.get("speed", 1.0) != 1.0 or kw.get("duration") is not None:
            raise TTSInputError("Qwen3-TTS Base requires default speed and duration.")
        ref_audio, ref_text = kw.get("ref_audio"), kw.get("ref_text")
        blend_ref = kw.get("blend_ref_audio")
        if not ref_audio or (not ref_text and not blend_ref):
            raise TTSInputError("Qwen3-TTS Base requires a voice reference and transcript.")
        # Same 400 as the in-process engine, before the child loads 4 GB.
        if not os.path.isfile(os.fspath(ref_audio)) or not os.access(os.fspath(ref_audio), os.R_OK):
            raise TTSInputError("The reference audio file is missing or unreadable.")
        # Check the converted reference once, using the shared phone-audio
        # cache. Keep its lease until the worker has finished reading it.
        import soundfile as sf

        from core.voice_leases import VoiceFileLease
        from services.reference_wav import sidecar_reference_wav

        if blend_ref:
            for path in (ref_audio, blend_ref):
                try:
                    if os.path.getsize(path) > 128 * 1024 * 1024:
                        raise ValueError("oversized reference")
                    with sf.SoundFile(path) as clip:
                        if (not 8000 <= clip.samplerate <= 192000 or not 1 <= clip.channels <= 8
                                or not clip.samplerate <= len(clip) <= 75 * clip.samplerate
                                or len(clip) * clip.channels * 4 > 128 * 1024 * 1024):
                            raise ValueError("invalid reference duration or format")
                except (OSError, RuntimeError, ValueError) as exc:
                    raise TTSInputError("Voice blending needs two readable recordings of 1–75 seconds.") from exc

        with VoiceFileLease() as lease:
            ref_audio = sidecar_reference_wav(os.path.abspath(os.fspath(ref_audio)), lease=lease)
            try:
                with sf.SoundFile(ref_audio) as clip:
                    if not len(clip.read(1, dtype="float32")):
                        raise ValueError("empty reference")
            except (OSError, RuntimeError, ValueError) as exc:
                from services.tts_backend import reference_error

                raise reference_error("The reference audio file could not be decoded.", exc) from exc
            model_dir = local_model_dir()
            if model_dir is None:
                raise RuntimeError(self.is_available()[1])
            forwarded = {
                "ref_audio": os.path.abspath(os.fspath(ref_audio)),
                "ref_text": str(ref_text),
                "model_dir": model_dir,
                # The base class validates this against supported_languages and
                # sends the declared code; the sidecar maps it to Qwen's name.
                "language": kw.get("language"),
            }
            if blend_ref:
                blend_wav = sidecar_reference_wav(os.path.abspath(os.fspath(blend_ref)), lease=lease)
                forwarded.update(blend_ref_audio=blend_wav, blend_weight=float(kw["blend_weight"]))
            if kw.get("seed") is not None:
                forwarded["seed"] = int(kw["seed"])
            return super().generate(text, **forwarded)


    __all__ = [
        "DEFAULT_REPO", "MODEL_ENV_VAR", "QwenCUDASubprocessBackend", "VENV_ENV_VAR",
        "local_model_dir", "own_venv_python",
    ]
