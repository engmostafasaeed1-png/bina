"""append-only, tenant-scoped audit log

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "audit_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column("actor_id", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("target_type", sa.Text(), nullable=False),
        sa.Column("target_id", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("data", sa.dialects.postgresql.JSONB(), nullable=True),
        sa.CheckConstraint(
            "outcome in ('ok','failed','refused')", name="audit_events_outcome_check"
        ),
    )
    op.create_index("audit_events_tenant_at_idx", "audit_events", ["tenant_id", "at"])
    enable_tenant_rls("audit_events")
    # 0001's default privileges give bina_app UPDATE/DELETE on every new table; the log is
    # append-only, so take them back and keep only INSERT + SELECT (plus the id sequence).
    op.execute("revoke all on audit_events from bina_app")
    op.execute("grant select, insert on audit_events to bina_app")
    op.execute("grant usage on sequence audit_events_id_seq to bina_app")


def downgrade() -> None:
    op.drop_table("audit_events")
