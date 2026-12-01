"""tender agent: conversations, messages, reviews, pending actions and stream events

Revision ID: 0036_tender_agent
Revises: 0035_tender_deep_ai

``agent_conversations`` is one chat of a tender (title, the answer language, who started it).
``agent_messages`` holds its turns in order (``seq`` is unique per conversation): the ``role``
(``user``, ``assistant`` or ``tool``), the ``status`` of an assistant turn (``streaming``,
``done``, ``incomplete`` when the model failed after text had streamed, ``error``), the
provider-neutral ``content`` (text, tool calls, tool results, citations), the figure-check result
(``figure_flags``), the model, provider and usage. ``job_id`` names the queue job running the
turn. ``agent_reviews`` holds a second opinion on a message (its verdict, reasons, and whether
the reviewer was the same model). ``agent_pending_actions`` holds the action tools the agent
proposed: they run only when a person confirms (``run_id`` is the ``tender_ai_runs`` row the
confirmed action started; ``untrusted_context`` marks a proposal made after the agent read
bidder or web text). ``agent_events`` is the ordered stream of a turn (``seq`` unique per
message), so a browser that reloads can replay it.

The ``jobs`` kind check gains ``agent_turn`` and ``agent_review``. ``ai_routing``'s job check
gains ``agent``, ``agent_fast`` and ``agent_review``, each routed like ``reading`` to start with.

Every new table is tenant-isolated by row-level security; the runtime role gets its privileges
from the default privileges of 0001. The downgrade removes the new rows and tables and restores
the checks.
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from helpers import enable_tenant_rls
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0036_tender_agent"
down_revision: str | None = "0035_tender_deep_ai"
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
)
ADDED_JOB_KINDS = ("agent_turn", "agent_review")
NEW_JOB_KINDS = (*OLD_JOB_KINDS, *ADDED_JOB_KINDS)
OLD_AI_JOBS = ("questions", "reading", "drafting", "links", "analysis")
ADDED_AI_JOBS = ("agent", "agent_fast", "agent_review")
NEW_AI_JOBS = (*OLD_AI_JOBS, *ADDED_AI_JOBS)
LANGUAGES = ("en", "ar")
ROLES = ("user", "assistant", "tool")
MESSAGE_STATUSES = ("streaming", "done", "incomplete", "error")
VERDICTS = ("agrees", "disagrees", "unsure")
ACTION_STATUSES = ("proposed", "confirmed", "cancelled", "done", "failed")
TITLE_MAX_LENGTH = 200

TABLES = (
    "agent_conversations",
    "agent_messages",
    "agent_reviews",
    "agent_pending_actions",
    "agent_events",
)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} in ({', '.join(repr(v) for v in values)})"


def _id() -> sa.Column[Any]:
    return sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _created_at() -> sa.Column[Any]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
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
    for job in ADDED_AI_JOBS:
        op.execute(
            "insert into ai_routing (job, primary_id, fallback_id) "
            f"select '{job}', primary_id, fallback_id from ai_routing where job = 'reading' "
            "on conflict (job) do nothing"
        )

    op.create_table(
        "agent_conversations",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("tender_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("language", sa.Text(), nullable=False),
        sa.Column("created_by", sa.Text(), nullable=False),
        _created_at(),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("tenant_id", "id", name="agent_conversations_tenant_id_id_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "tender_id"],
            ["tenders.tenant_id", "tenders.id"],
            name="agent_conversations_tenant_tender_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(
            f"length(title) <= {TITLE_MAX_LENGTH}", name="agent_conversations_title_check"
        ),
        sa.CheckConstraint(_in("language", LANGUAGES), name="agent_conversations_language_check"),
    )
    op.create_index(
        "agent_conversations_tender_idx",
        "agent_conversations",
        ["tenant_id", "tender_id", "updated_at"],
    )

    op.create_table(
        "agent_messages",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="done"),
        sa.Column("error_code", sa.Text(), nullable=True),
        # text, tool calls (id, name, input), tool results (trimmed) and citations
        sa.Column(
            "content", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        # the figure check: the sentences whose numbers no tool or calculator result backs
        sa.Column(
            "figure_flags",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("provider", sa.Text(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("usd_estimate", sa.Numeric(12, 6), nullable=False, server_default="0"),
        # the queue job running the turn (no foreign key: jobs is the worker's own table)
        sa.Column("job_id", sa.Uuid(), nullable=True),
        _created_at(),
        sa.UniqueConstraint("tenant_id", "id", name="agent_messages_tenant_id_id_key"),
        sa.UniqueConstraint("conversation_id", "seq", name="agent_messages_conversation_seq_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["agent_conversations.tenant_id", "agent_conversations.id"],
            name="agent_messages_tenant_conversation_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(_in("role", ROLES), name="agent_messages_role_check"),
        sa.CheckConstraint(_in("status", MESSAGE_STATUSES), name="agent_messages_status_check"),
        sa.CheckConstraint("seq >= 1", name="agent_messages_seq_check"),
        sa.CheckConstraint("jsonb_typeof(content) = 'object'", name="agent_messages_content_check"),
        sa.CheckConstraint(
            "jsonb_typeof(figure_flags) = 'array'", name="agent_messages_figure_flags_check"
        ),
        sa.CheckConstraint(
            "input_tokens >= 0 and output_tokens >= 0 and usd_estimate >= 0",
            name="agent_messages_usage_check",
        ),
    )
    op.create_index(
        "agent_messages_conversation_idx", "agent_messages", ["tenant_id", "conversation_id", "seq"]
    )

    op.create_table(
        "agent_reviews",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("verdict", sa.Text(), nullable=False),
        sa.Column("reasons", sa.Text(), nullable=False),
        # true when the reviewer is the same model as the answer's (a weaker second opinion)
        sa.Column("same_model", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        _created_at(),
        sa.UniqueConstraint("tenant_id", "id", name="agent_reviews_tenant_id_id_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "message_id"],
            ["agent_messages.tenant_id", "agent_messages.id"],
            name="agent_reviews_tenant_message_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(_in("verdict", VERDICTS), name="agent_reviews_verdict_check"),
    )
    op.create_index("agent_reviews_message_idx", "agent_reviews", ["tenant_id", "message_id"])

    op.create_table(
        "agent_pending_actions",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column(
            "input", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column(
            "estimate", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        # true when the agent had read bidder or web text before it proposed the action
        sa.Column(
            "untrusted_context", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("status", sa.Text(), nullable=False, server_default="proposed"),
        # the tender_ai_runs row a confirmed action started
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("decided_by", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        _created_at(),
        sa.UniqueConstraint("tenant_id", "id", name="agent_pending_actions_tenant_id_id_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "message_id"],
            ["agent_messages.tenant_id", "agent_messages.id"],
            name="agent_pending_actions_tenant_message_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "run_id"],
            ["tender_ai_runs.tenant_id", "tender_ai_runs.id"],
            name="agent_pending_actions_tenant_run_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint(
            _in("status", ACTION_STATUSES), name="agent_pending_actions_status_check"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(input) = 'object' and jsonb_typeof(estimate) = 'object'",
            name="agent_pending_actions_json_check",
        ),
    )
    op.create_index(
        "agent_pending_actions_message_idx", "agent_pending_actions", ["tenant_id", "message_id"]
    )

    op.create_table(
        "agent_events",
        _id(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column(
            "data", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        _created_at(),
        sa.UniqueConstraint("tenant_id", "id", name="agent_events_tenant_id_id_key"),
        sa.UniqueConstraint("message_id", "seq", name="agent_events_message_seq_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "message_id"],
            ["agent_messages.tenant_id", "agent_messages.id"],
            name="agent_events_tenant_message_fkey",
            ondelete="cascade",
        ),
        sa.CheckConstraint("seq >= 1", name="agent_events_seq_check"),
        sa.CheckConstraint("length(btrim(type)) > 0", name="agent_events_type_check"),
    )

    for table in TABLES:
        enable_tenant_rls(table)


def downgrade() -> None:
    op.drop_table("agent_events")
    op.drop_table("agent_pending_actions")
    op.drop_table("agent_reviews")
    op.drop_table("agent_messages")
    op.drop_table("agent_conversations")
    op.execute(f"delete from jobs where {_in('kind', ADDED_JOB_KINDS)}")
    _set_job_kinds(OLD_JOB_KINDS)
    op.execute(f"delete from ai_routing where {_in('job', ADDED_AI_JOBS)}")
    _set_ai_jobs(OLD_AI_JOBS)
