"""Request cancellation visible to killable sidecars on executor threads.

In-process native calls remain accounted for until they return; only sidecars
can safely terminate early. A scope belongs to one job, never to a pool thread.
"""
from contextlib import contextmanager
import threading
import time

_local = threading.local()


class InferenceCancelled(RuntimeError):
    """Raised between decode steps once the request owning them was cancelled."""


class InferenceCancellation:
    def __init__(self, *, deadline: float | None = None):
        self.cancelled = threading.Event()
        self.deadline = deadline
        self.delegate_ident: int | None = None
        self.last_patch: float | None = None

    def report_patch(self):
        """Called only after a synthesis patch has actually completed."""
        if self.cancelled.is_set():
            raise RuntimeError("Inference request was cancelled")
        self.last_patch = time.monotonic()

    def delegate(self, fn, *args, **kwargs):
        """Share this job's progress and cancellation with its dedicated worker."""
        with self.activate():
            self.delegate_ident = threading.get_ident()
            try:
                return fn(*args, **kwargs)
            finally:
                self.delegate_ident = None

    def cancel(self):
        self.cancelled.set()

    @contextmanager
    def activate(self):
        previous = getattr(_local, "scope", None)
        _local.scope = self
        try:
            if self.cancelled.is_set():
                raise RuntimeError("Inference request was cancelled before execution")
            yield
        finally:
            _local.scope = previous


def current_cancellation():
    return getattr(_local, "scope", None)


def raise_if_cancelled() -> None:
    """Stop at a safe point between native calls when this job was cancelled.

    A native call cannot be interrupted, but engines that decode in steps
    (faster-whisper segment by segment, pyannote batch by batch) can stop at the
    next step instead of running a cancelled job to the end.
    """
    scope = current_cancellation()
    if scope is not None and scope.cancelled.is_set():
        raise InferenceCancelled("Inference request was cancelled")
