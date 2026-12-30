import os
from pathlib import Path
import re
import json
import struct
import logging
import time
import asyncio
import contextlib
import functools
import shutil
import string
import tempfile
import threading
import uuid
import torch
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from api.dependencies import consumer_generation, require_consumer_reads_admin_writes
from core import voice_leases
from services.reference_transcript import stored_reference_transcript
from core.db import db_conn
from core.config import DUB_DIR, VOICES_DIR, dub_seg_path
from core.path_security import contained_join
from core.logging_utils import log_safe
from core.tasks import task_manager
from schemas.requests import DubRequest
from services.model_manager import (
    GpuJobTimeoutError, GpuPoolBusyError, _rvc_pool, await_free_engine, run_on_gpu_pool_guarded,
)
from services.srt_parser import vouch_cue_source
from services.tts_backend import (
    TTSBackend, active_backend_id, ensure_active_engine_licence, resolve_generation_backend,
    seed_engine_call,
)
from services.dub_batching import batch_timeout_s, native_batch_width
from services.audio_dsp import MASTERING_CHAIN, apply_mastering, normalize_audio, apply_effects_chain, get_effect_chain, trim_speech_padding
from services.audio_io import (
    atomic_save_wav, audio_info, _safe_soundfile_write, _safe_torchaudio_save,
)
from services.ffmpeg_utils import (
    find_ffmpeg,
    spawn_subprocess,
    # Moved to ffmpeg_utils so the Smart Fit export pipeline (Phase B) can
    # reuse them; re-imported here so `dub_generate._atempo_chain` /
    # `_pitch_preserving_stretch` keep working for existing importers.
    _atempo_chain,
    _pitch_preserving_stretch,
)
from services.rvc import apply_rvc, is_enabled as rvc_is_enabled
from services.incremental import segment_fingerprint, fit_fingerprint
from services.dub_speech_checkpoints import SpeechCheckpoints
from services import dub_clip_takes
from services.dub_speech_preview import preview_path, prune_previews, save_preview
from services.dub_issues import (
    MIN_SPOKEN_SEGMENT_S, cue_issues, describe_issues, segment_id_issues, uses_fixed_windows,
)
from services.fit_planner import FitParams, plan_fit
from services.watermark import (
    mark_embedded, mark_owed_file, mark_synthetic, mark_synthetic_async, owes_mark,
    remember_unmarked, will_mark,
)
from services import dub_pipeline, dub_resume
from services.speaker_clone import auto_profile_id
from api.routers.dub_core import _get_job, _save_job
from services.dub_pipeline import (
    _dub_jobs_lock,
    publish_rendered_segments,
    source_segments_revision,
)
from omnivoice.utils.voice_design import heal_design_instruct

logger = logging.getLogger("omnivoice.dub")
_BATCH_DRAIN_SECONDS = 5.0

# A fallback from a temporary conversion failure can be retried. This marker
# cannot match a segment_fingerprint's hex digest.
_RVC_SKIPPED_FINGERPRINT = "rvc-skipped"


def _convert_rvc_segment(audio: torch.Tensor, sample_rate: int) -> tuple[torch.Tensor, int]:
    """Own the input and output until the CPU worker actually finishes.

    A caller can time out or cancel while native RVC inference still runs.
    It must never write into the dubbing render's staging or published cache.
    """
    from services.audio_io import load_audio

    with tempfile.TemporaryDirectory(prefix="vs-dub-rvc-") as folder:
        path = os.path.join(folder, "speech.wav")
        atomic_save_wav(path, audio, sample_rate)
        if apply_rvc(path) is None:
            raise ValueError("RVC could not convert this speech. Original speech kept.")
        converted, converted_rate = load_audio(path)
        if converted_rate != sample_rate:
            import torchaudio.functional as AF

            converted = AF.resample(converted, converted_rate, sample_rate)
        return converted, sample_rate


def _timing_overflow(index, segment_id, message, speech_samples, room_samples, sample_rate):
    """The blocking event for speech that does not fit, with both lengths in seconds.

    ``speech_s`` is the speech as it was measured against its room, after any
    fitting the timing mode had already applied; ``room_s`` is the time it had.
    """
    event = {
        "type": "error", "segment": index, "segment_id": segment_id,
        "error_code": "dub_timing_overflow", "error": message,
        "speech_s": round(speech_samples / sample_rate, 4),
        "room_s": round(max(0, room_samples) / sample_rate, 4),
    }
    return f"data: {json.dumps(event)}\n\n"


def _validate_render_languages(backend, req, seg_ids, regen_only, spoken_texts, min_spoken_s=None):
    """Validate the final local render set, including repaired cache misses.

    ``min_spoken_s`` is the shortest cue that is spoken rather than silenced;
    fixed-window timing speaks every cue, however short.
    """
    check = getattr(backend, "_check_language", None)
    if not callable(check):
        return
    floor = MIN_SPOKEN_SEGMENT_S if min_spoken_s is None else min_spoken_s
    for index, segment in enumerate(req.segments):
        sid = seg_ids[index] if index < len(seg_ids) else f"seg_{index}"
        if segment.end - segment.start <= floor or not spoken_texts[index].strip() or (regen_only is not None and sid not in regen_only):
            continue
        check(segment.target_lang or req.language)


async def _resolve_dub_execution():
    """Resolve the local cloning-capable backend for a dub."""
    ensure_active_engine_licence()
    from services.omnivoice_runner import effective_engine_id

    engine_id = effective_engine_id(active_backend_id())
    return engine_id, await resolve_generation_backend(require_cloning=True)


def _is_device_oom(error: Exception) -> bool:
    from core.failure import is_gpu_oom

    return (
        isinstance(error, torch.cuda.OutOfMemoryError)
        or "out of memory" in str(error).lower()
        or "CUDA error" in str(error)
        # Every accelerator's device-OOM spelling, incl. Intel XPU's
        # UR_RESULT_ERROR_OUT_OF_DEVICE_MEMORY.
        or is_gpu_oom(error)
    )


def _prepare_oom_retry(error: Exception) -> bool:
    """Prepare one low-step retry after a genuine local device OOM."""
    if not _is_device_oom(error):
        return False
    from services.model_manager import release_after_oom

    release_after_oom(error)
    return True


