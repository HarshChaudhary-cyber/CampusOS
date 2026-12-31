import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

from app.database.base import Base, TimestampMixin


class _PgXid8(UserDefinedType):
    """PostgreSQL 64-bit transaction ID type (`xid8`) for append-only provenance."""

    cache_ok = True

    def get_col_spec(self, **kw: object) -> str:
        return "xid8"


class CommsWorkflowCounter(Base, TimestampMixin):
    """Per-tenant, per-year sequence allocator (`comms_workflow_counters`)."""

    __tablename__ = "comms_workflow_counters"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "counter_type",
            "period_key",
            name="uq_cwf_counters_tenant_type_period",
        ),
        CheckConstraint(
            "counter_type IN ('announcement', 'workflow_instance')",
            name="ck_cwf_counters_type",
        ),
        CheckConstraint("last_seq >= 0", name="ck_cwf_counters_nonneg"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    counter_type: Mapped[str] = mapped_column(String(24), nullable=False)
    period_key: Mapped[str] = mapped_column(String(16), nullable=False)
    last_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class WorkflowDefinition(Base, TimestampMixin):
    """Versioned institutional approval workflow template (`workflow_definitions`)."""

    __tablename__ = "workflow_definitions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_wf_def_tenant_id"),
        UniqueConstraint(
            "tenant_id",
            "definition_key",
            "version_number",
            name="uq_wf_def_tenant_key_ver",
        ),
        CheckConstraint("char_length(btrim(definition_key)) >= 3", name="ck_wf_def_key_len"),
        CheckConstraint("definition_key ~ '^[a-z0-9_.-]+$'", name="ck_wf_def_key_fmt"),
        CheckConstraint("version_number >= 1", name="ck_wf_def_ver_pos"),
        CheckConstraint("char_length(btrim(name)) >= 3", name="ck_wf_def_name_len"),
        CheckConstraint(
            "target_domain IN ("
            "'admissions', 'examinations', 'finance', 'research', 'announcement', 'general'"
            ")",
            name="ck_wf_def_domain",
        ),
        CheckConstraint(
            "status IN ('draft', 'active', 'deprecated')",
            name="ck_wf_def_status",
        ),
        CheckConstraint("sla_hours >= 1 AND sla_hours <= 8760", name="ck_wf_def_sla_range"),
        Index(
            "uq_wf_def_one_active_per_key",
            "tenant_id",
            "definition_key",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index("ix_wf_def_tenant_domain_status", "tenant_id", "target_domain", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    definition_key: Mapped[str] = mapped_column(String(64), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    target_domain: Mapped[str] = mapped_column(String(32), nullable=False, default="general")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft")
    require_maker_checker: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sla_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=72)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


class WorkflowStep(Base, TimestampMixin):
    """Sequential step inside a workflow definition (`workflow_steps`)."""

    __tablename__ = "workflow_steps"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_wf_step_tenant_id"),
        UniqueConstraint(
            "tenant_id",
            "definition_id",
            "step_order",
            name="uq_wf_step_tenant_def_order",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "definition_id"],
            ["workflow_definitions.tenant_id", "workflow_definitions.id"],
            name="fk_wf_step_tenant_def",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "assigned_department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_wf_step_tenant_dept",
            ondelete="RESTRICT",
        ),
        CheckConstraint("step_order >= 1", name="ck_wf_step_order_pos"),
        CheckConstraint("char_length(btrim(step_key)) >= 2", name="ck_wf_step_key_len"),
        CheckConstraint("char_length(btrim(name)) >= 2", name="ck_wf_step_name_len"),
        CheckConstraint(
            "assignment_type IN ('role', 'department_role', 'specific_user')",
            name="ck_wf_step_assign_type",
        ),
        CheckConstraint(
            "(assignment_type = 'specific_user' AND assigned_user_id IS NOT NULL "
            "AND assigned_role_key IS NULL) "
            "OR (assignment_type = 'role' AND assigned_role_key IS NOT NULL "
            "AND assigned_user_id IS NULL) "
            "OR (assignment_type = 'department_role' AND assigned_role_key IS NOT NULL "
            "AND assigned_user_id IS NULL)",
            name="ck_wf_step_assign_target",
        ),
        CheckConstraint("min_approvals >= 1 AND min_approvals <= 5", name="ck_wf_step_min_app"),
        CheckConstraint(
            "escalation_hours IS NULL OR (escalation_hours >= 1 AND escalation_hours <= 8760)",
            name="ck_wf_step_esc_hours",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    definition_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    step_order: Mapped[int] = mapped_column(Integer, nullable=False)
    step_key: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    assignment_type: Mapped[str] = mapped_column(String(24), nullable=False)
    assigned_role_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    assigned_department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    assigned_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    required_domain_permission: Mapped[str | None] = mapped_column(String(100), nullable=True)
    min_approvals: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    allow_return_for_correction: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    escalation_hours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    escalate_to_role_key: Mapped[str | None] = mapped_column(String(64), nullable=True)


class WorkflowInstance(Base, TimestampMixin):
    """Runtime execution instance of a workflow definition (`workflow_instances`)."""

    __tablename__ = "workflow_instances"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_wf_inst_tenant_id"),
        UniqueConstraint("tenant_id", "instance_code", name="uq_wf_inst_tenant_code"),
        ForeignKeyConstraint(
            ["tenant_id", "definition_id"],
            ["workflow_definitions.tenant_id", "workflow_definitions.id"],
            name="fk_wf_inst_tenant_def",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_wf_inst_tenant_dept",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "requester_membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_wf_inst_tenant_req_mem",
            ondelete="RESTRICT",
        ),
        CheckConstraint("definition_version >= 1", name="ck_wf_inst_def_ver_pos"),
        CheckConstraint(
            "target_domain IN ("
            "'admissions', 'examinations', 'finance', 'research', 'announcement', 'general'"
            ")",
            name="ck_wf_inst_domain",
        ),
        CheckConstraint(
            "entity_type IN ("
            "'comms_announcement', 'admission_application', 'examination', "
            "'fee_payment', 'research_proposal', 'institutional_request'"
            ")",
            name="ck_wf_inst_entity_type",
        ),
        CheckConstraint("char_length(btrim(title)) >= 3", name="ck_wf_inst_title_len"),
        CheckConstraint(
            "status IN ("
            "'in_progress', 'returned_for_correction', 'approved', 'rejected', 'cancelled'"
            ")",
            name="ck_wf_inst_status",
        ),
        CheckConstraint("current_step_order >= 1", name="ck_wf_inst_step_pos"),
        CheckConstraint(
            "(status IN ('approved', 'rejected', 'cancelled') AND completed_at IS NOT NULL) "
            "OR (status IN ('in_progress', 'returned_for_correction') AND completed_at IS NULL)",
            name="ck_wf_inst_completion_lifecycle",
        ),
        CheckConstraint(
            "domain_action_status IN ("
            "'not_required', 'pending', 'succeeded', 'failed_retryable', 'reconciled'"
            ")",
            name="ck_wf_inst_domain_action_status",
        ),
        CheckConstraint(
            "domain_action_attempt_count >= 0",
            name="ck_wf_inst_domain_attempt_nonneg",
        ),
        CheckConstraint(
            "("
            "status <> 'approved' "
            "OR entity_type NOT IN ("
            "'research_proposal', 'admission_application', 'fee_payment', 'examination'"
            ") "
            "OR domain_action_status IN ('succeeded', 'reconciled')"
            ") AND ("
            "status <> 'rejected' "
            "OR entity_type NOT IN ('research_proposal', 'admission_application') "
            "OR domain_action_status IN ('succeeded', 'reconciled')"
            ")",
            name="ck_wf_inst_domain_finality",
        ),
        Index(
            "uq_wf_inst_tenant_domain_idem",
            "tenant_id",
            "domain_action_idempotency_key",
            unique=True,
            postgresql_where=text("domain_action_idempotency_key IS NOT NULL"),
        ),
        Index(
            "uq_wf_inst_active_entity",
            "tenant_id",
            "entity_type",
            "entity_id",
            unique=True,
            postgresql_where=text("status IN ('in_progress', 'returned_for_correction')"),
        ),
        Index("ix_wf_inst_tenant_status_domain", "tenant_id", "status", "target_domain"),
        Index("ix_wf_inst_tenant_dept_status", "tenant_id", "department_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    instance_code: Mapped[str] = mapped_column(String(32), nullable=False)
    definition_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    definition_version: Mapped[int] = mapped_column(Integer, nullable=False)
    target_domain: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(40), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    department_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="in_progress")
    current_step_order: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    requester_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    requester_membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancelled_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    status_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    domain_action_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="not_required"
    )
    domain_action_type: Mapped[str | None] = mapped_column(String(48), nullable=True)
    domain_action_idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    domain_action_attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    domain_action_last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    domain_action_executed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class WorkflowTask(Base, TimestampMixin):
    """Assigned approval task bound to a workflow step and instance (`workflow_tasks`)."""

    __tablename__ = "workflow_tasks"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_wf_task_tenant_id"),
        ForeignKeyConstraint(
            ["tenant_id", "instance_id"],
            ["workflow_instances.tenant_id", "workflow_instances.id"],
            name="fk_wf_task_tenant_inst",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "step_id"],
            ["workflow_steps.tenant_id", "workflow_steps.id"],
            name="fk_wf_task_tenant_step",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "assigned_department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_wf_task_tenant_dept",
            ondelete="RESTRICT",
        ),
        CheckConstraint("step_order >= 1", name="ck_wf_task_step_pos"),
        CheckConstraint(
            "assignment_type IN ('role', 'department_role', 'specific_user')",
            name="ck_wf_task_assign_type",
        ),
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'returned', 'cancelled', 'escalated')",
            name="ck_wf_task_status",
        ),
        CheckConstraint(
            "(status IN ('approved', 'rejected', 'returned') "
            "AND acted_by_user_id IS NOT NULL AND acted_at IS NOT NULL) "
            "OR status IN ('pending', 'cancelled', 'escalated')",
            name="ck_wf_task_action_metadata",
        ),
        Index(
            "uq_wf_task_one_open_per_instance",
            "tenant_id",
            "instance_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'escalated')"),
        ),
        Index("ix_wf_task_tenant_status_due", "tenant_id", "status", "due_at"),
        Index(
            "ix_wf_task_tenant_assign_role",
            "tenant_id",
            "assigned_role_key",
            "assigned_department_id",
            "status",
        ),
        Index("ix_wf_task_tenant_assign_user", "tenant_id", "assigned_user_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    instance_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    step_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    step_order: Mapped[int] = mapped_column(Integer, nullable=False)
    assignment_type: Mapped[str] = mapped_column(String(24), nullable=False)
    assigned_role_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    assigned_department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    assigned_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    required_domain_permission: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    escalated_to_role_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    escalation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    acted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    acted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


class WorkflowHistory(Base):
    """Append-only workflow transition history (`workflow_history`)."""

    __tablename__ = "workflow_history"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "instance_id"],
            ["workflow_instances.tenant_id", "workflow_instances.id"],
            name="fk_wf_hist_tenant_inst",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "task_id"],
            ["workflow_tasks.tenant_id", "workflow_tasks.id"],
            name="fk_wf_hist_tenant_task",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "event_type IN ("
            "'started', 'task_assigned', 'approved', 'rejected', "
            "'returned', 'resubmitted', 'escalated', 'cancelled', 'commented'"
            ")",
            name="ck_wf_hist_event_type",
        ),
        CheckConstraint("step_order >= 1", name="ck_wf_hist_step_pos"),
        Index("ix_wf_hist_tenant_inst_created", "tenant_id", "instance_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    instance_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    task_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    step_order: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    actor_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_txid: Mapped[Any | None] = mapped_column(_PgXid8, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("now()"),
        nullable=False,
    )


