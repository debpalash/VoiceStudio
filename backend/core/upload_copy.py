"""Write an uploaded media file to disk without holding it all in memory."""
from __future__ import annotations

import asyncio
import os
from typing import BinaryIO

from fastapi import UploadFile

_CHUNK_BYTES = 1024 * 1024


async def copy_upload(upload: UploadFile, output: BinaryIO) -> None:
    """Copy ``upload`` into ``output`` one chunk at a time.

    ``await upload.read()`` keeps the whole body in RAM, so a long recording
    beside loaded models could get the backend OOM-killed (#4632). A size cap
    would refuse legitimate long media, so the copy is chunked instead.

    A copy that fails or is cancelled closes ``output`` and removes its file:
    a partial recording can be large, and callers may not have recorded the
    path yet.
    """
    try:
        while chunk := await upload.read(_CHUNK_BYTES):
            await _write(output, chunk)
    except BaseException:
        _discard(output)
        raise


async def _write(output: BinaryIO, chunk: bytes) -> None:
    """Write in a worker thread, so a slow disk does not stall the event loop."""
    write = asyncio.ensure_future(asyncio.to_thread(output.write, chunk))
    try:
        await asyncio.shield(write)
    except asyncio.CancelledError:
        # The thread cannot be stopped: let it finish before the file is
        # closed and removed.
        await asyncio.wait([write])
        raise


def _discard(output: BinaryIO) -> None:
    path = getattr(output, "name", None)
    # Closed first: Windows cannot delete an open file. Cleanup errors must not
    # replace the failure that brought us here.
    try:
        output.close()
    except OSError:
        pass  # Best effort: the unlink below still runs.
    if isinstance(path, str):
        try:
            os.unlink(path)
        except OSError:
            pass  # Already gone, or not removable; keep the original failure.
