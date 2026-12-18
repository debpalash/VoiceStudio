"""Read Qwen checkpoint capabilities without importing either inference backend."""
import json
import os
from pathlib import Path

VARIANTS = ("base", "voice_design", "custom_voice")


def _checkpoint_config() -> dict:
    """Read the small local metadata file even when a rewrite preserved its timestamps."""
    path = os.environ.get("VOICESTUDIO_QWEN_CUDA_MODEL")
    if not path:
        return {}
    try:
        value = json.loads((Path(path) / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def checkpoint_variant() -> str | None:
    """``base`` / ``voice_design`` / ``custom_voice``; ``None`` for a type this
    runtime cannot generate with. A checkpoint that names no type is Base."""
    variant = _checkpoint_config().get("tts_model_type", "base")
    return variant if variant in VARIANTS else None
