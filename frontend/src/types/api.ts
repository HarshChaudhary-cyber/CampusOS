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

export interface AuthUserResponse {
  id: string;
  email: string;
  full_name: string;
  status: string;
  email_verified: boolean;
  active_session_id: string | null;
  tenant_id: null;
  membership_status: string;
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
