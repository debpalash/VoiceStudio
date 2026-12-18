"""Google Play flags outdated SDKs in the Android bundle.

CameraX camera-view (through 1.7.0) still asks for androidx.fragment and
androidx.appcompat 1.1.0; Play reported fragment 1.1.0 as outdated for 0.6.0.
features/build.gradle.kts lifts both through dependency constraints.
"""
import re
import tomllib
from pathlib import Path

ANDROID = Path(__file__).resolve().parents[1] / "mobile/android"
MINIMUMS = {"fragment": (1, 8, 9), "appcompat": (1, 7, 1)}


def version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.match(r"\d+(?:\.\d+)*", text).group(0).split("."))


def test_fragment_and_appcompat_are_lifted_above_camerax_minimums():
    catalog = tomllib.loads((ANDROID / "gradle/libs.versions.toml").read_text(encoding="utf-8"))["libraries"]
    build = (ANDROID / "features/build.gradle.kts").read_text(encoding="utf-8")
    assert "implementation(libs.camera.view)" in build
    constraints = build[build.index("constraints {"):]
    constraints = constraints[: constraints.index("\n    }")]
    for name, minimum in MINIMUMS.items():
        assert version(catalog[name]["version"]) >= minimum, name
        assert f"implementation(libs.{name})" in constraints, name
