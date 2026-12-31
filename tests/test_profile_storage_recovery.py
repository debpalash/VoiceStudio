"""Uploaded profiles recover their storage directory after startup."""

import wave
import io

import pytest
from core.failure import InvalidMediaFileError
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _wav_bytes() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as clip:
        clip.setnchannels(1)
        clip.setsampwidth(2)
        clip.setframerate(16000)
        clip.writeframes(b"\x10\x00" * 8000)
    return buf.getvalue()


def test_upload_recreates_missing_voice_directory(tmp_path, monkeypatch):
    from api.routers import profiles
    from core import db

    voices = tmp_path / "voices"
    monkeypatch.setattr(profiles, "VOICES_DIR", str(voices))
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "profiles.db"))
    db.init_db()
    app = FastAPI()
    app.include_router(profiles.router)
    audio = _wav_bytes()

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        response = client.post(
            "/profiles",
            data={"name": "Scarlet", "kind": "clone"},
            files={"ref_audio": ("reference.wav", io.BytesIO(audio), "audio/wav")},
        )
        assert response.status_code == 200, response.text
        profile = client.get(f"/profiles/{response.json()['id']}").json()
        assert profile["name"] == "Scarlet"
        assert (voices / profile["ref_audio_path"]).read_bytes() == audio


@pytest.mark.parametrize("ffmpeg", [True, False])
def test_a_file_nobody_can_read_is_not_saved_as_a_voice(tmp_path, monkeypatch, ffmpeg):
    """A client that sends a file's path as its content got a voice id, then a
    failure on every generation with it."""
    from api.routers import profiles
    from core import db
    from services import ffmpeg_utils

    if ffmpeg and not ffmpeg_utils.find_ffmpeg():
        pytest.skip("needs FFmpeg")
    if not ffmpeg:  # nothing can judge a compressed clip then: keep accepting it
        monkeypatch.setattr(ffmpeg_utils, "find_ffmpeg", lambda: None)
        monkeypatch.setattr(ffmpeg_utils, "find_ffprobe", lambda: None)
    voices = tmp_path / "voices"
    monkeypatch.setattr(profiles, "VOICES_DIR", str(voices))
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "profiles.db"))
    db.init_db()
    app = FastAPI()
    app.include_router(profiles.router)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        response = client.post("/profiles", data={"name": "Path", "ref_text": "hello"},
                               files={"ref_audio": ("upload", b"/recordings/voice.wav", "audio/wav")})
    if ffmpeg:
        assert response.status_code == 422, response.text
        assert "could not be read as audio" in response.text
        assert not [path for path in voices.rglob("*") if path.is_file()]
    else:
        assert response.status_code == 200, response.text


@pytest.mark.parametrize("replace", [False, True])
def test_a_playlist_is_refused_before_anything_opens_it(tmp_path, monkeypatch, replace):
    """FFmpeg follows a playlist's entries, so a "recording" naming another
    file on this computer would be read as the voice."""
    from api.routers import profiles
    from core import db

    voices = tmp_path / "voices"
    monkeypatch.setattr(profiles, "VOICES_DIR", str(voices))
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "profiles.db"))
    db.init_db()

    async def opened(path):
        raise AssertionError("the playlist was opened")

    app = FastAPI()
    app.include_router(profiles.router)
    playlist = {"ref_audio": ("a.wav", b"ffconcat version 1.0\nfile 'other.wav'\n" + b"#" * 4000, "audio/wav")}
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        if replace:
            made = client.post("/profiles", data={"name": "A", "ref_text": "hello"},
                               files={"ref_audio": ("a.wav", _wav_bytes(), "audio/wav")}).json()
        monkeypatch.setattr(profiles, "_ffmpeg_decodes", opened)
        before = sorted(path for path in voices.rglob("*") if path.is_file())
        with pytest.raises(InvalidMediaFileError):
            if replace:
                client.put(f"/profiles/{made['id']}/audio", files=playlist)
            else:
                client.post("/profiles", data={"name": "B", "ref_text": "hello"}, files=playlist)
    assert sorted(path for path in voices.rglob("*") if path.is_file()) == before


@pytest.mark.parametrize("outcome, status", [(False, 422), (True, 200), (TimeoutError(), 200)])
def test_a_new_voice_is_refused_only_when_a_decode_found_no_sound(tmp_path, monkeypatch, outcome, status):
    """A damaged clip can keep an intact header, so its sound must decode; a
    check that could not run says nothing about the recording."""
    from api.routers import profiles
    from core import db
    from services import ffmpeg_utils

    async def decode(ffmpeg, path, slots=None):
        assert slots is not None and slots is not profiles._decode_slots()
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(profiles, "VOICES_DIR", str(tmp_path / "voices"))
    monkeypatch.setattr(profiles, "_NEW_VOICE_SEMAPHORE", None)
    monkeypatch.setattr(profiles, "_decode_one_second", decode)
    monkeypatch.setattr(ffmpeg_utils, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(ffmpeg_utils, "has_audio_stream", lambda path: True)
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "profiles.db"))
    db.init_db()
    app = FastAPI()
    app.include_router(profiles.router)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        response = client.post("/profiles", data={"name": "A", "ref_text": "hello"},
                               files={"ref_audio": ("a.m4a", b"\x00\x00\x00\x20ftypM4A " + b"x" * 2000, "audio/mp4")})
    assert response.status_code == status, response.text
