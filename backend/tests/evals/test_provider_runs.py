"""Accuracy runs against a configured provider (``--provider``), and the results they store.

The providers are real rows (named ``t7-...``, removed afterwards: deleting a provider removes
its results with it, ``ai_eval_results`` being append-only for the runtime role). The backend
is never a real one: ``evals.providers.build_backend`` is replaced with a stub that answers from
the cases. No test reaches a network or a paid model.
"""

import asyncio
import io
import json
import shutil
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterator
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.ai.jobs import QV_PROMPT_VERSION
from app.ai.router import has_current_pass
from app.ai.types import (
    AskRequest,
    AskResult,
    Citation,
    ConverseEvent,
    ConverseRequest,
    ExtractedRecord,
    ExtractRequest,
    ExtractResult,
    MatchRequest,
    MatchResult,
    ModelBackend,
    ResearchRequest,
    ResearchResult,
)
from app.config import get_settings
from app.db import get_engine
from app.notices import letters, register
from app.platform.models import AiProvider
from app.platform.secrets import encrypt
from evals import providers
from evals import run as questions_run
from evals.notices import run as notices_run
from evals.pmo import run as pmo_run

PREFIX = "t7-"
KEY = "sk-t7-secret-provider-key-NEVER-PRINTED-0077"
ADDRESS = "http://localhost:11434/v1"
NOTICES_CASES = Path(notices_run.__file__).resolve().parent / "cases"
CONTRACT_FILE = "synthetic_contract_fidic2017.yaml"

pytestmark = pytest.mark.usefixtures("secrets_key", "app_engine_reset", "cleanup")


# --- fixtures ------------------------------------------------------------------------------


@pytest.fixture
def secrets_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("BINA_SECRETS_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest_asyncio.fixture
async def cleanup(owner_engine: AsyncEngine) -> AsyncIterator[None]:
    """Remove this file's providers; their results go with them (on delete cascade)."""
    yield
    async with owner_engine.begin() as conn:
        await conn.execute(text("delete from ai_providers where name like :p"), {"p": f"{PREFIX}%"})


@pytest.fixture
def no_tty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(""))


async def _provider(
    owner_engine: AsyncEngine,
    *,
    kind: str = "openai_compatible",
    model: str = "m-eval-1",
    enabled: bool = False,
    base_url: str | None = ADDRESS,
) -> str:
    name = f"{PREFIX}{uuid.uuid4().hex[:10]}"
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into ai_providers (name, kind, base_url, model, api_key_encrypted, "
                "price_in_usd, price_out_usd, context_tokens, enabled) "
                "values (:n, :k, :u, :m, :key, 1.5, 6, 100000, :e)"
            ),
            {
                "n": name,
                "k": kind,
                "u": None if kind == "claude" else base_url,
                "m": model,
                "key": encrypt(KEY),
                "e": enabled,
            },
        )
    return name


async def _results(owner_engine: AsyncEngine, name: str) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list(
            (
                await conn.execute(
                    text(
                        "select r.model, r.base_url, r.job, r.prompt_version, r.score, "
                        "r.passed, r.detail "
                        "from ai_eval_results r join ai_providers p on p.id = r.provider_id "
                        "where p.name = :n order by r.ran_at"
                    ),
                    {"n": name},
                )
            ).all()
        )


async def _gate(name: str, job: Any) -> bool:
    """What the router's accuracy gate reads for this provider and job."""
    async with AsyncSession(get_engine()) as session, session.begin():
        provider = (
            await session.execute(text("select id from ai_providers where name = :n"), {"n": name})
        ).scalar_one()
        row = await session.get(AiProvider, provider)
        assert row is not None
        return await has_current_pass(session, row, job)


class Stub:
    """Wraps a scripted backend: counts calls, gives tokens, remembers being closed."""

    def __init__(self, inner: Any, *, tokens: tuple[int, int] = (100, 20)) -> None:
        self.inner = inner
        self.tokens = tokens
        self.calls = 0
        self.closed = False

    def _tok(self, result: Any) -> Any:
        return replace(result, input_tokens=self.tokens[0], output_tokens=self.tokens[1])

    async def ask(self, req: AskRequest) -> AskResult:
        self.calls += 1
        return self._tok(await self.inner.ask(req))  # type: ignore[no-any-return]

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        self.calls += 1
        return self._tok(await self.inner.extract(req))  # type: ignore[no-any-return]

    async def match(self, req: MatchRequest) -> MatchResult:
        self.calls += 1
        return self._tok(await self.inner.match(req))  # type: ignore[no-any-return]

    async def research(self, req: ResearchRequest) -> ResearchResult:
        self.calls += 1
        return self._tok(await self.inner.research(req))  # type: ignore[no-any-return]

    def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        self.calls += 1
        return self.inner.converse(req)  # type: ignore[no-any-return]

    async def aclose(self) -> None:
        self.closed = True


