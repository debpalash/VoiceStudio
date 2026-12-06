"""The pull request an owner asked a check to run on.

The pull request checks (CLA, commit identities, the open pull request limit)
run only when a repository owner starts them by hand: Actions → the workflow →
Run workflow, or ``gh workflow run <file> -f pr=<number>``. Nothing a pull
request's author does can start them, so they never hold a write token on an
outsider's event (GitHub blocks ``pull_request_target`` on public repositories
by default since 2026-12-02). This turns the dispatch into the pull request
event the checks already understand, read fresh from the API.
"""
from __future__ import annotations

import json
import os
from typing import Callable

DISPATCH = "workflow_dispatch"


def requested_number(event: dict) -> int:
    """The pull request number typed into the Run workflow form."""
    value = str(((event.get("inputs") or {}).get("pr")) or "").strip().lstrip("#")
    if not value.isdigit() or int(value) <= 0:
        raise RuntimeError("Run this workflow with the pull request number: -f pr=<number>")
    return int(value)


def pull_request_event(get: Callable[[str], dict], repo: str, event: dict) -> dict:
    """The pull request event for a dispatch, with the pull request as it is now."""
    pr = get(f"/repos/{repo}/pulls/{requested_number(event)}")
    return {"action": "synchronize", "pull_request": pr, "repository": event.get("repository") or {}}


def load_event() -> tuple[str, dict]:
    """This run's event name and payload, as GitHub Actions provides them."""
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as handle:
        return os.environ["GITHUB_EVENT_NAME"], json.load(handle)
