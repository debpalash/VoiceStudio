"""Bengali numbers are spoken as words, and ambiguous digits stay as written."""
import importlib

import pytest


@pytest.fixture
def bn():
    return importlib.import_module("services.number_words_bn")


@pytest.fixture
def normalize_text():
    return importlib.import_module("services.text_normalization").normalize_text


@pytest.mark.parametrize("n, words", [
    (0, "শূন্য"), (19, "উনিশ"), (55, "পঞ্চান্ন"), (99, "নিরানব্বই"),
    (100, "একশো"), (150, "একশো পঞ্চাশ"), (1000, "এক হাজার"),
    (1100, "এগারোশো"), (1971, "উনিশশো একাত্তর"), (2026, "দুই হাজার ছাব্বিশ"),
    (125_000, "এক লাখ পঁচিশ হাজার"), (10_000_000, "এক কোটি"),
    (12_345_678, "এক কোটি তেইশ লাখ পঁয়তাল্লিশ হাজার ছয়শো আটাত্তর"),
])
def test_cardinals(bn, n, words):
    assert bn.cardinal(n) == words


def test_every_number_below_a_hundred_is_distinct(bn):
    assert len({bn.cardinal(n) for n in range(100)}) == 100


@pytest.mark.parametrize("bad", [-1, 10_000_000_000])
def test_out_of_range(bn, bad):
    with pytest.raises(ValueError):
        bn.cardinal(bad)


@pytest.mark.parametrize("raw, spoken", [
    ("দাম ১,২৫,০০০ টাকা", "দাম এক লাখ পঁচিশ হাজার টাকা"),
    ("দাম 125,000 টাকা।", "দাম এক লাখ পঁচিশ হাজার টাকা।"),
    ("১,৫০০% বৃদ্ধি", "পনেরোশো শতাংশ বৃদ্ধি"),
    ("1,000,000% বৃদ্ধি", "দশ লাখ শতাংশ বৃদ্ধি"), ("১,৫০০ %", "পনেরোশো শতাংশ"),
    ("০০৭", "শূন্য শূন্য সাত"), ("007", "শূন্য শূন্য সাত"),
    ("ফোন ০১৭১২৩৪৫৬৭৮", "ফোন শূন্য এক সাত এক দুই তিন চার পাঁচ ছয় সাত আট"),
    ("+8801712345678", "আট আট শূন্য এক সাত এক দুই তিন চার পাঁচ ছয় সাত আট"),
    ("৫টি বই", "পাঁচটি বই"), ("২০২৬-এর", "দুই হাজার ছাব্বিশ-এর"), ("১০টায়", "দশটায়"),
    ("১ম ও ৪র্থ", "প্রথম ও চতুর্থ"), ("২য় দিন", "দ্বিতীয় দিন"),
])
def test_written_forms(normalize_text, raw, spoken):
    assert normalize_text(raw, "Bengali") == spoken
    assert normalize_text(spoken, "Bengali") == spoken


@pytest.mark.parametrize("text", [
    "12-05-2026", "১০:৩০", "৩,৪,৫", "1,2,000", "v2 3.5.1", "২০২৬সালে", "৫টিং", "২ম", "007টি", "০০৭টি",
    "ভি১২৩টি", "ভি১ম", "ভি১,৫০০", "ভি০০৭", "১,৫০০%ক",
    "[pause 300ms]",
])
def test_ambiguous_forms_are_left_alone(normalize_text, text):
    assert normalize_text(text, "Bengali") == text


def test_other_languages_are_unaffected(normalize_text):
    assert normalize_text("৫টি", "Hindi") == "৫টি"
    assert normalize_text("0171234567", "Urdu") == "0171234567"
