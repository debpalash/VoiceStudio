"""The iOS Info.plist is generated at build time; its permission prompts must exist.

`mobile/ios/VoiceStudio/Info.plist` in git is a template: the four privacy
fields are injected by `mobile/ios/scripts/prepare_resources.py` from the English
catalogs, and never appear in the committed file. A key removed from the catalog
therefore ships the literal "None" - or no `NSLocalNetworkUsageDescription` at
all, which makes iOS refuse the local-network prompt and breaks pairing to the
user's desktop while Android keeps working. That is a divergent default, and the
contract test only looked at the template.
"""
from __future__ import annotations

import json
import runpy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "mobile/ios/scripts/prepare_resources.py"
RENDERER_CATALOG = ROOT / "electron/src/renderer/src/i18n/locales/en.json"


@pytest.fixture(scope="module")
def script():
    # runpy runs the module body without its __main__ block; the path keeps the
    # ROOT/IOS constants resolving exactly as they do during a build.
    return runpy.run_path(str(SCRIPT), run_name="prepare_resources")


@pytest.fixture(scope="module")
def english(script):
    merged: dict = {}
    for path in sorted((ROOT / "mobile/contract").glob("strings*.en.json")):
        script["merge"](merged, json.loads(path.read_text(encoding="utf-8")))
    script["merge"](merged, json.loads(RENDERER_CATALOG.read_text(encoding="utf-8")))
    return merged


def test_every_injected_plist_field_resolves_to_real_text(script, english):
    unresolved = []
    for field, keys in script["INFO_PERMISSIONS"].items():
        # Each key must resolve on its own: the generator joins them with no
        # fallback, so one missing part fails the build even if another resolves.
        for key in keys:
            value = script["lookup"](english, key)
            if not isinstance(value, str) or not value.strip() or "None" in value:
                unresolved.append(f"{field} <- {key} = {value!r}")
    assert not unresolved, (
        "These Info.plist fields would ship empty or literal 'None':\n  "
        + "\n  ".join(unresolved)
    )


def test_the_template_does_not_pretend_to_carry_the_prompts(script):
    """The prompts come from the generator; a template copy would silently win."""
    import plistlib

    template = plistlib.loads((ROOT / "mobile/ios/VoiceStudio/Info.plist").read_bytes())
    prompts = sorted(
        field for field in script["INFO_PERMISSIONS"] if field.endswith("UsageDescription")
    )
    assert prompts, "INFO_PERMISSIONS no longer carries any usage description"
    present = sorted(field for field in prompts if field in template)
    assert not present, (
        "The committed Info.plist now carries generated usage descriptions "
        f"({', '.join(present)}); it is a template and the generator sets them."
    )