"""Wave 1.4 — sentence chunker golden-parity suite.

Drives all 61 scenarios from Patter's parity corpus (MIT) — copied verbatim
to tests/fixtures/sentence_chunker_scenarios.json — through our port. Cases
carrying ``current_behavior`` are accepted as documented xfails (matching
upstream's runner semantics): the port must reproduce upstream behavior
exactly, including its documented quirks.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from services.sentence_chunker import SentenceChunker

_SCENARIOS = json.loads(
    (Path(__file__).parent / "fixtures" / "sentence_chunker_scenarios.json")
    .read_text(encoding="utf-8")
)


def _run_case(tokens: list[str]) -> list[str]:
    chunker = SentenceChunker()
    emitted: list[str] = []
    for token in tokens:
        emitted.extend(chunker.push(token))
    emitted.extend(chunker.flush())
    return emitted


@pytest.mark.parametrize(
    "case", _SCENARIOS["cases"], ids=[c["name"] for c in _SCENARIOS["cases"]]
)
def test_golden_parity(case):
    got = _run_case(case["tokens"])
    expected = case["expected_sentences"]
    current = case.get("current_behavior")
    if got == expected:
        return
    if current is not None and got == current:
        # Upstream documents this divergence (quirk or known regression);
        # parity with upstream's ACTUAL behavior is the port contract.
        return
    raise AssertionError(
        f"{case['name']}: got {got!r}\n expected {expected!r}"
        + (f"\n or documented current {current!r}" if current is not None else "")
    )


# ── OmniVoice integration shape (how /ws/tts drives it) ────────────────────

def test_whole_request_text_splits_to_sentences():
    chunker = SentenceChunker()
    out = chunker.push("First thing here today. Second thing follows it. Third!")
    out.extend(chunker.flush())
    assert out == ["First thing here today.", "Second thing follows it.", "Third!"]


def test_single_sentence_request_stays_whole():
    chunker = SentenceChunker()
    out = chunker.push("Just the one sentence without much else going on.")
    out.extend(chunker.flush())
    assert out == ["Just the one sentence without much else going on."]


def test_italian_language_disables_aggressive_flush():
    chunker = SentenceChunker(language="it", aggressive_first_flush=True)
    assert chunker._aggressive_first_flush is False


def test_short_flush_ends_the_first_flush_window():
    """#2628: after a short reply flushes, a later comma must not clause-flush."""
    chunker = SentenceChunker(aggressive_first_flush=True)
    assert chunker.push("Yes.") == ["Yes."]
    assert chunker._is_first_flush is False
    clause = "However, the remaining answer keeps going for quite a while, and then"
    assert chunker.push(clause) == []
    assert chunker.flush() == [clause]


@pytest.mark.parametrize("text", ["Ready 2!", "Ready 2?", "Ready 2。", "नमस्ते।", "مرحبا؟", "ሰላም።", "Ready 2؟"])
def test_short_unambiguous_sentences_emit_before_stream_finishes(text):
    chunker = SentenceChunker()
    assert chunker.push(text[:-1]) == []
    assert chunker.push(text[-1]) == [text]
    assert chunker.flush() == []


@pytest.mark.parametrize("text", ["Value 2.", "U.S.", "Dr."])
def test_short_ambiguous_periods_keep_waiting_for_continuation(text):
    chunker = SentenceChunker()
    assert chunker.push(text) == []
    assert chunker.flush() == [text]


@pytest.mark.parametrize('tokens', [['２．', '５'], ['Value ２．', '５']])
def test_short_full_width_decimals_wait_for_fractional_digits(tokens):
    from services.sentence_chunker import SentenceChunker

    chunker = SentenceChunker()
    for token in tokens:
        assert chunker.push(token) == []
    assert chunker.flush() == [''.join(tokens)]


@pytest.mark.parametrize("language", ["en", "ar"])
@pytest.mark.parametrize("aggressive_first_flush", [False, True])
@pytest.mark.parametrize("tokens", [["نعم؛", " ثم"], ["نعم", "؛ ", "ثم"]])
def test_short_arabic_semicolon_keeps_continuing_clause_buffered(
    language: str, aggressive_first_flush: bool, tokens: list[str]
) -> None:
    chunker = SentenceChunker(
        language=language, aggressive_first_flush=aggressive_first_flush
    )
    for token in tokens:
        assert chunker.push(token) == []
    assert chunker.push(" نتابع؟") == ["نعم؛ ثم نتابع؟"]
    assert chunker.flush() == []


@pytest.mark.parametrize("terminator", list("।॥؟۔؏։፧።។៕။༎༏"))
def test_short_non_latin_endings_still_flush_immediately(terminator: str) -> None:
    chunker = SentenceChunker()
    assert chunker.push("Ready 2") == []
    assert chunker.push(terminator) == ["Ready 2" + terminator]
    assert chunker.flush() == []


