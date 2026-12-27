"""One long chunk that keeps decoding is slow, not stuck.

A finished chunk already extends a render's budget (#1391). OmniVoice decodes a
chunk in steps and said nothing between them, so a single chunk that needed more
than the whole budget was abandoned while it was still working.

The same signal ends a cancelled render at its next step. It used to run to the
end of its text, holding the device while nobody waited for it.

The decode loop here is the real one; only the network is replaced.
"""
from __future__ import annotations

import asyncio
import importlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

torch = pytest.importorskip("torch")

STEPS = 8
BUDGET_S = 0.3


@pytest.fixture
def mm(monkeypatch):
    env = importlib.import_module("services.engine_env")
    monkeypatch.setattr(env, "_compile_runtime_failure", None)
    mod = importlib.import_module("services.model_manager")
    monkeypatch.setattr(mod, "MODEL_LOAD_EXTRA_TIMEOUT_S", 8.0)
    monkeypatch.setattr(mod, "GENERATE_PROGRESS_GRACE_S", 1.0)
    mod._MODEL_LOAD_ACTIVITY.clear()
    yield mod
    mod._MODEL_LOAD_ACTIVITY.clear()


@pytest.fixture
def stops():
    """The live module: other suites purge ``services`` between tests."""
    return importlib.import_module("services.inference_cancellation")


@pytest.fixture
def release():
    event = threading.Event()
    yield event
    event.set()


@pytest.fixture
def pool(release):
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="test-pool")
    yield executor
    release.set()
    executor.shutdown(wait=True)


def _model(on_step):
    """OmniVoice's real decode loop around a fake network calling ``on_step``."""
    from omnivoice.models.omnivoice import (
        GenerationTask, OmniVoice, OmniVoiceGenerationConfig,
    )

    class SlowModel:
        _generate_iterative = OmniVoice._generate_iterative
        _predict_tokens_with_scoring = OmniVoice._predict_tokens_with_scoring
        device = torch.device("cpu")
        config = SimpleNamespace(num_audio_codebook=1, audio_mask_id=31)

        def __init__(self):
            self.llm = object()
            self.steps = 0

        def generate(self):
            config = OmniVoiceGenerationConfig.from_dict({"num_step": STEPS})
            config._generator = None
            task = GenerationTask(1, ["Hi."], [64], [None], [None], [None], [None], [None])
            self._generate_iterative(task, config)
            return "audio"

        def _prepare_inference_inputs(self, *_args):
            return {"input_ids": torch.full((1, 1, 64), 31),
                    "audio_mask": torch.ones((1, 64), dtype=torch.bool)}

        def __call__(self, *, input_ids, **_kwargs):
            on_step(self.steps)
            self.steps += 1
            return SimpleNamespace(logits=torch.zeros((*input_ids.shape, 32)))

    return SlowModel()


def _load(mm, monkeypatch, model, compiled):
    """Load ``model`` the way the app does, with or without the compile thread."""
    env = importlib.import_module("services.engine_env")
    monkeypatch.setattr(mm, "_lazy_torch", lambda: SimpleNamespace(
        float16="float16", float32="float32",
        compile=lambda module, mode: SimpleNamespace(_orig_mod=module)))
    monkeypatch.setattr(mm, "_lazy_omnivoice", lambda: SimpleNamespace(
        from_pretrained=lambda *_a, **_k: model))
    monkeypatch.setattr(mm, "get_best_device", lambda: "cuda" if compiled else "cpu")
    monkeypatch.setattr(env, "should_torch_compile", lambda _device: compiled)
    return mm._load_model_sync()


async def _run(mm, pool, fn, budget=BUDGET_S):
    return await mm.run_on_gpu_pool_guarded(
        fn, what="TTS generate", timeout=budget, queue_timeout=5.0, executor=pool)


@pytest.mark.asyncio
@pytest.mark.parametrize("compiled", [False, True])
async def test_one_long_chunk_outlives_its_budget_while_it_decodes(
    mm, pool, monkeypatch, compiled,
):
    # A busy build machine can take seconds between two steps, or to the first.
    monkeypatch.setattr(mm, "GENERATE_PROGRESS_GRACE_S", 20.0)
    monkeypatch.setattr(mm, "MODEL_LOAD_EXTRA_TIMEOUT_S", 60.0)
    model = _load(mm, monkeypatch, _model(lambda _step: time.sleep(0.4)), compiled)
    assert await _run(mm, pool, model.generate, budget=2.0) == "audio"
    assert model.steps == STEPS


@pytest.mark.asyncio
@pytest.mark.parametrize("compiled", [False, True])
async def test_a_chunk_that_stops_decoding_is_still_abandoned(
    mm, pool, release, monkeypatch, compiled,
):
    def stall_after_two_steps(step):
        if step == 2:
            release.wait(30)

    model = _load(mm, monkeypatch, _model(stall_after_two_steps), compiled)
    started = time.monotonic()
    with pytest.raises(mm.GpuJobTimeoutError):
        await _run(mm, pool, model.generate)
    assert time.monotonic() - started < 5.0  # not the 8 s extension cap


