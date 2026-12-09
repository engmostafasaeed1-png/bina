"""The numbers check for status summaries: every number written must come from the figures."""

from datetime import date
from decimal import Decimal

from app.overview.status.numbers import figure_numbers, numbers_in, unmatched


def test_arabic_indic_digits_and_separators() -> None:
    assert numbers_in("المؤشر ٠٫٩٢ و ١٬٢٥٠ رسالة") == ["0.92", "1250"]
    assert numbers_in("رقم ۳") == ["3"]


def test_western_thousands() -> None:
    assert numbers_in("SAR 1,234,567.89") == ["1234567.89"]


def test_percent_is_plain_punctuation() -> None:
    assert numbers_in("done 92% so far") == ["92"]


def test_separator_only_between_digits() -> None:
    assert numbers_in("a 5, then 6.") == ["5", "6"]


def test_rounding_allowed() -> None:
    figures = {"spi": "0.9234"}
    assert unmatched(["SPI 0.92"], figures) == []
    assert unmatched(["SPI 0.93"], figures) == ["0.93"]
    assert unmatched(["92%"], figures) == ["92"]


def test_arabic_text_matches_figures() -> None:
    assert unmatched(["المؤشر ٠٫٩٢ و ١٬٢٥٠"], {"spi": "0.9234", "n": 1250}) == []


def test_iso_date_is_one_unit() -> None:
    assert numbers_in("finish 2027-01-11 ok") == ["2027-01-11"]
    assert numbers_in("الانتهاء ٢٠٢٧-٠١-١١ و٣") == ["2027-01-11", "3"]


def test_written_date_matches_whole_date_figure() -> None:
    for figure in ("2027-01-11T00:00:00+00:00", "2027-01-11"):
        assert unmatched(["finish 2027-01-11"], {"f": figure}) == []
        assert unmatched(["finish 2027-01-12"], {"f": figure}) == ["2027-01-12"]
    assert unmatched(["finish 2027-01-11"], {"f": date(2027, 1, 11)}) == []


def test_date_figure_gives_no_loose_parts() -> None:
    figures = {"f": "2027-01-11"}
    assert figure_numbers(figures) == set()
    assert unmatched(["on day 11", "in 2027", "month 1"], figures) == ["11", "2027", "1"]


def test_date_matches_dates_only() -> None:
    assert unmatched(["2027-01-11"], {"n": 2027}) == ["2027-01-11"]


def test_whole_number_is_not_rounded() -> None:
    assert unmatched(["5 overdue"], {"n": "4.6"}) == ["5"]
    assert unmatched(["5 overdue"], {"n": 5}) == []
    assert unmatched(["0.9 index"], {"n": "0.9234"}) == []  # one decimal still rounds


def test_thousands_groups_are_three_digits() -> None:
    assert numbers_in("1,2") == ["1", "2"]
    assert numbers_in("1,234") == ["1234"]
    assert numbers_in("12,3456") == ["12", "3456"]
    assert numbers_in("١٬٢٣٤") == ["1234"]


def test_huge_figure_does_not_crash() -> None:
    assert unmatched(["0.5"], {"n": Decimal("1e60")}) == ["0.5"]


def test_negative_days() -> None:
    assert unmatched(["3 days ahead"], {"days_late": -3}) == []


def test_bools_not_numbers() -> None:
    assert figure_numbers({"x": True}) == set()


def test_free_text_digits_are_not_figures() -> None:
    figures = {"name": "Tower 2", "code": "spi_below_floor"}
    assert figure_numbers(figures) == set()
    assert unmatched(["Tower 2"], figures) == ["2"]


def test_keys_are_not_figures() -> None:
    assert figure_numbers({"7": 1}) == {1}


def test_unmatched_deduplicates_in_order() -> None:
    assert unmatched(["5 and 9", "9 then 5 then 4"], {"a": 1}) == ["5", "9", "4"]


def test_nested_leaves() -> None:
    figures = {"a": [{"b": "12.50"}, 3]}
    assert figure_numbers(figures) == {Decimal("12.50"), Decimal(3)}
    assert unmatched(["12.5 and 3"], figures) == []
