"""Reading a BOQ and a priced bid: headers in English or Arabic, sections, subtotals, matching."""

import uuid
from decimal import Decimal

import pytest

from app.tenders.importing import TenderImportError, normalise, read_boq, read_priced_bid
from app.tenders.models import BoqItem
from tests.tenders.fixtures import arabic_boq, priced_bid, titled_boq, workbook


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
