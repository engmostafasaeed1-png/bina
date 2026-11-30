"""Read a tender's bill of quantities, and a bidder's priced copy of it, from Excel or CSV.

The file is read with the PMO tabular reader (``app.pmo.sources.tabular``) and its limits: an
XLSX is streamed read-only with formulas not evaluated and zip bombs refused, a CSV has its
encoding and delimiter sniffed. The header row is the one of the first ``HEADER_ROWS`` rows that
names the most known columns, in English or Arabic (``SYNONYMS``).

Below the header:
- rows that are more header (a bilingual second header row, the sub-columns under a merged
  group header) name the columns too, and are skipped and counted;
- a row with a description and no quantity, unit, rate or amount starts a section;
- a row with a rate or an amount but no quantity and no unit is a lump-sum item (``LS``, 1);
- a subtotal or total row (its description starts with one of ``TOTAL_PREFIXES``) is skipped
  and counted in ``skipped``, as is a row with values but no description; blank rows are
  passed over and not counted;
- every other row with a description is an item.

A priced bid is matched to the tender's items by ``ref`` first, then by normalised description
(``normalise``). Priced rows given as text (an AI extraction draft a person confirmed,
``read_priced_rows``) go through the same steps from the row reading on. Nothing is computed
here: rates and amounts are read as the bidder wrote them, and the rules
(``app.tenders.rules``) do the arithmetic.
"""

import io
import re
import tempfile
import unicodedata
import uuid
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel

from app.pmo.runner import ImportRefused
from app.pmo.sources.tabular import CellValue, open_tabular
from app.pmo.uploads import HEAD_BYTES, sniff
from app.tenders.models import BoqItem

HEADER_ROWS: Final = 30

# What an import warns about, as a code (and the row it is on) the screens show in the
# reader's language; ``text`` is the English sentence, kept as a fallback.
WARNING_TEXTS: Final[dict[str, str]] = {
    # From the shared tabular reader (``app.pmo.sources.tabular``): already a code there.
    "decoded_cp1256": "The file was not in UTF-8 and was read as Windows-1256 (Arabic).",
    "no_quantity_column": "The file has no quantity column.",
    "quantity_not_number": "Row {row}: the quantity is not a number.",
    # A market price list's rows (``app.tenders.library``).
    "no_description": "Row {row}: there is no description.",
    "rate_not_number": "Row {row}: the rate is not a number.",
    "rate_negative": "Row {row}: the rate is negative.",
    "currency_not_code": "Row {row}: the currency is not a three-letter code.",
    "date_unreadable": "Row {row}: the date can't be read.",
}


class ImportWarning(BaseModel):
    """One import warning: its ``code``, the file ``row`` it is on (when it is a row's), and
    its English ``text``."""

    code: str
    row: int | None = None
    text: str


def import_warning(code: str, row: int | None = None) -> ImportWarning:
    """The warning ``code`` (on ``row``); an unknown code (a new one from the shared reader)
    keeps the code as its text."""
    template = WARNING_TEXTS.get(code, code)
    return ImportWarning(code=code, row=row, text=template.format(row=row))


# How many rows below the header row may still be header (bilingual or merged headers).
MAX_HEADER_DEPTH: Final = 3
# The columns hold numeric(18, 4): a larger number is not a quantity or a price.
MAX_NUMBER: Final = Decimal(10) ** 14
Field = Literal["ref", "description", "unit", "quantity", "rate", "amount"]
ImportCode = Literal["wrong_file_type", "not_tabular", "no_header", "no_description", "no_rate"]
MESSAGES: Final[dict[ImportCode, str]] = {
    "wrong_file_type": "Upload the BOQ as an Excel workbook (.xlsx) or a CSV file.",
    "not_tabular": "This file can't be read as a table.",
    "no_header": "No header row was found in the first 30 rows (Item, Description, Unit, Qty...).",
    "no_description": "The file has no Description column.",
    "no_rate": "The priced BOQ has no Rate or Amount column.",
}

# Arabic marks folded away before comparing: tashkeel (U+064B-U+0652) and tatweel (U+0640).
_ARABIC_MARKS: Final = re.compile("[\u064b-\u0652\u0640]")
_ARABIC_LETTERS: Final = str.maketrans(
    {
        "\u0623": "\u0627",
        "\u0625": "\u0627",
        "\u0622": "\u0627",
        "\u0649": "\u064a",
        "\u0629": "\u0647",
    }
)
# Arabic-Indic and Eastern Arabic-Indic digits, and the Arabic decimal and thousands marks.
_DIGITS: Final = str.maketrans(
    {
        **{chr(0x0660 + i): str(i) for i in range(10)},
        **{chr(0x06F0 + i): str(i) for i in range(10)},
        "\u066b": ".",
        "\u066c": ",",
    }
)
_NUMBER: Final = re.compile(r"-?\d+(\.\d+)?")


