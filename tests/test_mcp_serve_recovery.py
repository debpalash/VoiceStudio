"""An unreadable Serve configuration is distinct from a known empty share."""
import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

DNS = "studio.test.ts.net"
PATH = "/system/sharing/mcp"
STATUS = "/system/tailscale/status"
ACTIVE = {
    "TCP": {"443": {"HTTPS": True}},
    "Web": {f"{DNS}:443": {"Handlers": {"/": {"Proxy": "http://localhost:3900"}}}},
}


@pytest.fixture
def app(monkeypatch, tmp_path):
    from api.routers.system import router
    from core import prefs
    from services import tailscale

    monkeypatch.setattr(prefs, "_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("OMNIVOICE_PORT", "3900")
    monkeypatch.delenv("OMNIVOICE_MCP_ALLOWED_HOSTS", raising=False)
    monkeypatch.delenv("OMNIVOICE_MCP_OVER_TAILSCALE", raising=False)
    monkeypatch.setattr(tailscale, "status", lambda: {"running": True, "magic_dns_name": DNS})
    monkeypatch.setattr(tailscale, "_cli", lambda: "tailscale")
    monkeypatch.setattr(tailscale, "_serve_config", lambda _cli: ACTIVE)
    instance = FastAPI()
    instance.include_router(router)
    instance.state.mcp_transport_security = SimpleNamespace(allowed_hosts=["localhost:*"], allowed_origins=[])
    return instance


def _client(app):
    return TestClient(app, base_url="http://localhost:3900", client=("127.0.0.1", 50000))


@pytest.mark.parametrize("output,expected", [
    ("", None), ("Warning: version mismatch", None), ("[]", None), ("null\n", {}), ("{}", {}),
    ("Warning: version mismatch\nnull\n", {}),
])
def test_serve_status_requires_valid_json_even_after_success(monkeypatch, output, expected):
    from services import tailscale_cli

    result = SimpleNamespace(returncode=0, stdout=output)
    monkeypatch.setattr(tailscale_cli.subprocess, "run", lambda *args, **kwargs: result)
    assert tailscale_cli._serve_config("tailscale") == expected


def test_unreadable_config_defers_both_preferences_and_can_retry(app, monkeypatch):
    from core import prefs
    from services import tailscale

    client = _client(app)
    security = app.state.mcp_transport_security
    changes = {"lan_share": False, "tailscale_serve": True}
    monkeypatch.setattr(tailscale, "_serve_config", lambda _cli: None)
    response = client.put(PATH, json=changes)
    assert response.status_code == 503
    assert int(response.headers["Retry-After"]) > 0
    assert prefs.get("mcp_sharing") is None
    assert security.allowed_hosts == ["localhost:*"]
    assert client.get(PATH).json() == {"lan_share": True, "tailscale_serve": False}

    monkeypatch.setattr(tailscale, "_serve_config", lambda _cli: ACTIVE)
    assert client.put(PATH, json=changes).json() == changes
    assert DNS in security.allowed_hosts
    monkeypatch.setattr(tailscale, "_serve_config", lambda _cli: None)
    assert client.put(PATH, json={"tailscale_serve": True}).status_code == 503
    assert DNS in security.allowed_hosts  # Failed writes leave the previous state intact.
    assert client.put(PATH, json={"tailscale_serve": False}).status_code == 200
    assert security.allowed_hosts == ["localhost:*"]


def test_settings_distinguishes_unavailable_config_from_empty(app, monkeypatch):
    from services import tailscale

    client = _client(app)
    assert client.get(STATUS).json()["serving_url"] == f"https://{DNS}"
    monkeypatch.setattr(tailscale, "_serve_config", lambda _cli: None)
    assert client.get(STATUS).status_code == 503
    monkeypatch.setattr(tailscale, "_serve_config", lambda _cli: {})
    assert client.get(STATUS).json()["serving_url"] == ""
    assert client.put(PATH, json={"tailscale_serve": True}).status_code == 200
    assert app.state.mcp_transport_security.allowed_hosts == ["localhost:*"]


@pytest.mark.parametrize("code,output", [(1, ""), (0, "invalid"), (0, "{}")])
def test_unreadable_node_status_rejects_enable_but_allows_off(app, monkeypatch, code, output):
    from core import prefs
    from services import tailscale
    from services.tailscale_cli import read_status

    client = _client(app)
    monkeypatch.setattr(tailscale, "status", lambda: read_status("tailscale"))
    result = SimpleNamespace(returncode=code, stdout=output)
    monkeypatch.setattr(tailscale.subprocess, "run", lambda *args, **kwargs: result)
    assert client.put(PATH, json={"tailscale_serve": True}).status_code == 503
    assert prefs.get("mcp_sharing") is None
    assert client.get(STATUS).status_code == 503
    assert client.put(PATH, json={"tailscale_serve": False}).status_code == 200
    result.returncode, result.stdout = 0, '{"BackendState": "Stopped"}'
    assert client.put(PATH, json={"tailscale_serve": True}).status_code == 200


def test_background_stop_keeps_foreground_proxy_and_drops_stale_url(app, monkeypatch):
    from services import tailscale

    config = {
        **ACTIVE,
        "Foreground": {"session": {
            "TCP": {"8443": {"HTTPS": True}},
            "Web": {f"{DNS}:8443": ACTIVE["Web"][f"{DNS}:443"]},
        }},
    }
    monkeypatch.setattr(tailscale, "_serve_config", lambda _cli: config)
    monkeypatch.setattr(tailscale, "_stops", tailscale.stop_count())
    run = Mock(return_value={"ok": True})
    monkeypatch.setattr(tailscale, "_run", run)
    assert _client(app).put(PATH, json={"tailscale_serve": True}).status_code == 200
    security = app.state.mcp_transport_security
    assert len(security.allowed_origins) == 2
    assert tailscale.serve_disable(app=app)["ok"]
    run.assert_called_once_with(["tailscale", "serve", "--https=443", "off"])
    assert security.allowed_origins == [f"https://{DNS}:8443"]
    assert DNS in security.allowed_hosts


def test_failed_auto_enable_discovers_existing_share_once_and_respects_stop(app, monkeypatch):
    from core import prefs
    from main import _auto_enable_sharing
    from services import tailscale

    prefs.set_("auto_enable_tailscale_serve", True)
    prefs.update_mapping("mcp_sharing", {"tailscale_serve": True})
    attempt = Mock(return_value={"ok": False})
    monkeypatch.setattr(tailscale, "_serve_enable_locked", attempt)
    asyncio.run(_auto_enable_sharing(app))
    attempt.assert_called_once()
    security = app.state.mcp_transport_security
    assert DNS in security.allowed_hosts
    assert security.allowed_origins == [f"https://{DNS}"]

    before = tailscale.stop_count()
    monkeypatch.setattr(tailscale, "_stops", before)
    monkeypatch.setattr(tailscale, "_serve_disable_locked", lambda port: {"ok": True})
    assert tailscale.serve_disable(app=app)["ok"]
    assert not tailscale.serve_enable(app=app, unless_stopped_after=before)["ok"]
    assert DNS not in security.allowed_hosts
    attempt.assert_called_once()
