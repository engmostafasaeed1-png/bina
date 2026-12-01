"""Accuracy runs against one configured AI provider, and the results the accuracy gate reads.

``--provider <name>`` on ``evals.run``, ``evals.notices.run`` and ``evals.pmo.run`` runs the
set against that provider's own connector, directly: no routing, no fallback, no spend cap,
no ``ai_usage`` rows. A provider that is switched off can be evaluated (that is how it earns
a pass before it is switched on). An ``openai_compatible`` provider's address is checked
first; a refused one is never built nor sent to.

Before anything is sent, the provider's name, kind, model, prices, the number of cases and an
estimated cost are printed, and ``Continue? [y/N]`` is asked; stdin that is not a terminal
counts as "no" unless ``--yes`` was given. Never the key or the address.

A completed run stores one ``ai_eval_results`` row: the provider's model and address as read
at the start (the row must still have both when the result is stored, or nothing is stored),
the job, the score, whether it passed, the prompt version (``eval_version``: ``QV_PROMPT_VERSION``,
or ``TOOLS_EVAL_VERSION`` for the tools check) and ``detail``. ``detail`` holds
figures only (counts, rates, thresholds, tokens, the estimated cost as a decimal string):
``check_figures`` refuses any other text.

Accuracy runs are not counted in token use: they write no ``ai_usage`` rows, so they show on
neither the Token use screen nor the monthly spend cap. Their tokens and estimated cost are in
the result's ``detail`` only.

A run that stops before every case ran stores nothing. A call that raises is counted as a
failure and reported by the exception's type only: its message may quote the key, the address
or a document.

A stored pass always means the standard bar: with ``--provider`` a mark below
``STANDARD_MIN`` (0.95), or one that is not a finite number (``nan``, ``inf``), is refused
before anything runs (exit 2), a higher one is allowed, and a
run on a custom set (not the bundled one) prints its figures and stores nothing
(``not recorded: custom set``; the exit code follows the marks).
"""

import math
import re
import sys
from collections.abc import AsyncGenerator, Awaitable, Mapping
from decimal import Decimal
from typing import Any, Final, Literal, TextIO, TypeVar

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.addresses import check_address
from app.ai.jobs import Job, eval_version
from app.ai.pricing import estimate_usd
from app.ai.router import ProviderClients, ProviderUnusable, build_backend
from app.ai.types import (
    AskRequest,
    AskResult,
    ConverseError,
    ConverseEvent,
    ConverseRequest,
    ExtractRequest,
    ExtractResult,
    MatchRequest,
    MatchResult,
    ModelBackend,
    ResearchRequest,
    ResearchResult,
    TurnEnd,
)
from app.db import get_engine
from app.platform.models import AiEvalResult, AiProvider

__all__ = [
    "MeteredBackend",
    "ProviderCallFailed",
    "ProviderRunError",
    "NOT_RECORDED_CUSTOM_SET",
    "STANDARD_MIN",
    "check_figures",
    "close_backend",
    "confirm_run",
    "estimate_run_usd",
    "finish_run",
    "lowered_marks",
    "not_recorded_custom_set",
    "open_run",
    "provider_backend",
    "record_result",
    "usage_figures",
]

OPENAI_COMPATIBLE: Final = "openai_compatible"
_SCORE_PLACES: Final = Decimal("0.0001")
# As ``ai_usage.usd_estimate`` (numeric(12, 6)).
_USD_PLACES: Final = Decimal("0.000001")
# A decimal string such as "0.000270": the one kind of text ``detail`` may hold (money).
_DECIMAL_TEXT: Final = re.compile(r"\d{1,12}\.\d{1,6}|\d{1,12}")
# The standard bar a stored pass means. With --provider a mark may be raised, never lowered.
STANDARD_MIN: Final = 0.95
NOT_RECORDED_CUSTOM_SET: Final = "not recorded: custom set"


def lowered_marks(**marks: float) -> str | None:
    """A one-line refusal when any mark is below the standard bar or not a finite number
    (``nan`` compares false with everything, so it would slip past a plain ``<``), else None.
    ``marks`` are the option names (``min_pass=...``) and their values."""
    low = [
        f"--{n.replace('_', '-')} {v}"
        for n, v in marks.items()
        if not (math.isfinite(v) and v >= STANDARD_MIN)
    ]
    if not low:
        return None
    return (
        f"{', '.join(low)} is not a number at or above the standard bar {STANDARD_MIN} "
        "(with --provider a mark can be raised, not lowered)"
    )


def not_recorded_custom_set(passed: bool) -> int:
    """A provider run on a custom set: its figures were printed; nothing is stored."""
    print(NOT_RECORDED_CUSTOM_SET)
    return 0 if passed else 1


