"""The Overview API: the admin's portfolio strip and one project's dashboard.

The seeded test reads the demo company that the Task 5 seed makes from the Task 4 pack. The seed
drains every job in-process (about 6 s), so it runs once for this module (ruling F36): a
module-scoped fixture seeds in its own event loop and wipes the company afterwards.
"""

import asyncio
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.ai.gateway import SettingsBackends
from app.config import Settings, get_settings
from app.db import get_engine, tenant_session
from app.demo.seed import DemoUsers, demo_tenant_id, in_process_drain, seed
from app.demo.wipe import wipe_tenant
from app.directory import FakeDirectory
from app.documents.router import get_object_store
from app.documents.storage import ObjectStore
from app.licensing import state
from app.licensing.catalogue import ModuleKey
from app.mail import MemoryMailer
from app.main import create_app
from app.projects.models import Project
from app.worker.handlers import WorkerContext
from tests.conftest import _licensed_entitlements
from tests.documents.conftest import TEST_BUCKET, oidc_patched, store, tenants
from tests.jwt_helpers import make_token

__all__ = ["oidc_patched", "store", "tenants"]

pytestmark = pytest.mark.usefixtures("app_engine_reset")

KEY_FILE = Path(__file__).resolve().parents[1] / "fixtures" / "licence-dev-keys" / "dev-private.pem"
USERS = DemoUsers(admin="ov-admin-sub", planner="ov-planner-sub", viewer="ov-viewer-sub")
_DEMO_COLUMNS = ("demo_tenant_id", "demo_seed_day", "demo_seed", "platform_tenant_id", "updated_by")
NOT_LICENSED = {"unavailable": "not_licensed"}
NOT_PERMITTED = {"unavailable": "not_permitted"}
TABLE = "/overview/portfolio/table"

PMO_BLOCKS = (
    "finish_trend",
    "baseline_finish",
    "earned_value",
    "cost",
    "correspondence",
    "change_records",
    "data_health",
    "links",
)
NOTICES_BLOCKS = ("deadlines", "watching")


def _bearer(tenant: uuid.UUID, *roles: str, sub: str = "user-1") -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, list(roles), sub=sub)}"}


# --- the seeded demo company (once per module) -------------------------------------------


class _DemoDirectory(FakeDirectory):
    def __init__(self) -> None:
        super().__init__({})

    async def users(self, tenant_id: uuid.UUID) -> list[Any]:
        return USERS.directory_users()


def _seed_settings() -> Settings:
    return get_settings().model_copy(update={"dev_licence_key_file": str(KEY_FILE)})


async def _drop_runtime_engine() -> None:
    # asyncpg pools are loop-bound: the seed's loop ends with the fixture's asyncio.run.
    if get_engine.cache_info().currsize:
        await get_engine().dispose()
        get_engine.cache_clear()


async def _seed_demo() -> tuple[uuid.UUID, dict[str, Any]]:
    owner = create_async_engine(get_settings().database_owner_url)
    store = ObjectStore.from_settings(bucket=TEST_BUCKET)
    cols = ", ".join(_DEMO_COLUMNS)
    try:
        await store.ensure_bucket()
        async with owner.begin() as conn:
            before = dict(
                (await conn.execute(text(f"select {cols} from platform_settings where id = 1")))
                .mappings()
                .one()
            )
            await conn.execute(
                text("update platform_settings set demo_tenant_id = null where id = 1")
            )
        directory = _DemoDirectory()
        ctx = WorkerContext(
            store=store, backends=SettingsBackends(), directory=directory, mailer=MemoryMailer()
        )
        report = await seed(
            owner,
            store,
            directory,
            USERS,
            drain=lambda tenant_id: in_process_drain(owner, ctx, tenant_id),
            settings=_seed_settings(),
        )
        return report.tenant_id, before
    finally:
        await _drop_runtime_engine()
        await store.aclose()
        await owner.dispose()


async def _unseed_demo(made: uuid.UUID | None, before: dict[str, Any]) -> None:
    owner = create_async_engine(get_settings().database_owner_url)
    store = ObjectStore.from_settings(bucket=TEST_BUCKET)
    try:
        if made is not None and made != before["demo_tenant_id"]:
            await wipe_tenant(owner, store, made, force=True)
            async with owner.begin() as conn:
                await conn.execute(text("delete from tenants where id = :t"), {"t": made})
        sets = ", ".join(f"{c} = :{c}" for c in before)
        async with owner.begin() as conn:
            await conn.execute(text(f"update platform_settings set {sets} where id = 1"), before)
    finally:
        await _drop_runtime_engine()
        await store.aclose()
        await owner.dispose()


