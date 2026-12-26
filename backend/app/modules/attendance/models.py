import uuid
from datetime import UTC, date, datetime, time

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin


class AttendanceSession(Base, TimestampMixin):
    """
    Tenant-owned attendance session anchored to one scheduled TimetableSession occurrence
    (`attendance_sessions` table).

    Protected by PostgreSQL Row-Level Security (`tenant_id`), composite tenant FKs, and
    uniqueness `(tenant_id, timetable_session_id, occurrence_date)`.
    """

    __tablename__ = "attendance_sessions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_att_sessions_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "course_section_id",
            "id",
            name="uq_att_sessions_tenant_section_id",
        ),
        UniqueConstraint(
            "tenant_id",
            "timetable_session_id",
            "occurrence_date",
            name="uq_att_sessions_tenant_tt_occ_date",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_att_sessions_tenant_year",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_term_id"],
            ["academic_terms.tenant_id", "academic_terms.id"],
            name="fk_att_sessions_tenant_term",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_att_sessions_tenant_department",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "timetable_id"],
            ["timetables.tenant_id", "timetables.id"],
            name="fk_att_sessions_tenant_timetable",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "timetable_session_id"],
            ["timetable_sessions.tenant_id", "timetable_sessions.id"],
            name="fk_att_sessions_tenant_tt_session",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            [
                "tenant_id",
                "timetable_id",
                "course_offering_id",
                "course_section_id",
                "timetable_session_id",
            ],
            [
                "timetable_sessions.tenant_id",
                "timetable_sessions.timetable_id",
                "timetable_sessions.course_offering_id",
                "timetable_sessions.course_section_id",
                "timetable_sessions.id",
            ],
            name="fk_att_sessions_tenant_tt_ctx",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "course_offering_id"],
            ["course_offerings.tenant_id", "course_offerings.id"],
            name="fk_att_sessions_tenant_offering",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "course_offering_id", "course_section_id"],
            [
                "course_sections.tenant_id",
                "course_sections.offering_id",
                "course_sections.id",
            ],
            name="fk_att_sessions_tenant_offering_section",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "scheduled_start_time < scheduled_end_time",
            name="ck_att_sessions_time_order",
        ),
        CheckConstraint(
            "status IN ('open', 'submitted', 'locked')",
            name="ck_att_sessions_status_valid",
        ),
        Index(
            "ix_att_sessions_tenant_date_status",
            "tenant_id",
            "occurrence_date",
            "status",
        ),
        Index(
            "ix_att_sessions_tenant_section_date",
            "tenant_id",
            "course_section_id",
            "occurrence_date",
        ),
        Index(
            "ix_att_sessions_tenant_faculty_date",
            "tenant_id",
            "faculty_user_id",
            "occurrence_date",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    academic_year_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    academic_term_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    department_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    timetable_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    timetable_session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    course_offering_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    course_section_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    faculty_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    occurrence_date: Mapped[date] = mapped_column(Date, nullable=False)
    scheduled_start_time: Mapped[time] = mapped_column(Time(timezone=False), nullable=False)
    scheduled_end_time: Mapped[time] = mapped_column(Time(timezone=False), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="open")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    opened_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    locked_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    last_reopened_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_reopened_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    last_reopen_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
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


class AttendanceRecord(Base, TimestampMixin):
    """
    Student attendance status for a single AttendanceSession (`attendance_records` table).

    Rows are never auto-created as 'absent' when a session is opened; they are stored
    explicitly when marked (`present`, `absent`, `late`, or `excused`). Database trigger
    `trg_enforce_open_attendance_record_write` locks the parent `attendance_sessions` row
    `FOR UPDATE` and rejects writes unless the parent session status is `open`.
    """

    __tablename__ = "attendance_records"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_att_records_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "attendance_session_id",
            "student_id",
            "id",
            name="uq_att_records_tenant_sess_stu_id",
        ),
        UniqueConstraint(
            "tenant_id",
            "attendance_session_id",
            "student_id",
            name="uq_att_records_session_student",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "attendance_session_id"],
            ["attendance_sessions.tenant_id", "attendance_sessions.id"],
            name="fk_att_records_tenant_session",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "course_section_id", "attendance_session_id"],
            [
                "attendance_sessions.tenant_id",
                "attendance_sessions.course_section_id",
                "attendance_sessions.id",
            ],
            name="fk_att_records_tenant_session_section",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_att_records_tenant_student",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "course_registration_id"],
            ["course_registrations.tenant_id", "course_registrations.id"],
            name="fk_att_records_tenant_registration",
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
            name="fk_att_records_tenant_reg_sec_student",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('present', 'absent', 'late', 'excused')",
            name="ck_att_records_status_valid",
        ),
        Index("ix_att_records_tenant_student", "tenant_id", "student_id"),
        Index(
            "ix_att_records_tenant_section_student",
            "tenant_id",
            "course_section_id",
            "student_id",
        ),
        Index(
            "ix_att_records_tenant_session_status",
            "tenant_id",
            "attendance_session_id",
            "status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    attendance_session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    course_section_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    course_registration_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    marked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    marked_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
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


class AttendanceAuditEvent(Base):
    """
    Append-only attendance audit trail (`attendance_audit_events` table).

    Protected by PostgreSQL RLS, no UPDATE/DELETE privileges for `campusos_app`,
    and a BEFORE UPDATE OR DELETE immutability trigger.
    """

    __tablename__ = "attendance_audit_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "attendance_session_id"],
            ["attendance_sessions.tenant_id", "attendance_sessions.id"],
            name="fk_att_audit_tenant_session",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "attendance_record_id"],
            ["attendance_records.tenant_id", "attendance_records.id"],
            name="fk_att_audit_tenant_record",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_att_audit_tenant_student",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "attendance_session_id", "student_id", "attendance_record_id"],
            [
                "attendance_records.tenant_id",
                "attendance_records.attendance_session_id",
                "attendance_records.student_id",
                "attendance_records.id",
            ],
            name="fk_att_audit_tenant_record_ctx",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "attendance_record_id IS NULL OR student_id IS NOT NULL",
            name="ck_att_audit_record_requires_student",
        ),
        CheckConstraint(
            "action IN ('session_opened', 'records_marked', 'session_submitted', "
            "'session_locked', 'session_reopened', 'record_corrected')",
            name="ck_att_audit_action_valid",
        ),
        Index(
            "ix_att_audit_tenant_session_time",
            "tenant_id",
            "attendance_session_id",
            "created_at",
        ),
        Index(
            "ix_att_audit_tenant_student_time",
            "tenant_id",
            "student_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    attendance_session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    attendance_record_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    student_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    new_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
