"""Windows: retry a model load that failed for a passing reason.

Two such reasons are recoverable without the user:

* another process (usually antivirus) held a model file open for a moment
  (WinError 5/32/33), so the same load succeeds seconds later;
* the load ran out of GPU, host or paging-file memory while idle models were
  still resident, so releasing them and loading once more can succeed.

Anything else, and every failure off Windows, is raised untouched.
"""
from __future__ import annotations

import logging
import sys
import time
from typing import Callable, TypeVar

logger = logging.getLogger("omnivoice.model")

T = TypeVar("T")

#: Waits before each extra attempt on a locked file.
LOCK_DELAYS_S = (1.0, 3.0)
# ERROR_ACCESS_DENIED, ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION.
_LOCK_WINERRORS = (5, 32, 33)
# The same codes as Rust (safetensors, tokenizers) spells them.
_LOCK_TEXT = ("[winerror 5]", "[winerror 32]", "[winerror 33]",
              "(os error 5)", "(os error 32)", "(os error 33)")


def _is_locked_file(error: BaseException) -> bool:
    from core.public_errors import _exception_chain

    return any(
        isinstance(exc, PermissionError)
        or getattr(exc, "winerror", None) in _LOCK_WINERRORS
        or any(marker in str(exc).lower() for marker in _LOCK_TEXT)
        for exc in _exception_chain(error)
    )


def _memory_class(error: BaseException) -> str:
    from core.failure import classify

    topic = classify(error)
    return topic if topic in (
        "GPU_OOM", "HOST_MEMORY_EXHAUSTED", "WINDOWS_PAGING_FILE_TOO_SMALL",
    ) else ""


def load_with_retry(
    load: Callable[[], T],
    *,
    reclaim: Callable[[BaseException], None],
    platform: str | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Call ``load``, retrying a locked file twice and a memory failure once.

    ``reclaim`` receives the memory failure and releases what it can.
    """
    if (platform or sys.platform) != "win32":
        return load()
    lock_delays = list(LOCK_DELAYS_S)
    reclaimed = False
    while True:
        try:
            return load()
        except Exception as exc:
            topic = _memory_class(exc)
            # Types and class names only: messages carry home-directory paths.
            if topic and not reclaimed:
                reclaimed = True
                logger.warning(
                    "Model load ran out of memory (%s); releasing idle models "
                    "and loading once more.", topic,
                )
                reclaim(exc)
            elif not topic and lock_delays and _is_locked_file(exc):
                delay = lock_delays.pop(0)
                logger.warning(
                    "A model file was locked or access was denied (%s), often "
                    "by antivirus; loading again in %.0f s.",
                    type(exc).__name__, delay,
                )
                sleep(delay)
            else:
                raise
