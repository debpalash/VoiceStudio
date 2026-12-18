import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from core.mcp_remote_auth import McpRemoteBearerGate
from mcp_server import _BareMcpPath

_KEY = "fixture-only-deliberately-not-a-real-key"
_LOCAL = "http://127.0.0.1:3900"
_NETWORK = "https://studio.example.test"
_REMOTE = ("192.0.2.44", 12345)
_LOOPBACK = ("127.0.0.1", 12345)


def _request(peer, url, method="POST", path="/mcp/", **kwargs):
    async def tool(_request):
        return JSONResponse({"fixture": "transport reached"})

    outer = Starlette()
    inner = Starlette(routes=[Route("/", tool, methods=["GET", "POST", "DELETE"])])
    outer.mount("/mcp", McpRemoteBearerGate(inner))
    outer.router.routes.append(Route("/mcp", _BareMcpPath(outer.router)))
    with TestClient(outer, base_url=url, client=peer, follow_redirects=False) as client:
        return client.request(method, path, **kwargs)


@pytest.fixture
def keyed(monkeypatch):
    monkeypatch.setenv("OMNIVOICE_MCP_REQUIRE_API_KEY", "1")
    monkeypatch.setenv("OMNIVOICE_API_KEY", _KEY)


def test_opt_out_keeps_existing_transport_behavior(monkeypatch):
    monkeypatch.delenv("OMNIVOICE_MCP_REQUIRE_API_KEY", raising=False)
    assert _request(_REMOTE, _NETWORK).status_code == 200


def test_direct_loopback_is_unchanged(keyed):
    assert _request(_LOOPBACK, _LOCAL).status_code == 200


@pytest.mark.parametrize("peer", [_REMOTE, _LOOPBACK])
@pytest.mark.parametrize("path", ["/mcp", "/mcp/"])
@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
def test_remote_authority_needs_bearer_on_every_method(keyed, peer, path, method):
    denied = _request(peer, _NETWORK, method=method, path=path)
    assert denied.status_code == 401
    assert denied.headers["www-authenticate"] == "Bearer"
    accepted = _request(
        peer, _NETWORK, method=method, path=path,
        headers={"Authorization": f"Bearer {_KEY}"},
    )
    assert accepted.json() == {"fixture": "transport reached"}


def test_missing_key_fails_closed_for_remote_only(keyed, monkeypatch):
    monkeypatch.delenv("OMNIVOICE_API_KEY")
    assert _request(_REMOTE, _NETWORK).status_code == 503
    assert _request(_LOOPBACK, _LOCAL).status_code == 200


def test_network_call_requires_the_bearer_header(keyed):
    assert _request(_REMOTE, _LOCAL).status_code == 401
    assert _request(_REMOTE, _NETWORK, params={"api_key": _KEY}).status_code == 401
    assert _request(
        _REMOTE, _NETWORK, headers={"Authorization": "Bearer wrong", "X-OmniVoice-Pin": "111111"},
    ).status_code == 401
    assert _request(_LOOPBACK, _NETWORK, headers={"X-Forwarded-Host": "localhost"}).status_code == 401


@pytest.fixture
def mounted_transport(monkeypatch):
    from types import SimpleNamespace
    import mcp_server

    async def transport(_request):
        return JSONResponse({"fixture": "mounted transport reached"})

    stream_app = Starlette(routes=[Route("/", transport, methods=["POST"])])
    server = SimpleNamespace(
        streamable_http_app=lambda: stream_app,
        session_manager=object(),
        settings=SimpleNamespace(transport_security=object()),
    )
    monkeypatch.setattr(mcp_server, "create_mcp_server", lambda _app: server)
    app = Starlette()
    assert mcp_server.mount_mcp(app)
    return app


@pytest.mark.parametrize("path", ["/mcp", "/mcp/"])
def test_production_mount_wraps_the_transport(keyed, mounted_transport, path):
    with TestClient(
        mounted_transport, base_url=_NETWORK, client=_LOOPBACK, follow_redirects=False,
    ) as client:
        assert client.post(path).status_code == 401
        result = client.post(path, headers={"Authorization": f"Bearer {_KEY}"})
        assert result.json() == {"fixture": "mounted transport reached"}


def _production_auth_stack(app, monkeypatch):
    from core.browser_guard import BrowserGuardMiddleware
    from main import BearerKeyMiddleware, NetworkAccessMiddleware, _is_public_path

    monkeypatch.setenv("OMNIVOICE_ALLOWED_HOSTS", "studio.example.test")
    monkeypatch.delenv("OMNIVOICE_TRUSTED_NETWORKS", raising=False)
    app.add_middleware(NetworkAccessMiddleware)
    app.add_middleware(BearerKeyMiddleware)
    app.add_middleware(BrowserGuardMiddleware, is_public_path=_is_public_path)
    return app


@pytest.mark.parametrize(
    ("path", "root_path", "challenge"),
    [
        ("/mcp", "", "Bearer"),
        ("/mcp/", "", "Bearer"),
        ("/voicestudio/mcp", "/voicestudio", "Bearer"),
        ("/mcp-extra", "", None),
        ("/v1/audio/voices", "", None),
    ],
)
def test_outer_bearer_gate_challenges_only_mounted_mcp(
    keyed, monkeypatch, mounted_transport, path, root_path, challenge,
):
    app = _production_auth_stack(mounted_transport, monkeypatch)
    with TestClient(
        app, base_url=_NETWORK, client=_REMOTE, root_path=root_path, follow_redirects=False,
    ) as client:
        response = client.post(path)
        # Rejection is still owned by the outer API-key gate.
        assert response.status_code == 401
        assert response.json() == {"detail": "API key required"}
        assert response.headers.get("www-authenticate") == challenge
        if challenge:
            accepted = client.post(path, headers={"Authorization": f"Bearer {_KEY}"})
            assert accepted.json() == {"fixture": "mounted transport reached"}


@pytest.mark.parametrize("mounted", [False, True])
def test_no_challenge_when_mcp_is_unmounted_or_opted_out(
    keyed, monkeypatch, mounted_transport, mounted,
):
    if mounted:
        monkeypatch.delenv("OMNIVOICE_MCP_REQUIRE_API_KEY")
    app = _production_auth_stack(mounted_transport if mounted else Starlette(), monkeypatch)
    with TestClient(app, base_url=_NETWORK, client=_REMOTE) as client:
        response = client.post("/mcp/")
        assert response.status_code == 401
        assert "www-authenticate" not in response.headers
