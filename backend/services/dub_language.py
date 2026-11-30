"""Shared source-language normalization without importing router runtimes."""

from core.language_variants import macrolanguage_of

# Source-language choices exposed by the first-party dub UI, plus every
# language code Whisper can write back after auto-detection. A restored job
# may reuse that detected value as the next upload's override, so rejecting our
# own persisted codes strands otherwise valid dubbing sessions (#1737).
# Keeping this an allow-list still rejects language names and private-use
# BCP-47 tags. Values are normalized to lowercase below.
DUB_SOURCE_LANG_CODES = frozenset({
    "af", "sq", "am", "ar", "hy", "az", "eu", "be", "bn", "bs", "bg",
    "my", "ca", "cmn-hans", "cmn-hant", "hr", "cs", "da", "nl", "en",
    "et", "fi", "fr", "gl", "ka", "de", "el", "gu", "ht", "ha", "haw",
    "he", "hi", "hu", "is", "id", "it", "ja", "jw", "kn", "kk", "km",
    "ko", "ku", "ky", "lo", "la", "lv", "lt", "mk", "ms", "ml", "mt",
    "mi", "mr", "mn", "ne", "no", "ps", "fa", "pl", "pt", "pa", "ro",
    "ru", "sm", "gd", "sr", "sn", "sd", "si", "sk", "sl", "so", "es",
    "su", "sw", "sv", "tg", "ta", "te", "th", "tr", "uk", "ur", "uz",
    "vi", "cy", "xh", "yi", "yo", "zu",
    "as", "ba", "bo", "br", "fo", "lb", "ln", "mg", "nn", "oc", "sa",
    "tk", "tl", "tt", "yue", "zh",
})

_UNKNOWN_VALUES = frozenset({"", "auto", "unknown", "none", "und"})


# Every ASR backend that only accepts Whisper's language table.
WHISPER_ASR_BACKENDS = frozenset({
    "whisperx",
    "faster-whisper",
    "faster-whisper-isolated",
    "mlx-whisper",
    "pytorch-whisper",
    "whisper-cpp",
})


def asr_source_language(source_language: str | None, backend_id: str | None) -> str | None:
    """Adapt a stored dub language to the selected ASR without mutating the job.

    Chinese script choices share Whisper's spoken-language code. Other valid
    dub choices outside Whisper's language table use automatic detection on
    Whisper engines; custom and OpenAI-compatible engines keep their own codes.
    """
    language = "zh" if source_language in ("cmn-hans", "cmn-hant") else source_language or None
    if language and backend_id in WHISPER_ASR_BACKENDS:
        from transformers.models.whisper.tokenization_whisper import LANGUAGES

        if language not in LANGUAGES:
            return None
    return language


# Codes that are valid languages but are not in DUB_SOURCE_LANG_CODES, and
# the dub code they mean. YouTube caption tracks and older ISO 639
# assignments use several of these: ``fil`` is Filipino (``tl`` here),
# ``iw`` is the retired Hebrew code (``he``), ``jv`` is Javanese
# (Whisper writes ``jw``). Arabic varieties (``arb``/``aec``/``arz``/``apc``
# ...) collapse to the macrolanguage ``ar``, the only Arabic code dubbing
# knows, through the shared ``core.language_variants`` table (#3816).
# ISO 639-2/3 codes for a dub language map to that language, never to the
# first two letters of the code.
_CODE_ALIASES = {
    "fil": "tl",
    "iw": "he",
    "ji": "yi",
    "jv": "jw",
    "in": "id",
    "ara": "ar",
    "est": "et",
    "swe": "sv",
    "kan": "kn",
    "kaz": "kk",
    "hye": "hy",
    "arm": "hy",
    "ben": "bn",
    "tgl": "tl",
    "lav": "lv",
    "slo": "sk",
    "slk": "sk",
    "alb": "sq",
    "sqi": "sq",
    "baq": "eu",
    "eus": "eu",
    "bur": "my",
    "mya": "my",
    "chi": "zh",
    "zho": "zh",
    # "zh-yue" is the grandfathered BCP-47 tag for Cantonese; the IANA
    # registry's preferred value is "yue". Without this the longest-prefix
    # walk falls through to "zh" and a Cantonese tag becomes Mandarin
    # (CodeRabbit, #3834).
    "zh-yue": "yue",
    "cze": "cs",
    "ces": "cs",
    "dut": "nl",
    "nld": "nl",
    "fre": "fr",
    "fra": "fr",
    "geo": "ka",
    "kat": "ka",
    "ger": "de",
    "deu": "de",
    "gre": "el",
    "ell": "el",
    "ice": "is",
    "isl": "is",
    "mac": "mk",
    "mkd": "mk",
    "mao": "mi",
    "mri": "mi",
    "may": "ms",
    "msa": "ms",
    "per": "fa",
    "fas": "fa",
    "rum": "ro",
    "ron": "ro",
    "tib": "bo",
    "bod": "bo",
    "wel": "cy",
    "cym": "cy",
    "spa": "es",
    "por": "pt",
    "ita": "it",
    "rus": "ru",
    "jpn": "ja",
    "kor": "ko",
    "hin": "hi",
    # "nb" is Norwegian Bokmål, the written standard Whisper and YouTube
    # report for Norwegian; "no" is the macrolanguage dubbing knows.
    "nb": "no",
}

