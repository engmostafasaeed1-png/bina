"""Due-date calculation tests.

Reference conversions are hard-coded here, not computed by the code under test. The Umm al-Qura
month starts below were taken from the Aladhan Hijri-to-Gregorian service with the Umm al-Qura
method (https://api.aladhan.com/v1/hToG/01-MM-YYYY?calendarMethod=UAQ, fetched 2026-11-23), and
spot-checked against published Saudi dates: 1 Ramadan 1446 = 1 Mar 2025, 1 Ramadan 1447 =
18 Feb 2026, 1 Jumada al-Ula 1448 = 12 Oct 2026, 1 Ramadan 1448 = 8 Feb 2027, 1 Shawwal 1448
(Eid al-Fitr) = 9 Mar 2027, 1 Muharram 1449 = 6 Jun 2027.
"""

from datetime import date, datetime, timedelta

import pytest

from app.notices.calendar import (
    DueDate,
    HijriDate,
    Period,
    WorkCalendar,
    compute_due,
    format_dual,
    from_hijri,
    parse_hijri_text,
    to_hijri,
)

# (Hijri year, month) -> Gregorian date of the 1st of that month (Umm al-Qura).
UMM_AL_QURA_MONTH_STARTS: dict[tuple[int, int], date] = {
    (1447, 1): date(2025, 6, 26),
    (1447, 2): date(2025, 7, 26),
    (1447, 3): date(2025, 8, 24),
    (1447, 4): date(2025, 9, 23),
    (1447, 5): date(2025, 10, 23),
    (1447, 6): date(2025, 11, 22),
    (1447, 7): date(2025, 12, 21),
    (1447, 8): date(2026, 1, 20),
    (1447, 9): date(2026, 2, 18),
    (1447, 10): date(2026, 3, 20),
    (1447, 11): date(2026, 4, 18),
    (1447, 12): date(2026, 5, 18),
    (1448, 1): date(2026, 6, 16),
    (1448, 2): date(2026, 7, 15),
    (1448, 3): date(2026, 8, 14),
    (1448, 4): date(2026, 9, 12),
    (1448, 5): date(2026, 10, 12),
    (1448, 6): date(2026, 11, 11),
    (1448, 7): date(2026, 12, 10),
    (1448, 8): date(2027, 1, 9),
    (1448, 9): date(2027, 2, 8),
    (1448, 10): date(2027, 3, 9),
    (1448, 11): date(2027, 4, 8),
    (1448, 12): date(2027, 5, 7),
    (1449, 1): date(2027, 6, 6),
    # Ramadan 1 for 1446-1449
    (1446, 9): date(2025, 3, 1),
    (1449, 9): date(2028, 1, 28),
}

SAUDI = WorkCalendar()  # Fri/Sat weekend, no holidays


@pytest.mark.parametrize(("hijri", "gregorian"), list(UMM_AL_QURA_MONTH_STARTS.items()))
def test_month_starts_match_published_umm_al_qura(hijri: tuple[int, int], gregorian: date) -> None:
    year, month = hijri
    assert from_hijri(year, month, 1) == gregorian
    assert to_hijri(gregorian) == HijriDate(year, month, 1)
    assert to_hijri(gregorian - timedelta(days=1)).month != month


def test_28_calendar_days() -> None:
    result = compute_due(date(2027, 3, 3), Period(28, "calendar_days"), SAUDI)
    assert result.due == date(2027, 3, 31)  # Wednesday
    assert result.falls_on_non_working_day is False


def test_one_calendar_day_is_next_day() -> None:
    assert compute_due(date(2027, 3, 3), Period(1, "calendar_days"), SAUDI).due == date(2027, 3, 4)


