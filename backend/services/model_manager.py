import asyncio
import contextlib
import logging
import math
import os
import queue
import re
import sys
import threading
import time
from concurrent.futures import Executor, Future, ThreadPoolExecutor

from utils.containment import contain_system_exit

# ── Lazy imports ─────────────────────────────────────────────────────
# torch and VoiceStudio are heavy (~2-3s import on Apple Silicon).
# Deferring them until first use cuts cold start from ~4s to ~1.5s,
# so health/status endpoints respond immediately on boot.

_torch = None
_OmniVoice = None


def _lazy_torch():
    global _torch
    if _torch is None:
        import torch as _t
        _torch = _t
    return _torch


def _missing_module_is_omnivoice(exc: ModuleNotFoundError) -> bool:
    """True when *exc* says the ``omnivoice`` package itself is not importable.

    ``ModuleNotFoundError`` is raised for two very different situations along
    this import, and only one of them is fixable by putting the source tree on
    ``sys.path`` (#1415):

    * ``omnivoice`` (or a submodule of it) is genuinely absent — a missing or
      broken editable install, which the #564 fallback repairs; ``exc.name``
      names the omnivoice package.
    * something ``omnivoice`` imports is absent or broken — a torch /
      torchaudio / torchvision mismatch, or transformers' lazy module refusing
      an attribute whose backing import failed
      ("Could not import module 'AutoFeatureExtractor'", which carries no
      ``name`` at all). Nothing about ``sys.path`` is wrong here.

    Treating the second as the first re-imported from the same broken
    environment, failed identically, and logged that the editable install was
    missing — a confident diagnosis of the wrong component.

    ``exc.name`` is the authority, and its absence is decisive rather than
    unknown: the stdlib always sets it, so a ModuleNotFoundError without one
    was raised by hand — which is exactly what transformers' lazy module does.
    """
    name = getattr(exc, "name", None)
    if not name:
        return False
    return name == "omnivoice" or name.startswith("omnivoice.")


def _lazy_omnivoice():
    global _OmniVoice
    if _OmniVoice is None:
        from core.windows_rocm.pipelines import prepare_audio_imports

        prepare_audio_imports()
        try:
            # The class is OmniVoice — a library identifier, not product
            # branding. The VoiceStudio rename must not touch it (checkpoint
            # configs reference the class name via transformers architectures).
            from omnivoice.models.omnivoice import OmniVoice as _OV
        except ModuleNotFoundError as exc:
            if not _missing_module_is_omnivoice(exc):
                # Something in omnivoice's OWN import chain is missing — not
                # omnivoice itself (#1415). transformers' lazy module raises
                # ModuleNotFoundError for any attribute whose backing import
                # failed ("Could not import module 'AutoFeatureExtractor'"),
                # and a missing torchaudio/torchvision raises it by name. The
                # source-tree fallback below cannot fix any of those: it
                # re-imports from the same broken environment and fails
                # identically, having logged that the *editable install* is
                # broken — which sent the reporter, and us, after the wrong
                # thing. Let it through with its own cause intact; classify()
                # already names it TRANSFORMERS_IMPORT and hints at the real
                # remedy.
                raise
            # The venv's editable install is missing/broken (#564). main.py wires
            # the source fallback at startup, but resolve it here too so the
            # model-load path self-heals and logs the paths it searched.
            from core.omnivoice_path import ensure_omnivoice_importable
            _backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            ensure_omnivoice_importable(_backend_dir, logger)
            from omnivoice.models.omnivoice import OmniVoice as _OV
        _OmniVoice = _OV
    return _OmniVoice


from core.config import IDLE_TIMEOUT_SECONDS, CPU_POOL_WORKERS
from services import hub_kernels
from services import windows_load_retry
from core.generate_budget import (
    automatic_cpu_ceiling_s,
    cpu_auto_budget_s,
    length_bonus_s,
)

logger = logging.getLogger("omnivoice.model")

# Per-TTS-job VRAM headroom estimate. VoiceStudio's forward + autoregressive
# decode peaks around 1.6 GB, but the interactive clone path co-loads WhisperX
# large-v3 ASR (~3 GB) to transcribe the reference, so a *concurrent* clone job
# is realistically ~5 GB. The old 2.5 GB budget over-committed: an 8 GB card
# (~7 GB free) got 2 workers, and two concurrent clone jobs blew past VRAM into
# a sticky CUDA "illegal memory access" that aborts the whole backend process —
# the wave of "Can't reach the local backend" crash reports on 8 GB GPUs
# (#567/#570/#571/#580/#582/#583/#584). Budgeting 5 GB serializes to 1 worker on
# ≤10 GB cards (no contention → no crash) while 16/24 GB cards still parallelize.
# Power users override with OMNIVOICE_GPU_WORKERS.
_GPU_VRAM_PER_JOB_GB = 5.0
_GPU_WORKER_CAP = 4

class WorkerStopIteration(RuntimeError):
    """A pool worker raised a bare ``StopIteration``.

    asyncio refuses to put ``StopIteration`` into a Future — ``_copy_future_
    state`` raises ``TypeError: StopIteration interacts badly with generators
    and cannot be raised into a Future`` *inside the event loop's callback*, so
    the ``run_in_executor`` future is never completed and the awaiting caller
    waits **forever**. Not a theoretical edge: verified on the bundled CPython
    3.11, and the failure has no error, no event and no timeout — a render just
    stops, which is indistinguishable to the user from a wedged app.

    Generator-driven engines reach it on ordinary bad input: VoxCPM's
    ``next_and_close`` is a bare ``next(gen)``, so a generator that ends without
    yielding (text the model normalises away to nothing, for instance) raises
    exactly this out of ``backend.generate`` (#1321 class).

    Translating it to a RuntimeError at the pool boundary — the one place every
    dispatch funnels through — turns a silent hang into a normal failure that
    the existing per-chapter / per-job error handling reports. Subclasses
    RuntimeError so every `except Exception` site upstream keeps working.
    """


def _guard_stopiteration(fn):
    """Wrap `fn` so a bare StopIteration can never escape into a Future."""
    def _guarded(*a, **kw):
        try:
            return fn(*a, **kw)
        except StopIteration as e:
            raise WorkerStopIteration(
                "the engine stopped without producing a result (StopIteration) — "
                "its generator ended before yielding anything, which usually means "
                "it could not handle this input"
            ) from e
    return _guarded


class _GuardedCpuPool(ThreadPoolExecutor):
    """CPU pool with the same StopIteration guard as the GPU pool."""

    def submit(self, fn, /, *args, **kwargs):
        return super().submit(_guard_stopiteration(fn), *args, **kwargs)


class _RvcPool(_GuardedCpuPool):
    """Never queue audio behind a busy engine, even after a caller times out."""

    def __init__(self):
        super().__init__(max_workers=1, thread_name_prefix="rvc")
        self._slot = threading.Lock()

    def submit(self, fn, /, *args, **kwargs):
        # Cancelling a queued Future leaves its closure (and all the samples)
        # in ThreadPoolExecutor's queue until the stalled worker returns.
        if not self._slot.acquire(blocking=False):
            raise GpuPoolBusyError("RVC is still processing another recording.")
        try:
            job = super().submit(fn, *args, **kwargs)
        except BaseException:
            self._slot.release()
            raise
        # Only the underlying worker's completion or a pre-start cancellation
        # frees the slot. Cancelling an asyncio waiter cannot release it.
        job.add_done_callback(lambda _: self._slot.release())
        return job


_gpu_pool_singleton: "_ResilientGpuPool | None" = None
_cpu_pool = _GuardedCpuPool(max_workers=CPU_POOL_WORKERS)
# One mutable CPU engine serves singing and dubbing. A stalled conversion
# must never occupy a worker needed for transcription in either shared pool.
_rvc_pool = _RvcPool()


