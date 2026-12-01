"""tender analysis: tenders, their documents, BOQ, bidders, bids, rates, findings, rate library

Revision ID: 0034_tenders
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

``tender_ai_runs`` holds one row per deep-model job (``tender_check``, ``bid_analysis``,
``tender_recommendation``, ``bid_pdf_extract``): the job's ``ref_id`` is the run's id. A PDF
extraction names its bidder and the document it reads (``bidder_id``, ``document_id``). It
carries the run's status and error code, the model and provider that answered, and for a
recommendation the EN and AR drafts with the stored figures they were written from
(``result``). The ``jobs`` kind check gains the four kinds, and the AI console's
``ai_routing`` gains the job ``analysis``: its routing row starts as a copy of ``reading``'s
(the job it is gated by).

``bid_extraction_drafts`` holds the rows a PDF extraction read from a bidder's priced BOQ
(``rows``, a JSON array of text values, each row with its page citation), for a person to review,
edit and confirm or discard (``status`` draft, confirmed or discarded, with who and when). A
draft is never a bid: confirming it imports the rows through the bid import. One open draft per
bidder (partial unique index).

``bid_plugs`` holds the rates a reviewer plugs into a bid's missing rates (``app.tenders.plugs``):
the rate, its basis (``median``, ``benchmark`` or ``manual``, a manual plug with a note), who
plugged it and when. A plug is never deleted: removing it sets ``removed_at`` and
``removed_by``, and a partial unique index allows one active plug per bid and item. It reaches
the bid and the item of its own tender through the composite keys. ``tenders.rank_basis``
(``corrected`` or ``normalised``, default ``corrected``) is the total the ranking uses.

Sealed submission (``app.tenders.submission``): ``tenders.submission_deadline`` (timestamptz)
closes the uploads; ``technical_opened_*`` and ``commercial_opened_*`` record who opened each
envelope kind and when (the commercial one only after the technical one), and
``commercial_override_reason`` the reason given when the commercial envelopes were opened before
every technical score was entered. ``bidder_submission_tokens`` holds the SHA-256 of each
bidder's secret link (never the token): one active link per bidder (partial unique index); a
rotated or revoked link keeps its row with ``revoked_at``. ``bid_envelope_files`` holds each
uploaded file (its kind, name, type, size, SHA-256, storage key, when it was received and when
it was opened). ``submission_rate_counters`` (no tenant: its keys are hashes of an address or a
token) counts the public route's requests per fixed window.

The public route has no user, so it finds the tenant through ``submission_token_lookup(digest)``
alone: a SECURITY DEFINER function owned by the NOLOGIN role ``bina_submission`` (as
``bina_queue`` owns the job claim, 0007), which may only select a few columns of the token table
and of ``tenders``, through permissive ``submission_lookup`` policies of its own. For an active
token's digest it answers the digest, tenant, bidder, tender, deadline and status, and nothing
else. ``bina_app`` may execute it and is not a member of the role, so its own access stays
tenant-scoped. Everything after the lookup runs in ``tenant_session(tenant_id)``.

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

revision: str = "0034_tenders"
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
RUN_KINDS = ("tender_check", "bid_analysis", "tender_recommendation", "bid_pdf_extract")
DRAFT_STATUSES = ("draft", "confirmed", "discarded")
RUN_STATUSES = ("queued", "running", "done", "failed")
RANK_BASES = ("corrected", "normalised")
PLUG_BASES = ("median", "benchmark", "manual")
ENVELOPE_KINDS = ("technical", "commercial")
TOKEN_REVOKE_REASONS = ("rotated", "revoked")
# The largest file a bidder may upload (app.tenders.submission.MAX_FILE_BYTES).
ENVELOPE_MAX_BYTES = 20 * 1024 * 1024
# The jobs kind check before and after this migration (0026's list, then the tender jobs).
OLD_JOB_KINDS = (
    "extract_register",
    "read_letter",
    "draft_letter",
    "pmo_import",
    "pmo_propose_links",
)
NEW_JOB_KINDS = (*OLD_JOB_KINDS, *RUN_KINDS)
# The AI console's jobs before and after (0031's list, then ``analysis``).
OLD_AI_JOBS = ("questions", "reading", "drafting", "links")
NEW_AI_JOBS = (*OLD_AI_JOBS, "analysis")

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
    "tender_ai_runs",
    "bid_plugs",
    "bidder_submission_tokens",
    "bid_envelope_files",
    "bid_extraction_drafts",
)

SUBMISSION_TOKEN_LOOKUP = """
create function submission_token_lookup(digest bytea)
returns table(token_hash bytea, tenant_id uuid, bidder_id uuid, tender_id uuid,
              deadline timestamptz, status text)
