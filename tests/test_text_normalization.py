"""Pre-TTS text normalization (services/text_normalization.py).

Covers the conservative per-language pre-pass: table-driven change /
leave-unchanged cases, idempotency (f(f(x)) == f(x)), digit preservation for
unsupported languages, bracket-grammar safety, the pref/env toggle, the
normalization-BEFORE-pronunciation-dictionary ordering, and the /generate
integration (applied exactly once, at the text→engine choke point).

The engine layer is stubbed (no real model loads), matching
test_generate_engine.py.
"""
import os

os.environ.setdefault("OMNIVOICE_MODEL", "test")
os.environ.setdefault("OMNIVOICE_DISABLE_FILE_LOG", "1")

import importlib

import pytest
import torch

from services import text_normalization
from services.text_normalization import (
    normalization_enabled,
    normalize_for_tts,
    normalize_text,
)


# ── Table-driven: text that SHOULD change ────────────────────────────────────

_CHANGE_CASES = [
    # (language, input, expected)
    # EN numbers / times / ordinals / currency / percent
    ("English", "I have 2 cats", "I have two cats"),
    ("English", "It is 3:30 now", "It is three thirty now"),
    ("English", "At 3:00 sharp", "At three o'clock sharp"),
    ("English", "At 12:05 sharp", "At twelve oh five sharp"),
    # A 24-hour time on the hour is read in hundreds, not with "o'clock".
    ("English", "Dinner at 19:00 sharp", "Dinner at nineteen hundred sharp"),
    ("English", "Closes at 0:00 tonight", "Closes at zero hundred tonight"),
    ("English", "At 12:00 sharp", "At twelve o'clock sharp"),
    ("English", "At 18:30 sharp", "At eighteen thirty sharp"),
    ("English", "the 21st of May", "the twenty-first of May"),
    ("English", "It costs $5", "It costs five dollars"),
    ("English", "Just $1 more", "Just one dollar more"),
    ("English", "It costs $5.99 now", "It costs five dollars, ninety-nine cents now"),
    # a zero part is not spoken
    ("English", "only $0.50 now", "only fifty cents now"),
    ("English", "just $0.01 more", "just one cent more"),
    ("English", "it costs $5.00 now", "it costs five dollars now"),
    ("English", "only $1.00.", "only one dollar."),
    ("English", "it was $0.00 then", "it was zero dollars then"),
    # Sentence punctuation after an amount is not part of it: the lookahead
    # used to reject any period or comma, so these reached the engine as digits.
    ("English", "It costs $5.", "It costs five dollars."),
    ("English", "Pay $5, please", "Pay five dollars, please"),
    ("English", "It costs $5.99.", "It costs five dollars, ninety-nine cents."),
    ("English", "$12.34, $56.78, and $9.",
     "twelve dollars, thirty-four cents, fifty-six dollars, seventy-eight cents, and nine dollars."),
    # A scale word after the amount is read before the unit, not after it
    # ("five dollars million").
    ("English", "The deal was worth $5 million.", "The deal was worth five million dollars."),
    ("English", "They raised $20 billion", "They raised twenty billion dollars"),
    ("English", "a $1 million prize", "a one million dollars prize"),
    ("English", "a $3 Trillion economy", "a three Trillion dollars economy"),
    ("English", "about $250 thousand", "about two hundred and fifty thousand dollars"),
    ("English", "up to $2.50 million", "up to two point five million dollars"),
    # Before a scale word the decimals are not cents, so any count is read.
    ("English", "a $1.5 million deal", "a one point five million dollars deal"),
    ("English", "worth £2.3 billion.", "worth two point three billion pounds."),
    ("English", "€1.234 million", "one point two three four million euros"),
    ("English", "$0.5 million", "zero point five million dollars"),
    ("English", "$1.05 million", "one point zero five million dollars"),
    ("English", "$1.0 million", "one million dollars"),
    ("English", "$1.5 billion dollars", "one point five billion dollars"),
    ("English", "$1.5 million-$2.5 million",
     "one point five million dollars-two point five million dollars"),
    ("English", "$1.5-2 million", "$1.5-2 million"),
    ("English", "a $1.5 millionaire", "a $1.5 millionaire"),
    ("English", "a $1.5 million-dollar deal", "a $1.5 million-dollar deal"),
    ("English", "a $5 millionaire", "a five dollars millionaire"),
    ("English", "worth $5 million dollars", "worth five million dollars"),
    ("English", "worth $5\nmillion today", "worth five million dollars today"),
    # A range reads both amounts; a capitalised new line is not a wrap; a
    # unit repeated after a wrap is not said twice; a leading minus stays.
    ("English", "$5 million-$10 million", "five million dollars-ten million dollars"),
    ("English", "$5-$10", "five dollars-ten dollars"),
    ("English", "Ticket: $5\nMillion Dollar Baby", "Ticket: five dollars\nMillion Dollar Baby"),
    ("English", "worth $5 million\ndollars today", "worth five million dollars today"),
    ("English", "a $5-dollar bill", "a $5-dollar bill"),
    ("English", "$5-10 million", "$5-10 million"),
    # Pounds and euros are read like dollars, not as "£three point five zero".
    ("English", "It costs £20.", "It costs twenty pounds."),
    ("English", "a £3.50 coffee", "a three pounds, fifty pence coffee"),
    ("English", "only £1.01 more", "only one pound, one penny more"),
    ("English", "just £0.01 more", "just one penny more"),
    ("English", "It costs €5", "It costs five euros"),
    ("English", "only €1.00.", "only one euro."),
    ("English", "€1.50 off", "one euro, fifty cents off"),
    ("English", "a £5 million deal", "a five million pounds deal"),
    ("English", "worth €2.50 billion euros", "worth two point five billion euros"),
    ("English", "worth $5 million pounds", "worth five million dollars pounds"),
    ("English", "£5-£10", "five pounds-ten pounds"),
    ("English", "$5 million-€10 million", "five million dollars-ten million euros"),
    ("English", "£5-$10", "five pounds-ten dollars"),
    ("English", "€5 million-$10 million", "five million euros-ten million dollars"),
    # A measurement after the price is not part of it.
    ("English", "It costs $5 250ml", "It costs five dollars 250ml"),
    ("English", "rated 3.5 stars", "rated three point five stars"),
    # The written trailing zeros are spoken, not dropped by the float.
    ("English", "version 3.0 ships", "version three point zero ships"),
    ("English", "it weighs 2.50 kg", "it weighs two point five zero kg"),
    ("German", "Version 3.0 kommt", "Version drei Komma null kommt"),
    ("English", "version \uff13.\uff10 ships", "version three point zero ships"),
    ("Portuguese", "valor 3.0", "valor três vírgula zero"),
    # English writes decimals with a period, so three digits after it are a
    # decimal here (the same digits are a thousands group in German, below).
    ("English", "pi is 3.141 here", "pi is three point one four one here"),
    ("English", "battery at 50%", "battery at fifty percent"),
    # ...and so are the ones written in a percentage.
    ("English", "rates rose 2.50% today", "rates rose two point five zero percent today"),
    ("English", "inflation was 3.0%", "inflation was three point zero percent"),
    ("German", "etwa 3.50%", "etwa drei Komma fünf null Prozent"),
    ("English", "back in 1984", "back in nineteen eighty-four"),
    ("English", "I have 3.", "I have three."),
    # EN abbreviations (guards: titles need a following capitalized word)
    ("English", "Dr. Smith is here", "Doctor Smith is here"),
    ("English", "Mr. Jones and Mrs. Jones", "Mister Jones and Missus Jones"),
    ("English", "St. Louis is far", "Saint Louis is far"),
    ("English", "cats, dogs, etc. are pets", "cats, dogs, et cetera are pets"),
    ("English", "fruit, e.g. apples", "fruit, for example apples"),
    ("English", "good vs. evil", "good versus evil"),
    ("English", "exhibit No. 5", "exhibit number five"),
    # a number glued to the abbreviation is still spoken as one
    ("English", "exhibit No.5", "exhibit number five"),
    ("German", "Nr.5 gewinnt", "Nummer fünf gewinnt"),
    ("French", "le n°5 gagne", "le numéro cinq gagne"),
    # ISO-ish codes resolve like display names
    ("en", "I have 2 cats", "I have two cats"),
    ("en-US", "I have 2 cats", "I have two cats"),
    # Other languages
    ("German", "Er hat 42 Katzen", "Er hat zweiundvierzig Katzen"),
    ("German", "z.B. Dr. Meier", "zum Beispiel Doktor Meier"),
    ("German", "Nr. 5 gewinnt", "Nummer fünf gewinnt"),
    ("German", "etwa 50%", "etwa fünfzig Prozent"),
    ("German", "etwa 3.5 Kilo", "etwa drei Komma fünf Kilo"),
    # Neither a clock time nor a date (those stay as written, below).
    ("German", "etwa 1.60 Meter", "etwa eins Komma sechs null Meter"),
    ("German", "etwa 24.50 Meter", "etwa vierundzwanzig Komma fünf null Meter"),
    ("German", "etwa 31.00 Meter", "etwa einunddreißig Komma null null Meter"),
    ("German", "etwa 31.13 Meter", "etwa einunddreißig Komma eins drei Meter"),
    ("German", "etwa 32.12 Meter", "etwa zweiunddreißig Komma eins zwei Meter"),
    ("German", "etwa 13.2026 Gramm", "etwa dreizehn Komma zwei null zwei sechs Gramm"),
    ("German", "etwa 12.1899 Gramm", "etwa zwölf Komma eins acht neun neun Gramm"),
    ("German", "etwa 12.2100 Gramm", "etwa zwölf Komma zwei eins null null Gramm"),
    ("German", "etwa 9.00012 Gramm", "etwa neun Komma null null null eins zwei Gramm"),
    ("German", "Das ist Version 3.0.", "Das ist Version drei Komma null."),
    # Small amounts are decimals, although "0.05 Uhr" is a time as well.
    ("German", "etwa 0.05 mg", "etwa null Komma null fünf mg"),
    ("Russian", "около 0.25 мг", "около ноль целых двадцать пять сотых мг"),
    # Polish writes that date "1.05", so this is a number ending a sentence.
    ("Polish", "Waży 1.5.", "Waży jeden przecinek pięć."),
    # These do not write times or dates with a period.
    ("French", "Il coûte 12.50 €.", "Il coûte douze virgule cinq zéro €."),
    ("Portuguese", "Mede 1.50 m.", "Mede um vírgula cinco zero m."),
    ("English", "It weighs 15.30 kg", "It weighs fifteen point three zero kg"),
    # The day of a date keeps its digits; the year still speaks. A number
    # that ends a sentence before any other word still speaks.
    ("German", "Am 3. Mai 2024", "Am 3. Mai zweitausendvierundzwanzig"),
    ("German", "Ich habe 3. Dann 4.", "Ich habe drei. Dann vier."),
    ("German", "Kapitel 3. Der Anfang.", "Kapitel drei. Der Anfang."),
    # A month name glued to a digit is not a month token.
    ("German", "Am 3. Mai2 war es", "Am drei. Mai2 war es"),
    ("Spanish", "tengo 42 gatos", "tengo cuarenta y dos gatos"),
    ("Spanish", "el Sr. García", "el Señor García"),
    # Portuguese currency and clock times (#3803)
    ("Portuguese", "O orçamento ficou em R$ 1.250,00", "O orçamento ficou em mil, duzentos e cinquenta reais"),
    ("Portuguese", "custa R$ 1 250", "custa mil, duzentos e cinquenta reais"),
    ("Portuguese", "custa R$ 1\u00a0250,00", "custa mil, duzentos e cinquenta reais"),
    ("Portuguese", "custa R$ 1", "custa um real"),
    ("Portuguese", "R$ 5 2024", "cinco reais dois mil e vinte e quatro"),
    ("Portuguese", "R$ 5 250ml", "cinco reais 250ml"),
    ("Portuguese", "R$ 5,00 100 unidades", "cinco reais cem unidades"),
    ("Portuguese", "custa R$ 1,00", "custa um real"),
    ("Portuguese", "apenas R$ 0,50", "apenas cinquenta centavos"),
    ("Portuguese", "apenas R$ 0,01", "apenas um centavo"),
    ("Portuguese", "custa R$ 5,99", "custa cinco reais e noventa e nove centavos"),
    ("Portuguese", "reunião às 14h30", "reunião às catorze e trinta"),
    ("Portuguese", "sai às 14h", "sai às catorze horas"),
    ("Portuguese", "sai às 14:30", "sai às catorze e trinta"),
    ("Portuguese", "sai às 14:00", "sai às catorze horas"),
    ("Portuguese", "sai à 1h", "sai à uma hora"),
    ("Portuguese", "sai às 2h", "sai às duas horas"),
    ("Portuguese", "sai à 1h30", "sai à uma e trinta"),
    ("Portuguese", "sai às 14h05", "sai às catorze e cinco"),
    ("Portuguese", "sai às 14h01", "sai às catorze e um"),
    ("Portuguese", "sai às 0h", "sai às zero horas"),
    ("Portuguese", "sai às 21h", "sai às vinte e uma horas"),
    ("Portuguese", "sai às 21h30", "sai às vinte e uma e trinta"),
    ("Portuguese", "sai às 22h", "sai às vinte e duas horas"),
    ("Portuguese", "sai às 22h15", "sai às vinte e duas e quinze"),
    ("Portuguese", "ganhou R$ 1.000.000,00", "ganhou um milhão de reais"),
    ("Portuguese", "ganhou R$ 2.000.000,00", "ganhou dois milhões de reais"),
    ("Portuguese", "ganhou R$ 5 milhões", "ganhou cinco milhões de reais"),
    ("Portuguese", "ganhou R$ 1 milhão", "ganhou um milhão de reais"),
    ("Portuguese", "ganhou R$ 1,5 milhão", "ganhou um vírgula cinco milhão de reais"),
    ("Portuguese", "R$ 2,3 bilhões de reais", "dois vírgula três bilhões de reais"),
    ("Portuguese", "R$ 1,5 mil", "um vírgula cinco mil reais"),
    ("Portuguese", "custa R$ 1,5", "custa R$ 1,5"),
    # Exact even where a float would round the last digit.
    ("Portuguese", "R$ 300.000.000,000003 mil",
     "trezentos milhões vírgula zero zero zero zero zero três mil reais"),
    ("Portuguese", "ganhou R$ 3 bilhões", "ganhou três bilhões de reais"),
    ("Portuguese", "ganhou R$ 1.500 milhões", "ganhou mil e quinhentos milhões de reais"),
    ("Portuguese", "custa R$ 2 mil", "custa dois mil reais"),
    ("Portuguese", "custa R$ 1 mil", "custa mil reais"),
    ("Portuguese", "custa R$ 2 Mil", "custa dois Mil reais"),
    ("Portuguese", "ganhou R$ 5 milhões de reais", "ganhou cinco milhões de reais"),
    ("Portuguese", "custa R$ 10 mil reais", "custa dez mil reais"),
    ("Portuguese", "ganhou R$ 5\nmilhões", "ganhou cinco milhões de reais"),
    ("Portuguese", "R$ 5 milhões-R$ 10 milhões", "cinco milhões de reais-dez milhões de reais"),
    ("Portuguese", "ganhou R$ 5 milhões\nreais", "ganhou cinco milhões de reais"),
    ("Portuguese", "R$ 5\nMil coisas", "cinco reais\nMil coisas"),
    ("Portuguese", "ganhou R$ 5 milhões de\nreais", "ganhou cinco milhões de reais"),
    ("Portuguese", "ganhou R$ 5 milhões de\r\nreais", "ganhou cinco milhões de reais"),
    ("English", "worth $5\r\nmillion\r\ndollars today", "worth five million dollars today"),
    ("English", "Ticket: $5\r\nMillion Dollar Baby", "Ticket: five dollars\nMillion Dollar Baby"),
    ("Portuguese", "R$ 5-10 milhões", "R$ 5-10 milhões"),
    ("pt-BR", "reunião às 14h30", "reunião às catorze e trinta"),
    ("pt-PT", "O orçamento ficou em R$ 1.250,00", "O orçamento ficou em mil duzentos e cinquenta reais"),
    ("French", "il a 42 chats", "il a quarante-deux chats"),
    ("French", "Mme Dupont arrive", "Madame Dupont arrive"),
    # Numbers around a space-grouped amount still speak; the group itself
    # keeps its digits.
    ("French", "2 colis de 1 234 pièces", "deux colis de 1 234 pièces"),
    # A year is not a leading group: four digits never start one.
    ("French", "en 2024 500 personnes", "en deux mille vingt-quatre cinq cents personnes"),
    # Narrow and no-break spaces (what French keyboards and word processors
    # insert) collapse to a plain space, and the group stays whole.
    ("French", "soit 1\u202f234\u00a0567 euros", "soit 1 234 567 euros"),
    ("English", "It costs £12\u00a0000", "It costs £12 000"),
    # English keeps reading separate numbers: "2 100" is not a group there.
    ("English", "room 2 100 meters away", "room two one hundred meters away"),
    ("Russian", "у меня 42 кота", "у меня сорок два кота"),
    # Malayalam: no num2words locale, so these go through number_words_ml.
    ("Malayalam", "എനിക്ക് 5 പൂച്ചകൾ", "എനിക്ക് അഞ്ച് പൂച്ചകൾ"),
    ("Malayalam", "വീട് നമ്പർ 21", "വീട് നമ്പർ ഇരുപത്തിയൊന്ന്"),
    ("Malayalam", "ആകെ 150 പേർ", "ആകെ നൂറ്റിയൻപത് പേർ"),
    ("Malayalam", "വർഷം 2026 ആണ്", "വർഷം രണ്ടായിരത്തി ഇരുപത്തിയാറ് ആണ്"),
    ("Malayalam", "വില 150000 ആണ്", "വില ഒരു ലക്ഷത്തി അൻപതിനായിരം ആണ്"),
    ("Malayalam", "വില 100000 ആണ്", "വില ഒരു ലക്ഷം ആണ്"),
    ("Malayalam", "ഫലം 50% ആണ്", "ഫലം അൻപത് ശതമാനം ആണ്"),
    ("Malayalam", "അളവ് 3.14 ആണ്", "അളവ് മൂന്ന് ദശാംശം ഒന്ന് നാല് ആണ്"),
    ("ml", "എനിക്ക് 5 പൂച്ചകൾ", "എനിക്ക് അഞ്ച് പൂച്ചകൾ"),
    ("ml-IN", "എനിക്ക് 5 പൂച്ചകൾ", "എനിക്ക് അഞ്ച് പൂച്ചകൾ"),
    ("Malayalam", "[pause 300ms] 7 പേർ", "[pause 300ms] ഏഴ് പേർ"),
    ("Malayalam", "[voice:A3] 7 പേർ", "[voice:A3] ഏഴ് പേർ"),
    ("Malayalam", "എനിക്ക് ൫ പൂച്ചകൾ", "എനിക്ക് അഞ്ച് പൂച്ചകൾ"),
    # Urdu goes through the native verbalizer too (num2words has no ur
    # locale): an irregular 0-99 table, سو / ہزار / لاکھ, and 1100-1999 read in
    # hundreds the way Urdu speakers say years ("انیس سو چھپن", not the
    # "انیس سو سپنس" OmniVoice produced from raw digits).
    ("Urdu", "سن 1956 میں 10 لوگ", "سن انیس سو چھپن میں دس لوگ"),
    ("Urdu", "عمر 55 سال", "عمر پچپن سال"),
    ("Bengali", "২০২৬ সালে ১৫০ জন", "দুই হাজার ছাব্বিশ সালে একশো পঞ্চাশ জন"),
    ("Bangla", "১৯৭১ সালের ১৬ই ডিসেম্বর", "উনিশশো একাত্তর সালের ষোলোই ডিসেম্বর"),
    ("bn-BD", "3.5 কেজি, ৫০% ছাড়", "তিন দশমিক পাঁচ কেজি, পঞ্চাশ শতাংশ ছাড়"),
    ("Urdu", "قیمت 150 روپے", "قیمت ایک سو پچاس روپے"),
    ("Urdu", "سال 2026 میں", "سال دو ہزار چھبیس میں"),
    ("Urdu", "سال 2000 تک", "سال دو ہزار تک"),
    ("Urdu", "1000 لوگ", "ایک ہزار لوگ"),
    ("Urdu", "150000 روپے", "ایک لاکھ پچاس ہزار روپے"),
    ("Urdu", "تقریباً 50%", "تقریباً پچاس فیصد"),
    ("Urdu", "3.5 کلومیٹر", "تین اعشاریہ پانچ کلومیٹر"),
    ("ur", "عمر 55 سال", "عمر پچپن سال"),
    ("ur-PK", "عمر 55 سال", "عمر پچپن سال"),
    ("Urdu", "[pause 300ms] 42 [voice:Ali]", "[pause 300ms] بیالیس [voice:Ali]"),
    # Urdu (Extended Arabic-Indic) digits are digits too.
    ("Urdu", "سن ۱۹۵۶ میں", "سن انیس سو چھپن میں"),
    # Tilde between two numbers is spoken instead of being swallowed.
    ("Korean", "사과 3~5개 주세요", "사과 3에서 5개 주세요"),
    ("Korean", "가격은 1000~2000원입니다", "가격은 1000에서 2000원입니다"),
    ("ko", "기온 -5 ~ 3도", "기온 -5에서 3도"),
    ("Japanese", "参加者は10\u301c20人", "参加者は10から20人"),
    ("Japanese", "気温は15\uff5e25度", "気温は15から25度"),
    ("Chinese", "需要3\uff5e4天", "需要3到4天"),
    ("English", "Open 20~30 minutes", "Open twenty to thirty minutes"),
    ("ko", "[pause 300ms] 1.5~2.5배", "[pause 300ms] 1.5에서 2.5배"),
    # Universal safety filters (language-independent)
    (None, "hello\u200b \u200dworld", "hello \u200dworld"),
    (None, "too   many\t spaces", "too many spaces"),
    (None, "wow!!!!!!!!", "wow!!!"),
    (None, "wait.........", "wait..."),
    (None, "a�b", "ab"),
    (None, "Tom &amp; Jerry", "Tom & Jerry"),
    (None, "one&nbsp;space", "one space"),
    # Markdown emphasis delimiters are stripped, not spoken (#3197)
    ("English", "Say **bold** word", "Say bold word"),
    ("English", "Say __bold__ word", "Say bold word"),
    ("English", "Say *italic* word", "Say italic word"),
    ("English", "Say _italic_ word", "Say italic word"),
    ("English", "**bold** and **more** here", "bold and more here"),
    # Digits still verbalize around a surviving arithmetic asterisk
    ("English", "2 * 3 = 6", "two * three = six"),
    ("English", "2 * 3 * 4 equals", "two * three * four equals"),
    # Emphasis spans soft line breaks
    ("English", "Say **first line\nsecond line** now", "Say first line\nsecond line now"),
    # Emphasis around a speech control strips; the control survives
    ("English", "**Hello [pause 300ms] world**", "Hello [pause 300ms] world"),
    # Asterisks open inside words (CommonMark); underscores do not
    ("English", "un**believ**able now", "unbelievable now"),
    ("English", "pre*fix* this", "prefix this"),
    ("English", "___bold___ here", "bold here"),
    # Nested spans resolve fully, so a second pass is a no-op
    ("English", "**outer **inner** outer**", "outer inner outer"),
    # Escaped markers are literal text and stay put
    (None, "\\*literal\\* word", "\\*literal\\* word"),
    # Removing markers must not leave punctuation above the repeat cap
    (None, "wow!*!*!*!*!", "wow!!!"),
]


