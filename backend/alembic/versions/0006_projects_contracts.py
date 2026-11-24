"""projects, contracts, contract documents and letters, tenant-scoped

Revision ID: 0006
Revises: 0005

Every child table reaches its parent through a composite ``(tenant_id, ...)`` foreign key, so a
row can never point at another tenant's parent even for a role that bypasses row-level
security. That needs ``unique (tenant_id, id)`` on the parents, including ``documents`` (Plan 01
parked item M5, which also gives ``questions`` its composite key to documents).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FORMS = (
    "fidic_1999_red",
    "fidic_1999_yellow",
    "fidic_1999_silver",
    "fidic_2017_red",
    "fidic_2017_yellow",
    "fidic_2017_silver",
    "saudi_public_works",
    "other",
)


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _id() -> sa.Column[sa.Uuid]:
    return sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _created_at() -> sa.Column[sa.DateTime]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    )


def upgrade() -> None:
    op.create_unique_constraint("documents_tenant_id_id_key", "documents", ["tenant_id", "id"])
    op.drop_constraint("questions_document_id_fkey", "questions", type_="foreignkey")
    op.create_foreign_key(
        "questions_tenant_document_fkey",
        "questions",
        "documents",
        ["tenant_id", "document_id"],
        ["tenant_id", "id"],
        ondelete="cascade",
    )

    op.create_table(
        "projects",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        _created_at(),
        sa.UniqueConstraint("tenant_id", "id", name="projects_tenant_id_id_key"),
    )

    op.create_table(
        "contracts",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("form", sa.Text(), nullable=False),
        sa.Column("governing_language", sa.Text(), nullable=False),
        sa.Column("governing_law", sa.Text(), nullable=False),
        sa.Column("is_main", sa.Boolean(), nullable=False, server_default=sa.false()),
        _created_at(),
        sa.UniqueConstraint("tenant_id", "id", name="contracts_tenant_id_id_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            name="contracts_tenant_project_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(f"form in ({_quoted(FORMS)})", name="contracts_form_check"),
        sa.CheckConstraint(
            "governing_language in ('ar','en')", name="contracts_governing_language_check"
        ),
        sa.CheckConstraint(
            "governing_law in ('SA','AE','EG','other')", name="contracts_governing_law_check"
        ),
    )
    op.create_index(
        "contracts_one_main_per_project",
        "contracts",
        ["tenant_id", "project_id"],
        unique=True,
        postgresql_where=sa.text("is_main"),
    )
    op.create_index("contracts_project_id_idx", "contracts", ["tenant_id", "project_id"])

    op.create_table(
        "contract_documents",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("contract_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("contract_id", "document_id", name="contract_documents_pkey"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "contract_id"],
            ["contracts.tenant_id", "contracts.id"],
            name="contract_documents_tenant_contract_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="contract_documents_tenant_document_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(
            "role in ('general_conditions','particular_conditions','appendix','other')",
            name="contract_documents_role_check",
        ),
    )

    op.create_table(
        "letters",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("contract_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("reading_status", sa.Text(), nullable=False, server_default="queued"),
        _created_at(),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            name="letters_tenant_project_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "contract_id"],
            ["contracts.tenant_id", "contracts.id"],
            name="letters_tenant_contract_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="letters_tenant_document_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(
            "reading_status in ('queued','reading','done','failed')",
            name="letters_reading_status_check",
        ),
    )
    op.create_index("letters_project_id_idx", "letters", ["tenant_id", "project_id"])

    for table in ("projects", "contracts", "contract_documents", "letters"):
        enable_tenant_rls(table)


def downgrade() -> None:
    op.drop_table("letters")
    op.drop_table("contract_documents")
    op.drop_table("contracts")
    op.drop_table("projects")
    op.drop_constraint("questions_tenant_document_fkey", "questions", type_="foreignkey")
    op.create_foreign_key(
        "questions_document_id_fkey",
        "questions",
        "documents",
        ["document_id"],
        ["id"],
        ondelete="cascade",
    )
    op.drop_constraint("documents_tenant_id_id_key", "documents", type_="unique")
