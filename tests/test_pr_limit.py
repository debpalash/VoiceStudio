"""The two-open-pull-request limit for outside contributors."""
import importlib.util
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _script():
    spec = importlib.util.spec_from_file_location("enforce_pr_limit", ROOT / ".github/scripts/enforce_pr_limit.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _pr(number, login):
    return {"number": number, "user": {"login": login}}


def test_a_third_pull_request_is_closed_and_two_stay_open():
    limit = _script()
    prs = [_pr(10, "a"), _pr(12, "a"), _pr(11, "b"), _pr(15, "a")]
    assert limit.plan(15, "a", prs) == ([10, 12], [15])
    assert limit.plan(11, "b", prs) == ([11], [])
    assert limit.plan(12, "a", [_pr(10, "a"), _pr(12, "a")]) == ([10, 12], [])


def test_a_pull_request_missing_from_the_listing_still_counts():
    limit = _script()
    assert limit.plan(20, "a", [_pr(10, "a"), _pr(12, "a")]) == ([10, 12], [20])


def test_reopening_an_older_pull_request_closes_that_one():
    limit = _script()
    prs = [_pr(3, "a"), _pr(10, "a"), _pr(12, "a")]
    assert limit.plan(3, "a", prs) == ([10, 12], [3])


def test_a_pull_request_a_skipped_run_missed_is_closed_too():
    limit = _script()
    prs = [_pr(1, "a"), _pr(2, "a"), _pr(4, "a"), _pr(5, "a")]
    assert limit.plan(5, "a", prs) == ([1, 2], [5, 4])  # the triggering one first


def test_maintainers_and_bots_are_exempt():
    limit = _script()
    for association in ("OWNER", "MEMBER", "COLLABORATOR", "owner"):
        assert limit.is_exempt(association, "User")
    assert limit.is_exempt("NONE", "Bot")
    for association in ("CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", "FIRST_TIMER", "NONE"):
        assert not limit.is_exempt(association, "User")


def test_the_workflow_runs_on_schedule_or_owner_request_without_event_data_in_scripts():
    text = (ROOT / ".github/workflows/pr-limit.yml").read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    on = workflow.get("on", workflow.get(True))
    assert set(on) == {"workflow_dispatch", "schedule"}
    step = workflow["jobs"]["limit"]["steps"][1]
    assert "${{" not in step["run"]
    assert set(step["env"]) == {"GITHUB_TOKEN"}
    assert workflow["permissions"] == {"contents": "read", "pull-requests": "write"}


def test_an_owner_run_reads_the_author_from_the_pull_request(tmp_path, monkeypatch):
    """The dispatch carries only a number; who opened it comes from the API."""
    import json

    module = _script()
    pulls = [_pr(n, "outsider") for n in (1, 2, 3)]
    pulls[2].update(author_association="CONTRIBUTOR")
    pulls[2]["user"]["type"] = "User"
    calls = []

    def api(method, path, token, body=None):
        calls.append((method, path))
        if path == "/repos/o/r/pulls/3":
            return pulls[2]
        return pulls if "state=open" in path else None

    monkeypatch.setattr(module, "_api", api)
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"inputs": {"pr": "3"}}), encoding="utf-8")
    for key, value in {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r", "GITHUB_EVENT_NAME": "workflow_dispatch",
                       "GITHUB_EVENT_PATH": str(event)}.items():
        monkeypatch.setenv(key, value)
    assert module.main() == 0
    assert ("PATCH", "/repos/o/r/pulls/3") in calls


def test_runs_queue_one_at_a_time_so_one_author_never_loses_too_many():
    """Overlapping runs for two pull requests by one author would each close
    their own and leave one open; one queue serializes them without dropping any."""
    workflow = yaml.safe_load((ROOT / ".github/workflows/pr-limit.yml").read_text(encoding="utf-8"))
    assert workflow["concurrency"] == {"group": "pr-limit", "cancel-in-progress": False, "queue": "max"}


def test_the_scheduled_sweep_closes_only_the_newest_beyond_each_outsiders_limit(tmp_path, monkeypatch):
    import json

    module = _script()

    def pr(number, login, association="CONTRIBUTOR", kind="User"):
        return {"number": number, "user": {"login": login, "type": kind}, "author_association": association}

    pulls = [pr(1, "a"), pr(2, "a"), pr(3, "b"), pr(4, "a"), pr(5, "a"),
             pr(6, "owner", "OWNER"), pr(7, "owner", "OWNER"), pr(8, "owner", "OWNER"),
             pr(9, "bot", kind="Bot"), pr(10, "bot", kind="Bot"), pr(11, "bot", kind="Bot")]
    closed = []

    def api(method, path, token, body=None):
        if method == "PATCH":
            closed.append(int(path.rsplit("/", 1)[1]))
        return pulls if "state=open" in path else None

    monkeypatch.setattr(module, "_api", api)
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"schedule": "12-59/15 * * * *"}), encoding="utf-8")
    for key, value in {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r", "GITHUB_EVENT_NAME": "schedule",
                       "GITHUB_EVENT_PATH": str(event)}.items():
        monkeypatch.setenv(key, value)
    assert module.main() == 0
    assert sorted(closed) == [4, 5]  # "a" keeps #1 and #2; "b", the owner and bots are untouched
