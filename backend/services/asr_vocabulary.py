"""Opt-in, local ASR hint terms and deterministic transcript corrections."""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from core import prefs

PREF_KEY = "asr.vocabulary"
MAX_CHARS = 4096
MAX_LINES = 64
MAX_LINE_CHARS = 160
# Only adapters with confirmed local request-level prompt support.
_LOCAL_PROMPT_ENGINES = frozenset({"faster-whisper", "mlx-whisper"})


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
        pattern, replacements = _matcher(self.rules)
        return pattern.sub(lambda match: replacements[match.lastindex - 1], text)


@lru_cache(maxsize=8)
def _matcher(rules):
    # Literal and bounded. Longest match wins and replacement is single-pass.
    ordered = sorted(rules, key=lambda rule: -len(rule[0]))
    pattern = r"(?<!\w)(?:" + "|".join(f"({re.escape(src)})" for src, _ in ordered) + r")(?!\w)"
    return re.compile(pattern, re.IGNORECASE), tuple(dst for _, dst in ordered)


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


def saved_vocabulary() -> Vocabulary:
    raw = prefs.get(PREF_KEY, "")
    if isinstance(raw, str):
        try:
            return parse_vocabulary(raw)
        except ValueError:
            pass  # A manually edited invalid preference must not block ASR.
    return Vocabulary()


def local_prompt(backend, vocabulary: Vocabulary) -> str:
    """Never include saved vocabulary in third-party transcription requests."""
    return vocabulary.hint if getattr(backend, "id", None) in _LOCAL_PROMPT_ENGINES else ""
