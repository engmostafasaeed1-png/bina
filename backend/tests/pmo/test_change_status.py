"""The approved test of a change record: the SQL twin agrees with the Python one."""

import pytest
from sqlalchemy import Text, literal, select, type_coerce
from sqlalchemy.ext.asyncio import AsyncEngine

from app.pmo.change_status import approved_sql, is_approved

STATUSES = [
    "Approved",
    "approved - final",
    "Closed/Approved",
    "closed  approved",
    "Pending",
    "",
    None,
    "Not approved",
    "Approved with Comments",
    "Closed_Approved",
    "  APPROVED  ",
    "Disapproved",
    "معتمد",
    "معتمد - Approved",
    " Approved",
    "Closed - Approved",
    "ClosedـApproved",
    "٣ Approved",
    "Approvedً",
    "Approved final",
    "approved_final",
    "Approvedé",
    "éApproved",
    "İApproved",
    "K approved",
    "Approvedİ",
]


@pytest.mark.parametrize("value", STATUSES)
async def test_approved_sql_agrees_with_python(
    owner_engine: AsyncEngine, value: str | None
) -> None:
    async with owner_engine.connect() as conn:
        found = await conn.execute(select(approved_sql(type_coerce(literal(value), Text))))
        assert found.scalar_one() is is_approved(value)


# Letters that lower to ASCII in Python only (U+0130 to "i" and a combining dot, the Kelvin
# sign to "k"): they separate words like any other non-ASCII character, so each of these is
# approved, in Python and in SQL alike. Agreement alone would also pass if both were wrong.
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("İApproved", True),
        ("Approvedİ", True),
        ("K approved", True),
        ("ApprovedK", True),
        ("İ", False),
        ("K", False),
        ("ClosedİApproved", True),
        ("NotKApproved", False),
    ],
)
async def test_letters_that_lower_to_ascii_separate_words(
    owner_engine: AsyncEngine, value: str, expected: bool
) -> None:
    assert is_approved(value) is expected
    async with owner_engine.connect() as conn:
        found = await conn.execute(select(approved_sql(type_coerce(literal(value), Text))))
        assert found.scalar_one() is expected
