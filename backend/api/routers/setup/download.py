"""Model download and deletion endpoints.

Extracted from the monolithic ``setup.py``.

- ``GET  /setup/download-stream``  — SSE for HF tqdm progress
- ``POST /models/install``         — start background model download
- ``DELETE /models/{repo_id}``     — remove cached model from disk
"""
from __future__ import annotations

import asyncio
import errno
import json
import logging
import os
import re
import sys
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from api.dependencies import require_admin, require_consumer
from core import prefs
from core.failure import is_disk_full_error, is_hf_connectivity_error
from core.path_security import UnsafePath, contained_child, safe_relative_path
from services.hf_auth import token_for_endpoint
from services import modelscope_source as _modelscope
from services.hf_cache_repair import create_cache_pointer as _create_cache_pointer
from services.hf_revisions import revision_for
from services.segmented_download import AcceleratorUnavailable, DownloadIntegrityError
from core.url_safety import UnsafeURLError
from core.scrub import scrub_text
from utils import hf_progress
from utils import download_aggregator
# Weight floors and package files live in ``services/model_catalogue.py`` (via
# ``models.py``), so install-time validation here, the first-run install-state
# detector (#622), and load-time repair share one set of floors.
from services.model_cache_files import unlink_package_file
from services.model_catalogue import _package_files, catalogue_entry

from .models import (
    KNOWN_MODELS,
    invalidate_cache,
    model_key,
    shares_repo,
    _snapshot_dirs,
    snapshot_is_complete,
    disk_full_message,
    disk_space_error,
)

logger = logging.getLogger("omnivoice.setup.download")
router = APIRouter()

# Cooldown: prevent rapid re-install after a failure. Maps repo_id → last_fail_time.
_install_cooldowns: dict[str, float] = {}
# Last classified failure per repo. The SSE stream carries the same detail live;
# retaining it here keeps recovery useful after navigation or renderer reconnect.
_install_failures: dict[str, dict] = {}
_COOLDOWN_SECS = 60.0
# Evict cooldown entries older than this so the dict can't grow unbounded across
# a long-lived process (MM2-06). Anything past the cooldown window is dead state.
_COOLDOWN_TTL_SECS = 3600.0


def _sweep_cooldowns(now: float) -> None:
    """Drop cooldown entries older than the TTL (MM2-06). Keeps the dict bounded
    — without this it accumulated one entry per ever-failed repo forever."""
    stale = [k for k, t in _install_cooldowns.items() if (now - t) > _COOLDOWN_TTL_SECS]
    for k in stale:
        _install_cooldowns.pop(k, None)
        _install_failures.pop(k, None)
    stale_failures = [
        repo_id
        for repo_id, failure in _install_failures.items()
        if (now - float(failure.get("failed_at") or 0)) > _COOLDOWN_TTL_SECS
    ]
    for repo_id in stale_failures:
        _install_failures.pop(repo_id, None)


def clear_install_cooldowns() -> None:
    """Reset every install cooldown. Called when the HF endpoint changes
    (PUT /hf-mirror): the cooldown exists to stop hammering a network that
    just failed, but switching endpoints changes that situation — the user's
    very next action is "retry the failed download on the new mirror", and a
    429 there would dead-end the wizard's switch-and-retry flow."""
    _install_cooldowns.clear()
    _install_failures.clear()

# Repo_ids the user asked to cancel (FDL-11). The install worker observes the
# flag at every boundary it controls AND inside the transfer itself: the
# segmented downloader polls it between chunks, and snapshot_download gets a
# tqdm class whose update() raises once the flag is set, so an in-flight file
# stops at its next chunk instead of running to completion. A cancelled
# install then rolls the cache back (services.hf_cache_rollback).
_cancelled = _modelscope.cancel_requested

# Bytes the segmented downloader has checkpointed per repo. An attempt that
# raises this and then loses the network is not counted against the install.
_kept_bytes: dict[str, int] = {}
# The file each repo's segmented download is part-way through: its progress bar
# goes when its partial does.
_unfinished_file: dict[str, str] = {}

# One worker per repo. Repeated clicks and feature-level recovery can converge
# on the same install; starting a second snapshot_download against the same HF
# cache is wasteful and can corrupt the user-visible progress stream.
# Shared with the download an engine asks for on first use.
_active_installs = _modelscope.writing
_active_installs_lock = _modelscope.writing_lock
_install_tasks: set[asyncio.Task] = set()
#: Running warm-ups; shutdown cancels them before it unloads models.
_warm_ups: set[asyncio.Task] = set()
_install_tasks_by_repo: dict[str, asyncio.Task] = {}

from core import activity as _activity  # noqa: E402

_activity.register_probe("model-downloads", lambda: bool(_active_installs or _install_tasks))


def _download_max_workers() -> int:
    """Parallel-FILES worker count for snapshot_download (FDL-02). Default 8 —
    don't crank it: Xet already parallelises *within* each file via concurrent
    byte-range gets, so a high count just multiplies buffer pressure. Override
    via prefs / OMNIVOICE_DOWNLOAD_MAX_WORKERS for power users."""
    raw = prefs.resolve("download_max_workers", env="OMNIVOICE_DOWNLOAD_MAX_WORKERS", default=8)
    try:
        return max(1, int(raw))
    except (TypeError, ValueError):
        return 8


def _download_endpoint(gated: bool = False) -> "str | None":
    """Optional HF endpoint override, per-call ``endpoint=`` rather than a
    process-wide HF_ENDPOINT mutation. Explicit configuration (FDL-10 mirror
    path: HF_ENDPOINT env / ``hf_endpoint`` pref / Settings) always wins; when
    nothing was chosen, the automatic endpoint selection's cached pick applies
    (services.endpoint_race — probe-based, cached, never probes here). A
    mirror routes through the classic LFS path (no Xet) — documented in
    docs/downloading-models.md. A gated repository needs the token, so it
    ignores an automatically picked mirror (only an explicit one applies)."""
    from services import endpoint_race
    return endpoint_race.download_endpoint(gated=gated)


def apply_xet_env() -> None:
    """Apply opt-in Xet tuning knobs to the environment before a download
    (FDL-04). Both default OFF; env wins over the prefs store. high-performance
    can *hurt* low-RAM machines (needs lots of RAM/bandwidth); HDD-sequential
    avoids parallel-write thrash on spinning disks. Idempotent."""
    import os as _os
    high_perf = prefs.resolve("xet_high_performance", env="HF_XET_HIGH_PERFORMANCE", default=False)
    if _truthy(high_perf):
        _os.environ["HF_XET_HIGH_PERFORMANCE"] = "1"
    hdd_seq = prefs.resolve("xet_hdd_sequential_write", env="HF_XET_RECONSTRUCT_WRITE_SEQUENTIALLY", default=False)
    if _truthy(hdd_seq):
        _os.environ["HF_XET_RECONSTRUCT_WRITE_SEQUENTIALLY"] = "1"


def _truthy(v) -> bool:
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in {"1", "true", "yes", "on"}


class _InstallCancelled(Exception):
    """Raised inside the install worker when the user cancels (FDL-11)."""


def compute_plan(plan_files) -> dict:
    """Summarise a snapshot_download(dry_run=True) result into the install_plan
    payload (FDL-05): total bytes, bytes already cached (skipped), bytes that
    will actually download, and file counts. ``will_download`` defaults to
    ``not is_cached`` for forward-compat with older DryRunFileInfo shapes."""
    total = sum(int(getattr(f, "file_size", 0) or 0) for f in plan_files)
    cached = sum(
        int(getattr(f, "file_size", 0) or 0)
        for f in plan_files if getattr(f, "is_cached", False)
    )
    will = [
        f for f in plan_files
        if getattr(f, "will_download", not getattr(f, "is_cached", False))
    ]
    to_dl = sum(int(getattr(f, "file_size", 0) or 0) for f in will)
    n_files = len(plan_files)
    n_cached = sum(1 for f in plan_files if getattr(f, "is_cached", False))
    return {
        "total_bytes": total,
        "cached_bytes": cached,
        "to_download_bytes": to_dl,
        "n_files": n_files,
        "n_cached": n_cached,
    }


