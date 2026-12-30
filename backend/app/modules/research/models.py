import uuid
from datetime import UTC, date, datetime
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


class ResearchCounter(Base, TimestampMixin):
    """Per-tenant, per-year sequence allocator (`research_counters`)."""

    __tablename__ = "research_counters"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "counter_type",
            "period_key",
            name="uq_research_counters_tenant_type_period",
        ),
        CheckConstraint(
            "counter_type IN ('project', 'proposal', 'award', 'output')",
            name="ck_res_counters_type",
        ),
        CheckConstraint("last_seq >= 0", name="ck_res_counters_nonneg"),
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


class ResearchProject(Base, TimestampMixin):
    """Tenant-scoped institutional research project (`research_projects`)."""

    __tablename__ = "research_projects"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_res_proj_tenant_id"),
        UniqueConstraint("tenant_id", "project_code", name="uq_res_proj_tenant_code"),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_res_proj_tenant_dept",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_res_proj_tenant_prog",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_term_id"],
            ["academic_terms.tenant_id", "academic_terms.id"],
            name="fk_res_proj_tenant_term",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "pi_membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_res_proj_tenant_pi_mem",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "pi_employee_id"],
            ["employees.tenant_id", "employees.id"],
            name="fk_res_proj_tenant_pi_emp",
            ondelete="RESTRICT",
        ),
        CheckConstraint("char_length(btrim(title)) >= 3", name="ck_res_proj_title_len"),
        CheckConstraint("char_length(btrim(abstract)) >= 10", name="ck_res_proj_abstract_len"),
        CheckConstraint("char_length(btrim(research_area)) >= 2", name="ck_res_proj_area_len"),
        CheckConstraint(
            "research_category IN ("
            "'basic_research', 'applied_research', 'experimental_development', "
            "'institutional_grant', 'consultancy', 'innovation'"
            ")",
            name="ck_res_proj_category",
        ),
        CheckConstraint(
            "status IN ("
            "'draft', 'submitted', 'under_review', 'approved', 'active', "
            "'suspended', 'completed', 'rejected', 'cancelled'"
            ")",
            name="ck_res_proj_status",
        ),
        CheckConstraint(
            "confidentiality_level IN ('public', 'internal', 'confidential', 'restricted')",
            name="ck_res_proj_confidentiality",
        ),
        CheckConstraint(
            "planned_end_date >= start_date",
            name="ck_res_proj_planned_dates",
        ),
        CheckConstraint(
            "actual_completion_date IS NULL OR actual_completion_date >= start_date",
            name="ck_res_proj_actual_date",
        ),
        CheckConstraint(
            "(status = 'completed' AND actual_completion_date IS NOT NULL) "
            "OR (status <> 'completed' AND actual_completion_date IS NULL)",
            name="ck_res_proj_completion_lifecycle",
        ),
        Index("ix_res_proj_tenant_dept_status", "tenant_id", "department_id", "status"),
        Index("ix_res_proj_tenant_pi_status", "tenant_id", "pi_user_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False
    )
    project_code: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    abstract: Mapped[str] = mapped_column(Text, nullable=False)
    detailed_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    internal_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    research_area: Mapped[str] = mapped_column(String(120), nullable=False)
    research_category: Mapped[str] = mapped_column(
        String(40), nullable=False, default="applied_research"
    )
    department_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    academic_program_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    academic_term_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    pi_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    pi_membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    pi_employee_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    pi_faculty_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    planned_end_date: Mapped[date] = mapped_column(Date, nullable=False)
    actual_completion_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft")
    confidentiality_level: Mapped[str] = mapped_column(
        String(24), nullable=False, default="internal"
    )
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ResearchTeamMember(Base, TimestampMixin):
    """Project team membership linking faculty, employees, students, or externals."""

    __tablename__ = "research_team_members"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_res_team_tenant_id"),
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["research_projects.tenant_id", "research_projects.id"],
            name="fk_res_team_tenant_proj",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_res_team_tenant_mem",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "employee_id"],
            ["employees.tenant_id", "employees.id"],
            name="fk_res_team_tenant_emp",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_res_team_tenant_stu",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "participant_type IN ('faculty', 'employee', 'student', 'external_collaborator')",
            name="ck_res_team_participant_type",
        ),
        CheckConstraint(
            "role_in_project IN ("
            "'principal_investigator', 'co_investigator', 'researcher', "
            "'student_researcher', 'external_collaborator', 'advisor'"
            ")",
            name="ck_res_team_role",
        ),
        CheckConstraint("end_date IS NULL OR end_date >= start_date", name="ck_res_team_dates"),
        CheckConstraint(
            "(participant_type = 'external_collaborator' "
            "AND user_id IS NULL AND membership_id IS NULL AND employee_id IS NULL "
            "AND faculty_profile_id IS NULL AND student_id IS NULL "
            "AND external_name IS NOT NULL AND char_length(btrim(external_name)) >= 2 "
            "AND external_affiliation IS NOT NULL "
            "AND char_length(btrim(external_affiliation)) >= 2) "
            "OR (participant_type <> 'external_collaborator' "
            "AND user_id IS NOT NULL AND membership_id IS NOT NULL "
            "AND external_name IS NULL AND external_email IS NULL "
            "AND normalized_external_email IS NULL AND external_affiliation IS NULL)",
            name="ck_res_team_identity_partition",
        ),
        CheckConstraint(
            "participant_type <> 'student' OR "
            "(student_id IS NOT NULL AND role_in_project IN ('student_researcher', 'researcher'))",
            name="ck_res_team_student_role",
        ),
        CheckConstraint(
            "participant_type <> 'employee' OR employee_id IS NOT NULL",
            name="ck_res_team_employee_id",
        ),
        CheckConstraint(
            "role_in_project <> 'principal_investigator' OR "
            "participant_type IN ('faculty', 'employee')",
            name="ck_res_team_pi_type",
        ),
        Index(
            "uq_res_team_active_pi",
            "tenant_id",
            "project_id",
            unique=True,
            postgresql_where=text(
                "is_active = true AND role_in_project = 'principal_investigator'"
            ),
        ),
        Index(
            "uq_res_team_active_user",
            "tenant_id",
            "project_id",
            "user_id",
            unique=True,
            postgresql_where=text("is_active = true AND user_id IS NOT NULL"),
        ),
        Index(
            "uq_res_team_active_ext_email",
            "tenant_id",
            "project_id",
            "normalized_external_email",
            unique=True,
            postgresql_where=text("is_active = true AND normalized_external_email IS NOT NULL"),
        ),
        Index("ix_res_team_tenant_proj_active", "tenant_id", "project_id", "is_active"),
        Index("ix_res_team_tenant_user_active", "tenant_id", "user_id", "is_active"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    participant_type: Mapped[str] = mapped_column(String(32), nullable=False)
    role_in_project: Mapped[str] = mapped_column(String(32), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    employee_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    faculty_profile_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    student_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    external_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    external_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    normalized_external_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    external_affiliation: Mapped[str | None] = mapped_column(String(240), nullable=True)
    external_orcid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ResearchProposal(Base, TimestampMixin):
    """Research proposal submission and institutional review (`research_proposals`)."""

    __tablename__ = "research_proposals"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_res_prop_tenant_id"),
        UniqueConstraint("tenant_id", "proposal_code", name="uq_res_prop_tenant_code"),
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["research_projects.tenant_id", "research_projects.id"],
            name="fk_res_prop_tenant_proj",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_res_prop_tenant_dept",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "submitted_by_membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_res_prop_tenant_sub_mem",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "assigned_reviewer_membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_res_prop_tenant_rev_mem",
            ondelete="RESTRICT",
        ),
        CheckConstraint("char_length(btrim(title)) >= 3", name="ck_res_prop_title_len"),
        CheckConstraint("char_length(btrim(abstract)) >= 10", name="ck_res_prop_abstract_len"),
        CheckConstraint("char_length(btrim(research_area)) >= 2", name="ck_res_prop_area_len"),
        CheckConstraint("estimated_budget >= 0", name="ck_res_prop_est_budget_nonneg"),
        CheckConstraint("requested_funding_amount >= 0", name="ck_res_prop_req_amt_nonneg"),
        CheckConstraint(
            "requested_funding_amount <= estimated_budget",
            name="ck_res_prop_req_lte_est",
        ),
        CheckConstraint(
            "char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$'",
            name="ck_res_prop_currency_iso3",
        ),
        CheckConstraint("version_number >= 1", name="ck_res_prop_version_pos"),
        CheckConstraint(
            "status IN ('draft', 'submitted', 'under_review', 'approved', 'rejected')",
            name="ck_res_prop_status",
        ),
        CheckConstraint(
            "review_decision IS NULL OR review_decision IN ('approved', 'rejected')",
            name="ck_res_prop_decision_valid",
        ),
        CheckConstraint(
            "(status IN ('approved', 'rejected') AND review_decision = status "
            "AND decision_reason IS NOT NULL AND char_length(btrim(decision_reason)) >= 3 "
            "AND decided_by_user_id IS NOT NULL AND decided_at IS NOT NULL) "
            "OR (status NOT IN ('approved', 'rejected') "
            "AND review_decision IS NULL AND decided_at IS NULL)",
            name="ck_res_prop_decision_lifecycle",
        ),
        CheckConstraint(
            "status = 'draft' OR (submitted_at IS NOT NULL AND submission_date IS NOT NULL)",
            name="ck_res_prop_submitted_dates",
        ),
        CheckConstraint(
            "assigned_reviewer_user_id IS NULL "
            "OR assigned_reviewer_user_id <> submitted_by_user_id",
            name="ck_res_prop_no_self_reviewer",
        ),
        CheckConstraint(
            "decided_by_user_id IS NULL OR decided_by_user_id <> submitted_by_user_id",
            name="ck_res_prop_no_self_decision",
        ),
        Index("ix_res_prop_tenant_dept_status", "tenant_id", "department_id", "status"),
        Index("ix_res_prop_tenant_sub_status", "tenant_id", "submitted_by_user_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False
    )
    proposal_code: Mapped[str] = mapped_column(String(32), nullable=False)
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    department_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    submitted_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    submitted_by_membership_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    abstract: Mapped[str] = mapped_column(Text, nullable=False)
    research_area: Mapped[str] = mapped_column(String(120), nullable=False)
    estimated_budget: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    requested_funding_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    version_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    submission_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft")
    assigned_reviewer_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    assigned_reviewer_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    review_decision: Mapped[str | None] = mapped_column(String(24), nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    applicant_feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    internal_reviewer_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ResearchProposalVersion(Base):
    """Append-only immutable snapshot of each submitted proposal version."""

    __tablename__ = "research_proposal_versions"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "proposal_id",
            "version_number",
            name="uq_res_prop_ver_tenant_prop_ver",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "proposal_id"],
            ["research_proposals.tenant_id", "research_proposals.id"],
            name="fk_res_prop_ver_tenant_prop",
            ondelete="RESTRICT",
        ),
        CheckConstraint("version_number >= 1", name="ck_res_prop_ver_pos"),
        CheckConstraint("estimated_budget >= 0", name="ck_res_prop_ver_est_nonneg"),
        CheckConstraint("requested_funding_amount >= 0", name="ck_res_prop_ver_req_nonneg"),
        CheckConstraint(
            "char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$'",
            name="ck_res_prop_ver_currency_iso3",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False
    )
    proposal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    abstract: Mapped[str] = mapped_column(Text, nullable=False)
    research_area: Mapped[str] = mapped_column(String(120), nullable=False)
    estimated_budget: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    requested_funding_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    submitted_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_txid: Mapped[int | None] = mapped_column(
        _PgXid8(), nullable=True, server_default=text("pg_current_xact_id()")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class ResearchProposalReview(Base):
    """Append-only review, feedback, and decision history (`research_proposal_reviews`)."""

    __tablename__ = "research_proposal_reviews"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "proposal_id"],
            ["research_proposals.tenant_id", "research_proposals.id"],
            name="fk_res_prop_rev_tenant_prop",
            ondelete="RESTRICT",
        ),
        CheckConstraint("version_number >= 1", name="ck_res_prop_rev_ver_pos"),
        CheckConstraint(
            "event_type IN ("
            "'submitted', 'reviewer_assigned', 'review_started', "
            "'review_noted', 'approved', 'rejected', 'revised'"
            ")",
            name="ck_res_prop_rev_event_type",
        ),
        Index(
            "ix_res_prop_rev_tenant_prop_created",
            "tenant_id",
            "proposal_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False
    )
    proposal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    to_status: Mapped[str] = mapped_column(String(24), nullable=False)
    decision: Mapped[str | None] = mapped_column(String(24), nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    applicant_feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    internal_reviewer_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewer_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_txid: Mapped[int | None] = mapped_column(
        _PgXid8(), nullable=True, server_default=text("pg_current_xact_id()")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class ResearchFundingAward(Base, TimestampMixin):
    """Research funding sources and grant awards (`research_funding_awards`)."""

    __tablename__ = "research_funding_awards"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_res_fund_tenant_id"),
        UniqueConstraint("tenant_id", "award_code", name="uq_res_fund_tenant_code"),
        UniqueConstraint("tenant_id", "id", "currency", name="uq_res_fund_tenant_id_currency"),
        UniqueConstraint("tenant_id", "normalized_award_ref", name="uq_res_fund_tenant_norm_ref"),
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["research_projects.tenant_id", "research_projects.id"],
            name="fk_res_fund_tenant_proj",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "proposal_id"],
            ["research_proposals.tenant_id", "research_proposals.id"],
            name="fk_res_fund_tenant_prop",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_res_fund_tenant_dept",
            ondelete="RESTRICT",
        ),
        CheckConstraint("char_length(btrim(funding_source)) >= 2", name="ck_res_fund_source_len"),
        CheckConstraint(
            "funding_type IN ("
            "'internal_seed', 'government_grant', 'industry_sponsored', "
            "'international_grant', 'philanthropic', 'consultancy', 'other'"
            ")",
            name="ck_res_fund_type",
        ),
        CheckConstraint("char_length(btrim(sponsor_name)) >= 2", name="ck_res_fund_sponsor_len"),
        CheckConstraint(
            "char_length(btrim(award_reference_number)) >= 2", name="ck_res_fund_ref_len"
        ),
        CheckConstraint("awarded_amount > 0", name="ck_res_fund_amount_pos"),
        CheckConstraint(
            "char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$'",
            name="ck_res_fund_currency_iso3",
        ),
        CheckConstraint("end_date >= start_date", name="ck_res_fund_dates"),
        CheckConstraint(
            "status IN ('draft', 'active', 'on_hold', 'completed', 'cancelled')",
            name="ck_res_fund_status",
        ),
        Index("ix_res_fund_tenant_proj_status", "tenant_id", "project_id", "status"),
        Index("ix_res_fund_tenant_dept_status", "tenant_id", "department_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False
    )
    award_code: Mapped[str] = mapped_column(String(32), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    proposal_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    department_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    funding_source: Mapped[str] = mapped_column(String(160), nullable=False)
    funding_type: Mapped[str] = mapped_column(String(32), nullable=False)
    sponsor_name: Mapped[str] = mapped_column(String(200), nullable=False)
    award_reference_number: Mapped[str] = mapped_column(String(80), nullable=False)
    normalized_award_ref: Mapped[str] = mapped_column(String(80), nullable=False)
    awarded_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="draft")
    finance_cost_center_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ResearchFundingAllocation(Base, TimestampMixin):
    """Project-level budget head allocations & utilization (`research_funding_allocations`)."""

    __tablename__ = "research_funding_allocations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_res_alloc_tenant_id"),
        ForeignKeyConstraint(
            ["tenant_id", "award_id", "currency"],
            [
                "research_funding_awards.tenant_id",
                "research_funding_awards.id",
                "research_funding_awards.currency",
            ],
            name="fk_res_alloc_tenant_award_currency",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "budget_head IN ("
            "'equipment', 'consumables', 'travel', 'fellowship_stipend', "
            "'manpower', 'publication_fee', 'overhead', 'other'"
            ")",
            name="ck_res_alloc_head",
        ),
        CheckConstraint("allocated_amount >= 0", name="ck_res_alloc_amt_nonneg"),
        CheckConstraint("utilized_amount >= 0", name="ck_res_alloc_util_nonneg"),
        CheckConstraint("utilized_amount <= allocated_amount", name="ck_res_alloc_util_lte_alloc"),
        CheckConstraint(
            "char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$'",
            name="ck_res_alloc_currency_iso3",
        ),
        CheckConstraint("status IN ('active', 'exhausted', 'closed')", name="ck_res_alloc_status"),
        Index("ix_res_alloc_tenant_award", "tenant_id", "award_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False
    )
    award_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    budget_head: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str | None] = mapped_column(String(240), nullable=True)
    fiscal_year: Mapped[str | None] = mapped_column(String(16), nullable=True)
    allocated_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    utilized_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00")
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="active")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ResearchMilestone(Base, TimestampMixin):
    """Research project milestones and deliverables (`research_milestones`)."""

    __tablename__ = "research_milestones"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_res_mile_tenant_id"),
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["research_projects.tenant_id", "research_projects.id"],
            name="fk_res_mile_tenant_proj",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "responsible_member_id"],
            ["research_team_members.tenant_id", "research_team_members.id"],
            name="fk_res_mile_tenant_member",
            ondelete="RESTRICT",
        ),
        CheckConstraint("char_length(btrim(title)) >= 3", name="ck_res_mile_title_len"),
        CheckConstraint(
            "status IN ('pending', 'in_progress', 'submitted', 'completed', 'cancelled')",
            name="ck_res_mile_status",
        ),
        CheckConstraint(
            "submission_state IN ('not_submitted', 'submitted', 'approved', 'revision_requested')",
            name="ck_res_mile_sub_state",
        ),
        CheckConstraint(
            "(status = 'completed' AND submission_state = 'approved' "
            "AND actual_completion_date IS NOT NULL) "
            "OR (status <> 'completed' AND actual_completion_date IS NULL)",
            name="ck_res_mile_completion_lifecycle",
        ),
        CheckConstraint(
            "submission_state NOT IN ('submitted', 'approved') "
            "OR (deliverable_description IS NOT NULL "
            "AND char_length(btrim(deliverable_description)) >= 5)",
            name="ck_res_mile_deliverable_required",
        ),
        Index("ix_res_mile_tenant_proj_due", "tenant_id", "project_id", "planned_due_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    responsible_member_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    planned_due_date: Mapped[date] = mapped_column(Date, nullable=False)
    actual_completion_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    submission_state: Mapped[str] = mapped_column(
        String(24), nullable=False, default="not_submitted"
    )
    deliverable_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_reference_code: Mapped[str | None] = mapped_column(String(120), nullable=True)
    evidence_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ResearchPublication(Base, TimestampMixin):
    """Research outputs and publications (`research_publications`)."""

    __tablename__ = "research_publications"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_res_pub_tenant_id"),
        UniqueConstraint("tenant_id", "output_code", name="uq_res_pub_tenant_code"),
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["research_projects.tenant_id", "research_projects.id"],
            name="fk_res_pub_tenant_proj",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_res_pub_tenant_dept",
            ondelete="RESTRICT",
        ),
        CheckConstraint("char_length(btrim(title)) >= 3", name="ck_res_pub_title_len"),
        CheckConstraint(
            "output_type IN ("
            "'journal_article', 'conference_paper', 'book', 'book_chapter', "
            "'patent_reference', 'dataset', 'other'"
            ")",
            name="ck_res_pub_type",
        ),
        CheckConstraint(
            "publication_year IS NULL OR (publication_year >= 1900 AND publication_year <= 2100)",
            name="ck_res_pub_year",
        ),
        CheckConstraint(
            "verification_status IN ("
            "'unverified', 'pending_verification', 'verified', 'needs_revision', 'rejected'"
            ")",
            name="ck_res_pub_ver_status",
        ),
        CheckConstraint(
            "(verification_status = 'verified' AND verified_at IS NOT NULL "
            "AND verified_by_user_id IS NOT NULL) OR (verification_status <> 'verified')",
            name="ck_res_pub_ver_provenance",
        ),
        Index(
            "uq_res_pub_tenant_doi",
            "tenant_id",
            "normalized_doi",
            unique=True,
            postgresql_where=text("normalized_doi IS NOT NULL"),
        ),
        Index(
            "uq_res_pub_tenant_ext_id",
            "tenant_id",
            "output_type",
            "normalized_external_id",
            unique=True,
            postgresql_where=text("normalized_external_id IS NOT NULL"),
        ),
        Index("ix_res_pub_tenant_dept_ver", "tenant_id", "department_id", "verification_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False
    )
    output_code: Mapped[str] = mapped_column(String(32), nullable=False)
    project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    department_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    output_type: Mapped[str] = mapped_column(String(32), nullable=False)
    publication_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    publication_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    doi: Mapped[str | None] = mapped_column(String(160), nullable=True)
    normalized_doi: Mapped[str | None] = mapped_column(String(160), nullable=True)
    external_identifier: Mapped[str | None] = mapped_column(String(160), nullable=True)
    normalized_external_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    venue_name: Mapped[str | None] = mapped_column(String(240), nullable=True)
    publisher: Mapped[str | None] = mapped_column(String(200), nullable=True)
    volume_issue_pages: Mapped[str | None] = mapped_column(String(120), nullable=True)
    public_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_public_metadata: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    internal_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    verification_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unverified"
    )
    verification_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ResearchPublicationAuthor(Base, TimestampMixin):
    """Publication authorship records linked to research team members / users."""

    __tablename__ = "research_publication_authors"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "publication_id"],
            ["research_publications.tenant_id", "research_publications.id"],
            name="fk_res_pub_auth_tenant_pub",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "team_member_id"],
            ["research_team_members.tenant_id", "research_team_members.id"],
            name="fk_res_pub_auth_tenant_member",
            ondelete="RESTRICT",
        ),
        CheckConstraint("char_length(btrim(author_name)) >= 2", name="ck_res_pub_auth_name_len"),
        CheckConstraint("author_order >= 1", name="ck_res_pub_auth_order_pos"),
        Index(
            "uq_res_pub_auth_active_order",
            "tenant_id",
            "publication_id",
            "author_order",
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
        Index(
            "uq_res_pub_auth_active_member",
            "tenant_id",
            "publication_id",
            "team_member_id",
            unique=True,
            postgresql_where=text("is_active = true AND team_member_id IS NOT NULL"),
        ),
        Index(
            "uq_res_pub_auth_active_user",
            "tenant_id",
            "publication_id",
            "user_id",
            unique=True,
            postgresql_where=text("is_active = true AND user_id IS NOT NULL"),
        ),
        Index("ix_res_pub_auth_tenant_pub", "tenant_id", "publication_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False
    )
    publication_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    team_member_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    author_name: Mapped[str] = mapped_column(String(200), nullable=False)
    author_order: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_corresponding: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    affiliation: Mapped[str | None] = mapped_column(String(240), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class ResearchProjectStatusHistory(Base):
    """Append-only research project status history (`research_project_status_history`)."""

    __tablename__ = "research_project_status_history"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["research_projects.tenant_id", "research_projects.id"],
            name="fk_res_proj_hist_tenant_proj",
            ondelete="RESTRICT",
        ),
        Index(
            "ix_res_proj_hist_tenant_proj_created",
            "tenant_id",
            "project_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    to_status: Mapped[str] = mapped_column(String(24), nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_txid: Mapped[int | None] = mapped_column(
        _PgXid8(), nullable=True, server_default=text("pg_current_xact_id()")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class ResearchAuditEvent(Base):
    """Append-only research governance audit log (`research_audit_events`)."""

    __tablename__ = "research_audit_events"
    __table_args__ = (
        CheckConstraint(
            "entity_type IN ("
            "'project', 'team_member', 'proposal', 'funding_award', "
            "'funding_allocation', 'milestone', 'publication'"
            ")",
            name="ck_res_audit_entity_type",
        ),
        Index(
            "ix_res_audit_tenant_entity_created",
            "tenant_id",
            "entity_type",
            "entity_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), nullable=False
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
    created_txid: Mapped[int | None] = mapped_column(
        _PgXid8(), nullable=True, server_default=text("pg_current_xact_id()")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
