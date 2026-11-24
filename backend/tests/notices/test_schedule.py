"""The reminder schedule of a clock: 14, 7, 3, 1 days before, and the overdue day, at 08:00."""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from app.notices.clocks import SKIPPED_REASON, PlannedStep, plan_steps, urgency

RIYADH = ZoneInfo("Asia/Riyadh")
DUE = date(2027, 3, 31)


def at8(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, 8, tzinfo=RIYADH)


def test_plan_steps_all_future() -> None:
    now = datetime(2027, 3, 4, 9, tzinfo=RIYADH)

    steps = plan_steps(DUE, now, RIYADH)

    assert steps == [
        PlannedStep("d14", at8(date(2027, 3, 17)), "pending", None),
        PlannedStep("d7", at8(date(2027, 3, 24)), "pending", None),
        PlannedStep("d3", at8(date(2027, 3, 28)), "pending", None),
        PlannedStep("d1", at8(date(2027, 3, 30)), "pending", None),
        PlannedStep("overdue", at8(date(2027, 4, 1)), "pending", None),
    ]
    # 08:00 tenant time is 05:00 UTC in Riyadh (no daylight saving).
    assert steps[0].send_at.astimezone(UTC) == datetime(2027, 3, 17, 5, tzinfo=UTC)
    assert all(s.send_at.tzinfo is not None for s in steps)


def test_plan_steps_2_days_left_skips_and_adds_new_deadline() -> None:
    now = datetime(2027, 3, 29, 10, 30, tzinfo=RIYADH)

    steps = plan_steps(DUE, now, RIYADH)

    assert steps == [
        PlannedStep("d14", at8(date(2027, 3, 17)), "skipped", SKIPPED_REASON),
        PlannedStep("d7", at8(date(2027, 3, 24)), "skipped", SKIPPED_REASON),
        PlannedStep("d3", at8(date(2027, 3, 28)), "skipped", SKIPPED_REASON),
        PlannedStep("d1", at8(date(2027, 3, 30)), "pending", None),
        PlannedStep("overdue", at8(date(2027, 4, 1)), "pending", None),
        PlannedStep("new_deadline", now, "pending", None),
    ]
    assert SKIPPED_REASON == "clock started after this step"


def test_plan_steps_already_overdue() -> None:
    now = datetime(2027, 4, 3, 12, tzinfo=UTC)  # the overdue step went by on 1 April

    steps = plan_steps(DUE, now, RIYADH)

    assert [(s.step, s.status) for s in steps] == [
        ("d14", "skipped"),
        ("d7", "skipped"),
        ("d3", "skipped"),
        ("d1", "skipped"),
        ("overdue", "skipped"),
        ("new_deadline", "pending"),
    ]
    assert all(s.reason == SKIPPED_REASON for s in steps[:5])
    assert steps[-1].send_at == now


def test_step_due_exactly_now_is_skipped() -> None:
    now = at8(date(2027, 3, 17))

    steps = plan_steps(DUE, now, RIYADH)

    assert [(s.step, s.status) for s in steps][:2] == [("d14", "skipped"), ("d7", "pending")]
    assert steps[-1].step == "new_deadline"


def test_plan_steps_needs_an_aware_now() -> None:
    with pytest.raises(ValueError):
        plan_steps(DUE, datetime(2027, 3, 4, 9), RIYADH)


@pytest.mark.parametrize(
    ("days_left", "band"),
    [(-1, "overdue"), (0, "le7"), (7, "le7"), (8, "le14"), (14, "le14"), (15, "later")],
)
def test_urgency_bands(days_left: int, band: str) -> None:
    assert urgency(days_left) == band
