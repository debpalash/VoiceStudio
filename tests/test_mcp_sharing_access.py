"""Check the real MCP mount as well as the persisted sharing choices."""
from contextlib import asynccontextmanager
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.types import ASGIApp

PATH = "/system/sharing/mcp"
HOST = "studio.test.ts.net"
LAN = "192.0.2.4"


@pytest.fixture
def app(monkeypatch, tmp_path, request):
    from api.routers import sharing
    from core import prefs
    from mcp_server import mount_mcp
    from services import network_share, tailscale

    @asynccontextmanager
    async def lifespan(app):
        async with app.state.mcp_session_manager.run():
            yield

    instance = FastAPI(lifespan=lifespan)
    instance.include_router(sharing.router)
    monkeypatch.setattr(prefs, "_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setattr(network_share, "_runtime", network_share._ShareRuntime())
    manual = getattr(request, "param", f"{HOST},{HOST}:*,{LAN}:*")
    monkeypatch.setenv("OMNIVOICE_MCP_ALLOWED_HOSTS", manual)
    monkeypatch.delenv("OMNIVOICE_MCP_OVER_TAILSCALE", raising=False)
    monkeypatch.delenv("OMNIVOICE_MCP_REQUIRE_API_KEY", raising=False)
    monkeypatch.setattr(tailscale, "status", lambda: {"running": True, "magic_dns_name": HOST})
    monkeypatch.setattr(tailscale, "_cli", lambda: "tailscale")
    monkeypatch.setenv("OMNIVOICE_PORT", "3900")
    config = {
        "TCP": {"443": {"HTTPS": True}},
        "Web": {f"{HOST}:443": {"Handlers": {"/": {"Proxy": "http://localhost:3900"}}}},
    }
    monkeypatch.setattr(tailscale, "_serve_config", lambda _cli: config)
    assert mount_mcp(instance)
    tailscale.refresh_mcp_hosts(instance)
    return instance


def _initialize(client, url, *, host=None):
    headers = {"Accept": "application/json, text/event-stream"}
    if host:
        headers["Host"] = host
    response = client.post(url, headers=headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                   "clientInfo": {"name": "sharing-test", "version": "1"}},
    })
    if response.status_code == 200:
        assert "serverInfo" in response.text
        headers["Mcp-Session-Id"] = response.headers["mcp-session-id"]
        assert client.delete(url, headers=headers).status_code == 200
    return response.status_code


@pytest.mark.parametrize("app,host", [
    (f"{HOST}:443", HOST), (f"{HOST}:*", HOST),
    (f"{HOST.upper()}:443", HOST.upper()), (f"{HOST.upper()}:*", HOST.upper()),
], indirect=["app"])
def test_manual_default_port_is_visible_and_can_be_disabled(app, host):
    with TestClient(app, base_url="http://localhost:3900", client=("127.0.0.1", 50000)) as client:
        url = f"https://{HOST}/mcp"
        assert _initialize(client, url, host=f"{host}:443") == 200
        assert client.get(PATH).json()["tailscale_serve"]
        assert client.put(PATH, json={"tailscale_serve": False}).status_code == 200
        assert _initialize(client, url, host=f"{host}:443") == 403


def test_explicit_off_overrides_manual_entries_but_keeps_local_mcp_and_web(app):
    from services import lan_listener, network_share

    lan = cast(ASGIApp, lan_listener.make_server(app, 3901, network_share.SHARE_BIND_HOST).config.app)

    @app.get("/web")
    def web():
        return {"ready": True}

    # Keep every request on the app's single MCP lifespan and event loop.
    async def dispatch(scope, receive, send):
        target = lan if (scope.get("server") or [None])[0] == LAN else app
        await target(scope, receive, send)

    with TestClient(dispatch, base_url="http://localhost:3900", client=("127.0.0.1", 50000)) as client:
        app.state.network_share = network_share._runtime.state = network_share.ShareState(True, 3901, "123456", [LAN])
        local, tail, share = "/mcp", f"https://{HOST}/mcp", f"http://{LAN}:3901/mcp/"
        assert client.get(PATH).json() == {"lan_share": True, "tailscale_serve": True}
        assert _initialize(client, tail) == 200
        assert client.put(PATH, json={"lan_share": True}).status_code == 200
        assert _initialize(client, share) == 200
        assert client.put(PATH, json={"lan_share": False}).status_code == 200
        assert _initialize(client, share) == 403
        assert client.get(f"http://{LAN}:3901/web").status_code == 200
        assert _initialize(client, tail) == 200
        assert client.put(PATH, json={"tailscale_serve": False}).status_code == 200
        assert _initialize(client, tail) == 403
        assert client.get(f"https://{HOST}/web").status_code == 200
        assert _initialize(client, local) == 200
        assert client.put(PATH, json={"tailscale_serve": True}).status_code == 200
        assert _initialize(client, tail) == 200
        assert _initialize(client, share) == 403


