from __future__ import annotations

from types import SimpleNamespace

import pytest


def test_vocabulary_module_does_not_depend_on_application_services():
    import ast
    import inspect

    from services import asr_vocabulary

    imports = ast.walk(ast.parse(inspect.getsource(asr_vocabulary)))
    for node in imports:
        if isinstance(node, ast.ImportFrom):
            assert not node.level and node.module.split(".")[0] not in {"api", "core", "services"}
        elif isinstance(node, ast.Import):
            assert all(alias.name.split(".")[0] not in {"api", "core", "services"} for alias in node.names)


@pytest.fixture
def vocabulary(monkeypatch):
    from core import prefs
    from services import asr_vocabulary as av
    from services.asr_backend import saved_vocabulary

    store = {av.PREF_KEY: "Nakamura\nOlaf Haas -> Olaf Hars\nHaas -> Hars\nHars -> Other"}
    monkeypatch.setattr(prefs, "get", lambda key, default=None: store.get(key, default))
    return av, store, saved_vocabulary


def test_literal_longest_boundary_and_non_cascading(vocabulary):
    av, _, saved_vocabulary = vocabulary
    cfg = saved_vocabulary()
    assert cfg.correct("OLAF HAAS (Haas), Haasler.") == "Olaf Hars (Hars), Haasler."
    assert av.parse_vocabulary(r"foo.bar -> \1").correct("fooXbar foo.bar") == r"fooXbar \1"
    assert av.parse_vocabulary("").correct("Keep it.") == "Keep it."
    assert cfg.hint == "Nakamura"


def test_correct_handles_unspaced_scripts_and_combining_mark_boundaries():
    from services import asr_vocabulary as av

    cjk = av.parse_vocabulary("语音工作室 -> VoiceStudio\nボイス -> Voice")
    assert cjk.correct("欢迎使用语音工作室进行转写") == "欢迎使用VoiceStudio进行转写"
    assert cjk.correct("これはボイススタジオです") == "これはVoiceスタジオです"

    # NFD combining marks are part of the word and must not be split off.
    nfd = av.parse_vocabulary("cafe -> coffee")
    assert nfd.correct("cafe and cafe\u0301") == "coffee and cafe\u0301"

    # Devanagari vowel signs (Mc combining marks) extend the word.
    devanagari = av.parse_vocabulary("क -> X")
    assert devanagari.correct("क और क\u093e") == "X और क\u093e"

    # Non-word variation selectors must not block a spaced-script match.
    emoji_sel = av.parse_vocabulary("foo -> bar")
    assert emoji_sel.correct("foo\ufe0f") == "bar\ufe0f"

    # Unspaced scripts must not detach trailing combining marks (e.g. NFD dakuten),
    # while complete decomposed rules still match.
    jp_nfd = av.parse_vocabulary("コート -> coat")
    assert jp_nfd.correct("これはコート\u3099です") == "これはコート\u3099です"
    jp_nfd_full = av.parse_vocabulary("コート\u3099 -> code\nコート -> coat")
    assert jp_nfd_full.correct("これはコート\u3099とコートです") == "これはcodeとcoatです"


@pytest.mark.parametrize("value", ["a ->", "-> b", "a -> b -> c", "a -> b\nA -> c", "x" * 4097, "x\n" * 65])
def test_bad_preference_leaves_transcript_unchanged(vocabulary, value):
    av, store, saved_vocabulary = vocabulary
    with pytest.raises(ValueError):
        av.parse_vocabulary(value)
    store[av.PREF_KEY] = value
    assert saved_vocabulary().correct("a") == "a"


def test_hint_is_not_forwarded_to_remote_or_unsupported_backends(vocabulary):
    av, _, saved_vocabulary = vocabulary
    for engine in ("whisperx", "faster-whisper", "mlx-whisper", "openai-compat-asr", "nemo-parakeet", "sherpa-onnx-asr"):
        assert av.local_prompt(SimpleNamespace(id=engine), saved_vocabulary()) == (
            "Nakamura" if engine in ("faster-whisper", "mlx-whisper") else ""
        )


def test_dictation_final_applies_saved_corrections_without_llm(vocabulary):
    from services.dictation_cleanup import polish_dictation

    av, _, saved_vocabulary = vocabulary
    assert polish_dictation("Olaf Haas", "de", spoken_punctuation=False) == "Olaf Haas."
    assert polish_dictation(
        "Olaf Haas", "de", spoken_punctuation=False, vocabulary=saved_vocabulary(),
    ) == "Olaf Hars."


