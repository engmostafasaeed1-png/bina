"""Earned value: the pure computation, the reasons it is not shown, and what it reads."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db import tenant_session
from app.licensing import state
from app.pmo.earned_value import EvActivity, EvElement, compute_ev, earned_value
from tests.licensing.conftest import accept, lic_tenants
from tests.pmo.conftest import bearer, seed_pmo_settings, seed_project

__all__ = ["lic_tenants"]

D = Decimal
DATA_DATE = datetime(2026, 3, 1)


def act(
    code: str,
    percent: str = "0",
    *,
    weight: str = "8",
    start: datetime | None = datetime(2026, 1, 1),
    finish: datetime | None = datetime(2026, 1, 11),
    complete: bool = False,
) -> EvActivity:
    return EvActivity(
        code=code,
        percent=D(percent),
        complete=complete,
        weight_hours=D(weight),
        bl_start=start,
        bl_finish=finish,
    )


def element(
    bac: str | None, activities: list[EvActivity], actual: str = "0", source: Any = "erp_budget"
) -> EvElement:
    return EvElement(
        cost_element_id=uuid.uuid4(),
        bac=None if bac is None else D(bac),
        bac_source=None if bac is None else source,
        actual_to_date=D(actual),
        activities=activities,
    )


# --- the pure computation --------------------------------------------------------------


def test_compute_ev_hand_checked_example() -> None:
    # A (BAC 1000, AC 400): A1 done (w 80, planned done by Feb 1); A2 25 % (w 120, planned
    #   Feb 15 -> Mar 17, so 14 of 30 days elapsed on Mar 1).
    #   EV = 1000 * (80 + 0.25 * 120) / 200 = 550;  PV = 1000 * (80 + 120 * 14/30) / 200 = 680.
    # B (BAC 500 cost-loaded, AC 300): B1 50 % (w 40, planned Feb 19 -> Mar 11: half elapsed).
    #   EV = 250;  PV = 250.
    # PV = 930, EV = 800, AC = 700, SPI = 800/930 = 0.86, CPI = 800/700 = 1.14.
    a = element(
        "1000",
        [
            act("A1", "60", weight="80", finish=datetime(2026, 2, 1), complete=True),
            act(
                "A2", "25", weight="120", start=datetime(2026, 2, 15), finish=datetime(2026, 3, 17)
            ),
        ],
        actual="400",
    )
    b = element(
        "500",
        [act("B1", "50", weight="40", start=datetime(2026, 2, 19), finish=datetime(2026, 3, 11))],
        actual="300",
        source="p6_cost_loading",
    )

    result = compute_ev(DATA_DATE, [a, b])

    assert result.shown is True
    assert result.reason is None
    assert result.data_date == DATA_DATE
    assert result.pv == D("930.0000")
    assert result.ev == D("800.0000")
    assert result.ac == D("700.0000")
    assert result.spi == D("0.86")
    assert result.cpi == D("1.14")
    assert result.cpi_reason is None
    assert (result.elements_counted, result.elements_left_out, result.not_in_baseline) == (2, 0, 0)
    assert (result.bac, result.bac_source) == (D("1500.0000"), "mixed")


def test_linear_planned_percent_boundaries() -> None:
    one = act("A1", start=datetime(2026, 1, 1), finish=datetime(2026, 1, 11))

    def pv_on(when: datetime, activity: EvActivity = one) -> Decimal | None:
        return compute_ev(when, [element("100", [activity])]).pv

    assert pv_on(datetime(2025, 12, 31)) == 0  # before the baseline start
    assert pv_on(datetime(2026, 1, 1)) == 0  # at the start
    assert pv_on(datetime(2026, 1, 6)) == D("50.0000")  # half way
    assert pv_on(datetime(2026, 1, 3, 12)) == D("25.0000")  # in hours, not whole days
    assert pv_on(datetime(2026, 1, 11)) == D("100.0000")  # at the finish
    assert pv_on(datetime(2026, 2, 1)) == D("100.0000")  # after it
    milestone = act("M1", start=datetime(2026, 1, 5), finish=datetime(2026, 1, 5))
    assert pv_on(datetime(2026, 1, 4), milestone) == 0
    assert pv_on(datetime(2026, 1, 5), milestone) == D("100.0000")
    # nothing planned yet: no SPI
    assert compute_ev(datetime(2025, 12, 1), [element("100", [one])]).spi is None


def test_zero_weights_use_equal_weights() -> None:
    done = act("A1", weight="0", complete=True)
    idle = act("A2", "0", weight="0")

    result = compute_ev(DATA_DATE, [element("100", [done, idle])])

    assert result.ev == D("50.0000")
    assert result.pv == D("100.0000")
    assert result.spi == D("0.50")


def test_not_in_baseline_counted() -> None:
    planned = act("A1", "50", weight="10")
    unplanned = act("A2", "100", weight="990", start=None, finish=None, complete=True)
    half_dated = act("A3", "100", weight="990", finish=None, complete=True)
    only_unplanned = element("400", [act("B1", start=None, finish=None)], actual="999")

    result = compute_ev(
        DATA_DATE, [element("100", [planned, unplanned, half_dated], actual="10"), only_unplanned]
    )

    assert result.ev == D("50.0000")  # A2 and A3 are left out of EV and PV alike
    assert result.pv == D("100.0000")
    assert result.ac == D("10.0000")  # the element with nothing in the baseline is left out
    assert result.not_in_baseline == 3
    assert (result.elements_counted, result.elements_left_out) == (1, 1)


def test_no_budget_and_no_actuals_from_the_pure_computation() -> None:
    none = compute_ev(DATA_DATE, [element(None, [act("A1")])])
    assert (none.shown, none.reason, none.elements_left_out) == (False, "no_budget", 1)
    assert none.pv is None and none.spi is None

    free = compute_ev(DATA_DATE, [element("100", [act("A1", "40")], actual="0")])
    assert free.shown is True
    assert (free.cpi, free.cpi_reason) == (None, "no_actuals")
    assert free.spi == D("0.40")


def test_no_counted_elements_is_not_shown() -> None:
    # a BAC and actuals, but no activity with baseline dates: nothing can be measured
    unplanned = element("400", [act("B1", start=None, finish=None)], actual="250")

    result = compute_ev(DATA_DATE, [unplanned, element(None, [act("C1")])])

    assert (result.shown, result.reason) == (False, "no_counted_elements")
    assert (result.pv, result.ev, result.ac, result.spi, result.cpi) == (None,) * 5
    assert result.cpi_reason is None  # actuals exist: "no actual cost" would be false
    assert (result.elements_counted, result.elements_left_out, result.not_in_baseline) == (0, 2, 1)
    assert (result.bac, result.bac_source) == (None, None)


# --- seeding (as the runtime role, under row-level security) ---------------------------


@dataclass
class Act:
    code: str
    status: str = "in_progress"
    percent: str | None = "0"
    weight: str | None = "8"
    target: tuple[datetime | None, datetime | None] = (None, None)
    early: tuple[datetime | None, datetime | None] = (datetime(2026, 1, 1), datetime(2026, 1, 11))
    costs: Sequence[str] = ()  # target_cost of its resource assignments


async def _insert(tenant: uuid.UUID, sql: str, **values: Any) -> Any:
    async with tenant_session(tenant) as session:
        result = await session.execute(text(sql), {"t": tenant, **values})
        return result.scalar_one() if " returning " in sql else None


async def seed_import(tenant: uuid.UUID, project: uuid.UUID, kind: str) -> uuid.UUID:
    found: uuid.UUID = await _insert(
        tenant,
        "insert into pmo_imports (tenant_id, project_id, source_kind, status, created_by) "
        "values (:t, :p, :k, 'done', 'u') returning id",
        p=project,
        k=kind,
    )
    return found


async def seed_update(
    tenant: uuid.UUID,
    project: uuid.UUID,
    data_date: datetime,
    activities: Sequence[Act],
    *,
    baseline: bool = False,
) -> uuid.UUID:
    import_id = await seed_import(tenant, project, "p6_xer")
    update_id = uuid.uuid4()
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "insert into schedule_updates (id, tenant_id, project_id, import_id, "
                "p6_project_code, p6_project_name, data_date, is_baseline, critical_rule, "
                "critical_float_hours) values (:u, :t, :p, :i, 'TWR', 'Tower', :d, :b, "
                "'total_float', 0)"
            ),
            {
                "u": update_id,
                "t": tenant,
                "p": project,
                "i": import_id,
                "d": data_date,
                "b": baseline,
            },
        )
        for n, a in enumerate(activities):
            await session.execute(
                text(
                    "insert into schedule_activities (tenant_id, update_id, source_id, code, "
                    "name, status, is_critical, percent_complete, original_duration_hours, "
                    "target_start, target_finish, early_start, early_finish) values (:t, :u, "
                    ":s, :c, :c, :st, false, :pc, :w, :ts, :tf, :es, :ef)"
                ),
                {
                    "t": tenant,
                    "u": update_id,
                    "s": f"S{n}",
                    "c": a.code,
                    "st": a.status,
                    "pc": None if a.percent is None else D(a.percent),
                    "w": None if a.weight is None else D(a.weight),
                    "ts": a.target[0],
                    "tf": a.target[1],
                    "es": a.early[0],
                    "ef": a.early[1],
                },
            )
            for cost in a.costs:
                await session.execute(
                    text(
                        "insert into schedule_assignments (tenant_id, update_id, "
                        "activity_source_id, target_cost) values (:t, :u, :s, :c)"
                    ),
                    {"t": tenant, "u": update_id, "s": f"S{n}", "c": D(cost)},
                )
    return update_id


async def seed_element(tenant: uuid.UUID, project: uuid.UUID, code: str) -> uuid.UUID:
    found: uuid.UUID = await _insert(
        tenant,
        "insert into cost_elements (tenant_id, project_id, erp_system, code) "
        "values (:t, :p, 'sap_s4hana', :c) returning id",
        p=project,
        c=code,
    )
    return found


async def seed_link(
    tenant: uuid.UUID,
    project: uuid.UUID,
    activity: str,
    element_id: uuid.UUID,
    status: str = "confirmed",
) -> None:
    await _insert(
        tenant,
        "insert into pmo_links (tenant_id, project_id, kind, activity_code, cost_element_id, "
        "status, basis, confidence, decided_by, decided_at, reject_reason) values (:t, :p, "
        "'activity_cost_element', :a, :e, :s, 'manual', 'high', "
        "case when :s = 'proposed' then null else 'u' end, "
        "case when :s = 'proposed' then null else now() end, "
        "case when :s = 'rejected' then 'no' end)",
        p=project,
        a=activity,
        e=element_id,
        s=status,
    )


Amount = tuple[uuid.UUID, str | None, str]  # element, amount_project, project currency


async def seed_budget(tenant: uuid.UUID, project: uuid.UUID, lines: Sequence[Amount]) -> None:
    import_id = await seed_import(tenant, project, "erp")
    snapshot: uuid.UUID = await _insert(
        tenant,
        "insert into cost_snapshots (tenant_id, project_id, import_id, erp_system, kind, as_of) "
        "values (:t, :p, :i, 'sap_s4hana', 'budget', '2026-01-31') returning id",
        p=project,
        i=import_id,
    )
    for element_id, amount, currency in lines:
        await _insert(
            tenant,
            "insert into cost_snapshot_lines (tenant_id, project_id, snapshot_id, "
            "cost_element_id, amount_project, project_currency) values (:t, :p, :s, :e, :a, :c)",
            p=project,
            s=snapshot,
            e=element_id,
            a=None if amount is None else D(amount),
            c=currency,
        )


async def seed_actuals(
    tenant: uuid.UUID,
    project: uuid.UUID,
    lines: Sequence[tuple[uuid.UUID, str | None, str, date, bool]],
) -> None:
    """Actual cost lines: (element, amount_project, currency, posting date, superseded)."""
    import_id = await seed_import(tenant, project, "erp")
    set_id: uuid.UUID = await _insert(
        tenant,
        "insert into cost_line_sets (tenant_id, project_id, import_id, erp_system, mode, kinds) "
        "values (:t, :p, :i, 'sap_s4hana', 'key', array['actual_cost']) returning id",
        p=project,
        i=import_id,
    )
    for n, (element_id, amount, currency, posted, superseded) in enumerate(lines):
        await _insert(
            tenant,
            "insert into cost_lines (tenant_id, project_id, set_id, erp_system, kind, "
            "erp_line_id, row_hash, cost_element_id, posting_date, amount_project, "
            "project_currency, flag, superseded_at) values (:t, :p, :s, 'sap_s4hana', "
            "'actual_cost', :l, 'h', :e, :d, :a, :c, :f, "
            "case when :x then now() end)",
            p=project,
            s=set_id,
            l=f"L{n}",
            e=element_id,
            d=posted,
            a=None if amount is None else D(amount),
            c=currency,
            f="no_project_amount" if amount is None else None,
            x=superseded,
        )


async def ev_body(
    client: httpx.AsyncClient, tenant: uuid.UUID, project: uuid.UUID, *roles: str
) -> Any:
    response = await client.get(
        f"/projects/{project}/pmo/earned-value",
        headers=bearer(tenant, *(roles or ("project_user",))),
    )
    assert response.status_code == 200, response.text
    return response.json()


# --- what earned value reads -----------------------------------------------------------


async def test_reasons_in_order(client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_pmo_settings(tenant, project)

    body = await ev_body(client, tenant, project)
    assert (body["shown"], body["reason"], body["data_date"]) == (False, "no_schedule", None)

    await seed_update(tenant, project, DATA_DATE, [Act("A1", percent="50")])
    body = await ev_body(client, tenant, project)
    assert (body["shown"], body["reason"]) == (False, "no_links")
    assert body["data_date"] == "2026-03-01T00:00:00"

    e1 = await seed_element(tenant, project, "P-1.01")
    await seed_link(tenant, project, "A1", e1, status="proposed")  # not confirmed: no link yet
    await seed_link(
        tenant, project, "A1", await seed_element(tenant, project, "P-1.02"), "rejected"
    )
    assert (await ev_body(client, tenant, project))["reason"] == "no_links"

    await _insert(
        tenant,
        "update pmo_links set status = 'confirmed', decided_by = 'u', decided_at = now() "
        "where cost_element_id = :e",
        e=e1,
    )
    assert (await ev_body(client, tenant, project))["reason"] == "no_baseline"

    await seed_update(
        tenant, project, datetime(2026, 1, 1), baseline=True, activities=[Act("A1", weight="80")]
    )
    body = await ev_body(client, tenant, project)
    assert (body["shown"], body["reason"], body["elements_left_out"]) == (False, "no_budget", 1)

    await seed_budget(tenant, project, [(e1, "1000", "SAR")])
    body = await ev_body(client, tenant, project)
    assert body["shown"] is True and body["reason"] is None
    # baseline Jan 1 -> Jan 11 is over by Mar 1; the latest update says 50 %
    assert (body["pv"], body["ev"], body["ac"]) == ("1000.0000", "500.0000", "0.0000")
    assert (body["spi"], body["cpi"], body["cpi_reason"]) == ("0.50", None, "no_actuals")
    assert (body["elements_counted"], body["elements_left_out"]) == (1, 0)

    viewer_elsewhere = await client.get(
        f"/projects/{project}/pmo/earned-value", headers=bearer(pmo_tenants[1], "viewer")
    )
    assert viewer_elsewhere.status_code == 404


async def test_baseline_dates_and_weights_come_from_the_baseline(
    pmo_tenants: list[uuid.UUID],
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_pmo_settings(tenant, project)
    e1 = await seed_element(tenant, project, "P-1.01")
    for code in ("A1", "A2", "A3"):
        await seed_link(tenant, project, code, e1)
    await seed_budget(tenant, project, [(e1, "1000", "SAR")])
    await seed_update(
        tenant,
        project,
        datetime(2026, 1, 1),
        baseline=True,
        activities=[
            # target dates win over early dates: planned Feb 19 -> Mar 11, half elapsed
            Act(
                "A1",
                weight="30",
                target=(datetime(2026, 2, 19), datetime(2026, 3, 11)),
                early=(datetime(2025, 1, 1), datetime(2025, 1, 2)),
            ),
            Act("A2", weight="10"),  # early dates only: Jan 1 -> Jan 11, done by Mar 1
            Act("A3", weight="60", early=(None, None)),  # not in the baseline
        ],
    )
    # the latest update moved the dates and weights: they must not count
    await seed_update(
        tenant,
        project,
        DATA_DATE,
        [
            Act("A1", percent="20", weight="999", target=(datetime(2027, 1, 1), None)),
            Act("A2", status="complete", percent="0", weight="1"),
            Act("A3", percent="100"),
        ],
    )

    async with tenant_session(tenant) as session:
        result = await earned_value(session, project)

    # weights 30 and 10: EV = 1000 * (0.2 * 30 + 1 * 10) / 40 = 400
    #                    PV = 1000 * (0.5 * 30 + 1 * 10) / 40 = 625
    assert (result.ev, result.pv) == (D("400.0000"), D("625.0000"))
    assert result.not_in_baseline == 1
    assert result.data_date == DATA_DATE


async def test_p6_cost_loading_used_when_no_erp_budget(pmo_tenants: list[uuid.UUID]) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_pmo_settings(tenant, project)
    erp, loaded, empty = [await seed_element(tenant, project, c) for c in ("E1", "E2", "E3")]
    await seed_link(tenant, project, "A1", erp)
    await seed_link(tenant, project, "A2", loaded)
    await seed_link(tenant, project, "A3", empty)
    await seed_budget(tenant, project, [(erp, "1000", "SAR")])
    done_by_now = (datetime(2026, 1, 1), datetime(2026, 1, 11))
    await seed_update(
        tenant,
        project,
        datetime(2026, 1, 1),
        baseline=True,
        activities=[Act(c, target=done_by_now, costs=("7777",)) for c in ("A1", "A2", "A3")],
    )
    await seed_update(
        tenant,
        project,
        DATA_DATE,
        [
            Act("A1", percent="10", costs=("9999",)),  # the ERP budget wins over P6
            Act("A2", percent="50", costs=("300", "200")),  # BAC 500 from the latest update
            Act("A3", percent="50", costs=("0",)),  # no cost loading: left out
        ],
    )

    async with tenant_session(tenant) as session:
        result = await earned_value(session, project)

    assert result.shown is True
    assert result.ev == D("350.0000")  # 1000 * 0.1 + 500 * 0.5
    assert result.pv == D("1500.0000")
    assert (result.elements_counted, result.elements_left_out) == (2, 1)


async def test_flagged_and_future_actuals_excluded(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_pmo_settings(tenant, project, currency="SAR")
    e1 = await seed_element(tenant, project, "P-1.01")
    unlinked = await seed_element(tenant, project, "P-9.99")
    await seed_link(tenant, project, "A1", e1)
    await seed_budget(tenant, project, [(e1, "1000", "SAR"), (e1, "5000", "USD")])
    await seed_actuals(
        tenant,
        project,
        [
            (e1, "100", "SAR", date(2026, 2, 1), False),  # counted
            (e1, "25", "SAR", date(2026, 3, 1), False),  # on the data date: counted
            (e1, None, "SAR", date(2026, 2, 1), False),  # no project amount: left out
            (e1, "70", "USD", date(2026, 2, 1), False),  # other currency: left out
            (e1, "500", "SAR", date(2026, 3, 2), False),  # after the data date
            (e1, "900", "SAR", date(2026, 2, 1), True),  # superseded
            (unlinked, "800", "SAR", date(2026, 2, 1), False),  # not linked
        ],
    )
    await seed_update(tenant, project, datetime(2026, 1, 1), baseline=True, activities=[Act("A1")])
    await seed_update(tenant, project, DATA_DATE, [Act("A1", percent="25")])

    body = await ev_body(client, tenant, project)

    assert body["ac"] == "125.0000"
    assert body["ev"] == "250.0000"  # BAC is 1000 SAR: the USD budget line is left out
    assert body["cpi"] == "2.00"
    assert body["lines_left_out"] == {
        "actual_cost.currency_mismatch": 1,
        "actual_cost.no_project_amount": 1,
        "budget.currency_mismatch": 1,
    }


async def test_shared_activity_cost_is_split_between_its_elements(
    pmo_tenants: list[uuid.UUID],
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_pmo_settings(tenant, project)
    e1, e2 = [await seed_element(tenant, project, c) for c in ("E1", "E2")]
    await seed_link(tenant, project, "A1", e1)
    await seed_link(tenant, project, "A1", e2)
    await seed_update(tenant, project, datetime(2026, 1, 1), baseline=True, activities=[Act("A1")])
    await seed_update(tenant, project, DATA_DATE, [Act("A1", percent="50", costs=("400", "200"))])

    async with tenant_session(tenant) as session:
        result = await earned_value(session, project)

    # the activity's 600 is counted once: 300 to each element, not 600 to each
    assert (result.bac, result.bac_source) == (D("600.0000"), "p6_cost_loading")
    assert (result.ev, result.pv) == (D("300.0000"), D("600.0000"))
    assert result.elements_counted == 2


async def test_shared_activity_cost_goes_only_to_elements_without_an_erp_budget(
    pmo_tenants: list[uuid.UUID],
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_pmo_settings(tenant, project)
    a, b = [await seed_element(tenant, project, c) for c in ("A", "B")]
    await seed_link(tenant, project, "A1", a)
    await seed_link(tenant, project, "A1", b)
    await seed_budget(tenant, project, [(a, "1000", "SAR")])
    await seed_update(tenant, project, datetime(2026, 1, 1), baseline=True, activities=[Act("A1")])
    await seed_update(tenant, project, DATA_DATE, [Act("A1", percent="50", costs=("600",))])

    async with tenant_session(tenant) as session:
        result = await earned_value(session, project)

    # A keeps its ERP budget 1000; B takes all of the activity's 600 (A takes none of it)
    assert (result.bac, result.bac_source) == (D("1600.0000"), "mixed")
    assert (result.ev, result.pv) == (D("800.0000"), D("1600.0000"))  # 500 + 300; 1000 + 600
    assert result.elements_counted == 2


async def test_activity_missing_from_latest_update_left_out(
    pmo_tenants: list[uuid.UUID],
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_pmo_settings(tenant, project)
    e1 = await seed_element(tenant, project, "E1")
    for code in ("A1", "A2", "GONE"):
        await seed_link(tenant, project, code, e1)
    await seed_budget(tenant, project, [(e1, "1000", "SAR")])
    await seed_update(
        tenant,
        project,
        datetime(2026, 1, 1),
        baseline=True,
        activities=[Act("A1", weight="10"), Act("A2", weight="10"), Act("GONE", weight="980")],
    )
    await seed_update(tenant, project, DATA_DATE, [Act("A1", percent="50"), Act("A2")])

    async with tenant_session(tenant) as session:
        result = await earned_value(session, project)

    # GONE is in neither PV nor EV (as 0 % it would have dragged SPI to 0.03)
    assert (result.ev, result.pv, result.spi) == (D("250.0000"), D("1000.0000"), D("0.25"))
    assert result.activities_left_out == 1
    assert result.not_in_baseline == 0


async def test_one_flagged_baseline_per_project(pmo_tenants: list[uuid.UUID]) -> None:
    """Earned value reads ``current_baseline``; a second flagged baseline cannot exist
    (unique index ``schedule_updates_one_baseline_key``, migration 0021)."""
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_update(tenant, project, datetime(2026, 1, 1), baseline=True, activities=[])
    with pytest.raises(IntegrityError):
        await seed_update(tenant, project, datetime(2026, 2, 1), baseline=True, activities=[])


@pytest.mark.real_licence
@pytest.mark.usefixtures("lic_tenants")
async def test_earned_value_guarded_by_pmo_module(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state, "now", lambda: datetime(2027, 3, 4, 9, tzinfo=UTC))
    one_year = {"starts_on": "2027-01-01", "ends_on": "2027-12-31"}
    notices_only, pmo_only = pmo_tenants
    await accept(notices_only, modules=["notices_claims"], **one_year)
    await accept(pmo_only, modules=["pmo"], **one_year)
    blocked, allowed = await seed_project(notices_only), await seed_project(pmo_only)

    denied = await client.get(
        f"/projects/{blocked}/pmo/earned-value", headers=bearer(notices_only, "viewer")
    )
    assert (denied.status_code, denied.json()["code"]) == (403, "module_not_licensed")
    assert (await ev_body(client, pmo_only, allowed))["reason"] == "no_schedule"


MONEY = ("ac", "cpi", "cpi_reason", "bac", "bac_source", "ev", "pv")


async def test_viewer_gets_earned_value_without_money(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    """Earned value stays open to every reader; a viewer gets SPI and the rest, no money."""
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_pmo_settings(tenant, project)
    await seed_update(tenant, project, DATA_DATE, [Act("A1", percent="50")])
    await seed_update(
        tenant, project, datetime(2026, 1, 1), baseline=True, activities=[Act("A1", weight="80")]
    )
    e1 = await seed_element(tenant, project, "P-1.01")
    await seed_link(tenant, project, "A1", e1)
    await seed_budget(tenant, project, [(e1, "1000", "SAR")])
    await seed_actuals(
        tenant,
        project,
        [(e1, "400", "SAR", date(2026, 2, 1), False), (e1, None, "SAR", date(2026, 2, 2), False)],
    )

    by_admin = await ev_body(client, tenant, project, "admin")
    assert by_admin["shown"] is True
    assert all(by_admin[name] is not None for name in MONEY if name != "cpi_reason")
    assert by_admin["lines_left_out"] != {}

    viewer = await ev_body(client, tenant, project, "viewer")
    for name in MONEY:
        assert viewer[name] is None, name
    assert viewer["lines_left_out"] == {}
    assert viewer["spi"] == by_admin["spi"] is not None
    kept = set(by_admin) - set(MONEY) - {"lines_left_out"}
    assert {k: viewer[k] for k in kept} == {k: by_admin[k] for k in kept}

    for roles in (("contracts_manager",), ("project_user",), ("viewer", "project_user")):
        assert await ev_body(client, tenant, project, *roles) == by_admin, roles
