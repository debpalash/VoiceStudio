"""iOS presentations carry the presenter's AppModel and theme.

The iPhone app on an Apple silicon Mac presented sheets without the presenter's
environment, so the first-run consent sheet (``@Environment(AppModel.self)``)
trapped on every launch. All sheets and full-screen covers go through the
``vsSheet`` / ``vsFullScreenCover`` helpers in ``App/Presentation.swift``.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "mobile" / "ios" / "VoiceStudio"
HELPERS = APP / "App" / "Presentation.swift"
# Without the dot too: a View extension can call ``sheet(...)`` on itself.
BARE = re.compile(r"(?<![\w])(sheet|fullScreenCover|popover)\s*\(")


def test_no_bare_presentations_in_the_app():
    offenders = []
    for path in sorted(APP.rglob("*.swift")):
        if path == HELPERS:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if BARE.search(line.split("//", 1)[0]):
                offenders.append(f"{path.relative_to(ROOT)}:{number}")
    assert not offenders, "use .vsSheet / .vsFullScreenCover so the presented view gets AppModel: " + ", ".join(offenders)


def test_helpers_inject_the_model_and_theme():
    source = HELPERS.read_text(encoding="utf-8")
    assert source.count("@Environment(AppModel.self) private var model") == 2
    assert source.count(".environment(model).environment(\\.vsTheme, theme)") == 2
    for name in ("func vsSheet<Presented", "func vsSheet<Item", "func vsFullScreenCover<Presented", "func vsFullScreenCover<Item"):
        assert name in source, name
