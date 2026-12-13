"""The conditions the PMO lists and their summaries share."""

from datetime import date
from zoneinfo import ZoneInfo

from sqlalchemy.dialects import postgresql
from sqlalchemy.sql import ClauseElement

from app.pmo.filters import company_day, contains, day_range
from app.pmo.models import MailItem, PmoImport


def _sql(clause: ClauseElement) -> str:
    dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    return str(clause.compile(dialect=dialect, compile_kwargs={"literal_binds": True}))


def test_contains_takes_like_characters_literally() -> None:
    assert contains("50%_a\\b") == "%50\\%\\_a\\\\b%"


def test_day_range_bounds_each_given_end_inclusively() -> None:
    assert day_range(MailItem.sent_on, None, None) == []
    both = day_range(MailItem.sent_on, date(2026, 11, 1), date(2026, 11, 30))
    assert [_sql(c) for c in both] == [
        "mail_items.sent_on >= '2026-11-01'",
        "mail_items.sent_on <= '2026-11-30'",
    ]
    (end,) = day_range(MailItem.sent_on, None, date(2026, 11, 30))
    assert _sql(end) == "mail_items.sent_on <= '2026-11-30'"


def test_company_day_reads_the_timestamp_in_the_company_zone() -> None:
    day = company_day(PmoImport.created_at, ZoneInfo("Asia/Riyadh"))
    assert _sql(day) == "CAST(timezone('Asia/Riyadh', pmo_imports.created_at) AS DATE)"
