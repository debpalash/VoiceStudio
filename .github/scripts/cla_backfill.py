"""Run the CLA check on open pull requests, from .github/workflows/cla-backfill.yml.

By hand it checks every open pull request; on its schedule only those that
changed since their last `CLA` result (owner_run.needs_check).
"""
import os
import sys
import time

from cla_check import STATUS_CONTEXT, GitHub, run
from owner_run import SCHEDULE, needs_check

# GitHub allows about 80 content-creating requests a minute, and one check can make four.
PAUSE_SECONDS = 4


def backfill(gh, check, server_url, pause=PAUSE_SECONDS, changed_only=False):
    """Check each open pull request (or, `changed_only`, each that changed). Returns the numbers that failed."""
    failed = []
    for pr in gh.paginate(f"/repos/{gh.repo}/pulls?state=open"):
        number = pr["number"]
        try:
            if changed_only and not needs_check(gh.get, gh.repo, pr, STATUS_CONTEXT):
                continue
        except (RuntimeError, OSError) as err:
            print(f"CLA backfill: #{number} status unreadable: {err}")
            failed.append(number)
            continue
        try:
            check(gh, "pull_request_target", {"pull_request": {"number": number, "head": pr["head"]}}, server_url)
            print(f"CLA backfill: checked #{number}")
        except (RuntimeError, OSError) as err:
            print(f"CLA backfill: #{number} failed: {err}")
            failed.append(number)
        time.sleep(pause)
    return failed


def main():
    gh = GitHub(os.environ["GITHUB_TOKEN"], os.environ["GITHUB_REPOSITORY"],
                os.environ.get("GITHUB_API_URL", "https://api.github.com"))
    failed = backfill(gh, run, os.environ.get("GITHUB_SERVER_URL", "https://github.com"),
                      changed_only=os.environ.get("GITHUB_EVENT_NAME") == SCHEDULE)
    if failed:
        print("CLA backfill: comment recheck on " + ", ".join(f"#{n}" for n in failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