def test_working_days_skip_fri_sat_and_holiday() -> None:
    # Start Wed 3 Mar 2027 (not counted). Eid al-Fitr 1448 holidays Tue 9 and Wed 10 Mar.
    # Thu 4 (1), [Fri 5, Sat 6 weekend], Sun 7 (2), Mon 8 (3), [Tue 9, Wed 10 holidays],
    # Thu 11 (4), [Fri 12, Sat 13 weekend], Sun 14 (5).
    work = WorkCalendar(holidays=frozenset({date(2027, 3, 9), date(2027, 3, 10)}))
    result = compute_due(date(2027, 3, 3), Period(5, "working_days"), work)
    assert result.due == date(2027, 3, 14)
    assert result.falls_on_non_working_day is False


def test_working_days_start_on_weekend_is_not_counted() -> None:
    # Start Fri 5 Mar 2027: Sat 6 skipped, Sun 7 is working day 1.
    result = compute_due(date(2027, 3, 5), Period(1, "working_days"), SAUDI)
    assert result.due == date(2027, 3, 7)


def test_working_days_custom_weekend() -> None:
    # Sat/Sun weekend: start Thu 4 Mar 2027, Fri 5 (1), Mon 8 (2).
    work = WorkCalendar(weekend=frozenset({6, 7}))
    assert compute_due(date(2027, 3, 4), Period(2, "working_days"), work).due == date(2027, 3, 8)


def test_gregorian_month_end_31_jan_plus_1_month_is_end_feb() -> None:
    one_month = Period(1, "months", "gregorian")
    assert compute_due(date(2027, 1, 31), one_month, SAUDI).due == date(2027, 2, 28)
    assert compute_due(date(2028, 1, 31), one_month, SAUDI).due == date(2028, 2, 29)


def test_gregorian_months_same_day_and_year_rollover() -> None:
    assert compute_due(date(2026, 11, 15), Period(3, "months", "gregorian"), SAUDI).due == date(
        2027, 2, 15
    )
    assert compute_due(date(2026, 12, 31), Period(14, "months", "gregorian"), SAUDI).due == date(
        2028, 2, 29
    )


def test_hijri_month_plus_1_from_30th_into_29_day_month_gives_29th() -> None:
    # Safar 1448 has 30 days (15 Jul - 13 Aug 2026); Rabi al-Awwal 1448 has 29 (14 Aug - 11 Sep).
    start = date(2026, 8, 13)  # 30 Safar 1448
    result = compute_due(start, Period(1, "months", "hijri"), SAUDI)
    assert result.due == date(2026, 9, 11)  # 29 Rabi al-Awwal 1448


def test_hijri_month_end_30_jumada_al_ula_plus_1_month() -> None:
    # Jumada al-Ula 1448: 12 Oct - 10 Nov 2026 (30 days); Jumada al-Akhirah: 11 Nov - 9 Dec (29).
    result = compute_due(date(2026, 11, 10), Period(1, "months", "hijri"), SAUDI)
    assert result == DueDate(
        due=date(2026, 12, 9),  # Wednesday
        falls_on_non_working_day=False,
        explanation_en=(
            "Event 10 Nov 2026 (30 Jumada al-Ula 1448) + 1 Hijri month"
            " = 9 Dec 2026 (29 Jumada al-Akhirah 1448)"
        ),
        explanation_ar=(
            "الحدث 10 نوفمبر 2026م (30 جمادى الأولى 1448هـ) + 1 شهر هجري"
            " = 9 ديسمبر 2026م (29 جمادى الآخرة 1448هـ)"
        ),
    )


def test_hijri_month_end_30_shaban_plus_1_month_into_ramadan() -> None:
    # Shaʻban 1448: 9 Jan - 7 Feb 2027 (30 days); Ramadan 1448: 8 Feb - 8 Mar 2027 (29 days).
    result = compute_due(date(2027, 2, 7), Period(1, "months", "hijri"), SAUDI)
    assert result == DueDate(
        due=date(2027, 3, 8),  # Monday
        falls_on_non_working_day=False,
        explanation_en=(
            "Event 7 Feb 2027 (30 Shaʻban 1448) + 1 Hijri month = 8 Mar 2027 (29 Ramadan 1448)"
        ),
        explanation_ar=(
            "الحدث 7 فبراير 2027م (30 شعبان 1448هـ) + 1 شهر هجري = 8 مارس 2027م (29 رمضان 1448هـ)"
        ),
    )


