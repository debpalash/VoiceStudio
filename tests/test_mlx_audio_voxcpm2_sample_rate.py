"""MLXAudioBackend declares each curated model's native sample rate."""
import importlib
import json
from types import SimpleNamespace

import numpy as np
import pytest


def _backend(monkeypatch, value):
    monkeypatch.setenv("OMNIVOICE_MLX_AUDIO_MODEL", value)
    cls = importlib.import_module("services.tts_backend").MLXAudioBackend
    return cls()


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("voxcpm2", 48000),
        ("mlx-community/VoxCPM2-8bit", 48000),
        ("kokoro", 24000),
        ("qwen3-tts-base", 24000),
    ],
)
def test_sample_rate_matches_the_selected_model(monkeypatch, model, expected):
    assert _backend(monkeypatch, model).sample_rate == expected


def test_local_voxcpm2_folder_declares_48khz(monkeypatch, tmp_path):
    (tmp_path / "config.json").write_text(
        json.dumps({"model_type": "voxcpm2"}), encoding="utf-8"
    )
    assert _backend(monkeypatch, str(tmp_path)).sample_rate == 48000


def test_voxcpm2_generate_passes_48khz_audio_through(monkeypatch):
    backend = _backend(monkeypatch, "voxcpm2")
    monkeypatch.setattr(backend, "_ensure_loaded", lambda: None)
    audio = np.sin(np.arange(48000) / 7).astype(np.float32)

    def generate(**kwargs):
        yield SimpleNamespace(audio=audio, sample_rate=48000)

    backend._model = SimpleNamespace(generate=generate)
    wav = backend.generate("Hello")

    assert wav.shape == (1, 48000)
    np.testing.assert_array_equal(wav[0].numpy(), audio)


@pytest.mark.parametrize(("model", "expected"), [("voxcpm2", True), ("kokoro", False)])
def test_voxcpm2_skips_the_24khz_mastering_chain(monkeypatch, model, expected):
    """Same contract as the other two VoxCPM2 adapters."""
    assert _backend(monkeypatch, model).applies_own_mastering is expected


def test_the_rate_never_moves_under_a_running_job(monkeypatch, tmp_path):
    backend = _backend(monkeypatch, str(tmp_path))
    (tmp_path / "config.json").write_text(
        json.dumps({"model_type": "voxcpm2"}), encoding="utf-8"
    )
    assert (backend.sample_rate, backend.applies_own_mastering) == (24000, False)


def test_listed_rate_follows_the_selected_model_not_an_older_instance(monkeypatch):
    backend = _backend(monkeypatch, "kokoro")
    tts = importlib.import_module("services.tts_backend")
    monkeypatch.setattr(tts, "_active_instance", backend)
    monkeypatch.setattr(tts, "_active_instance_id", "mlx-audio")
    assert tts.output_sample_rate("mlx-audio") == 24000

    monkeypatch.setenv("OMNIVOICE_MLX_AUDIO_MODEL", "voxcpm2")
    assert tts.output_sample_rate("mlx-audio") == 48000
