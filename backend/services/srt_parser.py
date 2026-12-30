"""SRT (SubRip subtitle) parser.

Lenient by design — many "SRT" files in the wild are slightly off-spec
(missing index numbers, blank-line variants, BOM, `.` instead of `,` in
the milliseconds separator). We accept what we can, drop what we can't,
and report counts so the caller can warn the user.

Returns a list of segments compatible with the dub-pipeline shape used
elsewhere in the backend:

    {
        "id": int,
        "start": float,             # seconds
        "end": float,               # seconds
        "text": str,
        "text_original": str,       # same as `text` on import; mutable later
        "speaker_id": "Speaker 1",  # filler — no diarization on raw .srt
    }
"""
from __future__ import annotations

import html
import re
import secrets
from dataclasses import dataclass


# Captures: HH MM SS sep(`,` or `.`) ms (validated during conversion)
_TS = r"(?:(\d+):)?([0-5]?\d):([0-5]?\d)[,.](\d+)"
# Horizontal whitespace only — NEVER plain `\s`, which matches newlines.
# A timing line lives on ONE line, so `\s*` bought nothing but catastrophic
# backtracking: under re.MULTILINE the engine restarts at every line start,
# and `^\s*` there happily consumes every remaining blank line before
# failing on the first digit, making the scan quadratic in the input size.
# A .srt of blank lines (a mis-saved export, a paste gone wrong) pinned the
# parse for hours — 20k blank lines already took 1.7s, 2 MB never returned.
_H = r"[^\S\n]*"
# Whole timing line: `00:00:01,000 --> 00:00:04,500` plus optional trailing
# cue style hints (X1: Y1: ... ) we just throw away.
_TIMING_RE = re.compile(rf"^{_H}{_TS}{_H}-->{_H}{_TS}.*$", re.MULTILINE)


def _ts_to_seconds(h: str, m: str, s: str, ms: str) -> float:
    # The final field is a millisecond count: "5" -> 0.005, "50" -> 0.050.
    if len(ms) > 3:
        raise ValueError("Timestamp milliseconds must have at most three digits")
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def parse_webvtt_timing_line(line: str) -> tuple[float, float] | None:
    """Read a complete subtitle timing line, ignoring trailing cue settings."""
    match = _TIMING_RE.fullmatch(line)
    if match is None:
        return None
    suffix = line[match.end(8):]
    if suffix and not suffix[0].isspace():
        return None
    h1, m1, s1, frac1, h2, m2, s2, frac2 = match.groups()
    try:
        # Downloaded WebVTT uses decimal seconds, even for short fractions.
        start = _ts_to_seconds(h1, m1, s1, frac1.ljust(3, "0"))
        end = _ts_to_seconds(h2, m2, s2, frac2.ljust(3, "0"))
    except (ValueError, OverflowError):
        return None
    return (start, end) if end > start else None


def _is_valid_timing_line(line: str) -> bool:
    """A timing line whose millisecond fields fit the three-digit format."""
    match = _TIMING_RE.match(line)
    return bool(match) and len(match.group(4)) <= 3 and len(match.group(8)) <= 3


def _is_index_line(line: str) -> bool:
    """True when ``line`` is nothing but ASCII digits (a SubRip cue number).

    Deliberately narrower than ``str.isdigit()``, which also accepts
    Arabic-Indic, Devanagari and full-width numerals. Those are spoken text in
    their own scripts and must never be mistaken for a cue index.
    """
    stripped = line.strip()
    return bool(stripped) and all("0" <= ch <= "9" for ch in stripped)
@dataclass
class SrtParseResult:
    segments: list[dict]
    skipped_cues: int            # malformed cues we couldn't recover
    dropped_overlaps: int        # cues that overlapped a kept one


