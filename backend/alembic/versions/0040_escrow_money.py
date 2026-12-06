"""escrow: units, buyer payments and bank statement lines

Revision ID: 0040_escrow_money
Revises: 0039_escrow_report_job

The money side of the off-plan escrow tracker, loaded by the escrow import (a units file, a
buyer payments file and a bank statement) and never typed in line by line.

No buyer personal data is stored here. A unit and a payment carry only the unit reference and an
optional opaque ``buyer_ref`` chosen by the developer; the uploaded file is deleted from object
storage once it is loaded. Payments and statement lines are keyed by ``line_key`` (a hash of
their values), so loading the same file again adds nothing; ``import_id`` is the import that
first loaded the row, and ``escrow_payment_imports`` / ``escrow_statement_line_imports`` list
every import that holds it, so undoing an import removes only what no other import holds. A
payment's kind is ``reservation``, ``instalment`` or ``refund`` (a refund is negative). A statement
line's amount is positive for money in and negative for money out (a line of money in keeps no
description: it names the payer); ``draw_id`` holds a draw the line was confirmed against.

Each table reaches its account through a composite key that carries ``tenant_id``; deleting the
account (with its project) removes them. The tables are tenant-isolated by row-level security;
the runtime role gets its rights from the default privileges of 0001. ``pmo_imports`` accepts the
source kind ``escrow``. The downgrade drops the tables and puts the old kinds back (escrow
imports are deleted first).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls

from alembic import op

revision: str = "0040_escrow_money"
down_revision: str | None = "0039_escrow_report_job"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = (
    "escrow_units",
    "escrow_payments",
    "escrow_statement_lines",
    "escrow_payment_imports",
    "escrow_statement_line_imports",
)
_OLD_KINDS = ("p6_xer", "p6_xml", "aconex", "unifier", "erp")
_SOURCE_KIND_CHECK = "pmo_imports_source_kind_check"


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _source_kinds(values: Sequence[str]) -> None:
    op.drop_constraint(_SOURCE_KIND_CHECK, "pmo_imports", type_="check")
    op.create_check_constraint(
        _SOURCE_KIND_CHECK, "pmo_imports", f"source_kind in ({_quoted(values)})"
    )


def _id() -> sa.Column[sa.Uuid]:
    return sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _stamps() -> list[sa.Column[sa.DateTime]]:
    return [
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
    ]


def _account_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", "account_id"],
        ["escrow_accounts.tenant_id", "escrow_accounts.id"],
        name=f"{table}_tenant_account_fkey",
        ondelete="cascade",
    )


def upgrade() -> None:
    op.create_table(
        "escrow_units",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("unit_ref", sa.Text(), nullable=False),
        sa.Column("wbs_code", sa.Text(), nullable=True),
        sa.Column("unit_type", sa.Text(), nullable=True),
        sa.Column("area_sqm", sa.Numeric(12, 2), nullable=True),
        sa.Column("price", sa.Numeric(20, 4), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="available"),
        sa.Column("sale_date", sa.Date(), nullable=True),
        sa.Column("buyer_ref", sa.Text(), nullable=True),
        # the latest import that held the unit, and the one that created it (an undo of an
        # import deletes the units it created that no later import holds)
        sa.Column("import_id", sa.Uuid(), nullable=True),
        sa.Column("created_import_id", sa.Uuid(), nullable=True),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "id", name="escrow_units_tenant_id_id_key"),
        sa.UniqueConstraint("account_id", "unit_ref", name="escrow_units_unit_ref_key"),
        _account_fk("escrow_units"),
        sa.CheckConstraint(
            "status in ('available','reserved','sold','cancelled')",
            name="escrow_units_status_check",
        ),
        sa.CheckConstraint("price >= 0", name="escrow_units_price_check"),
        sa.CheckConstraint("area_sqm is null or area_sqm >= 0", name="escrow_units_area_check"),
    )

    op.create_table(
        "escrow_payments",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("unit_ref", sa.Text(), nullable=False),
        sa.Column("paid_on", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("reference", sa.Text(), nullable=True),
        sa.Column("line_key", sa.Text(), nullable=False),
        sa.Column("import_id", sa.Uuid(), nullable=True),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "id", name="escrow_payments_tenant_id_id_key"),
        sa.UniqueConstraint("account_id", "line_key", name="escrow_payments_line_key_key"),
        _account_fk("escrow_payments"),
        sa.CheckConstraint(
            "kind in ('reservation','instalment','refund')", name="escrow_payments_kind_check"
        ),
        sa.CheckConstraint(
            "(kind = 'refund' and amount <= 0) or (kind <> 'refund' and amount >= 0)",
            name="escrow_payments_sign_check",
        ),
    )
    op.create_index("escrow_payments_unit_idx", "escrow_payments", ["account_id", "unit_ref"])

    op.create_table(
        "escrow_statement_lines",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("posted_on", sa.Date(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("balance", sa.Numeric(20, 4), nullable=True),
        sa.Column("line_key", sa.Text(), nullable=False),
        sa.Column("draw_id", sa.Uuid(), nullable=True),
        sa.Column("import_id", sa.Uuid(), nullable=True),
        # the row number in the source file: the order of lines of one day within an import
        sa.Column("line_no", sa.Integer(), nullable=True),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "id", name="escrow_statement_lines_tenant_id_id_key"),
        sa.UniqueConstraint("account_id", "line_key", name="escrow_statement_lines_line_key_key"),
        _account_fk("escrow_statement_lines"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "draw_id"],
            ["escrow_draws.tenant_id", "escrow_draws.id"],
            name="escrow_statement_lines_tenant_draw_fkey",
            deferrable=True,
            initially="DEFERRED",
        ),
    )
    op.create_index(
        "escrow_statement_lines_date_idx", "escrow_statement_lines", ["account_id", "posted_on"]
    )

    # which done imports hold each payment and statement line: an undo deletes a row only when
    # no other import still holds it
    for table, parent, column in (
        ("escrow_payment_imports", "escrow_payments", "payment_id"),
        ("escrow_statement_line_imports", "escrow_statement_lines", "line_id"),
    ):
        op.create_table(
            table,
            sa.Column("tenant_id", sa.Uuid(), nullable=False),
            sa.Column(column, sa.Uuid(), nullable=False),
            sa.Column("import_id", sa.Uuid(), nullable=False),
            *_stamps(),
            sa.PrimaryKeyConstraint(column, "import_id", name=f"{table}_pkey"),
            sa.ForeignKeyConstraint(
                ["tenant_id", column],
                [f"{parent}.tenant_id", f"{parent}.id"],
                name=f"{table}_tenant_row_fkey",
                ondelete="cascade",
            ),
            sa.ForeignKeyConstraint(
                ["tenant_id", "import_id"],
                ["pmo_imports.tenant_id", "pmo_imports.id"],
                name=f"{table}_tenant_import_fkey",
                ondelete="cascade",
            ),
        )
        op.create_index(f"{table}_import_idx", table, ["import_id"])

    for table in _TABLES:
        enable_tenant_rls(table)
    _source_kinds((*_OLD_KINDS, "escrow"))


def downgrade() -> None:
    op.execute("delete from pmo_imports where source_kind = 'escrow'")
    _source_kinds(_OLD_KINDS)
    for table in reversed(_TABLES):
        op.drop_table(table)
