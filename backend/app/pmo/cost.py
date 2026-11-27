"""ERP cost: the importer, its three load modes, and the cost queries Plan 05 builds on.

An ERP export is one of three things, by its profile:

- **Snapshot** (budgets, commitments): one dated ``cost_snapshots`` row with its lines. A later
  export makes a new snapshot and never edits an old one; the current snapshot is the newest
  ``(as_of, created_at)`` per project, ERP system and kind.
- **Key** (lines with an ERP line id): rows are staged in a temporary table and compared with the
  current lines in SQL, never as an in-memory key set. A repeat of a key inside the file is
  skipped (``duplicate_in_file``, the first row wins); a key whose current line has the same
  ``row_hash`` is ``unchanged``; one with another hash supersedes the old line (kept, with
  ``superseded_by`` naming its successor) and counts ``updated``; a new key is ``imported``. So
  an overlapping export never counts a line twice.
- **Period** (SAP Business One, or ``generic_lines`` without a line id): the file is every line
  of a period. A current set of the same project and system that lies wholly inside the
  period, and whose kinds are all among the file's, is replaced and its lines superseded; any
  other set it meets with a kind in common (partly outside, or holding a kind the file does
  not) refuses the import (``period_overlaps``). Keyed and period sets of a kind never both
  stay current: the second way refuses ``mode_conflict``.

Every row is checked the same way first: a row of another ERP project is skipped, an amount is
rounded to the four decimals the column keeps before it is checked against what the column can
hold, and a line with no project amount, or a project currency other than the project's, is
stored with a flag for the report. The totals judge the currency again when they are asked for,
against the project currency then, so a corrected currency setting puts the right lines back.
B1 credit memos arrive from ``map_row`` with their amounts already negative
(``supplier_credit`` / ``customer_credit``); here they become invoice lines and are never
negated again.

The whole import is one tenant transaction which also ends the import (``runner.commit_point``),
so a failure leaves nothing and the retry counts as a clean run would. The file is read on the
event-loop thread (``csv.field_size_limit`` is process-wide, see ``unifier``).
"""

import hashlib
import json
import unicodedata
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Final, Literal, get_args
from zoneinfo import ZoneInfo

from pydantic import BaseModel
from sqlalchemy import func, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import tenant_session
from app.pmo.models import (
    CostElement,
    CostLine,
    CostLineKind,
    CostLineSet,
    CostSnapshot,
    CostSnapshotLine,
    PmoProject,
    SnapshotKind,
)
from app.pmo.reasons import ImportErrorCode
from app.pmo.report import FlagCode, ReportBuilder
from app.pmo.runner import IMPORTERS, ImportContext, ImportOutcome, ImportRefused, commit_point
from app.pmo.schedule import lock_pmo_project
from app.pmo.sources.mapping import (
    MappingProposal,
    SavedMapping,
    cell_text,
    map_row,
    merged_value_maps,
    open_import_table,
    resolve_mapping,
    settle_date_formats,
)
from app.pmo.sources.profiles import LINE_RECORDS, SNAPSHOT_RECORDS, Profile, get_profile
from app.pmo.sources.tabular import CellValue, Row
from app.tenants import settings as tenant_settings

BATCH: Final = 2000  # rows per insert and per heartbeat
AMOUNT_STEP: Final = Decimal("0.0001")  # numeric(20, 4)
AMOUNT_LIMIT: Final = Decimal(10) ** 16  # what numeric(20, 4) can hold
LINE_KINDS: Final[tuple[CostLineKind, ...]] = get_args(CostLineKind)
SNAPSHOT_KINDS: Final[tuple[SnapshotKind, ...]] = get_args(SnapshotKind)
# A credit memo reverses an invoice: it is an invoice line with a negative amount.
_KIND_OF_DOC_TYPE: Final[dict[str, CostLineKind]] = {
    "supplier_credit": "supplier_invoice",
    "customer_credit": "customer_invoice",
}
# A B1 export names its project in this helper column (its elements are project/phase).
_PROJECT_HELPER: Final = "project_code"

Mode = Literal["snapshot", "key", "period"]
Problem = Literal[
    "pmo_settings_incomplete", "profile_wrong_system", "period_required", "invalid_option"
]


@dataclass(frozen=True)
class ErpSettings:
    currency: str | None
    erp_system: str | None
    erp_project_ref: str | None


async def erp_settings(session: AsyncSession, project_id: uuid.UUID) -> ErpSettings:
    row = (
        await session.execute(
            select(PmoProject.currency, PmoProject.erp_system, PmoProject.erp_project_ref).where(
                PmoProject.project_id == project_id
            )
        )
    ).one_or_none()
    return ErpSettings(*row) if row is not None else ErpSettings(None, None, None)


