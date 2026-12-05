"""The demo escrow story (off-plan escrow, step 1): Al-Rimal Residences (AR-P1), the demo
company's employer project, has an escrow account with five stages, certificates for the first
three, two paid draws and a third stage that can be drawn now. The contractor project has none.

The tests read the screen back through the route functions the API uses."""

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth import CurrentUser
from app.db import tenant_session
from app.demo.pack import build_demo_pack
from app.demo.seed import ADMIN_EMAIL, ADMIN_ROLES
from app.documents.storage import ObjectStore
from app.escrow import api as escrow_api
from app.escrow import setup
from tests.demo.conftest import TODAY, USERS, seed_demo

pytestmark = pytest.mark.usefixtures("app_engine_reset")


@pytest.mark.usefixtures("demo_slot")
async def test_demo_escrow_story(owner_engine: AsyncEngine, store: ObjectStore) -> None:
    report = await seed_demo(owner_engine, store)
    assert report.escrow_draws == 2
    admin = CurrentUser(
        user_id=USERS.admin, tenant_id=report.tenant_id, email=ADMIN_EMAIL, roles=ADMIN_ROLES
    )
    project_id = report.projects["developer"]

    view = await escrow_api.get_escrow(project_id, admin)
    draws = await escrow_api.list_draws(project_id, admin)

    assert view.account is not None
    assert view.account.licence_number == "WAFI-DEMO-0417"
    assert view.account.bank_name == "Demo Bank"
    assert view.account.account_last4 == "4417"
    assert view.account.scope_wbs  # the tower's WBS codes
    pack = build_demo_pack(TODAY)
    assert view.account.scope_wbs == [c for c, _ in pack.developer_schedule[-1].wbs[1:]]

    assert [s.position for s in view.stages] == [1, 2, 3, 4, 5]
    thresholds = [s.threshold_pct for s in view.stages]
    assert thresholds == sorted(set(thresholds))  # strictly rising
    expected = view.expected.total.expected_pct
    assert view.expected.source == "schedule" and expected is not None
    assert thresholds[0] < thresholds[1] < expected  # stages 1-2 are below expected progress
    assert len(view.certificates) == 3
    certified = max(view.certificates, key=lambda c: (c.issued_on, c.created_at)).certified_pct
    assert thresholds[1] < thresholds[2] <= certified  # stage 3 sits just below it
    assert certified - thresholds[2] <= 2

    assert sorted((d.stage_name, d.status) for d in draws) == [
        (view.stages[0].name, "paid"),
        (view.stages[1].name, "paid"),
    ]
    assert all(d.amount_paid == d.requested_amount for d in draws)

    # Stage 3 can be drawn: one "draw ready" warning and no other.
    assert [(w.code, w.stage_id) for w in view.warnings] == [("draw_ready", view.stages[2].id)]

    # The contractor's project is not an escrow project.
    async with tenant_session(report.tenant_id) as session:
        assert await setup.get_account(session, report.projects["contractor"]) is None
