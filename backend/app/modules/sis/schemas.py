import re
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

StudentStatus = Literal["enrolled", "on_leave", "graduated", "withdrawn", "suspended"]
AcademicAssociationStatus = Literal["active", "completed", "deferred", "discontinued"]

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^[0-9+\-() ]{7,32}$")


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


def _normalize_optional_email(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if not _EMAIL_RE.match(cleaned):
        raise ValueError("Invalid institutional email address format.")
    return cleaned


class StudentConvertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_id: UUID
    academic_year_id: UUID | None = None
    academic_term_id: UUID | None = None
    user_id: UUID | None = None
    preferred_name: str | None = Field(default=None, max_length=200)
    institutional_email: str | None = Field(default=None, max_length=320)
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("institutional_email", mode="before")
    @classmethod
    def check_email(cls, value: str | None) -> str | None:
        return _normalize_optional_email(value)


class StudentUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preferred_name: str | None = Field(default=None, max_length=200)
    institutional_email: str | None = Field(default=None, max_length=320)
    phone_number: str | None = Field(default=None, max_length=32)
    emergency_contact_name: str | None = Field(default=None, max_length=200)
    emergency_contact_phone: str | None = Field(default=None, max_length=32)
    status: StudentStatus | None = None

    @field_validator("institutional_email", mode="before")
    @classmethod
    def check_email(cls, value: str | None) -> str | None:
        return _normalize_optional_email(value)

    @field_validator("phone_number", "emergency_contact_phone", mode="before")
    @classmethod
    def check_phone(cls, value: str | None) -> str | None:
        return _normalize_optional_phone(value)


class StudentAcademicUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    academic_year_id: UUID | None = None
    academic_term_id: UUID | None = None
    cohort_label: str | None = Field(default=None, min_length=2, max_length=32)
    academic_status: AcademicAssociationStatus | None = None
    notes: str | None = Field(default=None, max_length=1000)


class StudentAcademicAssociationItem(BaseModel):
    id: UUID
    student_id: UUID
    department_id: UUID
    department_code: str
    department_name: str
    program_id: UUID
    program_code: str
    program_name: str
    academic_year_id: UUID | None
    academic_year_code: str | None
    academic_year_name: str | None
    academic_term_id: UUID | None
    academic_term_code: str | None
    academic_term_name: str | None
    cohort_label: str
    academic_status: str
    is_primary: bool
    effective_from: date
    notes: str | None
    created_at: datetime
    updated_at: datetime


class StudentSummaryItem(BaseModel):
    id: UUID
    tenant_id: UUID
    student_number: str
    full_name: str
    preferred_name: str | None
    status: str
    enrolled_at: datetime
    program_id: UUID
    program_code: str
    program_name: str
    department_id: UUID
    department_code: str
    department_name: str
    academic_year_id: UUID | None
    academic_year_code: str | None
    cohort_label: str
    academic_status: str
    created_at: datetime
    updated_at: datetime


class StudentDetailItem(StudentSummaryItem):
    admission_application_id: UUID
    application_number: str
    cycle_id: UUID
    cycle_code: str
    cycle_name: str
    applicant_id: UUID
    user_id: UUID | None
    institutional_email: str | None
    phone_number: str | None
    emergency_contact_name: str | None
    emergency_contact_phone: str | None
    created_by_user_id: UUID | None
    updated_by_user_id: UUID | None
    academic_associations: list[StudentAcademicAssociationItem]


class StudentListResponse(BaseModel):
    tenant_id: UUID
    items: list[StudentSummaryItem]
    total: int
    limit: int
    offset: int


class StudentAcademicAssociationListResponse(BaseModel):
    tenant_id: UUID
    student_id: UUID
    items: list[StudentAcademicAssociationItem]
