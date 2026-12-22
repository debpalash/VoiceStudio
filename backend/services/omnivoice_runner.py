"""Which runner serves the `omnivoice` engine: PyTorch (default) or MLX.

Setting `omnivoice_runner` = `pytorch` | `mlx` (env override
`OMNIVOICE_RUNNER`). With `mlx`, the engine id `omnivoice` is served by
`omnivoice-mlx` when that engine is available; otherwise it falls back to
PyTorch with one warning. Default and unknown values mean PyTorch, so the
existing path is untouched unless the user opts in.
"""
from __future__ import annotations

import logging
import threading

logger = logging.getLogger("omnivoice.runner")

RUNNERS = ("pytorch", "mlx")
MLX_ENGINE_ID = "omnivoice-mlx"
_warned = False
_warn_lock = threading.Lock()


def configured_runner() -> str:
    from core import prefs

    value = str(prefs.resolve("omnivoice_runner", env="OMNIVOICE_RUNNER", default="pytorch"))
    value = value.strip().lower()
    return value if value in RUNNERS else "pytorch"


def mlx_available() -> tuple[bool, str]:
    try:
        from services.tts_backend import get_backend_class

        return get_backend_class(MLX_ENGINE_ID).is_available()
    except Exception as exc:  # noqa: BLE001 - availability probe must never raise
        return False, str(exc)


def _warn_once(why: str) -> None:
    global _warned
    with _warn_lock:
        if _warned:
            return
        _warned = True
    logger.warning("omnivoice runner is mlx but %s is unavailable (%s); using PyTorch", MLX_ENGINE_ID, why)


def effective_engine_id(engine_id: str) -> str:
    """Map `omnivoice` to `omnivoice-mlx` when the MLX runner is chosen and usable."""
    if engine_id != "omnivoice" or configured_runner() != "mlx":
        return engine_id
    ok, why = mlx_available()
    if not ok:
        _warn_once(why)
        return engine_id
    return MLX_ENGINE_ID
