"""AI routing console API (platform owner only): which provider does each job, and pins.

Company and platform code share one database role, so the owner check on both routes is the
only thing keeping a company user away from the routing and the pins.

``GET /platform/ai/routing`` shows, per job, the primary and fallback provider ids and whether
the job is cited; the company pins; and the companies that can be pinned (every company but the
demo company and the Platform company). Each job says whether its primary and fallback are
still allowed now (``primary_ok``, ``fallback_ok``) and each pin whether its provider is
(``ok``): the provider is on and, for one that is not Claude, holds a current pass (and, for a
tools job, a current tools check) where the router asks for one. That only reports; no rule
changes. Providers appear by id only: never a key, an address, a price or a model (the
console joins the ids with the providers list).

``PUT /platform/ai/routing`` changes the routing (``jobs``: every job, each with a primary and
an optional fallback) and/or pins (``pins``: a company and a provider, or ``null`` to unpin).
It is all-or-nothing: every part is checked before anything is written, inside one transaction
that locks the routing rows and the chosen providers, and any refused part answers 422 with
nothing applied and no event recorded. The checks, in order:

1. the body: an unknown job (``unknown_job``); a job missing or without a primary
   (``primary_required``); a fallback equal to its primary (``same_provider``); the same company
   twice in ``pins`` (``invalid_request``);
2. every provider named exists (``unknown_provider``);
3. each job, in job order, primary then fallback: the provider is on (``provider_off``), and on
   a cited job a provider that is not Claude holds a current pass (``provider_not_passed``),
   by the router's own gate (``app.ai.router``); and on a tools job (``TOOL_JOBS``: the
   agent and its second opinion) a provider that is not Claude holds a current tools check
   (``tools_check_required``);
4. each pin, in the order sent: the company is not the demo company (``demo_company``) or the
   Platform company (``platform_company``) and exists (``unknown_company``); its provider is
   on (``provider_off``) and, when it is not Claude, holds a current pass for every cited job
   (``provider_not_passed``) and for every tools job a current tools check
   (``tools_check_required``): a pinned company sends every job there and never anywhere else.

Locking the chosen providers ``FOR UPDATE`` serialises this with the providers API, which locks
the provider row before it checks ``provider_in_use`` to switch one off or delete it: either
the switch-off comes first and this PUT sees the provider off, or this PUT comes first and the
switch-off sees it in use.

In the ``claude`` mode (``BINA_AI_BACKEND``) routing and pins are not used: the PUT answers
409 ``routing_not_active`` and changes nothing. The ``fake`` mode does not refuse.

One platform event per change that changed something (``ai_routing.changed``), naming only the
jobs that changed and the companies pinned or unpinned; never a key, an address or a price.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.jobs import CITED_JOBS, GATE_JOB, JOBS, TOOL_JOBS, TOOLS_EVAL_JOB, Job
from app.ai.router import has_current_pass, has_tools_pass, needs_pass, needs_tools_pass
from app.platform.ai_common import Owner, error, open_session, routing_not_active
from app.platform.ai_providers_api import Refusal
from app.platform.events import record_platform_event
from app.platform.models import AiCompanyPin, AiProvider, AiRouting, PlatformSettings

router = APIRouter(prefix="/platform/ai/routing", tags=["platform"])

# More pins than this in one change is not a console edit.
_MAX_PINS = 500


class JobChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    primary_id: uuid.UUID | None = None
    fallback_id: uuid.UUID | None = None


class PinChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: uuid.UUID
    provider_id: uuid.UUID | None  # null unpins the company


class RoutingChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Every job, or none (the routing stays as it is).
    jobs: dict[str, JobChoice] | None = None
    # Only the companies listed change; the others keep their pin.
    pins: Annotated[list[PinChange], Field(max_length=_MAX_PINS)] = []


class JobView(BaseModel):
    primary_id: uuid.UUID | None  # None only when the job has no routing row (a broken install)
    fallback_id: uuid.UUID | None
    cited: bool
    # The job calls tools: a provider that is not Claude needs a passed tools check for it.
    tools: bool
    # Whether the stored choice is allowed right now (provider on and, on a cited job for a
    # provider that is not Claude, a current pass). Reports only; no rule changes.
    primary_ok: bool
    fallback_ok: bool | None  # None when the job has no fallback


class PinView(BaseModel):
    tenant_id: uuid.UUID
    tenant_name: str | None  # None when the company no longer exists
    provider_id: uuid.UUID
    ok: bool  # on, and passed every cited job (when not Claude): a pin sends every job there


class CompanyOption(BaseModel):
    tenant_id: uuid.UUID
    name: str


class RoutingView(BaseModel):
    jobs: dict[str, JobView]
    pins: list[PinView]
    companies: list[CompanyOption]


async def _settings(session: AsyncSession) -> PlatformSettings | None:
    return await session.get(PlatformSettings, 1)


async def _tenant_names(session: AsyncSession) -> dict[uuid.UUID, str]:
    rows = await session.execute(text("select id, name from tenants order by name, id"))
    return {r.id: r.name for r in rows}


# One gate answer per (provider, gate job), kept for the length of one view.
GateMemo = dict[tuple[uuid.UUID, str], bool]


async def _passed(
    session: AsyncSession, provider: AiProvider, job: Job, memo: GateMemo | None
) -> bool:
    if memo is None:
        return await has_current_pass(session, provider, job)
    key = (provider.id, GATE_JOB[job])
    if key not in memo:
        memo[key] = await has_current_pass(session, provider, job)
    return memo[key]


async def _tools_passed(session: AsyncSession, provider: AiProvider, memo: GateMemo | None) -> bool:
    if memo is None:
        return await has_tools_pass(session, provider)
    key = (provider.id, TOOLS_EVAL_JOB)
    if key not in memo:
        memo[key] = await has_tools_pass(session, provider)
    return memo[key]


async def _job_block(
    session: AsyncSession, provider: AiProvider, job: Job, memo: GateMemo | None = None
) -> str | None:
    """Why the provider may not do the job now: ``provider_off``, ``provider_not_passed`` (a
    cited job without a current accuracy pass) or ``tools_check_required`` (an agent job
    without a current tools pass); None when it may. The first reason in that order."""
    if not provider.enabled:
        return "provider_off"
    if needs_pass(provider, job) and not await _passed(session, provider, job, memo):
        return "provider_not_passed"
    if needs_tools_pass(provider, job) and not await _tools_passed(session, provider, memo):
        return "tools_check_required"
    return None


async def _job_ok(
    session: AsyncSession, provider: AiProvider | None, job: Job, memo: GateMemo | None = None
) -> bool:
    """Whether the provider may do the job now: the same test the PUT applies."""
    return provider is not None and await _job_block(session, provider, job, memo) is None


async def _pin_block(
    session: AsyncSession, provider: AiProvider, memo: GateMemo | None = None
) -> str | None:
    """Why a pin to the provider is not allowed: it must be fit for every job."""
    for job in JOBS:
        reason = await _job_block(session, provider, job, memo)
        if reason is not None:
            return reason
    return None


async def _pin_ok(
    session: AsyncSession, provider: AiProvider | None, memo: GateMemo | None = None
) -> bool:
    return provider is not None and await _pin_block(session, provider, memo) is None


async def _view(session: AsyncSession) -> RoutingView:
    routing = {r.job: r for r in (await session.scalars(select(AiRouting))).all()}
    providers = {
        p.id: p
        for p in (
            await session.scalars(select(AiProvider).execution_options(populate_existing=True))
        ).all()
    }
    memo: GateMemo = {}
    jobs: dict[str, JobView] = {}
    for job in JOBS:
        row = routing.get(job)
        primary_id = row.primary_id if row is not None else None
        fallback_id = row.fallback_id if row is not None else None
        jobs[job] = JobView(
            primary_id=primary_id,
            fallback_id=fallback_id,
            cited=job in CITED_JOBS,
            tools=job in TOOL_JOBS,
            primary_ok=primary_id is not None
            and await _job_ok(session, providers.get(primary_id), job, memo),
            fallback_ok=None
            if fallback_id is None
            else await _job_ok(session, providers.get(fallback_id), job, memo),
        )
    names = await _tenant_names(session)
    pins = (
        await session.scalars(select(AiCompanyPin).execution_options(populate_existing=True))
    ).all()
    settings = await _settings(session)
    special = {
        t
        for t in (
            (settings.demo_tenant_id, settings.platform_tenant_id) if settings is not None else ()
        )
        if t is not None
    }
    pin_views = [
        PinView(
            tenant_id=p.tenant_id,
            tenant_name=names.get(p.tenant_id),
            provider_id=p.provider_id,
            ok=await _pin_ok(session, providers.get(p.provider_id), memo),
        )
        for p in pins
    ]
    return RoutingView(
        jobs=jobs,
        pins=sorted(pin_views, key=lambda v: (v.tenant_name or "", str(v.tenant_id))),
        companies=[
            CompanyOption(tenant_id=tid, name=name)
            for tid, name in names.items()
            if tid not in special
        ],
    )


def _refuse(code: str, detail: str) -> Refusal:
    return Refusal(error(422, code, detail))


def _check_body(body: RoutingChange) -> JSONResponse | None:
    """The checks that need no database (step 1)."""
    if body.jobs is not None:
        unknown = sorted(set(body.jobs) - set(JOBS))
        if unknown:
            return error(422, "unknown_job", "No such job.")
        for job in JOBS:
            choice = body.jobs.get(job)
            if choice is None or choice.primary_id is None:
                return error(422, "primary_required", "Every job needs a primary provider.")
            if choice.fallback_id is not None and choice.fallback_id == choice.primary_id:
                return error(
                    422, "same_provider", "The fallback must be another provider than the primary."
                )
    tenants = [p.tenant_id for p in body.pins]
    if len(set(tenants)) != len(tenants):
        return error(422, "invalid_request", "A company is listed more than once.")
    return None


def _not_passed() -> Refusal:
    return _refuse(
        "provider_not_passed",
        "This provider has not passed the accuracy test for a job that needs citations.",
    )


def _off() -> Refusal:
    return _refuse("provider_off", "This provider is switched off.")


def _tools_required() -> Refusal:
    return _refuse(
        "tools_check_required",
        "This provider has not passed the tools check, which the agent's jobs need.",
    )


def _blocked(reason: str) -> Refusal:
    if reason == "provider_off":
        return _off()
    if reason == "tools_check_required":
        return _tools_required()
    return _not_passed()


async def _check_job(session: AsyncSession, provider: AiProvider, job: Job) -> None:
    reason = await _job_block(session, provider, job)
    if reason is not None:
        raise _blocked(reason)


async def _check_pin(session: AsyncSession, provider: AiProvider) -> None:
    """A pinned company sends every job to its provider: it must be fit for all of them."""
    reason = await _pin_block(session, provider)
    if reason is not None:
        raise _blocked(reason)


@router.get("")
async def read_routing(user: Owner) -> RoutingView:
    async with open_session() as session, session.begin():
        return await _view(session)


@router.put("", response_model=RoutingView)
async def change_routing(body: RoutingChange, user: Owner) -> RoutingView | JSONResponse:
    refused = routing_not_active()
    if refused is not None:
        return refused
    failure = _check_body(body)
    if failure is not None:
        return failure
    actor = user.email or user.user_id
    try:
        # Every refusal is a ``Refusal``: the transaction rolls back, nothing is applied.
        async with open_session() as session, session.begin():
            routing = {
                r.job: r for r in (await session.scalars(select(AiRouting).with_for_update())).all()
            }
            wanted: set[uuid.UUID] = {p.provider_id for p in body.pins if p.provider_id is not None}
            for choice in (body.jobs or {}).values():
                wanted.update(i for i in (choice.primary_id, choice.fallback_id) if i is not None)
            providers = {
                p.id: p
                for p in (
                    await session.scalars(
                        select(AiProvider)
                        .where(AiProvider.id.in_(wanted))
                        .order_by(AiProvider.id)
                        .with_for_update()
                    )
                ).all()
            }
            if wanted - set(providers):
                raise _refuse("unknown_provider", "No such provider.")

            changed_jobs: list[str] = []
            if body.jobs is not None:
                for job in JOBS:
                    choice = body.jobs[job]
                    assert choice.primary_id is not None  # checked in _check_body
                    await _check_job(session, providers[choice.primary_id], job)
                    if choice.fallback_id is not None:
                        await _check_job(session, providers[choice.fallback_id], job)
                    row = routing.get(job)
                    if row is None:
                        session.add(
                            AiRouting(
                                job=job,
                                primary_id=choice.primary_id,
                                fallback_id=choice.fallback_id,
                            )
                        )
                        changed_jobs.append(job)
                    elif (row.primary_id, row.fallback_id) != (
                        choice.primary_id,
                        choice.fallback_id,
                    ):
                        row.primary_id, row.fallback_id = choice.primary_id, choice.fallback_id
                        changed_jobs.append(job)

            pinned: list[str] = []
            unpinned: list[str] = []
            if body.pins:
                settings = await _settings(session)
                demo = settings.demo_tenant_id if settings is not None else None
                platform = settings.platform_tenant_id if settings is not None else None
                names = await _tenant_names(session)
                tenants = [p.tenant_id for p in body.pins]
                current = {
                    p.tenant_id: p
                    for p in (
                        await session.scalars(
                            select(AiCompanyPin)
                            .where(AiCompanyPin.tenant_id.in_(tenants))
                            .with_for_update()
                        )
                    ).all()
                }
                for change in body.pins:
                    tid = change.tenant_id
                    if change.provider_id is None:
                        if tid in current:
                            await session.execute(
                                delete(AiCompanyPin).where(AiCompanyPin.tenant_id == tid)
                            )
                            unpinned.append(str(tid))
                        elif tid not in names:
                            raise _refuse("unknown_company", "No such company.")
                        continue
                    if tid == demo:
                        raise _refuse(
                            "demo_company", "The demo company keeps its scripted answers."
                        )
                    if tid == platform:
                        raise _refuse("platform_company", "The Platform company cannot be pinned.")
                    if tid not in names:
                        raise _refuse("unknown_company", "No such company.")
                    await _check_pin(session, providers[change.provider_id])
                    found = current.get(tid)
                    if found is not None and found.provider_id == change.provider_id:
                        continue
                    await session.execute(
                        insert(AiCompanyPin)
                        .values(tenant_id=tid, provider_id=change.provider_id)
                        .on_conflict_do_update(
                            index_elements=[AiCompanyPin.tenant_id],
                            set_={"provider_id": change.provider_id},
                        )
                    )
                    pinned.append(str(tid))

            if changed_jobs or pinned or unpinned:
                await session.flush()
                await record_platform_event(
                    session,
                    actor,
                    "ai_routing.changed",
                    "ai_routing",
                    # Names and company ids only: never a key, an address or a price.
                    {"jobs": sorted(changed_jobs), "pinned": pinned, "unpinned": unpinned},
                )
            return await _view(session)
    except Refusal as refusal:
        return refusal.response
