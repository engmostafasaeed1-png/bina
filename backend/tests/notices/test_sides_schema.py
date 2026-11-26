"""Migration 0029 (sides of the contract): defaults, checks, keys, row-level security, views."""

import importlib.util
import uuid
from datetime import date, datetime
from pathlib import Path
from types import ModuleType
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.notices import clocks
from app.notices.models import Clock, NoticeDuty, Register
from tests.jwt_helpers import make_token
from tests.notices.conftest import (
    SeededContract,
    add_contract,
    add_event,
    add_register,
    seed_contract,
    seed_letter,
)

pytestmark = pytest.mark.usefixtures("oidc_patched", "register_tenants")

RIYADH = ZoneInfo("Asia/Riyadh")
NOW = datetime(2027, 3, 4, 9, tzinfo=RIYADH)
EVENT_DAY = date(2027, 3, 3)


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clocks, "now", lambda: NOW)


def auth(tenant: uuid.UUID, *roles: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, list(roles))}"}


async def insert_clock(
    owner_engine: AsyncEngine,
    seeded: SeededContract,
    duty_id: uuid.UUID,
    event_id: uuid.UUID,
    **overrides: Any,
) -> uuid.UUID:
    """A clock row written as the owner (no checks skipped); ``overrides`` replace columns."""
    clock_id = uuid.uuid4()
    values: dict[str, Any] = {
        "id": clock_id,
        "tenant_id": seeded.tenant_id,
        "contract_id": seeded.contract_id,
        "duty_id": duty_id,
        "event_id": event_id,
        "start_date": EVENT_DAY,
        "start_reason": "From the event date.",
        "due_date": date(2027, 3, 31),
        "explanation_en": "28 calendar days.",
        "explanation_ar": "28 يومًا.",
        "falls_on_non_working_day": False,
        "owner_user_id": "kc-owner-1",
        "status": "running",
        "created_by": "u",
    }
    values.update(overrides)
    columns = ", ".join(values)
    params = ", ".join(f":{c}" for c in values)
    async with owner_engine.begin() as conn:
        await conn.execute(text(f"insert into clocks ({columns}) values ({params})"), values)
    return clock_id


async def one_duty(
    owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID
) -> tuple[SeededContract, uuid.UUID]:
    seeded = await seed_contract(owner_engine, store, tenant)
    (duty,) = await add_register(owner_engine, seeded, [("20.2.1", "notice_to_send", "confirmed")])
    return seeded, duty