@pytest.mark.parametrize("language,raw,expected", _CHANGE_CASES)
def test_normalizes(language, raw, expected):
    assert normalize_text(raw, language) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        # Non-asterisk outputs match upstream main.
        ("R$ 5 250ml", "cinco reais 250ml"),
        ("R$ 5,00 100 unidades", "cinco reais cem unidades"),
        ("R$ 5 250/ano", "cinco reais 250/ano"),
        ("R$ 5 2024", "cinco reais dois mil e vinte e quatro"),
        ("R$ 1 250", "mil, duzentos e cinquenta reais"),
        # A complete grouped amount glued to an asterisk stays untouched.
        ("R$ 1 250*3", "R$ 1 250*3"),
        # ... with cents or more groups too, never just its first groups.
        ("R$ 1 250,00*3", "R$ 1 250,00*3"),
        ("R$ 1 250 300*3", "R$ 1 250 300*3"),
        ("R$ 1 250 000*3", "R$ 1 250 000*3"),
        ("R$ 1 250 000,00*3", "R$ 1 250 000,00*3"),
        # An ungrouped amount does not take the next number as its group.
        ("R$ 1250 300*3", "mil, duzentos e cinquenta reais 300*3"),
    ],
)
def test_brl_currency_boundary_cases_are_idempotent(raw, expected):
    first = normalize_text(raw, "Portuguese")
    second = normalize_text(first, "Portuguese")
    assert (first, second) == (expected, expected)


