"""Check that a failure-report host really is a report intake.

Sends one empty request with no key and no data. An intake refuses it with a
JSON 400 or 401. A website or an unconfigured proxy answers with a page or a
405, and the apps would then hold every report until it expires unsent.

    python scripts/check_report_intake.py https://app.example.com

With ``--config`` it reads the settings file inside a packaged app and also
checks that its key still works. It sends one report dated 1970: a valid key
gets it dropped as too old (202), a revoked key gets 401. Nothing is recorded
either way, and the key is never printed.

    python scripts/check_report_intake.py --config supermetry-app.generated.json
"""
from __future__ import annotations

import argparse
import http.client
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

PATH = "/api/public/v1/app-events"
DEFAULT_HOST = "https://app.supermetry.com"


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


def key_problem(status: int, content_type: str, body: bytes) -> str | None:
    """Why this answer means the key does not work, or None if it does."""
    if status == 401:
        return "rejected the key (401); it was revoked or replaced"
    if status != 202:
        return f"answered {status} to a well-formed report"
    try:
        reply = json.loads(body)
        (drop,) = reply["dropped"]
        # The apps refuse false in place of 0, so compare the types as well.
        settled = [type(reply["accepted"]), type(drop["index"])] == [int, int] and (
            reply["accepted"], drop["index"], drop["reason"]
        ) == (0, 0, "too_old")
    except (ValueError, KeyError, TypeError):
        settled = False
    return None if settled else "answered 202 but did not drop the 1970 report as too old"


def _expired_report(app_id: str) -> bytes:
    event = {"id": "0" * 32, "ts": 1, "install_id": "install_" + "0" * 32, "runtime": "python",
             "kind": "operation_failed", "level": "error", "handled": True, "release": "0.0.0-intake-check",
             "platform": "other", "arch": "other", "tags": {}}
    return json.dumps({"site": app_id, "events": [event]}).encode()


def check(host: str, timeout: float = 15, *, app_id: str = "", key: str = "") -> str | None:
    url = urlsplit(host)
    if url.scheme not in ("http", "https") or not url.hostname:
        return "is not an http(s) address"
    if key and url.scheme != "https" and url.hostname not in ("localhost", "127.0.0.1", "::1"):
        return "is not https, so the key was not sent"
    kind = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    connection = kind(url.hostname, url.port, timeout=timeout)
    try:
        body = _expired_report(app_id) if key else b"{}"
        headers = {"Content-Type": "application/json"} | ({"X-Supermetry-Key": key} if key else {})
        connection.request("POST", PATH, body, headers)
        reply = connection.getresponse()
        judge = key_problem if key else problem
        return judge(reply.status, reply.getheader("Content-Type", ""), reply.read(65536))
    except (OSError, http.client.HTTPException) as error:
        return f"could not be reached ({type(error).__name__})"
    finally:
        connection.close()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Check that failure reports can be delivered.")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("host", nargs="?", help="report host, such as https://app.example.com")
    target.add_argument("--config", type=Path, help="supermetry-app.generated.json from a packaged app")
    args = parser.parse_args(argv)
    host, app_id, key = args.host, "", ""
    if args.config:
        config = json.loads(args.config.read_text(encoding="utf-8"))
        host, app_id, key = (config.get(name) or "" for name in ("host", "app_id", "ingest_key"))
        host = host or DEFAULT_HOST
        if not app_id or not re.fullmatch(r"smk_[a-z2-7]{39}", str(key)):
            print("This build has no usable report credentials.", file=sys.stderr)
            return 1
    reason = check(host, app_id=app_id, key=key)
    if reason:
        print(f"{host} {reason}. Failure reports sent there are not delivered.", file=sys.stderr)
        return 1
    print(f"{host} accepts this build's reports." if key else f"{host} answers as a report intake.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