def webvtt_content_blocks(text: str, *, strict_blank: bool = False) -> list[str]:
    """Split LF-normalised WebVTT into blocks, dropping non-cue metadata.

    Metadata is block-scoped, never line-scoped: a ``NOTE`` block is a private
    comment (a commented-out cue under it must not be dubbed), while a cue
    line that merely *starts* with the word "NOTE" or "WEBVTT" is dialogue.
    Shared by the uploaded-subtitle and downloaded-caption parsers so they
    cannot drift apart (#2510). The leading ``WEBVTT`` header block is kept
    for the caller.

    ``strict_blank`` splits only on truly empty lines. Hand-edited uploads
    treat a space-only line as a separator; platform rolling captions emit
    ``" "`` lines *inside* a cue, which must not end it.
    """
    blocks = []
    for block in re.split(r"\n\n" if strict_blank else r"\n[^\S\n]*\n", text):
        lines = block.strip().split("\n")
        first = lines[0].strip()
        # WebVTT's block parser gives a timing line in position two
        # precedence over the identifier, so STYLE/REGION can name a real
        # cue (https://www.w3.org/TR/webvtt1/#file-parsing).
        identifies_cue = len(lines) > 1 and _is_valid_timing_line(lines[1])
        if re.match(r"NOTE(?:[ \t]|$)", first):
            continue
        if first in {"STYLE", "REGION"} and not identifies_cue:
            continue
        blocks.append(block)
    return blocks


def _webvtt_cues(text: str) -> list[tuple[re.Match[str], str]]:
    # As in the WebVTT parser, any timing line starts a new cue, even without a
    # blank line before it; lines before a block's first timing line (a cue
    # identifier) are not dialogue.
    cues = []
    for index, block in enumerate(webvtt_content_blocks(text.lstrip())):
        lines = block.lstrip().split("\n")
        if index == 0:
            # Some exports omit the blank line between WEBVTT and the first cue.
            lines = lines[1:]
        match, body = None, []
        for line in lines:
            timing = _TIMING_RE.match(line)
            if timing is None:
                if match is not None:
                    body.append(line)
                continue
            if match is not None:
                cues.append((match, "\n".join(body)))
            match, body = timing, []
        if match is not None:
            cues.append((match, "\n".join(body)))
    return cues


class PairedSubtitleError(ValueError):
    """A cue cannot be paired without changing its text or timing."""


def _validate_paired_blocks(text: str, is_webvtt: bool) -> None:
    """A malformed block must never become part of the previous voice reference."""
    if is_webvtt:
        blocks = webvtt_content_blocks(text)
    else:
        blocks = re.split(r"\n[^\S\n]*\n", text)
    for index, block in enumerate(blocks):
        lines = block.strip().splitlines()
        if is_webvtt and index == 0:
            # A header block may contain metadata. The regular parser also
            # accepts a first timing line directly after the header.
            first_cue = next((i for i, line in enumerate(lines) if "-->" in line), len(lines))
            lines = lines[first_cue:]
        if not lines:
            continue
        if _is_index_line(lines[0]) or (is_webvtt and not _is_valid_timing_line(lines[0])):
            lines = lines[1:]
        if not lines or not _is_valid_timing_line(lines[0]):
            raise PairedSubtitleError("Each subtitle block needs a valid cue timestamp.")
        for line in lines:
            if re.match(r"^[ \t]*\d[\d:,. \t]*-->", line):
                timing = _TIMING_RE.fullmatch(line)
                if timing is None or (line[timing.end(8):] and not line[timing.end(8)].isspace()):
                    raise PairedSubtitleError("Check the timestamp in each subtitle cue.")


