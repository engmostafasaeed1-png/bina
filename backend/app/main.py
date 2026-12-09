from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from app.ai.gateway import make_backends
from app.config import get_settings
from app.db import check_runtime_role, get_engine
from app.directory import KeycloakDirectory
from app.directory import router as directory_router
from app.documents.router import router as documents_router
from app.documents.storage import ObjectStore
from app.escalation.api import router as escalation_router
from app.escalation.errors import EscalationError, escalation_error_handler
from app.escrow.api import router as escrow_router
from app.escrow.errors import EscrowError, escrow_error_handler
from app.health import router as health_router
from app.licensing.enforce import LicenceDenied, licence_denied_handler
from app.licensing.keys import require_release_keys
from app.licensing.router import me_router as me_router
from app.licensing.router import router as licence_router
from app.logs import RequestIdMiddleware, configure_logging, log_format
from app.notices.claims_api import router as claims_router
from app.notices.router import router as notices_router
from app.overview.api import router as overview_router
from app.overview.status.api import router as status_summary_router
from app.platform.ai_providers_api import router as platform_ai_providers_router
from app.platform.ai_routing_api import router as platform_ai_routing_router
from app.platform.ai_settings_api import router as platform_ai_router
from app.platform.ai_settings_api import secrets_error_handler
from app.platform.ai_tools_check_api import router as platform_ai_tools_check_router
from app.platform.ai_usage_api import router as platform_ai_usage_router
from app.platform.companies_api import router as platform_companies_router
from app.platform.import_check_api import router as platform_import_check_router
from app.platform.import_check_api import upload_router as platform_import_upload_router
from app.platform.secrets import SecretsKeyMissing, SecretUnreadable
from app.pmo.api import pmo_error_handler
from app.pmo.api import router as pmo_router
from app.pmo.api import upload_guarded_router as pmo_upload_router
from app.pmo.reasons import MESSAGES, PmoError
from app.pmo_agent.api import PmoAgentError, pmo_agent_error_handler
from app.pmo_agent.api import router as pmo_agent_router
from app.projects.router import router as projects_router
from app.qa.router import router as qa_router
from app.roles import ForbiddenError, forbidden_handler
from app.tenants.router import router as settings_router
from app.tenders.agent_api import router as tender_agent_router
from app.tenders.api import TenderError, tender_error_handler
from app.tenders.api import router as tenders_router
from app.tenders.market import router as market_signals_router
from app.tenders.submission import install_log_redaction, warn_if_unconfigured
from app.tenders.submission import public_router as submission_public_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    require_release_keys()  # a release build without a production key could take no licence
    settings = get_settings()  # fails here on missing or inconsistent settings
    await check_runtime_role(get_engine())  # tenant isolation depends on RLS applying
    warn_if_unconfigured()  # the public submission route's rate limits
    store = ObjectStore.from_settings()
    await store.ensure_bucket()
    app.state.object_store = store
    backends = make_backends(settings)  # built once: it owns the HTTP clients
    app.state.backends = backends
    directory = KeycloakDirectory.from_settings(settings)
    app.state.directory = directory
    try:
        yield
    finally:
        await directory.aclose()
        await backends.aclose()
        await store.aclose()


async def validation_handler(request: Request, exc: Exception) -> Response:
    """PMO routes answer an unreadable request as ``{"detail", "code"}``, like their other 4xx."""
    assert isinstance(exc, RequestValidationError)
    path = request.url.path
    if path.startswith("/platform/") or "/escrow" in path or "/escalation" in path:
        # Never echo the input: a platform request body can carry the AI key, an escrow one an
        # account number, an escalation one a pasted contract clause.
        errors = [{"type": e["type"], "loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors, "code": "invalid_request"})
    if "/pmo/" in request.url.path or request.url.path.endswith("/pmo"):
        names = sorted({str(e["loc"][1]) for e in exc.errors() if len(e["loc"]) > 1})
        detail = MESSAGES["invalid_option"] + (f" ({', '.join(names)})" if names else "")
        return JSONResponse(status_code=422, content={"detail": detail, "code": "invalid_option"})
    return await request_validation_exception_handler(request, exc)


NUL_MESSAGE = "Value must not contain a null character"


class RefuseNullInQuery:
    """A NUL in the query string is refused with 422 before any route runs.

    Postgres refuses a NUL in text, so a filter carrying one would otherwise fail as a 500.
    The answer takes the same shape as any other unreadable request on that path. A plain ASGI
    wrapper, so every other request and its (possibly streamed) response pass through untouched.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and b"%00" in scope.get("query_string", b""):
            request = Request(scope)
            bad = sorted(
                {k for k, v in request.query_params.multi_items() if "\x00" in k or "\x00" in v}
            )
            if bad:
                errors = [
                    {
                        "type": "value_error",
                        "loc": ("query", k.replace("\x00", "")),
                        "msg": NUL_MESSAGE,
                    }
                    for k in bad
                ]
                response = await validation_handler(request, RequestValidationError(errors))
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app() -> FastAPI:
    app = FastAPI(title="Project 3D AI", lifespan=lifespan)
    if log_format() == "json":  # BINA_LOG_FORMAT=json; development keeps uvicorn's text logs
        configure_logging("json")
    install_log_redaction()  # no submission token in the access log (whatever the format)
    app.add_middleware(RefuseNullInQuery)
    app.add_middleware(RequestIdMiddleware)  # outermost: every answer carries X-Request-ID
    app.add_exception_handler(EscalationError, escalation_error_handler)
    app.add_exception_handler(EscrowError, escrow_error_handler)
    app.add_exception_handler(ForbiddenError, forbidden_handler)
    app.add_exception_handler(LicenceDenied, licence_denied_handler)
    app.add_exception_handler(PmoError, pmo_error_handler)
    app.add_exception_handler(PmoAgentError, pmo_agent_error_handler)
    app.add_exception_handler(RequestValidationError, validation_handler)
    app.add_exception_handler(SecretsKeyMissing, secrets_error_handler)
    app.add_exception_handler(SecretUnreadable, secrets_error_handler)
    app.add_exception_handler(TenderError, tender_error_handler)
    app.include_router(directory_router)
    app.include_router(documents_router)
    app.include_router(licence_router)
    app.include_router(me_router)
    app.include_router(notices_router)
    app.include_router(claims_router)
    app.include_router(escrow_router)
    app.include_router(escalation_router)
    app.include_router(overview_router)
    app.include_router(status_summary_router)
    app.include_router(platform_ai_router)
    app.include_router(platform_ai_providers_router)
    app.include_router(platform_ai_tools_check_router)
    app.include_router(platform_ai_routing_router)
    app.include_router(platform_ai_usage_router)
    app.include_router(platform_companies_router)
    app.include_router(platform_import_check_router)
    app.include_router(platform_import_upload_router)
    app.include_router(pmo_router)
    app.include_router(pmo_upload_router)
    app.include_router(projects_router)
    app.include_router(qa_router)
    app.include_router(settings_router)
    app.include_router(tenders_router)
    app.include_router(tender_agent_router)  # under module_guard("tender_analysis")
    app.include_router(market_signals_router)  # under module_guard("tender_analysis")
    app.include_router(pmo_agent_router)  # under module_guard("pmo")
    # The one public route (no sign-in, no licence guard): a bidder's sealed submission link.
    app.include_router(submission_public_router)
    # Liveness and readiness for the load balancer: no sign-in, no licence guard.
    app.include_router(health_router)

    return app
