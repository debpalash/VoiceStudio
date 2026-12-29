"""Boundary cases for safe EPUB extraction and archive reads."""

import io
import zipfile
from unittest.mock import patch

import pytest

from services import longform_import as li


def _archive(container: str, opf: str | None = None) -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as book:
        book.writestr("META-INF/container.xml", container)
        if opf is not None:
            book.writestr("book.opf", opf)
    return stream.getvalue()


def test_page_markers_are_removed_without_joining_surrounding_words():
    markup = (
        '<body><p>Alpha<span class="pagenumber">12</span>Beta '
        '<span class="page-num-rw"/>Gamma.</p>'
        '<div role="doc-pagebreak">iv</div><p>In 2026, IV remained prose.</p>'
        '<p class="page-break-after">Layout text remains.</p></body>'
    )
    _title, body = li._html_to_title_body(markup)
    assert "Alpha Beta Gamma." in body
    assert "12" not in body and "\niv\n" not in f"\n{body}\n"
    assert "2026" in body and "IV remained" in body and "Layout text remains." in body


def test_semantic_prefix_resolution_is_scoped_and_structural_types_are_unioned():
    markup = (
        '<body xmlns:book="http://www.idpf.org/2007/ops">'
        '<section book:type="bodymatter chapter"><span book:type="pagebreak">7</span>A</section>'
        '<div xmlns:book="urn:not-epub"><span book:type="pagebreak">Keep</span></div>'
        '<p><span book:type="pagebreak"/>B</p></body>'
    )
    types, _title, body = li._html_extract(markup)
    assert types == {"bodymatter", "chapter"}
    assert "7" not in body and "Keep" in body and "B" in body


def test_parser_failure_returns_text_collected_before_the_error(monkeypatch, caplog):
    real_feed = li._TextExtractor.feed

    def fail_after_opening(self, markup):
        real_feed(self, "<body><p>Recovered words.</p>")
        raise RuntimeError("test parser interruption")

    monkeypatch.setattr(li._TextExtractor, "feed", fail_after_opening)
    with caplog.at_level("WARNING", logger="omnivoice.longform_import"):
        _title, body = li._html_to_title_body("<body>ignored</body>")
    assert body == "Recovered words."
    assert any("HTML parsing failed" in record.message for record in caplog.records)


def test_required_container_and_package_validation_errors_are_actionable():
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w"):
        pass
    with pytest.raises(ValueError, match="container.xml.*missing"):
        li.epub_to_chapter_script(stream.getvalue())


def test_malformed_package_is_rejected_after_a_valid_container():
    container = (
        '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="book.opf"/></rootfiles></container>'
    )
    with pytest.raises(ValueError, match="package.*well-formed"):
        li.epub_to_chapter_script(_archive(container, "<package>"))


def test_optional_budget_refusal_does_not_decompress_and_unreadable_members_are_wrapped():
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as book:
        book.writestr("chapter.xhtml", b"12345")
    with zipfile.ZipFile(io.BytesIO(stream.getvalue())) as book:
        budget = li._ReadBudget(4, 100)
        with patch.object(book, "open", wraps=book.open) as opener:
            assert li._read_member(book, "chapter.xhtml", budget) is None
            opener.assert_not_called()
        budget = li._ReadBudget(10, 100)
        with patch.object(book, "open", side_effect=RuntimeError("encrypted")):
            with pytest.raises(ValueError, match="chapter.xhtml.*unreadable"):
                li._read_member(book, "chapter.xhtml", budget)


def test_spoofed_central_directory_size_cannot_trigger_unbounded_decompression():
    import struct
    import tracemalloc

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as book:
        book.writestr("META-INF/container.xml", b"A" * 5_000_000)

    raw = bytearray(buf.getvalue())
    cd_offset = raw.find(b"PK\x01\x02")
    assert cd_offset != -1
    struct.pack_into("<I", raw, cd_offset + 24, 10)

    tracemalloc.start()
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as book:
            budget = li._ReadBudget(50, 100)
            with pytest.raises(ValueError, match="unreadable"):
                li._read_member(book, "META-INF/container.xml", budget, required=True)
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 1_000_000


