import errno
import hashlib
import io
import os
import re
from pathlib import Path
import threading
import time
from urllib.error import HTTPError, URLError
import zipfile

import pytest

from engines.audiocpp import bootstrap
from services import audiocpp_runtime_install as installer


def test_managed_runtime_participates_in_binary_resolution(monkeypatch, tmp_path):
    monkeypatch.setattr(bootstrap, "managed_runtime_dir", lambda: tmp_path)

    assert tmp_path / bootstrap.binary_name() in bootstrap._probe_paths()


def test_runtime_status_recognizes_matching_managed_cli(monkeypatch, tmp_path):
    server = tmp_path / bootstrap.binary_name()
    cli = tmp_path / ("audiocpp_cli.exe" if os.name == "nt" else "audiocpp_cli")
    server.write_bytes(b"server")
    cli.write_bytes(b"cli")
    cli.chmod(0o700)
    monkeypatch.setattr(bootstrap, "resolve_server_binary", lambda: server)
    monkeypatch.setattr(bootstrap, "managed_runtime_dir", lambda: tmp_path)

    status = installer.status()

    assert status["installed"] is True
    assert status["managed"] is True
    assert status["version"] == bootstrap.VERSION


def test_runtime_status_does_not_guess_user_managed_version(monkeypatch, tmp_path):
    user_dir = tmp_path / "user-runtime"
    managed_dir = tmp_path / "managed-runtime"
    user_dir.mkdir()
    server = user_dir / bootstrap.binary_name()
    cli = user_dir / ("audiocpp_cli.exe" if os.name == "nt" else "audiocpp_cli")
    server.write_bytes(b"server")
    cli.write_bytes(b"cli")
    cli.chmod(0o700)
    monkeypatch.setattr(bootstrap, "resolve_server_binary", lambda: server)
    monkeypatch.setattr(bootstrap, "managed_runtime_dir", lambda: managed_dir)

    status = installer.status()

    assert status["installed"] is True
    assert status["managed"] is False
    assert status["version"] is None


def _legacy_runtime(monkeypatch, tmp_path):
    """An app-managed runtime from the previous pin, current pin absent."""
    legacy_dir = tmp_path / "audio-cpp" / "0.7.4" / bootstrap.platform_slug()
    legacy_dir.mkdir(parents=True)
    server = legacy_dir / bootstrap.binary_name()
    cli = legacy_dir / ("audiocpp_cli.exe" if os.name == "nt" else "audiocpp_cli")
    for path in (server, cli):
        path.write_bytes(b"legacy")
        path.chmod(0o700)
    monkeypatch.delenv(bootstrap.BIN_ENV, raising=False)
    monkeypatch.delenv(bootstrap.DIR_ENV, raising=False)
    monkeypatch.setattr(bootstrap, "_PKG_BIN_DIR", tmp_path / "no-pkg-bin")
    monkeypatch.setattr(
        bootstrap, "managed_runtime_dir", lambda: tmp_path / "audio-cpp" / "current"
    )
    monkeypatch.setattr(bootstrap, "legacy_runtime_dirs", lambda: [legacy_dir])
    monkeypatch.setattr(bootstrap, "LEGACY_VERSIONS", ("v0.7.4",))
    return server


def test_previous_pin_keeps_existing_engines_running_after_a_bump(monkeypatch, tmp_path):
    # #3129: bumping VERSION moves the managed directory. A user's working
    # v0.7.4 runtime must keep serving installed models until they update.
    server = _legacy_runtime(monkeypatch, tmp_path)

    assert bootstrap.resolve_server_binary() == server
    assert bootstrap.is_installed() is True


def test_previous_pin_is_offered_as_an_update(monkeypatch, tmp_path):
    _legacy_runtime(monkeypatch, tmp_path)

    status = installer.status()

    assert status["installed"] is False
    assert status["legacy_version"] == "v0.7.4"
    assert status["managed"] is False


