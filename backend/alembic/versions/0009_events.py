"""letter reading state and possible events, tenant-scoped

Revision ID: 0009
Revises: 0008

A letter's contract must belong to the letter's project: ``letters`` reaches ``contracts``
through ``(tenant_id, project_id, contract_id)``. A possible event reaches its letter through
``(tenant_id, contract_id, letter_id)`` and its duty through ``(tenant_id, contract_id,
duty_id)``, so an event, its letter and its duty always share one contract and tenant. An
AI-proposed event always has its letter and at least one page citation; a manual event has
neither (a person entered it).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from helpers import enable_tenant_rls
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_unique_constraint(
        "contracts_tenant_project_id_key", "contracts", ["tenant_id", "project_id", "id"]
    )
    op.drop_constraint("letters_tenant_contract_fkey", "letters", type_="foreignkey")
    op.create_foreign_key(
        "letters_tenant_project_contract_fkey",
        "letters",
        "contracts",
        ["tenant_id", "project_id", "contract_id"],
        ["tenant_id", "project_id", "id"],
        ondelete="cascade",
    )
    op.create_unique_constraint("letters_tenant_id_id_key", "letters", ["tenant_id", "id"])
    op.create_unique_constraint(
        "letters_tenant_contract_id_key", "letters", ["tenant_id", "contract_id", "id"]
    )
    op.add_column("letters", sa.Column("error_code", sa.Text(), nullable=True))
    op.add_column("letters", sa.Column("model", sa.Text(), nullable=True))
    op.add_column(
        "letters", sa.Column("uncited_count", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column(
        "letters", sa.Column("invalid_count", sa.Integer(), nullable=False, server_default="0")
    )
    op.create_index("letters_contract_id_idx", "letters", ["tenant_id", "contract_id"])

    op.create_unique_constraint(
        "notice_duties_tenant_contract_id_key", "notice_duties", ["tenant_id", "contract_id", "id"]
    )

    op.create_table(
        "possible_events",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("letter_id", sa.Uuid(), nullable=True),
        sa.Column("contract_id", sa.Uuid(), nullable=False),
        sa.Column("duty_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("what", sa.Text(), nullable=False),
        sa.Column("event_date", sa.Date(), nullable=True),
        sa.Column("event_date_text", sa.Text(), nullable=True),
        sa.Column("confidence", sa.Text(), nullable=True),
        sa.Column("citations", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="proposed"),
        sa.Column("decided_by", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dismiss_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("tenant_id", "id", name="possible_events_tenant_id_id_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "contract_id"],
            ["contracts.tenant_id", "contracts.id"],
            name="possible_events_tenant_contract_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "contract_id", "letter_id"],
            ["letters.tenant_id", "letters.contract_id", "letters.id"],
            name="possible_events_tenant_letter_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(
            "kind in ('trigger','received_notice')", name="possible_events_kind_check"
        ),
        sa.CheckConstraint(
            "confidence is null or confidence in ('low','medium','high')",
            name="possible_events_confidence_check",
        ),
        sa.CheckConstraint("source in ('ai','manual')", name="possible_events_source_check"),
        sa.CheckConstraint(
            "status in ('proposed','confirmed','dismissed')", name="possible_events_status_check"
        ),
        sa.CheckConstraint("length(btrim(what)) > 0", name="possible_events_what_check"),
        sa.CheckConstraint(
            "jsonb_typeof(citations) = 'array'", name="possible_events_citations_check"
        ),
        # An AI event comes from a letter, cites it, and states its confidence.
        sa.CheckConstraint(
            "source <> 'ai' or (letter_id is not null and confidence is not null "
            "and jsonb_array_length(citations) >= 1)",
            name="possible_events_ai_cited_check",
        ),
        sa.CheckConstraint(
            "status = 'proposed' or (decided_by is not null and decided_at is not null)",
            name="possible_events_decided_check",
        ),
        sa.CheckConstraint(
            "status <> 'dismissed' or length(btrim(coalesce(dismiss_reason, ''))) > 0",
            name="possible_events_dismiss_reason_check",
        ),
    )
    # SQLAlchemy cannot express a column list on SET NULL: a removed duty clears only duty_id.
    op.execute(
        "alter table possible_events add constraint possible_events_tenant_duty_fkey "
        "foreign key (tenant_id, contract_id, duty_id) "
        "references notice_duties (tenant_id, contract_id, id) on delete set null (duty_id)"
    )
    op.create_index("possible_events_letter_id_idx", "possible_events", ["tenant_id", "letter_id"])
    op.create_index(
        "possible_events_contract_status_idx",
        "possible_events",
        ["tenant_id", "contract_id", "status"],
    )
    enable_tenant_rls("possible_events")


def downgrade() -> None:
    op.drop_table("possible_events")
    op.drop_constraint("notice_duties_tenant_contract_id_key", "notice_duties", type_="unique")
    op.drop_index("letters_contract_id_idx", table_name="letters")
    for column in ("invalid_count", "uncited_count", "model", "error_code"):
        op.drop_column("letters", column)
    op.drop_constraint("letters_tenant_contract_id_key", "letters", type_="unique")
    op.drop_constraint("letters_tenant_id_id_key", "letters", type_="unique")
    op.drop_constraint("letters_tenant_project_contract_fkey", "letters", type_="foreignkey")
    op.create_foreign_key(
        "letters_tenant_contract_fkey",
        "letters",
        "contracts",
        ["tenant_id", "contract_id"],
        ["tenant_id", "id"],
        ondelete="cascade",
    )
    op.drop_constraint("contracts_tenant_project_id_key", "contracts", type_="unique")
