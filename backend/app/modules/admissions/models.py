import uuid
from datetime import date, datetime
from typing import Any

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
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin


class AdmissionCycle(Base, TimestampMixin):
    """
    Tenant-owned admission cycle (`admission_cycles` table).

    Protected by PostgreSQL Row-Level Security (`tenant_id`) and archive-preserving
    grants (no DELETE granted to runtime `campusos_app`).
    `application_seq` provides atomic per-cycle sequence generation for unique
    `application_number` reference IDs.
    """

    __tablename__ = "admission_cycles"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_admission_cycles_tenant_id_id"),
        UniqueConstraint("tenant_id", "code", name="uq_admission_cycles_tenant_code"),
        ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_admission_cycles_tenant_year",
            ondelete="RESTRICT",
        ),
        CheckConstraint("start_date < end_date", name="ck_admission_cycles_cycle_date_order"),
        CheckConstraint(
            "application_open_date <= application_close_date",
            name="ck_admission_cycles_app_window_order",
        ),
        CheckConstraint(
            "application_open_date >= start_date AND application_close_date <= end_date",
            name="ck_admission_cycles_app_window_within_cycle",
        ),
        CheckConstraint(
            "status IN ('draft', 'scheduled', 'open', 'closed', 'archived')",
            name="ck_admission_cycles_status_valid",
        ),
        CheckConstraint(
            "application_seq >= 0",
            name="ck_admission_cycles_application_seq_nonneg",
        ),
        Index("ix_admission_cycles_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    academic_year_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    admin_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    application_open_date: Mapped[date] = mapped_column(Date, nullable=False)
    application_close_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    form_schema: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=lambda: {"fields": []},
    )
    application_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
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


class AdmissionCycleProgram(Base, TimestampMixin):
    """
    Programs enabled for intake under a specific AdmissionCycle (`admission_cycle_programs`).

    Provides composite `(tenant_id, cycle_id, program_id)` target so PostgreSQL
    enforces that Applications can only select programs configured on the cycle.
    """

    __tablename__ = "admission_cycle_programs"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "cycle_id",
            "program_id",
            name="uq_cycle_programs_tenant_cycle_program",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "cycle_id"],
            ["admission_cycles.tenant_id", "admission_cycles.id"],
            name="fk_cycle_programs_tenant_cycle",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_cycle_programs_tenant_program",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "intake_capacity IS NULL OR intake_capacity > 0",
            name="ck_cycle_programs_capacity_positive",
        ),
        Index("ix_cycle_programs_tenant_cycle", "tenant_id", "cycle_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    cycle_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    program_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    intake_capacity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


class Applicant(Base, TimestampMixin):
    """
    Tenant-owned prospective student master record (`applicants` table).

    Normalized email uniqueness `(tenant_id, normalized_email)` prevents accidental
    duplicate applicant profiles per institution; email is an administrative
    deduplication key only and never confers authentication or authorization.
    """

    __tablename__ = "applicants"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_applicants_tenant_id_id"),
        UniqueConstraint("tenant_id", "normalized_email", name="uq_applicants_tenant_email"),
        CheckConstraint(
            "status IN ('active', 'inactive', 'archived')",
            name="ck_applicants_status_valid",
        ),
        CheckConstraint(
            "country_code IS NULL OR char_length(country_code) = 2",
            name="ck_applicants_country_code_iso2",
        ),
        Index("ix_applicants_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    normalized_email: Mapped[str] = mapped_column(String(320), nullable=False)
    phone_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    date_of_birth: Mapped[date | None] = mapped_column(Date, nullable=True)
    contact_address: Mapped[str | None] = mapped_column(String(500), nullable=True)
    city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    state: Mapped[str | None] = mapped_column(String(120), nullable=True)
    country_code: Mapped[str | None] = mapped_column(String(2), nullable=True)
    guardian_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    guardian_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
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


class Application(Base, TimestampMixin):
    """
    Tenant-owned admission application connecting Cycle, Applicant, and Program.

    Official records are never hard-deleted (DELETE revoked from runtime role).
    Composite FKs guarantee cycle, applicant, program, and cycle-program eligibility
    all reside strictly within the same `tenant_id`.
    """

    __tablename__ = "applications"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_applications_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "application_number",
            name="uq_applications_tenant_number",
        ),
        UniqueConstraint(
            "tenant_id",
            "cycle_id",
            "applicant_id",
            "program_id",
            name="uq_applications_cycle_applicant_program",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "cycle_id"],
            ["admission_cycles.tenant_id", "admission_cycles.id"],
            name="fk_applications_tenant_cycle",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "applicant_id"],
            ["applicants.tenant_id", "applicants.id"],
            name="fk_applications_tenant_applicant",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_applications_tenant_program",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "cycle_id", "program_id"],
            [
                "admission_cycle_programs.tenant_id",
                "admission_cycle_programs.cycle_id",
                "admission_cycle_programs.program_id",
            ],
            name="fk_applications_tenant_cycle_program",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('draft', 'submitted', 'under_review', 'approved', 'rejected', 'withdrawn')",
            name="ck_applications_status_valid",
        ),
        Index("ix_applications_tenant_cycle_status", "tenant_id", "cycle_id", "status"),
        Index("ix_applications_tenant_program", "tenant_id", "program_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    cycle_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    applicant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    program_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    application_number: Mapped[str] = mapped_column(String(64), nullable=False)
    submitted_data: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    decision_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    decision_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    withdrawn_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    withdrawal_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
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


class ApplicationStatusHistory(Base):
    """
    Append-only status transition history for each Application (`application_status_history`).

    Runtime role `campusos_app` is granted SELECT and INSERT only.
    """

    __tablename__ = "application_status_history"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "application_id"],
            ["applications.tenant_id", "applications.id"],
            name="fk_app_status_history_tenant_application",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "from_status IS NULL OR from_status IN "
            "('draft', 'submitted', 'under_review', 'approved', 'rejected', 'withdrawn')",
            name="ck_app_status_history_from_status_valid",
        ),
        CheckConstraint(
            "to_status IN "
            "('draft', 'submitted', 'under_review', 'approved', 'rejected', 'withdrawn')",
            name="ck_app_status_history_to_status_valid",
        ),
        Index(
            "ix_app_status_history_tenant_app_created",
            "tenant_id",
            "application_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    application_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    changed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
