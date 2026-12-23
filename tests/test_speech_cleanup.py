import numpy as np
import pytest
import soundfile as sf


@pytest.mark.parametrize("frequency", [50, 60])
def test_removes_mains_hum_and_stable_harmonic_without_filtering_nearby_tones(tmp_path, frequency):
    from services.speech_cleanup import remove_mains_hum

    rate = 16000
    clock = np.arange(rate * 4) / rate
    tone = lambda hz: np.sin(2 * np.pi * hz * clock)
    signal = np.column_stack([
        0.1 * tone(frequency) + 0.1 * tone(frequency * 2) + 0.2 * tone(frequency * 2 + 17),
        -0.1 * tone(frequency) + 0.1 * tone(frequency * 2) + 0.2 * tone(frequency * 2 + 17),
    ])
    source, output = tmp_path / "recording.wav", tmp_path / "dehummed.wav"
    sf.write(source, signal, rate, subtype="FLOAT")
    assert remove_mains_hum(source, output)
    converted, sr = sf.read(output)
    assert sr == rate and converted.shape == signal.shape
    # Ignore the filter's initial settling period.
    def magnitude(audio, hz):
        return abs(np.mean(audio[rate:, 0] * np.exp(-2j * np.pi * hz * clock[rate:])))
    for hz in (frequency, frequency * 2):
        assert magnitude(converted, hz) < 0.02 * magnitude(signal, hz)
    assert magnitude(converted, frequency * 2 + 17) > 0.95 * magnitude(signal, frequency * 2 + 17)


def test_clean_non_mains_recording_needs_no_extra_filter(tmp_path):
    from services.speech_cleanup import remove_mains_hum

    rate = 16000
    clock = np.arange(rate * 4) / rate
    source, output = tmp_path / "recording.wav", tmp_path / "dehummed.wav"
    sf.write(source, 0.2 * np.sin(2 * np.pi * 127 * clock), rate, subtype="FLOAT")
    assert not remove_mains_hum(source, output)
    assert not output.exists()
