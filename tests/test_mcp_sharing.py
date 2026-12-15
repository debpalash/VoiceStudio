"""MCP allowlists follow sharing lifecycle and live preference changes."""
import asyncio
import json
import subprocess
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import prefs
from services import mcp_sharing, network_share, tailscale


@pytest.fixture
def sharing_app(tmp_path, monkeypatch):
    from api.routers.system import router

    monkeypatch.delenv("OMNIVOICE_MCP_OVER_TAILSCALE", raising=False)
    monkeypatch.delenv("OMNIVOICE_MCP_ALLOWED_HOSTS", raising=False)

    app = FastAPI()
    app.include_router(router)
    monkeypatch.setattr(prefs, "_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setattr(network_share, "_runtime", network_share._ShareRuntime())
    security = SimpleNamespace(allowed_hosts=["localhost:*"], allowed_origins=[])
    monkeypatch.setattr(app.state, "mcp_transport_security", security, raising=False)
    return app, security


@pytest.fixture
def serve_config(monkeypatch):
    config = {}
    monkeypatch.setattr(tailscale, "_cli", lambda: "tailscale")
    monkeypatch.setenv("OMNIVOICE_PORT", "3900")

    def run(args, **_kwargs):
        if args[1:] == ["status", "--json"]:
            payload = {
                "BackendState": "Running",
                "Self": {"DNSName": "example.ts.net."},
                "CertDomains": ["example.ts.net"],
            }
        elif args[1:] == ["serve", "status", "--json"]:
            payload = config
        else:
            if args[-1] == "off":
                config.clear()
            else:
                port = args[-2].split("=")[1]
                config.update({
                    "TCP": {port: {"HTTPS": True}},
                    "Web": {f"example.ts.net:{port}": {"Handlers": {"/": {"Proxy": args[-1]}}}},
                })
            payload = {}
        return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    return config


def _client(app):
    return TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))


@pytest.mark.parametrize("entry,lookup", [
    ("studio.ts.net", True), ("localhost:*, PC-1.Tail.ts.net:443 ", True), ("pc.tail.ts.net:*", True),
    ("pc.ts.net.other", False), ("https://pc.ts.net", False), ("other/pc.ts.net", False),
    ("bad@pc.ts.net", False), (".ts.net", False), ("pc..ts.net", False), ("-pc.ts.net", False),
    ("pc.ts.net:", False), ("pc.ts.net:abc", False), ("pc.ts.net:65536", False),
])
def test_tailnet_lookup_requires_a_manual_host_or_opt_in(sharing_app, monkeypatch, entry, lookup):
    monkeypatch.setenv("OMNIVOICE_MCP_ALLOWED_HOSTS", entry)
    assert mcp_sharing.needs_tailnet_lookup() is lookup
    monkeypatch.setenv("OMNIVOICE_MCP_OVER_TAILSCALE", "1")
    assert mcp_sharing.needs_tailnet_lookup()
    prefs.update_mapping("mcp_sharing", {"tailscale_serve": False})
    assert not mcp_sharing.needs_tailnet_lookup()


