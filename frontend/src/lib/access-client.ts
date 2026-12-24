import { apiRequest } from "@/lib/auth-client";
import {
  AcceptInvitationResponse,
  ActiveContextResponse,
  AuthStatusMessage,
  AuthzAuditEventItem,
  DepartmentItem,
  InvitationCreatedResponse,
  MembershipRoleBindingItem,
  RoleCatalogItem,
  TenantMemberSummary,
  UserMembershipSummary,
} from "@/types/api";

export async function fetchMyMemberships(): Promise<UserMembershipSummary[]> {
  const data = await apiRequest<{ items: UserMembershipSummary[] }>("/memberships");
  return data.items;
}

export async function fetchActiveContext(): Promise<ActiveContextResponse> {
  return apiRequest<ActiveContextResponse>("/memberships/context");
}

export async function selectInstitutionalContext(
  membershipId: string
): Promise<ActiveContextResponse> {
  return apiRequest<ActiveContextResponse>("/memberships/select-context", {
    method: "POST",
    body: { membership_id: membershipId },
    requireCsrf: true,
  });
}

export async function clearInstitutionalContext(): Promise<AuthStatusMessage> {
  return apiRequest<AuthStatusMessage>("/memberships/clear-context", {
    method: "POST",
    requireCsrf: true,
  });
}

export async function acceptInvitationToken(token: string): Promise<AcceptInvitationResponse> {
  return apiRequest<AcceptInvitationResponse>("/memberships/invitations/accept", {
    method: "POST",
    body: { token },
    requireCsrf: true,
  });
}

export async function createInvitation(payload: {
  email: string;
  role_key: string;
  scope_type: "INSTITUTION" | "DEPARTMENT" | "COURSE" | "SELF";
  scope_id?: string | null;
  expires_in_hours?: number;
}): Promise<InvitationCreatedResponse> {
  return apiRequest<InvitationCreatedResponse>("/memberships/invitations", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function fetchTenantMembers(): Promise<TenantMemberSummary[]> {
  const data = await apiRequest<{ items: TenantMemberSummary[] }>("/tenants/current/memberships");
  return data.items;
}

export async function approveTenantMember(
  membershipId: string,
  reason?: string
): Promise<TenantMemberSummary> {
  return apiRequest<TenantMemberSummary>(
    `/tenants/current/memberships/${encodeURIComponent(membershipId)}/approve`,
    { method: "POST", body: { reason: reason ?? null }, requireCsrf: true }
  );
}

export async function suspendTenantMember(
  membershipId: string,
  reason?: string
): Promise<TenantMemberSummary> {
  return apiRequest<TenantMemberSummary>(
    `/tenants/current/memberships/${encodeURIComponent(membershipId)}/suspend`,
    { method: "POST", body: { reason: reason ?? null }, requireCsrf: true }
  );
}

export async function revokeTenantMember(
  membershipId: string,
  reason?: string
): Promise<TenantMemberSummary> {
  return apiRequest<TenantMemberSummary>(
    `/tenants/current/memberships/${encodeURIComponent(membershipId)}/revoke`,
    { method: "POST", body: { reason: reason ?? null }, requireCsrf: true }
  );
}

export async function fetchRoleCatalog(): Promise<RoleCatalogItem[]> {
  const data = await apiRequest<{ items: RoleCatalogItem[] }>("/roles");
  return data.items;
}

export async function assignRoleToMember(
  membershipId: string,
  payload: {
    role_key: string;
    scope_type: "INSTITUTION" | "DEPARTMENT" | "COURSE" | "SELF";
    scope_id?: string | null;
  }
): Promise<MembershipRoleBindingItem> {
  return apiRequest<MembershipRoleBindingItem>(
    `/tenants/current/memberships/${encodeURIComponent(membershipId)}/roles`,
    { method: "POST", body: payload, requireCsrf: true }
  );
}

export async function revokeRoleBinding(assignmentId: string): Promise<AuthStatusMessage> {
  return apiRequest<AuthStatusMessage>(
    `/tenants/current/role-assignments/${encodeURIComponent(assignmentId)}`,
    { method: "DELETE", requireCsrf: true }
  );
}

export async function fetchDepartments(): Promise<DepartmentItem[]> {
  const data = await apiRequest<{ items: DepartmentItem[] }>("/departments");
  return data.items;
}

export async function createDepartment(payload: {
  code: string;
  name: string;
}): Promise<DepartmentItem> {
  return apiRequest<DepartmentItem>("/departments", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function fetchTenantAuditEvents(): Promise<AuthzAuditEventItem[]> {
  const data = await apiRequest<{ items: AuthzAuditEventItem[] }>("/tenants/current/audit-events");
  return data.items;
}
