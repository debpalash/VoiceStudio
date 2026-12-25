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
    monkeypatch.setattr(bootstrap, f"_venv_can_import_{_probe_name(bootstrap)}", lambda _python: "yes")

    python = Path(bootstrap._bootstrap_engines_venv(clone))

    assert python.is_file() and python.is_relative_to(venv)
    assert installs, "the engine's packages were not installed"
    assert downloaded.exists(), "finished downloads were thrown away"


def _probe_name(bootstrap) -> str:
    [name] = [n for n in vars(bootstrap) if n.startswith("_venv_can_import_")]
    return name.removeprefix("_venv_can_import_")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file ownership")
def test_a_folder_made_by_this_process_counts_as_ours(tmp_path):
    """Run as administrator, Windows gives new files to the Administrators group."""
    from utils import espeak_data

    made = tmp_path / "made-here"
    made.mkdir()
    assert espeak_data._windows_owned_by_me(made) is True
    # Belongs to TrustedInstaller or SYSTEM, never to the person running this.
    assert espeak_data._windows_owned_by_me(Path("C:/Windows/System32/ntdll.dll")) is False
