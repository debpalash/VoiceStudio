"""Batch jobs, finished or not, survive a quit, crash or update restart.

The queue used to live only in memory: a backend restart dropped the rest of a
long batch, and its uploads stayed on disk with nothing pointing at them.
"""
import asyncio
import json

import pytest

# The hermetic test env has no speech model; restore checks for one.
pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("asr_model_installed")]


@pytest.fixture
def batch(tmp_path, monkeypatch):
    from api.routers import batch

    monkeypatch.setattr(batch, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(batch, "_jobs", {})
    monkeypatch.setattr(batch, "_queue", asyncio.Queue())
    monkeypatch.setattr(batch, "_ensure_queue", lambda: None)
    return batch


def _queued(batch, tmp_path, job_id, created_at, status="queued"):
    root = tmp_path / "batch"
    root.mkdir(exist_ok=True)
    video = root / f"{job_id}.mp4"
    video.write_bytes(b"video")
    job = {
        "id": job_id, "status": status, "filename": f"{job_id}.mp4", "video_path": str(video),
        "langs": ["es", "fr"], "voice_id": "v1", "preserve_bg": False,
        "translation_provider": "argos", "created_at": created_at, "attempts": 2,
    }
    batch._jobs[job_id] = job
    batch._save_record(job)
    return job


async def _restart(batch, monkeypatch):
    """A fresh process: nothing in memory, only what is on disk."""
    monkeypatch.setattr(batch, "_jobs", {})
    monkeypatch.setattr(batch, "_queue", asyncio.Queue())
    return await batch.restore_interrupted_jobs()


async def test_restart_queues_unfinished_jobs_again_in_order(batch, tmp_path, monkeypatch):
    _queued(batch, tmp_path, "second", created_at=20)
    running = _queued(batch, tmp_path, "first", created_at=10, status="running")
    partial = tmp_path / "batch" / "first"
    partial.mkdir()
    (partial / "dubbed_es.wav").write_bytes(b"half")

    assert await _restart(batch, monkeypatch) == 2

    assert [batch._queue.get_nowait(), batch._queue.get_nowait()] == ["first", "second"]
    job = batch._jobs["first"]
    assert job["status"] == "queued" and job["restored"] is True
    assert job["langs"] == ["es", "fr"] and job["voice_id"] == "v1"
    assert job["preserve_bg"] is False and job["attempts"] == 2
    assert job["video_path"] == running["video_path"]
    # A half-written output from the killed run is not mistaken for a result.
    assert not partial.exists()


def _finish(batch, tmp_path, job_id, created_at=1, **fields):
    job = _queued(batch, tmp_path, job_id, created_at)
    folder = tmp_path / "batch" / job_id
    folder.mkdir()
    output = folder / "dubbed_es.mp4"
    output.write_bytes(b"dub")
    job.update({"status": "done", "outputs": {"es": str(output)}, "started_at": 5.0,
                "finished_at": 9.0, "error": None, "segments": [{"text": "my private words"}], **fields})
    batch._end_record(job)
    return job


async def test_ended_jobs_are_listed_again_but_never_run_again(batch, tmp_path, monkeypatch):
    done = _finish(batch, tmp_path, "done")
    _finish(batch, tmp_path, "failed", status="failed", outputs={}, error="No speech was found", docs_topic="NO_AUDIO_TRACK")
    _queued(batch, tmp_path, "cancelled", created_at=1)
    batch.cancel_batch_job("cancelled")
    _finish(batch, tmp_path, "deleted")
    batch.delete_batch_job("deleted")

    assert await _restart(batch, monkeypatch) == 0

    assert batch._queue.empty()
    assert {k: v["status"] for k, v in batch._jobs.items()} == {
        "done": "done", "failed": "failed", "cancelled": "cancelled"}
    assert batch._jobs["done"]["outputs"] == done["outputs"]
    assert batch.download_batch_output("done", "es").path == done["outputs"]["es"]
    assert batch._jobs["done"]["finished_at"] == 9.0
    assert batch._jobs["failed"]["error"] == "No speech was found"
    assert batch._jobs["failed"]["docs_topic"] == "NO_AUDIO_TRACK"
    # Still there after a second restart, and gone for good once deleted.
    await _restart(batch, monkeypatch)
    for job_id in list(batch._jobs):
        batch.delete_batch_job(job_id)
    await _restart(batch, monkeypatch)
    assert batch._jobs == {}
    assert list((tmp_path / "batch").iterdir()) == []


async def test_a_crash_while_ending_keeps_the_result_and_does_not_run_it_again(batch, tmp_path, monkeypatch):
    job = _finish(batch, tmp_path, "job")
    batch._write_record(batch._record_path("job"), {k: job.get(k) for k in batch._RECORD_FIELDS})

    assert await _restart(batch, monkeypatch) == 0
    assert batch._jobs["job"]["status"] == "done"
    assert (tmp_path / "batch" / "job" / "dubbed_es.mp4").is_file()
    assert not (tmp_path / "batch" / "job.queued.json").exists()


async def test_flagged_lines_survive_a_restart_and_damaged_ones_are_dropped(batch, tmp_path, monkeypatch):
    line = {"kind": "silent", "segment": 3, "total": 9, "lang": "es"}
    _finish(batch, tmp_path, "job", flagged_lines=[line, {"kind": "silent"}, "x"])
    await _restart(batch, monkeypatch)
    assert batch._jobs["job"]["flagged_lines"] == [line]


async def test_a_retried_job_is_unfinished_again(batch, tmp_path, monkeypatch):
    from services import translation_engines

    monkeypatch.setattr(batch, "_batch_voice", lambda voice: {})
    monkeypatch.setattr(translation_engines, "is_ready", lambda provider: True)
    _finish(batch, tmp_path, "job", status="failed", outputs={}, error="stopped")
    await _restart(batch, monkeypatch)
    await batch.retry_batch_job("job")

    assert await _restart(batch, monkeypatch) == 1
    assert batch._jobs["job"]["status"] == "queued" and batch._jobs["job"]["attempts"] == 3


async def test_an_ended_record_holds_no_home_path_or_transcript_and_survives_a_move(
    batch, tmp_path, monkeypatch,
):
    _finish(batch, tmp_path, "job", error="Could not read /Users/someone/film.mp4",
            warnings=["Segment 1 failed: /Users/someone/voice.wav"])
    text = (tmp_path / "batch" / "job.ended.json").read_text(encoding="utf-8")
    assert str(tmp_path) not in text and "someone" not in text and "private words" not in text

    moved = tmp_path / "moved"
    moved.mkdir()
    (tmp_path / "batch").rename(moved / "batch")
    monkeypatch.setattr(batch, "DATA_DIR", str(moved))
    await _restart(batch, monkeypatch)
    assert batch._jobs["job"]["outputs"]["es"] == str((moved / "batch" / "job" / "dubbed_es.mp4").resolve())


async def test_a_result_is_kept_without_its_upload_and_dropped_without_its_files(batch, tmp_path, monkeypatch):
    for job_id in ("no-upload", "no-output"):
        _finish(batch, tmp_path, job_id)
    (tmp_path / "batch" / "no-upload.mp4").unlink()
    (tmp_path / "batch" / "no-output" / "dubbed_es.mp4").unlink()
    await _restart(batch, monkeypatch)
    assert list(batch._jobs) == ["no-upload"]
    assert not (tmp_path / "batch" / "no-output.ended.json").exists()


@pytest.mark.parametrize("change", [
    {"status": "running"}, {"outputs": {"es": "../../secret.mp4"}}, {"outputs": ["x"]},
    {"id": "other"}, {"langs": []}, {"created_at": "now"}, {"status": []}, {"status": {}},
    {"video_path": "job\0.mp4"}, {"created_at": 10**400},
])
async def test_an_edited_ended_record_is_never_trusted(change, batch, tmp_path, monkeypatch):
    _finish(batch, tmp_path, "job")
    (tmp_path / "secret.mp4").write_bytes(b"secret")
    path = tmp_path / "batch" / "job.ended.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **change}), encoding="utf-8")
    _finish(batch, tmp_path, "good")
    _queued(batch, tmp_path, "waiting", created_at=2)
    assert await _restart(batch, monkeypatch) == 1
    assert set(batch._jobs) == {"good", "waiting"}  # one bad record never blocks the rest


async def test_a_finished_video_is_kept_when_the_disk_is_full(batch, tmp_path, monkeypatch):
    job = _queued(batch, tmp_path, "job", created_at=1)
    folder = tmp_path / "batch" / "job"
    folder.mkdir()
    for lang in job["langs"]:
        (folder / f"output_{lang}.mp4").write_bytes(b"dub")
    job.update(status="done", outputs={lang: str(folder / f"output_{lang}.mp4") for lang in job["langs"]})
    with monkeypatch.context() as full:
        full.setattr(batch.tempfile, "mkstemp", lambda **_: (_ for _ in ()).throw(OSError(28, "No space left")))
        batch._end_record(job)

    assert await _restart(batch, monkeypatch) == 0
    assert batch._jobs["job"]["status"] == "done"
    assert batch._jobs["job"]["outputs"] == job["outputs"]


async def test_a_retry_cancelled_while_it_is_being_saved_is_still_listed(batch, tmp_path, monkeypatch):
    job = _finish(batch, tmp_path, "job", status="failed", outputs={}, error="stopped")
    job.update(status="queued", attempts=3)
    write = batch._write_record

    def cancelled_during_the_write(path, record):
        monkeypatch.setattr(batch, "_write_record", write)
        batch.cancel_batch_job("job")
        return write(path, record)

    monkeypatch.setattr(batch, "_write_record", cancelled_during_the_write)
    batch._requeue_record(job)

    assert await _restart(batch, monkeypatch) == 0
    assert batch._jobs["job"]["status"] == "cancelled"


async def test_a_retry_that_cannot_be_saved_keeps_the_previous_outcome(batch, tmp_path, monkeypatch):
    job = _finish(batch, tmp_path, "job", status="failed", outputs={}, error="stopped")
    job.update(status="queued", attempts=3)
    with monkeypatch.context() as full:
        full.setattr(batch, "_write_record", lambda path, record: False)
        batch._requeue_record(job)

    assert await _restart(batch, monkeypatch) == 0
    assert batch._jobs["job"]["status"] == "failed"


async def test_a_record_is_never_saved_cut_short(batch, tmp_path, monkeypatch):
    write = batch.os.write
    # What the system call may do when the disk is nearly full.
    monkeypatch.setattr(batch.os, "write", lambda fd, data: write(fd, data[: len(data) // 2]))
    _queued(batch, tmp_path, "job", created_at=1)
    assert await _restart(batch, monkeypatch) == 1


async def test_a_crash_while_retrying_resumes_the_retry(batch, tmp_path, monkeypatch):
    job = _finish(batch, tmp_path, "job", status="failed", outputs={}, error="stopped")
    batch._save_record({**job, "status": "queued", "attempts": 3})  # stopped before the old result went

    assert await _restart(batch, monkeypatch) == 1
    assert batch._jobs["job"]["status"] == "queued"
    assert not (tmp_path / "batch" / "job.ended.json").exists()


async def test_shutdown_keeps_the_running_job_for_the_next_start(batch, tmp_path, monkeypatch):
    _queued(batch, tmp_path, "live", created_at=1)
    started = asyncio.Event()

    async def pipeline(job_id, job):
        started.set()
        await asyncio.sleep(3600)

    monkeypatch.setattr(batch, "_run_batch_pipeline", pipeline)
    await batch._queue.put("live")
    worker = asyncio.ensure_future(batch._worker())
    await asyncio.wait_for(started.wait(), 5)
    worker.cancel()  # backend shutdown cancels the worker task
    with pytest.raises(asyncio.CancelledError):
        await worker

    assert await _restart(batch, monkeypatch) == 1


async def test_a_record_without_its_upload_or_outside_the_folder_is_dropped(batch, tmp_path, monkeypatch):
    gone = _queued(batch, tmp_path, "gone", created_at=1)
    (tmp_path / "batch" / "gone.mp4").unlink()
    outside = tmp_path / "elsewhere.mp4"
    outside.write_bytes(b"video")
    record = tmp_path / "batch" / "escape.queued.json"
    record.write_text(json.dumps({**gone, "id": "escape", "video_path": str(outside)}))
    (tmp_path / "batch" / "broken.queued.json").write_text("{not json")

    assert await _restart(batch, monkeypatch) == 0
    assert not list((tmp_path / "batch").glob("*.queued.json"))
    assert outside.exists()


async def test_records_hold_only_the_upload_name_and_survive_a_moved_data_folder(
        batch, tmp_path, monkeypatch):
    _queued(batch, tmp_path, "moved", created_at=1)
    record = json.loads((tmp_path / "batch" / "moved.queued.json").read_text(encoding="utf-8"))
    assert record["video_path"] == "moved.mp4"

    # The user moves the data folder; the copied record still finds its upload.
    moved_to = tmp_path / "elsewhere"
    moved_to.mkdir()
    (tmp_path / "batch").rename(moved_to / "batch")
    monkeypatch.setattr(batch, "DATA_DIR", str(moved_to))
    assert await _restart(batch, monkeypatch) == 1
    assert batch._jobs["moved"]["video_path"] == str((moved_to / "batch" / "moved.mp4").resolve())


async def test_a_save_racing_a_cancel_does_not_bring_the_job_back(batch, tmp_path, monkeypatch):
    job = _queued(batch, tmp_path, "raced", created_at=1)
    batch.cancel_batch_job("raced")
    batch._save_record(job)  # the retry's write finishing after the cancel
    assert await _restart(batch, monkeypatch) == 0


async def test_the_worker_drops_the_record_of_a_job_cancelled_while_queued(batch, tmp_path):
    job = _queued(batch, tmp_path, "skipped", created_at=1)
    job["status"] = "cancelled"
    await batch._queue.put("skipped")
    worker = asyncio.create_task(batch._worker())
    await batch._queue.join()
    worker.cancel()
    with pytest.raises(asyncio.CancelledError):
        await worker
    assert not (tmp_path / "batch" / "skipped.queued.json").exists()


async def test_a_record_that_cannot_be_removed_is_marked_finished(batch, tmp_path, monkeypatch):
    _queued(batch, tmp_path, "stuck", created_at=1)
    (tmp_path / "batch" / "stuck").mkdir()
    (tmp_path / "batch" / "stuck" / "dubbed_es.mp4").write_bytes(b"result")

    def refuse(_path):
        raise batch.FileCleanupError("locked")

    with monkeypatch.context() as patch:
        patch.setattr(batch, "unlink_if_present", refuse)
        batch._discard_record("stuck")  # the worker's terminal path
    assert await _restart(batch, monkeypatch) == 0
    # The finished job's results are left alone.
    assert (tmp_path / "batch" / "stuck" / "dubbed_es.mp4").exists()


@pytest.mark.parametrize("field, value", [
    ("created_at", "yesterday"), ("created_at", True), ("attempts", "2"), ("attempts", 0),
    ("langs", ["es", 3]), ("video_path", 7), ("voice_id", ["v1"]),
])
async def test_one_malformed_record_is_dropped_without_blocking_the_rest(
        batch, tmp_path, monkeypatch, field, value):
    _queued(batch, tmp_path, "good", created_at=5)
    _queued(batch, tmp_path, "bad", created_at=1)
    path = tmp_path / "batch" / "bad.queued.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record[field] = value
    path.write_text(json.dumps(record), encoding="utf-8")

    assert await _restart(batch, monkeypatch) == 1
    assert list(batch._jobs) == ["good"]
    assert not path.exists()


async def test_a_job_finding_its_speech_model_removed_fails_instead_of_downloading(
        monkeypatch, tmp_path):
    # Enqueue checks the model; a job that waited in the queue (or came back
    # after a restart) must check again rather than let the transcriber fetch it.
    from api.routers import batch
    from services import asr_backend

    monkeypatch.setattr(batch, "DATA_DIR", str(tmp_path))
    missing = {"error": "asr_model_missing", "missing_repo_id": "Systran/faster-whisper-large-v3",
               "recommended": None}
    monkeypatch.setattr(asr_backend, "asr_model_missing_error", lambda **_kw: missing)
    loaded = []
    monkeypatch.setattr(asr_backend, "load_active_asr_backend", lambda: loaded.append(1))

    class _Probe:
        stdout = b""
        stderr = b"Duration: 00:00:02.00, start: 0.000000, bitrate: 1000 kb/s\n"

    monkeypatch.setattr("subprocess.run", lambda *a, **k: _Probe())
    monkeypatch.setattr("services.ffmpeg_utils.find_ffmpeg", lambda: "ffmpeg")
    video = tmp_path / "in.mp4"
    video.write_bytes(b"video")
    job = {"id": "nomodel", "status": "running", "filename": "in.mp4", "video_path": str(video),
           "langs": ["es"], "voice_id": None, "preserve_bg": False,
           "translation_provider": "argos", "created_at": 1, "attempts": 1}
    with pytest.raises(RuntimeError, match="speech-to-text"):
        await batch._run_batch_pipeline("nomodel", job)
    assert loaded == []


@pytest.mark.skipif(not hasattr(__import__("os"), "symlink"), reason="needs symlinks")
async def test_record_path_stays_inside_the_batch_folder(batch, tmp_path):
    import os

    root = tmp_path / "batch"
    root.mkdir()
    assert batch._record_path("abc123") == str((root / "abc123.queued.json").resolve())
    for bad in ("", "../x", "a/b", "a\b", "..", "x" * 65):
        assert batch._record_path(bad) is None
    # A record name planted as a link out of the folder is refused, not followed.
    outside = tmp_path / "elsewhere.json"
    outside.write_text("{}", encoding="utf-8")
    try:
        os.symlink(outside, root / "evil.queued.json")
    except OSError:
        pytest.skip("symlinks not permitted here")
    assert batch._record_path("evil") is None
    # A link to another record inside the folder is refused too: discarding it
    # must not delete the other job's record.
    (root / "other.queued.json").write_text("{}", encoding="utf-8")
    os.symlink(root / "other.queued.json", root / "alias.queued.json")
    assert batch._record_path("alias") is None
    # A link that loops resolves to nothing instead of raising.
    os.symlink(root / "loop.queued.json", root / "loop.queued.json")
    assert batch._record_path("loop") is None


async def test_record_write_never_follows_a_planted_temporary_link(batch, tmp_path):
    import os

    root = tmp_path / "batch"
    root.mkdir()
    outside = tmp_path / "victim.txt"
    outside.write_text("keep", encoding="utf-8")
    try:
        os.symlink(outside, root / "abc.queued.json.tmp")
    except OSError:
        pytest.skip("symlinks not permitted here")
    batch._save_record({"id": "abc", "status": "queued", "video_path": "x.mp4"})
    assert outside.read_text(encoding="utf-8") == "keep"
    assert json.loads((root / "abc.queued.json").read_text(encoding="utf-8"))["id"] == "abc"
    assert not [p for p in root.iterdir() if p.name.startswith(".record-")]


async def test_a_linked_record_is_never_restored_and_is_removed(batch, tmp_path):
    import os

    _queued(batch, tmp_path, "real", created_at=1)
    root = tmp_path / "batch"
    try:
        os.symlink(root / "real.queued.json", root / "alias.queued.json")
    except OSError:
        pytest.skip("symlinks not permitted here")
    ids = [record["id"] for record in batch._load_records()]
    assert ids == ["real"]
    assert not os.path.lexists(root / "alias.queued.json")
    assert (root / "real.queued.json").exists()


async def test_a_record_linked_to_another_jobs_record_never_removes_that_record(
        batch, tmp_path, monkeypatch):
    _queued(batch, tmp_path, "real", created_at=1)
    link = tmp_path / "batch" / "alias.queued.json"
    try:
        link.symlink_to(tmp_path / "batch" / "real.queued.json")
    except OSError:
        pytest.skip("symlinks need extra rights on this host")

    assert await _restart(batch, monkeypatch) == 1
    assert list(batch._jobs) == ["real"]
    # The mismatched link is dropped; the record it pointed at stays.
    assert not link.is_symlink()
    assert (tmp_path / "batch" / "real.queued.json").is_file()


async def _dies_while_dubbing(batch, monkeypatch, crashed=True):
    """Run the queue until a job is being dubbed, then start a fresh process."""
    from core import run_sentinel

    started = asyncio.Event()

    async def pipeline(_job_id, _job):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(batch, "_run_batch_pipeline", pipeline)
    worker = asyncio.ensure_future(batch._worker())
    await asyncio.wait_for(started.wait(), 10)
    worker.cancel()  # shutdown keeps the record as it was, like a kill does
    await asyncio.gather(worker, return_exceptions=True)
    monkeypatch.setitem(run_sentinel._state, "previous_run_crashed", crashed)
    return await _restart(batch, monkeypatch)


async def test_a_video_that_keeps_crashing_the_engine_stops_restarting(batch, tmp_path, monkeypatch):
    _queued(batch, tmp_path, "bad", created_at=10)
    _queued(batch, tmp_path, "good", created_at=20)
    await batch._queue.put("bad")

    assert await _dies_while_dubbing(batch, monkeypatch) == 2  # once can be bad luck
    assert await _dies_while_dubbing(batch, monkeypatch) == 1

    assert batch._jobs["bad"]["status"] == "failed" and "crashed twice" in batch._jobs["bad"]["error"]
    assert batch._queue.get_nowait() == "good"  # never running, so never blamed
    # It stays failed, with its upload, at the next start.
    assert await _restart(batch, monkeypatch) == 1
    assert batch._jobs["bad"]["status"] == "failed"
    assert (tmp_path / "batch" / "bad.mp4").exists()


async def test_quitting_while_a_video_is_dubbed_never_counts_as_a_crash(batch, tmp_path, monkeypatch):
    _queued(batch, tmp_path, "long", created_at=10)
    await batch._queue.put("long")
    assert await _dies_while_dubbing(batch, monkeypatch) == 1
    for _ in range(3):
        assert await _dies_while_dubbing(batch, monkeypatch, crashed=False) == 1
    assert await _dies_while_dubbing(batch, monkeypatch) == 1  # the count began again