def test_current_pin_wins_over_the_previous_pin(monkeypatch, tmp_path):
    _legacy_runtime(monkeypatch, tmp_path)
    current = tmp_path / "audio-cpp" / "current"
    current.mkdir()
    (current / bootstrap.binary_name()).write_bytes(b"current")
    (current / bootstrap.binary_name()).chmod(0o700)

    assert bootstrap.resolve_server_binary() == current / bootstrap.binary_name()
    assert bootstrap.legacy_runtime_version(bootstrap.resolve_server_binary()) is None


def _serve(monkeypatch, answers):
    """Answer each host with bytes, or raise; returns the hosts asked."""
    asked = []

    def urlopen(request, timeout=None):
        host = request.full_url.split("/")[2]
        asked.append(host)
        answer = answers[host]
        if isinstance(answer, Exception):
            raise answer
        response = io.BytesIO(answer)
        response.headers = {"Content-Length": str(len(answer))}
        response.status = 200
        return response

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    return asked


def _fetch_runtime(destination, payload):
    installer._download("https://github.com/example/runtime.zip", destination,
                        hashlib.sha256(payload).hexdigest(), len(payload))


@pytest.mark.parametrize("github", [URLError("blocked"), b"<html>sign in</html>", b"tampered with bytes"])
def test_runtime_comes_from_the_second_server_when_github_fails(monkeypatch, tmp_path, github):
    payload = b"checksummed runtime"
    asked = _serve(monkeypatch, {"github.com": github, "gh-proxy.com": payload})
    destination = tmp_path / "runtime.zip"

    _fetch_runtime(destination, payload)

    assert destination.read_bytes() == payload
    assert asked == ["github.com", "gh-proxy.com"]


@pytest.mark.parametrize(("error", "message"), [
    (URLError("blocked"), "github.com or gh-proxy.com"),
    (HTTPError("https://x.test", 507, "No space left on device", {}, None), "github.com or gh-proxy.com"),
    (OSError(errno.ENOSPC, "No space left on device"), "disk is full"),
])
def test_a_failed_download_tells_the_user_what_to_do(monkeypatch, tmp_path, error, message):
    _serve(monkeypatch, {"github.com": error, "gh-proxy.com": error})
    monkeypatch.setattr(bootstrap, "default_asset", lambda: ("runtime.zip", "0" * 64))
    monkeypatch.setattr(bootstrap, "default_asset_size", lambda: 10)
    monkeypatch.setattr(bootstrap, "managed_runtime_dir", lambda: tmp_path / "runtime")
    monkeypatch.setattr(bootstrap, "resolve_server_binary", lambda: tmp_path / "missing")
    installer.reset_job_for_tests()

    installer.start_install(wait=True)

    job = installer.status()["job"]
    installer.reset_job_for_tests()
    assert job["state"] == "error"
    assert message in job["error"]


def test_a_local_file_error_is_not_blamed_on_the_network(monkeypatch, tmp_path):
    _serve(monkeypatch, {"github.com": PermissionError(errno.EACCES, "denied"),
                         "gh-proxy.com": PermissionError(errno.EACCES, "denied")})
    with pytest.raises(PermissionError):
        _fetch_runtime(tmp_path / "runtime.zip", b"runtime")


def test_runtime_zip_rejects_parent_traversal(tmp_path):
    archive = tmp_path / "runtime.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("../outside.exe", b"unsafe")

    with pytest.raises(RuntimeError, match="unsafe path"):
        installer._extract(archive, tmp_path / "target")

    assert not (tmp_path / "outside.exe").exists()


def test_pinned_runtime_assets_have_published_sizes_and_sha256():
    assert set(bootstrap._ASSETS) == set(bootstrap._ASSET_SIZES)
    for slug, (filename, digest) in bootstrap._ASSETS.items():
        assert filename.startswith(f"audio-{bootstrap.VERSION}-bin-")
        assert len(digest) == 64 and set(digest) <= set("0123456789abcdef")
        assert bootstrap._ASSET_SIZES[slug] > 20_000_000


def test_runtime_pin_supports_drama3_and_keeps_the_previous_pin_as_fallback():
    # fish_drama3 first ships in v0.9.3 (#3129).
    version = tuple(int(part) for part in bootstrap.VERSION.removeprefix("v").split("."))
    assert version >= (0, 9, 3)
    assert bootstrap.VERSION not in bootstrap.LEGACY_VERSIONS
    assert "v0.7.4" in bootstrap.LEGACY_VERSIONS


