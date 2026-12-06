"""escrow: the off-plan escrow tracker's tables (account, stages, certificates, draws)

Revision ID: 0038_escrow
Revises: 0037_claims

One escrow account per employer project (Saudi Wafi regime). Its stages say when money may be
drawn: a progress threshold and a release (a cumulative share of what was collected, or a fixed
amount). The thresholds and figures are the project's own setup; the product states no rule.
Certified progress (``escrow_certificates``) decides whether a stage is reached; schedule
progress is only expected. ``escrow_manual_progress`` holds an expected figure when the project
has no P6 update. A draw is one request against one stage; at most one live (not rejected) draw
exists per stage.

No buyer personal data is stored here. The bank account is kept as its last four digits.

Every table reaches its project, account, stage, file and document through composite keys that
carry ``tenant_id``. Deleting a project removes its escrow rows; a stage, certificate, file,
schedule update or document that a draw stands on cannot be deleted while it is used.
The tables are tenant-isolated by row-level security; the runtime role gets select, insert,
update and delete from the default privileges of 0001. The downgrade drops the tables.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0038_escrow"
down_revision: str | None = "0037_claims"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = (
    "escrow_accounts",
    "escrow_stages",
    "escrow_files",
    "escrow_certificates",
    "escrow_manual_progress",
    "escrow_draws",
    "escrow_draw_certificates",
    "escrow_draw_evidence",
)


def _id() -> sa.Column[sa.Uuid]:
    return sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _tenant() -> sa.Column[sa.Uuid]:
    return sa.Column("tenant_id", sa.Uuid(), nullable=False)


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


def _pct(name: str, *, nullable: bool = False) -> sa.Column[sa.Numeric]:
    return sa.Column(name, sa.Numeric(7, 2), nullable=nullable)


def _money(name: str, *, nullable: bool = False) -> sa.Column[sa.Numeric]:
    return sa.Column(name, sa.Numeric(20, 4), nullable=nullable)


def _fk(
    table: str,
    columns: list[str],
    target: str,
    target_columns: list[str],
    *,
    cascade: bool = False,
    deferred: bool = False,
) -> sa.ForeignKeyConstraint:
    # ``deferred``: checked at commit, so deleting a project (which cascades to the draws and to
    # the certificates and files they point at) is not refused for the order of the cascade.
    return sa.ForeignKeyConstraint(
        ["tenant_id", *columns],
        [f"{target}.tenant_id", *[f"{target}.{c}" for c in target_columns]],
        name=f"{table}_tenant_{columns[0].removesuffix('_id')}_fkey",
        ondelete="cascade" if cascade else None,
        deferrable=True if deferred else None,
        initially="DEFERRED" if deferred else None,
    )


def upgrade() -> None:
    op.create_table(
        "escrow_accounts",
        _id(),
        _tenant(),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("regime", sa.Text(), nullable=False),
        sa.Column("licence_number", sa.Text(), nullable=False),
        sa.Column("licence_date", sa.Date(), nullable=True),
        sa.Column("bank_name", sa.Text(), nullable=False),
        sa.Column("account_last4", sa.CHAR(4), nullable=True),
        sa.Column("currency", sa.Text(), nullable=False, server_default="SAR"),
        _money("sellable_value", nullable=True),
        sa.Column(
            "scope_wbs",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("waiting_days", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("sales_ahead_points", sa.Numeric(7, 2), nullable=False, server_default="20"),
        sa.Column("tolerance_pct", sa.Numeric(7, 2), nullable=False, server_default="0.5"),
        sa.Column("tolerance_min", sa.Numeric(20, 4), nullable=False, server_default="10000"),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "id", name="escrow_accounts_tenant_id_id_key"),
        sa.UniqueConstraint("tenant_id", "project_id", name="escrow_accounts_project_key"),
        _fk("escrow_accounts", ["project_id"], "projects", ["id"], cascade=True),
        sa.CheckConstraint("regime in ('sa_wafi')", name="escrow_accounts_regime_check"),
        sa.CheckConstraint("currency = 'SAR'", name="escrow_accounts_currency_check"),
        sa.CheckConstraint(
            "account_last4 is null or account_last4 ~ '^[0-9]{4}$'",
            name="escrow_accounts_last4_check",
        ),
        sa.CheckConstraint(
            "sellable_value is null or sellable_value >= 0", name="escrow_accounts_value_check"
        ),
        sa.CheckConstraint("waiting_days >= 0", name="escrow_accounts_waiting_check"),
    )

    op.create_table(
        "escrow_stages",
        _id(),
        _tenant(),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("wbs_code", sa.Text(), nullable=True),
        _pct("threshold_pct"),
        sa.Column("release_kind", sa.Text(), nullable=False),
        _pct("release_share_pct", nullable=True),
        _money("release_amount", nullable=True),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "id", name="escrow_stages_tenant_id_id_key"),
        sa.UniqueConstraint("account_id", "position", name="escrow_stages_position_key"),
        _fk("escrow_stages", ["account_id"], "escrow_accounts", ["id"], cascade=True),
        sa.CheckConstraint("threshold_pct between 0 and 100", name="escrow_stages_threshold_check"),
        sa.CheckConstraint(
            "release_kind in ('cumulative_share','fixed_amount')",
            name="escrow_stages_release_kind_check",
        ),
        sa.CheckConstraint(
            "(release_kind = 'cumulative_share') = (release_share_pct is not null)",
            name="escrow_stages_share_check",
        ),
        sa.CheckConstraint(
            "(release_kind = 'fixed_amount') = (release_amount is not null)",
            name="escrow_stages_amount_check",
        ),
    )

    op.create_table(
        "escrow_files",
        _id(),
        _tenant(),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("content_type", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.CHAR(64), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("uploaded_by", sa.Text(), nullable=False),
        sa.Column(
            "uploaded_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "id", name="escrow_files_tenant_id_id_key"),
        _fk("escrow_files", ["project_id"], "projects", ["id"], cascade=True),
        sa.CheckConstraint("kind in ('certificate','evidence')", name="escrow_files_kind_check"),
        sa.CheckConstraint("size_bytes >= 0", name="escrow_files_size_check"),
    )

    op.create_table(
        "escrow_certificates",
        _id(),
        _tenant(),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("issued_on", sa.Date(), nullable=False),
        sa.Column("issued_by", sa.Text(), nullable=False),
        sa.Column("wbs_code", sa.Text(), nullable=True),
        _pct("certified_pct"),
        sa.Column("file_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "id", name="escrow_certificates_tenant_id_id_key"),
        _fk("escrow_certificates", ["account_id"], "escrow_accounts", ["id"], cascade=True),
        _fk("escrow_certificates", ["file_id"], "escrow_files", ["id"]),
        sa.CheckConstraint("certified_pct between 0 and 100", name="escrow_certificates_pct_check"),
    )

    op.create_table(
        "escrow_manual_progress",
        _id(),
        _tenant(),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("as_of", sa.Date(), nullable=False),
        sa.Column("wbs_code", sa.Text(), nullable=True),
        _pct("expected_pct"),
        sa.Column("created_by", sa.Text(), nullable=False),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "id", name="escrow_manual_progress_tenant_id_id_key"),
        _fk("escrow_manual_progress", ["account_id"], "escrow_accounts", ["id"], cascade=True),
        sa.CheckConstraint(
            "expected_pct between 0 and 100", name="escrow_manual_progress_pct_check"
        ),
    )

    op.create_table(
        "escrow_draws",
        _id(),
        _tenant(),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("stage_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="draft"),
        _money("collected_to_date", nullable=True),
        sa.Column("collected_as_of", sa.Date(), nullable=True),
        _money("suggested_amount", nullable=True),
        _money("released_before", nullable=True),
        _money("requested_amount"),
        _money("amount_paid", nullable=True),
        _pct("expected_pct", nullable=True),
        sa.Column("schedule_update_id", sa.Uuid(), nullable=True),
        sa.Column("report_text_en", sa.Text(), nullable=True),
        sa.Column("report_text_ar", sa.Text(), nullable=True),
        sa.Column("report_source", sa.Text(), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "id", name="escrow_draws_tenant_id_id_key"),
        _fk("escrow_draws", ["account_id"], "escrow_accounts", ["id"], cascade=True),
        _fk("escrow_draws", ["stage_id"], "escrow_stages", ["id"]),
        _fk("escrow_draws", ["schedule_update_id"], "schedule_updates", ["id"], deferred=True),
        sa.CheckConstraint(
            "status in ('draft','submitted','approved','rejected','paid')",
            name="escrow_draws_status_check",
        ),
        sa.CheckConstraint(
            "report_source is null or report_source in ('template','ai')",
            name="escrow_draws_report_source_check",
        ),
    )
    op.create_index("escrow_draws_account_idx", "escrow_draws", ["tenant_id", "account_id"])
    op.create_index(
        "escrow_draws_one_live_per_stage",
        "escrow_draws",
        ["tenant_id", "stage_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'rejected'"),
    )

    op.create_table(
        "escrow_draw_certificates",
        _tenant(),
        sa.Column("draw_id", sa.Uuid(), nullable=False),
        sa.Column("certificate_id", sa.Uuid(), nullable=False),
        *_stamps(),
        sa.PrimaryKeyConstraint("draw_id", "certificate_id", name="escrow_draw_certificates_pkey"),
        _fk("escrow_draw_certificates", ["draw_id"], "escrow_draws", ["id"], cascade=True),
        _fk(
            "escrow_draw_certificates",
            ["certificate_id"],
            "escrow_certificates",
            ["id"],
            deferred=True,
        ),
    )

    op.create_table(
        "escrow_draw_evidence",
        _id(),
        _tenant(),
        sa.Column("draw_id", sa.Uuid(), nullable=False),
        sa.Column("file_id", sa.Uuid(), nullable=True),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "id", name="escrow_draw_evidence_tenant_id_id_key"),
        _fk("escrow_draw_evidence", ["draw_id"], "escrow_draws", ["id"], cascade=True),
        _fk("escrow_draw_evidence", ["file_id"], "escrow_files", ["id"], deferred=True),
        _fk("escrow_draw_evidence", ["document_id"], "documents", ["id"]),
        sa.CheckConstraint(
            "(file_id is null) <> (document_id is null)", name="escrow_draw_evidence_one_check"
        ),
    )

    for table in _TABLES:
        enable_tenant_rls(table)


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.drop_table(table)
