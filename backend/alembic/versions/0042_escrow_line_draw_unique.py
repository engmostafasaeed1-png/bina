"""escrow: a draw is matched to one bank statement line at most

Revision ID: 0042_escrow_line_draw_unique
Revises: 0041_price_escalation

A partial unique index on ``escrow_statement_lines.draw_id`` (lines with a draw only). The API
already refuses a second line for a draw (409 ``draw_already_matched``, under the account lock);
the index makes the database hold it too. The upgrade stops with a message, and changes nothing,
if two lines already share a draw: clear one of them first.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0042_escrow_line_draw_unique"
down_revision: str | None = "0041_price_escalation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        do $$
        begin
            if exists (
                select 1 from escrow_statement_lines
                where draw_id is not null
                group by draw_id having count(*) > 1
            ) then
                raise exception 'two escrow statement lines are matched to the same draw: '
                    'clear one of them, then upgrade again';
            end if;
        end $$
        """
    )
    op.create_index(
        "uq_escrow_statement_lines_draw",
        "escrow_statement_lines",
        ["draw_id"],
        unique=True,
        postgresql_where="draw_id is not null",
    )


def downgrade() -> None:
    op.drop_index("uq_escrow_statement_lines_draw", table_name="escrow_statement_lines")
