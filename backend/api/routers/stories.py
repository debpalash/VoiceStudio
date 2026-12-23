"""Stories Editor backend — audio encoding.

The Stories Editor stitches its audiobook client-side (Web Audio → WAV). This
endpoint optionally transcodes that WAV to a compressed container (MP3/M4B/OGG)
via ffmpeg, so users can export a small shareable file. Encoding runs through
`spawn_subprocess` (the Windows-`--reload`-safe helper, #122/#175).
"""
import asyncio
import contextlib
import os
import re
import tempfile

from fastapi import APIRouter, Depends, UploadFile, File, Form, HTTPException, Request
from api.dependencies import consumer_generation, require_consumer_credential, require_consumer_reads_admin_writes
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from core.upload_copy import copy_upload
from services.ffmpeg_utils import find_ffmpeg, spawn_subprocess
from core.http_headers import content_disposition

router = APIRouter(dependencies=[Depends(require_consumer_reads_admin_writes)])

# format -> (ffmpeg audio codec, mime type, file extension). Strict whitelist so
# the operator-uploaded `format` can never inject arbitrary ffmpeg arguments.
_FORMATS = {
    "mp3": ("libmp3lame", "audio/mpeg", "mp3"),
    "m4b": ("aac", "audio/mp4", "m4b"),
    "ogg": ("libvorbis", "audio/ogg", "ogg"),
}


