"""A cancelled, still-queued MLX item frees its queue slot at once (PR 4725)."""
from __future__ import annotations

import threading

import pytest

from services.mlx_batch_broker import BrokerQueueFull, MLXBatchBroker


def _busy_broker(max_queue: int):
    started, gate, ran = threading.Event(), threading.Event(), []

    def run(payloads):
        ran.extend(payloads)
        started.set()
        gate.wait(5)
        return list(payloads)

    broker = MLXBatchBroker(run, max_batch=1, max_queue=max_queue)
    running = broker.submit("running")
    assert started.wait(5)  # the worker is busy, so later items must queue
    return broker, gate, ran, running


def test_cancelled_queued_item_frees_its_slot_before_the_worker_reaches_it():
    broker, gate, ran, running = _busy_broker(max_queue=1)
    try:
        waiting = broker.submit("timed-out")
        assert broker.stats()["queued"] == 1
        with pytest.raises(BrokerQueueFull):
            broker.submit("refused")  # the one slot is taken
        assert waiting.cancel()  # the caller gives up (timeout, client gone)
        assert broker.stats()["queued"] == 0
        fresh = broker.submit("fresh")  # no false 429 behind a dead item
        gate.set()
        assert running.result(5) == "running" and fresh.result(5) == "fresh"
        assert "timed-out" not in ran
        assert broker.stats()["queued"] == 0  # the worker did not release it twice
    finally:
        gate.set()
        broker.shutdown()


def test_slot_count_stays_exact_under_concurrent_cancel_and_drain():
    broker, gate, ran, running = _busy_broker(max_queue=64)
    try:
        futs = [broker.submit(i) for i in range(40)]
        cancelled = []
        threads = [threading.Thread(target=lambda f=f: cancelled.append(f.cancel()))
                   for f in futs[::2]]
        for t in threads:
            t.start()
        gate.set()  # the worker drains while the cancels race it
        for t in threads:
            t.join(5)
        for f in futs:
            if not f.cancelled():
                f.result(5)
        assert broker.stats()["queued"] == 0
    finally:
        gate.set()
        broker.shutdown()