class CommsAnnouncement(Base, TimestampMixin):
    """Institutional announcement with audience targeting & lifecycle (`comms_announcements`)."""

    __tablename__ = "comms_announcements"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_comms_ann_tenant_id"),
        UniqueConstraint("tenant_id", "announcement_code", name="uq_comms_ann_tenant_code"),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_comms_ann_tenant_dept",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_comms_ann_tenant_year",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_term_id"],
            ["academic_terms.tenant_id", "academic_terms.id"],
            name="fk_comms_ann_tenant_term",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_comms_ann_tenant_prog",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "workflow_instance_id"],
            ["workflow_instances.tenant_id", "workflow_instances.id"],
            name="fk_comms_ann_tenant_wf_inst",
            ondelete="RESTRICT",
        ),
        CheckConstraint("char_length(btrim(title)) >= 3", name="ck_comms_ann_title_len"),
        CheckConstraint("char_length(btrim(body)) >= 5", name="ck_comms_ann_body_len"),
        CheckConstraint(
            "category IN ("
            "'general', 'academic', 'examination', 'finance', "
            "'placement', 'student_services', 'research', 'governance', 'emergency'"
            ")",
            name="ck_comms_ann_category",
        ),
        CheckConstraint(
            "priority IN ('low', 'normal', 'high', 'urgent')",
            name="ck_comms_ann_priority",
        ),
        CheckConstraint(
            "audience_scope IN ('institution', 'department', 'role', 'program')",
            name="ck_comms_ann_scope",
        ),
        CheckConstraint(
            "status IN ("
            "'draft', 'pending_approval', 'approved', 'scheduled', "
            "'published', 'archived', 'rejected'"
            ")",
            name="ck_comms_ann_status",
        ),
        CheckConstraint(
            "expires_at IS NULL OR starts_at IS NULL OR expires_at > starts_at",
            name="ck_comms_ann_window",
        ),
        CheckConstraint(
            "(status <> 'scheduled') OR publish_at IS NOT NULL",
            name="ck_comms_ann_scheduled_publish_at",
        ),
        CheckConstraint(
            "(audience_scope <> 'department') OR department_id IS NOT NULL",
            name="ck_comms_ann_dept_required",
        ),
        CheckConstraint(
            "(audience_scope <> 'program') OR program_id IS NOT NULL",
            name="ck_comms_ann_prog_required",
        ),
        Index("ix_comms_ann_tenant_status_pub", "tenant_id", "status", "published_at"),
        Index("ix_comms_ann_tenant_dept_status", "tenant_id", "department_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    announcement_code: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    summary: Mapped[str | None] = mapped_column(String(500), nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    internal_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewer_comments: Mapped[str | None] = mapped_column(Text, nullable=True)
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="general")
    priority: Mapped[str] = mapped_column(String(16), nullable=False, default="normal")
    audience_scope: Mapped[str] = mapped_column(String(24), nullable=False, default="institution")
    department_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    academic_year_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    academic_term_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    program_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft")
    requires_approval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    requires_acknowledgement: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_mandatory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    attachment_refs_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    publish_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    workflow_instance_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


