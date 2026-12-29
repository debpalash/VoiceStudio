"""Second-pass ASR QC scoring (Wave 3.3 / Spec 5) — pure, no ASR/main import."""

import pytest

from services.dub_qc import score_dub, word_error_rate


# ── word_error_rate ──────────────────────────────────────────────────────────

def test_wer_identical_is_zero():
    assert word_error_rate("hello there world", "hello there world") == 0.0


def test_wer_case_and_punctuation_insensitive():
    assert word_error_rate("Hello, world!", "hello world") == 0.0


def test_wer_one_substitution():
    # 1 edit over 3 reference tokens.
    assert word_error_rate("the cat sat", "the dog sat") == pytest.approx(1 / 3)


def test_wer_empty_reference_with_hypothesis_is_one():
    assert word_error_rate("", "something") == 1.0


def test_wer_both_empty_is_zero():
    assert word_error_rate("", "") == 0.0


def test_wer_completely_different():
    assert word_error_rate("alpha beta", "x y z") >= 1.0


def test_wer_no_space_scripts_score_per_character():
    # ``\w+`` took a whole Chinese, Japanese or Thai clause as one token, so a
    # single wrong character scored as total drift. One codepoint per token.
    assert word_error_rate("你好世界", "你好世晚") == pytest.approx(1 / 4)
    assert word_error_rate("こんにちは世界", "こんにちは世界です") == pytest.approx(2 / 7)
    # Thai vowel marks are not word characters; they count as codepoints too.
    assert word_error_rate("สวัสดีชาวโลก", "สวัสดีชาวโลกครับ") == pytest.approx(4 / 12)


def test_wer_supplementary_ideographs_score_per_character():
    # Extension B ideographs are outside the BMP; a wrong one is one character.
    reference = "\U00020000\U00020001\U00020002\U00020003"
    hypothesis = "\U00020000\U00020001\U00020002\U00020004"
    assert word_error_rate(reference, hypothesis) == pytest.approx(1 / 4)


def test_wer_no_space_script_punctuation_is_stripped():
    # ・ and 。 are punctuation, not characters of the line; so is Thai ๏.
    assert word_error_rate("東京・大阪。", "東京大阪") == pytest.approx(0.0)
    assert word_error_rate("สวัสดี๏", "สวัสดี") == pytest.approx(0.0)
    assert word_error_rate("東京・大阪", "東京・京都") == pytest.approx(2 / 4)


def test_wer_spaced_scripts_keep_word_tokens():
    assert word_error_rate("naïve café", "naïve cafe") == pytest.approx(1 / 2)


def test_wer_canonical_unicode_spellings_score_zero():
    # Composed vs. decomposed accents spell the same word; drift must be 0.
    # See issue #2693 — composed "ï" (U+00EF) vs. decomposed "i" + U+0308
    # should not register as drift; reversed direction also passes.
    import unicodedata

    composed = "naïve café"
    decomposed = unicodedata.normalize("NFD", composed)
    assert word_error_rate(composed, decomposed) == 0.0
    assert word_error_rate(decomposed, composed) == 0.0

    # Hangul pre-composed syllable vs. jamo sequence for the same syllable.
    composed_hangul = "한글"
    jamo_hangul = unicodedata.normalize("NFD", composed_hangul)
    assert word_error_rate(composed_hangul, jamo_hangul) == 0.0
    assert word_error_rate(jamo_hangul, composed_hangul) == 0.0

    # Japanese voiced katakana (ガ U+30AC vs. カ U+30AB + ゛ U+3099).
    composed_kana = "ガラス"
    decomposed_kana = unicodedata.normalize("NFD", composed_kana)
    assert word_error_rate(composed_kana, decomposed_kana) == 0.0


def test_wer_genuine_accent_difference_still_scores_drift():
    # NFC normalization collapses canonical equivalence only, so a real accent
    # change is preserved as drift.
    assert word_error_rate("naïve", "naive") == pytest.approx(1 / 1)


# ── score_dub ────────────────────────────────────────────────────────────────

def _seg(start, end, text, sid=None):
    d = {"start": start, "end": end, "text": text}
    if sid is not None:
        d["id"] = sid
    return d


def test_clean_dub_no_flags():
    dub = [_seg(0, 3, "hello world", "a"), _seg(3, 6, "good morning", "b")]
    recog = [_seg(0.1, 2.9, "hello world"), _seg(3.0, 5.8, "good morning")]
    out = score_dub(dub, recog)
    assert [q.flagged for q in out] == [False, False]
    assert out[0].seg_id == "a"
    assert all(q.drift == 0.0 for q in out)


def test_canonical_unicode_respelling_is_not_drift_in_score_dub():
    import unicodedata

    text = "naïve café"
    recog = [_seg(0, 3, unicodedata.normalize("NFD", text))]
    out = score_dub([_seg(0, 3, text, "a")], recog)
    assert out[0].drift == 0.0
    assert out[0].flagged is False
    assert out[0].target_text == text
    assert out[0].recognized_text == unicodedata.normalize("NFD", text)


def test_drifted_segment_is_flagged():
    dub = [_seg(0, 3, "the quarterly report is ready", "a")]
    # ASR heard something quite different (mispronunciation / bad clone).
    recog = [_seg(0, 3, "the quarter lee deport is read")]
    out = score_dub(dub, recog, drift_threshold=0.5)
    assert out[0].flagged is True
    assert out[0].recognized_text == "the quarter lee deport is read"


def test_one_wrong_character_does_not_flag_a_chinese_line():
    dub = [_seg(0, 3, "今天天气很好，我们去公园吧", "a")]
    recog = [_seg(0, 3, "今天天气很好，我们去公园把")]  # one character off
    out = score_dub(dub, recog, drift_threshold=0.5)
    assert out[0].drift == pytest.approx(1 / 12, abs=1e-3)
    assert out[0].flagged is False


