"""The escrow import: units, buyers' payments and the bank statement, through the PMO pipeline.

Three profiles (``escrow_units``, ``escrow_payments``, ``escrow_statement``) read a CSV or XLSX
file with the PMO import machinery (``get_profile``, ``open_import_table``, ``resolve_mapping``,
``settle_date_formats``), so the column mapping, the date handling and the report are the ones
the ERP import has.

No buyer personal data is kept. Only the fields of the profile are read from a row, so a column
such as "Buyer Name" or "National ID" is never copied anywhere. The column mapping the tenant is
asked to confirm shows sample values of the mapped columns only. Once the file is loaded (or
refused) the stored source file is deleted from object storage; its hash stays in
``pmo_import_files``, so uploading the same file again is still recognised.

Units are upserted by ``unit_ref``. Payments and statement lines are keyed by ``line_key``, a
hash of their values (and of how many times the same values came before in the file), so loading
a file again adds nothing. ``import_id`` is the import that first loaded a payment or a statement
line; every import whose file holds the line is linked to it (``escrow_payment_imports``,
``escrow_statement_line_imports``), so undoing one import (``app.escrow.ledger.undo_import``)
removes only the lines no other import holds. A unit the file holds unchanged becomes the
import's (``import_id``). A statement line of money in keeps no description: it names the payer.
A payment of a unit that is not in the unit list is not stored: the report counts it as
``unknown_unit``. The whole load is one tenant transaction that also ends the import.
"""

import hashlib
import json
import logging
import uuid
from collections.abc import Mapping
from dataclasses import asdict
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Final

from sqlalchemy import Uuid, func, literal, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import tenant_session
from app.escrow.errors import EscrowError
from app.escrow.models import (
    EscrowPayment,
    EscrowPaymentImport,
    EscrowStatementLine,
    EscrowStatementLineImport,
    EscrowUnit,
)
from app.escrow.setup import employer_project, get_account, lock_account
from app.pmo.models import PmoImportFile
from app.pmo.report import ReportBuilder
from app.pmo.runner import (
    IMPORTERS,
    ImportAbandoned,
    ImportContext,
    ImportOutcome,
    ImportRefused,
    commit_point,
)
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
from app.pmo.sources.tabular import Row

logger = logging.getLogger(__name__)

BATCH: Final = 2000
MONEY_STEP: Final = Decimal("0.0001")  # numeric(20, 4)
MONEY_LIMIT: Final = Decimal(10) ** 16
AREA_STEP: Final = Decimal("0.01")  # numeric(12, 2)
AREA_LIMIT: Final = Decimal(10) ** 10


