"""Routing each AI call to a provider: by job, with a fallback, company pins and an accuracy gate.

``RoutingBackend`` is a customer company's backend in the ``settings`` mode. For every call it
reads, in one short transaction on the runtime engine (the platform tables have no row-level
security): the master switch and the cap, the company's pin, the job's routing row, those
providers and their latest accuracy results. No connection is held while a provider works.
Then:

1. The master switch off -> ``ai_off``; this month's spend at or above the cap ->
   ``spend_cap_reached``. Nothing else is read.
2. The task's job (``job_of``). An unknown task fails closed with ``ai_unavailable``.
3. A pinned company goes to its provider only: off -> ``provider_off``; a cited job it has not
   passed -> ``provider_not_passed``; whatever the call returns (a transient failure,
   ``scanned_needs_claude``) is the answer. Never another provider.
4. Otherwise the primary, then the fallback. A provider that is off, or one that has not passed
   a cited job, is skipped; with none left the call fails with ``provider_not_passed`` when one
   was skipped for the gate, else ``provider_off``.
5. ``scanned_needs_claude``, and ``not_supported`` (web research on a provider without a search
   tool), go once to the first enabled ``claude`` provider among the primary and the fallback
   not yet tried. A failure of the primary flagged ``retryable`` by
   its connector (connection, timeout, 429, 5xx) goes once to the fallback; that is the only
   rule, for every kind. A refusal, ``answer_not_verified``, ``answer_cut_off`` or
   ``document_too_large`` never does, nor a provider that could not be used at all (a refused
   address, no key, a key that cannot be decrypted): that is a set-up fault, not a passing one.
   An exception escaping a connector is logged by type only and answered as a non-retryable
   ``ai_unavailable``; it never propagates.

The cap is checked once per routed call, before its first attempt. One call's primary attempt
and its fallback attempt together may therefore take the month's spend past the cap by what
that one call cost; the next call is refused.

The gate: a cited job (``CITED_JOBS``) on a provider that is not of kind ``claude`` needs a
current pass on ``GATE_JOB[job]``: the latest result for that provider and job must have
passed, on the provider's present model and address and with the present
``QV_PROMPT_VERSION``. An older pass behind a later fail does not count, nor a pass tied in
time with a fail.

Every attempt on which the connector was invoked is one ``ai_usage`` row with that provider's
name, the model that answered, the tokens, the outcome, and that provider's row prices (a
``claude`` row too: its row prices, not the built-in table). An attempt that failed before any
tokens were used (a connection error, a 5xx) is still a zero-token ``error`` row. Nothing is
recorded when the router refused before invoking a connector (switch, cap, unknown task, a
skipped or unusable provider), when the connector's own checks stopped it before sending
(``scanned_needs_claude``, ``document_too_large`` or ``not_supported``, with no tokens), or when
the connector raised. ``not_supported`` goes to Claude like a scan (rule 5), never to a fallback
of another kind; with no Claude provider on the route it is the answer.

Conversation turns (``converse``, the tender agent) follow the same route, with these
differences:

- The switch and the cap are checked before every attempt, the fallback's too.
- The agent's jobs (``TOOL_JOBS``) on a provider that is not Claude also need a current pass on
  the ``tools`` eval (``TOOLS_EVAL_JOB``; the same "current" rules, with the tools check's own
  ``TOOLS_EVAL_VERSION``), else the provider is skipped (``provider_not_passed``).
  ``agent_fast`` (summaries, no tools) is not.
- The fallback is tried only when the primary's turn failed **before its first event**: its
  first event is a ``ConverseError`` flagged ``retryable`` (``tools_not_supported`` is), or the
  connector raised before yielding anything. Once any event was passed on, every later one is
  passed on as it comes and the turn never switches provider, whatever happens.
- A request with ``pin_provider`` (the provider that answered an earlier step of the same
  agent turn) goes to that provider only, with no fallback. When it is no longer usable on the
  route (off, not passed, or no longer routed), the turn ends with a non-retryable
  ``provider_changed``: an agent turn never mixes providers.
- Events are passed on untouched, except the last (``TurnEnd`` or ``ConverseError``), which is
  stamped with the provider's name. A turn that stops without a last event, or raises after
  its first event, ends with a non-retryable ``ai_unavailable``.
- Each attempt that reached the provider is one ``ai_usage`` row, recorded from its last
  event (``answered``, ``refused`` or ``error``), cut-off turns included; one that raised
  after its first event is a zero-token ``error`` row. A connector that raised before any
  event, a provider that could not be used, and an OpenAI-compatible provider's own
  before-sending refusal (``document_too_large`` with no tokens) are not recorded.

What reaches a result: the provider's display name (``provider``) and ``model``, the
provider's model name, visible to the company as Claude's model name is today. Nothing else
of ``ai_providers`` (address, key, prices). The key is decrypted only when a backend is built,
and is never logged.
"""

