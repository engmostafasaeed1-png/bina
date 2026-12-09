"""overview: project status summaries, and the ``status_summary`` job kind

Revision ID: 0043_status_summaries
Revises: 0042_escrow_line_draw_unique

One row per requested AI status summary of a project: the request (``queued``, ``running``),
then the written result (``done``) or why there is none (``failed``, ``skipped``). The text is
two-language sections (``sections``) written from the figures stored beside it (``figures``);
``unmatched`` lists the numbers of the text that the figures do not hold and ``needs_review`` is
set when there are any. Deleting a project removes its summaries. The table is tenant-isolated
by row-level security; the runtime role gets select, insert, update and delete from the default
privileges of 0001.

``jobs.ref_id`` of a ``status_summary`` job is the summary id. The downgrade removes its jobs
and the kind, then drops the table.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0043_status_summaries"
down_revision: str | None = "0042_escrow_line_draw_unique"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_JOB_KINDS = (
    "extract_register",
    "read_letter",
    "draft_letter",
    "pmo_import",
    "pmo_propose_links",
    "tender_check",
    "bid_analysis",
    "tender_recommendation",
    "bid_pdf_extract",
    "tender_question",
    "bid_clarifications",
    "bid_risk_check",
    "outlier_explain",
    "market_signals",
    "agent_turn",
    "agent_review",
    "escrow_report",
    "escalation_suggest",
)
NEW_JOB_KINDS = (*OLD_JOB_KINDS, "status_summary")


def _set_job_kinds(kinds: tuple[str, ...]) -> None:
    op.drop_constraint("jobs_kind_check", "jobs", type_="check")
    values = ", ".join(repr(k) for k in kinds)
    op.create_check_constraint("jobs_kind_check", "jobs", f"kind in ({values})")


def upgrade() -> None:
    op.create_table(
        "project_status_summaries",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("requested_by", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("headline", sa.Text(), nullable=True),
        sa.Column("sections", postgresql.JSONB(), nullable=True),
        sa.Column("figures", postgresql.JSONB(), nullable=True),
        sa.Column(
            "unmatched",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("needs_review", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("provider", sa.Text(), nullable=True),
        sa.UniqueConstraint("tenant_id", "id", name="project_status_summaries_tenant_id_id_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            name="project_status_summaries_tenant_project_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(
            "status in ('queued','running','done','failed','skipped')",
            name="project_status_summaries_status_check",
        ),
    )
    op.create_index(
        "project_status_summaries_project_idx",
        "project_status_summaries",
        ["tenant_id", "project_id", sa.text("created_at desc")],
    )
    enable_tenant_rls("project_status_summaries")
    _set_job_kinds(NEW_JOB_KINDS)


def downgrade() -> None:
    op.execute("delete from jobs where kind = 'status_summary'")
    _set_job_kinds(OLD_JOB_KINDS)
    op.drop_table("project_status_summaries")
