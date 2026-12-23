"""Drain-then-batch broker for the ``omnivoice-mlx`` engine.

One worker thread owns every call into the MLX model. ``submit()`` returns a
``concurrent.futures.Future``. The worker blocks on the queue, then drains
whatever is *already waiting* (up to ``max_batch``) and runs it as one batch.
There is no sleep, no timer and no collection window: a request that arrives
while the worker is idle starts at once; batching only groups requests that
piled up while a batch was running.

Queue policy: bounded (``OMNIVOICE_MLX_MAX_QUEUE``, default 32). Only a full
queue is refused, with :class:`BrokerQueueFull` (HTTP 429 + Retry-After).

The broker is engine-agnostic: ``run_batch(payloads)`` must return one result
per payload (a value, or an ``Exception`` instance for a per-item failure).
If ``run_batch`` itself raises, each payload is retried singly once.

Queue-full on long jobs: HTTP routes turn :class:`BrokerQueueFull` into a 429
(app-wide handler in ``main.py``; ``/v1/audio/speech`` maps it locally). A
background job (dub, batch, audiobook) has no HTTP caller to retry, so a full
queue fails that job item with the same message instead of waiting; rerun the
item once the queue drains. Long jobs submit one segment at a time, so they
only hit this when other traffic already fills the queue.
"""
from __future__ import annotations

import logging
import math
import os
import queue
import threading
import time
from collections import deque
from concurrent.futures import Future
from contextlib import nullcontext
from typing import Any, Callable, ContextManager, Hashable, Optional

logger = logging.getLogger("omnivoice.mlx.broker")

#: The only engine id that uses the broker.
BROKER_ENGINE_ID = "omnivoice-mlx"
QUEUE_ENV = "OMNIVOICE_MLX_MAX_QUEUE"
DEFAULT_MAX_QUEUE = 32


def uses_broker(backend) -> bool:
    """True only for the exact MLX engine id; every other engine is untouched."""
    return getattr(backend, "id", None) == BROKER_ENGINE_ID and hasattr(
        backend, "submit_speech"
    )


_WAITER_POOL = None
_WAITER_POOL_LOCK = threading.Lock()


def waiter_pool():
    """Thread pool that only WAITS on broker futures (never runs the model).

    An MLX request must not occupy a shared GPU worker while it waits for the
    broker: with one worker (the Apple Silicon default) a second request would
    queue outside the broker and could time out with 503 although the broker
    queue has room. These threads are cheap blocked waiters, one per queue slot
    plus the clip being rendered; the broker's own bounded queue stays the only
    admission limit (BrokerQueueFull -> 429 + Retry-After).
    """
    global _WAITER_POOL
    with _WAITER_POOL_LOCK:
        if _WAITER_POOL is None:
            from concurrent.futures import ThreadPoolExecutor

            _WAITER_POOL = ThreadPoolExecutor(
                # Above queued + running, so one caller past a full broker
                # reaches it and gets its 429 instead of waiting in this pool.
                max_workers=_env_queue() + env_max_batch() + 8,
                thread_name_prefix="mlx-wait")
        return _WAITER_POOL


def executor_for(backend):
    """Executor to hand ``run_on_gpu_pool_guarded``: the waiter pool for the
    MLX engine, None (the shared GPU pool, unchanged) for every other engine."""
    return waiter_pool() if uses_broker(backend) else None


def wait_results(futures, what: str = "MLX request", poll: float = 0.25) -> list:
    """Results of broker futures, in order; gives up when the job is abandoned.

    The waiting pool thread cannot be interrupted, but
    ``run_on_gpu_pool_guarded`` marks the job's cancellation scope when its
    timeout fires or the client leaves. Polling that scope lets the caller
    cancel its broker futures, so a still-queued item never renders afterwards
    or keeps its queue slot (an item already rendering finishes on the broker).
    Outside a guarded job (no scope) this is a plain blocking wait.
    """
    from concurrent.futures import TimeoutError as FutureTimeout

    from services.inference_cancellation import current_cancellation

    futures = list(futures)
    scope = current_cancellation()
    try:
        if scope is None:
            return [f.result() for f in futures]
        out = []
        for f in futures:
            while True:
                try:
                    f.exception(timeout=poll)
                    break
                except FutureTimeout:
                    if scope.cancelled.is_set():
                        raise TimeoutError(
                            f"{what} abandoned; its queued MLX item was cancelled"
                        ) from None
            try:
                out.append(f.result())
            except (ValueError, RuntimeError) as error:
                # With no completed prefix, use the normal group fallback.
                # Otherwise keep waiting within the original execution budget
                # and let the verified row path retry only the missing takes.
                if not out or scope.batch_failures is None or scope.cancelled.is_set():
                    raise
                # Keep the cause for the per-cue memory retry policy without
                # keeping the broker's inference frames alive.
                scope.batch_failures[len(out)] = error.with_traceback(None)
                out.append(None)
        return out
    finally:
        for f in futures:
            # Drop queued work. A running item outlives this waiter, so
            # callers must account for it before retrying the same job.
            if not f.cancel() and scope is not None and f.running():
                scope.pending_inference.append(f)


