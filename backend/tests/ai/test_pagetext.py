"""``page_texts`` / ``all_pages_have_text``: per-page PDF text, blank for a page without text."""

from io import BytesIO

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
