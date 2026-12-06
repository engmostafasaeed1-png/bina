"""Request and response bodies of the escalation API."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.escalation.calc import Status

Country = Literal["SA", "EG", "AE", "QA", "other"]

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
