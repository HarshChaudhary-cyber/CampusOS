import re
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

EmployeeType = Literal["faculty", "administrative", "technical", "support", "other"]
EmploymentStatus = Literal["draft", "active", "on_leave", "suspended", "terminated"]
EmploymentType = Literal["permanent", "contract", "visiting", "temporary", "other"]
AcademicRank = Literal[
    "professor",
    "associate_professor",
    "assistant_professor",
    "lecturer",
    "visiting_faculty",
    "emeritus",
    "other",
]
FacultyStatus = Literal["active", "on_leave", "inactive", "retired"]
EmploymentHistoryEventType = Literal[
    "initial_appointment",
    "profile_update",
    "designation_change",
    "department_transfer",
    "employment_type_change",
    "status_change",
    "leave_change",
    "suspension",
    "termination",
    "reactivation",
]
HrSortField = Literal["full_name_asc", "employee_number_asc", "joining_date_desc"]

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^[0-9+\-() ]{7,32}$")


def _clean_required(value: str, *, field_label: str) -> str:
    cleaned = " ".join(value.split())
    if not cleaned:
        raise ValueError(f"{field_label} cannot be blank.")
    return cleaned


def _clean_optional(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


def _normalize_optional_email(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if not _EMAIL_RE.match(cleaned):
        raise ValueError("Invalid institutional work email format.")
    return cleaned


def _normalize_optional_phone(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if not _PHONE_RE.match(cleaned):
        raise ValueError("Invalid phone number format.")
    digits = re.sub(r"[^0-9]", "", cleaned)
    if not (7 <= len(digits) <= 15):
        raise ValueError("Phone number must contain between 7 and 15 digits.")
    return f"+{digits}" if cleaned.startswith("+") else digits


class FacultyProfileInlineInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    academic_rank: AcademicRank = "assistant_professor"
    highest_qualification: str | None = Field(default=None, max_length=200)
    specialization: str | None = Field(default=None, max_length=240)
    research_interests: str | None = Field(default=None, max_length=2000)
    professional_bio: str | None = Field(default=None, max_length=4000)
    orcid_or_scholar_id: str | None = Field(default=None, max_length=120)
    faculty_joining_date: date | None = None
    faculty_status: FacultyStatus = "active"
    is_eligible_for_teaching: bool = True

    @field_validator(
        "highest_qualification",
        "specialization",
        "research_interests",
        "professional_bio",
        "orcid_or_scholar_id",
        mode="before",
    )
    @classmethod
    def clean_opt(cls, v: str | None) -> str | None:
        return _clean_optional(v)

    @model_validator(mode="after")
    def validate_eligibility_consistency(self) -> "FacultyProfileInlineInput":
        if self.faculty_status != "active":
            if (
                "is_eligible_for_teaching" in self.model_fields_set
                and self.is_eligible_for_teaching
            ):
                raise ValueError(
                    "Only active faculty profiles can be marked eligible for teaching."
                )
            self.is_eligible_for_teaching = False
        return self


class EmployeeCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    employee_number: str | None = Field(default=None, max_length=40)
    user_id: UUID | None = None
    membership_id: UUID | None = None
    department_id: UUID
    reporting_manager_employee_id: UUID | None = None
    full_name: str = Field(min_length=2, max_length=200)
    preferred_name: str | None = Field(default=None, max_length=120)
    employee_type: EmployeeType
    employment_status: Literal["draft", "active"] = "active"
    employment_type: EmploymentType = "permanent"
    designation: str = Field(min_length=2, max_length=120)
    job_title: str = Field(min_length=2, max_length=160)
    work_email: str | None = Field(default=None, max_length=320)
    work_phone: str | None = Field(default=None, max_length=32)
    office_location: str | None = Field(default=None, max_length=120)
    joining_date: date
    notes: str | None = Field(default=None, max_length=2000)
    reason: str | None = Field(default=None, max_length=500)
    faculty_profile: FacultyProfileInlineInput | None = None

    @field_validator("employee_number", mode="before")
    @classmethod
    def clean_emp_no(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip().upper()
        if not cleaned:
            return None
        if not re.match(r"^[A-Z0-9][A-Z0-9\-_]{2,39}$", cleaned):
            raise ValueError(
                "employee_number must contain 3-40 alphanumeric, hyphen, or underscore characters."
            )
        return cleaned

    @field_validator("full_name")
    @classmethod
    def clean_name(cls, v: str) -> str:
        return _clean_required(v, field_label="full_name")

    @field_validator("designation")
    @classmethod
    def clean_desig(cls, v: str) -> str:
        return _clean_required(v, field_label="designation")

    @field_validator("job_title")
    @classmethod
    def clean_job(cls, v: str) -> str:
        return _clean_required(v, field_label="job_title")

    @field_validator("preferred_name", "office_location", "notes", "reason", mode="before")
    @classmethod
    def clean_opts(cls, v: str | None) -> str | None:
        return _clean_optional(v)

    @field_validator("work_email", mode="before")
    @classmethod
    def check_email(cls, v: str | None) -> str | None:
        return _normalize_optional_email(v)

    @field_validator("work_phone", mode="before")
    @classmethod
    def check_phone(cls, v: str | None) -> str | None:
        return _normalize_optional_phone(v)

    @model_validator(mode="after")
    def validate_faculty_block(self) -> "EmployeeCreateRequest":
        if self.faculty_profile is not None and self.employee_type != "faculty":
            raise ValueError(
                "faculty_profile can only be supplied when employee_type is 'faculty'."
            )
        if (
            self.faculty_profile is not None
            and self.employment_status == "draft"
            and (
                self.faculty_profile.faculty_status == "active"
                or self.faculty_profile.is_eligible_for_teaching
            )
        ):
            raise ValueError(
                "Draft employees cannot initialize with active or teaching-eligible "
                "faculty profiles."
            )
        return self


class EmployeeUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: UUID | None = None
    membership_id: UUID | None = None
    reporting_manager_employee_id: UUID | None = None
    full_name: str | None = Field(default=None, min_length=2, max_length=200)
    preferred_name: str | None = Field(default=None, max_length=120)
    employment_type: EmploymentType | None = None
    designation: str | None = Field(default=None, min_length=2, max_length=120)
    job_title: str | None = Field(default=None, min_length=2, max_length=160)
    work_email: str | None = Field(default=None, max_length=320)
    work_phone: str | None = Field(default=None, max_length=32)
    office_location: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=2000)
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("full_name")
    @classmethod
    def clean_name(cls, v: str | None) -> str | None:
        return _clean_required(v, field_label="full_name") if v is not None else None

    @field_validator("designation")
    @classmethod
    def clean_desig(cls, v: str | None) -> str | None:
        return _clean_required(v, field_label="designation") if v is not None else None

    @field_validator("job_title")
    @classmethod
    def clean_job(cls, v: str | None) -> str | None:
        return _clean_required(v, field_label="job_title") if v is not None else None

    @field_validator("preferred_name", "office_location", "notes", "reason", mode="before")
    @classmethod
    def clean_opts(cls, v: str | None) -> str | None:
        return _clean_optional(v)

    @field_validator("work_email", mode="before")
    @classmethod
    def check_email(cls, v: str | None) -> str | None:
        return _normalize_optional_email(v)

    @field_validator("work_phone", mode="before")
    @classmethod
    def check_phone(cls, v: str | None) -> str | None:
        return _normalize_optional_phone(v)


class EmployeeStatusTransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_status: EmploymentStatus
    effective_date: date | None = None
    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("reason")
    @classmethod
    def clean_reason(cls, v: str) -> str:
        cleaned = " ".join(v.split())
        if len(cleaned) < 5:
            raise ValueError("Reason must be at least 5 non-space characters.")
        return cleaned


class EmployeeDepartmentTransferRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: UUID
    reporting_manager_employee_id: UUID | None = None
    update_reporting_manager: bool = False
    effective_date: date | None = None
    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("reason")
    @classmethod
    def clean_reason(cls, v: str) -> str:
        cleaned = " ".join(v.split())
        if len(cleaned) < 5:
            raise ValueError("Department transfer reason must be at least 5 characters.")
        return cleaned


class FacultyProfileCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    employee_id: UUID
    academic_rank: AcademicRank = "assistant_professor"
    highest_qualification: str | None = Field(default=None, max_length=200)
    specialization: str | None = Field(default=None, max_length=240)
    research_interests: str | None = Field(default=None, max_length=2000)
    professional_bio: str | None = Field(default=None, max_length=4000)
    orcid_or_scholar_id: str | None = Field(default=None, max_length=120)
    faculty_joining_date: date | None = None
    faculty_status: FacultyStatus = "active"
    is_eligible_for_teaching: bool = True

    @field_validator(
        "highest_qualification",
        "specialization",
        "research_interests",
        "professional_bio",
        "orcid_or_scholar_id",
        mode="before",
    )
    @classmethod
    def clean_opts(cls, v: str | None) -> str | None:
        return _clean_optional(v)

    @model_validator(mode="after")
    def validate_eligibility_consistency(self) -> "FacultyProfileCreateRequest":
        if self.faculty_status != "active":
            if (
                "is_eligible_for_teaching" in self.model_fields_set
                and self.is_eligible_for_teaching
            ):
                raise ValueError(
                    "Only active faculty profiles can be marked eligible for teaching."
                )
            self.is_eligible_for_teaching = False
        return self


class FacultyProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    academic_rank: AcademicRank | None = None
    highest_qualification: str | None = Field(default=None, max_length=200)
    specialization: str | None = Field(default=None, max_length=240)
    research_interests: str | None = Field(default=None, max_length=2000)
    professional_bio: str | None = Field(default=None, max_length=4000)
    orcid_or_scholar_id: str | None = Field(default=None, max_length=120)
    faculty_joining_date: date | None = None
    faculty_status: FacultyStatus | None = None
    is_eligible_for_teaching: bool | None = None

    @field_validator(
        "highest_qualification",
        "specialization",
        "research_interests",
        "professional_bio",
        "orcid_or_scholar_id",
        mode="before",
    )
    @classmethod
    def clean_opts(cls, v: str | None) -> str | None:
        return _clean_optional(v)

    @model_validator(mode="after")
    def validate_eligibility_consistency(self) -> "FacultyProfileCreateRequest":
        if self.faculty_status != "active":
            if (
                "is_eligible_for_teaching" in self.model_fields_set
                and self.is_eligible_for_teaching
            ):
                raise ValueError(
                    "Only active faculty profiles can be marked eligible for teaching."
                )
            self.is_eligible_for_teaching = False
        return self


# ---------------------------------------------------------------------------
# Response DTOs
# ---------------------------------------------------------------------------


class FacultyProfileSummary(BaseModel):
    id: UUID
    employee_id: UUID
    department_id: UUID
    department_code: str
    department_name: str
    academic_rank: AcademicRank
    highest_qualification: str | None
    specialization: str | None
    research_interests: str | None
    professional_bio: str | None
    orcid_or_scholar_id: str | None
    faculty_joining_date: date
    faculty_status: FacultyStatus
    is_eligible_for_teaching: bool
    created_at: datetime
    updated_at: datetime


class FacultyProfileItem(FacultyProfileSummary):
    employee_number: str
    full_name: str
    preferred_name: str | None
    work_email: str | None
    user_id: UUID | None
    employment_status: EmploymentStatus
    designation: str


class FacultyListResponse(BaseModel):
    items: list[FacultyProfileItem]
    total: int
    limit: int
    offset: int


class EmployeeItem(BaseModel):
    id: UUID
    employee_number: str
    user_id: UUID | None
    membership_id: UUID | None
    department_id: UUID
    department_code: str
    department_name: str
    reporting_manager_employee_id: UUID | None
    reporting_manager_name: str | None
    full_name: str
    preferred_name: str | None
    employee_type: EmployeeType
    employment_status: EmploymentStatus
    employment_type: EmploymentType
    designation: str
    job_title: str
    work_email: str | None
    work_phone: str | None
    office_location: str | None
    joining_date: date
    employment_end_date: date | None
    has_faculty_profile: bool
    faculty_status: FacultyStatus | None
    created_at: datetime
    updated_at: datetime


class EmployeeDetailItem(EmployeeItem):
    notes: str | None
    faculty_profile: FacultyProfileSummary | None


class EmployeeListResponse(BaseModel):
    items: list[EmployeeItem]
    total: int
    limit: int
    offset: int


class EmploymentHistoryItem(BaseModel):
    id: UUID
    employee_id: UUID
    event_type: EmploymentHistoryEventType
    effective_date: date
    previous_values_json: dict[str, object] | None
    new_values_json: dict[str, object] | None
    reason: str | None
    actor_user_id: UUID | None
    actor_name: str | None
    created_at: datetime


class EmploymentHistoryListResponse(BaseModel):
    items: list[EmploymentHistoryItem]
    total: int
    limit: int
    offset: int


class EligibleFacultyHrItem(BaseModel):
    employee_id: UUID
    employee_number: str
    user_id: UUID
    full_name: str
    work_email: str | None
    department_id: UUID
    department_code: str
    department_name: str
    academic_rank: AcademicRank
    specialization: str | None


class EligibleFacultyHrListResponse(BaseModel):
    items: list[EligibleFacultyHrItem]
    total: int


class LinkableUserItem(BaseModel):
    user_id: UUID
    membership_id: UUID
    email: str
    full_name: str
    role_keys: list[str]
    already_linked_employee_id: UUID | None


class LinkableUserListResponse(BaseModel):
    items: list[LinkableUserItem]
    total: int


class DepartmentHeadcountItem(BaseModel):
    department_id: UUID
    department_code: str
    department_name: str
    total_employees: int
    active_employees: int
    active_faculty: int


class HrReportSummaryResponse(BaseModel):
    total_employees: int
    active_employees: int
    on_leave_employees: int
    suspended_employees: int
    terminated_employees: int
    draft_employees: int
    active_faculty_profiles: int
    unlinked_staff_count: int
    department_breakdown: list[DepartmentHeadcountItem]


class HrAuditEventItem(BaseModel):
    id: UUID
    entity_type: Literal["employee", "faculty_profile"]
    entity_id: UUID
    actor_user_id: UUID | None
    action: str
    previous_value_json: dict[str, object] | None
    new_value_json: dict[str, object] | None
    reason: str | None
    correlation_id: str | None
    created_at: datetime


class HrAuditEventListResponse(BaseModel):
    items: list[HrAuditEventItem]
    total: int
    limit: int
    offset: int


class MyHrProfileResponse(BaseModel):
    employee: EmployeeDetailItem | None
    history: list[EmploymentHistoryItem]
