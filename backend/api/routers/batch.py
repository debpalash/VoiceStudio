"""Batch dubbing queue — POST videos with settings, process sequentially.

This is a lightweight batch orchestrator. Each job is a dub project that
runs through the same ingest→transcribe→translate→generate pipeline as
a manual dub, but driven by the queue instead of the UI.

The queue runs in memory. Each job that has not finished also keeps a small
record beside its upload (``<job_id>.queued.json``), so a quit, crash or update
restart does not drop the rest of a long batch: the next backend start queues
those jobs again, in their original order, from their saved upload and
settings. A job that was mid-pipeline starts over (its partial outputs are
reset), since GPU work cannot be resumed mid-stage.

A job that ends swaps that record for ``<job_id>.ended.json``, so its result can
still be downloaded, retried or deleted after a restart. Deleting removes both.
"""
import os
import re
import json
import shutil
import tempfile
import uuid
import threading
import time
import asyncio
import logging
from collections import Counter
from typing import Optional, List

from fastapi import APIRouter, Depends, File, UploadFile, HTTPException, Form
from fastapi.responses import JSONResponse
from api.dependencies import consumer_generation, require_consumer_reads_admin_writes
from pydantic import BaseModel

from core.config import DATA_DIR
from core import failure, voice_leases
from core.logging_utils import log_safe
from core.scrub import scrub_text
from core.media_types import media_upload_suffix
from core.path_security import UnsafePath, contained_join, portable_filename, resolve_within
from core.durable_io import flush_dir, flush_fd
from core.file_cleanup import FileCleanupError, unlink_if_present
from services.inference_cancellation import InferenceCancelled
from services.left_untranslated import left_untranslated
from services.dub_batching import (
    BATCH_WIDTH_ENV,
    batch_timeout_s as _batch_timeout_s,
    native_batch_width as _native_batch_width,
)
from services.tts_backend import (
    active_backend_id, ensure_active_engine_licence, resolve_generation_backend,
    seed_engine_call,
)

router = APIRouter(dependencies=[Depends(require_consumer_reads_admin_writes)])
logger = logging.getLogger("omnivoice.batch")

# Compatibility values emitted by the established Tauri Batch picker. They
# are taxonomy tokens, not arbitrary prose, and are resolved server-side so
# native watch-folder uploads and both desktop clients use the same voice.
_BATCH_PRESET_INSTRUCT = {
    "narrator": "male, middle-aged, low pitch, british accent",
    "excited_child": "child, high pitch",
    "anxious_whisper": "young adult, whisper",
    "surprised_woman": "female, young adult, high pitch",
    "elderly_story": "male, elderly, very low pitch",
    "sichuan": "female, young adult, moderate pitch, \u56db\u5ddd\u8bdd",
}

# ── In-memory queue ─────────────────────────────────────────────────────

_queue: asyncio.Queue = None       # Lazily initialised
_worker_task: asyncio.Task = None  # Background consumer
_processing_job_ids: set[str] = set()
# Jobs whose retry is being admitted. Admission awaits (voice/ASR/provider
# preflight, output reset), so without a reservation two retries both pass the
# terminal-state check and double-queue the job, and a delete can remove the
# upload mid-admission (#2547).
_job_reservations: set[str] = set()
# Retry runs on the event loop, delete in the threadpool: the reserve step of
# both is atomic under this lock.
_reservation_lock = threading.Lock()
_jobs: dict = {}                   # job_id → status dict

# ── Durable queue records ───────────────────────────────────────────────

_RECORD_SUFFIX = ".queued.json"
_ENDED_SUFFIX = ".ended.json"
# Speech lost at the end of a line that is worth reporting. In real dubs the last
# word was still heard whole with 0.2 s missing, and lost with 0.8 s.
_CUT_SPEECH_S = 0.3
# Settings needed to run a job again; progress and results are rebuilt.
_RECORD_FIELDS = (
    "id", "filename", "video_path", "langs", "voice_id", "preserve_bg",
    "translation_provider", "created_at", "attempts", "crashes", "running",
)
# A video that crashes the engine would crash it again at every start. After this
# many crashes in a row while it was being dubbed, it waits for Retry instead.
_MAX_CRASHES = 2
_CRASHED = (
    "The engine crashed twice while dubbing this video, so it was not started again. "
    "Choose Retry to run it once more."
)
# What an ended job shows and needs for a download or a retry. The transcript
# and progress are not kept.
_ENDED_FIELDS = _RECORD_FIELDS + (
    "status", "started_at", "finished_at", "error", "docs_topic", "duration",
    "source_lang", "warnings", "flagged_lines", "setup_required",
)
# Server-generated ids (uuid4 prefix). Anything else in the folder is not ours.
_JOB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_TERMINAL = frozenset({"done", "failed", "cancelled"})


def _batch_root() -> str:
    return os.path.realpath(os.path.join(DATA_DIR, "batch"))


def _record_path(job_id: str, suffix: str = _RECORD_SUFFIX) -> Optional[str]:
    if not _JOB_ID_RE.match(job_id or ""):
        return None
    # Proven inside the batch folder, not only pattern-checked: the id reaches
    # here from requests and from file names found on disk at startup. A record
    # is never a link: following one would read, replace or delete its target
    # (inside the folder or out of it) instead of the record.
    root = _batch_root()
    name = f"{job_id}{suffix}"
    try:
        resolved = str(resolve_within(root, name))
    # resolve() raises RuntimeError on a link loop (Python 3.11) and OSError on
    # an unreadable entry: a record we cannot place is simply not ours.
    except (UnsafePath, RuntimeError, OSError):
        return None
    # A link resolves somewhere other than its own name, except a link to
    # itself, which newer Pythons leave unresolved: refuse both.
    if os.path.normcase(resolved) != os.path.normcase(os.path.join(root, name)) or os.path.islink(resolved):
        return None
    return resolved


# Saving, ending and retrying a job each touch two files; a cancel can arrive
# from another thread in between.
_record_lock = threading.RLock()


def _write_record(path: str, record: dict) -> bool:
    folder = os.path.dirname(path)
    tmp = None
    try:
        os.makedirs(folder, exist_ok=True)
        # A fresh, exclusively created temporary file: never a name that an
        # existing file or link could already hold.
        fd, tmp = tempfile.mkstemp(prefix=".record-", suffix=".tmp", dir=folder)
        # A file object, not os.write: that may store only part on a full disk and
        # still return normally.
        with os.fdopen(fd, "wb") as handle:
            handle.write(json.dumps(record).encode("utf-8"))
            handle.flush()
            flush_fd(handle.fileno())
        os.replace(tmp, path)
        tmp = None
        flush_dir(folder)
        return True
    except (OSError, TypeError, ValueError):  # a full disk, or a value JSON cannot hold
        logger.warning("Could not save the batch queue record for %s", log_safe(record.get("id")), exc_info=True)
        return False
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                logger.debug("Could not remove a temporary batch record", exc_info=True)


def _save_record(job: dict) -> bool:
    """Write the job's queue record atomically. Best-effort: never fails a job."""
    path = _record_path(job.get("id", ""))
    if path is None:
        return False
    record = {key: job.get(key) for key in _RECORD_FIELDS}
    # Only the upload's name: the record never holds a home path, and a data
    # folder moved elsewhere still finds its uploads.
    record["video_path"] = os.path.basename(job.get("video_path") or "")
    saved = _write_record(path, record)
    # A cancel that ran during the write already removed the record; the write
    # must not bring back work the user cancelled.
    if job.get("status") in _TERMINAL:
        _discard_record(job["id"])
    return saved


