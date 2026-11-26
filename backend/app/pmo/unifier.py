"""Unifier business-process records: the loader and the Unifier importer.

One export holds the records of one business process (``options.bp_type``, for example "Change
Order"; ``options.bp_category`` says whether Bina treats it as a change order, a variation, an
RFI or ``other``). A record is keyed by its business-process type and its normalised number (NFKC,
upper case, trimmed), so the same number in two processes is two records. The Aconex mail number
a record names is normalised like a mail number, so the two match.

The export loads in one tenant transaction, which also ends the import (``done`` and the report),
so a crash after the commit cannot fail a good import. The transaction proves it is still the
job's current run just before it commits (``runner.commit_point``): a stale run rolls back. A new
record is imported; a known one whose stored fields differ is updated, otherwise unchanged. A
retry counts by ``first_import_id`` / ``last_import_id`` as the first run would have: a record
this import created is imported, one it last changed is updated.

The file is read on the event-loop thread: ``csv.field_size_limit`` is process-wide and
``open_tabular`` raises it only around each read, which is safe only while no other thread reads
a CSV file at the same time.
"""

import re
import unicodedata
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Final

from sqlalchemy import insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import tenant_session
from app.pmo.mail import normalize_number
from app.pmo.models import UnifierRecord
from app.pmo.report import ReportBuilder
from app.pmo.runner import (
    IMPORTERS,
    ImportContext,
    ImportOutcome,
    ImportRefused,
    commit_point,
)
from app.pmo.schedule import lock_pmo_project
from app.pmo.sources.mapping import (
    MappingProposal,
    SavedMapping,
    map_row,
    merged_value_maps,
    open_import_table,
    resolve_mapping,
    settle_date_formats,
)
from app.pmo.sources.profiles import Profile, get_profile
from app.pmo.sources.tabular import CellValue, Row

DEFAULT_PROFILE: Final = "unifier_bp"
BATCH: Final = 2000  # rows per query and per heartbeat
MAX_BP_TYPE: Final = 100
CATEGORIES: Final = ("change_order", "variation", "rfi", "other")
AMOUNT_STEP: Final = Decimal("0.0001")  # numeric(20, 4)
AMOUNT_LIMIT: Final = Decimal(10) ** 16  # what numeric(20, 4) can hold

# The stored fields a changed row can change; (bp_type, record_number) is the key.
_FIELDS: Final = (
    "category",
    "title",
    "status_raw",
    "created_on",
    "due_on",
    "amount",
    "approved_amount",
    "currency",
    "cost_code",
    "references",
    "aconex_mail_ref",
)


def _split(value: str | None) -> list[str]:
    """The record numbers of a references cell: separated by ``;``, ``,`` or a new line."""
    return [part.strip() for part in re.split(r"[;,\n]", value or "") if part.strip()]


def _amount(value: Decimal | None) -> Decimal | None:
    """The amount at the four decimals the column keeps, so a re-import compares equal; raises
    ``ValueError`` for one the column cannot hold. Rounded first, so a value that rounds up
    past the limit is caught too."""
    if value is None:
        return None
    try:
        rounded = value.quantize(AMOUNT_STEP, rounding=ROUND_HALF_UP)
    except InvalidOperation:  # more digits than the decimal context holds
        raise ValueError("amount too large") from None
    if abs(rounded) >= AMOUNT_LIMIT:
        raise ValueError("amount too large")
    return rounded


def _prepare(
    profile: Profile,
    saved: SavedMapping,
    maps: dict[str, dict[str, str]],
    raw: Mapping[str, CellValue],
    number: int,
    category: str,
    ictx: ImportContext,
) -> dict[str, Any] | None:
    """One export row as the stored fields, or ``None`` after the report counted the skip."""
    report = ictx.report
    values = map_row(profile, saved.mapping, maps, raw, report, number, saved.date_formats)
    if values is None:
        return None
    try:
        amount = _amount(values.get("amount"))
        approved = _amount(values.get("approved_amount"))
    except ValueError:
        report.skip(number, "bad_amount", "amount")
        return None
    currency = values.get("currency")
    mail_ref = values.get("aconex_mail_ref")
    return {
        "record_number": normalize_number(values["record_number"]),
        "category": category,
        "title": values.get("title"),
        "status_raw": values.get("status"),
        "created_on": values.get("created_on"),
        "due_on": values.get("due_on"),
        "amount": amount,
        "approved_amount": approved,
        "currency": unicodedata.normalize("NFKC", currency).upper() if currency else None,
        "cost_code": values.get("cost_code"),
        "references": _split(values.get("references")),
        "aconex_mail_ref": normalize_number(mail_ref) if mail_ref else None,
    }


async def _creator(session: AsyncSession, ictx: ImportContext) -> str:
    created_by: str = (
        await session.execute(
            text("select created_by from pmo_imports where id = :i"), {"i": ictx.import_id}
        )
    ).scalar_one()
    return created_by


