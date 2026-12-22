"""Unit tests for the omnivoice-mlx drain-then-batch broker (fake engine)."""
from __future__ import annotations

import threading
import time

import pytest

from services.mlx_batch_broker import (
    BROKER_ENGINE_ID, BrokerQueueFull, MLXBatchBroker, uses_broker)


class FakeEngine:
    """Records batches; ``gate`` lets a test hold the worker busy."""

    def __init__(self, delay=0.0):
        self.batches, self.threads = [], set()
        self.gate = threading.Event(); self.gate.set()
        self.started = threading.Event()
        self.t_first = None
        self.delay = delay

    def run(self, payloads):
        if self.t_first is None:
            self.t_first = time.monotonic()
        self.started.set()
        self.threads.add(threading.get_ident())
        self.gate.wait(5)
        time.sleep(self.delay)
        self.batches.append(list(payloads))
        return [Exception(f"bad {p}") if str(p).startswith("bad") else f"r{p}"
                for p in payloads]


@pytest.fixture
def make():
    made = []

    def _make(engine, **kw):
        b = MLXBatchBroker(engine.run, max_batch=kw.pop("max_batch", 8), **kw)
        made.append(b)
        return b
    yield _make
    for b in made:
        b.shutdown()


def test_idle_request_dispatched_without_waiting_for_more(make):
    """No collection window: the first request starts with nothing else queued."""
    eng = FakeEngine(); eng.gate.clear(); b = make(eng)
    first = b.submit("a", ("k",))
    assert eng.started.wait(5)  # running before a second request exists
    second = b.submit("b", ("k",))
    eng.gate.set()
    assert (first.result(5), second.result(5)) == ("ra", "rb")
    assert eng.batches == [["a"], ["b"]]


def test_piled_up_requests_become_one_batch(make):
    eng = FakeEngine(); eng.gate.clear(); b = make(eng)
    first = b.submit("a", ("k",)); eng.started.wait(2)
    rest = [b.submit(x, ("k",)) for x in "bcde"]  # 4 while busy
    eng.gate.set()
    assert first.result(2) == "ra"
    assert [f.result(2) for f in rest] == ["rb", "rc", "rd", "re"]
    assert [len(x) for x in eng.batches] == [1, 4]


def test_batch_capped_at_max_batch(make):
    eng = FakeEngine(); eng.gate.clear(); b = make(eng, max_batch=3)
    b.submit("a", ("k",)); eng.started.wait(2)
    futs = [b.submit(str(i), ("k",)) for i in range(7)]
    eng.gate.set(); [f.result(2) for f in futs]
    assert [len(x) for x in eng.batches] == [1, 3, 3, 1]


def test_queue_full_raises_with_retry_after(make):
    eng = FakeEngine(); eng.gate.clear(); b = make(eng, max_queue=2)
    b.submit("a", ("k",)); eng.started.wait(2)
    b.submit("b", ("k",)); b.submit("c", ("k",))
    with pytest.raises(BrokerQueueFull) as ei:
        b.submit("d", ("k",))
    assert ei.value.retry_after >= 1
    eng.gate.set()


def test_one_bad_item_fails_only_its_future(make):
    eng = FakeEngine(); eng.gate.clear(); b = make(eng)
    b.submit("a", ("k",)); eng.started.wait(2)
    ok, bad = b.submit("b", ("k",)), b.submit("bad1", ("k",))
    eng.gate.set()
    assert ok.result(2) == "rb"
    with pytest.raises(Exception, match="bad bad1"):
        bad.result(2)
    assert b.submit("c", ("k",)).result(2) == "rc"  # worker survived


def test_batch_error_retries_items_singly_once(make):
    calls = []

    def run(payloads):
        calls.append(list(payloads))
        if len(payloads) > 1:
            raise RuntimeError("batch blew up")
        return [f"s{payloads[0]}"]

    b = MLXBatchBroker(run, max_batch=8)
    gate = threading.Event()
    b.call(gate.wait)  # hold the worker so the items pile up
    futs = [b.submit(x, ("k",)) for x in "xyz"]
    gate.set()
    assert [f.result(2) for f in futs] == ["sx", "sy", "sz"]
    assert [len(c) for c in calls] == [3, 1, 1, 1]
    b.shutdown()


