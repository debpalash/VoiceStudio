"""Phone app text and store listings never name a competitor.

Store screenshots show the phone UI, and Google Play and the App Store reject or
flag listings that use another company's name. API identifiers such as the
ElevenLabs-compatible routes are not user-facing copy and are not checked here.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPETITORS = ("elevenlabs", "eleven labs")


def strings(value, path=""):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from strings(child, f"{path}.{key}" if path else key)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from strings(child, f"{path}[{index}]")
    elif isinstance(value, str):
        yield path, value


def test_phone_text_in_every_catalog_names_no_competitor():
    for catalog in sorted((ROOT / "electron/src/renderer/src/i18n/locales").glob("*.json")):
        phone = json.loads(catalog.read_text(encoding="utf-8"))["mobile"]
        named = [key for key, text in strings(phone, "mobile") if any(c in text.lower() for c in COMPETITORS)]
        assert not named, (catalog.name, named)


def test_store_listing_copy_names_no_competitor():
    sources = [ROOT / "store/google-play/listing.json", ROOT / "mobile/contract/strings.mobile.en.json"]
    sources += sorted((ROOT / "fastlane/metadata/android").rglob("*.txt"))
    for source in sources:
        text = source.read_text(encoding="utf-8").lower()
        assert not any(c in text for c in COMPETITORS), source


def test_desktop_home_names_no_competitor():
    # The Mac App Store screenshots show the desktop Home screen.
    for catalog in sorted((ROOT / "electron/src/renderer/src/i18n/locales").glob("*.json")):
        home = json.loads(catalog.read_text(encoding="utf-8"))["homeUi"]
        named = [key for key, text in strings(home, "homeUi") if any(c in text.lower() for c in COMPETITORS)]
        assert not named, (catalog.name, named)
