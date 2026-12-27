"""W3C PLS lexicons for the pronunciation dictionary (services.pronunciation_pls)."""
import importlib

import pytest

LEXICON = """<?xml version="1.0" encoding="UTF-8"?>
<lexicon version="1.0" xmlns="http://www.w3.org/2005/01/pronunciation-lexicon"
         alphabet="ipa" xml:lang="en-US">
  <lexeme><grapheme>tomato</grapheme><phoneme>təˈmeɪtoʊ</phoneme></lexeme>
  <lexeme><grapheme>UN</grapheme><grapheme>U.N.</grapheme><alias>United Nations</alias></lexeme>
  <lexeme><grapheme>GIF</grapheme><phoneme alphabet="x-cmu">JH IH1 F</phoneme></lexeme>
  <lexeme><grapheme>Nevada</grapheme><phoneme alphabet="x-sampa">n@"v{d@</phoneme></lexeme>
  <lexeme>
    <grapheme>read</grapheme>
    <phoneme>ɹiːd</phoneme>
    <phoneme prefer="true">ɹɛd</phoneme>
  </lexeme>
</lexicon>
"""


def _pls():
    return importlib.import_module("services.pronunciation_pls")


def test_a_lexicon_maps_onto_dictionary_types():
    parsed = _pls().parse_pls(LEXICON)
    assert parsed["language"] == "en-US"
    assert parsed["skipped"] == 1  # X-SAMPA has no dictionary type
    assert parsed["entries"] == [
        {"term": "tomato", "replacement": "təˈmeɪtoʊ", "type": "ipa"},
        {"term": "UN", "replacement": "United Nations", "type": "respelling"},
        {"term": "U.N.", "replacement": "United Nations", "type": "respelling"},
        {"term": "GIF", "replacement": "JH IH1 F", "type": "cmu"},
        {"term": "read", "replacement": "ɹɛd", "type": "ipa"},
    ]


def test_export_round_trips():
    entries = _pls().parse_pls(LEXICON)["entries"]
    again = _pls().parse_pls(_pls().to_pls(entries, "en"))
    assert again["entries"] == entries and again["language"] == "en"


def test_escaping_survives_the_round_trip():
    entries = [{"term": "R&D <x>", "replacement": "research \"and\" development", "type": "respelling"}]
    assert _pls().parse_pls(_pls().to_pls(entries, "en"))["entries"] == entries


@pytest.mark.parametrize("text", [
    '<?xml version="1.0"?><!DOCTYPE lexicon [<!ENTITY a "aaaa">]><lexicon/>',
    '<lexicon><lexeme><grapheme>&a;</grapheme></lexeme></lexicon><!ENTITY a "x">',
    "not xml",
    "<speak/>",
    " " * 5000 + '<!DOCTYPE lexicon><lexicon/>',  # a declaration past any leading-window check
])
def test_unsafe_or_foreign_documents_are_refused(text):
    with pytest.raises(_pls().PlsError):
        _pls().parse_pls(text)


def test_preference_spans_aliases_and_phonemes():
    """PLS applies ``prefer`` across <alias> and <phoneme> together."""
    lexicon = """<lexicon version="1.0" xmlns="http://www.w3.org/2005/01/pronunciation-lexicon"
             alphabet="ipa" xml:lang="en">
      <lexeme><grapheme>lead</grapheme><alias>led</alias><phoneme prefer="true">liːd</phoneme></lexeme>
      <lexeme><grapheme>wind</grapheme><phoneme>wɪnd</phoneme><alias>wined</alias></lexeme>
      <lexeme><grapheme>tear</grapheme><phoneme alphabet="x-sampa" prefer="true">t{r</phoneme><alias>tare</alias></lexeme>
    </lexicon>"""
    assert _pls().parse_pls(lexicon)["entries"] == [
        {"term": "lead", "replacement": "liːd", "type": "ipa"},
        {"term": "wind", "replacement": "wɪnd", "type": "ipa"},
        # An unusable preferred reading falls back to the first usable one.
        {"term": "tear", "replacement": "tare", "type": "respelling"},
    ]


def test_a_rejected_phoneme_string_yields_to_the_next_reading():
    lexicon = """<lexicon version="1.0" xmlns="http://www.w3.org/2005/01/pronunciation-lexicon"
             alphabet="ipa" xml:lang="en">
      <lexeme><grapheme>GIF</grapheme><phoneme alphabet="x-cmu">NOT_A_CMU_PHONE</phoneme><alias>jiff</alias></lexeme>
      <lexeme><grapheme>SQL</grapheme><phoneme alphabet="x-cmu" prefer="true">S-K-L</phoneme><alias>sequel</alias></lexeme>
      <lexeme><grapheme>bad</grapheme><phoneme>[bad]</phoneme></lexeme>
    </lexicon>"""
    parsed = _pls().parse_pls(lexicon)
    assert parsed["entries"] == [
        {"term": "GIF", "replacement": "jiff", "type": "respelling"},
        {"term": "SQL", "replacement": "sequel", "type": "respelling"},
    ]
    assert parsed["skipped"] == 1


