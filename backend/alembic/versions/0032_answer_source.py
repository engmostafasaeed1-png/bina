"""Where an AI answer came from: the provider and how its citations were checked

Revision ID: 0032
Revises: 0031

The question, the register read, the letter read and the draft each record ``ai_provider``
(the provider's display name, as the router put it on the result) and ``ai_verification``
(``native``: the provider's own document citations; ``quotes``: each quoted passage found in
the page text). Both are null on rows written before this migration and on failed results.

These are tenant tables with row-level security: columns are added only. No policy changes,
and 0001's default privileges already cover the new columns, so no grant changes either.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("questions", "registers", "letters", "letter_drafts")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("ai_provider", sa.Text(), nullable=True))
        op.add_column(table, sa.Column("ai_verification", sa.Text(), nullable=True))
        op.create_check_constraint(
            f"{table}_ai_verification_check",
            table,
            "ai_verification is null or ai_verification in ('native', 'quotes')",
        )


def downgrade() -> None:
    for table in TABLES:
        op.drop_constraint(f"{table}_ai_verification_check", table, type_="check")
        op.drop_column(table, "ai_verification")
        op.drop_column(table, "ai_provider")
