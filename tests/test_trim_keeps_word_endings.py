"""Edge trimming must not cut or fade a quiet word ending (#4711).

Word-final fricatives, plosive releases and breaths sit 35-50 dB under the
vowel before them. An absolute -50 dBFS floor treated them as silence, so the
take ended 50 ms after the vowel and the 25 ms fade landed on the consonant.
"""
import math

import torch

from services.audio_dsp import trim_speech_padding, trim_trailing_silence

SR = 24000
LEAD_S, VOWEL_S, FRICATIVE_S, SILENCE_S = 0.2, 0.3, 0.12, 1.0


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


def test_quiet_fricative_survives_padding_trim():
    audio = _word()
    assert float(audio[0, int((LEAD_S + VOWEL_S) * SR):].abs().max()) < 10 ** (-50 / 20)
    out = trim_speech_padding(audio, SR)
    vowel_end = int((0.05 + VOWEL_S) * SR)  # 50 ms lead-in kept before the vowel
    kept = out.shape[-1] - vowel_end
    assert kept >= int(0.11 * SR), f"only {kept / SR * 1000:.0f} ms kept after the vowel"
    fric = slice(vowel_end, vowel_end + int(FRICATIVE_S * SR))
    src = slice(int((LEAD_S + VOWEL_S) * SR), int((LEAD_S + VOWEL_S + FRICATIVE_S) * SR))
    assert abs(_db(out[0, fric]) - _db(audio[0, src])) < 1.0
    # Genuine trailing silence is still removed.
    assert out.shape[-1] < vowel_end + int((FRICATIVE_S + 0.2) * SR)
    assert abs(float(out[0, -1])) < 1e-6


def test_long_quiet_breath_survives_tail_trim():
    audio = _word(fricative_s=0.5)
    out = trim_trailing_silence(audio, SR)
    breath_end = int((LEAD_S + VOWEL_S + 0.5) * SR)
    assert out.shape[-1] >= breath_end
    assert out.shape[-1] < audio.shape[-1]  # the long silent tail is still cut


def test_low_hiss_tail_is_still_trimmed():
    audio = _word()
    audio[0, -int(SILENCE_S * SR):] = 10 ** (-80 / 20)
    out = trim_speech_padding(audio, SR)
    assert out.shape[-1] < int((0.05 + VOWEL_S + FRICATIVE_S + 0.2) * SR)
