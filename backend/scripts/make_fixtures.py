"""Generate test fixtures. Run: uv run python scripts/make_fixtures.py

``contract_en.pdf`` is committed and other tests and the eval set depend on its exact bytes
(fpdf2 stamps a creation date, so a regenerated copy would differ). It is written only when
missing; delete it deliberately to regenerate.
"""

import io
from pathlib import Path

from fpdf import FPDF
from PIL import Image, ImageDraw, ImageFont

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
OUT = FIXTURES / "contract_en.pdf"
SCANNED_OUT = FIXTURES / "contract_ar_scanned.pdf"
NOT_A_PDF_OUT = FIXTURES / "not_a_pdf.pdf"

_FONT_CANDIDATES = ["arial.ttf", "tahoma.ttf", "DejaVuSans.ttf", "NotoSansArabic-Regular.ttf"]
_SCANNED_LINES = [
    ["عقد المقاولة - الشروط العامة", "مدة الإنجاز ثمانية عشر شهرا من تاريخ المباشرة"],
    ["فترة إشعار العيوب 365 يوما", "يلتزم المقاول بإصلاح كل عيب على نفقته"],
]

PAGES = [
    (
        "Construction Contract - General Conditions",
        [
            "1. Parties. This contract is made between the Employer and the Contractor "
            "for the construction of a residential building at Plot 12.",
            "2. Contract Price. The Contractor shall complete the Works for a fixed "
            "lump sum, payable in monthly instalments against certified progress.",
            "3. Time for Completion. The Works shall be completed within 18 months "
            "of the Commencement Date.",
        ],
    ),
    (
        "Defects Liability",
        [
            "4. Defects Notification Period. The defects notification period is "
            "365 days from the date of practical completion. The Employer shall "
            "notify the Contractor of any defect during this period.",
            "5. Making Good. The Contractor shall make good each notified defect "
            "at its own cost within a reasonable time.",
        ],
    ),
    (
        "Termination and Disputes",
        [
            "6. Termination. Either party may terminate this contract by written "
            "notice if the other party commits a material breach and fails to remedy "
            "it within 28 days of notice.",
            "7. Disputes. Disputes shall first be referred to the Engineer and, if "
            "unresolved, to arbitration.",
        ],
    ),
]


def _font() -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(name, 44)
        except OSError:
            continue
    return ImageFont.load_default(size=44)


def _page_image(lines: list[str]) -> Image.Image:
    image = Image.new("L", (1240, 1754), color=255)  # A4 at 150 dpi
    draw = ImageDraw.Draw(image)
    font = _font()
    for i, line in enumerate(lines):
        draw.text((1100, 200 + i * 90), line, fill=0, font=font, anchor="ra")
    return image


def make_scanned_pdf() -> None:
    """Image-only PDF: each page is a bitmap with no text layer."""
    pdf = FPDF(unit="pt", format=(595, 842))
    for lines in _SCANNED_LINES:
        pdf.add_page()
        pdf.image(_page_image(lines), x=0, y=0, w=595, h=842)
    pdf.output(str(SCANNED_OUT))
    print(f"wrote {SCANNED_OUT}")


def make_not_a_pdf() -> None:
    """PNG bytes with a .pdf name: intake must go by the %PDF- header, not the filename."""
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), color=(200, 30, 30)).save(buffer, format="PNG")
    NOT_A_PDF_OUT.write_bytes(buffer.getvalue())
    print(f"wrote {NOT_A_PDF_OUT}")


def make_contract_en() -> None:
    pdf = FPDF()
    for heading, paragraphs in PAGES:
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 16)
        pdf.cell(0, 12, heading, new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", size=12)
        for para in paragraphs:
            pdf.multi_cell(0, 8, para, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(4)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(OUT))
    print(f"wrote {OUT}")


def main() -> None:
    if OUT.exists():
        print(f"kept {OUT} (exists; its bytes must not change)")
    else:
        make_contract_en()
    make_scanned_pdf()
    make_not_a_pdf()


if __name__ == "__main__":
    main()
