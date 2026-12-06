"""Money figures, bank-line matching and the step-2 warnings, on real rows."""

import io
import uuid
import zipfile
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from typing import Any

import httpx
import pytest
from docx import Document
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.escrow.models import EscrowAccount
from app.escrow.money import MoneyView, money, suggest_matches
from app.escrow.pack import build_pack
from app.escrow.warnings import step1_warnings
from tests.escrow.helpers import MANAGER, add_certificate, escrow_project, share_stage
from tests.pmo.conftest import bearer

pytestmark = pytest.mark.usefixtures("oidc_patched", "pmo_tenants")

TODAY = date(2026, 7, 15)


async def _account(owner_engine: AsyncEngine, project: uuid.UUID) -> uuid.UUID:
    async with owner_engine.connect() as conn:
        found: uuid.UUID = (
            await conn.execute(
                text("select id from escrow_accounts where project_id = :p"), {"p": project}
            )
        ).scalar_one()
        return found


async def _unit(
    owner_engine: AsyncEngine,
    tenant: uuid.UUID,
    account: uuid.UUID,
    ref: str,
    price: str,
    status: str,
) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into escrow_units (tenant_id, account_id, unit_ref, price, status) "
                "values (:t, :a, :r, :p, :s)"
            ),
            {"t": tenant, "a": account, "r": ref, "p": price, "s": status},
        )


async def _payment(
    owner_engine: AsyncEngine,
    tenant: uuid.UUID,
    account: uuid.UUID,
    ref: str,
    on: date,
    amount: str,
    kind: str = "instalment",
) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into escrow_payments (tenant_id, account_id, unit_ref, paid_on, amount, "
                "kind, line_key) values (:t, :a, :r, :d, :m, :k, :key)"
            ),
            {
                "t": tenant,
                "a": account,
                "r": ref,
                "d": on,
                "m": amount,
                "k": kind,
                "key": str(uuid.uuid4()),
            },
        )


async def _line(
    owner_engine: AsyncEngine,
    tenant: uuid.UUID,
    account: uuid.UUID,
    on: date,
    amount: str,
    balance: str | None = None,
    description: str = "transfer",
) -> str:
    async with owner_engine.begin() as conn:
        return str(
            (
                await conn.execute(
                    text(
                        "insert into escrow_statement_lines (tenant_id, account_id, posted_on, "
                        "description, amount, balance, line_key) values "
                        "(:t, :a, :d, :desc, :m, :b, :key) returning id"
                    ),
                    {
                        "t": tenant,
                        "a": account,
                        "d": on,
                        "desc": description,
                        "m": amount,
                        "b": balance,
                        "key": str(uuid.uuid4()),
                    },
                )
            ).scalar_one()
        )


async def _paid_draw(
    owner_engine: AsyncEngine,
    tenant: uuid.UUID,
    account: uuid.UUID,
    stage: str,
    amount: str,
    approved_at: datetime,
    status: str = "paid",
) -> str:
    async with owner_engine.begin() as conn:
        return str(
            (
                await conn.execute(
                    text(
                        "insert into escrow_draws (tenant_id, account_id, stage_id, status, "
                        "requested_amount, amount_paid, approved_at, created_by) values "
                        "(:t, :a, :s, :st, :m, :paid, :ap, 'u') returning id"
                    ),
                    {
                        "t": tenant,
                        "a": account,
                        "s": stage,
                        "st": status,
                        "m": amount,
                        "paid": amount if status == "paid" else None,
                        "ap": approved_at,
                    },
                )
            ).scalar_one()
        )


async def _setup(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    scope: list[str] | None = None,
) -> tuple[uuid.UUID, uuid.UUID, list[dict[str, Any]]]:
    project, stages = await escrow_project(
        client,
        owner_engine,
        store,
        tenant,
        [share_stage("Foundations", "20", "40"), share_stage("Structure", "50", "60")],
        scope=scope,
    )
    return project, await _account(owner_engine, project), stages