def test_a_deletion_override_survives_the_round_trip():
    """An empty replacement removes the word; PLS carries it as an empty alias."""
    entries = [{"term": "um", "replacement": "", "type": "respelling"}]
    assert _pls().parse_pls(_pls().to_pls(entries, "en"))["entries"] == entries


def test_a_respelling_keeps_its_line_breaks_through_the_round_trip():
    entries = [{"term": "poem", "replacement": "first\n\nsecond", "type": "respelling"}]
    assert _pls().parse_pls(_pls().to_pls(entries, "en"))["entries"] == entries
    indented = _pls().parse_pls(
        '<lexicon xmlns="http://www.w3.org/2005/01/pronunciation-lexicon" xml:lang="en">'
        "<lexeme><grapheme>UN</grapheme><alias>\n    United Nations\n  </alias></lexeme>"
        "<lexeme><grapheme>um</grapheme><alias>  \n </alias></lexeme></lexicon>"
    )
    assert [e["replacement"] for e in indented["entries"]] == ["United Nations", ""]


def test_export_refuses_characters_xml_cannot_hold():
    with pytest.raises(_pls().PlsError, match="JSON"):
        _pls().to_pls([{"term": "beep", "replacement": "be\x01ep", "type": "respelling"}], "en")
    ok = [{"term": "café ☕ 𝄞", "replacement": "ka\tfay", "type": "respelling"}]
    assert _pls().parse_pls(_pls().to_pls(ok, "en"))["entries"] == ok


@pytest.mark.parametrize(
    ("first_preferred", "second_preferred", "expected"),
    [
        ("true", "false", "led"),
        ("false", "true", "leed"),
        ("true", "true", "led"),
        ("false", "false", "led"),
    ],
)
def test_preference_spans_repeated_lexemes(first_preferred, second_preferred, expected):
    from services.pronunciation import apply_pronunciation

    lexicon = (
        f'<lexicon xmlns="{_pls().PLS_NS}" alphabet="ipa" xml:lang="en">'
        f'<lexeme><grapheme>lead</grapheme><alias prefer="{first_preferred}">led</alias></lexeme>'
        f'<lexeme><grapheme>lead</grapheme><alias prefer="{second_preferred}">leed</alias></lexeme>'
        '</lexicon>'
    )
    parsed = _pls().parse_pls(lexicon)
    rows = [{**entry, "enabled": True, "language": "en"} for entry in parsed["entries"]]
    assert apply_pronunciation("lead", rows, language="en") == expected
    assert parsed["entries"] == [{"term": "lead", "replacement": expected, "type": "respelling"}]


def test_repeated_graphemes_keep_independent_neighbor_contexts():
    lexicon = (
        f'<lexicon xmlns="{_pls().PLS_NS}" xmlns:vs="{_pls().VS_PLS_NS}" '
        'alphabet="ipa" xml:lang="en">'
        '<lexeme><grapheme>lead</grapheme><alias>default</alias></lexeme>'
        '<lexeme vs:followed-by="pipe"><grapheme>lead</grapheme>'
        '<alias prefer="true">led</alias></lexeme>'
        '<lexeme vs:followed-by="pipe"><grapheme>lead</grapheme>'
        '<alias>unpreferred</alias></lexeme>'
        '<lexeme vs:followed-by="team"><grapheme>lead</grapheme>'
        '<alias>leed</alias></lexeme>'
        '</lexicon>'
    )
    assert _pls().parse_pls(lexicon)["entries"] == [
        {"term": "lead", "replacement": "default", "type": "respelling"},
        {"term": "lead", "replacement": "led", "type": "respelling", "followed_by": "pipe"},
        {"term": "lead", "replacement": "leed", "type": "respelling", "followed_by": "team"},
    ]


def _spoken(lexemes: str, text: str) -> str:
    from services.pronunciation import apply_pronunciation

    parsed = _pls().parse_pls(
        f'<lexicon xmlns="{_pls().PLS_NS}" xmlns:vs="{_pls().VS_PLS_NS}" alphabet="ipa" '
        f'xml:lang="en">{lexemes}</lexicon>')
    rows = [{**entry, "enabled": True, "language": "en"} for entry in parsed["entries"]]
    return apply_pronunciation(text, rows, language="en")


