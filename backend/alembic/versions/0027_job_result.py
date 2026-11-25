"""jobs.result: a short machine summary a run may leave behind

Revision ID: 0027
Revises: 0026

The link proposal job records here that its model step stopped at the per-job call budget
(``{"warning": "ai_budget_reached", "pairs_not_sent": n, "calls": n}``), so the links API can
say so after the job is done. A handler writes it for its own run only. It holds codes and
counts, never customer text. ``bina_app`` already holds update on ``jobs`` (0001's default
privileges, under the tenant policy), so no grant changes.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("result", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("jobs", "result")