def test_both_decode_loops_report_their_steps():
    """The FlashInfer loop needs CUDA, so it is checked by its source."""
    models = Path(__file__).resolve().parents[1] / "omnivoice" / "models"
    for name in ("omnivoice.py", "omnivoice_flashinfer.py"):
        source = (models / name).read_text(encoding="utf-8")
        loop = source.split("batch_logits = ", 1)[1]
        assert "_notify_decode_step(self)" in loop.split("return [tokens", 1)[0], name


# ── a render nobody waits for ends at its next step ────────────────────────


async def _drained(pool):
    """The worker is free again once a new job gets to run on it."""
    await asyncio.wait_for(asyncio.wrap_future(pool.submit(lambda: None)), 10)


@pytest.mark.asyncio
@pytest.mark.parametrize("compiled", [False, True])
async def test_a_cancelled_render_stops_at_its_next_step(
    mm, pool, release, monkeypatch, compiled,
):
    at_step_two = asyncio.Event()
    loop = asyncio.get_running_loop()

    def on_step(step):
        if step == 2:
            loop.call_soon_threadsafe(at_step_two.set)
            release.wait(10)

    model = _load(mm, monkeypatch, _model(on_step), compiled)
    job = asyncio.ensure_future(mm.run_on_gpu_pool_guarded(
        model.generate, what="TTS generate", timeout=30, queue_timeout=5, executor=pool))
    await asyncio.wait_for(at_step_two.wait(), 10)
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job
    release.set()
    await _drained(pool)
    if compiled:
        await asyncio.wrap_future(mm._compiled_inference_executor.submit(lambda: None))
    assert model.steps == 3 < STEPS


@pytest.mark.asyncio
async def test_a_timed_out_render_stops_once_its_stuck_step_returns(
    mm, pool, release, monkeypatch,
):
    model = _load(mm, monkeypatch, _model(
        lambda step: release.wait(30) if step == 2 else None), False)
    with pytest.raises(mm.GpuJobTimeoutError):
        await mm.run_on_gpu_pool_guarded(
            model.generate, what="TTS generate", timeout=BUDGET_S, queue_timeout=5, executor=pool)
    release.set()
    await _drained(pool)
    assert model.steps == 3


@pytest.mark.parametrize("install", ["_install_compile_fallback", "_install_flashinfer_fallback"])
def test_a_cancel_is_not_taken_for_a_failed_optimization(monkeypatch, stops, install):
    """The fallbacks switch an optimization off and render the text again."""
    manager = importlib.import_module("services.model_manager")
    env = importlib.import_module("services.engine_env")
    marked = []
    monkeypatch.setattr(env, "mark_compile_runtime_failure", marked.append)
    monkeypatch.setattr(env, "mark_flashinfer_runtime_failure", marked.append)
    calls = []

    # Real stops come out of the FlashInfer module, whose file name alone marks
    # an error as a FlashInfer failure.
    scope = {"InferenceCancelled": stops.InferenceCancelled, "calls": calls}
    exec(compile("def generate():\n    calls.append(1)\n    raise InferenceCancelled('cancelled')\n",
                 "omnivoice_flashinfer/torch/_inductor/cudagraph_trees.py", "exec"), scope)
    model = SimpleNamespace(generate=scope["generate"], llm=SimpleNamespace(_orig_mod=object()))
    getattr(manager, install)(model)
    with pytest.raises(stops.InferenceCancelled):
        model.generate()
    assert calls == [1]
    assert marked == []


def test_a_cancel_does_not_retry_without_the_saved_voice(monkeypatch, stops):
    tts = importlib.import_module("services.tts_backend")
    monkeypatch.setattr(tts, "_get_clone_prompt", lambda *_a, **_k: object())
    calls = []

    def generate(**kwargs):
        calls.append(kwargs)
        raise stops.InferenceCancelled("cancelled")

    with pytest.raises(stops.InferenceCancelled):
        tts.generate_with_cached_ref(
            SimpleNamespace(generate=generate), ref_audio="voice.wav", ref_text="hi", text="Hello.")
    assert len(calls) == 1


def test_a_cancel_is_not_reported_as_an_engine_failure(monkeypatch, stops):
    generation = importlib.import_module("api.routers.generation")
    manager = importlib.import_module("services.model_manager")
    monkeypatch.setattr(manager, "release_device_cache",
                        lambda *_a, **_k: pytest.fail("a cancel must not flush the model caches"))
    with pytest.raises(stops.InferenceCancelled):
        generation._oom_friendly_reraise(stops.InferenceCancelled("cancelled"))


def test_the_step_hook_is_silent_outside_a_cancelled_job(stops):
    manager = importlib.import_module("services.model_manager")
    manager._on_decode_step()
    with stops.InferenceCancellation().activate():
        manager._on_decode_step()
