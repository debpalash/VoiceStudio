"""SubprocessBackend — long-lived sidecar-process TTS primitive (Phase 2.1).

The architectural keystone for engine isolation. Engines that need their
own Python venv (because their dependency pins conflict with VoiceStudio's
— IndexTTS demands `transformers<5`, VoiceStudio demands `transformers>=5.3`)
run inside a `subprocess.Popen` child interpreter. The parent backend
talks to them through length-prefixed JSON over the child's stdin/stdout.

Subclasses (e.g. ``IndexTTSSubprocessBackend`` in Plan 02-03, the future
Supertonic-3 backend in Phase 3) override exactly two class methods:

    @classmethod
    def venv_python(cls) -> Path: ...   # path to the engine's python
    @classmethod
    def sidecar_script(cls) -> Path: ...  # path to backend/engines/<id>/main.py

Everything else — spawn, ready-handshake, request/response, GPU-slot
accounting, atexit teardown, stderr drainage, process-group cleanup — is
owned by this base class.

NOT IMPLEMENTED with the multiprocessing module (Locked Decision D4 — no
process-cloning variants of any kind). The whole point of this primitive
is to run a *different* Python interpreter than the parent's;
multiprocessing can only clone the current interpreter, which defeats
the dependency-isolation goal. Anyone tempted to "simplify" this should
re-read 02-RESEARCH.md Pitfall 1.

Threat-model summary (see Plan 02-01 frontmatter):
    T-02-01 — DoS via length-prefix: hard cap 64 MB per frame in ``_recv``.
    T-02-02 — GPU slot leak on sidecar death: try/finally in ``generate``.
    T-02-03 — token bytes in stderr: drain via the same logging filter that
              AUTH-05 installed (``HFTokenRedactor``) on the root logger.
    T-02-04 — compromised sidecar emitting unexpected ops: parent allowlist
              ``PARENT_INBOUND_OPS`` rejects everything else.
    T-02-05 — nested containment: a retained POSIX supervisor process group or
              Windows Job owns each engine operation, while still permitting
              independent timeout teardown and cleanup on backend death.
"""
from __future__ import annotations

import atexit
import base64
import contextlib
import collections
import json
import logging
import math
import os
import signal
import struct
import subprocess
import sys
import threading
import time
import weakref
from pathlib import Path
from typing import Optional

import numpy as np
import torch

from core.contained_subprocess import spawn_owned
from core.spoken_text import SpokenText
from services.tts_backend import TTSBackend

logger = logging.getLogger("omnivoice.subprocess_backend")


def _os_exec_refusal(exc: OSError) -> str:
    """User-facing cause for a spawn-time OSError, built from errno/strerror
    only — ``str(exc)`` commonly embeds ``exc.filename`` (the interpreter's
    absolute path, i.e. the user's home directory), and this string flows
    into a 503 detail and the UI log viewer / pasted bug reports."""
    cause = exc.strerror or "execution failed"
    if exc.errno is not None:
        cause = f"[Errno {exc.errno}] {cause}"
    return cause


# ── Wire protocol constants ────────────────────────────────────────────────

#: Hard cap per frame body. Defeats length-prefix DoS where a malicious or
#: corrupted sidecar sends `0xFFFFFFFF` and the parent would allocate 4 GB
#: before realising the body never arrives. See T-02-01.
MAX_FRAME_BYTES = 64 * 1024 * 1024

#: Parent-side op allowlist. Any sidecar frame whose ``op`` is not in this
#: set is logged and discarded — prevents a compromised sidecar from
#: invoking unintended parent code paths. See T-02-04.
PARENT_INBOUND_OPS = frozenset({
    "ready", "pong", "audio", "segments", "progress", "error",
    "gpu_acquire", "gpu_release",
})

#: Reference list of ops the sidecar accepts (informational — enforced on
#: the sidecar side, not in this module).
SIDECAR_INBOUND_OPS = frozenset({"ping", "load", "synthesize", "transcribe", "shutdown"})

#: Timeout for the initial ready handshake. Some engines (IndexTTS, large
#: torch.compile graphs) take 20–25 s to import their dependencies before
#: emitting the first frame; 30 s is a comfortable upper bound that still
#: surfaces a hung sidecar within a single CI run.
SPAWN_READY_TIMEOUT_S = 30.0
# How much of a sidecar's stderr a failed ready handshake quotes (#2026).
_STDERR_TAIL_LINES = 12
_STDERR_TAIL_CHARS = 800

# How a process that printed nothing about its end was stopped.
_KILLED = "the system stopped it, usually because memory ran out"
_CRASHED = "it crashed in its own native code"
_UNSUPPORTED = "it uses instructions this processor does not have"
_EXIT_MEANINGS = {
    -9: _KILLED,  # SIGKILL
    137: _KILLED,  # the same, reported by a container or shell
    -11: _CRASHED,  # SIGSEGV
    -getattr(signal, "SIGBUS", 7): _CRASHED,  # numbered differently per system
    -6: _CRASHED,  # SIGABRT
    -4: _UNSUPPORTED,  # SIGILL
    0xC0000005: _CRASHED,  # access violation
    0xC0000409: _CRASHED,  # fail-fast
    0xC00000FD: _CRASHED,  # stack overflow
    0xC0000374: _CRASHED,  # heap corruption
    0xC000001D: _UNSUPPORTED,  # illegal instruction
    0xC0000017: _KILLED,  # no memory
    0xC000012D: _KILLED,  # commitment limit
}

# Silence budget for ping/health-check reads (header only, best effort). It
# bounds a hung sidecar in health_check(), so it has to stay short; generate()
# uses GENERATE_RECV_TIMEOUT_S instead.
RECV_TIMEOUT_S = 60.0

# Floor for generate()'s per-frame silence deadline when an engine does not pick
# its own. It must never undercut model_manager.generate_timeout_s (300 s on an
# accelerator, 600 s on CPU), so it sits at the CPU figure. A literal on purpose:
# model_manager is only imported lazily here and its value is env-driven; a test
# keeps the two aligned.
GENERATE_RECV_TIMEOUT_S = 600.0


# ── Idle sidecar reaping (parity Action 13) ─────────────────────────────────
#
# A subprocess engine's sidecar holds a process and, for GPU engines, VRAM —
# for the whole life of the backend, even when the user has moved on to another
# engine. The default in-process VoiceStudio model already idle-unloads via
# model_manager.idle_worker; this gives the *subprocess* engine class the same
# treatment: a background reaper shuts down sidecars that have been idle past a
# timeout, and the next request transparently respawns one (the base already
# relaunches on a dead process). Reaping is provably safe against an in-flight
# op because the reaper only acts while holding the per-backend lock acquired
# NON-blockingly — if an op holds it, the reaper skips that backend this round.
#
# Default idle timeout. The live value is resolved per-tick via
# _resolve_sidecar_idle_timeout() (MM2-05) so the Settings store can tune it
# without a restart; the env var still wins. Kept as a module constant for the
# import-time default and for tests that monkeypatch it.
SIDECAR_IDLE_TIMEOUT_S = float(os.environ.get("OMNIVOICE_SIDECAR_IDLE_TIMEOUT_S", "300"))
_REAPER_INTERVAL_S = 30.0


def _resolve_sidecar_idle_timeout() -> float:
    """Idle-reap timeout in seconds (MM2-05): prefs store → env → default, with
    env winning. ``<= 0`` disables reaping. Resolved lazily so a settings change
    takes effect without a restart."""
    from core import prefs
    try:
        return float(prefs.resolve(
            "sidecar_idle_timeout_seconds",
            env="OMNIVOICE_SIDECAR_IDLE_TIMEOUT_S",
            default=SIDECAR_IDLE_TIMEOUT_S,
        ))
    except (TypeError, ValueError):
        return SIDECAR_IDLE_TIMEOUT_S

