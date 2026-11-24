"""deadline clocks and their reminder steps, tenant-scoped

Revision ID: 0010
Revises: 0009

A clock reaches its contract, duty, event and parent clock through composite keys that carry
``(tenant_id, contract_id)``, so all of them share one contract and tenant. A clock starts only
from a confirmed event (``event_id``) or as a follow-on of another clock (``parent_clock_id``).

Deleting is refused rather than cascaded (ON DELETE RESTRICT) for everything a clock stands on:
a letter or event with a clock cannot be deleted (the letter -> event cascade of 0009 stops at
the clock), nor a duty, contract or signed copy under a clock. A clock never disappears without
a person's action. Reminder steps belong to their clock and go with it.

``reminder_steps`` keeps one row per (clock, generation, step); a start-date change or a reopen
starts a new generation, so a step is never sent twice within one schedule.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_unique_constraint(
        "possible_events_tenant_contract_id_key",
        "possible_events",
        ["tenant_id", "contract_id", "id"],
    )

    op.create_table(
        "clocks",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("contract_id", sa.Uuid(), nullable=False),
        sa.Column("duty_id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=True),
        sa.Column("parent_clock_id", sa.Uuid(), nullable=True),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("start_reason", sa.Text(), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=False),
        # The calculation behind due_date as computed then, so a later calendar change
        # (weekend, holidays) never rewrites what the user checked.
        sa.Column("explanation_en", sa.Text(), nullable=False),
        sa.Column("explanation_ar", sa.Text(), nullable=False),
        sa.Column("falls_on_non_working_day", sa.Boolean(), nullable=False),
        sa.Column("owner_user_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("sent_on", sa.Date(), nullable=True),
        sa.Column("signed_copy_document_id", sa.Uuid(), nullable=True),
        sa.Column("withdraw_reason", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("tenant_id", "id", name="clocks_tenant_id_id_key"),
        sa.UniqueConstraint("tenant_id", "contract_id", "id", name="clocks_tenant_contract_id_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "contract_id"],
            ["contracts.tenant_id", "contracts.id"],
            name="clocks_tenant_contract_fkey",
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "contract_id", "duty_id"],
            ["notice_duties.tenant_id", "notice_duties.contract_id", "notice_duties.id"],
            name="clocks_tenant_duty_fkey",
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "contract_id", "event_id"],
            ["possible_events.tenant_id", "possible_events.contract_id", "possible_events.id"],
            name="clocks_tenant_event_fkey",
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "contract_id", "parent_clock_id"],
            ["clocks.tenant_id", "clocks.contract_id", "clocks.id"],
            name="clocks_tenant_parent_fkey",
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "signed_copy_document_id"],
            ["documents.tenant_id", "documents.id"],
            name="clocks_tenant_signed_copy_fkey",
            ondelete="restrict",
        ),
        sa.CheckConstraint(
            "status in ('proposed','running','sent','withdrawn')", name="clocks_status_check"
        ),
        # Every clock comes from a confirmed event or from a parent clock marked sent.
        sa.CheckConstraint(
            "event_id is not null or parent_clock_id is not null", name="clocks_origin_check"
        ),
        sa.CheckConstraint("due_date > start_date", name="clocks_due_after_start_check"),
        sa.CheckConstraint("length(btrim(owner_user_id)) > 0", name="clocks_owner_check"),
        sa.CheckConstraint("length(btrim(start_reason)) > 0", name="clocks_start_reason_check"),
        sa.CheckConstraint(
            "(status = 'sent') = (sent_on is not null and signed_copy_document_id is not null)",
            name="clocks_sent_check",
        ),
        sa.CheckConstraint(
            "status <> 'withdrawn' or length(btrim(coalesce(withdraw_reason, ''))) > 0",
            name="clocks_withdraw_reason_check",
        ),
    )
    # One clock per confirmed event; one follow-on per (parent clock, duty).
    op.create_index(
        "clocks_one_per_event",
        "clocks",
        ["tenant_id", "event_id"],
        unique=True,
        postgresql_where=sa.text("event_id is not null"),
    )
    op.create_index(
        "clocks_one_follow_on_per_duty",
        "clocks",
        ["tenant_id", "parent_clock_id", "duty_id"],
        unique=True,
        postgresql_where=sa.text("parent_clock_id is not null"),
    )
    op.create_index(
        "clocks_open_due_idx",
        "clocks",
        ["tenant_id", "due_date"],
        postgresql_where=sa.text("status in ('proposed','running')"),
    )

    op.create_table(
        "reminder_steps",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("clock_id", sa.Uuid(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("step", sa.Text(), nullable=False),
        sa.Column("send_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "clock_id", "generation", "step", name="reminder_steps_clock_generation_step_key"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "clock_id"],
            ["clocks.tenant_id", "clocks.id"],
            name="reminder_steps_tenant_clock_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(
            "step in ('d14','d7','d3','d1','overdue','new_deadline')",
            name="reminder_steps_step_check",
        ),
        sa.CheckConstraint(
            "status in ('pending','sending','sent','skipped','cancelled','failed')",
            name="reminder_steps_status_check",
        ),
        sa.CheckConstraint("generation >= 1", name="reminder_steps_generation_check"),
        sa.CheckConstraint("attempts >= 0", name="reminder_steps_attempts_check"),
        # A step that does not go out says why; a sent step says when.
        sa.CheckConstraint(
            "status not in ('skipped','cancelled') or length(btrim(coalesce(reason, ''))) > 0",
            name="reminder_steps_reason_check",
        ),
        sa.CheckConstraint(
            "status <> 'sent' or sent_at is not null", name="reminder_steps_sent_check"
        ),
    )
    op.create_index("reminder_steps_clock_idx", "reminder_steps", ["tenant_id", "clock_id"])
    op.create_index(
        "reminder_steps_due_idx",
        "reminder_steps",
        ["send_at"],
        postgresql_where=sa.text("status in ('pending','sending','failed')"),
    )

    for table in ("clocks", "reminder_steps"):
        enable_tenant_rls(table)


def downgrade() -> None:
    op.drop_table("reminder_steps")
    op.drop_table("clocks")
    op.drop_constraint("possible_events_tenant_contract_id_key", "possible_events", type_="unique")