def test_drama3_minimum_is_one_version_across_guards_and_docs():
    # Drama 3 (``fish_drama3``) first ships in audio.cpp v0.9.3 (#3129). The
    # guards, the docstrings and the user docs must all name that one minimum.
    def parse(tag: str) -> tuple[int, ...]:
        return tuple(int(part) for part in tag.removeprefix("v").split("."))

    minimum = (0, 9, 3)
    assert set(bootstrap.PRE_DRAMA3_VERSIONS) == {
        tag for tag in bootstrap.LEGACY_VERSIONS if parse(tag) < minimum
    }
    root = Path(__file__).resolve().parents[1]
    texts = [
        (root / "docs" / "engines" / "audio-cpp.md").read_text(encoding="utf-8"),
        (root / "backend" / "engines" / "audiocpp" / "__init__.py").read_text(encoding="utf-8"),
        (root / "backend" / "engines" / "audiocpp" / "bootstrap.py").read_text(encoding="utf-8"),
    ]
    stated = {
        match
        for text in texts
        for match in re.findall(r"v(\d+\.\d+\.\d+) or newer|>= v(\d+\.\d+\.\d+)", text)
    }
    versions = {a or b for a, b in stated}
    assert versions == {"0.9.3"}


def test_documented_runtime_checksums_match_the_pins():
    doc = (Path(__file__).resolve().parents[1] / "docs" / "engines" / "audio-cpp.md").read_text(
        encoding="utf-8"
    )
    assert f"releases/tag/{bootstrap.VERSION})" in doc
    for filename, digest in bootstrap._ASSETS.values():
        assert f"| `{filename}` | `{digest}` |" in doc


def test_failed_self_check_reports_clearly_and_keeps_the_old_runtime(monkeypatch, tmp_path):
    target = _stub_release(monkeypatch, tmp_path)
    target.mkdir(parents=True)
    (target / "previous").write_bytes(b"kept")

    class FailedProbe:
        returncode = 3
        stderr = b""

    monkeypatch.setattr(installer, "_run_probe", lambda *_a, **_k: FailedProbe())
    monkeypatch.setattr(installer, "status", lambda: {"installed": False, "supported": True})
    installer.reset_job_for_tests()

    installer.start_install(wait=True)

    job = installer._snapshot()
    assert job["state"] == "error"
    assert f"{bootstrap.VERSION} runtime failed its self-check" in job["error"]
    assert "exit code 3" in job["error"]
    assert (target / "previous").read_bytes() == b"kept"
    installer.reset_job_for_tests()


def test_self_check_names_an_outdated_system_library_without_paths():
    probe = installer.subprocess.CompletedProcess(
        [],
        1,
        b"",
        b"/home/someone/engines/audiocpp_server: /usr/lib/x86_64-linux-gnu/libm.so.6: "
        b"version `GLIBC_2.43' not found (required by /home/someone/engines/audiocpp_server)",
    )
    reason = installer._probe_failure(probe)
    assert "GLIBC_2.43 is missing" in reason
    assert "/home/" not in reason
    assert installer._probe_failure(installer.subprocess.CompletedProcess([], 3, b"", b"")) == (
        "device check exit code 3"
    )


@pytest.mark.parametrize(("code", "stderr", "expected"), [
    (0xC0000135, b"", "Windows system library the runtime needs is missing"),
    (0xC000001D, b"", "needs a newer processor"),
    (-4, b"", "needs a newer processor"),
    (127, b"/home/someone/audiocpp_server: error while loading shared libraries: "
          b"libgomp.so.1: cannot open shared object file", "library libgomp.so.1 is missing"),
])
def test_self_check_says_what_the_computer_lacks(code, stderr, expected):
    reason = installer._probe_failure(installer.subprocess.CompletedProcess([], code, b"", stderr))
    assert expected in reason
    assert "/home/" not in reason and str(code) not in reason