def normalise(value: object) -> str:
    """How descriptions, refs and headers are compared: NFKC, Arabic diacritics and tatweel
    removed, alef forms unified (أإآ → ا), ى as ي and ة as ه, Arabic digits as ASCII, lower case,
    punctuation and symbols as spaces, whitespace collapsed."""
    text = unicodedata.normalize("NFKC", str(value))
    text = _ARABIC_MARKS.sub("", text).translate(_ARABIC_LETTERS).translate(_DIGITS).casefold()
    text = "".join(" " if unicodedata.category(c)[0] in "PS" else c for c in text)
    return " ".join(text.split())


# The column names each field is known by. A header names a field when it is one of these, or
# holds one as whole words (``Unit Rate (SAR)``); the longest match wins (``unit price`` is the
# rate, not the unit).
SYNONYMS: Final[dict[Field, tuple[str, ...]]] = {
    "ref": ("item", "item no", "no", "ref", "ref no", "reference", "رقم", "البند", "رقم البند"),
    "description": (
        "description",
        "description of work",
        "description of works",
        "الوصف",
        "البيان",
    ),
    "unit": ("unit", "uom", "الوحدة"),
    "quantity": ("qty", "quantity", "الكمية"),
    "rate": ("rate", "unit rate", "unit price", "price", "سعر الوحدة", "الفئة", "السعر"),
    "amount": ("amount", "total", "total amount", "total price", "المبلغ", "الإجمالي", "الاجمالي"),
}
_SYNONYMS: Final = {f: tuple(normalise(s) for s in names) for f, names in SYNONYMS.items()}
# What the reader matches exactly to find the header row, punctuated forms included.
_KNOWN_HEADERS: Final = {
    *(name for names in SYNONYMS.values() for name in names),
    *(f"{name}." for name in ("item no", "no", "ref", "qty")),
}

# A description starting with one of these (as whole words) is a subtotal or total row.
TOTAL_PREFIXES: Final = tuple(
    normalise(p)
    for p in (
        "total",
        "subtotal",
        "sub total",
        "grand total",
        "carried",
        "المجموع",
        "مجموع",
        "الإجمالي",
        "إجمالي",
    )
)
# Words that make a total row the grand total wherever it stands.
GRAND_WORDS: Final = tuple(normalise(w) for w in ("grand", "العام", "الكلي"))
# Rows that are never the grand total.
_NOT_GRAND: Final = tuple(
    normalise(p) for p in ("total carried", "carried", "subtotal", "sub total")
)
LUMP_SUM_UNIT: Final = "LS"


class TenderImportError(Exception):
    """The file cannot be imported; ``code`` is an ``ImportCode`` (see ``MESSAGES``)."""

    def __init__(self, code: ImportCode) -> None:
        super().__init__(code)
        self.code: ImportCode = code


@dataclass(frozen=True)
class BoqRow:
    """One BOQ item as read: ``row`` is the file row, ``seq`` its order among the items."""

    row: int
    seq: int
    ref: str | None
    section: str | None
    description: str
    unit: str | None
    quantity: Decimal | None
    rate: Decimal | None = None
    amount: Decimal | None = None
    # A rate cell that is text, not a number ("Included", "N/A"), kept as the bidder wrote it.
    note: str | None = None


@dataclass
class BoqImport:
    items: list[BoqRow] = field(default_factory=list)
    skipped: int = 0
    warnings: list[ImportWarning] = field(default_factory=list)
    header_row: int | None = None

    @property
    def sections(self) -> list[str]:
        return list(dict.fromkeys(i.section for i in self.items if i.section is not None))


@dataclass(frozen=True)
class MatchedRate:
    boq_item_id: uuid.UUID
    row: int
    matched_by: Literal["ref", "description"]
    rate: Decimal | None
    amount: Decimal | None
    note: str | None


@dataclass(frozen=True)
class UnmatchedRow:
    row: int
    ref: str | None
    description: str
    rate: Decimal | None
    amount: Decimal | None
    reason: Literal["no_match", "duplicate"]


