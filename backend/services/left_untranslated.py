"""Find a "translation" that still carries a stretch of the source.

Small offline models copy sentences they do not know instead of translating
them, and the line is then spoken in the wrong language. The editor marks such
lines with the same rule (electron ``dub-left-untranslated.ts``); both are held
to ``tests/fixtures/left_untranslated_cases.json``.
"""
from __future__ import annotations

import re
import unicodedata

# Languages so close that a correct translation can repeat whole phrases.
_NEAR_TWINS = (
    {"no", "nb", "nn", "da", "sv"},
    {"hr", "sr", "bs", "me"},
    {"id", "ms"},
    {"cs", "sk"},
    {"pt", "gl", "es"},
    {"bg", "mk"},
    {"zh", "cmn", "yue"},
)
_RUN = 5
# Scripts written without spaces: Chinese and Japanese, then Thai, Lao, Burmese
# and Khmer, whose words take about twice as many characters.
_DENSE = "\u3005\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0003ffff"
_LOOSE = "\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff"
_UNSPACED = re.compile(f"[{_DENSE}{_LOOSE}]+")
_LOOSE_CHAR = re.compile(f"[{_LOOSE}]")
_KATAKANA = re.compile("[\u30a0-\u30ff]+")
_UNSPACED_LANGS = {"zh", "cmn", "yue", "ja", "th", "lo", "my", "km"}
_UNSPACED_RUN = 8
_UNSPACED_LINE = 4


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


def _length(text: str) -> float:
    return len(text) - len(_LOOSE_CHAR.findall(text)) / 2


def _unspaced_left(source: str, translated: str, to_lang: str) -> bool:
    """The same sign for scripts without spaces, counted in characters.

    Text in katakana alone is a foreign name. A whole line kept as it was needs
    less, unless the target language may write the same word the same way.
    """
    original = " ".join(_UNSPACED.findall(source))
    parts = _UNSPACED.findall(translated)
    whole = " ".join(parts)
    if (whole == original and _length(whole.replace(" ", "")) >= _UNSPACED_LINE
            and _base(to_lang) not in _UNSPACED_LANGS and not _KATAKANA.fullmatch(whole)):
        return True
    for part in parts:
        for start in range(len(part)):
            end = start
            while end < len(part) and part[start:end + 1] in original:
                end += 1
            shared = part[start:end]
            if _length(shared) >= _UNSPACED_RUN and not _KATAKANA.fullmatch(shared):
                return True
    return False


def left_untranslated(source: str, translated: str, from_lang: str | None, to_lang: str) -> bool:
    """Five source words in a row is the sign, unless they read as a name or title."""
    if from_lang and any({_base(from_lang), _base(to_lang)} <= near for near in _NEAR_TWINS):
        return False
    if _unspaced_left(source, translated, to_lang):
        return True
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
