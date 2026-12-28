#!/usr/bin/env python3
"""Write the hash-pinned package lists engine installs fall back to.

An engine install normally resolves its packages from PyPI. Where PyPI cannot
be reached, `services/sidecar_install.py` installs the list for that engine and
host from a mirror instead. The mirror only delivers files: every package is an
exact version with SHA-256 hashes, so nothing is chosen there. PyTorch's own
builds ("+cu128") have a list of their own, and so do packages published only as
source, which are built with the build tools of the first list.

    uv run python scripts/lock_engine_packages.py [engine ...]

Run it after changing an engine's `install_args` or `torch_pins`;
`tests/test_engine_package_locks.py` fails when a list no longer matches them.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from engines.dots_tts.install import compatible_constraints  # noqa: E402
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
# Published only as source, and buildable without a compiler or another download.
SOURCE_ONLY = {"antlr4-python3-runtime", "argbind", "crcmod", "distance", "jieba",
               "openai-whisper", "oss2", "randomname", "unidic-lite", "wget"}
# What builds those and the engine's own checkout: setuptools 81 dropped pkg_resources.
OLD_SETUPTOOLS = ["setuptools<81", "wheel"]
BUILD_TOOLS = {
    "voxcpm2": OLD_SETUPTOOLS,
    "indextts2": [*OLD_SETUPTOOLS, "hatchling>=1.27", "editables"],
    "cosyvoice": [*OLD_SETUPTOOLS, "cython"],
    "zonos3-small": ["setuptools>=84.1", "wheel"],
}
MLX_ENGINES = {"zonos3-small", "ace-music-flash", "moss-soundeffect"}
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


def source_hashes(name: str, version: str) -> set[str]:
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=30) as resp:
        files = json.load(resp)["urls"]
    return {f["digests"]["sha256"] for f in files if f["packagetype"] == "sdist"}


def torch_hashes(name: str, version: str, python: str, host: str, index: str) -> set[str]:
    with urllib.request.urlopen(f"{index}/{name}/", timeout=30) as resp:
        page = resp.read().decode()
    want = version.replace("+", "%2B")
    found = re.findall(rf"/({re.escape(name)}-{re.escape(want)}-[^/\"#]+\.whl)#sha256=([0-9a-f]{{64}})", page)
    return {digest for filename, digest in found if fits(filename, python, host)}


def compile_inputs(spec: si.SidecarSpec, host: str, flavour: str, tmp: Path) -> list[str]:
    """What the engine's install resolves, as ``uv pip compile`` arguments."""
    source = tmp / "source"
    if spec.has_source:
        si._download_and_extract(si._new_job(spec.engine_id), spec.tarball_url, source, tmp, spec.env_var)
    ours: list[str] = []
    inputs: list[str] = []
    args = locks.install_args(spec, host)
    while args:
        arg = args.pop(0).replace("{checkout_uri}", str(source)).replace("{checkout}", str(source))
        if arg == "-e":
            path, _, extra = args.pop(0).replace("{checkout}", str(source)).partition("[")
            inputs.append(f"{path}/pyproject.toml")
            if extra:
                inputs += ["--extra", extra.rstrip("]")]
        elif arg == "-r":
            inputs.append(args.pop(0).replace("{checkout}", str(source)))
        elif arg == "-c":
            constraints = compatible_constraints(source / "constraints" / "recommended.txt")
            args.pop(0)
            inputs += ["-c", str(constraints)]
        elif arg.startswith("-"):
            args.pop(0)  # --only-binary NAME: every package that has a wheel uses it here
        elif not arg.startswith(str(source)):
            ours.append(arg)
    suffix = "" if flavour == "default" else f"+{flavour}"
    ours += [pin + suffix for pin in spec.torch_pins]
    ours += BUILD_TOOLS.get(spec.engine_id, OLD_SETUPTOOLS if spec.has_source else [])
    (tmp / "in.txt").write_text("\n".join(ours) + "\n", encoding="utf-8")
    return [*inputs, str(tmp / "in.txt")]


