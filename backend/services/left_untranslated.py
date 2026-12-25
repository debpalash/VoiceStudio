"""Find a "translation" that still carries a stretch of the source.

Small offline models copy sentences they do not know instead of translating
them, and the line is then spoken in the wrong language. The editor marks such
lines with the same rule (electron ``dub-left-untranslated.ts``); both are held
to ``tests/fixtures/left_untranslated_cases.json``.
"""
from __future__ import annotations

import unicodedata

# Languages so close that a correct translation can repeat whole phrases.
_NEAR_TWINS = (
    {"no", "nb", "nn", "da", "sv"},
    {"hr", "sr", "bs", "me"},
    {"id", "ms"},
    {"cs", "sk"},
    {"pt", "gl", "es"},
    {"bg", "mk"},
)
_RUN = 5


def _base(code: str) -> str:
    return code.lower().replace("_", "-").split("-")[0]


def _words(text: str) -> list[str]:
    return "".join(
        ch if ch in "'\u2019" or unicodedata.category(ch)[0] in "LMN" else " " for ch in text
    ).split()


def _reads_as_title(shared: list[str]) -> bool:
    """A kept name, title or number: less than half are words without a capital."""
    plain = sum(
        1 for word in shared
        if (kind := unicodedata.category(word[0]))[0] == "L" and kind not in ("Lu", "Lt")
    )
    return plain * 2 < len(shared)


def left_untranslated(source: str, translated: str, from_lang: str | None, to_lang: str) -> bool:
    """Five source words in a row is the sign, unless they read as a name or title."""
    if from_lang and any({_base(from_lang), _base(to_lang)} <= near for near in _NEAR_TWINS):
        return False
    original = f" {' '.join(_words(source)).lower()} "
    result = _words(translated)
    start = 0
    while start < len(result):
        end = start
        while end < len(result) and f" {' '.join(result[start:end + 1]).lower()} " in original:
            end += 1
        shared = result[start:end]
        if len(shared) >= _RUN:
            if not _reads_as_title(shared):
                return True
            # Judge a shared stretch as a whole, never its middle.
            start = end
        else:
            start += 1
    return False