@pytest.mark.parametrize(
    "language,raw",
    [("English", "a $5 million-year-old fossil"), ("Portuguese", "um R$ 5 milhões-recorde")],
)
def test_currency_scale_word_in_a_hyphenated_compound_stays_put(language, raw):
    # The scale word belongs to the compound, so it is not moved before the unit.
    out = normalize_text(raw, language)
    assert "million-year-old" in out or "milhões-recorde" in out


def test_unsafe_control_filter_has_exact_boundaries():
    """Delete the security control set without widening into adjacent text."""
    expected_codepoints = {
        *range(0x00, 0x09),
        0x0B,
        0x0C,
        *range(0x0E, 0x20),
        *range(0x7F, 0xA0),
        0x200B,
        0x200E,
        0x200F,
        *range(0x202A, 0x202F),
        *range(0x2060, 0x2065),
        0xFEFF,
        0xFFFD,
    }
    unsafe = "".join(map(chr, sorted(expected_codepoints)))
    assert text_normalization._strip_unsafe_controls(unsafe) == ""

    # Tabs/newlines/carriage returns and code points immediately outside each
    # security range remain available to the later whitespace/text passes.
    allowed_boundaries = "\t\n\r ~\u00a0\u200a\u2010\u2029\u202f\u205f\u2065\ufefe\ufffc\ufffe"
    assert text_normalization._strip_unsafe_controls(allowed_boundaries) == allowed_boundaries
    assert text_normalization._UNSAFE_CONTROL_CODEPOINTS == expected_codepoints