async def _flush(
    session: AsyncSession, ictx: ImportContext, bp_type: str, batch: dict[str, dict[str, Any]]
) -> None:
    """Insert the new records of ``batch`` (keyed by number) and update the changed ones."""
    columns = [getattr(UnifierRecord, f) for f in _FIELDS]
    found = await session.execute(
        select(
            UnifierRecord.id,
            UnifierRecord.record_number,
            UnifierRecord.first_import_id,
            UnifierRecord.last_import_id,
            *columns,
        ).where(
            UnifierRecord.project_id == ictx.project_id,
            UnifierRecord.bp_type == bp_type,
            UnifierRecord.record_number.in_(list(batch)),
        )
    )
    existing = {row.record_number: row for row in found}
    new: list[dict[str, Any]] = []
    changed: list[dict[str, Any]] = []
    now = datetime.now(UTC)
    for number, fields in batch.items():
        row = existing.get(number)
        if row is None:
            new.append(
                {
                    **fields,
                    "id": uuid.uuid4(),
                    "tenant_id": ictx.tenant_id,
                    "project_id": ictx.project_id,
                    "bp_type": bp_type,
                    "first_import_id": ictx.import_id,
                    "last_import_id": ictx.import_id,
                }
            )
            continue
        # A retry finds this import's own rows: they count as they did the first time (created
        # here: imported; last changed here: updated).
        differs = any(getattr(row, name) != fields[name] for name in _FIELDS)
        if differs:
            update_fields = {k: v for k, v in fields.items() if k != "record_number"}
            changed.append(
                {"id": row.id, **update_fields, "last_import_id": ictx.import_id, "updated_at": now}
            )
        if row.first_import_id == ictx.import_id:
            ictx.report.imported()
        elif differs or row.last_import_id == ictx.import_id:
            ictx.report.updated()
        else:
            ictx.report.unchanged()
    if new:
        await session.execute(insert(UnifierRecord), new)
        ictx.report.imported(len(new))
    if changed:
        await session.execute(update(UnifierRecord), changed)


async def load_records(
    session: AsyncSession,
    ictx: ImportContext,
    rows: Iterator[Row],
    profile: Profile,
    saved: SavedMapping,
    *,
    bp_type: str,
    category: str,
    end_import: bool = True,
) -> None:
    """Load the export rows (``(row number, cells)`` as the tabular reader yields them) in the
    caller's transaction. A new number is imported, a known number with any changed field
    updated and one without unchanged; a repeat of a number inside the file is skipped as
    ``duplicate_in_file``. With ``end_import`` the import ends in this transaction."""
    report = ictx.report
    await lock_pmo_project(session, ictx.tenant_id, ictx.project_id, await _creator(session, ictx))
    maps = merged_value_maps(profile, saved)
    seen: set[str] = set()
    batch: dict[str, dict[str, Any]] = {}
    for count, (number, raw) in enumerate(rows, start=1):
        if count % BATCH == 0:  # rows read, so a file of skipped rows heartbeats too
            await ictx.heartbeat()
        fields = _prepare(profile, saved, maps, raw, number, category, ictx)
        if fields is None:
            continue
        key = fields["record_number"]
        if key in seen:
            report.skip(number, "duplicate_in_file", key)
            continue
        seen.add(key)
        batch[key] = fields
        if len(batch) >= BATCH:
            await _flush(session, ictx, bp_type, batch)
            batch = {}
    if batch:
        await _flush(session, ictx, bp_type, batch)
    await commit_point(session, ictx, done=end_import)


class UnifierImporter:
    """Read the export of one business process and load it."""

    async def run(self, ictx: ImportContext) -> ImportOutcome:
        profile = get_profile(ictx.profile_key or DEFAULT_PROFILE)
        if profile is None or profile.system != "unifier" or profile.record != "unifier_record":
            raise ImportRefused("profile_wrong_system")
        bp_type = str(ictx.options.get("bp_type") or "").strip()
        category = str(ictx.options.get("bp_category") or "other")
        if not 1 <= len(bp_type) <= MAX_BP_TYPE or category not in CATEGORIES:
            raise ImportRefused("internal_error")  # the upload refuses these; never stored
        register = ictx.files["primary"]
        with open_import_table(ictx, register, profile, ictx.report) as tab:
            for warning in tab.warnings:
                ictx.report.warn(warning)
            async with tenant_session(ictx.tenant_id) as session:
                resolved = await resolve_mapping(session, ictx, profile, tab)
            if isinstance(resolved, MappingProposal):
                return ImportOutcome("needs_mapping", mapping_proposal=asdict(resolved))
            with open_import_table(ictx, register, profile, ReportBuilder()) as again:
                await settle_date_formats(ictx, profile, resolved, again.rows)
            async with tenant_session(ictx.tenant_id) as session:
                await load_records(
                    session, ictx, tab.rows, profile, resolved, bp_type=bp_type, category=category
                )
        return ImportOutcome("done")


IMPORTERS["unifier"] = UnifierImporter()
