"""Checksummed, user-triggered installer for the native audio.cpp runtime."""
from __future__ import annotations

import http.client
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import zipfile

from core.fs_retry import retry_on_lock
from engines.audiocpp import bootstrap
from services import pinned_download

logger = logging.getLogger("omnivoice.audiocpp.install")
_lock = threading.Lock()
_job = {"state": "idle", "progress": 0.0, "error": None, "cancelling": False}
#: Set while the finished runtime is put in place: too late to cancel.
_publishing = False

from core import activity as _activity  # noqa: E402

_activity.register_probe("runtime-install", lambda: _job.get("state") == "running")


def _snapshot() -> dict:
    with _lock:
        return dict(_job)


def _update(**fields) -> None:
    with _lock:
        _job.update(fields)


def _runtime_paths() -> tuple[Path | None, Path | None]:
    try:
        server = bootstrap.resolve_server_binary()
    except (OSError, RuntimeError):
        return None, None
    cli = server.with_name("audiocpp_cli.exe" if os.name == "nt" else "audiocpp_cli")
    if not cli.is_file() or (os.name != "nt" and not os.access(cli, os.X_OK)):
        return server, None
    return server, cli


class RuntimeInstallError(RuntimeError):
    """An install failure whose message is written for the user."""


class _Cancelled(Exception):
    """The user cancelled this install. Nothing in use was changed."""


def _stop_if_cancelled() -> None:
    if _job["cancelling"]:
        raise _Cancelled


def _downloaded(fraction: float) -> None:
    _stop_if_cancelled()
    _update(progress=min(fraction, 0.9))


class RuntimeSelfCheckError(RuntimeInstallError):
    """The downloaded runtime cannot start on this host."""


_OLD_SYSTEM_LIBRARY = re.compile(rb"version `((?:GLIBC|GLIBCXX|CXXABI)_[0-9.]+)' not found")


_NO_SYSTEM_LIBRARY = re.compile(rb"error while loading shared libraries: ([\w.+-]+): cannot open")
#: Windows' own exit codes, as subprocess reports them.
_DLL_NOT_FOUND = 0xC0000135
_ILLEGAL_INSTRUCTION = (0xC000001D, -4)


