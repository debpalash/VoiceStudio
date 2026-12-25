"""Request cancellation visible to killable sidecars on executor threads.

In-process native calls remain accounted for until they return; only sidecars
can safely terminate early. A scope belongs to one job, never to a pool thread.
"""
from concurrent.futures import Future
from contextlib import contextmanager
import subprocess
import threading
import time

_local = threading.local()


class InferenceCancelled(RuntimeError):
    """Raised between decode steps once the request owning them was cancelled."""


class InferenceCancellation:
    def __init__(self, *, deadline: float | None = None):
        self.cancelled = threading.Event()
        # A cancelled broker waiter may exit before the native call it submitted.
        self.pending_inference: list[Future] = []
        # Verified dubs can retry missing rows after a partial broker batch.
        self.batch_failures: dict[int, Exception] | None = None
        self.deadline = deadline
        #: When the guarded job runs out of time, on the monotonic clock. Extra
        #: work that is only nice to have must end before it.
        self.ends_at: float | None = None
        self.delegate_ident: int | None = None
        self.last_patch: float | None = None
        #: The job runs in a child process that ends when it is cancelled.
        self.stops_child = False

    def report_patch(self):
        """Called only after a synthesis patch has actually completed."""
        if self.cancelled.is_set():
            raise RuntimeError("Inference request was cancelled")
        self.last_patch = time.monotonic()

    def report_alive(self):
        """A child process working for this job used CPU since the last look."""
        if not self.cancelled.is_set():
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


#: How often a child's CPU time is sampled, and the least it must have used in
#: between to count as working. A GPU render still spends a few percent of a
#: core feeding the device; a child parked on a lock spends none.
_CPU_SAMPLE_S = 5.0
_CPU_MIN_SHARE = 0.02
_CANCEL_POLL_S = 0.5


class _ChildCpu:
    """Whether a child process is still computing, from its own CPU time."""

    def __init__(self, pid: int):
        self._at = time.monotonic()
        try:
            import psutil

            self._proc = psutil.Process(pid)
        except Exception:  # noqa: BLE001 -- no evidence of life is the safe answer
            self._proc = None
        self._used = self._read()

    @staticmethod
    def _cpu(proc) -> float:
        times = proc.cpu_times()
        return times.user + times.system

    def _read(self) -> float | None:
        if self._proc is None:
            return None
        try:
            # The whole tree: an owned server sits under a supervisor process
            # that only waits, so the direct child alone would look idle.
            total = self._cpu(self._proc)
            children = self._proc.children(recursive=True)
        except Exception:  # noqa: BLE001 -- it exited, or the OS refused
            return None
        for child in children:
            try:
                total += self._cpu(child)
            except Exception:  # noqa: BLE001 -- this one exited meanwhile
                continue
        return total

    def advanced(self) -> bool:
        now = time.monotonic()
        elapsed = now - self._at
        if elapsed < _CPU_SAMPLE_S:
            return False
        used, before = self._read(), self._used
        self._at, self._used = now, used
        return used is not None and before is not None and used - before >= elapsed * _CPU_MIN_SHARE


def run_cancellable(scope: InferenceCancellation, argv: list[str], *, input: str,
                    timeout: float, extend_while_busy: bool = False,
                    **popen_kwargs) -> subprocess.CompletedProcess:
    """``subprocess.run(capture_output=True)`` for a child that serves *scope*'s job.

    The child is killed as soon as the job is cancelled: an abandoned render
    otherwise kept the device busy and slowed the retry that followed it
    (#4803). While it uses CPU it also reports the job as alive, so slow
    hardware is not mistaken for a hang. With ``extend_while_busy`` the
    timeout restarts on that same evidence; the job's own hard cap still ends it.
    """
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,  # nosec B603 -- argv list, no shell
                            stderr=subprocess.PIPE, **popen_kwargs)
    pending: str | None = input
    scope.stops_child = True
    try:
        cpu = _ChildCpu(proc.pid)
        deadline = time.monotonic() + timeout
        while True:
            if scope.cancelled.is_set():
                raise RuntimeError("Inference request was cancelled")
            left = deadline - time.monotonic()
            if left <= 0:
                raise subprocess.TimeoutExpired(argv, timeout)
            try:
                out, err = proc.communicate(pending, timeout=min(_CANCEL_POLL_S, left))
                scope.stops_child = scope.cancelled.is_set()
                return subprocess.CompletedProcess(argv, proc.returncode, out, err)
            except subprocess.TimeoutExpired:
                pending = None  # already handed over; communicate() resumes
            if cpu.advanced():
                scope.report_alive()
                if extend_while_busy:
                    deadline = time.monotonic() + timeout
    except BaseException:
        proc.kill()
        try:
            proc.communicate(timeout=5)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass  # already killed; only its leftover output is lost
        raise


@contextmanager
def supervise_child(proc):
    """Same rules for a long-lived server answering the current job's request."""
    scope = current_cancellation()
    if scope is None or proc is None:
        yield
        return
    done = threading.Event()
    scope.stops_child = True

    def _watch():
        cpu = _ChildCpu(proc.pid)
        while not done.wait(_CANCEL_POLL_S):
            if scope.cancelled.is_set():
                try:
                    proc.kill()
                except OSError:
                    pass  # it exited on its own first
                return
            if cpu.advanced():
                scope.report_alive()

    watcher = threading.Thread(target=_watch, name="inference-child-watch", daemon=True)
    watcher.start()
    try:
        yield
    finally:
        done.set()
        watcher.join(timeout=2)
        scope.stops_child = scope.cancelled.is_set()
