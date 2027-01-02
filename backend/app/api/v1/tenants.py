from fastapi import APIRouter, Depends, Header, Request, status
from pydantic import BaseModel

from app.core.config import Settings
from app.core.errors import CampusOSError
from app.core.security import UserIdentity, require_authenticated_identity
from app.core.tenancy import TenantContext, validate_tenant_header_against_session
from app.database.session import DatabaseManager
from app.modules.access.dependencies import record_authz_denial
from app.modules.access.evaluator import ResourceTarget, evaluate_institutional_authorization
from app.modules.auth.dependencies import (
    AuthenticatedSessionContext,
    require_csrf_protected_session,
)
from app.modules.auth.service import AuthService
from app.modules.tenants.contracts import TenantSettingItem, TenantSettingUpsert
from app.modules.tenants.service import TenantSettingsService

router = APIRouter(prefix="/tenants", tags=["Tenant Settings (Scoped)"])

_DEP_CSRF_SESSION = Depends(require_csrf_protected_session)


class TenantSettingsListResponse(BaseModel):
    tenant_id: str
    items: list[TenantSettingItem]


async def get_current_identity(request: Request) -> UserIdentity | None:
    """
    Resolve authenticated global UserIdentity from the HttpOnly session cookie when
    a database is configured. Signing in globally yields `tenant_id=None`, which
    still fails closed on tenant-scoped endpoints until university membership exists.
    """
    settings: Settings = request.app.state.settings
    db_manager: DatabaseManager = request.app.state.db_manager
    raw_token = request.cookies.get(settings.SESSION_COOKIE_NAME)
    if not raw_token or not db_manager.is_configured:
        return None
    async with db_manager.unscoped_session() as db_session:
        service = AuthService(db_session, settings)
        identity, _, _, _, _ = await service.authenticate_session_token(raw_token, touch=False)
        return identity


async def require_verified_tenant_context(
    identity: UserIdentity | None = Depends(get_current_identity),  # noqa: B008
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-ID"),
) -> TenantContext:
    """
    Enforce fail-closed identity + tenant resolution lifecycle:
    1. Require verified UserIdentity (no fake login).
    2. Never trust X-Tenant-ID alone; reject mismatches.
    """
    verified = require_authenticated_identity(identity)
    return validate_tenant_header_against_session(
        session_tenant_id=verified.tenant_id,
        untrusted_header_tenant_id=x_tenant_id,
    )


def _get_db_manager(request: Request) -> DatabaseManager:
    db_manager: DatabaseManager = request.app.state.db_manager
    if not db_manager.is_configured:
        raise CampusOSError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="DATABASE_UNAVAILABLE",
            title="Database Not Configured",
            detail="Database connection is not configured for tenant operations.",
        )
    return db_manager


@router.get(
    "/current/settings",
    response_model=TenantSettingsListResponse,
    summary="List settings for the authenticated tenant",
)
async def list_current_tenant_settings(
    request: Request,
    identity: UserIdentity | None = Depends(get_current_identity),  # noqa: B008
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-ID"),
) -> TenantSettingsListResponse:
    verified = require_authenticated_identity(identity)
    tenant_ctx = validate_tenant_header_against_session(
        session_tenant_id=verified.tenant_id,
        untrusted_header_tenant_id=x_tenant_id,
    )
    db_manager = _get_db_manager(request)
    decision = evaluate_institutional_authorization(
        identity=verified,
        permission="institution.view",
        target=ResourceTarget(tenant_id=tenant_ctx.tenant_id),
    )
    if not decision.allowed:
        await record_authz_denial(
            db_manager,
            actor_user_id=verified.user_id,
            tenant_id=tenant_ctx.tenant_id,
            membership_id=verified.membership_id,
            action="authz.denied",
            resource_type="permission",
            resource_id="institution.view",
            reason=decision.reason,
        )
        raise CampusOSError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="AUTHORIZATION_DENIED",
            title="Access Denied",
            detail=decision.reason,
        )
    async with db_manager.tenant_session(tenant_ctx) as session:
        service = TenantSettingsService(session, tenant_ctx)
        items = await service.list_settings()
    return TenantSettingsListResponse(tenant_id=str(tenant_ctx.tenant_id), items=items)


@router.put(
    "/current/settings/{setting_key}",
    response_model=TenantSettingItem,
    summary="Create or update a setting for the authenticated tenant",
)
async def upsert_current_tenant_setting(
    setting_key: str,
    payload: TenantSettingUpsert,
    request: Request,
    auth_ctx: AuthenticatedSessionContext = _DEP_CSRF_SESSION,
    x_tenant_id: str | None = Header(default=None, alias="X-Tenant-ID"),
) -> TenantSettingItem:
    verified = auth_ctx.identity
    tenant_ctx = validate_tenant_header_against_session(
        session_tenant_id=verified.tenant_id,
        untrusted_header_tenant_id=x_tenant_id,
    )
    db_manager = _get_db_manager(request)
    decision = evaluate_institutional_authorization(
        identity=verified,
        permission="institution.manage",
        target=ResourceTarget(tenant_id=tenant_ctx.tenant_id),
    )
    if not decision.allowed:
        await record_authz_denial(
            db_manager,
            actor_user_id=verified.user_id,
            tenant_id=tenant_ctx.tenant_id,
            membership_id=verified.membership_id,
            action="authz.denied",
            resource_type="permission",
            resource_id="institution.manage",
            reason=decision.reason,
        )
        raise CampusOSError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="AUTHORIZATION_DENIED",
            title="Access Denied",
            detail=decision.reason,
        )
    async with db_manager.tenant_session(tenant_ctx) as session:
        service = TenantSettingsService(session, tenant_ctx)
        return await service.upsert_setting(setting_key, payload)
