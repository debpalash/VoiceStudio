"""Opt-in auto-enable of LAN sharing / Tailscale serve at startup."""
import asyncio
from types import SimpleNamespace

import pytest

from core import prefs
from services import auto_share, network_share, tailscale


@pytest.fixture
def store(monkeypatch):
    data = {}
    monkeypatch.setattr(prefs, "get", lambda key, default=None: data.get(key, default))
    monkeypatch.setattr(prefs, "set_", lambda key, value: data.__setitem__(key, value))
    return data


@pytest.fixture
def calls(monkeypatch):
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


def test_default_is_off_and_enables_nothing(store, calls):
    assert auto_share.settings() == {"lan": False, "tailscale": False}
    asyncio.run(auto_share.apply(object()))
    assert calls == []


def test_enabled_toggles_run_their_enable_paths(store, calls):
    store[auto_share.LAN_PREF] = True
    store[auto_share.TAILSCALE_PREF] = True
    asyncio.run(auto_share.apply(object()))
    assert calls == ["lan", "tailscale"]


def test_only_the_chosen_toggle_runs(store, calls):
    store[auto_share.TAILSCALE_PREF] = True
    asyncio.run(auto_share.apply(object()))
    assert calls == ["tailscale"]


def test_failures_are_logged_and_never_raise(store, monkeypatch, caplog):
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
    assert "loopback-only" in caplog.text


def test_non_boolean_pref_values_do_not_enable(store, calls):
    store[auto_share.LAN_PREF] = "true"
    asyncio.run(auto_share.apply(object()))
    assert calls == []