def test_gregorian_month_end_explanation_shows_both_calendars() -> None:
    # 31 Jan 2027 = 23 Shaʻban 1448 (Shaʻban from 9 Jan); 28 Feb 2027 = 21 Ramadan (from 8 Feb).
    result = compute_due(date(2027, 1, 31), Period(1, "months", "gregorian"), SAUDI)
    assert result == DueDate(
        due=date(2027, 2, 28),  # Sunday
        falls_on_non_working_day=False,
        explanation_en=(
            "Event 31 Jan 2027 (23 Shaʻban 1448) + 1 Gregorian month"
            " = 28 Feb 2027 (21 Ramadan 1448)"
        ),
        explanation_ar=(
            "الحدث 31 يناير 2027م (23 شعبان 1448هـ) + 1 شهر ميلادي"
            " = 28 فبراير 2027م (21 رمضان 1448هـ)"
        ),
    )


def test_hijri_months_same_day_and_year_rollover() -> None:
    # 24 Ramadan 1448 (3 Mar 2027) + 4 Hijri months = 24 Muharram 1449 = 6 Jun 2027 + 23 days.
    result = compute_due(date(2027, 3, 3), Period(4, "months", "hijri"), SAUDI)
    assert result.due == date(2027, 6, 29)


def test_hijri_round_trip_for_every_day_1446_to_1450() -> None:
    previous: date | None = None
    days = 0
    for year in range(1446, 1451):
        for month in range(1, 13):
            month_days = 0
            for day in range(1, 31):
                try:
                    g = from_hijri(year, month, day)
                except ValueError:
                    assert day == 30, f"{year}-{month} rejected day {day}"
                    break
                assert to_hijri(g) == HijriDate(year, month, day)
                if previous is not None:
                    assert g == previous + timedelta(days=1)
                previous = g
                month_days += 1
                days += 1
            assert month_days in (29, 30)
    assert 1765 <= days <= 1775  # five lunar years ~ 5 * 354.37


def test_from_hijri_rejects_invalid_day() -> None:
    with pytest.raises(ValueError):
        from_hijri(1448, 1, 30)  # Muharram 1448 has 29 days
    with pytest.raises(ValueError):
        from_hijri(1448, 13, 1)


def test_due_on_saturday_flagged_not_moved() -> None:
    result = compute_due(date(2027, 3, 3), Period(3, "calendar_days"), SAUDI)
    assert result.due == date(2027, 3, 6)
    assert result.due.isoweekday() == 6
    assert result.falls_on_non_working_day is True


def test_due_on_holiday_flagged_not_moved() -> None:
    work = WorkCalendar(holidays=frozenset({date(2027, 3, 9)}))
    result = compute_due(date(2027, 3, 3), Period(6, "calendar_days"), work)
    assert result.due == date(2027, 3, 9)
    assert result.falls_on_non_working_day is True


def test_format_dual_en_and_ar() -> None:
    assert format_dual(date(2027, 3, 3), "en") == "3 Mar 2027 (24 Ramadan 1448)"
    assert format_dual(date(2027, 3, 3), "ar") == "3 مارس 2027م (24 رمضان 1448هـ)"
    assert format_dual(date(2026, 8, 13), "en") == "13 Aug 2026 (30 Safar 1448)"
    assert format_dual(date(2026, 1, 20), "en") == "20 Jan 2026 (1 Shaʻban 1447)"
    assert format_dual(date(2026, 9, 12), "ar") == "12 سبتمبر 2026م (1 ربيع الآخر 1448هـ)"


