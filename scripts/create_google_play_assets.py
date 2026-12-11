#!/usr/bin/env python3
"""Render the Google Play icon and feature graphic from the repo's brand sources.

Inputs are the app logo, the phone Home artwork, the generated dark theme and the
bundled Inter font, so the store graphics follow the app instead of a hand edit.
"""
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "store/google-play"
# F-Droid (fastlane metadata) shows the same icon; tests/test_android_repository.py
# requires the two files to stay byte-identical.
FDROID_ICON = ROOT / "fastlane/metadata/android/en-US/images/icon.png"
FONT = ROOT / "mobile/android/core/designsystem/src/main/res/font/inter_variable.ttf"
FEATURE_SIZE = (1024, 500)


def dark_colors():
    palettes = json.loads((ROOT / "mobile/contract/tokens.json").read_text())["palettes"]
    colors = next(p for p in palettes if p["id"] == "default")["colors"]["dark"]
    return {k: "#" + v[1:7] for k, v in colors.items()}


def font(size, weight):
    face = ImageFont.truetype(str(FONT), size)
    axes = face.get_variation_axes()
    face.set_variation_by_axes([weight if axis["name"] in (b"Weight", "Weight") else axis["default"] for axis in axes])
    return face


def icon():
    # Play applies its own rounded mask to a full-bleed square, the same contract as
    # the App Store, so both stores show the one opaque icon iOS ships.
    source = Image.open(ROOT / "mobile/ios/VoiceStudio/Resources/Assets.xcassets/AppIcon.appiconset/AppIcon.png")
    return source.convert("RGB").resize((512, 512), Image.LANCZOS)


def feature_graphic():
    colors = dark_colors()
    art = Image.open(ROOT / "electron/public/signal-field.webp").convert("RGB")
    art = ImageOps.fit(art, FEATURE_SIZE, Image.LANCZOS)
    # Darken the left side so the wordmark stays readable over the artwork.
    shade = Image.linear_gradient("L").rotate(90).resize(FEATURE_SIZE)
    image = Image.composite(art, Image.new("RGB", FEATURE_SIZE, colors["canvas"]), shade)
    logo = Image.open(ROOT / "docs/logo.png").convert("RGBA").resize((132, 132), Image.LANCZOS)
    image.paste(logo, (72, 112), logo)
    draw = ImageDraw.Draw(image)
    draw.text((72, 270), "VoiceStudio", font=font(76, 700), fill=colors["text"])
    draw.text((74, 366), "Voice cloning, dictation and dubbing on your phone",
              font=font(28, 500), fill=colors["text"])
    draw.text((74, 408), "Runs offline once models are downloaded", font=font(24, 400), fill=colors["textMuted"])
    return image


def main(out=OUT, fdroid_icon=FDROID_ICON):
    out.mkdir(parents=True, exist_ok=True)
    icon().save(out / "icon-512.png", optimize=True)
    fdroid_icon.parent.mkdir(parents=True, exist_ok=True)
    fdroid_icon.write_bytes((out / "icon-512.png").read_bytes())
    feature_graphic().save(out / "feature-graphic-1024x500.png", optimize=True)


if __name__ == "__main__":
    main()
