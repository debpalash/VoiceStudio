"""The speech-to-text switch (#4959): off refuses every path and frees memory,
keeps the selection and the files, and on restores exactly what was there."""
from __future__ import annotations

import asyncio
import io
import wave

import pytest
from fastapi.testclient import TestClient

from core import prefs
from services import asr_backend


@pytest.fixture(autouse=True)
def _prefs(tmp_path, monkeypatch):
    monkeypatch.setattr(prefs, "_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.delenv("OMNIVOICE_ASR_BACKEND", raising=False)
    monkeypatch.setattr(asr_backend, "_capture_backend", None)
    monkeypatch.setattr(asr_backend, "_capture_backend_key", None)
    monkeypatch.setattr(asr_backend, "_transcribe_backend", None)
    monkeypatch.setattr(asr_backend, "_transcribe_backend_key", None)
    monkeypatch.setattr(asr_backend, "_ISOLATED_INSTANCES", {})
    monkeypatch.setattr(asr_backend, "_capture_leases", 0)


@pytest.fixture(scope="module")
def client():
    from main import app

    return TestClient(app, client=("127.0.0.1", 50000))


def _wav() -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(16000)
        f.writeframes(b"\0\0" * 1600)
    return out.getvalue()


def _off():
    prefs.set_(asr_backend.ASR_ENABLED_PREF, False)


def test_on_by_default_and_only_an_explicit_off_disables():
    assert asr_backend.asr_enabled()
    assert asr_backend.asr_disabled_payload() is None
    _off()
    assert not asr_backend.asr_enabled()


@pytest.mark.parametrize("load", [
    lambda: asr_backend.get_active_asr_backend(),
    lambda: asr_backend.get_active_asr_backend(asr_pipe=object()),
    lambda: asr_backend.load_active_asr_backend(),
    lambda: asr_backend.load_active_asr_backend(warm=True),
    lambda: asr_backend.get_capture_asr_backend(),
    lambda: asr_backend.get_capture_asr_backend(skip_sherpa=True),
    lambda: asr_backend.get_sherpa_dictation_backend("asr-parakeet-v3"),
])
def test_no_loader_hands_out_a_recognizer_while_off(load):
    _off()
    with pytest.raises(asr_backend.ASRModelMissingError) as refused:
        load()
    assert refused.value.payload["error"] == "asr_disabled"


@pytest.mark.parametrize("options", [
    {}, {"purpose": "dictation"}, {"require_installed": True}, {"backend_id": "whisperx"},
])
def test_every_preflight_reports_the_switch_not_a_download(options):
    _off()
    payload = asr_backend.asr_model_missing_error(**options)
    assert payload["error"] == "asr_disabled"
    assert payload["recommended"] is None and payload["missing_repo_id"] is None
    # Phones show `message` for reasons they do not know.
    assert "turned off" in payload["message"]


def test_reference_transcription_uses_no_installed_fallback(tmp_path):
    clip = tmp_path / "clip.wav"
    clip.write_bytes(_wav())
    _off()
    assert asr_backend._installed_reference_fallbacks([]) == []
    assert asr_backend.reference_asr_installed() is False
    assert asr_backend.transcribe_reference(str(clip)) is None


def test_turning_off_frees_loaded_recognizers_and_keeps_the_selection(monkeypatch):
    from services import model_manager

    unloaded = []

    class Loaded:
        id = "fake"

        def __init__(self, name):
            self.name = name

        def unload(self):
            unloaded.append(self.name)

    class Tts:
        _asr_pipe = object()

    tts = Tts()
    prefs.set_("asr_backend", "faster-whisper")
    monkeypatch.setattr(asr_backend, "_capture_backend", Loaded("dictation"))
    monkeypatch.setattr(asr_backend, "_transcribe_backend", Loaded("warm"))
    monkeypatch.setattr(asr_backend, "_ISOLATED_INSTANCES", {"x": Loaded("isolated")})
    monkeypatch.setattr(model_manager, "model", tts)

    asr_backend.set_asr_enabled(False)

    assert {"dictation", "isolated"} <= set(unloaded)
    assert asr_backend._capture_backend is None
    assert asr_backend._transcribe_backend is None
    assert tts._asr_pipe is None
    assert asr_backend.active_backend_id() == "faster-whisper"

    asr_backend.set_asr_enabled(True)
    assert asr_backend.asr_disabled_payload() is None
    assert asr_backend.active_backend_id() == "faster-whisper"


def test_a_live_dictation_session_is_not_cut_off(monkeypatch):
    live = object()
    monkeypatch.setattr(asr_backend, "_capture_backend", live)
    monkeypatch.setattr(asr_backend, "_capture_leases", 1)
    asr_backend.set_asr_enabled(False)
    assert asr_backend._capture_backend is live


def test_startup_does_not_preload_a_recognizer_while_off(monkeypatch):
    from services.model_manager import should_preload_tts_asr

    monkeypatch.setenv("OMNIVOICE_PRELOAD_TTS_ASR", "1")
    assert should_preload_tts_asr()
    _off()
    assert not should_preload_tts_asr()


def test_cloning_without_a_transcript_names_the_switch():
    from pathlib import Path

    from core.failure import classify
    from omnivoice.models.omnivoice import OmniVoice, _ReferenceAsrNotInstalled

    model = OmniVoice.__new__(OmniVoice)
    object.__setattr__(model, "reference_asr_allowed", lambda: False)
    with pytest.raises(_ReferenceAsrNotInstalled, match="turned off") as refused:
        model._load_cached_reference_asr()
    assert classify(str(refused.value)) == "REFERENCE_STT_MISSING"
    # The app tells "turned off" from "not installed" by this part of the sentence.
    app = Path(__file__).parents[1] / "electron/src/shared/utils/generationFailureMessage.ts"
    signature = app.read_text(encoding="utf-8").split("SPEECH_TO_TEXT_OFF = '")[1].split("'")[0]
    assert signature in str(refused.value).lower()


def test_the_switch_over_http(client):
    assert client.get("/engines/asr").json()["enabled"] is True
    before = client.get("/engines").json()["asr"]["active"]

    assert client.post("/engines/asr/enabled", json={"enabled": False}).json() == {"enabled": False}
    asr = client.get("/engines").json()["asr"]
    assert asr["enabled"] is False
    assert asr["active"] == before
    for purpose in ("dictation", "transcribe", "narration"):
        ready = client.get(f"/dictation/readiness?purpose={purpose}").json()
        assert ready["ready"] is False and ready["missing"]["error"] == "asr_disabled"

    client.post("/engines/asr/enabled", json={"enabled": True})
    assert client.get("/engines/asr").json()["enabled"] is True


@pytest.mark.parametrize(("path", "field", "form"), [
    ("/transcribe", "audio", {"mode": "fast"}),
    ("/transcribe", "audio", {"mode": "accurate"}),
    ("/transcribe", "audio", {"mode": "reference"}),
    ("/v1/audio/transcriptions", "file", {"model": "whisper-1"}),
    ("/v1/audio/transcriptions", "file", {"model": "capture-asr"}),
    ("/v1/audio/transcriptions", "file", {"model": "parakeet"}),
])
def test_transcription_routes_refuse_with_the_switch(client, path, field, form):
    _off()
    response = client.post(path, data=form, files={field: ("a.wav", _wav(), "audio/wav")})
    assert response.status_code == 409, response.text
    assert "asr_disabled" in response.text or "turned off" in response.text


def test_live_dictation_refuses_with_the_switch(client):
    _off()
    with client.websocket_connect("/ws/transcribe") as socket:
        frame = socket.receive_json()
    assert frame["type"] == "error"
    assert frame["kind"] == "asr_disabled"


def test_saving_a_profile_leaves_the_tts_model_alone(monkeypatch):
    from api.routers import profiles
    from services import model_manager

    monkeypatch.setattr(
        model_manager, "offload_tts_for_asr",
        lambda **_: pytest.fail("moved the TTS model for nothing"),
    )
    _off()
    assert asyncio.run(profiles._auto_transcribe_reference("clip.wav")) == ""
