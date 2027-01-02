"""The MP3 export must not leave its intermediate files behind in exports/.

`dub_download_mp3` mixes the background bed into a timestamped `mixed_mp3_<stamp>.wav`
and encodes that into `dubbed_<stamp>.mp3` inside the job's exports folder.
The full-size PCM WAV was never deleted, and a failed encode left its partial
MP3 in exports too. Keep the intermediate work in a private per-request
directory and publish only a finished MP3, as the exported file itself.
"""
from __future__ import annotations

import asyncio
import importlib
import struct
import uuid
import wave
from pathlib import Path
from unittest.mock import patch

import pytest


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIVOICE_DATA_DIR", str(tmp_path))
    import core.config as _cfg
    importlib.reload(_cfg)
    import core.tasks as _tasks
    importlib.reload(_tasks)
    from api.routers import dub_core as _dc
    importlib.reload(_dc)
    from api.routers import dub_export as _dx
    importlib.reload(_dx)
    import main as _main
    importlib.reload(_main)
    import services.dub_background as background

    async def fake_background(source, separated, *args):
        return separated

    monkeypatch.setattr(background, "surgical_background", fake_background)
    from fastapi.testclient import TestClient

    # No `with`: the tests seed their own jobs and replace ffmpeg, so running
    # the app lifespan would only start unrelated background services.
    yield TestClient(_main.app, client=("127.0.0.1", 50000)), _dc, _dx, tmp_path


def _make_wav(path: Path, seconds: float = 0.5, sr: int = 16000) -> None:
    n = int(seconds * sr)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{n}h", *([0] * n)))


def _seed(dc, tmp: Path):
    job_id = f"mp3_{uuid.uuid4().hex[:8]}"
    job_dir = tmp / "dub_jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    track = job_dir / "dubbed_es.wav"
    _make_wav(track)
    bg = job_dir / "no_vocals.wav"
    _make_wav(bg)
    video = job_dir / "original.mp4"
    video.write_bytes(b"\x00" * 16)
    dc._dub_jobs[job_id] = {
        "video_path": str(video),
        "audio_path": str(track),
        "no_vocals_path": str(bg),
        "duration": 0.5,
        "filename": "clip.mp4",
        "segments": [{"start": 0.0, "end": 0.5}],
        "dubbed_tracks": {"es": {"path": str(track), "language": "Spanish", "language_code": "es"}},
        "scene_cuts": [],
    }
    return job_id, job_dir


def _output_of(cmd):
    """The output path is the last argument in every ffmpeg command here."""
    return cmd[-1] if isinstance(cmd[-1], str) else None


def test_mp3_export_leaves_no_mixed_wav_after_success(app_client):
    client, dc, dx, tmp = app_client
    job_id, job_dir = _seed(dc, tmp)
    exports = job_dir / "exports"

    async def run(cmd, **_):
        out = _output_of(cmd)
        if out.endswith(".wav"):
            Path(out).write_bytes(b"RIFF" + b"\x00" * 800)
        else:
            Path(out).write_bytes(b"ID3FAKEMP3")
        return 0, b"", b""

    with (
        patch.object(dx, "find_ffmpeg", return_value="ffmpeg"),
        patch.object(dx, "run_ffmpeg", new=run),
    ):
        response = client.get(f"/dub/download-mp3/{job_id}", params={"lang": "es"})

    assert response.status_code == 200, response.text
    assert response.content == b"ID3FAKEMP3"
    # Only the finished MP3 is published; the uncompressed mixed WAV is gone.
    assert not list(exports.glob("mixed_mp3_*.wav")), list(exports.iterdir())
    assert not list(exports.glob("mixed_*.wav")), list(exports.iterdir())
    assert [p.name for p in exports.iterdir() if p.is_file()] == [
        p.name for p in exports.glob("dubbed_*.mp3")
    ]
    assert not [p for p in exports.iterdir() if p.is_dir()], "no work directory left behind"


def test_failed_mp3_encode_publishes_nothing(app_client):
    client, dc, dx, tmp = app_client
    job_id, job_dir = _seed(dc, tmp)
    exports = job_dir / "exports"

    async def run(cmd, **_):
        out = _output_of(cmd)
        if out.endswith(".wav"):
            Path(out).write_bytes(b"RIFF" + b"\x00" * 800)
            return 0, b"", b""
        Path(out).write_bytes(b"partial")
        return 1, b"", b"encode failed"

    with (
        patch.object(dx, "find_ffmpeg", return_value="ffmpeg"),
        patch.object(dx, "run_ffmpeg", new=run),
    ):
        response = client.get(f"/dub/download-mp3/{job_id}", params={"lang": "es"})

    assert response.status_code == 500
    assert list(exports.iterdir()) == [], list(exports.iterdir())


def test_failed_background_mix_leaves_nothing_behind(app_client):
    client, dc, dx, tmp = app_client
    job_id, job_dir = _seed(dc, tmp)
    exports = job_dir / "exports"

    calls = []

    async def run(cmd, **_):
        out = _output_of(cmd)
        calls.append(out)
        if out.endswith(".wav"):
            Path(out).write_bytes(b"RIFF" + b"\x00" * 800)
            return 1, b"", b"mix failed"
        return 0, b"", b""

    with (
        patch.object(dx, "find_ffmpeg", return_value="ffmpeg"),
        patch.object(dx, "run_ffmpeg", new=run),
    ):
        response = client.get(f"/dub/download-mp3/{job_id}", params={"lang": "es"})

    assert response.status_code == 500
    assert list(exports.iterdir()) == [], list(exports.iterdir())
    # Only the failed mix ran; the encoder must not start after it.
    assert calls and all(call.endswith(".wav") for call in calls), calls


def test_cancelled_mp3_export_leaves_nothing_behind(app_client):
    client, dc, dx, tmp = app_client
    job_id, job_dir = _seed(dc, tmp)
    exports = job_dir / "exports"

    async def run(cmd, **_):
        out = _output_of(cmd)
        Path(out).write_bytes(b"partial")
        raise asyncio.CancelledError()

    with (
        patch.object(dx, "find_ffmpeg", return_value="ffmpeg"),
        patch.object(dx, "run_ffmpeg", new=run),
    ):
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(dx.dub_download_mp3(job_id, lang="es", preserve_bg=True,
                                            save_authorization="", bitrate="192k"))

    assert list(exports.iterdir()) == [], list(exports.iterdir())
