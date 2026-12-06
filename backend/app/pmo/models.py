import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    ForeignKeyConstraint,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.documents.models import Base
from app.projects import models as _projects  # noqa: F401  (the tables the keys point at)

SourceKind = Literal["p6_xer", "p6_xml", "aconex", "unifier", "erp", "escrow"]
FileRole = Literal["primary", "attachments"]
ImportStatus = Literal["queued", "parsing", "needs_mapping", "done", "failed"]
RUNNING: tuple[str, ...] = ("queued", "parsing")  # statuses of an import whose job has not ended


class PmoProject(Base):
    """A project's PMO settings. Tenant-scoped by row-level security (migration 0019)."""

    __tablename__ = "pmo_projects"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
    )

    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    currency: Mapped[str | None] = mapped_column(Text)
    own_organisation: Mapped[str | None] = mapped_column(Text)
    erp_system: Mapped[str | None] = mapped_column(Text)
    erp_project_ref: Mapped[str | None] = mapped_column(Text)
    p6_project_code: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PmoImport(Base):
    """One upload and the report of what became of it."""

    __tablename__ = "pmo_imports"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "project_id", "id"),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    source_kind: Mapped[SourceKind] = mapped_column(Text)
    profile_key: Mapped[str | None] = mapped_column(Text)
    options: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    status: Mapped[ImportStatus] = mapped_column(Text, server_default=text("'queued'"))
    error_code: Mapped[str | None] = mapped_column(Text)
    report: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    mapping_proposal: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    result_ref: Mapped[uuid.UUID | None]
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PmoImportFile(Base):
    """A stored file of an import. Files of a failed import are inactive."""

    __tablename__ = "pmo_import_files"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "import_id"],
            ["pmo_imports.tenant_id", "pmo_imports.project_id", "pmo_imports.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    import_id: Mapped[uuid.UUID]
    role: Mapped[FileRole] = mapped_column(Text)
    filename: Mapped[str] = mapped_column(Text)
    storage_key: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(Text)
    active: Mapped[bool] = mapped_column(server_default=text("true"))


class PmoMapping(Base):
    """The column mapping a tenant confirmed for a profile; later files with the same headers
    use it without asking. Tenant-scoped by row-level security (migration 0020)."""

    __tablename__ = "pmo_mappings"

    tenant_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    profile_key: Mapped[str] = mapped_column(Text, primary_key=True)
    mapping: Mapped[dict[str, Any]] = mapped_column(JSONB)
    value_maps: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    confirmed_by: Mapped[str] = mapped_column(Text)
    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ScheduleUpdate(Base):
    """One P6 update of a project, keyed by its data date. Insert/select only for the runtime
    role (migration 0021), apart from the columns the loader and the baseline flag change."""

    __tablename__ = "schedule_updates"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "project_id", "data_date"),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "import_id"],
            ["pmo_imports.tenant_id", "pmo_imports.project_id", "pmo_imports.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    import_id: Mapped[uuid.UUID]
    p6_project_code: Mapped[str] = mapped_column(Text)
    p6_project_name: Mapped[str] = mapped_column(Text)
    data_date: Mapped[datetime] = mapped_column(DateTime())
    finish_date: Mapped[datetime | None] = mapped_column(DateTime())
    finish_source: Mapped[str | None] = mapped_column(Text)
    is_baseline: Mapped[bool] = mapped_column(server_default=text("false"))
    critical_rule: Mapped[str] = mapped_column(Text)
    critical_float_hours: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    activity_count: Mapped[int] = mapped_column(server_default=text("0"))
    critical_count: Mapped[int] = mapped_column(server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class _ScheduleChild(Base):
    __abstract__ = True

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    update_id: Mapped[uuid.UUID]


def _update_key() -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["tenant_id", "update_id"], ["schedule_updates.tenant_id", "schedule_updates.id"]
    )


class ScheduleCalendar(_ScheduleChild):
    __tablename__ = "schedule_calendars"
    __table_args__ = (_update_key(),)

    source_id: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    hours_per_day: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))


