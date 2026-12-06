"""The pull request an owner asks a check to run on (.github/scripts/owner_run.py)."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("owner_run", ROOT / ".github/scripts/owner_run.py")
owner_run = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(owner_run)


@pytest.mark.parametrize("value,number", [("12", 12), (" #34 ", 34), (56, 56)])
def test_the_typed_number_names_the_pull_request(value, number):
    assert owner_run.requested_number({"inputs": {"pr": value}}) == number


@pytest.mark.parametrize("inputs", [{}, {"pr": ""}, {"pr": "0"}, {"pr": "12; rm -rf"}, {"pr": "-3"}])
def test_anything_but_a_pull_request_number_is_refused(inputs):
    with pytest.raises(RuntimeError, match="-f pr=<number>"):
        owner_run.requested_number({"inputs": inputs})


def test_the_event_carries_the_pull_request_as_it_is_now():
    seen = []

    def get(path):
        seen.append(path)
        return {"number": 9, "head": {"sha": "a" * 40}}

    event = owner_run.pull_request_event(get, "o/r", {"inputs": {"pr": "9"}, "repository": {"id": 1}})
    assert seen == ["/repos/o/r/pulls/9"]
    assert event == {"action": "synchronize", "pull_request": {"number": 9, "head": {"sha": "a" * 40}},
                     "repository": {"id": 1}}



@pytest.mark.parametrize("statuses,updated,needed", [
    ([{"context": "CLA", "state": "success", "created_at": "2026-12-06T12:00:00Z"}], "2026-12-06T11:00:00Z", False),
    ([{"context": "CLA", "state": "failure", "created_at": "2026-12-06T12:00:00Z"}], "2026-12-06T11:00:00Z", False),
    ([{"context": "CLA", "state": "success", "created_at": "2026-12-06T12:00:00Z"}], "2026-12-06T12:30:00Z", True),
    ([{"context": "CLA", "state": "pending", "created_at": "2026-12-06T12:00:00Z"}], "2026-12-06T11:00:00Z", True),
    ([{"context": "other", "state": "success", "created_at": "2026-12-06T12:00:00Z"}], "2026-12-06T11:00:00Z", True),
    ([], "2026-12-06T11:00:00Z", True),
    # Newest first, as GitHub lists them: only the latest result for the context counts.
    ([{"context": "CLA", "state": "pending", "created_at": "2026-12-06T12:10:00Z"},
      {"context": "CLA", "state": "success", "created_at": "2026-12-06T12:00:00Z"}], "2026-12-06T11:00:00Z", True),
])
def test_a_sweep_rechecks_only_what_changed_since_its_last_result(statuses, updated, needed):
    pr = {"head": {"sha": "a" * 40}, "updated_at": updated}
    assert owner_run.needs_check(lambda path: statuses, "o/r", pr, "CLA") is needed



def test_a_failed_check_is_retried_rather_than_kept():
    """An `error` result means the check itself failed (an outage), not the pull request."""
    statuses = [{"context": "CLA", "state": "error", "created_at": "2026-12-06T12:00:00Z"}]
    pr = {"head": {"sha": "a" * 40}, "updated_at": "2026-12-06T11:00:00Z"}
    assert owner_run.needs_check(lambda path: statuses, "o/r", pr, "CLA") is True



def test_a_change_in_the_same_second_as_the_result_is_checked_again():
    statuses = [{"context": "CLA", "state": "success", "created_at": "2026-12-06T12:00:00Z"}]
    pr = {"head": {"sha": "a" * 40}, "updated_at": "2026-12-06T12:00:00Z"}
    assert owner_run.needs_check(lambda path: statuses, "o/r", pr, "CLA") is True
