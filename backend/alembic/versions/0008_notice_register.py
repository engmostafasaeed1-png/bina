"""notice registers and notice duties, tenant-scoped

Revision ID: 0008
Revises: 0007

A register is one extraction of a contract's notice duties; re-extraction adds a new version
and never touches older duties. A duty reaches its register through
``(tenant_id, contract_id, register_id)``, so it always belongs to its register's contract and
tenant. Checks keep a confirmed duty's period complete (a month period with its calendar), so
clocks built on it (Task 8) always have a period to count.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "registers",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("contract_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="reading"),
        sa.Column("gc_missing", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("uncited_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("invalid_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "unmatched_checklist",
            JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("tenant_id", "id", name="registers_tenant_id_id_key"),
        sa.UniqueConstraint(
            "tenant_id", "contract_id", "id", name="registers_tenant_contract_id_key"
        ),
        sa.UniqueConstraint(
            "tenant_id", "contract_id", "version", name="registers_contract_version_key"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "contract_id"],
            ["contracts.tenant_id", "contracts.id"],
            name="registers_tenant_contract_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint("status in ('reading','ready','failed')", name="registers_status_check"),
        sa.CheckConstraint("version >= 1", name="registers_version_check"),
    )
    # At most one extraction per contract runs at a time.
    op.create_index(
        "registers_one_reading_per_contract",
        "registers",
        ["tenant_id", "contract_id"],
        unique=True,
        postgresql_where=sa.text("status = 'reading'"),
    )

    op.create_table(
        "notice_duties",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("register_id", sa.Uuid(), nullable=False),
        sa.Column("contract_id", sa.Uuid(), nullable=False),
        sa.Column("clause_ref", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("trigger_text", sa.Text(), nullable=True),
        sa.Column("period_value", sa.Integer(), nullable=True),
        sa.Column("period_unit", sa.Text(), nullable=True),
        sa.Column("month_calendar", sa.Text(), nullable=True),
        sa.Column("awareness_rule", sa.Text(), nullable=True),
        sa.Column("from_party", sa.Text(), nullable=True),
        sa.Column("to_party", sa.Text(), nullable=True),
        sa.Column("consequence", sa.Text(), nullable=True),
        sa.Column("source_role", sa.Text(), nullable=False),
        sa.Column("standard_only", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("citations", JSONB(), nullable=False),
        sa.Column("legal_note", sa.Text(), nullable=True),
        sa.Column(
            "follow_on_refs",
            ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        sa.Column("checklist_key", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False, server_default="proposed"),
        sa.Column("decided_by", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reject_reason", sa.Text(), nullable=True),
        sa.UniqueConstraint("tenant_id", "id", name="notice_duties_tenant_id_id_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "contract_id", "register_id"],
            ["registers.tenant_id", "registers.contract_id", "registers.id"],
            name="notice_duties_tenant_register_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(
            "kind in ('notice_to_send','claim','reply_to_received')",
            name="notice_duties_kind_check",
        ),
        sa.CheckConstraint(
            "status in ('proposed','confirmed','rejected')", name="notice_duties_status_check"
        ),
        sa.CheckConstraint(
            "source_role in ('general_conditions','particular_conditions','appendix','other')",
            name="notice_duties_source_role_check",
        ),
        sa.CheckConstraint(
            "period_unit is null or period_unit in ('calendar_days','working_days','months')",
            name="notice_duties_period_unit_check",
        ),
        sa.CheckConstraint(
            "(period_value is null) = (period_unit is null) "
            "and (period_value is null or period_value >= 1)",
            name="notice_duties_period_check",
        ),
        sa.CheckConstraint(
            "month_calendar is null "
            "or (period_unit = 'months' and month_calendar in ('gregorian','hijri'))",
            name="notice_duties_month_calendar_check",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(citations) = 'array' and jsonb_array_length(citations) >= 1",
            name="notice_duties_cited_check",
        ),
        sa.CheckConstraint(
            "status <> 'confirmed' or (period_value is not null "
            "and (period_unit <> 'months' or month_calendar is not null))",
            name="notice_duties_confirmed_period_check",
        ),
        sa.CheckConstraint(
            "status = 'proposed' or (decided_by is not null and decided_at is not null)",
            name="notice_duties_decided_check",
        ),
        sa.CheckConstraint(
            "status <> 'rejected' or length(btrim(coalesce(reject_reason, ''))) > 0",
            name="notice_duties_reject_reason_check",
        ),
    )
    op.create_index("notice_duties_register_id_idx", "notice_duties", ["tenant_id", "register_id"])
    op.create_index(
        "notice_duties_confirmed_idx",
        "notice_duties",
        ["tenant_id", "contract_id"],
        postgresql_where=sa.text("status = 'confirmed'"),
    )

    for table in ("registers", "notice_duties"):
        enable_tenant_rls(table)


def downgrade() -> None:
    op.drop_table("notice_duties")
    op.drop_table("registers")
