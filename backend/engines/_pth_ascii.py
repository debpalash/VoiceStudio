"""Keep an engine environment's ``.pth`` files ASCII so its Python can start.

Python 3.11 decodes ``.pth`` files in the Windows code page and ignores
``PYTHONUTF8`` for them, while uv's editable install writes the engine's folder
as UTF-8. From a folder with a Chinese name, say, the engine's Python then died
before running anything, and every retry failed on the same file.

The app does this for its own environment (``electron/scripts/pth-ascii.mjs``,
#1783); keep the two in step.
"""
from __future__ import annotations

import contextlib
import os
import re
from pathlib import Path


def ascii_safe_pth_text(text: str) -> str:
    """The ASCII-only equivalent of a ``.pth`` file's text."""
    out = []
    for line in re.split(r"\r?\n", text):
        if line.isascii():
            out.append(line)
        elif line.strip().startswith("#"):
            continue
        elif re.match(r"import[ \t]", line):
            out.append(f"import builtins; builtins.exec({ascii(line)})")
        else:
            # As site.addpackage does: relative to sitedir, once, if it exists.
            out.append(
                f"import os, sys; p = os.path.abspath(os.path.join(sitedir, {ascii(line.rstrip())})); "
                "os.path.exists(p) and p not in sys.path and sys.path.append(p)"
            )
    return "\n".join(out)


def make_pth_files_ascii(venv_dir: Path, *, naming: "Path | None" = None) -> list[Path]:
    """Rewrite the ``.pth`` files that need it; best effort. Returns them.

    ``naming`` limits it to files that name this folder: what our own install
    wrote into an environment that belongs to the user.
    """
    rewritten = []
    for pattern in ("Lib/site-packages/*.pth", "lib/python*/site-packages/*.pth"):
        for path in Path(venv_dir).glob(pattern):
            try:
                raw = path.read_bytes()
                if raw.isascii():
                    continue
                text = raw.decode("utf-8")
                if naming is not None and str(naming) not in text:
                    continue
                _replace(path, ascii_safe_pth_text(text).encode("ascii"))
            except (OSError, UnicodeError):
                continue  # not ours to fix: unreadable, or not written by uv
            rewritten.append(path)
    return rewritten


def _replace(path: Path, data: bytes) -> None:
    """Swap the content in one step: half a file would look already repaired."""
    staged = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    try:
        staged.write_bytes(data)
        os.replace(staged, path)
    finally:
        with contextlib.suppress(OSError):
            staged.unlink()
