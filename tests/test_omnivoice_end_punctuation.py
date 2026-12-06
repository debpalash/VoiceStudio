"""OmniVoice's punctuation tables keep CJK marks and curly quotes.

The curly quotes in ``END_PUNCTUATION`` / ``CLOSING_MARKS`` had been flattened
to ASCII quotes, which turned part of the set literal into one triple-quoted
string: every CJK end mark dropped out, so ``add_punctuation`` doubled the
"\u3002" of a Chinese/Japanese reference transcript, and a curly closing quote
started the next chunk.
"""

import pytest


# Resolved at call time: another test may replace these modules in sys.modules.
def _text():
    import omnivoice.utils.text as text

    return text


def add_punctuation(*args, **kwargs):
    return _text().add_punctuation(*args, **kwargs)


def chunk_text_punctuation(*args, **kwargs):
    return _text().chunk_text_punctuation(*args, **kwargs)


def test_end_punctuation_holds_single_marks():
    # A swallowed run of the literal shows up as one long element.
    assert all(len(mark) <= 2 for mark in _text().END_PUNCTUATION)
    for mark in "\uff1b\uff1a\uff0c\u3002\uff01\uff1f\u3001\uff09\u3011\u201c\u201d\u2018\u2019":
        assert mark in _text().END_PUNCTUATION


def test_closing_marks_include_curly_quotes():
    for mark in "\u201d\u2019\uff09]\u300b>\u300d\u3011":
        assert mark in _text().CLOSING_MARKS


@pytest.mark.parametrize(
    "text,expected",
    [
        ("\u4f60\u597d\u3002", "\u4f60\u597d\u3002"),
        ("\u8c22\u8c22\uff01", "\u8c22\u8c22\uff01"),
        ("\u771f\u7684\u5417\uff1f", "\u771f\u7684\u5417\uff1f"),
        ("\u4f60\u597d", "\u4f60\u597d\u3002"),
        ("He said \u201cyes.\u201d", "He said \u201cyes.\u201d"),
        ("Hello", "Hello."),
        ("Hello.", "Hello."),
    ],
)
def test_add_punctuation_keeps_existing_end_mark(text, expected):
    assert add_punctuation(text) == expected


def test_curly_closing_quote_stays_with_its_sentence():
    chunks = chunk_text_punctuation(
        "He said \u201cStop.\u201d Then he left the room quietly.", chunk_len=12
    )
    assert chunks[0].endswith("\u201d")
    assert not any(chunk.startswith("\u201d") for chunk in chunks)


def test_opening_curly_quote_starts_the_next_chunk():
    chunks = chunk_text_punctuation(
        "\u4ed6\u8d70\u4e86\u3002\u201c\u4f60\u597d\uff0c\u201d\u4ed6\u8bf4\u3002", chunk_len=6
    )
    assert chunks[0] == "\u4ed6\u8d70\u4e86\u3002"
    assert chunks[1].startswith("\u201c")
