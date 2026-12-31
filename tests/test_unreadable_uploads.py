"""A file that is not audio is refused where it is uploaded.

Found by sending broken files to every upload route of a running engine: the
gallery stored them as clips, /clean-audio answered 200 with the broken file, the
watermark check only pointed at the log, and /stories/encode returned FFmpeg's
output, which names the user's folders.
"""
from __future__ import annotations

import importlib
import io
import struct
import wave

import pytest


def _wav() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as clip:
        clip.setparams((1, 2, 16000, 0, "NONE", ""))
        clip.writeframes(struct.pack("<h", 900) * 16000)
    return buffer.getvalue()


BROKEN = {"empty": b"", "text": b"hello, this is text\n", "header-only": _wav()[:44]}


@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    app = importlib.import_module("main").app
    importlib.import_module("core.db").init_db()
    gallery = importlib.import_module("api.routers.gallery")
    gallery._init_gallery_db()
    monkeypatch.setattr(gallery, "VOICE_GALLERY_DIR", tmp_path / "gallery")
    (tmp_path / "gallery").mkdir()
    monkeypatch.setattr(importlib.import_module("api.routers.watermark"), "_check_available", lambda: True)
    return TestClient(app, client=("127.0.0.1", 50000), raise_server_exceptions=False)


@pytest.mark.parametrize("content", BROKEN.values(), ids=BROKEN)
@pytest.mark.parametrize("path, field, form", [
    ("/gallery/upload", "audio", {"name": "clip"}),
    ("/clean-audio", "audio", {}),
    ("/watermark/detect", "file", {}),
    ("/stories/encode", "file", {"format": "mp3"}),
])
def test_a_file_that_is_not_audio_is_refused(client, tmp_path, path, field, form, content):
    response = client.post(path, data=form, files={field: ("clip.wav", content, "audio/wav")})
    assert response.status_code == 422, response.text
    assert "could not be read as audio" in response.text
    assert not list((tmp_path / "gallery").iterdir())


def test_a_real_clip_is_still_stored(client, tmp_path):
    response = client.post(
        "/gallery/upload", data={"name": "clip"}, files={"audio": ("clip.wav", _wav(), "audio/wav")})
    assert response.status_code == 200, response.text
    assert len(list((tmp_path / "gallery").iterdir())) == 1


@pytest.mark.parametrize("output, topic", [
    (b"Error opening output file /Users/jane/x.mp3.", None),
    (b"av_interleaved_write_frame(): No space left on device", "DISK_FULL"),
])
def test_a_failed_story_export_does_not_show_ffmpegs_output(client, monkeypatch, output, topic):
    stories = importlib.import_module("api.routers.stories")

    class Failed:
        returncode = 1

        async def communicate(self):
            return b"", output

    async def spawn(*_args, **_kwargs):
        return Failed()

    monkeypatch.setattr(stories, "spawn_subprocess", spawn)
    response = client.post(
        "/stories/encode", data={"format": "mp3"}, files={"file": ("s.wav", _wav(), "audio/wav")})
    assert response.status_code == 500
    assert "jane" not in response.text and "av_interleaved" not in response.text
    assert response.json().get("docs_topic") == topic


@pytest.mark.parametrize("path, field, form", [
    ("/gallery/upload", "audio", {"name": "clip"}),
    ("/clean-audio", "audio", {}),
    ("/watermark/detect", "file", {}),
    ("/stories/encode", "file", {"format": "mp3"}),
])
def test_a_video_without_sound_is_refused(client, tmp_path, path, field, form):
    import subprocess

    from services.ffmpeg_utils import find_ffmpeg

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        pytest.skip("needs FFmpeg to make the video")
    video = tmp_path / "silent.mp4"
    subprocess.run(
        [ffmpeg, "-loglevel", "error", "-f", "lavfi", "-i", "color=d=1:s=64x64", "-c:v", "mpeg4", str(video)],
        check=True, stdin=subprocess.DEVNULL, timeout=60)
    response = client.post(path, data=form, files={field: ("clip.m4a", video.read_bytes(), "audio/mp4")})
    assert response.status_code == 422, response.text
    assert "log for details" not in response.text
    assert not list((tmp_path / "gallery").iterdir())