def _cached_payload_intact(path: str, info) -> bool:
    """Cheap truth check on a cached WAV whose header we are about to trust.

    The natural-rate fast path hands the mixer a PATH instead of decoded
    audio, so a cache whose header reads fine but whose payload is truncated
    would only fail later, during assembly — after the timing plan (Smart Fit,
    video stretch) had been computed from the header's frame count. The plan
    would then describe audio that no longer exists and the segment would be
    replaced by slot-length silence, leaving the persisted video plan and the
    rendered track disagreeing.

    Comparing the declared frame count against the physical ``data`` chunk
    catches that without decoding: a truncated file cannot hold the samples
    its header claims. Anything failing here falls through to the decoding path, which
    already degrades to a warning plus silence. Formats with no fixed
    bits-per-sample (compressed caches) are left to the decoder as before.
    """
    try:
        bits = int(getattr(info, "bits_per_sample", 0) or 0)
        frames = int(getattr(info, "num_frames", 0) or 0)
        channels = int(getattr(info, "num_channels", 0) or 0)
        if bits <= 0 or frames <= 0 or channels <= 0:
            # Undecidable metadata fails CLOSED (review on #1620): these caches
            # are PCM WAVs this module wrote itself, so anything else is
            # unexpected — and the decode path this falls through to handles
            # every format the fast path would have.
            return False
        payload = frames * channels * (bits // 8)
        if payload <= 0:
            return False

        # A WAV may carry JUNK/LIST metadata before data, so its header is not
        # necessarily 44 bytes. Locate the data chunk instead of counting
        # metadata as audio; otherwise an extended header can mask truncation.
        file_size = os.path.getsize(path)
        with open(path, "rb") as wav:
            header = wav.read(12)
            if len(header) != 12 or header[:4] != b"RIFF" or header[8:12] != b"WAVE":
                return False
            offset = 12
            while offset + 8 <= file_size:
                wav.seek(offset)
                chunk_id = wav.read(4)
                chunk_size_raw = wav.read(4)
                if len(chunk_id) != 4 or len(chunk_size_raw) != 4:
                    return False
                chunk_size = struct.unpack("<I", chunk_size_raw)[0]
                data_offset = offset + 8
                if chunk_id == b"data":
                    return chunk_size >= payload and file_size >= data_offset + payload
                offset = data_offset + chunk_size + (chunk_size % 2)
        return False
    except Exception:  # noqa: BLE001 — an unstattable cache is the decoder's problem
        return False


def _underrun_min_rate() -> float:
    """Floor for the underrun fill (audio slowed toward its slot, never below
    this rate). Default 0.85 stays natural-sounding; OMNIVOICE_UNDERRUN_MIN_RATE=1.0
    disables the fill. Clamped to atempo's per-stage sane range."""
    try:
        v = float(os.environ.get("OMNIVOICE_UNDERRUN_MIN_RATE", "0.85"))
    except ValueError:
        v = 0.85
    return min(1.0, max(0.5, v))
# How far a too-long segment is allowed to bleed into the silent gap
# before the next segment. Buys headroom on languages with higher
# information density (Bengali, Hindi, Arabic…) without the audio
# colliding with the next speaker's onset.
GAP_OVERFLOW_MAX_S = 0.25
GAP_OVERFLOW_BUFFER_S = 0.05
# A row of MIN_SPOKEN_SEGMENT_S or less (services.dub_issues) is rendered as silence.


# Second-pass ASR annotations (/dub/qc) describe one rendered track. They are
# measured against that audio, so a newly published track starts without them.
QC_FIELDS = (
    "qc_drift",
    "qc_flagged",
    "qc_recognized",
    "qc_measured_start",
    "qc_measured_end",
)


def _untranslated_track_error(job: dict, req: DubRequest, lang_code: str) -> str | None:
    """Detect a render that would speak the source language as the target (#4347).

    The editor falls back to the source text when a row has no translation, so
    a job that never translated (e.g. source language undetected, translate
    refused with ``source_language_required``) still reaches this endpoint with
    every row equal to the source. Hours later the "target" track is the
    original language. Refuse before spending TTS time unless the job is known
    to be in the target language already. Returns the reason, or ``None``.
    """
    target = lang_code.split("-")[0].lower()
    if target == "und":
        return None
    source = str(job.get("source_lang_override") or job.get("source_lang") or "").split("-")[0].lower()
    if source and source == target:
        return None
    if not source and not job.get("source_lang_detection_missing"):
        # Legacy job that never recorded a source language: nothing proves
        # the rows should differ, so keep its behaviour.
        return None
    existing = [s for s in (job.get("segments") or []) if isinstance(s, dict)]
    by_id = {str(s["id"]): s for s in existing if s.get("id") is not None}
    ids = req.segment_ids or []
    speakable = unchanged = 0
    for i, seg in enumerate(req.segments):
        text = (seg.text or "").strip()
        if seg.end - seg.start <= MIN_SPOKEN_SEGMENT_S or not any(ch.isalpha() for ch in text):
            continue
        prev = by_id.get(str(ids[i])) if i < len(ids) and ids[i] is not None else None
        if prev is None and i < len(existing):
            prev = existing[i]
        speakable += 1
        if prev is not None and text == str(prev.get("text_original") or prev.get("text") or "").strip():
            unchanged += 1
    if speakable and unchanged == speakable:
        return "no_translation"
    return None


def _sync_job_segments(job: dict, req: DubRequest) -> None:
    """Persist the segments this dub was actually generated from back onto the job.

    The editor only sends the (translated / user-edited) segment text in the
    generate request; the job itself kept the original-language ASR transcript.
    SRT/VTT export and ffmpeg subtitle burn-in read `job["segments"]`, so they
    rendered the source language instead of the dub the user just heard (#309).

    Merge strategy: rebuild `job["segments"]` from the request, carrying over
    per-segment metadata (speaker_id, id, …) from the existing job segment
    matched by stable id (fallback: index). `text_original` always keeps the
    source-language text so dual-subtitle layouts can still stack it under the
    translation.
    """
    if req.timing_strategy == "narration":
        captions = req.model_copy(update={"segments": req.caption_segments, "segment_ids": req.caption_segment_ids, "timing_strategy": "concise"})
        _sync_job_segments(job, captions)
        originals = {str(row.get("id")): row for row in (job.get("segments") or [])}
        blocks = []
        for index, segment in enumerate(req.segments):
            row = segment.model_dump()
            row["id"] = req.segment_ids[index]
            sources = segment.source_ids or []
            source = originals.get(sources[0], {}) if sources else {}
            row["speaker_id"] = source.get("speaker_id", "Speaker 1")
            blocks.append(row)
        job.setdefault("narration_scripts", {})[req.language_code] = {"version": 2, "blocks": blocks}
        return
    job.get("narration_scripts", {}).pop(req.language_code, None)
    if not req.segments:
        return
    existing = [s for s in (job.get("segments") or []) if isinstance(s, dict)]
    by_id = {str(s["id"]): s for s in existing if s.get("id") is not None}
    seg_ids = req.segment_ids or []
    merged: list[dict] = []
    vouched: list[str | None] = []
    for i, seg in enumerate(req.segments):
        seg_id = seg_ids[i] if i < len(seg_ids) else None
        prev = by_id.get(str(seg_id)) if seg_id is not None else None
        if prev is None and i < len(existing):
            prev = existing[i]
        row = dict(prev) if prev else {}
        for field in QC_FIELDS:
            row.pop(field, None)
        if seg_id is not None:
            # The request id is authoritative — seg_order and the per-segment
            # WAV manifest are keyed by it.
            row["id"] = seg_id
        # Source-language text survives the overwrite so dual-subtitle export
        # keeps working; never let the translation clobber it.
        row["text_original"] = row.get("text_original") or row.get("text") or ""
        row["start"] = seg.start
        row["end"] = seg.end
        row["text"] = seg.text
        # Imported cue markup is reused only when the client vouches this is
        # still that import's text, never because the text happens to match.
        vouched.append(vouch_cue_source(row, seg.text, seg.cue_source_id))
        merged.append(row)
    publish_rendered_segments(job, merged)

    # P1.2 — per-language text, additively. `job["segments"]` stays the flat
    # single-slot map every existing consumer reads (last generated language);
    # `job["segments_i18n"]` preserves EACH generated track's text so
    # /dub/srt|vtt?lang= can emit that language instead of N identical files.
    # Shape: { langCode: { segKey: text } } where segKey is the segment's
    # stable id (str) or, for id-less legacy segments, its list index (str).
    # The whole per-language map is rebuilt on every generate of that language
    # (the request always carries the full segment list), so deleted segments
    # never linger. Jobs predating this field simply lack it — every reader
    # falls back to `job["segments"]`.
    lang = (req.language_code or "und").strip() or "und"
    i18n = job.setdefault("segments_i18n", {})
    i18n[lang] = {
        (str(row["id"]) if row.get("id") is not None else str(i)): row["text"]
        for i, row in enumerate(merged)
    }
    # Which imported cue each track's text still is, so a per-language export
    # reuses markup only for the track that carried the import's own text.
    job.setdefault("segments_i18n_cue_sources", {})[lang] = {
        (str(row["id"]) if row.get("id") is not None else str(i)): cue_id
        for i, (row, cue_id) in enumerate(zip(merged, vouched))
        if cue_id
    }


def _seg_hashes_by_lang(job: dict) -> dict:
    """Per-language segment fingerprints: { langCode: { segId: hash } }.

    Additive migration (P1.3): jobs written by previous builds carry ONE flat
    `seg_hashes` map that was overwritten by whichever language generated
    last. That flat map can only describe the job's last-generated track, so
    it is attributed to `job["language_code"]` (which generate has always
    kept in lock-step with the last run). When even that is unknown the
    legacy hashes are dropped — segments then read as stale and regenerate
    cleanly, which is safer than guessing a language and splicing wrong-track
    audio. Note the legacy hashes also predate language-scoped fingerprints
    (see services.incremental.segment_fingerprint), so they compare stale
    once regardless — carrying them over just preserves the job shape.
    """
    by_lang = job.get("seg_hashes_by_lang")
    if not isinstance(by_lang, dict):
        by_lang = {}
        legacy = job.get("seg_hashes")
        prev_lang = job.get("language_code")
        if isinstance(legacy, dict) and legacy and prev_lang:
            by_lang[prev_lang] = dict(legacy)
        job["seg_hashes_by_lang"] = by_lang
    return by_lang


def _legacy_seg_cache_ok(job: dict, lang_code: str) -> bool:
    """May this run reuse legacy un-keyed ``seg_<id>.wav`` files?

    Only when no OTHER language's audio could be sitting in them: the job has
    no dubbed track in a different language. Single-language jobs rendered by
    previous builds therefore keep their whole on-disk cache; the moment a
    job carries a second language the un-keyed files are ambiguous (they hold
    whichever language wrote them last) and must never be spliced into a
    track again — the P1.3 cross-contamination class.
    """
    tracks = job.get("dubbed_tracks") or {}
    return not any(lc != lang_code for lc in tracks)


# ── voice_match="consistent" resolution ─────────────────────────────────────
# Owner report: "still 4 segments different in voice". Per-segment refs (Wave
# 3.2) clone each line from a clip of its own source audio — best prosody
# match, but the voice IDENTITY drifts line to line, and heuristic-diarized
# jobs have no pooled speaker clones to anchor it. `voice_match="consistent"`
# resolves every segment of a speaker to ONE reference: the per-speaker clone
# when it exists, otherwise a deterministic pick among that speaker's own
# per-segment clips.

# Below ~3 s zero-shot prompt-priming gets unstable, so prefer clips at or
# above it when choosing the one shared reference.
CONSISTENT_MIN_REF_S = 3.0


def _speaker_key_matches(speaker_id: str, key: str) -> bool:
    """Same matching rule the `auto:` branch has always used: the safe-name
    slug first (`auto_profile_id`), the raw speaker id as fallback."""
    return auto_profile_id(speaker_id) == f"auto:{key}" or speaker_id == key


def _find_speaker_clone(clones: dict, key: str):
    for spk, info in (clones or {}).items():
        if _speaker_key_matches(spk, key):
            return info
    return None


def _seg_id_order(sid: str):
    """Sort key for the tie-break: numeric suffix when there is one (so
    'seg_2' < 'seg_10'), plain string ordering otherwise. Deterministic for
    any id shape."""
    m = re.search(r"(\d+)$", sid)
    return (0, int(m.group(1)), sid) if m else (1, 0, sid)


def _speaker_key_for_segment(job: dict, sid) -> str | None:
    """The `auto:`-style key of the speaker that owns segment `sid`, from the
    job's diarized segment rows. None when the segment is unknown (the caller
    then keeps per-line behaviour for it — best effort, never a crash)."""
    for row in job.get("segments") or []:
        if isinstance(row, dict) and str(row.get("id", "")) == str(sid):
            spk = row.get("speaker_id") or "Speaker 1"
            return auto_profile_id(spk)[len("auto:"):]
    return None


#: ``job_id -> {(segment, path)}`` already warned about, so a 300-segment dub
#: whose clip directory was cleaned logs once per segment rather than once per
#: retry.
#:
#: Keyed on the PATH as well as the segment, not the segment alone. The
#: single-segment preview endpoint has no segment identity to pass — it is a
#: "render this text" call — so every preview shared one key and only the first
#: missing reference in a job was ever reported, silencing the rest (greptile).
#: A distinct path is distinct information wherever it comes from, and on the
#: render path this also means a segment whose binding was changed to a second
#: missing clip is not mistaken for the one already reported.
_MISSING_REF_WARNED: dict = {}


def warn_if_ref_missing(ref_audio, *, job_id: str = "", seg_id="", where: str = "dub"):
    """Say so when a clone reference points at a file that is gone (#1331).

    Reported as: re-dubbing a single sentence loses the cloned voice, while
    re-dubbing everything keeps it.

    Clone references are FILE PATHS into the job's extracted-clip directory,
    and the whole job dict — those paths included — is persisted to
    ``dub_history.job_data`` so saved projects reopen after a restart. The job
    therefore outlives its clips. Reopen a saved dub once the clip directory
    has been cleaned, regenerate one line, and every resolution branch hands
    the engine a path that is no longer there. An engine given a missing
    reference renders *uncloned* rather than failing, so the line comes back in
    a default voice matching nothing else in the dub, with no error anywhere.
    Re-running the full dub re-extracts the clips — which is exactly why that
    appears to fix it, and is the workaround the reporter found unaided.

    Deliberately DIAGNOSTIC ONLY: ``ref_audio`` is returned unchanged. Nulling
    it would not change what the user hears (the engine already falls back),
    and it would decide on the engine's behalf that a reference it cannot
    ``stat`` is unusable — untrue for anything resolved inside a sidecar's own
    namespace. The defect here is the silence, not the fallback.
    """
    if not ref_audio:
        return ref_audio
    try:
        if os.path.exists(ref_audio):
            return ref_audio
    except OSError:  # unreadable path (permissions, dead mount) — same symptom
        pass
    seen = _MISSING_REF_WARNED.setdefault(str(job_id), set())
    key = (str(seg_id), str(ref_audio))
    if key not in seen:
        seen.add(key)
        logger.warning(
            "%s: the voice reference for segment %s is gone (%s), so this line "
            "will most likely render in a DEFAULT voice instead of the cloned "
            "one, with no error of its own. Clone clips are extracted per job "
            "and the job outlives them, so a saved dub regenerated after "
            "cleanup loses them — re-running the full dub re-extracts the "
            "clips, which is why that appears to fix it (#1331).",
            # File name only: the full path is under the user's home.
            where, log_safe(seg_id), log_safe(os.path.basename(str(ref_audio))),
        )
    return ref_audio


def forget_missing_ref_warnings(job_id: str) -> None:
    """Drop the once-per-segment warning memo for a job (a fresh render should
    warn again if the clips are still gone)."""
    _MISSING_REF_WARNED.pop(str(job_id), None)



def _ref_within_limit(info) -> bool:
    from services.speaker_clone import MAX_REF_DURATION_S
    return bool(info) and float(info.get("duration") or 0.0) <= MAX_REF_DURATION_S


_VOICE_MISSING = (
    "The saved voice was deleted. Choose another voice, then generate again."
)


class _SavedVoiceDeleted(Exception):
    """The saved voice of a line went away after the dub started."""


def _voice_missing_refusal() -> HTTPException:
    return HTTPException(status_code=422, detail={
        "code": "dub_voice_missing", "message": _VOICE_MISSING,
    })


def _voice_missing_frame(rows) -> str:
    """The stream's refusal for ``(index, segment id)`` lines with a deleted voice."""
    issues = [{"segment": index, "cue": index + 1, "segment_id": str(sid),
               "code": "dub_voice_missing"} for index, sid in rows]
    detail = {
        "type": "error", "error_code": "dub_voice_missing",
        "segment": issues[0]["segment"], "segment_id": issues[0]["segment_id"],
        "issues": issues, "error": _VOICE_MISSING,
    }
    return f"data: {json.dumps(detail)}\n\n"


def _deleted_voices(profile_ids) -> set[str]:
    """The saved voices among ``profile_ids`` that are no longer in the library.

    ``auto:`` and ``auto-seg:`` name a speaker of the video, not a saved voice.
    """
    wanted = {pid for pid in profile_ids if pid and not pid.startswith(("auto:", "auto-seg:"))}
    if not wanted:
        return set()
    with db_conn() as conn:
        return {pid for pid in wanted if conn.execute(
            "SELECT id FROM voice_profiles WHERE id=?", (pid,)).fetchone() is None}


_SOURCE_SLICE_MISSING = (
    "This cue has no usable source slice. Prepare the source again, edit the "
    "cue to include a clean 3–15 second reference, or choose another Voice Match mode."
)


def _source_slice_frames_within_limits(frames: int, rate: int) -> bool:
    from services.speaker_clone import MAX_REF_DURATION_S, MIN_SEGMENT_REF_DURATION_S

    return rate > 0 and MIN_SEGMENT_REF_DURATION_S * rate <= frames <= MAX_REF_DURATION_S * rate


def _own_source_slice(job: dict, segment_id: str | None) -> dict | None:
    """Only take this cue's prepared clip, not pooled references carried by SRT import."""
    from services.speaker_clone import MAX_REF_DURATION_S, MIN_SEGMENT_REF_DURATION_S

    if segment_id is None:
        return None
    info = (job.get("segment_clones") or {}).get(str(segment_id))
    if not isinstance(info, dict):
        return None
    path = info.get("ref_audio")
    duration = info.get("duration")
    if not (isinstance(path, str) and os.path.basename(path).startswith("seg_ref_")
            and isinstance(duration, (int, float))
            and MIN_SEGMENT_REF_DURATION_S <= duration <= MAX_REF_DURATION_S
            and os.path.isfile(path)):
        return None
    # A stale/empty or truncated WAV must not trip the engine's no-reference
    # fallback. Prepared clip files are WAV, so this is a header-only check.
    try:
        meta = audio_info(path)
        recorded_start = info.get("source_start")
        recorded_end = info.get("clip_end", info.get("source_end"))
        if (_source_slice_frames_within_limits(meta.num_frames, meta.sample_rate)
                and isinstance(recorded_start, (int, float))
                and isinstance(recorded_end, (int, float))
                and abs(meta.num_frames - (recorded_end - recorded_start) * meta.sample_rate) <= 1
                and _cached_payload_intact(path, meta)):
            return info
    except (OSError, RuntimeError, ValueError):
        # An unreadable cached slice is a cache miss, not a render failure.
        return None
    return None


def _saved_cue(rows: list, sid) -> dict | None:
    """The saved cue ``sid`` came from. The editor names the halves of a split
    cue ``<id>_a`` and ``<id>_b`` and saves them only after a render."""
    by_id = {str(row.get("id")): row for row in rows if isinstance(row, dict)}
    sid = str(sid)
    while sid not in by_id and sid[-2:] in ("_a", "_b"):
        sid = sid[:-2]
    return by_id.get(sid)


def _source_slice_for_window(job, sid, start, end, stage_dir):
    """Match a clipped source window, re-cropping safely when the cue was edited."""
    import math
    import soundfile as sf
    from services.speaker_clone import _overlaps_other_speaker, _text_within

    # Compare duration in frames, not by subtracting fractional-second
    # timestamps: an exact 3 s or 15 s subtitle cue can round outside.
    if (sid is None or start is None or end is None or not math.isfinite(start)
            or not math.isfinite(end) or start < 0 or end <= start):
        return None
    prepared = _own_source_slice(job, sid)
    if prepared and (prepared.get("source_start"), prepared.get("source_end")) == (start, end):
        return prepared

    # Legacy clip records do not describe the exact source window, and a
    # timeline resize can leave their saved paths intact. Recut only from
    # source media that the existing job has already admitted.
    rows = job.get("segments") or []
    row = _saved_cue(rows, sid)
    if row is None:
        return None
    source_path = job.get("vocals_path") or job.get("audio_path")
    if not source_path:
        return None
    cue = {**row, "start": start, "end": end}
    if _overlaps_other_speaker(cue, rows):
        return None
    try:
        with sf.SoundFile(source_path) as source:
            first, last = round(start * source.samplerate), round(end * source.samplerate)
            if (first < 0 or last > len(source)
                    or not _source_slice_frames_within_limits(last - first, source.samplerate)):
                return None
            source.seek(first)
            samples = source.read(last - first, dtype="float32", always_2d=True)
            if len(samples) != last - first:
                return None
            rate = source.samplerate
        # Only timestamped source words tie a transcript to this audio.
        # Single-file subtitle imports can put target text in either text
        # field, even when their timings exactly match the requested crop.
        # Without timed words, leave the reference transcript to the engine.
        transcript = _words_across(rows, (start, end), _text_within)
        path = os.path.join(stage_dir, f"source_slice_{uuid.uuid4().hex}.wav")
        _safe_soundfile_write(path, samples.mean(axis=1), rate)
        return {"ref_audio": path, "ref_text": transcript or None}
    except (OSError, OverflowError, RuntimeError, ValueError):
        return None


def _words_across(rows: list, span: tuple[float, float], text_within) -> str | None:
    """Timed words of every cue the crop covers, in order; None when unsure.

    A merged cue keeps the first row's id but spans its neighbours' audio, so
    the first row's words alone would understate the clip (#4720 review).
    """
    parts = []
    for item in sorted(rows, key=lambda r: r.get("start") if isinstance(r.get("start"), (int, float)) else 0):
        first, last = item.get("start"), item.get("end")
        if not isinstance(first, (int, float)) or not isinstance(last, (int, float)):
            return None
        if last <= span[0] or first >= span[1]:
            continue
        words = text_within(item, span)
        if words is None:
            return None
        if words:
            parts.append(words)
    return " ".join(parts) or None


def resolve_consistent_ref(job: dict, speaker_key: str, memo: dict | None = None):
    """ONE clone reference for every segment of `speaker_key`.

    Preference order:
      1. the pooled per-speaker clone (job["speaker_clones"]) — same lookup
         the per-line path uses as its fallback;
      2. no speaker clone (heuristic diarization skips extraction entirely —
         the key case): a deterministic pick among that speaker's per-segment
         clips: longest usable clip ≥3 s within the shared reference limit,
         tie-break lowest segment id. Short clips fall back to longest usable.
         Oversized references must never strand every short line for a speaker.

    Returns the clone info dict ({"ref_audio", "ref_text", ...}) or None.
    Pure function of the job dict; `memo` (keyed by speaker_key) just avoids
    rescanning per segment — the pick is deterministic with or without it.
    """
    if memo is not None and speaker_key in memo:
        return memo[speaker_key]

    from services.speaker_clone import MAX_REF_DURATION_S

    ref = _find_speaker_clone(job.get("speaker_clones") or {}, speaker_key)
    if ref and float(ref.get("duration") or 0.0) > MAX_REF_DURATION_S:
        ref = None
    if ref is None:
        seg_clones = job.get("segment_clones") or {}
        candidates = []
        for row in job.get("segments") or []:
            if not isinstance(row, dict):
                continue
            spk = row.get("speaker_id") or "Speaker 1"
            if not _speaker_key_matches(spk, speaker_key):
                continue
            sid = str(row.get("id", ""))
            info = seg_clones.get(sid)
            if (info and info.get("ref_audio")
                    and float(info.get("duration") or 0.0) <= MAX_REF_DURATION_S):
                candidates.append((sid, info))
        if candidates:
            usable = [
                c for c in candidates
                if float(c[1].get("duration") or 0.0) >= CONSISTENT_MIN_REF_S
            ] or candidates
            usable.sort(
                key=lambda c: (-float(c[1].get("duration") or 0.0), _seg_id_order(c[0]))
            )
            ref = usable[0][1]

    if memo is not None:
        memo[speaker_key] = ref
    return ref


router = APIRouter(dependencies=[Depends(require_consumer_reads_admin_writes)])

_SOURCE_CHANGED_MESSAGE = (
    "The subtitles changed while this dub was rendering. The previous track "
    "was kept; generate again to use the new subtitles."
)


def _discard_abandoned_source_cut(task):
    if not task.cancelled():
        task.exception()


class _SourceSliceInputs:
    """Keep cut WAVs and their leases independent of the output stage."""

    def __init__(self):
        self._directory = tempfile.TemporaryDirectory(prefix="dub-source-slices-")
        self._lease = voice_leases.VoiceFileLease()
        self._lock = threading.Lock()
        self._owners = 0

    def owns(self, path: str | None) -> bool:
        return bool(path) and os.path.dirname(path) == self._directory.name

    def _retain(self):
        with self._lock:
            self._owners += 1
        released = False

        def release():
            nonlocal released
            with self._lock:
                if released:
                    return
                released = True
                self._owners -= 1
                last = self._owners == 0
            if last:
                self._lease.release()
                self._directory.cleanup()

        return release

    def __enter__(self):
        self._release_run = self._retain()
        return self

    def __exit__(self, *exc):
        self._release_run()

    async def cut(self, job, sid, start, end, *, hold_prepared=False):
        release = self._retain()

        def run():
            try:
                ref = _source_slice_for_window(job, sid, start, end, self._directory.name)
                if ref and (hold_prepared or self.owns(ref["ref_audio"])):
                    self._lease.hold(ref["ref_audio"])
                return ref
            finally:
                release()

        task = asyncio.create_task(asyncio.to_thread(run))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            # The cut keeps its own reference until its write completes.
            task.add_done_callback(_discard_abandoned_source_cut)
            raise

    async def run_guarded(self, fn, *, what: str, timeout: float):
        release = self._retain()
        started = threading.Event()

        def run():
            started.set()
            try:
                return fn()
            finally:
                release()

        try:
            # A queued job may never call run; the guard then releases it.
            # Running jobs and guard callbacks can both release once safely.
            return await run_on_gpu_pool_guarded(
                run, what=what, timeout=timeout, on_abandon=release,
            )
        except (asyncio.CancelledError, GpuJobTimeoutError, GpuPoolBusyError):
            raise
        except BaseException:
            # Includes a submission failure before either callback can run.
            # A started run releases in its own finally: releasing here would
            # delete the slices under a worker that is still reading them.
            if not started.is_set():
                release()
            raise


@contextlib.contextmanager
def _render_staging(job_id: str):
    """Private directory for one render's fresh speech and track.

    Per-segment WAVs are the reusable cache behind partial regeneration, and
    ``seg_hashes`` vouches for what each one says. Writing fresh speech
    straight into that cache let a cancelled, failed or rejected render leave
    new audio under an old fingerprint, which a later partial run would splice
    in as up to date. Staged files only reach the cache together with their
    fingerprints; whatever is left here when the render ends is discarded.
    """
    job_dir = os.path.dirname(dub_seg_path(job_id, "staging"))
    os.makedirs(job_dir, exist_ok=True)
    stage_dir = tempfile.mkdtemp(prefix=".render-", dir=job_dir)
    try:
        yield stage_dir
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)


def _track_path(job_id: str, lang_code: str) -> str:
    """``DUB_DIR/<job>/dubbed_<lang>.wav``, proven to stay inside DUB_DIR.

    Both parts come from the request. Normalized, then prefix-checked: the
    containment proof static analysis recognizes (py/path-injection).
    """
    root = os.path.abspath(DUB_DIR)
    path = os.path.abspath(os.path.join(root, str(job_id), f"dubbed_{lang_code}.wav"))
    if not path.startswith(root + os.sep):
        raise ValueError("dub track path escapes DUB_DIR")
    return path


def _resume_journal_root(job_id: str, lang_code: str) -> str:
    """Where this job's finished-segment recovery copies for one track live.

    Inside the job's own directory, so deleting the job deletes them.
    """
    job_dir = os.path.dirname(dub_seg_path(job_id, "staging"))
    return os.path.join(job_dir, dub_resume.JOURNAL_DIRNAME, lang_code)


def _drop_resume_journal_if_withdrawn(job_id: str, lang_code: str) -> None:
    """A job deleted mid-render must not leave recovery copies behind."""
    try:
        with _dub_jobs_lock:
            withdrawn = job_id in dub_pipeline._withdrawn_jobs
        if withdrawn:
            shutil.rmtree(
                os.path.dirname(_resume_journal_root(job_id, lang_code)),
                ignore_errors=True,
            )
    except Exception as err:  # noqa: BLE001
        logger.debug("dub resume cleanup skipped: %s", type(err).__name__)


async def _run_journal_io(operation, *args, on_cancel=None):
    """Keep disk work off the loop and finish it before staging cleanup.

    ``on_cancel`` tells a long operation to finish early.
    """
    task = asyncio.create_task(asyncio.to_thread(operation, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        # A cancelled await cannot stop its worker. Drain it before the render
        # removes staging or withdraws the job, including repeated cancels.
        if on_cancel is not None:
            on_cancel()
        while not task.done():
            try:
                await asyncio.wait({task})
            except asyncio.CancelledError:
                continue
        if not task.cancelled():
            task.exception()  # Consume a soft I/O failure without losing cancel.
        raise


# Job ids and track languages name folders and files, and those paths reach
# ffmpeg. Each request value is rebuilt character by character from this
# exact allowlist, so what continues is a known-safe string, not the input.
_REQUEST_TOKEN_CHARS = {ch: ch for ch in string.ascii_letters + string.digits + "_-"}


def _request_token(value: object, *, limit: int, what: str) -> str:
    text = value if isinstance(value, str) else ""
    if not 0 < len(text) <= limit or any(ch not in _REQUEST_TOKEN_CHARS for ch in text):
        raise HTTPException(status_code=400, detail=f"Invalid {what}")
    return "".join(_REQUEST_TOKEN_CHARS[ch] for ch in text)


@router.get(
    "/dub/speech-preview/{job_id}/{render_id}/{token}",
    response_class=FileResponse,
    responses={200: {"description": "The completed take as WAV audio.",
                     "content": {"audio/wav": {"schema": {"type": "string", "format": "binary"}}}}},
)
def dub_speech_preview(job_id: str, render_id: str, token: str):
    job_id = _request_token(job_id, limit=64, what="job id")
    if not _get_job(job_id):
        raise HTTPException(status_code=404, detail="Dub job not found")
    try:
        path = preview_path(os.path.dirname(dub_seg_path(job_id, "preview")), render_id, token)
    except (ValueError, OSError):
        raise HTTPException(status_code=404, detail="Speech preview not found")
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Speech preview not found")
    return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "private, max-age=31536000, immutable"})


@router.post("/dub/generate/{job_id}")
@consumer_generation
async def dub_generate(job_id: str, req: DubRequest):
    """Adds a dub generation job to the async batch task pool."""
    return await _run_dub(job_id, req)


@router.post("/dub/plan/{job_id}")
@consumer_generation
async def dub_generation_plan(job_id: str, req: DubRequest):
    """Inspect the exact render inputs and saved speech without running TTS."""
    return await _run_dub(job_id, req, planning=True)