@dataclass
class BidImport:
    rates: list[MatchedRate] = field(default_factory=list)
    unmatched_rows: list[UnmatchedRow] = field(default_factory=list)
    stated_total: Decimal | None = None
    skipped: int = 0
    warnings: list[ImportWarning] = field(default_factory=list)


@dataclass(frozen=True)
class _Line:
    """A data row below the header, before it is told apart as item, section or total."""

    row: int
    ref: str | None
    description: str | None
    unit: str | None
    quantity: Decimal | None
    quantity_text: str | None
    rate: Decimal | None
    rate_text: str | None
    amount: Decimal | None


def _contains(header: str, synonym: str) -> bool:
    return f" {synonym} " in f" {header} "


Score = tuple[int, int]  # (exact match, synonym length)


def field_of(text: str) -> tuple[Field, Score] | None:
    """The field a header text names, with how well: an exact synonym before one held as whole
    words, then the longer synonym. ``None`` when it names none."""
    name = normalise(text)
    scored: list[tuple[Score, Field]] = []
    for key, synonyms in _SYNONYMS.items():
        for synonym in synonyms:
            if name == synonym or _contains(name, synonym):
                scored.append(((int(name == synonym), len(synonym)), key))
    if not scored:
        return None
    score, key = max(scored)
    return key, score


def map_columns(columns: Sequence[Sequence[str]]) -> list[Field | None]:
    """The field of each column, from its header texts (the header row's, then those of the
    rows of a multi-row header below it). The lowest header row that names a field wins: a
    sub-column (``سعر الوحدة`` under a merged ``الأسعار``) is more specific than its group. When
    two columns name one field, the better match keeps it, then the leftmost."""
    chosen: list[tuple[Field, Score] | None] = []
    for texts in columns:
        named = [found for text in texts if (found := field_of(text)) is not None]
        chosen.append(named[-1] if named else None)
    best: dict[Field, tuple[Score, int]] = {}
    for position, pick in enumerate(chosen):
        if pick is None:
            continue
        key, score = pick
        if key not in best or score > best[key][0]:
            best[key] = (score, position)
    fields: list[Field | None] = [None] * len(columns)
    for key, (_, position) in best.items():
        fields[position] = key
    return fields


def _is_header_row(row: dict[str, CellValue]) -> bool:
    """A row of a multi-row header: at least two filled cells, every one naming a field."""
    filled = [v for v in row.values() if v is not None]
    return len(filled) >= 2 and all(isinstance(v, str) and field_of(v) is not None for v in filled)


def parse_number(value: CellValue) -> Decimal | None:
    """A cell as a number: Excel numbers as they are; text with thousands separators and Arabic
    digits read; anything else (blank, "Included", a date, a number past ``MAX_NUMBER``) is
    ``None``."""
    if isinstance(value, Decimal):
        return value if abs(value) < MAX_NUMBER else None
    if not isinstance(value, str):
        return None
    text = unicodedata.normalize("NFKC", value).translate(_DIGITS)
    text = "".join(text.split()).replace(",", "")
    if not _NUMBER.fullmatch(text):
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:  # pragma: no cover - the pattern admits only valid decimals
        return None
    return number if abs(number) < MAX_NUMBER else None


def _text(value: CellValue) -> str | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return format(value.normalize(), "f") if value == value.to_integral() else str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    text = " ".join(value.split())
    return text or None


def _is_total(description: str) -> bool:
    name = normalise(description)
    return any(name == p or name.startswith(p + " ") for p in TOTAL_PREFIXES)


def _kind(data: bytes, filename: str) -> Literal["csv", "xlsx"]:
    """The content decides (``app.pmo.uploads.sniff``); the name only picks among text formats.
    A zip is an xlsx when its directory holds the workbook part."""
    found = sniff(data[:HEAD_BYTES], filename)
    if found == "zip":  # the head alone may miss the workbook part
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                found = "xlsx" if "xl/workbook.xml" in archive.NameToInfo else "zip"
        except zipfile.BadZipFile:
            found = None
    if found not in ("csv", "xlsx"):
        raise TenderImportError("wrong_file_type")
    return found


@dataclass
class _Table:
    lines: list[_Line]
    header_row: int
    # Rows of a multi-row header (an English row under the Arabic one, sub-columns under a
    # merged group): skipped, and counted.
    header_rows_skipped: int
    warnings: list[ImportWarning]


