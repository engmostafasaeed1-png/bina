"""AI providers console API (platform owner only): add, edit, test and delete providers.

Company and platform code share one database role, so the owner check on every route is the only
thing keeping a company user away from the encrypted keys. A key is write-only: it is stored
Fernet-encrypted and shown only as a mask plus its last four characters (and not even those
when the key is short enough for them to give it away). It is never returned, logged, put in a
platform event or echoed in an error. Request bodies are never logged.

A stored key belongs to the address it was given for. A change of address on a provider with
a stored key is refused (``key_required_for_new_address``) unless the same request gives a new
key or removes it (``"-"``) and carries ``confirmed: true``. Accuracy results are bound to the
address too: one run against another address is not current (``app.ai.router``).

Prices and scores are decimal strings, never floats. In the ``claude`` mode
(``BINA_AI_BACKEND``) routing is not used, so switching a provider on is refused
(``routing_not_active``).
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.addresses import INVALID_ADDRESS, check_address
from app.ai.claude_backend import ClaudeBackend
from app.ai.openai_backend import OpenAICompatibleBackend
from app.ai.router import LATEST_FIRST, result_is_current
from app.platform.ai_common import (
    CLEAR_KEY,
    INVALID_API_KEY,
    KEY_MASK_PREFIX,
    AiTestResult,
    Owner,
    error,
    looks_like_key,
    open_session,
    routing_not_active,
)
from app.platform.events import record_platform_event
from app.platform.models import AiCompanyPin, AiEvalResult, AiProvider, AiRouting
from app.platform.secrets import decrypt, encrypt

Kind = Literal["claude", "openai_compatible"]

router = APIRouter(prefix="/platform/ai/providers", tags=["platform"])

_OTHER_KEY_MIN, _OTHER_KEY_MAX = 1, 512
# A key shorter than this shows none of its characters: its last four would be most of it.
_LAST4_MIN_KEY = 16
_MASK_OTHER = "…"
# A ping sends no document, so the context size it is built with is never used.
_PING_CONTEXT_TOKENS = 1000

Price = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=6)]
Tokens = Annotated[int, Field(ge=1000, le=100_000_000)]
Name = Annotated[str, Field(min_length=1, max_length=100)]
# Trimmed, so a model name of spaces only is refused like an empty one.
Model = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class ProviderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    kind: Kind
    base_url: str | None = Field(default=None, max_length=2000)
    model: Model
    # Write-only. Missing, null or "" means no key.
    api_key: SecretStr | None = None
    price_in_usd: Price
    price_out_usd: Price
    context_tokens: Tokens
    confirmed: bool = False
    enabled: bool = False


class ProviderChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    kind: Kind | None = None
    base_url: str | None = Field(default=None, max_length=2000)
    model: Model | None = None
    # Write-only. Missing, null or "" keeps the stored key, "-" clears it.
    api_key: SecretStr | None = None
    price_in_usd: Price | None = None
    price_out_usd: Price | None = None
    context_tokens: Tokens | None = None
    confirmed: bool | None = None
    enabled: bool | None = None
    # Needed to switch off a provider that routing or a company pin still uses.
    force: bool = False


class ProviderTestIn(BaseModel):
    """Either ``id`` (a saved provider, tested with its stored key) or a draft."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None = None
    kind: Kind | None = None
    base_url: str | None = Field(default=None, max_length=2000)
    model: Model | None = None
    # Used for this one call and stored nowhere.
    api_key: SecretStr | None = None


class EvalView(BaseModel):
    job: str
    passed: bool
    score: str  # a decimal string, never a float
    ran_at: datetime
    prompt_version: str
    current: bool


class ProviderView(BaseModel):
    id: uuid.UUID
    name: str
    kind: Kind
    base_url: str | None
    model: str
    key_set: bool
    key_masked: str | None
    # USD per million tokens, as decimal strings (like the usage API): never floats.
    price_in_usd: str
    price_out_usd: str
    context_tokens: int
    confirmed_by: str | None
    confirmed_at: datetime | None
    enabled: bool
    in_use: bool
    results: list[EvalView]


