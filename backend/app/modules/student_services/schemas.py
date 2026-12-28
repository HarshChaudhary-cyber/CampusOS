"""Pydantic v2 DTOs for Student Services & Support Management (`CAMPUSOS-020`)."""

import re
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

CategoryStatus = Literal["active", "inactive"]
RequestPriority = Literal["low", "normal", "high", "urgent"]
StudentPriority = Literal["low", "normal", "high"]
RequestStatus = Literal[
    "submitted",
    "triaged",
    "in_progress",
    "waiting_for_student",
    "resolved",
    "closed",
    "withdrawn",
    "cancelled",
]
MessageVisibility = Literal["public", "internal_note"]
SenderRole = Literal["student", "staff", "system"]

_CODE_RE = re.compile(r"^[A-Z0-9_-]{2,32}$")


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


class DepartmentOptionItem(BaseModel):
    id: UUID
    code: str
    name: str


class CategoryCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=2, max_length=32)
    name: str = Field(min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=1500)
    department_id: UUID | None = None
    default_priority: RequestPriority = "normal"
    display_order: int = Field(default=0, ge=0, le=9999)

    @field_validator("code")
    @classmethod
    def _v_code(cls, v: str) -> str:
        norm = v.strip().upper()
        if not _CODE_RE.match(norm):
            raise ValueError("Category code must be 2-32 chars of A-Z, 0-9, '_' or '-'.")
        return norm

    @field_validator("name")
    @classmethod
    def _v_name(cls, v: str) -> str:
        c = _clean_opt_str(v)
        if not c or len(c) < 2:
            raise ValueError("Category name must contain at least 2 characters.")
        return c

    @field_validator("description")
    @classmethod
    def _v_desc(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class CategoryUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=1500)
    department_id: UUID | None = None
    clear_department: bool = False
    default_priority: RequestPriority | None = None
    display_order: int | None = Field(default=None, ge=0, le=9999)
    status: CategoryStatus | None = None

    @field_validator("name")
    @classmethod
    def _v_name(cls, v: str | None) -> str | None:
        return _clean_opt_str(v)

    @field_validator("description")
    @classmethod
    def _v_desc(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class CategoryItem(BaseModel):
    id: UUID
    tenant_id: UUID
    code: str
    name: str
    description: str | None
    department_id: UUID | None
    department_code: str | None
    department_name: str | None
    default_priority: RequestPriority
    display_order: int
    status: CategoryStatus
    created_at: datetime
    updated_at: datetime


class CategoryListResponse(BaseModel):
    items: list[CategoryItem]
    total: int
    limit: int
    offset: int


class StudentRequestCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category_id: UUID
    subject: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=10, max_length=5000)
    priority: StudentPriority | None = None

    @field_validator("subject")
    @classmethod
    def _v_subject(cls, v: str) -> str:
        c = _clean_opt_str(v)
        if not c or len(c) < 3:
            raise ValueError("Subject must contain at least 3 characters.")
        return c

    @field_validator("description")
    @classmethod
    def _v_desc(cls, v: str) -> str:
        c = _clean_opt_text(v)
        if not c or len(c) < 10:
            raise ValueError("Description must contain at least 10 characters.")
        return c


class StudentMessageCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=4000)

    @field_validator("body")
    @classmethod
    def _v_body(cls, v: str) -> str:
        c = _clean_opt_text(v)
        if not c:
            raise ValueError("Message body cannot be empty.")
        return c


class StaffMessageCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    visibility: MessageVisibility = "public"
    body: str = Field(min_length=1, max_length=4000)

    @field_validator("body")
    @classmethod
    def _v_body(cls, v: str) -> str:
        c = _clean_opt_text(v)
        if not c:
            raise ValueError("Message body cannot be empty.")
        return c


class StudentWithdrawRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def _v_reason(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class StudentReopenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _v_reason(cls, v: str) -> str:
        c = _clean_opt_text(v)
        if not c or len(c) < 3:
            raise ValueError("Reopen reason must contain at least 3 characters.")
        return c


class RequestAssignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: UUID | None = None
    clear_department: bool = False
    assigned_to_user_id: UUID | None = None
    unassign_staff: bool = False
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def _v_reason(cls, v: str) -> str:
        c = _clean_opt_text(v)
        if not c or len(c) < 3:
            raise ValueError("Assignment reason must contain at least 3 characters.")
        return c


class RequestTransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_status: Literal[
        "triaged",
        "in_progress",
        "waiting_for_student",
        "resolved",
        "closed",
        "cancelled",
    ]
    priority: RequestPriority | None = None
    resolution_summary: str | None = Field(default=None, max_length=3000)
    reason: str | None = Field(default=None, max_length=1000)
    student_visible_reason: str | None = Field(default=None, max_length=1000)

    @field_validator("resolution_summary", "reason", "student_visible_reason")
    @classmethod
    def _v_txt(cls, v: str | None) -> str | None:
        return _clean_opt_text(v)


class ServiceMessageItem(BaseModel):
    id: UUID
    request_id: UUID
    author_user_id: UUID | None
    author_name: str | None
    sender_role: SenderRole
    visibility: MessageVisibility
    body: str
    created_at: datetime


class ServiceStatusHistoryItem(BaseModel):
    id: UUID
    from_status: str | None
    to_status: str
    actor_user_id: UUID | None
    actor_name: str | None
    reason: str | None
    public_reason: str | None = None
    created_at: datetime


class ServiceAssignmentHistoryItem(BaseModel):
    id: UUID
    event_type: Literal["assigned", "reassigned", "unassigned"]
    from_department_id: UUID | None
    to_department_id: UUID | None
    from_department_name: str | None
    to_department_name: str | None
    from_assignee_user_id: UUID | None
    to_assignee_user_id: UUID | None
    from_assignee_name: str | None
    to_assignee_name: str | None
    actor_user_id: UUID | None
    actor_name: str | None
    reason: str | None
    public_reason: str | None = None
    created_at: datetime


class ServiceRequestItem(BaseModel):
    id: UUID
    tenant_id: UUID
    request_number: str
    category_id: UUID
    category_code: str
    category_name: str
    student_id: UUID
    student_number: str
    student_name: str
    department_id: UUID | None
    department_code: str | None
    department_name: str | None
    assigned_service_team: str
    assigned_to_user_id: UUID | None = None
    assigned_to_name: str | None = None
    assigned_at: datetime | None
    subject: str
    description: str
    priority: RequestPriority
    status: RequestStatus
    resolution_summary: str | None
    resolved_at: datetime | None
    closed_at: datetime | None
    withdrawn_at: datetime | None
    cancelled_at: datetime | None
    status_reason: str | None
    public_status_reason: str | None = None
    reopen_count: int
    last_reopened_at: datetime | None
    can_student_reply: bool
    can_student_withdraw: bool
    can_student_reopen: bool
    created_at: datetime
    updated_at: datetime


class ServiceRequestListResponse(BaseModel):
    items: list[ServiceRequestItem]
    total: int
    limit: int
    offset: int


class ServiceRequestDetailResponse(BaseModel):
    request: ServiceRequestItem
    messages: list[ServiceMessageItem]
    status_history: list[ServiceStatusHistoryItem]
    assignment_history: list[ServiceAssignmentHistoryItem]


class AssigneeCandidateItem(BaseModel):
    user_id: UUID
    full_name: str
    email: str
    role_key: str
    role_name: str
    scope_type: str
    scope_id: UUID | None


class CategoryBreakdownItem(BaseModel):
    category_id: UUID
    category_code: str
    category_name: str
    total_requests: int
    open_requests: int


class StudentServicesSummaryResponse(BaseModel):
    total_requests: int
    submitted_count: int
    triaged_count: int
    in_progress_count: int
    waiting_for_student_count: int
    resolved_count: int
    closed_count: int
    withdrawn_count: int
    cancelled_count: int
    unassigned_active_count: int
    urgent_active_count: int
    active_categories_count: int
    category_breakdown: list[CategoryBreakdownItem]


class ServiceAuditEventItem(BaseModel):
    id: UUID
    tenant_id: UUID
    entity_type: str
    entity_id: UUID
    actor_user_id: UUID | None
    actor_name: str | None
    action: str
    previous_value: dict[str, object] | None
    new_value: dict[str, object] | None
    reason: str | None
    correlation_id: str | None
    created_at: datetime


class ServiceAuditEventListResponse(BaseModel):
    items: list[ServiceAuditEventItem]
    total: int
    limit: int
    offset: int


class ServiceRequestFilterParams(BaseModel):
    status: RequestStatus | None = None
    category_id: UUID | None = None
    priority: RequestPriority | None = None
    assigned_to_user_id: UUID | None = None
    unassigned_only: bool = False
    date_from: date | None = None
    date_to: date | None = None
    search: str | None = None
