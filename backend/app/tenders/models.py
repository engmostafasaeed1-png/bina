"""Tender analysis tables (migration 0034). Every table is tenant-scoped by row-level security.

A tender belongs to a project. Everything under a tender (its document links, BOQ items,
bidders, bids, rates, findings and match proposals) carries ``tender_id`` and reaches its
siblings through composite keys on ``(tenant_id, tender_id, ...)``, so a rate, a finding or a
proposal can only join a bid and an item of the same tender and tenant. The rate library is
company level: tenant only, no project.

The value sets below are the database check constraints of migration 0034.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.documents.models import Base

TenderStatus = Literal["draft", "issued", "evaluating", "awarded", "cancelled"]
TENDER_STATUSES: tuple[TenderStatus, ...] = (
    "draft",
    "issued",
    "evaluating",
    "awarded",
    "cancelled",
)
DocumentRole = Literal["contract", "specification", "boq", "drawings_list", "addendum", "other"]
DOCUMENT_ROLES: tuple[DocumentRole, ...] = (
    "contract",
    "specification",
    "boq",
    "drawings_list",
    "addendum",
    "other",
)
FindingKind = Literal[
    "gap",
    "conflict",
    "risk_clause",
    "missing_rate",
    "arithmetic",
    "outlier_bidders",
    "outlier_benchmark",
    "unbalanced",
    "deviation",
    "qualification",
    "exposure",
]
FINDING_KINDS: tuple[FindingKind, ...] = (
    "gap",
    "conflict",
    "risk_clause",
    "missing_rate",
    "arithmetic",
    "outlier_bidders",
    "outlier_benchmark",
    "unbalanced",
    "deviation",
    "qualification",
    "exposure",
)
Severity = Literal["high", "medium", "low"]
SEVERITIES: tuple[Severity, ...] = ("high", "medium", "low")
FindingSource = Literal["rule", "ai"]
FINDING_SOURCES: tuple[FindingSource, ...] = ("rule", "ai")
FindingStatus = Literal["open", "accepted", "dismissed"]
FINDING_STATUSES: tuple[FindingStatus, ...] = ("open", "accepted", "dismissed")
LibrarySource = Literal["history", "market", "ai_estimate"]
LIBRARY_SOURCES: tuple[LibrarySource, ...] = ("history", "market", "ai_estimate")
ProposalStatus = Literal["proposed", "accepted", "dismissed"]
PROPOSAL_STATUSES: tuple[ProposalStatus, ...] = ("proposed", "accepted", "dismissed")
Confidence = Literal["high", "medium", "low"]
CONFIDENCES: tuple[Confidence, ...] = ("high", "medium", "low")
RankBasis = Literal["corrected", "normalised"]
RANK_BASES: tuple[RankBasis, ...] = ("corrected", "normalised")
PlugBasis = Literal["median", "benchmark", "manual"]
PLUG_BASES: tuple[PlugBasis, ...] = ("median", "benchmark", "manual")
EnvelopeKind = Literal["technical", "commercial"]
ENVELOPE_KINDS: tuple[EnvelopeKind, ...] = ("technical", "commercial")
RevokeReason = Literal["rotated", "revoked"]

# Quantities, rates, amounts, totals, weights and scores.
Amount = Numeric(18, 4)


class Tender(Base):
    """A tender of a project: its BOQ, bidders and their bids, and the award."""

    __tablename__ = "tenders"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        # The awarded bidder is one of this tender's bidders. The key is added after
        # ``bidders`` exists (use_alter), and is deferrable: the two tables refer to each other.
        ForeignKeyConstraint(
            ["tenant_id", "id", "awarded_bidder_id"],
            ["bidders.tenant_id", "bidders.tender_id", "bidders.id"],
            use_alter=True,
            deferrable=True,
            initially="IMMEDIATE",
            name="tenders_tenant_awarded_bidder_fkey",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    title: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'draft'"))
    currency: Mapped[str] = mapped_column(Text, server_default=text("'SAR'"))
    # Percent of the overall score that is commercial; the rest is technical.
    commercial_weight: Mapped[Decimal] = mapped_column(Amount, server_default=text("70"))
    # The total the ranking uses: the corrected total, or the normalised one (with the plugs).
    rank_basis: Mapped[str] = mapped_column(Text, server_default=text("'corrected'"))
    awarded_bidder_id: Mapped[uuid.UUID | None]
    # Sealed submission (``app.tenders.submission``): uploads close at the deadline; each
    # envelope kind is opened once, the commercial one after the technical one.
    submission_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    technical_opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    technical_opened_by: Mapped[str | None] = mapped_column(Text)
    commercial_opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    commercial_opened_by: Mapped[str | None] = mapped_column(Text)
    # Set when the commercial envelopes were opened before every technical score was entered.
    commercial_override_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class TenderDocument(Base):
    """A stored document attached to a tender in one role (contract, BOQ, addendum...)."""

    __tablename__ = "tender_documents"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tender_id", "document_id"),
        ForeignKeyConstraint(["tenant_id", "tender_id"], ["tenders.tenant_id", "tenders.id"]),
        ForeignKeyConstraint(["tenant_id", "document_id"], ["documents.tenant_id", "documents.id"]),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    tender_id: Mapped[uuid.UUID]
    document_id: Mapped[uuid.UUID]
    role: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BoqItem(Base):
    """One line of the tender's bill of quantities, in BOQ order (``seq``)."""

    __tablename__ = "boq_items"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "tender_id", "id"),
        UniqueConstraint("tender_id", "seq"),
        ForeignKeyConstraint(["tenant_id", "tender_id"], ["tenders.tenant_id", "tenders.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "library_item_id"],
            ["rate_library_items.tenant_id", "rate_library_items.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    tender_id: Mapped[uuid.UUID]
    seq: Mapped[int]
    ref: Mapped[str | None] = mapped_column(Text)
    section: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    unit: Mapped[str | None] = mapped_column(Text)
    quantity: Mapped[Decimal | None] = mapped_column(Amount)
    # The benchmark a person confirmed for this item (a match proposal accepted, or chosen).
    library_item_id: Mapped[uuid.UUID | None]


class Bidder(Base):
    """A company invited to bid on the tender, with its technical score once entered."""

    __tablename__ = "bidders"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "tender_id", "id"),
        UniqueConstraint("tender_id", "name"),
        ForeignKeyConstraint(["tenant_id", "tender_id"], ["tenders.tenant_id", "tenders.id"]),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    tender_id: Mapped[uuid.UUID]
    name: Mapped[str] = mapped_column(Text)
    technical_score: Mapped[Decimal | None] = mapped_column(Amount)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Bid(Base):
    """A bidder's priced bid: one per bidder (``bidder_id`` is unique)."""

    __tablename__ = "bids"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "tender_id", "id"),
        UniqueConstraint("bidder_id"),
        ForeignKeyConstraint(
            ["tenant_id", "tender_id", "bidder_id"],
            ["bidders.tenant_id", "bidders.tender_id", "bidders.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "letter_document_id"], ["documents.tenant_id", "documents.id"]
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    tender_id: Mapped[uuid.UUID]
    bidder_id: Mapped[uuid.UUID]
    submitted_on: Mapped[date | None]
    source_filename: Mapped[str | None] = mapped_column(Text)
    stated_total: Mapped[Decimal | None] = mapped_column(Amount)
    currency: Mapped[str | None] = mapped_column(Text)
    # The bidder's covering letter and qualifications, read by the bid analysis job.
    letter_document_id: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BidRate(Base):
    """A bid's price for one BOQ item. ``rate`` is None when the bidder left it out."""

    __tablename__ = "bid_rates"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("bid_id", "boq_item_id"),
        ForeignKeyConstraint(
            ["tenant_id", "tender_id", "bid_id"],
            ["bids.tenant_id", "bids.tender_id", "bids.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "tender_id", "boq_item_id"],
            ["boq_items.tenant_id", "boq_items.tender_id", "boq_items.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    tender_id: Mapped[uuid.UUID]
    bid_id: Mapped[uuid.UUID]
    boq_item_id: Mapped[uuid.UUID]
    rate: Mapped[Decimal | None] = mapped_column(Amount)
    amount: Mapped[Decimal | None] = mapped_column(Amount)
    note: Mapped[str | None] = mapped_column(Text)


class BidPlug(Base):
    """A rate a reviewer plugs into a bid's missing rate, from the item's median, its confirmed
    benchmark or typed by hand (with a note). It never changes ``bid_rates``; it counts only in
    the normalised total. Never deleted: removing it sets ``removed_at`` and ``removed_by``.
    At most one active plug per bid and item (partial unique index)."""

    __tablename__ = "bid_plugs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "tender_id"], ["tenders.tenant_id", "tenders.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "tender_id", "bid_id"],
            ["bids.tenant_id", "bids.tender_id", "bids.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "tender_id", "boq_item_id"],
            ["boq_items.tenant_id", "boq_items.tender_id", "boq_items.id"],
        ),
        Index(
            "bid_plugs_active_key",
            "bid_id",
            "boq_item_id",
            unique=True,
            postgresql_where=text("removed_at is null"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    tender_id: Mapped[uuid.UUID]
    bid_id: Mapped[uuid.UUID]
    boq_item_id: Mapped[uuid.UUID]
    rate: Mapped[Decimal] = mapped_column(Amount)
    basis: Mapped[str] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    removed_by: Mapped[str | None] = mapped_column(Text)


class SubmissionToken(Base):
    """A bidder's secret submission link: only the SHA-256 of its token is stored. One active
    link per bidder (partial unique index); rotating or revoking it sets ``revoked_at``."""

    __tablename__ = "bidder_submission_tokens"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("token_hash"),
        ForeignKeyConstraint(
            ["tenant_id", "tender_id", "bidder_id"],
            ["bidders.tenant_id", "bidders.tender_id", "bidders.id"],
        ),
        Index(
            "bidder_submission_tokens_active_key",
            "bidder_id",
            unique=True,
            postgresql_where=text("revoked_at is null"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    tender_id: Mapped[uuid.UUID]
    bidder_id: Mapped[uuid.UUID]
    token_hash: Mapped[bytes] = mapped_column(LargeBinary)
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_by: Mapped[str | None] = mapped_column(Text)
    revoke_reason: Mapped[str | None] = mapped_column(Text)


class EnvelopeFile(Base):
    """One file a bidder uploaded into its technical or commercial envelope. Sealed until
    ``opened_at``: until then the API shows only that it was received, and when."""

    __tablename__ = "bid_envelope_files"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("storage_key"),
        ForeignKeyConstraint(
            ["tenant_id", "tender_id", "bidder_id"],
            ["bidders.tenant_id", "bidders.tender_id", "bidders.id"],
        ),
        Index("bid_envelope_files_bidder_idx", "tenant_id", "tender_id", "bidder_id", "kind"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    tender_id: Mapped[uuid.UUID]
    bidder_id: Mapped[uuid.UUID]
    kind: Mapped[str] = mapped_column(Text)
    filename: Mapped[str] = mapped_column(Text)
    content_type: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(Text)
    storage_key: Mapped[str] = mapped_column(Text)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    opened_by: Mapped[str | None] = mapped_column(Text)


class TenderFinding(Base):
    """A finding on a tender, a bid or an item: from the rules (with ``figures``) or the
    model (with ``citations``). A person accepts or dismisses it."""

    __tablename__ = "tender_findings"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "tender_id"], ["tenders.tenant_id", "tenders.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "tender_id", "bid_id"],
            ["bids.tenant_id", "bids.tender_id", "bids.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "tender_id", "boq_item_id"],
            ["boq_items.tenant_id", "boq_items.tender_id", "boq_items.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    tender_id: Mapped[uuid.UUID]
    bid_id: Mapped[uuid.UUID | None]
    boq_item_id: Mapped[uuid.UUID | None]
    kind: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    detail: Mapped[str | None] = mapped_column(Text)
    # The rule's inputs and result (rule findings); never computed by the model.
    figures: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb")
    )
    status: Mapped[str] = mapped_column(Text, server_default=text("'open'"))
    decided_by: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # The model's explanation of an outlier, beside the rule's figures (never in place of them).
    ai_note: Mapped[str | None] = mapped_column(Text)
    ai_note_citations: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    ai_note_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RateLibraryItem(Base):
    """A company-level rate: from awarded tenders (history), market uploads, or labelled AI
    estimates (never a benchmark for a flag)."""

    __tablename__ = "rate_library_items"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "tender_id"],
            ["tenders.tenant_id", "tenders.id"],
            ondelete="set null (tender_id)",
        ),
        # BOQ items point back at the library (their confirmed benchmark): added after both
        # tables exist (use_alter), and deferrable, as in migration 0034.
        ForeignKeyConstraint(
            ["tenant_id", "boq_item_id"],
            ["boq_items.tenant_id", "boq_items.id"],
            ondelete="set null (boq_item_id)",
            use_alter=True,
            deferrable=True,
            initially="IMMEDIATE",
            name="rate_library_items_tenant_boq_item_fkey",
        ),
        # One history entry per awarded BOQ item: what makes the award's history idempotent.
        Index(
            "rate_library_items_history_item_key",
            "tenant_id",
            "boq_item_id",
            unique=True,
            postgresql_where=text("source = 'history'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    code: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    unit: Mapped[str | None] = mapped_column(Text)
    rate: Mapped[Decimal] = mapped_column(Amount)
    currency: Mapped[str] = mapped_column(Text, server_default=text("'SAR'"))
    source: Mapped[str] = mapped_column(Text)
    source_ref: Mapped[str | None] = mapped_column(Text)
    as_of: Mapped[date | None]
    region: Mapped[str | None] = mapped_column(Text)
    # The award a history entry came from; null for market and AI entries.
    tender_id: Mapped[uuid.UUID | None]
    boq_item_id: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TenderMatchProposal(Base):
    """A library item the model proposes as an item's benchmark, waiting for a person."""

    __tablename__ = "tender_match_proposals"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("boq_item_id", "library_item_id"),
        ForeignKeyConstraint(
            ["tenant_id", "tender_id", "boq_item_id"],
            ["boq_items.tenant_id", "boq_items.tender_id", "boq_items.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "library_item_id"],
            ["rate_library_items.tenant_id", "rate_library_items.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    tender_id: Mapped[uuid.UUID]
    boq_item_id: Mapped[uuid.UUID]
    library_item_id: Mapped[uuid.UUID]
    confidence: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'proposed'"))
    decided_by: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


RunKind = Literal[
    "tender_check",
    "bid_analysis",
    "tender_recommendation",
    "bid_pdf_extract",
    "tender_question",
    "bid_clarifications",
    "bid_risk_check",
    "outlier_explain",
]
RUN_KINDS: tuple[RunKind, ...] = (
    "tender_check",
    "bid_analysis",
    "tender_recommendation",
    "bid_pdf_extract",
    "tender_question",
    "bid_clarifications",
    "bid_risk_check",
    "outlier_explain",
)
QuestionLanguage = Literal["en", "ar"]
QUESTION_LANGUAGES: tuple[QuestionLanguage, ...] = ("en", "ar")
QUESTION_MAX_LENGTH = 2000
RunStatus = Literal["queued", "running", "done", "failed"]
RUN_STATUSES: tuple[RunStatus, ...] = ("queued", "running", "done", "failed")


class TenderAiRun(Base):
    """One deep-model job on a tender (``app.tenders.ai_jobs``): the job's ``ref_id`` is the
    run's id. A recommendation keeps its drafts and the figures they came from in ``result``; a
    PDF extraction names its bidder and the document it reads."""

    __tablename__ = "tender_ai_runs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "tender_id"], ["tenders.tenant_id", "tenders.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "tender_id", "bid_id"],
            ["bids.tenant_id", "bids.tender_id", "bids.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "tender_id", "bidder_id"],
            ["bidders.tenant_id", "bidders.tender_id", "bidders.id"],
        ),
        ForeignKeyConstraint(["tenant_id", "document_id"], ["documents.tenant_id", "documents.id"]),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    tender_id: Mapped[uuid.UUID]
    bid_id: Mapped[uuid.UUID | None]
    bidder_id: Mapped[uuid.UUID | None]
    document_id: Mapped[uuid.UUID | None]
    kind: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'queued'"))
    error_code: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str | None] = mapped_column(Text)
    uncited_count: Mapped[int] = mapped_column(server_default=text("0"))
    invalid_count: Mapped[int] = mapped_column(server_default=text("0"))
    # Findings the checking pass did not support (not stored).
    unverified_count: Mapped[int] = mapped_column(server_default=text("0"))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    requested_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TenderQuestion(Base):
    """A question asked of a tender's documents and its answer (``thread_id`` groups a
    conversation). ``run_id`` is the run that answers it; ``language`` is the answer's."""

    __tablename__ = "tender_questions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "tender_id"], ["tenders.tenant_id", "tenders.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "run_id"], ["tender_ai_runs.tenant_id", "tender_ai_runs.id"]
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    tender_id: Mapped[uuid.UUID]
    thread_id: Mapped[uuid.UUID]
    question: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(Text)
    # The answer's parts, each with its citations; null until the run has answered.
    answer: Mapped[dict[str, Any] | list[Any] | None] = mapped_column(JSONB)
    run_id: Mapped[uuid.UUID]
    asked_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MarketSignalRun(Base):
    """One web research job for a company (no tender): its status and the signals it found."""

    __tablename__ = "market_signal_runs"
    __table_args__ = (UniqueConstraint("tenant_id", "id"),)

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    status: Mapped[str] = mapped_column(Text, server_default=text("'queued'"))
    error_code: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str | None] = mapped_column(Text)
    requested_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    invalid_count: Mapped[int] = mapped_column(server_default=text("0"))
    uncited_count: Mapped[int] = mapped_column(server_default=text("0"))
    # The materials the run asks about (from a tender's BOQ, or the default list).
    materials: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))


class MarketSignal(Base):
    """A material price the web research found, with its source (company level)."""

    __tablename__ = "market_signals"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "run_id"],
            ["market_signal_runs.tenant_id", "market_signal_runs.id"],
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    material: Mapped[str] = mapped_column(Text)
    price_text: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    cited_text: Mapped[str | None] = mapped_column(Text)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    run_id: Mapped[uuid.UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


DraftStatus = Literal["draft", "confirmed", "discarded"]
DRAFT_STATUSES: tuple[DraftStatus, ...] = ("draft", "confirmed", "discarded")


class BidExtractionDraft(Base):
    """The rows a PDF extraction read from a bidder's priced BOQ, for a person to review, edit
    and confirm (``app.tenders.ai_jobs`` writes it, ``app.tenders.api`` edits and confirms it).
    ``rows`` holds text values as read, each row with its page citation; nothing here is a bid
    until it is confirmed."""

    __tablename__ = "bid_extraction_drafts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "tender_id"], ["tenders.tenant_id", "tenders.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "tender_id", "bidder_id"],
            ["bidders.tenant_id", "bidders.tender_id", "bidders.id"],
        ),
        ForeignKeyConstraint(
            ["tenant_id", "run_id"], ["tender_ai_runs.tenant_id", "tender_ai_runs.id"]
        ),
        ForeignKeyConstraint(["tenant_id", "document_id"], ["documents.tenant_id", "documents.id"]),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    tender_id: Mapped[uuid.UUID]
    bidder_id: Mapped[uuid.UUID]
    run_id: Mapped[uuid.UUID]
    document_id: Mapped[uuid.UUID]
    status: Mapped[str] = mapped_column(Text, server_default=text("'draft'"))
    rows: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_by: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_by: Mapped[str | None] = mapped_column(Text)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    discarded_by: Mapped[str | None] = mapped_column(Text)
    discarded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
