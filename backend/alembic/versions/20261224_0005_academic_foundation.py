"""Add institutional academic foundation tables, RLS, and academic RBAC permissions.

Revision ID: 20261224_0005
Revises: 20261224_0004
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.modules.access.catalog import (
    ACADEMIC_PERMISSION_CATALOG,
    ACADEMIC_ROLE_PERMISSION_MATRIX,
    PERM_BY_CODE,
    ROLE_BY_KEY,
)

revision: str = "20261224_0005"
down_revision: str | Sequence[str] | None = "20261224_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Seed academic RBAC permissions and baseline role mappings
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
            for p in ACADEMIC_PERMISSION_CATALOG
        ],
    )
    rp_rows = []
    for role_key, perm_codes in ACADEMIC_ROLE_PERMISSION_MATRIX.items():
        role_def = ROLE_BY_KEY[role_key]
        for perm_code in perm_codes:
            perm_def = PERM_BY_CODE[perm_code]
            rp_rows.append({"role_id": role_def.id, "permission_id": perm_def.id})
    op.bulk_insert(role_permissions_table, rp_rows)

    # 2. academic_years
    op.create_table(
        "academic_years",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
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
        sa.CheckConstraint("start_date < end_date", name="ck_academic_years_date_order"),
        sa.CheckConstraint(
            "status IN ('draft', 'active', 'completed', 'archived')",
            name="ck_academic_years_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_academic_years_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_academic_years_created_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_academic_years_updated_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_academic_years"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_academic_years_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_academic_years_tenant_code"),
    )
    op.create_index(
        "ix_academic_years_tenant_status",
        "academic_years",
        ["tenant_id", "status"],
        unique=False,
    )

    # 3. academic_terms
    op.create_table(
        "academic_terms",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("academic_year_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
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
        sa.CheckConstraint("start_date < end_date", name="ck_academic_terms_date_order"),
        sa.CheckConstraint(
            "status IN ('draft', 'active', 'completed', 'archived')",
            name="ck_academic_terms_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_academic_terms_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_academic_terms_tenant_year",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_academic_terms_created_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_academic_terms_updated_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_academic_terms"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_academic_terms_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "academic_year_id",
            "code",
            name="uq_academic_terms_year_code",
        ),
    )
    op.create_index(
        "ix_academic_terms_tenant_year",
        "academic_terms",
        ["tenant_id", "academic_year_id"],
        unique=False,
    )

    # 4. programs (reuses existing departments via composite FK)
    op.create_table(
        "programs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("degree_type", sa.String(length=64), nullable=False),
        sa.Column("duration_semesters", sa.SmallInteger(), nullable=False),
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
            "duration_semesters >= 1 AND duration_semesters <= 16",
            name="ck_programs_duration_semesters_valid",
        ),
        sa.CheckConstraint(
            "degree_type IN "
            "('undergraduate', 'postgraduate', 'diploma', 'doctoral', 'certificate')",
            name="ck_programs_degree_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'active', 'archived')",
            name="ck_programs_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_programs_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_programs_tenant_department",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_programs_created_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_programs_updated_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_programs"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_programs_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_programs_tenant_code"),
    )
    op.create_index(
        "ix_programs_tenant_department",
        "programs",
        ["tenant_id", "department_id"],
        unique=False,
    )

    # 5. courses
    op.create_table(
        "courses",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("credits", sa.Numeric(precision=4, scale=1), nullable=False),
        sa.Column("course_type", sa.String(length=32), nullable=False),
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
        sa.CheckConstraint("credits > 0 AND credits <= 40", name="ck_courses_credits_positive"),
        sa.CheckConstraint(
            "course_type IN ('core', 'elective', 'practical', 'project', 'seminar')",
            name="ck_courses_course_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'active', 'archived')",
            name="ck_courses_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_courses_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_courses_tenant_department",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_courses_created_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_courses_updated_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_courses"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_courses_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_courses_tenant_code"),
    )
    op.create_index(
        "ix_courses_tenant_department",
        "courses",
        ["tenant_id", "department_id"],
        unique=False,
    )

    # 6. program_curricula (version-ready mapping with composite tenant FKs)
    op.create_table(
        "program_curricula",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("program_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("course_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("curriculum_version", sa.SmallInteger(), nullable=False),
        sa.Column("academic_year_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("semester_number", sa.SmallInteger(), nullable=False),
        sa.Column("course_category", sa.String(length=32), nullable=False),
        sa.Column("is_mandatory", sa.Boolean(), nullable=False),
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
            "semester_number >= 1 AND semester_number <= 16",
            name="ck_program_curricula_semester_number_valid",
        ),
        sa.CheckConstraint(
            "curriculum_version >= 1",
            name="ck_program_curricula_curriculum_version_valid",
        ),
        sa.CheckConstraint(
            "course_category IN ('core', 'elective', 'practical', 'project', 'audit')",
            name="ck_program_curricula_course_category_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_program_curricula_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_curricula_tenant_program",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "course_id"],
            ["courses.tenant_id", "courses.id"],
            name="fk_curricula_tenant_course",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_curricula_tenant_academic_year",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_program_curricula_created_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_program_curricula_updated_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_program_curricula"),
        sa.UniqueConstraint(
            "tenant_id",
            "program_id",
            "curriculum_version",
            "course_id",
            name="uq_curricula_program_version_course",
        ),
    )
    op.create_index(
        "ix_curricula_tenant_program_version",
        "program_curricula",
        ["tenant_id", "program_id", "curriculum_version"],
        unique=False,
    )

    # 7. Enable & FORCE PostgreSQL Row-Level Security on all 5 academic tables
    for tbl in (
        "academic_years",
        "academic_terms",
        "programs",
        "courses",
        "program_curricula",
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
    # History-preserving entities (academic_years, academic_terms, programs, courses)
    # prohibit DELETE (archive only); program_curricula allows curated removal (auditable).
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'campusos_app') THEN
            REVOKE ALL ON TABLE
              academic_years,
              academic_terms,
              programs,
              courses,
              program_curricula
            FROM campusos_app;

            GRANT SELECT, INSERT, UPDATE ON TABLE
              academic_years,
              academic_terms,
              programs,
              courses
            TO campusos_app;

            GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE program_curricula TO campusos_app;
          END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    for tbl in (
        "program_curricula",
        "courses",
        "programs",
        "academic_terms",
        "academic_years",
    ):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{tbl} ON {tbl};")
        op.execute(f"DROP POLICY IF EXISTS tenant_allow_app_{tbl} ON {tbl};")
        op.execute(f"ALTER TABLE {tbl} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tbl} DISABLE ROW LEVEL SECURITY;")

    op.drop_index("ix_curricula_tenant_program_version", table_name="program_curricula")
    op.drop_table("program_curricula")

    op.drop_index("ix_courses_tenant_department", table_name="courses")
    op.drop_table("courses")

    op.drop_index("ix_programs_tenant_department", table_name="programs")
    op.drop_table("programs")

    op.drop_index("ix_academic_terms_tenant_year", table_name="academic_terms")
    op.drop_table("academic_terms")

    op.drop_index("ix_academic_years_tenant_status", table_name="academic_years")
    op.drop_table("academic_years")

    perm_ids = [p.id for p in ACADEMIC_PERMISSION_CATALOG]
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
