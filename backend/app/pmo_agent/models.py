"""The PMO agent tables (migration 0043). Every table is tenant-scoped by row-level security.

A conversation belongs to a project, or to the whole portfolio (``project_id`` null), and is
private to the person who started it. Its messages are numbered (``seq``) and kept in the
provider-neutral shape, so the model can change between turns. An assistant message's ``status``
says whether its turn finished; ``refs`` maps the short ids in the answer to the records they
stand for, ``visuals`` holds its charts and ``tier`` says which speed answered. Stream events
hang off a message through a composite key on ``(tenant_id, message_id)``.

The value sets below are the database check constraints of migration 0043.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import (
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

MESSAGE_ROLES: Final = ("user", "assistant")
MESSAGE_STATUSES: Final = ("streaming", "done", "incomplete", "error")
TIERS: Final = ("quick", "deep")


class PmoAgentConversation(Base):
    """One chat with the PMO agent about a project, or about the portfolio."""

    __tablename__ = "pmo_agent_conversations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        Index(
            "pmo_agent_conversations_owner_idx",
            "tenant_id",
            "created_by",
            "project_id",
            "updated_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    # null: a conversation about the whole portfolio
    project_id: Mapped[uuid.UUID | None]
    created_by: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PmoAgentMessage(Base):
    """One message of a conversation: the person's or the assistant's turn."""

    __tablename__ = "pmo_agent_messages"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("conversation_id", "seq"),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["pmo_agent_conversations.tenant_id", "pmo_agent_conversations.id"],
        ),
        Index("pmo_agent_messages_conversation_idx", "tenant_id", "conversation_id", "seq"),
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
    # steps, shown text, stop reason and prompt version
    content: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # the figure check: the sentences whose numbers no tool result backs
    figure_flags: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    # the citation map: short ids in the answer to the records they stand for
    refs: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # the charts the answer shows
    visuals: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    model: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str | None] = mapped_column(Text)
    tier: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    usd_estimate: Mapped[Decimal] = mapped_column(Numeric(12, 6), server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PmoAgentEvent(Base):
    """One event of a turn's stream, in order, so a reloaded browser can replay it."""

    __tablename__ = "pmo_agent_events"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("message_id", "seq"),
        ForeignKeyConstraint(
            ["tenant_id", "message_id"], ["pmo_agent_messages.tenant_id", "pmo_agent_messages.id"]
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
