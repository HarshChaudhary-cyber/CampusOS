import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin


class StudentServiceCounter(Base, TimestampMixin):
    """Per-tenant, per-year service request sequence (`student_service_counters`)."""

    __tablename__ = "student_service_counters"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "counter_type",
            "period_key",
            name="uq_ssvc_counters_tenant_type_period",
        ),
        CheckConstraint("counter_type IN ('request')", name="ck_ssvc_counters_type"),
        CheckConstraint("last_seq >= 0", name="ck_ssvc_counters_nonneg"),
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


class StudentServiceCategory(Base, TimestampMixin):
    """Tenant-scoped student service category (`student_service_categories`)."""

    __tablename__ = "student_service_categories"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_ssvc_cat_tenant_id"),
        UniqueConstraint("tenant_id", "code", name="uq_ssvc_cat_tenant_code"),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_ssvc_cat_tenant_dept",
            ondelete="RESTRICT",
        ),
        CheckConstraint("code = upper(btrim(code))", name="ck_ssvc_cat_code_norm"),
        CheckConstraint("char_length(btrim(code)) >= 2", name="ck_ssvc_cat_code_len"),
        CheckConstraint("char_length(btrim(name)) >= 2", name="ck_ssvc_cat_name_len"),
        CheckConstraint(
            "default_priority IN ('low', 'normal', 'high', 'urgent')",
            name="ck_ssvc_cat_priority",
        ),
        CheckConstraint("display_order >= 0", name="ck_ssvc_cat_order_nonneg"),
        CheckConstraint("status IN ('active', 'inactive')", name="ck_ssvc_cat_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    department_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    default_priority: Mapped[str] = mapped_column(String(16), nullable=False, default="normal")
    display_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class StudentServiceRequest(Base, TimestampMixin):
    """Student service / support ticket (`student_service_requests`)."""

    __tablename__ = "student_service_requests"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_ssvc_req_tenant_id"),
        UniqueConstraint("tenant_id", "request_number", name="uq_ssvc_req_tenant_number"),
        ForeignKeyConstraint(
            ["tenant_id", "category_id"],
            ["student_service_categories.tenant_id", "student_service_categories.id"],
            name="fk_ssvc_req_tenant_cat",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_ssvc_req_tenant_student",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_ssvc_req_tenant_dept",
            ondelete="RESTRICT",
        ),
        CheckConstraint("char_length(btrim(subject)) >= 3", name="ck_ssvc_req_subject_len"),
        CheckConstraint("char_length(btrim(description)) >= 10", name="ck_ssvc_req_desc_len"),
        CheckConstraint(
            "priority IN ('low', 'normal', 'high', 'urgent')", name="ck_ssvc_req_priority"
        ),
        CheckConstraint(
            "status IN ("
            "'submitted', 'triaged', 'in_progress', 'waiting_for_student', "
            "'resolved', 'closed', 'withdrawn', 'cancelled'"
            ")",
            name="ck_ssvc_req_status",
        ),
        CheckConstraint("reopen_count >= 0", name="ck_ssvc_req_reopen_nonneg"),
        Index(
            "ix_ssvc_req_tenant_status_prio_created",
            "tenant_id",
            "status",
            "priority",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    request_number: Mapped[str] = mapped_column(String(32), nullable=False)
    category_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    requester_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    department_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    assigned_to_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    assigned_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[str] = mapped_column(String(16), nullable=False, default="normal")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="submitted")
    resolution_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    public_status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    reopen_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_reopened_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class StudentServiceMessage(Base):
    """Append-only message or staff internal note on a service request."""

    __tablename__ = "student_service_messages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "request_id"],
            ["student_service_requests.tenant_id", "student_service_requests.id"],
            name="fk_ssvc_msg_tenant_req",
            ondelete="RESTRICT",
        ),
        CheckConstraint("sender_role IN ('student', 'staff', 'system')", name="ck_ssvc_msg_sender"),
        CheckConstraint("visibility IN ('public', 'internal_note')", name="ck_ssvc_msg_visibility"),
        CheckConstraint(
            "NOT (sender_role = 'student' AND visibility = 'internal_note')",
            name="ck_ssvc_msg_no_student_internal",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    author_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    sender_role: Mapped[str] = mapped_column(String(16), nullable=False)
    visibility: Mapped[str] = mapped_column(String(24), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class StudentServiceAssignment(Base):
    """Append-only assignment & reassignment history (`student_service_assignments`)."""

    __tablename__ = "student_service_assignments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "request_id"],
            ["student_service_requests.tenant_id", "student_service_requests.id"],
            name="fk_ssvc_assign_tenant_req",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "from_department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_ssvc_assign_from_dept",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "to_department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_ssvc_assign_to_dept",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "event_type IN ('assigned', 'reassigned', 'unassigned')",
            name="ck_ssvc_assign_type",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(24), nullable=False)
    from_department_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    to_department_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    from_assignee_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    to_assignee_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class StudentServiceStatusHistory(Base):
    """Append-only request status history (`student_service_status_history`)."""

    __tablename__ = "student_service_status_history"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "request_id"],
            ["student_service_requests.tenant_id", "student_service_requests.id"],
            name="fk_ssvc_hist_tenant_req",
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    public_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class StudentServiceAuditEvent(Base):
    """Append-only governance audit event (`student_service_audit_events`)."""

    __tablename__ = "student_service_audit_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_value_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    new_value_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
