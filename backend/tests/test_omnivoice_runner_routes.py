"""Runner=mlx must reach every generation route and never load the PyTorch model."""
from __future__ import annotations

import asyncio
import importlib
import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services import omnivoice_runner as runner
from services import tts_backend
from services import model_manager


def _bind_current_modules():
    """Rebind the module aliases above at test time, never at collection.

    Other suites purge and re-import ``services.*`` (for example
    ``fresh_model_manager(force=True)``); an alias captured at import would
    then patch a stale copy that the code under test no longer uses.
    """
    global runner, tts_backend, model_manager
    runner = importlib.import_module("services.omnivoice_runner")
    tts_backend = importlib.import_module("services.tts_backend")
    model_manager = importlib.import_module("services.model_manager")


class FakeMLX:
    id = "omnivoice-mlx"
    supports_native_omnivoice_controls = False
    sample_rate = 24000

    def __init__(self):
        pass

    @classmethod
    def is_available(cls):
        return False, "fake: not installed"

    def unload(self):
        pass


class PyTorchLoaded(AssertionError):
    pass


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    _bind_current_modules()
    monkeypatch.delenv("OMNIVOICE_RUNNER", raising=False)
    monkeypatch.setattr("core.prefs._PREFS_PATH", str(tmp_path / "prefs.json"))
    runner.reset_load_failure()
    monkeypatch.setattr(runner, "mlx_available", lambda: (True, "ready"))
    monkeypatch.setattr(runner, "_weights_installed", lambda: True)
    monkeypatch.setattr(tts_backend, "active_backend_id", lambda: "omnivoice")
    monkeypatch.setattr(tts_backend, "ensure_engine_licence", lambda cls: None)
    real = tts_backend.get_backend_class
    monkeypatch.setattr(
        tts_backend, "get_backend_class",
        # On Apple Silicon "omnivoice" resolves to a subprocess class; pin the
        # native PyTorch class so the default-path branch is the one under test.
        lambda bid: FakeMLX if bid == "omnivoice-mlx" else (
            tts_backend.OmniVoiceBackend if bid == "omnivoice" else real(bid)),
    )
    tts_backend.reset_active_backend()
    tts_backend._ENGINE_INSTANCES.pop(FakeMLX, None)
    yield
    tts_backend.reset_active_backend()
    tts_backend._ENGINE_INSTANCES.pop(FakeMLX, None)


def _runner(value):
    from core import prefs

    prefs.set_("omnivoice_runner", value)


async def _boom():
    raise PyTorchLoaded("PyTorch get_model() was called")


def test_stream_mlx_never_loads_pytorch(monkeypatch):
    from api.routers import tts_stream

    monkeypatch.setattr(model_manager, "get_model", _boom)
    _runner("mlx")
    inst = asyncio.run(tts_stream._resolve_stream_backend(None))
    assert isinstance(inst, FakeMLX)
    explicit = asyncio.run(tts_stream._resolve_stream_backend("omnivoice"))
    assert explicit is inst


def test_stream_pytorch_default_still_loads_model(monkeypatch):
    from api.routers import tts_stream

    monkeypatch.setattr(model_manager, "get_model", _boom)
    with pytest.raises(PyTorchLoaded):
        asyncio.run(tts_stream._resolve_stream_backend(None))


def test_resolve_generation_backend_mlx_never_loads_pytorch(monkeypatch):
    monkeypatch.setattr(model_manager, "get_model", _boom)
    monkeypatch.setattr(FakeMLX, "is_available", classmethod(lambda c: (True, "")))

    async def prof(cls, caps):
        return {"routing_status": "ok", "routing_reason": ""}

    monkeypatch.setattr("services.engine_routing.runtime_compute_profile_async", prof)
    _runner("mlx")
    be = asyncio.run(tts_backend.resolve_generation_backend())
    assert isinstance(be, FakeMLX)


def test_resolve_generation_backend_pytorch_default_loads_model(monkeypatch):
    monkeypatch.setattr(model_manager, "get_model", _boom)

    async def prof(cls, caps):
        return {"routing_status": "ok", "routing_reason": ""}

    monkeypatch.setattr("services.engine_routing.runtime_compute_profile_async", prof)
    with pytest.raises(PyTorchLoaded):
        asyncio.run(tts_backend.resolve_generation_backend())


