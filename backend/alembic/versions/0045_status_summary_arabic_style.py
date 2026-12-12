"""Status summaries: the style of their Arabic text

Revision ID: 0045_status_summary_arabic_style
Revises: 0044_pmo_agent

``project_status_summaries.arabic_style`` is how the Arabic of a summary is written: ``msa``
(Modern Standard Arabic, as before), ``saudi`` or ``egyptian``. Existing rows are ``msa``. The
downgrade drops the column.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0045_status_summary_arabic_style"
down_revision: str | None = "0044_pmo_agent"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "project_status_summaries",
        sa.Column("arabic_style", sa.Text(), nullable=False, server_default="msa"),
    )
    op.create_check_constraint(
        "project_status_summaries_arabic_style_check",
        "project_status_summaries",
        "arabic_style in ('msa', 'saudi', 'egyptian')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "project_status_summaries_arabic_style_check", "project_status_summaries", type_="check"
    )
    op.drop_column("project_status_summaries", "arabic_style")
