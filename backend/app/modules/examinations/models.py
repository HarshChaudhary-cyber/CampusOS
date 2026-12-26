import uuid
from datetime import UTC, date, datetime, time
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
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

from app.database.base import Base, TimestampMixin


class _PgXid8(UserDefinedType):
    """PostgreSQL 64-bit transaction ID type (xid8) used for audit provenance."""

    cache_ok = True

    def get_col_spec(self, **kw: object) -> str:
        return "xid8"


class ExaminationCycle(Base, TimestampMixin):
    """
    Tenant-owned university examination cycle anchored to an AcademicYear and AcademicTerm
    (`examination_cycles` table).

    Explicit institutional grading bands (if configured) live in `grading_scale_json`;
    no universal grading scale or attendance shortage rule is assumed.
    """

    __tablename__ = "examination_cycles"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_exam_cycles_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "academic_term_id",
            "id",
            name="uq_exam_cycles_tenant_term_id",
        ),
        UniqueConstraint("tenant_id", "code", name="uq_exam_cycles_tenant_code"),
        ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_exam_cycles_tenant_year",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_term_id"],
            ["academic_terms.tenant_id", "academic_terms.id"],
            name="fk_exam_cycles_tenant_term",
            ondelete="RESTRICT",
        ),
        CheckConstraint("start_date <= end_date", name="ck_exam_cycles_date_order"),
        CheckConstraint(
            "(eligibility_open_date IS NULL AND eligibility_close_date IS NULL) OR "
            "(eligibility_open_date IS NOT NULL AND eligibility_close_date IS NOT NULL "
            "AND eligibility_open_date <= eligibility_close_date)",
            name="ck_exam_cycles_elig_window",
        ),
        CheckConstraint(
            "exam_type IN ('midterm', 'end_term', 'supplementary', 'internal', "
            "'practical', 'arrear', 'special')",
            name="ck_exam_cycles_type_valid",
        ),
        CheckConstraint(
            "status IN ('draft', 'scheduled', 'open', 'in_progress', 'completed', "
            "'results_processing', 'results_published', 'archived')",
            name="ck_exam_cycles_status_valid",
        ),
        Index("ix_exam_cycles_tenant_term_status", "tenant_id", "academic_term_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    academic_year_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    academic_term_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    exam_type: Mapped[str] = mapped_column(String(32), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    eligibility_open_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    eligibility_close_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    grading_scale_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    allow_self_approval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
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


class Examination(Base, TimestampMixin):
    """
    Course-section examination anchored to an ExaminationCycle, CourseOffering, and
    CourseSection (`examinations` table).

    Composite FKs lock `academic_term_id`, `department_id`, `course_id`,
    `course_offering_id`, and `course_section_id` cleanly across tenants and modules.
    """

    __tablename__ = "examinations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_examinations_tenant_id_id"),
        UniqueConstraint("tenant_id", "cycle_id", "code", name="uq_examinations_tenant_cycle_code"),
        UniqueConstraint(
            "tenant_id",
            "course_section_id",
            "id",
            name="uq_examinations_tenant_section_id",
        ),
        UniqueConstraint("tenant_id", "cycle_id", "id", name="uq_examinations_tenant_cycle_id"),
        ForeignKeyConstraint(
            ["tenant_id", "academic_term_id", "cycle_id"],
            [
                "examination_cycles.tenant_id",
                "examination_cycles.academic_term_id",
                "examination_cycles.id",
            ],
            name="fk_examinations_tenant_term_cycle",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            [
                "tenant_id",
                "department_id",
                "academic_term_id",
                "course_id",
                "course_offering_id",
            ],
            [
                "course_offerings.tenant_id",
                "course_offerings.department_id",
                "course_offerings.academic_term_id",
                "course_offerings.course_id",
                "course_offerings.id",
            ],
            name="fk_examinations_tenant_offering_ctx",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "course_offering_id", "course_section_id"],
            [
                "course_sections.tenant_id",
                "course_sections.offering_id",
                "course_sections.id",
            ],
            name="fk_examinations_tenant_offering_section",
            ondelete="RESTRICT",
        ),
        CheckConstraint("max_marks > 0 AND max_marks <= 10000", name="ck_examinations_max_marks"),
        CheckConstraint(
            "passing_marks >= 0 AND passing_marks <= max_marks",
            name="ck_examinations_passing_marks",
        ),
        CheckConstraint(
            "duration_minutes >= 10 AND duration_minutes <= 720",
            name="ck_examinations_duration",
        ),
        CheckConstraint(
            "category IN ('written', 'practical', 'viva', 'project', 'internal', 'combined')",
            name="ck_examinations_category_valid",
        ),
        CheckConstraint(
            "status IN ('draft', 'scheduled', 'active', 'marks_entry', 'verified', "
            "'approved', 'published', 'archived')",
            name="ck_examinations_status_valid",
        ),
        Index("ix_examinations_tenant_cycle_status", "tenant_id", "cycle_id", "status"),
        Index("ix_examinations_tenant_dept", "tenant_id", "department_id"),
        Index("ix_examinations_tenant_section", "tenant_id", "course_section_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    cycle_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    academic_term_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    department_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    course_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    course_offering_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    course_section_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    code: Mapped[str] = mapped_column(String(48), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="written")
    max_marks: Mapped[Decimal] = mapped_column(Numeric(7, 2), nullable=False)
    passing_marks: Mapped[Decimal] = mapped_column(Numeric(7, 2), nullable=False)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=180)
    primary_examiner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    assessment_config_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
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


