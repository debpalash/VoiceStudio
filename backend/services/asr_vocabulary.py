"""Opt-in, local ASR hint terms and deterministic transcript corrections."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

PREF_KEY = "asr.vocabulary"
MAX_CHARS = 4096
MAX_LINES = 64
MAX_LINE_CHARS = 160
# Only adapters with confirmed local request-level prompt support.
_LOCAL_PROMPT_ENGINES = frozenset({"faster-whisper", "mlx-whisper"})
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
    return not unicodedata.name(ch, "").startswith(_UNSPACED_SCRIPTS)


@dataclass(frozen=True)
class Vocabulary:
    terms: tuple[str, ...] = ()
    rules: tuple[tuple[str, str], ...] = ()

    @property
    def hint(self) -> str:
        # Keep a bounded, comma-separated vocabulary prompt, not instructions.
        parts, size = [], 0
        for term in self.terms:
            size += len(term) + (2 if parts else 0)
            if size > 1000:
                break
            parts.append(term)
        return ", ".join(parts)

    def correct(self, text: str) -> str:
        if not text or not self.rules:
            return text
        marks = tuple(sorted(ch for ch in set(text) if _is_word_mark(ch)))
        pattern, replacements = _matcher(self.rules, marks)
        return pattern.sub(lambda match: replacements[match.lastindex - 1], text)


@lru_cache(maxsize=8)
def _matcher(rules, text_marks=()):
    # Literal and bounded. Longest match wins and replacement is single-pass.
    ordered = sorted(rules, key=lambda rule: -len(rule[0]))
    marks = set(text_marks)
    for src, _ in ordered:
        marks.update(ch for ch in src if _is_word_mark(ch))
    escaped_marks = re.escape("".join(sorted(marks)))
    word_class = r"[\w" + escaped_marks + "]"
    mark_class = f"[{escaped_marks}]" if escaped_marks else ""
    parts = []
    for src, _ in ordered:
        body = re.escape(src)
        if _needs_boundary(src[0]):
            body = f"(?<!{word_class})" + body
        if _needs_boundary(src[-1]):
            body = body + f"(?!{word_class})"
        elif mark_class:
            body = body + f"(?!{mark_class})"
        parts.append(f"({body})")
    return re.compile("|".join(parts), re.IGNORECASE), tuple(dst for _, dst in ordered)


@lru_cache(maxsize=8)
def parse_vocabulary(text: str) -> Vocabulary:
    if len(text) > MAX_CHARS:
        raise ValueError(f"Vocabulary is limited to {MAX_CHARS} characters")
    terms, rules = [], []
    seen_terms, seen_rules = set(), set()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) > MAX_LINES:
        raise ValueError(f"Vocabulary is limited to {MAX_LINES} entries")
    for line in lines:
        if len(line) > MAX_LINE_CHARS:
            raise ValueError(f"Each entry is limited to {MAX_LINE_CHARS} characters")
        if "->" not in line:
            if line.casefold() not in seen_terms:
                terms.append(line)
                seen_terms.add(line.casefold())
            continue
        src, _, dst = (part.strip() for part in line.partition("->"))
        if not src or not dst or "->" in dst or src.casefold() in seen_rules:
            raise ValueError("Use one unique source and a non-empty replacement per rule")
        seen_rules.add(src.casefold())
        rules.append((src, dst))
    return Vocabulary(tuple(terms), tuple(rules))


def local_prompt(backend, vocabulary: Vocabulary) -> str:
    """Never include saved vocabulary in third-party transcription requests."""
    if getattr(getattr(backend, "spec", None), "kind", None) == "transcribe-cpp":
        return vocabulary.hint
    return vocabulary.hint if getattr(backend, "id", None) in _LOCAL_PROMPT_ENGINES else ""
