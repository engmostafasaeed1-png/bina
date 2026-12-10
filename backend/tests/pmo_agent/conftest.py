"""Shared fixtures for the PMO agent tests."""

import uuid
from datetime import date, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.notices import clocks


@pytest.fixture(autouse=True)
def _company_today_is_the_test_date(monkeypatch: pytest.MonkeyPatch) -> None:
    """The tools count days from the company's date (Asia/Riyadh by default), the tests from
    the machine's: pin the company's date to the machine's so a run near midnight UTC, when
    Riyadh is already on the next day, counts the same days."""

    async def machine_today(session: AsyncSession, tenant_id: uuid.UUID) -> date:
        return datetime.now().date()

    monkeypatch.setattr(clocks, "company_today", machine_today)
