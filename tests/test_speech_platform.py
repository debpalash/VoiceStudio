"""Public contract for the headless speech platform."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("OMNIVOICE_MODEL", "test")
os.environ.setdefault("OMNIVOICE_DISABLE_FILE_LOG", "1")


def test_capabilities_are_stable_and_side_effect_free(monkeypatch):
    from api.routers.speech_platform import speech_capabilities

    monkeypatch.delenv("VOICESTUDIO_SPEECH_CONTROL_PORT", raising=False)
    body = speech_capabilities().model_dump(by_alias=True)

    assert body["schema"] == "voicestudio.speech-capabilities"
    assert body["protocol"] == "voicestudio.speech.v1"
    assert body["local_first"] is True
    assert body["endpoints"]["batch_transcription"]["path"] == (
        "/v1/audio/transcriptions"
    )
    assert body["endpoints"]["streaming_transcription"]["path"] == (
        "/v1/audio/transcriptions/stream"
    )
    assert body["stream_input"]["end_control"] == {"type": "input_audio.end"}
    assert body["features"]["native_dictation_control"] is False
    assert "native_dictation_control" not in body["endpoints"]
    assert body["authentication"]["websocket_ticket_endpoint"] == (
        "/api/auth/ws-ticket"
    )
    assert body["authentication"]["websocket_ticket_query_parameter"] == "ws_ticket"


def test_stale_control_port_env_no_longer_advertises_a_dead_endpoint(monkeypatch):
    """The Tauri shell that served native control (and set this) is retired."""
    from api.routers.speech_platform import speech_capabilities

    monkeypatch.setenv("VOICESTUDIO_SPEECH_CONTROL_PORT", "3902")
    body = speech_capabilities().model_dump(by_alias=True)

    assert body["features"]["native_dictation_control"] is False
    assert "native_dictation_control" not in body["endpoints"]


@pytest.mark.parametrize(
    ("frame", "expected"),
    [
        ("EOF", True),
        ('{"type":"input_audio.end"}', True),
        ('{"type":"session.update"}', False),
        ("not-json", False),
        (None, False),
    ],
)
def test_stream_end_control_is_versioned_and_legacy_compatible(frame, expected):
    from api.routers.capture_ws import _is_end_control

    assert _is_end_control(frame) is expected


@pytest.mark.usefixtures("asr_model_installed")
def test_versioned_stream_has_session_envelope(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api.routers import capture_ws as capture

    async def fake_full(_chunks, **_kwargs):
        return {
            "text": "platform works",
            "segments": [],
            "language": "en",
            "engine": "stub",
        }

    monkeypatch.setattr(capture, "_transcribe_buffer_full", fake_full)
    app = FastAPI()
    app.include_router(capture.router)
    client = TestClient(app, client=("127.0.0.1", 50000))

    with client.websocket_connect(
        "/v1/audio/transcriptions/stream?pcm=1&sr=16000"
    ) as websocket:
        started = websocket.receive_json()
        assert started["type"] == "session.started"
        assert started["protocol"] == "voicestudio.speech.v1"
        assert started["sample_rate"] == 16000
        session_id = started["session_id"]

        websocket.send_bytes(b"\x00" * 5000)
        websocket.send_json({"type": "input_audio.end"})
        final = websocket.receive_json()

    assert final["type"] == "final"
    assert final["final_kind"] == "summary"
    assert final["session_id"] == session_id
    assert final["protocol"] == "voicestudio.speech.v1"
    assert final["text"] == "Platform works."


def test_versioned_stream_rejects_untrusted_browser_origin_before_accept():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect
    from api.routers import capture_ws as capture

    app = FastAPI()
    app.include_router(capture.router)
    client = TestClient(app, client=("127.0.0.1", 50000))

    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect(
            "/v1/audio/transcriptions/stream",
            headers={"Origin": "https://malicious.example"},
        ):
            pass

    assert exc_info.value.code == 1008


def test_inline_tag_dialects_are_discoverable_on_both_routes():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from api.routers import speech_platform
    from services.expression import COSYVOICE_INLINE_TAGS, DRAMA3_INLINE_TAGS, OMNIVOICE_INLINE_TAGS

    app = FastAPI()
    app.include_router(speech_platform.router)

    with TestClient(app) as client:
        for path in ("/v1/audio/capabilities", "/.well-known/voicestudio-speech"):
            response = client.get(path)
            assert response.status_code == 200
            inline = response.json()["features"]["inline_tags"]
            assert inline["applies_to"] == ["POST /generate", "MCP generate_speech"]
            assert inline["unknown"] == "passed_through"
            assert "[pause Nms]" in inline["common"]
            assert "[spell]…[/spell]" in inline["common"]
            assert inline["speed_multipliers"] == {
                "slow": 0.85, "fast": 1.15, "emphasis": 0.92,
            }
            assert inline["native_reactions_by_engine"] == {
                "omnivoice": list(OMNIVOICE_INLINE_TAGS),
                "omnivoice-subprocess": list(OMNIVOICE_INLINE_TAGS),
                "omnivoice-gguf": list(OMNIVOICE_INLINE_TAGS),
                "cosyvoice": list(COSYVOICE_INLINE_TAGS),
                "audiocpp-drama3": list(DRAMA3_INLINE_TAGS),
            }
