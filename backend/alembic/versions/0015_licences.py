"""licences: every accepted licence file of a tenant, and the latest date the server has seen

Revision ID: 0015
Revises: 0014

``file_text`` (the signed file as uploaded) is the source of truth; the other columns are copies
for querying. Every load verifies ``file_text`` again, so a row edited in the database is ignored.
Rows are append-only for the runtime role: insert and select, and update of ``activated_at``
only (set once when a renewal first takes effect). No delete is granted.

``licences_tenant_id_id_key`` lets later tables reference a licence with ``(tenant_id, id)``.
``licence_clock`` keeps the latest date seen per tenant, so setting the server clock back on
premise cannot reopen an expired licence.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls

from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "licences",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("licence_id", sa.Text(), nullable=False),
        sa.Column("key_id", sa.Text(), nullable=False),
        sa.Column("file_text", sa.Text(), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("ends_on", sa.Date(), nullable=False),
        sa.Column("seat_mode", sa.Text(), nullable=False),
        sa.Column("accepted_by", sa.Text(), nullable=False),
        sa.Column(
            "accepted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("tenant_id", "licence_id", name="licences_tenant_licence_id_key"),
        sa.UniqueConstraint("tenant_id", "id", name="licences_tenant_id_id_key"),
        sa.CheckConstraint("seat_mode in ('pooled','per_module')", name="licences_seat_mode_check"),
        sa.CheckConstraint("starts_on <= ends_on", name="licences_dates_check"),
    )
    op.create_index("licences_tenant_issued_idx", "licences", ["tenant_id", "issued_at"])
    enable_tenant_rls("licences")
    # 0001's default privileges give bina_app every right; a licence is never changed or removed.
    op.execute("revoke all on licences from bina_app")
    op.execute("grant select, insert on licences to bina_app")
    op.execute("grant update (activated_at) on licences to bina_app")

    op.create_table(
        "licence_clock",
        sa.Column("tenant_id", sa.Uuid(), primary_key=True),
        sa.Column("latest_seen", sa.Date(), nullable=False),
    )
    enable_tenant_rls("licence_clock")
    op.execute("revoke delete on licence_clock from bina_app")


def downgrade() -> None:
    op.drop_table("licence_clock")
    op.drop_table("licences")
