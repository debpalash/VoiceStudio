"""Voice conversion uses the shared upload demuxers for ordinary local audio."""
from __future__ import annotations

import subprocess
import wave

import numpy as np
import pytest


@pytest.mark.asyncio
async def test_decode_mono_applies_the_shared_upload_format_whitelist(monkeypatch):
    from api.routers import tools
    from services import ffmpeg_utils, voice_conversion

    captured = []
    pcm = np.array([0.1, -0.2, 0.3], dtype="<f4")
    monkeypatch.setattr(ffmpeg_utils, "find_ffmpeg", lambda: "/app/ffmpeg")

    async def run(cmd, **kwargs):
        captured.extend(cmd)
        assert kwargs["timeout"] == 300.0
        return 0, pcm.tobytes(), b""

    monkeypatch.setattr(ffmpeg_utils, "run_ffmpeg", run)
    result = await voice_conversion.decode_mono("voice.wav", 24000, max_s=0.5)
    input_arg = captured.index("-i")
    assert captured[input_arg - 2:input_arg] == ["-format_whitelist", tools._UPLOAD_FORMATS]
    assert captured.count("-format_whitelist") == 1
    assert captured[input_arg + 1] == "voice.wav"
    assert captured[captured.index("-t") + 1] == "0.500"
    np.testing.assert_array_equal(result, pcm)


@pytest.mark.asyncio
@pytest.mark.parametrize(("suffix", "codec"), [
    ("wav", None),
    ("w64", "pcm_s16le"),
    ("tta", "tta"),
    ("voc", "pcm_u8"),
    ("mp3", "libmp3lame"),
    ("m4a", "aac"),
    ("flac", "flac"),
    ("ogg", "libvorbis"),
    ("opus", "libopus"),
    ("aac", "aac"),
    ("aiff", "pcm_s16be"),
    ("webm", "libopus"),
])
async def test_decode_mono_accepts_advertised_audio_formats(tmp_path, suffix, codec):
    from services import ffmpeg_utils, voice_conversion

    ffmpeg = ffmpeg_utils.find_ffmpeg()
    if not ffmpeg:
        pytest.skip("FFmpeg unavailable")
    source = tmp_path / "source.wav"
    rate = 24000
    tone = (np.sin(2 * np.pi * 440 * np.arange(rate) / rate) * 8192).astype("<i2")
    with wave.open(str(source), "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", ""))
        wav.writeframes(tone.tobytes())
    if codec is not None:
        target = tmp_path / f"source.{suffix}"
        encoded = subprocess.run(
            [ffmpeg, "-nostdin", "-v", "error", "-i", str(source), "-c:a", codec, str(target)],
            capture_output=True, timeout=30,
        )
        if encoded.returncode and b"Unknown encoder" in encoded.stderr:
            pytest.skip(f"{codec} encoder unavailable in installed FFmpeg")
        assert encoded.returncode == 0, encoded.stderr.decode(errors="replace")
        source = target

    result = await voice_conversion.decode_mono(str(source), rate, max_s=0.2)
    assert result.dtype == np.float32
    assert result.shape == (rate // 5,)
    assert np.isfinite(result).all()
    assert np.max(np.abs(result)) > 0.01


def test_upload_demuxers_cover_the_audio_picker():
    """FFmpeg reports container names, which may differ from file suffixes."""
    from core.media_types import AUDIO_EXTS
    from services.ffmpeg_utils import UPLOAD_FORMATS

    aliases = {
        "wav": "wave rf64 bwf",
        "mp3": "mp1 mp2 mpa",
        "mov": "m4b m4r 3ga",
        "aac": "adts",
        "ogg": "oga spx opus",
        "asf": "wma",
        "aiff": "aif aifc",
        "amr": "awb",
        "matroska": "weba mka",
        "eac3": "ec3",
        "truehd": "thd",
        "au": "snd",
        "rm": "ra",
        "iff": "dff",
    }
    formats = set(UPLOAD_FORMATS.split(","))
    extensions = formats | {ext for fmt, names in aliases.items() if fmt in formats for ext in names.split()}
    assert AUDIO_EXTS <= {"." + ext for ext in extensions}
    assert not formats.intersection({"hls", "dash", "concat", "sdp", "webm_dash_manifest"})
