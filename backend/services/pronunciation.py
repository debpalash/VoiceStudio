"""Pronunciation lexicon — per-project word respelling (longform render, PR 8).

A pronunciation lexicon maps a word (or short phrase) to a respelling the TTS
engine pronounces correctly: ``{"OmniVoice": "Omni Voice", "Dr": "Doctor",
"GIF": "jiff"}``. The narration pipeline applies it to each span's text just
before chunking, so the engine never sees the hard-to-say original.

This module is the engine-agnostic, pure core:

  * ``apply_lexicon(text, lexicon)`` — whole-word, case-insensitive replacement
    of every key with its respelling. Word-boundary aware, so a key ``cat``
    never touches ``category`` and ``मत`` never touches ``कीमत``; surrounding
    punctuation/whitespace is preserved (``"smith,"`` → ``"Smith,"``). Longest
    key first, so a key ``Dr. Smith`` wins over ``Dr`` on overlapping input.
  * ``normalize_lexicon(lexicon)`` — drop empty/whitespace keys, coerce values.
  * ``lexicon_signature(lexicon)`` — cache identity, order-aware where order
    changes the output.
  * ``load_lexicon(path)`` / ``save_lexicon(path, lexicon)`` — JSON round-trip.

ReDoS safety: the matcher is a single anchored-alternation regex built from
``re.escape``'d keys joined by ``|`` and wrapped in word-edge checks (see
``_word_edges``). No nested/overlapping quantifiers, no user-controlled
quantifier — the keys are literals, so there is no catastrophic backtracking
(CodeQL py/polynomial-redos clean). Matching is done in one ``re.sub`` pass with
a callback, so a respelling containing another key is not re-scanned within
that pass. Do not apply the prepared output again: a second pass can rewrite
the first pass's respellings.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from itertools import groupby
from pathlib import Path
from typing import Callable, Optional

from core.language_variants import VARIANT_CODES as _VARIANT_CODES
from services.cmu_arpabet import CMU_TAG_RE, CMU_TOKEN
from services.dub_qc import _NO_SPACE_SCRIPT
from services.expression import (
    COSYVOICE_INLINE_TAGS,
    DRAMA3_INLINE_TAGS,
    OMNIVOICE_INLINE_TAGS,
)
from services.reference_transcript import _CONTROL_TAG_RE, _EMOTION_TAG_RE

logger = logging.getLogger("omnivoice.pronunciation")

#: Phoneme notations natively supported by OmniVoice models (bracketed CMU
#: ARPABET tokens such as ``[B EY1 S]``, per ``docs/engines/omnivoice.md``).
OMNIVOICE_PHONEME_FORMATS: tuple[str, ...] = ("cmu",)

_ENGINE_PHONEME_FORMATS: dict[str, tuple[str, ...]] = {
    "omnivoice": OMNIVOICE_PHONEME_FORMATS,
    "omnivoice-subprocess": OMNIVOICE_PHONEME_FORMATS,
    "omnivoice-mps-subprocess": OMNIVOICE_PHONEME_FORMATS,
    "omnivoice-gguf": OMNIVOICE_PHONEME_FORMATS,
    "omnivoice-mlx": OMNIVOICE_PHONEME_FORMATS,
}


def phoneme_formats_for_engine(engine=None) -> tuple[str, ...]:
    """Phoneme notations (e.g. ``('cmu',)``) honored by ``engine``; ``()`` when unknown/none."""
    if engine is None or engine == "":
        return ()
    if isinstance(engine, str):
        bid = engine.strip().lower()
        # The registry synthesis resolves through is the authority; the static
        # table only covers callers that have not loaded it.
        resolve = getattr(sys.modules.get("services.tts_backend"), "get_backend_class", None)
        if resolve is not None:
            try:
                return phoneme_formats_for_engine(resolve(bid))
            except Exception:  # noqa: BLE001 — unknown or unimportable engine
                logger.debug("No registered engine for phoneme lookup", exc_info=True)
        return _ENGINE_PHONEME_FORMATS.get(bid, ())
    declared = getattr(engine, "phoneme_formats", None)
    if isinstance(declared, (tuple, list, set, frozenset)):
        items = sorted(declared, key=str) if isinstance(declared, (set, frozenset)) else declared
        cleaned = tuple(
            dict.fromkeys(
                fmt.strip().lower()
                for fmt in items
                if isinstance(fmt, str) and fmt.strip()
            )
        )
        if cleaned:
            return cleaned
        # An adapter explicitly declaring ``phoneme_formats = ()`` opts out.
        return ()
    engine_id = getattr(engine, "id", None)
    if isinstance(engine_id, str):
        return _ENGINE_PHONEME_FORMATS.get(engine_id.strip().lower(), ())
    return ()


# Phoneme rules shared with the dictionary's save validation and PLS importer:
# IPA is a charset gate; CMU/ARPABET accepts the 39 standard phonemes
# (15 vowels with optional stress digit 0-2, plus 24 consonants without
# stress digits).
IPA_BAD = re.compile(r"[\[\]\|\x00-\x1f]")


def phonemes_ok(kind: str, text: str) -> bool:
    """Whether ``text`` is a phoneme string the dictionary accepts for ``kind``."""
    text = (text or "").strip()
    if not text:
        return False
    if kind == "cmu":
        return all(CMU_TOKEN.match(token) for token in text.split())
    return not IPA_BAD.search(text)


def format_phoneme_markup(kind: str, replacement: str) -> Optional[str]:
    """Lower a validated phoneme ``replacement`` to inline engine markup, or ``None``.

    Returns ``None`` on malformed data so synthesis degrades cleanly to literal
    graphemes rather than handing broken bracket markup to a model (Spec 01 §R3).
    """
    etype = (kind or "").strip().lower()
    raw = (replacement or "").strip()
    if etype == "cmu":
        if not phonemes_ok("cmu", raw):
            logger.warning("Ignoring invalid stored CMU phoneme %r during synthesis prep", raw)
            return None
        return "[" + " ".join(raw.split()).upper() + "]"
    return None

MAX_CONTEXT_CHARS = 512
_CONTEXT_SPLIT_RE = re.compile(r"[,|\n]+")
# Transparent inline wrappers between a neighbor phrase and the target term.
# Clause/sentence punctuation (.,!?;:—–…) is intentionally excluded so a neighbor
# in the previous sentence never bleeds across punctuation into the next term.
# Every Unicode space (``str.isspace``: NBSP, ideographic space, …) is one too,
# the same set the ``\s+`` between a phrase's own words accepts.
_CONTEXT_QUOTES = frozenset("\"'“”‘’()«»")

# A "word" character for boundary purposes. We treat the standard regex word
# class (``\w`` = ``[A-Za-z0-9_]`` plus Unicode letters under ``re.UNICODE``,
# the default for ``str`` patterns). A key only gets ``\b`` boundaries on a side
# that actually abuts a word char, so a key like ``Dr.`` (ends in a non-word
# char) still matches when followed by a space. ``_word_edges`` adds the
# combining marks that ``\w`` leaves out.
#
# Scripts written without spaces between words (kanji, kana, Thai, Lao, Myanmar,
# Khmer; the same set dub_qc scores per character) are the exception: a key for
# a Japanese or Chinese place name sits between more word characters in any
# sentence that uses it, where ``\b`` never matches, so an edge in one of these
# scripts gets no boundary.
_NO_SPACE_CHAR = re.compile(f"[{_NO_SPACE_SCRIPT}]")


def _is_context_wrapper(ch: str) -> bool:
    return ch.isspace() or ch in _CONTEXT_QUOTES


def _in_word(ch: str) -> bool:
    """Whether ``ch`` belongs to a word, for the neighbor checks, counting a
    combining mark (a Devanagari vowel sign, a decomposed accent) as part of it.

    Python's ``\\w`` excludes marks, so without this ``की`` would end inside
    ``कीमत`` and ``मत`` would start inside it.
    """
    if not ch or _NO_SPACE_CHAR.match(ch):
        return False
    return ch.isalnum() or ch == "_" or unicodedata.category(ch).startswith("M")


def normalize_lexicon(lexicon: Optional[dict]) -> dict[str, str]:
    """Return a clean ``{key: respelling}`` dict.

    Drops entries whose key is empty or whitespace-only; coerces keys/values to
    stripped strings. A value may be empty (``""``) — that deletes the word
    (valid: e.g. stripping a stray marker). ``None``/non-dict input → ``{}``.
    """
    if not isinstance(lexicon, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in lexicon.items():
        if k is None:
            continue
        key = str(k).strip()
        if not key:
            continue
        out[key] = "" if v is None else str(v)
    return out


def _is_word_mark(cp: int) -> bool:
    """Whether a combining mark is a letter-like part of its word.

    A Devanagari vowel sign or a decomposed accent makes another word. Vowel
    points of Arabic, Hebrew and Syriac are optional spelling of the same one,
    emoji selectors and keycaps are not letters, and scripts written without
    spaces have no word edges to protect.
    """
    ch = chr(cp)
    return (
        unicodedata.category(ch).startswith("M")
        and not _NO_SPACE_CHAR.match(ch)
        and not unicodedata.name(ch, "").startswith(
            ("ARABIC", "HEBREW", "SYRIAC", "VARIATION SELECTOR", "COMBINING ENCLOSING"))
    )


@lru_cache(maxsize=1)
def _word_marks() -> str:
    """Every ``_is_word_mark`` character, as ranges for a character class."""
    ranges: list[str] = []
    # Marks end below U+1F000, apart from the variation selectors of plane 14.
    for is_mark, group in groupby(range(0x300, 0x1F000), _is_word_mark):
        if is_mark:
            cps = list(group)
            ranges.append(f"{chr(cps[0])}-{chr(cps[-1])}")
    return "".join(ranges)


@lru_cache(maxsize=1)
def _word_edges() -> tuple[str, str]:
    """Regexes for the start and the end of a whole-word match.

    ``\\b`` is not enough: ``\\w`` leaves out combining marks, so it sees a word
    edge in the middle of ``कीमत``, where a key ``मत`` or ``की`` must not match.
    An edge in a script written without spaces, or a key that starts or ends
    with punctuation, needs no boundary.
    """
    word = r"\w" + _word_marks()
    # Case folding is off: these are plain character tests, and folding every
    # range would slow down each compile. The Greek iota subscript is the one
    # mark that IGNORECASE equates with a letter, so a key ``ι`` can land on it.
    start = rf"(?-i:(?!\u0345)(?=[\W{_NO_SPACE_SCRIPT}])|(?<![{word}]))"
    end = rf"(?-i:(?<=[{_NO_SPACE_SCRIPT}])|(?<![{word}])|(?![{word}]))"
    return start, end


def _whole_word(alternatives: str) -> str:
    """``alternatives`` matched as whole words, judged by the matched text's own
    first and last characters (see ``_word_edges``)."""
    start, end = _word_edges()
    return f"{start}(?:{alternatives}){end}"


@lru_cache(maxsize=8)
def _cut_word_pattern(keys: tuple[str, ...]) -> re.Pattern:
    alts = "|".join(re.escape(k) for k in keys)
    mark = f"[{_word_marks()}]"
    return re.compile(
        rf"(?-i:(?<={mark})|(?=\u0345))(?:{alts})|(?:{alts})(?-i:(?={mark})|(?<={mark})(?=\w)|(?<=\u0345))",
        re.IGNORECASE,
    )


def lexicon_cut_word(text: Optional[str], lexicon: Optional[dict]) -> bool:
    """True when ``lexicon`` may once have respelled part of a word in ``text``.

    Until ``_word_edges`` counted combining marks, a key next to one matched
    inside a longer word. Cache keys use this to drop only that audio.
    """
    if not text or not lexicon or text.isascii():
        return False
    keys = tuple(normalize_lexicon(lexicon))
    return bool(keys) and _cut_word_pattern(keys).search(text) is not None


def _compile(lexicon: dict[str, str]) -> tuple[Optional[re.Pattern], dict[str, str]]:
    """Build the single alternation regex + matched-group→respelling lookup.

    Keys are sorted longest-first so an overlapping longer key (``Dr. Smith``)
    is tried before a shorter one (``Dr``). The word-boundary guards look at the
    edge characters of the text that matched, which keeps a punctuation-edged
    key (``Dr.``) matchable while still protecting a letter-edged key (``cat``)
    from partial hits inside ``category``.
    """
    # Equal-length case variants retain the existing last-entry precedence.
    keys = sorted(reversed(lexicon), key=len, reverse=True)
    if not keys:
        return None, {}
    # IGNORECASE and casefold have different Unicode equivalence classes:
    # e.g. 'i' matches dotless 'ı', while Straße/STRASSE do not regex-match.
    # Bind each literal to its replacement rather than folding matched text.
    lookup = {f"term_{i}": lexicon[k] for i, k in enumerate(keys)}
    alts = [f"(?P<term_{i}>{re.escape(k)})" for i, k in enumerate(keys)]
    # No nested quantifiers — pure literal alternation.
    pattern = re.compile(_whole_word("|".join(alts)), re.IGNORECASE)
    return pattern, lookup


def _lexicon_matcher(lexicon: Optional[dict]):
    """``text -> text`` applying ``lexicon`` in one pass, or ``None`` when empty.
    A list passed as ``hits`` collects ``(start, end, replacement)``."""
    pattern, lookup = _compile(normalize_lexicon(lexicon))
    if pattern is None:
        return None

    def _substitute(text: str, hits: Optional[list] = None) -> str:
        def replace(m: re.Match) -> str:
            if hits is not None:
                hits.append((*m.span(), lookup[m.lastgroup]))
            return lookup[m.lastgroup]

        return pattern.sub(replace, text)

    return _substitute


def apply_lexicon(text: str, lexicon: Optional[dict]) -> str:
    """Replace whole-word occurrences of each lexicon key with its respelling.

    Case-insensitive match; word-boundary aware (a key never matches inside a
    longer word); longest key wins on overlap; surrounding punctuation and
    whitespace are untouched. A single left-to-right ``re.sub`` pass means a
    respelling is never itself rescanned, so applying twice is idempotent when
    no key is a substring of another key's output.

    Returns ``text`` unchanged when ``text`` is falsy or the lexicon is empty.
    """
    if not text:
        return text or ""
    matcher = _lexicon_matcher(lexicon)
    return matcher(text) if matcher is not None else text


def _precedence_keys(lexicon: dict[str, str]) -> list[list[str]]:
    """Groups of keys whose relative order decides what synthesis receives.

    Each group keeps its entry order; independent groups are sorted, so
    moving one whole group past another (which changes nothing the matcher
    does) keeps the signature.

    ``_compile`` sorts longest-first and lets the later of two equal-length
    keys win, so order only matters between equal-length keys that match the
    same text case-insensitively (``GIF``/``gif``, or Unicode pairs such as
    ``i``/``ı`` that ``re.IGNORECASE`` treats as equal). Collisions are found
    with the matcher's own regex semantics rather than ``casefold``, which
    disagrees with it (see ``_compile``).
    """
    by_len: dict[int, list[str]] = {}
    for key in lexicon:
        by_len.setdefault(len(key), []).append(key)
    group_of: dict[str, str] = {}
    for keys in by_len.values():
        if len(keys) < 2:
            continue
        # One alternation per length bucket: the first alternative that fully
        # matches a key, when it is an earlier key, collides with it.
        alts = "|".join(f"(?P<k{i}>{re.escape(k)})" for i, k in enumerate(keys))
        pattern = re.compile(f"(?:{alts})", re.IGNORECASE)
        for i, key in enumerate(keys):
            m = pattern.fullmatch(key)
            first = int(m.lastgroup[1:]) if m and m.lastgroup else i
            if first != i:
                group_of[keys[first]] = keys[first]
                group_of[key] = keys[first]
    groups: dict[str, list[str]] = {}
    for key in lexicon:
        if key in group_of:
            groups.setdefault(group_of[key], []).append(key)
    return sorted(groups.values())


def lexicon_signature(lexicon: Optional[dict]) -> str:
    """Stable identity of a lexicon's effect on synthesis, for cache keys.

    Entries are serialized sorted, so reordering unrelated entries keeps the
    signature (and every cache keyed by it). When equal-length case variants
    compete, the matcher picks by entry order (#2728), so their order is
    appended; a lexicon without such variants keeps the signature caches
    written before #2728 were keyed by.
    """
    clean = normalize_lexicon(lexicon)
    sig = json.dumps(clean, sort_keys=True)
    precedence = _precedence_keys(clean)
    if precedence:
        sig += "\x00order=" + json.dumps(precedence)
    return sig


# ── JSON persistence ─────────────────────────────────────────────────────────

def load_lexicon(path) -> dict[str, str]:
    """Load + normalize a lexicon from a JSON file.

    A missing file, empty file, unreadable file (non-UTF-8 bytes, OS error),
    or non-object JSON yields ``{}`` rather than raising — a project simply
    has no lexicon yet. Malformed JSON still raises (caller's choice to
    surface it).
    """
    p = Path(path)
    try:
        if not p.is_file():
            return {}
        raw = p.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        # Same family as a missing file: the lexicon is unreadable, so
        # treat it as not-yet-authored. Malformed JSON (the next step) is
        # a different bug class and still propagates as before.
        return {}
    if not raw:
        return {}
    data = json.loads(raw)
    return normalize_lexicon(data)


def save_lexicon(path, lexicon: Optional[dict]) -> dict[str, str]:
    """Normalize + write a lexicon to ``path`` as pretty JSON (utf-8).

    Returns the normalized dict that was written. Parent dirs are created.
    """
    clean = normalize_lexicon(lexicon)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        # Entry order is precedence for equal-length case variants (#2728);
        # sorting the keys here would change what a reloaded lexicon says.
        json.dumps(clean, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return clean


# ── DB-backed global / per-language dictionary (Expressive-TTS Spec 01) ───────
#
# The JSON ``load_lexicon``/``save_lexicon`` above stay the per-project audiobook
# override. THIS layer is the user-editable, DB-persisted, per-language default
# dictionary surfaced in Settings → Pronunciation. Rows scoped ``language="*"``
# apply to every request; a language row applies only when the request language
# resolves to the same language code, so a German entry never fires on an
# English render. Both layers are pure text substitution — they ride the same
# ReDoS-safe ``apply_lexicon`` matcher, so every engine honors them.

_ALL_LANG = "*"

# Picker spellings the bundled map does not list (same aliases as
# ``TTSBackend._normalize_language_code``).
# Regional variant names ("Portuguese (Brazil)", #3143) scope to their base id.
_LANG_NAME_ALIASES = {"mandarin": "zh", "arabic": "ar", "tagalog": "tl", **_VARIANT_CODES}
# A bare ISO 639 id with optional region/script subtags: en, kbt, es-MX, zh_Hans.
_LANG_TAG_RE = re.compile(r"^([a-z]{2,3})(?:[-_][a-z0-9]{1,8})*$")


def _bundled_language_map() -> tuple[dict[str, str], frozenset[str]]:
    """(lowercase picker name → id, every known id) from the bundled map the
    language picker itself is built from. Pure data — no model import."""
    try:
        from omnivoice.utils.lang_map import LANG_NAME_TO_ID
    except Exception:  # noqa: BLE001 — a missing map degrades to literal codes
        return {}, frozenset()
    return LANG_NAME_TO_ID, frozenset(LANG_NAME_TO_ID.values()) | frozenset(
        _LANG_NAME_ALIASES.values()
    )


def language_scope_key(language: Optional[str]) -> Optional[str]:
    """Resolve a request language or entry scope to one comparable code.

    * ``None`` / ``""`` / ``"Auto"`` → ``None`` (no language pin).
    * ``"*"`` → ``"*"`` (global scope).
    * A known id (``"es"``, ``"kbt"``) → itself; a picker name (``"Spanish"``)
      → its id (``"es"``); a regional tag (``"es-MX"``) → its base id.
    * Anything else → the lowercased literal, so an unrecognized scope only
      ever matches itself instead of a language that shares its first letters.

    Truncating to two letters used to conflate names and codes: ``"Spanish"``
    became ``"sp"``, ``"Estonian"`` became ``"es"`` (Spanish) and ``"kbt"``
    became ``"kb"`` (#2542).
    """
    if language is None:
        return None
    s = " ".join(str(language).split()).lower()
    if not s or s == "auto":
        return None
    if s == _ALL_LANG:
        return _ALL_LANG
    names, ids = _bundled_language_map()
    if s in ids:
        return s
    code = _LANG_NAME_ALIASES.get(s) or names.get(s)
    if code:
        return code
    m = _LANG_TAG_RE.match(s)
    if m:
        return m.group(1)
    return s


def _scope_matcher(language: Optional[str]):
    """Return ``matches(scope) -> bool`` for language-tagged rows of a request.

    ``None`` when the request carries no language pin (only global rows apply).
    A stored two-letter scope that is not a real language id is a prefix the
    old truncating normalizer saved from a typed name (``"sp"`` for Spanish);
    it keeps matching requests that begin with those letters, as it did when
    it was saved. A legacy prefix that IS a real id (``"es"`` saved from
    "Estonian") is indistinguishable from the code and keeps the code meaning.
    """
    req = language_scope_key(language)
    if req is None or req == _ALL_LANG:
        return None
    raw_prefix = " ".join(str(language).split()).lower()[:2]
    _names, ids = _bundled_language_map()

    def matches(scope: str) -> bool:
        key = language_scope_key(scope)
        if key == req:
            return True
        return bool(
            key and len(key) == 2 and ids and key not in ids and key == raw_prefix
        )

    return matches


def _row_profile(e) -> str:
    """The voice (profile) a row is scoped to; ``""`` = every voice."""
    try:
        return (e["profile_id"] or "").strip()
    except (KeyError, IndexError, TypeError):
        return ""


def _overlay(
    base: dict[str, str],
    layer: dict[str, str],
    buckets: Optional[dict[tuple[int, object], list[str]]] = None,
) -> None:
    """Merge ``layer`` over ``base`` so it wins even against a case variant.

    The matcher breaks equal-length case-variant ties by entry order (#2728),
    so a voice's ``gif`` must land after a language ``GIF`` — and a key that
    already exists moves to the end rather than keeping its older slot.
    Indexing ``base`` by ``(len(term), _ignorecase_key(term))`` keeps large
    dictionary overlays linear while still checking exact ``re.IGNORECASE``
    equivalence within each bucket (``Straße`` and ``STRASSE`` stay distinct).
    """
    if not layer:
        return
    if buckets is None:
        buckets = {}
        for k in base:
            buckets.setdefault((len(k), _ignorecase_key(k)), []).append(k)
    for term, value in layer.items():
        bkey = (len(term), _ignorecase_key(term))
        candidates = buckets.get(bkey)
        if candidates:
            if len(candidates) == 1 and candidates[0] == term:
                base.pop(term, None)
                candidates.clear()
            else:
                same = re.compile(re.escape(term), re.IGNORECASE)
                remaining: list[str] = []
                for old in candidates:
                    if old == term or same.fullmatch(old) is not None:
                        base.pop(old, None)
                    else:
                        remaining.append(old)
                candidates[:] = remaining
        base.pop(term, None)
        base[term] = value
        buckets.setdefault(bkey, []).append(term)


def normalize_context_phrases(value: Optional[str], *, max_chars: Optional[int] = None) -> tuple[str, ...]:
    """Split raw ``preceded_by`` / ``followed_by`` text into canonical phrases.

    Phrases are separated by commas, pipes, or newlines. Empty items go away,
    internal whitespace collapses to a single ASCII space, and duplicates are
    removed while preserving order. Malformed non-string values log a warning
    and degrade to ``()`` so pronunciation never crashes synthesis.

    With ``max_chars``, stop at the first phrase that takes the ``", "``-joined
    form past it. The result is then over the limit, as the full one would be,
    and the duplicate scan stays bounded by the limit on an oversized import.
    """
    if value is None:
        return ()
    if not isinstance(value, str):
        logger.warning("Ignoring non-string pronunciation context value (%s)", type(value).__name__)
        return ()
    raw = value.strip()
    if not raw:
        return ()
    out: list[str] = []
    joined_len = -2  # the first phrase gets no ", " before it
    for part in _CONTEXT_SPLIT_RE.split(raw):
        cleaned = " ".join(part.split())
        if not cleaned:
            continue
        # Same equivalence the matcher uses (re.IGNORECASE), not casefold:
        # ``Straße`` and ``STRASSE`` match different text and must both stay.
        same = re.compile(re.escape(cleaned), re.IGNORECASE)
        if any(same.fullmatch(prev) for prev in out):
            continue
        out.append(cleaned)
        joined_len += len(cleaned) + 2
        if max_chars is not None and joined_len > max_chars:
            break
    return tuple(out)


def format_context_phrases(value: Optional[str]) -> str:
    """Canonical string representation of comma-separated context phrases."""
    return ", ".join(normalize_context_phrases(value))


def canonical_context(value: Optional[str]) -> str:
    """Canonical context text, or ``ValueError`` when it exceeds the stored limit.

    The limit applies to the canonical form that is saved (normalizing can add
    a space after each separator), so an accepted value is never truncated.
    """
    canonical = ", ".join(normalize_context_phrases(value, max_chars=MAX_CONTEXT_CHARS))
    if len(canonical) > MAX_CONTEXT_CHARS:
        raise ValueError(f"must be at most {MAX_CONTEXT_CHARS} characters")
    return canonical


@dataclass(frozen=True)
class _PhraseMatcher:
    phrase: str
    preceded_re: re.Pattern[str]
    followed_re: re.Pattern[str]
    need_start_boundary: bool
    need_end_boundary: bool
    window: int


def _compile_phrase_matcher(phrase: str) -> _PhraseMatcher:
    words = phrase.split()
    body = r"\s+".join(re.escape(w) for w in words)
    return _PhraseMatcher(
        phrase=phrase,
        preceded_re=re.compile(body + r"\Z", re.IGNORECASE),
        followed_re=re.compile(r"\A" + body, re.IGNORECASE),
        need_start_boundary=_in_word(phrase[:1]),
        need_end_boundary=_in_word(phrase[-1:]),
        window=max(len(phrase) * 4 + 64, 256),
    )


@dataclass(frozen=True)
class ContextualRule:
    """One enabled pronunciation rule with optional neighbor context constraints."""

    term: str
    replacement: str
    preceded: tuple[_PhraseMatcher, ...]
    followed: tuple[_PhraseMatcher, ...]
    scope_rank: int
    order_index: int
    term_re: re.Pattern[str]
    notation_rank: int = 0


def _row_context(e, field: str) -> str:
    try:
        val = e[field]
    except (KeyError, IndexError, TypeError):
        return ""
    if val is None:
        return ""
    if not isinstance(val, str):
        logger.warning("Ignoring non-string %s on pronunciation row (%s)", field, type(val).__name__)
        return ""
    return val[:MAX_CONTEXT_CHARS]


# Spaces, quotes and brackets skipped between a term and its neighbor. A
# longer run means no neighbor; the cap keeps repeated scans of one run linear.
_MAX_WRAPPER_RUN = 64


def _make_contextual_rule(
    term: str,
    replacement: str,
    *,
    preceded_by: str = "",
    followed_by: str = "",
    scope_rank: int = 0,
    order_index: int = 0,
    notation_rank: int = 0,
) -> ContextualRule:
    pre_phrases = sorted(normalize_context_phrases(preceded_by), key=len, reverse=True)
    fol_phrases = sorted(normalize_context_phrases(followed_by), key=len, reverse=True)
    return ContextualRule(
        term=term,
        replacement=replacement,
        preceded=tuple(_compile_phrase_matcher(p) for p in pre_phrases),
        followed=tuple(_compile_phrase_matcher(p) for p in fol_phrases),
        scope_rank=scope_rank,
        order_index=order_index,
        term_re=re.compile(re.escape(term), re.IGNORECASE),
        notation_rank=notation_rank,
    )


# The literal neighbor (only whitespace skipped) is tried first, so a saved
# phrase that itself holds an apostrophe or quote (``James’``, ``'em``) can
# match; then quotes and brackets are skipped too.
_NEIGHBOR_SKIPS = (str.isspace, _is_context_wrapper)


def _left_edges(text: str, term_start: int) -> list[int]:
    """Candidate ends of the left neighbor, literal first."""
    stop = max(0, term_start - _MAX_WRAPPER_RUN)
    out: list[int] = []
    for skip in _NEIGHBOR_SKIPS:
        i = term_start
        while i > stop and skip(text[i - 1]):
            i -= 1
        if i > 0 and not (i == stop and skip(text[i - 1])) and i not in out:
            out.append(i)
    return out


def _right_edges(text: str, term_end: int) -> list[int]:
    """Candidate starts of the right neighbor, literal first."""
    n = len(text)
    stop = min(n, term_end + _MAX_WRAPPER_RUN)
    out: list[int] = []
    for skip in _NEIGHBOR_SKIPS:
        j = term_end
        while j < stop and skip(text[j]):
            j += 1
        if j < n and not (j == stop and skip(text[j])) and j not in out:
            out.append(j)
    return out


def _match_preceded(text: str, term_start: int, matched_term: str, matchers: tuple[_PhraseMatcher, ...]) -> int:
    if not matchers:
        return 0
    lefts = _left_edges(text, term_start)
    need_term_left = _in_word(matched_term[:1])
    best = 0
    for end_idx in lefts:
        for pm in matchers:
            if len(pm.phrase) <= best:
                break
            if pm.need_end_boundary and need_term_left and end_idx == term_start:
                continue
            win_start = max(0, end_idx - pm.window)
            m = pm.preceded_re.search(text[win_start:end_idx])
            if m is None:
                continue
            abs_start = win_start + m.start()
            if abs_start > 0 and pm.need_start_boundary and _in_word(text[abs_start - 1]):
                continue
            best = len(pm.phrase)
            break
    return best


def _match_followed(text: str, term_end: int, matched_term: str, matchers: tuple[_PhraseMatcher, ...]) -> int:
    if not matchers:
        return 0
    n = len(text)
    rights = _right_edges(text, term_end)
    need_term_right = _in_word(matched_term[-1:])
    best = 0
    for start_idx in rights:
        for pm in matchers:
            if len(pm.phrase) <= best:
                break
            if need_term_right and pm.need_start_boundary and start_idx == term_end:
                continue
            win_end = min(n, start_idx + pm.window)
            m = pm.followed_re.match(text[start_idx:win_end])
            if m is None:
                continue
            abs_end = start_idx + m.end()
            if abs_end < n and pm.need_end_boundary and _in_word(text[abs_end]):
                continue
            best = len(pm.phrase)
            break
    return best


def _pick_contextual_rule(
    rules: list[ContextualRule],
    matched_term: str,
    full_text: str,
    term_start: int,
    term_end: int,
) -> Optional[ContextualRule]:
    best_key: Optional[tuple[int, int, int, int, int]] = None
    best_rule: Optional[ContextualRule] = None
    for rule in rules:
        if rule.term_re.fullmatch(matched_term) is None:
            continue
        pre_len = _match_preceded(full_text, term_start, matched_term, rule.preceded) if rule.preceded else 0
        if rule.preceded and pre_len == 0:
            continue
        fol_len = _match_followed(full_text, term_end, matched_term, rule.followed) if rule.followed else 0
        if rule.followed and fol_len == 0:
            continue
        sides = (1 if rule.preceded else 0) + (1 if rule.followed else 0)
        key = (rule.scope_rank, sides, pre_len + fol_len, rule.notation_rank, rule.order_index)
        if best_key is None or key > best_key:
            best_key = key
            best_rule = rule
    return best_rule


# ``re.IGNORECASE`` on a ``str`` pattern matches two characters when their
# simple lowercase forms are equal or are listed together in the regex engine's
# own extra-case table (``i``/``ı``, ``s``/``ſ``, ``σ``/``ς``, …). That is not
# ``str.casefold``: ``Straße`` and ``STRASSE`` never match each other.
try:
    from _sre import unicode_tolower as _sre_tolower
    from re._casefix import _EXTRA_CASES as _SRE_EXTRA_CASES
except ImportError:  # pragma: no cover — non-CPython: compare by regex only
    _sre_tolower = None
    _SRE_EXTRA_CASES = {}


_IGNORECASE_CHAR_KEYS: dict[str, str] = {}


def _ignorecase_key(term: str) -> object:
    """A key that terms equal under ``re.IGNORECASE`` fullmatch share.

    Each character maps to the smallest member of its regex case class, so
    grouping a dictionary is one dict lookup per term rather than a regex
    comparison against every earlier term. Without the engine's tables the key
    is the length alone and the regex comparison decides.
    """
    if _sre_tolower is None:
        return len(term)
    keys = _IGNORECASE_CHAR_KEYS
    out = []
    for ch in term:
        k = keys.get(ch)
        if k is None:
            lo = _sre_tolower(ord(ch))
            k = keys[ch] = chr(min((lo, *_SRE_EXTRA_CASES.get(lo, ()))))
        out.append(k)
    return "".join(out)


def _group_rules_by_equivalence(rules: list[ContextualRule]) -> list[tuple[list[str], list[ContextualRule]]]:
    """Group rules longest-first by exact length and ``re.IGNORECASE`` equivalence (#2450)."""
    if not rules:
        return []
    by_len: dict[int, dict[object, list[ContextualRule]]] = {}
    for rule in rules:
        by_len.setdefault(len(rule.term), {}).setdefault(_ignorecase_key(rule.term), []).append(rule)
    buckets: list[tuple[list[str], list[ContextualRule]]] = []
    # Rules sharing a key are equivalent; the regex check within a key keeps
    # grouping exact should the key ever be coarser than the engine.
    for key_rules in (rs for length in sorted(by_len, reverse=True) for rs in by_len[length].values()):
        groups: list[tuple[re.Pattern[str], list[str], list[ContextualRule]]] = []
        for rule in key_rules:
            placed = False
            for leader_re, terms, bucket_rules in groups:
                if leader_re.fullmatch(rule.term) is not None:
                    if rule.term not in terms:
                        terms.append(rule.term)
                    bucket_rules.append(rule)
                    placed = True
                    break
            if not placed:
                groups.append((rule.term_re, [rule.term], [rule]))
        for _leader_re, terms, bucket_rules in groups:
            buckets.append((terms, bucket_rules))
    return buckets


def _compile_contextual_buckets(
    rules: list[ContextualRule], *, whole_word: bool = True,
) -> tuple[Optional[re.Pattern[str]], dict[str, tuple[int, list[ContextualRule]]]]:
    buckets = _group_rules_by_equivalence(rules)
    if not buckets:
        return None, {}
    lookup: dict[str, tuple[int, list[ContextualRule]]] = {}
    alts: list[str] = []
    for idx, (terms, bucket_rules) in enumerate(buckets):
        gname = f"term_{idx}"
        lookup[gname] = (len(terms[0]), bucket_rules)
        if len(terms) == 1:
            alts.append(f"(?P<{gname}>{re.escape(terms[0])})")
        else:
            inner = "|".join(re.escape(t) for t in reversed(terms))
            alts.append(f"(?P<{gname}>(?:{inner}))")
    joined = "|".join(alts)
    pattern = re.compile(_whole_word(joined) if whole_word else f"(?:{joined})", re.IGNORECASE)
    return pattern, lookup


def _contextual_matcher(rules: list[ContextualRule]):
    """Build a linear-time context-aware ``text -> text`` substitutor (or ``None``)."""
    if not rules:
        return None
    full_pat, full_lookup = _compile_contextual_buckets(rules)
    if full_pat is None:
        return None
    rules_by_len: dict[int, list[ContextualRule]] = {}
    for r in rules:
        rules_by_len.setdefault(len(r.term), []).append(r)
    lengths = sorted(rules_by_len, reverse=True)
    # One pattern per term length, built on first need: retrying shorter terms
    # after a failed context costs at most one small pattern per length, so
    # memory stays bounded by the dictionary size (not lengths x dictionary).
    # Every term of one length ends at the same place, so these leave out the
    # word-edge checks: the full pattern checked the start, ``ends_word`` the end.
    ends_word = re.compile(_word_edges()[1]).match
    by_len: dict[int, tuple[Optional[re.Pattern[str]], dict[str, tuple[int, list[ContextualRule]]]]] = {}

    def _for_len(length: int):
        cached = by_len.get(length)
        if cached is None:
            cached = by_len[length] = _compile_contextual_buckets(
                rules_by_len[length], whole_word=False)
        return cached

    def _try(m: Optional[re.Match[str]], lookup, text: str) -> Optional[tuple[int, str]]:
        if m is None or m.lastgroup not in lookup:
            return None
        _bucket_len, bucket_rules = lookup[m.lastgroup]
        try:
            chosen = _pick_contextual_rule(bucket_rules, m.group(0), text, m.start(), m.end())
        except Exception as exc:  # noqa: BLE001 — degrade gracefully to untouched span
            logger.warning("Contextual pronunciation match failed; keeping literal span (%s)", exc)
            chosen = None
        return (m.end(), chosen.replacement) if chosen is not None else None

    def _resolve_at(text: str, start: int) -> Optional[tuple[int, str]]:
        """Longest term at ``start`` whose context holds: ``(end, replacement)``."""
        # Alternatives are ordered longest-first, so the full pattern yields the
        # longest term at ``start``; only strictly shorter lengths are retried.
        m = full_pat.match(text, start)
        if m is None:
            return None
        hit = _try(m, full_lookup, text)
        if hit is not None:
            return hit
        first_len = full_lookup[m.lastgroup][0] if m.lastgroup in full_lookup else lengths[0] + 1
        for length in lengths:
            if length >= first_len:
                continue
            pat, lookup = _for_len(length)
            if pat is None:
                continue
            shorter = pat.match(text, start)
            if shorter is None or ends_word(text, shorter.end()) is None:
                continue
            hit = _try(shorter, lookup, text)
            if hit is not None:
                return hit
        return None

    def _substitute(text: str, hits: Optional[list] = None) -> str:
        # A span whose context fails is not consumed: shorter terms at the same
        # start are tried, then the scan moves one character on, so an
        # overlapping term (``York Times`` after a ``New York`` that wanted
        # ``City``) still gets its turn. Replacements are never rescanned.
        out: list[str] = []
        emitted = 0
        pos = 0
        while pos < len(text):
            m = full_pat.search(text, pos)
            if m is None:
                break
            hit = _resolve_at(text, m.start())
            if hit is None:
                pos = m.start() + 1
                continue
            end, replacement = hit
            out.append(text[emitted:m.start()])
            out.append(replacement)
            if hits is not None:
                hits.append((m.start(), end, replacement))
            emitted = pos = max(end, m.start() + 1)
        out.append(text[emitted:])
        return "".join(out)

    return _substitute


def rules_for_language(
    entries,
    language: Optional[str],
    profile_id: Optional[str] = None,
    *,
    engine=None,
) -> list[ContextualRule]:
    """Return active pronunciation rules in scope as ``ContextualRule`` objects.

    Includes ``respelling`` rules plus phoneme entries whose type ``engine``
    natively honors (lowered to inline engine markup). Unsupported phoneme
    notations stay inert, so a respelling fallback still takes over.
    """
    scope_matches = _scope_matcher(language)
    voice = (profile_id or "").strip()
    supported = frozenset(phoneme_formats_for_engine(engine))
    out: list[ContextualRule] = []
    for order_index, e in enumerate(entries or []):
        try:
            if not int(e["enabled"]):
                continue
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        term = (e["term"] or "").strip()
        if not term:
            continue
        etype = (e["type"] or "respelling").strip().lower()
        raw_rep = e["replacement"] if e["replacement"] is not None else ""
        if etype == "respelling":
            replacement = str(raw_rep)
            notation_rank = 0
        elif etype in supported:
            lowered = format_phoneme_markup(etype, str(raw_rep))
            if lowered is None:
                continue
            replacement = lowered
            notation_rank = 1
        else:
            continue
        row_voice = _row_profile(e)
        if row_voice and row_voice != voice:
            continue
        scope = (e["language"] or _ALL_LANG).strip() or _ALL_LANG
        if scope == _ALL_LANG:
            rank = 2 if row_voice else 0
        elif scope_matches is not None and scope_matches(scope):
            rank = 3 if row_voice else 1
        else:
            continue
        out.append(_make_contextual_rule(
            term,
            replacement,
            preceded_by=_row_context(e, "preceded_by"),
            followed_by=_row_context(e, "followed_by"),
            scope_rank=rank,
            order_index=order_index,
            notation_rank=notation_rank,
        ))
    return out


def active_terms_for_language(
    entries,
    language: Optional[str],
    profile_id: Optional[str] = None,
    *,
    engine=None,
) -> list[str]:
    """Unique active pronunciation terms in scope, longest-first (for dry-run UI)."""
    seen: list[str] = []
    seen_set: set[str] = set()
    for rule in rules_for_language(entries, language, profile_id, engine=engine):
        if rule.term not in seen_set:
            seen_set.add(rule.term)
            seen.append(rule.term)
    seen.sort(key=len, reverse=True)
    return seen


def _set_layer_entry(layer: dict[str, str], term: str, replacement: str) -> None:
    """Insert ``term`` at the end of ``layer`` so newer rows beat earlier variants."""
    layer.pop(term, None)
    layer[term] = replacement


def entries_for_language(
    entries,
    language: Optional[str],
    profile_id: Optional[str] = None,
    *,
    engine=None,
) -> dict[str, str]:
    """Collapse unconditional DB rows into a ``{term: replacement}`` map for ``apply_lexicon``.

    Filters to ``enabled`` rows whose scope is global (``*``) OR whose language
    resolves to the request language (see ``language_scope_key``). When ``engine``
    declares phoneme support (e.g. ``cmu`` on OmniVoice), honored phoneme rows
    lower to inline markup and win over same-scope ``respelling`` fallbacks;
    unsupported phoneme rows stay skipped so ``respelling`` fallbacks still apply
    and unsupported phonemes never mangle the grapheme stream. Contextual entries
    (with ``preceded_by`` or ``followed_by``) are excluded here and handled by
    ``apply_pronunciation``.
    """
    scope_matches = _scope_matcher(language)
    voice = (profile_id or "").strip()
    supported = frozenset(phoneme_formats_for_engine(engine))
    # Layers, least to most specific: global, language, voice, voice+language.
    # Each layer stores respellings separately from lowered phonemes so an
    # honored phoneme wins over a respelling fallback in the same scope while a
    # higher-specificity scope (voice / language) still wins overall.
    respelling_layers: list[dict[str, str]] = [{}, {}, {}, {}]
    phoneme_layers: list[dict[str, str]] = [{}, {}, {}, {}]
    for e in entries:
        try:
            if not int(e["enabled"]):
                continue
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        term = (e["term"] or "").strip()
        if not term:
            continue
        etype = (e["type"] or "respelling").strip().lower()
        raw_rep = e["replacement"] if e["replacement"] is not None else ""
        if etype == "respelling":
            replacement = str(raw_rep)
            target_layers = respelling_layers
        elif etype in supported:
            lowered = format_phoneme_markup(etype, str(raw_rep))
            if lowered is None:
                continue
            replacement = lowered
            target_layers = phoneme_layers
        else:
            continue
        if normalize_context_phrases(_row_context(e, "preceded_by")) or normalize_context_phrases(_row_context(e, "followed_by")):
            continue
        row_voice = _row_profile(e)
        if row_voice and row_voice != voice:
            continue
        scope = (e["language"] or _ALL_LANG).strip() or _ALL_LANG
        if scope == _ALL_LANG:
            _set_layer_entry(target_layers[2 if row_voice else 0], term, replacement)
        elif scope_matches is not None and scope_matches(scope):
            _set_layer_entry(target_layers[3 if row_voice else 1], term, replacement)
    merged = dict(respelling_layers[0])
    has_overlays = bool(phoneme_layers[0]) or any(
        respelling_layers[i] or phoneme_layers[i] for i in (1, 2, 3)
    )
    if has_overlays:
        buckets: dict[tuple[int, object], list[str]] = {}
        for k in merged:
            buckets.setdefault((len(k), _ignorecase_key(k)), []).append(k)
        if phoneme_layers[0]:
            _overlay(merged, phoneme_layers[0], buckets)
        for layer_idx in (1, 2, 3):
            if respelling_layers[layer_idx]:
                _overlay(merged, respelling_layers[layer_idx], buckets)
            if phoneme_layers[layer_idx]:
                _overlay(merged, phoneme_layers[layer_idx], buckets)
    return merged


def _inert_entry_matches_segments(entry, term: str, segments: list[str]) -> bool:
    """True when ``term`` (and any stored context) matches a non-override segment."""
    pat = re.compile(_whole_word(re.escape(term)), re.IGNORECASE)
    pre = _row_context(entry, "preceded_by")
    fol = _row_context(entry, "followed_by")
    rule = _make_contextual_rule(term, "", preceded_by=pre, followed_by=fol) if (pre or fol) else None
    for seg in segments:
        if not seg:
            continue
        for m in pat.finditer(seg):
            # Guard combining-mark word boundaries (Indic matras, Arabic/Urdu harakat, NFD accents).
            if _in_word(term[:1]) and m.start() > 0 and _in_word(seg[m.start() - 1]):
                continue
            if _in_word(term[-1:]) and m.end() < len(seg) and _in_word(seg[m.end()]):
                continue
            if rule is not None:
                if rule.preceded and _match_preceded(seg, m.start(), m.group(0), rule.preceded) == 0:
                    continue
                if rule.followed and _match_followed(seg, m.end(), m.group(0), rule.followed) == 0:
                    continue
            return True
    return False


def inert_entries_for_language(
    entries,
    language: str | None,
    profile_id: Optional[str] = None,
    *,
    engine=None,
    text: Optional[str] = None,
) -> list[dict]:
    """Enabled entries that MATCH the language/voice but cannot be applied on ``engine``.

    Settings offers three notations — Respelling, IPA, CMU. Respelling applies
    everywhere, and phoneme rows apply where ``engine`` supports their format
    (e.g. CMU on OmniVoice). Phoneme rows whose format is not supported by
    ``engine`` (or when ``engine`` is unspecified) are dropped before matching
    and reported here (#1949) so dry-runs never silently claim nothing matched.

    When ``text`` is provided (such as from ``/pronunciation/test``), filter
    results to terms whose word boundaries and optional context actually match
    ``text`` outside ``[[...]]`` overrides and ``[...]`` tags so unrelated rows
    never add noise.
    """
    if text is not None and not text:
        return []
    plain_segments = _plain_text_segments(text) if text is not None else None
    folded_segments = (
        [_ignorecase_key(seg) for seg in plain_segments if seg]
        if plain_segments is not None and _sre_tolower is not None
        else None
    )
    scope_matches = _scope_matcher(language)
    supported = frozenset(phoneme_formats_for_engine(engine))
    seen: set[tuple[object, str]] = set()
    out: list[dict] = []
    for e in entries or []:
        try:
            if not int(e["enabled"]):
                continue
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        term = (e["term"] or "").strip()
        if not term:
            continue
        etype = (e["type"] or "respelling").strip().lower()
        raw_rep = e["replacement"] if e["replacement"] is not None else ""
        if etype == "respelling" or (etype in supported and phonemes_ok(etype, str(raw_rep))):
            continue
        row_voice = _row_profile(e)
        if row_voice and row_voice != (profile_id or "").strip():
            continue
        scope = (e["language"] or _ALL_LANG).strip() or _ALL_LANG
        if scope != _ALL_LANG and (scope_matches is None or not scope_matches(scope)):
            continue
        term_key = _ignorecase_key(term)
        key = (term_key, etype)
        if key in seen:
            continue
        if (
            folded_segments is not None
            and isinstance(term_key, str)
            and not any(isinstance(fseg, str) and term_key in fseg for fseg in folded_segments)
        ):
            continue
        if plain_segments is not None and not _inert_entry_matches_segments(e, term, plain_segments):
            continue
        seen.add(key)
        out.append({"term": term, "type": etype})
    return out


# ── Inline one-off override:  [[term|replacement]]  /  [[replacement]] ─────────
#
# Double brackets are unambiguous against the single-bracket grammar
# (``[voice:]``/``[pause]``/SSML-lite/``[Name]``): ``_VOICE_RE`` is
# ``\[voice:([^\]\[]*)\]`` — it forbids inner brackets, so it can't span a
# ``[[…]]``; the SSML-lite / pause vocabularies are closed literal sets that
# ``[[…]]`` is not a member of. We resolve ``[[…]]`` BEFORE chunking so the
# splitter never sees it. ReDoS-safe: ``\[\[[^\]]*\]\]`` is a bounded literal
# class, no nested quantifier.
#
#   [[gif|jiff]]      → replaces the literal "gif" → "jiff" for this occurrence
#   [[Nuh-VAD-uh]]    → the bracket content itself is spoken (brackets stripped)
# Bounded inner repetition ({0,256}) keeps this strictly linear: ``[^\]]`` also
# matches ``[``, so an unbounded run of ``[`` with no closing ``]]`` would let the
# engine re-scan O(n) content from O(n) start positions (polynomial ReDoS). The
# bound caps per-position work; an inline override is a short respelling, so 256
# chars is far more than any real ``[[term|replacement]]`` needs.
_INLINE_RE = re.compile(r"\[\[([^\]]{0,256})\]\]")
_SPELL_TAG_RE = re.compile(r"\[(/?)spell\]", re.IGNORECASE)
# Every bracketed span: an inline override (group 1), a multiline
# ``[emotion:...]`` direction, or a single-line ``[...]``. No alternative allows
# an inner bracket (``[[...]]`` is capped), so matching stays linear.
_BRACKET_TOKEN_RE = re.compile(
    r"\[\[([^\]]{0,256})\]\]"
    r"|\[emotion:[^\[\]]*\]"
    r"|\[[^\[\]\n]*\]",
    re.IGNORECASE,
)
_REACTION_TAGS = frozenset(
    tag.lower()
    for tags in (OMNIVOICE_INLINE_TAGS, COSYVOICE_INLINE_TAGS, DRAMA3_INLINE_TAGS)
    for tag in tags
)


def _is_control_tag(tag: str) -> bool:
    """True for a recognised speech control, reaction tag or phoneme markup.

    Only these are protected from the dictionary. Any other bracketed text is
    ordinary text (``docs/specs/01-expressive-tts.md``).
    """
    return (
        tag.lower() in _REACTION_TAGS
        or _CONTROL_TAG_RE.fullmatch(tag) is not None
        or _EMOTION_TAG_RE.fullmatch(tag) is not None
        or CMU_TAG_RE.fullmatch(tag) is not None
    )


def _bracket_terms(
    rows,
    lexicon: Optional[dict] = None,
    *,
    language: Optional[str] = None,
    profile_id: Optional[str] = None,
) -> frozenset[str]:
    """Saved terms in force here that contain a bracket. A disabled entry, or one
    for another language or voice, is not in force."""
    terms = [str(t) for t in normalize_lexicon(lexicon)]
    scope_matches = _scope_matcher(language)
    for row in rows:
        try:
            term = str(row["term"] or "").strip()
            if "[" not in term or not int(row["enabled"]):
                continue
            voice = _row_profile(row)
            if voice and voice != (profile_id or "").strip():
                continue
            scope = (row["language"] or _ALL_LANG).strip() or _ALL_LANG
            if scope != _ALL_LANG and (scope_matches is None or not scope_matches(scope)):
                continue
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        terms.append(term)
    return frozenset(t for t in terms if "[" in t)


def _plain_text_segments(text: str) -> list[str]:
    """Spoken segments of ``text`` outside inline overrides and control tags."""
    if "[" not in text:
        return [text]
    segs: list[str] = []
    last = 0
    for m in _BRACKET_TOKEN_RE.finditer(text):
        if m.group(1) is None and not _is_control_tag(m.group(0)):
            continue
        if m.start() > last:
            segs.append(text[last:m.start()])
        last = m.end()
    if last < len(text):
        segs.append(text[last:])
    return segs


def _inline_replacement(m: re.Match) -> str:
    inner = m.group(1)
    return inner.split("|", 1)[1] if "|" in inner else inner


def has_inline_override(text: Optional[str]) -> bool:
    """True when ``text`` carries a ``[[…]]`` override (cache keys use this)."""
    return bool(text) and "[[" in text and _INLINE_RE.search(text) is not None


def apply_inline_overrides(text: str) -> str:
    """Resolve ``[[…]]`` one-off pronunciation overrides to plain spoken text.

    ``[[term|replacement]]`` → ``replacement`` (the ``term`` half is a label for
    the author; only the replacement is spoken). ``[[replacement]]`` (no pipe) →
    ``replacement`` with the brackets stripped. Empty ``[[]]`` collapses away.
    Applied once per occurrence; nothing persists. Single ``[…]`` tags are left
    untouched (the regex requires a double bracket on both sides).
    """
    if not text or "[[" not in text:
        return text or ""
    return _INLINE_RE.sub(_inline_replacement, text)


def _apply_around_brackets(text: str, matcher, literal_matcher, applied_edits=None) -> str:
    """Apply ``matcher`` to ``text`` but never inside ordinary ``[brackets]``,
    where its phoneme markup would nest; ``literal_matcher`` serves those.

    Both see the whole text, so a context or a term may include brackets. Only
    a replacement that takes in a whole bracket ("Vitamin [B12]") removes it.
    """
    brackets = [m.span() for m in _BRACKET_TOKEN_RE.finditer(text)]
    hits: list[tuple[int, int, str]] = []
    literal_hits: list[tuple[int, int, str]] = []
    if matcher is not None:
        matcher(text, hits)
    if literal_matcher is not None:
        literal_matcher(text, literal_hits)

    edits: list[tuple[int, int, str]] = []
    replaced: set[int] = set()
    at = 0  # hits and brackets both run left to right
    for start, end, replacement in hits:
        while at < len(brackets) and brackets[at][1] <= start:
            at += 1
        last = at
        while last < len(brackets) and brackets[last][0] < end:
            last += 1
        if all(start <= b and e <= end for b, e in brackets[at:last]):
            edits.append((start, end, replacement))
            replaced.update(range(at, last))
    at = 0
    for start, end, replacement in literal_hits:
        while at < len(brackets) and brackets[at][1] < end:
            at += 1
        if at < len(brackets) and brackets[at][0] <= start and at not in replaced:
            edits.append((start, end, replacement))

    out: list[str] = []
    done = 0
    edits.sort()
    if applied_edits is not None:
        applied_edits.extend(edits)
    for start, end, replacement in edits:
        out += (text[done:start], replacement)
        done = end
    out.append(text[done:])
    return "".join(out)


def _record_phoneme_words(
    text: str, edits: list[tuple[int, int, str]], words: list[tuple[str, str | None]],
) -> None:
    """Associate each emitted phoneme tag with its actual matched source term.

    Raw user-supplied tags have no readable word. Record these too, so two
    identical phoneme tags can never be confused if one was typed explicitly.
    Only accepted edits are recorded (blocked bracket matches aren't emitted).
    """
    def raw_tags(value):
        words.extend((tag.group(), None) for tag in CMU_TAG_RE.finditer(value))

    end = 0
    for start, stop, replacement in edits:
        raw_tags(text[end:start])
        if CMU_TAG_RE.fullmatch(replacement):
            words.append((replacement, text[start:stop]))
        else:
            raw_tags(replacement)
        end = stop
    raw_tags(text[end:])


def _phoneme_words_after_spelling(
    text: str, words: list[tuple[str, str | None]],
) -> list[tuple[str, str | None]]:
    """Keep only phoneme tags that survive Generate's emitted SSML spelling.

    Dictionary replacements and explicit overrides can insert or remove
    spelling controls, so the state in the original input is insufficient.
    Scan the actual prepared text without modifying the engine input.
    """
    if not words:
        return []
    tags = list(CMU_TAG_RE.finditer(text))
    if len(tags) != len(words) or any(tag.group() != word[0] for tag, word in zip(tags, words)):
        # A tag formed across replacement boundaries cannot be attributed
        # reliably. A lexical check can be skipped rather than misattribute it.
        return []
    controls = iter(_SPELL_TAG_RE.finditer(text))
    control = next(controls, None)
    depth = 0
    retained = []
    for tag, word in zip(tags, words):
        while control is not None and control.start() < tag.start():
            depth = max(0, depth - 1) if control.group(1) else depth + 1
            control = next(controls, None)
        if not depth:
            retained.append(word)
    return retained


def _apply_matcher_and_overrides(
    text: str,
    matcher,
    *,
    literal_matcher=None,
    lowers_phonemes: bool = False,
    bracket_terms: frozenset[str] = frozenset(),
    phoneme_words: list[tuple[str, str | None]] | None = None,
) -> str:
    """Apply ``matcher`` to the spoken parts of ``text`` and resolve ``[[…]]``.

    With ``lowers_phonemes``, ``literal_matcher`` is the respelling-only matcher
    used inside ``[spell]`` and inside bracketed text that is not a control,
    where phoneme markup would be spelled out or nest its brackets.
    """
    if not text:
        return text or ""
    if not lowers_phonemes:
        literal_matcher = matcher
    if matcher is None and literal_matcher is None:
        result = apply_inline_overrides(text)
        if phoneme_words is not None:
            _record_phoneme_words(result, [], phoneme_words)
        return result

    spell_depth = 0

    def apply(piece: str) -> str:
        edits = [] if phoneme_words is not None else None
        if lowers_phonemes and not spell_depth and "[" in piece:
            result = _apply_around_brackets(piece, matcher, literal_matcher, edits)
        else:
            active = literal_matcher if spell_depth else matcher
            result = active(piece, edits) if active is not None else piece
        if edits is not None:
            _record_phoneme_words(piece, edits, phoneme_words)
        return result

    if "[" not in text:
        return apply(text)

    named_tags = {t.lower() for t in bracket_terms}  # naming a control tag opts it back in
    out: list[str] = []
    last = 0
    for m in _BRACKET_TOKEN_RE.finditer(text):
        tag = m.group(0)
        inline = m.group(1) is not None
        if not inline and not _is_control_tag(tag):
            continue  # ordinary text: matched together with its surroundings
        out.append(apply(text[last:m.start()]))
        last = m.end()
        if inline:
            replacement = _inline_replacement(m)
            out.append(replacement)
            if phoneme_words is not None:
                _record_phoneme_words(replacement, [], phoneme_words)
        elif tag.lower() in named_tags and matcher is not None and (named := matcher(tag)) != tag:
            out.append(named)
            if phoneme_words is not None:
                _record_phoneme_words(tag, [(0, len(tag), named)], phoneme_words)
        else:
            out.append(tag)
            if phoneme_words is not None:
                _record_phoneme_words(tag, [], phoneme_words)
            spell = _SPELL_TAG_RE.fullmatch(tag)
            if spell is not None:
                spell_depth = max(0, spell_depth - 1) if spell.group(1) else spell_depth + 1
    out.append(apply(text[last:]))
    return "".join(out)


def apply_lexicon_and_overrides(text: str, lexicon: Optional[dict]) -> str:
    """Apply ``lexicon`` around inline ``[[…]]`` overrides, then resolve them.

    The dictionary only rewrites text outside the brackets, so an explicit
    ``[[route|route]]`` or ``[[route]]`` is spoken exactly as written even
    when a saved entry respells ``route`` (#3561). Text without an override
    is the plain ``apply_lexicon`` result. Every synthesis path — /generate
    and each longform chapter span — goes through this one function.
    """
    if not text:
        return text or ""
    return _apply_matcher_and_overrides(
        text, _lexicon_matcher(lexicon), bracket_terms=_bracket_terms((), lexicon),
    )


def apply_pronunciation(
    text: str,
    entries=None,
    language: Optional[str] = None,
    *,
    lexicon: Optional[dict] = None,
    profile_id: Optional[str] = None,
    engine=None,
) -> str:
    """Apply the pronunciation dictionary + inline overrides to ``text``.

    Order (load-bearing):
      1. DB dictionary rows (``entries``) filtered to ``language`` (and, when
         ``profile_id`` names a voice, that voice's rows, which win over the
         language/global ones, #3873), honoring phoneme entries supported by
         ``engine`` (lowered to engine inline markup, beating same-scope
         respellings while falling back to respelling elsewhere), + an optional
         per-project ``lexicon`` JSON overlay (project wins on term conflict,
         matching the audiobook layering). When no active rule carries
         ``preceded_by`` / ``followed_by`` context, the flat ``apply_lexicon``
         matcher runs directly. Otherwise the context-aware matcher evaluates
         neighbor phrases in one ReDoS-safe ``O(N)`` pass without rescanning
         replacements.
      2. Inline ``[[…]]`` one-off overrides resolved last, so an inline override
         always wins over any dictionary entry for that occurrence — the
         dictionary never rewrites inside the brackets (#3561).

    A falsy ``text`` / empty dictionary / no inline markers is a pass-through, so
    legacy plain text is byte-identical.
    """
    if not text:
        return text or ""
    rows = entries or []
    rows_key = _rows_key(rows)
    matcher = _cached_matcher(rows, rows_key, language, profile_id, lexicon, engine)
    lowers = bool(phoneme_formats_for_engine(engine)) and "[" in text
    literal = (
        _cached_matcher(rows, rows_key, language, profile_id, lexicon, None)
        if lowers
        else None
    )
    return _apply_matcher_and_overrides(
        text, matcher, literal_matcher=literal, lowers_phonemes=lowers,
        bracket_terms=_bracket_terms(rows, lexicon, language=language, profile_id=profile_id),
    )


def _build_matcher(entries, language: Optional[str], profile_id: Optional[str], lexicon: Optional[dict], engine=None):
    rules = rules_for_language(entries, language, profile_id, engine=engine)
    has_context = any(r.preceded or r.followed for r in rules)
    if not has_context:
        merged = entries_for_language(entries, language, profile_id, engine=engine)
        if lexicon:
            # Project-local JSON overlays the DB defaults; project wins on conflict.
            merged.update(normalize_lexicon(lexicon))
        return _lexicon_matcher(merged)
    base_order = len(rules)
    for idx, (term, replacement) in enumerate(normalize_lexicon(lexicon).items()):
        rules.append(_make_contextual_rule(
            term, replacement, scope_rank=4, order_index=base_order + idx,
        ))
    return _contextual_matcher(rules)


# Building a matcher compiles one alternation over every term, so a batch that
# prepares many segments from one entry snapshot reuses it. Keys hold the row
# values themselves, so an edited dictionary is a new key, never a stale hit.
_ROW_FIELDS = ("enabled", "term", "replacement", "type", "language", "profile_id", "preceded_by", "followed_by")
_MISSING = object()
_MATCHER_CACHE: OrderedDict = OrderedDict()
_MATCHER_CACHE_SIZE = 8
_MATCHER_CACHE_LOCK = threading.Lock()


class _RowsKey:
    """Row values with the hash computed once, so a cache lookup is O(1)."""

    __slots__ = ("values", "_hash")

    def __init__(self, values: tuple) -> None:
        self.values = values
        self._hash = hash(values)

    def __hash__(self) -> int:
        return self._hash

    def __eq__(self, other: object) -> bool:
        return self is other or (
            isinstance(other, _RowsKey) and self._hash == other._hash and self.values == other.values
        )


def _row_value(e, field: str):
    try:
        v = e[field]
    except (KeyError, IndexError, TypeError):
        return _MISSING
    # 1, 1.0 and True compare equal but stringify differently.
    return v if type(v) is str else (type(v).__name__, v)


def _rows_key(entries) -> Optional[_RowsKey]:
    """Cache identity of an entry snapshot, or ``None`` when it cannot be hashed."""
    try:
        return _RowsKey(tuple(tuple(_row_value(e, f) for f in _ROW_FIELDS) for e in entries))
    except TypeError:
        return None


def _cached_matcher(entries, rows_key: Optional[_RowsKey], language, profile_id, lexicon, engine=None):
    lex_key = tuple(normalize_lexicon(lexicon).items())
    phonemes = phoneme_formats_for_engine(engine)
    if rows_key is None:
        return _build_matcher(entries, language, profile_id, lexicon, engine)
    key = (rows_key, language, profile_id, lex_key, phonemes)
    with _MATCHER_CACHE_LOCK:
        if key in _MATCHER_CACHE:
            _MATCHER_CACHE.move_to_end(key)
            return _MATCHER_CACHE[key]
    matcher = _build_matcher(entries, language, profile_id, lexicon, engine)
    with _MATCHER_CACHE_LOCK:
        _MATCHER_CACHE[key] = matcher
        _MATCHER_CACHE.move_to_end(key)
        while len(_MATCHER_CACHE) > _MATCHER_CACHE_SIZE:
            _MATCHER_CACHE.popitem(last=False)
    return matcher


# ── DB load/save ──────────────────────────────────────────────────────────────

# The one entry order every reader shares: later entries win a duplicate or
# equal-length case-variant term, so the list, dry run, synthesis and backup must
# agree on it. A bulk import stamps every row with one ``created_at`` and a
# random ``id``, so ``id`` is no tiebreaker; ``rowid`` grows with each insert
# and keeps the order entries were added (#2552).
ENTRY_ORDER_SQL = "ORDER BY created_at ASC, rowid ASC"


def load_entries_from_db() -> list[dict]:
    """Return every pronunciation_entries row as plain dicts, in entry order.

    Import-light: the DB module is imported lazily so the pure-parser path (and
    the audiobook JSON path) never pull in sqlite/config. Falls back to the
    pre-context 8-column query with a logged warning if an unmigrated database
    lacks ``preceded_by`` / ``followed_by``.
    """
    import sqlite3

    from core.db import db_conn

    with db_conn() as conn:
        try:
            rows = conn.execute(
                "SELECT id, term, replacement, type, language, enabled, created_at, "
                "profile_id, preceded_by, followed_by "
                f"FROM pronunciation_entries {ENTRY_ORDER_SQL}"  # nosec B608 - constant
            ).fetchall()
            return [dict(r) for r in rows]
        except sqlite3.OperationalError as exc:
            logger.warning(
                "pronunciation_entries context columns unavailable (%s); falling back to flat query",
                exc,
            )
            rows = conn.execute(
                "SELECT id, term, replacement, type, language, enabled, created_at, profile_id "
                f"FROM pronunciation_entries {ENTRY_ORDER_SQL}"  # nosec B608 - constant
            ).fetchall()
            out: list[dict] = []
            for r in rows:
                d = dict(r)
                d.setdefault("preceded_by", "")
                d.setdefault("followed_by", "")
                out.append(d)
            return out


def load_dict_for_request(
    language: Optional[str] = None,
    profile_id: Optional[str] = None,
    *,
    engine=None,
) -> dict[str, str]:
    """Convenience: DB rows → ``{term: replacement}`` for a request language.

    Returns ``{}`` (a no-op for ``apply_pronunciation``) if the table is absent
    or the DB can't be opened — pronunciation is never allowed to break synth.
    """
    try:
        return entries_for_language(load_entries_from_db(), language, profile_id, engine=engine)
    except Exception:  # noqa: BLE001 — table missing / DB locked → no-op
        return {}


def dictionary_enabled() -> bool:
    """The shared dictionary switch; explicit inline choices always apply."""
    value = os.environ.get("OMNIVOICE_PRONUNCIATION")
    return value is None or value.strip().lower() not in ("0", "false", "no", "off", "")


# Opt-in, case-sensitive fallback. Keep word-like acronyms (NASA), filenames,
# addresses and identifiers intact, even in otherwise non-English scripts.
_INITIALISM = re.compile(
    r"(?<![\w@/.-])(AI|API|ASR|CPU|CSS|CSV|DNS|DVD|FAQ|FPS|GPU|HTML|HTTP|HTTPS|"
    r"ID|IP|LLM|PDF|PC|SDK|SSD|STT|TTS|UI|URL|USB|UX|VPN|VR|XML)(s?)(?![\w@/-]|\.\w)"
)


def _with_initialisms(matcher):
    """Only respell gaps between matches, never user-supplied replacements."""
    def substitute(text, hits=None):
        saved = []
        if matcher is not None:
            matcher(text, saved)
        # Match against the original string so boundaries and bracket offsets
        # survive length-changing replacements on either side of a term.
        edits = []
        index = 0
        for match in _INITIALISM.finditer(text):
            while index < len(saved) and saved[index][1] <= match.start():
                edits.append(saved[index])
                index += 1
            if index < len(saved) and saved[index][0] < match.end():
                continue
            edits.append((*match.span(), " ".join(match[1]) + match[2]))
        edits.extend(saved[index:])
        if hits is not None:
            hits.extend(edits)
        pieces = []
        offset = 0
        for start, end, replacement in edits:
            pieces.extend((text[offset:start], replacement))
            offset = end
        pieces.append(text[offset:])
        return "".join(pieces)

    return substitute


def prepare_speech_text(
    text: str,
    language: Optional[str] = None,
    *,
    profile_id: Optional[str] = None,
    dictionary: Optional[bool] = None,
    engine=None,
    spell_initialisms: bool = False,
) -> str:
    """Resolve spoken text once, before chunking or building synthesis keys.

    Normalization precedes saved entries, so a replacement or lowered phoneme
    markup is never expanded again. Voice/language scope and inline precedence
    use the same dictionary machinery as the editor. Audiobooks retain their
    project-lexicon path.
    """
    return speech_text_preparer(dictionary=dictionary, engine=engine, spell_initialisms=spell_initialisms)(
        text, language, profile_id=profile_id,
    )


class PreparedText(str):
    """Engine input that carries its readable text when the two differ.

    ``transcript`` is the same speech without lowered phoneme markup
    (respellings kept): what history, reference transcripts and character
    counts store. Any string operation returns a plain ``str``, so read it
    from the value the preparer returned, with :func:`transcript_of`.
    ``phoneme_words`` records the actual source words in tag order for review
    after chunking, where a full transcript would have different boundaries.
    """

    transcript: str
    phoneme_words: tuple[tuple[str, str | None], ...]

    def __new__(cls, spoken: str, transcript: str, phoneme_words=()) -> "PreparedText":
        value = super().__new__(cls, spoken)
        value.transcript = transcript
        value.phoneme_words = tuple(phoneme_words)
        return value


def transcript_of(prepared: str) -> str:
    """The readable text of a preparer's result, as a plain ``str``."""
    return str(getattr(prepared, "transcript", prepared))


def speech_text_preparer(
    *, dictionary: Optional[bool] = None, engine=None, rows=None, spell_initialisms: bool = False,
) -> Callable[..., str]:
    """Snapshot saved entries for one render, including batch/retry attempts.

    Prepared cache inputs and actual inference must use the same substitutions
    even when another request edits the dictionary while a render is running.
    Each new render reads fresh entries; no process-wide cache can go stale.
    ``rows`` supplies the entries for a caller that already loaded them.
    """
    if rows is None:
        enabled = dictionary_enabled() if dictionary is None else dictionary
        try:
            rows = load_entries_from_db() if enabled else []
        except Exception:  # noqa: BLE001 — same missing/locked-DB fallback as Generate
            rows = []
    # Key the snapshot once; every segment of the batch then reuses one matcher.
    rows_key = _rows_key(rows)
    lowering = bool(phoneme_formats_for_engine(engine))

    def prepare(text: str, language: Optional[str] = None, *, profile_id: Optional[str] = None) -> str:
        from services.text_normalization import normalize_for_tts

        # Edge whitespace is never speech, yet some engines count it when they
        # estimate duration; synthesis keys ignore it, so strip it here too.
        normalized = normalize_for_tts(text.strip(), language)
        if not normalized:
            return ""

        bracket_terms = (
            _bracket_terms(rows, language=language, profile_id=profile_id)
            if "[" in normalized else frozenset()
        )

        def substitute(target, phoneme_words=None) -> str:
            matcher = _cached_matcher(rows, rows_key, language, profile_id, None, target)
            lowers = bool(phoneme_formats_for_engine(target)) and "[" in normalized
            literal = (
                _cached_matcher(rows, rows_key, language, profile_id, None, None)
                if lowers
                else None
            )
            if spell_initialisms:
                matcher = _with_initialisms(matcher)
                if lowers:
                    literal = _with_initialisms(literal)
            return _apply_matcher_and_overrides(
                normalized, matcher, literal_matcher=literal, lowers_phonemes=lowers,
                bracket_terms=bracket_terms, phoneme_words=phoneme_words,
            ).strip()

        phoneme_words = [] if lowering else None
        spoken = substitute(engine, phoneme_words)
        if not lowering:
            return spoken
        transcript = substitute(None)
        return spoken if transcript == spoken else PreparedText(
            spoken, transcript, _phoneme_words_after_spelling(spoken, phoneme_words),
        )

    return prepare
