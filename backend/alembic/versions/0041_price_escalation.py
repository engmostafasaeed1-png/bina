"""escalation: the price escalation tracker's tables, and the ``escalation_suggest`` job kind

Revision ID: 0041_price_escalation
Revises: 0040_escrow_money

A tenant library of price index series (``escalation_series``) with monthly values
(``escalation_index_values``, provisional or final), and per project one escalation setup
(``escalation_contracts``: contract value, base month, lag, fixed portion, optional threshold and
cap), its formula (``escalation_formula_items``: a series and a weight) and the payment periods
(``escalation_periods``: the month and the amount worked). Nothing derived is stored: the
adjustment is computed on read. The product states no rule: weights, thresholds, caps and index
series are the contract's own figures.

Months are dates on the first day of the month. Every table reaches its project, contract and
series through composite keys that carry ``tenant_id``. Deleting a project removes its escalation
setup; a series that a formula uses cannot be deleted. The tables are tenant-isolated by
row-level security; the runtime role gets select, insert, update and delete from the default
privileges of 0001.

``jobs.ref_id`` of an ``escalation_suggest`` job is the project's escalation contract id or the
project id (the clause suggestion runs before the setup is saved). The downgrade removes its jobs
and the kind, then drops the tables.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0041_price_escalation"
down_revision: str | None = "0040_escrow_money"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = (
    "escalation_series",
    "escalation_index_values",
    "escalation_contracts",
    "escalation_formula_items",
    "escalation_periods",
)

OLD_JOB_KINDS = (
    "extract_register",
    "read_letter",
    "draft_letter",
    "pmo_import",
    "pmo_propose_links",
    "tender_check",
    "bid_analysis",
    "tender_recommendation",
    "bid_pdf_extract",
    "tender_question",
    "bid_clarifications",
    "bid_risk_check",
    "outlier_explain",
    "market_signals",
    "agent_turn",
    "agent_review",
    "escrow_report",
)
NEW_JOB_KINDS = (*OLD_JOB_KINDS, "escalation_suggest")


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


def _fk(
    table: str,
    columns: list[str],
    target: str,
    target_columns: list[str],
    *,
    cascade: bool = False,
) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["tenant_id", *columns],
        [f"{target}.tenant_id", *[f"{target}.{c}" for c in target_columns]],
        name=f"{table}_tenant_{columns[0].removesuffix('_id')}_fkey",
        ondelete="cascade" if cascade else None,
    )


def _set_job_kinds(kinds: tuple[str, ...]) -> None:
    op.drop_constraint("jobs_kind_check", "jobs", type_="check")
    values = ", ".join(repr(k) for k in kinds)
    op.create_check_constraint("jobs_kind_check", "jobs", f"kind in ({values})")


def upgrade() -> None:
    op.create_table(
        "escalation_series",
        _id(),
        _tenant(),
        sa.Column("name_en", sa.Text(), nullable=False),
        sa.Column("name_ar", sa.Text(), nullable=False),
        sa.Column("country", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False, server_default=""),
        sa.Column("unit", sa.Text(), nullable=False, server_default=""),
        sa.Column("catalogue_key", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "id", name="escalation_series_tenant_id_id_key"),
        sa.UniqueConstraint("tenant_id", "name_en", name="escalation_series_name_key"),
        sa.CheckConstraint(
            "country in ('SA','EG','AE','QA','other')", name="escalation_series_country_check"
        ),
    )

    op.create_table(
        "escalation_index_values",
        _id(),
        _tenant(),
        sa.Column("series_id", sa.Uuid(), nullable=False),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("value", sa.Numeric(18, 6), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("provisional_value", sa.Numeric(18, 6), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("updated_by", sa.Text(), nullable=False),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "id", name="escalation_index_values_tenant_id_id_key"),
        sa.UniqueConstraint(
            "tenant_id", "series_id", "month", name="escalation_index_values_month_key"
        ),
        _fk("escalation_index_values", ["series_id"], "escalation_series", ["id"], cascade=True),
        sa.CheckConstraint(
            "extract(day from month) = 1", name="escalation_index_values_month_check"
        ),
        sa.CheckConstraint("value > 0", name="escalation_index_values_value_check"),
        sa.CheckConstraint(
            "status in ('provisional','final')", name="escalation_index_values_status_check"
        ),
    )

    op.create_table(
        "escalation_contracts",
        _id(),
        _tenant(),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("currency", sa.Text(), nullable=False),
        sa.Column("contract_value", sa.Numeric(20, 4), nullable=False),
        sa.Column("completion_date", sa.Date(), nullable=False),
        sa.Column("tender_date", sa.Date(), nullable=True),
        sa.Column("base_month", sa.Date(), nullable=False),
        sa.Column("lag_months", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("fixed_portion", sa.Numeric(7, 4), nullable=False),
        sa.Column("threshold_pct", sa.Numeric(7, 2), nullable=True),
        sa.Column("threshold_mode", sa.Text(), nullable=True),
        sa.Column("cap_pct", sa.Numeric(7, 2), nullable=True),
        sa.Column("pmo_party", sa.Text(), nullable=True),
        sa.Column("clause_text", sa.Text(), nullable=True),
        sa.Column("suggestion", postgresql.JSONB(), nullable=True),
        sa.Column("suggested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "id", name="escalation_contracts_tenant_id_id_key"),
        sa.UniqueConstraint("tenant_id", "project_id", name="escalation_contracts_project_key"),
        _fk("escalation_contracts", ["project_id"], "projects", ["id"], cascade=True),
        sa.CheckConstraint(
            "currency in ('SAR','EGP','AED','QAR','USD')",
            name="escalation_contracts_currency_check",
        ),
        sa.CheckConstraint("contract_value > 0", name="escalation_contracts_value_check"),
        sa.CheckConstraint(
            "extract(day from base_month) = 1", name="escalation_contracts_base_month_check"
        ),
        sa.CheckConstraint("lag_months between 0 and 12", name="escalation_contracts_lag_check"),
        sa.CheckConstraint(
            "fixed_portion between 0 and 1", name="escalation_contracts_fixed_check"
        ),
        sa.CheckConstraint(
            "threshold_pct is null or threshold_pct between 0 and 100",
            name="escalation_contracts_threshold_check",
        ),
        sa.CheckConstraint(
            "threshold_mode is null or threshold_mode in ('excess','full')",
            name="escalation_contracts_threshold_mode_check",
        ),
        sa.CheckConstraint(
            "(threshold_pct is null) = (threshold_mode is null)",
            name="escalation_contracts_threshold_pair_check",
        ),
        sa.CheckConstraint(
            "cap_pct is null or (cap_pct > 0 and cap_pct <= 100)",
            name="escalation_contracts_cap_check",
        ),
    )

    op.create_table(
        "escalation_formula_items",
        _id(),
        _tenant(),
        sa.Column("contract_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("series_id", sa.Uuid(), nullable=False),
        sa.Column("weight", sa.Numeric(7, 4), nullable=False),
        sa.Column("label", sa.Text(), nullable=True),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "id", name="escalation_formula_items_tenant_id_id_key"),
        sa.UniqueConstraint(
            "tenant_id", "contract_id", "series_id", name="escalation_formula_items_series_key"
        ),
        sa.UniqueConstraint(
            "tenant_id", "contract_id", "position", name="escalation_formula_items_position_key"
        ),
        _fk(
            "escalation_formula_items",
            ["contract_id"],
            "escalation_contracts",
            ["id"],
            cascade=True,
        ),
        _fk("escalation_formula_items", ["series_id"], "escalation_series", ["id"]),
        sa.CheckConstraint(
            "weight > 0 and weight <= 1", name="escalation_formula_items_weight_check"
        ),
    )

    op.create_table(
        "escalation_periods",
        _id(),
        _tenant(),
        sa.Column("contract_id", sa.Uuid(), nullable=False),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "id", name="escalation_periods_tenant_id_id_key"),
        sa.UniqueConstraint(
            "tenant_id", "contract_id", "month", name="escalation_periods_month_key"
        ),
        _fk("escalation_periods", ["contract_id"], "escalation_contracts", ["id"], cascade=True),
        sa.CheckConstraint("extract(day from month) = 1", name="escalation_periods_month_check"),
        sa.CheckConstraint("amount >= 0", name="escalation_periods_amount_check"),
        sa.CheckConstraint(
            "source in ('manual','csv','pmo')", name="escalation_periods_source_check"
        ),
    )

    for table in _TABLES:
        enable_tenant_rls(table)

    _set_job_kinds(NEW_JOB_KINDS)


def downgrade() -> None:
    op.execute("delete from jobs where kind = 'escalation_suggest'")
    _set_job_kinds(OLD_JOB_KINDS)
    for table in reversed(_TABLES):
        op.drop_table(table)
