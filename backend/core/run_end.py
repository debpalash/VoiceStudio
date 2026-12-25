"""Whether the desktop app ended an earlier backend run on purpose.

The app lists those runs in a small file before the process can be ended
(``electron/src/main/backend-run-end.ts``): Windows signing out or restarting,
and a quit that outlasts ``/system/shutdown-intent``, never reach the shutdown
hooks that retire the crash markers. A run that died by itself is not listed.
"""
from __future__ import annotations

import json
import os


def current_run_id() -> str | None:
    return os.environ.get("OMNIVOICE_RUN_ID") or None


def ended_deliberately(run_id: object) -> bool:
    path = os.environ.get("OMNIVOICE_ENDED_RUNS")
    if not path or not isinstance(run_id, str) or not run_id:
        return False
    try:
        with open(path, encoding="utf-8") as handle:
            ended = json.loads(handle.read(4096))
    except (OSError, ValueError):
        return False
    return isinstance(ended, list) and run_id in ended
