"""Reminder emails from the worker: each due step sent once, never silently skipped."""

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy import text as sql
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends
from app.db import tenant_session
from app.directory import Directory, DirectoryUnavailableError, DirectoryUser, FakeDirectory
from app.documents.storage import ObjectStore
from app.mail import MemoryMailer
from app.notices import clocks, reminders
from app.notices.reminders import ClaimedStep, claim_due, send_due_reminders, send_step
from app.worker.handlers import WorkerContext
from tests.notices.conftest import (
    SeededContract,
    add_event,
    add_register,
    make_user,
    owners,
    seed_contract,
    seed_letter,
)

RIYADH = ZoneInfo("Asia/Riyadh")
NOW = datetime(2027, 3, 4, 9, tzinfo=RIYADH)
EVENT_DAY = date(2027, 3, 3)  # + 28 calendar days = 31 Mar 2027, 27 days after NOW

OWNER = "kc-owner-1"
TRIGGER_TEXT = "SECRET-TRIGGER the Engineer shall within 28 days of the Contractor"
LETTER_WHAT = "SECRET-WHAT the Engineer instructed suspension on Level 3"
CITED_TEXT = "SECRET-CITED synthetic clause wording"
LETTER_CITED = "SECRET-LETTER-CITED we instruct you to stop work"


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clocks, "now", lambda: NOW)


@pytest_asyncio.fixture
async def reminder_tenants(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> AsyncIterator[list[uuid.UUID]]:
    """The register tenants, with no other tenant's due step left for the global claim.

    The claim is across tenants, so a due step left on the local dev database by hand would be
    taken here. Such steps are cancelled with a reason (never deleted), as the jobs tests clear
    the job queue.
    """
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update reminder_steps set status = 'cancelled', lease_until = null, "
                "reason = 'cancelled by the test suite' "
                "where status in ('pending', 'sending') and send_at <= now() "
                "and not (tenant_id = any(:ids))"
            ),
            {"ids": register_tenants},
        )
    yield register_tenants


def people(tenant: uuid.UUID, *, owner: bool = True) -> FakeDirectory:
    """The owner, two contracts managers (one with no email), the owner's duplicate address in
    a manager's account, and a viewer who gets nothing."""
    users = [
        DirectoryUser("cm-1", "Sara Manager", "sara@tenant.test", frozenset({"contracts_manager"})),
        DirectoryUser("cm-2", "No Mail", "", frozenset({"contracts_manager"})),
        DirectoryUser("cm-3", "Ali Lead", "Owner@Tenant.test", frozenset({"contracts_manager"})),
        DirectoryUser("viewer-1", "Vic Viewer", "vic@tenant.test", frozenset({"viewer"})),
    ]
    if owner:
        users.insert(
            0, DirectoryUser(OWNER, "Omar Owner", "owner@tenant.test", frozenset({"project_user"}))
        )
    return FakeDirectory({tenant: users})


def worker(directory: Directory, mailer: MemoryMailer | None = None) -> WorkerContext:
    return WorkerContext(
        store=ObjectStore.from_settings(),
        backends=FixedBackends(FakeBackend()),
        directory=directory,
        mailer=mailer if mailer is not None else MemoryMailer(),
    )


async def start_clock(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tenant: uuid.UUID,
    *,
    language: str = "en",
    event_day: date = EVENT_DAY,
) -> tuple[SeededContract, uuid.UUID]:
    seeded = await seed_contract(owner_engine, store, tenant)
    if language != "en":
        async with owner_engine.begin() as conn:
            await conn.execute(
                text("update contracts set governing_language = :l where id = :c"),
                {"l": language, "c": seeded.contract_id},
            )
    (duty,) = await add_register(owner_engine, seeded, [("20.2.1", "notice_to_send", "confirmed")])
    event_id = await add_event(owner_engine, seeded, duty, event_day)
    async with tenant_session(tenant) as session:
        clock = await clocks.confirm_event(
            session,
            make_user(tenant),
            event_id,
            start_date=None,
            owner_user_id=OWNER,
            directory=owners(tenant),
        )
    return seeded, clock.id


