"""Request and response bodies of the escalation API."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.escalation.calc import Mode, Status

Country = Literal["SA", "EG", "AE", "QA", "other"]
Currency = Literal["SAR", "EGP", "AED", "QAR", "USD"]
PeriodSource = Literal["manual", "csv", "pmo"]
Wording = Literal["exposure", "claimable"]

# Stored as Numeric(20, 4), Numeric(7, 4) and Numeric(7, 2): more places are refused, never
# rounded (the exact-sum check of the formula must run on what will be stored).
Money = Annotated[Decimal, Field(ge=0, max_digits=20, decimal_places=4, allow_inf_nan=False)]
Weight = Annotated[Decimal, Field(gt=0, le=1, max_digits=7, decimal_places=4, allow_inf_nan=False)]
Fixed = Annotated[Decimal, Field(ge=0, le=1, max_digits=7, decimal_places=4, allow_inf_nan=False)]
Percent = Annotated[Decimal, Field(ge=0, le=100, max_digits=7, decimal_places=2)]

# Index values are stored as Numeric(18, 6): more than 6 places is refused, never rounded.
IndexValue = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=6, allow_inf_nan=False)]


class SeriesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name_en: Annotated[str, Field(min_length=1, max_length=200)]
    name_ar: Annotated[str, Field(min_length=1, max_length=200)]
    country: Country
    source: Annotated[str, Field(max_length=500)] = ""
    unit: Annotated[str, Field(max_length=100)] = ""
    catalogue_key: str | None = None


class SeriesView(BaseModel):
    id: uuid.UUID
    name_en: str
    name_ar: str
    country: Country
    source: str
    unit: str
    catalogue_key: str | None
    latest_month: date | None = None
    latest_value: Decimal | None = None
    latest_status: Status | None = None


class ValueIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    month: date
    value: IndexValue
    status: Status
    note: Annotated[str, Field(max_length=500)] | None = None

    @field_validator("month")
    @classmethod
    def _first_day(cls, month: date) -> date:
        if month.day != 1:
            raise ValueError("month must be the first day of the month")
        return month


class ValueView(BaseModel):
    month: date
    value: Decimal
    status: Status
    provisional_value: Decimal | None
    note: str | None


class ValuesSaved(BaseModel):
    created: int
    updated: int


def _first_day(month: date) -> date:
    if month.day != 1:
        raise ValueError("month must be the first day of the month")
    return month


class ItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    series_id: uuid.UUID
    weight: Weight
    label: Annotated[str, Field(max_length=200)] | None = None


class ContractIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    currency: Currency
    contract_value: Annotated[
        Decimal, Field(gt=0, max_digits=20, decimal_places=4, allow_inf_nan=False)
    ]
    completion_date: date
    tender_date: date | None = None
    base_month: date | None = None
    lag_months: Annotated[int, Field(ge=0, le=12)] = 0
    fixed_portion: Fixed
    items: Annotated[list[ItemIn], Field(max_length=50)]
    threshold_pct: Percent | None = None
    threshold_mode: Mode | None = None
    cap_pct: Annotated[Decimal, Field(gt=0, le=100, max_digits=7, decimal_places=2)] | None = None
    pmo_party: Annotated[str, Field(max_length=200)] | None = None

    @field_validator("base_month")
    @classmethod
    def _base_first_day(cls, month: date | None) -> date | None:
        return None if month is None else _first_day(month)


class PeriodIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    month: date
    amount: Money
    source: PeriodSource = "manual"
    note: Annotated[str, Field(max_length=500)] | None = None

    @field_validator("month")
    @classmethod
    def _first(cls, month: date) -> date:
        return _first_day(month)


class PmoProposal(BaseModel):
    rows: list[PeriodIn]
    skipped_other_currency: int
    skipped_negative_months: list[date] = []  # months whose invoices net below zero


class ItemView(BaseModel):
    series_id: uuid.UUID
    name_en: str
    name_ar: str
    weight: Decimal
    label: str | None
    base_value: Decimal | None = None


class PeriodRow(BaseModel):
    month: date
    amount: Decimal
    source: PeriodSource
    note: str | None


class ContractView(BaseModel):
    id: uuid.UUID
    currency: Currency
    contract_value: Decimal
    completion_date: date
    tender_date: date | None
    base_month: date
    lag_months: int
    fixed_portion: Decimal
    threshold_pct: Decimal | None
    threshold_mode: Mode | None
    cap_pct: Decimal | None
    pmo_party: str | None
    periods: list[PeriodRow]


class PeriodView(BaseModel):
    month: date
    index_month: date
    amount: Decimal
    pn: Decimal | None
    factor: Decimal | None
    adjustment: Decimal | None
    cumulative: Decimal
    provisional: bool
    capped: bool
    revision: Decimal | None
    missing: list[uuid.UUID]
    index_values: dict[uuid.UUID, Decimal | None] = {}  # Iᵢn per series at index_month


class ForecastView(BaseModel):
    remaining_value: Decimal
    months: int
    monthly_amount: Decimal
    pn: Decimal | None
    adjustment: Decimal | None
    provisional: bool
    exposure: Decimal | None


class RatioSeries(BaseModel):
    series_id: uuid.UUID
    points: list[tuple[date, Decimal | None]]


class ResultsView(BaseModel):
    periods: list[PeriodView]
    cumulative: Decimal
    cap_amount: Decimal | None
    cap_used_pct: Decimal | None
    forecast: ForecastView
    latest_pn: Decimal | None
    ratios: list[RatioSeries]


class WarningView(BaseModel):
    code: Literal["threshold_crossed", "index_missing", "cap_near"]
    severity: Literal["warn", "info"]
    month: date | None = None
    figures: dict[str, Any]


class SuggestIn(BaseModel):
    """The pasted clause text. Its length is checked in the endpoint (422 ``clause_too_long``)."""

    model_config = ConfigDict(extra="forbid")

    clause_text: str = Field(min_length=1)


class SuggestionView(BaseModel):
    status: Literal["pending", "ready", "skipped", "failed"]
    suggestion: dict[str, Any] | None = None
    suggested_at: datetime | None = None


class EscalationView(BaseModel):
    contract: ContractView | None
    items: list[ItemView]
    results: ResultsView | None
    warnings: list[WarningView]
    wording: Wording
    pmo_available: bool
    claims_link: str | None = None
    suggestion: SuggestionView | None = None
