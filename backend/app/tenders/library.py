"""The company rate library as a benchmark for BOQ items (ruling R1).

``benchmark_for`` finds each item's benchmark in three steps, stopping at the first that
finds any candidate:

1. the library item a person confirmed (``boq_items.library_item_id``);
2. an exact code match: ``rate_library_items.code == boq_items.ref``;
3. the same normalised description (``app.tenders.importing.normalise``) and unit.

Among candidates the newest ``as_of`` wins (an undated entry is the oldest), and ``history``
beats ``market`` on a tie. An ``ai_estimate`` is never a benchmark, at any step. When a
currency is given, only library rates in that currency count.

The library is filled in two ways:

- ``read_market_rates`` reads a market price list (Excel or CSV) with the BOQ reader's limits
  (``app.tenders.importing``), headers in English or Arabic (``LIBRARY_SYNONYMS``). A missing
  currency is SAR and a missing date is today. A row with no description, no numeric rate, a
  negative rate, a currency that is not a three-letter code, or a date that can't be read is
  skipped with a warning.
- ``add_history`` writes, on award, one ``history`` entry per priced item of the winning bid
  (spec 5.4), naming its tender and BOQ item. It is idempotent: the unique index on
  ``(tenant_id, boq_item_id)`` for history keeps one entry per awarded item.
"""

import re
import tempfile
import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Final, Literal

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.pmo.runner import ImportRefused
from app.pmo.sources.tabular import CellValue, open_tabular
from app.tenders.importing import (
    HEADER_ROWS,
    ImportWarning,
    TenderImportError,
    _kind,
    _text,
    import_warning,
    normalise,
    parse_number,
)
from app.tenders.models import BidRate, BoqItem, RateLibraryItem, Tender
from app.tenders.rules import Benchmark

__all__ = [
    "BENCHMARK_SOURCES",
    "LIBRARY_MESSAGES",
    "Benchmark",
    "LibraryImportError",
    "MarketImport",
    "MarketRow",
    "add_history",
    "benchmark_for",
    "history_source_ref",
    "read_market_rates",
]

BENCHMARK_SOURCES: Final = ("history", "market")
_SOURCE_RANK: Final = {"history": 1, "market": 0}


def _best(candidates: Sequence[RateLibraryItem]) -> RateLibraryItem | None:
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda c: (
            c.as_of or date.min,
            _SOURCE_RANK.get(c.source, -1),
            c.created_at,
            str(c.id),
        ),
    )


def _benchmark(entry: RateLibraryItem | None) -> Benchmark | None:
    if entry is None:
        return None
    return Benchmark(
        rate=entry.rate, source=entry.source, as_of=entry.as_of, library_item_id=entry.id
    )


def _unit(value: str | None) -> str:
    return normalise(value) if value else ""


async def benchmark_for(
    session: AsyncSession, items: list[BoqItem], *, currency: str | None = None
) -> dict[uuid.UUID, Benchmark | None]:
    """Each item's benchmark (or None), by item id."""
    if not items:
        return {}
    statement = select(RateLibraryItem).where(RateLibraryItem.source.in_(BENCHMARK_SOURCES))
    if currency is not None:
        statement = statement.where(RateLibraryItem.currency == currency)

    confirmed_ids = {i.library_item_id for i in items if i.library_item_id is not None}
    confirmed: dict[uuid.UUID, RateLibraryItem] = {}
    if confirmed_ids:
        rows = await session.execute(statement.where(RateLibraryItem.id.in_(confirmed_ids)))
        confirmed = {entry.id: entry for entry in rows.scalars()}

    refs = {i.ref for i in items if i.ref}
    by_code: dict[str, list[RateLibraryItem]] = {}
    if refs:
        rows = await session.execute(statement.where(RateLibraryItem.code.in_(refs)))
        for entry in rows.scalars():
            if entry.code is not None:
                by_code.setdefault(entry.code, []).append(entry)

    by_description: dict[tuple[str, str], list[RateLibraryItem]] | None = None
    result: dict[uuid.UUID, Benchmark | None] = {}
    for item in items:
        if item.library_item_id is not None and item.library_item_id in confirmed:
            result[item.id] = _benchmark(confirmed[item.library_item_id])
            continue
        if item.ref and item.ref in by_code:
            result[item.id] = _benchmark(_best(by_code[item.ref]))
            continue
        if by_description is None:
            # Loaded once, and only when an item gets this far.
            by_description = {}
            for entry in (await session.execute(statement)).scalars():
                key = (normalise(entry.description), _unit(entry.unit))
                by_description.setdefault(key, []).append(entry)
        key = (normalise(item.description), _unit(item.unit))
        result[item.id] = _benchmark(_best(by_description.get(key, [])))
    return result


