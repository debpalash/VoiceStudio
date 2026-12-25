"""Runner=mlx must keep previews, warmup and the dub preload off the PyTorch model."""
from __future__ import annotations

import asyncio
import importlib
from pathlib import Path

import pytest
import torch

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
    is_loaded = True
    calls: list = []
    ready: list = []

    @classmethod
    def is_available(cls):
        return True, ""

    def generate(self, text, **kw):
        FakeMLX.calls.append((text, kw))
        return torch.ones(1, 2400) * 0.1

    def submit_speech(self, text, **kw):
        from concurrent.futures import Future

        fut = Future()
        fut.set_result(self.generate(text, **kw))
        return fut

    def ensure_ready(self):
        FakeMLX.ready.append(1)

    def unload(self):
        pass


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    _bind_current_modules()
    monkeypatch.delenv("OMNIVOICE_RUNNER", raising=False)
    monkeypatch.delenv("OMNIVOICE_PRELOAD_TTS_ASR", raising=False)
    monkeypatch.setattr("core.prefs._PREFS_PATH", str(tmp_path / "prefs.json"))
    runner.reset_load_failure()
    monkeypatch.setattr(runner, "mlx_available", lambda: (True, "ready"))
    monkeypatch.setattr(runner, "_weights_installed", lambda: True)
    monkeypatch.setattr(tts_backend, "ensure_engine_licence", lambda cls: None)
    real = tts_backend.get_backend_class
    monkeypatch.setattr(
        tts_backend, "get_backend_class",
        lambda bid: FakeMLX if bid == "omnivoice-mlx" else real(bid),
    )
    FakeMLX.calls, FakeMLX.ready = [], []
    tts_backend._ENGINE_INSTANCES.pop(FakeMLX, None)
    yield
    tts_backend._ENGINE_INSTANCES.pop(FakeMLX, None)


def _runner(value):
    from core import prefs

    prefs.set_("omnivoice_runner", value)


class _Loader:
    """Stands in for the PyTorch loader and counts calls."""

    def __init__(self):
        self.calls = 0

    async def __call__(self, *a, **kw):
        self.calls += 1
        raise RuntimeError("pytorch loader called")


def _patch_render(monkeypatch, loader):
    from api.routers import generation

    async def pool(fn, **kw):
        return fn()

    async def mark(audio, rate, **kw):
        return audio

    monkeypatch.setattr(generation, "get_model", loader)
    monkeypatch.setattr(generation, "run_on_gpu_pool_guarded", pool)
    monkeypatch.setattr(generation, "_safe_torchaudio_save", lambda *a, **k: None)
    monkeypatch.setattr("services.watermark.mark_synthetic_async", mark)
    monkeypatch.setattr("api.routers.archetypes._is_unusable_audio", lambda t: False)


def _render(tmp_path):
    from api.routers.archetypes import _render_archetype_wav

    a = {"language": "en", "instruct": "female", "sample_script": "Hi", "seed": 3}
    asyncio.run(_render_archetype_wav(a, Path(tmp_path) / "p.wav"))


def test_preview_mlx_renders_on_mlx_without_pytorch(monkeypatch, tmp_path):
    loader = _Loader()
    _patch_render(monkeypatch, loader)
    _runner("mlx")
    _render(tmp_path)
    assert loader.calls == 0
    assert len(FakeMLX.calls) == 1 and FakeMLX.calls[0][1]["instruct"] == "female"


def test_preview_pytorch_default_still_loads_model(monkeypatch, tmp_path):
    loader = _Loader()
    _patch_render(monkeypatch, loader)
    with pytest.raises(RuntimeError, match="pytorch loader called"):
        _render(tmp_path)
    assert loader.calls == 1 and not FakeMLX.calls


def _warm():
    from api.routers.setup import wizard

    async def go():
        await wizard.setup_warmup()
        await asyncio.gather(*list(wizard._warmup_tasks))

    asyncio.run(go())


def test_warmup_mlx_warms_mlx_not_pytorch(monkeypatch):
    loader = _Loader()
    monkeypatch.setattr(model_manager, "get_model", loader)
    _runner("mlx")
    _warm()
    assert loader.calls == 0 and FakeMLX.ready == [1]


def test_warmup_pytorch_default_still_loads_model(monkeypatch):
    loader = _Loader()
    monkeypatch.setattr(model_manager, "get_model", loader)
    _warm()
    assert loader.calls == 1 and FakeMLX.ready == []


def test_dub_preload_follows_runner(monkeypatch):
    from api.routers import dub_core

    assert dub_core._preload_pytorch_tts_asr() is False
    monkeypatch.setenv("OMNIVOICE_PRELOAD_TTS_ASR", "1")
    assert dub_core._preload_pytorch_tts_asr() is True
    _runner("mlx")
    assert dub_core._preload_pytorch_tts_asr() is False


def _selftest(monkeypatch, loader):
    """Run engine_selftest("omnivoice"); return the engine classes it instantiated."""
    from api.routers import engines

    seen = []
    pt = tts_backend._REGISTRY["omnivoice"]
    monkeypatch.setattr(pt, "is_available", classmethod(lambda c: (True, "")))
    monkeypatch.setattr(tts_backend, "get_model", loader, raising=False)
    monkeypatch.setattr(pt, "_ensure_loaded", lambda self: (_ for _ in ()).throw(
        RuntimeError("pytorch load")) if not loader.__setattr__("calls", loader.calls + 1) else None)

    def inst(cls, **kw):
        seen.append(cls)
        return _FakePT() if cls is pt else FakeMLX()

    monkeypatch.setattr(engines, "_get_engine_instance", inst)
    res = engines.engine_selftest("omnivoice")
    return seen, res, pt


class _FakePT:
    sample_rate = 24000

    def generate(self, text, **kw):
        return torch.ones(1, 2400) * 0.1


def test_selftest_mlx_uses_mlx_engine_not_pytorch(monkeypatch):
    loader = _Loader()
    _runner("mlx")
    seen, res, pt = _selftest(monkeypatch, loader)
    assert seen == [FakeMLX]
    assert res.ok and res.id == "omnivoice"
    assert loader.calls == 0


def test_selftest_pytorch_keeps_old_path(monkeypatch):
    loader = _Loader()
    _runner("pytorch")
    seen, res, pt = _selftest(monkeypatch, loader)
    assert seen == [pt]
    assert res.ok and not FakeMLX.calls