import asyncio
import hashlib
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Final, TypeVar
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.addresses import check_address
from app.ai.claude_backend import UNAVAILABLE_MESSAGE, ClaudeBackend
from app.ai.cut_turn import cut_turn_tokens
from app.ai.jobs import (
    CITED_JOBS,
    GATE_JOB,
    TOOL_JOBS,
    TOOLS_EVAL_JOB,
    Job,
    UnknownTask,
    eval_version,
    job_of,
)
from app.ai.openai_backend import NOT_SUPPORTED, OpenAICompatibleBackend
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
    TextDelta,
    TurnEnd,
)
from app.ai.unavailable import (
    AI_OFF,
    AI_UNAVAILABLE,
    MESSAGES,
    MODEL,
    NO_AI_KEY,
    PROVIDER_NOT_PASSED,
    PROVIDER_OFF,
    SPEND_CAP_REACHED,
)
from app.ai.usage import month_spend_usd, record_call, record_turn
from app.db import get_engine
from app.platform.models import AiCompanyPin, AiEvalResult, AiProvider, AiRouting, PlatformSettings
from app.platform.secrets import decrypt

__all__ = ["ProviderClients", "ProviderUnusable", "RoutingBackend", "build_backend"]

logger = logging.getLogger(__name__)

CLAUDE: Final = "claude"
OPENAI_COMPATIBLE: Final = "openai_compatible"
SCANNED_NEEDS_CLAUDE: Final = "scanned_needs_claude"
# What only a Claude provider can do: such a failure goes to the route's Claude provider.
_NEEDS_CLAUDE: Final = frozenset({SCANNED_NEEDS_CLAUDE, NOT_SUPPORTED})
# Checks the connector makes before it sends anything: such a failure, with no tokens, never
# reached the provider and is not recorded.
_BEFORE_SENDING: Final = frozenset({SCANNED_NEEDS_CLAUDE, "document_too_large", NOT_SUPPORTED})

Result = AskResult | ExtractResult | MatchResult | ResearchResult
R = TypeVar("R", AskResult, ExtractResult, MatchResult, ResearchResult)


# --- backends per provider -------------------------------------------------------------------


