from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.documents.router import router as documents_router
from app.documents.storage import ObjectStore


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    store = ObjectStore.from_settings()
    await store.ensure_bucket()
    app.state.object_store = store
    try:
        yield
    finally:
        await store.aclose()


def create_app() -> FastAPI:
    app = FastAPI(title="Bina", lifespan=lifespan)
    app.include_router(documents_router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
