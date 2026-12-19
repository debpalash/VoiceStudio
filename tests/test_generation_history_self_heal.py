"""#710: a synth 500 'no such table: generation_history'.

The clip is already generated + saved before the history INSERT, so a DB that
missed schema init must not 500 the user's generation. `ensure_schema()` is the
runtime self-heal: idempotently (re)create the base tables + additive columns so
the write can retry, and the generation route returns the audio either way.

These tests redirect the DB by patching `core.db.get_db` (which `db_conn` and
`ensure_schema` both call) rather than the `DB_PATH` global — the global proved
flaky across the full suite when an earlier test leaves it repointed.
"""
import sqlite3

import pytest

import core.db as _db
from core.db import ensure_schema, db_conn


def _connect(path):
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    """Every core.db connection goes to a throwaway file for the test."""
    path = tmp_path / "test.db"
    monkeypatch.setattr(_db, "get_db", lambda: _connect(path))
    return path


def _tables(path):
    with sqlite3.connect(str(path)) as conn:
        return {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}


def _seed_missing_history(path):
    """A DB that missed init — only voice_profiles, no generation_history."""
    with _connect(path) as conn:
        conn.execute("CREATE TABLE voice_profiles (id TEXT PRIMARY KEY, name TEXT)")
        conn.commit()


def test_ensure_schema_creates_missing_generation_history(temp_db):
    _seed_missing_history(temp_db)
    assert "generation_history" not in _tables(temp_db)

    ensure_schema()
    assert "generation_history" in _tables(temp_db)


def test_history_insert_self_heals_after_ensure_schema(temp_db):
    """Fail-before / heal / pass-after — the exact #710 recovery contract."""
    _seed_missing_history(temp_db)

    # BEFORE heal: the write raises exactly the #710 error.
    with pytest.raises(sqlite3.OperationalError, match="no such table: generation_history"):
        with db_conn() as conn:
            conn.execute("INSERT INTO generation_history (id, created_at) VALUES ('x', 1.0)")

    # AFTER heal: the same write succeeds.
    ensure_schema()
    with db_conn() as conn:
        conn.execute("INSERT INTO generation_history (id, created_at) VALUES ('x', 1.0)")
    with _connect(temp_db) as conn:
        assert conn.execute("SELECT id FROM generation_history").fetchone()[0] == "x"


def test_ensure_schema_is_idempotent(temp_db):
    ensure_schema()
    ensure_schema()  # second call must be a clean no-op
    assert "generation_history" in _tables(temp_db)


def test_music_gallery_includes_tracks_older_than_recent_speech(temp_db, tmp_path, monkeypatch):
    from api.routers import generation

    ensure_schema()
    monkeypatch.setattr(generation, "OUTPUTS_DIR", str(tmp_path))
    (tmp_path / "song.wav").touch()
    with db_conn() as conn:
        conn.execute("INSERT INTO generation_history (id, mode, audio_path, created_at) "
                     "VALUES ('track', 'music', 'song.wav', 0)")
        conn.executemany("INSERT INTO generation_history (id, mode, created_at) "
                         "VALUES (?, 'clone', ?)", [(str(i), i) for i in range(1, 52)])
    assert len(generation.list_history()) == 50
    assert [item["id"] for item in generation.list_history(music_only=True)] == ["track"]


def test_music_credits_preserve_recipe_and_ignore_speech(temp_db):
    from api.routers import generation, music
    from fastapi import HTTPException

    ensure_schema()
    with db_conn() as conn:
        conn.executemany("INSERT INTO generation_history (id, mode, instruct, created_at) "
                         "VALUES (?, ?, ?, 1)", [
            ("track", "music", '{"lyrics":"Hello","score":true}'),
            ("old", "music", ""), ("speech", "clone", "quiet")])
    for key in ("track", "old"):
        music.update_credits(key, music.TrackCredits(title="Moon", playlist="Chill"))
        assert generation.get_history_item(key)["music"]["credits"]["title"] == "Moon"
    assert generation.get_history_item("track")["music"]["lyrics"] == "Hello"
    with pytest.raises(HTTPException) as exc:
        music.update_credits("speech", music.TrackCredits(title="No"))
    assert exc.value.status_code == 404
    assert generation.get_history_item("speech")["instruct"] == "quiet"


