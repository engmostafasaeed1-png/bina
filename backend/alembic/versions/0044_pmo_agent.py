"""PMO agent: conversations, messages and stream events, the ``pmo_agent_turn`` job kind and the
``agent_quick`` AI job

Revision ID: 0044_pmo_agent
Revises: 0043_status_summaries

``pmo_agent_conversations`` is one chat about a project, or about the whole portfolio when
``project_id`` is null. It is private to its creator (``created_by``). ``pmo_agent_messages``
holds its turns in order (``seq`` is unique per conversation): the ``role`` (``user`` or
``assistant``), the ``status`` of an assistant turn (``streaming``, ``done``, ``incomplete``,
``error``), the provider-neutral ``content`` (steps, text, stop reason, prompt version), the
figure-check result (``figure_flags``), the citation map (``refs``), the charts (``visuals``),
the ``tier`` that answered (``quick`` or ``deep``), the model, provider and usage.
``pmo_agent_events`` is the ordered stream of a turn (``seq`` unique per message), so a browser
that reloads can replay it.

The ``jobs`` kind check gains ``pmo_agent_turn``. ``ai_routing``'s job check gains
``agent_quick`` (the quick tier, which calls tools), routed like ``agent_fast`` to start with.

Every new table is tenant-isolated by row-level security; the runtime role gets its privileges
from the default privileges of 0001. The downgrade removes the new jobs and routing row, drops
the tables and restores the checks.
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from helpers import enable_tenant_rls
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0044_pmo_agent"
down_revision: str | None = "0043_status_summaries"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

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
    "escalation_suggest",
    "status_summary",
)
ADDED_JOB_KIND = "pmo_agent_turn"
NEW_JOB_KINDS = (*OLD_JOB_KINDS, ADDED_JOB_KIND)
OLD_AI_JOBS = (
    "questions",
    "reading",
    "drafting",
    "links",
    "analysis",
    "agent",
    "agent_fast",
    "agent_review",
)
ADDED_AI_JOB = "agent_quick"
NEW_AI_JOBS = (*OLD_AI_JOBS, ADDED_AI_JOB)
LANGUAGES = ("en", "ar")
ROLES = ("user", "assistant")
MESSAGE_STATUSES = ("streaming", "done", "incomplete", "error")
TIERS = ("quick", "deep")
TITLE_MAX_LENGTH = 200

TABLES = ("pmo_agent_conversations", "pmo_agent_messages", "pmo_agent_events")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} in ({', '.join(repr(v) for v in values)})"


def _id() -> sa.Column[Any]:
    return sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _created_at() -> sa.Column[Any]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
    )


def _json(name: str, empty: str) -> sa.Column[Any]:
    return sa.Column(
        name, postgresql.JSONB(), nullable=False, server_default=sa.text(f"'{empty}'::jsonb")
    )


def _set_job_kinds(kinds: tuple[str, ...]) -> None:
    op.drop_constraint("jobs_kind_check", "jobs", type_="check")
    op.create_check_constraint("jobs_kind_check", "jobs", _in("kind", kinds))


def _set_ai_jobs(jobs: tuple[str, ...]) -> None:
    op.drop_constraint("ai_routing_job_check", "ai_routing", type_="check")
    op.create_check_constraint("ai_routing_job_check", "ai_routing", _in("job", jobs))


def upgrade() -> None:
    _set_job_kinds(NEW_JOB_KINDS)
    _set_ai_jobs(NEW_AI_JOBS)
    op.execute(
        "insert into ai_routing (job, primary_id, fallback_id) "
        f"select '{ADDED_AI_JOB}', primary_id, fallback_id from ai_routing "
        "where job = 'agent_fast' on conflict (job) do nothing"
    )

    op.create_table(
        "pmo_agent_conversations",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        # null: a conversation about the whole portfolio
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("language", sa.Text(), nullable=False),
        _created_at(),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("tenant_id", "id", name="pmo_agent_conversations_tenant_id_id_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            name="pmo_agent_conversations_tenant_project_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(
            f"length(title) <= {TITLE_MAX_LENGTH}", name="pmo_agent_conversations_title_check"
        ),
        sa.CheckConstraint(
            _in("language", LANGUAGES), name="pmo_agent_conversations_language_check"
        ),
    )
    op.create_index(
        "pmo_agent_conversations_owner_idx",
        "pmo_agent_conversations",
        ["tenant_id", "created_by", "project_id", "updated_at"],
    )

    op.create_table(
        "pmo_agent_messages",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="done"),
        sa.Column("error_code", sa.Text(), nullable=True),
        # steps, shown text, stop reason and prompt version
        _json("content", "{}"),
        # the figure check: the sentences whose numbers no tool result backs
        _json("figure_flags", "[]"),
        # the citation map: short ids in the answer to the records they stand for
        _json("refs", "{}"),
        # the charts the answer shows
        _json("visuals", "[]"),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("provider", sa.Text(), nullable=True),
        sa.Column("tier", sa.Text(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("usd_estimate", sa.Numeric(12, 6), nullable=False, server_default="0"),
        _created_at(),
        sa.UniqueConstraint("tenant_id", "id", name="pmo_agent_messages_tenant_id_id_key"),
        sa.UniqueConstraint(
            "conversation_id", "seq", name="pmo_agent_messages_conversation_seq_key"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["pmo_agent_conversations.tenant_id", "pmo_agent_conversations.id"],
            name="pmo_agent_messages_tenant_conversation_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(_in("role", ROLES), name="pmo_agent_messages_role_check"),
        sa.CheckConstraint(_in("status", MESSAGE_STATUSES), name="pmo_agent_messages_status_check"),
        sa.CheckConstraint(_in("tier", TIERS), name="pmo_agent_messages_tier_check"),
        sa.CheckConstraint("seq >= 1", name="pmo_agent_messages_seq_check"),
        sa.CheckConstraint(
            "jsonb_typeof(content) = 'object' and jsonb_typeof(refs) = 'object'",
            name="pmo_agent_messages_object_check",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(figure_flags) = 'array' and jsonb_typeof(visuals) = 'array'",
            name="pmo_agent_messages_array_check",
        ),
        sa.CheckConstraint(
            "input_tokens >= 0 and output_tokens >= 0 and usd_estimate >= 0",
            name="pmo_agent_messages_usage_check",
        ),
    )
    op.create_index(
        "pmo_agent_messages_conversation_idx",
        "pmo_agent_messages",
        ["tenant_id", "conversation_id", "seq"],
    )

    op.create_table(
        "pmo_agent_events",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        _json("data", "{}"),
        _created_at(),
        sa.UniqueConstraint("tenant_id", "id", name="pmo_agent_events_tenant_id_id_key"),
        sa.UniqueConstraint("message_id", "seq", name="pmo_agent_events_message_seq_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "message_id"],
            ["pmo_agent_messages.tenant_id", "pmo_agent_messages.id"],
            name="pmo_agent_events_tenant_message_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint("seq >= 1", name="pmo_agent_events_seq_check"),
        sa.CheckConstraint("length(btrim(type)) > 0", name="pmo_agent_events_type_check"),
    )

    for table in TABLES:
        enable_tenant_rls(table)


def downgrade() -> None:
    op.drop_table("pmo_agent_events")
    op.drop_table("pmo_agent_messages")
    op.drop_table("pmo_agent_conversations")
    op.execute(f"delete from jobs where kind = '{ADDED_JOB_KIND}'")
    _set_job_kinds(OLD_JOB_KINDS)
    op.execute(f"delete from ai_routing where job = '{ADDED_AI_JOB}'")
    _set_ai_jobs(OLD_AI_JOBS)
