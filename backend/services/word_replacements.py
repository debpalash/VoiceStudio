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
        key = src.casefold()
        by_key.pop(key, None)  # re-insert so the last one keeps its place
        by_key[key] = {"from": src, "to": dst}
    return list(by_key.values())[:MAX_ENTRIES]


def compile_replacements(entries: Iterable[dict[str, str]]):
    """One alternation over every phrase, longest first, or ``None``."""
    entries = list(entries)
    if not entries:
        return None
    targets: dict[str, str] = {}
    parts: list[str] = []
    for entry in sorted(entries, key=lambda e: len(e["from"]), reverse=True):
        src = entry["from"]
        targets[src.casefold()] = entry["to"]
        body = r"\s+".join(re.escape(word) for word in src.split())
        if _needs_boundary(src[0]):
            body = r"(?<![\w])" + body
        if _needs_boundary(src[-1]):
            body = body + r"(?![\w])"
        parts.append(body)
    pattern = re.compile("|".join(parts), re.IGNORECASE)
    return pattern, targets


def apply_replacements(text: str, entries: Iterable[dict[str, str]]) -> str:
    """``text`` with every listed phrase replaced (see the module rules)."""
    if not text:
        return text
    compiled = compile_replacements(entries)
    if compiled is None:
        return text
    pattern, targets = compiled

    def _sub(match: re.Match[str]) -> str:
        key = " ".join(match.group(0).split()).casefold()
        return targets.get(key, match.group(0))

    out = pattern.sub(_sub, text)
    # A replacement with an empty "to" deletes the phrase: tidy the gap it left.
    if out != text:
        out = re.sub(r"[ \t]{2,}", " ", out)
        out = re.sub(r"[ \t]+([,.;:!?])", r"\1", out)
        out = out.strip() if not text[:1].isspace() and not text[-1:].isspace() else out
    return out


def get_entries() -> list[dict[str, str]]:
    try:
        from core import prefs

        return normalize_entries(prefs.get(PREF_KEY, []))
    except Exception:  # noqa: BLE001 — a settings read must never cost a transcript
        logger.debug("word replacements unavailable", exc_info=True)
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
