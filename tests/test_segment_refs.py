"""Per-segment clone references (Wave 3.2 / Spec 4).

Pure tests over a synthetic vocals wav — no model, no main import.
"""
import os

import numpy as np
import pytest
import soundfile as sf

from services import speaker_clone
from services.speaker_clone import (
    MIN_SEGMENT_REF_DURATION_S,
    extract_segment_refs,
)

SR = 16000


@pytest.fixture
def vocals(tmp_path):
    # 20 s of non-silent audio so every segment slice has content.
    path = tmp_path / "vocals.wav"
    sf.write(str(path), np.float32(np.sin(np.linspace(0, 6000, 20 * SR))), SR)
    return str(path)


def test_long_segments_get_their_own_ref(tmp_path, vocals):
    segs = [
        {"start": 0.0, "end": 4.0, "text": "primera linea", "text_original": "first line"},
        {"start": 5.0, "end": 9.5, "text": "segunda", "text_original": "second line"},
    ]
    out = extract_segment_refs(vocals, segs, str(tmp_path), seg_ids=["a", "b"])
    assert set(out) == {"a", "b"}
    assert os.path.exists(out["a"]["ref_audio"])
    # Reference transcript is the SOURCE text, not the translation.
    assert out["a"]["ref_text"] == "first line"
    assert out["a"]["duration"] == pytest.approx(4.0, abs=0.05)
    assert out["b"]["duration"] == pytest.approx(4.5, abs=0.05)


def test_short_segment_is_omitted_for_fallback(tmp_path, vocals):
    segs = [
        {"start": 0.0, "end": 1.5, "text": "x", "text_original": "short"},   # < 3.0 floor
        {"start": 2.0, "end": 6.0, "text": "y", "text_original": "long enough"},
    ]
    out = extract_segment_refs(vocals, segs, str(tmp_path), seg_ids=["s", "l"])
    assert "s" not in out  # too short → caller falls back to per-speaker ref
    assert "l" in out


def test_default_seg_ids_when_unspecified(tmp_path, vocals):
    segs = [{"start": 0.0, "end": 4.0, "text": "a", "text_original": "a"}]
    out = extract_segment_refs(vocals, segs, str(tmp_path))
    assert "seg_0" in out


def test_text_falls_back_to_translation_without_original(tmp_path, vocals):
    segs = [{"start": 0.0, "end": 4.0, "text": "only translated"}]
    out = extract_segment_refs(vocals, segs, str(tmp_path), seg_ids=["k"])
    assert out["k"]["ref_text"] == "only translated"


def test_clip_clamped_to_audio_bounds(tmp_path, vocals):
    # end beyond the 20 s file → clamped, still produced.
    segs = [{"start": 18.0, "end": 25.0, "text": "t", "text_original": "tail"}]
    out = extract_segment_refs(vocals, segs, str(tmp_path), seg_ids=["t"])
    assert out["t"]["duration"] == pytest.approx(2.0, abs=0.05)  # 18→20


def test_missing_vocals_returns_empty(tmp_path):
    assert extract_segment_refs("/no/such.wav", [{"start": 0, "end": 5}], str(tmp_path)) == {}
    assert extract_segment_refs("", [], str(tmp_path)) == {}


def test_floor_boundary(tmp_path, vocals):
    # exactly at the floor is kept; just under is dropped.
    segs = [
        {"start": 0.0, "end": MIN_SEGMENT_REF_DURATION_S, "text_original": "at floor"},
        {"start": 6.0, "end": 6.0 + MIN_SEGMENT_REF_DURATION_S - 0.1, "text_original": "under"},
    ]
    out = extract_segment_refs(vocals, segs, str(tmp_path), seg_ids=["at", "under"])
    assert "at" in out and "under" not in out


# ── A cue that ends before its last word does ───────────────────────────────


def _voiced(tmp_path, *spans, total=20.0):
    """Digital silence with a tone over each (start, end) span, in seconds."""
    audio = np.zeros(int(total * SR), dtype=np.float32)
    for start, end in spans:
        t = np.arange(int(start * SR), int(end * SR))
        audio[t] = 0.3 * np.sin(2 * np.pi * 220 * t / SR)
    path = tmp_path / "voiced.wav"
    sf.write(str(path), audio, SR)
    return str(path)


def _one_ref(tmp_path, vocals, segs):
    return extract_segment_refs(vocals, segs, str(tmp_path / "refs"))["seg_0"]


def test_early_cue_end_keeps_the_whole_last_word(tmp_path):
    # The transcript names the whole word, so half its audio must not be cut:
    # engines speak the missing half at the start of the dubbed line.
    vocals = _voiced(tmp_path, (0.0, 4.35), (6.0, 9.0))
    ref = _one_ref(tmp_path, vocals, [
        {"start": 0.0, "end": 4.0, "text": "sixty seconds"},
        {"start": 6.0, "end": 9.0, "text": "next"},
    ])
    assert ref["duration"] == pytest.approx(4.35, abs=0.03)
    assert sf.info(ref["ref_audio"]).duration == pytest.approx(ref["duration"], abs=0.001)
    # The recorded cue times identify the source line; they do not move.
    assert (ref["source_start"], ref["source_end"]) == (0.0, 4.0)


def test_clean_cue_end_is_not_extended(tmp_path):
    vocals = _voiced(tmp_path, (0.0, 4.0), (4.3, 8.0))
    ref = _one_ref(tmp_path, vocals, [{"start": 0.0, "end": 4.0, "text": "a"}])
    assert ref["duration"] == pytest.approx(4.0, abs=0.001)


def test_unbroken_speech_keeps_the_cue_end(tmp_path):
    # No pause to stop at: a longer cut would only end inside another word.
    vocals = _voiced(tmp_path, (0.0, 10.0))
    ref = _one_ref(tmp_path, vocals, [{"start": 0.0, "end": 4.0, "text": "a"}])
    assert ref["duration"] == pytest.approx(4.0, abs=0.001)


@pytest.mark.parametrize("speaker, next_start", [("A", 4.2), ("B", 4.5)])
def test_extension_never_reaches_the_next_line(tmp_path, speaker, next_start):
    # Same speaker: stop at the next line. Another speaker: stay a guard away.
    vocals = _voiced(tmp_path, (0.0, 4.35), (4.6, 9.0))
    ref = _one_ref(tmp_path, vocals, [
        {"start": 0.0, "end": 4.0, "text": "a", "speaker_id": "A"},
        {"start": next_start, "end": 9.0, "text": "b", "speaker_id": speaker},
    ])
    assert ref["duration"] == pytest.approx(4.0, abs=0.001)


def test_extension_respects_the_reference_limit(tmp_path):
    # An over-limit reference is refused for the speaker's other lines.
    limit = speaker_clone.MAX_REF_DURATION_S
    vocals = _voiced(tmp_path, (0.0, limit + 0.3))
    ref = _one_ref(tmp_path, vocals, [{"start": 0.0, "end": limit - 0.1, "text": "a"}])
    assert ref["duration"] <= limit


def test_pooled_speaker_clone_keeps_whole_last_words(tmp_path):
    vocals = _voiced(tmp_path, (0.0, 4.3), (6.0, 10.35))
    clones = speaker_clone.extract_speaker_clones(vocals, [
        {"start": 0.0, "end": 4.0, "text": "one", "speaker_id": "A"},
        {"start": 6.0, "end": 10.0, "text": "two", "speaker_id": "A"},
    ], str(tmp_path / "refs"))
    # 4.30 s + 20 ms pad + 4.35 s
    assert clones["A"]["duration"] == pytest.approx(8.67, abs=0.05)
