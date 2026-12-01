"""Sealed bid submission: secret links, the public upload route, the deadline, the sealed
envelopes and their opening (``app.tenders.submission`` and the tender API)."""

import asyncio
import hashlib
import ipaddress
import logging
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
from starlette.requests import Request

from app.config import Settings, get_settings
from app.db import tenant_session
from app.documents.router import get_object_store
from app.documents.storage import ObjectStore
from app.licensing import state
from app.main import create_app
from app.tenders import submission
from tests.documents.conftest import oidc_patched, store
from tests.documents.test_intake import blank_pdf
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
        await conn.execute(
            text("delete from jobs where tenant_id = any(:ids)"), {"ids": tender_tenants}
        )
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
        "a/b",
        "a/b/c",
        "",
    ]
    answers = set()
    for candidate in bad:
        for response in (
            await client.get(f"/submit/{candidate}"),
            await submit(client, candidate, "technical", pdf_file()),
            await client.get("/submit", headers={"X-Submission-Token": candidate}),
            await client.post(
                "/submit",
                data={"envelope": "technical"},
                files=pdf_file(),
                headers={"X-Submission-Token": candidate},
            ),
        ):
            assert response.status_code == 404, (candidate, response.text)
            answers.add(response.text)
    assert (await client.get("/submit")).text in answers  # no token at all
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
    monkeypatch.setattr(submission, "VALID_TOKEN_LIMIT", 3)
    monkeypatch.setattr(submission, "TOKEN_LIMIT", 2)
    monkeypatch.setattr(submission, "IP_LIMIT", 3)

    # A valid token has its own generous ceiling.
    for _ in range(3):
        assert (await client.get(f"/submit/{token}")).status_code == 200
    limited = await client.get(f"/submit/{token}")
    assert limited.status_code == 429
    assert limited.json()["code"] == "rate_limited"
    assert int(limited.headers["retry-after"]) > 0
    assert (await submit(client, token, "technical", pdf_file())).status_code == 429

    # Guessing tokens from one address hits the address limit (only failures count); a forged
    # X-Forwarded-For does not help (no trusted proxy is set).
    answers = [
        (await client.get(f"/submit/guess{i}", headers={"X-Forwarded-For": f"10.0.0.{i}"}))
        for i in range(5)
    ]
    assert [a.status_code for a in answers] == [404, 404, 404, 429, 429]

    # The next window starts afresh.
    clock.value = NOW + timedelta(seconds=submission.WINDOW_SECONDS)
    assert (await client.get(f"/submit/{token}")).status_code == 200

    # Retrying one bad (here: revoked) token hits the token limit before the address limit.
    r = await client.delete(f"/bidders/{bidder}/submission-link", headers=bearer(tenant, CM))
    assert r.status_code in (200, 204), r.text
    codes = [(await client.get(f"/submit/{token}")).status_code for _ in range(3)]
    assert codes == [404, 404, 429]

    # Behind a trusted proxy, the address is the one the proxy saw.
    clock.value = NOW + timedelta(seconds=2 * submission.WINDOW_SECONDS)
    monkeypatch.setattr(
        submission, "trusted_proxies", lambda: (ipaddress.ip_network("127.0.0.0/8"),)
    )
    for i in range(3):
        r = await client.get(f"/submit/guess{i}", headers={"X-Forwarded-For": "203.0.113.9"})
        assert r.status_code == 404
    r = await client.get("/submit/guess", headers={"X-Forwarded-For": "203.0.113.9"})
    assert r.status_code == 429
    r = await client.get("/submit/guess", headers={"X-Forwarded-For": "203.0.113.10"})
    assert r.status_code == 404


