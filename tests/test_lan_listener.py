"""Protect the PIN-gated listener before its port is published."""
from types import SimpleNamespace
from typing import cast

import pytest
from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Route
from starlette.testclient import TestClient
from starlette.types import ASGIApp
from starlette.websockets import WebSocketDisconnect


def test_port_probe_skips_conflicts_and_never_listens(monkeypatch):
    from services import network_share

    probes = []

    def bind(sock, endpoint):
        probes.append((sock, endpoint))
        if endpoint[1] == 3901:
            raise OSError("address in use")

    def unexpected_listen(*args):
        raise AssertionError("a port probe must never accept connections")

    monkeypatch.setattr(network_share.socket.socket, "bind", bind)
    monkeypatch.setattr(network_share.socket.socket, "listen", unexpected_listen)
    assert network_share._find_free_port(3901) == 3902
    assert [endpoint for _, endpoint in probes] == [
        (network_share.SHARE_BIND_HOST, 3901), (network_share.SHARE_BIND_HOST, 3902),
    ]
    assert all(sock.fileno() == -1 for sock, _ in probes)


def test_lan_mcp_is_closed_until_the_listener_is_ready(monkeypatch):
    from core.mcp_remote_auth import McpRemoteBearerGate
    from services import network_share
    from services.lan_listener import make_server

    monkeypatch.delenv("OMNIVOICE_MCP_REQUIRE_API_KEY", raising=False)

    async def ok(request):
        return Response(status_code=200)

    app = Starlette(routes=[Route("/", ok)])
    app.mount("/mcp", McpRemoteBearerGate(Starlette(routes=[Route("/", ok)])))
    server = make_server(app, 3901, network_share.SHARE_BIND_HOST)
    assert server.config.lifespan == "off"

    # No share_port yet. Only the socket accepting the request distinguishes it.
    lan = TestClient(cast(ASGIApp, server.config.app))
    assert lan.get("/mcp/").status_code == 403
    assert lan.get("/").status_code == 403
    with pytest.raises(WebSocketDisconnect) as closed, lan.websocket_connect("/"):
        pytest.fail("unpublished listener accepted a websocket")
    assert closed.value.code == 1008
    app.state.network_share = network_share.ShareState(True, 3901)
    assert lan.get("/").status_code == 403
    app.state.network_share = network_share.ShareState(True, 3902, "123456")
    assert lan.get("/").status_code == 403
    app.state.network_share = network_share.ShareState(True, 3901, "123456")
    assert lan.get("/").status_code == 200
    assert lan.get("/mcp/").status_code == 403
    assert TestClient(app).get("/mcp/").status_code == 200
    app.state.mcp_lan_enabled = True
    assert lan.get("/mcp/").status_code == 200
    app.state.network_share = network_share.ShareState()
    assert lan.get("/").status_code == 403


def test_mcp_lan_hosts_exist_only_while_pin_gated_sharing_is_enabled():
    from services import network_share

    security = SimpleNamespace(
        allowed_hosts=["localhost:*", "10.0.0.9:*"],
        allowed_origins=["http://localhost:*", "http://10.0.0.9:*"],
    )
    app = SimpleNamespace(state=SimpleNamespace(mcp_transport_security=security))
    network_share._set_mcp_lan_hosts(app, ["192.168.1.42", "10.0.0.9"], enabled=True)
    assert "192.168.1.42:*" in security.allowed_hosts
    assert "http://192.168.1.42:*" in security.allowed_origins
    assert "https://10.0.0.9:*" in security.allowed_origins

    network_share._set_mcp_lan_hosts(app, [], enabled=False)
    # Entries supplied independently (for example through
    # OMNIVOICE_MCP_ALLOWED_HOSTS) survive the sharing lifecycle.
    assert security.allowed_hosts == ["localhost:*", "10.0.0.9:*"]
    assert security.allowed_origins == ["http://localhost:*", "http://10.0.0.9:*"]
