"""Recent line takes and the user's persistent choice for clip ZIP exports."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from core.path_security import resolve_within

_TAKE = re.compile(r"[a-f0-9]{32}")
_RECENT = 4


def _folder(job_dir: str, revision: int, language: str, cue: str) -> Path:
    key = hashlib.sha256(json.dumps([language, str(cue)]).encode()).hexdigest()
    return resolve_within(job_dir, f".clip-takes/{revision}/{key}")


def _selected(folder: Path) -> str | None:
    try:
        value = resolve_within(folder, "selected").read_text(encoding="ascii")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ValueError("Unreadable clip selection") from exc
    if not _TAKE.fullmatch(value):
        raise ValueError("Invalid clip selection")
    return value


def _recent(folder: Path) -> list[str]:
    if not folder.is_dir():
        return []
    rows = [(entry.stat(follow_symlinks=False).st_mtime_ns, entry.name[:-4])
            for entry in os.scandir(folder) if entry.is_file(follow_symlinks=False)
            and entry.name.endswith(".wav") and _TAKE.fullmatch(entry.name[:-4])]
    return [token for _, token in sorted(rows, reverse=True)]


def choices(job_dir: str, revision: int, language: str, cue: str) -> dict:
    folder = _folder(job_dir, revision, language, cue)
    tokens = _recent(folder)
    # Keep ZIP export strict. Only the picker can recover from a broken pin
    # without silently switching the user back to the latest render.
    try:
        selected = _selected(folder)
        unavailable = selected is not None and selected not in tokens
    except ValueError:
        # Older pickers compare selected to null for "Follow latest". An empty
        # string cannot match a take and keeps that option unpressed too.
        selected = ""
        unavailable = True
    return {"takes": tokens, "selected": selected, "revision": revision,
            "selection_unavailable": unavailable,
            "times": {t: (folder / (t + ".wav")).stat().st_mtime for t in tokens}}


def audio(job_dir: str, revision: int, language: str, cue: str, token: str) -> Path:
    if not _TAKE.fullmatch(token):
        raise ValueError("Invalid clip take")
    folder = _folder(job_dir, revision, language, cue)
    path = folder / (token + ".wav")
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError(token)
    return path


def selected_audio(job_dir: str, revision: int, language: str, cue: str) -> Path | None:
    token = _selected(_folder(job_dir, revision, language, cue))
    return audio(job_dir, revision, language, cue, token) if token else None


def _move_selection_directory(marker: Path) -> Path | None:
    # Only an explicit choice can move a damaged marker. Keep any contents.
    if marker.is_symlink() or not marker.is_dir():
        return None
    backup = Path(tempfile.mkdtemp(dir=marker.parent, prefix="invalid-selection-")) / marker.name
    return marker.rename(backup)


def choose(job_dir: str, revision: int, language: str, cue: str, token: str | None) -> None:
    folder = _folder(job_dir, revision, language, cue)
    marker = folder / "selected"
    if token is None:
        if _move_selection_directory(marker) is None:
            marker.unlink(missing_ok=True)
        _prune(folder)
        return
    audio(job_dir, revision, language, cue, token)
    fd, temp = tempfile.mkstemp(dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as handle:
            handle.write(token)
        backup = _move_selection_directory(marker)
        try:
            os.replace(temp, marker)
        except OSError:
            if backup is not None:
                backup.rename(marker)
            raise
    finally:
        Path(temp).unlink(missing_ok=True)
    _prune(folder)


def record(job_dir: str, revision: int, language: str, cue: str, token: str, source: str) -> None:
    if not _TAKE.fullmatch(token):
        raise ValueError("Invalid clip take")
    folder = _folder(job_dir, revision, language, cue)
    if not folder.parent.exists():
        # A source replacement invalidates all old cue identities. Clear their
        # recordings once, when the first take for the new revision arrives.
        folder.parent.mkdir(parents=True, exist_ok=True)
        for old in folder.parent.parent.iterdir():
            if old.name.isdecimal() and int(old.name) < revision and not old.is_symlink() and old.is_dir():
                shutil.rmtree(old, ignore_errors=True)
    folder.mkdir(exist_ok=True)
    path = folder / (token + ".wav")
    try:
        os.link(source, path)
    except FileExistsError:
        return
    except OSError:
        partial = folder / (token + ".part")
        try:
            with open(source, "rb") as src, partial.open("xb") as dest:
                shutil.copyfileobj(src, dest)
            os.replace(partial, path)
        finally:
            partial.unlink(missing_ok=True)
    _prune(folder)


def _prune(folder: Path) -> None:
    selected = _selected(folder)
    for old in _recent(folder)[_RECENT:]:
        if old != selected:
            (folder / (old + ".wav")).unlink(missing_ok=True)
