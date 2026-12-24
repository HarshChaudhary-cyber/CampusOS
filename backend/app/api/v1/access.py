from uuid import UUID

from fastapi import APIRouter, Depends, Request, status

from app.core.config import Settings
from app.core.errors import CampusOSError
from app.modules.access.dependencies import (
    AuthorizedTenantContext,
    record_authz_denial,
    require_institutional_permission,
    require_platform_permission,
)
from app.modules.access.evaluator import ResourceTarget, evaluate_institutional_authorization
from app.modules.access.schemas import (
    AcceptInvitationRequest,
    AcceptInvitationResponse,
    ActiveContextResponse,
    AssignRoleRequest,
    AuthzAuditListResponse,
    AuthzCheckRequest,
    AuthzCheckResponse,
    CreateInvitationRequest,
    DepartmentCreateRequest,
    DepartmentItem,
    DepartmentListResponse,
    InvitationCreatedResponse,
    MembershipRoleBindingItem,
    MembershipStatusUpdateRequest,
    PlatformTenantListResponse,
    RoleCatalogResponse,
    SelectContextRequest,
    TenantMembersListResponse,
    TenantMemberSummary,
    UserMembershipListResponse,
)
from app.modules.access.service import AccessControlService
from app.modules.auth.dependencies import (
    AuthenticatedSessionContext,
    get_db_manager_required,
    require_authenticated_session,
    require_csrf_protected_session,
)
from app.modules.auth.schemas import AuthStatusMessage

router = APIRouter(tags=["Institutional Membership & RBAC"])

_DEP_AUTH = Depends(require_authenticated_session)
_DEP_AUTH_CSRF = Depends(require_csrf_protected_session)
_DEP_MEM_VIEW = Depends(require_institutional_permission("membership.view"))
_DEP_MEM_INVITE = Depends(require_institutional_permission("membership.invite", require_csrf=True))
_DEP_MEM_APPROVE = Depends(
    require_institutional_permission("membership.approve", require_csrf=True)
)
_DEP_MEM_REVOKE = Depends(require_institutional_permission("membership.revoke", require_csrf=True))
_DEP_ROLE_ASSIGN = Depends(require_institutional_permission("role.assign", require_csrf=True))
_DEP_DEPT_VIEW = Depends(require_institutional_permission("department.view", allow_subscope=True))
_DEP_DEPT_MANAGE = Depends(require_institutional_permission("department.manage", require_csrf=True))
_DEP_AUDIT_VIEW = Depends(require_institutional_permission("audit.view"))
_DEP_PLAT_TENANT_VIEW = Depends(require_platform_permission("platform.tenant.view"))
_DEP_PLAT_AUDIT_VIEW = Depends(require_platform_permission("platform.audit.view"))


def _service(request: Request) -> AccessControlService:
    settings: Settings = request.app.state.settings
    db_manager = get_db_manager_required(request)
    return AccessControlService(db_manager, settings)


# ---------------------------------------------------------------------------
# User Membership Discovery, Context Selection & Invitation Acceptance
# ---------------------------------------------------------------------------


@router.get(
    "/memberships",
    response_model=UserMembershipListResponse,
    summary="List institutional memberships belonging to the authenticated user",
)
async def list_my_memberships(
    request: Request,
    auth_ctx: AuthenticatedSessionContext = Depends(require_authenticated_session),  # noqa: B008
) -> UserMembershipListResponse:
    items = await _service(request).list_user_memberships(
        user_id=auth_ctx.user.id,
        active_membership_id=auth_ctx.identity.membership_id,
    )
    return UserMembershipListResponse(items=items)


@router.get(
    "/memberships/context",
    response_model=ActiveContextResponse,
    summary="Retrieve the current server-verified active institutional context",
)
async def get_active_context(
    auth_ctx: AuthenticatedSessionContext = Depends(require_authenticated_session),  # noqa: B008
) -> ActiveContextResponse:
    identity = auth_ctx.identity
    return ActiveContextResponse(
        tenant_id=identity.tenant_id,
        tenant_slug=auth_ctx.tenant_slug,
        tenant_name=auth_ctx.tenant_name,
        membership_id=identity.membership_id,
        membership_status=identity.membership_status,
        roles=[
            MembershipRoleBindingItem(
                assignment_id=UUID(int=0),
                role_key=str(r.role),
                role_name=str(r.role),
                scope_type=str(r.scope_type),
                scope_id=r.scope_id,
                assigned_at=auth_ctx.session.last_seen_at,
            )
            for r in identity.roles
        ],
        effective_permissions=sorted(identity.permissions),
        platform_roles=[str(r) for r in identity.platform_roles],
        platform_permissions=sorted(identity.platform_permissions),
    )


@router.post(
    "/memberships/select-context",
    response_model=ActiveContextResponse,
    summary="Verify and bind an active institutional membership to the server session",
)
async def select_active_context(
    payload: SelectContextRequest,
    request: Request,
    auth_ctx: AuthenticatedSessionContext = Depends(require_csrf_protected_session),  # noqa: B008
) -> ActiveContextResponse:
    return await _service(request).select_institutional_context(
        user=auth_ctx.user,
        session_id=auth_ctx.session.id,
        membership_id=payload.membership_id,
    )


