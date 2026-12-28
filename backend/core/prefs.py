"""
Tiny user-preferences store — JSON file in DATA_DIR.

Keeps UI-selected choices (engine picks, translator provider, …) across
process restarts without reaching for a DB table. Environment variables
still win — users who set `OMNIVOICE_TTS_BACKEND=…` are opting into an
explicit override that the UI cannot silently undo.

    resolve("tts_backend", env="OMNIVOICE_TTS_BACKEND", default="omnivoice")
      → env var if set, else prefs.json value, else default.
"""
from __future__ import annotations

import errno
import json
import logging
import os
import tempfile
import threading
from collections.abc import Callable
from typing import Any, Optional

from core.config import DATA_DIR

logger = logging.getLogger("omnivoice.prefs")

_PREFS_PATH = os.path.join(DATA_DIR, "prefs.json")

# Serializes the load-modify-save cycle of every mutation. Writers run on
# many threads (FastAPI's request threadpool, background workers like the
# sidecar-engine installer); without the lock two concurrent set_/delete
# calls interleave their read-modify-write and the later save silently
# drops the other's key. Reads stay lock-free — the atomic os.replace in
# _save guarantees they never see a torn file.
_MUTATE_LOCK = threading.RLock()


def _load(*, strict: bool = False) -> dict:
    try:
        with open(_PREFS_PATH, "r", encoding="utf-8") as f:
            value = json.load(f)
            return value if isinstance(value, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    except (UnicodeError, RecursionError) as e:
        if strict:
            # The file may be readable by another tool/version. A mutation
            # must not replace undecodable or unbounded existing preferences.
            raise OSError(errno.EILSEQ, "Preferences could not be decoded") from e
        return {}
    except Exception as e:
        if strict:
            # Mutation must not replace unread existing settings with defaults.
            raise
        logger.warning("prefs.json unreadable (%s); treating as empty", type(e).__name__)
        return {}


def _save(data: dict) -> None:
    # Atomic write — no half-written JSON if the process dies mid-flush.
    # Derive temp-dir from _PREFS_PATH (not DATA_DIR) so os.replace() always
    # operates within the same filesystem — important when tests redirect the path.
    #
    # os.replace makes this atomic against a *process* dying, not against the
    # *machine* losing power: the rename can reach the disk before the file's data
    # does, leaving the published name holding an empty or torn file. That is the
    # hole core/durable_io.py exists to close, and diagnostic_reports._atomic
    # already does it; prefs.json holds every UI preference (engine picks,
    # translator provider, the analytics/diagnostics consents, the cloud-sync
    # allowlist's Pref slot), so losing it silently reverts settings.
    from core import durable_io  # imported late: prefs loads before everything else

    target_dir = os.path.dirname(_PREFS_PATH) or DATA_DIR
    os.makedirs(target_dir, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".prefs.", suffix=".tmp", dir=target_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.flush()
            durable_io.flush_fd(f.fileno())
        os.replace(tmp, _PREFS_PATH)
        os.chmod(_PREFS_PATH, 0o600)
        durable_io.flush_dir(target_dir)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _announce(key: str) -> None:
    from core import change_hooks  # imported late: prefs loads before everything else

    change_hooks.notify("prefs", key)


def get(key: str, default: Any = None) -> Any:
    return _load().get(key, default)


def with_prefix(prefix: str) -> dict:
    """Every stored setting whose name starts with ``prefix``."""
    return {key: value for key, value in _load().items() if key.startswith(prefix)}


def set_(key: str, value: Any) -> None:
    with _MUTATE_LOCK:
        data = _load(strict=True)
        data[key] = value
        _save(data)
    _announce(key)


def replace_if(key: str, expected: Any, value: Any) -> bool:
    """Set ``key`` only while it still holds ``expected``: a newer choice wins."""
    with _MUTATE_LOCK:
        data = _load(strict=True)
        if data.get(key) != expected:
            return False
        data[key] = value
        _save(data)
    _announce(key)
    return True


def update_mapping(key: str, changes: dict, *, replace: bool = False) -> None:
    """Atomically update one preference object without losing concurrent edits."""
    with _MUTATE_LOCK:
        data = _load(strict=True)
        current = data.get(key)
        value = dict(current) if isinstance(current, dict) and not replace else {}
        value.update(changes)
        data[key] = value
        _save(data)
    _announce(key)


def delete(key: str) -> None:
    with _MUTATE_LOCK:
        data = _load(strict=True)
        data.pop(key, None)
        _save(data)
    _announce(key)


def resolve(key: str, *, env: Optional[str] = None, default: Any = None) -> Any:
    """Env var > prefs.json > default. Env is authoritative so power-users
    can pin a backend without the UI silently changing it."""
    if env:
        v = os.environ.get(env)
        if v:
            return v
    return get(key, default)


# ── external-override detection (#1787 review fix) ──────────────────────────
# restore_env() below uses os.environ.setdefault(), so a value already present
# in the process's environment (shell profile, `.env`, Docker `-e`, systemd
# unit, …) silently wins over anything saved in prefs.json — the setdefault
# call is a no-op. That is the right behavior (env stays authoritative,
# matching resolve()'s contract above), but a Settings control that persists a
# value to prefs.json must not tell the user it "took effect after restart"
# when an external source will keep shadowing it on every future restart too.
#
# _EXTERNALLY_PROVIDED records, once per process start, every bare key that
# was ALREADY present in os.environ the moment restore_env() ran — i.e.
# before our own setdefault() calls could have put it there, and before any
# value our Settings UI ever wrote (Settings only ever writes prefs.json plus
# the CURRENT process's os.environ; it never touches a shell profile or `.env`
# file). Snapshotting unconditionally — not only for keys prefs.json already
# has an entry for — means is_env_shadowed() also answers correctly for a key
# a user is about to save for the FIRST time. Membership is stable for the
# life of the process (nothing removes an inherited env var), and since a
# plain restart re-inherits the same shell / container environment, it is
# also a reliable predictor for the NEXT start: if the external source is
# still exporting the key, the next restart will be shadowed again the same
# way.
_EXTERNALLY_PROVIDED: frozenset[str] = frozenset()


# Ports older versions persisted although the process that binds them never
# reads prefs.json. Restoring one made the backend report a port it was not
# listening on (Settings → Sharing, LAN share and Tailscale targets).
UNRESTORED_ENV_KEYS = frozenset({"OMNIVOICE_PORT", "OMNIVOICE_UI_PORT"})


# Never restore legacy translation credentials through the ordinary prefs path.
SECRET_ENV_KEYS = frozenset({"DEEPL_API_KEY", "MICROSOFT_API_KEY", "GOOGLE_TRANSLATE_API_KEY", "TRANSLATE_API_KEY"})


def restore_env(
    data: dict,
    *,
    read_secret: Callable[[str], str | None] | None = None,
    write_secret: Callable[[str, str], None] | None = None,
) -> None:
    """Restore ``env.*`` prefs into ``os.environ`` (startup only).

    Called once from main.py's ``env_prefs`` step, before any user code reads
    ``os.environ``. Snapshots which keys were already externally provided —
    see :func:`is_env_shadowed` — then restores ordinary preferences via
    ``setdefault`` (never overriding an explicitly-set env var). Encrypted
    preferences and legacy migration require the callbacks supplied by startup.
    """
    global _EXTERNALLY_PROVIDED
    _EXTERNALLY_PROVIDED = frozenset(os.environ.keys())
    # Ordinary settings must restore even if the encrypted store is unavailable.
    for k, v in data.items():
        if not k.startswith("env.") or not v or k[len("env."):] in SECRET_ENV_KEYS:
            continue
        if k[len("env."):] in UNRESTORED_ENV_KEYS:
            continue
        os.environ.setdefault(k[len("env."):], str(v))
    if read_secret is None or write_secret is None:
        return
    for key in SECRET_ENV_KEYS:
        legacy = data.get("env." + key)
        saved = None
        try:
            saved = read_secret("translation_env." + key)
            if legacy and not saved:
                write_secret("translation_env." + key, str(legacy))
                saved = str(legacy)
            if saved:
                os.environ.setdefault(key, saved)
            if legacy:
                delete("env." + key)
        except Exception:
            # Keep legacy values usable for this launch and retry migration on
            # the next start; never delete the only copy after a failed save.
            if saved or legacy:
                os.environ.setdefault(key, str(saved or legacy))
            logger.warning("Could not restore an encrypted preference; other settings are unaffected")



def is_env_shadowed(key: str) -> bool:
    """Whether *key* was already present in the environment from a source
    other than our own prefs restore, as of the last time :func:`restore_env`
    ran. If prefs.json holds (or will hold) a saved value for *key*, that
    value is being silently ignored — and will be again on the next restart —
    unless the external source is removed."""
    return key in _EXTERNALLY_PROVIDED
