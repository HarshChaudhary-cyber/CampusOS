import uuid
from datetime import date, datetime
from decimal import Decimal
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
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin


class PlacementCounter(Base, TimestampMixin):
    """Per-tenant, per-period placement sequence allocator (`placement_counters`)."""

    __tablename__ = "placement_counters"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "counter_type",
            "period_key",
            name="uq_placement_counters_tenant_type_period",
        ),
        CheckConstraint(
            "counter_type IN ("
            "'employer', 'opportunity', 'drive', 'application', 'offer', 'outcome'"
            ")",
            name="ck_plc_counters_type",
        ),
        CheckConstraint("last_seq >= 0", name="ck_plc_counters_nonneg"),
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


class PlacementEmployer(Base, TimestampMixin):
    """Tenant-scoped employer partner organization (`placement_employers`)."""

    __tablename__ = "placement_employers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_plc_employers_tenant_id_id"),
        UniqueConstraint("tenant_id", "employer_code", name="uq_plc_employers_tenant_code"),
        CheckConstraint("char_length(btrim(name)) >= 2", name="ck_plc_employers_name_len"),
        CheckConstraint(
            "char_length(btrim(normalized_name)) >= 2", name="ck_plc_employers_norm_len"
        ),
        CheckConstraint(
            "relationship_status IN ("
            "'prospective', 'active_partner', 'preferred', 'on_hold', 'inactive'"
            ")",
            name="ck_plc_employers_rel_status",
        ),
        CheckConstraint("status IN ('active', 'inactive')", name="ck_plc_employers_status"),
        Index(
            "uq_plc_employers_active_norm_name",
            "tenant_id",
            "normalized_name",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index("ix_plc_employers_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    employer_code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(200), nullable=False)
    industry: Mapped[str] = mapped_column(String(120), nullable=False)
    website: Mapped[str | None] = mapped_column(String(320), nullable=True)
    business_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    business_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    state_region: Mapped[str | None] = mapped_column(String(120), nullable=True)
    country_code: Mapped[str | None] = mapped_column(String(8), nullable=True)
    address: Mapped[str | None] = mapped_column(String(320), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    relationship_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="active_partner"
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class PlacementEmployerContact(Base, TimestampMixin):
    """Employer recruiter/point-of-contact (`placement_employer_contacts`)."""

    __tablename__ = "placement_employer_contacts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_plc_contacts_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "employer_id"],
            ["placement_employers.tenant_id", "placement_employers.id"],
            name="fk_plc_contacts_tenant_employer",
            ondelete="RESTRICT",
        ),
        CheckConstraint("char_length(btrim(full_name)) >= 2", name="ck_plc_contacts_full_name"),
        CheckConstraint("status IN ('active', 'inactive')", name="ck_plc_contacts_status"),
        Index(
            "uq_plc_contacts_active_email",
            "tenant_id",
            "employer_id",
            "normalized_email",
            unique=True,
            postgresql_where=text("status = 'active' AND normalized_email IS NOT NULL"),
        ),
        Index("ix_plc_contacts_tenant_employer", "tenant_id", "employer_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    employer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    full_name: Mapped[str] = mapped_column(String(160), nullable=False)
    designation: Mapped[str | None] = mapped_column(String(120), nullable=True)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    normalized_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class PlacementOpportunity(Base, TimestampMixin):
    """Job, internship, or trainee posting (`placement_opportunities`)."""

    __tablename__ = "placement_opportunities"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_plc_opps_tenant_id_id"),
        UniqueConstraint("tenant_id", "opportunity_code", name="uq_plc_opps_tenant_code"),
        ForeignKeyConstraint(
            ["tenant_id", "employer_id"],
            ["placement_employers.tenant_id", "placement_employers.id"],
            name="fk_plc_opps_tenant_employer",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_plc_opps_tenant_year",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_plc_opps_tenant_dept",
            ondelete="RESTRICT",
        ),
        Index("ix_plc_opps_tenant_status", "tenant_id", "status"),
        Index("ix_plc_opps_tenant_employer", "tenant_id", "employer_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    opportunity_code: Mapped[str] = mapped_column(String(32), nullable=False)
    employer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    academic_year_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    department_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    opportunity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    work_mode: Mapped[str] = mapped_column(String(24), nullable=False, default="onsite")
    location: Mapped[str | None] = mapped_column(String(160), nullable=True)
    required_skills_json: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    eligible_department_ids_json: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    eligible_program_ids_json: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    eligible_cohorts_json: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    min_cgpa: Mapped[Decimal | None] = mapped_column(Numeric(4, 2), nullable=True)
    min_percentage_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    max_active_backlogs: Mapped[int | None] = mapped_column(Integer, nullable=True)
    compensation_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    compensation_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    compensation_interval: Mapped[str] = mapped_column(String(24), nullable=False, default="annual")
    vacancy_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    applications_open_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    applications_close_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    criteria_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class PlacementDrive(Base, TimestampMixin):
    """Institutional placement drive coordinating one or more opportunities (`placement_drives`)."""

    __tablename__ = "placement_drives"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_plc_drives_tenant_id_id"),
        UniqueConstraint("tenant_id", "drive_code", name="uq_plc_drives_tenant_code"),
        ForeignKeyConstraint(
            ["tenant_id", "employer_id"],
            ["placement_employers.tenant_id", "placement_employers.id"],
            name="fk_plc_drives_tenant_employer",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_plc_drives_tenant_year",
            ondelete="RESTRICT",
        ),
        Index("ix_plc_drives_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    drive_code: Mapped[str] = mapped_column(String(32), nullable=False)
    employer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    academic_year_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    application_open_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    application_close_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    drive_start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    drive_end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    participating_department_ids_json: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    participating_program_ids_json: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    eligible_cohorts_json: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    min_cgpa_override: Mapped[Decimal | None] = mapped_column(Numeric(4, 2), nullable=True)
    min_percentage_override: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    max_backlogs_override: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    criteria_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class PlacementDriveOpportunity(Base):
    """Association linking placement drives and opportunities (`placement_drive_opportunities`)."""

    __tablename__ = "placement_drive_opportunities"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "drive_id",
            "opportunity_id",
            name="uq_plc_drv_opps_tenant_drive_opp",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "drive_id"],
            ["placement_drives.tenant_id", "placement_drives.id"],
            name="fk_plc_drv_opps_tenant_drive",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "opportunity_id"],
            ["placement_opportunities.tenant_id", "placement_opportunities.id"],
            name="fk_plc_drv_opps_tenant_opp",
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    drive_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    opportunity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PlacementApplication(Base, TimestampMixin):
    """Student placement application with immutable eligibility snapshot."""

    __tablename__ = "placement_applications"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_plc_apps_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "id",
            "opportunity_id",
            "student_id",
            name="uq_plc_apps_tenant_ctx",
        ),
        UniqueConstraint("tenant_id", "application_number", name="uq_plc_apps_tenant_number"),
        ForeignKeyConstraint(
            ["tenant_id", "opportunity_id"],
            ["placement_opportunities.tenant_id", "placement_opportunities.id"],
            name="fk_plc_apps_tenant_opp",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "drive_id"],
            ["placement_drives.tenant_id", "placement_drives.id"],
            name="fk_plc_apps_tenant_drive",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_plc_apps_tenant_student",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_plc_apps_tenant_dept",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_plc_apps_tenant_program",
            ondelete="RESTRICT",
        ),
        Index(
            "uq_plc_apps_no_drive_active",
            "tenant_id",
            "opportunity_id",
            "student_id",
            unique=True,
            postgresql_where=text("drive_id IS NULL AND status <> 'withdrawn'"),
        ),
        Index(
            "uq_plc_apps_with_drive_active",
            "tenant_id",
            "drive_id",
            "opportunity_id",
            "student_id",
            unique=True,
            postgresql_where=text("drive_id IS NOT NULL AND status <> 'withdrawn'"),
        ),
        Index("ix_plc_apps_tenant_opp_status", "tenant_id", "opportunity_id", "status"),
        Index("ix_plc_apps_tenant_student", "tenant_id", "student_id", "status"),
        Index("ix_plc_apps_tenant_dept", "tenant_id", "department_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    application_number: Mapped[str] = mapped_column(String(32), nullable=False)
    opportunity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    drive_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    department_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    program_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    eligibility_status: Mapped[str] = mapped_column(String(24), nullable=False)
    eligibility_reasons_json: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    evaluated_criteria_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    evaluated_criteria_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    eligibility_verified_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    eligibility_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    eligibility_verification_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    student_statement: Mapped[str | None] = mapped_column(Text, nullable=True)
    staff_review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    shortlisted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    selected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class PlacementApplicationStatusHistory(Base):
    """Append-only application lifecycle log (`placement_application_status_history`)."""

    __tablename__ = "placement_application_status_history"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "application_id"],
            ["placement_applications.tenant_id", "placement_applications.id"],
            name="fk_plc_app_hist_tenant_app",
            ondelete="RESTRICT",
        ),
        Index(
            "ix_plc_app_hist_tenant_app_created",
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
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PlacementInterviewStage(Base, TimestampMixin):
    """Configured interview stage for a placement opportunity (`placement_interview_stages`)."""

    __tablename__ = "placement_interview_stages"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_plc_stages_tenant_id_id"),
        UniqueConstraint("tenant_id", "id", "opportunity_id", name="uq_plc_stages_tenant_id_opp"),
        UniqueConstraint(
            "tenant_id", "opportunity_id", "stage_order", name="uq_plc_stages_opp_order"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "opportunity_id"],
            ["placement_opportunities.tenant_id", "placement_opportunities.id"],
            name="fk_plc_stages_tenant_opp",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "drive_id"],
            ["placement_drives.tenant_id", "placement_drives.id"],
            name="fk_plc_stages_tenant_drive",
            ondelete="RESTRICT",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    opportunity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    drive_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    stage_order: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    stage_type: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_mandatory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class PlacementInterview(Base, TimestampMixin):
    """Scheduled interview session and evaluation (`placement_interviews`)."""

    __tablename__ = "placement_interviews"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "application_id", "opportunity_id", "student_id"],
            [
                "placement_applications.tenant_id",
                "placement_applications.id",
                "placement_applications.opportunity_id",
                "placement_applications.student_id",
            ],
            name="fk_plc_int_tenant_app_ctx",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "stage_id", "opportunity_id"],
            [
                "placement_interview_stages.tenant_id",
                "placement_interview_stages.id",
                "placement_interview_stages.opportunity_id",
            ],
            name="fk_plc_int_tenant_stage_opp",
            ondelete="RESTRICT",
        ),
        Index("ix_plc_int_tenant_app", "tenant_id", "application_id"),
        Index("ix_plc_int_tenant_student", "tenant_id", "student_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    application_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    opportunity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    stage_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    interviewer_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    interviewer_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    scheduled_start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    scheduled_end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    mode: Mapped[str] = mapped_column(String(24), nullable=False, default="in_person")
    location_or_instructions: Mapped[str | None] = mapped_column(String(320), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="scheduled")
    outcome: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    staff_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    student_instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    outcome_recorded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    outcome_recorded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class PlacementOffer(Base, TimestampMixin):
    """Employer offer record with concurrency-safe vacancy checks (`placement_offers`)."""

    __tablename__ = "placement_offers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_plc_offers_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "id",
            "application_id",
            "opportunity_id",
            "employer_id",
            "student_id",
            name="uq_plc_offers_tenant_ctx",
        ),
        UniqueConstraint("tenant_id", "offer_number", name="uq_plc_offers_tenant_number"),
        ForeignKeyConstraint(
            ["tenant_id", "application_id", "opportunity_id", "student_id"],
            [
                "placement_applications.tenant_id",
                "placement_applications.id",
                "placement_applications.opportunity_id",
                "placement_applications.student_id",
            ],
            name="fk_plc_offers_tenant_app_ctx",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "employer_id"],
            ["placement_employers.tenant_id", "placement_employers.id"],
            name="fk_plc_offers_tenant_employer",
            ondelete="RESTRICT",
        ),
        Index(
            "uq_plc_offers_one_active_per_app",
            "tenant_id",
            "application_id",
            unique=True,
            postgresql_where=text(
                "status IN ('pending_student_response', 'accepted', 'verified_placed')"
            ),
        ),
        Index("ix_plc_offers_tenant_opp_status", "tenant_id", "opportunity_id", "status"),
        Index("ix_plc_offers_tenant_student", "tenant_id", "student_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    offer_number: Mapped[str] = mapped_column(String(32), nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    opportunity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    employer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    compensation_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    compensation_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    compensation_interval: Mapped[str] = mapped_column(String(24), nullable=False, default="annual")
    offer_date: Mapped[date] = mapped_column(Date, nullable=False)
    response_deadline: Mapped[date] = mapped_column(Date, nullable=False)
    offer_terms_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending_student_response"
    )
    student_response_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    student_response_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    staff_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class PlacementOutcome(Base, TimestampMixin):
    """Verified institutional placement or internship outcome (`placement_outcomes`)."""

    __tablename__ = "placement_outcomes"
    __table_args__ = (
        UniqueConstraint("tenant_id", "offer_id", name="uq_plc_outcomes_tenant_offer"),
        UniqueConstraint("tenant_id", "outcome_number", name="uq_plc_outcomes_tenant_number"),
        ForeignKeyConstraint(
            [
                "tenant_id",
                "offer_id",
                "application_id",
                "opportunity_id",
                "employer_id",
                "student_id",
            ],
            [
                "placement_offers.tenant_id",
                "placement_offers.id",
                "placement_offers.application_id",
                "placement_offers.opportunity_id",
                "placement_offers.employer_id",
                "placement_offers.student_id",
            ],
            name="fk_plc_outcomes_tenant_offer_ctx",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_plc_outcomes_tenant_dept",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_plc_outcomes_tenant_program",
            ondelete="RESTRICT",
        ),
        Index(
            "ix_plc_outcomes_tenant_ver",
            "tenant_id",
            "verification_status",
            "department_id",
        ),
        Index("ix_plc_outcomes_tenant_student", "tenant_id", "student_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    outcome_number: Mapped[str] = mapped_column(String(32), nullable=False)
    offer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    application_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    opportunity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    employer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    department_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    program_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    outcome_category: Mapped[str] = mapped_column(String(32), nullable=False)
    verification_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending_verification"
    )
    verified_compensation_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(14, 2), nullable=True
    )
    verified_compensation_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    joining_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    verification_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    correction_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_corrected_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    last_corrected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class PlacementAuditEvent(Base):
    """Append-only placement governance audit event (`placement_audit_events`)."""

    __tablename__ = "placement_audit_events"
    __table_args__ = (
        Index("ix_plc_audit_tenant_created", "tenant_id", "created_at"),
        Index("ix_plc_audit_tenant_entity", "tenant_id", "entity_type", "entity_id"),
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
