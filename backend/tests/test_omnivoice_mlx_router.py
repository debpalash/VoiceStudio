"""The no-429 broker serves ONLY ``omnivoice-mlx``.

Drives the real ``create_speech`` handler. Admission control is forced to
refuse: the PyTorch ``omnivoice`` id must still get its 429, while the MLX id
queues on the broker and never reaches admission.
"""
from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("mlx_audio")

from fastapi import HTTPException  # noqa: E402

from api.routers import openai_compat as oc  # noqa: E402
from engines.omnivoice_mlx.backend import OmniVoiceMLXBackend  # noqa: E402


class _Res:
    def __init__(self, i):
        self.segment_idx, self.sample_rate = i, 24000
        self.audio = (0.1 * np.sin(np.arange(4800) / 7.0)).astype(np.float32)


class _Model:
    def __init__(self):
        self.audio_tokenizer = object()
        self.gate = threading.Event(); self.gate.set()
        self.entered = threading.Event()
        self.batches = []

    def generate(self, **kw):
        self.batches.append(1); self.entered.set(); self.gate.wait(10)
        yield _Res(0)

    def generate_batch(self, **kw):
        self.batches.append(len(kw["text"])); self.entered.set(); self.gate.wait(10)
        return [_Res(i) for i in range(len(kw["text"]))]


@pytest.fixture
def env(monkeypatch):
    calls = {"admission": 0}

    def refuse(**kw):
        calls["admission"] += 1
        e = TimeoutError("pool saturated"); e.retry_after = 7
        raise e

    monkeypatch.setattr("services.model_manager.check_gpu_admission", refuse)

    async def ok_profile(*a, **k):
        return {"routing_status": "ok"}

    monkeypatch.setattr("services.engine_routing.runtime_compute_profile_async", ok_profile)
    monkeypatch.setattr("services.engine_routing.routing_notice", lambda r: None)

    async def no_evict(_id):
        return None

    monkeypatch.setattr("services.engine_memory.evict_other_tts_engines", no_evict)
    monkeypatch.setattr("services.pronunciation.prepare_speech_text",
                        lambda t, lang, profile_id=None: t)
    calls["backends"] = {}
    monkeypatch.setattr(oc, "_resolve_engine", lambda mid: calls["backends"][mid])
    yield calls
    for b in calls["backends"].values():
        if hasattr(b, "shutdown_broker"):
            b.shutdown_broker()


def _mlx(monkeypatch):
    b = OmniVoiceMLXBackend(); b.m = _Model()
    monkeypatch.setattr(b, "_ensure_loaded", lambda: b.m)
    b._model = b.m  # warm: the handler skips the GPU-pool load hop
    return b


def _req(model):
    return oc.SpeechRequest(model=model, input="hello there", voice="default",
                            response_format="wav")


def test_pytorch_omnivoice_still_gets_its_429(env):
    pt = SimpleNamespace(id="omnivoice", sample_rate=24000, ensure_ready=lambda: None)
    env["backends"]["omnivoice"] = pt
    with pytest.raises(HTTPException) as ei:
        asyncio.run(oc.create_speech(_req("omnivoice")))
    assert ei.value.status_code == 429
    assert ei.value.headers["Retry-After"] == "7"
    assert env["admission"] == 1


def test_mlx_queues_instead_of_429_and_skips_admission(env, monkeypatch):
    be = _mlx(monkeypatch); env["backends"]["omnivoice-mlx"] = be

    async def go():
        return await asyncio.gather(
            *[oc.create_speech(_req("omnivoice-mlx")) for _ in range(4)])

    resp = asyncio.run(go())
    assert [r.status_code for r in resp] == [200] * 4
    assert env["admission"] == 0  # admission control never consulted


def test_mlx_concurrent_requests_share_a_batch_when_piled_up(env, monkeypatch):
    be = _mlx(monkeypatch); env["backends"]["omnivoice-mlx"] = be
    be.m.gate.clear()

    async def go():
        t_first = asyncio.create_task(oc.create_speech(_req("omnivoice-mlx")))
        tasks = [t_first]
        for _ in range(500):  # bounded wait, 5 s deadline
            if be.m.entered.is_set() or t_first.done():
                break
            await asyncio.sleep(0.01)
        else:
            pytest.fail('first request never entered the model')
        assert be.m.entered.is_set()
        tasks += [asyncio.create_task(oc.create_speech(_req("omnivoice-mlx")))
                  for _ in range(3)]
        for _ in range(100):  # let the other three reach the queue
            if be._get_broker().stats()["queued"] == 3:
                break
            await asyncio.sleep(0.02)
        be.m.gate.set()
        return await asyncio.gather(*tasks)

    assert [r.status_code for r in asyncio.run(go())] == [200] * 4
    assert be.m.batches == [1, 3]  # idle request alone, the 3 piled ones batched