@pytest.mark.parametrize("method", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
def test_unsupported_compression_methods_are_rejected_before_opening(method):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=method) as book:
        book.writestr("chapter.xhtml", b"<html><body><p>Hello</p></body></html>")
    with zipfile.ZipFile(io.BytesIO(stream.getvalue())) as book:
        budget = li._ReadBudget(1024, 4096)
        with patch.object(book, "open", wraps=book.open) as opener:
            with pytest.raises(ValueError, match="unsupported compression method"):
                li._read_member(book, "chapter.xhtml", budget, required=True)
            # An optional one is skipped, so the rest of the book still imports.
            assert li._read_member(book, "chapter.xhtml", budget) is None
            opener.assert_not_called()


def test_streamed_member_exceeding_remaining_budget_is_rejected():
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as book:
        book.writestr("chapter.xhtml", b"1234")
    with zipfile.ZipFile(io.BytesIO(stream.getvalue())) as book:
        budget = li._ReadBudget(10, 10)
        budget.used = 6
        with patch.object(book, "open", return_value=io.BytesIO(b"12345")):
            with pytest.raises(ValueError, match="chapter.xhtml.*exceeds the import size limit"):
                li._read_member(book, "chapter.xhtml", budget)


def test_corrupt_deflate_stream_is_reported_as_unreadable():
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as book:
        book.writestr("chapter.xhtml", b"<p>Hello</p>" * 50)
    raw = bytearray(stream.getvalue())
    # 0xFF opens a deflate block of the reserved type, which zlib refuses.
    raw[30 + len("chapter.xhtml")] = 0xFF
    with zipfile.ZipFile(io.BytesIO(raw)) as book:
        with pytest.raises(ValueError, match="chapter.xhtml.*unreadable"):
            li._read_member(book, "chapter.xhtml", li._ReadBudget(10_000, 10_000))


def _body(markup: str) -> str:
    return li._html_to_title_body(f"<body>{markup}</body>")[1]


@pytest.mark.parametrize("ref", [
    '<a epub:type="noteref" href="#n1">1</a>',
    '<sup><a epub:type="noteref" href="notes.xhtml#n1">12</a></sup>',
    '<a role="doc-noteref" href="#n1">*</a>',
    '<sup epub:type="noteref"><a href="#n1">iv</a></sup>',
    # EPUB 2 has no note semantics, only a raised or bracketed link.
    '<a href="notes.html#n1"><sup>1</sup></a>',
    '<sup><a href="#n1">[1]</a></sup>',
    '<a href="#n1" class="fnanchor">[1]</a>',
])
def test_note_reference_marks_are_not_narrated(ref):
    assert _body(f"<p>He left{ref}. She stayed.</p>") == "He left. She stayed."


@pytest.mark.parametrize("markup, spoken", [
    ('<p>the <a epub:type="noteref" href="#n">Treaty of Ghent</a> ended</p>', "the Treaty of Ghent ended"),
    ('<p>see chapter <a href="ch4.xhtml#top">4</a> again</p>', "see chapter 4 again"),
    ('<p>on <a href="#s">10<sup>th</sup> Street</a> today</p>', "on 10th Street today"),
    ('<p>an area of 5 m<sup>2</sup> only</p>', "an area of 5 m2 only"),
    ('<p>see <a href="https://example.org/#a"><sup>2</sup></a> online</p>', "see 2 online"),
    ('<p>see <a href="//example.org/#a"><sup>2</sup></a> online</p>', "see 2 online"),
    ('<p><a href="#v3"><sup>3</sup></a> And it was so.</p>', "3 And it was so."),
])
def test_other_links_and_superscripts_are_still_narrated(markup, spoken):
    assert _body(markup) == spoken


def test_note_mark_on_a_heading_stays_out_of_the_chapter_title():
    title, body = li._html_to_title_body(
        '<body><h1>The Voyage<a href="#n1"><sup>1</sup></a></h1><p>We sailed.</p></body>')
    assert (title, body) == ("The Voyage", "We sailed.")


@pytest.mark.parametrize("notes", [
    '<aside epub:type="footnote" id="n1"><h2>Note</h2><p>1 See Smith.</p></aside>',
    '<section role="doc-endnotes"><h2>Notes</h2><ol><li>See Smith.</li></ol></section>',
])
def test_marked_notes_are_left_out_and_prose_continues(notes):
    title, body = li._html_to_title_body(f"<body><p>Before.</p>{notes}<p>After.</p></body>")
    assert title == ""
    assert body.split() == ["Before.", "After."]