def _segmented_enabled() -> bool:
    """IDM-style multi-connection accelerator (FDL-09), default **ON**. The app
    forces the legacy-LFS path (HF_HUB_DISABLE_XET=1) for clear progress, but that
    path is single-stream and slow — this restores parallel byte-range speed AND
    real live progress. Unsupported transfers can fall back to snapshot_download;
    integrity and destination-policy refusals stop the install. Default-on so first-run downloads are
    fast out of the box (pairs with an HF token for higher rate limits); set
    OMNIVOICE_SEGMENTED_DOWNLOAD=0 to force the single-stream path."""
    return _truthy(prefs.resolve(
        "segmented_downloader", env="OMNIVOICE_SEGMENTED_DOWNLOAD", default=True,
    ))


def _xet_active() -> bool:
    """True only when hf_xet is installed AND not disabled. The app sets
    HF_HUB_DISABLE_XET=1 by default, so this is normally False — which is when
    the segmented accelerator pays off."""
    import importlib.util
    if importlib.util.find_spec("hf_xet") is None:
        return False
    return os.environ.get("HF_HUB_DISABLE_XET", "").strip().lower() not in {"1", "true", "yes", "on"}


def _hub_repo_of(key: str) -> str:
    """Hub repository a catalogue identity downloads from."""
    model = next((m for m in KNOWN_MODELS if model_key(m) == key), None)
    return model["repo_id"] if model else key


def _repo_cancelled(repo_id: str) -> bool:
    return repo_id in _cancelled


def _cancellable_tqdm_class(repo_id: str) -> type:
    """A tqdm class that aborts the transfer feeding it once ``repo_id`` is
    cancelled.

    snapshot_download runs each file in a worker thread that nothing outside
    can interrupt, but every downloaded chunk passes through the progress bar
    (huggingface_hub routes per-file bars into the tqdm_class instances), so
    raising from ``update()`` stops each file at its next chunk. The file
    thread-map bar raises too, which cancels files that have not started. The
    base keeps the app's progress-emitting subclass when it is installed.
    """
    base = hf_progress.tracked_tqdm_class()
    if base is None:
        from huggingface_hub.utils import tqdm as base  # type: ignore[no-redef]

    class _CancellableTqdm(base):  # type: ignore[misc,valid-type]
        def update(self, n=1):
            if _repo_cancelled(repo_id):
                raise _InstallCancelled()
            return super().update(n)

    return _CancellableTqdm


def _sleep_unless_cancelled(repo_id: str, seconds: float) -> None:
    """Retry backoff that a cancel interrupts within a quarter second."""
    deadline = time.monotonic() + max(0.0, seconds)
    while True:
        if _repo_cancelled(repo_id):
            raise _InstallCancelled()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(0.25, remaining))


# Hub etags name blob files: a git blob SHA-1 or an LFS SHA-256, nothing else.
_ETAG_RE = re.compile(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}")
_COMMIT_RE = re.compile(r"[0-9a-f]{40}")


def _count_kept(repo_id: str, size: int) -> None:
    _kept_bytes[repo_id] = _kept_bytes.get(repo_id, 0) + size


def _is_interrupted_transfer(exc: BaseException) -> bool:
    """A connection that dropped or stalled. httpx often words these with an
    empty message or "Server disconnected", which no text signature matches."""
    import httpx

    return isinstance(exc, (
        httpx.TimeoutException, httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError,
    ))


def _is_temporary_network_error(exc: BaseException) -> bool:
    """Failures worth resuming once bytes have been kept: the network or the
    server was working moments ago. Settled HTTP answers stay settled."""
    import httpx

    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status in (408, 429) or status >= 500
    if isinstance(exc, httpx.TransportError):
        return True
    return is_hf_connectivity_error(str(exc))


def _reusable_partial_bytes(
    repo_id: str, *, revision: str, endpoint: "str | None", token,
    allow_patterns: "list[str] | None" = None,
) -> int:
    """Disk already taken by partials that installing *revision* resumes.

    Leftovers of another revision have other blob names and are not reused, nor
    are those of files outside *allow_patterns*, so they earn no credit; neither does anything when the names are unknown.
    POSIX files may be sparse; NTFS allocates the full size.
    """
    from huggingface_hub import HfApi
    from huggingface_hub import constants as _C
    from huggingface_hub.file_download import repo_folder_name
    from huggingface_hub.utils import filter_repo_objects

    blobs = os.path.join(_C.HF_HUB_CACHE, repo_folder_name(repo_id=repo_id, repo_type="model"), "blobs")
    total = 0
    try:
        partials = [name for name in os.listdir(blobs) if name.endswith(".part")]
        if not partials:
            return 0
        listing = HfApi(endpoint=endpoint, token=token).repo_info(
            repo_id, repo_type="model", revision=revision, files_metadata=True)
        wanted = {f"{(s.lfs.sha256 if s.lfs else s.blob_id)}.part"
                  for s in filter_repo_objects(
                      listing.siblings or [], allow_patterns=allow_patterns, key=lambda s: s.rfilename)}
        for name in partials:
            # Beside its finished blob a partial is stale: that file is not fetched again.
            if name in wanted and not os.path.exists(os.path.join(blobs, name[: -len(".part")])):
                info = os.stat(os.path.join(blobs, name))
                blocks = getattr(info, "st_blocks", None)
                total += info.st_size if blocks is None else min(info.st_size, blocks * 512)
    except Exception:  # noqa: BLE001 — unknown means no credit, never a failed install
        logger.info("could not tell which partial files of %s are reusable", repo_id, exc_info=True)
        return 0
    return total


def _segmented_snapshot(
    repo_id: str, *, endpoint: "str | None", revision: str, allow_patterns: "list[str] | None" = None,
) -> str:
    """Fetch a repo (or the files *allow_patterns* select) via the segmented downloader into the HF
    cache, mirroring hf_hub_download's blob+snapshot+refs layout so the result
    is indistinguishable from snapshot_download (FDL-09) — keeping /models
    install-state, is_cached, and delete working. Feeds real bytes to the
    aggregator. The caller can fall back to snapshot_download for unsupported
    transfers, but a verified integrity failure must stop the install.
    """
    import asyncio as _asyncio
    from huggingface_hub import HfApi, constants as _C
    from huggingface_hub.file_download import (
        hf_hub_url, get_hf_file_metadata, repo_folder_name,
    )
    from huggingface_hub.utils import filter_repo_objects
    from services.segmented_download import DownloadCancelled, segmented_download
    from services.token_resolver import resolve as _resolve_token

    # resolve() yields a record, not a string: unwrap it so every consumer
    # below sees a bearer string or a real None. Mirrors get False, never a token.
    _record = _resolve_token()
    _bearer = getattr(_record, "token", None) if _record else None
    hub_token = token_for_endpoint(endpoint, _bearer)
    token = hub_token or None
    api = HfApi(endpoint=endpoint, token=hub_token)
    info = api.repo_info(repo_id, repo_type="model", revision=revision)
    commit = info.sha
    files = [s.rfilename for s in (info.siblings or [])]
    if commit != revision or not files or not _COMMIT_RE.fullmatch(str(commit)):
        raise RuntimeError("repo_info returned no commit/siblings")
    # File names and etags come from the endpoint. Validate every one before
    # touching the disk; any refusal raises so the caller falls back to
    # snapshot_download, which applies huggingface_hub's own checks.
    for rel in files:
        try:
            safe_relative_path(rel)
        except UnsafePath as exc:
            raise RuntimeError("repo_info listed a file outside the repository") from exc
    if allow_patterns:
        files = list(filter_repo_objects(files, allow_patterns=allow_patterns))
        if not files:
            raise RuntimeError("the repository has none of the files this model needs")

    repo_dir = os.path.join(_C.HF_HUB_CACHE, repo_folder_name(repo_id=repo_id, repo_type="model"))
    blobs_dir = os.path.join(repo_dir, "blobs")
    snap_dir = os.path.join(repo_dir, "snapshots", commit)
    refs_dir = os.path.join(repo_dir, "refs")
    for d in (blobs_dir, snap_dir, refs_dir):
        os.makedirs(d, exist_ok=True)

    for rel in files:
        if _repo_cancelled(repo_id):
            raise _InstallCancelled()
        url = hf_hub_url(repo_id, rel, endpoint=endpoint, revision=commit)
        meta = get_hf_file_metadata(url, token=hub_token)
        etag = (meta.etag or "").strip('"')
        if not _ETAG_RE.fullmatch(etag):
            raise RuntimeError("file metadata returned an invalid etag")
        try:
            blob_path = str(contained_child(blobs_dir, etag))
            pointer = str(contained_child(snap_dir, rel))
        except UnsafePath as exc:
            raise RuntimeError("download target is outside the model cache") from exc
        os.makedirs(os.path.dirname(pointer), exist_ok=True)
        if not os.path.exists(blob_path):
            _unfinished_file[repo_id] = rel
            try:
                _asyncio.run(segmented_download(
                    meta.location or url, blob_path,
                    token=token, expected_size=meta.size, expected_etag=etag,
                    on_bytes=lambda d, k=rel: download_aggregator.add_bytes(repo_id, k, d),
                    on_resume=lambda n, k=rel: download_aggregator.reset_bytes(repo_id, k, n),
                    on_kept=lambda n: _count_kept(repo_id, n),
                    cancel_check=lambda: _repo_cancelled(repo_id),
                ))
            except DownloadCancelled as exc:
                # A user cancel, not an accelerator failure: it must never be
                # classified as one, or the install falls back to
                # snapshot_download and downloads the whole model anyway.
                raise _InstallCancelled() from exc
            _unfinished_file.pop(repo_id, None)
        if not os.path.exists(pointer):
            if os.path.lexists(pointer):
                os.remove(pointer)  # a link to nowhere, left by an earlier install
            _create_cache_pointer(blob_path, pointer)

    # refs/main → commit so scan_cache_dir maps the revision correctly.
    ref_path = os.path.join(refs_dir, "main")
    ref_tmp = ref_path + ".tmp"
    try:
        with open(ref_tmp, "w") as f:
            f.write(commit)
        os.replace(ref_tmp, ref_path)
    except OSError as exc:
        logger.warning("Downloaded model revision could not be finalized")
        try:
            os.remove(ref_tmp)
        except FileNotFoundError:
            pass  # Idempotent cleanup: the failed write may not create it.
        except OSError:
            logger.warning("Downloaded model revision temporary-file cleanup did not complete")
        raise RuntimeError(
            "Downloaded model revision could not be finalized. Retry the install."
        ) from exc
    return snap_dir


