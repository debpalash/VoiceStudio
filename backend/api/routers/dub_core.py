import hashlib
import json
import os
import posixpath
import re
import errno
import functools
import uuid
import asyncio
import logging
import shutil
import subprocess
import tempfile
import time
from urllib.parse import urlsplit
import soundfile as sf
import torch
from typing import Optional
from fastapi import Request, Depends, Query
from fastapi import APIRouter, File, Form, UploadFile, HTTPException
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse

from api.dependencies import consumer_generation, require_admin, require_consumer_credential, require_consumer_reads_admin_writes
from core.db import db_conn
from core.config import PREVIEW_DIR
from core.tasks import task_manager
from core.logging_utils import log_safe
from core.media_types import AUDIO_EXTS, MEDIA_EXTS, media_extension, media_upload_suffix, unsupported_media_detail
from core.url_safety import UnsafeURLError, check_public_url, is_manifest_file, is_manifest_head
from core.failure import InvalidMediaFileError
from core import event_bus
from schemas.requests import (
    CleanupSegmentsRequest, DubAttachStemsRequest, DubForkRequest, DubForkResponse, DubIngestUrlRequest, ParseSubtitleTextRequest,
    TranscriptSyncRequest,
)
from services.srt_parser import CUE_SOURCE_FIELDS, CUE_SOURCE_ID, vouch_cue_source
from services.dub_language import (
    DUB_SOURCE_LANG_CODES as _DUB_SOURCE_LANG_CODES,
    asr_source_language,
    detected_source_language as _detected_source_lang,
)
from services.model_manager import get_model, _gpu_pool, _cpu_pool, get_diarization_pipeline, offload_tts_for_asr, restore_tts_after_asr, should_preload_tts_asr, release_device_cache
from services.asr_backend import (
    transcribe_budget_s,
    probe_transcribe_deadline,
    ASRTimeoutError,
    reset_pool_after_wedge,
    run_transcribe_guarded,
    transcribe_request_kwargs,
)
from services.audio_io import _safe_soundfile_write
from services.asr_timing import remaining_s
from services.diarization_runtime import ensure_selected_accepted as _ensure_diarisation_accepted
from services.ffmpeg_utils import find_ffmpeg, local_inputs_only
from services.model_acceptance import ModelLicenceNotAccepted
from services.segmentation import (
    segment_transcript,
    assign_speakers_from_diarization,
    assign_speakers_from_turns,
    assign_speakers_heuristic,
    label_segments_by_diarization,
    resplit_segments_by_turns,
    _words_from_whisper,
    clean_up_segments,
)
from services.onset_align import snap_segment_starts, trim_segment_ends
from services import dub_pipeline
from core.browser_guard import reject_cross_site_get
from core.scrub import scrub_text

router = APIRouter(dependencies=[Depends(require_consumer_credential)])
logger = logging.getLogger("omnivoice.api")

_MAX_COOKIE_EXPORT_BYTES = 1024 * 1024
# Preview uploads are copied to disk in bounded chunks: the spooled upload file is
# already on disk, so the only question is how much of it lands in RAM at once.
_UPLOAD_COPY_CHUNK = 1024 * 1024
# Enough to tell a playlist or concat manifest from real media (core/url_safety.py).
_MANIFEST_HEAD_BYTES = 512

# The transcription pass that currently owns each job. A new pass replaces the
# entry, so an earlier pass still winding down stops at its next check.
_TRANSCRIBE_RUNS: dict[str, object] = {}
# When /dub/abort last stopped each job (monotonic). A request clears only a
# stop older than itself; one that lands while it starts up still applies.
_ABORT_TIMES: dict[str, float] = {}
# How often each job was stopped. Unlike the time above, never cleared by a retry.
_ABORT_COUNTS: dict[str, int] = {}


def _preload_pytorch_tts_asr() -> bool:
    """Opt-in PyTorch TTS preload for the ASR harvest; never under the MLX runner."""
    from services.omnivoice_runner import MLX_ENGINE_ID, effective_engine_id

    return should_preload_tts_asr() and effective_engine_id("omnivoice") != MLX_ENGINE_ID


def _clear_stale_abort(job_id: str, job: dict, started: float) -> None:
    """Drop the `aborted` a cancelled earlier pass left, not a newer Stop.

    A stop with no recorded time predates this process (a saved job), so it is
    stale too.
    """
    if _ABORT_TIMES.get(job_id, float("-inf")) < started:
        job.pop("aborted", None)
        _ABORT_TIMES.pop(job_id, None)


def _claim_transcription(job_id: str, job: dict, token: object, started: float):
    """Make this pass the job's transcription; return its stop check.

    Cancelling leaves `aborted` on the job. A new pass replaces the cancelled
    one, so it clears that stop; without this, every retry of a cancelled
    transcription stopped before its first chunk. An earlier pass still winding
    down sees it no longer owns the job and stops at its next check.
    """
    _TRANSCRIBE_RUNS[job_id] = token
    _clear_stale_abort(job_id, job, started)
    return lambda: bool(job.get("aborted")) or _TRANSCRIBE_RUNS.get(job_id) is not token


def _release_transcription(job_id: str, token: object) -> None:
    if _TRANSCRIBE_RUNS.get(job_id) is token:
        del _TRANSCRIBE_RUNS[job_id]


def _cookie_transport_allowed(
    scheme: str, client_host: str | None, origin: str | None
) -> bool:
    """Credentials may cross HTTP only from a local UI to a loopback peer."""
    from api.dependencies import is_local_host
    from core.auth import is_loopback
    from core.csrf import DEFAULT_DESKTOP_ORIGINS

    if scheme == "https":
        return True
    # Main asserts this exact origin after stripping renderer-supplied headers.
    # Desktop identity never permits sending credentials to a remote HTTP peer.
    if origin in DEFAULT_DESKTOP_ORIGINS:
        return is_loopback(client_host)
    try:
        origin_host = urlsplit(origin or "").hostname or ""
    except ValueError:
        return False
    return is_local_host(client_host or "") and is_local_host(origin_host)


def _stage_cookie_export(contents: str | None) -> str | None:
    """Write an explicitly supplied cookies.txt export to a private temp file."""
    if contents is None:
        return None
    cookie_bytes = contents.encode("utf-8")
    if len(cookie_bytes) > _MAX_COOKIE_EXPORT_BYTES:
        raise HTTPException(
            status_code=400,
            detail=(
                "Cookie file is too large (maximum 1 MB). Export cookies in "
                "Netscape cookies.txt format and try again."
            ),
        )
    first_line = contents.lstrip("\ufeff\r\n ").splitlines()[0] if contents.strip() else ""
    if not first_line.startswith(("# Netscape HTTP Cookie File", "# HTTP Cookie File")):
        raise HTTPException(
            status_code=400,
            detail=(
                "This is not a Netscape cookies.txt export. Export cookies as "
                "cookies.txt from your browser, then choose that file."
            ),
        )
    fd, cookie_path = tempfile.mkstemp(
        prefix="voicestudio-ytdlp-", suffix=".cookies.txt",
    )
    try:
        os.chmod(cookie_path, 0o600)
        with os.fdopen(fd, "wb") as cookie_handle:
            cookie_handle.write(cookie_bytes)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass  # Best effort: fdopen may already have consumed/closed the descriptor.
        try:
            os.unlink(cookie_path)
        except OSError:
            pass  # Best effort: preserve the original staging error.
        raise
    return cookie_path


# ── Legacy-name aliases to services/dub_pipeline.py ────────────────────────
# Phase 2.4 moved the business logic into a service. Other routers
# (dub_generate, dub_translate, dub_export) + internal call sites below still
# reference the `_get_job` / `_save_job` / `_active_procs` names; those
# aliases let the transition happen without a repo-wide rename pass.
#
# New code should import from `services.dub_pipeline` directly. Aliases can
# disappear once every caller updates.
_dub_jobs           = dub_pipeline._dub_jobs
_active_procs       = dub_pipeline._active_procs
_active_procs_lock  = dub_pipeline._active_procs_lock
_DUB_DIR_REAL       = dub_pipeline._DUB_DIR_REAL

_compute_file_hash = dub_pipeline.compute_file_hash
_find_cached_job   = dub_pipeline.find_cached_job
_safe_job_dir      = dub_pipeline.safe_job_dir
_register_proc     = dub_pipeline.register_proc
_unregister_proc   = dub_pipeline.unregister_proc
_kill_job_procs    = dub_pipeline.kill_job_procs
_get_job           = dub_pipeline.get_job
_save_job          = dub_pipeline.save_job
replace_source_segments = dub_pipeline.replace_source_segments
segments_revision = dub_pipeline.segments_revision

# Language codes name per-track files (``dubbed_{lang}.wav``,
# ``seg_{lang}_{id}.wav``) and export filenames, so every route that accepts
# one must pass it through this check before it reaches a path.
_SAFE_LANG = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


def _safe_lang_or_400(lang: str | None) -> str | None:
    if lang is not None and not _SAFE_LANG.fullmatch(lang):
        raise HTTPException(status_code=400, detail="Invalid language code")
    return lang

# Pasted subtitle text is a transcript, not a media file: a feature-length
# film's .srt is ~150 KB. 2 MB of characters is ~13x the worst realistic case
# and still cheap to regex — past that we refuse rather than let a stray
# paste (or a mis-aimed binary) burn CPU in the parser.
_MAX_SUBTITLE_PASTE_CHARS = 2_000_000
# A subtitle-only job takes its whole timeline from the cues, and the dub mix
# is sized from that duration: one cue at "100:00:00,000" would allocate a mix
# file tens of gigabytes long. 24 hours covers any real subtitle file.
_MAX_SUBTITLE_TIMELINE_S = 24 * 3600

# The imported cue syntax belongs to the new cue. A prior segment's would
# restore stale markup on an unchanged export; dropping the new one loses it.
_SRT_REPLACED_FIELDS = {
    "id",
    "start",
    "end",
    "text",
    "text_original",
    "translations",
    "translate_error",
    "translate_degraded",
    *CUE_SOURCE_FIELDS,
    CUE_SOURCE_ID,
}


def _best_overlapping_segment(cue: dict, existing: list[dict]) -> dict | None:
    """Return the prior segment with the strongest temporal overlap."""
    cue_start = float(cue.get("start") or 0.0)
    cue_end = float(cue.get("end") or cue_start)
    cue_mid = (cue_start + cue_end) / 2.0
    best = None
    best_key = None
    for index, segment in enumerate(existing):
        start = float(segment.get("start") or 0.0)
        end = float(segment.get("end") or start)
        overlap = min(cue_end, end) - max(cue_start, start)
        if overlap <= 0:
            continue
        midpoint_distance = abs(cue_mid - ((start + end) / 2.0))
        key = (overlap, -midpoint_distance, -index)
        if best_key is None or key > best_key:
            best = segment
            best_key = key
    return best


def _carry_srt_voice_metadata(
    cues: list[dict],
    existing: list[dict],
    segment_clones: dict | None,
    speaker_clones: dict | None = None,
) -> tuple[list[dict], dict]:
    """Replace subtitle content while retaining the source cast assignment."""
    source_clones = dict(segment_clones or {})
    source_speaker_clones = dict(speaker_clones or {})
    # Replacement cues get new positional ids. Starting from the old map would
    # let an unmatched cue whose new id happens to equal an old id inherit an
    # unrelated reference. Only explicitly overlap-matched references survive.
    clones = {}
    merged_segments = []
    for new_id, cue in enumerate(cues):
        prior = _best_overlapping_segment(cue, existing)
        metadata = {
            key: value
            for key, value in (prior or {}).items()
            if key not in _SRT_REPLACED_FIELDS
        }
        merged = {
            **metadata,
            "id": new_id,
            "start": cue.get("start", 0.0),
            "end": cue.get("end", 0.0),
            "text": cue.get("text", ""),
            "text_original": cue.get("text", ""),
            **{key: cue[key] for key in (*CUE_SOURCE_FIELDS, CUE_SOURCE_ID) if key in cue},
        }
        if not merged.get("speaker_id"):
            merged["speaker_id"] = cue.get("speaker_id") or "Speaker 1"
        if prior is not None:
            prior_id = str(prior.get("id", ""))
            clone = source_clones.get(prior_id)
            if clone is None:
                clone = source_speaker_clones.get(prior.get("speaker_id"))
            if clone is not None:
                clones[str(new_id)] = clone
                if merged.get("profile_id") == f"auto-seg:{prior_id}":
                    merged["profile_id"] = f"auto-seg:{new_id}"
        merged_segments.append(merged)
    return merged_segments, clones


def _cut_cue_references(audio: str, rows: list[dict], run_dir: str, *,
                        strict: bool = False, skip: set[str] | None = None) -> dict:
    """Cut each cue's own clip from the original audio as its voice reference.

    A cue between the clone length limits gets a clip; shorter or longer cues
    get none and borrow their speaker's best clip at generation (#4720). With
    ``strict`` a cue past the end of the audio is an error; otherwise it is
    skipped. Seeks to each cue so a long recording holds one clip in memory.
    """
    from services.speaker_clone import MAX_REF_DURATION_S, MIN_SEGMENT_REF_DURATION_S

    refs: dict = {}
    with sf.SoundFile(audio) as source:
        for row in rows:
            key = str(row["id"])
            start = round(float(row["start"]) * source.samplerate)
            end = round(float(row["end"]) * source.samplerate)
            if end > len(source) + round(source.samplerate / 1000):
                if strict:
                    raise HTTPException(422, "A subtitle cue extends beyond the original audio.")
                continue
            if skip and key in skip:
                continue
            duration = round(float(row["end"]) - float(row["start"]), 3)  # Subtitle timestamps use milliseconds.
            if not MIN_SEGMENT_REF_DURATION_S <= duration <= MAX_REF_DURATION_S:
                continue
            source.seek(start)
            samples = source.read(end - start, dtype="float32", always_2d=True)
            path = os.path.join(run_dir, f"seg_ref_{key}.wav")
            _safe_soundfile_write(path, samples.mean(axis=1), source.samplerate)
            refs[key] = {
                "ref_audio": path,
                "source_start": row["start"],
                "source_end": row["end"],
                "ref_text": row.get("text_original") or row.get("text") or "",
                "duration": duration,
            }
    return refs


def _bind_cue_voices(rows: list[dict], cast_sources: dict) -> None:
    """Give every unassigned cue its speaker's voice from the original audio.

    Only cues with a clip used to get one, so short cues fell back to the
    engine's default voice (#4720). Generation clones each cue from its own
    clip and lets a cue without one borrow its speaker's best clip.
    """
    from services.speaker_clone import auto_profile_id

    for row in rows:
        if row.get("profile_id"):
            continue
        speaker = row.get("speaker_id") or "Speaker 1"
        if speaker in cast_sources:
            row["profile_id"] = auto_profile_id(speaker)


@router.post("/dub/parse-subtitle-text")
def dub_parse_subtitle_text(req: ParseSubtitleTextRequest):
    """Parse pasted subtitle text into timed cues. Stateless — no job, no I/O.

    A thin wrapper over `services.srt_parser.parse_srt` so the client's
    "paste a translation" flow reuses the exact lenient parser the .srt
    import path uses (BOM / CRLF / `.`-vs-`,` ms / missing indices, plus
    de-overlapping). Unlike `/dub/import-srt/{job_id}` this mutates
    nothing: the caller maps these cues onto the segments it already has,
    keeping the existing timings and `text_original`.
    """
    text = req.text or ""
    if len(text) > _MAX_SUBTITLE_PASTE_CHARS:
        raise HTTPException(
            status_code=413,
            detail=(
                f"Pasted text is too large ({len(text)} characters). "
                f"Limit is {_MAX_SUBTITLE_PASTE_CHARS} characters."
            ),
        )

    from services.srt_parser import parse_srt
    result = parse_srt(text)
    if not result.segments:
        raise HTTPException(
            status_code=400,
            detail=(
                "No timed cues found in the pasted text. "
                f"Skipped {result.skipped_cues} malformed cue(s). "
                "Expected timestamp lines like '00:00:01,000 --> 00:00:04,500'."
            ),
        )
    return {
        "segments": [
            {"start": s["start"], "end": s["end"], "text": s["text"]}
            for s in result.segments
        ],
        "skipped_cues": result.skipped_cues,
        "dropped_overlaps": result.dropped_overlaps,
    }


async def _read_subtitle_upload(file: UploadFile, *, paired: bool = False):
    from services.text_upload import decode_text_upload
    from services.srt_parser import PairedSubtitleError, parse_srt

    raw = await file.read(_MAX_SUBTITLE_PASTE_CHARS + 1)
    if len(raw) > _MAX_SUBTITLE_PASTE_CHARS:
        raise HTTPException(status_code=413, detail="Subtitle file exceeds 2 MB.")
    content = decode_text_upload(raw)
    try:
        result = parse_srt(content, paired=paired)
    except PairedSubtitleError as exc:
        raise HTTPException(422, {"code": "dub_paired_timing", "message": str(exc)}) from exc
    if not result.segments:
        raise HTTPException(status_code=400, detail="No valid subtitle cues found.")
    if max(seg["end"] for seg in result.segments) > _MAX_SUBTITLE_TIMELINE_S:
        raise HTTPException(
            status_code=400,
            detail="A subtitle cue ends after 24 hours. Check the file's timestamps.",
        )
    return result


async def _paired_subtitle_rows(source, translated):
    target = await _read_subtitle_upload(translated, paired=True)
    if (source.skipped_cues or target.skipped_cues or source.dropped_overlaps or target.dropped_overlaps or
            len(source.segments) != len(target.segments)):
        raise HTTPException(422, "Both subtitle files need one valid cue per line.")
    rows = []
    for original, translation in zip(source.segments, target.segments):
        if min(original["end"], translation["end"]) <= max(original["start"], translation["start"]):
            raise HTTPException(422, "Each translated cue must overlap its corresponding source cue.")
        rows.append({**translation, "start": original["start"], "end": original["end"],
                     "text_original": original["text"]})
    return rows


