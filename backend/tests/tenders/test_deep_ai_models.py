"""The tender deep AI tables and kinds (migration 0035): schema, checks, tenant isolation and the
run-kind registration across the worker, the gateway and the licence catalogue."""

import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import get_args

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.jobs import job_of
from app.db import tenant_session
from app.licensing.catalogue import JOB_MODULES
from app.tenders.models import (
    FINDING_KINDS,
    RUN_KINDS,
    MarketSignal,
    MarketSignalRun,
    TenderAiRun,
    TenderFinding,
    TenderQuestion,
)
from app.tenders.prompts import (
    BID_CLARIFICATIONS_TASK,
    BID_RISK_CHECK_TASK,
    FINDING_VERIFY_TASK,
    MARKET_SIGNALS_TASK,
    OUTLIER_EXPLAIN_TASK,
    TENDER_QUESTION_TASK,
)
from app.worker.handlers import HANDLERS, ON_SKIP, WorkerContext
from app.worker.queue import ClaimedJob, JobKind, enqueue
from tests.tenders.test_models import Seeded, seed

BACKEND = Path(__file__).parents[2]
NEW_TABLES = ("tender_questions", "market_signal_runs", "market_signals")
TENDER_RUN_KINDS = ("tender_question", "outlier_explain")
BID_RUN_KINDS = ("bid_clarifications", "bid_risk_check")
NEW_JOB_KINDS = (*TENDER_RUN_KINDS, *BID_RUN_KINDS, "market_signals")
# Kinds whose real handler has replaced the placeholder.
BUILT_KINDS = ("bid_risk_check", "outlier_explain", "tender_question", "bid_clarifications")
NEW_TASKS = (
    TENDER_QUESTION_TASK,
    BID_CLARIFICATIONS_TASK,
    BID_RISK_CHECK_TASK,
    OUTLIER_EXPLAIN_TASK,
    FINDING_VERIFY_TASK,
    MARKET_SIGNALS_TASK,
)
NOW = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)


