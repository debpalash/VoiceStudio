"""PR 4725 review: streaming sentences on the MLX engine wait in the waiter pool.

``synthesize_stream`` and the ``/ws/tts`` sentence loop dispatch every sentence
through ``run_on_gpu_pool_guarded``. For the MLX engine the job only waits on
its broker future, so it must run in the broker's waiter pool; without
``executor=`` it would sit in a shared GPU slot while it waits and could
starve every other engine (and time out with 503 while the broker has room).
"""
from __future__ import annotations

import asyncio
import importlib
from types import SimpleNamespace

import pytest


def _mods():
    """Resolve the modules at test time, never at collection: other tests
    purge and re-import ``services.*``, and a module object captured at import
    would then be a stale copy the code under test no longer uses."""
    return SimpleNamespace(
        tts_stream=importlib.import_module("api.routers.tts_stream"),
        broker=importlib.import_module("services.mlx_batch_broker"),
        model_manager=importlib.import_module("services.model_manager"),
    )


class FakeMLX:
    id = "omnivoice-mlx"
    sample_rate = 24000

    def submit_speech(self, *a, **kw):  # marks it as a broker engine
        raise AssertionError("not called: dispatch is captured")


class FakeTorch:
    id = "omnivoice"
    sample_rate = 24000


@pytest.fixture
def mods():
    return _mods()


@pytest.fixture
def captured(monkeypatch, mods):
    calls: list = []
    model_manager, tts_stream = mods.model_manager, mods.tts_stream

    async def fake_guarded(fn, *, what, timeout, executor=None, **kw):
        calls.append(executor)
        return "wav", 24000, 0.01

    monkeypatch.setattr(model_manager, "run_on_gpu_pool_guarded", fake_guarded)
    monkeypatch.setattr(model_manager, "generate_timeout_s", lambda s, engine=None: 5.0)
    monkeypatch.setattr(tts_stream, "split_stream_sentences", lambda t, l, p=None, **_k: ["One.", "Two."])
    return calls


def _drain(agen):
    async def run():
        return [x async for x in agen]
    return asyncio.run(run())


@pytest.mark.parametrize("backend_cls, want_pool", [(FakeMLX, True), (FakeTorch, False)])
def test_ws_sentence_loop_passes_the_engine_executor(captured, mods, monkeypatch, backend_cls, want_pool):
    audio_io = importlib.import_module("services.audio_io")

    class _Pcm:
        def numpy(self):
            return self

        def tobytes(self):
            return b"\x00\x00"

    monkeypatch.setattr(audio_io, "pcm16_mono", lambda wav: _Pcm())
    out = _drain(mods.tts_stream._ws_pcm_chunks(backend_cls(), {}, "One. Two.", "en", native=False))
    assert len(out) == 2
    want = mods.broker.waiter_pool() if want_pool else None
    assert captured == [want, want]


@pytest.mark.parametrize("backend_cls, want_pool", [(FakeMLX, True), (FakeTorch, False)])
def test_synthesize_stream_passes_the_engine_executor(captured, mods, monkeypatch, backend_cls, want_pool):
    backend = backend_cls()
    tts_stream = mods.tts_stream

    async def resolve(engine):
        return backend

    async def routing(be, caps):
        return {"routing_status": "ok", "routing_reason": ""}

    async def no_evict(engine_id):
        return None

    device_caps = importlib.import_module("core.device_caps")
    engine_memory = importlib.import_module("services.engine_memory")
    engine_routing = importlib.import_module("services.engine_routing")

    monkeypatch.setattr(tts_stream, "_resolve_stream_backend", resolve)
    monkeypatch.setattr(tts_stream, "build_stream_kwargs", lambda data: {})
    monkeypatch.setattr(engine_routing, "runtime_compute_profile_async", routing)
    monkeypatch.setattr(device_caps, "detect_host_caps", lambda: {})
    monkeypatch.setattr(engine_memory, "evict_other_tts_engines", no_evict)

    out = _drain(tts_stream.synthesize_stream("One. Two.", engine=backend.id, language="en"))
    assert len(out) == 2
    want = mods.broker.waiter_pool() if want_pool else None
    assert captured == [want, want]