# ── Table-driven: conservatism — text that must NOT change ───────────────────

_UNCHANGED_CASES = [
    # (language, input) — ambiguous constructs keep their digits/shape
    ("English", "version v2 shipped"),          # digit glued to a letter
    ("English", "order 1,000 units"),           # thousands separator: ambiguous
    ("English", "The crowd was 10 000 strong."),  # space-grouped: zeros never start a number
    ("English", "up 12 000% on the year"),
    ("English", "worth 12 345 000 dollars"),    # the whole run, not just "345 000"
    ("English", "only 5 000 left of 12 345 000"),
    ("English", "worth 1 000 000 dollars"),
    ("English", "It costs $1,000."),            # a dollar amount with a separator
    ("English", "It costs $5.5."),              # one decimal digit: not cents
    # A number is not split from the currency sign in front of it.
    ("English", "It costs £1,000."),
    ("English", "It costs £5.5."),
    # Space-grouped amounts stay whole, like "10 000" does.
    ("English", "It costs $1 000."),
    ("English", "It costs £1 000."),
    ("English", "It costs €12 345 000 now"),
    ("English", "It costs €1 000.50."),
    # Behind a currency sign that holds for any last group, not only "000".
    ("English", "It costs $1 250."),
    ("English", "It costs £1 234 567 now"),
    ("English", "It costs €12 345.50 now"),
    ("English", "a ₹250 fare"),
    ("English", "a ₹1 250 fare"),
    ("English", "a ₩12 000 345 fare"),
    ("English", "a ₹1 250.50 fare"),
    ("English", "a £5-note"),
    ("Dutch", "Het kost €5."),
    ("German", "nur €20 heute"),
    ("Turkish", "sadece ₺50"),
    ("English", "pages 3-5 tonight"),           # range
    ("English", "agent 007 reporting"),         # leading-zero code
    ("English", "see 3.5.1 in the docs"),       # version string
    ("English", "call 5551234567 now"),         # 7+ digits: an ID, not a number
    ("English", "12:34:56 elapsed"),            # H:MM:SS duration, not a time
    ("Portuguese", "código R$ 007"),            # leading-zero code
    ("Portuguese", "duração 14:30:00"),         # H:MM:SS duration, not a time
    ("English", "O orçamento ficou em R$ 1.250,00"),  # Portuguese currency not spoken in English
    ("English", "the ratio is 1/2 there"),      # fraction: ambiguous
    ("English", "MP3 files and A4 paper"),      # alphanumeric tokens
    ("English", "I met her. I agree."),         # "I" is a pronoun, not a numeral
    ("English", "Chapter II and III stand"),    # roman numerals out of scope
    ("English", "on Elm St. tonight"),          # street suffix: no name follows
    ("English", "I said no. Fine."),            # the word "no.", not "number"
    ("English", "down main st. Anyway"),        # lowercase "st." is not Saint
    ("German", "es kostet 3,5 Euro"),           # decimal comma: ambiguous
    # A period before three digits is a thousands group where the decimal
    # mark is a comma: kept as written, like "1,000" in English (it used to
    # read as 1.0, 2.5 and 12.5).
    ("German", "über 10.000 Menschen"),
    ("German", "Preis 2.500 Euro"),
    ("German", "etwa 12.500%"),                  # the percent rule shares it
    ("Spanish", "más de 1.000 personas"),
    ("French", "plus de 1.000 personnes"),
    # Where a period also writes clock times and dates, those stay as written
    # (they used to read as "fünfzehn Komma drei null Uhr").
    ("German", "Der Zug fährt um 15.30 Uhr."),
    ("German", "Offen von 1.00 bis 23.59 Uhr oder bis 24.00 Uhr"),
    ("German", "Vom 24.12. bis 31.01. geschlossen"),
    ("German", "Stand 12.2026, Archiv von 1.1900 bis 12.2099"),
    ("German", "Am 1.5. ist frei."),             # one-digit month
    ("Finnish", "Vappu on 1.5. klo 9.05."),
    ("Norwegian", "Stengt fra 1.5. kl. 15.30."),
    ("Danish", "Toget går kl. 15.30."),
    ("Swedish", "Tåget går kl. 15.30."),
    ("Dutch", "De trein vertrekt om 15.30 uur."),
    ("Italian", "Il treno parte alle 15.30."),
    ("Spanish", "El tren sale a las 15.30."),
    ("Indonesian", "Kereta berangkat pukul 15.30."),
    ("Czech", "Vlak jede v 15.30."),
    ("Hungarian", "A vonat 15.30 órakor indul."),
    ("Polish", "Pociąg odjeżdża 24.12 o 15.30."),
    ("Romanian", "Trenul pleacă pe 24.12 la ora 15.30."),
    ("Russian", "Поезд отходит 24.12 в 15.30."),
    ("Ukrainian", "Потяг відходить 24.12 о 15.30."),
    # "3. Mai" is an ordinal date where a period marks ordinals; its spoken
    # form inflects ("am dritten", "der dritte"), so the day stays as
    # written for the engine. The integer rule used to speak the cardinal
    # and leave the period behind as a sentence break ("drei. Mai").
    ("German", "Am 3. Mai"),
    ("German", "Der 1. Januar ist frei."),
    ("German", "am 21. dezember"),
    ("German", "Am 3. Mrz. und am 5. Jun."),      # abbreviated months
    ("German", "Am 3. Mär. geschlossen"),
    ("German", "bis 1. Jul. offen"),
    ("Danish", "Den 3. maj"),
    ("Norwegian", "Den 17. mai"),
    ("Finnish", "3. toukokuuta"),
    ("Czech", "3. května"),
    ("Polish", "3. maja"),
    # A space between a 1-3 digit group and 3-digit groups is the other
    # thousands separator in those locales ("1 234", "10 000"): kept whole,
    # digits and all. The integer rule used to read the leading group on
    # its own ("un 234,5", "dix 000 habitants").
    ("French", "Il a 1 234,5 euros."),
    ("French", "Population : 10 000 habitants."),
    ("German", "Das sind 1 234 Euro."),
    ("Russian", "Это 1 234 рубля."),
    ("French", "soit 12 500% du total"),         # the percent rule shares it
    ("French", "soit 1 234 % du total"),
    ("French", "une baisse de -1 234% du total"),  # a sign stays on the run
    ("French", "soit -12 500 euros"),
    # Malayalam / native-digit boundaries: all stay as written.
    ("Malayalam", "വില 1,000 ആണ്"),
    ("Malayalam", "പേജ് 3-5 കാണുക"),
    ("Malayalam", "കോഡ് 007 ആണ്"),
    ("Malayalam", "കോഡ് ൦൦൭ ആണ്"),
    ("Malayalam", "ഐഡി 1234567 ആണ്"),
    ("Malayalam", "[pause 300ms]"),
    ("Malayalam", "[voice:A3]"),
    ("Malayalam", "5ാം ദിവസം"),            # vowel sign glued after the digits
    ("Malayalam", "ക്5 ദിവസം"),             # virama glued before the digits
    ("Malayalam", "ദിവസം5 കഴിഞ്ഞു"),         # consonant + digits word
    # Urdu native path keeps the same conservative boundaries
    ("Urdu", "1,000 روپے"),                       # thousands separator
    ("Urdu", "صفحہ 3-5 پڑھیں"),                   # range
    ("Urdu", "کوڈ 007"),                          # leading-zero code
    ("Urdu", "کوڈ ۰۰۷"),                          # native leading-zero code
    ("Urdu", "1234567 نمبر"),                     # 7+ digits: an ID
    ("Urdu", "ورژن 3.5.1"),                       # version string
    # Arabic num2words must preserve zero-prefixed identifiers.
    ("ar", "رقم الطلب ٠٠٤٢ محفوظ"),
    # Digit-range rule: only a clean tilde between two numbers is rewritten.
    ("Korean", "서울-부산 3-5일 걸려요"),         # hyphen is never a range mark
    ("Korean", "마감일은 2025-03-14 입니다"),     # ISO date
    ("Korean", "전화 010-1234-5678 로 연락"),    # phone-shaped
    ("Korean", "모델 AB12~34CD 재고"),            # letters touching the digits
    ("Korean", "1~2~3 순서"),                    # malformed chain
    ("Japanese", "また明日~"),                    # trailing tilde, no digits
    ("Vietnamese", "Khoảng 20~30 người"),        # no verified form
    (None, "about 20~30 people"),
    # Unsupported languages keep every digit (num2words unmapped)
    ("Japanese", "42 cats and 3.5 stars at 3:30"),
    ("Thai", "42 cats"),
    ("Chinese", "42 cats"),
    ("Korean", "42 cats"),
    # Vietnamese keeps every digit (#1139): num2words' vi cardinals misuse
    # "lẻ" for 2001-2099 and vi has no year form, so years read wrong — the
    # engine pronounces Vietnamese digits natively. Display name AND ISO code
    # must behave identically (the name used to bypass the vetted-locale gate).
    ("Vietnamese", "Sinh năm 1995, gặp lại năm 2024"),
    ("Vietnamese", "Các năm 2008, 2010 và 2025"),
    ("vi", "Sinh năm 1995, gặp lại năm 2024"),
    ("vi-VN", "42 con mèo"),
    (None, "42 cats"),                          # no language pin → no digits pass
    ("Auto", "42 cats"),
    # Bracket grammar is never rewritten
    ("English", "[pause 300ms] then [rate 0.9] speech [voice:Alice]"),
    ("English", "[[term|5]] stays bracket-managed"),
    # Unpaired markers and non-delimiter uses survive (#3197)
    ("English", "use snake_case names"),
    ("English", "foo__bar__baz here"),
    ("English", "имя_файла_здесь test"),
    ("English", "a lone * stays"),
    # Unspaced arithmetic keeps its multiplication signs
    (None, "2*3*4 and 10**2"),
    # ... even where digits would verbalize. A number glued to a surviving
    # `*` must stay as written: verbalizing it emits "<word>*<word>", which a
    # second pass reads as intraword emphasis and strips ("two*three*four" ->
    # "twothreefour"), breaking the idempotency contract the module docstring
    # promises. Same glued-expressions-stay-unchanged rule as "1/2", "3-5".
    ("English", "2*3*4 and 10**2"),
    ("English", "The answer is 2*3*4."),
    ("English", "a 3rd*place finish"),
    ("English", "50%* growth"),
    ("English", "pay $5*3"),
    ("English", "12:30* midnight"),
    ("Portuguese", "2*1:01*3"),
    ("Portuguese", "2*R$ 5"),
    ("Portuguese", "R$ 1 250*3"),
    ("English", "[**bold**] markers inside brackets stay untouched"),
    # Plain text is byte-identical
    ("English", "The quick brown fox jumps."),
    (None, "already clean text"),
]


