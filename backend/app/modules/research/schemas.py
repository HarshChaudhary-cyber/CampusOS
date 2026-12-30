"""Pydantic v2 DTOs for Research & Institutional Development Management (`CAMPUSOS-021`)."""

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ResearchCategory = Literal[
    "basic_research",
    "applied_research",
    "experimental_development",
    "institutional_grant",
    "consultancy",
    "innovation",
]
ProjectStatus = Literal[
    "draft",
    "submitted",
    "under_review",
    "approved",
    "active",
    "suspended",
    "completed",
    "rejected",
    "cancelled",
]
ConfidentialityLevel = Literal["public", "internal", "confidential", "restricted"]

ParticipantType = Literal["faculty", "employee", "student", "external_collaborator"]
ProjectTeamRole = Literal[
    "principal_investigator",
    "co_investigator",
    "researcher",
    "student_researcher",
    "external_collaborator",
    "advisor",
]

ProposalStatus = Literal["draft", "submitted", "under_review", "approved", "rejected"]
ProposalDecision = Literal["approved", "rejected"]

FundingType = Literal[
    "internal_seed",
    "government_grant",
    "industry_sponsored",
    "international_grant",
    "philanthropic",
    "consultancy",
    "other",
]
FundingStatus = Literal["draft", "active", "on_hold", "completed", "cancelled"]
BudgetHead = Literal[
    "equipment",
    "consumables",
    "travel",
    "fellowship_stipend",
    "manpower",
    "publication_fee",
    "overhead",
    "other",
]
AllocationStatus = Literal["active", "exhausted", "closed"]

MilestoneStatus = Literal["pending", "in_progress", "submitted", "completed", "cancelled"]
MilestoneSubmissionState = Literal["not_submitted", "submitted", "approved", "revision_requested"]
MilestoneReviewDecision = Literal["approved", "revision_requested"]

OutputType = Literal[
    "journal_article",
    "conference_paper",
    "book",
    "book_chapter",
    "patent_reference",
    "dataset",
    "other",
]
PublicationVerificationStatus = Literal[
    "unverified",
    "pending_verification",
    "verified",
    "needs_revision",
    "rejected",
]

_DOI_RE = re.compile(r"^10\.\d{4,9}/[-._;()/:A-Za-z0-9]+$")
_UNSAFE_EVIDENCE_RE = re.compile(
    r"^(file://|[A-Za-z]:[/\\]|/etc/|/var/|/tmp/|https?://)", re.IGNORECASE
)


def _clean_opt_str(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split()).strip()
    return cleaned or None


def _clean_opt_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _validate_currency(value: str) -> str:
    cleaned = value.strip().upper()
    if len(cleaned) != 3 or not cleaned.isalpha():
        raise ValueError("Currency must be a 3-letter ISO-4217 uppercase code (e.g. INR).")
    return cleaned


def _validate_money_scale(value: Decimal, *, allow_zero: bool) -> Decimal:
    if isinstance(value, float):  # defensive against untyped float coercion
        raise ValueError("Monetary values must be exact decimals, not floats.")
    if not value.is_finite():
        raise ValueError("Monetary amount must be finite.")
    exp = value.as_tuple().exponent
    if isinstance(exp, int) and exp < -2:
        raise ValueError("Monetary amount supports at most 2 decimal places (no silent rounding).")
    if value < Decimal("0"):
        raise ValueError("Monetary amount must not be negative.")
    if not allow_zero and value <= Decimal("0"):
        raise ValueError("Monetary amount must be greater than zero.")
    return value.quantize(Decimal("0.01"))


def _validate_evidence_ref(value: str | None) -> str | None:
    cleaned = _clean_opt_str(value)
    if cleaned is None:
        return None
    if _UNSAFE_EVIDENCE_RE.match(cleaned) or ".." in cleaned:
        raise ValueError(
            "Evidence reference must be an institutional reference code or document ID, "
            "not a local file path or untrusted URL."
        )
    return cleaned


