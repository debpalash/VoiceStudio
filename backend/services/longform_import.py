"""Import plain text / EPUB into the chapter-delimited script the audiobook
parser understands.

Both helpers are pure (bytes/str in, script-str out) so they're unit-tested
without a server. EPUB parsing is **stdlib only** (zipfile + ElementTree +
html.parser, plus the shared ``services.text_upload`` decoder) — no new
dependency, no network, consistent with the local-first guarantee. The output
is the same ``# Heading`` + body grammar
:func:`services.audiobook.parse_audiobook_script` already consumes, so import is
just a front door onto the existing pipeline.
"""

from __future__ import annotations

import io
import logging
import posixpath
import re
import zipfile
import zlib
from collections import Counter
from dataclasses import dataclass
from typing import Optional
from html.parser import HTMLParser
from xml.etree import ElementTree as ET
from urllib.parse import unquote, urlsplit

from services.text_upload import bom_encoding, decode_text_upload

# A line that *starts* with a chapter keyword and is short enough to be a title
# (not a sentence that happens to begin with "Chapter"). Anchored, no ambiguous
# quantifiers → ReDoS-safe and applied per-line (short input) anyway.
_CH_RE = re.compile(r"^(?:chapter|part|book|prologue|epilogue|section)\b", re.IGNORECASE)
# Already-present Markdown H1 — if the text has any, we leave it untouched.
_H1_RE = re.compile(r"^[ \t]*#[ \t]+\S", re.MULTILINE)
_CHAPTER_TITLE_MAX = 60
# A lowercase word after the keyword means wrapped prose ("part of her"), unless
# it is the chapter's number ("chapter one", "Book the First").
_CH_NUMBER_RE = re.compile(
    r"(?:the[ \t]+)?(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve"
    r"|(?:thir|four|fif|six|seven|eigh|nine)teen|(?:twen|thir|for|fif|six|seven|eigh|nine)ty"
    r"|first|second|third|(?:four|fif|six|seven|eigh|nin|ten|eleven|twelf)th"
    r"|(?:thir|four|fif|six|seven|eigh|nine)teenth|twentieth|last|[ivxlc]+)"
    r"(?=$|[ \t]*[-:.,(\u2013\u2014])",
    re.IGNORECASE,
)
# Zip-bomb / OOM guards for EPUB ingestion: per-entry and cumulative caps on
# *uncompressed* bytes read from the archive.
_EPUB_MAX_ENTRY_BYTES = 25 * 1024 * 1024
_EPUB_MAX_TOTAL_BYTES = 300 * 1024 * 1024
# An EPUB document declares its own encoding: XML in the declaration, the XHTML
# serialisation additionally in a `<meta charset>`. Both sit in the prologue, so
# only the head of the document is scanned — the patterns never run over a whole
# book, and neither has overlapping quantifiers (ReDoS-safe).
_XML_DECL_ENCODING_RE = re.compile(
    rb"""<\?xml[^>]{0,200}?encoding\s*=\s*["']([A-Za-z0-9_.:+-]{1,40})["']"""
)
_META_CHARSET_RE = re.compile(
    rb"""<meta[^>]{0,400}?charset\s*=\s*["']?\s*([A-Za-z0-9_.:+-]{1,40})""",
    re.IGNORECASE,
)
_DECLARATION_SCAN_BYTES = 1024
# Recognize markup or XML whitespace in BOM-less wide documents. Widest
# first: a UTF-32 LE prefix also starts with its UTF-16 LE counterpart.
_NO_BOM_WIDE_PREFIXES = tuple(
    (char.encode(encoding), encoding)
    for encoding in ("utf-32-le", "utf-32-be", "utf-16-le", "utf-16-be")
    for char in "< \t\r\n"
)

# A footnote mark printed after a word: "1", "[12]", "iv", "b", "*", "\u2020".
_NOTE_MARK_RE = re.compile(
    r"[\[(]?(?:[0-9]{1,4}|[ivxl]{1,6}|[a-z]|[*\u2020\u2021\u00a7\u00b6]{1,4})[\])]?",
    re.IGNORECASE,
)
_NOTES_HEADING_RE = re.compile(r"(?:(?:foot|end)[ -]?)?notes?[ .:]*", re.IGNORECASE)
# Section type given to a document that holds nothing but notes.
_NOTES_ONLY = "notes-only"

logger = logging.getLogger("omnivoice.longform_import")


def _is_book_anchor(href: str) -> bool:
    """True for a link to a place inside the book, not to a website."""
    try:
        reference = urlsplit(href)
    except ValueError:
        return False
    return bool(reference.fragment and not reference.scheme and not reference.netloc)


def _declared_encoding(raw: bytes) -> str | None:
    """The encoding an EPUB document names for itself, as written."""
    head = raw[:_DECLARATION_SCAN_BYTES]
    for pattern in (_XML_DECL_ENCODING_RE, _META_CHARSET_RE):
        match = pattern.search(head)
        if match:
            return match.group(1).decode("ascii", "ignore")
    return None