class Refusal(Exception):
    """Raised inside a transaction to answer an error: leaving the ``begin()`` block this way
    rolls everything back, so an error answer never leaves a half-applied change behind."""

    def __init__(self, response: JSONResponse) -> None:
        self.response = response


_NAME_CONSTRAINT = "ai_providers_name_key"
KEY_REQUIRED_FOR_NEW_ADDRESS = "key_required_for_new_address"


def is_name_conflict(exc: IntegrityError) -> bool:
    """True only when the violated constraint is the unique one on ``name``."""
    cause = getattr(exc.orig, "__cause__", None)
    return getattr(cause, "constraint_name", None) == _NAME_CONSTRAINT


def _key_valid(kind: str, key: str) -> bool:
    if kind == "claude":
        return looks_like_key(key)
    return (
        _OTHER_KEY_MIN <= len(key) <= _OTHER_KEY_MAX
        and key.isascii()
        and key.isprintable()
        and not any(c.isspace() for c in key)
    )


def _bad_key() -> JSONResponse:
    return error(422, INVALID_API_KEY, "The API key is not in the format this provider accepts.")


def _bad_address() -> JSONResponse:
    return error(
        422,
        INVALID_ADDRESS,
        "The address must be https, or http to this machine or a private network address.",
    )


# As stored: numeric(12, 6) prices, numeric(5, 4) scores. A row just written still holds the
# request's Decimal, so the places are set here, not left to the database.
_PRICE_PLACES = Decimal("0.000001")
_SCORE_PLACES = Decimal("0.0001")


def _decimal_text(value: Decimal, places: Decimal) -> str:
    """Money and scores as decimal strings (like the usage API), never floats."""
    return f"{Decimal(value).quantize(places):f}"


def _mask(row: AiProvider) -> str | None:
    if row.api_key_encrypted is None:
        return None
    prefix = KEY_MASK_PREFIX if row.kind == "claude" else _MASK_OTHER
    return f"{prefix}{row.api_key_last4 or ''}"


def _last4(key: str) -> str:
    return key[-4:] if len(key) >= _LAST4_MIN_KEY else ""


def _clean_address(kind: str, base_url: str | None) -> tuple[str | None, JSONResponse | None]:
    """The address to store (no trailing slash), or the error answer."""
    if kind == "claude":
        if base_url:
            return None, error(422, "invalid_request", "A Claude provider has no address.")
        return None, None
    if not base_url or check_address(base_url) is not None:
        return None, _bad_address()
    return base_url.rstrip("/"), None


async def ids_in_use(session: AsyncSession) -> set[uuid.UUID]:
    """Providers that routing (primary or fallback) or a company pin refers to."""
    routed = await session.execute(select(AiRouting.primary_id, AiRouting.fallback_id))
    used: set[uuid.UUID] = set()
    for primary, fallback in routed:
        used.add(primary)
        if fallback is not None:
            used.add(fallback)
    used.update((await session.scalars(select(AiCompanyPin.provider_id))).all())
    return used


async def _results(
    session: AsyncSession, rows: list[AiProvider]
) -> dict[uuid.UUID, list[EvalView]]:
    """The latest result per job for each provider, ``current`` when it is current for the
    provider. The order and the rule are the router's own (``LATEST_FIRST``,
    ``result_is_current``), so the console and the accuracy gate never disagree."""
    by_id = {r.id: r for r in rows}
    found = await session.scalars(
        select(AiEvalResult).where(AiEvalResult.provider_id.in_(by_id)).order_by(*LATEST_FIRST)
    )
    out: dict[uuid.UUID, dict[str, EvalView]] = {}
    for res in found:
        per_job = out.setdefault(res.provider_id, {})
        if res.job in per_job:
            continue
        per_job[res.job] = EvalView(
            job=res.job,
            passed=res.passed,
            score=_decimal_text(res.score, _SCORE_PLACES),
            ran_at=res.ran_at,
            prompt_version=res.prompt_version,
            current=result_is_current(res, by_id[res.provider_id]),
        )
    return {pid: sorted(v.values(), key=lambda e: e.job) for pid, v in out.items()}