class ScheduleWbs(_ScheduleChild):
    __tablename__ = "schedule_wbs"
    __table_args__ = (_update_key(),)

    source_id: Mapped[str] = mapped_column(Text)
    parent_source_id: Mapped[str | None] = mapped_column(Text)
    code: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    path_code: Mapped[str | None] = mapped_column(Text)


class ScheduleActivity(_ScheduleChild):
    __tablename__ = "schedule_activities"
    __table_args__ = (
        UniqueConstraint("update_id", "code"),
        UniqueConstraint("update_id", "source_id"),
        _update_key(),
    )

    source_id: Mapped[str] = mapped_column(Text)
    code: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    wbs_source_id: Mapped[str | None] = mapped_column(Text)
    calendar_source_id: Mapped[str | None] = mapped_column(Text)
    activity_type: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    total_float_hours: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    free_float_hours: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    is_critical: Mapped[bool]
    driving_path: Mapped[bool | None]
    original_duration_hours: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    remaining_duration_hours: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    percent_complete: Mapped[Decimal | None] = mapped_column(Numeric(7, 2))
    percent_type: Mapped[str | None] = mapped_column(Text)
    early_start: Mapped[datetime | None] = mapped_column(DateTime())
    early_finish: Mapped[datetime | None] = mapped_column(DateTime())
    late_start: Mapped[datetime | None] = mapped_column(DateTime())
    late_finish: Mapped[datetime | None] = mapped_column(DateTime())
    actual_start: Mapped[datetime | None] = mapped_column(DateTime())
    actual_finish: Mapped[datetime | None] = mapped_column(DateTime())
    target_start: Mapped[datetime | None] = mapped_column(DateTime())
    target_finish: Mapped[datetime | None] = mapped_column(DateTime())


class ScheduleRelationship(_ScheduleChild):
    __tablename__ = "schedule_relationships"
    __table_args__ = (_update_key(),)

    source_id: Mapped[str | None] = mapped_column(Text)
    pred_source_id: Mapped[str] = mapped_column(Text)
    succ_source_id: Mapped[str] = mapped_column(Text)
    rel_type: Mapped[str] = mapped_column(Text)
    lag_hours: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    driving: Mapped[bool | None]


class ScheduleAssignment(_ScheduleChild):
    __tablename__ = "schedule_assignments"
    __table_args__ = (_update_key(),)

    activity_source_id: Mapped[str] = mapped_column(Text)
    resource_code: Mapped[str | None] = mapped_column(Text)
    resource_name: Mapped[str | None] = mapped_column(Text)
    target_qty: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    target_cost: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    actual_cost: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    remaining_cost: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))


class MailItem(Base):
    """One mail of the Aconex register, keyed by its normalised number (migration 0022)."""

    __tablename__ = "mail_items"
    __table_args__ = (
        UniqueConstraint("tenant_id", "project_id", "mail_number"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "project_id", "id"),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "first_import_id"],
            ["pmo_imports.tenant_id", "pmo_imports.project_id", "pmo_imports.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "last_import_id"],
            ["pmo_imports.tenant_id", "pmo_imports.project_id", "pmo_imports.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    mail_number: Mapped[str] = mapped_column(Text)
    mail_type_raw: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text)
    direction: Mapped[str] = mapped_column(Text)
    subject: Mapped[str | None] = mapped_column(Text)
    from_user: Mapped[str | None] = mapped_column(Text)
    from_org: Mapped[str | None] = mapped_column(Text)
    to_users: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'::text[]"))
    to_orgs: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'::text[]"))
    cc: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'::text[]"))
    sent_on: Mapped[date] = mapped_column(Date())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime())
    response_required_by: Mapped[date | None] = mapped_column(Date())
    in_reply_to: Mapped[str | None] = mapped_column(Text)
    thread_ref: Mapped[str | None] = mapped_column(Text)
    thread_root: Mapped[str] = mapped_column(Text)
    status_raw: Mapped[str | None] = mapped_column(Text)
    first_import_id: Mapped[uuid.UUID]
    last_import_id: Mapped[uuid.UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MailAttachment(Base):
    """A PDF (a Plan 01 document) linked to a mail; one row per pair."""

    __tablename__ = "mail_attachments"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "mail_id"], ["mail_items.tenant_id", "mail_items.id"]),
        ForeignKeyConstraint(["tenant_id", "document_id"], ["documents.tenant_id", "documents.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "import_id"], ["pmo_imports.tenant_id", "pmo_imports.id"]
        ),
    )

    tenant_id: Mapped[uuid.UUID]
    mail_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    document_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(Text)
    import_id: Mapped[uuid.UUID]


