"""Cancelling the audio.cpp runtime install at each of its steps."""
from __future__ import annotations

import importlib
import os
import sys
import threading
import time
import zipfile

import pytest


@pytest.fixture
def world(monkeypatch, tmp_path):
    """An installer whose steps run a test's own function first."""
    installer = importlib.import_module("services.audiocpp_runtime_install")
    bootstrap = installer.bootstrap
    target = tmp_path / "audio-cpp" / "runtime"
    target.mkdir(parents=True)
    (target / "previous").write_bytes(b"kept")
    monkeypatch.setattr(bootstrap, "default_asset", lambda: ("runtime.zip", "0" * 64))
    monkeypatch.setattr(bootstrap, "default_asset_size", lambda: 1)
    monkeypatch.setattr(bootstrap, "managed_runtime_dir", lambda: target)
    monkeypatch.setattr(installer, "status", lambda: {"installed": False, "supported": True})
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    installer.reset_job_for_tests()
    installer.at = {}
    installer.real_download = installer.pinned_download.download

    def step(name):
        installer.at.pop(name, lambda: None)()

    def download(_url, dest, _digest, _size, on_progress, *, mirrors, checkpoint):
        step("download")
        on_progress(0.5)
        with zipfile.ZipFile(dest, "w") as bundle:
            for name in ("audiocpp_server", "audiocpp_cli"):
                bundle.writestr(f"bin/{name}.exe" if os.name == "nt" else f"bin/{name}", b"x")
        step("downloaded")

    class Probe:
        returncode = 0
        stderr = b""

    def run(*_args, **_kwargs):
        step("check")
        return Probe()

    real_replace = os.replace

    def replace(source, dest):
        step("publish")
        return real_replace(source, dest)

    monkeypatch.setattr(installer.pinned_download, "download", download)
    installer.real_probe = installer._run_probe
    monkeypatch.setattr(installer, "_run_probe", run)
    monkeypatch.setattr(installer.os, "replace", replace)
    yield installer, target
    installer.reset_job_for_tests()
    del installer.at, installer.real_download, installer.real_probe


@pytest.mark.parametrize("moment", ["download", "downloaded", "check"])
def test_a_cancel_stops_it_and_keeps_the_runtime_in_use(world, moment):
    installer, target = world
    answers = []
    installer.at[moment] = lambda: answers.append(installer.cancel_install())
    installer.start_install(wait=True)
    assert answers == [{"status": "cancelling"}]
    assert installer._snapshot() == {
        "state": "cancelled", "progress": 0.0, "error": None, "cancelling": False}
    assert [path.name for path in target.iterdir()] == ["previous"]
    assert [path.name for path in target.parent.iterdir() if path.suffix != ".lock"] == ["runtime"]

    installer.start_install(wait=True)
    assert installer._snapshot()["state"] == "done"
    assert not (target / "previous").exists()


def test_a_connection_that_fails_after_the_cancel_is_not_an_error(world, monkeypatch):
    installer, _target = world

    def fails(*_args, **_kwargs):
        installer.cancel_install()
        raise OSError("connection reset")

    monkeypatch.setattr(installer.pinned_download, "download", fails)
    installer.start_install(wait=True)
    assert installer._snapshot()["state"] == "cancelled"


@pytest.mark.parametrize("moment", ["first try", "wait"])
def test_servers_that_never_answer_do_not_hold_up_a_cancel(world, monkeypatch, moment):
    """No byte arrives, so nothing reports progress."""
    installer, _target = world
    monkeypatch.setattr(installer.pinned_download, "download", installer.real_download)
    tries, waits = [], []

    def silent(*_args, **_kwargs):
        tries.append(1)
        if moment == "first try":
            installer.cancel_install()
        raise TimeoutError("timed out")

    def wait(seconds):
        waits.append(seconds)
        installer.cancel_install()

    monkeypatch.setattr("urllib.request.urlopen", silent)
    monkeypatch.setattr(installer.pinned_download.time, "sleep", wait)
    installer.start_install(wait=True)
    assert installer._snapshot()["state"] == "cancelled"
    assert (len(tries), waits) == ((1, []) if moment == "first try" else (2, [1]))


def test_a_slow_first_start_does_not_hold_up_a_cancel(world, monkeypatch, tmp_path):
    """The system scans a new program before it runs: 16 seconds on a Mac."""
    installer, _target = world
    started = []
    real_popen = installer.subprocess.Popen

    def slow(_command, **kwargs):
        started.append(real_popen([sys.executable, "-c", "import time; time.sleep(60)"], **kwargs))
        installer.cancel_install()
        return started[0]

    monkeypatch.setattr(installer, "_run_probe", installer.real_probe)
    monkeypatch.setattr(installer.subprocess, "Popen", slow)
    worker = threading.Thread(target=installer.start_install, kwargs={"wait": True}, daemon=True)
    worker.start()
    worker.join(15)
    stopped = not worker.is_alive() and started[0].poll() is not None
    started[0].kill()  # only after a failure
    worker.join(15)
    assert stopped and installer._snapshot()["state"] == "cancelled"


def test_too_late_to_cancel_while_the_runtime_is_put_in_place(world):
    installer, target = world
    answers = []
    installer.at["publish"] = lambda: answers.append(installer.cancel_install())
    installer.start_install(wait=True)
    assert answers == [{"status": "not_running"}]
    assert installer._snapshot()["state"] == "done" and not (target / "previous").exists()


def test_nothing_to_cancel(world):
    assert world[0].cancel_install() == {"status": "not_running"}
