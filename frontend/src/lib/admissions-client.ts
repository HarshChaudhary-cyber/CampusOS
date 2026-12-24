import { AuthApiError, apiRequest } from "@/lib/auth-client";
import {
  AdmissionCycleDetailItem,
  AdmissionCycleStatus,
  AdmissionCycleSummaryItem,
  ApplicantDetailItem,
  ApplicantStatus,
  ApplicantSummaryItem,
  ApplicationDetailItem,
  ApplicationSummaryItem,
  CycleProgramInput,
  FormSchemaDefinition,
  PaginatedResponse,
} from "@/types/api";

function buildQuery(params: Record<string, string | number | undefined | null>): string {
  const qs = new URLSearchParams();
  for (const [key, val] of Object.entries(params)) {
    if (val !== undefined && val !== null && String(val).trim() !== "") {
      qs.set(key, String(val).trim());
    }
  }
  const encoded = qs.toString();
  return encoded ? `?${encoded}` : "";
}

export function formatAdmissionsApiError(
  err: unknown,
  fallback: string
): { message: string; isSessionExpired: boolean; isForbidden: boolean } {
  if (err instanceof AuthApiError) {
    if (err.status === 401) {
      return {
        message: "Your session has expired or was revoked. Please sign in again.",
        isSessionExpired: true,
        isForbidden: false,
      };
    }
    if (err.status === 403) {
      const prefix =
        err.code === "MAKER_CHECKER_VIOLATION"
          ? "Maker-checker rule: "
          : "Access denied: ";
      return {
        message: `${prefix}${err.message}`,
        isSessionExpired: false,
        isForbidden: true,
      };
    }
    return {
      message: err.message,
      isSessionExpired: false,
      isForbidden: false,
    };
  }
  return {
    message: fallback,
    isSessionExpired: false,
    isForbidden: false,
  };
}

// ---------------------------------------------------------------------------
// Admission Cycles
// ---------------------------------------------------------------------------

