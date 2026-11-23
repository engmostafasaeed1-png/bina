"""Letters API: upload a letter, read its events, add manual events, dismiss, export."""

import csv
import io
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport
from pypdf import PdfWriter
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.types import ExtractResult
from app.documents.router import get_object_store
from app.documents.storage import ObjectStore
from app.main import create_app
from app.notices.letters import read_letter
from app.worker.handlers import WorkerContext
from app.worker.queue import ClaimedJob
from tests.jwt_helpers import make_token
from tests.notices.conftest import (
    SeededContract,
    add_contract,
    add_register,
    letter_record,
    seed_contract,
)

pytestmark = pytest.mark.usefixtures("oidc_patched", "register_tenants")

LETTER_WORDS = "We hereby instruct you to suspend all works on Level 3 immediately."
WHAT = "The Engineer instructed the Contractor to suspend work on Level 3."


@pytest_asyncio.fixture
async def client(store: ObjectStore) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_object_store] = lambda: store
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def auth(tenant: uuid.UUID, *roles: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, list(roles))}"}


def letter_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.add_metadata({"/Title": uuid.uuid4().hex})  # a distinct file each time
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


async def upload(
    client: httpx.AsyncClient,
    seeded: SeededContract,
    role: str = "project_user",
    contract_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> httpx.Response:
    data = {"title": "Letter 7"}
    if contract_id is not None:
        data["contract_id"] = str(contract_id)
    return await client.post(
        f"/projects/{project_id or seeded.project_id}/letters",
        headers=auth(seeded.tenant_id, role),
        data=data,
        files={"file": ("letter.pdf", letter_pdf(), "application/pdf")},
    )


async def confirmed_contract(
    owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID
) -> tuple[SeededContract, list[uuid.UUID]]:
    seeded = await seed_contract(owner_engine, store, tenant)
    duties = await add_register(
        owner_engine,
        seeded,
        [("20.2.1", "notice_to_send", "confirmed"), ("3.7.3", "reply_to_received", "proposed")],
    )
    return seeded, duties


async def read_job(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    seeded: SeededContract,
    letter_id: str,
    *records: Any,
) -> None:
    """Run the queued read_letter job of ``letter_id`` with scripted records."""
    async with owner_engine.connect() as conn:
        job_id = (
            await conn.execute(
                text("select id from jobs where kind = 'read_letter' and ref_id = :r"),
                {"r": letter_id},
            )
        ).scalar_one()
    job = ClaimedJob(job_id, seeded.tenant_id, "read_letter", uuid.UUID(letter_id), 1)
    backend = FakeBackend(
        extract_script={
            "letter_events": ExtractResult(
                status="done",
                records=list(records),
                uncited_count=0,
                model="fake-model",
                input_tokens=1,
                output_tokens=1,
            )
        }
    )
    await read_letter(job, WorkerContext(store=store, backend=backend))


async def uploaded_and_read(
    client: httpx.AsyncClient, owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID
) -> tuple[SeededContract, list[uuid.UUID], dict[str, Any]]:
    seeded, duties = await confirmed_contract(owner_engine, store, tenant)
    r = await upload(client, seeded)
    assert r.status_code == 202, r.text
    letter_id = r.json()["letter_id"]
    doc_id = uuid.UUID(r.json()["document_id"])
    await read_job(
        owner_engine,
        store,
        seeded,
        letter_id,
        letter_record(doc_id, cited_text=LETTER_WORDS, what=WHAT),
    )
    got = await client.get(f"/letters/{letter_id}", headers=auth(tenant, "viewer"))
    assert got.status_code == 200, got.text
    return seeded, duties, got.json()


async def audit_rows(owner_engine: AsyncEngine, tenant: uuid.UUID, prefix: str) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list(
            await conn.execute(
                text(
                    "select action, actor_id, target_id, data from audit_events "
                    "where tenant_id = :t and action like :p order by id"
                ),
                {"t": tenant, "p": f"{prefix}%"},
            )
        )


async def test_upload_letter_enqueues_reading(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    seeded, _ = await confirmed_contract(owner_engine, store, tenant)

    r = await upload(client, seeded)

    assert r.status_code == 202, r.text
    body = r.json()
    assert body["reading_status"] == "queued"
    assert body["contract_id"] == str(seeded.contract_id)  # the main contract by default
    letter_id = uuid.UUID(body["letter_id"])
    async with owner_engine.connect() as conn:
        letter = (
            await conn.execute(text("select * from letters where id = :id"), {"id": letter_id})
        ).one()
        document = (
            await conn.execute(
                text("select kind, title from documents where id = :id"),
                {"id": letter.document_id},
            )
        ).one()
        jobs = list(
            await conn.execute(
                text("select kind, status from jobs where ref_id = :id"), {"id": letter_id}
            )
        )
    assert (letter.project_id, letter.contract_id) == (seeded.project_id, seeded.contract_id)
    assert (document.kind, document.title) == ("correspondence", "Letter 7")
    assert [(j.kind, j.status) for j in jobs] == [("read_letter", "queued")]
    assert [row.action for row in await audit_rows(owner_engine, tenant, "letter.")] == [
        "letter.uploaded"
    ]

    shown = await client.get(f"/letters/{letter_id}", headers=auth(tenant, "viewer"))
    assert shown.status_code == 200
    assert shown.json()["reading_status"] == "queued"
    assert shown.json()["events"] == []

    # A named contract of the same project is used; one of another project is not found.
    second = await add_contract(owner_engine, seeded)
    await add_register(owner_engine, second, [("20.2.1", "notice_to_send", "confirmed")])
    r = await upload(client, seeded, contract_id=second.contract_id)
    assert (r.status_code, r.json()["contract_id"]) == (202, str(second.contract_id))
    elsewhere = await add_contract(owner_engine, seeded, project_id=uuid.uuid4())
    await add_register(owner_engine, elsewhere, [("20.2.1", "notice_to_send", "confirmed")])
    r = await upload(client, seeded, contract_id=elsewhere.contract_id)
    assert r.status_code == 404

    viewer = await upload(client, seeded, role="viewer")
    assert (viewer.status_code, viewer.json()["code"]) == (403, "forbidden")
    other_tenant = await client.get(
        f"/letters/{letter_id}", headers=auth(register_tenants[1], "viewer")
    )
    assert other_tenant.status_code == 404


async def test_letter_rejected_when_register_not_confirmed(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    seeded = await seed_contract(owner_engine, store, tenant)
    await add_register(owner_engine, seeded, [("20.2.1", "notice_to_send", "proposed")])

    r = await upload(client, seeded)

    assert r.status_code == 409
    assert r.json()["code"] == "register_not_confirmed"
    async with owner_engine.connect() as conn:
        letters = (
            await conn.execute(
                text("select count(*) from letters where tenant_id = :t"), {"t": tenant}
            )
        ).scalar_one()
        correspondence = (
            await conn.execute(
                text(
                    "select count(*) from documents "
                    "where tenant_id = :t and kind = 'correspondence'"
                ),
                {"t": tenant},
            )
        ).scalar_one()
    assert (letters, correspondence) == (0, 0)


async def test_letter_view_shows_events_in_both_calendars(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    _, [duty_id, _], body = await uploaded_and_read(
        client, owner_engine, store, register_tenants[0]
    )
    assert (body["reading_status"], body["error_code"]) == ("done", None)
    assert (body["uncited_count"], body["invalid_count"]) == (0, 0)
    [event] = body["events"]
    assert event["status"] == "proposed"
    assert event["source"] == "ai"
    assert event["duty_id"] == str(duty_id)
    assert event["duty_clause_ref"] == "20.2.1"
    assert event["event_date"] == "2026-11-02"
    assert event["event_date_display"]["en"].startswith("2 Nov 2026 (")
    assert "هـ" in event["event_date_display"]["ar"]
    assert event["citations"][0]["cited_text"] == LETTER_WORDS


async def test_failed_reading_shows_error_code_only(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    seeded, _ = await confirmed_contract(owner_engine, store, tenant)
    r = await upload(client, seeded)
    letter_id = r.json()["letter_id"]
    async with owner_engine.begin() as conn:  # the worker died on its last attempt
        await conn.execute(
            text("update jobs set status = 'failed', last_error = 'Secret text' where ref_id = :r"),
            {"r": letter_id},
        )
    shown = await client.get(f"/letters/{letter_id}", headers=auth(tenant, "viewer"))
    assert (shown.json()["reading_status"], shown.json()["error_code"]) == ("failed", "interrupted")
    assert "Secret" not in shown.text


async def test_dismiss_requires_reason_and_is_audited(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    _, _, body = await uploaded_and_read(client, owner_engine, store, tenant)
    event_id = body["events"][0]["id"]
    url = f"/events/{event_id}/dismiss"
    cm = auth(tenant, "contracts_manager")

    for bad in ({}, {"reason": ""}, {"reason": "   "}):
        r = await client.post(url, headers=cm, json=bad)
        assert r.status_code == 422, bad

    r = await client.post(url, headers=cm, json={"reason": "  Routine site instruction.  "})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "dismissed"
    assert r.json()["dismiss_reason"] == "Routine site instruction."
    assert r.json()["decided_by"] == "user-123"
    assert r.json()["decided_at"] is not None

    [row] = await audit_rows(owner_engine, tenant, "event.dismissed")
    assert (row.actor_id, row.target_id) == ("user-123", event_id)
    assert row.data["reason"] == "Routine site instruction."

    again = await client.post(url, headers=cm, json={"reason": "Again."})
    assert (again.status_code, again.json()["code"]) == (409, "already_decided")
    other = await client.post(
        url, headers=auth(register_tenants[1], "contracts_manager"), json={"reason": "x"}
    )
    assert other.status_code == 404


async def test_manual_event(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    seeded, [old_duty, _] = await confirmed_contract(owner_engine, store, tenant)
    [duty_id, proposed] = await add_register(
        owner_engine,
        seeded,
        [("20.2.1", "notice_to_send", "confirmed"), ("3.7.3", "reply_to_received", "proposed")],
        version=2,
    )
    url = f"/contracts/{seeded.contract_id}/events"
    body = {
        "duty_id": str(duty_id),
        "what": "  Access to Level 3 was refused.  ",
        "event_date": "2026-11-05",
    }

    r = await client.post(url, headers=auth(tenant, "project_user"), json=body)

    assert r.status_code == 201, r.text
    event = r.json()
    assert (event["source"], event["status"], event["kind"]) == ("manual", "proposed", "trigger")
    assert (event["duty_id"], event["what"], event["event_date"]) == (
        str(duty_id),
        "Access to Level 3 was refused.",
        "2026-11-05",
    )
    assert event["letter_id"] is None
    assert event["citations"] == []
    [row] = await audit_rows(owner_engine, tenant, "event.created")
    assert row.target_id == event["id"]
    assert row.data["source"] == "manual"

    # Only a confirmed duty of the contract's current register can take an event.
    other = await add_contract(owner_engine, seeded)
    [other_duty] = await add_register(
        owner_engine, other, [("20.2.1", "notice_to_send", "confirmed")]
    )
    for bad_duty in (old_duty, proposed, other_duty, uuid.uuid4()):
        r = await client.post(
            url, headers=auth(tenant, "project_user"), json={**body, "duty_id": str(bad_duty)}
        )
        assert (r.status_code, r.json()["code"]) == (422, "invalid_duty"), bad_duty
    r = await client.post(url, headers=auth(tenant, "project_user"), json={**body, "what": " "})
    assert r.status_code == 422

    viewer = await client.post(url, headers=auth(tenant, "viewer"), json=body)
    assert (viewer.status_code, viewer.json()["code"]) == (403, "forbidden")
    missing = await client.post(
        f"/contracts/{uuid.uuid4()}/events", headers=auth(tenant, "project_user"), json=body
    )
    assert missing.status_code == 404


async def test_dismissed_csv_contains_reason_not_letter_text(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    seeded, [duty_id, _], body = await uploaded_and_read(client, owner_engine, store, tenant)
    event_id = body["events"][0]["id"]
    cm = auth(tenant, "contracts_manager")
    r = await client.post(
        f"/events/{event_id}/dismiss", headers=cm, json={"reason": '=HYPERLINK("x") routine'}
    )
    assert r.status_code == 200

    r = await client.get(f"/contracts/{seeded.contract_id}/events/dismissed.csv", headers=cm)

    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    assert LETTER_WORDS not in r.text
    assert WHAT not in r.text
    rows = list(csv.DictReader(io.StringIO(r.text)))
    [row] = rows
    assert row["event_id"] == event_id
    assert row["letter_id"] == body["id"]
    assert row["duty_id"] == str(duty_id)
    assert row["clause_ref"] == "20.2.1"
    assert (row["kind"], row["source"], row["confidence"]) == ("trigger", "ai", "high")
    assert row["event_date"] == "2026-11-02"
    assert row["dismiss_reason"] == '\'=HYPERLINK("x") routine'  # formula guard
    assert row["decided_by"] == "user-123"
    assert row["decided_at"]
    assert "what" not in row
    assert "cited_text" not in row


async def test_project_user_cannot_dismiss(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    seeded, _, body = await uploaded_and_read(client, owner_engine, store, tenant)
    event_id = body["events"][0]["id"]
    for role in ("project_user", "viewer"):
        r = await client.post(
            f"/events/{event_id}/dismiss", headers=auth(tenant, role), json={"reason": "No."}
        )
        assert (r.status_code, r.json()["code"]) == (403, "forbidden")
        r = await client.get(
            f"/contracts/{seeded.contract_id}/events/dismissed.csv", headers=auth(tenant, role)
        )
        assert (r.status_code, r.json()["code"]) == (403, "forbidden")
    async with owner_engine.connect() as conn:
        status = (
            await conn.execute(
                text("select status from possible_events where id = :id"), {"id": event_id}
            )
        ).scalar_one()
    assert status == "proposed"