async def test_migration_defaults_keep_contractor_behaviour(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Rows written without the new columns (as every row before 0029) read as today's."""
    tenant = register_tenants[0]
    seeded, duty = await one_duty(owner_engine, store, tenant)
    event = await add_event(owner_engine, seeded, duty, EVENT_DAY)
    clock = await insert_clock(owner_engine, seeded, duty, event)

    async with owner_engine.connect() as conn:
        d = (
            await conn.execute(
                text("select owed_by, owing_party from notice_duties where id = :id"),
                {"id": duty},
            )
        ).one()
        r = (
            await conn.execute(
                text("select read_for_role from registers where contract_id = :c"),
                {"c": seeded.contract_id},
            )
        ).one()
        c = (
            await conn.execute(
                text(
                    "select received_on, received_letter_id, received_event_id from clocks "
                    "where id = :id"
                ),
                {"id": clock},
            )
        ).one()
        clock_columns = set(
            (
                await conn.execute(
                    text(
                        "select column_name from information_schema.columns "
                        "where table_name = 'clocks'"
                    )
                )
            ).scalars()
        )
    assert (d.owed_by, d.owing_party) == ("us", None)
    assert r.read_for_role == "contractor"
    assert tuple(c) == (None, None, None)
    # Whose a clock is comes from its duty (ruling F29): no copy on the clock.
    assert "owed_by" not in clock_columns


async def _rejected(owner_engine: AsyncEngine, sql: str, params: dict[str, Any]) -> None:
    """The statement violates a check or a key (an SQL mistake does not pass as rejected)."""
    with pytest.raises(IntegrityError):
        async with owner_engine.begin() as conn:
            await conn.execute(text(sql), params)


async def test_checks_reject_unknown_values(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    seeded, duty = await one_duty(owner_engine, store, tenant)

    await _rejected(
        owner_engine, "update notice_duties set owed_by = 'them' where id = :id", {"id": duty}
    )
    await _rejected(
        owner_engine,
        "update notice_duties set owing_party = 'nobody' where id = :id",
        {"id": duty},
    )
    await _rejected(
        owner_engine,
        "update registers set read_for_role = 'tenant' where contract_id = :c",
        {"c": seeded.contract_id},
    )
    async with owner_engine.begin() as conn:
        for party in ("contractor", "employer", "engineer", "either", "board"):
            await conn.execute(
                text("update notice_duties set owing_party = :p where id = :id"),
                {"p": party, "id": duty},
            )
        await conn.execute(
            text("update notice_duties set owed_by = 'other_side' where id = :id"), {"id": duty}
        )
        await conn.execute(
            text("update registers set read_for_role = 'employer_agent' where contract_id = :c"),
            {"c": seeded.contract_id},
        )

    # The other side's notice is an event kind.
    event = await add_event(owner_engine, seeded, duty, EVENT_DAY)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update possible_events set kind = 'other_side_notice' where id = :id"),
            {"id": event},
        )
    await _rejected(
        owner_engine,
        "update possible_events set kind = 'their_notice' where id = :id",
        {"id": event},
    )


NO_START: dict[str, Any] = {
    "start_date": None,
    "due_date": None,
    "explanation_en": None,
    "explanation_ar": None,
    "falls_on_non_working_day": None,
}
RECEIVED: dict[str, Any] = {"status": "received", "received_on": date(2027, 3, 10)}
WITHDRAWN: dict[str, Any] = {"status": "withdrawn", "withdraw_reason": "Logged twice."}


async def test_received_clock_checks(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    seeded, duty = await one_duty(owner_engine, store, tenant)

    async def clock(**overrides: Any) -> uuid.UUID:
        event = await add_event(owner_engine, seeded, duty, EVENT_DAY)
        return await insert_clock(owner_engine, seeded, duty, event, **overrides)

    async def clock_rejected(**overrides: Any) -> None:
        with pytest.raises(IntegrityError):
            await clock(**overrides)

    # A received clock may have no start yet: no start, due date or explanation.
    startless = await clock(**RECEIVED, **NO_START)
    # A received clock with a known start keeps the whole calculation.
    await clock(**RECEIVED)
    # A start-less received clock can be withdrawn; it keeps its received date (ruling T1-R1).
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update clocks set status = 'withdrawn', withdraw_reason = 'Logged twice.' "
                "where id = :id"
            ),
            {"id": startless},
        )
    await clock(**WITHDRAWN, **NO_START, received_on=date(2027, 3, 10))

    await clock_rejected(status="paused")
    # Received means a received date.
    await clock_rejected(status="received")
    # Only a clock with a received date may lack its start.
    await clock_rejected(**NO_START)
    await clock_rejected(**WITHDRAWN, **NO_START)
    # A due date comes with its start and its explanation, never alone.
    await clock_rejected(**RECEIVED, start_date=None)
    await clock_rejected(**RECEIVED, explanation_ar=None)
    await clock_rejected(**RECEIVED, falls_on_non_working_day=None)


