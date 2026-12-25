"""OmniVoice MLX engine — Apple-Silicon batch TTS via mlx-audio.

Lazy registry target (``engines.omnivoice_mlx`` -> ``OmniVoiceMLXBackend``),
same pattern as ``engines.omnivoice_gguf``: the mlx_audio import chain is
deferred until a caller actually instantiates the backend.
"""
from __future__ import annotations

from .backend import OmniVoiceMLXBackend  # re-export for _LAZY_REGISTRY

__all__ = ["OmniVoiceMLXBackend"]
