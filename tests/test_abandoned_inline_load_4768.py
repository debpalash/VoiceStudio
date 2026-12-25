"""A generate abandoned inside a cold model load must not wedge later loads (#4768, #4762).

Two CPU-only Windows reports on 0.6.0: one generate was abandoned at its 300s
budget ("waiting on an internal lock"), and every later ``/generate`` then sat
for the full 1200s model-load budget before being told the *network* stalled.
Only a backend restart cleared it.

The abandoned generate had reached the inline cold-load route (a pool worker
calling ``get_model()``), so its thread owned ``_model_load_thread_lock`` and
kept it after the guard gave up on it. Nothing marked that load abandoned (only
``_load_model_with_timeout`` did, for its own route), so the next server-loop
load queued on the lock for its whole budget and then blamed the connection.

Pass-after: the guard brands the load abandoned, later loads refuse at once
with "restart the backend", and a load that times out queued behind another one
names that, not the network. The wedge diagnosis reads the abandoned job's own
stack rather than whichever pool worker happens to sort last.
"""
from __future__ import annotations

import asyncio
import importlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

pytestmark = pytest.mark.usefixtures("join_test_threads")


@pytest.fixture
def mm():
    return importlib.import_module("services.model_manager")


def _isolate(mm, monkeypatch, loader, load_timeout):
    monkeypatch.setattr(mm, "model", None, raising=False)
    monkeypatch.setattr(mm, "_model_lock", asyncio.Lock(), raising=False)
    monkeypatch.setattr(mm, "_model_load_thread_lock", threading.RLock(), raising=False)
    monkeypatch.setattr(mm, "_load_lock_owner", None, raising=False)
    monkeypatch.setattr(mm, "_load_model_sync", loader, raising=False)
    monkeypatch.setattr(mm, "_make_room_before_tts_load", lambda: None, raising=False)
    monkeypatch.setattr(mm, "_ensure_omnivoice_licence", lambda: None, raising=False)
    monkeypatch.setattr(mm, "_model_load_timeout", lambda: load_timeout, raising=False)
    mm._load_abandoned.clear()


def _parked_loader():
    entered, release = threading.Event(), threading.Event()

    def _load():
        entered.set()
        release.wait(30)  # the native load that cannot be interrupted
        return object()

    return _load, entered, release


def _run(coro_fn):
    try:
        return asyncio.run(coro_fn())
    except BaseException as exc:  # noqa: BLE001 — the failure IS the subject
        return exc


def test_a_generate_abandoned_mid_load_makes_later_loads_fail_fast(mm, monkeypatch):
    loader, entered, release = _parked_loader()
    # A long load budget: before the fix the retry waited all of it.
    _isolate(mm, monkeypatch, loader, load_timeout=30.0)
    pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix=mm._GPU_POOL_THREAD_PREFIX)
    server_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="test-load")
    monkeypatch.setattr(mm, "_get_gpu_pool", lambda: server_pool, raising=False)
    try:
        def _generate():
            # The adapter route: a pool job whose first step is the inline load.
            return asyncio.run(mm.get_model())

        first = _run(lambda: mm.run_on_gpu_pool_guarded(
            _generate, what="TTS generate", timeout=0.5, executor=pool,
        ))
        assert entered.is_set(), "the generate never reached the native load"
        assert isinstance(first, mm.GpuJobTimeoutError), first
        assert "restart" in str(first).lower(), first
        assert "internal lock" not in str(first), (
            "a job that was loading the model is not a lock wedge"
        )

        started = time.monotonic()
        second = _run(mm.get_model)
        waited = time.monotonic() - started
        assert waited < 5, (
            f"the next load waited {waited:.1f}s behind the abandoned one instead "
            "of failing fast"
        )
        assert isinstance(second, mm.ModelLoadAbandoned), second
        assert "restart" in str(second).lower(), second
    finally:
        release.set()
        pool.shutdown(wait=True, cancel_futures=True)
        server_pool.shutdown(wait=True, cancel_futures=True)

    # Once the stuck load ends, loading works again without a restart.
    assert mm._load_abandoned.is_set() is False
    assert mm._load_lock_owner is None


def test_a_load_queued_behind_a_stuck_one_does_not_blame_the_network(mm, monkeypatch):
    loader, entered, release = _parked_loader()
    gate = threading.Event()
    _isolate(mm, monkeypatch, loader, load_timeout=0.5)
    pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="test-load")
    monkeypatch.setattr(mm, "_get_gpu_pool", lambda: pool, raising=False)
    holder = threading.Thread(
        target=lambda: _run(mm.get_model), name=f"{mm._GPU_POOL_THREAD_PREFIX}9",
    )
    try:
        # Another route owns the load and stays inside it (no deadline of its own).
        monkeypatch.setattr(mm, "_model_load_timeout", lambda: 30.0, raising=False)
        holder.start()
        assert entered.wait(10)
        monkeypatch.setattr(mm, "_model_load_timeout", lambda: 0.5, raising=False)
        # Keep the queued worker waiting past the outer timeout, so the verdict
        # comes from that branch, not from the leaf's own lock deadline.
        monkeypatch.setattr(mm, "_acquire_load_lock", lambda _d: gate.wait(30) and False, raising=False)

        err = _run(mm.get_model)
        assert isinstance(err, mm.ModelLoadAbandoned), err
        text = str(err).lower()
        assert "network" not in text and "connection" not in text, err
        assert "restart" in text, err
    finally:
        gate.set()
        release.set()
        holder.join(timeout=30)
        pool.shutdown(wait=True, cancel_futures=True)


