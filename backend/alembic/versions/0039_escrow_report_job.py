"""jobs: the ``escrow_report`` kind (the optional AI progress report of an escrow draw)

Revision ID: 0039_escrow_report_job
Revises: 0038_escrow

``jobs.ref_id`` of an ``escrow_report`` job is the draw id. The downgrade removes its jobs and
the kind.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0039_escrow_report_job"
down_revision: str | None = "0038_escrow"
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
)
NEW_JOB_KINDS = (*OLD_JOB_KINDS, "escrow_report")


def _set_job_kinds(kinds: tuple[str, ...]) -> None:
    op.drop_constraint("jobs_kind_check", "jobs", type_="check")
    values = ", ".join(repr(k) for k in kinds)
    op.create_check_constraint("jobs_kind_check", "jobs", f"kind in ({values})")


def upgrade() -> None:
    _set_job_kinds(NEW_JOB_KINDS)


def downgrade() -> None:
    op.execute("delete from jobs where kind = 'escrow_report'")
    _set_job_kinds(OLD_JOB_KINDS)
