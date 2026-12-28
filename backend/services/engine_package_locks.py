"""Hash-pinned package lists for engine installs where PyPI cannot be reached.

Normal installs resolve from PyPI and do not use these. When PyPI fails, the
exact list for the engine and host is installed from a mirror. The mirror only
delivers files: the versions and SHA-256 hashes are fixed here, and only wheels
are accepted. PyTorch's own builds come from its mirror. A few packages are published only as source: those are in a
second list, hash-pinned too, and are built with the setuptools of the first
list, never with a build tool resolved from the mirror. An engine's own source
checkout is then linked in the same way. The lists are written by
``scripts/lock_engine_packages.py``.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from services.sidecar_install import SidecarSpec

_LOCKS = Path(__file__).resolve().parents[1] / "engines" / "locks"
PYPI_MIRROR = "https://mirrors.aliyun.com/pypi/simple/"
_PYTORCH_MIRROR = "https://mirrors.aliyun.com/pytorch-wheels/"

_ALL = ("linux-x64", "win-x64", "mac-arm64")
_PINNED_TORCH = (("linux-x64", "cpu"), ("win-x64", "cpu"), ("mac-arm64", "default"),
                 ("linux-x64", "cu128"), ("win-x64", "cu128"))
_CUDA_INDEX = tuple((host, "default") for host in _ALL) + (("linux-x64", "cu128"), ("win-x64", "cu128"))
# Engine -> the hosts and PyTorch builds that have a list ("default": PyPI's own).
LOCKED_ENGINES: dict[str, tuple[tuple[str, str], ...]] = {
    "supertonic3": tuple((host, "default") for host in _ALL),
    "pockettts": _PINNED_TORCH[:3],
    "qwen3-tts": _PINNED_TORCH[3:],
    "cohere-transcribe": _PINNED_TORCH,
    "voxcpm2": _PINNED_TORCH,
    "cosyvoice": _PINNED_TORCH,
    "moss-soundeffect": (*_PINNED_TORCH[3:], ("mac-arm64", "default")),
    "indextts2": (("linux-x64", "cu128"), ("win-x64", "cu128"), ("mac-arm64", "default")),
    "moss-tts-v15": _PINNED_TORCH[3:],
    "moss-tts-nano": _CUDA_INDEX,
    "confucius4-tts": _CUDA_INDEX,
    "dots-tts": (("linux-x64", "default"),),  # on a Mac, pynini has to be compiled
    "ming-tts": (("linux-x64", "default"),),
    "zonos3-small": (("mac-arm64", "default"),),
    "ace-music-flash": (("linux-x64", "default"), ("win-x64", "cu130"), ("mac-arm64", "default")),
}


def spec_for(engine_id: str, host: str) -> "SidecarSpec":
    """The engine's install recipe on *host*, whatever runs this."""
    from services import sidecar_install as si

    if engine_id == "moss-soundeffect":
        return si._SFX_MLX_SPEC if host == "mac-arm64" else si._SFX_CUDA_SPEC
    return si.SPECS[engine_id]


def install_args(spec: "SidecarSpec", host: str) -> list[str]:
    """The engine's ``install_args`` as they are on *host*, whatever runs this."""
    args = list(spec.install_args)
    if spec.engine_id == "ace-music-flash":
        return ["-e", "{checkout}[mlx]" if host == "mac-arm64" else "{checkout}[pytorch]"]
    if spec.engine_id == "cosyvoice":
        from services.sidecar_install import _pyworld_install_args

        system, machine = ("win32", "amd64") if host == "win-x64" else ("linux", "x86_64")
        return [*args[:2], *_pyworld_install_args(system, machine)]
    return args


def spec_digest(spec: "SidecarSpec", host: str, flavour: str) -> str:
    """Changes with anything a list was made from; each list starts with it."""
    args = install_args(spec, host)
    ours = [Path(arg).read_text(encoding="utf-8") for arg in args if Path(arg).is_absolute()]
    args = [Path(arg).name if Path(arg).is_absolute() else arg for arg in args]
    made_from = [spec.tarball_url, args, ours, spec.torch_pins, spec.venv_args, flavour]
    return hashlib.sha256(json.dumps(made_from).encode()).hexdigest()


def lock_path(engine_id: str, host: str, flavour: str) -> Path:
    return _LOCKS / engine_id / f"{host}-{flavour}.txt"


def part_path(lock: Path, part: str) -> Path:
    """The list beside *lock* for its ``torch`` builds or its ``source`` packages."""
    return lock.with_name(f"{lock.stem}-{part}.txt")


def _host(machine: str) -> Optional[str]:
    if machine in ("x86_64", "amd64"):
        return {"linux": "linux-x64", "win32": "win-x64"}.get(sys.platform)
    return "mac-arm64" if machine == "arm64" and sys.platform == "darwin" else None


def _flavour(spec: "SidecarSpec", host: str, cuda: bool) -> str:
    """Which PyTorch build the normal install would take on this host."""
    if host == "mac-arm64":
        return "default"
    if spec.torch_pins:
        return "cu128" if cuda else "cpu"
    if spec.cpu_torch_index:
        return "cpu"
    if spec.uses_cuda_index:
        return "cu128" if cuda else "default"
    # The rest have one list per host; their own pyproject.toml picks the build.
    return next((f for h, f in LOCKED_ENGINES.get(spec.engine_id, ()) if h == host), "default")


def mirror_install_steps(
    spec: "SidecarSpec", machine: str, cuda: bool, checkout: Path,
) -> Optional[list[list[str]]]:
    """``uv pip install`` argument lists, run in order, that need only the mirror.

    None when this engine has no list for this host.
    """
    host = _host(machine)
    if host is None:
        return None
    flavour = _flavour(spec, host, cuda)
    path = lock_path(spec.engine_id, host, flavour)
    if (host, flavour) not in LOCKED_ENGINES.get(spec.engine_id, ()) or not path.is_file():
        return None
    mirror = ["--no-deps", "--require-hashes", "--default-index", PYPI_MIRROR]
    steps = [[*mirror, "--only-binary", ":all:", "-r", str(path)]]
    # On their own: with PyTorch's builds in reach, uv would take "0.8.1+cu128"
    # for a package pinned to PyPI's "0.8.1".
    torch = part_path(path, "torch")
    if torch.is_file():
        steps.append([*mirror, "--only-binary", ":all:",
                      "--find-links", f"{_PYTORCH_MIRROR}{flavour}/", "-r", str(torch)])
    sources = part_path(path, "source")
    if sources.is_file():
        steps.append([*mirror, "--no-build-isolation", "-r", str(sources)])
    local = _local_targets(list(spec.install_args), checkout)
    if local:
        steps.append(["--no-deps", "--no-build-isolation", "--offline", *local])
    return steps


def _local_targets(args: list[str], checkout: Path) -> list[str]:
    """The parts of the install that are the engine's own source, without extras."""
    local: list[str] = []
    while args:
        arg = args.pop(0)
        target = args.pop(0) if arg.startswith("-") else arg
        if arg in ("-r", "-c") or not target.startswith("{checkout}"):
            continue
        path = target.partition("[")[0].replace("{checkout}", str(checkout))
        local += ["-e", path] if arg == "-e" else [path]
    return local
