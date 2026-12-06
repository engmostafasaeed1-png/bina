import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    DateTime,
    ForeignKeyConstraint,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.documents.models import Base

# Money is Numeric(20, 4), index values Numeric(18, 6), the fixed portion and weights
# Numeric(7, 4), percentages Numeric(7, 2). Months are dates on the first day of the month. Every
# table is tenant-scoped by row-level security; the checks live in migration 0041_price_escalation.


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class EscalationSeries(Base):
    """A price index series of the tenant's library (for example a steel or cement index)."""

    __tablename__ = "escalation_series"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "name_en"),
    )

    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID]
    name_en: Mapped[str] = mapped_column(Text)
    name_ar: Mapped[str] = mapped_column(Text)
    country: Mapped[str] = mapped_column(Text)  # SA | EG | AE | QA | other
    source: Mapped[str] = mapped_column(Text, server_default=text("''"))
    unit: Mapped[str] = mapped_column(Text, server_default=text("''"))
    catalogue_key: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class EscalationIndexValue(Base):
    """The value of a series in one month: provisional until the publisher finalises it."""

    __tablename__ = "escalation_index_values"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "series_id", "month"),
        ForeignKeyConstraint(
            ["tenant_id", "series_id"],
            ["escalation_series.tenant_id", "escalation_series.id"],
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID]
    series_id: Mapped[uuid.UUID]
    month: Mapped[date]
    value: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    status: Mapped[str] = mapped_column(Text)  # provisional | final
    # The provisional figure a final value replaced (for the revision shown to the user).
    provisional_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    note: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class EscalationContract(Base):
    """The escalation setup of a project: contract figures, lag, fixed portion, threshold, cap."""

    __tablename__ = "escalation_contracts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "project_id"),
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID]
    project_id: Mapped[uuid.UUID]
    currency: Mapped[str] = mapped_column(Text)  # SAR | EGP | AED | QAR | USD
    contract_value: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    completion_date: Mapped[date]
    tender_date: Mapped[date | None]
    base_month: Mapped[date]
    lag_months: Mapped[int] = mapped_column(server_default=text("0"))
    fixed_portion: Mapped[Decimal] = mapped_column(Numeric(7, 4))
    threshold_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 2))
    threshold_mode: Mapped[str | None] = mapped_column(Text)  # excess | full (set with the pct)
    cap_pct: Mapped[Decimal | None] = mapped_column(Numeric(7, 2))
    pmo_party: Mapped[str | None] = mapped_column(Text)
    clause_text: Mapped[str | None] = mapped_column(Text)
    suggestion: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    suggested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class EscalationFormulaItem(Base):
    """One term of the formula: a series and its weight."""

    __tablename__ = "escalation_formula_items"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "contract_id", "series_id"),
        UniqueConstraint("tenant_id", "contract_id", "position"),
        ForeignKeyConstraint(
            ["tenant_id", "contract_id"],
            ["escalation_contracts.tenant_id", "escalation_contracts.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "series_id"], ["escalation_series.tenant_id", "escalation_series.id"]
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID]
    contract_id: Mapped[uuid.UUID]
    position: Mapped[int]
    series_id: Mapped[uuid.UUID]
    weight: Mapped[Decimal] = mapped_column(Numeric(7, 4))
    label: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class EscalationPeriod(Base):
    """The amount worked in one payment month."""

    __tablename__ = "escalation_periods"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id"),
        UniqueConstraint("tenant_id", "contract_id", "month"),
        ForeignKeyConstraint(
            ["tenant_id", "contract_id"],
            ["escalation_contracts.tenant_id", "escalation_contracts.id"],
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    tenant_id: Mapped[uuid.UUID]
    contract_id: Mapped[uuid.UUID]
    month: Mapped[date]
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    source: Mapped[str] = mapped_column(Text)  # manual | csv | pmo
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()