def test_new_reference_transcripts_reuse_raw_cache_but_refresh_rules_and_hint(vocabulary, monkeypatch, tmp_path):
    from collections import OrderedDict
    from services import asr_backend as ab

    av, store, _ = vocabulary
    seen = []

    class Backend:
        id = "faster-whisper"

        def transcribe(self, audio, *, word_timestamps, initial_prompt=None):
            seen.append(initial_prompt)
            return {"text": "Olaf Haas"}

    audio = tmp_path / "source.wav"
    audio.write_bytes(b"fixture")
    monkeypatch.setattr(ab, "_ref_transcript_cache", OrderedDict())
    monkeypatch.setattr(ab, "_discover_reference_candidates", lambda **_kw: [Backend()])
    monkeypatch.setattr(ab, "ensure_backend_licence", lambda backend: None)
    saved = ab.saved_vocabulary
    assert ab.transcribe_reference(str(audio), vocabulary=saved()) == "Olaf Hars"
    store[av.PREF_KEY] = "Nakamura\nOlaf Haas -> Olaf Hansen"
    assert ab.transcribe_reference(str(audio), vocabulary=saved()) == "Olaf Hansen"
    assert seen == ["Nakamura"]
    store[av.PREF_KEY] = "Hansen\nOlaf Haas -> Olaf Hansen"
    assert ab.transcribe_reference(str(audio), vocabulary=saved()) == "Olaf Hansen"
    assert seen == ["Nakamura", "Hansen"]
    # Without an explicit vocabulary (remote profile saves, TTS fallbacks) the
    # desktop's private rules are never applied.
    assert ab.transcribe_reference(str(audio)) == "Olaf Haas"


@pytest.mark.asyncio
@pytest.mark.parametrize(("peer", "host", "headers", "local"), [
    ("127.0.0.1", "localhost", {}, True),
    ("192.0.2.5", "studio.example", {"x-omnivoice-pin": "123456"}, False),
    ("127.0.0.1", "localhost", {"x-omnivoice-delegated": "1"}, False),
])
async def test_profile_reference_vocabulary_is_desktop_only(vocabulary, peer, host, headers, local):
    from starlette.requests import Request

    from api.routers import profiles

    raw = [(b"host", host.encode())] + [(k.encode(), v.encode()) for k, v in headers.items()]
    request = Request({
        "type": "http", "method": "POST", "path": "/profiles", "headers": raw,
        "client": (peer, 1234), "server": (host, 80), "scheme": "http", "query_string": b"",
    })
    got = await profiles._desktop_vocabulary(request)
    assert (got is not None and got.correct("Olaf Haas") == "Olaf Hars") is local
    assert await profiles._desktop_vocabulary(None) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("peer", "base_url", "headers", "local"), [
    ("127.0.0.1", "http://localhost", {}, True),
    ("192.0.2.5", "http://studio.example", {"x-omnivoice-pin": "123456"}, False),
    ("127.0.0.1", "http://localhost", {"x-omnivoice-delegated": "1"}, False),
    ("127.0.0.1", "http://studio.example", {}, False),
])
async def test_file_transcribe_scopes_vocabulary_and_keeps_cue_boundaries(
    vocabulary, monkeypatch, peer, base_url, headers, local,
):
    from fastapi import FastAPI
    import httpx
    from api.routers import capture
    from services import asr_backend as ab

    av, store, _ = vocabulary
    store[av.PREF_KEY] = "Nakamura\nOlaf Haas -> Olaf Hars"
    seen = []

    class Backend:
        id = "faster-whisper"

        def transcribe(self, audio, *, word_timestamps, initial_prompt=None):
            seen.append((word_timestamps, initial_prompt))
            return {"text": "Olaf Haas", "language": "de", "segments": [
                {"text": "Olaf", "start": 1.0, "end": 2.0},
                {"text": "Haas", "start": 2.0, "end": 3.0},
            ]}

    async def guard(pool, run, **kwargs):
        return run()

    async def deadline(*args, **kwargs):
        return 0

    monkeypatch.setattr(ab, "asr_model_missing_error", lambda **kwargs: None)
    monkeypatch.setattr(ab, "load_active_asr_backend", lambda **kwargs: Backend())
    monkeypatch.setattr(ab, "probe_transcribe_deadline", deadline)
    monkeypatch.setattr(ab, "run_transcribe_guarded", guard)
    app = FastAPI()
    app.include_router(capture.router)
    app.state.network_share = SimpleNamespace(pin="123456")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=(peer, 50000)), base_url=base_url,
    ) as client:
        response = await client.post(
            "/transcribe", headers=headers, data={"mode": "accurate", "language": "de"},
            files={"audio": ("source.wav", b"fixture", "audio/wav")},
        )
    assert response.status_code == 200
    result = response.json()
    assert result["text"] == ("Olaf Hars." if local else "Olaf Haas.")
    assert result["segments"] == [
        {"text": "Olaf", "start": 1.0, "end": 2.0},
        {"text": "Haas", "start": 2.0, "end": 3.0},
    ]
    assert seen == [(True, "Nakamura" if local else None)]

