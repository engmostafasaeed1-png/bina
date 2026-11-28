"""Register extraction: the extract_register handler against a scripted fake model."""

import asyncio
import uuid
from dataclasses import replace
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends
from app.ai.types import ExtractRequest, ExtractResult
from app.ai.unavailable import UnavailableBackend
from app.db import tenant_session
from app.directory import FakeDirectory
from app.documents.storage import ObjectStore
from app.mail import MemoryMailer
from app.notices import register as register_module
from app.notices.checklists import checklist_for_form
from app.notices.prompts import REGISTER_KEYS
from app.notices.register import UAE_TIME_BAR_NOTE, extract_register, start_extraction
from app.worker.handlers import HANDLERS, WorkerContext
from app.worker.queue import MAX_ATTEMPTS, ClaimedJob
from tests.documents.conftest import make_user
from tests.notices.conftest import SeededContract, job_for, record, seed_contract

pytestmark = pytest.mark.usefixtures("register_tenants")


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


async def run(
    seeded: SeededContract,
    store: ObjectStore,
    owner_engine: AsyncEngine,
    backend: Any,
    attempts: int = 1,
) -> uuid.UUID:
    """Start an extraction as a contracts manager and run its job once; returns the register."""
    async with tenant_session(seeded.tenant_id) as session:
        reg = await start_extraction(session, make_user(seeded.tenant_id), seeded.contract_id)
        register_id = reg.id
    job = ClaimedJob(
        id=await job_for(owner_engine, register_id),
        tenant_id=seeded.tenant_id,
        kind="extract_register",
        ref_id=register_id,
        attempts=attempts,
    )
    await extract_register(
        job,
        WorkerContext(
            store=store,
            backends=FixedBackends(backend),
            directory=FakeDirectory({}),
            mailer=MemoryMailer(),
        ),
    )
    return register_id


async def register_row(owner_engine: AsyncEngine, register_id: uuid.UUID) -> Any:
    async with owner_engine.connect() as conn:
        return (
            await conn.execute(text("select * from registers where id = :id"), {"id": register_id})
        ).one()


async def duty_rows(owner_engine: AsyncEngine, register_id: uuid.UUID) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list(
            await conn.execute(
                text("select * from notice_duties where register_id = :id order by clause_ref"),
                {"id": register_id},
            )
        )


def test_handler_is_registered() -> None:
    assert HANDLERS["extract_register"] is extract_register


