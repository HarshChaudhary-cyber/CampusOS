import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

EmployerRelationshipStatus = Literal[
    "prospective",
    "active_partner",
    "preferred",
    "on_hold",
    "inactive",
]
ActiveInactiveStatus = Literal["active", "inactive"]
OpportunityType = Literal[
    "full_time",
    "internship",
    "graduate_trainee",
    "apprenticeship",
    "contract",
    "other",
]
WorkMode = Literal["onsite", "hybrid", "remote"]
CompensationInterval = Literal["annual", "monthly", "hourly", "total", "unpaid"]
OpportunityStatus = Literal["draft", "open", "closed", "filled", "cancelled", "archived"]
DriveStatus = Literal[
    "draft",
    "scheduled",
    "open",
    "in_progress",
    "completed",
    "cancelled",
    "archived",
]
EligibilityStatus = Literal["eligible", "ineligible", "requires_review"]
ApplicationStatus = Literal[
    "draft",
    "submitted",
    "shortlisted",
    "rejected",
    "selected",
    "offer_issued",
    "offer_accepted",
    "offer_declined",
    "placed",
    "withdrawn",
]
InterviewStageType = Literal[
    "screening",
    "aptitude_test",
    "technical",
    "hr",
    "case_study",
    "panel",
    "other",
]
InterviewMode = Literal["in_person", "online_link", "phone", "panel_room", "other"]
InterviewStatus = Literal["scheduled", "rescheduled", "completed", "cancelled", "no_show"]
InterviewOutcome = Literal["pending", "passed", "failed", "on_hold"]
OfferStatus = Literal[
    "pending_student_response",
    "accepted",
    "declined",
    "withdrawn",
    "expired",
    "verified_placed",
]
OutcomeVerificationStatus = Literal["pending_verification", "verified", "revoked"]

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


def _clean_opt_str(value: str | None) -> str | None:
    if value is None:
        return None
    trimmed = " ".join(value.strip().split())
    return trimmed or None


def _clean_opt_text(value: str | None) -> str | None:
    if value is None:
        return None
    trimmed = value.strip()
    return trimmed or None


def _normalize_currency(value: str | None) -> str | None:
    if value is None:
        return None
    trimmed = value.strip().upper()
    if not trimmed:
        return None
    if not _CURRENCY_RE.match(trimmed):
        raise ValueError("compensation_currency must be a valid 3-letter ISO currency code.")
    return trimmed


class EmployerContactCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(min_length=2, max_length=160)
    designation: str | None = Field(default=None, max_length=120)
    email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=32)
    is_primary: bool = False
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("full_name")
    @classmethod
    def _v_name(cls, v: str) -> str:
        c = _clean_opt_str(v)
        if not c or len(c) < 2:
            raise ValueError("Contact name must contain at least 2 characters.")
        return c

    @field_validator("designation", "email", "phone", "notes")
    @classmethod
    def _v_opts(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)


class EmployerContactUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(default=None, min_length=2, max_length=160)
    designation: str | None = Field(default=None, max_length=120)
    email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=32)
    is_primary: bool | None = None
    status: ActiveInactiveStatus | None = None
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("full_name", "designation", "email", "phone", "notes")
    @classmethod
    def _v_opts(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)


class EmployerContactItem(BaseModel):
    id: UUID
    tenant_id: UUID
    employer_id: UUID
    full_name: str
    designation: str | None
    email: str | None
    phone: str | None
    is_primary: bool
    status: ActiveInactiveStatus
    notes: str | None
    created_at: datetime
    updated_at: datetime


class EmployerCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=200)
    industry: str = Field(min_length=2, max_length=120)
    website: str | None = Field(default=None, max_length=320)
    business_email: str | None = Field(default=None, max_length=320)
    business_phone: str | None = Field(default=None, max_length=32)
    city: str | None = Field(default=None, max_length=120)
    state_region: str | None = Field(default=None, max_length=120)
    country_code: str | None = Field(default=None, max_length=8)
    address: str | None = Field(default=None, max_length=320)
    description: str | None = Field(default=None, max_length=4000)
    relationship_status: EmployerRelationshipStatus = "active_partner"

    @field_validator("name", "industry")
    @classmethod
    def _v_req(cls, v: str) -> str:
        c = _clean_opt_str(v)
        if not c or len(c) < 2:
            raise ValueError("Value must contain at least 2 characters.")
        return c

    @field_validator(
        "website",
        "business_email",
        "business_phone",
        "city",
        "state_region",
        "address",
    )
    @classmethod
    def _v_opt(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)

    @field_validator("country_code")
    @classmethod
    def _v_cc(cls, v: str | None) -> str | None:
        c = _clean_opt_str(v)
        return c.upper() if c else None

    @field_validator("description")
    @classmethod
    def _v_desc(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class EmployerUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=200)
    industry: str | None = Field(default=None, min_length=2, max_length=120)
    website: str | None = Field(default=None, max_length=320)
    business_email: str | None = Field(default=None, max_length=320)
    business_phone: str | None = Field(default=None, max_length=32)
    city: str | None = Field(default=None, max_length=120)
    state_region: str | None = Field(default=None, max_length=120)
    country_code: str | None = Field(default=None, max_length=8)
    address: str | None = Field(default=None, max_length=320)
    description: str | None = Field(default=None, max_length=4000)
    relationship_status: EmployerRelationshipStatus | None = None
    status: ActiveInactiveStatus | None = None

    @field_validator("name", "industry")
    @classmethod
    def _v_names(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)

    @field_validator(
        "website",
        "business_email",
        "business_phone",
        "city",
        "state_region",
        "address",
    )
    @classmethod
    def _v_opt(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)

    @field_validator("country_code")
    @classmethod
    def _v_cc(cls, v: str | None) -> str | None:
        c = _clean_opt_str(v)
        return c.upper() if c else None

    @field_validator("description")
    @classmethod
    def _v_desc(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class EmployerItem(BaseModel):
    id: UUID
    tenant_id: UUID
    employer_code: str
    name: str
    industry: str
    website: str | None
    business_email: str | None = None
    business_phone: str | None = None
    city: str | None
    state_region: str | None
    country_code: str | None
    address: str | None
    description: str | None
    relationship_status: EmployerRelationshipStatus
    status: ActiveInactiveStatus
    contacts: list[EmployerContactItem] = []
    created_at: datetime
    updated_at: datetime


class EmployerListResponse(BaseModel):
    items: list[EmployerItem]
    total: int
    limit: int
    offset: int


class OpportunityCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    employer_id: UUID
    academic_year_id: UUID | None = None
    department_id: UUID | None = None
    title: str = Field(min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    opportunity_type: OpportunityType = "full_time"
    work_mode: WorkMode = "onsite"
    location: str | None = Field(default=None, max_length=160)
    required_skills: list[str] = Field(default_factory=list, max_length=40)
    eligible_department_ids: list[UUID] = Field(default_factory=list, max_length=50)
    eligible_program_ids: list[UUID] = Field(default_factory=list, max_length=50)
    eligible_cohorts: list[str] = Field(default_factory=list, max_length=30)
    min_cgpa: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("10"))
    min_percentage_score: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("100"))
    max_active_backlogs: int | None = Field(default=None, ge=0, le=50)
    compensation_amount: Decimal | None = Field(default=None, ge=Decimal("0"))
    compensation_currency: str | None = Field(default=None, max_length=3)
    compensation_interval: CompensationInterval = "annual"
    vacancy_count: int | None = Field(default=None, ge=1, le=5000)
    applications_open_at: datetime
    applications_close_at: datetime

    @field_validator("title", "location")
    @classmethod
    def _v_str(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)

    @field_validator("description")
    @classmethod
    def _v_desc(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)

    @field_validator("required_skills", "eligible_cohorts")
    @classmethod
    def _v_lists(cls, v: list[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for item in v:
            cleaned = _clean_opt_str(item)
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                out.append(cleaned[:80])
        return out

    @field_validator("compensation_currency")
    @classmethod
    def _v_curr(cls, v: str | None) -> str | None:
        return _normalize_currency(v)

    @model_validator(mode="after")
    def _v_rules(self) -> "OpportunityCreateRequest":
        if self.applications_close_at <= self.applications_open_at:
            raise ValueError("applications_close_at must be later than applications_open_at.")
        if self.compensation_interval == "unpaid":
            if self.compensation_amount is not None:
                raise ValueError("Unpaid opportunities must not set compensation_amount.")
        elif self.compensation_amount is not None and not self.compensation_currency:
            raise ValueError(
                "compensation_currency is required whenever compensation_amount is provided."
            )
        return self


class OpportunityUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    academic_year_id: UUID | None = None
    department_id: UUID | None = None
    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    opportunity_type: OpportunityType | None = None
    work_mode: WorkMode | None = None
    location: str | None = Field(default=None, max_length=160)
    required_skills: list[str] | None = Field(default=None, max_length=40)
    eligible_department_ids: list[UUID] | None = Field(default=None, max_length=50)
    eligible_program_ids: list[UUID] | None = Field(default=None, max_length=50)
    eligible_cohorts: list[str] | None = Field(default=None, max_length=30)
    min_cgpa: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("10"))
    min_percentage_score: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("100"))
    max_active_backlogs: int | None = Field(default=None, ge=0, le=50)
    compensation_amount: Decimal | None = Field(default=None, ge=Decimal("0"))
    compensation_currency: str | None = Field(default=None, max_length=3)
    compensation_interval: CompensationInterval | None = None
    vacancy_count: int | None = Field(default=None, ge=1, le=5000)
    applications_open_at: datetime | None = None
    applications_close_at: datetime | None = None

    @field_validator("title", "location")
    @classmethod
    def _v_str(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)

    @field_validator("description")
    @classmethod
    def _v_desc(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)

    @field_validator("compensation_currency")
    @classmethod
    def _v_curr(cls, v: str | None) -> str | None:
        return _normalize_currency(v)


class OpportunityTransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_status: OpportunityStatus
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def _v_reason(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class OpportunityItem(BaseModel):
    id: UUID
    tenant_id: UUID
    opportunity_code: str
    employer_id: UUID
    employer_name: str
    employer_industry: str
    academic_year_id: UUID | None
    department_id: UUID | None
    title: str
    description: str | None
    opportunity_type: OpportunityType
    work_mode: WorkMode
    location: str | None
    required_skills: list[str]
    eligible_department_ids: list[UUID]
    eligible_program_ids: list[UUID]
    eligible_cohorts: list[str]
    min_cgpa: str | None
    min_percentage_score: str | None
    max_active_backlogs: int | None
    compensation_amount: str | None
    compensation_currency: str | None
    compensation_interval: CompensationInterval
    vacancy_count: int | None
    accepted_count: int
    remaining_vacancies: int | None
    applications_open_at: datetime
    applications_close_at: datetime
    status: OpportunityStatus
    scope_classification: Literal["institution_wide", "department_scoped"] = "institution_wide"
    criteria_version: int
    created_at: datetime
    updated_at: datetime


class OpportunityListResponse(BaseModel):
    items: list[OpportunityItem]
    total: int
    limit: int
    offset: int


class DriveCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    employer_id: UUID | None = None
    academic_year_id: UUID | None = None
    name: str = Field(min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    application_open_at: datetime
    application_close_at: datetime
    drive_start_date: date | None = None
    drive_end_date: date | None = None
    instructions: str | None = Field(default=None, max_length=4000)
    opportunity_ids: list[UUID] = Field(default_factory=list, max_length=50)
    participating_department_ids: list[UUID] = Field(default_factory=list, max_length=50)
    participating_program_ids: list[UUID] = Field(default_factory=list, max_length=50)
    eligible_cohorts: list[str] = Field(default_factory=list, max_length=30)
    min_cgpa_override: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("10"))
    min_percentage_override: Decimal | None = Field(
        default=None, ge=Decimal("0"), le=Decimal("100")
    )
    max_backlogs_override: int | None = Field(default=None, ge=0, le=50)

    @field_validator("name")
    @classmethod
    def _v_name(cls, v: str) -> str:
        c = _clean_opt_str(v)
        if not c or len(c) < 3:
            raise ValueError("Drive name must contain at least 3 characters.")
        return c

    @field_validator("description", "instructions")
    @classmethod
    def _v_text(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)

    @model_validator(mode="after")
    def _v_dates(self) -> "DriveCreateRequest":
        if self.application_close_at <= self.application_open_at:
            raise ValueError("application_close_at must be later than application_open_at.")
        if (
            self.drive_start_date is not None
            and self.drive_end_date is not None
            and self.drive_end_date < self.drive_start_date
        ):
            raise ValueError("drive_end_date must not precede drive_start_date.")
        return self


class DriveUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    application_open_at: datetime | None = None
    application_close_at: datetime | None = None
    drive_start_date: date | None = None
    drive_end_date: date | None = None
    instructions: str | None = Field(default=None, max_length=4000)
    opportunity_ids: list[UUID] | None = Field(default=None, max_length=50)
    participating_department_ids: list[UUID] | None = Field(default=None, max_length=50)
    participating_program_ids: list[UUID] | None = Field(default=None, max_length=50)
    eligible_cohorts: list[str] | None = Field(default=None, max_length=30)
    min_cgpa_override: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("10"))
    min_percentage_override: Decimal | None = Field(
        default=None, ge=Decimal("0"), le=Decimal("100")
    )
    max_backlogs_override: int | None = Field(default=None, ge=0, le=50)

    @field_validator("name")
    @classmethod
    def _v_name(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)

    @field_validator("description", "instructions")
    @classmethod
    def _v_text(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class DriveTransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_status: DriveStatus
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def _v_reason(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class DriveLinkedOpportunitySummary(BaseModel):
    id: UUID
    opportunity_code: str
    title: str
    employer_name: str
    opportunity_type: OpportunityType
    status: OpportunityStatus
    scope_classification: Literal["institution_wide", "department_scoped"] = "institution_wide"


class DriveItem(BaseModel):
    id: UUID
    tenant_id: UUID
    drive_code: str
    employer_id: UUID | None
    employer_name: str | None
    academic_year_id: UUID | None
    name: str
    description: str | None
    application_open_at: datetime
    application_close_at: datetime
    drive_start_date: date | None
    drive_end_date: date | None
    instructions: str | None
    participating_department_ids: list[UUID]
    participating_program_ids: list[UUID]
    eligible_cohorts: list[str]
    min_cgpa_override: str | None
    min_percentage_override: str | None
    max_backlogs_override: int | None
    opportunities: list[DriveLinkedOpportunitySummary]
    status: DriveStatus
    scope_classification: Literal["institution_wide", "department_scoped"] = "institution_wide"
    criteria_version: int
    created_at: datetime
    updated_at: datetime


class DriveListResponse(BaseModel):
    items: list[DriveItem]
    total: int
    limit: int
    offset: int


class EligibilityReasonItem(BaseModel):
    rule: str
    status: Literal["passed", "failed", "unknown_requires_review"]
    message: str
    observed_value: str | None = None
    required_value: str | None = None


class EligibilityEvaluationResponse(BaseModel):
    student_id: UUID
    student_number: str
    opportunity_id: UUID
    drive_id: UUID | None
    eligibility_status: EligibilityStatus
    preliminary_status: EligibilityStatus = "requires_review"
    requires_staff_verification: bool = True
    verification_notice: str | None = None
    criteria_version: int
    evaluated_criteria: dict[str, Any]
    reasons: list[EligibilityReasonItem]
    can_submit_application: bool


class EligibilityVerificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    eligibility_status: Literal["eligible", "ineligible"]
    notes: str = Field(min_length=3, max_length=1000)

    @field_validator("notes")
    @classmethod
    def _v_notes(cls, v: str) -> str:
        c = _clean_opt_text(v)
        if not c or len(c) < 3:
            raise ValueError("Verification notes must contain at least 3 characters.")
        return c


class ApplicationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    opportunity_id: UUID
    drive_id: UUID | None = None
    student_statement: str | None = Field(default=None, max_length=2500)
    submit_immediately: bool = False

    @field_validator("student_statement")
    @classmethod
    def _v_stmt(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class ApplicationStaffReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_status: Literal["shortlisted", "rejected", "selected"]
    reason: str = Field(min_length=3, max_length=1000)
    staff_review_notes: str | None = Field(default=None, max_length=2000)

    @field_validator("reason", "staff_review_notes")
    @classmethod
    def _v_txt(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class ApplicationWithdrawRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def _v_reason(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class ApplicationStatusHistoryItem(BaseModel):
    id: UUID
    from_status: str | None
    to_status: str
    reason: str | None
    actor_user_id: UUID | None
    actor_name: str | None
    created_at: datetime


class ApplicationItem(BaseModel):
    id: UUID
    tenant_id: UUID
    application_number: str
    opportunity_id: UUID
    opportunity_code: str
    opportunity_title: str
    employer_id: UUID
    employer_name: str
    drive_id: UUID | None
    drive_code: str | None
    drive_name: str | None
    student_id: UUID
    student_number: str
    student_name: str
    department_id: UUID
    department_code: str
    program_id: UUID
    program_code: str
    eligibility_status: EligibilityStatus
    eligibility_reasons: list[EligibilityReasonItem]
    evaluated_criteria_version: int
    evaluated_criteria: dict[str, Any]
    is_eligibility_verified: bool = False
    pending_staff_verification: bool = False
    eligibility_verified_by_user_id: UUID | None = None
    eligibility_verified_at: datetime | None = None
    eligibility_verification_notes: str | None = None
    status: ApplicationStatus
    student_statement: str | None
    staff_review_notes: str | None = None
    submitted_at: datetime | None
    shortlisted_at: datetime | None
    rejected_at: datetime | None
    selected_at: datetime | None
    withdrawn_at: datetime | None
    decision_reason: str | None
    created_at: datetime
    updated_at: datetime


class ApplicationListResponse(BaseModel):
    items: list[ApplicationItem]
    total: int
    limit: int
    offset: int


class ApplicationDetailResponse(BaseModel):
    application: ApplicationItem
    history: list[ApplicationStatusHistoryItem]
    interviews: list["InterviewItem"]
    active_offer: "OfferItem | None"


class InterviewStageCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    opportunity_id: UUID
    drive_id: UUID | None = None
    stage_order: int = Field(ge=1, le=20)
    name: str = Field(min_length=2, max_length=120)
    stage_type: InterviewStageType = "technical"
    description: str | None = Field(default=None, max_length=1000)
    is_mandatory: bool = True

    @field_validator("name")
    @classmethod
    def _v_name(cls, v: str) -> str:
        c = _clean_opt_str(v)
        if not c or len(c) < 2:
            raise ValueError("Stage name must contain at least 2 characters.")
        return c


class InterviewStageItem(BaseModel):
    id: UUID
    tenant_id: UUID
    opportunity_id: UUID
    drive_id: UUID | None
    stage_order: int
    name: str
    stage_type: InterviewStageType
    description: str | None
    is_mandatory: bool
    status: Literal["active", "archived"]
    created_at: datetime


class InterviewScheduleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_id: UUID
    stage_id: UUID
    interviewer_user_id: UUID | None = None
    interviewer_name: str | None = Field(default=None, max_length=160)
    scheduled_start_at: datetime
    scheduled_end_at: datetime
    mode: InterviewMode = "in_person"
    location_or_instructions: str | None = Field(default=None, max_length=320)
    student_instructions: str | None = Field(default=None, max_length=1000)
    staff_notes: str | None = Field(default=None, max_length=2000)

    @field_validator(
        "interviewer_name", "location_or_instructions", "student_instructions", "staff_notes"
    )
    @classmethod
    def _v_txt(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)

    @model_validator(mode="after")
    def _v_window(self) -> "InterviewScheduleRequest":
        if self.scheduled_end_at <= self.scheduled_start_at:
            raise ValueError("scheduled_end_at must be after scheduled_start_at.")
        return self


class InterviewUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scheduled_start_at: datetime | None = None
    scheduled_end_at: datetime | None = None
    mode: InterviewMode | None = None
    location_or_instructions: str | None = Field(default=None, max_length=320)
    student_instructions: str | None = Field(default=None, max_length=1000)
    status: InterviewStatus | None = None
    outcome: InterviewOutcome | None = None
    staff_notes: str | None = Field(default=None, max_length=2000)


class InterviewItem(BaseModel):
    id: UUID
    tenant_id: UUID
    application_id: UUID
    application_number: str
    opportunity_id: UUID
    opportunity_title: str
    student_id: UUID
    student_name: str
    student_number: str
    stage_id: UUID
    stage_name: str
    stage_order: int
    interviewer_user_id: UUID | None
    interviewer_name: str | None
    scheduled_start_at: datetime
    scheduled_end_at: datetime
    mode: InterviewMode
    location_or_instructions: str | None
    student_instructions: str | None
    status: InterviewStatus
    outcome: InterviewOutcome
    staff_notes: str | None = None
    outcome_recorded_at: datetime | None
    created_at: datetime


class InterviewListResponse(BaseModel):
    items: list[InterviewItem]
    total: int
    limit: int
    offset: int


class OfferCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_id: UUID
    compensation_amount: Decimal | None = Field(default=None, ge=Decimal("0"))
    compensation_currency: str | None = Field(default=None, max_length=3)
    compensation_interval: CompensationInterval = "annual"
    offer_date: date
    response_deadline: date
    offer_terms_summary: str | None = Field(default=None, max_length=2000)
    staff_notes: str | None = Field(default=None, max_length=2000)

    @field_validator("compensation_currency")
    @classmethod
    def _v_curr(cls, v: str | None) -> str | None:
        return _normalize_currency(v)

    @model_validator(mode="after")
    def _v_offer(self) -> "OfferCreateRequest":
        if self.response_deadline < self.offer_date:
            raise ValueError("response_deadline must not precede offer_date.")
        if self.compensation_interval == "unpaid":
            if self.compensation_amount is not None:
                raise ValueError("Unpaid offers must not include compensation_amount.")
        elif self.compensation_amount is not None and not self.compensation_currency:
            raise ValueError("compensation_currency is required with compensation_amount.")
        return self


class OfferStudentRespondRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["accepted", "declined"]
    note: str | None = Field(default=None, max_length=1000)

    @field_validator("note")
    @classmethod
    def _v_note(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class OfferWithdrawRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_status: Literal["withdrawn", "expired"] = "withdrawn"
    reason: str = Field(min_length=3, max_length=1000)


class OfferItem(BaseModel):
    id: UUID
    tenant_id: UUID
    offer_number: str
    application_id: UUID
    application_number: str
    opportunity_id: UUID
    opportunity_title: str
    employer_id: UUID
    employer_name: str
    student_id: UUID
    student_number: str
    student_name: str
    compensation_amount: str | None
    compensation_currency: str | None
    compensation_interval: CompensationInterval
    offer_date: date
    response_deadline: date
    offer_terms_summary: str | None
    status: OfferStatus
    student_response_at: datetime | None
    student_response_note: str | None
    verified_by_user_id: UUID | None
    verified_at: datetime | None
    staff_notes: str | None = None
    created_at: datetime


class OfferListResponse(BaseModel):
    items: list[OfferItem]
    total: int
    limit: int
    offset: int


class OutcomeVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    offer_id: UUID
    outcome_category: OpportunityType | None = None
    verified_compensation_amount: Decimal | None = Field(default=None, ge=Decimal("0"))
    verified_compensation_currency: str | None = Field(default=None, max_length=3)
    joining_date: date | None = None
    verification_notes: str | None = Field(default=None, max_length=1000)

    @field_validator("verified_compensation_currency")
    @classmethod
    def _v_curr(cls, v: str | None) -> str | None:
        return _normalize_currency(v)

    @model_validator(mode="after")
    def _v_comp(self) -> "OutcomeVerifyRequest":
        if (
            self.verified_compensation_amount is not None
            and not self.verified_compensation_currency
        ):
            raise ValueError(
                "verified_compensation_currency is required with verified_compensation_amount."
            )
        return self


class OutcomeCorrectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verification_status: Literal["verified", "revoked"] | None = None
    joining_date: date | None = None
    verified_compensation_amount: Decimal | None = Field(default=None, ge=Decimal("0"))
    verified_compensation_currency: str | None = Field(default=None, max_length=3)
    verification_notes: str | None = Field(default=None, max_length=1000)
    correction_reason: str = Field(min_length=3, max_length=1000)

    @field_validator("verified_compensation_currency")
    @classmethod
    def _v_curr(cls, v: str | None) -> str | None:
        return _normalize_currency(v)


class OutcomeItem(BaseModel):
    id: UUID
    tenant_id: UUID
    outcome_number: str
    offer_id: UUID
    offer_number: str
    application_id: UUID
    opportunity_id: UUID
    opportunity_title: str
    employer_id: UUID
    employer_name: str
    student_id: UUID
    student_number: str
    student_name: str
    department_id: UUID
    department_code: str
    program_id: UUID
    program_code: str
    outcome_category: OpportunityType
    verification_status: OutcomeVerificationStatus
    verified_compensation_amount: str | None
    verified_compensation_currency: str | None
    joining_date: date | None
    verification_notes: str | None
    verified_by_user_id: UUID | None
    verified_at: datetime | None
    correction_reason: str | None
    last_corrected_at: datetime | None
    created_at: datetime


class OutcomeListResponse(BaseModel):
    items: list[OutcomeItem]
    total: int
    limit: int
    offset: int


class PlacementDepartmentBreakdownItem(BaseModel):
    department_id: UUID
    department_code: str
    department_name: str
    total_applications: int
    shortlisted_count: int
    offers_accepted: int
    verified_placements: int


class PlacementSummaryResponse(BaseModel):
    active_employers: int
    open_opportunities: int
    active_drives: int
    total_applications: int
    shortlisted_applications: int
    offers_issued: int
    offers_accepted: int
    verified_placements: int
    verified_internships: int
    department_breakdown: list[PlacementDepartmentBreakdownItem]


class PlacementAuditEventItem(BaseModel):
    id: UUID
    entity_type: str
    entity_id: UUID
    actor_user_id: UUID | None
    actor_name: str | None
    action: str
    previous_value_json: dict[str, Any] | None
    new_value_json: dict[str, Any] | None
    reason: str | None
    correlation_id: str | None
    created_at: datetime


class PlacementAuditListResponse(BaseModel):
    items: list[PlacementAuditEventItem]
    total: int
    limit: int
    offset: int
