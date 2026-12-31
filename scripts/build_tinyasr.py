"""Build only the pinned TinyASR runtime. No model weights or Cargo dependencies."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PIN = json.loads((ROOT / "mobile/native/pins.json").read_text())["tinyasr"]["source"]
REVISION = PIN["commit"]
SOURCE = PIN["repo"] + ".git"


def build(src: Path, output: Path, target: str, static: bool) -> None:
    output.mkdir(parents=True, exist_ok=True)
    if static:
        name = "libtinyasr.a"
    elif "windows" in target:
        name = "tinyasr.dll"
    elif "apple" in target:
        name = "libtinyasr.dylib"
    else:
        name = "libtinyasr.so"
    subprocess.run(
        [
            "rustc",
            "--edition=2024",
            "--crate-name=tinyasr",
            "--target",
            target,
            "--crate-type",
            "staticlib" if static else "cdylib",
            "--cfg",
            'feature="std"',
            "--cfg",
            'feature="c-api"',
            "-O",
            "-C",
            "panic=abort",
            "-C",
            "strip=debuginfo",
            str(src / "src/lib.rs"),
            "-o",
            str(src / name),
        ],
        check=True,
    )
    shutil.copy2(src / name, output / name)
    notice = ROOT / "mobile/ios/VoiceStudio/Resources/NativeLicences/tinyasr.txt"
    shutil.copyfile(notice, output / "TinyASR-LICENSE.txt")
    if static:
        shutil.copyfile(src / "include/tinyasr.h", output / "tinyasr.h")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target")
    parser.add_argument("--static", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "electron/build/asr")
    args = parser.parse_args()
    target = args.target
    if not target:
        version = subprocess.check_output(["rustc", "-vV"], text=True)
        target = next(
            line.split()[1] for line in version.splitlines() if line.startswith("host:")
        )
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp)

        def git(*args: str) -> None:
            subprocess.run(["git", *args], cwd=src, check=True)

        git("init", "-q")
        git("remote", "add", "origin", SOURCE)
        git("config", "remote.origin.promisor", "true")
        git("config", "remote.origin.partialclonefilter", "blob:none")
        git("fetch", "--depth=1", "--filter=blob:none", "origin", REVISION)
        git(
            "checkout",
            REVISION,
            "--",
            "src",
            "include",
            "LICENSE",
            "LICENSE-EXCEPTION.md",
        )
        build(src, args.output, target, args.static)


if __name__ == "__main__":
    main()