@pytest.fixture(scope="module")
def demo_company() -> Iterator[uuid.UUID]:
    """The demo company seeded once for this module (its own event loop), wiped afterwards."""
    tenant_id, before = asyncio.run(_seed_demo())
    try:
        yield tenant_id
    finally:

        async def made() -> uuid.UUID | None:
            owner = create_async_engine(get_settings().database_owner_url)
            try:
                return await demo_tenant_id(owner)
            finally:
                await owner.dispose()

        asyncio.run(_unseed_demo(asyncio.run(made()), before))


# --- hand-made tenants -------------------------------------------------------------------


@pytest_asyncio.fixture
async def own_tenants(
    tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> AsyncIterator[list[uuid.UUID]]:
    """Two fresh tenants; their projects (and the PMO rows cascading from them) go afterwards."""
    yield tenants
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("delete from projects where tenant_id = any(:ids)"), {"ids": tenants}
        )


async def _project(tenant_id: uuid.UUID, name: str = "Tower") -> uuid.UUID:
    project_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        session.add(
            Project(id=project_id, tenant_id=tenant_id, name=name, code=name[:3], created_by="u")
        )
    return project_id


@pytest_asyncio.fixture
async def client(store: ObjectStore, oidc_patched: None) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_object_store] = lambda: store
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def _only(*modules: ModuleKey) -> Any:
    async def load(session: object, tenant_id: uuid.UUID) -> state.Entitlements:
        every = await _licensed_entitlements(session, tenant_id)
        chosen = frozenset(modules)
        return replace(every, licensed=chosen, ever_licensed=chosen)

    return load


# --- the tests ---------------------------------------------------------------------------


async def test_overview_refused_without_a_company_role(
    client: httpx.AsyncClient, own_tenants: list[uuid.UUID]
) -> None:
    tenant = own_tenants[0]
    project_id = await _project(tenant)
    refused = await client.get(TABLE, headers=_bearer(tenant))
    assert refused.status_code == 403
    assert refused.json()["code"] == "forbidden"
    refused = await client.get(f"/projects/{project_id}/overview", headers=_bearer(tenant))
    assert refused.status_code == 403
    assert refused.json()["code"] == "forbidden"


async def test_portfolio_readable_by_each_reader(
    client: httpx.AsyncClient, own_tenants: list[uuid.UUID]
) -> None:
    tenant = own_tenants[0]
    await _project(tenant)
    for role in ("contracts_manager", "project_user", "viewer"):
        response = await client.get(TABLE, headers=_bearer(tenant, role))
        assert response.status_code == 200, role
        assert len(response.json()) == 1


async def test_project_overview_readable_by_viewer(
    client: httpx.AsyncClient, own_tenants: list[uuid.UUID]
) -> None:
    tenant = own_tenants[0]
    project_id = await _project(tenant)
    response = await client.get(
        f"/projects/{project_id}/overview", headers=_bearer(tenant, "viewer")
    )
    assert response.status_code == 200


async def test_new_project_blocks(client: httpx.AsyncClient, own_tenants: list[uuid.UUID]) -> None:
    tenant = own_tenants[0]
    project_id = await _project(tenant)
    project = await client.get(f"/projects/{project_id}/overview", headers=_bearer(tenant, "admin"))
    assert project.status_code == 200
    body = project.json()
    assert body["finish_trend"] == [] and body["baseline_finish"] is None
    assert body["earned_value"]["shown"] is False
    assert body["earned_value"]["reason"] == "no_schedule"
    assert body["deadlines"] == {"overdue": 0, "d7": 0, "d14": 0, "d30": 0}
    assert body["watching"] == {"running": 0, "received": 0, "late": 0}
    assert body["correspondence"] == {"awaiting_reply": 0, "overdue": 0}
    assert body["change_records"] == {"by_status": [], "approved": 0, "value": []}
    assert body["data_health"] == []
    assert body["links"] == {"proposed": 0, "confirmed": 0}


async def _all_pages(client: httpx.AsyncClient, url: str, headers: dict[str, str]) -> list[Any]:
    items: list[Any] = []
    while True:
        sep = "&" if "?" in url else "?"
        page = await client.get(f"{url}{sep}limit=200&offset={len(items)}", headers=headers)
        assert page.status_code == 200, page.text
        data = page.json()
        items.extend(data["items"])
        if len(items) >= data["total"]:
            return items


