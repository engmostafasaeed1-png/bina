"""A tenant's entitlements: which stored licence is current, and what state it is in.

Every stored row is verified again from its ``file_text`` on each load (a row edited in the
database fails the signature and is ignored). The verified result is cached in process keyed on
the row id *and* a hash of its text, so an edited row is never served from the cache.

"Today" never moves back: it is the latest of the tenant-time date, the latest date stored for
the tenant and the newest verified ``issued_at`` date. That keeps an expired licence expired when
an on-premise server clock is set back. Only real (tenant-time) dates are ever stored.
"""

import hashlib
import logging
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Literal, cast
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.licensing.catalogue import ModuleKey
from app.licensing.envelope import LicenceFileError, decode
from app.licensing.keys import is_dev_key, trusted_keys
from app.licensing.models import Licence, LicenceClock
from app.licensing.payload import LicencePayload, parse_payload
from app.tenants import settings as tenant_settings

logger = logging.getLogger(__name__)

LicenceStatus = Literal["none", "active", "grace", "read_only"]


def now() -> datetime:
    """The current instant; tests replace it."""
    return datetime.now(UTC)


@dataclass(frozen=True)
class VerifiedLicence:
    row_id: uuid.UUID
    key_id: str
    payload: LicencePayload
    warnings: tuple[str, ...]
    accepted_by: str
    accepted_at: datetime

    @property
    def modules(self) -> frozenset[ModuleKey]:
        return frozenset(cast("list[ModuleKey]", list(self.payload.modules)))

    @property
    def grace_ends_on(self) -> date:
        return self.payload.ends_on + timedelta(days=self.payload.grace_days)


@dataclass(frozen=True)
class Entitlements:
    tenant_id: uuid.UUID
    status: LicenceStatus
    today: date
    current: VerifiedLicence | None
    pending: list[VerifiedLicence]
    licensed: frozenset[ModuleKey]  # modules the current licence names (any status)
    ever_licensed: frozenset[ModuleKey]  # union over every verified licence
    days_left: int | None
    grace_ends_on: date | None
    dev_licence: bool
    # False until ``seats.activate`` has run for the current licence (default: nothing to do).
    current_activated: bool = True

    @property
    def read_only(self) -> bool:
        return self.status == "read_only"

    @property
    def seat_mode(self) -> Literal["pooled", "per_module"] | None:
        return self.current.payload.seat_mode if self.current else None


# (row id, sha256 of file_text) -> verified licence. Failures are not cached.
_cache: dict[tuple[uuid.UUID, str], VerifiedLicence] = {}


def verify_row(row: Licence) -> VerifiedLicence | None:
    """Decode the stored file again; None (and a log line by row id) when it no longer verifies."""
    cache_key = (row.id, hashlib.sha256(row.file_text.encode("utf-8")).hexdigest())
    cached = _cache.get(cache_key)
    if cached is not None:
        return cached
    try:
        key_id, raw = decode(row.file_text, trusted_keys())
        payload, warnings = parse_payload(raw)
        if payload.tenant_id != row.tenant_id:
            raise LicenceFileError("wrong_tenant")
    except LicenceFileError as exc:
        logger.warning("Ignoring licence row %s: %s", row.id, exc.code)
        return None
    verified = VerifiedLicence(
        row_id=row.id,
        key_id=key_id,
        payload=payload,
        warnings=tuple(warnings),
        accepted_by=row.accepted_by,
        accepted_at=row.accepted_at,
    )
    _cache[cache_key] = verified
    return verified


def _status(today: date, licence: VerifiedLicence | None) -> LicenceStatus:
    if licence is None:
        return "none"
    if today <= licence.payload.ends_on:
        return "active"
    if today <= licence.grace_ends_on:
        return "grace"
    return "read_only"


async def load_state(
    session: AsyncSession, tenant_id: uuid.UUID
) -> tuple[Entitlements, list[VerifiedLicence]]:
    """Entitlements plus every verified licence (oldest issued first), for the history list."""
    zone = ZoneInfo((await tenant_settings.current(session, tenant_id))[0])
    rows = (
        await session.scalars(
            select(Licence).where(Licence.tenant_id == tenant_id).order_by(Licence.issued_at)
        )
    ).all()
    verified = [v for row in rows if (v := verify_row(row)) is not None]

    stored = await session.scalar(
        select(LicenceClock.latest_seen).where(LicenceClock.tenant_id == tenant_id)
    )
    # The stored clock holds only real time seen: a future ``issued_at`` (a typo on the vendor
    # side, say) moves today forward while it is read, but is never written down for good.
    seen = max(now().astimezone(zone).date(), stored or date.min)
    today = max([seen, *(v.payload.issued_at.astimezone(zone).date() for v in verified)])
    if stored is None or seen > stored:
        statement = insert(LicenceClock).values(tenant_id=tenant_id, latest_seen=seen)
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=["tenant_id"],
                set_={
                    "latest_seen": func.greatest(
                        LicenceClock.latest_seen, statement.excluded.latest_seen
                    )
                },
            )
        )

    started = [v for v in verified if v.payload.starts_on <= today]
    current = max(started, key=lambda v: v.payload.issued_at, default=None)
    pending = sorted(
        (v for v in verified if v.payload.starts_on > today), key=lambda v: v.payload.starts_on
    )
    status = _status(today, current)
    activated = {row.id: row.activated_at is not None for row in rows}
    entitlements = Entitlements(
        tenant_id=tenant_id,
        status=status,
        today=today,
        current=current,
        pending=pending,
        licensed=current.modules if current else frozenset(),
        ever_licensed=frozenset().union(*(v.modules for v in verified)),
        days_left=(current.payload.ends_on - today).days if current else None,
        grace_ends_on=current.grace_ends_on if current else None,
        dev_licence=current is not None and is_dev_key(current.key_id),
        current_activated=current is None or activated[current.row_id],
    )
    return entitlements, verified


async def load_entitlements(session: AsyncSession, tenant_id: uuid.UUID) -> Entitlements:
    """The tenant's entitlements. Writes (the clock, and seat conversion the first time a
    licence is current), so ``session`` must be a ``tenant_session``."""
    from app.licensing.seats import activate  # seats imports this module

    entitlements = (await load_state(session, tenant_id))[0]
    if not entitlements.current_activated:
        await activate(session, entitlements)
        entitlements = replace(entitlements, current_activated=True)
    return entitlements
