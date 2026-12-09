"""Generated takes must not start or end with the engine's own silence padding.

Engines pad every render with near-silence at both ends; only the dub path
trimmed it, so every Generate / OpenAI-API take opened and closed on a blank.
"""
from types import SimpleNamespace

import pytest
import torch

import services.audio_dsp as dsp
from api.routers import generation as gen
from api.routers import openai_compat as oc

SR = 1000  # 1 sample per ms keeps the arithmetic readable
HEAD, TAIL = 50, 150  # trim_speech_padding keeps 50 ms of lead-in, 150 ms of tail (#4711)


def _padded(lead=400, speech=1000, tail=600):
    """[1, n] take: `lead` ms of engine silence, speech, `tail` ms of silence."""
    return torch.cat([torch.zeros(1, lead), torch.full((1, speech), 0.5),
                      torch.zeros(1, tail)], dim=-1)


@pytest.fixture
def no_dsp(monkeypatch):
    # Isolate the trim from mastering / pedalboard: both become identity.
    monkeypatch.setattr(dsp, "apply_mastering", lambda a, sample_rate=None: a)
    monkeypatch.setattr(dsp, "apply_effects_chain", lambda a, sample_rate, chain: a)


def test_whole_take_trim_strips_engine_padding(no_dsp):
    out = gen._apply_effect_chain(_padded(), SR, "broadcast", trim_edges=True)
    assert out.shape[-1] == 1000 + HEAD + TAIL


def test_preview_chunks_and_raw_keep_their_edges(no_dsp):
    assert gen._apply_effect_chain(_padded(), SR, "broadcast").shape[-1] == 2000
    assert gen._apply_effect_chain(_padded(), SR, "raw", trim_edges=True).shape[-1] == 2000


def test_dead_render_is_not_shrunk(no_dsp):
    silent = torch.zeros(1, 2000)
    assert gen._apply_effect_chain(silent, SR, "broadcast", trim_edges=True).shape[-1] == 2000


@pytest.mark.parametrize("preset,duration,expected", [
    ("broadcast", None, True), (None, None, True), ("raw", None, False),
    ("broadcast", 5.0, False),
])
def test_wants_edge_trim(preset, duration, expected):
    assert gen._wants_edge_trim(preset, duration) is expected


def test_pause_spans_trimmed_so_requested_pause_is_exact():
    segs = [("", 300), ("hello", 500), ("world", 200)]
    out = gen._render_with_pauses(lambda t: _padded(), segs, SR, trim_spans=True)
    # The silence between speech is exactly the requested pause: the trim's
    # kept lead-in and tail count toward it (#4711).
    speech = torch.nonzero(out[0] != 0).flatten()
    gaps = torch.nonzero(speech.diff() > 1).flatten()
    assert len(gaps) == 1
    assert int(speech.diff()[gaps[0]]) - 1 == 500
    # Deliberate leading and trailing pauses survive at their requested length.
    assert int(speech[0]) == 300
    assert out.shape[-1] - 1 - int(speech[-1]) == 200
    assert out.shape[-1] == 300 + 1000 + 500 + 1000 + 200


def test_pause_spans_untrimmed_by_default():
    out = gen._render_with_pauses(lambda t: _padded(), [("hi", 0)], SR)
    assert out.shape[-1] == 2000


class _Backend:
    sample_rate = SR
    applies_own_mastering = True

    def generate(self, text, **kw):
        return _padded()


@pytest.fixture
def openai_tts(monkeypatch):
    import services.watermark as wm
    monkeypatch.setattr(wm, "mark_synthetic", lambda w, sr, **k: w)
    return lambda kw: oc._run_tts(_Backend(), "hi", kw)[0]


def test_openai_speech_trims_edges(openai_tts):
    assert openai_tts({}).shape[-1] == 1000 + HEAD + TAIL


def test_openai_speech_keeps_explicit_duration(openai_tts):
    assert openai_tts({"duration": 2.0}).shape[-1] == 2000


def test_trimmed_tail_fades_out_instead_of_cutting():  # #4229
    """A tail that stops while still audible must end near zero, not on a step."""
    audio = torch.cat([torch.full((1, 1000), 0.5), torch.full((1, 200), 0.3)], dim=-1)
    out = dsp.trim_speech_padding(audio, SR * 24)
    assert abs(float(out[0, -1])) < 0.01
    assert float(out[0, 0]) == 0.5
    assert out.shape[-1] == audio.shape[-1]


def test_fade_leaves_quiet_tail_and_length_alone():
    audio = torch.cat([torch.zeros(1, 100), torch.full((1, 500), 0.5), torch.zeros(1, 400)], dim=-1)
    out = dsp.trim_speech_padding(audio, SR)
    assert out.shape[-1] == 500 + HEAD + TAIL
    assert float(out[0, -1]) == 0.0


@pytest.mark.parametrize("text, preset, duration, trim", [
    ("Hello. [pause 500ms]", "broadcast", 2.0, False),  # #4562: duration span keeps its edges
    ("Hello. [pause 500ms]", "broadcast", None, True),
    ("Hello. [pause 500ms] Bye.", "broadcast", 2.0, True),  # duration cannot reach either span
    ("Hello. [pause 500ms]", "raw", None, False),
])
def test_span_trim_follows_the_duration_exception(text, preset, duration, trim):
    segments, use_spans, trim_spans = gen._plan_generate(text, None, preset, duration)
    assert use_spans
    assert trim_spans is trim
    assert (gen._span_duration(segments, duration) is not None) is (duration is not None and not trim)


def test_span_duration_only_reaches_one_unsplit_span():
    one = [("hi", 500, None)]
    assert gen._span_duration(one, 2.0) == 2.0
    assert gen._span_duration(one, 2.0, chunk_index=0) is None
    assert gen._span_duration(one, 2.0, speed_factor=0.8) is None
    assert gen._span_duration([("hi", 500, 0.8)], 2.0) is None
    assert gen._span_duration([("a", 0), ("b", 0)], 2.0) is None


def test_a_split_duration_span_is_still_trimmed():
    """The renderer splits a long span and sends no duration to its chunks."""
    long_span = " ".join(["This sentence is long enough to need its own chunk."] * 8)
    _, _, trim = gen._plan_generate(f"{long_span} [pause 500ms]", None, "broadcast", 2.0, 120)
    assert trim is True
    _, _, trim = gen._plan_generate("Hello. [pause 500ms]", None, "broadcast", 2.0, 120)
    assert trim is False
