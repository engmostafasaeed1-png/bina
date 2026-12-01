"""jobs: the database job queue, tenant-scoped, claimed across tenants by the worker

Revision ID: 0007
Revises: 0006

Claiming across tenants without opening up the rows:

* ``jobs`` has the usual ``tenant_isolation`` policy (ENABLE + FORCE), so ``bina_app`` sees and
  changes only the current tenant's jobs. ``complete``/``fail`` run in the job's tenant scope.
* FORCE applies to the table owner too, and in production the owner is not a superuser, so a
  SECURITY DEFINER function owned by ``bina`` would see no rows. Instead the function is owned
  by ``bina_queue``: a NOLOGIN role with only SELECT, UPDATE on ``jobs`` and a permissive
  ``queue_claim`` policy (``using (true)``). Permissive policies are OR'ed per role, and
  ``bina_app`` is not a member of ``bina_queue``, so its own access stays tenant-scoped.
* ``claim_next_job`` is executable by ``bina_app`` only (not PUBLIC), pins ``search_path`` and
  returns ids, kind and attempt count; no customer content leaves row-level security.

Creating ``bina_queue`` and handing it the function needs a migration role that may create
roles and SET ROLE to it (superuser in dev; CREATEROLE plus membership in production).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = ("extract_register", "read_letter", "draft_letter")

CLAIM_NEXT_JOB = """
create function claim_next_job(kinds text[])
returns table(id uuid, tenant_id uuid, kind text, ref_id uuid, attempts int)
language plpgsql
security definer
set search_path = public, pg_temp
as $$
#variable_conflict use_column
begin
  -- A worker that died on its last attempt leaves an expired lease; do not run a 6th time.
  update jobs as dead
     set status = 'failed', lease_until = null, updated_at = now(),
         last_error = 'LeaseExpired: the worker did not finish within the lease'
   where dead.status = 'running' and dead.lease_until < now()
     and dead.attempts >= 5 and dead.kind = any(kinds);

  return query
  update jobs as j
     set status = 'running',
         lease_until = now() + interval '15 minutes',
         attempts = j.attempts + 1,
         updated_at = now()
   where j.id = (
           select c.id from jobs as c
            where c.kind = any(kinds)
              and ((c.status = 'queued' and c.run_after <= now())
                or (c.status = 'running' and c.lease_until < now()))
            order by c.run_after
            limit 1
            for update skip locked)
  returning j.id, j.tenant_id, j.kind, j.ref_id, j.attempts;
end
$$
"""


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("ref_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="queued"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "run_after", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "status in ('queued','running','done','failed')", name="jobs_status_check"
        ),
        sa.CheckConstraint(
            "kind in (" + ", ".join(f"'{k}'" for k in KINDS) + ")", name="jobs_kind_check"
        ),
    )
    op.create_index(
        "jobs_claimable_idx",
        "jobs",
        ["run_after"],
        postgresql_where=sa.text("status in ('queued','running')"),
    )
    enable_tenant_rls("jobs")

    op.execute(
        "do $$ begin "
        "if not exists (select from pg_roles where rolname = 'bina_queue') then "
        "create role bina_queue nologin nosuperuser nobypassrls nocreatedb nocreaterole; "
        "end if; end $$"
    )
    op.execute("grant usage on schema public to bina_queue")
    op.execute("grant select, update on jobs to bina_queue")
    op.execute(
        "create policy queue_claim on jobs for all to bina_queue using (true) with check (true)"
    )

    op.execute(CLAIM_NEXT_JOB)
    # Revoke and grant while the migration role still owns the function: on RDS that role is
    # not a superuser and holds the new owner role without INHERIT, so after the ownership
    # change both would silently do nothing (a WARNING only). ALTER OWNER keeps the ACL.
    op.execute("revoke execute on function claim_next_job(text[]) from public")
    op.execute("grant execute on function claim_next_job(text[]) to bina_app")
    op.execute("alter function claim_next_job(text[]) owner to bina_queue")


def downgrade() -> None:
    op.execute("drop function claim_next_job(text[])")
    op.drop_table("jobs")
    op.execute("revoke usage on schema public from bina_queue")
    # The role stays: it is cluster-wide and may own objects in other databases.