def _hub_blobs_dir(repo_id: str) -> str:
    from huggingface_hub import constants as _C
    from huggingface_hub.file_download import repo_folder_name

    return os.path.join(_C.HF_HUB_CACHE, repo_folder_name(repo_id=repo_id, repo_type="model"), "blobs")


def _modelscope_snapshot(repo_id: str, revision: str, files: list, *, cancel_id: str,
                         on_bytes, on_resume) -> str:
    """The same cache folder a Hugging Face download makes, filled from ModelScope.

    Blob names come from the committed file list, so finished files and ranges
    the segmented downloader left there are used. (Its partial files are gone
    once the plain Hugging Face downloader took over from it.)
    """
    from services import modelscope_source
    from services.segmented_download import DownloadCancelled

    try:
        return modelscope_source.fill_snapshot(
            repo_id, revision, files,
            cancelled=lambda: _repo_cancelled(cancel_id), on_bytes=on_bytes, on_resume=on_resume)
    except DownloadCancelled as exc:
        raise _InstallCancelled() from exc


def _discard_segmented_leftovers(repo_id: str) -> None:
    """Remove the segmented downloader's partials once it hands over to the plain one.

    ``snapshot_download`` knows nothing of ``<blob>.part`` / ``.part.done`` and
    never cleans them, so they would linger beside the finished blob.
    """
    from huggingface_hub import constants as _C
    from huggingface_hub.file_download import repo_folder_name

    blobs = os.path.join(_C.HF_HUB_CACHE, repo_folder_name(repo_id=repo_id, repo_type="model"), "blobs")
    try:
        names = [n for n in os.listdir(blobs) if n.endswith((".part", ".part.done", ".part.done.tmp"))]
    except OSError:
        return
    for name in names:
        try:
            os.remove(os.path.join(blobs, name))
        except OSError:
            pass  # best-effort; a leftover beside a finished blob is ignored by the completeness proof


# ── SSE Download Stream ───────────────────────────────────────────────────

def _safe_put(queue: asyncio.Queue, event) -> None:
    """Non-blocking enqueue — drop oldest on overflow rather than block."""
    try:
        queue.put_nowait(event)
    except asyncio.QueueFull:
        try:
            queue.get_nowait()
            queue.put_nowait(event)
        except Exception:
            pass


# Minimum size for "this snapshot actually contains model weights". An
# interrupted snapshot_download can leave config/tokenizer files but no
# weights; the install then looks complete and synthesis later fails with
# "does not appear to have a file named pytorch_model.bin or
# model.safetensors" (#352). 5 MB clears every weight format we ship
# (safetensors/bin shards, onnx, pt, gguf) without false-positiving on
# config-only aux repos.
def _validate_snapshot_has_weights(repo_id: str, snapshot_path: str, model: dict | None = None) -> None:
    """Validate the exact package selected before transfer, even if the device changed."""
    model = model or catalogue_entry(repo_id, KNOWN_MODELS) or {"repo_id": repo_id}
    if snapshot_is_complete(model, snapshot_path):
        return
    if model.get("config_only"):
        required = ", ".join(model.get("config_required_files") or ())
        raise OSError(f"{repo_id}: download is incomplete; required configuration files: {required}")
    if model.get("required_files"):
        required = ", ".join(model["required_files"])
        raise OSError(f"{repo_id}: required model files are missing or incomplete: {required}")
    biggest = 0
    try:
        for root, _dirs, files in os.walk(snapshot_path, followlinks=True):
            for f in files:
                try:
                    biggest = max(biggest, os.path.getsize(os.path.join(root, f)))
                except OSError:
                    continue
    except OSError:
        pass
    raise OSError(
        f"{repo_id}: download finished but no model weights were found in the "
        "snapshot (largest file "
        f"{biggest} bytes). The download was likely interrupted — delete the "
        "model in Model Catalogue and install it again."
    )


@router.get("/setup/download-stream")
async def setup_download_stream(target: str | None = None):
    """SSE: forward every HuggingFace download tqdm update as a JSON event."""
    queue: asyncio.Queue = asyncio.Queue(maxsize=512)
    loop = asyncio.get_running_loop()

    def listener(event):
        if target and event.get("target", "local") != target:
            return
        try:
            loop.call_soon_threadsafe(_safe_put, queue, event)
        except RuntimeError:
            pass

    listener_id = hf_progress.register_listener(listener)

    async def gen():
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=30.0)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                yield f"data: {json.dumps(event)}\n\n"
        finally:
            hf_progress.unregister_listener(listener_id)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


# ── Install ────────────────────────────────────────────────────────────────

class InstallModelRequest(BaseModel):
    repo_id: str
    target: str | None = None


@router.get("/models/install/status")
def model_install_status():
    """Read local jobs after navigation without starting downloads."""

    now = time.time()
    _sweep_cooldowns(now)
    with _active_installs_lock:
        active = tuple(_active_installs)
    jobs = []
    for repo_id in active:
        aggregate = download_aggregator._get(repo_id)
        jobs.append(
            {
                "repo_id": repo_id,
                "target": "local",
                # Reported until the worker has stopped and cleaned up, so the
                # UI keeps Cancel disabled instead of offering it again.
                "state": "cancelling" if repo_id in _cancelled else "downloading",
                **(aggregate.snapshot() if aggregate else {}),
            }
        )
    detailed = set()
    for repo_id, failure in tuple(_install_failures.items()):
        failed_at = float(failure.get("failed_at") or 0)
        if repo_id in active or now - failed_at >= _COOLDOWN_SECS:
            continue
        detailed.add(repo_id)
        cooldown_at = _install_cooldowns.get(repo_id)
        retry_after = (
            max(0, int(_COOLDOWN_SECS - (now - cooldown_at) + 0.999))
            if cooldown_at is not None
            else 0
        )
        jobs.append(
            {
                "repo_id": repo_id,
                "target": "local",
                "state": "failed",
                "retry_after_seconds": retry_after,
                **failure,
            }
        )
    # Preserve status for callers/tests that seed the legacy cooldown map alone.
    jobs.extend(
        {
            "repo_id": repo_id,
            "target": "local",
            "state": "failed",
            "retry_after_seconds": max(
                0, int(_COOLDOWN_SECS - (now - failed_at) + 0.999)
            ),
        }
        for repo_id, failed_at in tuple(_install_cooldowns.items())
        if repo_id not in active
        and repo_id not in detailed
        and now - failed_at < _COOLDOWN_SECS
    )
    return {"jobs": jobs}


