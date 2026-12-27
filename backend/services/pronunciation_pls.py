"""W3C Pronunciation Lexicon (PLS) files for the pronunciation dictionary.

PLS is what ElevenLabs, Azure and Google speech use for pronunciation
dictionaries, so a lexicon made for them imports here and an export works
there. Mapping to dictionary entry types:

- ``<alias>`` → ``respelling`` (an empty ``<alias/>`` is a deletion override:
  the word is not spoken)
- ``<phoneme>`` in IPA → ``ipa``
- ``<phoneme>`` in CMU ARPABET (``x-cmu``, ``cmu-arpabet``, ``arpabet``) → ``cmu``

Other phoneme alphabets (X-SAMPA, vendor sets) are skipped and counted.
Documents with a DTD or entity declarations are refused before parsing: PLS
needs neither, and refusing them rules out entity-expansion attacks.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET

import defusedxml.ElementTree as SafeET
from defusedxml import DefusedXmlException
from typing import Iterable, Optional
from xml.sax.saxutils import escape, quoteattr

from services.pronunciation import (
    CMU_TOKEN as CMU_TOKEN,
    IPA_BAD as IPA_BAD,
    canonical_context,
    normalize_context_phrases,
    format_context_phrases,
    phonemes_ok as phonemes_ok,
)

__all__ = [
    "CMU_TOKEN",
    "IPA_BAD",
    "MAX_PLS_BYTES",
    "PLS_NS",
    "VS_FOLLOWED_BY",
    "VS_PLS_NS",
    "VS_PRECEDED_BY",
    "XML_LANG",
    "PlsError",
    "parse_pls",
    "phonemes_ok",
    "to_pls",
]

PLS_NS = "http://www.w3.org/2005/01/pronunciation-lexicon"
VS_PLS_NS = "https://voicestudio.sh/ns/pls"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
VS_PRECEDED_BY = f"{{{VS_PLS_NS}}}preceded-by"
VS_FOLLOWED_BY = f"{{{VS_PLS_NS}}}followed-by"
_CMU_ALPHABETS = {"x-cmu", "cmu", "cmu-arpabet", "arpabet", "x-arpabet"}
MAX_PLS_BYTES = 5 * 1024 * 1024


class PlsError(ValueError):
    """The text is not a usable PLS lexicon; the message says why."""


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(element, name: str):
    return [child for child in element if _local(child.tag) == name]


def _text(element) -> str:
    return " ".join((element.text or "").split())


def _alphabet_type(alphabet: str) -> Optional[str]:
    alphabet = alphabet.strip().lower()
    if alphabet == "ipa":
        return "ipa"
    if alphabet in _CMU_ALPHABETS:
        return "cmu"
    return None


def _reading(element, default_alphabet: str):
    """``(type, replacement)`` for one ``<alias>``/``<phoneme>``, or None if
    the dictionary could not use it (so the next reading gets its turn)."""
    if _local(element.tag) == "alias":
        # A respelling is kept as written, inner line breaks included; only the
        # indentation around it goes, and a blank alias is a deletion override.
        return "respelling", (element.text or "").strip()
    text = _text(element)
    kind = _alphabet_type(element.get("alphabet") or default_alphabet)
    return (kind, text) if kind and phonemes_ok(kind, text) else None


def _preferred_reading(lexeme, default_alphabet: str):
    """PLS picks across aliases and phonemes together: the first usable one
    marked ``prefer="true"``, else the first usable one in document order.
    The result also records whether the reading was explicitly preferred."""
    readings = []
    for child in lexeme:
        if _local(child.tag) not in ("alias", "phoneme"):
            continue
        reading = _reading(child, default_alphabet)
        if reading is None:
            continue
        if (child.get("prefer") or "").strip().lower() == "true":
            return reading, True
        readings.append(reading)
    return (readings[0], False) if readings else None


#: Pairs the matcher treats as equal although neither has a one-letter capital.
_SAME_LETTER = str.maketrans({"\u1fd3": "\u0390", "\u1fe3": "\u03b0", "\ufb06": "\ufb05"})
#: How the app's own exports say so, in PLS's own metadata element.
_GENERATOR = "VoiceStudio"
_GENERATOR_LINE = f'  <meta name="generator" content="{_GENERATOR}"/>'


def _matcher_key(text: str) -> str:
    """Equal for texts the case-insensitive matcher treats as equal. Letter by
    letter, as it does: ``\u00df`` never equals ``ss`` there."""
    out = []
    for char in text.translate(_SAME_LETTER):
        upper = char.upper()
        lower = (upper if len(upper) == 1 else char).lower()
        out.append(lower[0])
    return "".join(out)


def _select(readings: list[tuple[dict, bool]], *, own_export: bool) -> list[dict]:
    """PLS 4.9 across lexemes, in document order.

    Where the file prefers a reading for a word (and neighboring words), the
    first preferred one is all that is left of it. Otherwise the app's own export
    comes back whole, and another lexicon keeps the first reading of each kind: a
    CMU entry and a respelling serve different engines.
    """
    preferred: dict[tuple, int] = {}
    first: dict[tuple, int] = {}
    words = [
        (_matcher_key(entry["term"]), *(
            frozenset(_matcher_key(phrase) for phrase in normalize_context_phrases(entry.get(side)))
            for side in ("preceded_by", "followed_by")
        ))
        for entry, _ in readings
    ]
    for index, (word, (entry, is_preferred)) in enumerate(zip(words, readings)):
        if is_preferred:
            preferred.setdefault(word, index)
        first.setdefault((word, entry["type"]), index)
    return [
        entry for index, (word, (entry, _)) in enumerate(zip(words, readings))
        if (preferred[word] == index if word in preferred
            else own_export or first[word, entry["type"]] == index)
    ]


def _lexeme_context(lexeme) -> dict[str, str]:
    """Extract optional VoiceStudio neighbor context attributes from ``<lexeme>``."""
    out: dict[str, str] = {}
    pre = lexeme.get(VS_PRECEDED_BY) or lexeme.get("preceded-by") or ""
    fol = lexeme.get(VS_FOLLOWED_BY) or lexeme.get("followed-by") or ""
    try:
        pre_norm = canonical_context(pre)
        fol_norm = canonical_context(fol)
    except ValueError as exc:
        raise PlsError(f"A lexeme's preceded-by or followed-by context {exc}.") from None
    if pre_norm:
        out["preceded_by"] = pre_norm
    if fol_norm:
        out["followed_by"] = fol_norm
    return out


def parse_pls(text: str) -> dict:
    """``{"entries": [...], "language": str | None, "skipped": int}``.

    Each entry is ``{"term", "replacement", "type"}`` (plus optional
    ``"preceded_by"`` / ``"followed_by"`` when present); see :func:`_select` for
    a grapheme with several readings.
    """
    if len(text.encode("utf-8")) > MAX_PLS_BYTES:
        raise PlsError("The lexicon is larger than 5 MB.")
    upper = text.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise PlsError("Lexicons with a DOCTYPE or entity declarations are not accepted.")
    try:
        root = SafeET.fromstring(text, forbid_dtd=True)
    except (ET.ParseError, DefusedXmlException) as exc:
        raise PlsError(f"The file is not valid XML ({exc}).") from None
    if _local(root.tag) != "lexicon":
        raise PlsError("The file is not a pronunciation lexicon (no <lexicon> root).")
    default_alphabet = root.get("alphabet") or "ipa"
    readings: list[tuple[dict, bool]] = []
    skipped = 0
    for lexeme in _children(root, "lexeme"):
        graphemes = [_text(g) for g in _children(lexeme, "grapheme") if _text(g)]
        reading = _preferred_reading(lexeme, default_alphabet)
        if reading is None:
            skipped += len(graphemes) or 1
            continue
        (kind, replacement), preferred = reading
        ctx = _lexeme_context(lexeme)
        readings.extend(
            ({"term": g, "replacement": replacement, "type": kind, **ctx}, preferred) for g in graphemes)
    language = root.get(XML_LANG)
    own_export = any(
        meta.get("name") == "generator" and meta.get("content") == _GENERATOR
        for meta in _children(root, "meta")
    ) or _is_older_export(text, [entry for entry, _ in readings], language)
    return {"entries": _select(readings, own_export=own_export), "language": language, "skipped": skipped}


def _is_older_export(text: str, entries: list[dict], language: str | None) -> bool:
    """Whether the app wrote ``text`` before its exports named it: writing the
    same entries again gives the same lines, apart from that name."""
    try:
        lines = to_pls(entries, language or "").splitlines()
    except PlsError:
        return False
    return [line for line in lines if line != _GENERATOR_LINE] == text.strip().splitlines()


def _xml_char(char: str) -> bool:
    """Whether XML 1.0 can carry ``char``; escaping cannot represent the rest (U+0001, …)."""
    code = ord(char)
    return (code in (0x9, 0xA, 0xD) or 0x20 <= code <= 0xD7FF
            or 0xE000 <= code <= 0xFFFD or 0x10000 <= code <= 0x10FFFF)


def to_pls(entries: Iterable[dict], language: str) -> str:
    """A PLS document for dictionary entries (``term``/``replacement``/``type``).

    Preserves optional VoiceStudio context attributes (``vs:preceded-by`` and
    ``vs:followed-by``) when present; dictionaries without contextual entries
    emit standard PLS without the extra ``xmlns:vs`` declaration. Raises
    :class:`PlsError` when an entry holds a character XML cannot carry.
    """
    materialized = list(entries)
    has_context = any(
        format_context_phrases(entry.get("preceded_by"))
        or format_context_phrases(entry.get("followed_by"))
        for entry in materialized
    )
    ns_attr = f' xmlns:vs="{VS_PLS_NS}"' if has_context else ""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<lexicon version="1.0" xmlns="{PLS_NS}"{ns_attr} alphabet="ipa" xml:lang={quoteattr(language)}>',
        _GENERATOR_LINE,
    ]
    for entry in materialized:
        pre = format_context_phrases(entry.get("preceded_by"))
        fol = format_context_phrases(entry.get("followed_by"))
        for value in (entry["term"], entry["replacement"], pre, fol):
            if not all(map(_xml_char, value)):
                raise PlsError(
                    f"The entry {entry['term']!r} contains a control character a PLS lexicon "
                    "cannot hold. Export the dictionary as JSON instead."
                )
        term, replacement = escape(entry["term"]), escape(entry["replacement"])
        if entry["type"] == "respelling":
            body = f"<alias>{replacement}</alias>"
        elif entry["type"] == "cmu":
            body = f'<phoneme alphabet="x-cmu">{replacement}</phoneme>'
        else:
            body = f"<phoneme>{replacement}</phoneme>"
        attrs = ""
        if pre:
            attrs += f" vs:preceded-by={quoteattr(pre)}"
        if fol:
            attrs += f" vs:followed-by={quoteattr(fol)}"
        lines.append(f"  <lexeme{attrs}><grapheme>{term}</grapheme>{body}</lexeme>")
    lines.append("</lexicon>")
    return "\n".join(lines) + "\n"
