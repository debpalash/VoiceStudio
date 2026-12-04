"""Media uploads are copied to disk in chunks, never read whole into RAM (#4632)."""
from __future__ import annotations

import ast
import asyncio
import io
from pathlib import Path

import pytest
from fastapi import UploadFile

ROUTERS = Path(__file__).resolve().parents[1] / "backend" / "api" / "routers"

# Handlers that parse a small document in memory, so a whole read is intended.
WHOLE_READS_ALLOWED = {
    ("audiobook.py", "audiobook_import"),
    ("audiobook.py", "audiobook_cover"),
    ("dub_core.py", "dub_import_srt"),
    ("profiles.py", "record_consent"),
}


def test_copy_upload_never_asks_for_the_whole_body():
    from core.upload_copy import copy_upload

    payload = b"x" * (3 * 1024 * 1024 + 17)
    sizes = []

    class Recording(io.BytesIO):
        def read(self, size=-1):
            sizes.append(size)
            return super().read(size)

    output = io.BytesIO()
    asyncio.run(copy_upload(UploadFile(filename="long.wav", file=Recording(payload)), output))

    assert output.getvalue() == payload
    assert sizes and all(0 < size <= 1024 * 1024 for size in sizes)


@pytest.mark.parametrize("failure", [OSError("connection lost"), asyncio.CancelledError()])
def test_an_unfinished_copy_leaves_no_partial_file(tmp_path, failure):
    from core.upload_copy import copy_upload

    class Interrupted(io.BytesIO):
        def read(self, size=-1):
            if self.tell():
                raise failure
            return super().read(size)

    destination = tmp_path / "partial.wav"
    upload = UploadFile(filename="long.wav", file=Interrupted(b"x" * (2 * 1024 * 1024)))

    with open(destination, "wb") as output, pytest.raises(type(failure)):
        asyncio.run(copy_upload(upload, output))

    assert output.closed
    assert not destination.exists()


def _whole_reads():
    """(file, handler) for every ``await <name>.read()`` with no size."""
    found = set()
    for path in ROUTERS.rglob("*.py"):
        for function in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(function, ast.AsyncFunctionDef):
                continue
            for node in ast.walk(function):
                if (
                    isinstance(node, ast.Await)
                    and isinstance(node.value, ast.Call)
                    and isinstance(node.value.func, ast.Attribute)
                    and node.value.func.attr == "read"
                    and not node.value.args
                    and not node.value.keywords
                ):
                    found.add((path.name, function.name))
    return found


def test_no_route_reads_a_media_upload_whole():
    unexpected = _whole_reads() - WHOLE_READS_ALLOWED
    assert not unexpected, f"use core.upload_copy.copy_upload for media: {sorted(unexpected)}"
