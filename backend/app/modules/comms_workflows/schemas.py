"""Pydantic v2 request and response DTOs for Communication, Workflows & Analytics."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

AnnouncementCategory = Literal[
    "general",
    "academic",
    "examination",
    "finance",
    "placement",
    "student_services",
    "research",
    "governance",
    "emergency",
]
AnnouncementPriority = Literal["low", "normal", "high", "urgent"]
AnnouncementAudienceScope = Literal["institution", "department", "role", "program"]
AnnouncementStatus = Literal[
    "draft",
    "pending_approval",
    "approved",
    "scheduled",
    "published",
    "archived",
    "rejected",
]
AudienceTargetType = Literal["all_institution", "department", "role", "program"]

NotificationCategory = Literal[
    "announcement",
    "workflow_task",
    "academic",
    "examination",
    "finance",
    "placement",
    "student_service",
    "research",
    "security",
    "system",
]
NotificationStatus = Literal["unread", "read"]
NotificationDigestMode = Literal["immediate", "daily_summary", "in_app_only"]

WorkflowDomain = Literal[
    "admissions",
    "examinations",
    "finance",
    "research",
    "announcement",
    "general",
]
WorkflowDefinitionStatus = Literal["draft", "active", "deprecated"]
WorkflowAssignmentType = Literal["role", "department_role", "specific_user"]
WorkflowEntityType = Literal[
    "comms_announcement",
    "admission_application",
    "examination",
    "fee_payment",
    "research_proposal",
    "institutional_request",
]
WorkflowInstanceStatus = Literal[
    "in_progress",
    "returned_for_correction",
    "approved",
    "rejected",
    "cancelled",
]
WorkflowTaskStatus = Literal[
    "pending",
    "approved",
    "rejected",
    "returned",
    "cancelled",
    "escalated",
]
WorkflowTaskActionType = Literal["approve", "reject", "return_for_correction"]
DomainActionStatus = Literal[
    "not_required", "pending", "succeeded", "failed_retryable", "reconciled"
]

ALLOWED_ROLES_FOR_TARGETING = {
    "university_admin",
    "registrar",
    "department_head",
    "faculty",
    "exam_controller",
    "finance_staff",
    "hr_staff",
    "placement_staff",
    "student",
    "parent_guardian",
    "librarian",
    "hostel_warden",
    "transport_admin",
    "lab_manager",
    "research_coordinator",
    "student_support_staff",
    "maintenance_staff",
}


class AttachmentRefItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ref_code: str = Field(min_length=2, max_length=120)
    label: str = Field(min_length=2, max_length=160)
    mime_type: str = Field(default="application/pdf", min_length=3, max_length=80)
    size_bytes: int | None = Field(default=None, ge=1, le=50_000_000)

    @model_validator(mode="after")
    def _validate_safe_ref(self) -> "AttachmentRefItem":
        ref = self.ref_code.strip()
        lower = ref.lower()
        if (
            lower.startswith(("file://", "http://", "https://", "/etc/", "/var/", "/tmp/"))
            or ".." in ref
            or ":\\" in ref
        ):
            raise ValueError("Attachment reference must be an opaque CampusOS reference code.")
        self.ref_code = ref
        self.label = self.label.strip()
        return self


class AnnouncementAudienceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_type: AudienceTargetType
    department_id: UUID | None = None
    role_key: str | None = None
    program_id: UUID | None = None

    @model_validator(mode="after")
    def _validate_target(self) -> "AnnouncementAudienceInput":
        if self.target_type == "all_institution":
            if self.department_id or self.role_key or self.program_id:
                raise ValueError("all_institution target must not include specific IDs.")
        elif self.target_type == "department":
            if self.department_id is None or self.role_key or self.program_id:
                raise ValueError("department target requires department_id only.")
        elif self.target_type == "role":
            if not self.role_key or self.role_key not in ALLOWED_ROLES_FOR_TARGETING:
                raise ValueError("role target requires a valid institutional role_key.")
            if self.department_id or self.program_id:
                raise ValueError("role target must not set department_id or program_id.")
        elif self.target_type == "program" and (
            self.program_id is None or self.department_id or self.role_key
        ):
            raise ValueError("program target requires program_id only.")
        return self


class AnnouncementAudienceItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    target_type: AudienceTargetType
    department_id: UUID | None
    role_key: str | None
    program_id: UUID | None
    created_at: datetime


class AnnouncementCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3, max_length=240)
    summary: str | None = Field(default=None, max_length=500)
    body: str = Field(min_length=5, max_length=10000)
    internal_notes: str | None = Field(default=None, max_length=4000)
    category: AnnouncementCategory = "general"
    priority: AnnouncementPriority = "normal"
    audience_scope: AnnouncementAudienceScope = "institution"
    department_id: UUID | None = None
    academic_year_id: UUID | None = None
    academic_term_id: UUID | None = None
    program_id: UUID | None = None
    requires_approval: bool = False
    requires_acknowledgement: bool = False
    is_mandatory: bool = False
    attachment_refs: list[AttachmentRefItem] = Field(default_factory=list, max_length=10)
    starts_at: datetime | None = None
    expires_at: datetime | None = None
    audiences: list[AnnouncementAudienceInput] = Field(default_factory=list, max_length=25)

    @model_validator(mode="after")
    def _validate_announcement(self) -> "AnnouncementCreateRequest":
        self.title = self.title.strip()
        self.body = self.body.strip()
        if len(self.title) < 3 or len(self.body) < 5:
            raise ValueError("Title and body must be meaningful.")
        if self.audience_scope == "department" and self.department_id is None:
            raise ValueError("department_id is required when audience_scope is department.")
        if self.audience_scope == "program" and self.program_id is None:
            raise ValueError("program_id is required when audience_scope is program.")
        if self.starts_at and self.expires_at and self.expires_at <= self.starts_at:
            raise ValueError("expires_at must be later than starts_at.")
        return self


class AnnouncementUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=3, max_length=240)
    summary: str | None = Field(default=None, max_length=500)
    body: str | None = Field(default=None, min_length=5, max_length=10000)
    internal_notes: str | None = Field(default=None, max_length=4000)
    category: AnnouncementCategory | None = None
    priority: AnnouncementPriority | None = None
    audience_scope: AnnouncementAudienceScope | None = None
    department_id: UUID | None = None
    academic_year_id: UUID | None = None
    academic_term_id: UUID | None = None
    program_id: UUID | None = None
    requires_approval: bool | None = None
    requires_acknowledgement: bool | None = None
    is_mandatory: bool | None = None
    attachment_refs: list[AttachmentRefItem] | None = Field(default=None, max_length=10)
    starts_at: datetime | None = None
    expires_at: datetime | None = None
    audiences: list[AnnouncementAudienceInput] | None = Field(default=None, max_length=25)


class AnnouncementSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comment: str | None = Field(default=None, max_length=500)


class AnnouncementDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approved", "rejected"]
    reviewer_comments: str | None = Field(default=None, max_length=1000)


class AnnouncementPublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    publish_at: datetime | None = None
    dispatch_notifications: bool = True


class AnnouncementArchiveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=255)


class AnnouncementAcknowledgeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    acknowledgement_note: str | None = Field(default=None, max_length=255)


class AnnouncementItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    announcement_code: str
    title: str
    summary: str | None
    body: str
    internal_notes: str | None
    reviewer_comments: str | None
    category: AnnouncementCategory
    priority: AnnouncementPriority
    audience_scope: AnnouncementAudienceScope
    department_id: UUID | None
    academic_year_id: UUID | None
    academic_term_id: UUID | None
    program_id: UUID | None
    status: AnnouncementStatus
    requires_approval: bool
    requires_acknowledgement: bool
    is_mandatory: bool
    attachment_refs: list[AttachmentRefItem]
    publish_at: datetime | None
    starts_at: datetime | None
    expires_at: datetime | None
    submitted_by_user_id: UUID | None
    approved_by_user_id: UUID | None
    approved_at: datetime | None
    published_by_user_id: UUID | None
    published_at: datetime | None
    archived_at: datetime | None
    workflow_instance_id: UUID | None
    audiences: list[AnnouncementAudienceItem] = Field(default_factory=list)
    my_read_at: datetime | None = None
    my_acknowledged_at: datetime | None = None
    read_count: int = 0
    acknowledged_count: int = 0
    created_at: datetime
    updated_at: datetime


class AnnouncementListResponse(BaseModel):
    items: list[AnnouncementItem]
    total: int
    limit: int
    offset: int


class NotificationItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    recipient_user_id: UUID
    category: NotificationCategory
    priority: AnnouncementPriority
    is_mandatory: bool
    title: str
    body: str
    entity_type: str | None
    entity_id: UUID | None
    action_url: str | None
    dedupe_key: str
    status: NotificationStatus
    read_at: datetime | None
    source_event_type: str
    created_at: datetime


class NotificationListResponse(BaseModel):
    items: list[NotificationItem]
    total: int
    unread_count: int
    limit: int
    offset: int


class NotificationPreferenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID | None = None
    tenant_id: UUID
    user_id: UUID
    announcements_enabled: bool = True
    workflow_tasks_enabled: bool = True
    academics_exams_enabled: bool = True
    finance_enabled: bool = True
    placement_services_enabled: bool = True
    digest_mode: NotificationDigestMode = "immediate"
    updated_at: datetime | None = None


class NotificationPreferenceUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    announcements_enabled: bool | None = None
    workflow_tasks_enabled: bool | None = None
    academics_exams_enabled: bool | None = None
    finance_enabled: bool | None = None
    placement_services_enabled: bool | None = None
    digest_mode: NotificationDigestMode | None = None


class NotificationDispatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recipient_user_ids: list[UUID] = Field(min_length=1, max_length=100)
    category: NotificationCategory = "system"
    priority: AnnouncementPriority = "normal"
    is_mandatory: bool = False
    title: str = Field(min_length=2, max_length=200)
    body: str = Field(min_length=2, max_length=4000)
    entity_type: str | None = Field(default=None, max_length=48)
    entity_id: UUID | None = None
    action_url: str | None = Field(default=None, max_length=160)
    dedupe_key: str = Field(min_length=3, max_length=160)
    source_event_type: str = Field(default="institutional.manual_dispatch", max_length=64)

    @model_validator(mode="after")
    def _validate_url(self) -> "NotificationDispatchRequest":
        if self.action_url is not None:
            url = self.action_url.strip()
            if not url.startswith("/") or ".." in url or "//" in url:
                raise ValueError("action_url must be a safe internal CampusOS route path.")
            self.action_url = url
        self.title = self.title.strip()
        self.body = self.body.strip()
        self.dedupe_key = self.dedupe_key.strip()
        return self


class NotificationDispatchResponse(BaseModel):
    requested: int
    created: int
    deduplicated_skipped: int
    suppressed_by_preference: int


class WorkflowStepInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_order: int = Field(ge=1, le=20)
    step_key: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=2, max_length=160)
    assignment_type: WorkflowAssignmentType
    assigned_role_key: str | None = None
    assigned_department_id: UUID | None = None
    assigned_user_id: UUID | None = None
    required_domain_permission: str | None = Field(default=None, max_length=100)
    min_approvals: int = Field(default=1, ge=1, le=5)
    allow_return_for_correction: bool = True
    escalation_hours: int | None = Field(default=None, ge=1, le=8760)
    escalate_to_role_key: str | None = None

    @model_validator(mode="after")
    def _validate_step(self) -> "WorkflowStepInput":
        self.step_key = self.step_key.strip()
        self.name = self.name.strip()
        if self.assignment_type == "specific_user":
            if self.assigned_user_id is None or self.assigned_role_key is not None:
                raise ValueError("specific_user step requires assigned_user_id only.")
        else:
            if (
                not self.assigned_role_key
                or self.assigned_role_key not in ALLOWED_ROLES_FOR_TARGETING
            ):
                raise ValueError("Role step requires a valid institutional assigned_role_key.")
            if self.assigned_user_id is not None:
                raise ValueError("Role step must not specify assigned_user_id.")
        if (
            self.escalate_to_role_key is not None
            and self.escalate_to_role_key not in ALLOWED_ROLES_FOR_TARGETING
        ):
            raise ValueError("Invalid escalate_to_role_key.")
        return self


class WorkflowStepItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    definition_id: UUID
    step_order: int
    step_key: str
    name: str
    assignment_type: WorkflowAssignmentType
    assigned_role_key: str | None
    assigned_department_id: UUID | None
    assigned_user_id: UUID | None
    required_domain_permission: str | None
    min_approvals: int
    allow_return_for_correction: bool
    escalation_hours: int | None
    escalate_to_role_key: str | None


class WorkflowDefinitionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    definition_key: str = Field(min_length=3, max_length=64, pattern=r"^[a-z0-9_.-]+$")
    name: str = Field(min_length=3, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    target_domain: WorkflowDomain = "general"
    require_maker_checker: bool = True
    sla_hours: int = Field(default=72, ge=1, le=8760)
    steps: list[WorkflowStepInput] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def _validate_steps_seq(self) -> "WorkflowDefinitionCreateRequest":
        orders = sorted(s.step_order for s in self.steps)
        if orders != list(range(1, len(self.steps) + 1)):
            raise ValueError("Workflow step_order values must be sequential starting at 1.")
        return self


class WorkflowDefinitionItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    definition_key: str
    version_number: int
    name: str
    description: str | None
    target_domain: WorkflowDomain
    status: WorkflowDefinitionStatus
    require_maker_checker: bool
    sla_hours: int
    steps: list[WorkflowStepItem] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class WorkflowDefinitionListResponse(BaseModel):
    items: list[WorkflowDefinitionItem]
    total: int


class WorkflowInstanceStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    definition_id: UUID | None = None
    definition_key: str | None = None
    target_domain: WorkflowDomain = "general"
    entity_type: WorkflowEntityType = "institutional_request"
    entity_id: UUID
    department_id: UUID | None = None
    title: str = Field(min_length=3, max_length=240)
    summary: str | None = Field(default=None, max_length=2000)
    comment: str | None = Field(default=None, max_length=500)


class WorkflowTaskItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    instance_id: UUID
    step_id: UUID
    step_order: int
    assignment_type: WorkflowAssignmentType
    assigned_role_key: str | None
    assigned_department_id: UUID | None
    assigned_user_id: UUID | None
    required_domain_permission: str | None
    status: WorkflowTaskStatus
    due_at: datetime | None
    escalated_at: datetime | None
    escalated_to_role_key: str | None
    escalation_reason: str | None
    acted_by_user_id: UUID | None
    acted_at: datetime | None
    decision_comment: str | None
    decision_reason: str | None
    instance_code: str | None = None
    instance_title: str | None = None
    target_domain: WorkflowDomain | None = None
    entity_type: WorkflowEntityType | None = None
    entity_id: UUID | None = None
    department_id: UUID | None = None
    requester_user_id: UUID | None = None
    created_at: datetime


class WorkflowHistoryItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    instance_id: UUID
    task_id: UUID | None
    event_type: str
    from_status: str | None
    to_status: str
    step_order: int
    actor_user_id: UUID
    comment: str | None
    reason: str | None
    created_at: datetime


class WorkflowInstanceItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tenant_id: UUID
    instance_code: str
    definition_id: UUID
    definition_version: int
    target_domain: WorkflowDomain
    entity_type: WorkflowEntityType
    entity_id: UUID
    department_id: UUID | None
    title: str
    summary: str | None
    status: WorkflowInstanceStatus
    current_step_order: int
    requester_user_id: UUID
    completed_at: datetime | None
    cancelled_reason: str | None
    status_reason: str | None = None
    domain_action_status: DomainActionStatus = "not_required"
    domain_action_type: str | None = None
    domain_action_attempt_count: int = 0
    domain_action_last_error: str | None = None
    domain_action_executed_at: datetime | None = None
    tasks: list[WorkflowTaskItem] = Field(default_factory=list)
    history: list[WorkflowHistoryItem] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class WorkflowTaskListResponse(BaseModel):
    items: list[WorkflowTaskItem]
    total: int
    limit: int
    offset: int


class WorkflowInstanceListResponse(BaseModel):
    items: list[WorkflowInstanceItem]
    total: int
    limit: int
    offset: int


class WorkflowTaskActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: WorkflowTaskActionType
    comment: str | None = Field(default=None, max_length=1000)
    reason: str | None = Field(default=None, max_length=255)


class WorkflowDomainReconcileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["approve", "reject"] = "approve"
    comment: str | None = Field(default=None, max_length=1000)
    reason: str | None = Field(default=None, max_length=255)


class WorkflowInstanceResubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comment: str | None = Field(default=None, max_length=500)


class WorkflowInstanceCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=3, max_length=255)


class WorkflowTaskEscalateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    escalate_to_role_key: str = Field(min_length=2, max_length=64)
    reason: str = Field(min_length=3, max_length=255)

    @model_validator(mode="after")
    def _validate_role(self) -> "WorkflowTaskEscalateRequest":
        if self.escalate_to_role_key not in ALLOWED_ROLES_FOR_TARGETING:
            raise ValueError("Invalid escalate_to_role_key.")
        return self


class CommsWorkflowAuditEventItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    entity_type: str
    entity_id: UUID
    action: str
    actor_user_id: UUID
    reason: str | None
    previous_snapshot: dict[str, Any] | None
    new_snapshot: dict[str, Any] | None
    correlation_id: str
    created_at: datetime


class CommsWorkflowAuditListResponse(BaseModel):
    items: list[CommsWorkflowAuditEventItem]
    total: int


class MetricDefinitionItem(BaseModel):
    key: str
    category: str
    label: str
    formula: str
    unit: str


class AnalyticsCategorySection(BaseModel):
    category: str
    title: str
    available: bool
    scope: Literal["institution", "department", "self", "unavailable"]
    unavailable_reason: str | None = None
    metrics: dict[str, int | float | str | None] = Field(default_factory=dict)


class AnalyticsDashboardResponse(BaseModel):
    scope_mode: Literal["institution", "department", "self"]
    department_id: UUID | None = None
    window_days: int
    generated_at: datetime
    deferred_metrics: list[str]
    metric_definitions: list[MetricDefinitionItem]
    sections: list[AnalyticsCategorySection]


class CwfDepartmentOption(BaseModel):
    id: UUID
    code: str
    name: str


class CwfContextOptionsResponse(BaseModel):
    departments: list[CwfDepartmentOption]
    programs: list[dict[str, Any]]
    academic_years: list[dict[str, Any]]
    academic_terms: list[dict[str, Any]]
    roles: list[str]