def _is_retryable_download_error(exc: BaseException) -> bool:
    """Whether a failed download attempt is worth retrying.

    Decides by CLASSIFICATION, not by exception type. The type-based tuple this
    replaced — ``(HfHubHTTPError, LocalEntryNotFoundError, OSError)`` — silently
    excluded ``httpx.RemoteProtocolError``, which inherits ``Exception``: a
    4.6 GB model truncated at 4.0 GB escaped all five attempts and aborted the
    install (#1224). Any future transport error with a novel base class would
    have reopened the same hole.

    A user cancel is never retryable, and neither is anything
    ``is_hf_connectivity_error`` does not recognise.
    """
    # Imported here, not at module scope, for the same reason the worker does:
    # huggingface_hub is heavy and this module is on the setup import path.
    from huggingface_hub.utils import HfHubHTTPError, LocalEntryNotFoundError

    if isinstance(exc, (_InstallCancelled, DownloadIntegrityError, UnsafeURLError)):
        return False
    if is_disk_full_error(exc):
        # A full volume does not heal between backoff sleeps; five retries only
        # delay the actionable message (and re-preallocate the whole file).
        return False
    if isinstance(exc, HfHubHTTPError):
        # An auth / not-found / gone answer from the Hub is a settled verdict:
        # the token is wrong, the repo is gated, or it isn't there. Retrying
        # five times with backoff just delays the same message and postpones
        # the install cooldown. (Pre-existing behaviour — the type-based tuple
        # this replaced retried every HfHubHTTPError; surfaced in #1224 review.)
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in (401, 403, 404, 410):
            return False
        return True
    if isinstance(exc, (LocalEntryNotFoundError, OSError)) or _is_interrupted_transfer(exc):
        return True
    return is_hf_connectivity_error(str(exc))


def _segmented_retry_plan(exc: Exception, attempt: int, max_attempts: int) -> tuple[bool, bool]:
    """Return ``(disable, retry)`` for a segmented-transfer failure.

    Transient disconnects re-enter the accelerator so its range manifest can
    resume; falling through immediately would use a separate incomplete file.
    The penultimate attempt disables and retries, reserving the last attempt
    for the plain downloader. A terminal or non-transient failure hands over
    immediately because no useful accelerator retry remains, and so does a
    network that cannot carry an address-pinned transfer at all (a fake-IP
    VPN/proxy or a lookup that does not finish): retrying it only delays the
    plain downloader, which uses the system resolver and proxy like the Hub
    metadata requests that already succeeded.
    """
    if isinstance(exc, AcceleratorUnavailable):
        return True, False
    if not _is_retryable_download_error(exc) or attempt >= max_attempts:
        return True, False
    return attempt >= max_attempts - 1, True


def _segmented_retry_log_phrase(disable: bool, retry: bool) -> str:
    if not disable and retry:
        return "accelerator retained; the next attempt resumes its range manifest"
    if disable and retry:
        return "accelerator exhausted; retrying once more before the plain downloader takes over"
    return "accelerator disabled; falling back to the plain downloader now"


def _is_finished_repair(plan, repo_dir: str, revision: str) -> bool:
    """True when the install only re-verifies an install that is already whole.

    One finished weight is not proof: an older interrupted install can hold only
    the small tokenizer. Only a known file list (the pre-flight plan) can prove
    every file is present and whole; without one the answer is False so the
    pending marker is written.
    """
    from services.hf_revisions import expected_files_from_plan, revision_verified_complete

    return revision_verified_complete(repo_dir, revision, expected_files_from_plan(plan))