def test_active_and_api_paths_share_one_instance():
    _runner("mlx")
    active = tts_backend.get_active_tts_backend()
    assert isinstance(active, FakeMLX)
    assert tts_backend.get_engine_instance_for("omnivoice-mlx") is active
    assert tts_backend.get_active_tts_backend() is active


def test_asr_lock_is_module_level_and_shared():
    pytest.importorskip("mlx_audio")
    from engines.omnivoice_mlx import backend as mod

    a, b = mod.OmniVoiceMLXBackend(), mod.OmniVoiceMLXBackend()
    assert isinstance(mod._ref_asr_lock, type(threading.Lock()))
    assert not hasattr(a, "_ref_asr_lock") and not hasattr(b, "_ref_asr_lock")


def test_tokens_for_fallback_runs_under_asr_lock(monkeypatch):
    pytest.importorskip("mlx_audio")
    from engines.omnivoice_mlx import backend as mod

    seen = {}

    def inline(path, text):
        seen["locked"] = mod._ref_asr_lock.locked()
        raise RuntimeError("stop after the lock check")

    monkeypatch.setattr(tts_backend, "omnivoice_inline_reference", inline)
    prep = mod._PreparedRef(("/x.wav", 1.0, None))  # cache hit at prepare time
    be = mod.OmniVoiceMLXBackend()
    with pytest.raises(RuntimeError):
        be._tokens_for(prep)
    assert seen["locked"] is True


def test_audiobook_synth_follows_runner(monkeypatch):
    from api.routers import audiobook

    monkeypatch.setattr(model_manager, "get_model", _boom)
    _runner("mlx")
    spec = audiobook._build_synth(None)
    assert spec["engine_id"] == "omnivoice-mlx" and spec["mode"] != "omnivoice"
    _runner("pytorch")
    spec = audiobook._build_synth(None)
    assert spec["engine_id"] == "omnivoice" and spec["mode"] == "omnivoice"