def _read_lines(data: bytes, filename: str, *, priced: bool) -> _Table:
    """The data rows of the file, with its header row number and the reader's warnings. A
    ``priced`` file (a bid) must have a rate or an amount column.

    The rows just below the header whose every cell is a known column name are more header (a
    bilingual or merged header): they name the columns too, and a column whose header cell was
    merged away takes its name from them.
    """
    kind = _kind(data, filename)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / f"upload.{kind}"  # openpyxl opens only a file named .xlsx
        path.write_bytes(data)
        try:
            with open_tabular(
                path,
                kind,
                known_headers=_KNOWN_HEADERS,
                header_rows=HEADER_ROWS,
                keep_blank_headers=True,
            ) as table:
                more: list[dict[str, CellValue]] = []
                for _, row in table.rows.peek(MAX_HEADER_DEPTH):
                    if not _is_header_row(row):
                        break
                    more.append(row)
                texts = [
                    [
                        *([] if name in table.blank_headers else [name]),
                        *(value for r in more if isinstance(value := r.get(name), str)),
                    ]
                    for name in table.headers
                ]
                columns: dict[Field, str] = {
                    key: name
                    for name, key in zip(table.headers, map_columns(texts), strict=True)
                    if key is not None
                }
                if "description" not in columns:
                    raise TenderImportError("no_description")
                if priced and "rate" not in columns and "amount" not in columns:
                    raise TenderImportError("no_rate")

                def cell(row: dict[str, CellValue], key: Field) -> CellValue:
                    return row.get(columns[key]) if key in columns else None

                rows = list(table.rows)[len(more) :]
                lines = [
                    _Line(
                        row=number,
                        ref=_text(cell(row, "ref")),
                        description=_text(cell(row, "description")),
                        unit=_text(cell(row, "unit")),
                        quantity=parse_number(cell(row, "quantity")),
                        quantity_text=_text(cell(row, "quantity")),
                        rate=parse_number(cell(row, "rate")),
                        rate_text=_text(cell(row, "rate")),
                        amount=parse_number(cell(row, "amount")),
                    )
                    for number, row in rows
                ]
                warnings = [import_warning(code) for code in table.warnings]
                if "quantity" not in columns:
                    warnings.append(import_warning("no_quantity_column"))
                return _Table(lines, table.header_row, len(more), warnings)
        except ImportRefused as exc:
            code: ImportCode = "no_header" if exc.code == "no_header" else "not_tabular"
            raise TenderImportError(code) from None


def _rows(table: _Table, result: BoqImport | BidImport) -> list[BoqRow]:
    """Items in order, with their sections; totals, header rows and rows with no description
    skipped (and counted).

    A row with a description and no quantity, unit, rate or amount starts a section. A row with
    a rate or an amount but no quantity and no unit is a lump-sum item: unit ``LS``, quantity 1
    (ruling R4).
    """
    result.skipped += table.header_rows_skipped
    items: list[BoqRow] = []
    totals: list[tuple[int, _Line]] = []  # (items read before it, the row)
    section: str | None = None
    for line in table.lines:
        values = (line.ref, line.unit, line.quantity_text, line.rate_text, line.amount)
        if line.description is None:
            if any(v is not None for v in values):
                result.skipped += 1
            continue
        if _is_total(line.description):
            result.skipped += 1
            totals.append((len(items), line))
            continue
        priced = line.rate_text is not None or line.amount is not None
        no_measure = line.quantity_text is None and line.unit is None
        if no_measure and not priced:
            section = line.description
            continue
        if line.quantity_text is not None and line.quantity is None:
            result.warnings.append(import_warning("quantity_not_number", line.row))
        note = line.rate_text if line.rate_text is not None and line.rate is None else None
        items.append(
            BoqRow(
                row=line.row,
                seq=len(items) + 1,
                ref=line.ref,
                section=section,
                description=line.description,
                unit=LUMP_SUM_UNIT if no_measure else line.unit,
                quantity=Decimal(1) if no_measure else line.quantity,
                rate=line.rate,
                amount=line.amount,
                note=note,
            )
        )
    if isinstance(result, BidImport):
        result.stated_total = _stated_total(totals, len(items))
    return items


