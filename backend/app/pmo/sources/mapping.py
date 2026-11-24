"""Column mapping: proposals, remembered mappings, and turning a file row into canonical fields.

``parse_amount`` / ``parse_date`` read the text formats ERP exports use. ``propose`` matches a
file's headers to a profile's aliases (a remembered mapping wins). ``resolve_mapping`` is what an
importer calls first: it returns the remembered mapping when it still fits the file, otherwise a
``MappingProposal`` and the importer ends with ``ImportOutcome("needs_mapping", ...)``. Once the
tenant confirms (``PUT /pmo/imports/{id}/mapping``) the mapping is saved per tenant and profile,
and the next file with the same headers needs no question.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Final, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.pmo.models import PmoMapping
from app.pmo.report import ReportBuilder
from app.pmo.sources.profiles import CREDIT_DOC_TYPES, RECORD_FIELDS, Profile
from app.pmo.sources.tabular import CellValue, TabularFile, normalize_header

if TYPE_CHECKING:
    from app.pmo.runner import ImportContext

SAMPLE_ROWS: Final = 5

_ARABIC_DIGITS: Final = {ord("٠") + i: str(i) for i in range(10)} | {
    ord("۰") + i: str(i) for i in range(10)
}
_ARABIC_DECIMAL: Final = "٫"
_ARABIC_THOUSANDS: Final = "٬"
_MINUS: Final = {ord("−"): "-", ord("–"): "-", ord("‏"): None, ord("‎"): None}
_SPACES: Final = {ord(c): None for c in "     "}
_EXCEL_EPOCH: Final = date(1899, 12, 30)  # serial 1 is 1900-01-01 once the 1900 leap bug is paid
MIN_TEXT_SERIAL: Final = 20_000  # 1954; below it a number in text is no date
_MAX_SERIAL: Final = 2_958_465  # 9999-12-31


def _digits(text: str) -> str:
    return text.translate(_ARABIC_DIGITS)


def parse_amount(raw: CellValue, decimal: Literal[".", ","]) -> Decimal | None:
    """Read an amount. Blank is ``None``; anything that is not a number raises ``ValueError``.

    Accepts a thousands separator (a group of exactly three digits), ``(1,234.50)``, a leading
    or trailing minus, and Arabic-Indic digits and separators. A comma that is not a thousands
    group is refused rather than dropped, so ``1234,5`` is never read as 12345.
    """
    if raw is None:
        return None
    if isinstance(raw, Decimal):
        if not raw.is_finite():
            raise ValueError("amount is not a number")
        return raw
    if isinstance(raw, datetime | date):
        raise ValueError("a date is not an amount")
    text = _digits(raw).translate(_MINUS).translate(_SPACES)
    if not text:
        return None
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1]
    if text.endswith("-"):
        if negative or text.startswith("-"):
            raise ValueError("amount has two signs")
        negative, text = True, text[:-1]
    elif text.startswith("-"):
        if negative:
            raise ValueError("amount has two signs")
        negative, text = True, text[1:]
    elif text.startswith("+"):
        text = text[1:]
    thousands = "," if decimal == "." else "."
    # Arabic and apostrophe separators mean the same whichever decimal sign the profile uses.
    text = text.replace(_ARABIC_THOUSANDS, "\x00").replace("'", "\x00")
    text = text.replace(_ARABIC_DECIMAL, "\x01")
    text = text.replace("\x00", thousands).replace("\x01", decimal)
    t, d = re.escape(thousands), re.escape(decimal)
    if not re.fullmatch(rf"(\d{{1,3}}({t}\d{{3}})+|\d+)({d}\d+)?|{d}\d+", text):
        raise ValueError("amount is not a number")
    value = Decimal(text.replace(thousands, "").replace(decimal, "."))
    return -value if negative else value


def _from_serial(serial: Decimal) -> date:
    if not (Decimal(1) <= serial < _MAX_SERIAL + 1):
        raise ValueError("date serial out of range")
    return _EXCEL_EPOCH + timedelta(days=int(serial))


def parse_date(raw: CellValue, formats: list[str]) -> date | None:
    """Read a date: a date cell, an Excel serial (1900 system), or text in one of ``formats``.

    Blank is ``None``; anything else raises ``ValueError``. A time of day is dropped.
    """
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    if isinstance(raw, Decimal):
        return _from_serial(raw)
    text = _digits(raw).strip()
    if not text:
        return None
    candidates = [text]
    head = re.split(r"[ T]", text, maxsplit=1)[0]
    if head != text:
        candidates.append(head)
    for candidate in candidates:
        for fmt in formats:
            try:
                return datetime.strptime(candidate, fmt).date()
            except ValueError:
                continue
    if re.fullmatch(r"\d{1,7}(\.\d+)?", text):  # an Excel serial exported as text
        serial = Decimal(text)
        if serial >= MIN_TEXT_SERIAL:  # a bare year such as 2027 is not a date
            return _from_serial(serial)
    raise ValueError("date is not in a known format")


@dataclass
class SavedMapping:
    """A mapping a tenant confirmed: canonical field -> file header (``None``: not in the file),
    and the tenant's own enum value maps (field -> file value -> canonical value)."""

    profile_key: str
    mapping: dict[str, str | None]
    value_maps: dict[str, dict[str, str]]


