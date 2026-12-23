"""Speech after Whisper's per-chunk token limit is decoded again, not lost (#4873)."""
import importlib
import sys
import types

import pytest

SPEECH = " ".join(f"word{i}" for i in range(40))
LOOP = "same " * 40
LONG_LOOP = "one two three four five six seven eight nine ten " * 6
UNSPACED_LOOP = "ကျေးဇူးပါ" * 12  # Burmese is written without spaces


@pytest.fixture(autouse=True)
def _current_module(monkeypatch):
    """Resolve the module per test: another test may have re-imported it."""
    global ab, _Batched
    ab = importlib.import_module("services.asr_backend")
    _Batched = ab._token_limit_watcher(_Decoder)
    monkeypatch.setattr(ab, "_dense_languages", set())


class _Decoder:
    """Stands in for faster-whisper's batched pipeline: a chunk fills the token
    limit, and its cut-off tail never reaches the segments."""

    no_speech_prob = avg_logprob = 0.0

    def __init__(self, tokens=224, text=SPEECH, language="bn"):
        self.tokens, self.text, self.language, self.calls = tokens, text, language, 0

    def generate_segment_batched(self, features, tokenizer, options):
        return None, [{"tokens": [1] * 30}, {"tokens": [1] * self.tokens}]

    def transcribe(self, _path, **_kw):
        self.calls += 1
        tokenizer = types.SimpleNamespace(
            decode=lambda _tokens: self.text, language_code=self.language)

        def segments():
            # Lazy, like the real one: decoding happens while it is read.
            self.generate_segment_batched(None, tokenizer, None)
            yield _segment("batched", self.no_speech_prob, self.avg_logprob)

        return segments(), _info(self.language)


def _segment(text, no_speech_prob=0.0, avg_logprob=0.0):
    return types.SimpleNamespace(text=text, start=0.0, end=1.0, words=[], tokens=[1] * 40,
                                 no_speech_prob=no_speech_prob, avg_logprob=avg_logprob)


def _info(language):
    return types.SimpleNamespace(language=language, language_probability=1.0, duration=60.0)


class _Sequential:
    def __init__(self, error=None, text="sequential"):
        self.error, self.text, self.calls = error, text, 0

    def transcribe(self, _audio, **kw):
        self.calls += 1
        assert kw["condition_on_previous_text"] is False and kw["vad_filter"] is True
        if self.error:
            raise self.error
        return iter([_segment(self.text)] if self.text else []), _info(kw.get("language", "bn"))


def _faster_whisper(monkeypatch, pipe, sequential=None):
    monkeypatch.setenv("OMNIVOICE_ASR_BATCHED", "1")
    backend = ab.FasterWhisperBackend(model_name="small")
    backend._model = backend._batched_for = sequential or _Sequential()
    backend._device, backend._batched_pipe = "cuda", pipe
    monkeypatch.setattr(backend, "_ensure_model", lambda: None)
    return backend


def _heard(out):
    return [chunk["text"] for chunk in out["chunks"]]


def test_faster_whisper_decodes_a_cut_off_window_sequentially(monkeypatch):
    backend = _faster_whisper(monkeypatch, _Batched())
    assert _heard(backend.transcribe("clip.wav")) == ["sequential"]


def test_a_dense_language_skips_the_batched_pass_next_time(monkeypatch):
    pipe = _Batched()
    backend = _faster_whisper(monkeypatch, pipe)
    backend.transcribe("clip.wav")
    backend.transcribe("clip.wav", language="bn")
    assert pipe.calls == 1
    pipe.tokens = 60
    assert _heard(backend.transcribe("clip.wav", language="en")) == ["batched"]


@pytest.mark.parametrize("tokens, text", [(60, SPEECH), (224, LOOP), (224, UNSPACED_LOOP), (224, LONG_LOOP)])
def test_normal_speech_and_repetition_loops_stay_batched(monkeypatch, tokens, text):
    backend = _faster_whisper(monkeypatch, _Batched(tokens, text))
    assert _heard(backend.transcribe("clip.wav")) == ["batched"]
    assert backend._model.calls == 0 and ab._dense_languages == set()