class BrokerQueueFull(Exception):
    """The bounded queue is full: honest overload, safe to retry."""

    diagnostic_expected = True  # saturation, not a fault

    def __init__(self, message: str, retry_after: float = 5.0):
        super().__init__(message)
        self.retry_after = retry_after


def _env_queue() -> int:
    try:
        return max(1, int(os.environ.get(QUEUE_ENV, "") or DEFAULT_MAX_QUEUE))
    except ValueError:
        return DEFAULT_MAX_QUEUE


def env_max_batch() -> int:
    """Batch width cap: one value for the engine, the broker and the waiters."""
    try:
        return max(1, int(os.environ.get("OMNIVOICE_MLX_MAX_BATCH", "") or 8))
    except ValueError:
        return 8


class _Item:
    __slots__ = ("payload", "key", "future", "fn", "counted", "discarded")

    def __init__(self, payload, key, future, fn=None):
        self.payload, self.key, self.future, self.fn = payload, key, future, fn
        # True while this item occupies a queue slot (``_waiting``). Cleared
        # exactly once, by whichever comes first: the worker taking it, or its
        # future finishing (a caller cancelling a still-queued item).
        self.counted = False
        # True once the discard hook ran for this item (it runs at most once).
        self.discarded = False


class MLXBatchBroker:
    """Single-owner worker thread with immediate dispatch and drain batching."""

    def __init__(
        self,
        run_batch: Callable[[list], list],
        *,
        max_batch: int,
        max_queue: Optional[int] = None,
        name: str = "omnivoice-mlx-broker",
        on_discard: Optional[Callable[[Any], None]] = None,
        hold: Optional[Callable[[], ContextManager]] = None,
    ):
        self._run_batch = run_batch
        self.max_batch = max(1, int(max_batch))
        self.max_queue = int(max_queue) if max_queue else _env_queue()
        self._q: "queue.Queue" = queue.Queue()
        self._lock = threading.Lock()
        self._waiting = 0  # items queued and not yet taken by the worker
        self._carry: "deque[_Item]" = deque()
        self._name = name
        self._on_discard = on_discard
        # Context entered around each group's whole transaction (first run AND
        # its single-item retries), e.g. an engine lease, so the engine cannot
        # be retired and unloaded between a failed batch and its retries.
        self._hold = hold
        self._thread: Optional[threading.Thread] = None
        self._start_lock = threading.Lock()
        self._stop = False
        self._closed = False
        self._unfinished = 0  # items (and control calls) not yet resolved
        self._last_batch_s = 2.0
        self.batch_sizes: list[int] = []  # recent batch sizes (observability)

    # ── public API ───────────────────────────────────────────────────────

    def submit(self, payload, group_key: Optional[Hashable] = None) -> Future:
        """Queue one item. ``group_key=None`` means "run alone"."""
        return self._put([_Item(payload, group_key, Future())])[0]

    def submit_many(self, payloads: list, group_keys: list) -> list:
        """Queue several items atomically so the worker sees them together
        (an explicit batch caller must not have its first item run alone).
        Refused only when something is already waiting AND the new items
        would overflow the queue; an empty queue always accepts a bundle."""
        items = [_Item(p, k, Future()) for p, k in zip(payloads, group_keys)]
        return self._put(items)

    def call(self, fn: Callable[[], Any]) -> Future:
        """Run ``fn()`` on the broker thread (load/unload), serialized."""
        return self._put([_Item(None, None, Future(), fn)])[0]

    def shutdown(self, wait: bool = True, timeout: float = 5.0) -> None:
        """Stop the worker. Every still-queued or carried future fails with
        ``RuntimeError("broker shut down")`` (a batch already running
        finishes). Later submits raise the same error. Join is bounded."""
        with self._lock:
            self._close_locked()
        t = self._thread
        if t is not None and t.is_alive():
            if wait and t is not threading.current_thread():
                t.join(timeout)
        else:
            self._fail_pending()

    def shutdown_if_idle(self) -> bool:
        """Stop the worker only when nothing is queued or running; never blocks."""
        with self._lock:
            if self._unfinished:
                return False
            self._close_locked()
        if self._thread is None or not self._thread.is_alive():
            self._fail_pending()
        return True

    def _close_locked(self) -> None:
        self._closed = True
        self._stop = True
        self._q.put([_Item(None, None, Future(), lambda: None)])  # wake

    def _finished(self, _future) -> None:
        with self._lock:
            self._unfinished -= 1

    def _fail_pending(self) -> None:
        items = list(self._carry)
        self._carry.clear()
        while True:
            try:
                items.extend(self._q.get_nowait())
            except queue.Empty:
                break
        err = RuntimeError("broker shut down")
        with self._lock:
            for it in items:
                it.counted = False
        for it in items:
            if it.future.set_running_or_notify_cancel():
                it.future.set_exception(err)
            if it.fn is None:
                self._discard(it)
        with self._lock:
            self._waiting = 0

    def stats(self) -> dict:
        return {"queued": self._waiting, "max_queue": self.max_queue,
                "max_batch": self.max_batch, "last_batch_s": self._last_batch_s}

    # ── internals ────────────────────────────────────────────────────────

    def _retry_after(self) -> float:
        waves = math.ceil((self._waiting + 1) / self.max_batch)
        return float(min(120, max(1, round(waves * self._last_batch_s))))

    def _put(self, items: list) -> list:
        control = len(items) == 1 and items[0].fn is not None
        with self._lock:
            if self._closed:
                raise RuntimeError("broker shut down")
            # Under the lock: a concurrent shutdown cannot be undone by a
            # restart that resets the stop flag.
            self._ensure_thread()
            if not control and self._waiting and (
                    self._waiting + len(items) > self.max_queue):
                raise BrokerQueueFull(
                    f"MLX TTS queue is full ({self._waiting} waiting, limit "
                    f"{self.max_queue}); nothing was started, safe to retry "
                    "as-is.", retry_after=self._retry_after())
            if not control:
                self._waiting += len(items)
                for it in items:
                    it.counted = True
            self._unfinished += len(items)
            self._q.put(items)
        for it in items:
            it.future.add_done_callback(self._finished)
        if not control:
            # A caller that gives up on a still-queued item (timeout, client
            # gone) frees its slot now, not when the worker reaches it: with a
            # small OMNIVOICE_MLX_MAX_QUEUE a dead item must not cause a 429.
            for it in items:
                it.future.add_done_callback(
                    lambda _f, it=it: self._on_done(it))
        return [i.future for i in items]

    def _on_done(self, item: _Item) -> None:
        """Future finished: free the slot; a cancelled item also leaves the queue.

        Only freeing the slot would let cancelled items pile up in ``_q`` (with
        their payloads and prepared reference files) while one slow render
        holds the worker, bypassing ``max_queue``. So a cancelled item is
        unlinked from the queue and its discard cleanup runs now, once.
        """
        self._release_slot(item)
        if not item.future.cancelled():
            return
        self._unlink(item)
        self._discard(item)

    def _unlink(self, item: _Item) -> None:
        """Remove ``item`` from the pending bundles (not from the worker's carry)."""
        q = self._q
        with q.mutex:
            for j, bundle in enumerate(q.queue):
                for i, other in enumerate(bundle):
                    if other is item:
                        del bundle[i]
                        if not bundle:
                            # By position: list equality would match any
                            # other empty bundle, not this one.
                            del q.queue[j]
                        return

    def _discard(self, item: _Item) -> None:
        """Run the discard hook for ``item`` at most once. Never raises."""
        with self._lock:
            if item.discarded:
                return
            item.discarded = True
        if self._on_discard:
            try:
                self._on_discard(item.payload)
            except Exception:  # noqa: BLE001
                logger.debug("discard hook failed", exc_info=True)

    def _release_slot(self, item: _Item) -> None:
        """Drop ``item`` from the queue count once; later calls are no-ops."""
        with self._lock:
            if item.counted:
                item.counted = False
                self._waiting = max(0, self._waiting - 1)

    def _ensure_thread(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        with self._start_lock:
            if self._thread is None or not self._thread.is_alive():
                self._stop = False
                self._thread = threading.Thread(
                    target=self._loop, name=self._name, daemon=True)
                self._thread.start()

    def _pull(self, block: bool) -> _Item:
        """Next item (expands bundles into the carry deque). Raises Empty."""
        if not self._carry:
            for it in (self._q.get() if block else self._q.get_nowait()):
                self._carry.append(it)
        it = self._carry.popleft()
        if it.fn is None:
            self._release_slot(it)
        return it

    def _loop(self) -> None:
        try:
            self._loop_inner()
        finally:
            self._fail_pending()

    def _loop_inner(self) -> None:
        while not self._stop:
            first = self._pull(True)
            if first.fn is not None:
                self._run_call(first)
                # Drop the finished item before blocking on the next one: its
                # future holds the call's result (it must not pin anything).
                first = None
                continue
            batch = [first]
            # Drain only what is ALREADY waiting: no sleep, no window.
            while len(batch) < self.max_batch:
                try:
                    nxt = self._pull(False)
                except queue.Empty:
                    break
                if nxt.fn is not None:
                    # control call never joins a speech batch: runs after it
                    self._carry.appendleft(nxt)
                    break
                batch.append(nxt)
            self._run(batch)
            first = nxt = batch = None  # nothing finished stays referenced while idle

    def _run_call(self, item: _Item) -> None:
        if not item.future.set_running_or_notify_cancel():
            return
        try:
            item.future.set_result(item.fn())
        except BaseException as e:  # noqa: BLE001 - delivered to the caller
            item.future.set_exception(e)

    def _live(self, items: list) -> list:
        live = []
        for it in items:
            if it.future.set_running_or_notify_cancel():
                live.append(it)
            else:
                self._discard(it)
        return live

    def _run(self, batch: list) -> None:
        # Group by compatibility key; keyless (seeded) items run alone. Items
        # are NOT marked running here: each group claims its own items when it
        # starts (_run_group), so a caller that gives up while an earlier group
        # runs can still cancel an item in a later one.
        groups: list[list] = []
        by_key: dict = {}
        for it in batch:
            if it.key is None:
                groups.append([it])
            elif it.key in by_key:
                by_key[it.key].append(it)
            else:
                by_key[it.key] = [it]
                groups.append(by_key[it.key])
        for g in groups:
            self._run_group(g)

    def _run_group(self, group: list) -> None:
        # Nothing may kill the worker with a caller still waiting: a failure
        # outside the model call (the hold itself, a BaseException) fails this
        # group's futures and the broker carries on with the next one.
        try:
            self._run_held(group)
        except BaseException as e:  # noqa: BLE001 - delivered to the callers
            logger.error("MLX batch aborted (%s)", type(e).__name__)
            err = e if isinstance(e, Exception) else RuntimeError(
                f"MLX batch aborted ({type(e).__name__})")
            for it in group:
                if it.future.done():
                    continue
                if it.future.running() or it.future.set_running_or_notify_cancel():
                    it.future.set_exception(err)
                    self._discard(it)

    def _run_held(self, group: list) -> None:
        # Enter the hold (e.g. the engine lease) BEFORE claiming the items: a
        # caller that gives up after its item is claimed may drop the last
        # other lease, and the engine must not be retired in that window.
        with (self._hold() if self._hold is not None else nullcontext()):
            group = self._live(group)  # claim now; cancelled items are discarded
            if not group:
                return
            if self._closed:
                # Shut down before this group started (an earlier group of the
                # drained batch, or the engine retired when its last lease
                # ended): never run, and so never reload, a discarded engine.
                err = RuntimeError("broker shut down")
                for it in group:
                    self._reject_closed(it, err)
                return
            t0 = time.monotonic()
            self.batch_sizes.append(len(group))
            del self.batch_sizes[:-64]
            self._run_group_once(group)
        self._last_batch_s = max(0.2, time.monotonic() - t0)

    def _reject_closed(self, it: _Item, err: BaseException) -> None:
        """Fail a claimed item the closed broker will never run.

        It has left ``_q`` and ``_carry``, so ``_fail_pending`` cannot see it:
        run its discard hook here (e.g. delete its temp reference file).
        """
        it.future.set_exception(err)
        if it.fn is None:
            self._discard(it)

    def _run_group_once(self, group: list) -> None:
        try:
            self._resolve(group, self._run_batch([i.payload for i in group]))
        except Exception as e:  # noqa: BLE001
            if len(group) == 1:
                group[0].future.set_exception(e)
                return
            logger.warning("batch of %d failed (%s); retrying singly", len(group), e)
            for it in group:
                if self._closed:
                    # Shut down mid-transaction: never rerun (and so reload)
                    # a discarded engine; fail what is left instead.
                    self._reject_closed(it, RuntimeError("broker shut down"))
                    continue
                try:
                    self._resolve([it], self._run_batch([it.payload]))
                except Exception as e2:  # noqa: BLE001
                    it.future.set_exception(e2)

    @staticmethod
    def _resolve(items: list, results: list) -> None:
        if len(results) != len(items):
            raise RuntimeError(
                f"batch returned {len(results)} results for {len(items)} items")
        for it, res in zip(items, results):
            if isinstance(res, BaseException):
                it.future.set_exception(res)
            else:
                it.future.set_result(res)
