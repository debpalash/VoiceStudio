"""A take's fade-in only removes a click; it must not swallow the first word (#4630)."""

import torch

SR = 24000


def test_speech_keeps_its_onset_and_the_tail_still_eases_out():
    # Resolved at run time: other tests may replace app modules in sys.modules.
    from omnivoice.utils.audio import fade_and_pad_audio

    out = fade_and_pad_audio(torch.ones(1, SR), sample_rate=SR)[0]
    pad = SR // 10
    take = out[pad:-pad]

    assert take[0] == 0 and take[-1] == 0  # still no click at either edge
    assert torch.all(take[int(SR * 0.03) : SR // 2] == 1)  # audible from 30 ms on
    assert take[-int(SR * 0.05)] < 0.6  # the 100 ms fade-out is unchanged


def test_a_take_shorter_than_the_fades_is_not_distorted_past_silence():
    from omnivoice.utils.audio import fade_and_pad_audio

    out = fade_and_pad_audio(torch.ones(1, 100), pad_duration=0, sample_rate=SR)
    assert out.shape == (1, 100)
    assert out.min() == 0 and out.max() <= 1