async def test_received_references_keep_their_contract_and_restrict_deletes(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    seeded, duty = await one_duty(owner_engine, store, tenant)
    letter_id, _ = await seed_letter(owner_engine, store, seeded)
    their_notice = await add_event(owner_engine, seeded, duty, EVENT_DAY)

    async def clock(**overrides: Any) -> uuid.UUID:
        event = await add_event(owner_engine, seeded, duty, EVENT_DAY)
        return await insert_clock(owner_engine, seeded, duty, event, **RECEIVED, **overrides)

    received = await clock(received_letter_id=letter_id, received_event_id=their_notice)
    # The letter is one of the clock's contract (composite key, as every clock reference).
    other = await add_contract(owner_engine, seeded)
    other_letter, _ = await seed_letter(owner_engine, store, other)
    with pytest.raises(IntegrityError):
        await clock(received_letter_id=other_letter)
    # One event receives one clock.
    with pytest.raises(IntegrityError):
        await clock(received_event_id=their_notice)

    # A letter or event a clock was received through cannot be deleted.
    await _rejected(owner_engine, "delete from letters where id = :id", {"id": letter_id})
    await _rejected(
        owner_engine, "delete from possible_events where id = :id", {"id": their_notice}
    )
    async with owner_engine.connect() as conn:
        status = (
            await conn.execute(text("select status from clocks where id = :id"), {"id": received})
        ).scalar_one()
    assert status == "received"


def _migration_0029() -> ModuleType:
    path = Path(__file__).parents[2] / "alembic" / "versions" / "0029_notices_sides.py"
    spec = importlib.util.spec_from_file_location("migration_0029", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_downgrade_blockers_find_new_values(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Each guard of 0029's downgrade finds a row holding the value it guards. Scoped to this
    test's contract: other tenants' rows share the database."""
    blockers: dict[str, str] = _migration_0029()._BLOCKERS
    tenant = register_tenants[0]
    seeded, duty = await one_duty(owner_engine, store, tenant)

    async def found(query: str) -> bool:
        async with owner_engine.connect() as conn:
            return bool(
                (
                    await conn.execute(
                        text(f"select exists (select 1 from ({query}) b where b.contract_id = :c)"),
                        {"c": seeded.contract_id},
                    )
                ).scalar_one()
            )

    assert [what for what, query in blockers.items() if await found(query)] == []

    event = await add_event(owner_engine, seeded, duty, EVENT_DAY)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update notice_duties set owed_by = 'other_side' where id = :d"), {"d": duty}
        )
        await conn.execute(
            text("update possible_events set kind = 'other_side_notice' where id = :e"),
            {"e": event},
        )
        await conn.execute(
            text("update registers set read_for_role = 'employer' where contract_id = :c"),
            {"c": seeded.contract_id},
        )
    await insert_clock(
        owner_engine,
        seeded,
        duty,
        await add_event(owner_engine, seeded, duty, EVENT_DAY),
        **RECEIVED,
        **NO_START,
    )
    assert [what for what, query in blockers.items() if not await found(query)] == []


async def test_rls_on_new_columns_unchanged(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant, stranger = register_tenants
    seeded, duty = await one_duty(owner_engine, store, tenant)
    event = await add_event(owner_engine, seeded, duty, EVENT_DAY)
    clock = await insert_clock(owner_engine, seeded, duty, event)

    async with tenant_session(stranger) as session:
        assert (await session.execute(select(NoticeDuty.owed_by))).all() == []
        assert (await session.execute(select(Register.read_for_role))).all() == []
        assert (await session.execute(select(Clock.received_on))).all() == []
        # Not visible, so not updatable either.
        result = await session.execute(
            text("update clocks set received_on = :d where id = :id"),
            {"d": date(2027, 3, 10), "id": clock},
        )
        assert result.rowcount == 0  # type: ignore[attr-defined]

    # The runtime role writes the new columns of its own rows (0001's default privileges).
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "update clocks set status = 'received', received_on = :d, "
                "received_event_id = :e where id = :id"
            ),
            {"d": date(2027, 3, 10), "e": event, "id": clock},
        )
        await session.execute(
            text(
                "update notice_duties set owed_by = 'other_side', owing_party = 'employer' "
                "where id = :id"
            ),
            {"id": duty},
        )
        await session.execute(
            text("update registers set read_for_role = 'employer' where contract_id = :c"),
            {"c": seeded.contract_id},
        )
    async with tenant_session(tenant) as session:
        row = (await session.execute(select(Clock.status, Clock.received_on))).one()
        assert tuple(row) == ("received", date(2027, 3, 10))


async def test_views_expose_new_fields(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    seeded, duty = await one_duty(owner_engine, store, tenant)
    headers = auth(tenant, "contracts_manager")

    r = await client.get(f"/contracts/{seeded.contract_id}/register", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["read_for_role"], body["project_role"]) == ("contractor", "contractor")
    assert [(d["owed_by"], d["owing_party"]) for d in body["duties"]] == [("us", None)]

    # The project's role now is shown beside the role the register was read for.
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update projects set contract_role = 'employer' where id = :p"),
            {"p": seeded.project_id},
        )
        await conn.execute(
            text(
                "update notice_duties set owed_by = 'other_side', owing_party = 'contractor' "
                "where id = :id"
            ),
            {"id": duty},
        )
    body = (await client.get(f"/contracts/{seeded.contract_id}/register", headers=headers)).json()
    assert (body["read_for_role"], body["project_role"]) == ("contractor", "employer")
    assert [(d["owed_by"], d["owing_party"]) for d in body["duties"]] == [
        ("other_side", "contractor")
    ]

    event = await add_event(owner_engine, seeded, duty, EVENT_DAY)
    await insert_clock(owner_engine, seeded, duty, event)
    r = await client.get("/deadlines", headers=headers)
    assert r.status_code == 200, r.text
    (deadline,) = r.json()
    assert deadline["owed_by"] == "other_side"  # read from the duty
    assert (deadline["received_on"], deadline["late_by_days"]) == (None, None)

    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update possible_events set kind = 'other_side_notice' where id = :id"),
            {"id": event},
        )
    r = await client.get(f"/contracts/{seeded.contract_id}/events", headers=headers)
    assert r.status_code == 200, r.text
    assert [e["kind"] for e in r.json()] == ["other_side_notice"]


async def test_register_view_without_register_reads_project_role(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    seeded = await seed_contract(owner_engine, store, tenant)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update projects set contract_role = 'employer_agent' where id = :p"),
            {"p": seeded.project_id},
        )
    r = await client.get(
        f"/contracts/{seeded.contract_id}/register", headers=auth(tenant, "viewer")
    )
    assert r.status_code == 200, r.text
    assert (r.json()["read_for_role"], r.json()["project_role"]) == (None, "employer_agent")
