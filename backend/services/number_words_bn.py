"""Bengali (bn) number words: a native backend for text_normalization.

``num2words`` has no Bengali locale, so digits reached the TTS engine raw and
OmniVoice garbled them. The reading follows everyday Bangladeshi/Indian usage:

  * 0-99 are irregular, so they come from a full table;
  * hundreds are one word (১৫০ is একশো পঞ্চাশ);
  * larger numbers group as হাজার (10^3), লাখ (10^5) and কোটি (10^7);
  * 1100-1999 are read in hundreds, as years are spoken (১৯৭১ is উনিশশো একাত্তর).

:func:`rewrite_first` also handles written forms the shared number rules leave
alone: comma-grouped amounts, phone numbers and codes (read digit by digit), and
numbers carrying a Bengali ending (৫টি is পাঁচটি, ১ম is প্রথম). Pure Python, no dependencies; output contains no digits.
"""

from __future__ import annotations

import re
import unicodedata

_BELOW_HUNDRED = (
    "শূন্য এক দুই তিন চার পাঁচ ছয় সাত আট নয় "
    "দশ এগারো বারো তেরো চৌদ্দ পনেরো ষোলো সতেরো আঠারো উনিশ "
    "বিশ একুশ বাইশ তেইশ চব্বিশ পঁচিশ ছাব্বিশ সাতাশ আটাশ ঊনত্রিশ "
    "ত্রিশ একত্রিশ বত্রিশ তেত্রিশ চৌত্রিশ পঁয়ত্রিশ ছত্রিশ সাঁইত্রিশ আটত্রিশ ঊনচল্লিশ "
    "চল্লিশ একচল্লিশ বিয়াল্লিশ তেতাল্লিশ চুয়াল্লিশ পঁয়তাল্লিশ ছেচল্লিশ সাতচল্লিশ আটচল্লিশ ঊনপঞ্চাশ "
    "পঞ্চাশ একান্ন বায়ান্ন তিপ্পান্ন চুয়ান্ন পঞ্চান্ন ছাপ্পান্ন সাতান্ন আটান্ন ঊনষাট "
    "ষাট একষট্টি বাষট্টি তেষট্টি চৌষট্টি পঁয়ষট্টি ছেষট্টি সাতষট্টি আটষট্টি ঊনসত্তর "
    "সত্তর একাত্তর বাহাত্তর তিয়াত্তর চুয়াত্তর পঁচাত্তর ছিয়াত্তর সাতাত্তর আটাত্তর ঊনআশি "
    "আশি একাশি বিরাশি তিরাশি চুরাশি পঁচাশি ছিয়াশি সাতাশি আটাশি ঊননব্বই "
    "নব্বই একানব্বই বিরানব্বই তিরানব্বই চুরানব্বই পঁচানব্বই ছিয়ানব্বই সাতানব্বই আটানব্বই নিরানব্বই"
).split()
assert len(_BELOW_HUNDRED) == 100

HUNDRED = "শো"
DECIMAL_WORD = "দশমিক"
PERCENT_WORD = "শতাংশ"
_SCALES = ((10_000_000, "কোটি"), (100_000, "লাখ"), (1000, "হাজার"))
_MAX = 9_999_999_999


def _below_thousand(n: int) -> str:
    hundreds, rest = divmod(n, 100)
    words = [_BELOW_HUNDRED[hundreds] + HUNDRED] if hundreds else []
    if rest or not hundreds:
        words.append(_BELOW_HUNDRED[rest])
    return " ".join(words)


def cardinal(n: int) -> str:
    """Bengali words for an integer from 0 up to 999 কোটি."""
    if type(n) is not int:
        raise TypeError("Bengali cardinal values must be plain integers")
    if not 0 <= n <= _MAX:
        raise ValueError(f"Bengali cardinal values must be between 0 and {_MAX}")
    if 1100 <= n <= 1999:
        hundreds, rest = divmod(n, 100)
        head = _BELOW_HUNDRED[hundreds] + HUNDRED
        return f"{head} {_BELOW_HUNDRED[rest]}" if rest else head
    words = []
    for value, name in _SCALES:
        count, n = divmod(n, value)
        if count:
            words.append(f"{_below_thousand(count)} {name}")
    if n or not words:
        words.append(_below_thousand(n))
    return " ".join(words)