R = TypeVar("R", AskResult, ExtractResult, MatchResult, ResearchResult)

# An eval job that gates something without being a routed job: the tools check.
EvalJob = Literal["tools"]


class ProviderRunError(Exception):
    """A provider run that cannot go ahead or cannot be stored; a one-line, printable message
    that never carries the key or the address."""


class ProviderCallFailed(Exception):
    """A provider call raised. Carries the exception's type name only."""


# --- the provider and its backend ---------------------------------------------------------


async def _load_provider(name: str) -> AiProvider:
    async with AsyncSession(get_engine(), expire_on_commit=False) as session, session.begin():
        provider = (
            await session.execute(select(AiProvider).where(AiProvider.name == name))
        ).scalar_one_or_none()
    if provider is None:
        raise ProviderRunError(f"no AI provider named {name!r}")
    return provider


def _build(provider: AiProvider, api_key: str | None) -> ModelBackend:
    # Looked up when called, so a test can replace ``build_backend`` with a stub.
    return build_backend(provider, api_key)


async def provider_backend(name: str) -> tuple[AiProvider, ModelBackend]:
    """The provider named ``name`` and its own connector: direct, no routing, no cap."""
    provider = await _load_provider(name)
    if provider.kind == OPENAI_COMPATIBLE:
        code = check_address(provider.base_url or "")
        if code is not None:
            raise ProviderRunError(f"provider {name!r} cannot be called: {code}")
    try:
        backend = await ProviderClients(build=_build).backend_for(provider)
    except ProviderUnusable as exc:
        raise ProviderRunError(f"provider {name!r} cannot be called: {exc.code}") from None
    return provider, backend


async def close_backend(backend: object) -> None:
    close = getattr(backend, "aclose", None)
    if close is not None:
        await close()


class MeteredBackend:
    """A provider's backend that adds up the tokens of every call and counts the failures (a
    call that raised or answered ``error``). A call that raises is re-raised as
    ``ProviderCallFailed`` with the exception's type name only."""

    def __init__(self, inner: ModelBackend) -> None:
        self.inner = inner
        self.calls = 0
        self.failures = 0
        self.input_tokens = 0
        self.output_tokens = 0

    async def _call(self, call: Awaitable[R]) -> R:
        self.calls += 1
        try:
            result = await call
        except Exception as exc:  # its message may quote the key, the address or a document
            self.failures += 1
            raise ProviderCallFailed(type(exc).__name__) from None
        self.input_tokens += result.input_tokens
        self.output_tokens += result.output_tokens
        if result.status == "error":
            self.failures += 1
        return result

    async def ask(self, req: AskRequest) -> AskResult:
        return await self._call(self.inner.ask(req))

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        return await self._call(self.inner.extract(req))

    async def match(self, req: MatchRequest) -> MatchResult:
        return await self._call(self.inner.match(req))

    async def research(self, req: ResearchRequest) -> ResearchResult:
        return await self._call(self.inner.research(req))

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        """The inner turn's events, passed on; the tokens of its last event are added, and a
        ``ConverseError`` (or a raise) counts as a failure."""
        self.calls += 1
        try:
            async for event in self.inner.converse(req):
                if isinstance(event, TurnEnd | ConverseError):
                    self.input_tokens += event.input_tokens
                    self.output_tokens += event.output_tokens
                    if isinstance(event, ConverseError):
                        self.failures += 1
                yield event
        except Exception as exc:  # its message may quote the key, the address or a document
            self.failures += 1
            raise ProviderCallFailed(type(exc).__name__) from None

    async def aclose(self) -> None:
        await close_backend(self.inner)


# --- cost and confirmation ----------------------------------------------------------------


def estimate_run_usd(provider: AiProvider, input_tokens: int, output_tokens: int) -> Decimal:
    """What ``input_tokens`` and ``output_tokens`` cost at the provider's own prices."""
    return estimate_usd(provider.price_in_usd, provider.price_out_usd, input_tokens, output_tokens)


def _usd(value: Decimal) -> str:
    return f"{value.normalize():f}"


