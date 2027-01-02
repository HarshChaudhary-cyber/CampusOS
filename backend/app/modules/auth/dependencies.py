from dataclasses import dataclass

from fastapi import Depends, Header, Request, Response, status

from app.core.config import Settings
from app.core.errors import CampusOSError
from app.core.security import UserIdentity
from app.database.session import DatabaseManager
from app.modules.auth.models import User, UserSession
from app.modules.auth.rate_limit import InMemorySlidingWindowRateLimiter
from app.modules.auth.service import AuthService

_DEFAULT_RATE_LIMITER = InMemorySlidingWindowRateLimiter()


def get_auth_rate_limiter(request: Request) -> InMemorySlidingWindowRateLimiter:
    limiter = getattr(request.app.state, "auth_rate_limiter", None)
    if limiter is None:
        return _DEFAULT_RATE_LIMITER
    return limiter


def get_db_manager_required(request: Request) -> DatabaseManager:
    db_manager: DatabaseManager = request.app.state.db_manager
    if not db_manager.is_configured:
        raise CampusOSError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="DATABASE_UNAVAILABLE",
            title="Database Not Configured",
            detail="Authentication requires a configured PostgreSQL database.",
        )
    return db_manager


def set_auth_cookies(
    response: Response,
    *,
    settings: Settings,
    raw_session_token: str,
    raw_csrf_token: str,
) -> None:
    response.set_cookie(
        key=settings.SESSION_COOKIE_NAME,
        value=raw_session_token,
        max_age=settings.SESSION_TTL_SECONDS,
        httponly=True,
        secure=settings.SESSION_COOKIE_SECURE,
        samesite=settings.SESSION_COOKIE_SAMESITE,
        path="/",
    )
    response.set_cookie(
        key=settings.CSRF_COOKIE_NAME,
        value=raw_csrf_token,
        max_age=settings.SESSION_TTL_SECONDS,
        httponly=False,  # Readable by JS strictly to echo in X-CSRF-Token header
        secure=settings.SESSION_COOKIE_SECURE,
        samesite=settings.SESSION_COOKIE_SAMESITE,
        path="/",
    )


def clear_auth_cookies(response: Response, *, settings: Settings) -> None:
    response.delete_cookie(
        key=settings.SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        secure=settings.SESSION_COOKIE_SECURE,
        samesite=settings.SESSION_COOKIE_SAMESITE,
    )
    response.delete_cookie(
        key=settings.CSRF_COOKIE_NAME,
        path="/",
        httponly=False,
        secure=settings.SESSION_COOKIE_SECURE,
        samesite=settings.SESSION_COOKIE_SAMESITE,
    )


@dataclass(frozen=True, slots=True)
class AuthenticatedSessionContext:
    identity: UserIdentity
    user: User
    session: UserSession
    tenant_slug: str | None = None
    tenant_name: str | None = None


async def require_authenticated_session(
    request: Request,
) -> AuthenticatedSessionContext:
    settings: Settings = request.app.state.settings
    raw_token = request.cookies.get(settings.SESSION_COOKIE_NAME)
    if not raw_token:
        raise CampusOSError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="AUTHENTICATION_REQUIRED",
            title="Authentication Required",
            detail="A valid authenticated session is required.",
            error_type="https://campusos.in/errors/authentication-required",
        )
    db_manager = get_db_manager_required(request)

    async with db_manager.unscoped_session() as db_session:
        service = AuthService(db_session, settings)
        (
            identity,
            user,
            user_session,
            tenant_slug,
            tenant_name,
        ) = await service.authenticate_session_token(raw_token)
        return AuthenticatedSessionContext(
            identity=identity,
            user=user,
            session=user_session,
            tenant_slug=tenant_slug,
            tenant_name=tenant_name,
        )


async def require_csrf_protected_session(
    request: Request,
    auth_ctx: AuthenticatedSessionContext = Depends(require_authenticated_session),  # noqa: B008
    x_csrf_token: str | None = Header(default=None, alias="X-CSRF-Token"),
) -> AuthenticatedSessionContext:
    settings: Settings = request.app.state.settings
    csrf_cookie = request.cookies.get(settings.CSRF_COOKIE_NAME)
    async with get_db_manager_required(request).unscoped_session() as db_session:
        service = AuthService(db_session, settings)
        service.verify_csrf_tokens(
            db_session=auth_ctx.session,
            csrf_cookie=csrf_cookie,
            csrf_header=x_csrf_token,
        )
    return auth_ctx
