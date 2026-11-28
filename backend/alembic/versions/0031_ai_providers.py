"""AI providers, routing by job, company pins and evaluation results

Revision ID: 0031
Revises: 0030

Platform tables, so no row-level security (like 0030). Each is revoked from the runtime role and
granted back what it needs. ``ai_usage`` gains ``provider``, ``job`` and ``outcome``.

The data move turns the single provider in ``platform_settings`` into the ``Claude`` row of
``ai_providers`` and routes every job to it. The encrypted key bytes are copied as they are:
never decrypted, never logged. The task-to-job table and the prices below are copies of
``app.ai.jobs`` and ``app.ai.pricing`` as of this migration; a migration must keep meaning what
it meant when it was written, so it does not import them.

``platform_settings`` keeps all its columns. ``provider``, ``model`` and the key columns are no
longer read; ``enabled`` and ``monthly_cap_usd`` still are.

A downgrade drops the provider tables: every provider, key, routing, pin and accuracy result
made after the upgrade is discarded (``platform_settings`` keeps what it held before it).
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.engine import Connection

from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JOBS = ("questions", "reading", "drafting", "links")
TASK_JOB = {
    "ask_document": "questions",
    "notice_register": "reading",
    "letter_events": "reading",
    "notice_letter": "drafting",
    "pmo_link_match": "links",
}
UNKNOWN_TASK_JOB = "questions"
# USD per million (input, output) tokens by model family, as in app.ai.pricing on 2026-11-27.
PRICES = {
    "claude-opus-5-5": (Decimal(4), Decimal(20)),
    "claude-sonnet-5-5": (Decimal(2), Decimal(10)),
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
}
# A model with no price is estimated at the highest price (haiku's long tier included).
HIGHEST = (Decimal(4), Decimal(20))
CONTEXT_TOKENS = 200_000
RUNTIME_ROLE = "bina_app"


def prices_for(model: str) -> tuple[Decimal, Decimal]:
    family = next(
        (name for name in sorted(PRICES, key=len, reverse=True) if model.startswith(name)), None
    )
    return HIGHEST if family is None else PRICES[family]


def move_data(conn: Connection, now: datetime | None = None) -> None:
    """Copy the settings row into the ``Claude`` provider, route all jobs to it, label usage."""
    now = now or datetime.now(UTC)
    settings = conn.execute(
        text(
            "select model, api_key_encrypted, api_key_last4, enabled "
            "from platform_settings where id = 1"
        )
    ).one_or_none()
    if settings is not None:
        price_in, price_out = prices_for(settings.model)
        provider_id = conn.execute(
            text(
                """
                insert into ai_providers (name, kind, model, api_key_encrypted, api_key_last4,
                    price_in_usd, price_out_usd, context_tokens, confirmed_by, confirmed_at,
                    enabled, updated_by)
                values ('Claude', 'claude', :model, :key, :last4, :pin, :pout, :ctx,
                    'migration', :now, :enabled, 'migration')
                returning id
                """
            ),
            {
                "model": settings.model,
                "key": settings.api_key_encrypted,
                "last4": settings.api_key_last4,
                "pin": price_in,
                "pout": price_out,
                "ctx": CONTEXT_TOKENS,
                "now": now,
                "enabled": settings.enabled,
            },
        ).scalar_one()
        for job in JOBS:
            conn.execute(
                text("insert into ai_routing (job, primary_id) values (:job, :p)"),
                {"job": job, "p": provider_id},
            )
    for task, job in TASK_JOB.items():
        conn.execute(
            text("update ai_usage set job = :job where task = :task"), {"job": job, "task": task}
        )
    conn.execute(
        text("update ai_usage set job = :job where task <> all(:tasks)"),
        {"job": UNKNOWN_TASK_JOB, "tasks": list(TASK_JOB)},
    )
    conn.execute(text("update ai_usage set provider = 'Claude', outcome = 'answered'"))


def upgrade() -> None:
    op.execute(
        """
        create table ai_providers (
            id uuid primary key default gen_random_uuid(),
            name text not null unique,
            kind text not null check (kind in ('claude', 'openai_compatible')),
            base_url text null,
            model text not null,
            api_key_encrypted bytea null,
            api_key_last4 text null,
            price_in_usd numeric(12, 6) not null,
            price_out_usd numeric(12, 6) not null,
            context_tokens integer not null,
            confirmed_by text null,
            confirmed_at timestamptz null,
            enabled boolean not null default false,
            created_at timestamptz not null default now(),
            updated_at timestamptz not null default now(),
            updated_by text null
        )
        """
    )
    op.execute(
        """
        create table ai_routing (
            job text primary key check (job in ('questions', 'reading', 'drafting', 'links')),
            primary_id uuid not null references ai_providers (id),
            fallback_id uuid null references ai_providers (id)
        )
        """
    )
    op.execute(
        """
        create table ai_company_pins (
            tenant_id uuid primary key,
            provider_id uuid not null references ai_providers (id)
        )
        """
    )
    op.execute(
        """
        create table ai_eval_results (
            id uuid primary key default gen_random_uuid(),
            provider_id uuid not null references ai_providers (id) on delete cascade,
            model text not null,
            job text not null,
            prompt_version text not null,
            score numeric(5, 4) not null,
            passed boolean not null,
            detail jsonb not null default '{}'::jsonb,
            ran_at timestamptz not null default now()
        )
        """
    )
    op.execute("create index ai_eval_results_provider_idx on ai_eval_results (provider_id, ran_at)")
    op.execute("alter table ai_usage add column provider text not null default 'Claude'")
    op.execute("alter table ai_usage add column job text not null default 'questions'")
    op.execute("alter table ai_usage add column outcome text not null default 'answered'")
    for table in ("ai_providers", "ai_routing", "ai_company_pins", "ai_eval_results"):
        op.execute(f"revoke all on {table} from {RUNTIME_ROLE}")
    for table in ("ai_providers", "ai_routing", "ai_company_pins"):
        op.execute(f"grant select, insert, update, delete on {table} to {RUNTIME_ROLE}")
    op.execute(f"grant select, insert on ai_eval_results to {RUNTIME_ROLE}")
    move_data(op.get_bind())


def downgrade() -> None:
    for column in ("outcome", "job", "provider"):
        op.execute(f"alter table ai_usage drop column {column}")
    for table in ("ai_eval_results", "ai_company_pins", "ai_routing", "ai_providers"):
        op.execute(f"drop table {table}")
