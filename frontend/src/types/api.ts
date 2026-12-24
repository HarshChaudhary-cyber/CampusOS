export interface HealthResponse {
  status: string;
  service: string;
  version: string;
  environment: string;
}

export interface DependencyCheck {
  status: string;
  detail: string;
}

export interface ReadinessResponse {
  status: string;
  checks: Record<string, DependencyCheck>;
}

export interface ApiProbeState {
  state: "loading" | "connected" | "degraded" | "unreachable";
  health: HealthResponse | null;
  readiness: ReadinessResponse | null;
  errorMessage: string | null;
}

export interface OidcProviderSummary {
  id: string;
  name: string;
  status: string;
}

export interface AuthPolicyResponse {
  allow_self_registration: boolean;
  require_email_verification: boolean;
  oidc_configured: boolean;
  oidc_providers: OidcProviderSummary[];
}

export interface ActiveRoleDescriptor {
  role_key: string;
  scope_type: string;
  scope_id: string | null;
}

export interface AuthUserResponse {
  id: string;
  email: string;
  full_name: string;
  status: string;
  email_verified: boolean;
  active_session_id: string | null;
  tenant_id: string | null;
  tenant_slug: string | null;
  tenant_name: string | null;
  active_membership_id: string | null;
  membership_status: string;
  active_roles: ActiveRoleDescriptor[];
  effective_permissions: string[];
  platform_roles: string[];
  platform_permissions: string[];
}

export interface UserMembershipSummary {
  membership_id: string;
  tenant_id: string;
  tenant_slug: string;
  tenant_name: string;
  status: string;
  starts_at: string | null;
  ends_at: string | null;
  is_active_context: boolean;
}

export interface MembershipRoleBindingItem {
  assignment_id: string;
  role_key: string;
  role_name: string;
  scope_type: string;
  scope_id: string | null;
  assigned_at: string;
}

export interface ActiveContextResponse {
  tenant_id: string | null;
  tenant_slug: string | null;
  tenant_name: string | null;
  membership_id: string | null;
  membership_status: string;
  roles: MembershipRoleBindingItem[];
  effective_permissions: string[];
  platform_roles: string[];
  platform_permissions: string[];
}

export interface TenantMemberSummary {
  membership_id: string;
  user_id: string;
  email: string;
  full_name: string;
  status: string;
  starts_at: string | null;
  ends_at: string | null;
  approved_at: string | null;
  suspended_at: string | null;
  revoked_at: string | null;
  status_reason: string | null;
  roles: MembershipRoleBindingItem[];
}

export interface InvitationCreatedResponse {
  invitation_id: string;
  tenant_id: string;
  invited_email: string;
  role_key: string;
  scope_type: string;
  scope_id: string | null;
  expires_at: string;
  invitation_token_dev_preview: string | null;
  delivery_status: string;
}

export interface AcceptInvitationResponse {
  membership_id: string;
  tenant_id: string;
  tenant_slug: string;
  tenant_name: string;
  status: string;
}

export interface RoleCatalogItem {
  id: string;
  key: string;
  name: string;
  scope_category: string;
  max_scope: string;
  description: string;
  permissions: string[];
}

export interface DepartmentItem {
  id: string;
  tenant_id: string;
  code: string;
  name: string;
  status: string;
}

export interface AuthzAuditEventItem {
  id: string;
  tenant_id: string | null;
  actor_user_id: string | null;
  target_user_id: string | null;
  membership_id: string | null;
  action: string;
  outcome: string;
  resource_type: string | null;
  resource_id: string | null;
  reason: string | null;
  correlation_id: string;
  occurred_at: string;
}

export interface SessionSummary {
  id: string;
  created_at: string;
  last_seen_at: string;
  expires_at: string;
  ip_prefix: string | null;
  user_agent_summary: string | null;
  is_current: boolean;
}

export interface SessionsListResponse {
  items: SessionSummary[];
}

export interface AuthStatusMessage {
  status: string;
  detail: string;
}

export interface LoginPayload {
  email: string;
  password: string;
}

export interface RegisterPayload {
  email: string;
  full_name: string;
  password: string;
}

export interface ChangePasswordPayload {
  current_password: string;
  new_password: string;
}