def test_tailscale_mcp_lifecycle(sharing_app, serve_config, monkeypatch):
    from mcp_server import create_mcp_server

    app, _ = sharing_app
    monkeypatch.setenv("OMNIVOICE_MCP_ALLOWED_HOSTS", "example.ts.net:*")
    security = create_mcp_server(app).settings.transport_security
    app.state.mcp_transport_security = security
    original_hosts = list(security.allowed_hosts)
    original_origins = list(security.allowed_origins)
    client = _client(app)
    path = "/system/sharing/mcp"

    assert client.post("/system/tailscale/enable").json()["ok"]
    assert security.allowed_hosts == original_hosts  # Manual wildcard, no automatic entries.
    assert client.get(path).json() == {"lan_share": True, "tailscale_serve": True}
    assert client.put(path, json={"tailscale_serve": True}).json()["tailscale_serve"]
    assert "example.ts.net" in security.allowed_hosts
    assert "https://example.ts.net" in security.allowed_origins
    for _ in range(2):
        assert client.post("/system/tailscale/enable").json()["ok"]
        assert security.allowed_hosts.count("example.ts.net") == 1
        assert security.allowed_hosts.count("example.ts.net:*") == 1

    assert client.put(path, json={"tailscale_serve": False}).status_code == 200
    assert serve_config  # Switching off MCP leaves the share running.
    assert security.allowed_hosts == original_hosts
    assert security.allowed_origins == original_origins

    assert client.put(path, json={"tailscale_serve": True}).status_code == 200
    assert client.post("/system/tailscale/disable").json()["ok"]
    assert security.allowed_hosts == original_hosts
    assert security.allowed_origins == original_origins
    assert client.post("/system/tailscale/enable").json()["ok"]
    assert "example.ts.net" in security.allowed_hosts


def test_tailscale_mcp_ignores_funnel(sharing_app, serve_config):
    app, security = sharing_app
    client = _client(app)
    assert client.post("/system/tailscale/enable").json()["ok"]
    serve_config["AllowFunnel"] = {"example.ts.net:443": True}
    assert client.put("/system/sharing/mcp", json={"tailscale_serve": True}).status_code == 200
    assert security.allowed_hosts == ["localhost:*"]


def test_tailscale_mcp_restores_running_serve_on_startup(sharing_app, serve_config):
    from main import _auto_enable_sharing

    app, security = sharing_app
    client = _client(app)
    assert client.post("/system/tailscale/enable").json()["ok"]
    serve_config["TCP"]["80"] = {"HTTP": True}
    serve_config["Web"]["example.ts.net:80"] = serve_config["Web"]["example.ts.net:443"]
    prefs.update_mapping("mcp_sharing", {"tailscale_serve": True})
    asyncio.run(_auto_enable_sharing(app))
    assert security.allowed_hosts == ["localhost:*", "example.ts.net", "example.ts.net:*"]
    assert set(security.allowed_origins) == {"http://example.ts.net", "https://example.ts.net"}


def test_lan_mcp_lifecycle(sharing_app, monkeypatch):
    app, security = sharing_app
    address = "192.0.2.42"

    class Server:
        started = True
        should_exit = False

        def __init__(self, _config):
            pass

        async def serve(self):
            while not self.should_exit:
                await asyncio.sleep(0)

    monkeypatch.setattr(network_share.uvicorn, "Server", Server)
    monkeypatch.setattr(network_share, "_find_free_port", lambda *_: 3901)
    monkeypatch.setattr(network_share, "lan_ipv4_addresses", lambda: [address])

    with _client(app) as client:
        path = "/system/sharing/mcp"
        assert client.put(path, json={"lan_share": False}).status_code == 200
        try:
            assert client.post("/system/network/enable").json()["enabled"]
            assert security.allowed_hosts == ["localhost:*"]
            security.allowed_origins.append(f"https://{address}:*")
            assert client.put(path, json={"lan_share": True}).json()["lan_share"]
            assert security.allowed_hosts.count(f"{address}:*") == 1
            assert f"http://{address}:*" in security.allowed_origins
            assert client.put(path, json={"lan_share": True}).status_code == 200
            assert security.allowed_hosts.count(f"{address}:*") == 1
            assert client.put(path, json={"lan_share": False}).status_code == 200
            assert network_share.get_state().enabled
            assert security.allowed_hosts == ["localhost:*"]
            assert security.allowed_origins == [f"https://{address}:*"]
            assert client.put(path, json={"lan_share": True}).status_code == 200
        finally:
            assert client.post("/system/network/disable").status_code == 200
        assert security.allowed_hosts == ["localhost:*"]
        assert security.allowed_origins == [f"https://{address}:*"]


def test_mcp_lan_hosts_exist_only_while_pin_gated_sharing_is_enabled():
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
