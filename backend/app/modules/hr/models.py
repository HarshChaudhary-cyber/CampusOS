import uuid
from datetime import UTC, date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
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
    """PostgreSQL 64-bit transaction ID type (`xid8`) for HR audit provenance."""

    cache_ok = True

    def get_col_spec(self, **kw: object) -> str:
        return "xid8"


class HrEmployeeNumberCounter(Base, TimestampMixin):
    """Per-tenant, per-year sequence counter for `EMP-<YYYY>-<NNNNNN>` numbers."""

    __tablename__ = "hr_employee_number_counters"
    __table_args__ = (
        UniqueConstraint("tenant_id", "period_key", name="uq_hr_emp_counters_tenant_period"),
        CheckConstraint("last_seq >= 0", name="ck_hr_emp_counters_nonneg"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    period_key: Mapped[str] = mapped_column(String(16), nullable=False)
    last_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class Employee(Base, TimestampMixin):
    """
    Institutional employee record (`employees` table).

    Integrates with global `users` and tenant `institutional_memberships` without creating
    duplicate login credentials, while allowing unlinked staff records without login accounts.
    """

    __tablename__ = "employees"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_employees_tenant_id_id"),
        UniqueConstraint("tenant_id", "employee_number", name="uq_employees_tenant_emp_number"),
        UniqueConstraint("tenant_id", "employee_type", "id", name="uq_employees_tenant_type_id"),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_employees_tenant_dept",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_employees_tenant_membership",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "reporting_manager_employee_id"],
            ["employees.tenant_id", "employees.id"],
            name="fk_employees_tenant_manager",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "employee_type IN ('faculty', 'administrative', 'technical', 'support', 'other')",
            name="ck_employees_type",
        ),
        CheckConstraint(
            "employment_status IN ('draft', 'active', 'on_leave', 'suspended', 'terminated')",
            name="ck_employees_status",
        ),
        CheckConstraint(
            "employment_type IN ('permanent', 'contract', 'visiting', 'temporary', 'other')",
            name="ck_employees_employment_type",
        ),
        CheckConstraint(
            "employment_end_date IS NULL OR employment_end_date >= joining_date",
            name="ck_employees_dates",
        ),
        CheckConstraint(
            "(employment_status = 'terminated' AND employment_end_date IS NOT NULL) "
            "OR (employment_status <> 'terminated' AND employment_end_date IS NULL)",
            name="ck_employees_end_date_lifecycle",
        ),
        CheckConstraint(
            "work_email IS NULL OR work_email = lower(btrim(work_email))",
            name="ck_employees_email_norm",
        ),
        CheckConstraint(
            "reporting_manager_employee_id IS NULL OR reporting_manager_employee_id <> id",
            name="ck_employees_manager_not_self",
        ),
        Index(
            "uq_employees_tenant_user",
            "tenant_id",
            "user_id",
            unique=True,
            postgresql_where=text("user_id IS NOT NULL"),
        ),
        Index(
            "uq_employees_tenant_work_email",
            "tenant_id",
            "work_email",
            unique=True,
            postgresql_where=text("work_email IS NOT NULL"),
        ),
        Index("ix_employees_tenant_dept", "tenant_id", "department_id"),
        Index("ix_employees_tenant_status", "tenant_id", "employment_status"),
        Index("ix_employees_tenant_type", "tenant_id", "employee_type"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    employee_number: Mapped[str] = mapped_column(String(40), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    department_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    reporting_manager_employee_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    preferred_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    employee_type: Mapped[str] = mapped_column(String(32), nullable=False)
    employment_status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    employment_type: Mapped[str] = mapped_column(String(32), nullable=False, default="permanent")
    designation: Mapped[str] = mapped_column(String(120), nullable=False)
    job_title: Mapped[str] = mapped_column(String(160), nullable=False)
    work_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    work_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    office_location: Mapped[str | None] = mapped_column(String(120), nullable=True)
    joining_date: Mapped[date] = mapped_column(Date, nullable=False)
    employment_end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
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


class FacultyProfile(Base, TimestampMixin):
    """
    Faculty-specific academic profile separated from general employee HR fields
    (`faculty_profiles` table).
    """

    __tablename__ = "faculty_profiles"
    __table_args__ = (
        UniqueConstraint("tenant_id", "employee_id", name="uq_faculty_profiles_tenant_employee"),
        ForeignKeyConstraint(
            ["tenant_id", "employee_id"],
            ["employees.tenant_id", "employees.id"],
            name="fk_fac_prof_tenant_employee",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_fac_prof_tenant_dept",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "academic_rank IN ("
            "'professor', 'associate_professor', 'assistant_professor', "
            "'lecturer', 'visiting_faculty', 'emeritus', 'other'"
            ")",
            name="ck_fac_prof_rank",
        ),
        CheckConstraint(
            "faculty_status IN ('active', 'on_leave', 'inactive', 'retired')",
            name="ck_fac_prof_status",
        ),
        CheckConstraint(
            "NOT is_eligible_for_teaching OR faculty_status = 'active'",
            name="ck_fac_prof_teaching_requires_active",
        ),
        Index("ix_faculty_profiles_tenant_dept", "tenant_id", "department_id"),
        Index("ix_faculty_profiles_tenant_status", "tenant_id", "faculty_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    employee_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    department_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    academic_rank: Mapped[str] = mapped_column(
        String(40), nullable=False, default="assistant_professor"
    )
    highest_qualification: Mapped[str | None] = mapped_column(String(200), nullable=True)
    specialization: Mapped[str | None] = mapped_column(String(240), nullable=True)
    research_interests: Mapped[str | None] = mapped_column(Text, nullable=True)
    professional_bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    orcid_or_scholar_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    faculty_joining_date: Mapped[date] = mapped_column(Date, nullable=False)
    faculty_status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    is_eligible_for_teaching: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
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


class EmployeeEmploymentHistory(Base):
    """
    Append-only institutional employment lifecycle log (`employee_employment_history` table).

    Protected by `SELECT, INSERT` grants and BEFORE UPDATE/DELETE trigger.
    """

    __tablename__ = "employee_employment_history"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "employee_id"],
            ["employees.tenant_id", "employees.id"],
            name="fk_hr_hist_tenant_employee",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "event_type IN ("
            "'initial_appointment', 'profile_update', 'designation_change', "
            "'department_transfer', 'employment_type_change', 'status_change', "
            "'leave_change', 'suspension', 'termination', 'reactivation'"
            ")",
            name="ck_hr_hist_event_type",
        ),
        Index(
            "ix_hr_emp_hist_tenant_emp_created",
            "tenant_id",
            "employee_id",
            "created_at",
        ),
        Index(
            "ix_hr_hist_tenant_emp_txid",
            "tenant_id",
            "employee_id",
            "created_txid",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    employee_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    previous_values_json: Mapped[dict[str, object] | None] = mapped_column(JSONB, nullable=True)
    new_values_json: Mapped[dict[str, object] | None] = mapped_column(JSONB, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_txid: Mapped[int | None] = mapped_column(
        _PgXid8(),
        nullable=True,
        server_default=text("pg_current_xact_id()"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class HrAuditEvent(Base):
    """
    Append-only HR audit log (`hr_audit_events` table) with server-forced `xid8` tx provenance.
    """

    __tablename__ = "hr_audit_events"
    __table_args__ = (
        CheckConstraint(
            "entity_type IN ('employee', 'faculty_profile')",
            name="ck_hr_audit_entity_type",
        ),
        Index("ix_hr_audit_tenant_entity", "tenant_id", "entity_type", "entity_id", "created_at"),
        Index(
            "ix_hr_audit_tenant_entity_txid",
            "tenant_id",
            "entity_type",
            "entity_id",
            "created_txid",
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
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_value_json: Mapped[dict[str, object] | None] = mapped_column(JSONB, nullable=True)
    new_value_json: Mapped[dict[str, object] | None] = mapped_column(JSONB, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_txid: Mapped[int | None] = mapped_column(
        _PgXid8(),
        nullable=True,
        server_default=text("pg_current_xact_id()"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
