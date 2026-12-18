"""Bengali / Bangla (bn) number verbalization — a native backend for text_normalization.

``num2words`` has no Bengali locale, so Bangla text reached the TTS engine with
raw digits, which OmniVoice garbles: "২০২৬ সালের" came back as "দুইজার দজার",
and the phone number "০১৭১২৩৪৫৬৭৮" as noise. This module renders numbers the
way a Bangla speaker reads them:

  * 0–99 are irregular (৫৬ = ছাপ্পান্ন, ৪৯ = ঊনপঞ্চাশ, ৯৯ = নিরানব্বই), so they
    come from a full 100-entry table rather than tens + units rules;
  * hundreds take the joined ``শো`` suffix (একশো, দুইশো, নয়শো) and larger
    values use Indian grouping: হাজার (10^3), লাখ (10^5), কোটি (10^7):
    ১৫০০০০ → এক লাখ পঞ্চাশ হাজার, ২০২৬ → দুই হাজার ছাব্বিশ;
  * 1100–1999 are read in hundreds, as years are said (১৯৭১ → উনিশশো
    একাত্তর, ১৯৫২ → উনিশশো বায়ান্ন). Outside that range the হাজার form is used.

Bangla also writes phone numbers and codes with a leading zero
("০১৭১২৩৪৫৬৭৮"); :func:`digit_string` reads those one digit at a time, which is
how they are spoken. :func:`grouped` reads comma-grouped amounts in either the
Indian ("১,২৫,০০০") or the Western ("125,000") style.

Cardinals cover 0 through 999 999 999 (up to ৯৯ কোটি ...); larger values raise
``ValueError`` so the caller leaves the text as written. Pure Python, no
dependencies; output contains no digits.
"""

from __future__ import annotations

import re
import unicodedata

# ── Tables ───────────────────────────────────────────────────────────────────

_BELOW_HUNDRED = [
    "শূন্য", "এক", "দুই", "তিন", "চার", "পাঁচ", "ছয়", "সাত", "আট", "নয়",                          # 0-9
    "দশ", "এগারো", "বারো", "তেরো", "চৌদ্দ", "পনেরো", "ষোলো", "সতেরো", "আঠারো", "উনিশ",              # 10-19
    "বিশ", "একুশ", "বাইশ", "তেইশ", "চব্বিশ", "পঁচিশ", "ছাব্বিশ", "সাতাশ", "আটাশ", "ঊনত্রিশ",           # 20-29
    "ত্রিশ", "একত্রিশ", "বত্রিশ", "তেত্রিশ", "চৌত্রিশ", "পঁয়ত্রিশ", "ছত্রিশ", "সাঁইত্রিশ", "আটত্রিশ", "ঊনচল্লিশ",  # 30-39
    "চল্লিশ", "একচল্লিশ", "বিয়াল্লিশ", "তেতাল্লিশ", "চুয়াল্লিশ", "পঁয়তাল্লিশ", "ছেচল্লিশ", "সাতচল্লিশ", "আটচল্লিশ", "ঊনপঞ্চাশ",  # 40-49
    "পঞ্চাশ", "একান্ন", "বায়ান্ন", "তিপ্পান্ন", "চুয়ান্ন", "পঞ্চান্ন", "ছাপ্পান্ন", "সাতান্ন", "আটান্ন", "ঊনষাট",  # 50-59
    "ষাট", "একষট্টি", "বাষট্টি", "তেষট্টি", "চৌষট্টি", "পঁয়ষট্টি", "ছেষট্টি", "সাতষট্টি", "আটষট্টি", "ঊনসত্তর",  # 60-69
    "সত্তর", "একাত্তর", "বাহাত্তর", "তিয়াত্তর", "চুয়াত্তর", "পঁচাত্তর", "ছিয়াত্তর", "সাতাত্তর", "আটাত্তর", "ঊনআশি",  # 70-79
    "আশি", "একাশি", "বিরাশি", "তিরাশি", "চুরাশি", "পঁচাশি", "ছিয়াশি", "সাতাশি", "অষ্টাশি", "ঊননব্বই",     # 80-89
    "নব্বই", "একানব্বই", "বিরানব্বই", "তিরানব্বই", "চুরানব্বই", "পঁচানব্বই", "ছিয়ানব্বই", "সাতানব্বই", "আটানব্বই", "নিরানব্বই",  # 90-99
]
assert len(_BELOW_HUNDRED) == 100

