from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.config import Settings
from app.database.session import DatabaseManager

router = APIRouter(tags=["System Health"])


class HealthResponse(BaseModel):
    status: str
    service: str
    version: str
    environment: str


class DependencyCheck(BaseModel):
    status: str
    detail: str


class ReadinessResponse(BaseModel):
    status: str
    checks: dict[str, DependencyCheck]


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Liveness health check",
)
async def get_health(request: Request) -> HealthResponse:
    """Confirm the CampusOS API process is running."""
    settings: Settings = request.app.state.settings
    return HealthResponse(
        status="ok",
        service=settings.APP_NAME,
        version=settings.APP_VERSION,
        environment=settings.APP_ENV,
    )


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    summary="Dependency readiness check",
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadinessResponse},
    },
)
async def get_readiness(request: Request) -> JSONResponse:
    """
    Verify configured dependencies without exposing credentials or internal host details.
    Returns 503 if a configured dependency is unavailable or if database is not yet configured.
    """
    db_manager: DatabaseManager = request.app.state.db_manager
    db_result = await db_manager.check_readiness()

    overall_ready = db_result.status == "ready"
    payload = ReadinessResponse(
        status="ready" if overall_ready else "not_ready",
        checks={
            "database": DependencyCheck(
                status=db_result.status,
                detail=db_result.detail,
            )
        },
    )
    http_status = status.HTTP_200_OK if overall_ready else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(status_code=http_status, content=payload.model_dump())