@dataclass
class MappingProposal:
    profile_key: str
    headers: list[str]
    mapping: dict[str, str | None]
    missing_required: list[str]
    sample_rows: list[dict[str, str]]


def cell_text(value: object) -> str:
    """A cell as plain text; ``""`` for blank. Whole numbers lose their trailing ``.0``."""
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return format(value.normalize() if value == value.to_integral_value() else value, "f")
    if isinstance(value, datetime):
        return (
            value.date().isoformat() if value.time() == datetime.min.time() else value.isoformat()
        )
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()


def _escaped(part: str) -> str:
    return part.replace("\\", "\\\\").replace("|", "\\|")


def missing_required(profile: Profile, mapping: dict[str, str | None]) -> list[str]:
    return [n for n, s in profile.mappable().items() if s.required and mapping.get(n) is None]


def propose(
    profile: Profile,
    headers: list[str],
    saved: SavedMapping | None,
    sample_rows: list[dict[str, CellValue]] | None = None,
) -> MappingProposal:
    """Match ``headers`` to the profile's fields: a remembered header that exists in the file
    wins, otherwise the first alias found; a field with neither stays unmapped."""
    actual: dict[str, str] = {}
    for header in headers:
        actual.setdefault(normalize_header(header), header)
    mapping: dict[str, str | None] = {}
    for name, spec in profile.mappable().items():
        chosen: str | None = None
        remembered = saved.mapping.get(name, ...) if saved else ...
        if remembered is None:  # the tenant said this column is not in their file
            mapping[name] = None
            continue
        if remembered is not ... and normalize_header(remembered) in actual:
            chosen = actual[normalize_header(remembered)]
        else:
            for alias in spec.header:
                if normalize_header(alias) in actual:
                    chosen = actual[normalize_header(alias)]
                    break
        mapping[name] = chosen
    samples = [
        {header: cell_text(row.get(header)) for header in headers}
        for row in (sample_rows or [])[:SAMPLE_ROWS]
    ]
    return MappingProposal(
        profile_key=profile.key,
        headers=list(headers),
        mapping=mapping,
        missing_required=missing_required(profile, mapping),
        sample_rows=samples,
    )


def merged_value_maps(profile: Profile, saved: SavedMapping | None) -> dict[str, dict[str, str]]:
    """The profile's value maps with the tenant's on top. Each map answers to the written key and
    to its normalised form (case, spacing), and a canonical value maps to itself."""
    merged: dict[str, dict[str, str]] = {}
    for name, own in profile.value_maps.items():
        combined = dict(own)
        if saved:
            combined.update(saved.value_maps.get(name, {}))
        lookup = dict(combined)
        for target in combined.values():
            lookup.setdefault(normalize_header(target), target)
        for source, target in combined.items():
            lookup[normalize_header(source)] = target
        merged[name] = lookup
    return merged


