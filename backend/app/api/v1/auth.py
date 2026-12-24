from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status

from app.core.config import Settings
from app.modules.auth.dependencies import (
    AuthenticatedSessionContext,
    clear_auth_cookies,
    get_auth_rate_limiter,
    get_db_manager_required,
    require_authenticated_session,
    require_csrf_protected_session,
    set_auth_cookies,
)
from app.modules.auth.schemas import (
    AuthPolicyResponse,
    AuthSessionsListResponse,
    AuthStatusMessage,
    AuthUserResponse,
    ChangePasswordRequest,
    LoginRequest,
    OidcProviderDescriptor,
    RegisterRequest,
)
from app.modules.auth.service import AuthService

router = APIRouter(prefix="/auth", tags=["Authentication & Identity"])


def _client_ip(request: Request) -> str | None:
    if request.client:
        return request.client.host
    return None


@router.get(
    "/policy",
    response_model=AuthPolicyResponse,
    summary="Authentication capabilities and OIDC configuration status",
)
async def get_auth_policy(request: Request) -> AuthPolicyResponse:
    settings: Settings = request.app.state.settings
    oidc_configured = bool(settings.OIDC_ISSUER_URL and settings.OIDC_CLIENT_ID)
    providers = (
        [
            OidcProviderDescriptor(
                id="institutional_oidc",
                name="Institutional OIDC SSO",
                status="configured_pending_callback_milestone",
            )
        ]
        if oidc_configured
        else []
    )
    return AuthPolicyResponse(
        allow_self_registration=settings.ALLOW_SELF_REGISTRATION,
        require_email_verification=settings.REQUIRE_EMAIL_VERIFICATION,
        oidc_configured=oidc_configured,
        oidc_providers=providers,
    )


@router.post(
    "/register",
    response_model=AuthUserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new global CampusOS user account (policy-controlled)",
)
async def register_user(
    payload: RegisterRequest,
    request: Request,
    response: Response,
) -> AuthUserResponse:
    settings: Settings = request.app.state.settings
    limiter = get_auth_rate_limiter(request)
    client_ip = _client_ip(request)
    await limiter.check_and_consume(
        f"register:{client_ip or 'unknown'}",
        max_attempts=settings.AUTH_RATE_LIMIT_MAX_ATTEMPTS,
        window_seconds=settings.AUTH_RATE_LIMIT_WINDOW_SECONDS,
    )

    db_manager = get_db_manager_required(request)
    async with db_manager.unscoped_session() as db_session:
        service = AuthService(db_session, settings)
        user_resp, raw_token, raw_csrf = await service.register_local_user(
            payload,
            ip_address=client_ip,
            user_agent=request.headers.get("User-Agent"),
        )

    set_auth_cookies(
        response,
        settings=settings,
        raw_session_token=raw_token,
        raw_csrf_token=raw_csrf,
    )
    return user_resp


@router.post(
    "/login",
    response_model=AuthUserResponse,
    summary="Sign in with normalized email and Argon2id-verified password",
)
async def login_user(
    payload: LoginRequest,
    request: Request,
    response: Response,
) -> AuthUserResponse:
    settings: Settings = request.app.state.settings
    limiter = get_auth_rate_limiter(request)
    client_ip = _client_ip(request)
    await limiter.check_and_consume(
        f"login:{client_ip or 'unknown'}",
        max_attempts=settings.AUTH_RATE_LIMIT_MAX_ATTEMPTS,
        window_seconds=settings.AUTH_RATE_LIMIT_WINDOW_SECONDS,
    )

    db_manager = get_db_manager_required(request)
    async with db_manager.unscoped_session() as db_session:
        service = AuthService(db_session, settings)
        user_resp, raw_token, raw_csrf = await service.login_with_password(
            payload,
            ip_address=client_ip,
            user_agent=request.headers.get("User-Agent"),
        )

    set_auth_cookies(
        response,
        settings=settings,
        raw_session_token=raw_token,
        raw_csrf_token=raw_csrf,
    )
    return user_resp


@router.get(
    "/me",
    response_model=AuthUserResponse,
    summary="Return the currently authenticated global user identity",
)
async def get_me(
    auth_ctx: AuthenticatedSessionContext = Depends(require_authenticated_session),  # noqa: B008
) -> AuthUserResponse:
    return AuthUserResponse(
        id=auth_ctx.user.id,
        email=auth_ctx.user.email,
        full_name=auth_ctx.user.full_name,
        status=auth_ctx.user.status,
        email_verified=auth_ctx.user.email_verified,
        active_session_id=auth_ctx.session.id,
        tenant_id=None,
        membership_status="none_assigned",
    )


