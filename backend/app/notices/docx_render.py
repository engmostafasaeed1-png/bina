"""Render a letter draft as a Word file (``.docx``), right to left for Arabic.

The file starts from the tenant's letterhead ``.docx`` when there is one (its headers, footers
and any body text stay), otherwise from a blank document. It then gets the reference, the date
in both calendars, the addressee, the subject, the clause reference line (the duty's stored
``clause_ref``, never model text) and the body, one paragraph per blank-line-separated block.

Arabic sets ``w:bidi`` on the section and on every added paragraph, ``w:rtl`` on every run,
and the font IBM Plex Sans Arabic in the ``w:cs`` slot (and ``w:ascii``/``w:hAnsi``). The font
is referenced, never embedded. English is left to right with no bidi.

Until the notice is marked sent, each header carries the line "Draft — not sent" (Arabic
"مسودة — لم تُرسل") in red. Bina never sends the letter.

Text is cleaned of characters XML cannot hold, so a pasted control character cannot corrupt
the file.
"""

import io
import re

from docx import Document
from docx.document import Document as DocxDocument
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.oxml.xmlchemy import BaseOxmlElement
from docx.section import _Header
from docx.shared import Pt, RGBColor
from docx.text.paragraph import Paragraph

from app.notices.models import LetterDraft

ARABIC_FONT = "IBM Plex Sans Arabic"
LABEL_COLOUR = "#c62f2f"
DRAFT_LABEL_EN = "Draft — not sent"
DRAFT_LABEL_AR = "مسودة — لم تُرسل"

_LABELS = {
    "en": {
        "reference": "Reference: ",
        "date": "Date: ",
        "subject": "Subject: ",
        "clause": "Contract clause: ",
        "draft": DRAFT_LABEL_EN,
    },
    "ar": {
        "reference": "المرجع: ",
        "date": "التاريخ: ",
        "subject": "الموضوع: ",
        "clause": "البند التعاقدي: ",
        "draft": DRAFT_LABEL_AR,
    },
}

# XML 1.0 forbids these code points (tab, newline and carriage return are allowed).
_XML_INVALID_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿\ud800-\udfff]")
_BLANK_LINE_RE = re.compile(r"\n[ \t]*\n")

# Schema order: the elements that must follow ``w:bidi`` in a paragraph's and a section's
# properties, and ``w:lang`` in a run's.
_PPR_AFTER_BIDI = (
    "w:adjustRightInd",
    "w:snapToGrid",
    "w:spacing",
    "w:ind",
    "w:contextualSpacing",
    "w:mirrorIndents",
    "w:suppressOverlap",
    "w:jc",
    "w:textDirection",
    "w:textAlignment",
    "w:textboxTightWrap",
    "w:outlineLvl",
    "w:divId",
    "w:cnfStyle",
    "w:rPr",
    "w:sectPr",
    "w:pPrChange",
)
_SECTPR_AFTER_BIDI = ("w:rtlGutter", "w:docGrid", "w:printerSettings", "w:sectPrChange")
_RPR_AFTER_LANG = ("w:eastAsianLayout", "w:specVanish", "w:oMath")


def xml_safe(value: str) -> str:
    """``value`` without the characters XML 1.0 cannot hold."""
    return _XML_INVALID_RE.sub("", value)


def paragraphs_of(body: str) -> list[str]:
    """Plain text split into paragraphs on blank lines; single newlines stay line breaks."""
    text = xml_safe(body).replace("\r\n", "\n").replace("\r", "\n").strip()
    return [block.strip() for block in _BLANK_LINE_RE.split(text) if block.strip()]


def _clean_lines(value: str) -> str:
    return xml_safe(value).replace("\r\n", "\n").replace("\r", "\n").strip()


def _insert(parent: BaseOxmlElement, tag: str, successors: tuple[str, ...]) -> BaseOxmlElement:
    found = parent.find(qn(tag))
    if found is not None:
        return found  # type: ignore[no-any-return]
    element = OxmlElement(tag)
    parent.insert_element_before(element, *successors)
    return element


