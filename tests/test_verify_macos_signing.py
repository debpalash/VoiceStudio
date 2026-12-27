"""Exercise the verifier's shell control flow without Apple tools or a real mount."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "verify-macos-signing.sh"
pytestmark = pytest.mark.skipif(not shutil.which("bash"), reason="requires bash")

STUBS = r"""
uname() { echo Darwin; }
hdiutil() {
    case "$1" in
        attach) echo "/dev/disk9 Apple_HFS /Volumes/Test Image" ;;
        detach) echo "detach $2" >>mount.log ;;
    esac
}
find() {
    if [[ "$1" == "/Volumes/Test Image" && "$scenario" != empty ]]; then
        echo "$1/VoiceStudio.app"
    fi
}
codesign() { echo "checked $*" >>codesign.log; [[ "$scenario" != rejected && "$scenario" != unsigned ]]; }
spctl() { [[ "$scenario" != unsigned ]]; }
xcrun() { [[ "$scenario" != unsigned ]]; }
xattr() { return 1; }
scenario="$1"
shift
source "$@"
"""


@pytest.mark.parametrize("scenario,target,status", [
    ("missing", "missing.app", 2),
    ("unsupported", "other.zip", 2),
    ("unsigned", "unsigned.app", 0),
    ("empty", "empty.dmg", 2),
    ("accepted", "signed.dmg", 0),
    ("rejected", "broken.dmg", 1),
])
def test_verifier_resolves_target_and_detaches_dmg(tmp_path, scenario, target, status):
    if scenario == "unsigned":
        (tmp_path / target).mkdir()
    args = ["bash", "-c", STUBS, "verify", scenario, str(SCRIPT), target]
    if scenario == "rejected":
        args.append("--require-signed")
    env = {k: v for k, v in os.environ.items() if k != "REQUIRE_SIGNED"}
    result = subprocess.run(args, cwd=tmp_path, env=env, encoding="utf-8", capture_output=True)
    assert result.returncode == status, result.stdout
    if scenario == "unsigned":
        assert "RESULT: PASS (report-only)" in result.stdout
    if status == 2:
        assert "RESULT:" not in result.stdout
    assert (tmp_path / "codesign.log").exists() is (status != 2)
    if target.endswith(".dmg"):
        assert (tmp_path / "mount.log").read_text(encoding="utf-8").splitlines() == ["detach /Volumes/Test Image"]
