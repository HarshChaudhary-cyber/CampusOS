"""Add academic rooms, versioned timetables, timetable sessions, triggers, RLS, grants, and RBAC.

Revision ID: 20261225_0010
Revises: 20261225_0009
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.modules.access.catalog import (
    ACADEMIC_TIMETABLE_PERMISSION_CATALOG,
    ACADEMIC_TIMETABLE_ROLE_PERMISSION_MATRIX,
    PERM_BY_CODE,
    ROLE_BY_KEY,
)

revision: str = "20261225_0010"
down_revision: str | Sequence[str] | None = "20261225_0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Seed room & timetable RBAC permissions and role mappings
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
            for p in ACADEMIC_TIMETABLE_PERMISSION_CATALOG
        ],
    )
    rp_rows = []
    for role_key, perm_codes in ACADEMIC_TIMETABLE_ROLE_PERMISSION_MATRIX.items():
        role_def = ROLE_BY_KEY[role_key]
        for perm_code in perm_codes:
            perm_def = PERM_BY_CODE[perm_code]
            rp_rows.append({"role_id": role_def.id, "permission_id": perm_def.id})
    op.bulk_insert(role_permissions_table, rp_rows)

    # 2. academic_rooms
    op.create_table(
        "academic_rooms",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("room_code", sa.String(length=32), nullable=False),
        sa.Column("room_name", sa.String(length=160), nullable=False),
        sa.Column("building", sa.String(length=120), nullable=True),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("room_type", sa.String(length=32), nullable=False),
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
        sa.CheckConstraint("char_length(btrim(room_code)) >= 1", name="ck_academic_rooms_code"),
        sa.CheckConstraint("capacity > 0 AND capacity <= 5000", name="ck_academic_rooms_capacity"),
        sa.CheckConstraint(
            "room_type IN ('lecture_hall', 'classroom', 'laboratory', "
            "'seminar_room', 'auditorium')",
            name="ck_academic_rooms_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'inactive', 'maintenance', 'archived')",
            name="ck_academic_rooms_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_academic_rooms_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_academic_rooms_tenant_department",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_academic_rooms_created_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_academic_rooms_updated_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_academic_rooms"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_academic_rooms_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "room_code", name="uq_academic_rooms_tenant_code"),
    )
    op.create_index(
        "ix_academic_rooms_tenant_status",
        "academic_rooms",
        ["tenant_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_academic_rooms_tenant_dept",
        "academic_rooms",
        ["tenant_id", "department_id"],
        unique=False,
    )

    # 3. timetables
    op.create_table(
        "timetables",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("academic_year_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("academic_term_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("program_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("source_timetable_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("effective_start_date", sa.Date(), nullable=False),
        sa.Column("effective_end_date", sa.Date(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("submitted_for_review_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "submitted_for_review_by_user_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.CheckConstraint("version_number >= 1", name="ck_timetables_version_positive"),
        sa.CheckConstraint(
            "effective_start_date <= effective_end_date",
            name="ck_timetables_effective_dates",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'review', 'approved', 'published')",
            name="ck_timetables_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_timetables_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_timetables_tenant_year",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_term_id"],
            ["academic_terms.tenant_id", "academic_terms.id"],
            name="fk_timetables_tenant_term",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_timetables_tenant_department",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_timetables_tenant_program",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "source_timetable_id"],
            ["timetables.tenant_id", "timetables.id"],
            name="fk_timetables_tenant_source",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["submitted_for_review_by_user_id"],
            ["users.id"],
            name="fk_timetables_review_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["approved_by_user_id"],
            ["users.id"],
            name="fk_timetables_approved_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["published_by_user_id"],
            ["users.id"],
            name="fk_timetables_published_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_timetables_created_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_timetables_updated_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_timetables"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_timetables_tenant_id_id"),
    )
    op.create_index(
        "uq_timetables_ctx_prog_ver",
        "timetables",
        ["tenant_id", "academic_term_id", "department_id", "program_id", "version_number"],
        unique=True,
        postgresql_where=sa.text("program_id IS NOT NULL"),
    )
    op.create_index(
        "uq_timetables_ctx_dept_ver",
        "timetables",
        ["tenant_id", "academic_term_id", "department_id", "version_number"],
        unique=True,
        postgresql_where=sa.text("program_id IS NULL"),
    )
    op.create_index(
        "ix_timetables_tenant_term_dept",
        "timetables",
        ["tenant_id", "academic_term_id", "department_id"],
        unique=False,
    )
    op.create_index(
        "ix_timetables_tenant_status",
        "timetables",
        ["tenant_id", "status"],
        unique=False,
    )

    # 4. timetable_sessions
    op.create_table(
        "timetable_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("timetable_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("course_offering_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("course_section_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("faculty_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("room_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("day_of_week", sa.String(length=16), nullable=False),
        sa.Column("start_time", sa.Time(timezone=False), nullable=False),
        sa.Column("end_time", sa.Time(timezone=False), nullable=False),
        sa.Column("effective_start_date", sa.Date(), nullable=False),
        sa.Column("effective_end_date", sa.Date(), nullable=False),
        sa.Column("session_type", sa.String(length=32), nullable=False),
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
            "day_of_week IN ('monday', 'tuesday', 'wednesday', 'thursday', "
            "'friday', 'saturday', 'sunday')",
            name="ck_tt_sessions_day_valid",
        ),
        sa.CheckConstraint("start_time < end_time", name="ck_tt_sessions_time_order"),
        sa.CheckConstraint(
            "effective_start_date <= effective_end_date",
            name="ck_tt_sessions_date_order",
        ),
        sa.CheckConstraint(
            "session_type IN ('lecture', 'tutorial', 'practical', 'laboratory', 'seminar')",
            name="ck_tt_sessions_type_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_tt_sessions_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "timetable_id"],
            ["timetables.tenant_id", "timetables.id"],
            name="fk_tt_sessions_tenant_timetable",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "course_offering_id"],
            ["course_offerings.tenant_id", "course_offerings.id"],
            name="fk_tt_sessions_tenant_offering",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "course_offering_id", "course_section_id"],
            [
                "course_sections.tenant_id",
                "course_sections.offering_id",
                "course_sections.id",
            ],
            name="fk_tt_sessions_tenant_offering_section",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "room_id"],
            ["academic_rooms.tenant_id", "academic_rooms.id"],
            name="fk_tt_sessions_tenant_room",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["faculty_user_id"],
            ["users.id"],
            name="fk_tt_sessions_faculty_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_tt_sessions_created_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_tt_sessions_updated_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_timetable_sessions"),
    )
    op.create_index(
        "ix_tt_sessions_tenant_tt_day",
        "timetable_sessions",
        ["tenant_id", "timetable_id", "day_of_week"],
        unique=False,
    )
    op.create_index(
        "ix_tt_sessions_tenant_room_day",
        "timetable_sessions",
        ["tenant_id", "room_id", "day_of_week"],
        unique=False,
    )
    op.create_index(
        "ix_tt_sessions_tenant_faculty_day",
        "timetable_sessions",
        ["tenant_id", "faculty_user_id", "day_of_week"],
        unique=False,
    )
    op.create_index(
        "ix_tt_sessions_tenant_section_day",
        "timetable_sessions",
        ["tenant_id", "course_section_id", "day_of_week"],
        unique=False,
    )

    # 5. Database-enforced published timetable immutability & draft-only session write triggers
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_prevent_published_timetable_update()
        RETURNS TRIGGER AS $$
        BEGIN
          IF OLD.status = 'published' THEN
            RAISE EXCEPTION
              'TIMETABLE_PUBLISHED_IMMUTABLE: published timetable versions are immutable';
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_prevent_published_timetable_update
          BEFORE UPDATE ON timetables
          FOR EACH ROW
          EXECUTE FUNCTION campusos_prevent_published_timetable_update();
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_draft_timetable_session_write()
        RETURNS TRIGGER AS $$
        DECLARE
          parent_status TEXT;
          target_tt_id UUID;
          target_tenant_id UUID;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            target_tt_id := OLD.timetable_id;
            target_tenant_id := OLD.tenant_id;
          ELSE
            target_tt_id := NEW.timetable_id;
            target_tenant_id := NEW.tenant_id;
          END IF;

          SELECT status INTO parent_status
          FROM timetables
          WHERE id = target_tt_id
            AND tenant_id = target_tenant_id;

          IF parent_status IS NULL OR parent_status <> 'draft' THEN
            RAISE EXCEPTION 'TIMETABLE_NOT_DRAFT: sessions may only be changed on draft timetables';
          END IF;

          IF TG_OP = 'DELETE' THEN
            RETURN OLD;
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_draft_timetable_session_write
          BEFORE INSERT OR UPDATE OR DELETE ON timetable_sessions
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_draft_timetable_session_write();
        """
    )

    # 6. Enable & FORCE Row-Level Security on all new tenant tables
    for tbl in (
        "academic_rooms",
        "timetables",
        "timetable_sessions",
    ):
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY;")
        op.execute(
            f"""
            CREATE POLICY tenant_allow_app_{tbl} ON {tbl}
              AS PERMISSIVE
              FOR ALL
              TO campusos_app
              USING (true)
              WITH CHECK (true);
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

    # 7. Least-privilege explicit grants for campusos_app
    #    - academic_rooms & timetables: no DELETE
    #    - timetable_sessions: DELETE allowed only while parent timetable is draft (trigger + app)
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'campusos_app') THEN
            REVOKE ALL ON TABLE
              academic_rooms,
              timetables,
              timetable_sessions
            FROM campusos_app;

            GRANT SELECT, INSERT, UPDATE ON TABLE
              academic_rooms,
              timetables
            TO campusos_app;

            GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE
              timetable_sessions
            TO campusos_app;
          END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_draft_timetable_session_write ON timetable_sessions;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_draft_timetable_session_write();")
    op.execute("DROP TRIGGER IF EXISTS trg_prevent_published_timetable_update ON timetables;")
    op.execute("DROP FUNCTION IF EXISTS campusos_prevent_published_timetable_update();")

    for tbl in (
        "timetable_sessions",
        "timetables",
        "academic_rooms",
    ):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{tbl} ON {tbl};")
        op.execute(f"DROP POLICY IF EXISTS tenant_allow_app_{tbl} ON {tbl};")
        op.execute(f"ALTER TABLE {tbl} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tbl} DISABLE ROW LEVEL SECURITY;")

    op.drop_index("ix_tt_sessions_tenant_section_day", table_name="timetable_sessions")
    op.drop_index("ix_tt_sessions_tenant_faculty_day", table_name="timetable_sessions")
    op.drop_index("ix_tt_sessions_tenant_room_day", table_name="timetable_sessions")
    op.drop_index("ix_tt_sessions_tenant_tt_day", table_name="timetable_sessions")
    op.drop_table("timetable_sessions")

    op.drop_index("ix_timetables_tenant_status", table_name="timetables")
    op.drop_index("ix_timetables_tenant_term_dept", table_name="timetables")
    op.drop_index("uq_timetables_ctx_dept_ver", table_name="timetables")
    op.drop_index("uq_timetables_ctx_prog_ver", table_name="timetables")
    op.drop_table("timetables")

    op.drop_index("ix_academic_rooms_tenant_dept", table_name="academic_rooms")
    op.drop_index("ix_academic_rooms_tenant_status", table_name="academic_rooms")
    op.drop_table("academic_rooms")

    perm_ids = [p.id for p in ACADEMIC_TIMETABLE_PERMISSION_CATALOG]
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
