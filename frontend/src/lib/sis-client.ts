import { AuthApiError, apiRequest } from "@/lib/auth-client";
import {
  PaginatedResponse,
  StudentAcademicAssociationListResponse,
  StudentAcademicUpdateRequest,
  StudentConvertRequest,
  StudentDetailItem,
  StudentSummaryItem,
  StudentUpdateRequest,
} from "@/types/api";

function buildQuery(params: Record<string, string | number | undefined | null>): string {
  const sp = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && String(v).trim() !== "") {
      sp.set(k, String(v));
    }
  });
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

export async function fetchStudents(filters?: {
  program_id?: string;
  academic_year_id?: string;
  status?: string;
  q?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<StudentSummaryItem>> {
  return apiRequest<PaginatedResponse<StudentSummaryItem>>(
    `/sis/students${buildQuery(filters ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchStudentProfile(studentId: string): Promise<StudentDetailItem> {
  return apiRequest<StudentDetailItem>(`/sis/students/${studentId}`, { method: "GET" });
}

export async function convertApprovedApplication(
  payload: StudentConvertRequest
): Promise<StudentDetailItem> {
  return apiRequest<StudentDetailItem>("/sis/students/convert", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function updateStudentProfile(
  studentId: string,
  payload: StudentUpdateRequest
): Promise<StudentDetailItem> {
  return apiRequest<StudentDetailItem>(`/sis/students/${studentId}`, {
    method: "PATCH",
    body: payload,
    requireCsrf: true,
  });
}

export async function fetchStudentAcademicAssociations(
  studentId: string
): Promise<StudentAcademicAssociationListResponse> {
  return apiRequest<StudentAcademicAssociationListResponse>(`/sis/students/${studentId}/academic`, {
    method: "GET",
  });
}

export async function updateStudentAcademicAssociation(
  studentId: string,
  payload: StudentAcademicUpdateRequest
): Promise<StudentDetailItem> {
  return apiRequest<StudentDetailItem>(`/sis/students/${studentId}/academic`, {
    method: "PATCH",
    body: payload,
    requireCsrf: true,
  });
}

export function formatSisApiError(err: unknown, fallback: string): string {
  if (err instanceof AuthApiError) {
    return err.correlationId ? `${err.message} (Ref: ${err.correlationId})` : err.message;
  }
  if (err instanceof Error) return err.message;
  return fallback;
}