@pytest.mark.parametrize("language,raw", _UNCHANGED_CASES)
def test_leaves_unchanged(language, raw):
    assert normalize_text(raw, language) == raw


def test_full_name_lookup_gated_by_vetted_set():
    """#1139 recurrence guard: the display-name path must never bypass
    _NUM2WORDS_LANGS. "Vietnamese" used to resolve straight to "vi" (numbers
    mangled) while "vi" itself would have been rejected — the two spellings of
    one language behaved differently. Every resolvable display name must land
    inside the vetted set, or resolve to None."""
    from services.text_normalization import (
        _FULL_NAME_TO_CODE,
        _NUM2WORDS_LANGS,
        _num2words_lang,
    )
    for name in _FULL_NAME_TO_CODE:
        code = _num2words_lang(name)
        assert code is None or code in _NUM2WORDS_LANGS, name
    # And the reported case specifically: both spellings resolve to "leave
    # digits alone".
    assert _num2words_lang("Vietnamese") is None
    assert _num2words_lang("vi") is None


def test_cjk_passthrough_untouched():
    # CJK sentences (incl. CJK punctuation and full-width forms) pass through
    # the safety filters untouched — no punctuation stripped, no words injected.
    # Functional CJK test fixture: tests/ is allowlisted in
    # tests/test_no_hardcoded_cjk.py.
    cases = [
        "今日は3時30分に会いましょう。よろしく！",
        "我有42只猫，真的！？……",
        "안녕하세요. 42마리의 고양이가 있어요!",
    ]
    for s in cases:
        assert normalize_text(s, "Japanese") == s
        assert normalize_text(s, None) == s


def test_malayalam_cardinal_covers_whole_range():
    from services import number_words_ml

    for n in range(1_000_000):
        words = number_words_ml.cardinal(n)
        assert words
        assert not any(ch.isdigit() for ch in words)
        assert "\u200d" not in words and "\u200c" not in words


