"""Opt-in auto-enable of LAN sharing / Tailscale serve at startup."""
import asyncio
from types import SimpleNamespace

import pytest


@pytest.fixture
def auto_share():
    from services import auto_share as module

    return module


@pytest.fixture
def store(monkeypatch):
    from core import prefs

    data = {}
    monkeypatch.setattr(prefs, "get", lambda key, default=None: data.get(key, default))
    monkeypatch.setattr(prefs, "set_", lambda key, value: data.__setitem__(key, value))
    return data


@pytest.fixture
def calls(monkeypatch):
    from services import network_share, tailscale

    log = []

    async def fake_enable(app):
        log.append("lan")
        return SimpleNamespace(share_port=3901)

    def fake_serve():
        log.append("tailscale")
        return {"ok": True}

    monkeypatch.setattr(network_share, "enable", fake_enable)
    monkeypatch.setattr(tailscale, "serve_enable", fake_serve)
    return log


def test_default_is_off_and_enables_nothing(auto_share, store, calls):
    assert auto_share.settings() == {"lan": False, "tailscale": False}
    asyncio.run(auto_share.apply(object()))
    assert calls == []


def test_enabled_toggles_run_their_enable_paths(auto_share, store, calls):
    store[auto_share.LAN_PREF] = True
    store[auto_share.TAILSCALE_PREF] = True
    asyncio.run(auto_share.apply(object()))
    assert calls == ["lan", "tailscale"]


def test_only_the_chosen_toggle_runs(auto_share, store, calls):
    store[auto_share.TAILSCALE_PREF] = True
    asyncio.run(auto_share.apply(object()))
    assert calls == ["tailscale"]


def test_failures_are_logged_and_never_raise(auto_share, store, monkeypatch, caplog):
    from services import network_share, tailscale

    store[auto_share.LAN_PREF] = True
    store[auto_share.TAILSCALE_PREF] = True

    async def boom(app):
        raise OSError("no free port")

    monkeypatch.setattr(network_share, "enable", boom)
    monkeypatch.setattr(tailscale, "serve_enable", lambda: {"ok": False, "error": "not logged in"})
    with caplog.at_level("WARNING", logger="omnivoice.auto_share"):
        asyncio.run(auto_share.apply(object()))
    assert "no free port" in caplog.text
    assert "not logged in" in caplog.text
    assert "not enabled" in caplog.text


def test_non_boolean_pref_values_do_not_enable(auto_share, store, calls):
    store[auto_share.LAN_PREF] = "true"
    asyncio.run(auto_share.apply(object()))
    assert calls == []


def test_active_url_reports_the_serve_handler_for_this_backend(monkeypatch):
    from services import tailscale

    monkeypatch.setattr(tailscale, "_cli", lambda: "/usr/bin/tailscale")
    monkeypatch.setattr(
        tailscale, "status", lambda: {"running": True, "magic_dns_name": "box.ts.net"}
    )
    config = {
        "TCP": {"80": {"HTTP": True}},
        "Web": {"box.ts.net:80": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:3900"}}}},
    }
    monkeypatch.setattr(tailscale, "_serve_config", lambda cli: config)
    assert tailscale.active_url(3900) == "http://box.ts.net"
    assert tailscale.active_url(4000) == ""