class ExaminationAssessmentComponent(Base, TimestampMixin):
    """
    Assessment component inside an Examination (`examination_assessment_components` table).

    Supports single-component exams (default component matching Examination.max_marks)
    as well as multi-component exams (theory, practical, internal, viva, project).
    """

    __tablename__ = "examination_assessment_components"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_exam_comp_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "examination_id",
            "id",
            name="uq_exam_comp_tenant_exam_id",
        ),
        UniqueConstraint(
            "tenant_id",
            "examination_id",
            "code",
            name="uq_exam_comp_tenant_exam_code",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "examination_id"],
            ["examinations.tenant_id", "examinations.id"],
            name="fk_exam_comp_tenant_exam",
            ondelete="RESTRICT",
        ),
        CheckConstraint("max_marks > 0 AND max_marks <= 10000", name="ck_exam_comp_max_marks"),
        CheckConstraint(
            "passing_marks >= 0 AND passing_marks <= max_marks",
            name="ck_exam_comp_passing_marks",
        ),
        CheckConstraint(
            "component_type IN ('theory', 'practical', 'internal', 'viva', 'project')",
            name="ck_exam_comp_type_valid",
        ),
        CheckConstraint("display_order >= 1 AND display_order <= 50", name="ck_exam_comp_order"),
        Index("ix_exam_comp_tenant_exam", "tenant_id", "examination_id", "display_order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    examination_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    component_type: Mapped[str] = mapped_column(String(32), nullable=False, default="theory")
    max_marks: Mapped[Decimal] = mapped_column(Numeric(7, 2), nullable=False)
    passing_marks: Mapped[Decimal] = mapped_column(Numeric(7, 2), nullable=False)
    display_order: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1)
    is_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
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