def test_existing_env_opt_in_is_default_until_explicitly_changed(app, monkeypatch):
    from core import prefs
    from services import tailscale

    monkeypatch.setenv("OMNIVOICE_MCP_OVER_TAILSCALE", "1")
    monkeypatch.delenv("OMNIVOICE_MCP_ALLOWED_HOSTS")
    tailscale.refresh_mcp_hosts(app)
    client = TestClient(app, base_url="http://localhost:3900", client=("127.0.0.1", 50000))
    assert client.get(PATH).json()["tailscale_serve"]
    assert client.put(PATH, json={"tailscale_serve": False}).status_code == 200
    assert prefs.get("mcp_sharing") == {"tailscale_serve": False}
    tailscale.refresh_mcp_hosts(app)
    assert not client.get(PATH).json()["tailscale_serve"]


def test_sharing_preferences_reject_remote_writes_and_invalid_values(app, monkeypatch):
    from core import prefs

    remote = TestClient(app, base_url="http://localhost:3900", client=("192.0.2.2", 50000))
    assert remote.put(PATH, json={"lan_share": False}).status_code == 403
    local = TestClient(app, base_url="http://localhost:3900", client=("127.0.0.1", 50000))
    assert local.put(f"https://{HOST}{PATH}", json={"tailscale_serve": True}).status_code == 403
    for invalid in ({}, {"tailscale_serve": "yes"}, {"unknown": True}):
        assert local.put(PATH, json=invalid).status_code == 422
    assert prefs.get("mcp_sharing") is None

    def fail_save(*args):
        raise OSError("private file path")

    monkeypatch.setattr(prefs, "update_mapping", fail_save)
    response = local.put(PATH, json={"lan_share": False})
    assert response.status_code == 500
    assert "private file path" not in response.text
    assert local.get(PATH).json()["lan_share"]


def test_disabled_before_serve_discovery_and_after_failed_autostart(app, monkeypatch):
    from core import prefs
    from mcp_server import mount_mcp
    from services import tailscale

    prefs.update_mapping("mcp_sharing", {"tailscale_serve": False})
    fresh = FastAPI(lifespan=app.router.lifespan_context)
    assert mount_mcp(fresh)
    monkeypatch.setattr(tailscale, "_serve_enable_locked", lambda port: {"ok": False})
    with TestClient(fresh) as client:
        assert _initialize(client, f"https://{HOST}/mcp") == 403
        assert not tailscale.serve_enable(app=fresh)["ok"]
        assert _initialize(client, f"https://{HOST}/mcp") == 403


def test_funnel_keeps_manual_magicdns_host_blocked(app, monkeypatch):
    from services import tailscale

    config = tailscale._serve_config("tailscale")
    config["AllowFunnel"] = {f"{HOST}:443": True}
    with TestClient(app, base_url="http://localhost:3900", client=("127.0.0.1", 50000)) as client:
        url = f"https://{HOST}/mcp"
        assert tailscale.refresh_mcp_hosts(app)
        assert _initialize(client, url) == 403
        with monkeypatch.context() as failed:
            failed.setattr(tailscale, "_serve_config", lambda _cli: None)
            assert not tailscale.refresh_mcp_hosts(app)
            assert _initialize(client, url) == 403
        config["AllowFunnel"].clear()
        assert tailscale.refresh_mcp_hosts(app)
        assert _initialize(client, url) == 200
        config["AllowFunnel"] = {f"{HOST}:443": True}
        assert client.put(PATH, json={"tailscale_serve": False}).status_code == 200
        assert client.put(PATH, json={"tailscale_serve": True}).status_code == 200
        assert _initialize(client, f"https://{HOST}/mcp") == 403


def test_remote_admin_session_can_change_sharing_with_csrf(app, monkeypatch):
    from services import admin_sessions

    master = "test-administrator-key-for-mcp-sharing"
    monkeypatch.setenv("OMNIVOICE_API_KEY", master)
    monkeypatch.setenv("OMNIVOICE_SERVER_MODE", "1")
    sessions = admin_sessions.AdminSessionStore()
    monkeypatch.setattr(admin_sessions, "admin_session_store", sessions)
    token = sessions.issue(master).token
    client = TestClient(app, base_url=f"https://{HOST}", client=("192.0.2.2", 50000))
    headers = {"Cookie": f"ov_session={token}", "Origin": f"https://{HOST}"}
    assert client.put(PATH, headers=headers, json={"lan_share": False}).status_code == 403
    headers["X-VoiceStudio-CSRF"] = "1"
    assert client.put(PATH, headers=headers, json={"lan_share": False}).status_code == 200
    assert client.put(PATH, headers={"Authorization": f"Bearer {token}"}, json={"lan_share": True}).status_code == 200