def confirm_run(
    provider: AiProvider,
    *,
    cases: int,
    input_tokens: int,
    output_tokens: int,
    yes: bool,
    stdin: TextIO | None = None,
) -> bool:
    """Print what the run will use and what it may cost, then ask. Never the key or address."""
    cost = estimate_run_usd(provider, input_tokens, output_tokens).quantize(Decimal("0.01"))
    print(f"provider: {provider.name} (kind {provider.kind})")
    print(f"model: {provider.model}")
    print(
        f"prices: {_usd(provider.price_in_usd)} USD per million input tokens, "
        f"{_usd(provider.price_out_usd)} USD per million output tokens"
    )
    print(f"cases: {cases}")
    print(
        f"cost estimate: about {input_tokens:,} input and {output_tokens:,} output tokens, "
        f"about {cost} USD (an estimate: the run can cost more)"
    )
    if yes:
        return True
    stream = stdin if stdin is not None else sys.stdin
    if stream is None or not stream.isatty():
        print("stdin is not a terminal: pass --yes to run. Nothing was run.")
        return False
    print("Continue? [y/N] ", end="", flush=True)
    if stream.readline().strip().lower() in ("y", "yes"):
        return True
    print("Nothing was run.")
    return False


async def open_run(
    name: str, *, cases: int, input_tokens: int, output_tokens: int, yes: bool
) -> tuple[AiProvider, MeteredBackend] | int:
    """The provider and its metered backend, once confirmed; else the exit code (2: the
    provider cannot be used, 1: not confirmed)."""
    try:
        provider, backend = await provider_backend(name)
    except ProviderRunError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        confirmed = confirm_run(
            provider, cases=cases, input_tokens=input_tokens, output_tokens=output_tokens, yes=yes
        )
    except BaseException:
        await close_backend(backend)
        raise
    if not confirmed:
        await close_backend(backend)
        return 1
    return provider, MeteredBackend(backend)


# --- the stored result --------------------------------------------------------------------


def check_figures(detail: Mapping[str, Any]) -> None:
    """Refuse a ``detail`` holding anything but figures: numbers, booleans, None, decimal
    strings (money, such as ``"0.000270"``), and nested mappings of them (keys are labels). No
    other text, so no document, question, answer, key or address can be stored."""
    for key, value in detail.items():
        if not isinstance(key, str):
            raise ValueError("detail keys must be labels")
        if isinstance(value, Mapping):
            check_figures(value)
        elif isinstance(value, str):
            if _DECIMAL_TEXT.fullmatch(value) is None:
                raise ValueError(f"detail {key!r} is not a figure")
        elif value is not None and not isinstance(value, int | float | bool):
            raise ValueError(f"detail {key!r} is not a figure")


def usage_figures(provider: AiProvider, backend: MeteredBackend) -> dict[str, Any]:
    """The tokens the run used and their estimated cost at the provider's prices (a decimal
    string, like the usage API: money is never a float)."""
    usd = estimate_run_usd(provider, backend.input_tokens, backend.output_tokens)
    return {
        "calls": backend.calls,
        "failed_calls": backend.failures,
        "input_tokens": backend.input_tokens,
        "output_tokens": backend.output_tokens,
        "usd_estimate": f"{usd.quantize(_USD_PLACES):f}",
    }


async def record_result(
    provider: AiProvider, job: Job | EvalJob, score: Decimal, passed: bool, detail: dict[str, Any]
) -> None:
    """Store one result for ``provider`` on ``job``, with the model and address it was run on
    and the present prompt version. Nothing is stored when the provider was removed, or its
    model or address changed, since the run started: the row is read ``FOR SHARE`` so neither
    can change until the result is stored."""
    check_figures(detail)
    async with AsyncSession(get_engine()) as session, session.begin():
        now = (
            await session.execute(
                select(AiProvider.model, AiProvider.base_url)
                .where(AiProvider.id == provider.id)
                .with_for_update(read=True)
            )
        ).one_or_none()
        if now is None or (now.model, now.base_url) != (provider.model, provider.base_url):
            raise ProviderRunError(
                "the provider was removed or its model or address changed during the run; "
                "nothing was recorded"
            )
        session.add(
            AiEvalResult(
                provider_id=provider.id,
                model=provider.model,
                base_url=provider.base_url,
                job=job,
                prompt_version=eval_version(job),
                score=score.quantize(_SCORE_PLACES),
                passed=passed,
                detail=detail,
            )
        )


async def finish_run(
    provider: AiProvider, job: Job | EvalJob, score: Decimal, passed: bool, detail: dict[str, Any]
) -> int:
    """Store the result and say so; the exit code: 0 on a pass, 1 on a fail or when nothing
    could be stored."""
    try:
        await record_result(provider, job, score, passed, detail)
    except ProviderRunError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        await get_engine().dispose()
    verdict = "PASSED" if passed else "FAILED"
    print(
        f"recorded: provider {provider.name}, model {provider.model}, job {job}, "
        f"score {score.quantize(_SCORE_PLACES)}, {verdict} "
        f"(prompt version {eval_version(job)})"
    )
    return 0 if passed else 1