def test_measured_timing_from_recognition():
    dub = [_seg(0.0, 5.0, "hello", "a")]
    recog = [_seg(0.4, 1.2, "hello")]
    out = score_dub(dub, recog)
    assert out[0].new_start == pytest.approx(0.4)
    assert out[0].new_end == pytest.approx(1.2)


def test_segment_with_no_overlap_scores_full_drift():
    dub = [_seg(0, 3, "spoken line", "a")]
    recog = [_seg(10, 12, "elsewhere")]  # no time overlap
    out = score_dub(dub, recog)
    assert out[0].recognized_text == ""
    assert out[0].drift == 1.0 and out[0].flagged
    assert out[0].new_start is None


def test_multiple_recognized_segments_concatenate():
    dub = [_seg(0, 6, "one two three four", "a")]
    recog = [_seg(0, 3, "one two"), _seg(3, 6, "three four")]
    out = score_dub(dub, recog)
    assert out[0].recognized_text == "one two three four"
    assert out[0].drift == 0.0


def test_seg_ids_override():
    dub = [_seg(0, 3, "x")]
    out = score_dub(dub, [_seg(0, 3, "x")], seg_ids=["custom"])
    assert out[0].seg_id == "custom"


# ── recognized segments that do not end where the dub lines do ───────────────

_LINES = [
    _seg(0, 2, "Where are you going?", "a"),
    _seg(2, 4, "To the market.", "b"),
    _seg(4, 7, "Bring some bread back, please.", "c"),
]


@pytest.mark.parametrize("recog", [
    # A tenth of a second late, so each segment touches the next line.
    [_seg(0, 2.1, "Where are you going?"), _seg(2.1, 4.1, "To the market."),
     _seg(4.1, 7, "Bring some bread back, please.")],
    # Two lines, or all of them, heard as one segment.
    [_seg(0, 4, "Where are you going? To the market."), _seg(4, 7, "Bring some bread back, please.")],
    [_seg(0, 7, "Where are you going? To the market. Bring some bread back, please.")],
    # A segment that ends in the middle of a line.
    [_seg(0, 3, "Where are you going? To the"), _seg(3, 7, "market. Bring some bread back, please.")],
])
def test_words_of_a_neighbouring_line_are_not_drift(recog):
    out = score_dub(_LINES, recog)
    assert [(q.drift, q.flagged, q.recognized_text) for q in out] == [
        (0.0, False, line["text"]) for line in _LINES
    ]


@pytest.mark.parametrize("lines, recog", [
    # The first line's other word was heard before the shared segment ...
    (["thank you", "you too"], [_seg(0, 0.5, "thank"), _seg(0.5, 2.5, "you you"), _seg(2.5, 4, "too")]),
    # ... and here the second line's other word comes after it.
    (["me too", "too late"], [_seg(0, 1.5, "me"), _seg(1.5, 3.5, "too too"), _seg(3.5, 4, "late")]),
])
def test_a_line_cut_in_two_shares_only_the_rest_of_its_words(lines, recog):
    dub = [_seg(2 * i, 2 * i + 2, line) for i, line in enumerate(lines)]
    out = score_dub(dub, recog)
    assert [(q.drift, q.recognized_text) for q in out] == [(0.0, line) for line in lines]


def test_a_touching_segment_does_not_stretch_the_measured_time():
    recog = [_seg(0, 2.1, "Where are you going?"), _seg(2.1, 4, "To the market.")]
    out = score_dub(_LINES[:2], recog)
    assert [(q.new_start, q.new_end) for q in out] == [(0, 2.1), (2.1, 4)]


@pytest.mark.parametrize("recog, flagged", [
    # The first line is wrong, the second is right.
    ([_seg(0, 4, "Wear argue go in to the market.")], ["a"]),
    # The second line was not spoken; its neighbour only touches it, or was
    # timed right across it.
    ([_seg(0, 2.1, "Where are you going?")], ["b"]),
    ([_seg(0, 4, "Where are you going?")], ["b"]),
    # Repeated or added words belong to the line they were heard in.
    ([_seg(0, 4, "Where are you going where are you going to the market")], ["a"]),
    ([_seg(0, 2.1, "Where are you going hello there"), _seg(2.1, 4, "To the market.")], ["a"]),
])
def test_only_the_wrong_line_is_flagged_when_a_segment_is_shared(recog, flagged):
    out = score_dub(_LINES[:2], recog)
    assert [q.seg_id for q in out if q.flagged] == flagged


@pytest.mark.parametrize("lines, text", [
    (["今天天气很好。", "「我们去公园吧。」"], "今天天气很好。「我们去公园吧。」"),
    (["¡Hola!", "¿Qué tal?"], "¡Hola! ¿Qué tal?"),
])
def test_shared_text_is_split_with_its_punctuation(lines, text):
    dub = [_seg(i, i + 1, line) for i, line in enumerate(lines)]
    out = score_dub(dub, [_seg(0, 2, text)])
    assert [q.recognized_text for q in out] == lines
    assert [q.drift for q in out] == [0.0, 0.0]


def test_a_line_without_words_does_not_take_its_neighbours():
    dub = [_seg(0, 2, "Hello there."), _seg(2, 4, "")]
    out = score_dub(dub, [_seg(0, 2.2, "Hello there.")])
    assert [q.flagged for q in out] == [False, False]
    # Speech inside the silent line itself is still reported.
    out = score_dub(dub, [_seg(0, 2, "Hello there."), _seg(2, 4, "la la")])
    assert [q.flagged for q in out] == [False, True]