#: Weak registry of live SubprocessBackend instances the reaper scans. Weak so
#: discarded backends (the fresh-per-call instances) don't leak — once GC'd and
#: their atexit shutdown fires, they drop out on their own.
_LIVE_BACKENDS: "weakref.WeakSet" = weakref.WeakSet()
_reaper_started = False
_reaper_lock = threading.Lock()


def reap_idle_sidecars(timeout_s: float | None = None) -> int:
    """Shut down sidecars idle longer than ``timeout_s``. Returns the count
    reaped. A non-positive timeout disables reaping (returns 0). Safe to call
    from any thread — it never touches a backend that is mid-op (it acquires
    the backend lock non-blockingly and skips on contention)."""
    timeout = _resolve_sidecar_idle_timeout() if timeout_s is None else timeout_s
    if timeout <= 0:
        return 0
    reaped = 0
    for b in list(_LIVE_BACKENDS):
        proc = getattr(b, "_proc", None)
        if proc is None or proc.poll() is not None:
            continue  # no live sidecar to reap
        if b.idle_seconds() < timeout:
            continue
        if not b._lock.acquire(blocking=False):
            continue  # an op holds the lock → not idle; skip this round
        try:
            # Re-check under the lock: an op may have just spawned/used it.
            proc = b._proc
            if proc is not None and proc.poll() is None and b.idle_seconds() >= timeout:
                logger.info(
                    "[%s] reaping idle sidecar (idle %.0fs ≥ %.0fs) to free its "
                    "process/VRAM; next request respawns it",
                    b.id, b.idle_seconds(), timeout,
                )
                b.shutdown()  # shutdown() does not take _lock, so no re-entrancy
                reaped += 1
        finally:
            b._lock.release()
    return reaped


def _force_reap(predicate) -> int:
    """Shut down every live sidecar matching ``predicate`` *now*, ignoring idle
    time. Returns the count shut down. Busy-guarded exactly like the idle
    reaper — a sidecar mid-op (lock held) is skipped, never interrupted; the
    next request transparently respawns whatever was shut down. This backs the
    user-initiated "free engine VRAM now" path (parity Action 13), distinct
    from the time-based auto-reaper."""
    reaped = 0
    for b in list(_LIVE_BACKENDS):
        proc = getattr(b, "_proc", None)
        if proc is None or proc.poll() is not None:
            continue  # no live sidecar
        if not predicate(b):
            continue
        if not b._lock.acquire(blocking=False):
            continue  # an op holds the lock → busy; skip (caller may retry)
        try:
            proc = b._proc
            if proc is not None and proc.poll() is None:
                logger.info(
                    "[%s] manual sidecar unload (freeing process/VRAM on "
                    "request); next request respawns it", b.id,
                )
                b.shutdown()  # shutdown() does not take _lock, so no re-entrancy
                reaped += 1
        finally:
            b._lock.release()
    return reaped


def list_live_sidecars() -> list[dict]:
    """Snapshot of subprocess engines with a currently-running sidecar, for the
    loaded-models panel. Each entry: ``{id, pid, idle_seconds}``. Lets a user
    see (and free) sidecar VRAM the same way they unload the in-process TTS
    model."""
    out: list[dict] = []
    for b in list(_LIVE_BACKENDS):
        proc = getattr(b, "_proc", None)
        if proc is None or proc.poll() is not None:
            continue
        out.append({
            "id": b.id,
            "pid": proc.pid,
            "idle_seconds": round(b.idle_seconds(), 1),
            "vram_mb": round(getattr(b, "_vram_mb", 0.0), 1),  # MM2-08; 0 = CPU/unmeasured
        })
    return out


@contextlib.contextmanager
def exclusive_engine(engine_id: str):
    """Keep every request away from ``engine_id`` while its files are deleted.

    Yields ``True`` once no request can touch the install: the engine is marked
    removing first (so a backend created now refuses to spawn, and installs are
    refused), then every instance's op lock is taken without waiting and its
    sidecar stopped. Yields ``False``, holding nothing, when a request is
    mid-operation, including one still resolving its environment before the
    process exists.
    """
    from services import engine_removal

    with engine_removal.removing(engine_id):
        if engine_removal.in_use(engine_id):
            yield False
            return
        held = []
        try:
            for backend in list(_LIVE_BACKENDS):
                if backend.id != engine_id:
                    continue
                if not backend._lock.acquire(blocking=False):
                    yield False
                    return
                held.append(backend)
            for backend in held:
                proc = getattr(backend, "_proc", None)
                if proc is not None and proc.poll() is None:
                    backend.shutdown()  # shutdown() does not take _lock
            yield True
        finally:
            for backend in held:
                backend._lock.release()


def unload_sidecar(engine_id: str) -> int:
    """Force-shut a specific engine's sidecar now (busy-guarded). Returns the
    number shut down (0 if it wasn't running or was busy)."""
    return _force_reap(lambda b: b.id == engine_id)


def unload_all_sidecars() -> int:
    """Force-shut every live sidecar now (busy-guarded). Returns the count."""
    return _force_reap(lambda b: True)


def _reaper_loop() -> None:
    while True:
        time.sleep(_REAPER_INTERVAL_S)
        try:
            reap_idle_sidecars()
        except Exception:  # pragma: no cover - defensive; a reap error must not kill the thread
            logger.exception("sidecar idle reaper error")


def _ensure_reaper_running() -> None:
    """Start the daemon reaper thread once, lazily, on first sidecar spawn."""
    global _reaper_started
    if _reaper_started or _resolve_sidecar_idle_timeout() <= 0:
        return
    with _reaper_lock:
        if _reaper_started:
            return
        threading.Thread(
            target=_reaper_loop, name="sidecar-idle-reaper", daemon=True,
        ).start()
        _reaper_started = True


# ── Base class ─────────────────────────────────────────────────────────────


#: How often to prove liveness while an engine's venv is being resolved.
#: Matches the sidecar's own cold-load cadence (#1367) so the guarded waiter
#: sees the same rhythm from both steps.
_RESOLVE_HEARTBEAT_S = 5.0


#: Progress stages that only re-arm the recv watchdog. They prove the child is
#: alive, not that a cold load advanced, so they never extend the pool job's
#: execution budget (#2435, #4228).
_UNCREDITED_PROGRESS_STAGES = frozenset({"generating", "reference_asr"})


