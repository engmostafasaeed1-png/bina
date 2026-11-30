"""tender analysis: tenders, their documents, BOQ, bidders, bids, rates, findings, rate library

Revision ID: 0034
Revises: 0033

A tender belongs to a project. Everything under it carries ``tender_id`` and reaches its
siblings through composite keys on ``(tenant_id, tender_id, ...)``: a rate, a finding or a
match proposal can only join a bid and a BOQ item of the same tender and tenant, and a bid only
a bidder of that tender. ``rate_library_items`` is company level (tenant, no project).

``bids.bidder_id`` is unique (one bid per bidder) and ``bid_rates`` is unique on
``(bid_id, boq_item_id)``. A missing rate is a ``bid_rates`` row with a null rate.

``tenders.awarded_bidder_id`` names one of the tender's own bidders. Tenders and bidders refer
to each other, so that key is added after ``bidders`` exists and is DEFERRABLE (initially
immediate): the company wipe defers every deferrable constraint and leaves such keys out of its
delete order (``app/demo/wipe.py``).

Deleting a project cascades to its tenders and from a tender to everything under it. Deleting a
document removes its tender link and clears a bid's letter; deleting a library item clears the
benchmark it was for (``set null`` of that column only) and drops its proposals. A bidder that
won the award cannot be deleted while the tender names it.

A ``history`` library entry names the tender and BOQ item it was awarded on (``tender_id``,
``boq_item_id``, each ``set null`` when that row goes); a partial unique index on
``(tenant_id, boq_item_id)`` for history makes the award's history idempotent. Library items and
BOQ items refer to each other, so the BOQ item key is added after ``boq_items`` exists and is
DEFERRABLE (initially immediate), like the award key.

Numbers are ``numeric(18,4)``. Value sets are check constraints, as in spec 5.1. The runtime
role gets select, insert, update and delete from the default privileges of 0001; every table is
tenant-isolated by row-level security. The downgrade drops the tables.
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from helpers import enable_tenant_rls
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0034"
down_revision: str | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENDER_STATUSES = ("draft", "issued", "evaluating", "awarded", "cancelled")
DOCUMENT_ROLES = ("contract", "specification", "boq", "drawings_list", "addendum", "other")
FINDING_KINDS = (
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
)
SEVERITIES = ("high", "medium", "low")
FINDING_SOURCES = ("rule", "ai")
FINDING_STATUSES = ("open", "accepted", "dismissed")
LIBRARY_SOURCES = ("history", "market", "ai_estimate")
PROPOSAL_STATUSES = ("proposed", "accepted", "dismissed")
CONFIDENCES = ("high", "medium", "low")

TABLES = (
    "tenders",
    "tender_documents",
    "rate_library_items",
    "boq_items",
    "bidders",
    "bids",
    "bid_rates",
    "tender_findings",
    "tender_match_proposals",
)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} in ({', '.join(repr(v) for v in values)})"


def _amount(
    name: str, *, nullable: bool = True, server_default: sa.TextClause | None = None
) -> sa.Column[Any]:
    return sa.Column(name, sa.Numeric(18, 4), nullable=nullable, server_default=server_default)


def _id() -> sa.Column[Any]:
    return sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _created_at() -> sa.Column[Any]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    )


def _tenant_tender() -> list[sa.Column[Any]]:
    return [
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("tender_id", sa.Uuid(), nullable=False),
    ]


def _to_tender(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", "tender_id"],
        ["tenders.tenant_id", "tenders.id"],
        name=f"{table}_tenant_tender_fkey",
        ondelete="cascade",
    )


def upgrade() -> None:
    op.create_table(
        "tenders",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="draft"),
        sa.Column("currency", sa.Text(), nullable=False, server_default="SAR"),
        _amount("commercial_weight", nullable=False, server_default=sa.text("70")),
        sa.Column("awarded_bidder_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        _created_at(),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("tenant_id", "id", name="tenders_tenant_id_id_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            name="tenders_tenant_project_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(_in("status", TENDER_STATUSES), name="tenders_status_check"),
        sa.CheckConstraint("length(btrim(title)) > 0", name="tenders_title_check"),
        sa.CheckConstraint("length(btrim(currency)) > 0", name="tenders_currency_check"),
        sa.CheckConstraint(
            "commercial_weight between 0 and 100", name="tenders_commercial_weight_check"
        ),
        sa.CheckConstraint(
            "status <> 'awarded' or awarded_bidder_id is not null", name="tenders_awarded_check"
        ),
    )
    op.create_index("tenders_project_idx", "tenders", ["tenant_id", "project_id"])

    op.create_table(
        "tender_documents",
        _id(),
        *_tenant_tender(),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        _created_at(),
        sa.UniqueConstraint("tenant_id", "id", name="tender_documents_tenant_id_id_key"),
        sa.UniqueConstraint(
            "tender_id", "document_id", name="tender_documents_tender_document_key"
        ),
        _to_tender("tender_documents"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="tender_documents_tenant_document_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(_in("role", DOCUMENT_ROLES), name="tender_documents_role_check"),
    )

    op.create_table(
        "rate_library_items",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("unit", sa.Text(), nullable=True),
        _amount("rate", nullable=False),
        sa.Column("currency", sa.Text(), nullable=False, server_default="SAR"),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("source_ref", sa.Text(), nullable=True),
        sa.Column("as_of", sa.Date(), nullable=True),
        sa.Column("region", sa.Text(), nullable=True),
        # The award a history entry came from (null for market and AI entries).
        sa.Column("tender_id", sa.Uuid(), nullable=True),
        sa.Column("boq_item_id", sa.Uuid(), nullable=True),
        _created_at(),
        sa.UniqueConstraint("tenant_id", "id", name="rate_library_items_tenant_id_id_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "tender_id"],
            ["tenders.tenant_id", "tenders.id"],
            name="rate_library_items_tenant_tender_fkey",
            ondelete="set null (tender_id)",
        ),
        sa.CheckConstraint(_in("source", LIBRARY_SOURCES), name="rate_library_items_source_check"),
        sa.CheckConstraint(
            "length(btrim(description)) > 0", name="rate_library_items_description_check"
        ),
    )
    op.create_index(
        "rate_library_items_code_idx",
        "rate_library_items",
        ["tenant_id", "code"],
        postgresql_where=sa.text("code is not null"),
    )
    op.create_index(
        "rate_library_items_history_item_key",
        "rate_library_items",
        ["tenant_id", "boq_item_id"],
        unique=True,
        postgresql_where=sa.text("source = 'history'"),
    )

    op.create_table(
        "boq_items",
        _id(),
        *_tenant_tender(),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("ref", sa.Text(), nullable=True),
        sa.Column("section", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("unit", sa.Text(), nullable=True),
        _amount("quantity"),
        sa.Column("library_item_id", sa.Uuid(), nullable=True),
        sa.UniqueConstraint("tenant_id", "id", name="boq_items_tenant_id_id_key"),
        sa.UniqueConstraint("tenant_id", "tender_id", "id", name="boq_items_tenant_tender_id_key"),
        sa.UniqueConstraint("tender_id", "seq", name="boq_items_tender_seq_key"),
        _to_tender("boq_items"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "library_item_id"],
            ["rate_library_items.tenant_id", "rate_library_items.id"],
            name="boq_items_tenant_library_item_fkey",
            ondelete="set null (library_item_id)",
        ),
        sa.CheckConstraint("seq >= 1", name="boq_items_seq_check"),
        sa.CheckConstraint("length(btrim(description)) > 0", name="boq_items_description_check"),
    )
    op.create_index("boq_items_library_item_idx", "boq_items", ["tenant_id", "library_item_id"])

    # Added now that boq_items exists; deferrable because the two tables refer to each other.
    op.create_foreign_key(
        "rate_library_items_tenant_boq_item_fkey",
        "rate_library_items",
        "boq_items",
        ["tenant_id", "boq_item_id"],
        ["tenant_id", "id"],
        ondelete="set null (boq_item_id)",
        deferrable=True,
        initially="IMMEDIATE",
    )

    op.create_table(
        "bidders",
        _id(),
        *_tenant_tender(),
        sa.Column("name", sa.Text(), nullable=False),
        _amount("technical_score"),
        _created_at(),
        sa.UniqueConstraint("tenant_id", "id", name="bidders_tenant_id_id_key"),
        sa.UniqueConstraint("tenant_id", "tender_id", "id", name="bidders_tenant_tender_id_key"),
        sa.UniqueConstraint("tender_id", "name", name="bidders_tender_name_key"),
        _to_tender("bidders"),
        sa.CheckConstraint("length(btrim(name)) > 0", name="bidders_name_check"),
        sa.CheckConstraint(
            "technical_score is null or technical_score between 0 and 100",
            name="bidders_technical_score_check",
        ),
    )

    # Added now that bidders exists; deferrable because the two tables refer to each other.
    op.create_foreign_key(
        "tenders_tenant_awarded_bidder_fkey",
        "tenders",
        "bidders",
        ["tenant_id", "id", "awarded_bidder_id"],
        ["tenant_id", "tender_id", "id"],
        deferrable=True,
        initially="IMMEDIATE",
    )

    op.create_table(
        "bids",
        _id(),
        *_tenant_tender(),
        sa.Column("bidder_id", sa.Uuid(), nullable=False),
        sa.Column("submitted_on", sa.Date(), nullable=True),
        sa.Column("source_filename", sa.Text(), nullable=True),
        _amount("stated_total"),
        sa.Column("currency", sa.Text(), nullable=True),
        sa.Column("letter_document_id", sa.Uuid(), nullable=True),
        _created_at(),
        sa.UniqueConstraint("tenant_id", "id", name="bids_tenant_id_id_key"),
        sa.UniqueConstraint("tenant_id", "tender_id", "id", name="bids_tenant_tender_id_key"),
        sa.UniqueConstraint("bidder_id", name="bids_bidder_id_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "tender_id", "bidder_id"],
            ["bidders.tenant_id", "bidders.tender_id", "bidders.id"],
            name="bids_tenant_bidder_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "letter_document_id"],
            ["documents.tenant_id", "documents.id"],
            name="bids_tenant_letter_document_fkey",
            ondelete="set null (letter_document_id)",
        ),
    )

    op.create_table(
        "bid_rates",
        _id(),
        *_tenant_tender(),
        sa.Column("bid_id", sa.Uuid(), nullable=False),
        sa.Column("boq_item_id", sa.Uuid(), nullable=False),
        _amount("rate"),
        _amount("amount"),
        sa.Column("note", sa.Text(), nullable=True),
        sa.UniqueConstraint("tenant_id", "id", name="bid_rates_tenant_id_id_key"),
        sa.UniqueConstraint("bid_id", "boq_item_id", name="bid_rates_bid_item_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "tender_id", "bid_id"],
            ["bids.tenant_id", "bids.tender_id", "bids.id"],
            name="bid_rates_tenant_bid_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "tender_id", "boq_item_id"],
            ["boq_items.tenant_id", "boq_items.tender_id", "boq_items.id"],
            name="bid_rates_tenant_item_fkey",
            ondelete="cascade",
        ),
    )
    op.create_index("bid_rates_item_idx", "bid_rates", ["tenant_id", "boq_item_id"])

    op.create_table(
        "tender_findings",
        _id(),
        *_tenant_tender(),
        sa.Column("bid_id", sa.Uuid(), nullable=True),
        sa.Column("boq_item_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("severity", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("figures", postgresql.JSONB(), nullable=True),
        sa.Column(
            "citations",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("status", sa.Text(), nullable=False, server_default="open"),
        sa.Column("decided_by", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        _created_at(),
        sa.UniqueConstraint("tenant_id", "id", name="tender_findings_tenant_id_id_key"),
        _to_tender("tender_findings"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "tender_id", "bid_id"],
            ["bids.tenant_id", "bids.tender_id", "bids.id"],
            name="tender_findings_tenant_bid_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "tender_id", "boq_item_id"],
            ["boq_items.tenant_id", "boq_items.tender_id", "boq_items.id"],
            name="tender_findings_tenant_item_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(_in("kind", FINDING_KINDS), name="tender_findings_kind_check"),
        sa.CheckConstraint(_in("severity", SEVERITIES), name="tender_findings_severity_check"),
        sa.CheckConstraint(_in("source", FINDING_SOURCES), name="tender_findings_source_check"),
        sa.CheckConstraint(_in("status", FINDING_STATUSES), name="tender_findings_status_check"),
        sa.CheckConstraint("length(btrim(title)) > 0", name="tender_findings_title_check"),
        sa.CheckConstraint(
            "jsonb_typeof(citations) = 'array'", name="tender_findings_citations_check"
        ),
        # A rule finding carries its figures; an AI finding its citations.
        sa.CheckConstraint(
            "source <> 'rule' or coalesce(jsonb_typeof(figures) = 'object', false)",
            name="tender_findings_rule_figures_check",
        ),
        sa.CheckConstraint(
            # CASE fixes the order: the length is taken only of an array (never a DataError).
            "case when source <> 'ai' then true "
            "when jsonb_typeof(citations) = 'array' then jsonb_array_length(citations) > 0 "
            "else false end",
            name="tender_findings_ai_citations_check",
        ),
    )
    op.create_index(
        "tender_findings_tender_idx", "tender_findings", ["tenant_id", "tender_id", "kind"]
    )

    op.create_table(
        "tender_match_proposals",
        _id(),
        *_tenant_tender(),
        sa.Column("boq_item_id", sa.Uuid(), nullable=False),
        sa.Column("library_item_id", sa.Uuid(), nullable=False),
        sa.Column("confidence", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="proposed"),
        sa.Column("decided_by", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        _created_at(),
        sa.UniqueConstraint("tenant_id", "id", name="tender_match_proposals_tenant_id_id_key"),
        sa.UniqueConstraint(
            "boq_item_id", "library_item_id", name="tender_match_proposals_item_library_key"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "tender_id", "boq_item_id"],
            ["boq_items.tenant_id", "boq_items.tender_id", "boq_items.id"],
            name="tender_match_proposals_tenant_item_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "library_item_id"],
            ["rate_library_items.tenant_id", "rate_library_items.id"],
            name="tender_match_proposals_tenant_library_item_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(
            _in("confidence", CONFIDENCES), name="tender_match_proposals_confidence_check"
        ),
        sa.CheckConstraint(
            _in("status", PROPOSAL_STATUSES), name="tender_match_proposals_status_check"
        ),
    )
    op.create_index(
        "tender_match_proposals_tender_idx",
        "tender_match_proposals",
        ["tenant_id", "tender_id"],
    )

    for table in TABLES:
        enable_tenant_rls(table)


def downgrade() -> None:
    op.drop_constraint("tenders_tenant_awarded_bidder_fkey", "tenders", type_="foreignkey")
    # "if exists": a database migrated before this key was added to 0034 lacks it.
    op.execute(
        "alter table rate_library_items drop constraint if exists"
        " rate_library_items_tenant_boq_item_fkey"
    )
    for table in reversed(TABLES):
        op.drop_table(table)
