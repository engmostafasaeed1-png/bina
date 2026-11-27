"""``app.demo.seed``: the demo company seeded through the product's own functions, and reset.

A full seed drains every job in-process (six P6 updates, 300 mails, two register readings, the
link proposals and six letters) in about ten seconds, so it stays in the default run (the plan
marks it ``slow`` only above 60 s).
"""

import uuid
from collections.abc import AsyncIterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.gateway import SettingsBackends
from app.auth import CurrentUser
from app.config import Settings, get_settings
from app.db import tenant_session
from app.demo import __main__ as cli
from app.demo import seed as seed_module
from app.demo.pack import LATE_NOTICE_DAYS_LATE, LINK_PAIRS
from app.demo.seed import (
    ADMIN_ROLES,
    DEMO_COMPANY,
    AlreadySeededError,
    DemoUsers,
    SeedError,
    demo_tenant_id,
    in_process_drain,
    reset,
    seed,
)
from app.demo.wipe import WipeRefused, wipe_tenant
from app.directory import FakeDirectory
from app.documents.models import Document
from app.documents.storage import ObjectStore
from app.licensing import keys
from app.mail import MemoryMailer
from app.notices.clocks import late_by_days
from app.notices.models import Clock
from app.pmo.earned_value import earned_value
from app.qa.service import ask_document
from app.worker.handlers import WorkerContext

pytestmark = pytest.mark.usefixtures("app_engine_reset")

KEY_FILE = Path(__file__).resolve().parents[1] / "fixtures" / "licence-dev-keys" / "dev-private.pem"
USERS = DemoUsers(admin="demo-admin-sub", planner="demo-planner-sub", viewer="demo-viewer-sub")
TODAY = date.today()
_DEMO_COLUMNS = (
    "demo_tenant_id",
    "demo_seed_day",
    "demo_seed",
    "platform_tenant_id",
    "updated_by",
)


def _settings() -> Settings:
    return get_settings().model_copy(update={"dev_licence_key_file": str(KEY_FILE)})


@pytest_asyncio.fixture
async def demo_slot(owner_engine: AsyncEngine, store: ObjectStore) -> AsyncIterator[None]:
    """An empty demo slot in ``platform_settings`` for the test; afterwards the demo company the
    test made is wiped and deleted, and the row is put back as it was."""
    cols = ", ".join(_DEMO_COLUMNS)
    async with owner_engine.begin() as conn:
        before = dict(
            (await conn.execute(text(f"select {cols} from platform_settings where id = 1")))
            .mappings()
            .one()
        )
        await conn.execute(text("update platform_settings set demo_tenant_id = null where id = 1"))
    try:
        yield
    finally:
        made = await demo_tenant_id(owner_engine)
        if made is not None and made != before["demo_tenant_id"]:
            await wipe_tenant(owner_engine, store, made, force=True)
            async with owner_engine.begin() as conn:
                await conn.execute(text("delete from tenants where id = :t"), {"t": made})
        sets = ", ".join(f"{c} = :{c}" for c in before)
        async with owner_engine.begin() as conn:
            await conn.execute(text(f"update platform_settings set {sets} where id = 1"), before)


class _DemoDirectory(FakeDirectory):
    """The three demo users, listed for whatever tenant the seed makes."""

    def __init__(self) -> None:
        super().__init__({})

    async def users(self, tenant_id: uuid.UUID) -> list[Any]:
        return USERS.directory_users()


async def _seed(owner: AsyncEngine, store: ObjectStore, *, again: bool = False) -> Any:
    directory = _DemoDirectory()
    ctx = WorkerContext(
        store=store, backends=SettingsBackends(), directory=directory, mailer=MemoryMailer()
    )
    run = reset if again else seed
    return await run(
        owner,
        store,
        directory,
        USERS,
        today=TODAY,
        drain=lambda tenant_id: in_process_drain(owner, ctx, tenant_id),
        settings=_settings(),
    )


async def _scalar(owner: AsyncEngine, sql: str, **params: Any) -> Any:
    async with owner.connect() as conn:
        return await conn.scalar(text(sql), params)