@contextlib.contextmanager
def _heartbeat_while_resolving(engine_id: str):
    """Report progress while a slow engine-venv resolution runs (#1414).

    A probe that spawns interpreters, or a bootstrap that installs torch, can
    outlast the generate budget on its own. Both are demonstrably *working*
    the whole time, so the deadline should extend rather than expire — which
    is what the execution clock's load heartbeat is for.

    Two details that are easy to get wrong:

    * **Pool jobs only.** An off-pool caller never runs on a thread the clock
      tracks, and heartbeating from one would credit an ident a pool worker
      might later reuse — up to a grace period of unearned extension, which
      is the #1379 lesson.
    * **The resolving thread's ident, not the beater's.** The heartbeat runs
      on a helper thread so it can tick while resolution blocks, but the job
      the clock is watching is the caller's. Capturing the ident up front is
      what makes the extension land on the right job.

    Never raises: a failed heartbeat must not fail a generation.
    """
    try:
        from services.model_manager import running_on_gpu_pool

        on_pool = running_on_gpu_pool()
    except Exception:  # noqa: BLE001 — best-effort by construction
        on_pool = False
    if not on_pool:
        yield
        return

    ident = threading.get_ident()
    stop = threading.Event()

    def _beat():
        try:
            from services.model_manager import (
                MODEL_LOAD_HEARTBEAT_GRACE_S, _MODEL_LOAD_ACTIVITY,
            )
        except Exception:  # noqa: BLE001
            return
        while not stop.wait(_RESOLVE_HEARTBEAT_S):
            try:
                _MODEL_LOAD_ACTIVITY[ident] = (
                    time.monotonic(), MODEL_LOAD_HEARTBEAT_GRACE_S,
                )
            except Exception:  # noqa: BLE001
                return

    t = threading.Thread(
        target=_beat, name=f"{engine_id}-resolve-heartbeat", daemon=True,
    )
    t.start()
    try:
        yield
    finally:
        stop.set()
        # Join, don't just signal. `_beat()` can be past its `stop.wait()` and
        # already committed to a write at the moment the flag is set, so
        # signalling alone lets that write land at an arbitrary later point.
        #
        # That matters because of what runs next: `_run_on_gpu_pool`'s `_job`
        # pops this ident from `_MODEL_LOAD_ACTIVITY` in its `finally`
        # (model_manager.py) precisely so a stale beat cannot vouch for a
        # future job — GPU-pool idents are reused. A write arriving after that
        # pop resurrects the entry, and the next job scheduled onto this
        # worker inherits a heartbeat it never emitted: the wedge detector
        # reads it as live progress and keeps extending a job that is stuck.
        #
        # Joining orders the last write BEFORE the pop, so the pop clears it.
        # This must not be bounded: returning while the helper is still alive
        # would recreate the late-write race this join closes.  The helper's
        # only work after ``wait`` is an in-memory mapping assignment guarded
        # by its own broad exception handler, so there is no blocking external
        # operation to time out here.
        t.join()


def bootstrap_python_hint(bootstrap) -> Optional[Path]:
    """Return only an interpreter chosen by the bootstrap's import checks.

    Candidate paths can exist but fail imports. Inventory must not select a
    candidate itself or execute a potentially expensive bootstrap probe.
    """
    resolved = getattr(bootstrap, "_resolved_python", None)
    return Path(resolved) if resolved is not None else None


def sidecar_command(python_path: str, script_path: str) -> list[str]:
    """How an engine's own Python is started.

    On Windows through a small launcher, without which engines that use
    SentencePiece cannot read their vocabulary from a non-English folder.
    """
    if sys.platform != "win32":
        return [python_path, script_path]
    from engines import _sentencepiece_paths

    return [python_path, str(Path(_sentencepiece_paths.__file__).resolve()), script_path]


# How huggingface_hub words a file it may not fetch in offline mode, beyond the
# connectivity errors core.failure knows.
_HF_OFFLINE_SIGNS = ("offline mode is enabled", "outgoing traffic has been disabled")


