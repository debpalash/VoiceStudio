"""Tests for the manual pass that runs the CLA check on every open pull request."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parents[1] / ".github" / "scripts"
sys.path.insert(0, str(_SCRIPTS))
_spec = importlib.util.spec_from_file_location("cla_backfill", _SCRIPTS / "cla_backfill.py")
backfill = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(backfill)


class FakeGitHub:
    def paginate(self, path, limit=None):
        assert path.endswith("/pulls?state=open")
        return [{"number": n, "head": {"sha": f"sha{n}"}} for n in (1, 2, 3)]
    repo = "VoiceStudio-Labs/VoiceStudio"


def test_checks_every_open_pr_with_its_head():
    seen = []

    def check(gh, event_name, event, server_url):
        seen.append((event_name, event["pull_request"]["number"], event["pull_request"]["head"]["sha"]))

    assert backfill.backfill(FakeGitHub(), check, "https://github.com", pause=0) == []
    assert seen == [("pull_request_target", 1, "sha1"), ("pull_request_target", 2, "sha2"),
                    ("pull_request_target", 3, "sha3")]


def test_one_failure_does_not_stop_the_others():
    seen = []

    def check(gh, event_name, event, server_url):
        seen.append(event["pull_request"]["number"])
        if event["pull_request"]["number"] == 2:
            raise RuntimeError("rate limited")

    assert backfill.backfill(FakeGitHub(), check, "https://github.com", pause=0) == [2]
    assert seen == [1, 2, 3]



def test_the_scheduled_pass_checks_only_pull_requests_that_changed():
    """Statuses written after the pull request last changed are current; anything
    else (newer edits, a pending or missing result) is checked again."""
    class Changed(FakeGitHub):
        def paginate(self, path, limit=None):
            return [{"number": n, "head": {"sha": f"sha{n}"}, "updated_at": "2026-12-06T11:00:00Z"} for n in (1, 2, 3, 4)]

        def get(self, path):
            return {
                "/repos/VoiceStudio-Labs/VoiceStudio/commits/sha1/statuses?per_page=100":
                    [{"context": "CLA", "state": "success", "created_at": "2026-12-06T12:00:00Z"}],
                "/repos/VoiceStudio-Labs/VoiceStudio/commits/sha2/statuses?per_page=100":
                    [{"context": "CLA", "state": "success", "created_at": "2026-12-06T10:00:00Z"}],
                "/repos/VoiceStudio-Labs/VoiceStudio/commits/sha3/statuses?per_page=100":
                    [{"context": "CLA", "state": "pending", "created_at": "2026-12-06T12:00:00Z"}],
                "/repos/VoiceStudio-Labs/VoiceStudio/commits/sha4/statuses?per_page=100":
                    [{"context": "Commit identity policy", "state": "success", "created_at": "2026-12-06T12:00:00Z"}],
            }[path]

    seen = []
    backfill.backfill(Changed(), lambda gh, name, event, url: seen.append(event["pull_request"]["number"]),
                      "https://github.com", pause=0, changed_only=True)
    assert seen == [2, 3, 4]



def test_one_unreadable_status_does_not_stop_the_scheduled_pass():
    class Flaky(FakeGitHub):
        def get(self, path):
            if "/sha2/" in path:
                raise RuntimeError("502")
            return []

    seen = []
    failed = backfill.backfill(Flaky(), lambda gh, name, event, url: seen.append(event["pull_request"]["number"]),
                               "https://github.com", pause=0, changed_only=True)
    assert failed == [2] and seen == [1, 3]
