"""MOSS-TTS-Nano sometimes rambles on, or stops after the first sentence.

Lengths are from 155 real takes on Windows and Linux.
"""
import asyncio
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest
import torch

import engines.moss_tts_nano_subprocess as nano
from services import model_manager
from services.inference_cancellation import InferenceCancellation, InferenceCancelled
from services.subprocess_backend import SubprocessBackend

SHORT = "Good evening to all of you."
LONG = (
    "Bien, as\u00ed que esta es la parte salvaje. Nadie les dijo a los ingenieros que el "
    "sat\u00e9lite deb\u00eda estar en \u00f3rbita el martes. El martes lleg\u00f3 y se fue."
)


@pytest.fixture
def speak(monkeypatch):
    calls = []

    def run(text, *takes):
        left = list(takes)
        calls.clear()

        def generate(self, text, **kw):
            calls.append(kw)
            take = left.pop(0)
            if isinstance(take, Exception):
                raise take
            return torch.zeros(1, int(take * 48_000))

        monkeypatch.setattr(SubprocessBackend, "generate", generate)
        audio = nano.MossTTSNanoSubprocessBackend().generate(text, language="en")
        return round(audio.shape[-1] / 48_000, 1), len(calls)

    return run


@pytest.mark.parametrize("text, first", [(SHORT, 11.5), (SHORT, 6.6), (LONG, 2.5), (LONG, 21.0)])
def test_a_take_of_the_wrong_length_is_spoken_again(speak, text, first):
    good = 2.8 if text is SHORT else 9.9
    assert speak(text, first, good) == (good, 2)


@pytest.mark.parametrize("text, seconds", [
    (SHORT, 1.9), (SHORT, 4.7), ("Buenas noches a todos.", 4.8), (LONG, 8.1), (LONG, 15.1),
    ("Yes.", 2.5),
    ("\u4eca\u5929\u5929\u6c14\u5f88\u597d\uff0c\u6211\u4eec\u51fa\u53bb\u8d70\u8d70\u5427\u3002", 6.0),
    ("Call 555 0100 22 33 44.", 11.0),
])
def test_a_normal_take_is_spoken_once(speak, text, seconds):
    assert speak(text, seconds) == (seconds, 1)


def test_the_better_take_is_kept_when_both_are_wrong(speak):
    assert speak(SHORT, 11.5, 14.0) == (11.5, 2)
    assert speak(SHORT, 14.0, 11.5) == (11.5, 2)


def test_a_failed_second_take_keeps_the_first(speak):
    assert speak(SHORT, 11.5, RuntimeError("gone")) == (11.5, 2)


def test_a_cancelled_second_take_is_cancelled(speak):
    with pytest.raises(InferenceCancelled):
        speak(SHORT, 11.5, InferenceCancelled("stop"))


def test_a_slow_first_take_leaves_no_time_for_another(speak, monkeypatch):
    monkeypatch.setattr(nano, "_RETRY_WITHIN_S", -1.0)
    assert speak(SHORT, 11.5) == (11.5, 1)


def test_a_short_time_limit_leaves_no_time_for_another(speak, monkeypatch):
    monkeypatch.setattr(model_manager, "generate_timeout_s", lambda *_a, **_k: 12.0)
    assert speak(SHORT, 11.5) == (11.5, 1)


@pytest.mark.parametrize("budget, takes", [(12.0, 1), (300.0, 2)])
def test_the_time_left_for_the_whole_job_counts(speak, budget, takes):
    """An audiobook chapter speaks many lines within one time limit."""
    heard = asyncio.run(model_manager.run_on_gpu_pool_guarded(
        lambda: speak(SHORT, 11.5, 2.8), what="probe", timeout=budget,
    ))
    assert heard == ((11.5, 1) if takes == 1 else (2.8, 2))


# Answers the first request with 11.5 s of sound, then goes silent for good.
_STUCK_ON_THE_SECOND = textwrap.dedent('''
    import base64, json, struct, sys, time
    def send(m):
        raw = json.dumps(m).encode()
        sys.stdout.buffer.write(struct.pack("!I", len(raw)) + raw)
        sys.stdout.buffer.flush()
    def read():
        return json.loads(sys.stdin.buffer.read(struct.unpack("!I", sys.stdin.buffer.read(4))[0]))
    send({"op": "ready", "sample_rate": 48000})
    while read().get("op") != "synthesize":
        pass
    n = int(11.5 * 48000)
    send({"op": "audio", "audio_pcm_b64": base64.b64encode(bytes(2 * n)).decode(),
          "sample_rate": 48000, "n_samples": n})
    read()
    open(sys.argv[0] + ".second", "w").close()
    time.sleep(3600)
''')


@pytest.fixture
def stuck(tmp_path):
    script = tmp_path / "stuck_child.py"
    script.write_text(_STUCK_ON_THE_SECOND)

    class Stuck(nano.MossTTSNanoSubprocessBackend):
        venv_python = classmethod(lambda cls: Path(sys.executable))
        sidecar_script = classmethod(lambda cls: script)

    engine = Stuck()
    yield engine, Path(f"{script}.second")
    engine.shutdown()


def test_a_stuck_second_take_is_stopped_and_the_first_kept(stuck, monkeypatch):
    engine, second = stuck
    monkeypatch.setattr(nano, "_RETRY_NEEDS_S", 1.0)
    monkeypatch.setattr(engine, "_second_take_limit", lambda *_a: 1.5)
    configured = engine.recv_timeout_s
    started = time.monotonic()
    audio = engine.generate(SHORT, language="en")
    assert audio.shape[-1] == int(11.5 * 48_000)
    assert second.exists() and time.monotonic() - started < 60
    assert engine.recv_timeout_s == configured


def test_cancelling_a_running_second_take_returns_no_sound(stuck):
    engine, second = stuck
    scope = InferenceCancellation()

    def cancel():
        until = time.monotonic() + 30
        while not second.exists() and time.monotonic() < until:
            time.sleep(0.02)
        scope.cancel()

    threading.Thread(target=cancel, daemon=True).start()
    with scope.activate(), pytest.raises(InferenceCancelled):
        engine.generate(SHORT, language="en")
    assert second.exists()


@pytest.mark.parametrize("what", ["busy", "restarted"])
def test_an_engine_that_is_busy_or_was_restarted_is_not_asked_again(stuck, monkeypatch, what):
    engine, second = stuck
    real, held = engine._second_take_limit, []

    def limit(*args):
        # Between the takes another request gets its turn, or ends the engine.
        if what == "busy":
            held.append(engine._lock.acquire(timeout=5))
            return 1.0
        engine._proc.kill()
        engine._proc.wait(timeout=10)
        return real(*args)

    monkeypatch.setattr(engine, "_second_take_limit", limit)
    monkeypatch.setattr(nano, "_RETRY_NEEDS_S", 0.5)
    spawned = []
    monkeypatch.setattr(engine, "_spawn", lambda spawn=engine._spawn: (spawned.append(1), spawn())[1])
    try:
        audio = engine.generate(SHORT, language="en")
    finally:
        if held:
            engine._lock.release()
    assert audio.shape[-1] == int(11.5 * 48_000)
    assert len(spawned) == 1 and not second.exists()
