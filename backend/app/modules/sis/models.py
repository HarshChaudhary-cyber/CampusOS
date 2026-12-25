import uuid
from datetime import date, datetime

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
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin


class StudentNumberCounter(Base):
    """
    Concurrency-safe per-tenant, per-cohort counter (`student_number_counters` table).

    Updated atomically inside the same ACID conversion transaction via PostgreSQL
    `INSERT ... ON CONFLICT (tenant_id, cohort_key) DO UPDATE ... RETURNING last_seq`.
    Failed conversions automatically roll back sequence increments.
    """

    __tablename__ = "student_number_counters"
    __table_args__ = (
        CheckConstraint("last_seq >= 0", name="ck_student_number_counters_nonneg"),
        CheckConstraint("char_length(cohort_key) >= 1", name="ck_student_number_counters_key"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    cohort_key: Mapped[str] = mapped_column(String(16), primary_key=True)
    last_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class Student(Base, TimestampMixin):
    """
    Tenant-owned canonical enrolled student master record (`students` table).

    Created transactionally from an approved admission application via a 1:1
    unique composite FK `(tenant_id, admission_application_id)`. Reuses the
    originating `Applicant` record for source prospective-student demographics.
    Protected by PostgreSQL RLS and archive-preserving grants (no DELETE).
    """

    __tablename__ = "students"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_students_tenant_id_id"),
        UniqueConstraint("tenant_id", "student_number", name="uq_students_tenant_number"),
        UniqueConstraint(
            "tenant_id",
            "admission_application_id",
            name="uq_students_tenant_application",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "admission_application_id"],
            ["applications.tenant_id", "applications.id"],
            name="fk_students_tenant_application",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "applicant_id"],
            ["applicants.tenant_id", "applicants.id"],
            name="fk_students_tenant_applicant",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('enrolled', 'on_leave', 'graduated', 'withdrawn', 'suspended')",
            name="ck_students_status_valid",
        ),
        Index(
            "uq_students_tenant_user",
            "tenant_id",
            "user_id",
            unique=True,
            postgresql_where=text("user_id IS NOT NULL"),
        ),
        Index("ix_students_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    student_number: Mapped[str] = mapped_column(String(32), nullable=False)
    admission_application_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    applicant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    preferred_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    institutional_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    phone_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    emergency_contact_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    emergency_contact_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="enrolled")
    enrolled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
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


class StudentAcademicAssociation(Base, TimestampMixin):
    """
    Tenant-owned student academic program & cohort association (`student_academic_associations`).

    Anchors department-level RBAC scope via `department_id` and guarantees every
    referenced program, academic year, and optional academic term resides strictly
    within the same tenant via composite foreign keys.
    """

    __tablename__ = "student_academic_associations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_student_assoc_tenant_student",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_student_assoc_tenant_department",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_student_assoc_tenant_program",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_student_assoc_tenant_year",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_term_id"],
            ["academic_terms.tenant_id", "academic_terms.id"],
            name="fk_student_assoc_tenant_term",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "academic_status IN ('active', 'completed', 'deferred', 'discontinued')",
            name="ck_student_assoc_status_valid",
        ),
        Index(
            "uq_student_assoc_one_primary",
            "tenant_id",
            "student_id",
            unique=True,
            postgresql_where=text("is_primary = true"),
        ),
        Index("ix_student_assoc_tenant_student", "tenant_id", "student_id"),
        Index("ix_student_assoc_tenant_department", "tenant_id", "department_id"),
        Index("ix_student_assoc_tenant_program", "tenant_id", "program_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    department_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    program_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    academic_year_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    academic_term_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    cohort_label: Mapped[str] = mapped_column(String(32), nullable=False)
    academic_status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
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