class SubprocessBackend(TTSBackend):
    """Long-lived sidecar-process TTS backend. Subclasses provide
    ``venv_python()`` and ``sidecar_script()``; the base class owns
    spawn/shutdown/_send/_recv/generate + GPU-slot acquire/release.
    """

    # Stable marker so `list_backends()` can detect subprocess-isolated
    # backends without relying on `issubclass()`. ``issubclass`` fails when
    # test fixtures purge `sys.modules["services"]` (as the token_resolver
    # tests do for DB isolation) — the re-imported SubprocessBackend would
    # be a different class object from the one the subclass closed over.
    # A duck-typed marker survives that.
    _is_subprocess_isolated: bool = True
    spawn_ready_timeout_s: float = SPAWN_READY_TIMEOUT_S

    # Generation happens in the sidecar: parent-side accelerator counters
    # can't see its allocations (see TTSBackend.runs_out_of_process).
    runs_out_of_process: bool = True

    # Default sample rate; subclasses override.
    _DEFAULT_SAMPLE_RATE = 24000

    # Seconds of sidecar silence generate() tolerates before killing it. The
    # old default was the 60 s ping budget, which cut engines off mid-sentence
    # (#2103). Engines may override with a class attribute or a property.
    recv_timeout_s: float = GENERATE_RECV_TIMEOUT_S
    # Gated weights need the official Hub and its credentials in auto mode.
    requires_hf_auth: bool = False

    # ── instance state (initialised in __init__) ───────────────────────────

    def __init__(self) -> None:
        from services.sidecar_revisions import current
        self._sidecar_revision = current(self.id)
        self._proc: Optional[subprocess.Popen] = None
        # A failed bounded reap must retain ownership and forbid reuse. This
        # lock is separate from _lock: the receive owner joins its watchdog.
        self._timeout_quarantine: list[subprocess.Popen] = []
        self._timeout_quarantine_lock = threading.Lock()
        # Single lock serialises spawn + every send/recv pair so two threads
        # can't interleave half-frames on the same pipe.
        self._lock = threading.Lock()
        self._stderr_thread: Optional[threading.Thread] = None
        # The current sidecar's last stderr lines and whether the last
        # receive hit its deadline, so a failed ready handshake can say
        # which way it failed (#2026).
        self._stderr_tail: collections.deque = collections.deque(maxlen=_STDERR_TAIL_LINES)
        self._spoken_text = SpokenText()
        self._last_recv_timed_out = False
        # (process, proof) from the last audio reply: which model files made it.
        self.last_model_proof: Optional[tuple] = None
        # A sidecar that asked to be replaced (its reply carried
        # ``replace_process``). The next request starts a fresh one first.
        self._replace_proc: Optional[subprocess.Popen] = None
        # Monotonic timestamp of the last sidecar activity, for the idle reaper
        # (parity Action 13). Registered in the weak live-backend set so the
        # reaper can find this instance's sidecar.
        self._last_used = time.monotonic()
        # Last-known GPU memory the sidecar self-reported in a pong (MM2-08).
        # 0 = CPU-only or not yet measured. The parent can't measure a child's
        # VRAM, so this is the only source of a real figure.
        self._vram_mb = 0.0
        _LIVE_BACKENDS.add(self)
        # Idempotent atexit shutdown (Pitfall 6 layer 1). If the interpreter
        # exits without an explicit shutdown call, this still tears down the
        # sidecar tree.
        atexit.register(self.shutdown)

    def _touch(self) -> None:
        """Mark the sidecar as just-used so the idle reaper leaves it alone."""
        self._last_used = time.monotonic()

    def loaded_model_proof(self, since: Optional[tuple] = None) -> Optional[dict]:
        """Files behind the sidecar's latest speech: ``{"folder", "digest"}``.

        ``{}`` when it spoke but cannot prove which files it loaded. ``since``
        is ``last_model_proof`` from before the caller's own work: speech made
        after it keeps its proof even if that sidecar has quit. Older proof
        counts only while its sidecar still runs; otherwise None (not loaded).
        """
        seen = self.last_model_proof
        if seen is None:
            return None
        if seen is since and (seen[0] is not self._proc or seen[0] is None or seen[0].poll() is not None):
            return None
        return seen[1] if isinstance(seen[1], dict) else {}

    def model_folder(self) -> Optional[str]:
        """The folder the next load will read, when known without loading."""
        return None

    def default_reference(self) -> Optional[str]:
        """The clip a line without a voice is spoken in, when it is a file
        outside ``model_folder()``. Replacing it changes the voice."""
        return None

    def _validate_generate_authorization(self) -> None:
        """Revalidate subclass-specific authorization after queueing.

        Called while ``_lock`` is held and immediately before sidecar access so
        a request that waited behind another synthesis cannot outlive a revoked
        capability. Most subprocess engines have no extra authorization.
        """

    def idle_seconds(self) -> float:
        """Seconds since the last sidecar activity (spawn or frame I/O)."""
        return time.monotonic() - self._last_used

    def unload(self) -> None:
        """Release this instance's sidecar (MM2-02). Routes to the same
        force-reap path the manual /model/unload endpoint uses, so a busy
        sidecar (mid-synth) is skipped, not interrupted. Only its own process:
        a dropped instance may already have a replacement with the same id.
        Idempotent: a no-op when no sidecar is running. Inherited by every
        subprocess engine."""
        try:
            _force_reap(lambda b: b is self)
        except Exception:
            pass

    # ── subclass contract ──────────────────────────────────────────────────

    @classmethod
    def venv_python(cls) -> Path:
        """Path to the Python interpreter that runs the sidecar.

        Subclasses point at their engine's dedicated venv. The echo sidecar
        and unit tests point at ``sys.executable`` so they run under the
        bare parent interpreter.
        """
        raise NotImplementedError

    @classmethod
    def shares_parent_torch(cls) -> bool:
        """Whether the sidecar runs this process's interpreter, and so imports
        this process's PyTorch build.

        Must stay cheap and side-effect free: the Settings GPU report asks it
        for every subprocess engine, so it may not resolve, probe or bootstrap
        a venv the way some ``venv_python()`` implementations do. Subclasses
        whose ``venv_python()`` can return ``sys.executable`` override it.
        """
        return False

    @classmethod
    def sidecar_python_hint(cls) -> Optional[Path]:
        """The interpreter the sidecar would run, if it can be told cheaply.

        Used only for routing metadata, so it must never spawn, probe or
        bootstrap a venv (unlike some ``venv_python()`` implementations).
        ``None`` means unknown. Subclasses with a cheap lookup override it.
        """
        return None

    @classmethod
    def _sidecar_torch_lacks_hip(cls) -> Optional[bool]:
        """Return True for non-HIP Torch, or None when GPU execution is unverified."""
        from services.sidecar_rocm_metadata import sidecar_torch_lacks_hip
        return sidecar_torch_lacks_hip(cls)

    @classmethod
    def runtime_compute_profile(cls, caps) -> dict:
        """Report unknown until separate sidecar GPU execution is verified."""
        profile = super().runtime_compute_profile(caps)
        compat = tuple(profile["gpu_compat"])
        if caps.family == "rocm" and "rocm" in compat:
            lacks_hip = cls._sidecar_torch_lacks_hip()
            if lacks_hip is None:
                profile.update(effective_device="unknown", routing_status="unknown",
                               routing_reason=None, runtime_device_verified=False)
            elif lacks_hip:
                from services.engine_routing import resolve_routing
                compat = tuple(c for c in compat if c != "rocm")
                profile.update(gpu_compat=compat, **resolve_routing(
                    compat, caps, profile["min_vram_gb"], parent_torch=False,
                ))
        return profile

    @classmethod
    def sidecar_script(cls) -> Path:
        """Path to the sidecar entrypoint (`backend/engines/<id>/main.py`)."""
        raise NotImplementedError

    # ── lifecycle ──────────────────────────────────────────────────────────

    def extra_spawn_env(self) -> dict[str, str]:
        """Engine-specific environment for this sidecar process (default none)."""
        return {}

    #: Variables only the parent may set for the child (e.g. an acceptance
    #: signal): an inherited value from the user's shell is dropped first.
    parent_owned_env: tuple[str, ...] = ()
    #: The engine's own loader asks the hub about files it already has. With no
    #: internet each question is retried for about 20 seconds, minutes in all, so
    #: it is then started in the hub's offline mode, which goes to the files.
    asks_hub_when_loading = False

    def _apply_engine_env(self, env: dict) -> None:
        for key in self.parent_owned_env:
            env.pop(key, None)
        env.update(self.extra_spawn_env())

    def _spawn(self) -> None:
        """Launch the sidecar if not already running. Blocks on the ready
        handshake. Caller must hold self._lock."""
        if not self._retry_timeout_cleanup():
            raise RuntimeError(
                f"{self.id} sidecar is still stopping after a timeout; retry once it exits"
            )
        from services import engine_removal

        if engine_removal.is_removing(self.id):
            raise RuntimeError(f"{self.id} is being deleted; install it again to use it")
        from services.sidecar_revisions import current
        revision = current(self.id)
        if self._proc is not None and self._proc.poll() is None:
            if self._sidecar_revision == revision and getattr(self, "_replace_proc", None) is not self._proc:
                return  # already up with the selected installation
            self.shutdown()  # caller holds the request lock; no operation is interrupted
        # Capture before resolving/spawning: a concurrent promotion must cause
        # this process to be replaced on the next request, not lost in a race.
        self._sidecar_revision = revision
        self._replace_proc = None

        # Make room on the GPU before the weights load (#4672). Sidecars that
        # load at startup do it before the ready frame; lazy ones load on their
        # first request, which _make_room_before_first_request covers.
        self._free_idle_gpu_models()

        # Env forwarding contract (Locked Decision D5):
        #   - Inherit the parent's full env via os.environ.copy().
        #   - The parent's env already carries HF_TOKEN (injected by the
        #     Phase 1 AUTH-04 launch sites that call
        #     ``token_resolver.resolve()``), HF_HOME, HF_ENDPOINT, and
        #     HF_HUB_CACHE.
        #   - PYTHONUNBUFFERED=1 keeps the sidecar's stdout from buffering
        #     past our length-prefix reads.
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        # Hub clients in sidecars read HF_ENDPOINT at import time. Forward the
        # current download choice only to this child; setting it in the parent
        # would turn an automatic selection into a manual override.
        from services import endpoint_race, hub_proxy
        from services.hf_auth import env_allows_token

        endpoint = endpoint_race.download_endpoint(gated=self.requires_hf_auth)
        if endpoint:
            env["HF_ENDPOINT"] = endpoint
        self._spawn_hub_proxied = hub_proxy.child_env(env)
        self._apply_engine_env(env)
        spawn_offline = (
            self.asks_hub_when_loading
            and not getattr(self, "_retry_with_hub", False)
            and "HF_HUB_OFFLINE" not in env
            and endpoint_race.hub_unreachable(env.get("HF_ENDPOINT"))
        )
        self._retry_with_hub = False
        if spawn_offline:
            logger.info("[%s] no internet: loading from the files on this computer", self.id)
            env["HF_HUB_OFFLINE"] = "1"
        if not env_allows_token(env):
            env.pop("HF_TOKEN", None)
            env.pop("YOUR_HF_TOKEN", None)
            env["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"

        kwargs: dict = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "env": env,
            "bufsize": 0,  # unbuffered binary pipes
        }
        # `venv_python()` resolves the engine's interpreter, and on a cold
        # first run that is not cheap: it spawns each candidate to import the
        # engine (bounded, but tens of seconds on a slow disk), and if none is
        # installed it can run the whole `uv venv` + `uv pip install`
        # bootstrap — minutes, by design.
        #
        # All of that happens on a GPU-pool worker, inside a generate request
        # whose execution budget is 300s by default. Nothing along the way
        # reported progress, so the budget expired mid-install and the job was
        # abandoned and blamed on the machine's compute (#1414). The sidecar's
        # own cold load already heartbeats for exactly this reason (#1367);
        # resolution is the step before it that never did.
        with _heartbeat_while_resolving(self.id):
            python_path = str(self.venv_python())
        script_path = str(self.sidecar_script())
        # #1172 class: validate the interpreter before exec so a broken /
        # half-installed engine venv (0-byte or truncated python, dangling
        # symlink) surfaces as a typed, actionable error instead of an
        # OSError "[Errno 8] Exec format error" at spawn time.
        from services.binary_preflight import InvalidBinaryError, validate_executable
        _venv_hint = (
            f"the '{self.id}' engine's private environment is broken — "
            f"reinstall the engine from Model Catalogue"
        )
        validate_executable(python_path, hint=_venv_hint)
        # Basenames only — absolute paths embed the user's home directory,
        # and these lines flow into the UI log viewer / pasted bug reports.
        logger.info(
            "[%s] spawning sidecar: %s %s",
            self.id, Path(python_path).name, Path(script_path).name,
        )
        try:
            self._proc = spawn_owned(sidecar_command(python_path, script_path), **kwargs)
            self._spawn_hf_endpoint = env.get("HF_ENDPOINT") or endpoint_race.CANONICAL_ENDPOINT
            self._offline_proc = self._proc if spawn_offline else None
            self._offline_spoke = False
        except OSError as exc:
            raise InvalidBinaryError(
                python_path,
                f"the OS refused to execute it ({_os_exec_refusal(exc)})",
                _venv_hint,
            ) from exc

        # Drain stderr in a background thread so the sidecar can't block on
        # a full pipe. Lines flow into the root logger; AUTH-05's
        # HFTokenRedactor (already installed in Phase 1) strips token bytes.
        # See T-02-03.
        # A fresh buffer per process, owned by its drain thread: a previous
        # process's drain that is still finishing writes to its own buffer,
        # never into the one this start-up failure will quote.
        self._stderr_tail = collections.deque(maxlen=_STDERR_TAIL_LINES)
        # A new process never saw the old one's requests.
        self._spoken_text = SpokenText()
        self._stderr_thread = threading.Thread(
            target=self._drain_stderr, daemon=True,
            args=(self._proc, self._stderr_tail, self._spoken_text),
            name=f"{self.id}-stderr-drain",
        )
        self._stderr_thread.start()

        # Block on the ready handshake. A sidecar that fails to emit ready
        # within SPAWN_READY_TIMEOUT_S is killed and the failure is raised.
        try:
            frame = self._recv_with_timeout(self.spawn_ready_timeout_s)
        except Exception:
            self._force_kill()
            raise
        if not frame or frame.get("op") != "ready":
            # Read the cause before the kill: afterwards every child has
            # an exit code, and it is ours.
            reason = self._ready_failure_reason(frame)
            self._force_kill()
            raise RuntimeError(f"{self.id} sidecar did not signal ready: {reason}")
        logger.info("[%s] sidecar ready", self.id)
        self._touch()
        _ensure_reaper_running()

    def _ready_failure_reason(self, frame: Optional[dict]) -> str:
        """Say which of the three handshake failures happened (#2026).

        ``_recv`` returns None on EOF, and a watchdog kill closes stdout just
        like a sidecar that crashed on its own, so the frame alone reads
        ``None`` for both. The deadline flag, the child's exit code and its
        last stderr lines tell them apart.
        """
        from core.scrub import scrub_text

        if frame:
            op = frame.get("op")
            if op == "error":
                message = scrub_text(str(frame.get("message") or ""))[:_STDERR_TAIL_CHARS]
                reason = f"it reported an error instead: {message}"
            else:
                reason = f"it sent op={op!r} instead of 'ready' (a protocol mismatch)"
        elif self._last_recv_timed_out:
            reason = (
                f"no ready frame within {self.spawn_ready_timeout_s:g}s, so it was stopped"
            )
        else:
            code = self._exit_code()
            reason = (
                f"it exited with code {code} before signalling ready"
                if code is not None
                else "it closed its output before signalling ready"
            )
        tail = self._stderr_tail_text()
        return f"{reason}. Last stderr: {tail}" if tail else f"{reason} (no stderr output)"

    def _effective_recv_timeout_s(self, text: str) -> float:
        """How long generate() lets this sidecar stay silent for ``text``.

        Engines that declare ``recv_timeout_s`` themselves (on any subclass
        between the concrete class and ``SubprocessBackend``) are trusted as
        is, even when the figure is lower than the shared budget. For the rest
        the answer is the flat default, raised to the length-scaled budget from
        model_manager when that is bigger. The scaled figure is only a hint, so
        any problem computing it leaves the flat default in force.
        """
        flat = self.recv_timeout_s
        declared_by_engine = any(
            "recv_timeout_s" in vars(klass)
            for klass in type(self).__mro__[: type(self).__mro__.index(SubprocessBackend)]
        )
        if declared_by_engine:
            return flat
        try:
            from services.model_manager import generate_timeout_s

            scaled = float(
                generate_timeout_s(text, engine=self, _include_sidecar_grace=False)
            )
        except Exception:
            return flat
        return flat if not math.isfinite(scaled) else max(flat, scaled)

    def _generate_failure_reason(self, elapsed_s: float, deadline_s: float) -> str:
        """Error text for a sidecar that vanished while generate() waited on it."""
        if self._last_recv_timed_out:
            head = (
                f"The {self.id} sidecar sent nothing for {deadline_s:g}s "
                f"(request age {elapsed_s:.0f}s), so VoiceStudio stopped it. "
                f"This engine may simply need longer on this hardware: retry, "
                f"or give it a larger receive timeout (see Troubleshooting)"
            )
        else:
            head = f"{self.id} sidecar closed pipe mid-generate"
            code = self._exit_code()
            if code is not None:
                meaning = _EXIT_MEANINGS.get(code)
                head += f" (exit code {code}{f': {meaning}' if meaning else ''})"
        stderr_tail = self._stderr_tail_text()
        if stderr_tail:
            head += f". Last stderr: {stderr_tail}"
        return head

    def _exit_code(self) -> Optional[int]:
        """How the sidecar ended, or None while it is still closing down."""
        proc = self._proc
        if proc is None:
            return None
        try:
            return proc.wait(timeout=2)
        except Exception:
            return proc.poll()

    def _stderr_tail_text(self) -> str:
        """The sidecar's last stderr lines, scrubbed for a user-visible error."""
        from core.scrub import scrub_text

        thread = self._stderr_thread
        if thread is not None and thread.is_alive():
            # The child is gone or going; let the drain catch its last lines.
            thread.join(timeout=1.0)
        lines = list(getattr(self, "_stderr_tail", ()))
        if not lines:
            return ""
        text = scrub_text(" | ".join(lines))
        if len(text) > _STDERR_TAIL_CHARS:
            text = "…" + text[-_STDERR_TAIL_CHARS:]
        return text

    def shutdown(self) -> None:
        """Idempotent. Sends {op:shutdown}; falls back to terminate/kill."""
        proc = self._proc
        if proc is None:
            self._retry_timeout_cleanup()
            return
        try:
            try:
                # Best effort — sidecar may already be dead.
                self._send({"op": "shutdown"})
            except Exception:
                pass
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                logger.warning(
                    "[%s] sidecar did not exit on shutdown frame; terminating",
                    self.id,
                )
                try:
                    proc.terminate()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    logger.warning(
                        "[%s] sidecar did not exit on SIGTERM; killing",
                        self.id,
                    )
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    try:
                        proc.wait(timeout=2)
                    except Exception:
                        pass
        finally:
            self._proc = None
            self._retry_timeout_cleanup()

    def _force_kill(self) -> None:
        """Internal: kill a sidecar that never reached the ready state."""
        proc = self._proc
        if proc is None:
            return
        try:
            proc.kill()
            try:
                proc.wait(timeout=2)
            except Exception:
                pass
        except Exception:
            pass
        finally:
            self._proc = None

    # ── health check + generate ────────────────────────────────────────────

    def health_check(self) -> tuple[bool, str]:
        """Send ping, expect pong. Spawns the sidecar if needed.

        Returns (True, "pong") on success, (False, "<exc>") on any failure.
        Never raises — health checks are called from places (engine picker,
        Compat Matrix UI) that must keep working even when an engine is sick.
        """
        try:
            with self._lock:
                self._spawn()
                self._send({"op": "ping"})
                reply = self._recv_with_timeout(RECV_TIMEOUT_S)
            if reply and reply.get("op") == "pong":
                # Sidecars may self-report their GPU memory (MM2-08) — the parent
                # can't measure a child's VRAM. Stash the last-known figure so
                # list_live_sidecars() can surface a real number instead of 0.
                if "vram_mb" in reply:
                    try:
                        self._vram_mb = float(reply["vram_mb"] or 0)
                    except (TypeError, ValueError):
                        pass
                return True, "pong"
            result = (False, f"unexpected reply: {reply!r}")
        except Exception as exc:
            result = (False, f"{type(exc).__name__}: {exc}")
        self._log_health_failure(result[1])
        return result

    def _log_health_failure(self, message: str) -> None:
        """Keep the reason in the local log. The HTTP route withholds engine
        text from its response and log line, so without this a failed probe
        could not be told apart from a missing install (#2837)."""
        from core.scrub import scrub_text

        logger.warning(
            "[%s] health check failed: %s", self.id, scrub_text(str(message))[:_STDERR_TAIL_CHARS]
        )

    def generate(self, text: str, **kw) -> torch.Tensor:
        """Synthesize one utterance through the sidecar.

        Returns a tensor of shape (1, n_samples) at the sidecar-reported
        sample rate. Negotiates float32 with capable sidecars and accepts
        legacy int16 frames from existing installations.
        """
        language = self._check_language(kw.get("language"))
        msg = {"op": "synthesize", "text": text}
        # Filter kwargs to JSON-safe primitives. Tensor / Path / etc.
        # don't survive json.dumps and are silently dropped — the
        # sidecar can't use them anyway.
        for k, v in kw.items():
            if _is_jsonable(v):
                msg[k] = v
        if language is not None:
            # A finite engine gets the code it declared, not the picker
            # name: sidecars parse codes, and "Standard Arabic" or
            # "Chinese" would otherwise reach them as an unknown token
            # (#3816). Open-ended engines keep the caller's value.
            msg["language"] = language
        if isinstance(msg.get("ref_audio"), str):
            # Engine venvs may read only plain PCM WAV (#3688); decode here and
            # hold the copy until the sidecar has answered.
            from core.voice_leases import VoiceFileLease
            from services.reference_wav import sidecar_reference_wav

            with VoiceFileLease() as lease:
                msg["ref_audio"] = sidecar_reference_wav(msg["ref_audio"], lease=lease)
                return self._exchange(msg, deadline_text=text)
        return self._exchange(msg, deadline_text=text)

    def _retry_changed_download_endpoint(self, proc, reply: dict) -> bool:
        """Retire a child pinned to a failed automatic endpoint. Caller holds _lock."""
        from core.failure import is_hf_connectivity_error
        from services import endpoint_race, hub_proxy

        previous = getattr(self, "_spawn_hf_endpoint", None)
        proxied = getattr(self, "_spawn_hub_proxied", False)
        reason = str(reply.get("message") or "") + "\n" + str(reply.get("traceback") or "")
        if not previous or not is_hf_connectivity_error(reason) or endpoint_race.mode() != "auto":
            return False
        # No repository is exposed by the sidecar protocol; use one stable
        # guard per engine so repeated failed calls cannot keep re-racing.
        # Its result compares global endpoints, not the child's endpoint:
        # another caller may already have selected a working route while
        # this child still uses the failed one. Compare the actual child below.
        endpoint_race.reselect_after_failure(f"sidecar:{self.id}", reason)
        current = endpoint_race.download_endpoint(gated=self.requires_hf_auth) or endpoint_race.CANONICAL_ENDPOINT
        if current.rstrip("/") == previous.rstrip("/") and hub_proxy.in_use() == proxied:
            return False
        self._reap_unusable_process(proc)
        return True

    def first_use_models(self) -> list[tuple[str, str]]:
        """(repository, revision) of the models this engine downloads by itself on
        first use; none when the user chose another model."""
        return []

    def _retry_with_modelscope_files(self, proc, reply: dict) -> bool:
        """Get the engine's own models from ModelScope when it could not reach
        Hugging Face. Caller holds _lock."""
        from core.failure import is_disk_full_error, is_hf_connectivity_error
        from core.scrub import scrub_text
        from services import modelscope_source
        from services.inference_cancellation import current_cancellation, raise_if_cancelled
        from services.model_manager import report_model_load_activity, running_on_gpu_pool

        reason = f"{reply.get('message') or ''}\n{reply.get('traceback') or ''}"
        if not is_hf_connectivity_error(reason):
            return False
        # The download keeps the request alive, as the engine's own one would.
        beat = report_model_load_activity if running_on_gpu_pool() else (lambda: None)
        scope = current_cancellation()
        cancelled = scope.cancelled.is_set if scope else (lambda: False)
        try:
            if not modelscope_source.fill_missing(self.first_use_models(), beat, cancelled):
                return False
        except Exception as exc:  # noqa: BLE001 -- the engine's own error is reported
            raise_if_cancelled()
            if is_disk_full_error(exc):
                raise  # the thing to act on
            logger.warning("[%s] ModelScope could not deliver the model: %s", self.id, scrub_text(str(exc)))
            return False
        raise_if_cancelled()
        self._reap_unusable_process(proc)
        return True

    @contextlib.contextmanager
    def _hub_retry_scope(self):
        """An abandoned retry must not decide how a later start behaves."""
        try:
            yield
        finally:
            self._retry_with_hub = False

    def _retry_without_offline_mode(self, proc, reply: dict) -> bool:
        """Retire a child we started in offline mode after it failed.

        It may lack a file, or the internet may be back; the replacement asks the
        hub as usual and reports its own error. A child that has spoken is kept
        unless a file is missing (a model for another language), so a bad request
        does not cost a reload. Caller holds _lock.
        """
        from core.failure import is_hf_connectivity_error

        if proc is None or getattr(self, "_offline_proc", None) is not proc:
            return False
        reason = f"{reply.get('message') or ''}\n{reply.get('traceback') or ''}"
        if getattr(self, "_offline_spoke", False) and not (
                is_hf_connectivity_error(reason)
                or any(sign in reason.lower() for sign in _HF_OFFLINE_SIGNS)):
            return False
        self._reap_unusable_process(proc)
        self._offline_proc = None
        self._retry_with_hub = True
        return True

    def _free_idle_gpu_models(self) -> None:
        try:
            from services.model_manager import free_idle_gpu_models_for

            free_idle_gpu_models_for(self.id, keep=self)
        except Exception as exc:  # noqa: BLE001 -- never blocks the cold start
            logger.warning("[%s] idle-model eviction skipped: %s", self.id, exc)

    def _make_room_before_first_request(self, proc) -> None:
        """Evict idle in-process models before a process's first request.

        Most sidecars load their weights lazily on the first request, so a
        model loaded in this process between the spawn (a health check, say)
        and that request would otherwise still hold the GPU. Caller holds
        self._lock.
        """
        if proc is None or getattr(self, "_room_made_for", None) is proc:
            return
        self._room_made_for = proc
        self._free_idle_gpu_models()

    def _turn(self):
        """This engine's turn-taking: one request talks to the child at a time."""
        return self._lock

    def _exchange(self, msg: dict, *, deadline_text: str) -> torch.Tensor:
        """One request/audio-reply round trip with the sidecar.

        Shared by :meth:`generate` and other audio-producing ops (voice
        conversion, #3421): same pool slot, watchdog, progress handling and
        audio decoding.
        """
        # On-pool callers (every HTTP/dub/batch generate, dispatched via
        # run_on_gpu_pool_guarded) already own a pool slot; re-acquiring would
        # self-deadlock on a 1-worker (MPS) pool, so skip it. Off-pool callers
        # (the deep-synth diagnostic probe in diagnose.py; the Settings
        # self-test rejects subprocess-isolated engines with a 400) hold a real
        # slot for the whole synthesis via _occupy so they serialize against
        # pool jobs instead of over-subscribing the GPU.
        from services.model_manager import running_on_gpu_pool
        _held = None
        # Bound before the branch: only the off-pool path assigns a real
        # future, and `_held is not None` already implies that — but CodeQL
        # (py/uninitialized-local-variable) reads the two as independent, and
        # so would anyone adding a third exit path later.
        slot_future = None
        if not running_on_gpu_pool():
            # Lazy-import the GPU pool so importing this module doesn't pull in
            # the entire model_manager + torch ecosystem at registry-listing time.
            from services.model_manager import _get_gpu_pool
            pool = _get_gpu_pool()
            _held = threading.Event()
            _acquired = threading.Event()

            def _occupy():
                _acquired.set()
                _held.wait()

            slot_future = pool.submit(_occupy)

        try:
            if _held is not None and not _acquired.wait(timeout=10):
                if slot_future is not None:
                    slot_future.cancel()
                raise TimeoutError("timed out waiting for a free GPU worker")
            with self._turn(), self._hub_retry_scope():
                offline_retried = endpoint_retried = modelscope_retried = False
                while True:
                    self._validate_generate_authorization()
                    self._spawn()
                    # getattr keeps lightweight protocol-loop test doubles valid;
                    # real instances always initialise _proc in __init__.
                    proc = getattr(self, "_proc", None)
                    self._make_room_before_first_request(proc)
                    if getattr(self, "supports_float_transport", False):
                        msg["audio_format"] = "f32le"
                    deadline_s = self._effective_recv_timeout_s(deadline_text)
                    started_at = time.monotonic()
                    try:
                        self._send(msg)
                        reply = self._recv_with_timeout(deadline_s)
                    except (RuntimeError, OSError):
                        # A broken stream cannot be reused; reap before the lock is
                        # released so an immediate retry cannot race poll().
                        self._reap_unusable_process(proc)
                        raise
                    # A cold sidecar may emit non-terminal {"op": "progress"} frames
                    # (during a model load, etc.) before the terminal audio frame.
                    # Each recv re-arms the watchdog, so a long-but-active load
                    # survives while a silent wedge is still killed at the deadline.
                    #
                    # Each frame is also reported to the GPU pool's execution clock
                    # (#1367): the sidecar heartbeats every ~5s precisely to prove a
                    # cold download is healthy, and without this the outer 300s
                    # generate budget expired mid-download and blamed the hardware.
                    while reply is not None and reply.get("op") == "progress":
                        try:
                            from services.model_manager import (
                                report_model_load_activity, running_on_gpu_pool,
                            )
                            # Pool jobs only: an off-pool caller (the diagnostic
                            # probe) never runs _job(), so its thread ident would
                            # never be cleared — and a pool worker later reusing
                            # that ident would inherit up to a grace period of
                            # unearned extension (CodeRabbit on #1379).
                            #
                            # Only COLD-LOAD frames are load evidence. A sidecar may
                            # also heartbeat while it generates (so a slow CPU render
                            # is not mistaken for a hang by the recv watchdog), but a
                            # timer thread proves nothing about synthesis progress:
                            # crediting it would let a stalled native generate hold
                            # its GPU worker past the execution budget (#2435).
                            if running_on_gpu_pool() and reply.get("stage") not in _UNCREDITED_PROGRESS_STAGES:
                                report_model_load_activity()
                        except Exception:
                            pass  # the heartbeat is best-effort; never fail a synth over it
                        try:
                            reply = self._recv_with_timeout(deadline_s)
                        except (RuntimeError, OSError):
                            self._reap_unusable_process(proc)
                            raise
                    if not reply:
                        reason = self._generate_failure_reason(
                            time.monotonic() - started_at, deadline_s
                        )
                        self._reap_unusable_process(proc)
                        raise RuntimeError(reason)
                    # Each remedy once: the internet may be back, but only by a mirror.
                    if reply.get("op") == "error" and not offline_retried \
                            and self._retry_without_offline_mode(proc, reply):
                        offline_retried = True
                        continue
                    if reply.get("op") == "error" and not endpoint_retried \
                            and self._retry_changed_download_endpoint(proc, reply):
                        endpoint_retried = True
                        # Not back to the offline mode that has already failed.
                        self._retry_with_hub = offline_retried
                        continue
                    if reply.get("op") == "error" and not modelscope_retried \
                            and self._retry_with_modelscope_files(proc, reply):
                        modelscope_retried = True
                        continue
                    break
                if reply.get("replace_process"):
                    # Under the lock: the passage is over, and _spawn() swaps the
                    # process before the next one (#5120).
                    logger.info("[%s] sidecar asked to be replaced before the next request: %s",
                                self.id, reply["replace_process"])
                    self._replace_proc = proc
                if reply.get("op") == "audio":
                    self._offline_spoke = True
                    # Under the lock, so replies record their proof in order.
                    self.last_model_proof = (proc, reply.get("model_proof"))
            if reply.get("op") == "error":
                from core.scrub import scrub_text

                stage = scrub_text(str(reply.get("stage") or "unknown"))
                message = scrub_text(str(reply.get("message") or "unknown sidecar error"))
                traceback_text = scrub_text(str(reply.get("traceback") or "")).strip()
                logger.error(
                    "[%s] sidecar %s error: %s%s",
                    self.id,
                    stage,
                    message,
                    f"\n{traceback_text[:20_000]}" if traceback_text else "",
                )
                raise RuntimeError(
                    f"{self.id} sidecar {stage} error: {message}"
                )
            if reply.get("op") != "audio":
                raise RuntimeError(
                    f"{self.id} sidecar returned unexpected op: {reply.get('op')!r}"
                )
            pcm_b64 = reply.get("audio_pcm_b64", "")
            pcm = base64.b64decode(pcm_b64)
            audio_format = reply.get("audio_format", "s16le")
            if audio_format == "f32le":
                arr = np.frombuffer(pcm, dtype="<f4")
            elif audio_format == "s16le":
                arr = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
            else:
                raise RuntimeError(f"Unsupported sidecar audio format: {audio_format!r}")
            if not np.isfinite(arr).all():
                raise RuntimeError("Sidecar returned non-finite audio samples")
            tensor = torch.from_numpy(arr.copy()).unsqueeze(0)
            return tensor
        finally:
            # Release the held GPU-pool worker (off-pool path only). _occupy
            # blocks the worker until this fires, so the slot is held for the
            # whole synthesis even though this thread isn't the pool worker.
            if _held is not None:
                _held.set()

    # ── wire protocol ──────────────────────────────────────────────────────

    def _send(self, msg: dict) -> None:
        """Length-prefixed JSON over the sidecar's stdin. Caller holds lock."""
        if self._proc is None or self._proc.stdin is None:
            raise RuntimeError(f"{self.id} sidecar not running")
        body = json.dumps(msg, separators=(",", ":")).encode("utf-8")
        if len(body) > MAX_FRAME_BYTES:
            raise IOError(f"outbound frame too large: {len(body)}")
        # Before the engine can print anything about it.
        self._spoken_text.remember(msg)
        try:
            self._proc.stdin.write(struct.pack("!I", len(body)))
            self._proc.stdin.write(body)
            self._proc.stdin.flush()  # Pitfall 2 — mandatory flush
        except (BrokenPipeError, OSError) as exc:
            raise RuntimeError(
                f"{self.id} sidecar pipe closed: {exc}"
            ) from exc

    def _recv(self) -> Optional[dict]:
        """Read one frame from the sidecar's stdout. Returns None on EOF.

        Op allowlist is enforced here: unknown ops are logged and dropped,
        and we tail-recurse to read the next frame. See T-02-04.
        """
        if self._proc is None or self._proc.stdout is None:
            return None
        stdout = self._proc.stdout
        header = _read_exact(stdout, 4)
        if header is None:
            return None
        (n,) = struct.unpack("!I", header)
        # Float samples occupy twice the PCM16 payload. Keep the previous
        # maximum audio duration while retaining a bounded allocation guard.
        response_limit = MAX_FRAME_BYTES * (2 if getattr(self, "supports_float_transport", False) else 1)
        if n > response_limit:
            # T-02-01 — refuse to allocate before the body even arrives.
            raise IOError(f"frame too large: {n}")
        body = _read_exact(stdout, n)
        if body is None or len(body) != n:
            raise IOError("short read")
        try:
            msg = json.loads(body.decode("utf-8"))
        except Exception as exc:
            raise IOError(f"malformed sidecar frame: {exc}") from exc
        op = msg.get("op") if isinstance(msg, dict) else None
        if op not in PARENT_INBOUND_OPS:
            # T-02-04 — refuse to act on unknown ops. Log and read the
            # next frame so we don't desync.
            logger.warning(
                "[%s] dropped sidecar frame with disallowed op=%r",
                self.id, op,
            )
            return self._recv()
        return msg

    def _recv_with_timeout(self, timeout_s: float) -> Optional[dict]:
        """Read one frame, finishing timeout cleanup before the caller can retry.

        A watchdog closes the pipe on timeout; Windows cannot select on pipes.
        EOF alone does not prove the owned process/supervisor has exited.
        """
        # On Unix we could use selectors; on Windows the pipe is not
        # selectable. Use a watchdog thread that kills the sidecar on
        # timeout — that triggers EOF on stdout, so _recv returns None
        # and the caller raises.
        proc = self._proc
        fired = threading.Event()

        def _on_timeout() -> None:
            fired.set()
            self._timeout_kill(proc)

        from services.inference_cancellation import current_cancellation
        cancellation = current_cancellation()
        stop_watchdog = threading.Event()

        def _watch() -> None:
            deadline = time.monotonic() + timeout_s
            while not stop_watchdog.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0 or (cancellation and cancellation.cancelled.is_set()):
                    _on_timeout()  # captured process only; never a later retry
                    return
                stop_watchdog.wait(min(remaining, 0.05))

        if cancellation is None:
            watchdog = threading.Timer(timeout_s, _on_timeout)
            watchdog.daemon = True
        else:
            watchdog = threading.Thread(target=_watch, daemon=True)
        watchdog.start()
        try:
            return self._recv()
        finally:
            stop_watchdog.set()
            if cancellation is None:
                watchdog.cancel()
            # cancel() cannot stop an already-running callback. Finish its
            # bounded reap before another receive or generation starts.
            watchdog.join()
            # EOF reads the same after a deadline kill and after a crash;
            # this is what tells the two apart (#2026).
            self._last_recv_timed_out = fired.is_set()
            self._touch()  # any reply (or attempt) counts as recent activity

    def _timeout_kill(self, proc: Optional[subprocess.Popen]) -> None:
        """Kill only the child this receive captured, then reap its owner."""
        if proc is None:
            return
        logger.error("[%s] sidecar exceeded recv timeout; killing", self.id)
        try:
            proc.kill()
        except Exception:
            # A raced exit can make kill fail, but its owner still needs reaping.
            pass
        try:
            proc.wait(timeout=2)
        except Exception:
            # Do not discard a possibly live owner, or replace a newer _proc.
            with self._timeout_quarantine_lock:
                if not any(item is proc for item in self._timeout_quarantine):
                    self._timeout_quarantine.append(proc)
        else:
            with self._timeout_quarantine_lock:
                self._timeout_quarantine = [
                    item for item in self._timeout_quarantine if item is not proc
                ]

    def _reap_unusable_process(self, proc: Optional[subprocess.Popen]) -> None:
        """Synchronously retire a sidecar whose protocol pipe is unusable."""
        if proc is None:
            return
        try:
            proc.wait(timeout=0.25)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.wait(timeout=2)
            except Exception:
                with self._timeout_quarantine_lock:
                    if not any(item is proc for item in self._timeout_quarantine):
                        self._timeout_quarantine.append(proc)
                return
        with self._timeout_quarantine_lock:
            self._timeout_quarantine = [
                item for item in self._timeout_quarantine if item is not proc
            ]

    def _retry_timeout_cleanup(self) -> bool:
        """Retry bounded cleanup, retaining every owner that could still be live."""
        with self._timeout_quarantine_lock:
            pending = tuple(self._timeout_quarantine)
        for proc in pending:
            self._timeout_kill(proc)
        with self._timeout_quarantine_lock:
            return not self._timeout_quarantine

    # ── stderr drain ───────────────────────────────────────────────────────

    def _drain_stderr(
        self,
        proc: Optional[subprocess.Popen] = None,
        tail: Optional[collections.deque] = None,
        spoken: Optional[SpokenText] = None,
    ) -> None:
        """Pump sidecar stderr lines into the parent logger.

        Scrub home paths, secrets and the user's own text before either logging
        or buffering, then prefix each line with `[<engine_id>]`.
        """
        from core.scrub import scrub_text
        # Bound at spawn: a drain thread that starts late must still read
        # its own process, never a replacement published since (#2026).
        if proc is None:
            proc = self._proc
        if spoken is None:
            spoken = self._spoken_text
        if proc is None or proc.stderr is None:
            return
        try:
            for raw in iter(proc.stderr.readline, b""):
                try:
                    line = raw.decode("utf-8", errors="replace").rstrip()
                except Exception:
                    line = repr(raw)
                # Compare before scrubbing, which rewrites paths inside the text.
                line = scrub_text(spoken.hide(line))
                if line:
                    logger.info("[%s] %s", self.id, line)
                    if tail is not None:
                        tail.append(line)
        except Exception as exc:
            logger.debug("[%s] stderr drain ended: %s", self.id, scrub_text(str(exc)))