class _Writer:
    def __init__(self, doc: DocxDocument, language: str) -> None:
        self.doc = doc
        self.rtl = language == "ar"
        self.labels = _LABELS["ar" if self.rtl else "en"]

    def style(self, paragraph: Paragraph) -> Paragraph:
        if self.rtl:
            _insert(paragraph._p.get_or_add_pPr(), "w:bidi", _PPR_AFTER_BIDI)
        return paragraph

    def run(
        self, paragraph: Paragraph, text: str, *, bold: bool = False, colour: str | None = None
    ) -> None:
        run = paragraph.add_run(text)
        font = run.font
        font.name = ARABIC_FONT  # the w:ascii and w:hAnsi slots
        run._r.get_or_add_rPr().get_or_add_rFonts().set(qn("w:cs"), ARABIC_FONT)
        if bold:
            font.bold = True
            font.cs_bold = True
        if colour is not None:
            font.color.rgb = RGBColor.from_string(colour.lstrip("#").upper())
        if self.rtl:
            font.rtl = True
            lang = _insert(run._r.get_or_add_rPr(), "w:lang", _RPR_AFTER_LANG)
            lang.set(qn("w:bidi"), "ar-SA")

    def line(self, text: str, *, label: str = "", bold: bool = False) -> None:
        paragraph = self.style(self.doc.add_paragraph())
        paragraph.paragraph_format.space_after = Pt(8)
        if label:
            self.run(paragraph, label, bold=bold)
        self.run(paragraph, text, bold=bold)

    def sections(self) -> None:
        if self.rtl:
            for section in self.doc.sections:
                _insert(section._sectPr, "w:bidi", _SECTPR_AFTER_BIDI)

    def draft_label(self) -> None:
        """The red "not sent" line in every header that shows."""
        odd_even = self.doc.settings.odd_and_even_pages_header_footer
        for index, section in enumerate(self.doc.sections):
            headers = [section.header]
            if section.different_first_page_header_footer:
                headers.append(section.first_page_header)
            if odd_even:
                headers.append(section.even_page_header)
            for header in headers:
                if index == 0 or not header.is_linked_to_previous:
                    self._label(header)

    def _label(self, header: _Header) -> None:
        created = header.is_linked_to_previous  # no header of its own yet: one is added
        paragraphs = header.paragraphs
        if created and paragraphs and not paragraphs[-1].text:
            paragraph = paragraphs[-1]
        else:
            paragraph = header.add_paragraph()
        self.style(paragraph)
        self.run(paragraph, self.labels["draft"], bold=True, colour=LABEL_COLOUR)


def _start(letterhead: bytes | None) -> DocxDocument:
    return Document(io.BytesIO(letterhead)) if letterhead is not None else Document()


def render_docx(
    draft: LetterDraft, *, letterhead: bytes | None, sent: bool, date_dual: str
) -> bytes:
    """The draft as ``.docx`` bytes.

    ``letterhead`` is the tenant's template (``None`` for the plain layout); a template
    python-docx cannot open raises, and the caller falls back to the plain layout.
    ``date_dual`` is the letter date in both calendars, in the draft's language. Without
    ``sent`` every header carries the red draft label.
    """
    doc = _start(letterhead)
    writer = _Writer(doc, draft.language)
    labels = writer.labels
    writer.sections()
    if not sent:
        writer.draft_label()

    reference = _clean_lines(draft.reference or "")
    if reference:
        writer.line(reference, label=labels["reference"])
    writer.line(_clean_lines(date_dual), label=labels["date"])
    addressee = _clean_lines(draft.addressee or "")
    if addressee:
        writer.line(addressee)
    writer.line(_clean_lines(draft.subject or ""), label=labels["subject"], bold=True)
    clause = _clean_lines(draft.clause_ref)
    title = _clean_lines(draft.clause_title)
    writer.line(f"{clause} — {title}" if title else clause, label=labels["clause"])
    for block in paragraphs_of(draft.body or ""):
        writer.line(block)

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