@pytest.mark.parametrize("text", [
    "Please open the report.pdf file in your folder and read it.",
    "We just released version 1.2.3 of the desktop app today.",
    "The settings are stored in the .env file next to the app.",
])
@pytest.mark.parametrize("size", [1, 7, 1000])
def test_period_inside_a_name_is_not_a_sentence_end(text, size):
    """The text used to come back as "... the report." and "pdf file ..."."""
    assert _run_case([text[i:i + size] for i in range(0, len(text), size)]) == [text]


def test_name_near_the_start_stays_whole_when_the_text_arrives_together():
    """Token by token, "Learn more at www." still flushes at its period: a short
    buffer is spoken at once so that replies like "Yes." start without a wait."""
    text = "Learn more at www.voicestudio.sh or ask in the forum."
    assert _run_case([text]) == [text]


@pytest.mark.parametrize("first, second", [
    ("What are you doing here?!", "Please leave now."),
    ("He said \u2018Go home now, my friend.\u2019", "Then he left the room."),
    ("Er sagte \u201eGeh nach Hause, mein Freund.\u201c", "Dann ging er weg."),
    ("Il a dit \u00ab\u00a0Rentre chez toi.\u00bb", "Puis il est parti."),
    ("(I was there with all of them.)", "Then we left the house."),
    ("She asked, \"Are you coming home?!\"", "Nobody answered her."),
])
@pytest.mark.parametrize("size", [1, 7, 1000])
def test_closing_marks_stay_with_their_sentence(first, second, size):
    text = f"{first} {second}"
    assert _run_case([text[i:i + size] for i in range(0, len(text), size)]) == [first, second]


def test_opening_quote_starts_the_next_sentence():
    first, second = "The whole room was silent.", "\u201cGo home now,\u201d he said."
    assert _run_case([f"{first} {second}"]) == [first, second]


def test_missing_space_before_a_capital_still_splits():
    assert _run_case(["We are finished here.Please leave now."]) == [
        "We are finished here.", "Please leave now."]


def test_space_at_the_end_of_a_token_is_kept_between_words():
    """The rest after an emitted sentence lost it: "Nobodyanswered her."."""
    tokens = ["The whole room was silent. ", "Nobody ", "answered ", "her."]
    assert _run_case(tokens) == ["The whole room was silent.", "Nobody answered her."]
    tokens = ["The whole room was silent. Nobody ", "answered her."]
    assert _run_case(tokens) == ["The whole room was silent.", "Nobody answered her."]


def test_an_arabic_title_does_not_end_a_sentence():
    doctor = "\u0642\u0627\u0644 \u0623.\u062f. \u0623\u062d\u0645\u062f \u0646\u0639\u0645 \u0644\u0644\u062c\u0645\u064a\u0639 \u0647\u0646\u0627."
    after = "\u062b\u0645 \u063a\u0627\u062f\u0631 \u0627\u0644\u0645\u0643\u0627\u0646 \u0645\u0633\u0631\u0639\u0627."
    assert _run_case([f"{doctor} {after}"]) == [doctor, after]


@pytest.mark.parametrize("tokens", [["\u0642\u0627\u0644 ", "\u062f.", " \u0623\u062d\u0645\u062f \u0646\u0639\u0645."], ["\u062f.", " \u0623\u062d\u0645\u062f \u0646\u0639\u0645."]])
def test_a_streamed_arabic_title_waits_for_its_name(tokens):
    chunker = SentenceChunker()
    for token in tokens:
        assert chunker.push(token) == []
    assert chunker.flush() == ["".join(tokens)]


def test_an_arabic_word_ending_in_a_marked_letter_ends_its_sentence():
    from services.sentence_chunker import _split_sentences

    for thanks in ("\u0634\u0643\u0631\u064b\u0627.", "\u0634\u0643\u0631\u0627\u064b."):  # the mark before the last letter, and after it
        text = f"{thanks} \u0625\u0644\u0649 \u0627\u0644\u0644\u0642\u0627\u0621."
        assert [s for s, _, _ in _split_sentences(text, min_sentence_len=1)] == [thanks, "\u0625\u0644\u0649 \u0627\u0644\u0644\u0642\u0627\u0621."]
        chunker = SentenceChunker()
        assert chunker.push(thanks) == [thanks]


@pytest.mark.parametrize("sentence", [
    "\u201c\u062f. \u0623\u062d\u0645\u062f \u0633\u064a\u0635\u0644 \u0642\u0631\u064a\u0628\u0627\u064b.\u201d",  # a title after a curly quote
    "\u0627\u0644\u0633\u0639\u0631 \u0663.\u0665 \u0648\u0627\u0644\u0625\u0635\u062f\u0627\u0631 \u0661.\u0662.\u0663 \u062c\u062f\u064a\u062f.",  # a decimal and a version in Arabic digits
])
def test_an_arabic_sentence_is_not_cut_at_a_title_or_a_number(sentence):
    from services.sentence_chunker import _split_sentences

    text = f"{sentence} \u0646\u0639\u0645 \u0644\u0644\u062c\u0645\u064a\u0639."
    assert [s for s, _, _ in _split_sentences(text, min_sentence_len=1)] == [sentence, "\u0646\u0639\u0645 \u0644\u0644\u062c\u0645\u064a\u0639."]
