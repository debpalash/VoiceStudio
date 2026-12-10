"""Opt-in Bearer gate for the mounted Streamable HTTP MCP transport."""

from __future__ import annotations

import os
from urllib.parse import urlsplit

from starlette._utils import get_route_path
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from core.auth import is_loopback, master_header_valid, remote_api_key

_OPT_IN = "OMNIVOICE_MCP_REQUIRE_API_KEY"
_TRUE = frozenset({"1", "true", "yes", "on"})
_BEARER_CHALLENGE = {"WWW-Authenticate": "Bearer"}


def _enabled() -> bool:
    return os.getenv(_OPT_IN, "").strip().lower() in _TRUE


def mounted_mcp_challenge_headers(scope: Scope) -> dict[str, str] | None:
    """Preserve the opt-in MCP challenge on API-key 401s before the mount."""
    if not _enabled():
        return None
    state = getattr(scope.get("app"), "state", None)
    if not getattr(state, "mcp_bearer_gate_mounted", False):
        return None
    path = get_route_path(scope)
    if path == "/mcp" or path.startswith("/mcp/"):
        return _BEARER_CHALLENGE
    return None


def _local_authority(conn: HTTPConnection) -> bool:
    # Serve can reach the backend through a loopback socket. Require a local
    # authority as well as a local peer before treating the call as local.
    # Do not trust caller-supplied forwarding headers.
    if not conn.client or not is_loopback(conn.client.host):
        return False
    hosts = conn.headers.getlist("host")
    if len(hosts) != 1:
        return False
    try:
        authority = urlsplit("//" + hosts[0])
        _ = authority.port  # reject malformed ports
        return (
            not authority.username
            and not authority.password
            and not authority.path
            and not authority.query
            and not authority.fragment
            and is_loopback(authority.hostname)
        )
    except ValueError:
        return False


class McpRemoteBearerGate:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not _enabled():
            await self.app(scope, receive, send)
            return
        conn = HTTPConnection(scope)
        if _local_authority(conn):
            await self.app(scope, receive, send)
            return
        if not remote_api_key():
            response = JSONResponse({"detail": "MCP API key is not configured"}, status_code=503)
        elif len(conn.headers.getlist("authorization")) != 1 or not master_header_valid(conn):
            response = JSONResponse(
                {"detail": "MCP Bearer key required"},
                status_code=401,
                headers=_BEARER_CHALLENGE,
            )
        else:
            await self.app(scope, receive, send)
            return
        await response(scope, receive, send)