def test_explanation_shows_both_calendars_en_and_ar() -> None:
    result = compute_due(date(2027, 3, 3), Period(28, "calendar_days"), SAUDI)
    assert result == DueDate(
        due=date(2027, 3, 31),
        falls_on_non_working_day=False,
        explanation_en=(
            "Event 3 Mar 2027 (24 Ramadan 1448) + 28 calendar days = 31 Mar 2027 (23 Shawwal 1448)"
        ),
        explanation_ar=(
            "الحدث 3 مارس 2027م (24 رمضان 1448هـ) + 28 يوماً تقويمياً"
            " = 31 مارس 2027م (23 شوال 1448هـ)"
        ),
    )


@pytest.mark.parametrize(
    ("period", "en", "ar"),
    [
        (Period(1, "calendar_days"), "1 calendar day", "1 يوم تقويمي"),
        (Period(2, "calendar_days"), "2 calendar days", "2 يومان تقويميان"),
        (Period(7, "calendar_days"), "7 calendar days", "7 أيام تقويمية"),
        (Period(28, "calendar_days"), "28 calendar days", "28 يوماً تقويمياً"),
        (Period(100, "calendar_days"), "100 calendar days", "100 يوم تقويمي"),
        (Period(1, "working_days"), "1 working day", "1 يوم عمل"),
        (Period(2, "working_days"), "2 working days", "2 يوما عمل"),
        (Period(5, "working_days"), "5 working days", "5 أيام عمل"),
        (Period(14, "working_days"), "14 working days", "14 يوم عمل"),
        (Period(1, "months", "gregorian"), "1 Gregorian month", "1 شهر ميلادي"),
        (Period(3, "months", "gregorian"), "3 Gregorian months", "3 أشهر ميلادية"),
        (Period(12, "months", "gregorian"), "12 Gregorian months", "12 شهراً ميلادياً"),
        (Period(1, "months", "hijri"), "1 Hijri month", "1 شهر هجري"),
        (Period(2, "months", "hijri"), "2 Hijri months", "2 شهران هجريان"),
        (Period(6, "months", "hijri"), "6 Hijri months", "6 أشهر هجرية"),
    ],
)
def test_explanation_unit_words(period: Period, en: str, ar: str) -> None:
    result = compute_due(date(2027, 3, 3), period, SAUDI)
    assert f" + {en} = " in result.explanation_en
    assert f" + {ar} = " in result.explanation_ar


def test_months_without_calendar_rejected() -> None:
    with pytest.raises(ValueError, match="month_calendar"):
        Period(1, "months")


def test_calendar_on_day_period_rejected() -> None:
    with pytest.raises(ValueError, match="month_calendar"):
        Period(5, "calendar_days", "hijri")


@pytest.mark.parametrize("value", [0, -1])
def test_non_positive_period_rejected(value: int) -> None:
    with pytest.raises(ValueError, match="positive"):
        Period(value, "calendar_days")


def test_invalid_weekend_rejected() -> None:
    with pytest.raises(ValueError):
        WorkCalendar(weekend=frozenset({0}))
    with pytest.raises(ValueError):
        WorkCalendar(weekend=frozenset(range(1, 8)))
    with pytest.raises(ValueError):
        WorkCalendar(weekend=frozenset({True}))  # a bool is not a weekday number


def test_holidays_must_be_dates_not_datetimes() -> None:
    """A datetime holiday would never match a date and so be silently ignored: refused."""
    with pytest.raises(TypeError, match="date"):
        WorkCalendar(holidays=frozenset({datetime(2027, 3, 9, 0, 0)}))
    with pytest.raises(TypeError, match="date"):
        WorkCalendar(holidays=frozenset({"2027-03-09"}))  # type: ignore[arg-type]
    work = WorkCalendar(holidays=frozenset({date(2027, 3, 9)}))
    assert not work.is_working_day(date(2027, 3, 9))


