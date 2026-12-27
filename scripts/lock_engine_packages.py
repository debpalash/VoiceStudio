#!/usr/bin/env python3
"""Write the hash-pinned package lists engine installs fall back to.

An engine install normally resolves its packages from PyPI. Where PyPI cannot
be reached, `services/sidecar_install.py` installs the list for that engine and
host from a mirror instead. The mirror only delivers files: every package is an
exact version with SHA-256 hashes, and only wheels are allowed, so nothing from
the mirror is built or chosen there.

    uv run python scripts/lock_engine_packages.py [engine ...]

Run it after changing an engine's `install_args` or `torch_pins`;
`tests/test_engine_package_locks.py` fails when a list no longer matches them.
"""
from __future__ import annotations

import datetime
import json
import re
import subprocess
import sys
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from services import engine_package_locks as locks  # noqa: E402
from services import sidecar_install as si  # noqa: E402

PLATFORM = {
    "linux-x64": "x86_64-manylinux_2_28",
    "win-x64": "x86_64-pc-windows-msvc",
    "mac-arm64": "aarch64-apple-darwin",
}
WHEEL_PLATFORM = {
    "linux-x64": re.compile(r"(manylinux|linux)[a-z0-9_.]*x86_64"),
    "win-x64": re.compile(r"win_amd64"),
    "mac-arm64": re.compile(r"macosx_[0-9_]+_(arm64|universal2)"),
}
# Mirrors need a few days to carry a new release.
SETTLED_DAYS = 14


def fits(filename: str, python: str, host: str) -> bool:
    """Whether this wheel can be installed on *host*, so its hash is worth keeping."""
    python_tag, abi, platform = filename.removesuffix(".whl").split("-")[-3:]
    cp = "cp" + python.replace(".", "")
    pure = any(tag.startswith("py3") or tag == "py2.py3" for tag in python_tag.split("."))
    return (cp in python_tag.split(".") or abi == "abi3" or pure) and (
        platform == "any" or bool(WHEEL_PLATFORM[host].search(platform)))


def wheel_hashes(name: str, version: str, python: str, host: str) -> set[str]:
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=30) as resp:
        files = json.load(resp)["urls"]
    return {f["digests"]["sha256"] for f in files
            if f["filename"].endswith(".whl") and fits(f["filename"], python, host)}


def torch_hashes(name: str, version: str, python: str, host: str, index: str) -> set[str]:
    with urllib.request.urlopen(f"{index}/{name}/", timeout=30) as resp:
        page = resp.read().decode()
    want = version.replace("+", "%2B")
    found = re.findall(rf"/({re.escape(name)}-{re.escape(want)}-[^/\"#]+\.whl)#sha256=([0-9a-f]{{64}})", page)
    return {digest for filename, digest in found if fits(filename, python, host)}


def write_lock(engine_id: str, host: str, flavour: str) -> str:
    spec = si.SPECS[engine_id]
    python = spec.venv_args[spec.venv_args.index("--python") + 1]
    index = f"https://download.pytorch.org/whl/{flavour}"
    settled = datetime.date.today() - datetime.timedelta(days=SETTLED_DAYS)
    argv = ["uv", "pip", "compile", "-q", "--no-config", "--no-header", "--no-annotate", "--only-binary", ":all:",
            "--python-version", python, "--python-platform", PLATFORM[host],
            "--exclude-newer", settled.isoformat()]
    if flavour != "default":
        argv += ["--extra-index-url", index, "--index-strategy", "unsafe-best-match"]
    # The engine names these versions itself; PyTorch's index has no dates at all.
    exact = {re.split(r"\[|==", line)[0] for line in locks.requirements(spec, flavour) if "==" in line}
    for name in sorted(exact | {"torch", "torchaudio", "torchvision"}):
        argv += ["--exclude-newer-package", f"{name}=false"]
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "in.txt"
        source.write_text("\n".join(locks.requirements(spec, flavour)) + "\n", encoding="utf-8")
        # Outside the repository, whose pyproject.toml constrains the app's own packages.
        done = subprocess.run([*argv, str(source)], capture_output=True, text=True, cwd=tmp)
    if done.returncode:
        return f"FAILED {engine_id} {host} {flavour}: {done.stderr.strip()[-600:]}"
    pins = [line.split(" ")[0].split("==") for line in done.stdout.splitlines() if "==" in line]

    def entry(pin: list[str]) -> str:
        name, version = pin
        hashes = (torch_hashes(name, version, python, host, index) if "+" in version
                  else wheel_hashes(name, version, python, host))
        if not hashes:
            raise SystemExit(f"{engine_id} {host}: no wheel for {name}=={version}")
        return " \\\n".join([f"{name}=={version}", *(f"    --hash=sha256:{h}" for h in sorted(hashes))])

    with ThreadPoolExecutor(16) as pool:
        body = "\n".join(pool.map(entry, pins))
    path = locks.lock_path(engine_id, host, flavour)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# Written by scripts/lock_engine_packages.py; do not edit.\n{body}\n",
                    encoding="utf-8", newline="\n")
    return f"{path.relative_to(ROOT)}: {len(pins)} packages, {path.stat().st_size // 1024} KB"


def main() -> None:
    wanted = sys.argv[1:] or list(locks.LOCKED_ENGINES)
    jobs = [(engine, host, flavour) for engine in wanted for host, flavour in locks.LOCKED_ENGINES[engine]]
    with ThreadPoolExecutor(4) as pool:
        lines = list(pool.map(lambda job: write_lock(*job), jobs))
    print("\n".join(lines))
    if any(line.startswith("FAILED") for line in lines):
        sys.exit(1)


if __name__ == "__main__":
    main()
