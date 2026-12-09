"""Forecast models: the pure formulas, and the earned value history they are fed."""

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

from app.db import tenant_session
from app.pmo.earned_value import EvResult, earned_value, earned_value_history
from app.pmo.forecast import (
    cost_forecasts,
    cpi_trend,
    earned_schedule,
    earned_schedule_checked,
    finish_range,
    slip_trend,
    slip_trend_checked,
)
from app.pmo.schedule import UpdateView
from tests.licensing.conftest import lic_tenants
from tests.pmo.conftest import seed_pmo_settings, seed_project
from tests.pmo.test_earned_value import (
    Act,
    seed_actuals,
    seed_budget,
    seed_element,
    seed_link,
    seed_update,
)

__all__ = ["lic_tenants"]

D = Decimal


def ev_result(
    *,
    bac: str | None = "1000",
    ev: str | None = "400",
    ac: str | None = "500",
    cpi: str | None = "0.80",
    spi: str | None = "0.90",
    pv: str | None = None,
    when: datetime | None = None,
) -> EvResult:
    def dec(value: str | None) -> Decimal | None:
        return None if value is None else D(value)

    return EvResult(
        shown=True,
        reason=None,
        data_date=when,
        pv=dec(pv),
        ev=dec(ev),
        ac=dec(ac),
        spi=dec(spi),
        cpi=dec(cpi),
        cpi_reason=None,
        elements_counted=1,
        elements_left_out=0,
        not_in_baseline=0,
        bac=dec(bac),
    )


def update(
    number: int, data_date: datetime, finish: datetime | None, change: int | None = None
) -> UpdateView:
    return UpdateView(
        id=uuid.uuid4(),
        number=number,
        data_date=data_date,
        finish_date=finish,
        finish_change_days=change,
        is_baseline=False,
        activity_count=10,
        critical_count=2,
        import_id=uuid.uuid4(),
    )


T0 = datetime(2026, 1, 1)


def slipping(count: int, per_update: int = 10) -> list[UpdateView]:
    return [
        update(
            n + 1,
            T0 + timedelta(days=30 * n),
            datetime(2026, 12, 1) + timedelta(days=per_update * n),
            None if n == 0 else per_update,
        )
        for n in range(count)
    ]


# --- cost ------------------------------------------------------------------------------------


def test_cost_forecasts_three_methods() -> None:
    forecast = cost_forecasts(ev_result())

    by_key = {m.key: m for m in forecast.methods}
    assert [m.key for m in forecast.methods] == ["cpi", "plan_rate", "cpi_spi"]
    assert by_key["cpi"].eac == D("1250.0000")
    assert by_key["plan_rate"].eac == D("1100.0000")
    assert by_key["cpi_spi"].eac == D("1333.3333")
    assert by_key["cpi"].etc == D("750.0000")
    assert by_key["cpi"].vac == D("-250.0000")
    assert all(m.tcpi == D("1.20") for m in forecast.methods)  # 600 / 500
    assert (forecast.low, forecast.high) == (D("1100.0000"), D("1333.3333"))
    assert forecast.reason is None


def test_cost_forecasts_reasons() -> None:
    no_cpi = cost_forecasts(ev_result(cpi=None))
    assert no_cpi.reason == "no_cpi"
    assert no_cpi.methods == []  # no CPI, no EAC by any method (the plan rate included)
    assert (no_cpi.low, no_cpi.high) == (None, None)

    zero = cost_forecasts(ev_result(cpi="0", ev="0"))
    assert (zero.reason, zero.methods) == ("zero_cpi", [])

    no_bac = cost_forecasts(ev_result(bac=None))
    assert (no_bac.reason, no_bac.methods) == ("no_bac", [])


def test_cost_forecasts_use_unrounded_ratios() -> None:
    # EV/AC = 0.8333.. (shown 0.83), EV/PV = 0.9524.. (shown 0.95): rounded ratios would move
    # the EAC by CPI from 1200 to 1204.8
    forecast = cost_forecasts(ev_result(ev="500", ac="600", pv="525", cpi="0.83", spi="0.95"))

    by_key = {m.key: m for m in forecast.methods}
    assert by_key["cpi"].eac == D("1200.0000")
    assert by_key["cpi_spi"].eac == D("1230.0000")  # 600 + 500 / (5/6 x 20/21); 1234.2 rounded


def test_tcpi_is_none_when_bac_equals_ac() -> None:
    forecast = cost_forecasts(ev_result(ac="1000"))

    assert forecast.methods and all(m.tcpi is None for m in forecast.methods)


def test_cpi_trend() -> None:
    def history(*cpis: float) -> list[EvResult]:
        return [ev_result(cpi=str(c)) for c in cpis]

    assert cpi_trend(history(0.95, 0.92, 0.88, 0.85)) == "worsening"
    assert cpi_trend(history(0.85, 0.88, 0.92, 0.95)) == "improving"
    assert cpi_trend(history(0.9, 0.9, 0.905)) == "stable"
    assert cpi_trend(history(0.9, 0.8)) is None


# --- schedule --------------------------------------------------------------------------------


def test_slip_trend() -> None:
    trend = slip_trend(slipping(5))

    assert trend is not None
    assert abs(trend.days_per_month - 10) <= 0.5
    assert trend.r2 > 0.99
    assert trend.updates_used == 5
    # latest finish 2027-01-10 (Dec 1 + 40 days), data date 2026-05-01: 254 days left
    assert trend.projected_finish > date(2027, 1, 10)
    assert slip_trend(slipping(2)) is None


