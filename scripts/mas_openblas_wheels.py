"""Print hash-pinned requirements that swap Accelerate-linked wheels for OpenBLAS ones.

App Review rejects references to Accelerate's non-public BLAS symbols
(``_lsame_``, ``_dcabs1_``, ``_xerbla_array__``). SciPy's macOS 14 arm64 wheels
link Accelerate; its macOS 12 arm64 wheels bundle an OpenBLAS whose symbols
carry a ``scipy_`` prefix. Both wheels are in uv.lock, so the swap stays
locked: run this with the staged interpreter and install its output with
``uv pip install --no-config --no-deps --reinstall --require-hashes -r``
(``--no-config``: the project's unpinned overrides break hash mode).
"""
from __future__ import annotations

import argparse
import importlib.metadata
from pathlib import Path
import sys
import tomllib

# Package -> platform tag of its locked wheel that does not link Accelerate.
OPENBLAS_WHEELS = {"scipy": "macosx_12_0_arm64"}


def requirements(lock: dict, installed: dict[str, str], python_tag: str) -> list[str]:
    lines = []
    for name, platform in OPENBLAS_WHEELS.items():
        version = installed.get(name)
        if version is None:
            continue
        suffix = f"-{python_tag}-{python_tag}-{platform}.whl"
        wheels = [wheel for package in lock["package"]
                  if package["name"] == name and package["version"] == version
                  for wheel in package.get("wheels", []) if wheel["url"].endswith(suffix)]
        if len(wheels) != 1:
            raise SystemExit(f"uv.lock has no single {name} {version} {platform} wheel for {python_tag}")
        lines.append(f"{name} @ {wheels[0]['url']} --hash={wheels[0]['hash']}")
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", type=Path, required=True)
    args = parser.parse_args()
    lock = tomllib.loads(args.lock.read_text(encoding="utf-8"))
    installed = {}
    for name in OPENBLAS_WHEELS:
        try:
            installed[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            continue  # Not in this runtime, so there is nothing to swap.
    tag = f"cp{sys.version_info.major}{sys.version_info.minor}"
    print("\n".join(requirements(lock, installed, tag)))


if __name__ == "__main__":
    main()
