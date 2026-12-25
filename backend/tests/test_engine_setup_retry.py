"""An engine whose first setup was interrupted must be able to try again.

These live here, not in tests/, because CI runs this folder on Windows too.
"""
import importlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ENGINES = ["indextts", "moss_tts_v15", "dots_tts", "ming_tts", "confucius4"]


@pytest.mark.parametrize("engine", ENGINES)
def test_setup_continues_after_an_interrupted_one(engine, tmp_path, monkeypatch):
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is not installed here")
    bootstrap = importlib.import_module(f"engines.{engine}.bootstrap")
    venv = tmp_path / "engine" / ".venv"
    downloaded = venv / "downloaded-earlier"
    downloaded.parent.mkdir(parents=True)
    downloaded.write_bytes(b"x")
    clone = tmp_path / "clone"
    clone.mkdir()
    (clone / "requirements.txt").write_text("")  # what Ming and Confucius4 install from
    real_run = subprocess.run
    installs = []

    def run(cmd, **kw):
        if cmd[1] == "venv":  # the real uv, with the Python already here
            if "--python" in cmd:
                at = cmd.index("--python")
                cmd = [*cmd[:at], *cmd[at + 2:]]
            return real_run([*cmd, "--python", sys.executable], **kw)
        installs.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(bootstrap, "_ENGINES_VENV_DIR", venv)
    monkeypatch.setattr(bootstrap, "_locate_uv", lambda: uv)
    monkeypatch.setattr(bootstrap, "_uv_env", lambda: None)
    monkeypatch.setattr(bootstrap.subprocess, "run", run)
    [probe] = [name for name in vars(bootstrap) if name.startswith(("_venv_can_import", "_can_import"))]
    monkeypatch.setattr(bootstrap, probe, lambda _python: "yes")

    python = Path(bootstrap._bootstrap_engines_venv(clone))

    assert python.is_file() and python.is_relative_to(venv)
    assert installs, "the engine's packages were not installed"
    assert downloaded.exists(), "finished downloads were thrown away"


@pytest.mark.parametrize("step", ["venv", "pip"])
@pytest.mark.parametrize("engine", ENGINES)
def test_setup_that_runs_out_of_time_says_to_try_again(engine, step, tmp_path, monkeypatch):
    bootstrap = importlib.import_module(f"engines.{engine}.bootstrap")
    clone = tmp_path / "clone"
    clone.mkdir()
    (clone / "requirements.txt").write_text("")

    def run(cmd, **kw):
        if cmd[1] == step:
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(bootstrap, "_ENGINES_VENV_DIR", tmp_path / ".venv")
    monkeypatch.setattr(bootstrap, "_locate_uv", lambda: "uv")
    monkeypatch.setattr(bootstrap, "_uv_env", lambda: None)
    monkeypatch.setattr(bootstrap.subprocess, "run", run)

    with pytest.raises(RuntimeError, match=r"stopped after \d+ minutes.*try again") as error:
        bootstrap._bootstrap_engines_venv(clone)
    assert str(clone) not in str(error.value), "the message should not be a raw command line"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file ownership")
def test_a_folder_made_by_this_process_counts_as_ours(tmp_path):
    """Run as administrator, Windows gives new files to the Administrators group."""
    from utils import espeak_data

    made = tmp_path / "made-here"
    made.mkdir()
    assert espeak_data._windows_owned_by_me(made) is True
    # Belongs to TrustedInstaller or SYSTEM, never to the person running this.
    assert espeak_data._windows_owned_by_me(Path("C:/Windows/System32/ntdll.dll")) is False


def test_the_speech_data_copy_is_made_once_and_reused(tmp_path):
    """With the real owner checks of this system, including an elevated Windows run."""
    from utils import espeak_data

    source = tmp_path / "espeak-ng-data"
    source.mkdir()
    (source / "phontab").write_bytes(b"x")
    first = espeak_data._cached_copy(source, tmp_path / "cache")
    assert first is not None
    assert espeak_data._cached_copy(source, tmp_path / "cache") == first
