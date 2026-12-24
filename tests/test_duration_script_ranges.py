"""The duration estimator must weigh each script by its own Unicode block.

``RuleDurationEstimator.ranges`` maps blocks by their end code point and looks a
character up with ``bisect``, so a block missing from the table silently takes
the weight of the next listed block. The table jumped from Latin Extended
Additional (U+1EFF) straight to Hiragana (U+309F): polytonic Greek, Glagolitic,
Latin Extended-C, Coptic, Georgian Supplement, Tifinagh and Ethiopic Extended
letters all weighed as kana (2.2 instead of ~1.0), so their target duration came
out about twice as long. Katakana Phonetic Extensions and Hangul Jamo
Extended-B had the same gap and weighed as CJK ideographs.
"""

import unicodedata

import pytest


# Resolved at call time: another test may replace these modules in sys.modules.
def _estimator():
    from omnivoice.utils.duration import RuleDurationEstimator

    return RuleDurationEstimator()


@pytest.mark.parametrize(
    "char, script",
    [
        ("\u1f04", "greek"),  # Greek Extended: alpha with psili and oxia
        ("\u1fb3", "greek"),  # Greek Extended: alpha with ypogegrammeni
        ("\u2c00", "default"),  # Glagolitic capital letter azu
        ("\u2c65", "latin"),  # Latin Extended-C: a with stroke
        ("\u2c81", "greek"),  # Coptic small letter alfa
        ("\u2d00", "georgian"),  # Georgian Supplement: small letter an
        ("\u2d30", "default"),  # Tifinagh letter ya
        ("\u2d80", "ethiopic"),  # Ethiopic Extended: syllable loa
        ("\u3005", "cjk"),  # ideographic iteration mark
        ("\u3031", "kana"),  # vertical kana repeat mark
        ("\u3035", "kana"),  # vertical kana repeat mark, lower half
        ("\u303b", "cjk"),  # vertical ideographic iteration mark
        ("\u31f0", "kana"),  # Katakana Phonetic Extensions: small ku
        ("\ud7b0", "hangul"),  # Hangul Jamo Extended-B
    ],
)
def test_letter_weighs_as_its_script(char, script):
    est = _estimator()
    assert est._get_char_weight(char) == est.weights[script]


def test_no_non_kana_letter_weighs_as_kana():
    """Whole class: every letter that isn't kana stays off the kana weight."""
    est = _estimator()
    wrong = [
        f"U+{cp:04X}"
        for cp in range(0x0080, 0xFFF0)
        if unicodedata.category(chr(cp)).startswith("L")
        # "KANA" covers Katakana and the vertical kana repeat marks.
        and not any(k in unicodedata.name(chr(cp), "") for k in ("HIRAGANA", "KANA"))
        and est._get_char_weight(chr(cp)) == est.weights["kana"]
    ]
    assert wrong == []


def test_ranges_are_sorted_for_bisect():
    est = _estimator()
    assert est.breakpoints == sorted(set(est.breakpoints))


@pytest.mark.parametrize(
    "text, same_length_baseline",
    [
        ("\u2d30\u2d63\u2d53\u2d4d", "azul"),  # Tifinagh "azul" (hello)
        (
            "\u1f04\u03bd\u03b8\u03c1\u03c9\u03c0\u03bf\u03c2",  # polytonic Greek
            "\u03b1\u03bd\u03b8\u03c1\u03c9\u03c0\u03bf\u03c2",  # monotonic Greek
        ),
    ],
)
def test_alphabetic_script_estimate_matches_same_length_baseline(
    text, same_length_baseline
):
    est = _estimator()
    ref_text, ref_dur = "Hello, world.", 1.5
    assert est.estimate_duration(text, ref_text, ref_dur) == pytest.approx(
        est.estimate_duration(same_length_baseline, ref_text, ref_dur)
    )