def test_generate_route_mlx_skips_pytorch(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api.routers import generation

    calls: list = []

    async def loader(*a, **kw):
        calls.append(1)
        raise PyTorchLoaded("PyTorch get_model() was called")

    # generation binds get_model at import: patch that binding, not only the
    # model_manager attribute, so a PyTorch load is always caught here.
    monkeypatch.setattr(model_manager, "get_model", loader)
    monkeypatch.setattr(generation, "get_model", loader)
    app = FastAPI()
    app.include_router(generation.router)
    app.dependency_overrides[generation.require_consumer] = lambda: None
    c = TestClient(app, raise_server_exceptions=False)
    _runner("mlx")
    r = c.post("/generate", data={"text": "hi"})
    # FakeMLX reports unavailable: reaching this message proves the route
    # resolved to omnivoice-mlx, and get_model() (PyTorch) was never called.
    assert r.status_code == 400 and "omnivoice-mlx" in r.text
    assert calls == []
    _runner("pytorch")
    r = c.post("/generate", data={"text": "hi"})
    assert "omnivoice-mlx" not in r.text
    assert calls == [1]  # the PyTorch path reached the (stubbed) loader once


def test_broker_queue_full_maps_to_429_app_wide():
    import asyncio as aio
    from types import SimpleNamespace

    import main
    from services.mlx_batch_broker import BrokerQueueFull

    handler = main.app.exception_handlers[BrokerQueueFull]
    req = SimpleNamespace(headers={}, url=SimpleNamespace(path="/generate"), method="POST")
    resp = aio.run(handler(req, BrokerQueueFull("queue full", retry_after=7)))
    assert resp.status_code == 429
    assert resp.headers["retry-after"] == "7"


class _CountingMLX(FakeMLX):
    """FakeMLX that records its unloads and broker shutdowns."""

    def __init__(self):
        self.unloads = 0
        self.stopped = 0

    def unload(self):
        self.unloads += 1

    def shutdown_broker(self):
        self.stopped += 1


@pytest.mark.parametrize("first", ["active", "explicit"])
def test_runner_switch_back_and_forth_keeps_one_mlx_instance(monkeypatch, first):
    """mlx -> pytorch -> mlx before the next render must not leave the dropped
    instance in the active slot next to a new cached one (two models)."""
    from api.routers import engines

    real = tts_backend.get_backend_class
    monkeypatch.setattr(
        tts_backend, "get_backend_class",
        lambda bid: _CountingMLX if bid == "omnivoice-mlx" else (
            tts_backend.OmniVoiceBackend if bid == "omnivoice" else real(bid)),
    )
    tts_backend._ENGINE_INSTANCES.pop(_CountingMLX, None)
    try:
        _runner("mlx")
        old = tts_backend.get_active_tts_backend()
        assert tts_backend.get_engine_instance_for("omnivoice-mlx") is old

        asyncio.run(engines.set_omnivoice_runner(engines.OmniVoiceRunnerBody(runner="pytorch")))
        assert old.unloads == 1 and old.stopped == 1
        asyncio.run(engines.set_omnivoice_runner(engines.OmniVoiceRunnerBody(runner="mlx")))

        def active():
            return tts_backend.get_active_tts_backend()

        def explicit():
            return tts_backend.get_engine_instance_for("omnivoice-mlx")

        a, b = (active, explicit) if first == "active" else (explicit, active)
        new = a()
        assert new is not old
        assert b() is new
        assert a() is new
        assert [i for i in tts_backend._ENGINE_INSTANCES.values()
                if isinstance(i, _CountingMLX)] == [new]
    finally:
        tts_backend.reset_active_backend()
        tts_backend._ENGINE_INSTANCES.pop(_CountingMLX, None)


def test_active_mlx_follows_cache_after_idle_sweep():
    """The idle sweep drops the cached MLX engine: the active path must pick up
    the instance the explicit path rebuilds, not reload its own old copy."""
    _runner("mlx")
    old = tts_backend.get_active_tts_backend()
    assert tts_backend.release_idle_engines(idle_seconds=0.0, now=1e12) == ["omnivoice-mlx"]
    new = tts_backend.get_engine_instance_for("omnivoice-mlx")
    assert new is not old
    assert tts_backend.get_active_tts_backend() is new


def test_generate_route_full_mlx_queue_is_429_with_retry_after(monkeypatch):
    """A full MLX queue through /generate is the documented 429 + Retry-After,
    not the route's generic 500 (nor the OOM rewrite of the inference wrapper)."""
    import main
    from api.routers import generation
    from services.mlx_batch_broker import BrokerQueueFull

    class FullMLX(FakeMLX):
        @classmethod
        def is_available(cls):
            return True, ""

        is_loaded = True

        def ensure_ready(self):
            pass

        def generate(self, text, **kw):
            raise BrokerQueueFull("MLX TTS queue is full", retry_after=9)

    real = tts_backend.get_backend_class
    monkeypatch.setattr(
        tts_backend, "get_backend_class",
        lambda bid: FullMLX if bid == "omnivoice-mlx" else (
            tts_backend.OmniVoiceBackend if bid == "omnivoice" else real(bid)),
    )

    async def prof(cls, caps):
        return {"routing_status": "ok", "routing_reason": "",
                "min_vram_gb": None, "effective_device": "mps"}

    monkeypatch.setattr("services.engine_routing.runtime_compute_profile_async", prof)
    monkeypatch.setattr(model_manager, "get_model", _boom)
    app = FastAPI()
    app.include_router(generation.router)
    app.add_exception_handler(BrokerQueueFull, main.broker_queue_full_handler)
    app.dependency_overrides[generation.require_consumer] = lambda: None
    c = TestClient(app, raise_server_exceptions=False)
    _runner("mlx")
    try:
        r = c.post("/generate", data={"text": "hi"})
    finally:
        tts_backend._ENGINE_INSTANCES.pop(FullMLX, None)
    assert r.status_code == 429, r.text
    assert r.headers["retry-after"] == "9"
    assert r.headers["x-omnivoice-retryable"] == "true"


def test_oom_rewrite_passes_broker_queue_full_through():
    from api.routers import generation
    from services.mlx_batch_broker import BrokerQueueFull

    err = BrokerQueueFull("full", retry_after=3)
    with pytest.raises(BrokerQueueFull) as caught:
        generation._oom_friendly_reraise(err)
    assert caught.value is err


def test_broker_timeout_keeps_engine_until_item_finishes_and_unloads_off_loop(monkeypatch):
    """After a broker timeout the retired engine's unload must wait for the
    running item and must never run on the event loop (it blocks on the model
    lock while the broker still renders)."""
    from concurrent.futures import Future

    from api.routers import openai_compat as oc

    loop_thread = {}
    unloaded = threading.Event()
    item = Future()

    class SlowMLX(FakeMLX):
        def submit_speech(self, segment, **kw):
            item.set_running_or_notify_cancel()  # the broker took it: cannot cancel
            return item

        def unload(self):
            loop_thread["unload"] = threading.current_thread()
            unloaded.set()

        def shutdown_broker(self):
            pass

    monkeypatch.setattr(model_manager, "generate_timeout_s", lambda *a, **k: 0.2)
    be = SlowMLX()

    async def scenario():
        loop_thread["loop"] = threading.current_thread()
        loop = asyncio.get_running_loop()
        task = asyncio.ensure_future(oc._render_via_broker(be, "hi", {}))
        try:
            # Bounded wait for the broker to take the item; a render task that
            # fails (or never submits) must fail the test, not hang it.
            deadline = loop.time() + 5
            while not item.running():
                if task.done():
                    task.result()  # raises the render's own error
                    pytest.fail("render finished before the broker took the item")
                if loop.time() > deadline:
                    pytest.fail("the render never reached submit_speech")
                await asyncio.sleep(0.01)
            # Runner switch while the item renders: retirement is deferred.
            tts_backend._retire_engine(be)
            with pytest.raises(TimeoutError):
                await task
            # The waiter gave up, the broker did not: ownership is kept.
            assert tts_backend._ENGINE_IN_USE.get(SlowMLX) == 1
            assert not unloaded.is_set()
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    try:
        asyncio.run(scenario())
        item.set_result(None)  # the broker finishes the item
        assert unloaded.wait(5)
        assert loop_thread["unload"] is not loop_thread["loop"]
        deadline = __import__("time").monotonic() + 5
        while tts_backend._ENGINE_IN_USE.get(SlowMLX) and __import__("time").monotonic() < deadline:
            __import__("time").sleep(0.01)
        assert not tts_backend._ENGINE_IN_USE.get(SlowMLX)
    finally:
        tts_backend._ENGINE_IN_USE.pop(SlowMLX, None)
        tts_backend._RETIRED_ENGINES.pop(SlowMLX, None)


def test_broker_success_unloads_retired_engine_off_loop(monkeypatch):
    """A switch during a successful render: the deferred unload runs when the
    request leaves the engine, in a worker thread, not on the event loop."""
    from concurrent.futures import Future

    import torch
    from api.routers import openai_compat as oc

    seen = {}

    class DoneMLX(FakeMLX):
        def submit_speech(self, segment, **kw):
            tts_backend._retire_engine(self)  # runner switch while it is held
            f = Future()
            f.set_result(torch.zeros(1, 2400))
            return f

        def unload(self):
            seen["unload"] = threading.current_thread()

    monkeypatch.setattr(oc, "_finish_tts", lambda backend, wav, kw: (wav, 24000))
    be = DoneMLX()

    async def scenario():
        seen["loop"] = threading.current_thread()
        return await oc._render_via_broker(be, "hi", {})

    try:
        wav, sr = asyncio.run(scenario())
        assert sr == 24000
        assert seen["unload"] is not seen["loop"]
        assert not tts_backend._ENGINE_IN_USE.get(DoneMLX)
    finally:
        tts_backend._ENGINE_IN_USE.pop(DoneMLX, None)
        tts_backend._RETIRED_ENGINES.pop(DoneMLX, None)