def test_malayalam_cardinal_rejects_bad_input():
    from services import number_words_ml

    for bad in (-1, 1_000_000):
        with pytest.raises(ValueError):
            number_words_ml.cardinal(bad)
    for bad in (True, 1.5, "3"):
        with pytest.raises(TypeError):
            number_words_ml.cardinal(bad)


def test_native_language_resolution():
    assert text_normalization._native_lang("Malayalam") == "ml"
    assert text_normalization._native_lang("ml-IN") == "ml"
    assert text_normalization._native_lang("English") is None
    assert text_normalization._num2words_lang("Malayalam") is None
    assert text_normalization._num2words_lang("ml") is None


def test_urdu_cardinal_spells_every_supported_integer():
    """Every supported Urdu cardinal is words-only and uses Urdu glyphs."""
    from services import number_words_ur

    arabic_lookalikes = {"\u064a", "\u0643", "\u0647", "\u0649"}
    failures = []
    for number in range(1_000_000):
        words = number_words_ur.cardinal(number)
        if (
            not words
            or any(character.isdigit() for character in words)
            or arabic_lookalikes.intersection(words)
        ):
            failures.append((number, words))
    assert failures == []


@pytest.mark.parametrize("n,expected", [
    (0, "صفر"), (19, "انیس"), (29, "انتیس"), (49, "انچاس"), (55, "پچپن"),
    (56, "چھپن"), (59, "انسٹھ"), (69, "انہتر"), (79, "اناسی"), (89, "نواسی"),
    (99, "ننانوے"), (100, "ایک سو"), (999, "نو سو ننانوے"),
    (1001, "ایک ہزار ایک"), (1099, "ایک ہزار ننانوے"),
    (1100, "گیارہ سو"), (1947, "انیس سو سینتالیس"), (1999, "انیس سو ننانوے"),
    (2001, "دو ہزار ایک"), (10_500, "دس ہزار پانچ سو"),
    (100_000, "ایک لاکھ"), (101_956, "ایک لاکھ ایک ہزار نو سو چھپن"),
    (999_999, "نو لاکھ ننانوے ہزار نو سو ننانوے"),
])
def test_urdu_cardinal_spot_checks(n, expected):
    from services import number_words_ur as ur
    assert ur.cardinal(n) == expected


def test_urdu_decimal_and_percent():
    from services import number_words_ur as ur
    assert ur.decimal(0, "05") == "صفر اعشاریہ صفر پانچ"
    assert ur.percent("2.5") == "دو اعشاریہ پانچ فیصد"
    assert ur.percent("100") == "ایک سو فیصد"


def test_urdu_language_is_outside_num2words_gate():
    """ur resolves to the native path, never to num2words (no ur locale)."""
    from services.text_normalization import _native_lang, _num2words_lang
    assert _num2words_lang("Urdu") is None
    assert _num2words_lang("ur") is None
    assert _native_lang("Urdu") == "ur"
    assert _native_lang("ur-PK") == "ur"


def test_urdu_normalize_for_tts_leaves_no_digits():
    # Resolved at run time: other suites purge and reload services.* modules.
    from services.text_normalization import normalize_for_tts

    out = normalize_for_tts("سن 1956 میں 10 لوگ", "ur")
    assert out == "سن انیس سو چھپن میں دس لوگ"
    assert not any(ch.isdigit() for ch in out)


# ── Idempotency: f(f(x)) == f(x) for every table case ───────────────────────

@pytest.mark.parametrize(
    "language,raw",
    [(lang, raw) for lang, raw, _ in _CHANGE_CASES]
    + [(lang, raw) for lang, raw in _UNCHANGED_CASES],
)
def test_idempotent(language, raw):
    once = normalize_text(raw, language)
    assert normalize_text(once, language) == once


def test_idempotent_double_encoded_entity():
    # "&amp;nbsp;" must not decode one layer per pass.
    once = normalize_text("bad &amp;nbsp; soup", None)
    assert normalize_text(once, None) == once


def test_many_unmatched_openers_stay_fast_and_untouched():
    """Linear scan (#3205 P1): 25k unmatched ``**`` openers must not stall
    synthesis. The lazy-regex version took ~16 s here; the scanner takes ms.
    The 10 s bound has 700x headroom and only trips on quadratic blowup."""
    import time
    from services.text_normalization import _strip_markdown_emphasis
    raw = "**a " * 25000
    start = time.thread_time()
    assert _strip_markdown_emphasis(raw) == raw
    assert time.thread_time() - start < 10


def test_many_matched_pairs_stay_fast():
    """One-join assembly (#3205 P1): per-span string rebuilds are quadratic
    on matched pairs (~22 s at this size); retained-slice join takes ms."""
    import time
    from services.text_normalization import _strip_markdown_emphasis
    raw = "**a** " * 300000
    start = time.thread_time()
    assert _strip_markdown_emphasis(raw) == "a " * 300000
    assert time.thread_time() - start < 10


@pytest.mark.parametrize("raw", ["__**__**" * 25000, "[pause 300ms] x " * 20000])
def test_long_runs_and_many_controls_stay_fast(raw):
    """Run bounds are saved at tokenization and bracket spans restore in one
    pass; per-token run rescans and per-span replaces were quadratic (#3205)."""
    import time
    from services.text_normalization import _strip_markdown_emphasis
    start = time.thread_time()
    _strip_markdown_emphasis(raw)
    assert time.thread_time() - start < 10


def test_long_run_of_three_digit_numbers_stays_fast():
    """A run of 3-digit groups without "000" was rescanned from each group, so
    this text took over 20 s. The 10 s bound only trips on quadratic blowup."""
    import time
    raw = "123 " * 25000
    start = time.thread_time()
    assert normalize_text(raw, "English").split(" one ")[0] == "one hundred and twenty-three"
    assert time.thread_time() - start < 10


def test_space_group_ends_at_the_last_000_of_a_longer_run():
    assert normalize_text("123 456 000 123 456", "English") == (
        "123 456 000 one hundred and twenty-three four hundred and fifty-six")


# ── Toggle: default ON + env override ────────────────────────────────────────

@pytest.mark.parametrize("language,raw,expected", [
    ("French", "le 1 mai 2024", "le premier mai deux mille vingt-quatre"),
    ("French", "Le 1er août.", "Le premier août."),
    ("French", "du 1 au 3 mai", "du premier au trois mai"),
    ("French", "les 1er et 2 mai", "les premier et deux mai"),
    ("Italian", "il 1 maggio", "il primo maggio"),
    ("Italian", "il 1° Maggio", "il primo Maggio"),
    ("Italian", "1º gennaio", "primo gennaio"),
    ("Italian", "dal 1 al 31 maggio", "dal primo al trentuno maggio"),
    ("Portuguese", "em 1 de maio", "em primeiro de maio"),
    ("Portuguese (Brazil)", "1º de janeiro", "primeiro de janeiro"),
    ("Portuguese", "de 1 a 5 de maio", "de primeiro a cinco de maio"),
    # The other days, and a 1 that is not a day, stay cardinal.
    ("Portuguese", "2 de maio", "dois de maio"),
    ("Portuguese", "1 de cada", "um de cada"),
    ("French", "le 11 mai", "le onze mai"),
    ("French", "le 21 mai", "le vingt et un mai"),
    ("French", "1 maison", "un maison"),
    ("French", "Chapitre 1\nMars approche", "Chapitre un\nMars approche"),
    ("Italian", "il 2 maggio", "il due maggio"),
    ("Italian", "l'1 maggio", "l'uno maggio"),
    ("Spanish", "el 1 de mayo", "el uno de mayo"),
    # Not a standalone number.
    ("French", "3.1 mai", "trois virgule un mai"),
    ("French", "1/1 mai", "1/1 mai"),
    ("French", "[voice:1 mai]", "[voice:1 mai]"),
])
def test_first_of_the_month_is_an_ordinal(language, raw, expected):
    once = normalize_text(raw, language)
    assert once == expected
    assert normalize_text(once, language) == once


