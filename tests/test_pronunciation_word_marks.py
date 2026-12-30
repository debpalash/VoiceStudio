"""A dictionary key never matches inside a word written with combining marks.

``\\w`` leaves out vowel signs and decomposed accents, so ``\\b`` saw a word edge
in the middle of ``कीमत`` and the keys ``की`` and ``मत`` respelled half of it.
"""
from __future__ import annotations

import time

import pytest

SR = 24000


def _row(term, replacement, **extra):
    return {"term": term, "replacement": replacement, "type": "respelling",
            "language": "*", "enabled": 1, **extra}


CASES = [
    ("कीमत बढ़ी, राम की बात", {"की": "X"}, "कीमत बढ़ी, राम X बात"),
    ("कीमत मत पूछो", {"मत": "X"}, "कीमत X पूछो"),
    ("हिंदी में", {"हिं": "X"}, "हिंदी में"),
    ("বাংলা বা", {"বা": "X"}, "বাংলা X"),
    ("தமிழ் தமி", {"தமி": "X"}, "தமிழ் X"),
    ("cafe\u0301 cafe", {"cafe": "X"}, "cafe\u0301 X"),
    ("cafe\u0301s cafe\u0301", {"cafe\u0301": "X"}, "cafe\u0301s X"),
    # A longer key that is a whole word still wins, and a shorter one gets its turn.
    ("की कीमत", {"की": "X", "कीमत": "Y"}, "X Y"),
    ("मत!", {"मत!": "Y", "मत": "X"}, "Y"),
    ("मतदान", {"मतदा": "Y", "मत": "X"}, "मतदान"),
    # IGNORECASE equates the iota subscript with a plain iota.
    ("α\u0345 ι", {"ι": "X"}, "α\u0345 X"),
    # Emoji selectors and keycaps are not letters.
    ("\u2764\ufe0fcat \u2764\ufe0f cat", {"cat": "X"}, "\u2764\ufe0fX \u2764\ufe0f X"),
    ("1\ufe0f\u20e3cat", {"cat": "X"}, "1\ufe0f\u20e3X"),
]


@pytest.mark.parametrize(("text", "lexicon", "expected"), CASES)
def test_a_key_does_not_match_inside_a_word_with_marks(text, lexicon, expected):
    from services.pronunciation import apply_lexicon, apply_pronunciation

    rows = [_row(term, spoken) for term, spoken in lexicon.items()]
    assert apply_lexicon(text, lexicon) == expected
    assert apply_pronunciation(text, rows, "hi") == expected
    # One entry with a context moves every row to the contextual matcher.
    rows.append(_row("zz", "q", preceded_by="yy"))
    assert apply_pronunciation(text, rows, "hi") == expected


def test_a_shorter_term_tried_after_a_failed_context_keeps_its_word_edges():
    from services.pronunciation import apply_pronunciation

    rows = [_row("मत दो", "Y", preceded_by="कभी"), _row("मत द", "Z"), _row("मत", "X")]
    assert apply_pronunciation("मत दो", rows, "hi") == "X दो"
    assert apply_pronunciation("कभी मत दो", rows, "hi") == "कभी Y"
    rows = [_row("cat's", "Y", preceded_by="my"), _row("ca", "Z")]
    assert apply_pronunciation("cat's", rows, "en") == "cat's"


@pytest.mark.parametrize(("text", "lexicon", "expected"), [
    ("cat category", {"cat": "X"}, "X category"),
    ("Dr. Who", {"Dr.": "Doctor"}, "Doctor Who"),
    ("C++, C#", {"C++": "see plus plus", "C#": "see sharp"}, "see plus plus, see sharp"),
    ("snake_case snake", {"snake": "X"}, "snake_case X"),
    # Scripts written without spaces keep matching inside a sentence.
    ("東京に行きます", {"東京": "X"}, "Xに行きます"),
    ("ฉันไปที่นี่", {"ที่": "X"}, "ฉันไปXนี่"),
    # Arabic and Hebrew vowel points are optional spelling of the same word.
    ("كتابُ جديد", {"كتاب": "X"}, "Xُ جديد"),
    ("می\u200cخواهم", {"می\u200cخواهم": "X"}, "X"),
])
def test_other_boundaries_are_unchanged(text, lexicon, expected):
    from services.pronunciation import apply_lexicon

    assert apply_lexicon(text, lexicon) == expected


def test_long_runs_of_marks_stay_fast():
    from services.pronunciation import apply_lexicon, lexicon_cut_word

    text = "क" + "ी" * 200_000 + " मत" * 50_000
    started = time.monotonic()
    out = apply_lexicon(text, {"मत": "X", "की": "Y"})
    lexicon_cut_word(text, {"मत": "X"})
    assert out.count("X") == 50_000 and "Y" not in out
    assert time.monotonic() - started < 5.0


def test_a_match_on_the_iota_subscript_is_seen_by_the_cache_key():
    from services.pronunciation import apply_lexicon, lexicon_cut_word

    assert apply_lexicon("α\u0345", {"αι": "X"}) == "X"
    assert lexicon_cut_word("α\u0345", {"αι": "X"})
    assert not lexicon_cut_word("αι", {"αι": "X"})
    # The released matcher respelled the end of this word.
    assert apply_lexicon("α\u0345δες", {"ιδες": "X"}) == "α\u0345δες"
    assert lexicon_cut_word("α\u0345δες", {"ιδες": "X"})


def test_only_wrongly_respelled_audio_is_rekeyed(tmp_path, monkeypatch):
    from api.routers import audiobook as router
    from services import pronunciation
    from services.audiobook import Chapter, Span

    lexicon = {"मत": "X", "cat": "Y"}
    plain = Span(voice_id=None, text="यह मत पूछो, हिंदी में cat.", pause_ms_after=0)
    cut = Span(voice_id=None, text="कीमत बढ़ी।", pause_ms_after=0)
    resolve = lambda vid: {"ref_audio": None, "ref_text": None, "instruct": None, "seed": None}  # noqa: E731

    def keys(*spans):
        spans, wav_path, *_rest, cache = router._chapter_cache_inputs(
            Chapter(title="C", spans=list(spans)), SR, "eng", resolve, str(tmp_path), lexicon)
        return wav_path, [cache._path(span) for span in spans]

    current = keys(plain), keys(plain, cut)
    # The released derivation: nothing knew about cut words.
    monkeypatch.setattr(pronunciation, "lexicon_cut_word", lambda text, lexicon: False)
    released = keys(plain), keys(plain, cut)

    assert current[0] == released[0]  # an unaffected chapter keeps its cache
    (chapter, (plain_seg, cut_seg)) = current[1]
    (old_chapter, (old_plain_seg, old_cut_seg)) = released[1]
    assert plain_seg == old_plain_seg
    assert cut_seg != old_cut_seg
    assert chapter != old_chapter
