"""Add attendance management sessions, records, audit events, triggers, RLS, grants, and RBAC.

Revision ID: 20261226_0013
Revises: 20261226_0012
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.modules.access.catalog import (
    ATTENDANCE_PERMISSION_CATALOG,
    ATTENDANCE_ROLE_PERMISSION_MATRIX,
    PERM_BY_CODE,
    ROLE_BY_KEY,
)

revision: str = "20261226_0013"
down_revision: str | Sequence[str] | None = "20261226_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Seed Attendance RBAC permissions and role mappings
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
            for p in ATTENDANCE_PERMISSION_CATALOG
        ],
    )
    rp_rows = []
    for role_key, perm_codes in ATTENDANCE_ROLE_PERMISSION_MATRIX.items():
        role_def = ROLE_BY_KEY[role_key]
        for perm_code in perm_codes:
            perm_def = PERM_BY_CODE[perm_code]
            rp_rows.append({"role_id": role_def.id, "permission_id": perm_def.id})
    op.bulk_insert(role_permissions_table, rp_rows)

    # 2. Add tenant-composite uniqueness anchors on parent tables for composite FKs
    op.create_unique_constraint(
        "uq_tt_sessions_tenant_id_id",
        "timetable_sessions",
        ["tenant_id", "id"],
    )
    op.create_unique_constraint(
        "uq_course_reg_tenant_id_id",
        "course_registrations",
        ["tenant_id", "id"],
    )

    # 3. attendance_sessions
    op.create_table(
        "attendance_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("academic_year_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("academic_term_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("timetable_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("timetable_session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("course_offering_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("course_section_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("faculty_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("occurrence_date", sa.Date(), nullable=False),
        sa.Column("scheduled_start_time", sa.Time(timezone=False), nullable=False),
        sa.Column("scheduled_end_time", sa.Time(timezone=False), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("opened_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submitted_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("last_reopened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_reopened_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("last_reopen_reason", sa.Text(), nullable=True),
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
            "scheduled_start_time < scheduled_end_time",
            name="ck_att_sessions_time_order",
        ),
        sa.CheckConstraint(
            "status IN ('open', 'submitted', 'locked')",
            name="ck_att_sessions_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_att_sessions_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_att_sessions_tenant_year",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_term_id"],
            ["academic_terms.tenant_id", "academic_terms.id"],
            name="fk_att_sessions_tenant_term",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_att_sessions_tenant_department",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "timetable_id"],
            ["timetables.tenant_id", "timetables.id"],
            name="fk_att_sessions_tenant_timetable",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "timetable_session_id"],
            ["timetable_sessions.tenant_id", "timetable_sessions.id"],
            name="fk_att_sessions_tenant_tt_session",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "course_offering_id"],
            ["course_offerings.tenant_id", "course_offerings.id"],
            name="fk_att_sessions_tenant_offering",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "course_offering_id", "course_section_id"],
            [
                "course_sections.tenant_id",
                "course_sections.offering_id",
                "course_sections.id",
            ],
            name="fk_att_sessions_tenant_offering_section",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["faculty_user_id"],
            ["users.id"],
            name="fk_att_sessions_faculty_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["opened_by_user_id"],
            ["users.id"],
            name="fk_att_sessions_opened_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["submitted_by_user_id"],
            ["users.id"],
            name="fk_att_sessions_submitted_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["locked_by_user_id"],
            ["users.id"],
            name="fk_att_sessions_locked_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["last_reopened_by_user_id"],
            ["users.id"],
            name="fk_att_sessions_reopened_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_att_sessions_created_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_att_sessions_updated_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_attendance_sessions"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_att_sessions_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "timetable_session_id",
            "occurrence_date",
            name="uq_att_sessions_tenant_tt_occ_date",
        ),
    )
    op.create_index(
        "ix_att_sessions_tenant_date_status",
        "attendance_sessions",
        ["tenant_id", "occurrence_date", "status"],
        unique=False,
    )
    op.create_index(
        "ix_att_sessions_tenant_section_date",
        "attendance_sessions",
        ["tenant_id", "course_section_id", "occurrence_date"],
        unique=False,
    )
    op.create_index(
        "ix_att_sessions_tenant_faculty_date",
        "attendance_sessions",
        ["tenant_id", "faculty_user_id", "occurrence_date"],
        unique=False,
    )

    # 4. attendance_records
    op.create_table(
        "attendance_records",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("attendance_session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("course_registration_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("remark", sa.Text(), nullable=True),
        sa.Column("marked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("marked_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("last_corrected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_corrected_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("last_correction_reason", sa.Text(), nullable=True),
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
            "status IN ('present', 'absent', 'late', 'excused')",
            name="ck_att_records_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_att_records_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "attendance_session_id"],
            ["attendance_sessions.tenant_id", "attendance_sessions.id"],
            name="fk_att_records_tenant_session",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_att_records_tenant_student",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "course_registration_id"],
            ["course_registrations.tenant_id", "course_registrations.id"],
            name="fk_att_records_tenant_registration",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["marked_by_user_id"],
            ["users.id"],
            name="fk_att_records_marked_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["last_corrected_by_user_id"],
            ["users.id"],
            name="fk_att_records_corrected_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_att_records_created_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_att_records_updated_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_attendance_records"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_att_records_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "attendance_session_id",
            "student_id",
            name="uq_att_records_session_student",
        ),
    )
    op.create_index(
        "ix_att_records_tenant_student",
        "attendance_records",
        ["tenant_id", "student_id"],
        unique=False,
    )
    op.create_index(
        "ix_att_records_tenant_session_status",
        "attendance_records",
        ["tenant_id", "attendance_session_id", "status"],
        unique=False,
    )

    # 5. attendance_audit_events (append-only)
    op.create_table(
        "attendance_audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("attendance_session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("attendance_record_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("previous_status", sa.String(length=32), nullable=True),
        sa.Column("new_status", sa.String(length=32), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "action IN ('session_opened', 'records_marked', 'session_submitted', "
            "'session_locked', 'session_reopened', 'record_corrected')",
            name="ck_att_audit_action_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_att_audit_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "attendance_session_id"],
            ["attendance_sessions.tenant_id", "attendance_sessions.id"],
            name="fk_att_audit_tenant_session",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "attendance_record_id"],
            ["attendance_records.tenant_id", "attendance_records.id"],
            name="fk_att_audit_tenant_record",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_att_audit_tenant_student",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_att_audit_actor_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_attendance_audit_events"),
    )
    op.create_index(
        "ix_att_audit_tenant_session_time",
        "attendance_audit_events",
        ["tenant_id", "attendance_session_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_att_audit_tenant_student_time",
        "attendance_audit_events",
        ["tenant_id", "student_id", "created_at"],
        unique=False,
    )

    # 6. PostgreSQL immutability & concurrency-safe row-locking triggers
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_open_attendance_record_write()
        RETURNS TRIGGER AS $$
        DECLARE
          parent_status TEXT;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            SELECT status INTO parent_status
            FROM attendance_sessions
            WHERE id = OLD.attendance_session_id
              AND tenant_id = OLD.tenant_id
            FOR UPDATE;

            IF parent_status = 'locked' THEN
              RAISE EXCEPTION
                'ATTENDANCE_SESSION_LOCKED: attendance records cannot be deleted while locked';
            END IF;
            IF parent_status = 'submitted' THEN
              RAISE EXCEPTION
                'ATTENDANCE_SESSION_SUBMITTED: records cannot be deleted while submitted';
            END IF;
            IF parent_status IS NULL OR parent_status <> 'open' THEN
              RAISE EXCEPTION
                'ATTENDANCE_SESSION_NOT_OPEN: attendance session must be open for record changes';
            END IF;
            RETURN OLD;
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
               OR OLD.attendance_session_id IS DISTINCT FROM NEW.attendance_session_id
               OR OLD.student_id IS DISTINCT FROM NEW.student_id
               OR OLD.course_registration_id IS DISTINCT FROM NEW.course_registration_id THEN
              RAISE EXCEPTION
                'ATTENDANCE_RECORD_KEY_IMMUTABLE: record identity keys cannot be modified';
            END IF;
          END IF;

          SELECT status INTO parent_status
          FROM attendance_sessions
          WHERE id = NEW.attendance_session_id
            AND tenant_id = NEW.tenant_id
          FOR UPDATE;

          IF parent_status = 'locked' THEN
            RAISE EXCEPTION
              'ATTENDANCE_SESSION_LOCKED: attendance records cannot be modified while locked';
          END IF;
          IF parent_status = 'submitted' THEN
            RAISE EXCEPTION
              'ATTENDANCE_SESSION_SUBMITTED: attendance records cannot be modified while submitted';
          END IF;
          IF parent_status IS NULL OR parent_status <> 'open' THEN
            RAISE EXCEPTION
              'ATTENDANCE_SESSION_NOT_OPEN: parent attendance session must be open';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_open_attendance_record_write
          BEFORE INSERT OR UPDATE OR DELETE ON attendance_records
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_open_attendance_record_write();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_prevent_attendance_audit_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
          RAISE EXCEPTION
            'ATTENDANCE_AUDIT_APPEND_ONLY: attendance audit events are immutable';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_prevent_attendance_audit_mutation
          BEFORE UPDATE OR DELETE ON attendance_audit_events
          FOR EACH ROW
          EXECUTE FUNCTION campusos_prevent_attendance_audit_mutation();
        """
    )

    # 7. Enable & FORCE Row-Level Security on all attendance tables
    for tbl in (
        "attendance_sessions",
        "attendance_records",
        "attendance_audit_events",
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

    # 8. Least-privilege explicit grants for campusos_app
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'campusos_app') THEN
            REVOKE ALL ON TABLE
              attendance_sessions,
              attendance_records,
              attendance_audit_events
            FROM campusos_app;

            GRANT SELECT, INSERT, UPDATE ON TABLE
              attendance_sessions,
              attendance_records
            TO campusos_app;

            GRANT SELECT, INSERT ON TABLE
              attendance_audit_events
            TO campusos_app;
          END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_prevent_attendance_audit_mutation ON attendance_audit_events;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_prevent_attendance_audit_mutation();")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_open_attendance_record_write ON attendance_records;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_open_attendance_record_write();")

    for tbl in (
        "attendance_audit_events",
        "attendance_records",
        "attendance_sessions",
    ):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{tbl} ON {tbl};")
        op.execute(f"DROP POLICY IF EXISTS tenant_allow_app_{tbl} ON {tbl};")
        op.execute(f"ALTER TABLE {tbl} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tbl} DISABLE ROW LEVEL SECURITY;")

    op.drop_index("ix_att_audit_tenant_student_time", table_name="attendance_audit_events")
    op.drop_index("ix_att_audit_tenant_session_time", table_name="attendance_audit_events")
    op.drop_table("attendance_audit_events")

    op.drop_index("ix_att_records_tenant_session_status", table_name="attendance_records")
    op.drop_index("ix_att_records_tenant_student", table_name="attendance_records")
    op.drop_table("attendance_records")

    op.drop_index("ix_att_sessions_tenant_faculty_date", table_name="attendance_sessions")
    op.drop_index("ix_att_sessions_tenant_section_date", table_name="attendance_sessions")
    op.drop_index("ix_att_sessions_tenant_date_status", table_name="attendance_sessions")
    op.drop_table("attendance_sessions")

    op.drop_constraint("uq_course_reg_tenant_id_id", "course_registrations", type_="unique")
    op.drop_constraint("uq_tt_sessions_tenant_id_id", "timetable_sessions", type_="unique")

    perm_ids = [p.id for p in ATTENDANCE_PERMISSION_CATALOG]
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
