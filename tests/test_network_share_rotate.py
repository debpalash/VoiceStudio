"""Rotating the share PIN must not restart the LAN listener.

Changing a leaked PIN used to mean disabling and re-enabling sharing, which
drops every connected guest, closes the socket and can move the port. Rotation
issues a new PIN on the running listener and forgets the old lockout state.
"""
import asyncio
from types import SimpleNamespace

import importlib

import pytest


@pytest.fixture
def ns():
    # Resolved per test: a module-level binding can outlive a sys.modules
    # replacement and point the patches at a different module than main uses.
    return importlib.import_module("services.network_share")


class _FakeServer:
    def __init__(self, _config):
        self.started = False
        self.should_exit = False
        self.serving = None

    async def serve(self):
        self.started = True
        self.serving = asyncio.current_task()
        while not self.should_exit:
            await asyncio.sleep(0)


def _prepare(ns, monkeypatch, pins):
    monkeypatch.setattr(ns, "_runtime", ns._ShareRuntime())
    monkeypatch.setattr(ns.uvicorn, "Server", _FakeServer)
    monkeypatch.setattr(ns, "_find_free_port", lambda *_: 3901)
    monkeypatch.setattr(ns, "lan_ipv4_addresses", lambda: ["192.168.1.42"])
    remaining = iter(pins)
    monkeypatch.setattr(ns, "_gen_pin", lambda: next(remaining))


def test_rotating_the_pin_keeps_the_listener(ns, monkeypatch):
    from services.pin_guard import pin_guard

    _prepare(ns, monkeypatch, ["111111", "222222"])
    resets: list[bool] = []
    monkeypatch.setattr(pin_guard, "reset", lambda: resets.append(True))

    async def exercise():
        app = SimpleNamespace(state=SimpleNamespace())
        try:
            first = await ns.enable(app)
            assert first.pin == "111111"
            task, server = ns._runtime.task, ns._runtime.server

            rotated = await ns.rotate_pin(app)

            assert rotated.enabled is True
            assert rotated.pin == "222222"
            assert rotated.share_port == first.share_port
            assert rotated.lan_addresses == first.lan_addresses
            # The listener is the same object and was never asked to stop.
            assert ns._runtime.task is task
            assert ns._runtime.server is server
            assert server.should_exit is False
            assert ns.get_state() is rotated
            assert app.state.network_share is rotated
            # Lockout state is dropped immediately, not on the next comparison.
            assert resets == [True]
        finally:
            await ns.disable(app)
            assert ns.get_state().enabled is False

    asyncio.run(exercise())


def test_rotation_never_reissues_the_current_pin(ns, monkeypatch):
    from services.pin_guard import pin_guard

    # The generator repeats the live PIN before producing a different one.
    _prepare(ns, monkeypatch, ["111111", "111111", "111111", "333333"])
    monkeypatch.setattr(pin_guard, "reset", lambda: None)

    async def exercise():
        app = SimpleNamespace(state=SimpleNamespace())
        try:
            await ns.enable(app)
            rotated = await ns.rotate_pin(app)
            assert rotated.pin == "333333"
        finally:
            await ns.disable(app)

    asyncio.run(exercise())


def test_rotating_the_pin_requires_an_enabled_share(ns, monkeypatch):
    _prepare(ns, monkeypatch, ["111111"])

    async def exercise():
        app = SimpleNamespace(state=SimpleNamespace())
        with pytest.raises(RuntimeError, match="not enabled"):
            await ns.rotate_pin(app)

    asyncio.run(exercise())


def test_the_rotate_route_returns_the_new_pin(ns, monkeypatch):
    from fastapi.testclient import TestClient
    from main import app

    rotated = ns.ShareState(True, 3901, "222222", ["192.168.1.42"])

    async def fake_rotate(_app):
        return rotated

    monkeypatch.setattr(ns, "rotate_pin", fake_rotate)
    client = TestClient(app, base_url="http://localhost:3900", client=("127.0.0.1", 1))

    response = client.post("/system/network/rotate-pin")

    assert response.status_code == 200
    assert response.json() == {
        "enabled": True,
        "share_port": 3901,
        "pin": "222222",
        "lan_addresses": ["192.168.1.42"],
    }


def test_the_rotate_route_conflicts_when_sharing_is_off(ns, monkeypatch):
    from fastapi.testclient import TestClient
    from main import app

    async def refuse(_app):
        raise RuntimeError("Network sharing is not enabled")

    monkeypatch.setattr(ns, "rotate_pin", refuse)
    client = TestClient(app, base_url="http://localhost:3900", client=("127.0.0.1", 1))

    response = client.post("/system/network/rotate-pin")

    assert response.status_code == 409
    assert response.json() == {"detail": "Network sharing is not enabled"}
