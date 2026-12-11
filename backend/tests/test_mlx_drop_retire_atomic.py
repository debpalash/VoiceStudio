"""PR 4725 review: drop_engine_instance must retire a leased engine atomically.

Removing a leased MLX engine from the cache and parking it in the retired set
must happen in one hold of ``_ENGINE_CACHE_LOCK``. If the lock is released in
between, a concurrent ``get_engine_instance`` finds neither the cached nor the
retired instance and builds a second engine (and broker) next to the one that
is still rendering.
"""
from __future__ import annotations

import threading

import pytest

from services import tts_backend as tb


class FakeMLX:
    id = "omnivoice-mlx"
    built = 0
    unloads = 0
    stops = 0

    def __init__(self):
        FakeMLX.built += 1

    def unload(self):
        FakeMLX.unloads += 1

    def shutdown_broker(self):
        FakeMLX.stops += 1


class ProbingLock:
    """RLock that runs ``probe`` each time the armed thread fully releases it.

    This lands a lookup in every gap between two lock holds of the code under
    test, which is exactly where another request thread could run.
    """

    def __init__(self, probe):
        self._lock = threading.RLock()
        self._probe = probe
        self._depth = threading.local()
        self.armed_thread = None
        self._probing = False

    def acquire(self, *a, **kw):
        ok = self._lock.acquire(*a, **kw)
        if ok:
            self._depth.n = getattr(self._depth, "n", 0) + 1
        return ok

    def release(self):
        self._depth.n -= 1
        self._lock.release()
        if (self._depth.n == 0 and threading.current_thread() is self.armed_thread
                and not self._probing):
            self._probing = True
            try:
                t = threading.Thread(target=self._probe)  # another request thread
                t.start()
                t.join(5)
            finally:
                self._probing = False

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()
        return False


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(tb, "ensure_engine_licence", lambda cls: None)
    FakeMLX.built = FakeMLX.unloads = FakeMLX.stops = 0
    yield
    for d in (tb._ENGINE_INSTANCES, tb._ENGINE_IN_USE, tb._RETIRED_ENGINES, tb._ENGINE_LAST_USED):
        d.pop(FakeMLX, None)


def test_lookup_racing_a_drop_of_a_leased_engine_gets_the_same_instance(monkeypatch):
    inst = tb.get_engine_instance(FakeMLX)
    seen: list = []
    lock = ProbingLock(lambda: seen.append(tb.get_engine_instance(FakeMLX)))
    monkeypatch.setattr(tb, "_ENGINE_CACHE_LOCK", lock)

    with tb.engine_in_use(inst):  # a request is still rendering on it
        lock.armed_thread = threading.current_thread()
        try:
            assert tb.drop_engine_instance("omnivoice-mlx")  # runner -> pytorch
        finally:
            lock.armed_thread = None
        assert seen, "the probe never ran"
        assert all(s is inst for s in seen), "a second engine was built during the drop"
        assert FakeMLX.built == 1
        assert FakeMLX.unloads == 0 and FakeMLX.stops == 0  # still leased: nothing stopped


def test_drop_of_an_idle_engine_unloads_and_stops_it_outside_the_lock(monkeypatch):
    inst = tb.get_engine_instance(FakeMLX)
    held_during: list = []
    real = tb._ENGINE_CACHE_LOCK

    def unload():
        # RLock._is_owned is private; acquire(blocking=False) from another
        # thread is the public way to see whether the lock is held.
        got: list = []

        def try_lock():
            ok = real.acquire(blocking=False)
            got.append(ok)
            if ok:
                real.release()

        t = threading.Thread(target=try_lock)
        t.start()
        t.join(5)
        held_during.append(not (got and got[0]))
        FakeMLX.unloads += 1

    monkeypatch.setattr(inst, "unload", unload)
    assert tb.drop_engine_instance("omnivoice-mlx")
    assert FakeMLX.unloads == 1 and FakeMLX.stops == 1
    assert held_during == [False]
    assert FakeMLX not in tb._RETIRED_ENGINES
