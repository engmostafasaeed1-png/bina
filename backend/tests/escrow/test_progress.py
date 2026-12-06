"""Expected progress (P6 or typed in) and certified progress, on real rows."""

import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import date, datetime
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.escrow.models import EscrowAccount
from app.escrow.progress import Expected, certified_progress, expected_progress, weighted_pct

pytestmark = pytest.mark.usefixtures("tenants")

D = Decimal

# (code, wbs code or None, percent complete or None, duration hours or None)
Act = tuple[str, str | None, str | None, str | None]


@pytest_asyncio.fixture
async def tenant(owner_engine: AsyncEngine) -> AsyncIterator[uuid.UUID]:
    tenant_id = uuid.uuid4()
    yield tenant_id
    async with owner_engine.begin() as conn:
        await conn.execute(text("delete from projects where tenant_id = :t"), {"t": tenant_id})


async def _project(owner: AsyncEngine, tenant: uuid.UUID) -> uuid.UUID:
    async with owner.begin() as conn:
        row = await conn.execute(
            text(
                "insert into projects (tenant_id, name, code, created_by, contract_role) "
                "values (:t, 'Tower', 'TWR', 'u', 'employer') returning id"
            ),
            {"t": tenant},
        )
        return uuid.UUID(str(row.scalar_one()))


async def _account(
    owner: AsyncEngine, tenant: uuid.UUID, project: uuid.UUID, scope: Sequence[str] = ()
) -> uuid.UUID:
    async with owner.begin() as conn:
        row = await conn.execute(
            text(
                "insert into escrow_accounts (tenant_id, project_id, regime, licence_number, "
                "bank_name, scope_wbs) values (:t, :p, 'sa_wafi', 'L-1', 'Bank', :s) returning id"
            ),
            {"t": tenant, "p": project, "s": list(scope)},
        )
        return uuid.UUID(str(row.scalar_one()))


async def _update(
    owner: AsyncEngine,
    tenant: uuid.UUID,
    project: uuid.UUID,
    data_date: datetime,
    # (code, parent, name) with source id = code, or (source id, parent source id, name, code);
    # the path code is the dotted path of codes, as the PMO loader builds it
    wbs: Sequence[tuple[str, str | None, str] | tuple[str, str | None, str, str]],
    activities: Sequence[Act],
    *,
    baseline: bool = False,
) -> uuid.UUID:
    update_id = uuid.uuid4()
    async with owner.begin() as conn:
        imp = (
            await conn.execute(
                text(
                    "insert into pmo_imports (tenant_id, project_id, source_kind, status, "
                    "created_by) values (:t, :p, 'p6_xer', 'done', 'u') returning id"
                ),
                {"t": tenant, "p": project},
            )
        ).scalar_one()
        await conn.execute(
            text(
                "insert into schedule_updates (id, tenant_id, project_id, import_id, "
                "p6_project_code, p6_project_name, data_date, is_baseline, critical_rule, "
                "critical_float_hours) values (:u, :t, :p, :i, 'TWR', 'Tower', :d, :b, "
                "'total_float', 0)"
            ),
            {"u": update_id, "t": tenant, "p": project, "i": imp, "d": data_date, "b": baseline},
        )
        rows = [(w[0], w[1], w[2], w[3] if len(w) == 4 else w[0]) for w in wbs]
        codes = {sid: (parent, code) for sid, parent, _, code in rows}

        def path(sid: str) -> str:
            parent, code = codes[sid]
            return code if parent is None else f"{path(parent)}.{code}"

        for sid, parent, name, code in rows:
            await conn.execute(
                text(
                    "insert into schedule_wbs (tenant_id, update_id, source_id, parent_source_id, "
                    "code, name, path_code) values (:t, :u, :s, :pa, :c, :n, :pc)"
                ),
                {
                    "t": tenant,
                    "u": update_id,
                    "s": sid,
                    "pa": parent,
                    "c": code,
                    "n": name,
                    "pc": path(sid),
                },
            )
        for n, (code, wbs_code, pct, hours) in enumerate(activities):
            await conn.execute(
                text(
                    "insert into schedule_activities (tenant_id, update_id, source_id, code, "
                    "name, wbs_source_id, status, is_critical, percent_complete, "
                    "original_duration_hours) values (:t, :u, :s, :c, :c, :w, 'not_started', "
                    "false, :pc, :h)"
                ),
                {
                    "t": tenant,
                    "u": update_id,
                    "s": f"S{n}",
                    "c": code,
                    "w": wbs_code,
                    "pc": None if pct is None else D(pct),
                    "h": None if hours is None else D(hours),
                },
            )
    return update_id


