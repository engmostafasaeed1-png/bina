import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CHAR,
    BigInteger,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Numeric,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.documents.models import Base

# Percentages are Numeric(7, 2), money Numeric(20, 4). Every table is tenant-scoped by
# row-level security (migration 0038_escrow); the checks live in the migration.


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class EscrowAccount(Base):
    """The escrow account of a developer project: its regime, bank, scope and warning settings."""

    __tablename__ = "escrow_accounts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "project_id"),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
    )

    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    regime: Mapped[str] = mapped_column(Text)  # sa_wafi
    licence_number: Mapped[str] = mapped_column(Text)
    licence_date: Mapped[date | None]
    bank_name: Mapped[str] = mapped_column(Text)
    account_last4: Mapped[str | None] = mapped_column(CHAR(4))
    currency: Mapped[str] = mapped_column(Text, server_default=text("'SAR'"))
    sellable_value: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    # WBS codes in scope; empty means the whole schedule.
    scope_wbs: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'::text[]"))
    waiting_days: Mapped[int] = mapped_column(server_default=text("30"))
    sales_ahead_points: Mapped[Decimal] = mapped_column(Numeric(7, 2), server_default=text("20"))
    tolerance_pct: Mapped[Decimal] = mapped_column(Numeric(7, 2), server_default=text("0.5"))
    tolerance_min: Mapped[Decimal] = mapped_column(Numeric(20, 4), server_default=text("10000"))
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class EscrowStage(Base):
    """A release stage: reached at a certified progress threshold, then a share or an amount."""

    __tablename__ = "escrow_stages"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("account_id", "position"),
        ForeignKeyConstraint(
            ["tenant_id", "account_id"], ["escrow_accounts.tenant_id", "escrow_accounts.id"]
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID]
    account_id: Mapped[uuid.UUID]
    position: Mapped[int]
    name: Mapped[str] = mapped_column(Text)
    wbs_code: Mapped[str | None] = mapped_column(Text)  # null: the whole project
    threshold_pct: Mapped[Decimal] = mapped_column(Numeric(7, 2))
    release_kind: Mapped[str] = mapped_column(Text)  # cumulative_share | fixed_amount
    release_share_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 2))
    release_amount: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class EscrowFile(Base):
    """An uploaded certificate or evidence file (kept in object storage under ``storage_key``)."""

    __tablename__ = "escrow_files"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
    )

    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    kind: Mapped[str] = mapped_column(Text)  # certificate | evidence
    filename: Mapped[str] = mapped_column(Text)
    content_type: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(CHAR(64))
    storage_key: Mapped[str] = mapped_column(Text)
    uploaded_by: Mapped[str] = mapped_column(Text)
    uploaded_at: Mapped[datetime] = _now()
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class EscrowCertificate(Base):
    """A certificate of completed progress; only certified progress decides a stage is reached."""

    __tablename__ = "escrow_certificates"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "account_id"], ["escrow_accounts.tenant_id", "escrow_accounts.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "file_id"], ["escrow_files.tenant_id", "escrow_files.id"]
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID]
    account_id: Mapped[uuid.UUID]
    issued_on: Mapped[date]
    issued_by: Mapped[str] = mapped_column(Text)
    wbs_code: Mapped[str | None] = mapped_column(Text)
    certified_pct: Mapped[Decimal] = mapped_column(Numeric(7, 2))
    file_id: Mapped[uuid.UUID | None]
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class EscrowManualProgress(Base):
    """An expected-progress figure typed in, used only when the project has no P6 update."""

    __tablename__ = "escrow_manual_progress"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "account_id"], ["escrow_accounts.tenant_id", "escrow_accounts.id"]
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID]
    account_id: Mapped[uuid.UUID]
    as_of: Mapped[date]
    wbs_code: Mapped[str | None] = mapped_column(Text)
    expected_pct: Mapped[Decimal] = mapped_column(Numeric(7, 2))
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class EscrowDraw(Base):
    """A request to draw from the account against one stage. At most one live draw per stage."""

    __tablename__ = "escrow_draws"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "account_id"], ["escrow_accounts.tenant_id", "escrow_accounts.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "stage_id"], ["escrow_stages.tenant_id", "escrow_stages.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "schedule_update_id"],
            ["schedule_updates.tenant_id", "schedule_updates.id"],
            deferrable=True,
            initially="DEFERRED",
        ),
        Index(
            "escrow_draws_one_live_per_stage",
            "tenant_id",
            "stage_id",
            unique=True,
            postgresql_where=text("status <> 'rejected'"),
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID]
    account_id: Mapped[uuid.UUID]
    stage_id: Mapped[uuid.UUID]
    # draft | submitted | approved | rejected | paid
    status: Mapped[str] = mapped_column(Text, server_default=text("'draft'"))
    collected_to_date: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    collected_as_of: Mapped[date | None]
    suggested_amount: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    # What the other draws had released when this one was created (the suggestion's basis).
    released_before: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    requested_amount: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    amount_paid: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    expected_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 2))
    schedule_update_id: Mapped[uuid.UUID | None]
    report_text_en: Mapped[str | None] = mapped_column(Text)
    report_text_ar: Mapped[str | None] = mapped_column(Text)
    report_source: Mapped[str | None] = mapped_column(Text)  # template | ai
    decision_note: Mapped[str | None] = mapped_column(Text)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class EscrowDrawCertificate(Base):
    """A certificate a draw relies on."""

    __tablename__ = "escrow_draw_certificates"
    __table_args__ = (
        PrimaryKeyConstraint("draw_id", "certificate_id"),
        ForeignKeyConstraint(
            ["tenant_id", "draw_id"], ["escrow_draws.tenant_id", "escrow_draws.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "certificate_id"],
            ["escrow_certificates.tenant_id", "escrow_certificates.id"],
            deferrable=True,
            initially="DEFERRED",
        ),
    )

    tenant_id: Mapped[uuid.UUID]
    draw_id: Mapped[uuid.UUID]
    certificate_id: Mapped[uuid.UUID]
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class EscrowDrawEvidence(Base):
    """A file or an existing document attached to a draw as evidence (exactly one is set)."""

    __tablename__ = "escrow_draw_evidence"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "draw_id"], ["escrow_draws.tenant_id", "escrow_draws.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "file_id"],
            ["escrow_files.tenant_id", "escrow_files.id"],
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(["tenant_id", "document_id"], ["documents.tenant_id", "documents.id"]),
    )

    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID]
    draw_id: Mapped[uuid.UUID]
    file_id: Mapped[uuid.UUID | None]
    document_id: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class EscrowUnit(Base):
    """A unit for sale, loaded by the units import. ``buyer_ref`` is an opaque reference chosen
    by the developer: no buyer name, national ID, phone, email or IBAN is stored."""

    __tablename__ = "escrow_units"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("account_id", "unit_ref"),
        ForeignKeyConstraint(
            ["tenant_id", "account_id"], ["escrow_accounts.tenant_id", "escrow_accounts.id"]
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID]
    account_id: Mapped[uuid.UUID]
    unit_ref: Mapped[str] = mapped_column(Text)
    wbs_code: Mapped[str | None] = mapped_column(Text)
    unit_type: Mapped[str | None] = mapped_column(Text)
    area_sqm: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    price: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    # available | reserved | sold | cancelled
    status: Mapped[str] = mapped_column(Text, server_default=text("'available'"))
    sale_date: Mapped[date | None]
    buyer_ref: Mapped[str | None] = mapped_column(Text)
    import_id: Mapped[uuid.UUID | None]  # the latest import that held the unit
    created_import_id: Mapped[uuid.UUID | None]  # the import that created it
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class EscrowPayment(Base):
    """A payment of a buyer for a unit (reservation, instalment) or a refund (negative)."""

    __tablename__ = "escrow_payments"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("account_id", "line_key"),
        ForeignKeyConstraint(
            ["tenant_id", "account_id"], ["escrow_accounts.tenant_id", "escrow_accounts.id"]
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID]
    account_id: Mapped[uuid.UUID]
    unit_ref: Mapped[str] = mapped_column(Text)
    paid_on: Mapped[date]
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    kind: Mapped[str] = mapped_column(Text)  # reservation | instalment | refund
    reference: Mapped[str | None] = mapped_column(Text)
    line_key: Mapped[str] = mapped_column(Text)  # hash of the values: a re-import adds nothing
    import_id: Mapped[uuid.UUID | None]  # the import that first loaded the line
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class EscrowStatementLine(Base):
    """A line of the escrow account's bank statement (money in positive, out negative)."""

    __tablename__ = "escrow_statement_lines"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("account_id", "line_key"),
        ForeignKeyConstraint(
            ["tenant_id", "account_id"], ["escrow_accounts.tenant_id", "escrow_accounts.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "draw_id"],
            ["escrow_draws.tenant_id", "escrow_draws.id"],
            deferrable=True,
            initially="DEFERRED",
        ),
        # a draw is matched to one bank line at most (0042)
        Index(
            "uq_escrow_statement_lines_draw",
            "draw_id",
            unique=True,
            postgresql_where=text("draw_id is not null"),
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID]
    account_id: Mapped[uuid.UUID]
    posted_on: Mapped[date]
    # empty for a line of money in: its description names the payer (ruling R25)
    description: Mapped[str] = mapped_column(Text, server_default=text("''"))
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    balance: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    line_key: Mapped[str] = mapped_column(Text)
    draw_id: Mapped[uuid.UUID | None]  # a draw the line was confirmed against
    import_id: Mapped[uuid.UUID | None]  # the import that first loaded the line
    line_no: Mapped[int | None]  # row number in the source file: order within a day
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class EscrowPaymentImport(Base):
    """An import that holds a payment (the first loader or a later file with the same line)."""

    __tablename__ = "escrow_payment_imports"
    __table_args__ = (
        PrimaryKeyConstraint("payment_id", "import_id"),
        ForeignKeyConstraint(
            ["tenant_id", "payment_id"],
            ["escrow_payments.tenant_id", "escrow_payments.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "import_id"],
            ["pmo_imports.tenant_id", "pmo_imports.id"],
            ondelete="CASCADE",
        ),
    )

    tenant_id: Mapped[uuid.UUID]
    payment_id: Mapped[uuid.UUID]
    import_id: Mapped[uuid.UUID]
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class EscrowStatementLineImport(Base):
    """An import that holds a statement line."""

    __tablename__ = "escrow_statement_line_imports"
    __table_args__ = (
        PrimaryKeyConstraint("line_id", "import_id"),
        ForeignKeyConstraint(
            ["tenant_id", "line_id"],
            ["escrow_statement_lines.tenant_id", "escrow_statement_lines.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "import_id"],
            ["pmo_imports.tenant_id", "pmo_imports.id"],
            ondelete="CASCADE",
        ),
    )

    tenant_id: Mapped[uuid.UUID]
    line_id: Mapped[uuid.UUID]
    import_id: Mapped[uuid.UUID]
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()
