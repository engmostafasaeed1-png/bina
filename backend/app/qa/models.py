import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKeyConstraint, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.documents.models import Base


class Question(Base):
    """One question asked of a document. Tenant-scoped by row-level security (migration 0004).

    ``answer`` keeps the model's raw parts (and the user-facing message) for audit and debugging,
    even when the status is ``no_source`` and nothing is shown to the user.
    """

    __tablename__ = "questions"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "document_id"], ["documents.tenant_id", "documents.id"]),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[uuid.UUID]
    document_id: Mapped[uuid.UUID]
    asked_by: Mapped[str] = mapped_column(Text)
    asked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    question: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    answer: Mapped[dict[str, Any]] = mapped_column(JSONB)
    model: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    # Where the answer came from (migration 0032): the provider's display name and how its
    # citations were checked (native or quotes). Null on failed results and older rows.
    ai_provider: Mapped[str | None] = mapped_column(Text)
    ai_verification: Mapped[str | None] = mapped_column(Text)
