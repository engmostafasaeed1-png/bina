from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.ai.gateway import get_backend
from app.config import get_settings
from app.db import check_runtime_role, get_engine
from app.documents.router import router as documents_router
from app.documents.storage import ObjectStore
from app.notices.router import router as notices_router
from app.projects.router import router as projects_router
from app.qa.router import router as qa_router
from app.roles import ForbiddenError, forbidden_handler


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()  # fails here on missing or inconsistent settings
    await check_runtime_role(get_engine())  # tenant isolation depends on RLS applying
    store = ObjectStore.from_settings()
    await store.ensure_bucket()
    app.state.object_store = store
    backend = get_backend(settings)  # built once: it owns an HTTP client
    app.state.model_backend = backend
    try:
        yield
    finally:
        close = getattr(backend, "aclose", None)  # optional: not every backend holds a client
        if close is not None:
            await close()
        await store.aclose()


def create_app() -> FastAPI:
    app = FastAPI(title="Bina", lifespan=lifespan)
    app.add_exception_handler(ForbiddenError, forbidden_handler)
    app.include_router(documents_router)
    app.include_router(notices_router)
    app.include_router(projects_router)
    app.include_router(qa_router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