def _decode_epub_entry(raw: bytes) -> str:
    """Decode one EPUB document by the encoding it actually carries.

    UTF-8 is only the *default* for an XML document — a BOM or an
    ``encoding=``/``charset=`` declaration overrides it, and EPUB 2 books
    (and Calibre conversions of older HTML) routinely declare ISO-8859-1 or a
    CJK code page. Decoding those as UTF-8 with ``errors="ignore"`` silently
    *deleted* every byte their accents, dashes and curly quotes are spelled
    with, so "Le café était fermé" imported — and was narrated — as "Le caf
    tait ferm". ``decode_text_upload`` is the same BOM → UTF-8 →
    Windows-1252 ladder the ``.txt``/``.md`` import branch already uses.
    """
    # A byte-order mark outranks any declaration (XML 1.0 §F), and
    # decode_text_upload owns the one BOM table both front doors read.
    if not bom_encoding(raw):
        for prefix, wide in _NO_BOM_WIDE_PREFIXES:
            if raw.startswith(prefix):
                return raw.decode(wide, errors="replace")
        declared = _declared_encoding(raw)
        if declared:
            try:
                # errors="replace": a mis-declared document still imports, the
                # way an undeclared one does. Nothing here may fail a book.
                return raw.decode(declared, errors="replace")
            except (LookupError, UnicodeError):
                # An encoding Python doesn't have, or a bytes-to-bytes codec
                # such as "hex_codec" — those resolve but refuse to produce
                # text. Guess the way an undeclared document is guessed.
                logger.warning(
                    "EPUB entry declares an encoding that cannot decode text; guessing instead"
                )
    return decode_text_upload(raw)


def _is_chapter_line(line: str) -> bool:
    keyword = _CH_RE.match(line)
    if not keyword or len(line) > _CHAPTER_TITLE_MAX:
        return False
    rest = line[keyword.end():].lstrip(" \t-")
    return not rest[:1].islower() or bool(_CH_NUMBER_RE.match(rest))


def chapterize_plaintext(text: str) -> str:
    """Insert ``# `` headings ahead of obvious chapter-title lines.

    No-op if the text already has Markdown H1 headings (the user has structured
    it). Otherwise short standalone lines beginning with a chapter keyword
    (``Chapter 3``, ``Prologue`` …) become headings; body text is preserved with
    line endings normalized to LF. Text with no detectable breaks falls through
    as a single chapter.
    """
    text = text or ""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if _H1_RE.search(normalized):
        return text
    out = []
    for line in normalized.split("\n"):
        s = line.strip()
        if _is_chapter_line(s):
            out.append(f"# {s}")
        else:
            out.append(line)
    return "\n".join(out)


@dataclass
class _NoteRef:
    """An open element whose text may turn out to be a footnote mark."""

    depth: int  # element-stack depth while it is open
    parts: list[str]  # the title or body parts its text goes to
    start: int
    declared: bool  # marked as a note reference by the book
    raised: bool  # in, or around, a <sup>
    headings_start: int = 0  # length of the page's heading text before it
    had_prose: bool = False  # the page had text to read before it


def _follows_a_word(parts: list[str], end: int) -> bool:
    """True when text on the same line precedes ``parts[end]``.

    Reads only the tail of a few parts: a long paragraph before many marks must
    not be scanned again for each of them.
    """
    for part in reversed(parts[max(0, end - 8):end]):
        line = part[-200:].rpartition("\n")
        if line[2].strip():
            return True
        if line[1] or len(part) > 200:  # a new line, or too much space to tell
            return False
    return False


# Ruby markup repeats its base text: the reading, and brackets for old browsers.
_RUBY_READINGS = {"rt", "rp", "rtc"}


