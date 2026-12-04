"""Letter reading: the read_letter handler against a scripted fake model, and Hijri date text."""

import asyncio
import uuid
from dataclasses import replace
from datetime import date
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends
from app.ai.types import ExtractRequest, ExtractResult
from app.db import tenant_session
from app.directory import FakeDirectory
from app.documents.storage import ObjectStore
from app.mail import MemoryMailer
from app.notices import letters as letters_module
from app.notices.calendar import from_hijri
from app.notices.letters import read_letter
from app.notices.prompts import LETTER_KEYS
from app.notices.register import natural_key
from app.worker.handlers import HANDLERS, WorkerContext
from app.worker.queue import MAX_ATTEMPTS, ClaimedJob
from tests.notices.conftest import (
    SeededContract,
    add_contract,
    add_register,
    letter_record,
    seed_contract,
    seed_letter,
)

pytestmark = pytest.mark.usefixtures("register_tenants")

JUMADA_I_12_1448 = from_hijri(1448, 5, 12)


def result(*records: Any, uncited: int = 0, status: str = "done", code: str | None = None) -> Any:
    return ExtractResult(
        status=status,  # type: ignore[arg-type]
        records=list(records),
        uncited_count=uncited,
        model="fake-model",
        input_tokens=10,
        output_tokens=5,
        error_code=code,
    )


def job(seeded: SeededContract, letter_id: uuid.UUID, attempts: int = 1) -> ClaimedJob:
    return ClaimedJob(
        id=uuid.uuid4(),
        tenant_id=seeded.tenant_id,
        kind="read_letter",
        ref_id=letter_id,
        attempts=attempts,
    )


async def run(
    seeded: SeededContract,
    store: ObjectStore,
    letter_id: uuid.UUID,
    backend: Any,
    attempts: int = 1,
) -> None:
    await read_letter(
        job(seeded, letter_id, attempts),
        WorkerContext(
            store=store,
            backends=FixedBackends(backend),
            directory=FakeDirectory({}),
            mailer=MemoryMailer(),
        ),
    )


async def letter_row(owner_engine: AsyncEngine, letter_id: uuid.UUID) -> Any:
    async with owner_engine.connect() as conn:
        return (
            await conn.execute(text("select * from letters where id = :id"), {"id": letter_id})
        ).one()


async def event_rows(owner_engine: AsyncEngine, letter_id: uuid.UUID) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list(
            await conn.execute(
                text(
                    "select * from possible_events where letter_id = :id "
                    "order by event_date nulls last, what"
                ),
                {"id": letter_id},
            )
        )


async def ready(
    owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID
) -> tuple[SeededContract, list[uuid.UUID], uuid.UUID, uuid.UUID]:
    """A contract whose register v1 has a confirmed notice and a confirmed reply duty."""
    seeded = await seed_contract(owner_engine, store, tenant)
    duties = await add_register(
        owner_engine,
        seeded,
        [
            ("20.2.1", "notice_to_send", "confirmed"),
            ("3.7.3", "reply_to_received", "confirmed"),
            ("8.5", "notice_to_send", "proposed"),
        ],
    )
    letter_id, doc_id = await seed_letter(owner_engine, store, seeded)
    return seeded, duties, letter_id, doc_id


def test_handler_is_registered() -> None:
    assert HANDLERS["read_letter"] is read_letter


def test_duty_order_survives_unicode_digits() -> None:
    # "²".isdigit() is true but int("²") raises; a model-written ref like this must not crash.
    def duty(ref: str) -> letters_module.LetterDuty:
        return letters_module.LetterDuty(uuid.uuid4(), ref, "t", "notice_to_send", None, None)

    refs = [d.clause_ref for d in letters_module.duty_order([duty("20.2²"), duty("20.2.10")])]
    assert sorted(refs) == ["20.2.10", "20.2²"]
    refs = [d.clause_ref for d in letters_module.duty_order([duty("20.2.10"), duty("20.2.2")])]
    assert refs == ["20.2.2", "20.2.10"]
    assert natural_key("٢٠.٢") == natural_key("20.2")


