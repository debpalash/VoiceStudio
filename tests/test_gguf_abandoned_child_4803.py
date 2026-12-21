"""An abandoned GGUF render stops its process, and a busy one counts as alive.

#4803/#4834: on slow hardware the engine binary was still computing when the
300 s budget ended. The job was reported as a lock bug, the binary kept the
device for minutes, and the retry ran beside it and timed out too.
"""
from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

BUSY = "import time\nend = time.monotonic() + {s}\nwhile time.monotonic() < end: pass\nprint('done')"
IDLE = "import time; time.sleep(60)"


@pytest.fixture
def ic():
    import services.inference_cancellation as module

    return module


def _run(ic, scope, code, **kw):
    return ic.run_cancellable(scope, [sys.executable, "-c", code], input="", text=True, **kw)


def test_cancelling_the_job_kills_its_process(ic, monkeypatch):
    spawned = []
    real = subprocess.Popen
    monkeypatch.setattr(ic.subprocess, "Popen", lambda *a, **k: spawned.append(real(*a, **k)) or spawned[-1])
    scope = ic.InferenceCancellation()
    threading.Timer(0.3, scope.cancel).start()
    started = time.monotonic()
    with pytest.raises(RuntimeError, match="cancelled"):
        _run(ic, scope, IDLE, timeout=60)
    assert time.monotonic() - started < 10
    assert spawned[0].poll() is not None


def test_input_and_output_survive_the_polling(ic, monkeypatch):
    monkeypatch.setattr(ic, "_CANCEL_POLL_S", 0.05)
    code = "import sys, time; t = sys.stdin.read(); time.sleep(0.4); print(t * 2); sys.exit(3)"
    done = ic.run_cancellable(ic.InferenceCancellation(), [sys.executable, "-c", code],
                              input="ab", timeout=30, text=True)
    assert (done.returncode, done.stdout.strip()) == (3, "abab")


def test_a_busy_process_reports_alive_and_outlasts_the_built_in_limit(ic, monkeypatch):
    monkeypatch.setattr(ic, "_CPU_SAMPLE_S", 0.2)
    monkeypatch.setattr(ic, "_CANCEL_POLL_S", 0.05)
    scope = ic.InferenceCancellation()
    assert _run(ic, scope, BUSY.format(s=3), timeout=1.5, extend_while_busy=True).returncode == 0
    assert scope.last_patch is not None


def test_an_idle_process_is_not_alive_and_still_times_out(ic, monkeypatch):
    monkeypatch.setattr(ic, "_CPU_SAMPLE_S", 1.0)
    scope = ic.InferenceCancellation()
    with pytest.raises(subprocess.TimeoutExpired):
        _run(ic, scope, IDLE, timeout=4, extend_while_busy=True)
    # Interpreter start-up may count once; sleeping afterwards must not.
    assert scope.last_patch is None or time.monotonic() - scope.last_patch > 1.5


def test_a_limit_the_user_set_is_exact(ic):
    with pytest.raises(subprocess.TimeoutExpired):
        _run(ic, ic.InferenceCancellation(), BUSY.format(s=30), timeout=1)


def test_a_cancelled_render_is_not_mistaken_for_a_gpu_crash(ic, monkeypatch):
    """Killing the binary must not move every later render to the CPU."""
    from engines.omnivoice_gguf import backend as gguf
    from services import binary_preflight

    monkeypatch.setattr(binary_preflight, "validate_executable", lambda *a, **k: None)
    monkeypatch.setattr(gguf, "_binary_path", lambda slug=None: Path(sys.executable))
    monkeypatch.setattr(gguf, "_spawn_env", lambda: None)
    monkeypatch.setattr(gguf, "_GPU_CRASHED", False)
    scope = ic.InferenceCancellation()
    threading.Timer(0.3, scope.cancel).start()
    with scope.activate(), pytest.raises(RuntimeError, match="cancelled"):
        gguf.OmniVoiceGGUFBackend()._run_subprocess([sys.executable, "-c", IDLE], stdin_text="hi")
    assert gguf._GPU_CRASHED is False


def test_a_resident_server_is_stopped_with_its_job(ic):
    proc = subprocess.Popen([sys.executable, "-c", IDLE])
    scope = ic.InferenceCancellation()
    try:
        with scope.activate(), ic.supervise_child(proc):
            scope.cancel()
            assert proc.wait(timeout=10) != 0
    finally:
        proc.kill()
        proc.wait()


def test_a_busy_server_under_an_idle_supervisor_counts_as_alive(ic, monkeypatch):
    """The resident server runs under a supervisor process that only waits."""
    monkeypatch.setattr(ic, "_CPU_SAMPLE_S", 0.2)
    monkeypatch.setattr(ic, "_CANCEL_POLL_S", 0.05)
    supervisor = "import subprocess, sys; subprocess.run([sys.executable, '-c', sys.argv[1]])"
    proc = subprocess.Popen([sys.executable, "-c", supervisor, BUSY.format(s=6)])
    scope = ic.InferenceCancellation()
    try:
        time.sleep(1.5)  # past both interpreters' own start-up
        with scope.activate(), ic.supervise_child(proc):
            time.sleep(2)
        assert scope.last_patch is not None
    finally:
        proc.wait(timeout=30)


def test_timeout_advice_matches_whether_the_job_can_be_stopped():
    from services import model_manager as mm

    assert "cannot be killed" in mm._timeout_guidance("TTS generate", 300.0)
    stopped = mm._timeout_guidance("TTS generate", 300.0, stopped=True)
    assert "cannot be killed" not in stopped and "being stopped" in stopped
