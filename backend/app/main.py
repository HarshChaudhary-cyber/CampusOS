import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_v1_router
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging, correlation_id_ctx
from app.database.session import create_database_manager
from app.modules.auth.rate_limit import InMemorySlidingWindowRateLimiter

logger = logging.getLogger("campusos.app")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage database pool initialization and graceful shutdown."""
    settings: Settings = app.state.settings
    db_manager = create_database_manager(settings)
    app.state.db_manager = db_manager
    logger.info(
        "CampusOS API foundation started (env=%s, db_configured=%s)",
        settings.APP_ENV,
        db_manager.is_configured,
    )
    try:
        yield
    finally:
        await db_manager.dispose()
        logger.info("CampusOS API foundation shut down cleanly.")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the CampusOS FastAPI application."""
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.LOG_LEVEL)

    app = FastAPI(
        title=resolved_settings.APP_NAME,
        version=resolved_settings.APP_VERSION,
        description=(
            "CampusOS Modular Monolith REST API Foundation. "
            "Health, readiness, configuration, and tenancy/auth boundaries only in CAMPUSOS-004."
        ),
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/v1/docs",
        redoc_url="/api/v1/redoc",
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.auth_rate_limiter = InMemorySlidingWindowRateLimiter()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "X-Correlation-ID",
            "X-CSRF-Token",
        ],
    )

    @app.middleware("http")
    async def correlation_id_middleware(request: Request, call_next) -> Response:  # type: ignore[no-untyped-def]
        req_id = request.headers.get("X-Correlation-ID") or f"req_{uuid.uuid4().hex[:12]}"
        token = correlation_id_ctx.set(req_id)
        try:
            response: Response = await call_next(request)
            response.headers["X-Correlation-ID"] = req_id
            return response
        finally:
            correlation_id_ctx.reset(token)

    register_exception_handlers(app)
    app.include_router(api_v1_router)
    return app


app = create_app()
