import { AuthApiError, apiRequest } from "@/lib/auth-client";
import {
  PaginatedResponse,
  ResearchAcademicOptionsResponse,
  ResearchAllocationStatus,
  ResearchAuditEventItem,
  ResearchBudgetHead,
  ResearchCategory,
  ResearchConfidentialityLevel,
  ResearchDepartmentOption,
  ResearchFundingAllocationItem,
  ResearchFundingAwardDetailResponse,
  ResearchFundingAwardItem,
  ResearchFundingStatus,
  ResearchFundingType,
  ResearchMilestoneItem,
  ResearchMilestoneStatus,
  ResearchOutputType,
  ResearchParticipantCandidateItem,
  ResearchParticipantType,
  ResearchProjectDetailResponse,
  ResearchProjectItem,
  ResearchProjectStatus,
  ResearchProposalDecision,
  ResearchProposalDetailResponse,
  ResearchProposalItem,
  ResearchProposalStatus,
  ResearchPublicationItem,
  ResearchPublicationVerificationStatus,
  ResearchReportsResponse,
  ResearchSummaryResponse,
  ResearchTeamMemberItem,
  ResearchTeamRole,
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

export function formatResearchApiError(err: unknown, fallback: string): string {
  if (err instanceof AuthApiError) {
    return `${err.message} (${err.code})`;
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return fallback;
}

export async function fetchResearchDepartments(): Promise<ResearchDepartmentOption[]> {
  return apiRequest<ResearchDepartmentOption[]>("/research/departments", { method: "GET" });
}

export async function fetchResearchAcademicOptions(): Promise<ResearchAcademicOptionsResponse> {
  return apiRequest<ResearchAcademicOptionsResponse>("/research/academic-options", {
    method: "GET",
  });
}

export async function fetchResearchParticipantCandidates(params?: {
  participant_type?: "faculty" | "employee" | "student";
  search?: string;
  limit?: number;
}): Promise<ResearchParticipantCandidateItem[]> {
  return apiRequest<ResearchParticipantCandidateItem[]>(
    `/research/participant-candidates${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchResearchSummary(): Promise<ResearchSummaryResponse> {
  return apiRequest<ResearchSummaryResponse>("/research/summary", { method: "GET" });
}

export async function fetchResearchReports(): Promise<ResearchReportsResponse> {
  return apiRequest<ResearchReportsResponse>("/research/reports", { method: "GET" });
}

export async function fetchResearchAuditEvents(params?: {
  entity_type?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<ResearchAuditEventItem>> {
  return apiRequest<PaginatedResponse<ResearchAuditEventItem>>(
    `/research/audit-events${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

// ---------------------------------------------------------------------------
// Projects & Team
// ---------------------------------------------------------------------------

export async function fetchResearchProjects(params?: {
  status?: ResearchProjectStatus;
  department_id?: string;
  research_category?: ResearchCategory;
  confidentiality_level?: ResearchConfidentialityLevel;
  search?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<ResearchProjectItem>> {
  return apiRequest<PaginatedResponse<ResearchProjectItem>>(
    `/research/projects${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchResearchProjectDetail(
  projectId: string
): Promise<ResearchProjectDetailResponse> {
  return apiRequest<ResearchProjectDetailResponse>(`/research/projects/${projectId}`, {
    method: "GET",
  });
}

export async function createResearchProject(payload: {
  title: string;
  abstract: string;
  detailed_description?: string | null;
  internal_notes?: string | null;
  research_area: string;
  research_category: ResearchCategory;
  department_id: string;
  academic_program_id?: string | null;
  academic_term_id?: string | null;
  pi_user_id?: string | null;
  start_date: string;
  planned_end_date: string;
  confidentiality_level: ResearchConfidentialityLevel;
}): Promise<ResearchProjectDetailResponse> {
  return apiRequest<ResearchProjectDetailResponse>("/research/projects", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function updateResearchProject(
  projectId: string,
  payload: Record<string, unknown>
): Promise<ResearchProjectDetailResponse> {
  return apiRequest<ResearchProjectDetailResponse>(`/research/projects/${projectId}`, {
    method: "PATCH",
    requireCsrf: true,
    body: payload,
  });
}

export async function transitionResearchProjectStatus(
  projectId: string,
  payload: {
    status: ResearchProjectStatus;
    reason?: string | null;
    actual_completion_date?: string | null;
  }
): Promise<ResearchProjectDetailResponse> {
  return apiRequest<ResearchProjectDetailResponse>(`/research/projects/${projectId}/status`, {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function fetchResearchProjectTeam(
  projectId: string
): Promise<ResearchTeamMemberItem[]> {
  return apiRequest<ResearchTeamMemberItem[]>(`/research/projects/${projectId}/team`, {
    method: "GET",
  });
}

export async function addResearchTeamMember(
  projectId: string,
  payload: {
    participant_type: ResearchParticipantType;
    role_in_project: ResearchTeamRole;
    user_id?: string | null;
    student_id?: string | null;
    employee_id?: string | null;
    external_name?: string | null;
    external_email?: string | null;
    external_affiliation?: string | null;
    external_orcid?: string | null;
    start_date: string;
    end_date?: string | null;
    notes?: string | null;
  }
): Promise<ResearchTeamMemberItem> {
  return apiRequest<ResearchTeamMemberItem>(`/research/projects/${projectId}/team`, {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function updateResearchTeamMember(
  projectId: string,
  memberId: string,
  payload: {
    role_in_project?: ResearchTeamRole;
    start_date?: string;
    end_date?: string | null;
    clear_end_date?: boolean;
    is_active?: boolean;
    notes?: string | null;
  }
): Promise<ResearchTeamMemberItem> {
  return apiRequest<ResearchTeamMemberItem>(`/research/projects/${projectId}/team/${memberId}`, {
    method: "PATCH",
    requireCsrf: true,
    body: payload,
  });
}

// ---------------------------------------------------------------------------
// Proposals & Review
// ---------------------------------------------------------------------------

export async function fetchResearchProposals(params?: {
  status?: ResearchProposalStatus;
  department_id?: string;
  project_id?: string;
  search?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<ResearchProposalItem>> {
  return apiRequest<PaginatedResponse<ResearchProposalItem>>(
    `/research/proposals${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchResearchProposalDetail(
  proposalId: string
): Promise<ResearchProposalDetailResponse> {
  return apiRequest<ResearchProposalDetailResponse>(`/research/proposals/${proposalId}`, {
    method: "GET",
  });
}

export async function createResearchProposal(payload: {
  project_id?: string | null;
  department_id: string;
  title: string;
  abstract: string;
  research_area: string;
  estimated_budget: string;
  requested_funding_amount: string;
  currency: string;
}): Promise<ResearchProposalDetailResponse> {
  return apiRequest<ResearchProposalDetailResponse>("/research/proposals", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function updateResearchProposal(
  proposalId: string,
  payload: Record<string, unknown>
): Promise<ResearchProposalDetailResponse> {
  return apiRequest<ResearchProposalDetailResponse>(`/research/proposals/${proposalId}`, {
    method: "PATCH",
    requireCsrf: true,
    body: payload,
  });
}

export async function submitResearchProposal(
  proposalId: string
): Promise<ResearchProposalDetailResponse> {
  return apiRequest<ResearchProposalDetailResponse>(`/research/proposals/${proposalId}/submit`, {
    method: "POST",
    requireCsrf: true,
  });
}

export async function reviseResearchProposal(
  proposalId: string,
  reason?: string | null
): Promise<ResearchProposalDetailResponse> {
  return apiRequest<ResearchProposalDetailResponse>(`/research/proposals/${proposalId}/revise`, {
    method: "POST",
    requireCsrf: true,
    body: { reason: reason || null },
  });
}

export async function assignResearchProposalReviewer(
  proposalId: string,
  payload: {
    reviewer_user_id: string;
    start_review?: boolean;
    internal_notes?: string | null;
  }
): Promise<ResearchProposalDetailResponse> {
  return apiRequest<ResearchProposalDetailResponse>(
    `/research/proposals/${proposalId}/assign-reviewer`,
    {
      method: "POST",
      requireCsrf: true,
      body: payload,
    }
  );
}

export async function recordResearchProposalReviewNote(
  proposalId: string,
  payload: {
    applicant_feedback?: string | null;
    internal_reviewer_notes?: string | null;
  }
): Promise<ResearchProposalDetailResponse> {
  return apiRequest<ResearchProposalDetailResponse>(
    `/research/proposals/${proposalId}/review-note`,
    {
      method: "POST",
      requireCsrf: true,
      body: payload,
    }
  );
}

export async function decideResearchProposal(
  proposalId: string,
  payload: {
    decision: ResearchProposalDecision;
    decision_reason: string;
    applicant_feedback?: string | null;
    internal_reviewer_notes?: string | null;
  }
): Promise<ResearchProposalDetailResponse> {
  return apiRequest<ResearchProposalDetailResponse>(`/research/proposals/${proposalId}/decide`, {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

// ---------------------------------------------------------------------------
// Funding Awards & Allocations
// ---------------------------------------------------------------------------

export async function fetchResearchFundingAwards(params?: {
  project_id?: string;
  status?: ResearchFundingStatus;
  funding_type?: ResearchFundingType;
  search?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<ResearchFundingAwardItem>> {
  return apiRequest<PaginatedResponse<ResearchFundingAwardItem>>(
    `/research/funding/awards${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchResearchFundingAwardDetail(
  awardId: string
): Promise<ResearchFundingAwardDetailResponse> {
  return apiRequest<ResearchFundingAwardDetailResponse>(`/research/funding/awards/${awardId}`, {
    method: "GET",
  });
}

export async function createResearchFundingAward(payload: {
  project_id: string;
  proposal_id?: string | null;
  funding_source: string;
  funding_type: ResearchFundingType;
  sponsor_name: string;
  award_reference_number: string;
  awarded_amount: string;
  currency: string;
  start_date: string;
  end_date: string;
  status: "draft" | "active";
  finance_cost_center_code?: string | null;
  notes?: string | null;
}): Promise<ResearchFundingAwardDetailResponse> {
  return apiRequest<ResearchFundingAwardDetailResponse>("/research/funding/awards", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function createResearchFundingAllocation(
  awardId: string,
  payload: {
    budget_head: ResearchBudgetHead;
    description?: string | null;
    fiscal_year?: string | null;
    allocated_amount: string;
    utilized_amount?: string;
  }
): Promise<ResearchFundingAllocationItem> {
  return apiRequest<ResearchFundingAllocationItem>(
    `/research/funding/awards/${awardId}/allocations`,
    {
      method: "POST",
      requireCsrf: true,
      body: payload,
    }
  );
}

export async function updateResearchFundingAllocation(
  allocationId: string,
  payload: {
    description?: string | null;
    allocated_amount?: string;
    utilized_amount?: string;
    status?: ResearchAllocationStatus;
  }
): Promise<ResearchFundingAllocationItem> {
  return apiRequest<ResearchFundingAllocationItem>(
    `/research/funding/allocations/${allocationId}`,
    {
      method: "PATCH",
      requireCsrf: true,
      body: payload,
    }
  );
}

// ---------------------------------------------------------------------------
// Milestones & Deliverables
// ---------------------------------------------------------------------------

export async function fetchResearchMilestones(params?: {
  project_id?: string;
  status?: ResearchMilestoneStatus;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<ResearchMilestoneItem>> {
  return apiRequest<PaginatedResponse<ResearchMilestoneItem>>(
    `/research/milestones${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createResearchMilestone(payload: {
  project_id: string;
  title: string;
  description?: string | null;
  responsible_member_id?: string | null;
  planned_due_date: string;
}): Promise<ResearchMilestoneItem> {
  return apiRequest<ResearchMilestoneItem>("/research/milestones", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function submitResearchMilestoneDeliverable(
  milestoneId: string,
  payload: {
    deliverable_description: string;
    evidence_reference_code?: string | null;
    evidence_summary?: string | null;
  }
): Promise<ResearchMilestoneItem> {
  return apiRequest<ResearchMilestoneItem>(`/research/milestones/${milestoneId}/submit`, {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function reviewResearchMilestone(
  milestoneId: string,
  payload: {
    decision: "approved" | "revision_requested";
    review_feedback?: string | null;
    actual_completion_date?: string | null;
  }
): Promise<ResearchMilestoneItem> {
  return apiRequest<ResearchMilestoneItem>(`/research/milestones/${milestoneId}/review`, {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

// ---------------------------------------------------------------------------
// Publications & Outputs
// ---------------------------------------------------------------------------

export async function fetchResearchPublications(params?: {
  project_id?: string;
  output_type?: ResearchOutputType;
  verification_status?: ResearchPublicationVerificationStatus;
  search?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<ResearchPublicationItem>> {
  return apiRequest<PaginatedResponse<ResearchPublicationItem>>(
    `/research/publications${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createResearchPublication(payload: {
  project_id?: string | null;
  department_id: string;
  title: string;
  output_type: ResearchOutputType;
  publication_date?: string | null;
  publication_year?: number | null;
  doi?: string | null;
  external_identifier?: string | null;
  venue_name?: string | null;
  publisher?: string | null;
  volume_issue_pages?: string | null;
  public_summary?: string | null;
  is_public_metadata?: boolean;
  internal_notes?: string | null;
  submit_for_verification?: boolean;
  authors: Array<{
    team_member_id?: string | null;
    user_id?: string | null;
    author_name: string;
    author_order: number;
    is_corresponding?: boolean;
    affiliation?: string | null;
  }>;
}): Promise<ResearchPublicationItem> {
  return apiRequest<ResearchPublicationItem>("/research/publications", {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}

export async function verifyResearchPublication(
  publicationId: string,
  payload: {
    verification_status: "verified" | "needs_revision" | "rejected";
    verification_notes?: string | null;
  }
): Promise<ResearchPublicationItem> {
  return apiRequest<ResearchPublicationItem>(`/research/publications/${publicationId}/verify`, {
    method: "POST",
    requireCsrf: true,
    body: payload,
  });
}
