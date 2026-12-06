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
    "draw_not_found": "Draw not found.",
    "unknown_certificate": "A certificate in the list is not one of this account's certificates.",
    "unknown_document": "A document in the list is not one of this project's documents.",
    "amount_needed": "Enter the requested amount, or the collected amount to get a suggestion.",
    "amount_paid_needed": "Enter the amount paid to mark the draw as paid.",
    "amount_paid_unexpected": "The amount paid is entered only when marking the draw as paid.",
    "draw_locked": "Amounts, certificates and evidence can only change while the draw is a draft.",
    "nothing_to_change": "Nothing to change: send at least one field.",
    "statement_line_not_found": "Statement line not found.",
    "unknown_draw": "The draw is not one of this account's draws.",
    "line_not_outgoing": "Only a payment out of the account can be matched to a draw.",
    "draw_not_payable": "A draw can be matched to a bank line only once it is approved or paid.",
    "draw_already_matched": "The draw is already matched to another bank line.",
    "bad_transition": "The draw cannot move to that status from where it is.",
    "draw_not_draft": "Only a draft draw can be deleted.",
    "payment_not_found": "Payment not found.",
    "import_not_found": "Escrow import not found.",
    "pack_too_large": "The draw's files together are larger than 200 MB: attach fewer files.",
    "import_not_done": "Only an escrow import that finished loading can be undone.",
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
