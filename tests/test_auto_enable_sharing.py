"""Tests for opt-in auto-enable of LAN sharing and Tailscale serve on startup."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

from fastapi.testclient import TestClient


def test_sharing_auto_enable_endpoints(tmp_path, monkeypatch):
    from core import prefs
    from main import app

    monkeypatch.setattr(prefs, "_PREFS_PATH", str(tmp_path / "prefs.json"))
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000))

    r = client.get("/system/sharing/auto-enable")
    assert r.status_code == 200
    assert r.json() == {"lan_share": False, "tailscale_serve": False}

    r2 = client.put("/system/sharing/auto-enable", json={"lan_share": True})
    assert r2.status_code == 200
    assert r2.json() == {"lan_share": True, "tailscale_serve": False}

    r3 = client.put("/system/sharing/auto-enable", json={"tailscale_serve": True})
    assert r3.status_code == 200
    assert r3.json() == {"lan_share": True, "tailscale_serve": True}

    remote = TestClient(app, base_url="http://127.0.0.1", client=("10.0.0.5", 9999))
    assert remote.put("/system/sharing/auto-enable", json={"lan_share": False}).status_code in (401, 403)


def test_auto_enable_sharing_startup_hook(tmp_path, monkeypatch):
    import main
    from core import prefs
    from services import network_share, tailscale

    monkeypatch.setattr(prefs, "_PREFS_PATH", str(tmp_path / "prefs.json"))

    enable_lan = AsyncMock(return_value=network_share.ShareState(True, 3901, "123456", ["192.168.1.4"]))
    enable_ts = MagicMock(return_value={"ok": True, "url": "https://studio.tailnet.ts.net"})
    monkeypatch.setattr(network_share, "enable", enable_lan)
    monkeypatch.setattr(tailscale, "serve_enable", enable_ts)

    # Disabled by default -> no-op
    asyncio.run(main._auto_enable_sharing(main.app))
    enable_lan.assert_not_awaited()
    enable_ts.assert_not_called()

    # Enabled -> invokes both
    prefs.set_("auto_enable_lan_share", True)
    prefs.set_("auto_enable_tailscale_serve", True)
    asyncio.run(main._auto_enable_sharing(main.app))
    enable_lan.assert_awaited_once_with(main.app)
    enable_ts.assert_called_once_with(app=main.app, unless_stopped_after=tailscale.stop_count())


def test_auto_enable_sharing_is_non_fatal(tmp_path, monkeypatch):
    import main
    from core import prefs
    from services import network_share, tailscale

    monkeypatch.setattr(prefs, "_PREFS_PATH", str(tmp_path / "prefs.json"))
    prefs.set_("auto_enable_lan_share", True)
    prefs.set_("auto_enable_tailscale_serve", True)

    monkeypatch.setattr(network_share, "enable", AsyncMock(side_effect=RuntimeError("boom")))
    monkeypatch.setattr(tailscale, "serve_enable", MagicMock(return_value={"ok": False, "error": "not running"}))

    # Must not raise
    asyncio.run(main._auto_enable_sharing(main.app))


def test_a_stop_during_startup_keeps_tailscale_off(tmp_path, monkeypatch):
    """Stop pressed while startup is still busy (here, starting LAN) wins."""
    import main
    from core import prefs
    from services import network_share, tailscale

    monkeypatch.setattr(prefs, "_PREFS_PATH", str(tmp_path / "prefs.json"))
    prefs.set_("auto_enable_lan_share", True)
    prefs.set_("auto_enable_tailscale_serve", True)
    enabled = []
    monkeypatch.setattr(tailscale, "_serve_enable_locked", lambda port=None: enabled.append(port) or {"ok": True})
    monkeypatch.setattr(tailscale, "_serve_disable_locked", lambda port=None: {"ok": True})

    async def lan_then_user_stops(app):
        tailscale.serve_disable()  # the user's Stop, before startup reaches Tailscale
        return network_share.ShareState(True, 3901, "123456", [])

    monkeypatch.setattr(network_share, "enable", lan_then_user_stops)
    asyncio.run(main._auto_enable_sharing(main.app))
    assert enabled == []

    # Without a Stop, startup does enable it.
    monkeypatch.setattr(network_share, "enable", AsyncMock(return_value=network_share.ShareState(True, 3901, "1", [])))
    asyncio.run(main._auto_enable_sharing(main.app))
    assert enabled == [None]


def test_eager_startup_also_applies_the_saved_sharing_choices():
    """OMNIVOICE_EAGER_INIT=1 skips the deferred startup; it must run the hook itself."""
    import inspect
    import main

    source = inspect.getsource(main._application_lifespan)
    eager = source.split("if _EAGER:", 1)[1].split("else:", 1)[0]
    assert "_auto_enable_sharing(app)" in eager
