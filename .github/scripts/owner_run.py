"""Which pull requests the privileged checks run on, and when.

The pull request checks (CLA, commit identities, the open pull request limit,
closed pull request cleanup) run from main on a schedule, every 15 minutes, and
when an owner starts them by hand for one pull request (Actions → the workflow
→ Run workflow, or ``gh workflow run <file> -f pr=<number>``). Nothing a pull
request's author does can start them, so an outsider's event never holds a
write token (GitHub blocks ``pull_request_target`` on public repositories by
default since 2026-12-02). A dispatch becomes the pull request event the checks
already understand, read fresh from the API; a scheduled sweep checks only the
pull requests that changed since their last result (``needs_check``).
"""
from __future__ import annotations

import json
import os
from typing import Callable

DISPATCH = "workflow_dispatch"
SCHEDULE = "schedule"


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


def needs_check(get: Callable[[str], object], repo: str, pr: dict, context: str) -> bool:
    """Whether a sweep must (re)check `pr` for the status `context`.

    True unless its head carries a final result written after the pull request
    last changed (a change in the same second counts as after). Pushes, description edits, labels and comments all move
    `updated_at`, so any of them earns a fresh check. A missing, `pending` (an
    interrupted run, or a change during the check) or `error` (the check itself
    failed, for example an API outage) result is checked again.
    """
    sha = (pr.get("head") or {}).get("sha")
    statuses = get(f"/repos/{repo}/commits/{sha}/statuses?per_page=100") if sha else None
    latest = next((s for s in statuses or [] if isinstance(s, dict) and s.get("context") == context), None)
    if not latest or latest.get("state") in ("pending", "error"):
        return True
    # ISO 8601 UTC timestamps in one format compare in time order as strings.
    return str(latest.get("created_at") or "") <= str(pr.get("updated_at") or "~")


def load_event() -> tuple[str, dict]:
    """This run's event name and payload, as GitHub Actions provides them."""
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as handle:
        return os.environ["GITHUB_EVENT_NAME"], json.load(handle)
