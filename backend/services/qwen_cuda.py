"""CUDA Qwen3-TTS engine for a locally provisioned checkpoint.

One engine id serves the three Qwen3-TTS checkpoint types that
``faster-qwen3-tts`` runs (#4695). The checkpoint's own ``config.json`` names
its type (``tts_model_type``), so the capabilities follow the folder in
``VOICESTUDIO_QWEN_CUDA_MODEL`` without loading weights:

* ``base``         — clones a reference clip plus its transcript;
* ``voice_design`` — builds a voice from a written description (``instruct``);
* ``custom_voice`` — the checkpoint's preset speakers (``voice``), with an
  optional delivery direction (``instruct``).
"""
from collections import OrderedDict
from contextlib import closing
from hashlib import sha256
from io import BytesIO
from typing import Any, Callable
import os
from pathlib import Path
from threading import Lock

import torch

from services.qwen_checkpoint import checkpoint_config, checkpoint_variant, read_checkpoint, variant_from_config
from services.tts_backend import TTSBackend, TTSInputError, reference_error

_VARIANT_NAMES = {
    "base": "Qwen3-TTS Base",
    "voice_design": "Qwen3-TTS VoiceDesign",
    "custom_voice": "Qwen3-TTS CustomVoice",
}


def checkpoint_speakers() -> list[str]:
    """A CustomVoice checkpoint's preset speakers, in the checkpoint's order."""
    return _speakers(checkpoint_config())


def _speakers(config: dict | None) -> list[str]:
    if not config or config.get("tts_model_type") != "custom_voice":
        return []
    talker = config.get("talker_config")
    speakers = talker.get("spk_id") if isinstance(talker, dict) else None
    return [name for name in speakers if isinstance(name, str)] if isinstance(speakers, dict) else []


def _accepts_direction(config: dict) -> bool:
    variant = config.get("tts_model_type")
    return variant == "voice_design" or (
        variant == "custom_voice" and config.get("tts_model_size") != "0b6"
    )


class _FromCheckpoint:
    """A class attribute read from the configured checkpoint on every access.

    Works on the class itself, which is how the engine catalogue reads
    capabilities (``getattr(cls, "supports_voice_design")``) without
    constructing an engine.
    """

    def __init__(self, read: Callable[[], Any]) -> None:
        self._read = read

    def __get__(self, instance: object, owner: type) -> Any:
        return self._read()