async def _assert_populated(owner: AsyncEngine, store: ObjectStore, tenant_id: uuid.UUID) -> None:
    """What the screens show after a seed (the plan's list, and the Task 4 carry-overs)."""
    t = {"t": tenant_id}
    contractor = await _scalar(
        owner, "select id from projects where tenant_id = :t and contract_role = 'contractor'", **t
    )
    # Schedule: six updates, the last finishing later than the baseline (the planted slip).
    async with owner.connect() as conn:
        updates = (
            await conn.execute(
                text(
                    "select finish_date, is_baseline from schedule_updates "
                    "where project_id = :p order by data_date"
                ),
                {"p": contractor},
            )
        ).all()
    assert len(updates) == 6
    assert updates[0].is_baseline
    assert updates[-1].finish_date > updates[0].finish_date
    # Mail, change records, cost elements.
    assert await _scalar(owner, "select count(*) from mail_items where tenant_id = :t", **t) == 300
    assert (
        await _scalar(owner, "select count(*) from unifier_records where tenant_id = :t", **t) == 40
    )
    assert await _scalar(owner, "select count(*) from cost_elements where tenant_id = :t", **t) >= 9
    # The four planted pairs came from the model's step, and were confirmed with the rest.
    async with owner.connect() as conn:
        ai_pairs = set(
            (
                await conn.execute(
                    text(
                        "select l.activity_code, ce.code from pmo_links l "
                        "join cost_elements ce on ce.id = l.cost_element_id "
                        "where l.tenant_id = :t and l.basis = 'ai' and l.status = 'confirmed'"
                    ),
                    t,
                )
            ).all()
        )
    assert set(LINK_PAIRS) <= {tuple(p) for p in ai_pairs}
    assert (
        await _scalar(
            owner,
            "select count(*) from pmo_links where tenant_id = :t and status = 'proposed'",
            **t,
        )
        == 0
    )
    async with tenant_session(tenant_id) as session:
        ev = await earned_value(session, contractor)
    assert ev.shown, ev.reason
    # A believable job: a little over budget and a little behind, never a sixfold overrun.
    assert ev.cpi is not None and ev.spi is not None
    assert Decimal("0.85") <= ev.cpi <= Decimal("1.05"), ev.cpi
    assert Decimal("0.85") <= ev.spi <= Decimal("1.05"), ev.spi
    # Clocks: running ones, and the Contractor's late Notice of Claim on the developer side.
    async with tenant_session(tenant_id) as session:
        rows = list((await session.execute(select(Clock))).scalars())
    assert sum(1 for c in rows if c.status == "running") >= 4
    watching = [c for c in rows if c.status == "received"]
    lateness = sorted(late_by_days(c) or 0 for c in watching)  # CBB-0244 in time, CBB-0231 late
    assert len(lateness) == 2 and lateness[0] < 0 and lateness[1] == LATE_NOTICE_DAYS_LATE
    # Seats for the admin and the planner (the viewer needs none), and the dev licence.
    async with owner.connect() as conn:
        seated = set(
            (
                await conn.execute(
                    text("select user_id from licence_seats where tenant_id = :t"), t
                )
            ).scalars()
        )
    assert seated == {USERS.admin, USERS.planner}
    assert await _scalar(owner, "select count(*) from licences where tenant_id = :t", **t) == 1
    # Q&A takes the scripted answer and its citation.
    admin = CurrentUser(USERS.admin, tenant_id, "", ADMIN_ROLES)
    async with tenant_session(tenant_id) as session:
        document_id = (
            await session.execute(select(Document.id).where(Document.kind == "contract").limit(1))
        ).scalar_one()
    backends = SettingsBackends()
    answer = await ask_document(
        store, await backends.for_tenant(tenant_id), admin, document_id, "Which works are delayed?"
    )
    assert answer.status == "answered"
    assert answer.parts and answer.parts[0].citations