def test_the_wedge_verdict_reads_the_abandoned_jobs_own_stack(mm):
    """A peer parked on a lock must not turn a computing job into a "wedge"."""
    parked = threading.Event()
    stop = threading.Event()
    peer_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"{mm._GPU_POOL_THREAD_PREFIX}zz")
    job_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=mm._GPU_POOL_THREAD_PREFIX)

    def _peer():
        parked.set()
        stop.wait(30)  # deepest frame: threading.wait — a real lock wait

    def _computing():
        end = time.monotonic() + 1.5
        while time.monotonic() < end and not stop.is_set():
            sum(range(1000))  # deepest frame: this module, i.e. computing

    try:
        peer_pool.submit(_peer)
        assert parked.wait(10)
        err = _run(lambda: mm.run_on_gpu_pool_guarded(
            _computing, what="TTS generate", timeout=0.3, executor=job_pool,
        ))
        assert isinstance(err, mm.GpuJobTimeoutError), err
        assert "internal lock" not in str(err), (
            "the verdict read a parked peer's stack, not the job that timed out"
        )
    finally:
        stop.set()
        peer_pool.shutdown(wait=True)
        job_pool.shutdown(wait=True)


def test_the_preload_probe_checks_the_revision_the_loader_uses(mm, monkeypatch, tmp_path):
    seen = {}

    def _snapshot_download(repo_id, **kwargs):
        seen.update(kwargs, repo_id=repo_id)
        return str(tmp_path)

    import huggingface_hub
    import services.omnivoice_checkpoint as checkpoint_mod

    # What an interrupted install leaves: the settings, but no weights yet.
    (tmp_path / "config.json").write_text("{}")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", _snapshot_download)
    monkeypatch.setattr(checkpoint_mod, "omnivoice_pin_kwargs", lambda c: {"revision": "abc123"})

    assert mm._checkpoint_in_local_cache("k2-fsa/OmniVoice") is False, (
        "startup would download the missing weights"
    )
    (tmp_path / "model.safetensors").write_bytes(b"0" * (5 * 1024 * 1024))
    assert mm._checkpoint_in_local_cache("k2-fsa/OmniVoice") is True
    assert seen["local_files_only"] is True
    assert seen["revision"] == "abc123"
    # Same cache root as the loader: left to huggingface_hub's own resolution.
    assert "cache_dir" not in seen


def test_a_job_that_gave_up_while_waiting_never_starts_its_own_load(mm, monkeypatch):
    calls, entered, release = [], threading.Event(), threading.Event()

    def _load():
        calls.append(threading.get_ident())
        entered.set()
        release.wait(30)
        raise RuntimeError("the first load failed")

    _isolate(mm, monkeypatch, _load, load_timeout=30.0)
    pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix=mm._GPU_POOL_THREAD_PREFIX)
    try:
        first = pool.submit(lambda: _run(mm.get_model))
        assert entered.wait(10)
        # Times out while waiting for the load above.
        second = _run(lambda: mm.run_on_gpu_pool_guarded(
            lambda: asyncio.run(mm.get_model()), what="TTS generate", timeout=0.5, executor=pool,
        ))
        assert isinstance(second, mm.GpuJobTimeoutError), second
        release.set()
        assert "first load failed" in str(first.result(timeout=30))
    finally:
        release.set()
        pool.shutdown(wait=True)
    assert len(calls) == 1, "the job nobody waits for loaded the model"


def test_a_later_job_on_the_same_worker_is_not_blamed(mm, monkeypatch):
    """Ownership is per job: job A's late verdict must not brand job B's load
    when both ran on the same (reused) worker thread."""
    loader, entered, release = _parked_loader()
    _isolate(mm, monkeypatch, loader, load_timeout=30.0)
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=mm._GPU_POOL_THREAD_PREFIX)
    seen: dict = {}

    def _job_a():
        seen["a"] = (threading.get_ident(), mm._guarded_job_tls.token)

    def _job_b():
        seen["b"] = (threading.get_ident(), mm._guarded_job_tls.token)
        return asyncio.run(mm.get_model())

    async def _drive():
        await mm.run_on_gpu_pool_guarded(_job_a, what="A", timeout=30, executor=pool)
        b = asyncio.ensure_future(
            mm.run_on_gpu_pool_guarded(_job_b, what="B", timeout=30, executor=pool)
        )
        entered_wait = asyncio.ensure_future(asyncio.to_thread(entered.wait, 10))
        done, _ = await asyncio.wait({entered_wait, b}, return_when=asyncio.FIRST_COMPLETED)
        if b in done:
            b.result()  # B ended before reaching the load: surface why
        assert entered_wait.result(), "job B never reached the native load"
        assert seen["a"][0] == seen["b"][0], "both jobs must share the worker"
        # A's delayed verdict arrives while B owns the load.
        assert mm._mark_load_abandoned_if_owner(seen["a"][1]) is False
        assert not mm._load_abandoned.is_set()
        # Positive control: B's own token does own it.
        assert mm._mark_load_abandoned_if_owner(seen["b"][1]) is True
        release.set()
        try:
            await b
        except BaseException:  # noqa: BLE001 — only the ownership verdicts matter
            pass

    try:
        asyncio.run(_drive())
    finally:
        release.set()
        pool.shutdown(wait=True, cancel_futures=True)
