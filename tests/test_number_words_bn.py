"""Behaviour checks for the Bengali (Bangla) number verbaliser."""
from __future__ import annotations

import re

import pytest

from services import number_words_bn as bn

REFERENCE = [
    (0, "শূন্য"),
    (1, "এক"),
    (9, "নয়"),
    (11, "এগারো"),
    (19, "উনিশ"),
    (25, "পঁচিশ"),
    (49, "ঊনপঞ্চাশ"),
    (56, "ছাপ্পান্ন"),
    (71, "একাত্তর"),
    (99, "নিরানব্বই"),
    (100, "একশো"),
    (101, "একশো এক"),
    (150, "একশো পঞ্চাশ"),
    (900, "নয়শো"),
    (1000, "এক হাজার"),
    (1001, "এক হাজার এক"),
    (1100, "এগারোশো"),
    (1952, "উনিশশো বায়ান্ন"),
    (1971, "উনিশশো একাত্তর"),
    (2000, "দুই হাজার"),
    (2026, "দুই হাজার ছাব্বিশ"),
    (100000, "এক লাখ"),
    (150000, "এক লাখ পঞ্চাশ হাজার"),
    (10000000, "এক কোটি"),
    (12345678, "এক কোটি তেইশ লাখ পঁয়তাল্লিশ হাজার ছয়শো আটাত্তর"),
    (999999999, "নিরানব্বই কোটি নিরানব্বই লাখ নিরানব্বই হাজার নয়শো নিরানব্বই"),
]


@pytest.mark.parametrize("n, words", REFERENCE)
def test_cardinal(n, words):
    assert bn.cardinal(n) == words


def test_output_never_contains_digits():
    for n in list(range(0, 3000)) + [10**5, 10**7, bn.MAX_CARDINAL]:
        assert not re.search(r"\d", bn.cardinal(n)), n


@pytest.mark.parametrize("bad", [-1, bn.MAX_CARDINAL + 1])
def test_cardinal_out_of_range(bad):
    with pytest.raises(ValueError):
        bn.cardinal(bad)


def test_cardinal_rejects_non_int():
    with pytest.raises(TypeError):
        bn.cardinal(True)


def test_decimal_percent_digits_grouped():
    assert bn.decimal(3, "০৫") == "তিন দশমিক শূন্য পাঁচ"
    assert bn.percent("৫০") == "পঞ্চাশ শতাংশ"
    assert bn.percent("12.5") == "বারো দশমিক পাঁচ শতাংশ"
    assert bn.digit_string("০১৭") == "শূন্য এক সাত"
    assert bn.grouped("১,২৫,০০০") == "এক লাখ পঁচিশ হাজার"
    assert bn.grouped("1,000,000") == "দশ লাখ"
    with pytest.raises(ValueError):
        bn.grouped("১০,২০")
