"""FastAPI application entrypoint."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.diagnostic import router as diagnostic_router
from app.api.routes.workspaces import router as workspaces_router
from app.core.config import Settings, get_settings


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Construct the FastAPI app using environment-driven Settings."""
    settings = settings_override or get_settings()
    application = FastAPI(
        title="Adaptive Concept-Graph Engine API",
        version="0.1.0",
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.include_router(workspaces_router)
    application.include_router(diagnostic_router)

    @application.get("/health", tags=["system"])
    async def health_check() -> dict[str, str]:
        return {"status": "ok"}

    return application


app = create_app()


def run() -> None:
    """Start the Uvicorn ASGI server using host/port from Pydantic Settings."""
    import uvicorn

    settings = get_settings()
    uvicorn.run("app.main:app", host=settings.api_host, port=settings.api_port)


if __name__ == "__main__":
    run()
