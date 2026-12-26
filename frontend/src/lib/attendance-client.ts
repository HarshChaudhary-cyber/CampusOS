import { AuthApiError, apiRequest } from "@/lib/auth-client";
import {
  AttendanceAuditEventItem,
  AttendanceCorrectionRequest,
  AttendanceCourseSummariesResponse,
  AttendanceRecordsUpsertRequest,
  AttendanceReopenRequest,
  AttendanceSessionCreateRequest,
  AttendanceSessionDetailItem,
  AttendanceSessionItem,
  AttendanceSessionStatus,
  PaginatedResponse,
  ScheduledOccurrenceItem,
  StudentSelfAttendanceResponse,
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

export async function fetchScheduledOccurrences(params?: {
  from_date?: string;
  to_date?: string;
  academic_term_id?: string;
  department_id?: string;
  course_section_id?: string;
  only_mine?: boolean;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<ScheduledOccurrenceItem>> {
  return apiRequest<PaginatedResponse<ScheduledOccurrenceItem>>(
    `/attendance/occurrences${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchAttendanceSessions(params?: {
  from_date?: string;
  to_date?: string;
  academic_term_id?: string;
  department_id?: string;
  course_section_id?: string;
  status?: AttendanceSessionStatus | "";
  only_mine?: boolean;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<AttendanceSessionItem>> {
  return apiRequest<PaginatedResponse<AttendanceSessionItem>>(
    `/attendance/sessions${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createAttendanceSession(
  payload: AttendanceSessionCreateRequest
): Promise<AttendanceSessionDetailItem> {
  return apiRequest<AttendanceSessionDetailItem>("/attendance/sessions", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function fetchAttendanceSessionDetail(
  sessionId: string
): Promise<AttendanceSessionDetailItem> {
  return apiRequest<AttendanceSessionDetailItem>(`/attendance/sessions/${sessionId}`, {
    method: "GET",
  });
}

export async function markAttendanceRecords(
  sessionId: string,
  payload: AttendanceRecordsUpsertRequest
): Promise<AttendanceSessionDetailItem> {
  return apiRequest<AttendanceSessionDetailItem>(`/attendance/sessions/${sessionId}/records`, {
    method: "PUT",
    body: payload,
    requireCsrf: true,
  });
}

export async function submitAttendanceSession(
  sessionId: string
): Promise<AttendanceSessionDetailItem> {
  return apiRequest<AttendanceSessionDetailItem>(`/attendance/sessions/${sessionId}/submit`, {
    method: "POST",
    requireCsrf: true,
  });
}

export async function lockAttendanceSession(
  sessionId: string
): Promise<AttendanceSessionDetailItem> {
  return apiRequest<AttendanceSessionDetailItem>(`/attendance/sessions/${sessionId}/lock`, {
    method: "POST",
    requireCsrf: true,
  });
}

export async function reopenAttendanceSession(
  sessionId: string,
  payload: AttendanceReopenRequest
): Promise<AttendanceSessionDetailItem> {
  return apiRequest<AttendanceSessionDetailItem>(`/attendance/sessions/${sessionId}/reopen`, {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function correctAttendanceRecords(
  sessionId: string,
  payload: AttendanceCorrectionRequest
): Promise<AttendanceSessionDetailItem> {
  return apiRequest<AttendanceSessionDetailItem>(`/attendance/sessions/${sessionId}/correct`, {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function fetchSessionAuditEvents(
  sessionId: string
): Promise<{ items: AttendanceAuditEventItem[]; total: number }> {
  return apiRequest<{ items: AttendanceAuditEventItem[]; total: number }>(
    `/attendance/sessions/${sessionId}/audit`,
    { method: "GET" }
  );
}

export async function fetchCourseAttendanceSummaries(params?: {
  academic_term_id?: string;
  department_id?: string;
  course_section_id?: string;
  from_date?: string;
  to_date?: string;
  only_mine?: boolean;
}): Promise<AttendanceCourseSummariesResponse> {
  return apiRequest<AttendanceCourseSummariesResponse>(
    `/attendance/summaries/courses${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchStudentSelfAttendance(): Promise<StudentSelfAttendanceResponse> {
  return apiRequest<StudentSelfAttendanceResponse>("/attendance/self/summary", {
    method: "GET",
  });
}

export function formatAttendanceApiError(err: unknown, fallback: string): string {
  if (err instanceof AuthApiError) {
    return err.correlationId ? `${err.message} (Ref: ${err.correlationId})` : err.message;
  }
  if (err instanceof Error) return err.message;
  return fallback;
}
