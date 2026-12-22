"""Speech after Whisper's per-chunk token limit is decoded again, not lost (#4873)."""
import types

import pytest

from services import asr_backend as ab

SPEECH = " ".join(f"word{i}" for i in range(40))
LOOP = "same " * 40


@pytest.fixture(autouse=True)
def _forget_learned_lengths(monkeypatch):
    monkeypatch.setattr(ab, "_dense_chunk_seconds", {})


class _Decoder:
    """Stands in for faster-whisper's batched pipeline: above ``fits`` seconds a
    chunk fills the token limit, and its cut-off tail never reaches the segments."""

    def __init__(self, fits, text=SPEECH, language="bn"):
        self.fits, self.text, self.language, self.asked = fits, text, language, []

    def generate_segment_batched(self, features, tokenizer, options):
        return None, [{"tokens": [1] * 30}, {"tokens": [1] * (224 if features > self.fits else 60)}]

    def transcribe(self, _path, **kw):
        seconds = kw.get("chunk_length", 30)
        self.asked.append(seconds)
        tokenizer = types.SimpleNamespace(decode=lambda _tokens: self.text)

        def segments():
            # Lazy, like the real one: decoding happens while it is read.
            self.generate_segment_batched(seconds, tokenizer, None)
            yield types.SimpleNamespace(
                text=f"{self.text} @{seconds}", start=0.0, end=1.0, words=[],
                tokens=[1] * 40, no_speech_prob=0.0, avg_logprob=0.0)

        return segments(), types.SimpleNamespace(
            language=self.language, language_probability=1.0, duration=60.0)


_Batched = ab._token_limit_watcher(_Decoder)


def _faster_whisper(monkeypatch, pipe):
    monkeypatch.setenv("OMNIVOICE_ASR_BATCHED", "1")
    backend = ab.FasterWhisperBackend(model_name="small")
    backend._model = backend._batched_for = object()
    backend._device, backend._batched_pipe = "cuda", pipe
    monkeypatch.setattr(backend, "_ensure_model", lambda: None)
    return backend


def test_faster_whisper_shortens_chunks_until_the_speech_fits(monkeypatch):
    pipe = _Batched(fits=8)
    out = _faster_whisper(monkeypatch, pipe).transcribe("clip.wav")
    assert pipe.asked == [30, 15, 8]
    assert out["chunks"][0]["text"].endswith("@8")


def test_the_length_that_worked_is_reused_for_that_language_only(monkeypatch):
    backend = _faster_whisper(monkeypatch, _Batched(fits=8))
    backend.transcribe("clip.wav")
    backend._batched_pipe = again = _Batched(fits=8)
    backend.transcribe("clip.wav", language="bn")
    assert again.asked == [8]
    backend._batched_pipe = auto = _Batched(fits=8)
    backend.transcribe("clip.wav")
    assert auto.asked == [30, 8]
    backend._batched_pipe = english = _Batched(fits=30, language="en")
    backend.transcribe("clip.wav", language="en")
    assert english.asked == [30]


def test_a_repetition_loop_is_not_decoded_again(monkeypatch):
    pipe = _Batched(fits=1, text=LOOP)
    _faster_whisper(monkeypatch, pipe).transcribe("clip.wav")
    assert pipe.asked == [30]


def test_the_search_stops_and_a_failed_one_is_not_remembered(monkeypatch):
    pipe = _Batched(fits=1)
    _faster_whisper(monkeypatch, pipe).transcribe("clip.wav")
    assert pipe.asked == [30, 15, 8, 5]
    assert ab._dense_chunk_seconds == {}


def test_whisperx_shortens_chunks_until_the_speech_fits(monkeypatch):
    asked = []

    class Tokenizer:
        def encode(self, text, add_special_tokens):
            assert add_special_tokens is False
            return types.SimpleNamespace(ids=[1] * (224 if text.endswith("full") else 30))

    def transcribe(_audio, **kw):
        asked.append(kw.get("chunk_size", 30))
        text = SPEECH + (" full" if asked[-1] > 15 else " whole")
        return {"segments": [{"text": text, "start": 0.0, "end": 9.0}], "language": "bn"}

    backend = ab.WhisperXBackend.__new__(ab.WhisperXBackend)
    backend._asr = types.SimpleNamespace(
        transcribe=transcribe, model=types.SimpleNamespace(hf_tokenizer=Tokenizer()))
    monkeypatch.setattr(backend, "_ensure_asr", lambda: None)
    monkeypatch.setitem(__import__("sys").modules, "whisperx", types.ModuleType("whisperx"))
    monkeypatch.setattr(ab, "_decode_audio_16k_mono", lambda _path: object())
    out = backend.transcribe("clip.wav", word_timestamps=False)
    assert asked == [30, 15]
    assert out["chunks"][0]["text"].endswith("whole")
