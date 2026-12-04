"""`POST /transcribe` copies the upload to disk in chunks (#4632).

The route used to call ``await audio.read()``, which holds the whole body in
memory before writing the temp copy, so a very large file grew the backend's
resident memory by its full size next to the loaded models.
"""
from __future__ import annotations

import asyncio
import importlib
import io
import os
import threading

import pytest
from fastapi import HTTPException, UploadFile


class _ChunkOnlyFile(io.BytesIO):
    """An upload file that fails if the whole body is requested at once."""

    def read(self, size=-1):
        if size is None or size < 0:
            raise AssertionError("the route read the whole upload into memory")
        return super().read(size)


def _record_temp_files(monkeypatch, capture) -> list:
    created = []
    real_named_tmp = capture.tempfile.NamedTemporaryFile

    def recording_named_tmp(*args, **kwargs):
        handle = real_named_tmp(*args, **kwargs)
        created.append(handle)
        return handle

    monkeypatch.setattr(capture.tempfile, "NamedTemporaryFile", recording_named_tmp)
    return created


def _stop_at_preflight(monkeypatch) -> None:
    # Taken after the router import, so the patch lands on the module object the
    # handler's lazy import resolves (see test_asr_request_path_degrades.py).
    # A request that gets past the copy answers the typed 409; no engine runs.
    ab = importlib.import_module("services.asr_backend")
    monkeypatch.setattr(
        ab, "asr_model_missing_error", lambda **_kw: {"reason": "verification_failed"}
    )


def _transcribe(capture, upload):
    return capture.transcribe_audio(
        upload, language=None, model=None, mode="accurate", refine=None,
        dictation=None, diarize=None, num_speakers=None,
    )


@pytest.mark.asyncio
async def test_transcribe_copies_the_upload_in_chunks(monkeypatch):
    from api.routers import capture

    # Taken after the router import, so the patch lands on the module object the
    # handler's lazy import resolves (see test_asr_request_path_degrades.py).
    ab = importlib.import_module("services.asr_backend")
    payload = b"RIFF" + b"x" * (3 * 1024 * 1024 + 17)
    created = _record_temp_files(monkeypatch, capture)
    seen = {}

    def missing_after_copy(**_kw):
        # The upload has been copied by the time the ASR preflight runs; stop
        # the request here with the typed 409 so no engine is needed.
        seen["size"] = os.path.getsize(created[0].name)
        with open(created[0].name, "rb") as f:
            seen["head"] = f.read(4)
        return {"reason": "verification_failed"}

    monkeypatch.setattr(ab, "asr_model_missing_error", missing_after_copy)
    upload = UploadFile(filename="long.wav", file=_ChunkOnlyFile(payload))

    with pytest.raises(HTTPException) as exc:
        await _transcribe(capture, upload)

    assert exc.value.status_code == 409
    assert seen == {"size": len(payload), "head": b"RIFF"}
    # The temp copy is still removed once the request ends.
    assert created and not os.path.exists(created[0].name)


@pytest.mark.asyncio
async def test_a_failed_copy_closes_the_temp_file_before_removing_it(monkeypatch):
    from api.routers import capture

    _stop_at_preflight(monkeypatch)
    created = _record_temp_files(monkeypatch, capture)

    class _BrokenFile(io.BytesIO):
        def read(self, size=-1):
            if self.tell():
                raise OSError("connection lost")
            return super().read(size)

    payload = b"x" * (2 * 1024 * 1024 + 1)
    upload = UploadFile(filename="long.wav", file=_BrokenFile(payload))

    with pytest.raises(OSError, match="connection lost"):
        await _transcribe(capture, upload)

    # An open handle cannot be deleted on Windows, so it must be closed first.
    assert created and created[0].closed
    assert not os.path.exists(created[0].name)


@pytest.mark.asyncio
async def test_a_cancelled_request_removes_the_partial_copy(monkeypatch):
    from api.routers import capture

    _stop_at_preflight(monkeypatch)
    created = _record_temp_files(monkeypatch, capture)
    loop = asyncio.get_running_loop()
    copying = asyncio.Event()
    release = threading.Event()

    class _SlowFile(io.BytesIO):
        def read(self, size=-1):
            if self.tell():
                loop.call_soon_threadsafe(copying.set)
                assert release.wait(timeout=5)
            return super().read(size)

    payload = b"x" * (2 * 1024 * 1024 + 1)
    upload = UploadFile(filename="long.wav", file=_SlowFile(payload))

    task = asyncio.create_task(_transcribe(capture, upload))
    await asyncio.wait_for(copying.wait(), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    # The blocked worker is reading the upload, not writing the copy, so the
    # partial copy is closed and removed at once (a cancel that lands mid-write
    # waits for that write: tests/test_media_upload_streaming.py).
    assert created[0].closed
    assert not os.path.exists(created[0].name)
    release.set()
    await asyncio.sleep(0.05)
    # The released worker does not bring the copy back.
    assert not os.path.exists(created[0].name)
