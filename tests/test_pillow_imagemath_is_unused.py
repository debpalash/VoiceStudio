"""Pillow up to 13.0.0 can be crashed through ImageMath (GHSA-rr9w-vmjp-9cg9).

No fixed release exists yet, so VoiceStudio must not use that module. Delete
this test once the pinned Pillow contains the fix.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_USE = re.compile(r"\bImage" + r"Math\b")


def test_no_application_code_uses_imagemath():
    found = [
        str(path.relative_to(ROOT))
        for folder in ("backend", "omnivoice", "scripts", "mobile", "deploy")
        for path in (ROOT / folder).rglob("*.py")
        if _USE.search(path.read_text(encoding="utf-8", errors="replace"))
    ]
    assert not found, f"these files use Pillow's vulnerable module: {found}"
