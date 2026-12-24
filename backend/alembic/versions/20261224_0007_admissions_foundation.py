"""Add admissions foundation tables, RLS policies, grants, and admissions RBAC permissions.

Revision ID: 20261224_0007
Revises: 20261224_0006
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.modules.access.catalog import (
    ADMISSIONS_PERMISSION_CATALOG,
    ADMISSIONS_ROLE_PERMISSION_MATRIX,
    PERM_BY_CODE,
    ROLE_BY_KEY,
)

revision: str = "20261224_0007"
down_revision: str | Sequence[str] | None = "20261224_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Seed admissions RBAC permissions and baseline role mappings
    permissions_table = sa.table(
        "permissions",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("code", sa.String),
        sa.column("scope_category", sa.String),
        sa.column("description", sa.Text),
    )
    role_permissions_table = sa.table(
        "role_permissions",
        sa.column("role_id", postgresql.UUID(as_uuid=True)),
        sa.column("permission_id", postgresql.UUID(as_uuid=True)),
    )

    op.bulk_insert(
        permissions_table,
        [
            {
                "id": p.id,
                "code": p.code,
                "scope_category": p.scope_category,
                "description": p.description,
            }
            for p in ADMISSIONS_PERMISSION_CATALOG
        ],
    )
    rp_rows = []
    for role_key, perm_codes in ADMISSIONS_ROLE_PERMISSION_MATRIX.items():
        role_def = ROLE_BY_KEY[role_key]
        for perm_code in perm_codes:
            perm_def = PERM_BY_CODE[perm_code]
            rp_rows.append({"role_id": role_def.id, "permission_id": perm_def.id})
    op.bulk_insert(role_permissions_table, rp_rows)

    # 2. admission_cycles
    op.create_table(
        "admission_cycles",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("academic_year_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("admin_notes", sa.Text(), nullable=True),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("application_open_date", sa.Date(), nullable=False),
        sa.Column("application_close_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "form_schema",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{\"fields\": []}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "application_seq",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("start_date < end_date", name="ck_admission_cycles_cycle_date_order"),
        sa.CheckConstraint(
            "application_open_date <= application_close_date",
            name="ck_admission_cycles_app_window_order",
        ),
        sa.CheckConstraint(
            "application_open_date >= start_date AND application_close_date <= end_date",
            name="ck_admission_cycles_app_window_within_cycle",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'scheduled', 'open', 'closed', 'archived')",
            name="ck_admission_cycles_status_valid",
        ),
        sa.CheckConstraint(
            "application_seq >= 0",
            name="ck_admission_cycles_application_seq_nonneg",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_admission_cycles_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_admission_cycles_tenant_year",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_admission_cycles_created_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_admission_cycles_updated_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_admission_cycles"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_admission_cycles_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_admission_cycles_tenant_code"),
    )
    op.create_index(
        "ix_admission_cycles_tenant_status",
        "admission_cycles",
        ["tenant_id", "status"],
        unique=False,
    )

    # 3. admission_cycle_programs
    op.create_table(
        "admission_cycle_programs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("cycle_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("program_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("intake_capacity", sa.Integer(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.CheckConstraint(
            "intake_capacity IS NULL OR intake_capacity > 0",
            name="ck_cycle_programs_capacity_positive",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_admission_cycle_programs_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "cycle_id"],
            ["admission_cycles.tenant_id", "admission_cycles.id"],
            name="fk_cycle_programs_tenant_cycle",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_cycle_programs_tenant_program",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_cycle_programs_created_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_admission_cycle_programs"),
        sa.UniqueConstraint(
            "tenant_id",
            "cycle_id",
            "program_id",
            name="uq_cycle_programs_tenant_cycle_program",
        ),
    )
    op.create_index(
        "ix_cycle_programs_tenant_cycle",
        "admission_cycle_programs",
        ["tenant_id", "cycle_id"],
        unique=False,
    )

    # 4. applicants
    op.create_table(
        "applicants",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("full_name", sa.String(length=200), nullable=False),
        sa.Column("normalized_email", sa.String(length=320), nullable=False),
        sa.Column("phone_number", sa.String(length=32), nullable=True),
        sa.Column("date_of_birth", sa.Date(), nullable=True),
        sa.Column("contact_address", sa.String(length=500), nullable=True),
        sa.Column("city", sa.String(length=120), nullable=True),
        sa.Column("state", sa.String(length=120), nullable=True),
        sa.Column("country_code", sa.String(length=2), nullable=True),
        sa.Column("guardian_name", sa.String(length=200), nullable=True),
        sa.Column("guardian_phone", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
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
        sa.CheckConstraint(
            "status IN ('active', 'inactive', 'archived')",
            name="ck_applicants_status_valid",
        ),
        sa.CheckConstraint(
            "country_code IS NULL OR char_length(country_code) = 2",
            name="ck_applicants_country_code_iso2",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_applicants_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_applicants_created_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_applicants_updated_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_applicants"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_applicants_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "normalized_email", name="uq_applicants_tenant_email"),
    )
    op.create_index(
        "ix_applicants_tenant_status",
        "applicants",
        ["tenant_id", "status"],
        unique=False,
    )

    # 5. applications
    op.create_table(
        "applications",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("cycle_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("applicant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("program_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("application_number", sa.String(length=64), nullable=False),
        sa.Column(
            "submitted_data",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submitted_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("review_notes", sa.Text(), nullable=True),
        sa.Column("decision_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decision_notes", sa.Text(), nullable=True),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("withdrawn_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("withdrawal_reason", sa.Text(), nullable=True),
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
        sa.CheckConstraint(
            "status IN ('draft', 'submitted', 'under_review', 'approved', 'rejected', 'withdrawn')",
            name="ck_applications_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_applications_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "cycle_id"],
            ["admission_cycles.tenant_id", "admission_cycles.id"],
            name="fk_applications_tenant_cycle",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "applicant_id"],
            ["applicants.tenant_id", "applicants.id"],
            name="fk_applications_tenant_applicant",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_applications_tenant_program",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "cycle_id", "program_id"],
            [
                "admission_cycle_programs.tenant_id",
                "admission_cycle_programs.cycle_id",
                "admission_cycle_programs.program_id",
            ],
            name="fk_applications_tenant_cycle_program",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["submitted_by_user_id"],
            ["users.id"],
            name="fk_applications_submitted_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by_user_id"],
            ["users.id"],
            name="fk_applications_reviewed_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["decision_by_user_id"],
            ["users.id"],
            name="fk_applications_decision_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["withdrawn_by_user_id"],
            ["users.id"],
            name="fk_applications_withdrawn_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_applications_created_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_applications_updated_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_applications"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_applications_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "application_number",
            name="uq_applications_tenant_number",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "cycle_id",
            "applicant_id",
            "program_id",
            name="uq_applications_cycle_applicant_program",
        ),
    )
    op.create_index(
        "ix_applications_tenant_cycle_status",
        "applications",
        ["tenant_id", "cycle_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_applications_tenant_program",
        "applications",
        ["tenant_id", "program_id"],
        unique=False,
    )

    # 6. application_status_history (append-only status transition audit log)
    op.create_table(
        "application_status_history",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("application_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("from_status", sa.String(length=32), nullable=True),
        sa.Column("to_status", sa.String(length=32), nullable=False),
        sa.Column("changed_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "from_status IS NULL OR from_status IN "
            "('draft', 'submitted', 'under_review', 'approved', 'rejected', 'withdrawn')",
            name="ck_app_status_history_from_status_valid",
        ),
        sa.CheckConstraint(
            "to_status IN "
            "('draft', 'submitted', 'under_review', 'approved', 'rejected', 'withdrawn')",
            name="ck_app_status_history_to_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_app_status_history_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "application_id"],
            ["applications.tenant_id", "applications.id"],
            name="fk_app_status_history_tenant_application",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["changed_by_user_id"],
            ["users.id"],
            name="fk_app_status_history_changed_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_application_status_history"),
    )
    op.create_index(
        "ix_app_status_history_tenant_app_created",
        "application_status_history",
        ["tenant_id", "application_id", "created_at"],
        unique=False,
    )

    # 7. Enable & FORCE PostgreSQL Row-Level Security on all 5 admissions tables
    for tbl in (
        "admission_cycles",
        "admission_cycle_programs",
        "applicants",
        "applications",
        "application_status_history",
    ):
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY;")
        op.execute(
            f"""
            CREATE POLICY tenant_allow_app_{tbl} ON {tbl}
              AS PERMISSIVE
              FOR ALL
              TO PUBLIC
              USING (current_user = 'campusos_app')
              WITH CHECK (current_user = 'campusos_app');
            """
        )
        op.execute(
            f"""
            CREATE POLICY tenant_isolation_{tbl} ON {tbl}
              AS RESTRICTIVE
              FOR ALL
              USING (
                tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
              )
              WITH CHECK (
                tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
              );
            """
        )

    # 8. Least-privilege explicit grants for campusos_app:
    # - admission_cycles, applicants, applications: SELECT, INSERT, UPDATE only (no DELETE)
    # - admission_cycle_programs: SELECT, INSERT, UPDATE, DELETE (mutable while unreferenced)
    # - application_status_history: SELECT, INSERT only (append-only provenance)
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'campusos_app') THEN
            REVOKE ALL ON TABLE
              admission_cycles,
              admission_cycle_programs,
              applicants,
              applications,
              application_status_history
            FROM campusos_app;

            GRANT SELECT, INSERT, UPDATE ON TABLE
              admission_cycles,
              applicants,
              applications
            TO campusos_app;

            GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE
              admission_cycle_programs
            TO campusos_app;

            GRANT SELECT, INSERT ON TABLE
              application_status_history
            TO campusos_app;
          END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    for tbl in (
        "application_status_history",
        "applications",
        "applicants",
        "admission_cycle_programs",
        "admission_cycles",
    ):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{tbl} ON {tbl};")
        op.execute(f"DROP POLICY IF EXISTS tenant_allow_app_{tbl} ON {tbl};")
        op.execute(f"ALTER TABLE {tbl} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tbl} DISABLE ROW LEVEL SECURITY;")

    op.drop_index(
        "ix_app_status_history_tenant_app_created", table_name="application_status_history"
    )
    op.drop_table("application_status_history")

    op.drop_index("ix_applications_tenant_program", table_name="applications")
    op.drop_index("ix_applications_tenant_cycle_status", table_name="applications")
    op.drop_table("applications")

    op.drop_index("ix_applicants_tenant_status", table_name="applicants")
    op.drop_table("applicants")

    op.drop_index("ix_cycle_programs_tenant_cycle", table_name="admission_cycle_programs")
    op.drop_table("admission_cycle_programs")

    op.drop_index("ix_admission_cycles_tenant_status", table_name="admission_cycles")
    op.drop_table("admission_cycles")

    perm_ids = [p.id for p in ADMISSIONS_PERMISSION_CATALOG]
    if perm_ids:
        op.execute(
            sa.text("DELETE FROM role_permissions WHERE permission_id = ANY(:ids)").bindparams(
                sa.bindparam("ids", perm_ids, type_=postgresql.ARRAY(postgresql.UUID(as_uuid=True)))
            )
        )
        op.execute(
            sa.text("DELETE FROM permissions WHERE id = ANY(:ids)").bindparams(
                sa.bindparam("ids", perm_ids, type_=postgresql.ARRAY(postgresql.UUID(as_uuid=True)))
            )
        )
