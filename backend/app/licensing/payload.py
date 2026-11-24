"""The signed licence payload and its validation."""

import json
from datetime import date, datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.licensing.catalogue import MODULES
from app.licensing.envelope import LicenceFileError


class LicencePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    licence_id: str = Field(min_length=1, max_length=100)
    customer_name: str
    tenant_id: UUID
    edition: Literal["saas", "on_premise"]
    seat_mode: Literal["pooled", "per_module"]
    seats: int | None = None  # pooled only
    modules: list[str] | dict[str, int]
    starts_on: date
    ends_on: date
    grace_days: int = Field(default=30, ge=0, le=365)
    issued_at: datetime
    notes: str = ""

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.issued_at.tzinfo is None or self.issued_at.utcoffset() is None:
            raise ValueError("issued_at must carry a timezone")
        if self.starts_on > self.ends_on:
            raise ValueError("starts_on must not be after ends_on")
        if self.seat_mode == "pooled":
            if not isinstance(self.modules, list):
                raise ValueError("a pooled licence lists its modules")
            if self.seats is None or self.seats < 1:
                raise ValueError("a pooled licence needs seats >= 1")
        else:
            if not isinstance(self.modules, dict):
                raise ValueError("a per_module licence maps each module to its seats")
            if any(count < 1 for count in self.modules.values()):
                raise ValueError("every per_module seat count must be >= 1")
        return self


def parse_payload(raw: bytes) -> tuple[LicencePayload, list[str]]:
    """Validate payload bytes; unknown module keys are dropped with a warning each."""
    try:
        payload = LicencePayload.model_validate(json.loads(raw))
    except (ValueError, ValidationError) as exc:  # JSONDecodeError and UnicodeError are ValueErrors
        raise LicenceFileError("invalid_payload") from exc
    known = set(MODULES)
    warnings = [f"Unknown module '{m}' ignored" for m in payload.modules if m not in known]
    if isinstance(payload.modules, list):
        kept: list[str] | dict[str, int] = [m for m in payload.modules if m in known]
    else:
        kept = {m: n for m, n in payload.modules.items() if m in known}
    return payload.model_copy(update={"modules": kept}), warnings