async def _project_ids(owner: AsyncEngine, tenant_id: uuid.UUID) -> dict[str, uuid.UUID]:
    async with owner.connect() as conn:
        rows = await conn.execute(
            text("select contract_role, id from projects where tenant_id = :t"), {"t": tenant_id}
        )
        return {role: pid for role, pid in rows}


async def test_project_overview_blocks_from_seeded_data(
    demo_company: uuid.UUID, client: httpx.AsyncClient, owner_engine: AsyncEngine
) -> None:
    """Every block equals what the screen behind it shows, read from that screen's own API."""
    tenant = demo_company
    admin = _bearer(tenant, "admin", sub=USERS.admin)
    projects = await _project_ids(owner_engine, tenant)
    contractor, developer = projects["contractor"], projects["employer"]

    response = await client.get(f"/projects/{contractor}/overview", headers=admin)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["project_id"] == str(contractor)
    assert body["contract_role"] == "contractor"

    # 1. Finish trend: the Schedule screen's trend.
    trend = (await client.get(f"/projects/{contractor}/pmo/schedule/trend", headers=admin)).json()
    assert len(trend) == 6
    assert body["finish_trend"] == [
        {"data_date": t["data_date"], "finish": t["finish_date"]} for t in trend
    ]
    assert body["baseline_finish"] == trend[0]["baseline_finish_date"] is not None

    # 2. Earned value: the Cost screen's earned value, unchanged.
    ev = (await client.get(f"/projects/{contractor}/pmo/earned-value", headers=admin)).json()
    assert ev["shown"] is True
    assert body["earned_value"] == ev

    # 3. Cost: the Cost screen's totals row, currency and left-out counts.
    cost = (await client.get(f"/projects/{contractor}/pmo/cost/elements", headers=admin)).json()
    assert body["cost"] == {
        "currency": cost["currency"],
        "totals": cost["totals"],
        "left_out": cost["left_out"],
        "as_of": cost["as_of"],
    }
    assert any(cost["as_of"].values())
    assert float(cost["totals"]["budget"]) > 0

    # 4 and 5. Deadlines and watching: the Deadlines list, kept to this project's contracts.
    # (The seed's notices of theirs came in the last 28 days, so the list shows all of them;
    # test_late_notice_received_long_ago_still_counts covers an older one.)
    deadlines = (await client.get("/deadlines", headers=admin)).json()

    async def of_project(project_id: uuid.UUID) -> list[dict[str, Any]]:
        contracts = (await client.get(f"/projects/{project_id}/contracts", headers=admin)).json()
        ids = {c["id"] for c in contracts}
        return [d for d in deadlines if d["contract_id"] in ids]

    def counts(rows: list[dict[str, Any]]) -> tuple[dict[str, int], dict[str, int]]:
        ours = [r for r in rows if r["owed_by"] == "us" and r["status"] == "running"]
        theirs = [r for r in rows if r["owed_by"] == "other_side"]
        return (
            {
                "overdue": sum(r["days_left"] < 0 for r in ours),
                "d7": sum(0 <= r["days_left"] <= 7 for r in ours),
                "d14": sum(0 <= r["days_left"] <= 14 for r in ours),
                "d30": sum(0 <= r["days_left"] <= 30 for r in ours),
            },
            {
                "running": sum(r["status"] == "running" for r in theirs),
                "received": sum(r["status"] == "received" for r in theirs),
                "late": sum(
                    r["status"] == "received" and (r["late_by_days"] or 0) > 0 for r in theirs
                ),
            },
        )

    ours, theirs = counts(await of_project(contractor))
    assert body["deadlines"] == ours
    assert body["watching"] == theirs
    assert sum(ours.values()) > 0

    # 6. Correspondence: incoming mail the Mail screen shows with a reply-by date and no reply.
    mail = await _all_pages(
        client, f"/projects/{contractor}/pmo/mail?direction=incoming", headers=admin
    )
    waiting = [m for m in mail if m["response_required_by"] and not m["has_reply"]]
    assert body["correspondence"] == {
        "awaiting_reply": len(waiting),
        "overdue": sum(m["response_required_by"] < body["as_of"] for m in waiting),
    }
    assert body["correspondence"]["awaiting_reply"] > 0

    # 7. Change records: the Change records screen's statuses and approved amounts.
    records = await _all_pages(client, f"/projects/{contractor}/pmo/change-records", headers=admin)
    per_status = Counter(r["status_raw"] for r in records)
    assert {s["status"]: s["count"] for s in body["change_records"]["by_status"]} == per_status
    assert [s["count"] for s in body["change_records"]["by_status"]] == sorted(
        per_status.values(), reverse=True
    )
    for item in body["change_records"]["by_status"]:  # each count is the screen's filter total
        page = await client.get(
            f"/projects/{contractor}/pmo/change-records",
            params={"status": item["status"], "limit": 1},
            headers=admin,
        )
        assert page.json()["total"] == item["count"], item
    approved = [r for r in records if (r["status_raw"] or "").lower() == "approved"]
    value: dict[str | None, float] = {}
    for r in approved:
        if r["approved_amount"] is not None:
            value[r["currency"]] = value.get(r["currency"], 0.0) + float(r["approved_amount"])
    assert body["change_records"]["approved"] == len(approved) > 0
    assert {
        v["currency"]: float(v["amount"]) for v in body["change_records"]["value"]
    } == pytest.approx(value)

    # 8. Data health and links: the Imports screen's last import per source, and the Links list.
    imports = (await client.get(f"/projects/{contractor}/pmo/imports", headers=admin)).json()
    latest: dict[str, dict[str, Any]] = {}
    for item in imports:  # newest first
        if item["status"] == "done":
            latest.setdefault(item["source_kind"], item)
    assert body["data_health"] == [
        {
            "source": source,
            "last_import_at": item["finished_at"],
            "skipped": item["counts"]["skipped"],
        }
        for source, item in sorted(latest.items())
    ]
    links = {}
    for status_name in ("proposed", "confirmed"):
        page = await client.get(
            f"/projects/{contractor}/pmo/links?status={status_name}&limit=1", headers=admin
        )
        links[status_name] = page.json()["total"]
    assert body["links"] == links
    assert links["confirmed"] > 0

    # The developer's project watches the Contractor's late Notice of Claim.
    dev = (await client.get(f"/projects/{developer}/overview", headers=admin)).json()
    dev_ours, dev_theirs = counts(await of_project(developer))
    # The developer story's in-time claim (NBC-0127) was received 31 days ago, so it has left
    # the Deadlines list (its last 28 days) but still counts here (ruling T7-R1). Every notice of
    # theirs received on this project opened a claim, so the claims list gives the full counts.
    claims = (await client.get(f"/projects/{developer}/claims", headers=admin)).json()
    dev_theirs["received"] = len(claims)
    dev_theirs["late"] = sum((c["late_by_days"] or 0) > 0 for c in claims)
    assert dev["deadlines"] == dev_ours
    assert dev["watching"] == dev_theirs
    assert dev_theirs["late"] >= 1

    # The portfolio table: one row per project, its figures the same as the dashboards'.
    rows = {r["project_id"]: r for r in (await client.get(TABLE, headers=admin)).json()}
    assert set(rows) == {str(contractor), str(developer)}
    row = rows[str(contractor)]
    assert row["contract_role"] == "contractor"
    assert (row["spi"], row["cpi"]) == (ev["spi"], ev["cpi"])
    assert row["theirs_received"] == theirs["received"]
    assert rows[str(developer)]["contract_role"] == "employer"
    assert rows[str(developer)]["theirs_received"] == dev_theirs["received"]


