"""signed copies: PDFs uploaded as the signed copy of a clock's notice, tenant-scoped

Revision ID: 0014
Revises: 0013

A signed copy is a document (Plan 01 intake) linked to the clock it was uploaded for, through
composite keys ``(tenant_id, clock_id)`` and ``(tenant_id, document_id)``. The link places the
document in the clock's project, so marking the clock sent accepts it, without filing it as a
letter (no letter row, no reading job). The link goes with its clock (like letter drafts);
deleting a linked document is refused (RESTRICT).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls

from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "signed_copies",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("clock_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("tenant_id", "id", name="signed_copies_tenant_id_id_key"),
        sa.UniqueConstraint(
            "tenant_id", "clock_id", "document_id", name="signed_copies_clock_document_key"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "clock_id"],
            ["clocks.tenant_id", "clocks.id"],
            name="signed_copies_tenant_clock_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="signed_copies_tenant_document_fkey",
            ondelete="restrict",
        ),
    )
    op.create_index("signed_copies_document_idx", "signed_copies", ["tenant_id", "document_id"])
    enable_tenant_rls("signed_copies")


def downgrade() -> None:
    op.drop_table("signed_copies")
