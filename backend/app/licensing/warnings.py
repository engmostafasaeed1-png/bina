"""Expiry and grace warning emails, sent by the worker to each tenant's admins.

Each licence has six steps: 30, 14 and 7 days before ``ends_on``, ``ends_on`` itself, the first
day of the grace period and the first read-only day. A step is sent once per licence. When
several are due and unsent (the worker was down, or the licence was uploaded late) only the
latest goes out; the earlier ones are recorded ``skipped``. Only the tenant's current licence is
looked at. When a renewal has been uploaded that starts no later than the day after the current
licence ends (no gap in coverage), the current licence's steps are recorded ``skipped`` with
the reason "renewal uploaded" instead of being sent; with a gap, they go on.

Sending follows the reminder pattern (``app.notices.reminders``): no database transaction is open
while the email is sent.

1. Claim: commit a ``licence_notices`` row with status ``sending`` and a 10 minute lease. The
   unique key on ``(licence_row_id, step)`` means exactly one of several workers gets the claim.
2. Send, with no transaction open (bounded by the mailer's own timeout).
3. Record the outcome: ``sent``; or, when the send failed so that the mail may still have been
   delivered (a timeout, a dropped connection), also ``sent`` with a reason; or, when it
   definitely did not go out, delete the claim so the next run tries again.

A claim whose outcome could not be recorded (the worker died or was stopped, the release failed,
the database went away) stays ``sending`` until its lease runs out. The next run then claims it
again and sends it, recorded "resent after interruption": a duplicate warning beats a missed one
(as for reminders, Plan 02).

Recipients are the directory users with role ``admin`` and a usable email. A tenant with none is
logged by tenant id and nothing is recorded, so it is tried again on the next run. Logs carry ids
and error classes only.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import Insert, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.dml import ReturningInsert, ReturningUpdate

from app.config import get_settings
from app.db import get_engine, tenant_session
from app.directory import DirectoryUnavailableError
from app.licensing import state
from app.licensing.emails import Step, WarningFacts, render_licence_warning
from app.licensing.models import LicenceNotice
from app.mail import may_have_been_delivered
from app.notices.reminders import _usable as usable_address
from app.worker.handlers import WorkerContext

logger = logging.getLogger(__name__)

RUN_EVERY = timedelta(minutes=15)
ADMIN_ROLE = "admin"
LEASE_MINUTES = 10  # as for reminder steps (migration 0012)
SUPERSEDED_REASON = "superseded by a later step"
RENEWED_REASON = "renewal uploaded"
RESENT_REASON = "resent after interruption"
MAYBE_DELIVERED_REASON = "may have been delivered; the send failed with {error}"

# Not "global state" in the sense of data: when this process last looked (see the wrapper).
_last_run: datetime | None = None


def due_steps(ends_on: date, grace_days: int, today: date) -> list[Step]:
    """The steps whose date is ``today`` or earlier, oldest first.

    Grace starts the day after ``ends_on`` and ends (read-only starts) the day after the last
    grace day, so with no grace days the two fall on the same day.
    """
    dates: list[tuple[Step, date]] = [
        ("d30", ends_on - timedelta(days=30)),
        ("d14", ends_on - timedelta(days=14)),
        ("d7", ends_on - timedelta(days=7)),
        ("d0", ends_on),
        ("grace_start", ends_on + timedelta(days=1)),
        ("grace_end", ends_on + timedelta(days=grace_days + 1)),
    ]
    return [step for step, day in dates if day <= today]


@dataclass(frozen=True)
class _Claim:
    notice_id: uuid.UUID
    step: Step
    facts: WarningFacts
    addresses: list[str]
    resent: bool = False


async def _licence_tenants() -> list[uuid.UUID]:
    async with get_engine().begin() as conn:
        rows = (await conn.execute(text("select licence_tenants()"))).all()
    return sorted(row[0] for row in rows)


async def _admin_addresses(ctx: WorkerContext, tenant_id: uuid.UUID) -> list[str] | None:
    """The admins' usable addresses, or ``None`` (logged) when there is nobody to tell."""
    try:
        users = await ctx.directory.users(tenant_id)
    except DirectoryUnavailableError:
        logger.warning(
            "Licence warning for tenant %s not sent: user directory unavailable", tenant_id
        )
        return None
    addresses: list[str] = []
    for user in sorted((u for u in users if ADMIN_ROLE in u.roles), key=lambda u: u.user_id):
        address = user.email.strip()
        if usable_address(address) and address.casefold() not in {a.casefold() for a in addresses}:
            addresses.append(address)
    if not addresses:
        logger.warning(
            "Licence warning for tenant %s not sent: no admin with an email address", tenant_id
        )
        return None
    return addresses


