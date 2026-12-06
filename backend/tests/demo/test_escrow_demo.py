"""The demo escrow story (off-plan escrow, step 1): Al-Rimal Residences (AR-P1), the demo
company's employer project, has an escrow account with five stages, certificates for the first
three, two paid draws and a third stage that can be drawn now. The contractor project has none.

The tests read the screen back through the route functions the API uses."""

import re
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth import CurrentUser
from app.db import tenant_session
from app.demo.pack import build_demo_pack
from app.demo.seed import ADMIN_EMAIL, ADMIN_ROLES
from app.documents.storage import ObjectStore
from app.escrow import api as escrow_api
from app.escrow import setup
from app.escrow.schemas import StatementLineView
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

    # Stage 3 can be drawn, and sales are ahead of the certified progress; nothing else.
    assert sorted((w.code, w.stage_id) for w in view.warnings) == [
        ("draw_ready", view.stages[2].id),
        ("sales_ahead", None),
    ]
    ahead = next(w for w in view.warnings if w.code == "sales_ahead")
    gap = Decimal(ahead.figures["collected_share_pct"]) - Decimal(ahead.figures["certified_pct"])
    assert Decimal(ahead.figures["certified_pct"]) == certified
    assert 23 <= gap <= 29  # clearly above the 20 points, not on the boundary

    # The money: about 120 units, 14 months of payments, a bank statement that agrees.
    assert view.money is not None
    money = view.money
    units = await escrow_api.list_units(project_id, admin, limit=500)
    assert 110 <= len(units) <= 130
    assert all(u.buyer_ref is None or re.fullmatch(r"B-\d{4}", u.buyer_ref) for u in units)
    assert {u.status for u in units} == {"available", "reserved", "sold", "cancelled"}
    payments = await escrow_api.list_payments(project_id, admin, limit=5000)
    span = (max(p.paid_on for p in payments) - min(p.paid_on for p in payments)).days
    assert 12 * 30 <= span <= 14 * 31 + 15
    assert {p.kind for p in payments} == {"reservation", "instalment", "refund"}
    assert money.collected == sum((p.amount for p in payments), Decimal(0))
    assert money.released == sum((d.amount_paid or Decimal(0) for d in draws), Decimal(0))
    assert money.expected_balance == money.collected - money.released
    assert money.bank_balance == money.expected_balance  # the statement agrees to the riyal
    assert money.bank_balance_on is not None and money.bank_balance_on <= TODAY

    lines = await escrow_api.list_statement(project_id, admin, limit=5000)
    days: dict[date, list[StatementLineView]] = {}
    for line in lines:
        assert line.balance is not None
        if line.amount > 0:  # money in: the description (a payer) is not kept, ruling R25
            assert line.description == ""
        else:
            assert re.fullmatch(r"Buyer refund|Escrow release - draw \d", line.description)
        days.setdefault(line.posted_on, []).append(line)
    end = Decimal(0)  # the running balance is unbroken: each day ends where its lines say
    for day in sorted(days):
        end += sum((line.amount for line in days[day]), Decimal(0))
        assert end in {line.balance for line in days[day]}
    assert end == money.bank_balance
    matched = await escrow_api.list_statement(project_id, admin, status="matched", limit=50)
    assert {m.draw_id for m in matched} == {d.id for d in draws} and len(matched) == 2
    for line in matched:
        draw = next(d for d in draws if d.id == line.draw_id)
        assert draw.amount_paid is not None and line.amount == -draw.amount_paid

    # The contractor's project is not an escrow project.
    async with tenant_session(report.tenant_id) as session:
        assert await setup.get_account(session, report.projects["contractor"]) is None
