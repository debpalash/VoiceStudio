"""Read Qwen checkpoint capabilities without importing either inference backend."""
import json
import os
from pathlib import Path

VARIANTS = ("base", "voice_design", "custom_voice")


def read_checkpoint(path: str | None) -> dict | None:
    """Read the small local metadata file even when a rewrite preserved its timestamps."""
    if not path:
        # With no override, the managed worker supplies its own Base checkpoint.
        return {}
    try:
        value = json.loads((Path(path) / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def checkpoint_variant() -> str | None:
    """``base`` / ``voice_design`` / ``custom_voice``; ``None`` for a type this
    runtime cannot generate with. A checkpoint that names no type is Base."""
    return variant_from_config(checkpoint_config())


def checkpoint_config() -> dict | None:
    return read_checkpoint(os.environ.get("VOICESTUDIO_QWEN_CUDA_MODEL"))


def variant_from_config(config: dict | None) -> str | None:
    if config is None:
        return None
    variant = config.get("tts_model_type", "base")
    return variant if variant in VARIANTS else None
