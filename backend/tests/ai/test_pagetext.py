"""``page_texts`` / ``all_pages_have_text``: per-page PDF text, blank for a page without text."""

import logging
from io import BytesIO

import pytest
from fpdf import FPDF
from pypdf import PdfReader, PdfWriter

from app.ai.pagetext import all_pages_have_text, page_texts

_P1 = "The Contractor shall complete the Works within the Time for Completion."
_P2 = "The Employer shall pay each interim payment certificate within 56 days."


def _pdf(pages: list[str | None]) -> bytes:
    """One page per entry: text, or ``None`` for a page holding only a drawn rectangle."""
    pdf = FPDF(format="A4")
    pdf.set_font("Helvetica", size=11)
    for text in pages:
        pdf.add_page()
        if text is None:
            pdf.rect(20, 20, 50, 50, style="F")
        else:
            pdf.multi_cell(0, 6, text)
    return bytes(pdf.output())


def test_two_text_pages_give_two_strings() -> None:
    pages = page_texts(_pdf([_P1, _P2]))
    assert len(pages) == 2
    assert "Time for Completion" in pages[0]
    assert "interim payment certificate" in pages[1]
    assert all_pages_have_text(pages) is True


def test_page_without_text_is_empty_string() -> None:
    pages = page_texts(_pdf([_P1, None, _P2]))
    assert len(pages) == 3
    assert pages[1] == ""
    assert pages[0] != ""
    assert pages[2] != ""
    assert all_pages_have_text(pages) is False


def test_page_with_a_few_characters_counts_as_no_text() -> None:
    assert page_texts(_pdf(["Page 2 of 9"])) == [""]


def test_corrupt_pdf_gives_empty_list() -> None:
    assert page_texts(b"not a pdf at all") == []
    assert page_texts(b"") == []
    assert page_texts(_pdf([_P1])[:200]) == []


def test_encrypted_pdf_gives_empty_list() -> None:
    writer = PdfWriter(clone_from=PdfReader(BytesIO(_pdf([_P1]))))
    writer.encrypt("secret")
    out = BytesIO()
    writer.write(out)
    assert page_texts(out.getvalue()) == []


def test_all_pages_have_text() -> None:
    assert all_pages_have_text(["abc", "def"]) is True
    assert all_pages_have_text(["abc", "  \n "]) is False
    assert all_pages_have_text(["abc", ""]) is False
    assert all_pages_have_text([]) is False


def test_encrypted_with_empty_user_password_is_read() -> None:
    writer = PdfWriter(clone_from=PdfReader(BytesIO(_pdf([_P1, _P2]))))
    writer.encrypt(user_password="", owner_password="owner")
    out = BytesIO()
    writer.write(out)
    pages = page_texts(out.getvalue())
    assert len(pages) == 2
    assert "Time for Completion" in pages[0]


def test_real_arabic_pdf_extracts_in_logical_order() -> None:
    from app.ai.verify import find_quote
    from evals.notices.build_pdfs import DEFAULT_FONT, ArabicUnavailableError, render_pdf

    text = "المادة الخامسة: يلتزم المقاول بإنجاز الأعمال خلال مئة يوم من تاريخ تسلم الموقع"
    try:
        data = render_pdf([text], "ar", DEFAULT_FONT)
    except ArabicUnavailableError:
        pytest.skip("Arabic font or uharfbuzz not available")
    pages = page_texts(data)
    assert len(pages) == 1
    assert find_quote("يلتزم المقاول بإنجاز الأعمال خلال مئة يوم", pages, 1) == (1, 1)


def test_a_failing_page_logs_only_the_exception_type(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from pypdf import PageObject

    def broken(self: PageObject, *args: object, **kwargs: object) -> str:
        raise ValueError("could not decode: The Employer shall pay SECRET-PAGE-TEXT")

    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(PageObject, "extract_text", broken)
    assert page_texts(_pdf([_P1, _P2])) == ["", ""]
    assert "ValueError" in caplog.text
    assert "SECRET-PAGE-TEXT" not in caplog.text and "Employer" not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)