def test_date_outside_umm_al_qura_range_raises_clear_error() -> None:
    expected = r"1924-08-01 to 2077-11-16"
    # Range edges are supported.
    assert to_hijri(date(1924, 8, 1)) == HijriDate(1343, 1, 1)
    assert to_hijri(date(2077, 11, 16)) == HijriDate(1500, 12, 30)
    with pytest.raises(ValueError, match=expected):
        to_hijri(date(1924, 7, 31))
    with pytest.raises(ValueError, match=expected):
        to_hijri(date(2077, 11, 17))
    with pytest.raises(ValueError, match=expected):
        from_hijri(1501, 1, 1)
    with pytest.raises(ValueError, match=expected):
        format_dual(date(2100, 1, 1), "en")
    # A due date that lands past the range is rejected, not silently computed.
    with pytest.raises(ValueError, match=expected):
        compute_due(date(2077, 11, 1), Period(30, "calendar_days"), SAUDI)
    with pytest.raises(ValueError, match=expected):
        compute_due(date(2077, 11, 1), Period(1, "months", "hijri"), SAUDI)
    with pytest.raises(ValueError, match=expected):
        compute_due(date(2077, 11, 1), Period(100, "working_days"), SAUDI)
    with pytest.raises(ValueError, match=expected):
        compute_due(date(2077, 11, 1), Period(10**9, "months", "gregorian"), SAUDI)


# --- Hijri date text as letters write it ---

JUMADA_I_12_1448 = date(2026, 10, 23)  # 1 Jumada al-Ula 1448 = 12 Oct 2026 (see above)


@pytest.mark.parametrize(
    "value",
    [
        "12 Jumada I 1448",
        "12 Jumada al-Ula 1448",
        "12th Jumada al-Awwal, 1448 AH",
        "12 jumadal ula 1448 A.H.",
        "١٢ جمادى الأولى ١٤٤٨",
        "١٢ جمادى الأولى ١٤٤٨هـ",
        "12 جمادي الاولى 1448 هـ",
        "۱۲ جمادى الأولى ۱۴۴۸",
        "Jumada I 12, 1448",
        "1448/05/12 هـ",
        "12/5/1448 AH",
    ],
)
def test_parse_hijri_text_variants(value: str) -> None:
    assert parse_hijri_text(value) == JUMADA_I_12_1448


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1 Ramadan 1447", from_hijri(1447, 9, 1)),
        ("1 رمضان 1447", from_hijri(1447, 9, 1)),
        ("5 Rabi' al-Thani 1448", from_hijri(1448, 4, 5)),
        ("5 Rabi II 1448", from_hijri(1448, 4, 5)),
        ("5 ربيع الآخر 1448", from_hijri(1448, 4, 5)),
        ("3 Jumada II 1448", from_hijri(1448, 6, 3)),
        ("3 جمادى الآخرة 1448", from_hijri(1448, 6, 3)),
        ("10 Dhu al-Hijjah 1447", from_hijri(1447, 12, 10)),
        ("10 Dhul Hijjah 1447", from_hijri(1447, 12, 10)),
        ("10 ذو الحجة 1447", from_hijri(1447, 12, 10)),
        ("20 Dhu'l-Qa'dah 1447", from_hijri(1447, 11, 20)),
        ("20 ذي القعدة 1447", from_hijri(1447, 11, 20)),
        ("7 Sha'ban 1447", from_hijri(1447, 8, 7)),
        ("7 Muharram 1448", from_hijri(1448, 1, 7)),
    ],
)
def test_parse_hijri_text_months(value: str, expected: date) -> None:
    assert parse_hijri_text(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        "next week",
        "12 November 2026",  # Gregorian, not Hijri
        "2026-11-12",
        "31 Jumada I 1448",  # no such day
        "12 Jumada I 1300",  # outside the Umm al-Qura table
        "12 Jumada I 1600",
        "12 Ramadan",  # no year
        "12/05/1448",  # numeric without a Hijri marker
    ],
)
def test_parse_hijri_text_rejects(value: str) -> None:
    assert parse_hijri_text(value) is None