def _notice(
    tenant_id: uuid.UUID, row_id: uuid.UUID, step: Step, status: str, reason: str | None = None
) -> Insert:
    """Insert a notice row unless the licence already has one for ``step``."""
    return (
        insert(LicenceNotice)
        .values(
            tenant_id=tenant_id,
            licence_row_id=row_id,
            step=step,
            status=status,
            reason=reason,
            lease_until=_lease() if status == "sending" else None,
        )
        .on_conflict_do_nothing(index_elements=["licence_row_id", "step"])
    )


def _lease() -> Any:
    return func.now() + func.make_interval(0, 0, 0, 0, 0, LEASE_MINUTES)


async def _skip(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    row_id: uuid.UUID,
    steps: list[Step],
    stale: set[Step],
    reason: str,
) -> None:
    """Record ``steps`` as skipped; a step whose claim has expired is turned into a skip."""
    for step in steps:
        if step in stale:
            await session.execute(
                update(LicenceNotice)
                .where(
                    LicenceNotice.licence_row_id == row_id,
                    LicenceNotice.step == step,
                    LicenceNotice.status == "sending",
                    LicenceNotice.lease_until < func.now(),
                )
                .values(status="skipped", reason=reason, lease_until=None)
            )
        else:
            await session.execute(_notice(tenant_id, row_id, step, "skipped", reason))


async def _claim(ctx: WorkerContext, tenant_id: uuid.UUID) -> _Claim | None:
    """Work out the step to send for the tenant's current licence and claim it, or ``None``."""
    async with tenant_session(tenant_id) as session:
        # Calling through the module lets the test suite replace it (see tests/conftest.py).
        entitlements = await state.load_entitlements(session, tenant_id)
        current = entitlements.current
        if current is None:
            return None
        payload = current.payload
        due = due_steps(payload.ends_on, payload.grace_days, entitlements.today)
        rows = (
            await session.execute(
                select(
                    LicenceNotice.step,
                    LicenceNotice.status,
                    (LicenceNotice.lease_until < func.now()).label("expired"),
                ).where(LicenceNotice.licence_row_id == current.row_id)
            )
        ).all()
        # A claim whose lease has run out is an interrupted send: it counts as unsent again.
        stale: set[Step] = {r.step for r in rows if r.status == "sending" and r.expired}
        recorded = {r.step for r in rows} - stale
        unsent = [step for step in due if step not in recorded]
        if not unsent:
            return None
        row_id, today = current.row_id, entitlements.today
        ends_on, grace_days = payload.ends_on, payload.grace_days
        renewed = any(
            p.payload.starts_on <= ends_on + timedelta(days=1) for p in entitlements.pending
        )
        if renewed:
            await _skip(session, tenant_id, row_id, unsent, stale, RENEWED_REASON)
            return None

    addresses = await _admin_addresses(ctx, tenant_id)  # no transaction open while it is read
    if addresses is None:
        return None

    latest, superseded = unsent[-1], unsent[:-1]
    resent = latest in stale

    async with tenant_session(tenant_id) as session:
        await _skip(session, tenant_id, row_id, superseded, stale, SUPERSEDED_REASON)
        claim_stmt: ReturningUpdate[uuid.UUID] | ReturningInsert[uuid.UUID]
        if resent:
            claim_stmt = (
                update(LicenceNotice)
                .where(
                    LicenceNotice.licence_row_id == row_id,
                    LicenceNotice.step == latest,
                    LicenceNotice.status == "sending",
                    LicenceNotice.lease_until < func.now(),
                )
                .values(lease_until=_lease(), reason=RESENT_REASON)
                .returning(LicenceNotice.id)
            )
        else:
            claim_stmt = _notice(tenant_id, row_id, latest, "sending").returning(LicenceNotice.id)
        notice_id = (await session.execute(claim_stmt)).scalar_one_or_none()
    if notice_id is None:
        return None  # another worker has it
    facts = WarningFacts(
        ends_on=ends_on,
        grace_days=grace_days,
        days_left=(ends_on - today).days,
        public_app_url=get_settings().public_app_url,
    )
    return _Claim(notice_id, latest, facts, addresses, resent)


