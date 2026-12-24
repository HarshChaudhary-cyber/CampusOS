from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import status

from app.core.errors import CampusOSError


class RoleKey(StrEnum):
    """Canonical 18 CampusOS roles defined in USER_ROLES_AND_PERMISSIONS.md."""

    PLATFORM_SUPER_ADMIN = "platform_super_admin"
    UNIVERSITY_ADMIN = "university_admin"
    REGISTRAR = "registrar"
    DEPARTMENT_HEAD = "department_head"
    FACULTY = "faculty"
    EXAM_CONTROLLER = "exam_controller"
    FINANCE_STAFF = "finance_staff"
    HR_STAFF = "hr_staff"
    PLACEMENT_STAFF = "placement_staff"
    STUDENT = "student"
    PARENT_GUARDIAN = "parent_guardian"
    LIBRARIAN = "librarian"
    HOSTEL_WARDEN = "hostel_warden"
    TRANSPORT_ADMIN = "transport_admin"
    LAB_MANAGER = "lab_manager"
    RESEARCH_COORDINATOR = "research_coordinator"
    STUDENT_SUPPORT_STAFF = "student_support_staff"
    MAINTENANCE_STAFF = "maintenance_staff"


class PermissionScope(StrEnum):
    """Hierarchical permission scopes enforced by the backend policy engine."""

    PLATFORM = "PLATFORM"
    INSTITUTION = "INSTITUTION"
    CAMPUS = "CAMPUS"
    DEPARTMENT = "DEPARTMENT"
    PROGRAM = "PROGRAM"
    COURSE = "COURSE"
    SECTION = "SECTION"
    SELF = "SELF"
    ASSIGNED = "ASSIGNED"


class PermissionAction(StrEnum):
    VIEW = "view"
    CREATE = "create"
    EDIT = "edit"
    APPROVE = "approve"
    DELETE = "delete"


PRIVILEGED_MFA_ROLES: frozenset[RoleKey] = frozenset(
    {
        RoleKey.PLATFORM_SUPER_ADMIN,
        RoleKey.UNIVERSITY_ADMIN,
        RoleKey.REGISTRAR,
        RoleKey.EXAM_CONTROLLER,
        RoleKey.FINANCE_STAFF,
    }
)


@dataclass(frozen=True, slots=True)
class RoleBinding:
    role: RoleKey
    scope_type: PermissionScope
    scope_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class UserIdentity:
    """Verified user identity abstraction (never instantiated from unverified client payloads)."""

    user_id: UUID
    tenant_id: UUID | None
    email: str
    roles: tuple[RoleBinding, ...]
    mfa_verified: bool = False
    membership_id: UUID | None = None
    membership_status: str = "none_assigned"
    permissions: frozenset[str] = frozenset()
    platform_roles: tuple[RoleKey, ...] = ()
    platform_permissions: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class SessionDescriptor:
    """Server-tracked session boundary supporting rotation and instant revocation."""

    session_id: UUID
    user_id: UUID
    tenant_id: UUID | None
    revoked: bool = False


class Argon2PasswordService:
    """Argon2id password hashing utility ready for future local authentication."""

    def __init__(self) -> None:
        self._hasher = PasswordHasher()

    def hash_password(self, plain_password: str) -> str:
        if len(plain_password) < 12:
            raise ValueError("Password must be at least 12 characters.")
        return self._hasher.hash(plain_password)

    def verify_password(self, plain_password: str, password_hash: str) -> bool:
        try:
            return self._hasher.verify(password_hash, plain_password)
        except VerifyMismatchError:
            return False


class AuthenticationBoundary(Protocol):
    """Authentication service boundary (OIDC + Argon2id implemented in dedicated milestone)."""

    async def authenticate_session(self, session_token: str) -> UserIdentity: ...


class AuthorizationBoundary(Protocol):
    """Authorization policy boundary evaluating tenant, role, scope, and action."""

    async def authorize(
        self,
        *,
        identity: UserIdentity,
        module: str,
        resource: str,
        action: PermissionAction,
        target_tenant_id: UUID,
        target_scope_id: UUID | None = None,
    ) -> None: ...


def require_authenticated_identity(identity: UserIdentity | None) -> UserIdentity:
    """
    Fail-closed guard ensuring no unauthenticated request or demo flag grants access.
    """
    if identity is None:
        raise CampusOSError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="AUTHENTICATION_REQUIRED",
            title="Authentication Required",
            detail="Full authentication is not enabled in this foundation milestone.",
            error_type="https://campusos.in/errors/authentication-required",
        )
    return identity
