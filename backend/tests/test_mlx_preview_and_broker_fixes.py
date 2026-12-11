"""CodeRabbit PR 4725: preview lease/finishing/cancel, community 429, later-group cancel."""
from __future__ import annotations

import asyncio
import threading
from concurrent.futures import Future

import pytest
import torch

from services import tts_backend as tb
from services.mlx_batch_broker import BrokerQueueFull, MLXBatchBroker, executor_for


class Eng:
    id = "omnivoice-mlx"
    sample_rate = 24000
    is_loaded = True
    unloads = 0
    peak = 0.01  # quiet but valid

    def unload(self):
        Eng.unloads += 1

    def shutdown_broker(self):
        pass

    def submit_speech(self, text, **kw):
        torch.manual_seed(1)
        x = torch.nn.functional.avg_pool1d(torch.randn(1, 1, 48000), 5, 1, 2)[0]
        f = Future()
        f.set_result(x / x.abs().max() * self.peak)
        return f


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(tb, "ensure_engine_licence", lambda cls: None)
    monkeypatch.setattr(tb, "get_backend_class", lambda bid: Eng)
    Eng.unloads = 0
    tb._ENGINE_INSTANCES.pop(Eng, None)
    yield
    for d in (tb._ENGINE_INSTANCES, tb._ENGINE_IN_USE, tb._RETIRED_ENGINES):
        d.pop(Eng, None)


def test_preview_holds_a_lease_from_lookup_until_render_ends(monkeypatch):
    import services.omnivoice_runner as runner
    from api.routers import archetypes

    monkeypatch.setattr(runner, "effective_engine_id", lambda e: "omnivoice-mlx")
    seen = {}

    async def fake_impl(a, out, *, allow_model_load=True, leased_mlx=None, mlx_lease=None):
        seen["inst"] = leased_mlx
        seen["in_use"] = tb._ENGINE_IN_USE.get(Eng)
        tb.drop_engine_instance("omnivoice-mlx")  # runner switch while queued
        seen["unloads_during"] = Eng.unloads

    monkeypatch.setattr(archetypes, "_render_archetype_wav_on", fake_impl)
    asyncio.run(archetypes._render_archetype_wav({}, None))
    assert seen["in_use"] == 1 and seen["unloads_during"] == 0
    assert Eng.unloads == 1  # deferred unload ran once the render finished


def test_quiet_mlx_preview_is_finished_before_the_audibility_check(monkeypatch, tmp_path):
    from api.routers import archetypes
    import api.routers.generation as gen
    import services.watermark as wm

    saved = []

    async def passthru(t, sr, **kw):
        return t

    monkeypatch.setattr(wm, "mark_synthetic_async", passthru)
    monkeypatch.setattr(gen, "_safe_torchaudio_save", lambda p, t, sr: saved.append(t))
    a = {"instruct": "female", "language": None, "sample_script": "hello there"}
    asyncio.run(archetypes._render_archetype_wav_on(a, tmp_path / "o.wav", leased_mlx=Eng()))
    assert saved and saved[0].abs().max().item() > 0.5  # normalised, not the raw 0.01


def test_mlx_waits_off_the_shared_gpu_pool():
    assert executor_for(Eng()) is not None and executor_for(object()) is None
    gate, running = threading.Event(), []
    pool = executor_for(Eng())
    futs = [pool.submit(lambda: (running.append(1), gate.wait(5))) for _ in range(3)]
    try:
        for _ in range(100):
            if len(running) == 3:
                break
            threading.Event().wait(0.02)
        assert len(running) == 3  # three waiters at once, none queued behind a worker
    finally:
        gate.set()
        [f.result(5) for f in futs]


def test_abandoned_preview_cancels_its_broker_future():
    from api.routers.archetypes import _wait_broker_future
    from services.inference_cancellation import InferenceCancellation

    fut, scope, err = Future(), InferenceCancellation(), []
    active = threading.Event()

    def job():
        with scope.activate():
            active.set()  # cancel only once the scope is really active
            try:
                _wait_broker_future(fut)
            except TimeoutError as e:
                err.append(e)

    t = threading.Thread(target=job); t.start()
    assert active.wait(5)
    scope.cancel()
    t.join(5)
    assert not t.is_alive()
    assert err and fut.cancelled()


def test_community_preview_propagates_queue_full(monkeypatch):
    from api.routers import community

    async def load(*a):
        return None, [{"id": "x", "type": "preset"}], None, None

    async def to_thread(fn, *a):
        return (None, [{"id": "x", "type": "preset"}], None, None)

    async def full(item, path):
        raise BrokerQueueFull("full", retry_after=4)

    monkeypatch.setattr(community.asyncio, "to_thread", to_thread)
    monkeypatch.setattr(community, "_find_item", lambda items, i: items[0])
    monkeypatch.setattr(community, "_canonical_archetype", lambda item: None)
    monkeypatch.setattr(community, "_preset_preview_path", lambda item: None)
    monkeypatch.setattr(community, "_render_preset_atomic", full)
    with pytest.raises(BrokerQueueFull):
        asyncio.run(community.community_preview("x"))


def test_cancelled_item_in_a_later_group_is_not_synthesised():
    """``b`` and ``c`` are drained into ONE batch with two groups. ``c`` is
    cancelled while the earlier group (``b``) is already running: claiming items
    per group lets that cancel succeed and ``c`` is discarded, never rendered.
    (Claiming the whole batch up front made ``c`` uncancellable here.)"""
    started = {p: threading.Event() for p in "abc"}
    gates = {p: threading.Event() for p in "abc"}
    ran, discarded, discard_seen = [], [], threading.Event()

    def run(payloads):
        ran.extend(payloads)
        for p in payloads:
            started[p].set()
        for p in payloads:
            gates[p].wait(5)
        return list(payloads)

    def on_discard(payload):
        discarded.append(payload)
        discard_seen.set()

    b = MLXBatchBroker(run, max_batch=8, on_discard=on_discard)
    try:
        first = b.submit("a", ("k0",))
        assert started["a"].wait(5)  # worker busy: b and c pile up behind a
        late1, late2 = b.submit("b", ("k1",)), b.submit("c", ("k2",))
        gates["a"].set()
        assert first.result(5) == "a"
        assert started["b"].wait(5)  # earlier group of the b+c batch is running
        assert late2.cancel()  # later group not claimed yet: cancel still wins
        gates["b"].set()
        assert late1.result(5) == "b"
        assert discard_seen.wait(5)  # the worker reached c and dropped it
        assert "c" not in ran and discarded == ["c"]
    finally:
        for g in gates.values():
            g.set()
        b.shutdown()


def test_catalogue_lists_the_mlx_omnivoice_checkpoint():
    import yaml
    from pathlib import Path

    data = yaml.safe_load((Path(__file__).parent.parent / "config" / "models.yaml").read_text())
    rows = data["models"] if isinstance(data, dict) else data
    hit = [m for m in rows if m["repo_id"] == "mlx-community/OmniVoice-bf16"]
    assert hit and hit[0]["engines"] == ["omnivoice-mlx"]
    assert "Model Catalogue" in tb._INSTALL_HINTS["omnivoice-mlx"]