@router.post("/dub/import-paired-srt/{job_id}", dependencies=[Depends(require_admin)])
async def dub_import_paired_srt(job_id: str, file: UploadFile = File(...),
                                translated: UploadFile = File(...), target: str = Form(...)):
    """Import corresponding source and translated cues against prepared media."""
    from services.speaker_clone import build_cast_sources

    _safe_lang_or_400(target)
    job = _get_job(job_id)
    directory = _safe_job_dir(job_id)
    if not job or not directory or not os.path.isdir(directory):
        raise HTTPException(404, "Prepared media not found.")
    revision = segments_revision(job)
    rows = await _paired_subtitle_rows(await _read_subtitle_upload(file, paired=True), translated)
    audio = next((p for p in (job.get("vocals_path"), job.get("audio_path"))
                  if p and os.path.isfile(p)), None)
    if not audio:
        raise HTTPException(409, "The original audio is unavailable.")

    def prepare():
        # Seek directly to each cue so long recordings need only one clip in memory.
        run_dir = dub_pipeline.new_reference_run_dir(directory)
        try:
            for row in rows:
                row["translations"] = {target: row["text"]}
            refs = _cut_cue_references(audio, rows, run_dir, strict=True)
            sources = build_cast_sources(rows, None, refs)
            _bind_cue_voices(rows, sources)
            with dub_pipeline._dub_jobs_lock:
                if _dub_jobs.get(job_id) is not job or segments_revision(job) != revision:
                    raise HTTPException(409, "The source changed during subtitle import.")
                candidate = dict(job)
                replace_source_segments(candidate, rows)
                candidate.update(segment_clones=refs, speaker_clones={},
                                 cast_sources=sources)
                previous_run = candidate.pop("ref_run", None)
                if refs:
                    candidate["ref_run"] = os.path.basename(run_dir)
                _save_job(job_id, candidate, strict=True)
                job.update(candidate)
                if not refs:
                    job.pop("ref_run", None)
            if previous_run:
                previous_dir = os.path.join(os.path.dirname(run_dir), os.path.basename(previous_run))
                dub_pipeline.discard_reference_run(previous_dir, job)
        finally:
            dub_pipeline.discard_reference_run(run_dir, job)

    await asyncio.to_thread(prepare)
    return {"segments": rows, "stats": {"imported": len(rows)}}


@router.post("/dub/validate-srt", dependencies=[Depends(require_admin)])
async def dub_validate_srt(file: UploadFile = File(...), translated: Optional[UploadFile] = None):
    """Validate a selected subtitle file without starting or changing a job."""
    try:
        result = await _read_subtitle_upload(file, paired=translated is not None)
        if translated is not None:
            await _paired_subtitle_rows(result, translated)
        return {"imported": len(result.segments)}
    finally:
        await file.close()


@router.post("/dub/from-srt", dependencies=[Depends(require_admin)])
async def dub_from_srt(file: UploadFile = File(...), source_lang: Optional[str] = Form(None)):
    """Create a speech-only project, with no media preparation or ASR."""
    source = _source_lang_override(source_lang)
    if not source:
        raise HTTPException(status_code=400, detail="Choose the subtitle source language.")
    try:
        result = await _read_subtitle_upload(file)
    finally:
        await file.close()
    segments = [{**seg, "id": str(i), "text_original": seg["text"]}
                for i, seg in enumerate(result.segments)]
    job_id = str(uuid.uuid4())
    job = {
        # Either separator, with POSIX semantics on every OS: os.path.basename
        # keeps a Windows client path whole on POSIX and splits on ':' on
        # Windows, and a home path must never be persisted.
        "filename": posixpath.basename((file.filename or "").replace("\\", "/")) or "subtitles.srt",
        "duration": max(seg["end"] for seg in segments),
        "input_type": "audio", "subtitle_only": True,
        "source_lang": source, "source_lang_override": source,
        "segments": [], "dubbed_tracks": {},
    }
    replace_source_segments(job, segments)
    # Exports, the per-segment speech cache and history deletion all expect a
    # job directory; a subtitle-only job has no media to create it.
    job_dir = _safe_job_dir(job_id)
    if not job_dir:
        raise HTTPException(status_code=400, detail="Invalid job id")
    os.makedirs(job_dir, exist_ok=True)
    try:
        with dub_pipeline._dub_jobs_lock:
            _save_job(job_id, job, strict=True)
            _dub_jobs[job_id] = job
    except BaseException:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise
    return {
        "job_id": job_id, "filename": job["filename"],
        "duration": job["duration"], "source_lang": source,
        "segments": segments,
        "stats": {"imported": len(segments), "skipped_malformed": result.skipped_cues,
                  "dropped_overlap": result.dropped_overlaps, "clamped_to_duration": 0},
    }


@router.post("/dub/import-srt/{job_id}", dependencies=[Depends(require_admin)])
async def dub_import_srt(job_id: str, file: UploadFile = File(...),
                         subtitles_in_target: bool = Form(False)):
    """Replace `job["segments"]` with timestamps + text parsed from an SRT
    file. Used as a fallback when Whisper mis-transcribes — the user can
    point at their own pre-synced subtitles and skip ASR entirely.

    Returns the new segment list plus counts of any cues we had to skip or
    re-time (overlap shifts). The caller surfaces these so the user knows
    if the import wasn't lossless.
    """
    job = _get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    revision = segments_revision(job)
    try:
        raw_bytes = await file.read(_MAX_SUBTITLE_PASTE_CHARS + 1)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not read uploaded file: {scrub_text(str(e))}") from e
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded SRT file is empty.")
    if len(raw_bytes) > _MAX_SUBTITLE_PASTE_CHARS:
        raise HTTPException(status_code=413, detail="Subtitle file exceeds 2 MB.")
    # Most SRT files are UTF-8, but Windows subtitle tools also save UTF-16
    # (with a BOM) and Windows-1252; decode those instead of finding no cues.
    from services.text_upload import decode_text_upload
    text = decode_text_upload(raw_bytes)

    from services.srt_parser import parse_srt
    result = parse_srt(text)
    if not result.segments:
        raise HTTPException(
            status_code=400,
            detail=(
                "No valid cues found in the uploaded file. "
                f"Skipped {result.skipped_cues} malformed cue(s). "
                "Expected SubRip (.srt) format: index, then 'HH:MM:SS,ms --> HH:MM:SS,ms', then text, blank line."
            ),
        )

    # Clamp cues that run past the source media's known duration. Pipeline
    # downstream code assumes segment.end <= duration; without this, dub
    # generation would try to time-stretch into negative slack.
    duration = float(job.get("duration") or 0.0)
    clamped = 0
    if duration > 0:
        kept = []
        for seg in result.segments:
            if seg["start"] >= duration:
                continue
            if seg["end"] > duration:
                seg = {**seg, "end": round(duration, 3)}
                clamped += 1
            kept.append(seg)
        # Re-id after clamp drops.
        segments = [{**s, "id": i} for i, s in enumerate(kept)]
    else:
        segments = result.segments

    from threading import Event
    from services.speaker_clone import build_cast_sources

    directory = _safe_job_dir(job_id)
    audio = next((p for p in (job.get("vocals_path"), job.get("audio_path"))
                  if p and os.path.isfile(p)), None)
    cancelled = Event()

    def check_current():
        if cancelled.is_set() or _dub_jobs.get(job_id) is not job or segments_revision(job) != revision:
            raise HTTPException(409, "The source changed during subtitle import.")

    def prepare(cues: list[dict]) -> list[dict]:
        # The worker owns cleanup even if the HTTP request is cancelled mid-cut.
        check_current()
        run_dir = None
        try:
            added = {}
            if subtitles_in_target is not True and audio and directory and os.path.isdir(directory):
                try:
                    run_dir = dub_pipeline.new_reference_run_dir(directory)
                    added = _cut_cue_references(audio, cues, run_dir)
                except Exception as exc:
                    logger.warning("SRT reference extraction failed: %s", scrub_text(str(exc)))
            with dub_pipeline._dub_jobs_lock:
                check_current()
                rows, refs = _carry_srt_voice_metadata(
                    cues, [row for row in job.get("segments") or [] if isinstance(row, dict)],
                    job.get("segment_clones"), job.get("speaker_clones"),
                )
                previous = {os.path.dirname(path) for path in dub_pipeline._job_reference_paths(job)}
                for key in set(refs).intersection(added):
                    # These are private clips never published or leased.
                    unused = added.pop(key)
                    try:
                        os.unlink(unused["ref_audio"])
                    except OSError:
                        logger.warning("Could not discard an unused cue clip")
                refs.update(added)
                sources = build_cast_sources(rows, None, refs) if refs else {}
                if refs:
                    _bind_cue_voices(rows, sources)
                candidate = dict(job)
                replace_source_segments(candidate, rows)
                candidate.update(segment_clones=refs, speaker_clones={})
                for key in ("source_lang_detection_missing", "cast_sources", "ref_run"):
                    candidate.pop(key, None)
                if sources:
                    candidate["cast_sources"] = sources
                if added:
                    candidate["ref_run"] = os.path.basename(run_dir)
                _save_job(job_id, candidate, strict=True)
                job.update(candidate)
                for key in ("source_lang_detection_missing", "cast_sources", "ref_run"):
                    if key not in candidate:
                        job.pop(key, None)
            if directory:
                root = os.path.normcase(os.path.realpath(os.path.join(directory, dub_pipeline.REFERENCE_RUNS_DIRNAME)))
                for old_dir in previous:
                    if os.path.dirname(old_dir) == root:
                        dub_pipeline.discard_reference_run(old_dir, job)
            return rows
        finally:
            if run_dir:
                dub_pipeline.discard_reference_run(run_dir, job)

    try:
        segments = await asyncio.to_thread(prepare, segments)
    except asyncio.CancelledError:
        cancelled.set()
        raise
    logger.info(
        "Imported %d cue(s) from .srt for job %s (skipped=%d, overlap_shifted=%d, clamped=%d)",
        len(segments), log_safe(job_id), result.skipped_cues, result.dropped_overlaps, clamped,
    )
    return {
        "segments": segments,
        "stats": {
            "imported": len(segments),
            "skipped_malformed": result.skipped_cues,
            "dropped_overlap": result.dropped_overlaps,
            "clamped_to_duration": clamped,
        },
    }


def _select_downloaded_caption_track(
    tracks: dict[str, list[dict]], preferred: str | None,
) -> str | None:
    """Choose the closest original-language caption track deterministically."""
    available = [key for key, cues in tracks.items() if isinstance(cues, list) and cues]
    if not available:
        return None
    preferred_tag = (preferred or "").strip().lower().replace("_", "-")

    def tag(key: str) -> str:
        return key.strip().lower().replace("_", "-")

    def detected_base(key: str) -> str | None:
        language = _detected_source_lang(key)
        if language == "zh":
            script = re.match(r"zh-(hans|hant)(?:-|$)", tag(key))
            if script:
                return "cmn-" + script.group(1)
        return language

    def base(key: str) -> str:
        return detected_base(key) or tag(key)

    preferred_base = detected_base(preferred_tag)
    if preferred_base:
        compatible = {"zh", "cmn-hans", "cmn-hant"} if preferred_base == "zh" else {preferred_base}
        available = [key for key in available if base(key) in compatible]
    else:
        originals = [key for key in available if tag(key).endswith("-orig")]
        available = originals or available
        # Multiple authored languages do not identify the language actually spoken.
        # Let the renderer take its ordinary transcription path in that case.
        if len({base(key) for key in available}) > 1:
            return None

    return min(available, key=lambda key: (
        tag(key) != preferred_tag, not tag(key).endswith("-orig"), "-" in tag(key), tag(key),
    ), default=None)


