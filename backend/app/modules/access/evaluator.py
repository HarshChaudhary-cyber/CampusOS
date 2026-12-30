from dataclasses import dataclass
from uuid import UUID

from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity
from app.modules.access.catalog import ROLE_PERMISSION_MATRIX

ROLE_PERMISSIONS_LOOKUP: dict[RoleKey, frozenset[str]] = {
    role_key: frozenset(perms) for role_key, perms in ROLE_PERMISSION_MATRIX.items()
}


@dataclass(frozen=True, slots=True)
class ResourceTarget:
    """
    Describes the authorization target resource evaluated against a user's
    verified institutional context and scoped role bindings.
    """

    tenant_id: UUID | None = None
    department_id: UUID | None = None
    course_id: UUID | None = None
    course_department_id: UUID | None = None
    owner_user_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class AuthorizationDecision:
    allowed: bool
    reason: str
    matched_binding: RoleBinding | None = None


@dataclass(frozen=True, slots=True)
class InstitutionalScopeFilter:
    """
    SQL pushdown scope descriptor derived from `evaluate_institutional_authorization` rules.
    """

    has_access: bool
    institution_wide: bool
    department_ids: frozenset[UUID] = frozenset()
    course_ids: frozenset[UUID] = frozenset()


def resolve_institutional_scope_filter(
    *,
    identity: UserIdentity,
    permission: str,
    role_permissions_map: dict[RoleKey, frozenset[str]] | None = None,
) -> InstitutionalScopeFilter:
    """
    Resolves the SQL query filter boundary matching the exact scope rules of
    `evaluate_institutional_authorization`, eliminating Python-side filtering.
    """
    if identity.tenant_id is None or identity.membership_status != "active":
        return InstitutionalScopeFilter(has_access=False, institution_wide=False)

    perm_lookup = role_permissions_map or ROLE_PERMISSIONS_LOOKUP
    dept_ids: set[UUID] = set()
    course_ids: set[UUID] = set()

    for binding in identity.roles:
        if binding.scope_type == PermissionScope.PLATFORM:
            continue

        granted_perms = perm_lookup.get(binding.role, frozenset())
        if permission not in granted_perms:
            continue

        if binding.scope_type == PermissionScope.INSTITUTION:
            return InstitutionalScopeFilter(has_access=True, institution_wide=True)

        if binding.scope_type == PermissionScope.DEPARTMENT:
            if permission in (
                "institution.view",
                "academic.structure.view",
                "admissions.cycle.view",
                "exams.cycle.view",
                "facilities.campus.view",
                "facilities.building.view",
                "facilities.maintenance.create",
                "placement.employer.view",
                "comms.announcement.view",
                "comms.notification.self",
                "analytics.self.view",
            ):
                return InstitutionalScopeFilter(has_access=True, institution_wide=True)
            if binding.scope_id is not None:
                dept_ids.add(binding.scope_id)
            continue

        if binding.scope_type == PermissionScope.COURSE:
            if permission in (
                "institution.view",
                "academic.structure.view",
                "exams.cycle.view",
                "placement.opportunity.view",
                "placement.drive.view",
                "student_service.category.view",
                "comms.announcement.view",
                "comms.notification.self",
                "analytics.self.view",
                "workflow.task.view",
            ):
                return InstitutionalScopeFilter(has_access=True, institution_wide=True)
            if binding.scope_id is not None:
                course_ids.add(binding.scope_id)
            continue

        if binding.scope_type == PermissionScope.SELF:
            if permission in (
                "institution.view",
                "facilities.campus.view",
                "facilities.building.view",
                "facilities.room.view",
                "facilities.maintenance.create",
                "placement.self.view",
                "placement.self.apply",
                "student_service.category.view",
                "student_service.self.view",
                "student_service.self.create",
                "student_service.self.update",
                "comms.announcement.view",
                "comms.notification.self",
                "analytics.self.view",
            ):
                return InstitutionalScopeFilter(has_access=True, institution_wide=True)
            continue

    if not dept_ids and not course_ids:
        return InstitutionalScopeFilter(has_access=False, institution_wide=False)

    return InstitutionalScopeFilter(
        has_access=True,
        institution_wide=False,
        department_ids=frozenset(dept_ids),
        course_ids=frozenset(course_ids),
    )


