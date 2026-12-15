"""Opt-in PIN-protected LAN sharing on a separate port, leaving the main listener unchanged."""
import asyncio
import logging
import secrets
import socket

import psutil
import uvicorn

from services.lan_addresses import default_route_ipv4 as _default_route_ipv4, ranked_ipv4_addresses
from services.lan_listener import (
    ShareRuntime as _ShareRuntime, ShareState,
    accepts_connections as _accepts_connections, make_server, serve_share,
)
from services.network_endpoints import backend_auth_headers, backend_port, backend_self_url, share_port_base

__all__ = [
    "SHARE_BIND_HOST", "ShareState", "backend_auth_headers", "backend_port", "backend_self_url",
    "disable", "enable", "get_state", "lan_ipv4_addresses", "refresh_mcp_hosts", "rotate_pin",
    "self_check", "share_port_base",
]

logger = logging.getLogger("omnivoice.network_share")
_runtime = _ShareRuntime()


def lan_ipv4_addresses() -> list[str]:
    return ranked_ipv4_addresses(_default_route_ipv4(), psutil.net_if_addrs())


def _set_mcp_lan_hosts(app, addresses: list[str], *, enabled: bool) -> None:
    from services import mcp_sharing

    app.state.mcp_lan_enabled = enabled and mcp_sharing.lan_enabled()
    hosts = [f"{addr}:*" for addr in addresses] if app.state.mcp_lan_enabled else []
    mcp_sharing.update_allowlist(app, "lan", hosts)


async def refresh_mcp_hosts(app) -> None:
    """Apply a saved MCP preference without restarting the listener or rotating its PIN."""
    async with _runtime.lifecycle_lock:
        state = _runtime.state
        _set_mcp_lan_hosts(app, state.lan_addresses, enabled=state.enabled)


async def self_check(app) -> dict:
    """Refresh changed LAN addresses and probe the listener from this machine."""
    state = _runtime.state
    if not state.enabled or not state.share_port:
        return {"enabled": False, "bind_host": None, "share_port": None, "addresses": []}
    current = lan_ipv4_addresses()
    if current != state.lan_addresses:
        async with _runtime.lifecycle_lock:
            if _runtime.state.enabled and _runtime.state is state:
                state.lan_addresses = current
                _set_mcp_lan_hosts(app, current, enabled=True)
    port = state.share_port
    # Snapshot before awaiting, since another check may replace the addresses.
    addresses = list(state.lan_addresses)
    results = await asyncio.gather(*(_accepts_connections(address, port) for address in addresses))
    return {
        "enabled": True,
        "bind_host": SHARE_BIND_HOST,
        "share_port": port,
        "addresses": [{"address": addr, "listening": ok} for addr, ok in zip(addresses, results)],
    }


def _gen_pin() -> str:
    return f"{secrets.randbelow(900000) + 100000}"  # 100000-999999


# The opt-in share follows interface changes. Probe its exact bind address
# for collisions on any adapter. The probe closes without ever listening.
SHARE_BIND_HOST = "0.0.0.0"


def _find_free_port(base: int, tries: int = 20) -> int:
    for p in range(base, base + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((SHARE_BIND_HOST, p))
                return p
            except OSError:
                continue
    raise RuntimeError("no free share port available")


def get_state() -> ShareState:
    return _runtime.state


async def enable(app) -> ShareState:
    async with _runtime.lifecycle_lock:
        return await _enable(app)


def _publish_listener(app, server: uvicorn.Server, port: int, pin: str) -> ShareState:
    _runtime.server = server
    _runtime.state = ShareState(True, port, pin, lan_ipv4_addresses())
    app.state.network_share = _runtime.state
    _set_mcp_lan_hosts(app, _runtime.state.lan_addresses, enabled=True)
    return _runtime.state


async def _enable(app) -> ShareState:
    if _runtime.state.enabled:
        return _runtime.state
    port = _find_free_port(share_port_base())
    pin = _gen_pin()
    server = make_server(app, port, SHARE_BIND_HOST)
    _runtime.task = asyncio.create_task(serve_share(server))
    try:
        for _ in range(100):  # ~5s for the socket to bind
            if getattr(server, "started", False) or _runtime.task.done():
                break
            await asyncio.sleep(0.05)
    except asyncio.CancelledError:
        # Cancelled (shutdown, or a startup task torn down) before the listener
        # and its PIN were published: stop it, so 0.0.0.0 is never left serving
        # with no PIN and no handle for disable() to stop.
        server.should_exit = True
        _runtime.task.cancel()
        _runtime.server = _runtime.task = None
        _runtime.state = ShareState()
        raise
    if not getattr(server, "started", False):
        # Bind failed (e.g. the port was taken in the race after the
        # free-port probe). Tear down and stay Local — never report enabled
        # with a listener that isn't actually up (spec §7).
        server.should_exit = True
        try:
            await asyncio.wait_for(asyncio.shield(_runtime.task), timeout=2)
        except asyncio.CancelledError:
            if _runtime.task.done():
                _runtime.server = _runtime.task = None
                _runtime.state = ShareState()
                app.state.network_share = _runtime.state
            else:
                _publish_listener(app, server, port, pin)
            raise
        except Exception as exc:
            if _runtime.task.done():
                _runtime.server = _runtime.task = None
                _runtime.state = ShareState()
                app.state.network_share = _runtime.state
                raise RuntimeError("share listener failed to start") from exc
            _publish_listener(app, server, port, pin)
            logger.warning("Failed LAN listener startup could not be cleaned up")
            raise RuntimeError(
                "LAN share listener could not be stopped. Retry Disable before enabling again."
            ) from exc
        _runtime.server = _runtime.task = None
        raise RuntimeError("share listener failed to start")
    return _publish_listener(app, server, port, pin)


async def rotate_pin(app) -> ShareState:
    """Invalidate the old PIN and its cookies without restarting the listener."""
    async with _runtime.lifecycle_lock:
        state = _runtime.state
        if not state.enabled or not state.pin:
            raise RuntimeError("Network sharing is not enabled")
        # A redraw of the current PIN would leave the leaked value (and its
        # ov_pin cookies) valid while reporting a successful rotation.
        pin = _gen_pin()
        while pin == state.pin:
            pin = _gen_pin()
        rotated = ShareState(True, state.share_port, pin, list(state.lan_addresses))
        _runtime.state = rotated
        app.state.network_share = rotated
        # Forget lockouts and the passed set now rather than on the next PIN
        # comparison, so a guest locked out under the old PIN starts clean.
        from services.pin_guard import pin_guard

        pin_guard.reset()
        return rotated


async def disable(app) -> ShareState:
    async with _runtime.lifecycle_lock:
        if _runtime.server is not None:
            _runtime.server.should_exit = True
            if _runtime.task is not None:
                try:
                    await asyncio.wait_for(asyncio.shield(_runtime.task), timeout=5)
                except Exception as exc:
                    logger.warning("LAN share listener did not stop; retaining enabled state")
                    raise RuntimeError(
                        "LAN sharing could not be disabled. Retry after active connections close."
                    ) from exc
        _set_mcp_lan_hosts(app, [], enabled=False)
        _runtime.server = _runtime.task = None
        _runtime.state = ShareState()
        app.state.network_share = _runtime.state
        return _runtime.state