def _workers_for_free_vram(free_gb: float) -> int:
    """GPU worker count for a given free-VRAM figure: free // per-job budget,
    floored at 1 and capped at _GPU_WORKER_CAP. Pure so the sizing policy is
    unit-tested without a GPU (the #567 crash hinged on this returning >1 on
    8 GB cards)."""
    return max(1, min(_GPU_WORKER_CAP, int(free_gb // _GPU_VRAM_PER_JOB_GB)))


def _pick_gpu_workers() -> int:
    """Pick a sensible GPU worker count from the runtime environment.

    Resolution order:
      1. OMNIVOICE_GPU_WORKERS env var (explicit user override, clamped 1..16).
      2. CUDA / ROCm: free VRAM // per-job budget, capped at 4.
      3. MPS / CPU / unknown: 1.

    Designed to fail safe — any exception → 1 worker, never propagated.
    """
    override = os.environ.get("OMNIVOICE_GPU_WORKERS")
    if override:
        try:
            n = int(override)
            return max(1, min(16, n))
        except ValueError:
            logger.warning("OMNIVOICE_GPU_WORKERS=%r is not an integer; ignoring", override)
    try:
        from core.device_caps import gpu_probe_skipped

        # CPU was chosen: one worker, sized without touching a GPU driver (#4006).
        if gpu_probe_skipped():
            return 1
        torch = _lazy_torch()
        if hasattr(torch, "cuda") and torch.cuda.is_available():
            free_bytes, _total = torch.cuda.mem_get_info()
            free_gb = free_bytes / (1024 ** 3)
            workers = _workers_for_free_vram(free_gb)
            logger.info(
                "GPU pool sized to %d worker(s) — %.1f GB free / %.1f GB per job (cap %d)",
                workers, free_gb, _GPU_VRAM_PER_JOB_GB, _GPU_WORKER_CAP,
            )
            return workers
        if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
            logger.info("GPU pool: MPS detected, using 1 worker (shared system memory)")
            return 1
    except Exception as e:
        logger.warning("GPU worker probe failed (%s); defaulting to 1", e)
    return 1


# thread_name_prefix for the GPU pool, centralised so the "am I on a gpu-pool
# worker?" predicates (running_on_gpu_pool below; SubprocessBackend.generate's
# on-pool skip) cannot drift from the pool's actual prefix. A drift would
# silently re-introduce the 1-worker self-deadlock this couples against.
_GPU_POOL_THREAD_PREFIX = "gpu-pool"


def _build_gpu_pool() -> ThreadPoolExecutor:
    workers = _pick_gpu_workers()
    return ThreadPoolExecutor(
        max_workers=workers, thread_name_prefix=_GPU_POOL_THREAD_PREFIX)


def running_on_gpu_pool() -> bool:
    """True iff the calling thread is a gpu-pool worker (already holds a slot).

    Routes that dispatch backend work via run_on_gpu_pool_guarded are already on
    a pool worker; re-acquiring a slot there would self-deadlock on a 1-worker
    pool (MPS). Used by SubprocessBackend.generate()'s on-pool skip and by
    _heal_tts_placement.
    """
    return threading.current_thread().name.startswith(_GPU_POOL_THREAD_PREFIX)


class _ResilientGpuPool(Executor):
    """A stable, self-healing wrapper around the GPU `ThreadPoolExecutor`.

    The crash this fixes (#589 #599): `_reset_gpu_pool()` shuts the pool down on
    a model-load timeout, but consumers that captured the executor *object* at
    import time (`from services.model_manager import _gpu_pool` at module level —
    generation, dub_generate, dub_core, dub_translate, openai_compat) kept
    submitting to the dead pool and got `RuntimeError: cannot schedule new
    futures after shutdown` on the next generate/dub/translate.

    Making `_gpu_pool` a single long-lived wrapper whose *inner* pool is swapped
    means those references never go stale: every `submit()` resolves the live
    pool, and a submit that races a shutdown rebuilds once and retries. Building
    the inner pool stays lazy so we still size workers after torch's device
    probe (the reason for the original `__getattr__` indirection).
    """

    def __init__(self):
        self._pool: "ThreadPoolExecutor | None" = None
        self._lock = threading.Lock()
        # ── Queue accounting (#1190/#1202) ───────────────────────────────
        # `queued` = submitted but not yet picked up by a worker; `running` =
        # executing right now. Admission control (check_gpu_admission) and the
        # Retry-After estimate both read these, so a scripted client learns the
        # pool is saturated at SUBMIT instead of after a 300s silent wait.
        self._stats_lock = threading.Lock()
        self._queued = 0
        self._running = 0
        self._avg_job_s = 0.0  # EMA of completed job wall time

    def _live_pool(self) -> ThreadPoolExecutor:
        pool = self._pool
        if pool is None:
            with self._lock:
                if self._pool is None:
                    self._pool = _build_gpu_pool()
                pool = self._pool
        return pool

    def _submit_live(self, fn, /, *args, **kwargs):
        try:
            return self._live_pool().submit(fn, *args, **kwargs)
        except RuntimeError as e:
            # "cannot schedule new futures after shutdown": the inner pool was
            # reset (or torn down) under us. Rebuild once and retry so a stale
            # caller self-heals instead of 500-ing. (Interpreter-shutdown races
            # re-raise on the retry — we don't loop.)
            if "shutdown" not in str(e).lower():
                raise
            with self._lock:
                self._pool = _build_gpu_pool()
                pool = self._pool
            return pool.submit(fn, *args, **kwargs)

    def submit(self, fn, /, *args, **kwargs):
        # Every dispatch (guarded or raw run_in_executor) funnels through here,
        # so wrapping the callable is the one place that sees queue→run→done
        # for the whole pool.
        token = {"counted": False}
        from core import diagnostic_reports
        fn = diagnostic_reports.bind_callable(fn)

        def _tracked(*a, **kw):
            with self._stats_lock:
                token["counted"] = True
                self._queued -= 1
                self._running += 1
            t0 = time.monotonic()
            try:
                # A bare StopIteration here would never reach the caller — it
                # hangs the awaiting future instead (see WorkerStopIteration).
                return _guard_stopiteration(fn)(*a, **kw)
            finally:
                elapsed = time.monotonic() - t0
                with self._stats_lock:
                    self._running -= 1
                    self._avg_job_s = (
                        elapsed if self._avg_job_s <= 0
                        else 0.7 * self._avg_job_s + 0.3 * elapsed
                    )
                    idle = self._running == 0 and self._queued == 0
                if idle:
                    # Opt-in offload to RAM (#2618) arms its grace timer here:
                    # the one place that sees the pool drain, whichever route
                    # dispatched the last job. Never raises.
                    _note_gpu_pool_idle()

        with self._stats_lock:
            self._queued += 1
        try:
            fut = self._submit_live(_tracked, *args, **kwargs)
        except BaseException:
            with self._stats_lock:
                if not token["counted"]:
                    token["counted"] = True
                    self._queued -= 1
            raise

        def _drain(_f, token=token):
            # A job cancelled before a worker picked it up never runs _tracked;
            # release its queue slot here so the depth can't drift upward.
            with self._stats_lock:
                if not token["counted"]:
                    token["counted"] = True
                    self._queued -= 1

        fut.add_done_callback(_drain)
        return fut

    def stats(self) -> dict:
        """Live queue depth / worker occupancy — the input to admission control."""
        with self._stats_lock:
            queued, running, avg = self._queued, self._running, self._avg_job_s
        pool = self._pool
        workers = getattr(pool, "_max_workers", None) or 1
        return {"queued": queued, "running": running,
                "workers": workers, "avg_job_s": avg}

    def reset(self) -> None:
        """Abandon the current worker pool; the next submit builds a fresh one.

        Deliberately **not** ``cancel_futures=True`` (#1190/#1202): that killed
        innocent peers — a queued job belonging to a *different* request was
        cancelled because *this* request timed out, and surfaced to that caller
        as a bare ``CancelledError``. ``shutdown(wait=False)`` only refuses NEW
        submissions; work already in the old pool's queue still drains on the
        old pool's workers, so peers complete normally while new work goes to
        the fresh pool.

        Honesty about what this reclaims: **nothing**. Python cannot kill the
        thread wedged in the timed-out job — it keeps running (and keeps its
        VRAM) until it finishes on its own. Dropping the pool only stops NEW
        work from queueing behind it; it does not restore the device. That is
        why the timeout guidance no longer claims capacity was restored.
        """
        with self._lock:
            pool, self._pool = self._pool, None
        if pool is not None:
            try:
                pool.shutdown(wait=False)
            except Exception:
                pass

    def shutdown(self, wait=True, *, cancel_futures=False):
        with self._lock:
            pool, self._pool = self._pool, None
        if pool is not None:
            pool.shutdown(wait=wait, cancel_futures=cancel_futures)


def _get_gpu_pool() -> "_ResilientGpuPool":
    """Internal accessor for the GPU pool singleton. Same object as the
    module-level `_gpu_pool` attribute, but resolvable from inside this module
    (Python's module `__getattr__` only fires for lookups from *outside*).
    """
    global _gpu_pool_singleton
    if _gpu_pool_singleton is None:
        _gpu_pool_singleton = _ResilientGpuPool()
    return _gpu_pool_singleton


def __getattr__(name: str):
    """Lazy module attribute — initialises `_gpu_pool` on first access so we
    can probe the device after torch finishes its lazy import. Without this
    we'd be forced to commit to max_workers=1 at module import time, before
    knowing whether CUDA is even available.
    """
    if name == "_gpu_pool":
        return _get_gpu_pool()
    raise AttributeError(f"module 'services.model_manager' has no attribute {name!r}")


# ── GPU-job timeout guard (#730 class; residual #850/#802/#755 …) ─────
# A blocking GPU job that wedges on a Windows+CUDA hang keeps occupying its
# worker forever — run_in_executor can't cancel the thread. With a 1–2 worker
# pool that starves *every* other request, so the next user action surfaces as
# the misleading "Can't reach the local backend" even though the process is
# alive. ASR/dub/model-load already bound+reset on hang (run_transcribe_guarded,
# _reset_pool_on_wedge, _load_model_with_timeout); the TTS **generate** paths
# (generation.py, tts_stream.py) were the last unguarded dispatch — and the
# residual on-main reports all fail on generate:start (audio). This is the same
# guard generalised so every GPU dispatch shares one recovery path.
_GENERATE_TIMEOUT_EXPLICIT = "OMNIVOICE_GENERATE_TIMEOUT_S" in os.environ
GPU_JOB_TIMEOUT_S = float(os.environ.get("OMNIVOICE_GENERATE_TIMEOUT_S", "300.0"))
_CONFIGURED_GPU_JOB_TIMEOUT_S = GPU_JOB_TIMEOUT_S
# CPU synthesis is healthy but substantially slower than accelerated inference.
# Keep a separate, bounded floor so a short render on CPU is not abandoned at
# the GPU-oriented five-minute deadline (#1588).
#
# #1787 review fix: an explicit OMNIVOICE_CPU_GENERATE_TIMEOUT_S must ALWAYS
# govern CPU dispatches, even when OMNIVOICE_GENERATE_TIMEOUT_S is ALSO
# explicit. Before this flag existed, `universal_override` below treated any
# explicit GENERATE_TIMEOUT_S as authoritative for CPU too, so the Settings
# panel's "CPU budget" row could be saved and silently never apply whenever
# the "Accelerated" row was also set — the exact defect (a control that looks
# like it works and doesn't) issue #1787 exists to remove. Setting ONLY
# OMNIVOICE_GENERATE_TIMEOUT_S keeps its historical "universal" behavior
# unchanged (test_explicit_universal_generate_timeout_wins_on_cpu) — nobody
# who already relies on that single-var override loses it. The only case that
# changes is the previously-undocumented, previously-broken combination of
# setting BOTH: the more specific (CPU) value now wins for CPU jobs, matching
# what a user who filled in both Settings rows was told would happen.
_CPU_GENERATE_TIMEOUT_EXPLICIT = "OMNIVOICE_CPU_GENERATE_TIMEOUT_S" in os.environ
CPU_JOB_TIMEOUT_S = float(os.environ.get("OMNIVOICE_CPU_GENERATE_TIMEOUT_S", "600.0"))
_CONFIGURED_CPU_JOB_TIMEOUT_S = CPU_JOB_TIMEOUT_S

# Queue-wait budget — a SEPARATE, deliberately generous clock (#1190/#1202).
# The execution bound above must never be spent waiting in line: a job queued
# behind a busy 1-worker pool used to burn its whole 300s budget without
# executing a single instruction and then be told it was "too heavy for the
# available compute". Waiting long is normal on a 1-worker host (that is what
# serialization means); waiting *forever* is not, so the queue still has a
# bound — crossing it means saturation, which is a retryable 503, not a
# too-heavy job.
GPU_QUEUE_TIMEOUT_S = float(os.environ.get("OMNIVOICE_GPU_QUEUE_TIMEOUT_S", "1800.0"))

# ── model-load heartbeats (#1367) ────────────────────────────────────────────
# A first-use generate on a subprocess engine DOWNLOADS the model inside the
# job, and the sidecar proves the download is healthy by emitting a progress
# frame every ~5s. The execution clock above ignored that: a slow connection
# blew the 300s budget mid-download and the user was told their hardware was
# too slow, while the sidecar's own watchdog was happily fed. These three make
# the two clocks agree — a job is only "wedged" when it is SILENT.
#
# How long a heartbeat stays fresh. Sidecars emit every ~5s (_HEARTBEAT_S in
# each engine's main.py); 30s tolerates a stall between frames without keeping
# a genuinely dead load alive for long.
MODEL_LOAD_HEARTBEAT_GRACE_S = float(
    os.environ.get("OMNIVOICE_MODEL_LOAD_HEARTBEAT_GRACE_S", "30.0"))
# Cap on the EXTRA time heartbeats can buy beyond the normal execution budget.
# Without a cap, a load that heartbeats but never finishes would hold its
# worker forever. 1800s of extension ≈ a 5 GB model at ~2.5 MB/s on top of the
# 300s base — beyond that, telling the user is better than silently waiting.
#
# OMNIVOICE_PROGRESS_EXTENSION_CAP_S names it. The old name,
# OMNIVOICE_MODEL_LOAD_TIMEOUT_S, read as the load ceiling that
# OMNIVOICE_MODEL_LOAD_TIMEOUT (no _S) really is; it stays accepted as a
# deprecated alias so existing configurations keep their value.
PROGRESS_EXTENSION_CAP_ENV = "OMNIVOICE_PROGRESS_EXTENSION_CAP_S"
PROGRESS_EXTENSION_CAP_LEGACY_ENV = "OMNIVOICE_MODEL_LOAD_TIMEOUT_S"


def progress_extension_cap_s(env=os.environ) -> float:
    """The heartbeat extension cap, honoring the deprecated alias."""
    return float(
        env.get(PROGRESS_EXTENSION_CAP_ENV)
        or env.get(PROGRESS_EXTENSION_CAP_LEGACY_ENV)
        or "1800.0")


MODEL_LOAD_EXTRA_TIMEOUT_S = progress_extension_cap_s()
# The cap also grows with the job's own budget: a job that keeps reporting
# progress may run for this many extra budgets. A fixed 1800s cap made a job's
# length a hard limit however steadily it progressed. A 50k-character audiobook
# chapter (1520s budget) on an 8 GB card was abandoned mid-render even while it
# finished chunk after chunk (#2287). A wedged job still dies after one grace
# window, because only a fresh heartbeat extends the deadline.
PROGRESS_EXTENSION_BUDGETS = 3.0

# How long a SYNTHESIS heartbeat stays fresh. Much longer than the load grace
# on purpose: the finest progress signal a generate has is "a chunk finished",
# and one chunk of a long text on a modest GPU can legitimately take minutes
# (#1391: an RTX 2060 SUPER with 5.7 GB free). Judging that by the 30s
# sidecar-frame grace would call every slow-but-healthy render wedged, which is
# the bug. At this grace the distinction is the honest one: a job that has not
# finished a single chunk in a whole base budget really has stopped.
GENERATE_PROGRESS_GRACE_S = float(
    os.environ.get("OMNIVOICE_GENERATE_PROGRESS_GRACE_S", "300.0"))

#: thread ident -> (monotonic time of its last heartbeat, how long it stays
#: fresh). Written by report_model_load_activity() / report_generate_progress()
#: from pool-worker threads, read by the guarded waiter, cleared when the job
#: ends. Plain dict: CPython dict ops are atomic enough for a small tuple, and
#: a torn read only costs one 5s wait slice.
_MODEL_LOAD_ACTIVITY: dict = {}


#: ``ident`` is the pool job a compile-thread render works for (see
#: ``_run_on_compile_thread``); unset on every other thread.
_progress_owner = threading.local()


def report_model_load_activity() -> None:
    """Record that the CURRENT THREAD's job is making model-load progress.

    Called by engine code that can prove liveness — e.g. SubprocessBackend
    each time a sidecar progress frame arrives during a cold load. The
    guarded waiter uses it to extend the execution deadline (bounded by
    MODEL_LOAD_EXTRA_TIMEOUT_S) instead of abandoning a healthy download.
    """
    _MODEL_LOAD_ACTIVITY[threading.get_ident()] = (
        time.monotonic(), MODEL_LOAD_HEARTBEAT_GRACE_S,
    )


def report_generate_progress() -> None:
    """Record that the CURRENT THREAD's job finished a unit of synthesis.

    Same contract as the load heartbeat, different evidence: a multi-chunk
    render that just completed chunk 7 of 20 is demonstrably working, however
    slow it is. Without this, a long text on a modest GPU hit the 300s
    execution budget mid-render and was abandoned as "too heavy for the
    available compute" — with most of its chunks already rendered, and no way
    for the user to tell that from a genuine wedge (#1338/#1348/#1391).

    Carries a longer freshness window than the load heartbeat because chunks
    are coarse: see GENERATE_PROGRESS_GRACE_S.

    OmniVoice also calls this after every decoding step (``on_decode_step``), so
    one long chunk on a slow machine counts as working. On the compile thread
    the progress belongs to the pool job waiting for it.
    """
    owner = getattr(_progress_owner, "ident", None) or threading.get_ident()
    _MODEL_LOAD_ACTIVITY[owner] = (
        time.monotonic(), GENERATE_PROGRESS_GRACE_S,
    )


def _on_decode_step() -> None:
    """OmniVoice finished a decoding step: count it as progress, and end the
    render here if its request was cancelled or ran out of time. Without this
    the abandoned render held the device until its text was finished."""
    report_generate_progress()
    from services.inference_cancellation import raise_if_cancelled

    raise_if_cancelled()


#: thread ident -> [seconds already spent queued inside the job, monotonic
#: start of the current queued stretch or None]. Registered by a guarded pool
#: job for its own thread and read by its waiter, which moves the execution
#: deadline back by that much (#4705). A pool worker that hands its generate to
#: the single compile thread and waits behind another render has not started
#: computing; charging that wait to its budget reported healthy-but-queued jobs
#: as wedged ("waiting on an internal lock").
_EXECUTION_CLOCK_PAUSES: dict = {}


def _execution_clock_paused_s(ident, now: float) -> float:
    entry = _EXECUTION_CLOCK_PAUSES.get(ident)
    if not entry:
        return 0.0
    total, since = entry
    return total + (now - since if since is not None else 0.0)


class _ExecutionClockPause:
    """Stop the current pool job's execution clock while it is only queued.

    A no-op off the guarded pool. ``resume()`` is idempotent, so a caller can
    resume as soon as its work starts and again in ``finally``.
    """

    def __init__(self) -> None:
        self._entry = _EXECUTION_CLOCK_PAUSES.get(threading.get_ident())
        if self._entry is not None and self._entry[1] is None:
            self._entry[1] = time.monotonic()
        else:
            self._entry = None  # not a guarded job, or already paused by a caller

    def resume(self) -> None:
        entry, self._entry = self._entry, None
        if entry is not None and entry[1] is not None:
            entry[0] += time.monotonic() - entry[1]
            entry[1] = None


class GpuJobTimeoutError(TimeoutError):
    """A GPU-pool job **that actually started executing** overran its bound.

    Only raised once a worker picked the job up, so the message's "too heavy
    for the available compute" reading is truthful. Queue wait is bounded
    separately and surfaces as :class:`GpuPoolBusyError`.
    """


class GpuPoolBusyError(TimeoutError):
    """The GPU pool is saturated — the job never started, so nothing was lost.

    Retryable verbatim: no compute was spent, no partial state exists. Carries
    ``retry_after`` (seconds) so HTTP callers can emit a real ``Retry-After``
    and scripted clients can back off instead of hammering a busy backend.
    """

    diagnostic_expected = True  # saturation, not a fault

    def __init__(self, message: str, *, retry_after: float = 30.0):
        super().__init__(message)
        self.retry_after = max(1, int(round(retry_after)))


BUSY_BACKOFF_S = (0.5, 1.0, 2.0, 4.0)


async def await_free_engine(call, *, budget_s, is_cancelled=None, backoff=BUSY_BACKOFF_S,
                            what="engine"):
    """Await ``call()``; while the engine is busy (:class:`GpuPoolBusyError`: a
    native stream holds it, or the pool queue is saturated), wait and retry with
    backoff inside ``budget_s``, stopping as soon as ``is_cancelled()``.

    The wait runs on the event loop, never inside a GPU worker. A busy engine
    must never become a silent or missing piece of an assembled output: past the
    budget (or once cancelled) the busy error propagates so the job fails
    clearly. ``call`` must be safe to repeat (busy means no work was lost)."""
    deadline = time.monotonic() + budget_s
    attempt = 0
    while True:
        try:
            return await call()
        except GpuPoolBusyError as busy:
            remaining = deadline - time.monotonic()
            if (is_cancelled is not None and is_cancelled()) or remaining <= 0:
                raise
            delay = min(backoff[min(attempt, len(backoff) - 1)], remaining)
            attempt += 1
            logger.info("%s busy (%s); retrying in %.1fs", what, busy, delay)
            await asyncio.sleep(delay)
            if (is_cancelled is not None and is_cancelled()) or time.monotonic() >= deadline:
                raise


def _explicit_budget_flags() -> "tuple[bool, bool]":
    """(universal_explicit, cpu_explicit): is the accelerated / CPU budget set
    by the user (env, or changed at runtime)? The single definition shared by
    ``generate_timeout_s`` and ``generate_budget_s``."""
    universal = (
        _GENERATE_TIMEOUT_EXPLICIT
        or GPU_JOB_TIMEOUT_S != _CONFIGURED_GPU_JOB_TIMEOUT_S
    )
    cpu_explicit = (
        _CPU_GENERATE_TIMEOUT_EXPLICIT
        or CPU_JOB_TIMEOUT_S != _CONFIGURED_CPU_JOB_TIMEOUT_S
    )
    return universal, cpu_explicit


def _memory_bound_accelerator(
    caps, family: "str | None", min_vram_gb: float, *,
    hardware_family: "str | None" = None, vram_gb: "float | None" = None,
) -> bool:
    """Does this accelerated route perform like a CPU for lack of memory?

    True for a dedicated GPU below the engine's floor (#1804), a native runtime
    whose dedicated-VRAM probe failed, and an MPS host whose unified memory
    share is below the floor (#4734). Shared by ``generate_timeout_s`` and the
    client budget report so the UI never gives up before the backend does.
    """
    if family not in ("cuda", "rocm", "vulkan", "xpu", "mps"):
        return False
    from services.engine_routing import under_provisioned_vram, unified_memory_short

    runtime_family = hardware_family or family
    unknown_dedicated_vram = (
        min_vram_gb > 0
        and runtime_family in ("cuda", "rocm", "xpu", "vulkan")
        and vram_gb is not None
        and float(vram_gb or 0.0) <= 0
    )
    return bool(
        unknown_dedicated_vram
        or under_provisioned_vram(
            caps, min_vram_gb, family=hardware_family, vram_gb=vram_gb,
        )
        or unified_memory_short(
            caps, min_vram_gb, family=runtime_family, vram_gb=vram_gb,
        )
    )


def supervised_request_timeout_s(budget_s: float) -> float:
    """Socket timeout for one request to a server under ``supervise_child``.

    Inside a job, whoever owns it decides when the server is stuck and cancels,
    which kills the server. The socket timeout is then only a ceiling: a fixed
    *budget_s* would cut off a server that is still working. Without a job
    nothing else ends the request, so *budget_s* stands.
    """
    from services.inference_cancellation import current_cancellation

    if current_cancellation() is None:
        return budget_s
    return budget_s + max(
        MODEL_LOAD_EXTRA_TIMEOUT_S, PROGRESS_EXTENSION_BUDGETS * budget_s,
    )


def generate_timeout_s(
    text: "str | None", *, engine: object = None, execution_device: "str | None" = None,
    min_vram_gb: float = 0.0, hardware_family: "str | None" = None,
    vram_gb: "float | None" = None,
    _include_sidecar_grace: bool = True,
) -> float:
    """THE wall-clock execution budget for one synthesis job, scaled to input.

    Single source of truth for every TTS dispatch (#1190/#1202). The
    length-scaled budget landed in v0.3.22 but was wired into only two call
    sites in generation.py's classic path — the streaming path the UI tries
    FIRST, plus /v1/audio/speech, batch, dub and archetype previews, all still
    used the flat 300s, which is why 0.3.22 users kept seeing "exceeded 300s"
    on long inputs. Lives here (not in a router) so every router shares it
    without importing generation.py.

    Policy: floor at the configured OMNIVOICE_GENERATE_TIMEOUT_S (accelerated
    hosts) or OMNIVOICE_CPU_GENERATE_TIMEOUT_S (CPU hosts — the latter wins
    for CPU whenever it is itself explicit, even if the former also is; see
    the #1787 comment on the module-level constants), plus 1s per 40
    characters past a 1200-character free allowance — a wedged job is caught
    in minutes, not hours.

    #2609: that length term is nothing next to CPU speed (a render is often
    10-50x slower than on a GPU), so a CPU dispatch on the DEFAULT CPU budget
    instead scales at ``core.generate_budget.CPU_SECONDS_PER_CHAR`` per
    character, capped at ``CPU_AUTO_CAP_S`` (still finite, so a wedged engine
    is caught). Any explicit budget keeps the formula above untouched. The
    model cold-load is NOT part of this clock (it has its own budget, see the
    prewarm in the generate router), and each streamed chunk is budgeted from
    its own text.

    #1804: "accelerated" is not one performance class. A card with less VRAM
    than the engine declares it needs pages to system RAM over PCIe and renders
    SLOWER than the same machine's CPU would — yet, judged by device family
    alone, it was handed HALF the CPU budget. That inversion is what three 4 GB
    reporters hit (#1226 GTX 1650 Ti, #1222 Quadro P2000, #1804 GTX 1650), all
    on the engine that declares a 6 GB floor. Every layer already knew: routing
    raises a caveat, the preflight toast warns, and the timeout message names
    the card. Only the budget ignored it. So an under-provisioned accelerator
    now floors at the CPU budget — the class of hardware it actually performs
    like. ``min_vram_gb`` is the engine's declared floor; callers that pass
    ``engine`` get it read off the engine automatically. Native runtimes pass
    an explicit ``vram_gb=0`` when their dedicated-memory probe failed; that
    unknown capacity gets the same conservative CPU-class budget without
    claiming the card is under-provisioned in user-facing diagnostics.

    #4734: the CPU-class budget includes the CPU length scaling, and it also
    covers an Apple MPS host whose unified memory share is below the floor
    (``engine_routing.unified_memory_short``: an 8 GB Mac on OmniVoice). That
    Mac gets no low-VRAM caveat, only the time its renders actually need.
    """
    base = GPU_JOB_TIMEOUT_S
    explicit_budget = _GENERATE_TIMEOUT_EXPLICIT or GPU_JOB_TIMEOUT_S != _CONFIGURED_GPU_JOB_TIMEOUT_S
    # True only for a CPU dispatch running on the DEFAULT CPU budget: that case
    # scales with input length at CPU speed (#2609). Any explicit budget —
    # either row — stays authoritative and keeps the legacy formula.
    cpu_auto_scaled = False
    try:
        from core.device_caps import detect_host_caps
        caps = detect_host_caps()
        family = execution_device or caps.family
        if not min_vram_gb and engine is not None:
            min_vram_gb = float(getattr(engine, "min_vram_gb", 0.0) or 0.0)
        if execution_device is None and engine is not None:
            from services.engine_routing import runtime_compute_profile
            profile = runtime_compute_profile(engine, caps)
            family = profile["effective_device"]
            min_vram_gb = profile["min_vram_gb"]
            hardware_family = profile.get("runtime_hardware_family")
            vram_gb = profile.get("runtime_vram_gb")
        universal_override, cpu_explicit = _explicit_budget_flags()
        # An explicit (env-set, or runtime-changed the same way tests do)
        # CPU budget is more specific than the universal override and always
        # wins for CPU dispatches — see the #1787 comment above.
        if family in ("cpu", "unknown") and (cpu_explicit or not universal_override):
            base = CPU_JOB_TIMEOUT_S
            explicit_budget = cpu_explicit
            cpu_auto_scaled = not cpu_explicit
        elif not universal_override and _memory_bound_accelerator(
            caps, family, min_vram_gb,
            hardware_family=hardware_family, vram_gb=vram_gb,
        ):
                # `max`, never a plain assignment: an operator who raised the
                # accelerated budget above the CPU one must not have it cut.
                base = max(base, CPU_JOB_TIMEOUT_S)
                # It performs like a CPU, so it also scales like one (#4734):
                # a fixed floor plus the 1 s / 40 chars slope still abandoned
                # a 665-word chapter on an 8 GB M1. An explicit CPU budget
                # keeps the floor-plus-bonus formula, as on a CPU host.
                cpu_auto_scaled = not cpu_explicit
    except Exception:
        # Device probing is advisory here; the configured universal bound is
        # still safe when a platform probe is unavailable during startup.
        pass

    # If the engine specifies its own sidecar receive timeout (e.g. SubprocessBackend
    # engines like Confucius, Dots, Moss, Supertonic), the outer execution budget
    # must not cut the sidecar off early (#2103). A bounded 5s grace period ensures
    # the sidecar's watchdog timer fires and surfaces its actionable timeout error
    # before the outer pool cancellation cuts it off.
    sidecar_grace = 0.0
    if not explicit_budget and engine is not None and hasattr(engine, "recv_timeout_s"):
        try:
            sidecar_timeout = float(engine.recv_timeout_s)
            if math.isfinite(sidecar_timeout) and sidecar_timeout > 0:
                base = max(base, sidecar_timeout)
                sidecar_grace = 5.0 if _include_sidecar_grace else 0.0
        except (TypeError, ValueError):
            pass  # Invalid optional engine metadata cannot disable the outer guard.

    chars = len(text or "")
    if cpu_auto_scaled:
        return cpu_auto_budget_s(base, chars) + sidecar_grace
    return base + length_bonus_s(chars) + sidecar_grace


def _retry_after_estimate(stats: dict) -> float:
    """Seconds a caller should wait before retrying, from live pool state.

    Queue depth ahead of you, divided by workers, times a recent job's wall
    time. Bounded to 5..300s so the hint is always usable (and never zero on a
    cold pool with no timing history yet)."""
    base = stats.get("avg_job_s") or 0.0
    if base <= 0:
        base = 30.0
    workers = max(1, int(stats.get("workers") or 1))
    waves = (int(stats.get("queued") or 0) + 1) / workers
    return max(5.0, min(300.0, base * waves))


def gpu_pool_stats(executor=None) -> dict:
    """Live pool occupancy, or a permissive default for executors that don't
    track it (plain ThreadPoolExecutor in tests / injected executors)."""
    ex = executor if executor is not None else _get_gpu_pool()
    fn = getattr(ex, "stats", None)
    if callable(fn):
        try:
            return fn()
        except Exception:  # noqa: BLE001 — telemetry must never break a request
            pass
    return {"queued": 0, "running": 0, "workers": 1, "avg_job_s": 0.0}


def check_gpu_admission(*, what: str = "GPU job", executor=None) -> None:
    """Admission control at SUBMIT (#1190/#1202) — raise before queueing when
    the pool is already backed up.

    Policy: refuse when ``queued >= workers`` — every worker is busy AND a full
    wave of jobs is *already waiting* ahead of this one. Deliberately NOT the
    stricter "no worker is free": on the 1-worker hosts this bug hurts most,
    that would reject the ordinary second concurrent request the desktop UI
    issues routinely and which completes fine today. The looser rule still
    catches the case that matters — a scripted client fanning out N requests at
    a pool that can only serialize them — and turns a silent multi-minute wait
    into an immediate, honest "retry in N seconds".
    """
    stats = gpu_pool_stats(executor)
    if stats.get("queued", 0) < max(1, int(stats.get("workers") or 1)):
        return
    retry_after = _retry_after_estimate(stats)
    raise GpuPoolBusyError(
        f"{what} was not accepted: the local GPU worker pool is saturated "
        f"({stats.get('running', 0)} running, {stats.get('queued', 0)} already "
        f"queued on {stats.get('workers', 1)} worker(s)). Nothing was started, "
        f"so this request is safe to retry as-is in about "
        f"{int(retry_after)}s. To raise throughput, run fewer "
        f"concurrent requests, or set OMNIVOICE_GPU_WORKERS if the machine has "
        f"spare VRAM.",
        retry_after=retry_after,
    )


def _log_safe(what: str) -> str:
    """Backward-compatible alias for the shared logging seam."""
    from core.logging_utils import log_safe

    return log_safe(what, limit=120)


def _swallow_abandoned(fut) -> None:
    """Consume the result of a future we stopped awaiting, so an abandoned
    wedged job can't emit "Future exception was never retrieved" noise."""
    try:
        if not fut.cancelled():
            fut.exception()
    except (asyncio.CancelledError, Exception):  # noqa: BLE001 — cleanup only
        pass


async def run_on_gpu_pool_guarded(fn, *, what: str = "GPU job",
                                  timeout: "float | None" = None,
                                  executor=None,
                                  queue_timeout: "float | None" = None,
                                  min_vram_gb: float = 0.0,
                                  on_abandon=None):
    """Run blocking ``fn`` on the GPU pool, bounding **execution** — not the
    wait for a free worker.

    Two clocks (#1190/#1202):

    * ``queue_timeout`` (generous, ``GPU_QUEUE_TIMEOUT_S``) covers the time the
      job sits in the pool queue. Exceeding it raises :class:`GpuPoolBusyError`
      — the job is cancelled out of the queue before it ever runs, so no
      compute is wasted and the caller can retry verbatim.
    * ``timeout`` (``GPU_JOB_TIMEOUT_S`` by default) starts only when a worker
      actually picks the job up. Exceeding *that* is a genuinely wedged/too-slow
      job → :class:`GpuJobTimeoutError` + pool ``reset()``.

    Previously both were one clock started at submit: ``run_in_executor``
    returns immediately, so a job queued behind a busy 1-worker pool burned its
    entire budget waiting and then reported "too heavy for the available
    compute" without having executed one instruction.

    ``fn`` must be a zero-arg callable — wrap args with ``functools.partial``.
    Executors without ``reset`` (a plain ThreadPoolExecutor in tests) still get
    both bounds; only the reset step is skipped.

    ``min_vram_gb`` is the declared VRAM floor of the engine this job belongs
    to (``TTSBackend.min_vram_gb``); it only shapes the timeout MESSAGE. Left
    at 0 — the default, and correct for every non-TTS job on this pool
    (reference transcribe, watermarking, dub steps) — the under-provisioned-GPU
    wording is never used, because nothing measured says it applies (#1226).

    ``on_abandon`` is called once, after a job whose caller stopped waiting can
    no longer access its inputs. A queued job that is cancelled before it
    starts calls it immediately; a running thread calls it from ``_job``'s
    finalizer. Normal completion never calls it. This lets request-owned temp
    files outlive abandoned workers without delaying ordinary requests (#1668).
    """
    from core import diagnostic_reports
    diagnostic_epoch = diagnostic_reports.inherited_grant()
    from services.inference_cancellation import InferenceCancellation
    cancellation = InferenceCancellation()
    loop = asyncio.get_running_loop()
    ex = executor if executor is not None else _get_gpu_pool()
    # Resolved at CALL time, not def time, so monkeypatching/reloading the
    # module constant reaches every call site (the old default bound at def).
    timeout = GPU_JOB_TIMEOUT_S if timeout is None else float(timeout)
    queue_timeout = GPU_QUEUE_TIMEOUT_S if queue_timeout is None else float(queue_timeout)

    started = asyncio.Event()
    _inner = contain_system_exit(fn, what)
    # The worker thread's ident, published by _job so the waiter can read this
    # job's model-load heartbeats (#1367). A dict, not a nonlocal: the closure
    # runs on a pool thread while the waiter reads from the event loop.
    _ident_box: dict = {}
    _job_token = object()
    _abandon_lock = threading.Lock()
    _abandon_state = {
        "requested": False,
        "finished": False,
        "callback_called": False,
    }

    def _fire_abandon_callback() -> None:
        if on_abandon is None:
            return
        with _abandon_lock:
            if _abandon_state["callback_called"]:
                return
            _abandon_state["callback_called"] = True
        try:
            on_abandon()
        except Exception:  # noqa: BLE001 — cleanup cannot hide the pool result
            logger.exception("%s abandon cleanup failed", _log_safe(what))

    def _job():
        # First thing the worker does: tell the awaiting coroutine the
        # execution clock may start. call_soon_threadsafe is the only
        # loop-safe way to touch an asyncio primitive from a pool thread.
        # Work outside a guarded job reports progress too and never clears it, so
        # drop what this ident inherited before the waiter can read it.
        _MODEL_LOAD_ACTIVITY.pop(threading.get_ident(), None)
        _ident_box["ident"] = threading.get_ident()
        _EXECUTION_CLOCK_PAUSES[threading.get_ident()] = [0.0, None]
        # Job-scoped, not thread-scoped: a later job reusing this worker must
        # never be blamed for this one's abandoned load (#4768).
        _guarded_job_tls.token = _job_token
        cancellation.ends_at = time.monotonic() + timeout
        try:
            loop.call_soon_threadsafe(started.set)
        except RuntimeError:
            pass  # loop already closed (caller vanished) — still run the job
        try:
            with cancellation.activate():
                return _inner()
        finally:
            # Idents are reused by the OS; a stale heartbeat under this ident
            # must not vouch for some future job on the same thread.
            _MODEL_LOAD_ACTIVITY.pop(threading.get_ident(), None)
            _EXECUTION_CLOCK_PAUSES.pop(threading.get_ident(), None)
            _guarded_job_tls.token = None
            with _abandon_lock:
                _abandon_state["finished"] = True
                abandoned = _abandon_state["requested"]
            if abandoned:
                _fire_abandon_callback()

    from core.render_trace import bind as bind_render_trace
    from core.api_activity import bind as bind_api_activity
    concurrent_fut = ex.submit(bind_api_activity(bind_render_trace(diagnostic_reports.bind_callable(_job, diagnostic_epoch))))
    fut = asyncio.wrap_future(concurrent_fut, loop=loop)

    def _abandon() -> None:
        cancellation.cancel()
        # Keep the concurrent future so we can distinguish a job cancelled out
        # of the queue from a thread that Python cannot stop once it has begun.
        cancelled_before_start = concurrent_fut.cancel()
        with _abandon_lock:
            _abandon_state["requested"] = True
            finished = _abandon_state["finished"]
        fut.cancel()
        if cancelled_before_start or finished:
            _fire_abandon_callback()

    waiter = asyncio.ensure_future(started.wait())
    try:
        # Phase 1 — queue wait. Watch the future too, so a job that fails or is
        # cancelled while still queued resolves here instead of hanging.
        done, _pending = await asyncio.wait(
            {waiter, fut}, timeout=queue_timeout,
            return_when=asyncio.FIRST_COMPLETED,
        )
    except asyncio.CancelledError:
        # Caller went away (client disconnect). We stop awaiting the job, so
        # make sure its eventual result/exception is consumed rather than
        # logged as "Future exception was never retrieved".
        _abandon()
        fut.add_done_callback(_swallow_abandoned)
        raise
    finally:
        waiter.cancel()

    # The worker can claim the job just as the queue timer expires, before
    # the loop receives started.set(). Only successful cancellation proves
    # it never ran. Otherwise keep watching this job under its execution
    # budget instead of telling the caller it is safe to submit a duplicate.
    if not done and concurrent_fut.cancel():
        _abandon()
        fut.add_done_callback(_swallow_abandoned)
        stats = gpu_pool_stats(ex)
        logger.warning(
            "%s waited %.0fs for a free GPU worker and was never started "
            "(%d queued / %d running) — reporting pool saturation (#1190).",
            _log_safe(what), queue_timeout,
            stats.get("queued", 0), stats.get("running", 0),
        )
        raise GpuPoolBusyError(
            f"{what} waited {queue_timeout:.0f}s for a free GPU worker and "
            f"never started, so nothing was computed and the request is safe "
            f"to retry as-is. The backend is alive but every worker is busy "
            f"with earlier jobs. Run fewer concurrent requests, or raise "
            f"OMNIVOICE_GPU_WORKERS if the machine has spare VRAM.",
            retry_after=_retry_after_estimate(stats),
        )

    # Phase 2 — execution. The clock starts here: this job owns a worker.
    #
    # Not a single wait_for (#1367): a first-use generate on a subprocess
    # engine downloads its model inside the job, and the sidecar proves the
    # download is healthy with progress frames the backend forwards via
    # report_model_load_activity(). Sliced waiting lets the deadline extend
    # while those heartbeats stay fresh — bounded by MODEL_LOAD_EXTRA_TIMEOUT_S
    # or PROGRESS_EXTENSION_BUDGETS x the budget, whichever is larger
    # — so a slow connection is no longer reported as too-slow hardware. A job
    # that goes SILENT still dies at the original deadline (± one slice).
    _t0 = time.monotonic()
    _soft_deadline = _t0 + timeout
    _hard_deadline = _soft_deadline + max(
        MODEL_LOAD_EXTRA_TIMEOUT_S, PROGRESS_EXTENSION_BUDGETS * timeout,
    )
    _extended = False

    class _ExecutionDeadlineExceeded(Exception):
        """Internal deadline, distinct from a worker's own TimeoutError."""

    try:
        while True:
            _now = time.monotonic()
            # Time the job spent queued INSIDE its worker (behind the single
            # compile thread, #4705) is not execution: move both deadlines
            # back by it. Capped at the queue budget so a queue that never
            # drains still ends.
            _queued = min(
                _execution_clock_paused_s(_ident_box.get("ident"), _now),
                queue_timeout,
            )
            _soft = _soft_deadline + _queued
            _hard = _hard_deadline + _queued
            if _now < _soft:
                _slice = min(_soft - _now, 5.0)
            else:
                # Soft budget exhausted. Keep waiting ONLY on the strength of a
                # fresh heartbeat from this job's worker thread — a model-load
                # progress frame, or a completed synthesis chunk. Each carries
                # its own freshness window (loads report every ~5s; chunks are
                # minutes apart on slow hardware).
                _beat = _MODEL_LOAD_ACTIVITY.get(_ident_box.get("ident"))
                _last, _grace = _beat if _beat else (None, 0.0)
                # Patches arrive much more frequently than complete text chunks.
                patch = cancellation.last_patch
                patch_grace = min(30.0, GENERATE_PROGRESS_GRACE_S)
                if patch is not None and (_last is None or patch + patch_grace > _last + _grace):
                    _last, _grace = patch, patch_grace
                if (_last is None
                        or _now - _last > _grace
                        or _now >= _hard):
                    # A worker clears its heartbeat before the asyncio wrapper
                    # receives its result. Prefer completed work over a timeout
                    # snapshot taken just before that completion.
                    if concurrent_fut.done():
                        return await fut
                    raise _ExecutionDeadlineExceeded()
                if not _extended:
                    _extended = True
                    logger.info(
                        "%s reached its %.0fs execution budget while still "
                        "making progress — extending while heartbeats continue "
                        "(grace %.0fs, cap +%.0fs) (#1367/#1391).",
                        _log_safe(what), timeout, _grace,
                        _hard_deadline - _soft_deadline,
                    )
                # Wake at the next decision point (heartbeat expiry or the
                # cap), not a fixed 5s — a fixed slice overshoots both.
                _slice = max(0.05, min(
                    (_last + _grace) - _now,
                    _hard - _now,
                    5.0,
                ))
            _done, _ = await asyncio.wait({fut}, timeout=_slice)
            if _done:
                return fut.result()
    except asyncio.CancelledError:
        # Caller went away mid-execution. The old wait_for cancelled the
        # wrapper itself; asyncio.wait does not, so do both halves here or the
        # eventual result is logged as "Future exception was never retrieved".
        _abandon()
        fut.add_done_callback(_swallow_abandoned)
        raise
    except _ExecutionDeadlineExceeded as timeout_exc:
        delegate = cancellation.delegate_ident
        if delegate is not None:
            try:
                from core.failure import sanitize
                logger.warning("%s inference worker stack at timeout:\n%s",
                               _log_safe(what), sanitize(_thread_stack_text(delegate)))
            except Exception:  # Never expose raw paths or interfere with cancellation.
                logger.warning("Could not capture sanitized inference worker stack")
        # Parity with the old wait_for semantics: cancel the asyncio wrapper;
        # the worker thread keeps going regardless. Consume whatever it
        # eventually produces.
        _abandon()
        fut.add_done_callback(_swallow_abandoned)
        # Capture the stacks BEFORE reset(): reset() replaces the executor, and
        # once the wedged thread is no longer a pool worker we can no longer
        # tell it apart from any other thread in the process.
        stacks = log_gpu_pool_worker_stacks(what, timeout, executor=ex)
        _job_ident = _ident_box.get("ident")
        # Judge THIS job's own thread. The text above covers every pool worker
        # (stale abandoned ones included), so its last frame is whichever
        # worker sorts last, not the job that just failed (#4768).
        _own_stack = _thread_stack_text(_job_ident)
        _stuck_in_load = _mark_load_abandoned_if_owner(_job_token)
        _reset = getattr(ex, "reset", None)
        if callable(_reset):
            try:
                _reset()
                logger.warning(
                    "%s exceeded %.0fs of EXECUTION time — abandoned the "
                    "GPU-pool worker; it keeps running (and holding the "
                    "device) until it finishes on its own (#730/#1190).",
                    _log_safe(what), timeout,
                )
            except Exception:
                logger.exception("GPU pool reset after %s timeout failed",
                                 _log_safe(what))
        if _stuck_in_load:
            logger.error(
                "%s was abandoned inside a cold model load; the load lock stays "
                "held until it finishes, so later loads fail fast (#4768).",
                _log_safe(what),
            )
            raise GpuJobTimeoutError(
                f"{what} was abandoned after {timeout:.0f}s while it was still "
                "loading the model, and that load cannot be interrupted. Restart "
                "the backend (Settings → Logs → Restart backend), then try again."
            ) from timeout_exc
        if delegate is not None:
            raise GpuJobTimeoutError(
                f"{what} exceeded its time budget while waiting for the inference worker. "
                "The worker may still be finishing. Wait before retrying or reduce the sampling steps."
            ) from timeout_exc
        raise GpuJobTimeoutError(
            _timeout_guidance(
                what, timeout, min_vram_gb,
                # A worker waiting on its OWN running render on the compile
                # thread was computing, not wedged (#4705).
                wedged=(_stack_shows_a_wedge(_own_stack if _job_ident is not None else stacks)
                        and _job_ident not in _COMPILE_THREAD_DELEGATES),
                stopped=cancellation.stops_child,
            )
        ) from timeout_exc


def _thread_stack_text(ident: "int | None") -> str:
    """Formatted stack of one live thread, or "" when it is unknown/gone."""
    if ident is None:
        return ""
    try:
        import sys as _sys
        import traceback as _traceback

        frame = _sys._current_frames().get(ident)
        if frame is None:
            return ""
        return "".join(_traceback.format_stack(frame, limit=_WEDGE_STACK_DEPTH))
    except Exception:  # noqa: BLE001 — diagnostics must never mask the timeout
        return ""


#: Frames to keep per wedged worker. Deep enough to cross the engine adapter
#: into the model's own call stack, shallow enough that a 1-worker and an
#: 8-worker host both produce a log a human will actually read.
_WEDGE_STACK_DEPTH = 25


def _live_pool_thread_idents(executor) -> "set | None":
    """Thread idents belonging to ``executor``'s CURRENT inner pool, or None
    when they can't be established.

    Needed because a wedged worker survives ``reset()`` — it cannot be
    cancelled, so it keeps running under the same ``gpu-pool`` name the
    replacement pool also uses. Without this, the second timeout in a session
    logs the stale thread alongside the live one with nothing to tell them
    apart, and the stale stack is the more misleading of the two: it names an
    operation that is no longer the one that just failed (greptile).

    ``ThreadPoolExecutor._threads`` is private but has been the storage for its
    worker set since 3.2 and is stable across every version we support; None
    here is a soft degrade to "label nothing", never an error.
    """
    pool = getattr(executor, "_pool", executor)  # unwrap _ResilientGpuPool
    threads = getattr(pool, "_threads", None)
    if not threads:
        return None
    try:
        return {t.ident for t in threads if t.ident is not None}
    except Exception:  # noqa: BLE001
        return None


def log_gpu_pool_worker_stacks(what: str, timeout: float, executor=None) -> str:
    """Log where every GPU-pool worker is currently executing. Never raises.

    The gap this closes (#1338/#1329/#1348): when a job overran its execution
    budget we logged *that* it had, reset the pool, and returned a message
    about the machine being too slow — with no record of what the abandoned
    thread was actually doing. So every report of this class arrived
    undiagnosable, and the only way forward was to ask the user to reproduce it
    under a debugger. On an RTX 3060 rendering one sentence, "too heavy for the
    available compute" is almost certainly the wrong story, and nothing in the
    log could contradict it.

    ``sys._current_frames()`` reads the frame of every live thread, including
    one wedged inside a C call — which is exactly the case here, since the
    worker cannot be cancelled and keeps running after we abandon it. Filtered
    to gpu-pool workers so the log names the stuck job, not the web server.

    Returns the formatted text (also for tests); empty when nothing matched.
    """
    try:
        import sys as _sys
        import threading as _threading
        import traceback as _traceback

        names = {
            t.ident: t.name for t in _threading.enumerate()
            if t.ident is not None and t.name.startswith(_GPU_POOL_THREAD_PREFIX)
        }
        if not names:
            return ""
        live = _live_pool_thread_idents(executor) if executor is not None else None
        frames = _sys._current_frames()
        blocks = []
        for ident, name in sorted(names.items(), key=lambda kv: kv[1]):
            frame = frames.get(ident)
            if frame is None:
                continue
            if live is None:
                label = name
            elif ident in live:
                label = f"{name} (current pool)"
            else:
                label = (
                    f"{name} (STALE — a worker abandoned by an earlier timeout, "
                    f"still running; not the job that just failed)"
                )
            stack = "".join(_traceback.format_stack(frame, limit=_WEDGE_STACK_DEPTH))
            blocks.append(f"--- {label} ---\n{stack.rstrip()}")
        if not blocks:
            return ""
        # Stack frames carry absolute source paths, and on a user's machine
        # those start with their home directory — i.e. their account name. This
        # log lands in backend.log, which goes into diagnostic bundles and
        # prefilled bug reports, so it must be sanitized like every other
        # surfaced text (CWE-532; CodeRabbit). core.failure.sanitize also
        # redacts HF tokens and *TOKEN*/*KEY*/*SECRET* env values, which a
        # frame's local-variable-free repr should never contain — but "should
        # never" is not a reason to log it unredacted.
        try:
            from core.failure import sanitize as _sanitize
            text = _sanitize("\n".join(blocks))
        except Exception:  # noqa: BLE001 — never lose the diagnostic to this
            logger.exception("Could not sanitize GPU-pool worker stacks; "
                             "omitting them rather than logging raw paths")
            return ""
        logger.warning(
            "%s exceeded %.0fs — stack of every GPU-pool worker at the moment "
            "it was abandoned. The deepest frame is where it is stuck; if that "
            "is inside the model rather than a data copy, this is a hang and "
            "not an under-provisioned machine (#1338):\n%s",
            _log_safe(what), timeout, text,
        )
        return text
    except Exception:  # noqa: BLE001 — diagnostics must never mask the timeout
        logger.exception("Could not capture GPU-pool worker stacks")
        return ""


#: Standard-library modules whose blocking primitives a wedged worker parks in.
#: Matched on the *file* of the deepest frame, so a user function that happens
#: to be named ``wait`` or ``result`` cannot be mistaken for one of these.
_WEDGE_STDLIB_FILES = (
    "/threading.py", "\\threading.py",
    "/asyncio/locks.py", "\\asyncio\\locks.py",
    "/concurrent/futures/_base.py", "\\concurrent\\futures\\_base.py",
    "/queue.py", "\\queue.py",
)

#: Blocking entry points within those modules. A thread sitting in one of these
#: is waiting on another thread, by definition — there is no slow-but-working
#: interpretation of it.
_WEDGE_FUNCTIONS = frozenset({
    "acquire", "wait", "result", "get", "join", "_wait_for_tstate_lock",
})

_FRAME_HEAD = re.compile(r'^\s*File "(?P<file>.+)", line \d+, in (?P<func>\S+)\s*$')


def _stack_shows_a_wedge(stacks: "str | None") -> bool:
    """True when the abandoned worker's DEEPEST frame is a blocking wait.

    The message this feeds is the one users actually read, and for years it
    said the same thing whatever happened: "too heavy for the available
    compute". That is a specific, testable claim, and when the worker is
    parked on a lock it is simply false — nothing was computed, so nothing was
    too heavy. #1416 and #1419 both arrived as "my machine is too slow"
    reports from people whose jobs never ran at all (a cold load waiting on a
    lock owned by another event loop, #1417), and #1329 is the same wedge seen
    from the dub loop. Every one of them was sent to look at their hardware.

    Only the last frame counts, and it must be a blocking primitive in a
    standard-library module. Both halves matter (CodeRabbit): a compute job's
    *callers* routinely include a lock it has already left, so scanning the
    whole stack would flag nearly everything; and an application function
    named ``wait`` or ``result`` is not evidence of anything, so the function
    name alone is not enough either.

    Reads the text :func:`log_gpu_pool_worker_stacks` already captured — no
    second stack walk, and no cost at all on the healthy path.

    Conservative: unknown or unparseable stacks return False and keep the old
    wording. Claiming a hang we cannot see would be the same mistake pointing
    the other way.
    """
    if not stacks:
        return False
    frames = []
    for line in str(stacks).splitlines():
        if line.startswith("--- "):
            frames = []
            continue
        m = _FRAME_HEAD.match(line)
        if m:
            frames.append(m)
    if not frames:
        return False
    deepest = frames[-1]
    if deepest.group("func") not in _WEDGE_FUNCTIONS:
        return False
    if not _in_wedge_stdlib_file(deepest):
        return False
    # #4803: subprocess.communicate() joins its pipe-reader threads on Windows,
    # so a worker waiting on a running child process also ends in a thread
    # join. The child is the one computing; that is not a wedge.
    for frame in reversed(frames):
        if not _in_wedge_stdlib_file(frame):
            path = frame.group("file").replace("\\", "/")
            return not path.endswith("/subprocess.py")
    return True


def _in_wedge_stdlib_file(frame) -> bool:
    path = frame.group("file").replace("\\", "/")
    return any(
        path.endswith(tail.replace("\\", "/")) for tail in _WEDGE_STDLIB_FILES
    )


def _timeout_guidance(
    what: str, timeout: float, min_vram_gb: float = 0.0, *, wedged: bool = False,
    stopped: bool = False,
) -> str:
    """Device-aware timeout message (#896): a CPU-only host must never be told
    to "set the engine to CPU" or blamed on VRAM — on CPU the job is simply
    compute-bound. GPU hosts keep the VRAM-contention guidance.

    Honesty fix (#1190/#1202): this used to promise "Capacity was restored
    automatically". It was not. Python cannot kill the abandoned worker
    thread — it runs to completion still holding its VRAM, so an immediate
    retry contends with the zombie and is *more* likely to fail, which is
    exactly how one slow chunk cascaded into a whole failed batch. The message
    now says what actually happens and gives both interactive and scripted
    callers something to do about it.
    """
    family = "cuda"  # conservative default: GPU wording if the probe fails
    device_name, vram_gb = "", 0.0
    _caps = None  # a failed probe stays None; under_provisioned_vram() reads it safely
    try:
        from core.device_caps import detect_host_caps
        _caps = detect_host_caps()
        family = _caps.family
        device_name, vram_gb = _caps.device_name, _caps.vram_gb
    except Exception:  # noqa: BLE001 — guidance must never mask the timeout
        pass
    if wedged:
        # The worker spent the whole budget parked on a lock. None of the
        # hardware advice below applies — shorter text and a lighter engine
        # cannot speed up a job that never started (#1416/#1419/#1329).
        return (
            f"{what} was abandoned after {timeout:.0f}s without doing any "
            "work — it spent the whole time waiting on an internal lock, not "
            "computing. This is a bug in VoiceStudio, not a limit of your "
            "machine, so shorter text or a lighter engine won't help. "
            "Restart the backend to clear it (Settings → Logs → Backend has "
            "the stack trace that was captured), and please report it with "
            "that log at https://github.com/debpalash/VoiceStudio/issues — "
            "the trace names exactly where it stopped."
        )
    common = (
        f"{what} ran for more than {timeout:.0f}s of actual compute time and "
        "was abandoned — the backend is running, but this job was too heavy "
        "for the available compute. "
    ) + (
        # The render ran in its own process, which cancelling ends (#4803).
        "Its engine process is being stopped, so you can retry in a moment; "
        if stopped else
        "The abandoned job cannot be killed: it "
        "keeps running and keeps holding the device until it finishes on its "
        "own, so an immediate retry competes with it. Wait for the current "
        "job to drain (or restart the backend) before retrying; "
    )
    if family == "cpu":
        return common + (
            "this machine renders on CPU, where long generations are "
            "compute-bound. For a durable fix try shorter text or a lighter "
            "engine (OmniVoice GGUF and Supertonic-3 are CPU-tuned). If you "
            "expect very long single generations, raise \"CPU budget\" "
            "(the compute-time budget) in Settings → Performance & Device "
            "and restart the backend."
        )
    # #1226/#1222: two users on 4 GB cards were told, generically, that the GPU
    # "is VRAM-starved" — true, but it read as a transient contention problem
    # they could flush their way out of, when their card was simply too small
    # for the engine they had selected. Say so instead — but ONLY when the
    # caller passed the engine's measured floor and the host is a dedicated-
    # VRAM family below it. This function serves every GPU-pool job (reference
    # transcribe, watermarking, dub steps, CPU-only engines on a GPU host), so
    # a threshold applied without knowing whose job it is would confidently
    # misdiagnose most of them. And on MPS `vram_gb` is a unified-memory
    # heuristic (RAM/2), not a dedicated pool to compare against.
    from services.engine_routing import under_provisioned_vram

    if under_provisioned_vram(_caps, min_vram_gb):
        return common + (
            f"{device_name or 'this GPU'} has {vram_gb:.1f} GB of VRAM and "
            f"this engine wants about {min_vram_gb:.0f} GB — generations here "
            f"are slow enough to hit the limit even with nothing else loaded. "
            f"The durable fix is a lighter engine (OmniVoice GGUF and "
            f"Supertonic-3 are tuned for small/no GPU) or shorter text; "
            f"Flush caches / Unload the resident model (top toolbar or "
            f"Model Catalogue) frees what little headroom there is. (Raise "
            f"the compute-time budget in Settings → Performance & Device if "
            f"you'd rather let long "
            f"generations run.)"
        )
    return common + (
        "most often the GPU is VRAM-starved (a resident model and this job "
        "contend for memory). For a durable fix, Flush caches / Unload the "
        "resident model (top toolbar or Model Catalogue) before retrying, "
        "try shorter text, a lighter engine, or set the engine to CPU in "
        "Model Catalogue. (Raise the compute-time budget in "
        "Settings → Performance & Device for very "
        "long single generations.)"
    )


# ── Watermark pool (#1169 load, split out in #1190) ──────────────────────
# AudioSeal's generator is loaded with `AudioSeal.load_generator(...)` and
# never moved to an accelerator: `embed_watermark` is CPU work on CPU tensors.
# Running it on the GPU pool therefore reserves a *GPU* worker for a job that
# uses no VRAM — and since #1169 routed every producer (including per-chunk
# stream previews) through mark_synthetic, on an 8 GB host (exactly 1 GPU
# worker) each watermark embed serialized directly ahead of the next generate,
# doubling the effective queue depth of a streamed multi-chunk render.
# Giving it its own tiny pool removes that head-of-line blocking with no VRAM
# risk, because the work was never on the device to begin with.
_WATERMARK_STOP = object()


class _WatermarkExecutor(Executor):
    """Single daemon worker with a bounded shutdown contract.

    ``ThreadPoolExecutor`` uses non-daemon workers that Python joins at exit,
    so ``wait=False`` still delays process exit while ``wait=True`` can hang
    lifespan teardown forever. AudioSeal loading is not cooperatively
    cancellable; a daemon worker plus a bounded join is the only thread-based
    contract that both preserves in-process model warm-up and guarantees exit.
    """

    def __init__(self) -> None:
        self._items: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._shutdown = False
        self._thread: threading.Thread | None = None

    def submit(self, fn, /, *args, **kwargs) -> Future:
        future: Future = Future()
        with self._lock:
            if self._shutdown:
                raise RuntimeError("cannot schedule new futures after shutdown")
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._run,
                    name="watermark_0",
                    daemon=True,
                )
                self._thread.start()
            self._items.put((future, fn, args, kwargs))
        return future

    def _run(self) -> None:
        while True:
            item = self._items.get()
            if item is _WATERMARK_STOP:
                return
            future, fn, args, kwargs = item
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(fn(*args, **kwargs))
            except (Exception, SystemExit, KeyboardInterrupt) as exc:
                future.set_exception(exc)

    def is_stopped(self) -> bool:
        """Whether shutdown has completed and this executor can be replaced."""
        with self._lock:
            return self._shutdown and (
                self._thread is None or not self._thread.is_alive()
            )

    def is_shutdown(self) -> bool:
        with self._lock:
            return self._shutdown

    def shutdown(
        self,
        wait: bool = True,
        *,
        cancel_futures: bool = False,
        timeout: float | None = None,
    ) -> bool:
        with self._lock:
            self._shutdown = True
            thread = self._thread
            if cancel_futures:
                while True:
                    try:
                        item = self._items.get_nowait()
                    except queue.Empty:
                        break
                    if item is not _WATERMARK_STOP:
                        item[0].cancel()
            self._items.put(_WATERMARK_STOP)
        if wait and thread is not None:
            thread.join(timeout=timeout)
        return thread is None or not thread.is_alive()


_watermark_pool_singleton: "_WatermarkExecutor | None" = None
_watermark_pool_lock = threading.Lock()
_watermark_pool_accepting = True


def begin_watermark_pool_lifecycle() -> None:
    """Open watermark submissions for a newly-started app lifespan."""
    global _watermark_pool_accepting, _watermark_pool_singleton
    with _watermark_pool_lock:
        if (
            _watermark_pool_singleton is not None
            and _watermark_pool_singleton.is_stopped()
        ):
            _watermark_pool_singleton = None
        _watermark_pool_accepting = (
            _watermark_pool_singleton is None
            or not _watermark_pool_singleton.is_shutdown()
        )


def get_watermark_pool() -> _WatermarkExecutor:
    """Dedicated 1-worker pool for provenance marking. Built lazily so hosts
    with watermarking disabled never spawn the thread.

    The executor is captured and returned UNDER the lock: reading the global
    again after an unlocked null-check could race shutdown_watermark_pool's
    reset and hand out None (CodeRabbit, PR #1577)."""
    global _watermark_pool_accepting, _watermark_pool_singleton
    with _watermark_pool_lock:
        if not _watermark_pool_accepting:
            if (
                _watermark_pool_singleton is not None
                and _watermark_pool_singleton.is_stopped()
            ):
                _watermark_pool_singleton = None
                _watermark_pool_accepting = True
            else:
                raise RuntimeError("watermark executor is shutting down")
        if (
            _watermark_pool_singleton is not None
            and _watermark_pool_singleton.is_stopped()
        ):
            _watermark_pool_singleton = None
        if _watermark_pool_singleton is None:
            _watermark_pool_singleton = _WatermarkExecutor()
        return _watermark_pool_singleton


def shutdown_watermark_pool(*, timeout: float = 20.0) -> None:
    """Drain the watermark pool at app shutdown (PR #1577).

    Refuse queued work and wait for the active operation: Python cannot kill
    a thread inside AudioSeal loading, so returning early would let model
    initialization continue during interpreter teardown. The draining pool
    remains published until its worker stops, preventing concurrent producers
    from creating a replacement that escapes this shutdown. A process that
    keeps running after lifespan shutdown (the test suite does exactly this)
    gets a fresh pool once the old worker has actually stopped."""
    global _watermark_pool_accepting, _watermark_pool_singleton
    with _watermark_pool_lock:
        _watermark_pool_accepting = False
        pool = _watermark_pool_singleton
    if pool is not None:
        stopped = pool.shutdown(
            wait=True,
            cancel_futures=True,
            timeout=max(0.0, float(timeout)),
        )
        if stopped:
            with _watermark_pool_lock:
                if _watermark_pool_singleton is pool:
                    _watermark_pool_singleton = None
        else:
            logger.warning(
                "Watermark worker exceeded the %.1fs shutdown deadline; "
                "abandoning its daemon thread",
                timeout,
            )


model = None  # type: ignore
_model_lock = asyncio.Lock()

#: Process-wide exclusion for a cold TTS load, whichever route reached it
#: (#1417, #2394).
#:
#: `_model_lock` cannot be that lock on its own: it is an asyncio.Lock bound
#: to the server loop, and the inline pool-worker path arrives on a bootstrap
#: loop from another thread, where awaiting it raises "is bound to a different
#: event loop" (#1417). So the exclusion is a threading.Lock, which is
#: loop-agnostic — but it must be taken on BOTH routes, not one.
#:
#: It used to be taken only by the inline pool-worker path, under the belief
#: that `_model_lock` covered the other one. The two are disjoint: a
#: `preload_model()` (or server-loop `get_model()`) holds `_model_lock` and
#: runs the load IN THE POOL, while a generate reaching
#: `OmniVoiceBackend._ensure_loaded()` on a second pool worker holds only this
#: lock. On a CUDA host the pool has up to four workers (#567), so the second
#: route saw `model is None` — the preload had not finished — took this free
#: lock, and ran `VoiceStudio.from_pretrained` CONCURRENTLY with the preload's.
#: Two overlapping native loads in one process is precisely what Windows
#: answers with 0xC0000005 ("exit code -1073741819"), which is what #2394
#: reported 16 s after startup while a background preload was in flight.
#: #1669 is the same class on the ASR side.
#:
#: An RLock, not a Lock: exclusion is the point, but a future re-entrant path
#: must degrade to today's behaviour rather than wedge every later load on a
#: lock this thread already holds.
_model_load_thread_lock = threading.RLock()
#: Thread ident of the cold load currently inside ``_model_load_thread_lock``
#: (#4768). A guarded pool job abandoned at its budget while it owns the load
#: (a generate that reached the inline cold-load route) keeps the lock until
#: the native call ends; marking that load abandoned lets every later caller
#: fail at once with "restart the backend" instead of queueing behind it for a
#: whole load budget and then being told to check its network.
_load_lock_owner: "object | None" = None
#: The guarded pool job running on this thread, if any; owner token for a load.
_guarded_job_tls = threading.local()
#: Makes "owner leaves" and "owner abandoned" one ordering, so a verdict
#: published as the owner exits can never outlive it.
_load_owner_lock = threading.Lock()
_last_used = time.time()
# Idle timeout is resolved per-tick in _resolve_idle_timeout() (MM2-05) from
# prefs/env/core.config — no module-level duplicate of IDLE_TIMEOUT_SECONDS.

# ── Loading sub-stage tracker ────────────────────────────────────────
# Updated by _load_model_sync() so get_model_status() can report
# granular progress to the frontend pill.
_loading_detail: dict = {
    "sub_stage": None,   # importing | loading_weights | compiling | ready | error
    "detail": "",        # human-readable description
    "error": None,       # error message string if failed
    "progress": None,    # 0-100 percentage (None = indeterminate)
}

def _configure_rocm_if_needed(torch):
    """Auto-set HSA_OVERRIDE_GFX_VERSION for AMD GPUs on ROCm.

    ROCm-enabled PyTorch reports `torch.cuda.is_available() == True` but
    some consumer AMD GPUs have GFX IDs the installed build wasn't compiled
    for. Setting HSA_OVERRIDE_GFX_VERSION lets them run with the closest
    supported architecture.

    The override is applied **only when the native gfx is genuinely absent
    from this build's arch list**. Newer ROCm wheels support parts that used
    to need remapping (gfx1151/Strix Halo is native from ROCm 7.x), and
    overriding a natively-supported GPU forces it onto foreign kernels for no
    reason — so the map is a fallback, not an unconditional rewrite.
    """
    if sys.platform == "win32":
        return  # Windows uses AMD's exact native matrix, never Linux HSA remaps.
    from core.device_caps import (
        build_arch_list,
        hsa_override_for,
        rocm_override_target,
    )

    if os.environ.get("HSA_OVERRIDE_GFX_VERSION"):
        return  # User already set it manually
    try:
        # Only ROCm builds take an HSA override. Decided from the build, not
        # from the marketing name, which says nothing about the runtime.
        if not getattr(getattr(torch, "version", None), "hip", None):
            return
        device_name = torch.cuda.get_device_name(0)
        props = torch.cuda.get_device_properties(0)
        gcn_arch = getattr(props, "gcnArchName", "") or ""
        gfx_id = gcn_arch.split(":")[0].strip().lower()
        if not gfx_id.startswith("gfx"):
            return
        arch_list = {a.split(":")[0].strip().lower() for a in build_arch_list(torch)}
        if not arch_list:
            # Metadata unavailable — an UNKNOWN build, not a confirmed
            # mismatch. Remapping on a guess could push a natively-supported
            # GPU onto foreign kernels, so fail open and change nothing.
            logger.debug(
                "ROCm: no arch list from this torch build; leaving "
                "HSA_OVERRIDE_GFX_VERSION unset for %s (%s)", device_name, gfx_id,
            )
            return
        if gfx_id in arch_list:
            logger.info("ROCm: %s (%s) is natively supported by this build; "
                        "no HSA_OVERRIDE_GFX_VERSION needed", device_name, gfx_id)
            return
        # Derived from what this wheel ships, so a card newer than any table
        # still gets the closest same-family target (#3418).
        target = rocm_override_target(gfx_id, arch_list)
        if not target:
            # No architecture this build ships can run the card: setting the
            # override would only change WHICH kernel is missing. Leave it
            # unset so check_device_compatibility() reports the real mismatch
            # and the CPU fallback engages.
            logger.warning(
                "ROCm: %s (%s) is unsupported by this build and no same-family "
                "target is available — not setting HSA_OVERRIDE_GFX_VERSION.",
                device_name, gfx_id,
            )
            return
        override = hsa_override_for(target)
        os.environ["HSA_OVERRIDE_GFX_VERSION"] = override
        logger.info("ROCm: auto-set HSA_OVERRIDE_GFX_VERSION=%s (%s) for %s (%s)",
                    override, target, device_name, gfx_id)
    except Exception as e:
        logger.debug("ROCm GFX auto-config skipped: %s", e)


def _rocm_arch_remedy(device_arch: str, arch_list) -> str:
    """What a Linux ROCm user can do about an architecture this build lacks.

    ``HSA_OVERRIDE_GFX_VERSION`` is only suggested toward a same-family target
    the build actually ships, with the exact value. Generic "11.0.0" advice made
    RDNA4 owners (gfx1200/gfx1201, #3418) remap onto RDNA3 kernels, which cannot
    run on gfx12 at all.
    """
    from core.device_caps import gfx_generation, hsa_override_for, same_generation_targets

    install = (
        f"Install a ROCm PyTorch build that lists {device_arch}: "
        "OMNIVOICE_TORCH_VARIANT=rocm setup installs torch 2.10.0 from the "
        "rocm7.1 index, which includes gfx1200/gfx1201 (RX 9000 series)."
    )
    if "HSA_OVERRIDE_GFX_VERSION" in device_arch:
        return "Remove or correct HSA_OVERRIDE_GFX_VERSION, or " + install[0].lower() + install[1:]
    siblings = same_generation_targets(device_arch, arch_list)
    if not siblings:
        return (
            f"No HSA_OVERRIDE_GFX_VERSION remap can help: this build has no "
            f"gfx{gfx_generation(device_arch)}xx target. " + install
        )
    target = siblings[-1]
    return (
        f"{install} As an unsupported workaround, HSA_OVERRIDE_GFX_VERSION="
        f"{hsa_override_for(target)} runs it on the {target} kernels."
    )


def check_device_compatibility():
    """Check if PyTorch supports the current GPU's architecture.

    Returns (compatible, warning_message). Compatible is True if OK or
    no discrete GPU is present. The arch comparison itself lives in
    ``core.device_caps.arch_unsupported()`` — shared with the probe, and
    CUDA/ROCm-aware (a ROCm build lists ``gfx…``, not ``sm_…`` — #1228).
    """
    from core.device_caps import arch_unsupported, gpu_probe_skipped

    # CPU was chosen: no GPU is used, and asking CUDA would initialise the
    # driver that choice avoids (/system/notifications polls this, #4006).
    if gpu_probe_skipped():
        return True, None
    torch = _lazy_torch()
    if not torch.cuda.is_available():
        return True, None
    mismatch = arch_unsupported(torch)
    if mismatch is None:
        from core.gpu_self_test import failure_warning

        warning = failure_warning()
        return warning is None, warning
    device_arch, arch_list = mismatch
    try:
        device_name = torch.cuda.get_device_name(0)
    except Exception:
        device_name = "GPU"
    if getattr(getattr(torch, "version", None), "hip", None) is not None:
        if sys.platform == "win32":
            return False, (
                f"{device_name} ({device_arch}) is not supported by this Windows HIP "
                "build. Check AMD's exact Windows GPU/driver/wheel matrix or select "
                "CPU. HSA architecture remapping is not a supported Windows remedy."
            )
        return False, (
            f"{device_name} ({device_arch}) is not supported by this ROCm "
            f"PyTorch build. Supported architectures: {', '.join(arch_list)}. "
            + _rocm_arch_remedy(device_arch, arch_list)
        )
    from core.device_caps import is_legacy_nvidia_arch, legacy_nvidia_advice

    if is_legacy_nvidia_arch(device_arch):
        return False, legacy_nvidia_advice(device_name, device_arch)
    return False, (
        f"{device_name} ({device_arch}) is not supported by this PyTorch build. "
        f"Supported architectures: {', '.join(arch_list)}. "
        f"Install a build that covers it: pip install --force-reinstall torch "
        f"--index-url https://download.pytorch.org/whl/cu128"
    )


def get_best_device():
    """Detect the best available compute device.

    Priority: CUDA/ROCm > Intel XPU > DirectML > MPS > CPU

    The *family* decision delegates to ``core.device_caps.detect_host_caps()``
    (the single source of truth) so the probe and this loader can never
    disagree. This function keeps the side-effects the probe deliberately
    avoids: the ROCm ``HSA_OVERRIDE_GFX_VERSION`` env override and the
    DirectML device-string return (DirectML is not a torch device family, so
    the probe reports it as ``cpu`` — we still resolve the real device string
    here for Windows DirectML users). The string contract is unchanged:
    ``"cuda"`` / ``"xpu"`` / a DirectML device string / ``"mps"`` / ``"cpu"``.
    """
    from core.device_caps import detect_host_caps

    caps = detect_host_caps()
    # An explicit CPU choice (Settings, OMNIVOICE_DEVICE=cpu, or the failure
    # screen's Restart on CPU after a graphics driver crash) means CPU, decided
    # before any GPU runtime is touched: on a DirectML host the branch below
    # would otherwise land on the same driver again. The probe skipped GPUs too.
    if getattr(caps, "requested_family", None) == "cpu":
        return "cpu"
    torch = _lazy_torch()
    family = caps.family

    # ── NVIDIA CUDA or AMD ROCm (both present through torch.cuda) ─────
    if family in ("cuda", "rocm"):
        _configure_rocm_if_needed(torch)
        compatible, warning = check_device_compatibility()
        if not compatible:
            logger.warning(warning)
            # #756: the GPU's compute capability isn't in this torch build's arch
            # list, so CUDA kernels can't launch ("no kernel image is available
            # for execution") — every generate would 500. Too-old (Pascal sm_61)
            # and too-new (Blackwell sm_120 on pre-cu128 wheels) both land here.
            # Fall back to CPU so the app WORKS (slowly) instead of dead-ending;
            # OMNIVOICE_FORCE_CUDA=1 overrides for users who installed a matching
            # torch and know the arch_list probe is wrong for their setup.
            if not _env_flag("OMNIVOICE_FORCE_CUDA"):
                logger.warning(
                    "Falling back to CPU: this GPU is unsupported by the installed "
                    "PyTorch build (set OMNIVOICE_FORCE_CUDA=1 to force CUDA anyway)."
                )
                return "cpu"
        return "cuda"

    # ── Intel Arc / discrete GPU via IPEX ────────────────────────────
    if family == "xpu":
        # main.py installs this at startup; repeat (idempotent) for processes
        # that load models without main.py, e.g. the OmniVoice subprocess.
        from core.xpu_compat import patch_xpu_mem_get_info

        patch_xpu_mem_get_info(torch)
        try:
            logger.info("Using Intel XPU device: %s", torch.xpu.get_device_name(0))
        except Exception:
            logger.info("Using Intel XPU device")
        return "xpu"

    # ── Apple Silicon MPS ────────────────────────────────────────────
    # Checked BEFORE DirectML to mirror the probe's family-priority order
    # (cuda > rocm > xpu > mps; DirectML is not a torch family) so the loader
    # and detect_host_caps() never disagree on a host that somehow exposes both.
    if family == "mps":
        return "mps"

    # ── DirectML — universal Windows GPU (probe reports this as "cpu") ─
    # Reached only when no torch family was detected (family == "cpu"), which is
    # exactly the DirectML case — the probe classifies DirectML hosts as cpu.
    if family == "cpu":
        try:
            import torch_directml
            if torch_directml.device_count() > 0:
                logger.info("Using DirectML device (GPU %d)", 0)
                return str(torch_directml.device(0))
        except ImportError:
            # DirectML is optional; an absent package leaves CPU available.
            pass

    # Other families need an explicitly compatible loader (e.g. NPU sidecars).
    return "cpu"

_COMPILE_ERR_MODULE_PREFIXES = ("torch._dynamo", "torch._inductor", "torch.fx", "triton")
_COMPILE_ERR_TB_MARKERS = ("/_dynamo/", "/_inductor/", "/triton/", "torch/fx/")
_COMPILE_ERR_MSG_MARKERS = (
    "dynamo", "inductor", "triton", "cudagraph",
    "symbolically trace", "torch.compile", "fx graph",
)


def _is_compile_runtime_failure(exc: BaseException) -> bool:
    """True when an exception originates in the torch.compile stack (Dynamo /
    Inductor / Triton / FX / CUDA-graph trees) rather than in the model itself.

    #278: an independent compile-stack failure can surface during generation
    as an AssertionError out of torch/_inductor/cudagraph_trees.py. An
    architecture missing from the running torch build's arch list is rejected
    earlier by should_torch_compile(), before this runtime fallback applies.

    The Dynamo error about FX symbolically tracing a dynamo-optimized function
    (quoted in #278) is raised on any device, CPU included. It is a compile-stack
    error, so this function reports it as a compile failure and the eager retry
    happens, but it says nothing about whether the GPU architecture is supported.
    Walks the exception chain and checks (a) the exception type's module,
    (b) the message, (c) the traceback file paths — the cudagraph case is a
    bare AssertionError, so the traceback check is load-bearing.
    """
    from services.inference_cancellation import InferenceCancelled
    if isinstance(exc, InferenceCancelled):
        return False  # stopped on request; a retry would render it again
    import traceback as _tb

    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        mod = type(cur).__module__ or ""
        if mod.startswith(_COMPILE_ERR_MODULE_PREFIXES):
            return True
        msg = str(cur).lower()
        if any(marker in msg for marker in _COMPILE_ERR_MSG_MARKERS):
            return True
        try:
            for frame in _tb.extract_tb(cur.__traceback__):
                filename = (frame.filename or "").replace("\\", "/")
                if any(marker in filename for marker in _COMPILE_ERR_TB_MARKERS):
                    return True
        except Exception as traceback_scan_error:
            logging.debug(
                "Skipping traceback marker scan while classifying compile runtime failure: %s",
                traceback_scan_error,
            )
        # Follow the chain, honoring `raise ... from None` (the eager-retry
        # path suppresses the original compile error so a genuine eager
        # failure isn't misclassified as a compile failure).
        if cur.__cause__ is not None:
            cur = cur.__cause__
        elif not cur.__suppress_context__:
            cur = cur.__context__
        else:
            cur = None
    return False


def _install_compile_fallback(_model) -> None:
    """Wrap ``model.generate`` so a torch.compile failure at inference time
    falls back to the eager (uncompiled) model instead of failing the
    generation (#278).

    All TTS paths (generate, archetype previews, dub, stream, batch) funnel
    through ``model.generate``, so this is the single choke point. On a
    compile-stack failure we: log a clear warning, restore the eager module
    (``OptimizedModule._orig_mod``), disable compile for the rest of the
    session via ``engine_env.mark_compile_runtime_failure``, reset dynamo
    state, and retry the call once eagerly. Non-compile errors (real OOM,
    validation, …) propagate unchanged — fully backward compatible for users
    whose torch.compile works.
    """
    orig_generate = _model.generate

    def _generate_with_compile_fallback(*args, **kwargs):
        try:
            return orig_generate(*args, **kwargs)
        except Exception as exc:
            compiled = getattr(_model, "llm", None)
            eager = getattr(compiled, "_orig_mod", None)
            if eager is None or not _is_compile_runtime_failure(exc):
                raise
            logger.warning(
                "torch.compile runtime failure during generation (%s: %s) — "
                "falling back to the eager model and disabling torch.compile "
                "for this session. Generation is being retried without it.",
                type(exc).__name__, exc,
            )
            from services import engine_env
            engine_env.mark_compile_runtime_failure(f"{type(exc).__name__}: {exc}")
            _model.llm = eager
            try:
                torch = _lazy_torch()
                torch._dynamo.reset()
            except Exception as reset_exc:
                logger.debug(
                    "Non-fatal: failed to reset torch._dynamo state after compile failure (%s: %s). "
                    "Continuing with eager fallback.",
                    type(reset_exc).__name__,
                    reset_exc,
                )
            try:
                return orig_generate(*args, **kwargs)
            except Exception as eager_exc:
                # `from None` so a genuine eager failure (e.g. a real OOM)
                # isn't chained to — and misclassified as — the compile error.
                raise eager_exc from None

    _model.generate = _generate_with_compile_fallback


# ── FlashInfer runtime fallback (upstream k2-fsa port) ──────────────────────


def _is_flashinfer_runtime_failure(exc: BaseException) -> bool:
    """True when an exception originates in the FlashInfer fast path (the
    flashinfer package, our omnivoice_flashinfer patch module, or CUDA-graph
    capture/replay) rather than in the model or the request itself. Same
    chain/traceback walk as ``_is_compile_runtime_failure``."""
    from services.inference_cancellation import InferenceCancelled
    if isinstance(exc, InferenceCancelled):
        return False  # stopped on request; a retry would render it again
    import traceback as _tb

    tb_markers = ("/flashinfer/", "omnivoice_flashinfer")
    msg_markers = ("flashinfer", "cuda graph", "cudagraph")
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        mod = type(cur).__module__ or ""
        if mod.startswith("flashinfer"):
            return True
        msg = str(cur).lower()
        if any(marker in msg for marker in msg_markers):
            return True
        try:
            for frame in _tb.extract_tb(cur.__traceback__):
                filename = (frame.filename or "").replace("\\", "/")
                if any(marker in filename for marker in tb_markers):
                    return True
        except Exception:
            pass
        if cur.__cause__ is not None:
            cur = cur.__cause__
        elif not cur.__suppress_context__:
            cur = cur.__context__
        else:
            cur = None
    return False


def _unapply_flashinfer(_model) -> None:
    """Restore the standard execution path on a FlashInfer-patched model.

    ``apply_flashinfer`` works entirely through *instance-level* state —
    MethodType-bound ``forward``/``_generate_iterative`` overrides and
    ``_fi_*`` attributes — so deleting those attributes restores the class
    implementations exactly. The attention implementation is restored to the
    one captured before apply (``_fi_orig_attn_impl`` — could be
    flash_attention_2, not just sdpa), and use_cache is re-enabled."""
    llm = getattr(_model, "llm", None)
    orig_attn = getattr(_model, "_fi_orig_attn_impl", None) or "sdpa"
    if llm is not None:
        for module in llm.modules():
            if "forward" in vars(module):
                del module.forward
            for attr in ("_fi_w_qkv", "_fi_qkv_split", "_fi_rope_theta", "_fi_w_gate_up"):
                if attr in vars(module):
                    delattr(module, attr)
        try:
            llm.set_attn_implementation(orig_attn)
        except Exception:
            logger.exception(
                "failed to restore %s attention after FlashInfer", orig_attn
            )
        llm.config.use_cache = True
    for attr in (
        "_fi_orig_attn_impl",
        "_generate_iterative",
        "_fi_runner",
        "_fi_graph_cache",
        "_fi_enable_cuda_graph",
        "_fi_graph_buckets",
        "_fi_overhead_budget",
    ):
        if attr in vars(_model):
            delattr(_model, attr)


def _install_flashinfer_fallback(_model) -> None:
    """Wrap ``model.generate`` so a FlashInfer failure at inference time falls
    back to the standard path instead of failing the generation — the same
    contract as ``_install_compile_fallback`` (#278): an optimization must
    never turn a working generation into an error."""
    orig_generate = _model.generate

    def _generate_with_flashinfer_fallback(*args, **kwargs):
        try:
            return orig_generate(*args, **kwargs)
        except Exception as exc:
            if not _is_flashinfer_runtime_failure(exc):
                raise
            logger.warning(
                "FlashInfer runtime failure during generation (%s: %s) — "
                "restoring the standard path and disabling FlashInfer for "
                "this session. Generation is being retried without it.",
                type(exc).__name__, exc,
            )
            from services import engine_env
            engine_env.mark_flashinfer_runtime_failure(
                f"{type(exc).__name__}: {exc}"
            )
            # Unapply BEFORE exposing the eager path: while the teardown
            # mutates modules, _model.generate still routes through the
            # thread-affinity wrapper, so a concurrent render queues behind
            # this call instead of racing the half-restored model (Greptile,
            # #1565 round 2). Only a fully restored model is published.
            _unapply_flashinfer(_model)
            _model.generate = orig_generate
            try:
                return orig_generate(*args, **kwargs)
            except Exception as plain_exc:
                # `from None`: a genuine standard-path failure must not be
                # chained to — and misread as — the FlashInfer error.
                raise plain_exc from None

    _model.generate = _generate_with_flashinfer_fallback


# ── #315: thread affinity for cudagraph-compiled models ─────────────────────
# `torch.compile(mode="reduce-overhead")` captures CUDA graphs, and captured
# graph state is **thread-local** (torch/_inductor/cudagraph_trees keys its
# tree manager off the capturing thread). The `_gpu_pool` runs up to
# `_GPU_WORKER_CAP` threads, so render #1 captures the graph on worker A and a
# later render dispatched to worker B replays against mismatched cudagraph
# state — silently corrupting the audio (static / slowed playback, no
# exception, so the #278 eager fallback never fires). Fix: every call into a
# cudagraph-compiled model executes on ONE dedicated thread; uncompiled
# models (CPU / MPS / Windows-no-Triton / compile-disabled) keep the full pool.

_TORCH_COMPILE_MODE = "reduce-overhead"
# Compile modes that enable CUDA graphs under the hood — these need the
# single-thread affinity below. "default" / "max-autotune-no-cudagraphs"
# would not.
_CUDAGRAPH_COMPILE_MODES = frozenset({"reduce-overhead", "max-autotune"})

_GRAPH_CAPTURE_FLOOR = (8, 0)
_GRAPH_CAPTURE_OVERRIDE = "OMNIVOICE_FORCE_CUDAGRAPH"


def _resolved_compile_mode(requested: str = _TORCH_COMPILE_MODE) -> str:
    """Choose graph capture only when the active CUDA device is known suitable."""
    if requested not in _CUDAGRAPH_COMPILE_MODES:
        return requested

    override = os.getenv(_GRAPH_CAPTURE_OVERRIDE, "").strip().casefold()
    if override in {"yes", "1", "on", "true"}:
        logger.warning(
            "%s keeps compile mode %r; CUDA graph safety has not been established for this adapter.",
            _GRAPH_CAPTURE_OVERRIDE, requested,
        )
        return requested

    torch_runtime = sys.modules.get("torch")
    if torch_runtime is None:
        return requested
    try:
        cuda = torch_runtime.cuda
        if not cuda.is_available():
            return requested
        compute_level = tuple(cuda.get_device_capability(0))
    except Exception as probe_error:
        logger.debug("CUDA capability lookup did not complete: %s", probe_error, exc_info=True)
        return requested

    if compute_level >= _GRAPH_CAPTURE_FLOOR:
        return requested
    try:
        adapter = str(cuda.get_device_name(0))
    except Exception:
        adapter = "unnamed CUDA adapter"
    sm_tag = f"sm_{compute_level[0]}{compute_level[1]}"
    floor_tag = f"sm_{_GRAPH_CAPTURE_FLOOR[0]}{_GRAPH_CAPTURE_FLOOR[1]}"
    logger.info(
        "%s reports %s, below the %s CUDA-graph floor. Using torch.compile mode 'default' "
        "so kernels stay compiled without capture; %s=1 opts back into %r.",
        adapter, sm_tag, floor_tag, _GRAPH_CAPTURE_OVERRIDE, requested,
    )
    return "default"

_compiled_inference_executor: "ThreadPoolExecutor | None" = None
_compiled_inference_thread_ident: "int | None" = None


def _get_compiled_inference_executor() -> ThreadPoolExecutor:
    """The single-thread executor that owns ALL inference on a compiled model.

    Created lazily the first time a model is compiled with a cudagraph mode;
    reused across model reloads (idle unload → reload keeps the same thread,
    which is fine — a fresh compile simply captures its graphs there too).
    The worker is spun up eagerly so its thread ident is known for the
    re-entrancy guard in `_install_compile_thread_affinity`.
    """
    global _compiled_inference_executor, _compiled_inference_thread_ident
    if _compiled_inference_executor is None:
        _compiled_inference_executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="compiled-infer",
        )
        _compiled_inference_thread_ident = _compiled_inference_executor.submit(
            threading.get_ident
        ).result()
    return _compiled_inference_executor


def _install_compile_thread_affinity(_model) -> None:
    """Pin every ``model.generate`` call to the dedicated compile thread (#315).

    Wraps ``model.generate`` (the single choke point all TTS paths funnel
    through — generate, archetype previews, dub, stream, batch) so the call
    body always runs on `_get_compiled_inference_executor()`'s one thread.
    That makes the thread that *captures* the CUDA graph on the first render
    and the thread that *replays* it on every later render the same thread,
    deterministically, regardless of which `_gpu_pool` worker dispatched it.

    Installed AFTER `_install_compile_fallback`, so the call-time order is:
    caller thread → hop to the dedicated thread → eager-fallback wrapper →
    real generate (the #278 classification/retry also runs on the dedicated
    thread, with native tracebacks). The hop is a no-op when already on the
    dedicated thread — a 1-worker executor submitting to itself would
    deadlock, so the re-entrancy guard is load-bearing.
    """
    executor = _get_compiled_inference_executor()
    inner_generate = _model.generate

    def _generate_on_compile_thread(*args, **kwargs):
        if threading.get_ident() == _compiled_inference_thread_ident:
            return inner_generate(*args, **kwargs)
        return _run_on_compile_thread(executor, inner_generate, args, kwargs)

    _model.generate = _generate_on_compile_thread


class CompiledInferenceAbandoned(RuntimeError):
    """A generate given up on at its budget still occupies the compile thread
    (#4705).

    Every generate on a compiled (or FlashInfer) model runs on ONE dedicated
    thread. Abandoning a job stops the wait, not the native call, so the
    thread stays busy until that render ends on its own. Before this, each
    later generate queued behind it, used up its own budget without
    starting, and was reported as a lock wedge ("abandoned after 300s
    without doing any work") until the backend was restarted.
    """


#: The compile-thread future of a generate whose caller abandoned it while it
#: was running; cleared by its own done-callback when the render finally ends.
_compiled_abandoned_future: "Future | None" = None
_compiled_abandoned_lock = threading.Lock()
_COMPILE_WAIT_SLICE_S = 0.05
#: pool-thread ident -> the compile-thread future it is waiting on WHILE that
#: future runs. Its own stack is parked in a wait, but the work is running on
#: the compile thread, so a timeout must not be reported as a lock wedge.
_COMPILE_THREAD_DELEGATES: dict = {}


def _compile_thread_abandoned() -> bool:
    fut = _compiled_abandoned_future
    return fut is not None and not fut.done()


def _compile_thread_abandoned_error() -> CompiledInferenceAbandoned:
    from core.failure import COMPILED_INFERENCE_ABANDONED_MESSAGE

    return CompiledInferenceAbandoned(COMPILED_INFERENCE_ABANDONED_MESSAGE)


def _mark_compile_thread_abandoned(cf: Future) -> None:
    global _compiled_abandoned_future
    with _compiled_abandoned_lock:
        # A render that already ended holds nothing. Publishing it anyway could
        # replace a NEWER abandoned render's marker, and its own done-callback
        # would then clear that marker while the newer render still runs.
        if cf.done():
            return
        _compiled_abandoned_future = cf

    def _clear(done: Future) -> None:
        global _compiled_abandoned_future
        with _compiled_abandoned_lock:
            if _compiled_abandoned_future is done:
                _compiled_abandoned_future = None
        logger.info("The abandoned generation on the compile thread has "
                    "finished; generation is available again (#4705).")

    cf.add_done_callback(_clear)  # runs at once if it already finished


def _run_on_compile_thread(executor, fn, args, kwargs):
    """Hop ``fn`` to the compile thread, without inheriting an abandoned job.

    * Refuses at once while an abandoned generate still holds the thread.
    * While queued behind another render, the calling pool job's execution
      clock is paused, so a healthy queue is not charged as a wedge.
    * A job whose caller gives up while it is queued leaves the queue; one
      that is already running marks the thread as held by an abandoned job,
      then keeps waiting exactly as before so its inputs stay alive.
    """
    if _compile_thread_abandoned():
        raise _compile_thread_abandoned_error()
    from concurrent.futures import wait as _wait_futures
    from services.inference_cancellation import current_cancellation

    cancellation = current_cancellation()
    me = threading.get_ident()

    def _render_for_caller():
        _progress_owner.ident = me
        try:
            if cancellation is None:
                return fn(*args, **kwargs)
            with cancellation.activate():
                return fn(*args, **kwargs)
        finally:
            _progress_owner.ident = None

    cf = executor.submit(_render_for_caller)
    pause = _ExecutionClockPause()
    try:
        while True:
            done, _ = _wait_futures([cf], timeout=_COMPILE_WAIT_SLICE_S)
            if done:
                break
            if cf.running():
                pause.resume()
                _COMPILE_THREAD_DELEGATES[me] = cf
                if cancellation is not None and cancellation.cancelled.is_set():
                    _mark_compile_thread_abandoned(cf)
                    break
                continue
            # Still queued behind another render.
            if _compile_thread_abandoned() and cf.cancel():
                raise _compile_thread_abandoned_error()
            if (cancellation is not None and cancellation.cancelled.is_set()
                    and cf.cancel()):
                raise RuntimeError("Inference request was cancelled before execution")
    finally:
        pause.resume()
    try:
        return cf.result()
    finally:
        _COMPILE_THREAD_DELEGATES.pop(me, None)


def _set_loading(sub_stage: str, detail: str = "", error: str | None = None, progress: float | None = None):
    """Update the loading detail dict atomically."""
    _loading_detail["sub_stage"] = sub_stage
    _loading_detail["detail"] = detail
    _loading_detail["error"] = error
    _loading_detail["progress"] = progress
    # Model state is a declared real-time event. Emit only at these explicit
    # lifecycle transitions; high-frequency Hugging Face byte progress updates
    # write the dict directly and remain covered by the active one-second poll.
    try:
        from core import event_bus

        event_bus.emit("model_status", {"sub_stage": sub_stage})
    except Exception:
        logger.debug("Could not publish model status", exc_info=True)


def _env_flag(name: str, default: bool = False) -> bool:
    try:
        raw_setting = os.environ[name]
    except KeyError:
        return default
    normalized = raw_setting.casefold().strip()
    truth_table = dict.fromkeys(("1", "true", "yes", "on"), True)
    return bool(truth_table.get(normalized))


def should_preload_tts_asr() -> bool:
    """Report whether startup should also prepare PyTorch Whisper.

    The opt-in default protects Apple Silicon from filling unified memory with
    TTS and ASR together, which can leave the desktop waiting indefinitely at
    model startup. Recognition engines remain available through lazy loading.
    """
    from services.asr_switch import asr_enabled, tts_asr_preload_requested

    return tts_asr_preload_requested() and asr_enabled()


def _is_incomplete_cache_error(exc: BaseException) -> bool:
    """True when `exc` is the truncated-HF-cache class (#352 / #581 / #1273).

    transformers raises an OSError when the on-disk snapshot has config and
    tokenizer files but no weight shard — the signature of an interrupted
    download. We match on the message (stable across transformers 4.x/5.x)
    rather than the error type, since the same OSError type covers unrelated
    I/O failures.

    Missing weights have two wordings, and this used to match only the first, so a
    half-written repo whose *subfolder* failed to load (#1273:
    "Error no file named model.safetensors, … found in directory
    …/snapshots/<rev>/audio_tokenizer") got neither the automatic repair nor
    an actionable message — just a raw 500. Missing feature-extractor config
    uses a third wording (#2984), even when weights are complete, and needs
    the same repair. `core.failure` owns the phrase
    list so the heal and the error text can't drift apart."""
    from core.failure import is_incomplete_cache_message

    return is_incomplete_cache_message(str(exc))


def _is_corrupt_model_file_error(exc: BaseException) -> bool:
    """True when a model weight or config file cannot be parsed.

    The other half of the interrupted-download class (#1406). transformers
    only raises the "does not appear to have a file named …" signature when
    the shard is *absent*; a shard that stops mid-file, gets truncated by
    antivirus, or is actually a saved HTML error page opens fine and then
    fails inside safetensors:

        Error while deserializing header: header too large

    That is a ``SafetensorError`` from a Rust extension — not an ``OSError``,
    so it never reached the recovery ladder and surfaced as a raw 500 on every
    generation (the reporter hit it from voice design *and* from a gallery
    preview, which is what a shared broken shard looks like).

    The whole exception chain is checked, not just the outermost message:
    transformers wraps the tensor library's error in its own before it gets
    here, and matching only the surface would miss every wrapped case."""
    from core.failure import is_corrupt_model_file_message

    return any(is_corrupt_model_file_message(str(e)) for e in _exception_chain(exc))


def _is_corrupt_weights_error(exc: BaseException) -> bool:
    """Backward-compatible wrapper for the original #1406 helper name."""
    return _is_corrupt_model_file_error(exc)


def _hf_offline() -> bool:
    """Respect HF's offline switches so repair never makes a network call the
    user opted out of. `snapshot_download` would itself raise offline, but
    checking up front lets us skip straight to the actionable message."""
    return _env_flag("HF_HUB_OFFLINE") or _env_flag("TRANSFORMERS_OFFLINE")


# ── Broken-snapshot-link self-heal ───────────────────────────────────
# A sibling of the incomplete-cache class above: the blobs are FULLY
# downloaded, but the snapshots/<rev>/ entries pointing at them are dangling
# symlinks (0 KB) or zero-byte stand-ins — blob-naming mismatches between
# download modes, interrupted renames, or antivirus interference all produce
# this state (reported on Windows, where the NTFS links show as 0 KB, but the
# heal is generic). os.path.isfile() on a dangling link is False, so
# transformers raises the same "does not appear to have a file named …"
# signature even though the bytes are on disk. The resume repair below can't
# fix it (snapshot_download may trust/short-circuit on the existing broken
# entry), so rung 0 of the recovery ladder deletes exactly the broken entries
# and restores them — see services.hf_cache_repair.

# Repos this process already attempted the link self-heal for — the retry
# after a repair may only happen ONCE per repo per process, so a cache that
# stays broken can't loop repair↔retry.
_LINK_REPAIR_ATTEMPTED: set[str] = set()

#: Repos whose weights we have already force-re-downloaded this process
#: (#1406). Without it, a shard that stays unparseable after a full re-fetch
#: would pull the whole model again on EVERY generate request — one bad file
#: turning into unbounded traffic. Same once-per-repo-per-process contract as
#: the snapshot-link repair above (CodeRabbit).
_FORCED_REDOWNLOAD_ATTEMPTED: set[str] = set()


def _selfheal_broken_snapshot_links(checkpoint: str) -> bool:
    """Rung 0 of cache recovery: delete-and-restore broken snapshot entries.

    Returns True only when broken entries were found, removed AND restored —
    i.e. retrying the load is worth it. At most one attempt per repo per
    process. Never raises; when it returns False the legacy resume/force
    ladder still runs."""
    if checkpoint in _LINK_REPAIR_ATTEMPTED:
        return False
    _LINK_REPAIR_ATTEMPTED.add(checkpoint)
    if os.path.isdir(checkpoint):
        return False  # a local-directory checkpoint doesn't use the hub cache
    try:
        from services.hf_cache_repair import repair_repo_cache
        summary = repair_repo_cache(checkpoint)
    except Exception as repair_err:  # repair must never break the ladder
        logger.warning("Snapshot-link self-heal for %s errored: %s",
                       checkpoint, repair_err)
        return False
    if summary.get("removed") and summary.get("ok"):
        logger.warning(
            "Model cache for %s had %d broken file link(s) — repaired "
            "automatically (%s), retrying the load.",
            checkpoint, summary["removed"],
            summary.get("outcome") or "healed",
        )
        return True
    if summary.get("found"):
        logger.warning(
            "Model cache for %s has %d broken file link(s) that could not be "
            "auto-repaired (%s).",
            checkpoint, summary["found"], summary.get("error") or "unknown",
        )
    return False


def _preflight_truncated_weights(checkpoint: str) -> None:
    """Refuse to memory-map a cut-off ``.safetensors`` file (#3015, #2382).

    Reading past the end of a truncated mapped file is an access violation on
    Windows that kills the backend with no Python traceback. A header check
    first turns that into a re-download (hub cache) or a clear error (local
    directory). Never raises for healthy caches.
    """
    from services import hf_cache_repair as repair

    if os.path.isdir(checkpoint):
        bad = repair.find_truncated_weights(checkpoint)
        if bad:
            raise RuntimeError(
                "These model weight files are incomplete (a cut-off download): "
                + ", ".join(bad)
                + ". Delete them and download the model again."
            )
        return
    if not repair.find_truncated_weights(
        os.path.join(repair.repo_cache_dir(checkpoint), "snapshots")
    ):
        return
    logger.warning("Model cache for %s has a truncated weight file; re-downloading it.", checkpoint)
    summary = repair.repair_repo_cache(checkpoint)
    if not summary.get("ok"):
        raise RuntimeError(
            f"The model weights for {checkpoint} are incomplete and could not be "
            f"re-downloaded ({summary.get('error') or 'unknown'})."
            + _manual_cache_delete_hint(checkpoint)
        )


def _manual_cache_delete_hint(checkpoint: str) -> str:
    """Names the exact on-disk folder to delete when every auto-repair rung
    failed — "delete the model" is only actionable if the user can find it.
    Empty for local-directory checkpoints (they don't live in the hub cache)."""
    try:
        if os.path.isdir(checkpoint):
            return ""
        from services.hf_cache_repair import repo_cache_dir
        return (
            f" If the problem persists, quit VoiceStudio, delete "
            f"{repo_cache_dir(checkpoint)} and restart — the model "
            "re-downloads automatically."
        )
    except Exception:
        return ""


# Why the LAST _repair_model_cache run failed ("" when it succeeded / hasn't
# run). #886: the "could not be auto-repaired" message used to drop the cause
# entirely, so a mirror outage, offline mode, or a full disk all read the same.
_last_repair_error: str = ""


def _repair_failure_detail() -> str:
    """One sanitized clause naming why auto-repair failed, or "" (#886).

    Feeds user-facing messages (the generate 500 detail / model status), so it
    goes through core.failure.sanitize — and because the cause text is now part
    of the surfaced error, the shared HF-mirror hint (#874) fires on it when
    the repair failed against an unreachable configured mirror."""
    if not _last_repair_error:
        return ""
    try:
        from core.failure import sanitize
        cause = sanitize(_last_repair_error)
    except Exception:
        cause = _last_repair_error
    return f" Auto-repair failed with: {cause}."


def _repair_model_cache(checkpoint: str, *, force: bool = False) -> bool:
    """Re-fetch a checkpoint's missing files in place and report success.

    An interrupted download leaves the cache missing only some files;
    `snapshot_download` resumes/fills exactly those (already-present, correctly
    sized blobs are skipped by hash, so a near-complete cache repairs in
    seconds and a complete one would no-op). Returns False — leaving the caller
    to surface the actionable delete-and-reinstall message — when repair is
    impossible (offline) or the re-fetch itself fails (no network, gated repo,
    full disk). Never raises; repair is best-effort.

    ``force=True`` passes ``force_download`` so the re-fetch replaces files that
    are *present but corrupt* — a truncated/garbled blob that still has the right
    size won't be re-fetched by the default resume (#739). It re-downloads the
    whole snapshot, so it's the last resort the load path only reaches after a
    plain resume-repair didn't fix the cache."""
    global _last_repair_error
    _last_repair_error = ""
    if _hf_offline():
        logger.warning(
            "Model cache for %s is incomplete but HF offline mode is set — "
            "cannot auto-repair.", checkpoint,
        )
        _last_repair_error = (
            "Hugging Face offline mode is enabled (HF_HUB_OFFLINE/TRANSFORMERS_OFFLINE)"
        )
        return False
    try:
        from huggingface_hub import snapshot_download
    except Exception as imp_err:  # pragma: no cover - huggingface_hub is a hard dep
        logger.warning("Cannot import snapshot_download to repair cache: %s", imp_err)
        _last_repair_error = f"{type(imp_err).__name__}: {imp_err}"
        return False
    try:
        from services.hf_cache_repair import hf_cache_home
        from services.hf_revisions import installed_revision
        cache_root = hf_cache_home()
        revision = installed_revision(checkpoint, cache_root)
    except (OSError, ValueError) as revision_err:
        _last_repair_error = str(revision_err)
        logger.warning("Refusing unpinned model repair for %s: %s", checkpoint, revision_err)
        return False
    dl_kwargs: dict = {
        "repo_id": checkpoint,
        "revision": revision,
        "cache_dir": cache_root,
    }
    # Explicit endpoint (HF_ENDPOINT / pref) wins; otherwise the automatic
    # endpoint selection's cached pick applies (services.endpoint_race).
    try:
        from services import endpoint_race
        endpoint = endpoint_race.effective_endpoint()
    except Exception:  # endpoint resolution must never break the repair
        endpoint = os.environ.get("HF_ENDPOINT")
    if endpoint:
        dl_kwargs["endpoint"] = endpoint
    from services.hf_auth import token_for_endpoint
    if token_for_endpoint(endpoint, None) is False:
        dl_kwargs["token"] = False  # a mirror never receives the HF token
    if force:
        # Replace present-but-corrupt blobs that resume would trust by size.
        dl_kwargs["force_download"] = True
    if os.name == "nt":
        # Match the install path (download.py): avoid symlinks on Windows.
        dl_kwargs["local_dir_use_symlinks"] = False

    def _attempt() -> None:
        """One snapshot_download, tolerating an hf_hub that rejects the optional
        symlink knob. Lets real failures (network, gated repo, disk) propagate."""
        try:
            snapshot_download(**dl_kwargs)  # nosec B615 -- installed immutable revision
        except TypeError:
            # Older/newer huggingface_hub may not accept local_dir_use_symlinks
            # on a cache-only call — retry without the optional knob.
            dl_kwargs.pop("local_dir_use_symlinks", None)
            snapshot_download(**dl_kwargs)  # nosec B615 -- installed immutable revision

    # Bounded retries (#739): an incomplete cache *is* an interrupted download, so
    # a single transient blip mid-repair shouldn't drop the user back to a manual
    # delete-and-reinstall. snapshot_download resumes between attempts (present,
    # correctly-sized blobs are skipped by hash), so each retry continues where
    # the last left off — cheap and idempotent. Counts/backoff are env-tunable
    # for restricted networks and kept fast (backoff=0) in tests.
    try:
        retries = max(1, int(os.environ.get("OMNIVOICE_MODEL_REPAIR_RETRIES", "3")))
    except ValueError:
        retries = 3
    try:
        backoff = max(0.0, float(os.environ.get("OMNIVOICE_MODEL_REPAIR_BACKOFF_S", "2")))
    except ValueError:
        backoff = 2.0

    logger.info(
        "Auto-repairing incomplete model cache for %s (up to %d attempt(s)) …",
        checkpoint, retries,
    )
    for attempt in range(1, retries + 1):
        try:
            _attempt()
            from services.hf_revisions import settle_install_pending
            # A returned snapshot_download is not proof of a whole snapshot
            # (it can hand back an existing incomplete one); the marker only
            # clears once every file is verified.
            settle_install_pending(checkpoint, revision, cache_root, fetch_kwargs=dl_kwargs)
            logger.info("Auto-repair of %s completed; retrying model load.", checkpoint)
            return True
        except Exception as e:
            logger.warning(
                "Auto-repair of %s attempt %d/%d failed: %s",
                checkpoint, attempt, retries, e,
            )
            _last_repair_error = f"{type(e).__name__}: {e}"
            if attempt < retries:
                # Endpoint failover (auto mode only, once per repo per
                # process — same guard pattern as the snapshot-link rung): a
                # network-classified repair failure re-races the endpoints so
                # the next attempt retries on the winner instead of burning
                # every retry on a dead host. Explicit user endpoints are
                # never switched.
                try:
                    from services import endpoint_race
                    if endpoint_race.reselect_after_failure(checkpoint, str(e)):
                        new_ep = endpoint_race.effective_endpoint()
                        if new_ep:
                            dl_kwargs["endpoint"] = new_ep
                        else:
                            dl_kwargs.pop("endpoint", None)
                        if token_for_endpoint(new_ep, None) is False:
                            dl_kwargs["token"] = False
                        else:
                            dl_kwargs.pop("token", None)
                        logger.info(
                            "Auto-repair of %s: endpoint failover — retrying on %s",
                            checkpoint, new_ep or "https://huggingface.co",
                        )
                except Exception:  # failover must never break the ladder
                    pass
                if backoff:
                    time.sleep(backoff * attempt)
    return False


from services import omnivoice_checkpoint as _omnivoice_checkpoint  # noqa: E402

# Re-exported: callers and tests reach it through model_manager.
resolve_omnivoice_checkpoint = _omnivoice_checkpoint.resolve_omnivoice_checkpoint
omnivoice_pin_kwargs = _omnivoice_checkpoint.omnivoice_pin_kwargs
omnivoice_asr_pin_kwargs = _omnivoice_checkpoint.omnivoice_asr_pin_kwargs


#: CPython's exact executor-rejection message once interpreter shutdown began
#: (concurrent/futures/thread.py). The "interpreter" word is what separates a
#: process teardown from an ordinary single-pool reset ("…after shutdown").
_INTERPRETER_SHUTDOWN_MSG = "cannot schedule new futures after interpreter shutdown"
#: Prefix shared by BOTH executor-rejection variants (interpreter + plain pool).
_SCHEDULE_AFTER_SHUTDOWN_MSG = "cannot schedule new futures after"


class ModelLoadInterruptedByShutdown(RuntimeError):
    """A model load cut short because the backend is shutting down (#1174).

    Benign by definition — the load didn't *fail*, the process is exiting.
    ``_load_model_sync`` raises this instead of the raw executor error so no
    caller (preload task, request handler, log formatter) can dress an
    expected teardown up as a crash: no ERROR log, no ``/model/status``
    phantom error, no exit-code-poisoning traceback.
    """


class ModelLoadAbandoned(RuntimeError):
    """A cold load is still running after its deadline and was given up on
    (#2394).

    ``asyncio.wait_for`` cancels the *await*, not the thread: the worker stays
    inside the native ``from_pretrained``, which cannot be interrupted, and it
    still holds ``_model_load_thread_lock``. ``_reset_gpu_pool()`` drops the
    pool but not that thread, so the lock is pinned until the load dies on its
    own.

    A caller arriving after that cannot succeed, whatever it does — it would
    queue behind a load nobody is waiting on any more, for up to the full load
    budget, and then be told to "retry", which is the advice that produced the
    original dead end. This says what is actually true: the load is stuck, and
    only restarting the backend clears it.
    """


class _LoadTicket:
    """One caller's claim on a cold load, so a timeout blames the RIGHT load.

    #2394: ``_load_model_with_timeout()`` must mark a load abandoned only when
    *its own* worker is the one stuck in the native loader. A process-global
    "a load is in progress" flag cannot tell that apart from "my worker is
    still queued behind somebody else's load" — it would brand a healthy,
    progressing load as abandoned and make every later cold load fail fast.

    ``loading`` is set by the worker once it holds the load lock and is about to
    enter the native loader. ``gave_up`` is set by the caller when its deadline
    passes. Each side sets its own event BEFORE reading the other's, so either
    the caller sees ``loading`` (and abandons the running load) or the worker
    sees ``gave_up`` (and declines to start one nobody awaits) — never neither.
    """

    __slots__ = ("loading", "gave_up", "done")

    def __init__(self) -> None:
        self.loading = threading.Event()
        self.gave_up = threading.Event()
        #: Set by the worker as it leaves the critical section, so a caller
        #: that times out a hair after the load finished does not brand a
        #: finished load as stuck.
        self.done = threading.Event()


#: Set when a load is GIVEN UP ON at its deadline while still running (#2394),
#: cleared by that load's own ``finally`` when it exits — success or failure —
#: because from then on the lock is free and nothing is stuck. Read before
#: waiting on the load lock: a caller that arrives after an abandonment must
#: fail immediately, because the lock it would queue behind is held by a
#: loader nobody is waiting on any more. Without this, a retry re-waits the
#: whole budget — the inline ``get_model()`` route included, which passes no
#: deadline of its own — and only then reports a failure the retry could not
#: have avoided.
_load_abandoned = threading.Event()



# Flipped by main.py's lifespan: set the moment graceful shutdown starts,
# cleared on startup (in-process relaunches: TestClient boots, the
# --health-check thread). While set, executor-rejection errors during a load
# — including the plain single-pool "…after shutdown" variant our own
# _reset_gpu_pool() causes — are classified as a benign cancelled-load
# instead of the #589-class real fault.
_shutting_down = threading.Event()


def begin_shutdown() -> None:
    """Graceful shutdown started: in-flight/queued model loads are now benign
    cancellations, and new loads must not start (#1174)."""
    _shutting_down.set()


def reset_shutdown_flag() -> None:
    """New run starting — arm model loads again (lifespan startup)."""
    _shutting_down.clear()


def is_shutting_down() -> bool:
    return _shutting_down.is_set()


def _exception_chain(exc: "BaseException | None"):
    """Yield ``exc`` and every ``__cause__``/``__context__`` ancestor once
    (cycle-safe). transformers' lazy-import + materialization machinery wraps
    the original error several layers deep."""
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__ or exc.__context__


def _is_interpreter_shutdown_error(exc: "BaseException | None") -> bool:
    """True when `exc` (or anything in its cause/context chain) is — or
    carries the text of — the ``RuntimeError`` a ``ThreadPoolExecutor`` raises
    once Python has begun interpreter shutdown, i.e. the operation was
    interrupted by the process exiting, not by a real fault.

    Two match modes, both required:

    - the live exception object: ``RuntimeError`` whose message mentions
      ``interpreter shutdown`` anywhere in the chain;
    - the *stringified* form: transformers ≥5 aggregates materializer-worker
      errors into NEW exceptions whose message embeds the original traceback
      as text (``log_conversion_errors`` formats it into
      ``loading_info.conversion_errors`` → ``SkipParameters`` → summary
      raise), which changes the type AND severs the cause chain — the exact
      miss behind the "Model loading failed: cannot schedule new futures
      after interpreter shutdown" ERROR logged during pytest teardown
      (#1174). Matching the full CPython phrase inside any message keeps
      that conclusive without loosening the plain-pool case.
    """
    for e in _exception_chain(exc):
        if isinstance(e, RuntimeError) and "interpreter shutdown" in str(e):
            return True
        if _INTERPRETER_SHUTDOWN_MSG in str(e):
            return True
    return False


def _is_schedule_after_shutdown_error(exc: "BaseException | None") -> bool:
    """Any executor 'cannot schedule new futures after …' rejection, either
    variant, live or stringified. Only consulted while ``_shutting_down`` is
    set: during app shutdown even the plain single-pool variant is benign
    (our own ``_reset_gpu_pool()``/executor teardown caused it). Outside
    shutdown the plain variant stays the #589-class real fault and must NOT
    be silenced."""
    return any(_SCHEDULE_AFTER_SHUTDOWN_MSG in str(e) for e in _exception_chain(exc))


def _load_model_sync():
    global model
    if _shutting_down.is_set():
        # The graceful shutdown began before this queued load got a worker
        # (e.g. 1-worker MPS pool with a capture-ASR warmup ahead of it).
        # Don't start a multi-GB import/load the process is about to abandon
        # — bail before torch is even imported (#1174).
        logger.info("Model load skipped: backend is shutting down.")
        raise ModelLoadInterruptedByShutdown("model load skipped: backend shutting down")
    from utils.hf_progress import register_listener, unregister_listener

    # Register a listener that updates _loading_detail with real-time
    # download/weight-loading percentages from hf_hub_download tqdm bars.
    def _on_hf_progress(ev):
        pct = ev.get("pct", 0.0)
        filename = ev.get("filename", "")
        phase = ev.get("phase", "")
        if pct > 0:
            pct_int = min(round(pct * 100), 99)  # cap at 99 until fully done
            detail = _loading_detail.get("detail", "")
            # Append percentage to the existing detail label
            base = detail.split(" —")[0].split(" (")[0]  # strip old suffix
            _loading_detail["progress"] = pct_int
            _loading_detail["detail"] = f"{base} — {pct_int}%"

    lid = register_listener(_on_hf_progress)
    try:
        _set_loading("importing", "Importing PyTorch & VoiceStudio runtime…")
        logger.info("Importing PyTorch & VoiceStudio runtime…")
        torch = _lazy_torch()
        VoiceStudio = _lazy_omnivoice()
        device = get_best_device()
        from omnivoice.utils.dtype import tts_dtype_name

        checkpoint = resolve_omnivoice_checkpoint()
        # Recovery must identify resident bytes, not weights replaced on disk
        # after loading. Keep this snapshot on the model that actually loaded.
        load_options = omnivoice_pin_kwargs(checkpoint)
        resume_folder = None
        resume_fingerprint = None
        try:
            from core.model_fingerprint import tree_fingerprint
            resume_folder = _omnivoice_checkpoint.checkpoint_proof_folder(checkpoint, load_options)
            if resume_folder:
                resume_fingerprint = tree_fingerprint(resume_folder)
        except Exception as err:  # noqa: BLE001 - optional recovery proof
            logger.debug("Recovery fingerprint unavailable: %s", type(err).__name__)
        local_fingerprint = None
        if not os.environ.get("OMNIVOICE_MODEL", "").strip():
            from services.local_model_paths import get, loading_fingerprint, validate
            if checkpoint == get("tts", "omnivoice"):
                validate("tts", "omnivoice", checkpoint)
                local_fingerprint = loading_fingerprint(checkpoint)
        _set_loading("loading_weights", f"Loading TTS weights on {device}…")
        logger.info("Loading VoiceStudio model on device: %s", device)
        preload_asr = should_preload_tts_asr()
        if preload_asr:
            logger.info("PyTorch Whisper will preload after the TTS model is ready.")
        else:
            logger.info("PyTorch Whisper preload skipped; ASR will load on demand.")
        _preflight_truncated_weights(checkpoint)

        def _load_once():
            # A retry waits first, and shutdown may have begun meanwhile.
            if _shutting_down.is_set():
                raise ModelLoadInterruptedByShutdown("model load skipped: backend shutting down")
            loaded = VoiceStudio.from_pretrained(
                checkpoint, device_map=device,
                dtype=getattr(torch, tts_dtype_name(device)), load_asr=False,
                tokenizer_fallback_guard=_guard_tokenizer_fallback,
                **load_options,
            )
            hub_kernels.bind(loaded)  # no-op without USE_HUB_KERNELS=1
            loaded.on_decode_step = _on_decode_step
            return loaded

        def _reclaim_for_retry(exc: BaseException) -> None:
            release_after_oom(exc)  # drops the failed attempt's partial weights
            _release_idle_tts_memory("load")

        def _load():
            return windows_load_retry.load_with_retry(_load_once, reclaim=_reclaim_for_retry)

        def _recover_corrupt_weights(exc: BaseException):
            """Re-fetch weights that are on disk but unparseable (#1406).

            Deliberately a FORCED re-download rather than the resume ladder
            below: a resume trusts a blob that is already the expected size
            and would never re-fetch the one that is actually wrong.
            """
            repair_checkpoint = checkpoint
            for nested_exc in _exception_chain(exc):
                repository_id = getattr(nested_exc, "repository_id", None)
                if repository_id == "eustlb/higgs-audio-v2-tokenizer":
                    # Never download an unaccepted repo, even to repair it.
                    from services.model_acceptance import ensure_accepted
                    ensure_accepted([repository_id])
                    repair_checkpoint = repository_id
                    break
            asset_label = (
                "audio tokenizer"
                if repair_checkpoint != checkpoint
                else "TTS model"
            )
            if repair_checkpoint in _FORCED_REDOWNLOAD_ATTEMPTED:
                # Already re-fetched this repo once this process and it is
                # still unparseable. Re-downloading again would be the same
                # gigabytes for the same result, once per generate request.
                raise RuntimeError(
                    f"The {asset_label} files for {repair_checkpoint} are damaged and a "
                    "re-download did not fix them. Open the engine's Weights list in Model Catalogue, "
                    "delete the VoiceStudio TTS model, and install it again."
                    f"{_manual_cache_delete_hint(repair_checkpoint)}"
                ) from exc
            _FORCED_REDOWNLOAD_ATTEMPTED.add(repair_checkpoint)
            logger.warning(
                "%s files for %s are present but unparseable (%s) — a "
                "download that stopped mid-file, or a file altered on disk "
                "after it arrived. Re-fetching them.",
                asset_label,
                repair_checkpoint,
                exc,
            )
            _set_loading("loading_weights", "Model files are damaged — re-downloading…")
            if not _repair_model_cache(repair_checkpoint, force=True):
                raise RuntimeError(
                    f"The {asset_label} files for {repair_checkpoint} are damaged — a "
                    "download that stopped part-way, or a file changed on "
                    "disk after it arrived — and could not be re-downloaded "
                    f"automatically.{_repair_failure_detail()} Open Settings "
                    "→ Models, delete the VoiceStudio TTS model, and install "
                    f"it again.{_manual_cache_delete_hint(repair_checkpoint)}"
                ) from exc
            _set_loading("loading_weights", f"Loading TTS weights on {device}…")
            try:
                return _load()
            except ModelLoadInterruptedByShutdown:
                raise  # its context is the damaged file, which is not why it stopped
            except Exception as exc2:
                if not _is_corrupt_weights_error(exc2):
                    raise
                raise RuntimeError(
                    f"The {asset_label} files for {repair_checkpoint} are still damaged "
                    "after being re-downloaded. Open the engine's Weights list in Model Catalogue, "
                    "delete the VoiceStudio TTS model, and install it again."
                    f"{_manual_cache_delete_hint(repair_checkpoint)}"
                ) from exc2

        try:
            _model = _load()
        except OSError as e:
            # #352 / #581: a truncated HF cache surfaces here as "does not
            # appear to have a file named pytorch_model.bin or
            # model.safetensors". Instead of dead-ending the user with a
            # manual delete-and-reinstall instruction, try to self-repair: an
            # interrupted download leaves the cache missing only some files,
            # and snapshot_download() resumes/fills exactly those (a complete
            # cache never reaches this branch, so the fast path is untouched).
            if _is_corrupt_weights_error(e):
                # Present-but-unparseable wearing an OSError (#1406) —
                # transformers wraps a tensor-library failure in one. The
                # resume ladder below is the wrong repair (it would trust the
                # bad blob), so divert before the missing-shard check drops
                # this as unrecognised and 500s.
                _model = _recover_corrupt_weights(e)
            elif not _is_incomplete_cache_error(e):
                raise
            else:
                # Rung 0: broken snapshot links — the blobs are on disk but the
                # snapshot entries don't resolve (dangling symlinks / zero-byte
                # stand-ins). Delete exactly the broken entries, restore, and
                # retry the load ONCE (guarded per repo per process). A cache
                # without broken links falls straight through to the resume
                # ladder below.
                _model = None
                if _selfheal_broken_snapshot_links(checkpoint):
                    _set_loading(
                        "loading_weights",
                        "Model cache had broken file links — repaired "
                        "automatically, retrying…",
                    )
                    try:
                        _model = _load()
                    except OSError as e_link:
                        if not _is_incomplete_cache_error(e_link):
                            raise
                        logger.warning(
                            "Load still failing after snapshot-link repair of %s — "
                            "falling back to resume repair.", checkpoint,
                        )
                        e = e_link
                        _model = None
                if _model is None:
                    _set_loading("loading_weights", "Repairing incomplete model cache…")
                    if not _repair_model_cache(checkpoint):
                        raise RuntimeError(
                            f"The TTS model cache for {checkpoint} is incomplete "
                            "(weights missing — usually an interrupted download)."
                            f"{_repair_failure_detail()} "
                            "Open the engine's Weights list in Model Catalogue, delete the VoiceStudio TTS model, "
                            f"and install it again.{_manual_cache_delete_hint(checkpoint)}"
                        ) from e
                    _set_loading("loading_weights", f"Loading TTS weights on {device}…")
                    try:
                        _model = _load()
                    except OSError as e2:
                        # Resume-repair ran but the cache is still unusable. The usual
                        # cause beyond "repo genuinely lacks weights" is a blob that's
                        # present with the right size but corrupt — snapshot_download's
                        # resume trusts it and never re-fetches it (#739). Force a full
                        # re-download (replaces corrupt blobs) and retry once more before
                        # falling back to the manual delete-and-reinstall message.
                        if _is_corrupt_weights_error(e2):
                            # The resume filled the missing files, then exposed a
                            # present-but-damaged blob. A second resume would trust
                            # that blob, so switch to the forced corruption repair.
                            _model = _recover_corrupt_weights(e2)
                        elif _is_incomplete_cache_error(e2):
                            _set_loading("loading_weights", "Re-downloading model files…")
                            if _repair_model_cache(checkpoint, force=True):
                                try:
                                    _model = _load()
                                except OSError as e3:
                                    raise RuntimeError(
                                        f"The TTS model cache for {checkpoint} is incomplete "
                                        "and could not be auto-repaired. Open Model "
                                        "Catalogue → Models, delete the VoiceStudio TTS model, and install "
                                        f"it again.{_manual_cache_delete_hint(checkpoint)}"
                                    ) from e3
                            else:
                                raise RuntimeError(
                                    f"The TTS model cache for {checkpoint} is incomplete and "
                                    f"could not be auto-repaired.{_repair_failure_detail()} "
                                    "Open the engine's Weights list in Model Catalogue, delete the VoiceStudio TTS model, "
                                    f"and install it again.{_manual_cache_delete_hint(checkpoint)}"
                                ) from e2
                        else:
                            raise RuntimeError(
                                f"The TTS model cache for {checkpoint} is incomplete and "
                                "could not be auto-repaired. Open the engine's Weights list in Model Catalogue, delete "
                                "the VoiceStudio TTS model, and install it again."
                                f"{_manual_cache_delete_hint(checkpoint)}"
                            ) from e2
        except Exception as e_corrupt:
            # safetensors raises SafetensorError from a Rust extension and
            # torch raises UnpicklingError — neither is an OSError, so the
            # ladder above never saw them and the load 500'd with a raw
            # "Error while deserializing header: header too large" (#1406).
            # Anything that is not this class re-raises untouched, so no
            # unrelated failure is swallowed by the broad clause.
            if not _is_corrupt_weights_error(e_corrupt):
                raise
            _model = _recover_corrupt_weights(e_corrupt)

        # A clone without a transcript may load a recognizer: only while the
        # speech-to-text switch is on (#4959).
        from services.asr_switch import asr_enabled

        _model.reference_asr_allowed = asr_enabled

        if preload_asr and asr_enabled():  # it may have been turned off meanwhile
            # Keep ASR outside `from_pretrained`: if its separate HF cache is
            # corrupt, it must never be mistaken for the TTS checkpoint and
            # trigger a second multi-GB TTS load/re-download (CodeRabbit).
            try:
                _model.load_asr_model(**omnivoice_asr_pin_kwargs())
            except Exception as asr_exc:
                if not _is_corrupt_model_file_error(asr_exc):
                    raise
                raise RuntimeError(
                    "The transcription model's files are damaged. Open "
                    "the engine's Weights list in Model Catalogue, delete the transcription (ASR) model, "
                    "and install it again; or set OMNIVOICE_PRELOAD_TTS_ASR=0 "
                    "to stop preloading it alongside TTS."
                ) from asr_exc
            if not asr_enabled():  # turned off while it loaded
                _model.release_reference_asr()

        # FlashInfer opt-in (upstream k2-fsa port): packed CFG attention +
        # fused kernels, ~2x on upstream's benchmarks. Applied INSTEAD of
        # torch.compile — both rewrite the llm's execution and they do not
        # compose. Best-effort: any apply failure latches the session off and
        # the standard path continues untouched.
        flashinfer_applied = False
        try:
            from services.engine_env import (
                mark_flashinfer_runtime_failure,
                should_flashinfer,
            )

            fi_mode = should_flashinfer(device)
            if fi_mode != "off":
                _set_loading("compiling", "Applying FlashInfer kernels…")
                try:
                    from omnivoice.models.omnivoice_flashinfer import apply_flashinfer

                    # Captured BEFORE apply so unapply (either the failure
                    # branch below or the generate-time fallback) restores
                    # the true prior implementation.
                    _model._fi_orig_attn_impl = getattr(
                        _model.llm.config, "_attn_implementation", "sdpa"
                    )
                    apply_flashinfer(_model, enable_cuda_graph=(fi_mode == "graph"))
                except Exception as fi_exc:  # noqa: BLE001 — perf opt, never fatal
                    mark_flashinfer_runtime_failure(
                        f"{type(fi_exc).__name__}: {fi_exc}"
                    )
                    # apply_flashinfer mutates the model as it goes — a
                    # failure partway leaves half-patched modules that would
                    # crash the next render (Greptile, #1565). Restore fully.
                    _unapply_flashinfer(_model)
                else:
                    flashinfer_applied = True
                    _install_flashinfer_fallback(_model)
                    # BOTH modes pin inference to one thread. Graph mode for
                    # the #315 reason (captured CUDA-graph state is
                    # thread-local); eager mode because the FlashInfer
                    # attention wrapper and packed position ids are planned
                    # per generation in module state — two _gpu_pool workers
                    # interleaving plan() and run() would corrupt each
                    # other's layout (CodeRabbit/Greptile, #1565).
                    _install_compile_thread_affinity(_model)
                    logger.info(
                        "FlashInfer applied (mode=%s) — torch.compile skipped "
                        "for this load.", fi_mode,
                    )
        except Exception:
            logger.exception("FlashInfer opt-in check failed; continuing without")

        try:
            # plan-02 (#65): gate on Triton availability (+ user setting), not
            # just device==cuda. Triton has no Windows wheel, so the old
            # cuda-only check OOM'd on Windows+CUDA; should_torch_compile()
            # falls back to eager there.
            from services.engine_env import should_torch_compile

            if not flashinfer_applied and should_torch_compile(device):
                _set_loading("compiling", "Compiling model (torch.compile)…")
                compile_mode = _resolved_compile_mode()
                try:
                    _model.llm = torch.compile(_model.llm, mode=compile_mode)
                except Exception as compile_exc:
                    # #278: compile is an optimization, never a point of
                    # failure — keep the eager model and remember the failure
                    # so later loads this session skip compile up front.
                    from services.engine_env import mark_compile_runtime_failure
                    mark_compile_runtime_failure(f"{type(compile_exc).__name__}: {compile_exc}")
                    logger.warning(
                        "torch.compile failed (%s) — continuing with the eager model.",
                        compile_exc,
                    )
                else:
                    # Compilation is lazy: Dynamo/Inductor/Triton can still
                    # blow up on the first *forward* (e.g. unsupported new GPU
                    # archs, #278). Wrap generate so that falls back to eager
                    # instead of failing the generation.
                    _install_compile_fallback(_model)
                    if compile_mode in _CUDAGRAPH_COMPILE_MODES:
                        # #315: reduce-overhead uses CUDA graphs, whose
                        # captured state is thread-local. Pin all inference to
                        # one dedicated thread so a later render dispatched to
                        # a different _gpu_pool worker can't replay a graph it
                        # didn't capture (static / slowed audio from the 2nd
                        # render onward).
                        _install_compile_thread_affinity(_model)
                        logger.info(
                            "torch.compile mode %r uses CUDA graphs — compiled-model "
                            "inference pinned to a single dedicated thread (#315).",
                            compile_mode,
                        )
                    logger.info("torch.compile applied (mode=%r).", compile_mode)
        except Exception as e:
            logger.info("torch.compile skipped: %s", e)

        # Bind status identity to the object that actually finished loading.
        # Resolving preferences later can name a newly-selected checkpoint
        # while the previous one is still resident, and process-global load
        # metadata can be overwritten by a loader that completed after its
        # caller timed out. Instance metadata keeps /model/status honest.
        try:
            setattr(_model, "_voicestudio_checkpoint", checkpoint)
            if resume_fingerprint is not None:
                # Native loading can read many files. A tree that changed
                # during that interval cannot certify the resident bytes.
                if tree_fingerprint(resume_folder) != resume_fingerprint:
                    resume_fingerprint = None
            setattr(_model, "_voicestudio_proof_folder", resume_folder)
            setattr(_model, "_voicestudio_weights_fingerprint", resume_fingerprint)
            setattr(
                _model,
                "_voicestudio_loaded_at",
                time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            )
        except Exception:
            # OmniVoice is an ordinary nn.Module and accepts attributes, but
            # a future slotted/proxied model must still be usable. Status falls
            # back to the effective configured checkpoint below.
            logger.debug("Could not attach resident model identity", exc_info=True)

        if local_fingerprint is not None:
            from services.local_model_paths import note_loaded
            note_loaded("tts", "omnivoice", checkpoint, local_fingerprint)
        _set_loading("ready", "Model ready", progress=100)
        logger.info("VoiceStudio model loaded successfully.")
        return _model
    except ModelLoadInterruptedByShutdown:
        raise
    except Exception as exc:
        # A model load interrupted by *interpreter/process shutdown* is not a
        # real fault — the backend is on its way out (uvicorn stopping, a failed
        # port bind, or the user closing the app mid-load). transformers
        # materializes weights in its OWN thread pool, which raises "cannot
        # schedule new futures after interpreter shutdown" on the way down.
        # Likewise once main.py's lifespan flipped `begin_shutdown()`, even the
        # plain single-pool rejection is benign — our own _reset_gpu_pool()
        # caused it. Convert those to ModelLoadInterruptedByShutdown (logged
        # calmly at INFO) instead of dressing an expected teardown up as a
        # crash: otherwise the backend-crash report fills with a scary
        # traceback for what is a normal shutdown, /model/status flips to a
        # phantom error, and on some shutdown paths the escaping RuntimeError
        # poisons the process exit code (#1174: SIGTERM mid-load → exit 1 →
        # the desktop shell toasts "the backend crashed").
        if _is_interpreter_shutdown_error(exc) or (
            _shutting_down.is_set() and _is_schedule_after_shutdown_error(exc)
        ):
            logger.info(
                "Model load aborted: shutdown during load — benign, not a failure."
            )
            raise ModelLoadInterruptedByShutdown("shutdown during load") from exc
        from core import diagnostic_reports
        diagnostic_reports.capture_failure("model_load", error=exc, engine_id="omnivoice")
        # Surface an ACTIONABLE, sanitized error in /model/status (it's shown in
        # the first-run System Check). build_failure classifies the cause and
        # attaches a fix hint — e.g. a corrupted transformers install
        # ([Errno 2] … modeling_*.py) now says "reinstall transformers" instead
        # of an unhelpful raw path + "try restarting" — and strips the home dir.
        try:
            from core.failure import build_failure
            _f = build_failure(exc, stage="model-load", include_diagnostic=False)
            err_msg = _f["reason"] + (f" — {_f['hint']}" if _f.get("hint") else "")
        except Exception:  # never let failure-formatting mask the real error
            err_msg = str(exc)
        _set_loading("error", "Model loading failed", error=err_msg)
        # #1000 class: transformers' lazy-import machinery wraps ANY disruption
        # to an inner import (including one interrupted by process teardown)
        # in a generic "Could not import module X. Are this object's
        # requirements defined correctly?" — logging only str(exc) discarded
        # the real cause in __cause__/__context__ and made a shutdown race
        # look like a broken install. exc_info surfaces the full chain.
        logger.error("Model loading failed: %s", str(exc), exc_info=exc)
        raise
    finally:
        unregister_listener(lid)

def _model_load_timeout() -> float:
    """Overall ceiling (seconds) for a single model load/download attempt.

    Backstop for any hang the HF per-read socket timeouts don't catch
    (a wedged torch.compile, a deadlock, etc.). Generous by default so a
    legitimate cold multi-GB download on a slow link still completes;
    overridable via OMNIVOICE_MODEL_LOAD_TIMEOUT for very slow networks.
    """
    try:
        return max(30.0, float(os.environ.get("OMNIVOICE_MODEL_LOAD_TIMEOUT", "1200")))
    except (ValueError, TypeError):
        return 1200.0


def _reset_gpu_pool() -> None:
    """Recover from a wedged/timed-out load by abandoning the GPU worker pool.

    The resilient wrapper is kept (its identity is shared by every importer);
    only its inner `ThreadPoolExecutor` is dropped, so the next submit builds a
    fresh worker. This is what stops stale references from raising "cannot
    schedule new futures after shutdown" after a reset (#589 #599).
    """
    if _gpu_pool_singleton is not None:
        _gpu_pool_singleton.reset()


_LOAD_WAIT_SLICE_S = 0.25


def _raise_if_load_abandoned() -> None:
    """Refuse promptly while a given-up-on loader still owns the load lock."""
    if _load_abandoned.is_set():
        # A loader was given up on and is still inside the native call. It will
        # clear the flag itself when it exits, so this is not permanent.
        raise ModelLoadAbandoned(
            "A previous model load is stuck and cannot be interrupted, so it is "
            "still holding the model in memory. Restart the backend (Settings → "
            "Logs → Restart backend), then try again."
        )


def _mark_load_abandoned_if_owner(token: "object | None") -> bool:
    """Brand the in-flight cold load abandoned when job ``token`` owns it (#4768).

    Called when a guarded pool job is given up on. If that job's thread is
    inside the load (the inline route), nothing will release the lock until
    the native call ends, so later loads must refuse at once rather than wait
    out their own budget behind it. Returns True when the load was marked.
    """
    if token is None:
        return False
    with _load_owner_lock:
        if _load_lock_owner is not token:
            return False
        _load_abandoned.set()
        return True


def _acquire_load_lock(deadline: float) -> bool:
    """Take the load lock, re-checking abandonment while queued.

    A caller that starts waiting while a healthy load runs has already passed
    the up-front abandonment check. If that load is then given up on, waiting
    out this caller's own deadline would strand it for the full load budget
    before it hears "restart the backend". Waiting in short slices lets a
    queued caller notice the verdict within a fraction of a second.
    """
    end = time.monotonic() + max(0.0, deadline)
    while True:
        remaining = end - time.monotonic()
        if _model_load_thread_lock.acquire(timeout=max(0.0, min(_LOAD_WAIT_SLICE_S, remaining))):
            return True
        _raise_if_load_abandoned()
        if remaining <= _LOAD_WAIT_SLICE_S:
            return False


def _load_model_exclusive(
    timeout: float | None = None, ticket: _LoadTicket | None = None
):
    """The single cold-load leaf: reclaim, load, publish — under ONE lock.

    #2394. Both cold routes reach the native `from_pretrained` through here:

      - ``_load_model_with_timeout()`` runs it in the GPU pool, holding
        ``_model_lock`` (the startup preload and server-loop ``get_model()``);
      - ``get_model()``'s pool-worker branch runs it INLINE on that worker,
        which cannot await ``_model_lock`` at all (#1417).

    Those two exclusions were disjoint, so a generate arriving on a second
    pool worker while a background preload was still running entered the
    native load at the same time and the process died with a Windows access
    violation (0xC0000005 / "exit code -1073741819"). Taking the same
    loop-agnostic lock on both routes makes "one cold load in flight" true
    regardless of which route got there first; the second one waits and then
    returns the model the first one published.

    The double-check inside the lock is what makes that safe: a caller that
    queued behind another load must NOT load again, it must adopt the
    published model. Publishing before releasing the lock is deliberate — a
    load that finished but had not yet been assigned would let the next
    waiter see ``None`` and start a second one.

    Reclaim lives here, not in the callers: it has to happen once per real
    load, immediately before it, on every route — including the inline one,
    which is the route a memory-tight machine reaches first.

    The lock is acquired with a deadline rather than indefinitely (#2394). A
    plain ``with`` here converts one wedged load into a backend that can never
    load again: the abandoned worker keeps holding the lock, and every later
    caller would block on it for the full load budget and then be told to
    "retry" — advice that can never work, because the load it is waiting on is
    the one that already failed. Failing with :class:`ModelLoadAbandoned`
    instead turns that silent dead end into an honest "restart the backend".

    The ``_load_abandoned`` check is what makes that prompt rather than merely
    bounded. Waiting out a deadline on a lock held by an abandoned loader buys
    nothing — the waiter is not going to be woken by that load finishing in any
    useful time, and a caller with no deadline of its own (the inline route)
    would wait forever. So once a load is known-abandoned we refuse straight
    away, while still never entering the critical section: exclusion against
    the original loader is preserved, because we only ever decline, never
    load alongside it.
    """
    global model
    _raise_if_load_abandoned()
    deadline = _model_load_timeout() if timeout is None else timeout
    if not _acquire_load_lock(deadline):
        # The holder is still going, but it was never abandoned (its own
        # deadline has not passed), so waiting was correct and simply ran out
        # here. Name that honestly rather than implying a restart.
        raise ModelLoadAbandoned(
            "Another model load is still running and has now passed the time "
            "this request was willing to wait. Restart the backend (Settings → "
            "Logs → Restart backend) if it does not finish on its own, then try "
            "again."
        )
    global _load_lock_owner
    # Reaching the lock means whoever held it has finished, so any "stuck"
    # verdict is stale and the backend needs no restart.
    with _load_owner_lock:
        _load_abandoned.clear()
        # The guarded job's token when one runs here, else a fresh one no
        # abandonment can match (a load nobody gave up on).
        _load_lock_owner = getattr(_guarded_job_tls, "token", None) or object()
    try:
        if ticket is not None:
            ticket.loading.set()
            if ticket.gave_up.is_set():
                # Our caller timed out while we were queued; it already told the
                # user and moved on. Starting a native load nobody awaits would
                # only pin this lock for the whole load.
                raise ModelLoadAbandoned(
                    "This model load request had already timed out; not "
                    "starting a load nobody is waiting for."
                )
        if model is not None:
            # A load that finished while we waited.
            return model
        # The job was stopped or timed out while it waited here. Its load would
        # hold this lock with no one left to mark it stuck.
        from services.inference_cancellation import raise_if_cancelled
        raise_if_cancelled()
        # Wait out any reference-ASR hold (integrated Arc) and register as an
        # in-flight load so a new hold's admission waits for us. Atomic with
        # the hold count, so a hold cannot start between check and load.
        _begin_tts_load()
        try:
            _make_room_before_tts_load()
            model = _load_model_sync()
        finally:
            _end_tts_load()
        return model
    finally:
        # Whether this load succeeded, failed or was an abandoned one finishing
        # late, it is no longer inside the native loader: the lock is about to
        # be free, so nothing is stuck any more. Without this a failed
        # abandoned load would leave every later cold load refused until the
        # backend restarts, despite a free lock.
        if ticket is not None:
            ticket.done.set()
        with _load_owner_lock:
            _load_lock_owner = None
            _load_abandoned.clear()
        _model_load_thread_lock.release()


async def _load_model_with_timeout():
    """Run the blocking model load on the GPU pool, bounded by a deadline.

    Raises RuntimeError on timeout (and resets the poisoned pool) so callers
    surface an actionable error instead of hanging indefinitely.

    This is the shared load boundary for BOTH get_model() and the startup
    preload_model() — the memory reclaim must live at this boundary, or a
    memory-tight machine gets protected on demand loads but OS-killed during
    the startup preload (review finding on the original placement in
    get_model()). It now lives in ``_load_model_exclusive``, which this
    dispatches, so the inline pool-worker route inherits it too instead of
    keeping a private second copy.

    #2394: the deadline is passed DOWN to the leaf rather than only wrapping the
    await here. ``wait_for`` gives up on the await; the worker keeps running and
    keeps holding the load lock. So a load abandoned at this deadline would
    otherwise pin the lock for the next caller, who would burn a second full
    budget waiting for it and then be told to retry — advice that cannot work,
    because the load being waited on is the one that already failed. Handing
    the leaf the same deadline bounds the wait and turns that into an honest
    ModelLoadAbandoned ("restart the backend").
    """
    loop = asyncio.get_running_loop()
    timeout = _model_load_timeout()
    ticket = _LoadTicket()
    try:
        return await asyncio.wait_for(
            loop.run_in_executor(
                _get_gpu_pool(), _load_model_exclusive, timeout, ticket
            ),
            timeout=timeout,
        )
    except asyncio.TimeoutError as exc:
        _set_loading("error", "Model load timed out", error="timeout")
        _reset_gpu_pool()
        # The pool is gone but the worker is not: it is still inside the native
        # loader and still holding the load lock. Saying "then retry" here is
        # what strands the user, so name the real state and the real remedy.
        #
        # `_load_abandoned` is what makes the NEXT attempt fail immediately
        # rather than re-waiting the full budget behind this loader — the
        # inline route passes no deadline of its own, so without the flag it
        # would sit on the lock indefinitely (#2394).
        ticket.gave_up.set()
        stuck = False
        if ticket.loading.is_set():
            _load_abandoned.set()
            # Re-check after publishing: if the worker finished in between, its
            # own clear may already have run and ours would be stale.
            if ticket.done.is_set():
                _load_abandoned.clear()
            else:
                stuck = True
        if stuck:
            logger.error(
                "Model load exceeded %ss and is still running in a worker that "
                "cannot be interrupted; the load lock stays held until it "
                "finishes. Further cold loads will fail fast until it does.",
                timeout,
            )
            raise ModelLoadAbandoned(
                f"Model loading timed out after {int(timeout)}s and is still "
                "stuck — it cannot be interrupted, so retrying would only "
                "stall behind it. Restart the backend (Settings → Logs → "
                "Restart backend), then try again."
            ) from exc
        if _load_lock_owner is not None:
            # This load never started: it waited the whole budget for another
            # load that still owns the lock. Blaming the network here sent
            # #4768's reporter to check a connection that was fine. That load
            # is not branded abandoned: it may be healthy and merely slow, and
            # only the job that gave up on it knows otherwise.
            logger.error(
                "Model load waited %ss behind another load that still holds the "
                "load lock.", timeout,
            )
            raise ModelLoadAbandoned(
                f"Model loading waited {int(timeout)}s behind another model "
                "load that is still running. Wait for it to finish, or restart "
                "the backend (Settings → Logs → Restart backend) if it does not, "
                "then try again."
            ) from exc
        logger.error("Model load exceeded %ss; resetting GPU pool.", timeout)
        raise RuntimeError(
            f"Model loading timed out after {int(timeout)}s — usually a network "
            "stall downloading the model (proxy, firewall, or antivirus). Check "
            "your connection or set a Hugging Face mirror in Settings, then retry."
        ) from exc


def _guard_tokenizer_fallback(repo_id: str) -> None:
    """Loader hook: the Hub tokenizer fallback needs its own licence accepted."""
    from services.model_acceptance import ensure_accepted

    ensure_accepted([repo_id])


def _ensure_omnivoice_licence() -> None:
    """Raise ``ModelLicenceNotAccepted`` while OmniVoice's licence is unaccepted.

    Checked on every ``get_model()``, warm or cold, so a revoked acceptance
    stops a model that is already resident, not only the next load.
    """
    from services.model_acceptance import ensure_engine_accepted

    ensure_engine_accepted("omnivoice")


async def get_model(*, allow_load: bool = True):
    global model, _last_used
    _ensure_omnivoice_licence()
    _last_used = time.time()
    if model is not None:
        # Placement self-heal (#1191). The ASR offload/restore pair below is a
        # *balanced-call* contract, and any unbalanced path (abort, terminal
        # error, client disconnect) used to leave the TTS model resident on CPU
        # — where it stayed for EVERY later generation until the idle unload
        # fired, at 10-50x the latency. Verifying placement here makes the
        # contract unnecessary: a future unbalanced offload can no longer
        # strand the model, because the next generation moves it back.
        await _heal_tts_placement()
        # Free idle GPU memory before this warm generate reuses the resident
        # model. The cold-load path already evicts (_make_room_before_tts_load);
        # this closes the WARM path for every native TTS generate (/generate, WS
        # TTS, dub, batch, audiobook), not just a couple of routes. No-op on a
        # roomy machine. Off the event loop because the eviction does gc.collect
        # + cache drop + ASR teardown that can block for hundreds of ms.
        await asyncio.get_running_loop().run_in_executor(None, make_room_before_generate)
        return model

    # Opportunistic profile samples must never load weights, including when
    # ASR or idle cleanup evicted them after the caller's residency check.
    if not allow_load:
        raise RuntimeError("VoiceStudio model is not loaded")

    if running_on_gpu_pool():
        # Same reasoning as _heal_tts_placement below, applied to the COLD
        # path it never covered (#1417). We are on a pool worker, reached from
        # OmniVoiceBackend._ensure_loaded(), which bootstraps a *fresh* event
        # loop with asyncio.run(). `_model_lock` is bound to the server loop,
        # so awaiting it here either raises outright:
        #
        #   RuntimeError: <asyncio.locks.Lock …> is bound to a different event loop
        #
        # (the reported 500 on /v1/audio/speech) or deadlocks, depending on
        # which loop touched the lock first.
        #
        # The load must also run INLINE, in this very thread. Going through
        # `_load_model_with_timeout()` would hand `_load_model_sync` back to
        # `_get_gpu_pool()` — the pool we are currently occupying — and MPS
        # pins that pool to a single worker, so it would wait on itself. That
        # is the same deadlock wearing a different hat (CodeRabbit, #1418).
        #
        # Exclusion comes from `_load_model_exclusive` rather than the GPU
        # slot: holding a slot is not exclusion when the pool has more than
        # one worker, which CUDA hosts do. #2394 — that leaf is now shared
        # with the preload/`_model_lock` route, so a generate cannot enter the
        # native load while a background preload still owns it.
        if model is None:
            from core.run_sentinel import touch_activity
            touch_activity("model_load", "omnivoice-tts")
            from core.api_activity import update_current
            update_current(stage="loading_model")
            model = _load_model_exclusive()
        return model

    async with _model_lock:
        if model is None:
            # Crash forensics (#1164): a cold TTS model load is where memory
            # exhaustion (OS OOM kill) most often lands — record that one
            # started so an unclean death is attributable by the next run.
            from core.run_sentinel import touch_activity
            touch_activity("model_load", "omnivoice-tts")
            from core.api_activity import update_current
            update_current(stage="loading_model")
            model = await _load_model_with_timeout()
    return model


def _make_room_before_tts_load() -> None:
    """Evict-then-load: free what we already own before a tight TTS load.

    The audit's top gap: on a 16 GB unified-memory box a plain TTS load could
    still be OS-killed — the dub path frees memory before *ASR* loads
    (offload_tts_for_asr, #1119), but nothing freed memory before a *TTS*
    load, and a warm dictation model (~2 GB) is routinely the difference.

    Deliberately NOT admission control: refusing a load on an estimate would
    brick machines that would actually cope (the #1111 decision — advisory
    only). This only releases things the app already reclaims on idle anyway
    (the capture-ASR model, engine instances, allocator caches), just *now*
    instead of after the idle timeout — and only when free memory is actually
    tight, so a roomy machine pays nothing.
    """
    try:
        from services.memory_budget import available_memory
        free_gb = (available_memory() or {}).get("ram_available_gb")
        if free_gb is None or free_gb >= _UNIFIED_OFFLOAD_HEADROOM_GB:
            return
        logger.info(
            "Memory tight before TTS load (%.1f GB free), releasing idle "
            "models first.", free_gb,
        )
        _release_idle_tts_memory("load")
    except Exception:  # noqa: BLE001 -- making room must never break loading
        logger.debug("pre-load memory reclaim skipped", exc_info=True)


def _release_idle_tts_memory(stage, keep=None):
    """Drop capture-ASR, TTS side caches, and allocator caches. Best-effort;
    never raises (a cleanup failure must not break the load/generate that called
    it). Shared by the cold-load and warm-generate make-room paths so the
    eviction recipe cannot drift between them (#730/#1190)."""
    try:
        try:
            from services.asr_backend import (
                release_idle_capture_backend,
                release_transcription_backend,
            )
            release_idle_capture_backend(0.0)  # 0s idle = release if unleased
            release_transcription_backend(0.0, keep=keep)
        except Exception:  # noqa: BLE001 -- best-effort, never blocks the caller
            logger.debug("capture-ASR pre-%s release failed", stage, exc_info=True)
        release_tts_side_caches(keep_passage_choices=stage == "generate")
        if stage == "generate":
            # Warm generates can overlap inference on other GPU-pool workers,
            # so skip free_vram()'s cuBLAS workspace clear: it belongs on
            # unload paths only and is not thread-safe on older torch builds.
            import gc
            gc.collect()
            release_device_cache()
        else:
            free_vram()
    except Exception:  # noqa: BLE001 -- a cleanup failure must never break the caller
        logger.debug("pre-%s memory reclaim skipped", stage, exc_info=True)


def free_idle_gpu_models_for(engine_id: str, keep: object | None = None) -> bool:
    """Evict idle in-process models before a sidecar engine cold-starts (#4672).

    A sidecar loads its weights in a separate process but on the same GPU, so a
    warm WhisperX/aligner left by a transcription can leave an 8 GB card too
    full for the load. Releases the warm transcription ASR, aligners, the idle
    dictation ASR and TTS side caches via the shared recipe. Anything with an
    active lease/request is kept (those releases defer or decline). Never
    raises; on any error the cold start proceeds exactly as before, with the
    reason logged. Returns True when the eviction ran. ``keep`` is the
    backend making the room: an isolated ASR sidecar can itself be the warm
    transcription backend, and must not release itself.
    """
    try:
        logger.info("Freeing idle in-process models before %s cold start.", engine_id)
        _release_idle_tts_memory("generate", keep=keep)
        return True
    except Exception as exc:  # noqa: BLE001 -- eviction is best-effort
        logger.warning("idle-model eviction before %s skipped: %s", engine_id, exc)
        return False


def _should_make_room_for_generate():
    """Decide whether to free idle GPU memory before a generate (#730/#1190).

    Modes (OMNIVOICE_FREE_VRAM_BEFORE_GENERATE):
      auto (default): free when free system RAM is below the unified headroom,
        mirroring _make_room_before_tts_load, or when a CUDA/ROCm GPU's free
        VRAM is below the figure that logs "Low GPU memory". On a small
        dedicated card a nearly full VRAM makes the driver spill the generate
        into shared system memory, which runs several times slower even with
        plenty of RAM. A roomy machine pays nothing.
      always: free before every generate (small per-call cost from gc.collect +
        cache drop).
      never: opt out.
    """
    mode = os.environ.get("OMNIVOICE_FREE_VRAM_BEFORE_GENERATE", "auto").strip().lower()
    if mode == "never":
        return False
    if mode == "always":
        return True
    try:
        from services.memory_budget import _LOW_RAM_HEADROOM_GB, available_memory
        mem = available_memory() or {}
        free_gb = mem.get("ram_available_gb")
        if free_gb is not None and free_gb < _UNIFIED_OFFLOAD_HEADROOM_GB:
            return True
        vram_free_gb = mem.get("vram_free_gb")
        if vram_free_gb is not None and vram_free_gb < _LOW_RAM_HEADROOM_GB:
            return True
    except Exception:  # noqa: BLE001 -- a probe failure must never block a generate
        logger.debug("make_room memory probe failed", exc_info=True)
    return False


def make_room_before_generate():
    """Free idle GPU memory before a warm, heavy generate (#730/#1190).

    The cold LOAD path already evicts (``_make_room_before_tts_load`` runs inside
    ``_load_model_with_timeout``), but the warm path (model already resident,
    ``get_model`` returns early at the cache check) skipped it. A long generate
    on a VRAM-tight MPS box then contended with capture-ASR and the clone-prompt
    side cache until it exceeded the execution budget and was abandoned, which is
    exactly how one slow synth cascaded into a stuck, device-holding backend.
    This runs the same fail-safe eviction the load path uses, just before a
    generate the policy says is likely to starve.

    Deliberately NOT admission control and NOT a device reclaim. It only drops
    things the app already releases on idle, just now instead of later, so a
    roomy machine or a short synth pays nothing. It cannot kill an already
    abandoned worker; only a crash-isolated subprocess engine can (see
    services.subprocess_backend).
    """
    if not _should_make_room_for_generate():
        return
    _release_idle_tts_memory("generate")


def _checkpoint_in_local_cache(checkpoint: str) -> bool:
    """True when ``checkpoint`` is loadable with NO network: an existing local
    directory, or a COMPLETE HF cache snapshot. ``snapshot_download(...,
    local_files_only=True)`` never constructs an HTTP session, so a broken
    proxy env (#959: ``ALL_PROXY``/``HTTPS_PROXY=socks5://`` without socksio)
    can't false-negative this probe. Never raises."""
    if os.path.isdir(checkpoint):
        return True
    try:
        from huggingface_hub import snapshot_download
        from services.omnivoice_checkpoint import omnivoice_pin_kwargs

        # Probe the revision the loader will open (#4768): a cache installed at
        # a pinned commit has no ``refs/main``, so an unpinned probe read it as
        # "not installed", skipped the preload, and left the cold load to the
        # first generate. The cache root is left to huggingface_hub, exactly as
        # the loader resolves it, so the two can never disagree.
        revision = omnivoice_pin_kwargs(checkpoint).get("revision")
        path = snapshot_download(checkpoint, local_files_only=True, revision=revision)
        # An interrupted install leaves the folder behind, and huggingface_hub
        # may return it. Loading that would finish the download at startup.
        from services.model_catalogue import catalogue_entry, snapshot_is_complete

        return snapshot_is_complete(catalogue_entry(checkpoint) or {"repo_id": checkpoint}, path)
    except Exception:
        return False


async def warm_installed_voice(repo_id: str) -> None:
    """Load the main voice as soon as its download has finished.

    At startup a fresh install has nothing to warm, so its first sentence used
    to wait for the whole load. Never raises: speech loads the model itself.
    """
    try:
        if repo_id == resolve_omnivoice_checkpoint():
            await preload_model(isolated=True)
    except Exception as exc:  # noqa: BLE001 -- optional warm-up
        from core.scrub import scrub_text

        logger.info("Warming the downloaded voice failed; it loads on first use: %s", scrub_text(str(exc)))


async def _warm_isolated_voice() -> None:
    """Warm OmniVoice in its own process (macOS)."""
    from types import SimpleNamespace

    from services import gpu_gateway, tts_backend

    from services.omnivoice_runner import effective_engine_id

    def still_wanted() -> bool:
        """False once the app closes, another engine is picked or the model is deleted."""
        return (
            not is_shutting_down()
            and effective_engine_id(tts_backend.active_backend_id()) == "omnivoice"
            and _checkpoint_in_local_cache(resolve_omnivoice_checkpoint())
        )

    _ensure_omnivoice_licence()
    if not still_wanted():
        return
    backend = tts_backend.get_engine_instance(tts_backend.get_backend_class("omnivoice"))

    def load() -> None:
        # Both asked again: this may have waited behind other work.
        _ensure_omnivoice_licence()
        if still_wanted():
            backend.warm()
            logger.info("The downloaded voice is loaded and ready.")

    # Through the GPU queue, so a sentence requested meanwhile waits its turn.
    # Leased, so switching engines cannot drop it half loaded and start another.
    with tts_backend.engine_in_use(backend):
        await gpu_gateway.prewarm(backend=SimpleNamespace(ensure_ready=load), engine="omnivoice")


async def preload_model(*, isolated: bool = False):
    """Background model warm-up — call from lifespan startup.

    Loads native OmniVoice on the GPU pool thread only when it is selected,
    so its first /generate call avoids waiting for weight loading.
    Non-blocking: if models aren't installed yet, silently exits.
    ``isolated`` also warms the separate voice process macOS uses; at startup
    that would hold its memory whether or not anyone speaks.
    """
    global model, _last_used
    if model is not None:
        return  # already loaded
    from core import diagnostic_reports
    diagnostic_epoch = diagnostic_reports.inherited_grant()

    # This singleton belongs to native OmniVoice, not the selected engine's
    # adapter. Warming it for another engine wastes memory before first use.
    try:
        from services.tts_backend import active_backend_id

        from services.omnivoice_runner import effective_engine_id

        if effective_engine_id(active_backend_id()) != "omnivoice":
            logger.info("Native TTS preload skipped: another TTS engine is selected.")
            return
    except Exception:  # noqa: BLE001 -- optional warm-up must not guess an engine
        logger.debug("TTS preload selection failed; skipping warm-up", exc_info=True)
        return

    # On MPS the configured ``omnivoice`` id resolves to a crash-isolated
    # sidecar. Warming the native singleton here would put the same fatal MPS
    # allocator risk back into the API process before the isolated engine is
    # ever asked to synthesize.
    runs_isolated = False
    try:
        from core.device_caps import detect_host_caps

        runs_isolated = detect_host_caps().family == "mps"
    except Exception:  # noqa: BLE001 -- preload selection must stay best-effort
        logger.debug("effective TTS preload selection failed", exc_info=True)
    # Outside the guard above: a failed isolated load must never fall through
    # to the in-process one.
    if runs_isolated and isolated:
        await _warm_isolated_voice()
        return
    if runs_isolated:
        logger.info("Native TTS preload skipped: OmniVoice uses crash isolation on this host.")
        return

    # Installed but not accepted: nothing to warm. The user is asked when they
    # first generate, so a boot-time error here would only be noise.
    from services.model_acceptance import ModelLicenceNotAccepted

    try:
        _ensure_omnivoice_licence()
    except ModelLicenceNotAccepted:
        logger.info("Preload skipped: the OmniVoice model licence is not accepted yet.")
        return
    try:
        # Warm-up is gated on LOCAL availability only — never a Hub API
        # probe. The old `model_info(checkpoint)` probe proved the repo
        # exists on huggingface.co, NOT that this machine has it installed,
        # so on any networked machine with an uninstalled model (fresh
        # install, empty-cache CI/test run) every app boot silently pulled
        # the multi-GB checkpoint in a background thread the moment lifespan
        # started — violating this function's "if models aren't installed
        # yet, silently exits" contract. The cache-only check also never
        # constructs an HTTP session, so the #959 class (broken
        # ALL_PROXY/HTTPS_PROXY=socks5:// env raising at client
        # construction) can't false-negative it, and startup stays free of
        # network calls (local-first). Uses the same resolver as the load
        # path (#693) so a leaked engine id can't skew the probe.
        checkpoint = resolve_omnivoice_checkpoint()
        if not _checkpoint_in_local_cache(checkpoint):
            logger.info(
                "Preload skipped: %s is not installed locally — the model "
                "will load (and download if requested) on first use.",
                checkpoint,
            )
            return

        logger.info("Preloading TTS model in background…")
        _last_used = time.time()
        async with _model_lock:
            if model is None:
                model = await diagnostic_reports.await_owned(_load_model_with_timeout(), diagnostic_epoch)
        logger.info("Preload complete — model ready.")
    except ModelLoadInterruptedByShutdown:
        # Expected teardown (#1174): the backend was shut down while the
        # preload was still loading weights. Info, no traceback — a WARNING
        # with a stack here is exactly the crash-shaped noise the
        # classification exists to prevent.
        logger.info("Model preload stopped: shutdown during load — benign.")
    except Exception as e:
        # See the matching exc_info note on the _load_model_sync handler above
        # (#1000 class) — the full chain, not just str(e), is what actually
        # distinguishes a real dependency problem from a shutdown-interrupted
        # import.
        if diagnostic_epoch is not None:
            diagnostic_reports.capture_failure("model_load", error=e, engine_id="omnivoice", expected_epoch=diagnostic_epoch)
        logger.warning("Model preload failed (non-fatal): %s", e, exc_info=e)
        # Non-fatal must not mean invisible (#1415). A broken dependency in the
        # model's import chain fails here and nowhere else until the user tries
        # to generate — so the app starts clean, reports itself healthy, and
        # simply produces nothing, which is how the reporter's environment
        # looked. Record it on the status the UI already reads, with the
        # classified remedy attached; the next successful load clears it.
        try:
            from core.failure import build_failure

            from core.failure import describe_exception

            # The whole chain, not just the surface: transformers reports a
            # broken dependency as a lazy-attribute error and keeps the real
            # cause in __cause__, so classifying the outermost message alone
            # loses the only part that names a remedy.
            reason = " | ".join(
                describe_exception(exc) for exc in _exception_chain(e)
            ) or describe_exception(e)
            failure = build_failure(
                reason, stage="model-preload", include_diagnostic=False,
            )
            detail = failure.get("hint") or failure.get("reason") or str(e)
        except Exception:  # noqa: BLE001 — never lose the warning to this
            # NOT str(e): the whole point of build_failure is that it sanitizes,
            # and an exception message routinely carries absolute paths — i.e.
            # the user's account name — which this string is about to publish
            # through /model/status (CWE-532; CodeRabbit). A fixed message that
            # points at the log beats leaking one into the API.
            detail = (
                "The TTS model could not be loaded. Settings → Logs → Backend "
                "has the full error."
            )
        # `sub_stage` is a public API enum and the frontend keys failure state
        # off `error`. Keep the human-readable word "failed" in the detail,
        # not in the state machine (#1695).
        _set_loading("error", detail, error=detail)

def get_model_status():
    is_loaded = model is not None
    # asyncio.Lock exposes .locked() on all supported Python versions; wrap in try for safety.
    try:
        is_loading = (not is_loaded) and _model_lock.locked()
    except Exception:
        is_loading = False

    status = "loading" if is_loading else ("ready" if is_loaded else "idle")
    checkpoint = None
    loaded_at = None
    if is_loaded:
        checkpoint = getattr(model, "_voicestudio_checkpoint", None)
        loaded_at = getattr(model, "_voicestudio_loaded_at", None)
        if not checkpoint:
            try:
                checkpoint = resolve_omnivoice_checkpoint()
            except Exception:
                # Status is a recovery surface. A broken preferences layer
                # must not turn a resident-model query into a 500.
                logger.debug("Could not resolve resident model identity", exc_info=True)

    result = {
        "loaded": is_loaded,
        "loading": is_loading,
        "status": status,
    }
    if checkpoint is not None:
        result["checkpoint"] = checkpoint
    if loaded_at is not None:
        result["loaded_at"] = loaded_at
    # Attach sub-stage detail only while it describes the current resident/load
    # state, or when a failure must remain actionable. A completed model can be
    # unloaded while the last successful "ready" detail remains in memory.
    # Publishing that stale detail alongside status=idle/loaded=false gives
    # clients two contradictory readiness states.
    sub = _loading_detail.get("sub_stage")
    err = _loading_detail.get("error")
    if sub and (is_loading or is_loaded or err):
        result["sub_stage"] = sub
        result["detail"] = _loading_detail.get("detail", "")
        progress = _loading_detail.get("progress")
        if progress is not None:
            result["progress"] = progress
        if err:
            result["error"] = err
    return result

def _resolve_idle_timeout() -> float:
    """In-process model idle timeout in seconds (MM2-05): prefs store → env →
    core.config default, env winning. Resolved per-tick so a settings change
    takes effect without a restart."""
    try:
        from core import prefs
        return float(prefs.resolve(
            "idle_timeout_seconds",
            env="OMNIVOICE_IDLE_TIMEOUT_S",
            default=IDLE_TIMEOUT_SECONDS,
        ))
    except (TypeError, ValueError, ImportError):
        return float(IDLE_TIMEOUT_SECONDS)


async def run_release(fn, *args):
    """Run blocking memory-release work on a worker thread (#3558).

    Releasing device memory (gc over the weights, cudaFree waiting on the
    device, sidecar shutdown) must not run on the event loop, where it stalls
    every request, health checks included. If the awaiting task is cancelled,
    this still waits for the worker before re-raising, so a caller holding
    ``_model_lock`` never releases it while an unload is still running.
    """
    task = asyncio.ensure_future(asyncio.to_thread(fn, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.wait({task})
            except asyncio.CancelledError:
                continue  # already cancelling; the worker still has to finish
        if not task.cancelled() and task.exception() is not None:
            logger.warning("memory release failed after cancellation", exc_info=task.exception())
        raise


def _release_idle_model() -> None:
    """Unload the idle shared model; a failure must not end the idle reaper."""
    try:
        # A native extension or library calling sys.exit() during the unload
        # would otherwise end the whole backend silently (#3887).
        contain_system_exit(unload_shared_model, "idle model unload")()
    except Exception:  # noqa: BLE001 — the reaper must never kill idle_worker
        logger.warning("idle model unload failed", exc_info=True)


def _release_idle_side_models(idle_timeout: float) -> None:
    """Release the warm ASR and watermark models that sat unused past the timeout."""
    # The capture/dictation ASR was never idle-released — so once a user
    # dictated, its model stayed resident for the life of the process while
    # the TTS model dutifully freed its 3.8 GB. On a 16 GB Mac that left the
    # backend sitting at ~6.2 GB idle, which is what tipped it into the
    # memory pressure that gets it killed mid-generate (#1076/#1092/#1093/
    # #1101). Give it the same bargain the TTS model already makes. Held
    # off while a live dictation stream has a lease, so nothing is unloaded
    # mid-sentence.
    try:
        from services.asr_backend import (
            release_idle_capture_backend,
            release_transcription_backend,
        )

        def _release_asr():
            released = release_idle_capture_backend(idle_timeout)
            # The warm transcription ASR gets the same idle bargain.
            if release_transcription_backend(idle_timeout) or released:
                free_vram()

        contain_system_exit(_release_asr, "idle capture-ASR release")()
    except Exception:  # noqa: BLE001 — the reaper must never kill idle_worker
        logger.warning("idle capture-ASR release failed", exc_info=True)
    # Engines that keep a model server between requests (the opt-in OmniVoice
    # GGUF resident server) hold VRAM in a child process the paths above never see.
    try:
        from services.tts_backend import release_idle_resident_servers

        contain_system_exit(
            lambda: release_idle_resident_servers(idle_timeout), "idle resident-server release"
        )()
    except Exception:  # noqa: BLE001 — the reaper must never kill idle_worker
        logger.warning("idle resident-server release failed", exc_info=True)
    # Same bargain for the AudioSeal watermark models, which loaded on the
    # first embed and were never released. Deliberately only here and not
    # in the make-room paths: watermarking runs immediately *after* a
    # generate, so evicting it just before one would only buy a reload.
    try:
        from services.watermark import release_idle_models

        contain_system_exit(
            lambda: release_idle_models(idle_timeout), "idle watermark-model release"
        )()
    except Exception:  # noqa: BLE001 — the reaper must never kill idle_worker
        logger.warning("idle watermark-model release failed", exc_info=True)


async def idle_worker():
    while True:
        await asyncio.sleep(30)
        idle_timeout = _resolve_idle_timeout()
        # Releasing device memory is blocking work: gc over a multi-GB model,
        # cudaFree (which waits for the whole device, including a job another
        # thread is still running), allocator and cuBLAS cleanup. On the event
        # loop it froze every request, health checks included, until the app
        # reported the backend "running but not responding" right after
        # "Idle timeout reached" (#3558). It runs on a worker thread; the model
        # lock is still held across it, so no load can interleave.
        async with _model_lock:
            if model is not None and time.time() - _last_used > idle_timeout:
                logger.info("Idle timeout reached. Unloading VoiceStudio model to free VRAM.")
                await run_release(_release_idle_model)
        await run_release(_release_idle_side_models, idle_timeout)

def release_tts_side_caches(*, keep_passage_choices=False):
    """Drop caches keyed to the TTS model, for when the model itself is released.

    The voice-clone prompt cache (services.tts_backend) holds encoded reference
    tensors belonging to *this* model instance. If the model is unloaded but the
    prompts survive, an "unload" no longer means unload (#1119) — they sit in the
    very memory the unload was reclaiming (``_offload_unified_memory`` drops the
    model precisely to hand that RAM to the ASR model).

    Previously only ``OmniVoiceBackend.unload()`` cleared them, which sufficed
    while the cache was adapter-only. The native ``/generate`` path now populates
    it too, and that path unloads through *here*, never through the adapter.

    Reached through ``sys.modules`` rather than an import, deliberately:
    ``tts_backend`` already imports this module, so importing it back would close
    a real cycle — and doing it at *import* time (e.g. a registration hook) drags
    ``core.config`` in earlier than it is today, which perturbs DATA_DIR binding.
    A plain lookup has neither problem, and is exactly right besides: if the module
    was never imported, it has no cache to clear.

    Best-effort by construction — cache hygiene must never be able to break an
    unload, because a failed unload is how the backend gets OOM-killed.
    """
    mod = sys.modules.get("services.tts_backend")
    if mod is None:
        return
    try:
        mod.clear_clone_prompt_cache(keep_passage_choices=keep_passage_choices)
    except Exception:  # noqa: BLE001
        logger.debug("clone-prompt cache clear failed during unload", exc_info=True)


def _clear_cublas_workspaces(torch) -> None:
    """Drop cuBLAS's per-handle workspaces before emptying the cache.

    Measured on a 4090: after unloading the model, ``empty_cache()`` left
    803 MB reserved with 8.5 MB allocated. A segment dump explained it —
    **one** 803 MB segment, 794.7 MB of it inactive-but-split, pinned by a
    single live 8,519,680-byte block. That number is cuBLAS's default
    workspace. It is taken from the caching allocator on first use, it lands
    inside whatever segment the model load had just grown, and it is held for
    the life of the cuBLAS handle — so one 8.5 MB block kept three quarters of
    a gigabyte from ever going back to the driver, no matter how many times
    the user pressed Flush Memory.

    Clearing the workspaces first lets the whole segment go. The next cuBLAS
    call re-allocates one, which is why this belongs here (on the unload
    paths) and not on any hot path.

    Private API, so it is optional by construction: a torch build without it
    keeps today's behaviour rather than failing an unload.
    """
    clear = getattr(getattr(torch, "_C", None), "_cuda_clearCublasWorkspaces", None)
    if clear is None:
        return
    try:
        clear()
    except Exception:  # noqa: BLE001 — freeing memory must never raise
        logger.debug("clearing cuBLAS workspaces failed", exc_info=True)


def _active_accelerator_name(torch):
    """The device type this host runs inference on, when torch can say.

    Engine sidecars resolve their device with
    ``torch.accelerator.current_accelerator(check_available=True)`` (see
    ``engines/moss_tts_v15``), so the flush has to ask the same question — on a
    hybrid host where CUDA also reports available, the accelerator the engines
    actually synthesize on is the one whose cache must go back.

    ``None`` means this build cannot answer (pre-2.6 has no ``torch.accelerator``,
    or probing raised on an optional driver); callers then probe the backends
    the build ships.
    """
    current = getattr(getattr(torch, "accelerator", None), "current_accelerator", None)
    if current is None:
        return None
    try:
        accel = current(check_available=True)
    except Exception:  # noqa: BLE001 — probing optional drivers can fail
        return None
    return getattr(accel, "type", None)


def release_device_cache(*, device: str | None = None, raise_on_failure: bool = False) -> None:
    """Release the chosen device's cached blocks, or the active accelerator's.

    The narrow primitive behind ``free_vram()``: no ``gc.collect()`` and no
    cuBLAS workspace clear, because the callers that need it most — the
    per-segment release in dubbing, the OOM retry guard — sit on a hot path
    where a full collection is the wrong price for dropping the allocator's
    cache.

    By default it follows the accelerator used by engines that select through
    ``torch.accelerator`` (CUDA, MPS, XPU or NPU). Callers that select their
    own device, such as NLLB, pass that device explicitly so a hybrid host
    never flushes a different allocator.

    Best-effort by default: freeing memory must not fail the request, so a
    broken backend is logged and swallowed. ``raise_on_failure`` restores
    ``free_vram()``'s original contract for unload callers that report a failed
    flush to the user.
    """
    if device is None:
        from core.device_caps import gpu_probe_skipped

        # CPU was chosen: no accelerator holds a cache, and probing for one
        # would initialise the driver that choice avoids (#4006).
        if gpu_probe_skipped():
            return
    torch = _lazy_torch()
    try:
        name = str(device).split(":", 1)[0] if device is not None else _active_accelerator_name(torch)
        if name == "cpu" and device is not None:
            return
        if name and name != "cpu":
            empty_cache = getattr(getattr(torch, name, None), "empty_cache", None)
            if empty_cache is not None:
                empty_cache()
                return
            if device is not None:
                return
        # No usable answer from torch.accelerator: probe the backends this build
        # ships, in the order the host prefers them.
        for name in ("cuda", "mps", "xpu", "npu"):
            backend = getattr(torch, name, None)
            is_available = getattr(backend, "is_available", None)
            empty_cache = getattr(backend, "empty_cache", None)
            if is_available is None or empty_cache is None or not is_available():
                continue
            empty_cache()
            return
    except Exception:  # noqa: BLE001 — freeing memory must never raise
        if raise_on_failure:
            raise
        logger.debug("releasing the device cache failed")


def free_vram():
    """Release cached GPU memory on any accelerator (CUDA, MPS, XPU, NPU)."""
    torch = _lazy_torch()
    import gc
    gc.collect()
    if torch.cuda.is_available():
        _clear_cublas_workspaces(torch)
    release_device_cache(raise_on_failure=True)
    _release_mlx_cache()


def bound_mlx_cache() -> None:
    """Stop a loaded MLX model from hoarding freed memory between requests.

    MLX keeps freed buffers for reuse, by default up to nearly all of the Mac's
    memory, and every new text or audio length leaves buffers of another size.
    Every MLX loader calls this first; the limit is process-wide and covers idle
    buffers only, never what a request may allocate.
    """
    try:
        import mlx.core as mx

        # A quarter: smaller limits measured slower, because buffers are remade.
        mx.set_cache_limit(int(mx.device_info()["memory_size"]) // 4)
    except Exception:  # noqa: BLE001 — a memory saving must never stop a load
        logger.debug("limiting the MLX buffer cache failed", exc_info=True)


def _release_mlx_cache() -> None:
    """Return MLX's buffer cache to the system when MLX is in use (#4573).

    MLX engines (MLX Whisper, mlx-audio TTS) allocate through MLX, not torch,
    so torch's ``empty_cache`` never reaches the buffers MLX keeps for reuse.
    Only already-freed buffers are returned; live arrays are untouched. MLX is
    never imported here: a process that has not loaded it has nothing cached.
    """
    import sys

    mx = sys.modules.get("mlx.core")
    clear = getattr(mx, "clear_cache", None)
    if clear is None:
        return
    try:
        clear()
    except Exception:  # noqa: BLE001 — freeing memory must never raise
        logger.debug("clearing the MLX buffer cache failed", exc_info=True)


def release_after_oom(error: BaseException) -> None:
    """Give an out-of-memory failure's device memory back to the driver.

    ``free_vram()`` alone frees nothing here: OOM handlers run inside
    ``except`` while ``error.__traceback__`` still pins every frame between
    the handler and the allocation that failed, and those frames' locals hold
    the activations. ``gc.collect()`` cannot reclaim them and ``empty_cache()``
    only returns blocks the allocator already considers free, so the device
    stays full and every later request fails the same way until a restart —
    on Intel XPU the next kernel launch gets UR_RESULT_ERROR_OUT_OF_DEVICE_MEMORY
    with ~11 GB still held. Clearing the finished frames (and those of every
    chained exception) drops the activations first; the frame that is still
    executing is skipped by ``traceback.clear_frames``. Best-effort, never
    raises.
    """
    import traceback

    pending: list[BaseException] = [error]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        try:
            traceback.clear_frames(current.__traceback__)
        except Exception:  # noqa: BLE001 — reclaim is best-effort
            logger.debug("clearing OOM traceback frames failed", exc_info=True)
        pending.extend((current.__cause__, current.__context__))
    try:
        free_vram()
    except Exception:  # noqa: BLE001 — reclaim is best-effort
        logger.debug("VRAM reclaim after OOM failed", exc_info=True)


def unload_shared_model() -> bool:
    """Drop the shared VoiceStudio model and actually give the memory back.

    The order is the entire point of this function. Clearing the reference has
    to come FIRST, then the allocator caches. ``free_vram()`` run while
    ``model`` is still bound releases nothing: the weights are still reachable,
    so ``gc.collect()`` keeps them and ``empty_cache()`` only returns blocks
    the allocator already considered free. The reference drops a moment later,
    the weights go back into torch's cache, and nobody ever hands that cache to
    the driver — so the unload is logged, the engine is dropped from the
    registry, and ``nvidia-smi`` does not move.

    Six call sites open-coded this pair and one of them had it inverted — the
    one the engine-registry sweep reaches. The backend therefore sat on 3.6 GB
    indefinitely while reporting the engine released, and every other path
    looked fine (#1495). One helper,
    so there is one ordering and nowhere left to get it wrong.

    Takes no lock of its own: the sync engine-registry path
    (``OmniVoiceBackend.unload``) cannot await one, and callers that do hold
    ``_model_lock`` simply keep holding it across the call. Assignment is
    GIL-atomic, so the worst a race costs is a redundant reload. Idempotent —
    returns False when nothing was resident.
    """
    global model, _ram_offload
    if model is None:
        return False
    # Register before clearing the reference so an admission that sees
    # model None also sees this unload still in flight.
    _begin_tts_unload()
    try:
        model = None
        _ram_offload = None
        release_tts_side_caches()
        # Cached OmniVoiceBackend adapters hold their own strong ref to the
        # model (#4355); without this the weights survive the unload.
        _mod = sys.modules.get("services.tts_backend")
        if _mod is not None:
            _mod.drop_omnivoice_instance_refs()
        free_vram()
    finally:
        _end_tts_unload()
    return True


# Intel integrated Xe/Arc GPUs (e.g. Lunar Lake 130V/140V) allocate model
# weights in system RAM, so they are unified-memory devices. Detect that case
# first; the rest of the stack stays unchanged.


def _xpu_is_unified_memory() -> bool:
    """True only for a single integrated Intel Arc XPU.

    Uses the device properties' ``is_integrated_gpu`` flag. (``local_mem_size``
    is per-work-group memory, not device memory, so it cannot tell integrated
    from discrete.) A discrete Arc card, a multi-XPU box, a non-Intel device,
    or a torch build that does not expose the flag all keep the dedicated
    path. Never raises: an unreadable property falls back to dedicated,
    preserving behaviour on non-Intel XPU hosts.
    """
    torch = _lazy_torch()
    if not (hasattr(torch, "xpu") and torch.xpu.is_available()):
        return False
    try:
        if torch.xpu.device_count() != 1:
            return False
        props = torch.xpu.get_device_properties(0)
        integrated = getattr(props, "is_integrated_gpu", None)
        name = str(getattr(props, "name", "")).lower()
    except Exception:  # noqa: BLE001 — a probe must never break the caller
        return False
    if integrated is not True:
        return False
    return "intel" in name and "arc" in name


def _has_dedicated_vram():
    """Check if the current device has limited dedicated VRAM that needs offloading."""
    torch = _lazy_torch()
    if torch.cuda.is_available():
        return True
    if hasattr(torch, "xpu") and torch.xpu.is_available():
        return not _xpu_is_unified_memory()
    if hasattr(torch, "npu") and torch.npu.is_available():
        return True
    return False



# Free RAM below which the TTS model is released before ASR loads on a
# unified-memory machine. WhisperX large-v3 needs ~3 GB plus VAD and overhead,
# so a box with less than this much headroom cannot hold both — and on a Mac the
# loser is the whole backend process (the OS kills it). Tunable for bigger boxes.
_UNIFIED_OFFLOAD_HEADROOM_GB = float(
    os.environ.get("OMNIVOICE_UNIFIED_OFFLOAD_HEADROOM_GB", "6.0")
)


def _offload_unified_memory(*, force: bool = False) -> bool:
    """Release the TTS model on a unified-memory host when RAM is tight or forced.

    Returns True when the model was actually released. Never raises — a failure
    to make room must not abort the transcription that asked for it."""
    global model
    try:
        from services.memory_budget import available_memory

        free_gb = available_memory().get("ram_available_gb")
        if not force and free_gb is not None and free_gb > _UNIFIED_OFFLOAD_HEADROOM_GB:
            return False  # plenty of room — keep the model warm, pay no reload
        logger.info(
            "Unified memory tight (%s GB free) — releasing the TTS model so ASR has room "
            "(it reloads on the next generation).",
            "unknown" if free_gb is None else f"{free_gb:.1f}",
        )
        unload_shared_model()
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning("unified-memory TTS offload failed (continuing): %s", e)
        return False


def offload_tts_for_asr(*, force_unified_release: bool = False) -> bool:
    """Move TTS model to CPU to free VRAM for ASR (WhisperX large-v3).

    On a 7-8 GB laptop GPU the TTS model (~2.4 GB) and WhisperX large-v3
    (~3 GB) plus the VAD model can't coexist. Offloading the TTS model to
    CPU before transcription prevents CUDA OOM, then restore_tts_after_asr()
    moves it back.

    Works on CUDA (NVIDIA + ROCm) and Intel XPU. ``force_unified_release``
    releases the model even when the unified-memory headroom would normally
    keep it warm; callers such as the clone-reference path use it when the
    cold ASR load is itself the risk (a trace-less host reset), not just OOM.

    Returns False only when a unified-memory release was refused because a
    generation is still using the model; callers doing optional ASR should skip
    it then. A forced release on integrated Arc holds exclusive placement until
    ``restore_tts_after_asr()`` runs, so callers must always pair the two.
    """
    global model
    torch = _lazy_torch()
    if model is None:
        if force_unified_release and not _has_dedicated_vram() and _xpu_is_unified_memory():
            # Nothing to unload, but a cold TTS load must still wait through
            # this reference ASR (joins an active hold or starts one).
            return _admit_forced_asr(release=False)
        return True
    if not _has_dedicated_vram():
        # UNIFIED MEMORY (Apple Silicon / CPU). Moving the model "to CPU" frees
        # nothing here — it is the same physical RAM — which is why this used to
        # bail out entirely. But the conclusion was wrong: the fix on unified
        # memory isn't to MOVE the model, it's to RELEASE it.
        #
        # Holding the ~3.8 GB TTS model resident while WhisperX large-v3 (~3 GB)
        # loads on top of it is what gets the backend OOM-killed mid-dub on a
        # 16 GB Mac (#1119) — the transcribe stream just dies. Unload it and the
        # room is real. get_model() lazily reloads on the next TTS use, so the
        # only cost is that reload, and only when memory was actually tight.
        # Only the integrated Intel Arc case forces a release; on Apple Silicon
        # or CPU-only unified boxes the old headroom window stays in charge,
        # because those machines are not the host-reset case this guards.
        if not _xpu_is_unified_memory():
            _offload_unified_memory(force=False)
            return True
        # Integrated Arc: like the dedicated branch, wait for active
        # tts_inference() slots before releasing the model under them.
        if not force_unified_release:
            if not _acquire_exclusive_placement(_ASR_PLACEMENT_WAIT_S):
                logger.warning(
                    "TTS release for ASR refused: a generation is still using the model."
                )
                return False
            try:
                _offload_unified_memory(force=False)
            finally:
                _release_exclusive_placement()
            return True
        # Forced (clone-reference ASR): join the reference-counted hold that
        # keeps placement exclusive until every such op has called
        # restore_tts_after_asr(), so a concurrent generate's cold TTS load
        # waits instead of loading beside WhisperX.
        return _admit_forced_asr(release=True)
    try:
        # Check if there's enough free VRAM to skip offloading
        if torch.cuda.is_available():
            free_mem = torch.cuda.mem_get_info()[0]
            if free_mem > 8 * 1024 ** 3:  # > 8 GB free → skip offload
                return True
    except Exception:
        pass
    m = model
    if not _acquire_exclusive_placement(_ASR_PLACEMENT_WAIT_S):
        logger.warning("TTS offload for ASR skipped: a generation is still using the model.")
        return True
    try:
        logger.info("Offloading TTS model to CPU to free VRAM for ASR...")
        _relocate_shared_model(m, "cpu")
        logger.info("TTS model offloaded. VRAM freed for ASR.")
    except Exception as e:
        logger.warning("TTS offload failed: %s", e)
    finally:
        _release_exclusive_placement()
    return True


def restore_tts_after_asr():
    """Move TTS model back to the GPU after ASR completes."""
    global model, _ram_offload
    torch = _lazy_torch()
    # End a forced integrated-Arc reference-ASR hold first: the model is None
    # after that release, so the early return below would otherwise skip it.
    _leave_unified_asr_hold()
    if model is None:
        return
    if not _has_dedicated_vram():
        # Nothing to restore on unified memory: offload UNLOADED the model, and
        # get_model() reloads it lazily on the next TTS call. Reloading it here
        # would just re-occupy the RAM we freed, right when the dub still has
        # translation and synthesis ahead of it.
        return
    try:
        device = get_best_device()
        if device in ("cuda", "xpu"):
            m = model
            if not _acquire_exclusive_placement(_ASR_PLACEMENT_WAIT_S):
                # The next inference restores placement before it runs.
                logger.warning("TTS restore after ASR deferred: the model is in use.")
                return
            try:
                logger.info("Restoring TTS model to %s...", device)
                _relocate_shared_model(m, device)
                _ram_offload = None  # back on the device, whoever moved it off
            finally:
                _release_exclusive_placement()
    except Exception as e:
        logger.warning("TTS restore to %s failed: %s", get_best_device(), e)


def _first_param_device(obj):
    """Device the weights of ``obj`` actually live on, or None if undeterminable.

    The TTS runtime is a wrapper object, not necessarily an ``nn.Module``, so
    fall back to the first sub-module that owns parameters. Never raises.
    """
    try:
        params = getattr(obj, "parameters", None)
        if callable(params):
            for p in params():
                return p.device
    except Exception:  # noqa: BLE001 — a probe must never break generation
        pass
    try:
        torch = _lazy_torch()
        for v in vars(obj).values():
            if isinstance(v, torch.nn.Module):
                for p in v.parameters():
                    return p.device
    except Exception:  # noqa: BLE001
        pass
    return None


def _stranded_tts_target():
    """Target device string when the loaded TTS model is stranded off it, else None.

    Ordered cheapest-first so the hot path (model already on the accelerator)
    costs a single parameter probe: anything not sitting on CPU is by
    definition not stranded, because the only thing that moves the model is
    ``offload_tts_for_asr()`` and it only ever moves it to CPU.
    """
    m = model
    if m is None:
        return None
    # Offloaded to RAM by the opt-in post-generation offload (#2618): restore
    # to the recorded device. Checked BEFORE the parameter probe so a caller
    # arriving mid-move (some weights still on the GPU) still waits for the
    # move and restores, instead of generating on a half-moved model. Also
    # the only way MPS gets restored — the unified-memory bail below is for
    # the ASR offload, which releases the model there instead of moving it.
    offloaded = _ram_offload
    if offloaded is not None and offloaded[0] == id(m):
        return offloaded[1]
    dev = _first_param_device(m)
    if dev is None or getattr(dev, "type", None) != "cpu":
        return None
    if not _has_dedicated_vram():
        # Unified memory / CPU-only: the offload RELEASES the model rather than
        # moving it, and CPU is the legitimate home here. Nothing to heal.
        return None
    try:
        target = get_best_device()
    except Exception:  # noqa: BLE001
        return None
    return target if target in ("cuda", "xpu") else None


def _restore_tts_placement() -> bool:
    """Move the stranded/offloaded shared model back. Caller holds exclusive
    placement (see :func:`tts_inference`). Never raises."""
    global _ram_offload
    target = _stranded_tts_target()
    m = model
    if target is None or m is None:
        return False
    planned = _ram_offload is not None and _ram_offload[0] == id(m)
    try:
        if planned:
            logger.info("Restoring the TTS model from system RAM to %s for this generation.", target)
        else:
            logger.warning(
                "TTS model found stranded on CPU (an ASR offload was never restored) — "
                "moving it back to %s; generation would otherwise run 10-50x slower (#1191).",
                target,
            )
        _relocate_shared_model(m, target)
        if planned:
            _ram_offload = None
        return True
    except Exception as e:  # noqa: BLE001
        logger.warning("TTS placement restore to %s failed (staying on CPU): %s", target, e)
        # A move that fails part-way (the GPU filled up meanwhile) leaves
        # weights split across devices, which fails every generate. Put
        # it all back on CPU so generation still works, just slower; a
        # planned offload keeps its record so the next generation retries.
        try:
            _relocate_shared_model(m, "cpu")
        except Exception:  # noqa: BLE001
            logger.debug("TTS fallback move to CPU failed", exc_info=True)
        return False


def ensure_tts_on_device() -> bool:
    """Move the TTS model back onto its target device if it was stranded on CPU
    (an unbalanced ASR offload, #1191) or offloaded to RAM after generation
    (#2618).

    Returns True when a move actually happened. Never raises and never waits
    for a running inference: while one holds the model, the move is left to
    the next :func:`tts_inference` entry, which restores before it runs.
    """
    if _stranded_tts_target() is None:
        return False  # hot path: one probe, no lock
    if not _acquire_exclusive_placement(0.0):
        return False
    try:
        return _restore_tts_placement()
    finally:
        _release_exclusive_placement()


async def _heal_tts_placement() -> None:
    """Async wrapper for :func:`ensure_tts_on_device` used by ``get_model()``.

    The cheap mismatch probe runs inline; the rare actual move is dispatched to
    the **GPU pool** so it serializes against in-flight inference — moving a
    shared model's weights underneath a running ``generate()`` is the one way
    this could make things worse than the bug it fixes. The pool that can
    strand a model is always 1-worker (``offload_tts_for_asr`` only fires below
    8 GB free VRAM, and ``_workers_for_free_vram`` gives such a host a single
    worker), so occupying a slot is genuine mutual exclusion there.
    """
    if _stranded_tts_target() is None:
        return
    if running_on_gpu_pool():
        # Reached from a GPU-pool thread — OmniVoiceBackend._ensure_loaded()
        # bootstraps a fresh loop with asyncio.run(get_model()) from inside
        # generate(). We already hold the GPU slot, so we already have the
        # exclusion the move needs; awaiting our own pool (or the model lock
        # held by the loop that is waiting on us) would deadlock. Move inline.
        ensure_tts_on_device()
        return
    async with _model_lock:
        if _stranded_tts_target() is None:
            return  # another caller healed it while we waited
        try:
            await asyncio.get_running_loop().run_in_executor(
                _get_gpu_pool(), ensure_tts_on_device
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("TTS placement self-heal could not run: %s", e)

# ── Placement guard: inference vs. moving the shared model ────────────────
# Every inference on the shared TTS model (generate_with_cached_ref and
# OmniVoiceBackend.generate_batch in services.tts_backend) holds a shared slot
# through tts_inference(). Every move of the model between devices (ASR
# offload/restore, the post-generation offload, the placement restore) needs
# EXCLUSIVE placement, granted only while no inference holds a slot, and new
# inference waits until the move ends. A GPU-pool slot is not that exclusion:
# a multi-worker CUDA pool runs several generations at once, and moving
# weights under one of them fails it (or worse, mixes devices mid-step).
_placement_cond = threading.Condition()
_inference_active = 0
_placement_exclusive = False
# How long the dub's ASR offload/restore wait for a running generation to
# finish before skipping the move (the next inference heals placement).
_ASR_PLACEMENT_WAIT_S = 30.0


def _acquire_exclusive_placement(wait_s: float) -> bool:
    """Exclusive right to move the shared model; False if not granted within
    ``wait_s`` (0 = don't wait) because inference holds it or another move runs."""
    global _placement_exclusive
    deadline = time.monotonic() + max(0.0, wait_s)
    with _placement_cond:
        while _placement_exclusive or _inference_active > 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            _placement_cond.wait(remaining)
        _placement_exclusive = True
        return True


# Reference count of forced integrated-Arc reference-ASR ops holding exclusive
# placement (see offload_tts_for_asr). Guarded by _placement_cond. Each op's
# join is recorded on its thread, so restore_tts_after_asr() releases only its
# own hold; placement is freed and waiters woken when the count reaches 0.
_unified_asr_holds = 0
_asr_hold_tls = threading.local()
# Bound on how long a cold TTS load waits for those ASR ops to finish.
_UNIFIED_ASR_HOLD_WAIT_S = 300.0


def _join_unified_asr_hold(wait_s: float) -> bool:
    """Join the hold, starting it (exclusive placement) if none is active.
    False when placement could not be acquired within ``wait_s``."""
    global _unified_asr_holds
    with _placement_cond:  # reentrant: lets acquire+count be one atomic step
        if _unified_asr_holds == 0 and not _acquire_exclusive_placement(wait_s):
            return False
        _unified_asr_holds += 1
    _asr_hold_tls.tokens = getattr(_asr_hold_tls, "tokens", 0) + 1
    return True


def _leave_unified_asr_hold() -> None:
    """Release this thread's own hold, if any (no-op without one)."""
    global _unified_asr_holds
    if getattr(_asr_hold_tls, "tokens", 0) <= 0:
        return
    _asr_hold_tls.tokens -= 1
    with _placement_cond:
        _unified_asr_holds -= 1
        last = _unified_asr_holds == 0
    if last:
        _release_exclusive_placement()  # notify_all wakes load waiters


# Cold TTS loads and unloads currently in flight (guarded by _placement_cond).
# A forced ASR admission waits for both to drain, so it never overlaps a load
# or an unload whose model reference is already cleared but not yet freed.
_tts_loads_in_flight = 0
_tts_unloads_in_flight = 0


def _begin_tts_unload() -> None:
    global _tts_unloads_in_flight
    with _placement_cond:
        _tts_unloads_in_flight += 1


def _end_tts_unload() -> None:
    global _tts_unloads_in_flight
    with _placement_cond:
        _tts_unloads_in_flight -= 1
        _placement_cond.notify_all()


def _begin_tts_load(timeout: float = _UNIFIED_ASR_HOLD_WAIT_S) -> None:
    """Block a cold TTS load while forced reference ASR ops hold the device,
    then register it as in flight. Bounded; on timeout the load proceeds as it
    did before the hold existed."""
    global _tts_loads_in_flight
    deadline = time.monotonic() + timeout
    with _placement_cond:
        while _unified_asr_holds > 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                logger.warning("TTS load proceeding: reference ASR hold timed out.")
                break
            _placement_cond.wait(remaining)
        _tts_loads_in_flight += 1


def _end_tts_load() -> None:
    global _tts_loads_in_flight
    with _placement_cond:
        _tts_loads_in_flight -= 1
        _placement_cond.notify_all()


def _wait_tts_idle(timeout: float) -> bool:
    """Wait until no TTS load or unload is in flight. False on timeout."""
    deadline = time.monotonic() + timeout
    with _placement_cond:
        while _tts_loads_in_flight > 0 or _tts_unloads_in_flight > 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            _placement_cond.wait(remaining)
        return True


def _admit_forced_asr(*, release: bool) -> bool:
    """Admit one forced reference-ASR op on integrated Arc: join the hold,
    release the TTS model (when ``release``), and wait for any in-flight
    load/unload to finish. On any failure this op's hold is dropped and False
    is returned so the caller skips the optional ASR."""
    if not _join_unified_asr_hold(_ASR_PLACEMENT_WAIT_S):
        logger.warning(
            "TTS release for ASR refused: a generation is still using the model."
        )
        return False
    try:
        if release and not _offload_unified_memory(force=True):
            logger.warning("TTS release for ASR failed; skipping reference ASR.")
            _leave_unified_asr_hold()
            return False
        if not _wait_tts_idle(_ASR_PLACEMENT_WAIT_S):
            logger.warning(
                "TTS release for ASR refused: a model load/unload is still in flight."
            )
            _leave_unified_asr_hold()
            return False
    except BaseException:
        _leave_unified_asr_hold()
        raise
    return True


def _release_exclusive_placement() -> None:
    global _placement_exclusive
    with _placement_cond:
        _placement_exclusive = False
        _placement_cond.notify_all()


@contextlib.contextmanager
def tts_inference():
    """Hold the shared TTS model in place for one inference call.

    Waits while a move is in progress; the first inference to arrive with the
    model off its device (offloaded to RAM, or stranded by an ASR offload)
    restores it before running, so a generation that passed ``get_model()``
    just before an offload still runs on the device. Re-entrant across
    threads: nested calls while a slot is held just share it.
    """
    global _inference_active, _placement_exclusive
    restore = False
    with _placement_cond:
        while _placement_exclusive:
            _placement_cond.wait()
        if _inference_active == 0 and _stranded_tts_target() is not None:
            _placement_exclusive = True
            restore = True
        else:
            _inference_active += 1
    if restore:
        try:
            _restore_tts_placement()
        finally:
            with _placement_cond:
                _placement_exclusive = False
                _inference_active += 1
                _placement_cond.notify_all()
    try:
        yield
    finally:
        with _placement_cond:
            _inference_active -= 1
            if _inference_active == 0:
                _placement_cond.notify_all()


# FlashInfer keeps device state outside the module's parameters: fused weight
# copies (_fi_w_qkv / _fi_w_gate_up), its attention runner's workspace and,
# in graph mode, captured CUDA graphs bound to the old weight storage.
# ``.to()`` moves none of it, so a model moved off and back would keep that
# VRAM while offloaded and replay stale graphs afterwards. Tear it down before
# leaving the GPU; re-apply once the model is back on CUDA.
def _suspend_flashinfer(m) -> None:
    if "_fi_runner" not in vars(m):
        return
    state = (
        bool(getattr(m, "_fi_enable_cuda_graph", False)),
        getattr(m, "_fi_graph_buckets", None),
        getattr(m, "_fi_overhead_budget", 512),
        getattr(m, "_fi_orig_attn_impl", None) or "sdpa",
    )
    _unapply_flashinfer(m)
    m._fi_suspended = state


def _resume_flashinfer(m) -> None:
    state = vars(m).pop("_fi_suspended", None)
    if state is None:
        return
    graph, buckets, budget, orig_attn = state
    try:
        from omnivoice.models.omnivoice_flashinfer import apply_flashinfer

        m._fi_orig_attn_impl = orig_attn
        apply_flashinfer(
            m, enable_cuda_graph=graph, cuda_graph_buckets=buckets, overhead_budget=budget,
        )
    except Exception as exc:  # noqa: BLE001 — perf opt: fall back to the standard path
        logger.warning("FlashInfer could not be re-applied after a model move (%s); "
                       "continuing without it.", exc)
        from services.engine_env import mark_flashinfer_runtime_failure

        mark_flashinfer_runtime_failure(f"{type(exc).__name__}: {exc}")
        _unapply_flashinfer(m)


def _relocate_shared_model(m, device: str) -> None:
    """Move ``m`` to ``device`` with its out-of-module accelerator state. The
    caller holds exclusive placement. Raises on a failed move."""
    if str(device).split(":", 1)[0] == "cpu":
        _suspend_flashinfer(m)
    if str(device).split(":", 1)[0] != "cuda":
        hub_kernels.release(m)  # plain layers before the weights leave CUDA
    m.to(device)
    free_vram()
    if str(device).split(":", 1)[0] == "cuda":
        hub_kernels.bind(m)
        _resume_flashinfer(m)


# ── Opt-in: offload the TTS model to RAM after generation (#2618) ─────────
# For users who share the GPU with something else VRAM-heavy (a local LLM, a
# game, an image model): once generation finishes and the GPU pool has been
# idle for a short grace period, the resident in-process TTS model moves to
# system RAM, and the next generation moves it back (tts_inference() restores
# before the model runs). A RAM -> VRAM move takes seconds; a cold reload from
# disk takes much longer, which is the point of offloading rather than
# unloading. Default OFF, so default behaviour is unchanged. CUDA (NVIDIA +
# ROCm), XPU, NPU and MPS move the model; on CPU it already lives in RAM and
# this is a no-op.

OFFLOAD_AFTER_GENERATION_PREF = "offload_tts_after_generation"
OFFLOAD_AFTER_GENERATION_ENV = "OMNIVOICE_OFFLOAD_AFTER_GENERATION"
_OFFLOAD_GRACE_ENV = "OMNIVOICE_OFFLOAD_AFTER_GENERATION_GRACE_S"
_OFFLOAD_GRACE_DEFAULT_S = 3.0
# While a dub/batch/audiobook job is active the offload re-checks this often,
# so the setting still applies after the job finishes without a GPU drain.
_OFFLOAD_JOB_POLL_S = 10.0

# (id(model), device) while the model sits in RAM because of this feature;
# the device is where the next generation restores it. Cleared on restore and
# on unload, and keyed by identity so a reloaded model never inherits it.
_ram_offload: "tuple[int, str] | None" = None


class _OffloadTimer:
    """The one pending offload check; arming it again replaces it, so each
    GPU drain restarts the grace period."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._timer: "threading.Timer | None" = None

    def arm(self, delay_s: float) -> None:
        timer = threading.Timer(delay_s, _offload_when_idle)
        timer.daemon = True
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self._timer = timer
        timer.start()

    def cancel(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self._timer = None

    @property
    def pending(self) -> "threading.Timer | None":
        with self._lock:
            return self._timer


_offload_timer = _OffloadTimer()


def _truthy_setting(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def offload_after_generation_enabled() -> bool:
    """Env ``OMNIVOICE_OFFLOAD_AFTER_GENERATION`` > prefs.json > False.
    Resolved per call so a Settings change applies without a restart."""
    try:
        # Imported by name at call time: core.prefs reaches this module back
        # through services.settings_store, and only this lazy edge keeps the
        # dependency one-way at import time.
        import importlib

        prefs = importlib.import_module("core.prefs")
        return _truthy_setting(prefs.resolve(
            OFFLOAD_AFTER_GENERATION_PREF, env=OFFLOAD_AFTER_GENERATION_ENV, default=False,
        ))
    except Exception:  # noqa: BLE001 — an unreadable setting means "off"
        return False


def _offload_grace_s() -> float:
    try:
        return max(0.0, float(os.environ.get(_OFFLOAD_GRACE_ENV, _OFFLOAD_GRACE_DEFAULT_S)))
    except ValueError:
        return _OFFLOAD_GRACE_DEFAULT_S


def _on_accelerator(m) -> bool:
    dev = _first_param_device(m)
    return dev is not None and getattr(dev, "type", "cpu") not in ("cpu", "meta")


def offload_tts_to_ram(*, still_idle=None) -> bool:
    """Move the resident TTS model from its accelerator to system RAM.

    Takes exclusive placement without waiting, so it never moves weights under
    a running inference. ``still_idle`` is re-checked once exclusive placement
    is held, so the idle decision and the move are atomic against new work.
    Returns True when the model moved. No-op (False) when nothing is loaded,
    the model is already on CPU (every CPU-only host), or the model is busy.
    Never raises.
    """
    global _ram_offload
    m = model
    if m is None:
        return False
    if not _acquire_exclusive_placement(0.0):
        return False
    try:
        if model is not m or _ram_offload is not None or not _on_accelerator(m):
            return False
        if still_idle is not None and not still_idle():
            return False
        dev = _first_param_device(m)
        index = getattr(dev, "index", None)
        target = dev.type if index is None else f"{dev.type}:{index}"
        _ram_offload = (id(m), target)
        try:
            _relocate_shared_model(m, "cpu")
            logger.info("Generation finished: TTS model moved from %s to system RAM.", target)
            return True
        except Exception as e:  # noqa: BLE001
            logger.warning("Offloading the TTS model to RAM failed (keeping it on %s): %s", target, e)
            try:
                _relocate_shared_model(m, target)
                _ram_offload = None
            except Exception:  # noqa: BLE001 — record stays, so the next generate restores
                logger.debug("TTS move back after a failed offload failed", exc_info=True)
            return False
    finally:
        _release_exclusive_placement()


def _generation_jobs_active() -> bool:
    """True while a dub/batch/audiobook (or other background task) is queued
    or running. Their GPU jobs come in waves with idle gaps between them, so
    the pool alone can't tell "finished" from "between segments"."""
    try:
        from core import job_store

        if job_store.list_jobs(status="active", limit=1):
            return True
    except Exception:  # noqa: BLE001 — unknown means busy: never offload blind
        return True
    batch = sys.modules.get("api.routers.batch")
    lister = getattr(batch, "list_batch_jobs", None)
    if callable(lister):
        try:
            return bool(lister(status="active", limit=1))
        except Exception:  # noqa: BLE001
            return True
    return False


def _pool_is_idle(*, own_jobs: int = 0) -> bool:
    stats = gpu_pool_stats()
    return int(stats.get("queued") or 0) == 0 and int(stats.get("running") or 0) <= own_jobs


def _offload_job() -> bool:
    """Runs on the GPU pool, so it is ordered behind work queued before it."""
    if not offload_after_generation_enabled():
        return False
    return offload_tts_to_ram(
        still_idle=lambda: _pool_is_idle(own_jobs=1) and not _generation_jobs_active()
    )


def _offload_when_idle() -> None:
    """Grace-timer callback: offload only if the pool is still idle, no
    generation job is pending, and the model is resident on an accelerator.
    While a background job is active it re-checks every few seconds, because
    a job can finish (final mix, export) without another GPU drain."""
    try:
        if model is None or _ram_offload is not None:
            return
        if not offload_after_generation_enabled() or is_shutting_down():
            return
        if not _pool_is_idle():
            return  # that work's own drain re-arms the check
        if _generation_jobs_active():
            _offload_timer.arm(_OFFLOAD_JOB_POLL_S)
            return
        if not _on_accelerator(model):
            return
        _get_gpu_pool().submit(_offload_job).add_done_callback(_swallow_abandoned)
    except Exception:  # noqa: BLE001 — an offload attempt must never surface
        logger.debug("post-generation TTS offload skipped", exc_info=True)


def _note_gpu_pool_idle() -> None:
    """The GPU pool just drained: (re)arm the grace timer. Each drain restarts
    it, so back-to-back generations never pay a move between them."""
    try:
        if model is None or _ram_offload is not None:
            return
        if not offload_after_generation_enabled():
            return
        _offload_timer.arm(_offload_grace_s())
    except Exception:  # noqa: BLE001 — called from the pool's finally block
        logger.debug("could not arm the post-generation offload", exc_info=True)


_diar_pipeline = None

# Sentinel error classes used by callers (dub_core) to decide whether to
# emit a structured SSE warning with a docs deeplink. Kept as module-level
# constants so tests can pin them — they cross the SSE wire and the
# frontend's errorDocsMap classifies on the same strings.
DIARIZATION_ERR_NO_TOKEN = "NO_TOKEN"
DIARIZATION_ERR_LICENSE  = "PYANNOTE_LICENSE_REQUIRED"
DIARIZATION_ERR_LOAD     = "LOAD_FAILED"
DIARIZATION_ERR_MISSING  = "MODEL_MISSING"


def _classify_diarization_error(exc: BaseException) -> str:
    """Map a pyannote/HF-hub exception to one of the diarization error
    sentinels above.

    The 401/403 path is the canonical "user hasn't accepted the model
    license on huggingface.co" symptom — both `Pipeline.from_pretrained`
    and `huggingface_hub` raise distinct exception classes for it
    depending on the installed versions, so we sniff on both the class
    name and the stringified message rather than importing the
    `HfHubHTTPError` symbol directly (which is not stable across
    huggingface_hub majors).
    """
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    if "localentrynotfounderror" in name or isinstance(exc, FileNotFoundError):
        return DIARIZATION_ERR_MISSING
    if (
        "401" in msg
        or "403" in msg
        or "unauthorized" in msg
        or "gated" in msg
        or "accept" in msg and ("license" in msg or "terms" in msg or "user conditions" in msg)
        or "gatedrepoerror" in name
        or "repositorynotfounderror" in name and "gated" in msg
    ):
        return DIARIZATION_ERR_LICENSE
    return DIARIZATION_ERR_LOAD


def _ensure_pyannote_hf_token_compat():
    """pyannote-audio 3.x calls huggingface_hub.hf_hub_download / snapshot_download
    with the ``use_auth_token`` kwarg, which huggingface_hub 1.x removed (only
    ``token`` remains) — raising ``hf_hub_download() got an unexpected keyword
    argument 'use_auth_token'`` and breaking diarization (#167).

    Wrap those functions to translate the deprecated kwarg. We patch
    huggingface_hub itself BEFORE pyannote is imported, so pyannote's
    ``from huggingface_hub import hf_hub_download`` binds the wrapped fn; we
    also patch any already-imported pyannote submodule that bound it directly.
    Idempotent (guarded by an attribute marker).
    """
    import functools
    import sys as _sys
    import huggingface_hub as _hf

    def _wrap(orig):
        if orig is None or getattr(orig, "_ov_uat_shim", False):
            return orig

        @functools.wraps(orig)
        def _wrapped(*args, **kwargs):
            if "use_auth_token" in kwargs:
                kwargs.setdefault("token", kwargs.pop("use_auth_token"))
            return orig(*args, **kwargs)

        _wrapped._ov_uat_shim = True
        return _wrapped

    for _name in ("hf_hub_download", "snapshot_download"):
        if hasattr(_hf, _name):
            setattr(_hf, _name, _wrap(getattr(_hf, _name)))
    for _modname, _mod in list(_sys.modules.items()):
        if _modname.startswith("pyannote.") and _mod is not None:
            for _name in ("hf_hub_download", "snapshot_download"):
                if hasattr(_mod, _name):
                    setattr(_mod, _name, _wrap(getattr(_mod, _name)))


def get_diarization_pipeline(return_error: bool = False):
    """Load (or return the cached) pyannote speaker-diarization-3.1 pipeline.

    Default return: the pipeline instance, or `None` if anything went
    wrong (no token, license not accepted, model load crashed). Existing
    callers (dub_core legacy `_transcribe`) rely on the `None` sentinel.

    When `return_error=True`, returns a 2-tuple
    `(pipeline | None, error_sentinel | None)` where `error_sentinel` is
    one of the `DIARIZATION_ERR_*` constants. This shape is what the
    streaming `_diarize` path uses to emit a structured SSE warning with
    a docs deeplink — issue #78.
    """
    global _diar_pipeline
    from services.diarization_runtime import SORTFORMER, selected_backend
    if selected_backend() == SORTFORMER:
        try:
            from services.diarization_native import NativeSortformer
            pipeline = NativeSortformer()
            return (pipeline, None) if return_error else pipeline
        except Exception as exc:
            logger.exception("Could not prepare native Sortformer")
            return (None, _classify_diarization_error(exc)) if return_error else None
    from core.windows_rocm.pipelines import pipeline_error, prepare_audio_imports

    if reason := pipeline_error():
        logger.warning("Speaker diarization unavailable: %s", reason)
        return (None, DIARIZATION_ERR_LOAD) if return_error else None
    if _diar_pipeline is not None:
        return (_diar_pipeline, None) if return_error else _diar_pipeline

    # Phase 1 AUTH-01: 3-source resolver (App → Env → HF-CLI). Per
    # Pitfall #1 in 01-RESEARCH.md — exactly one place in the backend
    # reads HF tokens, and that place is `token_resolver.resolve()`.
    from services import token_resolver
    resolved = token_resolver.resolve()
    # Access is checked during explicit installation. An already-installed
    # local bundle remains usable after a token expires or is removed.
    from services.hf_auth import token_for_endpoint
    hf_token = token_for_endpoint(None, resolved.token) if resolved else False
    try:
        torch = _lazy_torch()
        _ensure_pyannote_hf_token_compat()  # #167: use_auth_token -> token
        # PyTorch 2.6 flipped torch.load's default to weights_only=True, whose
        # secure unpickler rejects the pyannote checkpoint's metadata globals
        # (torch_version.TorchVersion, omegaconf nodes, …) — surfacing as
        # "Weights only load failed / Unsupported global" and breaking
        # diarization on torch>=2.6 even after the license is accepted (#270).
        # Reuse the exact allowlist the WhisperX VAD load registers so the
        # secure load path succeeds; it is idempotent and per-process.
        try:
            from services.asr_backend import WhisperXBackend
            WhisperXBackend._allow_vad_pickle_globals()
        except Exception as _glob_e:
            logger.debug("pyannote safe-globals allowlist skipped: %s", _glob_e)
        prepare_audio_imports()
        from pyannote.audio import Pipeline
        logger.info("Loading Pyannote Diarization Pipeline...")
        from services.diarization_local import local_pipeline_config
        with local_pipeline_config() as config_path:
            pipeline = Pipeline.from_pretrained(config_path, use_auth_token=hf_token)
        if pipeline is None:
            raise RuntimeError("The installed diarisation pipeline could not be loaded")
        device = get_best_device()
        # Pyannote supports CUDA and CPU; route XPU/DirectML to CPU
        if device in ("cuda",):
            pipeline.to(torch.device(device))
        _diar_pipeline = pipeline
        logger.info("Pyannote Diarization Pipeline loaded on %s.", device)
        return (_diar_pipeline, None) if return_error else _diar_pipeline
    except Exception as e:
        err_class = _classify_diarization_error(e)
        # Without a token, a missing local bundle means the user must connect
        # Hugging Face before the explicit install can run. Once installed,
        # local_pipeline_config succeeds and diarisation remains fully local.
        if resolved is None and err_class == DIARIZATION_ERR_MISSING:
            err_class = DIARIZATION_ERR_NO_TOKEN
        logger.exception(
            "Failed to load Pyannote pipeline (class=%s)", err_class,
        )
        return (None, err_class) if return_error else None


def unload_diarization_pipeline() -> bool:
    """Release a resident pyannote pipeline after the runtime changes."""
    global _diar_pipeline
    pipeline = _diar_pipeline
    _diar_pipeline = None
    if pipeline is None:
        return False
    del pipeline
    try:
        free_vram()
    except Exception:
        logger.debug("Could not clear accelerator cache after diarisation unload", exc_info=True)
    return True


def _local_route_is_cpu(engine_id: "str | None" = None) -> bool:
    """Does a local /generate for this engine (default: the active one) end up
    computing on the CPU? True for CPU routes and unknown sidecar routes, so
    an unverified runtime gets the conservative CPU timeout budget, and for an
    accelerator that performs like a CPU for lack of memory (#1804, #4734),
    which ``generate_timeout_s`` budgets the same way. A failed lookup falls
    back to the host family, as for an engine-less budget."""
    from core.device_caps import detect_host_caps

    caps = detect_host_caps()
    try:
        from services.engine_routing import runtime_compute_profile
        from services.tts_backend import active_backend_id, get_backend_class

        # runner-agnostic on purpose: advisory device lookup; generation routes map it with effective_engine_id().
        cls = get_backend_class(engine_id or active_backend_id())
        profile = runtime_compute_profile(cls, caps)
        family = profile["effective_device"]
        return family in ("cpu", "unknown") or _memory_bound_accelerator(
            caps, family, float(profile.get("min_vram_gb") or 0.0),
            hardware_family=profile.get("runtime_hardware_family"),
            vram_gb=profile.get("runtime_vram_gb"),
        )
    except Exception:  # noqa: BLE001 — routing lookup is advisory
        return caps.family == "cpu"


def generate_budget_s(engine_id: "str | None" = None) -> dict[str, float]:
    """The active /generate budgets, including operator overrides.

    The client backstop (electron/src/shared/utils/generateBudget.ts) takes the
    larger of these and its built-in defaults, so raising a timeout through the
    environment never makes the UI give up on a job that is still running.

    ``cpuAutoCeiling`` is the most the AUTOMATIC CPU budget can grant any text
    (#2609). The client cannot see the normalized text the backend budgets, so
    when the effective local route for this engine computes on the CPU and the
    budget is the default one, it waits for this ceiling instead of guessing
    from the typed length. 0 for GPU-routed jobs and explicit budgets, so the
    GPU backstop does not grow.
    """
    ceiling = 0.0
    try:
        universal, cpu_explicit = _explicit_budget_flags()
        if not cpu_explicit and not universal and _local_route_is_cpu(engine_id):
            ceiling = automatic_cpu_ceiling_s(CPU_JOB_TIMEOUT_S)
    except Exception:  # noqa: BLE001 — a failed probe just omits the hint
        pass
    return {
        "modelLoad": _model_load_timeout(),
        "queueWait": GPU_QUEUE_TIMEOUT_S,
        "executionBase": max(GPU_JOB_TIMEOUT_S, CPU_JOB_TIMEOUT_S),
        "progressExtensionCap": progress_extension_cap_s(),
        "cpuAutoCeiling": ceiling,
    }
