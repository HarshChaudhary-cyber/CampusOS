import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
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


class CourseOffering(Base, TimestampMixin):
    """
    Course made available for student registration in a specific AcademicTerm
    (`course_offerings` table).

    Never duplicates authoritative course metadata (code/title/credits live on `Course`).
    Anchors department-level RBAC via `(tenant_id, department_id)`.
    """

    __tablename__ = "course_offerings"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_course_offerings_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_course_offerings_tenant_department",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "course_id"],
            ["courses.tenant_id", "courses.id"],
            name="fk_course_offerings_tenant_course",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_course_offerings_tenant_year",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_term_id"],
            ["academic_terms.tenant_id", "academic_terms.id"],
            name="fk_course_offerings_tenant_term",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_course_offerings_tenant_program",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('draft', 'open', 'closed', 'archived')",
            name="ck_course_offerings_status_valid",
        ),
        Index(
            "uq_course_offerings_term_course_program",
            "tenant_id",
            "academic_term_id",
            "course_id",
            "program_id",
            unique=True,
            postgresql_where=text("program_id IS NOT NULL AND status <> 'archived'"),
        ),
        Index(
            "uq_course_offerings_term_course_general",
            "tenant_id",
            "academic_term_id",
            "course_id",
            unique=True,
            postgresql_where=text("program_id IS NULL AND status <> 'archived'"),
        ),
        Index("ix_course_offerings_tenant_term", "tenant_id", "academic_term_id"),
        Index("ix_course_offerings_tenant_department", "tenant_id", "department_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    department_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    course_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    academic_year_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    academic_term_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    program_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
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


class CourseSection(Base, TimestampMixin):
    """
    Delivery section inside a CourseOffering (`course_sections` table).

    `current_enrollment` is updated transactionally under `FOR UPDATE` section locks
    and protected by DB `CHECK (current_enrollment >= 0 AND current_enrollment <= max_capacity)`.
    Nullable `faculty_user_id` and `room_reference` prepare the model for M13 timetabling.
    """

    __tablename__ = "course_sections"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_course_sections_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "offering_id",
            "id",
            name="uq_course_sections_tenant_offering_id",
        ),
        UniqueConstraint(
            "tenant_id",
            "offering_id",
            "section_code",
            name="uq_course_sections_offering_code",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "offering_id"],
            ["course_offerings.tenant_id", "course_offerings.id"],
            name="fk_course_sections_tenant_offering",
            ondelete="RESTRICT",
        ),
        CheckConstraint("max_capacity > 0 AND max_capacity <= 2000", name="ck_section_max_cap"),
        CheckConstraint(
            "current_enrollment >= 0 AND current_enrollment <= max_capacity",
            name="ck_section_enrollment_bounds",
        ),
        CheckConstraint(
            "status IN ('open', 'closed', 'archived')",
            name="ck_course_sections_status_valid",
        ),
        Index("ix_course_sections_tenant_offering", "tenant_id", "offering_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    offering_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    section_code: Mapped[str] = mapped_column(String(32), nullable=False)
    section_name: Mapped[str] = mapped_column(String(120), nullable=False)
    max_capacity: Mapped[int] = mapped_column(Integer, nullable=False)
    current_enrollment: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="open")
    faculty_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    room_reference: Mapped[str | None] = mapped_column(String(64), nullable=True)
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


class CourseRegistration(Base, TimestampMixin):
    """
    Staff-assisted student registration in a CourseSection (`course_registrations`).

    Composite FK `(tenant_id, offering_id, section_id)` guarantees section belongs to
    the exact offering in the same tenant, and partial unique index
    `uq_course_registrations_one_active` prevents concurrent duplicate active enrollments.
    """

    __tablename__ = "course_registrations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_course_reg_tenant_student",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "offering_id"],
            ["course_offerings.tenant_id", "course_offerings.id"],
            name="fk_course_reg_tenant_offering",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "offering_id", "section_id"],
            [
                "course_sections.tenant_id",
                "course_sections.offering_id",
                "course_sections.id",
            ],
            name="fk_course_reg_tenant_offering_section",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('registered', 'dropped')",
            name="ck_course_reg_status_valid",
        ),
        Index(
            "uq_course_registrations_one_active",
            "tenant_id",
            "student_id",
            "offering_id",
            unique=True,
            postgresql_where=text("status = 'registered'"),
        ),
        Index("ix_course_reg_tenant_section_status", "tenant_id", "section_id", "status"),
        Index("ix_course_reg_tenant_student_status", "tenant_id", "student_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    offering_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    section_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="registered")
    registered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    registered_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    dropped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dropped_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    drop_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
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
