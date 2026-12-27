"""Hash-pinned package lists for engine installs where PyPI cannot be reached.

Normal installs resolve from PyPI and do not use these. When PyPI fails, the
exact list for the engine and host is installed from a mirror. The mirror only
delivers files: the versions and SHA-256 hashes are fixed here, and only wheels
are accepted, so nothing it sends is run to build a package. The lists are
written by ``scripts/lock_engine_packages.py``.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from services.sidecar_install import SidecarSpec

_LOCKS = Path(__file__).resolve().parents[1] / "engines" / "locks"
_PYPI_MIRROR = "https://mirrors.aliyun.com/pypi/simple/"
_PYTORCH_MIRROR = "https://mirrors.aliyun.com/pytorch-wheels/"

# Engine -> the hosts and PyTorch builds that have a list ("default": PyPI's own).
# Not here: engines that need a package published only as source (VoxCPM2:
# argbind) and engines installed from a source checkout.
LOCKED_ENGINES: dict[str, tuple[tuple[str, str], ...]] = {
    "supertonic3": (("linux-x64", "default"), ("win-x64", "default"), ("mac-arm64", "default")),
    "pockettts": (("linux-x64", "cpu"), ("win-x64", "cpu"), ("mac-arm64", "default")),
    "qwen3-tts": (("linux-x64", "cu128"), ("win-x64", "cu128")),
    "cohere-transcribe": (
        ("linux-x64", "cpu"), ("win-x64", "cpu"), ("mac-arm64", "default"),
        ("linux-x64", "cu128"), ("win-x64", "cu128"),
    ),
}


def requirements(spec: "SidecarSpec", flavour: str) -> list[str]:
    """What the engine's install asks for, as requirement lines."""
    lines: list[str] = []
    args = list(spec.install_args)
    while args:
        arg = args.pop(0)
        if arg == "-r":
            text = Path(args.pop(0)).read_text(encoding="utf-8")
            lines += [line for raw in text.splitlines() if (line := raw.partition("#")[0].strip())]
        elif arg.startswith("-"):
            args.pop(0)  # --only-binary NAME: every package is a wheel here
        else:
            lines.append(arg)
    suffix = "" if flavour == "default" else f"+{flavour}"
    return lines + [pin + suffix for pin in spec.torch_pins]


def lock_path(engine_id: str, host: str, flavour: str) -> Path:
    return _LOCKS / engine_id / f"{host}-{flavour}.txt"


def _host(machine: str) -> Optional[str]:
    if machine in ("x86_64", "amd64"):
        return {"linux": "linux-x64", "win32": "win-x64"}.get(sys.platform)
    return "mac-arm64" if machine == "arm64" and sys.platform == "darwin" else None


def mirror_install_args(spec: "SidecarSpec", machine: str, cuda: bool) -> Optional[list[str]]:
    """``uv pip install`` arguments that need only the mirror, or None without a list."""
    host = _host(machine)
    if host is None:
        return None
    if host == "mac-arm64" or not (spec.torch_pins or spec.cpu_torch_index):
        flavour = "default"
    else:
        flavour = "cu128" if cuda and spec.torch_pins else "cpu"
    if (host, flavour) not in LOCKED_ENGINES.get(spec.engine_id, ()):
        return None
    path = lock_path(spec.engine_id, host, flavour)
    if not path.is_file():
        return None
    args = ["--no-deps", "--require-hashes", "--only-binary", ":all:", "--default-index", _PYPI_MIRROR]
    if flavour != "default":
        args += ["--find-links", f"{_PYTORCH_MIRROR}{flavour}/"]
    return [*args, "-r", str(path)]
