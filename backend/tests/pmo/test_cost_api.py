"""The cost API: element totals, an element's current lines and its current snapshot lines."""

import time
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import text

from app.db import tenant_session
from app.pmo import cost
from app.pmo.models import CostElement
from app.worker.handlers import WorkerContext
from evals.pmo.synth import erp_rows
from tests.pmo.conftest import bearer, seed_pmo_settings, seed_project
from tests.pmo.test_cost_import import expected_totals, export, project_for, run_erp_import

CM = "contracts_manager"
PU = "project_user"


async def get(client: httpx.AsyncClient, tenant: uuid.UUID, url: str) -> Any:
    response = await client.get(url, headers=bearer(tenant, PU))
    assert response.status_code == 200, response.text
    return response.json()


async def loaded_project(
    client: httpx.AsyncClient, ctx: WorkerContext, tenant: uuid.UUID, tmp_path: Path
) -> tuple[uuid.UUID, list[Any], list[Any]]:
    project = await project_for(tenant)
    actuals = erp_rows("sap_cji3_actuals", 9)
    del actuals[0]["amount_project"]  # flagged: shown, counted, left out of the totals
    budget = erp_rows("sap_budget", 8, seed=4)
    for name, profile_key, lines, options in (
        ("a.xlsx", "sap_cji3_actuals", actuals, {}),
        ("b.xlsx", "sap_budget", budget, {"as_of_date": "2025-03-31"}),
        ("c.xlsx", "sap_cji5_commitments", erp_rows("sap_cji5_commitments", 4), {}),
    ):
        body = await run_erp_import(
            client,
            ctx,
            tenant,
            project,
            export(tmp_path, name, profile_key, lines),
            profile_key,
            **options,
        )
        assert body["status"] == "done", body
    return project, actuals, budget


