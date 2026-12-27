from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from fastapi import Depends, Header, Request, status
from sqlalchemy import text

from app.core.errors import CampusOSError
from app.core.logging import correlation_id_ctx
from app.core.security import UserIdentity
from app.core.tenancy import TenantContext, validate_tenant_header_against_session
from app.database.session import DatabaseManager
from app.modules.access.evaluator import (
    AuthorizationDecision,
    ResourceTarget,
    evaluate_institutional_authorization,
    evaluate_platform_authorization,
)
from app.modules.access.models import AuthzAuditEvent
from app.modules.auth.dependencies import (
    AuthenticatedSessionContext,
    get_db_manager_required,
    require_authenticated_session,
    require_csrf_protected_session,
)


async def record_authz_denial(
    db_manager: DatabaseManager,
    *,
    actor_user_id: UUID,
    tenant_id: UUID | None,
    membership_id: UUID | None,
    action: str,
    resource_type: str,
    resource_id: str | None,
    reason: str,
) -> None:
    """Persist denied privileged/authorization attempts in their own committed TX."""
    async with db_manager.unscoped_session() as audit_session:
        if tenant_id is not None:
            await audit_session.execute(
                text("SELECT set_config('app.current_tenant_id', :tid, true)"),
                {"tid": str(tenant_id)},
            )
        else:
            await audit_session.execute(
                text("SELECT set_config('app.platform_audit_access', 'true', true)")
            )
        audit_session.add(
            AuthzAuditEvent(
                tenant_id=tenant_id,
                actor_user_id=actor_user_id,
                target_user_id=actor_user_id,
                membership_id=membership_id,
                action=action,
                outcome="denied",
                resource_type=resource_type,
                resource_id=resource_id,
                reason=reason[:255],
                correlation_id=correlation_id_ctx.get("-"),
            )
        )


@dataclass(frozen=True, slots=True)
class AuthorizedTenantContext:
    auth_ctx: AuthenticatedSessionContext
    identity: UserIdentity
    tenant_ctx: TenantContext
    decision: AuthorizationDecision


def require_institutional_permission(
    permission: str,
    *,
    require_csrf: bool = False,
    allow_subscope: bool = False,
) -> Callable[..., Coroutine[Any, Any, AuthorizedTenantContext]]:
    """
    FastAPI dependency enforcing:
    1. Valid authenticated session (+ CSRF for mutations)
    2. Verified active institutional membership context (optional mismatched X-Tenant-ID rejected)
    3. Scope-aware RBAC evaluation for `permission`
    4. Audited 403 fail-closed denial when unauthorized
    """
    session_dep = require_csrf_protected_session if require_csrf else require_authenticated_session

    async def _dependency(
        request: Request,
        auth_ctx: AuthenticatedSessionContext = Depends(session_dep),  # noqa: B008
        x_tenant_id: str | None = Header(default=None, alias="X-Tenant-ID"),
    ) -> AuthorizedTenantContext:
        db_manager = get_db_manager_required(request)
        tenant_ctx = validate_tenant_header_against_session(
            session_tenant_id=auth_ctx.identity.tenant_id,
            untrusted_header_tenant_id=x_tenant_id,
        )
        if allow_subscope and permission in auth_ctx.identity.permissions:
            decision = AuthorizationDecision(
                allowed=True,
                reason=f"Authorized entry check for sub-scope evaluation of '{permission}'.",
            )
        else:
            decision = evaluate_institutional_authorization(
                identity=auth_ctx.identity,
                permission=permission,
                target=ResourceTarget(tenant_id=tenant_ctx.tenant_id),
            )
        if not decision.allowed:
            await record_authz_denial(
                db_manager,
                actor_user_id=auth_ctx.identity.user_id,
                tenant_id=tenant_ctx.tenant_id,
                membership_id=auth_ctx.identity.membership_id,
                action="authz.denied",
                resource_type="permission",
                resource_id=permission,
                reason=decision.reason,
            )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="AUTHORIZATION_DENIED",
                title="Access Denied",
                detail=decision.reason,
            )
        return AuthorizedTenantContext(
            auth_ctx=auth_ctx,
            identity=auth_ctx.identity,
            tenant_ctx=tenant_ctx,
            decision=decision,
        )

    return _dependency


