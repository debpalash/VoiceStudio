"""
Tools router — Phase 4.6 (ROADMAP.md).

Standalone utilities exposed as first-class endpoints, independent of the
dub pipeline. The Tools page UI consumes these. Headless CLI consumers
(omnivoice-dub) will share the same service layer.

Shipped today:

    POST /tools/probe       → ffprobe-style metadata for a native file path.
    POST /tools/inspect     → metadata for an explicitly selected upload.
    POST /tools/incremental → plan what segments need regenerating.
    POST /tools/direction   → parse a natural-language direction into tokens.
    POST /tools/rate-fit    → LLM-assisted slot-fit for translated text.

    POST /tools/audio/{action} → clean, convert or separate uploaded audio.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, File, UploadFile, Form
from fastapi.responses import FileResponse, Response
from starlette.background import BackgroundTask
from core.upload_copy import copy_upload
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from services import director, speech_rate, incremental
from services.ffmpeg_utils import find_ffprobe, run_ffmpeg, spawn_subprocess
from api.dependencies import require_admin, require_native_access
from core.path_security import UnsafePath, resolve_within

logger = logging.getLogger("omnivoice.tools")
router = APIRouter()

_UPLOAD_FORMATS = (
    "wav,mp3,flac,ogg,aac,aiff,mov,matroska,webm,avi,asf,mpeg,mpegts,ac3,opus,"
    "caf,amr,wv,ape,au,flv,mp4,m4a,3gp,3g2,mj2"
)


# ── Probe (ffprobe wrapper) ────────────────────────────────────────────────


class ProbeReq(BaseModel):
    path: str


@router.post("/tools/probe", dependencies=[Depends(require_native_access)])
async def probe(req: ProbeReq):
    target = os.path.realpath(os.path.expanduser(req.path))
    if not os.path.exists(target):
        raise HTTPException(
            status_code=404,
            detail="File not found. Provide an absolute path to an existing file.",
        )
    ffprobe = find_ffprobe()
    if not ffprobe:
        raise HTTPException(
            status_code=501,
            detail="ffprobe binary not available. Install system ffmpeg or re-run the setup.",
        )
    proc = await spawn_subprocess(
        ffprobe, "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", target,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise HTTPException(
            status_code=500,
            detail=f"ffprobe failed: {stderr.decode(errors='replace')[:400]}",
        )
    try:
        return json.loads(stdout.decode("utf-8"))
    except json.JSONDecodeError:
        return {"raw": stdout.decode("utf-8", errors="replace")}


@router.post("/tools/inspect", dependencies=[Depends(require_admin)])
async def inspect_upload(media: UploadFile = File(...)) -> dict:
    """Inspect only the uploaded bytes. Never interpret a client filename as a path."""
    ffprobe = find_ffprobe()
    if not ffprobe:
        raise HTTPException(501, "ffprobe")
    with tempfile.TemporaryDirectory(prefix="vs-inspect-") as directory:
        source = Path(directory) / "media"
        with source.open("wb") as output:
            await copy_upload(media, output)
        # Exclude playlist / redirect demuxers and private tags, including the
        # temporary filename. The shared runner also limits input protocols.
        entries = (
            "format=format_name,duration,size,bit_rate:"
            "stream=index,codec_type,codec_name,sample_rate,channels,channel_layout,"
            "bits_per_sample,width,height,avg_frame_rate,duration,bit_rate"
        )
        try:
            rc, data, _ = await run_ffmpeg([
                ffprobe, "-v", "error", "-print_format", "json",
                "-format_whitelist",
                _UPLOAD_FORMATS,
                "-show_entries", entries,
                str(source),
            ], timeout=60)
        except asyncio.TimeoutError as exc:
            raise HTTPException(504, "ffprobe") from exc
    if rc:
        raise HTTPException(422, "Unsupported media")
    info = json.loads(data)
    if not any(s.get("codec_type") in ("audio", "video") for s in info.get("streams", [])):
        raise HTTPException(422, "Unsupported media")
    return info


# ── Incremental plan (what needs regenerating) ─────────────────────────────


class IncrementalReq(BaseModel):
    segments: list[dict]
    stored_hashes: Optional[dict[str, str]] = None
    # P1.3 — the ACTIVE track's language code. When set, fingerprints are
    # scoped to that language (pass that language's stored hashes alongside);
    # omitted → legacy language-agnostic hashing, kept for old callers.
    lang: Optional[str] = None
    # Match DubRequest.language when speech language differs from the track
    # code (for example Auto speech stored in an en track).
    language: Optional[str] = None
    # Voice-identity mode the client will generate with (DubRequest.voice_match).
    # Only "consistent" changes the hash (per_line/omitted == legacy), so
    # flipping the Voice-match toggle marks every segment stale — the audio
    # really would come out with a different reference (#281 class).
    voice_match: Optional[str] = None


@router.post("/tools/incremental")
def plan_incremental(req: IncrementalReq):
    from services.pronunciation import speech_text_preparer

    # Quality-aware requests can inherit steps from the performance tier.
    # Clients that omit both keys keep their existing fingerprint behavior.
    def uses_profile_steps(seg: dict) -> bool:
        return seg.get("num_step") is None and ("num_step" in seg or "guidance_scale" in seg)

    from services.tts_backend import active_backend_id
    # The engine a dub renders with (runner applied), so the fingerprint's
    # spoken text and step count match it. Nothing is loaded.
    from services.omnivoice_runner import effective_engine_id

    active_engine = effective_engine_id(active_backend_id())
    profile_steps = None
    if any(uses_profile_steps(seg) for seg in req.segments):
        from services.performance_profiles import tts_defaults

        profile_steps = tts_defaults(active_engine).get("num_step", 16)
    prepare_text = speech_text_preparer(engine=active_engine)
    segments = []
    for seg in req.segments:
        prepared = {**seg, "text": prepare_text(
            seg.get("text") or "", seg.get("target_lang") or req.language or req.lang,
            profile_id=None if req.voice_match == "source_slice" else seg.get("profile_id"),
        )}
        if uses_profile_steps(seg):
            prepared["num_step"] = profile_steps
        segments.append(prepared)
    return incremental.plan_incremental(
        segments,
        stored_hashes=req.stored_hashes or {},
        track_lang=req.lang,
        voice_match=req.voice_match,
    )


# ── Directorial AI parse ───────────────────────────────────────────────────


class DirectionReq(BaseModel):
    text: str = Field(..., description="Natural-language direction, e.g. 'urgent and surprised'")


@router.post("/tools/direction", dependencies=[Depends(require_admin)])
def parse_direction(req: DirectionReq):
    d = director.parse(req.text)
    return {
        "tokens":          d.tokens,
        "instruct_prompt": d.instruct_prompt(),
        "translate_hint":  d.translate_hint(),
        "rate_bias":       d.rate_bias(),
        "method":          d.method,
        "error":           d.error,
        "taxonomy":        director.TAXONOMY,
    }


# ── Speech-rate fit ────────────────────────────────────────────────────────


class RateFitReq(BaseModel):
    text: str
    slot_seconds: float
    target_lang: str
    source_text: Optional[str] = None


@router.post("/tools/rate-fit", dependencies=[Depends(require_admin)])
def rate_fit(req: RateFitReq):
    return speech_rate.adjust_for_slot(
        req.text,
        slot_seconds=req.slot_seconds,
        target_lang=req.target_lang,
        source_text=req.source_text,
    )


# ── Audio effects presets ──────────────────────────────────────────────────


@router.get("/tools/effects")
def list_effects():
    """Return available audio effect presets (Broadcast, Cinematic, etc.)."""
    from services.audio_dsp import list_effect_presets
    return list_effect_presets()


# ── TTS Plugin SDK ─────────────────────────────────────────────────────────


@router.get("/tools/plugins")
def list_tts_plugins():
    """Return all registered TTS engine plugins and their availability."""
    from services.plugin_sdk import list_plugins
    return list_plugins()


# ── Video context analysis ─────────────────────────────────────────────────


@router.post("/tools/video-context/{job_id}", dependencies=[Depends(require_admin)])
async def analyse_video_context(job_id: str):
    """Analyse the source video's visual context for dubbing decisions.

    Returns per-segment mood, brightness, and complexity cues that
    can be used as TTS instruct hints.
    """
    import os
    from api.routers.dub_core import _get_job
    from core.config import DUB_DIR
    from services.video_context import analyse_video

    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", job_id or ""):
        raise HTTPException(status_code=400, detail="Invalid job id")
    try:
        job_dir = resolve_within(DUB_DIR, job_id)
    except UnsafePath as exc:
        raise HTTPException(status_code=400, detail="Invalid job id") from exc
    job = _get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    video_path = resolve_within(DUB_DIR, job_dir / "source.mp4")
    if not video_path.is_file():
        try:
            video_path = resolve_within(DUB_DIR, job.get("video_path", ""))
        except UnsafePath:
            return {"error": "Source video not found", "segments": {}}

    if not video_path.is_file():
        return {"error": "Source video not found", "segments": {}}

    segments = job.get("segments") or []
    ctx = await analyse_video(str(video_path), segments)
    return ctx.to_dict()


# Workflow audio is already synthetic. Re-mark after processing through the
# existing chokepoint rather than routing it through human mic cleanup.
def _decode_workflow_audio(data: bytes):
    import io
    import numpy as np
    import soundfile as sf
    import torch

    try:
        with sf.SoundFile(io.BytesIO(data)) as source:
            if source.format != "WAV" or source.channels not in (1, 2):
                raise ValueError("Expected mono or stereo WAV")
            if source.frames < 1 or source.frames * source.channels > 16_000_000:
                raise ValueError("Audio exceeds the processing limit")
            audio = source.read(dtype="float32", always_2d=True)
            rate = source.samplerate
        if not np.isfinite(audio).all():
            raise ValueError("Invalid audio samples")
        return torch.from_numpy(audio.T.copy()), rate
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=422, detail="Provide a valid WAV within the audio size limit.") from exc


def _encode_workflow_audio(audio, rate: int) -> bytes:
    import io
    from services.audio_io import _safe_soundfile_write

    output = io.BytesIO()
    _safe_soundfile_write(output, audio.detach().cpu().numpy().T, rate, format="WAV", subtype="PCM_16")
    return output.getvalue()


@router.post("/tools/normalize-speech", dependencies=[Depends(require_admin)])
async def normalize_workflow_speech(
    audio: UploadFile = File(...),
    target_dbfs: float = Form(-2.0, ge=-24.0, le=-1.0),
):
    """Peak-normalize synthetic speech; bounded and entirely local."""
    from services.audio_dsp import normalize_audio
    from services.watermark import mark_synthetic_async

    data = await audio.read(64 * 1024 * 1024 + 1)
    if len(data) > 64 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Audio exceeds 64 MiB.")
    waveform, rate = await run_in_threadpool(_decode_workflow_audio, data)
    waveform = await run_in_threadpool(normalize_audio, waveform, target_dBFS=target_dbfs)
    waveform = await mark_synthetic_async(waveform, rate, context="workflow.normalize")
    encoded = await run_in_threadpool(_encode_workflow_audio, waveform, rate)
    return Response(encoded, media_type="audio/wav")


def _pack_stems(path: Path, stems: tuple[str, ...]) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        names = ("vocals", "background") if len(stems) == 2 else ("vocals", "drums", "bass", "other")
        for stem, name in zip(stems, names, strict=True):
            archive.write(stem, f"{name}.wav")


_CLEANUP_SLOTS = asyncio.Semaphore(2)
_CLEANUP_MAX_BYTES = 512 * 1024 * 1024


@router.post("/tools/audio/{action}", dependencies=[Depends(require_admin)], response_class=FileResponse)
async def process_audio(
    action: Literal["cleanup", "separate", "separate4", "wav", "mp3", "flac"],
    audio: UploadFile = File(...),
    remove_hum: Annotated[bool, Form()] = False,
) -> FileResponse:
    """Process an uploaded recording locally. Source and results are temporary."""
    from services.ffmpeg_utils import find_ffmpeg, run_ffmpeg
    from services.video_voice_swap import separate_four_stems, separate_vocals, separation_available

    separating = action in ("separate", "separate4")
    if separating:
        from api.routers.elevenlabs_compat import isolation_weights_cached

        if not separation_available():
            raise HTTPException(409, "Demucs")
        if not await run_in_threadpool(isolation_weights_cached):
            raise HTTPException(409, "Demucs (htdemucs)")
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise HTTPException(503, "FFmpeg")
    temp = tempfile.TemporaryDirectory(prefix="vs-audio-")
    root = Path(temp.name)
    try:
        source = root / "upload"
        with source.open("wb") as output:
            await copy_upload(audio, output)
        result = root / {"mp3": "track.mp3", "flac": "track.flac"}.get(action, "track.wav")
        decoded = root / "filtered.wav" if action == "cleanup" else result
        options = {
            "cleanup": ["-fs", str(_CLEANUP_MAX_BYTES), "-af", "highpass=f=70,adeclick,afftdn=nr=12:tn=1"],
            "mp3": ["-ac", "2", "-b:a", "192k"],
        }
        if separating:
            options[action] = ["-ac", "2", "-ar", "44100"]
        try:
            rc, _, _ = await run_ffmpeg([
                ffmpeg, "-nostdin", "-loglevel", "error",
                "-format_whitelist", _UPLOAD_FORMATS, "-i", str(source),
                "-map", "0:a:0", "-map_metadata", "-1", *options.get(action, []), str(decoded),
            ])
        except asyncio.TimeoutError as exc:
            raise HTTPException(504, "FFmpeg") from exc
        if rc or not decoded.is_file() or not decoded.stat().st_size:
            raise HTTPException(422, "FFmpeg")
        if action == "cleanup":
            from services.speech_cleanup import finish_cleanup

            if decoded.stat().st_size >= _CLEANUP_MAX_BYTES:
                raise HTTPException(413, "FFmpeg")
            try:
                async with _CLEANUP_SLOTS:
                    await run_in_threadpool(finish_cleanup, decoded, result, remove_hum=remove_hum)
            except TimeoutError as exc:
                raise HTTPException(504, "FFmpeg") from exc
        if separating:
            stems = (
                await separate_four_stems(str(result), temp.name)
                if action == "separate4"
                else await separate_vocals(str(result), temp.name, offline=True)
            )
            if not stems:
                raise HTTPException(500, "Demucs")
            result = root / "stems.zip"
            await run_in_threadpool(_pack_stems, result, stems)
        return FileResponse(result, filename=result.name, background=BackgroundTask(temp.cleanup))
    except BaseException:
        temp.cleanup()
        raise