@router.post("/models/install", dependencies=[Depends(require_consumer)])
async def install_model(req: InstallModelRequest):
    """Download one HF repo snapshot; progress goes through the shared
    ``/setup/download-stream`` SSE feed."""
    # ``req.repo_id`` is the catalogue identity; Hub calls use ``hub_repo``.
    model_spec = await asyncio.to_thread(catalogue_entry, req.repo_id, KNOWN_MODELS)
    if model_spec is None:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unknown model: {req.repo_id!r}. Known: "
                + ", ".join(model_key(m) for m in KNOWN_MODELS)
            ),
        )
    hub_repo = model_spec["repo_id"]
    allow_patterns = list(model_spec.get("allow_patterns") or []) or None
    if allow_patterns:
        allow_patterns.extend(model_spec.get("shared_files") or [])
    target = (req.target or "local").strip() or "local"
    if target != "local":
        raise HTTPException(
            status_code=400,
            detail="Remote model installation is unavailable; target must be 'local'.",
        )
    if model_spec.get("accept_before_download"):
        # 403 `model_licence_required`: the app shows the terms, then the
        # user presses Download again.
        from services.model_acceptance import ensure_accepted
        await asyncio.to_thread(ensure_accepted, [hub_repo])
    # Cooldown guard — don't retry if the same model just failed.
    import time as _time_check
    _sweep_cooldowns(_time_check.time())  # bound the dict (MM2-06)
    last_fail = _install_cooldowns.get(req.repo_id)
    if last_fail and (_time_check.time() - last_fail) < _COOLDOWN_SECS:
        remaining = int(_COOLDOWN_SECS - (_time_check.time() - last_fail))
        raise HTTPException(
            status_code=429,
            detail=(
                f"Model {req.repo_id!r} install failed recently. "
                f"Retry in {remaining}s or check your network."
            ),
        )
    loop = asyncio.get_running_loop()
    _cache_before = None

    def _rollback_cancelled_install() -> None:
        """Remove the partial data a cancelled install wrote: transfer files,
        blobs and snapshot entries that did not exist before it started, and
        rewritten revision markers. A dependency another install is still
        writing is left alone."""
        if _cache_before is None:
            return
        from services import hf_cache_rollback
        with _active_installs_lock:
            # Another package of the same Hub repo may be installing too:
            # map every other active install to the Hub repo it writes.
            writing = {
                _hub_repo_of(key) for key in _active_installs if key != req.repo_id
            }
            busy = {repo for repo in _cache_before.repos if repo in writing}
        try:
            hf_cache_rollback.rollback(_cache_before, skip=busy)
        except Exception:  # noqa: BLE001 — cleanup must not mask the cancel
            logger.warning("model install %s: cancelled download cleanup failed", req.repo_id)
        invalidate_cache()

    def _do():
        # Failure handling must work even when imports, token resolution or
        # revision lookup fail before the heartbeat thread is started.
        _resolving = threading.Event()
        _gated = bool(model_spec.get("gated"))
        _endpoint = None
        token = hf_progress.current_repo_id.set(req.repo_id)
        target_token = hf_progress.current_target.set("local")
        hf_progress.emit({
            "repo_id": req.repo_id,
            "filename": req.repo_id,
            "downloaded": 0, "total": 0, "pct": 0.0,
            "phase": "install_start",
        })
        try:
            from huggingface_hub import snapshot_download
            from huggingface_hub.utils import (
                HfHubHTTPError,
                LocalEntryNotFoundError,
            )
            logger.info("model install starting: %s", req.repo_id)
            # Record the cache before any byte lands, so a cancel can remove
            # exactly what this install added and keep what was already there.
            nonlocal _cache_before
            try:
                from huggingface_hub import constants as _hf_constants
                from services import hf_cache_rollback
                _cache_before = hf_cache_rollback.capture(
                    _hf_constants.HF_HUB_CACHE,
                    [hub_repo, *(d["repo_id"] for d in model_spec.get("dependencies") or ())],
                )
            except Exception:  # noqa: BLE001 — install proceeds without rollback data
                logger.warning("model install %s: cache state could not be recorded", req.repo_id)
            # Apply opt-in Xet tuning knobs (high-perf / HDD) before downloading.
            apply_xet_env()
            # Drive snapshot_download explicitly (FDL-02): pass our progress-
            # emitting tqdm subclass so progress is deterministic + Xet-aware
            # (Xet feeds bytes into whatever tqdm_class is supplied), bound the
            # parallel-files worker count, and honour an optional mirror endpoint.
            dl_kwargs: dict = {
                "repo_id": hub_repo,
                "revision": revision_for(hub_repo),
                "max_workers": _download_max_workers(),
            }
            from services.token_resolver import resolve as resolve_token
            resolved_token = resolve_token()
            _bearer = resolved_token.token if resolved_token else None
            if allow_patterns:
                dl_kwargs["allow_patterns"] = allow_patterns
            dl_kwargs["tqdm_class"] = _cancellable_tqdm_class(req.repo_id)
            _endpoint = _download_endpoint(gated=_gated)
            if _endpoint:
                dl_kwargs["endpoint"] = _endpoint
            # The token goes to Hugging Face only, never to a mirror.
            _hub_token = token_for_endpoint(_endpoint, _bearer)
            if _hub_token is not None:
                dl_kwargs["token"] = _hub_token
            if sys.platform == "win32":
                dl_kwargs["local_dir_use_symlinks"] = False

            # Emit a 'resolving' heartbeat every 2s while snapshot_download
            # resolves repo metadata (before any tqdm bars appear).
            def _heartbeat():
                _step = 0
                while not _resolving.is_set():
                    _resolving.wait(2.0)
                    if _resolving.is_set():
                        break
                    _step += 1
                    hf_progress.emit({
                        "repo_id": req.repo_id,
                        "filename": req.repo_id,
                        "downloaded": 0, "total": 0, "pct": 0.0,
                        "phase": "resolving",
                        "step": _step,
                    })

            hb = threading.Thread(target=_heartbeat, daemon=True)
            hb.start()

            # Pre-flight (FDL-05): a dry-run resolve gives the UI an accurate
            # denominator — total bytes, bytes already cached (skipped), and the
            # bytes that will actually download — BEFORE any byte flows. Seeds
            # the overall aggregator so its bar/ETA are correct from the first
            # event. Degrades gracefully (totals=None) on older/gated repos.
            _preflight_kwargs = {
                "repo_id": hub_repo,
                "revision": dl_kwargs["revision"],
                "dry_run": True,
            }
            if allow_patterns:
                _preflight_kwargs["allow_patterns"] = allow_patterns
            if _endpoint:
                _preflight_kwargs["endpoint"] = _endpoint
            if _hub_token is not None:
                _preflight_kwargs["token"] = _hub_token
            _summary = None
            _main_plan = None  # file list of this repo's revision; None = preflight failed
            _preflight_error: "Exception | None" = None
            _dependency_plans: dict = {}
            # Automatic mode only: the other Hugging Face address, then ModelScope.
            from services import endpoint_race, hub_proxy, modelscope_source
            _tried_hosts: set = set()
            _hub_blocked: "bool | None" = None

            def _modelscope_plan() -> list:
                if model_spec.get("dependencies"):
                    return []
                return modelscope_source.files_for(hub_repo, dl_kwargs["revision"], allow_patterns)

            def _hub_is_blocked() -> bool:
                """Neither Hugging Face address answers, so more tries there only
                cost minutes. Asked once, and only where ModelScope can help."""
                nonlocal _hub_blocked
                if _hub_blocked is None:
                    _hub_blocked = bool(
                        not _gated and modelscope_source.allowed() and _modelscope_plan()
                        and modelscope_source.hub_blocked())
                    if _hub_blocked:
                        _tried_hosts.update(modelscope_source.HUB_HOSTS)
                return _hub_blocked

            try:
                # Listing the files is retried for a long time on a blocked line.
                if endpoint_race.last_check_failed() and _hub_is_blocked():
                    raise ConnectionError("Hugging Face and its mirror do not answer")
                _main_plan = list(snapshot_download(**_preflight_kwargs))  # nosec B615 -- immutable revision_for pin
                _plan = list(_main_plan)
                for dependency in model_spec.get("dependencies") or ():
                    if req.repo_id in _cancelled:
                        raise _InstallCancelled()
                    dependency_plan_kwargs = {
                        **_preflight_kwargs,
                        "repo_id": dependency["repo_id"],
                        "revision": revision_for(dependency["repo_id"]),
                    }
                    dependency_plan_kwargs.pop("allow_patterns", None)
                    if dependency.get("allow_patterns"):
                        dependency_plan_kwargs["allow_patterns"] = dependency["allow_patterns"]
                    _dependency_plans[dependency["repo_id"]] = list(
                        snapshot_download(**dependency_plan_kwargs))  # nosec B615 -- immutable revision_for pin
                    _plan.extend(_dependency_plans[dependency["repo_id"]])
                if req.repo_id in _cancelled:
                    raise _InstallCancelled()
                _summary = compute_plan(_plan)
                # Disk-space guard (before a single byte flows): the preflight
                # gives an exact "to download" size, so reject an install that
                # would overrun the cache volume — with the numbers named —
                # instead of failing mid-download with a cryptic OSError. No-op
                # when it fits or the size is unknown. Same on every platform.
                _needed = _summary["to_download_bytes"]
                _disk_err = disk_space_error(_needed)
                if _disk_err and req.repo_id == hub_repo and _segmented_enabled() and not _xet_active():
                    _kept = _reusable_partial_bytes(
                        hub_repo, revision=dl_kwargs["revision"], endpoint=_endpoint, token=_hub_token,
                        allow_patterns=allow_patterns)
                    if _kept:
                        _disk_err = disk_space_error(max(1, _needed - _kept))
                if _disk_err:
                    logger.info("model install %s: rejected — %s", req.repo_id, _disk_err)
                    _resolving.set()  # stop the heartbeat thread before we bail
                    hf_progress.emit({
                        "repo_id": req.repo_id,
                        "filename": req.repo_id,
                        "downloaded": 0, "total": 0, "pct": 0.0,
                        "phase": "install_error",
                        "error": _disk_err,
                    })
                    _install_failures[req.repo_id] = {
                        "failed_at": time.time(),
                        "error": _disk_err,
                        "docs_topic": "DISK_SPACE_LOW",
                    }
                    # A disk-full is not a transient network failure — don't set
                    # a cooldown (freeing space, not waiting, is the fix). The
                    # outer finally still cleans up the aggregator + context.
                    from core import diagnostic_reports
                    diagnostic_reports.capture_failure("download", error_code="DISK_FULL")
                    return
                download_aggregator.start(
                    req.repo_id,
                    target=target or "local",
                    total_bytes=_summary["to_download_bytes"],
                    files_total=max(0, _summary["n_files"] - _summary["n_cached"]),
                )
                hf_progress.emit({
                    "repo_id": req.repo_id,
                    "filename": req.repo_id,
                    "phase": "install_plan",
                    **_summary,
                })
            except _InstallCancelled:
                raise
            except Exception as _pf_err:
                # No preflight (older/gated repo, mirror without dry-run, etc.):
                # fall back to today's fill-in-as-files-appear behaviour.
                logger.info("model install %s: preflight unavailable (%s)", req.repo_id, _pf_err)
                _preflight_error = _pf_err
                download_aggregator.start(req.repo_id, target=target or "local")
                hf_progress.emit({
                    "repo_id": req.repo_id,
                    "filename": req.repo_id,
                    "phase": "install_plan",
                    "total_bytes": None,
                    "cached_bytes": None,
                    "to_download_bytes": None,
                    "n_files": None,
                    "n_cached": None,
                })

            from huggingface_hub.constants import HF_HUB_CACHE as _pending_cache
            from services.hf_revisions import (
                expected_files_from_plan, mark_install_pending, settle_install_pending,
            )
            # Until the download returns with every file, a snapshot that holds
            # only some weights (a finished tokenizer, the main weight still in
            # flight or cut off) must not read as installed. A cancel removes
            # the marker with the rest of the rollback; a failure keeps it.
            _pending_repo_dir = os.path.join(
                _pending_cache, "models--" + hub_repo.replace("/", "--"))
            if not _is_finished_repair(_main_plan, _pending_repo_dir, dl_kwargs["revision"]):
                # A repair of a finished install keeps it usable if it fails.
                mark_install_pending(hub_repo, dl_kwargs["revision"], _pending_cache)
            _max_attempts = 5
            _attempt = 0
            _segmented_disabled = False
            _hub_error: "Exception | None" = None
            _modelscope_files: list = []

            def _use_endpoint(endpoint) -> None:
                nonlocal _endpoint, _hub_token
                _endpoint = endpoint
                if _endpoint:
                    dl_kwargs["endpoint"] = _endpoint
                else:
                    dl_kwargs.pop("endpoint", None)
                _hub_token = token_for_endpoint(_endpoint, _bearer)
                if _hub_token is None:
                    dl_kwargs.pop("token", None)
                else:
                    dl_kwargs["token"] = _hub_token

            def _next_source(error: Exception) -> bool:
                """After the last try: switch to a source not used yet, if any."""
                nonlocal _hub_error, _modelscope_files, _attempt, _segmented_disabled
                if _modelscope_files or isinstance(error, (DownloadIntegrityError, UnsafeURLError)):
                    return False
                if _hub_error is None:
                    if not _is_retryable_download_error(error) or _gated or not modelscope_source.allowed():
                        return False
                    _hub_error = error
                for host in modelscope_source.HUB_HOSTS:
                    if host not in _tried_hosts:
                        logger.info("model install %s: trying %s", req.repo_id, host)
                        # Named even when official: the process default may be the mirror.
                        _use_endpoint(host)
                        _attempt, _segmented_disabled = _max_attempts - 2, False
                        return True
                files = _modelscope_plan()
                if not files:
                    return False
                blobs = _hub_blobs_dir(hub_repo)
                if disk_space_error(modelscope_source.bytes_to_fetch(files, blobs)):
                    raise OSError(errno.ENOSPC, "No space left on device for this model") from error
                logger.info("model install %s: Hugging Face and its mirror failed; trying ModelScope", req.repo_id)
                _modelscope_files = files
                # Kept ranges are credited when a file resumes, so they count here.
                missing = [f for f in files if not os.path.exists(os.path.join(blobs, f.etag))]
                download_aggregator.start(
                    req.repo_id, target=target or "local",
                    total_bytes=sum(f.size for f in missing), files_total=len(missing))
                return True

            if (_preflight_error is not None and _is_retryable_download_error(_preflight_error)
                    and _hub_is_blocked()):
                _next_source(_preflight_error)
            while True:
                if req.repo_id in _cancelled:
                    raise _InstallCancelled()
                _attempt += 1
                _tried_hosts.add((_endpoint or endpoint_race.CANONICAL_ENDPOINT).rstrip("/"))
                _resumable = False  # interrupted after keeping new bytes
                try:
                    # Segmented accelerator (FDL-09, default ON): parallel
                    # byte-range fetch with real live progress, for the
                    # legacy-LFS path. A failure that is not transient network
                    # trouble falls through to snapshot_download, and so does the
                    # install's last attempt — the accelerator can never
                    # compromise a correct install (see _segmented_retry_plan).
                    _snapshot_path = None
                    _handed_over = False
                    if _modelscope_files:
                        # Progress and cancel use the catalogue id, the folder the Hub id.
                        _snapshot_path = _modelscope_snapshot(
                            hub_repo, dl_kwargs["revision"], _modelscope_files, cancel_id=req.repo_id,
                            on_bytes=lambda p, n: download_aggregator.add_bytes(req.repo_id, p, n),
                            on_resume=lambda p, n: download_aggregator.reset_bytes(req.repo_id, p, n))
                    elif (
                        not _segmented_disabled
                        # Its progress and cancel keys are the Hub repo id.
                        and req.repo_id == hub_repo
                        and _segmented_enabled()
                        and not _xet_active()
                        # Its connections are direct; the plain downloader's are routed.
                        and not hub_proxy.in_use()
                    ):
                        _kept_before = _kept_bytes.get(hub_repo, 0)
                        try:
                            _snapshot_path = _segmented_snapshot(
                                req.repo_id,
                                endpoint=_endpoint,
                                revision=dl_kwargs["revision"],
                                allow_patterns=allow_patterns,
                            )
                            if allow_patterns and not shares_repo(model_spec):
                                # It returns only with every wanted file whole: what is
                                # left belongs to formats an earlier version fetched too.
                                _discard_segmented_leftovers(hub_repo)
                        except (_InstallCancelled, DownloadIntegrityError, UnsafeURLError):
                            raise
                        except Exception as _seg_err:
                            if req.repo_id in _cancelled:
                                raise _InstallCancelled() from _seg_err
                            if is_disk_full_error(_seg_err):
                                raise  # the plain path would hit the same wall
                            _gained = _kept_bytes.get(hub_repo, 0) - _kept_before
                            if _gained > 0 and _is_temporary_network_error(_seg_err):
                                _resumable = True
                                logger.info(
                                    "segmented download for %s interrupted (%r) after keeping "
                                    "%d new bytes; resuming, attempt not counted",
                                    req.repo_id, _seg_err, _gained,
                                )
                                raise
                            _disable, _retry = _segmented_retry_plan(
                                _seg_err, _attempt, _max_attempts,
                            )
                            _segmented_disabled = _segmented_disabled or _disable
                            logger.info(
                                "segmented download for %s failed (%r); %s",
                                req.repo_id, _seg_err,
                                _segmented_retry_log_phrase(_disable, _retry),
                            )
                            if _retry:
                                raise
                            _handed_over = True
                    if _snapshot_path is None:
                        if _handed_over or _segmented_disabled or hub_proxy.in_use():
                            # The plain path fetches those files whole: free the
                            # space and take back the progress before it starts.
                            _discard_segmented_leftovers(hub_repo)
                            _dropped = _unfinished_file.pop(hub_repo, None)
                            if _dropped is not None:
                                download_aggregator.reset_bytes(
                                    hub_repo, _dropped, 0, target=target or "local")
                        _snapshot_path = snapshot_download(**dl_kwargs)  # nosec B615 -- immutable revision_for pin
                    # snapshot_download can return an existing incomplete snapshot
                    # (e.g. after a metadata timeout), so verify before clearing.
                    if settle_install_pending(
                        hub_repo, dl_kwargs["revision"], _pending_cache,
                        expected_files=(
                            [(f.path, f.size) for f in _modelscope_files]
                            or expected_files_from_plan(_main_plan)),
                        fetch_kwargs=dl_kwargs, model=model_spec,
                    ) == "incomplete":
                        raise OSError(f"{req.repo_id}: download returned an incomplete snapshot")
                    _validate_snapshot_has_weights(req.repo_id, _snapshot_path, model_spec)
                    from huggingface_hub.constants import HF_HUB_CACHE
                    from services.hf_revisions import remember_revision
                    remember_revision(hub_repo, dl_kwargs["revision"], HF_HUB_CACHE)
                    # A pipeline config is not a runnable installation by itself.
                    # Download its reviewed dependencies only inside this explicit
                    # install action, retaining the parent cancellation/retry flow.
                    for dependency in model_spec.get("dependencies") or ():
                        if req.repo_id in _cancelled:
                            raise _InstallCancelled()
                        dependency_id = dependency["repo_id"]
                        dependency_kwargs = {
                            **dl_kwargs,
                            "repo_id": dependency_id,
                            "revision": revision_for(dependency_id),
                        }
                        dependency_kwargs.pop("allow_patterns", None)
                        if dependency.get("allow_patterns"):
                            dependency_kwargs["allow_patterns"] = dependency["allow_patterns"]
                        mark_install_pending(dependency_id, dependency_kwargs["revision"], _pending_cache)
                        dependency_path = snapshot_download(**dependency_kwargs)  # nosec B615 -- immutable revision_for pin
                        if settle_install_pending(
                            dependency_id, dependency_kwargs["revision"], _pending_cache,
                            expected_files=expected_files_from_plan(_dependency_plans.get(dependency_id)),
                            fetch_kwargs=dependency_kwargs, model=dependency,
                        ) == "incomplete":
                            raise OSError(f"{dependency_id}: download returned an incomplete snapshot")
                        if not snapshot_is_complete(dependency, dependency_path):
                            raise OSError(f"{dependency_id}: required model files are missing or incomplete")
                        remember_revision(dependency_id, dependency_kwargs["revision"], HF_HUB_CACHE)
                    if req.repo_id in _cancelled:
                        raise _InstallCancelled()
                    break
                except _InstallCancelled:
                    raise
                except Exception as net_err:
                    # Whatever an aborted transfer surfaces as (a wrapped
                    # exception, an Xet error from the progress callback), a
                    # failure after the user cancelled is that cancel.
                    if req.repo_id in _cancelled:
                        raise _InstallCancelled() from net_err
                    # #1224: a truncated body ("peer closed connection without
                    # sending complete message body") arrives as
                    # httpx.RemoteProtocolError, which inherits from Exception
                    # — NOT OSError — so it escaped the old
                    # (HfHubHTTPError, LocalEntryNotFoundError, OSError) tuple
                    # and aborted a 4.6 GB install at 4.0 GB with no retry.
                    # Widen to Exception and decide by CLASSIFICATION:
                    # is_hf_connectivity_error is already the single source of
                    # truth for "transient download failure" and now knows the
                    # truncation signatures. Anything unrecognised (a cancel, a
                    # validation failure, a bug) propagates untouched, exactly
                    # as before.
                    if not _resumable and (
                        _attempt >= _max_attempts
                        or not _is_retryable_download_error(net_err)
                        or _modelscope_files
                        or _hub_is_blocked()
                    ):
                        if is_disk_full_error(net_err):
                            raise
                        if not _next_source(net_err):
                            # Hugging Face's own error is the one to act on, unless a
                            # Hugging Face address sent something that must not be used.
                            if _hub_error is not None and _hub_error is not net_err and (
                                    _modelscope_files
                                    or not isinstance(net_err, (DownloadIntegrityError, UnsafeURLError))):
                                logger.info("model install %s: last source failed (%s)", req.repo_id, net_err)
                                raise _hub_error from net_err
                            raise
                    _backoff = 2 if _resumable else min(30, 2 ** _attempt)
                    logger.info(
                        "model install %s: attempt %d/%d failed (%s); retry in %ds",
                        req.repo_id, _attempt, _max_attempts, net_err, _backoff,
                    )
                    # Endpoint failover (auto mode only, once per repo per
                    # process): a network-classified failure re-races the
                    # endpoints and, when the winner changed, the next attempt
                    # retries on it — so a mid-download endpoint outage heals
                    # instead of burning every retry on a dead host. Explicit
                    # user endpoints are never switched.
                    if _hub_error is None and endpoint_race.reselect_after_failure(req.repo_id, str(net_err)):
                        _use_endpoint(_download_endpoint(gated=_gated))
                        logger.info(
                            "model install %s: endpoint failover — retrying on %s",
                            req.repo_id, _endpoint or "https://huggingface.co",
                        )
                    hf_progress.emit({
                        "repo_id": req.repo_id,
                        "filename": req.repo_id,
                        "downloaded": 0, "total": 0, "pct": 0.0,
                        "phase": "install_retry",
                        "attempt": _attempt,
                        "error": str(net_err),
                    })
                    _sleep_unless_cancelled(req.repo_id, _backoff)
                    if _resumable:
                        _attempt -= 1
            # Stop heartbeat once download completes
            _resolving.set()
            # Flush the overall bar to 100% with the true byte total (FDL-06):
            # under Xet the per-file byte bars don't surface completion, so the
            # aggregator can sit below 100% even though every file landed.
            download_aggregator.complete(req.repo_id, target=target or "local")
            logger.info("model install done: %s", req.repo_id)
            hf_progress.emit({
                "repo_id": req.repo_id,
                "filename": req.repo_id,
                "downloaded": 0, "total": 0, "pct": 1.0,
                "phase": "install_done",
            })
            _install_cooldowns.pop(req.repo_id, None)  # success clears any cooldown (MM2-06)
            _install_failures.pop(req.repo_id, None)
            invalidate_cache()
            # A saved performance pack owns the desired engine/model policy.
            # Reconcile after every successful local install so the new model
            # becomes usable without a restart or a second manual selection.
            try:
                from services.performance_profiles import reconcile_active_profile, replace_starter_voice

                if replace_starter_voice(req.repo_id):
                    logger.info("main voice model replaced the starter voice")
                activated = reconcile_active_profile()
                if activated:
                    logger.info("model install activated performance profile: %s", activated)
            except Exception:
                # The model is fully installed even if optional preference
                # reconciliation fails; readiness refresh and manual selection
                # remain available instead of misreporting the download.
                logger.exception("performance profile reconciliation failed after model install")
            _warm_in_background(req.repo_id, loop)
        except _InstallCancelled:
            _resolving.set()
            logger.info("model install cancelled: %s", req.repo_id)
            # A cancel is user intent, not a failure — don't set a cooldown.
            _install_cooldowns.pop(req.repo_id, None)
            _install_failures.pop(req.repo_id, None)
            _rollback_cancelled_install()
            hf_progress.emit({
                "repo_id": req.repo_id,
                "filename": req.repo_id,
                "downloaded": 0, "total": 0, "pct": 0.0,
                "phase": "install_cancelled",
            })
        except Exception as e:
            from core import diagnostic_reports
            diagnostic_reports.capture_failure("download", error=e)
            _resolving.set()
            logger.info("model install failed for %s: %s", req.repo_id, e)
            from core.failure import hub_failure_cause
            if _cause := hub_failure_cause(e):
                logger.info("model install %s: %s", req.repo_id, _cause)
            import time as _time_fail
            _failed_at = _time_fail.time()
            _install_cooldowns[req.repo_id] = _failed_at
            # #874: when the install failed because the configured HF mirror is
            # unreachable, name the mirror + the setting instead of leaking the
            # raw connectivity error. #959: likewise for the SOCKS-proxy class
            # (missing socksio fails the download's session construction).
            # No-op for every other failure. docs_topic carries the failure
            # class so the wizard can react structurally (HF_MIRROR_UNREACHABLE
            # raises the inline mirror picker) without string-matching.
            from core.failure import append_hint, classify
            # Classified from the library's own text; the cause is only shown.
            _error = f"{append_hint(str(e))} {hub_failure_cause(e)}".rstrip()
            _docs_topic = classify(str(e))
            if is_disk_full_error(e):
                _error = disk_full_message()
                _docs_topic = "DISK_SPACE_LOW"
            # Gated catalogue entries own their recovery topic. Hugging Face
            # uses several exception wordings for the same access verdict, so
            # the UI must not depend on parsing an English 401/403 message.
            _catalogue_topic = str(model_spec.get("failure_topic") or "")
            if _catalogue_topic and _docs_topic in {
                "",
                "HF_AUTH_FAILED",
                "PYANNOTE_LICENSE_REQUIRED",
            }:
                _docs_topic = _catalogue_topic
            # A mirror the user chose never receives the token, so no token or
            # accepted terms can make a gated install succeed there. Say so
            # instead of sending the user to the token settings.
            from services.endpoint_race import explicit_mirror
            if (
                _gated
                and _endpoint
                and _endpoint == explicit_mirror()
                and _docs_topic in {
                    "",
                    "HF_AUTH_FAILED",
                    "PYANNOTE_LICENSE_REQUIRED",
                    "POCKETTTS_GATED_WEIGHTS",
                }
            ):
                from core.failure import public_hint_for_topic
                _docs_topic = "HF_MIRROR_GATED"
                _error = f"{e} — {public_hint_for_topic(_docs_topic)}"
            # Waiting cannot fix an access/token verdict. Let the user accept
            # the terms or update the token and retry immediately.
            if _docs_topic in {
                "HF_AUTH_FAILED",
                "HF_MIRROR_GATED",
                "PYANNOTE_LICENSE_REQUIRED",
                "POCKETTTS_GATED_WEIGHTS",
                "DISK_SPACE_LOW",  # freeing space, not waiting, is the fix
            }:
                _install_cooldowns.pop(req.repo_id, None)
            _install_failures[req.repo_id] = {
                "failed_at": _failed_at,
                "error": _error,
                "docs_topic": _docs_topic,
            }
            hf_progress.emit({
                "repo_id": req.repo_id,
                "filename": req.repo_id,
                "downloaded": 0, "total": 0, "pct": 0.0,
                "phase": "install_error",
                "error": _error,
                "docs_topic": _docs_topic,
            })
        finally:
            _resolving.set()
            _cancelled.discard(req.repo_id)
            download_aggregator.finish(req.repo_id, target=target or "local")
            hf_progress.current_repo_id.reset(token)
            hf_progress.current_target.reset(target_token)
            with _active_installs_lock:
                _active_installs.discard(req.repo_id)

    with _active_installs_lock:
        if req.repo_id in _active_installs:
            return {"status": "already_running", "repo_id": req.repo_id}
        _active_installs.add(req.repo_id)
        # Admission and task publication are one atomic generation boundary:
        # cancellation can never observe an admitted install without its task.
        _cancelled.discard(req.repo_id)
        _install_failures.pop(req.repo_id, None)
        try:
            from core import diagnostic_reports
            # Bind before scheduling: a delayed worker must not borrow a
            # replacement grant when its already-owned install fails.
            task = loop.create_task(asyncio.to_thread(diagnostic_reports.bind_callable(_do)))
            _install_tasks.add(task)
            _install_tasks_by_repo[req.repo_id] = task
        except Exception:
            _active_installs.discard(req.repo_id)
            raise

    def install_finished(completed: asyncio.Task) -> None:
        with _active_installs_lock:
            _install_tasks.discard(completed)
            if _install_tasks_by_repo.get(req.repo_id) is completed:
                _install_tasks_by_repo.pop(req.repo_id, None)

    task.add_done_callback(install_finished)
    return {"status": "install_started", "repo_id": req.repo_id}


