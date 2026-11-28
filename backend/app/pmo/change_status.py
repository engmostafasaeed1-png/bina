"""When a change record counts as approved, in Python and in SQL, and the money shown per currency.

The overview's per-project counts and the change-records list and cards all use these, so a
card and its list cannot disagree. ``approved_sql`` is the SQL twin of ``is_approved``.
"""

import re
from decimal import Decimal
from typing import Final

from pydantic import BaseModel
from sqlalchemy import ColumnElement, SQLColumnExpression, func

# A change record is approved when its normalised status (``normalised_status``) starts with
# "approved" ("Approved with Comments") or is "closed approved" ("Closed - Approved").
APPROVED_PREFIX: Final = "approved"
APPROVED_EXACT: Final = frozenset({"closed approved"})
# Anything but ASCII letters and digits separates words: an explicit ASCII rule, so Python and
# Postgres agree whatever the database's locale. The rule runs BEFORE lowering: lowering first
# would turn U+0130 or the Kelvin sign into ASCII in Python only.
_NOT_WORD: Final = re.compile(r"[^A-Za-z0-9]+")
_NOT_WORD_SQL: Final = "[^A-Za-z0-9]+"


class CurrencyAmount(BaseModel):
    currency: str | None
    amount: Decimal


def normalised_status(status_raw: str | None) -> str:
    """Lower case, with each run of punctuation and white space made one space, trimmed."""
    return _NOT_WORD.sub(" ", status_raw or "").lower().strip()


def is_approved(status_raw: str | None) -> bool:
    status = normalised_status(status_raw)
    return status.startswith(APPROVED_PREFIX) or status in APPROVED_EXACT


def approved_sql(column: SQLColumnExpression[str | None]) -> ColumnElement[bool]:
    """The SQL twin of ``is_approved``: never null (a missing status is not approved)."""
    status = func.btrim(
        func.lower(func.regexp_replace(func.coalesce(column, ""), _NOT_WORD_SQL, " ", "g"))
    )
    return (status.like(f"{APPROVED_PREFIX}%") | status.in_(sorted(APPROVED_EXACT))).is_(True)