@pytest_asyncio.fixture
async def tenants(
    tender_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> AsyncIterator[list[uuid.UUID]]:
    """The two tender tenants; the company-level market rows and jobs go afterwards."""
    yield tender_tenants
    async with owner_engine.begin() as conn:
        for table in ("market_signal_runs", "jobs"):
            await conn.execute(
                text(f"delete from {table} where tenant_id = any(:ids)"), {"ids": tender_tenants}
            )


async def _question(tenant: uuid.UUID, seeded: Seeded, **overrides: object) -> uuid.UUID:
    """A question and the run that answers it."""
    run_id = uuid.uuid4()
    async with tenant_session(tenant) as session:
        session.add(
            TenderAiRun(
                id=run_id,
                tenant_id=tenant,
                tender_id=seeded.tender_id,
                kind="tender_question",
                requested_by="u",
            )
        )
        await session.flush()
        values: dict[str, object] = {
            "tenant_id": tenant,
            "tender_id": seeded.tender_id,
            "thread_id": uuid.uuid4(),
            "question": "What is the defects liability period?",
            "language": "en",
            "run_id": run_id,
            "asked_by": "u",
        }
        session.add(TenderQuestion(**{**values, **overrides}))
    return run_id


async def _market(tenant: uuid.UUID) -> uuid.UUID:
    run_id = uuid.uuid4()
    async with tenant_session(tenant) as session:
        session.add(MarketSignalRun(id=run_id, tenant_id=tenant, requested_by="u"))
        await session.flush()
        session.add(
            MarketSignal(
                tenant_id=tenant,
                material="Rebar",
                price_text="SAR 2,900 per tonne",
                url="https://example.com/rebar",
                title="Rebar prices",
                cited_text="Rebar B500 at SAR 2,900 per tonne",
                retrieved_at=NOW,
                run_id=run_id,
            )
        )
    return run_id


def _alembic(*args: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


async def test_the_migration_downgrades_and_upgrades_cleanly(
    tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = tenants[0]
    seeded = await seed(tenant)
    await _question(tenant, seeded)
    await _market(tenant)
    async with tenant_session(tenant) as session:
        session.add(
            TenderFinding(
                tenant_id=tenant,
                tender_id=seeded.tender_id,
                bid_id=seeded.bids[0],
                kind="exposure",
                severity="high",
                source="ai",
                title="Uncapped liability",
                citations=[{"document_id": str(seeded.document_id), "page": 1}],
            )
        )

    async def state() -> tuple[set[str], set[str]]:
        async with owner_engine.connect() as conn:
            tables = {
                r[0]
                for r in await conn.execute(
                    text("select tablename from pg_tables where tablename = any(:t)"),
                    {"t": list(NEW_TABLES)},
                )
            }
            columns = {
                r[0]
                for r in await conn.execute(
                    text(
                        "select column_name from information_schema.columns "
                        "where table_name in ('tender_findings', 'tender_ai_runs') "
                        "and column_name in "
                        "('ai_note', 'ai_note_citations', 'ai_note_at', 'unverified_count')"
                    )
                )
            }
        return tables, columns

    assert await state() == (
        set(NEW_TABLES),
        {"ai_note", "ai_note_citations", "ai_note_at", "unverified_count"},
    )
    _alembic("downgrade", "0034_tenders")
    try:
        assert await state() == (set(), set())
        async with owner_engine.connect() as conn:
            # The rows only the new kinds allow are gone; the tender and its old run stay.
            assert (
                await conn.execute(
                    text("select count(*) from tender_findings where kind = 'exposure'")
                )
            ).scalar_one() == 0
            assert (
                await conn.execute(
                    text("select count(*) from tender_ai_runs where kind = 'tender_question'")
                )
            ).scalar_one() == 0
            assert (
                await conn.execute(
                    text("select count(*) from tender_ai_runs where kind = 'bid_analysis'")
                )
            ).scalar_one() >= 1
    finally:
        _alembic("upgrade", "head")
    tables, columns = await state()
    assert tables == set(NEW_TABLES)
    assert len(columns) == 4


async def test_row_level_security_hides_another_tenants_rows(
    tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    own, other = tenants
    seeded = await seed(own)
    await _question(own, seeded)
    await _market(own)

    async with owner_engine.connect() as conn:
        flags = (
            await conn.execute(
                text(
                    "select relname, relrowsecurity, relforcerowsecurity from pg_class "
                    "where relname = any(:names) and relkind = 'r'"
                ),
                {"names": list(NEW_TABLES)},
            )
        ).all()
    assert sorted(flags) == sorted((name, True, True) for name in NEW_TABLES)

    for tenant, expected_nonzero in ((own, True), (other, False)):
        async with tenant_session(tenant) as session:
            for table in NEW_TABLES:
                count = (await session.execute(text(f"select count(*) from {table}"))).scalar_one()
                assert (count > 0) is expected_nonzero, (table, tenant == own)


async def test_a_question_keeps_its_answer_and_language(tenants: list[uuid.UUID]) -> None:
    tenant = tenants[0]
    seeded = await seed(tenant)
    answer = {"parts": [{"text": "twelve months", "citations": []}]}
    await _question(tenant, seeded, language="ar", answer=answer)
    async with tenant_session(tenant) as session:
        row = (await session.execute(select(TenderQuestion))).scalar_one()
        assert (row.language, row.answer) == ("ar", answer)
        assert row.created_at is not None


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"language": "fr"}, "tender_questions_language_check"),
        ({"question": "   "}, "tender_questions_question_check"),
        ({"question": "x" * 2001}, "tender_questions_question_check"),
        ({"answer": "text"}, "tender_questions_answer_check"),
    ],
)
async def test_question_checks_refuse_bad_values(
    tenants: list[uuid.UUID], overrides: dict[str, object], constraint: str
) -> None:
    tenant = tenants[0]
    seeded = await seed(tenant)
    with pytest.raises(IntegrityError, match=constraint):
        await _question(tenant, seeded, **overrides)


