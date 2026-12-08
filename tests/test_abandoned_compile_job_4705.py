"""#4705 — a generate abandoned at its budget must not wedge every later one.

On a compiled (or FlashInfer) model every ``model.generate`` runs on ONE
dedicated thread. Abandoning a job stops the wait, not the native call, so
that thread stays busy. Each later generate queued behind it, spent its whole
budget without starting, and was reported as "abandoned after 300s without
doing any work — waiting on an internal lock" until the backend restarted.

The sidecar route has the same shape (one lock per sidecar); there the
abandonment must kill the child so the lock frees at once.
"""
from __future__ import annotations

import asyncio
import importlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest


@pytest.fixture
def mm(monkeypatch):
    mod = importlib.import_module("services.model_manager")
    # A private compile thread, so a deliberately held render cannot leak.
    monkeypatch.setattr(mod, "_compiled_inference_executor", None)
    monkeypatch.setattr(mod, "_compiled_inference_thread_ident", None)
    monkeypatch.setattr(mod, "_compiled_abandoned_future", None, raising=False)
    yield mod
    ex = mod._compiled_inference_executor
    if ex is not None:
        ex.shutdown(wait=False)


class _BlockingModel:
    """``generate`` blocks on an Event the first time, then returns."""

    def __init__(self):
        self.release = threading.Event()
        self.started = threading.Event()
        self.calls = 0

    def generate(self, *args, **kwargs):
        self.calls += 1
        if self.calls == 1:
            self.started.set()
            self.release.wait(30)
        return ["audio"]


class _SubmitProbe:
    """The compile executor, plus an Event per ``submit`` that has returned:
    once ``queued[n]`` is set, job ``n`` is really in the compile queue."""

    def __init__(self, inner):
        self._inner = inner
        self._lock = threading.Lock()
        self._count = 0
        self.queued = [threading.Event() for _ in range(4)]

    def submit(self, fn, *args, **kwargs):
        fut = self._inner.submit(fn, *args, **kwargs)
        with self._lock:
            n, self._count = self._count, self._count + 1
        if n < len(self.queued):
            self.queued[n].set()
        return fut


def _install_probed(mm, monkeypatch, model) -> _SubmitProbe:
    probe = _SubmitProbe(mm._get_compiled_inference_executor())
    monkeypatch.setattr(mm, "_get_compiled_inference_executor", lambda: probe)
    mm._install_compile_thread_affinity(model)
    return probe


async def _until(event: threading.Event, what: str) -> None:
    assert await asyncio.to_thread(event.wait, 10), what


def _abandoned_error(mm):
    # Resolved lazily so the test FAILS (not errors) on code without the fix.
    return getattr(mm, "CompiledInferenceAbandoned", RuntimeError)


def _guarded(mm, pool, model, timeout=1.0, queue_timeout=30.0):
    return mm.run_on_gpu_pool_guarded(
        model.generate, what="TTS generate", timeout=timeout,
        queue_timeout=queue_timeout, executor=pool,
    )


def test_abandoned_render_fails_the_next_one_fast_then_clears(mm):
    model = _BlockingModel()
    mm._install_compile_thread_affinity(model)
    pool = ThreadPoolExecutor(max_workers=4)

    async def scenario():
        with pytest.raises(mm.GpuJobTimeoutError) as first:
            await _guarded(mm, pool, model)
        # Job 1 was computing on the compile thread, not parked on a lock.
        assert "waiting on an internal lock" not in str(first.value)

        t0 = time.monotonic()
        with pytest.raises(_abandoned_error(mm)) as second:
            await _guarded(mm, pool, model, timeout=5.0)
        assert time.monotonic() - t0 < 1.0
        assert "restart the backend" in str(second.value)

        model.release.set()
        for _ in range(100):
            if mm._compiled_abandoned_future is None:
                break
            await asyncio.sleep(0.02)
        assert await _guarded(mm, pool, model) == ["audio"]

    try:
        asyncio.run(scenario())
    finally:
        model.release.set()
        pool.shutdown(wait=True)