async def test_reading_creates_proposed_events_with_citations(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    # Version 1 has an old confirmed duty; version 2, fully reviewed, is the one the model must
    # see (R-T7b, R25).
    await add_register(owner_engine, seeded, [("99.9", "notice_to_send", "confirmed")])
    [duty_id, _] = await add_register(
        owner_engine,
        seeded,
        [("20.2.1", "notice_to_send", "confirmed"), ("8.5", "claim", "rejected")],
        version=2,
    )
    letter_id, doc_id = await seed_letter(owner_engine, store, seeded)
    backend = FakeBackend(
        extract_script={
            "letter_events": result(
                letter_record(doc_id),
                letter_record(doc_id, cite=False, what="An uncited event."),
                uncited=1,
            )
        }
    )

    await run(seeded, store, letter_id, backend)

    letter = await letter_row(owner_engine, letter_id)
    assert (letter.reading_status, letter.error_code, letter.model) == ("done", None, "fake-model")
    assert (letter.uncited_count, letter.invalid_count) == (2, 0)
    [event] = await event_rows(owner_engine, letter_id)
    assert event.status == "proposed"
    assert event.source == "ai"
    assert event.kind == "trigger"
    assert event.contract_id == seeded.contract_id
    assert event.duty_id == duty_id
    assert event.what == "The Engineer instructed the Contractor to suspend work on Level 3."
    assert event.event_date == date(2026, 11, 2)
    assert event.event_date_text == "2 November 2026"
    assert event.confidence == "high"
    assert event.citations == [
        {
            "document_id": str(doc_id),
            "document_title": "Letter 7",
            "start_page": 1,
            "end_page": 1,
            "cited_text": "We instruct you to stop work.",
        }
    ]

    [request] = backend.extract_requests
    assert isinstance(request, ExtractRequest)
    assert request.task == "letter_events"
    assert request.keys == LETTER_KEYS
    assert LETTER_KEYS == {
        "kind",
        "duty_clause_ref",
        "side",  # Plan 04b ruling F3
        "what",
        "event_date",
        "event_date_text",
        "confidence",
        "claimed_days",  # Plan 10: asked on the employer's side only
        "activity_codes",
    }
    assert [d.document_id for d in request.documents] == [doc_id]
    assert request.documents[0].pdf_bytes == b"%PDF-1.4 letter"
    assert "clause_ref: 20.2.1" in request.instructions
    assert "28 calendar days" in request.instructions
    assert "An event happens." in request.instructions  # the duty's trigger
    assert "99.9" not in request.instructions  # older version
    assert "8.5" not in request.instructions  # not confirmed


async def test_received_notice_event_kind(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded, [_, reply_duty, _], letter_id, doc_id = await ready(
        owner_engine, store, register_tenants[0]
    )
    backend = FakeBackend(
        extract_script={
            "letter_events": result(
                letter_record(
                    doc_id,
                    kind="Received_Notice",
                    duty_clause_ref="Sub-Clause 3.7.3",
                    what="The Employer gave notice of a claim for delay damages.",
                    confidence="medium",
                )
            )
        }
    )
    await run(seeded, store, letter_id, backend)
    [event] = await event_rows(owner_engine, letter_id)
    assert (event.kind, event.duty_id, event.confidence) == (
        "received_notice",
        reply_duty,
        "medium",
    )


async def test_hijri_event_date_text_converted(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded, _, letter_id, doc_id = await ready(owner_engine, store, register_tenants[0])
    dates = [  # (what, event_date, event_date_text)
        ("a arabic", "", "١٢ جمادى الأولى ١٤٤٨هـ"),
        ("b english", "", "12 Jumada I 1448"),
        ("c unparseable", "", "early next month"),
        # Both given and they disagree: event_date wins, the text is kept.
        ("d both", "2026-10-01", "12 Jumada I 1448"),
        ("e bad iso", "2026-13-45", ""),
    ]
    records = [
        letter_record(doc_id, what=what, event_date=iso, event_date_text=written)
        for what, iso, written in dates
    ]
    backend = FakeBackend(extract_script={"letter_events": result(*records)})
    await run(seeded, store, letter_id, backend)
    events = {e.what.split()[0]: e for e in await event_rows(owner_engine, letter_id)}
    assert JUMADA_I_12_1448 == date(2026, 10, 23)
    assert events["a"].event_date == JUMADA_I_12_1448
    assert events["a"].event_date_text == "١٢ جمادى الأولى ١٤٤٨هـ"
    assert events["b"].event_date == JUMADA_I_12_1448
    assert (events["c"].event_date, events["c"].event_date_text) == (None, "early next month")
    assert events["d"].event_date == date(2026, 10, 1)
    assert events["d"].event_date_text == "12 Jumada I 1448"
    assert (events["e"].event_date, events["e"].event_date_text) == (None, None)


async def test_unknown_duty_ref_kept_with_null_duty(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded, _, letter_id, doc_id = await ready(owner_engine, store, register_tenants[0])
    backend = FakeBackend(
        extract_script={
            "letter_events": result(
                letter_record(doc_id, what="a unknown", duty_clause_ref="14.6"),
                letter_record(doc_id, what="b empty", duty_clause_ref=""),
                letter_record(doc_id, what="c proposed only", duty_clause_ref="8.5"),
                letter_record(doc_id, what="d bad kind", kind="instruction"),
                letter_record(doc_id, what="", kind="trigger"),
                letter_record(doc_id, what="f bad confidence", confidence="certain"),
            )
        }
    )
    await run(seeded, store, letter_id, backend)
    events = await event_rows(owner_engine, letter_id)
    assert sorted(e.what.split()[0] for e in events) == ["a", "b", "c"]
    assert all(e.duty_id is None for e in events)
    assert (await letter_row(owner_engine, letter_id)).invalid_count == 3


async def test_rerun_replaces_only_ai_proposed_events(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded, [duty_id, _, _], letter_id, doc_id = await ready(
        owner_engine, store, register_tenants[0]
    )
    first = FakeBackend(
        extract_script={
            "letter_events": result(
                letter_record(doc_id, what="a kept after dismissal"),
                letter_record(doc_id, what="b replaced"),
            )
        }
    )
    await run(seeded, store, letter_id, first)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update possible_events set status = 'dismissed', decided_by = 'cm', "
                "decided_at = now(), dismiss_reason = 'Not an event.' "
                "where letter_id = :l and what like 'a%'"
            ),
            {"l": letter_id},
        )
        await conn.execute(
            text(
                "insert into possible_events (tenant_id, letter_id, contract_id, duty_id, kind, "
                "what, event_date, source) values (:t, :l, :c, :d, 'trigger', 'm manual', "
                "'2026-11-01', 'manual')"
            ),
            {"t": seeded.tenant_id, "l": letter_id, "c": seeded.contract_id, "d": duty_id},
        )
    second = FakeBackend(
        extract_script={"letter_events": result(letter_record(doc_id, what="c new"))}
    )
    await run(seeded, store, letter_id, second)
    events = {e.what.split()[0]: e.status for e in await event_rows(owner_engine, letter_id)}
    assert events == {"a": "dismissed", "c": "proposed", "m": "proposed"}


async def test_missing_letter_is_a_no_op(
    register_tenants: list[uuid.UUID], store: ObjectStore
) -> None:
    seeded = SeededContract(register_tenants[0], uuid.uuid4(), uuid.uuid4())
    backend = FakeBackend()
    await run(seeded, store, uuid.uuid4(), backend)
    assert backend.extract_requests == []


class _Failing:
    async def extract(self, req: ExtractRequest) -> ExtractResult:
        raise RuntimeError("Letter text: secret wording")


class _Slow:
    async def extract(self, req: ExtractRequest) -> ExtractResult:
        await asyncio.sleep(5)
        raise AssertionError("not reached")


async def test_failure_marks_failed_only_on_final_attempt(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded, _, letter_id, _ = await ready(owner_engine, store, register_tenants[0])
    with pytest.raises(Exception):  # noqa: B017 - the worker retries any failure
        await run(seeded, store, letter_id, _Failing())
    row = await letter_row(owner_engine, letter_id)
    assert (row.reading_status, row.error_code) == ("reading", None)

    with pytest.raises(Exception):  # noqa: B017
        await run(seeded, store, letter_id, _Failing(), attempts=MAX_ATTEMPTS)
    row = await letter_row(owner_engine, letter_id)
    assert (row.reading_status, row.error_code) == ("failed", "ai_unavailable")


async def test_model_call_times_out(
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert letters_module.MODEL_TIMEOUT_SECONDS == 14 * 60
    monkeypatch.setattr(letters_module, "MODEL_TIMEOUT_SECONDS", 0.05)
    seeded, _, letter_id, _ = await ready(owner_engine, store, register_tenants[0])
    with pytest.raises(Exception):  # noqa: B017
        await run(seeded, store, letter_id, _Slow(), attempts=MAX_ATTEMPTS)
    row = await letter_row(owner_engine, letter_id)
    assert (row.reading_status, row.error_code) == ("failed", "timeout")


async def test_refused_reading_fails_at_once(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded, _, letter_id, _ = await ready(owner_engine, store, register_tenants[0])
    backend = FakeBackend(extract_script={"letter_events": result(status="refused")})
    await run(seeded, store, letter_id, backend)
    row = await letter_row(owner_engine, letter_id)
    assert (row.reading_status, row.error_code) == ("failed", "refused")


async def test_reading_without_confirmed_duties_fails(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    letter_id, _ = await seed_letter(owner_engine, store, seeded)
    backend = FakeBackend()
    await run(seeded, store, letter_id, backend)
    assert backend.extract_requests == []
    row = await letter_row(owner_engine, letter_id)
    assert (row.reading_status, row.error_code) == ("failed", "register_not_confirmed")


async def test_possible_events_force_row_level_security(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "select relrowsecurity, relforcerowsecurity from pg_class "
                    "where relname = 'possible_events'"
                )
            )
        ).one()
    assert (row.relrowsecurity, row.relforcerowsecurity) == (True, True)


async def test_other_tenant_sees_no_events(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded, _, letter_id, doc_id = await ready(owner_engine, store, register_tenants[0])
    backend = FakeBackend(extract_script={"letter_events": result(letter_record(doc_id))})
    await run(seeded, store, letter_id, backend)
    async with tenant_session(register_tenants[0]) as session:
        own = (await session.execute(text("select count(*) from possible_events"))).scalar_one()
    async with tenant_session(register_tenants[1]) as session:
        other = (await session.execute(text("select count(*) from possible_events"))).scalar_one()
    assert (own, other) == (1, 0)


async def test_letter_contract_must_belong_to_its_project(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    elsewhere = await add_contract(owner_engine, seeded, project_id=uuid.uuid4())
    letter_id, doc_id = await seed_letter(owner_engine, store, seeded)
    with pytest.raises(IntegrityError):
        async with owner_engine.begin() as conn:
            await conn.execute(
                text(
                    "insert into letters (tenant_id, project_id, contract_id, document_id) "
                    "values (:t, :p, :c, :d)"
                ),
                {
                    "t": seeded.tenant_id,
                    "p": seeded.project_id,
                    "c": elsewhere.contract_id,
                    "d": doc_id,
                },
            )
    # An event's contract must be its letter's contract.
    with pytest.raises(IntegrityError):
        async with owner_engine.begin() as conn:
            await conn.execute(
                text(
                    "insert into possible_events (tenant_id, letter_id, contract_id, kind, what, "
                    "confidence, citations, source) values (:t, :l, :c, 'trigger', 'x', 'high', "
                    "'[{}]'::jsonb, 'ai')"
                ),
                {"t": seeded.tenant_id, "l": letter_id, "c": elsewhere.contract_id},
            )
    # An AI event needs a citation.
    with pytest.raises(IntegrityError):
        async with owner_engine.begin() as conn:
            await conn.execute(
                text(
                    "insert into possible_events (tenant_id, letter_id, contract_id, kind, what, "
                    "confidence, source) values (:t, :l, :c, 'trigger', 'x', 'high', 'ai')"
                ),
                {"t": seeded.tenant_id, "l": letter_id, "c": seeded.contract_id},
            )


async def test_letter_records_where_the_reading_came_from(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded, _, letter_id, doc_id = await ready(owner_engine, store, register_tenants[0])
    done = replace(result(letter_record(doc_id)), provider="Claude", verification="native")
    await run(seeded, store, letter_id, FakeBackend(extract_script={"letter_events": done}))
    row = await letter_row(owner_engine, letter_id)
    assert (row.reading_status, row.ai_provider, row.ai_verification) == (
        "done",
        "Claude",
        "native",
    )

    # Uncited parts dropped from a done reading are still a success: the provider stays.
    partly = replace(
        result(letter_record(doc_id), uncited=2), provider="Local model", verification="quotes"
    )
    await run(seeded, store, letter_id, FakeBackend(extract_script={"letter_events": partly}))
    row = await letter_row(owner_engine, letter_id)
    assert (row.reading_status, row.ai_provider, row.ai_verification) == (
        "done",
        "Local model",
        "quotes",
    )

    # A rerun that is refused clears where the earlier reading came from.
    refused = replace(result(status="refused"), provider="Claude")
    await run(seeded, store, letter_id, FakeBackend(extract_script={"letter_events": refused}))
    row = await letter_row(owner_engine, letter_id)
    assert (row.reading_status, row.ai_provider, row.ai_verification) == ("failed", None, None)