async def test_a_question_cannot_use_a_run_of_another_tenant(tenants: list[uuid.UUID]) -> None:
    own, other = tenants
    seeded = await seed(own)
    run_id = await _question(own, seeded)
    with pytest.raises(IntegrityError):
        async with tenant_session(other) as session:
            session.add(
                TenderQuestion(
                    tenant_id=other,
                    tender_id=seeded.tender_id,
                    thread_id=uuid.uuid4(),
                    question="q",
                    language="en",
                    run_id=run_id,
                    asked_by="u",
                )
            )


async def test_the_new_finding_and_run_kinds_are_accepted(tenants: list[uuid.UUID]) -> None:
    tenant = tenants[0]
    seeded = await seed(tenant)
    assert "exposure" in FINDING_KINDS
    assert set(NEW_JOB_KINDS[:-1]) <= set(RUN_KINDS)
    async with tenant_session(tenant) as session:
        session.add(
            TenderFinding(
                tenant_id=tenant,
                tender_id=seeded.tender_id,
                bid_id=seeded.bids[1],
                kind="exposure",
                severity="medium",
                source="ai",
                title="Letter limits liability",
                citations=[{"document_id": str(seeded.document_id), "page": 2}],
                ai_note="Explained by the letter.",
                ai_note_citations=[{"document_id": str(seeded.document_id), "page": 2}],
                ai_note_at=NOW,
            )
        )
        for kind in TENDER_RUN_KINDS:
            session.add(
                TenderAiRun(
                    tenant_id=tenant, tender_id=seeded.tender_id, kind=kind, requested_by="u"
                )
            )
        for kind in BID_RUN_KINDS:
            session.add(
                TenderAiRun(
                    tenant_id=tenant,
                    tender_id=seeded.tender_id,
                    bid_id=seeded.bids[0],
                    kind=kind,
                    requested_by="u",
                )
            )
    async with tenant_session(tenant) as session:
        runs = (await session.execute(select(TenderAiRun))).scalars().all()
        assert {r.kind for r in runs} >= set(TENDER_RUN_KINDS + BID_RUN_KINDS)
        assert {r.unverified_count for r in runs} == {0}
        finding = (
            await session.execute(select(TenderFinding).where(TenderFinding.kind == "exposure"))
        ).scalar_one()
        assert finding.ai_note == "Explained by the letter."
        assert finding.ai_note_at == NOW


@pytest.mark.parametrize(
    ("kind", "with_bid"),
    [
        ("bid_clarifications", False),
        ("bid_risk_check", False),
        ("bid_analysis", False),
        ("tender_question", True),
        ("outlier_explain", True),
        ("tender_check", True),
    ],
)
async def test_a_bid_run_names_its_bid_and_the_others_do_not(
    tenants: list[uuid.UUID], kind: str, with_bid: bool
) -> None:
    tenant = tenants[0]
    seeded = await seed(tenant)
    with pytest.raises(IntegrityError, match="tender_ai_runs_bid_check"):
        async with tenant_session(tenant) as session:
            session.add(
                TenderAiRun(
                    tenant_id=tenant,
                    tender_id=seeded.tender_id,
                    bid_id=seeded.bids[0] if with_bid else None,
                    kind=kind,
                    requested_by="u",
                )
            )


async def test_unknown_run_and_finding_kinds_are_still_refused(tenants: list[uuid.UUID]) -> None:
    tenant = tenants[0]
    seeded = await seed(tenant)
    with pytest.raises(IntegrityError, match="tender_ai_runs_kind_check"):
        async with tenant_session(tenant) as session:
            session.add(
                TenderAiRun(
                    tenant_id=tenant,
                    tender_id=seeded.tender_id,
                    kind="finding_verify",
                    requested_by="u",
                )
            )
    with pytest.raises(IntegrityError, match="tender_findings_kind_check"):
        async with tenant_session(tenant) as session:
            await session.execute(text("update tender_findings set kind = 'price'"))


