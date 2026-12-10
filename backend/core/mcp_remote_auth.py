"""Opt-in Bearer gate for the mounted Streamable HTTP MCP transport."""

from __future__ import annotations

import os
from urllib.parse import urlsplit

from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from core.auth import is_loopback, master_header_valid, remote_api_key

_OPT_IN = "OMNIVOICE_MCP_REQUIRE_API_KEY"
_TRUE = frozenset({"1", "true", "yes", "on"})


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
        if scope["type"] != "http" or os.getenv(_OPT_IN, "").strip().lower() not in _TRUE:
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
                headers={"WWW-Authenticate": "Bearer"},
            )
        else:
            await self.app(scope, receive, send)
            return
        await response(scope, receive, send)