def _prepare_downloaded_caption_segments(cues: list[dict], duration: float) -> list[dict]:
    """Normalize downloaded VTT cues into safe, sequential Dub segments."""
    def cue_start(cue: dict) -> float:
        try:
            return float(cue.get("start") or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def remove_repeated_prefix(previous: str, current: str, whole: bool = False) -> str:
        previous_words = previous.split()
        current_words = current.split()
        folded_previous = [word.casefold() for word in previous_words]
        folded_current = [word.casefold() for word in current_words]
        shortest = len(previous_words) if whole else 1
        for count in range(min(len(previous_words), len(current_words)), shortest - 1, -1):
            if folded_previous[-count:] == folded_current[:count]:
                return " ".join(current_words[count:])
        return current

    prepared: list[dict] = []
    previous_end = 0.0
    rollup_bridge_end: float | None = None
    ordered = sorted((cue for cue in cues if isinstance(cue, dict)), key=cue_start)
    for index, cue in enumerate(ordered):
        try:
            raw_start = max(0.0, float(cue.get("start") or 0.0))
            end = float(cue.get("end") or raw_start)
        except (TypeError, ValueError):
            continue
        text = " ".join(str(cue.get("text") or "").split())
        if duration > 0:
            if raw_start >= duration:
                continue
            end = min(end, duration)
        # YouTube roll-ups insert a tiny repeated cue between spoken lines.
        # Touching timestamps plus equal text alone are not evidence of a
        # roll-up: a speaker can deliberately repeat a word or entire phrase.
        # Only trim at that boundary for the bridge itself or its next cue.
        touching = raw_start == previous_end
        short_bridge = 0 < end - raw_start <= 0.05
        follows_bridge = rollup_bridge_end == raw_start
        rollup_bridge_end = None
        if prepared and (
            raw_start < previous_end or (touching and (short_bridge or follows_bridge))
        ):
            text = remove_repeated_prefix(prepared[-1]["text"], text, whole=touching)
            if not text:
                prepared[-1]["end"] = round(max(previous_end, end), 3)
                previous_end = max(previous_end, end)
                if touching and short_bridge:
                    rollup_bridge_end = previous_end
                continue
        # Caption hosts commonly emit slightly overlapping cues. Dubbing needs
        # a monotonic timeline, so trim the later cue rather than manufacture
        # overlapping speech slots.
        start = max(raw_start, previous_end)
        if not text or end <= start:
            continue
        prepared.append({
            "id": str(index),
            "start": round(start, 3),
            "end": round(end, 3),
            "text": text,
            "speaker_id": "Speaker 1",
        })
        previous_end = end

    cleaned = clean_up_segments(prepared)
    return [
        {
            **segment,
            "id": index,
            "text_original": segment.get("text", ""),
        }
        for index, segment in enumerate(cleaned)
    ]


@router.post("/dub/use-downloaded-captions/{job_id}", dependencies=[Depends(require_admin)])
def dub_use_downloaded_captions(job_id: str):
    """Seed a prepared Dub job from its downloaded caption track."""
    job = _get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    tracks = job.get("youtube_subs")
    if not isinstance(tracks, dict):
        raise HTTPException(status_code=404, detail="No downloaded captions are available")
    caption_lang = _select_downloaded_caption_track(
        tracks,
        job.get("source_lang_override") or job.get("source_lang") or job.get("media_language"),
    )
    if caption_lang is None:
        raise HTTPException(status_code=404, detail="No downloaded caption track identifies the spoken language")
    segments = _prepare_downloaded_caption_segments(
        tracks[caption_lang],
        float(job.get("duration") or 0.0),
    )
    if not segments:
        raise HTTPException(status_code=422, detail="Downloaded captions contain no usable cues")

    source_lang = job.get("source_lang_override") or _detected_source_lang(caption_lang)
    with dub_pipeline._dub_jobs_lock:
        replace_source_segments(job, segments)
        # An unrecognised caption tag must ask for the language, not fall back to English.
        if source_lang is None:
            job["source_lang_detection_missing"] = True
        else:
            job.pop("source_lang_detection_missing", None)
        job["source_lang"] = source_lang
        job["full_transcript"] = " ".join(segment["text"] for segment in segments)
        # Caption files contain timing and text, but no trustworthy speaker or
        # reference-audio attribution. Never retain stale clone maps from a
        # prior transcript on the same job.
        job["segment_clones"] = {}
        job["speaker_clones"] = {}
        job.pop("cast_sources", None)
        _save_job(job_id, job)
    return {
        "segments": segments,
        "source_lang": source_lang,
        "caption_lang": caption_lang,
        "available": sorted(tracks.keys()),
    }


@router.post("/dub/cleanup-segments/{job_id}", dependencies=[Depends(require_admin)])
def dub_cleanup_segments(job_id: str, req: Optional[CleanupSegmentsRequest] = None):
    """Merge fragments and stitch split sentences in a job's segments.

    With a body, the editor's own segments are cleaned and handed back
    untouched on the server, so the client can apply the result as an edit
    the user can undo. Without one, the stored segments are cleaned and saved.
    """
    job = _get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if req is not None:
        cleaned = clean_up_segments(req.segments)
        return {"segments": cleaned, "before": len(req.segments), "after": len(cleaned)}
    with dub_pipeline._dub_jobs_lock:
        stored = job.get("segments") or []
        cleaned = clean_up_segments(stored)
        replace_source_segments(job, cleaned)
        _save_job(job_id, job)
    return {"segments": cleaned, "before": len(stored), "after": len(cleaned)}


@router.post("/dub/sync-transcript/{job_id}", dependencies=[Depends(require_admin)])
def dub_sync_transcript(job_id: str, req: TranscriptSyncRequest):
    """Store the editor's transcript while the job has no dub yet (#3393).

    Exporting the original video or audio with subtitles needs no generated
    track, but the subtitle writers read ``job["segments"]``, which still
    holds the raw transcription. Once a dub exists its exports must keep the
    segments that dub was rendered from, so this refuses to overwrite them.
    Per-row metadata (speaker, word timings, cue sources) is carried over by
    stable id; text and timing come from the editor.
    """
    job = _get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    with dub_pipeline._dub_jobs_lock:
        if job.get("dubbed_tracks"):
            raise HTTPException(
                status_code=409,
                detail="This project already has a dub; its exports use the dubbed lines.",
            )
        existing = [row for row in (job.get("segments") or []) if isinstance(row, dict)]
        by_id = {str(row["id"]): row for row in existing if row.get("id") is not None}
        rows = []
        for segment in req.segments:
            previous = by_id.get(segment.id) if segment.id is not None else None
            row = dict(previous) if previous else {}
            if segment.id is not None:
                row["id"] = segment.id
            if previous is None or previous.get("text") != segment.text:
                # Word timings belong to the transcribed words, not edited text.
                row.pop("words", None)
            row["start"] = segment.start
            row["end"] = max(segment.start, segment.end)
            row["text"] = segment.text
            row["text_original"] = segment.text_original or segment.text
            vouch_cue_source(row, segment.text, segment.cue_source_id)
            rows.append(row)
        replace_source_segments(job, rows)
        _save_job(job_id, job)
    return {"segments": len(rows)}


@router.post("/dub/abort/{job_id}", dependencies=[Depends(require_consumer_reads_admin_writes)])
# Paired phones cancel the dub jobs they start (mobile/contract/SPEC.md), like batch cancel.
@consumer_generation
def dub_abort(job_id: str):
    """Cancel in-flight upload/transcribe subprocesses for a job."""
    with _active_procs_lock:
        had_procs = bool(_active_procs.get(job_id))
    # Flag first: a kill that lands before it reads as an encoder crash to the
    # hardware-encode fallback, which would restart the work after the sweep.
    job = _dub_jobs.get(job_id)
    had_flag = job is not None and "aborted" in job
    prior_flag = job.get("aborted") if job is not None else None
    if job is not None:
        # Time first: a claim on the event loop that sees the flag must also
        # see when it was set, or it would clear a Stop newer than itself.
        _ABORT_TIMES[job_id] = time.monotonic()
        _ABORT_COUNTS[job_id] = _ABORT_COUNTS.get(job_id, 0) + 1
        job["aborted"] = True
    try:
        _kill_job_procs(job_id)
        had_task = task_manager.cancel_task(job_id)
    except Exception as exc:
        # A failed abort leaves the job retryable, not marked aborted.
        if job is not None:
            if had_flag:
                job["aborted"] = prior_flag
            else:
                job.pop("aborted", None)
            _ABORT_TIMES.pop(job_id, None)
        logger.warning("Dub task cancellation failed")
        raise HTTPException(
            status_code=503,
            detail="The dub could not be fully aborted. Retry the abort operation.",
        ) from exc
    # Cancellation is idempotent: a missing active task means it already
    # stopped between the renderer aborting its stream and this request.
    return {
        "aborted": True,
        "had_active_procs": had_procs,
        "had_active_task": had_task,
    }


@router.get("/dub/history")
def list_dub_history(full: bool = Query(False, description="Include each row's full `job_data` blob (large).")):
    """Recent dub rows. The list omits ``job_data`` (every segment and path of
    each job, often megabytes) unless ``?full=1``; nothing in the apps reads it
    from here — a single job loads through its own routes."""
    with db_conn() as conn:
        if full:
            rows = conn.execute("SELECT * FROM dub_history ORDER BY created_at DESC LIMIT 30").fetchall()
        else:
            rows = conn.execute(
                "SELECT id, filename, duration, segments_count, language, language_code, tracks,"
                " content_hash, created_at FROM dub_history ORDER BY created_at DESC LIMIT 30"
            ).fetchall()
    return [dict(r) for r in rows]

@router.delete("/dub/history", dependencies=[Depends(require_admin)])
def clear_dub_history():
    """Delete persisted dub rows and their on-disk dirs (scoped to known IDs)."""
    ids: list[str] = []

    def _select_ids() -> list[str]:
        # Runs in the same locked step as the delete: a fork that saves between
        # a read and the purge would lose its row but keep its record and files.
        with db_conn() as conn:
            ids[:] = [r["id"] for r in conn.execute("SELECT id FROM dub_history").fetchall()]
        return ids

    def _delete_rows():
        with db_conn() as conn:
            conn.execute("DELETE FROM dub_history")

    # Row-delete + in-memory evict together, so an ingest finishing right now
    # can't re-save a job the user just cleared (#1252 review). This path
    # never evicted from memory at all before, so an in-flight job survived
    # "clear history" outright.
    with dub_pipeline.purge_jobs_claiming_dirs(_select_ids, delete_rows=_delete_rows, include_inflight=True) as removable:
        for jid in ids:
            safe = _safe_job_dir(jid)
            # Not a directory a fork is still creating: it removes what it made.
            if jid in removable and safe and os.path.isdir(safe):
                shutil.rmtree(safe, ignore_errors=True)
    event_bus.emit("dub_history")
    return {"cleared": True, "count": len(ids)}

@router.delete("/dub/history/{history_id}", dependencies=[Depends(require_admin)])
def delete_single_dub_history(history_id: str):
    def _delete_row():
        with db_conn() as conn:
            conn.execute("DELETE FROM dub_history WHERE id=?", (history_id,))

    # #1331 (deletion half): the content-hash cache points newer jobs' paths
    # (vocals, and pre-fix clone refs) into this dir. Check BEFORE the row is
    # deleted — the scan reads dub_history, and after _delete_row this row's
    # neighbours are all that's left to consult either way.
    holders = dub_pipeline.job_dir_referenced_by_others(history_id)

    # Atomic with the evict — see purge_jobs (#1252 review).
    with dub_pipeline.purge_jobs_claiming_dirs([history_id], delete_rows=_delete_row) as removable:
        safe = _safe_job_dir(history_id)
        if history_id not in removable:
            pass  # a fork is still creating this directory: withdrawn above, it removes what it made
        elif holders:
            # Keep the directory: another saved dub still renders from files in
            # it. Disk is the cheap thing here; a job that silently loses its
            # cloned voice on every regen is not. The row is gone, so the entry
            # disappears from history either way.
            logger.info(
                "dub delete %s: history row removed but directory kept — still "
                "referenced by job(s) %s (#1331)", log_safe(history_id), log_safe(", ".join(holders)),
            )
            # The crash-resume copies belong to the deleted job alone.
            if safe:
                shutil.rmtree(os.path.join(safe, ".resume"), ignore_errors=True)
        elif safe and os.path.isdir(safe):
            shutil.rmtree(safe, ignore_errors=True)
    event_bus.emit("dub_history", {"action": "deleted", "id": history_id})
    return {"deleted": True, "dir_kept_for": holders}

@router.post("/preview/upload")
async def preview_upload(video: UploadFile = File(...)):
    ext = media_upload_suffix(video.filename, ".mp4")
    if ext is None:
        raise HTTPException(
            status_code=415,
            detail=unsupported_media_detail("video", MEDIA_EXTS, os.path.splitext(video.filename or "")[1]),
        )
    safe_name = f"{uuid.uuid4().hex[:12]}"
    vid_path = os.path.join(PREVIEW_DIR, f"{safe_name}{ext}")
    wav_path = os.path.join(PREVIEW_DIR, f"{safe_name}.wav")

    def _write_and_extract() -> bool:
        # Check the head before anything is written: a playlist named like a video
        # must be refused without creating a destination file at all.
        video.file.seek(0)
        if is_manifest_head(video.file.read(_MANIFEST_HEAD_BYTES)):
            # A playlist/manifest named like a video: ffmpeg would follow its URLs.
            raise InvalidMediaFileError()
        # Stream the spooled upload onto disk. `await video.read()` kept the whole
        # body in RAM, so one long preview could get the backend OOM-killed; a
        # size cap would break legitimate long videos, so copy in chunks instead.
        video.file.seek(0)
        with open(vid_path, "wb") as out:
            shutil.copyfileobj(video.file, out, _UPLOAD_COPY_CHUNK)
        if ext in {".wav", ".mp3", ".m4a", ".aac"}:
            return False
        try:
            ffmpeg_cmd = local_inputs_only([
                find_ffmpeg(), "-y", "-i", vid_path,
                "-vn", "-acodec", "pcm_s16le", "-ar", "22050", "-ac", "1",
                wav_path
            ])
            subprocess.run(
                ffmpeg_cmd, check=True,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=300,
            )
            return True
        except Exception as e:
            logger.warning("FFmpeg extraction failed: %s", log_safe(e))
            return False

    # File writes and ffmpeg are blocking operations. Keep them on the bounded
    # CPU pool so a large preview cannot stall unrelated API requests (#1667).
    has_audio = await asyncio.get_running_loop().run_in_executor(
        _cpu_pool, _write_and_extract
    )

    return {
        "url": f"/preview/{safe_name}{ext}",
        "audioUrl": f"/preview/{safe_name}.wav" if has_audio else f"/preview/{safe_name}{ext}",
        "filename": video.filename,
    }

@router.get("/preview/{filename}")
async def preview_serve(filename: str):
    if not filename or "/" in filename or "\\" in filename or filename.startswith("."):
        raise HTTPException(400, "Invalid preview filename")
    preview_real = os.path.realpath(PREVIEW_DIR)
    path = os.path.realpath(os.path.join(PREVIEW_DIR, filename))
    if not path.startswith(preview_real + os.sep):
        raise HTTPException(400, "Invalid preview filename")
    if not os.path.isfile(path):
        raise HTTPException(404, "Preview not found")
    ext = os.path.splitext(filename)[1].lower()
    media_types = {
        ".mp4": "video/mp4", ".mov": "video/quicktime", 
        ".mkv": "video/x-matroska", ".webm": "video/webm", 
        ".avi": "video/x-msvideo", ".wav": "audio/wav", 
        ".mp3": "audio/mpeg"
    }
    return FileResponse(path, media_type=media_types.get(ext, "application/octet-stream"))

# ── Legacy aliases for the extracted ingest pipeline (Phase 2.4 finish) ────
_run_proc_factory = dub_pipeline.run_proc_factory
_yt_download_sync = dub_pipeline.yt_download_sync
_prep_event       = dub_pipeline.prep_event
_ingest_gen       = dub_pipeline.ingest_pipeline


#: Recognised audio extensions for audio-only dubbing (#119). When the client
#: declares input_type=audio we refuse anything that isn't a known audio
#: container so a mislabelled video can't slip past the video-skipping branch.
_AUDIO_EXTS = AUDIO_EXTS

def _dub_upload_disk_error() -> HTTPException:
    return HTTPException(
        status_code=507,
        detail={
            "code": "dub_upload_disk_full",
            "docs_topic": "AUDIO_IO_FAILED",
            "message": "Not enough disk space to upload and prepare this media. Free space in Settings → Storage, then retry.",
        },
    )

def _source_lang_override(value: str | None) -> str | None:
    """Normalize a user-selected source language; auto/und means detect.

    A rejection NAMES the code it rejected. "Invalid source language code" on
    its own cannot be acted on or reported usefully: it does not say which of
    the ninety-odd codes was wrong, so neither the user nor a maintainer
    reading the auto-filed issue can tell whether the picker offered something
    the backend does not accept, or a stale preference from an older build is
    still being sent (#1960).

    The value is a language code the user chose from a menu — not private
    data — and the neighbouring engine validator already echoes its input the
    same way.
    """
    code = (value or "").strip().lower()
    if code in {"", "auto", "und"}:
        return None
    if code not in _DUB_SOURCE_LANG_CODES:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Invalid source language code: {code!r}. Pick a language from "
                "the Dubbing source-language menu, or leave it on auto-detect."
            ),
        )
    return code




def _source_language_state(job: dict, detected_lang: str | None) -> dict:
    """Persist unknown ASR detection explicitly; the user's source override wins."""
    source = job.get("source_lang_override") or _detected_source_lang(detected_lang)
    return {"source_lang": source, "source_lang_detection_missing": source is None}


@router.post("/dub/upload")
async def dub_upload(
    video: UploadFile = File(...),
    job_id: Optional[str] = Form(None),
    input_type: str = Form("video"),
    source_lang: Optional[str] = Form(None),
    separate_background: bool = Form(True),
    external_stems: bool = Form(False),
):
    """Accept a media upload, write to disk, queue background prep task.

    ``external_stems`` keeps the full-quality audio extract for an external
    separator and skips Demucs. Attach the result before transcribing.

    `input_type` is "video" (default) or "audio". Audio-only jobs (#119) skip
    scene detection, thumbnailing, and the final video mux — the transcribe →
    translate → TTS core is identical.

    Returns 202 with {job_id, task_id, filename}. Client should open SSE on
    /tasks/stream/{task_id} to monitor extract/demucs stages and wait for the
    'ready' event before starting transcription.
    """
    input_type = (input_type or "video").lower()
    if input_type not in ("video", "audio"):
        raise HTTPException(status_code=400, detail="input_type must be 'video' or 'audio'")

    job_id = job_id or str(uuid.uuid4())[:8]
    job_dir = _safe_job_dir(job_id)
    if job_dir is None:
        raise HTTPException(
            status_code=400,
            detail="Invalid job_id. Must be alphanumeric + hyphens/underscores only, ≤64 chars. Generate a fresh job_id or omit it to auto-create one.",
        )
    ext = os.path.splitext(video.filename or "video.mp4")[1]
    if input_type == "video" and media_extension(video.filename, MEDIA_EXTS, ".mp4") is None:
        raise HTTPException(
            status_code=415,
            detail=unsupported_media_detail("video", MEDIA_EXTS, ext),
        )
    ext = ext.lower()
    if input_type == "audio" and ext not in _AUDIO_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"Audio-only dubbing needs an audio file ({', '.join(sorted(_AUDIO_EXTS))}); got '{ext or 'no extension'}'.",
        )

    source_lang_override = _source_lang_override(source_lang)
    try:
        # Atomic reservation prevents concurrent uploads from sharing a source.
        os.makedirs(job_dir, exist_ok=False)
    except FileExistsError:
        await video.close()
        raise HTTPException(status_code=409, detail="This job ID is already in use. Start a new upload.") from None
    except OSError as exc:
        await video.close()
        if exc.errno == errno.ENOSPC or getattr(exc, "winerror", None) == 112:
            raise _dub_upload_disk_error() from exc
        raise

    video_path = os.path.join(job_dir, f"original{ext}")

    def _stream_upload_to_disk() -> None:
        # UploadFile is already a spooled file. Copy it in bounded chunks on a
        # worker thread instead of materialising a multi-GB video in RAM and
        # blocking every API request while the event loop writes it.
        video.file.seek(0)
        with open(video_path, "wb") as output:
            shutil.copyfileobj(video.file, output, length=1024 * 1024)

    # A successful multipart parse only means the temporary upload fits. The
    # durable copy needs room on the data volume. Later working space depends
    # on duration and format; do not reject small inputs with a fixed reserve.
    try:
        if video.size is not None:
            free = shutil.disk_usage(job_dir).free
            if free < video.size:
                raise _dub_upload_disk_error()
    except OSError:
        pass  # The write below still gives the authoritative OS diagnosis.
    except HTTPException:
        await video.close()
        try:
            os.rmdir(job_dir)  # Only remove the fresh, empty job directory.
        except OSError:
            pass  # Best effort: keep the original upload error.
        raise

    def _discard_upload():
        try:
            os.unlink(video_path)
        except OSError:
            pass  # Best effort: keep the original upload error.
        try:
            os.rmdir(job_dir)
        except OSError:
            pass  # Best effort: only remove our empty reserved directory.

    copying = asyncio.create_task(asyncio.to_thread(_stream_upload_to_disk))
    try:
        await asyncio.shield(copying)
    except asyncio.CancelledError:
        # A cancelled await cannot stop a file-copy thread. Keep its input open
        # until it stops, then remove only this reserved upload's partial copy.
        while not copying.done():
            try:
                await asyncio.shield(copying)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        try:
            copying.result()
        except Exception:
            pass  # Preserve the caller's cancellation if the copy also failed.
        _discard_upload()
        raise
    except OSError as exc:
        _discard_upload()
        if exc.errno == errno.ENOSPC or getattr(exc, "winerror", None) == 112:
            raise _dub_upload_disk_error() from exc
        raise
    finally:
        await video.close()

    # Refuse a playlist/manifest named like media before any ffmpeg sees it.
    try:
        manifest = await asyncio.to_thread(is_manifest_file, video_path)
    except OSError:
        manifest = False  # The prep task reports the unreadable file.
    if manifest:
        _discard_upload()
        raise InvalidMediaFileError()

    filename = video.filename or f"video{ext}"
    task_id = f"prep_{job_id}"
    await task_manager.add_task(
        task_id, "prep",
        _ingest_gen, job_id, job_dir,
        {
            "kind": "file",
            "path": video_path,
            "input_type": input_type,
            "source_lang": source_lang_override,
            "separate_background": separate_background,
            "external_stems": external_stems,
        },
        filename,
    )
    return JSONResponse(
        status_code=202,
        content={"job_id": job_id, "task_id": task_id, "filename": filename},
    )


@router.post("/dub/stems/{job_id}", dependencies=[Depends(require_admin)])
async def dub_attach_stems(job_id: str, req: DubAttachStemsRequest):
    """Register externally separated WAVs with a prepared dubbing job."""
    try:
        has_bg = await asyncio.to_thread(dub_pipeline.attach_external_stems, job_id, req.vocals, req.no_vocals)
    except LookupError:
        raise HTTPException(status_code=404, detail="Dub job not found") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"job_id": job_id, "has_bg": has_bg}