async def test_concurrent_guesses_cannot_slip_past_the_address_limit(
    client: httpx.AsyncClient,
    clean: list[uuid.UUID],
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each lookup is counted before it runs, so a burst sent at once gets exactly the limit."""
    tenant = clean[0]
    _, [bidder] = await tender_with_bidders(client, tenant)
    token = await new_link(client, tenant, bidder)
    monkeypatch.setattr(submission, "IP_LIMIT", 4)
    answers = await asyncio.gather(*(client.get(f"/submit/guess{i}") for i in range(12)))
    codes = sorted(a.status_code for a in answers)
    assert codes == [404] * 4 + [429] * 8
    # A valid token's lookups are handed back, so they never use up the address's budget.
    monkeypatch.setattr(submission, "IP_LIMIT", 100)
    clock.value = NOW + timedelta(seconds=submission.WINDOW_SECONDS)
    for _ in range(5):
        assert (await client.get(f"/submit/{token}")).status_code == 200
    monkeypatch.setattr(submission, "IP_LIMIT", 2)
    codes = [(await client.get(f"/submit/guess{i}")).status_code for i in range(3)]
    assert codes == [404, 404, 429]


async def test_a_valid_bidder_uploading_its_files_is_never_throttled(
    client: httpx.AsyncClient,
    clean: list[uuid.UUID],
    clock: Clock,
) -> None:
    """With the real limits: 40 uploads (20 per envelope) and page loads in one window."""
    tenant = clean[0]
    _, [bidder] = await tender_with_bidders(client, tenant)
    token = await new_link(client, tenant, bidder)
    header = {"X-Submission-Token": token}
    assert (await client.get("/submit", headers=header)).status_code == 200
    for i in range(submission.MAX_FILES):
        for envelope in ("technical", "commercial"):
            r = await client.post(
                "/submit",
                data={"envelope": envelope},
                files=pdf_file(f"{envelope}-{i}.pdf", PDF + str(i).encode()),
                headers=header,
            )
            assert r.status_code == 201, (i, envelope, r.text)
        assert (await client.get("/submit", headers=header)).status_code == 200
    page = await client.get("/submit", headers=header)
    assert page.status_code == 200
    assert len(page.json()["receipts"]) == 2 * submission.MAX_FILES
    # An invalid-token flood from the same address is still throttled.
    codes = [
        (await client.get(f"/submit/guess{i}")).status_code for i in range(submission.IP_LIMIT + 1)
    ]
    assert codes[: submission.IP_LIMIT] == [404] * submission.IP_LIMIT
    assert codes[-1] == 429


def test_a_placeholder_rate_key_warns_in_dev_and_refuses_a_release(
    proxies: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    proxies("172.30.241.10", submission.RATE_KEY_PLACEHOLDER)
    monkeypatch.setattr(submission, "is_dev_build", lambda: True)
    with caplog.at_level(logging.WARNING, logger="app.tenders.submission"):
        warnings = submission.warn_if_unconfigured()
    assert len(warnings) == 1 and "placeholder" in warnings[0]
    monkeypatch.setattr(submission, "is_dev_build", lambda: False)
    with pytest.raises(RuntimeError, match="BINA_SUBMISSION_RATE_KEY"):
        submission.warn_if_unconfigured()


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
        (["GET"], "/submit"),
        (["GET"], "/submit/{token:path}"),
        (["POST"], "/submit"),
        (["POST"], "/submit/{token:path}"),
    ]

    def needs_user(dependant: Any) -> bool:
        return getattr(dependant.call, "__name__", "") == "current_user" or any(
            needs_user(d) for d in dependant.dependencies
        )

    open_paths = {"/health", "/health/ready", "/submit", "/submit/{token:path}"}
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


# --- review round: proxies, the rate key, the token in logs, the deadline, the letter -----


def _request(peer: str, forwarded: str | None = None) -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded is not None else []
    return Request({"type": "http", "client": (peer, 1234), "headers": headers})


@pytest.fixture
def proxies(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Set BINA_TRUSTED_PROXIES (and the rate key) for one test, through the real settings."""

    def set_to(value: str, rate_key: str = "") -> None:
        monkeypatch.setenv("BINA_TRUSTED_PROXIES", value)
        monkeypatch.setenv("BINA_SUBMISSION_RATE_KEY", rate_key)
        get_settings.cache_clear()

    yield set_to
    get_settings.cache_clear()


def test_trusted_proxies_match_addresses_and_networks(proxies: Any) -> None:
    proxies("172.30.241.10, 10.0.0.0/8, fd00:1::/48")
    # A trusted peer: the last X-Forwarded-For entry (the one the proxy added) is the caller.
    assert submission.client_ip(_request("172.30.241.10", "6.6.6.6, 203.0.113.7")) == (
        "203.0.113.7"
    )
    assert submission.client_ip(_request("10.9.8.7", "198.51.100.4")) == "198.51.100.4"
    assert submission.client_ip(_request("fd00:1::5", "2001:db8::1")) == "2001:db8::1"
    # An untrusted peer is keyed by its own address, whatever it claims.
    assert submission.client_ip(_request("172.30.241.11", "198.51.100.4")) == "172.30.241.11"
    assert submission.client_ip(_request("192.0.2.1", "198.51.100.4")) == "192.0.2.1"
    # Two proxies in a row: walk from the right past every trusted hop; what the client wrote
    # itself (leftmost) is never believed over the hop that saw it.
    two_hops = "6.6.6.6, 198.51.100.9, 10.1.1.1"
    assert submission.client_ip(_request("172.30.241.10", two_hops)) == "198.51.100.9"
    assert submission.client_ip(_request("172.30.241.10", "10.2.2.2")) == "10.2.2.2"
    assert submission.client_ip(_request("172.30.241.10", "x, 10.2.2.2")) == "10.2.2.2"
    # A trusted peer with no usable header: the peer.
    assert submission.client_ip(_request("10.0.0.1", "not-an-ip")) == "10.0.0.1"
    assert submission.client_ip(_request("10.0.0.1")) == "10.0.0.1"
    # IPv6 callers count per /64.
    assert submission.address_bucket("2001:db8:1:2:aaaa::1") == "2001:db8:1:2::/64"
    assert submission.address_bucket("2001:db8:1:2:ffff::9") == "2001:db8:1:2::/64"
    assert submission.address_bucket("::ffff:192.0.2.1") == "192.0.2.1"
    assert submission.address_bucket("192.0.2.1") == "192.0.2.1"

    with pytest.raises(ValueError, match="BINA_TRUSTED_PROXIES"):
        Settings(trusted_proxies="caddy")  # type: ignore[call-arg]


def test_startup_warns_when_the_route_is_unprotected(
    proxies: Any, caplog: pytest.LogCaptureFixture
) -> None:
    proxies("", "")
    with caplog.at_level(logging.WARNING, logger="app.tenders.submission"):
        warnings = submission.warn_if_unconfigured()
    assert len(warnings) == 2
    assert "BINA_TRUSTED_PROXIES is empty" in caplog.text
    assert "BINA_SUBMISSION_RATE_KEY is empty" in caplog.text
    caplog.clear()
    proxies("172.30.241.10", "a-long-random-rate-key-value")
    with caplog.at_level(logging.WARNING, logger="app.tenders.submission"):
        assert submission.warn_if_unconfigured() == []
    assert "a-long-random-rate-key-value" not in caplog.text


def test_rate_keys_are_an_hmac_under_the_server_key(proxies: Any) -> None:
    proxies("", "first-key")
    first = submission._hashed("ip", b"203.0.113.7")
    assert first == submission._hashed("ip", b"203.0.113.7")
    assert hashlib.sha256(b"203.0.113.7").hexdigest() not in first
    proxies("", "second-key")
    assert submission._hashed("ip", b"203.0.113.7") != first


async def test_a_trusted_proxy_gives_each_caller_its_own_count(
    client: httpx.AsyncClient,
    clean: list[uuid.UUID],
    clock: Clock,
    proxies: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proxies("127.0.0.0/8")  # the test client's peer is 127.0.0.1: the proxy
    monkeypatch.setattr(submission, "IP_LIMIT", 2)
    first = {"X-Forwarded-For": "203.0.113.1"}
    second = {"X-Forwarded-For": "203.0.113.2"}
    assert [(await client.get("/submit/x", headers=first)).status_code for _ in range(3)] == [
        404,
        404,
        429,
    ]
    # Another caller behind the same proxy is not locked out.
    assert (await client.get("/submit/x", headers=second)).status_code == 404
    # IPv6 callers in one /64 share a count.
    a = {"X-Forwarded-For": "2001:db8:5:6::1"}
    b = {"X-Forwarded-For": "2001:db8:5:6:ffff::2"}
    assert (await client.get("/submit/x", headers=a)).status_code == 404
    assert (await client.get("/submit/x", headers=b)).status_code == 404
    assert (await client.get("/submit/x", headers=a)).status_code == 429


async def test_the_token_reaches_no_log_record(
    client: httpx.AsyncClient,
    clean: list[uuid.UUID],
    clock: Clock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    tenant = clean[0]
    _, [bidder] = await tender_with_bidders(client, tenant)
    token = await new_link(client, tenant, bidder)

    with caplog.at_level(logging.DEBUG):
        # The page sends the token in a header: no path carries it.
        page = await client.get("/submit", headers={"X-Submission-Token": token})
        assert page.status_code == 200
        assert page.json()["title"] == "Main works"
        sent = await client.post(
            "/submit",
            data={"envelope": "technical"},
            files=pdf_file(),
            headers={"X-Submission-Token": token},
        )
        assert sent.status_code == 201, sent.text
        assert (await client.get(f"/submit/{token}")).status_code == 200  # the path still works
        # What uvicorn logs for a request, through its own logger and the app's filter.
        create_app()
        logging.getLogger("uvicorn.access").info(
            '%s - "%s %s HTTP/%s" %d', "203.0.113.7:5000", "GET", f"/submit/{token}", "1.1", 200
        )
        logging.getLogger("uvicorn.access").info(
            '%s - "%s %s HTTP/%s" %d', "203.0.113.7:5000", "GET", f"/submit/{token}?x=1", "1.1", 404
        )
    # The test client's own request log (logger "httpx") is the caller's side, not the server's.
    messages = [r.getMessage() for r in caplog.records if r.name != "httpx"]
    assert [r for r in caplog.records if r.name.startswith(("app", "uvicorn", "sqlalchemy"))]
    assert not [m for m in messages if token in m]
    assert sum('"GET /submit/*** HTTP/1.1"' in m for m in messages) == 1
    assert sum('"GET /submit/***?x=1 HTTP/1.1"' in m for m in messages) == 1


async def test_the_deadline_cannot_be_brought_forward_once_bids_are_in(
    client: httpx.AsyncClient,
    clean: list[uuid.UUID],
    owner_engine: AsyncEngine,
    clock: Clock,
) -> None:
    tenant = clean[0]
    tid, [bidder] = await tender_with_bidders(client, tenant)
    url = f"/tenders/{tid}/submission-deadline"

    def put(deadline: datetime | None) -> Any:
        body = {"deadline": deadline.isoformat() if deadline else None}
        return client.put(url, json=body, headers=bearer(tenant, CM))

    for past in (NOW, NOW - timedelta(days=1)):
        r = await put(past)
        assert (r.status_code, r.json()["code"]) == (422, "deadline_past")
    # Before any upload, the editor may still bring it forward or clear it.
    assert (await put(DEADLINE - timedelta(days=1))).status_code == 200
    assert (await put(DEADLINE)).status_code == 200

    token = await new_link(client, tenant, bidder)
    assert (await submit(client, token, "technical", pdf_file())).status_code == 201
    for earlier in (DEADLINE - timedelta(hours=1), None):
        r = await put(earlier)
        assert (r.status_code, r.json()["code"]) == (409, "deadline_locked"), earlier
    later = DEADLINE + timedelta(days=2)
    r = await put(later)
    assert r.status_code == 200
    assert datetime.fromisoformat(r.json()["submission_deadline"]) == later
    events = await audit(owner_engine, tenant, "tender.submission_deadline_set")
    assert (events[-1].data["previous"], events[-1].data["deadline"]) == (
        DEADLINE.isoformat(),
        later.isoformat(),
    )
    # So the envelopes still cannot be opened early.
    clock.value = DEADLINE + timedelta(hours=1)
    early = await client.post(
        f"/tenders/{tid}/envelopes/technical/open", headers=bearer(tenant, CM)
    )
    assert early.json()["code"] == "before_deadline"


async def test_opening_the_commercial_envelope_files_its_letter(
    client: httpx.AsyncClient,
    clean: list[uuid.UUID],
    owner_engine: AsyncEngine,
    clock: Clock,
) -> None:
    tenant = clean[0]
    tid, [first, second, third] = await tender_with_bidders(
        client, tenant, "First Co", "Second Co", "Third Co"
    )
    letter = blank_pdf(2)
    for bidder, pdf in ((first, letter), (second, letter), (third, PDF)):
        token = await new_link(client, tenant, bidder)
        r = await submit(client, token, "commercial", {"file": ("bid.xlsx", bid_xlsx(), XLSX)})
        assert r.status_code == 201
        r = await submit(client, token, "commercial", pdf_file("letter.pdf", pdf))
        assert r.status_code == 201
        r = await client.patch(
            f"/bidders/{bidder}", json={"technical_score": "70"}, headers=bearer(tenant, CM)
        )
        assert r.status_code == 200
    clock.value = DEADLINE + timedelta(hours=1)
    r = await client.post(f"/tenders/{tid}/envelopes/technical/open", headers=bearer(tenant, CM))
    assert r.status_code == 200
    r = await client.post(
        f"/tenders/{tid}/envelopes/commercial/open", json={}, headers=bearer(tenant, CM)
    )
    assert r.status_code == 200, r.text
    imports = {i["bidder_id"]: i for i in r.json()["imports"]}

    filed = imports[first]["letter_document_id"]
    assert filed is not None and imports[first]["letter_code"] is None
    # The same file from another bidder is the same document; an unreadable PDF is not filed.
    assert imports[second]["letter_document_id"] == filed
    assert (imports[third]["letter_document_id"], imports[third]["letter_code"]) == (
        None,
        "not_pdf",
    )
    assert all(i["result"]["matched"] == 2 for i in imports.values())
    documents = await rows(
        owner_engine, "select id, kind, title from documents where tenant_id = :t", t=tenant
    )
    assert [(str(d.id), d.kind, d.title) for d in documents] == [
        (filed, "tender", "First Co: covering letter (Main works)")
    ]
    bids = await rows(
        owner_engine,
        "select bidder_id, letter_document_id from bids where tenant_id = :t",
        t=tenant,
    )
    assert {str(b.bidder_id): b.letter_document_id and str(b.letter_document_id) for b in bids} == {
        first: filed,
        second: filed,
        third: None,
    }
    # "Analyse bid" now has its letter.
    [bid_id] = [
        b.id
        for b in await rows(
            owner_engine, "select id from bids where bidder_id = :b", b=uuid.UUID(first)
        )
    ]
    analyse = await client.post(f"/bids/{bid_id}/analyse", headers=bearer(tenant, CM))
    assert analyse.status_code == 202, analyse.text
    assert len(await audit(owner_engine, tenant, "tender.letter_filed")) == 1


async def test_a_reimport_without_the_letter_field_keeps_the_letter(
    client: httpx.AsyncClient,
    clean: list[uuid.UUID],
    owner_engine: AsyncEngine,
    clock: Clock,
) -> None:
    tenant = clean[0]
    tid, [bidder] = await tender_with_bidders(client, tenant, "First Co")
    token = await new_link(client, tenant, bidder)
    r = await submit(client, token, "commercial", {"file": ("bid.xlsx", bid_xlsx(), XLSX)})
    assert r.status_code == 201
    r = await submit(client, token, "commercial", pdf_file("letter.pdf", blank_pdf(2)))
    assert r.status_code == 201
    r = await client.patch(
        f"/bidders/{bidder}", json={"technical_score": "70"}, headers=bearer(tenant, CM)
    )
    assert r.status_code == 200
    clock.value = DEADLINE + timedelta(hours=1)
    r = await client.post(f"/tenders/{tid}/envelopes/technical/open", headers=bearer(tenant, CM))
    assert r.status_code == 200
    r = await client.post(
        f"/tenders/{tid}/envelopes/commercial/open", json={}, headers=bearer(tenant, CM)
    )
    assert r.status_code == 200, r.text
    [opened] = r.json()["imports"]
    filed = opened["letter_document_id"]
    assert filed is not None

    async def bid_row() -> Any:
        [row] = await rows(
            owner_engine,
            "select id, letter_document_id, submitted_on from bids where bidder_id = :b",
            b=uuid.UUID(bidder),
        )
        return row

    before = await bid_row()
    assert before.submitted_on is not None
    # The spreadsheet again, without the letter or date fields: both stay.
    r = await client.post(
        f"/bidders/{bidder}/bid", files=upload(bid_xlsx(), "bid.xlsx"), headers=bearer(tenant, CM)
    )
    assert r.status_code == 200, r.text
    after = await bid_row()
    assert (str(after.letter_document_id), after.submitted_on) == (filed, before.submitted_on)
    analyse = await client.post(f"/bids/{after.id}/analyse", headers=bearer(tenant, CM))
    assert analyse.status_code == 202, analyse.text

    # A field sent as the explicit marker "none" clears it; a malformed one is refused.
    r = await client.post(
        f"/bidders/{bidder}/bid",
        files=upload(bid_xlsx(), "bid.xlsx"),
        data={"letter_document_id": "none", "submitted_on": "none"},
        headers=bearer(tenant, CM),
    )
    assert r.status_code == 200, r.text
    cleared = await bid_row()
    assert (cleared.letter_document_id, cleared.submitted_on) == (None, None)
    r = await client.post(
        f"/bidders/{bidder}/bid",
        files=upload(bid_xlsx(), "bid.xlsx"),
        data={"letter_document_id": "not-a-uuid"},
        headers=bearer(tenant, CM),
    )
    assert r.status_code == 422


async def test_a_letter_without_a_bid_says_why_it_was_not_filed(
    client: httpx.AsyncClient,
    clean: list[uuid.UUID],
    owner_engine: AsyncEngine,
    clock: Clock,
) -> None:
    tenant = clean[0]
    tid, [only_letter, bad_sheet] = await tender_with_bidders(
        client, tenant, "Letter Only Co", "Bad Sheet Co"
    )
    for bidder in (only_letter, bad_sheet):
        token = await new_link(client, tenant, bidder)
        sent = await submit(client, token, "commercial", pdf_file("l.pdf", blank_pdf(1)))
        assert sent.status_code == 201
        score = {"technical_score": "60"}
        await client.patch(f"/bidders/{bidder}", json=score, headers=bearer(tenant, CM))
    sheet = b"Item,Colour\n1,blue\n"  # a CSV, but no BOQ columns: the import refuses it
    r = await submit(client, token, "commercial", {"file": ("bid.csv", sheet, "text/csv")})
    assert r.status_code == 201
    clock.value = DEADLINE + timedelta(hours=1)
    await client.post(f"/tenders/{tid}/envelopes/technical/open", headers=bearer(tenant, CM))
    r = await client.post(
        f"/tenders/{tid}/envelopes/commercial/open", json={}, headers=bearer(tenant, CM)
    )
    assert r.status_code == 200, r.text
    imports = {i["bidder_id"]: i for i in r.json()["imports"]}
    assert (imports[only_letter]["code"], imports[only_letter]["letter_code"]) == (
        "no_priced_bid",
        "no_bid",
    )
    assert imports[bad_sheet]["code"] is not None
    assert imports[bad_sheet]["letter_code"] == "no_bid"
    assert all(i["letter_document_id"] is None for i in imports.values())
    assert await rows(owner_engine, "select 1 from documents where tenant_id = :t", t=tenant) == []


async def test_the_submissions_view_names_the_company_time_zone(
    client: httpx.AsyncClient, clean: list[uuid.UUID], clock: Clock
) -> None:
    """The deadline is entered and shown in the company's work zone (default Asia/Riyadh)."""
    tenant = clean[0]
    tid, _ = await tender_with_bidders(client, tenant)
    r = await client.get(f"/tenders/{tid}/submissions", headers=bearer(tenant, CM))
    assert r.status_code == 200, r.text
    assert r.json()["timezone"] == "Asia/Riyadh"
