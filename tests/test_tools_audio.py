def test_audio_conversion_restricts_input_demuxers(monkeypatch):
    import asyncio
    import io
    from fastapi import UploadFile
    from api.routers import tools
    from services import ffmpeg_utils

    async def convert(args):
        assert args.index("-format_whitelist") < args.index("-i")
        formats = args[args.index("-format_whitelist") + 1].split(",")
        assert "wav" in formats and "hls" not in formats and "concat" not in formats
        tools.Path(args[-1]).write_bytes(b"audio")
        return 0, "", ""

    monkeypatch.setattr(ffmpeg_utils, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(ffmpeg_utils, "run_ffmpeg", convert)
    result = asyncio.run(tools.process_audio("mp3", UploadFile(io.BytesIO(b"audio"))))
    assert result.filename == "track.mp3"
    asyncio.run(result.background())


def test_separation_distinguishes_package_from_model_weights(monkeypatch):
    import asyncio
    import io
    import pytest
    from fastapi import HTTPException, UploadFile
    from api.routers import elevenlabs_compat, tools
    from services import video_voice_swap

    monkeypatch.setattr(elevenlabs_compat, "isolation_weights_cached", lambda: False)
    for installed, expected in [(False, "Demucs"), (True, "Demucs (htdemucs)")]:
        monkeypatch.setattr(video_voice_swap, "separation_available", lambda: installed)
        with pytest.raises(HTTPException) as exc:
            asyncio.run(tools.process_audio("separate", UploadFile(io.BytesIO(b"audio"))))
        assert exc.value.status_code == 409
        assert exc.value.detail == expected
