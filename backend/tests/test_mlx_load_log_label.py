"""The MLX model load logs a model label, never the resolved cache path."""
from __future__ import annotations

import importlib
import logging

import pytest


def test_load_logs_label_not_home_path(monkeypatch, caplog):
    pytest.importorskip("mlx_audio")
    mod = importlib.import_module("engines.omnivoice_mlx.backend")
    snapshot = "/Users/someone/.cache/huggingface/hub/models--x/snapshots/abc"
    monkeypatch.setattr(
        "services.tts_backend._mlx_audio_installed_snapshot", lambda repo: snapshot)
    monkeypatch.setattr("mlx_audio.utils.get_model_name_parts", lambda repo: ["x"])
    loaded = []
    monkeypatch.setattr(
        "mlx_audio.tts.utils.load_model", lambda target, **kw: loaded.append(target) or object())
    monkeypatch.delenv(mod.MODEL_ENV, raising=False)
    be = mod.OmniVoiceMLXBackend()
    with caplog.at_level(logging.INFO):
        be._ensure_loaded()
    assert str(loaded[0]) == snapshot  # still loads the local snapshot
    text = caplog.text
    assert "OmniVoice MLX model" in text
    assert "/Users/" not in text and ".cache" not in text
    assert mod.DEFAULT_MODEL.rsplit("/", 1)[-1] in text
