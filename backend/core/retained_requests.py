"""Keep the answer to a long request for a client that may reload before it lands.

A request's result normally goes only to the connection that asked. A desktop
window that reloads mid-request (a renderer reload, the dev server reconnecting
after the computer slept) drops that connection, yet the handler runs on to the
end and its answer is thrown away: a 45-minute transcription finished and the
user never saw it.

A client opts in by sending ``X-VoiceStudio-Request-Id`` with a random id on a
POST. The response status and its JSON body are then kept here for a while,
whatever happened to the connection, and the reloaded client reads them from
``GET /system/requests/{id}``. ``DELETE`` on the same path cancels the request
if it is still running and forgets it, so a user's Cancel stops the work even
after the window that started it is gone.

Kept answers are user content (a transcript), so retention is narrow and lives
in memory only, never on disk or in logs: only ``RETAINABLE_PATHS``; only JSON
bodies up to ``MAX_BODY_BYTES`` each and ``MAX_TOTAL_BYTES`` together (a larger
or binary response is reported as finished without its body); at most
``MAX_ENTRIES`` entries, running ones included (further requests are simply not
retained); dropped ``RETENTION_SECONDS`` after they finish. A request the
route's authentication refuses (401/403) is not retained at all, nor is one
from a caller without the tier that reads the answer back.

Cancelling cannot interrupt a native decode call that is already running: the
engine stops at its next safe point, which may be the end of that call.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from starlette.types import ASGIApp, Message, Receive, Scope, Send

HEADER = b"x-voicestudio-request-id"
RETENTION_SECONDS = 3600.0
MAX_ENTRIES = 64
MAX_BODY_BYTES = 16 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
# Retention is an opt-in per route: any other POST may answer with secrets.
RETAINABLE_PATHS = frozenset({"/transcribe"})
# A client-generated random id: unguessable, so it also scopes who can read it.
_ID = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
CANCELLED_STATUS = 499


@dataclass
class RetainedRequest:
    id: str
    path: str
    started_at: float = field(default_factory=time.time)
    finished_at: Optional[float] = None
    status: Optional[int] = None
    json_body: bool = False
    chunks: list[bytes] = field(default_factory=list)
    size: int = 0
    overflow: bool = False
    cancelled: bool = False
    task: Optional[asyncio.Task] = None

    @property
    def running(self) -> bool:
        return self.finished_at is None

    def to_dict(self) -> dict:
        out: dict = {
            "id": self.id,
            "state": "running" if self.running else "cancelled" if self.cancelled else "done",
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }
        if not self.running and not self.cancelled:
            out["status"] = self.status
            body = None
            if self.json_body and not self.overflow:
                try:
                    body = json.loads(b"".join(self.chunks) or b"null")
                except ValueError:
                    body = None
            out["body_retained"] = body is not None
            out["body"] = body
        return out


_entries: dict[str, RetainedRequest] = {}


def _retained_bytes() -> int:
    return sum(len(chunk) for entry in _entries.values() for chunk in entry.chunks)


def _purge(now: Optional[float] = None, *, room_for: int = 0) -> None:
    now = time.time() if now is None else now
    for rid in [
        rid for rid, entry in _entries.items()
        if not entry.running and now - (entry.finished_at or now) > RETENTION_SECONDS
    ]:
        _entries.pop(rid, None)
    # Over the cap, the oldest finished entries go first; running ones stay.
    finished = sorted(
        (entry for entry in _entries.values() if not entry.running),
        key=lambda entry: entry.finished_at or 0.0,
    )
    total = _retained_bytes()
    while finished and (len(_entries) + room_for > MAX_ENTRIES or total > MAX_TOTAL_BYTES):
        oldest = finished.pop(0)
        total -= sum(len(chunk) for chunk in oldest.chunks)
        _entries.pop(oldest.id, None)


def _finish(entry: RetainedRequest) -> None:
    entry.finished_at = time.time()
    if _entries.get(entry.id) is not entry:
        return  # forgotten meanwhile
    if entry.status in (401, 403):
        _entries.pop(entry.id, None)
        return
    _purge()
    # An idle backend still lets go of the answer on time.
    asyncio.get_running_loop().call_later(RETENTION_SECONDS + 1, _purge)


def get(request_id: str) -> Optional[dict]:
    _purge()
    entry = _entries.get(request_id)
    return entry.to_dict() if entry else None


def forget(request_id: str) -> bool:
    """Cancel the request if it is running, and drop what was kept for it."""
    entry = _entries.pop(request_id, None)
    if entry is None:
        return False
    if entry.running and entry.task is not None and not entry.task.done():
        entry.cancelled = True
        entry.task.cancel()
    return True


def is_running(request_id: str) -> bool:
    entry = _entries.get(request_id)
    return bool(entry and entry.running)


def running_count() -> int:
    return sum(1 for entry in _entries.values() if entry.running)


def _route_path(scope: Scope) -> str:
    """The path the router matches: without the prefix of a reverse proxy."""
    path, root = str(scope.get("path") or ""), str(scope.get("root_path") or "").rstrip("/")
    return path[len(root):] if root and path.startswith(root + "/") else path


def _request_id(scope: Scope) -> Optional[str]:
    if (scope.get("type") != "http" or scope.get("method") != "POST"
            or _route_path(scope) not in RETAINABLE_PATHS):
        return None
    for name, value in scope.get("headers") or ():
        if name == HEADER:
            try:
                rid = value.decode("ascii")
            except UnicodeDecodeError:
                return None
            return rid if _ID.match(rid) else None
    return None


class RetainedRequestMiddleware:
    """Record the outcome of opted-in POSTs so a reloaded client can collect it."""

    def __init__(
        self, app: ASGIApp, can_collect: Callable[[Scope], bool] = lambda _scope: True,
    ) -> None:
        self.app = app
        # A caller that could not read the answer back (a credential-free Docker
        # client) keeps only its live connection: retaining its transcript would
        # hold it for nobody.
        self.can_collect = can_collect

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        rid = _request_id(scope)
        if rid is None or rid in _entries or not self.can_collect(scope):
            # A repeated id never overwrites the entry its first request owns.
            await self.app(scope, receive, send)
            return
        _purge(room_for=1)
        if len(_entries) >= MAX_ENTRIES:
            await self.app(scope, receive, send)
            return
        entry = RetainedRequest(id=rid, path=_route_path(scope))
        _entries[rid] = entry
        started = False

        async def capture(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                entry.status = int(message["status"])
                for name, value in message.get("headers") or ():
                    if name.lower() == b"content-type":
                        entry.json_body = value.split(b";")[0].strip().lower() == b"application/json"
            elif message["type"] == "http.response.body" and entry.json_body and not entry.overflow:
                chunk = message.get("body") or b""
                entry.size += len(chunk)
                if entry.size > MAX_BODY_BYTES:
                    entry.overflow = True
                    entry.chunks.clear()
                else:
                    entry.chunks.append(chunk)
                    # Running requests share the total budget too: older kept
                    # answers go first, then this one's body.
                    _purge()
                    if _retained_bytes() > MAX_TOTAL_BYTES:
                        entry.overflow = True
                        entry.chunks.clear()
            try:
                await send(message)
            except OSError:
                # The client left; the result is still kept for when it returns.
                pass

        task = asyncio.ensure_future(self.app(scope, receive, capture))
        entry.task = task
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            if not task.done():
                # This request itself is being cancelled (server shutdown): stop the work.
                task.cancel()
                entry.cancelled = True
                _finish(entry)
                raise
            if not entry.cancelled:
                raise
            # Cancelled through forget(): answer the original connection if it is
            # still listening, without letting the cancellation escape the server.
            entry.status = CANCELLED_STATUS
            _finish(entry)
            if not started:
                body = b'{"detail":"Cancelled"}'
                try:
                    await send({
                        "type": "http.response.start",
                        "status": CANCELLED_STATUS,
                        "headers": [(b"content-type", b"application/json"),
                                    (b"content-length", str(len(body)).encode())],
                    })
                    await send({"type": "http.response.body", "body": body})
                except OSError:
                    # The client left; there is nobody to tell about the cancel.
                    pass
            return
        except BaseException:
            # An unhandled error: the outer error middleware answers with a 500.
            if entry.status is None:
                entry.status = 500
                entry.json_body = True
                entry.chunks = [b'{"detail":"Internal Server Error"}']
            _finish(entry)
            raise
        _finish(entry)
