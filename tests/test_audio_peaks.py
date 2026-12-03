"""GET /audio-peaks/<name>: a saved output's waveform outline for the Stories timeline."""
import io
import math
import os
import struct
import wave

os.environ.setdefault("OMNIVOICE_MODEL", "test")
os.environ.setdefault("OMNIVOICE_DISABLE_FILE_LOG", "1")

import pytest


def _wav(seconds=2.0, rate=24000):
    # Silence for the first half, a tone for the second.
    frames = int(seconds * rate)
    samples = [
        0 if i < frames // 2 else int(16000 * math.sin(i * 2 * math.pi * 220 / rate))
        for i in range(frames)
    ]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buf.getvalue()


def _client(monkeypatch, outputs):
    from api.routers import generation
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.setattr(generation, "OUTPUTS_DIR", str(outputs))
    generation._peaks_cache.clear()
    app = FastAPI()
    app.include_router(generation.router)
    return TestClient(app)


def test_peaks_from_pcm_scales_each_bucket_to_the_loudest():
    from services.audio_io import PEAKS_SAMPLE_RATE, peaks_from_pcm

    pcm = struct.pack("<6h", 0, 0, 100, -200, 1000, -32768)
    result = peaks_from_pcm(pcm, 3)
    assert result == {"duration": 6 / PEAKS_SAMPLE_RATE, "peaks": [0, 1, 100]}
    assert peaks_from_pcm(b"", 10) == {"duration": 0, "peaks": []}
    # More buckets than samples: one per sample.
    assert len(peaks_from_pcm(pcm, 50)["peaks"]) == 6


def test_peaks_outline_a_saved_render(monkeypatch, tmp_path):
    from services.ffmpeg_utils import find_ffmpeg

    if not find_ffmpeg():
        pytest.skip("ffmpeg is not installed")
    (tmp_path / "story_ab12.wav").write_bytes(_wav())
    client = _client(monkeypatch, tmp_path)
    response = client.get("/audio-peaks/story_ab12.wav", params={"buckets": 20})
    assert response.status_code == 200
    body = response.json()
    assert body["duration"] == pytest.approx(2.0, abs=0.05)
    assert len(body["peaks"]) == 20
    assert max(body["peaks"][:9]) <= 2  # silent half
    assert min(body["peaks"][11:]) >= 50  # tone half
    assert client.get("/audio-peaks/story_ab12.wav", params={"buckets": 20}).json() == body


def test_peaks_reject_missing_and_escaping_names(monkeypatch, tmp_path):
    client = _client(monkeypatch, tmp_path)
    assert client.get("/audio-peaks/missing.wav").status_code == 404
    assert client.get("/audio-peaks/..%2Fsecret.wav").status_code == 404
    assert client.get("/audio-peaks/a.wav", params={"buckets": 0}).status_code == 422


def test_peaks_decoder_failure_is_service_unavailable(monkeypatch, tmp_path):
    from services import audio_io

    async def fail(*_args, **_kwargs):
        raise RuntimeError("Waveform encoding failed: bad input")

    monkeypatch.setattr(audio_io, "_encode_with_ffmpeg", fail)
    (tmp_path / "x.wav").write_bytes(_wav(0.1))
    response = _client(monkeypatch, tmp_path).get("/audio-peaks/x.wav")
    assert response.status_code == 503
    assert "Waveform" in response.json()["detail"]
