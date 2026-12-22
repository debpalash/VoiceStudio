"""Which runner serves the `omnivoice` engine: PyTorch (default) or MLX.

Setting `omnivoice_runner` = `pytorch` | `mlx` (env override
`OMNIVOICE_RUNNER`). With `mlx`, the engine id `omnivoice` is served by
`omnivoice-mlx` when that engine is available, its weights are installed and
its last load did not fail; otherwise it falls back to PyTorch with a warning. Default and unknown values mean PyTorch, so the
existing path is untouched unless the user opts in.
"""
from __future__ import annotations

import logging
import os
import threading

logger = logging.getLogger("omnivoice.runner")

RUNNERS = ("pytorch", "mlx")
MLX_ENGINE_ID = "omnivoice-mlx"
_warned: set[str] = set()
_warn_lock = threading.Lock()
_load_failed = threading.Event()


def configured_runner() -> str:
    from core import prefs

    value = str(prefs.resolve("omnivoice_runner", env="OMNIVOICE_RUNNER", default="pytorch"))
    value = value.strip().lower()
    return value if value in RUNNERS else "pytorch"


def mlx_available() -> tuple[bool, str]:
    """Whether this host can run MLX at all (not whether the weights are here)."""
    try:
        from services.tts_backend import get_backend_class

        return get_backend_class(MLX_ENGINE_ID).is_available()
    except Exception as exc:  # noqa: BLE001 - availability probe must never raise
        return False, str(exc)


def _weights_installed() -> bool:
    """A local folder, or a complete installed snapshot. Never downloads."""
    try:
        from engines.omnivoice_mlx.backend import DEFAULT_MODEL, MODEL_ENV

        target = os.environ.get(MODEL_ENV, "").strip() or DEFAULT_MODEL
        if os.path.exists(target):
            return True
        if target == DEFAULT_MODEL:
            from api.routers.setup.models import installed_snapshot_path

            return installed_snapshot_path(target) is not None
        from services.tts_backend import _installed_tts_snapshot

        _installed_tts_snapshot(target)
        return True
    except Exception:  # noqa: BLE001 - not installed, or unreadable cache
        return False


def mlx_blocker() -> str | None:
    """Why MLX cannot serve `omnivoice` now: a fixed code, None when it can.

    ``unavailable`` (host), ``not_installed`` (weights), ``load_failed`` (the
    last load raised; choosing MLX again or restarting retries it).
    """
    ok, why = mlx_available()
    if not ok:
        logger.debug("MLX unavailable: %s", why)
        return "unavailable"
    if not _weights_installed():
        return "not_installed"
    return "load_failed" if _load_failed.is_set() else None


def mark_load_failed(error_type: str) -> None:
    logger.warning("OmniVoice MLX failed to load (%s); `omnivoice` falls back to PyTorch",
                   error_type)
    _load_failed.set()


def reset_load_failure() -> None:
    _load_failed.clear()
    with _warn_lock:
        _warned.clear()


def _warn_once(why: str) -> None:
    with _warn_lock:
        if why in _warned:
            return
        _warned.add(why)
    logger.warning("omnivoice runner is mlx but %s cannot serve it (%s); using PyTorch",
                   MLX_ENGINE_ID, why)


def effective_engine_id(engine_id: str) -> str:
    """Map `omnivoice` to `omnivoice-mlx` when the MLX runner is chosen and usable."""
    if engine_id != "omnivoice" or configured_runner() != "mlx":
        return engine_id
    why = mlx_blocker()
    if why:
        _warn_once(why)
        return engine_id
    return MLX_ENGINE_ID