@pytest.fixture
def install(monkeypatch: pytest.MonkeyPatch) -> Callable[[Any], dict[str, Any]]:
    """Make ``provider_backend`` build ``backend`` (and record the key it was given)."""

    def _install(backend: Any) -> dict[str, Any]:
        seen: dict[str, Any] = {"built": 0}

        def build(provider: AiProvider, api_key: str | None) -> ModelBackend:
            seen["built"] += 1
            seen["key"] = api_key
            return backend  # type: ignore[no-any-return]

        monkeypatch.setattr(providers, "build_backend", build)
        return seen

    return _install


def _questions() -> list[Any]:
    return questions_run.load_cases(questions_run.DEFAULT_CASES)


class WrongOn(questions_run.OracleBackend):
    """The oracle, refusing the first ``n`` questions."""

    def __init__(self, cases: list[Any], n: int) -> None:
        super().__init__(cases)
        self._wrong = {c.question for c in cases[:n]}

    async def ask(self, req: AskRequest) -> AskResult:
        if req.question in self._wrong:
            return AskResult("refused", [], "m-eval-1", 0, 0)
        return await super().ask(req)


def _no_secrets(*texts: str) -> None:
    for t in texts:
        assert KEY not in t
        assert ADDRESS not in t
        assert "localhost:11434" not in t


# --- the questions run --------------------------------------------------------------------


