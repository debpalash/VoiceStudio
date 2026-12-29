"""Backend API surface coverage — the whole route inventory in one guard.

Two layers, both reusable across the project:

1. **Snapshot diff** — the live FastAPI app's router endpoints must equal the
   committed snapshot (`tests/fixtures/api_routes.txt`). Any endpoint added,
   removed, renamed, or with changed methods fails here, so the API surface can
   never drift silently. Intentional changes: regenerate with
   `uv run python scripts/dump_api_routes.py` and commit.

2. **Critical-endpoint guard** — a hardcoded set of must-exist endpoints (the
   features every platform's prod use depends on). This can't be satisfied by
   carelessly regenerating the snapshot — the features have to be present.

The route list is computed in a SUBPROCESS (`scripts/dump_api_routes.py
--print`) so importing the app never pollutes this pytest process's
`sys.modules` — which would break later DB-touching tests. The subprocess uses
the same code path as snapshot generation, so the comparison is deterministic
(no in-process / cross-platform skew). `OMNIVOICE_MODEL=test` skips the 2.4 GB
model load.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_REPO / "scripts"))
from dump_api_routes import SNAPSHOT  # noqa: E402

#: Floor for the route census below; the live surface is 447 lines. Kept within
#: 10% of reality by `test_the_route_floor_never_drifts_far_below_the_surface`.
_ROUTE_FLOOR = 430


@pytest.fixture(scope="module")
def live_routes():
    """Route lines from a fresh subprocess — fully isolated from this process."""
    env = dict(os.environ, OMNIVOICE_MODEL="test", OMNIVOICE_DISABLE_FILE_LOG="1")
    proc = subprocess.run(
        [sys.executable, str(_REPO / "scripts" / "dump_api_routes.py"), "--print"],
        cwd=str(_REPO), env=env, capture_output=True, text=True, timeout=180,
    )
    assert proc.returncode == 0, f"route dump failed:\n{proc.stderr}"
    # A library may log to stdout too: keep only "METHOD /path" lines.
    return {ln.strip() for ln in proc.stdout.splitlines() if re.match(r"[A-Z,]+ /", ln)}


# Features that MUST stay reachable. Each entry is "METHOD /path" exactly as the
# snapshot encodes it (the snapshot diff covers the full method set).
_CRITICAL = [
    "GET /health", "GET /system/info", "GET /model/status",
    "POST /generate", "GET /history",
    "GET /profiles", "POST /profiles", "PUT /profiles/{profile_id}",
    "DELETE /profiles/{profile_id}", "POST /design/describe",
    "POST /dub/upload", "POST /dub/ingest-url", "POST /dub/generate/{job_id}",
    "POST /dub/translate",
    "GET /engines", "POST /engines/select",
    "GET /gallery/voices", "GET /archetypes",
    "POST /audiobook", "POST /stories/encode", "POST /batch/enqueue",
    "POST /transcribe", "GET /api/settings/hf-token/state",
    "POST /v1/audio/speech", "POST /v1/audio/transcriptions",
    "GET /.well-known/voicestudio-speech", "GET /v1/audio/capabilities",
    "WS /ws/events", "WS /ws/tts", "WS /ws/transcribe",
    "WS /v1/audio/transcriptions/stream",
]


def test_route_inventory_matches_snapshot(live_routes):
    assert SNAPSHOT.is_file(), (
        f"Missing route snapshot {SNAPSHOT} — run "
        "`uv run python scripts/dump_api_routes.py`."
    )
    snap = {
        ln.strip()
        for ln in SNAPSHOT.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.startswith("#")
    }
    missing = sorted(snap - live_routes)   # in snapshot but gone from the app
    added = sorted(live_routes - snap)     # in the app but not yet snapshotted
    msg = []
    if missing:
        msg.append("Routes REMOVED/renamed since the snapshot (regression?):\n  "
                   + "\n  ".join(missing))
    if added:
        msg.append("Routes ADDED but not in the snapshot:\n  " + "\n  ".join(added))
    if msg:
        msg.append(
            "\nIf this change is intentional, regenerate the snapshot:\n"
            "  OMNIVOICE_MODEL=test uv run python scripts/dump_api_routes.py\n"
            "and commit tests/fixtures/api_routes.txt."
        )
        pytest.fail("\n\n".join(msg))


@pytest.mark.parametrize("entry", _CRITICAL, ids=lambda e: e.replace(" ", "_"))
def test_critical_endpoint_present(live_routes, entry):
    """Each must-exist feature endpoint is registered (method-aware)."""
    method, path = entry.split(" ", 1)
    served = set()
    for ln in live_routes:
        m, p = ln.split(" ", 1)
        if p == path:
            served.update(m.split(","))
    assert served, f"Critical endpoint missing entirely: {path}"
    assert method in served, (
        f"{path} exists but does not serve {method} (serves: {sorted(served)})"
    )


def test_route_count_is_sane(live_routes):
    """A floor so a broken router-mount (silently dropping routes) is caught even
    if the snapshot were regenerated against the breakage.

    The floor tracks the real surface (420 of 445 lines) instead of a number it
    long outgrew: regenerating the snapshot against a broken mount is exactly the
    case the snapshot diff cannot catch, so this is the only guard left — and a
    guard 250 routes below reality guards nothing.
    """
    assert len(live_routes) >= _ROUTE_FLOOR, (
        f"Only {len(live_routes)} routes registered — a router likely failed to "
        f"mount. Expected {_ROUTE_FLOOR}+."
    )


def test_the_route_floor_never_drifts_far_below_the_surface(live_routes):
    """Keep the floor within 10% of the live surface so it cannot rot again.

    It sat at 180 while the app served 430 route lines; the snapshot diff cannot
    catch a mount that broke *before* the snapshot was regenerated, so the floor
    is the guard for that case. Raising it whenever the surface grows is the
    whole maintenance story, and this assertion enforces it.
    """
    assert 10 * _ROUTE_FLOOR >= 9 * len(live_routes), (
        f"The route floor ({_ROUTE_FLOOR}) has drifted more than 10% below the "
        f"live surface ({len(live_routes)} routes): raise _ROUTE_FLOOR."
    )
