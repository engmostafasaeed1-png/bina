"""BOQ and priced-bid workbooks for the tender tests, generated with openpyxl (no binary files
in the repo). Each builder returns the file's bytes."""

import io
from collections.abc import Sequence

from openpyxl import Workbook

Cell = str | int | float | None

ARABIC_HEADER: tuple[Cell, ...] = ("رقم البند", "الوصف", "الوحدة", "الكمية", "سعر الوحدة", "المبلغ")
ENGLISH_HEADER: tuple[Cell, ...] = (
    "Item No.",
    "Description of Works",
    "Unit",
    "Qty",
    "Unit Rate (SAR)",
    "Amount (SAR)",
)


def workbook(rows: Sequence[Sequence[Cell]], merges: Sequence[str] = ()) -> bytes:
    """An xlsx with ``rows`` on its first sheet, from A1; an empty row is left blank. ``merges``
    are cell ranges merged after the values are written (``E1:F1``)."""
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    for number, row in enumerate(rows, start=1):
        for column, value in enumerate(row, start=1):
            if value is not None:
                sheet.cell(row=number, column=column, value=value)
    for cells in merges:
        sheet.merge_cells(cells)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def arabic_boq() -> bytes:
    """Arabic headers; two sections of two items, each closed by a subtotal; a blank row."""
    return workbook(
        [
            ARABIC_HEADER,
            (None, "أعمال الخرسانة"),
            ("1.1", "خرسانة مسلحة للأساسات", "م3", 120),
            ("1.2", "حديد التسليح", "طن", 15),
            (None, "المجموع"),
            (),
            (None, "أعمال المباني"),
            ("2.1", "بلوك خرساني ٢٠ سم", "م2", 800),
            ("2.2", "لياسة داخلية", "م2", "1,600"),
            (None, "الإجمالي"),
        ]
    )


def titled_boq(title_rows: int = 22) -> bytes:
    """English headers below ``title_rows`` rows of titles and blanks (past the reader's usual
    20-row header search)."""
    titles: list[Sequence[Cell]] = [("Project: Al-Noor Tower",), ("Bill of Quantities",)]
    titles += [()] * (title_rows - len(titles) - 1)
    titles.append(("Prices in SAR, excluding VAT",))
    return workbook(
        [
            *titles,
            ENGLISH_HEADER,
            (None, "Bill No. 1 - Substructure"),
            ("A1", "Excavation in any material", "m3", 450),
            ("A2", "Blinding concrete 50 mm thick", "m2", 300),
            (None, "Sub-total carried to summary"),
        ]
    )


def priced_bid(rows: Sequence[Sequence[Cell]], header: Sequence[Cell] = ARABIC_HEADER) -> bytes:
    return workbook([header, *rows])


def bilingual_merged_boq() -> bytes:
    """A two-row header, Arabic over English, as Gulf BOQs often have. The Arabic row has a
    group header, الأسعار, merged over the rate and amount columns (so its second cell is
    empty); the English row under it names those two sub-columns. Priced, so it serves as a
    bid too."""
    return workbook(
        [
            ("رقم البند", "الوصف", "الوحدة", "الكمية", "الأسعار"),
            ("Item No.", "Description", "Unit", "Qty", "سعر الوحدة / Unit Rate", "المبلغ / Amount"),
            (None, "أعمال الخرسانة / Concrete works"),
            ("1.1", "خرسانة مسلحة / Reinforced concrete", "م3", 120, 450, 54000),
            ("1.2", "حديد التسليح / Rebar", "طن", 15, 3200, 48000),
            (None, "المجموع / Subtotal", None, None, None, 102000),
        ],
        merges=["E1:F1"],
    )
