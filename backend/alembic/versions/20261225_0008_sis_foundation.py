"""Add Student Information System (SIS) tables, RLS policies, grants, and RBAC permissions.

Revision ID: 20261225_0008
Revises: 20261224_0007
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.modules.access.catalog import (
    PERM_BY_CODE,
    ROLE_BY_KEY,
    SIS_PERMISSION_CATALOG,
    SIS_ROLE_PERMISSION_MATRIX,
)

revision: str = "20261225_0008"
down_revision: str | Sequence[str] | None = "20261224_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Seed SIS RBAC permissions and baseline role mappings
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
            for p in SIS_PERMISSION_CATALOG
        ],
    )
    rp_rows = []
    for role_key, perm_codes in SIS_ROLE_PERMISSION_MATRIX.items():
        role_def = ROLE_BY_KEY[role_key]
        for perm_code in perm_codes:
            perm_def = PERM_BY_CODE[perm_code]
            rp_rows.append({"role_id": role_def.id, "permission_id": perm_def.id})
    op.bulk_insert(role_permissions_table, rp_rows)

    # 2. student_number_counters
    op.create_table(
        "student_number_counters",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("cohort_key", sa.String(length=16), nullable=False),
        sa.Column("last_seq", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("last_seq >= 0", name="ck_student_number_counters_nonneg"),
        sa.CheckConstraint("char_length(cohort_key) >= 1", name="ck_student_number_counters_key"),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_student_number_counters_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("tenant_id", "cohort_key", name="pk_student_number_counters"),
    )

    # 3. students
    op.create_table(
        "students",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_number", sa.String(length=32), nullable=False),
        sa.Column("admission_application_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("applicant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("preferred_name", sa.String(length=200), nullable=True),
        sa.Column("institutional_email", sa.String(length=320), nullable=True),
        sa.Column("phone_number", sa.String(length=32), nullable=True),
        sa.Column("emergency_contact_name", sa.String(length=200), nullable=True),
        sa.Column("emergency_contact_phone", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("enrolled_at", sa.DateTime(timezone=True), nullable=False),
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
            "status IN ('enrolled', 'on_leave', 'graduated', 'withdrawn', 'suspended')",
            name="ck_students_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_students_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "admission_application_id"],
            ["applications.tenant_id", "applications.id"],
            name="fk_students_tenant_application",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "applicant_id"],
            ["applicants.tenant_id", "applicants.id"],
            name="fk_students_tenant_applicant",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_students_user_id_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_students_created_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_students_updated_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_students"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_students_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "student_number", name="uq_students_tenant_number"),
        sa.UniqueConstraint(
            "tenant_id",
            "admission_application_id",
            name="uq_students_tenant_application",
        ),
    )
    op.create_index(
        "uq_students_tenant_user",
        "students",
        ["tenant_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("user_id IS NOT NULL"),
    )
    op.create_index("ix_students_tenant_status", "students", ["tenant_id", "status"], unique=False)

    # 4. student_academic_associations
    op.create_table(
        "student_academic_associations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("program_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("academic_year_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("academic_term_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("cohort_label", sa.String(length=32), nullable=False),
        sa.Column("academic_status", sa.String(length=32), nullable=False),
        sa.Column("is_primary", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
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
        sa.CheckConstraint(
            "academic_status IN ('active', 'completed', 'deferred', 'discontinued')",
            name="ck_student_assoc_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_student_assoc_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_student_assoc_tenant_student",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_student_assoc_tenant_department",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_student_assoc_tenant_program",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_student_assoc_tenant_year",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_term_id"],
            ["academic_terms.tenant_id", "academic_terms.id"],
            name="fk_student_assoc_tenant_term",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_student_assoc_created_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_student_assoc_updated_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_student_academic_associations"),
    )
    op.create_index(
        "uq_student_assoc_one_primary",
        "student_academic_associations",
        ["tenant_id", "student_id"],
        unique=True,
        postgresql_where=sa.text("is_primary = true"),
    )
    op.create_index(
        "ix_student_assoc_tenant_student",
        "student_academic_associations",
        ["tenant_id", "student_id"],
        unique=False,
    )
    op.create_index(
        "ix_student_assoc_tenant_department",
        "student_academic_associations",
        ["tenant_id", "department_id"],
        unique=False,
    )
    op.create_index(
        "ix_student_assoc_tenant_program",
        "student_academic_associations",
        ["tenant_id", "program_id"],
        unique=False,
    )

    # 5. Enable & FORCE PostgreSQL Row-Level Security on all 3 SIS tables
    for tbl in (
        "student_number_counters",
        "students",
        "student_academic_associations",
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

    # 6. Least-privilege explicit grants for campusos_app (no DELETE on SIS records)
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'campusos_app') THEN
            REVOKE ALL ON TABLE
              student_number_counters,
              students,
              student_academic_associations
            FROM campusos_app;

            GRANT SELECT, INSERT, UPDATE ON TABLE
              student_number_counters,
              students,
              student_academic_associations
            TO campusos_app;
          END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    for tbl in (
        "student_academic_associations",
        "students",
        "student_number_counters",
    ):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{tbl} ON {tbl};")
        op.execute(f"DROP POLICY IF EXISTS tenant_allow_app_{tbl} ON {tbl};")
        op.execute(f"ALTER TABLE {tbl} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tbl} DISABLE ROW LEVEL SECURITY;")

    op.drop_index("ix_student_assoc_tenant_program", table_name="student_academic_associations")
    op.drop_index("ix_student_assoc_tenant_department", table_name="student_academic_associations")
    op.drop_index("ix_student_assoc_tenant_student", table_name="student_academic_associations")
    op.drop_index("uq_student_assoc_one_primary", table_name="student_academic_associations")
    op.drop_table("student_academic_associations")

    op.drop_index("ix_students_tenant_status", table_name="students")
    op.drop_index("uq_students_tenant_user", table_name="students")
    op.drop_table("students")

    op.drop_table("student_number_counters")

    perm_ids = [p.id for p in SIS_PERMISSION_CATALOG]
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
