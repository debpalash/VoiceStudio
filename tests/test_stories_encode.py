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


def test_soundtrack_rejects_cues_outside_narration(monkeypatch):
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
