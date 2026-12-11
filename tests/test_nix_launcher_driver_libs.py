"""The Nix launcher must expose NixOS's NVIDIA driver libraries (#4765).

NixOS keeps libcuda.so.1 in /run/opengl-driver/lib, off the loader's default
path. Without it on LD_LIBRARY_PATH the CUDA build of PyTorch sees no GPU and
runtime setup swaps it for the CPU build.
"""
from __future__ import annotations

import re
from pathlib import Path

FLAKE = (Path(__file__).resolve().parents[1] / "flake.nix").read_text(encoding="utf-8")


def test_launcher_adds_the_driver_libraries_on_nixos() -> None:
    hook = re.search(r"--run 'if \[ -e /etc/NIXOS \]; then export LD_LIBRARY_PATH=.*?; fi'", FLAKE, re.S)
    assert hook, "the NixOS-only launcher hook is missing"
    assert "/run/opengl-driver/lib" in hook.group(0)


def test_dev_shells_add_the_driver_libraries() -> None:
    paths = re.findall(r"LD_LIBRARY_PATH = lib\.makeLibraryPath \[[^\]]*\][^;]*;", FLAKE)
    assert len(paths) >= 2
    assert all("/run/opengl-driver/lib" in p for p in paths)
