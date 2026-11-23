"""claim_due_reminders: the worker takes due reminder steps across tenants

Revision ID: 0012
Revises: 0011

The same pattern as ``claim_next_job`` (0007), for the same reason: ``reminder_steps`` has
FORCE row-level security, so a SECURITY DEFINER function owned by the table owner would see no
rows in production. The function is owned by the NOLOGIN role ``bina_queue``, which gets
SELECT, UPDATE on ``reminder_steps`` and a permissive ``reminder_claim`` policy
(``using (true)``). ``bina_app`` is not a member of ``bina_queue``; its own access stays
tenant-scoped, and the function is executable by ``bina_app`` only.

``claim_due_reminders(max_rows)`` hands back ids, tenant ids and the attempt count (the
worker's lease token) of up to ``max_rows`` steps that are ``pending`` and due, or ``sending``
with an expired lease, and leases them for 10 minutes. A reclaimed expired lease is marked
"resent after interruption": the worker that held it may have sent the email before it died,
and a duplicate beats a missed reminder. An expired lease on the 5th attempt is not tried a
6th time: it is marked ``failed`` with a reason, so the step is never silently dropped.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CLAIM_DUE_REMINDERS = """
create function claim_due_reminders(max_rows int)
returns table(id uuid, tenant_id uuid, attempts int)
language plpgsql
security definer
set search_path = public, pg_temp
as $$
#variable_conflict use_column
begin
  update reminder_steps as dead
     set status = 'failed', lease_until = null,
         reason = 'interrupted on the last attempt; it may not have been sent'
   where dead.status = 'sending' and dead.lease_until < now() and dead.attempts >= 5;

  return query
  update reminder_steps as r
     set status = 'sending',
         lease_until = now() + interval '10 minutes',
         attempts = r.attempts + 1,
         reason = case when r.status = 'sending' then 'resent after interruption'
                       else r.reason end
   where r.id in (
           select c.id from reminder_steps as c
            where (c.status = 'pending' and c.send_at <= now())
               or (c.status = 'sending' and c.lease_until < now())
            order by c.send_at
            limit greatest(max_rows, 0)
            for update skip locked)
  returning r.id, r.tenant_id, r.attempts;
end
$$
"""


def upgrade() -> None:
    op.execute("grant select, update on reminder_steps to bina_queue")
    op.execute(
        "create policy reminder_claim on reminder_steps for all to bina_queue "
        "using (true) with check (true)"
    )
    op.execute(CLAIM_DUE_REMINDERS)
    op.execute("alter function claim_due_reminders(int) owner to bina_queue")
    op.execute("revoke execute on function claim_due_reminders(int) from public")
    op.execute("grant execute on function claim_due_reminders(int) to bina_app")


def downgrade() -> None:
    op.execute("drop function claim_due_reminders(int)")
    op.execute("drop policy reminder_claim on reminder_steps")
    op.execute("revoke select, update on reminder_steps from bina_queue")