async def _views(session: AsyncSession, rows: list[AiProvider]) -> list[ProviderView]:
    used = await ids_in_use(session)
    results = await _results(session, rows)
    return [
        ProviderView(
            id=r.id,
            name=r.name,
            kind=r.kind,  # type: ignore[arg-type]
            base_url=r.base_url,
            model=r.model,
            key_set=r.api_key_encrypted is not None,
            key_masked=_mask(r),
            price_in_usd=_decimal_text(r.price_in_usd, _PRICE_PLACES),
            price_out_usd=_decimal_text(r.price_out_usd, _PRICE_PLACES),
            context_tokens=r.context_tokens,
            confirmed_by=r.confirmed_by,
            confirmed_at=r.confirmed_at,
            enabled=r.enabled,
            in_use=r.id in used,
            results=results.get(r.id, []),
        )
        for r in rows
    ]


async def _name_taken(session: AsyncSession, name: str, *, besides: uuid.UUID | None) -> bool:
    stmt = select(AiProvider.id).where(AiProvider.name == name)
    if besides is not None:
        stmt = stmt.where(AiProvider.id != besides)
    return (await session.scalar(stmt)) is not None


def _name_conflict() -> JSONResponse:
    return error(409, "provider_name_taken", "Another provider already has this name.")


def _needs_confirmation() -> JSONResponse:
    return error(
        422,
        "confirmation_required",
        "Confirm the provider (tick the confirmation) before switching it on.",
    )


def _key_required() -> JSONResponse:
    return error(
        422,
        KEY_REQUIRED_FOR_NEW_ADDRESS,
        "A new address needs a new key (or the key removed) and the confirmation ticked again.",
    )


def _in_use_error() -> JSONResponse:
    return error(409, "provider_in_use", "Routing or a company still uses this provider.")


def _not_found() -> JSONResponse:
    return error(404, "provider_not_found", "No such provider.")


@router.get("")
async def list_providers(user: Owner) -> list[ProviderView]:
    async with open_session() as session, session.begin():
        rows = list(
            (
                await session.scalars(
                    select(AiProvider).order_by(AiProvider.created_at, AiProvider.name)
                )
            ).all()
        )
        return await _views(session, rows)


@router.post("", status_code=201, response_model=ProviderView)
async def create_provider(body: ProviderIn, user: Owner) -> ProviderView | JSONResponse:
    base_url, failure = _clean_address(body.kind, body.base_url)
    if failure is not None:
        return failure
    key = body.api_key.get_secret_value().strip() if body.api_key else ""
    if key and not _key_valid(body.kind, key):
        return _bad_key()
    if body.enabled and not body.confirmed:
        return _needs_confirmation()
    if body.enabled and (refused := routing_not_active()) is not None:
        return refused

    actor = user.email or user.user_id
    now = datetime.now(UTC)
    try:
        async with open_session() as session, session.begin():
            if await _name_taken(session, body.name, besides=None):
                raise Refusal(_name_conflict())
            row = AiProvider(
                name=body.name,
                kind=body.kind,
                base_url=base_url,
                model=body.model,
                api_key_encrypted=encrypt(key) if key else None,
                api_key_last4=_last4(key) if key else None,
                price_in_usd=body.price_in_usd,
                price_out_usd=body.price_out_usd,
                context_tokens=body.context_tokens,
                confirmed_by=actor if body.confirmed else None,
                confirmed_at=now if body.confirmed else None,
                enabled=body.enabled,
                created_at=now,
                updated_at=now,
                updated_by=actor,
            )
            session.add(row)
            await session.flush()
            fields = ["context_tokens", "kind", "model", "name", "price_in_usd", "price_out_usd"]
            fields += [f for f, on in (("api_key", key), ("base_url", base_url)) if on]
            fields += [
                f for f, on in (("confirmed", body.confirmed), ("enabled", body.enabled)) if on
            ]
            await record_platform_event(
                session,
                actor,
                "ai_provider.created",
                f"ai_provider:{row.id}",
                {"fields": sorted(fields)},
            )
            return (await _views(session, [row]))[0]
    except Refusal as refusal:
        return refusal.response
    except IntegrityError as exc:  # a concurrent create took the name after the check
        if is_name_conflict(exc):
            return _name_conflict()
        raise


