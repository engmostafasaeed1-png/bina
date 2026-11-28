"""PMO: Unifier business-process records

Revision ID: 0023
Revises: 0022

``unifier_records`` is one record of a Unifier business process (a change order, a variation, an
RFI ...) of a project, keyed by its business-process type and normalised record number. A
re-imported export updates a record in place (``last_import_id`` names the import that last
changed it). ``aconex_mail_ref`` is the normalised number of an Aconex mail the record names, and
``references`` the other numbers it cites. Composite foreign keys keep every row inside its
tenant. The table is tenant-scoped by row-level security.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls

from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CATEGORIES = ("change_order", "variation", "rfi", "other")


def upgrade() -> None:
    op.create_table(
        "unifier_records",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("bp_type", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("record_number", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("status_raw", sa.Text(), nullable=True),
        sa.Column("created_on", sa.Date(), nullable=True),
        sa.Column("due_on", sa.Date(), nullable=True),
        sa.Column("amount", sa.Numeric(20, 4), nullable=True),
        sa.Column("approved_amount", sa.Numeric(20, 4), nullable=True),
        sa.Column("currency", sa.Text(), nullable=True),
        sa.Column("cost_code", sa.Text(), nullable=True),
        sa.Column(
            "references",
            sa.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("aconex_mail_ref", sa.Text(), nullable=True),
        sa.Column("first_import_id", sa.Uuid(), nullable=False),
        sa.Column("last_import_id", sa.Uuid(), nullable=False),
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
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            "bp_type",
            "record_number",
            name="unifier_records_number_key",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="unifier_records_tenant_id_id_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            name="unifier_records_tenant_project_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id", "first_import_id"],
            ["pmo_imports.tenant_id", "pmo_imports.project_id", "pmo_imports.id"],
            name="unifier_records_first_import_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id", "last_import_id"],
            ["pmo_imports.tenant_id", "pmo_imports.project_id", "pmo_imports.id"],
            name="unifier_records_last_import_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(
            f"category in ({', '.join(repr(c) for c in CATEGORIES)})",
            name="unifier_records_category_check",
        ),
        sa.CheckConstraint(
            "char_length(bp_type) between 1 and 100", name="unifier_records_bp_type_check"
        ),
    )
    op.create_index(
        "unifier_records_list_idx",
        "unifier_records",
        ["project_id", "category", "bp_type", "created_on"],
    )
    op.create_index(
        "unifier_records_mail_idx", "unifier_records", ["project_id", "aconex_mail_ref"]
    )
    enable_tenant_rls("unifier_records")


def downgrade() -> None:
    op.drop_table("unifier_records")
