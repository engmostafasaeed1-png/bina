import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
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


class Register(Base):
    """One extraction of a contract's notice register; each re-extraction is a new version.

    Tenant-scoped by row-level security (migration 0008).
    """

    __tablename__ = "registers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "contract_id", "id"),
        UniqueConstraint("tenant_id", "contract_id", "version"),
        ForeignKeyConstraint(["tenant_id", "contract_id"], ["contracts.tenant_id", "contracts.id"]),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    contract_id: Mapped[uuid.UUID]
    version: Mapped[int]
    status: Mapped[str] = mapped_column(Text, server_default=text("'reading'"))
    gc_missing: Mapped[bool] = mapped_column(server_default=text("false"))
    uncited_count: Mapped[int] = mapped_column(server_default=text("0"))
    invalid_count: Mapped[int] = mapped_column(server_default=text("0"))
    unmatched_checklist: Mapped[list[str]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb")
    )
    model: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # The project's contract role when this version was read (migration 0029).
    read_for_role: Mapped[str] = mapped_column(Text, server_default=text("'contractor'"))
    # Where the reading came from (migration 0032), as on ``Question``.
    ai_provider: Mapped[str | None] = mapped_column(Text)
    ai_verification: Mapped[str | None] = mapped_column(Text)


class NoticeDuty(Base):
    """A notice duty the model proposed from the contract; a contracts manager decides it."""

    __tablename__ = "notice_duties"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "contract_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "contract_id", "register_id"],
            ["registers.tenant_id", "registers.contract_id", "registers.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    register_id: Mapped[uuid.UUID]
    contract_id: Mapped[uuid.UUID]
    clause_ref: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    trigger_text: Mapped[str | None] = mapped_column(Text)
    period_value: Mapped[int | None]
    period_unit: Mapped[str | None] = mapped_column(Text)
    month_calendar: Mapped[str | None] = mapped_column(Text)
    # The contract says to act immediately ("فوراً", "as soon as possible"): no counted period,
    # due at once when its event happens (migration 0046). Never together with a period.
    immediate: Mapped[bool] = mapped_column(server_default=text("false"))
    awareness_rule: Mapped[str | None] = mapped_column(Text)
    from_party: Mapped[str | None] = mapped_column(Text)
    to_party: Mapped[str | None] = mapped_column(Text)
    consequence: Mapped[str | None] = mapped_column(Text)
    source_role: Mapped[str] = mapped_column(Text)
    standard_only: Mapped[bool] = mapped_column(server_default=text("false"))
    citations: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    legal_note: Mapped[str | None] = mapped_column(Text)
    follow_on_refs: Mapped[list[str]] = mapped_column(
        ARRAY(Text), server_default=text("'{}'::text[]")
    )
    checklist_key: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'proposed'"))
    decided_by: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reject_reason: Mapped[str | None] = mapped_column(Text)
    # Whose duty it is for the register's role, and the party that owes it if the contract
    # says (migration 0029). Rows not yet flushed read None for owed_by: treat it as "us".
    owed_by: Mapped[str] = mapped_column(Text, server_default=text("'us'"))
    owing_party: Mapped[str | None] = mapped_column(Text)


class PossibleEvent(Base):
    """A triggering event or received notice found in a letter (or entered by hand).

    Proposed until a contracts manager confirms it (which can start a clock) or dismisses it
    with a reason. Tenant-scoped by row-level security (migration 0009).
    """

    __tablename__ = "possible_events"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "contract_id"], ["contracts.tenant_id", "contracts.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "contract_id", "letter_id"],
            ["letters.tenant_id", "letters.contract_id", "letters.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "contract_id", "duty_id"],
            ["notice_duties.tenant_id", "notice_duties.contract_id", "notice_duties.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    letter_id: Mapped[uuid.UUID | None]
    contract_id: Mapped[uuid.UUID]
    duty_id: Mapped[uuid.UUID | None]
    kind: Mapped[str] = mapped_column(Text)
    what: Mapped[str] = mapped_column(Text)
    event_date: Mapped[date | None]
    event_date_text: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[str | None] = mapped_column(Text)
    citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb")
    )
    source: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'proposed'"))
    decided_by: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dismiss_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # What the other side's letter claims (migration 0037_claims): the extension in days, when
    # stated, and the activity codes it blames (empty when none are named).
    claimed_days: Mapped[int | None]
    activity_codes: Mapped[list[str]] = mapped_column(
        ARRAY(Text), server_default=text("'{}'::text[]")
    )


class Clock(Base):
    """A deadline clock: a confirmed duty counted from a start date to its due date.

    Created ``running`` only when a person confirms an event, or ``proposed`` as a follow-on
    of a clock marked sent (a person then confirms it). Tenant-scoped by row-level security
    (migration 0010).
    """

    __tablename__ = "clocks"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "contract_id", "id"),
        ForeignKeyConstraint(["tenant_id", "contract_id"], ["contracts.tenant_id", "contracts.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "contract_id", "duty_id"],
            ["notice_duties.tenant_id", "notice_duties.contract_id", "notice_duties.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "contract_id", "event_id"],
            ["possible_events.tenant_id", "possible_events.contract_id", "possible_events.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "contract_id", "parent_clock_id"],
            ["clocks.tenant_id", "clocks.contract_id", "clocks.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "signed_copy_document_id"], ["documents.tenant_id", "documents.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "contract_id", "received_letter_id"],
            ["letters.tenant_id", "letters.contract_id", "letters.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "contract_id", "received_event_id"],
            ["possible_events.tenant_id", "possible_events.contract_id", "possible_events.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    contract_id: Mapped[uuid.UUID]
    duty_id: Mapped[uuid.UUID]
    event_id: Mapped[uuid.UUID | None]
    parent_clock_id: Mapped[uuid.UUID | None]
    # The start, the due date and its calculation are None together: only a clock that
    # received the other side's notice before any start was known lacks them (migration 0029).
    start_date: Mapped[date | None]
    start_reason: Mapped[str] = mapped_column(Text)
    due_date: Mapped[date | None]
    # The calculation that produced due_date, kept as shown when it was computed.
    explanation_en: Mapped[str | None] = mapped_column(Text)
    explanation_ar: Mapped[str | None] = mapped_column(Text)
    falls_on_non_working_day: Mapped[bool | None]
    owner_user_id: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    sent_on: Mapped[date | None]
    signed_copy_document_id: Mapped[uuid.UUID | None]
    withdraw_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # The other side's notice arrived (status "received"): when, and the letter and event it
    # came through (migration 0029). Whose the clock is comes from its duty.
    received_on: Mapped[date | None]
    received_letter_id: Mapped[uuid.UUID | None]
    received_event_id: Mapped[uuid.UUID | None]


class Claim(Base):
    """The other side's claim on a developer project: opened when a person confirms their
    notice (an ``other_side_notice`` event) on an employer or employer_agent project.

    One per confirmed event; it points at the clock that received the notice. Tenant-scoped by
    row-level security (migration 0037_claims).
    """

    __tablename__ = "claims"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("notice_event_id"),
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "contract_id"],
            ["contracts.tenant_id", "contracts.project_id", "contracts.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "contract_id", "notice_event_id"],
            ["possible_events.tenant_id", "possible_events.contract_id", "possible_events.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "contract_id", "received_clock_id"],
            ["clocks.tenant_id", "clocks.contract_id", "clocks.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    contract_id: Mapped[uuid.UUID]
    notice_event_id: Mapped[uuid.UUID]
    received_clock_id: Mapped[uuid.UUID]
    title: Mapped[str] = mapped_column(Text)
    claimed_days: Mapped[int | None]
    # Stored only, not analysed.
    claimed_amount: Mapped[Decimal | None] = mapped_column(Numeric)
    currency: Mapped[str | None] = mapped_column(Text)
    activity_codes: Mapped[list[str]] = mapped_column(
        ARRAY(Text), server_default=text("'{}'::text[]")
    )
    # open | under_review | responded | closed
    status: Mapped[str] = mapped_column(Text, server_default=text("'open'"))
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReminderStep(Base):
    """One reminder of a clock's schedule; each ends sent, skipped or cancelled (with reason)."""

    __tablename__ = "reminder_steps"
    __table_args__ = (
        UniqueConstraint("clock_id", "generation", "step"),
        ForeignKeyConstraint(["tenant_id", "clock_id"], ["clocks.tenant_id", "clocks.id"]),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    clock_id: Mapped[uuid.UUID]
    generation: Mapped[int]
    step: Mapped[str] = mapped_column(Text)
    send_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, server_default=text("'pending'"))
    reason: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # An earlier attempt may have reached the recipients (migration 0012); never reset.
    maybe_delivered: Mapped[bool] = mapped_column(server_default=text("false"))


class LetterDraft(Base):
    """One version of a drafted notice letter for a clock (migration 0013).

    Generated by the model (``generating`` until the job ends ``ready`` or ``failed``), or
    written by a person editing an earlier ready version. Every version is kept. The clause
    reference is copied from the clock's duty, never from the model. Bina never sends it.
    """

    __tablename__ = "letter_drafts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "clock_id", "language", "version"),
        ForeignKeyConstraint(["tenant_id", "clock_id"], ["clocks.tenant_id", "clocks.id"]),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    clock_id: Mapped[uuid.UUID]
    language: Mapped[str] = mapped_column(Text)
    version: Mapped[int]
    status: Mapped[str] = mapped_column(Text, server_default=text("'generating'"))
    reference: Mapped[str | None] = mapped_column(Text)
    addressee: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str | None] = mapped_column(Text)
    body: Mapped[str | None] = mapped_column(Text)
    clause_ref: Mapped[str] = mapped_column(Text)
    clause_title: Mapped[str] = mapped_column(Text)
    citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb")
    )
    model: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    # Where the draft came from (migration 0032), as on ``Question``.
    ai_provider: Mapped[str | None] = mapped_column(Text)
    ai_verification: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SignedCopy(Base):
    """A document uploaded as the signed copy of a clock's notice (migration 0014).

    The link places the document in the clock's project, so marking the clock sent accepts it;
    the document is not filed as a letter and is never read by the model.
    """

    __tablename__ = "signed_copies"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "clock_id", "document_id"),
        ForeignKeyConstraint(["tenant_id", "clock_id"], ["clocks.tenant_id", "clocks.id"]),
        ForeignKeyConstraint(["tenant_id", "document_id"], ["documents.tenant_id", "documents.id"]),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    clock_id: Mapped[uuid.UUID]
    document_id: Mapped[uuid.UUID]
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