class ProviderUnusable(Exception):
    """A provider cannot be called at all (refused address, no key, undecryptable key). Carries
    only the code for the result: never the address, the key or the underlying error."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def build_backend(
    provider: AiProvider, api_key: str | None, *, transport: httpx.AsyncBaseTransport | None = None
) -> ModelBackend:
    """The connector for one provider row, with its decrypted key."""
    if provider.kind == CLAUDE:
        return ClaudeBackend(api_key=api_key or "", model=provider.model)
    return OpenAICompatibleBackend(
        base_url=provider.base_url or "",
        api_key=api_key,
        model=provider.model,
        context_tokens=provider.context_tokens,
        transport=transport,
    )


BuildBackend = Callable[[AiProvider, str | None], ModelBackend]
# (kind, SHA-256 of the encrypted key bytes, model, address, context size): a change of any of
# them is a new backend. Never the key itself.
_Fingerprint = tuple[str, str, str, str, int]


def _fingerprint(provider: AiProvider) -> _Fingerprint:
    stored = provider.api_key_encrypted
    key_hash = hashlib.sha256(bytes(stored)).hexdigest() if stored is not None else ""
    return (
        provider.kind,
        key_hash,
        provider.model,
        provider.base_url or "",
        provider.context_tokens,
    )


@dataclass
class _Entry:
    fingerprint: _Fingerprint
    updated_at: datetime | None
    backend: ModelBackend


def _newer(incoming: datetime | None, cached: datetime | None) -> bool:
    """Whether a row read at ``incoming`` may replace the backend built from ``cached``. An
    equal time counts as newer, so a change made without moving ``updated_at`` still takes
    effect; a row without a time (never stored) always does."""
    return incoming is None or cached is None or incoming >= cached


class ProviderClients:
    """One backend per provider, cached by its settings, for every company.

    When a provider's settings change, a new backend is built and the old one is retired, not
    closed: a call that started on it may still be running. Retired backends are closed by
    ``aclose`` at shutdown only; one is kept per settings change, which the owner makes by
    hand, so the list stays small.

    Two calls can read the row on either side of a change. A row older than the cached
    backend's (by ``updated_at``) builds nothing and replaces nothing: that call is served by
    the newer backend (its routing, gate and prices still come from the row it read), so the
    cache never flips back to old settings.
    """

    def __init__(self, build: BuildBackend = build_backend) -> None:
        self._build = build
        self._entries: dict[UUID, _Entry] = {}
        self._retired: list[ModelBackend] = []
        self._lock = asyncio.Lock()

    async def backend_for(self, provider: AiProvider) -> ModelBackend:
        """The provider's backend; raises ``ProviderUnusable`` when it cannot be called."""
        if provider.kind == CLAUDE:
            if provider.api_key_encrypted is None:
                raise ProviderUnusable(NO_AI_KEY)
        elif provider.kind == OPENAI_COMPATIBLE:
            # The key goes to this address: a refused one is never built, never sent to.
            if check_address(provider.base_url or "") is not None:
                logger.warning("AI provider %s has a refused address; not called", provider.id)
                raise ProviderUnusable(AI_UNAVAILABLE)
        else:
            raise ProviderUnusable(AI_UNAVAILABLE)
        fingerprint = _fingerprint(provider)
        async with self._lock:  # no awaits inside: building is synchronous
            found = self._entries.get(provider.id)
            if found is not None and (
                found.fingerprint == fingerprint
                or not _newer(provider.updated_at, found.updated_at)
            ):
                return found.backend
            try:
                stored = provider.api_key_encrypted
                api_key = decrypt(bytes(stored)) if stored is not None else None
                backend = self._build(provider, api_key)
            except Exception as exc:  # its message might carry the key: only the type is logged
                logger.warning(
                    "Building the backend of AI provider %s failed: %s",
                    provider.id,
                    type(exc).__name__,
                )
                raise ProviderUnusable(AI_UNAVAILABLE) from None
            if found is not None:  # the provider's settings changed: retire, do not close
                self._retired.append(found.backend)
            self._entries[provider.id] = _Entry(fingerprint, provider.updated_at, backend)
            return backend

    async def aclose(self) -> None:
        async with self._lock:
            backends = [e.backend for e in self._entries.values()] + self._retired
            self._entries, self._retired = {}, []
        for backend in backends:
            await _close(backend)


async def _close(backend: ModelBackend) -> None:
    close = getattr(backend, "aclose", None)
    if close is None:
        return
    try:
        await close()
    except Exception as exc:
        logger.warning("Closing an AI provider's client failed with %s", type(exc).__name__)


# --- reading the route ---------------------------------------------------------------------


@dataclass
class Route:
    """What one call may use: the pinned provider, or the primary and the fallback."""

    job: Job
    pinned: bool
    providers: list[AiProvider]  # pinned: [pin]; else [primary] or [primary, fallback]
    passed: dict[UUID, bool]  # a current gate pass, for each provider the gate applies to
    # a current pass on the tools eval, for each provider that needs one (``needs_tools_pass``)
    tools_passed: dict[UUID, bool] = field(default_factory=dict)

    def gate_ok(self, provider: AiProvider) -> bool:
        cited_ok = not needs_pass(provider, self.job) or self.passed.get(provider.id, False)
        tools_ok = not needs_tools_pass(provider, self.job) or self.tools_passed.get(
            provider.id, False
        )
        return cited_ok and tools_ok


