"""Notice due dates in Gregorian and Hijri (Umm al-Qura) calendars.

Every deadline in the product is computed here. Rules:

- calendar days: start + n.
- working days: count n days forward from the start (the start day is not counted); a day
  counts only if it is neither a weekend day nor a holiday.
- months: the same day number in the target month, else that month's last day. Hijri months
  use Umm al-Qura month lengths (``hijridate``).

A due date on a weekend or holiday is flagged, never moved. Dates outside the Umm al-Qura
table (1924-08-01 to 2077-11-16) raise ``ValueError``, because every due date is shown in both
calendars.
"""

import calendar as _gregorian
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Literal

from hijridate import Gregorian, Hijri
from hijridate.ummalqura import GREGORIAN_RANGE, HIJRI_RANGE

PeriodUnit = Literal["calendar_days", "working_days", "months"]
MonthCalendar = Literal["gregorian", "hijri"]
Lang = Literal["en", "ar"]

_MIN_DATE = date(*GREGORIAN_RANGE[0])
_MAX_DATE = date(*GREGORIAN_RANGE[1])
_MIN_HIJRI_YEAR = HIJRI_RANGE[0][0]
_MAX_HIJRI_YEAR = HIJRI_RANGE[1][0]
_RANGE_TEXT = (
    f"{_MIN_DATE.isoformat()} to {_MAX_DATE.isoformat()} "
    f"(1 Muharram {_MIN_HIJRI_YEAR} to 30 Dhu al-Hijjah {_MAX_HIJRI_YEAR} AH)"
)

_GREGORIAN_MONTHS_EN = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)  # fmt: skip
_GREGORIAN_MONTHS_AR = (
    "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
    "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر",
)  # fmt: skip
_HIJRI_MONTHS_EN = (
    "Muharram", "Safar", "Rabiʻ al-Awwal", "Rabiʻ al-Akhir", "Jumada al-Ula",
    "Jumada al-Akhirah", "Rajab", "Shaʻban", "Ramadan", "Shawwal", "Dhu al-Qaʻdah",
    "Dhu al-Hijjah",
)  # fmt: skip
# Month names as printed on the Umm al-Qura calendar.
_HIJRI_MONTHS_AR = (
    "محرم", "صفر", "ربيع الأول", "ربيع الآخر", "جمادى الأولى", "جمادى الآخرة",
    "رجب", "شعبان", "رمضان", "شوال", "ذو القعدة", "ذو الحجة",
)  # fmt: skip


@dataclass(frozen=True)
class HijriDate:
    year: int
    month: int
    day: int


@dataclass(frozen=True)
class Period:
    value: int
    unit: PeriodUnit
    month_calendar: MonthCalendar | None = None

    def __post_init__(self) -> None:
        if isinstance(self.value, bool) or not isinstance(self.value, int) or self.value < 1:
            raise ValueError(f"Period value must be a positive whole number, got {self.value!r}")
        if self.unit not in ("calendar_days", "working_days", "months"):
            raise ValueError(f"Unknown period unit {self.unit!r}")
        if self.unit == "months":
            if self.month_calendar not in ("gregorian", "hijri"):
                raise ValueError(
                    "A period in months needs month_calendar 'gregorian' or 'hijri', "
                    f"got {self.month_calendar!r}"
                )
        elif self.month_calendar is not None:
            raise ValueError(f"month_calendar applies only to months, not to {self.unit!r}")


@dataclass(frozen=True)
class WorkCalendar:
    weekend: frozenset[int] = field(default_factory=lambda: frozenset({5, 6}))  # ISO: Fri, Sat
    holidays: frozenset[date] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        if not all(isinstance(d, int) and 1 <= d <= 7 for d in self.weekend):
            raise ValueError(f"Weekend days must be ISO weekday numbers 1-7, got {self.weekend}")
        if len(self.weekend) == 7:
            raise ValueError("A work calendar needs at least one working weekday")

    def is_working_day(self, d: date) -> bool:
        return d.isoweekday() not in self.weekend and d not in self.holidays


@dataclass(frozen=True)
class DueDate:
    due: date
    falls_on_non_working_day: bool
    explanation_en: str
    explanation_ar: str


def _out_of_range(what: str) -> ValueError:
    return ValueError(f"{what} is outside the supported Umm al-Qura range {_RANGE_TEXT}")


def _check_range(d: date) -> None:
    if not _MIN_DATE <= d <= _MAX_DATE:
        raise _out_of_range(f"Date {d.isoformat()}")


def to_hijri(d: date) -> HijriDate:
    _check_range(d)
    h = Gregorian(d.year, d.month, d.day).to_hijri()
    return HijriDate(h.year, h.month, h.day)