@router.post("/dub/fork/{job_id}", dependencies=[Depends(require_admin)], response_model=DubForkResponse)
async def dub_fork(job_id: str, req: DubForkRequest) -> DubForkResponse:
    """Create a new dubbing job over a prepared job's media.

    The new job shares the source's video, audio and stems (hard-linked where
    the volume allows) and starts with no transcript or renders of its own.
    """
    try:
        record = await asyncio.to_thread(dub_pipeline.fork_job, job_id, req.job_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="Dub job not found") from None
    except FileExistsError:
        raise HTTPException(status_code=409, detail="This job ID is already in use.") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except OSError as exc:
        if exc.errno == errno.ENOSPC or getattr(exc, "winerror", None) == 112:
            raise HTTPException(status_code=507, detail="Not enough disk space to copy this job's media.") from exc
        raise
    return DubForkResponse(job_id=req.job_id, forked_from=job_id, duration=record.get("duration"))


@router.post("/dub/ingest-url")
async def dub_ingest_url(req: DubIngestUrlRequest, request: Request):
    """Ingest a remote video URL via yt-dlp. Queues background prep task.

    Returns 202 immediately with {job_id, task_id}. All work (download,
    audio extract, Demucs, scene detect, thumbnail) happens in the background
    task and progress is streamed via /tasks/stream/{task_id}.
    """
    try:
        url = await asyncio.to_thread(check_public_url, req.url or "")
    except UnsafeURLError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    source_lang_override = _source_lang_override(req.source_lang)

    try:
        import yt_dlp  # noqa: F401
    except ImportError:
        raise HTTPException(
            status_code=500,
            detail="URL ingest needs yt-dlp, but it isn't installed. Install it (`pip install yt-dlp`) and restart the server — or drop a local video file instead.",
        )

    job_id = req.job_id or str(uuid.uuid4())[:8]
    job_dir = _safe_job_dir(job_id)
    if job_dir is None:
        raise HTTPException(
            status_code=400,
            detail="Invalid job_id. Must be alphanumeric + hyphens/underscores only, ≤64 chars. Generate a fresh job_id or omit it to auto-create one.",
        )
    if req.cookie_file and not _cookie_transport_allowed(
        request.url.scheme,
        request.client.host if request.client else None,
        request.headers.get("origin") or request.headers.get("x-voicestudio-desktop-origin"),
    ):
        raise HTTPException(
            status_code=403,
            detail="Cookie exports require HTTPS or the local desktop app.",
        )
    os.makedirs(job_dir, exist_ok=True)
    cookie_path = _stage_cookie_export(req.cookie_file)

    task_id = f"prep_{job_id}"
    source = {
        "kind": "url",
        "url": url,
        "fetch_subs": bool(req.fetch_subs),
        "sub_langs": req.sub_langs or None,
        "cookie_file": cookie_path,
        "source_lang": source_lang_override,
    }
    try:
        await task_manager.add_task(
            task_id, "prep",
            _ingest_gen, job_id, job_dir,
            source, None,
        )
    except Exception:
        if cookie_path:
            try:
                os.unlink(cookie_path)
            except OSError:
                pass  # Best effort: do not hide the task-enqueue failure.
        raise
    return JSONResponse(
        status_code=202,
        content={"job_id": job_id, "task_id": task_id, "filename": ""},
    )


TRANSCRIBE_CHUNK_S = float(os.environ.get("OMNIVOICE_TRANSCRIBE_CHUNK_S", "30.0"))
TRANSCRIBE_CHUNK_TIMEOUT_S = float(os.environ.get("OMNIVOICE_TRANSCRIBE_CHUNK_TIMEOUT_S", "120.0"))
#: How many times to attempt each transcribe chunk before giving up on it. A
#: transient wedge (esp. the first chunk, where whisperx cold-loads its model)
#: shouldn't silently drop that whole window — retry once on a fresh pool so the
#: transcript doesn't come back "missing the beginning".
_CHUNK_TRANSCRIBE_ATTEMPTS = max(1, int(os.environ.get("OMNIVOICE_TRANSCRIBE_CHUNK_ATTEMPTS", "2")))
#: Seconds between SSE keepalive comments while the transcribe preflight loads
#: the ASR backend (#1196). A first-run load can download multi-GB weights —
#: minutes with zero bytes on the wire — and byte-silent streams get severed
#: by Chrome's ~5 min no-response cap and by reverse-proxy idle timeouts,
#: which the UI can only report as the generic "stream dropped" guess.
ASR_LOAD_KEEPALIVE_S = float(os.environ.get("OMNIVOICE_ASR_LOAD_KEEPALIVE_S", "15.0"))
#: Seconds between `ping` SSE events while a step that runs after the transcript
#: exists (diarisation, clone extraction, reference-text refinement, model
#: unload) is busy on an executor. Those steps can take minutes, and a stream
#: that stays byte-silent that long is cut by the desktop webview or a proxy.
#: Looked up at call time by `_ping_while`, so tests may patch it.
POST_ASR_PING_S = 5.0


_sse_event = dub_pipeline.sse_event


class _ASRWorkLifetime:
    """Keep model cleanup behind native work even after its waiter is cancelled."""

    def __init__(self):
        import threading
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._cleaned = False

    def run(self, fn):
        with self._lock:
            if self._closed.is_set():
                raise RuntimeError("Transcription stream has ended")
            return fn()

    def stop(self):
        # Reject queued work before it can touch an unloaded model.
        self._closed.set()

    def cleanup(self, fn):
        self.stop()
        with self._lock:
            if self._cleaned:
                return
            # Claim cleanup before invoking even a non-idempotent unload.
            self._cleaned = True
            return fn()


async def _ping_while(fut):
    """Yield a ``ping`` SSE event every ``POST_ASR_PING_S`` until ``fut`` is done.

    ``fut`` is an executor future or task that is already running. This helper
    only waits; the caller reads ``fut.result()`` afterwards, so the work's own
    exception or cancellation surfaces there unchanged.

    If the consumer leaves early (``aclose()``, disconnect, cancellation) while
    the work is still running, the work is cancelled, as awaiting it directly
    would have done. The cleanup below never awaits, so it is safe under
    ``GeneratorExit``.
    """
    try:
        while not fut.done():
            # asyncio.wait neither cancels `fut` on timeout nor raises its error.
            finished, _ = await asyncio.wait({fut}, timeout=POST_ASR_PING_S)
            if not finished:
                yield _sse_event("ping", {})
    finally:
        if not fut.done():
            def _mark_retrieved(f):
                # Reading the state keeps asyncio from logging "never retrieved".
                if not f.cancelled():
                    f.exception()

            fut.add_done_callback(_mark_retrieved)
            fut.cancel()
_prep_event_helper = dub_pipeline.prep_event  # alias; we keep the module-local _prep_event below for the inline one-liner shape

#: User-facing warning emitted when auto voice cloning is skipped because the
#: speaker labels came from the silence-gap heuristic (see _diarize /
#: extract_speaker_clones — gap-based labels routinely mix two people's audio
#: into one reference, which is how "made up" clone voices happen).
CLONE_SKIP_HEURISTIC_MSG = (
    "auto voice cloning skipped: speaker labels are gap-based estimates — "
    "set up diarization (Model Catalogue → Other weights → pyannote) for per-speaker clones"
)


def _align_to_speech(segments, audio, sr, separated_vocals) -> None:
    """Snap line starts, then trim line ends, to voiced speech (#280, #963, #3419).

    Call only on final speaker-specific lines, after the diarization re-split.
    Each step is best-effort: a failure leaves the ASR timing in place.
    """
    try:
        snap_segment_starts(segments, audio, sr, separated_vocals=separated_vocals)
    except Exception as e:
        logger.warning("onset alignment skipped: %s", e)
    try:
        trim_segment_ends(segments, audio, sr, separated_vocals=separated_vocals)
    except Exception as e:
        logger.warning("end trimming skipped: %s", e)


def _diarization_pipeline_checked():
    """``get_diarization_pipeline(return_error=True)`` behind licence acceptance.

    An unaccepted selected model returns ``(None, detail)`` with the typed
    ``model_licence_required`` detail instead of loading it (#2689).
    """
    try:
        _ensure_diarisation_accepted()
    except ModelLicenceNotAccepted as exc:
        return None, exc.detail()
    return get_diarization_pipeline(return_error=True)


def _clamp_num_speakers(value) -> Optional[int]:
    """Clamp the user's speaker-count hint to a sane 1–20 range.

    Shared by the SSE and legacy transcribe endpoints so the two can't drift.
    None / non-int / out-of-range → None (auto-detect), so a bad query string
    can never break a diarization call.
    """
    if value is None:
        return None
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return value if 1 <= value <= 20 else None


def _phrase_windows(phrases):
    windows = []
    for candidate in phrases:
        spoken_text = str(candidate.get("text") or "").strip()
        try:
            bounds = (float(candidate.get("start")), float(candidate.get("end")))
        except (TypeError, ValueError):
            continue
        if spoken_text and bounds[1] - bounds[0] >= 0.75:
            windows.append((*bounds, spoken_text))
    return windows


def _embed_phrase_windows(diar_pipe, audio_target, windows):
    import numpy as np
    from pyannote.core import Segment

    rows = []
    lengths = []
    for begin, finish, _text in windows:
        span_length = finish - begin
        samples, _rate = diar_pipe._audio.crop(
            audio_target,
            Segment(begin, finish),
            duration=span_length,
            mode="pad",
        )
        encoded = diar_pipe._embedding(samples[None])
        if hasattr(encoded, "detach"):
            encoded = encoded.detach().cpu().numpy()
        flattened = np.asarray(encoded).ravel()
        if not np.all(np.isfinite(flattened)):
            return None
        rows.append(flattened)
        lengths.append(span_length)
    return np.stack(rows), lengths


def _partition_phrase_voices(feature_rows, lengths):
    import numpy as np
    from sklearn.cluster import AgglomerativeClustering

    membership = AgglomerativeClustering(
        n_clusters=2,
        metric="cosine",
        linkage="average",
    ).fit_predict(feature_rows)
    groups = tuple(np.unique(membership))
    if len(groups) != 2:
        return None

    for group in groups:
        positions = np.flatnonzero(membership == group)
        occupied = sum(lengths[int(position)] for position in positions)
        if positions.size < 2 or occupied < 1.5:
            return None

    safe_lengths = np.clip(
        np.linalg.norm(feature_rows, axis=1, keepdims=True), 1e-8, None
    )
    normalized = feature_rows / safe_lengths
    cosine_grid = normalized @ normalized.T
    matching = []
    opposing = []
    for row, column in zip(*np.triu_indices(len(membership), k=1)):
        collection = matching if membership[row] == membership[column] else opposing
        collection.append(float(cosine_grid[row, column]))
    if not matching or not opposing:
        return None
    return membership, float(np.mean(matching) - np.mean(opposing))


def _recover_from_phrase_embeddings(
    diar_pipe,
    diarized_segments,
    *,
    phrases,
    requested_speakers,
    audio_target,
    segments,
    words,
):
    current_ids = set(filter(None, (row.get("speaker_id") for row in diarized_segments)))
    if len(current_ids) > 1:
        return None

    windows = _phrase_windows(phrases)
    if len(windows) < 4:
        return None

    try:
        intended_count = int(requested_speakers) if requested_speakers else 2
    except (TypeError, ValueError):
        return None
    if intended_count != 2:
        return None

    if getattr(diar_pipe, "_embedding", None) is None:
        return None
    if getattr(diar_pipe, "_audio", None) is None:
        return None

    try:
        embedded = _embed_phrase_windows(diar_pipe, audio_target, windows)
        if embedded is None:
            return None
        partition = _partition_phrase_voices(*embedded)
        if partition is None:
            return None
        assignments, separation = partition

        required_gap = 0.12 if requested_speakers == 2 else 0.18
        if separation < required_gap:
            logger.info(
                "Voice-span regrouping declined: score %.3f did not reach %.3f",
                separation,
                required_gap,
            )
            return None

        public_names = {}
        acoustic_turns = []
        for (begin, finish, _text), membership in zip(windows, assignments):
            group = int(membership)
            if group not in public_names:
                public_names[group] = f"Speaker {len(public_names) + 1}"
            acoustic_turns.append(
                {"start": begin, "end": finish, "speaker": public_names[group]}
            )

        untouched_inputs = [row.copy() for row in segments]
        relabelled = assign_speakers_from_turns(untouched_inputs, acoustic_turns)
        rebuilt = resplit_segments_by_turns(relabelled, words, acoustic_turns)
        output_ids = set(filter(None, (row.get("speaker_id") for row in rebuilt)))
        if len(output_ids) < 2:
            return None
        return rebuilt, separation
    except Exception:
        logger.exception("Could not evaluate phrase-level voice grouping")
        return None


async def _reanalyze_speakers(
    job_id: str, job: dict, num_speakers: Optional[int], cancelled,
    replaced=lambda: False,
):
    """Refresh acoustic labels on existing cues; never rerun ASR or rewrite text."""
    import copy
    from services.speaker_clone import (
        auto_profile_id, build_cast_sources, extract_speaker_clones, voice_fallback_warning,
    )
    from services.diarization_native import NativeSortformer
    from api.routers.dub_generate import resolve_consistent_ref

    warnings = []
    with dub_pipeline._dub_jobs_lock:
        snapshot = copy.deepcopy(job)
        revision = segments_revision(job)

    def is_cancelled():
        return (cancelled.is_set() or bool(job.get("aborted")) or replaced()
                or task_manager.is_cancelled(job_id))

    def analyze():
        reference_run = None
        committed = False
        offloaded = False
        try:
            if is_cancelled():
                return None
            audio = snapshot.get("vocals_path") or snapshot.get("audio_path")
            if not audio or not os.path.isfile(audio):
                audio = snapshot.get("audio_path")
            if not audio or not os.path.isfile(audio):
                raise RuntimeError("No audio available for speaker analysis")
            offload_tts_for_asr()
            offloaded = True
            pipeline, _error = _diarization_pipeline_checked()
            if pipeline is None:
                raise RuntimeError("The selected installed diarization model is unavailable")
            options = {"num_speakers":num_speakers} if num_speakers else {}
            native = isinstance(pipeline, NativeSortformer)
            hint_warning = None
            if native:
                options.pop("num_speakers",None)
                options.update(job_id=job_id,cancel_check=is_cancelled)
                if num_speakers:
                    hint_warning = {"source":"diarization","detail":
                        "The selected native diarizer detects speakers automatically; the requested speaker count was ignored.",
                        "speaker_hint":{"requested":num_speakers,"status":"ignored"}}
            diarization = pipeline(audio,**options)
            if is_cancelled():
                return None
            # Assign overlap labels only. Splitting or fresh ASR would discard
            # manually corrected words, translated rows, IDs and cue timings.
            segments = assign_speakers_from_diarization(copy.deepcopy(snapshot["segments"]),diarization)
            directory = _safe_job_dir(job_id)
            if not directory:
                raise RuntimeError("Job directory not found")
            reference_run = dub_pipeline.new_reference_run_dir(directory)
            # Keep edited cue boundaries, but never pool a cue containing more
            # than one acoustic speaker into a supposedly single-speaker voice.
            def cue_identity(row, index):
                return str(row["id"]) if row.get("id") is not None else str(index)

            ambiguous = set()
            has_speech = False
            source_cues = []
            for index, row in enumerate(segments):
                overlaps = {label for turn, _, label in diarization.itertracks(yield_label=True)
                            if min(row["end"],turn.end) > max(row["start"],turn.start)}
                has_speech = has_speech or bool(overlaps)
                if len(overlaps) != 1:
                    ambiguous.add(cue_identity(row,index))
                else:
                    source_cues.append({**row,"text":row.get("text_original") or row["text"]})
            if not has_speech:
                raise RuntimeError("No speakers detected on the existing cues")
            speakers = extract_speaker_clones(audio,source_cues,reference_run,
                labels_source="audiocpp-sortformer" if native else "pyannote",strict=True)
            segment_refs = copy.deepcopy(snapshot.get("segment_clones") or {})
            preserved_bindings = {}
            # Old automatic per-cue clips spanning multiple new speakers cannot
            # remain a default. Explicit selections keep the old audio under a
            # distinct key so other cues do not accidentally inherit it.
            explicit = {row.get("profile_id") for index,row in enumerate(snapshot["segments"])
                        if row.get("profile_id") != "auto-seg:"+cue_identity(row,index)}
            for identity in ambiguous:
                reference = segment_refs.pop(identity,None)
                binding = "auto-seg:"+identity
                if reference and binding in explicit:
                    key = "reanalysis-"+uuid.uuid4().hex
                    segment_refs[key] = reference
                    preserved_bindings[binding] = "auto-seg:"+key
            sources = build_cast_sources(segments,speakers,segment_refs)

            def rebind(row, speaker, old_speaker, identity):
                result = dict(row)
                result["speaker_id"] = speaker
                voice = row.get("profile_id") or ""
                own_default = identity in ambiguous and voice == "auto-seg:"+identity
                if not voice or voice == auto_profile_id(old_speaker) or own_default:
                    result["profile_id"] = auto_profile_id(speaker) if speaker in sources else ""
                elif voice in preserved_bindings:
                    result["profile_id"] = preserved_bindings[voice]
                elif voice.startswith("auto:"):
                    # An explicit other-speaker selection names the OLD label.
                    # Preserve its exact audio as a cross-reference before the
                    # new label map replaces the old pooled source references.
                    if voice not in preserved_bindings:
                        reference = resolve_consistent_ref(snapshot,voice[len("auto:"):])
                        if not reference or not reference.get("ref_audio"):
                            raise RuntimeError("An explicitly selected source voice is unavailable")
                        key = "reanalysis-"+uuid.uuid4().hex
                        segment_refs[key] = reference
                        preserved_bindings[voice] = "auto-seg:"+key
                    result["profile_id"] = preserved_bindings[voice]
                return result

            old_by_id = {cue_identity(row,index):row for index,row in enumerate(snapshot["segments"])}
            segments = [rebind(row,row.get("speaker_id") or "Speaker 1",
                               old_by_id[cue_identity(row,index)].get("speaker_id") or "Speaker 1",
                               cue_identity(row,index))
                        for index,row in enumerate(segments)]
            with dub_pipeline._dub_jobs_lock:
                if is_cancelled():
                    return None
                if _get_job(job_id) is not job:
                    return None
                if segments_revision(job) != revision:
                    return copy.deepcopy(job)
                candidate = copy.deepcopy(job)
                replace_source_segments(candidate,segments)
                candidate.update(speaker_clones=speakers,segment_clones=segment_refs,
                           cast_sources=sources,
                           ref_run=os.path.basename(reference_run))
                _save_job(job_id,candidate,strict=True)
                job.update(candidate)
                committed = True
                if hint_warning:
                    warnings.append(hint_warning)
                elif num_speakers and len({row["speaker_id"] for row in segments}) != num_speakers:
                    warnings.append({"source":"diarization","detail":
                        "The detected speakers on the existing cue boundaries differ from the requested count.",
                        "speaker_hint":{"requested":num_speakers,"status":"approximate"}})
                if ambiguous:
                    warnings.append({"source":"speaker_clone","detail":
                        "Some cues lack a single verified speaker; their audio was excluded from new source-voice references."})
                fallback = voice_fallback_warning(segments,sources)
                if fallback:
                    warnings.append(fallback)
                return copy.deepcopy(job)
        finally:
            # This finally runs on the worker, after all native work finishes,
            # even if the SSE waiter disconnects while inference is running.
            if reference_run and not committed:
                dub_pipeline.discard_reference_run(reference_run,job)
            if committed and snapshot.get("ref_run") and reference_run:
                previous = os.path.join(os.path.dirname(reference_run),os.path.basename(str(snapshot["ref_run"])))
                if previous != reference_run:
                    dub_pipeline.discard_reference_run(previous,job)
            if offloaded:
                try:
                    restore_tts_after_asr()
                except Exception:
                    logger.exception("Could not restore TTS placement after speaker analysis")

    loop = asyncio.get_running_loop()
    future = loop.run_in_executor(_gpu_pool,analyze)
    try:
        async for ping in _ping_while(future):
            yield ping
        result = future.result()
        if result is None:
            yield _sse_event("aborted",{})
            return
        for warning in warnings:
            yield _sse_event("warning",warning)
        yield _sse_event("final",{
            "segments":result["segments"],
            # Unknown stays unknown (None): guessing "en" would let the client
            # translate from the wrong language past the missing-source check.
            "source_lang":result.get("source_lang_override") or result.get("source_lang"),
            "full_transcript":result.get("full_transcript") or "",
            "speaker_clones":result.get("cast_sources",{}),"cast_sources":result.get("cast_sources",{}),
        })
        yield _sse_event("done",{})
    finally:
        cancelled.set()


