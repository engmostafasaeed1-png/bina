"""Conditions the PMO lists and their summaries share."""

from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, Date, SQLColumnExpression, func


def contains(value: str) -> str:
    """An ``ilike`` pattern (escape ``\\``) for ``value`` anywhere, its ``%``, ``_`` and
    backslash taken literally."""
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def company_day(at: SQLColumnExpression[datetime], tz: ZoneInfo) -> ColumnElement[date]:
    """The calendar day of the timestamp ``at`` in the company's time zone ``tz``."""
    return func.timezone(tz.key, at).cast(Date)


def day_range(
    day: SQLColumnExpression[Any], start: date | None, end: date | None
) -> list[ColumnElement[bool]]:
    """``day`` from ``start`` to ``end``, both inclusive; a missing end leaves that side open."""
    where: list[ColumnElement[bool]] = []
    if start is not None:
        where.append(day >= start)
    if end is not None:
        where.append(day <= end)
    return where
