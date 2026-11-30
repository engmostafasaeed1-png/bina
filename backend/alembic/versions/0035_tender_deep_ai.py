"""tender deep AI: questions, clarifications, risk checks, outlier notes, market signals

Revision ID: 0035_tender_deep_ai
Revises: 0034_tenders

``tender_questions`` holds the questions asked of a tender's documents: one row per question
(``thread_id`` groups a conversation), its language (``en`` or ``ar``, the answer's language),
and the ``answer`` (jsonb: parts with citations) the run wrote. ``run_id`` is the
``tender_ai_runs`` row that answers it. It reaches its tender and run through composite keys.

``tender_findings`` gains the kind ``exposure`` (a contractual exposure a bid's letter creates)
and ``ai_note`` / ``ai_note_citations`` / ``ai_note_at``: the model's explanation of an outlier,
stored beside the rule finding it explains (never in place of its figures).

``tender_ai_runs`` gains the kinds ``tender_question``, ``bid_clarifications``,
``bid_risk_check`` and ``outlier_explain``, and ``unverified_count`` (findings the checking pass
did not support). A clarifications run and a risk check are of one bid, like a bid analysis, so
the bid check covers those three kinds.

``market_signals`` and ``market_signal_runs`` are company level (tenant, no tender): the web
prices the research job found, each with its source, and the run that found them. The ``jobs``
kind check gains the four tender kinds and ``market_signals``.

Every new table is tenant-isolated by row-level security; the runtime role gets its privileges
from the default privileges of 0001. The downgrade removes the new rows and tables and restores
the checks.
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from helpers import enable_tenant_rls
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0035_tender_deep_ai"
down_revision: str | None = "0034_tenders"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_FINDING_KINDS = (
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
NEW_FINDING_KINDS = (*OLD_FINDING_KINDS, "exposure")
OLD_RUN_KINDS = ("tender_check", "bid_analysis", "tender_recommendation", "bid_pdf_extract")
ADDED_RUN_KINDS = ("tender_question", "bid_clarifications", "bid_risk_check", "outlier_explain")
NEW_RUN_KINDS = (*OLD_RUN_KINDS, *ADDED_RUN_KINDS)
# The jobs kind check before (0034's list) and after this migration.
OLD_JOB_KINDS = (
    "extract_register",
    "read_letter",
    "draft_letter",
    "pmo_import",
    "pmo_propose_links",
    *OLD_RUN_KINDS,
)
NEW_JOB_KINDS = (*OLD_JOB_KINDS, *ADDED_RUN_KINDS, "market_signals")
RUN_STATUSES = ("queued", "running", "done", "failed")
LANGUAGES = ("en", "ar")
# The run kinds that are of one bid.
OLD_BID_KINDS = ("bid_analysis",)
NEW_BID_KINDS = ("bid_analysis", "bid_clarifications", "bid_risk_check")
QUESTION_MAX_LENGTH = 2000

TABLES = ("tender_questions", "market_signal_runs", "market_signals")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} in ({', '.join(repr(v) for v in values)})"


def _id() -> sa.Column[Any]:
    return sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _created_at() -> sa.Column[Any]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    )


def _replace_check(table: str, name: str, expression: str) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, expression)


def _set_kinds(
    finding_kinds: tuple[str, ...],
    run_kinds: tuple[str, ...],
    bid_kinds: tuple[str, ...],
    job_kinds: tuple[str, ...],
) -> None:
    _replace_check("tender_findings", "tender_findings_kind_check", _in("kind", finding_kinds))
    _replace_check("tender_ai_runs", "tender_ai_runs_kind_check", _in("kind", run_kinds))
    _replace_check(
        "tender_ai_runs",
        "tender_ai_runs_bid_check",
        f"({_in('kind', bid_kinds)}) = (bid_id is not null)",
    )
    _replace_check("jobs", "jobs_kind_check", _in("kind", job_kinds))


def upgrade() -> None:
    op.add_column("tender_findings", sa.Column("ai_note", sa.Text(), nullable=True))
    op.add_column(
        "tender_findings", sa.Column("ai_note_citations", postgresql.JSONB(), nullable=True)
    )
    op.add_column(
        "tender_findings", sa.Column("ai_note_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_check_constraint(
        "tender_findings_ai_note_citations_check",
        "tender_findings",
        "ai_note_citations is null or jsonb_typeof(ai_note_citations) = 'array'",
    )
    op.add_column(
        "tender_ai_runs",
        sa.Column("unverified_count", sa.Integer(), nullable=False, server_default="0"),
    )
    _set_kinds(NEW_FINDING_KINDS, NEW_RUN_KINDS, NEW_BID_KINDS, NEW_JOB_KINDS)

    op.create_table(
        "tender_questions",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("tender_id", sa.Uuid(), nullable=False),
        sa.Column("thread_id", sa.Uuid(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("language", sa.Text(), nullable=False),
        # The answer's parts, each with its citations; null until the run has answered.
        sa.Column("answer", postgresql.JSONB(), nullable=True),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("asked_by", sa.Text(), nullable=False),
        _created_at(),
        sa.UniqueConstraint("tenant_id", "id", name="tender_questions_tenant_id_id_key"),
        sa.UniqueConstraint("run_id", name="tender_questions_run_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "tender_id"],
            ["tenders.tenant_id", "tenders.id"],
            name="tender_questions_tenant_tender_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "run_id"],
            ["tender_ai_runs.tenant_id", "tender_ai_runs.id"],
            name="tender_questions_tenant_run_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(
            f"length(btrim(question)) between 1 and {QUESTION_MAX_LENGTH}",
            name="tender_questions_question_check",
        ),
        sa.CheckConstraint(_in("language", LANGUAGES), name="tender_questions_language_check"),
        sa.CheckConstraint(
            "answer is null or jsonb_typeof(answer) in ('object', 'array')",
            name="tender_questions_answer_check",
        ),
    )
    op.create_index(
        "tender_questions_thread_idx",
        "tender_questions",
        ["tenant_id", "tender_id", "thread_id", "created_at"],
    )

    op.create_table(
        "market_signal_runs",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="queued"),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("provider", sa.Text(), nullable=True),
        sa.Column("requested_by", sa.Text(), nullable=False),
        _created_at(),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("invalid_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("uncited_count", sa.Integer(), nullable=False, server_default="0"),
        # the materials the run asked about (from a tender's BOQ, or the default list)
        sa.Column(
            "materials",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.UniqueConstraint("tenant_id", "id", name="market_signal_runs_tenant_id_id_key"),
        sa.CheckConstraint(_in("status", RUN_STATUSES), name="market_signal_runs_status_check"),
    )
    op.create_index(
        "market_signal_runs_tenant_idx", "market_signal_runs", ["tenant_id", "created_at"]
    )

    op.create_table(
        "market_signals",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("material", sa.Text(), nullable=False),
        sa.Column("price_text", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("cited_text", sa.Text(), nullable=True),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        _created_at(),
        sa.UniqueConstraint("tenant_id", "id", name="market_signals_tenant_id_id_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "run_id"],
            ["market_signal_runs.tenant_id", "market_signal_runs.id"],
            name="market_signals_tenant_run_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint("length(btrim(material)) > 0", name="market_signals_material_check"),
        sa.CheckConstraint("length(btrim(price_text)) > 0", name="market_signals_price_check"),
        sa.CheckConstraint("length(btrim(url)) > 0", name="market_signals_url_check"),
    )
    op.create_index("market_signals_run_idx", "market_signals", ["tenant_id", "run_id"])

    for table in TABLES:
        enable_tenant_rls(table)


def downgrade() -> None:
    op.drop_table("market_signals")
    op.drop_table("market_signal_runs")
    op.drop_table("tender_questions")
    op.execute(f"delete from jobs where {_in('kind', (*ADDED_RUN_KINDS, 'market_signals'))}")
    op.execute(f"delete from tender_ai_runs where {_in('kind', ADDED_RUN_KINDS)}")
    op.execute("delete from tender_findings where kind = 'exposure'")
    _set_kinds(OLD_FINDING_KINDS, OLD_RUN_KINDS, OLD_BID_KINDS, OLD_JOB_KINDS)
    op.drop_column("tender_ai_runs", "unverified_count")
    op.drop_constraint("tender_findings_ai_note_citations_check", "tender_findings", type_="check")
    op.drop_column("tender_findings", "ai_note_at")
    op.drop_column("tender_findings", "ai_note_citations")
    op.drop_column("tender_findings", "ai_note")
