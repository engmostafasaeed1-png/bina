"""Sealed bid submission: secret links, the public upload route, the deadline, the sealed
envelopes and their opening (``app.tenders.submission`` and the tender API)."""

import hashlib
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.documents.router import get_object_store
from app.documents.storage import ObjectStore
from app.licensing import state
from app.main import create_app
from app.tenders import submission
from tests.documents.conftest import oidc_patched, store
from tests.tenders.fixtures import arabic_boq, priced_bid
from tests.tenders.test_api import CM, bearer, new_tender, rows, upload

__all__ = ["oidc_patched", "store"]

pytestmark = pytest.mark.usefixtures("oidc_patched")

PDF = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj << /Type /Catalog >> endobj\ntrailer << >>\n%%EOF\n"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
NOW = datetime(2027, 3, 1, 9, 0, tzinfo=UTC)
DEADLINE = datetime(2027, 3, 10, 12, 0, tzinfo=UTC)


def bid_xlsx() -> bytes:
    return priced_bid(
        [
            ("1.1", "خرسانة مسلحة للأساسات", "م3", 120, 450, 54000),
            (None, "حديد التسليح", "طن", 15, 3200, 48000),
            (None, "الإجمالي", None, None, None, 102000),
        ]
    )


class Clock:
    """The server clock the submission code reads (``submission.now``)."""

    def __init__(self) -> None:
        self.value = NOW

    def __call__(self) -> datetime:
        return self.value


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Iterator[Clock]:
    c = Clock()
    monkeypatch.setattr(submission, "now", c)
    yield c


