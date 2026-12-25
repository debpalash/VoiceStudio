"""MOSS-TTS-Nano sometimes rambles on, or stops after the first sentence.

Lengths are from 155 real takes on Windows and Linux.
"""
import pytest
import torch

import engines.moss_tts_nano_subprocess as nano
from services.inference_cancellation import InferenceCancelled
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
