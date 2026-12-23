"""Stories audio-encode endpoint (/stories/encode)."""
from __future__ import annotations

import io
import struct
import wave

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers import stories
from services.ffmpeg_utils import find_ffmpeg


@pytest.fixture
def empty_history(monkeypatch, tmp_path):
    """The isolated route tests mock source lookup but still validate holds."""
    import sqlite3
    from contextlib import contextmanager
    from api.routers import generation

    db = tmp_path / "history.sqlite3"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE generation_history (id TEXT, mode TEXT, audio_path TEXT)")

    @contextmanager
    def connection():
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    monkeypatch.setattr(generation, "db_conn", connection)


def _app():
    app = FastAPI()
    app.include_router(stories.router)
    return app


def _wav_bytes(sec=0.1, sr=8000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(b"".join(struct.pack("<h", 0) for _ in range(int(sr * sec))))
    return buf.getvalue()


def test_rejects_unknown_format():
    c = TestClient(_app(), client=("127.0.0.1", 50000))
    r = c.post("/stories/encode", files={"file": ("s.wav", _wav_bytes(), "audio/wav")}, data={"format": "exe"})
    assert r.status_code == 400


def test_501_when_ffmpeg_missing(monkeypatch):
    monkeypatch.setattr(stories, "find_ffmpeg", lambda: None)
    c = TestClient(_app(), client=("127.0.0.1", 50000))
    r = c.post("/stories/encode", files={"file": ("s.wav", _wav_bytes(), "audio/wav")}, data={"format": "mp3"})
    assert r.status_code == 501


def test_encodes_mp3_when_ffmpeg_present():
    if not find_ffmpeg():
        pytest.skip("ffmpeg not available in this environment")
    c = TestClient(_app(), client=("127.0.0.1", 50000))
    r = c.post(
        "/stories/encode",
        files={"file": ("s.wav", _wav_bytes(0.2), "audio/wav")},
        data={"format": "mp3", "bitrate": "96k"},
    )
    assert r.status_code == 200
    assert r.headers["content-type"] == "audio/mpeg"
    assert len(r.content) > 0


def test_soundtrack_ducks_music_and_keeps_narration_duration(tmp_path):
    import subprocess
    import numpy as np
    import soundfile as sf
    from api.routers.stories import soundtrack_command
    from services.ffmpeg_utils import find_ffmpeg

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        pytest.skip("ffmpeg unavailable")
    rate = 48000
    clock = np.arange(rate * 3) / rate
    voice = np.where((clock >= 1) & (clock < 2), 0.5 * np.sin(2 * np.pi * 440 * clock), 0)
    bed = 0.4 * np.sin(2 * np.pi * 100 * clock[:rate])
    source, music, dest = (str(tmp_path / name) for name in ("voice.wav", "music.wav", "mix.mp3"))
    sf.write(source, voice, rate)
    sf.write(music, bed, rate)
    cmd = soundtrack_command(ffmpeg, source, music, 0.5, [], dest)
    subprocess.run(cmd, check=True, capture_output=True)
    # Decode to mono and measure the 100Hz component, isolated from speech.
    pcm = subprocess.run([ffmpeg, "-v", "error", "-i", dest, "-f", "f32le", "-ac", "1", "-"],
                         check=True, capture_output=True).stdout
    out = np.frombuffer(pcm, dtype="<f4")
    assert abs(len(out) - len(voice)) < 2048
    def level(start, end):
        samples = out[int(start * rate):int(end * rate)]
        t = np.arange(len(samples)) / rate
        return abs(np.mean(samples * np.exp(-2j * np.pi * 100 * t)))
    assert level(1.4, 1.8) < level(0.4, 0.8) * 0.5
    assert level(2.7, 2.9) > level(1.4, 1.8) * 2


def test_soundtrack_rejects_cues_outside_narration(monkeypatch, empty_history):
    from services import ffmpeg_utils

    monkeypatch.setattr(stories, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(stories, "soundtrack_sources", lambda body: ("voice.mp3", None, []))
    monkeypatch.setattr(ffmpeg_utils, "probe_audio_duration", lambda path: 2.0)
    client = TestClient(_app(), client=("127.0.0.1", 50000))
    body = {"narration": "story_example.mp3", "effects": [{"track_id": "effect", "seconds": 5}]}
    assert client.post("/stories/soundtrack", json=body).status_code == 422
    monkeypatch.setattr(ffmpeg_utils, "probe_audio_duration", lambda path: 8000.0)
    body["effects"][0]["seconds"] = 1
    assert client.post("/stories/soundtrack", json=body).status_code == 422


def test_soundtrack_requires_credential_for_stored_audio():
    client = TestClient(_app(), client=("192.0.2.8", 50000))
    response = client.post("/stories/soundtrack", json={"narration": "story_example.mp3", "music": "song"})
    assert response.status_code == 403


def test_soundtrack_places_effect_at_cue_time(tmp_path):
    import subprocess
    import numpy as np
    import soundfile as sf
    from api.routers.stories import soundtrack_command

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        pytest.skip("ffmpeg unavailable")
    rate = 48000
    voice, effect, dest = (str(tmp_path / name) for name in ("voice.wav", "effect.wav", "mix.mp3"))
    sf.write(voice, np.zeros(rate * 3), rate)
    sf.write(effect, np.full(rate // 2, 0.6) * np.sin(2 * np.pi * 400 * np.arange(rate // 2) / rate), rate)
    subprocess.run(soundtrack_command(ffmpeg, voice, None, 0, [(effect, 1.0)], dest),
                   check=True, capture_output=True)
    pcm = subprocess.run([ffmpeg, "-v", "error", "-i", dest, "-f", "f32le", "-ac", "1", "-"],
                         check=True, capture_output=True).stdout
    out = np.frombuffer(pcm, dtype="<f4")
    assert np.max(np.abs(out[: rate // 2])) < 0.01
    assert np.max(np.abs(out[rate: rate * 3 // 2])) > 0.05
    assert np.max(np.abs(out[rate * 2:])) < 0.01


@pytest.mark.parametrize("with_cover", [True, False])
def test_m4b_soundtrack_preserves_chapters_and_optional_cover(tmp_path, with_cover):
    import json
    import subprocess

    from PIL import Image
    from services.ffmpeg_utils import find_ffprobe
    from services.longform_render import build_render_cmd

    ffmpeg, ffprobe = find_ffmpeg(), find_ffprobe()
    if not ffmpeg or not ffprobe:
        pytest.skip("ffmpeg and ffprobe required")

    voice = tmp_path / "voice.wav"
    voice.write_bytes(_wav_bytes(sec=1))
    concat = tmp_path / "files.txt"
    concat.write_text(f"file '{voice.as_posix()}'\n", encoding="utf-8")
    metadata = tmp_path / "book.ffmeta"
    metadata.write_text(
        ";FFMETADATA1\ntitle=My book\n[CHAPTER]\nTIMEBASE=1/1000\n"
        "START=0\nEND=1000\ntitle=Chapter one\n", encoding="utf-8",
    )
    cover = tmp_path / "cover.png"
    Image.new("RGB", (32, 32), (250, 130, 20)).save(cover)
    source, dest = tmp_path / "source.m4b", tmp_path / "mix.m4b"
    subprocess.run(build_render_cmd(
        ffmpeg, str(concat), str(metadata), str(source),
        cover_path=str(cover) if with_cover else None,
    ), check=True, capture_output=True)

    def probe(path):
        output = subprocess.run(
            [ffprobe, "-v", "error", "-show_format", "-show_streams", "-show_chapters",
             "-of", "json", str(path)], check=True, capture_output=True,
        )
        return json.loads(output.stdout)

    source_info = probe(source)
    assert any(stream["disposition"]["attached_pic"] for stream in source_info["streams"]) == with_cover
    subprocess.run(stories.soundtrack_command(
        ffmpeg, str(source), None, 0.25, [(str(voice), 0)], str(dest),
    ), check=True, capture_output=True)
    mixed = probe(dest)
    assert mixed["format"]["tags"]["title"] == "My book"
    assert mixed["chapters"][0]["tags"]["title"] == "Chapter one"
    assert any(stream["disposition"]["attached_pic"] for stream in mixed["streams"]) == with_cover
    if with_cover:
        def picture(path):
            return subprocess.run(
                [ffmpeg, "-v", "error", "-i", str(path), "-map", "0:v:0",
                 "-c:v", "copy", "-f", "image2pipe", "-"],
                check=True, capture_output=True,
            ).stdout
        assert picture(source) == picture(dest)


@pytest.mark.parametrize(("narration", "filename", "mime"), [
    ("story_sample.mp3", "soundtrack.mp3", "audio/mpeg"),
    ("audiobook_sample.m4b", "soundtrack.m4b", "audio/mp4"),
])
def test_soundtrack_uses_fixed_export_names(monkeypatch, narration, filename, mime, empty_history):
    from pathlib import Path
    from services import ffmpeg_utils

    outputs = []

    async def render(args):
        output = Path(args[-1])
        outputs.append(output)
        output.write_bytes(b"mixed")
        return 0, b"", b""

    monkeypatch.setattr(stories, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(stories, "soundtrack_sources", lambda body: (narration, "music.wav", []))
    monkeypatch.setattr(ffmpeg_utils, "probe_audio_duration", lambda path: 2.0)
    monkeypatch.setattr(ffmpeg_utils, "run_ffmpeg", render)
    client = TestClient(_app(), client=("127.0.0.1", 50000))
    response = client.post("/stories/soundtrack", json={"narration": narration, "music": "song"})
    assert response.status_code == 200, response.text
    assert response.content == b"mixed"
    assert response.headers["content-type"] == mime
    assert filename in response.headers["content-disposition"]
    assert outputs[0].name == filename
    assert not outputs[0].parent.exists()


def test_soundtrack_validates_all_prompts_before_generating(monkeypatch):
    from api.routers import sfx

    async def generate(_):
        pytest.fail("Started generation with an invalid pending cue")

    monkeypatch.setattr(sfx, "render_sfx", generate)
    client = TestClient(_app(), client=("127.0.0.1", 50000))
    response = client.post("/stories/soundtrack", json={
        "narration": "story_example.mp3",
        "effects": [
            {"prompt": "Rain", "seconds": 0},
            {"prompt": "Thunder", "seconds": 1, "duration": 999},
        ],
    })
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "sfx_bad_duration"


def test_soundtrack_command_restricts_every_input_even_with_custom_ffmpeg_path():
    from services.ffmpeg_utils import LOCAL_INPUT_PROTOCOLS, local_inputs_only

    cmd = stories.soundtrack_command(
        "/custom/media-tool", "narration.m4b", "music.wav", 0.25,
        [("rain.wav", 2), ("thunder.wav", 4)], "mix.m4b",
    )
    inputs = [index for index, arg in enumerate(cmd) if arg == "-i"]
    assert [cmd[index + 1] for index in inputs] == [
        "narration.m4b", "music.wav", "rain.wav", "thunder.wav",
    ]
    assert all(cmd[index - 2:index] == ["-protocol_whitelist", LOCAL_INPUT_PROTOCOLS] for index in inputs)
    assert cmd.count("-protocol_whitelist") == len(inputs)
    assert local_inputs_only(cmd, tool="ffmpeg") == cmd  # run_ffmpeg also applies the guard


def test_soundtrack_missing_duration_reports_media_tools_repair(monkeypatch, tmp_path, empty_history):
    from services import ffmpeg_utils

    narration = tmp_path / "story_fixture.mp3"
    narration.write_bytes(b"local narration")
    monkeypatch.setattr(stories, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(stories, "soundtrack_sources", lambda _body: (str(narration), "music.wav", []))
    monkeypatch.setattr(ffmpeg_utils, "find_ffprobe", lambda: None)
    client = TestClient(_app(), client=("127.0.0.1", 50000))
    response = client.post("/stories/soundtrack", json={"narration": narration.name, "music": "song"})
    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail["code"] == "soundtrack_probe_failed"
    assert "FFprobe" in detail["message"]
    assert "Audio tools" in detail["message"]
    assert "repair" in detail["message"].lower()
