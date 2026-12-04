"""Refusals of the escrow API: ``{"detail", "code"}`` with the status of the refusal."""

from fastapi import Request
from fastapi.responses import JSONResponse

MESSAGES: dict[str, str] = {
    "escrow_not_available": "Escrow is not available for this project.",
    "no_account": "Set up the escrow account first.",
    "stage_has_draw": "A stage with a draw cannot be removed or have its release changed.",
    "unknown_stage": "A stage in the list does not belong to this account.",
    "unknown_file": "The file is not one of this project's escrow files.",
    "file_not_found": "File not found.",
    "schedule_exists": "The project has a P6 schedule: expected progress comes from it.",
    "too_large": "The file is larger than 25 MB.",
}


class EscrowError(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


async def escrow_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, EscrowError)
    return JSONResponse(
        status_code=exc.status, content={"detail": MESSAGES[exc.code], "code": exc.code}
    )