async def _account_row(tenant: uuid.UUID, account_id: uuid.UUID) -> EscrowAccount:
    async with tenant_session(tenant) as session:
        account = await session.get(EscrowAccount, account_id)
        assert account is not None
        session.expunge(account)
        return account


async def _expected(
    tenant: uuid.UUID, account_id: uuid.UUID, update_id: uuid.UUID | None = None
) -> Expected:
    account = await _account_row(tenant, account_id)
    async with tenant_session(tenant) as session:
        return await expected_progress(session, account, update_id)


WBS = [
    ("T", None, "Tower"),
    ("T1", "T", "Foundations"),
    ("T1.2", "T1", "Piles"),
    ("T2", "T", "Roof"),
]
DAY1 = datetime(2026, 3, 1)


def test_weighted_pct_empty_is_none() -> None:
    assert weighted_pct([]) is None


async def test_weighted_by_baseline_duration(owner_engine: AsyncEngine, tenant: uuid.UUID) -> None:
    project = await _project(owner_engine, tenant)
    account = await _account(owner_engine, tenant, project)
    await _update(
        owner_engine,
        tenant,
        project,
        DAY1,
        WBS,
        [("A", "T1", "50", "100"), ("B", "T1", "10", "300")],
        baseline=True,
    )

    got = await _expected(tenant, account)

    assert got.source == "schedule"
    assert got.total.expected_pct == D("20.00")
    assert got.total.activities == 2


