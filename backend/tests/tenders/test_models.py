"""The tender analysis tables (migration 0034): round trip, enum checks and tenant isolation."""

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import func, null, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.documents.models import Document
from app.projects.models import Project
from app.tenders.models import (
    Bid,
    Bidder,
    BidRate,
    BoqItem,
    RateLibraryItem,
    Tender,
    TenderAiRun,
    TenderDocument,
    TenderFinding,
    TenderMatchProposal,
)

TABLES = (
    "tenders",
    "tender_documents",
    "boq_items",
    "bidders",
    "bids",
    "bid_rates",
    "tender_findings",
    "rate_library_items",
    "tender_match_proposals",
    "tender_ai_runs",
)


@dataclass
class Seeded:
    tender_id: uuid.UUID
    items: list[uuid.UUID]
    bidders: list[uuid.UUID]
    bids: list[uuid.UUID]
    library_id: uuid.UUID
    document_id: uuid.UUID


async def seed(tenant: uuid.UUID) -> Seeded:
    """A tender with a document, two BOQ items, two bidders with bids and rates, a finding,
    a library item, a match proposal and an AI run, written through the runtime role."""
    project_id, tender_id, document_id, library_id = (uuid.uuid4() for _ in range(4))
    items = [uuid.uuid4(), uuid.uuid4()]
    bidders = [uuid.uuid4(), uuid.uuid4()]
    bids = [uuid.uuid4(), uuid.uuid4()]
    async with tenant_session(tenant) as session:
        session.add(
            Project(id=project_id, tenant_id=tenant, name="Tower", code="TWR", created_by="u")
        )
        session.add(
            Document(
                id=document_id,
                tenant_id=tenant,
                title="Tender documents",
                kind="other",
                storage_key=f"{tenant}/{document_id}.pdf",
                sha256=document_id.hex * 2,
                size_bytes=1,
                page_count=10,
                has_text_layer=True,
                uploaded_by="u",
            )
        )
        session.add(
            RateLibraryItem(
                id=library_id,
                tenant_id=tenant,
                code="C-30",
                description="Concrete C30 in slabs",
                unit="m3",
                rate=Decimal("420.5"),
                currency="SAR",
                source="market",
                source_ref="prices-2026.xlsx",
                as_of=date(2026, 10, 1),
                region="Riyadh",
            )
        )
        await session.flush()
        session.add(
            Tender(
                id=tender_id,
                tenant_id=tenant,
                project_id=project_id,
                title="Main works",
                created_by="u",
            )
        )
        await session.flush()
        session.add(
            TenderDocument(
                tenant_id=tenant, tender_id=tender_id, document_id=document_id, role="boq"
            )
        )
        session.add_all(
            [
                BoqItem(
                    id=items[0],
                    tenant_id=tenant,
                    tender_id=tender_id,
                    seq=1,
                    ref="3.1",
                    section="Concrete",
                    description="Concrete C30 in slabs",
                    unit="m3",
                    quantity=Decimal("1250.125"),
                    library_item_id=library_id,
                ),
                BoqItem(
                    id=items[1],
                    tenant_id=tenant,
                    tender_id=tender_id,
                    seq=2,
                    description="Provisional sum",
                ),
            ]
        )
        session.add_all(
            [
                Bidder(id=bidders[0], tenant_id=tenant, tender_id=tender_id, name="Al-Bina Co"),
                Bidder(
                    id=bidders[1],
                    tenant_id=tenant,
                    tender_id=tender_id,
                    name="Wadi Builders",
                    technical_score=Decimal("82.5"),
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                Bid(
                    id=bids[0],
                    tenant_id=tenant,
                    tender_id=tender_id,
                    bidder_id=bidders[0],
                    submitted_on=date(2026, 11, 20),
                    source_filename="albina.xlsx",
                    stated_total=Decimal("525000"),
                    currency="SAR",
                ),
                Bid(id=bids[1], tenant_id=tenant, tender_id=tender_id, bidder_id=bidders[1]),
            ]
        )
        await session.flush()
        session.add_all(
            [
                BidRate(
                    tenant_id=tenant,
                    tender_id=tender_id,
                    bid_id=bids[0],
                    boq_item_id=items[0],
                    rate=Decimal("420"),
                    amount=Decimal("525052.5"),
                    note="incl. formwork",
                ),
                # A missing rate is a row with no rate.
                BidRate(
                    tenant_id=tenant, tender_id=tender_id, bid_id=bids[1], boq_item_id=items[0]
                ),
                TenderFinding(
                    tenant_id=tenant,
                    tender_id=tender_id,
                    bid_id=bids[1],
                    boq_item_id=items[0],
                    kind="missing_rate",
                    severity="high",
                    source="rule",
                    title="No rate for 3.1",
                    figures={"quantity": "1250.125"},
                ),
                TenderMatchProposal(
                    tenant_id=tenant,
                    tender_id=tender_id,
                    boq_item_id=items[1],
                    library_item_id=library_id,
                    confidence="medium",
                ),
                TenderAiRun(
                    tenant_id=tenant,
                    tender_id=tender_id,
                    bid_id=bids[0],
                    kind="bid_analysis",
                    requested_by="u",
                ),
            ]
        )
        await session.flush()
        tender = await session.get(Tender, tender_id)
        assert tender is not None
        tender.awarded_bidder_id = bidders[0]
    return Seeded(tender_id, items, bidders, bids, library_id, document_id)


async def test_a_tender_with_items_bidders_and_rates_round_trips(
    tender_tenants: list[uuid.UUID],
) -> None:
    tenant = tender_tenants[0]
    seeded = await seed(tenant)

    async with tenant_session(tenant) as session:
        tender = await session.get(Tender, seeded.tender_id)
        assert tender is not None
        assert tender.status == "draft"
        assert tender.currency == "SAR"
        assert tender.commercial_weight == Decimal("70.0000")
        assert tender.awarded_bidder_id == seeded.bidders[0]
        assert tender.created_at is not None and tender.updated_at is not None

        link = (
            await session.execute(
                select(TenderDocument).where(TenderDocument.tender_id == seeded.tender_id)
            )
        ).scalar_one()
        assert (link.document_id, link.role) == (seeded.document_id, "boq")

        items = (await session.execute(select(BoqItem).order_by(BoqItem.seq))).scalars().all()
        assert [i.id for i in items] == seeded.items
        assert items[0].quantity == Decimal("1250.1250")
        assert items[0].library_item_id == seeded.library_id
        assert (items[1].quantity, items[1].unit, items[1].ref) == (None, None, None)

        bidders = (await session.execute(select(Bidder).order_by(Bidder.name))).scalars().all()
        assert [b.technical_score for b in bidders] == [None, Decimal("82.5000")]

        bid = await session.get(Bid, seeded.bids[0])
        assert bid is not None
        assert (bid.stated_total, bid.currency, bid.submitted_on) == (
            Decimal("525000.0000"),
            "SAR",
            date(2026, 11, 20),
        )

        rates = (
            await session.execute(
                select(BidRate.bid_id, BidRate.rate, BidRate.amount).order_by(BidRate.rate)
            )
        ).all()
        assert sorted(rates, key=lambda r: r.rate is None) == [
            (seeded.bids[0], Decimal("420.0000"), Decimal("525052.5000")),
            (seeded.bids[1], None, None),
        ]

        finding = (await session.execute(select(TenderFinding))).scalar_one()
        assert (finding.kind, finding.status, finding.figures, finding.citations) == (
            "missing_rate",
            "open",
            {"quantity": "1250.125"},
            [],
        )

        library = await session.get(RateLibraryItem, seeded.library_id)
        assert library is not None
        assert (library.rate, library.source, library.as_of) == (
            Decimal("420.5000"),
            "market",
            date(2026, 10, 1),
        )

        proposal = (await session.execute(select(TenderMatchProposal))).scalar_one()
        assert (proposal.boq_item_id, proposal.status) == (seeded.items[1], "proposed")

    # One bid per bidder, and one rate per (bid, item).
    with pytest.raises(IntegrityError):
        async with tenant_session(tenant) as session:
            session.add(
                Bid(tenant_id=tenant, tender_id=seeded.tender_id, bidder_id=seeded.bidders[0])
            )
    with pytest.raises(IntegrityError):
        async with tenant_session(tenant) as session:
            session.add(
                BidRate(
                    tenant_id=tenant,
                    tender_id=seeded.tender_id,
                    bid_id=seeded.bids[0],
                    boq_item_id=seeded.items[0],
                    rate=Decimal("1"),
                )
            )


async def test_a_bid_cannot_price_another_tenders_item(tender_tenants: list[uuid.UUID]) -> None:
    tenant = tender_tenants[0]
    first, second = await seed(tenant), await seed(tenant)
    with pytest.raises(IntegrityError):
        async with tenant_session(tenant) as session:
            session.add(
                BidRate(
                    tenant_id=tenant,
                    tender_id=first.tender_id,
                    bid_id=first.bids[0],
                    boq_item_id=second.items[1],
                )
            )
    # Nor can a tender be awarded to another tender's bidder.
    with pytest.raises(IntegrityError):
        async with tenant_session(tenant) as session:
            await session.execute(
                text("update tenders set awarded_bidder_id = :b where id = :t"),
                {"b": second.bidders[1], "t": first.tender_id},
            )


@pytest.mark.parametrize(
    ("table", "column", "value"),
    [
        ("tenders", "status", "open"),
        ("tender_findings", "kind", "price"),
        ("tender_findings", "severity", "critical"),
        ("tender_findings", "source", "model"),
        ("tender_findings", "status", "closed"),
        ("tender_documents", "role", "letter"),
        ("rate_library_items", "source", "quote"),
        ("tender_match_proposals", "status", "maybe"),
        ("tender_ai_runs", "status", "waiting"),
        ("tender_ai_runs", "kind", "levelling"),
    ],
)
async def test_enum_checks_refuse_unknown_values(
    tender_tenants: list[uuid.UUID], table: str, column: str, value: str
) -> None:
    tenant = tender_tenants[0]
    await seed(tenant)
    with pytest.raises(IntegrityError, match="check"):
        async with tenant_session(tenant) as session:
            await session.execute(text(f"update {table} set {column} = :v"), {"v": value})


async def test_other_tenant_sees_no_tender_rows(
    tender_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    own, other = tender_tenants
    await seed(own)

    async with owner_engine.connect() as conn:
        flags = (
            await conn.execute(
                text(
                    "select relname, relrowsecurity, relforcerowsecurity from pg_class "
                    "where relname = any(:names) and relkind = 'r'"
                ),
                {"names": list(TABLES)},
            )
        ).all()
    assert sorted(flags) == sorted((name, True, True) for name in TABLES)

    for tenant, expected_nonzero in ((own, True), (other, False)):
        async with tenant_session(tenant) as session:
            for table in TABLES:
                count = (await session.execute(text(f"select count(*) from {table}"))).scalar_one()
                assert (count > 0) is expected_nonzero, (table, tenant == own)
            orm_count = (await session.execute(select(func.count()).select_from(Tender))).scalar()
            assert (orm_count == 1) is expected_nonzero


@pytest.mark.parametrize(
    ("source", "figures", "citations", "constraint"),
    [
        # SQL NULL (the case a plain jsonb_typeof check let through) and JSON null.
        ("rule", null(), [], "tender_findings_rule_figures_check"),
        ("rule", None, [], "tender_findings_rule_figures_check"),
        ("ai", None, [], "tender_findings_ai_citations_check"),
    ],
)
async def test_a_finding_carries_its_figures_or_citations(
    tender_tenants: list[uuid.UUID],
    source: str,
    figures: Any,
    citations: list[dict[str, str]],
    constraint: str,
) -> None:
    tenant = tender_tenants[0]
    seeded = await seed(tenant)
    with pytest.raises(IntegrityError, match=constraint):
        async with tenant_session(tenant) as session:
            session.add(
                TenderFinding(
                    tenant_id=tenant,
                    tender_id=seeded.tender_id,
                    kind="missing_rate" if source == "rule" else "gap",
                    severity="high",
                    source=source,
                    title="No support",
                    figures=figures,
                    citations=citations,
                )
            )