@pytest.mark.parametrize("markup", [
    '<p>Intro.</p><aside epub:type="footnote"><p>1 See Smith.</p><p>Later prose.</p>',
    '<p>Intro.</p><section><aside epub:type="footnote"><p>1 See Smith.</p></section><p>Later prose.</p>',
])
def test_a_note_that_never_ends_does_not_swallow_the_chapter(markup):
    # Where it ends is unknown, so it is read like before instead.
    assert _body(markup).split("\n\n") == ["Intro.", "1 See Smith.", "Later prose."]


def test_only_the_note_that_never_ends_is_read():
    closed = '<aside epub:type="footnote"><p>1 Closed.</p></aside>'
    markup = f'<p>Intro.</p>{closed}<aside epub:type="footnote"><p>2 Open.</p><p>Later.</p>{closed}<p>End.</p>'
    assert _body(markup).split("\n\n") == ["Intro.", "2 Open.", "Later.", "End."]


def test_an_unclosed_note_inside_an_unclosed_note_keeps_the_text():
    inner = '<div><p epub:type="footnote">1 Inner.<p>Later prose.</div>'
    assert _body(f'<aside epub:type="footnote">{inner}<p>End.</p>').split() == [
        "1", "Inner.", "Later", "prose.", "End."]


def test_a_number_that_opens_a_line_of_the_title_stays():
    markup = '<h1>The Voyage<br/><a href="#n"><sup>3</sup></a> And it was so</h1><p>Text.</p>'
    assert li._html_extract(f"<html><body>{markup}</body></html>")[1] == "The Voyage 3 And it was so"


def test_unclosed_items_inside_a_note_list_are_still_skipped():
    notes = '<section role="doc-endnotes"><ol><li epub:type="endnote">A.<li epub:type="endnote">B.</ol></section>'
    assert _body(f"<p>Before.</p>{notes}<p>After.</p>").split() == ["Before.", "After."]


def test_a_mark_only_looks_back_a_short_way():
    """Each mark used to scan the whole paragraph before it again."""
    class Part(str):
        read = 0

        def __getitem__(self, key):
            piece = super().__getitem__(key)
            Part.read += len(piece)
            return piece

    assert li._follows_a_word([Part("word " * 100_000), "1"], 1)
    assert 0 < Part.read <= 1000
    assert not li._follows_a_word(["word\n", " ", "1"], 2)
    assert not li._follows_a_word([], 0)
    assert not li._follows_a_word(["Earlier.", "\n" + " " * 201, "3"], 2)


@pytest.mark.parametrize("markup, spoken", [
    ("<ruby>漢字<rt>かんじ</rt></ruby>を読む", "漢字を読む"),
    ("<ruby>漢<rp>(</rp><rt>かん</rt><rp>)</rp>字<rp>(</rp><rt>じ</rt><rp>)</rp></ruby>を読む", "漢字を読む"),
    ("<ruby><rb>漢</rb><rb>字</rb><rtc><rt>かん</rt><rt>じ</rt></rtc></ruby>を読む", "漢字を読む"),
    ("<ruby><ruby>漢字<rt>かんじ</rt></ruby><rt>kanji</rt></ruby>を読む", "漢字を読む"),
    ("<ruby>漢<rt>か<br/>ん</rt>字<rt>じ</rt></ruby>を読む", "漢字を読む"),
    # HTML lets these end tags be left out.
    ("<ruby>漢<rt>かん<rb>字<rt>じ</ruby>を読む", "漢字を読む"),
    ("<ruby>漢字<rp>(<rt>かんじ<rp>)</ruby>を読む", "漢字を読む"),
    ("<ruby><rb>漢<rb>字<rtc><rt>かん<rt>じ</ruby>を読む", "漢字を読む"),
])
def test_ruby_readings_are_not_narrated_after_their_text(markup, spoken):
    assert _body(f"<p>{markup}</p>") == spoken
    title, _text = li._html_to_title_body(f"<body><h1>{markup}</h1><p>本文。</p></body>")
    assert title == spoken


def test_a_ruby_reading_that_never_ends_does_not_swallow_the_chapter():
    assert _body("<p><ruby>漢字<rt>かんじ<p>次の段落。</p><p>最後。</p>").split() == ["漢字", "次の段落。", "最後。"]
