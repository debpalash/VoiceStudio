"""Runner setting: `omnivoice` is served by PyTorch (default) or omnivoice-mlx."""
from __future__ import annotations

import logging

import pytest

from services import omnivoice_runner as runner
from services import tts_backend


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.delenv("OMNIVOICE_RUNNER", raising=False)
    monkeypatch.setattr("core.prefs._PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setattr(runner, "_warned", False)
    monkeypatch.setattr(runner, "mlx_available", lambda: (True, "ready"))


def _set(value):
    from core import prefs

    prefs.set_("omnivoice_runner", value)


def test_default_is_pytorch_and_ids_pass_through():
    assert runner.configured_runner() == "pytorch"
    assert runner.effective_engine_id("omnivoice") == "omnivoice"
    assert runner.effective_engine_id("kokoro") == "kokoro"


def test_unknown_value_means_pytorch():
    _set("cuda")
    assert runner.effective_engine_id("omnivoice") == "omnivoice"


def test_mlx_maps_only_the_omnivoice_id():
    _set("mlx")
    assert runner.effective_engine_id("omnivoice") == "omnivoice-mlx"
    assert runner.effective_engine_id("omnivoice-gguf") == "omnivoice-gguf"


def test_env_override_wins_over_prefs(monkeypatch):
    _set("pytorch")
    monkeypatch.setenv("OMNIVOICE_RUNNER", "mlx")
    assert runner.effective_engine_id("omnivoice") == "omnivoice-mlx"


def test_unavailable_mlx_falls_back_with_one_warning(monkeypatch, caplog):
    _set("mlx")
    monkeypatch.setattr(runner, "mlx_available", lambda: (False, "no apple silicon"))
    with caplog.at_level(logging.WARNING, logger="omnivoice.runner"):
        assert runner.effective_engine_id("omnivoice") == "omnivoice"
        assert runner.effective_engine_id("omnivoice") == "omnivoice"
    assert len([r for r in caplog.records if "using PyTorch" in r.getMessage()]) == 1


def test_active_backend_follows_the_runner(monkeypatch):
    monkeypatch.setattr(tts_backend, "active_backend_id", lambda: "omnivoice")
    monkeypatch.setattr(tts_backend, "ensure_engine_licence", lambda cls: None)
    tts_backend.reset_active_backend()
    monkeypatch.setattr(tts_backend, "get_backend_class", lambda bid: type("C", (), {"id": bid, "__init__": lambda s: None, "unload": lambda s: None}))
    _set("mlx")
    assert tts_backend.get_active_tts_backend().id == "omnivoice-mlx"
    _set("pytorch")
    assert tts_backend.get_active_tts_backend().id == "omnivoice"
    tts_backend.reset_active_backend()