def test_finish_range_deterministic() -> None:
    updates = slipping(5)

    first, second = finish_range(updates), finish_range(updates)

    assert first is not None and first == second
    latest = updates[-1].finish_date
    assert latest is not None
    assert first.p80 >= first.p50 >= latest.date()
    assert (first.slips_used, first.steps) == (4, 9)  # 254 days left / 30-day interval
    assert finish_range(updates[:3]) is None


def test_earned_schedule() -> None:
    # PV rises 10 a day from 0 to 1000 over 100 days; at day 50 EV is only 400
    history = [
        ev_result(pv=str(10 * day), ev=ev, when=T0 + timedelta(days=day))
        for day, ev in ((0, "0"), (25, "150"), (50, "400"))
    ]
    finish = T0 + timedelta(days=100)

    result = earned_schedule(history, finish, T0)

    assert result is not None
    assert result.es_days == 40
    assert result.at_days == 50
    assert result.spi_t == D("0.80")
    assert result.ieac_finish == (T0 + timedelta(days=125)).date()  # 100 / 0.8
    assert earned_schedule(history, None, T0) is None
    assert earned_schedule([ev_result(ev=None, pv="1", when=T0)], T0, T0) is None
    assert earned_schedule_checked(history, finish, None) == (None, "no_plan_start")


def test_earned_schedule_is_anchored_at_the_plan_start_not_the_first_update() -> None:
    # 24-month plan from month 0; the first update is at month 6 (PV 40%), the latest at month
    # 12 (PV 80%), EV 60% = the plan's value at month 9: SPI(t) 9/12, finish at 24 / 0.75
    day = 30
    plan = datetime(2026, 1, 1)
    history = [
        ev_result(pv="400", ev="300", when=plan + timedelta(days=6 * day)),
        ev_result(pv="800", ev="600", when=plan + timedelta(days=12 * day)),
    ]

    found, reason = earned_schedule_checked(history, plan + timedelta(days=24 * day), plan)

    assert reason is None and found is not None
    assert found.es_days == 9 * day
    assert found.at_days == 12 * day
    assert found.spi_t == D("0.75")
    assert found.ieac_finish == (plan + timedelta(days=32 * day)).date()


def test_earned_schedule_does_not_extrapolate_past_the_curve() -> None:
    history = [
        ev_result(pv="500", ev="400", when=T0 + timedelta(days=25)),
        ev_result(pv="800", ev="900", when=T0 + timedelta(days=50)),  # EV above the last PV
    ]

    result = earned_schedule_checked(history, T0 + timedelta(days=100), T0)

    assert result == (None, "ahead_of_plan_curve")


def test_slip_trend_projects_to_the_crossing_and_refuses_a_runaway() -> None:
    # 10 days of finish lost per 30 days (s = 1/3): the crossing is t_L + (F_L - t_L) / (2/3)
    trend = slip_trend(slipping(5))
    assert trend is not None
    latest = slipping(5)[-1]
    assert latest.finish_date is not None
    left = (latest.finish_date - latest.data_date).days
    expected = (latest.data_date + timedelta(days=left * 1.5)).date()
    assert abs((trend.projected_finish - expected).days) <= 1

    # losing a day every day (or more) never meets the clock
    runaway = [
        update(n + 1, T0 + timedelta(days=30 * n), datetime(2026, 12, 1) + timedelta(days=60 * n))
        for n in range(4)
    ]
    assert slip_trend_checked(runaway) == (None, "slip_exceeds_time")
    assert slip_trend(runaway) is None


def test_finish_range_caps_steps_and_ignores_same_day_updates() -> None:
    # a finish a decade out with a 30-day interval would be 120 steps
    far = [
        update(n + 1, T0 + timedelta(days=30 * n), datetime(2036, 1, 1), None if n == 0 else 5)
        for n in range(5)
    ]
    capped = finish_range(far)
    assert capped is not None
    assert (capped.steps, capped.steps_capped) == (52, True)
    assert finish_range(slipping(5)).steps_capped is False  # type: ignore[union-attr]

    # five updates on one day have no interval to scale by
    same_day = [update(n + 1, T0, datetime(2026, 12, 1) + timedelta(days=n), 1) for n in range(5)]
    assert finish_range(same_day) is None
    # a duplicate on the same day does not shrink the interval
    duplicated = slipping(5)
    duplicated.insert(2, update(9, duplicated[1].data_date, datetime(2026, 12, 12), 1))
    twin = finish_range(duplicated)
    assert twin is not None and twin.steps == 9


# --- history (DB) ----------------------------------------------------------------------------


async def test_earned_value_history_matches_latest(
    pmo_tenants: list[uuid.UUID],
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_pmo_settings(tenant, project)
    element = await seed_element(tenant, project, "E1")
    await seed_link(tenant, project, "A1", element)
    await seed_budget(tenant, project, [(element, "1000", "SAR")])
    await seed_actuals(
        tenant,
        project,
        [
            (element, "100", "SAR", date(2026, 1, 20), False),
            (element, "250", "SAR", date(2026, 2, 20), False),
        ],
    )
    await seed_update(tenant, project, datetime(2026, 1, 1), [Act("A1")], baseline=True)
    await seed_update(tenant, project, datetime(2026, 1, 31), [Act("A1", percent="20")])
    await seed_update(tenant, project, datetime(2026, 3, 1), [Act("A1", percent="50")])

    async with tenant_session(tenant) as session:
        history = await earned_value_history(session, project)
        latest = await earned_value(session, project)

    assert [u.number for u, _ in history] == [2, 3]  # the baseline update is left out
    assert history[-1][1] == latest
    first = history[0][1]
    assert first.data_date == datetime(2026, 1, 31)
    assert (first.ac, first.ev) == (D("100.0000"), D("200.0000"))  # only the January line
    assert latest.ac == D("350.0000")
