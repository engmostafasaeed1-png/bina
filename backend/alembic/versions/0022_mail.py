"""PMO: the Aconex mail register and the PDFs linked to it

Revision ID: 0022
Revises: 0021

``mail_items`` is one mail of a project, keyed by its normalised number (NFKC, upper case,
trimmed). A re-imported register updates a mail in place (``last_import_id`` names the import
that last changed it). ``mail_attachments`` links a mail to a document of Plan 01 (the PDF), once
per pair; a duplicate PDF links the document that already exists. Composite foreign keys keep
every row inside its tenant. Both tables are tenant-scoped by row-level security.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls

from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CATEGORIES = (
    "letter",
    "instruction",
    "site_instruction",
    "rfi",
    "rfi_response",
    "notice",
    "transmittal",
    "submittal",
    "minutes",
    "other",
)


def _in_list(column: str, values: Sequence[str]) -> str:
    return f"{column} in ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    empty = sa.text("'{}'::text[]")
    op.create_table(
        "mail_items",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("mail_number", sa.Text(), nullable=False),
        sa.Column("mail_type_raw", sa.Text(), nullable=True),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("direction", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=True),
        sa.Column("from_user", sa.Text(), nullable=True),
        sa.Column("from_org", sa.Text(), nullable=True),
        sa.Column("to_users", sa.ARRAY(sa.Text()), nullable=False, server_default=empty),
        sa.Column("to_orgs", sa.ARRAY(sa.Text()), nullable=False, server_default=empty),
        sa.Column("cc", sa.ARRAY(sa.Text()), nullable=False, server_default=empty),
        sa.Column("sent_on", sa.Date(), nullable=False),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("response_required_by", sa.Date(), nullable=True),
        sa.Column("in_reply_to", sa.Text(), nullable=True),
        sa.Column("thread_ref", sa.Text(), nullable=True),
        sa.Column("thread_root", sa.Text(), nullable=False),
        sa.Column("status_raw", sa.Text(), nullable=True),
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
        sa.UniqueConstraint("tenant_id", "project_id", "mail_number", name="mail_items_number_key"),
        sa.UniqueConstraint("tenant_id", "id", name="mail_items_tenant_id_id_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            name="mail_items_tenant_project_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id", "first_import_id"],
            ["pmo_imports.tenant_id", "pmo_imports.project_id", "pmo_imports.id"],
            name="mail_items_first_import_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id", "last_import_id"],
            ["pmo_imports.tenant_id", "pmo_imports.project_id", "pmo_imports.id"],
            name="mail_items_last_import_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(_in_list("category", CATEGORIES), name="mail_items_category_check"),
        sa.CheckConstraint(
            _in_list("direction", ("incoming", "outgoing", "other")),
            name="mail_items_direction_check",
        ),
    )
    op.create_index("mail_items_sent_idx", "mail_items", ["project_id", "sent_on", "mail_number"])
    op.create_index("mail_items_thread_idx", "mail_items", ["project_id", "thread_root"])
    op.create_index("mail_items_category_idx", "mail_items", ["project_id", "category"])

    op.create_table(
        "mail_attachments",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("mail_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("import_id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("mail_id", "document_id", name="mail_attachments_pkey"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "mail_id"],
            ["mail_items.tenant_id", "mail_items.id"],
            name="mail_attachments_mail_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="mail_attachments_document_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "import_id"],
            ["pmo_imports.tenant_id", "pmo_imports.id"],
            name="mail_attachments_import_fkey",
            ondelete="cascade",
        ),
    )
    op.create_index("mail_attachments_document_idx", "mail_attachments", ["document_id"])

    for table in ("mail_items", "mail_attachments"):
        enable_tenant_rls(table)


def downgrade() -> None:
    op.drop_table("mail_attachments")
    op.drop_table("mail_items")