async def test_elements_with_totals_left_out_and_as_of(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project, actuals, budget = await loaded_project(client, worker_ctx, tenant, tmp_path)

    body = await get(client, tenant, f"/projects/{project}/pmo/cost/elements")

    assert body["currency"] == "SAR"
    assert body["left_out"] == {"actual_cost.no_project_amount": 1}
    assert body["as_of"]["budget"] == "2025-03-31"
    assert date.fromisoformat(body["as_of"]["commitment"])  # default: today in tenant time
    items = {i["code"]: i for i in body["items"]}
    assert [i["code"] for i in body["items"]] == sorted(items)
    actual = expected_totals("sap_cji3_actuals", actuals[1:])
    planned = expected_totals("sap_budget", budget)
    for code, item in items.items():
        assert Decimal(item["actual"]) == actual[code].get("actual", 0)
        assert Decimal(item["budget"]) == planned[code].get("budget", 0)
        assert Decimal(item["billed"]) == 0
        assert isinstance(item["actual"], str)  # decimals travel as strings, never floats
        assert item["name"] == f"Element {code[-1]}"
    # the totals row: the sum of the elements' totals, exact decimals as strings
    totals = body["totals"]
    for name in ("budget", "committed", "actual", "supplier_invoiced", "billed", "received"):
        assert isinstance(totals[name], str)
        assert Decimal(totals[name]) == sum((Decimal(i[name]) for i in body["items"]), Decimal(0))
    assert Decimal(totals["actual"]) == sum(
        (t.get("actual", 0) for t in actual.values()), Decimal(0)
    )


async def test_elements_searched_by_code_or_name_keep_the_project_totals(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project, _, _ = await loaded_project(client, worker_ctx, tenant, tmp_path)
    url = f"/projects/{project}/pmo/cost/elements"
    every = await get(client, tenant, url)
    first = every["items"][0]

    by_code = await get(client, tenant, f"{url}?q={first['code'].lower()}")
    by_name = await get(client, tenant, f"{url}?q=element%20{first['name'][-1]}")
    nothing = await get(client, tenant, f"{url}?q=%25_")  # LIKE wildcards are taken as text

    assert [i["code"] for i in by_code["items"]] == [first["code"]]
    assert by_code["total"] == 1
    assert first["code"] in [i["code"] for i in by_name["items"]]
    assert nothing["items"] == [] and nothing["total"] == 0
    # the totals row stays the project's, whatever the search
    assert by_code["totals"] == every["totals"] == nothing["totals"]


async def test_element_lines_by_kind_with_paging(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project, actuals, _ = await loaded_project(client, worker_ctx, tenant, tmp_path)
    body = await get(client, tenant, f"/projects/{project}/pmo/cost/elements")
    element = next(i for i in body["items"] if i["code"] == "P-1001.01")
    mine = [line for line in actuals if line["cost_element"] == "P-1001.01"]
    url = f"/pmo/cost-elements/{element['cost_element_id']}/lines"

    page = await get(client, tenant, f"{url}?kind=actual_cost&limit=1&offset=0")
    rest = await get(client, tenant, f"{url}?kind=actual_cost&limit=50&offset=1")
    none = await get(client, tenant, f"{url}?kind=receipt")

    assert page["total"] == len(mine) == 1 + len(rest["items"])
    first = page["items"][0]
    assert first["posting_date"] == max(line["posting_date"] for line in mine).isoformat()
    assert set(first) >= {
        "id",
        "kind",
        "erp_line_id",
        "posting_date",
        "document_ref",
        "description",
        "party",
        "amount_project",
        "project_currency",
        "amount_txn",
        "txn_currency",
        "flag",
    }
    assert none == {"items": [], "total": 0}
    bad = await client.get(f"{url}?kind=budget", headers=bearer(tenant, PU))
    assert bad.status_code == 422


async def test_snapshot_lines_of_the_current_snapshot(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project, _, budget = await loaded_project(client, worker_ctx, tenant, tmp_path)
    older = erp_rows("sap_budget", 3, seed=9)
    await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "old.xlsx", "sap_budget", older),
        "sap_budget",
        as_of_date="2025-01-31",
    )
    body = await get(client, tenant, f"/projects/{project}/pmo/cost/elements")
    element = next(i for i in body["items"] if i["code"] == "P-1001.02")
    url = f"/pmo/cost-elements/{element['cost_element_id']}/snapshot-lines"

    lines = await get(client, tenant, f"{url}?kind=budget")

    expected = sorted(r["amount_project"] for r in budget if r["cost_element"] == "P-1001.02")
    assert lines["as_of"] == "2025-03-31"
    assert sorted(Decimal(i["amount_project"]) for i in lines["items"]) == expected
    assert {i["budget_version"] for i in lines["items"]} == {"V1"}
    assert (await get(client, tenant, f"{url}?kind=commitment"))["items"] != []


async def test_unknown_project_and_element_are_404(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    unknown = uuid.uuid4()
    headers = bearer(tenant, PU)

    project = await client.get(f"/projects/{unknown}/pmo/cost/elements", headers=headers)
    lines = await client.get(f"/pmo/cost-elements/{unknown}/lines?kind=receipt", headers=headers)
    snapshot = await client.get(
        f"/pmo/cost-elements/{unknown}/snapshot-lines?kind=budget", headers=headers
    )

    assert (project.status_code, project.json()["code"]) == (404, "project_not_found")
    assert (lines.status_code, lines.json()["code"]) == (404, "cost_element_not_found")
    assert (snapshot.status_code, snapshot.json()["code"]) == (404, "cost_element_not_found")


async def test_empty_project_has_no_elements(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    body = await get(client, tenant, f"/projects/{project}/pmo/cost/elements")

    assert body == {
        "currency": None,
        "items": [],
        "total": 0,
        "totals": {
            "budget": "0",
            "committed": "0",
            "actual": "0",
            "supplier_invoiced": "0",
            "billed": "0",
            "received": "0",
        },
        "left_out": {},
        "as_of": {"budget": None, "commitment": None},
    }


async def test_as_of_is_the_current_snapshot_of_the_project_erp_system(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant)
    await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "sap.xlsx", "sap_budget", erp_rows("sap_budget", 3)),
        "sap_budget",
        as_of_date="2025-03-31",
    )
    await seed_pmo_settings(tenant, project, erp_system="oracle_fusion", erp_project_ref="P-1001")
    await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "fusion.csv", "fusion_budgets", erp_rows("fusion_budgets", 3)),
        "fusion_budgets",
        as_of_date="2025-01-31",
    )

    body = await get(client, tenant, f"/projects/{project}/pmo/cost/elements")

    assert body["as_of"]["budget"] == "2025-01-31"  # Fusion's, not the newer SAP snapshot


async def seed_elements(
    tenant: uuid.UUID, project: uuid.UUID, rows: list[tuple[str, str | None]]
) -> None:
    async with tenant_session(tenant) as session:
        for code, name in rows:
            session.add(
                CostElement(
                    tenant_id=tenant,
                    project_id=project,
                    erp_system="sap_s4hana",
                    code=code,
                    name=name,
                )
            )


SEARCH = "/projects/{p}/pmo/cost-elements/search"


