"""Expiry and grace warning emails: each step once, only the latest missed step, no duplicates."""

import asyncio
import logging
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends
from app.db import get_engine, tenant_session
from app.directory import DirectoryUser, FakeDirectory
from app.documents.storage import ObjectStore
from app.licensing import state, warnings
from app.licensing.warnings import due_steps, run_licence_warnings, send_licence_warnings
from app.mail import MemoryMailer, SentMail
from app.worker.handlers import WorkerContext
from tests.licensing.conftest import accept

ENDS = date(2026, 12, 31)
# The day each step becomes due for a licence ending 2026-12-31 with the default 30 grace days.
D30, D14, D7, D0 = date(2026, 12, 1), date(2026, 12, 17), date(2026, 12, 24), date(2026, 12, 31)
GRACE_START, GRACE_END = date(2027, 1, 1), date(2027, 1, 31)
RIYADH = ZoneInfo("Asia/Riyadh")
AR_NO_NEW_DEADLINES = "لن يتم تتبّع المواعيد النهائية الجديدة."


def at(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 9, tzinfo=RIYADH)


@pytest.fixture(autouse=True)
def fresh_throttle(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(warnings, "_last_run", None)
    yield


@pytest.fixture(autouse=True)
def only_own_tenants(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """A warning run here checks only the test's own tenants (``lic_tenants``), none at all in a
    test without them. The database is shared with local development: a run over every tenant
    on a made-up day in 2027 would move each tenant's ``licence_clock`` forward (FW-R4)."""
    every_tenant = warnings._licence_tenants

    async def own() -> list[uuid.UUID]:
        mine = (
            set(request.getfixturevalue("lic_tenants"))
            if "lic_tenants" in request.fixturenames
            else set()
        )
        return [t for t in await every_tenant() if t in mine]

    monkeypatch.setattr(warnings, "_licence_tenants", own)


def set_today(monkeypatch: pytest.MonkeyPatch, day: date) -> None:
    monkeypatch.setattr(state, "now", lambda: at(day))


def admins(*tenants: uuid.UUID) -> FakeDirectory:
    users = [
        DirectoryUser("a1", "Ada Admin", "ada@tenant.test", frozenset({"admin"})),
        DirectoryUser("a2", "Ben Admin", "Ben@Tenant.test", frozenset({"admin", "viewer"})),
        DirectoryUser("a3", "No Mail", "", frozenset({"admin"})),
        DirectoryUser("c1", "Cy Manager", "cy@tenant.test", frozenset({"contracts_manager"})),
        DirectoryUser("v1", "Vic Viewer", "vic@tenant.test", frozenset({"viewer"})),
    ]
    return FakeDirectory({tenant: list(users) for tenant in tenants})


def context(directory: FakeDirectory, mailer: Any) -> WorkerContext:
    return WorkerContext(
        store=ObjectStore.from_settings(),
        backends=FixedBackends(FakeBackend()),
        directory=directory,
        mailer=mailer,
    )


async def notices(tenant: uuid.UUID) -> dict[str, tuple[str, str | None]]:
    async with tenant_session(tenant) as session:
        rows = await session.execute(text("select step, status, reason from licence_notices"))
        return {row.step: (row.status, row.reason) for row in rows}


async def run(ctx: WorkerContext, day: date) -> int:
    """One worker pass on ``day``, as if 15 minutes had passed since the last one."""
    warnings._last_run = None
    return await send_licence_warnings(ctx, now=at(day))


async def licence_ending_2026(tenant: uuid.UUID, monkeypatch: pytest.MonkeyPatch) -> None:
    set_today(monkeypatch, date(2026, 6, 1))
    await accept(tenant, starts_on="2026-01-01", ends_on="2026-12-31")


# --- due_steps -----------------------------------------------------------------------------


def test_due_steps_dates() -> None:
    assert due_steps(ENDS, 30, date(2026, 11, 30)) == []
    assert due_steps(ENDS, 30, D30) == ["d30"]
    assert due_steps(ENDS, 30, D14 - timedelta(days=1)) == ["d30"]
    assert due_steps(ENDS, 30, D14) == ["d30", "d14"]
    assert due_steps(ENDS, 30, D7) == ["d30", "d14", "d7"]
    assert due_steps(ENDS, 30, D0) == ["d30", "d14", "d7", "d0"]
    assert due_steps(ENDS, 30, GRACE_START) == ["d30", "d14", "d7", "d0", "grace_start"]
    assert due_steps(ENDS, 30, GRACE_END - timedelta(days=1)) == [
        "d30",
        "d14",
        "d7",
        "d0",
        "grace_start",
    ]
    all_steps = ["d30", "d14", "d7", "d0", "grace_start", "grace_end"]
    assert due_steps(ENDS, 30, GRACE_END) == all_steps
    assert due_steps(ENDS, 30, date(2030, 1, 1)) == all_steps


def test_due_steps_without_grace_period() -> None:
    """With no grace days read-only starts the day after the end: both steps fall on that day."""
    assert due_steps(ENDS, 0, D0) == ["d30", "d14", "d7", "d0"]
    assert due_steps(ENDS, 0, GRACE_START) == ["d30", "d14", "d7", "d0", "grace_start", "grace_end"]


# --- sending -------------------------------------------------------------------------------


async def test_each_step_sent_once_to_admins(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = lic_tenants[0]
    mailer = MemoryMailer()
    ctx = context(admins(tenant), mailer)
    await licence_ending_2026(tenant, monkeypatch)
    expected = [
        (D30, "d30", "Project 3D AI licence ends in 30 days"),
        (D14, "d14", "Project 3D AI licence ends in 14 days"),
        (D7, "d7", "Project 3D AI licence ends in 7 days"),
        (D0, "d0", "Project 3D AI licence ends today"),
        (
            GRACE_START,
            "grace_start",
            "Project 3D AI licence has ended: 30-day grace period started",
        ),
        (
            GRACE_END,
            "grace_end",
            "Project 3D AI is now read-only: new deadlines are no longer tracked",
        ),
    ]
    for count, (day, step, subject) in enumerate(expected, start=1):
        set_today(monkeypatch, day)
        assert await run(ctx, day) == 1, step
        assert await run(ctx, day) == 0, step  # the second run finds it already done
        assert len(mailer.sent) == count
        mail: SentMail = mailer.sent[-1]
        assert mail.subject == subject
        assert sorted(mail.to, key=str.casefold) == ["ada@tenant.test", "Ben@Tenant.test"]
        assert "/en/admin/licence" in mail.text
    assert {s: status for s, (status, _) in (await notices(tenant)).items()} == dict.fromkeys(
        (step for _, step, _ in expected), "sent"
    )


async def test_only_latest_missed_step_sent_others_skipped(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = lic_tenants[0]
    mailer = MemoryMailer()
    ctx = context(admins(tenant), mailer)
    await licence_ending_2026(tenant, monkeypatch)
    late = date(2027, 1, 5)  # the worker was down since before the first warning
    set_today(monkeypatch, late)
    assert await run(ctx, late) == 1
    assert [m.subject for m in mailer.sent] == [
        "Project 3D AI licence has ended: 30-day grace period started"
    ]
    recorded = await notices(tenant)
    assert recorded["grace_start"] == ("sent", None)
    for step in ("d30", "d14", "d7", "d0"):
        assert recorded[step] == ("skipped", "superseded by a later step")
    assert "grace_end" not in recorded
    assert await run(ctx, late) == 0
    assert len(mailer.sent) == 1


async def test_renewed_licence_stops_old_steps(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = lic_tenants[0]
    mailer = MemoryMailer()
    ctx = context(admins(tenant), mailer)
    await licence_ending_2026(tenant, monkeypatch)
    day = date(2026, 12, 20)  # d30 and d14 are due on the old licence
    set_today(monkeypatch, day)
    await accept(
        tenant,
        licence_id="LIC-2026-002",
        issued_at="2026-12-10T00:00:00+00:00",
        starts_on="2026-01-01",
        ends_on="2027-12-31",
    )
    assert await run(ctx, day) == 0
    assert mailer.sent == []
    assert await notices(tenant) == {}


async def test_renewal_after_a_warning_warns_again_only_for_the_new_end(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = lic_tenants[0]
    mailer = MemoryMailer()
    ctx = context(admins(tenant), mailer)
    await licence_ending_2026(tenant, monkeypatch)
    set_today(monkeypatch, D30)
    assert await run(ctx, D30) == 1
    await accept(
        tenant,
        licence_id="LIC-2026-002",
        issued_at="2026-12-02T00:00:00+00:00",
        starts_on="2026-01-01",
        ends_on="2027-12-31",
    )
    assert await run(ctx, D30) == 0
    new_d30 = date(2027, 12, 1)
    set_today(monkeypatch, new_d30)
    assert await run(ctx, new_d30) == 1  # the new licence has its own steps
    assert len(mailer.sent) == 2


async def test_two_concurrent_runs_send_once(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = lic_tenants[0]

    class SlowMailer(MemoryMailer):
        async def send(self, to: list[str], subject: str, text: str, html: str) -> None:
            await asyncio.sleep(0.2)  # the other run claims, finds it taken and gives up
            await super().send(to, subject, text, html)

    mailer = SlowMailer()
    ctx = context(admins(tenant), mailer)
    await licence_ending_2026(tenant, monkeypatch)
    set_today(monkeypatch, D7)
    results = await asyncio.gather(
        run_licence_warnings(ctx, now=at(D7)), run_licence_warnings(ctx, now=at(D7))
    )
    assert sorted(results) == [0, 1]
    assert len(mailer.sent) == 1


class FailingMailer(MemoryMailer):
    def __init__(self, failure: BaseException) -> None:
        super().__init__()
        self.failure: BaseException | None = failure

    async def send(self, to: list[str], subject: str, text: str, html: str) -> None:
        if self.failure is not None:
            raise self.failure
        await super().send(to, subject, text, html)


async def test_smtp_failure_retried_next_run(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = lic_tenants[0]
    mailer = FailingMailer(ConnectionRefusedError("mail server down"))
    ctx = context(admins(tenant), mailer)
    await licence_ending_2026(tenant, monkeypatch)
    set_today(monkeypatch, D14)
    assert await run(ctx, D14) == 0
    assert "d14" not in await notices(tenant)  # the claim was released: nothing says it went out
    mailer.failure = None
    assert await run(ctx, D14) == 1
    assert [m.subject for m in mailer.sent] == ["Project 3D AI licence ends in 14 days"]
    assert (await notices(tenant))["d14"][0] == "sent"


async def test_failed_send_keeps_superseded_steps_skipped_and_retries_the_latest(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = lic_tenants[0]
    mailer = FailingMailer(ConnectionRefusedError("mail server down"))
    ctx = context(admins(tenant), mailer)
    await licence_ending_2026(tenant, monkeypatch)
    set_today(monkeypatch, D7)
    assert await run(ctx, D7) == 0
    assert {s: v[0] for s, v in (await notices(tenant)).items()} == {
        "d30": "skipped",
        "d14": "skipped",
    }
    mailer.failure = None
    assert await run(ctx, D7) == 1
    assert [m.subject for m in mailer.sent] == ["Project 3D AI licence ends in 7 days"]


async def test_ambiguous_send_failure_counts_as_sent_and_is_not_repeated(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = lic_tenants[0]
    mailer = FailingMailer(TimeoutError())  # may have reached the recipients
    ctx = context(admins(tenant), mailer)
    await licence_ending_2026(tenant, monkeypatch)
    set_today(monkeypatch, D7)
    assert await run(ctx, D7) == 0
    status, reason = (await notices(tenant))["d7"]
    assert status == "sent"
    assert reason is not None and "may have been delivered" in reason
    mailer.failure = None
    assert await run(ctx, D7) == 0
    assert mailer.sent == []


async def test_no_database_transaction_is_open_while_the_email_is_sent(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch, owner_engine: AsyncEngine
) -> None:
    tenant = lic_tenants[0]
    seen: list[int] = []

    class WatchingMailer(MemoryMailer):
        async def send(self, to: list[str], subject: str, text_: str, html: str) -> None:
            async with owner_engine.connect() as conn:
                result = await conn.execute(
                    text(
                        "select count(*) from pg_stat_activity "
                        "where datname = current_database() "
                        "and state like 'idle in transaction%' and pid <> pg_backend_pid()"
                    )
                )
                seen.append(result.scalar_one())
            await super().send(to, subject, text_, html)

    mailer = WatchingMailer()
    ctx = context(admins(tenant), mailer)
    await licence_ending_2026(tenant, monkeypatch)
    set_today(monkeypatch, D0)
    assert await run(ctx, D0) == 1
    assert seen == [0]


async def test_grace_end_email_says_new_deadlines_not_tracked_en_and_ar(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = lic_tenants[0]
    mailer = MemoryMailer()
    ctx = context(admins(tenant), mailer)
    await licence_ending_2026(tenant, monkeypatch)
    set_today(monkeypatch, GRACE_END)
    assert await run(ctx, GRACE_END) == 1
    (mail,) = mailer.sent
    for body in (mail.text, mail.html):
        assert "New deadlines are no longer tracked." in body
        assert AR_NO_NEW_DEADLINES in body


async def test_no_licence_no_email(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    mailer = MemoryMailer()
    ctx = context(admins(*lic_tenants), mailer)
    set_today(monkeypatch, GRACE_END)
    assert await run(ctx, GRACE_END) == 0  # lic_tenants hold no licence at all
    assert mailer.sent == []
    assert await notices(lic_tenants[0]) == {}


async def test_licence_tenants_lists_each_tenant_with_a_licence_once(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    await licence_ending_2026(lic_tenants[0], monkeypatch)
    await accept(
        lic_tenants[0],
        licence_id="LIC-2026-002",
        issued_at="2026-02-01T00:00:00+00:00",
        starts_on="2026-01-01",
        ends_on="2027-12-31",
    )
    async with get_engine().begin() as conn:
        found = [row[0] for row in await conn.execute(text("select licence_tenants()"))]
    assert found.count(lic_tenants[0]) == 1
    assert lic_tenants[1] not in found
    async with get_engine().begin() as conn:  # no tenant is set: a plain read still sees nothing
        assert (await conn.execute(text("select count(*) from licences"))).scalar_one() == 0


async def test_tenant_without_an_admin_email_logs_the_tenant_and_records_nothing(
    lic_tenants: list[uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    tenant = lic_tenants[0]
    mailer = MemoryMailer()
    viewers = FakeDirectory(
        {tenant: [DirectoryUser("v1", "Vic", "vic@tenant.test", frozenset({"viewer"}))]}
    )
    ctx = context(viewers, mailer)
    await licence_ending_2026(tenant, monkeypatch)
    set_today(monkeypatch, D30)
    with caplog.at_level(logging.WARNING, logger="app.licensing.warnings"):
        assert await run(ctx, D30) == 0
    assert str(tenant) in caplog.text
    assert "vic@tenant.test" not in caplog.text
    assert await notices(tenant) == {}
    assert mailer.sent == []


async def test_throttle_runs_at_most_every_fifteen_minutes(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = lic_tenants[0]
    mailer = MemoryMailer()
    ctx = context(admins(tenant), mailer)
    await licence_ending_2026(tenant, monkeypatch)
    set_today(monkeypatch, D30)
    start = datetime(2026, 12, 1, 9, tzinfo=UTC)
    assert await send_licence_warnings(ctx, now=start) == 1
    set_today(monkeypatch, D14)  # something new is due, but it is too soon to look
    assert await send_licence_warnings(ctx, now=start + timedelta(minutes=14)) == 0
    assert await send_licence_warnings(ctx, now=start + timedelta(minutes=15)) == 1


# --- interrupted sends: the lease -----------------------------------------------------------


class Died(BaseException):
    """Stands for a worker that dies mid-send: not an ``Exception``, so nothing records it."""


async def expire_claims(owner_engine: AsyncEngine, tenant: uuid.UUID) -> None:
    """Make every unfinished claim of ``tenant`` look 11 minutes old."""
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update licence_notices set lease_until = now() - interval '1 minute' "
                "where tenant_id = :t and status = 'sending'"
            ),
            {"t": tenant},
        )


async def test_worker_dying_after_the_claim_is_recovered_after_the_lease(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch, owner_engine: AsyncEngine
) -> None:
    tenant = lic_tenants[0]
    dying = FailingMailer(Died())
    ctx = context(admins(tenant), dying)
    await licence_ending_2026(tenant, monkeypatch)
    set_today(monkeypatch, D7)
    with pytest.raises(Died):
        await run(ctx, D7)
    assert (await notices(tenant))["d7"][0] == "sending"

    mailer = MemoryMailer()
    ctx = context(admins(tenant), mailer)
    assert await run(ctx, D7) == 0  # the lease has not run out: the claim is still its owner's
    assert mailer.sent == []
    await expire_claims(owner_engine, tenant)
    assert await run(ctx, D7) == 1
    assert await run(ctx, D7) == 0
    assert [m.subject for m in mailer.sent] == ["Project 3D AI licence ends in 7 days"]
    assert (await notices(tenant))["d7"] == ("sent", "resent after interruption")


async def test_cancelled_send_is_recovered_after_the_lease(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch, owner_engine: AsyncEngine
) -> None:
    tenant = lic_tenants[0]
    ctx = context(admins(tenant), FailingMailer(asyncio.CancelledError()))
    await licence_ending_2026(tenant, monkeypatch)
    set_today(monkeypatch, D0)
    with pytest.raises(asyncio.CancelledError):
        await run(ctx, D0)
    mailer = MemoryMailer()
    ctx = context(admins(tenant), mailer)
    await expire_claims(owner_engine, tenant)
    assert await run(ctx, D0) == 1
    assert [m.subject for m in mailer.sent] == ["Project 3D AI licence ends today"]
    assert (await notices(tenant))["d0"] == ("sent", "resent after interruption")


async def test_definite_failure_whose_release_fails_is_recovered_by_the_lease(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch, owner_engine: AsyncEngine
) -> None:
    tenant = lic_tenants[0]
    ctx = context(admins(tenant), FailingMailer(ConnectionRefusedError("down")))
    await licence_ending_2026(tenant, monkeypatch)
    set_today(monkeypatch, D14)

    async def broken_release(tenant_id: uuid.UUID, notice_id: uuid.UUID) -> None:
        raise ConnectionError("database went away")

    with monkeypatch.context() as patch:
        patch.setattr(warnings, "_release", broken_release)
        assert await run(ctx, D14) == 0
    assert (await notices(tenant))["d14"][0] == "sending"
    mailer = MemoryMailer()
    ctx = context(admins(tenant), mailer)
    await expire_claims(owner_engine, tenant)
    assert await run(ctx, D14) == 1
    assert (await notices(tenant))["d14"] == ("sent", "resent after interruption")


async def test_expired_claim_of_an_earlier_step_is_superseded_by_a_later_one(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch, owner_engine: AsyncEngine
) -> None:
    tenant = lic_tenants[0]
    await licence_ending_2026(tenant, monkeypatch)
    set_today(monkeypatch, D14)
    with pytest.raises(Died):
        await run(context(admins(tenant), FailingMailer(Died())), D14)
    await expire_claims(owner_engine, tenant)
    mailer = MemoryMailer()
    set_today(monkeypatch, D7)
    assert await run(context(admins(tenant), mailer), D7) == 1
    assert [m.subject for m in mailer.sent] == ["Project 3D AI licence ends in 7 days"]
    recorded = await notices(tenant)
    assert recorded["d14"] == ("skipped", "superseded by a later step")
    assert recorded["d7"][0] == "sent"


# --- renewals --------------------------------------------------------------------------------


async def test_pending_renewal_without_a_gap_stops_the_old_steps(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = lic_tenants[0]
    mailer = MemoryMailer()
    ctx = context(admins(tenant), mailer)
    await licence_ending_2026(tenant, monkeypatch)
    await accept(
        tenant,
        licence_id="LIC-2027-001",
        issued_at="2026-06-02T00:00:00+00:00",
        starts_on="2027-01-01",  # the day after the current licence ends
        ends_on="2027-12-31",
    )
    set_today(monkeypatch, D7)
    assert await run(ctx, D7) == 0
    assert mailer.sent == []
    assert await notices(tenant) == dict.fromkeys(
        ("d30", "d14", "d7"), ("skipped", "renewal uploaded")
    )
    set_today(monkeypatch, D0)  # a step that falls due later is skipped too
    assert await run(ctx, D0) == 0
    assert (await notices(tenant))["d0"] == ("skipped", "renewal uploaded")
    assert mailer.sent == []


async def test_pending_renewal_with_a_gap_keeps_the_warnings_going(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = lic_tenants[0]
    mailer = MemoryMailer()
    ctx = context(admins(tenant), mailer)
    await licence_ending_2026(tenant, monkeypatch)
    await accept(
        tenant,
        licence_id="LIC-2027-001",
        issued_at="2026-06-02T00:00:00+00:00",
        starts_on="2027-01-02",  # a day with no licence in between
        ends_on="2027-12-31",
    )
    set_today(monkeypatch, D7)
    assert await run(ctx, D7) == 1
    assert [m.subject for m in mailer.sent] == ["Project 3D AI licence ends in 7 days"]


async def test_a_warning_run_leaves_other_tenants_licence_clocks_alone(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch, owner_engine: AsyncEngine
) -> None:
    outsider = uuid.uuid4()  # a tenant of the shared database that is not this test's
    try:
        await licence_ending_2026(outsider, monkeypatch)
        await licence_ending_2026(lic_tenants[0], monkeypatch)
        async with owner_engine.connect() as conn:
            before = (
                await conn.execute(
                    text("select latest_seen from licence_clock where tenant_id = :t"),
                    {"t": outsider},
                )
            ).scalar_one_or_none()
        set_today(monkeypatch, GRACE_END)

        await run(context(admins(lic_tenants[0], outsider), MemoryMailer()), GRACE_END)

        async with owner_engine.connect() as conn:
            after = (
                await conn.execute(
                    text("select latest_seen from licence_clock where tenant_id = :t"),
                    {"t": outsider},
                )
            ).scalar_one_or_none()
            notices_sent = (
                await conn.execute(
                    text("select count(*) from licence_notices where tenant_id = :t"),
                    {"t": outsider},
                )
            ).scalar_one()
        assert after == before
        assert notices_sent == 0
    finally:
        async with owner_engine.begin() as conn:
            for table in (
                "licence_notices",
                "licence_seats",
                "licences",
                "licence_clock",
                "audit_events",
            ):
                await conn.execute(
                    text(f"delete from {table} where tenant_id = :t"), {"t": outsider}
                )