language sql
stable
security definer
set search_path = public, pg_temp
as $$
  select t.token_hash, t.tenant_id, t.bidder_id, t.tender_id, d.submission_deadline, d.status
    from bidder_submission_tokens as t
    join tenders as d on d.tenant_id = t.tenant_id and d.id = t.tender_id
   where t.token_hash = digest and t.revoked_at is null
$$
"""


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
        sa.Column("rank_basis", sa.Text(), nullable=False, server_default="corrected"),
        sa.Column("awarded_bidder_id", sa.Uuid(), nullable=True),
        sa.Column("submission_deadline", sa.DateTime(timezone=True), nullable=True),
        sa.Column("technical_opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("technical_opened_by", sa.Text(), nullable=True),
        sa.Column("commercial_opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("commercial_opened_by", sa.Text(), nullable=True),
        sa.Column("commercial_override_reason", sa.Text(), nullable=True),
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
        sa.CheckConstraint(_in("rank_basis", RANK_BASES), name="tenders_rank_basis_check"),
        sa.CheckConstraint(
            "(technical_opened_at is null) = (technical_opened_by is null)",
            name="tenders_technical_opened_check",
        ),
        sa.CheckConstraint(
            "(commercial_opened_at is null) = (commercial_opened_by is null)",
            name="tenders_commercial_opened_check",
        ),
        # The commercial envelopes open only after the technical ones.
        sa.CheckConstraint(
            "commercial_opened_at is null or technical_opened_at is not null",
            name="tenders_commercial_after_technical_check",
        ),
        sa.CheckConstraint(
            "commercial_override_reason is null or commercial_opened_at is not null",
            name="tenders_commercial_override_check",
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

    op.create_table(
        "tender_ai_runs",
        _id(),
        *_tenant_tender(),
        sa.Column("bid_id", sa.Uuid(), nullable=True),
        # A PDF extraction is for one bidder (who may have no bid yet) and reads one document.
        sa.Column("bidder_id", sa.Uuid(), nullable=True),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="queued"),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("provider", sa.Text(), nullable=True),
        sa.Column("uncited_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("invalid_count", sa.Integer(), nullable=False, server_default="0"),
        # A recommendation's drafts: {"en", "ar", "figures"}; null for the other kinds.
        sa.Column("result", postgresql.JSONB(), nullable=True),
        sa.Column("requested_by", sa.Text(), nullable=False),
        _created_at(),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("tenant_id", "id", name="tender_ai_runs_tenant_id_id_key"),
        _to_tender("tender_ai_runs"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "tender_id", "bid_id"],
            ["bids.tenant_id", "bids.tender_id", "bids.id"],
            name="tender_ai_runs_tenant_bid_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "tender_id", "bidder_id"],
            ["bidders.tenant_id", "bidders.tender_id", "bidders.id"],
            name="tender_ai_runs_tenant_bidder_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="tender_ai_runs_tenant_document_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(_in("kind", RUN_KINDS), name="tender_ai_runs_kind_check"),
        sa.CheckConstraint(_in("status", RUN_STATUSES), name="tender_ai_runs_status_check"),
        # A bid analysis is of one bid; the tender check and the recommendation of none.
        sa.CheckConstraint(
            "(kind = 'bid_analysis') = (bid_id is not null)", name="tender_ai_runs_bid_check"
        ),
        # A PDF extraction names its bidder and document; the other kinds neither.
        sa.CheckConstraint(
            "(kind = 'bid_pdf_extract') = (bidder_id is not null)",
            name="tender_ai_runs_bidder_check",
        ),
        sa.CheckConstraint(
            "(kind = 'bid_pdf_extract') = (document_id is not null)",
            name="tender_ai_runs_document_check",
        ),
        sa.CheckConstraint(
            "result is null or jsonb_typeof(result) = 'object'", name="tender_ai_runs_result_check"
        ),
    )
    op.create_index(
        "tender_ai_runs_tender_idx", "tender_ai_runs", ["tenant_id", "tender_id", "kind"]
    )
    op.create_index(
        "tender_ai_runs_bid_idx",
        "tender_ai_runs",
        ["tenant_id", "bid_id"],
        postgresql_where=sa.text("bid_id is not null"),
    )
    op.create_index(
        "tender_ai_runs_bidder_idx",
        "tender_ai_runs",
        ["tenant_id", "bidder_id"],
        postgresql_where=sa.text("bidder_id is not null"),
    )

    # The rows a PDF extraction read, for a person to review, edit and confirm (or discard).
    # Nothing here is a bid: confirming imports the rows through the bid import.
    op.create_table(
        "bid_extraction_drafts",
        _id(),
        *_tenant_tender(),
        sa.Column("bidder_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="draft"),
        # [{id, ref, description, unit, qty, rate, amount, page, cited_text}], values as text.
        sa.Column(
            "rows", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        _created_at(),
        sa.Column("updated_by", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_by", sa.Text(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("discarded_by", sa.Text(), nullable=True),
        sa.Column("discarded_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("tenant_id", "id", name="bid_extraction_drafts_tenant_id_id_key"),
        sa.UniqueConstraint("run_id", name="bid_extraction_drafts_run_key"),
        _to_tender("bid_extraction_drafts"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "tender_id", "bidder_id"],
            ["bidders.tenant_id", "bidders.tender_id", "bidders.id"],
            name="bid_extraction_drafts_tenant_bidder_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "run_id"],
            ["tender_ai_runs.tenant_id", "tender_ai_runs.id"],
            name="bid_extraction_drafts_tenant_run_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="bid_extraction_drafts_tenant_document_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(
            _in("status", DRAFT_STATUSES), name="bid_extraction_drafts_status_check"
        ),
        sa.CheckConstraint("jsonb_typeof(rows) = 'array'", name="bid_extraction_drafts_rows_check"),
        sa.CheckConstraint(
            "(confirmed_at is null) = (confirmed_by is null) "
            "and (status = 'confirmed') = (confirmed_at is not null)",
            name="bid_extraction_drafts_confirmed_check",
        ),
        sa.CheckConstraint(
            "(discarded_at is null) = (discarded_by is null) "
            "and (status = 'discarded') = (discarded_at is not null)",
            name="bid_extraction_drafts_discarded_check",
        ),
    )
    # One open draft per bidder.
    op.create_index(
        "bid_extraction_drafts_open_key",
        "bid_extraction_drafts",
        ["bidder_id"],
        unique=True,
        postgresql_where=sa.text("status = 'draft'"),
    )
    op.create_index(
        "bid_extraction_drafts_tender_idx", "bid_extraction_drafts", ["tenant_id", "tender_id"]
    )

    op.create_table(
        "bid_plugs",
        _id(),
        *_tenant_tender(),
        sa.Column("bid_id", sa.Uuid(), nullable=False),
        sa.Column("boq_item_id", sa.Uuid(), nullable=False),
        _amount("rate", nullable=False),
        sa.Column("basis", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        _created_at(),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("removed_by", sa.Text(), nullable=True),
        sa.UniqueConstraint("tenant_id", "id", name="bid_plugs_tenant_id_id_key"),
        _to_tender("bid_plugs"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "tender_id", "bid_id"],
            ["bids.tenant_id", "bids.tender_id", "bids.id"],
            name="bid_plugs_tenant_bid_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "tender_id", "boq_item_id"],
            ["boq_items.tenant_id", "boq_items.tender_id", "boq_items.id"],
            name="bid_plugs_tenant_item_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(_in("basis", PLUG_BASES), name="bid_plugs_basis_check"),
        sa.CheckConstraint("rate >= 0", name="bid_plugs_rate_check"),
        # A manual plug says why; a removal says who and when.
        sa.CheckConstraint(
            "basis <> 'manual' or length(btrim(coalesce(note, ''))) > 0",
            name="bid_plugs_manual_note_check",
        ),
        sa.CheckConstraint(
            "(removed_at is null) = (removed_by is null)", name="bid_plugs_removed_check"
        ),
    )
    op.create_index(
        "bid_plugs_active_key",
        "bid_plugs",
        ["bid_id", "boq_item_id"],
        unique=True,
        postgresql_where=sa.text("removed_at is null"),
    )
    op.create_index("bid_plugs_tender_idx", "bid_plugs", ["tenant_id", "tender_id"])

    op.create_table(
        "bidder_submission_tokens",
        _id(),
        *_tenant_tender(),
        sa.Column("bidder_id", sa.Uuid(), nullable=False),
        # SHA-256 of the token; the token itself is shown once and never stored.
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        _created_at(),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.Text(), nullable=True),
        sa.Column("revoke_reason", sa.Text(), nullable=True),
        sa.UniqueConstraint("tenant_id", "id", name="bidder_submission_tokens_tenant_id_id_key"),
        sa.UniqueConstraint("token_hash", name="bidder_submission_tokens_token_hash_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "tender_id", "bidder_id"],
            ["bidders.tenant_id", "bidders.tender_id", "bidders.id"],
            name="bidder_submission_tokens_tenant_bidder_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(
            "octet_length(token_hash) = 32", name="bidder_submission_tokens_hash_check"
        ),
        sa.CheckConstraint(
            "(revoked_at is null) = (revoked_by is null) "
            "and (revoked_at is null) = (revoke_reason is null)",
            name="bidder_submission_tokens_revoked_check",
        ),
        sa.CheckConstraint(
            f"revoke_reason is null or {_in('revoke_reason', TOKEN_REVOKE_REASONS)}",
            name="bidder_submission_tokens_reason_check",
        ),
    )
    op.create_index(
        "bidder_submission_tokens_active_key",
        "bidder_submission_tokens",
        ["bidder_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at is null"),
    )

    op.create_table(
        "bid_envelope_files",
        _id(),
        *_tenant_tender(),
        sa.Column("bidder_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("content_type", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("opened_by", sa.Text(), nullable=True),
        sa.UniqueConstraint("tenant_id", "id", name="bid_envelope_files_tenant_id_id_key"),
        sa.UniqueConstraint("storage_key", name="bid_envelope_files_storage_key_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "tender_id", "bidder_id"],
            ["bidders.tenant_id", "bidders.tender_id", "bidders.id"],
            name="bid_envelope_files_tenant_bidder_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(_in("kind", ENVELOPE_KINDS), name="bid_envelope_files_kind_check"),
        sa.CheckConstraint(
            f"size_bytes between 1 and {ENVELOPE_MAX_BYTES}", name="bid_envelope_files_size_check"
        ),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="bid_envelope_files_sha256_check"),
        sa.CheckConstraint("length(btrim(filename)) > 0", name="bid_envelope_files_filename_check"),
        sa.CheckConstraint(
            "(opened_at is null) = (opened_by is null)", name="bid_envelope_files_opened_check"
        ),
    )
    op.create_index(
        "bid_envelope_files_bidder_idx",
        "bid_envelope_files",
        ["tenant_id", "tender_id", "bidder_id", "kind"],
    )

    # The public route's request counts: no tenant, and no tenant data (hashed keys only).
    op.create_table(
        "submission_rate_counters",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("hits", sa.Integer(), nullable=False, server_default="1"),
        sa.PrimaryKeyConstraint("key", "window_start", name="submission_rate_counters_pkey"),
    )
    op.create_index(
        "submission_rate_counters_window_idx", "submission_rate_counters", ["window_start"]
    )

    for table in TABLES:
        enable_tenant_rls(table)

    _submission_lookup()

    _set_job_kinds(NEW_JOB_KINDS)
    _set_ai_jobs(NEW_AI_JOBS)
    op.execute(
        "insert into ai_routing (job, primary_id, fallback_id) "
        "select 'analysis', primary_id, fallback_id from ai_routing where job = 'reading' "
        "on conflict (job) do nothing"
    )


def _submission_lookup() -> None:
    """The public route's token lookup, owned by ``bina_submission`` (see the docstring)."""
    op.execute(
        "do $$ begin "
        "if not exists (select from pg_roles where rolname = 'bina_submission') then "
        "create role bina_submission nologin nosuperuser nobypassrls nocreatedb nocreaterole; "
        "end if; end $$"
    )
    op.execute("grant usage on schema public to bina_submission")
    op.execute(
        "grant select (tenant_id, tender_id, bidder_id, token_hash, revoked_at) "
        "on bidder_submission_tokens to bina_submission"
    )
    op.execute(
        "grant select (id, tenant_id, submission_deadline, status) on tenders to bina_submission"
    )
    for table in ("bidder_submission_tokens", "tenders"):
        op.execute(
            f"create policy submission_lookup on {table} for select to bina_submission using (true)"
        )
    op.execute(SUBMISSION_TOKEN_LOOKUP)
    # Revoke and grant while the migration role still owns the function: on RDS that role is
    # not a superuser and holds the new owner role without INHERIT, so after the ownership
    # change both would silently do nothing (a WARNING only). ALTER OWNER keeps the ACL.
    op.execute("revoke execute on function submission_token_lookup(bytea) from public")
    op.execute("grant execute on function submission_token_lookup(bytea) to bina_app")
    op.execute("alter function submission_token_lookup(bytea) owner to bina_submission")


