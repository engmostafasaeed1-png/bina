"""PMO: ERP cost elements, dated budget/commitment snapshots, and cost lines in sets

Revision ID: 0024
Revises: 0023

``cost_elements`` is one WBS element, task or cost code of a project in one ERP system. A budget
or commitment export is a dated ``cost_snapshots`` row with its ``cost_snapshot_lines``; a newer
snapshot never edits an older one (the current one is the newest ``(as_of, created_at)`` per
project, system and kind). Actual costs, invoices and receipts are ``cost_lines`` in the
``cost_line_sets`` of the imports that brought them. A line keyed by its ERP id is superseded
(never changed) when the same id comes back with other values; a B1 period replaces the sets it
wholly contains. "Current" means ``superseded_at is null`` (a set: ``replaced_at is null``).

History is never deleted or edited: 0001's default privileges give ``bina_app`` every right on a
new table, so this migration revokes update and delete and grants update of just the columns
the loader fills after the rows are in: the snapshot counts, the element name, the replacement
of a set and the supersession of a line. Composite foreign keys keep every row inside its
tenant (and a line's element inside its project); every table is tenant-scoped by row-level
security.
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from helpers import enable_tenant_rls
from sqlalchemy.dialects.postgresql import ARRAY

from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

AMOUNT = sa.Numeric(20, 4)
TABLES = ("cost_elements", "cost_snapshots", "cost_snapshot_lines", "cost_line_sets", "cost_lines")
LINE_KINDS = ("actual_cost", "supplier_invoice", "customer_invoice", "receipt")
FLAGS = ("no_project_amount", "currency_mismatch")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} in ({', '.join(repr(v) for v in values)})"


def _id() -> sa.Column[Any]:
    return sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _created() -> sa.Column[Any]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    )


def _amounts() -> list[sa.Column[Any]]:
    """What a line shows: its texts, the two amounts with their currencies, and its flag."""
    return [
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("party", sa.Text(), nullable=True),
        sa.Column("amount_project", AMOUNT, nullable=True),
        sa.Column("project_currency", sa.Text(), nullable=True),
        sa.Column("amount_txn", AMOUNT, nullable=True),
        sa.Column("txn_currency", sa.Text(), nullable=True),
        sa.Column("flag", sa.Text(), nullable=True),
    ]


def _project_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", "project_id"],
        ["projects.tenant_id", "projects.id"],
        name=f"{table}_tenant_project_fkey",
        ondelete="cascade",
    )


def _import_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", "project_id", "import_id"],
        ["pmo_imports.tenant_id", "pmo_imports.project_id", "pmo_imports.id"],
        name=f"{table}_import_fkey",
        ondelete="cascade",
    )


def upgrade() -> None:
    op.create_table(
        "cost_elements",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("erp_system", sa.Text(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        _created(),
        sa.UniqueConstraint(
            "tenant_id", "project_id", "erp_system", "code", name="cost_elements_code_key"
        ),
        sa.UniqueConstraint("tenant_id", "id", name="cost_elements_tenant_id_id_key"),
        sa.UniqueConstraint(
            "tenant_id", "project_id", "id", name="cost_elements_tenant_project_id_key"
        ),
        _project_fk("cost_elements"),
    )

    op.create_table(
        "cost_snapshots",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("import_id", sa.Uuid(), nullable=False),
        sa.Column("erp_system", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("as_of", sa.Date(), nullable=False),
        sa.Column("line_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("left_out_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        _created(),
        sa.UniqueConstraint("tenant_id", "id", name="cost_snapshots_tenant_id_id_key"),
        sa.UniqueConstraint(
            "tenant_id", "project_id", "id", name="cost_snapshots_tenant_project_id_key"
        ),
        # One snapshot per import: a load that ran twice fails instead of doubling a snapshot.
        sa.UniqueConstraint("tenant_id", "import_id", name="cost_snapshots_import_key"),
        _project_fk("cost_snapshots"),
        _import_fk("cost_snapshots"),
        sa.CheckConstraint(_in("kind", ("budget", "commitment")), name="cost_snapshots_kind_check"),
    )
    op.create_index(
        "cost_snapshots_current_idx",
        "cost_snapshots",
        ["project_id", "erp_system", "kind", "as_of", "created_at"],
    )

    op.create_table(
        "cost_snapshot_lines",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("cost_element_id", sa.Uuid(), nullable=False),
        sa.Column("erp_ref", sa.Text(), nullable=True),
        sa.Column("budget_version", sa.Text(), nullable=True),
        *_amounts(),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id", "snapshot_id"],
            ["cost_snapshots.tenant_id", "cost_snapshots.project_id", "cost_snapshots.id"],
            name="cost_snapshot_lines_snapshot_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id", "cost_element_id"],
            ["cost_elements.tenant_id", "cost_elements.project_id", "cost_elements.id"],
            name="cost_snapshot_lines_element_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(_in("flag", FLAGS), name="cost_snapshot_lines_flag_check"),
    )
    op.create_index(
        "cost_snapshot_lines_element_idx", "cost_snapshot_lines", ["snapshot_id", "cost_element_id"]
    )

    op.create_table(
        "cost_line_sets",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("import_id", sa.Uuid(), nullable=False),
        sa.Column("erp_system", sa.Text(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("kinds", ARRAY(sa.Text()), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=True),
        sa.Column("period_end", sa.Date(), nullable=True),
        sa.Column("replaced_by_set_id", sa.Uuid(), nullable=True),
        sa.Column("replaced_at", sa.DateTime(timezone=True), nullable=True),
        _created(),
        sa.UniqueConstraint("tenant_id", "id", name="cost_line_sets_tenant_id_id_key"),
        sa.UniqueConstraint("tenant_id", "import_id", name="cost_line_sets_import_key"),
        _project_fk("cost_line_sets"),
        _import_fk("cost_line_sets"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "replaced_by_set_id"],
            ["cost_line_sets.tenant_id", "cost_line_sets.id"],
            name="cost_line_sets_replaced_by_fkey",
        ),
        sa.CheckConstraint(_in("mode", ("key", "period")), name="cost_line_sets_mode_check"),
        sa.CheckConstraint(
            "(mode = 'period') = (period_start is not null and period_end is not null)"
            " and (period_start is null or period_start <= period_end)",
            name="cost_line_sets_period_check",
        ),
        sa.CheckConstraint(
            "(replaced_at is null) = (replaced_by_set_id is null)",
            name="cost_line_sets_replaced_check",
        ),
    )
    op.create_index(
        "cost_line_sets_current_idx",
        "cost_line_sets",
        ["project_id", "erp_system", "period_start"],
        postgresql_where=sa.text("replaced_at is null and mode = 'period'"),
    )

    op.create_table(
        "cost_lines",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("set_id", sa.Uuid(), nullable=False),
        sa.Column("erp_system", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("erp_line_id", sa.Text(), nullable=True),
        sa.Column("row_hash", sa.Text(), nullable=False),
        sa.Column("cost_element_id", sa.Uuid(), nullable=False),
        sa.Column("posting_date", sa.Date(), nullable=False),
        sa.Column("document_ref", sa.Text(), nullable=True),
        *_amounts(),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("superseded_by", sa.Uuid(), nullable=True),
        sa.UniqueConstraint("tenant_id", "id", name="cost_lines_tenant_id_id_key"),
        _project_fk("cost_lines"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "set_id"],
            ["cost_line_sets.tenant_id", "cost_line_sets.id"],
            name="cost_lines_set_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id", "cost_element_id"],
            ["cost_elements.tenant_id", "cost_elements.project_id", "cost_elements.id"],
            name="cost_lines_element_fkey",
            ondelete="cascade",
        ),
        # The old line is superseded just before its successor is inserted (the unique index
        # below allows one current line per id), so the check waits for the commit.
        sa.ForeignKeyConstraint(
            ["tenant_id", "superseded_by"],
            ["cost_lines.tenant_id", "cost_lines.id"],
            name="cost_lines_superseded_by_fkey",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.CheckConstraint(_in("kind", LINE_KINDS), name="cost_lines_kind_check"),
        sa.CheckConstraint(_in("flag", FLAGS), name="cost_lines_flag_check"),
        sa.CheckConstraint(
            "superseded_by is null or superseded_at is not null",
            name="cost_lines_superseded_check",
        ),
    )
    op.create_index(
        "cost_lines_current_key",
        "cost_lines",
        ["tenant_id", "project_id", "erp_system", "kind", "erp_line_id"],
        unique=True,
        postgresql_where=sa.text("superseded_at is null and erp_line_id is not null"),
    )
    op.create_index(
        "cost_lines_element_idx",
        "cost_lines",
        ["cost_element_id", "kind", "posting_date"],
        postgresql_where=sa.text("superseded_at is null"),
    )
    op.create_index("cost_lines_set_idx", "cost_lines", ["set_id"])
    # Every foreign key needs an index on its referencing columns, or deleting a project (its
    # cascade) checks each deleted line by scanning all lines: hours for a million lines.
    op.create_index("cost_lines_superseded_by_idx", "cost_lines", ["tenant_id", "superseded_by"])
    op.create_index(
        "cost_lines_element_fk_idx", "cost_lines", ["tenant_id", "project_id", "cost_element_id"]
    )
    op.create_index(
        "cost_line_sets_replaced_by_idx", "cost_line_sets", ["tenant_id", "replaced_by_set_id"]
    )
    op.create_index(
        "cost_snapshot_lines_element_fk_idx",
        "cost_snapshot_lines",
        ["tenant_id", "project_id", "cost_element_id"],
    )

    for table in TABLES:
        enable_tenant_rls(table)
        # 0001's default privileges give bina_app every right; history is never changed.
        op.execute(f"revoke update, delete on {table} from bina_app")
    op.execute("grant update (name) on cost_elements to bina_app")
    op.execute("grant update (line_count, left_out_count) on cost_snapshots to bina_app")
    op.execute("grant update (replaced_by_set_id, replaced_at) on cost_line_sets to bina_app")
    op.execute("grant update (superseded_at, superseded_by) on cost_lines to bina_app")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
