"""Platform tables: AI settings, AI usage and the platform event log

Revision ID: 0030
Revises: 0029

These three tables belong to the platform, not to a company, so none has row-level security
(``ai_usage.tenant_id`` is a plain column with no foreign key: spend history must outlive a
company wipe). ``platform_settings`` is a single row (``id = 1``), inserted here. It also holds
the demo company's id and the seed (day and number) its scripted AI answers are rebuilt from.

0001's default privileges grant the runtime role select, insert, update and delete on every new
table, so each table first has everything revoked and then gets exactly what it needs:
``platform_settings`` select and update; ``ai_usage`` and ``platform_events`` select and insert
(append only) plus use of their id sequences.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("platform_settings", "ai_usage", "platform_events")


def upgrade() -> None:
    op.execute(
        """
        create table platform_settings (
            id smallint primary key check (id = 1),
            provider text not null default 'anthropic',
            model text not null default 'claude-opus-5-5',
            api_key_encrypted bytea null,
            api_key_last4 text null,
            enabled boolean not null default false,
            monthly_cap_usd numeric(10, 2) not null default 50,
            demo_tenant_id uuid null,
            platform_tenant_id uuid null,
            demo_seed_day date null,
            demo_seed integer null,
            updated_by text null,
            updated_at timestamptz not null default now()
        )
        """
    )
    op.execute("insert into platform_settings (id) values (1)")
    op.execute(
        """
        create table ai_usage (
            id bigint generated always as identity primary key,
            tenant_id uuid not null,
            task text not null,
            model text not null,
            input_tokens integer not null default 0,
            output_tokens integer not null default 0,
            usd_estimate numeric(12, 6) not null default 0,
            created_at timestamptz not null default now()
        )
        """
    )
    op.execute("create index ai_usage_created_at_idx on ai_usage (created_at)")
    op.execute(
        """
        create table platform_events (
            id bigint generated always as identity primary key,
            actor text not null,
            action text not null,
            subject text not null,
            data jsonb not null default '{}'::jsonb,
            created_at timestamptz not null default now()
        )
        """
    )
    for table in TABLES:
        op.execute(f"revoke all on {table} from bina_app")
    op.execute("grant select, update on platform_settings to bina_app")
    for table in ("ai_usage", "platform_events"):
        op.execute(f"grant select, insert on {table} to bina_app")
        op.execute(f"grant usage on sequence {table}_id_seq to bina_app")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"drop table {table}")
