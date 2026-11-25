"""PMO: links between systems (activity, cost element, mail, change record); the proposal job

Revision ID: 0026
Revises: 0025

``pmo_links`` holds one link per row between two records of a project that come from different
systems: a P6 activity and an ERP cost element, an Aconex mail and a Unifier record, or a Unifier
change record and a cost element. Rules and the model propose links; a person confirms or
rejects them, or creates one by hand (confirmed at once). A rejected link stays, so the same pair
is never proposed again, and rejecting a confirmed link is the unlink.

An activity is linked by its P6 activity **code**, which is stable across schedule updates, so
``activity_code`` is plain text with no foreign key. The other ends reach their tables through
composite keys that carry ``tenant_id`` and ``project_id``: a link can never point into another
tenant or project. ``mail_items`` and ``unifier_records`` gain a ``(tenant_id, project_id, id)``
unique key for that.

Each kind fills exactly its two columns (a check per kind), and a pair exists at most once per
kind whatever its status (a partial unique index per kind). Links are never deleted and only the
decision columns change: 0001's default privileges give ``bina_app`` every right on a new table,
so this migration revokes update and delete and grants update of just those columns.

The ``jobs`` kind check gains ``pmo_propose_links`` (``ref_id`` is the project id).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls

from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = ("extract_register", "read_letter", "draft_letter", "pmo_import")
NEW_KINDS = (*OLD_KINDS, "pmo_propose_links")
KINDS = ("activity_cost_element", "mail_unifier", "unifier_cost_element")
STATUSES = ("proposed", "confirmed", "rejected")
BASES = ("code_match", "name_match", "reference_match", "ai", "manual")
CONFIDENCES = ("low", "medium", "high")
ENDS = ("activity_code", "cost_element_id", "mail_id", "unifier_record_id")
# the two columns each kind fills; the other two stay null
PAIRS: dict[str, tuple[str, str]] = {
    "activity_cost_element": ("activity_code", "cost_element_id"),
    "mail_unifier": ("mail_id", "unifier_record_id"),
    "unifier_cost_element": ("unifier_record_id", "cost_element_id"),
}


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def _set_job_kinds(kinds: Sequence[str]) -> None:
    op.drop_constraint("jobs_kind_check", "jobs", type_="check")
    op.create_check_constraint("jobs_kind_check", "jobs", f"kind in ({_quoted(kinds)})")


def _pair_check(kind: str) -> sa.CheckConstraint:
    filled = PAIRS[kind]
    parts = [f"{c} is not null" if c in filled else f"{c} is null" for c in ENDS]
    return sa.CheckConstraint(
        f"kind <> '{kind}' or ({' and '.join(parts)})", name=f"pmo_links_{kind}_check"
    )


def upgrade() -> None:
    for table in ("mail_items", "unifier_records"):
        op.create_unique_constraint(
            f"{table}_tenant_project_id_key", table, ["tenant_id", "project_id", "id"]
        )

    op.create_table(
        "pmo_links",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("activity_code", sa.Text(), nullable=True),
        sa.Column("cost_element_id", sa.Uuid(), nullable=True),
        sa.Column("mail_id", sa.Uuid(), nullable=True),
        sa.Column("unifier_record_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("basis", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "proposed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("decided_by", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reject_reason", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            name="pmo_links_tenant_project_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id", "cost_element_id"],
            ["cost_elements.tenant_id", "cost_elements.project_id", "cost_elements.id"],
            name="pmo_links_cost_element_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id", "mail_id"],
            ["mail_items.tenant_id", "mail_items.project_id", "mail_items.id"],
            name="pmo_links_mail_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id", "unifier_record_id"],
            ["unifier_records.tenant_id", "unifier_records.project_id", "unifier_records.id"],
            name="pmo_links_unifier_record_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(f"kind in ({_quoted(KINDS)})", name="pmo_links_kind_check"),
        sa.CheckConstraint(f"status in ({_quoted(STATUSES)})", name="pmo_links_status_check"),
        sa.CheckConstraint(f"basis in ({_quoted(BASES)})", name="pmo_links_basis_check"),
        sa.CheckConstraint(
            f"confidence in ({_quoted(CONFIDENCES)})", name="pmo_links_confidence_check"
        ),
        *(_pair_check(kind) for kind in KINDS),
        sa.CheckConstraint(
            "(status = 'proposed') = (decided_at is null)", name="pmo_links_decided_check"
        ),
        sa.CheckConstraint(
            "(status = 'rejected') = (reject_reason is not null)"
            " and (reject_reason is null or char_length(reject_reason) between 1 and 500)",
            name="pmo_links_reject_reason_check",
        ),
        sa.CheckConstraint(
            "reason is null or char_length(reason) <= 500", name="pmo_links_reason_check"
        ),
    )
    op.create_index(
        "pmo_links_activity_cost_element_key",
        "pmo_links",
        ["project_id", "activity_code", "cost_element_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'activity_cost_element'"),
    )
    op.create_index(
        "pmo_links_mail_unifier_key",
        "pmo_links",
        ["mail_id", "unifier_record_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'mail_unifier'"),
    )
    op.create_index(
        "pmo_links_unifier_cost_element_key",
        "pmo_links",
        ["unifier_record_id", "cost_element_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'unifier_cost_element'"),
    )
    op.create_index("pmo_links_list_idx", "pmo_links", ["project_id", "status", "kind"])
    # the foreign keys' referencing columns, for the cascades and the record screens
    op.create_index("pmo_links_cost_element_idx", "pmo_links", ["cost_element_id"])
    op.create_index("pmo_links_unifier_record_idx", "pmo_links", ["unifier_record_id"])
    enable_tenant_rls("pmo_links")
    # 0001's default privileges give bina_app every right; only a decision changes a link.
    op.execute("revoke update, delete on pmo_links from bina_app")
    op.execute(
        "grant update (status, decided_by, decided_at, reject_reason) on pmo_links to bina_app"
    )

    _set_job_kinds(NEW_KINDS)


def downgrade() -> None:
    op.execute("delete from jobs where kind = 'pmo_propose_links'")
    _set_job_kinds(OLD_KINDS)
    op.drop_table("pmo_links")
    for table in ("mail_items", "unifier_records"):
        op.drop_constraint(f"{table}_tenant_project_id_key", table, type_="unique")
