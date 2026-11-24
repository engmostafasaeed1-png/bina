"""Stable codes for system-written reasons, read back from the stored English text."""

import pytest

from app.notices.reasons import ReasonCode, start_reason_code, step_reason_codes


@pytest.mark.parametrize(
    ("reason", "codes"),
    [
        (None, None),
        ("", None),
        ("clock started after this step", [ReasonCode("started_after_step")]),
        ("start date changed", [ReasonCode("start_changed")]),
        ("notice sent", [ReasonCode("notice_sent")]),
        ("clock withdrawn", [ReasonCode("withdrawn")]),
        (
            "clock no longer running; an earlier attempt may have been delivered",
            [ReasonCode("not_running"), ReasonCode("maybe_delivered")],
        ),
        ("resent after interruption", [ReasonCode("resent")]),
        (
            "resent after interruption; owner not found in directory",
            [ReasonCode("resent"), ReasonCode("owner_missing")],
        ),
        ("owner has no email address", [ReasonCode("owner_no_email")]),
        ("no recipients", [ReasonCode("no_recipients")]),
        (
            "email send failed (ConnectionRefusedError) (attempt 2); will retry; "
            "an earlier attempt may have been delivered",
            [
                ReasonCode("send_failed", attempt=2),
                ReasonCode("will_retry"),
                ReasonCode("maybe_delivered"),
            ],
        ),
        (
            "email send failed (SMTPDataError); gave up after 5 attempts",
            [ReasonCode("send_failed"), ReasonCode("gave_up", count=5)],
        ),
        (
            "user directory unavailable (attempt 1); will retry",
            [ReasonCode("directory_unavailable", attempt=1), ReasonCode("will_retry")],
        ),
        (
            "worker error (KeyError); gave up after 5 attempts",
            [ReasonCode("worker_error"), ReasonCode("gave_up", count=5)],
        ),
        (
            "interrupted on the last attempt; it may or may not have been sent",
            [ReasonCode("interrupted_last_attempt"), ReasonCode("may_not_have_been_sent")],
        ),
        # Anything not written by Bina itself keeps its text: no codes.
        ("cancelled by the test suite", None),
        ("notice sent; something else", None),
    ],
)
def test_step_reason_codes(reason: str | None, codes: list[ReasonCode] | None) -> None:
    assert step_reason_codes(reason) == codes


def test_start_reason_codes() -> None:
    assert start_reason_code("Event date") == ReasonCode("event_date")
    assert start_reason_code("Entered when confirming") == ReasonCode("entered_when_confirming")
    assert start_reason_code("Notice under 20.2.1 marked sent") == ReasonCode(
        "follow_on", clause_ref="20.2.1"
    )
    # A person's own reason for a start-date change has no code.
    assert start_reason_code("Letter dated 10 March.") is None