async def test_a_note_citations_value_must_be_an_array(tenants: list[uuid.UUID]) -> None:
    tenant = tenants[0]
    await seed(tenant)
    with pytest.raises(IntegrityError, match="tender_findings_ai_note_citations_check"):
        async with tenant_session(tenant) as session:
            await session.execute(
                text("update tender_findings set ai_note_citations = '{}'::jsonb")
            )


async def test_the_jobs_table_accepts_every_new_kind(tenants: list[uuid.UUID]) -> None:
    tenant = tenants[0]
    async with tenant_session(tenant) as session:
        for kind in NEW_JOB_KINDS:
            await enqueue(session, tenant, kind, uuid.uuid4())  # type: ignore[arg-type]
    async with tenant_session(tenant) as session:
        count = (await session.execute(select(func.count()).select_from(text("jobs")))).scalar_one()
    assert count == len(NEW_JOB_KINDS)


async def test_market_signal_runs_check_their_status(tenants: list[uuid.UUID]) -> None:
    tenant = tenants[0]
    with pytest.raises(IntegrityError, match="market_signal_runs_status_check"):
        async with tenant_session(tenant) as session:
            session.add(MarketSignalRun(tenant_id=tenant, requested_by="u", status="waiting"))


def test_every_new_kind_is_registered_everywhere() -> None:
    job_kinds = set(get_args(JobKind))
    for kind in NEW_JOB_KINDS:
        assert kind in job_kinds, kind
        assert kind in JOB_MODULES, kind
        assert JOB_MODULES[kind] == "tender_analysis"
        assert kind in HANDLERS, kind
        assert kind in ON_SKIP, kind
    for task in NEW_TASKS:
        assert job_of(task) == "analysis", task
    assert set(HANDLERS) == job_kinds == set(ON_SKIP) == set(JOB_MODULES)


@pytest.mark.parametrize("kind", [k for k in NEW_JOB_KINDS if k not in BUILT_KINDS])
async def test_a_placeholder_handler_fails_its_run_as_not_built(
    tenants: list[uuid.UUID], kind: str
) -> None:
    tenant = tenants[0]
    seeded = await seed(tenant)
    run_id = uuid.uuid4()
    async with tenant_session(tenant) as session:
        if kind == "market_signals":
            session.add(MarketSignalRun(id=run_id, tenant_id=tenant, requested_by="u"))
        else:
            session.add(
                TenderAiRun(
                    id=run_id,
                    tenant_id=tenant,
                    tender_id=seeded.tender_id,
                    bid_id=seeded.bids[0] if kind in BID_RUN_KINDS else None,
                    kind=kind,
                    requested_by="u",
                )
            )
    job = ClaimedJob(uuid.uuid4(), tenant, kind, run_id, 1)  # type: ignore[arg-type]
    ctx = WorkerContext(store=None, backends=None, directory=None, mailer=None)  # type: ignore[arg-type]
    await HANDLERS[job.kind](job, ctx)
    async with tenant_session(tenant) as session:
        run: MarketSignalRun | TenderAiRun | None
        if kind == "market_signals":
            run = await session.get(MarketSignalRun, run_id)
        else:
            run = await session.get(TenderAiRun, run_id)
        assert run is not None
        assert (run.status, run.error_code) == ("failed", "not_built")
        assert run.finished_at is not None


async def test_a_skipped_market_job_fails_its_run_with_the_licence_reason(
    tenants: list[uuid.UUID],
) -> None:
    tenant = tenants[0]
    run_id = await _market(tenant)
    job = ClaimedJob(uuid.uuid4(), tenant, "market_signals", run_id, 1)
    await ON_SKIP["market_signals"](job, "module_not_licensed")
    async with tenant_session(tenant) as session:
        run = await session.get(MarketSignalRun, run_id)
        assert run is not None
        assert (run.status, run.error_code) == ("failed", "module_not_licensed")
