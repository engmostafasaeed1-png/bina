"""PMO: project settings, import records and import files, tenant-scoped; the pmo_import job

Revision ID: 0019
Revises: 0018

``pmo_projects`` holds a project's PMO settings (reporting currency, the contractor's own
organisation name, which ERP the cost exports come from, and the P6 project code the schedule
imports settled on). ``pmo_imports`` is one upload and the report of what became of it;
``pmo_import_files`` are the stored files of an import.

Every child reaches its parent through a composite key that carries ``tenant_id``; a file also
carries ``project_id``, so a file can never sit under an import of another project. Deleting a
project removes its PMO rows (the objects in storage are not touched by the database).

The unique index on ``(tenant_id, project_id, sha256) where active`` is the last word on
"this file was already imported": the API checks first, the index decides a race. A failed
import sets its files inactive, so the same file can be uploaded again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = ("extract_register", "read_letter", "draft_letter")
NEW_KINDS = (*OLD_KINDS, "pmo_import")
SOURCE_KINDS = ("p6_xer", "p6_xml", "aconex", "unifier", "erp")
STATUSES = ("queued", "parsing", "needs_mapping", "done", "failed")
ERP_SYSTEMS = ("oracle_fusion", "sap_s4hana", "sap_b1")


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _set_job_kinds(kinds: Sequence[str]) -> None:
    op.drop_constraint("jobs_kind_check", "jobs", type_="check")
    op.create_check_constraint("jobs_kind_check", "jobs", f"kind in ({_quoted(kinds)})")


def upgrade() -> None:
    op.create_table(
        "pmo_projects",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), primary_key=True),
        sa.Column("currency", sa.Text(), nullable=True),
        sa.Column("own_organisation", sa.Text(), nullable=True),
        sa.Column("erp_system", sa.Text(), nullable=True),
        sa.Column("erp_project_ref", sa.Text(), nullable=True),
        sa.Column("p6_project_code", sa.Text(), nullable=True),
        sa.Column("updated_by", sa.Text(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            name="pmo_projects_tenant_project_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(
            "currency is null or currency ~ '^[A-Z]{3}$'", name="pmo_projects_currency_check"
        ),
        sa.CheckConstraint(
            f"erp_system is null or erp_system in ({_quoted(ERP_SYSTEMS)})",
            name="pmo_projects_erp_system_check",
        ),
    )

    op.create_table(
        "pmo_imports",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("source_kind", sa.Text(), nullable=False),
        sa.Column("profile_key", sa.Text(), nullable=True),
        sa.Column("options", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.Text(), nullable=False, server_default="queued"),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("report", JSONB(), nullable=True),
        sa.Column("mapping_proposal", JSONB(), nullable=True),
        sa.Column("result_ref", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("tenant_id", "id", name="pmo_imports_tenant_id_id_key"),
        sa.UniqueConstraint(
            "tenant_id", "project_id", "id", name="pmo_imports_tenant_project_id_key"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            name="pmo_imports_tenant_project_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(
            f"source_kind in ({_quoted(SOURCE_KINDS)})", name="pmo_imports_source_kind_check"
        ),
        sa.CheckConstraint(f"status in ({_quoted(STATUSES)})", name="pmo_imports_status_check"),
    )
    op.create_index(
        "pmo_imports_project_idx", "pmo_imports", ["tenant_id", "project_id", "created_at"]
    )

    op.create_table(
        "pmo_import_files",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("import_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id", "import_id"],
            ["pmo_imports.tenant_id", "pmo_imports.project_id", "pmo_imports.id"],
            name="pmo_import_files_tenant_import_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint("role in ('primary','attachments')", name="pmo_import_files_role_check"),
        sa.CheckConstraint("size_bytes >= 0", name="pmo_import_files_size_check"),
    )
    op.create_index("pmo_import_files_import_idx", "pmo_import_files", ["tenant_id", "import_id"])
    op.create_index(
        "pmo_import_files_active_sha256_key",
        "pmo_import_files",
        ["tenant_id", "project_id", "sha256"],
        unique=True,
        postgresql_where=sa.text("active"),
    )

    for table in ("pmo_projects", "pmo_imports", "pmo_import_files"):
        enable_tenant_rls(table)

    _set_job_kinds(NEW_KINDS)


def downgrade() -> None:
    # Import jobs refer to rows that go with the tables below.
    op.execute("delete from jobs where kind = 'pmo_import'")
    _set_job_kinds(OLD_KINDS)
    op.drop_table("pmo_import_files")
    op.drop_table("pmo_imports")
    op.drop_table("pmo_projects")
