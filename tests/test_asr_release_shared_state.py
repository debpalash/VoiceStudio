"""#4573: releasing the transcription ASR must return the memory it used.

The backend stayed at ~18 GB of GPU memory after MLX Whisper transcriptions
and an Unload all, while the loaded-model list showed nothing. Two kinds of
state outlived the warm instance: mlx-whisper's library-level weight singleton
(with MLX's buffer cache) and the module-level wav2vec2 aligner cache. The
warm release dropped only the instance, and no engine's unload reached the
aligners.
"""
from __future__ import annotations

import importlib
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

# Resolved per test, not at import: a module-level binding can outlive a
# sys.modules replacement and patch a different module than the app uses.


@pytest.fixture
def ab():
    return importlib.import_module("services.asr_backend")


@pytest.fixture
def model_lifecycle():
    return importlib.import_module("services.model_lifecycle")


@pytest.fixture
def mm():
    return importlib.import_module("services.model_manager")


@pytest.fixture(autouse=True)
def _isolated_state(ab, monkeypatch):
    ab._ALIGN_CACHE.clear()
    monkeypatch.setattr(ab, "_transcribe_backend", None)
    monkeypatch.setattr(ab, "_transcribe_backend_key", None)
    monkeypatch.setattr(ab, "_capture_backend", None)
    yield
    ab._ALIGN_CACHE.clear()


@pytest.fixture
def mlx_runtime(monkeypatch):
    holder = SimpleNamespace(model=object(), model_path="local-model")
    clear = Mock()
    monkeypatch.setitem(sys.modules, "mlx_whisper.transcribe", SimpleNamespace(ModelHolder=holder))
    monkeypatch.setitem(sys.modules, "mlx.core", SimpleNamespace(clear_cache=clear))
    return SimpleNamespace(holder=holder, clear=clear)


def _warm(ab, monkeypatch, backend):
    monkeypatch.setattr(ab, "_transcribe_backend", backend)
    monkeypatch.setattr(ab, "_transcribe_backend_key", ("warm",))


def test_releasing_warm_mlx_whisper_frees_its_weights_and_aligners(ab, monkeypatch, mlx_runtime):
    ab._ALIGN_CACHE[("vi", "mps")] = (object(), {})
    _warm(ab, monkeypatch, ab.MLXWhisperBackend("local-model"))

    assert ab.release_transcription_backend(0.0) is True

    assert mlx_runtime.holder.model is None, "the library singleton kept the weights"
    mlx_runtime.clear.assert_called()
    assert ab._ALIGN_CACHE == {}, "the aligner stayed resident"


def test_the_shared_singleton_stays_while_dictation_uses_mlx_whisper(ab, monkeypatch, mlx_runtime):
    weights = mlx_runtime.holder.model
    ab._ALIGN_CACHE[("en", "mps")] = (object(), {})
    _warm(ab, monkeypatch, ab.MLXWhisperBackend("local-model"))
    monkeypatch.setattr(ab, "_capture_backend", ab.MLXWhisperBackend("local-model"))

    assert ab.release_transcription_backend(0.0) is True

    assert mlx_runtime.holder.model is weights
    assert ab._ALIGN_CACHE == {}


def test_releasing_any_warm_engine_frees_the_shared_aligners(ab, monkeypatch):
    ab._ALIGN_CACHE[("de", "cuda")] = (object(), {})
    _warm(ab, monkeypatch, SimpleNamespace(unload=Mock()))

    assert ab.release_transcription_backend(0.0) is True

    assert ab._ALIGN_CACHE == {}


def test_engine_unloads_release_the_shared_aligners(ab, monkeypatch, mlx_runtime):
    ab._ALIGN_CACHE[("fr", "mps")] = (object(), {})
    ab.MLXWhisperBackend("local-model").unload()
    assert ab._ALIGN_CACHE == {}

    ab._ALIGN_CACHE[("fr", "cuda")] = (object(), {})
    whisperx = ab.WhisperXBackend.__new__(ab.WhisperXBackend)
    whisperx._asr = object()
    whisperx.unload()
    assert ab._ALIGN_CACHE == {}


def test_a_language_without_an_aligner_is_not_reported_as_loaded(ab):
    ab._ALIGN_CACHE[("xx", "mps")] = None
    assert ab.loaded_align_models() == []
    assert ab.release_align_models() is False


