"""Reading a BOQ and a priced bid: headers in English or Arabic, sections, subtotals, matching."""

import json
import uuid
from decimal import Decimal
from pathlib import Path

import pytest

from app.tenders.importing import (
    WARNING_TEXTS,
    TenderImportError,
    normalise,
    read_boq,
    read_priced_bid,
)
from app.tenders.models import BoqItem
from tests.tenders.fixtures import (
    arabic_boq,
    bilingual_merged_boq,
    priced_bid,
    titled_boq,
    workbook,
)


def items_of(data: bytes) -> list[BoqItem]:
    """The BOQ's rows as unsaved items (ids given here), as the API passes them."""
    return [
        BoqItem(
            id=uuid.uuid4(),
            seq=row.seq,
            ref=row.ref,
            section=row.section,
            description=row.description,
            unit=row.unit,
            quantity=row.quantity,
        )
        for row in read_boq(data, "boq.xlsx").items
    ]


def test_boq_with_arabic_headers_sections_and_subtotals() -> None:
    boq = read_boq(arabic_boq(), "جدول الكميات.xlsx")

    assert len(boq.items) == 4
    assert boq.sections == ["أعمال الخرسانة", "أعمال المباني"]
    assert boq.skipped == 2  # the two subtotal rows; the blank row is not counted
    assert boq.header_row == 1
    assert [(i.seq, i.ref, i.section, i.unit, i.quantity) for i in boq.items] == [
        (1, "1.1", "أعمال الخرسانة", "م3", Decimal(120)),
        (2, "1.2", "أعمال الخرسانة", "طن", Decimal(15)),
        (3, "2.1", "أعمال المباني", "م2", Decimal(800)),
        (4, "2.2", "أعمال المباني", "م2", Decimal(1600)),  # "1,600" as text
    ]
    assert boq.items[2].description == "بلوك خرساني ٢٠ سم"
    assert boq.warnings == []


def test_boq_header_below_title_rows() -> None:
    boq = read_boq(titled_boq(title_rows=22), "boq.xlsx")

    assert boq.header_row == 23  # beyond the reader's default 20-row search
    assert [(i.ref, i.description, i.unit, i.quantity) for i in boq.items] == [
        ("A1", "Excavation in any material", "m3", Decimal(450)),
        ("A2", "Blinding concrete 50 mm thick", "m2", Decimal(300)),
    ]
    assert boq.sections == ["Bill No. 1 - Substructure"]
    assert boq.skipped == 1


def test_boq_header_past_thirty_rows_is_refused() -> None:
    with pytest.raises(TenderImportError) as refused:
        read_boq(titled_boq(title_rows=31), "boq.xlsx")
    assert refused.value.code == "no_header"


def test_boq_from_csv_and_wrong_file_types() -> None:
    csv = b'Item,Description,Unit,Qty\n1,Site clearance,m2,"2,500"\n'
    [item] = read_boq(csv, "boq.csv").items
    assert (item.ref, item.description, item.quantity) == ("1", "Site clearance", Decimal(2500))

    with pytest.raises(TenderImportError) as pdf:
        read_boq(b"%PDF-1.7 not a table", "boq.pdf")
    assert pdf.value.code == "wrong_file_type"

    with pytest.raises(TenderImportError) as no_description:
        read_boq(workbook([("Item", "Unit", "Qty"), ("1", "m2", 5)]), "boq.xlsx")
    assert no_description.value.code == "no_description"


def test_normalise_folds_case_space_punctuation_and_arabic_forms() -> None:
    assert normalise("  Reinforced   CONCRETE, grade-40 ") == "reinforced concrete grade 40"
    # tashkeel and tatweel removed; أ إ آ as ا; ى as ي; ة as ه; Arabic digits as ASCII
    assert normalise("خَرَسـانة مُسَلَّحة") == normalise("خرسانه مسلحه")
    assert normalise("أعمال إنشائية آمنة") == "اعمال انشائيه امنه"
    assert normalise("مبنى") == "مبني"
    assert normalise("بلوك ٢٠ سم") == "بلوك 20 سم"