def _set_job_kinds(kinds: tuple[str, ...]) -> None:
    op.drop_constraint("jobs_kind_check", "jobs", type_="check")
    op.create_check_constraint("jobs_kind_check", "jobs", _in("kind", kinds))


def _set_ai_jobs(jobs: tuple[str, ...]) -> None:
    # 0031 declared the check inline, so it carries Postgres's default name.
    op.drop_constraint("ai_routing_job_check", "ai_routing", type_="check")
    op.create_check_constraint("ai_routing_job_check", "ai_routing", _in("job", jobs))


def downgrade() -> None:
    # "if exists": a database migrated before the sealed submission was added to 0034 lacks it.
    op.execute("drop function if exists submission_token_lookup(bytea)")
    op.execute("drop table if exists submission_rate_counters")
    op.execute("drop table if exists bid_envelope_files")
    op.execute("drop table if exists bidder_submission_tokens")
    op.execute(
        "do $$ begin "
        "if exists (select from pg_roles where rolname = 'bina_submission') then "
        "revoke usage on schema public from bina_submission; "
        "end if; end $$"
    )
    # The role stays: it is cluster-wide and may own objects in other databases.
    op.execute("delete from ai_routing where job = 'analysis'")
    _set_ai_jobs(OLD_AI_JOBS)
    op.execute(f"delete from jobs where {_in('kind', RUN_KINDS)}")
    _set_job_kinds(OLD_JOB_KINDS)
    op.drop_constraint("tenders_tenant_awarded_bidder_fkey", "tenders", type_="foreignkey")
    # "if exists": a database migrated before this key was added to 0034 lacks it.
    op.execute(
        "alter table rate_library_items drop constraint if exists"
        " rate_library_items_tenant_boq_item_fkey"
    )
    # "if exists": a database migrated before these tables were added to 0034 lacks them.
    op.execute("drop table if exists bid_plugs")
    op.execute("drop table if exists bid_extraction_drafts")
    op.execute("drop table if exists tender_ai_runs")
    for table in reversed(TABLES):
        if table not in (
            "tender_ai_runs",
            "bid_plugs",
            "bidder_submission_tokens",
            "bid_envelope_files",
            "bid_extraction_drafts",
        ):
            op.drop_table(table)