def map_row(
    profile: Profile,
    mapping: dict[str, str | None],
    value_maps: dict[str, dict[str, str]],
    row: Mapping[str, CellValue],
    report: ReportBuilder,
    row_number: int,
) -> dict[str, Any] | None:
    """One file row as canonical fields, or ``None`` after ``report.skip`` (a required value is
    missing, a date or amount cannot be read, a key line has no identity, or a document type is
    unmapped). An unknown enum value is counted unmapped and becomes ``other``."""
    values: dict[str, Any] = {}
    for name, spec in profile.mappable().items():
        header = mapping.get(name)
        raw = row.get(header) if header is not None else None
        kind = profile.field_type(name)
        try:
            if kind == "amount":
                value: Any = parse_amount(raw, profile.decimal)
            elif kind == "date":
                value = parse_date(raw, profile.date_formats)
            else:
                value = cell_text(raw) or None
        except ValueError:
            report.skip(row_number, "bad_amount" if kind == "amount" else "bad_date", name)
            return None
        if kind == "enum" and value is not None:
            known = value_maps.get(name, {})
            mapped = known.get(value) or known.get(normalize_header(value))
            if mapped is None:
                report.unmapped(name, value, row_number)
                if spec.on_unknown == "skip":
                    report.skip(row_number, "unmapped_doc_type", name)
                    return None
                mapped = "other"
            value = mapped
        if value is None and spec.required:
            report.skip(row_number, "missing_required", name)
            return None
        values[name] = value

    for name, spec in profile.fields.items():
        if spec.parts is None:
            continue
        joined = spec.join.join(t for p in spec.parts if (t := cell_text(values.get(p))))
        if not joined and spec.required:
            report.skip(row_number, "missing_required", name)
            return None
        values[name] = joined or None

    identity = profile.line_identity
    if identity is not None and identity.mode in ("key", "key_or_period"):
        # Every slot keeps its position and "|" inside a part is escaped, so two different
        # lines never share an id. Key parts are required, so none is blank in key mode.
        key = "|".join(_escaped(cell_text(values.get(p))) for p in identity.parts)
        if identity.mode == "key" and not key.replace("|", ""):
            report.skip(row_number, "no_line_id")
            return None
        values["line_id"] = key or None

    if values.get("doc_type") in CREDIT_DOC_TYPES:
        # A credit memo is exported with a positive total and its sign implied by the document
        # type; stored as -abs() it reverses its invoice whichever way the export signs it.
        for name in ("amount_project", "amount_txn"):
            if values.get(name) is not None:
                values[name] = -abs(values[name])

    canonical = RECORD_FIELDS[profile.record]
    return {name: value for name, value in values.items() if name in canonical}


async def resolve_mapping(
    session: AsyncSession, ictx: "ImportContext", profile: Profile, tab: TabularFile
) -> SavedMapping | MappingProposal:
    """The remembered mapping when every header it names is in the file and nothing required is
    missing; otherwise a proposal for the tenant to confirm."""
    row = (
        await session.execute(
            select(PmoMapping).where(
                PmoMapping.tenant_id == ictx.tenant_id, PmoMapping.profile_key == profile.key
            )
        )
    ).scalar_one_or_none()
    saved = (
        SavedMapping(
            profile.key, dict(row.mapping), {k: dict(v) for k, v in row.value_maps.items()}
        )
        if row is not None
        else None
    )
    proposal = propose(profile, tab.headers, saved, tab.sample_rows(SAMPLE_ROWS))
    if saved is not None and not proposal.missing_required:
        present = {normalize_header(h) for h in tab.headers}
        if all(h is None or normalize_header(h) in present for h in saved.mapping.values()):
            return SavedMapping(profile.key, proposal.mapping, saved.value_maps)
    return proposal