class ExaminationSession(Base, TimestampMixin):
    """
    Scheduled sitting for an Examination in an AcademicRoom (`examination_sessions` table).

    Reuses `academic_rooms` directly without duplicating campus room inventory.
    """

    __tablename__ = "examination_sessions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_exam_sess_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "examination_id",
            "id",
            name="uq_exam_sess_tenant_exam_id",
        ),
        UniqueConstraint(
            "tenant_id",
            "room_id",
            "id",
            name="uq_exam_sess_tenant_room_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "examination_id"],
            ["examinations.tenant_id", "examinations.id"],
            name="fk_exam_sess_tenant_exam",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "room_id"],
            ["academic_rooms.tenant_id", "academic_rooms.id"],
            name="fk_exam_sess_tenant_room",
            ondelete="RESTRICT",
        ),
        CheckConstraint("start_time < end_time", name="ck_exam_sess_time_order"),
        CheckConstraint(
            "allocated_capacity > 0 AND allocated_capacity <= 5000",
            name="ck_exam_sess_capacity",
        ),
        CheckConstraint(
            "status IN ('scheduled', 'in_progress', 'completed', 'cancelled')",
            name="ck_exam_sess_status_valid",
        ),
        Index("ix_exam_sess_tenant_date_room", "tenant_id", "session_date", "room_id"),
        Index("ix_exam_sess_tenant_exam", "tenant_id", "examination_id"),
        Index("ix_exam_sess_tenant_invig", "tenant_id", "invigilator_user_id", "session_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    examination_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    room_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    invigilator_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    session_date: Mapped[date] = mapped_column(Date, nullable=False)
    start_time: Mapped[time] = mapped_column(Time(timezone=False), nullable=False)
    end_time: Mapped[time] = mapped_column(Time(timezone=False), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    allocated_capacity: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="scheduled")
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


class ExaminationCandidate(Base, TimestampMixin):
    """
    Canonical examination candidate linked to Student, CourseRegistration, and Examination
    (`examination_candidates` table).

    Composite FKs guarantee:
    1) `course_section_id` matches the parent `Examination`.
    2) `course_registration_id` belongs to BOTH `student_id` AND `course_section_id`.
    3) Active seating is tracked in `examination_seating` under examination-scoped partial
       unique index `uq_exam_seating_active_exam_cand`, permitting cancellation and
       reassignment across sessions within the same examination while retaining history.
    """

    __tablename__ = "examination_candidates"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_exam_cand_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "examination_id",
            "id",
            name="uq_exam_cand_tenant_exam_id",
        ),
        UniqueConstraint(
            "tenant_id",
            "examination_id",
            "student_id",
            name="uq_exam_cand_tenant_exam_student",
        ),
        UniqueConstraint(
            "tenant_id",
            "examination_id",
            "student_id",
            "id",
            name="uq_exam_cand_tenant_exam_stu_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "course_section_id", "examination_id"],
            [
                "examinations.tenant_id",
                "examinations.course_section_id",
                "examinations.id",
            ],
            name="fk_exam_cand_tenant_exam_section",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_exam_cand_tenant_student",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "course_section_id", "student_id", "course_registration_id"],
            [
                "course_registrations.tenant_id",
                "course_registrations.section_id",
                "course_registrations.student_id",
                "course_registrations.id",
            ],
            name="fk_exam_cand_tenant_reg_sec_student",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "eligibility_status IN ('pending', 'eligible', 'ineligible', 'exempted', 'withdrawn')",
            name="ck_exam_cand_elig_valid",
        ),
        CheckConstraint(
            "enrollment_status IN ('enrolled', 'withdrawn', 'barred')",
            name="ck_exam_cand_enroll_valid",
        ),
        Index(
            "uq_exam_cand_tenant_exam_hall_ticket",
            "tenant_id",
            "examination_id",
            "hall_ticket_number",
            unique=True,
            postgresql_where=text("hall_ticket_number IS NOT NULL"),
        ),
        Index("ix_exam_cand_tenant_exam_elig", "tenant_id", "examination_id", "eligibility_status"),
        Index("ix_exam_cand_tenant_student", "tenant_id", "student_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    examination_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    course_section_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    course_registration_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    hall_ticket_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    eligibility_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    eligibility_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    eligibility_decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    eligibility_decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    attendance_rate_snapshot: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    attendance_marked_sessions_snapshot: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attendance_attended_sessions_snapshot: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    enrollment_status: Mapped[str] = mapped_column(String(32), nullable=False, default="enrolled")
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


class ExaminationSeating(Base, TimestampMixin):
    """
    Examination seating assignment linking Candidate, ExaminationSession, and Room
    (`examination_seating` table).

    Partial unique indexes guarantee one active `'assigned'` seat per candidate across the
    entire examination (`uq_exam_seating_active_exam_cand`) and no duplicate `'assigned'`
    `seat_code` within an ExaminationSession.
    """

    __tablename__ = "examination_seating"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_exam_seat_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "examination_id", "examination_session_id"],
            [
                "examination_sessions.tenant_id",
                "examination_sessions.examination_id",
                "examination_sessions.id",
            ],
            name="fk_exam_seat_tenant_exam_session",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "room_id", "examination_session_id"],
            [
                "examination_sessions.tenant_id",
                "examination_sessions.room_id",
                "examination_sessions.id",
            ],
            name="fk_exam_seat_tenant_room_session",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "examination_id", "candidate_id"],
            [
                "examination_candidates.tenant_id",
                "examination_candidates.examination_id",
                "examination_candidates.id",
            ],
            name="fk_exam_seat_tenant_exam_cand",
            ondelete="RESTRICT",
        ),
        CheckConstraint("char_length(btrim(seat_code)) >= 1", name="ck_exam_seat_code_nonempty"),
        CheckConstraint("status IN ('assigned', 'cancelled')", name="ck_exam_seat_status_valid"),
        Index(
            "uq_exam_seating_active_seat",
            "tenant_id",
            "examination_session_id",
            "seat_code",
            unique=True,
            postgresql_where=text("status = 'assigned'"),
        ),
        Index(
            "uq_exam_seating_active_exam_cand",
            "tenant_id",
            "examination_id",
            "candidate_id",
            unique=True,
            postgresql_where=text("status = 'assigned'"),
        ),
        Index("ix_exam_seat_tenant_sess", "tenant_id", "examination_session_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    examination_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    examination_session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    candidate_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    room_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    seat_code: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="assigned")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    assigned_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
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


class ExaminationMark(Base, TimestampMixin):
    """
    Component marks entry per ExaminationCandidate (`examination_marks` table).

    Enforces component bounds via DB trigger (`marks_obtained <= component.max_marks`),
    consistent candidate-student-examination composite FKs, and blocks edits after
    parent examination publication unless performed via authorized result correction.
    """

    __tablename__ = "examination_marks"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_exam_marks_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "candidate_id",
            "component_id",
            name="uq_exam_marks_cand_comp",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "examination_id", "component_id"],
            [
                "examination_assessment_components.tenant_id",
                "examination_assessment_components.examination_id",
                "examination_assessment_components.id",
            ],
            name="fk_exam_marks_tenant_comp",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "examination_id", "student_id", "candidate_id"],
            [
                "examination_candidates.tenant_id",
                "examination_candidates.examination_id",
                "examination_candidates.student_id",
                "examination_candidates.id",
            ],
            name="fk_exam_marks_tenant_cand_stu",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "attendance_status IN ('present', 'absent', 'exempted')",
            name="ck_exam_marks_att_valid",
        ),
        CheckConstraint(
            "(attendance_status = 'present' AND marks_obtained IS NOT NULL "
            "AND marks_obtained >= 0 AND marks_obtained <= max_marks_snapshot) OR "
            "(attendance_status IN ('absent', 'exempted') AND marks_obtained IS NULL)",
            name="ck_exam_marks_value_bounds",
        ),
        CheckConstraint(
            "status IN ('draft', 'submitted', 'verified', 'moderated')",
            name="ck_exam_marks_status_valid",
        ),
        Index("ix_exam_marks_tenant_exam", "tenant_id", "examination_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    examination_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    component_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    candidate_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    attendance_status: Mapped[str] = mapped_column(String(32), nullable=False, default="present")
    marks_obtained: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)
    max_marks_snapshot: Mapped[Decimal] = mapped_column(Numeric(7, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    moderation_delta: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)
    moderation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    entered_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    entered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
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


class ExaminationResult(Base, TimestampMixin):
    """
    Aggregated candidate examination result (`examination_results` table).

    Protected by PostgreSQL immutability trigger once `is_published = TRUE`: silent
    overwrites fail closed (`EXAM_RESULT_PUBLISHED_IMMUTABLE`), requiring explicit
    audited correction metadata and dedicated `exams.results.correct` authority.
    """

    __tablename__ = "examination_results"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_exam_results_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "examination_id",
            "candidate_id",
            name="uq_exam_results_tenant_exam_cand",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "examination_id", "student_id", "candidate_id"],
            [
                "examination_candidates.tenant_id",
                "examination_candidates.examination_id",
                "examination_candidates.student_id",
                "examination_candidates.id",
            ],
            name="fk_exam_results_tenant_cand_stu",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "total_marks_obtained >= 0 AND total_marks_obtained <= max_marks",
            name="ck_exam_results_marks_bounds",
        ),
        CheckConstraint(
            "percentage >= 0 AND percentage <= 100",
            name="ck_exam_results_pct_bounds",
        ),
        CheckConstraint(
            "result_status IN ('pass', 'fail', 'absent', 'incomplete', 'withheld')",
            name="ck_exam_results_status_valid",
        ),
        CheckConstraint(
            "approval_status IN ('pending', 'approved', 'withheld')",
            name="ck_exam_results_approval_valid",
        ),
        Index("ix_exam_results_tenant_exam_pub", "tenant_id", "examination_id", "is_published"),
        Index("ix_exam_results_tenant_student_pub", "tenant_id", "student_id", "is_published"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    examination_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    candidate_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    total_marks_obtained: Mapped[Decimal] = mapped_column(Numeric(8, 2), nullable=False)
    max_marks: Mapped[Decimal] = mapped_column(Numeric(8, 2), nullable=False)
    percentage: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    grade: Mapped[str | None] = mapped_column(String(16), nullable=True)
    result_status: Mapped[str] = mapped_column(String(32), nullable=False)
    approval_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    calculated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    calculated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_published: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    last_corrected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_corrected_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    last_correction_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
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


class ExaminationAuditEvent(Base):
    """
    Append-only examination audit trail (`examination_audit_events` table).

    Protected by PostgreSQL RLS, no UPDATE/DELETE privileges for `campusos_app`,
    and a BEFORE UPDATE OR DELETE immutability trigger (`EXAM_AUDIT_APPEND_ONLY`).
    """

    __tablename__ = "examination_audit_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "cycle_id"],
            ["examination_cycles.tenant_id", "examination_cycles.id"],
            name="fk_exam_audit_tenant_cycle",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "examination_id"],
            ["examinations.tenant_id", "examinations.id"],
            name="fk_exam_audit_tenant_exam",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "examination_session_id"],
            ["examination_sessions.tenant_id", "examination_sessions.id"],
            name="fk_exam_audit_tenant_session",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "candidate_id"],
            ["examination_candidates.tenant_id", "examination_candidates.id"],
            name="fk_exam_audit_tenant_candidate",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "mark_id"],
            ["examination_marks.tenant_id", "examination_marks.id"],
            name="fk_exam_audit_tenant_mark",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "result_id"],
            ["examination_results.tenant_id", "examination_results.id"],
            name="fk_exam_audit_tenant_result",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_exam_audit_tenant_student",
            ondelete="RESTRICT",
        ),
        Index("ix_exam_audit_tenant_exam_time", "tenant_id", "examination_id", "created_at"),
        Index("ix_exam_audit_tenant_cycle_time", "tenant_id", "cycle_id", "created_at"),
        Index(
            "ix_exam_audit_tenant_result_txid",
            "tenant_id",
            "result_id",
            "created_txid",
            postgresql_where=text("result_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    cycle_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    examination_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    examination_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    candidate_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    mark_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    result_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    student_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_value_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    new_value_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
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
