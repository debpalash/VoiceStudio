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


def test_capabilities_describe_each_tts_engine_dialect_and_matrix():
    """#4693/#4696: a client reads each engine's tags, modes and hardware
    from the discovery document instead of hard-coding a table."""
    from api.routers.speech_platform import speech_capabilities

    body = speech_capabilities().model_dump(by_alias=True)
    engines = body["tts_engines"]
    assert body["endpoints"]["tts_engines"]["path"] == "/engines/tts"

    assert engines["caramel-2"]["emotion"] == "preset"
    omnivoice = engines["omnivoice"]
    tags = omnivoice["inline_tags"]
    assert tags["pause"] is True and tags["unknown"] == "spoken"
    assert tags["markup"] == ["slow", "fast", "emphasis", "spell"]
    assert "[laughter]" in tags["reactions"] and "[sigh]" in tags["reactions"]
    assert tags["semantics"]["slow"] == "0.85x speed for the span"
    assert "clone" in omnivoice["modes"]
    assert omnivoice["languages"] == ["multi"]
    assert omnivoice["min_vram_gb"] == 6.0
    assert "cuda" in omnivoice["platforms"]

    cosy = engines["cosyvoice"]
    assert cosy["inline_tags"]["reactions"] == ["[breath]", "[laughter]"]
    assert cosy["emotion"] == "direction"

    # Qwen3-TTS on CUDA refuses speed spans: the dialect must not offer them.
    qwen = engines["qwen3-tts"]
    assert qwen["inline_tags"]["markup"] == ["spell"]
    assert "slow" not in qwen["inline_tags"]["semantics"]
    assert qwen["platforms"] == ["cuda"]
    assert "pt" in qwen["languages"]


#: Engines whose own code uses ``speed``, natively or as a tempo change afterwards.
_SPEED_ENGINES = {
    "omnivoice", "omnivoice-subprocess", "omnivoice-mlx", "caramel-2", "kittentts",
    "mlx-audio", "gpt-sovits", "sherpa-onnx", "indextts2", "supertonic3", "ming-tts",
    "zonos3-small", "cosyvoice-gguf",
}


def test_only_engines_that_use_speed_offer_the_speed_tags():
    """An engine that drops ``speed`` would speak ``[slow]`` at normal speed.

    A new engine belongs in ``_SPEED_ENGINES`` only if its ``generate`` reads
    ``speed``; otherwise it sets ``honours_speed = False``.
    """
    from api.routers.speech_platform import tts_engine_capabilities
    from engines.cosyvoice_subprocess import CosyVoiceSubprocessBackend
    from engines.moss_tts_nano_subprocess import MossTTSNanoSubprocessBackend
    from engines.voxcpm2_subprocess import VoxCPM2SubprocessBackend

    engines = tts_engine_capabilities()
    assert {"voxcpm2", "cosyvoice", "audiocpp", "pockettts"} <= set(engines)
    offered = {bid for bid, item in engines.items() if "slow" in item.inline_tags.markup}
    # Plugins and engines a host cannot import are not part of this list.
    assert offered == _SPEED_ENGINES & set(engines)
    for item in (engines[bid] for bid in set(engines) - offered):
        assert not {"slow", "fast", "emphasis"} & {*item.inline_tags.markup, *item.inline_tags.semantics}
    for isolated in (CosyVoiceSubprocessBackend, MossTTSNanoSubprocessBackend, VoxCPM2SubprocessBackend):
        assert isolated.honours_speed is False


def test_capability_matrix_never_constructs_an_engine(monkeypatch):
    """Discovery must not run an engine's constructor (sidecars register exit
    handlers and some probe hardware there)."""
    from api.routers import speech_platform
    from services import tts_backend

    class Exploding(tts_backend.TTSBackend):
        id = "exploding-test"
        display_name = "Exploding"
        sample_rate = 24000

        def __init__(self):  # pragma: no cover - the assertion is that it never runs
            raise AssertionError("constructed during discovery")

        @property
        def supported_languages(self):
            return ["en", "pt"]

        @classmethod
        def is_available(cls):
            raise AssertionError("probed during discovery")

        def generate(self, text, **kw):  # pragma: no cover
            raise AssertionError

    monkeypatch.setitem(tts_backend._REGISTRY, "exploding-test", Exploding)
    entry = speech_platform.tts_engine_capabilities()["exploding-test"]
    assert entry.languages == ["en", "pt"]
    assert entry.modes == ["clone"]


def test_discovery_tracks_configured_models_and_external_workers(monkeypatch, tmp_path):
    from api.routers.speech_platform import tts_engine_capabilities

    for model, mode in (("kokoro", "preset_voices"), ("qwen3-tts-base", "clone"), ("qwen3-tts", "design")):
        monkeypatch.setenv("OMNIVOICE_MLX_AUDIO_MODEL", model)
        engines = tts_engine_capabilities()
        assert set(engines["mlx-audio"].modes) & {"preset_voices", "clone", "design"} == {mode}
    (tmp_path / "config.json").write_text('{"model_type":"qwen3_tts","tts_model_type":"voice_design"}')
    monkeypatch.setenv("OMNIVOICE_MLX_AUDIO_MODEL", str(tmp_path))
    assert "design" in tts_engine_capabilities()["mlx-audio"].modes
    assert engines["omnivoice-gguf"].isolation == "subprocess"
    assert engines["moss-tts-nano"].inline_tags.markup == ["spell"]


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