def test_attach_reviewed_lyrics_only_to_music_without_words(temp_db, tmp_path, monkeypatch):
    from api.routers import generation, music
    from fastapi import HTTPException

    ensure_schema()
    with db_conn() as conn:
        conn.executemany("INSERT INTO generation_history (id, mode, created_at) VALUES (?, ?, 1)",
                         [("old", "music"), ("voice", "clone")])
        conn.execute("UPDATE generation_history SET audio_path='1234abcd.wav' WHERE id='old'")
    monkeypatch.setattr(generation, "OUTPUTS_DIR", tmp_path)
    legacy = tmp_path / "1234abcd.wav"
    legacy.write_bytes(b"public original")
    music.update_credits("old", music.TrackCredits(title="Sky"))
    body = music.TrackLyrics(lyrics="Blue skies")
    music.save_lyrics("old", body)
    assert legacy.read_bytes() == b"public original"
    recipe = generation.get_history_item("old")["music"]
    assert recipe["lyrics"] == "Blue skies" and recipe["credits"]["title"] == "Sky"
    for key, code in (("voice", 404), ("old", 409)):
        with pytest.raises(HTTPException) as error:
            music.save_lyrics(key, body)
        assert error.value.status_code == code


def test_embedded_music_recovery_and_edits(temp_db, tmp_path, monkeypatch):
    import wave
    from api.routers import generation, music

    monkeypatch.setattr(generation, "OUTPUTS_DIR", tmp_path)
    ensure_schema()
    path = tmp_path / ("music-take-" + "b" * 32 + ".wav")
    with wave.open(str(path), "wb") as stream:
        stream.setparams((2, 2, 48000, 0, "NONE", ""))
        stream.writeframes(bytes(48000))
    with db_conn() as conn:
        conn.execute("INSERT INTO generation_history (id,mode,audio_path,text,seed) "
                     "VALUES ('song','music',?,'Rain',0)", (path.name,))
    class RejectCommit(sqlite3.Connection):
        def commit(self):
            raise sqlite3.OperationalError("simulated commit failure")

    def reject_commit():
        conn = sqlite3.connect(str(temp_db), factory=RejectCommit)
        conn.row_factory = sqlite3.Row
        return conn

    with monkeypatch.context() as patch:
        patch.setattr(_db, "get_db", reject_commit)
        with pytest.raises(sqlite3.OperationalError, match="simulated commit failure"):
            music.save_lyrics("song", music.TrackLyrics(lyrics="discarded"))
    assert not generation.get_history_item("song")["music"].get("lyrics")
    from pathlib import Path
    def fail_replace(*args):
        raise PermissionError("file busy")
    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", fail_replace)
        with pytest.raises(PermissionError):
            music.save_lyrics("song", music.TrackLyrics(lyrics="busy"))
    assert not generation.get_history_item("song")["music"].get("lyrics")
    music.save_lyrics("song", music.TrackLyrics(lyrics="[Verse]\n雨"))
    music.update_credits("song", music.TrackCredits(title="Sky"))
    with db_conn() as conn:
        conn.execute("UPDATE generation_history SET instruct='' WHERE id='song'")
    track = generation.get_history_item("song")["music"]
    assert track["lyrics"] == "[Verse]\n雨"
    assert track["credits"]["title"] == "Sky"
    with wave.open(str(path)) as stream:
        assert stream.readframes(12000) == bytes(48000)
    with db_conn() as conn:
        conn.execute("DELETE FROM generation_history WHERE id='song'")
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        music.export_source("song")
    assert exc.value.status_code == 404


