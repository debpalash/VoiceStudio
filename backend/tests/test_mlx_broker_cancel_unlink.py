"""Cancelled queued MLX items leave the queue and are discarded once (PR 4725).

Freeing only the slot let cancelled items (payload plus prepared reference
file) pile up in the broker queue behind one slow render, past max_queue.
"""
from __future__ import annotations

import threading
from collections import Counter

from services.mlx_batch_broker import MLXBatchBroker


def _busy_broker(max_queue: int):
    started, gate, ran, discarded = (
        threading.Event(), threading.Event(), [], Counter())

    def run(payloads):
        ran.extend(payloads)
        started.set()
        gate.wait(5)
        return list(payloads)

    broker = MLXBatchBroker(run, max_batch=1, max_queue=max_queue,
                            on_discard=lambda p: discarded.update([p]))
    running = broker.submit("running")
    assert started.wait(5)  # the worker is stuck on one render
    return broker, gate, ran, discarded, running


def _queued_items(broker) -> int:
    with broker._q.mutex:
        return sum(len(b) for b in broker._q.queue)


def test_cancelled_items_do_not_pile_up_behind_a_stuck_render():
    broker, gate, ran, discarded, running = _busy_broker(max_queue=1)
    try:
        for i in range(50):
            fut = broker.submit(f"dead-{i}")  # one slot: always admitted
            assert fut.cancel()  # the caller times out
            assert _queued_items(broker) == 0  # gone at once, not at drain
            assert discarded[f"dead-{i}"] == 1  # its temp ref is freed now
        assert broker._q.qsize() == 0
        gate.set()
        assert running.result(5) == "running"
        broker.shutdown()
        assert ran == ["running"]
        assert all(n == 1 for n in discarded.values()) and len(discarded) == 50
    finally:
        gate.set()
        broker.shutdown()


def test_cancel_inside_a_shared_bundle_keeps_the_others():
    broker, gate, ran, discarded, running = _busy_broker(max_queue=8)
    try:
        futs = broker.submit_many(["a", "b", "c"], ["k", "k", "k"])
        assert futs[1].cancel()
        assert _queued_items(broker) == 2
        gate.set()
        assert [futs[0].result(5), futs[2].result(5)] == ["a", "c"]
        assert "b" not in ran and discarded == Counter({"b": 1})
    finally:
        gate.set()
        broker.shutdown()


def test_emptied_bundle_is_removed_by_identity_not_equality():
    broker, gate, ran, discarded, running = _busy_broker(max_queue=8)
    try:
        broker._q.put([])  # an unrelated empty bundle ahead in the queue
        keep = broker.submit_many(["keep"], [None])[0]
        dead = broker.submit("dead")
        assert dead.cancel()
        with broker._q.mutex:
            remaining = [list(b) for b in broker._q.queue]
        assert remaining[0] == [] and [i.payload for i in remaining[1]] == ["keep"]
        assert len(remaining) == 2  # only the emptied bundle left the queue
        with broker._q.mutex:
            broker._q.queue.popleft()  # drop the synthetic empty bundle
        gate.set()
        assert keep.result(5) == "keep"
    finally:
        gate.set()
        broker.shutdown()


def test_discard_runs_exactly_once_when_cancel_races_the_drain():
    broker, gate, ran, discarded, running = _busy_broker(max_queue=128)
    try:
        futs = [broker.submit(i) for i in range(60)]
        threads = [threading.Thread(target=f.cancel) for f in futs[::2]]
        for t in threads:
            t.start()
        gate.set()  # the worker drains (and discards) while cancels race it
        for t in threads:
            t.join(5)
        for f in futs:
            if not f.cancelled():
                f.result(5)
        broker.shutdown()
        cancelled = {i for i, f in enumerate(futs) if f.cancelled()}
        assert set(discarded) == cancelled
        assert all(n == 1 for n in discarded.values())
        assert not cancelled & set(ran)
        assert broker.stats()["queued"] == 0 and _queued_items(broker) == 0
    finally:
        gate.set()
        broker.shutdown()