def _end_record(job: dict) -> None:
    """Swap the queue record of a job that ended for one that keeps its result.

    Best-effort, like the queue record. Written first: between the two steps
    both exist, and the ended record of the same attempt wins over running it again.
    """
    job_id = job.get("id", "")
    path = _record_path(job_id, _ENDED_SUFFIX)
    if path is None:
        return
    record = {key: job.get(key) for key in _ENDED_FIELDS}
    # Names only, like the queue record: no home path, and a moved data folder
    # still finds them. Error and warning text can quote paths.
    record["video_path"] = os.path.basename(job.get("video_path") or "")
    record["error"] = scrub_text(job["error"]) if job.get("error") else None
    record["warnings"] = [scrub_text(str(text)) for text in job.get("warnings") or []]
    record["outputs"] = {
        lang: os.path.basename(output) for lang, output in (job.get("outputs") or {}).items()
    }
    with _record_lock:
        if not _write_record(path, record) and job.get("status") == "done":
            # Renaming needs no space on a full disk. See _usable_ended.
            queued = _record_path(job_id)
            try:
                if queued is not None:
                    os.replace(queued, path)
            except OSError:
                logger.warning("Could not keep the batch result for %s", log_safe(job_id), exc_info=True)
        _discard_record(job_id)


def _requeue_record(job: dict) -> None:
    """Save a retried job as unfinished, unless it was cancelled meanwhile.

    When it cannot be saved (a full disk), the retry still runs and the previous
    outcome stays on disk, so a restart lists the job instead of losing it.
    """
    with _record_lock:
        if _save_record(job) and job.get("status") not in _TERMINAL:
            _discard_ended(job.get("id", ""))


def _discard_ended(job_id: str) -> None:
    path = _record_path(job_id, _ENDED_SUFFIX)
    if path is None:
        return
    try:
        unlink_if_present(path)
    except FileCleanupError:
        logger.warning("Could not remove the batch result record for %s", log_safe(job_id), exc_info=True)
        _write_record(path, {"id": job_id})  # unusable, so the next start drops it


def _discard_record(job_id: str) -> None:
    path = _record_path(job_id)
    if path is None:
        return
    try:
        unlink_if_present(path)
    except FileCleanupError:
        logger.warning("Could not remove the batch queue record for %s", log_safe(job_id), exc_info=True)
        # A record left behind would run the job again (and clear its results)
        # on the next start; mark it finished so restoring skips it.
        _write_record(path, {"id": job_id, "finished": True})


def _load_records(suffix: str = _RECORD_SUFFIX) -> list[dict]:
    """Saved jobs that can still be used, oldest first. Unusable records are removed."""
    ended = suffix == _ENDED_SUFFIX
    root = _batch_root()
    try:
        names = os.listdir(root)
    except OSError:
        return []
    records = []
    for name in names:
        if not name.endswith(suffix):
            continue
        job_id = name[: -len(suffix)]
        if not _JOB_ID_RE.match(job_id):
            continue
        path = _record_path(job_id, suffix)
        if path is None:
            # Not a record we wrote (a link, or a link loop): never follow it,
            # and remove the link itself so it can't come back every start.
            entry = os.path.join(root, name)
            if os.path.islink(entry):
                try:
                    os.unlink(entry)
                except OSError:
                    logger.warning("Could not remove a linked batch record", exc_info=True)
            continue
        try:
            with open(path, encoding="utf-8") as handle:
                record = json.load(handle)
        except (OSError, ValueError):
            record = None
        try:
            record = (_usable_ended if ended else _usable_record)(record, job_id, root)
        except (TypeError, ValueError, OverflowError):  # a wrong kind of value, or one too large
            record = None
        if record is None:
            (_discard_ended if ended else _discard_record)(job_id)
            continue
        records.append(record)
    records.sort(key=lambda r: r["created_at"])
    return records


def _crashes_so_far(record: dict) -> int:
    """Runs in a row that died while this job was being dubbed."""
    count = record.get("crashes")
    count = count if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 0
    if record.get("running") is not True:
        return count  # it was only waiting in the queue
    from core.run_sentinel import previous_run_crashed

    return count + 1 if previous_run_crashed() else 0  # quitting is not a crash


def _usable_ended(record, job_id: str, root: str) -> Optional[dict]:
    """The ended job to list again, or None when nothing of it is left to use."""
    if not isinstance(record, dict):
        return None
    outputs = record.pop("outputs", None)
    if "status" not in record and isinstance(record.get("langs"), list):
        # The queue record of a finished job, renamed because the disk was full.
        record["status"] = "done"
        outputs = {lang: f"output_{lang}.mp4" for lang in record["langs"]}
    if record.get("status") not in _TERMINAL:
        return None
    folder = os.path.join(root, job_id)
    found = {}
    if isinstance(outputs, dict) and not os.path.islink(folder):
        for lang, name in outputs.items():
            if not isinstance(name, str) or not name:
                continue
            path = os.path.realpath(os.path.join(folder, os.path.basename(name)))
            if os.path.dirname(path) == folder and os.path.isfile(path):
                found[lang] = path
    job = _usable_record(record, job_id, root)
    if job is None and found:
        # The upload is only needed for a retry; the results are what matters.
        job = _usable_record(record, job_id, root, need_upload=False)
    if job is None or (job["status"] == "done" and not found):
        return None
    for key in ("started_at", "finished_at", "duration"):
        if job.get(key) is not None and not _is_number(job[key]):
            job[key] = None
    for key, kind in (("error", str), ("docs_topic", str), ("source_lang", str),
                      ("warnings", list), ("flagged_lines", list), ("setup_required", dict)):
        if not isinstance(job.get(key), kind):
            job.pop(key, None)
    if "flagged_lines" in job:
        job["flagged_lines"] = [line for line in job["flagged_lines"] if _is_flagged_line(line)]
    return {**job, "error": job.get("error"), "outputs": found, "progress": None}


class _TranslationFailed(RuntimeError):
    """How many lines a translator failed on, and the most common cause.

    Everyone who can see the queue reads this, and it is logged and stored, so it
    never holds the translator's own message, which can quote the text.
    """

    def __init__(self, provider: str, causes: list[str], returned: int, total: int):
        self.topic = ""
        if not causes:
            super().__init__(f"{provider} translation failed: it returned {returned} of {total} lines")
            return
        from core.public_errors import translation_cause_detail

        cause = Counter(causes).most_common(1)[0][0]
        self.topic = cause if cause.isupper() else ""
        super().__init__(f"{provider} translation failed for {len(causes)} of {total} lines. "
                         f"{translation_cause_detail(cause)}")


def _flag_line(job: dict, kind: str, segment: int, total: int, lang: str, detail: str) -> None:
    """Report one line of a finished track: as fields, which the app puts into
    the user's language, and as a sentence for the API and "More info"."""
    job.setdefault("flagged_lines", []).append(
        {"kind": kind, "segment": segment, "total": total, "lang": lang})
    job.setdefault("warnings", []).append(f"Segment {segment} of the {lang} track {detail}")


