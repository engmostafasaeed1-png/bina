"""The address an accuracy result was run against

Revision ID: 0033
Revises: 0032

``ai_eval_results`` gains ``base_url``: the provider's address when the run was recorded. The
accuracy gate counts a pass of an ``openai_compatible`` provider only while the provider still
has that address; a result without one (every row written before this migration) never counts
for such a provider, so it has to be evaluated again. ``claude`` providers are not gated.

Columns only: the table keeps its grants (the runtime role may still only select and insert)
and has no row-level security. The downgrade drops the column.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("ai_eval_results", sa.Column("base_url", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("ai_eval_results", "base_url")