def test_incompatible_keys_split_and_seeded_runs_alone(make):
    eng = FakeEngine(); b = make(eng)
    gate = threading.Event(); b.call(gate.wait)
    futs = [b.submit("a", (16, 2.0)), b.submit("b", (16, 2.0)),
            b.submit("c", (8, 2.0)), b.submit("s", None), b.submit("d", (16, 2.0))]
    gate.set(); [f.result(2) for f in futs]
    assert sorted(map(sorted, eng.batches)) == [["a", "b", "d"], ["c"], ["s"]]


def test_only_one_thread_touches_the_engine(make):
    eng = FakeEngine(); b = make(eng)
    fs = []
    ts = [threading.Thread(target=lambda i=i: fs.append(b.submit(str(i), ("k",))))
          for i in range(10)]
    [t.start() for t in ts]; [t.join() for t in ts]
    [f.result(2) for f in fs]
    assert len(eng.threads) == 1 and threading.get_ident() not in eng.threads


def test_cancelled_future_is_skipped_and_discarded(make):
    eng = FakeEngine(); eng.gate.clear(); dropped = []
    b = make(eng, on_discard=dropped.append)
    b.submit("a", ("k",)); eng.started.wait(2)
    victim = b.submit("v", ("k",)); assert victim.cancel()
    eng.gate.set(); b.submit("w", ("k",)).result(2)
    assert dropped == ["v"] and all("v" not in x for x in eng.batches)


def test_call_runs_on_broker_thread_in_order(make):
    eng = FakeEngine(); b = make(eng)
    ident = b.call(threading.get_ident).result(2)
    b.submit("a", ("k",)).result(2)
    assert ident in eng.threads


def test_uses_broker_is_exact_engine_id_only():
    class E:
        id = BROKER_ENGINE_ID
        submit_speech = staticmethod(lambda *a, **k: None)
    class P:
        id = "omnivoice"
        submit_speech = staticmethod(lambda *a, **k: None)
    class NoSubmit:
        id = BROKER_ENGINE_ID
    assert uses_broker(E()) and not uses_broker(P()) and not uses_broker(NoSubmit())


def test_submit_many_is_one_batch_even_when_idle(make):
    eng = FakeEngine(); b = make(eng)
    futs = b.submit_many(list("abcd"), [("k",)] * 4)
    assert [f.result(2) for f in futs] == ["ra", "rb", "rc", "rd"]
    assert [len(x) for x in eng.batches] == [4]


def test_big_bundle_accepted_when_idle_but_refused_behind_a_backlog(make):
    eng = FakeEngine(); eng.gate.clear(); b = make(eng, max_queue=2)
    big = b.submit_many([str(i) for i in range(10)], [("k",)] * 10)  # idle: ok
    eng.started.wait(2)
    with pytest.raises(BrokerQueueFull):
        b.submit_many(["x", "y"], [("k",)] * 2)  # 2 waiting + 2 > limit
    eng.gate.set(); [f.result(3) for f in big]


def test_control_call_never_joins_a_speech_batch(make):
    """A call() queued behind speech runs its fn, never as payload None."""
    eng = FakeEngine(); eng.gate.clear(); b = make(eng)
    first = b.submit("a", ("k",)); eng.started.wait(2)
    second = b.submit("b", ("k",))
    ran = []
    ctl = b.call(lambda: ran.append(1) or "ctl")
    eng.gate.set()
    assert first.result(2) == "ra"
    assert second.result(2) == "rb"
    assert ctl.result(2) == "ctl"
    assert ran == [1]
    assert all(None not in batch for batch in eng.batches)


def test_shutdown_fails_queued_and_carried_futures(make):
    """Pending futures get a clear error instead of staying PENDING."""
    eng = FakeEngine(); eng.gate.clear(); b = make(eng)
    running = b.submit("a", ("k",)); eng.started.wait(2)
    queued = [b.submit(x, ("k",)) for x in "bcd"]
    bundle = b.submit_many(["e", "f"], [("k",), ("k",)])
    b.shutdown(wait=False)  # closed before the running batch is released
    eng.gate.set()  # the running batch may finish
    worker = b._thread
    worker.join(5)
    assert not worker.is_alive()
    assert running.result(2) == "ra"
    for f in queued + bundle:
        with pytest.raises(RuntimeError, match="broker shut down"):
            f.result(2)
    with pytest.raises(RuntimeError, match="broker shut down"):
        b.submit("late", ("k",))


def test_shutdown_never_started_broker_is_safe(make):
    eng = FakeEngine(); b = make(eng)
    b.shutdown(timeout=1)