@pytest.mark.parametrize("fmt", ["wav", "mp3", "flac", "m4a"])
def test_music_export_tags_and_private_copy(tmp_path, monkeypatch, fmt):
    import asyncio
    import wave
    from pathlib import Path
    import mutagen
    from api.routers import music
    from services.music_tags import write_tags, read_wav
    from services.ffmpeg_utils import find_ffmpeg

    if fmt != "wav" and not find_ffmpeg():
        pytest.skip("Transcoding requires FFmpeg")
    path = tmp_path / "song.wav"
    with wave.open(str(path), "wb") as stream:
        stream.setparams((2, 2, 48000, 0, "NONE", ""))
        stream.writeframes(bytes(48000))
    data = music.portable_recipe({
        "lyrics": "[Verse]\n雨\n", "credits": {"artist": "Sky", "cover": 3},
        "direction": {"bpm": "120", "key": "C", "mood": "warm", "personality": "bold"},
    }, "sensitive", 0)
    write_tags(path, data)
    monkeypatch.setattr(music, "export_source", lambda _: (path, data))
    for strip in (False, True):
        result = asyncio.run(music.export_track("song", fmt, strip))
        try:
            tags = mutagen.File(result.path).tags
            if strip:
                assert not any(k.startswith(("USLT", "APIC", "TXXX", "TPE1", "----", "©lyr", "covr"))
                               or k.lower() in ("artist", "lyrics", "voicestudio") for k in (tags or {}).keys())
                assert b"sensitive" not in Path(result.path).read_bytes()
            elif fmt in ("mp3", "wav"):
                assert tags.getall("USLT")[0].text == data["lyrics"]
                assert tags.getall("APIC") and "bold" in str(tags["TXXX:VoiceStudio"])
            elif fmt == "m4a":
                assert tags["©lyr"] == [data["lyrics"]]
                assert tags["covr"] and b"bold" in tags["----:com.apple.iTunes:VoiceStudio"][0]
            else:
                assert tags["lyrics"] == [data["lyrics"]]
                assert mutagen.File(result.path).pictures and "bold" in tags["VoiceStudio"][0]
        finally:
            asyncio.run(result.background())
        assert not Path(result.path).exists()
        assert read_wav(path) == data
    if fmt == "wav":
        write_tags(path, {**data, "lyrics": ""})
        assert not read_wav(path).get("lyrics")
        from services import music_tags

        def broken_tags(dest, data):
            dest.write_bytes(b"partial")
            raise OSError("failed")

        monkeypatch.setattr(music_tags, "write_tags", broken_tags)
        result = asyncio.run(music.export_track("song", fmt, False))
        try:
            with wave.open(str(result.path)) as stream:
                assert stream.readframes(12000) == bytes(48000)
        finally:
            asyncio.run(result.background())


def test_music_finalization_embeds_original_recipe(temp_db, tmp_path, monkeypatch):
    import asyncio
    import time
    import torch
    from api.routers import generation, music
    from services.music_tags import read_wav

    ensure_schema()
    monkeypatch.setattr(generation, "OUTPUTS_DIR", tmp_path)
    lyrics = "  [Verse]\nRain\n\n[Chorus]\nShine\n"
    song = music.Song(prompt="Jazz", lyrics=lyrics, direction={"age": "40", "vocal range": "alto"})
    _, meta = asyncio.run(generation._finalize_generation(
        torch.zeros(2, 4800), 48000, text=song.prompt, history_mode="music",
        ref_audio_path=None, language=None, resolved_profile_id=None, used_seed=0,
        instruct=song.model_dump_json(exclude={"prompt", "seed"}),
        already_marked=True, start_time=time.time(),
    ))
    data = read_wav(tmp_path / meta["filename"])
    assert data["lyrics"] == lyrics
    assert data["direction"] == song.direction
    assert data["seed"] == 0 and data["prompt"] == song.prompt
    assert data["model"] == music.ace_music.ENGINE
    assert generation.get_history_item(meta["id"])["music"]["lyrics"] == lyrics


def test_music_export_rejects_unknown_format_before_reading_track(monkeypatch):
    import asyncio
    from fastapi import HTTPException
    from api.routers import music

    monkeypatch.setattr(music, "export_source", lambda _: pytest.fail("unexpected file access"))
    with pytest.raises(HTTPException) as error:
        asyncio.run(music.export_track("song", "unknown"))
    assert error.value.status_code == 422