def import_problem(
    profile: Profile | None,
    settings: ErpSettings,
    *,
    record_kind: str | None,
    period_start: date | None,
    period_end: date | None,
) -> Problem | None:
    """Why an ERP import of this profile cannot run for the project, or ``None``. The upload
    asks first, and the importer again under the project lock (settings can change between)."""
    if not settings.currency or not settings.erp_system:
        return "pmo_settings_incomplete"
    if profile is None:
        return "invalid_option"
    if profile.record not in LINE_RECORDS | SNAPSHOT_RECORDS or profile.system not in (
        settings.erp_system,
        "any",
    ):
        return "profile_wrong_system"
    if profile.record == "any_line" and record_kind not in LINE_KINDS:
        return "invalid_option"
    if profile.record == "any_snapshot" and record_kind not in SNAPSHOT_KINDS:
        return "invalid_option"
    mode = profile.line_identity.mode if profile.line_identity else "snapshot"
    given = period_start is not None or period_end is not None
    if mode == "period" or (mode == "key_or_period" and given):
        if period_start is None or period_end is None or period_start > period_end:
            return "period_required"
    return None


def _norm(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip().casefold()


def _currency(value: str | None) -> str | None:
    return unicodedata.normalize("NFKC", value).strip().upper() or None if value else None


def _amount(value: Decimal | None) -> Decimal | None:
    """The amount at the four decimals the column keeps (rounded first, so a value that rounds
    up past the limit is caught too); ``ValueError`` for one the column cannot hold."""
    if value is None:
        return None
    try:
        rounded = value.quantize(AMOUNT_STEP, rounding=ROUND_HALF_UP)
    except InvalidOperation:  # more digits than the decimal context holds
        raise ValueError("amount too large") from None
    if abs(rounded) >= AMOUNT_LIMIT:
        raise ValueError("amount too large")
    return rounded


def _hash(line: Mapping[str, Any]) -> str:
    """The sha256 of a line's normalised values: equal lines hash equal on every export."""
    values = [
        line["kind"],
        line["code"],
        line.get("erp_line_id"),
        line["posting_date"].isoformat(),
        line.get("document_ref"),
        line.get("description"),
        line.get("party"),
        str(line["amount_project"]) if line.get("amount_project") is not None else None,
        line.get("project_currency"),
        str(line["amount_txn"]) if line.get("amount_txn") is not None else None,
        line.get("txn_currency"),
    ]
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


@dataclass
class _Load:
    """One import's load: what every row is checked against, and where its rows go."""

    ictx: ImportContext
    profile: Profile
    saved: SavedMapping
    settings: ErpSettings
    mode: Mode
    kind: str | None  # the record's kind; None for B1 mixed lines (each row has its own)
    period: tuple[date, date] | None
    value_maps: dict[str, dict[str, str]] = field(default_factory=dict)
    target_id: uuid.UUID | None = None  # the snapshot (once it has a line) or the line set
    as_of: date | None = None  # the snapshot's date
    elements: dict[str, tuple[uuid.UUID, str | None]] = field(default_factory=dict)

    @property
    def erp_system(self) -> str:
        assert self.settings.erp_system is not None
        return self.settings.erp_system


def _row_project(load: _Load, values: Mapping[str, Any], raw: Mapping[str, CellValue]) -> str:
    project = values.get("erp_project")
    if project is None and _PROJECT_HELPER in load.profile.fields:
        header = load.saved.mapping.get(_PROJECT_HELPER)
        project = cell_text(raw.get(header)) if header is not None else None
    return str(project or "")


def _prepare(
    load: _Load, raw: Mapping[str, CellValue], number: int, ref: str | None
) -> dict[str, Any] | None:
    """One export row as a line to store, or ``None`` after the report counted the skip."""
    report = load.ictx.report
    values = map_row(
        load.profile,
        load.saved.mapping,
        load.value_maps,
        raw,
        report,
        number,
        load.saved.date_formats,
    )
    if values is None:
        return None
    if ref is not None:
        project = _row_project(load, values, raw)
        if not project:  # the file names projects, but not this row's: it cannot be placed
            report.skip(number, "missing_required", "erp_project")
            return None
        if _norm(project) != ref:
            report.skip(number, "other_project", project)
            return None
    amounts: dict[str, Decimal | None] = {}
    for name in ("amount_project", "amount_txn"):
        try:
            amounts[name] = _amount(values.get(name))
        except ValueError:
            report.skip(number, "bad_amount", name)
            return None
    kind = load.kind
    if kind is None:  # mixed lines: the document type says (credits are invoices, negative)
        doc_type = str(values["doc_type"])
        kind = _KIND_OF_DOC_TYPE.get(doc_type, doc_type)
    line: dict[str, Any] = {
        "row_no": number,
        "kind": kind,
        "code": str(values["cost_element"]),
        "name": values.get("cost_element_name"),
        "description": values.get("description"),
        "party": values.get("party"),
        "project_currency": _currency(values.get("project_currency")),
        "txn_currency": _currency(values.get("txn_currency")),
        **amounts,
    }
    if load.mode == "snapshot":
        line["erp_ref"] = values.get("erp_ref")
        line["budget_version"] = values.get("budget_version")
    else:
        posting = values["posting_date"]
        if load.period is not None and not load.period[0] <= posting <= load.period[1]:
            report.skip(number, "outside_period", posting.isoformat())
            return None
        line["posting_date"] = posting
        line["document_ref"] = values.get("document_ref")
        line["erp_line_id"] = values.get("line_id") if load.mode == "key" else None
        if load.mode == "key" and not line["erp_line_id"]:
            report.skip(number, "no_line_id")
            return None
        line["row_hash"] = _hash(line)
    flag: FlagCode | None = None
    if line["amount_project"] is None:
        flag = "no_project_amount"
    elif line["project_currency"] and line["project_currency"] != load.settings.currency:
        flag = "currency_mismatch"
    line["flag"] = flag
    return line


async def _element_ids(session: AsyncSession, load: _Load, batch: list[dict[str, Any]]) -> None:
    """Upsert the batch's cost elements by code (a given name is set) and cache their ids."""
    wanted: dict[str, str | None] = {}
    for line in batch:
        code, name = line["code"], line["name"]
        cached = load.elements.get(code)
        if cached is None or (name is not None and name != cached[1]) or code in wanted:
            wanted[code] = name if name is not None else wanted.get(code)
    if wanted:
        stmt = pg_insert(CostElement).values(
            [
                {
                    "tenant_id": load.ictx.tenant_id,
                    "project_id": load.ictx.project_id,
                    "erp_system": load.erp_system,
                    "code": code,
                    "name": name,
                }
                for code, name in wanted.items()
            ]
        )
        upsert = stmt.on_conflict_do_update(
            index_elements=[
                CostElement.tenant_id,
                CostElement.project_id,
                CostElement.erp_system,
                CostElement.code,
            ],
            set_={"name": func.coalesce(stmt.excluded.name, CostElement.name)},
        ).returning(CostElement.id, CostElement.code, CostElement.name)
        for row in await session.execute(upsert):
            load.elements[row.code] = (row.id, row.name)
    for line in batch:
        line["cost_element_id"] = load.elements[line["code"]][0]


_STAGE_COLUMNS: Final = (
    "row_no",
    "kind",
    "erp_line_id",
    "row_hash",
    "cost_element_id",
    "posting_date",
    "document_ref",
    "description",
    "party",
    "amount_project",
    "project_currency",
    "amount_txn",
    "txn_currency",
    "flag",
)
_LINE_VALUES: Final = _STAGE_COLUMNS[1:]
_SNAPSHOT_VALUES: Final = (
    "cost_element_id",
    "erp_ref",
    "budget_version",
    "description",
    "party",
    "amount_project",
    "project_currency",
    "amount_txn",
    "txn_currency",
    "flag",
)


async def _create_stage(session: AsyncSession) -> None:
    await session.execute(
        text(
            "create temporary table pmo_stage_lines ("
            " row_no integer not null, kind text not null, erp_line_id text not null,"
            " row_hash text not null, cost_element_id uuid not null, posting_date date not null,"
            " document_ref text, description text, party text, amount_project numeric(20, 4),"
            " project_currency text, amount_txn numeric(20, 4), txn_currency text, flag text,"
            " id uuid not null default gen_random_uuid(), dup boolean not null default false,"
            " outcome text, old_id uuid"
            ") on commit drop"
        )
    )
    await session.execute(text("create index on pmo_stage_lines (kind, erp_line_id, row_no)"))


async def write_batch(session: AsyncSession, load: _Load, batch: list[dict[str, Any]]) -> None:
    """Write one batch of prepared rows: snapshot lines, period lines, or staged keyed lines."""
    await _element_ids(session, load, batch)
    ictx = load.ictx
    if load.mode == "key":
        await session.execute(
            text(
                f"insert into pmo_stage_lines ({', '.join(_STAGE_COLUMNS)}) "
                f"values ({', '.join(':' + c for c in _STAGE_COLUMNS)})"
            ),
            [{c: line[c] for c in _STAGE_COLUMNS} for line in batch],
        )
        return
    if load.mode == "snapshot":
        if load.target_id is None:
            await _create_snapshot(session, load)
        await session.execute(
            insert(CostSnapshotLine),
            [
                {
                    "tenant_id": ictx.tenant_id,
                    "project_id": ictx.project_id,
                    "snapshot_id": load.target_id,
                }
                | {c: line[c] for c in _SNAPSHOT_VALUES}
                for line in batch
            ],
        )
    else:
        await session.execute(
            insert(CostLine),
            [
                {
                    "tenant_id": ictx.tenant_id,
                    "project_id": ictx.project_id,
                    "set_id": load.target_id,
                    "erp_system": load.erp_system,
                }
                | {c: line[c] for c in _LINE_VALUES}
                for line in batch
            ],
        )
    ictx.report.imported(len(batch))
    for line in batch:
        if line["flag"] is not None:
            ictx.report.flag(line["flag"])


async def _begin_snapshot(session: AsyncSession, load: _Load) -> None:
    """Settle the snapshot's date. The snapshot row comes with its first line, so an export
    whose rows were all skipped never becomes the current snapshot."""
    as_of = load.ictx.options.get("as_of_date")
    if as_of:
        load.as_of = date.fromisoformat(str(as_of))
    else:  # today where the tenant is
        zone = (await tenant_settings.current(session, load.ictx.tenant_id))[0]
        load.as_of = datetime.now(ZoneInfo(zone)).date()


async def _create_snapshot(session: AsyncSession, load: _Load) -> None:
    load.target_id = (
        await session.execute(
            insert(CostSnapshot)
            .values(
                tenant_id=load.ictx.tenant_id,
                project_id=load.ictx.project_id,
                import_id=load.ictx.import_id,
                erp_system=load.erp_system,
                kind=load.kind,
                as_of=load.as_of,
            )
            .returning(CostSnapshot.id)
        )
    ).scalar_one()


def _kinds(load: _Load) -> list[str]:
    return [load.kind] if load.kind is not None else list(LINE_KINDS)


async def _begin_set(session: AsyncSession, load: _Load) -> None:
    """Insert the import's line set. A current set of the other mode with a kind in common
    refuses the import (``mode_conflict``). A period then checks the current period sets it
    meets: one lying wholly inside it whose kinds are all among its own is replaced; any other
    (partly outside, or holding a kind this file does not) refuses ``period_overlaps``."""
    ictx = load.ictx
    kinds = _kinds(load)
    other_mode = await session.execute(
        select(CostLineSet.id)
        .where(
            CostLineSet.project_id == ictx.project_id,
            CostLineSet.erp_system == load.erp_system,
            CostLineSet.mode == ("key" if load.period is not None else "period"),
            CostLineSet.replaced_at.is_(None),
            CostLineSet.kinds.overlap(kinds),
        )
        .limit(1)
    )
    if other_mode.first() is not None:  # keyed and period lines of one kind would add up twice
        raise ImportRefused("mode_conflict")
    contained: list[uuid.UUID] = []
    if load.period is not None:
        start, end = load.period
        met = await session.execute(
            select(
                CostLineSet.id,
                CostLineSet.period_start,
                CostLineSet.period_end,
                CostLineSet.kinds,
            )
            .where(
                CostLineSet.project_id == ictx.project_id,
                CostLineSet.erp_system == load.erp_system,
                CostLineSet.mode == "period",
                CostLineSet.replaced_at.is_(None),
                CostLineSet.kinds.overlap(kinds),
                CostLineSet.period_start <= end,
                CostLineSet.period_end >= start,
            )
            .order_by(CostLineSet.period_start, CostLineSet.period_end)
        )
        conflicts: list[list[str]] = []
        for row in met:
            assert row.period_start is not None and row.period_end is not None
            inside = start <= row.period_start and row.period_end <= end
            if inside and set(row.kinds) <= set(kinds):  # this file holds all it held
                contained.append(row.id)
            else:
                conflicts.append([row.period_start.isoformat(), row.period_end.isoformat()])
        if conflicts:
            raise ImportRefused("period_overlaps", {"conflicts": conflicts})
    load.target_id = (
        await session.execute(
            insert(CostLineSet)
            .values(
                tenant_id=ictx.tenant_id,
                project_id=ictx.project_id,
                import_id=ictx.import_id,
                erp_system=load.erp_system,
                mode="period" if load.period is not None else "key",
                kinds=kinds,
                period_start=load.period[0] if load.period else None,
                period_end=load.period[1] if load.period else None,
            )
            .returning(CostLineSet.id)
        )
    ).scalar_one()
    if contained:
        await session.execute(
            update(CostLineSet)
            .where(CostLineSet.id.in_(contained))
            .values(replaced_by_set_id=load.target_id, replaced_at=func.now())
        )
        await session.execute(
            update(CostLine)
            .where(CostLine.set_id.in_(contained), CostLine.superseded_at.is_(None))
            .values(superseded_at=func.now())
        )
    if load.mode == "key":
        await _create_stage(session)


async def _finish_keys(session: AsyncSession, load: _Load) -> None:
    """Compare the staged rows with the current lines, in SQL, and write the outcome."""
    report = load.ictx.report
    await session.execute(text("analyze pmo_stage_lines"))  # autovacuum never sees temp tables
    params = {
        "t": load.ictx.tenant_id,
        "p": load.ictx.project_id,
        "e": load.erp_system,
        "s": load.target_id,
    }
    await session.execute(
        text(
            "with ranked as (select row_no, row_number() over "
            "(partition by kind, erp_line_id order by row_no) as n from pmo_stage_lines) "
            "update pmo_stage_lines s set dup = true from ranked r "
            "where r.row_no = s.row_no and r.n > 1"
        )
    )
    repeats = await session.stream(
        text("select row_no, erp_line_id from pmo_stage_lines where dup order by row_no")
    )
    async for row in repeats:
        report.skip(row.row_no, "duplicate_in_file", row.erp_line_id)
    await session.execute(
        text(
            "update pmo_stage_lines s set old_id = l.id, outcome = case "
            "when l.row_hash = s.row_hash then 'unchanged' else 'updated' end "
            "from cost_lines l where not s.dup and l.project_id = :p and l.erp_system = :e "
            "and l.kind = s.kind and l.erp_line_id = s.erp_line_id and l.superseded_at is null"
        ),
        params,
    )
    await session.execute(
        text("update pmo_stage_lines set outcome = 'imported' where not dup and outcome is null")
    )
    await session.execute(
        text(
            "update cost_lines l set superseded_at = now(), superseded_by = s.id "
            "from pmo_stage_lines s where s.outcome = 'updated' and l.id = s.old_id"
        )
    )
    values = ", ".join(_LINE_VALUES)
    await session.execute(
        text(
            f"insert into cost_lines (id, tenant_id, project_id, set_id, erp_system, {values}) "
            f"select id, :t, :p, :s, :e, {values} from pmo_stage_lines "
            "where outcome in ('imported', 'updated')"
        ),
        params,
    )
    outcomes = await session.execute(
        text("select outcome, count(*) as n from pmo_stage_lines where not dup group by outcome")
    )
    for row in outcomes:
        getattr(report, row.outcome)(int(row.n))
    flags = await session.execute(
        text(
            "select flag, count(*) as n from pmo_stage_lines "
            "where outcome in ('imported', 'updated') and flag is not null group by flag"
        )
    )
    for row in flags:
        report.flag(row.flag, int(row.n))


async def load_cost(
    session: AsyncSession,
    ictx: ImportContext,
    rows: Iterator[Row],
    profile: Profile,
    saved: SavedMapping,
) -> None:
    """Load the export rows in the caller's transaction and end the import there."""
    creator: str = (
        await session.execute(
            text("select created_by from pmo_imports where id = :i"), {"i": ictx.import_id}
        )
    ).scalar_one()
    await lock_pmo_project(session, ictx.tenant_id, ictx.project_id, creator)
    settings = await erp_settings(session, ictx.project_id)
    options = ictx.options
    start = date.fromisoformat(options["period_start"]) if options.get("period_start") else None
    end = date.fromisoformat(options["period_end"]) if options.get("period_end") else None
    record_kind = options.get("record_kind")
    problem = import_problem(
        profile, settings, record_kind=record_kind, period_start=start, period_end=end
    )
    if problem is not None:  # the settings changed after the upload
        code: ImportErrorCode = problem if problem != "invalid_option" else "internal_error"
        raise ImportRefused(code)
    identity = profile.line_identity
    mode: Mode
    if identity is None or identity.mode == "snapshot":
        mode = "snapshot"
    elif identity.mode == "key" or (
        identity.mode == "key_or_period"
        and all(saved.mapping.get(part) is not None for part in identity.parts)
    ):
        mode = "key"
        if identity.mode == "key_or_period" and (start is not None or end is not None):
            ictx.report.warn("period_ignored")  # lines with ids replace by id, not by period
    else:
        mode = "period"
    if mode == "period" and (start is None or end is None):
        raise ImportRefused("period_required")
    kind: str | None = (
        None
        if profile.record == "mixed_lines"
        else record_kind
        if profile.record in ("any_line", "any_snapshot")
        else profile.record
    )
    load = _Load(
        ictx=ictx,
        profile=profile,
        saved=saved,
        settings=settings,
        mode=mode,
        kind=kind,
        period=(start, end) if mode == "period" and start and end else None,
        value_maps=merged_value_maps(profile, saved),
    )
    ref = _norm(settings.erp_project_ref) if settings.erp_project_ref else None
    if not any(saved.mapping.get(name) for name in ("erp_project", _PROJECT_HELPER)):
        ref = None  # the file names no project: nothing to filter on
    if ref is None:
        ictx.report.warn("no_erp_project_filter")
    if mode == "snapshot":
        await _begin_snapshot(session, load)
    else:
        await _begin_set(session, load)
    batch: list[dict[str, Any]] = []
    for count, (number, raw) in enumerate(rows, start=1):
        if count % BATCH == 0:  # rows read, so a file of other projects' rows heartbeats too
            await ictx.heartbeat()
        line = _prepare(load, raw, number, ref)
        if line is None:
            continue
        batch.append(line)
        if len(batch) >= BATCH:
            await write_batch(session, load, batch)
            batch = []
    if batch:
        await write_batch(session, load, batch)
    if mode == "key":
        await _finish_keys(session, load)
    elif load.target_id is None:  # every row was skipped: the current snapshot stays current
        ictx.report.warn("empty_snapshot")
    else:
        flags = ictx.report.to_json()["flags"]
        await session.execute(
            update(CostSnapshot)
            .where(CostSnapshot.id == load.target_id)
            .values(
                line_count=ictx.report.to_json()["counts"]["imported"],
                left_out_count=sum(flags.values()),
            )
        )
    await commit_point(session, ictx, done=True)


class ErpImporter:
    """Read an ERP export with its profile and load it as a snapshot, keyed lines or a period."""

    async def run(self, ictx: ImportContext) -> ImportOutcome:
        profile = get_profile(ictx.profile_key or "")
        options = ictx.options
        async with tenant_session(ictx.tenant_id) as session:
            settings = await erp_settings(session, ictx.project_id)
        problem = import_problem(
            profile,
            settings,
            record_kind=options.get("record_kind"),
            period_start=date.fromisoformat(options["period_start"])
            if options.get("period_start")
            else None,
            period_end=date.fromisoformat(options["period_end"])
            if options.get("period_end")
            else None,
        )
        if problem is not None:
            raise ImportRefused(problem if problem != "invalid_option" else "internal_error")
        assert profile is not None
        path = ictx.files["primary"]
        with open_import_table(ictx, path, profile, ictx.report) as tab:
            for warning in tab.warnings:
                ictx.report.warn(warning)
            async with tenant_session(ictx.tenant_id) as session:
                resolved = await resolve_mapping(session, ictx, profile, tab)
            if isinstance(resolved, MappingProposal):
                return ImportOutcome("needs_mapping", mapping_proposal=asdict(resolved))
            with open_import_table(ictx, path, profile, ReportBuilder()) as again:
                await settle_date_formats(ictx, profile, resolved, again.rows)
            async with tenant_session(ictx.tenant_id) as session:
                await load_cost(session, ictx, tab.rows, profile, resolved)
        return ImportOutcome("done")


IMPORTERS["erp"] = ErpImporter()


# --- the cost queries (Plan 05 builds on them) -------------------------------------------


class ElementTotals(BaseModel):
    """An element's totals from current, unflagged project-currency amounts only."""

    cost_element_id: uuid.UUID
    code: str
    name: str | None
    budget: Decimal
    committed: Decimal
    actual: Decimal
    supplier_invoiced: Decimal
    billed: Decimal
    received: Decimal


_TOTAL_OF_KIND: Final = {
    "budget": "budget",
    "commitment": "committed",
    "actual_cost": "actual",
    "supplier_invoice": "supplier_invoiced",
    "customer_invoice": "billed",
    "receipt": "received",
}
# The current snapshot of each ERP system and kind of the project.
_CURRENT_SNAPSHOTS: Final = (
    "select distinct on (erp_system, kind) id, kind, as_of from cost_snapshots "
    "where project_id = :p order by erp_system, kind, as_of desc, created_at desc, id desc"
)
# The current lines of the project (snapshot and set lines alike) with why each is left out
# of the totals, if it is: no project amount, or a project currency other than the project's
# currency now. The currency is compared when the totals are asked for, not when the line
# came in, so correcting the project currency puts the right lines back (``flag`` keeps what
# the import reported). Snapshot lines have no posting date.
_CURRENT_LINES: Final = (
    f"with snap as ({_CURRENT_SNAPSHOTS}),"
    " cur as (select currency from pmo_projects where project_id = :p),"
    " lines as ("
    " select l.cost_element_id, snap.kind, l.amount_project, l.project_currency,"
    " null::date as posting_date"
    " from cost_snapshot_lines l join snap on snap.id = l.snapshot_id"
    " union all"
    " select cost_element_id, kind, amount_project, project_currency, posting_date"
    " from cost_lines where project_id = :p and superseded_at is null),"
    " judged as ("
    " select lines.cost_element_id, lines.kind, lines.amount_project, lines.posting_date, case"
    " when lines.amount_project is null then 'no_project_amount'"
    " when coalesce(lines.project_currency, cur.currency) is distinct from cur.currency"
    " then 'currency_mismatch' end as left_out"
    " from lines left join cur on true) "
)


async def element_totals(
    session: AsyncSession, project_id: uuid.UUID, *, limit: int | None = None, offset: int = 0
) -> list[ElementTotals]:
    """The project's cost elements with their totals, by code: all of them, or the page of
    ``limit`` from ``offset``.

    The elements and the sums are two plain queries joined here: in one statement the planner
    misjudges the row counts under row-level security and nests 20,000 elements into 20,000
    lines. A page sums only its own elements' lines."""
    elements = (
        await session.execute(
            select(CostElement.id, CostElement.code, CostElement.name)
            .where(CostElement.project_id == project_id)
            .order_by(CostElement.code, CostElement.erp_system, CostElement.id)
            .limit(limit)
            .offset(offset)
        )
    ).all()
    if not elements:
        return []
    only = " and cost_element_id = any(:ids)" if limit is not None else ""
    found = await session.execute(
        text(
            _CURRENT_LINES + "select cost_element_id, kind, sum(amount_project) as amount"
            f" from judged where left_out is null{only} group by cost_element_id, kind"
        ),
        {"p": project_id, "ids": [e.id for e in elements]} if only else {"p": project_id},
    )
    sums: dict[uuid.UUID, dict[str, Decimal]] = {}
    for row in found:
        if row.kind in _TOTAL_OF_KIND and row.amount is not None:
            sums.setdefault(row.cost_element_id, {})[_TOTAL_OF_KIND[row.kind]] = row.amount
    zero = dict.fromkeys(_TOTAL_OF_KIND.values(), Decimal(0))
    return [
        ElementTotals(cost_element_id=e.id, code=e.code, name=e.name, **(zero | sums.get(e.id, {})))
        for e in elements
    ]


async def element_count(session: AsyncSession, project_id: uuid.UUID) -> int:
    found = await session.execute(
        select(func.count()).select_from(CostElement).where(CostElement.project_id == project_id)
    )
    return int(found.scalar_one())


async def project_totals(session: AsyncSession, project_id: uuid.UUID) -> dict[str, Decimal]:
    """The totals row over every element of the project (``ElementTotals`` field -> sum)."""
    found = await session.execute(
        text(
            _CURRENT_LINES + "select kind, sum(amount_project) as amount from judged"
            " where left_out is null group by kind"
        ),
        {"p": project_id},
    )
    totals = dict.fromkeys(_TOTAL_OF_KIND.values(), Decimal(0))
    for row in found:
        if row.kind in _TOTAL_OF_KIND and row.amount is not None:
            totals[_TOTAL_OF_KIND[row.kind]] += row.amount
    return totals


async def left_out_counts(session: AsyncSession, project_id: uuid.UUID) -> dict[str, int]:
    """The current lines left out of the totals, by ``"<kind>.<reason>"`` (the flag codes,
    judged against the project currency now)."""
    found = await session.execute(
        text(
            _CURRENT_LINES + "select kind || '.' || left_out as key, count(*) as n from judged"
            " where left_out is not null group by 1 order by 1"
        ),
        {"p": project_id},
    )
    return {row.key: int(row.n) for row in found}


@dataclass
class ElementAmounts:
    """What earned value reads of one element: ``budget`` is None when no line of the current
    budget snapshot counts (none, or all left out); ``actual`` is up to the given date."""

    budget: Decimal | None
    actual: Decimal


async def element_amounts(
    session: AsyncSession, project_id: uuid.UUID, element_ids: list[uuid.UUID], actuals_to: date
) -> tuple[dict[uuid.UUID, ElementAmounts], dict[str, int]]:
    """The current budget and the current actual cost posted up to ``actuals_to`` of each
    element (counted lines only, as in ``element_totals``), and the lines of these two kinds
    left out, by ``"<kind>.<reason>"`` (as in ``left_out_counts``)."""
    found = await session.execute(
        text(
            _CURRENT_LINES + "select cost_element_id, kind, left_out, count(*) as n,"
            " sum(amount_project) as amount from judged"
            " where cost_element_id = any(:ids) and (kind = 'budget'"
            " or (kind = 'actual_cost' and posting_date <= :d))"
            " group by cost_element_id, kind, left_out"
        ),
        {"p": project_id, "ids": element_ids, "d": actuals_to},
    )
    amounts = {e: ElementAmounts(budget=None, actual=Decimal(0)) for e in element_ids}
    left_out: dict[str, int] = {}
    for row in found:
        if row.left_out is not None:
            key = f"{row.kind}.{row.left_out}"
            left_out[key] = left_out.get(key, 0) + int(row.n)
        elif row.kind == "budget":
            amounts[row.cost_element_id].budget = row.amount
        else:
            amounts[row.cost_element_id].actual = row.amount
    return amounts, dict(sorted(left_out.items()))


async def element_amounts_many(
    session: AsyncSession, wanted: dict[uuid.UUID, tuple[date, list[uuid.UUID]]]
) -> dict[uuid.UUID, tuple[dict[uuid.UUID, ElementAmounts], dict[str, int]]]:
    """``element_amounts`` of several projects in one query: ``wanted`` maps a project to the
    date its actual cost counts up to and its element ids. The same current lines, judged the
    same way, per project."""
    result: dict[uuid.UUID, tuple[dict[uuid.UUID, ElementAmounts], dict[str, int]]] = {
        project: ({e: ElementAmounts(budget=None, actual=Decimal(0)) for e in ids}, {})
        for project, (_, ids) in wanted.items()
    }
    if not wanted:
        return result
    found = await session.execute(
        text(
            "with snap as (select distinct on (project_id, erp_system, kind) id, project_id, kind"
            " from cost_snapshots where project_id = any(:ps)"
            " order by project_id, erp_system, kind, as_of desc, created_at desc, id desc),"
            " cur as (select project_id, currency from pmo_projects where project_id = any(:ps)),"
            " lines as ("
            " select l.project_id, l.cost_element_id, snap.kind, l.amount_project,"
            " l.project_currency, null::date as posting_date"
            " from cost_snapshot_lines l join snap on snap.id = l.snapshot_id"
            " union all"
            " select project_id, cost_element_id, kind, amount_project, project_currency,"
            " posting_date from cost_lines"
            " where project_id = any(:ps) and superseded_at is null),"
            " upto as (select * from unnest(cast(:ps as uuid[]), cast(:ds as date[]))"
            " as u(project_id, actuals_to)),"
            " judged as ("
            " select lines.project_id, lines.cost_element_id, lines.kind, lines.amount_project,"
            " lines.posting_date, case"
            " when lines.amount_project is null then 'no_project_amount'"
            " when coalesce(lines.project_currency, cur.currency) is distinct from cur.currency"
            " then 'currency_mismatch' end as left_out"
            " from lines left join cur on cur.project_id = lines.project_id)"
            " select judged.project_id, cost_element_id, kind, left_out, count(*) as n,"
            " sum(amount_project) as amount from judged"
            " join upto on upto.project_id = judged.project_id"
            " where cost_element_id = any(:ids) and (kind = 'budget'"
            " or (kind = 'actual_cost' and posting_date <= upto.actuals_to))"
            " group by judged.project_id, cost_element_id, kind, left_out"
        ),
        {
            "ps": list(wanted),
            "ds": [day for day, _ in wanted.values()],
            "ids": [e for _, ids in wanted.values() for e in ids],
        },
    )
    for row in found:
        amounts, left_out = result[row.project_id]
        if row.left_out is not None:
            key = f"{row.kind}.{row.left_out}"
            left_out[key] = left_out.get(key, 0) + int(row.n)
        elif row.kind == "budget":
            amounts[row.cost_element_id].budget = row.amount
        else:
            amounts[row.cost_element_id].actual = row.amount
    return {p: (a, dict(sorted(lo.items()))) for p, (a, lo) in result.items()}


async def snapshot_dates(
    session: AsyncSession, project_id: uuid.UUID, erp_system: str | None
) -> dict[SnapshotKind, date | None]:
    """The date of the current snapshot of each kind in the project's ERP system (the newest of
    any system when none is set)."""
    where = [CostSnapshot.project_id == project_id]
    if erp_system is not None:
        where.append(CostSnapshot.erp_system == erp_system)
    found = await session.execute(
        select(CostSnapshot.kind, func.max(CostSnapshot.as_of))
        .where(*where)
        .group_by(CostSnapshot.kind)
    )
    dates: dict[SnapshotKind, date | None] = dict.fromkeys(SNAPSHOT_KINDS)
    for kind, as_of in found:
        dates[kind] = as_of
    return dates


@dataclass
class LinePage:
    items: list[CostLine]
    total: int


async def element_lines(
    session: AsyncSession, cost_element_id: uuid.UUID, kind: CostLineKind, limit: int, offset: int
) -> LinePage:
    """The element's current lines of one kind, newest posting first."""
    where = (
        CostLine.cost_element_id == cost_element_id,
        CostLine.kind == kind,
        CostLine.superseded_at.is_(None),
    )
    total = (
        await session.execute(select(func.count()).select_from(CostLine).where(*where))
    ).scalar_one()
    found = await session.execute(
        select(CostLine)
        .where(*where)
        .order_by(CostLine.posting_date.desc(), CostLine.document_ref, CostLine.id)
        .limit(limit)
        .offset(offset)
    )
    return LinePage(items=list(found.scalars()), total=int(total))


async def snapshot_lines(
    session: AsyncSession, cost_element_id: uuid.UUID, kind: SnapshotKind
) -> tuple[date | None, list[CostSnapshotLine]]:
    """The element's lines in the current snapshot of its system and ``kind``, with its date."""
    element = (
        await session.execute(
            select(CostElement.project_id, CostElement.erp_system).where(
                CostElement.id == cost_element_id
            )
        )
    ).one_or_none()
    if element is None:
        return None, []
    current = (
        await session.execute(
            select(CostSnapshot.id, CostSnapshot.as_of)
            .where(
                CostSnapshot.project_id == element.project_id,
                CostSnapshot.erp_system == element.erp_system,
                CostSnapshot.kind == kind,
            )
            .order_by(
                CostSnapshot.as_of.desc(), CostSnapshot.created_at.desc(), CostSnapshot.id.desc()
            )
            .limit(1)
        )
    ).one_or_none()
    if current is None:
        return None, []
    found = await session.execute(
        select(CostSnapshotLine)
        .where(
            CostSnapshotLine.snapshot_id == current.id,
            CostSnapshotLine.cost_element_id == cost_element_id,
        )
        .order_by(CostSnapshotLine.erp_ref, CostSnapshotLine.id)
    )
    return current.as_of, list(found.scalars())