def test_a_render_queued_behind_the_abandoned_one_leaves_promptly(mm, monkeypatch):
    model = _BlockingModel()
    probe = _install_probed(mm, monkeypatch, model)
    pool = ThreadPoolExecutor(max_workers=4)

    async def scenario():
        first = asyncio.ensure_future(_guarded(mm, pool, model, timeout=2.0))
        await _until(model.started, "the first render never started")
        # Queued behind job 1 before it was abandoned; its budget would
        # otherwise run out while it never started.
        second = asyncio.ensure_future(_guarded(mm, pool, model, timeout=5.0))
        await _until(probe.queued[1], "the second render never queued")
        assert not first.done(), "precondition: queued before job 1 was abandoned"
        with pytest.raises(mm.GpuJobTimeoutError):
            await first
        t0 = time.monotonic()
        with pytest.raises(_abandoned_error(mm)):
            await second
        assert time.monotonic() - t0 < 1.0

    try:
        asyncio.run(scenario())
    finally:
        model.release.set()
        pool.shutdown(wait=True)


def test_queue_wait_behind_a_healthy_render_is_not_charged_to_the_budget(mm, monkeypatch):
    """A queued job's clock starts when its render starts, not when queued."""
    gate = threading.Event()
    started = threading.Event()

    class _Model:
        def __init__(self):
            self.calls = 0

        def generate(self, *a, **k):
            self.calls += 1
            if self.calls == 1:
                started.set()
                gate.wait(30)
                return ["first"]
            return ["second"]

    model = _Model()
    probe = _install_probed(mm, monkeypatch, model)
    pool = ThreadPoolExecutor(max_workers=4)

    async def scenario():
        # Job 1 is healthy and well inside its budget; job 2 waits behind it
        # for longer than job 2's own budget.
        first = asyncio.ensure_future(_guarded(mm, pool, model, timeout=10.0))
        await _until(started, "the first render never started")
        second = asyncio.ensure_future(_guarded(mm, pool, model, timeout=1.0))
        await _until(probe.queued[1], "the second render never queued")
        # The measured quantity, not an ordering device: job 2 now sits in the
        # compile queue for longer than its whole 1s budget.
        await asyncio.sleep(1.8)
        assert not second.done(), "a healthy queue wait was charged as a timeout"
        gate.set()
        assert await first == ["first"]
        assert await second == ["second"]

    try:
        asyncio.run(scenario())
    finally:
        gate.set()
        pool.shutdown(wait=True)


def test_a_finished_render_cannot_replace_a_newer_abandonment_marker(mm):
    """A caller preempted after its render ended must not overwrite (and then,
    through its own done-callback, clear) the marker of a newer abandoned
    render that still holds the compile thread."""
    from concurrent.futures import Future

    newer = Future()
    assert newer.set_running_or_notify_cancel()
    mm._mark_compile_thread_abandoned(newer)

    stale = Future()
    stale.set_running_or_notify_cancel()
    stale.set_result(["audio"])
    mm._mark_compile_thread_abandoned(stale)

    assert mm._compiled_abandoned_future is newer
    assert mm._compile_thread_abandoned()
    newer.set_result(["audio"])
    assert mm._compiled_abandoned_future is None


def test_an_abandoned_sidecar_render_frees_the_sidecar_at_once(monkeypatch):
    """The sidecar lock is released by killing the child on abandonment."""
    import sys
    from pathlib import Path

    from services.subprocess_backend import SubprocessBackend

    mm = importlib.import_module("services.model_manager")
    script = Path(__file__).resolve().parents[1] / "backend" / "engines" / "_echo" / "main.py"

    class _Echo(SubprocessBackend):
        id = "_echo"
        display_name = "Echo (test)"
        spawn_ready_timeout_s = 60.0

        @property
        def sample_rate(self) -> int:
            return 24000

        @property
        def supported_languages(self) -> list[str]:
            return ["multi"]

        @classmethod
        def is_available(cls):
            return True, "ready"

        @classmethod
        def venv_python(cls):
            return Path(sys.executable)

        @classmethod
        def sidecar_script(cls):
            return script

    backend = _Echo()
    pool = ThreadPoolExecutor(max_workers=2)
    monkeypatch.setenv("OMNIVOICE_ECHO_TEST_MODE", "1")
    monkeypatch.setenv("OMNIVOICE_ECHO_STALL_BEFORE_READY", "1")

    async def scenario():
        with pytest.raises(mm.GpuJobTimeoutError):
            await mm.run_on_gpu_pool_guarded(
                lambda: backend.generate("hello"), what="TTS generate",
                timeout=1.0, queue_timeout=30.0, executor=pool,
            )
        monkeypatch.delenv("OMNIVOICE_ECHO_STALL_BEFORE_READY")
        t0 = time.monotonic()
        assert backend._lock.acquire(timeout=5.0)
        backend._lock.release()
        assert time.monotonic() - t0 < 5.0

    try:
        asyncio.run(scenario())
    finally:
        backend.shutdown()
        pool.shutdown(wait=True)
