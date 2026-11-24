"""letter drafts: AI-drafted notice letters and their edited versions, tenant-scoped

Revision ID: 0013
Revises: 0012

A draft belongs to a clock (composite key ``(tenant_id, clock_id)``) and goes with it. Each
generation and each edit is a new row with the next ``version`` of its (clock, language), so
old versions stay as the audit trail of what was drafted and changed. ``clause_ref`` and
``clause_title`` are copied from the clock's duty when the draft is requested, never from the
model. At most one draft per (clock, language) is ``generating`` at a time.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "letter_drafts",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("clock_id", sa.Uuid(), nullable=False),
        sa.Column("language", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="generating"),
        sa.Column("reference", sa.Text(), nullable=True),
        sa.Column("addressee", sa.Text(), nullable=True),
        sa.Column("subject", sa.Text(), nullable=True),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("clause_ref", sa.Text(), nullable=False),
        sa.Column("clause_title", sa.Text(), nullable=False),
        sa.Column(
            "citations",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("tenant_id", "id", name="letter_drafts_tenant_id_id_key"),
        sa.UniqueConstraint(
            "tenant_id",
            "clock_id",
            "language",
            "version",
            name="letter_drafts_clock_language_version_key",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "clock_id"],
            ["clocks.tenant_id", "clocks.id"],
            name="letter_drafts_tenant_clock_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint("language in ('ar','en')", name="letter_drafts_language_check"),
        sa.CheckConstraint(
            "status in ('generating','ready','failed')", name="letter_drafts_status_check"
        ),
        sa.CheckConstraint("version >= 1", name="letter_drafts_version_check"),
        # A ready draft has a subject and a body; a failed one says why.
        sa.CheckConstraint(
            "status <> 'ready' or (length(btrim(coalesce(subject, ''))) > 0 "
            "and length(btrim(coalesce(body, ''))) > 0)",
            name="letter_drafts_ready_check",
        ),
        sa.CheckConstraint(
            "status <> 'failed' or error_code is not null", name="letter_drafts_failed_check"
        ),
    )
    op.create_index("letter_drafts_clock_idx", "letter_drafts", ["tenant_id", "clock_id"])
    op.create_index(
        "letter_drafts_one_generating",
        "letter_drafts",
        ["tenant_id", "clock_id", "language"],
        unique=True,
        postgresql_where=sa.text("status = 'generating'"),
    )
    enable_tenant_rls("letter_drafts")


def downgrade() -> None:
    op.drop_table("letter_drafts")