def _hijri(year: int, month: int, day: int) -> Hijri:
    if not _MIN_HIJRI_YEAR <= year <= _MAX_HIJRI_YEAR:
        raise _out_of_range(f"Hijri date {year}-{month:02d}-{day:02d}")
    return Hijri(year, month, day)  # raises ValueError for an invalid month or day


def from_hijri(year: int, month: int, day: int) -> date:
    return _hijri(year, month, day).to_gregorian()


def format_dual(d: date, lang: Lang) -> str:
    h = to_hijri(d)
    if lang == "ar":
        return (
            f"{d.day} {_GREGORIAN_MONTHS_AR[d.month - 1]} {d.year}م "
            f"({h.day} {_HIJRI_MONTHS_AR[h.month - 1]} {h.year}هـ)"
        )
    return (
        f"{d.day} {_GREGORIAN_MONTHS_EN[d.month - 1]} {d.year} "
        f"({h.day} {_HIJRI_MONTHS_EN[h.month - 1]} {h.year})"
    )


def _add_working_days(start: date, n: int, work: WorkCalendar) -> date:
    d, counted = start, 0
    while counted < n:
        d += timedelta(days=1)
        _check_range(d)  # also bounds the loop
        if work.is_working_day(d):
            counted += 1
    return d


def _add_gregorian_months(start: date, n: int) -> date:
    year, month0 = divmod(start.year * 12 + start.month - 1 + n, 12)
    if year > _MAX_DATE.year:
        raise _out_of_range(f"Due date in {year}")
    last_day = _gregorian.monthrange(year, month0 + 1)[1]
    return date(year, month0 + 1, min(start.day, last_day))


def _add_hijri_months(start: date, n: int) -> date:
    h = to_hijri(start)
    year, month0 = divmod(h.year * 12 + h.month - 1 + n, 12)
    month_length = _hijri(year, month0 + 1, 1).month_length()
    return from_hijri(year, month0 + 1, min(h.day, month_length))


def _target(start: date, period: Period, work: WorkCalendar) -> date:
    if period.unit == "calendar_days":
        if period.value > (_MAX_DATE - start).days:
            raise _out_of_range(f"Due date {start.isoformat()} + {period.value} days")
        return start + timedelta(days=period.value)
    if period.unit == "working_days":
        return _add_working_days(start, period.value, work)
    if period.month_calendar == "gregorian":
        return _add_gregorian_months(start, period.value)
    return _add_hijri_months(start, period.value)


_UNIT_EN = {
    ("calendar_days", None): ("calendar day", "calendar days"),
    ("working_days", None): ("working day", "working days"),
    ("months", "gregorian"): ("Gregorian month", "Gregorian months"),
    ("months", "hijri"): ("Hijri month", "Hijri months"),
}

# Arabic counted-noun forms: (1 and 100s, dual, 3-10, 11-99).
_UNIT_AR = {
    ("calendar_days", None): ("يوم تقويمي", "يومان تقويميان", "أيام تقويمية", "يوماً تقويمياً"),
    ("working_days", None): ("يوم عمل", "يوما عمل", "أيام عمل", "يوم عمل"),
    ("months", "gregorian"): ("شهر ميلادي", "شهران ميلاديان", "أشهر ميلادية", "شهراً ميلادياً"),
    ("months", "hijri"): ("شهر هجري", "شهران هجريان", "أشهر هجرية", "شهراً هجرياً"),
}


def _unit_words_en(period: Period) -> str:
    singular, plural = _UNIT_EN[(period.unit, period.month_calendar)]
    return f"{period.value} {singular if period.value == 1 else plural}"


def _unit_words_ar(period: Period) -> str:
    one, dual, few, many = _UNIT_AR[(period.unit, period.month_calendar)]
    n = period.value
    if n == 2:
        word = dual
    elif 3 <= n % 100 <= 10:
        word = few
    elif 11 <= n % 100 <= 99:
        word = many
    else:  # 1, and 100, 101, 102, 200, ... take the singular genitive
        word = one
    return f"{n} {word}"


def compute_due(start: date, period: Period, work: WorkCalendar) -> DueDate:
    _check_range(start)
    due = _target(start, period, work)
    start_en, due_en = format_dual(start, "en"), format_dual(due, "en")
    start_ar, due_ar = format_dual(start, "ar"), format_dual(due, "ar")
    return DueDate(
        due=due,
        falls_on_non_working_day=not work.is_working_day(due),
        explanation_en=f"Event {start_en} + {_unit_words_en(period)} = {due_en}",
        explanation_ar=f"الحدث {start_ar} + {_unit_words_ar(period)} = {due_ar}",
    )
