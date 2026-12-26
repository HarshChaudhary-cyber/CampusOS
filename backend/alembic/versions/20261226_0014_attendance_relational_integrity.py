"""Harden attendance composite foreign keys and session identity immutability.

Revision ID: 20261226_0014
Revises: 20261226_0013
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261226_0014"
down_revision: str | Sequence[str] | None = "20261226_0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Fail closed with clear diagnostics if pre-existing data violates any invariant.
    #    FORCE ROW LEVEL SECURITY applies to campusos_migrator too, and table permissive
    #    policies target campusos_app only. Open scoped temporary permissive policies for
    #    campusos_migrator during data validation and backfill (restrictive tenant_isolation_*
    #    policies still enforce per-tenant isolation), then drop them immediately afterward.
    for tbl in (
        "timetable_sessions",
        "course_registrations",
        "attendance_sessions",
        "attendance_records",
        "attendance_audit_events",
    ):
        op.execute(
            f"""
            CREATE POLICY migration_0014_tmp_{tbl} ON {tbl}
              AS PERMISSIVE
              FOR ALL
              TO campusos_migrator
              USING (true)
              WITH CHECK (true);
            """
        )

    op.execute(
        """
        DO $$
        DECLARE
          t_id UUID;
          bad_sessions BIGINT;
          bad_records BIGINT;
          bad_audits BIGINT;
        BEGIN
          FOR t_id IN SELECT id FROM tenants LOOP
            PERFORM set_config('app.current_tenant_id', t_id::text, true);

            SELECT COUNT(*) INTO bad_sessions
            FROM attendance_sessions AS a
            LEFT JOIN timetable_sessions AS ts
              ON ts.tenant_id = a.tenant_id
             AND ts.id = a.timetable_session_id
             AND ts.timetable_id = a.timetable_id
             AND ts.course_offering_id = a.course_offering_id
             AND ts.course_section_id = a.course_section_id
            WHERE ts.id IS NULL;

            IF bad_sessions > 0 THEN
              RAISE EXCEPTION
                'MIGRATION_INTEGRITY_ERROR: % attendance_sessions row(s) in tenant % do not '
                'match their referenced timetable_sessions timetable/offering/section',
                bad_sessions, t_id;
            END IF;

            SELECT COUNT(*) INTO bad_records
            FROM attendance_records AS ar
            LEFT JOIN attendance_sessions AS a
              ON a.tenant_id = ar.tenant_id
             AND a.id = ar.attendance_session_id
            LEFT JOIN course_registrations AS cr
              ON cr.tenant_id = ar.tenant_id
             AND cr.id = ar.course_registration_id
             AND cr.student_id = ar.student_id
             AND cr.section_id = a.course_section_id
            WHERE a.id IS NULL OR cr.id IS NULL;

            IF bad_records > 0 THEN
              RAISE EXCEPTION
                'MIGRATION_INTEGRITY_ERROR: % attendance_records row(s) in tenant % have '
                'mismatched student, course_registration, course_section, or attendance_session',
                bad_records, t_id;
            END IF;

            SELECT COUNT(*) INTO bad_audits
            FROM attendance_audit_events AS ev
            LEFT JOIN attendance_records AS ar
              ON ar.tenant_id = ev.tenant_id
             AND ar.id = ev.attendance_record_id
             AND ar.attendance_session_id = ev.attendance_session_id
             AND ar.student_id = ev.student_id
            WHERE ev.attendance_record_id IS NOT NULL
              AND (ev.student_id IS NULL OR ar.id IS NULL);

            IF bad_audits > 0 THEN
              RAISE EXCEPTION
                'MIGRATION_INTEGRITY_ERROR: % attendance_audit_events row(s) in tenant % '
                'reference an attendance_record with mismatched student or session',
                bad_audits, t_id;
            END IF;
          END LOOP;

          PERFORM set_config('app.current_tenant_id', '', true);
        END
        $$;
        """
    )

    # 2. Composite unique anchors on parent tables
    op.create_unique_constraint(
        "uq_course_reg_tenant_section_student_id",
        "course_registrations",
        ["tenant_id", "section_id", "student_id", "id"],
    )
    op.create_unique_constraint(
        "uq_tt_sessions_tenant_tt_off_sec_id",
        "timetable_sessions",
        ["tenant_id", "timetable_id", "course_offering_id", "course_section_id", "id"],
    )
    op.create_unique_constraint(
        "uq_att_sessions_tenant_section_id",
        "attendance_sessions",
        ["tenant_id", "course_section_id", "id"],
    )

    # 3. AttendanceSession <-> TimetableSession composite context FK
    op.create_foreign_key(
        "fk_att_sessions_tenant_tt_ctx",
        "attendance_sessions",
        "timetable_sessions",
        [
            "tenant_id",
            "timetable_id",
            "course_offering_id",
            "course_section_id",
            "timetable_session_id",
        ],
        [
            "tenant_id",
            "timetable_id",
            "course_offering_id",
            "course_section_id",
            "id",
        ],
        ondelete="RESTRICT",
    )

    # 4. AttendanceRecord section anchor column, backfill, unique anchor, index & composite FKs
    op.add_column(
        "attendance_records",
        sa.Column("course_section_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    # Temporarily suspend only the open-session record write trigger during migration backfill
    # so existing submitted/locked historical rows receive their verified course_section_id.
    op.execute(
        "ALTER TABLE attendance_records DISABLE TRIGGER trg_enforce_open_attendance_record_write;"
    )
    op.execute(
        """
        DO $$
        DECLARE
          t_id UUID;
        BEGIN
          FOR t_id IN SELECT id FROM tenants LOOP
            PERFORM set_config('app.current_tenant_id', t_id::text, true);
            UPDATE attendance_records AS ar
            SET course_section_id = a.course_section_id
            FROM attendance_sessions AS a
            WHERE a.tenant_id = ar.tenant_id
              AND a.id = ar.attendance_session_id;
          END LOOP;
          PERFORM set_config('app.current_tenant_id', '', true);
        END
        $$;
        """
    )
    op.execute(
        "ALTER TABLE attendance_records ENABLE TRIGGER trg_enforce_open_attendance_record_write;"
    )
    for tbl in (
        "attendance_audit_events",
        "attendance_records",
        "attendance_sessions",
        "course_registrations",
        "timetable_sessions",
    ):
        op.execute(f"DROP POLICY IF EXISTS migration_0014_tmp_{tbl} ON {tbl};")
    op.alter_column(
        "attendance_records",
        "course_section_id",
        existing_type=postgresql.UUID(as_uuid=True),
        nullable=False,
    )
    op.create_unique_constraint(
        "uq_att_records_tenant_sess_stu_id",
        "attendance_records",
        ["tenant_id", "attendance_session_id", "student_id", "id"],
    )
    op.create_foreign_key(
        "fk_att_records_tenant_session_section",
        "attendance_records",
        "attendance_sessions",
        ["tenant_id", "course_section_id", "attendance_session_id"],
        ["tenant_id", "course_section_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_att_records_tenant_reg_sec_student",
        "attendance_records",
        "course_registrations",
        ["tenant_id", "course_section_id", "student_id", "course_registration_id"],
        ["tenant_id", "section_id", "student_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        "ix_att_records_tenant_section_student",
        "attendance_records",
        ["tenant_id", "course_section_id", "student_id"],
        unique=False,
    )

    # 5. AttendanceAuditEvent <-> AttendanceRecord composite context FK & non-null student guard
    op.create_check_constraint(
        "ck_att_audit_record_requires_student",
        "attendance_audit_events",
        "attendance_record_id IS NULL OR student_id IS NOT NULL",
    )
    op.create_foreign_key(
        "fk_att_audit_tenant_record_ctx",
        "attendance_audit_events",
        "attendance_records",
        ["tenant_id", "attendance_session_id", "student_id", "attendance_record_id"],
        ["tenant_id", "attendance_session_id", "student_id", "id"],
        ondelete="RESTRICT",
    )

    # 6. Extend record immutability trigger (include course_section_id) & add session key guard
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
               OR OLD.course_section_id IS DISTINCT FROM NEW.course_section_id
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
        CREATE OR REPLACE FUNCTION campusos_prevent_attendance_session_key_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
          IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
             OR OLD.academic_year_id IS DISTINCT FROM NEW.academic_year_id
             OR OLD.academic_term_id IS DISTINCT FROM NEW.academic_term_id
             OR OLD.department_id IS DISTINCT FROM NEW.department_id
             OR OLD.timetable_id IS DISTINCT FROM NEW.timetable_id
             OR OLD.timetable_session_id IS DISTINCT FROM NEW.timetable_session_id
             OR OLD.course_offering_id IS DISTINCT FROM NEW.course_offering_id
             OR OLD.course_section_id IS DISTINCT FROM NEW.course_section_id
             OR OLD.occurrence_date IS DISTINCT FROM NEW.occurrence_date THEN
            RAISE EXCEPTION
              'ATTENDANCE_SESSION_KEY_IMMUTABLE: session context keys cannot be modified';
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_prevent_attendance_session_key_mutation
          BEFORE UPDATE ON attendance_sessions
          FOR EACH ROW
          EXECUTE FUNCTION campusos_prevent_attendance_session_key_mutation();
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_prevent_attendance_session_key_mutation ON attendance_sessions;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_prevent_attendance_session_key_mutation();")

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

    op.drop_constraint(
        "fk_att_audit_tenant_record_ctx", "attendance_audit_events", type_="foreignkey"
    )
    op.drop_constraint(
        "ck_att_audit_record_requires_student", "attendance_audit_events", type_="check"
    )

    op.drop_index("ix_att_records_tenant_section_student", table_name="attendance_records")
    op.drop_constraint(
        "fk_att_records_tenant_reg_sec_student", "attendance_records", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_att_records_tenant_session_section", "attendance_records", type_="foreignkey"
    )
    op.drop_constraint("uq_att_records_tenant_sess_stu_id", "attendance_records", type_="unique")
    op.drop_column("attendance_records", "course_section_id")

    op.drop_constraint("fk_att_sessions_tenant_tt_ctx", "attendance_sessions", type_="foreignkey")
    op.drop_constraint("uq_att_sessions_tenant_section_id", "attendance_sessions", type_="unique")
    op.drop_constraint("uq_tt_sessions_tenant_tt_off_sec_id", "timetable_sessions", type_="unique")
    op.drop_constraint(
        "uq_course_reg_tenant_section_student_id", "course_registrations", type_="unique"
    )
