"""Add course offerings, course sections, student registrations, RLS, grants, and RBAC.

Revision ID: 20261225_0009
Revises: 20261225_0008
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.modules.access.catalog import (
    ACADEMIC_REGISTRATION_PERMISSION_CATALOG,
    ACADEMIC_REGISTRATION_ROLE_PERMISSION_MATRIX,
    PERM_BY_CODE,
    ROLE_BY_KEY,
)

revision: str = "20261225_0009"
down_revision: str | Sequence[str] | None = "20261225_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Seed course offering, section, and registration RBAC permissions + role mappings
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
            for p in ACADEMIC_REGISTRATION_PERMISSION_CATALOG
        ],
    )
    rp_rows = []
    for role_key, perm_codes in ACADEMIC_REGISTRATION_ROLE_PERMISSION_MATRIX.items():
        role_def = ROLE_BY_KEY[role_key]
        for perm_code in perm_codes:
            perm_def = PERM_BY_CODE[perm_code]
            rp_rows.append({"role_id": role_def.id, "permission_id": perm_def.id})
    op.bulk_insert(role_permissions_table, rp_rows)

    # 2. course_offerings
    op.create_table(
        "course_offerings",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("course_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("academic_year_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("academic_term_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("program_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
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
            "status IN ('draft', 'open', 'closed', 'archived')",
            name="ck_course_offerings_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_course_offerings_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_course_offerings_tenant_department",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "course_id"],
            ["courses.tenant_id", "courses.id"],
            name="fk_course_offerings_tenant_course",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_course_offerings_tenant_year",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_term_id"],
            ["academic_terms.tenant_id", "academic_terms.id"],
            name="fk_course_offerings_tenant_term",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_course_offerings_tenant_program",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_course_offerings_created_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_course_offerings_updated_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_course_offerings"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_course_offerings_tenant_id_id"),
    )
    op.create_index(
        "uq_course_offerings_term_course_program",
        "course_offerings",
        ["tenant_id", "academic_term_id", "course_id", "program_id"],
        unique=True,
        postgresql_where=sa.text("program_id IS NOT NULL AND status <> 'archived'"),
    )
    op.create_index(
        "uq_course_offerings_term_course_general",
        "course_offerings",
        ["tenant_id", "academic_term_id", "course_id"],
        unique=True,
        postgresql_where=sa.text("program_id IS NULL AND status <> 'archived'"),
    )
    op.create_index(
        "ix_course_offerings_tenant_term",
        "course_offerings",
        ["tenant_id", "academic_term_id"],
        unique=False,
    )
    op.create_index(
        "ix_course_offerings_tenant_department",
        "course_offerings",
        ["tenant_id", "department_id"],
        unique=False,
    )

    # 3. course_sections
    op.create_table(
        "course_sections",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("offering_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("section_code", sa.String(length=32), nullable=False),
        sa.Column("section_name", sa.String(length=120), nullable=False),
        sa.Column("max_capacity", sa.Integer(), nullable=False),
        sa.Column("current_enrollment", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("faculty_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("room_reference", sa.String(length=64), nullable=True),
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
        sa.CheckConstraint("max_capacity > 0 AND max_capacity <= 2000", name="ck_section_max_cap"),
        sa.CheckConstraint(
            "current_enrollment >= 0 AND current_enrollment <= max_capacity",
            name="ck_section_enrollment_bounds",
        ),
        sa.CheckConstraint(
            "status IN ('open', 'closed', 'archived')",
            name="ck_course_sections_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_course_sections_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "offering_id"],
            ["course_offerings.tenant_id", "course_offerings.id"],
            name="fk_course_sections_tenant_offering",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["faculty_user_id"],
            ["users.id"],
            name="fk_course_sections_faculty_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_course_sections_created_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_course_sections_updated_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_course_sections"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_course_sections_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "offering_id",
            "id",
            name="uq_course_sections_tenant_offering_id",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "offering_id",
            "section_code",
            name="uq_course_sections_offering_code",
        ),
    )
    op.create_index(
        "ix_course_sections_tenant_offering",
        "course_sections",
        ["tenant_id", "offering_id"],
        unique=False,
    )

    # 4. course_registrations
    op.create_table(
        "course_registrations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("offering_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("section_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("registered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("registered_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("dropped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dropped_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("drop_reason", sa.Text(), nullable=True),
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
            "status IN ('registered', 'dropped')",
            name="ck_course_reg_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_course_reg_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_course_reg_tenant_student",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "offering_id"],
            ["course_offerings.tenant_id", "course_offerings.id"],
            name="fk_course_reg_tenant_offering",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "offering_id", "section_id"],
            [
                "course_sections.tenant_id",
                "course_sections.offering_id",
                "course_sections.id",
            ],
            name="fk_course_reg_tenant_offering_section",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["registered_by_user_id"],
            ["users.id"],
            name="fk_course_reg_registered_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["dropped_by_user_id"],
            ["users.id"],
            name="fk_course_reg_dropped_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_course_reg_created_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_course_reg_updated_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_course_registrations"),
    )
    op.create_index(
        "uq_course_registrations_one_active",
        "course_registrations",
        ["tenant_id", "student_id", "offering_id"],
        unique=True,
        postgresql_where=sa.text("status = 'registered'"),
    )
    op.create_index(
        "ix_course_reg_tenant_section_status",
        "course_registrations",
        ["tenant_id", "section_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_course_reg_tenant_student_status",
        "course_registrations",
        ["tenant_id", "student_id", "status"],
        unique=False,
    )

    # 5. Enable & FORCE PostgreSQL Row-Level Security on all 3 tables
    for tbl in (
        "course_offerings",
        "course_sections",
        "course_registrations",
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

    # 6. Least-privilege explicit grants for campusos_app (no DELETE privileges)
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'campusos_app') THEN
            REVOKE ALL ON TABLE
              course_offerings,
              course_sections,
              course_registrations
            FROM campusos_app;

            GRANT SELECT, INSERT, UPDATE ON TABLE
              course_offerings,
              course_sections,
              course_registrations
            TO campusos_app;
          END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    for tbl in (
        "course_registrations",
        "course_sections",
        "course_offerings",
    ):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{tbl} ON {tbl};")
        op.execute(f"DROP POLICY IF EXISTS tenant_allow_app_{tbl} ON {tbl};")
        op.execute(f"ALTER TABLE {tbl} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tbl} DISABLE ROW LEVEL SECURITY;")

    op.drop_index("ix_course_reg_tenant_student_status", table_name="course_registrations")
    op.drop_index("ix_course_reg_tenant_section_status", table_name="course_registrations")
    op.drop_index("uq_course_registrations_one_active", table_name="course_registrations")
    op.drop_table("course_registrations")

    op.drop_index("ix_course_sections_tenant_offering", table_name="course_sections")
    op.drop_table("course_sections")

    op.drop_index("ix_course_offerings_tenant_department", table_name="course_offerings")
    op.drop_index("ix_course_offerings_tenant_term", table_name="course_offerings")
    op.drop_index("uq_course_offerings_term_course_general", table_name="course_offerings")
    op.drop_index("uq_course_offerings_term_course_program", table_name="course_offerings")
    op.drop_table("course_offerings")

    perm_ids = [p.id for p in ACADEMIC_REGISTRATION_PERMISSION_CATALOG]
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