def test_bid_matches_by_ref_then_description_and_lists_unmatched() -> None:
    items = items_of(arabic_boq())
    data = priced_bid(
        [
            (None, "أعمال الخرسانة"),
            # by ref, though the bidder reworded the description
            ("1.1", "خرسانة مسلحة للقواعد", "م3", 120, 450, 54000),
            # an unknown ref: matched by description, with diacritics, tatweel and spaces
            ("1.2a", "حَديـد   التسليح", "طن", 15, "3,200", 48000),
            ("1.1", "خرسانة مسلحة للأساسات", "م3", 120, 460, 55200),  # 1.1 again
            (None, "المجموع", None, None, None, 102000),
            ("2.1", "بلوك خرساني ٢٠ سم", "م2", 800, "Included", None),
            ("9.9", "أعمال إضافية", "مقطوعية", 1, 5000, 5000),
            # 2.2 (لياسة داخلية) is not priced at all
            (None, "الإجمالي", None, None, None, 107000),
        ]
    )

    bid = read_priced_bid(data, "bid.xlsx", items)

    by_seq = {item.id: item.seq for item in items}
    assert [(by_seq[r.boq_item_id], r.matched_by, r.rate, r.amount, r.note) for r in bid.rates] == [
        (1, "ref", Decimal(450), Decimal(54000), None),
        (2, "description", Decimal(3200), Decimal(48000), None),
        (3, "ref", None, None, "Included"),
    ]
    assert [(r.ref, r.description, r.reason) for r in bid.unmatched_rows] == [
        ("1.1", "خرسانة مسلحة للأساسات", "duplicate"),
        ("9.9", "أعمال إضافية", "no_match"),
    ]
    assert bid.unmatched_rows[1].rate == Decimal(5000)
    assert bid.skipped == 2


def test_stated_total_read_from_total_row() -> None:
    boq = workbook(
        [
            ("Item", "Description", "Unit", "Qty"),
            ("A1", "Excavation", "m3", 450),
            ("B1", "Blockwork", "m2", 800),
        ]
    )
    items = items_of(boq)
    csv = (
        b"Item,Description,Unit,Qty,Rate,Amount\n"
        b'A1,Excavation,m3,450,25,"11,250.00"\n'
        b',Sub-total carried forward,,,,"11,250.00"\n'
        b'B1,Blockwork,m2,800,40.5,"32,400.00"\n'
        b',Total carried to summary,,,,"32,400.00"\n'
        b',Grand Total,,,,"43,650.50"\n'
    )

    bid = read_priced_bid(csv, "bid.csv", items)

    assert bid.stated_total == Decimal("43650.50")  # not a subtotal or a carried total
    assert [r.rate for r in bid.rates] == [Decimal(25), Decimal("40.5")]
    assert bid.skipped == 3

    no_total = read_priced_bid(
        workbook(
            [("Item", "Description", "Unit", "Qty", "Rate"), ("A1", "Excavation", "m3", 1, 2)]
        ),
        "bid.xlsx",
        items,
    )
    assert no_total.stated_total is None


def test_bid_without_rate_or_amount_column_is_refused() -> None:
    items = items_of(arabic_boq())
    with pytest.raises(TenderImportError) as refused:
        read_priced_bid(arabic_boq_without_prices(), "bid.xlsx", items)
    assert refused.value.code == "no_rate"


def arabic_boq_without_prices() -> bytes:
    return workbook([("رقم البند", "الوصف", "الوحدة", "الكمية"), ("1.1", "خرسانة", "م3", 1)])


def test_two_row_bilingual_header_with_merged_group() -> None:
    data = bilingual_merged_boq()

    boq = read_boq(data, "boq.xlsx")

    assert boq.header_row == 1
    # the English header row is not an item; it and the subtotal are skipped
    assert [(i.ref, i.description, i.unit, i.quantity) for i in boq.items] == [
        ("1.1", "خرسانة مسلحة / Reinforced concrete", "م3", Decimal(120)),
        ("1.2", "حديد التسليح / Rebar", "طن", Decimal(15)),
    ]
    assert boq.skipped == 2
    assert boq.sections == ["أعمال الخرسانة / Concrete works"]

    # the rate and amount sub-columns under the merged group are read
    bid = read_priced_bid(data, "bid.xlsx", items_of(data))
    assert [(r.rate, r.amount) for r in bid.rates] == [
        (Decimal(450), Decimal(54000)),
        (Decimal(3200), Decimal(48000)),
    ]
    assert bid.unmatched_rows == []
    assert bid.skipped == 2


