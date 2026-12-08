"""Edge trimming must not cut or fade a quiet word ending (#4711).

Word-final fricatives, plosive releases and breaths sit 35-50 dB under the
vowel before them. An absolute -50 dBFS floor treated them as silence, so the
take ended 50 ms after the vowel and the 25 ms fade landed on the consonant.
"""
import importlib
import math

import pytest
import torch

SR = 24000
LEAD_S, VOWEL_S, FRICATIVE_S, SILENCE_S = 0.2, 0.3, 0.12, 1.0


@pytest.fixture
def dsp():
    # Resolved per test, not at collection: other tests reload or replace
    # services modules, and a collection-time binding would test a stale copy.
    return importlib.import_module("services.audio_dsp")


def _db(x: torch.Tensor) -> float:
    return 20 * math.log10(float(x.pow(2).mean().sqrt()))


def _word(fricative_s: float = FRICATIVE_S, fricative_db: float = -56.0) -> torch.Tensor:
    """[1, n]: silence, a -12 dBFS-peak vowel, a quiet fricative, silence."""
    t = torch.arange(int(VOWEL_S * SR)) / SR
    vowel = 10 ** (-12 / 20) * torch.sin(2 * math.pi * 220 * t)
    gen = torch.Generator().manual_seed(4711)
    # Uniform noise: RMS -56 dBFS keeps every sample under -50 dBFS (peak ≈ -51.2).
    amp = 10 ** (fricative_db / 20) * math.sqrt(3)
    noise = (torch.rand(int(fricative_s * SR), generator=gen) * 2 - 1) * amp
    return torch.cat([torch.zeros(int(LEAD_S * SR)), vowel, noise,
                      torch.zeros(int(SILENCE_S * SR))]).unsqueeze(0)


def test_quiet_fricative_survives_padding_trim(dsp):
    audio = _word()
    assert float(audio[0, int((LEAD_S + VOWEL_S) * SR):].abs().max()) < 10 ** (-50 / 20)
    out = dsp.trim_speech_padding(audio, SR)
    vowel_end = int((0.05 + VOWEL_S) * SR)  # 50 ms lead-in kept before the vowel
    kept = out.shape[-1] - vowel_end
    assert kept >= int(0.11 * SR), f"only {kept / SR * 1000:.0f} ms kept after the vowel"
    fric = slice(vowel_end, vowel_end + int(FRICATIVE_S * SR))
    src = slice(int((LEAD_S + VOWEL_S) * SR), int((LEAD_S + VOWEL_S + FRICATIVE_S) * SR))
    assert abs(_db(out[0, fric]) - _db(audio[0, src])) < 1.0
    # Genuine trailing silence is still removed.
    assert out.shape[-1] < vowel_end + int((FRICATIVE_S + 0.2) * SR)
    assert abs(float(out[0, -1])) < 1e-6


def test_long_quiet_breath_survives_tail_trim(dsp):
    audio = _word(fricative_s=0.5)
    out = dsp.trim_trailing_silence(audio, SR)
    breath_end = int((LEAD_S + VOWEL_S + 0.5) * SR)
    assert out.shape[-1] >= breath_end
    assert out.shape[-1] < audio.shape[-1]  # the long silent tail is still cut


def test_low_hiss_tail_is_still_trimmed(dsp):
    audio = _word()
    audio[0, -int(SILENCE_S * SR):] = 10 ** (-80 / 20)
    out = dsp.trim_speech_padding(audio, SR)
    assert out.shape[-1] < int((0.05 + VOWEL_S + FRICATIVE_S + 0.2) * SR)


TRIMS = ["trim_speech_padding", "trim_trailing_silence"]


@pytest.mark.parametrize("name", TRIMS)
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_sample_does_not_abort_trim(dsp, name, bad):
    # One NaN/inf from a model glitch must not crash the take: /generate
    # sanitizes non-finite samples later, so the trim still finds the speech.
    audio = _word()
    audio[0, int((LEAD_S + 0.1) * SR)] = bad
    out = getattr(dsp, name)(audio, SR)
    assert out.shape[-1] < audio.shape[-1]  # speech found, trailing silence cut
    assert out.shape[-1] >= int((VOWEL_S + FRICATIVE_S) * SR)


@pytest.mark.parametrize("name", TRIMS)
@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_all_non_finite_take_is_left_whole(dsp, name, bad):
    # No finite speech at all: preserve the take as evidence for the
    # generation integrity guard, like a dead render.
    audio = torch.full((1, SR), bad)
    assert getattr(dsp, name)(audio, SR) is audio


@pytest.mark.parametrize("name", TRIMS)
def test_non_finite_take_without_finite_speech_is_left_whole(dsp, name):
    audio = torch.zeros(1, SR)
    audio[0, 100] = float("nan")
    audio[0, 200] = float("inf")
    assert getattr(dsp, name)(audio, SR) is audio