export async function fetchAdmissionCycles(params?: {
  status?: string;
  academic_year_id?: string;
  q?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<AdmissionCycleSummaryItem>> {
  return apiRequest<PaginatedResponse<AdmissionCycleSummaryItem>>(
    `/admissions/cycles${buildQuery(params ?? {})}`
  );
}

export async function fetchAdmissionCycleDetail(
  cycleId: string
): Promise<AdmissionCycleDetailItem> {
  return apiRequest<AdmissionCycleDetailItem>(`/admissions/cycles/${cycleId}`);
}

export async function createAdmissionCycle(payload: {
  academic_year_id?: string | null;
  name: string;
  code: string;
  description?: string | null;
  admin_notes?: string | null;
  start_date: string;
  end_date: string;
  application_open_date: string;
  application_close_date: string;
  form_schema: FormSchemaDefinition;
  programs: CycleProgramInput[];
}): Promise<AdmissionCycleDetailItem> {
  return apiRequest<AdmissionCycleDetailItem>("/admissions/cycles", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function updateAdmissionCycle(
  cycleId: string,
  payload: {
    academic_year_id?: string | null;
    name?: string;
    description?: string | null;
    admin_notes?: string | null;
    start_date?: string;
    end_date?: string;
    application_open_date?: string;
    application_close_date?: string;
    form_schema?: FormSchemaDefinition;
    programs?: CycleProgramInput[];
  }
): Promise<AdmissionCycleDetailItem> {
  return apiRequest<AdmissionCycleDetailItem>(`/admissions/cycles/${cycleId}`, {
    method: "PATCH",
    body: payload,
    requireCsrf: true,
  });
}

export async function transitionAdmissionCycleStatus(
  cycleId: string,
  status: AdmissionCycleStatus
): Promise<AdmissionCycleDetailItem> {
  return apiRequest<AdmissionCycleDetailItem>(`/admissions/cycles/${cycleId}/status`, {
    method: "POST",
    body: { status },
    requireCsrf: true,
  });
}

// ---------------------------------------------------------------------------
// Applicants
// ---------------------------------------------------------------------------

export async function fetchApplicants(params?: {
  status?: string;
  q?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<ApplicantSummaryItem>> {
  return apiRequest<PaginatedResponse<ApplicantSummaryItem>>(
    `/admissions/applicants${buildQuery(params ?? {})}`
  );
}

export async function fetchApplicantDetail(applicantId: string): Promise<ApplicantDetailItem> {
  return apiRequest<ApplicantDetailItem>(`/admissions/applicants/${applicantId}`);
}

export async function createApplicant(payload: {
  full_name: string;
  email: string;
  phone_number?: string | null;
  date_of_birth?: string | null;
  contact_address?: string | null;
  city?: string | null;
  state?: string | null;
  country_code?: string | null;
  guardian_name?: string | null;
  guardian_phone?: string | null;
}): Promise<ApplicantDetailItem> {
  return apiRequest<ApplicantDetailItem>("/admissions/applicants", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function updateApplicant(
  applicantId: string,
  payload: {
    full_name?: string;
    email?: string;
    phone_number?: string | null;
    date_of_birth?: string | null;
    contact_address?: string | null;
    city?: string | null;
    state?: string | null;
    country_code?: string | null;
    guardian_name?: string | null;
    guardian_phone?: string | null;
    status?: ApplicantStatus;
  }
): Promise<ApplicantDetailItem> {
  return apiRequest<ApplicantDetailItem>(`/admissions/applicants/${applicantId}`, {
    method: "PATCH",
    body: payload,
    requireCsrf: true,
  });
}

// ---------------------------------------------------------------------------
// Applications
// ---------------------------------------------------------------------------

export async function fetchApplications(params?: {
  cycle_id?: string;
  program_id?: string;
  applicant_id?: string;
  status?: string;
  q?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<ApplicationSummaryItem>> {
  return apiRequest<PaginatedResponse<ApplicationSummaryItem>>(
    `/admissions/applications${buildQuery(params ?? {})}`
  );
}

export async function fetchApplicationDetail(
  applicationId: string
): Promise<ApplicationDetailItem> {
  return apiRequest<ApplicationDetailItem>(`/admissions/applications/${applicationId}`);
}

export async function createApplication(payload: {
  cycle_id: string;
  applicant_id: string;
  program_id: string;
  submitted_data: Record<string, unknown>;
}): Promise<ApplicationDetailItem> {
  return apiRequest<ApplicationDetailItem>("/admissions/applications", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function updateApplicationDraft(
  applicationId: string,
  submittedData: Record<string, unknown>
): Promise<ApplicationDetailItem> {
  return apiRequest<ApplicationDetailItem>(`/admissions/applications/${applicationId}`, {
    method: "PATCH",
    body: { submitted_data: submittedData },
    requireCsrf: true,
  });
}

export async function submitApplication(applicationId: string): Promise<ApplicationDetailItem> {
  return apiRequest<ApplicationDetailItem>(`/admissions/applications/${applicationId}/submit`, {
    method: "POST",
    requireCsrf: true,
  });
}

export async function reviewApplication(
  applicationId: string,
  notes?: string | null
): Promise<ApplicationDetailItem> {
  return apiRequest<ApplicationDetailItem>(`/admissions/applications/${applicationId}/review`, {
    method: "POST",
    body: { notes: notes ?? null },
    requireCsrf: true,
  });
}

export async function decideApplication(
  applicationId: string,
  payload: { decision: "approved" | "rejected"; notes?: string | null }
): Promise<ApplicationDetailItem> {
  return apiRequest<ApplicationDetailItem>(`/admissions/applications/${applicationId}/decision`, {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function withdrawApplication(
  applicationId: string,
  reason: string
): Promise<ApplicationDetailItem> {
  return apiRequest<ApplicationDetailItem>(`/admissions/applications/${applicationId}/withdraw`, {
    method: "POST",
    body: { reason },
    requireCsrf: true,
  });
}
