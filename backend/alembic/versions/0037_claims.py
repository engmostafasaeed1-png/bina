"""claims: the other side's notice on a developer project, and the event's claimed values

Revision ID: 0037_claims
Revises: 0036_tender_agent

A claim is opened when a person confirms an ``other_side_notice`` event on an employer or
employer_agent project. It is a thin record over the notices clocks: one per confirmed event
(``notice_event_id`` is unique), pointing at the clock that received the notice. It reaches its
project, contract, event and clock through composite keys that carry ``tenant_id`` (and
``contract_id``), so all of them share one contract and tenant.

Deleting is refused rather than cascaded (ON DELETE RESTRICT) for everything a claim stands on,
as for clocks (0010): a claim never disappears without a person's action.

``possible_events`` gains what the other side's letter claims: ``claimed_days`` (null when not
stated) and ``activity_codes`` (empty when none are named).

The runtime role gets select, insert, update and delete from the default privileges of 0001;
the table is tenant-isolated by row-level security. The downgrade drops the table and columns.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0037_claims"
down_revision: str | None = "0036_tender_agent"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("possible_events", sa.Column("claimed_days", sa.Integer(), nullable=True))
    op.add_column(
        "possible_events",
        sa.Column(
            "activity_codes",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
    )
    op.create_check_constraint(
        "possible_events_claimed_days_check",
        "possible_events",
        "claimed_days is null or claimed_days >= 0",
    )

    op.create_table(
        "claims",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("contract_id", sa.Uuid(), nullable=False),
        sa.Column("notice_event_id", sa.Uuid(), nullable=False),
        sa.Column("received_clock_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("claimed_days", sa.Integer(), nullable=True),
        sa.Column("claimed_amount", sa.Numeric(), nullable=True),
        sa.Column("currency", sa.Text(), nullable=True),
        sa.Column(
            "activity_codes",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("status", sa.Text(), nullable=False, server_default="open"),
        sa.Column("created_by", sa.Text(), nullable=False),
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
        sa.UniqueConstraint("tenant_id", "id", name="claims_tenant_id_id_key"),
        sa.UniqueConstraint("notice_event_id", name="claims_notice_event_id_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id", "contract_id"],
            ["contracts.tenant_id", "contracts.project_id", "contracts.id"],
            name="claims_tenant_contract_fkey",
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "contract_id", "notice_event_id"],
            ["possible_events.tenant_id", "possible_events.contract_id", "possible_events.id"],
            name="claims_tenant_event_fkey",
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "contract_id", "received_clock_id"],
            ["clocks.tenant_id", "clocks.contract_id", "clocks.id"],
            name="claims_tenant_clock_fkey",
            ondelete="restrict",
        ),
        sa.CheckConstraint(
            "status in ('open','under_review','responded','closed')", name="claims_status_check"
        ),
        sa.CheckConstraint("length(btrim(title)) > 0", name="claims_title_check"),
        sa.CheckConstraint(
            "claimed_days is null or claimed_days >= 0", name="claims_claimed_days_check"
        ),
        sa.CheckConstraint(
            "claimed_amount is null or claimed_amount >= 0", name="claims_claimed_amount_check"
        ),
    )
    op.create_index("claims_project_idx", "claims", ["tenant_id", "project_id"])
    op.create_index("claims_clock_idx", "claims", ["tenant_id", "received_clock_id"])

    enable_tenant_rls("claims")


def downgrade() -> None:
    op.drop_table("claims")
    op.drop_constraint("possible_events_claimed_days_check", "possible_events", type_="check")
    op.drop_column("possible_events", "activity_codes")
    op.drop_column("possible_events", "claimed_days")