# Second subtags of a "zh-..." tag that name a distinct spoken Sinitic
# language instead of Mandarin: Hakka, Min (Min Nan), Wu, Gan, Xiang,
# Jinyu. "yue" is not listed: Cantonese is supported via the "zh-yue"
# alias above, and "cmn" is Mandarin itself, so neither falls through
# wrongly. A "zh-<variety>" tag that cannot resolve to a supported code
# must stay unknown instead of falling through to "zh" (CodeRabbit,
# #3834): dubbing Hakka or Min Nan audio as Mandarin would be the same
# wrong-language bug #3821 fixed.
_ZH_VARIETY_SUBTAGS = frozenset({
    "hakka", "min", "nan", "wuu", "gan", "xiang", "hsn", "cjy",
})

# English language names (lowercase, as OpenAI-compatible ASR servers
# report them in ``verbose_json``) -> dub code. Only names that resolve to
# a code in DUB_SOURCE_LANG_CODES are listed; anything else is unknown.
_NAME_ALIASES = {
    "afrikaans": "af",
    "albanian": "sq",
    "amharic": "am",
    "arabic": "ar",
    "standard arabic": "ar",
    "egyptian arabic": "ar",
    "saidi arabic": "ar",
    "algerian arabic": "ar",
    "armenian": "hy",
    "azerbaijani": "az",
    "basque": "eu",
    "belarusian": "be",
    "bengali": "bn",
    "bosnian": "bs",
    "bulgarian": "bg",
    "burmese": "my",
    # "myanmar" is the country name some OpenAI-compatible ASR servers
    # report for Burmese; the old two-letter cut also resolved it to "my",
    # so dropping it would strand Burmese batch jobs (Greptile P1, #3834).
    "myanmar": "my",
    "catalan": "ca",
    "chinese": "zh",
    "mandarin": "zh",
    "mandarin chinese": "zh",
    "cantonese": "yue",
    "croatian": "hr",
    "czech": "cs",
    "danish": "da",
    "dutch": "nl",
    "english": "en",
    "estonian": "et",
    "finnish": "fi",
    "french": "fr",
    "galician": "gl",
    "georgian": "ka",
    "german": "de",
    "greek": "el",
    "gujarati": "gu",
    "haitian creole": "ht",
    "haitian": "ht",
    "hausa": "ha",
    "hawaiian": "haw",
    "hebrew": "he",
    "hindi": "hi",
    "hungarian": "hu",
    "icelandic": "is",
    "indonesian": "id",
    "italian": "it",
    "japanese": "ja",
    "javanese": "jw",
    "kannada": "kn",
    "kazakh": "kk",
    "khmer": "km",
    "korean": "ko",
    "kurdish": "ku",
    "kyrgyz": "ky",
    "lao": "lo",
    "latin": "la",
    "latvian": "lv",
    "lithuanian": "lt",
    "macedonian": "mk",
    "malay": "ms",
    "malayalam": "ml",
    "maltese": "mt",
    "maori": "mi",
    "marathi": "mr",
    "mongolian": "mn",
    "nepali": "ne",
    "norwegian": "no",
    "pashto": "ps",
    "persian": "fa",
    "farsi": "fa",
    "polish": "pl",
    "portuguese": "pt",
    "punjabi": "pa",
    "romanian": "ro",
    "russian": "ru",
    "samoan": "sm",
    "scottish gaelic": "gd",
    "serbian": "sr",
    "shona": "sn",
    "sindhi": "sd",
    "sinhala": "si",
    "sinhalese": "si",
    "slovak": "sk",
    "slovenian": "sl",
    "somali": "so",
    "spanish": "es",
    "sundanese": "su",
    "swahili": "sw",
    "swedish": "sv",
    "tajik": "tg",
    "tamil": "ta",
    "telugu": "te",
    "thai": "th",
    "turkish": "tr",
    "ukrainian": "uk",
    "urdu": "ur",
    "uzbek": "uz",
    "vietnamese": "vi",
    "welsh": "cy",
    "xhosa": "xh",
    "yiddish": "yi",
    "yoruba": "yo",
    "zulu": "zu",
    "assamese": "as",
    "bashkir": "ba",
    "tibetan": "bo",
    "breton": "br",
    "faroese": "fo",
    "luxembourgish": "lb",
    "lingala": "ln",
    "malagasy": "mg",
    "occitan": "oc",
    "sanskrit": "sa",
    "turkmen": "tk",
    "tagalog": "tl",
    "filipino": "tl",
    "tatar": "tt",
}