@router.get("/dub/transcribe-stream/{job_id}", dependencies=[Depends(reject_cross_site_get)])
async def dub_transcribe_stream(
    job_id: str,
    num_speakers: Optional[int] = None,
    per_segment_refs: bool = True,
    reanalyze_speakers: bool = False,
):
    """Stream per-chunk segments via SSE, then emit diarized final pass.

    Pre-flight checks (missing job, missing audio, ASR not loaded) are emitted
    as in-stream `error` events rather than HTTP errors, because EventSource
    on the client can't read non-2xx response bodies — a 503 there surfaces
    as an opaque "network error" instead of the actionable message we want.

    `reanalyze_speakers` explicitly refreshes acoustic labels and source voices
    on existing cues without rerunning ASR or replacing edited text/timings.
    Ordinary reconnects continue to replay completed transcription results.

    `num_speakers` is an optional hint passed straight to pyannote. Left unset,
    pyannote auto-detects the count — but its auto-detect can collapse a
    multi-speaker clip to a single speaker (issue #274). When the user knows
    the exact count, supplying it forces pyannote to return that many speakers.
    On paths that can't honor the hint exactly (inline ASR turns, the
    silence-gap heuristic) it is never silently dropped: the heuristic cycles
    the requested count and a `warning` SSE event tells the user how far the
    labels can be trusted.
    """
    # Clamp to a sane range; ignore anything non-positive / absurd so a bad
    # query string can never break the diarization call. None → auto-detect.
    num_speakers = _clamp_num_speakers(num_speakers)
    import threading
    _speaker_cancelled = threading.Event()

    # VRAM guard: _gen_body unloads the ASR backend on its normal completion
    # path only — a crash mid-stream, an early `return` (e.g. "audio load
    # failed"), or a client disconnect (GeneratorExit) used to skip that
    # unload and retain the model in VRAM for the rest of the process.
    # _gen_body parks the loaded backend here; the normal unload clears it;
    # gen()'s `finally` unloads whatever is still parked, on EVERY exit.
    _loaded_asr: dict = {"backend": None}
    _asr_load_pending = {"v": False}
    _load_tasks = []
    _asr_work = _ASRWorkLifetime()
    # Same shape, same reason, for the TTS offload (#1191): offload_tts_for_asr()
    # moves the TTS model to CPU, and only _gen_body's success path moved it
    # back — so an abort/error/disconnect stranded it there, silently making
    # every subsequent /generate run on CPU. Set on a successful offload,
    # cleared by the normal restore, honoured by gen()'s `finally` on EVERY exit.
    _tts_offloaded: dict = {"v": False}
    # This pass's voice-reference folder; gen()'s `finally` deletes it unless
    # the pass committed, so discarded and aborted passes leave no clips.
    _ref_run: dict = {"dir": None, "committed": False}
    _run_token = object()
    # Before the stream opens: a Stop that lands from here on is not stale.
    _started = time.monotonic()

    def _log_bg_failure(f, what):
        """Retrieve a fire-and-forget future's exception so it isn't swallowed."""
        if not f.cancelled() and f.exception():
            logger.warning("%s failed: %s", what, f.exception())

    def _restore_tts_bg():
        """Move the TTS model back to the GPU without awaiting (#1191).

        Defined out here rather than inside gen()'s `finally` on purpose: the
        restore has to be dispatchable from a `finally` that also runs under
        GeneratorExit (where awaiting is illegal), and keeping the control flow
        out of the finally itself keeps that block free of the return/break
        pattern that silently swallows in-flight exceptions.
        """
        try:
            _r = asyncio.get_running_loop().run_in_executor(
                _cpu_pool, restore_tts_after_asr
            )
            _r.add_done_callback(
                lambda f: _log_bg_failure(f, "restore_tts_after_asr")
            )
        except RuntimeError:
            # No running loop (interpreter teardown) — best effort, inline.
            try:
                restore_tts_after_asr()
            except Exception as e:
                logger.warning("restore_tts_after_asr failed: %s", e)

    async def _gen_body():
        """Yield preflight, chunk progress and final diarized results as SSE events."""
        # ── Preflight — run INSIDE the stream, never before it (#1196) ──
        # This whole block used to run in the endpoint body, before the
        # StreamingResponse existed — i.e. OUTSIDE the stream's terminal-event
        # contract (#516). Two real-world consequences (issue #1196):
        #   * an exception on any unguarded line became an HTTP 500, whose
        #     body EventSource cannot read — the UI could only show the
        #     generic "Transcribe stream dropped … likely ASR backend failed"
        #     guess while a perfectly alive backend knew the real cause;
        #   * not a single byte (not even response headers) went out until
        #     the ASR load finished — a first-run weight download can mean
        #     minutes of total silence, tripping Chrome's hard ~5 min
        #     no-response timeout (and any reverse-proxy timeout in front of
        #     a Docker install), severing the stream with that same generic
        #     message.
        # In here, headers + a first comment go out immediately, keepalive
        # comments flow while the ASR backend loads, and ANY preflight crash
        # lands in gen()'s last-resort finalizer as a structured `error` +
        # terminal `done`.
        # Crash forensics (#1164): transcription is a prime OOM-kill site (ASR
        # model loading on top of a resident TTS model). Record that one started
        # so an unclean death is attributable. Kind only — never media content.
        from core.run_sentinel import touch_activity
        touch_activity("transcribe", "dub")

        job = _get_job(job_id)

        # Subtitles imported or a dub published while this pass runs win over
        # its result.
        start_rev = segments_revision(job) if job else 0

        # The durable job is written before the terminal SSE events below. If
        # the renderer, proxy, or backend connection drops in that narrow
        # window, reconnecting must replay the completed result instead of
        # running a second whole-file ASR pass. This is deliberately gated by
        # an explicit completion marker so partial work and imported subtitle
        # rows still take their established paths.
        if reanalyze_speakers:
            if not job or not isinstance(job.get("segments"),list) or not job["segments"]:
                yield _sse_event("error",{"code":"dub_transcript_required",
                    "detail":"Transcribe the source before analyzing its speakers."})
                yield _sse_event("done",{})
            else:
                # The analysis claims the job like a transcription, clearing a
                # stop an earlier cancel left. While another pass still owns it
                # (one winding down after its Stop), that pass keeps its stop,
                # so it can never save over this one.
                replaced = lambda: False  # noqa: E731
                if job_id not in _TRANSCRIBE_RUNS:
                    _claim_transcription(job_id, job, _run_token, _started)
                    replaced = lambda: _TRANSCRIBE_RUNS.get(job_id) is not _run_token  # noqa: E731
                async for event in _reanalyze_speakers(
                    job_id, job, num_speakers, _speaker_cancelled, replaced,
                ):
                    yield event
            return

        if job and job.get("transcription_complete") and isinstance(job.get("segments"), list):
            yield _sse_event("final", {
                "segments": job["segments"],
                "source_lang": job.get("source_lang_override") or job.get("source_lang"),
                "full_transcript": job.get("full_transcript") or "",
                "speaker_clones": job.get("cast_sources", {}),
                "cast_sources": job.get("cast_sources", {}),
            })
            # A dropped connection may have lost the live warning; recompute it
            # from the saved job so Retry still names the default-voice speakers.
            from services.speaker_clone import voice_fallback_warning
            replay_warning = voice_fallback_warning(job["segments"], job.get("cast_sources"))
            if replay_warning:
                yield _sse_event("warning", replay_warning)
            yield _sse_event("done", {})
            return

        # Only a pass that transcribes claims the job: replaying a saved result
        # or reanalyzing speakers must not stop a transcription in progress.
        _stopped = (
            _claim_transcription(job_id, job, _run_token, _started)
            if job is not None
            else (lambda: False)
        )

        preflight_error: Optional[str] = None
        # Extra machine-readable fields merged into the preflight `error` SSE event
        # (e.g. the typed asr_model_missing payload → download-CTA in the UI).
        preflight_payload: Optional[dict] = None
        asr_audio_target: Optional[str] = None
        _asr_backend = None
        scene_cuts: list = []
        # Defaulted here, not just inside the preflight block below: it is read from
        # _gen_body (separated_vocals=), so a preflight that bails early would
        # otherwise leave it unbound and raise NameError instead of the real error.
        asr_on_vocals = False
        asr_deadline = None

        if not job:
            preflight_error = "Job not found. It may have been cleaned up or was never created."
        else:
            asr_audio_target = job.get("vocals_path")
            if not asr_audio_target or not os.path.exists(asr_audio_target):
                asr_audio_target = job.get("audio_path")
            try:
                asr_deadline = await probe_transcribe_deadline(asr_audio_target or "")
            except ASRTimeoutError:
                from core.public_errors import stream_failure
                preflight_payload = stream_failure("transcription_timeout")
                preflight_error = preflight_payload["detail"]
            # The TTS core model is loaded here for exactly one reason: to harvest a
            # preloaded `_asr_pipe` off it (passed to get_active_asr_backend below).
            # That attribute is only ever set by VoiceStudio.from_pretrained under
            # OMNIVOICE_PRELOAD_TTS_ASR, which is off by default — so in the default
            # config this loaded ~3 GB, harvested None, and then offload_tts_for_asr()
            # freed it again 60 lines below. On unified memory that offload is a full
            # UNLOAD (#1119), so dub_generate later cold-reloaded the same model (~8s).
            # Every dub paid load → unload → reload for an attribute that was always
            # None. Load it only when there is actually something to harvest.
            _model = None
            if _preload_pytorch_tts_asr() and preflight_error is None:
                # Guard the model load: if it raises, the SSE stream would otherwise die
                # before emitting any event, and the UI shows a misleading generic
                # "stream dropped" message instead of the real cause (issue #255).
                try:
                    # Same keepalive treatment as the ASR load below: a cold
                    # TTS load can outlast a reverse proxy's per-read idle
                    # timeout (~60-120 s nginx/Caddy defaults) — the initial
                    # open comment stops the browser's no-response clock but
                    # does not reset a proxy's idle timer.
                    _model_task = asyncio.ensure_future(get_model())
                    _load_tasks.append(_model_task)
                    _model_task.add_done_callback(
                        lambda f: f.cancelled() or f.exception()
                    )
                    while True:
                        remaining = remaining_s(asr_deadline)
                        if remaining <= 0:
                            raise ASRTimeoutError("ASR model preload deadline expired")
                        _done, _ = await asyncio.wait(
                            {_model_task}, timeout=min(ASR_LOAD_KEEPALIVE_S, remaining)
                        )
                        if _done:
                            break
                        yield b": tts-load keepalive\n\n"
                    _model = _model_task.result()
                except ModelLicenceNotAccepted:
                    # Only a best-effort harvest of a preloaded ASR pipe; the TTS
                    # model's licence is asked for when it is actually used.
                    logger.info("transcribe preflight: TTS model licence not accepted; skipping preload")
                    _model = None
                except ASRTimeoutError:
                    from core.public_errors import stream_failure
                    preflight_payload = stream_failure("transcription_timeout")
                    preflight_error = preflight_payload["detail"]
                except Exception as e:
                    logger.error(
                        "transcribe preflight: model load failed (job=%s): %s",
                        log_safe(job_id), log_safe(e),
                    )
                    from core.failure import build_failure
                    f = build_failure(e, stage="transcribe-preflight", include_diagnostic=False)
                    preflight_error = f["reason"] + (f" — {f['hint']}" if f.get("hint") else "")
                    _model = None
            if preflight_error is None:
                asr_audio_target = job.get("vocals_path")
                if not asr_audio_target or not os.path.exists(asr_audio_target):
                    asr_audio_target = job.get("audio_path")
                # #963: onset snapping is only trustworthy on the Demucs vocals
                # track. When separation failed/was skipped, dub_pipeline sets
                # vocals_path to the mixed audio_path — so compare paths instead
                # of trusting the key's presence.
                asr_on_vocals = bool(asr_audio_target) and asr_audio_target != job.get("audio_path")
                if not asr_audio_target or not os.path.exists(asr_audio_target):
                    preflight_error = "No audio available for transcription."
                else:
                    from services.asr_backend import (
                        ASRModelMissingError,
                        active_backend_id,
                        asr_enabled,
                        asr_model_missing_detail,
                        asr_model_missing_error,
                        load_active_asr_backend,
                        run_transcribe_guarded as guard_asr_stage,
                    )
                    # TTS-only install: no ASR model on disk. Bail BEFORE any
                    # backend is constructed/loaded — the whisper backends would
                    # otherwise silently auto-download multi-GB weights from HF.
                    # Typed payload → the UI renders a one-click download CTA.
                    # A preloaded `_asr_pipe` only substitutes for the
                    # *pytorch-whisper* backend (its sole consumer) — any other
                    # active backend still loads its own weights, so the preflight
                    # must run for them even when the pipe is present.
                    _missing = None
                    _skip_preflight = asr_enabled() and (
                        getattr(_model, "_asr_pipe", None) is not None
                        and active_backend_id() == "pytorch-whisper"
                    )
                    if not _skip_preflight:
                        try:
                            preflight = asyncio.ensure_future(guard_asr_stage(
                                _cpu_pool, asr_model_missing_error,
                                what="Dub ASR model preflight", deadline=asr_deadline,
                            ))
                            _load_tasks.append(preflight)
                            async for ping in _ping_while(preflight):
                                yield ping
                            _missing = preflight.result()
                        except ASRTimeoutError:
                            from core.public_errors import stream_failure
                            preflight_payload = stream_failure("transcription_timeout")
                            preflight_error = preflight_payload["detail"]
                    if _missing is not None:
                        preflight_error = asr_model_missing_detail(_missing)
                        preflight_payload = _missing
                    if _missing is None and preflight_error is None:
                        try:
                            loop = asyncio.get_running_loop()

                            def prepare_asr():
                                try:
                                    offload_tts_for_asr()
                                    _tts_offloaded["v"] = True
                                except Exception as exc:
                                    logger.warning("Could not free TTS memory before ASR load: %s", exc)
                                backend = load_active_asr_backend(asr_pipe=getattr(_model, "_asr_pipe", None))
                                _loaded_asr["backend"] = backend
                                return backend

                            _asr_load_pending["v"] = True
                            fut = asyncio.ensure_future(guard_asr_stage(
                                _gpu_pool, lambda: _asr_work.run(prepare_asr),
                                what="Dub ASR load", deadline=asr_deadline,
                            ))
                            _load_tasks.append(fut)
                            fut.add_done_callback(
                                lambda completed: completed.cancelled() or completed.exception()
                            )
                            while True:
                                done, _ = await asyncio.wait(
                                    {fut}, timeout=ASR_LOAD_KEEPALIVE_S
                                )
                                if done:
                                    break
                                yield b": asr-load keepalive\n\n"
                            _asr_backend = fut.result()
                            _asr_load_pending["v"] = False
                        except ASRTimeoutError:
                            from core.public_errors import stream_failure
                            preflight_payload = stream_failure("transcription_timeout")
                            preflight_error = preflight_payload["detail"]
                        except ASRModelMissingError as exc:
                            preflight_error = asr_model_missing_detail(exc.payload)
                            preflight_payload = exc.payload
                        except ModelLicenceNotAccepted as exc:
                            preflight_error = str(exc)
                            preflight_payload = exc.detail()
                        except Exception as exc:
                            logger.error(
                                "ASR backend initialization failed (%s)",
                                type(exc).__name__,
                            )
                            from core.failure import build_failure
                            failure = build_failure(
                                exc,
                                stage="transcribe-preflight",
                                include_diagnostic=False,
                            )
                            hint = f" — {failure['hint']}" if failure.get("hint") else ""
                            preflight_error = (
                                f"ASR backend initialization failed: {failure['reason']}{hint}"
                            )
                    scene_cuts = job.get("scene_cuts") or []

        if preflight_error:
            # Always follow a terminal `error` with `done` so the stream closes
            # via a named event, not a raw connection drop. A bare error+close
            # races the browser's native EventSource error (which carries no
            # `data`); if that native error wins, the client falls back to the
            # misleading generic "stream dropped … ASR backend failed" message
            # and the real cause (in `detail`) is lost (#578).
            yield _sse_event("error", {"detail": preflight_error, "retryable": True,
                                       **(preflight_payload or {})})
            yield _sse_event("done", {})
            return
        import math
        import tempfile
        loop = asyncio.get_running_loop()

        def _load():
            audio_np, sr = sf.read(asr_audio_target, dtype="float32")
            if audio_np.ndim > 1:
                audio_np = audio_np.mean(axis=1)
            return audio_np, sr

        try:
            from services.asr_backend import run_transcribe_guarded as guard_asr_stage
            audio_work = asyncio.ensure_future(guard_asr_stage(
                _cpu_pool, _load, what="Dub audio decode", deadline=asr_deadline,
            ))
            async for ping in _ping_while(audio_work):
                yield ping
            audio_np, sr = audio_work.result()
        except ASRTimeoutError as exc:
            from core import diagnostic_reports
            from core.public_errors import stream_failure
            yield _sse_event("error", {**stream_failure("transcription_timeout"),
                                       **diagnostic_reports.handled_fields(exc)})
            yield _sse_event("done", {})
            return
        except Exception as exc:
            # Terminal error → always emit `done` (see preflight note, #578).
            from core import diagnostic_reports
            from core.public_errors import stream_failure
            yield _sse_event("error", {**stream_failure("transcription_failed"),
                                       **diagnostic_reports.handled_fields(exc)})
            yield _sse_event("done", {})
            return

        total = float(len(audio_np)) / float(sr) if sr else 0.0
        # Some backends (FunASR with a speaker model) only label speakers
        # consistently within one transcribe() call, so they get the entire
        # recording as a single chunk instead of fixed-size slices.
        whole_file_mode = bool(getattr(_asr_backend, "requires_full_audio_for_speaker_consistency", False))
        if whole_file_mode and total > 0:
            chunk_len = total
        else:
            chunk_len = TRANSCRIBE_CHUNK_S
        if whole_file_mode:
            chunk_timeout = transcribe_budget_s(total)
            chunk_timeout_env = "OMNIVOICE_ASR_TRANSCRIBE_TIMEOUT_S"
        else:
            chunk_timeout = TRANSCRIBE_CHUNK_TIMEOUT_S
            chunk_timeout_env = "OMNIVOICE_TRANSCRIBE_CHUNK_TIMEOUT_S"
        chunks_n = max(1, math.ceil(total / chunk_len)) if total > 0 else 1
        yield _sse_event("start", {"duration": total, "chunks": chunks_n, "chunk_s": chunk_len})

        all_segments: list[dict] = []
        # Words (global-timeline) retained so diarization can re-split a segment
        # that spans two speakers' turns at the word boundary (#486).
        all_words: list = []
        raw_phrases: list[dict] = []
        detected_lang = None
        next_seg_id = 0
        chunk_errors: list[str] = []
        chunk_error_codes: list[str] = []
        chunk_handled: dict = {}
        # Speaker turns from an ASR backend that diarizes inline (FunASR cam++).
        # When present, _diarize() uses them and skips pyannote (Phase 2, #182).
        asr_speaker_turns: list[dict] = []

        for i in range(chunks_n):
            if _stopped():
                yield _sse_event("aborted", {})
                return
            t0 = i * chunk_len
            t1 = min(total, t0 + chunk_len)
            s_from = int(t0 * sr)
            s_to = int(t1 * sr)
            chunk_arr = audio_np[s_from:s_to]
            if len(chunk_arr) == 0:
                continue

            def _transcribe_chunk(arr=chunk_arr, offset=t0, local_sr=sr):
                """Transcribe with a supported language hint and shift times to the full audio."""
                # Route through the active backend (WhisperX by default).
                # Backends all take a file path, so write the chunk first.
                try:
                    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
                    tmp.close()
                    try:
                        _safe_soundfile_write(tmp.name, arr, local_sr)
                        language = asr_source_language(
                            job.get("source_lang_override"),
                            getattr(_asr_backend, "id", None),
                        )
                        kwargs = transcribe_request_kwargs(_asr_backend, {"language": language or None})
                        r = _asr_backend.transcribe(tmp.name, word_timestamps=True, **kwargs)
                    finally:
                        try: os.remove(tmp.name)
                        except OSError: pass
                    shifted = []
                    for c in r.get("chunks", []) or []:
                        ts = c.get("timestamp", (0.0, 0.0)) or (0.0, 0.0)
                        a0 = (ts[0] if ts[0] is not None else 0.0) + offset
                        a1 = (ts[1] if ts[1] is not None else 0.0) + offset
                        shifted.append({"text": c.get("text", ""), "timestamp": (a0, a1)})
                    # Inline-diarization speaker turns (FunASR cam++), offset-shifted
                    # to the full-audio timeline so _diarize() can use them.
                    turns = []
                    for seg in r.get("segments", []) or []:
                        spk = seg.get("speaker")
                        s0, s1 = seg.get("start"), seg.get("end")
                        if spk is None or s0 is None or s1 is None:
                            continue
                        turns.append({"start": s0 + offset, "end": s1 + offset, "speaker": spk})
                    return {"chunks": shifted, "language": r.get("language"), "speaker_turns": turns}
                except Exception as exc:
                    # Keep diagnostics local and fixed-shape. In particular,
                    # CUDA OOM, a missing ffmpeg and a closed stdio pipe are
                    # distinct, actionable recovery classes rather than the
                    # generic "no segments" dead end.
                    is_memory = isinstance(exc, torch.OutOfMemoryError)
                    logger.error(
                        "Chunk transcription failed (backend=%s; class=%s; details withheld)",
                        _asr_backend.id,
                        type(exc).__name__,
                    )
                    from core.public_errors import stream_failure, transcription_failure_code
                    failure = stream_failure(
                        "transcription_memory" if is_memory else transcription_failure_code(exc)
                    )
                    return {
                        "chunks": [],
                        "language": None,
                        "error": failure["detail"],
                        "error_code": failure["code"],
                    }

            # Retry an ordinary completed failure once. A timed-out native call
            # is different: its thread is still executing and must not overlap
            # a retry against the same backend (#1669).
            part = None
            timed_out = False
            for _attempt in range(1, _CHUNK_TRANSCRIBE_ATTEMPTS + 1):
                # Run as a task and poll so pings keep the EventSource alive.
                task = asyncio.ensure_future(run_transcribe_guarded(
                    _gpu_pool, lambda: _asr_work.run(_transcribe_chunk),
                    what=f"Dub chunk {i + 1}/{chunks_n}",
                    timeout=chunk_timeout,
                    timeout_env=chunk_timeout_env,
                    deadline=asr_deadline if whole_file_mode else None,
                ))
                while True:
                    done, _ = await asyncio.wait({task}, timeout=5.0)
                    if done:
                        break
                    yield _sse_event("ping", {})
                try:
                    part = task.result()
                except ASRTimeoutError as exc:
                    from core import diagnostic_reports
                    chunk_handled.update(diagnostic_reports.handled_fields(exc))
                    # Python cannot kill an in-process native transcribe. Do
                    # not swap pools and retry over the still-running call:
                    # concurrent whisperx/CTranslate2 access caused the native
                    # Windows access violation in #1669. Stop this transcript;
                    # the worker remains honestly occupied until it exits.
                    timed_out = True
                    logger.error(
                        "Transcribe chunk %d/%d exceeded %.0fs limit (attempt %d/%d, job=%s)",
                        i + 1, chunks_n, chunk_timeout, _attempt, _CHUNK_TRANSCRIBE_ATTEMPTS, log_safe(job_id),
                    )
                    from core.public_errors import stream_failure
                    failure = stream_failure("transcription_timeout")
                    part = {
                        "chunks": [],
                        "language": None,
                        "error": failure["detail"],
                        "error_code": failure["code"],
                    }
                # Retry only a completed failure. A timed-out native call keeps
                # its worker until it exits and cannot safely overlap a retry.
                if part is not None and not part.get("error"):
                    break
                if timed_out:
                    break
                if not timed_out and _attempt < _CHUNK_TRANSCRIBE_ATTEMPTS:
                    logger.warning(
                        "Retrying transcribe chunk %d/%d after failure/timeout (next attempt %d/%d, job=%s)",
                        i + 1, chunks_n, _attempt + 1, _CHUNK_TRANSCRIBE_ATTEMPTS, log_safe(job_id),
                    )
                    # A completed exception did not leave native work behind,
                    # so retrying this same audio window is safe.
            if part.get("error"):
                chunk_errors.append(part["error"])
                if part.get("error_code"):
                    chunk_error_codes.append(part["error_code"])
                logger.warning("Chunk %d/%d error: %s", i + 1, chunks_n, log_safe(part["error"]))
            if timed_out:
                break
            if detected_lang is None and part.get("language"):
                detected_lang = part["language"]
            asr_speaker_turns.extend(part.get("speaker_turns") or [])
            for item in part.get("chunks") or []:
                try:
                    timestamp = item.get("timestamp")
                    start = float(timestamp[0])
                    end = float(timestamp[1])
                except (TypeError, ValueError, IndexError):
                    continue
                text = (item.get("text") or "").strip()
                if text and end > start:
                    raw_phrases.append({"start": start, "end": end, "text": text})
            chunk_segs = segment_transcript(part, duration=t1, scene_cuts=scene_cuts)
            # Same word source segment_transcript used (already global-timeline),
            # kept for the post-diarization speaker re-split (#486).
            try:
                all_words.extend(_words_from_whisper(part))
            except Exception:
                pass
            # Onset alignment (#280, #963, #3419) runs on the final
            # speaker-specific lines after the diarization re-split below,
            # never here: moving a shared segment's start or end before the
            # re-split drops a whispered speaker's words from it.
            # Provisional per-chunk labels for the streaming UI only — the
            # final diarization pass below overwrites them. Honor the user's
            # speaker-count hint here too so the interim view doesn't flip
            # between 2 and N speakers.
            chunk_segs = assign_speakers_heuristic(chunk_segs, num_speakers)
            for s in chunk_segs:
                s["id"] = f"s{next_seg_id:05x}"
                s["text_original"] = s.get("text", "")
                next_seg_id += 1
            all_segments.extend(chunk_segs)
            yield _sse_event("segments", {
                "chunk": i, "total_chunks": chunks_n,
                "segments": chunk_segs,
                "progress": (i + 1) / chunks_n,
                "error": part.get("error"),
                "error_code": part.get("error_code"),
            })

        if _stopped():
            yield _sse_event("aborted", {})
            return

        # Empty-transcription guard: if every chunk came back with zero
        # segments we can't proceed to diarization/clone extraction. Emit an
        # actionable error so the UI can surface a Retry instead of silently
        # landing in an empty editor. Commonly caused by a first-run model
        # download failure, a PyTorch 2.6 weights_only regression inside
        # whisperx's VAD load, or an unsupported audio format.
        if not all_segments:
            # Deduplicate while preserving order so one root cause doesn't
            # repeat N times in the UI toast. Sanitize each message so home
            # paths / tokens from a backend traceback never leak (#255).
            from core.failure import sanitize, build_failure
            seen = set()
            uniq: list[str] = []
            for msg in chunk_errors:
                s = sanitize(msg)
                if s and s not in seen:
                    seen.add(s)
                    uniq.append(s)
            if uniq:
                # Chunk failures already carry a complete recovery message.
                # Do not prepend another generic sentence to it.
                detail = " | ".join(uniq[:3])
                # Add the actionable hint for a recognized failure class
                # (e.g. pkg_resources missing → install setuptools).
                hint = build_failure(" ".join(uniq), stage="transcribe", include_diagnostic=False).get("hint")
                if hint:
                    detail += f" — {hint}"
            else:
                detail = (
                    "Transcription produced no segments. The audio may be silent, "
                    "too short, or in an unsupported format. Try re-uploading or "
                    "check that the source has an audible speech track."
                )
            logger.error("transcribe yielded 0 segments (job=%s): %s", log_safe(job_id), log_safe(detail))
            payload = {"detail": detail, "retryable": True}
            if chunk_error_codes:
                payload["code"] = chunk_error_codes[0]
            yield _sse_event("error", {**payload, **chunk_handled})
            yield _sse_event("done", {})
            return

        def _diarize():
            """Returns (segments, warning_payload_or_None, labels_source).

            `labels_source` records where the speaker labels came from —
            `"pyannote"` | `"turns"` | `"heuristic"` — so downstream
            auto-clone extraction can refuse to cut reference audio from
            gap-based estimates (a mixed-speaker reference is how "made up"
            clone voices happen).

            `warning_payload` is a structured dict
            `{detail, error_class, docs_url}` whenever we silently fell back
            to the silence-gap heuristic (no HF_TOKEN, model unavailable,
            license not accepted, or pyannote raised) — or whenever the
            user's `num_speakers` hint could not be honored exactly. The
            heuristic only detects speaker turns from >1.2s silences, so a
            rapid-fire man↔woman exchange will read as one speaker. Issue
            #78 — we attach an `error_class` so the front-end's errorDocsMap
            can render a "See docs" deeplink instead of a dead-end toast.
            """
            from services.model_manager import (
                DIARIZATION_ERR_LICENSE,
                DIARIZATION_ERR_NO_TOKEN,
                DIARIZATION_ERR_MISSING,
            )
            from core import error_docs_map

            def _hint_suffix() -> str:
                """Honest caveat appended to heuristic-fallback warnings when a
                multi-speaker hint is set: the count is now honored, but the
                heuristic can't attribute voices. (A hint of 1 IS fully
                honored — one label — so it needs no caveat.)"""
                if not num_speakers or num_speakers < 2:
                    return ""
                return (
                    f" Your speaker-count setting ({num_speakers}) is only "
                    f"approximately honored: the heuristic cycles "
                    f"{num_speakers} speaker labels on silence gaps instead "
                    f"of recognizing voices, so lines may be attributed to "
                    f"the wrong speaker."
                )

            def _use_turns(crash: Exception | None = None, err_sentinel=None):
                """Label from the ASR backend's inline speaker turns; warn when
                that means the user's explicit count can't be enforced."""
                logger.info(
                    "Using inline ASR diarization (%d turns)%s.",
                    len(asr_speaker_turns),
                    "" if crash else "; skipping pyannote",
                )
                assigned = assign_speakers_from_turns(all_segments, asr_speaker_turns)
                # #486: split any segment that spans two speakers' turns at the
                # word boundary (single-speaker segments pass through unchanged).
                resplit = resplit_segments_by_turns(assigned, all_words, asr_speaker_turns)
                if not num_speakers:
                    return resplit, None, "turns"
                error_class = (
                    "HF_AUTH_FAILED"
                    if err_sentinel == DIARIZATION_ERR_NO_TOKEN
                    else "PYANNOTE_LICENSE_REQUIRED"
                )
                if crash:
                    detail = (
                        f"Speaker diarization crashed mid-run "
                        f"({type(crash).__name__}); falling back to the ASR "
                        f"engine's built-in speaker turns. Speaker-count hint "
                        f"ignored: the detected count may differ from the "
                        f"{num_speakers} you set."
                    )
                else:
                    detail = (
                        f"Speaker-count hint ignored: pyannote diarization is "
                        f"unavailable, so the ASR engine's built-in speaker "
                        f"turns were used and the detected count may differ "
                        f"from the {num_speakers} you set. Set up diarization "
                        f"(Model Catalogue → Other weights → pyannote) to enforce an exact "
                        f"speaker count."
                    )
                return resplit, {
                    # A licence-blocked diarisation model carries its typed
                    # payload (code + models) through to the client (#2689).
                    **(err_sentinel if isinstance(err_sentinel, dict) else {}),
                    "detail": detail,
                    "error_class": error_class,
                    "docs_url": error_docs_map.lookup(error_class),
                    "speaker_hint": {"requested": num_speakers, "status": "ignored"},
                }, "turns"

            # The active ASR backend already diarized inline (FunASR cam++):
            # its turns are the fast path and skip pyannote entirely (#182) —
            # but ONLY when the user didn't set an explicit speaker count.
            # An explicit speaker count can't be pushed through the shared ASR
            # contract to inline turns, so in that case prefer pyannote. If pyannote
            # fails to load we still keep the inline turns and tell the user.
            diar_pipe = None
            err_sentinel = None
            if asr_speaker_turns:
                if num_speakers:
                    diar_pipe, err_sentinel = _diarization_pipeline_checked()
                if not diar_pipe:
                    return _use_turns(err_sentinel=err_sentinel)
                logger.info(
                    "num_speakers=%d set: preferring pyannote over %d inline "
                    "ASR turns (only pyannote honors an exact count).",
                    num_speakers, len(asr_speaker_turns),
                )
            else:
                diar_pipe, err_sentinel = _diarization_pipeline_checked()
            if not diar_pipe and isinstance(err_sentinel, dict):
                # The selected diarisation model's licence is not accepted
                # (#2689): no model ran; say so with the typed payload so the
                # client can offer acceptance, and label by silence gaps.
                return (
                    assign_speakers_heuristic(all_segments, num_speakers),
                    {
                        **err_sentinel,
                        "detail": err_sentinel["message"]
                        + " Using silence gaps for now; rapid speaker turns may be merged."
                        + _hint_suffix(),
                        "error_class": "MODEL_LICENCE_REQUIRED",
                        "docs_url": error_docs_map.lookup("MODEL_LICENCE_REQUIRED"),
                    },
                    "heuristic",
                )
            if not diar_pipe:
                # Phase 1 AUTH-01: ask the resolver (App → Env → HF-CLI),
                # not just the env var. This is the #35 fix — users who
                # ran `huggingface-cli login` previously saw the "no
                # HF_TOKEN" branch even though the library would have
                # read the token. Now the cascade is honoured.
                from services import token_resolver
                resolved = token_resolver.resolve()

                if err_sentinel == DIARIZATION_ERR_MISSING:
                    from services.diarization_runtime import SORTFORMER, selected_backend
                    native_selected = selected_backend() == SORTFORMER
                    detail = (
                        "Native Sortformer files are missing. Install audiocpp_cli beside "
                        "the audio.cpp native bundle in Settings > Models > "
                        "Diarisation, then retry transcription. "
                        "Using silence gaps for now; rapid speaker turns may be merged."
                    ) if native_selected else (
                        "Speaker diarization files are missing or incomplete. "
                        "Install or repair pyannote in Settings > Models > Diarisation, "
                        "then retry transcription. No models were downloaded during "
                        "this job. Using silence gaps for now; rapid speaker turns "
                        "may be merged."
                    )
                    error_class = "DIARIZATION_MODEL_MISSING"
                elif err_sentinel == DIARIZATION_ERR_NO_TOKEN:
                    detail = (
                        "Speaker diarization is disabled because no HuggingFace token "
                        "was found in any source (Settings → API Keys, the HF_TOKEN "
                        "env var, or ~/.cache/huggingface/token from `huggingface-cli "
                        "login`). To detect multiple speakers, set a token in one of "
                        "those places and accept the pyannote/speaker-diarization-3.1 "
                        "license at huggingface.co. Falling back to a silence-gap "
                        "heuristic — turns with no audible pause between them will "
                        "be merged into one speaker."
                    )
                    error_class = "HF_AUTH_FAILED"
                elif err_sentinel == DIARIZATION_ERR_LICENSE:
                    who = resolved.username if resolved else "(not signed in)"
                    detail = (
                        f"Speaker diarization model is gated — the "
                        f"pyannote/speaker-diarization-3.1 license has not been "
                        f"accepted on HuggingFace by this account "
                        f"(user={who}). Visit "
                        f"huggingface.co/pyannote/speaker-diarization-3.1 AND "
                        f"huggingface.co/pyannote/segmentation-3.0 while signed "
                        f"in and click 'Agree and access repository' on both, "
                        f"then restart this dub job. Falling back to a "
                        f"silence-gap heuristic; rapid speaker turns may be "
                        f"merged into one speaker."
                    )
                    error_class = "PYANNOTE_LICENSE_REQUIRED"
                else:
                    # err_sentinel == DIARIZATION_ERR_LOAD (or unexpected None
                    # with a resolved token — historical safety net).
                    detail = (
                        "The installed speaker diarization model failed to load. "
                        "See Settings > Logs > Backend for "
                        "the underlying error. Falling back to a silence-gap "
                        "heuristic; rapid speaker turns may be merged."
                    )
                    from core.windows_rocm.pipelines import pipeline_error
                    if compatibility := pipeline_error():
                        detail += " " + compatibility
                    error_class = "DIARIZATION_LOAD_FAILED"
                warning = {
                    "detail": detail + _hint_suffix(),
                    "error_class": error_class,
                    "docs_url": error_docs_map.lookup(error_class),
                }
                if num_speakers:
                    warning["speaker_hint"] = {
                        "requested": num_speakers,
                        "status": "approximate" if num_speakers > 1 else "honored",
                    }
                return (
                    assign_speakers_heuristic(all_segments, num_speakers),
                    warning,
                    "heuristic",
                )
            try:
                # Pass the user's speaker-count hint through to pyannote when
                # provided (#274). pyannote's apply() accepts num_speakers;
                # omit it entirely when None so we don't depend on the kwarg
                # existing in every pyannote build.
                from services.diarization_native import NativeSortformer
                if isinstance(diar_pipe, NativeSortformer):
                    diar = diar_pipe(
                        asr_audio_target, num_speakers=num_speakers, job_id=job_id,
                        cancel_check=lambda: _stopped() or task_manager.is_cancelled(job_id),
                    )
                elif num_speakers:
                    logger.info("Diarizing with num_speakers=%d (user hint)", num_speakers)
                    diar = diar_pipe(asr_audio_target, num_speakers=num_speakers)
                else:
                    diar = diar_pipe(asr_audio_target)
                # #486: label, then split any segment that spans two speakers'
                # turns at the word boundary (single-speaker segments pass
                # through unchanged).
                resplit = label_segments_by_diarization(all_segments, all_words, diar)
                recovered = _recover_from_phrase_embeddings(
                    diar_pipe,
                    resplit,
                    phrases=raw_phrases,
                    requested_speakers=num_speakers,
                    audio_target=asr_audio_target,
                    segments=all_segments,
                    words=all_words,
                )
                if recovered is not None:
                    recovered_segments, separation = recovered
                    logger.info(
                        "Recovered a rapid two-speaker exchange from %d phrases (separation %.3f)",
                        len(raw_phrases),
                        separation,
                    )
                    return recovered_segments, None, "phrase_embeddings"
                return resplit, None, "audiocpp-sortformer" if isinstance(diar_pipe, NativeSortformer) else "pyannote"
            except Exception as e:
                logger.exception("Diarization failed")
                # Inline ASR turns beat the silence-gap heuristic as a crash
                # fallback (this path is reachable with turns present since a
                # set num_speakers routes turns-jobs through pyannote).
                if asr_speaker_turns:
                    return _use_turns(crash=e)
                # Mid-run failure — classify against the same sentinels so a
                # post-load 401 (rare but possible after a token rotation)
                # still gets the right docs deeplink.
                from services.model_manager import _classify_diarization_error
                err_class_post = _classify_diarization_error(e)
                error_class = (
                    "PYANNOTE_LICENSE_REQUIRED"
                    if err_class_post == DIARIZATION_ERR_LICENSE
                    else "PYANNOTE_LICENSE_REQUIRED"  # LOAD failures land here too
                )
                warning = {
                    "detail": (
                        f"Speaker diarization crashed mid-run "
                        f"({type(e).__name__}); falling back to a silence-gap "
                        f"heuristic. Rapid speaker turns may be merged."
                        + _hint_suffix()
                    ),
                    "error_class": error_class,
                    "docs_url": error_docs_map.lookup(error_class),
                }
                if num_speakers:
                    warning["speaker_hint"] = {
                        "requested": num_speakers,
                        "status": "approximate" if num_speakers > 1 else "honored",
                    }
                return (
                    assign_speakers_heuristic(all_segments, num_speakers),
                    warning,
                    "heuristic",
                )

        fut_diar = loop.run_in_executor(_gpu_pool, lambda: _asr_work.run(_diarize))
        async for _ping in _ping_while(fut_diar):
            yield _ping
        final_segs, diar_warning, labels_source = fut_diar.result()
        if _stopped() or task_manager.is_cancelled(job_id):
            yield _sse_event("aborted", {})
            return
        if diar_warning:
            logger.warning("diarization fallback: %s", diar_warning.get("detail"))
            payload = {
                "detail": diar_warning.get("detail"),
                "source": "diarization",
                "error_class": diar_warning.get("error_class"),
                "docs_url": diar_warning.get("docs_url"),
            }
            # Machine-readable trail of what happened to the user's
            # speaker-count hint (the `detail` text carries the human story).
            if diar_warning.get("speaker_hint"):
                payload["speaker_hint"] = diar_warning["speaker_hint"]
            yield _sse_event("warning", payload)

        from services.segmentation import deduplicate_chunk_segments
        final_segs = deduplicate_chunk_segments(final_segs)
        # #280: Whisper often stretches a segment's start back over leading
        # music/silence (speech begins at 0:03, transcript says 0.0 → the dub
        # plays 3 s early) and its end over trailing breaths. Snap each line to
        # its speech. `audio_np` is the track ASR ran on — vocals.wav when
        # Demucs succeeded; #963: on mixed audio snapping is disabled, since
        # every footstep/sigh/score cue is a false onset. #3419: starts and
        # ends gate on voiced speech, so this runs only on the final
        # speaker-specific lines: before the re-split, a whispered speaker
        # sharing a segment with a voiced one would be cut out of it.
        _align_to_speech(final_segs, audio_np, sr, asr_on_vocals)
        # Everything this pass derives is committed together at the end, so an
        # SRT import that lands while references are extracted is never mixed
        # with, or overwritten by, this transcript. The clone maps are replaced
        # wholesale: references cut for the previous transcript are keyed by
        # that transcript's segment ids and must not attach to this one's.
        commit: dict = {"segment_clones": {}, "speaker_clones": {}, "cast_sources": {}}

        def _ref_run_dir(fallback_dir: str) -> str:
            # One private folder per pass (see REFERENCE_RUNS_DIRNAME): an SRT
            # import landing mid-extraction keeps clips that this pass would
            # otherwise overwrite under the same names.
            if _ref_run["dir"] is None:
                _ref_run["dir"] = dub_pipeline.new_reference_run_dir(
                    _safe_job_dir(job_id) or fallback_dir
                )
            return _ref_run["dir"]

        # Auto-speaker-clone: sample each detected speaker's voice from the
        # Demucs-isolated vocals track and assign `auto:speaker_N` as the
        # default profile for their segments. This is what lets a user add a
        # new target language and have the ORIGINAL speaker speak it — the
        # central pro-grade dubbing promise.
        try:
            from services.speaker_clone import (
                auto_profile_id,
                build_cast_sources,
                extract_speaker_clones,
            )
            from services import speaker_clone as _speaker_clone_mod
            vocals_for_clone = job.get("vocals_path") or asr_audio_target
            clones = {}
            if labels_source == "heuristic":
                # Clone-purity guard: heuristic labels are silence-gap
                # estimates, not voice identity — a per-speaker reference cut
                # from them routinely concatenates two people's audio and the
                # clone sounds "made up". Skip auto-clones and say so instead
                # of shipping bad ones. (extract_speaker_clones enforces the
                # same guard internally; this branch exists to surface the
                # warning to the user.)
                logger.info(
                    "auto speaker clones skipped (labels_source=heuristic, job=%s)",
                    log_safe(job_id),
                )
                yield _sse_event("warning", {
                    "detail": CLONE_SKIP_HEURISTIC_MSG,
                    "source": "speaker_clone",
                })
            else:
                # Clones are written into THIS job's dir, never alongside the
                # vocals (#1331): on a content-hash cache hit vocals_path
                # points into an OLDER job's dir, so dirname(vocals) wrote the
                # new job's clone refs into a directory the user can delete by
                # removing that older history entry — after which every
                # single-segment regen silently rendered in the default voice.
                _clone_dir = _ref_run_dir(os.path.dirname(vocals_for_clone))
                fut_clones = loop.run_in_executor(
                    _cpu_pool,
                    lambda: extract_speaker_clones(
                        vocals_for_clone,
                        final_segs,
                        _clone_dir,
                        labels_source=labels_source,
                    ),
                )
                async for _ping in _ping_while(fut_clones):
                    yield _ping
                clones = fut_clones.result()
                if clones:
                    # Re-read each reference clip's text; bounded by the guard
                    # so a wedged ASR cannot hold a GPU-pool worker forever.
                    fut_refine = asyncio.ensure_future(run_transcribe_guarded(
                        _gpu_pool,
                        lambda: _asr_work.run(
                            lambda: _speaker_clone_mod.refine_ref_texts(clones, _asr_backend)
                        ),
                        what="Dub speaker reference text",
                    ))
                    async for _ping in _ping_while(fut_refine):
                        yield _ping
                    try:
                        clones = fut_refine.result()
                    except ASRTimeoutError as e:
                        logger.warning("speaker reference refinement timed out, keeping originals: %s", e)
            # Wave 3.2: per-segment clone refs. Cut each long-enough segment's
            # own reference from the vocals so the dub of each line matches the
            # prosody of its source line. Short lines fall back to the
            # per-speaker clone below. Default on; the user can force
            # per-speaker by disabling it (job["per_segment_refs"]).
            seg_clones = {}
            commit["per_segment_refs"] = per_segment_refs
            if per_segment_refs:
                try:
                    from services.speaker_clone import extract_segment_refs
                    seg_ids_for_clone = [s.get("id", i) for i, s in enumerate(final_segs)]
                    # Same #1331 rule as the per-speaker extraction above, and
                    # this is the DEFAULT path: per-segment references must
                    # live in THIS job's dir, or a cache-hit job's clips die
                    # with the older job they were written next to (both
                    # reviewers, on the first version of this fix).
                    _seg_clone_dir = _ref_run_dir(os.path.dirname(vocals_for_clone))
                    fut_seg_refs = loop.run_in_executor(
                        _cpu_pool, lambda: extract_segment_refs(
                            vocals_for_clone, final_segs, _seg_clone_dir,
                            seg_ids=seg_ids_for_clone,
                        ),
                    )
                    async for _ping in _ping_while(fut_seg_refs):
                        yield _ping
                    seg_clones = fut_seg_refs.result()
                    if seg_clones:
                        fut_seg_refine = asyncio.ensure_future(run_transcribe_guarded(
                            _gpu_pool,
                            lambda: _asr_work.run(
                                lambda: _speaker_clone_mod.refine_ref_texts(seg_clones, _asr_backend)
                            ),
                            what="Dub segment reference text",
                        ))
                        async for _ping in _ping_while(fut_seg_refine):
                            yield _ping
                        try:
                            seg_clones = fut_seg_refine.result()
                        except ASRTimeoutError as e:
                            logger.warning("segment reference refinement timed out, keeping originals: %s", e)
                        commit["segment_clones"] = seg_clones
                except Exception as e:
                    logger.warning("per-segment clone refs skipped: %s", e)

            cast_sources = build_cast_sources(final_segs, clones, seg_clones)
            commit["cast_sources"] = cast_sources
            if cast_sources:
                if clones:
                    commit["speaker_clones"] = clones
                # Default each segment's profile_id to its detected speaker's
                # auto-clone — but only if the user hasn't already assigned
                # something. (#486)
                #
                # We prefer the UI-visible `auto:{speaker}` id over the
                # per-segment `auto-seg:{id}` id even when a per-segment ref
                # exists, because the dub editor's Voice dropdown only renders
                # `auto:` options ("From Video → Speaker N"). An `auto-seg:`
                # value matches no <option>, so the row silently read
                # "Default" while the speaker was actually bound — exactly the
                # reported bug. The per-segment ref is NOT lost: dub_generate's
                # `auto:` branch transparently prefers this segment's own
                # per-segment ref (job["segment_clones"][seg_id]) when present,
                # so a row shown as "Speaker 1" still clones from its own line
                # when that line is long enough.
                for s in final_segs:
                    if s.get("profile_id"):
                        continue
                    spk = s.get("speaker_id") or "Speaker 1"
                    if spk in cast_sources:
                        # Keep one UI-visible value for pooled and per-segment
                        # sources. Generation resolves this line's own clip
                        # first and falls back to the speaker's best clip.
                        s["profile_id"] = auto_profile_id(spk)
        except Exception as e:
            logger.warning("speaker_clone extraction skipped: %s", e)

        previous_ref_run = None
        with dub_pipeline._dub_jobs_lock:
            # Checked again under the lock: a pass cancelled or replaced after
            # its last check above must not publish over the newer pass.
            stopped = _stopped()
            superseded = stopped or segments_revision(job) != start_rev
            if not superseded:
                previous_ref_run = job.get("ref_run")
                commit["ref_run"] = (
                    os.path.basename(_ref_run["dir"]) if _ref_run["dir"] else None
                )
                replace_source_segments(job, final_segs)
                job.update(commit)
                job.update(_source_language_state(job, detected_lang))
                job["full_transcript"] = " ".join(s.get("text", "") for s in final_segs)
                job["transcription_complete"] = True
                _save_job(job_id, job)
            else:
                # Report the subtitles the job now holds, so the editor shows
                # what a later dub will actually use.
                final_segs = job.get("segments") or []
        if stopped:
            yield _sse_event("aborted", {})
            return
        if superseded:
            logger.info(
                "Transcription result for %s discarded: subtitles were replaced while it ran",
                log_safe(job_id),
            )
        else:
            _ref_run["committed"] = True
            # The job no longer references the previous pass's clips.
            _job_dir = _safe_job_dir(job_id)
            if _job_dir and previous_ref_run and previous_ref_run != commit["ref_run"]:
                dub_pipeline.discard_reference_run(os.path.join(
                    _job_dir, dub_pipeline.REFERENCE_RUNS_DIRNAME,
                    os.path.basename(str(previous_ref_run)),
                ), job)
            # Name every speaker left without a source voice, including when
            # extraction failed outright (#3419). After the commit above, so
            # a disconnect here cannot discard the references the job holds.
            from services.speaker_clone import voice_fallback_warning
            fallback_warning = voice_fallback_warning(final_segs, commit["cast_sources"])
            if fallback_warning:
                yield _sse_event("warning", fallback_warning)

        # Restore TTS model to GPU now that ASR is done. unload() blocks
        # (gc.collect + CUDA cache drop) — run it on the GPU pool so the
        # event loop stays responsive; await it, because the TTS restore
        # below must not contend with the ASR weights for VRAM
        # (CodeRabbit review, #1198 — normal-completion half).
        if _asr_backend:
            try:
                fut_unload = loop.run_in_executor(
                    _gpu_pool, lambda: _asr_work.cleanup(_asr_backend.unload)
                )
                async for _ping in _ping_while(fut_unload):
                    yield _ping
                fut_unload.result()
            except Exception as e:
                logger.warning("Failed to unload ASR backend: %s", e)
            # Unload attempted once — don't retry from gen()'s finally.
            _loaded_asr["backend"] = None

        fut_restore = loop.run_in_executor(_cpu_pool, restore_tts_after_asr)
        async for _ping in _ping_while(fut_restore):
            yield _ping
        fut_restore.result()
        # Debt paid — don't make gen()'s finally repeat it.
        _tts_offloaded["v"] = False

        # The offload dance above is what made room; hand back whatever the
        # allocator is still holding on the accelerator this host actually
        # synthesizes on (MPS-only here left CUDA, XPU and Ascend NPU hosts
        # holding the freed blocks).
        fut_release = loop.run_in_executor(_gpu_pool, release_device_cache)
        async for _ping in _ping_while(fut_release):
            yield _ping
        fut_release.result()

        yield _sse_event("final", {
            "segments": final_segs,
            "source_lang": job.get("source_lang") or "",
            "full_transcript": job.get("full_transcript") or "",
            # The client only needs labels and durations. Never send host
            # paths or reference transcripts through this public event.
            "speaker_clones": job.get("cast_sources", {}),
            "cast_sources": job.get("cast_sources", {}),
        })
        yield _sse_event("done", {})

    async def gen():
        # First byte out the moment the stream starts (#1196): the browser's
        # no-response clock stops, buffering middlemen flush the headers, and
        # EventSource reports the stream open — all BEFORE the preflight
        # (which may load models for minutes) runs inside _gen_body. A
        # comment line is invisible to client event handlers.
        yield b": transcribe-stream open\n\n"
        # Terminal-event guard (#516): the SSE stream must NEVER close without a
        # terminal event. Any unanticipated exception in the body (e.g. an ASR
        # load that escapes the per-chunk handler) previously dropped the
        # connection, which the frontend can only report as "stream dropped,
        # likely ASR failed" — hiding the real cause. Emit a structured `error`
        # (with the actionable hint from build_failure) then `done`, so the user
        # sees the real failure + a Retry instead of a silent disconnect.
        try:
            async for ev in _gen_body():
                yield ev
        except Exception as exc:  # noqa: BLE001 — last-resort stream finalizer
            logger.error("Transcription stream failed unexpectedly (class=%s)", type(exc).__name__)
            from core.public_errors import stream_failure, transcription_failure_code
            from core import diagnostic_reports
            yield _sse_event("error", {**stream_failure(transcription_failure_code(exc)),
                                       **diagnostic_reports.handled_fields(exc)})
            yield _sse_event("done", {})
        finally:
            _release_transcription(job_id, _run_token)
            _speaker_cancelled.set()
            _asr_work.stop()
            for load_task in _load_tasks:
                if not load_task.done():
                    load_task.cancel()
            if _ref_run["dir"] and not _ref_run["committed"]:
                dub_pipeline.discard_reference_run(_ref_run["dir"], _get_job(job_id))
            # Last-resort VRAM release (see _loaded_asr above): covers crashes,
            # early terminal-error returns, and client disconnects
            # (GeneratorExit bypasses the except, never this finally).
            _b = _loaded_asr.get("backend")
            # Pay the TTS-restore debt on every exit path (#1191). Leaving it
            # unpaid is what stranded the TTS model on CPU after an abort or a
            # disconnect, degrading every later generation by 10-50x.
            _restore_tts = _tts_offloaded["v"]

            def _submit_tts_restore(_f=None):
                if _f is not None:
                    _log_bg_failure(_f, "Unloading ASR backend")
                # A loader that finished after its waiter left can have paid
                # the offload debt since this finalizer started.
                restore = _restore_tts or _tts_offloaded["v"]
                _tts_offloaded["v"] = False
                if restore:
                    _restore_tts_bg()

            def unload_loaded_asr():
                # Read after the native load drains, including a late result.
                backend = _loaded_asr.get("backend")
                _loaded_asr["backend"] = None
                if backend is not None:
                    backend.unload()

            if _b is not None or _asr_load_pending["v"]:
                # unload() blocks (gc.collect + CUDA cache drop can take
                # seconds) and this finally also runs under GeneratorExit,
                # where awaiting is illegal — so hand it to the GPU pool
                # fire-and-forget and retrieve the eventual exception
                # (CodeRabbit review, #1198).
                try:
                    _fut = asyncio.get_running_loop().run_in_executor(
                        _gpu_pool, _asr_work.cleanup, unload_loaded_asr
                    )
                    # Restore the TTS model only AFTER the ASR weights are
                    # freed — the same ordering the success path enforces, so
                    # the two never contend for VRAM.
                    _fut.add_done_callback(_submit_tts_restore)
                except RuntimeError:
                    # No running loop (interpreter teardown) — best effort.
                    try:
                        _asr_work.cleanup(unload_loaded_asr)
                    except Exception as e:
                        logger.warning("Failed to unload ASR backend: %s", e)
                    _submit_tts_restore()
            else:
                _submit_tts_restore()

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