def require_any_institutional_permission(
    *permissions: str,
    require_csrf: bool = False,
    allow_subscope: bool = False,
) -> Callable[..., Coroutine[Any, Any, AuthorizedTenantContext]]:
    """
    FastAPI dependency enforcing session (+ optional CSRF), verified tenant context,
    and authorization for AT LEAST ONE of `permissions`.
    """
    if not permissions:
        raise ValueError("require_any_institutional_permission requires at least one permission.")
    session_dep = require_csrf_protected_session if require_csrf else require_authenticated_session

    async def _dependency(
        request: Request,
        auth_ctx: AuthenticatedSessionContext = Depends(session_dep),  # noqa: B008
        x_tenant_id: str | None = Header(default=None, alias="X-Tenant-ID"),
    ) -> AuthorizedTenantContext:
        db_manager = get_db_manager_required(request)
        tenant_ctx = validate_tenant_header_against_session(
            session_tenant_id=auth_ctx.identity.tenant_id,
            untrusted_header_tenant_id=x_tenant_id,
        )
        decision = AuthorizationDecision(
            allowed=False,
            reason=f"Missing any of permissions: {', '.join(permissions)}.",
        )
        for perm in permissions:
            if allow_subscope and perm in auth_ctx.identity.permissions:
                decision = AuthorizationDecision(
                    allowed=True,
                    reason=f"Authorized entry check for sub-scope evaluation of '{perm}'.",
                )
                break
            candidate = evaluate_institutional_authorization(
                identity=auth_ctx.identity,
                permission=perm,
                target=ResourceTarget(tenant_id=tenant_ctx.tenant_id),
            )
            if candidate.allowed:
                decision = candidate
                break

        if not decision.allowed:
            await record_authz_denial(
                db_manager,
                actor_user_id=auth_ctx.identity.user_id,
                tenant_id=tenant_ctx.tenant_id,
                membership_id=auth_ctx.identity.membership_id,
                action="authz.denied",
                resource_type="permission",
                resource_id="|".join(permissions),
                reason=decision.reason,
            )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="AUTHORIZATION_DENIED",
                title="Access Denied",
                detail=decision.reason,
            )
        return AuthorizedTenantContext(
            auth_ctx=auth_ctx,
            identity=auth_ctx.identity,
            tenant_ctx=tenant_ctx,
            decision=decision,
        )

    return _dependency


def require_platform_permission(
    permission: str,
    *,
    require_csrf: bool = False,
) -> Callable[..., Coroutine[Any, Any, AuthenticatedSessionContext]]:
    """
    FastAPI dependency strictly for platform-level routes.
    Institutional roles NEVER satisfy platform permissions.
    """
    session_dep = require_csrf_protected_session if require_csrf else require_authenticated_session

    async def _dependency(
        request: Request,
        auth_ctx: AuthenticatedSessionContext = Depends(session_dep),  # noqa: B008
    ) -> AuthenticatedSessionContext:
        db_manager = get_db_manager_required(request)
        decision = evaluate_platform_authorization(
            identity=auth_ctx.identity,
            permission=permission,
        )
        if not decision.allowed:
            await record_authz_denial(
                db_manager,
                actor_user_id=auth_ctx.identity.user_id,
                tenant_id=None,
                membership_id=None,
                action="authz.denied",
                resource_type="platform_permission",
                resource_id=permission,
                reason=decision.reason,
            )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="PLATFORM_AUTHORIZATION_DENIED",
                title="Platform Access Denied",
                detail=decision.reason,
            )
        return auth_ctx

    return _dependency
