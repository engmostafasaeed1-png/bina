"""Decided is final (rulings R15 and R22): an awarded or cancelled tender refuses every change
with 409 ``tender_decided``; reads still work. The status moves draft -> issued -> evaluating ->
awarded or cancelled, forward only, and cancelled is terminal (409 ``bad_transition``)."""

import uuid
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.tenders import submission
from app.tenders.models import BoqItem, RateLibraryItem, TenderMatchProposal
from tests.documents.conftest import oidc_patched, store, tenants
from tests.tenders.test_ai_jobs import ai_tenants
from tests.tenders.test_api import CM, bearer, new_tender, upload
from tests.tenders.test_pdf_extract import extract, pdf_upload
from tests.tenders.test_submission import (
    DEADLINE,
    NOW,
    XLSX,
    bid_xlsx,
    client,
    new_link,
    tender_with_bidders,
)

__all__ = ["ai_tenants", "client", "oidc_patched", "store", "tenants"]

pytestmark = pytest.mark.usefixtures("oidc_patched")


async def test_a_decided_tender_refuses_every_change(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(submission, "now", lambda: NOW)
    tenant = ai_tenants[0]
    cm = bearer(tenant, CM)
    tid, [winner, other] = await tender_with_bidders(client, tenant, "Winner Co", "Other Co")
    imported = await client.post(
        f"/bidders/{winner}/bid", files={"file": ("bid.xlsx", bid_xlsx(), XLSX)}, headers=cm
    )
    assert imported.status_code == 200, imported.text
    draft, _ = await extract(client, owner_engine, store, tenant, tid, other)
    await new_link(client, tenant, other)
    async with tenant_session(tenant) as session:
        item_id = (
            await session.execute(
                select(BoqItem.id).where(BoqItem.tender_id == uuid.UUID(tid)).limit(1)
            )
        ).scalar_one()
        entry = RateLibraryItem(
            id=uuid.uuid4(),
            tenant_id=tenant,
            description="Benchmark",
            rate=Decimal(1),
            source="market",
        )
        session.add(entry)
        await session.flush()
        proposal = TenderMatchProposal(
            id=uuid.uuid4(),
            tenant_id=tenant,
            tender_id=uuid.UUID(tid),
            boq_item_id=item_id,
            library_item_id=entry.id,
            confidence="high",
        )
        session.add(proposal)
    awarded = await client.patch(
        f"/tenders/{tid}", json={"status": "awarded", "awarded_bidder_id": winner}, headers=cm
    )
    assert awarded.status_code == 200, awarded.text
    weight = awarded.json()["commercial_weight"]

    actions: list[tuple[str, str, dict[str, Any]]] = [
        ("POST", f"/bidders/{winner}/bid", {"files": upload(bid_xlsx(), "bid.xlsx")}),
        ("POST", f"/bidders/{other}/bid-pdf", {"files": pdf_upload()}),
        ("POST", f"/extraction-drafts/{draft['id']}/confirm", {}),
        ("PATCH", f"/tenders/{tid}", {"json": {"commercial_weight": "50"}}),
        ("PATCH", f"/tenders/{tid}", {"json": {"currency": "USD"}}),
        ("PATCH", f"/tenders/{tid}", {"json": {"rank_basis": "normalised"}}),
        ("PATCH", f"/bidders/{winner}", {"json": {"technical_score": "80"}}),
        ("POST", f"/tenders/{tid}/envelopes/technical/open", {}),
        ("POST", f"/tenders/{tid}/levelling/run", {}),
        ("POST", f"/tenders/{tid}/bidders", {"json": {"name": "Late Co"}}),
        ("POST", f"/match-proposals/{proposal.id}/accept", {}),
        ("POST", f"/match-proposals/{proposal.id}/dismiss", {}),
        ("POST", f"/tenders/{tid}/envelopes/commercial/open", {"json": {}}),
        ("POST", f"/bidders/{winner}/submission-link", {}),  # issue
        ("POST", f"/bidders/{other}/submission-link", {}),  # rotate
        ("DELETE", f"/bidders/{other}/submission-link", {}),  # revoke
        (
            "PUT",
            f"/tenders/{tid}/submission-deadline",
            {"json": {"deadline": DEADLINE.replace(day=20).isoformat()}},
        ),
    ]
    for status in ("awarded", "cancelled"):
        if status == "cancelled":
            cancelled = await client.patch(
                f"/tenders/{tid}", json={"status": "cancelled"}, headers=cm
            )
            assert cancelled.status_code == 200, cancelled.text
        for method, path, kwargs in actions:
            r = await client.request(method, path, headers=cm, **kwargs)
            assert (r.status_code, r.json().get("code")) == (409, "tender_decided"), (
                status,
                method,
                path,
                r.text,
            )
            assert r.json()["detail"] == (
                "This tender has been decided, so it can no longer be changed."
            )
        # Sending what the tender already has, or a new title, changes no decision.
        same = await client.patch(
            f"/tenders/{tid}", json={"commercial_weight": weight, "title": "Renamed"}, headers=cm
        )
        assert same.status_code == 200, same.text
        # Reads still work.
        for path in (
            f"/tenders/{tid}",
            f"/tenders/{tid}/boq",
            f"/tenders/{tid}/submissions",
            f"/tenders/{tid}/levelling",
            f"/tenders/{tid}/findings",
            f"/tenders/{tid}/extraction-drafts",
            f"/tenders/{tid}/plugs",
        ):
            assert (await client.get(path, headers=cm)).status_code == 200, path

    async with owner_engine.connect() as conn:
        drafts = (
            await conn.execute(
                text("select status from bid_extraction_drafts where id = :d"), {"d": draft["id"]}
            )
        ).scalar_one()
        links = (
            await conn.execute(
                text(
                    "select count(*) from bidder_submission_tokens "
                    "where bidder_id = :b and revoked_at is null"
                ),
                {"b": other},
            )
        ).scalar_one()
    assert (drafts, links) == ("draft", 1)


async def test_status_moves_forward_and_cancelled_is_terminal(
    client: httpx.AsyncClient, ai_tenants: list[uuid.UUID]
) -> None:
    tenant = ai_tenants[0]
    cm = bearer(tenant, CM)
    tid = await new_tender(client, tenant)

    async def move(status: str) -> httpx.Response:
        return await client.patch(f"/tenders/{tid}", json={"status": status}, headers=cm)

    assert (await move("evaluating")).status_code == 200  # a step may be skipped
    assert (await move("evaluating")).status_code == 200  # the same status changes nothing
    for back in ("issued", "draft"):
        r = await move(back)
        assert (r.status_code, r.json()["code"]) == (409, "bad_transition"), back
        assert "cancelled one stays cancelled" in r.json()["detail"]
    assert (await move("cancelled")).status_code == 200
    for again in ("draft", "issued", "evaluating"):
        r = await move(again)
        assert (r.status_code, r.json()["code"]) == (409, "bad_transition"), again
    award = await client.patch(
        f"/tenders/{tid}",
        json={"status": "awarded", "awarded_bidder_id": str(uuid.uuid4())},
        headers=cm,
    )
    assert (award.status_code, award.json()["code"]) == (409, "tender_cancelled")
    assert (await move("cancelled")).status_code == 200
