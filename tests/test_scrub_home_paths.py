"""The engine and the app must hide the same home folder names.

electron/src/shared/utils/scrub.test.ts reads the same file, so a shape taught
to one scrubber only fails the other's test.
"""
import json
from pathlib import Path

import pytest

_CASES = json.loads(
    (Path(__file__).parent / "fixtures" / "home_paths.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("case", _CASES, ids=[case["text"] for case in _CASES])
def test_home_folder_name_is_hidden(case, monkeypatch):
    from core.scrub import scrub_text

    monkeypatch.setenv("HOME", "/nonexistent-home")
    monkeypatch.setenv("USERPROFILE", "/nonexistent-home")
    assert scrub_text(case["text"]) == case["scrubbed"]


@pytest.mark.parametrize(
    ("home", "text", "scrubbed"),
    [
        ("/home/Jane Doe", "/home/Jane Doe: denied", "~: denied"),
        ("/home/Jane Doe", "moved to (/home/Jane Doe).", "moved to (~)."),
        ("/home/jane", "/home/jane+doe/x, /home/jane@corp/x", "~/x, ~/x"),
        ("/srv/jane", "/srv/jane/x, /srv/janet/x, /srv/jane.old/x", "~/x, /srv/janet/x, /srv/jane.old/x"),
    ],
)
def test_this_computers_home_is_hidden_whole(home, text, scrubbed, monkeypatch):
    from core import scrub

    monkeypatch.setattr(scrub.os.path, "expanduser", lambda _path: home)
    assert scrub.scrub_text(text) == scrubbed