def _is_flagged_line(line) -> bool:
    return (
        isinstance(line, dict)
        and line.get("kind") in ("silent", "untranslated", "cut")
        and _is_number(line.get("segment"))
        and _is_number(line.get("total"))
        and isinstance(line.get("lang"), str)
    )


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _usable_record(record, job_id: str, root: str, need_upload: bool = True) -> Optional[dict]:
    """The record with checked, normalised fields, or None to drop only it."""
    if not isinstance(record, dict) or record.get("id") != job_id or record.get("finished"):
        return None
    langs = record.get("langs")
    if not isinstance(langs, list) or not langs or not all(isinstance(x, str) and x for x in langs):
        return None
    name = record.get("video_path")
    # Windows resolves a name with a NUL in it instead of refusing it.
    if not isinstance(name, str) or not name or "\0" in name:
        return None
    # The upload is found by name in the current batch folder (older records
    # held a full path), confined there and owned by this job.
    video = os.path.realpath(os.path.join(root, os.path.basename(name)))
    if (
        os.path.dirname(video) != root
        or not os.path.basename(video).startswith(job_id)
        or (need_upload and not os.path.isfile(video))
    ):
        return None
    created_at = record.get("created_at")
    attempts = record.get("attempts", 1)
    if not _is_number(created_at) or not isinstance(attempts, int) or isinstance(attempts, bool)             or attempts < 1:
        return None
    for key in ("filename", "voice_id", "translation_provider"):
        if record.get(key) is not None and not isinstance(record[key], str):
            return None
    return {**record, "video_path": video, "created_at": float(created_at)}


async def restore_interrupted_jobs() -> int:
    """Queue again every job the previous backend did not finish. Returns the count.

    Jobs that had ended are listed again as they were, without running.
    """
    ended = await asyncio.to_thread(_load_records, _ENDED_SUFFIX)
    records = await asyncio.to_thread(_load_records)
    # Both exist when the backend stopped between the two steps of ending a job
    # or of retrying it. Only a retry has a later attempt than the ended record.
    attempts = {record["id"]: record.get("attempts", 1) for record in records}
    for job in ended:
        job_id = job["id"]
        if job_id in _jobs:
            continue
        if attempts.get(job_id, 0) > job.get("attempts", 1):
            await asyncio.to_thread(_discard_ended, job_id)
            continue
        _jobs[job_id] = job
        await asyncio.to_thread(_discard_record, job_id)
    restored = 0
    for record in records:
        job_id = record["id"]
        if job_id in _jobs:
            continue
        output_dir = os.path.join(_batch_root(), job_id)
        try:
            if os.path.isdir(output_dir):
                await asyncio.to_thread(shutil.rmtree, output_dir)
        except OSError:
            logger.warning("Could not reset batch outputs for %s; it will overwrite them", log_safe(job_id))
        _jobs[job_id] = {
            "id": job_id,
            "status": "queued",
            "filename": record.get("filename") or os.path.basename(record["video_path"]),
            "video_path": record["video_path"],
            "langs": [str(lang) for lang in record["langs"]],
            "voice_id": record.get("voice_id"),
            "preserve_bg": bool(record.get("preserve_bg", True)),
            "translation_provider": record.get("translation_provider") or "argos",
            "created_at": record["created_at"],
            "attempts": record.get("attempts", 1),
            "started_at": None,
            "finished_at": None,
            "error": None,
            "progress": None,
            "restored": True,
            "crashes": _crashes_so_far(record),
        }
        job = _jobs[job_id]
        if job["crashes"] >= _MAX_CRASHES:
            job.update(status="failed", error=_CRASHED, finished_at=time.time())
            await asyncio.to_thread(_end_record, job)
            logger.error("Batch job %s was not started again: %d crashes in a row", log_safe(job_id), job["crashes"])
            continue
        await asyncio.to_thread(_save_record, job)
        _ensure_queue()
        await _queue.put(job_id)
        restored += 1
    if restored:
        logger.info("Batch: queued %d job(s) the previous run did not finish.", restored)
    return restored

from core import activity as _activity  # noqa: E402

_activity.register_probe("batch", lambda: any(
    job.get("status") not in {"done", "failed", "cancelled"} for job in list(_jobs.values())))


class BatchJobStatus(BaseModel):
    id: str
    status: str  # "queued" | "running" | "done" | "failed" | "cancelled"
    filename: str
    langs: List[str]
    voice_id: Optional[str] = None
    preserve_bg: bool = True
    translation_provider: Optional[str] = None
    created_at: float
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    error: Optional[str] = None
    docs_topic: Optional[str] = None
    progress: Optional[dict] = None
    attempts: int = 1
    retry_ready: bool = True
    setup_required: Optional[dict] = None
    #: Queued again after the backend restarted before the job finished.
    restored: bool = False


def _ensure_queue():
    """Lazy-init the asyncio queue + worker on first use."""
    global _queue, _worker_task
    if _queue is None:
        _queue = asyncio.Queue()
        _worker_task = asyncio.ensure_future(_worker())


async def _worker():
    """Process jobs one at a time from the queue."""
    while True:
        job_id = await _queue.get()
        job = _jobs.get(job_id)
        if not job or job["status"] == "cancelled":
            # A record a racing save left behind must not run it next start.
            _discard_record(job_id)
            _queue.task_done()
            continue

        job["status"] = "running"
        job["started_at"] = time.time()
        _processing_job_ids.add(job_id)
        job["running"] = True
        await asyncio.to_thread(_save_record, job)
        logger.info("Batch job %s starting: %s", job_id, job["filename"])
        from core import diagnostic_reports
        diagnostic_epoch = diagnostic_reports.observe_grant()
        shutting_down = False

        # Each new job owns its grant independently of the request that
        # created this long-lived worker. Delayed failures keep that owner.
        with diagnostic_reports.grant_scope(diagnostic_epoch):
            try:
                await _run_batch_pipeline(job_id, job)
                if job["status"] == "running":
                    job["status"] = "done"
                    job["finished_at"] = time.time()
                    logger.info(
                        "Batch job %s completed in %.1fs",
                        job_id, job["finished_at"] - job["started_at"],
                    )
                elif job["status"] == "failed":
                    job["finished_at"] = time.time()
            except asyncio.CancelledError:
                # Task cancellation always means SHUTDOWN: the job-level cancel
                # endpoint only flips job["status"] — nothing ever cancels this
                # task to abort a single job. Swallowing the CancelledError here
                # made the worker unkillable (the while-loop re-entered
                # _queue.get() and event-loop teardown hung forever in
                # _cancel_all_tasks waiting on a task that never finishes). Mark
                # the in-flight job, then let the cancellation propagate.
                job["status"] = "cancelled"
                job["finished_at"] = time.time()
                # The backend is stopping, not the user: keep the queue record
                # so the next start runs this job again.
                shutting_down = True
                raise
            except Exception as e:
                if job["status"] == "cancelled":
                    continue
                if diagnostic_epoch is not None:
                    diagnostic_reports.capture_failure("batch", error=e, expected_epoch=diagnostic_epoch)
                job["status"] = "failed"
                # plan-04 (#131): guaranteed non-empty, structured reason.
                failed = failure.build_failure(e, stage="batch", include_diagnostic=False)
                job["error"] = failed["reason"]
                # Lets the client show its localized message for a known class
                # (e.g. NO_AUDIO_TRACK) while `error` keeps the English reason.
                # A batch reads local files, so a dropped connection was never a
                # video download, whatever its wording.
                topic = e.topic if isinstance(e, _TranslationFailed) else failed["docs_topic"]
                job["docs_topic"] = topic if topic and topic != "VIDEO_DOWNLOAD_NETWORK" else None
                from services.model_acceptance import ModelLicenceNotAccepted
                if isinstance(e, ModelLicenceNotAccepted):
                    # Typed, like argos_packs: the client offers acceptance (#2689).
                    job["setup_required"] = {"kind": e.detail()["code"], **e.detail()}
                job["finished_at"] = time.time()
                logger.error("Batch job %s failed: %s", job_id, e, exc_info=True)
            finally:
                # Before the job can be deleted, or the record would outlive it.
                if not shutting_down and job["status"] in ("done", "failed", "cancelled"):
                    _end_record(job)
                _processing_job_ids.discard(job_id)
                if job["status"] == "cancelled":
                    job["retry_ready"] = True
                _queue.task_done()