class _TextExtractor(HTMLParser):
    """Extract a chapter heading, visible prose, and EPUB semantic types."""

    _SKIP = {"script", "style", "head"}
    _BREAK = {
        "p", "br", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "ul", "ol",
        "tr", "td", "th", "table", "caption", "thead", "tbody", "tfoot",
        "blockquote", "pre", "hr", "section", "article", "aside", "header",
        "footer", "nav", "main", "figure", "figcaption", "dl", "dt", "dd",
        "address", "details", "summary", "fieldset", "form",
    }
    _PAGEBREAK_CLASS = re.compile(r"page-?(?:break|num(?:ber)?)(?:-rw)?", re.I)
    _VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
    _EPUB_NS = "http://www.idpf.org/2007/ops"
    _STRUCTURAL = {"body", "main", "section", "article", "div"}
    # Notes: reading systems show them on demand, not in the running text.
    _NOTE_TYPES = {"footnote", "footnotes", "endnote", "endnotes", "rearnote", "rearnotes"}
    _NOTE_ROLES = {"doc-footnote", "doc-endnote", "doc-endnotes"}
    _NOTE_LISTS = {"footnotes", "endnotes", "rearnotes", "doc-endnotes"}
    _HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self, *, read_notes: frozenset[int] = frozenset()) -> None:
        super().__init__(convert_charrefs=True)
        self._read_notes = read_notes  # notes to read aloud, by their number on the page
        self._broken_notes: set[int] = set()
        self._parts: list[str] = []
        self._skip_depth = 0
        self._pagebreak_depth = 0
        self._note_depth = 0
        self._sup_depth = 0
        self._reading_depth = 0
        self.has_notes = False
        self.has_note_list = False
        self.note_count = 0
        self._headings: list[str] = []  # visible heading text, one line per heading
        self.has_prose = False  # narratable text besides headings
        self._note_refs: list[_NoteRef] = []
        self._pending_page_gap = False
        self._in_title = False
        self._title_tag = ""
        self._title_parts: list[str] = []
        self.title = ""
        self.epub_types: set[str] = set()
        self._elements: list[tuple[str, dict[str, str], bool, bool, int]] = []

    @classmethod
    def _is_pagebreak(cls, attrs: list[tuple[str, str | None]], types: set[str]) -> bool:
        if "pagebreak" in types:
            return True
        for name, value in attrs:
            tokens = (value or "").split()
            if name == "role" and "doc-pagebreak" in tokens:
                return True
            if name == "class" and any(cls._PAGEBREAK_CLASS.fullmatch(token) for token in tokens):
                return True
        return False

    def _open_note_ref(self, tag: str, attrs: list[tuple[str, str | None]], types: set[str]) -> None:
        values = dict(attrs)
        declared = "noteref" in types or "doc-noteref" in (values.get("role") or "").split()
        # Older books only link the mark to a note inside the book.
        if declared or (tag == "a" and _is_book_anchor(values.get("href") or "")):
            parts = self._title_parts if self._in_title else self._parts
            self._note_refs.append(
                _NoteRef(len(self._elements), parts, len(parts), declared, self._sup_depth > 0,
                         len(self._headings), self.has_prose))

    def _close_note_refs(self) -> None:
        """Drop the text of each closed note reference that is only a mark."""
        while self._note_refs and self._note_refs[-1].depth > len(self._elements):
            ref = self._note_refs.pop()
            if len(ref.parts) - ref.start > 8:
                continue  # too long for a mark; also keeps unclosed links linear
            mark = "".join(ref.parts[ref.start:]).strip()
            if not _NOTE_MARK_RE.fullmatch(mark):
                continue  # a reference spelled out in words belongs to the sentence
            if not ref.declared:
                # Not a number that opens a line, nor an ordinary numeric link.
                if not (ref.raised or mark.startswith("[")) or not _follows_a_word(ref.parts, ref.start):
                    continue
            del ref.parts[ref.start:]
            del self._headings[ref.headings_start:]
            self.has_prose = ref.had_prose

    def _separator(self, tag: str) -> None:
        separator = "\n" if tag in self._BREAK else " "
        # A title becomes one line at the end; until then a mark needs its line breaks.
        (self._title_parts if self._in_title else self._parts).append(separator)

    def _pagebreak_separator(self, tag: str) -> None:
        if tag in self._BREAK and tag not in {"br", "hr"}:
            self._separator(tag)
            self._pending_page_gap = False
        else:
            self._pending_page_gap = True

    def _end_unclosed_readings(self, tag: str) -> None:
        """Close ruby readings whose optional end tag was left out before ``tag``."""
        if tag in {"rt", "rp"}:
            ended = {"rt", "rp"}
        elif tag in {"rb", "rtc"} or (tag in self._BREAK and tag != "br"):
            ended = _RUBY_READINGS  # a block can't be part of a reading: keep its text
        else:
            return
        unclosed: list[str] = []
        for frame in reversed(self._elements):
            if frame[0] == "ruby" and tag not in self._BREAK:
                break  # readings around a nested ruby stay open
            if frame[0] in ended:
                unclosed.append(frame[0])
        for name in unclosed:
            self.handle_endtag(name)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if self._reading_depth:
            self._end_unclosed_readings(tag)
        namespaces = dict(self._elements[-1][1] if self._elements else {"epub": self._EPUB_NS})
        for name, value in attrs:
            if name.startswith("xmlns:"):
                namespaces[name[6:]] = value or ""
        types: set[str] = set()
        for name, value in attrs:
            prefix, separator, local = name.partition(":")
            if separator and local == "type" and namespaces.get(prefix) == self._EPUB_NS:
                types.update((value or "").split())

        is_hidden = tag in self._SKIP
        is_pagebreak = self._is_pagebreak(attrs, types)
        roles = {role for name, value in attrs if name == "role" for role in (value or "").split()}
        note = 0
        if tag not in self._VOID and (types & self._NOTE_TYPES or roles & self._NOTE_ROLES):
            self.note_count += 1
            note = 0 if self.note_count in self._read_notes else self.note_count
        was_in_note = self._note_depth > 0
        if tag not in self._VOID:
            self._elements.append((tag, namespaces, is_hidden, is_pagebreak, note))
            if note:
                self._note_depth += 1
                self.has_notes = True
                self.has_note_list |= bool((types | roles) & self._NOTE_LISTS)
            if tag == "sup":
                self._sup_depth += 1
                for ref in self._note_refs[-1:]:
                    ref.raised = True
            self._reading_depth += tag in _RUBY_READINGS
            self._open_note_ref(tag, attrs, types)
        if is_hidden:
            self._skip_depth += 1
        if tag in self._STRUCTURAL:
            self.epub_types.update(types)

        was_in_pagebreak = self._pagebreak_depth > 0
        if is_pagebreak and not was_in_pagebreak:
            self._pagebreak_separator(tag)
        if is_pagebreak and tag not in self._VOID:
            self._pagebreak_depth += 1

        if (
            tag in ("h1", "h2", "title")
            and not self.title
            and not self._in_title
            and not self._pagebreak_depth
            and not self._note_depth
            and not any(frame[0] in {"script", "style"} for frame in self._elements)
        ):
            self._in_title = True
            self._title_tag = tag
            self._title_parts = []
        if tag in self._HEADINGS and not self.has_prose:
            self._headings.append("\n")
        if tag in self._BREAK and not is_pagebreak and not self._skip_depth and not self._pagebreak_depth and not was_in_note and not self._reading_depth:
            if not (self._in_title and tag == self._title_tag):
                self._separator(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        removed: list[tuple[str, dict[str, str], bool, bool, int]] = []
        for index in range(len(self._elements) - 1, -1, -1):
            if self._elements[index][0] == tag:
                removed = self._elements[index:]
                del self._elements[index:]
                break
        was_in_pagebreak = self._pagebreak_depth > 0
        self._skip_depth -= sum(frame[2] for frame in removed)
        self._pagebreak_depth -= sum(frame[3] for frame in removed)
        self._note_depth -= sum(frame[4] > 0 for frame in removed)
        if removed and not removed[0][4] and not self._note_depth:
            # Its parent ended first. Inside another note that changes nothing.
            self._broken_notes.update(frame[4] for frame in removed if frame[4])
        self._sup_depth -= sum(frame[0] == "sup" for frame in removed)
        self._reading_depth -= sum(frame[0] in _RUBY_READINGS for frame in removed)
        self._close_note_refs()

        if self._in_title and tag == self._title_tag:
            self._in_title = False
            candidate = " ".join("".join(self._title_parts).split())
            if candidate:
                self.title = candidate
            self._title_tag = ""
            self._title_parts = []
        if was_in_pagebreak and not self._pagebreak_depth:
            self._pagebreak_separator(tag)
        elif tag in self._BREAK and tag not in self._VOID and not self._skip_depth and not self._note_depth:
            if self._in_title:
                self._title_parts.append(" ")
            else:
                self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._pagebreak_depth or self._note_depth or any(frame[0] in {"script", "style"} for frame in self._elements):
            return
        if self._reading_depth or (self._skip_depth and not self._in_title):
            return
        if self._pending_page_gap:
            destination = self._title_parts if self._in_title else self._parts
            previous = destination[-1] if destination else ""
            if previous and not previous[-1].isspace() and data and not data[0].isspace():
                destination.append(" ")
            self._pending_page_gap = False
        if not self.has_prose and data.strip() and not self._skip_depth:
            if any(frame[0] in self._HEADINGS for frame in self._elements):
                self._headings.append(data)
            else:
                self.has_prose = True
        if self._in_title:
            self._title_parts.append(data)
            return
        self._parts.append(data)

    def unclosed_notes(self) -> frozenset[int]:
        """Notes that never ended, so the text after them was taken for the note."""
        return frozenset(self._broken_notes.union(frame[4] for frame in self._elements if frame[4]))

    def is_notes_page(self) -> bool:
        """True when the page holds notes and nothing else to read.

        Beside single notes the page's first heading has to name them:
        "Footnotes" does, "Part Two" does not, even with a "Notes" heading above
        its footnote. Without any heading it takes more than one note: a page
        left with a single footnote may as well be part of the story.
        """
        if not self.has_notes or self.has_prose:
            return False
        headings = [" ".join(line.split()) for line in "".join(self._headings).split("\n")]
        headings = [line for line in headings if line]
        if not headings:
            return self.has_note_list or self.note_count > 1
        return self.has_note_list or bool(_NOTES_HEADING_RE.fullmatch(headings[0]))

    def text(self) -> str:
        raw = "".join(self._parts)
        lines = [ln.strip() for ln in raw.split("\n")]
        out: list[str] = []
        for ln in lines:
            if ln or (out and out[-1]):
                out.append(ln)
        return "\n".join(out).strip()


def _html_to_title_body(xhtml: str) -> tuple[str, str]:
    """Title and narratable text of one XHTML document."""
    _types, title, body = _html_extract(xhtml)
    return title, body


_MAX_UNCLOSED_NOTE_LEVELS = 4  # each one reads the page again


def _parse_xhtml(xhtml: str, *, read_notes: frozenset[int] = frozenset()) -> _TextExtractor:
    """Read one XHTML entry; whatever was read before the parser gave up is kept."""
    extractor = _TextExtractor(read_notes=read_notes)
    try:
        extractor.feed(xhtml)
        extractor.close()
    except Exception:
        logger.warning(
            "EPUB entry: HTML parsing failed part-way; importing the text read before the error",
            exc_info=True,
        )
    return extractor


def _html_extract(xhtml: str) -> tuple[set[str], str, str]:
    """Parse one XHTML entry into its structural epub types, title and body."""
    extractor = _parse_xhtml(xhtml)
    read: frozenset[int] = frozenset()
    for _ in range(_MAX_UNCLOSED_NOTE_LEVELS):
        # Nothing tells where such a note ends: read it rather than lose the chapter.
        # Reading it can show that a note inside it never ended either.
        unclosed = extractor.unclosed_notes()
        if not unclosed:
            break
        read |= unclosed
        extractor = _parse_xhtml(xhtml, read_notes=read)
    body = extractor.text()
    title = extractor.title
    if title:
        first, newline, rest = body.partition("\n")
        if first == title:
            body = rest.lstrip("\n") if newline else ""
    if extractor.is_notes_page():
        return {_NOTES_ONLY}, title, body
    return extractor.epub_types, title, body


_OPF_NS = {"opf": "http://www.idpf.org/2007/opf", "c": "urn:oasis:names:tc:opendocument:xmlns:container"}


def _member_path(base: str, href: str) -> str:
    """Resolve an EPUB URI reference to its ZIP member, decoding exactly once."""
    try:
        reference = urlsplit(href)
        if re.search(r"%(?![0-9A-Fa-f]{2})", reference.path):
            return ""
        decoded_path = unquote(reference.path, errors="strict")
    except (TypeError, UnicodeError, ValueError):
        return ""
    if reference.scheme or reference.netloc:
        return ""  # remote references are never book members
    return posixpath.normpath(posixpath.join(base, decoded_path))


def _opf_path(zf: zipfile.ZipFile, budget: _ReadBudget) -> str:
    container = _read_member(zf, "META-INF/container.xml", budget, required=True)
    # The EPUB is a local file the user chose to import (not a remote/untrusted
    # surface); stdlib ElementTree doesn't expand external entities by default.
    try:
        root = ET.fromstring(container)  # nosec B314
    except ET.ParseError as e:
        raise ValueError(f"EPUB container.xml is not well-formed XML: {e}") from e
    rootfile = root.find(".//c:rootfiles/c:rootfile", _OPF_NS)
    if rootfile is None or not rootfile.get("full-path"):
        raise ValueError("EPUB container.xml has no rootfile")
    return _member_path("", rootfile.get("full-path"))


_BODY_TYPES = {
    "bodymatter", "chapter", "part", "prologue", "epilogue", "introduction",
    "preface", "foreword", "volume",
}
# EPUB 3 structural-semantics values for matter that is not read aloud.
_ANCILLARY_TYPES = {
    "frontmatter", "backmatter", "cover", "titlepage", "halftitlepage",
    "copyright-page", "toc", "landmarks", "dedication", "acknowledgments",
    "imprint", "colophon", "contributors", "other-credits", "epigraph",
    "loi", "lot", "index", "glossary", "bibliography", "appendix", _NOTES_ONLY,
}
_ANCILLARY_TITLE_RE = re.compile(
    r"^(?:"
    r"cover|half[ -]?title|title[ -]?page|copyright|dedication|contents|"
    r"table[ -]of[ -]contents|acknowledg\w*|"
    r"about[ -]the[ -](?:author|illustrator|book)|about[ -]the[ -]publisher|"
    r"also[ -]by|also[ -]available|praise[ -]for|imprint|colophon|newsletter|"
    r"look[ -]out[ -]for|(?:other[ -])?(?:works|books|titles)[ -]by|"
    r"footnotes?|endnotes?"
    r")\b",
    re.IGNORECASE,
)


def _is_ancillary(types: set[str], title: str | None) -> bool:
    if types & _BODY_TYPES:
        return False
    if types & _ANCILLARY_TYPES:
        return True
    return bool(title and _ANCILLARY_TITLE_RE.match(title.strip()))


def _landmarks_start(navs, nav_dir: str, type_attribute: str, local_name) -> Optional[str]:
    """Return the first EPUB landmark that declares the start of body matter."""
    for nav in navs:
        if "landmarks" not in nav.get(type_attribute, "").split():
            continue
        for element in nav.iter():
            href = element.get("href")
            if (
                local_name(element) == "a"
                and href
                and "bodymatter" in element.get(type_attribute, "").split()
            ):
                return _member_path(nav_dir, href) or None
    return None


def _label_text(label: ET.Element) -> str:
    """Text of a navigation label, without ruby readings."""
    parts: list[str] = []
    pending: list[ET.Element | str] = [label]
    while pending:
        node = pending.pop()
        if isinstance(node, str):
            parts.append(node)
            continue
        for child in reversed(node):
            pending.append(child.tail or "")
            if child.tag.rsplit("}", 1)[-1] not in _RUBY_READINGS:
                pending.append(child)
        pending.append(node.text or "")
    return "".join(parts)


def _toc_titles(
    zf: zipfile.ZipFile, base: str, nav_hrefs: list[str], names: set[str], budget: _ReadBudget
) -> tuple[dict[str, str], Optional[str]]:
    """
    Returns ``(titles, body_start)``. ``body_start`` is the member path the EPUB 3
    ``landmarks`` list marks as ``bodymatter`` (where the book proper begins), or
    ``None`` when the navigation declares no such entry.

    Navigation files use the same bounded reader as every other archive member.
    """
    nav_titles: dict[str, str] = {}
    ncx_titles: dict[str, str] = {}
    body_start: Optional[str] = None
    for href in nav_hrefs:
        full = _member_path(base, href)
        if full not in names:
            continue
        raw = _read_member(zf, full, budget)
        if raw is None:
            continue
        try:
            root = ET.fromstring(_decode_epub_entry(raw))  # nosec B314 — bounded local EPUB XML
        except ET.ParseError:
            logger.warning("Malformed EPUB navigation; using chapter headings", exc_info=True)
            continue
        pairs: list[tuple[str, str]] = []

        def local_name(element):
            return element.tag.rsplit("}", 1)[-1]

        nav_dir = posixpath.dirname(full)
        if local_name(root) == "ncx":
            target = ncx_titles
            for point in root.iter():
                if local_name(point) != "navPoint":
                    continue
                label = next((child for child in point if local_name(child) == "navLabel"), None)
                content = next((child for child in point if local_name(child) == "content"), None)
                if label is not None and content is not None and content.get("src"):
                    pairs.append((content.get("src"), "".join(label.itertext())))
        else:
            target = nav_titles
            navs = [element for element in root.iter() if local_name(element) == "nav"]
            type_attribute = "{http://www.idpf.org/2007/ops}type"
            toc = [nav for nav in navs if "toc" in nav.get(type_attribute, "").split()]
            # Legacy untyped navs are supported, but landmarks/page lists never name chapters.
            scopes = toc or [nav for nav in navs if not nav.get(type_attribute)]
            for scope in scopes:
                for anchor in scope.iter():
                    if local_name(anchor) == "a" and anchor.get("href"):
                        pairs.append((anchor.get("href"), _label_text(anchor)))
            if body_start is None:
                body_start = _landmarks_start(navs, nav_dir, type_attribute, local_name)
        for src, label in pairs:
            path = _member_path(nav_dir, src)
            label = " ".join(label.split())
            if path and label:
                target.setdefault(path, label)
    return {**ncx_titles, **nav_titles}, body_start


# Short unlisted pages before the narrative are usually publisher furniture
# (a teaser, epigraph, or blurb), rather than chapters to narrate.
_FRONT_MATTER_MAX_WORDS = 400


def _front_matter_end(
    sections: list, toc: dict[str, str], declared: Optional[str]
) -> tuple[int, bool]:
    """Return the inferred reading start and whether the publisher declared it."""
    if declared is not None:
        for i, section in enumerate(sections):
            if section[0] == declared:
                return i, True
    for i, (path, types, _heading, _body) in enumerate(sections):
        if path in toc and not _is_ancillary(types, toc[path]):
            return i, False
    return 0, False


def _book_start_index(sections: list, toc: dict[str, str], declared: Optional[str]) -> int:
    return _front_matter_end(sections, toc, declared)[0]


class _ReadBudget:
    """Zip-bomb guard shared by every EPUB member read.

    ``max_entry_bytes`` bounds one member's *uncompressed* size, ``max_total_bytes``
    the running total across all members read (``used``). Both are applied
    before decompression, from the central directory's ``file_size``.
    """

    def __init__(self, max_entry_bytes: int, max_total_bytes: int) -> None:
        self.max_entry_bytes = max_entry_bytes
        self.max_total_bytes = max_total_bytes
        self.used = 0

    def allows(self, info: zipfile.ZipInfo) -> bool:
        return info.file_size <= self.max_entry_bytes and self.used + info.file_size <= self.max_total_bytes


# EPUB OCF allows only STORED (0) and DEFLATED (8). Python's stdlib
# ZipExtFile._read1() ignores the requested read(n) bound for bzip2/lzma and
# decompresses the entire chunk unbounded before slicing.
_EPUB_ALLOWED_COMPRESS_TYPES = frozenset({zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED})
_EPUB_READ_CHUNK_BYTES = 64 * 1024


def _read_member(zf: zipfile.ZipFile, name: str, budget: _ReadBudget, *, required: bool = False) -> bytes | None:
    """Read one EPUB member within ``budget``; ``None`` when missing or over the limits.

    ``required`` members (container.xml, the OPF) raise instead of returning
    ``None`` when they are missing or oversized — without them there is no
    book to import, and a crafted upload must not decompress an unbounded member.
    """
    try:
        info = zf.getinfo(name)
    except KeyError:
        if required:
            raise ValueError(f"not a valid EPUB: {name!r} is missing")
        return None
    if info.compress_type not in _EPUB_ALLOWED_COMPRESS_TYPES:
        if required:
            raise ValueError(f"EPUB member {name!r} uses an unsupported compression method")
        return None
    if not budget.allows(info):
        if required:
            raise ValueError(f"EPUB member {name!r} exceeds the import size limit")
        return None
    remaining = min(budget.max_entry_bytes, budget.max_total_bytes - budget.used)
    if remaining < 0:
        if required:
            raise ValueError(f"EPUB member {name!r} exceeds the import size limit")
        return None
    buf = bytearray()
    exceeded = False
    try:
        # Stream in bounded chunks instead of zf.read(name): zf.read() calls
        # fp.read() with MAX_N, so a spoofed central-directory file_size makes
        # zlib decompress the whole stream into memory before slicing/CRC check.
        with zf.open(name) as src:
            while True:
                chunk = src.read(min(_EPUB_READ_CHUNK_BYTES, remaining - len(buf) + 1))
                if not chunk:
                    break
                if len(buf) + len(chunk) > remaining:
                    exceeded = True
                    break
                buf.extend(chunk)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, zlib.error) as e:
        raise ValueError(f"EPUB member {name!r} is unreadable") from e
    if exceeded:
        raise ValueError(f"EPUB member {name!r} exceeds the import size limit")
    budget.used += len(buf)
    return bytes(buf)


