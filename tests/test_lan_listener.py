"""Protect the PIN-gated listener before its port is published."""
from typing import cast

from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Route
from starlette.testclient import TestClient
from starlette.types import ASGIApp

from core.mcp_remote_auth import McpRemoteBearerGate
from services.lan_listener import make_server


def test_lan_mcp_is_closed_until_the_listener_is_ready(monkeypatch):
    monkeypatch.delenv("OMNIVOICE_MCP_REQUIRE_API_KEY", raising=False)

    async def ok(request):
        return Response(status_code=200)

    app = Starlette(routes=[Route("/", ok)])
    app.mount("/mcp", McpRemoteBearerGate(Starlette(routes=[Route("/", ok)])))
    server = make_server(app, 3901)
    assert server.config.lifespan == "off"

    # No share_port yet. Only the socket accepting the request distinguishes it.
    lan = TestClient(cast(ASGIApp, server.config.app))
    assert lan.get("/mcp/").status_code == 403
    assert lan.get("/").status_code == 200
    assert TestClient(app).get("/mcp/").status_code == 200
    app.state.mcp_lan_enabled = True
    assert lan.get("/mcp/").status_code == 200
