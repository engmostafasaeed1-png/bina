"""PMO: the remembered column mapping per tenant and profile

Revision ID: 0020
Revises: 0019

A tenant confirms the column mapping of a profile once; ``pmo_mappings`` keeps it so the next
file with the same headers needs no question. The key is ``(tenant_id, profile_key)``: a mapping
is per tenant, not per project. ``mapping`` is canonical field -> file header (null: not in the
file); ``value_maps`` is the tenant's own enum value maps.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "pmo_mappings",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("profile_key", sa.Text(), nullable=False),
        sa.Column("mapping", JSONB(), nullable=False),
        sa.Column("value_maps", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("confirmed_by", sa.Text(), nullable=False),
        sa.Column(
            "confirmed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("tenant_id", "profile_key", name="pmo_mappings_pkey"),
    )
    enable_tenant_rls("pmo_mappings")


def downgrade() -> None:
    op.drop_table("pmo_mappings")
