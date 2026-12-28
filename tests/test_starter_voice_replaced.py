"""The small voice offered in setup gives way to the main model once that has downloaded."""
import importlib

import pytest

MAIN = "k2-fsa/OmniVoice"
INSTALLED = set()


@pytest.fixture
def profiles(monkeypatch, tmp_path):
    module = importlib.import_module("services.performance_profiles")
    prefs = importlib.import_module("core.prefs")
    models = importlib.import_module("api.routers.setup.models")
    monkeypatch.setattr(prefs, "_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setattr(models, "is_installed", lambda model: model["repo_id"] in INSTALLED)
    INSTALLED.clear()
    return module


def _select(profiles, engine):
    importlib.import_module("core.prefs").set_("tts_backend", engine)
    profiles.note_tts_selection(engine)


def _engine():
    return importlib.import_module("core.prefs").get("tts_backend")


def test_main_model_replaces_the_starter_voice(profiles):
    _select(profiles, "kittentts")
    assert not profiles.replace_starter_voice("Systran/faster-whisper-tiny")
    assert _engine() == "kittentts"
    assert profiles.replace_starter_voice(MAIN)
    assert _engine() == "omnivoice"
    # Once only: picking the small voice again afterwards is a real choice.
    INSTALLED.add(MAIN)
    _select(profiles, "kittentts")
    assert not profiles.replace_starter_voice(MAIN)
    assert _engine() == "kittentts"


def test_another_engine_chosen_meanwhile_stays(profiles):
    _select(profiles, "kittentts")
    _select(profiles, "supertonic3")
    assert not profiles.replace_starter_voice(MAIN)
    assert _engine() == "supertonic3"


def test_a_choice_made_at_the_same_moment_wins(profiles, monkeypatch):
    prefs = importlib.import_module("core.prefs")
    _select(profiles, "kittentts")
    clear_marker = prefs.set_

    def pick_meanwhile(key, value):
        clear_marker(key, value)
        if key == "tts_starter_voice":
            clear_marker("tts_backend", "supertonic3")

    monkeypatch.setattr(prefs, "set_", pick_meanwhile)
    assert not profiles.replace_starter_voice(MAIN)
    assert _engine() == "supertonic3"


def test_the_download_and_the_selection_use_it():
    import inspect

    download = importlib.import_module("api.routers.setup.download")
    engines = importlib.import_module("api.routers.engines")
    assert "replace_starter_voice(req.repo_id)" in inspect.getsource(download)
    assert "note_tts_selection(req.backend_id)" in inspect.getsource(engines.select_engine)