def test_self_check_that_cannot_start_is_reported(monkeypatch, tmp_path):
    _stub_release(monkeypatch, tmp_path)

    def run(*_args, **_kwargs):
        raise OSError(errno.ENOEXEC, "Exec format error")

    monkeypatch.setattr(installer, "_run_probe", run)

    with pytest.raises(installer.RuntimeSelfCheckError, match="could not start: OSError"):
        installer._install()


def _stub_release(monkeypatch, tmp_path):
    """Point the installer at a local zip holding the server and CLI."""
    target = tmp_path / "engines" / "audio-cpp" / bootstrap.VERSION / "runtime"
    cli_name = "audiocpp_cli.exe" if os.name == "nt" else "audiocpp_cli"
    monkeypatch.setattr(bootstrap, "default_asset", lambda: ("runtime.zip", "0" * 64))
    monkeypatch.setattr(bootstrap, "default_asset_size", lambda: 1)
    monkeypatch.setattr(bootstrap, "managed_runtime_dir", lambda: target)

    def download(_url, destination, _digest, _size):
        with zipfile.ZipFile(destination, "w") as bundle:
            bundle.writestr(f"bin/{bootstrap.binary_name()}", b"server")
            bundle.writestr(f"bin/{cli_name}", b"cli")

    class Probe:
        returncode = 0

    monkeypatch.setattr(installer, "_download", download)
    monkeypatch.setattr(installer, "_run_probe", lambda *_a, **_k: Probe())
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    return target


def _scanner_lock(path):
    error = PermissionError(errno.EACCES, "Access is denied", str(path))
    error.winerror = 5
    return error


def test_install_waits_out_a_scanner_lock_on_the_probed_runtime(monkeypatch, tmp_path):
    # #2685: right after the device probe runs the new binary, Windows
    # antivirus holds it, and publishing the folder failed with WinError 5.
    target = _stub_release(monkeypatch, tmp_path)
    original_replace = os.replace
    attempts = []

    def replace(src, dst):
        if Path(dst) == target:
            attempts.append(dst)
            if len(attempts) < 3:
                raise _scanner_lock(src)
        return original_replace(src, dst)

    monkeypatch.setattr(installer.os, "replace", replace)

    installer._install()

    assert len(attempts) == 3
    assert (target / bootstrap.binary_name()).read_bytes() == b"server"


def test_install_still_reports_a_lock_that_never_clears(monkeypatch, tmp_path):
    target = _stub_release(monkeypatch, tmp_path)
    attempts = []

    def replace(src, dst):
        attempts.append(dst)
        raise _scanner_lock(src)

    monkeypatch.setattr(installer.os, "replace", replace)

    with pytest.raises(PermissionError):
        installer._install()

    assert 1 < len(attempts) <= 10
    assert not target.exists()


def test_install_does_not_retry_errors_that_are_not_locks(monkeypatch, tmp_path):
    _stub_release(monkeypatch, tmp_path)
    attempts = []

    def replace(src, dst):
        attempts.append(dst)
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(installer.os, "replace", replace)

    with pytest.raises(OSError, match="No space"):
        installer._install()

    assert len(attempts) == 1


def test_a_slow_first_start_is_tried_again_in_the_background(monkeypatch):
    clock, waited, answer = [1000.0], [], threading.Event()

    def run(command, **kwargs):
        waited.append(kwargs["timeout"])
        if len(waited) == 1:
            raise bootstrap.subprocess.TimeoutExpired("x", 1)
        assert answer.wait(20)
        return bootstrap.subprocess.CompletedProcess(command, 0, "ok", "")

    monkeypatch.setattr(bootstrap.subprocess, "run", run)
    monkeypatch.setattr(bootstrap.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(bootstrap, "parse_device_list", lambda text: (text,))
    bootstrap.invalidate()
    try:
        for later in (0, 0, 301, 0):  # nobody waits for the second look, and there is one
            clock[0] += later
            with pytest.raises(RuntimeError, match="timed out"):
                bootstrap._probe_devices("server")
        answer.set()
        for thread in threading.enumerate():
            if thread.name == "audiocpp-probe":
                thread.join(20)
        assert bootstrap._probe_devices("server") == ("ok",)
        assert len(waited) == 2 and min(waited) >= 30
    finally:
        answer.set()
        bootstrap.invalidate()
