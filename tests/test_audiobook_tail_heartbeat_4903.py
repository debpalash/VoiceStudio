"""A chapter is not abandoned after its last chunk, while it is being finished (#4903).

Per-chunk heartbeats (#2287) stop when synthesis does. A long chapter then still
has to be joined, watermarked in 30 s slices and written. A render already past
its text-scaled budget was abandoned there with progress at 100%.

Pinned here:
  * each marked slice reports progress, so finishing extends the deadline;
  * loading a finished segment from the cache reports progress too;
  * a slice that never returns is still abandoned;
  * the timeout message says finished segments are reused.

Timings are tenths of seconds via monkeypatched constants.
"""
from __future__ import annotations

import asyncio
import importlib
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
import torch

SR = 100  # tiny rate: one 30 s watermark slice is 3000 samples


@pytest.fixture
def mm(monkeypatch):
    mod = importlib.import_module("services.model_manager")
    monkeypatch.setattr(mod, "MODEL_LOAD_EXTRA_TIMEOUT_S", 5.0)
    monkeypatch.setattr(mod, "GENERATE_PROGRESS_GRACE_S", 0.6)
    mod._MODEL_LOAD_ACTIVITY.clear()
    yield mod
    mod._MODEL_LOAD_ACTIVITY.clear()


@pytest.fixture
def release():
    ev = threading.Event()
    yield ev
    ev.set()


@pytest.fixture
def pool(release):
    ex = ThreadPoolExecutor(max_workers=1, thread_name_prefix="test-pool")
    yield ex
    release.set()
    ex.shutdown(wait=True)


def _watermark(monkeypatch, embed):
    wm = importlib.import_module("services.watermark")
    monkeypatch.setattr(wm, "_check_available", lambda: True)
    monkeypatch.setattr(wm, "_get_generator", lambda *a, **k: object())
    monkeypatch.setattr(wm, "_embed_chunk", lambda gen, seg, sr, msg: embed(seg))
    # The first use imports AudioSeal. Do it before the clock starts: that import
    # alone can use up these budgets of tenths of a second (always on Windows CI).
    with wm._eager_audioseal():
        pass
    return wm


def _render(mm, pool, wm, timeout=0.3):
    return asyncio.run(mm.run_on_gpu_pool_guarded(
        lambda: wm.embed_watermark(torch.zeros(1, 30 * SR * 8), SR, force=True),
        what="Audiobook chapter", timeout=timeout, queue_timeout=5.0, executor=pool,
    ))


def test_marking_a_long_chapter_keeps_its_render_alive(monkeypatch, mm, pool, release):
    def slow_but_working(seg):
        release.wait(0.2)  # 8 slices: 1.6 s, well past the budget and the grace
        return seg

    wm = _watermark(monkeypatch, slow_but_working)
    assert _render(mm, pool, wm).shape[-1] == 30 * SR * 8


def test_a_marking_step_that_never_returns_is_still_abandoned(monkeypatch, mm, pool, release):
    def stuck(seg):
        release.wait(10)
        return seg

    wm = _watermark(monkeypatch, stuck)
    with pytest.raises(mm.GpuJobTimeoutError):
        _render(mm, pool, wm)


def test_reusing_a_finished_segment_reports_progress(monkeypatch, mm):
    ab = importlib.import_module("services.audiobook")
    beats = []
    monkeypatch.setattr(mm, "report_generate_progress", lambda: beats.append(1))

    class Cached:
        def load(self, span, nonce=0):
            return torch.zeros(SR)

    spans = [ab.Span(voice_id=None, text=f"Line {i}.") for i in range(3)]
    ab.synthesize_chapter(spans, lambda *a, **k: pytest.fail("synthesized"), SR,
                          segment_cache=Cached())
    assert len(beats) == 3


def test_the_timeout_says_finished_segments_are_reused(monkeypatch, mm):
    router = importlib.import_module("api.routers.audiobook")
    ab = importlib.import_module("services.audiobook")
    gateway = importlib.import_module("services.gpu_gateway")

    async def prepared(*a, **k):
        return (lambda *a, **k: None), SR, (lambda v: {}), "omnivoice"

    async def overran(*a, **k):
        raise mm.GpuJobTimeoutError("Audiobook chapter ran too long.")

    monkeypatch.setattr(router, "_prepare_synth", prepared)
    monkeypatch.setattr(router, "_resolve_voice", lambda pid: {})
    monkeypatch.setattr(gateway, "run", overran)
    chapter = ab.Chapter(title="One", spans=[ab.Span(voice_id=None, text="Hi.")])

    with pytest.raises(mm.GpuJobTimeoutError, match="saved and reused"):
        asyncio.run(router._run_chapter(
            chapter, default_voice=None, language=None, opts=router.ExpressiveOptions(),
            voice_map=None, lexicon=None, cache_dir="unused",
        ))