@pytest.mark.real_licence
@pytest.mark.usefixtures("demo_slot")
async def test_seed_produces_populated_screens(
    owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    report = await _seed(owner_engine, store)

    tenant_id = report.tenant_id
    assert await demo_tenant_id(owner_engine) == tenant_id
    assert (
        await _scalar(owner_engine, "select name from tenants where id = :t", t=tenant_id)
        == DEMO_COMPANY
    )
    assert (
        await _scalar(owner_engine, "select demo_seed_day from platform_settings where id = 1")
        == TODAY
    )
    assert report.imports == 11  # six P6 updates, Aconex, Unifier, three Fusion exports
    await _assert_populated(owner_engine, store, tenant_id)


@pytest.mark.real_licence
@pytest.mark.usefixtures("demo_slot")
async def test_seed_twice_refuses_reset_is_idempotent(
    owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    first = await _seed(owner_engine, store)
    with pytest.raises(AlreadySeededError, match="already seeded, use reset"):
        await _seed(owner_engine, store)

    again = await _seed(owner_engine, store, again=True)

    assert again.tenant_id == first.tenant_id  # the Keycloak demo users stay valid
    assert again.wiped is not None and again.wiped.objects > 0
    assert (
        await _scalar(owner_engine, "select count(*) from tenants where name = :n", n=DEMO_COMPANY)
        == 1
    )
    assert (
        await _scalar(
            owner_engine, "select count(*) from projects where tenant_id = :t", t=first.tenant_id
        )
        == 2
    )
    await _assert_populated(owner_engine, store, first.tenant_id)
    # The reset's wipe is in the platform log, with its counts (Task 5 review, done in Task 6).
    async with owner_engine.begin() as conn:
        logged = (
            await conn.execute(
                text(
                    "delete from platform_events where subject = :s and action = 'demo.wiped' "
                    "returning actor, data"
                ),
                {"s": str(first.tenant_id)},
            )
        ).all()
    assert [row.actor for row in logged] == ["demo-reset"]
    assert logged[0].data["rows"] == sum(again.wiped.tables.values()) > 0
    assert logged[0].data["objects"] == again.wiped.objects


@pytest.mark.usefixtures("demo_slot")
async def test_seed_refuses_a_demo_company_with_projects(
    owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant_id = uuid.uuid4()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("insert into tenants (id, name, country) values (:t, :n, 'SA')"),
            {"t": tenant_id, "n": DEMO_COMPANY},
        )
        await conn.execute(
            text("update platform_settings set demo_tenant_id = :t where id = 1"), {"t": tenant_id}
        )
        await conn.execute(
            text(
                "insert into projects (tenant_id, name, code, created_by) "
                "values (:t, 'Seeded', 'S-1', 'test')"
            ),
            {"t": tenant_id},
        )
    try:
        with pytest.raises(AlreadySeededError):
            await seed(owner_engine, store, _DemoDirectory(), USERS, settings=_settings())
        assert (
            await _scalar(
                owner_engine, "select count(*) from licences where tenant_id = :t", t=tenant_id
            )
            == 0
        )
    finally:
        async with owner_engine.begin() as conn:
            await conn.execute(text("delete from projects where tenant_id = :t"), {"t": tenant_id})


@pytest.mark.usefixtures("demo_slot")
async def test_seed_refuses_users_of_another_tenant(
    owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant_id = uuid.uuid4()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("insert into tenants (id, name, country) values (:t, :n, 'SA')"),
            {"t": tenant_id, "n": DEMO_COMPANY},
        )
        await conn.execute(
            text("update platform_settings set demo_tenant_id = :t where id = 1"), {"t": tenant_id}
        )
    others = DemoUsers("a", "p", "v", tenant_id=uuid.uuid4())
    with pytest.raises(SeedError, match="another tenant"):
        await seed(owner_engine, store, _DemoDirectory(), others, settings=_settings())


def test_users_file_schema() -> None:
    tenant = uuid.uuid4()
    users = DemoUsers.from_json(
        f'{{"tenant_id": "{tenant}", "admin": " a ", "planner": "p", "viewer": "v"}}'
    )
    assert users == DemoUsers("a", "p", "v", tenant)
    assert DemoUsers.from_json('{"admin": "a", "planner": "p", "viewer": "v"}').tenant_id is None
    for bad in ("[]", "not json", '{"admin": "a", "planner": "p"}', '{"admin": "a", '
                '"planner": "p", "viewer": "v", "tenant_id": "x"}'):  # fmt: skip
        with pytest.raises(SeedError):
            DemoUsers.from_json(bad)
    roles = {u.user_id: u.roles for u in users.directory_users()}
    assert roles == {"a": ADMIN_ROLES, "p": {"project_user"}, "v": {"viewer"}}


async def test_wait_polls_the_worker_until_the_step_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a drain (the CLI) the seed polls until the worker container has run the step."""
    monkeypatch.setattr(seed_module, "POLL_SECONDS", 0)
    calls: list[int] = []

    async def finished() -> bool:
        calls.append(1)
        return len(calls) == 3

    await seed_module._wait("A step", finished, None, timeout=5)
    assert len(calls) == 3

    async def never() -> bool:
        return False

    with pytest.raises(SeedError, match="did not finish within 0 seconds"):
        await seed_module._wait("A step", never, None, timeout=0)

    drained: list[int] = []

    async def drain() -> None:
        drained.append(1)

    with pytest.raises(SeedError, match="A step did not finish"):  # a drain leaves nothing due
        await seed_module._wait("A step", never, drain, timeout=5)
    assert drained == [1]


def test_cli_reports_refusals_without_a_traceback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    users = tmp_path / "demo-users.json"
    assert cli.main(["seed", "--users-json", str(users)]) == 1
    assert "cannot read" in capsys.readouterr().err
    users.write_text('{"admin": "a"}', encoding="utf-8")
    assert cli.main(["seed", "--users-json", str(users)]) == 1
    assert "needs a user id" in capsys.readouterr().err

    async def refused(command: str, users: DemoUsers, force: bool) -> Any:
        assert (command, force) == ("reset", True)
        raise WipeRefused(2)

    users.write_text('{"admin": "a", "planner": "p", "viewer": "v"}', encoding="utf-8")
    monkeypatch.setattr(cli, "run", refused)
    assert cli.main(["reset", "--users-json", str(users), "--force"]) == 1
    assert "2 job(s) still queued or running" in capsys.readouterr().err

    async def seeded(command: str, users: DemoUsers, force: bool) -> Any:
        raise AlreadySeededError

    monkeypatch.setattr(cli, "run", seeded)
    assert cli.main(["seed", "--users-json", str(users)]) == 1
    assert "already seeded, use reset" in capsys.readouterr().err


# --- the users file's tenant (fix round 1): only a new id or an empty demo tenant is adopted ---


async def _tenant(owner: AsyncEngine, name: str, *, project: bool = False) -> uuid.UUID:
    tenant_id = uuid.uuid4()
    async with owner.begin() as conn:
        await conn.execute(
            text("insert into tenants (id, name, country) values (:t, :n, 'SA')"),
            {"t": tenant_id, "n": name},
        )
        if project:
            await conn.execute(
                text(
                    "insert into projects (tenant_id, name, code, created_by) "
                    "values (:t, 'Real work', 'R-1', 'test')"
                ),
                {"t": tenant_id},
            )
    return tenant_id


async def _drop(owner: AsyncEngine, tenant_id: uuid.UUID) -> None:
    async with owner.begin() as conn:
        await conn.execute(text("delete from projects where tenant_id = :t"), {"t": tenant_id})
        await conn.execute(text("delete from tenants where id = :t"), {"t": tenant_id})


async def _nothing_written(owner: AsyncEngine, tenant_id: uuid.UUID) -> None:
    assert await demo_tenant_id(owner) is None
    for table in ("licences", "licence_seats", "audit_events"):
        assert (
            await _scalar(owner, f"select count(*) from {table} where tenant_id = :t", t=tenant_id)
            == 0
        ), table


@pytest.mark.parametrize("case", ["customer", "platform", "demo_with_projects"])
@pytest.mark.usefixtures("demo_slot")
async def test_seed_refuses_to_adopt_a_tenant_that_is_not_an_empty_demo_company(
    owner_engine: AsyncEngine, store: ObjectStore, case: str
) -> None:
    name = "Customer Co" if case == "customer" else DEMO_COMPANY
    tenant_id = await _tenant(owner_engine, name, project=case == "demo_with_projects")
    if case == "platform":
        async with owner_engine.begin() as conn:
            await conn.execute(
                text("update platform_settings set platform_tenant_id = :t where id = 1"),
                {"t": tenant_id},
            )
    users = DemoUsers("a", "p", "v", tenant_id=tenant_id)
    expected = {
        "customer": "not the demo company",
        "platform": "Platform tenant",
        "demo_with_projects": "already has projects",
    }[case]
    try:
        with pytest.raises(SeedError, match=expected):
            await seed(owner_engine, store, _DemoDirectory(), users, settings=_settings())
        await _nothing_written(owner_engine, tenant_id)
        assert (
            await _scalar(owner_engine, "select name from tenants where id = :t", t=tenant_id)
            == name
        )
    finally:
        await _drop(owner_engine, tenant_id)


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.usefixtures("demo_slot")
async def test_users_file_tenant_adopted_when_new_or_an_empty_demo_company(
    owner_engine: AsyncEngine, existing: bool
) -> None:
    tenant_id = await _tenant(owner_engine, DEMO_COMPANY) if existing else uuid.uuid4()
    users = DemoUsers("a", "p", "v", tenant_id=tenant_id)

    claimed = await seed_module._claim_tenant(owner_engine, users, TODAY, 7)

    assert claimed == tenant_id
    assert await demo_tenant_id(owner_engine) == tenant_id
    assert (
        await _scalar(owner_engine, "select name from tenants where id = :t", t=tenant_id)
        == DEMO_COMPANY
    )


@pytest.mark.usefixtures("demo_slot")
async def test_reset_checks_the_users_file_before_wiping(
    owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant_id = await _tenant(owner_engine, DEMO_COMPANY, project=True)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update platform_settings set demo_tenant_id = :t where id = 1"), {"t": tenant_id}
        )
    others = DemoUsers("a", "p", "v", tenant_id=uuid.uuid4())
    with pytest.raises(SeedError, match="another tenant"):
        await reset(owner_engine, store, _DemoDirectory(), others, settings=_settings())
    assert (
        await _scalar(
            owner_engine, "select count(*) from projects where tenant_id = :t", t=tenant_id
        )
        == 1
    )


@pytest.mark.usefixtures("demo_slot")
async def test_seed_refused_by_a_release_build_before_anything_is_written(
    owner_engine: AsyncEngine, store: ObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(keys, "is_dev_build", lambda: False)
    with pytest.raises(SeedError, match="dev build"):
        await seed(owner_engine, store, _DemoDirectory(), USERS, settings=_settings())
    assert await demo_tenant_id(owner_engine) is None


@pytest.mark.usefixtures("demo_slot")
async def test_reset_refused_by_a_release_build_before_anything_is_wiped(
    owner_engine: AsyncEngine, store: ObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant_id = await _tenant(owner_engine, DEMO_COMPANY, project=True)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update platform_settings set demo_tenant_id = :t where id = 1"), {"t": tenant_id}
        )
    monkeypatch.setattr(keys, "is_dev_build", lambda: False)
    try:
        with pytest.raises(SeedError, match="dev build"):
            await reset(owner_engine, store, _DemoDirectory(), USERS, settings=_settings())
        assert (
            await _scalar(
                owner_engine, "select count(*) from projects where tenant_id = :t", t=tenant_id
            )
            == 1
        )
        assert (
            await _scalar(
                owner_engine,
                "select count(*) from platform_events where action = 'demo.wiped' "
                "and subject = :s",
                s=str(tenant_id),
            )
            == 0
        )
    finally:
        monkeypatch.undo()  # the fixture's clean-up wipes and deletes the tenant


@pytest.mark.usefixtures("demo_slot")
@pytest.mark.parametrize("stored", ["platform", "renamed"])
async def test_reset_refuses_to_wipe_a_tenant_that_is_not_the_demo_company(
    owner_engine: AsyncEngine, store: ObjectStore, stored: str
) -> None:
    """The wipe trusts the bare ``demo_tenant_id`` pointer, so reset checks what it points at."""
    name = DEMO_COMPANY if stored == "platform" else "Real Customer Co"
    tenant_id = await _tenant(owner_engine, name, project=True)
    column = "platform_tenant_id = :t, demo_tenant_id" if stored == "platform" else "demo_tenant_id"
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(f"update platform_settings set {column} = :t where id = 1"), {"t": tenant_id}
        )
    try:
        with pytest.raises(SeedError, match="nothing was wiped"):
            await reset(owner_engine, store, _DemoDirectory(), USERS, settings=_settings())
        assert (
            await _scalar(
                owner_engine, "select count(*) from projects where tenant_id = :t", t=tenant_id
            )
            == 1
        )
    finally:
        async with owner_engine.begin() as conn:
            await conn.execute(
                text(
                    "update platform_settings set platform_tenant_id = null "
                    "where id = 1 and platform_tenant_id = :t"
                ),
                {"t": tenant_id},
            )  # the fixture's clean-up then wipes and deletes the tenant
