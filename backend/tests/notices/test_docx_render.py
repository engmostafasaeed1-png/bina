"""Draft letters as Word files: right-to-left Arabic, the letterhead, the draft label, dates."""

import io
import uuid
from datetime import date
from pathlib import Path

from docx import Document
from docx.document import Document as DocxDocument
from docx.oxml.ns import qn

from app.notices.calendar import format_dual
from app.notices.docx_render import (
    ARABIC_FONT,
    DRAFT_LABEL_AR,
    DRAFT_LABEL_EN,
    LABEL_COLOUR,
    render_docx,
    xml_safe,
)
from app.notices.models import LetterDraft

OUT = Path(__file__).parent / "out"  # git-ignored; the visual-check artefacts go here
DAY = date(2026, 11, 24)


def draft(language: str = "ar", **overrides: str) -> LetterDraft:
    values = {
        "reference": "ENG/0456",
        "addressee": "المهندس\nشركة الاستشارات الهندسية",
        "subject": "إشعار بمطالبة بموجب البند 20.2.1",
        "body": "نشير إلى خطابكم المؤرخ في 2 نوفمبر 2026.\n\nونخطركم بموجب هذا بمطالبتنا.",
    }
    if language == "en":
        values = {
            "reference": "ENG/0456",
            "addressee": "The Engineer\nConsult Co.",
            "subject": "Notice of Claim under Sub-Clause 20.2.1",
            "body": "We refer to your letter of 2 November 2026.\n\nWe hereby give notice.",
        }
    values.update(overrides)
    return LetterDraft(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        clock_id=uuid.uuid4(),
        language=language,
        version=1,
        status="ready",
        clause_ref="20.2.1",
        clause_title="Notice of Claim",
        citations=[],
        model="fake-model",
        created_by="cm-1",
        **values,
    )


def render(d: LetterDraft, *, letterhead: bytes | None = None, sent: bool = False) -> bytes:
    return render_docx(d, letterhead=letterhead, sent=sent, date_dual=format_dual(DAY, d.language))  # type: ignore[arg-type]


def opened(data: bytes) -> DocxDocument:
    return Document(io.BytesIO(data))


def header_texts(doc: DocxDocument) -> list[str]:
    return [p.text for p in doc.sections[0].header.paragraphs]


def body_texts(doc: DocxDocument) -> list[str]:
    return [p.text for p in doc.paragraphs]


def letterhead() -> bytes:
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "ACME Contracting Co. — Riyadh"
    doc.add_paragraph("Letterhead body line")
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def test_docx_arabic_paragraphs_are_bidi_and_rtl() -> None:
    data = render(draft("ar"))
    OUT.mkdir(exist_ok=True)
    (OUT / "draft-ar.docx").write_bytes(data)
    doc = opened(data)

    sect_pr = doc.sections[0]._sectPr
    assert sect_pr.find(qn("w:bidi")) is not None
    paragraphs = [p for p in doc.paragraphs if p.text] + [
        p for p in doc.sections[0].header.paragraphs if p.text
    ]
    assert len(paragraphs) >= 7
    for paragraph in paragraphs:
        p_pr = paragraph._p.pPr
        assert p_pr is not None and p_pr.find(qn("w:bidi")) is not None, paragraph.text
        for run in paragraph.runs:
            r_pr = run._r.rPr
            assert r_pr is not None and r_pr.find(qn("w:rtl")) is not None, run.text
            fonts = r_pr.find(qn("w:rFonts"))
            assert fonts is not None
            for slot in ("w:cs", "w:ascii", "w:hAnsi"):
                assert fonts.get(qn(slot)) == ARABIC_FONT, slot
    # The font is referenced, not embedded.
    assert not any("fonts/" in p.partname for p in doc.part.package.iter_parts())