class QwenCUDABackend(TTSBackend):
    id = "qwen3-tts"
    display_name = _FromCheckpoint(lambda: _VARIANT_NAMES.get(checkpoint_variant() or "", "Qwen3-TTS"))
    gpu_compat = ("cuda",)
    supports_cloning = _FromCheckpoint(lambda: checkpoint_variant() == "base")
    supports_voice_design = _FromCheckpoint(lambda: checkpoint_variant() == "voice_design")
    # VoiceDesign and CustomVoice read ``instruct`` as a written direction.
    instruct_directs_delivery = _FromCheckpoint(lambda: _accepts_direction(checkpoint_config() or {}))
    PRESET_VOICES = _FromCheckpoint(checkpoint_speakers)
    DEFAULT_VOICE = _FromCheckpoint(lambda: next(iter(checkpoint_speakers()), None))
    # faster-qwen3-tts has no speed control; [slow]/[fast]/[emphasis] are refused.
    honours_speed = False
    supports_generation_seed = True
    supports_num_step = False
    supports_guidance_scale = False
    sample_rate = 24000
    languages = dict(en="English", de="German", fr="French", es="Spanish",
                     it="Italian", pt="Portuguese", ru="Russian", zh="Chinese",
                     ja="Japanese", ko="Korean")
    catalogue_language_codes = tuple(languages)

    def __init__(self):
        self._model = None
        self._prompts = OrderedDict()
        self._loaded_checkpoint = None
        self._lock = Lock()

    @property
    def supported_languages(self):
        return list(self.catalogue_language_codes)

    @classmethod
    def is_available(cls):
        from importlib.util import find_spec

        path = os.environ.get("VOICESTUDIO_QWEN_CUDA_MODEL")
        if not path or not (Path(path) / "config.json").is_file():
            return False, ("Set VOICESTUDIO_QWEN_CUDA_MODEL to a local Qwen3-TTS checkpoint "
                           "(Base, VoiceDesign or CustomVoice).")
        if checkpoint_variant() is None:
            return False, ("This Qwen3-TTS checkpoint type is not supported; use a Base, "
                           "VoiceDesign or CustomVoice checkpoint.")
        if not torch.cuda.is_available() or find_spec("faster_qwen3_tts") is None:
            return False, "Requires CUDA and faster-qwen3-tts."
        return True, "ready"

    def _ensure_loaded(self):
        path = os.environ.get("VOICESTUDIO_QWEN_CUDA_MODEL")
        config = read_checkpoint(path)
        if config is None or variant_from_config(config) is None:
            raise TTSInputError("Unreadable or unsupported Qwen3-TTS checkpoint configuration.")
        if self._model is not None and self._loaded_checkpoint == (path, config):
            return
        if not self._lock.acquire(blocking=False):
            from services.model_manager import GpuPoolBusyError

            raise GpuPoolBusyError(f"{self.display_name} is already generating speech.", retry_after=1)
        try:
            self._load_checkpoint(path, config)
        finally:
            self._lock.release()

    def _load_checkpoint(self, path: str | None, config: dict):
        # The generation lock protects both the engine and its prompt cache.
        if self._model is not None:
            if self._loaded_checkpoint == (path, config):
                return
            self.unload()
        if not path:
            raise TTSInputError("Set VOICESTUDIO_QWEN_CUDA_MODEL to a local Qwen3-TTS checkpoint.")
        from faster_qwen3_tts import FasterQwen3TTS

        engine = FasterQwen3TTS.from_pretrained(path, local_files_only=True)
        if read_checkpoint(path) != config:
            raise TTSInputError("Qwen3-TTS checkpoint changed during loading. Retry generation.")
        model = engine.model.model
        # Only Base encodes reference prompts, using the main model dtype.
        encoder = getattr(model, "speaker_encoder", None)
        if encoder is not None:
            encoder.to(dtype=model.dtype)
        self._model = engine
        self._loaded_checkpoint = (path, config)

    def unload(self):
        self._prompts.clear()
        self._loaded_checkpoint = None
        super().unload()

    def can_stream(self, **kw):
        return kw.get("speed", 1.0) == 1.0 and kw.get("duration") is None

    def _clone_request(self, ref_audio: str | Path | None, ref_text: str | None) -> tuple[bytes, tuple[bytes, str]]:
        """Read and key a Base reference before taking the engine."""
        if not ref_audio or not ref_text:
            raise TTSInputError("Qwen3-TTS Base requires a voice reference and transcript.")
        try:
            audio = Path(ref_audio).read_bytes()
        except OSError as exc:
            raise reference_error("The reference audio file is missing or unreadable.", exc) from exc
        return audio, (sha256(audio).digest(), ref_text)

    def _clone_stream(self, text: str, language: str, audio: bytes, key: tuple[bytes, str], ref_text: str) -> Any:
        import soundfile as sf

        if key not in self._prompts:
            try:
                samples, rate = sf.read(BytesIO(audio), dtype="float32", always_2d=True)
            except (ValueError, sf.LibsndfileError) as exc:
                raise reference_error("The reference audio file could not be decoded.", exc) from exc
            self._prompts[key] = self._model.model.create_voice_clone_prompt(
                ref_audio=(samples.mean(axis=1), rate), ref_text=ref_text,
            )
            if len(self._prompts) > 8:
                self._prompts.popitem(last=False)
        self._prompts.move_to_end(key)
        return self._model.generate_voice_clone_streaming(
            text=text, language=language, voice_clone_prompt=self._prompts[key],
            chunk_size=8, non_streaming_mode=True,
        )

    def stream_audio(self, text, *, ref_audio=None, ref_text=None, language=None,
                     seed=None, **kw):
        import numpy as np

        path = os.environ.get("VOICESTUDIO_QWEN_CUDA_MODEL")
        config = read_checkpoint(path)
        variant = variant_from_config(config)
        if config is None or variant is None:
            raise TTSInputError("Unreadable or unsupported Qwen3-TTS checkpoint configuration.")
        instruct = (kw.get("instruct") or "").strip() or None
        if variant != "base" and (ref_audio or ref_text):
            raise TTSInputError("Cloning a saved reference requires Qwen3-TTS Base.")
        if variant == "custom_voice" and instruct and not _accepts_direction(config):
            raise TTSInputError("This CustomVoice checkpoint cannot apply a delivery direction.")
        speaker = None
        clone_request = None
        blend_ref = kw.get("blend_ref_audio")
        if blend_ref and (variant != "base" or not ref_audio):
            raise TTSInputError("Voice blending requires two recordings and Qwen3-TTS Base.")
        if variant == "base" and not blend_ref:
            clone_request = self._clone_request(ref_audio, ref_text)
        elif variant == "voice_design" and not instruct:
            raise TTSInputError("Qwen3-TTS VoiceDesign needs a description of the voice.")
        elif variant == "custom_voice":
            speakers = _speakers(config)
            speaker = kw.get("voice") or next(iter(speakers), None)
            if speaker not in speakers:
                raise TTSInputError(
                    "Pick one of this Qwen3-TTS CustomVoice checkpoint's voices: "
                    + ", ".join(speakers) + ".")
        code = self._check_language(language)
        language_name = self.languages.get(code, "Auto")
        # A native response can hold the engine across network writes.
        # Buffered callers must not park the shared GPU worker behind it.
        if not self._lock.acquire(blocking=False):
            from services.model_manager import GpuPoolBusyError

            raise GpuPoolBusyError(f"{self.display_name} is already generating speech.", retry_after=1)
        try:
            self._load_checkpoint(path, config)
            with torch.random.fork_rng(devices=[0], enabled=seed is not None):
                if seed is not None:
                    torch.manual_seed(seed)
                if blend_ref:
                    from engines.qwen3_tts_cuda_subprocess.main import blended_speaker_prompt

                    prompt = blended_speaker_prompt(self._model, ref_audio, blend_ref,
                                                    float(kw["blend_weight"]), self._prompts)
                    chunks = self._model.generate_voice_clone_streaming(
                        text=text, language=language_name, voice_clone_prompt=prompt,
                        chunk_size=8, non_streaming_mode=True,
                    )
                elif clone_request is not None:
                    audio, key = clone_request
                    chunks = self._clone_stream(text, language_name, audio, key, ref_text)
                elif variant == "voice_design":
                    chunks = self._model.generate_voice_design_streaming(
                        text=text, instruct=instruct, language=language_name,
                        chunk_size=8, non_streaming_mode=True,
                    )
                else:
                    chunks = self._model.generate_custom_voice_streaming(
                        text=text, speaker=speaker, language=language_name,
                        instruct=instruct, chunk_size=8, non_streaming_mode=True,
                    )
                with closing(chunks):
                    for audio_chunk, rate, _ in chunks:
                        if rate != self.sample_rate:
                            raise RuntimeError(f"Unexpected Qwen sample rate {rate}")
                        if len(audio_chunk):
                            yield torch.from_numpy(
                                np.array(audio_chunk, dtype=np.float32, copy=True)).reshape(1, -1)
        finally:
            self._lock.release()

    def generate(self, text, **kw):
        if not self.can_stream(**kw):
            raise TTSInputError(f"{self.display_name} requires default speed and duration.")
        chunks = list(self.stream_audio(text, **kw))
        if not chunks:
            raise RuntimeError(f"{self.display_name} produced no audio.")
        return torch.cat(chunks, dim=-1)