def test_preferences_route_round_trip(monkeypatch, vocabulary):
    from api.routers import dictation
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    _, store, _ = vocabulary
    monkeypatch.setattr(dictation.prefs, "set_", store.__setitem__)
    app = FastAPI()
    app.include_router(dictation.router)
    with TestClient(app, client=("127.0.0.1", 50000), base_url="http://localhost") as client:
        endpoint = "/dictation/prefs"
        cfg = "Nakamura\nOlaf Haas -> Olaf Hars"
        assert client.post(endpoint, json={"asr_vocabulary": cfg}).status_code == 200
        assert client.get(endpoint).json()["asr_vocabulary"] == cfg
        delegated = {"x-omnivoice-delegated": "1"}
        assert "asr_vocabulary" not in client.get(endpoint, headers=delegated).json()
        assert client.post(endpoint, headers=delegated, json={"asr_vocabulary": ""}).status_code == 403
        assert client.post(endpoint, json={"asr_vocabulary": "Olaf Haas ->"}).status_code == 400
        assert client.get(endpoint).json()["asr_vocabulary"] == cfg
        assert client.post(endpoint, json={"asr_vocabulary": ""}).json()["asr_vocabulary"] == ""

def test_legacy_websocket_polisher_only_uses_vocab_for_direct_desktop(vocabulary):
    from api.routers.capture_ws import _final_polisher
    from starlette.websockets import WebSocket

    def connection(peer, host, delegated=False):
        headers = [(b"host", host.encode())]
        if delegated:
            headers.append((b"x-omnivoice-delegated", b"1"))
        return WebSocket({
            "type": "websocket", "scheme": "ws", "path": "/ws/transcribe",
            "client": (peer, 50000), "headers": headers, "query_string": b"",
        }, receive=None, send=None)

    assert _final_polisher(connection("127.0.0.1", "localhost"), "de")("Olaf Haas") == "Olaf Hars."
    assert _final_polisher(connection("192.0.2.5", "studio.example"), "de")("Olaf Haas") == "Olaf Haas."
    assert _final_polisher(connection("127.0.0.1", "localhost", True), "de")("Olaf Haas") == "Olaf Haas."


@pytest.mark.asyncio
@pytest.mark.parametrize("local", [True, False])
async def test_reference_fallback_does_not_bypass_desktop_vocabulary_scope(vocabulary, monkeypatch, local):
    import httpx
    from fastapi import FastAPI
    from api.routers import capture
    from services import asr_backend as ab

    seen = []

    def read_reference(_path, *, vocabulary):
        seen.append(vocabulary.hint)
        return vocabulary.correct("Olaf Haas")

    async def guard(pool, run, **kwargs):
        return run()

    async def deadline(*args, **kwargs):
        return 0

    monkeypatch.setattr(ab, "asr_model_missing_error", lambda **kwargs: {"reason": "missing"})
    monkeypatch.setattr(ab, "reference_asr_installed", lambda: True)
    monkeypatch.setattr(ab, "transcribe_reference", read_reference)
    monkeypatch.setattr(ab, "probe_transcribe_deadline", deadline)
    monkeypatch.setattr(ab, "run_transcribe_guarded", guard)
    app = FastAPI()
    app.include_router(capture.router)
    app.state.network_share = SimpleNamespace(pin="123456")
    peer = "127.0.0.1" if local else "192.0.2.5"
    base = "http://localhost" if local else "http://studio.example"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=(peer, 50000)), base_url=base,
    ) as client:
        response = await client.post(
            "/transcribe", headers={"x-omnivoice-pin": "123456"},
            data={"mode": "reference"}, files={"audio": ("source.wav", b"fixture", "audio/wav")},
        )
    assert response.status_code == 200
    assert response.json()["text"] == ("Olaf Hars." if local else "Olaf Haas.")
    assert seen == ["Nakamura" if local else ""]


def test_legacy_websocket_final_corrects_each_segment_and_keeps_timings(vocabulary):
    from api.routers.capture_ws import _correct_segments

    _, _, saved_vocabulary = vocabulary
    result = {"text": "Olaf Hars.", "segments": [{"start": 0.0, "end": 1.2, "text": "Olaf Haas"}]}
    _correct_segments(result, saved_vocabulary())
    assert result["segments"] == [{"start": 0.0, "end": 1.2, "text": "Olaf Hars"}]
    untouched = {"segments": [{"start": 0.0, "end": 1.2, "text": "Olaf Haas"}]}
    _correct_segments(untouched, None)
    assert untouched["segments"][0]["text"] == "Olaf Haas"
