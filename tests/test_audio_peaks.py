"""GET /audio-peaks/<name>: a saved output's waveform outline for the Stories timeline."""
import io
import math
import os
import struct
import wave

os.environ.setdefault("OMNIVOICE_MODEL", "test")
os.environ.setdefault("OMNIVOICE_DISABLE_FILE_LOG", "1")

import pytest


def _wav(seconds=2.0, rate=24000, first=None, second=220):
    # Silence (or a ``first`` tone) for the first half, a ``second`` tone after.
    frames = int(seconds * rate)
    tone = lambda hz, i: int(16000 * math.sin(i * 2 * math.pi * hz / rate)) if hz else 0
    samples = [tone(first if i < frames // 2 else second, i) for i in range(frames)]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buf.getvalue()


def _client(monkeypatch, outputs, consumer=True):
    from api.dependencies import require_consumer
    from api.routers import generation
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.setattr(generation, "OUTPUTS_DIR", str(outputs))
    generation._peaks_cache.clear()
    app = FastAPI()
    app.include_router(generation.router)
    if consumer:
        app.dependency_overrides[require_consumer] = lambda: None
    return TestClient(app)


def test_peaks_need_the_consumer_tier(monkeypatch, tmp_path):
    # Decoding a render is real work, so an unauthorised caller can't start it.
    (tmp_path / "story_ab12.wav").write_bytes(_wav())
    client = _client(monkeypatch, tmp_path, consumer=False)
    assert client.get("/audio-peaks/story_ab12.wav").status_code in (401, 403)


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


def test_peaks_draw_high_frequencies_as_loud_as_low_ones(monkeypatch, tmp_path):
    from services.ffmpeg_utils import find_ffmpeg

    if not find_ffmpeg():
        pytest.skip("ffmpeg is not installed")
    # Equally loud halves: a low hum, then a 2 kHz tone that 1 kHz audio can't carry.
    (tmp_path / "story_hf.wav").write_bytes(_wav(first=220, second=2000))
    body = _client(monkeypatch, tmp_path).get(
        "/audio-peaks/story_hf.wav", params={"buckets": 20},
    ).json()
    assert min(body["peaks"][11:]) >= 30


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