def _run_probe(server: Path) -> subprocess.CompletedProcess:
    """List the devices with the new binary. The first start can take many
    seconds while the system scans it, so a cancel ends it early."""
    command = [str(server), "--list-devices"]
    process = subprocess.Popen(  # nosec B603 -- checksummed fixed release binary
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    deadline = time.monotonic() + bootstrap.PROBE_SECONDS
    try:
        while True:
            try:
                out, err = process.communicate(timeout=0.25)
                return subprocess.CompletedProcess(command, process.returncode, out, err)
            except subprocess.TimeoutExpired:
                _stop_if_cancelled()
                if time.monotonic() > deadline:
                    raise
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()


def _probe_failure(probe: subprocess.CompletedProcess) -> str:
    """Why the device probe failed, naming a missing (or outdated, #4607)
    system library or a processor the runtime is not built for."""
    if probe.returncode == _DLL_NOT_FOUND:
        return "a Windows system library the runtime needs is missing"
    if probe.returncode in _ILLEGAL_INSTRUCTION:
        return "the runtime needs a newer processor"
    absent = _NO_SYSTEM_LIBRARY.search(probe.stderr or b"")
    if absent:
        return f"the system library {absent.group(1).decode('ascii')} is missing"
    missing = _OLD_SYSTEM_LIBRARY.search(probe.stderr or b"")
    if missing:
        # Only the version token: the rest of the line holds local paths.
        return (
            f"this system's C libraries are older than the runtime needs: "
            f"{missing.group(1).decode('ascii')} is missing"
        )
    return f"device check exit code {probe.returncode}"


def status() -> dict:
    server, cli = _runtime_paths()
    managed = bootstrap.managed_runtime_dir()
    is_managed = bool(
        server
        and server.resolve() == (managed / bootstrap.binary_name()).resolve()
    )
    # An earlier pin keeps existing engines working, but it is reported as
    # not installed so Settings offers the update.
    legacy = bootstrap.legacy_runtime_version(server) if server and cli else None
    return {
        "supported": bootstrap.default_asset() is not None,
        "installed": server is not None and cli is not None and legacy is None,
        "managed": is_managed,
        "version": bootstrap.VERSION if server and cli and is_managed else None,
        "legacy_version": legacy,
        "platform": bootstrap.platform_slug(),
        "job": _snapshot(),
    }


def _download(url: str, destination: Path, digest: str, expected_size: int) -> None:
    try:
        pinned_download.download(
            url, str(destination), digest, expected_size,
            _downloaded,
            mirrors=pinned_download.github_mirrors(url),
            checkpoint=_stop_if_cancelled,
        )
    except (OSError, http.client.HTTPException, RuntimeError, ValueError) as exc:
        _stop_if_cancelled()
        if pinned_download.disk_is_full(exc):
            raise RuntimeInstallError(
                "The disk is full. Free some space, then install the audio.cpp runtime again."
            ) from exc
        if isinstance(exc, (PermissionError, FileNotFoundError)):
            raise  # the file on this computer; network errors arrive as URLError
        raise RuntimeInstallError(
            "The audio.cpp runtime could not be downloaded from github.com or gh-proxy.com. "
            "Check your internet connection, VPN or firewall, then try again."
        ) from exc


def _safe_destination(root: Path, name: str) -> Path:
    destination = (root / name.replace("\\", "/")).resolve()
    if destination != root and root not in destination.parents:
        raise RuntimeError("The audio.cpp archive contains an unsafe path")
    return destination


def _extract(archive: Path, destination: Path) -> None:
    destination.mkdir(parents=True)
    root = destination.resolve()
    if archive.suffix.lower() == ".zip":
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                _stop_if_cancelled()
                target = _safe_destination(root, member.filename)
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(member) as source, target.open("wb") as out:
                    shutil.copyfileobj(source, out)
        return
    with tarfile.open(archive, "r:*") as bundle:
        for member in bundle.getmembers():
            _stop_if_cancelled()
            target = _safe_destination(root, member.name)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                raise RuntimeError("The audio.cpp archive contains an unsupported link")
            target.parent.mkdir(parents=True, exist_ok=True)
            source = bundle.extractfile(member)
            if source is None:
                raise RuntimeError("The audio.cpp archive contains an unreadable file")
            with source, target.open("wb") as out:
                shutil.copyfileobj(source, out)
            target.chmod(member.mode & 0o700)


def _install() -> None:
    asset = bootstrap.default_asset()
    expected_size = bootstrap.default_asset_size()
    if asset is None or expected_size is None:
        raise RuntimeError("No audio.cpp runtime is published for this platform")
    filename, digest = asset
    url = (
        f"https://github.com/{bootstrap.GH_REPO}/releases/download/"
        f"{bootstrap.VERSION}/{filename}"
    )
    target = bootstrap.managed_runtime_dir()
    target.parent.mkdir(parents=True, exist_ok=True)
    # A scanner may still hold the probed binary when the context exits; a
    # leftover temp folder must not turn a finished install into an error.
    with pinned_download.unfinished_file(
        target.parent, digest, expected_size, Path(filename).suffix
    ) as archive, tempfile.TemporaryDirectory(
        prefix="audiocpp-install-", dir=target.parent, ignore_cleanup_errors=True
    ) as temp:
        temp_path = Path(temp)
        _download(url, archive, digest, expected_size)
        extracted = temp_path / "extracted"
        _extract(archive, extracted)
        candidates = sorted(
            extracted.rglob(bootstrap.binary_name()), key=lambda path: len(path.parts)
        )
        if not candidates:
            raise RuntimeError("The audio.cpp release does not contain its server")
        source_dir = candidates[0].parent
        cli_name = "audiocpp_cli.exe" if os.name == "nt" else "audiocpp_cli"
        if not (source_dir / cli_name).is_file():
            raise RuntimeError("The audio.cpp release does not contain its CLI")
        prepared = temp_path / "prepared"
        shutil.copytree(source_dir, prepared)
        for executable in (prepared / bootstrap.binary_name(), prepared / cli_name):
            executable.chmod(0o700)
        try:
            probe = _run_probe(prepared / bootstrap.binary_name())
            failure = None if probe.returncode == 0 else _probe_failure(probe)
        except subprocess.TimeoutExpired:
            failure = "device check timed out"
        except OSError as exc:
            failure = f"device check could not start: {type(exc).__name__}"
        _stop_if_cancelled()
        if failure:
            # Raised before anything is published: a runtime already in use
            # (including an earlier pin) stays in place and keeps working.
            raise RuntimeSelfCheckError(
                f"The audio.cpp {bootstrap.VERSION} runtime failed its self-check "
                f"on this computer ({failure}). Nothing was "
                "replaced; any audio.cpp runtime already installed stays in "
                "use. See docs/engines/audio-cpp.md."
            )
        global _publishing
        with _lock:
            _stop_if_cancelled()
            _publishing = True
        # Windows antivirus scans the binary the device probe just ran and
        # holds it for a moment, so publishing the folder at once failed with
        # WinError 5 (#2685). Wait that lock out instead of failing the install.
        if target.exists():
            retry_on_lock(lambda: shutil.rmtree(target))
        retry_on_lock(lambda: os.replace(prepared, target))
    bootstrap.invalidate()


def start_install(*, wait: bool = False) -> dict:
    current = status()
    if current["installed"]:
        return {"status": "already_installed", **current}
    if not current["supported"]:
        raise RuntimeError("No audio.cpp runtime is published for this platform")
    global _publishing
    with _lock:
        running = _job["state"] == "running"
        if not running:
            _job.update(state="running", progress=0.0, error=None, cancelling=False)
            _publishing = False
    if running:
        return {"status": "already_running", **status()}

    def worker() -> None:
        try:
            _install()
            _update(state="done", progress=1.0, error=None, cancelling=False)
        except _Cancelled:
            logger.info("audio.cpp runtime installation cancelled")
            _update(state="cancelled", progress=0.0, error=None, cancelling=False)
        except RuntimeInstallError as exc:
            logger.error("audio.cpp runtime installation failed: %s", exc)
            _update(state="error", error=str(exc), cancelling=False)
        except Exception:
            logger.exception("audio.cpp runtime installation failed")
            _update(
                state="error", cancelling=False,
                error="The audio.cpp runtime could not be installed. Check the backend log.",
            )

    if wait:
        worker()
    else:
        threading.Thread(target=worker, name="audiocpp-install", daemon=True).start()
    return {"status": "started", **status()}


def cancel_install() -> dict:
    """Stop a running install. A runtime already in use stays as it is."""
    with _lock:
        if _job["state"] != "running" or _publishing:
            return {"status": "not_running"}
        _job["cancelling"] = True
    return {"status": "cancelling"}


def reset_job_for_tests() -> None:
    _update(state="idle", progress=0.0, error=None, cancelling=False)
