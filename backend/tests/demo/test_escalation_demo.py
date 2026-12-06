"""The demo price escalation stories: AR-P1 (the developer's project, exposure wording) shows the
main story, a price move that crossed the 5 % threshold with a provisional latest month and a
revised period; C2-MARINE (the contractor's project, claimable wording) stays within its threshold.
The index values are demo figures, never official ones.

The tests read the screen back through the route functions the API uses."""

from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth import CurrentUser
from app.demo.pack import build_demo_pack, escalation_values
from app.demo.seed import ADMIN_EMAIL, ADMIN_ROLES
from app.documents.storage import ObjectStore
from app.escalation import api as escalation_api
from tests.demo.conftest import TODAY, USERS, seed_demo

pytestmark = pytest.mark.usefixtures("app_engine_reset")


@pytest.mark.usefixtures("demo_slot")
async def test_demo_escalation_story(owner_engine: AsyncEngine, store: ObjectStore) -> None:
    report = await seed_demo(owner_engine, store)
    admin = CurrentUser(
        user_id=USERS.admin, tenant_id=report.tenant_id, email=ADMIN_EMAIL, roles=ADMIN_ROLES
    )

    library = await escalation_api.get_series(admin)
    assert len(library) == 4
    assert all("demo values" in s.name_en and "not official" in s.name_en for s in library)
    assert all(s.source == "Demo values for the demo company only" for s in library)
    assert all(s.country == "SA" and s.latest_value is not None for s in library)

    view = await escalation_api.get_escalation(report.projects["developer"], admin)
    assert view.contract is not None and view.results is not None
    assert view.contract.currency == "SAR"
    assert view.contract.contract_value == Decimal(96_000_000)
    periods = view.results.periods
    assert len(periods) == 12
    first, last = periods[0], periods[-1]
    assert first.pn is not None and abs(first.pn - 1) < Decimal("0.01")
    assert last.pn is not None and abs(last.pn - 1) > Decimal("0.06")
    assert all(p.pn is not None and abs(p.pn - 1) > Decimal("0.05") for p in periods[-2:])
    assert first.provisional is False
    assert last.provisional is True
    assert periods[10].revision is not None and periods[10].revision != Decimal("0.00")
    assert [w.code for w in view.warnings] == ["threshold_crossed"]
    assert view.wording == "exposure"
    assert view.claims_link == "contract?tab=claims"
    assert view.results.cap_used_pct is not None and view.results.cap_used_pct < 50
    assert all(not p.missing for p in periods)

    marine = await escalation_api.get_escalation(report.projects["contractor"], admin)
    assert marine.results is not None
    assert len(marine.results.periods) == 6
    assert marine.warnings == []
    assert marine.wording == "claimable"
    assert all(p.pn is not None for p in marine.results.periods)


def test_demo_escalation_values_are_deterministic() -> None:
    first = build_demo_pack(TODAY)
    second = build_demo_pack(TODAY)
    assert first.escalation_values == second.escalation_values
    assert first.escalation_values == escalation_values(TODAY)
    steel = first.escalation_values["steel"]
    assert steel[-1][2] == "provisional"
    assert any(row[2] == "final" and row[3] is not None for row in steel)