@pytest.mark.asyncio
async def test_resident_aligners_are_listed_and_unloadable(ab, model_lifecycle, monkeypatch):
    released = []
    monkeypatch.setattr(
        "services.model_manager.release_device_cache",
        lambda **kw: released.append(kw),
    )
    ab._ALIGN_CACHE[("vi", "mps")] = (object(), {})

    listed = {m["id"]: m for m in model_lifecycle.list_loaded()["models"]}
    assert listed["asr-aligner"]["unloadable"] is True
    assert listed["asr-aligner"]["checkpoint"] == "vi"
    assert listed["asr-aligner"]["device"] == "mps"

    ab._ALIGN_CACHE[("vi", "cpu")] = (object(), {})
    listed = {m["id"]: m for m in model_lifecycle.list_loaded()["models"]}
    assert listed["asr-aligner"]["device"] == "cpu, mps"

    result = await model_lifecycle.unload("asr-aligner")

    assert result == {"unloaded": "asr-aligner", "success": True}
    assert ab._ALIGN_CACHE == {}
    assert released, "the allocator kept the aligner's blocks"
    assert "asr-aligner" not in {m["id"] for m in model_lifecycle.list_loaded()["models"]}


@pytest.mark.asyncio
async def test_unload_all_releases_the_aligners(model_lifecycle, monkeypatch):
    seen = []

    async def fake_unload(model_id):
        seen.append(model_id)
        return {"unloaded": model_id, "success": False, "reason": "not loaded"}

    monkeypatch.setattr(model_lifecycle, "unload", fake_unload)
    monkeypatch.setattr(model_lifecycle, "list_loaded", lambda: {"models": []})

    await model_lifecycle.unload_all()

    assert "asr-aligner" in seen


def test_free_vram_clears_the_mlx_buffer_cache(mm, monkeypatch):
    clear = Mock()
    monkeypatch.setitem(sys.modules, "mlx.core", SimpleNamespace(clear_cache=clear))
    monkeypatch.setattr(mm, "release_device_cache", lambda **kw: None)

    mm.free_vram()

    clear.assert_called_once()


def test_free_vram_never_imports_mlx(mm, monkeypatch):
    monkeypatch.delitem(sys.modules, "mlx.core", raising=False)
    monkeypatch.setattr(mm, "release_device_cache", lambda **kw: None)

    mm.free_vram()

    assert "mlx.core" not in sys.modules



@pytest.fixture
def align_runtime(monkeypatch):
    loaded = (object(), {})
    monkeypatch.setitem(sys.modules, "whisperx", SimpleNamespace(load_align_model=lambda **_kw: loaded))
    monkeypatch.setattr("core.windows_rocm.pipelines.pipeline_error", lambda _device: None)
    monkeypatch.setattr("core.windows_rocm.pipelines.prepare_audio_imports", lambda: None)
    return loaded


def test_a_release_right_after_a_load_is_stored_returns_the_aligner(ab, monkeypatch, align_runtime):
    """Unload all can clear the cache between the loader's write and its return."""

    class ReleasedAfterWrite(dict):
        def __setitem__(self, key, value):
            super().__setitem__(key, value)
            self.clear()

    monkeypatch.setattr(ab, "_ALIGN_CACHE", ReleasedAfterWrite())

    assert ab.load_align_model("en", "cpu") == align_runtime


def test_a_release_right_after_the_cache_check_returns_the_aligner(ab, monkeypatch, align_runtime):
    cached = (object(), {})

    class ReleasedAfterCheck(dict):
        def __contains__(self, key):
            found = super().__contains__(key)
            self.clear()
            return found

        def get(self, key, default=None):
            value = super().get(key, default)
            self.clear()
            return value

    monkeypatch.setattr(ab, "_ALIGN_CACHE", ReleasedAfterCheck({("en", "cpu"): cached}))

    assert ab.load_align_model("en", "cpu") is cached


def test_a_release_during_a_load_keeps_the_aligner_out_of_the_cache(ab, monkeypatch):
    """The overtaken load still answers its caller but must not re-cache the
    aligner that Unload just reported as released."""
    loaded = (object(), {})

    def load_align_model(**_kw):
        ab.release_align_models()  # Unload all lands while the weights load
        return loaded

    monkeypatch.setitem(sys.modules, "whisperx", SimpleNamespace(load_align_model=load_align_model))
    monkeypatch.setattr("core.windows_rocm.pipelines.pipeline_error", lambda _device: None)
    monkeypatch.setattr("core.windows_rocm.pipelines.prepare_audio_imports", lambda: None)

    assert ab.load_align_model("en", "cpu") == loaded
    assert ab.loaded_align_models() == []


def test_an_uninterrupted_load_is_cached(ab, align_runtime):
    assert ab.load_align_model("en", "cpu") == align_runtime
    assert ab.loaded_align_models() == [("en", "cpu")]