_BUSY_BACKOFF_S = (0.5, 1.0, 2.0, 4.0)


async def _await_free_engine(job, call, *, budget_s):
    """Batch binding of the shared busy-wait: stops when the job is cancelled."""
    from services.model_manager import await_free_engine

    return await await_free_engine(
        call, budget_s=budget_s, backoff=_BUSY_BACKOFF_S, what="Batch engine",
        is_cancelled=lambda: job["status"] == "cancelled",
    )


def _set_progress(job, stage, percent=0, **extra):
    """Update a job's progress dict."""
    job["progress"] = {"stage": stage, "percent": percent, **extra}


#: Override for the native dub batch width. Set to 1 to disable batching.

#: Hard ceiling on the override — a batch this wide is already amortizing
#: almost all of the per-call setup, and beyond it the failure mode is an OOM
#: that costs more than the saving.

# Bound each allocation while persisting multipart uploads. Video inputs can
# be many gigabytes; `await UploadFile.read()` with no size used to mirror the
# entire file in process memory before writing it back out.
_UPLOAD_CHUNK_BYTES = 1024 * 1024

async def _resolve_batch_execution(voice: dict):
    """Resolve the local TTS backend for a batch job."""
    ensure_active_engine_licence()
    from services.omnivoice_runner import effective_engine_id

    engine_id = effective_engine_id(active_backend_id())
    backend = await resolve_generation_backend(
        require_cloning=voice["requires_cloning"],
        cloning_purpose="this batch job's pinned voice",
    )
    return engine_id, backend

async def _save_upload(upload: UploadFile, destination: str) -> None:
    try:
        with open(destination, "wb") as output:
            while chunk := await upload.read(_UPLOAD_CHUNK_BYTES):
                output.write(chunk)
    except BaseException:
        try:
            unlink_if_present(destination)
        except FileCleanupError:
            logger.warning("Could not remove incomplete batch upload", exc_info=True)
        raise


def _batch_voice(voice_id: str | None) -> dict:
    """Resolve one queue-wide voice into concrete generation inputs.

    Clone profiles contribute their reference; designed profiles contribute
    their healed instruction and seed. Legacy ``preset:`` selections become
    the same instruction used by Dubbing instead of falling through to the
    engine default.
    """
    resolved = {
        "ref_audio": None,
        "ref_text": None,
        "instruct": "",
        "seed": None,
        "requires_cloning": False,
    }
    if not voice_id:
        return resolved
    if voice_id.startswith("preset:"):
        preset_id = voice_id.removeprefix("preset:")
        instruct = _BATCH_PRESET_INSTRUCT.get(preset_id)
        if instruct is None:
            raise ValueError("That built-in voice preset no longer exists")
        from omnivoice.utils.voice_design import sanitize_instruct

        resolved["instruct"] = sanitize_instruct(instruct)
        return resolved

    from core.config import VOICES_DIR
    from core.db import db_conn

    with db_conn() as conn:
        row = conn.execute(
            "SELECT * FROM voice_profiles WHERE id=?",
            (voice_id,),
        ).fetchone()
    if row is None:
        raise ValueError("That saved voice no longer exists")

    if row["kind"] == "design":
        from omnivoice.utils.voice_design import heal_design_instruct

        resolved["instruct"] = heal_design_instruct(row["instruct"], row["vd_states"])
        resolved["seed"] = int(row["seed"]) if row["seed"] is not None else None
        return resolved

    relative = row["locked_audio_path"] if row["is_locked"] else row["ref_audio_path"]
    if not relative:
        raise ValueError("That saved voice has no reference audio")
    ref_audio = contained_join(VOICES_DIR, relative)
    if not ref_audio or not os.path.isfile(ref_audio):
        raise ValueError("That saved voice's reference audio is missing")
    resolved.update({
        "ref_audio": ref_audio,
        "ref_text": row["ref_text"],
        "requires_cloning": True,
    })
    return resolved


async def _run_batch_pipeline(job_id: str, job: dict):
    """Full batch dub pipeline: extract → transcribe → translate → generate → mix → export."""
    # The queue-wide voice is resolved once and its reference re-read for every
    # segment, so hold it until the job ends: the retired-voice sweep must not
    # delete a take this job still uses (#2535).
    with voice_leases.VoiceFileLease() as lease:
        await _run_batch_pipeline_leased(job_id, job, lease)