@router.post("/test", response_model=AiTestResult)
async def test_provider(body: ProviderTestIn, user: Owner) -> AiTestResult | JSONResponse:
    """One tiny call to a provider, saved (``id``) or a draft with a typed key. The key of a
    draft is used for this call only. A saved provider is tested exactly as saved: no other
    field may come with ``id``, so a stored key is never sent to an address typed here."""
    if body.id is not None:
        if any(v is not None for v in (body.kind, body.base_url, body.model, body.api_key)):
            return error(422, "invalid_request", "Send either an id or a draft, not both.")
        async with open_session() as session, session.begin():
            row = await session.get(AiProvider, body.id)
            if row is None:
                return _not_found()
            kind, base_url, model = row.kind, row.base_url, row.model
            stored = row.api_key_encrypted
        api_key = decrypt(stored) if stored is not None else None
        if api_key is not None and not _key_valid(kind, api_key):
            # Stored before the format check, or edited in the database: say so, not 500.
            return AiTestResult(ok=False, code=INVALID_API_KEY)
    else:
        if body.kind is None or body.model is None:
            return error(422, "invalid_request", "A draft needs a kind and a model.")
        kind, model = body.kind, body.model
        base_url, failure = _clean_address(kind, body.base_url)
        if failure is not None:
            return failure
        api_key = (body.api_key.get_secret_value().strip() if body.api_key else None) or None
        if api_key is not None and not _key_valid(kind, api_key):
            return _bad_key()

    if kind == "claude":
        if api_key is None:
            return AiTestResult(ok=False, code="no_ai_key")
        backend = ClaudeBackend(api_key=api_key, model=model)
        try:
            code = await backend.ping()
        finally:
            await backend.aclose()
        return AiTestResult(ok=code is None, code=code)
    # openai_compatible. The address was checked when stored or typed; it is checked again here,
    # just before the key is sent to it, in case a stored one was changed in the database.
    if base_url is None or check_address(base_url) is not None:
        return AiTestResult(ok=False, code=INVALID_ADDRESS)
    provider = OpenAICompatibleBackend(
        base_url=base_url.rstrip("/"),
        api_key=api_key,
        model=model,
        context_tokens=_PING_CONTEXT_TOKENS,
    )
    try:
        code = await provider.ping()
    finally:
        await provider.aclose()
    return AiTestResult(ok=code is None, code=code)