def _stated_total(totals: list[tuple[int, _Line]], item_count: int) -> Decimal | None:
    """The last grand total row's amount (its rate cell when the amount is empty).

    A total row is the grand total when its text says so (``GRAND_WORDS``), or when it comes
    after the last item and does not repeat the wording of a subtotal above it: an ``المجموع``
    closing every section is a section subtotal, the last one too. "Carried" and "subtotal"
    rows never are.
    """
    subtotal_wording = {
        normalise(line.description or "") for before, line in totals if before < item_count
    }
    stated: Decimal | None = None
    for before, line in totals:
        name = normalise(line.description or "")
        if any(name == p or name.startswith(p + " ") for p in _NOT_GRAND):
            continue
        says_grand = any(_contains(name, word) for word in GRAND_WORDS)
        closes = before == item_count and name not in subtotal_wording
        if not (says_grand or closes):
            continue
        total = line.amount if line.amount is not None else line.rate
        if total is not None:
            stated = total
    return stated


def read_boq(data: bytes, filename: str) -> BoqImport:
    """The tender's BOQ: its items in order with their sections, and what was skipped."""
    table = _read_lines(data, filename, priced=False)
    result = BoqImport(warnings=table.warnings, header_row=table.header_row)
    result.items = _rows(table, result)
    return result


def read_priced_bid(data: bytes, filename: str, items: list[BoqItem]) -> BidImport:
    """A bidder's priced BOQ matched to the tender's ``items``: by ``ref`` when the ref names
    exactly one item, else by normalised description (the same section first when the
    description repeats). A second row for an item already matched, and a row matching no item,
    are listed in ``unmatched_rows``. ``stated_total`` is the last total row's amount."""
    return _priced(_read_lines(data, filename, priced=True), items)


# The keys of a priced row given as text (an AI extraction draft, confirmed by a person).
ROW_KEYS: Final = ("ref", "description", "unit", "qty", "rate", "amount")
PricedRow = Mapping[str, str | None]


def read_priced_rows(rows: Sequence[PricedRow], items: list[BoqItem]) -> BidImport:
    """Priced rows given as text, one dict per row (``ROW_KEYS``), read and matched exactly as
    the rows of a priced spreadsheet are (``read_priced_bid``): the same sections, lump sums,
    totals, number parsing and matching. ``row`` numbers are the rows' positions, from 1."""
    lines = [
        _Line(
            row=number,
            ref=_text(row.get("ref")),
            description=_text(row.get("description")),
            unit=_text(row.get("unit")),
            quantity=parse_number(row.get("qty")),
            quantity_text=_text(row.get("qty")),
            rate=parse_number(row.get("rate")),
            rate_text=_text(row.get("rate")),
            amount=parse_number(row.get("amount")),
        )
        for number, row in enumerate(rows, start=1)
    ]
    return _priced(_Table(lines, header_row=0, header_rows_skipped=0, warnings=[]), items)


def _priced(table: _Table, items: list[BoqItem]) -> BidImport:
    """The table's rows as a priced bid matched to ``items`` (see ``read_priced_bid``)."""
    result = BidImport(warnings=table.warnings)
    rows = _rows(table, result)

    ordered = sorted(items, key=lambda i: i.seq)
    by_ref: dict[str, list[BoqItem]] = {}
    by_description: dict[str, list[BoqItem]] = {}
    for boq_item in ordered:
        if boq_item.ref:
            by_ref.setdefault(normalise(boq_item.ref), []).append(boq_item)
        by_description.setdefault(normalise(boq_item.description), []).append(boq_item)
    matched: set[uuid.UUID] = set()

    for row in rows:
        item: BoqItem | None = None
        how: Literal["ref", "description"] = "ref"
        duplicate = False
        named = by_ref.get(normalise(row.ref), []) if row.ref else []
        if len(named) == 1:
            item = named[0]
            duplicate = item.id in matched
        else:
            how = "description"
            same = by_description.get(normalise(row.description), [])
            free = [i for i in same if i.id not in matched]
            section = normalise(row.section) if row.section else None
            in_section = [i for i in free if i.section and normalise(i.section) == section]
            if in_section or free:
                item = (in_section or free)[0]
            elif same:
                duplicate = True
        if item is None or duplicate:
            result.unmatched_rows.append(
                UnmatchedRow(
                    row=row.row,
                    ref=row.ref,
                    description=row.description,
                    rate=row.rate,
                    amount=row.amount,
                    reason="duplicate" if duplicate else "no_match",
                )
            )
            continue
        matched.add(item.id)
        result.rates.append(
            MatchedRate(
                boq_item_id=item.id,
                row=row.row,
                matched_by=how,
                rate=row.rate,
                amount=row.amount,
                note=row.note,
            )
        )
    return result