def detected_source_language(value: str | None) -> str | None:
    """Normalize an ASR / caption language to a dub source code.

    Accepts a dub code (``en``, ``yue``, ``cmn-hans``), a BCP-47 tag
    (``yue-HK``, ``nl_NL``, ``pt-BR``), a legacy / ISO 639-2/3 code
    (``fil``, ``iw``, ``jv``, ``est``) or an English language name
    (``estonian``, ``spanish``). Returns the dub code, or ``None`` when
    the language is unknown.

    A value must never become a *different* language: truncating to two
    letters turned ``estonian`` into Spanish (``es``), ``swedish`` into
    Swahili (``sw``) and ``fil`` into Finnish (``fi``) (#3821), so
    unrecognized values now return ``None`` instead of a two-letter cut.
    """
    if not isinstance(value, str):
        return None
    text = " ".join(value.strip().lower().split())
    if not text:
        return None
    # A name with spaces ("standard arabic", "haitian creole") is a name,
    # never a code: resolve it whole, or admit it is unknown.
    if " " in text:
        return _NAME_ALIASES.get(text) or _vocabulary_language(text)
    code = text.replace("_", "-")
    if code in _UNKNOWN_VALUES:
        return None
    if code in DUB_SOURCE_LANG_CODES:
        return code
    # A tag with extra subtags resolves to its longest supported prefix:
    # "cmn-Hans-CN" and "cmn-hans_CN" both mean "cmn-hans" (the old
    # underscore split resolved the latter the same way). Taking only the
    # primary subtag would give "cmn", which dubbing does not know, and
    # strand the job (CodeRabbit, #3834).
    parts = code.split("-")
    for end in range(len(parts), 0, -1):
        prefix = "-".join(parts[:end])
        if prefix in DUB_SOURCE_LANG_CODES:
            # A "zh-<variety>" tag must not fall through to "zh": the
            # varieties in _ZH_VARIETY_SUBTAGS are distinct spoken
            # languages the dub service does not support, so the tag is
            # unknown rather than Mandarin. Longer prefixes win first, so
            # "zh-yue" still resolves to "yue" via _CODE_ALIASES above.
            # The variety need not be the second subtag: script and region
            # subtags come first ("zh-hant-hakka", "zh-tw-hakka"), so scan
            # every subtag until the first extension or private-use
            # singleton ("x", "u", ...), after which subtags are not
            # language varieties (CodeRabbit, #3834).
            if prefix == "zh":
                for part in parts[1:]:
                    if len(part) == 1:  # Extension or private-use singleton.
                        break
                    if part in _ZH_VARIETY_SUBTAGS:
                        return None
            return prefix
        alias = _CODE_ALIASES.get(prefix) or macrolanguage_of(prefix)
        if alias is not None:
            return alias
    # Names match whole: "myanmar-english" is English, not Burmese.
    return _NAME_ALIASES.get(code) or _vocabulary_language(code)


