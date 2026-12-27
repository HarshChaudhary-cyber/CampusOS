"""Harden HR employment lifecycle, faculty consistency, and xid8 transition audit integrity.

Revision ID: 20261227_0022
Revises: 20261227_0021
Create Date: 2026-12-27 11:00:00
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261227_0022"
down_revision: str | Sequence[str] | None = "20261227_0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Pre-flight data integrity checks before adding stricter lifecycle & faculty constraints.
    op.execute(
        """
        DO $$
        DECLARE
          bad_emp_cnt BIGINT;
          bad_fac_cnt BIGINT;
        BEGIN
          SELECT count(*)
            INTO bad_emp_cnt
          FROM employees
          WHERE (employment_status = 'terminated' AND employment_end_date IS NULL)
             OR (employment_status <> 'terminated' AND employment_end_date IS NOT NULL);

          IF COALESCE(bad_emp_cnt, 0) > 0 THEN
            RAISE EXCEPTION
              'MIGRATION_0022_PRECHECK_FAILED: % employees violate end-date lifecycle rules',
              bad_emp_cnt;
          END IF;

          SELECT count(*)
            INTO bad_fac_cnt
          FROM faculty_profiles fp
          JOIN employees e
            ON e.tenant_id = fp.tenant_id AND e.id = fp.employee_id
          WHERE e.employee_type <> 'faculty'
             OR (fp.faculty_status = 'active' AND e.employment_status <> 'active')
             OR (
               fp.is_eligible_for_teaching IS TRUE
               AND (fp.faculty_status <> 'active' OR e.employment_status <> 'active')
             );

          IF COALESCE(bad_fac_cnt, 0) > 0 THEN
            RAISE EXCEPTION
              'MIGRATION_0022_PRECHECK_FAILED: % faculty_profiles violate active consistency',
              bad_fac_cnt;
          END IF;
        END
        $$;
        """
    )

    # 2. Add transaction-identity (`xid8`) column to employee_employment_history
    #    (pre-0022 rows remain NULL)
    op.execute("ALTER TABLE employee_employment_history ADD COLUMN created_txid xid8 NULL;")
    op.execute(
        "ALTER TABLE employee_employment_history "
        "ALTER COLUMN created_txid SET DEFAULT pg_current_xact_id();"
    )
    op.create_index(
        "ix_hr_hist_tenant_emp_txid",
        "employee_employment_history",
        ["tenant_id", "employee_id", "created_txid"],
    )
    op.create_index(
        "ix_hr_audit_tenant_entity_txid",
        "hr_audit_events",
        ["tenant_id", "entity_type", "entity_id", "created_txid"],
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_set_hr_history_created_txid()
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
        CREATE TRIGGER trg_set_hr_history_created_txid
          BEFORE INSERT ON employee_employment_history
          FOR EACH ROW
          EXECUTE FUNCTION campusos_set_hr_history_created_txid();
        """
    )

    # 3. Database CHECK constraints for termination end-date lifecycle and teaching eligibility
    op.execute(
        """
        ALTER TABLE employees
          ADD CONSTRAINT ck_employees_end_date_lifecycle
          CHECK (
            (employment_status = 'terminated' AND employment_end_date IS NOT NULL)
            OR (employment_status <> 'terminated' AND employment_end_date IS NULL)
          );
        """
    )
    op.execute(
        """
        ALTER TABLE faculty_profiles
          ADD CONSTRAINT ck_fac_prof_teaching_requires_active
          CHECK (NOT is_eligible_for_teaching OR faculty_status = 'active');
        """
    )

    # 4. Enforce full employment status transition matrix inside campusos_enforce_employee_rules()
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_employee_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          mem_user UUID;
          has_fac_prof BOOLEAN;
          transition_allowed BOOLEAN;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'HR_EMPLOYEE_DELETE_FORBIDDEN: employee records cannot be deleted';
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id THEN
              RAISE EXCEPTION
                'HR_EMPLOYEE_KEY_IMMUTABLE: employee tenant_id cannot change';
            END IF;
            IF OLD.employee_number IS DISTINCT FROM NEW.employee_number THEN
              RAISE EXCEPTION
                'HR_EMPLOYEE_NUMBER_IMMUTABLE: employee_number cannot be altered';
            END IF;
            IF OLD.employee_type = 'faculty' AND NEW.employee_type <> 'faculty' THEN
              SELECT EXISTS (
                SELECT 1 FROM faculty_profiles fp
                WHERE fp.tenant_id = NEW.tenant_id AND fp.employee_id = NEW.id
              ) INTO has_fac_prof;
              IF COALESCE(has_fac_prof, FALSE) THEN
                RAISE EXCEPTION
                  'HR_EMPLOYEE_HAS_FACULTY_PROFILE: cannot drop faculty type';
              END IF;
            END IF;

            IF OLD.employment_status IS DISTINCT FROM NEW.employment_status THEN
              transition_allowed := CASE OLD.employment_status
                WHEN 'draft' THEN NEW.employment_status IN ('active', 'terminated')
                WHEN 'active' THEN NEW.employment_status IN ('on_leave', 'suspended', 'terminated')
                WHEN 'on_leave' THEN NEW.employment_status IN ('active', 'suspended', 'terminated')
                WHEN 'suspended' THEN NEW.employment_status IN ('active', 'terminated')
                ELSE FALSE
              END;
              IF NOT COALESCE(transition_allowed, FALSE) THEN
                RAISE EXCEPTION
                  'HR_INVALID_STATUS_TRANSITION: cannot transition employment_status from % to %',
                  OLD.employment_status,
                  NEW.employment_status;
              END IF;
            END IF;
          END IF;

          IF NEW.membership_id IS NOT NULL AND NEW.user_id IS NOT NULL THEN
            SELECT im.user_id INTO mem_user
            FROM institutional_memberships im
            WHERE im.tenant_id = NEW.tenant_id AND im.id = NEW.membership_id;
            IF mem_user IS NULL OR mem_user <> NEW.user_id THEN
              RAISE EXCEPTION
                'HR_MEMBERSHIP_USER_MISMATCH: user_id and membership_id must match';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    # 5. Synchronize faculty_profiles downward when employees become non-active
    #    (never auto-reactivating inactive/retired faculty or teaching eligibility on return).
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_sync_faculty_profile_on_employee_status()
        RETURNS TRIGGER AS $$
        DECLARE
          fp_row RECORD;
          target_fac_status TEXT;
        BEGIN
          IF NEW.employment_status NOT IN ('on_leave', 'suspended', 'terminated') THEN
            RETURN NEW;
          END IF;

          SELECT fp.id, fp.faculty_status, fp.is_eligible_for_teaching
            INTO fp_row
          FROM faculty_profiles fp
          WHERE fp.tenant_id = NEW.tenant_id AND fp.employee_id = NEW.id
          FOR UPDATE;

          IF NOT FOUND THEN
            RETURN NEW;
          END IF;

          IF NEW.employment_status IN ('suspended', 'terminated') THEN
            target_fac_status := CASE
              WHEN fp_row.faculty_status = 'retired' THEN 'retired'
              ELSE 'inactive'
            END;
          ELSE
            target_fac_status := CASE
              WHEN fp_row.faculty_status IN ('inactive', 'retired') THEN fp_row.faculty_status
              ELSE 'on_leave'
            END;
          END IF;

          IF fp_row.faculty_status IS DISTINCT FROM target_fac_status
             OR fp_row.is_eligible_for_teaching IS TRUE THEN
            UPDATE faculty_profiles
               SET faculty_status = target_fac_status,
                   is_eligible_for_teaching = FALSE,
                   updated_at = now()
             WHERE tenant_id = NEW.tenant_id
               AND id = fp_row.id;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_sync_faculty_profile_on_employee_status
          AFTER UPDATE OF employment_status ON employees
          FOR EACH ROW
          WHEN (OLD.employment_status IS DISTINCT FROM NEW.employment_status)
          EXECUTE FUNCTION campusos_sync_faculty_profile_on_employee_status();
        """
    )

    # 6. Deferred constraint trigger requiring same-transaction xid8 history & audit pairing
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_employee_status_transition_audit()
        RETURNS TRIGGER AS $$
        DECLARE
          has_history BOOLEAN;
          has_audit BOOLEAN;
        BEGIN
          IF OLD.employment_status IS NOT DISTINCT FROM NEW.employment_status THEN
            RETURN NEW;
          END IF;

          SELECT EXISTS (
            SELECT 1
            FROM employee_employment_history h
            WHERE h.tenant_id = NEW.tenant_id
              AND h.employee_id = NEW.id
              AND h.created_txid IS NOT NULL
              AND h.created_txid = pg_current_xact_id()
              AND h.event_type IN (
                'status_change', 'leave_change', 'suspension', 'termination', 'reactivation'
              )
              AND jsonb_typeof(h.previous_values_json) = 'object'
              AND jsonb_typeof(h.new_values_json) = 'object'
              AND (h.previous_values_json ->> 'employment_status') = OLD.employment_status
              AND (h.new_values_json ->> 'employment_status') = NEW.employment_status
              AND char_length(btrim(COALESCE(h.reason, ''))) >= 5
          ) INTO has_history;

          SELECT EXISTS (
            SELECT 1
            FROM hr_audit_events ev
            WHERE ev.tenant_id = NEW.tenant_id
              AND ev.entity_type = 'employee'
              AND ev.entity_id = NEW.id
              AND ev.created_txid IS NOT NULL
              AND ev.created_txid = pg_current_xact_id()
              AND jsonb_typeof(ev.previous_value_json) = 'object'
              AND jsonb_typeof(ev.new_value_json) = 'object'
              AND (ev.previous_value_json ->> 'employment_status') = OLD.employment_status
              AND (ev.new_value_json ->> 'employment_status') = NEW.employment_status
              AND char_length(btrim(COALESCE(ev.reason, ''))) >= 5
          ) INTO has_audit;

          IF NOT COALESCE(has_history, FALSE) OR NOT COALESCE(has_audit, FALSE) THEN
            RAISE EXCEPTION
              'HR_STATUS_AUDIT_REQUIRED: employment status transition requires matching '
              'employee_employment_history and hr_audit_events records in the same transaction';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_verify_employee_status_transition_audit
          AFTER UPDATE OF employment_status ON employees
          DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW
          WHEN (OLD.employment_status IS DISTINCT FROM NEW.employment_status)
          EXECUTE FUNCTION campusos_verify_employee_status_transition_audit();
        """
    )

    # 7. Fix faculty_profiles trigger gap: reject active/teaching-eligible faculty when parent
    #    employee is in ANY non-active state (including on_leave) or faculty_status != active.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_faculty_profile_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          emp_type TEXT;
          emp_status TEXT;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'HR_FACULTY_DELETE_FORBIDDEN: faculty profiles cannot be deleted';
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
               OR OLD.employee_id IS DISTINCT FROM NEW.employee_id THEN
              RAISE EXCEPTION
                'HR_FACULTY_KEY_IMMUTABLE: faculty profile tenant/employee cannot be rewritten';
            END IF;
          END IF;

          SELECT e.employee_type, e.employment_status
            INTO emp_type, emp_status
          FROM employees e
          WHERE e.tenant_id = NEW.tenant_id AND e.id = NEW.employee_id
          FOR SHARE;

          IF emp_type IS NULL OR emp_type <> 'faculty' THEN
            RAISE EXCEPTION
              'HR_FACULTY_REQUIRES_FACULTY_EMPLOYEE: requires employee_type = faculty';
          END IF;

          IF NEW.faculty_status = 'active' AND emp_status <> 'active' THEN
            RAISE EXCEPTION
              'HR_FACULTY_PARENT_NOT_ACTIVE: employee in status % blocks active faculty profile',
              emp_status;
          END IF;

          IF NEW.is_eligible_for_teaching IS TRUE
             AND (emp_status <> 'active' OR NEW.faculty_status <> 'active') THEN
            RAISE EXCEPTION
              'HR_FACULTY_TEACHING_INELIGIBLE: teaching requires active employee and profile';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_verify_employee_status_transition_audit ON employees;")
    op.execute("DROP FUNCTION IF EXISTS campusos_verify_employee_status_transition_audit();")

    op.execute("DROP TRIGGER IF EXISTS trg_sync_faculty_profile_on_employee_status ON employees;")
    op.execute("DROP FUNCTION IF EXISTS campusos_sync_faculty_profile_on_employee_status();")

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_faculty_profile_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          emp_type TEXT;
          emp_status TEXT;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'HR_FACULTY_DELETE_FORBIDDEN: faculty profiles cannot be deleted';
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
               OR OLD.employee_id IS DISTINCT FROM NEW.employee_id THEN
              RAISE EXCEPTION
                'HR_FACULTY_KEY_IMMUTABLE: faculty profile tenant/employee cannot be rewritten';
            END IF;
          END IF;

          SELECT e.employee_type, e.employment_status
            INTO emp_type, emp_status
          FROM employees e
          WHERE e.tenant_id = NEW.tenant_id AND e.id = NEW.employee_id
          FOR SHARE;

          IF emp_type IS NULL OR emp_type <> 'faculty' THEN
            RAISE EXCEPTION
              'HR_FACULTY_REQUIRES_FACULTY_EMPLOYEE: requires employee_type = faculty';
          END IF;

          IF NEW.faculty_status = 'active'
             AND emp_status IN ('draft', 'suspended', 'terminated') THEN
            RAISE EXCEPTION
              'HR_FACULTY_PARENT_NOT_ACTIVE: inactive employee cannot have active faculty profile';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_employee_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          mem_user UUID;
          has_fac_prof BOOLEAN;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'HR_EMPLOYEE_DELETE_FORBIDDEN: employee records cannot be deleted';
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id THEN
              RAISE EXCEPTION
                'HR_EMPLOYEE_KEY_IMMUTABLE: employee tenant_id cannot change';
            END IF;
            IF OLD.employee_number IS DISTINCT FROM NEW.employee_number THEN
              RAISE EXCEPTION
                'HR_EMPLOYEE_NUMBER_IMMUTABLE: employee_number cannot be altered';
            END IF;
            IF OLD.employee_type = 'faculty' AND NEW.employee_type <> 'faculty' THEN
              SELECT EXISTS (
                SELECT 1 FROM faculty_profiles fp
                WHERE fp.tenant_id = NEW.tenant_id AND fp.employee_id = NEW.id
              ) INTO has_fac_prof;
              IF COALESCE(has_fac_prof, FALSE) THEN
                RAISE EXCEPTION
                  'HR_EMPLOYEE_HAS_FACULTY_PROFILE: cannot drop faculty type';
              END IF;
            END IF;
          END IF;

          IF NEW.membership_id IS NOT NULL AND NEW.user_id IS NOT NULL THEN
            SELECT im.user_id INTO mem_user
            FROM institutional_memberships im
            WHERE im.tenant_id = NEW.tenant_id AND im.id = NEW.membership_id;
            IF mem_user IS NULL OR mem_user <> NEW.user_id THEN
              RAISE EXCEPTION
                'HR_MEMBERSHIP_USER_MISMATCH: user_id and membership_id must match';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    op.execute(
        "ALTER TABLE faculty_profiles "
        "DROP CONSTRAINT IF EXISTS ck_fac_prof_teaching_requires_active;"
    )
    op.execute("ALTER TABLE employees DROP CONSTRAINT IF EXISTS ck_employees_end_date_lifecycle;")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_set_hr_history_created_txid ON employee_employment_history;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_set_hr_history_created_txid();")
    op.drop_index("ix_hr_audit_tenant_entity_txid", table_name="hr_audit_events")
    op.drop_index("ix_hr_hist_tenant_emp_txid", table_name="employee_employment_history")
    op.execute("ALTER TABLE employee_employment_history DROP COLUMN created_txid;")