def _speech_choice() -> str:
    """The chosen speech-to-text engine, model and options. Another choice is a new
    transcription; unrelated settings must not restart a long one."""
    from core import prefs

    from services import asr_backend, performance_profiles

    env = {key: value for key, value in os.environ.items() if "ASR_" in key}
    chosen = json.dumps([
        prefs.with_prefix("asr_"), env,
        asr_backend.resolve_openai_compat_asr_base_url(),
        asr_backend.resolve_openai_compat_asr_model(),
        performance_profiles.chosen_tier("asr"),
    ], sort_keys=True, default=str)
    return hashlib.sha256(chosen.encode()).hexdigest()


@router.post("/dub/transcribe/{job_id}")
async def dub_transcribe(
    job_id: str, num_speakers: Optional[int] = None, request: Request = None,
):
    """Synchronous transcribe, for the headless CLI and the phone apps.

    A phone that lost its connection joins its running pass, or collects the
    finished transcript, by asking again (core/phone_work.py).
    """
    from core import phone_work

    run_token = object()

    def _wanted() -> bool:
        job = _get_job(job_id) or {}
        return not job.get("aborted") and _TRANSCRIBE_RUNS.get(job_id, run_token) is run_token

    return await phone_work.run_once(
        request, lambda: f"dub-transcribe:{job_id}:{num_speakers}:{_speech_choice()}",
        lambda: _transcribe_job(job_id, num_speakers, run_token),
        keep_s=6 * 3600, joinable=_wanted,
        fresh=lambda result: (_get_job(job_id) or {}).get("segments") == result["segments"],
    )


