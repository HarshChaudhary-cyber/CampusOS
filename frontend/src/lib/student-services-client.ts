import { AuthApiError, apiRequest } from "@/lib/auth-client";
import {
  PaginatedResponse,
  ServiceAssigneeCandidateItem,
  ServiceAuditEventItem,
  ServiceCategoryItem,
  ServiceCategoryStatus,
  ServiceDepartmentOptionItem,
  ServiceMessageVisibility,
  ServiceRequestDetailResponse,
  ServiceRequestItem,
  ServiceRequestPriority,
  ServiceRequestStatus,
  ServiceStudentPriority,
  StudentServicesSummaryResponse,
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

export function formatStudentServicesApiError(err: unknown, fallback: string): string {
  if (err instanceof AuthApiError) {
    return `${err.message} (${err.code})`;
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return fallback;
}

export async function fetchServiceDepartments(): Promise<ServiceDepartmentOptionItem[]> {
  return apiRequest<ServiceDepartmentOptionItem[]>("/student-services/departments", {
    method: "GET",
  });
}

export async function fetchServiceCategories(params?: {
  include_inactive?: boolean;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<ServiceCategoryItem>> {
  return apiRequest<PaginatedResponse<ServiceCategoryItem>>(
    `/student-services/categories${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createServiceCategory(payload: {
  code: string;
  name: string;
  description?: string | null;
  department_id?: string | null;
  default_priority?: ServiceRequestPriority;
  display_order?: number;
}): Promise<ServiceCategoryItem> {
  return apiRequest<ServiceCategoryItem>("/student-services/categories", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function updateServiceCategory(
  categoryId: string,
  payload: {
    name?: string;
    description?: string | null;
    department_id?: string | null;
    clear_department?: boolean;
    default_priority?: ServiceRequestPriority;
    display_order?: number;
    status?: ServiceCategoryStatus;
  }
): Promise<ServiceCategoryItem> {
  return apiRequest<ServiceCategoryItem>(`/student-services/categories/${categoryId}`, {
    method: "PATCH",
    requireCsrf: true,
    body: payload,
  });
}

export async function fetchMyServiceRequests(params?: {
  status?: ServiceRequestStatus;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<ServiceRequestItem>> {
  return apiRequest<PaginatedResponse<ServiceRequestItem>>(
    `/student-services/me/requests${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createMyServiceRequest(payload: {
  category_id: string;
  subject: string;
  description: string;
  priority?: ServiceStudentPriority | null;
}): Promise<ServiceRequestItem> {
  return apiRequest<ServiceRequestItem>("/student-services/me/requests", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function fetchMyServiceRequestDetail(
  requestId: string
): Promise<ServiceRequestDetailResponse> {
  return apiRequest<ServiceRequestDetailResponse>(`/student-services/me/requests/${requestId}`, {
    method: "GET",
  });
}

export async function postMyServiceMessage(
  requestId: string,
  payload: { body: string }
): Promise<ServiceRequestDetailResponse> {
  return apiRequest<ServiceRequestDetailResponse>(
    `/student-services/me/requests/${requestId}/messages`,
    {
      method: "POST",
      requireCsrf: true,
      body: payload,
    }
  );
}

export async function withdrawMyServiceRequest(
  requestId: string,
  payload?: { reason?: string | null }
): Promise<ServiceRequestItem> {
  return apiRequest<ServiceRequestItem>(`/student-services/me/requests/${requestId}/withdraw`, {
    method: "POST",
    requireCsrf: true,
    body: payload ?? {},
  });
}

export async function reopenMyServiceRequest(
  requestId: string,
  payload: { reason: string }
): Promise<ServiceRequestItem> {
  return apiRequest<ServiceRequestItem>(`/student-services/me/requests/${requestId}/reopen`, {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function fetchServiceAssignees(
  departmentId?: string | null
): Promise<ServiceAssigneeCandidateItem[]> {
  return apiRequest<ServiceAssigneeCandidateItem[]>(
    `/student-services/assignees${buildQuery({ department_id: departmentId ?? undefined })}`,
    { method: "GET" }
  );
}

export async function fetchStaffServiceRequests(params?: {
  status?: ServiceRequestStatus;
  category_id?: string;
  priority?: ServiceRequestPriority;
  assigned_to_user_id?: string;
  unassigned_only?: boolean;
  date_from?: string;
  date_to?: string;
  search?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<ServiceRequestItem>> {
  return apiRequest<PaginatedResponse<ServiceRequestItem>>(
    `/student-services/requests${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchStaffServiceRequestDetail(
  requestId: string
): Promise<ServiceRequestDetailResponse> {
  return apiRequest<ServiceRequestDetailResponse>(`/student-services/requests/${requestId}`, {
    method: "GET",
  });
}

export async function assignServiceRequest(
  requestId: string,
  payload: {
    department_id?: string | null;
    clear_department?: boolean;
    assigned_to_user_id?: string | null;
    unassign_staff?: boolean;
    reason: string;
  }
): Promise<ServiceRequestItem> {
  return apiRequest<ServiceRequestItem>(`/student-services/requests/${requestId}/assign`, {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function transitionServiceRequest(
  requestId: string,
  payload: {
    target_status: "triaged" | "in_progress" | "waiting_for_student" | "resolved" | "closed" | "cancelled";
    priority?: ServiceRequestPriority;
    resolution_summary?: string | null;
    reason?: string | null;
    student_visible_reason?: string | null;
  }
): Promise<ServiceRequestItem> {
  return apiRequest<ServiceRequestItem>(`/student-services/requests/${requestId}/transition`, {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function postStaffServiceMessage(
  requestId: string,
  payload: { visibility: ServiceMessageVisibility; body: string }
): Promise<ServiceRequestDetailResponse> {
  return apiRequest<ServiceRequestDetailResponse>(
    `/student-services/requests/${requestId}/messages`,
    {
      method: "POST",
      requireCsrf: true,
      body: payload,
    }
  );
}

export async function fetchStudentServicesSummary(): Promise<StudentServicesSummaryResponse> {
  return apiRequest<StudentServicesSummaryResponse>("/student-services/reports/summary", {
    method: "GET",
  });
}

export async function fetchStudentServicesAuditEvents(params?: {
  entity_id?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<ServiceAuditEventItem>> {
  return apiRequest<PaginatedResponse<ServiceAuditEventItem>>(
    `/student-services/audit-events${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}