def test_music_export_survives_history_failure(temp_db, tmp_path, monkeypatch):
    import asyncio
    import time
    import torch
    from api.routers import generation, music
    from fastapi import HTTPException

    ensure_schema()
    monkeypatch.setattr(generation, "OUTPUTS_DIR", tmp_path)
    with db_conn() as conn:
        conn.execute("CREATE TRIGGER fail_insert BEFORE INSERT ON generation_history "
                     "BEGIN SELECT RAISE(FAIL, 'cannot record'); END")
    _, meta = asyncio.run(generation._finalize_generation(
        torch.zeros(2, 4800), 48000, text="Jazz", history_mode="music",
        ref_audio_path=None, language=None, resolved_profile_id=None, used_seed=0,
        instruct='{"lyrics":"Rain"}', already_marked=True, start_time=time.time(),
    ))
    source, tags = music.export_source(meta["id"])
    assert source == tmp_path / meta["filename"]
    assert tags["lyrics"] == "Rain"
    generation.delete_single_history(meta["id"])
    assert not source.exists()
    source.write_bytes(b"replacement")
    with pytest.raises(HTTPException) as exc:
        music.export_source(meta["id"])
    assert exc.value.status_code == 404


def test_output_wav_playback_requires_stored_audio_tier(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from core.safe_static import OutputMediaFiles

    app = FastAPI()
    app.mount("/audio", OutputMediaFiles(directory=tmp_path))
    local = TestClient(app, client=("127.0.0.1", 50000))
    remote = TestClient(app, client=("192.0.2.50", 50000))
    (tmp_path / "1234abcd.wav").write_bytes(b"speech")
    assert remote.get("/audio/1234abcd.wav").content == b"speech"
    for filename in ("music-take-" + "a" * 32 + ".wav", "music-recovery-" + "a" * 32 + ".wav"):
        (tmp_path / filename).write_bytes(b"song")
        assert remote.get("/audio/" + filename).status_code == 403
        assert local.get("/audio/" + filename).content == b"song"
    (tmp_path / "stage").mkdir()
    (tmp_path / "stage" / "track.wav").write_bytes(b"pending")
    assert remote.get("/audio/stage/track.wav").status_code == 404
    (tmp_path / "story_export.wav").write_bytes(b"book")
    assert remote.get("/audio/story_export.wav").content == b"book"


@pytest.mark.parametrize("clear_all", [False, True])
@pytest.mark.parametrize("history_failure", [False, True])
def test_music_metadata_failures_leave_the_completed_audio(temp_db, tmp_path, monkeypatch, clear_all, history_failure):
    import asyncio
    import time
    import torch
    from api.routers import generation
    from services import music_tags

    ensure_schema()
    monkeypatch.setattr(generation, "OUTPUTS_DIR", tmp_path)
    if history_failure:
        with db_conn() as conn:
            conn.execute("CREATE TRIGGER fail_insert BEFORE INSERT ON generation_history "
                         "BEGIN SELECT RAISE(FAIL, 'cannot record'); END")

    def unavailable(*args, **kwargs):
        raise OSError("disk busy")

    monkeypatch.setattr(music_tags, "write_tags", unavailable)
    monkeypatch.setattr(generation.os, "replace", unavailable)
    _, meta = asyncio.run(generation._finalize_generation(
        torch.zeros(2, 4800), 48000, text="Jazz", history_mode="music",
        ref_audio_path=None, language=None, resolved_profile_id=None, used_seed=0,
        instruct='{"lyrics":"Rain"}', already_marked=True, start_time=time.time(),
    ))
    assert (tmp_path / meta["filename"]).read_bytes().startswith(b"RIFF")
    assert meta["wav_only"]
    if clear_all:
        generation.clear_history()
    else:
        generation.delete_single_history(meta["id"])
    assert not (tmp_path / meta["filename"]).exists()