def digits(raw: str) -> str:
    """Each digit on its own, as phone numbers and codes are read."""
    return " ".join(_BELOW_HUNDRED[int(ch)] for ch in raw)


def decimal(int_part: int, frac_digits: str) -> str:
    return f"{cardinal(int_part)} {DECIMAL_WORD} {digits(frac_digits)}"


def percent(raw: str) -> str:
    whole, _, frac = raw.partition(".")
    number = decimal(int(whole), frac) if frac else cardinal(int(whole))
    return f"{number} {PERCENT_WORD}"


# Not part of a word, a longer number, a date, a time, a path or a version.
_BEFORE = r"(?<![\w.,:/$%*+-])"
_AFTER = r"(?![\w:/*-]|[.,]\d)"
# Indian (১,২৫,০০০) or Western (125,000) grouping; "3,4" is a list, not an amount.
_GROUPED_RE = re.compile(_BEFORE + r"(\d{1,2}(?:,\d{2})+,\d{3}|\d{1,3}(?:,\d{3})+)(\s?%)?" + _AFTER)
# A leading zero, or a run too long for the shared integer rule, is an identifier.
_CODE_RE = re.compile(_BEFORE.replace("+", "") + r"\+?((?!\d*%)(?:[0০]\d+|\d{7,}))" + _AFTER)
# Endings written straight onto a number. Any other glued letters stay untouched.
_ENDING_RE = re.compile(
    _BEFORE + r"(?![0০]\d)(\d{1,6})(-?(?:টির|টার|টিকে|টায়|টি|টা|জনের|জনকে|জন|খানা|বার|এর|তে|ই))(?!\w)"
)
_ORDINALS = {
    1: ("ম", "প্রথম"), 2: ("য়", "দ্বিতীয়"), 3: ("য়", "তৃতীয়"), 4: ("র্থ", "চতুর্থ"),
    5: ("ম", "পঞ্চম"), 6: ("ষ্ঠ", "ষষ্ঠ"), 7: ("ম", "সপ্তম"), 8: ("ম", "অষ্টম"),
    9: ("ম", "নবম"), 10: ("ম", "দশম"),
}
_ORDINAL_RE = re.compile(
    _BEFORE + r"(\d{1,2})(ম|\u09af\u09bc|\u09df|র্থ|ষ্ঠ)(?!\w)"
)


def _standalone(m: re.Match) -> bool:
    """Vowel signs are not ``\\w``, so a number stuck to one is checked for here."""
    around = m.string[max(m.start() - 1, 0):m.start()] + m.string[m.end():m.end() + 1]
    return not any(unicodedata.category(ch).startswith("M") for ch in around)


def rewrite_first(text: str) -> str:
    """Speak grouped amounts and digit-by-digit codes before the shared rules run."""

    def amount(m: re.Match) -> str:
        raw = m.group(1)
        value = int(raw.replace(",", ""))
        if not _standalone(m) or int(raw[0]) == 0 or value > _MAX:
            return m.group(0)
        if m.group(2):
            return percent(str(value))
        # A percent sign left out of the match is glued to more text.
        return m.group(0) if m.string.startswith("%", m.end()) else cardinal(value)

    def code(m: re.Match) -> str:
        return digits(m.group(1)) if _standalone(m) else m.group(0)

    def ordinal(m: re.Match) -> str:
        ending, word = _ORDINALS.get(int(m.group(1)), ("", ""))
        written = m.group(2).replace("\u09df", "\u09af\u09bc")
        same = ending.replace("\u09df", "\u09af\u09bc") == written
        return word if same and _standalone(m) else m.group(0)

    def with_ending(m: re.Match) -> str:
        if not _standalone(m):
            return m.group(0)
        return cardinal(int(m.group(1))) + m.group(2)

    text = _GROUPED_RE.sub(amount, text)
    text = _ORDINAL_RE.sub(ordinal, text)
    text = _ENDING_RE.sub(with_ending, text)
    return _CODE_RE.sub(code, text)