@pytest.mark.parametrize(
    "value",
    [
        # A leading weekday, Arabic and English.
        "الأحد ١٢ جمادى الأولى ١٤٤٨هـ",
        "يوم الأحد ١٢ جمادى الأولى ١٤٤٨هـ",
        "Sunday 12 Jumada I 1448",
        "Friday, 12 Jumada I 1448 AH",
        # A leading "dated".
        "بتاريخ ١٢ جمادى الأولى ١٤٤٨هـ",
        "وتاريخ ١٢/٥/١٤٤٨هـ",
        "بتاريخ ١٤٤٨/٠٥/١٢ هـ",
        # A trailing هـ or ه, attached or apart.
        "١٢ جمادى الأولى ١٤٤٨ هـ",
        "١٢ جمادى الأولى ١٤٤٨ه",
        "١٢/٥/١٤٤٨ه",
        "1448/5/12 ه",
        # The dual form, with the Gregorian day agreeing.
        "١٤٤٨/٥/١٢هـ الموافق ٢٠٢٦/١٠/٢٣م",
        "الأحد ١٢ جمادى الأولى ١٤٤٨هـ الموافق ٢٣/١٠/٢٠٢٦م",
        "١٢ جمادى الأولى ١٤٤٨هـ الموافق ٢٣ أكتوبر ٢٠٢٦م",  # Gregorian in words: Hijri used
        "12 Jumada I 1448 AH corresponding to 23/10/2026",
    ],
)
def test_parse_hijri_text_saudi_letter_forms(value: str) -> None:
    assert parse_hijri_text(value) == JUMADA_I_12_1448


def test_parse_hijri_text_dual_form_trusts_a_disagreeing_gregorian_date() -> None:
    assert parse_hijri_text("١٤٤٨/٥/١٢هـ الموافق ٢٠٢٦/١١/٢٣م") == date(2026, 11, 23)
    # The Hijri part does not parse: the stated Gregorian date is used.
    assert parse_hijri_text("بتاريخ غير واضح الموافق ٢٠٢٦/١١/٢٣م") == date(2026, 11, 23)
    # Neither part parses.
    assert parse_hijri_text("قريباً الموافق الشهر القادم") is None


def test_parse_hijri_text_month_named_like_a_weekday_abbreviation() -> None:
    assert parse_hijri_text("Thul Qadah 20, 1447") == from_hijri(1447, 11, 20)


@pytest.mark.parametrize(
    "value",
    [
        # The letter header form "التاريخ:" (the date), with or without a space after the colon.
        "التاريخ: ١٤٤٨/٥/١٢هـ",
        "التاريخ:١٤٤٨/٥/١٢هـ",
        "التاريخ : ١٤٤٨/٥/١٢هـ",
        "التاريخ: ١٤٤٨/٥/١٢ه",
        "التاريخ: ١٤٤٨/٥/١٢ هـ",
        "التاريخ: 1448/5/12هـ",
        "التاريخ:1448/05/12ه",
        "التاريخ: 12/5/1448 هـ",
        "التاريخ: ١٢ جمادى الأولى ١٤٤٨هـ",
        "التاريخ: ١٤٤٨/٥/١٢هـ الموافق ٢٠٢٦/١٠/٢٣م",
    ],
)
def test_parse_hijri_text_letter_header_form(value: str) -> None:
    assert parse_hijri_text(value) == JUMADA_I_12_1448


def test_parse_hijri_text_header_form_still_needs_a_hijri_marker() -> None:
    assert parse_hijri_text("التاريخ: 1448/5/12") is None
    assert parse_hijri_text("التاريخ: 2026/10/23م") is None
