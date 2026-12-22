import io
import shutil
import wave
import zipfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers import tools
from services import video_voice_swap


@pytest.fixture
def process(monkeypatch):
    binary = shutil.which("ffmpeg")
    if not binary:
        pytest.skip("ffmpeg required")
    monkeypatch.setattr("services.ffmpeg_utils.find_ffmpeg", lambda: binary)
    app = FastAPI()
    app.include_router(tools.router)
    app.dependency_overrides[tools.require_admin] = lambda: True
    data = io.BytesIO()
    with wave.open(data, "wb") as wav:
        wav.setparams((1, 2, 24000, 0, "NONE", ""))
        wav.writeframes(b"\x10\x00" * 24000)
    with TestClient(app) as client:
        yield lambda action: client.post("/tools/audio/" + action,
                                         files={"audio": ("clip.wav", data.getvalue())})


@pytest.mark.parametrize("action,signature", [("cleanup", b"RIFF"), ("wav", b"RIFF"),
                                               ("mp3", b"ID3"), ("flac", b"fLaC")])
def test_formats(process, action, signature):
    response = process(action)
    assert response.status_code == 200
    assert response.content.startswith(signature)


def test_stems(process, monkeypatch):
    monkeypatch.setattr(video_voice_swap, "separation_available", lambda: True)
    monkeypatch.setattr("api.routers.elevenlabs_compat.isolation_weights_cached", lambda: False)
    assert process("separate").status_code == 409
    monkeypatch.setattr("api.routers.elevenlabs_compat.isolation_weights_cached", lambda: True)

    async def split(track, workdir, *, offline):
        assert offline and Path(track).read_bytes().startswith(b"RIFF")
        background = Path(workdir) / "bed.wav"
        background.write_bytes(b"background")
        return track, background

    monkeypatch.setattr(video_voice_swap, "separate_vocals", split)
    with zipfile.ZipFile(io.BytesIO(process("separate").content)) as archive:
        assert archive.read("vocals.wav").startswith(b"RIFF")
        assert archive.read("background.wav") == b"background"
    assert process("unknown").status_code == 422


def test_inspect_upload_ignores_filename_and_rejects_non_media(monkeypatch):
    probe = shutil.which("ffprobe")
    if not probe:
        pytest.skip("ffprobe required")
    monkeypatch.setattr(tools, "find_ffprobe", lambda: probe)
    app = FastAPI()
    app.include_router(tools.router)
    app.dependency_overrides[tools.require_admin] = lambda: True
    data = io.BytesIO()
    with wave.open(data, "wb") as wav:
        wav.setparams((1, 2, 24000, 0, "NONE", ""))
        wav.writeframes(b"\x10\x00" * 24000)
    with TestClient(app) as client:
        path = "/tools/inspect"
        result = client.post(path, files={"media": ("../test.wav", data.getvalue())})
        assert result.status_code == 200
        info = result.json()
        assert "filename" not in info["format"]
        assert float(info["format"]["duration"]) == 1
        assert info["streams"][0]["sample_rate"] == "24000"
        assert info["streams"][0]["channels"] == 1
        assert info["streams"][0]["codec_name"] == "pcm_s16le"
        assert client.post(path, files={"media": ("bad.wav", b"not audio")}).status_code == 422
        assert client.post(path, json={"path": "/etc/hosts"}).status_code == 422


def test_four_stems_uses_cached_demucs_and_requires_complete_split(process, monkeypatch):
    monkeypatch.setattr(video_voice_swap, "separation_available", lambda: True)
    monkeypatch.setattr("api.routers.elevenlabs_compat.isolation_weights_cached", lambda: False)
    assert process("separate4").status_code == 409
    monkeypatch.setattr("api.routers.elevenlabs_compat.isolation_weights_cached", lambda: True)
    monkeypatch.setattr("services.model_manager.get_best_device", lambda: "cpu")
    names = ["vocals", "drums", "bass"]

    async def demucs(cmd, timeout, env):
        assert env["HF_HUB_OFFLINE"] == "1"
        assert "--two-stems" not in cmd
        assert cmd[cmd.index("-n") + 1] == "htdemucs"
        output = Path(cmd[cmd.index("-o") + 1]) / "htdemucs" / "track"
        output.mkdir(parents=True)
        for name in names:
            (output / f"{name}.wav").write_bytes(name.encode())
        return 0, b""

    monkeypatch.setattr(video_voice_swap, "_ffmpeg", demucs)
    assert process("separate4").status_code == 500
    names.append("other")
    with zipfile.ZipFile(io.BytesIO(process("separate4").content)) as archive:
        assert archive.namelist() == [f"{name}.wav" for name in names]
        for name in names:
            assert archive.read(f"{name}.wav") == name.encode()
