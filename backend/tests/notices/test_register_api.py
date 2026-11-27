"""Notice register API: start, read, confirm and reject duties through real auth."""

import asyncio
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends
from app.ai.types import ExtractResult
from app.db import tenant_session
from app.directory import FakeDirectory
from app.documents.storage import ObjectStore
from app.mail import MemoryMailer
from app.notices.register import extract_register
from app.worker.handlers import WorkerContext
from app.worker.queue import ClaimedJob
from tests.jwt_helpers import make_token
from tests.notices.conftest import SeededContract, job_for, record, seed_contract

pytestmark = pytest.mark.usefixtures("oidc_patched", "register_tenants")


def auth(tenant: uuid.UUID, *roles: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, list(roles))}"}


def result(*records: Any, **over: Any) -> ExtractResult:
    return ExtractResult(
        status="done",
        records=list(records),
        uncited_count=0,
        model="fake-model",
        input_tokens=1,
        output_tokens=1,
        **over,
    )


async def extract_via_api(
    client: httpx.AsyncClient,
    seeded: SeededContract,
    store: ObjectStore,
    owner_engine: AsyncEngine,
    *records: Any,
    over: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """POST the register, run its job with the scripted records (and result fields ``over``),
    return the GET body."""
    tenant = seeded.tenant_id
    r = await client.post(
        f"/contracts/{seeded.contract_id}/register", headers=auth(tenant, "contracts_manager")
    )
    assert r.status_code == 202, r.text
    register_id = uuid.UUID(r.json()["register_id"])
    assert r.json()["status"] == "reading"
    job = ClaimedJob(
        id=await job_for(owner_engine, register_id),
        tenant_id=tenant,
        kind="extract_register",
        ref_id=register_id,
        attempts=1,
    )
    backend = FakeBackend(extract_script={"notice_register": result(*records, **(over or {}))})
    await extract_register(
        job,
        WorkerContext(
            store=store,
            backends=FixedBackends(backend),
            directory=FakeDirectory({}),
            mailer=MemoryMailer(),
        ),
    )
    got = await client.get(
        f"/contracts/{seeded.contract_id}/register", headers=auth(tenant, "viewer")
    )
    assert got.status_code == 200, got.text
    body: dict[str, Any] = got.json()
    return body


async def audit_actions(owner_engine: AsyncEngine, tenant: uuid.UUID) -> list[str]:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select action from audit_events where tenant_id = :t "
                "and action like 'duty.%' order by id"
            ),
            {"t": tenant},
        )
        return list(rows.scalars())


async def test_register_read_shows_duties_checklist_gaps_and_verification(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    body = await extract_via_api(
        client,
        seeded,
        store,
        owner_engine,
        record(seeded, clause_ref="20.2.10", checklist_key=""),
        record(seeded, clause_ref="20.2.2", checklist_key=""),
        record(seeded, clause_ref="20.2.1"),
        record(seeded, clause_ref="3.7.2", checklist_key=""),
    )

    assert body["register"]["status"] == "ready"
    assert body["register"]["version"] == 1
    assert body["register"]["gc_missing"] is False
    # Natural clause order: 20.2.2 before 20.2.10.
    assert [d["clause_ref"] for d in body["duties"]] == ["3.7.2", "20.2.1", "20.2.2", "20.2.10"]
    assert body["duties"][1]["citations"][0]["start_page"] == 88
    assert body["checklist_available"] is True
    assert body["checklists_verified"] is False
    gaps = {item["key"]: item for item in body["unmatched_checklist"]}
    assert "f17_claim_notice" not in gaps
    assert gaps["f17_detailed_claim"]["clause_ref"] == "20.2.4"
    assert gaps["f17_detailed_claim"]["message"] == "Not found in the uploaded documents."
    assert body["previous_confirmed"] == []
    assert body["current_version"] is None  # nothing confirmed yet
    # Saudi law: no legal note, so no code either.
    assert all(d["legal_note"] is None and d["legal_note_code"] is None for d in body["duties"])


async def test_uae_time_bar_note_carries_a_stable_code(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0], law="AE")
    body = await extract_via_api(
        client,
        seeded,
        store,
        owner_engine,
        record(seeded, clause_ref="20.2.1"),
        record(
            seeded,
            clause_ref="3.7.2",
            kind="reply_to_received",
            checklist_key="f17_engineer_determination",
        ),
    )
    by_ref = {d["clause_ref"]: d for d in body["duties"]}
    assert by_ref["20.2.1"]["legal_note_code"] == "uae_time_bar"
    assert by_ref["20.2.1"]["legal_note"] == "UAE law may soften this time bar; check with counsel."
    assert by_ref["3.7.2"]["legal_note_code"] is None