async def test_viewer_gets_no_cost(
    demo_company: uuid.UUID, client: httpx.AsyncClient, owner_engine: AsyncEngine
) -> None:
    tenant = demo_company
    contractor = (await _project_ids(owner_engine, tenant))["contractor"]
    admin = _bearer(tenant, "admin", sub=USERS.admin)
    viewer = _bearer(tenant, "viewer", sub=USERS.viewer)

    by_admin = (await client.get(f"/projects/{contractor}/overview", headers=admin)).json()
    assert by_admin["cost"] != NOT_PERMITTED
    assert by_admin["earned_value"]["cpi"] is not None
    assert by_admin["earned_value"]["ac"] is not None

    response = await client.get(f"/projects/{contractor}/overview", headers=viewer)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["cost"] == NOT_PERMITTED
    ev = body["earned_value"]
    for hidden in ("cpi", "ac", "cpi_reason", "bac", "bac_source", "ev", "pv"):
        assert ev[hidden] is None, hidden
    assert ev["lines_left_out"] == {}
    for kept in ("shown", "reason", "data_date"):
        assert ev[kept] == by_admin["earned_value"][kept], kept
    assert ev["spi"] == by_admin["earned_value"]["spi"] is not None

    rows = {r["project_id"]: r for r in (await client.get(TABLE, headers=viewer)).json()}
    assert rows[str(contractor)]["cpi"] == NOT_PERMITTED
    admin_rows = {r["project_id"]: r for r in (await client.get(TABLE, headers=admin)).json()}
    assert rows[str(contractor)]["spi"] == admin_rows[str(contractor)]["spi"]


