"""jobs: a ``skipped`` status and a ``skip_reason`` for AI jobs of an unlicensed module

Revision ID: 0017
Revises: 0016

The worker ends a job as ``skipped`` (never retried) when the tenant's licence does not include
the job's module or is read-only; ``skip_reason`` holds the licence code.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("skip_reason", sa.Text(), nullable=True))
    op.drop_constraint("jobs_status_check", "jobs", type_="check")
    op.create_check_constraint(
        "jobs_status_check", "jobs", "status in ('queued','running','done','failed','skipped')"
    )


def downgrade() -> None:
    # A skipped job was never run: it goes back to ``failed`` so the old check holds.
    op.execute("update jobs set status = 'failed' where status = 'skipped'")
    op.drop_constraint("jobs_status_check", "jobs", type_="check")
    op.create_check_constraint(
        "jobs_status_check", "jobs", "status in ('queued','running','done','failed')"
    )
    op.drop_column("jobs", "skip_reason")
