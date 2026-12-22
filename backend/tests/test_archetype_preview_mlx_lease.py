"""PR 4725 review: a timed-out MLX preview keeps its engine lease until the
broker is done, and releases it off the event loop.

The pool timeout stops the wait, not the clip already rendering on the broker
thread (under the model lock). Leaving the lease at that moment would let a
runner switch unload the engine under the batch, and the unload of a retired
engine would run on the event loop, where it waits for that model lock and
freezes every request.
"""
from __future__ import annotations

import asyncio
import importlib
import threading
import time
from concurrent.futures import Future
from pathlib import Path

import pytest
import torch

from services import model_manager
from services import omnivoice_runner as runner
from services import tts_backend


def _bind_current_modules():
    """Rebind at test time: other suites re-import ``services.*``, and a patch on
    the copy imported at collection would miss the one the preview uses."""
    global model_manager, runner, tts_backend
    model_manager = importlib.import_module("services.model_manager")
    runner = importlib.import_module("services.omnivoice_runner")
    tts_backend = importlib.import_module("services.tts_backend")


class SlowMLX:
    id = "omnivoice-mlx"
    supports_native_omnivoice_controls = False
    sample_rate = 24000
    is_loaded = True
    futures: list = []
    unload_threads: list = []
    leased_at_unload: list = []
    stops = 0

    @classmethod
    def is_available(cls):
        return True, ""

    def submit_speech(self, text, **kw):
        fut = Future()
        fut.set_running_or_notify_cancel()  # the broker already renders it
        SlowMLX.futures.append(fut)
        # A runner switch lands while the clip renders: the engine is leased,
        # so the drop must defer the unload to the lease holder.
        tts_backend.drop_engine_instance("omnivoice-mlx")
        return fut

    def unload(self):
        SlowMLX.unload_threads.append(threading.get_ident())
        SlowMLX.leased_at_unload.append(
            any(not f.done() for f in SlowMLX.futures))

    def shutdown_broker(self):
        SlowMLX.stops += 1


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    _bind_current_modules()
    monkeypatch.delenv("OMNIVOICE_RUNNER", raising=False)
    monkeypatch.setattr("core.prefs._PREFS_PATH", str(tmp_path / "prefs.json"))
    runner.reset_load_failure()
    monkeypatch.setattr(runner, "mlx_available", lambda: (True, "ready"))
    monkeypatch.setattr(runner, "_weights_installed", lambda: True)
    monkeypatch.setattr(runner, "configured_runner", lambda: "mlx")
    monkeypatch.setattr(tts_backend, "ensure_engine_licence", lambda cls: None)
    real = tts_backend.get_backend_class
    monkeypatch.setattr(
        tts_backend, "get_backend_class",
        lambda bid: SlowMLX if bid == "omnivoice-mlx" else real(bid),
    )
    # Tiny execution budget so the pool times the preview out quickly.
    monkeypatch.setattr(model_manager, "generate_timeout_s", lambda *a, **k: 0.4)
    SlowMLX.futures, SlowMLX.unload_threads, SlowMLX.leased_at_unload = [], [], []
    SlowMLX.stops = 0
    yield
    for fut in SlowMLX.futures:
        if not fut.done():
            fut.set_result(torch.zeros(1, 10))
    for d in (tts_backend._ENGINE_INSTANCES, tts_backend._ENGINE_IN_USE,
              tts_backend._RETIRED_ENGINES, tts_backend._ENGINE_LAST_USED):
        d.pop(SlowMLX, None)


