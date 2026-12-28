import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import status
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import CampusOSError
from app.core.logging import correlation_id_ctx
from app.core.security import PermissionScope, RoleKey, UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.access.catalog import ROLE_PERMISSION_MATRIX
from app.modules.access.evaluator import ResourceTarget, evaluate_institutional_authorization
from app.modules.access.models import (
    AuthzAuditEvent,
    Department,
    InstitutionalMembership,
    MembershipInvitation,
    MembershipRoleAssignment,
    Permission,
    Role,
    RolePermission,
)
from app.modules.access.schemas import (
    AcceptInvitationResponse,
    ActiveContextResponse,
    AssignRoleRequest,
    AuthzAuditEventItem,
    DepartmentCreateRequest,
    DepartmentItem,
    InvitationCreatedResponse,
    MembershipRoleBindingItem,
    PlatformTenantItem,
    RoleCatalogItem,
    TenantMemberSummary,
    UserMembershipSummary,
)
from app.modules.auth.models import User, UserSession
from app.modules.auth.service import AuthService, hash_secret_token, normalize_email
from app.modules.tenants.models import Tenant


async def _prepare_audit_rls(db: AsyncSession, tenant_id: UUID | None) -> None:
    """
    Set transaction-local RLS GUC matching `tenant_id` so PostgreSQL
    `INSERT ... RETURNING occurred_at` satisfies `tenant_isolation_authz_audit_select`.
    """
    if tenant_id is not None:
        await db.execute(
            text("SELECT set_config('app.current_tenant_id', :tid, true)"),
            {"tid": str(tenant_id)},
        )
    else:
        await db.execute(text("SELECT set_config('app.platform_audit_access', 'true', true)"))


def _audit(
    db: AsyncSession,
    *,
    tenant_id: UUID | None,
    actor_user_id: UUID | None,
    target_user_id: UUID | None = None,
    membership_id: UUID | None = None,
    action: str,
    outcome: str = "success",
    resource_type: str | None = None,
    resource_id: str | None = None,
    reason: str | None = None,
) -> None:
    db.add(
        AuthzAuditEvent(
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            target_user_id=target_user_id,
            membership_id=membership_id,
            action=action,
            outcome=outcome,
            resource_type=resource_type,
            resource_id=resource_id,
            reason=reason[:255] if reason else None,
            correlation_id=correlation_id_ctx.get("-"),
        )
    )