async def test_register_before_extraction_is_empty(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    r = await client.get(
        f"/contracts/{seeded.contract_id}/register", headers=auth(seeded.tenant_id, "viewer")
    )
    assert r.status_code == 200
    assert r.json()["register"] is None
    assert r.json()["duties"] == []


async def test_other_form_has_no_checklist(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0], form="other")
    body = await extract_via_api(
        client, seeded, store, owner_engine, record(seeded, checklist_key="")
    )
    assert body["checklist_available"] is False
    assert body["unmatched_checklist"] == []
    assert body["checklist_message"] == "No built-in checklist for this contract form."


async def test_standard_only_duty_shows_checklist_note(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    seeded = await seed_contract(
        owner_engine, store, register_tenants[0], roles=("particular_conditions",)
    )
    body = await extract_via_api(
        client,
        seeded,
        store,
        owner_engine,
        record(seeded, role="particular_conditions", page=2, standard_only="yes"),
    )
    assert body["register"]["gc_missing"] is True
    [duty] = body["duties"]
    assert duty["standard_only"] is True
    assert duty["standard_label"] == "Standard clause — General Conditions not uploaded."
    assert duty["checklist_note"]  # the checklist's own-words note for f17_claim_notice


async def test_start_needs_documents_and_blocks_while_reading(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    empty = await seed_contract(owner_engine, store, tenant, roles=())
    r = await client.post(
        f"/contracts/{empty.contract_id}/register", headers=auth(tenant, "contracts_manager")
    )
    assert (r.status_code, r.json()["code"]) == (409, "no_documents")

    seeded = await seed_contract(owner_engine, store, tenant)
    url = f"/contracts/{seeded.contract_id}/register"
    first = await client.post(url, headers=auth(tenant, "contracts_manager"))
    assert first.status_code == 202
    second = await client.post(url, headers=auth(tenant, "contracts_manager"))
    assert (second.status_code, second.json()["code"]) == (409, "register_in_progress")

    viewer = await client.post(url, headers=auth(tenant, "project_user"))
    assert (viewer.status_code, viewer.json()["code"]) == (403, "forbidden")

    other_tenant = await client.post(url, headers=auth(register_tenants[1], "contracts_manager"))
    assert other_tenant.status_code == 404


async def test_interrupted_extraction_can_be_restarted(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    seeded = await seed_contract(owner_engine, store, tenant)
    url = f"/contracts/{seeded.contract_id}/register"
    first = await client.post(url, headers=auth(tenant, "contracts_manager"))
    register_id = uuid.UUID(first.json()["register_id"])
    async with owner_engine.begin() as conn:  # the worker died on its last attempt
        await conn.execute(
            text("update jobs set status = 'failed' where ref_id = :r"), {"r": register_id}
        )

    shown = await client.get(url, headers=auth(tenant, "viewer"))
    assert shown.json()["register"]["status"] == "failed"
    assert shown.json()["register"]["error_code"] == "interrupted"
    again = await client.post(url, headers=auth(tenant, "contracts_manager"))
    assert again.status_code == 202
    assert again.json()["version"] == 2


async def test_confirm_requires_contracts_manager(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    tenant = seeded.tenant_id
    body = await extract_via_api(client, seeded, store, owner_engine, record(seeded))
    duty_id = body["duties"][0]["id"]

    for role in ("project_user", "viewer"):
        r = await client.post(f"/duties/{duty_id}/confirm", headers=auth(tenant, role), json={})
        assert (r.status_code, r.json()["code"]) == (403, "forbidden")

    r = await client.post(
        f"/duties/{duty_id}/confirm", headers=auth(tenant, "contracts_manager"), json={}
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "confirmed"
    assert r.json()["decided_by"] == "user-123"
    assert r.json()["decided_at"] is not None
    assert await audit_actions(owner_engine, tenant) == ["duty.confirmed"]

    again = await client.post(
        f"/duties/{duty_id}/confirm", headers=auth(tenant, "contracts_manager"), json={}
    )
    assert (again.status_code, again.json()["code"]) == (409, "already_decided")

    other = await client.post(
        f"/duties/{duty_id}/confirm",
        headers=auth(register_tenants[1], "contracts_manager"),
        json={},
    )
    assert other.status_code == 404


async def test_confirm_can_correct_the_period(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    body = await extract_via_api(client, seeded, store, owner_engine, record(seeded))
    duty_id = body["duties"][0]["id"]

    r = await client.post(
        f"/duties/{duty_id}/confirm",
        headers=auth(seeded.tenant_id, "contracts_manager"),
        json={"period_value": 14, "period_unit": "working_days"},
    )
    assert r.status_code == 200, r.text
    assert (r.json()["period_value"], r.json()["period_unit"]) == (14, "working_days")


async def test_months_duty_cannot_be_confirmed_without_calendar(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    body = await extract_via_api(
        client,
        seeded,
        store,
        owner_engine,
        record(seeded, clause_ref="20.2.6", period_value="1", period_unit="months"),
        record(seeded, clause_ref="4.12.1", period_value="", period_unit=""),
    )
    months, no_period = body["duties"][1], body["duties"][0]
    assert months["clause_ref"] == "20.2.6"
    headers = auth(seeded.tenant_id, "contracts_manager")

    r = await client.post(f"/duties/{months['id']}/confirm", headers=headers, json={})
    assert (r.status_code, r.json()["code"]) == (422, "invalid_period")
    r = await client.post(f"/duties/{no_period['id']}/confirm", headers=headers, json={})
    assert (r.status_code, r.json()["code"]) == (422, "invalid_period")
    r = await client.post(
        f"/duties/{months['id']}/confirm", headers=headers, json={"period_value": 0}
    )
    assert r.status_code == 422

    r = await client.post(
        f"/duties/{months['id']}/confirm", headers=headers, json={"month_calendar": "hijri"}
    )
    assert r.status_code == 200, r.text
    assert (r.json()["period_unit"], r.json()["month_calendar"]) == ("months", "hijri")


async def test_reject_requires_reason(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    tenant = seeded.tenant_id
    body = await extract_via_api(client, seeded, store, owner_engine, record(seeded))
    duty_id = body["duties"][0]["id"]
    assert "f17_claim_notice" not in {i["key"] for i in body["unmatched_checklist"]}
    headers = auth(tenant, "contracts_manager")

    for bad in ({}, {"reason": ""}, {"reason": "   "}):
        r = await client.post(f"/duties/{duty_id}/reject", headers=headers, json=bad)
        assert r.status_code == 422, bad
    r = await client.post(
        f"/duties/{duty_id}/reject", headers=auth(tenant, "viewer"), json={"reason": "x"}
    )
    assert r.status_code == 403

    r = await client.post(
        f"/duties/{duty_id}/reject", headers=headers, json={"reason": "Deleted by the PC."}
    )
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["reject_reason"]) == ("rejected", "Deleted by the PC.")
    assert await audit_actions(owner_engine, tenant) == ["duty.rejected"]

    # A rejected duty no longer covers its checklist item.
    got = await client.get(f"/contracts/{seeded.contract_id}/register", headers=headers)
    assert "f17_claim_notice" in {i["key"] for i in got.json()["unmatched_checklist"]}


async def test_reextract_is_new_version_and_keeps_confirmed(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    headers = auth(seeded.tenant_id, "contracts_manager")
    first = await extract_via_api(
        client,
        seeded,
        store,
        owner_engine,
        record(seeded),
        record(seeded, clause_ref="8.5", checklist_key="f17_extension_of_time"),
    )
    left_proposed, old_duty = first["duties"]  # 8.5 sorts before 20.2.1
    r = await client.post(f"/duties/{old_duty['id']}/confirm", headers=headers, json={})
    assert r.status_code == 200

    second = await extract_via_api(
        client, seeded, store, owner_engine, record(seeded, period_value="14")
    )

    assert second["register"]["version"] == 2
    [new_duty] = second["duties"]  # v2 found only 20.2.1
    assert new_duty["id"] != old_duty["id"]
    assert (new_duty["status"], new_duty["period_value"]) == ("proposed", 14)
    [kept] = second["previous_confirmed"]
    assert kept["id"] == old_duty["id"]
    assert (kept["status"], kept["period_value"], kept["version"]) == ("confirmed", 28, 1)
    assert kept["label"] == "Previous version"
    # Version 1 stays in use while version 2 is under review (R25), then version 2 takes over.
    assert second["current_version"] == 1
    r = await client.post(f"/duties/{new_duty['id']}/confirm", headers=headers, json={})
    assert r.status_code == 200, r.text
    got = await client.get(f"/contracts/{seeded.contract_id}/register", headers=headers)
    assert got.json()["current_version"] == 2

    # A duty still proposed in an older version can no longer be decided.
    r = await client.post(
        f"/duties/{left_proposed['id']}/reject", headers=headers, json={"reason": "x"}
    )
    assert (r.status_code, r.json()["code"]) == (409, "stale_version")


async def test_concurrent_rejects_on_one_register_both_reach_unmatched(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    tenant = seeded.tenant_id
    body = await extract_via_api(
        client,
        seeded,
        store,
        owner_engine,
        record(seeded),
        record(seeded, clause_ref="8.5", checklist_key="f17_extension_of_time"),
    )
    eot, claim = body["duties"]  # 8.5 sorts before 20.2.1
    headers = auth(tenant, "contracts_manager")

    # Session A decides the 20.2.1 duty and holds the register lock, uncommitted.
    async with tenant_session(tenant) as session:
        await session.execute(
            text("select id from registers where id = :r for update"),
            {"r": body["register"]["id"]},
        )
        await session.execute(
            text(
                "update notice_duties set status = 'rejected', reject_reason = 'x', "
                "decided_by = 'a', decided_at = now() where id = :d"
            ),
            {"d": claim["id"]},
        )
        # Session B rejects the 8.5 duty meanwhile: it must wait for A's register lock.
        second = asyncio.create_task(
            client.post(f"/duties/{eot['id']}/reject", headers=headers, json={"reason": "y"})
        )
        await asyncio.sleep(0.5)
        assert not second.done()
    r = await second  # A committed; B's recompute now sees A's rejection
    assert r.status_code == 200, r.text

    got = await client.get(f"/contracts/{seeded.contract_id}/register", headers=headers)
    gaps = {i["key"] for i in got.json()["unmatched_checklist"]}
    assert {"f17_claim_notice", "f17_extension_of_time"} <= gaps


async def test_register_read_shows_where_it_came_from(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    body = await extract_via_api(
        client,
        seeded,
        store,
        owner_engine,
        record(seeded),
        over={"provider": "Local model", "verification": "quotes"},
    )
    assert body["register"]["status"] == "ready"
    assert (body["register"]["ai_provider"], body["register"]["ai_verification"]) == (
        "Local model",
        "quotes",
    )
