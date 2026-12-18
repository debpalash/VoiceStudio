"""The MAS runtime swaps Accelerate-linked SciPy for its locked OpenBLAS wheel."""
import importlib.util
from pathlib import Path
import re
import sys
import tomllib

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load():
    spec = importlib.util.spec_from_file_location("mas_openblas_wheels", ROOT / "scripts/mas_openblas_wheels.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_locked_scipy_resolves_to_its_hash_pinned_openblas_wheel():
    tool = load()
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    # The MAS runtime is CPython 3.11; check every SciPy the lock offers it.
    versions = [p["version"] for p in lock["package"] if p["name"] == "scipy"
                and any("-cp311-cp311-macosx_" in w["url"] for w in p.get("wheels", []))]
    assert versions
    for version in versions:
        [line] = tool.requirements(lock, {"scipy": version}, "cp311")
        assert re.fullmatch(rf"scipy @ https://\S+/scipy-{re.escape(version)}-cp311-cp311-macosx_12_0_arm64\.whl"
                            r" --hash=sha256:[0-9a-f]{64}", line)


def test_missing_openblas_wheel_fails_instead_of_keeping_accelerate():
    tool = load()
    lock = {"package": [{"name": "scipy", "version": "9.9", "wheels": [
        {"url": "https://x/scipy-9.9-cp311-cp311-macosx_14_0_arm64.whl", "hash": "sha256:" + "0" * 64}]}]}
    with pytest.raises(SystemExit, match="no single scipy"):
        tool.requirements(lock, {"scipy": "9.9"}, "cp311")
    assert tool.requirements(lock, {}, "cp311") == []


def test_mas_workflow_installs_the_openblas_wheels_before_staging():
    workflow = (ROOT / ".github/workflows/mac-app-store.yml").read_text(encoding="utf-8")
    sync = workflow.index("uv sync --frozen")
    swap = workflow.index("scripts/mas_openblas_wheels.py --lock", sync)
    install = workflow.index("uv pip install --no-config", swap)
    assert "--require-hashes" in workflow[install:workflow.index("\n", install)]
    assert sync < swap < install < workflow.index("scripts/stage_mas_python.py")


def test_release_tag_builds_refuse_tags_without_the_fix():
    workflow = (ROOT / ".github/workflows/mac-app-store.yml").read_text(encoding="utf-8")
    checkout = workflow.index('git checkout --detach "refs/tags/$RELEASE_TAG"', workflow.index("scripts/stage_mas_python.py") - 4000)
    guard = workflow.index("[[ -f scripts/mas_openblas_wheels.py ]] ||", checkout)
    assert guard < workflow.index("uv sync --frozen", checkout)
