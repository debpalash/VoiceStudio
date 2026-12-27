"""ModelScope as the last source for a model Hugging Face cannot deliver.

Used only after huggingface.co and hf-mirror.com both failed, in automatic
endpoint mode, and only for models listed in ``config/model_files.json``: each
file there has the SHA-256 of the pinned Hugging Face revision, and a file with
any other content is refused. The files land where a Hugging Face download puts
them, so nothing else in the app can tell the difference. No account or token
is used. The list is written by ``scripts/export_model_files.py``.
"""
from __future__ import annotations

import asyncio
import contextlib
import errno
import fnmatch
import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, NamedTuple, Optional
from urllib.parse import quote

from services.hf_auth import CANONICAL_ENDPOINT

logger = logging.getLogger("omnivoice.modelscope")

FILES_PATH: Path = Path(__file__).resolve().parents[1] / "config" / "model_files.json"
HUB_HOSTS = (CANONICAL_ENDPOINT, "https://hf-mirror.com")
_BASE = "https://modelscope.cn/models"
_ROUNDS = 4  # tries per file; each goes on from the ranges already there
_RETRY_PAUSE_S = 3.0
_WRITER_POLL_S = 0.5
_DISK_RESERVE = 2 * 1024**3  # left free after a download an engine asked for

#: Models being written to the Hugging Face cache, by the Model Catalogue or for an
#: engine. One writer per model: two would share its partial files, and cancelling
#: one would remove what the other wrote.
writing: set[str] = set()
writing_lock = threading.Lock()
#: Models whose download the user cancelled in the Model Catalogue.
cancel_requested: set[str] = set()

# Not needed to load a model, and the files that most often differ or are absent.
_OPTIONAL = re.compile(r"(?:^|/)(?:\.gitattributes|\.gitignore|readme[^/]*)\Z|\.(?:md|png|jpe?g|gif|svg|webp)\Z", re.I)


#: Accounts that publish under another name there.
_OWNERS = {"OpenMOSS-Team": "openmoss", "openai": "AI-ModelScope", "csukuangfj": "pengzhendong"}

#: Files whose whole content is known from the hash; ModelScope may lack them.
_TRIVIAL = {hashlib.sha256(body).hexdigest(): body for body in (b"", b"{}", b"{}\n")}


class ModelFile(NamedTuple):
    path: str
    size: int
    etag: str  # the name of the blob in the Hugging Face cache
    sha256: str


def is_optional(path: str) -> bool:
    return bool(_OPTIONAL.search(path))


def repo_name(repo_id: str) -> str:
    """What ModelScope calls this Hugging Face repository."""
    owner, _, name = repo_id.partition("/")
    return f"{_OWNERS.get(owner, owner)}/{name}"


def file_url(repo_id: str, path: str) -> str:
    return f"{_BASE}/{repo_name(repo_id)}/resolve/master/{quote(path)}"


def trivial(sha256: str) -> Optional[bytes]:
    return _TRIVIAL.get(sha256)


def files_for(repo_id: str, revision: str, allow_patterns=None) -> list[ModelFile]:
    """The files ModelScope can deliver for this exact revision; [] for none."""
    try:
        entry = json.loads(FILES_PATH.read_text(encoding="utf-8")).get(repo_id)
    except (OSError, UnicodeError, ValueError):
        logger.warning("The ModelScope file list could not be read")
        return []
    if not entry or entry["revision"] != revision:
        return []
    patterns = [allow_patterns] if isinstance(allow_patterns, str) else list(allow_patterns or ())
    # Listed for these patterns only, because other files there differ: the rest
    # must never be taken for the whole model.
    only = entry.get("only")
    if only and (not patterns or not set(patterns) <= set(only)):
        return []
    patterns = [p + "*" if p.endswith("/") else p for p in patterns]  # as huggingface_hub reads them
    return [
        ModelFile(path, *facts) for path, facts in entry["files"].items()
        if not patterns or any(fnmatch.fnmatch(path, p) for p in patterns)
    ]