class AccessControlService:
    """Orchestrates memberships, single-use invitations, RBAC bindings, and departments."""

    def __init__(self, db_manager: DatabaseManager, settings: Settings) -> None:
        self._db = db_manager
        self._settings = settings

    def _secret(self) -> str:
        return self._settings.SESSION_SECRET.get_secret_value()

    async def list_roles_catalog(self) -> list[RoleCatalogItem]:
        async with self._db.unscoped_session() as db:
            roles = (
                (await db.execute(select(Role).order_by(Role.scope_category, Role.key)))
                .scalars()
                .all()
            )
            perm_rows = (
                await db.execute(
                    select(RolePermission.role_id, Permission.code)
                    .join(Permission, Permission.id == RolePermission.permission_id)
                    .order_by(Permission.code)
                )
            ).all()
            perms_by_role: dict[UUID, list[str]] = {}
            for role_id, code in perm_rows:
                perms_by_role.setdefault(role_id, []).append(code)

            return [
                RoleCatalogItem(
                    id=r.id,
                    key=r.key,
                    name=r.name,
                    scope_category=r.scope_category,
                    max_scope=r.max_scope,
                    description=r.description,
                    permissions=perms_by_role.get(r.id, []),
                )
                for r in roles
            ]

    async def list_user_memberships(
        self,
        *,
        user_id: UUID,
        active_membership_id: UUID | None,
    ) -> list[UserMembershipSummary]:
        async with self._db.user_discovery_session(user_id) as db:
            rows = (
                await db.execute(
                    select(InstitutionalMembership, Tenant)
                    .join(Tenant, Tenant.id == InstitutionalMembership.tenant_id)
                    .where(InstitutionalMembership.user_id == user_id)
                    .order_by(Tenant.name.asc(), InstitutionalMembership.created_at.desc())
                )
            ).all()
            return [
                UserMembershipSummary(
                    membership_id=m.id,
                    tenant_id=t.id,
                    tenant_slug=t.slug,
                    tenant_name=t.name,
                    status=m.status,
                    starts_at=m.starts_at,
                    ends_at=m.ends_at,
                    is_active_context=(m.id == active_membership_id),
                )
                for m, t in rows
            ]

    async def select_institutional_context(
        self,
        *,
        user: User,
        session_id: UUID,
        membership_id: UUID,
    ) -> ActiveContextResponse:
        now = datetime.now(UTC)
        is_active = False
        target_tenant_id: UUID | None = None
        selected_tenant_id: UUID | None = None
        selected_membership_id: UUID | None = None

        async with self._db.user_discovery_session(user.id) as db:
            row = (
                await db.execute(
                    select(InstitutionalMembership, Tenant)
                    .join(Tenant, Tenant.id == InstitutionalMembership.tenant_id)
                    .where(
                        InstitutionalMembership.id == membership_id,
                        InstitutionalMembership.user_id == user.id,
                    )
                )
            ).one_or_none()

            if row is not None:
                membership, tenant = row
                target_tenant_id = membership.tenant_id
                starts_ok = membership.starts_at is None or membership.starts_at <= now
                ends_ok = membership.ends_at is None or membership.ends_at > now
                is_active = (
                    membership.status == "active"
                    and tenant.status == "active"
                    and starts_ok
                    and ends_ok
                )
                if is_active:
                    selected_tenant_id = tenant.id
                    selected_membership_id = membership.id

        if not is_active or selected_tenant_id is None or selected_membership_id is None:
            async with self._db.unscoped_session() as audit_db:
                await _prepare_audit_rls(audit_db, target_tenant_id)
                _audit(
                    audit_db,
                    tenant_id=target_tenant_id,
                    actor_user_id=user.id,
                    target_user_id=user.id,
                    membership_id=membership_id,
                    action="context.select_denied",
                    outcome="denied",
                    resource_type="institutional_membership",
                    resource_id=str(membership_id),
                    reason="Membership missing, inactive, suspended, revoked, or expired.",
                )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="INVALID_INSTITUTIONAL_CONTEXT",
                title="Institutional Access Denied",
                detail="Selected institutional membership is unavailable or inactive.",
            )

        async with self._db.unscoped_session() as db:
            session_obj = (
                await db.execute(
                    select(UserSession).where(
                        UserSession.id == session_id,
                        UserSession.user_id == user.id,
                        UserSession.revoked_at.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if session_obj is None:
                raise CampusOSError(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    code="INVALID_SESSION",
                    title="Session Invalid",
                    detail="Active session not found.",
                )

            session_obj.active_tenant_id = selected_tenant_id
            session_obj.active_membership_id = selected_membership_id
            session_obj.context_selected_at = now
            await db.flush()

            auth_svc = AuthService(db, self._settings)
            identity, tenant_slug, tenant_name = await auth_svc.resolve_identity_context(
                user=user,
                session_row=session_obj,
            )
            await _prepare_audit_rls(db, selected_tenant_id)
            _audit(
                db,
                tenant_id=selected_tenant_id,
                actor_user_id=user.id,
                target_user_id=user.id,
                membership_id=selected_membership_id,
                action="context.selected",
                outcome="success",
                resource_type="institutional_membership",
                resource_id=str(selected_membership_id),
            )
            return ActiveContextResponse(
                tenant_id=identity.tenant_id,
                tenant_slug=tenant_slug,
                tenant_name=tenant_name,
                membership_id=identity.membership_id,
                membership_status=identity.membership_status,
                roles=[
                    MembershipRoleBindingItem(
                        assignment_id=UUID(int=0),
                        role_key=str(r.role),
                        role_name=str(r.role),
                        scope_type=str(r.scope_type),
                        scope_id=r.scope_id,
                        assigned_at=now,
                    )
                    for r in identity.roles
                ],
                effective_permissions=sorted(identity.permissions),
                platform_roles=[str(r) for r in identity.platform_roles],
                platform_permissions=sorted(identity.platform_permissions),
            )

    async def clear_institutional_context(
        self,
        *,
        user_id: UUID,
        session_id: UUID,
    ) -> None:
        async with self._db.unscoped_session() as db:
            session_obj = (
                await db.execute(
                    select(UserSession).where(
                        UserSession.id == session_id,
                        UserSession.user_id == user_id,
                    )
                )
            ).scalar_one_or_none()
            if session_obj is not None:
                prev_tenant = session_obj.active_tenant_id
                prev_membership = session_obj.active_membership_id
                session_obj.active_tenant_id = None
                session_obj.active_membership_id = None
                session_obj.context_selected_at = None
                await _prepare_audit_rls(db, prev_tenant)
                _audit(
                    db,
                    tenant_id=prev_tenant,
                    actor_user_id=user_id,
                    target_user_id=user_id,
                    membership_id=prev_membership,
                    action="context.cleared",
                    outcome="success",
                    resource_type="user_session",
                    resource_id=str(session_id),
                )

    def _validate_grantor_privilege(
        self,
        *,
        actor: UserIdentity,
        target_role_key: RoleKey,
        scope_type: str,
    ) -> None:
        actor_has_institution_scope = any(
            b.scope_type == PermissionScope.INSTITUTION for b in actor.roles
        )
        if scope_type == "INSTITUTION" and not actor_has_institution_scope:
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="SCOPE_ESCALATION_DENIED",
                title="Scope Escalation Denied",
                detail="Department-scoped administrators cannot grant institution-wide access.",
            )

        # Institution-wide role governors (e.g. university_admin) may grant any
        # institutional role, while non-governors cannot grant governance permissions
        # they do not themselves hold.
        if actor_has_institution_scope and "role.manage" in actor.permissions:
            return

        target_perms = set(ROLE_PERMISSION_MATRIX.get(target_role_key, ()))
        governance_perms = {
            "institution.manage",
            "membership.invite",
            "membership.approve",
            "membership.revoke",
            "role.assign",
            "role.manage",
            "department.manage",
            "audit.view",
        }
        missing = (target_perms & governance_perms) - set(actor.permissions)
        if missing:
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="PRIVILEGE_ESCALATION_DENIED",
                title="Privilege Escalation Denied",
                detail="You cannot grant governance permissions you do not hold.",
            )

    async def create_invitation(
        self,
        *,
        actor: UserIdentity,
        tenant_ctx: TenantContext,
        invited_email_raw: str,
        role_key_raw: str,
        scope_type: str,
        scope_id: UUID | None,
        expires_in_hours: int,
    ) -> InvitationCreatedResponse:
        invited_email = normalize_email(invited_email_raw)

        if scope_type == "INSTITUTION" and scope_id is not None:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="INVALID_SCOPE_BINDING",
                title="Invalid Scope Binding",
                detail="INSTITUTION scope must not specify a scope_id.",
            )
        if scope_type != "INSTITUTION" and scope_id is None:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="SCOPE_ID_REQUIRED",
                title="Scope Identifier Required",
                detail=f"{scope_type} scope requires a non-null scope_id.",
            )

        async with self._db.tenant_session(tenant_ctx) as db:
            role_obj = (
                await db.execute(select(Role).where(Role.key == role_key_raw))
            ).scalar_one_or_none()
            if role_obj is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ROLE_NOT_FOUND",
                    title="Role Not Found",
                    detail="Requested role key does not exist.",
                )
            if role_obj.scope_category != "institutional":
                raise CampusOSError(
                    status_code=status.HTTP_403_FORBIDDEN,
                    code="PLATFORM_ROLE_FORBIDDEN",
                    title="Platform Role Forbidden",
                    detail="Platform roles cannot be granted through university invitations.",
                )

            self._validate_grantor_privilege(
                actor=actor,
                target_role_key=RoleKey(role_obj.key),
                scope_type=scope_type,
            )

            if scope_type == "DEPARTMENT":
                dept = (
                    await db.execute(
                        select(Department.id).where(
                            Department.tenant_id == tenant_ctx.tenant_id,
                            Department.id == scope_id,
                        )
                    )
                ).scalar_one_or_none()
                if dept is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="DEPARTMENT_NOT_FOUND",
                        title="Department Not Found",
                        detail="Target department was not found inside this university.",
                    )

            existing_user = (
                await db.execute(select(User).where(User.email == invited_email))
            ).scalar_one_or_none()
            if existing_user is not None:
                live_membership = (
                    await db.execute(
                        select(InstitutionalMembership.id).where(
                            InstitutionalMembership.tenant_id == tenant_ctx.tenant_id,
                            InstitutionalMembership.user_id == existing_user.id,
                            InstitutionalMembership.status.in_(
                                ["invited", "pending_approval", "active", "suspended"]
                            ),
                        )
                    )
                ).scalar_one_or_none()
                if live_membership is not None:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="DUPLICATE_MEMBERSHIP",
                        title="Membership Already Exists",
                        detail="This account already has an active or pending membership.",
                    )

            raw_token = secrets.token_urlsafe(32)
            token_hash = hash_secret_token(raw_token, self._secret())
            expires_at = datetime.now(UTC) + timedelta(hours=expires_in_hours)

            invitation = MembershipInvitation(
                tenant_id=tenant_ctx.tenant_id,
                invited_email=invited_email,
                invited_user_id=existing_user.id if existing_user else None,
                initial_role_id=role_obj.id,
                initial_scope_type=scope_type,
                initial_scope_id=scope_id,
                token_hash=token_hash,
                expires_at=expires_at,
                invited_by_user_id=actor.user_id,
            )
            db.add(invitation)
            await db.flush()

            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=actor.user_id,
                target_user_id=existing_user.id if existing_user else None,
                action="membership.invited",
                outcome="success",
                resource_type="membership_invitation",
                resource_id=str(invitation.id),
            )
            dev_preview = raw_token if self._settings.APP_ENV in ("development", "test") else None
            return InvitationCreatedResponse(
                invitation_id=invitation.id,
                tenant_id=tenant_ctx.tenant_id,
                invited_email=invited_email,
                role_key=role_obj.key,
                scope_type=scope_type,
                scope_id=scope_id,
                expires_at=expires_at,
                invitation_token_dev_preview=dev_preview,
                delivery_status="dev_token_only_no_email_provider",
            )

    async def accept_invitation(
        self,
        *,
        user: User,
        raw_token: str,
    ) -> AcceptInvitationResponse:
        token_hash = hash_secret_token(raw_token.strip(), self._secret())
        now = datetime.now(UTC)

        async with self._db.invitation_lookup_session(token_hash) as db:
            row = (
                await db.execute(
                    select(MembershipInvitation, Tenant, Role)
                    .join(Tenant, Tenant.id == MembershipInvitation.tenant_id)
                    .join(Role, Role.id == MembershipInvitation.initial_role_id)
                    .where(MembershipInvitation.token_hash == token_hash)
                )
            ).one_or_none()

        if row is None:
            async with self._db.unscoped_session() as audit_db:
                await _prepare_audit_rls(audit_db, None)
                _audit(
                    audit_db,
                    tenant_id=None,
                    actor_user_id=user.id,
                    target_user_id=user.id,
                    action="membership.accept_denied",
                    outcome="failure",
                    resource_type="membership_invitation",
                    reason="Invalid or revoked invitation token.",
                )
            raise CampusOSError(
                status_code=status.HTTP_400_BAD_REQUEST,
                code="INVALID_INVITATION",
                title="Invalid Invitation",
                detail="Invitation token is invalid or has been revoked.",
            )

        inv, tenant, role_obj = row

        if inv.accepted_at is not None:
            async with self._db.unscoped_session() as audit_db:
                await _prepare_audit_rls(audit_db, inv.tenant_id)
                _audit(
                    audit_db,
                    tenant_id=inv.tenant_id,
                    actor_user_id=user.id,
                    target_user_id=user.id,
                    action="membership.accept_denied",
                    outcome="failure",
                    resource_type="membership_invitation",
                    resource_id=str(inv.id),
                    reason="Invitation token already consumed.",
                )
            raise CampusOSError(
                status_code=status.HTTP_409_CONFLICT,
                code="INVITATION_ALREADY_USED",
                title="Invitation Already Used",
                detail="This invitation has already been accepted.",
            )

        if inv.revoked_at is not None or inv.expires_at <= now or tenant.status != "active":
            async with self._db.unscoped_session() as audit_db:
                await _prepare_audit_rls(audit_db, inv.tenant_id)
                _audit(
                    audit_db,
                    tenant_id=inv.tenant_id,
                    actor_user_id=user.id,
                    target_user_id=user.id,
                    action="membership.accept_denied",
                    outcome="failure",
                    resource_type="membership_invitation",
                    resource_id=str(inv.id),
                    reason="Invitation expired or tenant inactive.",
                )
            raise CampusOSError(
                status_code=status.HTTP_400_BAD_REQUEST,
                code="INVITATION_EXPIRED",
                title="Invitation Expired",
                detail="This invitation has expired or is no longer active.",
            )

        if inv.invited_email != user.email or (
            inv.invited_user_id is not None and inv.invited_user_id != user.id
        ):
            async with self._db.unscoped_session() as audit_db:
                await _prepare_audit_rls(audit_db, inv.tenant_id)
                _audit(
                    audit_db,
                    tenant_id=inv.tenant_id,
                    actor_user_id=user.id,
                    target_user_id=inv.invited_user_id,
                    action="membership.accept_denied",
                    outcome="denied",
                    resource_type="membership_invitation",
                    resource_id=str(inv.id),
                    reason="Invitation belongs to a different user account.",
                )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="INVITATION_ACCOUNT_MISMATCH",
                title="Invitation Account Mismatch",
                detail="This invitation is issued for a different email account.",
            )

        if role_obj.scope_category != "institutional":
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="PLATFORM_ROLE_FORBIDDEN",
                title="Invalid Role",
                detail="Institutional invitations cannot bind platform roles.",
            )

        tenant_ctx = TenantContext(
            tenant_id=inv.tenant_id,
            tenant_slug=tenant.slug,
            source="invitation_accept",
        )
        async with self._db.tenant_session(tenant_ctx) as db:
            locked_inv = (
                await db.execute(
                    select(MembershipInvitation)
                    .where(
                        MembershipInvitation.id == inv.id,
                        MembershipInvitation.tenant_id == tenant.id,
                        MembershipInvitation.accepted_at.is_(None),
                        MembershipInvitation.revoked_at.is_(None),
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if locked_inv is None or locked_inv.expires_at <= now:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="INVITATION_ALREADY_USED",
                    title="Invitation Unavailable",
                    detail="Invitation is no longer available.",
                )

            existing_live = (
                await db.execute(
                    select(InstitutionalMembership).where(
                        InstitutionalMembership.tenant_id == tenant.id,
                        InstitutionalMembership.user_id == user.id,
                        InstitutionalMembership.status.in_(
                            ["invited", "pending_approval", "active", "suspended"]
                        ),
                    )
                )
            ).scalar_one_or_none()

            if existing_live is not None:
                if existing_live.status in ("active", "suspended"):
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="DUPLICATE_MEMBERSHIP",
                        title="Membership Already Exists",
                        detail="You already hold a membership at this institution.",
                    )
                existing_live.status = "active"
                existing_live.approved_by_user_id = locked_inv.invited_by_user_id
                existing_live.approved_at = now
                membership = existing_live
            else:
                membership = InstitutionalMembership(
                    tenant_id=tenant.id,
                    user_id=user.id,
                    status="active",
                    starts_at=now,
                    invited_by_user_id=locked_inv.invited_by_user_id,
                    approved_by_user_id=locked_inv.invited_by_user_id,
                    approved_at=now,
                )
                db.add(membership)
                try:
                    await db.flush()
                except IntegrityError as exc:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="DUPLICATE_MEMBERSHIP",
                        title="Membership Already Exists",
                        detail="Duplicate membership rejected.",
                    ) from exc

            locked_inv.accepted_at = now
            locked_inv.accepted_by_user_id = user.id

            binding_scope_id = (
                user.id if locked_inv.initial_scope_type == "SELF" else locked_inv.initial_scope_id
            )
            role_binding = MembershipRoleAssignment(
                tenant_id=tenant.id,
                membership_id=membership.id,
                role_id=locked_inv.initial_role_id,
                scope_type=locked_inv.initial_scope_type,
                scope_id=binding_scope_id,
                assigned_by_user_id=locked_inv.invited_by_user_id,
            )
            db.add(role_binding)

            _audit(
                db,
                tenant_id=tenant.id,
                actor_user_id=user.id,
                target_user_id=user.id,
                membership_id=membership.id,
                action="membership.accepted",
                outcome="success",
                resource_type="membership_invitation",
                resource_id=str(locked_inv.id),
            )
            _audit(
                db,
                tenant_id=tenant.id,
                actor_user_id=user.id,
                target_user_id=user.id,
                membership_id=membership.id,
                action="membership.activated",
                outcome="success",
                resource_type="institutional_membership",
                resource_id=str(membership.id),
            )

            return AcceptInvitationResponse(
                membership_id=membership.id,
                tenant_id=tenant.id,
                tenant_slug=tenant.slug,
                tenant_name=tenant.name,
                status=membership.status,
            )

    async def list_tenant_members(self, *, tenant_ctx: TenantContext) -> list[TenantMemberSummary]:
        async with self._db.tenant_session(tenant_ctx) as db:
            rows = (
                await db.execute(
                    select(InstitutionalMembership, User)
                    .join(User, User.id == InstitutionalMembership.user_id)
                    .where(InstitutionalMembership.tenant_id == tenant_ctx.tenant_id)
                    .order_by(User.full_name.asc())
                )
            ).all()

            role_rows = (
                await db.execute(
                    select(MembershipRoleAssignment, Role)
                    .join(Role, Role.id == MembershipRoleAssignment.role_id)
                    .where(
                        MembershipRoleAssignment.tenant_id == tenant_ctx.tenant_id,
                        MembershipRoleAssignment.revoked_at.is_(None),
                    )
                    .order_by(MembershipRoleAssignment.created_at.asc())
                )
            ).all()

            roles_by_membership: dict[UUID, list[MembershipRoleBindingItem]] = {}
            for assign, role in role_rows:
                roles_by_membership.setdefault(assign.membership_id, []).append(
                    MembershipRoleBindingItem(
                        assignment_id=assign.id,
                        role_key=role.key,
                        role_name=role.name,
                        scope_type=assign.scope_type,
                        scope_id=assign.scope_id,
                        assigned_at=assign.created_at,
                    )
                )

            return [
                TenantMemberSummary(
                    membership_id=m.id,
                    user_id=u.id,
                    email=u.email,
                    full_name=u.full_name,
                    status=m.status,
                    starts_at=m.starts_at,
                    ends_at=m.ends_at,
                    approved_at=m.approved_at,
                    suspended_at=m.suspended_at,
                    revoked_at=m.revoked_at,
                    status_reason=m.status_reason,
                    roles=roles_by_membership.get(m.id, []),
                )
                for m, u in rows
            ]

    async def get_tenant_member(
        self,
        *,
        tenant_ctx: TenantContext,
        membership_id: UUID,
    ) -> TenantMemberSummary:
        members = await self.list_tenant_members(tenant_ctx=tenant_ctx)
        for m in members:
            if m.membership_id == membership_id:
                return m
        raise CampusOSError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="MEMBERSHIP_NOT_FOUND",
            title="Membership Not Found",
            detail="Institutional membership was not found in this university.",
        )

    async def transition_membership_status(
        self,
        *,
        actor: UserIdentity,
        tenant_ctx: TenantContext,
        membership_id: UUID,
        target_status: str,
        reason: str | None = None,
    ) -> TenantMemberSummary:
        now = datetime.now(UTC)
        async with self._db.tenant_session(tenant_ctx) as db:
            membership = (
                await db.execute(
                    select(InstitutionalMembership)
                    .where(
                        InstitutionalMembership.id == membership_id,
                        InstitutionalMembership.tenant_id == tenant_ctx.tenant_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if membership is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="MEMBERSHIP_NOT_FOUND",
                    title="Membership Not Found",
                    detail="Institutional membership was not found.",
                )

            if membership.user_id == actor.user_id:
                raise CampusOSError(
                    status_code=status.HTTP_403_FORBIDDEN,
                    code="SELF_MEMBERSHIP_MUTATION_FORBIDDEN",
                    title="Self-Modification Forbidden",
                    detail="Users cannot approve, suspend, or revoke their own membership status.",
                )

            if target_status == "active":
                if membership.status not in ("pending_approval", "suspended", "invited"):
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="INVALID_MEMBERSHIP_TRANSITION",
                        title="Invalid Transition",
                        detail=f"Cannot activate membership from status '{membership.status}'.",
                    )
                membership.status = "active"
                membership.approved_by_user_id = actor.user_id
                membership.approved_at = now
                membership.suspended_at = None
                membership.status_reason = reason
                audit_action = "membership.activated"
            elif target_status == "suspended":
                if membership.status != "active":
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="INVALID_MEMBERSHIP_TRANSITION",
                        title="Invalid Transition",
                        detail="Only active memberships can be suspended.",
                    )
                membership.status = "suspended"
                membership.suspended_at = now
                membership.status_reason = reason
                audit_action = "membership.suspended"
            elif target_status == "revoked":
                if membership.status == "revoked":
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="ALREADY_REVOKED",
                        title="Already Revoked",
                        detail="Membership is already revoked.",
                    )
                membership.status = "revoked"
                membership.revoked_at = now
                membership.status_reason = reason
                audit_action = "membership.revoked"
            else:
                raise ValueError(f"Unsupported status target: {target_status}")

            # Immediately drop active session context for suspended/revoked memberships
            if target_status in ("suspended", "revoked"):
                await db.execute(
                    update(UserSession)
                    .where(
                        UserSession.active_tenant_id == tenant_ctx.tenant_id,
                        UserSession.active_membership_id == membership.id,
                    )
                    .values(
                        active_tenant_id=None, active_membership_id=None, context_selected_at=None
                    )
                )

            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=actor.user_id,
                target_user_id=membership.user_id,
                membership_id=membership.id,
                action=audit_action,
                outcome="success",
                resource_type="institutional_membership",
                resource_id=str(membership.id),
                reason=reason,
            )

        return await self.get_tenant_member(tenant_ctx=tenant_ctx, membership_id=membership_id)

    async def assign_role_to_membership(
        self,
        *,
        actor: UserIdentity,
        tenant_ctx: TenantContext,
        membership_id: UUID,
        payload: AssignRoleRequest,
    ) -> MembershipRoleBindingItem:
        if payload.scope_type == "INSTITUTION" and payload.scope_id is not None:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="INVALID_SCOPE_BINDING",
                title="Invalid Scope Binding",
                detail="INSTITUTION scope cannot include scope_id.",
            )
        if payload.scope_type != "INSTITUTION" and payload.scope_id is None:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="SCOPE_ID_REQUIRED",
                title="Scope ID Required",
                detail=f"{payload.scope_type} scope requires scope_id.",
            )

        async with self._db.tenant_session(tenant_ctx) as db:
            membership = (
                await db.execute(
                    select(InstitutionalMembership)
                    .where(
                        InstitutionalMembership.id == membership_id,
                        InstitutionalMembership.tenant_id == tenant_ctx.tenant_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if membership is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="MEMBERSHIP_NOT_FOUND",
                    title="Membership Not Found",
                    detail="Target membership not found in this university.",
                )
            if membership.user_id == actor.user_id:
                _audit(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=actor.user_id,
                    target_user_id=membership.user_id,
                    membership_id=membership.id,
                    action="role.assign_denied",
                    outcome="denied",
                    resource_type="membership_role_assignment",
                    reason="Users cannot grant themselves roles or permissions.",
                )
                raise CampusOSError(
                    status_code=status.HTTP_403_FORBIDDEN,
                    code="SELF_ROLE_ESCALATION_FORBIDDEN",
                    title="Self-Role Assignment Forbidden",
                    detail="Users cannot assign roles to their own membership.",
                )
            if membership.status != "active":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="MEMBERSHIP_NOT_ACTIVE",
                    title="Membership Inactive",
                    detail="Roles can only be assigned to active memberships.",
                )

            role_obj = (
                await db.execute(select(Role).where(Role.key == payload.role_key))
            ).scalar_one_or_none()
            if role_obj is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ROLE_NOT_FOUND",
                    title="Role Not Found",
                    detail="Requested role key does not exist.",
                )
            if role_obj.scope_category != "institutional":
                raise CampusOSError(
                    status_code=status.HTTP_403_FORBIDDEN,
                    code="PLATFORM_ROLE_FORBIDDEN",
                    title="Platform Role Forbidden",
                    detail="Platform roles cannot be assigned inside a university tenant.",
                )

            self._validate_grantor_privilege(
                actor=actor,
                target_role_key=RoleKey(role_obj.key),
                scope_type=payload.scope_type,
            )

            if payload.scope_type == "DEPARTMENT":
                dept = (
                    await db.execute(
                        select(Department.id).where(
                            Department.tenant_id == tenant_ctx.tenant_id,
                            Department.id == payload.scope_id,
                        )
                    )
                ).scalar_one_or_none()
                if dept is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="DEPARTMENT_NOT_FOUND",
                        title="Department Not Found",
                        detail="Target department was not found in this university.",
                    )

            assignment = MembershipRoleAssignment(
                tenant_id=tenant_ctx.tenant_id,
                membership_id=membership.id,
                role_id=role_obj.id,
                scope_type=payload.scope_type,
                scope_id=payload.scope_id,
                assigned_by_user_id=actor.user_id,
            )
            db.add(assignment)
            try:
                await db.flush()
            except IntegrityError as exc:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="DUPLICATE_ROLE_ASSIGNMENT",
                    title="Role Already Assigned",
                    detail="This role and scope binding is already active on the membership.",
                ) from exc

            await db.refresh(assignment)
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=actor.user_id,
                target_user_id=membership.user_id,
                membership_id=membership.id,
                action="role.assigned",
                outcome="success",
                resource_type="membership_role_assignment",
                resource_id=str(assignment.id),
                reason=f"{role_obj.key} ({payload.scope_type})",
            )
            return MembershipRoleBindingItem(
                assignment_id=assignment.id,
                role_key=role_obj.key,
                role_name=role_obj.name,
                scope_type=assignment.scope_type,
                scope_id=assignment.scope_id,
                assigned_at=assignment.created_at,
            )

    async def revoke_role_assignment(
        self,
        *,
        actor: UserIdentity,
        tenant_ctx: TenantContext,
        assignment_id: UUID,
        reason: str | None = None,
    ) -> None:
        now = datetime.now(UTC)
        async with self._db.tenant_session(tenant_ctx) as db:
            row = (
                await db.execute(
                    select(MembershipRoleAssignment, InstitutionalMembership)
                    .join(
                        InstitutionalMembership,
                        (InstitutionalMembership.id == MembershipRoleAssignment.membership_id)
                        & (InstitutionalMembership.tenant_id == MembershipRoleAssignment.tenant_id),
                    )
                    .where(
                        MembershipRoleAssignment.id == assignment_id,
                        MembershipRoleAssignment.tenant_id == tenant_ctx.tenant_id,
                        MembershipRoleAssignment.revoked_at.is_(None),
                    )
                    .with_for_update(of=MembershipRoleAssignment)
                )
            ).one_or_none()
            if row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ROLE_ASSIGNMENT_NOT_FOUND",
                    title="Role Assignment Not Found",
                    detail="Active role assignment was not found in this university.",
                )

            assignment, membership = row
            if membership.user_id == actor.user_id:
                raise CampusOSError(
                    status_code=status.HTTP_403_FORBIDDEN,
                    code="SELF_ROLE_MUTATION_FORBIDDEN",
                    title="Self-Modification Forbidden",
                    detail="Users cannot revoke their own role assignments.",
                )

            assignment.revoked_at = now
            assignment.revoked_by_user_id = actor.user_id
            assignment.revocation_reason = reason
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=actor.user_id,
                target_user_id=membership.user_id,
                membership_id=membership.id,
                action="role.revoked",
                outcome="success",
                resource_type="membership_role_assignment",
                resource_id=str(assignment.id),
                reason=reason,
            )

    async def list_departments(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
    ) -> list[DepartmentItem]:
        async with self._db.tenant_session(tenant_ctx) as db:
            depts = (
                (
                    await db.execute(
                        select(Department)
                        .where(Department.tenant_id == tenant_ctx.tenant_id)
                        .order_by(Department.code.asc())
                    )
                )
                .scalars()
                .all()
            )

            visible: list[DepartmentItem] = []
            for d in depts:
                dec = evaluate_institutional_authorization(
                    identity=identity,
                    permission="department.view",
                    target=ResourceTarget(tenant_id=tenant_ctx.tenant_id, department_id=d.id),
                )
                if dec.allowed:
                    visible.append(
                        DepartmentItem(
                            id=d.id,
                            tenant_id=d.tenant_id,
                            code=d.code,
                            name=d.name,
                            status=d.status,
                        )
                    )
            return visible

    async def get_department(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        department_id: UUID,
    ) -> DepartmentItem:
        dec = evaluate_institutional_authorization(
            identity=identity,
            permission="department.view",
            target=ResourceTarget(tenant_id=tenant_ctx.tenant_id, department_id=department_id),
        )
        if not dec.allowed:
            async with self._db.unscoped_session() as audit_db:
                await _prepare_audit_rls(audit_db, tenant_ctx.tenant_id)
                _audit(
                    audit_db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    membership_id=identity.membership_id,
                    action="authz.denied",
                    outcome="denied",
                    resource_type="department",
                    resource_id=str(department_id),
                    reason=dec.reason,
                )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="DEPARTMENT_ACCESS_DENIED",
                title="Department Access Denied",
                detail=dec.reason,
            )

        async with self._db.tenant_session(tenant_ctx) as db:
            dept = (
                await db.execute(
                    select(Department).where(
                        Department.tenant_id == tenant_ctx.tenant_id,
                        Department.id == department_id,
                    )
                )
            ).scalar_one_or_none()
            if dept is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="DEPARTMENT_NOT_FOUND",
                    title="Department Not Found",
                    detail="Department not found in this university.",
                )
            return DepartmentItem(
                id=dept.id,
                tenant_id=dept.tenant_id,
                code=dept.code,
                name=dept.name,
                status=dept.status,
            )

    async def create_department(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: DepartmentCreateRequest,
    ) -> DepartmentItem:
        # Must hold INSTITUTION-level department.manage to create a new department
        if not any(b.scope_type == PermissionScope.INSTITUTION for b in identity.roles):
            async with self._db.unscoped_session() as audit_db:
                await _prepare_audit_rls(audit_db, tenant_ctx.tenant_id)
                _audit(
                    audit_db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    membership_id=identity.membership_id,
                    action="authz.denied",
                    outcome="denied",
                    resource_type="department",
                    reason="Institution scope required to create new departments.",
                )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="INSTITUTION_SCOPE_REQUIRED",
                title="Institution Scope Required",
                detail=(
                    "Department creation requires institution-level department.manage authority."
                ),
            )

        code = payload.code.strip().upper()
        name = " ".join(payload.name.split())
        async with self._db.tenant_session(tenant_ctx) as db:
            dept = Department(
                tenant_id=tenant_ctx.tenant_id,
                code=code,
                name=name,
                status="active",
            )
            db.add(dept)
            try:
                await db.flush()
            except IntegrityError as exc:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="DEPARTMENT_CODE_EXISTS",
                    title="Duplicate Department Code",
                    detail="A department with this code already exists in this university.",
                ) from exc
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="department.created",
                outcome="success",
                resource_type="department",
                resource_id=str(dept.id),
                reason=code,
            )
            return DepartmentItem(
                id=dept.id,
                tenant_id=dept.tenant_id,
                code=dept.code,
                name=dept.name,
                status=dept.status,
            )

    async def list_tenant_audit_events(
        self,
        *,
        tenant_ctx: TenantContext,
        limit: int = 50,
    ) -> list[AuthzAuditEventItem]:
        async with self._db.tenant_session(tenant_ctx) as db:
            rows = (
                (
                    await db.execute(
                        select(AuthzAuditEvent)
                        .where(AuthzAuditEvent.tenant_id == tenant_ctx.tenant_id)
                        .order_by(AuthzAuditEvent.occurred_at.desc())
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )
            return [
                AuthzAuditEventItem(
                    id=r.id,
                    tenant_id=r.tenant_id,
                    actor_user_id=r.actor_user_id,
                    target_user_id=r.target_user_id,
                    membership_id=r.membership_id,
                    action=r.action,
                    outcome=r.outcome,
                    resource_type=r.resource_type,
                    resource_id=r.resource_id,
                    reason=r.reason,
                    correlation_id=r.correlation_id,
                    occurred_at=r.occurred_at,
                )
                for r in rows
            ]

    async def list_platform_tenants(self) -> list[PlatformTenantItem]:
        async with self._db.unscoped_session() as db:
            tenants = (await db.execute(select(Tenant).order_by(Tenant.name.asc()))).scalars().all()
            return [
                PlatformTenantItem(
                    id=t.id,
                    slug=t.slug,
                    name=t.name,
                    country_code=t.country_code,
                    status=t.status,
                )
                for t in tenants
            ]

    async def list_platform_audit_events(self, *, limit: int = 50) -> list[AuthzAuditEventItem]:
        async with self._db.platform_audit_session() as db:
            rows = (
                (
                    await db.execute(
                        select(AuthzAuditEvent)
                        .where(AuthzAuditEvent.tenant_id.is_(None))
                        .order_by(AuthzAuditEvent.occurred_at.desc())
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )
            return [
                AuthzAuditEventItem(
                    id=r.id,
                    tenant_id=r.tenant_id,
                    actor_user_id=r.actor_user_id,
                    target_user_id=r.target_user_id,
                    membership_id=r.membership_id,
                    action=r.action,
                    outcome=r.outcome,
                    resource_type=r.resource_type,
                    resource_id=r.resource_id,
                    reason=r.reason,
                    correlation_id=r.correlation_id,
                    occurred_at=r.occurred_at,
                )
                for r in rows
            ]