@router.put("/{provider_id}", response_model=ProviderView)
async def change_provider(
    provider_id: uuid.UUID, body: ProviderChange, user: Owner
) -> ProviderView | JSONResponse:
    raw = body.api_key.get_secret_value() if body.api_key else ""
    key = CLEAR_KEY if raw == CLEAR_KEY else raw.strip()
    actor = user.email or user.user_id
    try:
        # Every refusal is a ``Refusal``: the transaction rolls back, nothing is applied.
        async with open_session() as session, session.begin():
            row = await session.get(AiProvider, provider_id, with_for_update=True)
            if row is None:
                raise Refusal(_not_found())
            if body.kind is not None and body.kind != row.kind:
                raise Refusal(
                    error(422, "kind_locked", "The kind of a provider cannot be changed.")
                )
            if key and key != CLEAR_KEY and not _key_valid(row.kind, key):
                raise Refusal(_bad_key())

            changed: list[str] = []
            moved = False
            if "base_url" in body.model_fields_set:
                base_url, failure = _clean_address(row.kind, body.base_url)
                if failure is not None:
                    raise Refusal(failure)
                if base_url != row.base_url:
                    # The stored key was given for the old address: it is never sent to a new
                    # one unless the owner gives a new key (or removes it) and confirms again.
                    if row.api_key_encrypted is not None and not (key and body.confirmed):
                        raise Refusal(_key_required())
                    row.base_url = base_url
                    changed.append("base_url")
                    moved = True
            if body.name is not None and body.name != row.name:
                if await _name_taken(session, body.name, besides=row.id):
                    raise Refusal(_name_conflict())
                row.name = body.name
                changed.append("name")

            if body.model is not None and body.model != row.model:
                row.model = body.model  # old results stay, and show as not current
                changed.append("model")
            for field in ("price_in_usd", "price_out_usd", "context_tokens"):
                value = getattr(body, field)
                if value is not None and value != getattr(row, field):
                    setattr(row, field, value)
                    changed.append(field)

            if key == CLEAR_KEY:
                if row.api_key_encrypted is not None:
                    row.api_key_encrypted = None
                    row.api_key_last4 = None
                    changed.append("api_key")
            elif key:
                row.api_key_encrypted = encrypt(key)
                row.api_key_last4 = _last4(key)
                changed.append("api_key")

            confirmed = row.confirmed_at is not None
            if moved and body.confirmed is True and confirmed:
                # confirmed again for the new address: by whom and when
                row.confirmed_by, row.confirmed_at = actor, datetime.now(UTC)
                changed.append("confirmed")
            elif body.confirmed is True and not confirmed:
                row.confirmed_by, row.confirmed_at = actor, datetime.now(UTC)
                changed.append("confirmed")
            elif body.confirmed is False and confirmed:
                if body.enabled is not False and row.enabled:
                    raise Refusal(_needs_confirmation())  # not while the provider is on
                row.confirmed_by, row.confirmed_at = None, None
                changed.append("confirmed")

            if body.enabled is not None and body.enabled != row.enabled:
                if body.enabled and row.confirmed_at is None:
                    raise Refusal(_needs_confirmation())
                if body.enabled and (refused := routing_not_active()) is not None:
                    raise Refusal(refused)
                if not body.enabled and not body.force and row.id in await ids_in_use(session):
                    raise Refusal(_in_use_error())
                row.enabled = body.enabled
                changed.append("enabled")

            if changed:
                row.updated_by = actor
                row.updated_at = datetime.now(UTC)
                await record_platform_event(
                    session,
                    actor,
                    "ai_provider.changed",
                    f"ai_provider:{row.id}",
                    {"fields": sorted(changed)},  # names only: never a value, never the key
                )
            return (await _views(session, [row]))[0]
    except Refusal as refusal:
        return refusal.response
    except IntegrityError as exc:
        if is_name_conflict(exc):
            return _name_conflict()
        raise


@router.delete("/{provider_id}", status_code=204, response_model=None)
async def delete_provider(provider_id: uuid.UUID, user: Owner) -> Response:
    actor = user.email or user.user_id
    try:
        async with open_session() as session, session.begin():
            row = await session.get(AiProvider, provider_id, with_for_update=True)
            if row is None:
                raise Refusal(_not_found())
            if row.id in await ids_in_use(session):
                raise Refusal(_in_use_error())
            await session.delete(row)
            await record_platform_event(
                session, actor, "ai_provider.deleted", f"ai_provider:{provider_id}", {"fields": []}
            )
    except Refusal as refusal:
        return refusal.response
    return Response(status_code=204)