def parse_srt(content: str, *, paired: bool = False) -> SrtParseResult:
    """Parse SRT text and return cleaned, non-overlapping segments.

    - Skips cues with non-positive duration or unparseable timestamps.
    - When two cues overlap, keeps the earlier one and shifts the later
      one's `start` forward to the earlier's `end` (rather than dropping
      it outright — overlapping is common in captions and the user's
      intent is usually "both lines should play, in order"). If the
      adjustment leaves the later cue with zero/negative duration it
      gets dropped and `dropped_overlaps` increments.
    """
    if not content:
        return SrtParseResult([], 0, 0)

    # Strip BOM and normalise line endings; many editors save SRTs as CRLF.
    text = content.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")

    is_webvtt = bool(re.match(r"WEBVTT(?:[ \t]|\n|$)", text.lstrip()))
    if paired:
        _validate_paired_blocks(text.strip(), is_webvtt)
    raw: list[dict] = []
    skipped = 0
    # Each cue source gets an id unique to this import. A later generate keeps
    # the source only when the client echoes that id (see CUE_SOURCE_FIELDS).
    import_id = secrets.token_hex(6)
    # Find every timing line, slice the cue text from there to the next
    # timing line (or end of file). This is robust to missing index
    # numbers and to spec deviations in the blank-line separator.
    matches = [] if is_webvtt else list(_TIMING_RE.finditer(text))
    if is_webvtt:
        cues = _webvtt_cues(text)
    else:
        cues = (
            (m, text[m.end():matches[i + 1].start() if i + 1 < len(matches) else len(text)])
            for i, m in enumerate(matches)
        )
    # Running cue number, when the file numbers its cues: seeded from the line
    # right before the first timing line.
    head = text[:matches[0].start()].strip() if matches else ""
    first_marker = head.split("\n")[-1].strip() if head else ""
    cue_index = int(first_marker) if _is_index_line(first_marker) and len(first_marker) <= 12 else None
    for i, (m, body) in enumerate(cues):
        next_index = None
        if not is_webvtt and i + 1 < len(matches):
            # The last line of this body is the NEXT cue's number when the file
            # numbers its cues. Plain line inspection (no backtracking regex)
            # because the text is user-uploaded.
            pieces = body.split("\n")
            if pieces and not pieces[-1].strip(" \t"):
                pieces.pop()
            marker = pieces[-1].strip(" \t") if pieces else ""
            expected = cue_index + 1 if cue_index is not None else i + 2
            before = pieces[:-1]
            has_dialogue = any(piece.strip() for piece in before)
            separated = len(pieces) > 2 and not pieces[-2].strip(" \t")
            # A validated block can introduce or skip an index even if the
            # previous cue was unnumbered. Numbers inside dialogue stay intact.
            paired_header = paired and separated
            if (
                marker
                and _is_index_line(marker)
                and (marker.lstrip("0") == str(expected) or paired_header)
                and (has_dialogue or separated)
                and (cue_index is not None or separated)
            ):
                body = "\n".join(before)
                next_index = int(marker) if len(marker) <= 12 else None
        cue_index = next_index
        try:
            start = _ts_to_seconds(m.group(1), m.group(2), m.group(3), m.group(4))
            end = _ts_to_seconds(m.group(5), m.group(6), m.group(7), m.group(8))
        except (ValueError, IndexError, OverflowError):
            skipped += 1
            continue
        if end <= start:
            skipped += 1
            continue
        lines = body.strip("\n").split("\n")
        source_cue = "\n".join(line.strip() for line in lines if line.strip())
        # Markup is not speech. Strip it before WebVTT unescape so a real
        # `<i>` tag drops and a written `&lt;i&gt;` still reads as `<i>`.
        cue_text = spoken_cue_text(source_cue, webvtt=is_webvtt)
        if not cue_text:
            skipped += 1
            continue
        # Keep the cue as written so an unchanged export restores its markup,
        # and so exporters know which syntax the text follows.
        source_key = "webvtt_source" if is_webvtt else "srt_source"
        raw.append({"start": start, "end": end, "text": cue_text,
                    source_key: {"id": f"{import_id}:{i}", "text": cue_text, "cue": source_cue}})

    if paired and any(right["start"] < left["end"] for left, right in zip(raw, raw[1:])):
        raise PairedSubtitleError("Cues in each subtitle file must be in time order and cannot overlap.")
    raw.sort(key=lambda r: r["start"])

    # De-overlap pass.
    out: list[dict] = []
    dropped = 0
    last_end = 0.0
    for r in raw:
        s, e = r["start"], r["end"]
        if s < last_end:
            s = last_end
        if e <= s:
            dropped += 1
            continue
        out.append({**r, "start": s, "end": e})
        last_end = e

    segments = [
        {
            "id": i,
            "start": round(seg["start"], 3),
            "end": round(seg["end"], 3),
            "text": seg["text"],
            "text_original": seg["text"],
            "speaker_id": "Speaker 1",
            **{k: seg[k] for k in CUE_SOURCE_FIELDS if k in seg},
            # The text is this import's own words.
            **{CUE_SOURCE_ID: seg[k]["id"] for k in CUE_SOURCE_FIELDS if k in seg},
        }
        for i, seg in enumerate(out)
    ]
    return SrtParseResult(segments=segments, skipped_cues=skipped, dropped_overlaps=dropped)


