"""Placement & Career Management foundation: schema, RLS, triggers, concurrency, and RBAC.

Revision ID: 20261227_0025
Revises: 20261227_0024
Create Date: 2026-12-27 19:15:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.modules.access.catalog import (
    PERM_BY_CODE,
    PLACEMENT_PERMISSION_CATALOG,
    PLACEMENT_ROLE_PERMISSION_MATRIX,
    ROLE_BY_KEY,
)

# revision identifiers, used by Alembic.
revision: str = "20261227_0025"
down_revision: str | Sequence[str] | None = "20261227_0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    conn = op.get_bind()

    # 1. Seed placement.* permissions and role assignments idempotently
    for perm in PLACEMENT_PERMISSION_CATALOG:
        conn.execute(
            sa.text(
                "INSERT INTO permissions (id, code, scope_category, description) "
                "VALUES (:id, :code, :scope_category, :description) "
                "ON CONFLICT (id) DO UPDATE SET "
                "code = EXCLUDED.code, "
                "scope_category = EXCLUDED.scope_category, "
                "description = EXCLUDED.description"
            ),
            {
                "id": perm.id,
                "code": perm.code,
                "scope_category": perm.scope_category,
                "description": perm.description,
            },
        )

    insert_rp = sa.text(
        "INSERT INTO role_permissions (role_id, permission_id) "
        "VALUES (:role_id, :permission_id) ON CONFLICT DO NOTHING"
    )
    seen_pairs: set[tuple[str, str]] = set()
    for role_key, perm_codes in PLACEMENT_ROLE_PERMISSION_MATRIX.items():
        role_def = ROLE_BY_KEY[role_key]
        for perm_code in perm_codes:
            perm_def = PERM_BY_CODE[perm_code]
            pair_key = (str(role_def.id), str(perm_def.id))
            if pair_key in seen_pairs:
                continue
            seen_pairs.add(pair_key)
            conn.execute(insert_rp, {"role_id": role_def.id, "permission_id": perm_def.id})

    # 2. placement_counters
    op.create_table(
        "placement_counters",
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
        sa.PrimaryKeyConstraint("id", name="pk_placement_counters"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_plc_counters_tenant", ondelete="RESTRICT"
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "counter_type",
            "period_key",
            name="uq_placement_counters_tenant_type_period",
        ),
        sa.CheckConstraint(
            "counter_type IN ("
            "'employer', 'opportunity', 'drive', 'application', 'offer', 'outcome'"
            ")",
            name="ck_plc_counters_type",
        ),
        sa.CheckConstraint("last_seq >= 0", name="ck_plc_counters_nonneg"),
    )

    # 3. placement_employers
    op.create_table(
        "placement_employers",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("employer_code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("normalized_name", sa.String(length=200), nullable=False),
        sa.Column("industry", sa.String(length=120), nullable=False),
        sa.Column("website", sa.String(length=320), nullable=True),
        sa.Column("business_email", sa.String(length=320), nullable=True),
        sa.Column("business_phone", sa.String(length=32), nullable=True),
        sa.Column("city", sa.String(length=120), nullable=True),
        sa.Column("state_region", sa.String(length=120), nullable=True),
        sa.Column("country_code", sa.String(length=8), nullable=True),
        sa.Column("address", sa.String(length=320), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "relationship_status",
            sa.String(length=32),
            nullable=False,
            server_default="active_partner",
        ),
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
        sa.PrimaryKeyConstraint("id", name="pk_placement_employers"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_plc_employers_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_plc_employers_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_plc_employers_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_plc_employers_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "employer_code", name="uq_plc_employers_tenant_code"),
        sa.CheckConstraint("char_length(btrim(name)) >= 2", name="ck_plc_employers_name_len"),
        sa.CheckConstraint(
            "char_length(btrim(normalized_name)) >= 2", name="ck_plc_employers_norm_len"
        ),
        sa.CheckConstraint(
            "relationship_status IN ("
            "'prospective', 'active_partner', 'preferred', 'on_hold', 'inactive'"
            ")",
            name="ck_plc_employers_rel_status",
        ),
        sa.CheckConstraint("status IN ('active', 'inactive')", name="ck_plc_employers_status"),
    )
    op.create_index(
        "uq_plc_employers_active_norm_name",
        "placement_employers",
        ["tenant_id", "normalized_name"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_index(
        "ix_plc_employers_tenant_status", "placement_employers", ["tenant_id", "status"]
    )

    # 4. placement_employer_contacts
    op.create_table(
        "placement_employer_contacts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("employer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("full_name", sa.String(length=160), nullable=False),
        sa.Column("designation", sa.String(length=120), nullable=True),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("normalized_email", sa.String(length=320), nullable=True),
        sa.Column("phone", sa.String(length=32), nullable=True),
        sa.Column("is_primary", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="active"),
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
        sa.PrimaryKeyConstraint("id", name="pk_placement_employer_contacts"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_plc_contacts_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "employer_id"],
            ["placement_employers.tenant_id", "placement_employers.id"],
            name="fk_plc_contacts_tenant_employer",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_plc_contacts_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_plc_contacts_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_plc_contacts_tenant_id_id"),
        sa.CheckConstraint("char_length(btrim(full_name)) >= 2", name="ck_plc_contacts_full_name"),
        sa.CheckConstraint("status IN ('active', 'inactive')", name="ck_plc_contacts_status"),
    )
    op.create_index(
        "uq_plc_contacts_active_email",
        "placement_employer_contacts",
        ["tenant_id", "employer_id", "normalized_email"],
        unique=True,
        postgresql_where=sa.text("status = 'active' AND normalized_email IS NOT NULL"),
    )
    op.create_index(
        "ix_plc_contacts_tenant_employer",
        "placement_employer_contacts",
        ["tenant_id", "employer_id"],
    )

    # 5. placement_opportunities
    op.create_table(
        "placement_opportunities",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("opportunity_code", sa.String(length=32), nullable=False),
        sa.Column("employer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("academic_year_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("opportunity_type", sa.String(length=32), nullable=False),
        sa.Column("work_mode", sa.String(length=24), nullable=False, server_default="onsite"),
        sa.Column("location", sa.String(length=160), nullable=True),
        sa.Column(
            "required_skills_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "eligible_department_ids_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "eligible_program_ids_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "eligible_cohorts_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column("min_cgpa", sa.Numeric(precision=4, scale=2), nullable=True),
        sa.Column("min_percentage_score", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("max_active_backlogs", sa.Integer(), nullable=True),
        sa.Column("compensation_amount", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("compensation_currency", sa.String(length=3), nullable=True),
        sa.Column(
            "compensation_interval",
            sa.String(length=24),
            nullable=False,
            server_default="annual",
        ),
        sa.Column("vacancy_count", sa.Integer(), nullable=True),
        sa.Column("applications_open_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("applications_close_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("criteria_version", sa.Integer(), nullable=False, server_default="1"),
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
        sa.PrimaryKeyConstraint("id", name="pk_placement_opportunities"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_plc_opps_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "employer_id"],
            ["placement_employers.tenant_id", "placement_employers.id"],
            name="fk_plc_opps_tenant_employer",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_plc_opps_tenant_year",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_plc_opps_tenant_dept",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_plc_opps_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_plc_opps_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_plc_opps_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "opportunity_code", name="uq_plc_opps_tenant_code"),
        sa.CheckConstraint("char_length(btrim(title)) >= 3", name="ck_plc_opps_title_len"),
        sa.CheckConstraint(
            "opportunity_type IN ("
            "'full_time', 'internship', 'graduate_trainee', 'apprenticeship', 'contract', 'other'"
            ")",
            name="ck_plc_opps_type",
        ),
        sa.CheckConstraint(
            "work_mode IN ('onsite', 'hybrid', 'remote')", name="ck_plc_opps_work_mode"
        ),
        sa.CheckConstraint(
            "compensation_interval IN ('annual', 'monthly', 'hourly', 'total', 'unpaid')",
            name="ck_plc_opps_comp_interval",
        ),
        sa.CheckConstraint(
            "(compensation_interval = 'unpaid' AND compensation_amount IS NULL) OR "
            "(compensation_interval <> 'unpaid' AND ("
            "compensation_amount IS NULL OR "
            "(compensation_amount >= 0 AND compensation_currency ~ '^[A-Z]{3}$')"
            "))",
            name="ck_plc_opps_comp_valid",
        ),
        sa.CheckConstraint(
            "min_cgpa IS NULL OR (min_cgpa >= 0 AND min_cgpa <= 10)",
            name="ck_plc_opps_min_cgpa",
        ),
        sa.CheckConstraint(
            "min_percentage_score IS NULL OR "
            "(min_percentage_score >= 0 AND min_percentage_score <= 100)",
            name="ck_plc_opps_min_pct",
        ),
        sa.CheckConstraint(
            "max_active_backlogs IS NULL OR max_active_backlogs >= 0",
            name="ck_plc_opps_max_backlogs",
        ),
        sa.CheckConstraint(
            "vacancy_count IS NULL OR vacancy_count >= 1", name="ck_plc_opps_vacancy_pos"
        ),
        sa.CheckConstraint(
            "applications_close_at > applications_open_at", name="ck_plc_opps_app_window"
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'open', 'closed', 'filled', 'cancelled', 'archived')",
            name="ck_plc_opps_status",
        ),
        sa.CheckConstraint("criteria_version >= 1", name="ck_plc_opps_criteria_ver"),
    )
    op.create_index("ix_plc_opps_tenant_status", "placement_opportunities", ["tenant_id", "status"])
    op.create_index(
        "ix_plc_opps_tenant_employer", "placement_opportunities", ["tenant_id", "employer_id"]
    )

    # 6. placement_drives & placement_drive_opportunities
    op.create_table(
        "placement_drives",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("drive_code", sa.String(length=32), nullable=False),
        sa.Column("employer_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("academic_year_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("application_open_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("application_close_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("drive_start_date", sa.Date(), nullable=True),
        sa.Column("drive_end_date", sa.Date(), nullable=True),
        sa.Column("instructions", sa.Text(), nullable=True),
        sa.Column(
            "participating_department_ids_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "participating_program_ids_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "eligible_cohorts_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column("min_cgpa_override", sa.Numeric(precision=4, scale=2), nullable=True),
        sa.Column("min_percentage_override", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("max_backlogs_override", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("criteria_version", sa.Integer(), nullable=False, server_default="1"),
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
        sa.PrimaryKeyConstraint("id", name="pk_placement_drives"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_plc_drives_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "employer_id"],
            ["placement_employers.tenant_id", "placement_employers.id"],
            name="fk_plc_drives_tenant_employer",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_plc_drives_tenant_year",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_plc_drives_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_plc_drives_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_plc_drives_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "drive_code", name="uq_plc_drives_tenant_code"),
        sa.CheckConstraint("char_length(btrim(name)) >= 3", name="ck_plc_drives_name_len"),
        sa.CheckConstraint(
            "application_close_at > application_open_at", name="ck_plc_drives_app_window"
        ),
        sa.CheckConstraint(
            "drive_end_date IS NULL OR drive_start_date IS NULL "
            "OR drive_end_date >= drive_start_date",
            name="ck_plc_drives_dates",
        ),
        sa.CheckConstraint(
            "min_cgpa_override IS NULL OR (min_cgpa_override >= 0 AND min_cgpa_override <= 10)",
            name="ck_plc_drives_min_cgpa",
        ),
        sa.CheckConstraint(
            "min_percentage_override IS NULL OR "
            "(min_percentage_override >= 0 AND min_percentage_override <= 100)",
            name="ck_plc_drives_min_pct",
        ),
        sa.CheckConstraint(
            "max_backlogs_override IS NULL OR max_backlogs_override >= 0",
            name="ck_plc_drives_max_backlogs",
        ),
        sa.CheckConstraint(
            "status IN ("
            "'draft', 'scheduled', 'open', 'in_progress', 'completed', 'cancelled', 'archived'"
            ")",
            name="ck_plc_drives_status",
        ),
        sa.CheckConstraint("criteria_version >= 1", name="ck_plc_drives_criteria_ver"),
    )
    op.create_index("ix_plc_drives_tenant_status", "placement_drives", ["tenant_id", "status"])

    op.create_table(
        "placement_drive_opportunities",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("drive_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("opportunity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_placement_drive_opportunities"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_plc_drv_opps_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "drive_id"],
            ["placement_drives.tenant_id", "placement_drives.id"],
            name="fk_plc_drv_opps_tenant_drive",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "opportunity_id"],
            ["placement_opportunities.tenant_id", "placement_opportunities.id"],
            name="fk_plc_drv_opps_tenant_opp",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_plc_drv_opps_created_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "drive_id",
            "opportunity_id",
            name="uq_plc_drv_opps_tenant_drive_opp",
        ),
    )

    # 7. placement_applications
    op.create_table(
        "placement_applications",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("application_number", sa.String(length=32), nullable=False),
        sa.Column("opportunity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("drive_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("program_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("eligibility_status", sa.String(length=24), nullable=False),
        sa.Column(
            "eligibility_reasons_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "evaluated_criteria_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("evaluated_criteria_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("eligibility_verified_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("eligibility_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("eligibility_verification_notes", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("student_statement", sa.Text(), nullable=True),
        sa.Column("staff_review_notes", sa.Text(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("shortlisted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("selected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_placement_applications"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_plc_apps_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "opportunity_id"],
            ["placement_opportunities.tenant_id", "placement_opportunities.id"],
            name="fk_plc_apps_tenant_opp",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "drive_id"],
            ["placement_drives.tenant_id", "placement_drives.id"],
            name="fk_plc_apps_tenant_drive",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_plc_apps_tenant_student",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_plc_apps_tenant_dept",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_plc_apps_tenant_program",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["eligibility_verified_by_user_id"],
            ["users.id"],
            name="fk_plc_apps_elig_verifier",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_plc_apps_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_plc_apps_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_plc_apps_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "id",
            "opportunity_id",
            "student_id",
            name="uq_plc_apps_tenant_ctx",
        ),
        sa.UniqueConstraint("tenant_id", "application_number", name="uq_plc_apps_tenant_number"),
        sa.CheckConstraint(
            "eligibility_status IN ('eligible', 'ineligible', 'requires_review')",
            name="ck_plc_apps_elig_status",
        ),
        sa.CheckConstraint(
            "status IN ("
            "'draft', 'submitted', 'shortlisted', 'rejected', 'selected', "
            "'offer_issued', 'offer_accepted', 'offer_declined', 'placed', 'withdrawn'"
            ")",
            name="ck_plc_apps_status",
        ),
    )
    op.create_index(
        "uq_plc_apps_no_drive_active",
        "placement_applications",
        ["tenant_id", "opportunity_id", "student_id"],
        unique=True,
        postgresql_where=sa.text("drive_id IS NULL AND status <> 'withdrawn'"),
    )
    op.create_index(
        "uq_plc_apps_with_drive_active",
        "placement_applications",
        ["tenant_id", "drive_id", "opportunity_id", "student_id"],
        unique=True,
        postgresql_where=sa.text("drive_id IS NOT NULL AND status <> 'withdrawn'"),
    )
    op.create_index(
        "ix_plc_apps_tenant_opp_status",
        "placement_applications",
        ["tenant_id", "opportunity_id", "status"],
    )
    op.create_index(
        "ix_plc_apps_tenant_student",
        "placement_applications",
        ["tenant_id", "student_id", "status"],
    )
    op.create_index(
        "ix_plc_apps_tenant_dept",
        "placement_applications",
        ["tenant_id", "department_id", "status"],
    )

    # 8. placement_application_status_history (append-only + xid8)
    op.create_table(
        "placement_application_status_history",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("application_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("from_status", sa.String(length=32), nullable=True),
        sa.Column("to_status", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_txid", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_placement_application_status_history"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_plc_app_hist_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "application_id"],
            ["placement_applications.tenant_id", "placement_applications.id"],
            name="fk_plc_app_hist_tenant_app",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_plc_app_hist_actor",
            ondelete="SET NULL",
        ),
    )
    op.execute(
        "ALTER TABLE placement_application_status_history "
        "ALTER COLUMN created_txid TYPE xid8 USING NULL::xid8, "
        "ALTER COLUMN created_txid SET DEFAULT pg_current_xact_id();"
    )
    op.create_index(
        "ix_plc_app_hist_tenant_app_created",
        "placement_application_status_history",
        ["tenant_id", "application_id", "created_at"],
    )
    op.create_index(
        "ix_plc_app_hist_tenant_app_txid",
        "placement_application_status_history",
        ["tenant_id", "application_id", "created_txid"],
    )

    # 9. placement_interview_stages & placement_interviews
    op.create_table(
        "placement_interview_stages",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("opportunity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("drive_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("stage_order", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("stage_type", sa.String(length=32), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_mandatory", sa.Boolean(), nullable=False, server_default="true"),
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
        sa.PrimaryKeyConstraint("id", name="pk_placement_interview_stages"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_plc_stages_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "opportunity_id"],
            ["placement_opportunities.tenant_id", "placement_opportunities.id"],
            name="fk_plc_stages_tenant_opp",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "drive_id"],
            ["placement_drives.tenant_id", "placement_drives.id"],
            name="fk_plc_stages_tenant_drive",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_plc_stages_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_plc_stages_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_plc_stages_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id", "id", "opportunity_id", name="uq_plc_stages_tenant_id_opp"
        ),
        sa.UniqueConstraint(
            "tenant_id", "opportunity_id", "stage_order", name="uq_plc_stages_opp_order"
        ),
        sa.CheckConstraint("stage_order >= 1", name="ck_plc_stages_order_pos"),
        sa.CheckConstraint(
            "stage_type IN ("
            "'screening', 'aptitude_test', 'technical', 'hr', 'case_study', 'panel', 'other'"
            ")",
            name="ck_plc_stages_type",
        ),
        sa.CheckConstraint("status IN ('active', 'archived')", name="ck_plc_stages_status"),
    )

    op.create_table(
        "placement_interviews",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("application_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("opportunity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("stage_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("interviewer_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("interviewer_name", sa.String(length=160), nullable=True),
        sa.Column("scheduled_start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("scheduled_end_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("mode", sa.String(length=24), nullable=False, server_default="in_person"),
        sa.Column("location_or_instructions", sa.String(length=320), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="scheduled"),
        sa.Column("outcome", sa.String(length=24), nullable=False, server_default="pending"),
        sa.Column("staff_notes", sa.Text(), nullable=True),
        sa.Column("student_instructions", sa.Text(), nullable=True),
        sa.Column("outcome_recorded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome_recorded_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_placement_interviews"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_plc_int_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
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
        sa.ForeignKeyConstraint(
            ["tenant_id", "stage_id", "opportunity_id"],
            [
                "placement_interview_stages.tenant_id",
                "placement_interview_stages.id",
                "placement_interview_stages.opportunity_id",
            ],
            name="fk_plc_int_tenant_stage_opp",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["interviewer_user_id"],
            ["users.id"],
            name="fk_plc_int_interviewer",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["outcome_recorded_by_user_id"],
            ["users.id"],
            name="fk_plc_int_recorded_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_plc_int_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_plc_int_updated_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint("scheduled_end_at > scheduled_start_at", name="ck_plc_int_time_window"),
        sa.CheckConstraint(
            "mode IN ('in_person', 'online_link', 'phone', 'panel_room', 'other')",
            name="ck_plc_int_mode",
        ),
        sa.CheckConstraint(
            "status IN ('scheduled', 'rescheduled', 'completed', 'cancelled', 'no_show')",
            name="ck_plc_int_status",
        ),
        sa.CheckConstraint(
            "outcome IN ('pending', 'passed', 'failed', 'on_hold')",
            name="ck_plc_int_outcome",
        ),
    )
    op.create_index(
        "ix_plc_int_tenant_app", "placement_interviews", ["tenant_id", "application_id"]
    )
    op.create_index(
        "ix_plc_int_tenant_student", "placement_interviews", ["tenant_id", "student_id"]
    )

    # 10. placement_offers
    op.create_table(
        "placement_offers",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("offer_number", sa.String(length=32), nullable=False),
        sa.Column("application_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("opportunity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("employer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("compensation_amount", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("compensation_currency", sa.String(length=3), nullable=True),
        sa.Column(
            "compensation_interval",
            sa.String(length=24),
            nullable=False,
            server_default="annual",
        ),
        sa.Column("offer_date", sa.Date(), nullable=False),
        sa.Column("response_deadline", sa.Date(), nullable=False),
        sa.Column("offer_terms_summary", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default="pending_student_response",
        ),
        sa.Column("student_response_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("student_response_note", sa.Text(), nullable=True),
        sa.Column("verified_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("staff_notes", sa.Text(), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_placement_offers"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_plc_offers_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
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
        sa.ForeignKeyConstraint(
            ["tenant_id", "employer_id"],
            ["placement_employers.tenant_id", "placement_employers.id"],
            name="fk_plc_offers_tenant_employer",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["verified_by_user_id"],
            ["users.id"],
            name="fk_plc_offers_verifier",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_plc_offers_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_plc_offers_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_plc_offers_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "id",
            "application_id",
            "opportunity_id",
            "employer_id",
            "student_id",
            name="uq_plc_offers_tenant_ctx",
        ),
        sa.UniqueConstraint("tenant_id", "offer_number", name="uq_plc_offers_tenant_number"),
        sa.CheckConstraint("response_deadline >= offer_date", name="ck_plc_offers_deadline_order"),
        sa.CheckConstraint(
            "compensation_interval IN ('annual', 'monthly', 'hourly', 'total', 'unpaid')",
            name="ck_plc_offers_comp_interval",
        ),
        sa.CheckConstraint(
            "(compensation_interval = 'unpaid' AND compensation_amount IS NULL) OR "
            "(compensation_interval <> 'unpaid' AND ("
            "compensation_amount IS NULL OR "
            "(compensation_amount >= 0 AND compensation_currency ~ '^[A-Z]{3}$')"
            "))",
            name="ck_plc_offers_comp_valid",
        ),
        sa.CheckConstraint(
            "status IN ("
            "'pending_student_response', 'accepted', 'declined', "
            "'withdrawn', 'expired', 'verified_placed'"
            ")",
            name="ck_plc_offers_status",
        ),
    )
    op.create_index(
        "uq_plc_offers_one_active_per_app",
        "placement_offers",
        ["tenant_id", "application_id"],
        unique=True,
        postgresql_where=sa.text(
            "status IN ('pending_student_response', 'accepted', 'verified_placed')"
        ),
    )
    op.create_index(
        "ix_plc_offers_tenant_opp_status",
        "placement_offers",
        ["tenant_id", "opportunity_id", "status"],
    )
    op.create_index(
        "ix_plc_offers_tenant_student", "placement_offers", ["tenant_id", "student_id", "status"]
    )

    # 11. placement_outcomes
    op.create_table(
        "placement_outcomes",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("outcome_number", sa.String(length=32), nullable=False),
        sa.Column("offer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("application_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("opportunity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("employer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("program_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("outcome_category", sa.String(length=32), nullable=False),
        sa.Column(
            "verification_status",
            sa.String(length=32),
            nullable=False,
            server_default="pending_verification",
        ),
        sa.Column("verified_compensation_amount", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("verified_compensation_currency", sa.String(length=3), nullable=True),
        sa.Column("joining_date", sa.Date(), nullable=True),
        sa.Column("verification_notes", sa.Text(), nullable=True),
        sa.Column("verified_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("correction_reason", sa.Text(), nullable=True),
        sa.Column("last_corrected_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("last_corrected_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_placement_outcomes"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_plc_outcomes_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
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
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_plc_outcomes_tenant_dept",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_plc_outcomes_tenant_program",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["verified_by_user_id"],
            ["users.id"],
            name="fk_plc_outcomes_verifier",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["last_corrected_by_user_id"],
            ["users.id"],
            name="fk_plc_outcomes_corrector",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_plc_outcomes_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_plc_outcomes_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "offer_id", name="uq_plc_outcomes_tenant_offer"),
        sa.UniqueConstraint("tenant_id", "outcome_number", name="uq_plc_outcomes_tenant_number"),
        sa.CheckConstraint(
            "outcome_category IN ("
            "'full_time', 'internship', 'graduate_trainee', 'apprenticeship', 'other'"
            ")",
            name="ck_plc_outcomes_category",
        ),
        sa.CheckConstraint(
            "verification_status IN ('pending_verification', 'verified', 'revoked')",
            name="ck_plc_outcomes_ver_status",
        ),
        sa.CheckConstraint(
            "verified_compensation_amount IS NULL OR "
            "(verified_compensation_amount >= 0 AND verified_compensation_currency ~ '^[A-Z]{3}$')",
            name="ck_plc_outcomes_comp_valid",
        ),
    )
    op.create_index(
        "ix_plc_outcomes_tenant_ver",
        "placement_outcomes",
        ["tenant_id", "verification_status", "department_id"],
    )
    op.create_index(
        "ix_plc_outcomes_tenant_student",
        "placement_outcomes",
        ["tenant_id", "student_id"],
    )

    # 12. placement_audit_events (append-only + xid8)
    op.create_table(
        "placement_audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("previous_value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("new_value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column("created_txid", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_placement_audit_events"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_plc_audit_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_plc_audit_actor",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "entity_type IN ("
            "'employer', 'employer_contact', 'opportunity', 'drive', 'drive_opportunity', "
            "'application', 'interview_stage', 'interview', 'offer', 'outcome'"
            ")",
            name="ck_plc_audit_entity_type",
        ),
    )
    op.execute(
        "ALTER TABLE placement_audit_events "
        "ALTER COLUMN created_txid TYPE xid8 USING NULL::xid8, "
        "ALTER COLUMN created_txid SET DEFAULT pg_current_xact_id();"
    )
    op.create_index(
        "ix_plc_audit_tenant_created",
        "placement_audit_events",
        ["tenant_id", "created_at"],
    )
    op.create_index(
        "ix_plc_audit_tenant_entity",
        "placement_audit_events",
        ["tenant_id", "entity_type", "entity_id"],
    )
    op.create_index(
        "ix_plc_audit_tenant_txid",
        "placement_audit_events",
        ["tenant_id", "entity_id", "created_txid"],
    )

    # 13. PostgreSQL Triggers & Concurrency Enforcement
    # 13a. Employers: normalize name, protect immutable keys, block DELETE
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_placement_employer_rules()
        RETURNS TRIGGER AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'PLACEMENT_DELETE_PROHIBITED: employers cannot be deleted';
          END IF;

          NEW.normalized_name := lower(regexp_replace(btrim(NEW.name), '[[:space:]]+', ' ', 'g'));
          IF TG_OP = 'UPDATE' THEN
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.employer_code IS DISTINCT FROM OLD.employer_code THEN
              RAISE EXCEPTION
                'PLACEMENT_IMMUTABLE_KEY: tenant_id and employer_code cannot be modified';
            END IF;
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_placement_employer_rules
          BEFORE INSERT OR UPDATE OR DELETE ON placement_employers
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_placement_employer_rules();
        """
    )

    # 13b. Employer contacts: normalize email, protect immutable keys, block DELETE
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_placement_contact_rules()
        RETURNS TRIGGER AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'PLACEMENT_DELETE_PROHIBITED: employer contacts cannot be deleted';
          END IF;

          NEW.normalized_email := NULLIF(lower(btrim(COALESCE(NEW.email, ''))), '');
          IF TG_OP = 'UPDATE' THEN
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.employer_id IS DISTINCT FROM OLD.employer_id THEN
              RAISE EXCEPTION
                'PLACEMENT_IMMUTABLE_KEY: contact tenant_id and employer_id are immutable';
            END IF;
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_placement_contact_rules
          BEFORE INSERT OR UPDATE OR DELETE ON placement_employer_contacts
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_placement_contact_rules();
        """
    )

    # 13c. Opportunities: status transitions, criteria_version auto-bump, vacancy floor check
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_placement_opportunity_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          emp_status TEXT;
          accepted_cnt INTEGER;
          transition_ok BOOLEAN := FALSE;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'PLACEMENT_DELETE_PROHIBITED: opportunities cannot be deleted';
          END IF;

          SELECT e.status INTO emp_status
          FROM placement_employers e
          WHERE e.tenant_id = NEW.tenant_id AND e.id = NEW.employer_id
          FOR SHARE;

          IF emp_status IS NULL THEN
            RAISE EXCEPTION 'PLACEMENT_INVALID_EMPLOYER: employer not found in tenant';
          END IF;

          IF NEW.status = 'open' AND emp_status <> 'active' THEN
            RAISE EXCEPTION
              'PLACEMENT_EMPLOYER_INACTIVE: cannot open opportunity for inactive employer';
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.opportunity_code IS DISTINCT FROM OLD.opportunity_code
               OR NEW.employer_id IS DISTINCT FROM OLD.employer_id THEN
              RAISE EXCEPTION
                'PLACEMENT_IMMUTABLE_KEY: tenant_id, code, and employer_id are immutable';
            END IF;

            IF NEW.status IS DISTINCT FROM OLD.status THEN
              transition_ok := CASE OLD.status
                WHEN 'draft' THEN NEW.status IN ('open', 'cancelled', 'archived')
                WHEN 'open' THEN NEW.status IN ('closed', 'filled', 'cancelled')
                WHEN 'closed' THEN NEW.status IN ('open', 'filled', 'archived')
                WHEN 'filled' THEN NEW.status IN ('closed', 'archived')
                WHEN 'cancelled' THEN NEW.status IN ('archived')
                WHEN 'archived' THEN FALSE
                ELSE FALSE
              END;
              IF NOT COALESCE(transition_ok, FALSE) THEN
                RAISE EXCEPTION
                  'PLACEMENT_INVALID_OPPORTUNITY_TRANSITION: cannot transition from % to %',
                  OLD.status,
                  NEW.status;
              END IF;
            END IF;

            IF NEW.vacancy_count IS NOT NULL THEN
              SELECT count(*) INTO accepted_cnt
              FROM placement_offers o
              WHERE o.tenant_id = NEW.tenant_id
                AND o.opportunity_id = NEW.id
                AND o.status IN ('accepted', 'verified_placed');
              IF accepted_cnt > NEW.vacancy_count THEN
                RAISE EXCEPTION
                  'PLACEMENT_VACANCY_LIMIT_REACHED: vacancy_count (%) below % accepted offers',
                  NEW.vacancy_count,
                  accepted_cnt;
              END IF;
            END IF;

            IF (
              NEW.eligible_department_ids_json IS DISTINCT FROM OLD.eligible_department_ids_json
              OR NEW.eligible_program_ids_json IS DISTINCT FROM OLD.eligible_program_ids_json
              OR NEW.eligible_cohorts_json IS DISTINCT FROM OLD.eligible_cohorts_json
              OR NEW.min_cgpa IS DISTINCT FROM OLD.min_cgpa
              OR NEW.min_percentage_score IS DISTINCT FROM OLD.min_percentage_score
              OR NEW.max_active_backlogs IS DISTINCT FROM OLD.max_active_backlogs
              OR NEW.department_id IS DISTINCT FROM OLD.department_id
            ) THEN
              NEW.criteria_version := GREATEST(OLD.criteria_version + 1, NEW.criteria_version);
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_placement_opportunity_rules
          BEFORE INSERT OR UPDATE OR DELETE ON placement_opportunities
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_placement_opportunity_rules();
        """
    )

    # 13d. Drives & Drive-Opportunities: transitions, criteria_version auto-bump, employer match
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_placement_drive_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          emp_status TEXT;
          transition_ok BOOLEAN := FALSE;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'PLACEMENT_DELETE_PROHIBITED: placement drives cannot be deleted';
          END IF;

          IF NEW.employer_id IS NOT NULL THEN
            SELECT e.status INTO emp_status
            FROM placement_employers e
            WHERE e.tenant_id = NEW.tenant_id AND e.id = NEW.employer_id
            FOR SHARE;
            IF NEW.status IN ('scheduled', 'open', 'in_progress') AND emp_status <> 'active' THEN
              RAISE EXCEPTION
                'PLACEMENT_EMPLOYER_INACTIVE: cannot open drive for inactive employer';
            END IF;
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.drive_code IS DISTINCT FROM OLD.drive_code
               OR NEW.employer_id IS DISTINCT FROM OLD.employer_id THEN
              RAISE EXCEPTION
                'PLACEMENT_IMMUTABLE_KEY: drive tenant_id, code, and employer_id are immutable';
            END IF;

            IF NEW.status IS DISTINCT FROM OLD.status THEN
              transition_ok := CASE OLD.status
                WHEN 'draft' THEN NEW.status IN ('scheduled', 'open', 'cancelled', 'archived')
                WHEN 'scheduled' THEN NEW.status IN ('open', 'cancelled', 'archived')
                WHEN 'open' THEN NEW.status IN ('in_progress', 'completed', 'cancelled')
                WHEN 'in_progress' THEN NEW.status IN ('completed', 'cancelled')
                WHEN 'completed' THEN NEW.status IN ('archived')
                WHEN 'cancelled' THEN NEW.status IN ('archived')
                WHEN 'archived' THEN FALSE
                ELSE FALSE
              END;
              IF NOT COALESCE(transition_ok, FALSE) THEN
                RAISE EXCEPTION
                  'PLACEMENT_INVALID_DRIVE_TRANSITION: cannot transition from % to %',
                  OLD.status,
                  NEW.status;
              END IF;
            END IF;

            IF (
              NEW.participating_department_ids_json
                IS DISTINCT FROM OLD.participating_department_ids_json
              OR NEW.participating_program_ids_json
                IS DISTINCT FROM OLD.participating_program_ids_json
              OR NEW.eligible_cohorts_json IS DISTINCT FROM OLD.eligible_cohorts_json
              OR NEW.min_cgpa_override IS DISTINCT FROM OLD.min_cgpa_override
              OR NEW.min_percentage_override IS DISTINCT FROM OLD.min_percentage_override
              OR NEW.max_backlogs_override IS DISTINCT FROM OLD.max_backlogs_override
            ) THEN
              NEW.criteria_version := GREATEST(OLD.criteria_version + 1, NEW.criteria_version);
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_placement_drive_rules
          BEFORE INSERT OR UPDATE OR DELETE ON placement_drives
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_placement_drive_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_drive_opportunity_link()
        RETURNS TRIGGER AS $$
        DECLARE
          drv_emp UUID;
          opp_emp UUID;
        BEGIN
          SELECT employer_id INTO drv_emp
          FROM placement_drives
          WHERE tenant_id = NEW.tenant_id AND id = NEW.drive_id;

          SELECT employer_id INTO opp_emp
          FROM placement_opportunities
          WHERE tenant_id = NEW.tenant_id AND id = NEW.opportunity_id;

          IF drv_emp IS NOT NULL AND opp_emp IS DISTINCT FROM drv_emp THEN
            RAISE EXCEPTION
              'PLACEMENT_DRIVE_EMPLOYER_MISMATCH: opportunity employer differs from drive';
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_drive_opportunity_link
          BEFORE INSERT OR UPDATE ON placement_drive_opportunities
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_drive_opportunity_link();
        """
    )

    # 13e. Applications: lifecycle, eligibility gate, window gate, immutable keys, deferred history
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_placement_application_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          opp_status TEXT;
          opp_open TIMESTAMPTZ;
          opp_close TIMESTAMPTZ;
          drv_status TEXT;
          drv_open TIMESTAMPTZ;
          drv_close TIMESTAMPTZ;
          drv_linked BOOLEAN;
          transition_ok BOOLEAN := FALSE;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'PLACEMENT_DELETE_PROHIBITED: applications cannot be deleted';
          END IF;

          IF NEW.drive_id IS NOT NULL THEN
            SELECT EXISTS (
              SELECT 1 FROM placement_drive_opportunities pdo
              WHERE pdo.tenant_id = NEW.tenant_id
                AND pdo.drive_id = NEW.drive_id
                AND pdo.opportunity_id = NEW.opportunity_id
            ) INTO drv_linked;
            IF NOT COALESCE(drv_linked, FALSE) THEN
              RAISE EXCEPTION
                'PLACEMENT_DRIVE_OPPORTUNITY_NOT_LINKED: opportunity is not part of drive';
            END IF;
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.application_number IS DISTINCT FROM OLD.application_number
               OR NEW.opportunity_id IS DISTINCT FROM OLD.opportunity_id
               OR NEW.drive_id IS DISTINCT FROM OLD.drive_id
               OR NEW.student_id IS DISTINCT FROM OLD.student_id THEN
              RAISE EXCEPTION
                'PLACEMENT_IMMUTABLE_KEY: application identity fields are immutable';
            END IF;

            IF NEW.status IS DISTINCT FROM OLD.status THEN
              transition_ok := CASE OLD.status
                WHEN 'draft' THEN NEW.status IN ('submitted', 'withdrawn')
                WHEN 'submitted' THEN NEW.status IN ('shortlisted', 'rejected', 'withdrawn')
                WHEN 'shortlisted' THEN NEW.status IN ('selected', 'rejected', 'withdrawn')
                WHEN 'selected' THEN NEW.status IN ('offer_issued', 'rejected')
                WHEN 'offer_issued' THEN NEW.status IN (
                  'offer_accepted', 'offer_declined', 'rejected'
                )
                WHEN 'offer_accepted' THEN NEW.status IN ('placed', 'offer_declined')
                ELSE FALSE
              END;
              IF NOT COALESCE(transition_ok, FALSE) THEN
                RAISE EXCEPTION
                  'PLACEMENT_INVALID_APPLICATION_TRANSITION: cannot move from % to %',
                  OLD.status,
                  NEW.status;
              END IF;
            END IF;
          END IF;

          IF NEW.eligibility_status = 'ineligible' AND NEW.status IN (
            'submitted', 'shortlisted', 'selected', 'offer_issued', 'offer_accepted', 'placed'
          ) THEN
            RAISE EXCEPTION
              'PLACEMENT_STUDENT_INELIGIBLE: ineligible application cannot advance past draft';
          END IF;

          -- Enforce open window on direct or draft->submitted transition
          IF (TG_OP = 'INSERT' AND NEW.status = 'submitted')
             OR (TG_OP = 'UPDATE' AND OLD.status = 'draft' AND NEW.status = 'submitted') THEN
            SELECT o.status, o.applications_open_at, o.applications_close_at
            INTO opp_status, opp_open, opp_close
            FROM placement_opportunities o
            WHERE o.tenant_id = NEW.tenant_id AND o.id = NEW.opportunity_id
            FOR SHARE;

            IF opp_status <> 'open' THEN
              RAISE EXCEPTION
                'PLACEMENT_OPPORTUNITY_NOT_OPEN: opportunity status is %', opp_status;
            END IF;
            IF now() < opp_open OR now() > opp_close THEN
              RAISE EXCEPTION
                'PLACEMENT_APPLICATION_WINDOW_CLOSED: outside opportunity application window';
            END IF;

            IF NEW.drive_id IS NOT NULL THEN
              SELECT d.status, d.application_open_at, d.application_close_at
              INTO drv_status, drv_open, drv_close
              FROM placement_drives d
              WHERE d.tenant_id = NEW.tenant_id AND d.id = NEW.drive_id
              FOR SHARE;

              IF drv_status <> 'open' THEN
                RAISE EXCEPTION
                  'PLACEMENT_DRIVE_NOT_OPEN: drive status is %', drv_status;
              END IF;
              IF now() < drv_open OR now() > drv_close THEN
                RAISE EXCEPTION
                  'PLACEMENT_APPLICATION_WINDOW_CLOSED: outside drive application window';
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
        CREATE TRIGGER trg_enforce_placement_application_rules
          BEFORE INSERT OR UPDATE OR DELETE ON placement_applications
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_placement_application_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_set_placement_history_created_txid()
        RETURNS TRIGGER AS $$
        BEGIN
          NEW.created_txid := pg_current_xact_id();
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_set_placement_history_created_txid
          BEFORE INSERT ON placement_application_status_history
          FOR EACH ROW
          EXECUTE FUNCTION campusos_set_placement_history_created_txid();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_prevent_placement_history_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
          RAISE EXCEPTION
            'PLACEMENT_HISTORY_APPEND_ONLY: application history cannot be updated or deleted';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_prevent_placement_history_mutation
          BEFORE UPDATE OR DELETE ON placement_application_status_history
          FOR EACH ROW
          EXECUTE FUNCTION campusos_prevent_placement_history_mutation();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_placement_app_history()
        RETURNS TRIGGER AS $$
        DECLARE
          has_hist BOOLEAN;
        BEGIN
          IF TG_OP = 'UPDATE' AND OLD.status IS NOT DISTINCT FROM NEW.status THEN
            RETURN NEW;
          END IF;

          SELECT EXISTS (
            SELECT 1
            FROM placement_application_status_history h
            WHERE h.tenant_id = NEW.tenant_id
              AND h.application_id = NEW.id
              AND h.created_txid IS NOT NULL
              AND h.created_txid = pg_current_xact_id()
              AND h.to_status = NEW.status
              AND (
                (TG_OP = 'INSERT' AND h.from_status IS NULL)
                OR (TG_OP = 'UPDATE' AND h.from_status = OLD.status)
              )
          ) INTO has_hist;

          IF NOT COALESCE(has_hist, FALSE) THEN
            RAISE EXCEPTION
              'PLACEMENT_HISTORY_REQUIRED: application status change requires same-tx history';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_verify_placement_app_history
          AFTER INSERT OR UPDATE OF status ON placement_applications
          DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW
          EXECUTE FUNCTION campusos_verify_placement_app_history();
        """
    )

    # 13f. Interviews: only on eligible active reviewed applications (not draft/withdrawn/rejected)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_placement_interview_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          app_status TEXT;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'PLACEMENT_DELETE_PROHIBITED: interviews cannot be deleted';
          END IF;

          SELECT status INTO app_status
          FROM placement_applications
          WHERE tenant_id = NEW.tenant_id AND id = NEW.application_id
          FOR SHARE;

          IF TG_OP = 'INSERT' AND app_status IN ('draft', 'withdrawn', 'rejected') THEN
            RAISE EXCEPTION
              'PLACEMENT_INTERVIEW_INVALID_APP_STATE: application status % cannot host interviews',
              app_status;
          END IF;
          IF TG_OP = 'UPDATE' THEN
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.application_id IS DISTINCT FROM OLD.application_id
               OR NEW.opportunity_id IS DISTINCT FROM OLD.opportunity_id
               OR NEW.student_id IS DISTINCT FROM OLD.student_id THEN
              RAISE EXCEPTION
                'PLACEMENT_IMMUTABLE_KEY: interview application context is immutable';
            END IF;
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_placement_interview_rules
          BEFORE INSERT OR UPDATE OR DELETE ON placement_interviews
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_placement_interview_rules();
        """
    )

    # 13g. Offers: employer match, transitions, deadline check, FOR UPDATE vacancy limit
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_placement_offer_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          opp_emp UUID;
          opp_vacancy INTEGER;
          app_status TEXT;
          used_cnt INTEGER;
          transition_ok BOOLEAN := FALSE;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'PLACEMENT_DELETE_PROHIBITED: offers cannot be deleted';
          END IF;

          -- Lock opportunity row deterministically BEFORE reading offer counts
          SELECT employer_id, vacancy_count INTO opp_emp, opp_vacancy
          FROM placement_opportunities
          WHERE tenant_id = NEW.tenant_id AND id = NEW.opportunity_id
          FOR UPDATE;

          IF opp_emp IS DISTINCT FROM NEW.employer_id THEN
            RAISE EXCEPTION
              'PLACEMENT_OFFER_EMPLOYER_MISMATCH: offer employer does not match opportunity';
          END IF;

          SELECT status INTO app_status
          FROM placement_applications
          WHERE tenant_id = NEW.tenant_id AND id = NEW.application_id
          FOR SHARE;

          IF TG_OP = 'INSERT' THEN
            IF app_status NOT IN ('selected', 'offer_issued') THEN
              RAISE EXCEPTION
                'PLACEMENT_OFFER_REQUIRES_SELECTED: application must be selected before offer';
            END IF;
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.offer_number IS DISTINCT FROM OLD.offer_number
               OR NEW.application_id IS DISTINCT FROM OLD.application_id
               OR NEW.opportunity_id IS DISTINCT FROM OLD.opportunity_id
               OR NEW.employer_id IS DISTINCT FROM OLD.employer_id
               OR NEW.student_id IS DISTINCT FROM OLD.student_id THEN
              RAISE EXCEPTION 'PLACEMENT_IMMUTABLE_KEY: offer identity keys are immutable';
            END IF;

            IF NEW.status IS DISTINCT FROM OLD.status THEN
              transition_ok := CASE OLD.status
                WHEN 'pending_student_response' THEN NEW.status IN (
                  'accepted', 'declined', 'withdrawn', 'expired'
                )
                WHEN 'accepted' THEN NEW.status IN ('verified_placed', 'withdrawn')
                ELSE FALSE
              END;
              IF NOT COALESCE(transition_ok, FALSE) THEN
                RAISE EXCEPTION
                  'PLACEMENT_INVALID_OFFER_TRANSITION: cannot move offer from % to %',
                  OLD.status,
                  NEW.status;
              END IF;
            END IF;

            IF OLD.status = 'pending_student_response' AND NEW.status = 'accepted' THEN
              IF CURRENT_DATE > NEW.response_deadline THEN
                RAISE EXCEPTION
                  'PLACEMENT_OFFER_DEADLINE_PASSED: cannot accept offer past response deadline';
              END IF;
            END IF;
          END IF;

          IF NEW.status IN ('accepted', 'verified_placed') AND opp_vacancy IS NOT NULL THEN
            SELECT count(*) INTO used_cnt
            FROM placement_offers o
            WHERE o.tenant_id = NEW.tenant_id
              AND o.opportunity_id = NEW.opportunity_id
              AND o.status IN ('accepted', 'verified_placed')
              AND o.id <> NEW.id;
            IF used_cnt >= opp_vacancy THEN
              RAISE EXCEPTION
                'PLACEMENT_VACANCY_LIMIT_REACHED: opportunity vacancy limit (%) reached',
                opp_vacancy;
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_placement_offer_rules
          BEFORE INSERT OR UPDATE OR DELETE ON placement_offers
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_placement_offer_rules();
        """
    )

    # 13h. Outcomes: verified offer requirement, correction reason guard, deferred audit check
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_placement_outcome_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          off_status TEXT;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'PLACEMENT_DELETE_PROHIBITED: placement outcomes cannot be deleted';
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.outcome_number IS DISTINCT FROM OLD.outcome_number
               OR NEW.offer_id IS DISTINCT FROM OLD.offer_id
               OR NEW.application_id IS DISTINCT FROM OLD.application_id
               OR NEW.opportunity_id IS DISTINCT FROM OLD.opportunity_id
               OR NEW.employer_id IS DISTINCT FROM OLD.employer_id
               OR NEW.student_id IS DISTINCT FROM OLD.student_id THEN
              RAISE EXCEPTION 'PLACEMENT_IMMUTABLE_KEY: outcome identity keys are immutable';
            END IF;
          END IF;

          IF NEW.verification_status = 'verified' THEN
            SELECT status INTO off_status
            FROM placement_offers
            WHERE tenant_id = NEW.tenant_id AND id = NEW.offer_id
            FOR SHARE;

            IF off_status NOT IN ('accepted', 'verified_placed') THEN
              RAISE EXCEPTION
                'PLACEMENT_OUTCOME_REQUIRES_ACCEPTED_OFFER: offer must be accepted first';
            END IF;
            IF NEW.verified_by_user_id IS NULL OR NEW.verified_at IS NULL THEN
              RAISE EXCEPTION
                'PLACEMENT_OUTCOME_VERIFIER_REQUIRED: verified outcome needs verifier metadata';
            END IF;
          END IF;

          IF TG_OP = 'UPDATE' AND OLD.verification_status = 'verified' THEN
            IF char_length(btrim(COALESCE(NEW.correction_reason, ''))) < 3
               OR NEW.last_corrected_by_user_id IS NULL
               OR NEW.last_corrected_at IS NULL THEN
              RAISE EXCEPTION
                'PLACEMENT_OUTCOME_CORRECTION_REASON_REQUIRED: correction reason is mandatory';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_placement_outcome_rules
          BEFORE INSERT OR UPDATE OR DELETE ON placement_outcomes
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_placement_outcome_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_placement_outcome_audit()
        RETURNS TRIGGER AS $$
        DECLARE
          has_audit BOOLEAN;
        BEGIN
          IF NEW.verification_status IN ('verified', 'revoked') THEN
            SELECT EXISTS (
              SELECT 1
              FROM placement_audit_events e
              WHERE e.tenant_id = NEW.tenant_id
                AND e.entity_type = 'outcome'
                AND e.entity_id = NEW.id
                AND e.created_txid IS NOT NULL
                AND e.created_txid = pg_current_xact_id()
            ) INTO has_audit;
            IF NOT COALESCE(has_audit, FALSE) THEN
              RAISE EXCEPTION
                'PLACEMENT_OUTCOME_AUDIT_REQUIRED: outcome verification/correction requires audit';
            END IF;
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_verify_placement_outcome_audit
          AFTER INSERT OR UPDATE ON placement_outcomes
          DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW
          EXECUTE FUNCTION campusos_verify_placement_outcome_audit();
        """
    )

    # 13i. Audit events: forced xid8 and append-only protection
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_set_placement_audit_created_txid()
        RETURNS TRIGGER AS $$
        BEGIN
          NEW.created_txid := pg_current_xact_id();
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_set_placement_audit_created_txid
          BEFORE INSERT ON placement_audit_events
          FOR EACH ROW
          EXECUTE FUNCTION campusos_set_placement_audit_created_txid();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_prevent_placement_audit_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
          RAISE EXCEPTION
            'PLACEMENT_AUDIT_APPEND_ONLY: placement audit events cannot be updated or deleted';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_prevent_placement_audit_mutation
          BEFORE UPDATE OR DELETE ON placement_audit_events
          FOR EACH ROW
          EXECUTE FUNCTION campusos_prevent_placement_audit_mutation();
        """
    )

    # 14. ENABLE + FORCE ROW LEVEL SECURITY across all 12 placement tables
    plc_tables = (
        "placement_counters",
        "placement_employers",
        "placement_employer_contacts",
        "placement_opportunities",
        "placement_drives",
        "placement_drive_opportunities",
        "placement_applications",
        "placement_application_status_history",
        "placement_interview_stages",
        "placement_interviews",
        "placement_offers",
        "placement_outcomes",
        "placement_audit_events",
    )
    for tbl in plc_tables:
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY;")
        op.execute(
            f"""
            CREATE POLICY tenant_allow_app_{tbl} ON {tbl}
              AS PERMISSIVE
              FOR ALL
              TO PUBLIC
              USING (true)
              WITH CHECK (true);
            """
        )
        op.execute(
            f"""
            CREATE POLICY tenant_isolation_{tbl} ON {tbl}
              AS RESTRICTIVE
              FOR ALL
              TO PUBLIC
              USING (
                tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
              )
              WITH CHECK (
                tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
              );
            """
        )

    # 15. Least-privilege grants for campusos_app (no DELETE; append-only history & audit)
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'campusos_app') THEN
            REVOKE ALL ON TABLE
              placement_counters,
              placement_employers,
              placement_employer_contacts,
              placement_opportunities,
              placement_drives,
              placement_drive_opportunities,
              placement_applications,
              placement_application_status_history,
              placement_interview_stages,
              placement_interviews,
              placement_offers,
              placement_outcomes,
              placement_audit_events
            FROM campusos_app;

            GRANT SELECT, INSERT, UPDATE ON TABLE
              placement_counters,
              placement_employers,
              placement_employer_contacts,
              placement_opportunities,
              placement_drives,
              placement_drive_opportunities,
              placement_applications,
              placement_interview_stages,
              placement_interviews,
              placement_offers,
              placement_outcomes
            TO campusos_app;

            GRANT SELECT, INSERT ON TABLE
              placement_application_status_history,
              placement_audit_events
            TO campusos_app;
          END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_prevent_placement_audit_mutation ON placement_audit_events;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_prevent_placement_audit_mutation();")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_set_placement_audit_created_txid ON placement_audit_events;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_set_placement_audit_created_txid();")

    op.execute("DROP TRIGGER IF EXISTS trg_verify_placement_outcome_audit ON placement_outcomes;")
    op.execute("DROP FUNCTION IF EXISTS campusos_verify_placement_outcome_audit();")
    op.execute("DROP TRIGGER IF EXISTS trg_enforce_placement_outcome_rules ON placement_outcomes;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_placement_outcome_rules();")

    op.execute("DROP TRIGGER IF EXISTS trg_enforce_placement_offer_rules ON placement_offers;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_placement_offer_rules();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_placement_interview_rules ON placement_interviews;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_placement_interview_rules();")

    op.execute("DROP TRIGGER IF EXISTS trg_verify_placement_app_history ON placement_applications;")
    op.execute("DROP FUNCTION IF EXISTS campusos_verify_placement_app_history();")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_prevent_placement_history_mutation "
        "ON placement_application_status_history;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_prevent_placement_history_mutation();")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_set_placement_history_created_txid "
        "ON placement_application_status_history;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_set_placement_history_created_txid();")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_placement_application_rules ON placement_applications;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_placement_application_rules();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_drive_opportunity_link "
        "ON placement_drive_opportunities;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_drive_opportunity_link();")
    op.execute("DROP TRIGGER IF EXISTS trg_enforce_placement_drive_rules ON placement_drives;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_placement_drive_rules();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_placement_opportunity_rules ON placement_opportunities;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_placement_opportunity_rules();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_placement_contact_rules ON placement_employer_contacts;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_placement_contact_rules();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_placement_employer_rules ON placement_employers;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_placement_employer_rules();")

    plc_tables_rev = (
        "placement_audit_events",
        "placement_outcomes",
        "placement_offers",
        "placement_interviews",
        "placement_interview_stages",
        "placement_application_status_history",
        "placement_applications",
        "placement_drive_opportunities",
        "placement_drives",
        "placement_opportunities",
        "placement_employer_contacts",
        "placement_employers",
        "placement_counters",
    )
    for tbl in plc_tables_rev:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{tbl} ON {tbl};")
        op.execute(f"DROP POLICY IF EXISTS tenant_allow_app_{tbl} ON {tbl};")
        op.drop_table(tbl)

    conn = op.get_bind()
    plc_perm_ids = [p.id for p in PLACEMENT_PERMISSION_CATALOG]
    conn.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_id = ANY(:ids)"),
        {"ids": plc_perm_ids},
    )
    conn.execute(
        sa.text("DELETE FROM permissions WHERE id = ANY(:ids)"),
        {"ids": plc_perm_ids},
    )