def _warm_in_background(repo_id: str, loop: asyncio.AbstractEventLoop) -> None:
    """Load a just downloaded main voice; the finished install never depends on it."""
    from services.model_manager import warm_installed_voice

    def start() -> None:
        task = loop.create_task(warm_installed_voice(repo_id))
        _warm_ups.add(task)
        task.add_done_callback(_warm_ups.discard)

    try:
        loop.call_soon_threadsafe(start)
    except RuntimeError:  # the app is closing
        logger.debug("warm-up skipped: the app is closing")


async def cancel_install_and_wait(repo_id: str) -> None:
    """Request cancellation and retain authority until its thread exits."""
    with _active_installs_lock:
        _cancelled.add(repo_id)
        _install_cooldowns.pop(repo_id, None)
        task = _install_tasks_by_repo.get(repo_id)
    if task is None:
        return
    try:
        # asyncio.to_thread cannot stop snapshot_download mid-file. Cancelling
        # its wrapper would only detach the thread, so wait until the blocking
        # call observes the flag or naturally returns.
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except BaseException:
                break
        if task.done():
            try:
                task.result()
            except BaseException:
                pass
    finally:
        with _active_installs_lock:
            current = _install_tasks_by_repo.get(repo_id)
            if current is None or current is task:
                _cancelled.discard(repo_id)