def _quantized(value: Decimal, step: Decimal, limit: Decimal) -> Decimal:
    """``value`` at the decimals the column keeps; ``ValueError`` when the column cannot hold it."""
    try:
        rounded = value.quantize(step, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        raise ValueError("number too large") from None
    if abs(rounded) >= limit:
        raise ValueError("number too large")
    return rounded


def _money(value: Decimal | None) -> Decimal | None:
    return None if value is None else _quantized(value, MONEY_STEP, MONEY_LIMIT)


def _text(value: Any) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def _line_key(parts: list[Any], seen: dict[str, int]) -> str:
    """The key of a payment or statement line: a hash of its values and of how many identical
    lines came before it in the file, so two equal lines of one file stay two lines."""
    digest = hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()
    count = seen.get(digest, 0)
    seen[digest] = count + 1
    return hashlib.sha256(f"{digest}#{count}".encode()).hexdigest()


# --- one row of each kind: the values to store, or None after a skip in the report -------------


def _unit_values(
    values: Mapping[str, Any], row: int, report: ReportBuilder
) -> dict[str, Any] | None:
    unit_ref = _text(values.get("unit_ref"))
    if unit_ref is None:
        report.skip(row, "missing_required", "unit_ref")
        return None
    try:
        price = _money(values.get("price"))
    except ValueError:
        report.skip(row, "bad_amount", "price")
        return None
    raw_area = values.get("area_sqm")
    try:
        area = None if raw_area is None else _quantized(raw_area, AREA_STEP, AREA_LIMIT)
    except ValueError:
        report.skip(row, "bad_amount", "area_sqm")
        return None
    if price is None or price < 0 or (area is not None and area < 0):
        report.skip(row, "bad_amount", "price" if price is None or price < 0 else "area_sqm")
        return None
    status = values.get("status") or "available"
    if status == "other":  # the value is in no map: map_row counted it unmapped
        report.skip(row, "unmapped_value", "status")
        return None
    return {
        "unit_ref": unit_ref,
        "wbs_code": _text(values.get("wbs_code")),
        "unit_type": _text(values.get("unit_type")),
        "area_sqm": area,
        "price": price,
        "status": status,
        "sale_date": values.get("sale_date"),
        "buyer_ref": _text(values.get("buyer_ref")),
    }


def _payment_values(
    values: Mapping[str, Any], row: int, report: ReportBuilder, known: set[str]
) -> dict[str, Any] | None:
    unit_ref = _text(values.get("unit_ref"))
    if unit_ref is None:
        report.skip(row, "missing_required", "unit_ref")
        return None
    try:
        amount = _money(values.get("amount"))
    except ValueError:
        amount = None
    if amount is None:
        report.skip(row, "bad_amount", "amount")
        return None
    kind = values.get("kind")
    if kind == "other":
        report.skip(row, "unmapped_value", "kind")
        return None
    if kind is None:
        kind = "refund" if amount < 0 else "instalment"
    if kind == "refund":
        amount = -abs(amount)  # a refund is always money going back
    elif amount < 0:
        report.skip(row, "bad_amount", "amount")
        return None
    if unit_ref not in known:
        report.skip(row, "unknown_unit", None)
        return None
    return {
        "unit_ref": unit_ref,
        "paid_on": values["paid_on"],
        "amount": amount,
        "kind": kind,
        "reference": _text(values.get("reference")),
    }


def _statement_values(
    values: Mapping[str, Any], row: int, report: ReportBuilder
) -> dict[str, Any] | None:
    try:
        amount = _money(values.get("amount"))
        money_in = _money(values.get("amount_in"))
        money_out = _money(values.get("amount_out"))
        balance = _money(values.get("balance"))
    except ValueError:
        report.skip(row, "bad_amount", "amount")
        return None
    if amount is None:
        if money_in is None and money_out is None:
            report.skip(row, "missing_required", "amount")
            return None
        amount = abs(money_in or Decimal(0)) - abs(money_out or Decimal(0))
    return {
        "posted_on": values["posted_on"],
        # money in: the description names the payer (a buyer), so it is never kept (ruling R25)
        "description": "" if amount > 0 else _text(values.get("description")) or "",
        "amount": amount,
        "balance": balance,
    }


# --- the load ------------------------------------------------------------------------------


_UNIT_COLUMNS: Final = (
    "wbs_code",
    "unit_type",
    "area_sqm",
    "price",
    "status",
    "sale_date",
    "buyer_ref",
)


async def _load_units(
    session: AsyncSession,
    ictx: ImportContext,
    account_id: uuid.UUID,
    rows: list[Row],
    profile: Profile,
    saved: SavedMapping,
) -> None:
    report = ictx.report
    value_maps = merged_value_maps(profile, saved)
    existing = {
        u.unit_ref: tuple(getattr(u, c) for c in _UNIT_COLUMNS)
        for u in (
            await session.execute(select(EscrowUnit).where(EscrowUnit.account_id == account_id))
        ).scalars()
    }
    seen: set[str] = set()
    batch: list[dict[str, Any]] = []
    held: list[str] = []  # units this file holds unchanged: they become this import's
    for number, raw in rows:
        values = map_row(
            profile, saved.mapping, value_maps, raw, report, number, saved.date_formats
        )
        unit = _unit_values(values, number, report) if values is not None else None
        if unit is None:
            continue
        if unit["unit_ref"] in seen:
            report.skip(number, "duplicate_in_file", None)
            continue
        seen.add(unit["unit_ref"])
        before = existing.get(unit["unit_ref"])
        after = tuple(unit[c] for c in _UNIT_COLUMNS)
        if before == after:
            report.unchanged()
            held.append(unit["unit_ref"])
            if len(held) >= BATCH:
                await _hold(session, EscrowUnit, EscrowUnit.unit_ref, account_id, ictx, held)
                held = []
            continue
        report.updated() if before is not None else report.imported()
        batch.append(unit)
        if len(batch) >= BATCH:
            await _write_units(session, ictx, account_id, batch)
            batch = []
    if batch:
        await _write_units(session, ictx, account_id, batch)
    if held:
        await _hold(session, EscrowUnit, EscrowUnit.unit_ref, account_id, ictx, held)


async def _hold(
    session: AsyncSession,
    table: type[EscrowUnit],
    column: Any,
    account_id: uuid.UUID,
    ictx: ImportContext,
    values: list[str],
) -> None:
    """Units this file holds unchanged become this import's (``import_id``), so undoing an
    earlier import never removes a unit a later file still holds. Their values stay as they are.
    """
    await session.execute(
        update(table)
        .where(table.account_id == account_id, column.in_(values))
        .values(import_id=ictx.import_id)
    )


async def _write_units(
    session: AsyncSession, ictx: ImportContext, account_id: uuid.UUID, batch: list[dict[str, Any]]
) -> None:
    await ictx.heartbeat()
    insert = pg_insert(EscrowUnit).values(
        [
            {
                **row,
                "tenant_id": ictx.tenant_id,
                "account_id": account_id,
                "import_id": ictx.import_id,
                "created_import_id": ictx.import_id,
            }
            for row in batch
        ]
    )
    await session.execute(
        insert.on_conflict_do_update(
            index_elements=["account_id", "unit_ref"],
            set_={
                **{c: insert.excluded[c] for c in _UNIT_COLUMNS},
                "import_id": insert.excluded.import_id,
                "updated_at": func.now(),
            },
        )
    )


async def _load_lines(
    session: AsyncSession,
    ictx: ImportContext,
    account_id: uuid.UUID,
    rows: list[Row],
    profile: Profile,
    saved: SavedMapping,
) -> None:
    """Payments or statement lines: new ``line_key`` values are added, known ones are left."""
    report = ictx.report
    payments = profile.record == "offplan_payment"
    table: type[EscrowPayment] | type[EscrowStatementLine] = (
        EscrowPayment if payments else EscrowStatementLine
    )
    value_maps = merged_value_maps(profile, saved)
    known: set[str] = set()
    if payments:
        known = set(
            (
                await session.execute(
                    select(EscrowUnit.unit_ref).where(EscrowUnit.account_id == account_id)
                )
            ).scalars()
        )
    keys = set(
        (
            await session.execute(select(table.line_key).where(table.account_id == account_id))
        ).scalars()
    )
    seen: dict[str, int] = {}
    batch: list[dict[str, Any]] = []
    held: list[str] = []  # lines this file holds: this import is linked to each of them
    for number, raw in rows:
        values = map_row(
            profile, saved.mapping, value_maps, raw, report, number, saved.date_formats
        )
        if values is None:
            continue
        line = (
            _payment_values(values, number, report, known)
            if payments
            else _statement_values(values, number, report)
        )
        if line is None:
            continue
        identity = (
            [line["unit_ref"], line["paid_on"].isoformat(), str(line["amount"]), line["kind"]]
            + [line["reference"] or ""]
            if payments
            else [
                line["posted_on"].isoformat(),
                line["description"],
                str(line["amount"]),
                str(line["balance"]),
            ]
        )
        key = _line_key(identity, seen)
        if key in keys:
            report.unchanged()
        else:
            keys.add(key)
            report.imported()
            batch.append(
                {**line, "line_key": key}
                if payments
                else {**line, "line_key": key, "line_no": number}
            )
            if len(batch) >= BATCH:
                await _write_lines(session, ictx, account_id, table, batch)
                batch = []
        held.append(key)
        if len(held) >= BATCH:
            if batch:
                await _write_lines(session, ictx, account_id, table, batch)
                batch = []
            await _link(session, table, account_id, ictx, held)
            held = []
    if batch:
        await _write_lines(session, ictx, account_id, table, batch)
    if held:
        await _link(session, table, account_id, ictx, held)


async def _link(
    session: AsyncSession,
    table: type[EscrowPayment] | type[EscrowStatementLine],
    account_id: uuid.UUID,
    ictx: ImportContext,
    line_keys: list[str],
) -> None:
    """Link this import to the lines its file holds, whether it loaded them or an earlier import
    did, so undoing either keeps a line the other still holds."""
    link = EscrowPaymentImport if table is EscrowPayment else EscrowStatementLineImport
    row_column = "payment_id" if table is EscrowPayment else "line_id"
    await session.execute(
        pg_insert(link)
        .from_select(
            ["tenant_id", row_column, "import_id"],
            select(table.tenant_id, table.id, literal(ictx.import_id, Uuid)).where(
                table.account_id == account_id, table.line_key.in_(line_keys)
            ),
        )
        .on_conflict_do_nothing()
    )


async def _write_lines(
    session: AsyncSession,
    ictx: ImportContext,
    account_id: uuid.UUID,
    table: type[EscrowPayment] | type[EscrowStatementLine],
    batch: list[dict[str, Any]],
) -> None:
    await ictx.heartbeat()
    await session.execute(
        pg_insert(table)
        .values(
            [
                {
                    **row,
                    "tenant_id": ictx.tenant_id,
                    "account_id": account_id,
                    "import_id": ictx.import_id,
                }
                for row in batch
            ]
        )
        .on_conflict_do_nothing(index_elements=["account_id", "line_key"])
    )


async def _delete_source_files(ictx: ImportContext) -> None:
    """Remove the import's uploaded file(s) from object storage. Their rows (and hashes) stay."""
    async with tenant_session(ictx.tenant_id) as session:
        keys = list(
            (
                await session.execute(
                    select(PmoImportFile.storage_key).where(
                        PmoImportFile.import_id == ictx.import_id
                    )
                )
            ).scalars()
        )
    for key in keys:
        try:
            await ictx.store.delete(key)
        except Exception as exc:  # the data is loaded; say so loudly, never fail the import over it
            logger.error(
                "Escrow import %s: could not delete its source file (%s)",
                ictx.import_id,
                type(exc).__name__,
            )


def _proposal_without_other_columns(proposal: MappingProposal) -> dict[str, Any]:
    """The mapping to confirm, with sample values of the mapped columns only: another column
    of the file (a buyer's name, an ID number), and the bank statement's description (a payer's
    name), is never copied into the import's row."""
    body = asdict(proposal)
    # the statement's description column names payers (ruling R25): no sample of it either
    mapped = {
        header for field, header in proposal.mapping.items() if header and field != "description"
    }
    body["sample_rows"] = [
        {header: value for header, value in sample.items() if header in mapped}
        for sample in proposal.sample_rows
    ]
    return body


class EscrowImporter:
    """Load a units, payments or bank statement file into the project's escrow account."""

    async def run(self, ictx: ImportContext) -> ImportOutcome:
        try:
            return await self._run(ictx)
        except ImportRefused:
            await _delete_source_files(ictx)  # refused for good: the file is not kept
            raise
        except ImportAbandoned:
            raise  # another run owns the import and still needs the file
        except Exception as exc:
            # An escrow import is never retried from the stored file, so the file (buyer data)
            # goes now and the import ends failed.
            # Only the class: a database error's text quotes the row values (buyer data).
            logger.error("Escrow import %s failed (%s)", ictx.import_id, type(exc).__name__)
            await _delete_source_files(ictx)
            raise ImportRefused("internal_error") from None

    async def _run(self, ictx: ImportContext) -> ImportOutcome:
        profile = get_profile(ictx.profile_key or "")
        if profile is None or profile.system != "escrow":
            raise ImportRefused("profile_wrong_system")
        async with tenant_session(ictx.tenant_id) as session:
            try:
                await employer_project(session, ictx.project_id)
            except EscrowError:
                raise ImportRefused("escrow_not_set_up") from None
            account = await get_account(session, ictx.project_id)
            if account is None:
                raise ImportRefused("escrow_not_set_up")
            account_id = account.id
        path = ictx.files["primary"]
        with open_import_table(ictx, path, profile, ictx.report) as tab:
            for warning in tab.warnings:
                ictx.report.warn(warning)
            async with tenant_session(ictx.tenant_id) as session:
                resolved = await resolve_mapping(session, ictx, profile, tab)
            if isinstance(resolved, MappingProposal):
                # The file stays until the mapping is confirmed and the import runs again.
                return ImportOutcome(
                    "needs_mapping", mapping_proposal=_proposal_without_other_columns(resolved)
                )
            with open_import_table(ictx, path, profile, ReportBuilder()) as again:
                await settle_date_formats(ictx, profile, resolved, again.rows)
            rows: list[Row] = []
            for count, item in enumerate(tab.rows, start=1):
                rows.append(item)
                if count % BATCH == 0:
                    await ictx.heartbeat()
            async with tenant_session(ictx.tenant_id) as session:
                await lock_account(session, account_id)
                if profile.record == "offplan_unit":
                    await _load_units(session, ictx, account_id, rows, profile, resolved)
                else:
                    await _load_lines(session, ictx, account_id, rows, profile, resolved)
                await commit_point(session, ictx, done=True, propose=False)
        await _delete_source_files(ictx)
        return ImportOutcome("done")


IMPORTERS["escrow"] = EscrowImporter()
