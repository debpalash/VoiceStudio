"""Stop work for a client that has gone, on responses that are not streamed.

Starlette cancels a streaming response when its client disconnects. A plain
handler is never told: it kept rendering, holding the device for nobody.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import TypeVar

from starlette.requests import Request
from starlette.responses import Response

T = TypeVar("T")

# The HTTP stacks of the paired iPhone and Android apps.
_PHONE_AGENTS = ("cfnetwork/", "okhttp/")


class ClientGone(Exception):
    """The client disconnected before its work was done."""


class NoResponse(Response):
    """Send nothing: the connection this would answer is already closed."""

    async def __call__(self, scope, receive, send) -> None:
        return None


def _is_phone(request: Request) -> bool:
    """A phone drops its connection when it locks or switches app, and installed
    iPhone apps also give up after two silent minutes. The user is still there
    and finds the finished take in history."""
    agent = request.headers.get("user-agent", "").lower()
    return any(name in agent for name in _PHONE_AGENTS)


async def _gone(request: Request) -> None:
    # The body was read before the handler ran, so all that can still arrive
    # is the disconnect.
    while (await request.receive())["type"] != "http.disconnect":
        pass


async def run_while_connected(request: Request | None, work: Awaitable[T]) -> T:
    """Await ``work``; cancel it and raise :class:`ClientGone` on a disconnect.

    Work that finished is returned even if the client left at the same moment.
    ``request`` is None for a direct, in-process call. Phones are exempt
    (see :func:`_is_phone`): their work always runs to the end.
    """
    if request is None or _is_phone(request):
        return await work
    task = asyncio.ensure_future(work)
    watcher = asyncio.ensure_future(_gone(request))
    try:
        await asyncio.wait({task, watcher}, return_when=asyncio.FIRST_COMPLETED)
        # A watcher that broke knows nothing about the client: keep working.
        if task.done() or watcher.cancelled() or watcher.exception() is not None:
            return await task
        task.cancel()
        try:
            return await task
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise  # this request itself is being cancelled (shutdown)
            raise ClientGone from None
    finally:
        for pending in (task, watcher):
            if not pending.done():
                pending.cancel()
        # Never leave a second reader on the connection's receive channel, or
        # work whose cancellation nobody waited for.
        await asyncio.gather(task, watcher, return_exceptions=True)
