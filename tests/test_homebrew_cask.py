"""The Homebrew cask follows each stable release (#4743, #4698)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("update_homebrew_cask", ROOT / "scripts" / "update_homebrew_cask.py")
cask = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cask)

OLD = '''cask "voicestudio" do
  arch arm: "arm64", intel: "x64"

  version "0.5.7"
  sha256 arm:   "8db7a16f35af1e4eaca25c389d376acc86b3885f30d1982f5fd6497953f888a0",
         intel: "a6f961cd1a848562fb3f525d9db0f039dfdf4ce14e79d76c256734286377f44a"

  url "https://github.com/debpalash/VoiceStudio/releases/download/v#{version}/VoiceStudio-#{version}-mac-#{arch}.dmg"
  name "VoiceStudio"
end
'''
ARM = "9" * 64
X64 = "b" * 64
SUMS = f"""{ARM}  VoiceStudio-0.6.0-mac-arm64.dmg
{"c" * 64}  VoiceStudio-0.6.0-mac-arm64.dmg.blockmap
{X64}  VoiceStudio-0.6.0-mac-x64.dmg
{"d" * 64}  VoiceStudio-0.6.0-win-x64.exe
"""


def test_cask_points_at_the_release_dmgs(tmp_path: Path) -> None:
    sums = tmp_path / "SHA256SUMS.txt"
    sums.write_text(SUMS, encoding="utf-8")
    target = tmp_path / "voicestudio.rb"
    target.write_text(OLD, encoding="utf-8")
    assert cask.main(["--tag", "v0.6.0", "--sums", str(sums), "--cask", str(target)]) == 0
    text = target.read_text(encoding="utf-8")
    assert 'version "0.6.0"' in text
    assert f'sha256 arm:   "{ARM}",\n         intel: "{X64}"' in text
    # Everything else is the tap's own wording.
    assert text.replace("0.6.0", "0.5.7").count("\n") == OLD.count("\n")
    assert 'name "VoiceStudio"' in text


@pytest.mark.parametrize("tag", ["v0.6.1-beta.1", "0.6.0", "v0.6", "main"])
def test_only_stable_tags_move_the_cask(tag: str) -> None:
    with pytest.raises(ValueError):
        cask.stable_version(tag)


def test_a_missing_dmg_is_refused() -> None:
    with pytest.raises(ValueError, match="mac-x64.dmg"):
        cask.dmg_sums(SUMS.replace("mac-x64.dmg", "mac-x64.zip"), "0.6.0")


def test_a_reshaped_cask_is_refused() -> None:
    with pytest.raises(ValueError):
        cask.render(OLD.replace("intel:", "intel_arch:"), "0.6.0", {"arm64": ARM, "x64": X64})


def test_stable_publication_dispatches_the_tap_update() -> None:
    release = yaml.safe_load((ROOT / ".github/workflows/electron-release.yml").read_text(encoding="utf-8"))
    steps = release["jobs"]["release"]["steps"]
    step = next(s for s in steps if "homebrew-tap.yml" in s.get("run", ""))
    assert "env.CHANNEL == 'stable'" in step["if"]
    assert "steps.publish_release.outcome == 'success'" in step["if"]
    tap = (ROOT / ".github/workflows/homebrew-tap.yml").read_text(encoding="utf-8")
    assert "scripts/update_homebrew_cask.py" in tap
    assert "secrets.HOMEBREW_TAP_TOKEN" in tap
    # A draft's DMGs are not downloadable and the tap is Stable only.
    assert "isDraft,isPrerelease" in tap and '"false false"' in tap
    # docs/RELEASING.md's tap gate runs before the push, never after it.
    gate = ["brew trust --cask debpalash/tap/voicestudio", "brew style --cask", "brew audit --cask --online", "brew fetch --cask --all-platforms"]
    # Anonymous GitHub API calls share a small per-address limit on runners.
    assert "HOMEBREW_GITHUB_API_TOKEN: ${{ secrets.GITHUB_TOKEN }}" in tap
    push = tap.index("git push")
    assert all(-1 < tap.find(cmd) < push for cmd in gate)


def test_every_windows_installer_is_installed_before_release() -> None:
    """#4700: the packaged smoke test runs the unpacked app, never the installer."""
    for workflow in ("electron-release.yml", "electron-build.yml"):
        data = yaml.safe_load((ROOT / ".github/workflows" / workflow).read_text(encoding="utf-8"))
        steps = data["jobs"]["package"]["steps"]
        step = next(s for s in steps if "windows-installer-smoke.ps1" in s.get("run", ""))
        assert step["if"] == "matrix.platform == 'win32'"
        if workflow == "electron-release.yml":
            # Rebuilding an older tag checks out a tree without this helper.
            assert "?ref=$env:GITHUB_SHA" in step["run"] and "-Release" in step["run"]
    script = (ROOT / "electron/tests/windows-installer-smoke.ps1").read_text(encoding="utf-8")
    assert "'/S', '/currentuser'" in script and "VoiceStudio.exe" in script