def test_mlx_full_queue_is_the_only_429(env, monkeypatch):
    monkeypatch.setenv("OMNIVOICE_MLX_MAX_QUEUE", "1")
    be = _mlx(monkeypatch); env["backends"]["omnivoice-mlx"] = be
    be.m.gate.clear()

    async def go():
        t1 = t_first = asyncio.create_task(oc.create_speech(_req("omnivoice-mlx")))
        for _ in range(500):  # bounded wait, 5 s deadline
            if be.m.entered.is_set() or t_first.done():
                break
            await asyncio.sleep(0.01)
        else:
            pytest.fail('first request never entered the model')
        assert be.m.entered.is_set()
        t2 = asyncio.create_task(oc.create_speech(_req("omnivoice-mlx")))
        for _ in range(300):
            if be._get_broker().stats()["queued"] >= 1:
                break
            await asyncio.sleep(0.01)
        with pytest.raises(HTTPException) as ei:
            await oc.create_speech(_req("omnivoice-mlx"))
        be.m.gate.set()
        return ei.value, await asyncio.gather(t1, t2)

    err, done = asyncio.run(go())
    assert err.status_code == 429 and int(err.headers["Retry-After"]) >= 1
    assert [r.status_code for r in done] == [200, 200]


def test_router_timeout_cancels_the_queued_item(env, monkeypatch):
    """wait_for timeout -> wrap_future cancel -> the queued item never runs."""
    be = _mlx(monkeypatch); env["backends"]["omnivoice-mlx"] = be
    monkeypatch.setattr("services.model_manager.generate_timeout_s",
                        lambda *a, **k: 0.3)
    be.m.gate.clear()
    first = be.submit_speech("first")
    assert be.m.entered.wait(3)

    async def go():
        with pytest.raises(TimeoutError):
            await oc._render_via_broker(be, "queued behind", {})

    asyncio.run(go())
    be.m.gate.set()
    first.result(5)
    deadline = 0
    while be._get_broker().stats()["queued"] and deadline < 200:
        deadline += 1
        threading.Event().wait(0.01)
    assert be._get_broker().stats()["queued"] == 0
    assert be.m.batches == [1]  # the cancelled item was never run


def test_full_queue_returns_429_over_real_http(env, monkeypatch):
    """A real HTTP request (TestClient) hits a genuinely full broker queue."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.setenv("OMNIVOICE_MLX_MAX_QUEUE", "1")
    be = _mlx(monkeypatch); env["backends"]["omnivoice-mlx"] = be
    be.m.gate.clear()
    app = FastAPI()
    app.include_router(oc.router)
    app.dependency_overrides[oc.require_consumer] = lambda: None
    body = {"model": "omnivoice-mlx", "input": "hello there", "voice": "default",
            "response_format": "wav"}
    results = []

    def post():
        with TestClient(app) as c:
            results.append(c.post("/v1/audio/speech", json=body))

    t1 = threading.Thread(target=post); t1.start()
    assert be.m.entered.wait(5)  # first request is inside the model
    t2 = threading.Thread(target=post); t2.start()
    for _ in range(300):
        if be._get_broker().stats()["queued"] >= 1:
            break
        threading.Event().wait(0.01)
    with TestClient(app) as c:
        r = c.post("/v1/audio/speech", json=body)
    be.m.gate.set(); t1.join(10); t2.join(10)
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) >= 1
    assert r.headers["X-OmniVoice-Retryable"] == "true"
    assert sorted(x.status_code for x in results) == [200, 200]


def test_stalled_reference_preparation_is_bounded_and_keeps_the_lease(env, monkeypatch):
    """A stalled recognizer times the request out; the worker keeps the lease
    until it returns, then its late item is cancelled and the lease released."""
    from services import tts_backend

    be = _mlx(monkeypatch); env["backends"]["omnivoice-mlx"] = be
    monkeypatch.setattr("services.model_manager.generate_timeout_s",
                        lambda *a, **k: 0.3)
    be.m.gate.clear()
    first = be.submit_speech("first")  # keeps the broker busy
    assert be.m.entered.wait(3)
    stalled, release = threading.Event(), threading.Event()

    def slow_prepare(ref_audio, ref_text):
        stalled.set()
        release.wait(10)  # the recognizer hangs until the test releases it
        return None

    monkeypatch.setattr(be, "_prepare_ref", slow_prepare)
    leases = lambda: tts_backend._ENGINE_IN_USE.get(type(be), 0)  # noqa: E731
    base = leases()  # the busy render's own lease

    def wait_leases(n):
        for _ in range(300):
            if leases() == n:
                return
            threading.Event().wait(0.01)
    loop = asyncio.new_event_loop()  # stays alive, like the server's loop
    try:
        async def go():
            with pytest.raises(TimeoutError, match="reference preparation"):
                await asyncio.wait_for(oc._render_via_broker(be, "late", {}), 5)

        loop.run_until_complete(go())
        assert stalled.is_set()
        assert leases() == base + 1  # the preparation worker still holds the engine
        release.set()

        async def settle():
            for _ in range(300):
                if leases() == base:
                    return
                await asyncio.sleep(0.01)

        loop.run_until_complete(settle())
        assert leases() == base  # released once the worker returned
    finally:
        release.set()
        be.m.gate.set()
        first.result(5)
        loop.close()
    wait_leases(0)
    assert leases() == 0
    assert be._get_broker().stats()["queued"] == 0
    assert be.m.batches == [1]  # the abandoned item was dropped, never rendered
