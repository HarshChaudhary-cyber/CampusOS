from fastapi import APIRouter, Depends, Header, Request, status
from pydantic import BaseModel

from app.core.errors import CampusOSError
from app.core.security import UserIdentity, require_authenticated_identity
from app.core.tenancy import TenantContext, validate_tenant_header_against_session
from app.database.session import DatabaseManager
from app.modules.tenants.contracts import TenantSettingItem, TenantSettingUpsert
from app.modules.tenants.service import TenantSettingsService

router = APIRouter(prefix="/tenants", tags=["Tenant Settings (Scoped)"])


class TenantSettingsListResponse(BaseModel):
    tenant_id: str
    items: list[TenantSettingItem]


async def get_current_identity() -> UserIdentity | None:
    """
    Authentication boundary dependency.
    Full session/OIDC resolution is not enabled yet, so default runtime returns None
    and fails closed unless overridden by a verified auth provider or test fixture.
    """
    return None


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
    tenant_ctx: TenantContext = Depends(require_verified_tenant_context),  # noqa: B008
) -> TenantSettingsListResponse:
    db_manager = _get_db_manager(request)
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
    tenant_ctx: TenantContext = Depends(require_verified_tenant_context),  # noqa: B008
) -> TenantSettingItem:
    db_manager = _get_db_manager(request)
    async with db_manager.tenant_session(tenant_ctx) as session:
        service = TenantSettingsService(session, tenant_ctx)
        return await service.upsert_setting(setting_key, payload)
