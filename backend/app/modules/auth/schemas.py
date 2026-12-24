from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RegisterRequest(BaseModel):
    """Controlled registration payload (`extra='forbid'` rejects role/tenant injection)."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=5, max_length=320)
    full_name: str = Field(min_length=2, max_length=200)
    password: str = Field(min_length=12, max_length=128)


class LoginRequest(BaseModel):
    """Email and password login payload."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=128)


class ChangePasswordRequest(BaseModel):
    """Authenticated password rotation payload."""

    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=12, max_length=128)


class ActiveRoleDescriptor(BaseModel):
    """Sanitized active scoped role attached to the verified institutional context."""

    role_key: str
    scope_type: str
    scope_id: UUID | None = None


class AuthUserResponse(BaseModel):
    """Sanitized authenticated user response (never exposes hashes or internal secrets)."""

    id: UUID
    email: str
    full_name: str
    status: str
    email_verified: bool
    active_session_id: UUID
    tenant_id: UUID | None = None
    tenant_slug: str | None = None
    tenant_name: str | None = None
    active_membership_id: UUID | None = None
    membership_status: str = "none_assigned"
    active_roles: list[ActiveRoleDescriptor] = []
    effective_permissions: list[str] = []
    platform_roles: list[str] = []
    platform_permissions: list[str] = []


class SessionSummaryResponse(BaseModel):
    """Sanitized active/revoked session summary (never exposes token hashes)."""

    id: UUID
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    idle_expires_at: datetime
    revoked_at: datetime | None
    revocation_reason: str | None
    user_agent_summary: str | None
    is_current: bool


class AuthSessionsListResponse(BaseModel):
    items: list[SessionSummaryResponse]


class AuthStatusMessage(BaseModel):
    status: str
    detail: str


class OidcProviderDescriptor(BaseModel):
    id: str
    name: str
    status: str


class AuthPolicyResponse(BaseModel):
    allow_self_registration: bool
    require_email_verification: bool
    oidc_configured: bool
    oidc_providers: list[OidcProviderDescriptor]
