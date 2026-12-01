"""The tender agent tables (migration 0036). Every table is tenant-scoped by row-level security.

A conversation belongs to a tender. Its messages are numbered (``seq``) and kept in the
provider-neutral shape (text, tool calls, tool results, citations), so the model can change
between turns. An assistant message's ``status`` says whether its turn finished. Reviews,
pending actions and stream events hang off a message through composite keys on
``(tenant_id, message_id)``.

The value sets below are the database check constraints of migration 0036.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.documents.models import Base

MESSAGE_ROLES: Final = ("user", "assistant", "tool")
MESSAGE_STATUSES: Final = ("streaming", "done", "incomplete", "error")
REVIEW_VERDICTS: Final = ("agrees", "disagrees", "unsure")
ACTION_STATUSES: Final = ("proposed", "confirmed", "cancelled", "done", "failed")


class AgentConversation(Base):
    """One chat with the agent about a tender."""

    __tablename__ = "agent_conversations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "tender_id"], ["tenders.tenant_id", "tenders.id"]),
        Index("agent_conversations_tender_idx", "tenant_id", "tender_id", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    tender_id: Mapped[uuid.UUID]
    title: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AgentMessage(Base):
    """One message of a conversation: the person's, the assistant's turn, or a tool result."""

    __tablename__ = "agent_messages"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("conversation_id", "seq"),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["agent_conversations.tenant_id", "agent_conversations.id"],
        ),
        Index("agent_messages_conversation_idx", "tenant_id", "conversation_id", "seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    conversation_id: Mapped[uuid.UUID]
    seq: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'done'"))
    error_code: Mapped[str | None] = mapped_column(Text)
    # text, tool calls (id, name, input), tool results (trimmed to 8 kB each) and citations
    content: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # the figure check: the sentences whose numbers no tool or calculator result backs
    figure_flags: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    model: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    usd_estimate: Mapped[Decimal] = mapped_column(Numeric(12, 6), server_default=text("0"))
    # the queue job running the turn
    job_id: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AgentReview(Base):
    """A second opinion on an assistant message."""

    __tablename__ = "agent_reviews"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "message_id"], ["agent_messages.tenant_id", "agent_messages.id"]
        ),
        Index("agent_reviews_message_idx", "tenant_id", "message_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    message_id: Mapped[uuid.UUID]
    provider: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    verdict: Mapped[str] = mapped_column(Text)
    reasons: Mapped[str] = mapped_column(Text)
    # the reviewer is the same model as the answer's: a weaker second opinion
    same_model: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AgentPendingAction(Base):
    """An action tool the agent proposed. It runs only when a person confirms it."""

    __tablename__ = "agent_pending_actions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "message_id"], ["agent_messages.tenant_id", "agent_messages.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "run_id"], ["tender_ai_runs.tenant_id", "tender_ai_runs.id"]
        ),
        Index("agent_pending_actions_message_idx", "tenant_id", "message_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    message_id: Mapped[uuid.UUID]
    tool: Mapped[str] = mapped_column(Text)
    input: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    estimate: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # the agent had read bidder or web text before it proposed this
    untrusted_context: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    status: Mapped[str] = mapped_column(Text, server_default=text("'proposed'"))
    # the run a confirmed action started
    run_id: Mapped[uuid.UUID | None]
    decided_by: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AgentEvent(Base):
    """One event of a turn's stream, in order, so a reloaded browser can replay it."""

    __tablename__ = "agent_events"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("message_id", "seq"),
        ForeignKeyConstraint(
            ["tenant_id", "message_id"], ["agent_messages.tenant_id", "agent_messages.id"]
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    message_id: Mapped[uuid.UUID]
    seq: Mapped[int] = mapped_column(Integer)
    type: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
