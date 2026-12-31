import { AuthApiError, apiRequest } from "@/lib/auth-client";
import {
  AnalyticsDashboardResponse,
  AnnouncementAudienceScope,
  AnnouncementCategory,
  AnnouncementItem,
  AnnouncementPriority,
  AnnouncementStatus,
  AudienceTargetType,
  CommsWorkflowAuditEventItem,
  CwfContextOptionsResponse,
  NotificationCategory,
  NotificationDigestMode,
  NotificationItem,
  NotificationListResponse,
  NotificationPreferenceResponse,
  NotificationStatus,
  PaginatedResponse,
  WorkflowAssignmentType,
  WorkflowDefinitionItem,
  WorkflowDomain,
  WorkflowEntityType,
  WorkflowInstanceItem,
  WorkflowInstanceStatus,
  WorkflowTaskItem,
  WorkflowTaskStatus,
} from "@/types/api";

function buildQuery(params: Record<string, string | number | boolean | undefined | null>): string {
  const sp = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && String(v).trim() !== "") {
      sp.set(k, String(v));
    }
  });
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

export function formatCommsApiError(err: unknown, fallback: string): string {
  if (err instanceof AuthApiError) {
    return `${err.message} (${err.code})`;
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return fallback;
}

export async function fetchCwfContextOptions(): Promise<CwfContextOptionsResponse> {
  return apiRequest<CwfContextOptionsResponse>("/comms-workflows/context-options", {
    method: "GET",
  });
}

// --- Announcements ---

export async function fetchAnnouncements(params?: {
  status?: AnnouncementStatus | "";
  category?: AnnouncementCategory | "";
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<AnnouncementItem>> {
  const qs = buildQuery({
    status: params?.status || undefined,
    category: params?.category || undefined,
    limit: params?.limit,
    offset: params?.offset,
  });
  return apiRequest<PaginatedResponse<AnnouncementItem>>(
    `/comms-workflows/announcements${qs}`,
    { method: "GET" }
  );
}

export async function createAnnouncement(payload: {
  title: string;
  summary?: string | null;
  body: string;
  internal_notes?: string | null;
  category: AnnouncementCategory;
  priority: AnnouncementPriority;
  audience_scope: AnnouncementAudienceScope;
  department_id?: string | null;
  program_id?: string | null;
  requires_approval?: boolean;
  requires_acknowledgement?: boolean;
  is_mandatory?: boolean;
  audiences?: Array<{
    target_type: AudienceTargetType;
    department_id?: string | null;
    role_key?: string | null;
    program_id?: string | null;
  }>;
}): Promise<AnnouncementItem> {
  return apiRequest<AnnouncementItem>("/comms-workflows/announcements", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function submitAnnouncement(
  announcementId: string,
  comment?: string | null
): Promise<AnnouncementItem> {
  return apiRequest<AnnouncementItem>(`/comms-workflows/announcements/${announcementId}/submit`, {
    method: "POST",
    body: { comment: comment || null },
    requireCsrf: true,
  });
}

export async function decideAnnouncement(
  announcementId: string,
  decision: "approved" | "rejected",
  reviewerComments?: string | null
): Promise<AnnouncementItem> {
  return apiRequest<AnnouncementItem>(`/comms-workflows/announcements/${announcementId}/decide`, {
    method: "POST",
    body: {
      decision,
      reviewer_comments: reviewerComments || null,
    },
    requireCsrf: true,
  });
}

export async function publishAnnouncement(
  announcementId: string,
  payload?: { publish_at?: string | null; dispatch_notifications?: boolean }
): Promise<AnnouncementItem> {
  return apiRequest<AnnouncementItem>(
    `/comms-workflows/announcements/${announcementId}/publish`,
    {
      method: "POST",
      body: payload ?? { dispatch_notifications: true },
      requireCsrf: true,
    }
  );
}

export async function archiveAnnouncement(
  announcementId: string,
  reason?: string | null
): Promise<AnnouncementItem> {
  return apiRequest<AnnouncementItem>(
    `/comms-workflows/announcements/${announcementId}/archive`,
    {
      method: "POST",
      body: { reason: reason || null },
      requireCsrf: true,
    }
  );
}

export async function acknowledgeAnnouncement(
  announcementId: string,
  acknowledgementNote?: string | null
): Promise<AnnouncementItem> {
  return apiRequest<AnnouncementItem>(
    `/comms-workflows/announcements/${announcementId}/acknowledge`,
    {
      method: "POST",
      body: { acknowledgement_note: acknowledgementNote || null },
      requireCsrf: true,
    }
  );
}

// --- Notifications & Preferences ---

export async function fetchNotifications(params?: {
  status?: NotificationStatus | "";
  category?: NotificationCategory | "";
  limit?: number;
}): Promise<NotificationListResponse> {
  const qs = buildQuery({
    status: params?.status || undefined,
    category: params?.category || undefined,
    limit: params?.limit,
  });
  return apiRequest<NotificationListResponse>(`/comms-workflows/notifications${qs}`, {
    method: "GET",
  });
}

export async function markNotificationRead(notificationId: string): Promise<NotificationItem> {
  return apiRequest<NotificationItem>(`/comms-workflows/notifications/${notificationId}/read`, {
    method: "POST",
    body: {},
    requireCsrf: true,
  });
}

export async function markAllNotificationsRead(): Promise<{ updated_count: number }> {
  return apiRequest<{ updated_count: number }>("/comms-workflows/notifications/read-all", {
    method: "POST",
    body: {},
    requireCsrf: true,
  });
}

export async function fetchNotificationPreferences(): Promise<NotificationPreferenceResponse> {
  return apiRequest<NotificationPreferenceResponse>("/comms-workflows/notifications/preferences", {
    method: "GET",
  });
}

export async function updateNotificationPreferences(payload: {
  announcements_enabled?: boolean;
  workflow_tasks_enabled?: boolean;
  academics_exams_enabled?: boolean;
  finance_enabled?: boolean;
  placement_services_enabled?: boolean;
  digest_mode?: NotificationDigestMode;
}): Promise<NotificationPreferenceResponse> {
  return apiRequest<NotificationPreferenceResponse>("/comms-workflows/notifications/preferences", {
    method: "PUT",
    body: payload,
    requireCsrf: true,
  });
}

// --- Workflows ---

export async function fetchWorkflowDefinitions(): Promise<{
  items: WorkflowDefinitionItem[];
  total: number;
}> {
  return apiRequest<{ items: WorkflowDefinitionItem[]; total: number }>(
    "/comms-workflows/workflows/definitions",
    { method: "GET" }
  );
}

export async function createWorkflowDefinition(payload: {
  definition_key: string;
  name: string;
  description?: string | null;
  target_domain: WorkflowDomain;
  require_maker_checker: boolean;
  sla_hours: number;
  steps: Array<{
    step_order: number;
    step_key: string;
    name: string;
    assignment_type: WorkflowAssignmentType;
    assigned_role_key?: string | null;
    assigned_department_id?: string | null;
    assigned_user_id?: string | null;
    required_domain_permission?: string | null;
    allow_return_for_correction?: boolean;
  }>;
}): Promise<WorkflowDefinitionItem> {
  return apiRequest<WorkflowDefinitionItem>("/comms-workflows/workflows/definitions", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function activateWorkflowDefinition(
  definitionId: string
): Promise<WorkflowDefinitionItem> {
  return apiRequest<WorkflowDefinitionItem>(
    `/comms-workflows/workflows/definitions/${definitionId}/activate`,
    { method: "POST", body: {}, requireCsrf: true }
  );
}

export async function deprecateWorkflowDefinition(
  definitionId: string
): Promise<WorkflowDefinitionItem> {
  return apiRequest<WorkflowDefinitionItem>(
    `/comms-workflows/workflows/definitions/${definitionId}/deprecate`,
    { method: "POST", body: {}, requireCsrf: true }
  );
}

export async function fetchWorkflowTasks(params?: {
  status?: WorkflowTaskStatus | "";
  my_actionable_only?: boolean;
}): Promise<PaginatedResponse<WorkflowTaskItem>> {
  const qs = buildQuery({
    status: params?.status || undefined,
    my_actionable_only: params?.my_actionable_only,
  });
  return apiRequest<PaginatedResponse<WorkflowTaskItem>>(
    `/comms-workflows/workflows/tasks${qs}`,
    { method: "GET" }
  );
}

export async function fetchWorkflowInstances(params?: {
  status?: WorkflowInstanceStatus | "";
}): Promise<PaginatedResponse<WorkflowInstanceItem>> {
  const qs = buildQuery({ status: params?.status || undefined });
  return apiRequest<PaginatedResponse<WorkflowInstanceItem>>(
    `/comms-workflows/workflows/instances${qs}`,
    { method: "GET" }
  );
}

export async function startWorkflowInstance(payload: {
  definition_key?: string | null;
  target_domain: WorkflowDomain;
  entity_type: WorkflowEntityType;
  entity_id: string;
  department_id?: string | null;
  title: string;
  summary?: string | null;
  comment?: string | null;
}): Promise<WorkflowInstanceItem> {
  return apiRequest<WorkflowInstanceItem>("/comms-workflows/workflows/instances", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function actOnWorkflowTask(
  taskId: string,
  payload: {
    action: "approve" | "reject" | "return_for_correction";
    comment?: string | null;
    reason?: string | null;
  }
): Promise<WorkflowInstanceItem> {
  return apiRequest<WorkflowInstanceItem>(`/comms-workflows/workflows/tasks/${taskId}/act`, {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function resubmitWorkflowInstance(
  instanceId: string,
  comment?: string | null
): Promise<WorkflowInstanceItem> {
  return apiRequest<WorkflowInstanceItem>(
    `/comms-workflows/workflows/instances/${instanceId}/resubmit`,
    {
      method: "POST",
      body: { comment: comment || null },
      requireCsrf: true,
    }
  );
}

export async function cancelWorkflowInstance(
  instanceId: string,
  reason: string
): Promise<WorkflowInstanceItem> {
  return apiRequest<WorkflowInstanceItem>(
    `/comms-workflows/workflows/instances/${instanceId}/cancel`,
    {
      method: "POST",
      body: { reason },
      requireCsrf: true,
    }
  );
}

export async function escalateWorkflowTask(
  taskId: string,
  payload: { escalate_to_role_key: string; reason: string }
): Promise<WorkflowInstanceItem> {
  return apiRequest<WorkflowInstanceItem>(
    `/comms-workflows/workflows/tasks/${taskId}/escalate`,
    {
      method: "POST",
      body: payload,
      requireCsrf: true,
    }
  );
}

export async function reconcileWorkflowDomainAction(
  instanceId: string,
  payload: { action: "approve" | "reject"; comment?: string | null; reason?: string | null }
): Promise<WorkflowInstanceItem> {
  return apiRequest<WorkflowInstanceItem>(
    `/comms-workflows/workflows/instances/${instanceId}/reconcile-domain-action`,
    {
      method: "POST",
      body: payload,
      requireCsrf: true,
    }
  );
}

export async function fetchCommsAuditEvents(): Promise<{
  items: CommsWorkflowAuditEventItem[];
  total: number;
}> {
  return apiRequest<{ items: CommsWorkflowAuditEventItem[]; total: number }>(
    "/comms-workflows/audit-events",
    { method: "GET" }
  );
}

// --- Analytics ---

export async function fetchAnalyticsDashboard(params?: {
  department_id?: string | null;
  window_days?: number;
}): Promise<AnalyticsDashboardResponse> {
  const qs = buildQuery({
    department_id: params?.department_id || undefined,
    window_days: params?.window_days,
  });
  return apiRequest<AnalyticsDashboardResponse>(`/comms-workflows/analytics/dashboard${qs}`, {
    method: "GET",
  });
}