def _vocabulary_language(name: str) -> str | None:
    """A whole language name from the bundled picker vocabulary ("kirghiz",
    "panjabi", "moroccan arabic", "portuguese (brazil)") as its dub code,
    or ``None``. Only a code that is, or explicitly means, a dub language
    counts, so a known name never turns into a neighbouring language."""
    from core.language_variants import VARIANT_CODES
    from omnivoice.utils.lang_map import LANG_NAME_TO_ID

    code = VARIANT_CODES.get(name) or LANG_NAME_TO_ID.get(name)
    if code is None:
        return None
    if code in DUB_SOURCE_LANG_CODES:
        return code
    return _CODE_ALIASES.get(code) or macrolanguage_of(code)


# MP4 mdhd stores exactly three letters. Use ISO 639-2/T for the two-letter
# app codes, including Whisper's legacy Javanese alias.
_MP4_LANGUAGE_CODES = {
    "aa": "aar", "ab": "abk", "ae": "ave", "af": "afr", "ak": "aka", "am": "amh",
    "an": "arg", "ar": "ara", "as": "asm", "av": "ava", "ay": "aym", "az": "aze",
    "ba": "bak", "be": "bel", "bg": "bul", "bi": "bis", "bm": "bam", "bn": "ben",
    "bo": "bod", "br": "bre", "bs": "bos", "ca": "cat", "ce": "che", "ch": "cha",
    "co": "cos", "cr": "cre", "cs": "ces", "cu": "chu", "cv": "chv", "cy": "cym",
    "da": "dan", "de": "deu", "dv": "div", "dz": "dzo", "ee": "ewe", "el": "ell",
    "en": "eng", "eo": "epo", "es": "spa", "et": "est", "eu": "eus", "fa": "fas",
    "ff": "ful", "fi": "fin", "fj": "fij", "fo": "fao", "fr": "fra", "fy": "fry",
    "ga": "gle", "gd": "gla", "gl": "glg", "gn": "grn", "gu": "guj", "gv": "glv",
    "ha": "hau", "he": "heb", "hi": "hin", "ho": "hmo", "hr": "hrv", "ht": "hat",
    "hu": "hun", "hy": "hye", "hz": "her", "ia": "ina", "id": "ind", "ie": "ile",
    "ig": "ibo", "ii": "iii", "ik": "ipk", "io": "ido", "is": "isl", "it": "ita",
    "iu": "iku", "ja": "jpn", "jv": "jav", "jw": "jav", "ka": "kat", "kg": "kon",
    "ki": "kik", "kj": "kua", "kk": "kaz", "kl": "kal", "km": "khm", "kn": "kan",
    "ko": "kor", "kr": "kau", "ks": "kas", "ku": "kur", "kv": "kom", "kw": "cor",
    "ky": "kir", "la": "lat", "lb": "ltz", "lg": "lug", "li": "lim", "ln": "lin",
    "lo": "lao", "lt": "lit", "lu": "lub", "lv": "lav", "mg": "mlg", "mh": "mah",
    "mi": "mri", "mk": "mkd", "ml": "mal", "mn": "mon", "mr": "mar", "ms": "msa",
    "mt": "mlt", "my": "mya", "na": "nau", "nb": "nob", "nd": "nde", "ne": "nep",
    "ng": "ndo", "nl": "nld", "nn": "nno", "no": "nor", "nr": "nbl", "nv": "nav",
    "ny": "nya", "oc": "oci", "oj": "oji", "om": "orm", "or": "ori", "os": "oss",
    "pa": "pan", "pi": "pli", "pl": "pol", "ps": "pus", "pt": "por", "qu": "que",
    "rm": "roh", "rn": "run", "ro": "ron", "ru": "rus", "rw": "kin", "sa": "san",
    "sc": "srd", "sd": "snd", "se": "sme", "sg": "sag", "si": "sin", "sk": "slk",
    "sl": "slv", "sm": "smo", "sn": "sna", "so": "som", "sq": "sqi", "sr": "srp",
    "ss": "ssw", "st": "sot", "su": "sun", "sv": "swe", "sw": "swa", "ta": "tam",
    "te": "tel", "tg": "tgk", "th": "tha", "ti": "tir", "tk": "tuk", "tl": "tgl",
    "tn": "tsn", "to": "ton", "tr": "tur", "ts": "tso", "tt": "tat", "tw": "twi",
    "ty": "tah", "ug": "uig", "uk": "ukr", "ur": "urd", "uz": "uzb", "ve": "ven",
    "vi": "vie", "vo": "vol", "wa": "wln", "wo": "wol", "xh": "xho", "yi": "yid",
    "yo": "yor", "za": "zha", "zh": "zho", "zu": "zul",
}

