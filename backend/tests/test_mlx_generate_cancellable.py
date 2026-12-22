"""MLX ``generate`` stops waiting when its pool job is abandoned (PR 4725).

``render_stream_sentence`` (streaming, /ws/tts) and other guarded callers use
``backend.generate``. A blocking ``future.result()`` there kept a timed-out
sentence queued on the broker: it held a slot and rendered after the client
had its timeout. The wait now polls the job's cancellation scope and cancels
the broker future when the job is abandoned.
"""
from __future__ import annotations

import asyncio
import functools
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from engines.omnivoice_mlx.backend import OmniVoiceMLXBackend
from services import model_manager
from services.inference_cancellation import InferenceCancellation
from services.mlx_batch_broker import MLXBatchBroker


@pytest.fixture
def stuck():
    """A backend whose broker is busy on one render until ``gate`` is set."""
    started, gate, ran = threading.Event(), threading.Event(), []

    def run(items):
        ran.extend(it.text for it in items)
        started.set()
        gate.wait(10)
        return [f"wav:{it.text}" for it in items]

    broker = MLXBatchBroker(run, max_batch=1, max_queue=8)
    be = OmniVoiceMLXBackend()
    be._get_broker = lambda: broker
    be._make_item = lambda text, kw: SimpleNamespace(
        text=text, group_key=None, ref=None, seed=None, bundle_seed=None)
    running = broker.submit(SimpleNamespace(text="running", ref=None))
    assert started.wait(5)
    yield SimpleNamespace(be=be, broker=broker, gate=gate, ran=ran, running=running)
    gate.set()
    broker.shutdown()


def _call_in_scope(fn, scope):
    box: dict = {}

    def target():
        try:
            with scope.activate():
                box["value"] = fn()
        except Exception as e:  # noqa: BLE001
            box["error"] = e

    t = threading.Thread(target=target, daemon=True)
    t.start()
    return t, box


@pytest.mark.parametrize("call", [
    lambda be: be.generate("late"),
    lambda be: be.generate_batch(["late", "later"]),
])
def test_abandoned_wait_cancels_the_queued_item(stuck, call):
    scope = InferenceCancellation()
    t, box = _call_in_scope(lambda: call(stuck.be), scope)
    deadline = time.monotonic() + 5
    while stuck.broker.stats()["queued"] == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert stuck.broker.stats()["queued"] >= 1  # waiting behind the render
    scope.cancel()  # the pool's timeout fired / the client left
    t.join(3)
    assert not t.is_alive(), "generate kept waiting after its job was abandoned"
    assert isinstance(box.get("error"), TimeoutError)
    assert stuck.broker.stats()["queued"] == 0  # its slot is free again
    stuck.gate.set()
    assert stuck.running.result(5) == "wav:running"
    stuck.broker.shutdown()
    assert stuck.ran == ["running"]  # the abandoned sentence never rendered


def test_generate_outside_a_guarded_job_still_returns(stuck):
    t, box = _call_in_scope(lambda: stuck.be.generate("ok"), InferenceCancellation())
    stuck.gate.set()
    t.join(5)
    assert box == {"value": "wav:ok"}
    assert stuck.be.generate_batch(["a", "b"]) == ["wav:a", "wav:b"]  # no scope


def test_stream_sentence_timeout_never_renders_late(stuck, monkeypatch):
    """End to end: the guarded pool times a streaming sentence out."""
    from api.routers import tts_stream

    waiters = ThreadPoolExecutor(max_workers=2, thread_name_prefix="t-mlx-wait")
    queued = threading.Event()
    submit = stuck.be.submit_speech

    def submit_and_tell(*args, **kw):
        future = submit(*args, **kw)
        queued.set()
        return future

    monkeypatch.setattr(stuck.be, "submit_speech", submit_and_tell)

    async def run():
        return await model_manager.run_on_gpu_pool_guarded(
            functools.partial(tts_stream.render_stream_sentence, stuck.be, {}, "late"),
            what="TTS generate", timeout=1.0, executor=waiters)

    try:
        with pytest.raises(model_manager.GpuJobTimeoutError):
            asyncio.run(run())
        assert queued.is_set(), "the sentence was never queued, so nothing was cancelled"
        deadline = time.monotonic() + 3
        while stuck.broker.stats()["queued"] and time.monotonic() < deadline:
            time.sleep(0.02)
        assert stuck.broker.stats()["queued"] == 0
        stuck.gate.set()
        stuck.running.result(5)
        stuck.broker.shutdown()
        assert stuck.ran == ["running"]
    finally:
        stuck.gate.set()
        waiters.shutdown(wait=True, cancel_futures=True)
