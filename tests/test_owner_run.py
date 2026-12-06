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
