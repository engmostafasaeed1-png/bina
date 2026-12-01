"""The tools check from the AI console (platform owner only).

``GET /platform/ai/providers/{id}/tools-check`` says what a run would use and cost (an
estimate, from the provider's own prices) and whether the provider needs one at all (a Claude
provider does not). ``POST`` on the same path runs it: a small scripted tool-calling task
(``app.ai.tools_check``, the same one ``python -m evals.tools.run --provider`` runs) against
that one provider, directly: no routing, no fallback, no spend cap and no ``ai_usage`` rows.
It is a paid call, so the body must carry ``confirmed: true``, which the console sets only
after the owner has read the estimate; without it the run is refused (422
``tools_check_unconfirmed``) and nothing is sent.

The run is synchronous, with a two-minute cap (a few short calls). A run that does not finish
in time answers 504 ``tools_check_timeout`` and stores nothing. One run per provider at a time
in this process (409 ``tools_check_running``): a double click never pays twice. A finished run
stores one ``ai_eval_results`` row (job ``tools``, the provider's model and address as read at
the start, ``TOOLS_EVAL_VERSION``, figures only in ``detail``) that the router's gate reads. A
provider whose model or address changed during the run, or that was deleted, stores nothing
(409 ``provider_changed``). One platform event (``ai_tools_check.run``) names the provider and
the verdict; never a key or an address.
"""

import asyncio
import uuid
from decimal import Decimal
from typing import Final

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.ai.addresses import INVALID_ADDRESS, check_address
from app.ai.jobs import TOOLS_EVAL_JOB, TOOLS_EVAL_VERSION
from app.ai.pricing import estimate_usd
from app.ai.router import build_backend
from app.ai.tools_check import (
    CASES,
    RUN_TIMEOUT_SECONDS,
    MeteredConverse,
    estimated_tokens,
    run_all,
)
from app.platform.ai_common import INVALID_API_KEY, Owner, error, open_session
from app.platform.ai_providers_api import EvalView, _decimal_text, _key_valid, _not_found
from app.platform.events import record_platform_event
from app.platform.models import AiEvalResult, AiProvider
from app.platform.secrets import decrypt

router = APIRouter(prefix="/platform/ai/providers", tags=["platform"])

_SCORE_PLACES: Final = Decimal("0.0001")
_USD_PLACES: Final = Decimal("0.000001")
_USD_SHOWN: Final = Decimal("0.01")

# Providers with a run in flight in this process.
_running: set[uuid.UUID] = set()


class ToolsCheckEstimate(BaseModel):
    needed: bool  # False for Claude: it is exempt from the tools check
    cases: int
    input_tokens: int
    output_tokens: int
    usd_estimate: str  # a decimal string, never a float


class ToolsCheckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmed: bool = False


class ToolsCheckRun(BaseModel):
    result: EvalView
    cases: int
    passed_cases: int
    usd_estimate: str


def _estimate(provider: AiProvider) -> ToolsCheckEstimate:
    tokens_in, tokens_out = estimated_tokens()
    usd = estimate_usd(provider.price_in_usd, provider.price_out_usd, tokens_in, tokens_out)
    return ToolsCheckEstimate(
        needed=provider.kind != "claude",
        cases=len(CASES),
        input_tokens=tokens_in,
        output_tokens=tokens_out,
        usd_estimate=_decimal_text(usd, _USD_SHOWN),
    )


@router.get("/{provider_id}/tools-check", response_model=ToolsCheckEstimate)
async def read_tools_check(
    provider_id: uuid.UUID, user: Owner
) -> ToolsCheckEstimate | JSONResponse:
    async with open_session() as session, session.begin():
        provider = await session.get(AiProvider, provider_id)
        if provider is None:
            return _not_found()
        return _estimate(provider)


@router.post("/{provider_id}/tools-check", response_model=ToolsCheckRun)
async def run_tools_check(
    provider_id: uuid.UUID, body: ToolsCheckIn, user: Owner
) -> ToolsCheckRun | JSONResponse:
    async with open_session() as session, session.begin():
        provider = await session.get(AiProvider, provider_id)
    if provider is None:
        return _not_found()
    if provider.kind == "claude":
        return error(422, "tools_check_not_needed", "Claude needs no tools check.")
    if not body.confirmed:
        return error(
            422, "tools_check_unconfirmed", "Confirm the estimated cost before running the check."
        )
    if provider.base_url is None or check_address(provider.base_url) is not None:
        return error(422, INVALID_ADDRESS, "The provider's address is not allowed.")
    key = decrypt(provider.api_key_encrypted) if provider.api_key_encrypted is not None else None
    if key is not None and not _key_valid(provider.kind, key):
        return error(
            422, INVALID_API_KEY, "The API key is not in the format this provider accepts."
        )
    if provider_id in _running:
        return error(409, "tools_check_running", "A tools check of this provider is running.")

    _running.add(provider_id)
    try:
        backend = build_backend(provider, key)
        metered = MeteredConverse(backend)
        try:
            async with asyncio.timeout(RUN_TIMEOUT_SECONDS):
                score = await run_all(metered)
        except TimeoutError:
            return error(504, "tools_check_timeout", "The provider did not answer in time.")
        finally:
            close = getattr(backend, "aclose", None)
            if close is not None:
                await close()

        passed = score.passed == score.cases
        value = (Decimal(score.passed) / score.cases).quantize(_SCORE_PLACES)
        usd = estimate_usd(
            provider.price_in_usd,
            provider.price_out_usd,
            metered.input_tokens,
            metered.output_tokens,
        ).quantize(_USD_PLACES)
        detail = {
            "cases": score.cases,
            "passed": score.passed,
            "called_right": score.called_right,
            "answered_right": score.answered_right,
            "errors": score.errors,
            "calls": metered.calls,
            "failed_calls": metered.failures,
            "input_tokens": metered.input_tokens,
            "output_tokens": metered.output_tokens,
            "usd_estimate": f"{usd:f}",
        }
        actor = user.email or user.user_id
        async with open_session() as session, session.begin():
            now = (
                await session.execute(
                    select(AiProvider.model, AiProvider.base_url)
                    .where(AiProvider.id == provider.id)
                    .with_for_update(read=True)
                )
            ).one_or_none()
            if now is None or (now.model, now.base_url) != (provider.model, provider.base_url):
                return error(
                    409,
                    "provider_changed",
                    "The provider was removed or its model or address changed during the "
                    "run; nothing was recorded.",
                )
            row = AiEvalResult(
                provider_id=provider.id,
                model=provider.model,
                base_url=provider.base_url,
                job=TOOLS_EVAL_JOB,
                prompt_version=TOOLS_EVAL_VERSION,
                score=value,
                passed=passed,
                detail=detail,
            )
            session.add(row)
            await session.flush()
            await session.refresh(row)
            await record_platform_event(
                session,
                actor,
                "ai_tools_check.run",
                "ai_provider",
                {"provider": provider.name, "passed": passed, "score": f"{value:f}"},
            )
            ran_at = row.ran_at
        return ToolsCheckRun(
            result=EvalView(
                job=TOOLS_EVAL_JOB,
                passed=passed,
                score=_decimal_text(value, _SCORE_PLACES),
                ran_at=ran_at,
                prompt_version=TOOLS_EVAL_VERSION,
                current=True,
            ),
            cases=score.cases,
            passed_cases=score.passed,
            usd_estimate=f"{usd:f}",
        )
    finally:
        _running.discard(provider_id)
