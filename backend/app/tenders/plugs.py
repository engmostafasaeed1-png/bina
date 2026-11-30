"""Plugs: a reviewer's rate for a bid's missing rate, so bids can be compared like for like.

A plug goes only where the rules see a missing rate: an item with a quantity above 0 that the
bid left blank or priced as text ("Included"). Its rate comes from its basis:

- ``median``: the item's median over the bids that priced it, from ``rules.item_medians`` over
  the same loaded prices the levelling table uses (the caller passes them in);
- ``benchmark``: the item's confirmed benchmark from the rate library
  (``app.tenders.library.benchmark_for``), history or market only: an AI estimate is never one;
- ``manual``: a rate the reviewer types, with a note saying where it comes from.

The server works out a median or benchmark plug's rate; the client sends a rate only for a
manual plug. A plug never changes ``bid_rates``: it counts in the normalised total only, and the
missing-rate finding stays (its figures say ``plugged``). One active plug per bid and item; a
plug is never deleted, only marked removed (``removed_at``, ``removed_by``). When a bid is
imported again and now prices a plugged cell, ``remove_priced_plugs`` removes that plug with
``removed_by = 'system'``. The callers lock the tender row first, so plugs and rules runs on one
tender happen one after the other, and refuse plugs on a decided (awarded or cancelled) tender.
"""

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.tenders import rules
from app.tenders.library import benchmark_for
from app.tenders.models import Bid, BidPlug, BidRate, BoqItem, PlugBasis, Tender

PlugErrorCode = Literal[
    "rate_given",
    "no_quantity",
    "already_plugged",
    "plug_removed",
    "no_median",
    "no_benchmark",
    "plug_rate_not_allowed",
    "plug_needs_rate",
    "plug_needs_note",
]
SYSTEM_USER: Final = "system"
DECIDED_STATUSES: Final = ("awarded", "cancelled")
PLUG_MESSAGES: Final[dict[PlugErrorCode, str]] = {
    "rate_given": "This bid priced the item: only a missing rate can be plugged.",
    "no_quantity": "Only an item with a quantity can be plugged.",
    "already_plugged": "This rate is already plugged. Remove the plug first.",
    "plug_removed": "This plug has already been removed.",
    "no_median": "No bidder priced this item, so it has no median.",
    "no_benchmark": "This item has no confirmed benchmark (history or market).",
    "plug_rate_not_allowed": "The rate of a median or benchmark plug is worked out, not sent.",
    "plug_needs_rate": "Enter the rate for a manual plug.",
    "plug_needs_note": "Say where a manual rate comes from in the note.",
}
PLUG_CONFLICTS: Final[frozenset[PlugErrorCode]] = frozenset(
    {"rate_given", "no_quantity", "already_plugged", "plug_removed", "no_median", "no_benchmark"}
)


class PlugError(Exception):
    def __init__(self, code: PlugErrorCode) -> None:
        super().__init__(code)
        self.code: PlugErrorCode = code


class PlugView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tender_id: uuid.UUID
    bid_id: uuid.UUID
    boq_item_id: uuid.UUID
    rate: Decimal
    basis: str
    note: str | None
    created_by: str
    created_at: datetime
    removed_at: datetime | None
    removed_by: str | None


async def active_plugs(session: AsyncSession, tender_id: uuid.UUID) -> list[BidPlug]:
    return list(
        (
            await session.execute(
                select(BidPlug)
                .where(BidPlug.tender_id == tender_id, BidPlug.removed_at.is_(None))
                .order_by(BidPlug.created_at, BidPlug.id)
            )
        ).scalars()
    )


def as_rules(plugs: list[BidPlug]) -> dict[rules.PlugKey, rules.Plug]:
    """The plugs as the rules' plain data."""
    return {(p.bid_id, p.boq_item_id): rules.Plug(rate=p.rate, basis=p.basis) for p in plugs}