@router.post("/models/install/cancel", dependencies=[Depends(require_consumer)])
async def cancel_install(req: InstallModelRequest):
    """Request cancellation of an in-flight install (FDL-11).

    Returns at once; the worker stops the transfer at its next chunk (or the
    next boundary before any byte flows), removes the partial data it wrote
    and reports ``install_cancelled``. ``/models/install/status`` shows the
    job as ``cancelling`` until then. Clears the cooldown so the user can
    restart immediately."""
    target = (req.target or "local").strip() or "local"
    if target != "local":
        raise HTTPException(
            status_code=400,
            detail="Remote model installation is unavailable; target must be 'local'.",
        )
    _cancelled.add(req.repo_id)
    _install_cooldowns.pop(req.repo_id, None)
    _install_failures.pop(req.repo_id, None)
    return {"cancelling": req.repo_id}


# ── Delete ─────────────────────────────────────────────────────────────────

@router.delete("/models/{repo_id:path}", dependencies=[Depends(require_admin)])
def delete_model(repo_id: str):
    """Remove an installed model from the HF cache.

    A whole-repo entry removes every cached revision of its repo. An entry that
    shares its Hub repository with other catalogue entries removes only the
    files it selected, so uninstalling one package never deletes another's.
    """
    model = catalogue_entry(repo_id, KNOWN_MODELS)
    if model is None:
        # The catalogue is the ownership boundary. The HF cache is shared with
        # every other tool on this machine, so accepting an arbitrary repo id
        # here would delete models VoiceStudio never installed (and every cached
        # revision of them) on the strength of one request.
        raise HTTPException(
            status_code=404,
            detail=(
                f"Model {repo_id!r} isn't in the VoiceStudio catalogue. Nothing to "
                "delete — run POST /models/install first if you want a fresh download."
            ),
        )
    hf_progress.emit({
        "repo_id": repo_id,
        "filename": repo_id,
        "downloaded": 0, "total": 0, "pct": 0.0,
        "phase": "delete_start",
    })
    try:
        if shares_repo(model):
            freed = delete_package_files(model)
            if freed is None:
                raise HTTPException(
                    status_code=404,
                    detail=(
                        f"Model {repo_id!r} isn't installed. Nothing to delete — "
                        "run POST /models/install first if you want a fresh download."
                    ),
                )
        else:
            from huggingface_hub import scan_cache_dir
            info = scan_cache_dir()
            commits = [
                rev.commit_hash
                for entry in info.repos if entry.repo_id == repo_id
                for rev in entry.revisions
            ]
            if not commits:
                raise HTTPException(
                    status_code=404,
                    detail=(
                        f"Model {repo_id!r} isn't installed. Nothing to delete — "
                        "run POST /models/install first if you want a fresh download."
                    ),
                )
            strategy = info.delete_revisions(*commits)
            strategy.execute()
            freed = strategy.expected_freed_size
        hf_progress.emit({
            "repo_id": repo_id,
            "filename": repo_id,
            "downloaded": 0, "total": 0, "pct": 1.0,
            "phase": "delete_done",
            "freed_bytes": freed,
        })
        invalidate_cache()
        return {
            "deleted": True,
            "repo_id": repo_id,
            "freed_bytes": freed,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=(
                f"Could not delete {repo_id}: {scrub_text(str(e))}. "
                "Close any process using the model (e.g. the app's main dub job) and retry."
            ),
        )


