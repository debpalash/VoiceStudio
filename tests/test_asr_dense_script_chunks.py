"""Batched Whisper chunks must fit the 448-token limit for dense scripts.

WhisperX and faster-whisper's batched pipeline decode each VAD chunk once and
stop at 224 text tokens. A 30 s chunk of Bengali speech needs far more tokens
than that, so the transcript stopped mid-character and the rest of the chunk's
speech was dropped. Chunks are sized per language from Whisper's token
density; languages it tokenizes compactly keep the 30 s default.
"""
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("OMNIVOICE_MODEL", "test")
os.environ.setdefault("OMNIVOICE_DISABLE_FILE_LOG", "1")

from services import asr_backend as ab  # noqa: E402


@pytest.mark.parametrize("language, expected", [
    ("bn", 6), ("bn-BD", 6), ("BN", 6), ("ml", 4), ("hi", 9), ("my", 3),
    ("ar", 21), ("en", 30), ("de", 30), ("tr", 30), (None, 30), ("", 30),
])
def test_chunk_seconds(language, expected):
    assert ab.whisper_chunk_seconds(language) == expected


def test_every_dense_chunk_is_within_bounds():
    for code in ab.WHISPER_TOKEN_DENSITY:
        seconds = ab.whisper_chunk_seconds(code)
        assert ab.WHISPER_MIN_CHUNK_SECONDS <= seconds <= ab.WHISPER_DEFAULT_CHUNK_SECONDS


class _FakeWhisperX:
    def __init__(self, detected="bn"):
        self.detected = detected
        self.kwargs = None

    def detect_language(self, _audio):
        return self.detected

    def transcribe(self, _audio, **kwargs):
        self.kwargs = kwargs
        return {"segments": [{"text": "x", "start": 0.0, "end": 1.0}],
                "language": kwargs.get("language")}


def _whisperx_backend(monkeypatch, fake):
    import sys
    import types

    monkeypatch.setitem(sys.modules, "whisperx", types.ModuleType("whisperx"))
    backend = ab.WhisperXBackend.__new__(ab.WhisperXBackend)
    backend._asr = fake
    monkeypatch.setattr(backend, "_ensure_asr", lambda: None, raising=False)
    monkeypatch.setattr(ab, "_decode_audio_16k_mono", lambda _p: [0.0])
    return backend


def test_whisperx_uses_language_chunk(monkeypatch):
    fake = _FakeWhisperX()
    backend = _whisperx_backend(monkeypatch, fake)
    backend.transcribe("clip.wav", word_timestamps=False, language="bn")
    assert fake.kwargs["chunk_size"] == 6 and fake.kwargs["language"] == "bn"


def test_whisperx_detects_language_before_sizing_chunks(monkeypatch):
    fake = _FakeWhisperX(detected="bn")
    backend = _whisperx_backend(monkeypatch, fake)
    out = backend.transcribe("clip.wav", word_timestamps=False)
    assert fake.kwargs["chunk_size"] == 6 and fake.kwargs["language"] == "bn"
    assert out["language"] == "bn"


def test_whisperx_keeps_default_chunk_for_english(monkeypatch):
    fake = _FakeWhisperX(detected="en")
    backend = _whisperx_backend(monkeypatch, fake)
    backend.transcribe("clip.wav", word_timestamps=False)
    assert fake.kwargs["chunk_size"] == 30


class _FakeBatched:
    def __init__(self, detected):
        self.detected = detected
        self.calls = []

    def transcribe(self, _audio, **kwargs):
        self.calls.append(kwargs)
        seg = SimpleNamespace(start=0.0, end=1.0, text="x", words=None,
                              no_speech_prob=0.0, avg_logprob=0.0)
        lang = kwargs.get("language") or self.detected
        return iter([seg]), SimpleNamespace(language=lang, language_probability=1.0, duration=1.0)


def _batched_backend(monkeypatch, pipe):
    monkeypatch.setenv("OMNIVOICE_ASR_BATCHED", "1")
    backend = ab.FasterWhisperBackend(model_name="small")
    seq = _FakeBatched("en")
    backend._model = seq
    backend._device = "cuda"
    backend._batched_pipe = pipe
    backend._batched_for = seq
    monkeypatch.setattr(backend, "_ensure_model", lambda: None)
    return backend


def test_faster_whisper_batched_uses_language_chunk(monkeypatch):
    pipe = _FakeBatched("bn")
    backend = _batched_backend(monkeypatch, pipe)
    backend.transcribe("clip.wav", word_timestamps=False, language="bn")
    assert [c["chunk_length"] for c in pipe.calls] == [6]


def test_faster_whisper_batched_redecodes_detected_dense_script(monkeypatch):
    pipe = _FakeBatched("bn")
    backend = _batched_backend(monkeypatch, pipe)
    out = backend.transcribe("clip.wav", word_timestamps=False)
    assert [c["chunk_length"] for c in pipe.calls] == [30, 6]
    assert pipe.calls[1]["language"] == "bn"
    assert out["language"] == "bn"


def test_faster_whisper_batched_single_pass_for_compact_script(monkeypatch):
    pipe = _FakeBatched("en")
    backend = _batched_backend(monkeypatch, pipe)
    backend.transcribe("clip.wav", word_timestamps=False)
    assert [c["chunk_length"] for c in pipe.calls] == [30]