async def _transcribe_job(job_id: str, num_speakers: Optional[int], run_token: object):
    """Transcribe the whole job in one pass and store the result on it.

    `num_speakers` mirrors the SSE endpoint's query param (same 1–20 clamp):
    an exact speaker count forwarded to pyannote, or cycled by the silence-gap
    heuristic when pyannote is unavailable. None → auto-detect.
    """
    num_speakers = _clamp_num_speakers(num_speakers)
    started = time.monotonic()
    job = _get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    # A job with no source audio (e.g. a subtitle-only job from /dub/from-srt)
    # has nothing to transcribe: refuse it plainly, as the SSE route does,
    # instead of handing None to the ASR backend (a 500),
    # and before any optional model preload.
    _audio = [job.get("vocals_path"), job.get("audio_path")]
    if not any(p and os.path.exists(p) for p in _audio):
        raise HTTPException(status_code=409, detail="No audio available for transcription.")
    # Subtitles imported or a dub published while this pass runs win over its
    # result.
    start_rev = segments_revision(job)
    # Claimed before the preflight awaits below, so a cancel that lands while
    # models load is kept, and released on every exit.
    stopped = _claim_transcription(job_id, job, run_token, started)
    try:
        # Committed with the segments. This pass cuts no voice references, and the
        # previous transcript's are keyed by its segment ids, which the new
        # segments reuse for other lines.
        detected: dict = {"segment_clones": {}, "speaker_clones": {}, "cast_sources": {}}
        # Same as the streaming preflight: the only use of the TTS core here is the
        # last-resort `_model._asr_pipe` fallback below, which exists solely under
        # OMNIVOICE_PRELOAD_TTS_ASR — and when it is off, that branch raises "fallback
        # is not preloaded" anyway. Loading ~3 GB to reach a None attribute (and then
        # having offload_tts_for_asr free it) was pure cost.
        _model = None
        if _preload_pytorch_tts_asr():
            try:
                _model = await get_model()
            except ModelLicenceNotAccepted:
                # Harvest-only preload; skip it rather than fail transcription.
                logger.info("transcribe: TTS model licence not accepted; skipping preload")

        # TTS-only install: no ASR model on disk → typed 409 with a download CTA,
        # BEFORE any backend is constructed (the whisper backends auto-download
        # multi-GB weights from HF on first load). Same gate as the SSE preflight:
        # a preloaded `_asr_pipe` only substitutes for the *pytorch-whisper*
        # backend (its sole consumer), so it only skips the preflight there.
        from services.asr_backend import (
            active_backend_id,
            asr_enabled,
            asr_model_missing_detail,
            asr_model_missing_error,
        )
        if not (asr_enabled() and getattr(_model, "_asr_pipe", None) is not None
                and active_backend_id() == "pytorch-whisper"):
            missing = await asyncio.to_thread(asr_model_missing_error)
            if missing is not None:
                raise HTTPException(
                    status_code=409,
                    detail={**missing, "message": asr_model_missing_detail(missing)},
                )
        # Diarisation runs after ASR; refuse an unaccepted model before any work
        # (ModelLicenceNotAccepted → typed 403, #2689).
        await asyncio.to_thread(_ensure_diarisation_accepted)

        def _transcribe():

            asr_audio_target = job.get("vocals_path")
            if not asr_audio_target or not os.path.exists(asr_audio_target):
                asr_audio_target = job.get("audio_path")
            # #963: same source-awareness as the SSE endpoint — vocals_path
            # falls back to the mixed audio_path when Demucs failed/skipped.
            asr_on_vocals = bool(asr_audio_target) and asr_audio_target != job.get("audio_path")

            import torch

            detected_lang = None

            # Route through services.asr_backend — picks WhisperX / faster-whisper
            # / mlx / pytorch based on what's installed + user preference. Works
            # identically on all platforms; the older mlx-vs-pytorch branching
            # here duplicated the logic in asr_backend.py and skipped WhisperX.
            # `load_*`, not `get_*`: the plain selector hands back engines whose
            # shallow probe passed but whose deep import chain is broken, which
            # then dies at `.transcribe()`. The loader degrades (#1185).
            from services.asr_backend import load_active_asr_backend
            _asr = load_active_asr_backend(asr_pipe=getattr(_model, "_asr_pipe", None))
            try:
                logger.info("Transcribing full audio with ASR backend %s", _asr.id)
                try:
                    result = _asr.transcribe(asr_audio_target, word_timestamps=True)
                    detected_lang = result.get("language")
                except Exception as exc:
                    logger.exception("ASR backend %s failed during full-audio transcription", _asr.id)
                    fallback_pipe = getattr(_model, "_asr_pipe", None)
                    if fallback_pipe is None:
                        backend_name = str(getattr(_asr, "id", "selected ASR"))
                        raise RuntimeError(
                            f"Transcription with {backend_name} failed ({exc}). "
                            "The in-memory PyTorch Whisper fallback cannot run because "
                            "it was not preloaded."
                        ) from exc
                    audio, sample_rate = sf.read(asr_audio_target, dtype="float32")
                    if audio.ndim > 1:
                        audio = audio.mean(axis=1)
                    batch_size = 16 if torch.cuda.is_available() else 1
                    result = fallback_pipe(
                        {"array": audio, "sampling_rate": sample_rate},
                        return_timestamps=True,
                        chunk_length_s=15,
                        batch_size=batch_size,
                    )
                    detected_lang = result.get("language") if isinstance(result, dict) else None
            finally:
                try:
                    _asr.unload()
                except Exception as exc:
                    logger.warning("ASR backend unload failed: %s", exc)

            detected.update(_source_language_state(job, detected_lang))

            scene_cuts = job.get("scene_cuts") or []
            segments = segment_transcript(result, duration=job.get("duration", 0.0), scene_cuts=scene_cuts)

            # Onset alignment runs after the speaker re-split below (#3419).

            diar_pipe = get_diarization_pipeline()
            if diar_pipe:
                try:
                    diar_target = job.get("vocals_path") or job.get("audio_path")
                    # Same hint pass-through as the SSE endpoint (#274): omit the
                    # kwarg entirely when unset so we don't depend on it existing
                    # in every pyannote build.
                    if num_speakers:
                        logger.info("Diarizing with num_speakers=%d (user hint)", num_speakers)
                        diarization = diar_pipe(diar_target, num_speakers=num_speakers)
                    else:
                        diarization = diar_pipe(diar_target)
                    # Same label-then-split as the SSE endpoint (#486, #3419):
                    # labelling alone merged a short reply into the previous
                    # speaker's line for the CLI and phone companion.
                    segments = label_segments_by_diarization(
                        segments, _words_from_whisper(result), diarization,
                    )
                except Exception:
                    logger.exception("Pyannote diarization failed during inference. Falling back to heuristic.")
                    segments = assign_speakers_heuristic(segments, num_speakers)
            else:
                segments = assign_speakers_heuristic(segments, num_speakers)

            # #280/#963/#3419: snap each speaker-specific line to its speech, on
            # the separated vocals only, after the re-split (see the SSE path).
            try:
                audio_for_onset, onset_sr = sf.read(asr_audio_target, dtype="float32")
            except Exception as e:
                logger.warning("onset alignment skipped: %s", e)
            else:
                _align_to_speech(segments, audio_for_onset, onset_sr, asr_on_vocals)

            # Previously ran `segment_for_subtitles(segments)` here. Removed 2026-04-21 —
            # that splitter enforces Netflix's 17 CPS reading-speed ceiling which
            # trips on normal speech (15–25 CPS) and recurses to word-level.
            # For dubbing, keep the sentence-level output. Apply subtitle rules at
            # SRT export time only.

            for s in segments:
                s.setdefault("text_original", s.get("text", ""))
            detected["full_transcript"] = " ".join(s["text"] for s in segments)

            # Transcription is done with the resident TTS model still offloaded;
            # release the accelerator cache the offload freed, on whichever
            # backend this host synthesizes with.
            release_device_cache()

            return segments

    except BaseException:
        _release_transcription(job_id, run_token)
        raise

    try:
        loop = asyncio.get_running_loop()
        if stopped():
            # Stopped while models loaded: never start the ASR worker.
            raise HTTPException(status_code=499, detail="Transcription aborted")
        try:
            # Bound the whole-file transcribe (#730): a wedged whisperx/CTranslate2
            # call would otherwise hold its GPU-pool worker forever and starve
            # every other request into a "can't reach backend". run_transcribe_guarded
            # leaves an unkillable native worker accounted for on timeout so a
            # retry cannot overlap it (#1669).
            segments_result = await run_transcribe_guarded(
                _gpu_pool, _transcribe, what="Dub", audio_path=job.get("audio_path"),
            )
        except asyncio.CancelledError:
            # Not once a retry owns the job: that would stop the retry.
            if _TRANSCRIBE_RUNS.get(job_id) is run_token:
                job["aborted"] = True
            raise
        if stopped():
            raise HTTPException(status_code=499, detail="Transcription aborted")
        from services.segmentation import deduplicate_chunk_segments
        segments_result = deduplicate_chunk_segments(segments_result)
        with dub_pipeline._dub_jobs_lock:
            # Checked again under the lock: a pass cancelled or replaced since
            # must not publish over the newer one.
            was_stopped = stopped()
            if not was_stopped and segments_revision(job) == start_rev:
                replace_source_segments(job, segments_result)
                job.update(detected)
                _save_job(job_id, job)
            else:
                logger.info(
                    "Transcription result for %s discarded: subtitles were replaced while it ran",
                    log_safe(job_id),
                )
                segments_result = job.get("segments") or []
        if was_stopped:
            raise HTTPException(status_code=499, detail="Transcription aborted")
        source_lang = job.get("source_lang")
        return {
            "job_id": job_id,
            "segments": segments_result,
            "full_transcript": job.get("full_transcript", ""),
            "source_lang": source_lang,
        }
    except (HTTPException, ModelLicenceNotAccepted):
        raise
    except asyncio.CancelledError:
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        _release_transcription(job_id, run_token)