async def _run_dub(requested_job_id: str, req: DubRequest, *, planning: bool = False):
    # The job id and track language name files under the job dir
    # (dubbed_{lang}.wav, seg_{lang}_{id}.wav), so reject anything that is not
    # a plain token before the job is touched. Only the rebuilt values are
    # used from here on, including by every closure below.
    job_id = _request_token(requested_job_id, limit=64, what="job id")
    lang_code = _request_token(req.language_code or "und", limit=32, what="language code")
    job = _get_job(job_id)
    if not job:
        raise HTTPException(
            status_code=404,
            detail="This dub session has expired or was never created. Re-upload the video to start a new one.",
        )
    # The request carries the editor's segments as of now. If the source
    # subtitles are replaced before this render publishes, its result belongs
    # to subtitles the user no longer has.
    admitted_rev = source_segments_revision(job)
    # Fixed-window timing (narration, opted-in SRT-only rescue) cannot place
    # overlapping or out-of-range cues; name them before any synthesis. Other
    # renders keep their timing; a tiny cue that holds words would only fail
    # after the whole render (dub_speech_missing), so it is refused up front.
    _narration = (req.timing_strategy or "concise").lower() == "narration"
    _fixed_windows = uses_fixed_windows(req, subtitle_only=bool(job.get("subtitle_only")))
    id_issues = segment_id_issues(req.segment_ids or [], len(req.segments))
    if id_issues and not planning:
        raise HTTPException(status_code=422, detail={
            "code": "dub_segment_ids_collide", "issues": id_issues,
            "message": describe_issues(id_issues),
        })
    # ── Engine resolution (issue #312 class) ────────────────────────────────
    # Every rendered segment clones either source speech or a saved profile,
    # so every segment requires a cloning-capable local engine. Resolved once:
    # the short-cue check and the render must agree on what it can pronounce.
    execution = None

    async def _dub_execution():
        nonlocal execution
        if execution is not None:
            return execution
        try:
            execution = await _resolve_dub_execution()
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:
            from core.failure import is_gpu_oom

            if not is_gpu_oom(e):
                raise
            from core.public_errors import public_exception_response

            payload = public_exception_response(
                e,
                fallback="The TTS model could not be loaded.",
            )
            raise HTTPException(status_code=503, detail=payload["detail"]) from e
        return execution

    issues = cue_issues(req.segments, req.segment_ids or [], fixed_windows=_fixed_windows,
                        source_duration=float(job.get("duration") or 0.0),
                        rescue=bool(req.auto_fit_overflow))
    short = [issue for issue in issues if issue["code"] == "dub_cue_too_short"]
    if short:
        # A line that pronunciation rules remove entirely is intended silence,
        # exactly as the renderer treats it: judge the text it would speak.
        from services.pronunciation import speech_text_preparer

        short_engine_id, short_backend = await _dub_execution()

        def _spoken(rows):
            prepare_text = speech_text_preparer(engine=short_backend or short_engine_id)
            return {issue["segment"] for issue in rows
                    if prepare_text(req.segments[issue["segment"]].text,
                                    req.segments[issue["segment"]].target_lang or req.language,
                                    profile_id=req.segments[issue["segment"]].profile_id or None).strip()}

        spoken = await asyncio.to_thread(_spoken, short)
        issues = [issue for issue in issues
                  if issue["code"] != "dub_cue_too_short" or issue["segment"] in spoken]
    issues = id_issues + issues
    if issues and not planning:
        raise HTTPException(status_code=422, detail={
            "code": "dub_cue_windows_invalid" if _fixed_windows or any(
                issue["code"] != "dub_cue_too_short" for issue in issues) else "dub_cue_too_short",
            "issues": issues,
            "message": describe_issues(issues, rescue=bool(req.auto_fit_overflow) and not _narration, noun="narration block" if _narration else "subtitle"),
        })

    if _untranslated_track_error(job, req, lang_code):
        logger.warning(
            "Refusing dub %s/%s: every segment still equals its source text (source_lang=%s)",
            log_safe(job_id), log_safe(lang_code), log_safe(str(job.get("source_lang") or job.get("source_lang_override") or "unknown")),
        )
        raise HTTPException(
            status_code=409,
            detail={
                "code": "dub_untranslated",
                "message": "This track has no translation yet: every line still matches the source text. Translate it or choose the source language, then generate again.",
            },
        )

    engine_id, backend = await _dub_execution()

    # Resolve the global profile once for this job. Explicit Production
    # overrides remain authoritative, while ordinary Dubbing now follows the
    # same Fast/Balanced/Quality/Max contract as Clone and long-form work.
    from services.performance_profiles import tts_defaults
    _profile_defaults = tts_defaults(engine_id)
    _job_num_step = req.num_step if req.num_step is not None else _profile_defaults.get("num_step", 16)
    _job_postprocess = _profile_defaults.get("postprocess_output", True)

    checkpoint_state = {}

    def _source_slice_scope():
        if req.voice_match == "source_slice" and not _narration:
            return _SourceSliceInputs()
        return contextlib.nullcontext()

    async def _stream(task_id):
        # Every reference take the render resolves stays held until it ends,
        # so the retired-voice sweep never deletes one mid-dub (#2535).
        try:
            with (
                voice_leases.VoiceFileLease() as voice_lease,
                _render_staging(job_id) as stage_dir,
                _source_slice_scope() as source_slices,
            ):
                async with contextlib.aclosing(
                    _render(task_id, voice_lease, stage_dir, source_slices)
                ) as events:
                    async for event in events:
                        cache = checkpoint_state.get("cache")
                        if cache is not None and event.startswith("data: "):
                            payload = json.loads(event[6:])
                            if payload.get("type") in ("error", "cancelled", "done", "assembling"):
                                payload.update(speech_saved=cache.saved, speech_reused=cache.reused)
                                from core import diagnostic_reports
                                event = diagnostic_reports.carry_failure_identity(
                                    event, f"data: {json.dumps(payload)}\n\n",
                                )
                        yield event
        finally:
            await _run_journal_io(_drop_resume_journal_if_withdrawn, job_id, lang_code)

    async def _render(task_id, voice_lease, stage_dir, source_slices):
        total = len(req.segments)
        from services.pronunciation import speech_text_preparer, transcript_of

        def _prepare_segments():
            prepare_text = speech_text_preparer(engine=backend or engine_id)
            return [
                # Edge space is outside the take's fingerprint, so keep it
                # away from the engine's duration estimate too.
                prepare_text(
                    segment.text.strip(), segment.target_lang or req.language,
                    profile_id=(None if req.voice_match == "source_slice" and not _narration
                                else segment.profile_id or None),
                )
                for segment in req.segments
            ]

        # One saved-row snapshot and one preparation per original input. Keys,
        # timeout budgets, batches, retries and silence checks share these bytes.
        prepared_texts = await asyncio.to_thread(_prepare_segments)
        spoken_texts = [str(prepared) for prepared in prepared_texts]
        # Character counts use the words, not any phoneme markup.
        readable_texts = [transcript_of(prepared) for prepared in prepared_texts]
        preview_render = uuid.uuid4().hex
        if not planning:
            try:
                await asyncio.to_thread(prune_previews, os.path.dirname(dub_seg_path(job_id, "preview")))
            except Exception as err:  # noqa: BLE001
                logger.debug("speech preview pruning skipped: %s", type(err).__name__)

        def _save_ready(sid, path, fresh):
            with _dub_jobs_lock:
                if task_manager.is_cancelled(task_id) or source_segments_revision(job) != admitted_rev:
                    return None
                job_dir = os.path.dirname(dub_seg_path(job_id, "preview"))
                token = save_preview(job_dir, preview_render, str(sid), path)
                if fresh:
                    try:
                        dub_clip_takes.record(job_dir, admitted_rev, lang_code, sid, preview_render, path)
                    except (OSError, ValueError) as err:
                        logger.warning("could not retain clip take: %s", type(err).__name__)
                return token

        async def _ready(index, sid, path, *, fresh=False):
            # Independent, immutable files remain playable after failure/cancel;
            # they do not claim that the assembled track has been published.
            # Where hard links are unavailable the take is copied: off the loop.
            try:
                token = await asyncio.to_thread(_save_ready, sid, path, fresh)
                if token is None:
                    return None
                return f"data: {json.dumps({'type': 'segment_ready', 'current': index + 1, 'total': total, 'segment': index, 'segment_id': str(sid), 'language_code': lang_code, 'preview_url': f'/dub/speech-preview/{job_id}/{preview_render}/{token}'})}\n\n"
            except OSError as error:
                logger.warning("could not save speech preview: %s", type(error).__name__)
                return None
        all_segment_wavs = []
        sync_scores = []

        # Track language for this run (`lang_code`, validated at the route
        # entry). Everything per-track — the per-segment WAV cache,
        # fingerprints, seg_wav_kind — is keyed by it (P1.3) so a
        # multi-language job's tracks can't cross-contaminate.

        def _seg_lang_path(seg_key) -> str:
            # Per-language per-segment WAV: seg_{lang}_{id}.wav. Built through
            # dub_seg_path so the sanitisation + DUB_DIR containment guard
            # apply to the combined key. Legacy un-keyed seg_{id}.wav files
            # remain readable via the gated fallback (_legacy_seg_cache_ok).
            return dub_seg_path(job_id, f"{lang_code}_{seg_key}")

        # Fresh speech for this run, by segment id: (staged path, cache path).
        _staged: dict[str, tuple[str, str]] = {}

        def _staged_seg_path(seg_key) -> str:
            return os.path.join(stage_dir, os.path.basename(_seg_lang_path(seg_key)))

        def _publication_blocked() -> str | None:
            """Why this render may not commit now, as its terminal event.

            Called with ``_dub_jobs_lock`` held and nothing awaited before the
            commit it guards, so a cancellation or subtitle replacement either
            lands before the check or after the commit, never in between.
            """
            if task_manager.is_cancelled(task_id):
                return f"data: {json.dumps({'type': 'cancelled', 'segments_processed': total})}\n\n"
            if source_segments_revision(job) != admitted_rev:
                return f"data: {json.dumps({'type': 'error', 'error_code': 'dub_source_changed', 'error': _SOURCE_CHANGED_MESSAGE})}\n\n"
            return None

        def _install_staged_segments() -> None:
            """Promote this render's staged speech into the shared segment cache.

            Only called under ``_dub_jobs_lock`` from the publication step, so
            speech from a render that was cancelled, replaced or failed never
            becomes visible to previews or partial regeneration.
            """
            lang_hashes = _seg_hashes_by_lang(job).setdefault(lang_code, {})
            num_steps = job.setdefault("seg_num_step", {})
            for _idx, _rate, sid, fingerprint, step in _pending_seg_writes:
                staged = _staged.get(sid)
                if staged is None:
                    # The durable write failed; the cache keeps what its
                    # existing fingerprint describes.
                    continue
                staged_path, cache_path = staged
                try:
                    os.replace(staged_path, cache_path)
                except OSError as err:
                    # e.g. a preview still holds the file open on Windows.
                    logger.warning("could not install cached speech for %s: %s", sid, err)
                    continue
                if fingerprint is not None:
                    lang_hashes[sid] = fingerprint
                else:
                    lang_hashes.pop(sid, None)
                num_steps[sid] = step
            # Flat mirror for the `done` event, dub history and older frontends.
            job["seg_hashes"] = dict(lang_hashes)
            if _natural_dur_records:
                durs = job.setdefault("seg_natural_durs_by_lang", {}).setdefault(lang_code, {})
                durs.update(_natural_dur_records)

        from services.model_manager import release_device_cache

        _RELEASE_EVERY = 16
        _release_state = {"calls": 0}

        def _release_audio_tensors(*_objs) -> None:
            """Throttled, best-effort device cache release.

            ``release_device_cache`` stalls the device, so doing it for every
            segment would serialise the GPU loop; only every 16th call runs
            it. The arguments exist for call-site symmetry and are ignored: a
            local ``del`` cannot free the caller's own reference.
            """
            _release_state["calls"] += 1
            if _release_state["calls"] % _RELEASE_EVERY:
                return
            try:
                release_device_cache()
            except Exception as err:  # noqa: BLE001
                logger.debug("device cache release skipped: %s", err)

        def _store_mix_wav(
            start: float,
            end: float,
            wav: torch.Tensor,
            sr: int,
            seg_key: str,
        ):
            if wav.shape[-1] == 0:
                return (start, end, wav.new_empty((1, 0)), sr)

            # Staging is discarded however the render ends, so a dub that stops
            # early leaves no scratch audio in the project.
            path = os.path.join(stage_dir, os.path.basename(dub_seg_path(job_id, seg_key)))
            disk_audio = wav.detach().cpu()
            atomic_save_wav(path, disk_audio, sr)
            _release_audio_tensors(wav)
            return (start, end, path, sr)

        def _entry_num_samples(entry) -> int:
            source = entry[2]
            if isinstance(source, torch.Tensor):
                return int(source.shape[-1])
            try:
                return int(audio_info(source).num_frames)
            except Exception:  # noqa: BLE001
                from services.audio_io import load_audio

                decoded, _ = load_audio(source)
                length = int(decoded.shape[-1])
                del decoded
                _release_audio_tensors()
                return length

        def _load_entry_wav(entry, target_sr: int) -> torch.Tensor:
            source = entry[2]
            if isinstance(source, torch.Tensor):
                return source
            from services.audio_io import load_audio

            wav, file_sr = load_audio(source)
            if file_sr != target_sr:
                import torchaudio.functional as AF

                wav = AF.resample(wav, file_sr, target_sr)
            return wav

        def _speech_unusable(audio: torch.Tensor) -> bool:
            """True for empty, non-finite or effectively silent audio."""
            if not audio.numel():
                return True
            if audio.abs().max().item() <= 1e-6:
                return True
            return not bool(torch.isfinite(audio).all())

        def _write_memmap_wav_staged(target_path: str, samples, sample_rate: int) -> str:
            """Write a mono float32 memmap as 16-bit PCM into ``stage_dir``; return the temp path.

            The caller publishes it with ``os.replace``. No watermark is
            applied: the track is assembled from segment WAVs that were already
            marked, and marking again would double-mark it.
            """
            import wave
            from services.dub_mix import pcm16_chunks

            fd, tmp_path = tempfile.mkstemp(
                prefix=f".{os.path.basename(target_path)}.", suffix=".wav", dir=stage_dir
            )
            os.close(fd)
            try:
                step = max(sample_rate * 30, 1)
                with wave.open(tmp_path, "wb") as out:
                    out.setnchannels(1)
                    out.setsampwidth(2)
                    out.setframerate(sample_rate)
                    for pcm in pcm16_chunks(
                        samples, step, prevent_clipping=strategy == "smart_fit"
                    ):
                        out.writeframes(pcm)
            except BaseException:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
            return tmp_path


        # Phase 4.1 — partial regen. If `regen_only` is set, we only run TTS
        # on segments whose id is in that set; the others reuse their existing
        # `seg_i.wav` on disk and slot into the final mix unchanged.
        regen_only = set(req.regen_only or []) if req.regen_only is not None else None
        forced_speech_ids = set(req.regen_only or [])
        # Pronunciation is already applied to prepared text. Immutable model
        # proof and resolved synthesis inputs account for output-affecting
        # preferences without invalidating every voice for unrelated DB edits.
        checkpoint_context = {"track_language": lang_code, "voice_match": req.voice_match}
        review = None
        if req.verify_speech:
            from services.narration_check import GenerationReview
            review = GenerationReview()
            checkpoint_context["verify_speech"] = 3
        checkpoints = SpeechCheckpoints(os.path.dirname(dub_seg_path(job_id, "checkpoint")),
                                        engine_id, backend.sample_rate, checkpoint_context)
        checkpoint_state["cache"] = checkpoints
        if not planning:
            try:
                await asyncio.to_thread(checkpoints.prune)
            except Exception as err:  # noqa: BLE001
                logger.debug("speech checkpoint pruning skipped: %s", type(err).__name__)
        # Fresh takes are checkpointed only after the single provenance mark
        # at the persist point, so a reused checkpoint is never marked again.
        # Keyed by segment id: the checkpoint path (model proof taken right
        # after synthesis) and the takes that came from a checkpoint.
        _fresh_takes: dict[str, object] = {}
        # Segment id -> the checkpoint file that supplied its take.
        _checkpoint_hits: dict[str, Path] = {}
        # Where this job notes saved speech whose mark failed (#4861).
        mark_root = os.path.dirname(dub_seg_path(job_id, "checkpoint"))

        seg_ids = req.segment_ids or []
        subtitle_only = bool(job.get("subtitle_only"))
        strategy = (req.timing_strategy or "concise").lower()
        # Fixed SRT windows with pitch-preserving compression: always for the
        # narration strategy; for SRT-only projects only once overflow rescue
        # is opted in. Otherwise they keep the requested strategy and its
        # blocking timing error, as before.
        flexible_timing = uses_fixed_windows(req, subtitle_only=subtitle_only)
        if flexible_timing and strategy != "narration":
            strategy = "concise"
        # Voice-identity mode (see DubRequest.voice_match). The memo makes the
        # "consistent" pick once per speaker and hands the SAME reference to
        # every segment of that speaker for the whole run.
        voice_match = "consistent" if strategy == "narration" else (req.voice_match or "per_line").lower()
        _consistent_ref_memo: dict = {}
        review_peers = {}
        if review is not None and voice_match != "source_slice":
            # Resolve the comparison cast once, keeping references pinned for
            # the render. Limit optional cross-speaker checks to 32 speakers.
            keys = dict.fromkeys(
                auto_profile_id(row.get("speaker_id") or "Speaker 1")[len("auto:"):]
                for row in job.get("segments") or [] if isinstance(row, dict)
            )
            for key in list(keys)[:32]:
                info = resolve_consistent_ref(job, key, _consistent_ref_memo)
                path = info.get("ref_audio") if info else None
                if path and os.path.isfile(path):
                    review_peers[key] = voice_lease.hold(path)
        own_refs: dict[str, dict] = {}
        # Spoken rows without their own source clip, by index. They are never
        # synthesized or filled; a track with any of them is not published.
        missing: dict[int, dict] = {}
        if voice_match == "source_slice":
            # Resolve every line before the first synthesis or use of cached
            # audio. A prepared silent line doesn't require a voice.
            for index, (segment, spoken) in enumerate(zip(req.segments, spoken_texts)):
                if not spoken.strip() or (
                    segment.end - segment.start <= MIN_SPOKEN_SEGMENT_S and not flexible_timing
                ):
                    continue
                sid = seg_ids[index] if index < len(seg_ids) else f"seg_{index}"
                ref = await source_slices.cut(job, sid, segment.start, segment.end)
                if ref is None:
                    missing[index] = {
                        "segment": index, "cue": index + 1,
                        "segment_id": sid, "code": "dub_source_slice_missing",
                    }
                else:
                    # Existing prepared files keep their normal run lease;
                    # recut files are owned only by the independent input scope.
                    if not source_slices.owns(ref["ref_audio"]):
                        voice_lease.hold(ref["ref_audio"])
                    own_refs[str(sid)] = ref

        def _missing_slices_error() -> str:
            failures = list(missing.values())
            detail = {
                "type": "error", "error_code": "dub_source_slice_missing",
                "segment": failures[0]["segment"], "segment_id": failures[0]["segment_id"],
                "issues": failures, "error": _SOURCE_SLICE_MISSING,
            }
            return f"data: {json.dumps(detail)}\n\n"

        if missing and not own_refs:
            yield _missing_slices_error()
            return

        def _guard_for_refs(ref_paths):
            if source_slices is not None and any(source_slices.owns(path) for path in ref_paths):
                return source_slices.run_guarded
            return run_on_gpu_pool_guarded

        # Strategy-transition guard: concise, stretch_video and smart_fit all
        # re-mix *natural-rate* per-segment WAVs. If the previous run used
        # strict_slot, the on-disk WAVs are slot-squeezed ("slotted") — the
        # missing tails cannot be recovered by a re-mix. Force one full regen;
        # afterwards partial regen / fit-only re-mix (regen_only=[]) is safe.
        # Jobs predating this field have unknown kind → also regen once.
        # P1.3: the kind is per-track now (each language renders under its own
        # strategy); the flat job["seg_wav_kind"] is only consulted for jobs
        # written before the per-language map existed — once the map is
        # present, a language without an entry has unknown-kind WAVs (or none
        # at all) and must regen once, exactly like the pre-field case.
        _kind_map = job.get("seg_wav_kind_by_lang")
        _wav_kind = (
            _kind_map.get(lang_code) if isinstance(_kind_map, dict) else job.get("seg_wav_kind")
        )
        if regen_only is not None and _wav_kind != "natural":
            regen_only = None
        # A partial rerun must repair absent or corrupt caches, including before
        # Native batching decides which lines need synthesis.
        if regen_only is not None:
            hashes = (job.get("seg_hashes_by_lang") or {}).get(lang_code) or {}
            for index, segment in enumerate(req.segments):
                sid = seg_ids[index] if index < len(seg_ids) else f"seg_{index}"
                if sid in regen_only or not spoken_texts[index].strip():
                    continue
                if hashes.get(str(sid)) == _RVC_SKIPPED_FINGERPRINT:
                    # The original speech was published for playback after an
                    # interrupted conversion. A partial rerender must retry it.
                    regen_only.add(sid)
                    continue
                cache = _seg_lang_path(sid)
                if not os.path.exists(cache) and _legacy_seg_cache_ok(job, lang_code):
                    for key in (sid, index):
                        legacy = dub_seg_path(job_id, key)
                        if os.path.exists(legacy):
                            cache = legacy
                            break
                try:
                    info = audio_info(cache)
                    intact = info.num_frames > 0 and _cached_payload_intact(cache, info)
                except Exception:
                    intact = False
                if not intact:
                    regen_only.add(sid)
        def _fingerprint_for_segment(index, segment, num_step):
            return segment_fingerprint({
                "text": spoken_texts[index],
                "start": segment.start,
                "end": segment.end,
                "target_lang": segment.target_lang,
                "profile_id": segment.profile_id,
                "instruct": segment.instruct or req.instruct,
                "speed": segment.speed if segment.speed is not None else req.speed,
                "direction": segment.direction,
                "effect_preset": segment.effect_preset,
                "num_step": num_step,
                "guidance_scale": req.guidance_scale,
            }, track_lang=lang_code, voice_match=voice_match)

        if voice_match == "source_slice" and regen_only is not None:
            # An intact earlier take from a different mode is not proof of
            # this cue's source voice. Force those lines back into the plan.
            hashes = (job.get("seg_hashes_by_lang") or {}).get(lang_code) or {}
            for index, segment in enumerate(req.segments):
                sid = seg_ids[index] if index < len(seg_ids) else f"seg_{index}"
                if (str(sid) in own_refs and hashes.get(str(sid)) !=
                        _fingerprint_for_segment(index, segment, 8 if req.preview else _job_num_step)):
                    regen_only.add(sid)
        _validate_render_languages(backend, req, seg_ids, regen_only, spoken_texts,
                                   min_spoken_s=0.0 if flexible_timing else None)

        # A line about to be spoken with a deleted voice would get the engine's
        # default one. Lines that keep their saved audio do not need the voice.
        voice_gone: dict[int, str] = {}
        if voice_match != "source_slice":
            unspoken = [
                (index, seg_ids[index] if index < len(seg_ids) else f"seg_{index}", segment)
                for index, (segment, spoken) in enumerate(zip(req.segments, spoken_texts))
                if spoken.strip()
                and (flexible_timing or segment.end - segment.start > MIN_SPOKEN_SEGMENT_S)
            ]
            unspoken = [row for row in unspoken if regen_only is None or row[1] in regen_only]
            deleted = await asyncio.to_thread(
                _deleted_voices, {segment.profile_id for _, _, segment in unspoken})
            voice_gone = {index: sid for index, sid, segment in unspoken
                          if segment.profile_id in deleted}
        if voice_gone and not planning:
            yield _voice_missing_frame(voice_gone.items())
            return

        # Manifest: stable segment id per current index. Per-segment WAVs are
        # named by stable id (dub_seg_path) so regen reuses the right audio after
        # reorder; index-keyed readers (preview/export) resolve via this manifest.
        # Published with the track; a render that never commits leaves the
        # job's manifest describing the audio it actually has.
        seg_order = [seg_ids[k] if k < len(seg_ids) else f"seg_{k}" for k in range(len(req.segments))]

        # Crash-resume (#3924). Recovery copies of finished segments, reused by
        # the next render of this job only when every synthesis input matches
        # (see services/dub_resume.py). Not the shared cache: nothing here is
        # published, fingerprinted or visible to previews. Any failure falls
        # back to rendering normally. Fast previews and RVC renders (which
        # rewrite the audio after synthesis) do not take part.
        journal = None
        if not req.preview and req.regen_only is None and not rvc_is_enabled():
            try:
                journal = await _run_journal_io(
                    dub_resume.DubResumeJournal, _resume_journal_root(job_id, lang_code),
                )
                if not planning:
                    await _run_journal_io(journal.prune, {str(sid) for sid in seg_order})
            except Exception as err:  # noqa: BLE001
                logger.info("dub resume unavailable, rendering normally: %s", type(err).__name__)
                journal = None
        # Takes of a source-slice render that could not be published because
        # other lines had no clip. Keyed by the configured model, not by the
        # resume journal's proof of loaded weights, which a model named by
        # repository cannot give. The next render reuses them, then drops them.
        # RVC rewrites speech after synthesis, so it takes no part.
        kept = None
        if voice_match == "source_slice" and not rvc_is_enabled():
            kept = dub_resume.DubResumeJournal(
                _resume_journal_root(job_id, f"{lang_code}.kept"),
            )
            if not planning:
                await _run_journal_io(kept.prune, {str(sid) for sid in seg_order})
        # Existing interrupted-render evidence takes precedence. Never mask a
        # corrupt journal entry with another private copy, or bypass explicit
        # partial regeneration with provisional audio.
        resume_active = os.path.isdir(_resume_journal_root(job_id, lang_code))
        reuse_checkpoints = req.regen_only is None and not resume_active
        _ref_hash_memo: dict = {}
        _oom_degraded: set[str] = set()
        _used_recovery = False

        _model_fp_memo: list = []
        _model_load_proof: list = []
        _proof_before_render = getattr(backend, "last_model_proof", None)

        def _model_folder_fingerprint():
            """Checkpoint/file proof for engines with immutable load metadata.

            A display name, engine ID or unacknowledged sidecar configuration
            cannot prove which weights produced audio. Those render normally.
            Recheck resident metadata even after memoizing the disk scan: a
            model can first load while this render is synthesizing a segment.
            """
            try:
                from core.model_fingerprint import fingerprint_digest, tree_fingerprint

                is_omnivoice = engine_id in ("omnivoice", "omnivoice-subprocess")
                isolated = getattr(backend, "runs_out_of_process", False)
                if isolated:
                    # Engines in their own process (OmniVoice on Apple GPUs,
                    # VoxCPM2, Qwen3-TTS, CosyVoice, IndexTTS) report the files they loaded with
                    # every reply; one that reports nothing renders normally.
                    report = getattr(backend, "loaded_model_proof", None)
                    if not callable(report):
                        return True, None, None
                    resident = report(_proof_before_render)
                    loaded_checkpoint = (resident or {}).get("folder")
                elif is_omnivoice or engine_id == "cosyvoice":
                    resident = getattr(backend, "_model", None)
                    loaded_checkpoint = (getattr(resident, "_voicestudio_proof_folder", None)
                                         or getattr(resident, "_voicestudio_checkpoint", None))
                else:
                    return True, None, None
                if resident is not None and not loaded_checkpoint:
                    return True, None, None
                if not _model_fp_memo:
                    if loaded_checkpoint:
                        checkpoint = loaded_checkpoint
                    elif is_omnivoice:
                        from services.model_manager import resolve_omnivoice_checkpoint
                        from services.omnivoice_checkpoint import checkpoint_proof_folder, omnivoice_pin_kwargs

                        # Nothing is loaded yet, as after a restart: the pinned
                        # download names the exact files the next load will use.
                        checkpoint = resolve_omnivoice_checkpoint()
                        checkpoint = checkpoint_proof_folder(
                            checkpoint, omnivoice_pin_kwargs(checkpoint)) or checkpoint
                    else:
                        resolve_folder = getattr(
                            backend, "model_folder" if isolated else "_resolved_model_dir", None)
                        checkpoint = resolve_folder() if callable(resolve_folder) else None
                        if not checkpoint:
                            raise ValueError("model weights directory unavailable")
                    folder = checkpoint if os.path.isabs(checkpoint) or os.path.isdir(checkpoint) else None
                    if not folder:
                        # A mutable Hub repo name does not identify its loaded
                        # snapshot or tokenizer files across backend restarts.
                        return True, None, None
                    checkpoint = os.path.realpath(folder)
                    if is_omnivoice and not os.path.isdir(os.path.join(checkpoint, "audio_tokenizer")):
                        return True, None, None
                    fp = tree_fingerprint(checkpoint)
                    files = fp[1] if len(fp) > 1 else None
                    result = (True, repr(files) if isinstance(files, tuple) else None, checkpoint)
                    _model_load_proof.append((checkpoint, fp))
                    _model_fp_memo.append(result)
                if resident is not None:
                    checkpoint, fp = _model_load_proof[0]
                    proven = (
                        resident.get("digest") == fingerprint_digest(fp) if isolated
                        else getattr(resident, "_voicestudio_weights_fingerprint", None) == fp
                    )
                    if os.path.realpath(loaded_checkpoint) != checkpoint or not proven:
                        return True, None, None
                return _model_fp_memo[0]
            except Exception as err:  # noqa: BLE001
                logger.debug("model folder fingerprint skipped: %s", type(err).__name__)
                return True, None, None

        def _spoken_reference(prepared: dict) -> str | None:
            """The clip that decides the voice, including an engine's own default."""
            default = getattr(backend, "default_reference", None)
            return prepared.get("ref_audio") or (default() if callable(default) else None)

        def _resume_key_for(prepared: dict) -> str | None:
            """Digest of everything that decides this segment's audio, or None."""
            has_folder, folder_fp, checkpoint = _model_folder_fingerprint()
            if has_folder and folder_fp is None:
                return None
            ref_audio = _spoken_reference(prepared)
            ref_hash = dub_resume.hash_reference_file(ref_audio, _ref_hash_memo)
            if ref_audio and ref_hash is None:
                return None
            quality_refs = [prepared.get("review_reference"), *prepared.get("review_peers", ())]
            quality_hashes = [dub_resume.hash_reference_file(path, _ref_hash_memo) for path in quality_refs if path]
            if any(value is None for value in quality_hashes):
                return None
            identity = getattr(backend, "model_identity", None)
            return dub_resume.build_key({
                "engine": engine_id,
                "backend": type(backend).__qualname__,
                "model_identity": identity() if callable(identity) else None,
                "checkpoint": checkpoint,
                "sample_rate": backend.sample_rate,
                "own_mastering": bool(getattr(backend, "applies_own_mastering", False)),
                "track_lang": lang_code,
                "voice_match": voice_match,
                **({"verify_speech": 3, "review_slot": prepared["review_slot"]} if review else {}),
                "ref_sha256": ref_hash,
                **({"review_refs": quality_hashes, "review_ref_text": prepared.get("review_ref_text")}
                   if quality_hashes else {}),
                # The saved audio carries (or lacks) the provenance mark and
                # the mastering/effect chain it was rendered with (#1169).
                "watermark": bool(will_mark()),
                "mastering": [
                    MASTERING_CHAIN,
                    get_effect_chain(prepared.get("effect_preset") or "broadcast"),
                ],
                "model_folder": folder_fp,
                **{
                    field: prepared.get(field)
                    for field in (
                        "text", "language", "ref_text", "instruct", "duration",
                        "num_step", "guidance_scale", "speed", "denoise",
                        "postprocess_output", "effect_preset", "seed",
                    )
                },
            })

        async def _recovery_key(prepared, sid):
            # A complete natural take can be remixed into a strict slot. A
            # duration-constrained take cannot stand in for natural speech.
            if journal is not None and prepared.get("duration") is not None:
                natural = dict(prepared, duration=None)
                natural_key = await _run_journal_io(_resume_key_for, natural)
                if natural_key and await _run_journal_io(journal.has, sid, natural_key):
                    return natural_key
            return await _run_journal_io(_resume_key_for, prepared)

        # Both recovery mechanisms require upstream's immutable model proof.
        # An unidentifiable model renders normally, without trusting old speech.
        checkpoints.key_proof = _resume_key_for

        def _recovered_intact(path: str) -> bool:
            info = audio_info(path)
            return (
                info.sample_rate == backend.sample_rate
                and info.num_frames > 0
                and _cached_payload_intact(path, info)
            )

        # Only metadata (fingerprints, step counts) waits for the post-loop
        # persist; segment audio goes to disk as soon as it is rendered and
        # the render keeps just the paths.
        _pending_seg_writes: list[tuple] = []

        # Calibration records for the pre-synthesis duration planner
        # (services/duration_planner.py): text length + the NATURAL-rate TTS
        # duration of every freshly synthesized segment. Only meaningful for
        # the natural-rate strategies — strict_slot forces the audio to the
        # slot length, which would poison the observed chars-per-second.
        _natural_dur_records: dict[str, dict] = {}

        # Phase 4.1 bench instrumentation: measure where incremental time goes.
        # Only prints when regen_only is active (real-user incremental path).
        _t_start = time.perf_counter()
        _t_cache = 0.0
        _t_tts = 0.0
        _batched_audio: dict[int, torch.Tensor | Exception] = {}
        _batched_review_inputs: dict[int, tuple[dict, tuple | None]] = {}
        _profile_row_cache: dict[str, object | None] = {}
        _has_native_batch = (
            getattr(type(backend), "generate_batch", TTSBackend.generate_batch)
            is not TTSBackend.generate_batch
        )
        _native_batch_width = native_batch_width(backend) if _has_native_batch else 1

        def _reference_revision(prepared: dict) -> tuple | None:
            """Capture the file revisions used for synthesis or review."""
            paths = [_spoken_reference(prepared), prepared.get("review_reference"),
                     *prepared.get("review_peers", ())]
            revisions = []
            try:
                for path in dict.fromkeys(path for path in paths if path):
                    stat = os.stat(path)
                    revisions.append((path, stat.st_dev, stat.st_ino, stat.st_size,
                                      stat.st_mtime_ns, stat.st_ctime_ns))
            except OSError:
                return None
            return tuple(revisions)

        def _stable_checkpoint_path(prepared: dict, revision: tuple | None):
            # The digest is computed after synthesis; a replaced reference
            # must not relabel the take. Check both sides of key computation.
            if revision is None or revision != _reference_revision(prepared):
                return False
            path = checkpoints.path_for(prepared)
            if path and revision == _reference_revision(prepared):
                return path
            return False

        def _segment_generation_args(index, segment) -> dict:
            """Resolve the per-row controls shared by serial and native batches."""
            current_id = seg_ids[index] if index < len(seg_ids) else f"seg_{index}"
            duration = segment.end - segment.start
            profile_id = segment.profile_id or None
            speed = segment.speed if segment.speed is not None else req.speed
            language = segment.target_lang or req.language
            instruct = segment.instruct or req.instruct
            direction_text = getattr(segment, "direction", None)
            if direction_text and direction_text.strip():
                try:
                    from services.director import parse as _parse_direction

                    direction = _parse_direction(direction_text)
                    extra = direction.instruct_prompt()
                    if extra:
                        instruct = f"{instruct}, {extra}" if instruct else extra
                    bias = direction.rate_bias()
                    if (
                        bias
                        and abs(bias - 1.0) > 0.01
                        and strategy == "strict_slot"
                    ):
                        speed = (speed or 1.0) * bias
                except Exception as error:
                    logger.debug("direction parse skipped for %s: %s", current_id, error)
            return {
                "seg_id": current_id,
                "text": spoken_texts[index],
                "language": language,
                "instruct": instruct,
                "duration": duration if strategy == "strict_slot" else None,
                "num_step": 8 if req.preview else _job_num_step,
                "guidance_scale": req.guidance_scale,
                "speed": speed,
                "profile_id": profile_id,
                "effect_preset": getattr(segment, "effect_preset", None) or "broadcast",
            }

        def _kept_key(index, segment) -> str | None:
            """Digest of one source-slice line's inputs, or None when not keepable."""
            args = _segment_generation_args(index, segment)
            ref = own_refs.get(str(args.pop("seg_id")))
            if kept is None or ref is None:
                return None
            args.pop("profile_id")  # source_slice ignores voice assignments
            ref_hash = dub_resume.hash_reference_file(ref["ref_audio"], _ref_hash_memo)
            if ref_hash is None:
                return None
            try:
                model = dub_resume.configured_model(engine_id, backend)
            except Exception as err:  # noqa: BLE001 - unknown model: render again
                logger.debug("kept takes skipped: %s", type(err).__name__)
                return None
            return dub_resume.build_key({
                **args,
                "window": [segment.start, segment.end],
                **({"verify_speech": 3} if review else {}),
                "ref_sha256": ref_hash,
                "ref_text": ref.get("ref_text"),
                "engine": engine_id,
                "model": model,
                "sample_rate": backend.sample_rate,
                "track_lang": lang_code,
                "postprocess_output": _job_postprocess,
                "watermark": bool(will_mark()),
                "mastering": [MASTERING_CHAIN, get_effect_chain(args["effect_preset"])],
            })

        for i, seg in enumerate(req.segments):
            seg_id = seg_ids[i] if i < len(seg_ids) else f"seg_{i}"

            # Check abort flag before each segment
            if task_manager.is_cancelled(task_id):
                yield f"data: {json.dumps({'type': 'cancelled', 'segments_processed': i})}\n\n"
                return

            yield f"data: {json.dumps({'type': 'progress', 'current': i, 'total': total, 'text': seg.text[:50]})}\n\n"

            seg_duration = seg.end - seg.start
            if (seg_duration <= MIN_SPOKEN_SEGMENT_S and not flexible_timing) or not spoken_texts[i].strip():
                if planning:
                    yield f"data: {json.dumps({'type': 'plan_segment', 'segment_id': str(seg_id), 'action': 'silence'})}\n\n"
                    continue
                silence = torch.zeros(
                    (1, max(0, int(seg_duration * backend.sample_rate)))
                )
                all_segment_wavs.append(
                    _store_mix_wav(
                        seg.start,
                        seg.end,
                        silence,
                        backend.sample_rate,
                        f"mix_{seg_id}",
                    )
                )
                if seg_duration > MIN_SPOKEN_SEGMENT_S and seg.text.strip() and not spoken_texts[i].strip():
                    # An explicit deletion replaces any older spoken cache at
                    # the same guarded publication boundary as generated audio.
                    try:
                        staged = _staged_seg_path(seg_id)
                        atomic_save_wav(staged, silence, backend.sample_rate)
                        _staged[seg_id] = (staged, _seg_lang_path(seg_id))
                        step = 8 if req.preview else _job_num_step
                        _pending_seg_writes.append((
                            i, backend.sample_rate, seg_id, _fingerprint_for_segment(i, seg, step), step,
                        ))
                        _natural_dur_records[str(seg_id)] = {"chars": 0, "dur": 0.0}
                    except Exception as error:
                        logger.warning("could not stage intentional silence for %s: %s", log_safe(seg_id), type(error).__name__)
                try:
                    del silence
                except Exception:  # noqa: BLE001
                    pass
                _release_audio_tensors()
                sync_scores.append(1.0)
                continue

            if i in voice_gone:
                yield f"data: {json.dumps({'type': 'plan_segment', 'segment_id': str(seg_id), 'action': 'missing', 'issue': 'dub_voice_missing', 'segment': i})}\n\n"
                continue

            if i in missing:
                if planning:
                    yield f"data: {json.dumps({'type': 'plan_segment', 'segment_id': str(seg_id), 'action': 'missing', 'issue': 'dub_source_slice_missing', 'segment': i})}\n\n"
                continue

            # A take kept by an unpublished source-slice render is newer than
            # anything in the shared cache. An explicit regeneration skips it.
            kept_key = None
            if kept is not None:
                kept_key = await _run_journal_io(_kept_key, i, seg)
            reuse_kept = bool(
                kept_key and str(seg_id) not in forced_speech_ids
                and await _run_journal_io(kept.has, seg_id, kept_key)
            )
            if reuse_kept and planning:
                # Promise only what the render will accept: it checks the audio.
                reuse_kept = await _run_journal_io(lambda: kept.recover(
                    seg_id, kept_key, backend.sample_rate, _recovered_intact,
                    discard_invalid=False,
                )) is not None

            # Partial regen: if this segment isn't in the allow-list, reuse its
            # previously-rendered WAV so the final mix still covers the timeline.
            if regen_only is not None and seg_id not in regen_only and not reuse_kept:
                # This track's own cache first (seg_{lang}_{id}.wav). Legacy
                # un-keyed files (seg_{id}.wav / seg_{index}.wav) are reused
                # ONLY when no other-language track exists on the job — a
                # multi-track job's un-keyed files hold whichever language
                # rendered last, and splicing them here was exactly how
                # "Regen N changed" mixed language B into track A (P1.3).
                seg_wav_path = _seg_lang_path(seg_id)
                if not os.path.exists(seg_wav_path) and _legacy_seg_cache_ok(job, lang_code):
                    for _legacy_key in (seg_id, i):
                        _legacy = dub_seg_path(job_id, _legacy_key)
                        if os.path.exists(_legacy):
                            seg_wav_path = _legacy
                            break
                if os.path.exists(seg_wav_path):
                    if not planning:
                        await asyncio.to_thread(
                            mark_owed_file, seg_wav_path, mark_root, context="dub_generate.cached",
                        )
                    if planning:
                        # Generation refuses a spoken row whose saved take is
                        # silent (dub_speech_missing); report it the same way.
                        def _silent_take(path=seg_wav_path):
                            from services.audio_io import load_audio
                            try:
                                return _speech_unusable(load_audio(path)[0])
                            except Exception:  # noqa: BLE001
                                return True
                        unusable = bool(spoken_texts[i].strip()) and await asyncio.to_thread(_silent_take)
                        row = {'type': 'plan_segment', 'segment_id': str(seg_id), 'action': 'reuse'}
                        if unusable:
                            row.update(issue='dub_speech_missing', segment=i)
                        yield f"data: {json.dumps(row)}\n\n"
                        continue
                    _t_reuse = time.perf_counter()
                    try:
                        from services.audio_io import load_audio

                        if strategy != "strict_slot":
                            try:
                                info = audio_info(seg_wav_path)
                            except Exception:  # noqa: BLE001
                                info = None
                            if (
                                info is not None
                                and info.sample_rate == backend.sample_rate
                                and _cached_payload_intact(seg_wav_path, info)
                            ):
                                # Durable file is used in place, no scratch copy.
                                all_segment_wavs.append(
                                    (seg.start, seg.end, seg_wav_path, backend.sample_rate)
                                )
                                sync_scores.append(
                                    round(info.num_frames / info.sample_rate / max(seg_duration, 0.01), 3)
                                )
                                _t_cache += time.perf_counter() - _t_reuse
                                checkpoints.reused += 1
                                ready = await _ready(i, seg_id, seg_wav_path)
                                if ready:
                                    yield ready
                                continue
                        cached, cached_sr = load_audio(seg_wav_path)
                        if cached_sr != backend.sample_rate:
                            import torchaudio.functional as AF

                            cached = AF.resample(cached, cached_sr, backend.sample_rate)
                        ratio = round(
                            cached.shape[-1] / backend.sample_rate / max(seg_duration, 0.01), 3
                        )
                        all_segment_wavs.append(
                            _store_mix_wav(seg.start, seg.end, cached, backend.sample_rate, f"mix_{seg_id}")
                        )
                        try:
                            del cached
                        except Exception:  # noqa: BLE001
                            pass
                        _release_audio_tensors()
                        sync_scores.append(ratio)
                        _t_cache += time.perf_counter() - _t_reuse
                        checkpoints.reused += 1
                        ready = await _ready(i, seg_id, all_segment_wavs[-1][2])
                        if ready:
                            yield ready
                        continue
                    except Exception as err:  # noqa: BLE001
                        logger.warning("cached speech for %s unreadable: %s", seg_id, err)
                yield f"data: {json.dumps({'type': 'error', 'segment': i, 'segment_id': seg_id, 'error_code': 'dub_speech_missing', 'error': 'Cached speech could not be read. Regenerate this segment before exporting.'})}\n\n"
                return

            _reviewed_prepared = None

            def _gen(text, lang, instruct_str, dur_s, nstep, cfg, spd, profile_id, effect_preset,
                     *, prepare_only=False, current_seg_id=None, current_seg_index=None,
                     prefetched=None):
                nonlocal _reviewed_prepared
                # Callers pass this render's once-prepared speech, including
                # native-batch preparation and OOM retries.
                effective_seg_id = seg_id if current_seg_id is None else current_seg_id
                effective_index = i if current_seg_index is None else current_seg_index
                ref_audio = None
                ref_text = None
                used_seed = None
                # Per-segment refs are a distinct file per segment, each used
                # exactly once in this render — telling the prompt cache to
                # store them would evict the per-speaker / locked-profile
                # prompts that every OTHER segment reuses (LRU of 8 vs
                # potentially hundreds of segment clips). cache_ref=False =
                # "encode it, don't let it displace anything".
                ref_single_use = False
                review_speaker = None

                # Auto-clones extracted from the source video during prepare
                # (see services/speaker_clone.py) live at job["speaker_clones"]
                # keyed by speaker_id. We use the `auto:` prefix so they can't
                # collide with persistent voice_profiles.id values.
                # Wave 3.2: a per-segment clone ref (cut from this line's own
                # source audio) takes precedence over the per-speaker clone.
                if voice_match == "source_slice":
                    info = own_refs[str(effective_seg_id)]
                    ref_audio = info["ref_audio"]
                    ref_text = info.get("ref_text")
                    ref_single_use = True
                    profile_id = None  # The explicitly chosen mode replaces assignments.
                elif profile_id and profile_id.startswith("auto-seg:"):
                    sid = profile_id[len("auto-seg:"):]
                    info = (job.get("segment_clones") or {}).get(sid)
                    # voice_match="consistent": an auto-seg binding to the
                    # segment's OWN id is the server default from prepare —
                    # heuristic diarization skips speaker-clone extraction, so
                    # every long line gets `auto-seg:{its own id}` (see
                    # dub_core's assignment loop). That's not a user choice
                    # (the Voice dropdown can't even render auto-seg ids), so
                    # swap it for the speaker's ONE consistent reference. A
                    # CROSS binding (sid != this segment) can only come from an
                    # explicit request — honour its clip unchanged.
                    _consistent_alt = None
                    if sid == str(effective_seg_id):
                        review_speaker = _speaker_key_for_segment(job, sid)
                    if voice_match == "consistent" and sid == str(effective_seg_id):
                        _spk_key = review_speaker
                        if _spk_key:
                            _consistent_alt = resolve_consistent_ref(
                                job, _spk_key, _consistent_ref_memo
                            )
                    if _consistent_alt:
                        ref_audio = _consistent_alt.get("ref_audio")
                        ref_text = _consistent_alt.get("ref_text")
                        # Shared by every segment of the speaker → multi-use;
                        # keep it warm in the prompt cache (#1132 semantics).
                    elif info:
                        ref_audio = info.get("ref_audio")
                        ref_text = info.get("ref_text")
                        ref_single_use = True
                    profile_id = None  # prevent the voice_profiles lookup below

                elif profile_id and profile_id.startswith("auto:"):
                    key = profile_id[len("auto:"):]
                    review_speaker = key
                    if voice_match == "consistent":
                        # ONE reference per speaker for the whole dub: the
                        # pooled per-speaker clone, else the deterministic
                        # segment-clip pick (heuristic-diarized jobs have no
                        # speaker_clones at all — the key case). Multi-use by
                        # construction → ref_single_use stays False so the
                        # prompt cache keeps it warm across segments (#1132).
                        auto = resolve_consistent_ref(job, key, _consistent_ref_memo)
                        if auto:
                            ref_audio = auto.get("ref_audio")
                            ref_text = auto.get("ref_text")
                    else:
                        # per_line (DEFAULT) — #486: an `auto:{speaker}`
                        # binding still prefers THIS segment's own per-segment
                        # ref when one exists (cut from this line's source
                        # audio → matches its prosody), falling back to the
                        # per-speaker clone otherwise. This keeps the Wave 3.2
                        # per-segment-ref quality win while letting every
                        # segment carry the UI-visible `auto:` id the dub
                        # editor's Voice dropdown can actually render ("From
                        # Video → Speaker N"). `seg_id` is closed over from
                        # the per-segment loop below.
                        segment_speaker_key = _speaker_key_for_segment(
                            job, effective_seg_id
                        )
                        # Legacy jobs may not persist diarized segment rows.
                        # Preserve their established per-line preference; only
                        # suppress it when current metadata proves the user
                        # explicitly selected a different speaker.
                        selected_is_segment_speaker = (
                            segment_speaker_key is None or segment_speaker_key == key
                        )
                        seg_ref = (
                            (job.get("segment_clones") or {}).get(str(effective_seg_id))
                            if selected_is_segment_speaker
                            else None
                        )
                        if _ref_within_limit(seg_ref):
                            ref_audio = seg_ref.get("ref_audio")
                            ref_text = seg_ref.get("ref_text")
                            ref_single_use = True
                        else:
                            auto = _find_speaker_clone(
                                job.get("speaker_clones") or {}, key
                            )
                            if not _ref_within_limit(auto):
                                # Short lines may have no line-specific clip.
                                # Reuse this speaker's best source instead of
                                # silently reverting to the engine default.
                                auto = resolve_consistent_ref(
                                    job, key, _consistent_ref_memo
                                )
                            if auto:
                                ref_audio = auto.get("ref_audio")
                                ref_text = auto.get("ref_text")
                    profile_id = None  # prevent the voice_profiles lookup below

                if profile_id:
                    if profile_id not in _profile_row_cache:
                        with db_conn() as conn:
                            _profile_row_cache[profile_id] = conn.execute(
                                "SELECT * FROM voice_profiles WHERE id=?",
                                (profile_id,),
                            ).fetchone()
                    row = _profile_row_cache[profile_id]
                    if row is None and not planning:
                        raise _SavedVoiceDeleted
                    if row:
                        if row["is_locked"] and row["locked_audio_path"]:
                            ref_audio = contained_join(VOICES_DIR, row["locked_audio_path"])
                            ref_text = stored_reference_transcript(row)
                            used_seed = row["seed"]
                        elif row["instruct"] and not row["is_locked"] and not row["ref_audio_path"]:
                            # Only legacy instruction-only voices have no
                            # sample. A clone or rendered design keeps its
                            # saved reference even when it has style tags.
                            used_seed = row["seed"] 
                        else:
                            ref_audio = contained_join(VOICES_DIR, row["ref_audio_path"])
                            ref_text = stored_reference_transcript(row)
                            used_seed = row["seed"]
                            
                        if not instruct_str:
                            try:
                                _vd = row["vd_states"]
                            except (KeyError, IndexError):
                                _vd = None
                            instruct_str = heal_design_instruct(row["instruct"], _vd)
                    # The row may have been read earlier in this dub: its settings
                    # stay fixed, but a voice deleted since must not speak again.
                    if not planning and _deleted_voices({profile_id}):
                        raise _SavedVoiceDeleted

                if used_seed is not None and not prepare_only:
                    torch.manual_seed(used_seed)

                # Last gate before the engine: every resolution branch above
                # produces a PATH, and none of them can know it still exists.
                ref_audio = voice_lease.hold(warn_if_ref_missing(
                    ref_audio, job_id=job_id, seg_id=effective_seg_id, where="dub render",
                ))

                # Keep the line-specific prosody on the first take, but verify
                # its identity against the assigned speaker's shared reference.
                # Explicit source slices/cross bindings keep their own reference.
                correction_ref = None
                correction_text = None
                peers = ()
                if review is not None and review_speaker is not None:
                    canonical = resolve_consistent_ref(job, review_speaker, _consistent_ref_memo)
                    if canonical and canonical.get("ref_audio"):
                        path = canonical["ref_audio"]
                        if os.path.isfile(path):
                            correction_ref = voice_lease.hold(path)
                            correction_text = canonical.get("ref_text")
                    if correction_ref:
                        peers = tuple(dict.fromkeys(
                            path for key, path in review_peers.items()
                            if key != review_speaker and path != correction_ref
                        ))

                prepared = {
                        "text": text,
                        "language": lang if lang != "Auto" else None,
                        "ref_audio": ref_audio,
                        "ref_text": ref_text,
                        "cache_ref": not ref_single_use,
                        "instruct": instruct_str if instruct_str else None,
                        "duration": dur_s,
                        "num_step": nstep,
                        "guidance_scale": cfg,
                        "speed": spd,
                        "denoise": True,
                        "postprocess_output": _job_postprocess,
                        "effect_preset": effect_preset or "broadcast",
                        "seed": used_seed,
                    }
                if review is not None:
                    # Review uses the cue window even for natural speech, where
                    # the synthesizer receives no target duration. Include it
                    # in both checkpoint and journal identities.
                    cue = req.segments[effective_index]
                    prepared["review_slot"] = cue.end - cue.start
                if correction_ref:
                    prepared["review_reference"] = correction_ref
                    prepared["review_ref_text"] = correction_text
                    prepared["review_peers"] = peers
                if prepare_only:
                    return prepared
                if review is not None:
                    _reviewed_prepared = prepared
                if reuse_checkpoints and str(effective_seg_id) not in forced_speech_ids:
                    recovered = checkpoints.read(prepared)
                    if recovered is not None:
                        _checkpoint_hits[str(effective_seg_id)] = checkpoints.last_read
                        return recovered

                initial_audio = None
                first_revision = None
                if prefetched is not None:
                    first_audio, first_inputs = prefetched
                    first_prepared, first_revision = first_inputs
                    if first_revision is not None and first_prepared == prepared:
                        initial_audio = first_audio
                checkpoint_revision = None

                def keep(audio):
                    # Checkpointed once marked, at the persist point below.
                    _fresh_takes[str(effective_seg_id)] = (
                        bool(will_mark()), _stable_checkpoint_path(prepared, checkpoint_revision),
                    )
                    return audio

                def synthesize(steps):
                    nonlocal checkpoint_revision, initial_audio
                    checkpoint_revision = _reference_revision(prepared)
                    if initial_audio is not None and first_revision != checkpoint_revision:
                        initial_audio = None

                    def generate(seed, *, corrected=False):
                        nonlocal initial_audio
                        if initial_audio is not None:
                            # The native batch produced just this first attempt.
                            # A review or OOM retry synthesizes normally.
                            audio = initial_audio
                            initial_audio = None
                            if isinstance(audio, Exception) and _is_device_oom(audio):
                                raise audio  # Use the same low-step retry as a serial OOM.
                            if isinstance(audio, torch.Tensor) and not _speech_unusable(audio):
                                return audio
                        return backend.generate(
                            text=text, language=lang if lang != "Auto" else None,
                            ref_audio=correction_ref if corrected else ref_audio,
                            ref_text=correction_text if corrected else ref_text,
                            cache_ref=corrected or not ref_single_use,
                            instruct=instruct_str if instruct_str else None,
                            duration=dur_s, num_step=steps, guidance_scale=cfg,
                            speed=spd, denoise=True, postprocess_output=_job_postprocess,
                            **seed_engine_call(seed, backend),
                        )

                    if review is None:
                        return generate(used_seed)
                    return review.render(
                        readable_texts[effective_index], backend.sample_rate, ref_audio, used_seed, spd, generate,
                        slot=prepared["review_slot"], target_reference=correction_ref, peers=peers,
                        retry_generate=(lambda seed: generate(seed, corrected=True)) if correction_ref else None,
                    )

                try:
                    audio_out = synthesize(nstep)
                    sr = backend.sample_rate

                    # Apply per-segment DSP effect preset (default: broadcast)
                    seg_effect_preset = effect_preset or "broadcast"
                    if seg_effect_preset == "raw":
                        return keep(audio_out)

                    mastered_audio = audio_out
                    if not getattr(backend, "applies_own_mastering", False):
                        mastered_audio = apply_mastering(audio_out, sample_rate=sr)
                    effect_chain = get_effect_chain(seg_effect_preset)
                    if effect_chain:
                        mastered_audio = apply_effects_chain(
                            mastered_audio,
                            sample_rate=sr,
                            chain=effect_chain,
                        )
                    return keep(normalize_audio(mastered_audio, target_dBFS=-2.0))
                except Exception as e:
                    if not _prepare_oom_retry(e):
                        raise

                    retry_steps = min(nstep, 8)
                    # Rendered below its keyed step count: never kept for resume.
                    _oom_degraded.add(str(effective_seg_id))
                    prepared["num_step"] = retry_steps
                    # The step count arrives in the request body: log it
                    # through the CR/LF-safe renderer (py/log-injection).
                    logger.warning(
                        "OOM on segment (nstep=%s), retrying with %s steps after cache flush",
                        log_safe(nstep), log_safe(retry_steps),
                    )
                    try:
                        # An OOM retry on a single-use ref pays the reference
                        # encode a second time (~0.4s) — deliberate: caching it
                        # would reintroduce the eviction this flag exists to
                        # prevent, to optimize a path that only runs after an
                        # OOM already cost seconds.
                        audio_out = synthesize(retry_steps)
                        sr = backend.sample_rate

                        seg_effect_preset = effect_preset or "broadcast"
                        if seg_effect_preset == "raw":
                            return keep(audio_out)

                        mastered_audio = audio_out
                        if not getattr(backend, "applies_own_mastering", False):
                            mastered_audio = apply_mastering(audio_out, sample_rate=sr)
                        effect_chain = get_effect_chain(seg_effect_preset)
                        if effect_chain:
                            mastered_audio = apply_effects_chain(
                                mastered_audio,
                                sample_rate=sr,
                                chain=effect_chain,
                            )
                        return keep(normalize_audio(mastered_audio, target_dBFS=-2.0))
                    except Exception as retry_err:
                        raise RuntimeError(
                            f"Ran out of GPU memory generating this segment. "
                            f"Retried with {retry_steps} steps but still failed. "
                            f"Try the Flush button in the header to free VRAM, "
                            f"or switch to CPU in Settings. "
                            f"Underlying error: {retry_err}"
                        ) from retry_err

            if planning:
                args = _segment_generation_args(i, seg)
                prepared = _gen(args["text"], args["language"], args["instruct"],
                                args["duration"], args["num_step"], args["guidance_scale"],
                                args["speed"], args["profile_id"], args["effect_preset"],
                                prepare_only=True)
                # Verifying a take reads and hashes the whole WAV: off the loop.
                recovered = (await _run_journal_io(checkpoints.read, prepared)
                             if reuse_checkpoints and str(seg_id) not in forced_speech_ids else None)
                action = "reuse" if recovered is not None or reuse_kept else "synthesize"
                del recovered
                if action == "synthesize" and journal is not None:
                    key = await _recovery_key(prepared, seg_id)
                    if key:
                        candidate = await _run_journal_io(lambda: journal.recover(
                            str(seg_id), key, backend.sample_rate, _recovered_intact,
                            discard_invalid=False,
                        ))
                        if candidate is not None:
                            action = "reuse"
                yield f"data: {json.dumps({'type': 'plan_segment', 'segment_id': str(seg_id), 'action': action})}\n\n"
                # Long projects stay responsive while scanning saved audio.
                if i % 16 == 0:
                    await asyncio.sleep(0)
                continue

            async def _prefetch_native_batch(first_index: int) -> None:
                """Render one bounded batch and retain only its small output window."""
                nonlocal _native_batch_width
                if _native_batch_width < 2:
                    return
                batch: list[tuple[int, dict]] = []
                compatibility = None
                for candidate_index in range(first_index, len(req.segments)):
                    candidate = req.segments[candidate_index]
                    candidate_id = (
                        seg_ids[candidate_index]
                        if candidate_index < len(seg_ids)
                        else f"seg_{candidate_index}"
                    )
                    if (
                        candidate_index in _batched_audio
                        or candidate_index in missing
                        or (candidate.end - candidate.start <= MIN_SPOKEN_SEGMENT_S and not flexible_timing)
                        or not spoken_texts[candidate_index].strip()
                        or (
                            regen_only is not None
                            and candidate_id not in regen_only
                        )
                    ):
                        continue
                    args = _segment_generation_args(candidate_index, candidate)
                    try:
                        prepared = _gen(
                            args["text"],
                            args["language"],
                            args["instruct"],
                            args["duration"],
                            args["num_step"],
                            args["guidance_scale"],
                            args["speed"],
                            args["profile_id"],
                            args["effect_preset"],
                            prepare_only=True,
                            current_seg_id=args["seg_id"],
                            current_seg_index=candidate_index,
                        )
                    except Exception:
                        if candidate_index == first_index:
                            raise
                        break
                    if reuse_checkpoints and str(candidate_id) not in forced_speech_ids:
                        # A saved take is not batched; its own row reads it
                        # when consumed, so prefetch never holds decoded hits.
                        if await _run_journal_io(checkpoints.has, prepared):
                            # Its own row reads the take; scanning ahead from
                            # every hit would make long reused runs quadratic.
                            if candidate_index == first_index:
                                return
                            continue
                    if kept is not None and str(candidate_id) not in forced_speech_ids:
                        key = await _run_journal_io(_kept_key, candidate_index, candidate)
                        if key and await _run_journal_io(kept.has, candidate_id, key):
                            if candidate_index == first_index:
                                return
                            continue
                    # A finished segment recovered from an earlier run is not
                    # re-rendered; the main loop reuses it.
                    if journal is not None:
                        try:
                            recoverable_key = await _run_journal_io(_resume_key_for, prepared)
                            if recoverable_key and await _run_journal_io(journal.has, candidate_id, recoverable_key):
                                if candidate_index == first_index:
                                    return
                                continue
                        except Exception as err:  # noqa: BLE001
                            logger.debug("dub resume lookup skipped: %s", type(err).__name__)
                    # Fixed-seed profiles deliberately keep their established
                    # one-row deterministic RNG contract.
                    if prepared["seed"] is not None:
                        if candidate_index == first_index:
                            return
                        break
                    candidate_compatibility = (
                        prepared["cache_ref"],
                        bool(prepared["ref_audio"]),
                        prepared["num_step"],
                        prepared["guidance_scale"],
                        prepared["postprocess_output"],
                    )
                    if compatibility is None:
                        compatibility = candidate_compatibility
                    elif candidate_compatibility != compatibility:
                        break
                    batch.append((candidate_index, prepared))
                    if len(batch) >= _native_batch_width:
                        break
                if len(batch) < 2:
                    return

                batch_review_inputs = {}

                def _render_batch() -> list[torch.Tensor]:
                    prepared_rows = [prepared for _, prepared in batch]
                    revisions = [_reference_revision(prepared) for prepared in prepared_rows]
                    if review is not None:
                        batch_review_inputs.update(
                            (index, (prepared, revision))
                            for (index, prepared), revision in zip(batch, revisions)
                        )
                    outputs = backend.generate_batch(
                        [prepared["text"] for prepared in prepared_rows],
                        language=[prepared["language"] for prepared in prepared_rows],
                        ref_audio=[prepared["ref_audio"] for prepared in prepared_rows],
                        ref_text=[prepared["ref_text"] for prepared in prepared_rows],
                        cache_ref=prepared_rows[0]["cache_ref"],
                        instruct=[prepared["instruct"] for prepared in prepared_rows],
                        duration=[prepared["duration"] for prepared in prepared_rows],
                        num_step=prepared_rows[0]["num_step"],
                        guidance_scale=prepared_rows[0]["guidance_scale"],
                        speed=[prepared["speed"] for prepared in prepared_rows],
                        denoise=True,
                        postprocess_output=prepared_rows[0]["postprocess_output"],
                    )
                    if len(outputs) != len(prepared_rows):
                        raise RuntimeError(
                            f"native batch returned {len(outputs)} outputs for "
                            f"{len(prepared_rows)} segments"
                        )
                    if review is not None:
                        # Review each initial take in its own guarded row call,
                        # before DSP, watermarking and checkpoint publication.
                        return outputs
                    rendered = []
                    for (row_index, prepared), output, revision in zip(batch, outputs, revisions):
                        _fresh_takes[str(seg_order[row_index])] = (
                            bool(will_mark()), _stable_checkpoint_path(prepared, revision),
                        )
                        preset = prepared["effect_preset"]
                        if preset == "raw":
                            rendered.append(output)
                            continue
                        mastered = output
                        if not getattr(backend, "applies_own_mastering", False):
                            mastered = apply_mastering(mastered, sample_rate=backend.sample_rate)
                        effect_chain = get_effect_chain(preset)
                        if effect_chain:
                            mastered = apply_effects_chain(
                                mastered,
                                sample_rate=backend.sample_rate,
                                chain=effect_chain,
                            )
                        rendered.append(normalize_audio(mastered, target_dBFS=-2.0))
                    return rendered

                finished = threading.Event()
                pending_inference = []
                item_failures: dict[int, Exception] = {}

                def _tracked_batch():
                    from services.inference_cancellation import current_cancellation

                    scope = current_cancellation()
                    if scope is not None:
                        scope.batch_failures = item_failures if review is not None else None
                    try:
                        return _render_batch()
                    finally:
                        if scope is not None:
                            scope.batch_failures = None
                            pending_inference.extend(scope.pending_inference)
                        finished.set()

                batch_budget = _BATCH_DRAIN_SECONDS
                try:
                    batch_budget = batch_timeout_s([prepared["text"] for _, prepared in batch], backend)
                    batch_guard = _guard_for_refs(prepared["ref_audio"] for _, prepared in batch)
                    outputs = await batch_guard(
                        _tracked_batch, what="Dub generate batch", timeout=batch_budget,
                    )
                except Exception as error:
                    busy = isinstance(error, TimeoutError) and hasattr(error, "retry_after")
                    timed_out = isinstance(error, TimeoutError) and not busy
                    if timed_out and review is None:
                        raise
                    # A timed-out worker can still be running. An MLX waiter
                    # can also fail on one item while the broker is rendering
                    # another. Drain both before any retry or OOM cleanup.
                    # Unverified dubs historically allowed a slow sibling a
                    # normal execution budget before the fallback could run.
                    grace = _BATCH_DRAIN_SECONDS if review is not None else batch_budget
                    deadline = time.monotonic() + grace
                    while (timed_out and not finished.is_set()) or any(not f.done() for f in pending_inference):
                        if task_manager.is_cancelled(task_id):
                            return
                        if time.monotonic() >= deadline:
                            raise
                        await asyncio.sleep(.05)
                    if timed_out or pending_inference:
                        _native_batch_width = 1
                    if busy:
                        # The per-segment path applies the engine busy wait.
                        logger.info("Native dub batch deferred: engine busy")
                        return
                    if timed_out:
                        logger.info("Verified dub batch timed out, continuing one cue at a time")
                        return
                    _prepare_oom_retry(error)
                    logger.warning(
                        "Native dub batch failed for segments %s-%s; falling back: %s",
                        batch[0][0] + 1,
                        batch[-1][0] + 1,
                        error,
                    )
                    return
                _batched_audio.update(
                    (index, item_failures.get(position, outputs[position]))
                    for position, (index, _) in enumerate(batch)
                )
                _batched_review_inputs.update(batch_review_inputs)

            seg_profile = seg.profile_id or None
            seg_speed = seg.speed if hasattr(seg, 'speed') and seg.speed is not None else req.speed
            seg_lang = seg.target_lang if getattr(seg, 'target_lang', None) else req.language

            seg_instruct = seg.instruct or req.instruct
            # Phase 4.2 — if the segment carries a free-form direction, parse it
            # and append the taxonomy instruct (e.g. "urgent, surprised") on top
            # of whatever instruct was already set. Also apply the director's
            # speed bias so "urgent" actually sounds a bit quicker.
            seg_direction = getattr(seg, 'direction', None)
            if seg_direction and seg_direction.strip():
                try:
                    from services.director import parse as _parse_direction
                    d = _parse_direction(seg_direction)
                    extra_instruct = d.instruct_prompt()
                    if extra_instruct:
                        seg_instruct = (
                            f"{seg_instruct}, {extra_instruct}" if seg_instruct else extra_instruct
                        )
                    bias = d.rate_bias()
                    if bias and abs(bias - 1.0) > 0.01:
                        # Speed-bias from a Direction only multiplies seg_speed
                        # in strict_slot mode, which is the legacy path that
                        # compresses audio at synthesis time to fit the slot.
                        # In concise / stretch_video modes we preserve natural
                        # rate so the user gets the "urgent" or "slow" voice
                        # the director asked for without the chipmunk side-
                        # effect that overshooting the slot would otherwise
                        # cause.
                        if strategy == "strict_slot":
                            seg_speed = (seg_speed or 1.0) * bias
                except Exception as e:
                    logger.debug("direction parse skipped for %s: %s", getattr(seg, 'id', '?'), e)

            try:
                # Fast-preview mode for interactive edits — trade ~10–20 %
                # quality for ~2× speed by dropping flow-matching steps.
                # Client sends `preview=true` when the user is iterating;
                # before final export the client should re-call without the
                # flag to restore the explicit override or shared profile.
                _num_step = 8 if req.preview else _job_num_step
                _t_tts_0 = time.perf_counter()
                seg_effect_preset = getattr(seg, "effect_preset", None) or "broadcast"

                # In concise / stretch_video / smart_fit modes we pass
                # dur_s=None so the TTS model speaks at its natural rate for
                # this text length — the whole point of the new timing
                # strategies is to never squeeze the speech to fit at
                # synthesis time. strict_slot keeps the legacy behaviour
                # where dur_s is the slot hint.
                _dur_for_tts = seg_duration if strategy == "strict_slot" else None

                # Bounded + pool-reset on hang so a wedged dub segment can't
                # starve the GPU pool and brick the backend (#730 class).
                # Budget from the shared length-scaled helper (#1190): a long
                # dub segment used to die on the flat 300s even after v0.3.22.
                from core.generate_budget import speech_review_budget_s
                from services.model_manager import generate_timeout_s

                # Reuse this segment from an interrupted earlier render of the
                # job when (and only when) every synthesis input is identical
                # and the recovered audio verifies. Anything else, including
                # any error here, renders it normally.
                _resume_key = None
                _recovered_wav = None
                _recovered_audio = None
                _from_kept = False
                if reuse_kept:
                    try:
                        _recovered_wav = await _run_journal_io(
                            kept.recover_into, seg_id, kept_key, backend.sample_rate,
                            _recovered_intact, _staged_seg_path(seg_id),
                        )
                        if _recovered_wav:
                            from services.audio_io import load_audio

                            _recovered_audio, _ = await _run_journal_io(load_audio, _recovered_wav)
                            _from_kept = True
                    except Exception as err:  # noqa: BLE001
                        logger.info("dub kept take unusable, rendering %s: %s", log_safe(seg_id), type(err).__name__)
                        _recovered_wav = None
                if journal is not None and not _from_kept:
                    try:
                        _rargs = _segment_generation_args(i, seg)
                        _prepared = _gen(
                            _rargs["text"], _rargs["language"], _rargs["instruct"],
                            _rargs["duration"], _rargs["num_step"], _rargs["guidance_scale"],
                            _rargs["speed"], _rargs["profile_id"], _rargs["effect_preset"],
                            prepare_only=True, current_seg_id=_rargs["seg_id"],
                        )
                        _resume_key = await _recovery_key(_prepared, seg_id)
                        if _resume_key:
                            _recovered_wav = await _run_journal_io(
                                journal.recover_into, seg_id, _resume_key, backend.sample_rate,
                                _recovered_intact, _staged_seg_path(seg_id),
                            )
                        if _recovered_wav:
                            from services.audio_io import load_audio

                            _recovered_audio, _rsr = await _run_journal_io(load_audio, _recovered_wav)
                            if _rsr != backend.sample_rate or _speech_unusable(_recovered_audio):
                                raise ValueError("recovered audio is empty or at another sample rate")
                    except Exception as err:  # noqa: BLE001
                        logger.info("dub resume: rendering %s normally: %s", log_safe(seg_id), type(err).__name__)
                        if _recovered_wav:
                            await _run_journal_io(journal.drop, seg_id)
                        _recovered_wav = None
                        _recovered_audio = None

                if _recovered_audio is None and i not in _batched_audio:
                    await _prefetch_native_batch(i)
                    if task_manager.is_cancelled(task_id):
                        yield f"data: {json.dumps({'type': 'cancelled', 'segments_processed': i})}\n\n"
                        return
                if _recovered_audio is not None:
                    _batched_audio.pop(i, None)
                    _batched_review_inputs.pop(i, None)
                    audio_tensor = _recovered_audio
                    _recovered_audio = None
                    # Kept takes carry their own key, not a model proof.
                    _used_recovery = _used_recovery or not _from_kept
                    checkpoints.reused += 1
                elif i in _batched_audio and review is None:
                    audio_tensor = _batched_audio.pop(i)
                else:
                    prefetched = None
                    if i in _batched_review_inputs:
                        prefetched = (_batched_audio.pop(i), _batched_review_inputs.pop(i))
                    # A busy engine (a native stream holds it) waits inside the
                    # segment's budget instead of ending the dub; past it the
                    # busy error fails the job, never a silent gap.
                    _seg_budget = generate_timeout_s(spoken_texts[i], engine=backend)
                    execution_budget = speech_review_budget_s(_seg_budget) if review else _seg_budget
                    segment_guard = _guard_for_refs([own_refs.get(str(seg_id), {}).get("ref_audio")])
                    audio_tensor = await await_free_engine(
                        lambda: segment_guard(
                            lambda: _gen(
                                spoken_texts[i], seg_lang, seg_instruct, _dur_for_tts,
                                _num_step, req.guidance_scale, seg_speed, seg_profile, seg_effect_preset,
                                prefetched=prefetched,
                            ),
                            what="Dub generate",
                            timeout=execution_budget,
                        ),
                        budget_s=_seg_budget, what="Dub engine",
                        is_cancelled=lambda: task_manager.is_cancelled(task_id),
                    )
                _t_tts += time.perf_counter() - _t_tts_0

                # Check abort immediately after GPU work completes
                if task_manager.is_cancelled(task_id):
                    yield f"data: {json.dumps({'type': 'cancelled', 'segments_processed': i + 1})}\n\n"
                    return

                current_samples = audio_tensor.shape[-1]
                # Capture the real spoken duration before assembly fitting.
                # This is the evidence used by Agent timing and
                # keeps sync badges truthful for every timing strategy.
                natural_generated_dur = current_samples / backend.sample_rate

                # Keep the complete waveform in every cache. Fitting happens
                # once during assembly; pre-trimming here destroyed words before
                # the pitch-preserving stretcher could see them.
                if current_samples == 0 or not torch.isfinite(audio_tensor).all() or not torch.any(audio_tensor.abs() > 1e-6):
                    raise ValueError("The speech engine returned empty or silent audio")

                generated_dur = natural_generated_dur
                sync_ratio = round(generated_dur / max(seg_duration, 0.01), 3)

                sync_scores.append(sync_ratio)

                # Duration-planner calibration sample: this text length spoke
                # for this long at natural rate. Keyed by stable seg id and
                # merged into the per-language job map after the loop.
                if spoken_texts[i].strip() and generated_dur > 0:
                    _natural_dur_records[str(seg_id)] = {
                        "chars": len(readable_texts[i].strip()),
                        "dur": round(generated_dur, 4),
                        "voice": seg.profile_id or None,
                        "engine": engine_id,
                        "model": getattr(backend, "built_identity", lambda: None)(),
                        # Not the normal pace of the saved voice: a length or
                        # speed was asked for, or the source speaker was cloned.
                        **({"forced": True} if _dur_for_tts is not None
                           or (seg_speed or 1.0) != 1.0
                           or req.voice_match == "source_slice" else {}),
                    }

                # Build the fingerprint now (cheap) but defer the disk write
                # and job flush to the batch-write phase after the GPU loop.
                _seg_fp = None
                actual_steps = min(_num_step, 8) if str(seg_id) in _oom_degraded else _num_step
                try:
                    # track_lang scopes the hash to THIS track (P1.3); the
                    # client-side recompute (/tools/incremental) sends the
                    # same code, so parity (#281 class) holds per language.
                    _seg_fp = _fingerprint_for_segment(i, seg, actual_steps)
                except Exception as e:
                    logger.debug("seg fingerprint skipped for %s: %s", seg_id, e)

                # RVC runs on CPU. Keep its intermediate WAV in the worker
                # so abandoned inference cannot write to render staging.
                _rvc_converted = False
                _rvc_on = rvc_is_enabled()
                _checkpoint_file = _checkpoint_hits.pop(str(seg_id), None)
                _from_checkpoint = _checkpoint_file is not None
                if _from_checkpoint:
                    # Saved takes are keyed by the same model proof as the
                    # journal, so they share its mixed-weights guard below.
                    _used_recovery = True
                _fresh_checkpoint = _fresh_takes.pop(str(seg_id), None)
                if _rvc_on:
                    try:
                        # Wait outside the worker queue. A brief overlap with singing
                        # should not drop the requested voice or retain cancelled audio.
                        rvc_wav, rvc_sr = await await_free_engine(
                            functools.partial(
                                run_on_gpu_pool_guarded,
                                functools.partial(_convert_rvc_segment, audio_tensor, backend.sample_rate),
                                what="Dub RVC", executor=_rvc_pool, queue_timeout=1.0,
                                timeout=generate_timeout_s(spoken_texts[i], execution_device="cpu"),
                            ),
                            budget_s=1.0, backoff=(0.05, 0.1), what="Dub RVC",
                            is_cancelled=lambda: task_manager.is_cancelled(task_id),
                        )
                        if rvc_sr != backend.sample_rate or _speech_unusable(rvc_wav):
                            raise ValueError("RVC returned unusable audio or a different sample rate.")
                        audio_tensor = rvc_wav
                        _rvc_converted = True
                    except Exception as e:
                        if task_manager.is_cancelled(task_id):
                            yield f"data: {json.dumps({'type': 'cancelled', 'segments_processed': i + 1})}\n\n"
                            return
                        if isinstance(e, GpuPoolBusyError):
                            _seg_fp = _RVC_SKIPPED_FINGERPRINT
                            reason = "Voice conversion is busy. Original speech kept."
                        elif isinstance(e, GpuJobTimeoutError):
                            _seg_fp = _RVC_SKIPPED_FINGERPRINT
                            reason = "Voice conversion timed out. Original speech kept."
                        else:
                            reason = str(e)[:120]
                        yield f"data: {json.dumps({'type': 'warning', 'segment': i, 'message': f'RVC skipped: {reason}'})}\n\n"

                _pending_seg_writes.append((i, backend.sample_rate, seg_id, _seg_fp, actual_steps))

                # Watermark policy: fresh TTS output is marked exactly once,
                # here, just before it is persisted. That WAV is both the
                # downloadable segment and the assembly input, so the final
                # track inherits the mark. Cached reuse is already marked and
                # silence has nothing to mark, so nothing else marks again.
                # Recovered audio and private checkpoints were marked when
                # first rendered; only a waveform RVC replaced, or one whose
                # mark failed then, needs a mark.
                _unmarked = audio_tensor
                _reused_file = _recovered_wav or _checkpoint_file
                _owed = bool(_reused_file) and await asyncio.to_thread(
                    owes_mark, _reused_file, mark_root,
                )
                _marking = (_recovered_wav is None and not _from_checkpoint) or _rvc_converted or _owed
                if _marking:
                    audio_tensor = await mark_synthetic_async(
                        audio_tensor, backend.sample_rate, context="dub_generate.segment"
                    )
                # Checkpoints hold TTS output. An RVC waveform is never kept:
                # reusing it would convert the voice a second time. The identity
                # records whether marking was on. A take whose mark failed is
                # kept and noted, so a later render marks it instead of
                # synthesizing it again; one marked although the identity says
                # otherwise (preference changed mid-render) is used, not kept.
                _was_marked = mark_embedded(_unmarked, audio_tensor)
                _missed = _marking and not _was_marked and will_mark()
                if _owed and _was_marked and _checkpoint_file is not None and not _rvc_converted:
                    await _run_journal_io(checkpoints.write_at, _checkpoint_file, audio_tensor)
                if (_fresh_checkpoint is not None and not _rvc_on and not _missed
                        and _fresh_checkpoint[0] != _was_marked):
                    logger.info("speech checkpoint skipped for %s: provenance mark state changed",
                                log_safe(seg_id))
                elif _fresh_checkpoint is not None and not _rvc_on:
                    try:
                        await _run_journal_io(checkpoints.write_at, _fresh_checkpoint[1], audio_tensor)
                        if _missed and _fresh_checkpoint[1]:
                            await asyncio.to_thread(remember_unmarked, _fresh_checkpoint[1], mark_root)
                    except Exception as err:  # noqa: BLE001
                        # A cache failure never discards usable speech.
                        logger.warning("speech checkpoint skipped for %s: %s", log_safe(seg_id), type(err).__name__)

                if _used_recovery:
                    _, _validated_model_fp, _ = await _run_journal_io(_model_folder_fingerprint)
                    if _validated_model_fp is None:
                        # A cold model can load after earlier segments were
                        # recovered. Never publish those alongside audio from
                        # different weights; a retry renders the new artifact.
                        raise RuntimeError("Model artifact changed during dub recovery")
                if journal is not None and _resume_key:
                    _validated_key = await _run_journal_io(_resume_key_for, _reviewed_prepared or _prepared)
                    if _validated_key != _resume_key:
                        _resume_key = None

                seg_wav_path = _staged_seg_path(seg_id)
                try:
                    # Recovered speech is already on disk, unless just marked.
                    _rewritten = _recovered_wav is None or (_owed and _was_marked)
                    if _rewritten:
                        atomic_save_wav(seg_wav_path, audio_tensor, backend.sample_rate)
                    if _missed:
                        await asyncio.to_thread(remember_unmarked, seg_wav_path, mark_root)
                    _staged[seg_id] = (seg_wav_path, _seg_lang_path(seg_id))
                    if (
                        journal is not None
                        and _rewritten
                        and _resume_key
                        and str(seg_id) not in _oom_degraded
                    ):
                        await _run_journal_io(
                            journal.record, seg_id, _resume_key, seg_wav_path, backend.sample_rate,
                        )
                    if (
                        missing and kept_key and not _from_kept
                        # The key says whether marking is on. A take whose mark
                        # failed was noted above and is marked when reused; one
                        # marked although marking is now off is not kept.
                        and (_missed or _was_marked == bool(will_mark()))
                        and str(seg_id) not in _oom_degraded
                    ):
                        await _run_journal_io(
                            kept.record, seg_id, kept_key, seg_wav_path, backend.sample_rate,
                        )
                    all_segment_wavs.append(
                        (seg.start, seg.end, seg_wav_path, backend.sample_rate)
                    )
                except Exception as write_err:  # noqa: BLE001
                    # Nothing is registered for publication; the render goes on
                    # with a scratch copy so one failed write cannot abort it.
                    logger.warning("could not stage speech for %s: %s", log_safe(seg_id), type(write_err).__name__)
                    all_segment_wavs.append(
                        _store_mix_wav(seg.start, seg.end, audio_tensor, backend.sample_rate, f"mix_{seg_id}")
                    )
                ready = await _ready(i, seg_id, all_segment_wavs[-1][2], fresh=(_recovered_wav is None and not _from_checkpoint) or _rvc_converted)
                if ready:
                    yield ready
                # Check natural speech immediately, before synthesizing the rest
                # of a long video. The valid take is already checkpointed.
                if strategy == "concise" and not flexible_timing and not req.auto_fit_overflow:
                    effective_end = seg.end + max(0.0, float(req.overflow_budget_s or 0.0))
                    if i + 1 < total:
                        gap = req.segments[i + 1].start - seg.end
                        if gap > GAP_OVERFLOW_BUFFER_S:
                            effective_end += min(gap - GAP_OVERFLOW_BUFFER_S, GAP_OVERFLOW_MAX_S)
                    spoken = trim_speech_padding(audio_tensor, backend.sample_rate)
                    room_samples = int(max(0, effective_end - seg.start) * backend.sample_rate)
                    if spoken.shape[-1] > room_samples:
                        yield _timing_overflow(i, seg_id, 'The speech does not fit its time slot. Shorten the text or adjust the timing.', spoken.shape[-1], room_samples, backend.sample_rate)
                        return
                try:
                    del audio_tensor
                except Exception:  # noqa: BLE001
                    pass
                _release_audio_tensors()
            except _SavedVoiceDeleted:
                yield _voice_missing_frame([(i, seg_id)])
                return
            except Exception as e:
                if (isinstance(e, TimeoutError) and hasattr(e, "retry_after")
                        and task_manager.is_cancelled(task_id)):
                    # Cancelled while waiting for a busy engine: a stop, not a failure.
                    yield f"data: {json.dumps({'type': 'cancelled', 'segments_processed': i})}\n\n"
                    return
                # A task-stream error bypasses the global exception handler.
                # Never publish engine exception text here: allocator errors
                # carry process tables and arbitrary failures can carry paths,
                # tokens, or source text. The shared helper enriches recognized
                # classes using VoiceStudio-owned constants only.
                from core.public_errors import stream_generation_failure

                from core import diagnostic_reports
                from core.failure import licence_required_detail
                licence = licence_required_detail(e)
                reported = False
                if licence is None and not task_manager.is_cancelled(task_id):
                    reported = diagnostic_reports.capture_failure("dub", error=e)
                error_detail = stream_generation_failure(e)["detail"]
                logger.exception("Dub generation failed for segment %s", seg_id)
                error_frame = {'type': 'error', 'segment': i, 'segment_id': seg_id, 'error': error_detail,
                               **diagnostic_reports.handled_fields(e)}
                if licence is not None:
                    # Keep the expected refusal distinguishable after its
                    # exception has become a persisted task-stream frame.
                    error_frame['error_code'] = licence['code']
                    # The app's licence dialog and the banner's Accept licence
                    # action read these, as from an HTTP licence refusal (#4729).
                    error_frame['code'] = licence['code']
                    error_frame['models'] = licence.get('models', [])
                yield diagnostic_reports.preserve_failure_identity(
                    f"data: {json.dumps(error_frame)}\n\n",
                    e, reported=reported,
                )
                return

        if planning:
            return
        if missing:
            # The good lines are saved; report the rest and publish nothing.
            with _dub_jobs_lock:
                blocked = _publication_blocked()
            yield blocked if blocked is not None else _missing_slices_error()
            return
        _t_loop_end = time.perf_counter()

        yield f"data: {json.dumps({'type': 'assembling', 'speech_saved': checkpoints.saved, 'speech_reused': checkpoints.reused})}\n\n"

        # ── Batch metadata phase ──
        # Per-segment WAVs were staged during the loop to keep RAM bounded and
        # stay staged through assembly: the cache behind previews and partial
        # regeneration receives them, with their fingerprints, only when the
        # track is published (_install_staged_segments). Stop early when the
        # render can no longer publish, instead of assembling a track for
        # nothing.
        _t_diskw_0 = time.perf_counter()
        with _dub_jobs_lock:
            blocked = _publication_blocked()
        if blocked is not None:
            yield blocked
            return
        _t_diskw = time.perf_counter() - _t_diskw_0

        sr = backend.sample_rate
        slot_fit = (req.slot_fit or "time_stretch").lower()
        overflow_budget_s = max(0.0, float(req.overflow_budget_s or 0.0))

        # Per-segment fit_status emitted alongside the legacy sync_scores so
        # the UI can replace the lying "Sync: 100%" badge with a truthful
        # "Fits / Overflows +0.4s / Slipped 0.2s / Video stretched 1.18×".
        fit_status: list[dict] = []

        # Mode B layout: when stretch_video is on, compute a new timeline
        # where each segment's slot equals the natural-rate dub audio length;
        # gaps stay at 1.0×. Persisted on the job so dub_export.py can build
        # the matching per-segment setpts filter chain on the source video.
        new_layout: list[tuple[float, float]] = []
        video_stretch_plan: list[dict] = []
        fit_plan = None  # smart_fit only — services.fit_planner.FitPlan
        orig_total_dur = float(job.get("duration") or 0.0)

        subtitle_layout = []
        if flexible_timing:
            from services.subtitle_audio import bounded_audio_layout
            # Validate windows before allocating the mix. Durations are measured
            # after trimming speech padding in the mix loop, never from raw WAV sizes.
            subtitle_layout, total_duration = bounded_audio_layout(
                [(e[0], e[1]) for e in all_segment_wavs], [0.0] * len(all_segment_wavs), orig_total_dur,
            )
            import math
            total_samples = int(math.ceil(total_duration * sr))
        elif strategy == "stretch_video":
            cursor = 0.0
            # Pull each slot's sample count first, then lay the slots end to end.
            counts = [_entry_num_samples(e) for e in all_segment_wavs]
            slots = [
                (e[0], e[1], n / e[3] if n > 0 else None)
                for e, n in zip(all_segment_wavs, counts)
            ]
            for idx, (slot_start, slot_end, spoken_s) in enumerate(slots):
                length_s = spoken_s if spoken_s is not None else max(0, slot_end - slot_start)
                if idx == 0:
                    cursor = slot_start  # keeps the lead-in before the first line
                else:
                    cursor += max(0, slot_start - slots[idx - 1][1])
                span = (cursor, cursor + length_s)
                new_layout.append(span)
                video_stretch_plan.append(dict(zip(
                    ("orig_start", "orig_end", "new_start", "new_end"),
                    (round(v, 4) for v in (slot_start, slot_end, *span)),
                )))
                video_stretch_plan[-1]["stretch_ratio"] = round(
                    length_s / max(1e-3, slot_end - slot_start), 4
                )
                cursor = span[1]
            # Preserve the trailing tail (anything after the last seg in the
            # original video) at 1.0× rate.
            if all_segment_wavs:
                last_orig_end = all_segment_wavs[-1][1]
                cursor += max(0.0, orig_total_dur - last_orig_end)
            new_total_dur = max(cursor, orig_total_dur)
            total_samples = int(new_total_dur * sr)
        elif strategy == "smart_fit":
            # Smart Fit: plan the audio-rate / video-ratio split per segment
            # from the natural-rate WAV lengths. Pure planning — the mix
            # loop below applies the audio side; the video side ships as
            # fit_plans[lang] for the (Phase B) export pipeline.
            _fo = req.fit_options
            _fit_defaults = FitParams()
            fit_params = FitParams(
                max_audio_only_rate=float(getattr(_fo, "max_audio_only_rate", None) or _fit_defaults.max_audio_only_rate),
                audio_rate_cap=float(getattr(_fo, "audio_rate_cap", None) or _fit_defaults.audio_rate_cap),
                video_slow_cap=float(getattr(_fo, "video_slow_cap", None) or _fit_defaults.video_slow_cap),
                gap_guard_s=float(_fo.gap_guard_s) if _fo is not None and _fo.gap_guard_s is not None else _fit_defaults.gap_guard_s,
                allow_video_retime=bool(_fo.allow_video_retime) if _fo is not None and _fo.allow_video_retime is not None else _fit_defaults.allow_video_retime,
                min_audio_rate=(
                    float(_fo.min_audio_rate)
                    if _fo is not None and _fo.min_audio_rate is not None
                    else _underrun_min_rate()
                ),
            )
            plan_segments = [
                {
                    "id": seg_order[k] if k < len(seg_order) else f"seg_{k}",
                    "start": entry[0],
                    "end": entry[1],
                }
                for k, entry in enumerate(all_segment_wavs)
            ]
            natural_durations = [
                _entry_num_samples(entry) / entry[3] for entry in all_segment_wavs
            ]
            fit_plan = plan_fit(plan_segments, natural_durations, orig_total_dur, fit_params)
            total_samples = int(fit_plan.total_duration * sr)
        else:
            timeline = orig_total_dur
            if timeline <= 0:
                # No recorded duration: never publish an empty track. Speech
                # may use the per-job slip budget after the last cue.
                timeline = max((float(e[1]) for e in all_segment_wavs), default=0.0) + max(
                    0.0, float(req.overflow_budget_s or 0.0))
            total_samples = int(timeline * sr)

        # smart_fit: cue times for the fitted timeline, computed from the
        # ACTUAL stretched/trimmed sample positions in the mix loop below —
        # not from the plan — so subtitles land exactly on the audio.
        fitted_cues: list[dict] = []
        playback_cues: dict[str, dict[str, float]] = {}

        track_path = _track_path(job_id, lang_code)
        import gc

        import numpy as np

        from services.dub_mix import reserve_mix

        os.makedirs(os.path.dirname(track_path), exist_ok=True)
        mix_samples = max(total_samples, 1)
        mix_fd, mix_file = tempfile.mkstemp(
            dir=os.path.dirname(track_path),
            prefix=f".{os.path.basename(track_path)}.",
            suffix=".raw-f32.mix",
        )
        os.close(mix_fd)
        mix_audio = None
        try:
            # A cancel waits for the writer, so the cleanup below can delete the file.
            stop = threading.Event()
            await _run_journal_io(
                reserve_mix, mix_file, mix_samples, stop.is_set, on_cancel=stop.set)
            mix_audio = np.memmap(mix_file, dtype=np.float32, mode="r+", shape=(mix_samples,))

            def _linear_resize(tensor, target):
                return torch.nn.functional.interpolate(
                    tensor.unsqueeze(0), size=target, mode="linear", align_corners=False
                ).squeeze(0)

            for i, (start, end, wav_path, _entry_sr) in enumerate(all_segment_wavs):
                if task_manager.is_cancelled(task_id):
                    yield f"data: {json.dumps({'type': 'cancelled', 'segments_processed': total})}\n\n"
                    return
                seg_req = req.segments[i] if i < len(req.segments) else None
                gain = getattr(seg_req, "gain", None) if seg_req is not None else None
                gain = min(2.0, max(0.0, float(gain if gain is not None else 1.0)))

                try:
                    # Off the loop, which also lets requests (a Stop among them)
                    # in between lines: a long video has over a thousand.
                    wav = await _run_journal_io(
                        _load_entry_wav, (start, end, wav_path, sr), sr)
                except Exception as err:  # noqa: BLE001
                    logger.error("could not read speech for segment %s: %s", i, err)
                    yield f"data: {json.dumps({'type': 'error', 'segment': i, 'segment_id': seg_order[i], 'error_code': 'dub_speech_missing', 'error': 'A speech segment could not be read. Regenerate it and try again.'})}\n\n"
                    return

                if seg_req is not None and spoken_texts[i].strip():
                    if _speech_unusable(wav):
                        yield f"data: {json.dumps({'type': 'error', 'segment': i, 'segment_id': seg_order[i], 'error_code': 'dub_speech_missing', 'error': 'A speech segment is empty or silent. Regenerate it and try again.'})}\n\n"
                        return
                    wav = trim_speech_padding(wav, sr)

                adjusted = wav * gain
                if adjusted.shape[0] > 1:
                    adjusted = adjusted.mean(dim=0, keepdim=True)
                wl = int(adjusted.shape[-1])
                natural_dur = wl / sr if wl else 0.0
                orig_dur = max(0, end - start)

                if flexible_timing:
                    # Every block owns its original SRT window. Speed fitting
                    # cannot borrow the following gap or move the next onset.
                    place_at = start
                    slot_samples = max(1, int(end * sr) - int(start * sr))
                    target_samples = min(wl, slot_samples)
                    rate = wl / target_samples if target_samples else 1.0
                    if wl > slot_samples:
                        adjusted = await _pitch_preserving_stretch(adjusted, slot_samples, sr)
                        wl = int(adjusted.shape[-1])
                    if wl > slot_samples:
                        yield _timing_overflow(i, seg_order[i], 'Audio fitting exceeded its subtitle window. Regenerate only this block.', wl, slot_samples, sr)
                        return
                    speech_end = place_at + wl / sr
                    fit_status.append({"status": "fits", "overflow_s": 0.0,
                                       "audio_rate": round(rate, 6), "auto_adjusted": rate > 1.0,
                                       "placed_start": round(place_at, 4), "placed_end": round(speech_end, 4),
                                       "drift_s": 0.0, "timing_version": 2,
                                       "window_start": start, "window_end": end})
                elif strategy == "stretch_video":
                    place_at, _ = new_layout[i]
                    fit_status.append({
                        "status": "video_stretched",
                        "stretch_ratio": round(natural_dur / max(orig_dur, 1e-3), 3),
                    })
                elif strategy == "smart_fit":
                    planned = fit_plan.segments[i]
                    place_at = planned.new_start
                    planned_slot = int(max(0, planned.new_end - planned.new_start) * sr)
                    target = max(1, round(wl / planned.audio_rate)) if wl else 0
                    auto_adjusted = bool(req.auto_fit_overflow and planned_slot > 0 and target > planned_slot + int(sr * 0.02))
                    if auto_adjusted:
                        target = planned_slot
                    actual_rate = wl / target if target else 1.0
                    if target > 0 and target != wl:
                        if auto_adjusted:
                            # Fit once from the full take; never resample twice
                            # or discard its tail to rescue a timing overflow.
                            adjusted = await _pitch_preserving_stretch(adjusted, target, sr)
                        else:
                            try:
                                adjusted = await _pitch_preserving_stretch(adjusted, target, sr)
                            except Exception as err:  # noqa: BLE001
                                logger.warning("pitch-preserving stretch failed (%s); using linear resize", err)
                                adjusted = _linear_resize(adjusted, target)
                        wl = adjusted.shape[-1]
                    if planned_slot > 0 and wl > planned_slot + int(sr * 0.02):
                        yield _timing_overflow(i, seg_order[i], 'The speech is longer than the fitting limits allow. Shorten the translation or relax the caps.', wl, planned_slot, sr)
                        return
                    extras = (
                        ("audio_rate", actual_rate, abs(actual_rate - 1.0) > 1e-6),
                        ("video_ratio", planned.video_ratio, planned.video_ratio > 1.0 + 1e-6),
                        ("overflow_s", planned.overflow_s, planned.overflow_s > 0),
                    )
                    fit_status.append(
                        {"status": "fits" if auto_adjusted else planned.status,
                         "auto_adjusted": auto_adjusted,
                         **{key: round(val, 3) for key, val, wanted in extras if wanted}}
                    )
                    fitted_cues.append({
                        "id": planned.seg_id,
                        "start": round(place_at, 4),
                        "end": round(place_at + wl / sr, 4),
                    })
                elif strategy == "concise":
                    place_at = start
                    effective_end = end
                    if i + 1 < len(all_segment_wavs):
                        gap = all_segment_wavs[i + 1][0] - end
                        if gap > GAP_OVERFLOW_BUFFER_S:
                            effective_end += min(gap - GAP_OVERFLOW_BUFFER_S, GAP_OVERFLOW_MAX_S)
                    effective_end += overflow_budget_s
                    if req.auto_fit_overflow:
                        # Rescue stops at the source end and the next onset,
                        # but always keeps at least this cue's own window:
                        # an unknown duration or an overlapping next cue must
                        # never leave an empty slot that skips the fit.
                        if i + 1 < len(all_segment_wavs):
                            effective_end = min(effective_end, all_segment_wavs[i + 1][0])
                        effective_end = max(effective_end, end)
                        # Nothing past a known source end is played: fit
                        # there (cues starting after it are refused upfront).
                        if orig_total_dur > 0:
                            effective_end = min(effective_end, orig_total_dur)
                    slot_samples = int(max(0, effective_end - start) * sr)
                    if wl > 0 and slot_samples <= 0:
                        # No playable sample to fit into: never report "fits"
                        # and then mix the unfitted speech.
                        yield _timing_overflow(i, seg_order[i], 'This line has no time to play in. Lengthen its subtitle or move it earlier.', wl, slot_samples, sr)
                        return
                    if slot_samples > 0 and wl > slot_samples:
                        if req.auto_fit_overflow:
                            rate = wl / slot_samples
                            adjusted = await _pitch_preserving_stretch(adjusted, slot_samples, sr)
                            wl = adjusted.shape[-1]
                            fit_status.append({"status": "fits", "auto_adjusted": True,
                                               "audio_rate": round(rate, 3), "compression_applied": True})
                        else:
                            yield _timing_overflow(i, seg_order[i], 'The speech does not fit its time slot. Shorten the text or adjust the timing.', wl, slot_samples, sr)
                            return
                    else:
                        fit_status.append({"status": "fits"})
                else:
                    place_at = start
                    slot_samples = int(max(0, end - start) * sr)
                    slowed_rate = None
                    if slot_fit != "off" and slot_samples > 0 and wl > slot_samples:
                        if slot_fit == "time_stretch":
                            try:
                                adjusted = await _pitch_preserving_stretch(adjusted, slot_samples, sr)
                            except Exception as err:  # noqa: BLE001
                                logger.warning("pitch-preserving stretch failed (%s); using linear resize", err)
                                adjusted = _linear_resize(adjusted, slot_samples)
                        elif slot_fit == "trim":
                            adjusted = adjusted[..., :slot_samples]
                        wl = adjusted.shape[-1]
                    elif slot_fit == "time_stretch" and slot_samples > 0 and 0 < wl < slot_samples:
                        wl_before = wl
                        try:
                            adjusted = await _pitch_preserving_stretch(adjusted, slot_samples, sr)
                            slowed_rate = wl_before / slot_samples
                        except Exception as err:  # noqa: BLE001
                            logger.warning("underrun slow-down failed (%s); keeping natural rate", err)
                        wl = adjusted.shape[-1]
                    if slowed_rate is not None:
                        fit_status.append({"status": "audio_slowed", "audio_rate": round(slowed_rate, 3)})
                    else:
                        fit_status.append({
                            "status": "fits",
                            "compression_applied": slot_fit == "time_stretch" and wl != int(natural_dur * sr),
                        })

                fade_samples = int(0.015 * sr)
                if fade_samples > 0 and wl > fade_samples * 2:
                    ramp = torch.linspace(0.0, 1.0, fade_samples, device=adjusted.device)
                    adjusted[0, :fade_samples] *= ramp
                    adjusted[0, -fade_samples:] *= ramp.flip(0)

                start_sample = int(place_at * sr)
                if start_sample < 0:
                    adjusted = adjusted[..., -start_sample:]
                    wl = int(adjusted.shape[-1])
                    start_sample = 0
                end_sample = min(start_sample + wl, total_samples)
                if start_sample < total_samples and end_sample > start_sample:
                    playback_cues[str(seg_order[i])] = {
                        "start": start_sample / sr,
                        "end": end_sample / sr,
                    }
                    placed = (
                        adjusted[0, :end_sample - start_sample]
                        .detach()
                        .to(device="cpu", dtype=torch.float32)
                        .clamp(-1.0, 1.0)
                        .numpy()
                    )
                    mix_audio[start_sample:end_sample] += placed

                try:
                    del wav, adjusted
                except Exception:  # noqa: BLE001
                    pass
                _release_audio_tensors()

            _t_save_0 = time.perf_counter()
            track_tmp = await _run_journal_io(
                _write_memmap_wav_staged, track_path, mix_audio[:mix_samples], sr)
            _t_save = time.perf_counter() - _t_save_0
            _t_mix = _t_save_0 - _t_loop_end
        finally:
            try:
                if mix_audio is not None:
                    mix_audio.flush()
                    mmap_handle = getattr(mix_audio, "_mmap", None)
                    if mmap_handle is not None:
                        mmap_handle.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                del mix_audio
            except Exception:  # noqa: BLE001
                pass
            try:
                gc.collect()
            except Exception:  # noqa: BLE001
                pass
            try:
                os.unlink(mix_file)
            except OSError:
                pass
        # ── Publication ───────────────────────────────────────────────
        # The finished track and its segment speech replace the previous ones
        # only if nothing has cancelled or superseded this render; otherwise
        # the previous track, its segment cache, its metadata and the job's
        # subtitles stay exactly as they were.
        with _dub_jobs_lock:
            blocked = _publication_blocked()
            if blocked is None:
                os.replace(track_tmp, track_path)
                _install_staged_segments()
                # Per-track metadata. For stretch_video, the dub wav is at the new
                # (longer) timeline, so we record its actual duration here too — the
                # mux step needs this to know whether to use the original video as-is
                # or stretch it per the plan.
                track_dur = total_samples / sr if total_samples > 0 else 0.0
                job["dubbed_tracks"][lang_code] = {
                    "path": track_path,
                    "language": req.language,
                    "language_code": lang_code,
                    "duration": round(track_dur, 4),
                    "timing_strategy": strategy,
                    "publication": task_id,
                    "playback_cues": playback_cues,
                    "source_segments": [{"start": seg.start, "end": seg.end} for seg in req.segments],
                    "qc_inputs": {
                        str(sid): {"text": seg.text, "start": seg.start, "end": seg.end}
                        for sid, seg in zip(seg_order, req.segments)
                    },
                }

                # Persist the timing strategy + (for Mode B) the per-segment stretch
                # plan so dub_export can build the matching video pipeline at mux
                # time. Plans are keyed by language code because each language gets
                # its own dub track with its own natural-rate audio layout.
                job["language"] = req.language
                job["language_code"] = lang_code
                job["timing_strategy"] = strategy
                # Keep job segments in lock-step with what was just rendered so
                # subtitle export / burn-in use the translated text (#309).
                _sync_job_segments(job, req)
                if strategy == "stretch_video":
                    stretch_plans = job.setdefault("video_stretch_plans", {})
                    stretch_plans[lang_code] = {
                        "plan": video_stretch_plan,
                        "total_duration": round(track_dur, 4),
                        "orig_duration": round(orig_total_dur, 4),
                    }
                elif strategy == "smart_fit" and fit_plan is not None:
                    # video_stretch_plans stays untouched — smart_fit persists its
                    # own keyspace so a job can carry both without clobbering.
                    _fit_params_payload = {
                        "timing_strategy": strategy,
                        "max_audio_only_rate": fit_params.max_audio_only_rate,
                        "audio_rate_cap": fit_params.audio_rate_cap,
                        "video_slow_cap": fit_params.video_slow_cap,
                        "gap_guard_s": fit_params.gap_guard_s,
                        "allow_video_retime": fit_params.allow_video_retime,
                        "min_audio_rate": fit_params.min_audio_rate,
                    }
                    fit_fp = fit_fingerprint(_fit_params_payload)
                    job.setdefault("fit_plans", {})[lang_code] = {
                        # Same dict shape _build_video_stretch_filter_graph consumes.
                        "plan": fit_plan.video_plan,
                        # Cue times from actual stretched sample positions — for
                        # subtitle export on the fitted timeline.
                        "fitted_segments": fitted_cues,
                        "total_duration": round(track_dur, 4),
                        "orig_duration": round(orig_total_dur, 4),
                        "params": _fit_params_payload,
                        "fit_fp": fit_fp,
                    }
                    job["dubbed_tracks"][lang_code]["fit_fp"] = fit_fp
                # Every new cache preserves natural speech. Old slotted caches must
                # be regenerated once because their missing tails cannot be recovered.
                _kind = "natural"
                job.setdefault("seg_wav_kind_by_lang", {})[lang_code] = _kind
                job["seg_wav_kind"] = _kind
                job["seg_order"] = seg_order
                job.setdefault("seg_order_by_lang", {})[lang_code] = seg_order
                if strategy == "narration":
                    for row, status in zip(job["narration_scripts"][lang_code]["blocks"], fit_status):
                        row["fit_status"] = status
                _save_job(job_id, job)
        if blocked is not None:
            yield blocked
            return
        # Published: the shared cache now holds this speech, so the recovery
        # copies have nothing left to recover.
        if journal is not None:
            await _run_journal_io(journal.discard)
        if kept is not None:
            await _run_journal_io(kept.discard)

        _t_total = time.perf_counter() - _t_start
        logger.info(
            "bench[generate] total=%.2fs tts=%.2fs cache=%.2fs diskw=%.2fs mix=%.2fs save=%.2fs segs=%d%s",
            _t_total, _t_tts, _t_cache, _t_diskw, _t_mix, _t_save, total,
            f" regen={len(regen_only)}" if regen_only is not None else "",
        )

        summary = {"verification": review.summary()} if review else {}
        yield f"data: {json.dumps({'type': 'done', **summary, 'source_duration': orig_total_dur, 'segments_processed': total, 'language_code': lang_code, 'tracks': list(job['dubbed_tracks'].keys()), 'sync_scores': sync_scores, 'fit_status': fit_status, 'playback_cues': playback_cues, 'timing_strategy': strategy, 'seg_hashes': job.get('seg_hashes', {}), 'seg_num_step': job.get('seg_num_step', {})})}\n\n"

    if planning:
        rows = []
        # Read-only inspection uses scratch space outside the job and never
        # submits a synthesis task, publishes speech, or writes job metadata.
        with (
            voice_leases.VoiceFileLease() as lease,
            tempfile.TemporaryDirectory(prefix="dub-plan-") as scratch,
            _source_slice_scope() as source_slices,
        ):
            async with contextlib.aclosing(
                _render("plan_" + uuid.uuid4().hex, lease, scratch, source_slices)
            ) as events:
                async for event in events:
                    payload = json.loads(event[6:])
                    if payload.get("type") == "error":
                        raise HTTPException(status_code=409, detail=payload.get("error", "Could not inspect saved audio"))
                    if payload.get("type") == "plan_segment":
                        rows.append({"id": payload["segment_id"], "action": payload["action"]})
                        if payload.get("issue"):
                            issues.append({"code": payload["issue"], "segment": payload["segment"],
                                           "cue": payload["segment"] + 1, "segment_id": payload["segment_id"]})
        if source_segments_revision(job) != admitted_rev:
            raise HTTPException(status_code=409, detail=_SOURCE_CHANGED_MESSAGE)
        return {"total": len(req.segments), "synthesize": sum(row["action"] == "synthesize" for row in rows),
                "reuse": sum(row["action"] == "reuse" for row in rows),
                "silence": sum(row["action"] == "silence" for row in rows), "segments": rows,
                "forced": len(req.regen_only or []), "language_code": lang_code, "issues": issues}

    task_id = f"dub_{job_id}_{uuid.uuid4().hex}"
    await task_manager.add_task(task_id, "dub_generate", _stream, task_id)
    return {"task_id": task_id}


