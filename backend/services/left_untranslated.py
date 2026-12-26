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
_DENSE_LANGS = {"zh", "cmn", "yue", "ja"}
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


def _weight(char: str) -> float:
    return 0.5 if _LOOSE_CHAR.match(char) else 1


def _stretches(text: str) -> set[str]:
    """Every stretch just long enough to be a sign, except foreign names in katakana."""
    found = set()
    for part in _UNSPACED.findall(text):
        start, length = 0, 0.0
        for end, char in enumerate(part, 1):
            length += _weight(char)
            while length >= _UNSPACED_RUN:
                if not _KATAKANA.fullmatch(part, start, end):
                    found.add(part[start:end])
                length -= _weight(part[start])
                start += 1
    return found


def _unspaced_left(source: str, translated: str, to_lang: str) -> bool:
    """The same sign for scripts without spaces, counted in characters.

    A line that is all in such a script and was kept as it was needs less,
    unless the target language may write the same word the same way.
    """
    line = "".join(_words(translated))
    if (line == "".join(_words(source)) and _UNSPACED.fullmatch(line)
            and sum(map(_weight, line)) >= _UNSPACED_LINE and not _KATAKANA.fullmatch(line)
            and (_LOOSE_CHAR.search(line) or _base(to_lang) not in _DENSE_LANGS)):
        return True
    return not _stretches(source).isdisjoint(_stretches(translated))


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
