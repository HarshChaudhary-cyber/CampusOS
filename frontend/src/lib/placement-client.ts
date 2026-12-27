import { AuthApiError, apiRequest } from "@/lib/auth-client";
import {
  CompensationInterval,
  DriveStatus,
  EligibilityEvaluationResponse,
  EmployerContactItem,
  EmployerItem,
  EmployerRelationshipStatus,
  InterviewMode,
  InterviewOutcome,
  InterviewStageItem,
  InterviewStageType,
  InterviewStatus,
  OfferStatus,
  OpportunityStatus,
  OutcomeVerificationStatus,
  PaginatedResponse,
  PlacementApplicationDetailResponse,
  PlacementApplicationItem,
  PlacementApplicationStatus,
  PlacementAuditEventItem,
  PlacementDriveItem,
  PlacementInterviewItem,
  PlacementOfferItem,
  PlacementOpportunityItem,
  PlacementOpportunityType,
  PlacementOutcomeItem,
  PlacementSummaryResponse,
  PlacementWorkMode,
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

export function formatPlacementApiError(err: unknown, fallback: string): string {
  if (err instanceof AuthApiError) {
    return `${err.message} (${err.code})`;
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return fallback;
}

export async function fetchEmployers(params?: {
  status?: string;
  q?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<EmployerItem>> {
  return apiRequest<PaginatedResponse<EmployerItem>>(
    `/placement/employers${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createEmployer(payload: {
  name: string;
  industry: string;
  website?: string | null;
  business_email?: string | null;
  business_phone?: string | null;
  city?: string | null;
  state_region?: string | null;
  country_code?: string | null;
  address?: string | null;
  description?: string | null;
  relationship_status?: EmployerRelationshipStatus;
}): Promise<EmployerItem> {
  return apiRequest<EmployerItem>("/placement/employers", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function createEmployerContact(
  employerId: string,
  payload: {
    full_name: string;
    designation?: string | null;
    email?: string | null;
    phone?: string | null;
    is_primary?: boolean;
    notes?: string | null;
  }
): Promise<EmployerContactItem> {
  return apiRequest<EmployerContactItem>(`/placement/employers/${employerId}/contacts`, {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function fetchOpportunities(params?: {
  status?: OpportunityStatus | "";
  employer_id?: string;
  opportunity_type?: PlacementOpportunityType | "";
  q?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<PlacementOpportunityItem>> {
  return apiRequest<PaginatedResponse<PlacementOpportunityItem>>(
    `/placement/opportunities${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createOpportunity(payload: {
  employer_id: string;
  academic_year_id?: string | null;
  department_id?: string | null;
  title: string;
  description?: string | null;
  opportunity_type: PlacementOpportunityType;
  work_mode: PlacementWorkMode;
  location?: string | null;
  required_skills?: string[];
  eligible_department_ids?: string[];
  eligible_program_ids?: string[];
  eligible_cohorts?: string[];
  min_cgpa?: string | null;
  min_percentage_score?: string | null;
  max_active_backlogs?: number | null;
  compensation_amount?: string | null;
  compensation_currency?: string | null;
  compensation_interval: CompensationInterval;
  vacancy_count?: number | null;
  applications_open_at: string;
  applications_close_at: string;
}): Promise<PlacementOpportunityItem> {
  return apiRequest<PlacementOpportunityItem>("/placement/opportunities", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function transitionOpportunity(
  opportunityId: string,
  payload: { target_status: OpportunityStatus; reason?: string | null }
): Promise<PlacementOpportunityItem> {
  return apiRequest<PlacementOpportunityItem>(`/placement/opportunities/${opportunityId}/transition`, {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function fetchInterviewStages(opportunityId: string): Promise<InterviewStageItem[]> {
  return apiRequest<InterviewStageItem[]>(`/placement/opportunities/${opportunityId}/stages`, {
    method: "GET",
  });
}

export async function createInterviewStage(payload: {
  opportunity_id: string;
  drive_id?: string | null;
  stage_order: number;
  name: string;
  stage_type: InterviewStageType;
  description?: string | null;
  is_mandatory?: boolean;
}): Promise<InterviewStageItem> {
  return apiRequest<InterviewStageItem>("/placement/interview-stages", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function fetchDrives(params?: {
  status?: DriveStatus | "";
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<PlacementDriveItem>> {
  return apiRequest<PaginatedResponse<PlacementDriveItem>>(
    `/placement/drives${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createDrive(payload: {
  employer_id?: string | null;
  academic_year_id?: string | null;
  name: string;
  description?: string | null;
  application_open_at: string;
  application_close_at: string;
  drive_start_date?: string | null;
  drive_end_date?: string | null;
  instructions?: string | null;
  opportunity_ids?: string[];
  participating_department_ids?: string[];
  participating_program_ids?: string[];
  eligible_cohorts?: string[];
}): Promise<PlacementDriveItem> {
  return apiRequest<PlacementDriveItem>("/placement/drives", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function transitionDrive(
  driveId: string,
  payload: { target_status: DriveStatus; reason?: string | null }
): Promise<PlacementDriveItem> {
  return apiRequest<PlacementDriveItem>(`/placement/drives/${driveId}/transition`, {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function fetchMyEligibility(
  opportunityId: string,
  driveId?: string | null
): Promise<EligibilityEvaluationResponse> {
  return apiRequest<EligibilityEvaluationResponse>(
    `/placement/me/eligibility${buildQuery({ opportunity_id: opportunityId, drive_id: driveId })}`,
    { method: "GET" }
  );
}

export async function fetchMyApplications(params?: {
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<PlacementApplicationItem>> {
  return apiRequest<PaginatedResponse<PlacementApplicationItem>>(
    `/placement/me/applications${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createMyApplication(payload: {
  opportunity_id: string;
  drive_id?: string | null;
  student_statement?: string | null;
  submit_immediately?: boolean;
}): Promise<PlacementApplicationItem> {
  return apiRequest<PlacementApplicationItem>("/placement/me/applications", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function submitMyApplication(
  applicationId: string
): Promise<PlacementApplicationItem> {
  return apiRequest<PlacementApplicationItem>(
    `/placement/me/applications/${applicationId}/submit`,
    { method: "POST", requireCsrf: true }
  );
}

export async function withdrawMyApplication(
  applicationId: string,
  reason?: string | null
): Promise<PlacementApplicationItem> {
  return apiRequest<PlacementApplicationItem>(
    `/placement/me/applications/${applicationId}/withdraw`,
    { method: "POST", requireCsrf: true, body: { reason: reason ?? null } }
  );
}

export async function fetchPlacementApplications(params?: {
  opportunity_id?: string;
  drive_id?: string;
  status?: PlacementApplicationStatus | "";
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<PlacementApplicationItem>> {
  return apiRequest<PaginatedResponse<PlacementApplicationItem>>(
    `/placement/applications${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchApplicationDetail(
  applicationId: string
): Promise<PlacementApplicationDetailResponse> {
  return apiRequest<PlacementApplicationDetailResponse>(
    `/placement/applications/${applicationId}`,
    { method: "GET" }
  );
}

export async function verifyApplicationEligibility(
  applicationId: string,
  payload: { eligibility_status: "eligible" | "ineligible"; notes: string }
): Promise<PlacementApplicationItem> {
  return apiRequest<PlacementApplicationItem>(
    `/placement/applications/${applicationId}/verify-eligibility`,
    { method: "POST", requireCsrf: true, body: payload }
  );
}

export async function reviewApplication(
  applicationId: string,
  payload: {
    target_status: "shortlisted" | "rejected" | "selected";
    reason: string;
    staff_review_notes?: string | null;
  }
): Promise<PlacementApplicationItem> {
  return apiRequest<PlacementApplicationItem>(
    `/placement/applications/${applicationId}/review`,
    { method: "POST", requireCsrf: true, body: payload }
  );
}

export async function fetchPlacementInterviews(params?: {
  application_id?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<PlacementInterviewItem>> {
  return apiRequest<PaginatedResponse<PlacementInterviewItem>>(
    `/placement/interviews${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchMyInterviews(params?: {
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<PlacementInterviewItem>> {
  return apiRequest<PaginatedResponse<PlacementInterviewItem>>(
    `/placement/me/interviews${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function scheduleInterview(payload: {
  application_id: string;
  stage_id: string;
  interviewer_name?: string | null;
  scheduled_start_at: string;
  scheduled_end_at: string;
  mode: InterviewMode;
  location_or_instructions?: string | null;
  student_instructions?: string | null;
  staff_notes?: string | null;
}): Promise<PlacementInterviewItem> {
  return apiRequest<PlacementInterviewItem>("/placement/interviews", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function updateInterview(
  interviewId: string,
  payload: {
    status?: InterviewStatus;
    outcome?: InterviewOutcome;
    staff_notes?: string | null;
  }
): Promise<PlacementInterviewItem> {
  return apiRequest<PlacementInterviewItem>(`/placement/interviews/${interviewId}`, {
    method: "PATCH",
    requireCsrf: true,
    body: payload,
  });
}

export async function fetchPlacementOffers(params?: {
  status?: OfferStatus | "";
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<PlacementOfferItem>> {
  return apiRequest<PaginatedResponse<PlacementOfferItem>>(
    `/placement/offers${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchMyOffers(params?: {
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<PlacementOfferItem>> {
  return apiRequest<PaginatedResponse<PlacementOfferItem>>(
    `/placement/me/offers${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createPlacementOffer(payload: {
  application_id: string;
  compensation_amount?: string | null;
  compensation_currency?: string | null;
  compensation_interval: CompensationInterval;
  offer_date: string;
  response_deadline: string;
  offer_terms_summary?: string | null;
  staff_notes?: string | null;
}): Promise<PlacementOfferItem> {
  return apiRequest<PlacementOfferItem>("/placement/offers", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function respondToMyOffer(
  offerId: string,
  payload: { decision: "accepted" | "declined"; note?: string | null }
): Promise<PlacementOfferItem> {
  return apiRequest<PlacementOfferItem>(`/placement/me/offers/${offerId}/respond`, {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function fetchPlacementOutcomes(params?: {
  verification_status?: OutcomeVerificationStatus | "";
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<PlacementOutcomeItem>> {
  return apiRequest<PaginatedResponse<PlacementOutcomeItem>>(
    `/placement/outcomes${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchMyOutcomes(params?: {
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<PlacementOutcomeItem>> {
  return apiRequest<PaginatedResponse<PlacementOutcomeItem>>(
    `/placement/me/outcomes${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function verifyPlacementOutcome(payload: {
  offer_id: string;
  outcome_category?: PlacementOpportunityType | null;
  verified_compensation_amount?: string | null;
  verified_compensation_currency?: string | null;
  joining_date?: string | null;
  verification_notes?: string | null;
}): Promise<PlacementOutcomeItem> {
  return apiRequest<PlacementOutcomeItem>("/placement/outcomes/verify", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function fetchPlacementSummary(): Promise<PlacementSummaryResponse> {
  return apiRequest<PlacementSummaryResponse>("/placement/reports/summary", { method: "GET" });
}

export async function fetchPlacementAuditEvents(params?: {
  entity_type?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<PlacementAuditEventItem>> {
  return apiRequest<PaginatedResponse<PlacementAuditEventItem>>(
    `/placement/audit-events${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}
