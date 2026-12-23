from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.logging import correlation_id_ctx


class ProblemDetail(BaseModel):
    """RFC 9457 Problem Details response model."""

    type: str
    title: str
    status: int
    detail: str
    code: str
    correlation_id: str
    errors: list[dict[str, Any]] | None = None


class CampusOSError(Exception):
    """Base domain/application exception producing structured Problem Details."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        title: str,
        detail: str,
        error_type: str = "https://campusos.in/errors/application-error",
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.title = title
        self.detail = detail
        self.error_type = error_type
        super().__init__(detail)


def register_exception_handlers(app: FastAPI) -> None:
    """Attach global RFC 9457 exception handlers without leaking internal secrets."""

    @app.exception_handler(CampusOSError)
    async def handle_campusos_error(_: Request, exc: CampusOSError) -> JSONResponse:
        body = ProblemDetail(
            type=exc.error_type,
            title=exc.title,
            status=exc.status_code,
            detail=exc.detail,
            code=exc.code,
            correlation_id=correlation_id_ctx.get(),
        )
        return JSONResponse(status_code=exc.status_code, content=body.model_dump(exclude_none=True))

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        safe_errors = [
            {
                "field": ".".join(str(part) for part in err.get("loc", [])),
                "message": err.get("msg", "Invalid value"),
                "type": err.get("type", "validation_error"),
            }
            for err in exc.errors()
        ]
        body = ProblemDetail(
            type="https://campusos.in/errors/validation-error",
            title="Request Validation Failed",
            status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="One or more request parameters failed validation.",
            code="VALIDATION_ERROR",
            correlation_id=correlation_id_ctx.get(),
            errors=safe_errors,
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=body.model_dump(exclude_none=True),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_: Request, __: Exception) -> JSONResponse:
        body = ProblemDetail(
            type="https://campusos.in/errors/internal-error",
            title="Internal Server Error",
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An unexpected server error occurred. Reference correlation_id for support.",
            code="INTERNAL_SERVER_ERROR",
            correlation_id=correlation_id_ctx.get(),
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=body.model_dump(exclude_none=True),
        )
