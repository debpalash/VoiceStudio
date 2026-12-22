"""Concrete crash-isolated faster-whisper backend and compatible base exports."""
from __future__ import annotations

import logging
import os
import sys
import tempfile
import wave
from pathlib import Path

from services.subprocess_backend import RECV_TIMEOUT_S as RECV_TIMEOUT_S
from services.subprocess_asr_base import (
    ASR_RECV_TIMEOUT_S, SubprocessASRBackend, SubprocessBackend,
)

logger = logging.getLogger("omnivoice.asr.subprocess")

# Re-exported for callers that still import the base classes from here.
__all__ = [
    "ASR_RECV_TIMEOUT_S", "COHERE_DEVICE_ENV", "COHERE_MODEL_PATH_ENV", "CohereTranscribeBackend",
    "RECV_TIMEOUT_S", "IsolatedFasterWhisperBackend", "SubprocessASRBackend", "SubprocessBackend",
]


class IsolatedFasterWhisperBackend(SubprocessASRBackend):
    """faster-whisper (CTranslate2) in a child process — opt-in.

    CTranslate2's GPU teardown can segfault (the endemic faster-whisper crash);
    running it isolated keeps that from killing the backend. Uses the PARENT
    venv (faster-whisper is already installed) — only the process boundary is
    new. Select with ``OMNIVOICE_ASR_BACKEND=faster-whisper-isolated``.
    """

    id = "faster-whisper-isolated"
    display_name = "Faster-Whisper (crash-isolated subprocess)"
    # Same engine as FasterWhisperBackend, so the same device support — the
    # sidecar picks cuda/cpu itself via `_device()`. Without this the registry
    # default ("cpu",) would dishonestly report cpu_only routing on CUDA hosts.
    gpu_compat = ("cuda", "cpu")

    @classmethod
    def runtime_gpu_compat(cls):
        from core.windows_rocm.ct2 import gpu_compatible

        return gpu_compatible()

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        """Require the sidecar and admit ROCm through a child before native imports."""
        from core.execstack import ensure_ctranslate2_loadable
        from core.windows_rocm.asr_isolation import availability_status as isolated_status
        from core.windows_rocm.ct2 import availability_status

        status = isolated_status()
        if status is None:
            status = availability_status()
        if status is not None:
            if not cls.sidecar_script().is_file():
                return False, "ASR sidecar script missing; reinstall VoiceStudio"
            return status

        ok, detail = ensure_ctranslate2_loadable()
        if not ok:
            return False, f"faster-whisper cannot load CTranslate2: {detail}"
        try:
            from core import import_probe
            from core.windows_rocm.ct2 import prepare_import

            prepare_import()
            import_probe.ensure_importable(
                "faster_whisper", prepare="core.windows_rocm.ct2:prepare_import"
            )
        except ImportError as e:
            return False, f"faster-whisper not installed: {e}"
        except Exception as e:  # noqa: BLE001 - native load failure / probe crash
            return False, f"faster-whisper failed to load ({type(e).__name__}): {e}"
        if not cls.sidecar_script().is_file():
            return False, f"ASR sidecar script missing at {cls.sidecar_script()}"
        # Same CTranslate2 engine, same cuDNN 8 requirement (#1371). Crash
        # isolation means a missing cuDNN 8 kills only the child — so instead of
        # a dead backend the user gets a sidecar that fails every transcribe
        # with no explanation. Report it here, where Model Catalogue shows it.
        from services.asr_backend import _ctranslate2_cudnn_ok

        return _ctranslate2_cudnn_ok()

    @classmethod
    def shares_parent_torch(cls) -> bool:
        return True

    @classmethod
    def venv_python(cls) -> Path:
        # faster-whisper lives in the parent venv — isolation is process-only.
        return Path(sys.executable)

    @classmethod
    def sidecar_script(cls) -> Path:
        return Path(__file__).resolve().parents[1] / "engines" / "_asr_sidecar" / "main.py"


#: Where the parent hands the sidecar the installed weights snapshot: the child
#: loads that local path and never downloads (engines/cohere_transcribe/main.py).
COHERE_MODEL_PATH_ENV = "OMNIVOICE_COHERE_MODEL_PATH"

#: The parent's own device answer (services.model_manager.get_best_device), so
#: an explicit CPU choice survives the process boundary; the child honours
#: "cpu" unconditionally and keeps "cuda"/"mps" only when its own torch build
#: confirms them, probing its host otherwise.
COHERE_DEVICE_ENV = "OMNIVOICE_COHERE_DEVICE"