async def _rate_for(
    session: AsyncSession,
    tender: Tender,
    item: BoqItem,
    basis: PlugBasis,
    medians: Mapping[uuid.UUID, Decimal | None],
) -> Decimal:
    if basis == "median":
        mid = medians.get(item.id)
        if mid is None:
            raise PlugError("no_median")
        return rules.money(mid)
    benchmark = (await benchmark_for(session, [item], currency=tender.currency)).get(item.id)
    # benchmark_for reads history and market only; checked again, an AI estimate never plugs.
    if benchmark is None or benchmark.source not in ("history", "market"):
        raise PlugError("no_benchmark")
    return benchmark.rate


async def add_plug(
    session: AsyncSession,
    tender: Tender,
    *,
    bid_id: uuid.UUID,
    boq_item_id: uuid.UUID,
    basis: PlugBasis,
    rate: Decimal | None,
    note: str | None,
    user_id: str,
    medians: Mapping[uuid.UUID, Decimal | None],
) -> BidPlug:
    """Plug the bid's missing rate for the item. ``medians`` are the items' medians from
    ``rules.item_medians`` (``app.tenders.levelling.item_medians``). Raises ``LookupError`` when
    the bid or the item is not one of the tender's, ``PlugError`` when the plug is refused."""
    note = note.strip() if note and note.strip() else None
    if basis == "manual":
        if rate is None:
            raise PlugError("plug_needs_rate")
        if note is None:
            raise PlugError("plug_needs_note")
    elif rate is not None:
        raise PlugError("plug_rate_not_allowed")

    bid = (
        await session.execute(select(Bid).where(Bid.id == bid_id, Bid.tender_id == tender.id))
    ).scalar_one_or_none()
    if bid is None:
        raise LookupError("bid")
    item = (
        await session.execute(
            select(BoqItem).where(BoqItem.id == boq_item_id, BoqItem.tender_id == tender.id)
        )
    ).scalar_one_or_none()
    if item is None:
        raise LookupError("item")
    if item.quantity is None or item.quantity <= 0:
        raise PlugError("no_quantity")
    given = (
        await session.execute(
            select(BidRate.rate).where(BidRate.bid_id == bid.id, BidRate.boq_item_id == item.id)
        )
    ).scalar_one_or_none()
    if given is not None:
        raise PlugError("rate_given")
    active = (
        await session.execute(
            select(BidPlug.id).where(
                BidPlug.bid_id == bid.id,
                BidPlug.boq_item_id == item.id,
                BidPlug.removed_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if active is not None:
        raise PlugError("already_plugged")

    chosen = rate if basis == "manual" else await _rate_for(session, tender, item, basis, medians)
    assert chosen is not None
    plug = BidPlug(
        tenant_id=tender.tenant_id,
        tender_id=tender.id,
        bid_id=bid.id,
        boq_item_id=item.id,
        rate=chosen,
        basis=basis,
        note=note,
        created_by=user_id,
    )
    session.add(plug)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError:
        # The partial unique index: another plug won (the tender lock makes this unlikely).
        raise PlugError("already_plugged") from None
    await session.refresh(plug)
    return plug


async def remove_priced_plugs(
    session: AsyncSession, bid_id: uuid.UUID, priced: set[uuid.UUID]
) -> list[BidPlug]:
    """Remove (as ``system``) the bid's active plugs on the items it now prices, after a bid
    import. Returns the plugs removed, for the caller to audit."""
    if not priced:
        return []
    found = list(
        (
            await session.execute(
                select(BidPlug)
                .where(
                    BidPlug.bid_id == bid_id,
                    BidPlug.boq_item_id.in_(priced),
                    BidPlug.removed_at.is_(None),
                )
                .order_by(BidPlug.created_at, BidPlug.id)
                .with_for_update()
            )
        ).scalars()
    )
    for plug in found:
        await remove_plug(session, plug, user_id=SYSTEM_USER)
    return found


async def remove_plug(session: AsyncSession, plug: BidPlug, *, user_id: str) -> BidPlug:
    """Mark the plug removed (it is kept). Raises ``PlugError("plug_removed")`` if it is."""
    if plug.removed_at is not None:
        raise PlugError("plug_removed")
    plug.removed_at = datetime.now(UTC)
    plug.removed_by = user_id
    await session.flush()
    await session.refresh(plug)
    return plug