# ISO 639-2 has a single Chinese code. Include the remaining terminology
# codes from the Library of Congress registry for three-letter inputs.
# https://www.loc.gov/standards/iso639-2/ISO-639-2_utf-8.txt
_MP4_CHINESE_CODES = frozenset({"cmn", "yue"})
_MP4_ISO_639_2_CODES = frozenset(_MP4_LANGUAGE_CODES.values()) | frozenset(
    """
    ace ach ada ady afa afh ain akk ale alg alt ang anp apa arc
    arn arp art arw ast ath aus awa bad bai bal ban bas bat bej
    bem ber bho bih bik bin bla bnt bra btk bua bug byn cad cai
    car cau ceb cel chb chg chk chm chn cho chp chr chy cmc cnr
    cop cpe cpf cpp crh crp csb cus dak dar day del den dgr din
    doi dra dsb dua dum dyu efi egy eka elx enm ewo fan fat fil
    fiu fon frm fro frr frs fur gaa gay gba gem gez gil gmh goh
    gon gor got grb grc gsw gwi hai haw hil him hit hmn hsb hup
    iba ijo ilo inc ine inh ira iro jbo jpr jrb kaa kab kac kam
    kar kaw kbd kha khi kho kmb kok kos kpe krc krl kro kru kum
    kut lad lah lam lez lol loz lua lui lun luo lus mad mag mai
    mak man map mas mdf mdr men mga mic min mis mkh mnc mni mno
    moh mos mul mun mus mwl mwr myn myv nah nai nap nds new nia
    nic niu nog non nqo nso nub nwc nym nyn nyo nzi osa ota oto
    paa pag pal pam pap pau peo phi phn pon pra pro raj rap rar
    roa rom rup sad sah sai sal sam sas sat scn sco sel sem sga
    sgn shn sid sio sit sla sma smi smj smn sms snk sog son srn
    srr ssa suk sus sux syc syr tai tem ter tet tig tiv tkl tlh
    tli tmh tog tpi tsi tum tup tut tvl tyv udm uga umb und vai
    vot wak wal war was wen xal yao yap ypk zap zbl zen zgh znd
    zun zxx zza
    """.split()
)

def mp4_audio_language(code: str) -> str:
    """Map an app language or regional tag to a three-letter media language."""
    base = code.lower().replace("_", "-").split("-", 1)[0]
    if base in _MP4_CHINESE_CODES:
        return "zho"
    if base in _MP4_ISO_639_2_CODES:
        return base
    if base in _MP4_LANGUAGE_CODES:
        return _MP4_LANGUAGE_CODES[base]
    return _MP4_LANGUAGE_CODES.get(_CODE_ALIASES.get(base) or macrolanguage_of(base) or base, "und")
