"""The mail routes: the register list with its filters, one mail with its thread, isolation."""

import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.notices import clocks
from app.worker.handlers import WorkerContext
from evals.pmo.synth import (
    SynthMail,
    SynthMailSet,
    aconex_mail_set,
    aconex_register,
    aconex_zip,
)
from tests.pmo.conftest import bearer, seed_project
from tests.pmo.test_mail_import import run_mail_import, set_own_organisation

MAILSET = aconex_mail_set(24)
MAIL_OWN = MAILSET.own_organisation


async def seeded(
    client: httpx.AsyncClient,
    worker_ctx: WorkerContext,
    tenant: uuid.UUID,
    tmp_path: Path,
) -> uuid.UUID:
    project = await seed_project(tenant)
    await set_own_organisation(client, tenant, project, MAILSET.own_organisation)
    aconex_register(tmp_path / "r.csv", MAILSET)
    aconex_zip(tmp_path / "p.zip", MAILSET)
    done = await run_mail_import(
        client, worker_ctx, tenant, project, tmp_path / "r.csv", tmp_path / "p.zip"
    )
    assert done["status"] == "done", done
    return project


async def listing(
    client: httpx.AsyncClient, tenant: uuid.UUID, project: uuid.UUID, **params: Any
) -> dict[str, Any]:
    response = await client.get(
        f"/projects/{project}/pmo/mail", headers=bearer(tenant, "viewer"), params=params
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def numbers(page: dict[str, Any]) -> list[str]:
    return [item["mail_number"] for item in page["items"]]


async def test_mail_list_filters_and_thread_view(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seeded(client, worker_ctx, tenant, tmp_path)
    by_number = {m.mail_number: m for m in MAILSET.mails}

    everything = await listing(client, tenant, project)
    assert everything["total"] == 24
    assert numbers(everything)[:2] == ["PRJ-COR-0024", "PRJ-COR-0023"]  # newest first
    first = everything["items"][-1]
    assert first["mail_number"] == "PRJ-COR-0001"
    assert first["project_id"] == str(project)
    assert set(first) >= {
        "id",
        "mail_type_raw",
        "category",
        "direction",
        "subject",
        "from_user",
        "from_org",
        "to_users",
        "to_orgs",
        "cc",
        "sent_on",
        "response_required_by",
        "in_reply_to",
        "thread_root",
        "status_raw",
        "attachment_count",
    }

    notices = await listing(client, tenant, project, category="notice")
    assert notices["total"] == len([m for m in MAILSET.mails if m.category == "notice"])
    assert {i["category"] for i in notices["items"]} == {"notice"}

    outgoing = await listing(client, tenant, project, direction="outgoing")
    assert outgoing["total"] == len([m for m in MAILSET.mails if m.from_org == MAIL_OWN])

    by_org = await listing(client, tenant, project, from_org="GULF")  # part of a name, any case
    expected_org = [m for m in MAILSET.mails if "gulf" in m.from_org.casefold()]
    assert by_org["total"] == len(expected_org) > 0

    by_number_q = await listing(client, tenant, project, q="0012")
    assert numbers(by_number_q) == ["PRJ-COR-0012"]
    by_subject = await listing(client, tenant, project, q="SLAB works")
    assert numbers(by_subject) == ["PRJ-COR-0008"]
    wildcard = await listing(client, tenant, project, q="%")
    assert wildcard["total"] == 0

    sent = by_number["PRJ-COR-0010"].sent_at.date().isoformat()
    window = await listing(client, tenant, project, sent_from=sent, sent_to=sent)
    assert numbers(window) == ["PRJ-COR-0010"]

    page = await listing(client, tenant, project, limit=5, offset=5)
    assert page["total"] == 24
    assert numbers(page) == numbers(everything)[5:10]

    with_pdf = [i for i in everything["items"] if i["mail_number"] == "PRJ-COR-0006"][0]
    assert with_pdf["attachment_count"] == 2

    detail = await client.get(f"/pmo/mail/{with_pdf['id']}", headers=bearer(tenant, "viewer"))
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["mail_number"] == "PRJ-COR-0006"
    assert sorted(a["filename"] for a in body["attachments"]) == [
        "PRJ-COR-0006-annex.pdf",
        "PRJ-COR-0006-main.pdf",
    ]
    assert all(a["title"] and a["document_id"] for a in body["attachments"])
    assert [t["mail_number"] for t in body["thread"]] == ["PRJ-COR-0006"]

    # every fourth mail replies to the one before: 3 <- 4, in sent order
    four = [i for i in everything["items"] if i["mail_number"] == "PRJ-COR-0004"][0]
    thread = (await client.get(f"/pmo/mail/{four['id']}", headers=bearer(tenant, "viewer"))).json()[
        "thread"
    ]
    assert [t["mail_number"] for t in thread] == ["PRJ-COR-0003", "PRJ-COR-0004"]
    assert set(thread[0]) == {"id", "mail_number", "subject", "sent_on", "direction"}


async def test_mail_says_whether_its_thread_has_a_reply(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seeded(client, worker_ctx, tenant, tmp_path)

    items = {i["mail_number"]: i for i in (await listing(client, tenant, project))["items"]}

    # every fourth mail replies to the one before: 3 has a reply (4), 4 and 2 have none
    assert items["PRJ-COR-0003"]["has_reply"] is True
    assert items["PRJ-COR-0004"]["has_reply"] is False
    assert items["PRJ-COR-0002"]["has_reply"] is False
    replied = {n for n, i in items.items() if i["has_reply"]}
    assert replied == {f"PRJ-COR-{n:04d}" for n in range(3, 24, 4)}
    detail = await client.get(
        f"/pmo/mail/{items['PRJ-COR-0003']['id']}", headers=bearer(tenant, "viewer")
    )
    assert detail.json()["has_reply"] is True


async def test_mail_list_is_empty_for_a_project_without_mail(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    page = await listing(client, tenant, project)

    assert page == {"items": [], "total": 0}


async def test_mail_filter_values_are_checked(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    bad = await client.get(
        f"/projects/{project}/pmo/mail", headers=bearer(tenant, "viewer"), params={"limit": 0}
    )
    unknown = await client.get(
        f"/projects/{project}/pmo/mail",
        headers=bearer(tenant, "viewer"),
        params={"direction": "sideways"},
    )

    assert bad.status_code == 422
    assert unknown.status_code == 422


async def test_tenant_isolation(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant, other = pmo_tenants
    project = await seeded(client, worker_ctx, tenant, tmp_path)
    mail_id = (await listing(client, tenant, project))["items"][0]["id"]

    foreign_list = await client.get(
        f"/projects/{project}/pmo/mail", headers=bearer(other, "viewer")
    )
    foreign_one = await client.get(f"/pmo/mail/{mail_id}", headers=bearer(other, "viewer"))
    anonymous = await client.get(f"/pmo/mail/{mail_id}")
    unknown = await client.get(f"/pmo/mail/{uuid.uuid4()}", headers=bearer(tenant, "viewer"))

    assert (foreign_list.status_code, foreign_list.json()["code"]) == (404, "project_not_found")
    assert (foreign_one.status_code, foreign_one.json()["code"]) == (404, "mail_not_found")
    assert anonymous.status_code == 401
    assert (unknown.status_code, unknown.json()["code"]) == (404, "mail_not_found")
    async with tenant_session(other) as session:  # row-level security, below the API
        for table in ("mail_items", "mail_attachments"):
            count = (await session.execute(text(f"select count(*) from {table}"))).scalar_one()
            assert count == 0
    async with owner_engine.connect() as conn:
        total = (await conn.execute(text("select count(*) from mail_items"))).scalar_one()
    assert total >= 24


OWN = "Bina Contracting"
THEM = "Gulf Employer Authority"


def _mail(
    number: str,
    thread: str,
    sent: str,
    sender: str,
    to: str,
    in_reply_to: str | None = None,
) -> SynthMail:
    return SynthMail(
        mail_number=number,
        mail_type="Letter",
        subject=f"Letter {number}",
        from_user="someone@example.test",
        from_org=sender,
        to_users=("other@example.test",),
        to_orgs=(to,),
        cc=(),
        sent_at=datetime.fromisoformat(sent),
        response_required_by=None,
        in_reply_to=in_reply_to,
        thread_ref=thread,
        status="Open",
        attachments=(),
    )


# Threads by thread_ref (no in_reply_to unless named), one case each (Ruling T14-R1).
REPLY_CASES = SynthMailSet(
    OWN,
    (
        # their letter answered by ours the same day, later in the day: a reply
        _mail("A-1", "T-A", "2027-01-04T09:00", THEM, OWN),
        _mail("A-2", "T-A", "2027-01-04T15:00", OWN, THEM),
        # our letter followed by our own reminder: no reply
        _mail("B-1", "T-B", "2027-01-05T09:00", OWN, THEM),
        _mail("B-2", "T-B", "2027-01-09T09:00", OWN, THEM),
        # their letter followed by their chaser: no reply
        _mail("C-1", "T-C", "2027-01-06T09:00", THEM, OWN),
        _mail("C-2", "T-C", "2027-01-10T09:00", THEM, OWN),
        # their letter followed by a mail neither from nor to us: no reply
        _mail("D-1", "T-D", "2027-01-07T09:00", THEM, OWN),
        _mail("D-2", "T-D", "2027-01-11T09:00", "Desert Steel", "Al Noor Consultants"),
        # our reminder that names our letter in in_reply_to: a reply (clause 1)
        _mail("E-1", "T-E", "2027-01-08T09:00", OWN, THEM),
        _mail("E-2", "T-E", "2027-01-12T09:00", OWN, THEM, in_reply_to="E-1"),
        # same day, ours sent first: theirs answers ours, not the other way round
        _mail("F-1", "T-F", "2027-01-13T08:00", OWN, THEM),
        _mail("F-2", "T-F", "2027-01-13T16:00", THEM, OWN),
    ),
    (),
)


async def test_has_reply_counts_only_answers_from_the_other_side(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await set_own_organisation(client, tenant, project, OWN)
    aconex_register(tmp_path / "r.csv", REPLY_CASES)
    done = await run_mail_import(client, worker_ctx, tenant, project, tmp_path / "r.csv")
    assert done["status"] == "done", done

    items = {i["mail_number"]: i for i in (await listing(client, tenant, project))["items"]}

    assert items["D-2"]["direction"] == "other"
    assert {n: i["has_reply"] for n, i in items.items()} == {
        "A-1": True,  # same-day reply, ordered by the sent time
        "A-2": False,
        "B-1": False,  # our own reminder is not a reply
        "B-2": False,
        "C-1": False,  # their chaser is not a reply
        "C-2": False,
        "D-1": False,  # a mail neither from nor to us never counts
        "D-2": False,
        "E-1": True,  # named in in_reply_to, whatever the direction
        "E-2": False,
        "F-1": True,
        "F-2": False,  # the earlier mail of the other side does not answer it
    }


async def summary(
    client: httpx.AsyncClient, tenant: uuid.UUID, project: uuid.UUID, **params: Any
) -> dict[str, Any]:
    response = await client.get(
        f"/projects/{project}/pmo/mail/summary", headers=bearer(tenant, "viewer"), params=params
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def pin_today(monkeypatch: pytest.MonkeyPatch, day: date) -> None:
    monkeypatch.setattr(clocks, "today", lambda tz: day)


async def test_mail_summary_matches_list(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = pmo_tenants[0]
    project = await seeded(client, worker_ctx, tenant, tmp_path)
    # a company "today" that puts some reply-by dates inside the next 7 days, and mid-month
    reply_by = sorted(m.response_required_by for m in MAILSET.mails if m.response_required_by)
    today = reply_by[2] - timedelta(days=2)
    pin_today(monkeypatch, today)

    for filters in ({}, {"category": "notice"}, {"from_org": "gulf"}, {"q": "works"}):
        cards = await summary(client, tenant, project, **filters)
        month = {"sent_from": cards["month_from"], "sent_to": cards["month_to"]}
        assert (
            cards["awaiting"]
            == (await listing(client, tenant, project, status="awaiting", **filters))["total"]
        )
        assert (
            cards["due_7d"]
            == (await listing(client, tenant, project, due="7d", **filters))["total"]
        )
        assert (
            cards["in_month"]
            == (await listing(client, tenant, project, direction="incoming", **month, **filters))[
                "total"
            ]
        )
        assert (
            cards["out_month"]
            == (await listing(client, tenant, project, direction="outgoing", **month, **filters))[
                "total"
            ]
        )

    cards = await summary(client, tenant, project)
    assert cards["month_from"] == today.replace(day=1).isoformat()
    assert (
        cards["month_to"]
        == (
            date(today.year + (today.month == 12), today.month % 12 + 1, 1) - timedelta(days=1)
        ).isoformat()
    )
    assert cards["awaiting"] > cards["due_7d"] > 0
    assert cards["in_month"] > 0 and cards["out_month"] > 0
    # awaiting and replied are the incoming mail with a reply-by date, split by whether it has one
    replied = await listing(client, tenant, project, status="replied")
    assert {i["direction"] for i in replied["items"]} == {"incoming"}
    assert all(i["has_reply"] for i in replied["items"])
    window = await listing(client, tenant, project, due="7d")
    assert all(
        today <= date.fromisoformat(i["response_required_by"]) <= today + timedelta(days=7)
        and not i["has_reply"]
        for i in window["items"]
    )


async def test_mail_summary_empty_project(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    cards = await summary(client, tenant, project)

    assert [cards[k] for k in ("awaiting", "due_7d", "in_month", "out_month")] == [0, 0, 0, 0]
    assert date.fromisoformat(cards["month_from"]).day == 1


async def test_mail_summary_other_tenant(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant, other = pmo_tenants
    project = await seed_project(tenant)

    foreign = await client.get(
        f"/projects/{project}/pmo/mail/summary", headers=bearer(other, "viewer")
    )

    assert (foreign.status_code, foreign.json()["code"]) == (404, "project_not_found")