@router.post(
    "/memberships/clear-context",
    response_model=AuthStatusMessage,
    summary="Clear the active institutional context from the server session",
)
async def clear_active_context(
    request: Request,
    auth_ctx: AuthenticatedSessionContext = Depends(require_csrf_protected_session),  # noqa: B008
) -> AuthStatusMessage:
    await _service(request).clear_institutional_context(
        user_id=auth_ctx.user.id,
        session_id=auth_ctx.session.id,
    )
    return AuthStatusMessage(
        status="context_cleared",
        detail="Active institutional context cleared.",
    )


@router.post(
    "/memberships/invitations/accept",
    response_model=AcceptInvitationResponse,
    summary="Accept a single-use institutional membership invitation for the authenticated account",
)
async def accept_invitation(
    payload: AcceptInvitationRequest,
    request: Request,
    auth_ctx: AuthenticatedSessionContext = Depends(require_csrf_protected_session),  # noqa: B008
) -> AcceptInvitationResponse:
    return await _service(request).accept_invitation(
        user=auth_ctx.user,
        raw_token=payload.token,
    )


# ---------------------------------------------------------------------------
# Tenant-Scoped Invitation, Membership & Role Administration
# ---------------------------------------------------------------------------


@router.post(
    "/memberships/invitations",
    response_model=InvitationCreatedResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a tenant-scoped single-use invitation (requires membership.invite)",
)
async def create_invitation(
    payload: CreateInvitationRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_MEM_INVITE,
) -> InvitationCreatedResponse:
    return await _service(request).create_invitation(
        actor=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        invited_email_raw=payload.email,
        role_key_raw=payload.role_key,
        scope_type=payload.scope_type,
        scope_id=payload.scope_id,
        expires_in_hours=payload.expires_in_hours,
    )


@router.get(
    "/tenants/current/memberships",
    response_model=TenantMembersListResponse,
    summary="List institutional memberships within the active university",
)
async def list_tenant_memberships(
    request: Request,
    authz: AuthorizedTenantContext = _DEP_MEM_VIEW,
) -> TenantMembersListResponse:
    items = await _service(request).list_tenant_members(tenant_ctx=authz.tenant_ctx)
    return TenantMembersListResponse(tenant_id=authz.tenant_ctx.tenant_id, items=items)


@router.get(
    "/tenants/current/memberships/{membership_id}",
    response_model=TenantMemberSummary,
    summary="View a single institutional membership in the active university",
)
async def get_tenant_membership(
    membership_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_MEM_VIEW,
) -> TenantMemberSummary:
    return await _service(request).get_tenant_member(
        tenant_ctx=authz.tenant_ctx,
        membership_id=membership_id,
    )


@router.post(
    "/tenants/current/memberships/{membership_id}/approve",
    response_model=TenantMemberSummary,
    summary="Approve or reactivate an institutional membership",
)
async def approve_tenant_membership(
    membership_id: UUID,
    payload: MembershipStatusUpdateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_MEM_APPROVE,
) -> TenantMemberSummary:
    return await _service(request).transition_membership_status(
        actor=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        membership_id=membership_id,
        target_status="active",
        reason=payload.reason,
    )


@router.post(
    "/tenants/current/memberships/{membership_id}/suspend",
    response_model=TenantMemberSummary,
    summary="Suspend an active institutional membership and clear active sessions",
)
async def suspend_tenant_membership(
    membership_id: UUID,
    payload: MembershipStatusUpdateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_MEM_REVOKE,
) -> TenantMemberSummary:
    return await _service(request).transition_membership_status(
        actor=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        membership_id=membership_id,
        target_status="suspended",
        reason=payload.reason,
    )


@router.post(
    "/tenants/current/memberships/{membership_id}/revoke",
    response_model=TenantMemberSummary,
    summary="Revoke an institutional membership and clear active sessions",
)
async def revoke_tenant_membership(
    membership_id: UUID,
    payload: MembershipStatusUpdateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_MEM_REVOKE,
) -> TenantMemberSummary:
    return await _service(request).transition_membership_status(
        actor=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        membership_id=membership_id,
        target_status="revoked",
        reason=payload.reason,
    )


@router.get(
    "/roles",
    response_model=RoleCatalogResponse,
    summary="View canonical CampusOS role catalog and permission mappings (requires role.view)",
)
async def list_roles(
    request: Request,
    auth_ctx: AuthenticatedSessionContext = Depends(require_authenticated_session),  # noqa: B008
) -> RoleCatalogResponse:
    db_manager = get_db_manager_required(request)
    inst_decision = evaluate_institutional_authorization(
        identity=auth_ctx.identity,
        permission="role.view",
    )
    has_platform_role_view = "role.view" in auth_ctx.identity.platform_permissions
    if not inst_decision.allowed and not has_platform_role_view:
        await record_authz_denial(
            db_manager,
            actor_user_id=auth_ctx.identity.user_id,
            tenant_id=auth_ctx.identity.tenant_id,
            membership_id=auth_ctx.identity.membership_id,
            action="authz.denied",
            resource_type="permission",
            resource_id="role.view",
            reason="Missing role.view permission.",
        )
        raise CampusOSError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="AUTHORIZATION_DENIED",
            title="Access Denied",
            detail="Missing 'role.view' permission.",
        )
    items = await _service(request).list_roles_catalog()
    return RoleCatalogResponse(items=items)


