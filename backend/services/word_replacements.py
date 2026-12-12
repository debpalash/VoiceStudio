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
    "CJK", "HIRAGANA", "KATAKANA", "THAI", "LAO", "KHMER", "MYANMAR",
    "TIBETAN", "IDEOGRAPHIC", "HALFWIDTH KATAKANA", "BOPOMOFO",
)


def _needs_boundary(ch: str) -> bool:
    if not (ch.isalnum() or ch == "_"):
        return False
    name = unicodedata.name(ch, "")
    return not name.startswith(_UNSPACED_SCRIPTS)


def normalize_entries(raw: object) -> list[dict[str, str]]:
    """Clean a stored or submitted list: trimmed, non-empty ``from``, no
    duplicate ``from`` (case-insensitive; the last one wins), bounded."""
    if not isinstance(raw, list):
        return []
    by_key: dict[str, dict[str, str]] = {}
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
        # Match Python's IGNORECASE equivalence for dotted and dotless I.
        key = src.translate(str.maketrans({"İ": "i", "ı": "i"})).casefold()
        by_key.pop(key, None)  # re-insert so the last one keeps its place
        by_key[key] = {"from": src, "to": dst}
    return list(by_key.values())[:MAX_ENTRIES]


def compile_replacements(entries: Iterable[dict[str, str]]):
    """One alternation over every phrase, longest first, or ``None``."""
    entries = list(entries)
    if not entries:
        return None
    targets = []
    parts: list[str] = []
    for entry in sorted(entries, key=lambda e: len(e["from"]), reverse=True):
        src = entry["from"]
        targets.append(entry["to"])
        body = r"\s+".join(re.escape(word) for word in src.split())
        if _needs_boundary(src[0]):
            body = r"(?<![\w])" + body
        if _needs_boundary(src[-1]):
            body = body + r"(?![\w])"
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
    pattern, targets = compile_replacements(entries)
    starts = list(accumulate((len(t) + 1 for t in texts), initial=0))
    text = "\n".join(texts)

    def _sub(match: re.Match[str]) -> str:
        # Python re's word class excludes combining marks, including vowel signs.
        start, end = match.span()
        if start and _needs_boundary(text[start]) and unicodedata.category(text[start - 1]).startswith("M"):
            return match[0]
        if end < len(text) and _needs_boundary(text[end - 1]) and unicodedata.category(text[end]).startswith("M"):
            return match[0]
        # IGNORECASE and casefold disagree for e.g. Turkish dotted I.
        return targets[match.lastindex - 1]

    chunks = [[] for _ in texts]
    offsets = starts[:-1]
    pos = 0
    deleted = set()
    inserted = set()
    for match in pattern.finditer(text):
        replacement = _sub(match)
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
