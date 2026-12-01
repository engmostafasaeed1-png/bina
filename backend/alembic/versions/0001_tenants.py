"""tenants table, pgvector, and runtime-role grants

Revision ID: 0001
Revises:
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import ensure_vector_extension

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Superuser (dev, laptop): CREATE EXTENSION. Managed PostgreSQL without a superuser
    # (Huawei Cloud RDS): control_extension('create', 'vector'). Already there: nothing.
    ensure_vector_extension()
    op.create_table(
        "tenants",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("country", sa.Text(), nullable=False),
        sa.CheckConstraint("country in ('SA','AE','EG')", name="tenants_country_check"),
    )
    # bina_app (created by db/init/01-roles.sql) never owns tables: it only gets DML rights.
    op.execute("grant usage on schema public to bina_app")
    op.execute(
        "alter default privileges in schema public "
        "grant select, insert, update, delete on tables to bina_app"
    )
    op.execute("grant select, insert, update, delete on tenants to bina_app")


def downgrade() -> None:
    op.drop_table("tenants")
    op.execute(
        "alter default privileges in schema public "
        "revoke select, insert, update, delete on tables from bina_app"
    )
    op.execute("revoke usage on schema public from bina_app")