def needs_pass(provider: AiProvider, job: Job) -> bool:
    """A cited job on any provider that is not Claude must hold a current pass."""
    return job in CITED_JOBS and provider.kind != CLAUDE


def needs_tools_pass(provider: AiProvider, job: Job) -> bool:
    """An agent job on any provider that is not Claude must also hold a current tools pass."""
    return job in TOOL_JOBS and provider.kind != CLAUDE


_gated = needs_pass  # the old private name, kept for code that still imports it


# Newest first; of two results at the same time the fail comes first, so a tie counts as a
# fail. The console's accuracy view uses the same order.
LATEST_FIRST: Final = (AiEvalResult.ran_at.desc(), AiEvalResult.passed.asc(), AiEvalResult.id)


def result_is_current(result: AiEvalResult, provider: AiProvider) -> bool:
    """Whether ``result`` was run on what ``provider`` is now: its model, the present prompt
    version of its eval job (``eval_version``: the tools check has its own) and, for a provider
    that is not Claude, its address (a result with no address, recorded before migration 0033,
    never is). The console's accuracy view uses this too."""
    return (
        result.model == provider.model
        and result.prompt_version == eval_version(result.job)
        and (
            provider.kind == CLAUDE
            or (result.base_url is not None and result.base_url == provider.base_url)
        )
    )


async def _latest_is_current_pass(
    session: AsyncSession, provider: AiProvider, eval_job: str
) -> bool:
    latest = (
        await session.scalars(
            select(AiEvalResult)
            .where(AiEvalResult.provider_id == provider.id, AiEvalResult.job == eval_job)
            .order_by(*LATEST_FIRST)
            .limit(1)
        )
    ).one_or_none()
    return latest is not None and latest.passed and result_is_current(latest, provider)


async def has_current_pass(session: AsyncSession, provider: AiProvider, job: Job) -> bool:
    """Whether the latest result of ``provider`` on ``GATE_JOB[job]`` is a pass that is current
    (``result_is_current``). Two results at the same time count as a fail."""
    return await _latest_is_current_pass(session, provider, GATE_JOB[job])


async def has_tools_pass(session: AsyncSession, provider: AiProvider) -> bool:
    """Whether the latest result of ``provider`` on the tools eval is a current pass (the same
    rules as ``has_current_pass``)."""
    return await _latest_is_current_pass(session, provider, TOOLS_EVAL_JOB)


async def read_route(session: AsyncSession, tenant_id: UUID, job: Job) -> Route | str:
    """The company's pin or the job's routing, with the providers; an error code when broken."""
    pin = await session.get(AiCompanyPin, tenant_id)
    if pin is not None:
        provider = await session.get(AiProvider, pin.provider_id)
        if provider is None:
            return AI_UNAVAILABLE
        providers = [provider]
    else:
        routing = await session.get(AiRouting, job)
        if routing is None:
            logger.warning("No AI routing row for job %s", job)
            return AI_UNAVAILABLE
        primary = await session.get(AiProvider, routing.primary_id)
        if primary is None:
            return AI_UNAVAILABLE
        providers = [primary]
        if routing.fallback_id is not None and routing.fallback_id != routing.primary_id:
            fallback = await session.get(AiProvider, routing.fallback_id)
            if fallback is not None:
                providers.append(fallback)
    passed = {
        p.id: await has_current_pass(session, p, job) for p in providers if needs_pass(p, job)
    }
    tools_passed = {
        p.id: await has_tools_pass(session, p) for p in providers if needs_tools_pass(p, job)
    }
    return Route(
        job=job,
        pinned=pin is not None,
        providers=providers,
        passed=passed,
        tools_passed=tools_passed,
    )


# --- failures the router answers itself ----------------------------------------------------


def _message(code: str) -> str:
    return MESSAGES.get(code, UNAVAILABLE_MESSAGE)


