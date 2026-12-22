"""
Tests for the dictation router (GET /dictation/models, GET/POST /dictation/prefs)
— the exact contract the frontend dictation UI binds to.
"""
import os
import importlib

import pytest

os.environ.setdefault("OMNIVOICE_MODEL", "test")
os.environ.setdefault("OMNIVOICE_DISABLE_FILE_LOG", "1")


@pytest.fixture
def client(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    # Import the app first (it pulls in core.prefs for real), then patch the
    # REAL core.prefs get/set_ functions with an in-memory store so the test
    # never touches the real prefs.json (and is immune to reference-swap order).
    from main import app
    store: dict = {}
    # Patch the prefs object the dictation handler actually holds (its own
    # module-level `prefs` reference), so the test is immune to any prior
    # test that swapped sys.modules["core.prefs"].
    from api.routers import dictation as dr
    monkeypatch.setattr(dr.prefs, "get", lambda k, d=None: store.get(k, d))
    monkeypatch.setattr(dr.prefs, "set_", lambda k, v: store.__setitem__(k, v))
    worker = tmp_path / "worker"
    worker.touch()
    monkeypatch.setattr(dr.speech_gguf, "executable", lambda: worker)
    monkeypatch.setattr(dr.speech_gguf, "folder", lambda: tmp_path / "models")
    c = TestClient(app, client=("127.0.0.1", 50000), base_url="http://localhost")
    c._store = store
    return c


def test_list_models_shape(client):
    r = client.get("/dictation/models")
    assert r.status_code == 200
    body = r.json()
    assert body["default_model_id"] == "asr-parakeet-v3"
    assert len(body["models"]) == 13
    assert body["can_import"]
    assert all(m["kind"] == "transcribe-cpp" for m in body["models"])
    keys = {"id", "repo_id", "label", "tag", "recommended", "size_gb",
            "languages", "kind", "installed"}
    for m in body["models"]:
        assert keys <= set(m), f"missing keys in {m}"
        assert m["tag"] in ("offline", "streaming")
    rec = [m for m in body["models"] if m["recommended"]]
    assert [m["id"] for m in rec] == ["asr-parakeet-v3"]


def test_list_models_omits_probe_diagnostic(client, monkeypatch):
    from api.routers import dictation as dr

    private = "Traceback: token=private-value at /home/alice/sherpa.py"
    monkeypatch.setattr(dr.sd, "sherpa_available", lambda: (False, private))
    body = client.get("/dictation/models").json()
    assert body["engine_available"] is False
    assert body["engine_reason"] == (
        "Engine unavailable. Check installation and configuration."
    )
    assert private not in repr(body)


def test_get_prefs_defaults(client):
    r = client.get("/dictation/prefs")
    assert r.status_code == 200
    body = r.json()
    assert body == {"enabled": True, "mode": "toggle",
                    "model_id": "asr-parakeet-v3", "prompt": "", "asr_vocabulary": ""}


def test_set_prefs_persists_and_validates(client):
    r = client.post("/dictation/prefs", json={
        "enabled": False, "mode": "hold", "model_id": "asr-parakeet-v3"})
    assert r.status_code == 200
    body = r.json()
    assert body == {"enabled": False, "mode": "hold",
                    "model_id": "asr-parakeet-v3", "prompt": "", "asr_vocabulary": ""}
    # Persistence: a follow-up GET sees the written values (round-trips through
    # the store the handler actually used — robust to prefs-reference swaps).
    got = client.get("/dictation/prefs").json()
    assert got == {"enabled": False, "mode": "hold",
                   "model_id": "asr-parakeet-v3", "prompt": "", "asr_vocabulary": ""}

    # Bad mode rejected.
    assert client.post("/dictation/prefs", json={"mode": "nope"}).status_code == 400
    # Bad model rejected.
    assert client.post("/dictation/prefs", json={"model_id": "nope"}).status_code == 400


def _hint(client):
    return client.get("/dictation/prefs").json()["prompt"]


def test_hint_is_trimmed_kept_through_other_updates_and_blankable(client):
    posted = client.post("/dictation/prefs", json={"prompt": "\tNakamura, PostgreSQL  "})
    assert posted.json()["prompt"] == "Nakamura, PostgreSQL"
    client.post("/dictation/prefs", json={"enabled": False})
    assert _hint(client) == "Nakamura, PostgreSQL"
    client.post("/dictation/prefs", json={"prompt": " \n "})
    assert _hint(client) == ""


@pytest.mark.parametrize(("extra", "status"), [(0, 200), (1, 400)])
def test_hint_length_boundary(client, extra, status):
    from api.routers import dictation as dr

    client.post("/dictation/prefs", json={"prompt": "keep me"})
    res = client.post("/dictation/prefs", json={"prompt": "x" * (dr.MAX_PROMPT_CHARS + extra)})
    assert res.status_code == status
    if status == 400:
        assert str(dr.MAX_PROMPT_CHARS) in res.json()["detail"]
        assert _hint(client) == "keep me"
    else:
        assert len(_hint(client)) == dr.MAX_PROMPT_CHARS


def test_only_non_hint_updates_unload_the_capture_engine(client):
    from services import asr_backend

    marker = object()
    for body, unloaded in (({"prompt": "terms"}, False), ({"mode": "hold"}, True)):
        asr_backend._capture_backend = marker
        assert client.post("/dictation/prefs", json=body).status_code == 200
        assert (asr_backend._capture_backend is None) is unloaded
    asr_backend._capture_backend = None


def test_set_prefs_accepts_repo_id_and_normalizes(client):
    r = client.post("/dictation/prefs",
                    json={"model_id": "handy-computer/parakeet-tdt-0.6b-v3-gguf"})
    assert r.status_code == 200
    # Stored as the canonical dictation id, not the repo_id.
    assert r.json()["model_id"] == "asr-parakeet-v3"


def test_reset_failure_does_not_persist_new_preferences(monkeypatch):
    services = importlib.import_module("services")
    from api.routers import dictation as dr

    store = {dr.PREF_MODE: "toggle"}
    monkeypatch.setattr(dr.prefs, "get", lambda key, default=None: store.get(key, default))
    monkeypatch.setattr(dr.prefs, "set_", lambda key, value: store.__setitem__(key, value))

    class _BrokenBackend:
        def __setattr__(self, _name, _value):
            raise RuntimeError("capture service unavailable")

    monkeypatch.setattr(services, "asr_backend", _BrokenBackend())
    with pytest.raises(Exception) as caught:
        dr.set_dictation_prefs(dr.DictationPrefsUpdate(mode="hold"))

    assert getattr(caught.value, "status_code", None) == 503
    assert store == {dr.PREF_MODE: "toggle"}

@pytest.mark.parametrize('missing', [None, {'error': 'asr_model_missing', 'recommended': {'repo_id': 'test/model'}}])
def test_readiness_uses_capture_preflight(client, monkeypatch, missing):
    from services import asr_backend
    calls = []
    def probe(**kwargs):
        calls.append(kwargs)
        return missing
    monkeypatch.setattr(asr_backend, 'asr_model_missing_error', probe)
    response = client.get('/dictation/readiness')
    assert response.status_code == 200
    assert response.json() == {'ready': missing is None, 'missing': missing}
    assert calls == [{'purpose': 'dictation', 'sherpa_model_id': 'asr-parakeet-v3'}]


def test_readiness_honors_recorder_model_override(client, monkeypatch):
    from services import asr_backend
    calls = []
    monkeypatch.setattr(asr_backend, 'asr_model_missing_error', lambda **kw: calls.append(kw))
    assert client.get('/dictation/readiness?model_id=sherpa-zipformer-en-20m').status_code == 200
    assert calls == [{'purpose': 'dictation', 'sherpa_model_id': 'sherpa-zipformer-en-20m'}]


def test_import_requires_valid_local_model(client, monkeypatch):
    from services import speech_gguf as speech
    assert client.post("/dictation/import", content=b"bogus").status_code == 422
    assert not list(speech.folder().iterdir())
    monkeypatch.setattr(speech, "validate_file", lambda path: path.read_bytes() == b"GGUFfixture")
    response = client.post("/dictation/import", content=b"GGUFfixture")
    assert response.status_code == 200
    mid = response.json()["id"]
    assert speech.imported() == [mid]
    assert client.get("/dictation/models").json()["models"][-1]["installed"]
    assert client.post("/dictation/prefs", json={"model_id": mid}).json()["model_id"] == mid
    monkeypatch.setattr(speech, "MAX_BYTES", 4)
    assert client.post("/dictation/import", content=b"GGUFfixture").status_code == 413
    assert len(list(speech.folder().iterdir())) == 1


def test_imported_default_requires_desktop_authority(client, monkeypatch):
    from api.routers import dictation as dr

    mid = "custom-" + "a" * 64
    folder = dr.speech_gguf.folder()
    folder.mkdir()
    (folder / f"{mid}.gguf").write_bytes(b"GGUFfixture")
    monkeypatch.setattr(dr, "has_direct_desktop_authority", lambda request: False)
    response = client.post("/dictation/prefs", json={"model_id": mid, "enabled": False})
    assert response.status_code == 403
    assert not client._store
    assert client.post("/dictation/prefs", json={"model_id": "asr-parakeet-v3"}).status_code == 200


def test_missing_worker_only_offers_parakeet(client):
    from services import speech_gguf as speech
    speech.executable().unlink()
    data = client.get("/dictation/models").json()
    assert not data["can_import"]
    assert [m["id"] for m in data["models"]] == ["sherpa-parakeet-tdt-v3", "sherpa-parakeet-tdt-v2"]


def test_speech_worker_reuses_session_and_preserves_word_timing(tmp_path, monkeypatch):
    import hashlib
    import sys

    import numpy as np
    from services import asr_backend, speech_gguf as speech

    # Exercise the real pipe protocol without downloading or running any weights.
    worker = tmp_path / "worker.py"
    worker.write_text("""
import struct, sys
source = sys.stdin.buffer
def send(data):
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()
def number(value):
    return struct.pack('<I', value)
def text(value):
    return number(len(value)) + value
send(number(1))
while size := source.read(4):
    hint = source.read(struct.unpack('<I', size)[0])
    assert hint == b'VoiceStudio'
    count = struct.unpack('<I', source.read(4))[0]
    assert count == 16000 and len(source.read(count * 4)) == count * 4
    send(number(0) + text(hint) + text(b'en') + number(1) + number(100) + number(1400) + text(hint))
""")
    spec = speech.spec_for("asr-whisper-turbo")
    monkeypatch.setattr(speech, "weights", lambda _: worker)
    monkeypatch.setitem(speech.CATALOG[spec.id], "sha256", hashlib.sha256(worker.read_bytes()).hexdigest())
    monkeypatch.setattr(speech, "executable", lambda: sys.executable)
    backend = asr_backend.SherpaDictationBackend(spec.id)
    monkeypatch.setattr(asr_backend, "_load_audio_16k_mono_f32", lambda _: (np.zeros(16000), 16000))
    result = backend.transcribe("test.wav", initial_prompt="VoiceStudio")
    process = backend._rec.proc
    assert result["text"] == "VoiceStudio"
    assert result["language"] == "en"
    assert result["timestamps_available"]
    assert result["segments"][0]["words"] == [{"word": "VoiceStudio", "start": 0.1, "end": 1.0}]  # clipped to the 1 s clip
    assert backend._decode_offline(np.zeros(16000), 16000, "VoiceStudio") == "VoiceStudio"
    assert backend._rec.proc is process
    process.kill()
    process.wait()
    assert backend._decode_offline(np.zeros(16000), 16000, "VoiceStudio") == "VoiceStudio"
    assert backend._rec.proc is not process
    process = backend._rec.proc
    backend.unload()
    assert process.poll() is not None
    monkeypatch.setitem(speech.CATALOG[spec.id], "sha256", "0" * 64)
    with pytest.raises(ValueError, match="checksum"):
        backend.ensure_loaded()


def test_managed_runtime_uses_bundled_worker(monkeypatch, tmp_path):
    from services import speech_gguf as speech

    directory = tmp_path / "VoiceStudio Resources" / "tools" / "asr"
    monkeypatch.setenv("OMNIVOICE_ASR_BIN_DIR", str(directory))
    assert speech.executable() == directory / ("vs-asr.exe" if os.name == "nt" else "vs-asr")


def test_custom_weights_only_resolve_imported_files(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from services import speech_gguf as speech

    monkeypatch.setattr(speech, "folder", lambda: tmp_path)
    (tmp_path / "custom-incomplete.gguf").write_bytes(b"GGUF")
    (tmp_path / ("custom-" + "a" * 64 + ".gguf")).mkdir()
    assert speech.weights(SimpleNamespace(id="custom-incomplete")) is None
    assert speech.imported() == []


@pytest.mark.parametrize("saved", [False, True])
def test_installed_whisper_remains_available(client, monkeypatch, saved):
    from services import asr_backend, sherpa_dictation as sd

    tiny = "sherpa-whisper-tiny"
    monkeypatch.delenv("OMNIVOICE_SHERPA_ASR_MODEL", raising=False)
    monkeypatch.setattr(sd, "is_installed", lambda spec: spec.id == tiny)
    if saved:
        client._store["dictation.model_id"] = tiny
    assert client.get("/dictation/prefs").json()["model_id"] == tiny
    assert tiny in {m["id"] for m in client.get("/dictation/models").json()["models"]}
    assert asr_backend.dictation_model_id() == tiny
    assert asr_backend.sherpa_engine_model_id() == tiny


_WORKER_V2 = """
import struct, sys
source = sys.stdin.buffer
def number(value):
    return struct.pack('<I', value)
def text(value):
    return number(len(value)) + value
def send(data):
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()
send(number(2))
while size := source.read(4):
    source.read(struct.unpack('<I', size)[0])
    source.read(struct.unpack('<I', source.read(4))[0] * 4)
    rows = [(0, 1500, b' First line.'), (1500, 1500, b' Tail.'), (1500, 2400, b' Second line.')]
    send(number(0) + text(b'First line. Tail. Second line.') + text(b'en') + number(0) + number(len(rows))
         + b''.join(number(a) + number(b) + text(t) for a, b, t in rows))
"""


def test_segment_timed_models_return_captions(tmp_path, monkeypatch):
    """Whisper models time segments, not words: the timing used to be dropped (#4921)."""
    import hashlib
    import sys

    import numpy as np
    from services import speech_gguf as speech
    from services.asr_backend import has_recognition_timestamps

    worker = tmp_path / "worker.py"
    worker.write_text(_WORKER_V2)
    spec = speech.spec_for("asr-whisper-turbo")
    monkeypatch.setattr(speech, "weights", lambda _: worker)
    monkeypatch.setitem(speech.CATALOG[spec.id], "sha256", hashlib.sha256(worker.read_bytes()).hexdigest())
    monkeypatch.setattr(speech, "executable", lambda: sys.executable)
    session = speech.Session(spec)
    # Decoding twice proves the segment rows leave the pipe aligned.
    results = [session.decode(np.zeros(32000), 16000) for _ in range(2)]
    session.close()
    assert results[0] == results[1]
    # The span ends with the recording, and a line without its own span keeps its text.
    assert [(c["start"], c["end"], c["text"]) for c in results[0]["segments"]] == [
        (0.0, 1.5, "First line. Tail."), (1.5, 2.0, "Second line."),
    ]
    assert results[0]["text"] == "First line. Tail. Second line."
    assert has_recognition_timestamps(results[0])


def test_word_timed_models_return_sentence_sized_captions():
    from services.speech_gguf import _captions

    words = []
    for sentence in range(4):
        for i, word in enumerate(["The", "quick", "brown", "fox", "jumps", "again."]):
            # Rounded to 0.01 s, a caption would start after its own first word.
            start = round(sentence * 6 + i + 0.126, 3)
            words.append({"word": word, "start": start, "end": round(start + 0.8, 3)})
    text = " ".join(w["word"] for w in words)
    cues = _captions(text, words, [], 24.0)
    assert len(cues) == 4
    assert " ".join(c["text"] for c in cues) == text
    assert [w for c in cues for w in c["words"]] == words
    # Words that do not add up to the transcript never replace it.
    whole = _captions(text + " Extra.", words, [], 24.0)
    assert [c["text"] for c in whole] == [text + " Extra."]


def test_unusable_segment_timing_stays_untimed():
    from services.speech_gguf import _captions

    assert _captions("Hi there", [], [(0.0, 0.0, "Hi there")], 2.0) == []
    assert _captions("Hi there", [], [], 2.0) == []