class CommsAnnouncementAudience(Base):
    """Explicit audience targeting row (`comms_announcement_audiences`)."""

    __tablename__ = "comms_announcement_audiences"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "announcement_id"],
            ["comms_announcements.tenant_id", "comms_announcements.id"],
            name="fk_comms_aud_tenant_ann",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_comms_aud_tenant_dept",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_comms_aud_tenant_prog",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "target_type IN ('all_institution', 'department', 'role', 'program')",
            name="ck_comms_aud_type",
        ),
        CheckConstraint(
            "(target_type = 'all_institution' AND department_id IS NULL "
            "AND role_key IS NULL AND program_id IS NULL) "
            "OR (target_type = 'department' AND department_id IS NOT NULL "
            "AND role_key IS NULL AND program_id IS NULL) "
            "OR (target_type = 'role' AND role_key IS NOT NULL "
            "AND department_id IS NULL AND program_id IS NULL) "
            "OR (target_type = 'program' AND program_id IS NOT NULL "
            "AND department_id IS NULL AND role_key IS NULL)",
            name="ck_comms_aud_target_consistency",
        ),
        Index("ix_comms_aud_tenant_ann", "tenant_id", "announcement_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    announcement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    target_type: Mapped[str] = mapped_column(String(24), nullable=False)
    department_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    role_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    program_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("now()"),
        nullable=False,
    )