def _ask_error(code: str) -> AskResult:
    return AskResult("error", [], MODEL, 0, 0, _message(code), code)


def _extract_error(code: str) -> ExtractResult:
    return ExtractResult("error", [], 0, MODEL, 0, 0, code)


def _match_error(code: str) -> MatchResult:
    return MatchResult("error", [], MODEL, 0, 0, code)


def _research_error(code: str) -> ResearchResult:
    return ResearchResult("error", [], MODEL, 0, 0, code)


def _reached(provider: AiProvider, result: Result) -> bool:
    """Whether the attempt sent anything to the provider (and so is recorded)."""
    return not (
        provider.kind == OPENAI_COMPATIBLE
        and result.status == "error"
        and result.error_code in _BEFORE_SENDING
        and result.input_tokens == 0
        and result.output_tokens == 0
    )


def _turn_reached(provider: AiProvider, end: TurnEnd | ConverseError) -> bool:
    """Whether a turn sent anything to the provider (and so is recorded)."""
    return not (
        isinstance(end, ConverseError)
        and provider.kind == OPENAI_COMPATIBLE
        and end.code in _BEFORE_SENDING
        and end.input_tokens == 0
        and end.output_tokens == 0
    )


async def _close_stream(stream: AsyncGenerator[ConverseEvent, None]) -> None:
    """Close a connector's turn that was left before its end."""
    try:
        await stream.aclose()
    except Exception as exc:
        logger.warning("Closing an AI provider's turn failed with %s", type(exc).__name__)


async def _switch_and_cap(session: AsyncSession) -> str | None:
    """``ai_off`` when the master switch is off, ``spend_cap_reached`` when this month's spend
    is at or above the cap, else None."""
    settings = await session.get(PlatformSettings, 1)
    if settings is None or not settings.enabled:
        return AI_OFF
    if await month_spend_usd(session) >= settings.monthly_cap_usd:
        return SPEND_CAP_REACHED
    return None


def _retryable(result: Result) -> bool:
    """A transient failure, as its connector flagged it, that another provider may be tried for."""
    return result.status == "error" and result.retryable


# --- the router ----------------------------------------------------------------------------


# An agent turn's later step found the provider of its first step no longer usable.
PROVIDER_CHANGED: Final = "provider_changed"


