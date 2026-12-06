#!/usr/bin/env python3
"""Run base-owned identity policy against fetched PR commits as inert data.

An owner starts it by hand for one pull request (.github/scripts/owner_run.py);
it publishes a separate commit status.
An unprivileged fork workflow can forge a native job name, but cannot replace
this status with its read-only token. The native job remains an API-health gate.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cla_check import GitHub, head_blockers, set_status
from owner_run import DISPATCH, SCHEDULE, load_event, needs_check, pull_request_event

ROOT = Path(__file__).resolve().parents[2]
STATUS_CONTEXT = "Commit identity policy"


def run_url() -> str | None:
    """The workflow run writing a status, so a maintainer can see when it started."""
    run = os.environ.get("GITHUB_RUN_ID")
    if not run:
        return None
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    return f"{server}/{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/{run}"


def _snapshot(pr: dict) -> tuple:
    return (pr.get("state"), pr["head"]["sha"], pr["base"]["sha"], pr.get("body") or "")


def run(gh: GitHub, event: dict, root: Path = ROOT) -> bool:
    event_pr = event["pull_request"]
    number = int(event_pr["number"])
    pending_sha = event_pr["head"]["sha"]
    set_status(gh, pending_sha, "pending", "Checking commit identities", doc_url=run_url(), context=STATUS_CONTEXT)
    pr = gh.get(f"/repos/{gh.repo}/pulls/{number}")
    if pr["state"] != "open":
        return True
    sha, base = pr["head"]["sha"], pr["base"]["sha"]
    if not all(re.fullmatch(r"[0-9a-f]{40}", value) for value in (sha, base)):
        raise RuntimeError("Invalid commit identity comparison")
    if sha != pending_sha:
        raise RuntimeError("PR head changed since this event; run the current target workflow")

    if head_blockers(gh, pr):
        set_status(gh, sha, "failure", "Close duplicate PR heads and rerun the survivor's identity check",
                   doc_url=run_url(), context=STATUS_CONTEXT)
        return False

    # Fetch objects only: never checkout PR files, run its workflows, or fall
    # back to its checker. The base checkout holds every executable policy file.
    environment = {key: value for key, value in os.environ.items() if key != "GITHUB_TOKEN"}
    # The policy is main as the owner ran it, whatever branch the pull request
    # targets (main or an integration branch). The base is only the start of the
    # commit range, so it must be present, as a full clone of every branch has it.
    has_base = subprocess.run(["git", "cat-file", "-e", f"{base}^{{commit}}"], cwd=root, env=environment)
    if has_base.returncode != 0:
        raise RuntimeError("The PR base commit is not in this checkout; run the workflow from main")
    subprocess.run(["git", "fetch", "--no-tags", "origin", f"refs/pull/{number}/head"],
                   cwd=root, env=environment, check=True)
    fetched = subprocess.check_output(["git", "rev-parse", "FETCH_HEAD"], cwd=root, env=environment, text=True).strip()
    if fetched != sha:
        raise RuntimeError("PR head changed during fetch; recheck")
    with tempfile.TemporaryDirectory(prefix="identity-event-") as directory:
        metadata = Path(directory) / "event.json"
        metadata.write_text(json.dumps({"pull_request": {"body": pr.get("body")}}), encoding="utf-8")
        result = subprocess.run([
            sys.executable, str(root / "scripts/check_commit_identities.py"),
            "--hash-file", str(root / "scripts/blocked_identity_hashes.txt"),
            "--range", f"{base}..{sha}", "--event", str(metadata),
        ], cwd=root, env=environment)
    if result.returncode not in (0, 1):
        raise RuntimeError("Commit identity policy could not be evaluated")
    if _snapshot(gh.get(f"/repos/{gh.repo}/pulls/{number}")) != _snapshot(pr):
        raise RuntimeError("PR metadata changed during identity evaluation; recheck")
    duplicates = head_blockers(gh, pr)
    passed = result.returncode == 0 and not duplicates
    set_status(gh, sha, "success" if passed else "failure",
               ("Close duplicate PR heads and rerun the survivor's identity check" if duplicates else
                "Commit identities are clean" if passed else "Blocked commit identities or agent attribution"),
               doc_url=run_url(), context=STATUS_CONTEXT)
    # An edit between the last read and the status write is older than the
    # status, so a sweep would keep a result that never saw it: reopen it, also
    # when the pull request cannot be read to prove nothing changed.
    try:
        changed = _snapshot(gh.get(f"/repos/{gh.repo}/pulls/{number}")) != _snapshot(pr)
    except Exception:
        set_status(gh, sha, "pending", "Could not confirm the result; it runs again", doc_url=run_url(), context=STATUS_CONTEXT)
        raise
    if changed:
        set_status(gh, sha, "pending", "Changed during the check; it runs again", doc_url=run_url(), context=STATUS_CONTEXT)
        return False
    return passed


def resolve_failed_evaluation(gh: GitHub, event: dict) -> None:
    """Give a failed evaluation a terminal status instead of leaving `pending`.

    ``run`` writes ``pending`` before it evaluates. GitHub does not retry a
    failed job, so an exception on a recoverable race (the pull request's base or
    head moved while the checkout was taken) would leave the required
    ``Commit identity policy`` status pending forever: the merge stays blocked
    and the only clue is a log nobody is pointed at.

    Each run reads the pull request afresh, so running the workflow again
    evaluates the current head and base.
    """
    sha = str(((event.get("pull_request") or {}).get("head") or {}).get("sha") or "")
    try:
        set_status(gh, sha, "error", "Run the commit identity workflow again to re-check",
                   doc_url=run_url(), context=STATUS_CONTEXT)
    except Exception as status_error:  # noqa: BLE001 - the job is already failing
        print(f"identity check: could not resolve the pending status: {status_error}", file=sys.stderr)


def sweep(gh: GitHub, check=run) -> list[int]:
    """Check every open pull request that changed since its last result. Returns those that failed."""
    failed = []
    for pr in gh.paginate(f"/repos/{gh.repo}/pulls?state=open"):
        try:
            if not needs_check(gh.get, gh.repo, pr, STATUS_CONTEXT):
                continue
        except Exception as error:  # noqa: BLE001 - its status stays as it is; the next sweep retries
            print(f"#{pr['number']}: could not read its identity status: {error}", file=sys.stderr)
            failed.append(pr["number"])
            continue
        event = {"pull_request": pr}
        try:
            print(f"#{pr['number']}: commit identity policy", "passed" if check(gh, event) else "blocked")
        except Exception as error:  # noqa: BLE001 - one pull request must not stop the rest
            print(f"#{pr['number']}: could not check commit identities: {error}", file=sys.stderr)
            resolve_failed_evaluation(gh, event)
            failed.append(pr["number"])
    return failed


def main() -> int:
    event_name, event = load_event()
    if event_name not in (DISPATCH, SCHEDULE):
        raise RuntimeError("Identity enforcement runs only from main, on its schedule or an owner's request")
    gh = GitHub(os.environ["GITHUB_TOKEN"], os.environ["GITHUB_REPOSITORY"],
                os.environ.get("GITHUB_API_URL", "https://api.github.com"))
    if event_name == SCHEDULE:
        return 1 if sweep(gh) else 0
    event = pull_request_event(gh.get, gh.repo, event)
    try:
        passed = run(gh, event)
    except Exception:
        resolve_failed_evaluation(gh, event)
        raise
    print("Commit identity policy:", "passed" if passed else "blocked")
    return 0  # eligibility is the status; API/execution failures raise


if __name__ == "__main__":
    sys.exit(main())
