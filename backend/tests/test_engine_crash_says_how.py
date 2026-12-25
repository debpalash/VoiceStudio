"""When an engine's process dies mid-request, the error says how it ended."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from services import subprocess_backend
from services.subprocess_backend import SubprocessBackend

# Signals ready, reads one request, then dies the way a real crash does.
DYING = """
import json, os, signal, struct, sys
out, frm = sys.stdout.buffer, json.dumps({"op": "ready", "engine": "_dying"}).encode()
out.write(struct.pack("!I", len(frm)) + frm); out.flush()
sys.stdin.buffer.read(struct.unpack("!I", sys.stdin.buffer.read(4))[0])
how = os.environ["HOW"]
if sys.platform == "win32":
    os._exit({"memory": 0xC0000017, "crash": 0xC0000005, "plain": 3}[how] - (0 if how == "plain" else 1 << 32))
if how == "plain":
    os._exit(3)
os.kill(os.getpid(), signal.SIGKILL if how == "memory" else signal.SIGSEGV)
"""


@pytest.mark.parametrize("how,expected", [
    ("memory", "usually because memory ran out"),
    ("crash", "it crashed in its own native code"),
    ("plain", "(exit code 3)"),
])
def test_the_error_says_how_the_engine_ended(how, expected, tmp_path, monkeypatch):
    script = tmp_path / "main.py"
    script.write_text(DYING, encoding="utf-8")
    monkeypatch.setenv("HOW", how)

    class Dying(SubprocessBackend):
        id = "_dying"
        display_name = "Dying (test)"
        sample_rate = 24000
        supported_languages = ["en"]
        venv_python = classmethod(lambda cls: Path(sys.executable))
        sidecar_script = classmethod(lambda cls: script)
        is_available = classmethod(lambda cls: (True, "ready"))

    engine = Dying()
    try:
        with pytest.raises(RuntimeError, match="sidecar closed pipe mid-generate") as failure:
            engine.generate("hello")
    finally:
        engine.shutdown()
    assert expected in str(failure.value)


def test_a_process_still_closing_down_is_reported_without_a_code():
    class Closing:
        def wait(self, timeout=None):
            raise subprocess_backend.subprocess.TimeoutExpired("engine", timeout)

        def poll(self):
            return None

    assert SubprocessBackend._exit_code(SimpleNamespace(_proc=Closing())) is None


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no signals")
def test_only_this_systems_bus_error_counts_as_a_crash():
    import signal

    meanings = subprocess_backend._EXIT_MEANINGS
    assert meanings[-signal.SIGBUS] == subprocess_backend._CRASHED
    # 7, 10 and 30 are the bus error on one system and something else on another.
    others = {-7, -10, -30} - {-signal.SIGBUS}
    assert not others & meanings.keys()
