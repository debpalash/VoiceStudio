"""Fetch the packages an engine install could not finish, going on where it stopped.

uv starts a dropped download over, every time. A PyTorch wheel of several GB
then never arrives on a line that drops before it is complete. After such a
failure the packages that were in flight are fetched here instead, from the
same package index and checked against the hash that index lists. uv then finds
them in a local folder and does the rest of the install itself.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import logging
import os
import re
import time
import urllib.request
from collections.abc import Callable
from html.parser import HTMLParser
from pathlib import Path
from typing import NamedTuple, Optional
from urllib.parse import unquote, urljoin, urlsplit

from services import pinned_download

logger = logging.getLogger("omnivoice.resumable_wheels")

PYPI = "https://pypi.org/simple"
_LOOKUP_TIMEOUT_S = 30
_MAX_LISTING_BYTES = 32 * 1024 * 1024
# A line this slow still finishes some day; below it the server is as good as gone.
_MIN_BYTES_PER_S = 1024
_SLOW_WINDOW_S = 120.0


class Wheel(NamedTuple):
    url: str
    filename: str
    sha256: str
    size: int


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.hrefs += [value for name, value in attrs if name == "href" and value]


class _SafeRedirects(urllib.request.HTTPRedirectHandler):
    """The listing decides which hash is accepted: no hop may be readable or
    changeable on the way."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _usable(newurl):
            raise ValueError("a package index sent us to an address that is not plain https")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_SafeRedirects)


def _open(url: str, method: str = "GET"):
    if not _usable(url):
        raise ValueError("package indexes must be plain https addresses")
    request = urllib.request.Request(url, method=method, headers={
        "User-Agent": "VoiceStudio",
        "Accept": "application/vnd.pypi.simple.v1+json, text/html;q=0.5"})
    return _opener().open(request, timeout=_LOOKUP_TIMEOUT_S)


def _usable(url: str) -> bool:
    """https, and without a password, which only uv knows how to send."""
    parts = urlsplit(url)
    return parts.scheme == "https" and bool(parts.hostname) and "@" not in parts.netloc


def _listed(index: str, name: str) -> list[tuple[str, str, str, int]]:
    """``(url, file name, sha256, size or 0)`` of every file *index* has for *name*."""
    page = f"{index.rstrip('/')}/{name}/"
    with _open(page) as response:
        base = response.geturl() or page
        kind = response.headers.get("Content-Type") or ""
        body = response.read(_MAX_LISTING_BYTES)
    if "json" in kind:
        return [(urljoin(base, f["url"]), f["filename"], (f.get("hashes") or {}).get("sha256") or "",
                 int(f.get("size") or 0)) for f in json.loads(body)["files"]]
    links = _Links()
    links.feed(body.decode("utf-8", "replace"))
    found = []
    for href in links.hrefs:
        url, _, fragment = urljoin(base, href).partition("#")
        digest = fragment[len("sha256="):] if fragment.startswith("sha256=") else ""
        found.append((url, unquote(url.rsplit("/", 1)[-1]), digest, 0))
    return found


def _supported_tags(python: tuple[int, int]) -> dict:
    """What an environment of this Python accepts on this computer, best first."""
    from packaging import tags

    known = [*tags.cpython_tags(python), *tags.compatible_tags(python, f"cp{python[0]}{python[1]}")]
    return {tag: rank for rank, tag in reversed(list(enumerate(known)))}


def find_wheel(name: str, version: str, indexes: list[str], python: tuple[int, int]) -> Optional[Wheel]:
    """The file uv would take for ``name==version``, or None when it is not sure."""
    from packaging.utils import InvalidWheelFilename, parse_wheel_filename
    from packaging.version import InvalidVersion, Version

    ranks = _supported_tags(python)
    try:
        wanted = Version(version)
    except InvalidVersion:
        return None
    for index in filter(_usable, indexes):
        try:
            files = _listed(index, name)
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as exc:
            logger.info("package index %s has no usable list: %s", urlsplit(index).hostname, type(exc).__name__)
            continue
        best = None
        for url, filename, digest, size in files:
            try:
                _name, found, _build, tags = parse_wheel_filename(filename)
            except (InvalidWheelFilename, InvalidVersion):
                continue
            rank = min((ranks[tag] for tag in tags if tag in ranks), default=None)
            if (found != wanted or rank is None or not _usable(url)
                    or not re.fullmatch(r"[0-9a-f]{64}", digest)):
                continue
            if best is None or rank < best[0]:
                best = rank, Wheel(url, filename, digest, size)
        if best is None:
            continue
        wheel = best[1]
        if not wheel.size:
            try:
                with _open(wheel.url, "HEAD") as response:
                    wheel = wheel._replace(size=int(response.headers.get("Content-Length") or 0))
            except (OSError, ValueError, http.client.HTTPException):
                return None
        return wheel if wheel.size else None
    return None


def project_indexes(argv: list[str]) -> list[str]:
    """The indexes the engine's own project file names: uv takes PyTorch builds
    from there although the command line does not mention them."""
    import tomllib

    found: list[str] = []
    for flag, value in zip(argv, argv[1:]):
        if flag != "-e":
            continue
        try:
            project = tomllib.loads((Path(value.partition("[")[0]) / "pyproject.toml").read_text(encoding="utf-8"))
            found += [index["url"] for index in project["tool"]["uv"]["index"]]
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return found


def _paths(wheel: Wheel, folder: Path) -> tuple[Path, Path]:
    """The finished file and the folder of the unfinished one."""
    key = wheel.sha256[:16]
    return folder / key / wheel.filename, folder / ".parts" / key


def bytes_on_disk(wheel: Wheel, folder: Path) -> int:
    """How much of *wheel* a call of :func:`fetch` finds already written."""
    ready, parts = _paths(wheel, folder)
    for path in (ready, pinned_download.unfinished_path(parts, wheel.sha256)):
        try:
            return min(path.stat().st_size, wheel.size)
        except OSError:
            continue
    return 0


def fetch(wheel: Wheel, folder: Path, checkpoint: Callable[[], None],
          on_progress: Callable[[float], None]) -> Path:
    """The folder inside *folder* that holds *wheel* and nothing else.

    A later call goes on from what a failed one left.
    """
    ready, parts = _paths(wheel, folder)
    if ready.is_file():
        if ready.stat().st_size == wheel.size:
            with open(ready, "rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() == wheel.sha256:
                    return ready.parent
        ready.unlink()  # damaged: its space is needed for the new copy
    parts.mkdir(parents=True, exist_ok=True)
    window = [time.monotonic(), -1.0]

    def progress(share: float) -> None:
        checkpoint()
        now = time.monotonic()
        if window[1] < 0:
            window[1] = share
        elif now - window[0] >= _SLOW_WINDOW_S:
            if (share - window[1]) * wheel.size < _MIN_BYTES_PER_S * (now - window[0]):
                window[:] = [now, -1.0]
                raise OSError("the server sends next to nothing")
            window[:] = [now, share]
        on_progress(share)

    def wait() -> None:
        checkpoint()
        if window[1] < 0:
            window[0] = time.monotonic()

    with pinned_download.unfinished_file(parts, wheel.sha256, wheel.size) as part:
        pinned_download.download(wheel.url, str(part), wheel.sha256, wheel.size, progress, checkpoint=wait)
        ready.parent.mkdir(exist_ok=True)
        os.replace(part, ready)
    return ready.parent