@pytest.mark.parametrize(("lexemes", "text", "expected"), [
    # The matcher ignores capitals in the word and in its neighbors.
    ('<lexeme><grapheme>Lead</grapheme><alias prefer="true">led</alias></lexeme>'
     '<lexeme><grapheme>lead</grapheme><alias>leed</alias></lexeme>', "lead", "led"),
    ('<lexeme vs:followed-by="PIPE"><grapheme>lead</grapheme><alias prefer="true">led</alias></lexeme>'
     '<lexeme vs:followed-by="pipe"><grapheme>lead</grapheme><alias>leed</alias></lexeme>',
     "lead pipe", "led pipe"),
    # The winner keeps its own place among rules that overlap.
    ('<lexeme vs:followed-by="pipe"><grapheme>lead</grapheme><alias>old</alias></lexeme>'
     '<lexeme vs:followed-by="pipe, paint"><grapheme>lead</grapheme><alias>leed</alias></lexeme>'
     '<lexeme vs:followed-by="pipe"><grapheme>lead</grapheme><alias prefer="true">led</alias></lexeme>',
     "lead pipe", "led pipe"),
    # The same neighbors in another order are the same rule.
    ('<lexeme vs:followed-by="pipe, paint"><grapheme>lead</grapheme><alias prefer="true">led</alias></lexeme>'
     '<lexeme vs:followed-by="paint, Pipe"><grapheme>lead</grapheme><alias>leed</alias></lexeme>',
     "lead pipe", "led pipe"),
    # Without a preference the first one counts, whatever its capitals.
    ('<lexeme><grapheme>Lead</grapheme><alias>led</alias></lexeme>'
     '<lexeme><grapheme>lead</grapheme><alias>leed</alias></lexeme>', "lead", "led"),
])
def test_the_right_reading_is_the_one_spoken(lexemes, text, expected):
    assert _spoken(lexemes, text) == expected


def _saved_dictionary() -> list[dict]:
    return [
        {"term": "gif", "replacement": "JH IH1 F", "type": "cmu"},
        {"term": "gif", "replacement": "jiff", "type": "respelling"},
        {"term": "GIF", "replacement": "gee eye eff", "type": "respelling"},
        {"term": "lead", "replacement": "led", "type": "respelling", "followed_by": "pipe"},
        {"term": "lead", "replacement": "leed", "type": "respelling", "followed_by": "pipe"},
        {"term": "R&D", "replacement": "", "type": "respelling"},
    ]


def test_an_exported_dictionary_comes_back_whole():
    exported = _pls().to_pls(_saved_dictionary(), "en")
    assert _pls().parse_pls(exported)["entries"] == _saved_dictionary()
    # A preference someone adds to the exported file by hand still counts.
    edited = exported.replace("<alias>jiff", '<alias prefer="true">jiff')
    assert [e["replacement"] for e in _pls().parse_pls(edited)["entries"]] == ["jiff", "led", "leed", ""]


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_an_older_export_comes_back_whole(newline):
    """A file as earlier releases wrote it, with spacing the parser tidies."""
    older = newline.join([
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<lexicon version="1.0" xmlns="{_pls().PLS_NS}" xmlns:vs="{_pls().VS_PLS_NS}"'
        ' alphabet="ipa" xml:lang="en">',
        '  <lexeme><grapheme>gif</grapheme><phoneme alphabet="x-cmu">JH  IH1 F</phoneme></lexeme>',
        "  <lexeme vs:followed-by='\"pipe\"'><grapheme>R&amp;D</grapheme><alias></alias></lexeme>",
        '  <lexeme vs:followed-by="pipe"><grapheme>lead</grapheme><alias>led</alias></lexeme>',
        '  <lexeme vs:followed-by="pipe"><grapheme>lead</grapheme><alias>leed</alias></lexeme>',
        "</lexicon>",
    ]) + newline
    readings = [entry["replacement"] for entry in _pls().parse_pls(older)["entries"]]
    assert readings == ["JH IH1 F", "", "led", "leed"]


def test_one_long_reading_shared_by_many_words_stays_small():
    import tracemalloc

    words = "".join(f"<grapheme>word{i}</grapheme>" for i in range(500))
    lexicon = f'<lexicon xmlns="{_pls().PLS_NS}" xml:lang="en"><lexeme>{words}<alias>{"a" * 500_000}</alias></lexeme></lexicon>'
    tracemalloc.start()
    try:
        assert len(_pls().parse_pls(lexicon)["entries"]) == 500
        assert tracemalloc.get_traced_memory()[1] < 30_000_000
    finally:
        tracemalloc.stop()


def test_another_apps_lexicon_keeps_one_reading_of_each_kind():
    lexemes = "".join(
        f"<lexeme><grapheme>gif</grapheme>{body}</lexeme>" for body in (
            '<phoneme alphabet="x-cmu">JH IH1 F</phoneme>', "<alias>jiff</alias>", "<alias>later</alias>"))
    parsed = _pls().parse_pls(f'<lexicon xmlns="{_pls().PLS_NS}" xml:lang="en">{lexemes}</lexicon>')
    assert [e["replacement"] for e in parsed["entries"]] == ["JH IH1 F", "jiff"]


def test_words_are_grouped_exactly_as_the_matcher_compares_them():
    import re

    key = _pls()._matcher_key
    letters = [c for c in map(chr, range(0x110000)) if c.lower() != c or c.upper() != c]
    assert len(letters) > 2000
    everything, by_key = "".join(letters), {}
    for letter in letters:
        by_key.setdefault(key(letter), []).append(letter)
    for letter in letters:
        assert re.findall(re.escape(letter), everything, re.IGNORECASE) == by_key[key(letter)], letter
