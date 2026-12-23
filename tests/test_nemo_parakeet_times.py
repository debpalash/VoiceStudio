"""Parakeet through NeMo reports real times (NeMo 2.2 renamed the field)."""

import importlib
from types import SimpleNamespace

import pytest

STAMPS = {
    "word": [
        {"word": "Good", "start_offset": 10, "end_offset": 14, "start": 0.8, "end": 1.12},
        {"word": "morning.", "start_offset": 15, "end_offset": 21, "start": 1.2, "end": 1.68},
        {"word": "Hello.", "start_offset": 40, "end_offset": 44, "start": 3.2, "end": 3.52},
    ],
    "segment": [
        {"segment": "Good morning.", "start_offset": 10, "end_offset": 21, "start": 0.8, "end": 1.68},
        {"segment": "Hello.", "start_offset": 40, "end_offset": 44, "start": 3.2, "end": 3.52},
    ],
}


def _transcribe(**hypothesis):
    backend = importlib.import_module("services.asr_backend").NeMoASRBackend()
    hyp = SimpleNamespace(text="Good morning. Hello.", **hypothesis)
    backend._model = SimpleNamespace(transcribe=lambda paths, timestamps: [hyp])
    return backend.transcribe("speech.wav")["segments"]


@pytest.mark.parametrize("field", ["timestamp", "timestep"])
def test_sentences_and_words_are_timed_in_seconds(field):
    segments = _transcribe(**{field: STAMPS})
    assert [(s["text"], s["start"], s["end"]) for s in segments] == [
        ("Good morning.", 0.8, 1.68), ("Hello.", 3.2, 3.52)]
    assert [[w["word"] for w in s["words"]] for s in segments] == [["Good", "morning."], ["Hello."]]


@pytest.mark.parametrize("stamps", [None, [], {"word": [{"word": "Good", "start_offset": 10, "end_offset": 14}]}])
def test_frame_numbers_are_never_shown_as_seconds(stamps):
    (segment,) = _transcribe(timestamp=stamps)
    assert segment["text"] == "Good morning. Hello."
    assert (segment["start"], segment["end"], segment["words"]) == (0.0, None, [])
