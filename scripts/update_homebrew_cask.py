"""Point the Homebrew cask at a stable release's macOS DMGs (#4743).

Reads the release's SHA256SUMS.txt and rewrites the `version` and both
`sha256` values of ``Casks/voicestudio.rb`` in a checkout of the tap. Everything
else in the cask is left untouched, so the tap stays the source of its own
wording. A beta tag, a malformed tag or a missing DMG checksum is refused: a
cask pointing at a beta or a file that is not on the release breaks
`brew upgrade` for everyone.

    python scripts/update_homebrew_cask.py --tag v0.6.0 \
        --sums SHA256SUMS.txt --cask tap/Casks/voicestudio.rb
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

_STABLE_TAG = re.compile(r"^v(\d+\.\d+\.\d+)$")
_ARCHES = ("arm64", "x64")
_SUM_LINE = re.compile(r"^([0-9a-f]{64})\s+\*?(\S+)$")
_SHA_BLOCK = re.compile(
    r'sha256 arm:\s+"[0-9a-f]{64}",\s*\n\s*intel:\s+"[0-9a-f]{64}"'
)
_VERSION_LINE = re.compile(r'^(\s*version )"[^"]*"$', re.MULTILINE)


def stable_version(tag: str) -> str:
    match = _STABLE_TAG.match(tag.strip())
    if not match:
        raise ValueError(f"{tag!r} is not a stable release tag (vX.Y.Z); the cask only follows stable releases")
    return match.group(1)


def dmg_sums(sums_text: str, version: str) -> dict[str, str]:
    by_name = {}
    for line in sums_text.splitlines():
        match = _SUM_LINE.match(line.strip())
        if match:
            by_name[match.group(2)] = match.group(1)
    out = {}
    for arch in _ARCHES:
        name = f"VoiceStudio-{version}-mac-{arch}.dmg"
        if name not in by_name:
            raise ValueError(f"SHA256SUMS.txt has no {name}; the cask would point at a missing file")
        out[arch] = by_name[name]
    return out


def render(cask_text: str, version: str, sums: dict[str, str]) -> str:
    if len(_VERSION_LINE.findall(cask_text)) != 1 or len(_SHA_BLOCK.findall(cask_text)) != 1:
        raise ValueError("the cask no longer has exactly one version line and one arm/intel sha256 block")
    text = _VERSION_LINE.sub(lambda m: f'{m.group(1)}"{version}"', cask_text)
    indent = re.search(r"\n(\s*)sha256 arm:", text)
    pad = (indent.group(1) if indent else "  ") + " " * len("sha256 ")
    block = f'sha256 arm:   "{sums["arm64"]}",\n{pad}intel: "{sums["x64"]}"'
    return _SHA_BLOCK.sub(lambda _m: block, text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tag", required=True)
    parser.add_argument("--sums", required=True, type=Path)
    parser.add_argument("--cask", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        version = stable_version(args.tag)
        updated = render(
            args.cask.read_text(encoding="utf-8"),
            version,
            dmg_sums(args.sums.read_text(encoding="utf-8"), version),
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    args.cask.write_text(updated, encoding="utf-8", newline="\n")
    print(f"Cask now points at VoiceStudio {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
