"""Optional RVC (Retrieval-based Voice Conversion) post-processing.

Disabled by default. Enable by setting env var OMNIVOICE_RVC_ENABLED=1 and providing:
  OMNIVOICE_RVC_MODEL   — path to .pth voice model
  OMNIVOICE_RVC_INDEX   — path to .index file (optional)

Parameters (with defaults matching voice-pro conventions):
  OMNIVOICE_RVC_PITCH       — semitone shift, -24..+24 (default 0)
  OMNIVOICE_RVC_INDEX_RATE  — 0..1 (default 0.7)
  OMNIVOICE_RVC_FILTER_RAD  — 0..10 (default 3)
  OMNIVOICE_RVC_PROTECT     — 0..0.5 (default 0.33)
  OMNIVOICE_RVC_F0_METHOD   — rmvpe|crepe|pm|harvest (default rmvpe)

The actual RVC library (rvc-python / lib-rvc) is not a hard dependency.
Dub post-processing is a no-op unless RVC is enabled and importable. Explicit
singing conversion uses the separately requested singing path and strict local
asset checks.
"""
from __future__ import annotations

import os
import logging
import importlib.util
import threading
from pathlib import Path
from typing import Optional

logger = logging.getLogger("omnivoice.rvc")


def rvc_config(*, require_enabled: bool = True) -> Optional[dict]:
    """Return RVC config dict, or None if disabled/unconfigured."""
    if require_enabled and os.environ.get("OMNIVOICE_RVC_ENABLED", "").strip().lower() not in ("1", "true", "yes"):
        return None
    model = os.environ.get("OMNIVOICE_RVC_MODEL", "").strip()
    if not model or not os.path.isfile(model):
        logger.warning("RVC enabled but OMNIVOICE_RVC_MODEL missing or invalid: %r", model)
        return None
    return {
        "model_path": model,
        "index_path": os.environ.get("OMNIVOICE_RVC_INDEX", "").strip() or None,
        "pitch": int(os.environ.get("OMNIVOICE_RVC_PITCH", "0")),
        "index_rate": float(os.environ.get("OMNIVOICE_RVC_INDEX_RATE", "0.7")),
        "filter_radius": int(os.environ.get("OMNIVOICE_RVC_FILTER_RAD", "3")),
        "protect": float(os.environ.get("OMNIVOICE_RVC_PROTECT", "0.33")),
        "f0_method": os.environ.get("OMNIVOICE_RVC_F0_METHOD", "rmvpe"),
    }


def is_enabled() -> bool:
    return rvc_config() is not None


_rvc_engine = None
_rvc_engine_config = None
_rvc_lock = threading.Lock()


def singing_model_config() -> dict:
    """The manually provisioned, pitch-aware singing model. Never fetch weights."""
    try:
        cfg = rvc_config(require_enabled=False)
    except ValueError as exc:
        raise LookupError("Invalid RVC parameters. Check your RVC environment settings.") from exc
    if cfg is None:
        raise LookupError("Set OMNIVOICE_RVC_MODEL to a trusted trained singing voice .pth file.")
    if cfg["index_path"] and not os.path.isfile(cfg["index_path"]):
        raise LookupError("OMNIVOICE_RVC_INDEX does not point to an installed index file.")
    spec = importlib.util.find_spec("rvc_python")
    if spec is None or not spec.submodule_search_locations:
        raise LookupError("Install rvc-python and its base models in the backend environment.")
    # The upstream constructor downloads any absent files in base_model.
    # Require all three before loading the engine to preserve offline use.
    assets = Path(next(iter(spec.submodule_search_locations))) / "base_model"
    if not all((assets / name).is_file() for name in ("hubert_base.pt", "rmvpe.pt", "rmvpe.onnx")):
        raise LookupError("Install the RVC base models (HuBERT and RMVPE) before converting.")
    return cfg


def _get_engine(cfg: Optional[dict] = None):
    """Lazy-import the RVC library. Returns None if not installed."""
    global _rvc_engine, _rvc_engine_config
    cfg = cfg if cfg is not None else rvc_config()
    if cfg is None:
        return None
    if _rvc_engine is not None and cfg == _rvc_engine_config:
        return _rvc_engine
    try:
        # rvc-python is the most common drop-in. Adapt here if a different lib is used.
        from rvc_python.infer import RVCInference  # type: ignore
    except Exception:
        logger.warning("RVC could not import rvc-python; skipping conversion.", exc_info=True)
        return None
    try:
        engine = RVCInference(device="cpu:0")
        engine.load_model(cfg["model_path"], index_path=cfg["index_path"] or "")
        engine.set_params(
            f0method=cfg["f0_method"],
            f0up_key=cfg["pitch"],
            index_rate=cfg["index_rate"],
            filter_radius=cfg["filter_radius"],
            protect=cfg["protect"],
        )
        _rvc_engine = engine
        _rvc_engine_config = cfg.copy()
        return engine
    except Exception:
        logger.exception("Failed to initialise RVC engine")
        return None


def apply_rvc(wav_path: str) -> str:
    """Apply RVC to a segment wav in place. Returns the same path.

    No-op when RVC is disabled, unconfigured, or the library is missing.
    Errors during inference are logged and swallowed (returns original path).
    """
    if not is_enabled():
        return wav_path
    with _rvc_lock:
        engine = _get_engine()
        if engine is None:
            return wav_path
        try:
            engine.infer_file(wav_path, wav_path)
        except Exception:
            logger.exception("RVC inference failed for %s", wav_path)
    return wav_path


def convert_singing(source_path: str, result_path: str, cfg: dict):
    """Convert a vocal recording into the configured trained voice, or fail.

    Explicit singing requests must never fall back to returning the input.
    """
    import numpy as np
    from services.audio_io import load_audio

    with _rvc_lock:
        # Existing dub post-processing may use the same mutable engine instance.
        # Validate the offline asset requirement again just before initialization.
        if cfg != singing_model_config():
            raise LookupError("RVC setup changed. Retry singing conversion.")
        engine = _get_engine(cfg)
        if engine is None:
            raise ValueError("The installed RVC engine could not load the singing voice model.")
        try:
            engine.infer_file(source_path, result_path)
            audio, sr = load_audio(result_path)
            if sr <= 0 or audio.numel() == 0 or not np.isfinite(audio.numpy()).all():
                raise ValueError("The converted audio was empty or invalid.")
        except Exception as exc:
            logger.exception("Singing voice conversion failed")
            raise ValueError("RVC could not convert this recording. Check the model and its dependencies.") from exc
        return audio.mean(dim=0, keepdim=True), sr