async def test_extraction_creates_proposed_duties_with_citations(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    backend = FakeBackend(
        extract_script={
            "notice_register": result(
                record(seeded),
                record(
                    seeded,
                    page=89,
                    clause_ref="20.2.4",
                    title="Fully detailed Claim",
                    kind="claim",
                    period_value="84",
                    follow_on="20.2.6, 3.7.2",
                    checklist_key="f17_detailed_claim",
                ),
                uncited=2,
            )
        }
    )

    register_id = await run(seeded, store, owner_engine, backend)

    reg = await register_row(owner_engine, register_id)
    assert (reg.status, reg.version, reg.gc_missing, reg.model) == ("ready", 1, False, "fake-model")
    assert (reg.uncited_count, reg.invalid_count, reg.error_code) == (2, 0, None)
    duties = await duty_rows(owner_engine, register_id)
    assert [d.clause_ref for d in duties] == ["20.2.1", "20.2.4"]
    first, second = duties
    assert first.status == "proposed"
    assert first.kind == "notice_to_send"
    assert (first.period_value, first.period_unit, first.month_calendar) == (
        28,
        "calendar_days",
        None,
    )
    assert first.trigger_text.startswith("The Contractor considers")
    assert first.awareness_rule == "became aware or should have become aware"
    assert (first.from_party, first.to_party) == ("Contractor", "Engineer")
    assert first.source_role == "general_conditions"
    assert first.standard_only is False
    assert first.legal_note is None  # Saudi law: no UAE time-bar note
    assert first.checklist_key == "f17_claim_notice"
    assert first.contract_id == seeded.contract_id
    assert first.citations == [
        {
            "document_id": str(seeded.documents["general_conditions"]),
            "document_title": "GC",
            "start_page": 88,
            "end_page": 88,
            "cited_text": "Synthetic clause wording.",
        }
    ]
    assert second.kind == "claim"
    assert second.follow_on_refs == ["20.2.6", "3.7.2"]

    [request] = backend.extract_requests
    assert isinstance(request, ExtractRequest)
    assert request.task == "notice_register"
    assert request.keys == REGISTER_KEYS
    # Particular Conditions are read first, then the General Conditions.
    assert [d.document_id for d in request.documents] == [
        seeded.documents["particular_conditions"],
        seeded.documents["general_conditions"],
    ]
    assert request.documents[0].pdf_bytes == b"%PDF-1.4 particular_conditions"
    assert "f17_claim_notice" in request.instructions  # the form's checklist is in the prompt


async def test_pc_amendment_wins_over_gc(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    amended = record(
        seeded, role="particular_conditions", page=3, period_value="14", source_role=""
    )
    backend = FakeBackend(extract_script={"notice_register": result(amended)})

    register_id = await run(seeded, store, owner_engine, backend)

    [duty] = await duty_rows(owner_engine, register_id)
    assert duty.period_value == 14
    assert duty.source_role == "particular_conditions"  # derived from the cited document
    assert duty.citations[0]["document_id"] == str(seeded.documents["particular_conditions"])
    assert duty.citations[0]["start_page"] == 3


async def test_deleted_clause_listed_in_unmatched_checklist(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    checklist = checklist_for_form("fidic_2017_red")
    assert checklist is not None
    keys = [item.key for item in checklist.items]
    # The PC deleted 20.2.1: every other checklist duty is found, that one is not.
    records = [
        record(seeded, clause_ref=item.clause_ref, kind=item.kind, checklist_key=item.key)
        for item in checklist.items
        if item.key != "f17_claim_notice"
    ]
    backend = FakeBackend(extract_script={"notice_register": result(*records)})

    register_id = await run(seeded, store, owner_engine, backend)

    reg = await register_row(owner_engine, register_id)
    assert reg.unmatched_checklist == ["f17_claim_notice"]
    assert len(await duty_rows(owner_engine, register_id)) == len(keys) - 1


async def test_gc_missing_flag_and_standard_only_duties(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded = await seed_contract(
        owner_engine, store, register_tenants[0], roles=("particular_conditions",)
    )
    # The PC refers to GC 20.2.1 by number (cited); the 84-day claim has nothing to cite.
    referred = record(seeded, role="particular_conditions", page=2, standard_only="yes")
    uncited = record(seeded, cite=False, clause_ref="20.2.4", checklist_key="f17_detailed_claim")
    backend = FakeBackend(extract_script={"notice_register": result(referred, uncited)})

    register_id = await run(seeded, store, owner_engine, backend)

    reg = await register_row(owner_engine, register_id)
    assert reg.gc_missing is True
    assert reg.uncited_count == 1  # never shown, only counted
    [duty] = await duty_rows(owner_engine, register_id)
    assert duty.standard_only is True
    assert "f17_detailed_claim" in reg.unmatched_checklist
    assert "f17_claim_notice" not in reg.unmatched_checklist
    assert [d.document_id for d in backend.extract_requests[0].documents] == [
        seeded.documents["particular_conditions"]
    ]


async def test_uae_contract_gets_time_bar_note(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0], law="AE")
    reply = record(
        seeded,
        clause_ref="3.7.2",
        kind="reply_to_received",
        period_value="42",
        checklist_key="f17_engineer_determination",
    )
    backend = FakeBackend(extract_script={"notice_register": result(record(seeded), reply)})

    register_id = await run(seeded, store, owner_engine, backend)

    by_ref = {d.clause_ref: d for d in await duty_rows(owner_engine, register_id)}
    assert by_ref["20.2.1"].legal_note == "UAE law may soften this time bar; check with counsel."
    assert UAE_TIME_BAR_NOTE == by_ref["20.2.1"].legal_note
    assert by_ref["3.7.2"].legal_note is None  # a reply period is not our time bar


async def test_invalid_records_are_skipped_and_counted(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    records = [
        record(seeded),
        record(seeded, clause_ref="8.5", period_value="twenty-eight"),
        record(seeded, clause_ref="1.9", kind="warning"),
        record(seeded, clause_ref="4.12", standard_only="maybe"),
        record(seeded, clause_ref="13.3.1", period_unit="weeks"),
        record(seeded, clause_ref=""),
        # No period in the clause ("as soon as practicable") is fine; the reviewer adds one.
        record(seeded, clause_ref="4.12.1", period_value="", period_unit=""),
        # Months without a calendar are kept; the calendar is required at confirmation.
        record(seeded, clause_ref="20.2.6", period_value="1", period_unit="months"),
        # An unknown checklist key is dropped, not trusted.
        record(seeded, clause_ref="16.1", checklist_key="made_up"),
    ]
    backend = FakeBackend(extract_script={"notice_register": result(*records)})

    register_id = await run(seeded, store, owner_engine, backend)

    reg = await register_row(owner_engine, register_id)
    assert reg.invalid_count == 5
    by_ref = {d.clause_ref: d for d in await duty_rows(owner_engine, register_id)}
    assert sorted(by_ref) == ["16.1", "20.2.1", "20.2.6", "4.12.1"]
    assert (by_ref["4.12.1"].period_value, by_ref["4.12.1"].period_unit) == (None, None)
    assert (by_ref["20.2.6"].period_unit, by_ref["20.2.6"].month_calendar) == ("months", None)
    assert by_ref["16.1"].checklist_key is None


@pytest.mark.parametrize(
    ("scripted", "code"),
    [
        (result(status="refused"), "refused"),
        (result(status="error", code="document_too_large"), "document_too_large"),
        (result(status="error"), "ai_unavailable"),
    ],
)
async def test_refused_or_error_marks_register_failed(
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    scripted: Any,
    code: str,
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    backend = FakeBackend(extract_script={"notice_register": scripted})

    register_id = await run(seeded, store, owner_engine, backend)

    reg = await register_row(owner_engine, register_id)
    assert (reg.status, reg.error_code) == ("failed", code)
    assert await duty_rows(owner_engine, register_id) == []


@pytest.mark.parametrize("code", ["no_ai_key", "ai_off", "spend_cap_reached"])
async def test_company_without_ai_fails_closed_with_its_code(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore, code: str
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])

    register_id = await run(seeded, store, owner_engine, UnavailableBackend(code))

    reg = await register_row(owner_engine, register_id)
    assert (reg.status, reg.error_code) == ("failed", code)  # at once, not after retries
    assert await duty_rows(owner_engine, register_id) == []


class SlowBackend(FakeBackend):
    async def extract(self, req: ExtractRequest) -> ExtractResult:
        await asyncio.sleep(5)
        return await super().extract(req)


async def test_slow_model_times_out_into_retry_then_fails_on_last_attempt(
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert register_module.MODEL_TIMEOUT_SECONDS == 14 * 60  # inside the 15-minute lease
    monkeypatch.setattr(register_module, "MODEL_TIMEOUT_SECONDS", 0.05)
    seeded = await seed_contract(owner_engine, store, register_tenants[0])

    with pytest.raises(register_module.ExtractionError) as first:
        await run(seeded, store, owner_engine, SlowBackend())
    assert str(first.value) == "timeout"
    async with owner_engine.connect() as conn:
        register_id = (
            await conn.execute(
                text("select id from registers where contract_id = :c"),
                {"c": seeded.contract_id},
            )
        ).scalar_one()
    assert (await register_row(owner_engine, register_id)).status == "reading"  # retry comes

    job = ClaimedJob(
        id=await job_for(owner_engine, register_id),
        tenant_id=seeded.tenant_id,
        kind="extract_register",
        ref_id=register_id,
        attempts=MAX_ATTEMPTS,
    )
    with pytest.raises(register_module.ExtractionError):
        await extract_register(
            job,
            WorkerContext(
                store=store,
                backends=FixedBackends(SlowBackend()),
                directory=FakeDirectory({}),
                mailer=MemoryMailer(),
            ),
        )
    reg = await register_row(owner_engine, register_id)
    assert (reg.status, reg.error_code) == ("failed", "timeout")


async def test_rerun_after_interruption_does_not_duplicate(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    backend = FakeBackend(extract_script={"notice_register": result(record(seeded))})
    register_id = await run(seeded, store, owner_engine, backend)
    job = ClaimedJob(
        id=await job_for(owner_engine, register_id),
        tenant_id=seeded.tenant_id,
        kind="extract_register",
        ref_id=register_id,
        attempts=2,
    )

    await extract_register(
        job,
        WorkerContext(
            store=store,
            backends=FixedBackends(backend),
            directory=FakeDirectory({}),
            mailer=MemoryMailer(),
        ),
    )

    assert len(await duty_rows(owner_engine, register_id)) == 1
    assert len(backend.extract_requests) == 1  # a finished register is not read again


async def test_missing_register_ends_cleanly(
    register_tenants: list[uuid.UUID], store: ObjectStore
) -> None:
    backend = FakeBackend()
    job = ClaimedJob(
        id=uuid.uuid4(),
        tenant_id=register_tenants[0],
        kind="extract_register",
        ref_id=uuid.uuid4(),
        attempts=1,
    )

    await extract_register(
        job,
        WorkerContext(
            store=store,
            backends=FixedBackends(backend),
            directory=FakeDirectory({}),
            mailer=MemoryMailer(),
        ),
    )

    assert backend.extract_requests == []


async def test_documents_detached_after_start_fail_the_register(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    async with tenant_session(seeded.tenant_id) as session:
        reg = await start_extraction(session, make_user(seeded.tenant_id), seeded.contract_id)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("delete from contract_documents where contract_id = :c"),
            {"c": seeded.contract_id},
        )
    job = ClaimedJob(
        id=await job_for(owner_engine, reg.id),
        tenant_id=seeded.tenant_id,
        kind="extract_register",
        ref_id=reg.id,
        attempts=1,
    )

    await extract_register(
        job,
        WorkerContext(
            store=store,
            backends=FixedBackends(FakeBackend()),
            directory=FakeDirectory({}),
            mailer=MemoryMailer(),
        ),
    )

    row = await register_row(owner_engine, reg.id)
    assert (row.status, row.error_code) == ("failed", "no_documents")


async def test_registers_and_duties_are_tenant_isolated(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    backend = FakeBackend(extract_script={"notice_register": result(record(seeded))})
    await run(seeded, store, owner_engine, backend)

    async with tenant_session(register_tenants[1]) as session:
        for table in ("registers", "notice_duties"):
            count = (await session.execute(text(f"select count(*) from {table}"))).scalar_one()
            assert count == 0, table
    async with tenant_session(register_tenants[0]) as session:
        count = (await session.execute(text("select count(*) from notice_duties"))).scalar_one()
        assert count == 1


async def test_standard_only_ignored_when_gc_present(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    backend = FakeBackend(
        extract_script={"notice_register": result(record(seeded, standard_only="yes"))}
    )

    register_id = await run(seeded, store, owner_engine, backend)

    [duty] = await duty_rows(owner_engine, register_id)
    assert duty.standard_only is False  # the GC is attached, so the duty is not checklist-only


async def test_register_records_where_the_reading_came_from(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    done = replace(result(record(seeded)), provider="Local model", verification="quotes")
    register_id = await run(
        seeded, store, owner_engine, FakeBackend(extract_script={"notice_register": done})
    )
    reg = await register_row(owner_engine, register_id)
    assert (reg.status, reg.ai_provider, reg.ai_verification) == ("ready", "Local model", "quotes")

    # Uncited parts dropped from a ready reading are still a success: the provider stays.
    partly = replace(
        result(record(seeded), uncited=2), provider="Local model", verification="quotes"
    )
    register_id = await run(
        seeded, store, owner_engine, FakeBackend(extract_script={"notice_register": partly})
    )
    reg = await register_row(owner_engine, register_id)
    assert (reg.status, reg.ai_provider, reg.ai_verification) == ("ready", "Local model", "quotes")

    # A failed reading names no provider, even when the router tried one.
    failed = replace(result(status="error", code="answer_not_verified"), provider="Local model")
    register_id = await run(
        seeded, store, owner_engine, FakeBackend(extract_script={"notice_register": failed})
    )
    reg = await register_row(owner_engine, register_id)
    assert (reg.status, reg.ai_provider, reg.ai_verification) == ("failed", None, None)
