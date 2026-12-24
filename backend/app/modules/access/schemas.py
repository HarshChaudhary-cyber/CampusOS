from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RoleCatalogItem(BaseModel):
    id: UUID
    key: str
    name: str
    scope_category: str
    max_scope: str
    description: str
    permissions: list[str]


class RoleCatalogResponse(BaseModel):
    items: list[RoleCatalogItem]


class MembershipRoleBindingItem(BaseModel):
    assignment_id: UUID
    role_key: str
    role_name: str
    scope_type: str
    scope_id: UUID | None
    assigned_at: datetime


class UserMembershipSummary(BaseModel):
    membership_id: UUID
    tenant_id: UUID
    tenant_slug: str
    tenant_name: str
    status: str
    starts_at: datetime | None
    ends_at: datetime | None
    is_active_context: bool


class UserMembershipListResponse(BaseModel):
    items: list[UserMembershipSummary]


class TenantMemberSummary(BaseModel):
    membership_id: UUID
    user_id: UUID
    email: str
    full_name: str
    status: str
    starts_at: datetime | None
    ends_at: datetime | None
    approved_at: datetime | None
    suspended_at: datetime | None
    revoked_at: datetime | None
    status_reason: str | None
    roles: list[MembershipRoleBindingItem]


class TenantMembersListResponse(BaseModel):
    tenant_id: UUID
    items: list[TenantMemberSummary]


class SelectContextRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    membership_id: UUID


class ActiveContextResponse(BaseModel):
    tenant_id: UUID | None
    tenant_slug: str | None
    tenant_name: str | None
    membership_id: UUID | None
    membership_status: str
    roles: list[MembershipRoleBindingItem]
    effective_permissions: list[str]
    platform_roles: list[str]
    platform_permissions: list[str]


class CreateInvitationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=5, max_length=320)
    role_key: str = Field(min_length=2, max_length=64)
    scope_type: Literal["INSTITUTION", "DEPARTMENT", "COURSE", "SELF"] = "INSTITUTION"
    scope_id: UUID | None = None
    expires_in_hours: int = Field(default=72, ge=1, le=720)


class InvitationCreatedResponse(BaseModel):
    invitation_id: UUID
    tenant_id: UUID
    invited_email: str
    role_key: str
    scope_type: str
    scope_id: UUID | None
    expires_at: datetime
    # Development delivery convenience only; outbound email delivery requires an email provider.
    invitation_token_dev_preview: str | None = None
    delivery_status: str


class AcceptInvitationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=16, max_length=256)


class AcceptInvitationResponse(BaseModel):
    membership_id: UUID
    tenant_id: UUID
    tenant_slug: str
    tenant_name: str
    status: str


class MembershipStatusUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=255)


class AssignRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_key: str = Field(min_length=2, max_length=64)
    scope_type: Literal["INSTITUTION", "DEPARTMENT", "COURSE", "SELF"] = "INSTITUTION"
    scope_id: UUID | None = None


class DepartmentCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=2, max_length=32)
    name: str = Field(min_length=2, max_length=200)


class DepartmentItem(BaseModel):
    id: UUID
    tenant_id: UUID
    code: str
    name: str
    status: str


class DepartmentListResponse(BaseModel):
    tenant_id: UUID
    items: list[DepartmentItem]


class AuthzCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    permission: str = Field(min_length=3, max_length=120)
    department_id: UUID | None = None
    course_id: UUID | None = None
    course_department_id: UUID | None = None
    owner_user_id: UUID | None = None


class AuthzCheckResponse(BaseModel):
    allowed: bool
    permission: str
    reason: str


class AuthzAuditEventItem(BaseModel):
    id: UUID
    tenant_id: UUID | None
    actor_user_id: UUID | None
    target_user_id: UUID | None
    membership_id: UUID | None
    action: str
    outcome: str
    resource_type: str | None
    resource_id: str | None
    reason: str | None
    correlation_id: str
    occurred_at: datetime


class AuthzAuditListResponse(BaseModel):
    items: list[AuthzAuditEventItem]


class PlatformTenantItem(BaseModel):
    id: UUID
    slug: str
    name: str
    country_code: str
    status: str


class PlatformTenantListResponse(BaseModel):
    items: list[PlatformTenantItem]
