"""The MLX broker thread leases the engine for every render (PR 4725).

An abandoned guarded job stops waiting (and drops its caller lease) while the
render goes on under ``_model_lock``. The broker thread itself must keep the
engine in use, so an eviction or runner switch defers ``unload()`` until the
render is over instead of blocking on ``_model_lock`` under the cache lock.
"""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from engines.omnivoice_mlx.backend import OmniVoiceMLXBackend
from services import tts_backend
from services.inference_cancellation import InferenceCancellation


def _wait(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


@pytest.fixture
def be(monkeypatch):
    monkeypatch.setattr(tts_backend, "_ENGINE_IN_USE", {})
    monkeypatch.setattr(tts_backend, "_RETIRED_ENGINES", {})
    monkeypatch.setattr(tts_backend, "_ENGINE_LAST_USED", {})
    b = OmniVoiceMLXBackend()
    b.gate, b.rendering, b.events = threading.Event(), threading.Event(), []
    b._ensure_loaded = lambda: object()
    b._tokens_for = lambda ref: (None, "words")
    b._make_item = lambda text, kw: SimpleNamespace(
        text=text, speed=1.0, duration=1.0, group_key=None, ref=None, seed=None, bundle_seed=None)

    def run_group(model, group):
        b.events.append(("render", bool(tts_backend._ENGINE_IN_USE.get(OmniVoiceMLXBackend))))
        b.rendering.set()
        b.gate.wait(10)
        b.events.append(("render-done", None))
        return [f"wav:{it.text}" for it in group]

    def unload():
        b.events.append(("unload", b._model_lock.acquire(blocking=False)))
        b._model_lock.release()

    b._run_group = run_group
    b.unload = unload
    yield b
    b.gate.set()
    b.shutdown_broker()


def test_engine_stays_leased_after_the_caller_abandons_its_wait(be):
    scope = InferenceCancellation()
    box: dict = {}

    def caller():
        try:
            with scope.activate():
                box["v"] = be.generate("late")
        except Exception as e:  # noqa: BLE001
            box["e"] = e

    t = threading.Thread(target=caller, daemon=True)
    t.start()
    assert be.rendering.wait(5)
    scope.cancel()  # the pool timed the job out; its wait returns early
    t.join(3)
    assert isinstance(box.get("e"), TimeoutError)
    # The render still runs: the engine must stay in use.
    assert tts_backend._ENGINE_IN_USE.get(OmniVoiceMLXBackend), "no lease while rendering"
    assert be.events[0] == ("render", True)
    be.gate.set()
    assert _wait(lambda: not tts_backend._ENGINE_IN_USE.get(OmniVoiceMLXBackend))


def test_retirement_during_a_render_unloads_after_it(be):
    fut = be.submit_speech("x")
    assert be.rendering.wait(5)
    # A runner switch retires the engine while it renders.
    with tts_backend._ENGINE_CACHE_LOCK:
        assert tts_backend._ENGINE_IN_USE.get(OmniVoiceMLXBackend)
        tts_backend._RETIRED_ENGINES.setdefault(OmniVoiceMLXBackend, []).append(be)
    time.sleep(0.1)
    assert [e[0] for e in be.events] == ["render"]  # no unload mid-render
    be.gate.set()
    assert fut.result(5) == "wav:x"
    assert _wait(lambda: any(e[0] == "unload" for e in be.events))
    names = [e[0] for e in be.events]
    assert names.index("unload") > names.index("render-done")
    assert ("unload", True) in be.events  # model lock was free at unload
    assert _wait(lambda: be._broker is None)  # broker shut itself down, no hang


def test_lease_covers_the_single_item_retries_of_a_failed_batch(monkeypatch):
    """A batch fails after a runner switch retired the engine: the broker's
    single-item retries must still run under the lease, and the retired
    engine unloads only after them (never reloaded after its unload)."""
    monkeypatch.setattr(tts_backend, "_ENGINE_IN_USE", {})
    monkeypatch.setattr(tts_backend, "_RETIRED_ENGINES", {})
    monkeypatch.setattr(tts_backend, "_ENGINE_LAST_USED", {})
    b = OmniVoiceMLXBackend()
    events: list = []
    b._ensure_loaded = lambda: events.append(("load", None)) or object()
    b._tokens_for = lambda ref: (None, "words")

    def run_group(model, group):
        leased = bool(tts_backend._ENGINE_IN_USE.get(OmniVoiceMLXBackend))
        if len(group) > 1:
            events.append(("batch", leased))
            with tts_backend._ENGINE_CACHE_LOCK:  # the runner switches meanwhile
                tts_backend._RETIRED_ENGINES.setdefault(OmniVoiceMLXBackend, []).append(b)
            raise RuntimeError("batch failed")
        events.append(("retry", leased))
        return [f"wav:{group[0].text}"]

    b._run_group = run_group
    b.unload = lambda: events.append(("unload", None))
    try:
        futs = b._get_broker().submit_many(
            [SimpleNamespace(speed=1.0, duration=1.0, text="a", ref=None), SimpleNamespace(speed=1.0, duration=1.0, text="b", ref=None)],
            ["k", "k"])
        assert [f.result(5) for f in futs] == ["wav:a", "wav:b"]
        assert _wait(lambda: ("unload", None) in events)
        names = [e[0] for e in events]
        assert names.count("retry") == 2
        assert all(leased for kind, leased in events if kind in ("batch", "retry"))
        assert names.index("unload") > max(i for i, n in enumerate(names) if n in ("retry", "load"))
    finally:
        b.shutdown_broker()


def test_broker_stops_retrying_once_shut_down():
    from services.mlx_batch_broker import MLXBatchBroker

    calls: list = []
    holder: dict = {}

    def run(payloads):
        calls.append(list(payloads))
        if len(payloads) > 1:
            holder["b"].shutdown(wait=False)  # the engine was discarded
            raise RuntimeError("batch failed")
        return list(payloads)

    broker = MLXBatchBroker(run, max_batch=4, max_queue=8)
    holder["b"] = broker
    futs = broker.submit_many(["a", "b"], ["k", "k"])
    for f in futs:
        with pytest.raises(RuntimeError, match="shut down"):
            f.result(5)
    assert calls == [["a", "b"]]  # no single-item reruns after shutdown


def test_later_groups_of_a_drained_batch_do_not_run_after_shutdown():
    """The first group's lease ends and retires the engine (broker shut down):
    a second group pulled in the same batch must fail, not reload the engine."""
    from services.mlx_batch_broker import MLXBatchBroker

    calls: list = []
    holder: dict = {}

    def run(payloads):
        calls.append(list(payloads))
        holder["b"].shutdown(wait=False)  # the engine was discarded
        return list(payloads)

    broker = MLXBatchBroker(run, max_batch=4, max_queue=8)
    holder["b"] = broker
    first, second = broker.submit_many(["a", "b"], ["k1", "k2"])
    assert first.result(5) == "a"
    with pytest.raises(RuntimeError, match="shut down"):
        second.result(5)
    assert calls == [["a"]]


def test_hold_is_entered_before_items_are_claimed():
    from services.mlx_batch_broker import MLXBatchBroker

    seen: list = []
    holder: dict = {}

    class Hold:
        def __enter__(self):
            seen.append([f.running() for f in holder.get("futs", [])])

        def __exit__(self, *exc):
            return False

    gate = threading.Event()
    broker = MLXBatchBroker(lambda p: (gate.wait(5), list(p))[1], max_batch=1,
                            max_queue=8, hold=Hold)
    try:
        first = broker.submit("first")  # occupies the worker
        holder["futs"] = [broker.submit("second")]
        gate.set()
        assert holder["futs"][0].result(5) == "second" and first.result(5) == "first"
        assert seen[-1] == [False]  # not claimed (running) when the hold began
    finally:
        gate.set()
        broker.shutdown()


def test_group_does_not_run_when_the_broker_shut_down_before_it_started():
    from services.mlx_batch_broker import MLXBatchBroker

    ran: list = []
    holder: dict = {}

    class Hold:
        def __enter__(self):
            # The last caller lease dropped just now: the engine is retired
            # and its broker shut down before this group starts.
            holder["b"].shutdown(wait=False)

        def __exit__(self, *exc):
            return False

    broker = MLXBatchBroker(lambda p: ran.extend(p) or list(p), max_batch=4,
                            max_queue=8, hold=Hold)
    holder["b"] = broker
    fut = broker.submit("late")
    with pytest.raises(RuntimeError, match="shut down"):
        fut.result(5)
    assert ran == []  # never reran (reloaded) the discarded engine


def test_shutdown_before_a_group_starts_discards_its_items():
    """Claimed items the closed broker never runs still get their discard hook
    (their temp reference files would otherwise stay on disk)."""
    from services.mlx_batch_broker import MLXBatchBroker

    discarded: list = []
    holder: dict = {}

    class Hold:
        def __enter__(self):
            holder["b"].shutdown(wait=False)

        def __exit__(self, *exc):
            return False

    broker = MLXBatchBroker(lambda p: list(p), max_batch=4, max_queue=8,
                            hold=Hold, on_discard=discarded.append)
    holder["b"] = broker
    fut = broker.submit("late")
    with pytest.raises(RuntimeError, match="shut down"):
        fut.result(5)
    assert _wait(lambda: discarded == ["late"])


def test_shutdown_during_single_retries_discards_the_items_left():
    from services.mlx_batch_broker import MLXBatchBroker

    discarded: list = []
    ran: list = []
    holder: dict = {}
    gate = threading.Event()

    def run(payloads):
        if len(payloads) > 1:
            gate.wait(5)
            holder["b"].shutdown(wait=False)  # engine retired mid-transaction
            raise RuntimeError("model error")
        ran.extend(payloads)
        return list(payloads)

    broker = MLXBatchBroker(run, max_batch=4, max_queue=8,
                            on_discard=discarded.append)
    holder["b"] = broker
    futs = broker.submit_many(["a", "b"], [("k",), ("k",)])
    gate.set()
    for f in futs:
        with pytest.raises(RuntimeError, match="shut down"):
            f.result(5)
    assert ran == []
    assert _wait(lambda: sorted(discarded) == ["a", "b"])
