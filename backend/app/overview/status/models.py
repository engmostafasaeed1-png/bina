import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Text,
    UniqueConstraint,
    desc,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.documents.models import Base

# Tenant-scoped by row-level security; the checks live in migration 0043_status_summaries.


class ProjectStatusSummary(Base):
    """One requested AI status summary of a project, and its result once written."""

    __tablename__ = "project_status_summaries"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            ondelete="CASCADE",
        ),
        Index(
            "project_status_summaries_project_idx", "tenant_id", "project_id", desc("created_at")
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    status: Mapped[str] = mapped_column(Text)  # queued | running | done | failed | skipped
    # How the Arabic is written: msa | saudi | egyptian (0045_status_summary_arabic_style)
    arabic_style: Mapped[str] = mapped_column(Text, default="msa", server_default=text("'msa'"))
    error_code: Mapped[str | None] = mapped_column(Text)
    requested_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    headline: Mapped[str | None] = mapped_column(Text)
    sections: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    figures: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    unmatched: Mapped[list[str]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    model: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str | None] = mapped_column(Text)
