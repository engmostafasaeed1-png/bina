"""Sending due reminder emails from the worker: each step exactly once, never silently skipped.

Every poll the worker calls ``send_due_reminders``. It claims due steps across tenants through
the ``claim_due_reminders`` SECURITY DEFINER function (migration 0012), which leases each for
10 minutes and returns only ids, tenant ids and the attempt count (our lease token). Each step
then goes through short tenant-scoped transactions:

1. Prepare: under a row lock, check that the step is still ours and still current, and read
   what the email needs. No transaction is held while the directory is read.
2. Send: lock the clock (shared) and the step again, re-check, send one email (bounded at
   ``SMTP_TIMEOUT_SECONDS``) and mark the step ``sent`` in the same transaction.

A step whose clock is no longer running, or whose generation is no longer the clock's current
schedule (the start date changed), ends ``cancelled`` with a reason and nothing is sent. A send
or directory failure puts the step back to ``pending`` with a later ``send_at``; after the 5th
attempt it ends ``failed``. No recipient with an email address ends it ``failed`` at once.
Every end state has a reason shown on the clock's History tab.

Emails go to the clock's owner and every ``contracts_manager`` of the tenant, in the contract's
governing language, and hold only the fields of ``ReminderContext``. Logs carry ids only.

This path checks no licence: Plan 03 exempts it, so reminders keep going whatever a tenant's
licence state is.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_engine, tenant_session
from app.directory import Directory, DirectoryUnavailableError, DirectoryUser
from app.mail import Mailer
from app.notices import clocks
from app.notices.email_templates import Lang, ReminderContext, Step, render_reminder
from app.notices.models import Clock, NoticeDuty, ReminderStep
from app.projects.models import Contract
from app.tenants.settings import get_work_settings
from app.worker.handlers import WorkerContext

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
RETRY_MINUTES = 5  # attempt n waits 5 min * n
RECIPIENT_ROLE = "contracts_manager"

RESENT_REASON = "resent after interruption"
OWNER_MISSING_REASON = "owner not found in directory"
NO_RECIPIENTS_REASON = "no recipients"
NOT_RUNNING_REASON = "clock no longer running"
START_CHANGED_REASON = clocks.START_CHANGED_REASON
DIRECTORY_DOWN = "user directory unavailable"


@dataclass(frozen=True)
class ClaimedStep:
    id: uuid.UUID
    tenant_id: uuid.UUID
    attempts: int  # including this one; the step is ours while it is 'sending' with these


@dataclass(frozen=True)
class Recipients:
    addresses: list[str]
    owner_name: str
    owner_found: bool


class _SendFailed(Exception):
    """The mailer refused or timed out; nothing was committed in the send transaction."""


async def claim_due(max_rows: int) -> list[ClaimedStep]:
    """Lease up to ``max_rows`` due steps (any tenant), in a short transaction of its own."""
    async with get_engine().begin() as conn:
        rows = (
            await conn.execute(
                text("select id, tenant_id, attempts from claim_due_reminders(:n)"),
                {"n": max_rows},
            )
        ).all()
    return [ClaimedStep(row.id, row.tenant_id, row.attempts) for row in rows]


async def _locked_step(session: AsyncSession, claimed: ClaimedStep) -> ReminderStep | None:
    """The step under a row lock if it is still ours, else ``None`` (logged at info)."""
    step = (
        await session.execute(
            select(ReminderStep)
            .where(ReminderStep.id == claimed.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if step is None or step.status != "sending" or step.attempts != claimed.attempts:
        logger.info(
            "Reminder step %s attempt %d is no longer ours (lease reclaimed or step changed)",
            claimed.id,
            claimed.attempts,
        )
        return None
    return step


async def _not_current(session: AsyncSession, step: ReminderStep, clock: Clock) -> str | None:
    """Why ``step`` must not be sent any more, or ``None`` if it still should be."""
    if clock.status != "running":
        return NOT_RUNNING_REASON
    current = (
        await session.execute(
            select(func.max(ReminderStep.generation)).where(ReminderStep.clock_id == clock.id)
        )
    ).scalar_one()
    if step.generation != current:
        return START_CHANGED_REASON
    return None


def _cancel(step: ReminderStep, reason: str) -> None:
    step.status, step.reason, step.lease_until = "cancelled", reason, None
    logger.info("Reminder step %s cancelled: %s", step.id, reason)


@dataclass(frozen=True)
class _Prepared:
    clock_id: uuid.UUID
    owner_user_id: str


async def _prepare(claimed: ClaimedStep) -> _Prepared | None:
    async with tenant_session(claimed.tenant_id) as session:
        step = await _locked_step(session, claimed)
        if step is None:
            return None
        clock = (await session.execute(select(Clock).where(Clock.id == step.clock_id))).scalar_one()
        reason = await _not_current(session, step, clock)
        if reason is not None:
            _cancel(step, reason)
            return None
        return _Prepared(clock.id, clock.owner_user_id)


def _usable(address: str) -> bool:
    """A plain single address: one @, no spaces, separators or header characters."""
    local, at, domain = address.partition("@")
    return (
        bool(at and local and domain)
        and "@" not in domain
        and not any(c.isspace() or c in ',;<>"()[]\\' for c in address)
    )


async def recipients_for(
    directory: Directory, tenant_id: uuid.UUID, owner_user_id: str
) -> Recipients:
    """The owner and every contracts manager with a usable email, deduplicated.

    Raises ``DirectoryUnavailableError`` when the directory cannot be read.
    """
    users = await directory.users(tenant_id)
    owner: DirectoryUser | None = next((u for u in users if u.user_id == owner_user_id), None)
    chosen = ([owner] if owner is not None else []) + sorted(
        (u for u in users if RECIPIENT_ROLE in u.roles and u is not owner),
        key=lambda u: u.user_id,
    )
    addresses: list[str] = []
    for user in chosen:
        address = user.email.strip()
        if not _usable(address):
            logger.info("Reminder recipient %s skipped: no usable email address", user.user_id)
            continue
        if address.casefold() not in {a.casefold() for a in addresses}:
            addresses.append(address)
    return Recipients(
        addresses=addresses,
        owner_name=owner.name if owner is not None else "",
        owner_found=owner is not None,
    )


def _owner_label(recipients: Recipients, lang: Lang) -> str:
    if recipients.owner_found and recipients.owner_name.strip():
        return recipients.owner_name
    return "غير موجود في دليل المستخدمين" if lang == "ar" else "Not found in the user directory"


async def _send(claimed: ClaimedStep, recipients: Recipients, mailer: Mailer) -> bool:
    """Re-check under lock, send one email and mark the step sent. True if it was sent."""
    async with tenant_session(claimed.tenant_id) as session:
        clock_id = (
            await session.execute(
                select(ReminderStep.clock_id).where(ReminderStep.id == claimed.id)
            )
        ).scalar_one_or_none()
        if clock_id is None:
            return False
        # Clock first (shared), then the step: the same order as clock actions, which lock the
        # clock FOR UPDATE, so a withdraw or start-date change waits for this send to finish.
        clock = (
            await session.execute(
                select(Clock).where(Clock.id == clock_id).with_for_update(read=True)
            )
        ).scalar_one()
        locked = await _locked_step(session, claimed)
        if locked is None:
            return False
        reason = await _not_current(session, locked, clock)
        if reason is not None:
            _cancel(locked, reason)
            return False
        duty = (
            await session.execute(select(NoticeDuty).where(NoticeDuty.id == clock.duty_id))
        ).scalar_one()
        language = (
            await session.execute(
                select(Contract.governing_language).where(Contract.id == clock.contract_id)
            )
        ).scalar_one()
        tz, _ = await get_work_settings(session, claimed.tenant_id)
        lang: Lang = "ar" if language == "ar" else "en"
        subject, body, html = render_reminder(
            ReminderContext(
                clock_id=clock.id,
                step=cast(Step, locked.step),
                title=duty.title,
                clause_ref=duty.clause_ref,
                due_date=clock.due_date,
                days_left=(clock.due_date - clocks.today(tz)).days,
                owner_name=_owner_label(recipients, lang),
                public_app_url=get_settings().public_app_url,
            ),
            lang,
        )
        try:
            await mailer.send(recipients.addresses, subject, body, html)
        except Exception as exc:
            raise _SendFailed(type(exc).__name__) from exc
        notes = [n for n in (locked.reason,) if n == RESENT_REASON]
        if not recipients.owner_found:
            notes.append(OWNER_MISSING_REASON)
        locked.status = "sent"
        locked.sent_at = datetime.now(UTC)
        locked.lease_until = None
        locked.reason = "; ".join(notes) or None
    # A crash between the SMTP accept above and this commit leaves the step 'sending': its
    # lease expires and it is sent once more, recorded as "resent after interruption".
    logger.info(
        "Reminder step %s (clock %s) sent to %d recipients",
        claimed.id,
        clock.id,
        len(recipients.addresses),
    )
    return True


async def _record_failure(claimed: ClaimedStep, cause: str, *, final: bool = False) -> None:
    """Back to ``pending`` with a later ``send_at``, or ``failed`` (after the last attempt, or
    at once with ``final``). Only the run holding the lease may record it."""
    final = final or claimed.attempts >= MAX_ATTEMPTS
    if final:
        reason = (
            cause
            if cause == NO_RECIPIENTS_REASON
            else (f"{cause}; gave up after {claimed.attempts} attempts")
        )
    else:
        reason = f"{cause} (attempt {claimed.attempts}); will retry"
    async with tenant_session(claimed.tenant_id) as session:
        result = await session.execute(
            update(ReminderStep)
            .where(
                ReminderStep.id == claimed.id,
                ReminderStep.status == "sending",
                ReminderStep.attempts == claimed.attempts,
            )
            .values(
                status="failed" if final else "pending",
                reason=reason,
                lease_until=None,
                send_at=(
                    ReminderStep.send_at
                    if final
                    else func.greatest(ReminderStep.send_at, func.now())
                    + func.make_interval(0, 0, 0, 0, 0, RETRY_MINUTES * claimed.attempts)
                ),
            )
        )
    if result.rowcount == 0:  # type: ignore[attr-defined]
        logger.info(
            "Reminder step %s attempt %d failure not recorded: no longer ours",
            claimed.id,
            claimed.attempts,
        )
    else:
        logger.warning("Reminder step %s attempt %d: %s", claimed.id, claimed.attempts, reason)


async def send_step(claimed: ClaimedStep, ctx: WorkerContext) -> bool:
    """Send one claimed step; True if an email went out."""
    prepared = await _prepare(claimed)
    if prepared is None:
        return False
    try:
        recipients = await recipients_for(ctx.directory, claimed.tenant_id, prepared.owner_user_id)
    except DirectoryUnavailableError:
        await _record_failure(claimed, DIRECTORY_DOWN)
        return False
    if not recipients.addresses:
        await _record_failure(claimed, NO_RECIPIENTS_REASON, final=True)
        return False
    try:
        return await _send(claimed, recipients, ctx.mailer)
    except _SendFailed as exc:
        await _record_failure(claimed, f"email send failed ({exc})")
        return False


async def send_due_reminders(ctx: WorkerContext, max_rows: int = 50) -> int:
    """Claim and send due reminder steps; returns how many emails went out.

    A database error on one step is logged by class and the next step goes on; that step keeps
    its lease and is retried when the lease expires.
    """
    sent = 0
    for claimed in await claim_due(max_rows):
        try:
            if await send_step(claimed, ctx):
                sent += 1
        except Exception as exc:
            logger.warning(
                "Reminder step %s attempt %d failed with %s; retried when its lease expires",
                claimed.id,
                claimed.attempts,
                type(exc).__name__,
            )
    return sent