async def test_project_user_gets_cost(
    demo_company: uuid.UUID, client: httpx.AsyncClient, owner_engine: AsyncEngine
) -> None:
    tenant = demo_company
    contractor = (await _project_ids(owner_engine, tenant))["contractor"]
    admin = _bearer(tenant, "admin", sub=USERS.admin)
    user = _bearer(tenant, "project_user", sub=USERS.planner)

    url = f"/projects/{contractor}/overview"
    by_admin = (await client.get(url, headers=admin)).json()
    by_user = (await client.get(url, headers=user)).json()
    assert by_user["cost"] == by_admin["cost"] != NOT_PERMITTED
    assert by_user["earned_value"] == by_admin["earned_value"]
    admin_rows = {r["project_id"]: r for r in (await client.get(TABLE, headers=admin)).json()}
    user_rows = {r["project_id"]: r for r in (await client.get(TABLE, headers=user)).json()}
    assert user_rows[str(contractor)]["cpi"] == admin_rows[str(contractor)]["cpi"]


async def test_unlicensed_module_block_marked(
    client: httpx.AsyncClient, own_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = own_tenants[0]
    project_id = await _project(tenant)
    admin = _bearer(tenant, "admin")

    monkeypatch.setattr(state, "load_entitlements", _only("notices_claims"))
    body = (await client.get(f"/projects/{project_id}/overview", headers=admin)).json()
    for block in PMO_BLOCKS:
        assert body[block] == NOT_LICENSED, block
    assert body["deadlines"] == {"overdue": 0, "d7": 0, "d14": 0, "d30": 0}
    (row,) = (await client.get(TABLE, headers=admin)).json()
    for field in ("spi", "cpi", "days_late", "has_schedule"):
        assert row[field] == NOT_LICENSED, field
    assert row["theirs_received"] == 0

    monkeypatch.setattr(state, "load_entitlements", _only("pmo"))
    body = (await client.get(f"/projects/{project_id}/overview", headers=admin)).json()
    for block in NOTICES_BLOCKS:
        assert body[block] == NOT_LICENSED, block
    assert body["links"] == {"proposed": 0, "confirmed": 0}
    (row,) = (await client.get(TABLE, headers=admin)).json()
    assert row["theirs_received"] == NOT_LICENSED
    assert row["spi"] is None and row["has_schedule"] is False

    monkeypatch.setattr(state, "load_entitlements", _only("tender_analysis"))
    for url in (TABLE, f"/projects/{project_id}/overview"):
        refused = await client.get(url, headers=admin)
        assert refused.status_code == 403, url
        assert refused.json()["code"] == "module_not_licensed"


async def test_tenant_isolation(client: httpx.AsyncClient, own_tenants: list[uuid.UUID]) -> None:
    first, second = own_tenants
    theirs = await _project(first, "Theirs")
    mine = await _project(second, "Mine")

    rows = (await client.get(TABLE, headers=_bearer(second, "admin"))).json()
    assert [r["project_id"] for r in rows] == [str(mine)]
    other = await client.get(f"/projects/{theirs}/overview", headers=_bearer(second, "admin"))
    assert other.status_code == 404
    assert other.json()["code"] == "project_not_found"


async def test_late_notice_received_long_ago_still_counts(
    demo_company: uuid.UUID, client: httpx.AsyncClient, owner_engine: AsyncEngine
) -> None:
    """A late notice of theirs received 40 days ago has left the Deadlines list (its last 28
    days) but still counts on the dashboard and the portfolio table (ruling T7-R1)."""
    tenant = demo_company
    admin = _bearer(tenant, "admin", sub=USERS.admin)
    developer = (await _project_ids(owner_engine, tenant))["employer"]
    before = (await client.get(f"/projects/{developer}/overview", headers=admin)).json()
    assert before["watching"]["late"] >= 1
    shift = {"t": tenant}
    moved = (
        "update clocks set start_date = start_date - 40, due_date = due_date - 40, "
        "received_on = received_on - 40 where tenant_id = :t and status = 'received' "
        "and received_on > due_date returning id"
    )
    async with owner_engine.begin() as conn:
        ids = list((await conn.execute(text(moved), shift)).scalars())
    assert ids
    try:
        listed = {d["id"] for d in (await client.get("/deadlines", headers=admin)).json()}
        assert not listed & {str(i) for i in ids}
        after = (await client.get(f"/projects/{developer}/overview", headers=admin)).json()
        assert after["watching"] == before["watching"]
        table = (await client.get(TABLE, headers=admin)).json()
        (row,) = [r for r in table if r["project_id"] == str(developer)]
        assert row["theirs_received"] == before["watching"]["received"]
        # The Deadlines list filtered by the project shows them all, so the counts match
        # (ruling T8-R1).
        filtered = await client.get(f"/deadlines?project_id={developer}", headers=admin)
        assert filtered.status_code == 200, filtered.text
        rows = filtered.json()
        assert {r["project_id"] for r in rows} == {str(developer)}
        theirs = [r for r in rows if r["owed_by"] == "other_side"]
        assert sum(r["status"] == "received" for r in theirs) == after["watching"]["received"]
        assert sum(r["status"] == "running" for r in theirs) == after["watching"]["running"]
        assert (
            sum(r["status"] == "received" and (r["late_by_days"] or 0) > 0 for r in theirs)
            == after["watching"]["late"]
        )
    finally:
        async with owner_engine.begin() as conn:
            await conn.execute(
                text(
                    "update clocks set start_date = start_date + 40, due_date = due_date + 40, "
                    "received_on = received_on + 40 where id = any(:ids)"
                ),
                {"ids": ids},
            )


async def test_change_records_by_status_and_approved(
    client: httpx.AsyncClient, own_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = own_tenants[0]
    project_id = await _project(tenant)
    records = [
        ("Approved with Comments", "100", "SAR"),
        ("Closed - Approved", "50", "SAR"),
        ("APPROVED", "25", "USD"),
        ("Terminated", "999", "SAR"),
        ("Not Approved", "7", "SAR"),
        ("Pending", None, None),
        ("Pending", None, None),
    ]
    async with owner_engine.begin() as conn:
        import_id = (
            await conn.execute(
                text(
                    "insert into pmo_imports (tenant_id, project_id, source_kind, status, "
                    "created_by) values (:t, :p, 'unifier', 'done', 'u') returning id"
                ),
                {"t": tenant, "p": project_id},
            )
        ).scalar_one()
        for n, (status, amount, currency) in enumerate(records):
            await conn.execute(
                text(
                    "insert into unifier_records (tenant_id, project_id, bp_type, category, "
                    "record_number, status_raw, approved_amount, currency, first_import_id, "
                    "last_import_id) values (:t, :p, 'Change Order', 'change_order', :n, :s, "
                    "cast(:a as numeric), :c, :i, :i)"
                ),
                {
                    "t": tenant,
                    "p": project_id,
                    "n": f"CO-{n}",
                    "s": status,
                    "a": amount,
                    "c": currency,
                    "i": import_id,
                },
            )

    body = (
        await client.get(f"/projects/{project_id}/overview", headers=_bearer(tenant, "admin"))
    ).json()
    change = body["change_records"]
    assert "open" not in change
    assert change["by_status"] == [
        {"status": "Pending", "count": 2},
        *(
            {"status": s, "count": 1}
            for s in sorted(
                ["Approved with Comments", "Closed - Approved", "APPROVED", "Terminated",
                 "Not Approved"]
            )
        ),
    ]  # fmt: skip
    assert change["approved"] == 3
    assert {v["currency"]: float(v["amount"]) for v in change["value"]} == {
        "SAR": 150.0,
        "USD": 25.0,
    }


async def _escrow_project(
    client: httpx.AsyncClient,
    owner: AsyncEngine,
    tenant: uuid.UUID,
    name: str,
    role: str,
    account: bool = True,
) -> uuid.UUID:
    project = await _project(tenant, name)
    async with owner.begin() as conn:
        await conn.execute(
            text("update projects set contract_role = :r where id = :p"), {"r": role, "p": project}
        )
    if account:
        manager = _bearer(tenant, "contracts_manager")
        made = await client.put(
            f"/projects/{project}/escrow",
            headers=manager,
            json={"licence_number": "WAFI-1", "bank_name": "Bank", "account_last4": "4321"},
        )
        assert made.status_code == 200, made.text
        stage = {
            "name": "Foundations",
            "threshold_pct": "10",
            "release_kind": "cumulative_share",
            "release_share_pct": "10",
        }
        staged = await client.put(
            f"/projects/{project}/escrow/stages", headers=manager, json=[stage]
        )
        assert staged.status_code == 200, staged.text
        cert = await client.post(
            f"/projects/{project}/escrow/certificates",
            headers=manager,
            json={"issued_on": "2026-06-01", "issued_by": "Engineer", "certified_pct": "50"},
        )
        assert cert.status_code == 201, cert.text
    return project


async def test_portfolio_escrow_column(
    client: httpx.AsyncClient,
    own_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only an employer project with an escrow account has the column: its open draw status and
    its worst warning (alert before warn before info); every other row has none."""
    tenant = own_tenants[0]
    ready = await _escrow_project(client, owner_engine, tenant, "Ready", "employer")
    waiting = await _escrow_project(client, owner_engine, tenant, "Waiting", "employer")
    await _escrow_project(client, owner_engine, tenant, "Bare", "employer", account=False)
    await _escrow_project(client, owner_engine, tenant, "Builder", "contractor", account=False)
    manager = _bearer(tenant, "contracts_manager")

    stage = (await client.get(f"/projects/{waiting}/escrow", headers=manager)).json()["stages"][0]
    draw = await client.post(
        f"/projects/{waiting}/escrow/draws",
        headers=manager,
        json={"stage_id": stage["id"], "requested_amount": "1000"},
    )
    assert draw.status_code == 201, draw.text
    moved = await client.patch(
        f"/escrow/draws/{draw.json()['id']}", headers=manager, json={"status": "submitted"}
    )
    assert moved.status_code == 200, moved.text

    rows = {r["name"]: r for r in (await client.get(TABLE, headers=manager)).json()}

    # a stage that can be drawn: a warning, no draw yet
    assert rows["Ready"]["project_id"] == str(ready)
    assert rows["Ready"]["escrow"] == {
        "next_draw_status": None,
        "worst_warning": {"code": "draw_ready", "severity": "warn"},
    }
    # a submitted draw with no certificate attached: the alert outranks the rest
    assert rows["Waiting"]["escrow"] == {
        "next_draw_status": "submitted",
        "worst_warning": {"code": "certificate_missing", "severity": "alert"},
    }
    assert rows["Bare"]["escrow"] is None
    assert rows["Builder"]["escrow"] is None

    # without the escrow licence the column is empty everywhere
    monkeypatch.setattr(state, "load_entitlements", _only("pmo"))
    rows = {r["name"]: r for r in (await client.get(TABLE, headers=manager)).json()}
    assert all(r["escrow"] is None for r in rows.values())


async def test_escrow_only_company_reads_the_portfolio(
    client: httpx.AsyncClient,
    own_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ruling R26: the escrow licence alone opens the portfolio; PMO and notices blocks stay
    not licensed."""
    tenant = own_tenants[0]
    project = await _escrow_project(client, owner_engine, tenant, "Ready", "employer")
    monkeypatch.setattr(state, "load_entitlements", _only("offplan_escrow"))
    manager = _bearer(tenant, "contracts_manager")

    response = await client.get(TABLE, headers=manager)
    assert response.status_code == 200, response.text
    (row,) = [r for r in response.json() if r["project_id"] == str(project)]
    assert row["escrow"] == {
        "next_draw_status": None,
        "worst_warning": {"code": "draw_ready", "severity": "warn"},
    }
    assert row["spi"] == row["cpi"] == row["days_late"] == NOT_LICENSED
    assert row["has_schedule"] == row["theirs_received"] == NOT_LICENSED
    overview = await client.get(f"/projects/{project}/overview", headers=manager)
    assert overview.status_code == 200, overview.text
    assert overview.json()["finish_trend"] == overview.json()["deadlines"] == NOT_LICENSED
    late = await client.get("/overview/projects/late", headers=manager)
    assert late.status_code == 200 and late.json() == NOT_LICENSED