def _narrated(sections: list, toc: dict[str, str], declared: Optional[str]):
    """Yield ``(title, body)`` for the sections a narrator should read.

    Drops ancillary pages, unlisted teaser/publisher pages that precede the book
    start, and stray unlisted pages once listed back matter has begun.
    """
    first = _book_start_index(sections, toc, declared)
    back_matter = False
    for pos, (path, types, heading, body) in enumerate(sections):
        label = toc.get(path) or heading
        in_toc = path in toc
        if _is_ancillary(types, label):
            back_matter = back_matter or (pos > first and in_toc)
            continue
        loose = not in_toc and not (types & _BODY_TYPES)
        short = len(body.split()) <= _FRONT_MATTER_MAX_WORDS
        if loose and short and pos < first:
            publisher_like = re.match(r"\s*(novels|published) by\b", heading, re.I)
            if not heading or publisher_like:
                continue
        if back_matter and loose and short and not heading:
            continue
        back_matter = False
        yield label, body


def epub_to_chapter_script(
    data: bytes,
    *,
    max_entry_bytes: int = _EPUB_MAX_ENTRY_BYTES,
    max_total_bytes: int = _EPUB_MAX_TOTAL_BYTES,
) -> str:
    """Convert EPUB bytes into a ``# Chapter`` / body script in spine order.

    Reads the OPF manifest + spine (the publisher's reading order), extracts
    each document's title + visible text, and emits one ``# Title`` block per
    document with renderable text. ``max_entry_bytes`` / ``max_total_bytes``
    bound the *uncompressed* bytes read (zip-bomb guard). Raises ``ValueError``
    on a malformed EPUB.
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ValueError(f"not a valid EPUB (zip) file: {e}") from e

    with zf:
        budget = _ReadBudget(max_entry_bytes, max_total_bytes)
        opf_path = _opf_path(zf, budget)
        opf_raw = _read_member(zf, opf_path, budget, required=True)
        try:
            opf = ET.fromstring(opf_raw)  # nosec B314
        except ET.ParseError as e:
            raise ValueError(f"EPUB package {opf_path!r} is not well-formed XML: {e}") from e
        base = posixpath.dirname(opf_path)

        manifest: dict[str, str] = {}
        nav_hrefs: list[str] = []
        for item in opf.findall(".//opf:manifest/opf:item", _OPF_NS):
            iid, href = item.get("id"), item.get("href")
            if not iid or not href:
                continue
            manifest[iid] = href
            properties = (item.get("properties") or "").split()
            if "nav" in properties or item.get("media-type") == "application/x-dtbncx+xml":
                nav_hrefs.append(href)

        names = set(zf.namelist())
        nav_paths = {_member_path(base, href) for href in nav_hrefs}
        toc, declared_start = _toc_titles(zf, base, nav_hrefs, names, budget)
        if declared_start is None:
            for reference in opf.findall(".//opf:guide/opf:reference", _OPF_NS):
                if (reference.get("type") or "").lower() == "text" and reference.get("href"):
                    declared_start = _member_path(base, reference.get("href")) or None
                    break

        sections: list[tuple[str, set[str], str, str]] = []
        for ref in opf.findall(".//opf:spine/opf:itemref", _OPF_NS):
            href = manifest.get(ref.get("idref") or "")
            if not href or (ref.get("linear") or "").lower() == "no":
                continue
            full = _member_path(base, href)
            if not full or full in nav_paths or full not in names:
                continue
            if budget.used >= budget.max_total_bytes:
                break
            raw = _read_member(zf, full, budget)
            if raw is None:
                continue
            types, title, body = _html_extract(_decode_epub_entry(raw))
            # A notes-only page is never read, but still marks where back matter begins.
            if not body.strip() and _NOTES_ONLY not in types:
                continue
            sections.append((full, types, title, body))

    blocks = [
        f"# {title or f'Chapter {n}'}\n\n{body}"
        for n, (title, body) in enumerate(_narrated(sections, toc, declared_start), start=1)
    ]

    if not blocks:
        raise ValueError("no readable chapters found in the EPUB")
    return "\n\n".join(blocks)


# Page-count ceiling for PDF ingestion — a defence against a pathological
# document tying up the worker. 5000 pages comfortably covers any real book.
_PDF_MAX_PAGES = 5000
# A line holding only a page number: "12", "- 12 -", "Page 12", "12 / 300".
_PAGE_NUMBER_RE = re.compile(
    r"([-\u2013\u2014] ?)?(?:page )?(?P<number>[0-9]{1,4})(?: of [0-9]{1,4}| ?/ ?[0-9]{1,4})?(?(1) ?[-\u2013\u2014])",
    re.IGNORECASE,
)
_PAGE_NUMBER_LINE_MAX = 24


def _page_number(line: str) -> int | None:
    line = line.strip()
    found = _PAGE_NUMBER_RE.fullmatch(line) if len(line) <= _PAGE_NUMBER_LINE_MAX else None
    return int(found["number"]) if found else None


def _drop_page_numbers(pages: list[str]) -> list[str]:
    """Remove the printed page number from the first or last line of each page.

    A lone number may as well be a chapter number or a year, so it only counts
    as a page number when it runs along with the pages: the difference to the
    page's place in the file has to be the same on several of them. Numbers
    from 1000 up can't establish that by themselves, because a page per year
    looks just the same.
    """
    found: list[dict[bool, int]] = []  # per page: at the top? -> offset
    votes: Counter[int] = Counter()
    for index, page in enumerate(pages):
        numbers = {
            True: _page_number(page.partition("\n")[0]),
            False: _page_number(page.rpartition("\n")[2]),
        }
        found.append({top: n - index for top, n in numbers.items() if n is not None})
        votes.update({n - index for n in numbers.values() if n is not None and n < 1000})
    needed = max(2, min(3, len(pages) - 1))
    found = [{top: off for top, off in page.items() if votes[off] >= needed} for page in found]
    at_top = sum(True in page for page in found) > sum(False in page for page in found)

    out = []
    for page, offsets in zip(pages, found):
        if offsets:
            # One number a page: a second one belongs to the text.
            top = at_top if at_top in offsets else not at_top
            page = page.partition("\n")[2] if top else page.rpartition("\n")[0]
        out.append(page.strip())
    return out


def pdf_to_chapter_script(data: bytes, *, max_pages: int = _PDF_MAX_PAGES) -> str:
    """Convert PDF bytes into a ``# Chapter`` / body script.

    Extracts the embedded text layer page-by-page (in page order), joins it,
    and runs it through :func:`chapterize_plaintext` so ``Chapter N`` /
    ``Prologue`` lines become headings — same grammar EPUB and plaintext emit.
    Printed page numbers are left out.
    Unlike EPUB this needs a real parser (``pypdf``, pure-Python, no native
    deps → identical on every platform).

    Limitations surfaced as ``ValueError`` (the route maps these to a 400 with
    the message, so the user gets actionable feedback rather than a silent
    empty import):

    * **Scanned / image-only PDFs** have no text layer — there's nothing to
      extract without OCR, so we raise rather than return an empty script.
    * **Password-protected PDFs** that don't open with an empty password can't
      be read.
    """
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
    except (PdfReadError, OSError, ValueError) as e:
        raise ValueError(f"not a valid PDF file: {e}") from e

    if reader.is_encrypted:
        # Many PDFs are encrypted with an empty user password (owner-locked but
        # freely readable). Try that; a real password we can't supply.
        try:
            if reader.decrypt("") == 0:  # 0 == wrong password
                raise ValueError("PDF is password-protected")
        except (NotImplementedError, PdfReadError) as e:
            raise ValueError(f"can't read this encrypted PDF: {e}") from e

    try:
        pages = reader.pages
        page_count = len(pages)
    except (PdfReadError, OSError, ValueError) as e:
        raise ValueError(f"not a valid PDF file: {e}") from e
    if page_count > max_pages:
        raise ValueError(f"PDF has too many pages (max {max_pages})")

    parts: list[str] = []
    for page in pages:
        try:
            text = page.extract_text() or ""
        except Exception:  # noqa: BLE001 — one bad page shouldn't kill the import
            text = ""
        parts.append(text.strip())  # kept when empty: page numbers count on

    text = "\n\n".join(filter(None, _drop_page_numbers(parts)))
    if not text:
        raise ValueError(
            "no extractable text — this looks like a scanned or image-only PDF")
    return chapterize_plaintext(text)
