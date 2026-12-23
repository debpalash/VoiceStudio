"""The MLX buffer cache is capped before mlx-audio loads a model."""
import importlib
import sys
import types

import pytest


@pytest.fixture
def env(monkeypatch, tmp_path):
    """A backend wired to fake mlx modules that record every call, in order."""
    calls = []

    def set_cache_limit(limit):
        calls.append(("set_cache_limit", limit))

    core = types.ModuleType("mlx.core")
    core.set_cache_limit = set_cache_limit
    mlx = types.ModuleType("mlx")
    mlx.core = core

    def load_model(target, **kwargs):
        calls.append(("load_model", target))
        return object()

    utils = types.ModuleType("mlx_audio.tts.utils")
    utils.load_model = load_model
    tts = types.ModuleType("mlx_audio.tts")
    tts.utils = utils
    mlx_audio = types.ModuleType("mlx_audio")
    mlx_audio.tts = tts

    monkeypatch.setitem(sys.modules, "mlx", mlx)
    monkeypatch.setitem(sys.modules, "mlx.core", core)
    monkeypatch.setitem(sys.modules, "mlx_audio", mlx_audio)
    monkeypatch.setitem(sys.modules, "mlx_audio.tts", tts)
    monkeypatch.setitem(sys.modules, "mlx_audio.tts.utils", utils)

    import psutil

    monkeypatch.setattr(
        psutil, "virtual_memory", lambda: types.SimpleNamespace(total=32 << 30)
    )
    tts_backend = importlib.import_module("services.tts_backend")
    monkeypatch.setattr(tts_backend, "_harden_mlx_audio_eos_ids", lambda: None)

    # A local folder skips the snapshot lookup, so nothing is downloaded.
    folder = tmp_path / "mlx-model"
    folder.mkdir()
    monkeypatch.setenv("OMNIVOICE_MLX_AUDIO_MODEL", str(folder))

    backend = tts_backend.MLXAudioBackend.__new__(tts_backend.MLXAudioBackend)
    backend._model = None
    backend._model_id = str(folder)
    return backend, calls


def test_cache_limit_is_set_before_the_model_loads(env):
    backend, calls = env

    backend._ensure_loaded()
    backend._ensure_loaded()

    assert calls == [("set_cache_limit", 8 << 30), ("load_model", backend._model_id)]


def test_omnivoice_mlx_sets_the_same_cap(env, tmp_path):
    """It loads through mlx-audio too, without going through MLXAudioBackend."""
    _, calls = env
    cls = importlib.import_module("engines.omnivoice_mlx.backend").OmniVoiceMLXBackend
    backend = cls.__new__(cls)
    backend._model = None
    backend._model_id = str(tmp_path)

    backend._ensure_loaded()

    assert calls == [("set_cache_limit", 8 << 30), ("load_model", str(tmp_path))]


@pytest.mark.parametrize("broken", ["missing", "raises"])
def test_loading_survives_an_mlx_without_a_working_cap(env, monkeypatch, broken):
    backend, calls = env
    core = sys.modules["mlx.core"]
    if broken == "missing":
        monkeypatch.delattr(core, "set_cache_limit")
    else:
        def fail(_limit):
            raise RuntimeError("no Metal device")

        monkeypatch.setattr(core, "set_cache_limit", fail)

    backend._ensure_loaded()

    assert calls == [("load_model", backend._model_id)]