# --- market uploads -------------------------------------------------------------------------

LibraryField = Literal["code", "description", "unit", "rate", "currency", "as_of", "region"]
LibraryImportCode = Literal[
    "wrong_file_type", "not_tabular", "no_header", "no_description", "no_rate"
]
LIBRARY_MESSAGES: Final[dict[LibraryImportCode, str]] = {
    "wrong_file_type": "Upload the price list as an Excel workbook (.xlsx) or a CSV file.",
    "not_tabular": "This file can't be read as a table.",
    "no_header": "No header row was found in the first 30 rows (Code, Description, Unit, Rate...).",
    "no_description": "The price list has no Description column.",
    "no_rate": "The price list has no Rate column.",
}
LIBRARY_SYNONYMS: Final[dict[LibraryField, tuple[str, ...]]] = {
    "code": ("code", "item code", "ref", "item", "رمز", "الرمز", "رمز البند"),
    "description": ("description", "item description", "الوصف", "البيان"),
    "unit": ("unit", "uom", "الوحدة"),
    "rate": ("rate", "unit rate", "price", "unit price", "السعر", "سعر الوحدة"),
    "currency": ("currency", "العملة"),
    "as_of": ("as of", "as_of", "date", "price date", "التاريخ"),
    "region": ("region", "المنطقة"),
}
_LIBRARY_SYNONYMS: Final = {
    key: tuple(normalise(s) for s in names) for key, names in LIBRARY_SYNONYMS.items()
}
_LIBRARY_HEADERS: Final = {name for names in LIBRARY_SYNONYMS.values() for name in names}
DEFAULT_CURRENCY: Final = "SAR"
_CURRENCY: Final = re.compile(r"^[A-Z]{3}$")
# What Saudi price lists write for the riyal.
_RIYAL: Final = frozenset(normalise(s) for s in ("ر.س", "ريال", "ريال سعودي", "رس"))
_DATE_FORMATS: Final = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d.%m.%Y")
# Arabic-Indic and Eastern Arabic-Indic digits, for dates written in Arabic.
_DIGITS: Final = str.maketrans(
    {**{chr(0x0660 + i): str(i) for i in range(10)}, **{chr(0x06F0 + i): str(i) for i in range(10)}}
)


class LibraryImportError(Exception):
    """The price list cannot be read; ``code`` is a ``LibraryImportCode``."""

    def __init__(self, code: LibraryImportCode) -> None:
        super().__init__(code)
        self.code: LibraryImportCode = code


@dataclass(frozen=True)
class MarketRow:
    row: int
    code: str | None
    description: str
    unit: str | None
    rate: Decimal
    currency: str
    as_of: date
    region: str | None


@dataclass
class MarketImport:
    rows: list[MarketRow] = field(default_factory=list)
    skipped: int = 0
    warnings: list[ImportWarning] = field(default_factory=list)
    header_row: int | None = None


def _library_field(text: str) -> tuple[LibraryField, tuple[int, int]] | None:
    """The field a header names: an exact synonym before one held as whole words, then the
    longer synonym (as ``importing.field_of``)."""
    name = normalise(text)
    scored: list[tuple[tuple[int, int], LibraryField]] = []
    for key, synonyms in _LIBRARY_SYNONYMS.items():
        for synonym in synonyms:
            if name == synonym or f" {synonym} " in f" {name} ":
                scored.append(((int(name == synonym), len(synonym)), key))
    if not scored:
        return None
    score, key = max(scored)
    return key, score


def _library_columns(headers: Sequence[str]) -> dict[LibraryField, str]:
    """Each field's column; when two columns name one field, the better match, then the
    leftmost."""
    best: dict[LibraryField, tuple[tuple[int, int], int]] = {}
    for position, header in enumerate(headers):
        found = _library_field(header)
        if found is None:
            continue
        key, score = found
        if key not in best or score > best[key][0]:
            best[key] = (score, position)
    return {key: headers[position] for key, (_, position) in best.items()}


def _currency(value: CellValue) -> str | None:
    """The currency as an ISO code, SAR when blank; ``None`` when it isn't one."""
    text = _text(value)
    if text is None or normalise(text) in _RIYAL:
        return DEFAULT_CURRENCY
    code = unicodedata.normalize("NFKC", text).strip().upper()
    return code if _CURRENCY.match(code) else None


