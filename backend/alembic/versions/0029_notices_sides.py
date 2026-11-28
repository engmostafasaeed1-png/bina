"""Notices on both sides of the contract: whose a duty is, watching clocks, their notices

Revision ID: 0029
Revises: 0028

A duty says whose it is (``owed_by``: ``us`` or ``other_side``) and, when the contract says,
which party owes it (``owing_party``). A register remembers the contract role it was read for
(``read_for_role``). Every existing row keeps today's meaning by the defaults: duties are ours
and registers were read for the contractor.

A clock of the other side's duty is a *watching* clock. When their notice arrives the clock
becomes ``received``, with the date (``received_on``) and the letter and event it came through.
A received clock may have no start yet (no triggering event known), so the start, due date and
its calculation become nullable for clocks with a received date only (a withdrawn one keeps
it), and are null or set together. The received letter and event references are composite
keys carrying ``(tenant_id, contract_id)`` with ON DELETE RESTRICT, as every clock reference
in 0010. Whose a clock is comes from its duty; it is not copied.

The other side's notice is a new event kind, ``other_side_notice``.

0001's default privileges already cover the new columns, so no grant changes. The downgrade
refuses while any row uses a value the old schema cannot hold.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PARTIES = ("contractor", "employer", "engineer", "either", "board")
ROLES = ("contractor", "employer", "employer_agent")
CLOCK_STATUSES = ("proposed", "running", "sent", "withdrawn")
EVENT_KINDS = ("trigger", "received_notice")
NULLABLE_FOR_RECEIVED = (
    "start_date",
    "due_date",
    "explanation_en",
    "explanation_ar",
    "falls_on_non_working_day",
)


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def upgrade() -> None:
    op.add_column(
        "notice_duties",
        sa.Column("owed_by", sa.Text(), nullable=False, server_default="us"),
    )
    op.add_column("notice_duties", sa.Column("owing_party", sa.Text(), nullable=True))
    op.create_check_constraint(
        "notice_duties_owed_by_check", "notice_duties", "owed_by in ('us', 'other_side')"
    )
    op.create_check_constraint(
        "notice_duties_owing_party_check",
        "notice_duties",
        f"owing_party is null or owing_party in ({_quoted(PARTIES)})",
    )

    op.add_column(
        "registers",
        sa.Column("read_for_role", sa.Text(), nullable=False, server_default="contractor"),
    )
    op.create_check_constraint(
        "registers_read_for_role_check", "registers", f"read_for_role in ({_quoted(ROLES)})"
    )

    op.add_column("clocks", sa.Column("received_on", sa.Date(), nullable=True))
    op.add_column("clocks", sa.Column("received_letter_id", sa.Uuid(), nullable=True))
    op.add_column("clocks", sa.Column("received_event_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "clocks_tenant_received_letter_fkey",
        "clocks",
        "letters",
        ["tenant_id", "contract_id", "received_letter_id"],
        ["tenant_id", "contract_id", "id"],
        ondelete="restrict",
    )
    op.create_foreign_key(
        "clocks_tenant_received_event_fkey",
        "clocks",
        "possible_events",
        ["tenant_id", "contract_id", "received_event_id"],
        ["tenant_id", "contract_id", "id"],
        ondelete="restrict",
    )
    # One event records the receipt of one clock.
    op.create_index(
        "clocks_one_per_received_event",
        "clocks",
        ["tenant_id", "received_event_id"],
        unique=True,
        postgresql_where=sa.text("received_event_id is not null"),
    )

    op.drop_constraint("clocks_status_check", "clocks")
    op.create_check_constraint(
        "clocks_status_check",
        "clocks",
        f"status in ({_quoted((*CLOCK_STATUSES, 'received'))})",
    )
    for column in NULLABLE_FOR_RECEIVED:
        op.alter_column("clocks", column, nullable=True)
    # Only a clock whose notice was received may lack its start (their notice came before any
    # start was known); it keeps that once withdrawn.
    op.create_check_constraint(
        "clocks_start_known_check", "clocks", "start_date is not null or received_on is not null"
    )
    # The start, the due date and its calculation are known together or not at all.
    op.create_check_constraint(
        "clocks_due_with_start_check",
        "clocks",
        "(start_date is null) = (due_date is null) "
        "and (due_date is null) = (explanation_en is null) "
        "and (explanation_en is null) = (explanation_ar is null) "
        "and (due_date is null) = (falls_on_non_working_day is null)",
    )
    # A received clock says when it was received.
    op.create_check_constraint(
        "clocks_received_check", "clocks", "status <> 'received' or received_on is not null"
    )

    op.drop_constraint("possible_events_kind_check", "possible_events")
    op.create_check_constraint(
        "possible_events_kind_check",
        "possible_events",
        f"kind in ({_quoted((*EVENT_KINDS, 'other_side_notice'))})",
    )


# Rows the old schema cannot hold; the downgrade stops while any exists.
_BLOCKERS = {
    "clocks received or watching a notice": (
        "select contract_id from clocks where status = 'received' or start_date is null "
        "or received_on is not null or received_letter_id is not null "
        "or received_event_id is not null"
    ),
    "events of the other side's notices": (
        "select contract_id from possible_events where kind = 'other_side_notice'"
    ),
    "duties of the other side or with an owing party": (
        "select contract_id from notice_duties where owed_by <> 'us' or owing_party is not null"
    ),
    "registers read for another role than the contractor": (
        "select contract_id from registers where read_for_role <> 'contractor'"
    ),
}


def downgrade() -> None:
    connection = op.get_bind()
    found = [
        what
        for what, query in _BLOCKERS.items()
        if connection.execute(sa.text(f"select exists ({query})")).scalar()
    ]
    if found:
        raise RuntimeError(
            "Cannot downgrade 0029: these rows use values the old schema cannot hold: "
            + "; ".join(found)
            + "."
        )

    op.drop_constraint("possible_events_kind_check", "possible_events")
    op.create_check_constraint(
        "possible_events_kind_check", "possible_events", f"kind in ({_quoted(EVENT_KINDS)})"
    )

    op.drop_constraint("clocks_received_check", "clocks")
    op.drop_constraint("clocks_due_with_start_check", "clocks")
    op.drop_constraint("clocks_start_known_check", "clocks")
    for column in NULLABLE_FOR_RECEIVED:
        op.alter_column("clocks", column, nullable=False)
    op.drop_constraint("clocks_status_check", "clocks")
    op.create_check_constraint(
        "clocks_status_check", "clocks", f"status in ({_quoted(CLOCK_STATUSES)})"
    )
    op.drop_index("clocks_one_per_received_event", table_name="clocks")
    op.drop_constraint("clocks_tenant_received_event_fkey", "clocks", type_="foreignkey")
    op.drop_constraint("clocks_tenant_received_letter_fkey", "clocks", type_="foreignkey")
    op.drop_column("clocks", "received_event_id")
    op.drop_column("clocks", "received_letter_id")
    op.drop_column("clocks", "received_on")

    op.drop_constraint("registers_read_for_role_check", "registers")
    op.drop_column("registers", "read_for_role")

    op.drop_constraint("notice_duties_owing_party_check", "notice_duties")
    op.drop_constraint("notice_duties_owed_by_check", "notice_duties")
    op.drop_column("notice_duties", "owing_party")
    op.drop_column("notice_duties", "owed_by")