def bytes_to_fetch(files: list[ModelFile], blobs_dir: str) -> int:
    """What still has to be written: not finished files, nor the space their
    partial files already take (POSIX partials may be sparse)."""
    total = 0
    for file in files:
        blob = os.path.join(blobs_dir, file.etag)
        if os.path.exists(blob):
            continue
        held = 0
        try:
            info = os.stat(blob + ".part")
            blocks = getattr(info, "st_blocks", None)
            held = info.st_size if blocks is None else min(info.st_size, blocks * 512)
        except OSError:
            pass  # nothing kept from an earlier try
        total += max(0, file.size - held)
    return total


def allowed() -> bool:
    """Only where the app picks the server: never over a chosen endpoint or offline."""
    from services import endpoint_race

    if any((os.environ.get(k) or "").strip().upper() in {"1", "ON", "YES", "TRUE"}
           for k in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")):
        return False
    return endpoint_race.mode() == "auto"


def hub_blocked() -> bool:
    """True when a short probe reaches neither Hugging Face address."""
    from services import endpoint_race

    with ThreadPoolExecutor(len(HUB_HOSTS)) as pool:
        return not any(r.reachable for r in pool.map(endpoint_race.probe_endpoint, HUB_HOSTS))


def fetch(
    repo_id: str, files: list[ModelFile], destination: Callable[[ModelFile], str], *,
    cancelled: Callable[[], bool] = lambda: False,
    on_bytes: Optional[Callable[[str, int], None]] = None,
    on_resume: Optional[Callable[[str, int], None]] = None,
) -> None:
    """Download *files*, each to ``destination(file)``, checked by SHA-256.

    A file already there is kept only if the caller's *destination* says so by
    naming a path that exists; callers name files by content or check them.
    Raises ``segmented_download.DownloadCancelled`` on a cancel.
    """
    from core.failure import is_disk_full_error
    from services.segmented_download import (
        DownloadCancelled, DownloadIntegrityError, segmented_download,
    )

    for file in files:
        if cancelled():
            raise DownloadCancelled()
        dest = destination(file)
        if os.path.exists(dest):
            continue
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        body = trivial(file.sha256)
        if body is not None:
            Path(dest + ".part").write_bytes(body)
            os.replace(dest + ".part", dest)  # never a half-written file under its name
            continue
        for attempt in range(1, _ROUNDS + 1):
            try:
                asyncio.run(segmented_download(
                    file_url(repo_id, file.path), dest,
                    expected_size=file.size, expected_etag=file.sha256,
                    on_bytes=(lambda n, p=file.path: on_bytes(p, n)) if on_bytes else None,
                    on_resume=(lambda n, p=file.path: on_resume(p, n)) if on_resume else None,
                    cancel_check=cancelled,
                ))
                break
            except (DownloadCancelled, DownloadIntegrityError):
                raise
            except Exception as exc:
                if attempt == _ROUNDS or is_disk_full_error(exc):
                    raise
                logger.info("ModelScope download of %s stopped (%s); try %d of %d",
                            file.path, type(exc).__name__, attempt + 1, _ROUNDS)
                end = time.monotonic() + _RETRY_PAUSE_S * attempt
                while time.monotonic() < end:
                    if cancelled():
                        raise DownloadCancelled() from exc
                    time.sleep(0.25)
    if cancelled():
        raise DownloadCancelled()  # nothing is put to use after a cancel


def fill_snapshot(repo_id: str, revision: str, files: list[ModelFile], **fetching) -> str:
    """The same cache folder a Hugging Face download makes, filled from ModelScope.

    Finished files and ranges the segmented downloader left there are used.
    *fetching* goes to :func:`fetch`. Returns the snapshot folder.
    """
    from huggingface_hub import constants as hub
    from core.path_security import contained_child
    from services.hf_cache_repair import create_cache_pointer, repo_cache_dir

    repo_dir = repo_cache_dir(repo_id, hub.HF_HUB_CACHE)
    blobs_dir, snap_dir, refs_dir = (
        os.path.join(repo_dir, *parts) for parts in (("blobs",), ("snapshots", revision), ("refs",)))
    for folder in (blobs_dir, snap_dir, refs_dir):
        os.makedirs(folder, exist_ok=True)
    fetch(repo_id, files, lambda f: str(contained_child(blobs_dir, f.etag)), **fetching)
    # Before the files: complete files without it would look finished, yet an
    # engine that asks for the default revision would not find them.
    ref_path = os.path.join(refs_dir, "main")
    with open(ref_path + ".tmp", "w", encoding="ascii") as f:
        f.write(revision)
    os.replace(ref_path + ".tmp", ref_path)
    for file in files:
        pointer = str(contained_child(snap_dir, file.path))
        os.makedirs(os.path.dirname(pointer), exist_ok=True)
        if not os.path.exists(pointer):
            if os.path.lexists(pointer):
                os.remove(pointer)  # a link to nowhere, left by an earlier install
            create_cache_pointer(str(contained_child(blobs_dir, file.etag)), pointer)
    return snap_dir


@contextlib.contextmanager
def _sole_writer(repo_id: str, on_progress: Callable[[], None], cancelled: Callable[[], bool]):
    """Hold *repo_id* once a Model Catalogue install of it has ended."""
    from services.segmented_download import DownloadCancelled

    while True:
        if cancelled():
            raise DownloadCancelled()
        with writing_lock:
            if repo_id not in writing:
                # Meant for an earlier download. Before the model is listed: from
                # then on a Cancel is meant for this one.
                cancel_requested.discard(repo_id)
                writing.add(repo_id)
                break
        on_progress()
        time.sleep(_WRITER_POLL_S)
    try:
        yield
    finally:
        with writing_lock:
            writing.discard(repo_id)
            cancel_requested.discard(repo_id)


def fill_missing(
    models: list[tuple[str, str]], on_progress: Callable[[], None],
    cancelled: Callable[[], bool] = lambda: False,
) -> bool:
    """Bring *models* (repository, revision) into the Hugging Face cache for an
    engine that could not download them. True when something new arrived.

    Only when neither Hugging Face address answers and every model is listed.
    Raises ``segmented_download.DownloadCancelled`` on a cancel.
    """
    from huggingface_hub import constants as hub
    from services.hf_cache_repair import repo_cache_dir

    wanted = [(repo, revision, files_for(repo, revision)) for repo, revision in models]
    if not wanted or not all(files for *_, files in wanted) or not allowed():
        return False

    def present(repo: str, revision: str, files: list[ModelFile]) -> bool:
        snapshot = os.path.join(repo_cache_dir(repo, hub.HF_HUB_CACHE), "snapshots", revision)
        return all(os.path.isfile(os.path.join(snapshot, f.path)) for f in files)

    arrived = False
    for repo, revision, files in wanted:
        if present(repo, revision, files):
            continue

        def stopped(repo=repo) -> bool:
            # Asked between chunks, also while a finished file is checked: a sign of life.
            on_progress()
            return cancelled() or repo in cancel_requested

        with _sole_writer(repo, on_progress, cancelled):
            if present(repo, revision, files):
                arrived = True  # the install this waited for brought it
                continue
            # Asked here, as the wait or the model before may have taken long.
            if not allowed() or not hub_blocked():
                return arrived
            os.makedirs(hub.HF_HUB_CACHE, exist_ok=True)
            needed = bytes_to_fetch(files, os.path.join(repo_cache_dir(repo, hub.HF_HUB_CACHE), "blobs"))
            if shutil.disk_usage(hub.HF_HUB_CACHE).free < needed + _DISK_RESERVE:
                raise OSError(errno.ENOSPC, "No space left on device for this model")
            logger.info("Hugging Face and its mirror do not answer; getting %s from ModelScope", repo)
            fill_snapshot(repo, revision, files, cancelled=stopped,
                          on_bytes=lambda _path, _count: on_progress())
            arrived = True
    return arrived