async def test_search_elements_by_code_or_name_ignoring_case(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_elements(
        tenant,
        project,
        [
            ("C-100", "Concrete works"),
            ("C-200", "Steel"),
            ("M-300", "Mechanical concrete pumps"),
            ("X_1", None),
        ],
    )
    url = SEARCH.format(p=project)

    by_name = await get(client, tenant, f"{url}?q=CONCRETE")
    by_code = await get(client, tenant, f"{url}?q=c-2")
    wildcard = await get(client, tenant, f"{url}?q=_1")  # LIKE wildcards match literally
    none = await get(client, tenant, f"{url}?q=zzz")

    assert [i["code"] for i in by_name] == ["C-100", "M-300"]
    assert set(by_name[0]) == {"cost_element_id", "code", "name"}
    assert by_name[0]["name"] == "Concrete works"
    assert [i["code"] for i in by_code] == ["C-200"]
    assert [i["code"] for i in wildcard] == ["X_1"]
    assert none == []


async def test_search_elements_limit_and_short_query(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_elements(tenant, project, [(f"E-{n:03}", f"Element {n}") for n in range(60)])
    url = SEARCH.format(p=project)
    headers = bearer(tenant, PU)

    default = await get(client, tenant, f"{url}?q=element")
    five = await get(client, tenant, f"{url}?q=element&limit=5")
    short = await get(client, tenant, f"{url}?q=e")
    empty = await get(client, tenant, url)
    too_many = await client.get(f"{url}?q=element&limit=51", headers=headers)

    assert len(default) == 20
    assert [i["code"] for i in five] == ["E-000", "E-001", "E-002", "E-003", "E-004"]
    assert short == [] and empty == []
    assert len(await get(client, tenant, f"{url}?q=element&limit=50")) == 50
    assert too_many.status_code == 422


async def test_search_elements_is_tenant_isolated(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    owner, other = pmo_tenants[0], pmo_tenants[1]
    project = await seed_project(owner)
    await seed_elements(owner, project, [("C-100", "Concrete works")])
    url = SEARCH.format(p=project)

    seen = await client.get(f"{url}?q=concrete", headers=bearer(other, PU))
    own_project = await seed_project(other)
    elsewhere = await get(client, other, f"{SEARCH.format(p=own_project)}?q=concrete")

    assert seen.status_code == 404
    assert elsewhere == []


async def test_elements_come_in_pages_with_totals_over_every_element(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant, ref=None)
    n = 20_000
    path = tmp_path / "budget.csv"
    with path.open("w", encoding="utf-8", newline="") as out:
        out.write("Cost Element,Amount\n")
        for i in range(n):
            out.write(f"E-{i:05d},{i % 997}.{i % 100:02d}\n")
    expected = sum((Decimal(f"{i % 997}.{i % 100:02d}") for i in range(n)), Decimal(0))
    body = await run_erp_import(
        client, worker_ctx, tenant, project, path, "generic_snapshot", record_kind="budget"
    )
    assert body["report"]["counts"]["imported"] == n, body
    url = f"/projects/{project}/pmo/cost/elements"

    started = time.monotonic()
    first = await get(client, tenant, url)
    seconds = time.monotonic() - started
    last = await get(client, tenant, f"{url}?limit=500&offset={n - 10}")

    print(f"\nfirst page of {n} cost elements in {seconds:.2f}s")
    assert seconds < 3
    assert first["total"] == last["total"] == n
    assert [i["code"] for i in first["items"]] == [f"E-{i:05d}" for i in range(100)]
    assert [i["code"] for i in last["items"]] == [f"E-{i:05d}" for i in range(n - 10, n)]
    assert Decimal(last["items"][-1]["budget"]) == Decimal(f"{(n - 1) % 997}.{(n - 1) % 100:02d}")
    for page in (first, last):  # the totals row covers every element, not the page
        assert Decimal(page["totals"]["budget"]) == expected
    started = time.monotonic()
    async with tenant_session(tenant) as session:  # unpaged, as the tests and scripts read it
        every = await cost.element_totals(session, project)
    assert len(every) == n
    assert time.monotonic() - started < 10
    for bad in ("limit=0", "limit=501", "offset=-1"):
        refused = await client.get(f"{url}?{bad}", headers=bearer(tenant, PU))
        assert refused.status_code == 422, bad


# --- who sees cost -----------------------------------------------------------------------

FORBIDDEN = {"detail": "You don't have permission to do this.", "code": "forbidden"}


def cost_read_urls(project: uuid.UUID, element: str) -> list[str]:
    return [
        f"/projects/{project}/pmo/cost/elements",
        f"/projects/{project}/pmo/cost-elements/search?q=P-1",
        f"/pmo/cost-elements/{element}/lines?kind=actual_cost",
        f"/pmo/cost-elements/{element}/snapshot-lines?kind=budget",
    ]


async def test_viewer_is_refused_every_cost_read_and_it_is_audited(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project, _, _ = await loaded_project(client, worker_ctx, tenant, tmp_path)
    element = (await get(client, tenant, f"/projects/{project}/pmo/cost/elements"))["items"][0]
    urls = cost_read_urls(project, element["cost_element_id"])

    for url in urls:
        response = await client.get(url, headers=bearer(tenant, "viewer"))
        assert (response.status_code, response.json()) == (403, FORBIDDEN), url

    async with tenant_session(tenant) as session:
        refused = (
            await session.execute(
                text(
                    "select target_type, target_id, outcome from audit_events "
                    "where action = 'permission.denied'"
                )
            )
        ).all()
    assert sorted(tuple(r) for r in refused) == sorted(
        ("route", url.split("?")[0], "refused") for url in urls
    )


async def test_every_other_reader_sees_cost_unchanged(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project, _, _ = await loaded_project(client, worker_ctx, tenant, tmp_path)
    element = (await get(client, tenant, f"/projects/{project}/pmo/cost/elements"))["items"][0]

    for url in cost_read_urls(project, element["cost_element_id"]):
        by_admin = await client.get(url, headers=bearer(tenant, "admin"))
        assert by_admin.status_code == 200, url
        for roles in ((CM,), (PU,), ("viewer", PU), ("viewer", CM)):
            response = await client.get(url, headers=bearer(tenant, *roles))
            assert (response.status_code, response.json()) == (200, by_admin.json()), (url, roles)
