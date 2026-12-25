import math
import re
from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

AdmissionCycleStatus = Literal["draft", "scheduled", "open", "closed", "archived"]
ApplicantStatus = Literal["active", "inactive", "archived"]
ApplicationStatus = Literal[
    "draft",
    "submitted",
    "under_review",
    "approved",
    "rejected",
    "withdrawn",
]
FormFieldType = Literal["text", "textarea", "number", "integer", "boolean", "date", "select"]

_FIELD_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^\+?[0-9][0-9\s\-()]{6,20}$")
_COUNTRY_RE = re.compile(r"^[A-Za-z]{2}$")


class FormFieldSchema(BaseModel):
    """Safe, extensible single-field schema definition for admission forms."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=120)
    field_type: FormFieldType
    required: bool = False
    options: list[str] | None = Field(default=None, max_length=50)
    min_length: int | None = Field(default=None, ge=0, le=5000)
    max_length: int | None = Field(default=None, ge=1, le=5000)
    min_value: float | None = None
    max_value: float | None = None
    help_text: str | None = Field(default=None, max_length=250)

    @field_validator("key")
    @classmethod
    def validate_key(cls, value: str) -> str:
        cleaned = value.strip()
        if not _FIELD_KEY_RE.match(cleaned):
            raise ValueError(
                "Field key must start with a lowercase letter and contain only a-z, 0-9, or '_'."
            )
        return cleaned

    @model_validator(mode="after")
    def validate_constraints(self) -> "FormFieldSchema":
        if self.field_type == "select":
            if not self.options or not [o.strip() for o in self.options if o.strip()]:
                raise ValueError("select fields must define at least one non-empty option.")
            cleaned_opts = [o.strip() for o in self.options if o.strip()]
            if len(cleaned_opts) != len(set(cleaned_opts)):
                raise ValueError("select options must be unique.")
            self.options = cleaned_opts
        elif self.options is not None:
            raise ValueError("options may only be specified for 'select' fields.")

        if self.min_length is not None or self.max_length is not None:
            if self.field_type not in ("text", "textarea"):
                raise ValueError("min_length/max_length apply only to text and textarea fields.")
            if (
                self.min_length is not None
                and self.max_length is not None
                and self.min_length > self.max_length
            ):
                raise ValueError("min_length cannot exceed max_length.")

        if self.min_value is not None or self.max_value is not None:
            if self.field_type not in ("number", "integer"):
                raise ValueError("min_value/max_value apply only to number and integer fields.")
            if self.min_value is not None and not math.isfinite(self.min_value):
                raise ValueError("min_value must be finite.")
            if self.max_value is not None and not math.isfinite(self.max_value):
                raise ValueError("max_value must be finite.")
            if (
                self.min_value is not None
                and self.max_value is not None
                and self.min_value > self.max_value
            ):
                raise ValueError("min_value cannot exceed max_value.")

        return self


class FormSchemaDefinition(BaseModel):
    """Validated JSONB schema stored on each AdmissionCycle."""

    model_config = ConfigDict(extra="forbid")

    fields: list[FormFieldSchema] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def validate_unique_keys(self) -> "FormSchemaDefinition":
        seen: set[str] = set()
        for item in self.fields:
            if item.key in seen:
                raise ValueError(f"Duplicate form field key {item.key!r}.")
            seen.add(item.key)
        return self


def validate_submitted_form_data(
    raw_schema: dict[str, Any],
    raw_data: dict[str, Any],
    *,
    require_required: bool,
) -> tuple[dict[str, Any], list[str]]:
    """
    Validate submitted application answers against the cycle's validated `form_schema`.

    Returns `(normalized_data, error_messages)`. Never silently drops unknown keys so
    tampered/unexpected form properties fail closed cleanly.
    """
    schema = FormSchemaDefinition.model_validate(raw_schema)
    field_map = {f.key: f for f in schema.fields}
    errors: list[str] = []
    normalized: dict[str, Any] = {}

    unknown_keys = sorted(set(raw_data.keys()) - set(field_map.keys()))
    if unknown_keys:
        errors.append(f"Unexpected form fields not defined in cycle schema: {unknown_keys}.")

    for key, val in raw_data.items():
        if key not in field_map:
            continue
        field_def = field_map[key]
        if val is None:
            continue

        if field_def.field_type in ("text", "textarea"):
            if not isinstance(val, str):
                errors.append(f"Field '{key}' must be a string.")
                continue
            cleaned = val.strip()
            max_len = field_def.max_length if field_def.max_length is not None else 5000
            if len(cleaned) > max_len:
                errors.append(f"Field '{key}' exceeds maximum length of {max_len}.")
                continue
            if (
                (require_required or cleaned)
                and field_def.min_length is not None
                and len(cleaned) < field_def.min_length
            ):
                errors.append(f"Field '{key}' must be at least {field_def.min_length} chars.")
                continue
            normalized[key] = cleaned
        elif field_def.field_type == "integer":
            if isinstance(val, bool) or not isinstance(val, int):
                errors.append(f"Field '{key}' must be an integer.")
                continue
            if field_def.min_value is not None and val < field_def.min_value:
                errors.append(f"Field '{key}' must be >= {field_def.min_value}.")
                continue
            if field_def.max_value is not None and val > field_def.max_value:
                errors.append(f"Field '{key}' must be <= {field_def.max_value}.")
                continue
            normalized[key] = val
        elif field_def.field_type == "number":
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
                errors.append(f"Field '{key}' must be a finite number.")
                continue
            num_val = float(val)
            if field_def.min_value is not None and num_val < field_def.min_value:
                errors.append(f"Field '{key}' must be >= {field_def.min_value}.")
                continue
            if field_def.max_value is not None and num_val > field_def.max_value:
                errors.append(f"Field '{key}' must be <= {field_def.max_value}.")
                continue
            normalized[key] = val
        elif field_def.field_type == "boolean":
            if not isinstance(val, bool):
                errors.append(f"Field '{key}' must be a boolean.")
                continue
            normalized[key] = val
        elif field_def.field_type == "date":
            if not isinstance(val, str):
                errors.append(f"Field '{key}' must be an ISO date string (YYYY-MM-DD).")
                continue
            try:
                parsed_date = date.fromisoformat(val.strip())
            except ValueError:
                errors.append(f"Field '{key}' must be a valid ISO date (YYYY-MM-DD).")
                continue
            normalized[key] = parsed_date.isoformat()
        elif field_def.field_type == "select":
            if not isinstance(val, str):
                errors.append(f"Field '{key}' must be a string option.")
                continue
            cleaned_opt = val.strip()
            allowed_options = field_def.options or []
            if cleaned_opt not in allowed_options:
                errors.append(f"Field '{key}' must be one of {allowed_options}.")
                continue
            normalized[key] = cleaned_opt

    if require_required:
        for field_def in schema.fields:
            if not field_def.required:
                continue
            value = normalized.get(field_def.key)
            if value is None or (isinstance(value, str) and not value.strip()):
                errors.append(f"Required form field '{field_def.key}' is missing.")

    return normalized, errors


# ---------------------------------------------------------------------------
# Admission Cycle DTOs
# ---------------------------------------------------------------------------


class CycleProgramInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    program_id: UUID
    intake_capacity: int | None = Field(default=None, ge=1, le=50000)
    is_active: bool = True


class CycleProgramItem(BaseModel):
    program_id: UUID
    program_code: str
    program_name: str
    department_id: UUID
    intake_capacity: int | None
    is_active: bool


class AdmissionCycleCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    academic_year_id: UUID | None = None
    name: str = Field(min_length=2, max_length=160)
    code: str = Field(min_length=2, max_length=32)
    description: str | None = Field(default=None, max_length=2000)
    admin_notes: str | None = Field(default=None, max_length=2000)
    start_date: date
    end_date: date
    application_open_date: date
    application_close_date: date
    form_schema: FormSchemaDefinition = Field(default_factory=FormSchemaDefinition)
    programs: list[CycleProgramInput] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_dates_and_programs(self) -> "AdmissionCycleCreateRequest":
        if self.start_date >= self.end_date:
            raise ValueError("start_date must be strictly before end_date.")
        if self.application_open_date > self.application_close_date:
            raise ValueError("application_open_date must be on or before application_close_date.")
        if (
            self.application_open_date < self.start_date
            or self.application_close_date > self.end_date
        ):
            raise ValueError("Application open/close dates must fall within cycle start/end dates.")
        prog_ids = [p.program_id for p in self.programs]
        if len(prog_ids) != len(set(prog_ids)):
            raise ValueError("Duplicate program_id entries in cycle programs.")
        return self


class AdmissionCycleUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    academic_year_id: UUID | None = None
    name: str | None = Field(default=None, min_length=2, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    admin_notes: str | None = Field(default=None, max_length=2000)
    start_date: date | None = None
    end_date: date | None = None
    application_open_date: date | None = None
    application_close_date: date | None = None
    form_schema: FormSchemaDefinition | None = None
    programs: list[CycleProgramInput] | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def validate_programs_unique(self) -> "AdmissionCycleUpdateRequest":
        if self.programs is not None:
            prog_ids = [p.program_id for p in self.programs]
            if len(prog_ids) != len(set(prog_ids)):
                raise ValueError("Duplicate program_id entries in cycle programs.")
        return self


class AdmissionCycleStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: AdmissionCycleStatus


class AdmissionCycleSummaryItem(BaseModel):
    id: UUID
    tenant_id: UUID
    academic_year_id: UUID | None
    academic_year_code: str | None
    academic_year_name: str | None
    name: str
    code: str
    start_date: date
    end_date: date
    application_open_date: date
    application_close_date: date
    status: str
    program_count: int
    created_at: datetime
    updated_at: datetime


class AdmissionCycleDetailItem(AdmissionCycleSummaryItem):
    description: str | None
    admin_notes: str | None
    form_schema: FormSchemaDefinition
    programs: list[CycleProgramItem]
    opened_at: datetime | None
    closed_at: datetime | None
    archived_at: datetime | None


class AdmissionCycleListResponse(BaseModel):
    tenant_id: UUID
    items: list[AdmissionCycleSummaryItem]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Applicant DTOs (Summary omits sensitive fields; Detail includes full record)
# ---------------------------------------------------------------------------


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


class ApplicantCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(min_length=2, max_length=200)
    email: str = Field(min_length=5, max_length=320)
    phone_number: str | None = Field(default=None, max_length=32)
    date_of_birth: date | None = None
    contact_address: str | None = Field(default=None, max_length=500)
    city: str | None = Field(default=None, max_length=120)
    state: str | None = Field(default=None, max_length=120)
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    guardian_name: str | None = Field(default=None, max_length=200)
    guardian_phone: str | None = Field(default=None, max_length=32)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _EMAIL_RE.match(cleaned):
            raise ValueError("Invalid email address format.")
        return cleaned

    @field_validator("phone_number", "guardian_phone")
    @classmethod
    def validate_phone(cls, value: str | None) -> str | None:
        return _normalize_optional_phone(value)

    @field_validator("date_of_birth")
    @classmethod
    def validate_dob(cls, value: date | None) -> date | None:
        if value is None:
            return None
        if value < date(1900, 1, 1) or value >= date.today():
            raise ValueError("date_of_birth must be between 1900-01-01 and yesterday.")
        return value

    @field_validator("country_code")
    @classmethod
    def validate_country_code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        if not _COUNTRY_RE.match(cleaned):
            raise ValueError("country_code must be a 2-letter ISO alpha-2 code.")
        return cleaned


class ApplicantUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(default=None, min_length=2, max_length=200)
    email: str | None = Field(default=None, min_length=5, max_length=320)
    phone_number: str | None = Field(default=None, max_length=32)
    date_of_birth: date | None = None
    contact_address: str | None = Field(default=None, max_length=500)
    city: str | None = Field(default=None, max_length=120)
    state: str | None = Field(default=None, max_length=120)
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    guardian_name: str | None = Field(default=None, max_length=200)
    guardian_phone: str | None = Field(default=None, max_length=32)
    status: ApplicantStatus | None = None

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().lower()
        if not _EMAIL_RE.match(cleaned):
            raise ValueError("Invalid email address format.")
        return cleaned

    @field_validator("phone_number", "guardian_phone")
    @classmethod
    def validate_phone(cls, value: str | None) -> str | None:
        return _normalize_optional_phone(value)

    @field_validator("date_of_birth")
    @classmethod
    def validate_dob(cls, value: date | None) -> date | None:
        if value is None:
            return None
        if value < date(1900, 1, 1) or value >= date.today():
            raise ValueError("date_of_birth must be between 1900-01-01 and yesterday.")
        return value

    @field_validator("country_code")
    @classmethod
    def validate_country_code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        if not _COUNTRY_RE.match(cleaned):
            raise ValueError("country_code must be a 2-letter ISO alpha-2 code.")
        return cleaned


class ApplicantSummaryItem(BaseModel):
    """Directory summary intentionally omitting sensitive contact/PII fields."""

    id: UUID
    tenant_id: UUID
    full_name: str
    normalized_email: str
    status: str
    created_at: datetime
    updated_at: datetime


class ApplicantDetailItem(ApplicantSummaryItem):
    phone_number: str | None
    date_of_birth: date | None
    contact_address: str | None
    city: str | None
    state: str | None
    country_code: str | None
    guardian_name: str | None
    guardian_phone: str | None


class ApplicantListResponse(BaseModel):
    tenant_id: UUID
    items: list[ApplicantSummaryItem]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Application DTOs
# ---------------------------------------------------------------------------


class ApplicationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cycle_id: UUID
    applicant_id: UUID
    program_id: UUID
    submitted_data: dict[str, Any] = Field(default_factory=dict)


class ApplicationUpdateDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    submitted_data: dict[str, Any]


class ApplicationReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    notes: str | None = Field(default=None, max_length=2000)


class ApplicationDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approved", "rejected"]
    notes: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_rejection_reason(self) -> "ApplicationDecisionRequest":
        if self.decision == "rejected" and (not self.notes or not self.notes.strip()):
            raise ValueError("Rejection decision requires non-empty notes.")
        return self


class ApplicationWithdrawRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=1000)


class ApplicationStatusHistoryItem(BaseModel):
    id: UUID
    from_status: str | None
    to_status: str
    changed_by_user_id: UUID | None
    notes: str | None
    correlation_id: str | None
    created_at: datetime


class ApplicationSummaryItem(BaseModel):
    id: UUID
    tenant_id: UUID
    application_number: str
    cycle_id: UUID
    cycle_code: str
    cycle_name: str
    applicant_id: UUID
    applicant_name: str
    applicant_email: str
    program_id: UUID
    program_code: str
    program_name: str
    department_id: UUID
    status: str
    converted_student_id: UUID | None = None
    converted_student_number: str | None = None
    submitted_at: datetime | None
    reviewed_at: datetime | None
    decision_at: datetime | None
    withdrawn_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ApplicationDetailItem(ApplicationSummaryItem):
    submitted_data: dict[str, Any]
    submitted_by_user_id: UUID | None
    reviewed_by_user_id: UUID | None
    review_notes: str | None
    decision_by_user_id: UUID | None
    decision_notes: str | None
    withdrawn_by_user_id: UUID | None
    withdrawal_reason: str | None
    created_by_user_id: UUID | None
    updated_by_user_id: UUID | None
    status_history: list[ApplicationStatusHistoryItem]


class ApplicationListResponse(BaseModel):
    tenant_id: UUID
    items: list[ApplicationSummaryItem]
    total: int
    limit: int
    offset: int