async def _record_sent(
    tenant_id: uuid.UUID, notice_id: uuid.UUID, when: datetime, reason: str | None = None
) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            update(LicenceNotice)
            .where(LicenceNotice.id == notice_id)
            .values(status="sent", sent_at=when, reason=reason, lease_until=None)
        )


async def _release(tenant_id: uuid.UUID, notice_id: uuid.UUID) -> None:
    async with tenant_session(tenant_id) as session:
        await session.execute(
            delete(LicenceNotice).where(
                LicenceNotice.id == notice_id, LicenceNotice.status == "sending"
            )
        )


def _with_resent(reason: str, claim: _Claim) -> str:
    return f"{RESENT_REASON}; {reason}" if claim.resent else reason


async def _warn_tenant(ctx: WorkerContext, tenant_id: uuid.UUID, when: datetime) -> int:
    claim = await _claim(ctx, tenant_id)
    if claim is None:
        return 0
    subject, body, html = render_licence_warning(claim.step, claim.facts)
    try:
        await ctx.mailer.send(claim.addresses, subject, body, html)
    except Exception as exc:
        error = type(exc).__name__
        if may_have_been_delivered(exc):
            logger.warning(
                "Licence warning %s for tenant %s: send failed with %s, may have been delivered",
                claim.step,
                tenant_id,
                error,
            )
            await _record_sent(
                tenant_id,
                claim.notice_id,
                when,
                _with_resent(MAYBE_DELIVERED_REASON.format(error=error), claim),
            )
        else:
            logger.warning(
                "Licence warning %s for tenant %s: send failed with %s, will retry",
                claim.step,
                tenant_id,
                error,
            )
            await _release(tenant_id, claim.notice_id)
        return 0
    await _record_sent(tenant_id, claim.notice_id, when, RESENT_REASON if claim.resent else None)
    logger.info(
        "Licence warning %s sent for tenant %s to %d admins",
        claim.step,
        tenant_id,
        len(claim.addresses),
    )
    return 1


async def run_licence_warnings(ctx: WorkerContext, *, now: datetime | None = None) -> int:
    """Check every tenant that has a licence now, whatever ran last; returns emails sent.

    One tenant's failure is logged (tenant id and error class) and does not stop the others.
    """
    when = now or datetime.now(UTC)
    sent = 0
    for tenant_id in await _licence_tenants():
        try:
            sent += await _warn_tenant(ctx, tenant_id, when)
        except Exception as exc:
            logger.warning(
                "Licence warnings for tenant %s failed with %s", tenant_id, type(exc).__name__
            )
    return sent


async def send_licence_warnings(ctx: WorkerContext, *, now: datetime | None = None) -> int:
    """``run_licence_warnings``, at most once every 15 minutes in this process.

    The worker loop calls this every few seconds; most calls return 0 at once.
    """
    global _last_run
    when = now or datetime.now(UTC)
    if _last_run is not None and when - _last_run < RUN_EVERY:
        return 0
    _last_run = when
    return await run_licence_warnings(ctx, now=when)