@router.post(
    "/tenants/current/memberships/{membership_id}/roles",
    response_model=MembershipRoleBindingItem,
    status_code=status.HTTP_201_CREATED,
    summary="Assign a scoped institutional role to a membership (requires role.assign)",
)
async def assign_role(
    membership_id: UUID,
    payload: AssignRoleRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_ROLE_ASSIGN,
) -> MembershipRoleBindingItem:
    return await _service(request).assign_role_to_membership(
        actor=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        membership_id=membership_id,
        payload=payload,
    )


@router.delete(
    "/tenants/current/role-assignments/{assignment_id}",
    response_model=AuthStatusMessage,
    summary="Revoke a scoped role assignment from a membership",
)
async def revoke_role_assignment(
    assignment_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_ROLE_ASSIGN,
) -> AuthStatusMessage:
    await _service(request).revoke_role_assignment(
        actor=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        assignment_id=assignment_id,
    )
    return AuthStatusMessage(status="role_revoked", detail="Role assignment revoked.")


# ---------------------------------------------------------------------------
# Scope-Protected Department Anchor & Effective Permission Evaluation
# ---------------------------------------------------------------------------


@router.get(
    "/departments",
    response_model=DepartmentListResponse,
    summary="List departments visible within the authenticated user's authorized scope",
)
async def list_departments(
    request: Request,
    authz: AuthorizedTenantContext = _DEP_DEPT_VIEW,
) -> DepartmentListResponse:
    items = await _service(request).list_departments(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
    )
    return DepartmentListResponse(tenant_id=authz.tenant_ctx.tenant_id, items=items)


@router.post(
    "/departments",
    response_model=DepartmentItem,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new department (requires institution-level department.manage)",
)
async def create_department(
    payload: DepartmentCreateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_DEPT_MANAGE,
) -> DepartmentItem:
    return await _service(request).create_department(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payload=payload,
    )


@router.get(
    "/departments/{department_id}",
    response_model=DepartmentItem,
    summary="View a specific department strictly within authorized scope",
)
async def get_department(
    department_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_DEPT_VIEW,
) -> DepartmentItem:
    return await _service(request).get_department(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        department_id=department_id,
    )


@router.post(
    "/authz/check",
    response_model=AuthzCheckResponse,
    summary="Evaluate the current user's effective institutional permission against a scope target",
)
async def check_effective_permission(
    payload: AuthzCheckRequest,
    auth_ctx: AuthenticatedSessionContext = Depends(require_authenticated_session),  # noqa: B008
) -> AuthzCheckResponse:
    dec = evaluate_institutional_authorization(
        identity=auth_ctx.identity,
        permission=payload.permission,
        target=ResourceTarget(
            tenant_id=auth_ctx.identity.tenant_id,
            department_id=payload.department_id,
            course_id=payload.course_id,
            course_department_id=payload.course_department_id,
            owner_user_id=payload.owner_user_id,
        ),
    )
    return AuthzCheckResponse(
        allowed=dec.allowed,
        permission=payload.permission,
        reason=dec.reason,
    )


@router.get(
    "/tenants/current/audit-events",
    response_model=AuthzAuditListResponse,
    summary="Query tenant-scoped authorization & membership audit events (requires audit.view)",
)
async def list_tenant_audit_events(
    request: Request,
    authz: AuthorizedTenantContext = _DEP_AUDIT_VIEW,
) -> AuthzAuditListResponse:
    items = await _service(request).list_tenant_audit_events(tenant_ctx=authz.tenant_ctx)
    return AuthzAuditListResponse(items=items)


# ---------------------------------------------------------------------------
# Strictly Isolated Platform Super Admin Operations
# ---------------------------------------------------------------------------


@router.get(
    "/platform/tenants",
    response_model=PlatformTenantListResponse,
    summary="List university tenant registry metadata (platform_super_admin only; zero PII)",
)
async def list_platform_tenants(
    request: Request,
    _auth_ctx: AuthenticatedSessionContext = _DEP_PLAT_TENANT_VIEW,
) -> PlatformTenantListResponse:
    items = await _service(request).list_platform_tenants()
    return PlatformTenantListResponse(items=items)


@router.get(
    "/platform/audit-events",
    response_model=AuthzAuditListResponse,
    summary="List platform-level audit events (platform_super_admin only)",
)
async def list_platform_audit_events(
    request: Request,
    _auth_ctx: AuthenticatedSessionContext = _DEP_PLAT_AUDIT_VIEW,
) -> AuthzAuditListResponse:
    items = await _service(request).list_platform_audit_events()
    return AuthzAuditListResponse(items=items)
