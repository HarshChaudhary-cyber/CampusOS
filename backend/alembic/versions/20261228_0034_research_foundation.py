"""Research & Institutional Development Management Foundation (`CAMPUSOS-021`).

Revision ID: 20261228_0034
Revises: 20261228_0033
Create Date: 2026-12-30 12:00:00.000000+00:00

Tables created (all tenant-scoped with composite FKs + ENABLE/FORCE RLS):
- `research_counters`
- `research_projects`
- `research_team_members`
- `research_proposals`
- `research_proposal_versions` (append-only)
- `research_proposal_reviews` (append-only)
- `research_funding_awards`
- `research_funding_allocations`
- `research_milestones`
- `research_publications`
- `research_publication_authors`
- `research_project_status_history` (append-only)
- `research_audit_events` (append-only)
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.modules.access.catalog import (
    RESEARCH_PERMISSION_CATALOG,
    RESEARCH_ROLE_PERMISSION_MATRIX,
    ROLE_BY_KEY,
)

revision: str = "20261228_0034"
down_revision: str | None = "20261228_0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ALL_RESEARCH_TABLES: tuple[str, ...] = (
    "research_counters",
    "research_projects",
    "research_team_members",
    "research_proposals",
    "research_proposal_versions",
    "research_proposal_reviews",
    "research_funding_awards",
    "research_funding_allocations",
    "research_milestones",
    "research_publications",
    "research_publication_authors",
    "research_project_status_history",
    "research_audit_events",
)

_MUTABLE_RESEARCH_TABLES: tuple[str, ...] = (
    "research_counters",
    "research_projects",
    "research_team_members",
    "research_proposals",
    "research_funding_awards",
    "research_funding_allocations",
    "research_milestones",
    "research_publications",
    "research_publication_authors",
)

_APPEND_ONLY_RESEARCH_TABLES: tuple[tuple[str, str, str], ...] = (
    ("research_project_status_history", "res_proj_hist", "RESEARCH_HISTORY_APPEND_ONLY"),
    ("research_proposal_versions", "res_prop_ver", "RESEARCH_VERSION_APPEND_ONLY"),
    ("research_proposal_reviews", "res_prop_rev", "RESEARCH_REVIEW_APPEND_ONLY"),
    ("research_audit_events", "res_audit", "RESEARCH_AUDIT_APPEND_ONLY"),
)


def upgrade() -> None:
    conn = op.get_bind()

    # 1. Seed Research permissions and deliberate role-permission mappings
    for perm in RESEARCH_PERMISSION_CATALOG:
        conn.execute(
            sa.text(
                "INSERT INTO permissions (id, code, scope_category, description) "
                "VALUES (:id, :code, :scope_category, :description) "
                "ON CONFLICT (code) DO NOTHING"
            ),
            {
                "id": perm.id,
                "code": perm.code,
                "scope_category": perm.scope_category,
                "description": perm.description,
            },
        )

    all_needed_codes = list(
        {
            *(p.code for p in RESEARCH_PERMISSION_CATALOG),
            *(code for codes in RESEARCH_ROLE_PERMISSION_MATRIX.values() for code in codes),
        }
    )
    perm_ids = {
        str(code): pid
        for code, pid in conn.execute(
            sa.text("SELECT code, id FROM permissions WHERE code = ANY(:codes)"),
            {"codes": all_needed_codes},
        ).all()
    }
    role_ids = {str(k): rid for k, rid in conn.execute(sa.text("SELECT key, id FROM roles")).all()}

    for role_key, codes in RESEARCH_ROLE_PERMISSION_MATRIX.items():
        rid = role_ids.get(role_key.value) or ROLE_BY_KEY[role_key].id
        for code in codes:
            pid = perm_ids[code]
            conn.execute(
                sa.text(
                    "INSERT INTO role_permissions (role_id, permission_id) "
                    "VALUES (:rid, :pid) ON CONFLICT DO NOTHING"
                ),
                {"rid": rid, "pid": pid},
            )

    # 2. research_counters
    op.create_table(
        "research_counters",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("counter_type", sa.String(length=24), nullable=False),
        sa.Column("period_key", sa.String(length=16), nullable=False),
        sa.Column("last_seq", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_research_counters"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_res_counters_tenant", ondelete="RESTRICT"
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "counter_type",
            "period_key",
            name="uq_research_counters_tenant_type_period",
        ),
        sa.CheckConstraint(
            "counter_type IN ('project', 'proposal', 'award', 'output')",
            name="ck_res_counters_type",
        ),
        sa.CheckConstraint("last_seq >= 0", name="ck_res_counters_nonneg"),
    )

    # 3. research_projects
    op.create_table(
        "research_projects",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_code", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("abstract", sa.Text(), nullable=False),
        sa.Column("detailed_description", sa.Text(), nullable=True),
        sa.Column("internal_notes", sa.Text(), nullable=True),
        sa.Column("research_area", sa.String(length=120), nullable=False),
        sa.Column(
            "research_category",
            sa.String(length=40),
            nullable=False,
            server_default="applied_research",
        ),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("academic_program_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("academic_term_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("pi_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("pi_membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("pi_employee_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("pi_faculty_profile_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("planned_end_date", sa.Date(), nullable=False),
        sa.Column("actual_completion_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="draft"),
        sa.Column(
            "confidentiality_level",
            sa.String(length=24),
            nullable=False,
            server_default="internal",
        ),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("suspended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_research_projects"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_res_proj_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_res_proj_tenant_dept",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_res_proj_tenant_prog",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_term_id"],
            ["academic_terms.tenant_id", "academic_terms.id"],
            name="fk_res_proj_tenant_term",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["pi_user_id"], ["users.id"], name="fk_res_proj_pi_user", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "pi_membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_res_proj_tenant_pi_mem",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "pi_employee_id"],
            ["employees.tenant_id", "employees.id"],
            name="fk_res_proj_tenant_pi_emp",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["approved_by_user_id"],
            ["users.id"],
            name="fk_res_proj_approved_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_res_proj_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_res_proj_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_res_proj_tenant_id"),
        sa.UniqueConstraint("tenant_id", "project_code", name="uq_res_proj_tenant_code"),
        sa.CheckConstraint("char_length(btrim(title)) >= 3", name="ck_res_proj_title_len"),
        sa.CheckConstraint("char_length(btrim(abstract)) >= 10", name="ck_res_proj_abstract_len"),
        sa.CheckConstraint("char_length(btrim(research_area)) >= 2", name="ck_res_proj_area_len"),
        sa.CheckConstraint(
            "research_category IN ("
            "'basic_research', 'applied_research', 'experimental_development', "
            "'institutional_grant', 'consultancy', 'innovation'"
            ")",
            name="ck_res_proj_category",
        ),
        sa.CheckConstraint(
            "status IN ("
            "'draft', 'submitted', 'under_review', 'approved', 'active', "
            "'suspended', 'completed', 'rejected', 'cancelled'"
            ")",
            name="ck_res_proj_status",
        ),
        sa.CheckConstraint(
            "confidentiality_level IN ('public', 'internal', 'confidential', 'restricted')",
            name="ck_res_proj_confidentiality",
        ),
        sa.CheckConstraint("planned_end_date >= start_date", name="ck_res_proj_planned_dates"),
        sa.CheckConstraint(
            "actual_completion_date IS NULL OR actual_completion_date >= start_date",
            name="ck_res_proj_actual_date",
        ),
        sa.CheckConstraint(
            "(status = 'completed' AND actual_completion_date IS NOT NULL) "
            "OR (status <> 'completed' AND actual_completion_date IS NULL)",
            name="ck_res_proj_completion_lifecycle",
        ),
    )
    op.create_index(
        "ix_res_proj_tenant_dept_status",
        "research_projects",
        ["tenant_id", "department_id", "status"],
    )
    op.create_index(
        "ix_res_proj_tenant_pi_status",
        "research_projects",
        ["tenant_id", "pi_user_id", "status"],
    )

    # 4. research_team_members
    op.create_table(
        "research_team_members",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("participant_type", sa.String(length=32), nullable=False),
        sa.Column("role_in_project", sa.String(length=32), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("employee_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("faculty_profile_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("external_name", sa.String(length=200), nullable=True),
        sa.Column("external_email", sa.String(length=320), nullable=True),
        sa.Column("normalized_external_email", sa.String(length=320), nullable=True),
        sa.Column("external_affiliation", sa.String(length=240), nullable=True),
        sa.Column("external_orcid", sa.String(length=64), nullable=True),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_research_team_members"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_res_team_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["research_projects.tenant_id", "research_projects.id"],
            name="fk_res_team_tenant_proj",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_res_team_user", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_res_team_tenant_mem",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "employee_id"],
            ["employees.tenant_id", "employees.id"],
            name="fk_res_team_tenant_emp",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_res_team_tenant_stu",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_res_team_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_res_team_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_res_team_tenant_id"),
        sa.CheckConstraint(
            "participant_type IN ('faculty', 'employee', 'student', 'external_collaborator')",
            name="ck_res_team_participant_type",
        ),
        sa.CheckConstraint(
            "role_in_project IN ("
            "'principal_investigator', 'co_investigator', 'researcher', "
            "'student_researcher', 'external_collaborator', 'advisor'"
            ")",
            name="ck_res_team_role",
        ),
        sa.CheckConstraint("end_date IS NULL OR end_date >= start_date", name="ck_res_team_dates"),
        sa.CheckConstraint(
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
        sa.CheckConstraint(
            "participant_type <> 'student' OR "
            "(student_id IS NOT NULL AND role_in_project IN ('student_researcher', 'researcher'))",
            name="ck_res_team_student_role",
        ),
        sa.CheckConstraint(
            "participant_type <> 'employee' OR employee_id IS NOT NULL",
            name="ck_res_team_employee_id",
        ),
        sa.CheckConstraint(
            "role_in_project <> 'principal_investigator' OR "
            "participant_type IN ('faculty', 'employee')",
            name="ck_res_team_pi_type",
        ),
    )
    op.create_index(
        "uq_res_team_active_pi",
        "research_team_members",
        ["tenant_id", "project_id"],
        unique=True,
        postgresql_where=sa.text("is_active = true AND role_in_project = 'principal_investigator'"),
    )
    op.create_index(
        "uq_res_team_active_user",
        "research_team_members",
        ["tenant_id", "project_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("is_active = true AND user_id IS NOT NULL"),
    )
    op.create_index(
        "uq_res_team_active_ext_email",
        "research_team_members",
        ["tenant_id", "project_id", "normalized_external_email"],
        unique=True,
        postgresql_where=sa.text("is_active = true AND normalized_external_email IS NOT NULL"),
    )
    op.create_index(
        "ix_res_team_tenant_proj_active",
        "research_team_members",
        ["tenant_id", "project_id", "is_active"],
    )
    op.create_index(
        "ix_res_team_tenant_user_active",
        "research_team_members",
        ["tenant_id", "user_id", "is_active"],
    )

    # 5. research_proposals
    op.create_table(
        "research_proposals",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("proposal_code", sa.String(length=32), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("submitted_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("submitted_by_membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("abstract", sa.Text(), nullable=False),
        sa.Column("research_area", sa.String(length=120), nullable=False),
        sa.Column("estimated_budget", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("requested_funding_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="INR"),
        sa.Column("version_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("submission_date", sa.Date(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="draft"),
        sa.Column("assigned_reviewer_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("assigned_reviewer_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("review_decision", sa.String(length=24), nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column("applicant_feedback", sa.Text(), nullable=True),
        sa.Column("internal_reviewer_notes", sa.Text(), nullable=True),
        sa.Column("decided_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_research_proposals"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_res_prop_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["research_projects.tenant_id", "research_projects.id"],
            name="fk_res_prop_tenant_proj",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_res_prop_tenant_dept",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["submitted_by_user_id"],
            ["users.id"],
            name="fk_res_prop_sub_user",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "submitted_by_membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_res_prop_tenant_sub_mem",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["assigned_reviewer_user_id"],
            ["users.id"],
            name="fk_res_prop_rev_user",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "assigned_reviewer_membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_res_prop_tenant_rev_mem",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["decided_by_user_id"],
            ["users.id"],
            name="fk_res_prop_decided_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_res_prop_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_res_prop_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_res_prop_tenant_id"),
        sa.UniqueConstraint("tenant_id", "proposal_code", name="uq_res_prop_tenant_code"),
        sa.CheckConstraint("char_length(btrim(title)) >= 3", name="ck_res_prop_title_len"),
        sa.CheckConstraint("char_length(btrim(abstract)) >= 10", name="ck_res_prop_abstract_len"),
        sa.CheckConstraint("char_length(btrim(research_area)) >= 2", name="ck_res_prop_area_len"),
        sa.CheckConstraint("estimated_budget >= 0", name="ck_res_prop_est_budget_nonneg"),
        sa.CheckConstraint("requested_funding_amount >= 0", name="ck_res_prop_req_amt_nonneg"),
        sa.CheckConstraint(
            "requested_funding_amount <= estimated_budget",
            name="ck_res_prop_req_lte_est",
        ),
        sa.CheckConstraint(
            "char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$'",
            name="ck_res_prop_currency_iso3",
        ),
        sa.CheckConstraint("version_number >= 1", name="ck_res_prop_version_pos"),
        sa.CheckConstraint(
            "status IN ('draft', 'submitted', 'under_review', 'approved', 'rejected')",
            name="ck_res_prop_status",
        ),
        sa.CheckConstraint(
            "review_decision IS NULL OR review_decision IN ('approved', 'rejected')",
            name="ck_res_prop_decision_valid",
        ),
        sa.CheckConstraint(
            "(status IN ('approved', 'rejected') AND review_decision = status "
            "AND decision_reason IS NOT NULL AND char_length(btrim(decision_reason)) >= 3 "
            "AND decided_by_user_id IS NOT NULL AND decided_at IS NOT NULL) "
            "OR (status NOT IN ('approved', 'rejected') "
            "AND review_decision IS NULL AND decided_at IS NULL)",
            name="ck_res_prop_decision_lifecycle",
        ),
        sa.CheckConstraint(
            "status = 'draft' OR (submitted_at IS NOT NULL AND submission_date IS NOT NULL)",
            name="ck_res_prop_submitted_dates",
        ),
        sa.CheckConstraint(
            "assigned_reviewer_user_id IS NULL "
            "OR assigned_reviewer_user_id <> submitted_by_user_id",
            name="ck_res_prop_no_self_reviewer",
        ),
        sa.CheckConstraint(
            "decided_by_user_id IS NULL OR decided_by_user_id <> submitted_by_user_id",
            name="ck_res_prop_no_self_decision",
        ),
    )
    op.create_index(
        "ix_res_prop_tenant_dept_status",
        "research_proposals",
        ["tenant_id", "department_id", "status"],
    )
    op.create_index(
        "ix_res_prop_tenant_sub_status",
        "research_proposals",
        ["tenant_id", "submitted_by_user_id", "status"],
    )

    # 6. research_proposal_versions (append-only, xid8 created_txid)
    conn.execute(
        sa.text(
            """
            CREATE TABLE research_proposal_versions (
              id UUID NOT NULL,
              tenant_id UUID NOT NULL,
              proposal_id UUID NOT NULL,
              version_number INTEGER NOT NULL,
              title VARCHAR(240) NOT NULL,
              abstract TEXT NOT NULL,
              research_area VARCHAR(120) NOT NULL,
              estimated_budget NUMERIC(14, 2) NOT NULL,
              requested_funding_amount NUMERIC(14, 2) NOT NULL,
              currency VARCHAR(3) NOT NULL,
              submitted_by_user_id UUID NOT NULL,
              created_by_user_id UUID NULL,
              created_txid xid8 NULL DEFAULT pg_current_xact_id(),
              created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
              CONSTRAINT pk_research_proposal_versions PRIMARY KEY (id),
              CONSTRAINT fk_res_prop_ver_tenant
                FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE RESTRICT,
              CONSTRAINT fk_res_prop_ver_tenant_prop
                FOREIGN KEY (tenant_id, proposal_id)
                REFERENCES research_proposals(tenant_id, id) ON DELETE RESTRICT,
              CONSTRAINT fk_res_prop_ver_sub_user
                FOREIGN KEY (submitted_by_user_id) REFERENCES users(id) ON DELETE RESTRICT,
              CONSTRAINT fk_res_prop_ver_created_by
                FOREIGN KEY (created_by_user_id) REFERENCES users(id) ON DELETE SET NULL,
              CONSTRAINT uq_res_prop_ver_tenant_prop_ver
                UNIQUE (tenant_id, proposal_id, version_number),
              CONSTRAINT ck_res_prop_ver_pos CHECK (version_number >= 1),
              CONSTRAINT ck_res_prop_ver_est_nonneg CHECK (estimated_budget >= 0),
              CONSTRAINT ck_res_prop_ver_req_nonneg CHECK (requested_funding_amount >= 0),
              CONSTRAINT ck_res_prop_ver_currency_iso3
                CHECK (char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$')
            )
            """
        )
    )

    # 7. research_proposal_reviews (append-only, xid8 created_txid)
    conn.execute(
        sa.text(
            """
            CREATE TABLE research_proposal_reviews (
              id UUID NOT NULL,
              tenant_id UUID NOT NULL,
              proposal_id UUID NOT NULL,
              version_number INTEGER NOT NULL,
              event_type VARCHAR(32) NOT NULL,
              from_status VARCHAR(24) NULL,
              to_status VARCHAR(24) NOT NULL,
              decision VARCHAR(24) NULL,
              decision_reason TEXT NULL,
              applicant_feedback TEXT NULL,
              internal_reviewer_notes TEXT NULL,
              reviewer_user_id UUID NULL,
              actor_user_id UUID NULL,
              created_txid xid8 NULL DEFAULT pg_current_xact_id(),
              created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
              CONSTRAINT pk_research_proposal_reviews PRIMARY KEY (id),
              CONSTRAINT fk_res_prop_rev_tenant
                FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE RESTRICT,
              CONSTRAINT fk_res_prop_rev_tenant_prop
                FOREIGN KEY (tenant_id, proposal_id)
                REFERENCES research_proposals(tenant_id, id) ON DELETE RESTRICT,
              CONSTRAINT fk_res_prop_rev_reviewer
                FOREIGN KEY (reviewer_user_id) REFERENCES users(id) ON DELETE SET NULL,
              CONSTRAINT fk_res_prop_rev_actor
                FOREIGN KEY (actor_user_id) REFERENCES users(id) ON DELETE SET NULL,
              CONSTRAINT ck_res_prop_rev_ver_pos CHECK (version_number >= 1),
              CONSTRAINT ck_res_prop_rev_event_type CHECK (
                event_type IN (
                  'submitted', 'reviewer_assigned', 'review_started',
                  'review_noted', 'approved', 'rejected', 'revised'
                )
              )
            )
            """
        )
    )
    conn.execute(
        sa.text(
            """
            CREATE INDEX ix_res_prop_rev_tenant_prop_created
              ON research_proposal_reviews (tenant_id, proposal_id, created_at)
            """
        )
    )

    # 8. research_funding_awards
    op.create_table(
        "research_funding_awards",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("award_code", sa.String(length=32), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("proposal_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("funding_source", sa.String(length=160), nullable=False),
        sa.Column("funding_type", sa.String(length=32), nullable=False),
        sa.Column("sponsor_name", sa.String(length=200), nullable=False),
        sa.Column("award_reference_number", sa.String(length=80), nullable=False),
        sa.Column("normalized_award_ref", sa.String(length=80), nullable=False),
        sa.Column("awarded_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="INR"),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="draft"),
        sa.Column("finance_cost_center_code", sa.String(length=64), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_research_funding_awards"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_res_fund_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["research_projects.tenant_id", "research_projects.id"],
            name="fk_res_fund_tenant_proj",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "proposal_id"],
            ["research_proposals.tenant_id", "research_proposals.id"],
            name="fk_res_fund_tenant_prop",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_res_fund_tenant_dept",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_res_fund_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_res_fund_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_res_fund_tenant_id"),
        sa.UniqueConstraint("tenant_id", "award_code", name="uq_res_fund_tenant_code"),
        sa.UniqueConstraint("tenant_id", "id", "currency", name="uq_res_fund_tenant_id_currency"),
        sa.UniqueConstraint(
            "tenant_id", "normalized_award_ref", name="uq_res_fund_tenant_norm_ref"
        ),
        sa.CheckConstraint(
            "char_length(btrim(funding_source)) >= 2", name="ck_res_fund_source_len"
        ),
        sa.CheckConstraint(
            "funding_type IN ("
            "'internal_seed', 'government_grant', 'industry_sponsored', "
            "'international_grant', 'philanthropic', 'consultancy', 'other'"
            ")",
            name="ck_res_fund_type",
        ),
        sa.CheckConstraint("char_length(btrim(sponsor_name)) >= 2", name="ck_res_fund_sponsor_len"),
        sa.CheckConstraint(
            "char_length(btrim(award_reference_number)) >= 2", name="ck_res_fund_ref_len"
        ),
        sa.CheckConstraint("awarded_amount > 0", name="ck_res_fund_amount_pos"),
        sa.CheckConstraint(
            "char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$'",
            name="ck_res_fund_currency_iso3",
        ),
        sa.CheckConstraint("end_date >= start_date", name="ck_res_fund_dates"),
        sa.CheckConstraint(
            "status IN ('draft', 'active', 'on_hold', 'completed', 'cancelled')",
            name="ck_res_fund_status",
        ),
    )
    op.create_index(
        "ix_res_fund_tenant_proj_status",
        "research_funding_awards",
        ["tenant_id", "project_id", "status"],
    )
    op.create_index(
        "ix_res_fund_tenant_dept_status",
        "research_funding_awards",
        ["tenant_id", "department_id", "status"],
    )

    # 9. research_funding_allocations
    op.create_table(
        "research_funding_allocations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("award_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("budget_head", sa.String(length=32), nullable=False),
        sa.Column("description", sa.String(length=240), nullable=True),
        sa.Column("fiscal_year", sa.String(length=16), nullable=True),
        sa.Column("allocated_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "utilized_amount",
            sa.Numeric(precision=14, scale=2),
            nullable=False,
            server_default="0.00",
        ),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="active"),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_research_funding_allocations"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_res_alloc_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "award_id", "currency"],
            [
                "research_funding_awards.tenant_id",
                "research_funding_awards.id",
                "research_funding_awards.currency",
            ],
            name="fk_res_alloc_tenant_award_currency",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_res_alloc_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_res_alloc_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_res_alloc_tenant_id"),
        sa.CheckConstraint(
            "budget_head IN ("
            "'equipment', 'consumables', 'travel', 'fellowship_stipend', "
            "'manpower', 'publication_fee', 'overhead', 'other'"
            ")",
            name="ck_res_alloc_head",
        ),
        sa.CheckConstraint("allocated_amount >= 0", name="ck_res_alloc_amt_nonneg"),
        sa.CheckConstraint("utilized_amount >= 0", name="ck_res_alloc_util_nonneg"),
        sa.CheckConstraint(
            "utilized_amount <= allocated_amount", name="ck_res_alloc_util_lte_alloc"
        ),
        sa.CheckConstraint(
            "char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$'",
            name="ck_res_alloc_currency_iso3",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'exhausted', 'closed')", name="ck_res_alloc_status"
        ),
    )
    op.create_index(
        "ix_res_alloc_tenant_award", "research_funding_allocations", ["tenant_id", "award_id"]
    )

    # 10. research_milestones
    op.create_table(
        "research_milestones",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("responsible_member_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("planned_due_date", sa.Date(), nullable=False),
        sa.Column("actual_completion_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
        sa.Column(
            "submission_state",
            sa.String(length=24),
            nullable=False,
            server_default="not_submitted",
        ),
        sa.Column("deliverable_description", sa.Text(), nullable=True),
        sa.Column("evidence_reference_code", sa.String(length=120), nullable=True),
        sa.Column("evidence_summary", sa.Text(), nullable=True),
        sa.Column("review_feedback", sa.Text(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submitted_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_research_milestones"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_res_mile_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["research_projects.tenant_id", "research_projects.id"],
            name="fk_res_mile_tenant_proj",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "responsible_member_id"],
            ["research_team_members.tenant_id", "research_team_members.id"],
            name="fk_res_mile_tenant_member",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["submitted_by_user_id"],
            ["users.id"],
            name="fk_res_mile_submitted_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by_user_id"],
            ["users.id"],
            name="fk_res_mile_reviewed_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_res_mile_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_res_mile_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_res_mile_tenant_id"),
        sa.CheckConstraint("char_length(btrim(title)) >= 3", name="ck_res_mile_title_len"),
        sa.CheckConstraint(
            "status IN ('pending', 'in_progress', 'submitted', 'completed', 'cancelled')",
            name="ck_res_mile_status",
        ),
        sa.CheckConstraint(
            "submission_state IN ('not_submitted', 'submitted', 'approved', 'revision_requested')",
            name="ck_res_mile_sub_state",
        ),
        sa.CheckConstraint(
            "(status = 'completed' AND submission_state = 'approved' "
            "AND actual_completion_date IS NOT NULL) "
            "OR (status <> 'completed' AND actual_completion_date IS NULL)",
            name="ck_res_mile_completion_lifecycle",
        ),
        sa.CheckConstraint(
            "submission_state NOT IN ('submitted', 'approved') "
            "OR (deliverable_description IS NOT NULL "
            "AND char_length(btrim(deliverable_description)) >= 5)",
            name="ck_res_mile_deliverable_required",
        ),
    )
    op.create_index(
        "ix_res_mile_tenant_proj_due",
        "research_milestones",
        ["tenant_id", "project_id", "planned_due_date"],
    )

    # 11. research_publications
    op.create_table(
        "research_publications",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("output_code", sa.String(length=32), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("output_type", sa.String(length=32), nullable=False),
        sa.Column("publication_date", sa.Date(), nullable=True),
        sa.Column("publication_year", sa.Integer(), nullable=True),
        sa.Column("doi", sa.String(length=160), nullable=True),
        sa.Column("normalized_doi", sa.String(length=160), nullable=True),
        sa.Column("external_identifier", sa.String(length=160), nullable=True),
        sa.Column("normalized_external_id", sa.String(length=160), nullable=True),
        sa.Column("venue_name", sa.String(length=240), nullable=True),
        sa.Column("publisher", sa.String(length=200), nullable=True),
        sa.Column("volume_issue_pages", sa.String(length=120), nullable=True),
        sa.Column("public_summary", sa.Text(), nullable=True),
        sa.Column(
            "is_public_metadata", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
        sa.Column("internal_notes", sa.Text(), nullable=True),
        sa.Column(
            "verification_status",
            sa.String(length=32),
            nullable=False,
            server_default="unverified",
        ),
        sa.Column("verification_notes", sa.Text(), nullable=True),
        sa.Column("verified_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_research_publications"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_res_pub_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["research_projects.tenant_id", "research_projects.id"],
            name="fk_res_pub_tenant_proj",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_res_pub_tenant_dept",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["verified_by_user_id"],
            ["users.id"],
            name="fk_res_pub_verified_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_res_pub_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_res_pub_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_res_pub_tenant_id"),
        sa.UniqueConstraint("tenant_id", "output_code", name="uq_res_pub_tenant_code"),
        sa.CheckConstraint("char_length(btrim(title)) >= 3", name="ck_res_pub_title_len"),
        sa.CheckConstraint(
            "output_type IN ("
            "'journal_article', 'conference_paper', 'book', 'book_chapter', "
            "'patent_reference', 'dataset', 'other'"
            ")",
            name="ck_res_pub_type",
        ),
        sa.CheckConstraint(
            "publication_year IS NULL OR (publication_year >= 1900 AND publication_year <= 2100)",
            name="ck_res_pub_year",
        ),
        sa.CheckConstraint(
            "verification_status IN ("
            "'unverified', 'pending_verification', 'verified', 'needs_revision', 'rejected'"
            ")",
            name="ck_res_pub_ver_status",
        ),
        sa.CheckConstraint(
            "(verification_status = 'verified' AND verified_at IS NOT NULL "
            "AND verified_by_user_id IS NOT NULL) OR (verification_status <> 'verified')",
            name="ck_res_pub_ver_provenance",
        ),
    )
    op.create_index(
        "uq_res_pub_tenant_doi",
        "research_publications",
        ["tenant_id", "normalized_doi"],
        unique=True,
        postgresql_where=sa.text("normalized_doi IS NOT NULL"),
    )
    op.create_index(
        "uq_res_pub_tenant_ext_id",
        "research_publications",
        ["tenant_id", "output_type", "normalized_external_id"],
        unique=True,
        postgresql_where=sa.text("normalized_external_id IS NOT NULL"),
    )
    op.create_index(
        "ix_res_pub_tenant_dept_ver",
        "research_publications",
        ["tenant_id", "department_id", "verification_status"],
    )

    # 12. research_publication_authors
    op.create_table(
        "research_publication_authors",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("publication_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("team_member_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("author_name", sa.String(length=200), nullable=False),
        sa.Column("author_order", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "is_corresponding", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("affiliation", sa.String(length=240), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_research_publication_authors"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_res_pub_auth_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "publication_id"],
            ["research_publications.tenant_id", "research_publications.id"],
            name="fk_res_pub_auth_tenant_pub",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "team_member_id"],
            ["research_team_members.tenant_id", "research_team_members.id"],
            name="fk_res_pub_auth_tenant_member",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_res_pub_auth_user", ondelete="RESTRICT"
        ),
        sa.CheckConstraint("char_length(btrim(author_name)) >= 2", name="ck_res_pub_auth_name_len"),
        sa.CheckConstraint("author_order >= 1", name="ck_res_pub_auth_order_pos"),
    )
    op.create_index(
        "uq_res_pub_auth_active_order",
        "research_publication_authors",
        ["tenant_id", "publication_id", "author_order"],
        unique=True,
        postgresql_where=sa.text("is_active = true"),
    )
    op.create_index(
        "uq_res_pub_auth_active_member",
        "research_publication_authors",
        ["tenant_id", "publication_id", "team_member_id"],
        unique=True,
        postgresql_where=sa.text("is_active = true AND team_member_id IS NOT NULL"),
    )
    op.create_index(
        "uq_res_pub_auth_active_user",
        "research_publication_authors",
        ["tenant_id", "publication_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("is_active = true AND user_id IS NOT NULL"),
    )
    op.create_index(
        "ix_res_pub_auth_tenant_pub",
        "research_publication_authors",
        ["tenant_id", "publication_id"],
    )

    # 13. research_project_status_history (append-only, xid8 created_txid)
    conn.execute(
        sa.text(
            """
            CREATE TABLE research_project_status_history (
              id UUID NOT NULL,
              tenant_id UUID NOT NULL,
              project_id UUID NOT NULL,
              from_status VARCHAR(24) NULL,
              to_status VARCHAR(24) NOT NULL,
              actor_user_id UUID NULL,
              reason TEXT NULL,
              created_txid xid8 NULL DEFAULT pg_current_xact_id(),
              created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
              CONSTRAINT pk_research_project_status_history PRIMARY KEY (id),
              CONSTRAINT fk_res_proj_hist_tenant
                FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE RESTRICT,
              CONSTRAINT fk_res_proj_hist_tenant_proj
                FOREIGN KEY (tenant_id, project_id)
                REFERENCES research_projects(tenant_id, id) ON DELETE RESTRICT,
              CONSTRAINT fk_res_proj_hist_actor
                FOREIGN KEY (actor_user_id) REFERENCES users(id) ON DELETE SET NULL
            )
            """
        )
    )
    conn.execute(
        sa.text(
            """
            CREATE INDEX ix_res_proj_hist_tenant_proj_created
              ON research_project_status_history (tenant_id, project_id, created_at)
            """
        )
    )

    # 14. research_audit_events (append-only, xid8 created_txid)
    conn.execute(
        sa.text(
            """
            CREATE TABLE research_audit_events (
              id UUID NOT NULL,
              tenant_id UUID NOT NULL,
              entity_type VARCHAR(32) NOT NULL,
              entity_id UUID NOT NULL,
              actor_user_id UUID NULL,
              action VARCHAR(64) NOT NULL,
              previous_value_json JSONB NULL,
              new_value_json JSONB NULL,
              reason TEXT NULL,
              correlation_id VARCHAR(64) NULL,
              created_txid xid8 NULL DEFAULT pg_current_xact_id(),
              created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
              CONSTRAINT pk_research_audit_events PRIMARY KEY (id),
              CONSTRAINT fk_res_audit_tenant
                FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE RESTRICT,
              CONSTRAINT fk_res_audit_actor
                FOREIGN KEY (actor_user_id) REFERENCES users(id) ON DELETE SET NULL,
              CONSTRAINT ck_res_audit_entity_type CHECK (
                entity_type IN (
                  'project', 'team_member', 'proposal', 'funding_award',
                  'funding_allocation', 'milestone', 'publication'
                )
              )
            )
            """
        )
    )
    conn.execute(
        sa.text(
            """
            CREATE INDEX ix_res_audit_tenant_entity_created
              ON research_audit_events (tenant_id, entity_type, entity_id, created_at)
            """
        )
    )

    # 15. Append-only triggers on history / versions / reviews / audit tables
    for tbl, fn_prefix, err_code in _APPEND_ONLY_RESEARCH_TABLES:
        op.execute(
            f"""
            CREATE OR REPLACE FUNCTION campusos_set_{fn_prefix}_txid()
            RETURNS TRIGGER AS $$
            BEGIN
              NEW.created_txid := pg_current_xact_id();
              RETURN NEW;
            END;
            $$ LANGUAGE plpgsql;
            """
        )
        op.execute(
            f"""
            CREATE TRIGGER trg_set_{fn_prefix}_txid
              BEFORE INSERT ON {tbl}
              FOR EACH ROW
              EXECUTE FUNCTION campusos_set_{fn_prefix}_txid();
            """
        )
        op.execute(
            f"""
            CREATE OR REPLACE FUNCTION campusos_prevent_{fn_prefix}_mutation()
            RETURNS TRIGGER AS $$
            BEGIN
              RAISE EXCEPTION '{err_code}: {tbl} is strictly append-only';
            END;
            $$ LANGUAGE plpgsql;
            """
        )
        op.execute(
            f"""
            CREATE TRIGGER trg_prevent_{fn_prefix}_mutation
              BEFORE UPDATE OR DELETE ON {tbl}
              FOR EACH ROW
              EXECUTE FUNCTION campusos_prevent_{fn_prefix}_mutation();
            """
        )

    # 16. Helper function for single-role-assignment scoped authorization checks
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_has_research_permission(
          p_tenant_id UUID,
          p_user_id UUID,
          p_perm_code TEXT,
          p_dept_id UUID,
          p_disallow_faculty BOOLEAN DEFAULT FALSE
        ) RETURNS TEXT AS $$
        DECLARE
          matched_role TEXT;
          mem_id UUID;
        BEGIN
          SELECT im.id INTO mem_id
          FROM institutional_memberships im
          WHERE im.tenant_id = p_tenant_id
            AND im.user_id = p_user_id
            AND im.status = 'active'
            AND (im.starts_at IS NULL OR im.starts_at <= now())
            AND (im.ends_at IS NULL OR im.ends_at > now())
          ORDER BY im.id ASC
          LIMIT 1
          FOR SHARE;

          IF mem_id IS NULL THEN
            RETURN NULL;
          END IF;

          SELECT r.key INTO matched_role
          FROM membership_role_assignments mra
          JOIN roles r
            ON r.id = mra.role_id
           AND r.scope_category = 'institutional'
          JOIN role_permissions rp
            ON rp.role_id = r.id
          JOIN permissions p
            ON p.id = rp.permission_id
           AND p.code = p_perm_code
           AND p.scope_category = 'institutional'
          WHERE mra.tenant_id = p_tenant_id
            AND mra.membership_id = mem_id
            AND mra.revoked_at IS NULL
            AND (NOT p_disallow_faculty OR r.key <> 'faculty')
            AND (
              (mra.scope_type = 'INSTITUTION' AND mra.scope_id IS NULL)
              OR (
                p_dept_id IS NOT NULL
                AND mra.scope_type = 'DEPARTMENT'
                AND mra.scope_id = p_dept_id
              )
              OR (
                r.key = 'faculty'
                AND mra.scope_type IN ('COURSE', 'SELF')
              )
            )
          ORDER BY
            CASE WHEN mra.scope_type = 'INSTITUTION' THEN 0
                 WHEN mra.scope_type = 'DEPARTMENT' THEN 1
                 ELSE 2 END,
            mra.id ASC
          LIMIT 1
          FOR SHARE OF mra;

          RETURN matched_role;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    # 17. research_projects rules & deferred history/audit verification
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_research_project_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          session_uid UUID;
          actor_uid UUID;
          matched_role TEXT;
          matched_role_new TEXT;
          pi_mem_uid UUID;
          pi_mem_status TEXT;
          pi_mem_starts TIMESTAMPTZ;
          pi_mem_ends TIMESTAMPTZ;
          emp_uid UUID;
          emp_status TEXT;
          fp_emp_id UUID;
          fp_status TEXT;
          allowed BOOLEAN;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'RESEARCH_PROJECT_DELETE_FORBIDDEN: research_projects cannot be deleted';
          END IF;

          session_uid := NULLIF(current_setting('app.current_user_id', true), '')::uuid;

          IF TG_OP = 'INSERT' THEN
            IF NEW.status <> 'draft' THEN
              RAISE EXCEPTION
                'RESEARCH_PROJECT_INITIAL_STATUS: new projects must start in draft';
            END IF;
            IF NEW.created_by_user_id IS NULL
               OR NEW.updated_by_user_id IS DISTINCT FROM NEW.created_by_user_id THEN
              RAISE EXCEPTION
                'RESEARCH_ACTOR_REQUIRED: created_by and updated_by must match on create';
            END IF;
            actor_uid := NEW.created_by_user_id;
            IF session_uid IS NOT NULL AND session_uid IS DISTINCT FROM actor_uid THEN
              RAISE EXCEPTION 'RESEARCH_ACTOR_MISMATCH: actor does not match session identity';
            END IF;

            SELECT im.user_id, im.status, im.starts_at, im.ends_at
              INTO pi_mem_uid, pi_mem_status, pi_mem_starts, pi_mem_ends
            FROM institutional_memberships im
            WHERE im.tenant_id = NEW.tenant_id AND im.id = NEW.pi_membership_id
            FOR SHARE;

            IF pi_mem_uid IS NULL OR pi_mem_uid IS DISTINCT FROM NEW.pi_user_id
               OR pi_mem_status <> 'active'
               OR (pi_mem_starts IS NOT NULL AND pi_mem_starts > now())
               OR (pi_mem_ends IS NOT NULL AND pi_mem_ends <= now()) THEN
              RAISE EXCEPTION
                'RESEARCH_INVALID_PI_MEMBERSHIP: PI must hold active membership in tenant';
            END IF;

            IF NEW.pi_employee_id IS NOT NULL THEN
              SELECT e.user_id, e.employment_status INTO emp_uid, emp_status
              FROM employees e
              WHERE e.tenant_id = NEW.tenant_id AND e.id = NEW.pi_employee_id
              FOR SHARE;
              IF emp_status IS NULL OR emp_status = 'terminated'
                 OR (emp_uid IS NOT NULL AND emp_uid IS DISTINCT FROM NEW.pi_user_id) THEN
                RAISE EXCEPTION
                  'RESEARCH_INVALID_PI_EMPLOYEE: linked PI employee is invalid or terminated';
              END IF;
            END IF;

            IF NEW.pi_faculty_profile_id IS NOT NULL THEN
              SELECT fp.employee_id, fp.faculty_status INTO fp_emp_id, fp_status
              FROM faculty_profiles fp
              WHERE fp.tenant_id = NEW.tenant_id AND fp.id = NEW.pi_faculty_profile_id
              FOR SHARE;
              IF fp_emp_id IS NULL OR NEW.pi_employee_id IS NULL
                 OR fp_emp_id IS DISTINCT FROM NEW.pi_employee_id
                 OR fp_status = 'retired' THEN
                RAISE EXCEPTION 'RESEARCH_INVALID_PI_FACULTY: linked faculty profile is invalid';
              END IF;
            END IF;

            matched_role := campusos_has_research_permission(
              NEW.tenant_id, actor_uid, 'research.project.create', NEW.department_id, FALSE
            );
            IF matched_role IS NULL THEN
              RAISE EXCEPTION
                'RESEARCH_ACTOR_PERMISSION_DENIED: lacks research.project.create for department';
            END IF;
            IF matched_role = 'faculty' AND NEW.pi_user_id IS DISTINCT FROM actor_uid THEN
              RAISE EXCEPTION
                'RESEARCH_ACTOR_PERMISSION_DENIED: faculty can only create projects as PI';
            END IF;

            RETURN NEW;
          END IF;

          -- TG_OP = 'UPDATE'
          IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
             OR NEW.project_code IS DISTINCT FROM OLD.project_code
             OR NEW.created_by_user_id IS DISTINCT FROM OLD.created_by_user_id THEN
            RAISE EXCEPTION 'RESEARCH_IMMUTABLE_KEY: project identity keys are immutable';
          END IF;

          IF OLD.status IN ('completed', 'rejected', 'cancelled') THEN
            RAISE EXCEPTION
              'RESEARCH_PROJECT_TERMINAL: terminal project status % cannot be modified',
              OLD.status;
          END IF;

          actor_uid := NEW.updated_by_user_id;
          IF actor_uid IS NULL THEN
            RAISE EXCEPTION 'RESEARCH_ACTOR_REQUIRED: project mutation requires updated_by_user_id';
          END IF;
          IF session_uid IS NOT NULL AND session_uid IS DISTINCT FROM actor_uid THEN
            RAISE EXCEPTION 'RESEARCH_ACTOR_MISMATCH: actor does not match session identity';
          END IF;

          IF NEW.pi_membership_id IS DISTINCT FROM OLD.pi_membership_id
             OR NEW.pi_user_id IS DISTINCT FROM OLD.pi_user_id
             OR NEW.pi_employee_id IS DISTINCT FROM OLD.pi_employee_id
             OR NEW.pi_faculty_profile_id IS DISTINCT FROM OLD.pi_faculty_profile_id THEN
            SELECT im.user_id, im.status, im.starts_at, im.ends_at
              INTO pi_mem_uid, pi_mem_status, pi_mem_starts, pi_mem_ends
            FROM institutional_memberships im
            WHERE im.tenant_id = NEW.tenant_id AND im.id = NEW.pi_membership_id
            FOR SHARE;

            IF pi_mem_uid IS NULL OR pi_mem_uid IS DISTINCT FROM NEW.pi_user_id
               OR pi_mem_status <> 'active'
               OR (pi_mem_starts IS NOT NULL AND pi_mem_starts > now())
               OR (pi_mem_ends IS NOT NULL AND pi_mem_ends <= now()) THEN
              RAISE EXCEPTION
                'RESEARCH_INVALID_PI_MEMBERSHIP: PI must hold active membership in tenant';
            END IF;

            IF NEW.pi_employee_id IS NOT NULL THEN
              SELECT e.user_id, e.employment_status INTO emp_uid, emp_status
              FROM employees e
              WHERE e.tenant_id = NEW.tenant_id AND e.id = NEW.pi_employee_id
              FOR SHARE;
              IF emp_status IS NULL OR emp_status = 'terminated'
                 OR (emp_uid IS NOT NULL AND emp_uid IS DISTINCT FROM NEW.pi_user_id) THEN
                RAISE EXCEPTION
                  'RESEARCH_INVALID_PI_EMPLOYEE: linked PI employee is invalid or terminated';
              END IF;
            END IF;

            IF NEW.pi_faculty_profile_id IS NOT NULL THEN
              SELECT fp.employee_id, fp.faculty_status INTO fp_emp_id, fp_status
              FROM faculty_profiles fp
              WHERE fp.tenant_id = NEW.tenant_id AND fp.id = NEW.pi_faculty_profile_id
              FOR SHARE;
              IF fp_emp_id IS NULL OR NEW.pi_employee_id IS NULL
                 OR fp_emp_id IS DISTINCT FROM NEW.pi_employee_id
                 OR fp_status = 'retired' THEN
                RAISE EXCEPTION 'RESEARCH_INVALID_PI_FACULTY: linked faculty profile is invalid';
              END IF;
            END IF;
          END IF;

          IF NEW.status IS DISTINCT FROM OLD.status THEN
            allowed := (
              (OLD.status = 'draft' AND NEW.status IN ('submitted', 'cancelled'))
              OR (
                OLD.status = 'submitted'
                AND NEW.status IN ('under_review', 'approved', 'rejected', 'cancelled')
              )
              OR (
                OLD.status = 'under_review'
                AND NEW.status IN ('approved', 'rejected', 'cancelled')
              )
              OR (OLD.status = 'approved' AND NEW.status IN ('active', 'suspended', 'cancelled'))
              OR (OLD.status = 'active' AND NEW.status IN ('suspended', 'completed', 'cancelled'))
              OR (OLD.status = 'suspended' AND NEW.status IN ('active', 'cancelled'))
            );
            IF NOT allowed THEN
              RAISE EXCEPTION
                'RESEARCH_PROJECT_INVALID_TRANSITION: invalid transition % -> %',
                OLD.status, NEW.status;
            END IF;
            IF NEW.status IN ('rejected', 'suspended', 'cancelled')
               AND (NEW.status_reason IS NULL OR char_length(btrim(NEW.status_reason)) < 3) THEN
              RAISE EXCEPTION
                'RESEARCH_REASON_REQUIRED: status transition to % requires status_reason',
                NEW.status;
            END IF;

            IF OLD.status = 'draft' AND NEW.status = 'submitted' THEN
              matched_role := campusos_has_research_permission(
                NEW.tenant_id, actor_uid, 'research.project.manage', OLD.department_id, TRUE
              );
              IF matched_role IS NULL THEN
                matched_role := campusos_has_research_permission(
                  NEW.tenant_id, actor_uid, 'research.project.create', OLD.department_id, FALSE
                );
                IF matched_role = 'faculty'
                   AND OLD.pi_user_id IS DISTINCT FROM actor_uid
                   AND OLD.created_by_user_id IS DISTINCT FROM actor_uid THEN
                  matched_role := NULL;
                END IF;
              END IF;
              IF matched_role IS NULL THEN
                RAISE EXCEPTION
                  'RESEARCH_ACTOR_PERMISSION_DENIED: actor lacks permission to submit project';
              END IF;
            ELSE
              matched_role := campusos_has_research_permission(
                NEW.tenant_id, actor_uid, 'research.project.manage', OLD.department_id, TRUE
              );
              matched_role_new := campusos_has_research_permission(
                NEW.tenant_id, actor_uid, 'research.project.manage', NEW.department_id, TRUE
              );
              IF matched_role IS NULL OR matched_role_new IS NULL THEN
                RAISE EXCEPTION
                  'RESEARCH_ACTOR_PERMISSION_DENIED: lacks research.project.manage for scope';
              END IF;
            END IF;
          ELSE
            -- Non-status update
            matched_role := campusos_has_research_permission(
              NEW.tenant_id, actor_uid, 'research.project.manage', OLD.department_id, TRUE
            );
            matched_role_new := campusos_has_research_permission(
              NEW.tenant_id, actor_uid, 'research.project.manage', NEW.department_id, TRUE
            );
            IF matched_role IS NULL OR matched_role_new IS NULL THEN
              matched_role := campusos_has_research_permission(
                NEW.tenant_id, actor_uid, 'research.project.update', OLD.department_id, FALSE
              );
              matched_role_new := campusos_has_research_permission(
                NEW.tenant_id, actor_uid, 'research.project.update', NEW.department_id, FALSE
              );
              IF matched_role IS NULL OR matched_role_new IS NULL THEN
                RAISE EXCEPTION
                  'RESEARCH_ACTOR_PERMISSION_DENIED: actor lacks project update permission';
              END IF;
              IF matched_role = 'faculty' AND (
                OLD.status <> 'draft'
                OR (
                  OLD.pi_user_id IS DISTINCT FROM actor_uid
                  AND OLD.created_by_user_id IS DISTINCT FROM actor_uid
                )
              ) THEN
                RAISE EXCEPTION
                  'RESEARCH_ACTOR_PERMISSION_DENIED: faculty may only edit own draft project';
              END IF;
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_research_project_rules
          BEFORE INSERT OR UPDATE OR DELETE ON research_projects
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_research_project_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_research_project_audit_and_history()
        RETURNS TRIGGER AS $$
        DECLARE
          has_hist BOOLEAN;
          has_audit BOOLEAN;
        BEGIN
          IF TG_OP = 'INSERT' OR NEW.status IS DISTINCT FROM OLD.status THEN
            SELECT EXISTS (
              SELECT 1
              FROM research_project_status_history h
              WHERE h.tenant_id = NEW.tenant_id
                AND h.project_id = NEW.id
                AND h.created_txid IS NOT NULL
                AND h.created_txid = pg_current_xact_id()
                AND h.to_status = NEW.status
                AND (
                  (TG_OP = 'INSERT' AND h.from_status IS NULL)
                  OR (TG_OP = 'UPDATE' AND h.from_status = OLD.status)
                )
                AND h.reason IS NOT DISTINCT FROM NEW.status_reason
            ) INTO has_hist;
            IF NOT COALESCE(has_hist, FALSE) THEN
              RAISE EXCEPTION
                'RESEARCH_PROJECT_HISTORY_REQUIRED: lifecycle mutation requires same-tx history';
            END IF;
          END IF;

          IF TG_OP = 'INSERT'
             OR NEW.status IS DISTINCT FROM OLD.status
             OR NEW.pi_user_id IS DISTINCT FROM OLD.pi_user_id
             OR NEW.department_id IS DISTINCT FROM OLD.department_id
             OR NEW.confidentiality_level IS DISTINCT FROM OLD.confidentiality_level THEN
            SELECT EXISTS (
              SELECT 1
              FROM research_audit_events e
              WHERE e.tenant_id = NEW.tenant_id
                AND e.entity_type = 'project'
                AND e.entity_id = NEW.id
                AND e.created_txid IS NOT NULL
                AND e.created_txid = pg_current_xact_id()
            ) INTO has_audit;
            IF NOT COALESCE(has_audit, FALSE) THEN
              RAISE EXCEPTION
                'RESEARCH_PROJECT_AUDIT_REQUIRED: project mutation requires same-tx audit event';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_verify_research_project_audit_and_history
          AFTER INSERT OR UPDATE ON research_projects
          DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW
          EXECUTE FUNCTION campusos_verify_research_project_audit_and_history();
        """
    )

    # 18. research_team_members rules
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_research_team_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          session_uid UUID;
          actor_uid UUID;
          proj_dept UUID;
          proj_status TEXT;
          proj_pi_uid UUID;
          proj_creator UUID;
          mem_uid UUID;
          mem_status TEXT;
          stu_uid UUID;
          emp_uid UUID;
          fp_emp UUID;
          matched_role TEXT;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'RESEARCH_TEAM_DELETE_FORBIDDEN: deactivate team memberships instead of deleting';
          END IF;

          session_uid := NULLIF(current_setting('app.current_user_id', true), '')::uuid;
          IF TG_OP = 'INSERT' THEN
            actor_uid := NEW.created_by_user_id;
          ELSE
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.project_id IS DISTINCT FROM OLD.project_id
               OR NEW.participant_type IS DISTINCT FROM OLD.participant_type THEN
              RAISE EXCEPTION 'RESEARCH_IMMUTABLE_KEY: team member identity keys are immutable';
            END IF;
            actor_uid := NEW.updated_by_user_id;
          END IF;

          IF actor_uid IS NULL THEN
            RAISE EXCEPTION 'RESEARCH_ACTOR_REQUIRED: team mutation requires actor user ID';
          END IF;
          IF session_uid IS NOT NULL AND session_uid IS DISTINCT FROM actor_uid THEN
            RAISE EXCEPTION 'RESEARCH_ACTOR_MISMATCH: actor does not match session identity';
          END IF;

          SELECT p.department_id, p.status, p.pi_user_id, p.created_by_user_id
            INTO proj_dept, proj_status, proj_pi_uid, proj_creator
          FROM research_projects p
          WHERE p.tenant_id = NEW.tenant_id AND p.id = NEW.project_id
          FOR SHARE;

          IF proj_status IS NULL THEN
            RAISE EXCEPTION 'RESEARCH_PROJECT_NOT_FOUND: linked project missing';
          END IF;
          IF proj_status IN ('completed', 'rejected', 'cancelled') THEN
            RAISE EXCEPTION 'RESEARCH_PROJECT_TERMINAL: cannot modify team of terminal project';
          END IF;

          matched_role := campusos_has_research_permission(
            NEW.tenant_id, actor_uid, 'research.team.manage', proj_dept, TRUE
          );
          IF matched_role IS NULL THEN
            IF TG_OP = 'INSERT'
               AND proj_status = 'draft'
               AND NEW.role_in_project = 'principal_investigator'
               AND NEW.user_id IS NOT DISTINCT FROM proj_pi_uid
               AND actor_uid IS NOT DISTINCT FROM proj_creator THEN
              matched_role := campusos_has_research_permission(
                NEW.tenant_id, actor_uid, 'research.project.create', proj_dept, FALSE
              );
            END IF;
          END IF;
          IF matched_role IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_ACTOR_PERMISSION_DENIED: actor lacks research.team.manage for project';
          END IF;

          IF NEW.participant_type <> 'external_collaborator' THEN
            SELECT im.user_id, im.status INTO mem_uid, mem_status
            FROM institutional_memberships im
            WHERE im.tenant_id = NEW.tenant_id AND im.id = NEW.membership_id
            FOR SHARE;
            IF mem_uid IS NULL
               OR mem_uid IS DISTINCT FROM NEW.user_id
               OR mem_status <> 'active' THEN
              RAISE EXCEPTION
                'RESEARCH_INVALID_TEAM_MEMBERSHIP: member must hold active tenant membership';
            END IF;

            IF NEW.student_id IS NOT NULL THEN
              SELECT s.user_id INTO stu_uid
              FROM students s
              WHERE s.tenant_id = NEW.tenant_id AND s.id = NEW.student_id
              FOR SHARE;
              IF stu_uid IS NULL OR stu_uid IS DISTINCT FROM NEW.user_id THEN
                RAISE EXCEPTION 'RESEARCH_INVALID_TEAM_STUDENT: student user_id mismatch';
              END IF;
            END IF;

            IF NEW.employee_id IS NOT NULL THEN
              SELECT e.user_id INTO emp_uid
              FROM employees e
              WHERE e.tenant_id = NEW.tenant_id AND e.id = NEW.employee_id
              FOR SHARE;
              IF emp_uid IS NOT NULL AND emp_uid IS DISTINCT FROM NEW.user_id THEN
                RAISE EXCEPTION 'RESEARCH_INVALID_TEAM_EMPLOYEE: employee user_id mismatch';
              END IF;
            END IF;

            IF NEW.faculty_profile_id IS NOT NULL THEN
              SELECT fp.employee_id INTO fp_emp
              FROM faculty_profiles fp
              WHERE fp.tenant_id = NEW.tenant_id AND fp.id = NEW.faculty_profile_id
              FOR SHARE;
              IF fp_emp IS NULL
                 OR NEW.employee_id IS NULL
                 OR fp_emp IS DISTINCT FROM NEW.employee_id THEN
                RAISE EXCEPTION 'RESEARCH_INVALID_TEAM_FACULTY: faculty_profile employee mismatch';
              END IF;
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_research_team_rules
          BEFORE INSERT OR UPDATE OR DELETE ON research_team_members
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_research_team_rules();
        """
    )

    # 19. research_proposals rules & deferred version/review/audit verification
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_research_proposal_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          session_uid UUID;
          actor_uid UUID;
          sub_mem_uid UUID;
          sub_mem_status TEXT;
          rev_mem_uid UUID;
          rev_mem_status TEXT;
          matched_role TEXT;
          matched_role_new TEXT;
          allowed BOOLEAN;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'RESEARCH_PROPOSAL_DELETE_FORBIDDEN: proposals cannot be deleted';
          END IF;

          session_uid := NULLIF(current_setting('app.current_user_id', true), '')::uuid;

          IF TG_OP = 'INSERT' THEN
            IF NEW.status <> 'draft' OR NEW.version_number <> 1 THEN
              RAISE EXCEPTION
                'RESEARCH_PROPOSAL_INITIAL_STATE: new proposals must start as draft v1';
            END IF;
            IF NEW.created_by_user_id IS NULL
               OR NEW.created_by_user_id IS DISTINCT FROM NEW.submitted_by_user_id
               OR NEW.updated_by_user_id IS DISTINCT FROM NEW.created_by_user_id THEN
              RAISE EXCEPTION
                'RESEARCH_ACTOR_REQUIRED: proposal creator must match submitted_by_user_id';
            END IF;
            actor_uid := NEW.created_by_user_id;
            IF session_uid IS NOT NULL AND session_uid IS DISTINCT FROM actor_uid THEN
              RAISE EXCEPTION 'RESEARCH_ACTOR_MISMATCH: actor does not match session identity';
            END IF;

            SELECT im.user_id, im.status INTO sub_mem_uid, sub_mem_status
            FROM institutional_memberships im
            WHERE im.tenant_id = NEW.tenant_id AND im.id = NEW.submitted_by_membership_id
            FOR SHARE;
            IF sub_mem_uid IS NULL OR sub_mem_uid IS DISTINCT FROM NEW.submitted_by_user_id
               OR sub_mem_status <> 'active' THEN
              RAISE EXCEPTION 'RESEARCH_INVALID_SUBMITTER: active tenant membership required';
            END IF;

            matched_role := campusos_has_research_permission(
              NEW.tenant_id, actor_uid, 'research.proposal.submit', NEW.department_id, FALSE
            );
            IF matched_role IS NULL THEN
              RAISE EXCEPTION
                'RESEARCH_ACTOR_PERMISSION_DENIED: lacks research.proposal.submit for dept';
            END IF;

            RETURN NEW;
          END IF;

          -- TG_OP = 'UPDATE'
          IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
             OR NEW.proposal_code IS DISTINCT FROM OLD.proposal_code
             OR NEW.submitted_by_user_id IS DISTINCT FROM OLD.submitted_by_user_id
             OR NEW.created_by_user_id IS DISTINCT FROM OLD.created_by_user_id THEN
            RAISE EXCEPTION 'RESEARCH_IMMUTABLE_KEY: proposal identity keys are immutable';
          END IF;

          IF OLD.status = 'approved' THEN
            RAISE EXCEPTION 'RESEARCH_PROPOSAL_TERMINAL: approved proposal cannot be modified';
          END IF;

          actor_uid := NEW.updated_by_user_id;
          IF actor_uid IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_ACTOR_REQUIRED: proposal mutation requires updated_by_user_id';
          END IF;
          IF session_uid IS NOT NULL AND session_uid IS DISTINCT FROM actor_uid THEN
            RAISE EXCEPTION 'RESEARCH_ACTOR_MISMATCH: actor does not match session identity';
          END IF;

          IF NEW.assigned_reviewer_user_id IS NOT NULL THEN
            IF NEW.assigned_reviewer_membership_id IS NULL THEN
              RAISE EXCEPTION 'RESEARCH_INVALID_REVIEWER: assigned reviewer requires membership_id';
            END IF;
            SELECT im.user_id, im.status INTO rev_mem_uid, rev_mem_status
            FROM institutional_memberships im
            WHERE im.tenant_id = NEW.tenant_id AND im.id = NEW.assigned_reviewer_membership_id
            FOR SHARE;
            IF rev_mem_uid IS NULL OR rev_mem_uid IS DISTINCT FROM NEW.assigned_reviewer_user_id
               OR rev_mem_status <> 'active' THEN
              RAISE EXCEPTION
                'RESEARCH_INVALID_REVIEWER: reviewer must hold active tenant membership';
            END IF;
          END IF;

          IF NEW.status IS DISTINCT FROM OLD.status THEN
            allowed := (
              (OLD.status = 'draft' AND NEW.status = 'submitted')
              OR (
                OLD.status = 'submitted'
                AND NEW.status IN ('under_review', 'approved', 'rejected')
              )
              OR (OLD.status = 'under_review' AND NEW.status IN ('approved', 'rejected'))
              OR (OLD.status = 'rejected' AND NEW.status = 'draft')
            );
            IF NOT allowed THEN
              RAISE EXCEPTION
                'RESEARCH_PROPOSAL_INVALID_TRANSITION: invalid transition % -> %',
                OLD.status, NEW.status;
            END IF;

            IF (OLD.status = 'draft' AND NEW.status = 'submitted') THEN
              IF NEW.version_number IS DISTINCT FROM OLD.version_number THEN
                RAISE EXCEPTION
                  'RESEARCH_PROPOSAL_INVALID_VERSION: version_number cannot change on submit';
              END IF;
              matched_role := campusos_has_research_permission(
                NEW.tenant_id, actor_uid, 'research.proposal.submit', OLD.department_id, FALSE
              );
              IF matched_role IS NULL OR (
                matched_role = 'faculty' AND OLD.submitted_by_user_id IS DISTINCT FROM actor_uid
              ) THEN
                RAISE EXCEPTION
                  'RESEARCH_ACTOR_PERMISSION_DENIED: actor lacks permission to submit proposal';
              END IF;
            ELSIF (OLD.status = 'rejected' AND NEW.status = 'draft') THEN
              IF NEW.version_number IS DISTINCT FROM (OLD.version_number + 1) THEN
                RAISE EXCEPTION
                  'RESEARCH_PROPOSAL_INVALID_VERSION: revision must increment version by 1';
              END IF;
              matched_role := campusos_has_research_permission(
                NEW.tenant_id, actor_uid, 'research.proposal.submit', OLD.department_id, FALSE
              );
              IF matched_role IS NULL OR (
                matched_role = 'faculty' AND OLD.submitted_by_user_id IS DISTINCT FROM actor_uid
              ) THEN
                RAISE EXCEPTION
                  'RESEARCH_ACTOR_PERMISSION_DENIED: actor lacks permission to revise proposal';
              END IF;
            ELSIF NEW.status = 'under_review' THEN
              IF NEW.version_number IS DISTINCT FROM OLD.version_number THEN
                RAISE EXCEPTION
                  'RESEARCH_PROPOSAL_INVALID_VERSION: version_number immutable during review';
              END IF;
              matched_role := campusos_has_research_permission(
                NEW.tenant_id, actor_uid, 'research.proposal.review', OLD.department_id, TRUE
              );
              IF matched_role IS NULL THEN
                RAISE EXCEPTION
                  'RESEARCH_ACTOR_PERMISSION_DENIED: actor lacks research.proposal.review';
              END IF;
            ELSE
              -- approved / rejected decision
              IF NEW.version_number IS DISTINCT FROM OLD.version_number THEN
                RAISE EXCEPTION
                  'RESEARCH_PROPOSAL_INVALID_VERSION: version_number immutable on decision';
              END IF;
              IF NEW.decided_by_user_id IS DISTINCT FROM actor_uid THEN
                RAISE EXCEPTION 'RESEARCH_ACTOR_MISMATCH: decided_by_user_id must match actor';
              END IF;
              matched_role := campusos_has_research_permission(
                NEW.tenant_id, actor_uid, 'research.proposal.decide', OLD.department_id, TRUE
              );
              IF matched_role IS NULL THEN
                RAISE EXCEPTION
                  'RESEARCH_ACTOR_PERMISSION_DENIED: actor lacks research.proposal.decide';
              END IF;
            END IF;
          ELSE
            -- Same status update
            IF NEW.version_number IS DISTINCT FROM OLD.version_number THEN
              RAISE EXCEPTION
                'RESEARCH_PROPOSAL_INVALID_VERSION: version only increments on revision';
            END IF;
            IF OLD.status = 'rejected' THEN
              RAISE EXCEPTION
                'RESEARCH_PROPOSAL_TERMINAL: rejected proposal must be revised before editing';
            END IF;
            IF (
              NEW.assigned_reviewer_user_id IS DISTINCT FROM OLD.assigned_reviewer_user_id
              OR NEW.assigned_reviewer_membership_id
                 IS DISTINCT FROM OLD.assigned_reviewer_membership_id
              OR NEW.internal_reviewer_notes IS DISTINCT FROM OLD.internal_reviewer_notes
              OR NEW.applicant_feedback IS DISTINCT FROM OLD.applicant_feedback
            ) THEN
              matched_role := campusos_has_research_permission(
                NEW.tenant_id, actor_uid, 'research.proposal.review', OLD.department_id, TRUE
              );
              IF matched_role IS NULL THEN
                RAISE EXCEPTION
                  'RESEARCH_ACTOR_PERMISSION_DENIED: actor lacks research.proposal.review';
              END IF;
            END IF;

            IF (
              NEW.title IS DISTINCT FROM OLD.title
              OR NEW.abstract IS DISTINCT FROM OLD.abstract
              OR NEW.research_area IS DISTINCT FROM OLD.research_area
              OR NEW.estimated_budget IS DISTINCT FROM OLD.estimated_budget
              OR NEW.requested_funding_amount IS DISTINCT FROM OLD.requested_funding_amount
              OR NEW.currency IS DISTINCT FROM OLD.currency
              OR NEW.department_id IS DISTINCT FROM OLD.department_id
              OR NEW.project_id IS DISTINCT FROM OLD.project_id
            ) THEN
              IF OLD.status <> 'draft' THEN
                RAISE EXCEPTION
                  'RESEARCH_PROPOSAL_LOCKED: proposal content cannot be edited outside draft';
              END IF;
              matched_role := campusos_has_research_permission(
                NEW.tenant_id, actor_uid, 'research.proposal.submit', OLD.department_id, FALSE
              );
              matched_role_new := campusos_has_research_permission(
                NEW.tenant_id, actor_uid, 'research.proposal.submit', NEW.department_id, FALSE
              );
              IF matched_role IS NULL OR matched_role_new IS NULL
                 OR (
                   matched_role = 'faculty'
                   AND OLD.submitted_by_user_id IS DISTINCT FROM actor_uid
                 ) THEN
                RAISE EXCEPTION
                  'RESEARCH_ACTOR_PERMISSION_DENIED: actor cannot edit draft proposal';
              END IF;
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_research_proposal_rules
          BEFORE INSERT OR UPDATE OR DELETE ON research_proposals
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_research_proposal_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_research_proposal_audit_and_history()
        RETURNS TRIGGER AS $$
        DECLARE
          has_ver BOOLEAN;
          has_rev BOOLEAN;
          has_audit BOOLEAN;
        BEGIN
          IF NEW.status = 'submitted'
             AND (TG_OP = 'INSERT' OR OLD.status IS DISTINCT FROM 'submitted') THEN
            SELECT EXISTS (
              SELECT 1
              FROM research_proposal_versions v
              WHERE v.tenant_id = NEW.tenant_id
                AND v.proposal_id = NEW.id
                AND v.version_number = NEW.version_number
                AND v.title = NEW.title
                AND v.abstract = NEW.abstract
                AND v.estimated_budget = NEW.estimated_budget
                AND v.requested_funding_amount = NEW.requested_funding_amount
                AND v.currency = NEW.currency
                AND v.created_txid IS NOT NULL
                AND v.created_txid = pg_current_xact_id()
            ) INTO has_ver;
            IF NOT COALESCE(has_ver, FALSE) THEN
              RAISE EXCEPTION
                'RESEARCH_PROPOSAL_VERSION_REQUIRED: submit requires same-tx version snapshot';
            END IF;
          END IF;

          IF TG_OP = 'UPDATE' AND (
            NEW.status IS DISTINCT FROM OLD.status
            OR NEW.assigned_reviewer_user_id IS DISTINCT FROM OLD.assigned_reviewer_user_id
            OR NEW.internal_reviewer_notes IS DISTINCT FROM OLD.internal_reviewer_notes
            OR NEW.applicant_feedback IS DISTINCT FROM OLD.applicant_feedback
          ) THEN
            SELECT EXISTS (
              SELECT 1
              FROM research_proposal_reviews r
              WHERE r.tenant_id = NEW.tenant_id
                AND r.proposal_id = NEW.id
                AND r.to_status = NEW.status
                AND r.decision IS NOT DISTINCT FROM NEW.review_decision
                AND r.decision_reason IS NOT DISTINCT FROM NEW.decision_reason
                AND r.created_txid IS NOT NULL
                AND r.created_txid = pg_current_xact_id()
            ) INTO has_rev;
            IF NOT COALESCE(has_rev, FALSE) THEN
              RAISE EXCEPTION
                'RESEARCH_PROPOSAL_REVIEW_LOG_REQUIRED: mutation requires same-tx review log';
            END IF;
          END IF;

          SELECT EXISTS (
            SELECT 1
            FROM research_audit_events e
            WHERE e.tenant_id = NEW.tenant_id
              AND e.entity_type = 'proposal'
              AND e.entity_id = NEW.id
              AND e.created_txid IS NOT NULL
              AND e.created_txid = pg_current_xact_id()
          ) INTO has_audit;
          IF NOT COALESCE(has_audit, FALSE) THEN
            RAISE EXCEPTION
              'RESEARCH_PROPOSAL_AUDIT_REQUIRED: proposal mutation requires same-tx audit event';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_verify_research_proposal_audit_and_history
          AFTER INSERT OR UPDATE ON research_proposals
          DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW
          EXECUTE FUNCTION campusos_verify_research_proposal_audit_and_history();
        """
    )

    # 20. research_funding_awards & research_funding_allocations triggers
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_research_funding_award_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          session_uid UUID;
          actor_uid UUID;
          proj_dept UUID;
          matched_role TEXT;
          allowed BOOLEAN;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'RESEARCH_FUNDING_DELETE_FORBIDDEN: funding awards cannot be deleted';
          END IF;

          session_uid := NULLIF(current_setting('app.current_user_id', true), '')::uuid;
          actor_uid := CASE WHEN TG_OP = 'INSERT'
                            THEN NEW.created_by_user_id
                            ELSE NEW.updated_by_user_id END;
          IF actor_uid IS NULL THEN
            RAISE EXCEPTION 'RESEARCH_ACTOR_REQUIRED: funding mutation requires actor user ID';
          END IF;
          IF session_uid IS NOT NULL AND session_uid IS DISTINCT FROM actor_uid THEN
            RAISE EXCEPTION 'RESEARCH_ACTOR_MISMATCH: actor does not match session identity';
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.award_code IS DISTINCT FROM OLD.award_code
               OR NEW.project_id IS DISTINCT FROM OLD.project_id
               OR NEW.created_by_user_id IS DISTINCT FROM OLD.created_by_user_id THEN
              RAISE EXCEPTION 'RESEARCH_IMMUTABLE_KEY: funding award identity keys are immutable';
            END IF;
            IF OLD.status IN ('completed', 'cancelled') THEN
              RAISE EXCEPTION
                'RESEARCH_FUNDING_TERMINAL: terminal award status % cannot be modified',
                OLD.status;
            END IF;
            IF NEW.status IS DISTINCT FROM OLD.status THEN
              allowed := (
                (OLD.status = 'draft' AND NEW.status IN ('active', 'cancelled'))
                OR (OLD.status = 'active' AND NEW.status IN ('on_hold', 'completed', 'cancelled'))
                OR (OLD.status = 'on_hold' AND NEW.status IN ('active', 'cancelled'))
              );
              IF NOT allowed THEN
                RAISE EXCEPTION
                  'RESEARCH_FUNDING_INVALID_TRANSITION: invalid transition % -> %',
                  OLD.status, NEW.status;
              END IF;
            END IF;
          END IF;

          SELECT p.department_id INTO proj_dept
          FROM research_projects p
          WHERE p.tenant_id = NEW.tenant_id AND p.id = NEW.project_id
          FOR SHARE;

          IF proj_dept IS NULL OR proj_dept IS DISTINCT FROM NEW.department_id THEN
            RAISE EXCEPTION
              'RESEARCH_FUNDING_DEPT_MISMATCH: award department must match project department';
          END IF;

          matched_role := campusos_has_research_permission(
            NEW.tenant_id, actor_uid, 'research.funding.manage', NEW.department_id, TRUE
          );
          IF matched_role IS NULL THEN
            RAISE EXCEPTION 'RESEARCH_ACTOR_PERMISSION_DENIED: actor lacks research.funding.manage';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_research_funding_award_rules
          BEFORE INSERT OR UPDATE OR DELETE ON research_funding_awards
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_research_funding_award_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_research_funding_allocation_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          session_uid UUID;
          actor_uid UUID;
          award_amt NUMERIC(14, 2);
          award_dept UUID;
          award_status TEXT;
          total_alloc NUMERIC(14, 2);
          matched_role TEXT;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'RESEARCH_ALLOCATION_DELETE_FORBIDDEN: allocations cannot be deleted';
          END IF;

          session_uid := NULLIF(current_setting('app.current_user_id', true), '')::uuid;
          actor_uid := CASE WHEN TG_OP = 'INSERT'
                            THEN NEW.created_by_user_id
                            ELSE NEW.updated_by_user_id END;
          IF actor_uid IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_ACTOR_REQUIRED: allocation mutation requires actor user ID';
          END IF;
          IF session_uid IS NOT NULL AND session_uid IS DISTINCT FROM actor_uid THEN
            RAISE EXCEPTION 'RESEARCH_ACTOR_MISMATCH: actor does not match session identity';
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.award_id IS DISTINCT FROM OLD.award_id
               OR NEW.currency IS DISTINCT FROM OLD.currency THEN
              RAISE EXCEPTION 'RESEARCH_IMMUTABLE_KEY: allocation identity keys are immutable';
            END IF;
          END IF;

          SELECT a.awarded_amount, a.department_id, a.status
            INTO award_amt, award_dept, award_status
          FROM research_funding_awards a
          WHERE a.tenant_id = NEW.tenant_id AND a.id = NEW.award_id
          FOR UPDATE;

          IF award_status IS NULL OR award_status IN ('cancelled', 'completed') THEN
            RAISE EXCEPTION
              'RESEARCH_FUNDING_TERMINAL: cannot allocate funds on % award',
              COALESCE(award_status, 'missing');
          END IF;

          matched_role := campusos_has_research_permission(
            NEW.tenant_id, actor_uid, 'research.funding.manage', award_dept, TRUE
          );
          IF matched_role IS NULL THEN
            RAISE EXCEPTION 'RESEARCH_ACTOR_PERMISSION_DENIED: actor lacks research.funding.manage';
          END IF;

          SELECT COALESCE(SUM(al.allocated_amount), 0) INTO total_alloc
          FROM research_funding_allocations al
          WHERE al.tenant_id = NEW.tenant_id
            AND al.award_id = NEW.award_id
            AND al.id <> NEW.id;

          IF (total_alloc + NEW.allocated_amount) > award_amt THEN
            RAISE EXCEPTION
              'RESEARCH_ALLOCATION_EXCEEDS_AWARD: total allocated exceeds awarded_amount';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_research_funding_allocation_rules
          BEFORE INSERT OR UPDATE OR DELETE ON research_funding_allocations
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_research_funding_allocation_rules();
        """
    )

    # 21. research_milestones rules
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_research_milestone_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          session_uid UUID;
          actor_uid UUID;
          proj_dept UUID;
          proj_status TEXT;
          proj_pi UUID;
          proj_creator UUID;
          mem_proj UUID;
          mem_active BOOLEAN;
          is_team BOOLEAN;
          matched_role TEXT;
          is_admin_action BOOLEAN;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'RESEARCH_MILESTONE_DELETE_FORBIDDEN: milestones cannot be deleted';
          END IF;

          session_uid := NULLIF(current_setting('app.current_user_id', true), '')::uuid;
          actor_uid := CASE WHEN TG_OP = 'INSERT'
                            THEN NEW.created_by_user_id
                            ELSE NEW.updated_by_user_id END;
          IF actor_uid IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_ACTOR_REQUIRED: milestone mutation requires actor user ID';
          END IF;
          IF session_uid IS NOT NULL AND session_uid IS DISTINCT FROM actor_uid THEN
            RAISE EXCEPTION 'RESEARCH_ACTOR_MISMATCH: actor does not match session identity';
          END IF;

          IF NEW.evidence_reference_code IS NOT NULL AND (
            NEW.evidence_reference_code ~* '^(file://|[a-z]:\\\\|/etc/|/var/|/tmp/|https?://)'
            OR position('..' IN NEW.evidence_reference_code) > 0
          ) THEN
            RAISE EXCEPTION
              'RESEARCH_INVALID_EVIDENCE_REF: arbitrary paths and untrusted URLs disallowed';
          END IF;

          SELECT p.department_id, p.status, p.pi_user_id, p.created_by_user_id
            INTO proj_dept, proj_status, proj_pi, proj_creator
          FROM research_projects p
          WHERE p.tenant_id = NEW.tenant_id AND p.id = NEW.project_id
          FOR SHARE;

          IF proj_status IS NULL OR proj_status IN ('rejected', 'cancelled') THEN
            RAISE EXCEPTION
              'RESEARCH_PROJECT_TERMINAL: cannot modify milestone on terminal project';
          END IF;

          IF NEW.responsible_member_id IS NOT NULL THEN
            SELECT m.project_id, m.is_active INTO mem_proj, mem_active
            FROM research_team_members m
            WHERE m.tenant_id = NEW.tenant_id AND m.id = NEW.responsible_member_id
            FOR SHARE;
            IF mem_proj IS NULL OR mem_proj IS DISTINCT FROM NEW.project_id OR NOT mem_active THEN
              RAISE EXCEPTION
                'RESEARCH_INVALID_MILESTONE_MEMBER: responsible member must be active on project';
            END IF;
          END IF;

          IF TG_OP = 'INSERT' THEN
            IF NEW.status <> 'pending' OR NEW.submission_state <> 'not_submitted' THEN
              RAISE EXCEPTION
                'RESEARCH_MILESTONE_INITIAL_STATE: milestones must start pending / not_submitted';
            END IF;
            matched_role := campusos_has_research_permission(
              NEW.tenant_id, actor_uid, 'research.milestone.manage', proj_dept, TRUE
            );
            IF matched_role IS NULL THEN
              RAISE EXCEPTION
                'RESEARCH_ACTOR_PERMISSION_DENIED: actor lacks research.milestone.manage';
            END IF;
            RETURN NEW;
          END IF;

          IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
             OR NEW.project_id IS DISTINCT FROM OLD.project_id THEN
            RAISE EXCEPTION 'RESEARCH_IMMUTABLE_KEY: milestone identity keys are immutable';
          END IF;

          IF OLD.status IN ('completed', 'cancelled') THEN
            RAISE EXCEPTION
              'RESEARCH_MILESTONE_TERMINAL: terminal milestone % cannot be modified',
              OLD.status;
          END IF;

          is_admin_action := (
            NEW.submission_state IN ('approved', 'revision_requested')
            OR NEW.status IN ('completed', 'cancelled')
            OR NEW.title IS DISTINCT FROM OLD.title
            OR NEW.planned_due_date IS DISTINCT FROM OLD.planned_due_date
            OR NEW.responsible_member_id IS DISTINCT FROM OLD.responsible_member_id
          );

          IF is_admin_action THEN
            matched_role := campusos_has_research_permission(
              NEW.tenant_id, actor_uid, 'research.milestone.manage', proj_dept, TRUE
            );
            IF matched_role IS NULL THEN
              RAISE EXCEPTION
                'RESEARCH_ACTOR_PERMISSION_DENIED: actor lacks research.milestone.manage';
            END IF;
          ELSE
            matched_role := campusos_has_research_permission(
              NEW.tenant_id, actor_uid, 'research.milestone.manage', proj_dept, TRUE
            );
            IF matched_role IS NULL THEN
              matched_role := campusos_has_research_permission(
                NEW.tenant_id, actor_uid, 'research.milestone.submit', proj_dept, FALSE
              );
              IF matched_role IS NULL THEN
                RAISE EXCEPTION
                  'RESEARCH_ACTOR_PERMISSION_DENIED: actor lacks milestone submit permission';
              END IF;
              IF matched_role = 'faculty' THEN
                SELECT EXISTS (
                  SELECT 1 FROM research_team_members tm
                  WHERE tm.tenant_id = NEW.tenant_id
                    AND tm.project_id = NEW.project_id
                    AND tm.user_id = actor_uid
                    AND tm.is_active = true
                ) INTO is_team;
                IF actor_uid IS DISTINCT FROM proj_pi
                   AND actor_uid IS DISTINCT FROM proj_creator
                   AND NOT COALESCE(is_team, FALSE) THEN
                  RAISE EXCEPTION
                    'RESEARCH_ACTOR_PERMISSION_DENIED: faculty may only submit own milestones';
                END IF;
              END IF;
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_research_milestone_rules
          BEFORE INSERT OR UPDATE OR DELETE ON research_milestones
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_research_milestone_rules();
        """
    )

    # 22. research_publications rules
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_research_publication_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          session_uid UUID;
          actor_uid UUID;
          proj_dept UUID;
          matched_role TEXT;
          matched_role_new TEXT;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'RESEARCH_PUBLICATION_DELETE_FORBIDDEN: publications cannot be deleted';
          END IF;

          session_uid := NULLIF(current_setting('app.current_user_id', true), '')::uuid;
          actor_uid := CASE WHEN TG_OP = 'INSERT'
                            THEN NEW.created_by_user_id
                            ELSE NEW.updated_by_user_id END;
          IF actor_uid IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_ACTOR_REQUIRED: publication mutation requires actor user ID';
          END IF;
          IF session_uid IS NOT NULL AND session_uid IS DISTINCT FROM actor_uid THEN
            RAISE EXCEPTION 'RESEARCH_ACTOR_MISMATCH: actor does not match session identity';
          END IF;

          IF NEW.project_id IS NOT NULL THEN
            SELECT p.department_id INTO proj_dept
            FROM research_projects p
            WHERE p.tenant_id = NEW.tenant_id AND p.id = NEW.project_id
            FOR SHARE;
            IF proj_dept IS NULL OR proj_dept IS DISTINCT FROM NEW.department_id THEN
              RAISE EXCEPTION
                'RESEARCH_PUBLICATION_DEPT_MISMATCH: publication dept must match project';
            END IF;
          END IF;

          IF TG_OP = 'INSERT' THEN
            IF NEW.verification_status NOT IN ('unverified', 'pending_verification') THEN
              RAISE EXCEPTION
                'RESEARCH_PUBLICATION_UNVERIFIED_ON_CREATE: cannot create pre-verified output';
            END IF;
            matched_role := campusos_has_research_permission(
              NEW.tenant_id, actor_uid, 'research.publication.manage', NEW.department_id, FALSE
            );
            IF matched_role IS NULL THEN
              RAISE EXCEPTION
                'RESEARCH_ACTOR_PERMISSION_DENIED: actor lacks research.publication.manage';
            END IF;
            RETURN NEW;
          END IF;

          IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
             OR NEW.output_code IS DISTINCT FROM OLD.output_code
             OR NEW.created_by_user_id IS DISTINCT FROM OLD.created_by_user_id THEN
            RAISE EXCEPTION 'RESEARCH_IMMUTABLE_KEY: publication identity keys are immutable';
          END IF;

          IF NEW.verification_status IS DISTINCT FROM OLD.verification_status THEN
            IF NEW.verification_status IN ('verified', 'needs_revision', 'rejected') THEN
              IF NEW.verification_status = 'verified'
                 AND NEW.verified_by_user_id IS DISTINCT FROM actor_uid THEN
                RAISE EXCEPTION 'RESEARCH_ACTOR_MISMATCH: verified_by_user_id must match actor';
              END IF;
              matched_role := campusos_has_research_permission(
                NEW.tenant_id, actor_uid, 'research.publication.verify', OLD.department_id, TRUE
              );
              IF matched_role IS NULL THEN
                RAISE EXCEPTION
                  'RESEARCH_ACTOR_PERMISSION_DENIED: actor lacks research.publication.verify';
              END IF;
            ELSE
              matched_role := campusos_has_research_permission(
                NEW.tenant_id, actor_uid, 'research.publication.manage', OLD.department_id, FALSE
              );
              IF matched_role IS NULL THEN
                RAISE EXCEPTION
                  'RESEARCH_ACTOR_PERMISSION_DENIED: actor lacks research.publication.manage';
              END IF;
            END IF;
          ELSE
            IF OLD.verification_status = 'verified' THEN
              matched_role := campusos_has_research_permission(
                NEW.tenant_id, actor_uid, 'research.publication.verify', OLD.department_id, TRUE
              );
              IF matched_role IS NULL THEN
                RAISE EXCEPTION
                  'RESEARCH_PUBLICATION_LOCKED: verified output requires verify permission';
              END IF;
            END IF;
            matched_role := campusos_has_research_permission(
              NEW.tenant_id, actor_uid, 'research.publication.manage', OLD.department_id, FALSE
            );
            matched_role_new := campusos_has_research_permission(
              NEW.tenant_id, actor_uid, 'research.publication.manage', NEW.department_id, FALSE
            );
            IF matched_role IS NULL OR matched_role_new IS NULL THEN
              RAISE EXCEPTION
                'RESEARCH_ACTOR_PERMISSION_DENIED: actor lacks research.publication.manage';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_research_publication_rules
          BEFORE INSERT OR UPDATE OR DELETE ON research_publications
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_research_publication_rules();
        """
    )

    # 23. Deferred same-tx audit triggers for team members, funding, milestones, publications
    for tbl, etype, fn_name in (
        ("research_team_members", "team_member", "campusos_verify_res_team_audit"),
        ("research_funding_awards", "funding_award", "campusos_verify_res_fund_audit"),
        ("research_funding_allocations", "funding_allocation", "campusos_verify_res_alloc_audit"),
        ("research_milestones", "milestone", "campusos_verify_res_mile_audit"),
        ("research_publications", "publication", "campusos_verify_res_pub_audit"),
    ):
        op.execute(
            f"""
            CREATE OR REPLACE FUNCTION {fn_name}()
            RETURNS TRIGGER AS $$
            DECLARE
              has_audit BOOLEAN;
            BEGIN
              SELECT EXISTS (
                SELECT 1
                FROM research_audit_events e
                WHERE e.tenant_id = NEW.tenant_id
                  AND e.entity_type = '{etype}'
                  AND e.entity_id = NEW.id
                  AND e.created_txid IS NOT NULL
                  AND e.created_txid = pg_current_xact_id()
              ) INTO has_audit;
              IF NOT COALESCE(has_audit, FALSE) THEN
                RAISE EXCEPTION
                  'RESEARCH_AUDIT_REQUIRED: % mutation requires same-tx audit event',
                  '{etype}';
              END IF;
              RETURN NEW;
            END;
            $$ LANGUAGE plpgsql;
            """
        )
        op.execute(
            f"""
            CREATE CONSTRAINT TRIGGER trg_verify_{etype}_audit
              AFTER INSERT OR UPDATE ON {tbl}
              DEFERRABLE INITIALLY DEFERRED
              FOR EACH ROW
              EXECUTE FUNCTION {fn_name}();
            """
        )

    # 24. Enable & Force RLS across all 13 Research tables + least-privilege grants
    for tbl in _ALL_RESEARCH_TABLES:
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY;")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {tbl}
              USING (
                tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
              )
              WITH CHECK (
                tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
              );
            """
        )
        op.execute(f"REVOKE ALL ON TABLE {tbl} FROM PUBLIC, campusos_app;")

    for tbl in _MUTABLE_RESEARCH_TABLES:
        op.execute(f"GRANT SELECT, INSERT, UPDATE ON TABLE {tbl} TO campusos_app;")

    for tbl, _, _ in _APPEND_ONLY_RESEARCH_TABLES:
        op.execute(f"GRANT SELECT, INSERT ON TABLE {tbl} TO campusos_app;")


