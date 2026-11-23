"""Generate the Umm al-Qura month table embedded in ``frontend/lib/hijri.ts``.

Run from backend/: ``uv run python scripts/gen_hijri_table.py`` and paste the printed lines
into ``MONTH_LENGTHS`` there (and ``FIRST_DAY`` if it changed).

The frontend's ``formatDual`` must equal ``app.notices.calendar.format_dual``, so its table is
built from the same data the backend uses: ``hijridate``'s month starts. One digit per month,
``length - 28`` (a few early months of the official table have 28 or 31 days), from
1 Muharram of the first supported year to the last day of the last one.
``tests/notices/test_hijri_table.py`` fails when the two differ.
"""

from datetime import date

from hijridate import Hijri
from hijridate.ummalqura import GREGORIAN_RANGE, HIJRI_RANGE

EPOCH = date(1970, 1, 1).toordinal()
LINE_DIGITS = 60


def _day(h: Hijri) -> int:
    """Days since 1970-01-01 of a Hijri date."""
    return h.to_gregorian().toordinal() - EPOCH


def first_day() -> int:
    """1 Muharram of the first supported Hijri year, in days since 1970-01-01."""
    return _day(Hijri(HIJRI_RANGE[0][0], 1, 1))


def month_length_digits() -> str:
    first_year, last_year = HIJRI_RANGE[0][0], HIJRI_RANGE[1][0]
    starts = [_day(Hijri(y, m, 1)) for y in range(first_year, last_year + 1) for m in range(1, 13)]
    # ... and the day after the last month, so every month has an end.
    starts.append(date(*GREGORIAN_RANGE[1]).toordinal() - EPOCH + 1)
    lengths = [b - a for a, b in zip(starts, starts[1:], strict=False)]
    if not all(28 <= n <= 31 for n in lengths):
        raise ValueError(f"Unexpected month lengths: {sorted(set(lengths))}")
    return "".join(str(n - 28) for n in lengths)


def ts_lines() -> list[str]:
    digits = month_length_digits()
    return [f'  "{digits[i : i + LINE_DIGITS]}",' for i in range(0, len(digits), LINE_DIGITS)]


if __name__ == "__main__":
    print(f"const FIRST_DAY = {first_day()};")
    print("const MONTH_LENGTHS = [")
    print("\n".join(ts_lines()))
    print('].join("");')