def _validate_doi(value: str | None) -> str | None:
    cleaned = _clean_opt_str(value)
    if cleaned is None:
        return None
    lower = cleaned.lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if lower.startswith(prefix):
            cleaned = cleaned[len(prefix) :].strip()
            break
    if not _DOI_RE.match(cleaned):
        raise ValueError("DOI must follow standard format (e.g. 10.1000/xyz123).")
    return cleaned


# ---------------------------------------------------------------------------
# Lookup / Reference Options
# ---------------------------------------------------------------------------


class ResearchDepartmentOption(BaseModel):
    id: UUID
    code: str
    name: str


class ResearchProgramOption(BaseModel):
    id: UUID
    code: str
    name: str
    department_id: UUID


class ResearchTermOption(BaseModel):
    id: UUID
    code: str
    name: str
    academic_year_id: UUID


class ResearchAcademicOptionsResponse(BaseModel):
    programs: list[ResearchProgramOption]
    terms: list[ResearchTermOption]


class ResearchParticipantCandidateItem(BaseModel):
    user_id: UUID
    membership_id: UUID
    full_name: str
    email: str
    participant_type: Literal["faculty", "employee", "student"]
    employee_id: UUID | None = None
    faculty_profile_id: UUID | None = None
    student_id: UUID | None = None
    student_number: str | None = None
    department_id: UUID | None = None
    designation: str | None = None


# ---------------------------------------------------------------------------
# Research Projects & Team Membership
# ---------------------------------------------------------------------------


class ProjectCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3, max_length=240)
    abstract: str = Field(min_length=10, max_length=8000)
    detailed_description: str | None = Field(default=None, max_length=20000)
    internal_notes: str | None = Field(default=None, max_length=4000)
    research_area: str = Field(min_length=2, max_length=120)
    research_category: ResearchCategory = "applied_research"
    department_id: UUID
    academic_program_id: UUID | None = None
    academic_term_id: UUID | None = None
    pi_user_id: UUID | None = None
    start_date: date
    planned_end_date: date
    confidentiality_level: ConfidentialityLevel = "internal"

    @field_validator("title", "research_area")
    @classmethod
    def _v_short(cls, v: str) -> str:
        c = _clean_opt_str(v)
        if not c:
            raise ValueError("Value must not be blank.")
        return c

    @field_validator("abstract", "detailed_description", "internal_notes")
    @classmethod
    def _v_text(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)

    @model_validator(mode="after")
    def _v_dates(self) -> "ProjectCreateRequest":
        if self.planned_end_date < self.start_date:
            raise ValueError("planned_end_date must be on or after start_date.")
        return self


class ProjectUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=3, max_length=240)
    abstract: str | None = Field(default=None, min_length=10, max_length=8000)
    detailed_description: str | None = Field(default=None, max_length=20000)
    internal_notes: str | None = Field(default=None, max_length=4000)
    research_area: str | None = Field(default=None, min_length=2, max_length=120)
    research_category: ResearchCategory | None = None
    department_id: UUID | None = None
    academic_program_id: UUID | None = None
    clear_academic_program: bool = False
    academic_term_id: UUID | None = None
    clear_academic_term: bool = False
    start_date: date | None = None
    planned_end_date: date | None = None
    confidentiality_level: ConfidentialityLevel | None = None

    @field_validator("title", "research_area")
    @classmethod
    def _v_short(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)

    @field_validator("abstract", "detailed_description", "internal_notes")
    @classmethod
    def _v_text(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class ProjectStatusTransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: ProjectStatus
    reason: str | None = Field(default=None, max_length=1000)
    actual_completion_date: date | None = None

    @field_validator("reason")
    @classmethod
    def _v_reason(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)

    @model_validator(mode="after")
    def _v_req(self) -> "ProjectStatusTransitionRequest":
        if self.status in ("rejected", "suspended", "cancelled") and (
            not self.reason or len(self.reason.strip()) < 3
        ):
            raise ValueError(f"Transitioning to '{self.status}' requires a clear reason.")
        return self


class ProjectTeamMemberCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    participant_type: ParticipantType
    role_in_project: ProjectTeamRole
    user_id: UUID | None = None
    student_id: UUID | None = None
    employee_id: UUID | None = None
    external_name: str | None = Field(default=None, max_length=200)
    external_email: str | None = Field(default=None, max_length=320)
    external_affiliation: str | None = Field(default=None, max_length=240)
    external_orcid: str | None = Field(default=None, max_length=64)
    start_date: date
    end_date: date | None = None
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("external_name", "external_affiliation", "external_orcid")
    @classmethod
    def _v_ext(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)

    @field_validator("external_email")
    @classmethod
    def _v_ext_email(cls, v: str | None) -> str | None:
        c = _clean_opt_str(v)
        return c.lower() if c else None

    @field_validator("notes")
    @classmethod
    def _v_notes(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)

    @model_validator(mode="after")
    def _v_member(self) -> "ProjectTeamMemberCreateRequest":
        if self.end_date is not None and self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date.")
        if self.participant_type == "external_collaborator":
            if self.user_id or self.student_id or self.employee_id:
                raise ValueError(
                    "External collaborators cannot link internal user, employee, or student IDs."
                )
            if not self.external_name or len(self.external_name) < 2:
                raise ValueError("External collaborator requires external_name.")
            if not self.external_affiliation or len(self.external_affiliation) < 2:
                raise ValueError("External collaborator requires external_affiliation.")
            if self.role_in_project == "principal_investigator":
                raise ValueError("Principal investigator must be an internal faculty/employee.")
        else:
            if not self.user_id:
                raise ValueError(f"{self.participant_type} team member requires user_id.")
            if self.external_name or self.external_email or self.external_affiliation:
                raise ValueError("Internal participants must not provide external identity fields.")
            if self.participant_type == "student" and self.role_in_project not in (
                "student_researcher",
                "researcher",
            ):
                raise ValueError(
                    "Student team members may only hold student_researcher or researcher role."
                )
        return self


class ProjectTeamMemberUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_in_project: ProjectTeamRole | None = None
    start_date: date | None = None
    end_date: date | None = None
    clear_end_date: bool = False
    is_active: bool | None = None
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("notes")
    @classmethod
    def _v_notes(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class ProjectItem(BaseModel):
    id: UUID
    tenant_id: UUID
    project_code: str
    title: str
    abstract: str
    detailed_description: str | None = None
    internal_notes: str | None = None
    research_area: str
    research_category: ResearchCategory
    department_id: UUID
    department_code: str | None = None
    department_name: str | None = None
    academic_program_id: UUID | None = None
    academic_program_code: str | None = None
    academic_program_name: str | None = None
    academic_term_id: UUID | None = None
    academic_term_code: str | None = None
    academic_term_name: str | None = None
    pi_user_id: UUID
    pi_name: str | None = None
    pi_membership_id: UUID
    pi_employee_id: UUID | None = None
    pi_faculty_profile_id: UUID | None = None
    start_date: date
    planned_end_date: date
    actual_completion_date: date | None = None
    status: ProjectStatus
    confidentiality_level: ConfidentialityLevel
    status_reason: str | None = None
    submitted_at: datetime | None = None
    approved_at: datetime | None = None
    activated_at: datetime | None = None
    suspended_at: datetime | None = None
    completed_at: datetime | None = None
    rejected_at: datetime | None = None
    cancelled_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ProjectListResponse(BaseModel):
    items: list[ProjectItem]
    total: int
    limit: int
    offset: int


class ProjectTeamMemberItem(BaseModel):
    id: UUID
    tenant_id: UUID
    project_id: UUID
    participant_type: ParticipantType
    role_in_project: ProjectTeamRole
    user_id: UUID | None = None
    member_name: str
    member_email: str | None = None
    membership_id: UUID | None = None
    employee_id: UUID | None = None
    faculty_profile_id: UUID | None = None
    student_id: UUID | None = None
    student_number: str | None = None
    external_name: str | None = None
    external_email: str | None = None
    external_affiliation: str | None = None
    external_orcid: str | None = None
    start_date: date
    end_date: date | None = None
    is_active: bool
    notes: str | None = None
    created_at: datetime
    updated_at: datetime


class ProjectStatusHistoryItem(BaseModel):
    id: UUID
    from_status: str | None = None
    to_status: str
    actor_user_id: UUID | None = None
    actor_name: str | None = None
    reason: str | None = None
    created_at: datetime


class ProjectDetailResponse(BaseModel):
    project: ProjectItem
    team_members: list[ProjectTeamMemberItem]
    status_history: list[ProjectStatusHistoryItem]


# ---------------------------------------------------------------------------
# Proposals & Review
# ---------------------------------------------------------------------------


class ProposalCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: UUID | None = None
    department_id: UUID
    title: str = Field(min_length=3, max_length=240)
    abstract: str = Field(min_length=10, max_length=8000)
    research_area: str = Field(min_length=2, max_length=120)
    estimated_budget: Decimal
    requested_funding_amount: Decimal
    currency: str = Field(default="INR", min_length=3, max_length=12)

    @field_validator("title", "research_area")
    @classmethod
    def _v_short(cls, v: str) -> str:
        c = _clean_opt_str(v)
        if not c:
            raise ValueError("Value must not be blank.")
        return c

    @field_validator("abstract")
    @classmethod
    def _v_abs(cls, v: str) -> str:
        c = _clean_opt_text(v)
        if not c or len(c) < 10:
            raise ValueError("Abstract must contain at least 10 characters.")
        return c

    @field_validator("currency")
    @classmethod
    def _v_curr(cls, v: str) -> str:
        return _validate_currency(v)

    @field_validator("estimated_budget", "requested_funding_amount")
    @classmethod
    def _v_amt(cls, v: Decimal) -> Decimal:
        return _validate_money_scale(v, allow_zero=True)

    @model_validator(mode="after")
    def _v_budget(self) -> "ProposalCreateRequest":
        if self.requested_funding_amount > self.estimated_budget:
            raise ValueError("requested_funding_amount cannot exceed estimated_budget.")
        return self


class ProposalUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: UUID | None = None
    clear_project: bool = False
    department_id: UUID | None = None
    title: str | None = Field(default=None, min_length=3, max_length=240)
    abstract: str | None = Field(default=None, min_length=10, max_length=8000)
    research_area: str | None = Field(default=None, min_length=2, max_length=120)
    estimated_budget: Decimal | None = None
    requested_funding_amount: Decimal | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=12)

    @field_validator("title", "research_area")
    @classmethod
    def _v_short(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)

    @field_validator("abstract")
    @classmethod
    def _v_abs(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)

    @field_validator("currency")
    @classmethod
    def _v_curr(cls, v: str | None) -> str | None:
        return _validate_currency(v) if v is not None else None

    @field_validator("estimated_budget", "requested_funding_amount")
    @classmethod
    def _v_amt(cls, v: Decimal | None) -> Decimal | None:
        return _validate_money_scale(v, allow_zero=True) if v is not None else None


class ProposalAssignReviewerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reviewer_user_id: UUID
    start_review: bool = True
    internal_notes: str | None = Field(default=None, max_length=2000)

    @field_validator("internal_notes")
    @classmethod
    def _v_notes(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class ProposalReviewNoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    applicant_feedback: str | None = Field(default=None, max_length=4000)
    internal_reviewer_notes: str | None = Field(default=None, max_length=4000)

    @field_validator("applicant_feedback", "internal_reviewer_notes")
    @classmethod
    def _v_notes(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)

    @model_validator(mode="after")
    def _v_any(self) -> "ProposalReviewNoteRequest":
        if not self.applicant_feedback and not self.internal_reviewer_notes:
            raise ValueError("Provide applicant_feedback and/or internal_reviewer_notes.")
        return self


class ProposalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: ProposalDecision
    decision_reason: str = Field(min_length=3, max_length=2000)
    applicant_feedback: str | None = Field(default=None, max_length=4000)
    internal_reviewer_notes: str | None = Field(default=None, max_length=4000)

    @field_validator("decision_reason", "applicant_feedback", "internal_reviewer_notes")
    @classmethod
    def _v_text(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)

    @model_validator(mode="after")
    def _v_reason(self) -> "ProposalDecisionRequest":
        if not self.decision_reason or len(self.decision_reason.strip()) < 3:
            raise ValueError("decision_reason must contain at least 3 characters.")
        return self


class ProposalReviseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _v_reason(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class ProposalItem(BaseModel):
    id: UUID
    tenant_id: UUID
    proposal_code: str
    project_id: UUID | None = None
    project_code: str | None = None
    project_title: str | None = None
    department_id: UUID
    department_code: str | None = None
    department_name: str | None = None
    submitted_by_user_id: UUID
    submitted_by_name: str | None = None
    title: str
    abstract: str
    research_area: str
    estimated_budget: str
    requested_funding_amount: str
    currency: str
    version_number: int
    submission_date: date | None = None
    submitted_at: datetime | None = None
    status: ProposalStatus
    assigned_reviewer_user_id: UUID | None = None
    assigned_reviewer_name: str | None = None
    review_decision: ProposalDecision | None = None
    decision_reason: str | None = None
    applicant_feedback: str | None = None
    internal_reviewer_notes: str | None = None
    decided_by_user_id: UUID | None = None
    decided_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ProposalListResponse(BaseModel):
    items: list[ProposalItem]
    total: int
    limit: int
    offset: int


class ProposalVersionItem(BaseModel):
    id: UUID
    version_number: int
    title: str
    abstract: str
    research_area: str
    estimated_budget: str
    requested_funding_amount: str
    currency: str
    created_at: datetime


class ProposalReviewHistoryItem(BaseModel):
    id: UUID
    version_number: int
    event_type: str
    from_status: str | None = None
    to_status: str
    decision: str | None = None
    decision_reason: str | None = None
    applicant_feedback: str | None = None
    internal_reviewer_notes: str | None = None
    reviewer_user_id: UUID | None = None
    reviewer_name: str | None = None
    actor_user_id: UUID | None = None
    actor_name: str | None = None
    created_at: datetime


class ProposalDetailResponse(BaseModel):
    proposal: ProposalItem
    versions: list[ProposalVersionItem]
    reviews: list[ProposalReviewHistoryItem]


# ---------------------------------------------------------------------------
# Funding Awards & Allocations
# ---------------------------------------------------------------------------


class FundingAwardCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: UUID
    proposal_id: UUID | None = None
    funding_source: str = Field(min_length=2, max_length=160)
    funding_type: FundingType
    sponsor_name: str = Field(min_length=2, max_length=200)
    award_reference_number: str = Field(min_length=2, max_length=80)
    awarded_amount: Decimal
    currency: str = Field(default="INR", min_length=3, max_length=12)
    start_date: date
    end_date: date
    status: Literal["draft", "active"] = "active"
    finance_cost_center_code: str | None = Field(default=None, max_length=64)
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator(
        "funding_source",
        "sponsor_name",
        "award_reference_number",
        "finance_cost_center_code",
    )
    @classmethod
    def _v_str(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)

    @field_validator("notes")
    @classmethod
    def _v_notes(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)

    @field_validator("currency")
    @classmethod
    def _v_curr(cls, v: str) -> str:
        return _validate_currency(v)

    @field_validator("awarded_amount")
    @classmethod
    def _v_amt(cls, v: Decimal) -> Decimal:
        return _validate_money_scale(v, allow_zero=False)

    @model_validator(mode="after")
    def _v_dates(self) -> "FundingAwardCreateRequest":
        if self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date.")
        return self


class FundingAwardUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    funding_source: str | None = Field(default=None, min_length=2, max_length=160)
    sponsor_name: str | None = Field(default=None, min_length=2, max_length=200)
    awarded_amount: Decimal | None = None
    end_date: date | None = None
    status: FundingStatus | None = None
    finance_cost_center_code: str | None = Field(default=None, max_length=64)
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("funding_source", "sponsor_name", "finance_cost_center_code")
    @classmethod
    def _v_str(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)

    @field_validator("notes")
    @classmethod
    def _v_notes(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)

    @field_validator("awarded_amount")
    @classmethod
    def _v_amt(cls, v: Decimal | None) -> Decimal | None:
        return _validate_money_scale(v, allow_zero=False) if v is not None else None


class FundingAllocationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    budget_head: BudgetHead
    description: str | None = Field(default=None, max_length=240)
    fiscal_year: str | None = Field(default=None, max_length=16)
    allocated_amount: Decimal
    utilized_amount: Decimal = Decimal("0.00")

    @field_validator("description", "fiscal_year")
    @classmethod
    def _v_str(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)

    @field_validator("allocated_amount", "utilized_amount")
    @classmethod
    def _v_amt(cls, v: Decimal) -> Decimal:
        return _validate_money_scale(v, allow_zero=True)

    @model_validator(mode="after")
    def _v_util(self) -> "FundingAllocationCreateRequest":
        if self.utilized_amount > self.allocated_amount:
            raise ValueError("utilized_amount cannot exceed allocated_amount.")
        return self


class FundingAllocationUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str | None = Field(default=None, max_length=240)
    allocated_amount: Decimal | None = None
    utilized_amount: Decimal | None = None
    status: AllocationStatus | None = None

    @field_validator("description")
    @classmethod
    def _v_str(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)

    @field_validator("allocated_amount", "utilized_amount")
    @classmethod
    def _v_amt(cls, v: Decimal | None) -> Decimal | None:
        return _validate_money_scale(v, allow_zero=True) if v is not None else None


class FundingAllocationItem(BaseModel):
    id: UUID
    tenant_id: UUID
    award_id: UUID
    budget_head: BudgetHead
    description: str | None = None
    fiscal_year: str | None = None
    allocated_amount: str
    utilized_amount: str
    remaining_amount: str
    currency: str
    status: AllocationStatus
    created_at: datetime
    updated_at: datetime


class FundingAwardItem(BaseModel):
    id: UUID
    tenant_id: UUID
    award_code: str
    project_id: UUID
    project_code: str | None = None
    project_title: str | None = None
    proposal_id: UUID | None = None
    department_id: UUID
    department_code: str | None = None
    department_name: str | None = None
    funding_source: str
    funding_type: FundingType
    sponsor_name: str
    award_reference_number: str
    awarded_amount: str
    allocated_total: str
    utilized_total: str
    unallocated_amount: str
    currency: str
    start_date: date
    end_date: date
    status: FundingStatus
    finance_cost_center_code: str | None = None
    notes: str | None = None
    created_at: datetime
    updated_at: datetime


class FundingAwardDetailResponse(BaseModel):
    award: FundingAwardItem
    allocations: list[FundingAllocationItem]


class FundingAwardListResponse(BaseModel):
    items: list[FundingAwardItem]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Milestones & Deliverables
# ---------------------------------------------------------------------------


class MilestoneCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: UUID
    title: str = Field(min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    responsible_member_id: UUID | None = None
    planned_due_date: date

    @field_validator("title")
    @classmethod
    def _v_title(cls, v: str) -> str:
        c = _clean_opt_str(v)
        if not c or len(c) < 3:
            raise ValueError("Milestone title must contain at least 3 characters.")
        return c

    @field_validator("description")
    @classmethod
    def _v_desc(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class MilestoneUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    responsible_member_id: UUID | None = None
    clear_responsible_member: bool = False
    planned_due_date: date | None = None
    status: Literal["pending", "in_progress", "cancelled"] | None = None

    @field_validator("title")
    @classmethod
    def _v_title(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)

    @field_validator("description")
    @classmethod
    def _v_desc(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class MilestoneDeliverableSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deliverable_description: str = Field(min_length=5, max_length=4000)
    evidence_reference_code: str | None = Field(default=None, max_length=120)
    evidence_summary: str | None = Field(default=None, max_length=2000)

    @field_validator("deliverable_description", "evidence_summary")
    @classmethod
    def _v_text(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)

    @field_validator("evidence_reference_code")
    @classmethod
    def _v_ref(cls, v: str | None) -> str | None:
        return _validate_evidence_ref(v)


class MilestoneReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: MilestoneReviewDecision
    review_feedback: str | None = Field(default=None, max_length=2000)
    actual_completion_date: date | None = None

    @field_validator("review_feedback")
    @classmethod
    def _v_text(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)

    @model_validator(mode="after")
    def _v_decision(self) -> "MilestoneReviewRequest":
        if self.decision == "revision_requested" and (
            not self.review_feedback or len(self.review_feedback.strip()) < 3
        ):
            raise ValueError("Requesting milestone revision requires review_feedback.")
        return self


class MilestoneItem(BaseModel):
    id: UUID
    tenant_id: UUID
    project_id: UUID
    project_code: str | None = None
    project_title: str | None = None
    title: str
    description: str | None = None
    responsible_member_id: UUID | None = None
    responsible_member_name: str | None = None
    planned_due_date: date
    actual_completion_date: date | None = None
    status: MilestoneStatus
    submission_state: MilestoneSubmissionState
    deliverable_description: str | None = None
    evidence_reference_code: str | None = None
    evidence_summary: str | None = None
    review_feedback: str | None = None
    submitted_at: datetime | None = None
    reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class MilestoneListResponse(BaseModel):
    items: list[MilestoneItem]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Publications & Outputs
# ---------------------------------------------------------------------------


class PublicationAuthorInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    team_member_id: UUID | None = None
    user_id: UUID | None = None
    author_name: str = Field(min_length=2, max_length=200)
    author_order: int = Field(default=1, ge=1, le=200)
    is_corresponding: bool = False
    affiliation: str | None = Field(default=None, max_length=240)

    @field_validator("author_name", "affiliation")
    @classmethod
    def _v_str(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)


class PublicationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: UUID | None = None
    department_id: UUID
    title: str = Field(min_length=3, max_length=300)
    output_type: OutputType
    publication_date: date | None = None
    publication_year: int | None = Field(default=None, ge=1900, le=2100)
    doi: str | None = Field(default=None, max_length=160)
    external_identifier: str | None = Field(default=None, max_length=160)
    venue_name: str | None = Field(default=None, max_length=240)
    publisher: str | None = Field(default=None, max_length=200)
    volume_issue_pages: str | None = Field(default=None, max_length=120)
    public_summary: str | None = Field(default=None, max_length=4000)
    is_public_metadata: bool = True
    internal_notes: str | None = Field(default=None, max_length=2000)
    submit_for_verification: bool = False
    authors: list[PublicationAuthorInput] = Field(min_length=1, max_length=50)

    @field_validator(
        "title", "external_identifier", "venue_name", "publisher", "volume_issue_pages"
    )
    @classmethod
    def _v_str(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)

    @field_validator("doi")
    @classmethod
    def _v_doi(cls, v: str | None) -> str | None:
        return _validate_doi(v)

    @field_validator("public_summary", "internal_notes")
    @classmethod
    def _v_text(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)

    @model_validator(mode="after")
    def _v_authors_and_year(self) -> "PublicationCreateRequest":
        orders = [a.author_order for a in self.authors]
        if len(set(orders)) != len(orders):
            raise ValueError("Publication authors must have unique author_order values.")
        if self.publication_date and self.publication_year is None:
            self.publication_year = self.publication_date.year
        return self


class PublicationUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=3, max_length=300)
    publication_date: date | None = None
    publication_year: int | None = Field(default=None, ge=1900, le=2100)
    doi: str | None = Field(default=None, max_length=160)
    external_identifier: str | None = Field(default=None, max_length=160)
    venue_name: str | None = Field(default=None, max_length=240)
    publisher: str | None = Field(default=None, max_length=200)
    volume_issue_pages: str | None = Field(default=None, max_length=120)
    public_summary: str | None = Field(default=None, max_length=4000)
    is_public_metadata: bool | None = None
    internal_notes: str | None = Field(default=None, max_length=2000)
    submit_for_verification: bool | None = None

    @field_validator(
        "title", "external_identifier", "venue_name", "publisher", "volume_issue_pages"
    )
    @classmethod
    def _v_str(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)

    @field_validator("doi")
    @classmethod
    def _v_doi(cls, v: str | None) -> str | None:
        return _validate_doi(v)

    @field_validator("public_summary", "internal_notes")
    @classmethod
    def _v_text(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class PublicationVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verification_status: Literal["verified", "needs_revision", "rejected"]
    verification_notes: str | None = Field(default=None, max_length=2000)

    @field_validator("verification_notes")
    @classmethod
    def _v_notes(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)

    @model_validator(mode="after")
    def _v_notes_req(self) -> "PublicationVerifyRequest":
        if self.verification_status in ("needs_revision", "rejected") and (
            not self.verification_notes or len(self.verification_notes.strip()) < 3
        ):
            raise ValueError(
                f"Marking publication '{self.verification_status}' requires verification_notes."
            )
        return self


class PublicationAuthorItem(BaseModel):
    id: UUID
    team_member_id: UUID | None = None
    user_id: UUID | None = None
    author_name: str
    author_order: int
    is_corresponding: bool
    affiliation: str | None = None


class PublicationItem(BaseModel):
    id: UUID
    tenant_id: UUID
    output_code: str
    project_id: UUID | None = None
    project_code: str | None = None
    project_title: str | None = None
    department_id: UUID
    department_code: str | None = None
    department_name: str | None = None
    title: str
    output_type: OutputType
    publication_date: date | None = None
    publication_year: int | None = None
    doi: str | None = None
    external_identifier: str | None = None
    venue_name: str | None = None
    publisher: str | None = None
    volume_issue_pages: str | None = None
    public_summary: str | None = None
    is_public_metadata: bool
    internal_notes: str | None = None
    verification_status: PublicationVerificationStatus
    verification_notes: str | None = None
    verified_by_user_id: UUID | None = None
    verified_at: datetime | None = None
    authors: list[PublicationAuthorItem] = []
    created_at: datetime
    updated_at: datetime


class PublicationListResponse(BaseModel):
    items: list[PublicationItem]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Summary, Reports & Audit Events
# ---------------------------------------------------------------------------


class ResearchCurrencyTotal(BaseModel):
    currency: str
    awarded_total: str
    allocated_total: str
    utilized_total: str


class ResearchDepartmentSummary(BaseModel):
    department_id: UUID
    department_code: str
    department_name: str
    project_count: int
    active_project_count: int
    proposal_count: int
    verified_publication_count: int


class ResearchSummaryResponse(BaseModel):
    total_projects: int
    active_projects: int
    pending_review_projects: int
    total_proposals: int
    pending_review_proposals: int
    total_funding_awards: int
    total_milestones: int
    pending_milestone_reviews: int
    total_publications: int
    verified_publications: int
    funding_totals_by_currency: list[ResearchCurrencyTotal]


class ResearchReportsResponse(BaseModel):
    summary: ResearchSummaryResponse
    projects_by_status: dict[str, int]
    proposals_by_status: dict[str, int]
    publications_by_type: dict[str, int]
    publications_by_verification: dict[str, int]
    department_breakdown: list[ResearchDepartmentSummary]


class ResearchAuditEventItem(BaseModel):
    id: UUID
    entity_type: str
    entity_id: UUID
    actor_user_id: UUID | None = None
    actor_name: str | None = None
    action: str
    previous_value_json: dict[str, Any] | None = None
    new_value_json: dict[str, Any] | None = None
    reason: str | None = None
    correlation_id: str | None = None
    created_at: datetime


class ResearchAuditListResponse(BaseModel):
    items: list[ResearchAuditEventItem]
    total: int
    limit: int
    offset: int
