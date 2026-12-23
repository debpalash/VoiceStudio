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
        yield lambda action, **options: client.post("/tools/audio/" + action, data=options,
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


def test_cleanup_preserves_pauses_and_softens_breaths_clicks_and_room_tails(monkeypatch):
    import numpy as np
    import soundfile as sf

    binary = shutil.which("ffmpeg")
    if not binary:
        pytest.skip("ffmpeg required")
    monkeypatch.setattr("services.ffmpeg_utils.find_ffmpeg", lambda: binary)
    rate = 24000
    rng = np.random.default_rng(12)
    tone = 0.05 * np.sin(np.arange(rate) * (2 * np.pi * 220 / rate))
    pause = np.zeros(rate)
    pause[:4800] = tone[:4800] * np.linspace(.18, 0, 4800)
    pause[9600:14400] = rng.normal(0, .004, 4800)
    source = np.concatenate([np.zeros(rate), tone, pause, tone, np.zeros(rate)])
    source[rate + rate // 2] = .98
    data = io.BytesIO()
    sf.write(data, source, rate, format="WAV")
    app = FastAPI()
    app.include_router(tools.router)
    app.dependency_overrides[tools.require_admin] = lambda: True
    with TestClient(app) as client:
        response = client.post("/tools/audio/cleanup", files={"audio": ("raw.wav", data.getvalue())})
    assert response.status_code == 200
    cleaned, sr = sf.read(io.BytesIO(response.content))
    assert sr == rate
    assert 3 < len(cleaned) / rate < 3.5
    start = np.flatnonzero(abs(cleaned) > .025)[0]
    voice = cleaned[start + 2400:start + 20000]
    gap = cleaned[start + rate:start + 2 * rate]
    assert .07 < voice.std() < .16
    assert np.max(abs(voice)) < .38
    assert gap[1800:4200].std() < voice.std() * .06
    assert gap[10500:13500].std() < voice.std() * .055
    assert cleaned[start + 2 * rate + 3000:start + 2 * rate + 17000].std() > .07


@pytest.mark.parametrize("silent", [True, False])
def test_cleanup_links_stereo_channels_and_handles_partial_frames(tmp_path, silent):
    import numpy as np
    import soundfile as sf

    from services.speech_cleanup import finish_cleanup

    samples = np.zeros(48007) if silent else np.sin(np.arange(48007) * 0.1) * 0.8
    source = tmp_path / "source.wav"
    dest = tmp_path / "dest.wav"
    sf.write(source, np.column_stack((samples, -samples / 2)), 16000)
    finish_cleanup(source, dest)
    output, rate = sf.read(dest)
    assert rate == 16000
    assert output.shape == (len(samples), 2)
    assert np.allclose(output[:, 0], -2 * output[:, 1], atol=0.0002)
    assert np.max(np.abs(output)) == 0 if silent else 0.12 < np.max(np.abs(output)) < 0.2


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


def test_cleanup_skips_mains_filter_until_requested(process, monkeypatch):
    from services import speech_cleanup

    checks = []

    def detect(source, destination):
        checks.append(source.name)
        return False

    monkeypatch.setattr(speech_cleanup, "remove_mains_hum", detect)
    original = process("cleanup")
    assert original.status_code == 200
    assert process("cleanup", remove_hum="false").content == original.content
    assert checks == []
    assert process("cleanup", remove_hum="true").content == original.content
    assert len(checks) == 1
