"""Write an uploaded media file to disk without holding it all in memory."""
from __future__ import annotations

from typing import BinaryIO

from fastapi import UploadFile

_CHUNK_BYTES = 1024 * 1024


async def copy_upload(upload: UploadFile, output: BinaryIO) -> None:
    """Copy ``upload`` into ``output`` one chunk at a time.

    ``await upload.read()`` keeps the whole body in RAM, so a long recording
    beside loaded models could get the backend OOM-killed (#4632). A size cap
    would refuse legitimate long media, so the copy is chunked instead.
    """
    while chunk := await upload.read(_CHUNK_BYTES):
        output.write(chunk)