def evaluate_institutional_authorization(
    *,
    identity: UserIdentity,
    permission: str,
    target: ResourceTarget | None = None,
    role_permissions_map: dict[RoleKey, frozenset[str]] | None = None,
) -> AuthorizationDecision:
    """
    Deny-by-default scope-aware evaluator for institutional operations.

    Evaluates `(User, Membership, Role, Permission, Scope, Resource)` per individual
    RoleBinding so higher permissions from one role never combine with a broader scope
    from an unrelated role, and platform roles never grant tenant access.
    """
    if identity.tenant_id is None or identity.membership_status != "active":
        return AuthorizationDecision(
            allowed=False,
            reason="Active institutional membership context is required.",
        )

    resolved_target = target or ResourceTarget(tenant_id=identity.tenant_id)
    target_tenant = resolved_target.tenant_id or identity.tenant_id
    if target_tenant != identity.tenant_id:
        return AuthorizationDecision(
            allowed=False,
            reason="Cross-tenant resource access is denied.",
        )

    perm_lookup = role_permissions_map or ROLE_PERMISSIONS_LOOKUP

    for binding in identity.roles:
        if binding.scope_type == PermissionScope.PLATFORM:
            continue

        granted_perms = perm_lookup.get(binding.role, frozenset())
        if permission not in granted_perms:
            continue

        if binding.scope_type == PermissionScope.INSTITUTION:
            if permission == "student.self.view" and (
                resolved_target.owner_user_id is not None
                and resolved_target.owner_user_id != identity.user_id
            ):
                continue
            return AuthorizationDecision(
                allowed=True,
                reason=f"Authorized via {binding.role} at INSTITUTION scope.",
                matched_binding=binding,
            )

        if binding.scope_type == PermissionScope.DEPARTMENT:
            if permission in (
                "institution.view",
                "academic.structure.view",
                "admissions.cycle.view",
                "exams.cycle.view",
                "facilities.campus.view",
                "facilities.building.view",
                "facilities.maintenance.create",
                "placement.employer.view",
                "comms.announcement.view",
                "comms.notification.self",
                "analytics.self.view",
            ):
                return AuthorizationDecision(
                    allowed=True,
                    reason=f"Authorized institutional view via {binding.role} (DEPARTMENT scope).",
                    matched_binding=binding,
                )
            if (
                permission
                in (
                    "placement.opportunity.view",
                    "placement.drive.view",
                    "student_service.category.view",
                )
                and resolved_target.department_id is None
            ):
                return AuthorizationDecision(
                    allowed=True,
                    reason=(
                        f"Authorized scoped catalog view via {binding.role} (DEPARTMENT scope)."
                    ),
                    matched_binding=binding,
                )
            if binding.scope_id is not None and (
                resolved_target.department_id == binding.scope_id
                or resolved_target.course_department_id == binding.scope_id
            ):
                return AuthorizationDecision(
                    allowed=True,
                    reason=f"Authorized via {binding.role} for assigned department.",
                    matched_binding=binding,
                )
            continue

        if binding.scope_type == PermissionScope.COURSE:
            if permission in (
                "institution.view",
                "academic.structure.view",
                "exams.cycle.view",
                "placement.opportunity.view",
                "placement.drive.view",
                "student_service.category.view",
                "comms.announcement.view",
                "comms.notification.self",
                "analytics.self.view",
                "workflow.task.view",
            ):
                return AuthorizationDecision(
                    allowed=True,
                    reason=f"Authorized institutional view via {binding.role} (COURSE scope).",
                    matched_binding=binding,
                )
            if (
                binding.scope_id is not None
                and resolved_target.course_id is not None
                and resolved_target.course_id == binding.scope_id
            ):
                return AuthorizationDecision(
                    allowed=True,
                    reason=f"Authorized via {binding.role} for assigned course.",
                    matched_binding=binding,
                )
            continue

        if binding.scope_type == PermissionScope.SELF:
            if (
                permission
                in (
                    "institution.view",
                    "facilities.campus.view",
                    "facilities.building.view",
                    "facilities.room.view",
                    "facilities.maintenance.create",
                    "placement.self.view",
                    "placement.self.apply",
                    "student_service.category.view",
                    "student_service.self.view",
                    "student_service.self.create",
                    "student_service.self.update",
                )
                and resolved_target.owner_user_id is None
            ):
                return AuthorizationDecision(
                    allowed=True,
                    reason=f"Authorized institutional view via {binding.role} (SELF scope).",
                    matched_binding=binding,
                )
            if (
                resolved_target.owner_user_id is not None
                and resolved_target.owner_user_id == identity.user_id
            ):
                return AuthorizationDecision(
                    allowed=True,
                    reason=f"Authorized via {binding.role} for own resource.",
                    matched_binding=binding,
                )
            continue

    return AuthorizationDecision(
        allowed=False,
        reason=f"Missing required permission '{permission}' for the target scope.",
    )


def evaluate_platform_authorization(
    *,
    identity: UserIdentity,
    permission: str,
) -> AuthorizationDecision:
    """
    Deny-by-default evaluator strictly for platform-level operations.

    Institutional roles (`identity.roles`) never grant platform privileges.
    """
    if permission in identity.platform_permissions and RoleKey.PLATFORM_SUPER_ADMIN in (
        identity.platform_roles
    ):
        return AuthorizationDecision(
            allowed=True,
            reason="Authorized via platform_super_admin role.",
            matched_binding=RoleBinding(
                role=RoleKey.PLATFORM_SUPER_ADMIN,
                scope_type=PermissionScope.PLATFORM,
                scope_id=None,
            ),
        )
    return AuthorizationDecision(
        allowed=False,
        reason=f"Platform super-admin permission '{permission}' is required.",
    )
