import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID, ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin


class AcademicYear(Base, TimestampMixin):
    """
    Tenant-owned university academic year (`academic_years` table).

    Protected by PostgreSQL Row-Level Security (`tenant_id`).
    History-preserving: archived instead of deleted.
    """

    __tablename__ = "academic_years"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_academic_years_tenant_id_id"),
        UniqueConstraint("tenant_id", "code", name="uq_academic_years_tenant_code"),
        CheckConstraint("start_date < end_date", name="date_order"),
        CheckConstraint(
            "status IN ('draft', 'active', 'completed', 'archived')",
            name="status_valid",
        ),
        ExcludeConstraint(
            ("tenant_id", "="),
            (func.daterange("start_date", "end_date", "[]"), "&&"),
            name="excl_academic_years_no_overlap",
            where=text("status <> 'archived'"),
            using="gist",
        ),
        Index(
            "uq_academic_years_one_active_per_tenant",
            "tenant_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index("ix_academic_years_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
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


class AcademicTerm(Base, TimestampMixin):
    """
    Tenant-owned academic term/semester inside an AcademicYear (`academic_terms` table).

    Composite FK `(tenant_id, academic_year_id) -> academic_years(tenant_id, id)` prevents
    cross-tenant references at the PostgreSQL layer.
    """

    __tablename__ = "academic_terms"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_academic_terms_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "academic_year_id",
            "code",
            name="uq_academic_terms_year_code",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_academic_terms_tenant_year",
            ondelete="RESTRICT",
        ),
        CheckConstraint("start_date < end_date", name="date_order"),
        CheckConstraint(
            "status IN ('draft', 'active', 'completed', 'archived')",
            name="status_valid",
        ),
        ExcludeConstraint(
            ("tenant_id", "="),
            ("academic_year_id", "="),
            (func.daterange("start_date", "end_date", "[]"), "&&"),
            name="excl_academic_terms_no_overlap",
            where=text("status <> 'archived'"),
            using="gist",
        ),
        Index("ix_academic_terms_tenant_year", "tenant_id", "academic_year_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    academic_year_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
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


class Program(Base, TimestampMixin):
    """
    Tenant-owned academic degree/diploma program (`programs` table).

    Reuses the existing `departments` table via composite FK `(tenant_id, department_id)`.
    """

    __tablename__ = "programs"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_programs_tenant_id_id"),
        UniqueConstraint("tenant_id", "code", name="uq_programs_tenant_code"),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_programs_tenant_department",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "duration_semesters >= 1 AND duration_semesters <= 16",
            name="duration_semesters_valid",
        ),
        CheckConstraint(
            "degree_type IN "
            "('undergraduate', 'postgraduate', 'diploma', 'doctoral', 'certificate')",
            name="degree_type_valid",
        ),
        CheckConstraint(
            "status IN ('draft', 'active', 'archived')",
            name="status_valid",
        ),
        Index("ix_programs_tenant_department", "tenant_id", "department_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    department_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    degree_type: Mapped[str] = mapped_column(String(64), nullable=False)
    duration_semesters: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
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


class Course(Base, TimestampMixin):
    """
    Tenant-owned university course catalog item (`courses` table).

    Composite FK `(tenant_id, department_id) -> departments(tenant_id, id)`.
    """

    __tablename__ = "courses"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_courses_tenant_id_id"),
        UniqueConstraint("tenant_id", "code", name="uq_courses_tenant_code"),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_courses_tenant_department",
            ondelete="RESTRICT",
        ),
        CheckConstraint("credits > 0 AND credits <= 40", name="credits_positive"),
        CheckConstraint(
            "course_type IN ('core', 'elective', 'practical', 'project', 'seminar')",
            name="course_type_valid",
        ),
        CheckConstraint(
            "status IN ('draft', 'active', 'archived')",
            name="status_valid",
        ),
        Index("ix_courses_tenant_department", "tenant_id", "department_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    department_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    credits: Mapped[Decimal] = mapped_column(Numeric(4, 1), nullable=False)
    course_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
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


class ProgramCurriculum(Base, TimestampMixin):
    """
    Version-ready mapping between Programs and Courses (`program_curricula` table).

    Composite FKs ensure `program_id`, `course_id`, and optional `academic_year_id`
    strictly belong to the same `tenant_id`.
    """

    __tablename__ = "program_curricula"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "program_id",
            "curriculum_version",
            "course_id",
            name="uq_curricula_program_version_course",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_curricula_tenant_program",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "course_id"],
            ["courses.tenant_id", "courses.id"],
            name="fk_curricula_tenant_course",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_curricula_tenant_academic_year",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "semester_number >= 1 AND semester_number <= 16",
            name="semester_number_valid",
        ),
        CheckConstraint("curriculum_version >= 1", name="curriculum_version_valid"),
        CheckConstraint(
            "course_category IN ('core', 'elective', 'practical', 'project', 'audit')",
            name="course_category_valid",
        ),
        Index(
            "ix_curricula_tenant_program_version",
            "tenant_id",
            "program_id",
            "curriculum_version",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    program_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    course_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    curriculum_version: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1)
    academic_year_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    semester_number: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    course_category: Mapped[str] = mapped_column(String(32), nullable=False)
    is_mandatory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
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
