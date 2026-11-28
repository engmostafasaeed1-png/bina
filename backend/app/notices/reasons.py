"""Stable codes for the reasons Bina writes itself, so the UI can say them in the user's language.

Reasons are stored as English text, and the API keeps sending that text. These functions read
it back into codes. A reminder step's reason is one or more parts joined by "; ". Each part is a
fixed phrase, optionally followed by an error class "(Name)" and an attempt "(attempt N)". A
reason with any part that is not a known phrase gets no codes, and the UI shows its text as is.
A clock's start reason is a fixed system phrase, or a person's own words (no code).
"""

import re
from dataclasses import dataclass

from app.notices import clocks, reminders

# The phrases written by clocks.py, reminders.py and claim_due_reminders (migration 0012).
_STEP_PHRASES: dict[str, str] = {
    clocks.SKIPPED_REASON: "started_after_step",
    clocks.START_CHANGED_REASON: "start_changed",
    clocks.NOTICE_SENT_REASON: "notice_sent",
    clocks.WITHDRAWN_REASON: "withdrawn",
    clocks.MAYBE_DELIVERED_NOTE: "maybe_delivered",
    reminders.NOT_RUNNING_REASON: "not_running",
    reminders.WATCHING_REASON: "watching",
    reminders.RESENT_REASON: "resent",
    reminders.OWNER_MISSING_REASON: "owner_missing",
    reminders.OWNER_NO_EMAIL_REASON: "owner_no_email",
    reminders.NO_RECIPIENTS_REASON: "no_recipients",
    reminders.DIRECTORY_DOWN: "directory_unavailable",
    reminders.SEND_FAILED_REASON: "send_failed",
    reminders.WORKER_ERROR_REASON: "worker_error",
    reminders.WILL_RETRY_REASON: "will_retry",
    reminders.INTERRUPTED_LAST_REASON: "interrupted_last_attempt",
    reminders.MAY_NOT_HAVE_BEEN_SENT_NOTE: "may_not_have_been_sent",
}
_PART = re.compile(
    r"(?P<phrase>[a-z][a-z ]*[a-z])"
    r"(?: \((?P<detail>[A-Za-z_][A-Za-z0-9_.]*)\))?"
    r"(?: \(attempt (?P<attempt>\d+)\))?"
)
_GAVE_UP = re.compile(r"gave up after (?P<count>\d+) attempts")
_FOLLOW_ON = re.compile(
    "^" + re.escape(clocks.FOLLOW_ON_REASON).replace(r"\{clause_ref\}", "(?P<ref>.+)") + "$"
)
_RECEIVED_FOLLOW_ON = re.compile(
    "^"
    + re.escape(clocks.RECEIVED_FOLLOW_ON_REASON).replace(r"\{clause_ref\}", "(?P<ref>.+)")
    + "$"
)


@dataclass(frozen=True)
class ReasonCode:
    """One part of a system reason: its code, and the numbers or clause it names."""

    code: str
    attempt: int | None = None  # the attempt a retry note is about
    count: int | None = None  # how many attempts were made before giving up
    clause_ref: str | None = None  # the clause whose notice was marked sent, or received


def _part_code(part: str) -> ReasonCode | None:
    if gave_up := _GAVE_UP.fullmatch(part):
        return ReasonCode("gave_up", count=int(gave_up["count"]))
    match = _PART.fullmatch(part)
    if match is None or (code := _STEP_PHRASES.get(match["phrase"])) is None:
        return None
    attempt = match["attempt"]
    return ReasonCode(code, attempt=None if attempt is None else int(attempt))


def step_reason_codes(reason: str | None) -> list[ReasonCode] | None:
    """The codes of a reminder step's reason, or ``None`` when it has none or one part is not
    a known phrase."""
    if not reason:
        return None
    codes = [_part_code(part.strip()) for part in reason.split(";")]
    if any(code is None for code in codes):
        return None
    return [code for code in codes if code is not None]


def start_reason_code(reason: str) -> ReasonCode | None:
    """The code of a clock's start reason when the system wrote it, else ``None``."""
    if reason == clocks.EVENT_DATE_REASON:
        return ReasonCode("event_date")
    if reason == clocks.ENTERED_REASON:
        return ReasonCode("entered_when_confirming")
    if reason == clocks.NO_START_REASON:
        return ReasonCode("no_start")
    if follow_on := _FOLLOW_ON.fullmatch(reason):
        return ReasonCode("follow_on", clause_ref=follow_on["ref"])
    if received := _RECEIVED_FOLLOW_ON.fullmatch(reason):
        return ReasonCode("received_follow_on", clause_ref=received["ref"])
    return None
