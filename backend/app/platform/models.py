"""Platform tables (migration 0030). Not tenant-scoped: no row-level security."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    Numeric,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.documents.models import Base


class PlatformSettings(Base):
    """The one row (``id = 1``) of platform-wide AI and demo settings."""

    __tablename__ = "platform_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    api_key_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    api_key_last4: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean)
    monthly_cap_usd: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    demo_tenant_id: Mapped[uuid.UUID | None]
    platform_tenant_id: Mapped[uuid.UUID | None]
    demo_seed_day: Mapped[date | None] = mapped_column(Date)
    demo_seed: Mapped[int | None] = mapped_column(Integer)
    updated_by: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AiProvider(Base):
    """An AI provider the platform owner has connected (migration 0031). ``kind`` is
    ``claude`` or ``openai_compatible``; prices are USD per million tokens."""

    __tablename__ = "ai_providers"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    name: Mapped[str] = mapped_column(Text, unique=True)
    kind: Mapped[str] = mapped_column(Text)
    base_url: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    api_key_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    api_key_last4: Mapped[str | None] = mapped_column(Text)
    price_in_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    price_out_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    context_tokens: Mapped[int] = mapped_column(Integer)
    confirmed_by: Mapped[str | None] = mapped_column(Text)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    enabled: Mapped[bool] = mapped_column(Boolean, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_by: Mapped[str | None] = mapped_column(Text)


class AiRouting(Base):
    """Which provider does a job, and which one takes over when it fails."""

    __tablename__ = "ai_routing"

    job: Mapped[str] = mapped_column(Text, primary_key=True)
    primary_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ai_providers.id"))
    fallback_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ai_providers.id"))


class AiCompanyPin(Base):
    """A company pinned to one provider, whatever the routing says."""

    __tablename__ = "ai_company_pins"

    tenant_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    provider_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ai_providers.id"))


class AiEvalResult(Base):
    """One evaluation run of a provider's model on a job. Append only."""

    __tablename__ = "ai_eval_results"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    provider_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ai_providers.id", ondelete="CASCADE")
    )
    model: Mapped[str] = mapped_column(Text)
    # The provider's address when the result was recorded (migration 0033); null on older rows.
    base_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    job: Mapped[str] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(Text)
    score: Mapped[Decimal] = mapped_column(Numeric(5, 4))
    passed: Mapped[bool] = mapped_column(Boolean)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    ran_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AiUsage(Base):
    """One model call's tokens and estimated cost. Append only."""

    __tablename__ = "ai_usage"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tenant_id: Mapped[uuid.UUID]
    task: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    input_tokens: Mapped[int] = mapped_column(Integer)
    output_tokens: Mapped[int] = mapped_column(Integer)
    usd_estimate: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    provider: Mapped[str] = mapped_column(Text, server_default="Claude")
    job: Mapped[str] = mapped_column(Text, server_default="questions")
    outcome: Mapped[str] = mapped_column(Text, server_default="answered")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PlatformEvent(Base):
    """One thing the platform owner did. Append only."""

    __tablename__ = "platform_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    actor: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
