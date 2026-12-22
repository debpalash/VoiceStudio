"""Socket state and operations for the secondary PIN-protected listener."""
import asyncio
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Optional

import uvicorn
from starlette.responses import Response


@dataclass
class ShareState:
    enabled: bool = False
    share_port: Optional[int] = None
    pin: Optional[str] = None
    lan_addresses: list = field(default_factory=list)


@dataclass
class ShareRuntime:
    state: ShareState = field(default_factory=ShareState)
    server: Optional["uvicorn.Server"] = None
    task: Optional["asyncio.Task"] = None
    lifecycle_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def make_server(app, port: int, host: str) -> uvicorn.Server:
    async def lan_app(scope, receive, send) -> None:
        # Uvicorn can already accept traffic before enable() publishes the PIN.
        share = getattr(app.state, "network_share", None)
        if not (share and share.enabled and share.share_port == port and share.pin):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            else:
                await Response(status_code=403)(scope, receive, send)
            return
        await app({**scope, "voicestudio.lan_share": True}, receive, send)

    # lifespan="off": the main server already ran the app's startup/shutdown.
    # Re-running it here fails (MCP session manager is single-use) and uvicorn
    # then calls sys.exit() inside this task, which kills the whole backend.
    config = uvicorn.Config(
        lan_app, host=host, port=port, log_level="warning", lifespan="off"
    )
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None  # never hijack signals in-process
    return server


async def serve_share(server: "uvicorn.Server") -> None:
    """Run the share server, turning uvicorn's sys.exit() into an exception.

    ``uvicorn.Server.startup()`` calls ``sys.exit(STARTUP_FAILURE)`` when the
    port cannot be bound. Raised inside an asyncio task, that ``SystemExit``
    escapes ``run_forever()`` and takes the main server down with it, so
    ``_enable`` would never reach its "bind failed, stay Local" branch.
    """
    try:
        await server.serve()
    except SystemExit as exc:
        raise RuntimeError(
            f"share listener exited during startup (code {exc.code})"
        ) from exc


async def accepts_connections(address: str, port: int, timeout: float = 1.0) -> bool:
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(address, port), timeout=timeout
        )
    except (OSError, asyncio.TimeoutError):
        return False
    writer.close()
    # A peer reset during cleanup does not invalidate a successful connection.
    with suppress(OSError):
        await writer.wait_closed()
    return True