@pytest.mark.parametrize("language,raw,expected", [
    # A period before the mark used to be left behind ("uno.º lugar").
    ("Spanish", "quedó en 1.º lugar", "quedó en primer lugar"),
    ("Spanish", "1.º, 2.º y 3.º.", "primero, segundo y tercero."),
    ("Spanish", "la 2.ª vez", "la segunda vez"),
    ("Spanish", "la 21ª edición", "la vigésima primera edición"),
    ("Spanish", "el 1.er piso y el 3er año", "el primer piso y el tercer año"),
    ("Spanish", "en 1.º Lugar y 1º LUGAR", "en primer Lugar y primer LUGAR"),
    ("Spanish", "el 1.º libro y el 23.º día", "el primer libro y el vigésimo tercer día"),
    ("Spanish", "el 2.º libro", "el segundo libro"),
    ("Spanish", "el 1.º de mayo", "el primero de mayo"),
    ("Spanish", "quedó 1.º ayer", "quedó primero ayer"),
    ("Spanish", "el 1.º que llega", "el primero que llega"),
    ("Spanish", "11.º, 12.ª y 42.º", "undécimo, duodécima y cuadragésimo segundo"),
    ("Portuguese", "em 1º lugar", "em primeiro lugar"),
    ("Portuguese", "o 4.º andar", "o quarto andar"),
    ("Portuguese", "a 22ª vez", "a vigésima segunda vez"),
    ("Portuguese", "1.º de maio", "primeiro de maio"),
    ("Portuguese", "de 2ª a 6ª", "de segunda a sexta"),
    ("Italian", "in 1ª classe", "in prima classe"),
    ("Italian", "la 23.ª volta", "la ventitreesima volta"),
    ("Italian", "al 1° posto", "al primo posto"),
    # "3ª" is a weekday or an ordinal in Portuguese.
    ("Portuguese", "a 3ª vez", "a terceira vez"),
    ("Portuguese", "na 3ª-feira", "na terça-feira"),
    ("Portuguese", "na 3ª feira", "na terça feira"),
    ("Portuguese", "na 3ª-FEIRA e na 5ª-Feira", "na terça-FEIRA e na quinta-Feira"),
    ("Portuguese", "em 1º Lugar", "em primeiro Lugar"),
    ("Italian", "al 1° Posto", "al primo Posto"),
    ("Portuguese", "toda 3ª.", "toda 3ª."),
    ("Portuguese", "na 3ª que vem", "na 3ª que vem"),
    ("Portuguese", "na 3ª passada", "na 3ª passada"),
    # "º" and "°" without a period may be degrees.
    ("Spanish", "a 30º a la sombra", "a 30º a la sombra"),
    ("Portuguese", "faz 20º C", "faz 20º C"),
    ("Italian", "gira di 90º", "gira di 90º"),
    # Forms with no vetted word keep the whole token, not "cien.º".
    ("Spanish", "el 100.º", "el 100.º"),
    ("Spanish", "el 2.er", "el 2.er"),
    ("Spanish", "05.º", "05.º"),
    ("Spanish", "-1.º", "-1.º"),
    ("Spanish", "1.º,2.º", "1.º,2.º"),
    ("Spanish", "del 1.º-2.º", "del 1.º-2.º"),
    ("Spanish", "del 1.º–2.º", "del 1.º–2.º"),
    ("Spanish", "del 1.º– 2.º", "del 1.º– 2.º"),
    ("Spanish", "del 1.º -2.º", "del 1.º -2.º"),
    ("Spanish", "1.º–2° lugar", "1.º–2° lugar"),
    ("Portuguese", "da 1ª- 2ª", "da 1ª- 2ª"),
    ("Italian", "2.º–1º maggio", "2.º–1º maggio"),
    ("Italian", "2.º–1 maggio", "2.º–1 maggio"),
    ("Portuguese", "2.º-1 de maio", "2.º-1 de maio"),
    # A wrapped line continues the sentence; a capital starts a new one.
    ("Spanish", "el 1.º\npiso", "el primer\npiso"),
    ("Spanish", "quedó 1.º\nPiso dos", "quedó primero\nPiso dos"),
    ("Spanish", "del 1.º – 2.º", "del primero – segundo"),
    ("Spanish", "quedó 1.º - 2.ª vez", "quedó primero - segunda vez"),
    ("Spanish", "[voice:1.º] 1.º", "[voice:1.º] primero"),
])
def test_marked_ordinals(language, raw, expected):
    once = normalize_text(raw, language)
    assert once == expected
    assert normalize_text(once, language) == once


@pytest.mark.parametrize("line_break", ["\n", "\r\n", "\r", "\x0b", "\x0c", "\x85", "\u2028", "\u2029"])
def test_every_line_break_separates_a_heading_from_the_next_line(line_break):
    raw = f"Chapitre 1{line_break}Mars approche"
    assert normalize_text(raw, "French") == "Chapitre un\nMars approche"


def test_enabled_by_default(monkeypatch):
    monkeypatch.delenv(text_normalization.ENV_VAR, raising=False)
    assert normalization_enabled() is True
    assert normalize_for_tts("I have 2 cats", "English") == "I have two cats"


def test_never_written_pref_does_not_toggle_normalization(monkeypatch):
    """Only the env var switches it off; no Settings surface writes a pref."""
    monkeypatch.delenv(text_normalization.ENV_VAR, raising=False)
    import core.prefs as prefs_mod
    monkeypatch.setattr(prefs_mod, "get", lambda key, default=None: False)
    assert normalization_enabled() is True


def test_env_off_bypasses(monkeypatch):
    monkeypatch.setenv(text_normalization.ENV_VAR, "0")
    raw = "I have 2 cats"
    assert normalize_for_tts(raw, "English") == raw


def test_env_on_beats_pref_off(monkeypatch):
    monkeypatch.setenv(text_normalization.ENV_VAR, "1")
    import core.prefs as prefs_mod
    monkeypatch.setattr(prefs_mod, "get", lambda key, default=None: False)
    assert normalize_for_tts("I have 2 cats", "English") == "I have two cats"