# ── Real-time segment preview ──────────────────────────────────────────
# Stream TTS for a single segment without the full pipeline overhead.
# The frontend calls this when the user edits a segment's text/instruct
# and wants to hear the result immediately.

from pydantic import BaseModel
from typing import Literal, Optional
from fastapi.responses import Response
import io


class SegmentPreviewRequest(BaseModel):
    # Existing previews need no segment ID. Exact source slicing uses it to
    # resolve this specific line's stored clip.
    segment_id: Optional[str] = None
    voice_match: Optional[Literal["source_slice"]] = None
    start: Optional[float] = None
    end: Optional[float] = None
    text: str
    language: str = "Auto"
    instruct: Optional[str] = None
    profile_id: Optional[str] = None
    speed: float = 1.0
    duration: Optional[float] = None


@router.post("/dub/preview-segment/{job_id}")
@consumer_generation
async def preview_segment(job_id: str, req: SegmentPreviewRequest):
    """Generate TTS for a single segment and return WAV bytes.

    This is the fast path for interactive editing — 8 diffusion steps,
    no disk write, no mix. The preview IS synthetic audio leaving the app,
    so it carries the same invisible provenance mark as every other
    producer (#1169 — "no watermark" here used to be an exemption).
    """
    job = _get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    # See the /dub/generate/{job_id} resolution above (issue #312 class) —
    # a segment preview resolves ref_audio from the same auto-clone /
    # voice-profile sources, so it needs the same cloning-capable gate.
    try:
        backend = await resolve_generation_backend(require_cloning=True)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    lang = req.language if req.language != "Auto" else None
    from services.pronunciation import prepare_speech_text
    spoken_text = await asyncio.to_thread(
        prepare_speech_text, req.text, lang,
        profile_id=None if req.voice_match == "source_slice" else req.profile_id,
        engine=backend,
    )

    if (
        req.voice_match != "source_slice" and spoken_text.strip()
        and await asyncio.to_thread(_deleted_voices, {req.profile_id})
    ):
        raise _voice_missing_refusal()

    own_ref = None

    def _gen():
        if not spoken_text.strip():
            # A deleted preview has no speech; one silent frame is a valid WAV.
            return torch.zeros((1, 1))
        ref_audio = None
        ref_text = None

        # Resolve profile / auto-clone
        pid = req.profile_id
        if own_ref is not None:
            ref_audio = own_ref["ref_audio"]
            ref_text = own_ref.get("ref_text")
            pid = None
        elif pid and pid.startswith("auto:"):
            key = pid[len("auto:"):]
            info = None
            if (
                req.segment_id is not None
                and _speaker_key_for_segment(job, req.segment_id) == key
            ):
                info = (job.get("segment_clones") or {}).get(str(req.segment_id))
            if info is None:
                info = resolve_consistent_ref(job, key)
            if info:
                ref_audio = info.get("ref_audio")
                ref_text = info.get("ref_text")
            pid = None
        elif pid and pid.startswith("auto-seg:"):
            info = (job.get("segment_clones") or {}).get(pid[len("auto-seg:"):])
            if _ref_within_limit(info):
                ref_audio = info.get("ref_audio")
                ref_text = info.get("ref_text")
            pid = None

        instruct_str = req.instruct
        if pid:
            with db_conn() as conn:
                row = conn.execute(
                    "SELECT * FROM voice_profiles WHERE id=?", (pid,)
                ).fetchone()
            if row is None:  # deleted while this waited for its turn
                raise _voice_missing_refusal()
            else:
                if row["is_locked"] and row["locked_audio_path"]:
                    ref_audio = contained_join(VOICES_DIR, row["locked_audio_path"])
                    ref_text = stored_reference_transcript(row)
                elif row["ref_audio_path"]:
                    ref_audio = contained_join(VOICES_DIR, row["ref_audio_path"])
                    ref_text = stored_reference_transcript(row)
                if not instruct_str and row["instruct"]:
                    instruct_str = row["instruct"]

        ref_audio = warn_if_ref_missing(
            ref_audio, job_id=job_id,
            seg_id=req.segment_id or "preview", where="dub preview",
        )
        # Apply the same normalization/dictionary/inline ordering as a full
        # render, with the preview's selected language and saved voice.
        audio_out = backend.generate(
            text=spoken_text,
            language=lang,
            ref_audio=ref_audio,
            ref_text=ref_text,
            instruct=instruct_str if instruct_str else None,
            duration=req.duration,
            num_step=8,  # fast preview
            guidance_scale=2.0,
            speed=req.speed,
            denoise=True,
            postprocess_output=True,
        )
        if not getattr(backend, "applies_own_mastering", False):
            audio_out = apply_mastering(audio_out, sample_rate=backend.sample_rate)
        audio_out = normalize_audio(audio_out, target_dBFS=-2.0)
        # Invisible provenance mark before the WAV encode (#1169); pref-gated,
        # never raises, and short-preview embedding runs in this same
        # GPU-pool job.
        return mark_synthetic(audio_out, backend.sample_rate,
                              context="dub_generate.preview_segment")

    # Bounded + pool-reset on hang so a wedged preview generate can't starve the
    # GPU pool and brick the backend (#730 class). Length-scaled budget (#1190).
    from services.model_manager import generate_timeout_s

    timeout = generate_timeout_s(spoken_text, engine=backend)
    if spoken_text.strip() and req.voice_match == "source_slice":
        with _SourceSliceInputs() as source_slices:
            own_ref = await source_slices.cut(
                job, req.segment_id, req.start, req.end, hold_prepared=True,
            )
            if own_ref is None:
                raise HTTPException(status_code=422, detail={
                    "code": "dub_source_slice_missing", "message": _SOURCE_SLICE_MISSING,
                })
            audio_tensor = await source_slices.run_guarded(
                _gen, what="Dub preview generate", timeout=timeout,
            )
    else:
        audio_tensor = await run_on_gpu_pool_guarded(
            _gen, what="Dub preview generate", timeout=timeout,
        )

    sr = backend.sample_rate
    buf = io.BytesIO()
    _safe_torchaudio_save(buf, audio_tensor, sr, format="wav")
    buf.seek(0)

    return Response(
        content=buf.read(),
        media_type="audio/wav",
        headers={
            "X-Audio-Duration": str(round(audio_tensor.shape[-1] / sr, 2)),
        },
    )
