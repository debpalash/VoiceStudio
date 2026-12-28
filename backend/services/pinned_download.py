"""Download one file whose SHA-256 is known, from more than one server.

Used by the media tools and the audio.cpp runtime. The pinned hash decides what
is accepted, so a second server can only deliver the same file or nothing.
"""
from __future__ import annotations

import hashlib
import http.client
import logging
import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.error import URLError

from core.failure import is_disk_full_error
from core.scrub import scrub_text

logger = logging.getLogger("omnivoice.pinned_download")

_DOWNLOAD_TIMEOUT_S = 30  # per-read socket timeout; downloads stream in chunks
_CHUNK = 256 * 1024
_DOWNLOAD_ROUNDS = 3  # every source gets this many tries, resuming each time
_RETRY_PAUSE_S = 3.0
#: A connection that added this much before it dropped does not use up a try.
_WORTHWHILE_BYTES = 256 * 1024
_UNFINISHED = ".unfinished-"
#: Below this for a whole window, a source is left for one not tried yet.
_MIN_BYTES_PER_S = 50 * 1024
_SLOW_WINDOW_S = 30.0
#: The GitHub proxy setup already uses for Python (runtime-project.ts), for
#: networks where github.com is blocked or crawls.
_GITHUB_PROXY = "https://gh-proxy.com/"


_LOCAL_ERRORS = (PermissionError, FileNotFoundError)


def disk_is_full(error: Exception) -> bool:
    """This computer's disk, not a server that words its own trouble like that."""
    return (isinstance(error, OSError) and not isinstance(error, URLError)
            and is_disk_full_error(error))


def github_mirrors(url: str) -> tuple[str, ...]:
    """The same GitHub file through the proxy."""
    return (_GITHUB_PROXY + url,) if url.startswith("https://github.com/") else ()


def unfinished_path(folder: str | os.PathLike, sha256: str, suffix: str = "") -> Path:
    """Where :func:`unfinished_file` keeps what a failed download fetched."""
    return Path(folder) / f"{_UNFINISHED}{sha256[:16]}{suffix}"


def unfinished_bytes(folder: str | os.PathLike, sha256: str) -> int:
    """How much of the file :func:`unfinished_file` would go on from is there."""
    from filelock import FileLock, Timeout

    path = unfinished_path(folder, sha256)
    try:
        if not path.is_file():
            return 0
        with FileLock(path.with_name(f"{path.name}.lock"), timeout=0):
            return path.stat().st_size
    except (OSError, Timeout):
        # Unreadable, or another running copy writes there: we start a file of our own.
        return 0


@contextmanager
def unfinished_file(folder: str | os.PathLike, sha256: str, size: int, suffix: str = "") -> Iterator[Path]:
    """Where to download the file with this hash, so a later try can go on.

    What a failed download fetched stays in *folder*. It is removed when the
    block ends with all *size* bytes there, is cancelled, or finds the disk full.
    """
    import uuid

    from filelock import FileLock, Timeout

    folder = Path(folder)
    name = f"{_UNFINISHED}{sha256[:16]}"
    _sweep_other_versions(folder, name)
    path, lock = unfinished_path(folder, sha256, suffix), FileLock(folder / f"{name}.lock")
    try:
        lock.acquire(timeout=0)
    except Timeout:
        # Another running copy of the app writes there: use a file of our own.
        path = folder / f"{name}-{uuid.uuid4().hex}{suffix}"
    keep = False
    try:
        yield path
    except (OSError, RuntimeError, ValueError, http.client.HTTPException) as exc:
        causes = [exc, exc.__cause__]
        keep = (lock.is_locked and path.exists() and path.stat().st_size < size
                and not any(isinstance(c, Exception) and disk_is_full(c) for c in causes))
        raise
    finally:
        if not keep:
            _remove(path)
        lock.release()


def _sweep_other_versions(folder: Path, name: str) -> None:
    """Remove what other versions left, unless one is being downloaded now.

    Lock files stay: removing one that is in use would let two writers in.
    """
    from filelock import FileLock, Timeout

    stem = len(name)
    for other in {old.name[:stem] for old in folder.glob(f"{_UNFINISHED}*")} - {name}:
        leftovers = [old for old in folder.glob(f"{other}*") if old.suffix != ".lock"]
        if not leftovers:
            continue
        lock = FileLock(folder / f"{other}.lock")
        try:
            lock.acquire(timeout=0)
        except (Timeout, OSError):
            continue
        try:
            for old in leftovers:
                _remove(old)
        finally:
            lock.release()


