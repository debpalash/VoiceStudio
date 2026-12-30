"""User word replacements for transcripts (#4751).

A deterministic find-and-replace list that corrects names and terms every
speech recognizer gets wrong ("Olaf Haas" -> "Olaf Hars"). It needs no model
and no network, so it works with every ASR engine, offline dictation included.

Applied to the final text of hotkey/live dictation, the Transcribe page (text
and segments), and voice-clone reference transcripts saved on a profile. Not
applied to the public OpenAI-compatible or platform-stream APIs, whose callers
expect the recognizer's own output.

Matching rules:

  * case-insensitive; the replacement is typed exactly as entered;
  * whole words in spaced scripts, so "Haas" does not touch "Haase". Scripts
    written without spaces (Chinese, Japanese, Thai, ...) match anywhere;
  * a space in a phrase matches any run of whitespace;
  * one pass, longest phrase first: a replacement's output is never replaced
    again, so the result does not depend on the list order and applying the
    list never chains.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from typing import Iterable

logger = logging.getLogger("omnivoice.word_replacements")

PREF_KEY = "asr.word_replacements"
MAX_ENTRIES = 500
MAX_CHARS = 200

# Scripts written without spaces between words: a word boundary there would
# stop a phrase from ever matching inside a sentence.
_UNSPACED_SCRIPTS = (
    "CJK", "HIRAGANA", "KATAKANA", "COMBINING KATAKANA", "THAI", "LAO",
    "KHMER", "MYANMAR", "TIBETAN", "IDEOGRAPHIC", "HALFWIDTH KATAKANA",
    "BOPOMOFO",
)

# Combining marks that are not letter-like parts of a word (emoji variation
# selectors, keycap / enclosing symbols).
_NON_WORD_MARKS = ("VARIATION SELECTOR", "COMBINING ENCLOSING")


def _is_word_mark(ch: str) -> bool:
    if not unicodedata.category(ch).startswith("M"):
        return False
    return not unicodedata.name(ch, "").startswith(_NON_WORD_MARKS)


def _needs_boundary(ch: str) -> bool:
    if not (ch.isalnum() or ch == "_" or _is_word_mark(ch)):
        return False
    name = unicodedata.name(ch, "")
    return not name.startswith(_UNSPACED_SCRIPTS)


def normalize_entries(raw: object) -> list[dict[str, str]]:
    """Clean a stored or submitted list: trimmed, non-empty ``from``, no
    duplicate ``from`` (case-insensitive; the last one wins), bounded."""
    if not isinstance(raw, list):
        return []
    by_key: dict[str, dict[str, str]] = {}
    candidates: dict[tuple[int, str], list[str]] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        src = item.get("from")
        dst = item.get("to", "")
        if not isinstance(src, str) or not isinstance(dst, str):
            continue
        src = " ".join(src.split())[:MAX_CHARS]
        dst = dst.strip()[:MAX_CHARS]
        if not src:
            continue
        # Casefold only narrows the search. The actual matcher decides
        # equivalence, since a fold can expand one character into several.
        folded = src.replace("İ", "i").replace("ı", "i").casefold()
        bucket = candidates.setdefault((len(src), folded), [])
        for key in bucket:
            if re.fullmatch(re.escape(key), src, re.IGNORECASE):
                break
        else:
            key = src
            bucket.append(key)
        by_key.pop(key, None)  # re-insert so the last one keeps its place
        by_key[key] = {"from": src, "to": dst}
    return list(by_key.values())[:MAX_ENTRIES]


def compile_replacements(entries: Iterable[dict[str, str]], text: str = ""):
    """One alternation over every phrase, longest first, or ``None``."""
    entries = list(entries)
    if not entries:
        return None
    # Include word-like combining marks from the input and rules in the
    # boundary checks so the alternation can still try shorter rules when the
    # longest one fails.
    sample = set(text)
    for entry in entries:
        sample.update(entry["from"])
    marks = sorted(ch for ch in sample if _is_word_mark(ch))
    word_class = r"[\w" + re.escape("".join(marks)) + "]"
    targets = []
    parts: list[str] = []
    for entry in sorted(entries, key=lambda e: len(e["from"]), reverse=True):
        src = entry["from"]
        targets.append(entry["to"])
        body = r"\s+".join(re.escape(word) for word in src.split())
        if _needs_boundary(src[0]):
            body = f"(?<!{word_class})" + body
        if _needs_boundary(src[-1]):
            body = body + f"(?!{word_class})"
        parts.append(f"({body})")
    pattern = re.compile("|".join(parts), re.IGNORECASE)
    return pattern, targets


def apply_replacements(text: str, entries: Iterable[dict[str, str]]) -> str:
    """``text`` with every listed phrase replaced (see the module rules)."""
    return replace_segments([text], list(entries))[0]


def replace_segments(texts: list[str], entries: list[dict[str, str]]) -> list[str]:
    """Match across cues and distribute just the changed words over their original slots."""
    from bisect import bisect_right
    from itertools import accumulate

    if not texts or not entries:
        return texts
    starts = list(accumulate((len(t) + 1 for t in texts), initial=0))
    text = "\n".join(texts)

    pattern, targets = compile_replacements(entries, text)
    chunks = [[] for _ in texts]
    offsets = starts[:-1]
    pos = 0
    deleted = set()
    inserted = set()
    for match in pattern.finditer(text):
        replacement = targets[match.lastindex - 1]
        start, end = match.span()
        if not replacement:
            # Only remove redundant space immediately adjacent to a deletion.
            if start == 0 or text[start - 1] in " \t\n":
                while end < len(text) and text[end] in " \t":
                    end += 1
            if end == len(text) or text[end] in ",.;:!?\n":
                while start > pos and text[start - 1] in " \t":
                    start -= 1
        first = bisect_right(starts, start) - 1
        last = bisect_right(starts, end - 1) - 1
        for i in range(first, last + 1):
            if replacement:
                inserted.add(i)
            else:
                deleted.add(i)
            left = max(start, starts[i])
            right = min(end, starts[i] + len(texts[i]))
            chunks[i].append(text[offsets[i]:left])
            if i == last:
                chunks[i].append(replacement)
            else:
                count = len(text[left:right].split())
                words = replacement.split(maxsplit=count)
                chunks[i].append(" ".join(words[:count]))
                replacement = words[count] if len(words) > count else ""
            offsets[i] = right
        pos = end
    result = [
        "".join(parts) + text[offsets[i]:starts[i] + len(texts[i])]
        for i, parts in enumerate(chunks)
    ]
    for i in deleted - inserted:
        if not result[i].strip(" \t.,;:!?…"):
            result[i] = ""
    return result


def get_entries() -> list[dict[str, str]]:
    from core import prefs

    return normalize_entries(prefs.get(PREF_KEY, []))


def transcript_entries() -> list[dict[str, str]]:
    try:
        return get_entries()
    except Exception:  # noqa: BLE001 — settings failures must not cost a transcript
        logger.warning("word replacements unavailable", exc_info=True)
        return []


def set_entries(raw: object) -> list[dict[str, str]]:
    from core import prefs

    entries = normalize_entries(raw)
    prefs.set_(PREF_KEY, entries)
    return entries


def apply_saved(text: str) -> str:
    """Apply the user's saved list; never raises."""
    if not text:
        return text
    try:
        return apply_replacements(text, get_entries())
    except Exception:  # noqa: BLE001
        logger.warning("word replacements failed; keeping the transcript", exc_info=True)
        return text
