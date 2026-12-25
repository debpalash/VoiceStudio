"""Engines print the text they speak; our log and error messages must not."""
import collections
import io
import time
from types import SimpleNamespace

import pytest

from core.spoken_text import HIDDEN, SpokenText
from services.subprocess_backend import SubprocessBackend

TEXT = "My doctor called about 3 results. See you soon! The rest can wait until Monday."
CHINESE = "\u6211\u7684\u533b\u751f\u4eca\u5929\u6253\u7535\u8bdd\u7ed9\u6211"


def _known(**message):
    spoken = SpokenText()
    spoken.remember({"op": "generate", **message})
    return spoken


@pytest.mark.parametrize("line", [
    # CosyVoice, which also spells numbers out before printing.
    "2026-12-25 10:00:00,000 INFO synthesis text My doctor called about three results.",
    "synthesis text See you soon! too short than prompt text",
    # IndexTTS with little video memory.
    ">> Low-VRAM: split into 2 segments: ['MY DOCTOR CALLED ABOUT THREE', 'x']",
    "['_the', '_rest', '_can', '_wait', '_until']",
])
def test_lines_that_repeat_the_text_are_hidden(line):
    assert _known(text=TEXT).hide(line) == HIDDEN


def test_the_voice_sample_transcript_and_instructions_are_hidden_too():
    spoken = _known(text="Hi", ref_text="I recorded this at home.", instruct="Sound very worried.")
    assert spoken.hide("prompt text I recorded this at home.") == HIDDEN
    assert spoken.hide("instruct: sound very worried") == HIDDEN


def test_chinese_is_hidden_from_a_few_characters():
    assert _known(text=CHINESE).hide("synthesis text " + CHINESE[2:7]) == HIDDEN


@pytest.mark.parametrize("line", [
    "yield speech len 4.2, rtf 0.8",
    "RuntimeError: CUDA out of memory. Tried to allocate 2.00 GiB",
    '  File "cosyvoice/cli/cosyvoice.py", line 95, in inference_zero_shot',
    "100%|##########| 10/10 [00:03<00:00,  3.1it/s]",
])
def test_lines_that_help_find_a_fault_stay(line):
    assert _known(text=TEXT, ref_text=CHINESE, ref_audio="/voices/cosyvoice.wav").hide(line) == line


def test_a_long_text_does_not_slow_engine_output():
    spoken = _known(text=" ".join(f"word{i}" for i in range(20_000)))
    started = time.perf_counter()
    for i in range(2_000):
        spoken.hide(f"step {i} of 2000 finished in 0.25 seconds")
    assert time.perf_counter() - started < 2


class _Engine(SubprocessBackend):
    id = "_private"
    display_name = "Private (test)"

    @classmethod
    def is_available(cls):
        return True, "ready"

    @property
    def sample_rate(self):
        return 24000

    @property
    def supported_languages(self):
        return ["en"]


_Engine.__abstractmethods__ = frozenset()


def test_an_engine_request_protects_the_log_and_the_error_text(caplog):
    engine = _Engine()
    output = f"synthesis text {TEXT}\nmodel failed: out of memory\n".encode()
    engine._proc = SimpleNamespace(stdin=io.BytesIO(), stderr=io.BytesIO(output))
    tail = collections.deque()
    try:
        engine._send({"op": "generate", "text": TEXT})
        with caplog.at_level("INFO"):
            engine._drain_stderr(engine._proc, tail)
    finally:
        engine._proc = None
    assert list(tail) == [HIDDEN, "model failed: out of memory"]
    assert "doctor" not in caplog.text
    assert "out of memory" in caplog.text