def test_never_raises(monkeypatch):
    # A crash inside the normalizer must degrade to raw text, never break synth.
    monkeypatch.delenv(text_normalization.ENV_VAR, raising=False)
    monkeypatch.setattr(
        text_normalization, "normalize_text",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    assert normalize_for_tts("I have 2 cats", "English") == "I have 2 cats"


def test_empty_and_none_text():
    assert normalize_for_tts("", "English") == ""
    assert normalize_for_tts(None, "English") == ""
    assert normalize_text("", "English") == ""


# ── Ordering vs. the pronunciation dictionary ────────────────────────────────

def test_dictionary_operates_on_normalized_text():
    """Normalization runs FIRST: dictionary entries keyed on normalized words
    fire, and respellings are the final say (never re-normalized)."""
    from services.pronunciation import apply_pronunciation

    entries = [
        # Fires only if "2" was already normalized to "two".
        {"term": "two", "replacement": "TWO-OH", "type": "respelling",
         "language": "*", "enabled": 1},
        # A respelling that deliberately contains a digit must reach the
        # engine verbatim (normalization must NOT run after the dictionary).
        {"term": "cats", "replacement": "c4ts", "type": "respelling",
         "language": "*", "enabled": 1},
    ]
    normalized = normalize_text("I have 2 cats", "English")
    assert normalized == "I have two cats"
    out = apply_pronunciation(normalized, entries, "English")
    assert out == "I have TWO-OH c4ts"  # entry fired + digit respelling intact


# ── /generate integration: applied exactly once, before the dictionary ──────

def _tts_mod():
    """Resolve services.tts_backend at RUN time (same rationale as
    test_generate_engine.py — collection-time bindings can go stale)."""
    return importlib.import_module("services.tts_backend")


def _norm_mod():
    """Resolve services.text_normalization at RUN time so monkeypatches land
    on the same module object the routes import per-request."""
    return importlib.import_module("services.text_normalization")


def _make_fake_engine():
    class _FakeEngine(_tts_mod().TTSBackend):
        id = "fake-norm-engine"
        display_name = "Fake Norm Engine (test)"
        gpu_compat = ("cpu",)
        calls: list = []

        @property
        def sample_rate(self) -> int:
            return 24000

        @property
        def supported_languages(self) -> list[str]:
            return ["multi"]

        @classmethod
        def is_available(cls):
            return True, "ready"

        def generate(self, text, **kw) -> torch.Tensor:
            type(self).calls.append((text, kw))
            return torch.zeros(1, 24000)

    return _FakeEngine


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient
    from main import app
    return TestClient(app, client=("127.0.0.1", 50000))


@pytest.fixture()
def fake_engine(monkeypatch):
    fake = _make_fake_engine()
    monkeypatch.setitem(_tts_mod()._REGISTRY, "fake-norm-engine", fake)
    monkeypatch.delenv("OMNIVOICE_TTS_BACKEND", raising=False)
    return fake


def test_generate_applies_normalization_exactly_once(client, monkeypatch, fake_engine):
    monkeypatch.delenv(text_normalization.ENV_VAR, raising=False)
    norm_mod = _norm_mod()
    calls = []
    real = norm_mod.normalize_for_tts

    def spy(text, language=None):
        calls.append(text)
        return real(text, language)

    monkeypatch.setattr(norm_mod, "normalize_for_tts", spy)

    res = client.post("/generate", data={
        "text": "Dr. Smith has 2 cats", "language": "English",
        "engine": "fake-norm-engine", "seed": "42",
    })

    assert res.status_code == 200, res.text
    assert len(calls) == 1  # exactly once, at the choke point
    assert len(fake_engine.calls) == 1
    assert fake_engine.calls[0][0] == "Doctor Smith has two cats"


def test_generate_normalizes_before_dictionary(client, monkeypatch, fake_engine):
    """Route-level pin of the ordering: the DB dictionary sees normalized
    text, and its respellings are not re-normalized."""
    monkeypatch.delenv(text_normalization.ENV_VAR, raising=False)
    monkeypatch.delenv("OMNIVOICE_PRONUNCIATION", raising=False)
    pron_mod = importlib.import_module("services.pronunciation")
    monkeypatch.setattr(pron_mod, "load_entries_from_db", lambda: [
        {"term": "two", "replacement": "TWO-OH", "type": "respelling",
         "language": "*", "enabled": 1},
        {"term": "cats", "replacement": "c4ts", "type": "respelling",
         "language": "*", "enabled": 1},
    ])

    res = client.post("/generate", data={
        "text": "I have 2 cats", "language": "English",
        "engine": "fake-norm-engine", "seed": "42",
    })

    assert res.status_code == 200, res.text
    assert fake_engine.calls[-1][0] == "I have TWO-OH c4ts"


def test_generate_toggle_off_sends_raw_text(client, monkeypatch, fake_engine):
    monkeypatch.setenv(text_normalization.ENV_VAR, "0")
    res = client.post("/generate", data={
        "text": "Dr. Smith has 2 cats", "language": "English",
        "engine": "fake-norm-engine", "seed": "42",
    })
    assert res.status_code == 200, res.text
    assert fake_engine.calls[-1][0] == "Dr. Smith has 2 cats"


# ── Longform: chapter render normalizes spans (and keys the cache on it) ────

def _render_chapter(tmp_path, text, language, monkeypatch, env=None):
    if env is None:
        monkeypatch.delenv(text_normalization.ENV_VAR, raising=False)
    else:
        monkeypatch.setenv(text_normalization.ENV_VAR, env)
    from api.routers.audiobook import _render_chapter_cached
    from services.audiobook import Chapter, Span

    seen = []

    def synth(t, voice_id, speed=None):
        seen.append(t)
        return torch.zeros(1, 2400)

    chapter = Chapter(title="One", spans=[Span(voice_id=None, text=text)])
    wav_path, dur, was_cached, _seg_stats = _render_chapter_cached(
        chapter, synth, 24000, "stub-engine",
        lambda vid: {"ref_audio": None, "ref_text": None, "instruct": None, "seed": None},
        str(tmp_path), None, language,
    )
    return seen, wav_path, was_cached


def test_longform_chapter_normalizes_spans(tmp_path, monkeypatch):
    seen, _, was_cached = _render_chapter(
        tmp_path, "Dr. Smith has 2 cats", "English", monkeypatch)
    assert not was_cached
    assert seen == ["Doctor Smith has two cats"]


def test_longform_cache_key_tracks_normalization_toggle(tmp_path, monkeypatch):
    # Normalization ON and OFF must not share a cached WAV: the key is built
    # over the normalized span text, so toggling re-renders.
    _, path_on, _ = _render_chapter(
        tmp_path, "Dr. Smith has 2 cats", "English", monkeypatch)
    seen_off, path_off, was_cached_off = _render_chapter(
        tmp_path, "Dr. Smith has 2 cats", "English", monkeypatch, env="0")
    assert path_on != path_off
    assert not was_cached_off
    assert seen_off == ["Dr. Smith has 2 cats"]  # raw text with the toggle off


@pytest.mark.parametrize("raw,expected", [
    ("-20~-10°C", "-20에서 -10°C"),
    ("0.5~1.0초", "0.5에서 1.0초"),
    ("1.20~30.5", "1.20에서 30.5"),
    ("+.5 ~ +1.0", "+.5에서 +1.0"),
    ("-0.5～+1.25", "-0.5에서 +1.25"),
])
def test_complete_signed_decimal_ranges(raw, expected):
    assert normalize_text(raw, "ko") == expected
    assert normalize_text(expected, "ko") == expected


@pytest.mark.parametrize("raw", [
    "20~30~40", "20 ~ 30 ~ 40", "20〜30～40", "20 ~ 30～40",
    "1.2.3~4.5", "1,000~2,000", "--20~-10", "20~++30",
    "AB-20~30CD", "1234567~20", "20~1234567", "1.1234567~2",
    "[20~30]", "[0.5~1.0]",
])
def test_malformed_or_protected_ranges_remain_unchanged(raw):
    assert normalize_text(raw, "ko") == raw


@pytest.mark.parametrize(("env", "expected"), [(None, True), ("1", True), ("off", False), ("0", False)])
def test_pronunciation_switch_is_env_only(monkeypatch, env, expected):
    from api.routers.generation import pronunciation_enabled
    import core.prefs as prefs_mod

    if env is None:
        monkeypatch.delenv("OMNIVOICE_PRONUNCIATION", raising=False)
    else:
        monkeypatch.setenv("OMNIVOICE_PRONUNCIATION", env)
    # A never-written pref must not change the outcome.
    monkeypatch.setattr(prefs_mod, "get", lambda key, default=None: False)
    assert pronunciation_enabled() is expected


# ── Plain language-code resolver & range chain guard ────────────────────────

from services.text_normalization import _plain_lang_code, _speak_number_ranges  # noqa: E402


@pytest.mark.parametrize("language,expected", [
    ("Korean", "ko"),
    ("Mandarin Chinese", "zh"),
    ("ja", "ja"),
    ("ko-KR", "ko"),
    ("vi", "vi"),
    ("kk", "kz"),
    ("auto", None),
    ("AUTO", None),
    ("", None),
    ("   ", None),
    (None, None),
    ("!!", None),
])
def test_plain_lang_code(language, expected):
    assert _plain_lang_code(language) == expected


@pytest.mark.parametrize("raw", [
    "1~2~3",
    "1 ~ 2 ~ 3",
    "1~2 ~3",
    "1~2~ 3",
    "~1~2",
])
def test_range_chain_is_never_partially_rewritten(raw):
    assert _speak_number_ranges(raw, "ko") == raw


def test_range_rewrite_is_idempotent():
    once = normalize_text("3~5개", "Korean")
    assert normalize_text(once, "Korean") == once


def test_range_unknown_form_language_untouched():
    assert _speak_number_ranges("3~5", "vi") == "3~5"
    assert _speak_number_ranges("3~5", None) == "3~5"