async def _run_batch_pipeline_leased(job_id: str, job: dict, lease: voice_leases.VoiceFileLease):
    import subprocess

    loop = asyncio.get_running_loop()
    video_path = job["video_path"]
    langs = job["langs"]
    batch_dir = os.path.join(DATA_DIR, "batch", job_id)
    os.makedirs(batch_dir, exist_ok=True)

    # ── 1. Extract audio ──────────────────────────────────────────────
    _set_progress(job, "extract", 0)
    audio_path = os.path.join(batch_dir, "audio.wav")

    from services.ffmpeg_utils import (
        bed_mix_filter,
        find_ffmpeg,
        local_inputs_only,
        raise_for_audio_extract_failure,
        require_audio_stream,
        validate_media_source,
    )
    ffmpeg = find_ffmpeg()

    def _extract():
        validate_media_source(video_path)
        # A video with no audio stream has nothing to dub: say so rather than
        # fail with ffmpeg's bare "returned non-zero exit status 234".
        require_audio_stream(video_path)
        try:
            subprocess.run(
                local_inputs_only([ffmpeg, "-y", "-i", video_path,
                 "-vn", "-acodec", "pcm_s16le", "-ar", "22050", "-ac", "1",
                 audio_path]),
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                timeout=300, check=True,
            )
        except subprocess.CalledProcessError as e:
            raise_for_audio_extract_failure(e.stderr or b"", video_path)
            raise
        # Get duration
        result = subprocess.run(
            local_inputs_only([ffmpeg, "-i", audio_path]),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=30,
        )
        import re
        match = re.search(r"Duration: (\d+):(\d+):(\d+)\.(\d+)", result.stderr.decode("utf-8", errors="replace"))
        if match:
            h, m, s, cs = match.groups()
            return int(h) * 3600 + int(m) * 60 + int(s) + int(cs) / 100
        return 0.0

    duration = await loop.run_in_executor(None, _extract)
    job["duration"] = duration
    _set_progress(job, "extract", 100)

    if job["status"] == "cancelled":
        return

    # ── 2. Transcribe ─────────────────────────────────────────────────
    _set_progress(job, "transcribe", 0)

    from services.asr_backend import load_active_asr_backend
    from services.model_manager import GpuPoolBusyError, _gpu_pool, run_on_gpu_pool_guarded
    from services.segmentation import (
        segment_transcript, assign_speakers_heuristic,
    )

    def _transcribe():
        # Enqueue checked the speech model, but it may have been removed since
        # (or while the app was closed, for a restored job). Loading it now
        # would download the weights without the user asking.
        from services.asr_backend import asr_model_missing_detail, asr_model_missing_error
        missing = asr_model_missing_error()
        if missing is not None:
            raise RuntimeError(asr_model_missing_detail(missing))
        # `load_*`, not `get_*`: the plain selector returns engines whose
        # shallow probe passed but whose deep import chain is broken, failing
        # the whole batch job at `.transcribe()` instead of degrading (#1185).
        backend = load_active_asr_backend()
        result = backend.transcribe(audio_path, word_timestamps=True)
        detected_lang = result.get("language")
        segments = segment_transcript(result, duration=duration)
        segments = assign_speakers_heuristic(segments)
        for i, s in enumerate(segments):
            s["id"] = f"s{i:05x}"
            s.setdefault("text_original", s.get("text", ""))
        try:
            backend.unload()
        except Exception:
            pass
        return segments, detected_lang

    # Bound the request (#730); an unkillable native transcribe keeps its worker
    # accounted for until it exits, so a retry cannot overlap it (#1669).
    from services.asr_backend import run_transcribe_guarded
    from core import diagnostic_reports
    diagnostic_epoch = diagnostic_reports.inherited_grant()
    segments, source_lang = await diagnostic_reports.await_owned(run_transcribe_guarded(
        _gpu_pool, _transcribe, what="Batch", duration_s=duration,
    ), diagnostic_epoch)
    from services.dub_language import detected_source_language
    source_lang = detected_source_language(source_lang)
    job["segments"] = segments
    job["source_lang"] = source_lang
    _set_progress(job, "transcribe", 100, segments_count=len(segments))

    if job["status"] == "cancelled":
        return
    if not segments:
        if diagnostic_epoch is not None:
            diagnostic_reports.capture_failure("transcription", expected_epoch=diagnostic_epoch)
        job["error"] = "Transcription produced no segments"
        job["status"] = "failed"
        return

    if not source_lang:
        # Never guess English: translating from the wrong language produces a
        # confident, wrong dub. Fail with a typed, actionable class instead.
        raise failure.SourceLanguageRequiredError()

    # ── Engine resolution (issue #312 class) ────────────────────────────
    # Batch used to hardcode VoiceStudio regardless of the engine selected in
    # Model Catalogue. Clone profiles require a cloning-capable engine; presets
    # and designed voices use instruction mode. Resolve once for the whole job.
    # below shares the same active engine); an uncaught ValueError here
    # propagates to _worker()'s existing except-Exception handling, which
    # already records a structured job failure via core.failure.build_failure.
    voice = _batch_voice(job.get("voice_id"))
    lease.hold(voice.get("ref_audio"))
    engine_id, backend = await _resolve_batch_execution(voice)
    from services.pronunciation import speech_text_preparer

    prepare_text = await asyncio.to_thread(speech_text_preparer, engine=backend or engine_id)
    sr = backend.sample_rate if backend is not None else 0
    from services.performance_profiles import tts_defaults
    _profile_defaults = tts_defaults(engine_id)
    _batch_num_step = _profile_defaults.get("num_step", 16)
    _batch_postprocess = _profile_defaults.get("postprocess_output", True)
    # ── 3. Translate + Generate per language ───────────────────────────
    total_langs = len(langs)
    outputs = {}

    for lang_idx, target_lang in enumerate(langs):
        if job["status"] == "cancelled":
            return

        # ── 3a. Translate ─────────────────────────────────────────────
        _set_progress(
            job, "translate",
            percent=int((lang_idx / total_langs) * 100),
            current_lang=target_lang,
        )

        translated_segments = list(segments)  # copy
        if target_lang != source_lang:
            # Use the same provider dispatch as interactive Dubbing. The old
            # batch-only implementation hardcoded Google and silently kept the
            # source text on failure, which could make an English track labelled
            # "es" while also sending text online despite an offline selection.
            from api.routers.dub_translate import dub_translate
            from schemas.requests import TranslateRequest

            from core import prefs

            provider = job.get("translation_provider") or prefs.get("translation_backend", "argos")
            translation = await dub_translate(TranslateRequest(
                segments=[
                    {
                        "id": str(segment["id"]),
                        "text": segment.get("text", ""),
                        "start": segment.get("start"),
                        "end": segment.get("end"),
                    }
                    for segment in segments
                ],
                source_lang=source_lang,
                target_lang=target_lang,
                provider=provider,
                quality="fast",
            ))
            if isinstance(translation, JSONResponse):
                try:
                    payload = json.loads(translation.body)
                    detail = payload.get("error") or payload.get("detail")
                    if payload.get("code") == "argos_pack_missing":
                        job["setup_required"] = {
                            "kind": "argos_packs",
                            "source_lang": source_lang,
                            "target_langs": [
                                pair["target_lang"]
                                for pair in payload.get("pairs", [])
                                if isinstance(pair, dict) and pair.get("target_lang")
                            ],
                        }
                except Exception:  # noqa: BLE001 — retain the stable fallback
                    detail = None
                raise RuntimeError(
                    detail or f"{provider} could not translate this batch"
                )
            rows = {
                str(row.get("id")): row
                for row in translation.get("translated", [])
                if isinstance(row, dict)
            }
            failed = [row for row in rows.values() if row.get("error")]
            if failed or len(rows) != len(segments):
                raise _TranslationFailed(
                    provider, [row.get("error_cause") or "error" for row in failed],
                    len(rows), len(segments))
            translated_segments = [
                {**segment, "text": rows[str(segment["id"])]["text"]}
                for segment in segments
            ]
            for i, (segment, spoken) in enumerate(zip(segments, translated_segments)):
                if left_untranslated(segment.get("text") or "", spoken["text"] or "",
                                     source_lang, target_lang):
                    _flag_line(job, "untranslated", i + 1, len(segments), target_lang,
                               "may not be translated: it still contains the original words")

        if job["status"] == "cancelled":
            return

        # ── 3b. Generate TTS ──────────────────────────────────────────
        _set_progress(
            job, "generate",
            percent=int((lang_idx / total_langs) * 100),
            current_lang=target_lang,
            current_segment=0,
            total_segments=len(translated_segments),
        )

        from services.audio_dsp import apply_mastering, normalize_audio, speech_end_sample
        from services.audio_io import atomic_save_wav
        import torch

        # One prepared string per row, shared by native batches, fallbacks and
        # their timeout budgets. Never apply saved respellings to it again.
        spoken_texts = await asyncio.to_thread(lambda: [
            prepare_text(segment.get("text", "").strip(), target_lang,
                         profile_id=job.get("voice_id"))
            for segment in translated_segments
        ])
        sr = sr or 24_000
        total_samples = int(duration * sr)
        full_audio = torch.zeros(1, total_samples)
        total_segs = len(translated_segments)

        # Native engines can amortize encoder/decoder setup across a small
        # batch. Keep the adapter seam optional: engines without a real batch
        # implementation inherit TTSBackend.generate_batch(), which preserves
        # the established one-segment behavior below.
        from services.tts_backend import TTSBackend
        batched_audio: dict[int, torch.Tensor] = {}
        has_native_batch = (
            backend is not None
            and type(backend).generate_batch is not TTSBackend.generate_batch
        )
        if has_native_batch:
            batch_ref_audio = voice["ref_audio"]
            batch_ref_text = voice["ref_text"]

            batch_width = _native_batch_width(backend)

            async def _prefetch_batch(first_index: int) -> None:
                """Render the batch beginning at ``first_index`` into
                ``batched_audio``.

                Rendered on demand rather than prerendering the whole track:
                the tensors are popped as they are placed, so peak host memory
                is one batch instead of every segment of the language — and
                the progress bar tracks placement instead of running to the
                end and restarting at segment 1.
                """
                if job["status"] == "cancelled":
                    return
                batch_rows = []
                index = first_index
                while index < total_segs and len(batch_rows) < batch_width:
                    seg = translated_segments[index]
                    if (seg.get("end", 0) - seg.get("start", 0) > 0.05
                            and spoken_texts[index].strip()):
                        batch_rows.append((index, seg))
                    index += 1
                if len(batch_rows) < 2:
                    return  # nothing to amortize — the per-segment path is equal
                batch_indices = [index for index, _ in batch_rows]
                batch_texts = [spoken_texts[index] for index in batch_indices]
                batch_durations = [
                    row.get("end", 0) - row.get("start", 0)
                    for _, row in batch_rows
                ]

                def _render_native_batch():
                    # Same seeding as the per-segment path: re-seeds torch and
                    # forwards the seed to engines that take one (MLX), so a
                    # designed speaker stays fixed across batches (#3730).
                    seed_kw = seed_engine_call(voice["seed"], backend)
                    if getattr(backend, "id", None) != "omnivoice-mlx":
                        seed_kw = {}  # torch is seeded above; others unchanged
                    generated = backend.generate_batch(
                        batch_texts,
                        language=target_lang,
                        ref_audio=batch_ref_audio,
                        ref_text=batch_ref_text,
                        instruct=voice["instruct"] or None,
                        duration=batch_durations,
                        num_step=_batch_num_step,
                        guidance_scale=2.0,
                        speed=1.0,
                        denoise=True,
                        postprocess_output=_batch_postprocess,
                        **seed_kw,
                    )
                    if len(generated) != len(batch_indices):
                        raise RuntimeError(
                            f"native batch returned {len(generated)} outputs for "
                            f"{len(batch_indices)} segments"
                        )
                    rendered = []
                    for audio_out in generated:
                        if not getattr(backend, "applies_own_mastering", False):
                            audio_out = apply_mastering(audio_out, sample_rate=sr)
                        rendered.append(normalize_audio(audio_out, target_dBFS=-2.0))
                    return rendered

                try:
                    rendered = await run_on_gpu_pool_guarded(
                        _render_native_batch,
                        what="Batch generate",
                        timeout=_batch_timeout_s(batch_texts, backend),
                    )
                    batched_audio.update(zip(batch_indices, rendered))
                except GpuPoolBusyError:
                    # A stream holds the engine: render these segments one by
                    # one below, where the busy wait + retry applies.
                    logger.info("Native TTS batch deferred: engine busy")
                except TimeoutError:
                    # Do not immediately queue the same expensive work again:
                    # the timed-out pool task may still be holding the device.
                    raise
                except Exception as e:
                    logger.warning(
                        "Native TTS batch failed for segments %s-%s; falling back per segment: %s",
                        batch_indices[0] + 1,
                        batch_indices[-1] + 1,
                        e,
                    )

        for i, seg in enumerate(translated_segments):
            if job["status"] == "cancelled":
                return

            _set_progress(
                job, "generate",
                percent=int(((lang_idx + (i / total_segs)) / total_langs) * 100),
                current_lang=target_lang,
                current_segment=i + 1,
                total_segments=total_segs,
            )

            seg_start = seg.get("start", 0)
            seg_end = seg.get("end", 0)
            seg_duration = seg_end - seg_start
            seg_text = spoken_texts[i]

            if seg_duration <= 0.05 or not seg_text.strip():
                continue

            def _gen(text=seg_text, lang=target_lang, dur=seg_duration):
                try:
                    if backend is None:
                        raise RuntimeError("the local TTS fallback was not prepared")
                    # The voice's seed, as on the native batch path: one
                    # designed speaker across every segment (#3730).
                    audio_out = backend.generate(
                        text=text, language=lang,
                        ref_audio=voice["ref_audio"], ref_text=voice["ref_text"],
                        instruct=voice["instruct"] or None,
                        duration=dur, num_step=_batch_num_step,
                        guidance_scale=2.0, speed=1.0,
                        denoise=True, postprocess_output=_batch_postprocess,
                        **seed_engine_call(voice["seed"], backend),
                    )
                    if not getattr(backend, "applies_own_mastering", False):
                        audio_out = apply_mastering(audio_out, sample_rate=sr)
                    return normalize_audio(audio_out, target_dBFS=-2.0)
                except TimeoutError:
                    # Let the pipeline fail the job rather than export silence
                    # when a stream is temporarily using the engine.
                    raise
                except InferenceCancelled:
                    raise  # stopped on request: not a failed line, and not silence
                except Exception as e:
                    logger.warning("TTS failed for seg %d (lang=%s): %s", i, lang, e)
                    # #1190: the silence still stands in for the segment (one
                    # bad line shouldn't bin an otherwise good dub), but it is
                    # no longer INVISIBLE — the job carries a warning the UI /
                    # API consumer can see instead of shipping a
                    # finished-looking track with unexplained silence.
                    _flag_line(job, "silent", i + 1, total_segs, lang,
                               f"failed to synthesize and was left silent: {e}")
                    return torch.zeros(1, int(dur * sr))

            try:
                # Bounded + pool-reset on hang so a wedged batch segment can't
                # starve the GPU pool and brick the backend (#730 class).
                # Budget is the shared length-scaled one (#1190): a long segment
                # on CPU-class hardware no longer dies on the flat 300s.
                from services.model_manager import generate_timeout_s
                if has_native_batch and i not in batched_audio:
                    await _prefetch_batch(i)
                if i in batched_audio:
                    audio_tensor = batched_audio.pop(i)
                else:
                    seg_budget = generate_timeout_s(seg_text, engine=backend)
                    audio_tensor = await _await_free_engine(
                        job,
                        lambda: run_on_gpu_pool_guarded(
                            _gen, what="Batch generate", timeout=seg_budget,
                        ),
                        budget_s=seg_budget,
                    )
                # Fit to slot
                target_samples_seg = int(seg_duration * sr)
                current_samples = audio_tensor.shape[-1]
                if target_samples_seg > current_samples:
                    audio_tensor = torch.nn.functional.pad(
                        audio_tensor, (0, target_samples_seg - current_samples)
                    )
                elif current_samples > target_samples_seg:
                    lost_s = (speech_end_sample(audio_tensor) - target_samples_seg) / sr
                    if lost_s >= _CUT_SPEECH_S:
                        _flag_line(job, "cut", i + 1, total_segs, target_lang,
                                   f"is longer than its place in the video: the last {lost_s:.1f} s "
                                   "of speech were cut off")
                    audio_tensor = audio_tensor[..., :target_samples_seg]

                # Crossfade
                fade_samples = int(0.015 * sr)
                wl = audio_tensor.shape[-1]
                if wl > fade_samples * 2:
                    ramp_up = torch.linspace(0, 1, fade_samples)
                    ramp_down = torch.linspace(1, 0, fade_samples)
                    audio_tensor[0, :fade_samples] *= ramp_up
                    audio_tensor[0, -fade_samples:] *= ramp_down

                s_idx = int(seg_start * sr)
                e_idx = min(s_idx + wl, total_samples)
                full_audio[:, s_idx:e_idx] += audio_tensor[:, :e_idx - s_idx]

            except TimeoutError as e:
                # #1190/#1202: a GPU timeout (or a saturated pool) used to be
                # swallowed into a silent gap in the dubbed track — the user got
                # a finished-looking video with missing speech and no warning,
                # and on a 1-worker host the abandoned job made every later
                # segment likelier to time out too (the "22-chunk batch dies at
                # chunk 3" cascade). Fail the job loudly instead: _worker()'s
                # except-Exception handler records a structured failure the UI
                # surfaces. Non-timeout per-segment errors keep the old
                # degrade-to-gap behaviour, but are now recorded on the job.
                logger.error("Batch TTS seg %d timed out — failing the job: %s", i, e)
                raise RuntimeError(
                    f"Segment {i + 1} of the {target_lang} track did not "
                    f"render, so the dubbed track would have shipped with a "
                    f"silent gap. {e}"
                ) from e
            except Exception as e:
                logger.warning("Batch TTS seg %d failed: %s", i, e)
                _flag_line(job, "silent", i + 1, total_segs, target_lang,
                           f"failed and was left silent: {e}")


        # ── 3c. Save dubbed audio track ───────────────────────────────
        # Invisible provenance mark on the assembled track (#1169), tensor
        # stage, before the WAV write / aac mux — batch dubs used to ship
        # unmarked while the interactive dub pipeline marked every segment.
        # One whole-track embed (chunked internally, #1045) is equivalent to
        # dub_generate's per-segment marks: the 16-bit message repeats
        # throughout. Never raises (degrades to unmarked on failure, same as
        # every producer).
        # Dispatched to the dedicated watermark pool, not the GPU pool (#1190):
        # AudioSeal embedding is CPU work that holds no VRAM, and a whole-track
        # embed is long enough that occupying a GPU worker with it stalled the
        # next language's segments on 1-worker hosts.
        from services.watermark import mark_synthetic_async
        full_audio = await mark_synthetic_async(
            full_audio, sr, context="batch.dub_track",
        )

        # Same assembly pattern as dub_generate.py:390 — `full_audio` is a
        # zero-init tensor that gets +='d from torch.cat-style slices, so
        # it can land non-contiguous + out-of-range. Go through the
        # audited + atomic helper to defend against #48 silent corruption
        # and partial-write truncation simultaneously.
        track_path = os.path.join(batch_dir, f"dubbed_{target_lang}.wav")
        atomic_save_wav(track_path, full_audio, sr)

        # ── 3d. Mix with original video ───────────────────────────────
        _set_progress(
            job, "mix",
            percent=int(((lang_idx + 0.8) / total_langs) * 100),
            current_lang=target_lang,
        )

        output_path = os.path.join(batch_dir, f"output_{target_lang}.mp4")

        def _mix(bg=job.get("preserve_bg", True)):
            if bg:
                # Mix dubbed audio with original background
                subprocess.run(
                    local_inputs_only([ffmpeg, "-y",
                     "-i", video_path,
                     "-i", track_path,
                     "-filter_complex",
                     bed_mix_filter("0:a", "1:a", out="out", duration="first"),
                     "-map", "0:v", "-map", "[out]",
                     "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                     "-shortest", output_path]),
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=600, check=True,
                )
            else:
                # Replace audio entirely
                subprocess.run(
                    local_inputs_only([ffmpeg, "-y",
                     "-i", video_path,
                     "-i", track_path,
                     "-map", "0:v", "-map", "1:a",
                     "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                     "-shortest", output_path]),
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=600, check=True,
                )

        await loop.run_in_executor(None, _mix)
        outputs[target_lang] = output_path

    job["outputs"] = outputs
    job.pop("setup_required", None)
    _set_progress(job, "done", 100)


# ── Endpoints ───────────────────────────────────────────────────────────

@router.post("/batch/enqueue")
@consumer_generation
async def enqueue_batch_job(
    video: UploadFile = File(...),
    langs: str = Form("es"),            # comma-separated lang codes
    voice_id: Optional[str] = Form(None),
    preserve_bg: bool = Form(True),
    translation_provider: Optional[str] = Form(None),
):
    """Enqueue a video for batch dubbing.

    The video is saved to disk and a job is added to the queue.
    Returns the job ID for status polling.
    """
    _ensure_queue()

    job_id = str(uuid.uuid4())[:12]
    lang_list = [l.strip() for l in langs.split(",") if l.strip()]
    if not lang_list:
        raise HTTPException(400, "At least one target language is required")
    # Each code names per-language outputs (dubbed_{lang}.wav, output_{lang}.mp4).
    from api.routers.dub_core import _safe_lang_or_400

    for lang in lang_list:
        _safe_lang_or_400(lang)

    # Refuse a non-media upload before any environment check, so the answer
    # does not depend on which models or engines happen to be installed.
    ext = media_upload_suffix(video.filename, ".mp4")
    if ext is None:
        raise HTTPException(415, "Choose an audio or video file.")

    # Validate the snapshot before persisting a potentially large upload.
    # Resolve it again in the worker so deleting or editing a queued profile
    # cannot silently fall back to the engine's default voice.
    try:
        await asyncio.to_thread(_batch_voice, voice_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # TTS-only install: no ASR model on disk → typed 409 with a download CTA
    # now, instead of accepting the job and having the transcribe stage
    # silently auto-download multi-GB whisper weights (or fail) in the worker.
    from services.asr_backend import asr_model_missing_detail, asr_model_missing_error
    missing = await asyncio.to_thread(asr_model_missing_error)
    if missing is not None:
        raise HTTPException(409, {**missing, "message": asr_model_missing_detail(missing)})

    # Snapshot the selected translation engine when the user enqueues the job,
    # so a later Settings change cannot alter work already waiting in the queue.
    from core import prefs
    from services import translation_engines

    provider = translation_provider or prefs.get("translation_backend", "argos")
    if not translation_engines.get_engine(provider):
        raise HTTPException(400, "Unknown translation engine")
    if not translation_engines.is_installed(provider):
        raise HTTPException(409, "Install the selected translation engine before adding this batch")
    if not translation_engines.is_ready(provider):
        raise HTTPException(409, "Configure the selected translation provider before adding this batch")

    if provider == "amazon":
        from services.translation_apis import AmazonConfigurationError, validate_amazon_configuration
        try:
            await asyncio.to_thread(validate_amazon_configuration)
        except AmazonConfigurationError as exc:
            raise HTTPException(409, exc.public_message) from None

    # Save the uploaded video
    batch_dir = os.path.join(DATA_DIR, "batch")
    os.makedirs(batch_dir, exist_ok=True)
    video_path = os.path.join(batch_dir, f"{job_id}{ext}")

    await _save_upload(video, video_path)
    from core.url_safety import is_manifest_file
    try:
        manifest = await asyncio.to_thread(is_manifest_file, video_path)
    except OSError:
        manifest = False  # The extract step reports the unreadable file.
    if manifest:
        # A playlist/manifest named like media: ffmpeg would follow its URLs.
        try:
            unlink_if_present(video_path)
        except FileCleanupError:
            logger.warning("Could not remove refused batch upload", exc_info=True)
        raise failure.InvalidMediaFileError()

    job = {
        "id": job_id,
        "status": "queued",
        "filename": video.filename or f"{job_id}{ext}",
        "video_path": video_path,
        "langs": lang_list,
        "voice_id": voice_id,
        "preserve_bg": preserve_bg,
        "translation_provider": provider,
        "created_at": time.time(),
        "attempts": 1,
        "started_at": None,
        "finished_at": None,
        "error": None,
        "progress": None,
    }
    _jobs[job_id] = job
    await asyncio.to_thread(_save_record, job)
    await _queue.put(job_id)

    logger.info(
        "Batch job %s enqueued (%d target languages)",
        log_safe(job_id), len(lang_list),
    )
    return {"job_id": job_id, "status": "queued", "queue_position": _queue.qsize()}


@router.get("/batch/jobs")
def list_batch_jobs(status: Optional[str] = None, limit: int = 50):
    """List batch jobs, optionally filtered by status."""
    jobs = list(_jobs.values())
    if status:
        if status == "active":
            jobs = [j for j in jobs if j["status"] in ("queued", "running")]
        elif status == "retryable":
            jobs = [j for j in jobs if j["status"] in ("failed", "cancelled")]
        else:
            jobs = [j for j in jobs if j["status"] == status]
    jobs.sort(key=lambda j: j["created_at"], reverse=True)
    return jobs[:limit]


@router.get("/batch/jobs/{job_id}")
def get_batch_job(job_id: str):
    """Get the status of a specific batch job."""
    job = _jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    return job


@router.post("/batch/jobs/{job_id}/cancel")
@consumer_generation
def cancel_batch_job(job_id: str):
    """Cancel a queued or running batch job."""
    job = _jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    if job["status"] in ("done", "failed", "cancelled"):
        return {"already": job["status"]}
    was_running = job["status"] == "running" or job_id in _processing_job_ids
    job["status"] = "cancelled"
    job["retry_ready"] = not was_running
    job["finished_at"] = time.time()
    _end_record(job)
    return {"cancelled": True}


@router.post("/batch/jobs/{job_id}/retry")
@consumer_generation
async def retry_batch_job(job_id: str):
    """Retry a terminal job using its original app-owned upload and settings."""
    job = _jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    if job["status"] not in ("failed", "cancelled"):
        raise HTTPException(409, f"Job is {job['status']}, not retryable")
    if job_id in _processing_job_ids or not job.get("retry_ready", True):
        raise HTTPException(409, "The cancelled job is still stopping")
    # Reserve before the first await so a concurrent retry/delete is refused.
    with _reservation_lock:
        if job_id in _job_reservations:
            raise HTTPException(409, "This job is already being retried or deleted")
        _job_reservations.add(job_id)
    try:
        return await _admit_retry(job_id, job)
    finally:
        _job_reservations.discard(job_id)


async def _admit_retry(job_id: str, job: dict):
    if not os.path.isfile(job.get("video_path") or ""):
        raise HTTPException(409, "The original batch input is no longer available")

    try:
        await asyncio.to_thread(_batch_voice, job.get("voice_id"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    from services.asr_backend import asr_model_missing_detail, asr_model_missing_error
    missing = await asyncio.to_thread(asr_model_missing_error)
    if missing is not None:
        raise HTTPException(409, {**missing, "message": asr_model_missing_detail(missing)})

    from services import translation_engines
    provider = job.get("translation_provider") or "argos"
    if not translation_engines.is_ready(provider):
        raise HTTPException(409, "Configure the selected translation provider before retrying")
    if provider == "amazon":
        from services.translation_apis import AmazonConfigurationError, validate_amazon_configuration
        try:
            await asyncio.to_thread(validate_amazon_configuration)
        except AmazonConfigurationError as exc:
            raise HTTPException(409, exc.public_message) from None

    if provider == "argos" and job.get("source_lang"):
        try:
            status = await asyncio.to_thread(
                translation_engines.argos_pack_status,
                job["source_lang"],
                job["langs"],
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if any(not pair["installed"] for pair in status["pairs"]):
            raise HTTPException(409, "Install the required Argos language packs before retrying")

    batch_root = os.path.realpath(os.path.join(DATA_DIR, "batch"))
    output_dir = os.path.realpath(os.path.join(batch_root, job_id))
    if os.path.dirname(output_dir) != batch_root:
        raise HTTPException(status_code=400, detail="Invalid batch job path")
    try:
        if os.path.isdir(output_dir):
            await asyncio.to_thread(shutil.rmtree, output_dir)
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail="Could not reset the batch output files. Close any app using them and retry.",
        ) from exc

    for key in (
        "duration",
        "segments",
        "source_lang",
        "outputs",
        "warnings",
        "flagged_lines",
        "setup_required",
        "retry_ready",
        "docs_topic",
        "crashes",
        "running",
    ):
        job.pop(key, None)
    job.update({
        "status": "queued",
        "started_at": None,
        "finished_at": None,
        "error": None,
        "progress": None,
        "attempts": int(job.get("attempts", 1)) + 1,
    })
    await asyncio.to_thread(_requeue_record, job)
    _ensure_queue()
    await _queue.put(job_id)
    return {"job_id": job_id, "status": "queued", "queue_position": _queue.qsize()}


@router.delete("/batch/jobs/{job_id}")
def delete_batch_job(job_id: str):
    """Delete a batch job record and every app-owned input/output file."""
    job = _jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    # Never pull files from under a pipeline (queued, running, or cancelled but
    # still stopping) or a retry being admitted (#2547). The reservation also
    # stops a retry from starting while the files are being removed.
    with _reservation_lock:
        if (
            job.get("status") in ("queued", "running")
            or job_id in _processing_job_ids
            or job_id in _job_reservations
            or not job.get("retry_ready", True)
        ):
            raise HTTPException(
                409,
                "The job is still active. Cancel it and wait for it to stop before deleting.",
            )
        _job_reservations.add(job_id)
    try:
        return _delete_job_files(job_id, job)
    finally:
        _job_reservations.discard(job_id)


def _delete_job_files(job_id: str, job: dict):
    if job.get("video_path"):
        try:
            unlink_if_present(job["video_path"])
        except FileCleanupError as exc:
            raise HTTPException(
                status_code=500,
                detail="Could not delete the batch video file. Close any app using it and retry.",
            ) from exc
    batch_root = os.path.realpath(os.path.join(DATA_DIR, "batch"))
    output_dir = os.path.realpath(os.path.join(batch_root, job_id))
    if os.path.dirname(output_dir) != batch_root:
        raise HTTPException(status_code=400, detail="Invalid batch job path")
    try:
        if os.path.isdir(output_dir):
            shutil.rmtree(output_dir)
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail="Could not delete the batch output files. Close any app using them and retry.",
        ) from exc
    _discard_record(job_id)
    _discard_ended(job_id)
    _jobs.pop(job_id, None)
    return {"deleted": True}


@router.get("/batch/download/{job_id}/{lang}")
def download_batch_output(job_id: str, lang: str):
    """Download a completed batch job's output video for a given language."""
    from fastapi.responses import FileResponse

    job = _jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    if job["status"] != "done":
        raise HTTPException(400, f"Job is {job['status']}, not done")

    outputs = job.get("outputs", {})
    path = outputs.get(lang)
    if not path or not os.path.exists(path):
        raise HTTPException(404, f"No output for language '{lang}'")

    filename = portable_filename(f"{os.path.splitext(job['filename'])[0]}_{lang}.mp4", "output.mp4")
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=filename,
    )
