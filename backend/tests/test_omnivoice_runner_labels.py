"""Runner-aware labels: loaded-model attribution and the phone greeting cache.

With runner=mlx, synthesis routes "omnivoice" to "omnivoice-mlx", so the
attribution and the greeting cache key must describe that engine too.
"""
from __future__ import annotations

import importlib

import pytest


def _mod(name):
    # Resolved at test time: other suites purge and re-import services.*.
    return importlib.import_module(name)


@pytest.fixture
def runner(monkeypatch):
    mod = _mod("services.omnivoice_runner")
    state = {"runner": "pytorch"}
    monkeypatch.setattr(mod, "configured_runner", lambda: state["runner"])
    monkeypatch.setattr(mod, "mlx_available", lambda: (True, "ready"))
    monkeypatch.setattr(mod, "_weights_installed", lambda: True)
    monkeypatch.setattr("services.tts_backend.active_backend_id", lambda: "omnivoice")
    return state


def test_active_tts_id_follows_the_runner(runner):
    ml = _mod("services.model_lifecycle")
    assert ml._active_tts_id() == "omnivoice"
    runner["runner"] = "mlx"
    assert ml._active_tts_id() == "omnivoice-mlx"
    assert ml._tts_attribution("omnivoice-mlx", ml._active_tts_id())["is_active_engine"] is True
    assert ml._tts_attribution("omnivoice", ml._active_tts_id())["is_active_engine"] is False


@pytest.mark.parametrize("engine", ["", "omnivoice"])
def test_greeting_key_changes_with_the_runner(runner, monkeypatch, engine):
    session = _mod("services.telephony.session")
    monkeypatch.setattr("api.routers.tts_stream.build_stream_kwargs", lambda data: {})
    monkeypatch.setattr("services.pronunciation.prepare_speech_text", lambda t, *a, **k: t)
    before = session._speech_key("Hello.", "", engine, "en")
    assert session._speech_key("Hello.", "", engine, "en") == before  # unchanged: cached
    runner["runner"] = "mlx"
    after = session._speech_key("Hello.", "", engine, "en")
    assert after != before and "omnivoice-mlx" in after[1]