async def test_baseline_weight_beats_latest_update_weight(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    project = await _project(owner_engine, tenant)
    account = await _account(owner_engine, tenant, project)
    await _update(
        owner_engine,
        tenant,
        project,
        DAY1,
        WBS,
        [("A", "T1", "0", "100"), ("B", "T1", "0", "300")],
        baseline=True,
    )
    # the later update changes the durations; the weights still come from the baseline
    await _update(
        owner_engine,
        tenant,
        project,
        datetime(2026, 4, 1),
        WBS,
        [("A", "T1", "50", "300"), ("B", "T1", "10", "100")],
    )

    got = await _expected(tenant, account)

    assert got.total.expected_pct == D("20.00")
    assert got.data_date == date(2026, 4, 1)


async def test_equal_weights_when_durations_zero(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    project = await _project(owner_engine, tenant)
    account = await _account(owner_engine, tenant, project)
    await _update(
        owner_engine,
        tenant,
        project,
        DAY1,
        WBS,
        [("A", "T1", "50", "0"), ("B", "T1", "10", None), ("C", "T1", None, "0")],
    )

    got = await _expected(tenant, account)

    assert got.total.expected_pct == D("20.00")  # (50 + 10 + 0) / 3, a missing percent is 0


async def test_scope_includes_child_wbs(owner_engine: AsyncEngine, tenant: uuid.UUID) -> None:
    project = await _project(owner_engine, tenant)
    account = await _account(owner_engine, tenant, project, scope=["T1"])
    update = await _update(
        owner_engine,
        tenant,
        project,
        DAY1,
        WBS,
        [("A", "T1.2", "40", "100"), ("B", "T2", "100", "100")],
    )

    got = await _expected(tenant, account)

    assert got.update_id == update
    assert got.total.expected_pct == D("40.00")
    assert got.total.activities == 1
    assert [(n.wbs_code, n.name, n.expected_pct, n.activities) for n in got.nodes] == [
        ("T1", "Foundations", D("40.00"), 1)
    ]
    assert got.missing_codes == []


async def test_empty_scope_is_whole_schedule_with_top_level_nodes(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    project = await _project(owner_engine, tenant)
    account = await _account(owner_engine, tenant, project)
    await _update(
        owner_engine,
        tenant,
        project,
        DAY1,
        [("T1", None, "Foundations"), ("T2", None, "Roof"), ("T1.2", "T1", "Piles")],
        [("A", "T1.2", "40", "100"), ("B", "T2", "100", "100"), ("C", None, "0", "100")],
    )

    got = await _expected(tenant, account)

    assert got.total.expected_pct == D("46.67")  # (40 + 100 + 0) / 3
    assert sorted((n.wbs_code, n.expected_pct) for n in got.nodes) == [
        ("T1", D("40.00")),
        ("T2", D("100.00")),
    ]


async def test_no_schedule_uses_manual_then_none(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    project = await _project(owner_engine, tenant)
    account = await _account(owner_engine, tenant, project, scope=["T1"])

    none = await _expected(tenant, account)

    assert none.source == "none"
    assert none.total.expected_pct is None
    assert none.update_id is None and none.data_date is None
    assert [n.expected_pct for n in none.nodes] == [None]

    async with owner_engine.begin() as conn:
        for as_of, code, pct in (
            ("2026-01-01", None, "10"),
            ("2026-02-01", None, "35"),
            ("2026-02-01", "T1", "50"),
        ):
            await conn.execute(
                text(
                    "insert into escrow_manual_progress (tenant_id, account_id, as_of, wbs_code, "
                    "expected_pct, created_by) values (:t, :a, :d, :w, :p, 'u')"
                ),
                {"t": tenant, "a": account, "d": date.fromisoformat(as_of), "w": code, "p": D(pct)},
            )

    manual = await _expected(tenant, account)

    assert manual.source == "manual"
    assert manual.total.expected_pct == D("35.00")
    assert manual.update_id is None and manual.data_date is None
    assert [(n.wbs_code, n.expected_pct) for n in manual.nodes] == [("T1", D("50.00"))]


async def test_missing_scope_code_reported(owner_engine: AsyncEngine, tenant: uuid.UUID) -> None:
    project = await _project(owner_engine, tenant)
    account = await _account(owner_engine, tenant, project, scope=["T9"])
    await _update(owner_engine, tenant, project, DAY1, WBS, [("A", "T1", "40", "100")])

    got = await _expected(tenant, account)

    assert got.source == "schedule"
    assert got.missing_codes == ["T9"]
    assert [(n.wbs_code, n.name, n.expected_pct, n.activities) for n in got.nodes] == [
        ("T9", "T9", None, 0)
    ]
    assert got.total.expected_pct is None


async def test_expected_for_given_update_id(owner_engine: AsyncEngine, tenant: uuid.UUID) -> None:
    project = await _project(owner_engine, tenant)
    account = await _account(owner_engine, tenant, project)
    older = await _update(owner_engine, tenant, project, DAY1, WBS, [("A", "T1", "20", "100")])
    newer = await _update(
        owner_engine, tenant, project, datetime(2026, 4, 1), WBS, [("A", "T1", "60", "100")]
    )

    latest = await _expected(tenant, account)
    frozen = await _expected(tenant, account, older)

    assert latest.update_id == newer and latest.total.expected_pct == D("60.00")
    assert frozen.update_id == older and frozen.total.expected_pct == D("20.00")
    assert frozen.data_date == date(2026, 3, 1)


async def test_certified_latest_by_issue_date_per_node(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    project = await _project(owner_engine, tenant)
    account = await _account(owner_engine, tenant, project)
    async with owner_engine.begin() as conn:
        for issued, code, pct in (
            ("2026-01-10", None, "10"),
            ("2026-03-10", None, "30"),
            ("2026-02-10", None, "20"),
            ("2026-02-01", "T1", "70"),
        ):
            await conn.execute(
                text(
                    "insert into escrow_certificates (tenant_id, account_id, issued_on, "
                    "issued_by, wbs_code, certified_pct, created_by) "
                    "values (:t, :a, :d, 'Eng', :w, :p, 'u')"
                ),
                {
                    "t": tenant,
                    "a": account,
                    "d": date.fromisoformat(issued),
                    "w": code,
                    "p": D(pct),
                },
            )

    async with tenant_session(tenant) as session:
        whole = await certified_progress(session, account, None)
        node = await certified_progress(session, account, "T1")
        other = await certified_progress(session, account, "T2")

    assert whole == (D("30.00"), date(2026, 3, 10))
    assert node == (D("70.00"), date(2026, 2, 1))
    assert other is None


async def test_scope_matches_path_code(owner_engine: AsyncEngine, tenant: uuid.UUID) -> None:
    project = await _project(owner_engine, tenant)
    account = await _account(owner_engine, tenant, project, scope=["T.T1"])
    await _update(
        owner_engine,
        tenant,
        project,
        DAY1,
        WBS,
        [("A", "T1.2", "40", "100"), ("B", "T2", "100", "100")],
    )

    got = await _expected(tenant, account)

    assert got.missing_codes == [] and got.ambiguous_codes == []
    assert [(n.wbs_code, n.name, n.expected_pct) for n in got.nodes] == [
        ("T.T1", "Foundations", D("40.00"))
    ]
    assert got.total.expected_pct == D("40.00")


AMBIGUOUS_WBS: list[tuple[str, str | None, str] | tuple[str, str | None, str, str]] = [
    ("T", None, "Tower"),
    ("T-A", "T", "Block A", "A"),
    ("T-B", "T", "Block B", "B"),
    ("T-A-1", "T-A", "Floor 1", "F1"),
    ("T-B-1", "T-B", "Floor 1", "F1"),
]


async def test_ambiguous_short_code_reported(owner_engine: AsyncEngine, tenant: uuid.UUID) -> None:
    project = await _project(owner_engine, tenant)
    account = await _account(owner_engine, tenant, project, scope=["F1", "T.B.F1"])
    await _update(
        owner_engine,
        tenant,
        project,
        DAY1,
        AMBIGUOUS_WBS,
        [("A", "T-A-1", "80", "100"), ("B", "T-B-1", "20", "100")],
    )

    got = await _expected(tenant, account)

    assert got.ambiguous_codes == ["F1"]
    assert got.missing_codes == []
    assert [(n.wbs_code, n.expected_pct, n.activities) for n in got.nodes] == [
        ("F1", None, 0),
        ("T.B.F1", D("20.00"), 1),
    ]
    assert got.total.expected_pct == D("20.00")  # the ambiguous entry is left out


async def test_unique_short_code_still_matches(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    project = await _project(owner_engine, tenant)
    account = await _account(owner_engine, tenant, project, scope=["T1"])
    await _update(owner_engine, tenant, project, DAY1, WBS, [("A", "T1.2", "40", "100")])

    got = await _expected(tenant, account)

    assert got.ambiguous_codes == [] and got.missing_codes == []
    assert [(n.wbs_code, n.expected_pct) for n in got.nodes] == [("T1", D("40.00"))]


async def test_foreign_update_id_rejected(owner_engine: AsyncEngine, tenant: uuid.UUID) -> None:
    project = await _project(owner_engine, tenant)
    other = await _project(owner_engine, tenant)
    account = await _account(owner_engine, tenant, project)
    foreign = await _update(owner_engine, tenant, other, DAY1, WBS, [("A", "T1", "40", "100")])

    with pytest.raises(ValueError):
        await _expected(tenant, account, foreign)
    with pytest.raises(ValueError):
        await _expected(tenant, account, uuid.uuid4())
