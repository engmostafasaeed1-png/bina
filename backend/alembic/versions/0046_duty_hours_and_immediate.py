"""Notice duties: periods in hours, and duties due immediately

Revision ID: 0046_duty_hours_and_immediate
Revises: 0045_status_summary_arabic_style

``notice_duties.period_unit`` may now be ``hours`` (a test notice "not less than 24 hours"
before, a reply "within 24 hours"). ``notice_duties.immediate`` marks a duty the contract says
to perform immediately or as soon as possible: it has no counted period, and a confirmed duty
needs either a period or ``immediate``. Existing rows are not immediate. A clock of an
immediate duty is due on its start date, so ``clocks.due_date`` may now equal ``start_date``.

The downgrade refuses while a confirmed duty uses hours or is immediate (it would break the
old check). Otherwise it clears the period of proposed or rejected duties in hours and drops
the column.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0046_duty_hours_and_immediate"
down_revision: str | None = "0045_status_summary_arabic_style"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "notice_duties"


def _replace_check(name: str, condition: str, table: str = _TABLE) -> None:
    op.drop_constraint(name, table, type_="check")
    op.create_check_constraint(name, table, condition)


def upgrade() -> None:
    op.add_column(
        _TABLE,
        sa.Column("immediate", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    _replace_check(
        "notice_duties_period_unit_check",
        "period_unit is null or period_unit in ('calendar_days','working_days','months','hours')",
    )
    op.create_check_constraint(
        "notice_duties_immediate_check", _TABLE, "not immediate or period_value is null"
    )
    _replace_check(
        "notice_duties_confirmed_period_check",
        "status <> 'confirmed' or immediate or (period_value is not null "
        "and (period_unit <> 'months' or month_calendar is not null))",
    )
    _replace_check("clocks_due_after_start_check", "due_date >= start_date", "clocks")


def downgrade() -> None:
    blocked = (
        op.get_bind()
        .execute(
            sa.text(
                f"select count(*) from {_TABLE} where status = 'confirmed' "
                "and (immediate or period_unit = 'hours')"
            )
        )
        .scalar_one()
    )
    if blocked:
        raise RuntimeError(
            f"{blocked} confirmed duties use hours or are immediate; decide them again first"
        )
    _replace_check("clocks_due_after_start_check", "due_date > start_date", "clocks")
    op.execute(
        sa.text(
            f"update {_TABLE} set period_value = null, period_unit = null "
            "where period_unit = 'hours'"
        )
    )
    _replace_check(
        "notice_duties_confirmed_period_check",
        "status <> 'confirmed' or (period_value is not null "
        "and (period_unit <> 'months' or month_calendar is not null))",
    )
    op.drop_constraint("notice_duties_immediate_check", _TABLE, type_="check")
    _replace_check(
        "notice_duties_period_unit_check",
        "period_unit is null or period_unit in ('calendar_days','working_days','months')",
    )
    op.drop_column(_TABLE, "immediate")