def write_lock(engine_id: str, host: str, flavour: str) -> str:
    spec = locks.spec_for(engine_id, host)
    python = spec.venv_args[spec.venv_args.index("--python") + 1]
    index = f"https://download.pytorch.org/whl/{flavour}"
    settled = datetime.date.today() - datetime.timedelta(days=SETTLED_DAYS)
    argv = ["uv", "pip", "compile", "-q", "--no-header", "--no-annotate",
            "--python-version", python, "--python-platform", PLATFORM[host],
            "--exclude-newer", settled.isoformat()]
    if flavour != "default":
        argv += ["--extra-index-url", index, "--index-strategy", "unsafe-best-match"]
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        inputs = compile_inputs(spec, host, flavour, tmp)
        # The engine names these versions itself; PyTorch's index has no dates at all.
        exact = {re.split(r"\[|==", line)[0] for path in inputs if path.endswith(".txt")
                 for line in Path(path).read_text(encoding="utf-8").splitlines()
                 if re.match(r"[A-Za-z0-9_.-]+(\[[^]]*\])?==", line)}
        for name in sorted(exact | {"torch", "torchaudio", "torchvision"}):
            argv += ["--exclude-newer-package", f"{name}=false"]
        env = {**os.environ, "MACOSX_DEPLOYMENT_TARGET": "14.0" if engine_id in MLX_ENGINES else "13.0"}
        # Outside the repository, whose pyproject.toml constrains the app's own packages.
        for wheels_only in (["--only-binary", ":all:"], []):
            done = subprocess.run([*argv, *wheels_only, *inputs], capture_output=True, text=True,
                                  cwd=folder, env=env)
            if done.returncode == 0:
                break
    if done.returncode:
        return f"FAILED {engine_id} {host} {flavour}: {done.stderr.strip()[-600:]}"
    pins = [re.split("={2,3}", line.split(" ")[0]) for line in done.stdout.splitlines() if "==" in line]
    if len(pins) != sum(bool(line.strip()) for line in done.stdout.splitlines()):
        return f"FAILED {engine_id} {host} {flavour}: a package has no exact version"

    def entry(pin: list[str]) -> tuple[str, str]:
        name, version = pin
        hashes = (torch_hashes(name, version, python, host, index) if "+" in version
                  else wheel_hashes(name, version, python, host))
        from_source = not hashes and name in SOURCE_ONLY
        if from_source:
            hashes = source_hashes(name, version)
        if not hashes:
            raise LookupError(f"no wheel for {name}=={version}")
        kind = "source" if from_source else "torch" if "+" in version else ""
        return kind, " \\\n".join(
            [f"{name}=={version}", *(f"    --hash=sha256:{h}" for h in sorted(hashes))])

    with ThreadPoolExecutor(16) as pool:
        try:
            entries = list(pool.map(entry, pins))
        except LookupError as exc:
            return f"FAILED {engine_id} {host} {flavour}: {exc}"
    path = locks.lock_path(engine_id, host, flavour)
    path.parent.mkdir(parents=True, exist_ok=True)
    for kind in ("", "torch", "source"):
        target = locks.part_path(path, kind) if kind else path
        body = [text for entry_kind, text in entries if entry_kind == kind]
        if not body:
            target.unlink(missing_ok=True)
            continue
        head = f"# Written by scripts/lock_engine_packages.py; do not edit.\n# {locks.spec_digest(spec, host, flavour)}\n"
        target.write_text(head + "\n".join(body) + "\n", encoding="utf-8", newline="\n")
    from_source = [name for (name, _), (kind, _) in zip(pins, entries) if kind == "source"]
    return f"{path.relative_to(ROOT)}: {len(pins)} packages; from source: {', '.join(from_source) or 'none'}"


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