@router.post("/stories/encode")
@consumer_generation
async def stories_encode(
    file: UploadFile = File(...),
    format: str = Form("mp3"),
    bitrate: str = Form("192k"),
):
    """Transcode an uploaded WAV to MP3/M4B/OGG and return the encoded bytes.

    Provenance note (#1169): this endpoint is a pure TRANSCODER, not a
    synthesis producer — it never calls a TTS engine, so it must not call
    mark_synthetic (the upload may be arbitrary user audio, and marking human
    speech as synthetic would be wrong). Audio the Stories Editor stitched
    from VoiceStudio generations is already marked at its producing route, and
    the AudioSeal mark survives the lossy encode here.
    """
    fmt = (format or "mp3").lower()
    if fmt not in _FORMATS:
        raise HTTPException(status_code=400, detail=f"Unsupported format: {format}")
    codec, mime, ext = _FORMATS[fmt]
    if not re.match(r"^\d{2,3}k$", bitrate or ""):
        bitrate = "192k"

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise HTTPException(
            status_code=501,
            detail="ffmpeg not available. Install system ffmpeg or re-run the setup.",
        )

    in_path = out_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as f:
            in_path = f.name
            await copy_upload(file, f)
        out_path = f"{in_path[:-4]}.{ext}"
        proc = await spawn_subprocess(
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-i", in_path, "-c:a", codec, "-b:a", bitrate, out_path,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        if proc.returncode != 0 or not os.path.exists(out_path):
            detail = (stderr.decode(errors="replace") if stderr else "") or "encode failed"
            raise HTTPException(status_code=500, detail=detail[:300])
        with open(out_path, "rb") as fh:
            encoded = fh.read()
        return Response(
            content=encoded,
            media_type=mime,
            headers={"Content-Disposition": content_disposition(f"story.{ext}")},
        )
    finally:
        for p in (in_path, out_path):
            if p and os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass


# The desktop export IPC and browser currently save complete byte buffers.
# Keep one export bounded until those paths support streaming downloads.
_MAX_SOUNDTRACK_SECONDS = 7200
_MAX_SOUNDTRACK_BYTES = 192 * 1024 * 1024


class SoundCue(BaseModel):
    track_id: str = Field(min_length=1, max_length=120)
    seconds: float = Field(ge=0, le=_MAX_SOUNDTRACK_SECONDS)


class Soundtrack(BaseModel):
    narration: str = Field(pattern=r"^(story|audiobook)_[A-Za-z0-9_-]{1,64}\.(mp3|m4b)$")
    music: str | None = Field(None, max_length=120)
    music_gain: float = Field(0.25, ge=0, le=1)
    effects: list[SoundCue] = Field(default_factory=list, max_length=50)


def soundtrack_command(ffmpeg: str, narration: str, music: str | None,
                       music_gain: float, effects: list[tuple[str, float]], dest: str) -> list[str]:
    """Loop and duck the bed under narration, then overlay timed effects."""
    cmd = [ffmpeg, "-nostdin", "-v", "error", "-i", narration]
    stereo = "aresample=48000,aformat=channel_layouts=stereo"
    filters = [f"[0:a]{stereo}[voice]"]
    tracks = ["[voice]"]
    index = 1
    if music:
        cmd.extend(["-stream_loop", "-1", "-i", music])
        filters.extend([
            "[voice]asplit=2[narration][voice_side];[voice_side]apad[sidechain]",
            f"[{index}:a]{stereo},volume={music_gain:g}[bed]",
            "[bed][sidechain]sidechaincompress=threshold=0.025:ratio=8:attack=15:release=350[ducked]",
        ])
        tracks = ["[narration]", "[ducked]"]
        index += 1
    for offset, (path, seconds) in enumerate(effects):
        cmd.extend(["-i", path])
        label = f"effect{offset}"
        filters.append(f"[{index + offset}:a]{stereo},volume=0.35[{label}audio]")
        if seconds > 0:
            # adelay allocates a delay buffer proportional to the timestamp.
            # Stream silence instead so a cue late in a book stays bounded.
            filters.extend([
                f"anullsrc=r=48000:cl=stereo:d={seconds:.3f}[{label}silence]",
                f"[{label}silence][{label}audio]concat=n=2:v=0:a=1[{label}]",
            ])
            tracks.append(f"[{label}]")
        else:
            tracks.append(f"[{label}audio]")
    filters.append(
        f"{''.join(tracks)}amix=inputs={len(tracks)}:duration=first:normalize=0,"
        "alimiter=level=false:limit=0.98:latency=1[out]"
    )
    # Preserve narration metadata and chapters. The generated M4B's only
    # video stream, when present, is its attached cover. Copy it intact.
    cmd.extend(["-filter_complex", ";".join(filters), "-map", "[out]",
                "-map_metadata", "0", "-map_chapters", "0"])
    if dest.endswith(".mp3"):
        cmd.extend(["-c:a", "libmp3lame", "-b:a", "192k"])
    else:
        cmd.extend(["-map", "0:v:0?", "-c:v", "copy", "-disposition:v", "attached_pic",
                    "-c:a", "aac", "-b:a", "192k"])
    return cmd + [dest]


def soundtrack_sources(body: Soundtrack):
    from api.routers.generation import _safe_output_path
    from api.routers.music import export_source
    from core.db import db_conn

    narration = _safe_output_path(body.narration)
    if not narration or not os.path.isfile(narration):
        raise HTTPException(404, "Narration audio not found")
    music = str(export_source(body.music)[0]) if body.music else None
    effects = []
    if body.effects:
        with db_conn() as conn:
            for cue in body.effects:
                row = conn.execute(
                    "SELECT audio_path FROM generation_history WHERE id=? AND mode='sfx'", (cue.track_id,)
                ).fetchone()
                path = _safe_output_path(row["audio_path"]) if row else None
                if not path or not os.path.isfile(path):
                    raise HTTPException(404, "Sound effect not found")
                effects.append((path, cue.seconds))
    return narration, music, effects


@router.post("/stories/soundtrack", response_class=FileResponse,
             dependencies=[Depends(require_consumer_credential)])
@consumer_generation
async def stories_soundtrack(body: Soundtrack, request: Request):
    """Export a dialogue-aware soundtrack without replacing the narration."""
    from services.ffmpeg_utils import probe_audio_duration, run_ffmpeg
    from starlette.background import BackgroundTask

    if not body.music and not body.effects:
        raise HTTPException(422, "Choose music or sound effects")
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise HTTPException(503, "FFmpeg is required for soundtrack mixing")
    narration, music, effects = await asyncio.to_thread(soundtrack_sources, body)
    seconds = await asyncio.to_thread(probe_audio_duration, narration)
    if not seconds or seconds > _MAX_SOUNDTRACK_SECONDS:
        raise HTTPException(422, "Soundtrack exports require narration up to two hours.")
    if any(cue.seconds >= seconds for cue in body.effects):
        raise HTTPException(422, "Every sound effect must start within the narration.")
    folder = tempfile.TemporaryDirectory(prefix="vs-soundtrack-")
    # User input selects a format, never a component of the output path.
    if body.narration.endswith(".mp3"):
        filename, mime = "soundtrack.mp3", "audio/mpeg"
    else:
        filename, mime = "soundtrack.m4b", "audio/mp4"
    path = os.path.join(folder.name, filename)
    job = asyncio.create_task(run_ffmpeg(soundtrack_command(
        ffmpeg, narration, music, body.music_gain, effects, path,
    )))
    try:
        while not job.done():
            if await request.is_disconnected():
                raise HTTPException(499, "Client disconnected")
            await asyncio.wait({job}, timeout=0.5)
        code, _, _ = job.result()
        if code or not os.path.isfile(path):
            raise HTTPException(500, "Soundtrack mixing failed")
        if os.path.getsize(path) > _MAX_SOUNDTRACK_BYTES:
            raise HTTPException(413, "Soundtrack export is too large.")
        return FileResponse(
            path, media_type=mime, filename=filename, background=BackgroundTask(folder.cleanup),
        )
    except BaseException:
        if not job.done():
            job.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await job
        folder.cleanup()
        raise