HUNDRED_SUFFIX = "শো"
THOUSAND = "হাজার"
LAKH = "লাখ"
CRORE = "কোটি"
DECIMAL_WORD = "দশমিক"
PERCENT_WORD = "শতাংশ"

MAX_CARDINAL = 999_999_999

# Indian ("১,২৫,০০০") or Western ("125,000") comma grouping; ASCII or Bengali digits.
_INDIAN_GROUPED = re.compile(r"^\d{1,2}(?:,\d{2})*,\d{3}$")
_WESTERN_GROUPED = re.compile(r"^\d{1,3}(?:,\d{3})+$")


# ── Building blocks ──────────────────────────────────────────────────────────

def _hundreds(n: int) -> str:
    """1-99 hundreds as one joined word: 1 → একশো, 19 → উনিশশো."""
    return f"{_BELOW_HUNDRED[n]}{HUNDRED_SUFFIX}"


def _below_thousand(n: int) -> str:
    """0-999: "<n>শো <rest>" (150 → একশো পঞ্চাশ, 900 → নয়শো)."""
    if n < 100:
        return _BELOW_HUNDRED[n]
    hundreds, rest = divmod(n, 100)
    head = _hundreds(hundreds)
    return f"{head} {_BELOW_HUNDRED[rest]}" if rest else head


def _to_int(raw: str) -> int:
    """ASCII or Bengali (or any Unicode) decimal digits to an int."""
    return int("".join(str(unicodedata.digit(c)) for c in raw))


# ── Public API ───────────────────────────────────────────────────────────────

def cardinal(n: int) -> str:
    if type(n) is not int:
        raise TypeError("Bengali cardinal values must be plain integers")
    if not 0 <= n <= MAX_CARDINAL:
        raise ValueError(f"Bengali cardinal values must be between 0 and {MAX_CARDINAL}")
    if n < 1000:
        return _below_thousand(n)
    if 1100 <= n <= 1999:
        hundreds, remainder = divmod(n, 100)
        head = _hundreds(hundreds)
        return f"{head} {_BELOW_HUNDRED[remainder]}" if remainder else head

    crores = n // 10_000_000
    lakhs = (n % 10_000_000) // 100_000
    thousands = (n % 100_000) // 1000
    units = n % 1000
    phrases = (
        f"{cardinal(crores)} {CRORE}" if crores else "",
        f"{_BELOW_HUNDRED[lakhs]} {LAKH}" if lakhs else "",
        f"{_BELOW_HUNDRED[thousands]} {THOUSAND}" if thousands else "",
        _below_thousand(units) if units else "",
    )
    return " ".join(p for p in phrases if p)


def decimal(int_part: int, frac_digits: str) -> str:
    digit_words = (_BELOW_HUNDRED[unicodedata.digit(d)] for d in frac_digits)
    return " ".join((cardinal(int_part), DECIMAL_WORD, *digit_words))


def percent(raw: str) -> str:
    if "." in raw:
        left, right = raw.split(".", 1)
        number = decimal(_to_int(left), right)
    else:
        number = cardinal(_to_int(raw))
    return f"{number} {PERCENT_WORD}"


def digit_string(raw: str) -> str:
    """Read a code or phone number digit by digit: ০১৭ → শূন্য এক সাত."""
    return " ".join(_BELOW_HUNDRED[unicodedata.digit(c)] for c in raw)


def grouped(raw: str) -> str:
    """A comma-grouped amount ("১,২৫,০০০" or "125,000") as a cardinal."""
    if not (_INDIAN_GROUPED.match(raw) or _WESTERN_GROUPED.match(raw)):
        raise ValueError("not a comma-grouped number")
    return cardinal(_to_int(raw.replace(",", "")))