@pytest_asyncio.fixture
async def client(store: ObjectStore) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_object_store] = lambda: store
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest_asyncio.fixture
async def clean(
    tender_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> AsyncIterator[list[uuid.UUID]]:
    """The two tenants, with fresh rate counters; their stored files go afterwards."""
    async with owner_engine.begin() as conn:
        await conn.execute(text("delete from submission_rate_counters"))
    yield tender_tenants
    for tenant in tender_tenants:
        for key in await store.keys(f"{tenant}/"):
            await store.delete(key)
    async with owner_engine.begin() as conn:
        await conn.execute(text("delete from submission_rate_counters"))


async def tender_with_bidders(
    client: httpx.AsyncClient, tenant: uuid.UUID, *names: str, boq: bool = True
) -> tuple[str, list[str]]:
    tid = await new_tender(client, tenant)
    if boq:
        r = await client.post(
            f"/tenders/{tid}/boq", files=upload(arabic_boq()), headers=bearer(tenant, CM)
        )
        assert r.status_code == 200, r.text
    r = await client.put(
        f"/tenders/{tid}/submission-deadline",
        json={"deadline": DEADLINE.isoformat()},
        headers=bearer(tenant, CM),
    )
    assert r.status_code == 200, r.text
    bidders = []
    for name in names or ("Al Bina Co",):
        r = await client.post(
            f"/tenders/{tid}/bidders", json={"name": name}, headers=bearer(tenant, CM)
        )
        assert r.status_code == 201, r.text
        bidders.append(str(r.json()["id"]))
    return tid, bidders


async def new_link(client: httpx.AsyncClient, tenant: uuid.UUID, bidder: str) -> str:
    r = await client.post(f"/bidders/{bidder}/submission-link", headers=bearer(tenant, CM))
    assert r.status_code == 201, r.text
    return str(r.json()["token"])


def pdf_file(name: str = "method.pdf", data: bytes = PDF) -> dict[str, Any]:
    return {"file": (name, data, "application/pdf")}


async def submit(
    client: httpx.AsyncClient,
    token: str,
    envelope: str,
    files: dict[str, Any],
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.post(
        f"/submit/{token}", data={"envelope": envelope}, files=files, headers=headers or {}
    )


async def audit(owner_engine: AsyncEngine, tenant: uuid.UUID, action: str) -> list[Any]:
    return await rows(
        owner_engine,
        "select actor_id, target_id, outcome, data from audit_events "
        "where tenant_id = :t and action = :a order by at",
        t=tenant,
        a=action,
    )


# --- the six named tests --------------------------------------------------------------------


async def test_token_is_hashed_and_shown_once(
    client: httpx.AsyncClient, clean: list[uuid.UUID], owner_engine: AsyncEngine, clock: Clock
) -> None:
    tenant = clean[0]
    tid, [bidder] = await tender_with_bidders(client, tenant)

    r = await client.post(f"/bidders/{bidder}/submission-link", headers=bearer(tenant, CM))
    assert r.status_code == 201, r.text
    body = r.json()
    token = body["token"]
    assert len(token) == 43  # secrets.token_urlsafe(32)
    assert body["path"] == f"/submit/{token}"

    stored = await rows(
        owner_engine,
        "select token_hash, revoked_at from bidder_submission_tokens where bidder_id = :b",
        b=uuid.UUID(bidder),
    )
    assert [(bytes(s.token_hash), s.revoked_at) for s in stored] == [
        (hashlib.sha256(token.encode()).digest(), None)
    ]
    # The token itself is nowhere in the database, and never shown again.
    dump = await rows(
        owner_engine,
        "select count(*) from bidder_submission_tokens t "
        "where row_to_json(t)::text like '%' || :tok || '%'",
        tok=token,
    )
    assert dump[0][0] == 0
    events = await rows(
        owner_engine,
        "select count(*) from audit_events where tenant_id = :t and data::text like :tok",
        t=tenant,
        tok=f"%{token}%",
    )
    assert events[0][0] == 0
    view = await client.get(f"/tenders/{tid}/submissions", headers=bearer(tenant, CM))
    assert view.status_code == 200
    assert token not in view.text
    assert view.json()["bidders"][0]["link"]["active"] is True
    tender = await client.get(f"/tenders/{tid}", headers=bearer(tenant, CM))
    assert token not in tender.text

    assert (await client.get(f"/submit/{token}")).status_code == 200

    # Rotating shows a new token once; the old link stops working.
    rotated = await client.post(f"/bidders/{bidder}/submission-link", headers=bearer(tenant, CM))
    assert rotated.status_code == 201
    new_token = rotated.json()["token"]
    assert new_token != token
    assert (await client.get(f"/submit/{token}")).status_code == 404
    assert (await client.get(f"/submit/{new_token}")).status_code == 200

    # Revoking ends it.
    revoked = await client.delete(f"/bidders/{bidder}/submission-link", headers=bearer(tenant, CM))
    assert revoked.status_code == 204
    assert (await client.get(f"/submit/{new_token}")).status_code == 404
    reasons = await rows(
        owner_engine,
        "select revoke_reason from bidder_submission_tokens where bidder_id = :b "
        "order by created_at",
        b=uuid.UUID(bidder),
    )
    assert [r.revoke_reason for r in reasons] == ["rotated", "revoked"]
    assert [
        e.data["rotated"] for e in await audit(owner_engine, tenant, "tender.submission_link")
    ] == [
        False,
        True,
    ]
    assert len(await audit(owner_engine, tenant, "tender.submission_link_revoked")) == 1

    # Only an editor manages links.
    viewer = await client.post(
        f"/bidders/{bidder}/submission-link", headers=bearer(tenant, "viewer")
    )
    assert viewer.status_code == 403


async def test_upload_after_deadline_is_refused(
    client: httpx.AsyncClient,
    clean: list[uuid.UUID],
    owner_engine: AsyncEngine,
    clock: Clock,
    store: ObjectStore,
) -> None:
    tenant = clean[0]
    tid, [bidder] = await tender_with_bidders(client, tenant)
    token = await new_link(client, tenant, bidder)

    ok = await submit(client, token, "technical", pdf_file())
    assert ok.status_code == 201, ok.text
    receipt = ok.json()
    assert receipt["sha256"] == hashlib.sha256(PDF).hexdigest()
    assert receipt["envelope"] == "technical"
    assert datetime.fromisoformat(receipt["received_at"]) == NOW
    assert datetime.fromisoformat(receipt["server_time"]) == NOW

    page = await client.get(f"/submit/{token}")
    assert page.json()["open"] is True
    assert [r["sha256"] for r in page.json()["receipts"]] == [receipt["sha256"]]

    clock.value = DEADLINE  # the deadline itself is too late
    late = await submit(client, token, "technical", pdf_file("late.pdf"))
    assert late.status_code == 410, late.text
    assert late.json()["code"] == "submission_closed"
    clock.value = DEADLINE + timedelta(days=3)
    later = await submit(client, token, "commercial", {"file": ("bid.xlsx", bid_xlsx(), XLSX)})
    assert later.status_code == 410
    assert (await client.get(f"/submit/{token}")).json()["open"] is False

    files = await rows(
        owner_engine, "select filename from bid_envelope_files where tenant_id = :t", t=tenant
    )
    assert [f.filename for f in files] == ["method.pdf"]
    assert len(await store.keys(f"{tenant}/tenders/")) == 1
    refused = await audit(owner_engine, tenant, "tender.envelope_refused")
    assert [(e.actor_id, e.outcome, e.data["code"]) for e in refused] == [
        (f"bidder:{bidder}", "refused", "submission_closed"),
        (f"bidder:{bidder}", "refused", "submission_closed"),
    ]

    # Moving the deadline is the editor's call, until an envelope is opened.
    moved = await client.put(
        f"/tenders/{tid}/submission-deadline",
        json={"deadline": (DEADLINE + timedelta(days=5)).isoformat()},
        headers=bearer(tenant, CM),
    )
    assert moved.status_code == 200
    assert (await submit(client, token, "technical", pdf_file("late.pdf"))).status_code == 201
    naive = await client.put(
        f"/tenders/{tid}/submission-deadline",
        json={"deadline": "2027-04-01T12:00:00"},
        headers=bearer(tenant, CM),
    )
    assert naive.status_code == 422  # a deadline carries its time zone


async def test_envelopes_are_sealed_until_opened(
    client: httpx.AsyncClient,
    clean: list[uuid.UUID],
    owner_engine: AsyncEngine,
    clock: Clock,
) -> None:
    tenant = clean[0]
    tid, [bidder] = await tender_with_bidders(client, tenant)
    token = await new_link(client, tenant, bidder)
    tech = await submit(client, token, "technical", pdf_file("secret-method.pdf"))
    assert tech.status_code == 201
    com = await submit(client, token, "commercial", {"file": ("priced.xlsx", bid_xlsx(), XLSX)})
    assert com.status_code == 201, com.text
    tech_sha, com_sha = tech.json()["sha256"], com.json()["sha256"]
    [tech_id] = [
        r.id
        for r in await rows(
            owner_engine,
            "select id from bid_envelope_files where tenant_id = :t and kind = 'technical'",
            t=tenant,
        )
    ]

    for role in (CM, "admin", "viewer"):
        r = await client.get(f"/tenders/{tid}/submissions", headers=bearer(tenant, role))
        assert r.status_code == 200, r.text
        for secret in ("secret-method", "priced.xlsx", tech_sha, com_sha):
            assert secret not in r.text, (role, secret)
        [row] = r.json()["bidders"]
        for kind in ("technical", "commercial"):
            assert row[kind]["count"] == 1
            assert datetime.fromisoformat(row[kind]["last_received_at"]) == NOW
            assert row[kind]["files"] is None
            assert row[kind]["opened_at"] is None
        download = await client.get(f"/envelope-files/{tech_id}", headers=bearer(tenant, role))
        assert download.status_code == 404
    # Bids and the tender view show nothing of the commercial envelope either.
    assert com_sha not in (await client.get(f"/tenders/{tid}", headers=bearer(tenant, CM))).text

    early = await client.post(
        f"/tenders/{tid}/envelopes/technical/open", headers=bearer(tenant, CM)
    )
    assert early.status_code == 409
    assert early.json()["code"] == "before_deadline"

    clock.value = DEADLINE + timedelta(minutes=1)
    viewer = await client.post(
        f"/tenders/{tid}/envelopes/technical/open", headers=bearer(tenant, "viewer")
    )
    assert viewer.status_code == 403
    opened = await client.post(
        f"/tenders/{tid}/envelopes/technical/open", headers=bearer(tenant, CM)
    )
    assert opened.status_code == 200, opened.text
    [row] = opened.json()["bidders"]
    [file] = row["technical"]["files"]
    assert (file["filename"], file["sha256"], file["size_bytes"]) == (
        "secret-method.pdf",
        tech_sha,
        len(PDF),
    )
    assert row["commercial"]["files"] is None  # still sealed
    assert com_sha not in opened.text
    download = await client.get(f"/envelope-files/{tech_id}", headers=bearer(tenant, "viewer"))
    assert (download.status_code, download.content) == (200, PDF)
    again = await client.post(
        f"/tenders/{tid}/envelopes/technical/open", headers=bearer(tenant, CM)
    )
    assert again.json()["code"] == "already_opened"
    [event] = await audit(owner_engine, tenant, "tender.envelopes_opened")
    assert (event.target_id, event.data["kind"], event.data["files"]) == (tid, "technical", 1)
    assert len(await audit(owner_engine, tenant, "tender.envelope_downloaded")) == 1

    # Once opened, the deadline is final.
    moved = await client.put(
        f"/tenders/{tid}/submission-deadline",
        json={"deadline": (DEADLINE + timedelta(days=9)).isoformat()},
        headers=bearer(tenant, CM),
    )
    assert moved.json()["code"] == "envelopes_opened"


async def test_commercial_opens_only_after_technical_scores_or_audited_override(
    client: httpx.AsyncClient,
    clean: list[uuid.UUID],
    owner_engine: AsyncEngine,
    clock: Clock,
) -> None:
    tenant = clean[0]
    tid, [first, second] = await tender_with_bidders(client, tenant, "First Co", "Second Co")
    for bidder in (first, second):
        token = await new_link(client, tenant, bidder)
        assert (await submit(client, token, "technical", pdf_file())).status_code == 201
        r = await submit(client, token, "commercial", {"file": ("bid.xlsx", bid_xlsx(), XLSX)})
        assert r.status_code == 201
    open_commercial = f"/tenders/{tid}/envelopes/commercial/open"

    clock.value = DEADLINE + timedelta(hours=1)
    first_technical = await client.post(open_commercial, json={}, headers=bearer(tenant, CM))
    assert first_technical.json()["code"] == "technical_not_opened"
    r = await client.post(f"/tenders/{tid}/envelopes/technical/open", headers=bearer(tenant, CM))
    assert r.status_code == 200

    r = await client.patch(
        f"/bidders/{first}", json={"technical_score": "80"}, headers=bearer(tenant, CM)
    )
    assert r.status_code == 200
    missing = await client.post(open_commercial, json={}, headers=bearer(tenant, CM))
    assert missing.status_code == 409
    assert missing.json()["code"] == "scores_missing"
    blank = await client.post(
        open_commercial, json={"override_reason": "   "}, headers=bearer(tenant, CM)
    )
    assert blank.status_code == 422
    assert await rows(owner_engine, "select 1 from bids where tenant_id = :t", t=tenant) == []

    reason = "Second Co's technical panel sits next week; the client asked for prices now."
    opened = await client.post(
        open_commercial, json={"override_reason": reason}, headers=bearer(tenant, CM)
    )
    assert opened.status_code == 200, opened.text
    body = opened.json()
    assert body["submissions"]["commercial_override_reason"] == reason
    assert sorted(i["bidder_id"] for i in body["imports"]) == sorted([first, second])
    assert all(i["code"] is None and i["result"]["matched"] == 2 for i in body["imports"])
    bids = await rows(
        owner_engine,
        "select bidder_id, stated_total, source_filename from bids where tenant_id = :t",
        t=tenant,
    )
    assert sorted((str(b.bidder_id), b.stated_total, b.source_filename) for b in bids) == sorted(
        [(first, 102000, "bid.xlsx"), (second, 102000, "bid.xlsx")]
    )
    [override] = await audit(owner_engine, tenant, "tender.commercial_override")
    assert (override.actor_id, override.data["reason"]) == ("user-1", reason)
    assert override.data["missing_scores"] == [second]
    assert len(await audit(owner_engine, tenant, "tender.bid_imported")) == 2

    # A tender whose every technical score is in opens without an override.
    clock.value = NOW
    tid2, [only] = await tender_with_bidders(client, tenant, "Only Co")
    token = await new_link(client, tenant, only)
    r = await submit(client, token, "commercial", {"file": ("bid.xlsx", bid_xlsx(), XLSX)})
    assert r.status_code == 201
    clock.value = DEADLINE + timedelta(hours=1)
    r = await client.post(f"/tenders/{tid2}/envelopes/technical/open", headers=bearer(tenant, CM))
    assert r.status_code == 200
    await client.patch(
        f"/bidders/{only}", json={"technical_score": "75"}, headers=bearer(tenant, CM)
    )
    r = await client.post(
        f"/tenders/{tid2}/envelopes/commercial/open", json={}, headers=bearer(tenant, CM)
    )
    assert r.status_code == 200, r.text
    assert r.json()["submissions"]["commercial_override_reason"] is None
    assert len(await audit(owner_engine, tenant, "tender.commercial_override")) == 1


async def test_wrong_or_reused_token_reveals_nothing(
    client: httpx.AsyncClient, clean: list[uuid.UUID], clock: Clock
) -> None:
    tenant = clean[0]
    tid, [bidder] = await tender_with_bidders(client, tenant)
    rotated_away = await new_link(client, tenant, bidder)
    token = await new_link(client, tenant, bidder)  # rotates the first

    page = await client.get(f"/submit/{token}")
    assert page.status_code == 200
    assert set(page.json()) == {"title", "deadline", "server_time", "open", "receipts"}
    assert page.json()["title"] == "Main works"
    assert "Tower" not in page.text and "TWR" not in page.text and str(tenant) not in page.text
    assert tid not in page.text and bidder not in page.text

    other_bidder_token = await new_link(
        client, tenant, (await tender_with_bidders(client, tenant, "Second"))[1][0]
    )
    await client.delete(
        f"/bidders/{(await tender_with_bidders(client, tenant, 'Third'))[1][0]}/submission-link",
        headers=bearer(tenant, CM),
    )
    revoked_tender, [revoked_bidder] = await tender_with_bidders(client, tenant, "Revoked")
    revoked = await new_link(client, tenant, revoked_bidder)
    await client.delete(f"/bidders/{revoked_bidder}/submission-link", headers=bearer(tenant, CM))
    assert (await client.get(f"/submit/{other_bidder_token}")).status_code == 200

    bad = [
        rotated_away,
        revoked,
        token[:-1] + ("A" if token[-1] != "A" else "B"),
        "x",
        "a" * 43,
        "%00",
        "z" * 300,
    ]
    answers = set()
    for candidate in bad:
        for response in (
            await client.get(f"/submit/{candidate}"),
            await submit(client, candidate, "technical", pdf_file()),
        ):
            assert response.status_code == 404, (candidate, response.text)
            answers.add(response.text)
    assert answers == {'{"detail":"This submission link is not valid.","code":"not_found"}'}


async def test_rate_limit(
    client: httpx.AsyncClient,
    clean: list[uuid.UUID],
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = clean[0]
    _, [bidder] = await tender_with_bidders(client, tenant)
    token = await new_link(client, tenant, bidder)
    monkeypatch.setattr(submission, "TOKEN_LIMIT", 3)
    monkeypatch.setattr(submission, "IP_LIMIT", 6)

    for _ in range(3):
        assert (await client.get(f"/submit/{token}")).status_code == 200
    limited = await client.get(f"/submit/{token}")
    assert limited.status_code == 429
    assert limited.json()["code"] == "rate_limited"
    assert int(limited.headers["retry-after"]) > 0
    assert (await submit(client, token, "technical", pdf_file())).status_code == 429

    # Guessing tokens from one address hits the address limit; a forged X-Forwarded-For does
    # not help (no trusted proxy is set).
    answers = [
        (await client.get(f"/submit/guess{i}", headers={"X-Forwarded-For": f"10.0.0.{i}"}))
        for i in range(3)
    ]
    assert [a.status_code for a in answers] == [404, 429, 429]

    # The next window starts afresh.
    clock.value = NOW + timedelta(seconds=submission.WINDOW_SECONDS)
    assert (await client.get(f"/submit/{token}")).status_code == 200

    # Behind a trusted proxy, the address is the one the proxy saw.
    monkeypatch.setattr(submission, "trusted_proxies", lambda: frozenset({"127.0.0.1"}))
    for i in range(6):
        r = await client.get(f"/submit/guess{i}", headers={"X-Forwarded-For": "203.0.113.9"})
        assert r.status_code == 404
    r = await client.get("/submit/guess", headers={"X-Forwarded-For": "203.0.113.9"})
    assert r.status_code == 429
    r = await client.get("/submit/guess", headers={"X-Forwarded-For": "203.0.113.10"})
    assert r.status_code == 404


# --- isolation and authentication -----------------------------------------------------------


async def test_a_token_never_reaches_another_tenant(
    client: httpx.AsyncClient,
    clean: list[uuid.UUID],
    owner_engine: AsyncEngine,
    clock: Clock,
    store: ObjectStore,
) -> None:
    tenant_a, tenant_b = clean
    tid_a, [bidder_a] = await tender_with_bidders(client, tenant_a, "Shared Name Co")
    tid_b, [bidder_b] = await tender_with_bidders(client, tenant_b, "Shared Name Co")
    token_a = await new_link(client, tenant_a, bidder_a)
    token_b = await new_link(client, tenant_b, bidder_b)

    assert (await submit(client, token_a, "technical", pdf_file("a.pdf"))).status_code == 201
    files = await rows(
        owner_engine,
        "select tenant_id, tender_id, bidder_id, storage_key from bid_envelope_files"
        " where tenant_id = any(:ids)",
        ids=clean,
    )
    assert [(f.tenant_id, str(f.tender_id), str(f.bidder_id)) for f in files] == [
        (tenant_a, tid_a, bidder_a)
    ]
    assert files[0].storage_key.startswith(f"{tenant_a}/tenders/{tid_a}/")
    assert await store.keys(f"{tenant_b}/") == []

    # Tenant B's editors see nothing of tenant A's bidder or its envelope.
    b_view = await client.get(f"/tenders/{tid_b}/submissions", headers=bearer(tenant_b, CM))
    assert b_view.json()["bidders"][0]["technical"]["count"] == 0
    assert (
        await client.get(f"/tenders/{tid_a}/submissions", headers=bearer(tenant_b, CM))
    ).status_code == 404
    assert (
        await client.post(f"/bidders/{bidder_a}/submission-link", headers=bearer(tenant_b, CM))
    ).status_code == 404
    assert (
        await client.delete(f"/bidders/{bidder_a}/submission-link", headers=bearer(tenant_b, CM))
    ).status_code == 404
    assert (await client.get(f"/submit/{token_a}")).json()["receipts"][0]["filename"] == "a.pdf"
    assert (await client.get(f"/submit/{token_b}")).json()["receipts"] == []

    # The runtime role sees the tokens of its own tenant only; the lookup function answers just
    # the token's own tenant, bidder, tender, deadline and status.
    digest = hashlib.sha256(token_a.encode()).digest()
    async with tenant_session(tenant_b) as session:
        seen = (await session.execute(text("select bidder_id from bidder_submission_tokens"))).all()
        assert [str(b) for (b,) in seen] == [bidder_b]
        found = (
            (
                await session.execute(
                    text("select * from submission_token_lookup(:d)"), {"d": digest}
                )
            )
            .mappings()
            .all()
        )
    assert [dict(f) for f in found] == [
        {
            "token_hash": digest,
            "tenant_id": tenant_a,
            "bidder_id": uuid.UUID(bidder_a),
            "tender_id": uuid.UUID(tid_a),
            "deadline": DEADLINE,
            "status": "draft",
        }
    ]
    # The function's owner can read nothing else, and the runtime role cannot become it.
    privileges = await rows(
        owner_engine,
        "select table_name, column_name from information_schema.column_privileges "
        "where grantee = 'bina_submission' order by table_name, column_name",
    )
    assert {(p.table_name, p.column_name) for p in privileges} == {
        ("bidder_submission_tokens", c)
        for c in ("bidder_id", "revoked_at", "tenant_id", "tender_id", "token_hash")
    } | {("tenders", c) for c in ("id", "status", "submission_deadline", "tenant_id")}
    member = await rows(
        owner_engine,
        "select pg_has_role('bina_app', 'bina_submission', 'member') as m, "
        "has_function_privilege('public', 'submission_token_lookup(bytea)', 'execute') as p",
    )
    assert (member[0].m, member[0].p) == (False, False)
    rls = await rows(
        owner_engine,
        "select relname, relrowsecurity, relforcerowsecurity from pg_class "
        "where relname in ('bidder_submission_tokens', 'bid_envelope_files') order by relname",
    )
    assert [tuple(r) for r in rls] == [
        ("bid_envelope_files", True, True),
        ("bidder_submission_tokens", True, True),
    ]


async def test_public_route_needs_no_jwt_and_other_tender_routes_do(
    client: httpx.AsyncClient, clean: list[uuid.UUID], clock: Clock
) -> None:
    tenant = clean[0]
    _, [bidder] = await tender_with_bidders(client, tenant)
    token = await new_link(client, tenant, bidder)

    assert (await client.get(f"/submit/{token}")).status_code == 200
    assert (await submit(client, token, "technical", pdf_file())).status_code == 201
    # A stray or bad Authorization header changes nothing on the public route.
    junk = {"Authorization": "Bearer not-a-jwt"}
    assert (await client.get(f"/submit/{token}", headers=junk)).status_code == 200

    app = create_app()
    from tests.tenders.test_api import _effective_routes

    routes = _effective_routes(app.routes)
    public = [r for r in routes if r.path.startswith("/submit")]
    assert sorted((sorted(r.methods), r.path) for r in public) == [
        (["GET"], "/submit/{token}"),
        (["POST"], "/submit/{token}"),
    ]

    def needs_user(dependant: Any) -> bool:
        return getattr(dependant.call, "__name__", "") == "current_user" or any(
            needs_user(d) for d in dependant.dependencies
        )

    open_paths = {"/health", "/submit/{token}"}
    unguarded = sorted(
        r.path for r in routes if r.path not in open_paths and not needs_user(r.dependant)
    )
    assert unguarded == []
    tender_paths = [
        r
        for r in routes
        if r.path.startswith(
            ("/tenders", "/bidders", "/bids", "/findings", "/plugs", "/envelope-files")
        )
    ]
    assert len(tender_paths) > 25
    for route in tender_paths:
        path = route.path
        for name in route.param_convertors:
            path = path.replace("{" + name + "}", str(uuid.uuid4()))
        for method in route.methods:
            r = await client.request(method, path)
            assert r.status_code == 401, (method, route.path, r.status_code)


async def test_files_are_checked_by_content_and_size(
    client: httpx.AsyncClient,
    clean: list[uuid.UUID],
    owner_engine: AsyncEngine,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = clean[0]
    _, [bidder] = await tender_with_bidders(client, tenant)
    token = await new_link(client, tenant, bidder)

    cases = [
        ("technical", ("renamed.pdf", b"MZ\x90\x00 not a pdf", "application/pdf"), 415),
        ("technical", ("bid.xlsx", bid_xlsx(), XLSX), 415),  # the technical envelope: PDFs
        ("commercial", ("fake.xlsx", b"PK\x03\x04 broken zip", XLSX), 415),
        ("commercial", ("latin1.csv", "Qty;Rate\n1;caf\xe9\n".encode("latin-1"), "text/csv"), 415),
        ("commercial", ("rates.csv", "البند,الوصف\n1,خرسانة\n".encode(), "text/csv"), 201),
        ("commercial", ("letter.pdf", PDF, "text/plain"), 201),  # the content decides
    ]
    for envelope, file, status in cases:
        r = await submit(client, token, envelope, {"file": file})
        assert r.status_code == status, (file[0], r.text)
    stored = await rows(
        owner_engine,
        "select filename, content_type from bid_envelope_files where tenant_id = :t "
        "order by received_at, filename",
        t=tenant,
    )
    assert sorted((s.filename, s.content_type) for s in stored) == [
        ("letter.pdf", "application/pdf"),
        ("rates.csv", "text/csv"),
    ]

    monkeypatch.setattr(submission, "MAX_FILE_BYTES", 100)
    big = await submit(client, token, "technical", pdf_file(data=PDF + b"x" * 200))
    assert (big.status_code, big.json()["code"]) == (413, "too_large")

    async def chunks() -> AsyncIterator[bytes]:  # streamed: no Content-Length
        yield b"x"

    no_length = await client.post(
        f"/submit/{token}", content=chunks(), headers={"Content-Type": "multipart/form-data"}
    )
    assert (no_length.status_code, no_length.json()["code"]) == (411, "length_required")
    codes = [e.data["code"] for e in await audit(owner_engine, tenant, "tender.envelope_refused")]
    assert codes == ["wrong_file_type"] * 4 + ["too_large"]


async def test_a_company_without_the_module_gets_the_same_404(
    client: httpx.AsyncClient,
    clean: list[uuid.UUID],
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = clean[0]
    _, [bidder] = await tender_with_bidders(client, tenant)
    token = await new_link(client, tenant, bidder)
    assert (await client.get(f"/submit/{token}")).status_code == 200

    licensed = state.load_entitlements

    async def without_tenders(session: Any, tenant_id: uuid.UUID) -> state.Entitlements:
        entitlements = await licensed(session, tenant_id)
        return replace(entitlements, licensed=entitlements.licensed - {"tender_analysis"})

    monkeypatch.setattr(state, "load_entitlements", without_tenders)
    for response in (
        await client.get(f"/submit/{token}"),
        await submit(client, token, "technical", pdf_file()),
    ):
        assert response.status_code == 404
        assert response.json() == {
            "detail": "This submission link is not valid.",
            "code": "not_found",
        }
