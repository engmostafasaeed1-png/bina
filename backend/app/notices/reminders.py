"""Sending due reminder emails from the worker: each step exactly once, never silently skipped.

Every poll the worker calls ``send_due_reminders``. It claims due steps across tenants through
the ``claim_due_reminders`` SECURITY DEFINER function (migration 0012), one step at a time just
before sending it, so no step's lease runs out while it waits behind others in our own batch.
The claim leases the step for 10 minutes and returns only its id, tenant id and attempt count
(our lease token). Each step then goes through short tenant-scoped transactions:

1. Prepare: under a row lock, check that the step is still ours and still current, renew the
   lease, and read what the email needs. No transaction is held while the directory is read.
2. Send: lock the clock (shared) and the step again, re-check, send one email (bounded at
   ``SMTP_TIMEOUT_SECONDS``) and mark the step ``sent`` in the same transaction.

A step whose clock is no longer running, or whose generation is no longer the clock's current
schedule (the start date changed), ends ``cancelled`` with a reason and nothing is sent. Any
failure (mail server, directory, or an unexpected error) puts the step back to ``pending`` with
a later ``send_at`` and a reason; after the 5th attempt it ends ``failed``. No recipient with an
email address ends it ``failed`` at once. Every end state has a reason shown on the clock's
History tab.

When an earlier attempt may have reached the recipients (a reclaimed lease, a send cut off
after it started, or a lost commit after the mail server took the message), the step's
``maybe_delivered`` flag is set for good and its reason says so in every later state.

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

from sqlalchemy import case, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_engine, tenant_session
from app.directory import Directory, DirectoryUnavailableError, DirectoryUser
from app.mail import Mailer, may_have_been_delivered
from app.notices import clocks
from app.notices.email_templates import Lang, ReminderContext, Step, render_reminder
from app.notices.models import Clock, NoticeDuty, ReminderStep
from app.projects.models import Contract
from app.tenants.settings import get_work_settings
from app.worker.handlers import WorkerContext

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
RETRY_MINUTES = 5  # attempt n waits 5 min * n
LEASE_MINUTES = 10  # as in claim_due_reminders
RECIPIENT_ROLE = "contracts_manager"

RESENT_REASON = "resent after interruption"
MAYBE_DELIVERED_NOTE = clocks.MAYBE_DELIVERED_NOTE
OWNER_MISSING_REASON = "owner not found in directory"
OWNER_NO_EMAIL_REASON = "owner has no email address"
NO_RECIPIENTS_REASON = "no recipients"
NOT_RUNNING_REASON = "clock no longer running"
START_CHANGED_REASON = clocks.START_CHANGED_REASON
# A watching clock (the other side's duty) gets no steps; one found anyway is never sent (F7).
WATCHING_REASON = "watching clock"
DIRECTORY_DOWN = "user directory unavailable"
SEND_FAILED_REASON = "email send failed"  # followed by the error class: "(SMTPException)"
WORKER_ERROR_REASON = "worker error"  # likewise
WILL_RETRY_REASON = "will retry"
GAVE_UP_REASON = "gave up after {attempts} attempts"
# Written by claim_due_reminders (migration 0012) when the 5th attempt's lease runs out.
INTERRUPTED_LAST_REASON = "interrupted on the last attempt"
MAY_NOT_HAVE_BEEN_SENT_NOTE = "it may or may not have been sent"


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
    owner_has_email: bool


class _SendFailed(Exception):
    """The mailer refused or timed out; nothing was committed in the send transaction."""

    def __init__(self, cause: str, maybe_delivered: bool) -> None:
        super().__init__(cause)
        self.cause = cause
        self.maybe_delivered = maybe_delivered


@dataclass
class _Attempt:
    """What one attempt got as far as, for recording an unexpected error truthfully."""

    mailer_accepted: bool = False


def _with_note(reason: str, maybe_delivered: bool) -> str:
    return f"{reason}; {MAYBE_DELIVERED_NOTE}" if maybe_delivered else reason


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
    owed_by = (
        await session.execute(select(NoticeDuty.owed_by).where(NoticeDuty.id == clock.duty_id))
    ).scalar_one()
    if owed_by == "other_side" or clock.due_date is None:
        return WATCHING_REASON
    current = (
        await session.execute(
            select(func.max(ReminderStep.generation)).where(ReminderStep.clock_id == clock.id)
        )
    ).scalar_one()
    if step.generation != current:
        return START_CHANGED_REASON
    return None


def _cancel(step: ReminderStep, reason: str) -> None:
    step.status = "cancelled"
    step.reason = _with_note(reason, step.maybe_delivered)
    step.lease_until = None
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
        # A fresh lease for this attempt: the directory read and the send that follow fit in it.
        step.lease_until = func.now() + func.make_interval(0, 0, 0, 0, 0, LEASE_MINUTES)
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
        owner_has_email=owner is not None and _usable(owner.email.strip()),
    )


def _owner_label(recipients: Recipients, lang: Lang) -> str:
    if recipients.owner_found and recipients.owner_name.strip():
        return recipients.owner_name
    return "غير موجود في دليل المستخدمين" if lang == "ar" else "Not found in the user directory"


def _sent_reason(step: ReminderStep, recipients: Recipients) -> str | None:
    notes = [RESENT_REASON] if step.maybe_delivered else []
    if not recipients.owner_found:
        notes.append(OWNER_MISSING_REASON)
    elif not recipients.owner_has_email:
        notes.append(OWNER_NO_EMAIL_REASON)
    return "; ".join(notes) or None


async def _send(
    claimed: ClaimedStep, recipients: Recipients, mailer: Mailer, attempt: _Attempt
) -> bool:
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
        # While the step is locked here, a claim (FOR UPDATE SKIP LOCKED) passes it by.
        clock = (
            await session.execute(
                select(Clock).where(Clock.id == clock_id).with_for_update(read=True)
            )
        ).scalar_one()
        locked = await _locked_step(session, claimed)
        if locked is None:
            return False
        reason = await _not_current(session, locked, clock)
        if reason is not None or clock.due_date is None:
            _cancel(locked, reason or WATCHING_REASON)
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
                immediate=duty.immediate,
            ),
            lang,
        )
        try:
            await mailer.send(recipients.addresses, subject, body, html)
        except Exception as exc:
            raise _SendFailed(type(exc).__name__, may_have_been_delivered(exc)) from exc
        attempt.mailer_accepted = True
        locked.status = "sent"
        locked.sent_at = datetime.now(UTC)
        locked.lease_until = None
        locked.reason = _sent_reason(locked, recipients)
    # A crash between the SMTP accept above and this commit leaves the step 'sending': its
    # lease expires and it is sent once more, recorded as "resent after interruption". A
    # commit error that reaches send_step is recorded the same way (maybe_delivered).
    logger.info(
        "Reminder step %s (clock %s) sent to %d recipients",
        claimed.id,
        clock.id,
        len(recipients.addresses),
    )
    return True


async def _record_failure(
    claimed: ClaimedStep, cause: str, *, final: bool = False, maybe_delivered: bool = False
) -> None:
    """Back to ``pending`` with a later ``send_at``, or ``failed`` (after the last attempt, or
    at once with ``final``). Only the run holding the lease may record it. ``maybe_delivered``
    (this attempt may have reached the recipients) is added to the step's flag, never reset.
    """
    final = final or claimed.attempts >= MAX_ATTEMPTS
    if final:
        main = (
            cause
            if cause == NO_RECIPIENTS_REASON
            else f"{cause}; {GAVE_UP_REASON.format(attempts=claimed.attempts)}"
        )
    else:
        main = f"{cause} (attempt {claimed.attempts}); {WILL_RETRY_REASON}"
    flag = ReminderStep.maybe_delivered | maybe_delivered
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
                maybe_delivered=flag,
                reason=case((flag, _with_note(main, True)), else_=main),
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
        logger.warning("Reminder step %s attempt %d: %s", claimed.id, claimed.attempts, main)


async def send_step(claimed: ClaimedStep, ctx: WorkerContext) -> bool:
    """Send one claimed step; True if an email went out.

    Every failure is recorded on the step (retry with backoff, or ``failed``): a mail-server
    error, an unreadable directory, or any other error. Only when even that record cannot be
    written (the database is down) does the step wait for its lease to expire.
    """
    attempt = _Attempt()
    try:
        prepared = await _prepare(claimed)
        if prepared is None:
            return False
        try:
            recipients = await recipients_for(
                ctx.directory, claimed.tenant_id, prepared.owner_user_id
            )
        except DirectoryUnavailableError:
            await _record_failure(claimed, DIRECTORY_DOWN)
            return False
        if not recipients.addresses:
            await _record_failure(claimed, NO_RECIPIENTS_REASON, final=True)
            return False
        return await _send(claimed, recipients, ctx.mailer, attempt)
    except _SendFailed as exc:
        await _record_failure(
            claimed, f"{SEND_FAILED_REASON} ({exc.cause})", maybe_delivered=exc.maybe_delivered
        )
        return False
    except Exception as exc:
        # Not the mail server: a database or programming error. If the mail server had
        # already taken the message (the commit was lost), the step may have been delivered.
        logger.warning(
            "Reminder step %s attempt %d failed with %s",
            claimed.id,
            claimed.attempts,
            type(exc).__name__,
        )
        await _record_failure(
            claimed,
            f"{WORKER_ERROR_REASON} ({type(exc).__name__})",
            maybe_delivered=attempt.mailer_accepted,
        )
        return False


async def send_due_reminders(ctx: WorkerContext, max_rows: int = 50) -> int:
    """Claim and send up to ``max_rows`` due steps, one claim per step; returns emails sent.

    Each step is claimed just before it is sent, so its lease never runs out while it waits in
    our own batch. If a step's failure cannot even be recorded (database down), it is logged by
    class and the pass stops; the step is retried when its lease expires.
    """
    sent = 0
    for _ in range(max_rows):
        claimed = await claim_due(1)
        if not claimed:
            break
        (step,) = claimed
        try:
            if await send_step(step, ctx):
                sent += 1
        except Exception as exc:
            logger.warning(
                "Reminder step %s attempt %d: failure not recorded (%s); retried when its "
                "lease expires",
                step.id,
                step.attempts,
                type(exc).__name__,
            )
            break
    return sent
