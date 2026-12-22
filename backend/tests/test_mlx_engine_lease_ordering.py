"""CodeRabbit PR 4725: lock ordering, active-slot race, runner switch with a live request."""
from __future__ import annotations

import threading
from concurrent.futures import Future

import pytest

from services import tts_backend as tb


class FakeMLX:
    id = "omnivoice-mlx"
    unloads = 0
    stops = 0

    def unload(self):
        FakeMLX.unloads += 1

    def shutdown_broker(self):
        FakeMLX.stops += 1


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(tb, "ensure_engine_licence", lambda cls: None)
    FakeMLX.unloads = FakeMLX.stops = 0
    tb._ENGINE_INSTANCES.pop(FakeMLX, None)
    yield
    for d in (tb._ENGINE_INSTANCES, tb._ENGINE_IN_USE, tb._RETIRED_ENGINES, tb._ENGINE_LAST_USED):
        d.pop(FakeMLX, None)


def test_cold_load_holds_a_lease_so_retirement_defers_unload(monkeypatch):
    from engines.omnivoice_mlx.backend import OmniVoiceMLXBackend

    be = OmniVoiceMLXBackend()
    started, release, unloaded = threading.Event(), threading.Event(), []

    def slow_load():
        started.set()
        release.wait(5)

    monkeypatch.setattr(be, "_load_locked", slow_load)
    monkeypatch.setattr(be, "unload", lambda: unloaded.append(1))
    t = threading.Thread(target=be.ensure_ready)
    t.start()
    try:
        assert started.wait(5)
        assert tb._retire_engine(be) is False  # deferred, not unloaded under the load
        assert not unloaded
    finally:
        release.set()
        t.join(5)
        be.shutdown_broker()
    assert unloaded == [1]  # the last lease holder ran it
    tb._RETIRED_ENGINES.pop(OmniVoiceMLXBackend, None)


def test_unload_runs_outside_the_cache_lock():
    seen = {}

    class Probe(FakeMLX):
        def unload(self):
            got = []
            th = threading.Thread(
                target=lambda: got.append(tb._ENGINE_CACHE_LOCK.acquire(timeout=2))
                or tb._ENGINE_CACHE_LOCK.release())
            th.start(); th.join(5)
            seen["free"] = bool(got and got[0])

    assert tb._retire_engine(Probe()) is True
    assert seen["free"], "unload() ran while holding the engine cache lock"


def test_active_lookup_returns_the_resolved_instance_not_the_global(monkeypatch):
    inst = FakeMLX()
    monkeypatch.setattr(tb, "active_backend_id", lambda: "omnivoice")
    import services.omnivoice_runner as runner
    monkeypatch.setattr(runner, "effective_engine_id", lambda e: "omnivoice-mlx")
    monkeypatch.setattr(tb, "get_backend_class", lambda bid: FakeMLX)
    monkeypatch.setattr(tb, "_active_instance", object())
    monkeypatch.setattr(tb, "_active_instance_id", "omnivoice-mlx")

    def racing_get(cls, **kw):  # a Settings thread clears the slot meanwhile
        tb._active_instance = None
        return inst

    monkeypatch.setattr(tb, "get_engine_instance", racing_get)
    monkeypatch.setattr(tb, "_retire_and_stop", lambda stale: None)
    assert tb.get_active_tts_backend() is inst


def test_switch_away_and_back_during_a_request_keeps_one_engine():
    inst = tb.get_engine_instance(FakeMLX)
    with tb.engine_leased_for_instance(inst) if hasattr(tb, "engine_leased_for_instance") else tb.engine_in_use(inst):
        assert tb.drop_engine_instance("omnivoice-mlx")  # runner -> pytorch
        assert FakeMLX.unloads == 0 and FakeMLX.stops == 0  # request still running
        assert tb.get_engine_instance(FakeMLX) is inst  # runner -> mlx: same engine
    assert FakeMLX.unloads == 0 and FakeMLX.stops == 0  # not retired any more
