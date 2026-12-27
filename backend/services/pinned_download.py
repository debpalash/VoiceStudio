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
from collections.abc import Callable
from urllib.error import URLError

from core.failure import is_disk_full_error
from core.scrub import scrub_text

logger = logging.getLogger("omnivoice.pinned_download")

_DOWNLOAD_TIMEOUT_S = 30  # per-read socket timeout; downloads stream in chunks
_CHUNK = 256 * 1024
_DOWNLOAD_ROUNDS = 3  # every source gets this many tries, resuming each time
_RETRY_PAUSE_S = 3.0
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

    A dropped connection goes on where it stopped, and *mirrors* (the same file
    elsewhere) take over when a source is blocked or crawls. The pinned hash
    decides what is accepted, whichever source sent it. *on_progress* gets the
    finished share, 0 to 1. *checkpoint* is called before every try and during
    the waits between them; what it raises ends the download. A full disk is raised at once. urllib honors the HTTP(S)_PROXY env vars, so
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

    for attempt in range(_DOWNLOAD_ROUNDS):
        if attempt:
            for _ in range(int(_RETRY_PAUSE_S * attempt)):
                checkpoint()
                time.sleep(1)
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