def test_docx_english_is_left_to_right() -> None:
    data = render(draft("en"))
    OUT.mkdir(exist_ok=True)
    (OUT / "draft-en.docx").write_bytes(data)
    doc = opened(data)
    xml = doc.element.xml + doc.sections[0].header._element.xml
    assert "w:bidi" not in xml
    assert "w:rtl" not in xml
    assert "Notice of Claim under Sub-Clause 20.2.1" in body_texts(doc)[3]


def test_docx_layout_lines_in_order() -> None:
    doc = opened(render(draft("en")))
    texts = [t for t in body_texts(doc) if t]
    assert texts[:5] == [
        "Reference: ENG/0456",
        f"Date: {format_dual(DAY, 'en')}",
        "The Engineer\nConsult Co.",
        "Subject: Notice of Claim under Sub-Clause 20.2.1",
        "Contract clause: 20.2.1 — Notice of Claim",
    ]
    # The body is split into paragraphs on blank lines.
    assert texts[5:] == [
        "We refer to your letter of 2 November 2026.",
        "We hereby give notice.",
    ]
    subject_runs = doc.paragraphs[3].runs
    assert all(r.bold for r in subject_runs)


def test_docx_uses_letterhead_header() -> None:
    doc = opened(render(draft("en"), letterhead=letterhead()))
    headers = header_texts(doc)
    assert "ACME Contracting Co. — Riyadh" in headers
    assert DRAFT_LABEL_EN in headers
    texts = body_texts(doc)
    assert texts[0] == "Letterhead body line"  # the letterhead's own body stays first
    assert "Subject: Notice of Claim under Sub-Clause 20.2.1" in texts

    plain = opened(render(draft("en")))
    assert "ACME Contracting Co. — Riyadh" not in header_texts(plain)


def test_docx_draft_label_until_sent() -> None:
    for language, label in (("ar", DRAFT_LABEL_AR), ("en", DRAFT_LABEL_EN)):
        doc = opened(render(draft(language)))
        [paragraph] = [p for p in doc.sections[0].header.paragraphs if p.text == label]
        for run in paragraph.runs:
            assert run.font.color.rgb is not None
            assert str(run.font.color.rgb).lower() == LABEL_COLOUR.lstrip("#")
            assert run.bold

        sent = opened(render(draft(language), sent=True))
        everything = header_texts(sent) + body_texts(sent)
        assert label not in everything
    assert DRAFT_LABEL_EN == "Draft — not sent"
    assert DRAFT_LABEL_AR == "مسودة — لم تُرسل"
    assert LABEL_COLOUR == "#c62f2f"

    # A letterhead keeps the label too, until sent.
    assert DRAFT_LABEL_EN in header_texts(opened(render(draft("en"), letterhead=letterhead())))
    assert DRAFT_LABEL_EN not in header_texts(
        opened(render(draft("en"), letterhead=letterhead(), sent=True))
    )


def test_docx_dual_date_line() -> None:
    ar = body_texts(opened(render(draft("ar"))))
    assert f"التاريخ: {format_dual(DAY, 'ar')}" in ar
    assert "24 نوفمبر 2026م" in format_dual(DAY, "ar")
    en = body_texts(opened(render(draft("en"))))
    assert f"Date: {format_dual(DAY, 'en')}" in en
    assert format_dual(DAY, "en").startswith("24 Nov 2026 (")


def test_docx_clause_line_comes_from_the_duty() -> None:
    texts = body_texts(opened(render(draft("ar"))))
    assert "البند التعاقدي: 20.2.1 — Notice of Claim" in texts


def test_docx_survives_control_characters() -> None:
    d = draft("en", subject="Notice\x00 of\x0b claim", body="Line\x01 one\x1f.\r\n\r\nTwo￾.")
    texts = body_texts(opened(render(d)))
    assert "Subject: Notice of claim" in texts
    assert texts[-2:] == ["Line one.", "Two."]
    assert xml_safe("a\x00b\tc\nd\x7f\ud800") == "ab\tc\nd\x7f"


def test_docx_without_reference_omits_the_line() -> None:
    texts = body_texts(opened(render(draft("en", reference=""))))
    assert not any(t.startswith("Reference:") for t in texts)
