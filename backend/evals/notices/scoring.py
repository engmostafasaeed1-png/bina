"""Scoring for the notices accuracy evaluation: duties, letter events and due dates.

- Duties match on (normalised clause_ref, kind, owed_by). A right duty on the wrong side is a
  miss. A matched duty with a different period (value, unit or month calendar) is a miss: it
  counts against recall and precision.
- Events match on (normalised duty_clause_ref, kind, side of the linked duty) and the exact
  event date.
- A due date is correct when the start plus the extracted period gives the expected due date
  (``app.notices.calendar.compute_due``, default Friday-Saturday weekend, no holidays).
"""

from dataclasses import dataclass, field
from datetime import date

from app.notices.calendar import Period, WorkCalendar, compute_due
from app.notices.letters import normalise_ref
from app.notices.sides import OwedBy


def same_ref(a: str, b: str) -> bool:
    """Clause references that name the same clause ("Sub-Clause 20.2.1" and "20.2.1")."""
    return normalise_ref(a) == normalise_ref(b)


@dataclass(frozen=True)
class Duty:
    clause_ref: str
    kind: str
    period_value: int | None
    period_unit: str | None
    month_calendar: str | None
    owed_by: OwedBy = "us"  # last, with a default: built positionally (ruling F21)

    def key(self) -> tuple[str, str, OwedBy]:
        return normalise_ref(self.clause_ref), self.kind, self.owed_by

    def period(self) -> tuple[int | None, str | None, str | None]:
        calendar = self.month_calendar if self.period_unit == "months" else None
        return self.period_value, self.period_unit, calendar

    def period_text(self) -> str:
        if self.period_value is None:
            return "no period"
        unit = self.period_unit or "?"
        calendar = f" {self.month_calendar}" if self.period_unit == "months" else ""
        return f"{self.period_value} {unit}{calendar}"

    def label(self) -> str:
        """The duty as the run's detail lines show it: clause, kind, side."""
        return f"{self.clause_ref} {self.kind} [{self.owed_by}]"


@dataclass
class DutyScore:
    expected: int
    found: int
    correct: int
    pairs: list[tuple[Duty, Duty]] = field(default_factory=list)  # (expected, found) correct
    wrong_period: list[tuple[Duty, Duty]] = field(default_factory=list)  # (expected, found)
    missed: list[Duty] = field(default_factory=list)  # expected, nothing under its key
    extra: list[Duty] = field(default_factory=list)  # found, no expected duty under its key

    @property
    def recall(self) -> float:
        return self.correct / self.expected if self.expected else 1.0

    @property
    def precision(self) -> float:
        return self.correct / self.found if self.found else 1.0


def score_duties(expected: list[Duty], found: list[Duty]) -> DutyScore:
    """Pair each expected duty with at most one found duty.

    Exact matches (same key and period) are paired first, so a clause with several duties of
    one kind (20.2.6: monthly updates and the final claim) pairs each with its own record.
    Left-over found duties under an expected key are paired as wrong-period misses.
    """
    score = DutyScore(expected=len(expected), found=len(found), correct=0)
    unused = list(found)
    unmatched: list[Duty] = []
    for want in expected:
        hit = next(
            (f for f in unused if f.key() == want.key() and f.period() == want.period()), None
        )
        if hit is None:
            unmatched.append(want)
            continue
        unused.remove(hit)
        score.pairs.append((want, hit))
    score.correct = len(score.pairs)
    for want in unmatched:
        near = next((f for f in unused if f.key() == want.key()), None)
        if near is None:
            score.missed.append(want)
        else:
            unused.remove(near)
            score.wrong_period.append((want, near))
    score.extra = unused
    return score


@dataclass(frozen=True)
class Event:
    duty_clause_ref: str | None  # None: the event links to no duty
    kind: str
    event_date: date | None
    owed_by: OwedBy = "us"  # the side of the duty it links to (ruling F3)

    def key(self) -> tuple[str, str, OwedBy] | None:
        if self.duty_clause_ref is None:
            return None
        return normalise_ref(self.duty_clause_ref), self.kind, self.owed_by


@dataclass
class EventScore:
    expected: int
    found: int
    hits: int
    matched: list[tuple[Event, Event]] = field(default_factory=list)  # (expected, found)

    @property
    def recall(self) -> float:
        return self.hits / self.expected if self.expected else 1.0

    @property
    def extra(self) -> int:
        return self.found - self.hits


def score_events(expected: list[Event], found: list[Event]) -> EventScore:
    score = EventScore(expected=len(expected), found=len(found), hits=0)
    unused = list(found)
    for want in expected:
        hit = next(
            (f for f in unused if f.key() == want.key() and f.event_date == want.event_date),
            None,
        )
        if hit is not None:
            unused.remove(hit)
            score.matched.append((want, hit))
    score.hits = len(score.matched)
    return score


def due_correct(start: date, duty: Duty, due: date, work: WorkCalendar | None = None) -> bool:
    """Whether ``start`` plus the duty's period gives ``due``; a duty without a period never."""
    if duty.period_value is None or duty.period_unit is None:
        return False
    try:
        period = Period(
            duty.period_value,
            duty.period_unit,  # type: ignore[arg-type]  # validated by Period itself
            duty.month_calendar if duty.period_unit == "months" else None,  # type: ignore[arg-type]
        )
        return compute_due(start, period, work or WorkCalendar()).due == due
    except ValueError:
        return False