def delete_package_files(model: dict) -> "int | None":
    """Delete one package's files from a Hub repo other entries share.

    Removes every snapshot file the entry's ``allow_patterns`` select, unless a
    sibling entry also selects it, then each blob no remaining snapshot file
    points to. Returns the bytes freed, or None when nothing was installed.
    """
    siblings = [
        other for other in KNOWN_MODELS
        if other.get("repo_id") == model["repo_id"] and model_key(other) != model_key(model)
    ]
    removed_any = False
    freed = 0
    for snapshot in _snapshot_dirs(model["repo_id"]):
        if model.get("package_revision") and os.path.basename(snapshot) != model["package_revision"]:
            continue
        repo_dir = os.path.dirname(os.path.dirname(snapshot))
        shared = {path for other in siblings for path in _package_files(other, snapshot)}
        paths = _package_files(model, snapshot)
        if paths and not shared:
            # A pack owns its weights. Only the last uninstall owns shared assets.
            paths.extend(os.path.join(snapshot, name) for name in model.get("shared_files", []))
        for path in paths:
            if path in shared:
                continue
            try:
                freed += unlink_package_file(path, repo_dir, model)
                removed_any = True
            except FileNotFoundError:
                continue
        _prune_empty_dirs(snapshot)
    return freed if removed_any else None


def _prune_empty_dirs(snapshot: str) -> None:
    for root, _dirs, _files in os.walk(snapshot, topdown=False):
        if root != snapshot and not os.listdir(root):
            try:
                os.rmdir(root)
            except OSError:
                # Best-effort tidy-up: a dir that gained a file (a sibling
                # package's concurrent download) or is locked stays in place.
                continue