class UnifierRecord(Base):
    """One Unifier business-process record, keyed by type and normalised number (migration 0023)."""

    __tablename__ = "unifier_records"
    __table_args__ = (
        UniqueConstraint("tenant_id", "project_id", "bp_type", "record_number"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "project_id", "id"),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "first_import_id"],
            ["pmo_imports.tenant_id", "pmo_imports.project_id", "pmo_imports.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "last_import_id"],
            ["pmo_imports.tenant_id", "pmo_imports.project_id", "pmo_imports.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    bp_type: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text)
    record_number: Mapped[str] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    status_raw: Mapped[str | None] = mapped_column(Text)
    created_on: Mapped[date | None] = mapped_column(Date())
    due_on: Mapped[date | None] = mapped_column(Date())
    amount: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    approved_amount: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    currency: Mapped[str | None] = mapped_column(Text)
    cost_code: Mapped[str | None] = mapped_column(Text)
    references: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'::text[]"))
    aconex_mail_ref: Mapped[str | None] = mapped_column(Text)
    first_import_id: Mapped[uuid.UUID]
    last_import_id: Mapped[uuid.UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


CostLineKind = Literal["actual_cost", "supplier_invoice", "customer_invoice", "receipt"]
SnapshotKind = Literal["budget", "commitment"]
LineFlag = Literal["no_project_amount", "currency_mismatch"]


class CostElement(Base):
    """A WBS element, task or cost code of a project in one ERP system (migration 0024).
    The runtime role may update only ``name``."""

    __tablename__ = "cost_elements"
    __table_args__ = (
        UniqueConstraint("tenant_id", "project_id", "erp_system", "code"),
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "project_id", "id"),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    erp_system: Mapped[str] = mapped_column(Text)
    code: Mapped[str] = mapped_column(Text)
    name: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CostSnapshot(Base):
    """A dated budget or commitment export of a project; never edited apart from its counts.
    The current one is the newest ``(as_of, created_at)`` per project, system and kind."""

    __tablename__ = "cost_snapshots"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "import_id"),
        UniqueConstraint("tenant_id", "project_id", "id"),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "import_id"],
            ["pmo_imports.tenant_id", "pmo_imports.project_id", "pmo_imports.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    import_id: Mapped[uuid.UUID]
    erp_system: Mapped[str] = mapped_column(Text)
    kind: Mapped[SnapshotKind] = mapped_column(Text)
    as_of: Mapped[date] = mapped_column(Date())
    line_count: Mapped[int] = mapped_column(server_default=text("0"))
    left_out_count: Mapped[int] = mapped_column(server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CostSnapshotLine(Base):
    """One line of a snapshot; insert-only."""

    __tablename__ = "cost_snapshot_lines"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "snapshot_id"],
            ["cost_snapshots.tenant_id", "cost_snapshots.project_id", "cost_snapshots.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "cost_element_id"],
            ["cost_elements.tenant_id", "cost_elements.project_id", "cost_elements.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    snapshot_id: Mapped[uuid.UUID]
    cost_element_id: Mapped[uuid.UUID]
    erp_ref: Mapped[str | None] = mapped_column(Text)
    budget_version: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    party: Mapped[str | None] = mapped_column(Text)
    amount_project: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    project_currency: Mapped[str | None] = mapped_column(Text)
    amount_txn: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    txn_currency: Mapped[str | None] = mapped_column(Text)
    flag: Mapped[LineFlag | None] = mapped_column(Text)


class CostLineSet(Base):
    """The cost lines one import brought: keyed by ERP line id, or one period that replaces the
    sets it wholly contains. Only ``replaced_by_set_id`` and ``replaced_at`` may change."""

    __tablename__ = "cost_line_sets"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "import_id"),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "import_id"],
            ["pmo_imports.tenant_id", "pmo_imports.project_id", "pmo_imports.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    import_id: Mapped[uuid.UUID]
    erp_system: Mapped[str] = mapped_column(Text)
    mode: Mapped[Literal["key", "period"]] = mapped_column(Text)
    kinds: Mapped[list[str]] = mapped_column(ARRAY(Text))
    period_start: Mapped[date | None] = mapped_column(Date())
    period_end: Mapped[date | None] = mapped_column(Date())
    replaced_by_set_id: Mapped[uuid.UUID | None]
    replaced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CostLine(Base):
    """An actual cost, invoice or receipt line. Current while ``superseded_at`` is null; only the
    two ``superseded_*`` columns may change."""

    __tablename__ = "cost_lines"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "set_id"], ["cost_line_sets.tenant_id", "cost_line_sets.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "cost_element_id"],
            ["cost_elements.tenant_id", "cost_elements.project_id", "cost_elements.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    set_id: Mapped[uuid.UUID]
    erp_system: Mapped[str] = mapped_column(Text)
    kind: Mapped[CostLineKind] = mapped_column(Text)
    erp_line_id: Mapped[str | None] = mapped_column(Text)
    row_hash: Mapped[str] = mapped_column(Text)
    cost_element_id: Mapped[uuid.UUID]
    posting_date: Mapped[date] = mapped_column(Date())
    document_ref: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    party: Mapped[str | None] = mapped_column(Text)
    amount_project: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    project_currency: Mapped[str | None] = mapped_column(Text)
    amount_txn: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    txn_currency: Mapped[str | None] = mapped_column(Text)
    flag: Mapped[LineFlag | None] = mapped_column(Text)
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    superseded_by: Mapped[uuid.UUID | None]


LinkKind = Literal["activity_cost_element", "mail_unifier", "unifier_cost_element"]
LinkStatus = Literal["proposed", "confirmed", "rejected"]
LinkBasis = Literal["code_match", "name_match", "reference_match", "ai", "manual"]
Confidence = Literal["low", "medium", "high"]


class PmoLink(Base):
    """A proposed, confirmed or rejected link between records of two systems (migration 0026).

    Each kind fills exactly two of the four end columns. An activity is linked by its P6 code,
    stable across updates. Only the decision columns may change; links are never deleted."""

    __tablename__ = "pmo_links"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "cost_element_id"],
            ["cost_elements.tenant_id", "cost_elements.project_id", "cost_elements.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "mail_id"],
            ["mail_items.tenant_id", "mail_items.project_id", "mail_items.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "unifier_record_id"],
            ["unifier_records.tenant_id", "unifier_records.project_id", "unifier_records.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    kind: Mapped[LinkKind] = mapped_column(Text)
    activity_code: Mapped[str | None] = mapped_column(Text)
    cost_element_id: Mapped[uuid.UUID | None]
    mail_id: Mapped[uuid.UUID | None]
    unifier_record_id: Mapped[uuid.UUID | None]
    status: Mapped[LinkStatus] = mapped_column(Text)
    basis: Mapped[LinkBasis] = mapped_column(Text)
    confidence: Mapped[Confidence] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    proposed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    decided_by: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reject_reason: Mapped[str | None] = mapped_column(Text)
