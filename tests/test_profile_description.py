"""A saved voice's description is writable everywhere a profile is saved (#4701)."""

import io
import wave

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


def wav_bytes(frames: int = 6000, rate: int = 16000) -> bytes:
    data = io.BytesIO()
    with wave.open(data, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(b"\x01\x00" * frames)
    return data.getvalue()


@pytest.fixture
def client(tmp_path, monkeypatch):
    from api.routers import profiles
    from core import db

    monkeypatch.setattr(profiles, "VOICES_DIR", str(tmp_path / "voices"))
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "profiles.db"))
    db.init_db()

    async def fake_transcribe(_path):
        return "auto transcript"

    monkeypatch.setattr(profiles, "_auto_transcribe_reference", fake_transcribe)
    monkeypatch.setattr(profiles.event_bus, "emit", lambda *a: None)
    app = FastAPI()
    app.include_router(profiles.router)
    return TestClient(app, client=("127.0.0.1", 50000))


def _create(client, **data):
    response = client.post(
        "/profiles",
        data={"name": "Scarlet", "ref_text": "words", **data},
        files={"ref_audio": ("voice.wav", wav_bytes(), "audio/wav")},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_create_saves_a_cleaned_description(client):
    created = _create(client, description="  warm narrator\x07, French \n studio mic  ")

    assert created["description"] == "warm narrator, French \n studio mic"


def test_create_without_description_stays_empty(client):
    assert _create(client)["description"] == ""


def test_edit_sets_and_clears_description(client):
    created = _create(client)

    edited = client.put(f"/profiles/{created['id']}", json={"description": " calm "})
    assert edited.status_code == 200, edited.text
    assert edited.json()["description"] == "calm"

    cleared = client.put(f"/profiles/{created['id']}", json={"description": "   "})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["description"] == ""


def test_description_is_bounded(client):
    created = _create(client)

    edited = client.put(f"/profiles/{created['id']}", json={"description": "x" * 5000})

    assert len(edited.json()["description"]) == 2000


def test_description_edit_leaves_style_and_sample_alone(client):
    created = _create(client, instruct="female")

    edited = client.put(f"/profiles/{created['id']}", json={"description": "note"}).json()

    assert edited["instruct"] == "female"
    assert edited["ref_audio_path"] == created["ref_audio_path"]


def test_replacing_the_clip_saves_the_description_in_the_same_update(client):
    created = _create(client, description="old note")

    replaced = client.put(
        f"/profiles/{created['id']}/audio",
        data={"description": "new note"},
        files={"ref_audio": ("new.wav", wav_bytes(8000), "audio/wav")},
    )

    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["description"] == "new note"


def test_replacing_the_clip_without_description_keeps_it(client):
    created = _create(client, description="keep me")

    replaced = client.put(
        f"/profiles/{created['id']}/audio",
        files={"ref_audio": ("new.wav", wav_bytes(8000), "audio/wav")},
    )

    assert replaced.json()["description"] == "keep me"


def test_a_failed_replacement_changes_no_description(client):
    created = _create(client, description="keep me")

    rejected = client.put(
        f"/profiles/{created['id']}/audio",
        data={"description": "lost"},
        files={"ref_audio": ("new.wav", b"RIFF", "audio/wav")},
    )

    assert rejected.status_code == 422
    assert client.get(f"/profiles/{created['id']}").json()["description"] == "keep me"


def test_demo_backfill_never_overwrites_a_users_description(tmp_path, monkeypatch):
    from core import db, onboarding

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "profiles.db"))
    db.init_db()
    with db.db_conn() as conn:
        conn.execute(
            "INSERT INTO voice_profiles (id, name, ref_text, description, is_demo, created_at) "
            "VALUES (?, ?, ?, ?, 1, 0)",
            (onboarding.DEMO_PROFILE_ID, onboarding.DEMO_PROFILE_NAME,
             onboarding.DEMO_REF_TEXT, "my own note"),
        )
        onboarding._backfill_demo_metadata(conn)
        row = conn.execute(
            "SELECT description FROM voice_profiles WHERE id=?", (onboarding.DEMO_PROFILE_ID,)
        ).fetchone()
    assert row["description"] == "my own note"


def test_demo_backfill_fills_an_empty_description(tmp_path, monkeypatch):
    from core import db, onboarding

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "profiles.db"))
    db.init_db()
    with db.db_conn() as conn:
        conn.execute(
            "INSERT INTO voice_profiles (id, name, ref_text, description, is_demo, created_at) "
            "VALUES (?, ?, ?, '', 0, 0)",
            (onboarding.DEMO_PROFILE_ID, onboarding.DEMO_PROFILE_NAME, onboarding.DEMO_REF_TEXT),
        )
        onboarding._backfill_demo_metadata(conn)
        row = conn.execute(
            "SELECT description, is_demo FROM voice_profiles WHERE id=?",
            (onboarding.DEMO_PROFILE_ID,),
        ).fetchone()
    assert row["description"] == onboarding._DEMO_DESCRIPTION
    assert row["is_demo"] == 1


def test_replacing_the_clip_with_an_empty_description_clears_it(client):
    created = _create(client, description="old note", instruct="female")

    replaced = client.put(
        f"/profiles/{created['id']}/audio",
        data={"description": "", "instruct": ""},
        files={"ref_audio": ("new.wav", wav_bytes(8000), "audio/wav")},
    )

    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["description"] == ""
    assert replaced.json()["instruct"] == ""
