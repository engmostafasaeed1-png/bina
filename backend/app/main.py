from fastapi import FastAPI


def create_app() -> FastAPI:
    app = FastAPI(title="Bina")

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