async def _money(tenant: uuid.UUID, account: uuid.UUID, today: date = TODAY) -> MoneyView:
    async with tenant_session(tenant) as session:
        row = await session.get(EscrowAccount, account)
        assert row is not None
        return await money(session, row, today)


async def _warnings(tenant: uuid.UUID, account: uuid.UUID) -> dict[str, dict[str, str]]:
    async with tenant_session(tenant) as session:
        row = await session.get(EscrowAccount, account)
        assert row is not None
        return {w.kind: w.figures for w in await step1_warnings(session, row, TODAY)}


async def test_collected_excludes_cancelled_units_from_sold_value(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    _, account, _ = await _setup(client, tenant, owner_engine, store)
    await _unit(owner_engine, tenant, account, "A-1", "1000000", "sold")
    await _unit(owner_engine, tenant, account, "A-2", "500000", "reserved")
    await _unit(owner_engine, tenant, account, "A-3", "700000", "cancelled")
    await _unit(owner_engine, tenant, account, "A-4", "900000", "available")
    await _payment(owner_engine, tenant, account, "A-1", date(2026, 6, 1), "250000")
    await _payment(owner_engine, tenant, account, "A-3", date(2026, 6, 2), "70000")
    await _payment(owner_engine, tenant, account, "A-3", date(2026, 6, 20), "-70000", "refund")
    await _payment(owner_engine, tenant, account, "A-2", date(2026, 8, 1), "50000")  # after today

    view = await _money(tenant, account)
    assert view.sold_value == D("1500000")  # cancelled and available are not sold
    assert view.collected == D("250000")  # the future payment is not collected yet
    assert view.released == D("0")
    assert view.expected_balance == D("250000")
    assert view.collected_share_pct == D("16.67")
    assert view.bank_balance is None


async def test_refund_larger_than_paid_never_negative(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    _, account, _ = await _setup(client, tenant, owner_engine, store)
    await _unit(owner_engine, tenant, account, "A-1", "1000000", "sold")
    await _payment(owner_engine, tenant, account, "A-1", date(2026, 6, 1), "100000")
    await _payment(owner_engine, tenant, account, "A-1", date(2026, 6, 5), "-250000", "refund")
    view = await _money(tenant, account)
    assert view.collected == D("0")
    assert view.expected_balance == D("0")
    assert view.collected_share_pct == D("0")
    assert all(p.collected_share_pct is None or p.collected_share_pct >= 0 for p in view.monthly)


async def test_sales_ahead_threshold(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, account, _ = await _setup(client, tenant, owner_engine, store)
    await add_certificate(client, tenant, project, "10")
    await _unit(owner_engine, tenant, account, "A-1", "10000000", "sold")
    await _payment(owner_engine, tenant, account, "A-1", date(2026, 6, 1), "3000000")
    assert "sales_ahead" not in await _warnings(tenant, account)  # 30.00 - 10 = exactly 20

    await _payment(owner_engine, tenant, account, "A-1", date(2026, 6, 2), "1000")
    found = await _warnings(tenant, account)  # 30.01 - 10 = 20.01
    assert found["sales_ahead"]["collected_share_pct"] == "30.01"
    assert found["sales_ahead"]["certified_pct"] == "10.00"

    async with tenant_session(tenant) as session:
        row = await session.get(EscrowAccount, account)
        assert row is not None
        warns = [w for w in await step1_warnings(session, row, TODAY) if w.kind == "sales_ahead"]
    assert [w.severity for w in warns] == ["warn"]


async def test_balance_mismatch_tolerance(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    _, account, _ = await _setup(client, tenant, owner_engine, store)
    await _unit(owner_engine, tenant, account, "A-1", "100000000", "sold")
    await _payment(owner_engine, tenant, account, "A-1", date(2026, 6, 1), "1000000")
    await _line(owner_engine, tenant, account, date(2026, 6, 2), "1000000", "1010000")
    assert "balance_mismatch" not in await _warnings(tenant, account)  # diff 10,000: allowed

    await _line(owner_engine, tenant, account, date(2026, 6, 3), "1", "1010001")
    found = await _warnings(tenant, account)  # diff 10,001: over the SAR 10,000 floor
    assert found["balance_mismatch"]["difference"] == "10001.0000"
    async with tenant_session(tenant) as session:
        row = await session.get(EscrowAccount, account)
        assert row is not None
        severity = [w.severity for w in await step1_warnings(session, row, TODAY)]
    assert "alert" in severity

    # expected 5,000,000: 0.5% = 25,000 is the tolerance
    await _payment(owner_engine, tenant, account, "A-1", date(2026, 6, 4), "4000000")
    await _line(owner_engine, tenant, account, date(2026, 6, 5), "1", "5025000")
    assert "balance_mismatch" not in await _warnings(tenant, account)
    await _line(owner_engine, tenant, account, date(2026, 6, 6), "1", "5025001")
    assert "balance_mismatch" in await _warnings(tenant, account)


async def test_match_suggestion_and_confirm(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, account, stages = await _setup(client, tenant, owner_engine, store)
    approved = datetime(2026, 6, 10, 9, 0, tzinfo=UTC)
    draw = await _paid_draw(owner_engine, tenant, account, stages[0]["id"], "4800000", approved)
    near = await _line(
        owner_engine, tenant, account, date(2026, 6, 20), "-4800000.50", None, "SECRET-TEXT"
    )
    await _line(owner_engine, tenant, account, date(2026, 8, 1), "-4800000")  # 52 days later
    await _line(owner_engine, tenant, account, date(2026, 6, 21), "-4700000")  # other amount
    await _line(owner_engine, tenant, account, date(2026, 6, 22), "4800000")  # money in

    async with tenant_session(tenant) as session:
        row = await session.get(EscrowAccount, account)
        assert row is not None
        suggestions = await suggest_matches(session, row)
    assert [(str(s.line_id), str(s.draw_id)) for s in suggestions] == [(near, draw)]

    listed = await client.get(
        f"/projects/{project}/escrow/statement", headers=bearer(tenant, "viewer")
    )
    assert listed.status_code == 200
    by_id = {line["id"]: line for line in listed.json()}
    assert by_id[near]["suggested_draw_id"] == draw
    assert by_id[near]["description"] == "SECRET-TEXT"
    assert by_id[near]["draw_id"] is None

    denied = await client.post(
        f"/escrow/statement-lines/{near}/match",
        headers=bearer(tenant, "viewer"),
        json={"draw_id": draw},
    )
    assert denied.status_code == 403
    bad = await client.post(
        f"/escrow/statement-lines/{near}/match",
        headers=bearer(tenant, MANAGER),
        json={"draw_id": str(uuid.uuid4())},
    )
    assert bad.status_code == 422
    missing = await client.post(
        f"/escrow/statement-lines/{uuid.uuid4()}/match",
        headers=bearer(tenant, MANAGER),
        json={"draw_id": draw},
    )
    assert missing.status_code == 404

    ok = await client.post(
        f"/escrow/statement-lines/{near}/match",
        headers=bearer(tenant, MANAGER),
        json={"draw_id": draw},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["draw_id"] == draw
    again = await client.get(
        f"/projects/{project}/escrow/statement?status=matched", headers=bearer(tenant, "viewer")
    )
    assert [line["id"] for line in again.json()] == [near]
    async with tenant_session(tenant) as session:
        row = await session.get(EscrowAccount, account)
        assert row is not None
        assert await suggest_matches(session, row) == []  # the draw is taken

    cleared = await client.post(
        f"/escrow/statement-lines/{near}/match",
        headers=bearer(tenant, MANAGER),
        json={"draw_id": None},
    )
    assert cleared.status_code == 200
    assert cleared.json()["draw_id"] is None

    async with owner_engine.connect() as conn:
        events = (
            await conn.execute(
                text(
                    "select action, data::text from audit_events where tenant_id = :t "
                    "and action like 'escrow.statement_line%' order by at, id"
                ),
                {"t": tenant},
            )
        ).all()
    assert [e[0] for e in events] == [
        "escrow.statement_line_matched",
        "escrow.statement_line_cleared",
    ]
    assert all("SECRET-TEXT" not in e[1] for e in events)
    assert draw in events[0][1]


async def test_monthly_series(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, account, _ = await _setup(client, tenant, owner_engine, store)
    await _unit(owner_engine, tenant, account, "A-1", "1000000", "sold")
    await _payment(owner_engine, tenant, account, "A-1", date(2026, 4, 30), "100000")
    await _payment(owner_engine, tenant, account, "A-1", date(2026, 6, 10), "200000")
    await _payment(owner_engine, tenant, account, "A-1", date(2026, 6, 12), "-50000", "refund")
    await add_certificate(client, tenant, project, "25")  # issued 2026-06-01

    view = await _money(tenant, account)
    assert [p.month for p in view.monthly] == [
        "2026-04",
        "2026-05",
        "2026-06",
        "2026-07",
    ]
    assert [p.collected_share_pct for p in view.monthly] == [D("10"), D("10"), D("25"), D("25")]
    assert [p.certified_pct for p in view.monthly] == [None, None, D("25"), D("25")]


async def test_create_draw_uses_collected_in_step2(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, account, stages = await _setup(client, tenant, owner_engine, store)
    await _unit(owner_engine, tenant, account, "A-1", "20000000", "sold")
    await _payment(owner_engine, tenant, account, "A-1", date(2026, 6, 1), "10000000")

    r = await client.post(
        f"/projects/{project}/escrow/draws",
        headers=bearer(tenant, MANAGER),
        json={"stage_id": stages[0]["id"]},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert D(body["suggested_amount"]) == D("4000000")  # 40% of the 10,000,000 collected
    assert D(body["collected_to_date"]) == D("10000000")
    assert body["collected_as_of"] is not None

    given = await client.post(
        f"/projects/{project}/escrow/draws",
        headers=bearer(tenant, MANAGER),
        json={
            "stage_id": stages[1]["id"],
            "collected_to_date": "1000000",
            "collected_as_of": "2026-06-30",
        },
    )
    assert D(given.json()["collected_to_date"]) == D("1000000")  # a typed figure wins
    assert given.json()["collected_as_of"] == "2026-06-30"


async def test_lists_filter_and_money_view(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, account, _ = await _setup(client, tenant, owner_engine, store)
    view = await client.get(f"/projects/{project}/escrow", headers=bearer(tenant, "viewer"))
    assert view.json()["money"] is None  # step 1: nothing loaded

    await _unit(owner_engine, tenant, account, "A-101", "1000000", "sold")
    await _unit(owner_engine, tenant, account, "B_202", "800000", "available")
    await _payment(
        owner_engine, tenant, account, "A-101", date(2026, 6, 1), "100000", "reservation"
    )
    await _payment(owner_engine, tenant, account, "A-101", date(2026, 6, 9), "-1000", "refund")
    await _line(owner_engine, tenant, account, date(2026, 6, 2), "100000", "100000", "rent")

    head = bearer(tenant, "viewer")
    units = await client.get(f"/projects/{project}/escrow/units?q=a-1", headers=head)
    assert [u["unit_ref"] for u in units.json()] == ["A-101"]
    literal = await client.get(f"/projects/{project}/escrow/units?q=_", headers=head)
    assert [u["unit_ref"] for u in literal.json()] == ["B_202"]  # "_" is not a wildcard
    avail = await client.get(f"/projects/{project}/escrow/units?status=available", headers=head)
    assert [u["unit_ref"] for u in avail.json()] == ["B_202"]
    refunds = await client.get(f"/projects/{project}/escrow/payments?status=refund", headers=head)
    assert [D(p["amount"]) for p in refunds.json()] == [D("-1000")]
    lines = await client.get(f"/projects/{project}/escrow/statement?q=ren", headers=head)
    assert [line["description"] for line in lines.json()] == ["rent"]
    assert "ren" not in lines.text.replace("rent", "")

    overall = (await client.get(f"/projects/{project}/escrow", headers=head)).json()["money"]
    assert D(overall["sold_value"]) == D("1000000")
    assert D(overall["collected"]) == D("99000")
    assert D(overall["bank_balance"]) == D("100000")
    assert overall["monthly"][0]["month"] == "2026-06"


async def test_pack_money_annex_in_step2(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, account, stages = await _setup(client, tenant, owner_engine, store)

    async def texts(draw: str) -> list[str]:
        async with tenant_session(tenant) as session:
            _, data = await build_pack(session, store, uuid.UUID(draw))
        zf = zipfile.ZipFile(io.BytesIO(data))
        out = []
        for name in ("report-en.docx", "report-ar.docx"):
            doc = Document(io.BytesIO(zf.read(name)))
            out.append("\n".join(p.text for p in doc.paragraphs))
        return out

    first = await client.post(
        f"/projects/{project}/escrow/draws",
        headers=bearer(tenant, MANAGER),
        json={"stage_id": stages[0]["id"], "requested_amount": "1000"},
    )
    en, ar = await texts(first.json()["id"])
    assert "Amounts" not in en and "المبالغ" not in ar  # step 1 is unchanged

    today = datetime.now(UTC).date() - timedelta(days=1)
    await _unit(owner_engine, tenant, account, "A-1", "20000000", "sold")
    await _payment(owner_engine, tenant, account, "A-1", today, "10000000")
    await _line(owner_engine, tenant, account, today, "10000000", "10000000")
    second = await client.post(
        f"/projects/{project}/escrow/draws",
        headers=bearer(tenant, MANAGER),
        json={"stage_id": stages[1]["id"]},
    )
    assert second.status_code == 201, second.text
    en, ar = await texts(second.json()["id"])
    assert "Amounts" in en
    assert "Sold value (SAR): 20,000,000.00" in en
    assert "Collected from buyers (SAR): 10,000,000.00" in en
    assert "Bank balance (SAR): 10,000,000.00" in en
    assert "المبالغ" in ar
    assert "قيمة المبيعات (ريال): 20,000,000.00" in ar


async def test_bank_balance_is_the_last_line_of_the_day(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    _, account, _ = await _setup(client, tenant, owner_engine, store)
    # one import: the same day, the same insert time; the last file line has the smallest id
    rows = [
        (1, "ffffffff-0000-4000-8000-000000000001", "900"),
        (2, "aaaaaaaa-0000-4000-8000-000000000002", "800"),
        (3, "11111111-0000-4000-8000-000000000003", "700"),
    ]
    async with owner_engine.begin() as conn:
        for number, line_id, balance in rows:
            await conn.execute(
                text(
                    "insert into escrow_statement_lines (id, tenant_id, account_id, posted_on, "
                    "amount, balance, line_key, line_no) values (:i, :t, :a, :d, -100, :b, :k, :n)"
                ),
                {
                    "i": line_id,
                    "t": tenant,
                    "a": account,
                    "d": date(2026, 6, 2),
                    "b": balance,
                    "k": f"k{number}",
                    "n": number,
                },
            )
    view = await _money(tenant, account)
    assert view.bank_balance == D("700")
    assert view.bank_balance_on == date(2026, 6, 2)


async def test_balance_mismatch_uses_the_expected_balance_at_the_bank_date(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    _, account, _ = await _setup(client, tenant, owner_engine, store)
    await _unit(owner_engine, tenant, account, "A-1", "100000000", "sold")
    await _payment(owner_engine, tenant, account, "A-1", date(2026, 6, 1), "1000000")
    await _line(owner_engine, tenant, account, date(2026, 6, 2), "1000000", "1000000")
    await _payment(owner_engine, tenant, account, "A-1", date(2026, 7, 10), "5000000")
    # the later payment is not in the bank figure yet: no alert
    assert "balance_mismatch" not in await _warnings(tenant, account)
    await _line(owner_engine, tenant, account, date(2026, 7, 11), "1", "1500000")
    assert "balance_mismatch" in await _warnings(tenant, account)  # 6,000,000 expected then


async def test_sales_ahead_counts_uncertified_codes_as_zero(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    codes = ["C1", "C2", "C3", "C4", "C5"]
    project, account, _ = await _setup(client, tenant, owner_engine, store, scope=codes)
    await add_certificate(client, tenant, project, "80", "C1")  # 80 / 5 codes = 16
    await _unit(owner_engine, tenant, account, "A-1", "10000000", "sold")
    await _payment(owner_engine, tenant, account, "A-1", date(2026, 6, 1), "3600000")
    assert "sales_ahead" not in await _warnings(tenant, account)  # 36.00 - 16 = exactly 20
    await _payment(owner_engine, tenant, account, "A-1", date(2026, 6, 2), "1000")
    found = await _warnings(tenant, account)
    assert found["sales_ahead"]["certified_pct"] == "16.00"


async def test_create_draw_without_payments_keeps_step1_behaviour(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, account, stages = await _setup(client, tenant, owner_engine, store)
    await _unit(owner_engine, tenant, account, "A-1", "20000000", "sold")
    await _line(owner_engine, tenant, account, date(2026, 6, 2), "100", "100")
    r = await client.post(
        f"/projects/{project}/escrow/draws",
        headers=bearer(tenant, MANAGER),
        json={"stage_id": stages[0]["id"]},
    )
    assert r.status_code == 422 and r.json()["code"] == "amount_needed"


async def test_the_database_holds_one_line_per_draw(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    _, account, stages = await _setup(client, tenant, owner_engine, store)
    approved = datetime(2026, 6, 10, 9, 0, tzinfo=UTC)
    paid = await _paid_draw(owner_engine, tenant, account, stages[0]["id"], "1000", approved)
    out_a = await _line(owner_engine, tenant, account, date(2026, 6, 11), "-1000")
    out_b = await _line(owner_engine, tenant, account, date(2026, 6, 12), "-1000")
    set_draw = text("update escrow_statement_lines set draw_id = :d where id = :l")
    async with owner_engine.begin() as conn:
        await conn.execute(set_draw, {"d": paid, "l": out_a})

    with pytest.raises(IntegrityError, match="uq_escrow_statement_lines_draw"):
        async with owner_engine.begin() as conn:
            await conn.execute(set_draw, {"d": paid, "l": out_b})


async def test_match_refusals_and_no_audit_without_change(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    _, account, stages = await _setup(client, tenant, owner_engine, store)
    approved = datetime(2026, 6, 10, 9, 0, tzinfo=UTC)
    paid = await _paid_draw(owner_engine, tenant, account, stages[0]["id"], "1000", approved)
    draft = await _paid_draw(
        owner_engine, tenant, account, stages[1]["id"], "1000", approved, status="draft"
    )
    out_a = await _line(owner_engine, tenant, account, date(2026, 6, 11), "-1000")
    out_b = await _line(owner_engine, tenant, account, date(2026, 6, 12), "-1000")
    incoming = await _line(owner_engine, tenant, account, date(2026, 6, 13), "1000")

    async def match(line: str, draw: str | None) -> httpx.Response:
        return await client.post(
            f"/escrow/statement-lines/{line}/match",
            headers=bearer(tenant, MANAGER),
            json={"draw_id": draw},
        )

    refused = await match(incoming, paid)
    assert (refused.status_code, refused.json()["code"]) == (422, "line_not_outgoing")
    refused = await match(out_a, draft)
    assert (refused.status_code, refused.json()["code"]) == (422, "draw_not_payable")
    assert (await match(out_a, paid)).status_code == 200
    refused = await match(out_b, paid)
    assert (refused.status_code, refused.json()["code"]) == (409, "draw_already_matched")
    assert (await match(out_a, paid)).status_code == 200  # the same again: nothing changes
    assert (await match(out_b, None)).status_code == 200  # clearing a line with no match

    async with owner_engine.connect() as conn:
        actions = (
            (
                await conn.execute(
                    text(
                        "select action from audit_events where tenant_id = :t "
                        "and action like 'escrow.statement_line%'"
                    ),
                    {"t": tenant},
                )
            )
            .scalars()
            .all()
        )
    assert list(actions) == ["escrow.statement_line_matched"]


async def _set(owner_engine: AsyncEngine, sql: str, **params: Any) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(text(sql), params)


async def test_release_is_dated_by_its_matched_bank_line(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    """Ruling R21: the bank posted the release on Jun 28, the draw was marked paid on Jul 2."""
    tenant = pmo_tenants[0]
    _, account, stages = await _setup(client, tenant, owner_engine, store)
    await _unit(owner_engine, tenant, account, "A-1", "100000000", "sold")
    await _payment(owner_engine, tenant, account, "A-1", date(2026, 6, 1), "1000000")
    await _line(owner_engine, tenant, account, date(2026, 6, 2), "1000000", "1000000")
    approved = datetime(2026, 6, 25, 9, 0, tzinfo=UTC)
    draw = await _paid_draw(owner_engine, tenant, account, stages[0]["id"], "400000", approved)
    await _set(
        owner_engine,
        "update escrow_draws set paid_at = :at where id = :d",
        at=datetime(2026, 7, 2, 9, 0, tzinfo=UTC),
        d=draw,
    )
    line = await _line(owner_engine, tenant, account, date(2026, 6, 28), "-400000", "600000")
    # not matched: the release counts from the click (Jul 2), after the bank figure
    assert "balance_mismatch" in await _warnings(tenant, account)
    await _set(
        owner_engine, "update escrow_statement_lines set draw_id = :d where id = :l", d=draw, l=line
    )
    assert "balance_mismatch" not in await _warnings(tenant, account)


async def test_pack_annex_released_is_paid_only_with_approved_apart(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    """Ruling R26: the annex agrees with the overview (paid only), approved-unpaid on its own."""
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client,
        owner_engine,
        store,
        tenant,
        [
            share_stage("Foundations", "10", "10"),
            share_stage("Structure", "20", "20"),
            share_stage("Envelope", "30", "30"),
        ],
    )
    account = await _account(owner_engine, project)
    yesterday = datetime.now(UTC) - timedelta(days=1)
    await _unit(owner_engine, tenant, account, "A-1", "20000000", "sold")
    await _payment(owner_engine, tenant, account, "A-1", yesterday.date(), "10000000")
    paid = await _paid_draw(owner_engine, tenant, account, stages[0]["id"], "300000", yesterday)
    await _set(
        owner_engine, "update escrow_draws set paid_at = :at where id = :d", at=yesterday, d=paid
    )
    await _paid_draw(
        owner_engine, tenant, account, stages[1]["id"], "200000", yesterday, status="approved"
    )
    third = await client.post(
        f"/projects/{project}/escrow/draws",
        headers=bearer(tenant, MANAGER),
        json={"stage_id": stages[2]["id"], "requested_amount": "1000"},
    )
    assert third.status_code == 201, third.text
    async with tenant_session(tenant) as session:
        _, data = await build_pack(session, store, uuid.UUID(third.json()["id"]))
    zf = zipfile.ZipFile(io.BytesIO(data))
    en, ar = (
        "\n".join(p.text for p in Document(io.BytesIO(zf.read(n))).paragraphs)
        for n in ("report-en.docx", "report-ar.docx")
    )
    assert "Released from the account (SAR): 300,000.00" in en
    assert "Approved, not yet paid (SAR): 200,000.00" in en
    assert "Expected balance (SAR): 9,700,000.00" in en
    assert "معتمد ولم يُصرف بعد (ريال): 200,000.00" in ar
