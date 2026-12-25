"""Engines print the text they speak; our log and error messages must not."""
import collections
import io
import sys
import time
from pathlib import Path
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


@pytest.mark.parametrize("line", [
    "INFO synthesis text I have three cats.",
    "[chunk 1] I have three cats",
    "I have twenty-three cats",
])
def test_a_short_sentence_with_its_number_spelled_out_is_hidden(line):
    assert _known(text="I have 3 cats.").hide(line) == HIDDEN


@pytest.mark.parametrize("text,line", [
    ("I have 123 cats.", "[chunk 1] I have one hundred twenty-three cats"),
    ("I have 3 cats, 2 dogs and 14 red hens.", "I have three cats"),
    ("No. Yes.", "No. Yes."),
    ("call 1234 5678 now", "call one thousand two hundred thirty-four five thousand six hundred seventy-eight now"),
    ("1 a 2 a 3 a 4 a 5 go home", "one a two a three a four a five go home"),
    ("I have 1,234 cats.", "I have one thousand two hundred thirty-four cats"),
    ("It costs 3.50 today", "it costs three point five zero today"),
    ("Meet me at 10:30, please", "meet me at half past ten"),
    ("Flight 7 leaves at 9", "synthesis: flight seven leaves at nine"),
])
def test_text_broken_up_by_numbers_or_full_stops_is_hidden(text, line):
    assert _known(text=text).hide(line) == HIDDEN


def test_a_one_word_text_is_hidden_when_the_engine_prints_it():
    spoken = _known(text="No.")
    assert spoken.hide("synthesis text No.") == HIDDEN
    assert spoken.hide("No.") == HIDDEN


@pytest.mark.parametrize("text,line", [
    ("No.", "ModuleNotFoundError: No module named 'transformers'"),
    ("No.", "there is no compiled kernel for this card"),
    ("No such file.", "FileNotFoundError: [Errno 2] No such file or directory: 'model.bin'"),
    ("Out of memory!", "torch.OutOfMemoryError: CUDA out of memory."),
    ("3 of 4", "loaded 2 of 9 shards"),
    ("Loading 3 cats", "loading weights for the model, then the tokenizer and all of its cats"),
])
def test_everyday_words_do_not_hide_a_fault(text, line):
    assert _known(text=text).hide(line) == line


def test_a_restarted_engine_starts_with_nothing_to_hide():
    engine = _Engine()
    try:
        engine.generate(TEXT)
        assert engine._spoken_text.hide(TEXT) == HIDDEN
        engine.shutdown()
        engine.generate("Something else entirely, spoken later.")
        assert engine._spoken_text.hide(TEXT) == TEXT
    finally:
        engine.shutdown()


def test_a_long_text_does_not_slow_engine_output():
    spoken = _known(text=" ".join(f"word{i}" for i in range(20_000)) + ". Room 5 is ready." * 200 + " See you soon." * 200)
    started = time.perf_counter()
    for i in range(2_000):
        spoken.hide(f"step {i} of 2000 finished in 0.25 seconds")
    assert time.perf_counter() - started < 2


@pytest.mark.parametrize("text", ["1 2 3 4 5 go home", "1 a 2 a 3 a 4 a 5 go home"])
def test_a_text_full_of_numbers_does_not_slow_engine_output(text):
    spoken = _known(text=text)
    started = time.perf_counter()
    assert spoken.hide("a step " * 2_000 + "done") != HIDDEN
    assert time.perf_counter() - started < 0.5


class _Engine(SubprocessBackend):
    id = "_private"
    display_name = "Private (test)"

    @classmethod
    def venv_python(cls):
        return Path(sys.executable)

    @classmethod
    def sidecar_script(cls):
        return Path(__file__).parents[1] / "engines" / "_echo" / "main.py"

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


def test_scrubbing_a_path_does_not_let_the_text_around_it_through(caplog):
    engine = _Engine()
    text = "HIV /home/example/x"
    engine._spoken_text.remember({"text": text})
    tail = collections.deque()
    with caplog.at_level("INFO"):
        engine._drain_stderr(SimpleNamespace(stderr=io.BytesIO(text.encode())), tail)
    assert list(tail) == [HIDDEN]
    assert "HIV" not in caplog.text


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