def _as_of(value: CellValue, today: date) -> date | None:
    """The price date, today when blank; ``None`` when it can't be read."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _text(value)
    if text is None:
        return today
    text = unicodedata.normalize("NFKC", text).translate(_DIGITS).strip()
    for pattern in _DATE_FORMATS:
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    return None


def _problem(
    description: str | None, rate: Decimal | None, currency: str | None, as_of: date | None
) -> str | None:
    """Why a row is skipped, as a warning code (``importing.WARNING_TEXTS``)."""
    if description is None:
        return "no_description"
    if rate is None:
        return "rate_not_number"
    if rate < 0:
        return "rate_negative"
    if currency is None:
        return "currency_not_code"
    if as_of is None:
        return "date_unreadable"
    return None


def read_market_rates(data: bytes, filename: str, *, today: date) -> MarketImport:
    """The rates of a market price list, with what was skipped and why. ``today`` is the date
    of a row that gives none."""
    try:
        kind = _kind(data, filename)
    except TenderImportError:
        raise LibraryImportError("wrong_file_type") from None
    result = MarketImport()
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / f"upload.{kind}"  # openpyxl opens only a file named .xlsx
        path.write_bytes(data)
        try:
            with open_tabular(
                path, kind, known_headers=_LIBRARY_HEADERS, header_rows=HEADER_ROWS
            ) as table:
                columns = _library_columns(table.headers)
                if "description" not in columns:
                    raise LibraryImportError("no_description")
                if "rate" not in columns:
                    raise LibraryImportError("no_rate")
                result.header_row = table.header_row
                result.warnings.extend(import_warning(code) for code in table.warnings)

                def cell(row: dict[str, CellValue], key: LibraryField) -> CellValue:
                    return row.get(columns[key]) if key in columns else None

                for number, row in table.rows:
                    if all(v is None for v in row.values()):
                        continue
                    description = _text(cell(row, "description"))
                    rate = parse_number(cell(row, "rate"))
                    currency = _currency(cell(row, "currency"))
                    as_of = _as_of(cell(row, "as_of"), today)
                    problem = _problem(description, rate, currency, as_of)
                    if problem is not None:
                        result.skipped += 1
                        result.warnings.append(import_warning(problem, number))
                        continue
                    assert description is not None and rate is not None
                    assert currency is not None and as_of is not None
                    result.rows.append(
                        MarketRow(
                            row=number,
                            code=_text(cell(row, "code")),
                            description=description,
                            unit=_text(cell(row, "unit")),
                            rate=rate,
                            currency=currency,
                            as_of=as_of,
                            region=_text(cell(row, "region")),
                        )
                    )
        except ImportRefused as exc:
            code: LibraryImportCode = "no_header" if exc.code == "no_header" else "not_tabular"
            raise LibraryImportError(code) from None
    return result


# --- history on award -----------------------------------------------------------------------


_HISTORY_BATCH: Final = 1000


def history_source_ref(tender_title: str, project_name: str) -> str:
    return f"{tender_title} · {project_name}"


async def add_history(
    session: AsyncSession,
    tender: Tender,
    bid_id: uuid.UUID,
    *,
    project_name: str,
    as_of: date,
) -> int:
    """Add the winning bid's priced items to the library as ``history``; how many were added.

    Each entry names its tender and BOQ item. An item that already has a history entry is not
    added again (``on conflict do nothing`` on the unique index
    ``rate_library_items_history_item_key``), so a repeated award adds nothing, and two tenders
    with the same title each keep their own entries.
    """
    source_ref = history_source_ref(tender.title, project_name)
    priced = list(
        await session.execute(
            select(BoqItem, BidRate.rate)
            .join(
                BidRate,
                (BidRate.tenant_id == BoqItem.tenant_id) & (BidRate.boq_item_id == BoqItem.id),
            )
            .where(BidRate.bid_id == bid_id, BidRate.rate.is_not(None))
            .order_by(BoqItem.seq)
        )
    )
    added = 0
    # In batches: one statement may bind at most 32767 parameters (11 per row here).
    for start in range(0, len(priced), _HISTORY_BATCH):
        statement = (
            insert(RateLibraryItem)
            .values(
                [
                    {
                        "tenant_id": tender.tenant_id,
                        "code": item.ref,
                        "description": item.description,
                        "unit": item.unit,
                        "rate": rate,
                        "currency": tender.currency,
                        "source": "history",
                        "source_ref": source_ref,
                        "as_of": as_of,
                        "tender_id": tender.id,
                        "boq_item_id": item.id,
                    }
                    for item, rate in priced[start : start + _HISTORY_BATCH]
                ]
            )
            .on_conflict_do_nothing(
                index_elements=["tenant_id", "boq_item_id"],
                index_where=text("source = 'history'"),
            )
            .returning(RateLibraryItem.id)
        )
        added += len((await session.execute(statement)).all())
    return added
