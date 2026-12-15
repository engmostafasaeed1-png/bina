"""Notice due dates in Gregorian and Hijri (Umm al-Qura) calendars.

Every deadline in the product is computed here. Rules:

- calendar days: start + n.
- working days: count n days forward from the start (the start day is not counted); a day
  counts only if it is neither a weekend day nor a holiday.
- months: the same day number in the target month, else that month's last day. Hijri months
  use Umm al-Qura month lengths (``hijridate``).
- hours: counted on the clock from the trigger, whatever the day. Clocks keep dates, not
  times, so the trigger is taken as the start date and the period ends on the day its last
  hour falls in: start + ceil(n / 24) calendar days (24 hours from an event on the 1st end on
  the 2nd).

A due date on a weekend or holiday is flagged, never moved. Dates outside the Umm al-Qura
table (1924-08-01 to 2077-11-16) raise ``ValueError``, because every due date is shown in both
calendars.
"""

import calendar as _gregorian
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Literal, get_args

from hijridate import Gregorian, Hijri
from hijridate.ummalqura import GREGORIAN_RANGE, HIJRI_RANGE

PeriodUnit = Literal["calendar_days", "working_days", "months", "hours"]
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
        if self.unit not in get_args(PeriodUnit):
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
        if not all(
            isinstance(d, int) and not isinstance(d, bool) and 1 <= d <= 7 for d in self.weekend
        ):
            raise ValueError(f"Weekend days must be ISO weekday numbers 1-7, got {self.weekend}")
        if len(self.weekend) == 7:
            raise ValueError("A work calendar needs at least one working weekday")
        # A datetime is a date subclass that never equals a date, so as a holiday it would be
        # silently ignored: refuse it (and anything else that is not a plain date).
        for day in self.holidays:
            if not isinstance(day, date) or isinstance(day, datetime):
                raise TypeError(f"Holidays must be dates, not {type(day).__name__}")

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


def _add_calendar_days(start: date, days: int) -> date:
    if days > (_MAX_DATE - start).days:
        raise _out_of_range(f"Due date {start.isoformat()} + {days} days")
    return start + timedelta(days=days)


