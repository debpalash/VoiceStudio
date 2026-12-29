"""Second-pass ASR quality control for dubs (Wave 3.3 / Spec 5).

After a dub is generated, re-recognize the synthetic audio and compare what
the ASR *heard* against what we asked the TTS to *say*. Where the two drift
apart, the line is flagged for the user to verify — turning subtitle timing
and pronunciation from "trusted math" into "measured truth", and doubling as
an automatic dub-quality check.

Design delta from pyvideotrans (whose second pass lets recognized text
*replace* the subtitles wholesale): we keep the GENERATED text authoritative
for content and use the second pass for *measurement* — timing + a drift
score that feeds the incremental re-dub loop, never silently overwriting the
translation.

Pure functions here (no ASR, no I/O) so the scoring is unit-testable; the
pipeline stage that runs the ASR pass lives in the dub router.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


# Scripts written without spaces between words: CJK ideographs, kana, Thai,
# Lao, Myanmar and Khmer. ``\w+`` takes a whole clause of these as one token,
# so a single wrong character would score as total drift; each codepoint is
# a token there instead (a character error rate, as ASR is scored for them).
# Letters and marks only: the punctuation of these scripts (the katakana middle
# dot U+30FB, the ideographic full stop U+3002, the Thai fongman U+0E4F) is
# stripped like any other, and their digits stay word tokens.
_NO_SPACE_SCRIPT = (
    "\u3005-\u3007\u303b"  # ideographic iteration and closing marks, number zero
    "\u3041-\u3096\u3099-\u309f"  # hiragana, its sound and iteration marks
    "\u30a1-\u30fa\u30fc-\u30ff"  # katakana, prolonged sound, iteration marks
    "\u3400-\u4dbf"  # CJK ideographs, extension A
    "\u4e00-\u9fff"  # CJK unified ideographs
    "\uf900-\ufaff"  # CJK compatibility ideographs
    "\uff66-\uff9f"  # halfwidth katakana
    "\U00020000-\U000323af"  # CJK ideographs, extensions B to I, compatibility supplement
    "\u0e01-\u0e3a\u0e40-\u0e4e"  # Thai letters, vowels, tone marks
    "\u0e81-\u0ece\u0edc-\u0edf"  # Lao letters, vowels, tone marks
    "\u1000-\u103f\u1050-\u108f\u109a-\u109d"  # Myanmar letters and marks
    "\u1780-\u17d3\u17d7\u17dc\u17dd"  # Khmer letters and marks
)
_TOKEN_RE = re.compile(rf"[{_NO_SPACE_SCRIPT}]|[^\W{_NO_SPACE_SCRIPT}]+")


def _tokens(text: str) -> list[str]:
    """Lowercase word tokens, punctuation stripped — the unit drift is scored
    in. Script-agnostic: for no-space scripts each codepoint is a token, which
    still gives a sensible edit-distance ratio.

    Canonical-equivalent Unicode spellings (composed vs. decomposed accents)
    must not score as drift, because the underlying words are identical. We
    normalize to NFC before tokenizing: NFC collapses canonical equivalence
    while preserving genuine accent/word differences (e.g. ``naïve`` ≠
    ``naive``, Korean pre-composed vs. conjoining jamo spellings of the same
    syllable) and leaves compatibility characters (ligatures, full-width
    ASCII) for downstream comparison.
    """
    text = (text or "")
    if text:
        text = unicodedata.normalize("NFC", text).lower().strip()
    if not text:
        return []
    words = _TOKEN_RE.findall(text)
    return words or list(text.replace(" ", ""))


def _edit_distance(a: list[str], b: list[str]) -> int:
    """Levenshtein distance between two token lists (iterative, O(len(a)*len(b))
    time, O(len(b)) space)."""
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ta in enumerate(a, 1):
        cur = [i]
        for j, tb in enumerate(b, 1):
            cost = 0 if ta == tb else 1
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost))
        prev = cur
    return prev[-1]


def word_error_rate(reference: str, hypothesis: str) -> float:
    """Normalized token edit distance in [0.0, 1.0+].

    0.0 = the ASR heard exactly the target text. ~1.0 = entirely different.
    Can exceed 1.0 when the hypothesis is much longer than the reference
    (insertions); callers clamp/threshold as needed. An empty reference with a
    non-empty hypothesis scores 1.0 (everything is an insertion)."""
    ref = _tokens(reference)
    hyp = _tokens(hypothesis)
    if not ref and not hyp:
        return 0.0
    if not ref:
        return 1.0
    return _edit_distance(ref, hyp) / len(ref)


@dataclass
class SegmentQC:
    seg_id: str
    target_text: str
    recognized_text: str
    drift: float           # word_error_rate(target, recognized)
    flagged: bool          # drift >= threshold
    new_start: float | None  # measured onset from the dubbed-audio recognition
    new_end: float | None


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _word_spans(text: str) -> list[tuple[str, int, int]]:
    """``(token, start, end)`` for each word token of ``text``."""
    return [(m.group().lower(), m.start(), m.end()) for m in _TOKEN_RE.finditer(text)]


def _expected(count: int, line: tuple[float, float], heard: tuple[float, float]) -> list[bool]:
    """Whether each of a line's words should be in a recognized segment.

    Words are taken to be spread evenly over the line. Where the segment begins
    or ends inside the line, a word that close to the cut may be on either side.
    """
    step = (line[1] - line[0]) / count
    first = heard[0] + step if heard[0] > line[0] else line[0]
    last = heard[1] - step if heard[1] < line[1] else line[1]
    # The tolerance keeps rounding from deciding for a word exactly on the edge.
    return [first - 1e-6 <= line[0] + (k + 0.5) * step <= last + 1e-6 for k in range(count)]


def _share_words(heard: list[str], lines: list[tuple[int, list[str], float, list[bool]]]) -> list[int]:
    """The line each heard word belongs to, from the cheapest word alignment.

    ``lines`` holds ``(line, words, overlap, expected)`` in playing order:
    seconds shared with the recognized segment, and which words it should hold.
    The heard words are aligned to all the lines' words in a row. Leaving out a
    word that was not expected costs nothing: the segments before and after
    this one hold the rest of a line that is cut in two. When two
    alignments cost the same, words go to the line with the longest overlap, so
    extra words are not blamed on a line the segment only touches.
    """
    main = max(lines, key=lambda line: line[2])[0]
    words: list[str] = []
    owner: list[int] = []
    skip: list[int] = []
    # One edit outweighs any number of words given to other lines than ``main``.
    edit = len(heard) + 1
    for line, tokens, _, expected in lines:
        words += tokens
        owner += [line] * len(tokens)
        skip += [edit if here else 0 for here in expected]
    # An extra word between two lines belongs to either one of them.
    extra = [
        main if main in owner[max(0, j - 1):j + 1] else owner[max(0, j - 1)]
        for j in range(len(words) + 1)
    ]
    aside = [int(line != main) for line in owner]
    extra_cost = [edit + int(line != main) for line in extra]

    row = [0]
    for cost in skip:
        row.append(row[-1] + cost)
    # Per heard word and column: 0 = skip a line's word, 1 = pair them, 2 = extra.
    moves: list[bytearray] = []
    for token in heard:
        best = row[0] + extra_cost[0]
        new = [best]
        move = bytearray(len(words) + 1)
        move[0] = 2
        for j, word in enumerate(words):
            best += skip[j]
            pair = row[j] + aside[j] + (0 if word == token else edit)
            if pair <= best:
                best = pair
                move[j + 1] = 1
            added = row[j + 1] + extra_cost[j + 1]
            if added < best:
                best = added
                move[j + 1] = 2
            new.append(best)
        moves.append(move)
        row = new

    shares = [main] * len(heard)
    i, j = len(heard), len(words)
    while i:
        move_here = moves[i - 1][j]
        if move_here == 0:
            j -= 1
            continue
        i -= 1
        if move_here == 1:
            j -= 1
            shares[i] = owner[j]
        else:
            shares[i] = extra[j]
    return shares


def _split_heard(text: str, lines: list[tuple[int, list[str], float, list[bool]]]) -> dict[int, str]:
    """Split the text of one recognized segment between the lines it overlaps."""
    text = unicodedata.normalize("NFC", text)
    spans = _word_spans(text)
    shares = _share_words([token for token, _, _ in spans], lines)
    parts: dict[int, str] = {}
    start = 0
    for i, line in enumerate(shares):
        if i + 1 < len(shares) and shares[i + 1] == line:
            continue
        if i + 1 < len(shares):
            # Closing punctuation stays with the word before it.
            end = spans[i][2]
            while end < spans[i + 1][1] and not text[end].isspace() and unicodedata.category(text[end]) not in {"Ps", "Pi"}:
                end += 1
        else:
            end = len(text)
        parts[line] = text[start:end].strip()
        start = end
    return parts


def _heard_by_line(dub_segments: list[dict], recognized: list[dict]) -> list[list[tuple[dict, str]]]:
    """For each dub line, the recognized segments it overlaps and their words.

    Recognition cuts the audio at its own places, so a segment often holds two
    lines or runs a moment into the next one. Its words are then split between
    those lines; handing all of them to each line would flag a perfect dub.
    """
    spans = [(float(s.get("start", 0.0)), float(s.get("end", 0.0))) for s in dub_segments]
    words = [
        [token for token, _, _ in _word_spans(unicodedata.normalize("NFC", s.get("text") or ""))]
        for s in dub_segments
    ]
    heard: list[list[tuple[dict, str]]] = [[] for _ in dub_segments]
    for r in recognized:
        text = (r.get("text") or "").strip()
        r0, r1 = float(r.get("start", 0.0)), float(r.get("end", 0.0))
        shared = {i: over for i, (s0, s1) in enumerate(spans) if (over := _overlap(s0, s1, r0, r1)) > 0}
        lines = [
            (i, words[i], shared[i], _expected(len(words[i]), spans[i], (r0, r1)))
            for i in sorted(shared, key=lambda i: (spans[i], i))
            if words[i]
        ]
        # Speech over a line without words is not the neighbouring line's.
        if len(shared) > 1 and lines and _TOKEN_RE.search(text) and words[max(shared, key=shared.__getitem__)]:
            parts = _split_heard(text, lines)
        else:
            parts = dict.fromkeys(shared, text)
        for i, part in parts.items():
            heard[i].append((r, part))
    return heard


def score_dub(
    dub_segments: list[dict],
    recognized: list[dict],
    *,
    drift_threshold: float = 0.5,
    seg_ids: list | None = None,
) -> list[SegmentQC]:
    """Match the second-pass recognition to the dub segments and score drift.

    ``dub_segments`` are the segments we generated (each {start, end, text});
    ``recognized`` are the ASR result segments on the dubbed audio (each
    {start, end, text}). Each dub segment is matched to the recognized
    segment(s) it overlaps in time; their text is concatenated as the
    hypothesis and scored against the dub segment's ``text``. The words of a
    recognized segment that overlaps several lines are split between them. The
    recognized span's bounds become the measured start/end (subtitle-timing
    truth).
    """
    results: list[SegmentQC] = []
    heard = _heard_by_line(dub_segments, recognized)
    for i, seg in enumerate(dub_segments):
        sid = str(seg_ids[i]) if (seg_ids and i < len(seg_ids)) else str(seg.get("id", i))
        hits = [r for r, _ in heard[i]]
        hyp = " ".join(part for _, part in heard[i]).strip()
        drift = word_error_rate(seg.get("text", ""), hyp)
        new_start = min((float(r.get("start", 0.0)) for r in hits), default=None)
        new_end = max((float(r.get("end", 0.0)) for r in hits), default=None)
        results.append(SegmentQC(
            seg_id=sid,
            target_text=(seg.get("text") or "").strip(),
            recognized_text=hyp,
            drift=round(drift, 3),
            flagged=drift >= drift_threshold,
            new_start=new_start,
            new_end=new_end,
        ))
    return results
