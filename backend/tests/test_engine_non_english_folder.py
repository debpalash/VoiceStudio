"""Engines must install into a folder with non-English characters.

Real failure on Windows: uv wrote the folder into a ``.pth`` file as UTF-8,
Python 3.11 read it in the system code page and could not start. These live
here, not in tests/, because CI runs this folder on Windows too.
"""
import dataclasses
import importlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from engines._pth_ascii import ascii_safe_pth_text, make_pth_files_ascii
from services import sidecar_install as si

FOLDER = "\u6d4f\u89c8\u5668\u4e0b\u8f7d it's"  # a real user's folder name, plus a quote


@pytest.fixture
def install(tmp_path):
    """A real environment as uv's editable install leaves it."""
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is not installed here")
    checkout = tmp_path / FOLDER / "engine"
    (checkout / "src").mkdir(parents=True)
    (checkout / "src" / "engine_in_chinese_folder.py").write_text("OK = 1\n")
    venv = checkout / ".venv"
    subprocess.run([uv, "venv", "-q", str(venv), "--python", sys.executable], check=True)

    def write_pth():
        [site] = [p for p in venv.rglob("site-packages") if p.is_dir()]
        pth = site / "_editable_impl_engine.pth"
        pth.write_bytes(f"# \u6d4f\n{checkout / 'src'}".encode("utf-8"))
        return pth

    return checkout, si._venv_python(venv), write_pth


def _can_import(python):
    run = subprocess.run([str(python), "-c", "import engine_in_chinese_folder"], capture_output=True)
    return run.returncode == 0


def test_a_healed_environment_starts_and_finds_the_engine(install):
    checkout, python, write_pth = install
    pth = write_pth()
    assert make_pth_files_ascii(checkout / ".venv") == [pth]
    assert pth.read_bytes().isascii()
    assert _can_import(python)
    assert make_pth_files_ascii(checkout / ".venv") == [], "a healed file is left alone"


def test_other_lines_are_kept():
    text = "import sys; x = 1\n/plain/path\nimport \u6d4f\n"
    healed = ascii_safe_pth_text(text)
    assert healed.isascii()
    assert healed.split("\n")[:2] == ["import sys; x = 1", "/plain/path"]
    assert "builtins.exec(" in healed


def _spec(monkeypatch, checkout):
    # The environment here has this test run's Python, whichever that is.
    here = f"{sys.version_info[0]}.{sys.version_info[1]}"
    spec = dataclasses.replace(si.get_spec("indextts2"), compatible_python=(here,))
    monkeypatch.setattr(si, "managed_checkout", lambda _spec: checkout)
    monkeypatch.setattr(si, "_locate_uv", lambda: "uv")
    return spec


def test_a_repair_that_cannot_be_written_keeps_the_original(install, monkeypatch):
    checkout, _python, write_pth = install
    pth = write_pth()
    before = pth.read_bytes()
    real_write = Path.write_bytes

    def disk_full(path, data):
        real_write(path, data[:8])
        raise OSError("no space left on device")

    monkeypatch.setattr(Path, "write_bytes", disk_full)
    assert make_pth_files_ascii(checkout / ".venv") == []
    assert pth.read_bytes() == before
    assert not list(pth.parent.glob("*.tmp-*"))


def test_a_linked_environment_keeps_its_other_files(install, tmp_path, monkeypatch):
    checkout, _python, write_pth = install
    theirs = tmp_path / "their-environment"
    (checkout / ".venv").rename(theirs)
    try:
        (checkout / ".venv").symlink_to(theirs, target_is_directory=True)
    except OSError:
        pytest.skip("this system does not allow links")
    spec = _spec(monkeypatch, checkout)
    [site] = [p for p in theirs.rglob("site-packages") if p.is_dir()]
    other = site / "their-project.pth"
    other.write_bytes("/home/\u6d4f".encode("utf-8"))
    ours = site / "_editable_impl_engine.pth"

    def run_uv(_job, _argv, _env):
        ours.write_bytes(str(checkout / "src").encode("utf-8"))
        return 0

    monkeypatch.setattr(si, "_run_uv_install", run_uv)
    si._install_deps(spec, si._new_job(spec.engine_id))
    assert ours.read_bytes().isascii()
    assert other.read_bytes() == "/home/\u6d4f".encode("utf-8")


def test_the_installer_leaves_a_python_that_starts(install, monkeypatch):
    checkout, python, write_pth = install
    spec = _spec(monkeypatch, checkout)

    def run_uv(_job, _argv, _env):
        write_pth()
        return 0

    monkeypatch.setattr(si, "_run_uv_install", run_uv)
    si._install_deps(spec, si._new_job(spec.engine_id))
    [pth] = checkout.rglob("_editable_impl_engine.pth")
    assert pth.read_bytes().isascii()
    assert _can_import(python)


def test_retrying_repairs_an_earlier_broken_install(install, monkeypatch):
    checkout, python, write_pth = install
    spec = _spec(monkeypatch, checkout)
    pth = write_pth()
    job = si._new_job(spec.engine_id)
    si._step_create_venv(spec, job)
    assert pth.read_bytes().isascii()
    assert si._job_step(job, "create_venv")["detail"] == "venv already present", "nothing is downloaded again"


@pytest.mark.parametrize("engine", ["indextts", "moss_tts_v15", "dots_tts", "ming_tts", "confucius4"])
def test_engines_that_set_themselves_up_are_covered(engine, install, monkeypatch):
    checkout, python, write_pth = install
    bootstrap = importlib.import_module(f"engines.{engine}.bootstrap")
    (checkout / "requirements.txt").write_text("")

    def run(cmd, **_kw):
        if cmd[1] == "pip":
            write_pth()
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(bootstrap, "_ENGINES_VENV_DIR", checkout / ".venv")
    monkeypatch.setattr(bootstrap, "_locate_uv", lambda: "uv")
    monkeypatch.setattr(bootstrap, "_uv_env", lambda: None)
    [probe] = [name for name in vars(bootstrap) if name.startswith("_venv_can_import")]
    monkeypatch.setattr(bootstrap, probe, lambda _python: "yes")
    with monkeypatch.context() as patched:
        patched.setattr(bootstrap.subprocess, "run", run)
        assert Path(bootstrap._bootstrap_engines_venv(checkout)) == python
    assert _can_import(python)
    [pth] = checkout.rglob("_editable_impl_engine.pth")
    assert pth.read_bytes().isascii()
