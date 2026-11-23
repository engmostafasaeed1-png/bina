"""tenant work-calendar settings and holidays, tenant-scoped

Revision ID: 0011
Revises: 0010

One optional ``tenant_settings`` row per tenant: its time zone, weekend and letterhead object
key. A tenant without a row has the defaults (Asia/Riyadh, Friday-Saturday weekend, no
letterhead). Weekend days are 0-6 with 0 = Sunday (5, 6 = Friday, Saturday). Holidays are one
row per (tenant, day). Changing either never recomputes an existing clock: a clock stores its
own due-date calculation (0010).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tenant_settings",
        sa.Column("tenant_id", sa.Uuid(), primary_key=True),
        sa.Column("timezone", sa.Text(), nullable=False, server_default=sa.text("'Asia/Riyadh'")),
        sa.Column(
            "weekend",
            postgresql.ARRAY(sa.Integer()),
            nullable=False,
            server_default=sa.text("'{5,6}'"),
        ),
        sa.Column("letterhead_key", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "weekend <@ array[0, 1, 2, 3, 4, 5, 6] and cardinality(weekend) < 7 "
            "and array_position(weekend, null) is null",
            name="tenant_settings_weekend_check",
        ),
        sa.CheckConstraint("btrim(timezone) <> ''", name="tenant_settings_timezone_check"),
    )
    enable_tenant_rls("tenant_settings")

    op.create_table(
        "tenant_holidays",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "day"),
        sa.CheckConstraint(
            "btrim(name) <> '' and name = btrim(name)", name="tenant_holidays_name_check"
        ),
    )
    enable_tenant_rls("tenant_holidays")


def downgrade() -> None:
    op.drop_table("tenant_holidays")
    op.drop_table("tenant_settings")