_COHERE_NOT_INSTALLED = (
    "cohere-transcribe is not installed. Install it from Model Catalogue → Engines."
)


class CohereTranscribeBackend(SubprocessASRBackend):
    """Cohere Transcribe 2 Nano in its own-venv sidecar (issue #4814).

    transformers>=5.27 conflicts with the app's pinned 5.15.1, so the engine
    provisions its own venv (the CosyVoice shape) while speaking the ASR ops
    protocol (the faster-whisper-isolated shape). Weights ride the normal
    Model Catalogue snapshot: extra_spawn_env() resolves the installed
    snapshot directory and hands its path to the child, which loads offline.
    Select with ``OMNIVOICE_ASR_BACKEND=cohere-transcribe``.
    """

    id = "cohere-transcribe"
    display_name = "Cohere Transcribe 2 (Nano)"
    # Torch inference: the same model card API runs on CUDA, MPS and CPU. The
    # installer's Linux-AMD torch is the ROCm build, which answers torch.cuda;
    # on Windows the installer pins CPU torch regardless of the GPU family
    # (_rocm_index_url is Linux-only), so no ROCm claim there.
    gpu_compat = (
        ("cuda", "cpu") if os.name == "nt" else ("cuda", "rocm", "mps", "cpu")
    )
    # A stale shell export of either key would send the child to a snapshot or
    # device this parent never resolved; only this spawn may set them.
    parent_owned_env = (COHERE_MODEL_PATH_ENV, COHERE_DEVICE_ENV)

    @classmethod
    def _own_venv_python(cls) -> "Path | None":
        from services.sidecar_install import engine_venv_python

        return engine_venv_python("OMNIVOICE_COHERE_TRANSCRIBE_DIR")

    @classmethod
    def is_available(cls) -> tuple[bool, str]:
        if cls._own_venv_python() is None:
            return False, _COHERE_NOT_INSTALLED
        return True, "ready"

    @classmethod
    def venv_python(cls) -> Path:
        py = cls._own_venv_python()
        if py is None:
            raise RuntimeError(_COHERE_NOT_INSTALLED)
        return py

    @classmethod
    def sidecar_python_hint(cls) -> "Path | None":
        return cls._own_venv_python()

    @classmethod
    def sidecar_script(cls) -> Path:
        return Path(__file__).resolve().parents[1] / "engines" / "cohere_transcribe" / "main.py"

    def extra_spawn_env(self) -> dict[str, str]:
        from api.routers.setup.models import installed_snapshot_path
        from services.asr_backend import cohere_transcribe_model_id
        from services.model_manager import get_best_device

        path = installed_snapshot_path(cohere_transcribe_model_id())
        # The key is always sent: a resolver failure falls back to the family
        # that always runs, and an unknown family makes the child probe instead.
        try:
            device = str(get_best_device())
        except Exception:
            device = "cpu"
        # The child loads a local snapshot; it must never reach the Hub.
        env = {COHERE_DEVICE_ENV: device, "HF_HUB_OFFLINE": "1"}
        if path:
            env[COHERE_MODEL_PATH_ENV] = path
        return env

    def transcribe(self, audio_path: str, *, language: "str | None" = None, **kw) -> dict:
        """Decode with the app's validated local FFmpeg, then run the sidecar.

        ``language`` is named because callers only pass options they can see in
        the signature (``asr_backend.transcribe_request_kwargs``).

        The child only ever reads a 16 kHz mono WAV, so containers such as M4A
        work without a decoder in the engine's venv. Cancelling the request
        kills the child; the next call spawns a fresh one.
        """
        from services.asr_backend import _decode_audio_16k_mono
        from services.inference_cancellation import raise_if_cancelled

        samples = _decode_audio_16k_mono(audio_path)
        raise_if_cancelled()
        handle, pcm = tempfile.mkstemp(prefix="cohere-asr-", suffix=".wav")
        os.close(handle)
        try:
            with wave.open(pcm, "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(16000)
                wav.writeframes((samples * 32768.0).clip(-32768, 32767).astype("<i2").tobytes())
            try:
                return super().transcribe(pcm, language=language, **kw)
            except RuntimeError:
                raise_if_cancelled()  # the killed child is not an engine crash
                raise
        finally:
            try:
                os.unlink(pcm)
            except OSError:
                logger.debug("could not remove the temporary PCM file", exc_info=True)

    def _supervise(self):
        from services.inference_cancellation import supervise_child

        return supervise_child(self._proc)

    def supports_translation(self) -> bool:
        # Transcribe 2 transcribes only; the whisper task=translate contract
        # does not apply to this model.
        return False
