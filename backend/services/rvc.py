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
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Optional

logger = logging.getLogger("omnivoice.rvc")


def rvc_config(*, require_enabled: bool = True) -> Optional[dict]:
    """Return RVC config dict, or None if disabled/unconfigured."""
    if require_enabled and os.environ.get("OMNIVOICE_RVC_ENABLED", "").strip().lower() not in ("1", "true", "yes"):
        return None
    model = os.environ.get("OMNIVOICE_RVC_MODEL", "").strip()
    if not model or not os.path.isfile(model):
        if require_enabled or model:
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
    try:
        return rvc_config() is not None
    except ValueError as exc:
        logger.warning("Invalid RVC environment settings: %s", exc)
        return False


_rvc_lock = threading.Lock()


def _readable_asset(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 0 and os.access(path, os.R_OK)
    except OSError:
        return False


def _rvc_inference_class():
    from rvc_python.infer import RVCInference  # type: ignore

    return RVCInference


def singing_model_config() -> dict:
    """The manually provisioned, pitch-aware singing model. Never fetch weights."""
    try:
        cfg = rvc_config(require_enabled=False)
    except ValueError as exc:
        raise LookupError("Invalid RVC parameters. Check your RVC environment settings.") from exc
    if cfg is None or not _readable_asset(Path(cfg["model_path"])):
        raise LookupError("Set OMNIVOICE_RVC_MODEL to a trusted trained singing voice .pth file.")
    if not (-24 <= cfg["pitch"] <= 24 and 0 <= cfg["index_rate"] <= 1
            and 0 <= cfg["filter_radius"] <= 10 and 0 <= cfg["protect"] <= 0.5
            and cfg["f0_method"] in ("rmvpe", "crepe", "pm", "harvest")):
        raise LookupError("Invalid RVC parameters. Check your RVC environment settings.")
    if cfg["index_path"] and not _readable_asset(Path(cfg["index_path"])):
        raise LookupError("OMNIVOICE_RVC_INDEX does not point to an installed index file.")
    try:
        spec = importlib.util.find_spec("rvc_python")
    except (ImportError, ValueError):
        spec = None
    if spec is None or not spec.submodule_search_locations:
        raise LookupError("Install rvc-python and its base models in the backend environment.")
    # The upstream constructor downloads any absent files in base_model.
    # Require all three before loading the engine to preserve offline use.
    assets = Path(next(iter(spec.submodule_search_locations))) / "base_model"
    if not all(_readable_asset(assets / name) for name in ("hubert_base.pt", "rmvpe.pt", "rmvpe.onnx")):
        raise LookupError("Install the RVC base models (HuBERT and RMVPE) before converting.")
    # Import-only probe, after checking every configured asset. In particular,
    # fairseq can be installed but fail to import on newer Python runtimes.
    # Never construct RVCInference or deserialize a checkpoint for availability.
    try:
        inference = _rvc_inference_class()
        if not all(callable(getattr(inference, method, None)) for method in ("load_model", "set_params", "infer_file")):
            raise ImportError("Missing RVC inference API")
    except Exception as exc:
        raise LookupError("The installed rvc-python runtime could not be imported. Check its dependency compatibility.") from exc
    return cfg


@lru_cache(maxsize=1)
def _load_engine(config_items: tuple):
    """Remember only a successfully initialized voice; an exception stays retryable."""
    cfg = dict(config_items)
    # rvc-python checks the literal "cpu" when configuring full precision.
    engine = _rvc_inference_class()(device="cpu")
    engine.load_model(cfg["model_path"], index_path=cfg["index_path"] or "")
    engine.set_params(
        f0method=cfg["f0_method"],
        f0up_key=cfg["pitch"],
        index_rate=cfg["index_rate"],
        filter_radius=cfg["filter_radius"],
        protect=cfg["protect"],
    )
    return engine


def _get_engine(cfg: Optional[dict] = None):
    """Lazy-import RVC under the caller's lock. Keep one configured voice loaded."""
    cfg = cfg if cfg is not None else rvc_config()
    if cfg is None:
        return None
    try:
        return _load_engine(tuple(sorted(cfg.items())))
    except Exception:
        logger.exception("Failed to initialise RVC engine")
        return None


@contextmanager
def _engine_lease():
    """Never strand a replacement pool behind an abandoned native call."""
    from services.inference_cancellation import raise_if_cancelled
    from services.model_manager import GpuPoolBusyError

    # Keep exclusive access even if the original caller has gone away. A
    # second client gets a retryable busy response (or a skipped-dub warning).
    for _ in range(10):
        raise_if_cancelled()
        if _rvc_lock.acquire(timeout=0.1):
            break
    else:
        raise_if_cancelled()
        raise GpuPoolBusyError("RVC is still processing another recording.")
    try:
        raise_if_cancelled()
        yield
    finally:
        _rvc_lock.release()


def apply_rvc(wav_path: str) -> str | None:
    """Apply RVC to a segment wav in place and return its path on success.

    Return None when disabled, unconfigured, or initialization or inference
    fails. The caller retains the original audio and handles busy exceptions.
    """
    if not is_enabled():
        return None
    with _engine_lease():
        engine = _get_engine()
        if engine is None:
            return None
        try:
            engine.infer_file(wav_path, wav_path)
        except Exception:
            logger.exception("RVC inference failed for %s", wav_path)
            return None
    return wav_path


def convert_singing(source_path: str, result_path: str, cfg: dict):
    """Convert a vocal recording into the configured trained voice, or fail.

    Explicit singing requests must never fall back to returning the input.
    """
    import numpy as np
    from services.audio_io import load_audio

    from services.inference_cancellation import raise_if_cancelled

    with _engine_lease():
        # Existing dub post-processing may use the same mutable engine instance.
        # Validate the offline asset requirement again just before initialization.
        if cfg != singing_model_config():
            raise LookupError("RVC setup changed. Retry singing conversion.")
        raise_if_cancelled()
        engine = _get_engine(cfg)
        raise_if_cancelled()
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
