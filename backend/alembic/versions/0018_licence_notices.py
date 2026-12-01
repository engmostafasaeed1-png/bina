"""licence_notices: which expiry warning emails of a licence were sent, and licence_tenants()

Revision ID: 0018
Revises: 0017

One row per (licence row, step), so each step is recorded once. ``sending`` is a claim: the
worker commits it before it sends the email (no transaction is open during SMTP) and then marks
it ``sent``; a send that definitely failed deletes the claim so the next run retries. The claim
holds a 10 minute lease (``lease_until``, as in 0012): a claim still ``sending`` after that was
interrupted, and the next run takes it again and resends it ("a duplicate beats a missed
warning"). ``skipped`` marks a step that a later one replaced, or that a renewal made pointless.

The composite foreign key to ``licences (tenant_id, id)`` uses the unique key from 0015. There is
no foreign key to ``tenants``, as for every other table of the notices and licensing code.

``licence_tenants()`` follows the ``claim_next_job`` pattern (0007): ``licences`` has FORCE row
level security, so a SECURITY DEFINER function owned by the table owner would see no rows. It is
owned by the NOLOGIN role ``bina_licence_scan``, which has only SELECT on ``licences`` and a
permissive policy. ``bina_app`` is not a member; it may only execute the function, which returns
the distinct tenant ids that have a licence so the worker knows whose warnings to check.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls

from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STEPS = ("d30", "d14", "d7", "d0", "grace_start", "grace_end")

LICENCE_TENANTS = """
create function licence_tenants()
returns setof uuid
language sql
stable
security definer
set search_path = public, pg_temp
as $$
  select distinct tenant_id from licences
$$
"""


def upgrade() -> None:
    op.create_table(
        "licence_notices",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("licence_row_id", sa.Uuid(), nullable=False),
        sa.Column("step", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id", "licence_row_id"],
            ["licences.tenant_id", "licences.id"],
            name="licence_notices_licence_fk",
        ),
        sa.UniqueConstraint("licence_row_id", "step", name="licence_notices_licence_step_key"),
        sa.CheckConstraint(
            "step in (" + ", ".join(f"'{s}'" for s in STEPS) + ")",
            name="licence_notices_step_check",
        ),
        sa.CheckConstraint(
            "status in ('sending','sent','skipped')", name="licence_notices_status_check"
        ),
    )
    enable_tenant_rls("licence_notices")

    op.execute(
        "do $$ begin "
        "if not exists (select from pg_roles where rolname = 'bina_licence_scan') then "
        "create role bina_licence_scan nologin nosuperuser nobypassrls nocreatedb nocreaterole; "
        "end if; end $$"
    )
    op.execute("grant usage on schema public to bina_licence_scan")
    op.execute("grant select on licences to bina_licence_scan")
    op.execute(
        "create policy licence_scan on licences for select to bina_licence_scan using (true)"
    )
    op.execute(LICENCE_TENANTS)
    # Revoke and grant while the migration role still owns the function: on RDS that role is
    # not a superuser and holds the new owner role without INHERIT, so after the ownership
    # change both would silently do nothing (a WARNING only). ALTER OWNER keeps the ACL.
    op.execute("revoke execute on function licence_tenants() from public")
    op.execute("grant execute on function licence_tenants() to bina_app")
    op.execute("alter function licence_tenants() owner to bina_licence_scan")


def downgrade() -> None:
    op.execute("drop function licence_tenants()")
    op.execute("drop policy licence_scan on licences")
    op.execute("revoke select on licences from bina_licence_scan")
    op.execute("revoke usage on schema public from bina_licence_scan")
    op.drop_table("licence_notices")
    # The role stays: it is cluster-wide and may own objects in other databases.
