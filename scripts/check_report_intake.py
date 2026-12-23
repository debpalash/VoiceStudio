"""Check that a failure-report host really is a report intake.

Sends one empty request with no key and no data. An intake refuses it with a
JSON 400 or 401. A website or an unconfigured proxy answers with a page or a
405, and the apps would then hold every report until it expires unsent.

    python scripts/check_report_intake.py https://app.example.com
"""
from __future__ import annotations

import http.client
import json
import sys
from urllib.parse import urlsplit

PATH = "/api/public/v1/app-events"


def problem(status: int, content_type: str, body: bytes) -> str | None:
    """Why this answer cannot come from a report intake, or None if it can."""
    if status not in (400, 401):
        return f"answered {status}; an intake refuses an empty request with 400 or 401"
    if "json" not in content_type.lower():
        return f"answered {status} without JSON"
    try:
        json.loads(body)
    except ValueError:
        return f"answered {status} with invalid JSON"
    return None


def check(host: str, timeout: float = 15) -> str | None:
    url = urlsplit(host)
    if url.scheme not in ("http", "https") or not url.hostname:
        return "is not an http(s) address"
    kind = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    connection = kind(url.hostname, url.port, timeout=timeout)
    try:
        connection.request("POST", PATH, b"{}", {"Content-Type": "application/json"})
        reply = connection.getresponse()
        return problem(reply.status, reply.getheader("Content-Type", ""), reply.read(65536))
    except (OSError, http.client.HTTPException) as error:
        return f"could not be reached ({type(error).__name__})"
    finally:
        connection.close()


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: check_report_intake.py <host>", file=sys.stderr)
        return 2
    reason = check(argv[0])
    if reason:
        print(f"{argv[0]} {reason}. Failure reports sent there are not delivered.", file=sys.stderr)
        return 1
    print(f"{argv[0]} answers as a report intake.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