async def test_a_passing_questions_run_stores_a_pass_the_gate_reads(
    owner_engine: AsyncEngine,
    install: Callable[[Any], dict[str, Any]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    name = await _provider(owner_engine, enabled=False)  # a provider still off can be evaluated
    cases = _questions()
    stub = Stub(questions_run.OracleBackend(cases))
    seen = install(stub)

    assert await questions_run.main(["--provider", name, "--yes"]) == 0

    assert seen["key"] == KEY  # decrypted for the connector, never printed
    assert stub.closed
    rows = await _results(owner_engine, name)
    assert len(rows) == 1
    row = rows[0]
    assert (row.model, row.job, row.prompt_version, row.passed) == (
        "m-eval-1",
        "questions",
        QV_PROMPT_VERSION,
        True,
    )
    assert row.score == Decimal("1.0000")
    n = len(cases)
    assert row.detail["cases"] == n and row.detail["passed"] == n
    assert row.detail["errors"] == 0
    assert row.detail["min_pass"] == 0.95
    assert row.detail["input_tokens"] == 100 * n and row.detail["output_tokens"] == 20 * n
    usd = (Decimal("1.5") * 100 * n + Decimal(6) * 20 * n) / 1_000_000
    # a decimal string, as the usage API gives money: never a float
    assert row.detail["usd_estimate"] == f"{usd.quantize(Decimal('0.000001')):f}"
    assert row.base_url == ADDRESS  # the address the run was sent to
    stored = json.dumps(row.detail)
    _no_secrets(stored)
    assert not any(c.question in stored for c in cases)
    assert await _gate(name, "questions")
    out, err = capsys.readouterr()
    _no_secrets(out, err)


async def test_a_questions_run_at_90_percent_stores_a_fail(
    owner_engine: AsyncEngine, install: Callable[[Any], dict[str, Any]]
) -> None:
    name = await _provider(owner_engine)
    cases = _questions()
    assert len(cases) == 10
    install(Stub(WrongOn(cases, 1)))

    assert await questions_run.main(["--provider", name, "--yes"]) == 1

    [row] = await _results(owner_engine, name)
    assert row.passed is False
    assert row.score == Decimal("0.9000")
    assert row.detail["passed"] == 9
    assert not await _gate(name, "questions")


async def test_a_backend_error_fails_that_case_and_is_printed_by_type_only(
    owner_engine: AsyncEngine,
    install: Callable[[Any], dict[str, Any]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    name = await _provider(owner_engine)
    cases = _questions()

    class Boom(questions_run.OracleBackend):
        async def ask(self, req: AskRequest) -> AskResult:
            if req.question == cases[0].question:
                raise RuntimeError(f"connect failed to {ADDRESS} with key {KEY}")
            return await super().ask(req)

    install(Stub(Boom(cases)))

    assert await questions_run.main(["--provider", name, "--yes"]) == 1

    [row] = await _results(owner_engine, name)
    assert row.passed is False and row.detail["errors"] == 1
    out, err = capsys.readouterr()
    assert "RuntimeError" in out
    _no_secrets(out, err, json.dumps(row.detail))


async def test_an_interrupted_run_stores_nothing(
    owner_engine: AsyncEngine, install: Callable[[Any], dict[str, Any]]
) -> None:
    name = await _provider(owner_engine)
    cases = _questions()

    class Interrupted(questions_run.OracleBackend):
        async def ask(self, req: AskRequest) -> AskResult:
            if req.question == cases[2].question:
                raise asyncio.CancelledError
            return await super().ask(req)

    stub = Stub(Interrupted(cases))
    install(stub)

    with pytest.raises(asyncio.CancelledError):
        await questions_run.main(["--provider", name, "--yes"])

    assert await _results(owner_engine, name) == []
    assert stub.closed


async def test_without_yes_and_n_on_stdin_nothing_runs_and_nothing_is_stored(
    owner_engine: AsyncEngine,
    install: Callable[[Any], dict[str, Any]],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name = await _provider(owner_engine)
    stub = Stub(questions_run.OracleBackend(_questions()))
    install(stub)

    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr("sys.stdin", Terminal("n\n"))
    assert await questions_run.main(["--provider", name]) == 1

    assert stub.calls == 0 and stub.closed
    assert await _results(owner_engine, name) == []
    out, err = capsys.readouterr()
    assert "Continue? [y/N]" in out
    assert name in out and "openai_compatible" in out and "m-eval-1" in out
    assert "1.5" in out and "6" in out and "estimate" in out
    assert "10" in out  # the number of cases
    _no_secrets(out, err)


async def test_a_yes_on_a_terminal_runs(
    owner_engine: AsyncEngine,
    install: Callable[[Any], dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name = await _provider(owner_engine)
    install(Stub(questions_run.OracleBackend(_questions())))

    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    monkeypatch.setattr("sys.stdin", Terminal("y\n"))
    assert await questions_run.main(["--provider", name]) == 0
    assert len(await _results(owner_engine, name)) == 1


@pytest.mark.usefixtures("no_tty")
async def test_a_stdin_that_is_not_a_terminal_counts_as_no(
    owner_engine: AsyncEngine, install: Callable[[Any], dict[str, Any]]
) -> None:
    name = await _provider(owner_engine)
    stub = Stub(questions_run.OracleBackend(_questions()))
    install(stub)

    assert await questions_run.main(["--provider", name]) == 1
    assert stub.calls == 0
    assert await _results(owner_engine, name) == []


async def test_backend_fake_stores_nothing(
    owner_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    name = await _provider(owner_engine)
    called: list[object] = []

    async def record_result(*args: object) -> None:
        called.append(args)

    monkeypatch.setattr(providers, "record_result", record_result)
    assert await questions_run.main(["--backend", "fake"]) == 0
    assert called == []
    assert await _results(owner_engine, name) == []


@pytest.mark.parametrize("mark", ["0.9", "0.5", "0.9499", "nan", "NaN", "inf", "Infinity"])
async def test_a_questions_mark_below_the_standard_is_refused(
    owner_engine: AsyncEngine,
    install: Callable[[Any], dict[str, Any]],
    capsys: pytest.CaptureFixture[str],
    mark: str,
) -> None:
    name = await _provider(owner_engine)
    seen = install(Stub(questions_run.OracleBackend(_questions())))

    assert await questions_run.main(["--provider", name, "--yes", "--min-pass", mark]) == 2

    assert seen["built"] == 0
    assert await _results(owner_engine, name) == []
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and "--min-pass" in err


async def test_a_higher_mark_is_allowed_and_stored(
    owner_engine: AsyncEngine, install: Callable[[Any], dict[str, Any]]
) -> None:
    name = await _provider(owner_engine)
    install(Stub(WrongOn(_questions(), 0)))

    assert await questions_run.main(["--provider", name, "--yes", "--min-pass", "1.0"]) == 0

    [row] = await _results(owner_engine, name)
    assert row.passed is True and row.detail["min_pass"] == 1.0


async def test_a_questions_run_on_a_custom_set_stores_nothing(
    owner_engine: AsyncEngine,
    install: Callable[[Any], dict[str, Any]],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    name = await _provider(owner_engine)
    custom = tmp_path / "cases.yaml"
    shutil.copy(questions_run.DEFAULT_CASES, custom)  # the same cases, but not the bundled file
    stub = Stub(questions_run.OracleBackend(_questions()))
    install(stub)

    assert await questions_run.main(["--provider", name, "--yes", "--cases", str(custom)]) == 0

    assert stub.calls == 10
    assert await _results(owner_engine, name) == []
    out = capsys.readouterr().out
    assert "pass rate: 10/10" in out
    assert providers.NOT_RECORDED_CUSTOM_SET in out


async def test_an_unknown_provider_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert await questions_run.main(["--provider", f"{PREFIX}no-such-provider", "--yes"]) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1
    assert "no-such-provider" in err


async def test_provider_and_backend_together_exit_2(owner_engine: AsyncEngine) -> None:
    name = await _provider(owner_engine)
    for main in (questions_run.main, notices_run.main, pmo_run.main):
        assert await main(["--provider", name, "--backend", "fake", "--yes"]) == 2
    assert await _results(owner_engine, name) == []


async def test_a_refused_address_exits_2_before_building(
    owner_engine: AsyncEngine,
    install: Callable[[Any], dict[str, Any]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    name = await _provider(owner_engine, base_url="http://models.example.com/v1")
    seen = install(Stub(questions_run.OracleBackend(_questions())))

    assert await questions_run.main(["--provider", name, "--yes"]) == 2

    assert seen["built"] == 0
    err = capsys.readouterr().err
    assert "invalid_provider_address" in err
    assert "models.example.com" not in err
    assert await _results(owner_engine, name) == []


async def test_a_claude_provider_run_still_records(
    owner_engine: AsyncEngine, install: Callable[[Any], dict[str, Any]]
) -> None:
    name = await _provider(owner_engine, kind="claude", model="claude-opus-5-5")
    install(Stub(questions_run.OracleBackend(_questions())))

    assert await questions_run.main(["--provider", name, "--yes"]) == 0

    [row] = await _results(owner_engine, name)
    assert (row.model, row.job, row.passed) == ("claude-opus-5-5", "questions", True)


async def test_a_model_changed_during_the_run_stores_nothing(
    owner_engine: AsyncEngine, install: Callable[[Any], dict[str, Any]]
) -> None:
    name = await _provider(owner_engine)
    cases = _questions()

    class Changes(questions_run.OracleBackend):
        async def ask(self, req: AskRequest) -> AskResult:
            if req.question == cases[0].question:
                async with owner_engine.begin() as conn:
                    await conn.execute(
                        text("update ai_providers set model = 'm-eval-2' where name = :n"),
                        {"n": name},
                    )
            return await super().ask(req)

    install(Stub(Changes(cases)))

    assert await questions_run.main(["--provider", name, "--yes"]) == 1
    assert await _results(owner_engine, name) == []


async def test_an_address_changed_during_the_run_stores_nothing(
    owner_engine: AsyncEngine, install: Callable[[Any], dict[str, Any]]
) -> None:
    name = await _provider(owner_engine)
    cases = _questions()

    class Moves(questions_run.OracleBackend):
        async def ask(self, req: AskRequest) -> AskResult:
            if req.question == cases[0].question:
                async with owner_engine.begin() as conn:
                    await conn.execute(
                        text(
                            "update ai_providers set base_url = 'http://localhost:9999/v1' "
                            "where name = :n"
                        ),
                        {"n": name},
                    )
            return await super().ask(req)

    install(Stub(Moves(cases)))

    assert await questions_run.main(["--provider", name, "--yes"]) == 1
    assert await _results(owner_engine, name) == []


async def test_a_claude_provider_result_stores_no_address(
    owner_engine: AsyncEngine, install: Callable[[Any], dict[str, Any]]
) -> None:
    name = await _provider(owner_engine, kind="claude", model="claude-opus-5-5")
    install(Stub(questions_run.OracleBackend(_questions())))
    assert await questions_run.main(["--provider", name, "--yes"]) == 0
    [row] = await _results(owner_engine, name)
    assert row.base_url is None


def test_record_result_refuses_text_in_detail() -> None:
    for text_value in ("the contractor shall", "1.5 USD", "1e5", "nan", "-1", "", "1."):
        with pytest.raises(ValueError):
            providers.check_figures({"cases": 3, "answer": text_value})
    providers.check_figures({"cases": 3, "rate": 0.5, "ok": True, "links": {"a:b": {"n": 1}}})
    providers.check_figures({"usd_estimate": "0.000270"})  # a decimal string is a figure


# --- the notices run ----------------------------------------------------------------------


def _contract_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "cases"
    folder.mkdir()
    shutil.copy(NOTICES_CASES / CONTRACT_FILE, folder / CONTRACT_FILE)
    return folder


class SetOracle:
    """Answers the whole bundled notices set from its own cases (each contract by its
    documents' titles, each letter by its title), plus ``extra`` invented duties on the first
    contract read."""

    def __init__(self, cases: Any, extra: int = 0) -> None:
        self.cases = cases
        self.extra = extra

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        titles = {d.title for d in req.documents}
        if req.task == letters.TASK:
            [case] = [c for c in self.cases.letters if c.letter.title in titles]
            return await notices_run.oracle_letter(case, req.documents[0]).extract(req)
        [contract] = [c for c in self.cases.contracts if {d.title for d in c.documents} == titles]
        result = await RegisterOracle(contract, self.extra).extract(req)
        self.extra = 0
        return result

    async def ask(self, req: AskRequest) -> AskResult:
        raise NotImplementedError

    async def match(self, req: MatchRequest) -> MatchResult:
        raise NotImplementedError

    async def research(self, req: ResearchRequest) -> ResearchResult:
        raise NotImplementedError

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        raise NotImplementedError
        yield  # makes this an async generator


class RegisterOracle:
    """Answers the register with the case's duties, plus ``extra`` invented ones."""

    def __init__(self, case: Any, extra: int = 0) -> None:
        self.case = case
        self.extra = extra

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        assert req.task == register.TASK
        result = await notices_run.oracle_register(self.case, req.documents).extract(req)
        cited = Citation(req.documents[0].document_id, req.documents[0].title, 1, 1, "x")
        invented = [
            ExtractedRecord(
                {
                    "clause_ref": f"99.{i}",
                    "title": "invented",
                    "kind": "notice_to_send",
                    "period_value": "7",
                    "period_unit": "calendar_days",
                    "month_calendar": "",
                    "owing_party": "contractor",
                    "standard_only": "no",
                },
                [cited],
            )
            for i in range(1, self.extra + 1)
        ]
        return replace(result, records=[*result.records, *invented])

    async def ask(self, req: AskRequest) -> AskResult:
        raise NotImplementedError

    async def match(self, req: MatchRequest) -> MatchResult:
        raise NotImplementedError

    async def research(self, req: ResearchRequest) -> ResearchResult:
        raise NotImplementedError

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        raise NotImplementedError
        yield  # makes this an async generator


async def test_a_passing_notices_run_records_reading_which_covers_drafting(
    owner_engine: AsyncEngine, install: Callable[[Any], dict[str, Any]]
) -> None:
    # The bundled set has an Arabic case; without the evals group it is skipped and no run is full.
    pytest.importorskip("uharfbuzz", reason="Arabic shaping needs the evals group")
    name = await _provider(owner_engine)
    cases = notices_run.load_cases(NOTICES_CASES)
    install(Stub(SetOracle(cases)))

    assert await notices_run.main(["--provider", name, "--yes"]) == 0

    [row] = await _results(owner_engine, name)
    assert (row.job, row.passed, row.prompt_version) == ("reading", True, QV_PROMPT_VERSION)
    assert row.detail["duty_recall"] == 1.0 and row.detail["duty_precision"] == 1.0
    assert row.detail["duties_expected"] == sum(len(c.duties) for c in cases.contracts)
    assert row.detail["letter_cases"] == len(cases.letters) and row.detail["errors"] == 0
    _no_secrets(json.dumps(row.detail))
    assert await _gate(name, "reading")
    assert await _gate(name, "drafting")


async def test_the_notices_run_fails_on_precision_even_with_full_recall(
    owner_engine: AsyncEngine, install: Callable[[Any], dict[str, Any]]
) -> None:
    # The bundled set has an Arabic case; without the evals group it is skipped and no run is full.
    pytest.importorskip("uharfbuzz", reason="Arabic shaping needs the evals group")
    name = await _provider(owner_engine)
    cases = notices_run.load_cases(NOTICES_CASES)
    # 25 duties and 3 invented: precision 25/28 = 0.89, at most 0.90 and under the 0.95 mark
    install(Stub(SetOracle(cases, extra=3)))

    assert await notices_run.main(["--provider", name, "--yes"]) == 1

    [row] = await _results(owner_engine, name)
    assert row.passed is False
    assert row.detail["duty_recall"] == 1.0
    assert row.detail["duty_precision"] <= 0.90
    assert row.detail["min_precision"] == 0.95
    assert not await _gate(name, "drafting")


async def test_a_notices_run_on_a_custom_set_stores_nothing(
    owner_engine: AsyncEngine,
    install: Callable[[Any], dict[str, Any]],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    name = await _provider(owner_engine)
    folder = _contract_dir(tmp_path)
    case = notices_run.load_cases(folder).contracts[0]
    install(Stub(RegisterOracle(case)))

    assert await notices_run.main(["--provider", name, "--yes", "--cases-dir", str(folder)]) == 0

    assert await _results(owner_engine, name) == []
    out = capsys.readouterr().out
    assert "duty recall: 13/13" in out
    assert providers.NOT_RECORDED_CUSTOM_SET in out


@pytest.mark.parametrize(
    "flags",
    [
        ["--min-recall", "0.9"],
        ["--min-precision", "0.5"],
        ["--min-recall", "0.94"],
        ["--min-recall", "nan"],
        ["--min-precision", "inf"],
    ],
)
async def test_a_notices_mark_below_the_standard_is_refused(
    owner_engine: AsyncEngine,
    install: Callable[[Any], dict[str, Any]],
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
) -> None:
    name = await _provider(owner_engine)
    seen = install(Stub(SetOracle(notices_run.load_cases(NOTICES_CASES))))

    assert await notices_run.main(["--provider", name, "--yes", *flags]) == 2

    assert seen["built"] == 0
    assert await _results(owner_engine, name) == []
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and flags[0] in err


async def test_the_notices_fake_run_now_checks_precision_too(tmp_path: Path) -> None:
    folder = _contract_dir(tmp_path)
    case = notices_run.load_cases(folder).contracts[0]
    args = ["--backend", "fake", "--cases-dir", str(folder)]
    assert await notices_run.main(args, backend=RegisterOracle(case, extra=2)) == 1
    lowered = [*args, "--min-precision", "0.8"]
    assert await notices_run.main(lowered, backend=RegisterOracle(case, extra=2)) == 0


# --- the links run ------------------------------------------------------------------------


class Matcher:
    async def match(self, req: MatchRequest) -> MatchResult:
        return MatchResult("done", [], "m-eval-1", 0, 0)


@pytest.fixture
def links_eval(monkeypatch: pytest.MonkeyPatch) -> None:
    """``run_eval`` stubbed: one model call, fixed link figures (``test_pmo_eval`` covers the
    real one)."""

    async def run_eval(
        backend_name: str, selected: Any, backend: ModelBackend | None = None
    ) -> pmo_run.EvalResult:
        assert backend_name == "claude" and backend is not None
        await backend.match(MatchRequest("pmo_link_match", [], [], "x"))
        return pmo_run.EvalResult(
            links=[
                pmo_run.LinkScore("activity_cost_element", pmo_run.ALL_BASES, 4, 5, 3),
                pmo_run.LinkScore("activity_cost_element", "model", 4, 5, 3),
            ]
        )

    monkeypatch.setattr(pmo_run, "run_eval", run_eval)


@pytest.mark.usefixtures("links_eval")
async def test_a_links_run_records_the_figures_as_a_pass(
    owner_engine: AsyncEngine, install: Callable[[Any], dict[str, Any]]
) -> None:
    name = await _provider(owner_engine)
    stub = Stub(Matcher(), tokens=(500, 50))
    install(stub)

    assert await pmo_run.main(["--provider", name, "--yes"]) == 0

    [row] = await _results(owner_engine, name)
    assert (row.job, row.passed) == ("links", True)
    assert row.detail["links_expected"] == 4 and row.detail["links_correct"] == 3
    assert row.detail["input_tokens"] == 500
    assert stub.closed


@pytest.mark.usefixtures("links_eval")
async def test_a_links_run_with_the_owners_cases_stores_nothing(
    owner_engine: AsyncEngine,
    install: Callable[[Any], dict[str, Any]],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    name = await _provider(owner_engine)
    install(Stub(Matcher()))

    assert await pmo_run.main(["--provider", name, "--yes", "--cases-dir", str(tmp_path)]) == 0

    assert await _results(owner_engine, name) == []
    assert providers.NOT_RECORDED_CUSTOM_SET in capsys.readouterr().out
