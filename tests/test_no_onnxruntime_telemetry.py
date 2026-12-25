"""ONNX Runtime must never report usage: nothing leaves the machine without a yes."""
import os
import re
import subprocess
import sys
from importlib import metadata
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SWITCH = "ORT_DISABLE_TELEMETRY"


@pytest.mark.parametrize("folder, package", [("backend", "core"), (".", "omnivoice")])
@pytest.mark.parametrize("inherited", [None, "0"])
def test_importing_the_package_turns_reporting_off(folder, package, inherited):
    env = {k: v for k, v in os.environ.items() if k != SWITCH}
    if inherited is not None:
        env[SWITCH] = inherited
    code = f"import {package}, os, sys; print(os.environ[{SWITCH!r}], 'onnxruntime' in sys.modules)"
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT / folder, env=env,
        capture_output=True, text=True, timeout=120, check=True,
    ).stdout
    assert out.split() == ["1", "False"]


def test_the_backend_imports_core_before_any_third_party_package():
    source = (ROOT / "backend/main.py").read_text(encoding="utf-8")
    imported = re.findall(r"^(?:from|import) ([\w]+)", source, re.M)
    before = imported[: imported.index("core")]
    assert set(before) <= set(sys.stdlib_module_names), before


def test_docker_and_the_desktop_app_turn_it_off_too():
    assert f"ENV {SWITCH}=1" in (ROOT / "deploy/Dockerfile").read_text(encoding="utf-8")
    assert f"env.{SWITCH} = '1'" in (ROOT / "electron/src/main/backend.ts").read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform == "win32", reason="Windows builds log to the system instead of uploading")
def test_the_installed_library_still_honours_the_switch():
    """An upgrade that renames the switch would silently start reporting again."""
    try:
        files = metadata.files("onnxruntime") or []
    except metadata.PackageNotFoundError:
        pytest.skip("onnxruntime is not installed")
    binaries = [
        path.read_bytes() for path in (Path(f.locate()) for f in files)
        if path.suffix in {".so", ".dylib"} or ".so." in path.name
    ]
    uploading = [data for data in binaries if b"events.data.microsoft.com" in data]
    assert all(SWITCH.encode() in data for data in uploading)
