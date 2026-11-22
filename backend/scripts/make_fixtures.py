"""Generate test fixtures. Run: uv run python scripts/make_fixtures.py"""

from pathlib import Path

from fpdf import FPDF

OUT = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "contract_en.pdf"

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


def main() -> None:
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


if __name__ == "__main__":
    main()
