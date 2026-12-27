"""Moonshine must work with what the app ships and the Model Catalogue installs.

It asked for a PyPI package that does not exist (``moonshine-onnx``) and read
other files than the catalogue downloaded, so nobody could set it up from the app.
"""
from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from services import asr_backend as asr


@pytest.fixture(autouse=True)
def _default_model(monkeypatch):
    monkeypatch.delenv("ASR_MODEL_MOONSHINE", raising=False)


def _model_folder(folder):
    """A tiny, untrained model in the layout of UsefulSensors/moonshine-*."""
    from tokenizers import Tokenizer, models, pre_tokenizers
    from transformers import MoonshineConfig, MoonshineForConditionalGeneration

    config = MoonshineConfig(
        vocab_size=32, hidden_size=32, intermediate_size=32,
        encoder_num_hidden_layers=1, decoder_num_hidden_layers=1,
        encoder_num_attention_heads=4, decoder_num_attention_heads=4,
    )
    MoonshineForConditionalGeneration(config).save_pretrained(folder)
    words = Tokenizer(models.WordLevel({f"w{i}": i for i in range(32)}, unk_token="w0"))
    words.pre_tokenizer = pre_tokenizers.Whitespace()
    words.save(str(folder / "tokenizer.json"))
    (folder / "preprocessor_config.json").write_text(json.dumps({
        "feature_extractor_type": "Wav2Vec2FeatureExtractor", "feature_size": 1, "sampling_rate": 16000,
        "do_normalize": False, "return_attention_mask": True}), encoding="utf-8")
    return folder


def _wav(path, seconds, level=0.1, rate=16000):
    tone = level * np.sin(np.arange(int(seconds * rate)) / 20)
    sf.write(path, tone.astype("float32"), rate)
    return str(path)


def test_the_bundled_library_loads_and_runs_the_catalogue_layout(tmp_path, monkeypatch):
    monkeypatch.setenv("ASR_MODEL_MOONSHINE", str(_model_folder(tmp_path)))
    monkeypatch.setitem(sys.modules, "moonshine_onnx", None)
    assert asr.MoonshineASRBackend.is_available() == (True, "ready")
    backend = asr.MoonshineASRBackend()
    assert asr._bind_installed_asr(backend)
    result = backend.transcribe(_wav(tmp_path / "a.wav", 1.5, rate=44100))
    assert result["language"] == "en" and result["timestamps_available"] is False
    assert all(s["start"] == 0 and s["end"] == pytest.approx(1.5, abs=0.01) for s in result["segments"])


@pytest.mark.parametrize("size", ["base", "tiny"])
def test_an_installed_catalogue_model_is_what_gets_loaded(tmp_path, monkeypatch, size):
    folder = _model_folder(tmp_path)
    monkeypatch.setattr(asr, "_resolve_model_source",
                        lambda repo: str(folder) if repo == f"UsefulSensors/moonshine-{size}" else repo)
    assert asr._moonshine_folder(f"moonshine/{size}") == str(folder)
    (folder / "model.safetensors").write_bytes(b"")
    assert asr._moonshine_folder(f"moonshine/{size}") is None


@pytest.mark.parametrize("require_installed", [False, True])
def test_a_missing_model_is_offered_for_download(monkeypatch, require_installed):
    monkeypatch.setattr(asr, "_repo_installed", lambda *_a, **_k: False)
    monkeypatch.setattr(asr, "_resolve_model_source", lambda repo: repo)
    monkeypatch.setattr(asr, "_moonshine_onnx_folder", lambda _name: None)
    missing = asr.asr_model_missing_error(backend_id="moonshine", require_installed=require_installed)
    assert missing["recommended"]["repo_id"] == missing["missing_repo_id"] == "UsefulSensors/moonshine-base"


def test_long_audio_is_heard_in_pieces_and_silence_is_not(tmp_path, monkeypatch):
    heard = []
    monkeypatch.setattr(asr.MoonshineASRBackend, "_load",
                        lambda self: lambda samples: heard.append(len(samples) / 16000) or f"part {len(heard)}")
    backend = asr.MoonshineASRBackend()
    result = backend.transcribe(_wav(tmp_path / "long.wav", 95))
    assert max(heard) <= 30 and sum(heard) == pytest.approx(95, abs=0.01)
    segments = result["segments"]
    assert [s["text"] for s in segments] == [f"part {i + 1}" for i in range(len(heard))]
    assert [s["start"] for s in segments[1:]] == [s["end"] for s in segments[:-1]]
    for quiet in (_wav(tmp_path / "silent.wav", 3, level=0), _wav(tmp_path / "click.wav", 0.05)):
        assert backend.transcribe(quiet)["segments"] == []


def test_a_cancelled_job_stops_between_pieces_as_a_cancellation(tmp_path, monkeypatch):
    """Any other error would make callers try the next recognizer."""
    import threading

    from services import inference_cancellation as ic

    scope = SimpleNamespace(cancelled=threading.Event())
    monkeypatch.setattr(ic, "current_cancellation", lambda: scope)
    heard = []

    def hear(_samples):
        heard.append(1)
        scope.cancelled.set()
        return "text"

    monkeypatch.setattr(asr.MoonshineASRBackend, "_load", lambda self: hear)
    with pytest.raises(ic.InferenceCancelled):
        asr.MoonshineASRBackend().transcribe(_wav(tmp_path / "long.wav", 70))
    assert len(heard) == 1


def test_a_model_deleted_after_the_check_is_never_fetched(tmp_path, monkeypatch):
    monkeypatch.setenv("ASR_MODEL_MOONSHINE", "moonshine/tiny")
    folder = _model_folder(tmp_path)
    monkeypatch.setattr(asr, "_resolve_model_source", lambda _repo: str(folder))
    backend = asr.MoonshineASRBackend()
    assert asr._bind_installed_asr(backend)
    (folder / "model.safetensors").unlink()
    monkeypatch.setattr("transformers.AutoProcessor.from_pretrained",
                        lambda *_a, **_k: pytest.fail("loaded by name"))
    with pytest.raises(FileNotFoundError, match="no longer complete"):
        backend.ensure_loaded()


def test_an_onnx_setup_of_the_users_own_keeps_working(tmp_path, monkeypatch):
    import importlib.util

    folder = tmp_path / "base"
    folder.mkdir()
    for name in ("encoder_model.onnx", "decoder_model_merged.onnx"):
        (folder / name).write_bytes(b"x")
    built = []
    monkeypatch.setitem(sys.modules, "moonshine_onnx", SimpleNamespace(
        MoonshineOnnxModel=lambda **kw: built.append(kw) or "model",
        transcribe=lambda samples, model: [f"{model} heard {len(samples)}"]))
    find = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a: True if name == "moonshine_onnx" else find(name, *a))
    monkeypatch.setattr(asr, "_resolve_model_source", lambda repo: repo)
    monkeypatch.setattr("huggingface_hub.try_to_load_from_cache",
                        lambda _repo, file, **_kw: str(folder / file.rsplit("/", 1)[-1]))
    backend = asr.MoonshineASRBackend()
    assert asr.asr_model_missing_error(backend_id="moonshine") is None
    assert asr._bind_installed_asr(backend)
    assert backend.transcribe(_wav(tmp_path / "a.wav", 1))["segments"][0]["text"] == "model heard 16000"
    assert built == [{"models_dir": str(folder), "model_name": "base"}]
