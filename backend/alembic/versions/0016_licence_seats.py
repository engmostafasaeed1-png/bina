"""licence_seats: who holds a seat, in a module (per_module) or in the shared pool (pooled)

Revision ID: 0016
Revises: 0015

``seat_key`` is a catalogue module key or ``'pooled'``. Seats are never removed by a renewal
(only an admin frees one), so rows for a module a licence no longer names stay and count again
if it returns. ``user_id`` is the identity provider's user id; it is not a foreign key because
the directory lives outside the database.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls

from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "licence_seats",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("seat_key", sa.Text(), nullable=False),
        sa.Column(
            "assigned_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("assigned_by", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "user_id", "seat_key"),
    )
    op.create_index("licence_seats_tenant_key_idx", "licence_seats", ["tenant_id", "seat_key"])
    enable_tenant_rls("licence_seats")


def downgrade() -> None:
    op.drop_table("licence_seats")