def _target(start: date, period: Period, work: WorkCalendar) -> date:
    if period.unit == "calendar_days":
        return _add_calendar_days(start, period.value)
    if period.unit == "hours":
        return _add_calendar_days(start, -(-period.value // 24))  # ceil(hours / 24)
    if period.unit == "working_days":
        return _add_working_days(start, period.value, work)
    if period.month_calendar == "gregorian":
        return _add_gregorian_months(start, period.value)
    return _add_hijri_months(start, period.value)


_UNIT_EN = {
    ("calendar_days", None): ("calendar day", "calendar days"),
    ("working_days", None): ("working day", "working days"),
    ("hours", None): ("hour", "hours"),
    ("months", "gregorian"): ("Gregorian month", "Gregorian months"),
    ("months", "hijri"): ("Hijri month", "Hijri months"),
}

# Arabic counted-noun forms: (1 and 100s, dual, 3-10, 11-99).
_UNIT_AR = {
    ("calendar_days", None): ("يوم تقويمي", "يومان تقويميان", "أيام تقويمية", "يوماً تقويمياً"),
    ("working_days", None): ("يوم عمل", "يوما عمل", "أيام عمل", "يوم عمل"),
    ("hours", None): ("ساعة", "ساعتان", "ساعات", "ساعة"),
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


def immediate_due(start: date, work: WorkCalendar) -> DueDate:
    """The due date of a duty the contract says to perform immediately: the event day itself.

    Nothing is counted; the explanation says the duty is due at once."""
    _check_range(start)
    start_en, start_ar = format_dual(start, "en"), format_dual(start, "ar")
    return DueDate(
        due=start,
        falls_on_non_working_day=not work.is_working_day(start),
        explanation_en=f"Event {start_en}: due immediately (the contract sets no period)",
        explanation_ar=f"الحدث {start_ar}: مستحق فوراً (لا يحدد العقد مدة)",
    )


# --- Hijri date text in letters ----------------------------------------------------------

_DIGITS = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩"  # Arabic-Indic
    "۰۱۲۳۴۵۶۷۸۹",  # Persian
    "0123456789" * 2,
)
# Alef forms to bare alef, taa marbuta to haa, alef maqsura to yaa.
_ARABIC_LETTERS = str.maketrans(
    {
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ٱ": "ا",
        "ة": "ه",
        "ى": "ي",
    }
)
_ARABIC_MARKS_RE = re.compile("[ـً-ٰٟ]")  # tatweel and harakat
_NAME_DROP_RE = re.compile("[^a-zء-ي]")


def ascii_digits(value: str) -> str:
    """``value`` with Arabic-Indic and Persian digits written as ASCII digits."""
    return value.translate(_DIGITS)


def _name_key(value: str) -> str:
    """A month name or filler word folded to letters only (case, marks, spelling variants)."""
    folded = _ARABIC_MARKS_RE.sub("", value.lower()).translate(_ARABIC_LETTERS)
    return _NAME_DROP_RE.sub("", folded)


def _combos(firsts: tuple[str, ...], links: tuple[str, ...], seconds: tuple[str, ...]) -> set[str]:
    return {f + link + s for f in firsts for link in links for s in seconds}


_LINKS = ("", "al", "ul", "el", "l", "ath", "as", "us", "uth")
_FIRST = ("awwal", "awal", "ula", "oula", "ulaa", "oola", "i")
_SECOND = ("akhir", "akhirah", "akhira", "akhar", "thani", "thaniyah", "thaniya", "sani", "ii")
_RABI = ("rabi", "rabia", "rabee", "rabiu")
_JUMADA = ("jumada", "jumadi", "jamada", "jamadi", "jumaada")
_DHU = ("dhu", "dhul", "dhi", "zu", "zul", "zi", "thu", "thul", "du", "dul", "dhou")
_AR_RABI_FIRST = ("الاول", "اول", "الاولي", "اولي")
_AR_SECOND = ("الاخر", "اخر", "الاخره", "اخره", "الثاني", "ثاني", "الثانيه", "ثانيه")
_AR_DHU = ("ذو", "ذي", "ذا")

# Umm al-Qura month names: English transliterations and Arabic, as _name_key folds them.
_MONTH_VARIANTS: dict[int, set[str]] = {
    1: {"muharram", "moharram", "muharam", "almuharram", "محرم", "المحرم"},
    2: {"safar", "saphar", "safer", "صفر"},
    3: _combos(_RABI, _LINKS, _FIRST) | _combos(("ربيع",), ("",), _AR_RABI_FIRST),
    4: _combos(_RABI, _LINKS, _SECOND) | _combos(("ربيع",), ("",), _AR_SECOND),
    5: _combos(_JUMADA, _LINKS, _FIRST)
    | _combos(("جمادي", "جماد"), ("",), ("الاولي", "اولي", "الاول", "اول")),
    6: _combos(_JUMADA, _LINKS, _SECOND) | _combos(("جمادي", "جماد"), ("",), _AR_SECOND),
    7: {"rajab", "rajjab", "رجب"},
    8: {"shaban", "shaaban", "shabaan", "shaabaan", "شعبان"},
    9: {"ramadan", "ramadhan", "ramazan", "ramzan", "ramadaan", "رمضان"},
    10: {"shawwal", "shawal", "shawaal", "شوال"},
    11: _combos(_DHU, ("", "al", "l", "el"), ("qadah", "qada", "qaada", "qaadah", "qidah", "qida"))
    | _combos(_AR_DHU, ("",), ("القعده", "قعده")),
    12: _combos(_DHU, ("", "al", "l", "el"), ("hijjah", "hijja", "hijah", "hija", "hajj"))
    | _combos(_AR_DHU, ("",), ("الحجه", "حجه")),
}


def _month_table() -> dict[str, int]:
    table: dict[str, int] = {}
    for month, variants in _MONTH_VARIANTS.items():
        for variant in variants:
            if table.setdefault(variant, month) != month:
                raise RuntimeError(f"Hijri month spelling {variant!r} names two months")
    return table


_MONTHS = _month_table()


_HIJRI_MARKERS = frozenset({"ah", "h", "ه", "هجري", "هجريه"})
_FILLERS = _HIJRI_MARKERS | {
    "of",
    "the",
    "year",
    "عام",
    "لعام",
    "سنه",
    "لسنه",
    "من",
    "في",
}
# Words a letter puts before the date: a weekday, "بتاريخ"/"وتاريخ" (dated), "يوم" (day),
# the header label "التاريخ:" (date:). A colon after a leading word is dropped with it.
# Only leading words are dropped, and "thu" is left out: "Thul Qadah 12, 1447" starts a month.
_LEADING_WORDS = frozenset(
    {
        "sunday",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sun",
        "mon",
        "tue",
        "tues",
        "wed",
        "thur",
        "thurs",
        "fri",
        "sat",
        "on",
        "dated",
    }
    | {
        _name_key(word)
        for word in (
            "الأحد",
            "أحد",
            "الاثنين",
            "الإثنين",
            "اثنين",
            "الثلاثاء",
            "ثلاثاء",
            "الأربعاء",
            "أربعاء",
            "الخميس",
            "خميس",
            "الجمعة",
            "جمعة",
            "السبت",
            "سبت",
            "يوم",
            "بتاريخ",
            "وتاريخ",
            "تاريخ",
            "التاريخ",
            "في",
        )
    }
)
_LEADING_RE = re.compile(r"^\s*([^\s\d,،:]+)[\s,،:]*")
# "... هـ الموافق ...م": the Hijri date, then the same day in the Gregorian calendar.
_DUAL_RE = re.compile(r"\s*(?:و?الموافق|corresponding\s+to)\s*", re.I)
_ORDINAL_RE = re.compile(r"(\d+)\s*(?:st|nd|rd|th)\b", re.I)
_NUMERIC_RE = re.compile(r"^\s*(\d{1,4})\s*[/.\-]\s*(\d{1,2})\s*[/.\-]\s*(\d{1,4})\s*(.*)$")
_GREGORIAN_MARK_RE = re.compile(r"\s*(?:م|ad|ce|g)?\.?\s*$", re.I)


def _hijri_or_none(year: int, month: int, day: int) -> date | None:
    try:
        return from_hijri(year, month, day)
    except ValueError:  # no such day, or outside the Umm al-Qura table
        return None


def _words(value: str) -> list[str]:
    return [key for word in re.split(r"[\s,،]+", value) if (key := _name_key(word))]


def _drop_leading_words(value: str) -> str:
    while (lead := _LEADING_RE.match(value)) and _name_key(lead.group(1)) in _LEADING_WORDS:
        value = value[lead.end() :]
    return value


def _ymd(first: str, month: str, last: str) -> tuple[int, int, int] | None:
    """(year, month, day) of a numeric date written y/m/d or d/m/y."""
    if len(first) == 4 and len(last) <= 2:
        return int(first), int(month), int(last)
    if len(last) == 4 and len(first) <= 2:
        return int(last), int(month), int(first)
    return None


def _parse_hijri_part(value: str) -> date | None:
    value = _drop_leading_words(value)
    numeric = _NUMERIC_RE.match(value)
    if numeric is not None:
        first, month, last, rest = numeric.groups()
        rest_words = _words(rest)
        ymd = _ymd(first, month, last)
        if ymd is None or not rest_words or not set(rest_words) <= _HIJRI_MARKERS:
            return None
        return _hijri_or_none(*ymd)

    value = _ORDINAL_RE.sub(r"\1", value)
    numbers = re.findall(r"\d+", value)
    years = [n for n in numbers if len(n) == 4]
    days = [n for n in numbers if len(n) <= 2]
    if len(numbers) != 2 or len(years) != 1 or len(days) != 1:
        return None
    name = "".join(w for w in _words(re.sub(r"\d+", " ", value)) if w not in _FILLERS)
    month_number = _MONTHS.get(name)
    if month_number is None:
        return None
    return _hijri_or_none(int(years[0]), month_number, int(days[0]))


def _parse_gregorian_part(value: str) -> date | None:
    """A numeric Gregorian date ("2026/11/23م", "23-11-2026"), else ``None``."""
    numeric = _NUMERIC_RE.match(_drop_leading_words(value))
    if numeric is None:
        return None
    first, month, last, rest = numeric.groups()
    ymd = _ymd(first, month, last)
    if ymd is None or not _GREGORIAN_MARK_RE.fullmatch(rest):
        return None
    try:
        return date(*ymd)
    except ValueError:
        return None


def parse_hijri_text(text: str) -> date | None:
    """The Gregorian date of a Hijri (Umm al-Qura) date as a letter writes it, else ``None``.

    Accepts a day, a month name and a year in any order ("12 Jumada I 1448",
    "١٢ جمادى الأولى ١٤٤٨هـ", "Jumada al-Ula 12, 1448 AH"), Arabic-Indic digits, common
    transliterations of the month names, and a leading weekday or "بتاريخ"/"وتاريخ". A
    numeric date ("1448/05/12") counts only with a Hijri marker (هـ, ه or AH).

    In the dual form "١٤٤٨/٥/١٢هـ الموافق ٢٠٢٦/١٠/٢٣م" the Hijri part is used. If the
    Gregorian part also parses and gives a different day, or the Hijri part does not parse,
    the Gregorian date the letter states wins. Anything else, or a date outside the table,
    gives ``None``.
    """
    value = ascii_digits(unicodedata.normalize("NFKC", text))
    hijri_part, *gregorian_part = _DUAL_RE.split(value, maxsplit=1)
    hijri = _parse_hijri_part(hijri_part)
    if gregorian_part:
        gregorian = _parse_gregorian_part(gregorian_part[0])
        if gregorian is not None and gregorian != hijri:
            return gregorian
    return hijri
