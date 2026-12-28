"""The small voice offered in setup gives way to the main model once that has downloaded."""
import importlib

import pytest

MAIN = "k2-fsa/OmniVoice"


@pytest.fixture
def profiles(monkeypatch):
    module = importlib.import_module("services.performance_profiles")
    prefs = importlib.import_module("core.prefs")
    tts = importlib.import_module("services.tts_backend")
    models = importlib.import_module("api.routers.setup.models")
    stored = {}
    module.test_state = {"stored": stored, "installed": False}
    monkeypatch.setattr(prefs, "get", lambda key, default=None: stored.get(key, default))
    monkeypatch.setattr(prefs, "set_", lambda key, value: stored.__setitem__(key, value))
    monkeypatch.setattr(tts, "active_backend_id", lambda: stored.get("tts_backend", "omnivoice"))
    monkeypatch.setattr(models, "is_installed", lambda model: module.test_state["installed"])
    yield module
    del module.test_state


def _select(profiles, engine):
    profiles.test_state["stored"]["tts_backend"] = engine
    profiles.note_tts_selection(engine)


def test_main_model_replaces_the_starter_voice(profiles):
    _select(profiles, "kittentts")
    assert not profiles.replace_starter_voice("Systran/faster-whisper-tiny")
    assert profiles.test_state["stored"]["tts_backend"] == "kittentts"
    assert profiles.replace_starter_voice(MAIN)
    assert profiles.test_state["stored"]["tts_backend"] == "omnivoice"
    # Once only: picking the small voice again afterwards is a real choice.
    profiles.test_state["installed"] = True
    _select(profiles, "kittentts")
    assert not profiles.replace_starter_voice(MAIN)
    assert profiles.test_state["stored"]["tts_backend"] == "kittentts"


def test_another_engine_chosen_meanwhile_stays(profiles):
    _select(profiles, "kittentts")
    _select(profiles, "supertonic3")
    assert not profiles.replace_starter_voice(MAIN)
    assert profiles.test_state["stored"]["tts_backend"] == "supertonic3"


def test_the_download_and_the_selection_use_it():
    import inspect

    download = importlib.import_module("api.routers.setup.download")
    engines = importlib.import_module("api.routers.engines")
    assert "replace_starter_voice(req.repo_id)" in inspect.getsource(download)
    assert "note_tts_selection(req.backend_id)" in inspect.getsource(engines.select_engine)