# ── helpers ────────────────────────────────────────────────────────────────


def _read_exact(stream, n: int) -> Optional[bytes]:
    """Read exactly n bytes from a BufferedReader, or return None on EOF.

    BufferedReader.read(n) is allowed to return fewer than n bytes when
    the underlying file descriptor is a pipe — we loop until we have
    all of them or EOF.
    """
    out = bytearray()
    while len(out) < n:
        chunk = stream.read(n - len(out))
        if not chunk:
            if not out:
                return None
            return bytes(out)
        out.extend(chunk)
    return bytes(out)


def _is_jsonable(v) -> bool:
    """Quick filter for kwargs that survive json.dumps. Lists/dicts are
    accepted only if their contents are themselves jsonable."""
    if v is None or isinstance(v, (bool, int, float, str)):
        return True
    if isinstance(v, (list, tuple)):
        return all(_is_jsonable(x) for x in v)
    if isinstance(v, dict):
        return all(isinstance(k, str) and _is_jsonable(x) for k, x in v.items())
    return False


__all__ = [
    "SubprocessBackend",
    "MAX_FRAME_BYTES",
    "PARENT_INBOUND_OPS",
    "SIDECAR_INBOUND_OPS",
    "SIDECAR_IDLE_TIMEOUT_S",
    "reap_idle_sidecars",
    "exclusive_engine",
    "list_live_sidecars",
    "unload_sidecar",
    "unload_all_sidecars",
]