def downgrade() -> None:
    conn = op.get_bind()

    # Drop deferred audit triggers & functions
    for tbl, etype, fn_name in (
        ("research_publications", "publication", "campusos_verify_res_pub_audit"),
        ("research_milestones", "milestone", "campusos_verify_res_mile_audit"),
        ("research_funding_allocations", "funding_allocation", "campusos_verify_res_alloc_audit"),
        ("research_funding_awards", "funding_award", "campusos_verify_res_fund_audit"),
        ("research_team_members", "team_member", "campusos_verify_res_team_audit"),
    ):
        op.execute(f"DROP TRIGGER IF EXISTS trg_verify_{etype}_audit ON {tbl};")
        op.execute(f"DROP FUNCTION IF EXISTS {fn_name}();")

    # Drop entity rule triggers & functions
    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_research_publication_rules ON research_publications;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_research_publication_rules();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_research_milestone_rules ON research_milestones;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_research_milestone_rules();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_research_funding_allocation_rules "
        "ON research_funding_allocations;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_research_funding_allocation_rules();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_research_funding_award_rules "
        "ON research_funding_awards;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_research_funding_award_rules();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_verify_research_proposal_audit_and_history "
        "ON research_proposals;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_verify_research_proposal_audit_and_history();")

    op.execute("DROP TRIGGER IF EXISTS trg_enforce_research_proposal_rules ON research_proposals;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_research_proposal_rules();")

    op.execute("DROP TRIGGER IF EXISTS trg_enforce_research_team_rules ON research_team_members;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_research_team_rules();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_verify_research_project_audit_and_history ON research_projects;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_verify_research_project_audit_and_history();")

    op.execute("DROP TRIGGER IF EXISTS trg_enforce_research_project_rules ON research_projects;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_research_project_rules();")

    op.execute(
        "DROP FUNCTION IF EXISTS campusos_has_research_permission(UUID, UUID, TEXT, UUID, BOOLEAN);"
    )

    # Drop append-only triggers & functions
    for tbl, fn_prefix, _ in _APPEND_ONLY_RESEARCH_TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS trg_prevent_{fn_prefix}_mutation ON {tbl};")
        op.execute(f"DROP FUNCTION IF EXISTS campusos_prevent_{fn_prefix}_mutation();")
        op.execute(f"DROP TRIGGER IF EXISTS trg_set_{fn_prefix}_txid ON {tbl};")
        op.execute(f"DROP FUNCTION IF EXISTS campusos_set_{fn_prefix}_txid();")

    # Drop tables in reverse FK dependency order
    for tbl in (
        "research_audit_events",
        "research_project_status_history",
        "research_publication_authors",
        "research_publications",
        "research_milestones",
        "research_funding_allocations",
        "research_funding_awards",
        "research_proposal_reviews",
        "research_proposal_versions",
        "research_proposals",
        "research_team_members",
        "research_projects",
        "research_counters",
    ):
        op.execute(f"DROP TABLE IF EXISTS {tbl};")

    # Remove ONLY Research permission assignments and Research permission catalog rows
    research_codes = [p.code for p in RESEARCH_PERMISSION_CATALOG]
    conn.execute(
        sa.text(
            "DELETE FROM role_permissions "
            "WHERE permission_id IN ("
            "  SELECT id FROM permissions WHERE code = ANY(:codes)"
            ")"
        ),
        {"codes": research_codes},
    )
    conn.execute(
        sa.text(
            "DELETE FROM role_permissions "
            "WHERE role_id = (SELECT id FROM roles WHERE key = 'research_coordinator') "
            "  AND permission_id = (SELECT id FROM permissions WHERE code = 'audit.view')"
        )
    )
    conn.execute(
        sa.text("DELETE FROM permissions WHERE code = ANY(:codes)"),
        {"codes": research_codes},
    )
