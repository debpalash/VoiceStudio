"""VoxCPM2 on MLX returns its own 48 kHz, like the other VoxCPM2 engines."""

import importlib
import json
from types import SimpleNamespace

import numpy as np
import pytest


@pytest.fixture()
def tts(monkeypatch):
    monkeypatch.delenv("OMNIVOICE_MLX_AUDIO_MODEL", raising=False)
    return importlib.import_module("services.tts_backend")


def _select(monkeypatch, model):
    monkeypatch.setenv("OMNIVOICE_MLX_AUDIO_MODEL", model)


def test_only_voxcpm2_changes(tts, monkeypatch):
    for key in tts.MLXAudioBackend.CURATED_MODELS:
        _select(monkeypatch, key)
        backend = tts.MLXAudioBackend()
        studio = key == "voxcpm2"
        assert backend.sample_rate == (48000 if studio else 24000), key
        assert backend.applies_own_mastering is studio, key
        assert tts.output_sample_rate("mlx-audio") == backend.sample_rate


def test_a_local_folder_counts_and_an_unknown_repo_does_not(tts, monkeypatch, tmp_path):
    (tmp_path / "config.json").write_text(json.dumps({"model_type": "voxcpm2"}), encoding="utf-8")
    assert tts.MLXAudioBackend.rate_for(str(tmp_path)) == 48000
    assert tts.MLXAudioBackend.rate_for("someone/VoxCPM2-custom") == 24000


def test_the_audio_is_passed_through_untouched(tts, monkeypatch):
    _select(monkeypatch, "voxcpm2")
    backend = tts.MLXAudioBackend()
    audio = np.random.default_rng(0).standard_normal(48000).astype(np.float32)
    backend._model = SimpleNamespace(
        generate=lambda **kwargs: iter([SimpleNamespace(audio=audio, sample_rate=48000)]))
    np.testing.assert_array_equal(backend.generate("Hello")[0].numpy(), audio)


def test_the_listing_follows_the_selection_and_the_job_keeps_its_rate(tts, monkeypatch):
    _select(monkeypatch, "voxcpm2")
    running = tts.MLXAudioBackend()
    monkeypatch.setattr(tts, "_active_instance", running)
    monkeypatch.setattr(tts, "_active_instance_id", "mlx-audio")
    _select(monkeypatch, "kokoro")
    assert tts.output_sample_rate("mlx-audio") == 24000
    assert running.sample_rate == 48000
