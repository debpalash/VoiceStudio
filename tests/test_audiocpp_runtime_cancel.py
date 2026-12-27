"""Cancelling the audio.cpp runtime install at each of its steps."""
from __future__ import annotations

import importlib
import os
import time
import zipfile

import pytest


@pytest.fixture
def world(monkeypatch, tmp_path):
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

    def step(name):
        installer.at.pop(name, lambda: None)()

    def download(_url, dest, _digest, _size, on_progress, *, mirrors):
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
    monkeypatch.setattr(installer.subprocess, "run", run)
    monkeypatch.setattr(installer.os, "replace", replace)
    yield installer, target
    installer.reset_job_for_tests()
    del installer.at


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
    assert [path.name for path in target.parent.iterdir()] == ["runtime"]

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


def test_too_late_to_cancel_while_the_runtime_is_put_in_place(world):
    installer, target = world
    answers = []
    installer.at["publish"] = lambda: answers.append(installer.cancel_install())
    installer.start_install(wait=True)
    assert answers == [{"status": "not_running"}]
    assert installer._snapshot()["state"] == "done" and not (target / "previous").exists()


def test_nothing_to_cancel(world):
    assert world[0].cancel_install() == {"status": "not_running"}