def format_cue_timestamp(seconds: float, ms_separator: str) -> str:
    """`HH:MM:SS<sep>mmm` for `seconds`, rounded to the millisecond.

    Rounds the whole value once, then splits it, so a time that is not exact
    in binary (2.3 is 2.29999...) stays 2.300 instead of truncating to 2.299,
    which moved every such cue a millisecond early on export, and 59.9996
    carries to the next second instead of printing `,1000`. SRT separates
    the milliseconds with `,`; WebVTT with `.`.
    """
    total_ms = int(round(seconds * 1000))
    h, rem = divmod(total_ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{ms_separator}{ms:03d}"


# Cue markup a segment may carry: WebVTT's tags (`<i>`, `<c.yellow>`,
# `<v Roger>`), SubRip's `<font>` (players skip it) and timestamp tags.
_CUE_MARKUP_RE = re.compile(
    r"</?(?:[biu]|c|v|lang|ruby|rt|rtc|rp|font)(?=[\s.>])[^<>\n]*>|<(?:\d+:)?\d{2}:\d{2}\.\d{3}>",
    re.IGNORECASE,
)
# In WebVTT an unescaped `<` always opens a tag and players drop unknown
# ones, so every tag is markup (`<c.colorE5E5E5>`, `<00:00:01.200>`). The
# body excludes `<` so a run of unclosed `<` cannot make the scan quadratic.
_WEBVTT_TAG_RE = re.compile(r"<[^<>\n]*>")
# SubRip has no escaping, so `a<b and c>d` is dialogue. Only exact tag
# shapes are markup: `<i>`/`<b.x>`/`</u>`, `<c.colorE5E5E5>`, `<v Roger>`,
# `<font color=...>` and karaoke timestamps. Mirrored in
# electron/src/shared/utils/importStory.js (CUE_MARKUP); keep the two in step.
_SRT_MARKUP_RE = re.compile(
    r"</?(?:[biu]|c|ruby|rt|rtc|rp)(?:\.[^\s.<>]+)*>"
    r"|<(?:v|lang)(?:\.[^\s.<>]+)*[ \t][^<>\n]*>|</(?:v|lang)>"
    r"|<font[ \t][^<>\n]*>|</?font>"
    r"|<(?:\d+:)?\d{2}:\d{2}\.\d{3}>",
    re.IGNORECASE,
)
# Ruby elements are markup, but ``rt``/``rtc``/``rp`` also contain fallback
# speech that must be omitted.  The scanner below handles nesting without a
# backtracking expression and is mirrored in Electron's story importer.
_RUBY_TAG_RE = re.compile(r"<(/?)(ruby|rt|rtc|rp)(?=[\s.>/])[^<>\n]*>", re.IGNORECASE)
_SRT_RUBY_TAG_RE = re.compile(r"</?(?:ruby|rt|rtc|rp)(?:\.[^\s.<>]+)*>", re.IGNORECASE)
# SubRip/ASS overrides (`{\an8}`, `{\i1}`). A `{` in dialogue has no backslash.
# The body excludes `{` for the same linear-time reason.
_ASS_OVERRIDE_RE = re.compile(r"\{\\[^{}\n]*\}")
# `<br>` is a rendered line break in SubRip (and a stray one in WebVTT), so
# it separates words instead of vanishing.
_LINE_BREAK_RE = re.compile(r"<br[ \t]*/?>", re.IGNORECASE)
# An `&` that does not already start a character reference.
_BARE_AMPERSAND_RE = re.compile(r"&(?!#\d+;|#[xX][0-9a-fA-F]+;|[A-Za-z][A-Za-z0-9]*;)")


def _strip_ruby_annotations(text: str, *, webvtt: bool) -> str:
    """Drop ruby annotation bodies while keeping the base text.

    Ruby annotations can contain nested ``rt`` elements (usually inside an
    ``rtc`` container), and malformed captions sometimes omit a closing tag.
    A small tag scanner keeps the operation linear. An unclosed annotation
    ends at the enclosing ruby or cue boundary, never in the next cue.
    """
    out: list[str] = []
    annotation = None
    depth = 0
    ruby_depth = 0
    annotation_ruby_depth = 0
    last = 0
    for match in _RUBY_TAG_RE.finditer(text):
        if annotation is None:
            out.append(text[last:match.start()])
        tag = match.group(0)
        if webvtt or _SRT_RUBY_TAG_RE.fullmatch(tag):
            name = match.group(2).lower()
            closing = bool(match.group(1))
            if name == "ruby":
                if closing:
                    if ruby_depth == annotation_ruby_depth:
                        annotation, depth = None, 0
                    ruby_depth = max(0, ruby_depth - 1)
                elif not tag.endswith("/>"):
                    ruby_depth += 1
            elif closing and name == annotation:
                depth -= 1
                if depth == 0:
                    annotation = None
            elif ruby_depth and not closing and not tag.endswith("/>"):
                if annotation is None:
                    annotation, depth = name, 1
                    annotation_ruby_depth = ruby_depth
                elif name == annotation:
                    depth += 1
        elif annotation is None:
            out.append(tag)
        last = match.end()
    if annotation is None:
        out.append(text[last:])
    return "".join(out)


def spoken_cue_text(text: str, *, webvtt: bool = False) -> str:
    """Return the words a cue should speak, without player markup.

    Tags and alignment overrides are dropped first so a WebVTT entity that
    decodes to `<i>` stays literal (`&lt;i&gt;` is speech; `<i>Hi</i>` is not).
    SubRip has no escaping, so a `<` there is often dialogue ("2 < 3",
    "<laughter>"): only the tags players render (`<i>`, `<font>`, karaoke
    timestamps) and ASS overrides are removed.
    """
    out = _LINE_BREAK_RE.sub(" ", _ASS_OVERRIDE_RE.sub("", text))
    out = _strip_ruby_annotations(out, webvtt=webvtt)
    out = (_WEBVTT_TAG_RE if webvtt else _SRT_MARKUP_RE).sub("", out)
    if webvtt:
        out = html.unescape(out)
    return "\n".join(line.strip() for line in out.split("\n") if line.strip())


# Segment fields holding the cue as imported. They are provenance, not text:
# a cue is reused only while the segment's CUE_SOURCE_ID names it, meaning its
# `text` is still that import's words, never because later text is equal.
# Imports set CUE_SOURCE_ID; clients echo it on /dub/generate while the text
# is untouched and drop it on any paste, edit or translation. The source
# record itself stays, so returning to the original language can restore it.
CUE_SOURCE_FIELDS = ("webvtt_source", "srt_source")
CUE_SOURCE_ID = "cue_source_id"


def vouch_cue_source(row: dict, text: str, cue_source_id: str | None) -> str | None:
    """Set ``row``'s CUE_SOURCE_ID when ``cue_source_id`` names its cue for ``text``."""
    vouched = None
    for key in CUE_SOURCE_FIELDS:
        source = row.get(key)
        if (isinstance(source, dict) and cue_source_id and source.get("id") == cue_source_id
                and str(source.get("text") or "").strip() == (text or "").strip()):
            vouched = cue_source_id
    if vouched:
        row[CUE_SOURCE_ID] = vouched
    else:
        row.pop(CUE_SOURCE_ID, None)
    return vouched


def drop_blank_lines(text: str | None) -> str:
    """``text`` as it can stand in a cue: a blank line there ends the cue.

    Players then drop the rest of the line, and some stop reading a WebVTT
    file altogether. The remaining line breaks are kept.
    """
    lines = (text or "").strip().replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(line for line in lines if line.strip())


def srt_cue_to_webvtt(cue: str) -> str:
    """A SubRip cue as escaped WebVTT cue text.

    SubRip has no escaping, so only its player tags stay markup; every other
    `<` and `&` is dialogue and is escaped (`a<b and c>d` stays readable).
    `{\\an8}` overrides have no WebVTT meaning and `<br>` becomes a newline.
    """
    lines = _LINE_BREAK_RE.sub("\n", _ASS_OVERRIDE_RE.sub("", cue)).split("\n")
    # A blank line ends a WebVTT cue, so doubled or edge breaks must not leave one.
    cue = "\n".join(line.strip() for line in lines if line.strip())
    parts = []
    last = 0
    for markup in _SRT_MARKUP_RE.finditer(cue):
        parts.append(_escape_plain_span(cue[last:markup.start()]))
        parts.append(markup.group(0))
        last = markup.end()
    parts.append(_escape_plain_span(cue[last:]))
    return "".join(parts)


def _escape_plain_span(span: str) -> str:
    return span.replace("&", "&amp;").replace("<", "&lt;").replace("-->", "--&gt;")


def source_cue_or(seg: dict, text: str, key: str) -> str:
    """The imported cue syntax for ``text`` while it is unchanged, else ``text``.

    Imports strip markup from the spoken text; an export of the same text
    writes the original cue back so italics and `{\\an8}` survive a
    round trip. Edited text and older projects fall back to ``text``.
    """
    source = seg.get(key)
    if not (isinstance(source, dict) and source.get("text") == text
            and isinstance(source.get("cue"), str)):
        return text
    # Cues from before #2295 carry no id and keep the equal-text rule.
    if source.get("id") and seg.get(CUE_SOURCE_ID) != source["id"]:
        return text
    return source["cue"]


def _escape_cue_span(span: str) -> str:
    return _BARE_AMPERSAND_RE.sub("&amp;", span).replace("<", "&lt;").replace("-->", "--&gt;")


def escape_webvtt_text(text: str, *, preserve_markup: bool = True) -> str:
    """Make cue text safe for a WebVTT file without touching its markup.

    Any other `<` opens a tag, so a player drops the rest of the cue ("I <3
    you" shows as "I "), and a line containing `-->` ends the cue, emptying
    it. A bare `&` becomes `&amp;`; an existing reference is not escaped
    twice. SubRip has no escaping, so SRT text is written as-is.

    Set ``preserve_markup=False`` for known plain text, such as fresh ASR
    output. Literal tags and references then remain visible as spoken text.
    """
    if not preserve_markup:
        return text.replace("&", "&amp;").replace("<", "&lt;").replace("-->", "--&gt;")
    parts = []
    last = 0
    for markup in _CUE_MARKUP_RE.finditer(text):
        parts.append(_escape_cue_span(text[last:markup.start()]))
        parts.append(markup.group(0))
        last = markup.end()
    parts.append(_escape_cue_span(text[last:]))
    return "".join(parts)
