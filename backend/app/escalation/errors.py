"""Refusals of the escalation API: ``{"detail", "code", ...extra}`` with the status of the
refusal."""

from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

MESSAGES: dict[str, str] = {
    "series_not_found": "Index series not found.",
    "series_name_taken": "A series with this English name already exists.",
    "series_in_use": "The series is used in a contract formula: remove it from the formula first.",
    "unknown_catalogue_key": "The catalogue entry is not in the catalogue.",
    "already_final": "A final index value cannot go back to provisional.",
    "duplicate_month": "A month appears more than once in the list.",
    "csv_invalid": "The file has rows that cannot be read; nothing was saved.",
    "file_too_large": "The file is larger than 1 MB.",
    "project_not_found": "Project not found.",
    "setup_required": "Save the contract setup first.",
    "base_month_required": "Give a base month or a tender date.",
    "threshold_mode_mismatch": "Give the threshold mode together with the threshold, or neither.",
    "weights_not_one": "The fixed portion and the weights must add up to exactly 1.0000.",
    "no_items": "The formula needs at least one index.",
    "too_many_items": "The formula can have at most 10 indices.",
    "duplicate_series": "A series can appear only once in the formula.",
    "clause_too_long": "The clause text is longer than 20,000 characters.",
    "bad_weight": "Each weight must be above 0 and the fixed portion cannot be negative.",
}


class EscalationError(Exception):
    def __init__(self, status: int, code: str, extra: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.extra = extra or {}


async def escalation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, EscalationError)
    return JSONResponse(
        status_code=exc.status,
        content={"detail": MESSAGES[exc.code], "code": exc.code, **exc.extra},
    )
