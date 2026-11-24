"""Licence tables (migration 0015). Tenant-scoped by row-level security."""

import uuid
from datetime import date, datetime

from sqlalchemy import Date, DateTime, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.documents.models import Base


class Licence(Base):
    """An accepted licence file. Only ``file_text`` is trusted; the rest are query copies."""

    __tablename__ = "licences"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID]
    licence_id: Mapped[str] = mapped_column(Text)
    key_id: Mapped[str] = mapped_column(Text)
    file_text: Mapped[str] = mapped_column(Text)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    starts_on: Mapped[date] = mapped_column(Date)
    ends_on: Mapped[date] = mapped_column(Date)
    seat_mode: Mapped[str] = mapped_column(Text)
    accepted_by: Mapped[str] = mapped_column(Text)
    accepted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LicenceClock(Base):
    """The latest date the server has seen for a tenant; never moves back."""

    __tablename__ = "licence_clock"

    tenant_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    latest_seen: Mapped[date] = mapped_column(Date)


class LicenceSeat(Base):
    """A seat held by a user: in one module (per_module) or in the shared pool (``pooled``)."""

    __tablename__ = "licence_seats"

    tenant_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    seat_key: Mapped[str] = mapped_column(Text, primary_key=True)
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    assigned_by: Mapped[str] = mapped_column(Text)


class LicenceNotice(Base):
    """An expiry warning of one licence: claimed (``sending``), ``sent`` or ``skipped``."""

    __tablename__ = "licence_notices"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID]
    licence_row_id: Mapped[uuid.UUID]
    step: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