def test_priced_row_without_quantity_or_unit_is_a_lump_sum_item() -> None:
    boq = read_boq(
        workbook(
            [
                ("Item", "Description", "Unit", "Qty", "Rate", "Amount"),
                (None, "Preliminaries"),
                ("P1", "Mobilisation and site setup", None, None, None, 25000),
                ("P2", "Site offices", "month", 18),
            ]
        ),
        "boq.xlsx",
    )

    assert [(i.ref, i.section, i.unit, i.quantity, i.amount) for i in boq.items] == [
        ("P1", "Preliminaries", "LS", Decimal(1), Decimal(25000)),
        ("P2", "Preliminaries", "month", Decimal(18), None),  # P1 did not start a section
    ]
    assert boq.sections == ["Preliminaries"]


def test_bid_lump_sum_row_is_priced_not_a_section() -> None:
    items = items_of(
        workbook(
            [
                ("Item", "Description", "Unit", "Qty"),
                (None, "Preliminaries"),
                ("P1", "Mobilisation and site setup", "LS", 1),
                (None, "Concrete"),
                ("C1", "Blinding", "m2", 300),
            ]
        )
    )
    bid = read_priced_bid(
        workbook(
            [
                ("Item", "Description", "Unit", "Qty", "Rate", "Amount"),
                (None, "Preliminaries"),
                (None, "Mobilisation and site setup", None, None, None, 25000),
                (None, "Concrete"),
                (None, "Blinding", "m2", 300, 18, 5400),
            ]
        ),
        "bid.xlsx",
        items,
    )

    by_id = {item.id: item.ref for item in items}
    assert [(by_id[r.boq_item_id], r.matched_by, r.rate, r.amount) for r in bid.rates] == [
        ("P1", "description", None, Decimal(25000)),
        ("C1", "description", Decimal(18), Decimal(5400)),
    ]
    assert bid.unmatched_rows == []


def test_section_subtotal_at_the_end_is_not_the_stated_total() -> None:
    items = items_of(arabic_boq())
    bid = read_priced_bid(
        priced_bid(
            [
                (None, "أعمال الخرسانة"),
                ("1.1", "خرسانة مسلحة للأساسات", "م3", 120, 450, 54000),
                ("1.2", "حديد التسليح", "طن", 15, 3200, 48000),
                (None, "المجموع", None, None, None, 102000),
                (None, "أعمال المباني"),
                ("2.1", "بلوك خرساني ٢٠ سم", "م2", 800, 60, 48000),
                ("2.2", "لياسة داخلية", "م2", 1600, 25, 40000),
                (None, "المجموع", None, None, None, 88000),  # the last section's subtotal
            ]
        ),
        "bid.xlsx",
        items,
    )

    assert bid.stated_total is None
    assert bid.skipped == 2

    with_grand = read_priced_bid(
        priced_bid(
            [
                ("1.1", "خرسانة مسلحة للأساسات", "م3", 120, 450, 54000),
                (None, "المجموع", None, None, None, 54000),
                ("2.1", "بلوك خرساني ٢٠ سم", "م2", 800, 60, 48000),
                (None, "المجموع", None, None, None, 48000),
                (None, "الإجمالي العام", None, None, None, 102000),
            ]
        ),
        "bid.xlsx",
        items,
    )
    assert with_grand.stated_total == Decimal(102000)


def test_warnings_are_codes_with_their_row_and_an_english_fallback() -> None:
    """Ruling R12: the screens show each warning in the reader's language from its code."""
    csv = "البند,الوصف,الوحدة,الكمية\n1.1,خرسانة,م3,كثير\n1.2,حديد,طن,15\n".encode("cp1256")
    boq = read_boq(csv, "boq.csv")
    assert [(w.code, w.row, w.text) for w in boq.warnings] == [
        (
            "decoded_cp1256",
            None,
            "The file was not in UTF-8 and was read as Windows-1256 (Arabic).",
        ),
        ("quantity_not_number", 2, "Row 2: the quantity is not a number."),
    ]
    no_quantity = read_boq(b"ref,description,unit\n1.1,Concrete,m3\n", "boq.csv")
    assert [(w.code, w.row) for w in no_quantity.warnings] == [("no_quantity_column", None)]


def test_every_warning_code_is_worded_in_english_and_arabic() -> None:
    frontend = Path(__file__).resolve().parents[3] / "frontend" / "messages"
    if not frontend.is_dir():
        pytest.skip("the frontend sources are not here")
    for language in ("en", "ar"):
        worded = json.loads((frontend / f"{language}.json").read_text("utf-8"))["tenders"][
            "importWarnings"
        ]
        assert sorted(set(WARNING_TEXTS) - set(worded)) == [], language
