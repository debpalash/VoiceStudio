"""Bounded local artifact snapshots shared by model loading and recovery.

Standard library only: engines with their own environment load this file by path.
"""
from __future__ import annotations

import hashlib
import json
import os


def tree_fingerprint(path: str | None, *, max_entries: int = 5000) -> tuple:
    """Return relative filenames, sizes and mtimes; unreadable trees never match."""
    if not path:
        return (path,)
    files = []
    visited = 0
    try:
        def unreadable(error: OSError) -> None:
            raise error

        for root, dirs, names in os.walk(path, onerror=unreadable):
            visited += 1 + len(dirs) + len(names)
            if visited > max_entries:
                return (path, object())
            if any(os.path.islink(os.path.join(root, name)) for name in dirs):
                # os.walk does not enter a linked folder, so its files would
                # change unseen. Linked files are fine: stat follows them.
                return (path, object())
            for name in names:
                full = os.path.join(root, name)
                info = os.stat(full)
                files.append((os.path.relpath(full, path), info.st_size, info.st_mtime_ns))
    except OSError:
        return (path, object())
    return (path, tuple(sorted(files)))


def fingerprint_digest(fingerprint: tuple) -> str | None:
    """Digest of a readable tree, comparable across processes; None if unreadable."""
    if len(fingerprint) < 2 or not isinstance(fingerprint[1], tuple):
        return None
    return hashlib.sha256(json.dumps(fingerprint).encode()).hexdigest()


def model_proof(folder: str | None) -> dict:
    """What an engine process reports about the files it loaded; {} if unprovable."""
    real = os.path.realpath(folder) if folder else None
    digest = fingerprint_digest(tree_fingerprint(real)) if real else None
    return {"folder": real, "digest": digest} if digest else {}