class CommsAnnouncementRead(Base):
    """Per-user read and acknowledgement receipt (`comms_announcement_reads`)."""

    __tablename__ = "comms_announcement_reads"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "announcement_id",
            "user_id",
            name="uq_comms_ann_read_tenant_ann_user",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "announcement_id"],
            ["comms_announcements.tenant_id", "comms_announcements.id"],
            name="fk_comms_read_tenant_ann",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_comms_read_tenant_mem",
            ondelete="RESTRICT",
        ),
        Index("ix_comms_read_tenant_ann_ack", "tenant_id", "announcement_id", "acknowledged_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    announcement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    read_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledgement_note: Mapped[str | None] = mapped_column(String(255), nullable=True)


class CommsNotificationPreference(Base, TimestampMixin):
    """Per-user, per-institution notification channel & category settings."""

    __tablename__ = "comms_notification_preferences"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", name="uq_comms_pref_tenant_user"),
        ForeignKeyConstraint(
            ["tenant_id", "membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_comms_pref_tenant_mem",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "digest_mode IN ('immediate', 'daily_summary', 'in_app_only')",
            name="ck_comms_pref_digest_mode",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    announcements_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    workflow_tasks_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    academics_exams_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    finance_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    placement_services_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    digest_mode: Mapped[str] = mapped_column(String(24), nullable=False, default="immediate")


class CommsNotification(Base):
    """Tenant-scoped internal notification record (`comms_notifications`)."""

    __tablename__ = "comms_notifications"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "recipient_user_id",
            "dedupe_key",
            name="uq_comms_notif_dedupe",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "recipient_membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_comms_notif_tenant_mem",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "category IN ("
            "'announcement', 'workflow_task', 'academic', 'examination', "
            "'finance', 'placement', 'student_service', 'research', 'security', 'system'"
            ")",
            name="ck_comms_notif_category",
        ),
        CheckConstraint(
            "priority IN ('low', 'normal', 'high', 'urgent')",
            name="ck_comms_notif_priority",
        ),
        CheckConstraint("status IN ('unread', 'read')", name="ck_comms_notif_status"),
        CheckConstraint(
            "(status = 'read' AND read_at IS NOT NULL) OR (status = 'unread' AND read_at IS NULL)",
            name="ck_comms_notif_read_at_sync",
        ),
        CheckConstraint("char_length(btrim(title)) >= 2", name="ck_comms_notif_title_len"),
        CheckConstraint("char_length(btrim(dedupe_key)) >= 3", name="ck_comms_notif_dedupe_len"),
        CheckConstraint(
            "action_url IS NULL OR action_url ~ '^/[a-z0-9/_-]+$'",
            name="ck_comms_notif_action_url_safe",
        ),
        Index(
            "ix_comms_notif_inbox",
            "tenant_id",
            "recipient_user_id",
            "status",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    recipient_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    recipient_membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    priority: Mapped[str] = mapped_column(String(16), nullable=False, default="normal")
    is_mandatory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(48), nullable=True)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    action_url: Mapped[str | None] = mapped_column(String(160), nullable=True)
    dedupe_key: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="unread")
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("now()"),
        nullable=False,
    )


class CommsWorkflowAuditEvent(Base):
    """Append-only audit trail for Communication & Workflow mutations."""

    __tablename__ = "comms_workflow_audit_events"
    __table_args__ = (
        CheckConstraint(
            "entity_type IN ("
            "'announcement', 'announcement_audience', 'notification', "
            "'notification_preference', 'workflow_definition', 'workflow_instance', 'workflow_task'"
            ")",
            name="ck_cwf_audit_entity_type",
        ),
        Index(
            "ix_cwf_audit_tenant_entity_created",
            "tenant_id",
            "entity_type",
            "entity_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    previous_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    new_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False, default="-")
    created_txid: Mapped[Any | None] = mapped_column(_PgXid8, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("now()"),
        nullable=False,
    )