def _wait(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


def test_timed_out_preview_keeps_the_lease_until_the_broker_finishes(tmp_path):
    from api.routers.archetypes import _render_archetype_wav

    loop_thread: list = []

    async def go():
        loop_thread.append(threading.get_ident())
        a = {"language": "en", "instruct": "female", "sample_script": "Hi", "seed": 3}
        with pytest.raises(Exception) as err:
            await _render_archetype_wav(a, Path(tmp_path) / "p.wav")
        return err.value

    err = asyncio.run(go())
    assert isinstance(err, model_manager.GpuJobTimeoutError), repr(err)  # the pool timed it out
    assert len(SlowMLX.futures) == 1 and not SlowMLX.futures[0].done()

    # The broker still renders: the lease is held, nothing was unloaded.
    assert tts_backend._ENGINE_IN_USE.get(SlowMLX), "lease left while the broker renders"
    assert SlowMLX.unload_threads == []

    SlowMLX.futures[0].set_result(torch.zeros(1, 10))  # the clip finishes
    assert _wait(lambda: not tts_backend._ENGINE_IN_USE.get(SlowMLX)), "lease never released"
    assert _wait(lambda: SlowMLX.unload_threads and SlowMLX.stops == 1)
    assert SlowMLX.leased_at_unload == [False]
    assert SlowMLX.unload_threads[0] != loop_thread[0], "unload ran on the event loop"


class _Hold:
    def __init__(self):
        self.exits: list = []

    def __exit__(self, *exc):
        self.exits.append(threading.get_ident())
        return False


def test_lease_released_once_when_a_queued_job_is_abandoned_before_it_runs():
    from api.routers.archetypes import _PreviewLease

    hold = _Hold()
    lease = _PreviewLease(hold)
    run, on_abandon, settle = lease.job(lambda: "never")
    lease.close(on_loop=False)  # the preview gave up (timeout / client gone)
    assert hold.exits == []  # the job is still queued
    on_abandon()  # the pool cancelled it out of its queue
    settle()
    assert _wait(lambda: len(hold.exits) == 1)
    with pytest.raises(TimeoutError):
        run()  # a worker reaching it later must not touch the released engine
    time.sleep(0.05)
    assert len(hold.exits) == 1


def test_lease_waits_for_a_job_that_already_started():
    from api.routers.archetypes import _PreviewLease

    hold = _Hold()
    lease = _PreviewLease(hold)
    started, finish = threading.Event(), threading.Event()

    def body():
        started.set()
        finish.wait(5)
        return "clip"

    run, on_abandon, settle = lease.job(body)
    t = threading.Thread(target=run)
    t.start()
    assert started.wait(5)
    settle()  # the waiter stopped waiting; the job keeps running
    lease.close(on_loop=False)
    time.sleep(0.05)
    assert hold.exits == []
    finish.set()
    t.join(5)
    on_abandon()  # the pool's finalizer: a no-op after the job closed itself
    assert _wait(lambda: len(hold.exits) == 1)
    time.sleep(0.05)
    assert len(hold.exits) == 1


def test_cancelled_preview_releases_off_the_loop_after_the_broker(tmp_path):
    """Client disconnect (task cancel) behaves like the timeout."""
    from api.routers.archetypes import _render_archetype_wav

    loop_thread: list = []

    async def go():
        loop_thread.append(threading.get_ident())
        a = {"language": "en", "instruct": "female", "sample_script": "Hi", "seed": 3}
        task = asyncio.ensure_future(_render_archetype_wav(a, Path(tmp_path) / "p.wav"))
        while not SlowMLX.futures:
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    assert tts_backend._ENGINE_IN_USE.get(SlowMLX), "lease left while the broker renders"
    SlowMLX.futures[0].set_result(torch.zeros(1, 10))
    assert _wait(lambda: not tts_backend._ENGINE_IN_USE.get(SlowMLX))
    assert _wait(lambda: SlowMLX.unload_threads and SlowMLX.stops == 1)
    assert SlowMLX.unload_threads[0] != loop_thread[0]


def test_normal_end_release_survives_cancellation_during_cleanup():
    """Cancelling the preview while its normal-end release waits for a worker
    thread must not skip the release (the lease would then be held forever)."""
    from concurrent.futures import ThreadPoolExecutor

    from api.routers.archetypes import _PreviewLease

    hold = _Hold()
    busy = threading.Event()
    gate = threading.Event()
    pool = ThreadPoolExecutor(max_workers=1)

    async def go():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(pool)
        # Saturate the default executor so a to_thread call stays queued.
        blocker = loop.run_in_executor(None, lambda: (busy.set(), gate.wait(5)))
        assert busy.wait(5)
        lease = _PreviewLease(hold)

        async def end():
            await lease.close(on_loop=True)

        task = asyncio.ensure_future(end())
        await asyncio.sleep(0.05)  # close() ran; its wait is pending
        task.cancel()  # client gone during cleanup
        with pytest.raises(asyncio.CancelledError):
            await task
        gate.set()
        await blocker
        return threading.get_ident()

    try:
        loop_ident = asyncio.run(go())
    finally:
        gate.set()
        pool.shutdown(wait=True)
    assert _wait(lambda: len(hold.exits) == 1), "lease never released after a cancelled cleanup"
    time.sleep(0.1)
    assert len(hold.exits) == 1 and hold.exits[0] != loop_ident
