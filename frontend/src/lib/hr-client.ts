import { AuthApiError, apiRequest } from "@/lib/auth-client";
import {
  AcademicRank,
  EligibleFacultyHrItem,
  EmployeeDetailItem,
  EmployeeItem,
  EmployeeType,
  EmploymentHistoryItem,
  EmploymentStatus,
  EmploymentType,
  FacultyProfileItem,
  FacultyStatus,
  HrAuditEventItem,
  HrReportSummaryResponse,
  LinkableUserItem,
  MyHrProfileResponse,
  PaginatedResponse,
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

export function formatHrApiError(err: unknown, fallback: string): string {
  if (err instanceof AuthApiError) {
    return `${err.message} (${err.code})`;
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return fallback;
}

export async function fetchHrEmployees(params?: {
  q?: string;
  department_id?: string;
  employee_type?: EmployeeType | "";
  employment_status?: EmploymentStatus | "";
  employment_type?: EmploymentType | "";
  sort?: "full_name_asc" | "employee_number_asc" | "joining_date_desc";
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<EmployeeItem>> {
  return apiRequest<PaginatedResponse<EmployeeItem>>(`/hr/employees${buildQuery(params ?? {})}`, {
    method: "GET",
  });
}

export async function createHrEmployee(payload: {
  employee_number?: string;
  user_id?: string | null;
  membership_id?: string | null;
  department_id: string;
  reporting_manager_employee_id?: string | null;
  full_name: string;
  preferred_name?: string;
  employee_type: EmployeeType;
  employment_status?: "draft" | "active";
  employment_type?: EmploymentType;
  designation: string;
  job_title: string;
  work_email?: string;
  work_phone?: string;
  office_location?: string;
  joining_date: string;
  notes?: string;
  reason?: string;
  faculty_profile?: {
    academic_rank: AcademicRank;
    highest_qualification?: string;
    specialization?: string;
    research_interests?: string;
    professional_bio?: string;
    orcid_or_scholar_id?: string;
    faculty_joining_date?: string;
    faculty_status?: FacultyStatus;
    is_eligible_for_teaching?: boolean;
  };
}): Promise<EmployeeDetailItem> {
  return apiRequest<EmployeeDetailItem>("/hr/employees", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function fetchHrEmployeeDetail(employeeId: string): Promise<EmployeeDetailItem> {
  return apiRequest<EmployeeDetailItem>(`/hr/employees/${employeeId}`, {
    method: "GET",
  });
}

export async function updateHrEmployee(
  employeeId: string,
  payload: {
    user_id?: string | null;
    membership_id?: string | null;
    reporting_manager_employee_id?: string | null;
    full_name?: string;
    preferred_name?: string | null;
    employment_type?: EmploymentType;
    designation?: string;
    job_title?: string;
    work_email?: string | null;
    work_phone?: string | null;
    office_location?: string | null;
    notes?: string | null;
    reason?: string;
  }
): Promise<EmployeeDetailItem> {
  return apiRequest<EmployeeDetailItem>(`/hr/employees/${employeeId}`, {
    method: "PATCH",
    body: payload,
    requireCsrf: true,
  });
}

export async function transitionHrEmployeeStatus(
  employeeId: string,
  payload: {
    target_status: EmploymentStatus;
    effective_date?: string;
    reason: string;
  }
): Promise<EmployeeDetailItem> {
  return apiRequest<EmployeeDetailItem>(`/hr/employees/${employeeId}/status`, {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function transferHrEmployeeDepartment(
  employeeId: string,
  payload: {
    department_id: string;
    reporting_manager_employee_id?: string | null;
    update_reporting_manager?: boolean;
    effective_date?: string;
    reason: string;
  }
): Promise<EmployeeDetailItem> {
  return apiRequest<EmployeeDetailItem>(`/hr/employees/${employeeId}/department-transfer`, {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function fetchHrEmployeeHistory(
  employeeId: string,
  params?: { limit?: number; offset?: number }
): Promise<PaginatedResponse<EmploymentHistoryItem>> {
  return apiRequest<PaginatedResponse<EmploymentHistoryItem>>(
    `/hr/employees/${employeeId}/history${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchHrFaculty(params?: {
  q?: string;
  department_id?: string;
  faculty_status?: FacultyStatus | "";
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<FacultyProfileItem>> {
  return apiRequest<PaginatedResponse<FacultyProfileItem>>(`/hr/faculty${buildQuery(params ?? {})}`, {
    method: "GET",
  });
}

export async function createHrFacultyProfile(payload: {
  employee_id: string;
  academic_rank: AcademicRank;
  highest_qualification?: string;
  specialization?: string;
  research_interests?: string;
  professional_bio?: string;
  orcid_or_scholar_id?: string;
  faculty_joining_date?: string;
  faculty_status?: FacultyStatus;
  is_eligible_for_teaching?: boolean;
}): Promise<FacultyProfileItem> {
  return apiRequest<FacultyProfileItem>("/hr/faculty", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function updateHrFacultyProfile(
  profileId: string,
  payload: {
    academic_rank?: AcademicRank;
    highest_qualification?: string | null;
    specialization?: string | null;
    research_interests?: string | null;
    professional_bio?: string | null;
    orcid_or_scholar_id?: string | null;
    faculty_joining_date?: string;
    faculty_status?: FacultyStatus;
    is_eligible_for_teaching?: boolean;
  }
): Promise<FacultyProfileItem> {
  return apiRequest<FacultyProfileItem>(`/hr/faculty/${profileId}`, {
    method: "PATCH",
    body: payload,
    requireCsrf: true,
  });
}

export async function fetchHrEligibleFaculty(params?: {
  department_id?: string;
}): Promise<{ items: EligibleFacultyHrItem[]; total: number }> {
  return apiRequest<{ items: EligibleFacultyHrItem[]; total: number }>(
    `/hr/eligibility/faculty${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchHrLinkableUsers(params?: {
  q?: string;
}): Promise<{ items: LinkableUserItem[]; total: number }> {
  return apiRequest<{ items: LinkableUserItem[]; total: number }>(
    `/hr/linkable-users${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchHrSummaryReport(): Promise<HrReportSummaryResponse> {
  return apiRequest<HrReportSummaryResponse>("/hr/reports/summary", { method: "GET" });
}

export async function fetchHrAuditEvents(params?: {
  entity_type?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<HrAuditEventItem>> {
  return apiRequest<PaginatedResponse<HrAuditEventItem>>(
    `/hr/audit-events${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchMyHrProfile(): Promise<MyHrProfileResponse> {
  return apiRequest<MyHrProfileResponse>("/hr/my/profile", { method: "GET" });
}
