"""Let a paired phone pick up long work after it lost its connection.

A phone drops its request when it locks, changes network or waits too long,
and then sends the same request again. Starting over threw the first run away,
so on a poor connection a long video might never finish. A repeated request now
joins the run in progress, or collects the result that nobody received.

Only the phone apps repeat themselves this way. For every other client the same
request twice means "do it again", and it does. Results stay in memory only.
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

from starlette.requests import Request

from core.client_disconnect import is_phone

MAX_KEPT = 32

_running: dict[str, tuple[asyncio.Task, Callable[[], bool]]] = {}
_kept: dict[str, tuple[float, Any]] = {}


def _finished(key: str, task: asyncio.Task, keep_s: float, keep: Callable[[Any], bool]) -> None:
    if _running.get(key, (None,))[0] is task:
        del _running[key]
    # Reading the exception also marks it handled when no phone is left waiting.
    if task.cancelled() or task.exception() is not None or not keep(task.result()):
        return
    now = time.monotonic()
    for old in [k for k, (until, _) in _kept.items() if until <= now]:
        del _kept[old]
    _kept.pop(key, None)
    while len(_kept) >= MAX_KEPT:
        del _kept[next(iter(_kept))]
    _kept[key] = (now + keep_s, task.result())


async def run_once(
    request: Request | None,
    key: Callable[[], str],
    start: Callable[[], Awaitable[Any]],
    *,
    keep_s: float,
    joinable: Callable[[], bool] = lambda: True,
    keep: Callable[[Any], bool] = lambda _result: True,
    fresh: Callable[[Any], bool] = lambda _result: True,
) -> Any:
    """Run ``start()``, or give a phone the run or result its earlier request began.

    ``joinable`` says whether a run in progress is still wanted (not stopped),
    ``keep`` whether a result is worth keeping, and ``fresh`` whether a kept one
    still matches what is stored.
    """
    if request is None or not is_phone(request):
        return await start()
    name = key()
    until, result = _kept.get(name, (0.0, None))
    if until > time.monotonic() and fresh(result):
        return result
    _kept.pop(name, None)
    task, wanted = _running.get(name, (None, joinable))
    if task is None or task.done() or not wanted():
        task = asyncio.ensure_future(start())
        _running[name] = (task, joinable)
        task.add_done_callback(lambda done: _finished(name, done, keep_s, keep))
    # One phone leaving must not stop the run another request is waiting for.
    return await asyncio.shield(task)
