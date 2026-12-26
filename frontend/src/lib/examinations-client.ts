import { AuthApiError, apiRequest } from "@/lib/auth-client";
import {
  AssessmentComponentInput,
  CandidateEligibilityStatus,
  ExamConflictCheckResponse,
  ExamCycleCreateRequest,
  ExamCycleItem,
  ExamCycleStatus,
  ExamSessionCreateRequest,
  ExamSessionItem,
  ExamStatus,
  ExaminationAuditEventItem,
  ExaminationCandidateItem,
  ExaminationCreateRequest,
  ExaminationItem,
  ExaminationMarkItem,
  ExaminationResultItem,
  ExaminationSeatingItem,
  ExaminationSummaryReportItem,
  MarkEntryInput,
  PaginatedResponse,
  StudentPublishedResultListResponse,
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

export async function fetchExamCycles(params?: {
  academic_term_id?: string;
  status?: ExamCycleStatus | "";
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<ExamCycleItem>> {
  return apiRequest<PaginatedResponse<ExamCycleItem>>(
    `/examinations/cycles${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createExamCycle(
  payload: ExamCycleCreateRequest
): Promise<ExamCycleItem> {
  return apiRequest<ExamCycleItem>("/examinations/cycles", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function transitionExamCycle(
  cycleId: string,
  target_status: ExamCycleStatus,
  notes?: string | null
): Promise<ExamCycleItem> {
  return apiRequest<ExamCycleItem>(`/examinations/cycles/${cycleId}/transition`, {
    method: "POST",
    body: { target_status, notes: notes ?? null },
    requireCsrf: true,
  });
}

export async function fetchExaminations(params?: {
  cycle_id?: string;
  department_id?: string;
  course_section_id?: string;
  status?: ExamStatus | "";
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<ExaminationItem>> {
  return apiRequest<PaginatedResponse<ExaminationItem>>(
    `/examinations${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchExaminationDetail(examinationId: string): Promise<ExaminationItem> {
  return apiRequest<ExaminationItem>(`/examinations/${examinationId}`, { method: "GET" });
}

export async function createExamination(
  payload: ExaminationCreateRequest
): Promise<ExaminationItem> {
  return apiRequest<ExaminationItem>("/examinations", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function replaceExamComponents(
  examinationId: string,
  components: AssessmentComponentInput[]
): Promise<ExaminationItem> {
  return apiRequest<ExaminationItem>(`/examinations/${examinationId}/components`, {
    method: "PUT",
    body: { components },
    requireCsrf: true,
  });
}

export async function transitionExamination(
  examinationId: string,
  target_status: ExamStatus,
  notes?: string | null
): Promise<ExaminationItem> {
  return apiRequest<ExaminationItem>(`/examinations/${examinationId}/transition`, {
    method: "POST",
    body: { target_status, notes: notes ?? null },
    requireCsrf: true,
  });
}

export async function fetchExamSessions(params?: {
  examination_id?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<ExamSessionItem>> {
  return apiRequest<PaginatedResponse<ExamSessionItem>>(
    `/examinations/sessions${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createExamSession(
  examinationId: string,
  payload: ExamSessionCreateRequest
): Promise<ExamSessionItem> {
  return apiRequest<ExamSessionItem>(`/examinations/${examinationId}/sessions`, {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function fetchExamConflicts(
  examinationId: string
): Promise<ExamConflictCheckResponse> {
  return apiRequest<ExamConflictCheckResponse>(`/examinations/${examinationId}/conflicts`, {
    method: "GET",
  });
}

export async function evaluateExamCandidates(
  examinationId: string,
  payload?: {
    student_ids?: string[];
    default_eligible_if_registered?: boolean;
    assign_hall_tickets?: boolean;
  }
): Promise<PaginatedResponse<ExaminationCandidateItem>> {
  return apiRequest<PaginatedResponse<ExaminationCandidateItem>>(
    `/examinations/${examinationId}/candidates/evaluate`,
    {
      method: "POST",
      body: payload ?? { default_eligible_if_registered: true, assign_hall_tickets: true },
      requireCsrf: true,
    }
  );
}

export async function fetchExamCandidates(
  examinationId: string,
  params?: { eligibility_status?: string; limit?: number; offset?: number }
): Promise<PaginatedResponse<ExaminationCandidateItem>> {
  return apiRequest<PaginatedResponse<ExaminationCandidateItem>>(
    `/examinations/${examinationId}/candidates${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function decideCandidateEligibility(
  candidateId: string,
  payload: {
    eligibility_status: Exclude<CandidateEligibilityStatus, "pending">;
    reason: string;
    assign_hall_ticket?: boolean;
  }
): Promise<ExaminationCandidateItem> {
  return apiRequest<ExaminationCandidateItem>(
    `/examinations/candidates/${candidateId}/eligibility`,
    {
      method: "POST",
      body: payload,
      requireCsrf: true,
    }
  );
}

export async function fetchSessionSeating(
  sessionId: string
): Promise<PaginatedResponse<ExaminationSeatingItem>> {
  return apiRequest<PaginatedResponse<ExaminationSeatingItem>>(
    `/examinations/sessions/${sessionId}/seating`,
    { method: "GET" }
  );
}

export async function assignSessionSeating(
  sessionId: string,
  assignments: Array<{ candidate_id: string; seat_code: string; notes?: string | null }>
): Promise<PaginatedResponse<ExaminationSeatingItem>> {
  return apiRequest<PaginatedResponse<ExaminationSeatingItem>>(
    `/examinations/sessions/${sessionId}/seating`,
    {
      method: "POST",
      body: { assignments },
      requireCsrf: true,
    }
  );
}

export async function autoAssignSessionSeating(
  sessionId: string,
  seat_prefix = "S-"
): Promise<PaginatedResponse<ExaminationSeatingItem>> {
  return apiRequest<PaginatedResponse<ExaminationSeatingItem>>(
    `/examinations/sessions/${sessionId}/seating/auto-assign`,
    {
      method: "POST",
      body: { seat_prefix },
      requireCsrf: true,
    }
  );
}

export async function cancelSeatingAssignment(
  seatingId: string,
  reason: string
): Promise<ExaminationSeatingItem> {
  return apiRequest<ExaminationSeatingItem>(`/examinations/seating/${seatingId}/cancel`, {
    method: "POST",
    body: { reason },
    requireCsrf: true,
  });
}

export async function fetchExamMarks(
  examinationId: string
): Promise<PaginatedResponse<ExaminationMarkItem>> {
  return apiRequest<PaginatedResponse<ExaminationMarkItem>>(
    `/examinations/${examinationId}/marks`,
    { method: "GET" }
  );
}

export async function upsertExamMarks(
  examinationId: string,
  entries: MarkEntryInput[],
  submit_for_verification = false
): Promise<PaginatedResponse<ExaminationMarkItem>> {
  return apiRequest<PaginatedResponse<ExaminationMarkItem>>(
    `/examinations/${examinationId}/marks`,
    {
      method: "PUT",
      body: { entries, submit_for_verification },
      requireCsrf: true,
    }
  );
}

export async function verifyExamMarks(
  examinationId: string,
  notes?: string | null
): Promise<PaginatedResponse<ExaminationMarkItem>> {
  return apiRequest<PaginatedResponse<ExaminationMarkItem>>(
    `/examinations/${examinationId}/marks/verify`,
    {
      method: "POST",
      body: { notes: notes ?? null },
      requireCsrf: true,
    }
  );
}

export async function fetchExamResults(
  examinationId: string
): Promise<PaginatedResponse<ExaminationResultItem>> {
  return apiRequest<PaginatedResponse<ExaminationResultItem>>(
    `/examinations/${examinationId}/results`,
    { method: "GET" }
  );
}

export async function calculateExamResults(
  examinationId: string
): Promise<PaginatedResponse<ExaminationResultItem>> {
  return apiRequest<PaginatedResponse<ExaminationResultItem>>(
    `/examinations/${examinationId}/results/calculate`,
    {
      method: "POST",
      body: {},
      requireCsrf: true,
    }
  );
}

export async function approveExamResults(
  examinationId: string,
  notes?: string | null
): Promise<PaginatedResponse<ExaminationResultItem>> {
  return apiRequest<PaginatedResponse<ExaminationResultItem>>(
    `/examinations/${examinationId}/results/approve`,
    {
      method: "POST",
      body: { notes: notes ?? null },
      requireCsrf: true,
    }
  );
}

export async function publishExamResults(
  examinationId: string,
  notes?: string | null
): Promise<PaginatedResponse<ExaminationResultItem>> {
  return apiRequest<PaginatedResponse<ExaminationResultItem>>(
    `/examinations/${examinationId}/results/publish`,
    {
      method: "POST",
      body: { notes: notes ?? null },
      requireCsrf: true,
    }
  );
}

export async function correctPublishedResult(
  resultId: string,
  payload: { total_marks_obtained: number; result_status?: string | null; reason: string }
): Promise<ExaminationResultItem> {
  return apiRequest<ExaminationResultItem>(`/examinations/results/${resultId}/correct`, {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function fetchMyPublishedResults(): Promise<StudentPublishedResultListResponse> {
  return apiRequest<StudentPublishedResultListResponse>("/examinations/my/results", {
    method: "GET",
  });
}

export async function fetchExamSummaryReports(params?: {
  cycle_id?: string;
}): Promise<PaginatedResponse<ExaminationSummaryReportItem>> {
  return apiRequest<PaginatedResponse<ExaminationSummaryReportItem>>(
    `/examinations/reports/summary${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchExamAuditEvents(params?: {
  cycle_id?: string;
  examination_id?: string;
}): Promise<PaginatedResponse<ExaminationAuditEventItem>> {
  return apiRequest<PaginatedResponse<ExaminationAuditEventItem>>(
    `/examinations/audit-events${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export function formatExamApiError(err: unknown, fallback: string): string {
  if (err instanceof AuthApiError) {
    return err.message || fallback;
  }
  if (err instanceof Error) {
    return err.message || fallback;
  }
  return fallback;
}
