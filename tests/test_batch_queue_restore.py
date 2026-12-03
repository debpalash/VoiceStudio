"""Unfinished batch jobs survive a quit, crash or update restart.

The queue used to live only in memory: a backend restart dropped the rest of a
long batch, and its uploads stayed on disk with nothing pointing at them.
"""
import asyncio
import json

import pytest

pytestmark = pytest.mark.asyncio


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


async def test_finished_cancelled_and_deleted_jobs_are_not_restored(batch, tmp_path, monkeypatch):
    for job_id in ("done", "cancelled", "deleted"):
        _queued(batch, tmp_path, job_id, created_at=1)
    batch._discard_record("done")  # the worker's terminal path
    batch.cancel_batch_job("cancelled")
    batch._jobs["deleted"]["status"] = "failed"
    batch.delete_batch_job("deleted")

    assert await _restart(batch, monkeypatch) == 0
    assert batch._jobs == {}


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