@router.post(
    "/logout",
    response_model=AuthStatusMessage,
    summary="Revoke the current server-side session and clear cookies",
)
async def logout_user(
    request: Request,
    response: Response,
    auth_ctx: AuthenticatedSessionContext = Depends(require_csrf_protected_session),  # noqa: B008
) -> AuthStatusMessage:
    settings: Settings = request.app.state.settings
    db_manager = get_db_manager_required(request)
    async with db_manager.unscoped_session() as db_session:
        service = AuthService(db_session, settings)
        await service.logout_current_session(
            user_id=auth_ctx.user.id,
            session_id=auth_ctx.session.id,
            ip_address=_client_ip(request),
            user_agent=request.headers.get("User-Agent"),
        )
    clear_auth_cookies(response, settings=settings)
    return AuthStatusMessage(status="logged_out", detail="Current session revoked.")


@router.post(
    "/logout-all",
    response_model=AuthStatusMessage,
    summary="Revoke all server-side sessions for the authenticated user",
)
async def logout_all_sessions(
    request: Request,
    response: Response,
    auth_ctx: AuthenticatedSessionContext = Depends(require_csrf_protected_session),  # noqa: B008
) -> AuthStatusMessage:
    settings: Settings = request.app.state.settings
    db_manager = get_db_manager_required(request)
    async with db_manager.unscoped_session() as db_session:
        service = AuthService(db_session, settings)
        revoked_count = await service.logout_all_sessions(
            user_id=auth_ctx.user.id,
            current_session_id=auth_ctx.session.id,
            ip_address=_client_ip(request),
            user_agent=request.headers.get("User-Agent"),
        )
    clear_auth_cookies(response, settings=settings)
    return AuthStatusMessage(
        status="logged_out_all",
        detail=f"Revoked {revoked_count} active session(s).",
    )


@router.get(
    "/sessions",
    response_model=AuthSessionsListResponse,
    summary="List server-side sessions belonging to the authenticated user",
)
async def list_sessions(
    request: Request,
    auth_ctx: AuthenticatedSessionContext = Depends(require_authenticated_session),  # noqa: B008
) -> AuthSessionsListResponse:
    settings: Settings = request.app.state.settings
    db_manager = get_db_manager_required(request)
    async with db_manager.unscoped_session() as db_session:
        service = AuthService(db_session, settings)
        items = await service.list_user_sessions(
            user_id=auth_ctx.user.id,
            current_session_id=auth_ctx.session.id,
        )
    return AuthSessionsListResponse(items=items)


@router.delete(
    "/sessions/{session_id}",
    response_model=AuthStatusMessage,
    summary="Revoke a specific session owned by the authenticated user",
)
async def revoke_session(
    session_id: UUID,
    request: Request,
    response: Response,
    auth_ctx: AuthenticatedSessionContext = Depends(require_csrf_protected_session),  # noqa: B008
) -> AuthStatusMessage:
    settings: Settings = request.app.state.settings
    db_manager = get_db_manager_required(request)
    async with db_manager.unscoped_session() as db_session:
        service = AuthService(db_session, settings)
        revoked_current = await service.revoke_specific_session(
            user_id=auth_ctx.user.id,
            target_session_id=session_id,
            current_session_id=auth_ctx.session.id,
            ip_address=_client_ip(request),
            user_agent=request.headers.get("User-Agent"),
        )
    if revoked_current:
        clear_auth_cookies(response, settings=settings)
    return AuthStatusMessage(status="session_revoked", detail="Session revoked.")


@router.post(
    "/change-password",
    response_model=AuthUserResponse,
    summary="Change password, revoke prior sessions, and rotate the active session token",
)
async def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    response: Response,
    auth_ctx: AuthenticatedSessionContext = Depends(require_csrf_protected_session),  # noqa: B008
) -> AuthUserResponse:
    settings: Settings = request.app.state.settings
    db_manager = get_db_manager_required(request)
    async with db_manager.unscoped_session() as db_session:
        service = AuthService(db_session, settings)
        user_resp, raw_token, raw_csrf = await service.change_password(
            user_id=auth_ctx.user.id,
            current_session_id=auth_ctx.session.id,
            payload=payload,
            ip_address=_client_ip(request),
            user_agent=request.headers.get("User-Agent"),
        )
    set_auth_cookies(
        response,
        settings=settings,
        raw_session_token=raw_token,
        raw_csrf_token=raw_csrf,
    )
    return user_resp
