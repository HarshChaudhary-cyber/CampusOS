"""Faculty and HR Management foundation schema, RLS, triggers, and RBAC catalog.

Revision ID: 20261227_0021
Revises: 20261226_0020
Create Date: 2026-12-27 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.modules.access.catalog import (
    HR_PERMISSION_CATALOG,
    HR_ROLE_PERMISSION_MATRIX,
    PERM_BY_CODE,
    ROLE_BY_KEY,
)

# revision identifiers, used by Alembic.
revision: str = "20261227_0021"
down_revision: str | None = "20261226_0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    conn = op.get_bind()

    # 1. Seed HR permissions & role assignments idempotently
    for perm in HR_PERMISSION_CATALOG:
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
    for role_key, perm_codes in HR_ROLE_PERMISSION_MATRIX.items():
        role_def = ROLE_BY_KEY[role_key]
        for perm_code in perm_codes:
            perm_def = PERM_BY_CODE[perm_code]
            pair_key = (str(role_def.id), str(perm_def.id))
            if pair_key in seen_pairs:
                continue
            seen_pairs.add(pair_key)
            conn.execute(insert_rp, {"role_id": role_def.id, "permission_id": perm_def.id})

    # 2. hr_employee_number_counters
    op.create_table(
        "hr_employee_number_counters",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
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
        sa.PrimaryKeyConstraint("id", name="pk_hr_employee_number_counters"),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_hr_emp_counters_tenant",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("tenant_id", "period_key", name="uq_hr_emp_counters_tenant_period"),
        sa.CheckConstraint("last_seq >= 0", name="ck_hr_emp_counters_nonneg"),
    )

    # 3. employees
    op.create_table(
        "employees",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("employee_number", sa.String(length=40), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reporting_manager_employee_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("full_name", sa.String(length=200), nullable=False),
        sa.Column("preferred_name", sa.String(length=120), nullable=True),
        sa.Column("employee_type", sa.String(length=32), nullable=False),
        sa.Column(
            "employment_status", sa.String(length=32), nullable=False, server_default="draft"
        ),
        sa.Column(
            "employment_type", sa.String(length=32), nullable=False, server_default="permanent"
        ),
        sa.Column("designation", sa.String(length=120), nullable=False),
        sa.Column("job_title", sa.String(length=160), nullable=False),
        sa.Column("work_email", sa.String(length=320), nullable=True),
        sa.Column("work_phone", sa.String(length=32), nullable=True),
        sa.Column("office_location", sa.String(length=120), nullable=True),
        sa.Column("joining_date", sa.Date(), nullable=False),
        sa.Column("employment_end_date", sa.Date(), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_employees"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_employees_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_employees_user", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_employees_tenant_dept",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_employees_tenant_membership",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "reporting_manager_employee_id"],
            ["employees.tenant_id", "employees.id"],
            name="fk_employees_tenant_manager",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_employees_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_employees_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_employees_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "employee_number", name="uq_employees_tenant_emp_number"),
        sa.UniqueConstraint("tenant_id", "employee_type", "id", name="uq_employees_tenant_type_id"),
        sa.CheckConstraint(
            "employee_type IN ('faculty', 'administrative', 'technical', 'support', 'other')",
            name="ck_employees_type",
        ),
        CheckConstraintStub := sa.CheckConstraint(
            "employment_status IN ('draft', 'active', 'on_leave', 'suspended', 'terminated')",
            name="ck_employees_status",
        ),
        sa.CheckConstraint(
            "employment_type IN ('permanent', 'contract', 'visiting', 'temporary', 'other')",
            name="ck_employees_employment_type",
        ),
        sa.CheckConstraint(
            "employment_end_date IS NULL OR employment_end_date >= joining_date",
            name="ck_employees_dates",
        ),
        sa.CheckConstraint(
            "work_email IS NULL OR work_email = lower(btrim(work_email))",
            name="ck_employees_email_norm",
        ),
        sa.CheckConstraint(
            "reporting_manager_employee_id IS NULL OR reporting_manager_employee_id <> id",
            name="ck_employees_manager_not_self",
        ),
    )
    _ = CheckConstraintStub
    op.create_index(
        "uq_employees_tenant_user",
        "employees",
        ["tenant_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("user_id IS NOT NULL"),
    )
    op.create_index(
        "uq_employees_tenant_work_email",
        "employees",
        ["tenant_id", "work_email"],
        unique=True,
        postgresql_where=sa.text("work_email IS NOT NULL"),
    )
    op.create_index("ix_employees_tenant_dept", "employees", ["tenant_id", "department_id"])
    op.create_index("ix_employees_tenant_status", "employees", ["tenant_id", "employment_status"])
    op.create_index("ix_employees_tenant_type", "employees", ["tenant_id", "employee_type"])

    # 4. faculty_profiles
    op.create_table(
        "faculty_profiles",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("employee_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "academic_rank",
            sa.String(length=40),
            nullable=False,
            server_default="assistant_professor",
        ),
        sa.Column("highest_qualification", sa.String(length=200), nullable=True),
        sa.Column("specialization", sa.String(length=240), nullable=True),
        sa.Column("research_interests", sa.Text(), nullable=True),
        sa.Column("professional_bio", sa.Text(), nullable=True),
        sa.Column("orcid_or_scholar_id", sa.String(length=120), nullable=True),
        sa.Column("faculty_joining_date", sa.Date(), nullable=False),
        sa.Column("faculty_status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column(
            "is_eligible_for_teaching",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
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
        sa.PrimaryKeyConstraint("id", name="pk_faculty_profiles"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fac_prof_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "employee_id"],
            ["employees.tenant_id", "employees.id"],
            name="fk_fac_prof_tenant_employee",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_fac_prof_tenant_dept",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_fac_prof_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_fac_prof_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "employee_id", name="uq_faculty_profiles_tenant_employee"),
        sa.CheckConstraint(
            "academic_rank IN ("
            "'professor', 'associate_professor', 'assistant_professor', "
            "'lecturer', 'visiting_faculty', 'emeritus', 'other'"
            ")",
            name="ck_fac_prof_rank",
        ),
        sa.CheckConstraint(
            "faculty_status IN ('active', 'on_leave', 'inactive', 'retired')",
            name="ck_fac_prof_status",
        ),
    )
    op.create_index(
        "ix_faculty_profiles_tenant_dept", "faculty_profiles", ["tenant_id", "department_id"]
    )
    op.create_index(
        "ix_faculty_profiles_tenant_status", "faculty_profiles", ["tenant_id", "faculty_status"]
    )

    # 5. employee_employment_history
    op.create_table(
        "employee_employment_history",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("employee_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("previous_values_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("new_values_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_employee_employment_history"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_hr_hist_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "employee_id"],
            ["employees.tenant_id", "employees.id"],
            name="fk_hr_hist_tenant_employee",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_hr_hist_actor",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "event_type IN ("
            "'initial_appointment', 'profile_update', 'designation_change', "
            "'department_transfer', 'employment_type_change', 'status_change', "
            "'leave_change', 'suspension', 'termination', 'reactivation'"
            ")",
            name="ck_hr_hist_event_type",
        ),
    )
    op.create_index(
        "ix_hr_emp_hist_tenant_emp_created",
        "employee_employment_history",
        ["tenant_id", "employee_id", "created_at"],
    )

    # 6. hr_audit_events
    op.create_table(
        "hr_audit_events",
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
        sa.PrimaryKeyConstraint("id", name="pk_hr_audit_events"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_hr_audit_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_hr_audit_actor",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "entity_type IN ('employee', 'faculty_profile')",
            name="ck_hr_audit_entity_type",
        ),
    )
    op.execute(
        "ALTER TABLE hr_audit_events "
        "ALTER COLUMN created_txid TYPE xid8 USING NULL::xid8, "
        "ALTER COLUMN created_txid SET DEFAULT pg_current_xact_id();"
    )
    op.create_index(
        "ix_hr_audit_tenant_entity",
        "hr_audit_events",
        ["tenant_id", "entity_type", "entity_id", "created_at"],
    )

    # 7. Database integrity triggers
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
        """
        CREATE TRIGGER trg_enforce_employee_rules
          BEFORE INSERT OR UPDATE OR DELETE ON employees
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_employee_rules();
        """
    )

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
        CREATE TRIGGER trg_enforce_faculty_profile_rules
          BEFORE INSERT OR UPDATE OR DELETE ON faculty_profiles
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_faculty_profile_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_prevent_hr_history_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
          RAISE EXCEPTION
            'HR_HISTORY_APPEND_ONLY: employment history records cannot be updated or deleted';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_prevent_hr_history_mutation
          BEFORE UPDATE OR DELETE ON employee_employment_history
          FOR EACH ROW
          EXECUTE FUNCTION campusos_prevent_hr_history_mutation();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_set_hr_audit_created_txid()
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
        CREATE TRIGGER trg_set_hr_audit_created_txid
          BEFORE INSERT ON hr_audit_events
          FOR EACH ROW
          EXECUTE FUNCTION campusos_set_hr_audit_created_txid();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_prevent_hr_audit_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
          RAISE EXCEPTION
            'HR_AUDIT_APPEND_ONLY: HR audit events cannot be updated or deleted';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_prevent_hr_audit_mutation
          BEFORE UPDATE OR DELETE ON hr_audit_events
          FOR EACH ROW
          EXECUTE FUNCTION campusos_prevent_hr_audit_mutation();
        """
    )

    # 8. ENABLE + FORCE ROW LEVEL SECURITY across all HR tables
    hr_tables = (
        "hr_employee_number_counters",
        "employees",
        "faculty_profiles",
        "employee_employment_history",
        "hr_audit_events",
    )
    for tbl in hr_tables:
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

    # 9. Least-privilege grants for campusos_app (no DELETE; append-only history/audit)
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'campusos_app') THEN
            REVOKE ALL ON TABLE
              hr_employee_number_counters,
              employees,
              faculty_profiles,
              employee_employment_history,
              hr_audit_events
            FROM campusos_app;

            GRANT SELECT, INSERT, UPDATE ON TABLE
              hr_employee_number_counters,
              employees,
              faculty_profiles
            TO campusos_app;

            GRANT SELECT, INSERT ON TABLE
              employee_employment_history,
              hr_audit_events
            TO campusos_app;
          END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_prevent_hr_audit_mutation ON hr_audit_events;")
    op.execute("DROP FUNCTION IF EXISTS campusos_prevent_hr_audit_mutation();")
    op.execute("DROP TRIGGER IF EXISTS trg_set_hr_audit_created_txid ON hr_audit_events;")
    op.execute("DROP FUNCTION IF EXISTS campusos_set_hr_audit_created_txid();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_prevent_hr_history_mutation ON employee_employment_history;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_prevent_hr_history_mutation();")

    op.execute("DROP TRIGGER IF EXISTS trg_enforce_faculty_profile_rules ON faculty_profiles;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_faculty_profile_rules();")

    op.execute("DROP TRIGGER IF EXISTS trg_enforce_employee_rules ON employees;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_employee_rules();")

    hr_tables_rev = (
        "hr_audit_events",
        "employee_employment_history",
        "faculty_profiles",
        "employees",
        "hr_employee_number_counters",
    )
    for tbl in hr_tables_rev:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{tbl} ON {tbl};")
        op.execute(f"DROP POLICY IF EXISTS tenant_allow_app_{tbl} ON {tbl};")
        op.drop_table(tbl)

    conn = op.get_bind()
    hr_perm_ids = [p.id for p in HR_PERMISSION_CATALOG]
    conn.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_id = ANY(:ids)"),
        {"ids": hr_perm_ids},
    )
    conn.execute(
        sa.text("DELETE FROM permissions WHERE id = ANY(:ids)"),
        {"ids": hr_perm_ids},
    )