class RoutingBackend:
    """A customer company's backend in the ``settings`` mode: each call routed by its job.
    It does not own the clients: ``SettingsBackends`` closes them."""

    def __init__(self, tenant_id: UUID, clients: ProviderClients) -> None:
        self.tenant_id = tenant_id
        self._clients = clients

    async def aclose(self) -> None:
        """Nothing of its own to release."""

    async def ask(self, req: AskRequest) -> AskResult:
        async def call(backend: ModelBackend) -> AskResult:
            return await backend.ask(req)

        return await self._run(req.task, call, _ask_error)

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        async def call(backend: ModelBackend) -> ExtractResult:
            return await backend.extract(req)

        return await self._run(req.task, call, _extract_error)

    async def match(self, req: MatchRequest) -> MatchResult:
        async def call(backend: ModelBackend) -> MatchResult:
            return await backend.match(req)

        return await self._run(req.task, call, _match_error)

    async def research(self, req: ResearchRequest) -> ResearchResult:
        async def call(backend: ModelBackend) -> ResearchResult:
            return await backend.research(req)

        return await self._run(req.task, call, _research_error)

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        """One conversation turn, routed (see the module's notes on ``converse``)."""
        route = await self._read(req.task)
        if isinstance(route, str):
            yield ConverseError(route, model=MODEL)
            return
        candidates: list[AiProvider] = []
        gate_skipped = False
        for provider in route.providers:
            if not provider.enabled:
                continue
            if not route.gate_ok(provider):
                gate_skipped = True
                continue
            candidates.append(provider)
        if req.pin_provider is not None:
            # a later step of an agent turn: the provider of its first step only, or nothing
            candidates = [p for p in candidates if p.name == req.pin_provider]
            if not candidates:
                yield ConverseError(PROVIDER_CHANGED, model=MODEL, provider=req.pin_provider)
                return
        if not candidates:
            yield ConverseError(PROVIDER_NOT_PASSED if gate_skipped else PROVIDER_OFF, model=MODEL)
            return
        # Only a failure of the primary goes to the fallback: a pinned provider, or a fallback
        # used because the primary was skipped, has nothing behind it.
        if (
            route.pinned
            or req.pin_provider is not None
            or candidates[0].id != route.providers[0].id
        ):
            candidates = candidates[:1]
        for index, provider in enumerate(candidates):
            last = index == len(candidates) - 1
            if index > 0:
                code = await self._switch_and_cap()
                if code is not None:
                    yield ConverseError(code, model=MODEL)
                    return
            async with aclosing(self._converse_attempt(provider, req)) as attempt:
                first = await anext(attempt)
                if isinstance(first, ConverseError) and first.retryable and not last:
                    logger.warning(
                        "AI provider %s failed (%s) before its first event on job %s; trying %s",
                        provider.name,
                        first.code,
                        route.job,
                        candidates[index + 1].name,
                    )
                    continue
                yield first
                async for event in attempt:
                    yield event
                return

    async def _converse_attempt(
        self, provider: AiProvider, req: ConverseRequest
    ) -> AsyncGenerator[ConverseEvent, None]:
        """One turn on ``provider``: its events, ending with exactly one ``TurnEnd`` or
        ``ConverseError`` stamped with the provider's name and prices; recorded when it reached
        the provider. A raise before the first event is a retryable ``ai_unavailable``. A turn
        cut short after its first event (the backend raised or ended without a last event, or
        the caller stopped reading: a timeout) is recorded as an error with the estimated
        tokens of ``app.ai.cut_turn``, as the provider may have billed it."""
        try:
            backend = await self._clients.backend_for(provider)
        except ProviderUnusable as exc:
            yield ConverseError(exc.code, model=MODEL, provider=provider.name)
            return
        started = recorded = False
        answered = 0  # characters of answer text received

        async def record(end: TurnEnd | ConverseError) -> None:
            nonlocal recorded
            recorded = True
            await self._record_turn(provider, req.task, end)

        def failure(retryable: bool = False) -> ConverseError:
            tokens_in, tokens_out = cut_turn_tokens(req, answered) if started else (0, 0)
            return ConverseError(
                AI_UNAVAILABLE,
                retryable=retryable,
                input_tokens=tokens_in,
                output_tokens=tokens_out,
                model=provider.model,
                provider=provider.name,
                price_in_usd=provider.price_in_usd,
                price_out_usd=provider.price_out_usd,
            )

        stream = backend.converse(req)
        end: TurnEnd | ConverseError | None = None
        try:
            try:
                async for event in stream:
                    if isinstance(event, TurnEnd | ConverseError):
                        end = replace(
                            event,
                            provider=provider.name,
                            price_in_usd=provider.price_in_usd,
                            price_out_usd=provider.price_out_usd,
                        )
                        break
                    started = True
                    if isinstance(event, TextDelta):
                        answered += len(event.text)
                    yield event
            except Exception as exc:  # a connector bug; its message may quote the key or history
                logger.error(
                    "AI provider %s raised %s during a turn; answered as unavailable",
                    provider.name,
                    type(exc).__name__,
                )
                end = failure(retryable=not started)
                if started:
                    await record(end)
                yield end
                return
            if end is None:
                logger.error("AI provider %s ended a turn without a last event", provider.name)
                end = failure()
                if started:
                    await record(end)
            else:
                if isinstance(end, ConverseError) and started:
                    end = replace(end, retryable=False)
                if _turn_reached(provider, end):
                    await record(end)
            yield end
        finally:
            await _close_stream(stream)
            if started and not recorded:  # the caller stopped reading mid-turn
                await record(failure())

    async def _record_turn(
        self, provider: AiProvider, task: str, end: TurnEnd | ConverseError
    ) -> None:
        await record_turn(
            self.tenant_id,
            task,
            end,
            model=end.model or provider.model,
            provider=provider.name,
            price_in=provider.price_in_usd,
            price_out=provider.price_out_usd,
        )

    async def _switch_and_cap(self) -> str | None:
        """``ai_off`` or ``spend_cap_reached`` when a call may not go ahead now, else None."""
        async with AsyncSession(get_engine(), expire_on_commit=False) as session, session.begin():
            return await _switch_and_cap(session)

    async def _read(self, task: str) -> Route | str:
        """Everything one call needs, in one short transaction; or the code it fails with."""
        async with AsyncSession(get_engine(), expire_on_commit=False) as session, session.begin():
            stopped = await _switch_and_cap(session)
            if stopped is not None:
                return stopped
            try:
                job = job_of(task)
            except UnknownTask:
                logger.warning("AI call with unknown task %r refused", task)
                return AI_UNAVAILABLE
            return await read_route(session, self.tenant_id, job)

    async def _run(
        self,
        task: str,
        call: Callable[[ModelBackend], Awaitable[R]],
        fail: Callable[[str], R],
    ) -> R:
        route = await self._read(task)
        if isinstance(route, str):
            return fail(route)
        if route.pinned:
            return await self._pinned(route, task, call, fail)
        return await self._routed(route, task, call, fail)

    async def _pinned(
        self,
        route: Route,
        task: str,
        call: Callable[[ModelBackend], Awaitable[R]],
        fail: Callable[[str], R],
    ) -> R:
        """Only the pinned provider, whatever happens: no fallback, no Claude for scans."""
        provider = route.providers[0]
        if not provider.enabled:
            return fail(PROVIDER_OFF)
        if not route.gate_ok(provider):
            return fail(PROVIDER_NOT_PASSED)
        result, _ = await self._attempt(provider, task, call, fail)
        return result

    async def _routed(
        self,
        route: Route,
        task: str,
        call: Callable[[ModelBackend], Awaitable[R]],
        fail: Callable[[str], R],
    ) -> R:
        usable: list[AiProvider] = []
        gate_skipped = False
        for provider in route.providers:
            if not provider.enabled:
                continue
            if not route.gate_ok(provider):
                gate_skipped = True
                continue
            usable.append(provider)
        if not usable:
            return fail(PROVIDER_NOT_PASSED if gate_skipped else PROVIDER_OFF)

        first = usable[0]
        result, reached = await self._attempt(first, task, call, fail)
        if result.status == "error" and result.error_code in _NEEDS_CLAUDE:
            claude = next(
                (p for p in route.providers if p.kind == CLAUDE and p.enabled and p.id != first.id),
                None,
            )
            if claude is None:
                return result
            logger.info("%s: job %s goes to provider %s", result.error_code, route.job, claude.name)
            result, _ = await self._attempt(claude, task, call, fail)
            return result
        primary_tried = first.id == route.providers[0].id
        if reached and primary_tried and len(usable) > 1 and _retryable(result):
            fallback = usable[1]
            logger.warning(
                "AI provider %s failed (%s) on job %s; trying %s",
                first.name,
                result.error_code,
                route.job,
                fallback.name,
            )
            result, _ = await self._attempt(fallback, task, call, fail)
        return result

    async def _attempt(
        self,
        provider: AiProvider,
        task: str,
        call: Callable[[ModelBackend], Awaitable[R]],
        fail: Callable[[str], R],
    ) -> tuple[R, bool]:
        """One call on ``provider``: ``(its result, whether it was called)``. Recorded when it
        reached the provider."""
        try:
            backend = await self._clients.backend_for(provider)
        except ProviderUnusable as exc:
            return replace(fail(exc.code), provider=provider.name), False
        try:
            answered = await call(backend)
        except Exception as exc:  # a connector bug; its message may quote the key or a document
            logger.error(
                "AI provider %s raised %s; answered as unavailable",
                provider.name,
                type(exc).__name__,
            )
            return replace(fail(AI_UNAVAILABLE), provider=provider.name), True
        result = replace(answered, provider=provider.name)
        if _reached(provider, result):
            await record_call(
                self.tenant_id,
                task,
                result,
                provider=provider.name,
                price_in=provider.price_in_usd,
                price_out=provider.price_out_usd,
            )
        return result, True