async def make_due(owner_engine: AsyncEngine, clock_id: uuid.UUID, *steps: str) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update reminder_steps set send_at = now() - interval '1 minute' "
                "where clock_id = :c and step = any(:s) and status = 'pending'"
            ),
            {"c": clock_id, "s": list(steps)},
        )


async def step_row(owner_engine: AsyncEngine, clock_id: uuid.UUID, step: str) -> Any:
    async with owner_engine.connect() as conn:
        return (
            await conn.execute(
                text(
                    "select id, generation, status, reason, attempts, lease_until, sent_at, "
                    "send_at, extract(epoch from send_at - now()) as wait "
                    "from reminder_steps where clock_id = :c and step = :s "
                    "order by generation desc limit 1"
                ),
                {"c": clock_id, "s": step},
            )
        ).one()


async def expire_lease(owner_engine: AsyncEngine, clock_id: uuid.UUID) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update reminder_steps set lease_until = now() - interval '1 second' "
                "where clock_id = :c and status = 'sending'"
            ),
            {"c": clock_id},
        )


async def test_due_step_sent_once_to_owner_and_managers(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    await make_due(owner_engine, clock_id, "d14")
    mailer = MemoryMailer()
    ctx = worker(people(tenant), mailer)

    assert await send_due_reminders(ctx) == 1

    (mail,) = mailer.sent
    # Owner first; then managers with an address; the owner's address once; no viewer.
    assert mail.to == ["owner@tenant.test", "sara@tenant.test"]
    assert "20.2.1 Duty 20.2.1" in mail.subject
    assert "27 days left" in mail.subject
    assert "Omar Owner" in mail.text
    assert f"http://localhost:3000/en/notices/{clock_id}" in mail.text
    row = await step_row(owner_engine, clock_id, "d14")
    assert (row.status, row.reason, row.attempts, row.lease_until) == ("sent", None, 1, None)
    assert row.sent_at is not None

    # Sent exactly once: the next poll finds nothing, and the other steps are not due.
    assert await send_due_reminders(ctx) == 0
    assert len(mailer.sent) == 1
    assert (await step_row(owner_engine, clock_id, "d7")).status == "pending"


async def test_two_concurrent_senders_send_each_step_once(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    clock_ids = []
    for day in (EVENT_DAY, date(2027, 3, 1)):
        _, clock_id = await start_clock(owner_engine, store, tenant, event_day=day)
        await make_due(owner_engine, clock_id, "d14", "d7", "d3")
        clock_ids.append(clock_id)
    mailers = [MemoryMailer(), MemoryMailer()]

    async def drain(ctx: WorkerContext) -> int:
        total = 0
        while sent := await send_due_reminders(ctx, max_rows=1):
            total += sent
            await asyncio.sleep(0)
        return total

    totals = await asyncio.gather(*(drain(worker(people(tenant), m)) for m in mailers))

    assert sum(totals) == 6
    assert sum(len(m.sent) for m in mailers) == 6
    for clock_id in clock_ids:
        for step in ("d14", "d7", "d3"):
            row = await step_row(owner_engine, clock_id, step)
            assert (row.status, row.attempts) == ("sent", 1)
    links = sorted(m.text.split("notices/")[1].split()[0] for ms in mailers for m in ms.sent)
    assert links == sorted([str(c) for c in clock_ids] * 3)


async def test_expired_lease_resent_with_reason(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    await make_due(owner_engine, clock_id, "d14")
    mailer = MemoryMailer()
    ctx = worker(people(tenant), mailer)

    # A worker claims the step and dies (perhaps after its SMTP server took the email).
    (dead,) = await claim_due(50)
    assert dead.attempts == 1
    # A live lease is not taken by another worker.
    assert await send_due_reminders(ctx) == 0
    assert (await step_row(owner_engine, clock_id, "d14")).status == "sending"

    await expire_lease(owner_engine, clock_id)
    assert await send_due_reminders(ctx) == 1

    assert len(mailer.sent) == 1
    row = await step_row(owner_engine, clock_id, "d14")
    assert (row.status, row.reason, row.attempts) == ("sent", "resent after interruption", 2)
    # The dead worker coming back late finds the step no longer its own and sends nothing.
    assert await send_step(dead, ctx) is False
    assert len(mailer.sent) == 1


async def test_expired_lease_on_last_attempt_fails_with_reason(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    await make_due(owner_engine, clock_id, "d14")
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update reminder_steps set status = 'sending', attempts = 5, "
                "lease_until = now() - interval '1 second' where clock_id = :c and step = 'd14'"
            ),
            {"c": clock_id},
        )

    assert await claim_due(50) == []

    row = await step_row(owner_engine, clock_id, "d14")
    assert row.status == "failed"
    assert row.reason == "interrupted on the last attempt; it may or may not have been sent"


async def test_step_of_withdrawn_clock_cancelled(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    await make_due(owner_engine, clock_id, "d14")
    mailer = MemoryMailer()
    ctx = worker(people(tenant), mailer)

    # The worker has claimed the step when a person withdraws the clock; withdraw leaves a
    # step being sent to the worker, which must not send it.
    (claimed,) = await claim_due(50)
    async with tenant_session(tenant) as session:
        await clocks.withdraw(session, make_user(tenant), clock_id, "Settled on site.")

    assert await send_step(claimed, ctx) is False

    assert mailer.sent == []
    row = await step_row(owner_engine, clock_id, "d14")
    assert (row.status, row.reason, row.lease_until) == (
        "cancelled",
        "clock no longer running",
        None,
    )
    # The other steps were cancelled by the withdrawal itself.
    assert (await step_row(owner_engine, clock_id, "d7")).reason == "clock withdrawn"


async def test_step_of_an_old_generation_cancelled(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    await make_due(owner_engine, clock_id, "d14")
    mailer = MemoryMailer()
    ctx = worker(people(tenant), mailer)

    (claimed,) = await claim_due(50)
    async with tenant_session(tenant) as session:
        await clocks.edit_start(
            session, make_user(tenant), clock_id, date(2027, 3, 2), "Letter was dated earlier."
        )
    await expire_lease(owner_engine, clock_id)

    # Whether the claiming worker carries on or a reclaim picks the step up, nothing is sent.
    assert await send_step(claimed, ctx) is False
    assert await send_due_reminders(ctx) == 0

    assert mailer.sent == []
    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text("select generation, status, reason from reminder_steps where id = :id"),
                {"id": claimed.id},
            )
        ).one()
    assert (row.generation, row.status, row.reason) == (1, "cancelled", "start date changed")


class FailingMailer(MemoryMailer):
    async def send(self, to: list[str], subject: str, text: str, html: str) -> None:
        raise ConnectionRefusedError("smtp down: owner@tenant.test")


async def test_smtp_failure_retries_then_failed(
    reminder_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)  # logs at every level carry ids, never an address
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    ctx = worker(people(tenant), FailingMailer())

    for attempt in range(1, 6):
        await make_due(owner_engine, clock_id, "d14")
        assert await send_due_reminders(ctx) == 0
        row = await step_row(owner_engine, clock_id, "d14")
        assert row.attempts == attempt
        if attempt < 5:
            assert row.status == "pending"
            assert row.reason == (
                f"email send failed (ConnectionRefusedError) (attempt {attempt}); will retry"
            )
            # Back off 5 min * attempts from now (the step was overdue to send).
            assert 5 * 60 * attempt - 5 <= row.wait <= 5 * 60 * attempt + 5
            assert await send_due_reminders(ctx) == 0  # not due again yet

    assert row.status == "failed"
    assert row.reason == "email send failed (ConnectionRefusedError); gave up after 5 attempts"
    await make_due(owner_engine, clock_id, "d14")
    assert await claim_due(50) == []
    # Logs carry ids, never an address.
    assert "owner@tenant.test" not in caplog.text


class DownDirectory:
    async def users(self, tenant_id: uuid.UUID) -> list[DirectoryUser]:
        raise DirectoryUnavailableError("Keycloak returned HTTP 503")


async def test_directory_unavailable_retries_like_a_send_failure(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    await make_due(owner_engine, clock_id, "d14")
    mailer = MemoryMailer()

    assert await send_due_reminders(worker(DownDirectory(), mailer)) == 0

    row = await step_row(owner_engine, clock_id, "d14")
    assert (row.status, row.attempts) == ("pending", 1)
    assert row.reason == "user directory unavailable (attempt 1); will retry"
    assert mailer.sent == []

    await make_due(owner_engine, clock_id, "d14")
    assert await send_due_reminders(worker(people(tenant), mailer)) == 1
    row = await step_row(owner_engine, clock_id, "d14")
    assert (row.status, row.reason, row.attempts) == ("sent", None, 2)


async def test_no_recipients_fails_with_reason(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    await make_due(owner_engine, clock_id, "d14")
    nobody = FakeDirectory(
        {tenant: [DirectoryUser(OWNER, "Omar", "", frozenset({"contracts_manager"}))]}
    )
    mailer = MemoryMailer()

    assert await send_due_reminders(worker(nobody, mailer)) == 0

    row = await step_row(owner_engine, clock_id, "d14")
    assert (row.status, row.reason) == ("failed", "no recipients")
    assert mailer.sent == []


async def test_owner_missing_sends_to_managers_with_reason(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    await make_due(owner_engine, clock_id, "d14")
    mailer = MemoryMailer()

    assert await send_due_reminders(worker(people(tenant, owner=False), mailer)) == 1

    (mail,) = mailer.sent
    assert mail.to == ["sara@tenant.test", "Owner@Tenant.test"]
    assert "Not found in the user directory" in mail.text
    row = await step_row(owner_engine, clock_id, "d14")
    assert (row.status, row.reason) == ("sent", "owner not found in directory")


async def test_email_contains_no_contract_text(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    seeded, clock_id = await start_clock(owner_engine, store, tenant)
    letter_id, letter_doc = await seed_letter(owner_engine, store, seeded)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update notice_duties set trigger_text = :t, consequence = :t, "
                "legal_note = :t, awareness_rule = :t, "
                "citations = jsonb_set(citations, '{0,cited_text}', to_jsonb(cast(:c as text))) "
                "where contract_id = :k"
            ),
            {"t": TRIGGER_TEXT, "c": CITED_TEXT, "k": seeded.contract_id},
        )
        await conn.execute(
            text(
                "update possible_events set what = :w, letter_id = :l, source = 'ai', "
                "confidence = 'high', citations = cast(:cit as jsonb) where contract_id = :k"
            ),
            {
                "w": LETTER_WHAT,
                "l": letter_id,
                "k": seeded.contract_id,
                "cit": json.dumps(
                    [
                        {
                            "document_id": str(letter_doc),
                            "document_title": "Letter 7",
                            "start_page": 1,
                            "end_page": 1,
                            "cited_text": LETTER_CITED,
                        }
                    ]
                ),
            },
        )
    await make_due(owner_engine, clock_id, "d14")
    mailer = MemoryMailer()

    assert await send_due_reminders(worker(people(tenant), mailer)) == 1

    (mail,) = mailer.sent
    for part in (mail.subject, mail.text, mail.html):
        assert "SECRET" not in part
        for secret in (TRIGGER_TEXT, LETTER_WHAT, CITED_TEXT, LETTER_CITED):
            assert secret not in part


async def test_arabic_email_rtl_and_dual_date(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant, language="ar")
    await make_due(owner_engine, clock_id, "d14")
    mailer = MemoryMailer()

    assert await send_due_reminders(worker(people(tenant), mailer)) == 1

    (mail,) = mailer.sent
    assert '<html lang="ar" dir="rtl">' in mail.html
    assert 'dir="rtl"' in mail.html.split("<body", 1)[1]
    # 31 March 2027 falls in Shawwal 1448 (Umm al-Qura); both calendars, in Arabic.
    assert "31 مارس 2027م" in mail.text
    assert "1448هـ" in mail.text
    assert "المتبقي 27 يومًا" in mail.subject
    assert f"http://localhost:3000/ar/notices/{clock_id}" in mail.text
    assert f'href="http://localhost:3000/ar/notices/{clock_id}"' in mail.html


async def test_new_deadline_for_an_overdue_clock_says_overdue(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    # Started 1 Feb: due 1 Mar, already 3 days overdue at NOW; every step is skipped and one
    # new_deadline step goes out at once.
    _, clock_id = await start_clock(owner_engine, store, tenant, event_day=date(2027, 2, 1))
    await make_due(owner_engine, clock_id, "new_deadline")
    mailer = MemoryMailer()

    assert await send_due_reminders(worker(people(tenant), mailer)) == 1

    (mail,) = mailer.sent
    assert mail.subject.startswith("New deadline:")
    assert "overdue by 3 days" in mail.subject
    assert "left" not in mail.subject


async def test_claim_returns_ids_and_leases_for_10_minutes(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """The claim hands back only ids, the tenant and the attempt count."""
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    await make_due(owner_engine, clock_id, "d14", "d7")

    claimed = await claim_due(1)

    row = await step_row(owner_engine, clock_id, "d14")
    assert claimed == [ClaimedStep(row.id, tenant, 1)]
    assert row.status == "sending"
    assert 590 <= (row.lease_until - row.send_at).total_seconds() - 60 <= 610
    assert reminders.MAX_ATTEMPTS == 5


async def test_claim_function_runs_as_bina_queue(owner_engine: AsyncEngine) -> None:
    """Owned by the NOLOGIN queue role (FORCE RLS hides rows from the owner in production),
    and executable by the runtime role only."""
    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "select pg_get_userbyid(p.proowner) as owner, p.prosecdef, "
                    "has_function_privilege('bina_app', p.oid, 'execute') as app, "
                    "has_function_privilege('public', p.oid, 'execute') as anyone "
                    "from pg_proc p where p.proname = 'claim_due_reminders'"
                )
            )
        ).one()
    assert (row.owner, row.prosecdef, row.app, row.anyone) == ("bina_queue", True, True, False)


async def maybe_delivered(owner_engine: AsyncEngine, step_id: uuid.UUID) -> bool:
    async with owner_engine.connect() as conn:
        flag: bool = (
            await conn.execute(
                text("select maybe_delivered from reminder_steps where id = :id"), {"id": step_id}
            )
        ).scalar_one()
    return flag


class ExpiringDirectory:
    """Lets the lease run out between prepare and send (no lock is held then)."""

    def __init__(self, inner: FakeDirectory, owner_engine: AsyncEngine, clock_id: uuid.UUID):
        self.inner, self.owner_engine, self.clock_id = inner, owner_engine, clock_id

    async def users(self, tenant_id: uuid.UUID) -> list[DirectoryUser]:
        await expire_lease(self.owner_engine, self.clock_id)
        return await self.inner.users(tenant_id)


class ClaimingMailer(MemoryMailer):
    """While the step is being sent (its row locked), another worker tries to claim it."""

    def __init__(self) -> None:
        super().__init__()
        self.claims_seen: list[list[ClaimedStep]] = []

    async def send(self, to: list[str], subject: str, text: str, html: str) -> None:
        self.claims_seen.append(await asyncio.wait_for(claim_due(50), timeout=5))
        await super().send(to, subject, text, html)


async def test_reclaim_while_a_send_holds_the_row_lock_gets_nothing(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    await make_due(owner_engine, clock_id, "d14")
    mailer = ClaimingMailer()
    ctx = worker(ExpiringDirectory(people(tenant), owner_engine, clock_id), mailer)

    assert await send_due_reminders(ctx) == 1

    # The lease had expired, yet the claim skipped the locked row and did not wait for it.
    assert mailer.claims_seen == [[]]
    assert len(mailer.sent) == 1
    row = await step_row(owner_engine, clock_id, "d14")
    assert (row.status, row.reason, row.attempts) == ("sent", None, 1)
    assert await claim_due(50) == []


async def test_last_attempt_sweep_skips_a_locked_step_and_keeps_its_reason(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update reminder_steps set status = 'sending', attempts = 5, "
                "send_at = now() - interval '1 hour', "
                "lease_until = now() - interval '1 second' where clock_id = :c and step = 'd14'"
            ),
            {"c": clock_id},
        )
    step_id = (await step_row(owner_engine, clock_id, "d14")).id
    real_failure = "email send failed (SMTPDataError); gave up after 5 attempts"

    # A worker holds the step mid-send; the sweep must neither wait for it nor overwrite it.
    async with owner_engine.connect() as holder:
        await holder.begin()
        await holder.execute(
            text("select 1 from reminder_steps where id = :id for update"), {"id": step_id}
        )
        assert await asyncio.wait_for(claim_due(50), timeout=5) == []
        await holder.execute(
            text(
                "update reminder_steps set status = 'failed', reason = :r, lease_until = null "
                "where id = :id"
            ),
            {"r": real_failure, "id": step_id},
        )
        await holder.commit()

    assert await claim_due(50) == []
    row = await step_row(owner_engine, clock_id, "d14")
    assert (row.status, row.reason) == ("failed", real_failure)


async def test_resent_label_survives_a_failed_resend(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    await make_due(owner_engine, clock_id, "d14")
    await claim_due(50)  # a worker takes it and dies
    await expire_lease(owner_engine, clock_id)

    assert await send_due_reminders(worker(people(tenant), FailingMailer())) == 0

    row = await step_row(owner_engine, clock_id, "d14")
    assert row.status == "pending"
    assert row.reason == (
        "email send failed (ConnectionRefusedError) (attempt 2); will retry; "
        "an earlier attempt may have been delivered"
    )
    await make_due(owner_engine, clock_id, "d14")
    mailer = MemoryMailer()
    assert await send_due_reminders(worker(people(tenant), mailer)) == 1
    row = await step_row(owner_engine, clock_id, "d14")
    assert (row.status, row.reason, row.attempts) == ("sent", "resent after interruption", 3)
    assert await maybe_delivered(owner_engine, row.id)


async def test_resent_label_survives_a_cancel(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    await make_due(owner_engine, clock_id, "d14")
    await claim_due(50)
    await expire_lease(owner_engine, clock_id)
    (reclaimed,) = await claim_due(50)
    async with tenant_session(tenant) as session:
        await clocks.withdraw(session, make_user(tenant), clock_id, "Settled on site.")

    assert await send_step(reclaimed, worker(people(tenant))) is False

    row = await step_row(owner_engine, clock_id, "d14")
    assert (row.status, row.reason) == (
        "cancelled",
        "clock no longer running; an earlier attempt may have been delivered",
    )


class TimingOutMailer(MemoryMailer):
    async def send(self, to: list[str], subject: str, text: str, html: str) -> None:
        raise TimeoutError  # e.g. no reply after DATA: the server may have taken it


async def test_send_cut_off_after_it_started_is_recorded_as_maybe_delivered(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    await make_due(owner_engine, clock_id, "d14")

    assert await send_due_reminders(worker(people(tenant), TimingOutMailer())) == 0

    row = await step_row(owner_engine, clock_id, "d14")
    assert (row.status, row.reason) == (
        "pending",
        "email send failed (TimeoutError) (attempt 1); will retry; "
        "an earlier attempt may have been delivered",
    )
    await make_due(owner_engine, clock_id, "d14")
    assert await send_due_reminders(worker(people(tenant))) == 1
    row = await step_row(owner_engine, clock_id, "d14")
    assert (row.status, row.reason) == ("sent", "resent after interruption")


async def test_refused_connection_is_not_maybe_delivered(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    await make_due(owner_engine, clock_id, "d14")
    await send_due_reminders(worker(people(tenant), FailingMailer()))
    await make_due(owner_engine, clock_id, "d14")

    assert await send_due_reminders(worker(people(tenant))) == 1

    row = await step_row(owner_engine, clock_id, "d14")
    assert (row.status, row.reason) == ("sent", None)
    assert not await maybe_delivered(owner_engine, row.id)


async def test_unexpected_error_before_sending_goes_back_to_pending(
    reminder_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    await make_due(owner_engine, clock_id, "d14")

    def broken(*args: object) -> tuple[str, str, str]:
        raise RuntimeError("render bug")

    monkeypatch.setattr(reminders, "render_reminder", broken)
    mailer = MemoryMailer()

    assert await send_due_reminders(worker(people(tenant), mailer)) == 0

    assert mailer.sent == []
    row = await step_row(owner_engine, clock_id, "d14")
    assert (row.status, row.reason, row.lease_until) == (
        "pending",
        "worker error (RuntimeError) (attempt 1); will retry",
        None,
    )
    assert not await maybe_delivered(owner_engine, row.id)


async def test_error_after_the_mail_server_took_it_is_maybe_delivered(
    reminder_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    await make_due(owner_engine, clock_id, "d14")

    def lost(*args: object) -> str | None:
        raise RuntimeError("commit lost")

    monkeypatch.setattr(reminders, "_sent_reason", lost)
    mailer = MemoryMailer()

    assert await send_due_reminders(worker(people(tenant), mailer)) == 0

    assert len(mailer.sent) == 1
    row = await step_row(owner_engine, clock_id, "d14")
    assert (row.status, row.reason) == (
        "pending",
        "worker error (RuntimeError) (attempt 1); will retry; "
        "an earlier attempt may have been delivered",
    )


class StatusMailer(MemoryMailer):
    """Records, at each send, how many of the clock's steps are leased."""

    def __init__(self, owner_engine: AsyncEngine, clock_id: uuid.UUID) -> None:
        super().__init__()
        self.owner_engine, self.clock_id = owner_engine, clock_id
        self.leased: list[int] = []

    async def send(self, to: list[str], subject: str, body: str, html: str) -> None:
        async with self.owner_engine.connect() as conn:
            count: int = (
                await conn.execute(
                    sql(
                        "select count(*) from reminder_steps "
                        "where clock_id = :c and status = 'sending'"
                    ),
                    {"c": self.clock_id},
                )
            ).scalar_one()
        self.leased.append(count)
        await super().send(to, subject, body, html)


async def test_batch_claims_each_step_just_before_sending_it(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    await make_due(owner_engine, clock_id, "d14", "d7", "d3")
    mailer = StatusMailer(owner_engine, clock_id)

    assert await send_due_reminders(worker(people(tenant), mailer)) == 3

    # No step waits leased behind another: only the one being sent holds a lease.
    assert mailer.leased == [1, 1, 1]
    for step in ("d14", "d7", "d3"):
        row = await step_row(owner_engine, clock_id, step)
        assert (row.status, row.reason, row.attempts) == ("sent", None, 1)


async def test_owner_without_email_is_noted_and_managers_emailed(
    reminder_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = reminder_tenants[0]
    _, clock_id = await start_clock(owner_engine, store, tenant)
    await make_due(owner_engine, clock_id, "d14")
    directory = FakeDirectory(
        {
            tenant: [
                DirectoryUser(OWNER, "Omar Owner", "", frozenset({"project_user"})),
                DirectoryUser(
                    "cm-1", "Sara Manager", "sara@tenant.test", frozenset({"contracts_manager"})
                ),
            ]
        }
    )
    mailer = MemoryMailer()

    assert await send_due_reminders(worker(directory, mailer)) == 1

    (mail,) = mailer.sent
    assert mail.to == ["sara@tenant.test"]
    assert "Omar Owner" in mail.text
    row = await step_row(owner_engine, clock_id, "d14")
    assert (row.status, row.reason) == ("sent", "owner has no email address")


async def test_reclaim_never_takes_a_6th_attempt(owner_engine: AsyncEngine) -> None:
    """The reclaim branch itself is bounded at 5 attempts, not only the sweep before it: a
    5th-attempt step the sweep passed by (locked at that moment) is never leased again."""
    async with owner_engine.connect() as conn:
        definition = (
            await conn.execute(
                text("select pg_get_functiondef('claim_due_reminders(int)'::regprocedure)")
            )
        ).scalar_one()
    reclaim = "(c.status = 'sending' and c.lease_until < now() and c.attempts < 5)"
    assert reclaim in " ".join(definition.split())
