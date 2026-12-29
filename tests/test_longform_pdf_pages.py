"""Page numbers in imported PDFs."""
import time

import pytest


def _script(monkeypatch, pages):
    """Import a PDF whose pages extract as ``pages``."""
    import pypdf

    from services.longform_import import pdf_to_chapter_script

    class _Page:
        def __init__(self, text):
            self.text = text

        def extract_text(self):
            if self.text is None:
                raise ValueError("unreadable page")
            return self.text

    class _Reader:
        is_encrypted = False

        def __init__(self, _stream):
            self.pages = [_Page(text) for text in pages]

    monkeypatch.setattr(pypdf, "PdfReader", _Reader)
    return pdf_to_chapter_script(b"%PDF-")


_TEXT = ["The house stood at the end of the", "lane.", "Nobody lived there.", "The river rose."]


@pytest.mark.parametrize("mark", ["{}", "- {} -", "\u2013 {} \u2013", "Page {}", "{} / 300", "page {} of 300"])
@pytest.mark.parametrize("layout", ["{mark}\n{text}", "{text}\n{mark}", "\n {mark} \n\n{text}\n"])
@pytest.mark.parametrize("first", [1, 57, 997])
def test_page_numbers_are_not_narrated(monkeypatch, mark, layout, first):
    pages = [layout.format(mark=mark.format(first + i), text=text) for i, text in enumerate(_TEXT)]
    assert _script(monkeypatch, pages) == (
        "The house stood at the end of the\n\nlane.\n\nNobody lived there.\n\nThe river rose.")


def test_page_numbers_go_on_after_pages_without_one(monkeypatch):
    pages = ["Title", None, "", "One.\n2", "3\nTwo.", "Three.", "Four.\n5"]
    assert _script(monkeypatch, pages) == "Title\n\nOne.\n\nTwo.\n\nThree.\n\nFour."


def test_a_chapter_number_beside_the_page_number_is_kept(monkeypatch):
    pages = [f"{n}\nText {n}.\n{n}" for n in range(1, 5)]
    pages[3] = "Text 4.\n4"
    script = _script(monkeypatch, pages)
    assert script.startswith("1\nText 1.\n\n2\nText 2.\n\n3\nText 3.")


@pytest.mark.parametrize("pages", [
    ["1\nOnly one page."],
    ["1\nFirst chapter.", "Goes on.", "2\nSecond chapter.", "Goes on.", "3\nThird chapter."],
    ["1984\nA flood.", "1985\nA drought.", "1986\nA harvest.", "1987\nA wedding."],
    ["He was born in\n1984", "She came in\n1991", "They left in\n1999"],
    ["Chapter 1\nA.", "Chapter 2\nB.", "Chapter 3\nC."],
    ["1000\nA flood.", "1001\nA drought.", "1002\nA harvest."],
    ["1. Apples", "2. Pears", "3. Plums"],
    ["At noon it was\n-1", "By dusk\n-2", "At midnight\n-3"],
])
def test_other_numbers_at_a_page_edge_are_still_narrated(monkeypatch, pages):
    script = _script(monkeypatch, pages)
    assert script.replace("# ", "") == "\n\n".join(pages)


def test_scan_with_only_page_numbers_is_reported_as_a_scan(monkeypatch):
    with pytest.raises(ValueError, match="scanned or image-only"):
        _script(monkeypatch, ["1", "2", "3"])


def test_long_pdf_is_cleaned_in_linear_time():
    from services.longform_import import _drop_page_numbers

    pages = [f"{'9 ' * 20_000}\n{n}" for n in range(1, 5001)]
    start = time.perf_counter()
    assert _drop_page_numbers(pages)[-1] == ("9 " * 20_000).strip()
    assert time.perf_counter() - start < 10