def _remove(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.warning("pinned download: a leftover file could not be removed")


class _SourceTooSlow(OSError):
    """This source crawls while another one has not been tried yet."""


class _WrongFile(RuntimeError):
    """This source does not have the pinned file (a sign-in or block page, say)."""


def _size_mismatch(got: int, expected: int) -> str:
    return f"download size mismatch: got {got}, expected {expected}"


def _fetch(url: str, dest_path: str, expected_size: int | None,
           on_progress: Callable[[float], None], *, patient: bool) -> int:
    """Stream *url* to *dest_path*, going on from the bytes already there.

    Returns how many bytes were there before.
    """
    import urllib.request

    have = os.path.getsize(dest_path) if expected_size and os.path.exists(dest_path) else 0
    if expected_size and have >= expected_size:
        have = 0  # nothing to go on from: this copy was already checked and refused
    headers = {"User-Agent": "VoiceStudio"}
    if have:
        headers["Range"] = f"bytes={have}-"
    with urllib.request.urlopen(  # nosec B310 -- download accepts https only
            urllib.request.Request(url, headers=headers), timeout=_DOWNLOAD_TIMEOUT_S) as resp:
        if have and getattr(resp, "status", 200) != 206:
            have = 0  # the server sent the whole file again
        length = int(resp.headers.get("Content-Length") or 0)
        if expected_size and length and have + length != expected_size:
            # Before writing: another source goes on from these bytes.
            raise _WrongFile(_size_mismatch(have + length, expected_size))
        start, total = have, expected_size or length
        window_start, window_bytes = time.monotonic(), 0
        with open(dest_path, "ab" if have else "wb") as f:
            # read1: what has arrived, so a trickle cannot hide inside one read.
            while chunk := resp.read1(_CHUNK):
                if expected_size and have + len(chunk) > expected_size:
                    raise _WrongFile(_size_mismatch(have + len(chunk), expected_size))
                f.write(chunk)
                have += len(chunk)
                window_bytes += len(chunk)
                if total:
                    on_progress(min(have / total, 1.0))
                elapsed = time.monotonic() - window_start
                if elapsed >= _SLOW_WINDOW_S:
                    speed = window_bytes / max(elapsed, 0.001)
                    if not patient and speed < _MIN_BYTES_PER_S:
                        raise _SourceTooSlow(f"only {speed / 1024:.0f} KB/s")
                    window_start, window_bytes = time.monotonic(), 0
    return start


def download(url: str, dest_path: str, expected_sha256: str, expected_size: int | None,
             on_progress: Callable[[float], None], *, mirrors: tuple[str, ...] = (),
             checkpoint: Callable[[], None] = lambda: None) -> None:
    """Download *url* to *dest_path* and check it; raise when no source delivers.

    A dropped connection goes on where it stopped, for as long as each one brings
    the file further, and *mirrors* (the same file
    elsewhere) take over when a source is blocked or crawls. The pinned hash
    decides what is accepted, whichever source sent it. *on_progress* gets the
    finished share, 0 to 1. *checkpoint* is called before every try and during
    the waits between them; what it raises ends the download. A full disk is
    raised at once. urllib honors the HTTP(S)_PROXY env vars, so
    restricted-network users' proxy settings apply.
    """
    from urllib.parse import urlsplit

    sources = [url, *mirrors]
    if not all(source.startswith("https://") for source in sources):
        raise ValueError("pinned downloads must be https")
    failure: Exception = RuntimeError("download failed")

    def note(error: Exception) -> None:
        """Keep what to report: a file this computer refused outranks what any
        server did later. It may only be scanned right now, so tries go on."""
        nonlocal failure
        if not isinstance(failure, _LOCAL_ERRORS):
            failure = error

    def pause(rounds: int) -> None:
        for _ in range(int(_RETRY_PAUSE_S * rounds)):
            checkpoint()
            time.sleep(1)

    # The most this file ever held: starting over must not count as progress.
    furthest = os.path.getsize(dest_path) if os.path.exists(dest_path) else 0

    def got_further() -> bool:
        nonlocal furthest
        size = os.path.getsize(dest_path) if os.path.exists(dest_path) else 0
        gained, furthest = size - furthest, max(size, furthest)
        return gained >= _WORTHWHILE_BYTES

    for attempt in range(_DOWNLOAD_ROUNDS):
        pause(attempt)
        queue = list(sources)
        while queue:
            checkpoint()
            source = queue.pop(0)
            host = urlsplit(source).hostname
            try:
                # Only the first look at a source with another one left is impatient.
                patient = attempt > 0 or source == sources[-1]
                start = _fetch(source, dest_path, expected_size, on_progress, patient=patient)
                size = os.path.getsize(dest_path)
                if expected_size is not None and size < expected_size:
                    note(RuntimeError(_size_mismatch(size, expected_size)))
                    logger.warning("pinned download: %s closed the connection early", host)
                    if got_further():
                        pause(1)
                        queue.insert(0, source)
                    continue
                with open(dest_path, "rb") as f:
                    digest = hashlib.file_digest(f, "sha256").hexdigest()
                if digest == expected_sha256:
                    return
                os.remove(dest_path)
            except _WrongFile as exc:
                note(exc)
                sources.remove(source)
                logger.warning("pinned download: %s does not have the pinned file: %s", host, exc)
                continue
            except (OSError, http.client.HTTPException, ValueError) as exc:
                # URLError, timeouts, resets, headers that make no sense.
                if disk_is_full(exc):
                    raise
                note(exc)
                logger.warning("pinned download: %s stopped: %s", host, scrub_text(str(exc)))
                if got_further() and not isinstance(exc, _SourceTooSlow):
                    pause(1)
                    queue.insert(0, source)
                continue
            if start:
                queue.insert(0, source)  # the first part may be another source's: all of it from here
            else:
                sources.remove(source)  # all of it came from here: never the right file
            note(RuntimeError("download checksum mismatch — refusing to install"))
            logger.warning("pinned download: %s sent a file that is not the pinned one", host)
        if not sources:
            break
    raise failure