@pytest.mark.parametrize("sequential", [{"error": RuntimeError("out of memory")}, {"text": ""}])
def test_faster_whisper_keeps_the_batched_text_without_a_replacement(monkeypatch, sequential):
    backend = _faster_whisper(monkeypatch, _Batched(), _Sequential(**sequential))
    assert _heard(backend.transcribe("clip.wav")) == ["batched"]
    assert ab._dense_languages == set()


def test_faster_whisper_reports_a_failure_when_the_batched_pass_heard_nothing(monkeypatch):
    pipe = _Batched()
    pipe.no_speech_prob, pipe.avg_logprob = 0.9, -2.0  # dropped as not speech
    backend = _faster_whisper(monkeypatch, pipe, _Sequential(RuntimeError("out of memory")))
    with pytest.raises(RuntimeError, match="out of memory"):
        backend.transcribe("clip.wav")


def test_ordinary_repeated_words_are_not_a_loop():
    assert not ab._is_repetition_loop(SPEECH + " ha ha ha")


def test_faster_whisper_still_reports_a_failure_with_no_text_to_keep(monkeypatch):
    backend = _faster_whisper(monkeypatch, None, _Sequential(RuntimeError("out of memory")))
    monkeypatch.setenv("OMNIVOICE_ASR_BATCHED", "0")
    with pytest.raises(RuntimeError, match="out of memory"):
        backend.transcribe("clip.wav")


def test_an_earlier_cut_off_does_not_mark_the_next_file(monkeypatch):
    pipe = _Batched()
    backend = _faster_whisper(monkeypatch, pipe)
    backend.transcribe("clip.wav")
    pipe.tokens = 60
    assert _heard(backend.transcribe("clip.wav")) == ["batched"]


def _whisperx(monkeypatch, sequential, tokens=224):
    calls = []

    class Tokenizer:
        def encode(self, _text, add_special_tokens):
            assert add_special_tokens is False
            return types.SimpleNamespace(ids=[1] * tokens)

    def transcribe(_audio, **_kw):
        calls.append(1)
        return {"segments": [{"text": SPEECH, "start": 0.0, "end": 9.0}], "language": "bn"}

    sequential.hf_tokenizer = Tokenizer()
    backend = ab.WhisperXBackend.__new__(ab.WhisperXBackend)
    backend._asr = types.SimpleNamespace(transcribe=transcribe, model=sequential)
    monkeypatch.setattr(backend, "_ensure_asr", lambda: None)
    monkeypatch.setitem(sys.modules, "whisperx", types.ModuleType("whisperx"))
    monkeypatch.setattr(ab, "_decode_audio_16k_mono", lambda _path: object())
    return backend, calls


def test_whisperx_decodes_a_cut_off_window_sequentially(monkeypatch):
    backend, batched = _whisperx(monkeypatch, _Sequential())
    assert _heard(backend.transcribe("clip.wav", word_timestamps=False)) == ["sequential"]
    assert _heard(backend.transcribe("clip.wav", word_timestamps=False, language="bn")) == ["sequential"]
    assert len(batched) == 1


@pytest.mark.parametrize("sequential", [{"error": RuntimeError("out of memory")}, {"text": ""}])
def test_whisperx_keeps_the_batched_text_without_a_replacement(monkeypatch, sequential):
    backend, batched = _whisperx(monkeypatch, _Sequential(**sequential))
    assert _heard(backend.transcribe("clip.wav", word_timestamps=False)) == [SPEECH]
    assert ab._dense_languages == set()
    # Known dense, so batched is skipped first, then used as the fallback.
    ab._dense_languages.add("bn")
    assert _heard(backend.transcribe("clip.wav", word_timestamps=False, language="bn")) == [SPEECH]
    assert len(batched) == 2


def test_whisperx_leaves_normal_speech_alone(monkeypatch):
    sequential = _Sequential()
    backend, _ = _whisperx(monkeypatch, sequential, tokens=60)
    assert _heard(backend.transcribe("clip.wav", word_timestamps=False)) == [SPEECH]
    assert sequential.calls == 0
