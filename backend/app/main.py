from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.ai.gateway import get_backend
from app.config import get_settings
from app.db import check_runtime_role, get_engine
from app.directory import KeycloakDirectory
from app.directory import router as directory_router
from app.documents.router import router as documents_router
from app.documents.storage import ObjectStore
from app.licensing.enforce import LicenceDenied, licence_denied_handler
from app.licensing.keys import require_release_keys
from app.licensing.router import me_router as me_router
from app.licensing.router import router as licence_router
from app.notices.router import router as notices_router
from app.pmo.api import pmo_error_handler
from app.pmo.api import router as pmo_router
from app.pmo.reasons import PmoError
from app.projects.router import router as projects_router
from app.qa.router import router as qa_router
from app.roles import ForbiddenError, forbidden_handler
from app.tenants.router import router as settings_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    require_release_keys()  # a release build without a production key could take no licence
    settings = get_settings()  # fails here on missing or inconsistent settings
    await check_runtime_role(get_engine())  # tenant isolation depends on RLS applying
    store = ObjectStore.from_settings()
    await store.ensure_bucket()
    app.state.object_store = store
    backend = get_backend(settings)  # built once: it owns an HTTP client
    app.state.model_backend = backend
    directory = KeycloakDirectory.from_settings(settings)
    app.state.directory = directory
    try:
        yield
    finally:
        await directory.aclose()
        close = getattr(backend, "aclose", None)  # optional: not every backend holds a client
        if close is not None:
            await close()
        await store.aclose()


def create_app() -> FastAPI:
    app = FastAPI(title="Bina", lifespan=lifespan)
    app.add_exception_handler(ForbiddenError, forbidden_handler)
    app.add_exception_handler(LicenceDenied, licence_denied_handler)
    app.add_exception_handler(PmoError, pmo_error_handler)
    app.include_router(directory_router)
    app.include_router(documents_router)
    app.include_router(licence_router)
    app.include_router(me_router)
    app.include_router(notices_router)
    app.include_router(pmo_router)
    app.include_router(projects_router)
    app.include_router(qa_router)
    app.include_router(settings_router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
