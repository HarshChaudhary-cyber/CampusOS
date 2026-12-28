"""Student Services & Support Management Foundation (`CAMPUSOS-020`).

Revision ID: 20261228_0029
Revises: 20261227_0028
Create Date: 2026-12-28 11:10:00.000000+00:00

Tables created (all tenant-scoped with composite FKs + ENABLE/FORCE RLS):
- `student_service_counters`
- `student_service_categories`
- `student_service_requests`
- `student_service_messages`
- `student_service_assignments`
- `student_service_status_history`
- `student_service_audit_events`

Database integrity invariants:
- Least-privilege `campusos_app` grants: zero `DELETE`/`TRUNCATE`; `SELECT, INSERT`-only on
  append-only `student_service_messages`, `student_service_assignments`,
  `student_service_status_history`, and `student_service_audit_events`.
- Trigger `trg_enforce_student_service_request_rules`: blocks deletes, requires active
  category on INSERT, protects immutable keys (`tenant_id`, `request_number`, `student_id`,
  `requester_user_id`, `category_id`), enforces the finite lifecycle state machine, requires
  non-empty resolution details on `resolved`, rejects self-assignment, and validates active
  non-expired membership + scoped RBAC (`student_service.request.manage` or
  `student_service.request.respond` covering `NEW.department_id`) via `FOR SHARE` /
  `FOR SHARE OF mra` on `assigned_to_user_id`.
- Trigger `trg_enforce_student_service_message_rules`: blocks updates/deletes, rejects
  messages on terminal (`closed`, `withdrawn`, `cancelled`) requests, blocks `internal_note`
  from students, and validates staff message RBAC (`internal_note` vs `respond`).
- Deferred `xid8` triggers (`trg_verify_student_service_status_history`,
  `trg_verify_student_service_audit`) require same-transaction status history, assignment
  history, and audit events for lifecycle & assignment mutations.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.core.security import RoleKey
from app.modules.access.catalog import (
    ROLE_BY_KEY,
    STUDENT_SERVICES_PERMISSION_CATALOG,
    STUDENT_SERVICES_ROLE_PERMISSION_MATRIX,
)

revision: str = "20261228_0029"
down_revision: str | None = "20261227_0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    conn = op.get_bind()

    # 1. Seed Student Services permissions and deliberate role-permission mappings
    for perm in STUDENT_SERVICES_PERMISSION_CATALOG:
        conn.execute(
            sa.text(
                "INSERT INTO permissions (id, code, scope_category, description) "
                "VALUES (:id, :code, :scope_category, :description) "
                "ON CONFLICT (code) DO NOTHING"
            ),
            {
                "id": perm.id,
                "code": perm.code,
                "scope_category": perm.scope_category,
                "description": perm.description,
            },
        )

    perm_ids = {
        str(code): pid
        for code, pid in conn.execute(
            sa.text("SELECT code, id FROM permissions WHERE code = ANY(:codes)"),
            {"codes": [p.code for p in STUDENT_SERVICES_PERMISSION_CATALOG]},
        ).all()
    }
    role_ids = {str(k): rid for k, rid in conn.execute(sa.text("SELECT key, id FROM roles")).all()}

    for role_key, codes in STUDENT_SERVICES_ROLE_PERMISSION_MATRIX.items():
        rid = role_ids.get(role_key.value) or ROLE_BY_KEY[role_key].id
        for code in codes:
            pid = perm_ids[code]
            conn.execute(
                sa.text(
                    "INSERT INTO role_permissions (role_id, permission_id) "
                    "VALUES (:rid, :pid) ON CONFLICT DO NOTHING"
                ),
                {"rid": rid, "pid": pid},
            )

    # 2. student_service_counters
    op.create_table(
        "student_service_counters",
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
        sa.PrimaryKeyConstraint("id", name="pk_student_service_counters"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_ssvc_counters_tenant", ondelete="RESTRICT"
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "counter_type",
            "period_key",
            name="uq_ssvc_counters_tenant_type_period",
        ),
        sa.CheckConstraint("counter_type IN ('request')", name="ck_ssvc_counters_type"),
        sa.CheckConstraint("last_seq >= 0", name="ck_ssvc_counters_nonneg"),
    )

    # 3. student_service_categories
    op.create_table(
        "student_service_categories",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "default_priority", sa.String(length=16), nullable=False, server_default="normal"
        ),
        sa.Column("display_order", sa.Integer(), nullable=False, server_default="0"),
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
        sa.PrimaryKeyConstraint("id", name="pk_student_service_categories"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_ssvc_cat_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_ssvc_cat_tenant_dept",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_ssvc_cat_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_ssvc_cat_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_ssvc_cat_tenant_id"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_ssvc_cat_tenant_code"),
        sa.CheckConstraint("code = upper(btrim(code))", name="ck_ssvc_cat_code_norm"),
        sa.CheckConstraint("char_length(btrim(code)) >= 2", name="ck_ssvc_cat_code_len"),
        sa.CheckConstraint("char_length(btrim(name)) >= 2", name="ck_ssvc_cat_name_len"),
        sa.CheckConstraint(
            "default_priority IN ('low', 'normal', 'high', 'urgent')",
            name="ck_ssvc_cat_priority",
        ),
        sa.CheckConstraint("display_order >= 0", name="ck_ssvc_cat_order_nonneg"),
        sa.CheckConstraint("status IN ('active', 'inactive')", name="ck_ssvc_cat_status"),
    )
    op.create_index(
        "ix_ssvc_cat_tenant_status_order",
        "student_service_categories",
        ["tenant_id", "status", "display_order", "name"],
    )

    # 4. student_service_requests
    op.create_table(
        "student_service_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("request_number", sa.String(length=32), nullable=False),
        sa.Column("category_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("requester_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("assigned_to_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("assigned_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("priority", sa.String(length=16), nullable=False, server_default="normal"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="submitted"),
        sa.Column("resolution_summary", sa.Text(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column("reopen_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_reopened_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_student_service_requests"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_ssvc_req_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "category_id"],
            ["student_service_categories.tenant_id", "student_service_categories.id"],
            name="fk_ssvc_req_tenant_cat",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_ssvc_req_tenant_student",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["requester_user_id"],
            ["users.id"],
            name="fk_ssvc_req_requester",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_ssvc_req_tenant_dept",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["assigned_to_user_id"],
            ["users.id"],
            name="fk_ssvc_req_assignee",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["assigned_by_user_id"],
            ["users.id"],
            name="fk_ssvc_req_assigned_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["resolved_by_user_id"],
            ["users.id"],
            name="fk_ssvc_req_resolved_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["closed_by_user_id"],
            ["users.id"],
            name="fk_ssvc_req_closed_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_ssvc_req_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_ssvc_req_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_ssvc_req_tenant_id"),
        sa.UniqueConstraint("tenant_id", "request_number", name="uq_ssvc_req_tenant_number"),
        sa.CheckConstraint("char_length(btrim(subject)) >= 3", name="ck_ssvc_req_subject_len"),
        sa.CheckConstraint("char_length(btrim(description)) >= 10", name="ck_ssvc_req_desc_len"),
        sa.CheckConstraint(
            "priority IN ('low', 'normal', 'high', 'urgent')", name="ck_ssvc_req_priority"
        ),
        sa.CheckConstraint(
            "status IN ("
            "'submitted', 'triaged', 'in_progress', 'waiting_for_student', "
            "'resolved', 'closed', 'withdrawn', 'cancelled'"
            ")",
            name="ck_ssvc_req_status",
        ),
        sa.CheckConstraint("reopen_count >= 0", name="ck_ssvc_req_reopen_nonneg"),
    )
    op.create_index(
        "ix_ssvc_req_tenant_status_prio_created",
        "student_service_requests",
        ["tenant_id", "status", "priority", "created_at"],
    )
    op.create_index(
        "ix_ssvc_req_tenant_cat_status",
        "student_service_requests",
        ["tenant_id", "category_id", "status"],
    )
    op.create_index(
        "ix_ssvc_req_tenant_dept_status",
        "student_service_requests",
        ["tenant_id", "department_id", "status"],
    )
    op.create_index(
        "ix_ssvc_req_tenant_assignee_status",
        "student_service_requests",
        ["tenant_id", "assigned_to_user_id", "status"],
    )
    op.create_index(
        "ix_ssvc_req_tenant_student_created",
        "student_service_requests",
        ["tenant_id", "student_id", "created_at"],
    )

    # 5. student_service_messages (append-only)
    op.create_table(
        "student_service_messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("author_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("sender_role", sa.String(length=16), nullable=False),
        sa.Column("visibility", sa.String(length=24), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_student_service_messages"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_ssvc_msg_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "request_id"],
            ["student_service_requests.tenant_id", "student_service_requests.id"],
            name="fk_ssvc_msg_tenant_req",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["author_user_id"], ["users.id"], name="fk_ssvc_msg_author", ondelete="SET NULL"
        ),
        sa.CheckConstraint(
            "sender_role IN ('student', 'staff', 'system')", name="ck_ssvc_msg_sender"
        ),
        sa.CheckConstraint(
            "visibility IN ('public', 'internal_note')", name="ck_ssvc_msg_visibility"
        ),
        sa.CheckConstraint(
            "NOT (sender_role = 'student' AND visibility = 'internal_note')",
            name="ck_ssvc_msg_no_student_internal",
        ),
        sa.CheckConstraint("char_length(btrim(body)) >= 1", name="ck_ssvc_msg_body_nonempty"),
    )
    op.create_index(
        "ix_ssvc_msg_tenant_req_created",
        "student_service_messages",
        ["tenant_id", "request_id", "created_at"],
    )

    # 6. student_service_assignments (append-only assignment history + xid8)
    op.create_table(
        "student_service_assignments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=24), nullable=False),
        sa.Column("from_department_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("to_department_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("from_assignee_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("to_assignee_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_txid", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_student_service_assignments"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_ssvc_assign_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "request_id"],
            ["student_service_requests.tenant_id", "student_service_requests.id"],
            name="fk_ssvc_assign_tenant_req",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "from_department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_ssvc_assign_from_dept",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "to_department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_ssvc_assign_to_dept",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["from_assignee_user_id"],
            ["users.id"],
            name="fk_ssvc_assign_from_user",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["to_assignee_user_id"],
            ["users.id"],
            name="fk_ssvc_assign_to_user",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_ssvc_assign_actor",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "event_type IN ('assigned', 'reassigned', 'unassigned')",
            name="ck_ssvc_assign_type",
        ),
    )
    op.execute(
        "ALTER TABLE student_service_assignments "
        "ALTER COLUMN created_txid TYPE xid8 USING NULL::xid8, "
        "ALTER COLUMN created_txid SET DEFAULT pg_current_xact_id();"
    )
    op.create_index(
        "ix_ssvc_assign_tenant_req_created",
        "student_service_assignments",
        ["tenant_id", "request_id", "created_at"],
    )

    # 7. student_service_status_history (append-only + xid8)
    op.create_table(
        "student_service_status_history",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("from_status", sa.String(length=32), nullable=True),
        sa.Column("to_status", sa.String(length=32), nullable=False),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_txid", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_student_service_status_history"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_ssvc_hist_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "request_id"],
            ["student_service_requests.tenant_id", "student_service_requests.id"],
            name="fk_ssvc_hist_tenant_req",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"], ["users.id"], name="fk_ssvc_hist_actor", ondelete="SET NULL"
        ),
    )
    op.execute(
        "ALTER TABLE student_service_status_history "
        "ALTER COLUMN created_txid TYPE xid8 USING NULL::xid8, "
        "ALTER COLUMN created_txid SET DEFAULT pg_current_xact_id();"
    )
    op.create_index(
        "ix_ssvc_hist_tenant_req_created",
        "student_service_status_history",
        ["tenant_id", "request_id", "created_at"],
    )

    # 8. student_service_audit_events (append-only + xid8)
    op.create_table(
        "student_service_audit_events",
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
        sa.PrimaryKeyConstraint("id", name="pk_student_service_audit_events"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_ssvc_audit_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"], ["users.id"], name="fk_ssvc_audit_actor", ondelete="SET NULL"
        ),
        sa.CheckConstraint(
            "entity_type IN ('category', 'request', 'message', 'assignment')",
            name="ck_ssvc_audit_entity_type",
        ),
    )
    op.execute(
        "ALTER TABLE student_service_audit_events "
        "ALTER COLUMN created_txid TYPE xid8 USING NULL::xid8, "
        "ALTER COLUMN created_txid SET DEFAULT pg_current_xact_id();"
    )
    op.create_index(
        "ix_ssvc_audit_tenant_created",
        "student_service_audit_events",
        ["tenant_id", "created_at"],
    )
    op.create_index(
        "ix_ssvc_audit_tenant_entity",
        "student_service_audit_events",
        ["tenant_id", "entity_type", "entity_id"],
    )

    # 9. Triggers & PostgreSQL integrity rules
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_ssvc_category_rules()
        RETURNS TRIGGER AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'STUDENT_SERVICE_DELETE_PROHIBITED: categories cannot be deleted';
          END IF;
          NEW.code := upper(btrim(NEW.code));
          IF TG_OP = 'UPDATE' AND (
            NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
            OR NEW.code IS DISTINCT FROM OLD.code
          ) THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_IMMUTABLE_KEY: category tenant_id and code are immutable';
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_ssvc_category_rules
          BEFORE INSERT OR UPDATE OR DELETE ON student_service_categories
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_ssvc_category_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_ssvc_request_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          cat_status TEXT;
          stu_user_id UUID;
          assignee_mem_id UUID;
          assignee_mra_id UUID;
          transition_ok BOOLEAN := FALSE;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'STUDENT_SERVICE_DELETE_PROHIBITED: requests cannot be deleted';
          END IF;

          IF TG_OP = 'INSERT' THEN
            IF NEW.status <> 'submitted' THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_INVALID_TRANSITION: new requests must start in submitted';
            END IF;
            IF NEW.assigned_to_user_id IS NOT NULL
               OR NEW.resolved_at IS NOT NULL
               OR NEW.closed_at IS NOT NULL
               OR NEW.withdrawn_at IS NOT NULL
               OR NEW.cancelled_at IS NOT NULL THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_INVALID_TRANSITION: initial request cannot pre-assign or close';
            END IF;

            SELECT c.status INTO cat_status
            FROM student_service_categories c
            WHERE c.tenant_id = NEW.tenant_id AND c.id = NEW.category_id
            FOR SHARE;

            IF cat_status IS NULL OR cat_status <> 'active' THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_CATEGORY_INACTIVE: selected category is inactive or missing';
            END IF;

            SELECT s.user_id INTO stu_user_id
            FROM students s
            WHERE s.tenant_id = NEW.tenant_id AND s.id = NEW.student_id
            FOR SHARE;

            IF stu_user_id IS NULL OR stu_user_id IS DISTINCT FROM NEW.requester_user_id THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_STUDENT_MISMATCH: request owner does not match linked student';
            END IF;
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.request_number IS DISTINCT FROM OLD.request_number
               OR NEW.student_id IS DISTINCT FROM OLD.student_id
               OR NEW.requester_user_id IS DISTINCT FROM OLD.requester_user_id
               OR NEW.category_id IS DISTINCT FROM OLD.category_id THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_IMMUTABLE_KEY: request identity keys are immutable';
            END IF;

            IF NEW.status IS DISTINCT FROM OLD.status THEN
              transition_ok := CASE OLD.status
                WHEN 'submitted' THEN NEW.status IN (
                  'triaged', 'in_progress', 'waiting_for_student',
                  'resolved', 'withdrawn', 'cancelled'
                )
                WHEN 'triaged' THEN NEW.status IN (
                  'in_progress', 'waiting_for_student',
                  'resolved', 'withdrawn', 'cancelled'
                )
                WHEN 'in_progress' THEN NEW.status IN (
                  'waiting_for_student', 'resolved', 'withdrawn', 'cancelled'
                )
                WHEN 'waiting_for_student' THEN NEW.status IN (
                  'in_progress', 'resolved', 'withdrawn', 'cancelled'
                )
                WHEN 'resolved' THEN NEW.status IN ('closed', 'in_progress')
                ELSE FALSE
              END;
              IF NOT COALESCE(transition_ok, FALSE) THEN
                RAISE EXCEPTION
                  'STUDENT_SERVICE_INVALID_TRANSITION: cannot move request from % to %',
                  OLD.status,
                  NEW.status;
              END IF;
            END IF;

            IF NEW.status = 'resolved' THEN
              IF NEW.resolution_summary IS NULL
                 OR char_length(btrim(NEW.resolution_summary)) < 5
                 OR NEW.resolved_at IS NULL
                 OR NEW.resolved_by_user_id IS NULL THEN
                RAISE EXCEPTION
                  'STUDENT_SERVICE_RESOLUTION_REQUIRED: resolved state needs summary and actor';
              END IF;
            END IF;

            IF NEW.status = 'closed'
               AND (NEW.closed_at IS NULL OR NEW.closed_by_user_id IS NULL) THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_RESOLUTION_REQUIRED: closed state needs closing actor/timestamp';
            END IF;

            IF (
              NEW.assigned_to_user_id IS NOT NULL
              AND (
                NEW.assigned_to_user_id IS DISTINCT FROM OLD.assigned_to_user_id
                OR NEW.department_id IS DISTINCT FROM OLD.department_id
              )
            ) THEN
              IF NEW.assigned_to_user_id = NEW.requester_user_id THEN
                RAISE EXCEPTION
                  'STUDENT_SERVICE_SELF_ASSIGNMENT_FORBIDDEN: '
                  'request owner cannot be assigned to own request';
              END IF;

              SELECT im.id INTO assignee_mem_id
              FROM institutional_memberships im
              WHERE im.tenant_id = NEW.tenant_id
                AND im.user_id = NEW.assigned_to_user_id
                AND im.status = 'active'
                AND (im.starts_at IS NULL OR im.starts_at <= now())
                AND (im.ends_at IS NULL OR im.ends_at > now())
              FOR SHARE;

              IF assignee_mem_id IS NULL THEN
                RAISE EXCEPTION
                  'STUDENT_SERVICE_INVALID_ASSIGNEE_MEMBERSHIP: '
                  'assignee must hold an active institutional membership in this tenant';
              END IF;

              SELECT mra.id INTO assignee_mra_id
              FROM membership_role_assignments mra
              JOIN roles r
                ON r.id = mra.role_id
               AND r.scope_category = 'institutional'
              JOIN role_permissions rp
                ON rp.role_id = r.id
              JOIN permissions p
                ON p.id = rp.permission_id
               AND p.code IN ('student_service.request.manage', 'student_service.request.respond')
               AND p.scope_category = 'institutional'
              WHERE mra.tenant_id = NEW.tenant_id
                AND mra.membership_id = assignee_mem_id
                AND mra.revoked_at IS NULL
                AND (
                  (mra.scope_type = 'INSTITUTION' AND mra.scope_id IS NULL)
                  OR (
                    NEW.department_id IS NOT NULL
                    AND mra.scope_type = 'DEPARTMENT'
                    AND mra.scope_id = NEW.department_id
                  )
                )
              ORDER BY
                CASE mra.scope_type WHEN 'INSTITUTION' THEN 0 ELSE 1 END,
                mra.id
              LIMIT 1
              FOR SHARE OF mra;

              IF assignee_mra_id IS NULL THEN
                RAISE EXCEPTION
                  'STUDENT_SERVICE_ASSIGNEE_PERMISSION_DENIED: '
                  'assignee lacks student service handling permission for target scope';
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
        CREATE TRIGGER trg_enforce_ssvc_request_rules
          BEFORE INSERT OR UPDATE OR DELETE ON student_service_requests
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_ssvc_request_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_ssvc_message_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          req_status TEXT;
          req_dept UUID;
          req_uid UUID;
          staff_mem_id UUID;
          staff_mra_id UUID;
          req_perm TEXT;
        BEGIN
          IF TG_OP IN ('UPDATE', 'DELETE') THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_MESSAGE_APPEND_ONLY: messages are immutable append-only records';
          END IF;

          SELECT r.status, r.department_id, r.requester_user_id
          INTO req_status, req_dept, req_uid
          FROM student_service_requests r
          WHERE r.tenant_id = NEW.tenant_id AND r.id = NEW.request_id
          FOR SHARE;

          IF req_status IS NULL THEN
            RAISE EXCEPTION 'STUDENT_SERVICE_REQUEST_NOT_FOUND: parent request not in tenant';
          END IF;

          IF req_status IN ('closed', 'withdrawn', 'cancelled') THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_REQUEST_CLOSED: cannot post messages to terminal status %',
              req_status;
          END IF;

          IF NEW.sender_role = 'student' THEN
            IF NEW.visibility = 'internal_note' THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_INTERNAL_NOTE_FORBIDDEN: students cannot create internal notes';
            END IF;
            IF NEW.author_user_id IS NULL OR NEW.author_user_id IS DISTINCT FROM req_uid THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_OWNERSHIP_REQUIRED: student messages must match requester';
            END IF;
          ELSIF NEW.sender_role = 'staff' THEN
            IF NEW.author_user_id IS NULL THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_STAFF_PERMISSION_DENIED: staff message requires actor_user_id';
            END IF;

            SELECT im.id INTO staff_mem_id
            FROM institutional_memberships im
            WHERE im.tenant_id = NEW.tenant_id
              AND im.user_id = NEW.author_user_id
              AND im.status = 'active'
              AND (im.starts_at IS NULL OR im.starts_at <= now())
              AND (im.ends_at IS NULL OR im.ends_at > now())
            FOR SHARE;

            IF staff_mem_id IS NULL THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_STAFF_PERMISSION_DENIED: '
                'staff message author lacks active membership';
            END IF;

            req_perm := CASE NEW.visibility
              WHEN 'internal_note' THEN 'student_service.request.internal_note'
              ELSE 'student_service.request.respond'
            END;

            SELECT mra.id INTO staff_mra_id
            FROM membership_role_assignments mra
            JOIN roles r
              ON r.id = mra.role_id
             AND r.scope_category = 'institutional'
            JOIN role_permissions rp
              ON rp.role_id = r.id
            JOIN permissions p
              ON p.id = rp.permission_id
             AND p.code = req_perm
             AND p.scope_category = 'institutional'
            WHERE mra.tenant_id = NEW.tenant_id
              AND mra.membership_id = staff_mem_id
              AND mra.revoked_at IS NULL
              AND (
                (mra.scope_type = 'INSTITUTION' AND mra.scope_id IS NULL)
                OR (
                  req_dept IS NOT NULL
                  AND mra.scope_type = 'DEPARTMENT'
                  AND mra.scope_id = req_dept
                )
              )
            LIMIT 1
            FOR SHARE OF mra;

            IF staff_mra_id IS NULL THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_STAFF_PERMISSION_DENIED: '
                'author lacks % permission for request scope',
                req_perm;
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_ssvc_message_rules
          BEFORE INSERT OR UPDATE OR DELETE ON student_service_messages
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_ssvc_message_rules();
        """
    )

    # Append-only & xid8 triggers on assignments, status_history, audit_events
    for tbl, fn_prefix, err_code in (
        ("student_service_assignments", "ssvc_assign", "STUDENT_SERVICE_ASSIGNMENT_APPEND_ONLY"),
        ("student_service_status_history", "ssvc_hist", "STUDENT_SERVICE_HISTORY_APPEND_ONLY"),
        ("student_service_audit_events", "ssvc_audit", "STUDENT_SERVICE_AUDIT_APPEND_ONLY"),
    ):
        op.execute(
            f"""
            CREATE OR REPLACE FUNCTION campusos_set_{fn_prefix}_txid()
            RETURNS TRIGGER AS $$
            BEGIN
              NEW.created_txid := pg_current_xact_id();
              RETURN NEW;
            END;
            $$ LANGUAGE plpgsql;
            """
        )
        op.execute(
            f"""
            CREATE TRIGGER trg_set_{fn_prefix}_txid
              BEFORE INSERT ON {tbl}
              FOR EACH ROW
              EXECUTE FUNCTION campusos_set_{fn_prefix}_txid();
            """
        )
        op.execute(
            f"""
            CREATE OR REPLACE FUNCTION campusos_prevent_{fn_prefix}_mutation()
            RETURNS TRIGGER AS $$
            BEGIN
              RAISE EXCEPTION '{err_code}: {tbl} is strictly append-only';
            END;
            $$ LANGUAGE plpgsql;
            """
        )
        op.execute(
            f"""
            CREATE TRIGGER trg_prevent_{fn_prefix}_mutation
              BEFORE UPDATE OR DELETE ON {tbl}
              FOR EACH ROW
              EXECUTE FUNCTION campusos_prevent_{fn_prefix}_mutation();
            """
        )

    # Deferred history verification on request create / status change
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_ssvc_request_history()
        RETURNS TRIGGER AS $$
        DECLARE
          has_hist BOOLEAN;
        BEGIN
          IF TG_OP = 'UPDATE' AND OLD.status IS NOT DISTINCT FROM NEW.status THEN
            RETURN NEW;
          END IF;

          SELECT EXISTS (
            SELECT 1
            FROM student_service_status_history h
            WHERE h.tenant_id = NEW.tenant_id
              AND h.request_id = NEW.id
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
              'STUDENT_SERVICE_HISTORY_REQUIRED: transition requires same-tx history';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_verify_ssvc_request_history
          AFTER INSERT OR UPDATE OF status ON student_service_requests
          DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW
          EXECUTE FUNCTION campusos_verify_ssvc_request_history();
        """
    )

    # Deferred audit + assignment pairing on request create / status / assignment mutation
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_ssvc_request_audit()
        RETURNS TRIGGER AS $$
        DECLARE
          has_audit BOOLEAN;
          has_assign BOOLEAN;
        BEGIN
          IF TG_OP = 'UPDATE'
             AND OLD.status IS NOT DISTINCT FROM NEW.status
             AND OLD.assigned_to_user_id IS NOT DISTINCT FROM NEW.assigned_to_user_id
             AND OLD.department_id IS NOT DISTINCT FROM NEW.department_id THEN
            RETURN NEW;
          END IF;

          SELECT EXISTS (
            SELECT 1
            FROM student_service_audit_events e
            WHERE e.tenant_id = NEW.tenant_id
              AND e.entity_type = 'request'
              AND e.entity_id = NEW.id
              AND e.created_txid IS NOT NULL
              AND e.created_txid = pg_current_xact_id()
          ) INTO has_audit;

          IF NOT COALESCE(has_audit, FALSE) THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_AUDIT_REQUIRED: request mutation requires same-tx audit';
          END IF;

          IF TG_OP = 'UPDATE' AND (
            OLD.assigned_to_user_id IS DISTINCT FROM NEW.assigned_to_user_id
            OR OLD.department_id IS DISTINCT FROM NEW.department_id
          ) THEN
            SELECT EXISTS (
              SELECT 1
              FROM student_service_assignments a
              WHERE a.tenant_id = NEW.tenant_id
                AND a.request_id = NEW.id
                AND a.created_txid IS NOT NULL
                AND a.created_txid = pg_current_xact_id()
                AND a.from_assignee_user_id IS NOT DISTINCT FROM OLD.assigned_to_user_id
                AND a.to_assignee_user_id IS NOT DISTINCT FROM NEW.assigned_to_user_id
                AND a.from_department_id IS NOT DISTINCT FROM OLD.department_id
                AND a.to_department_id IS NOT DISTINCT FROM NEW.department_id
            ) INTO has_assign;

            IF NOT COALESCE(has_assign, FALSE) THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ASSIGNMENT_LOG_REQUIRED: assignment change requires same-tx log';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_verify_ssvc_request_audit
          AFTER INSERT OR UPDATE ON student_service_requests
          DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW
          EXECUTE FUNCTION campusos_verify_ssvc_request_audit();
        """
    )

    # 10. Enable & Force RLS across all 7 tables
    ssvc_tables = (
        "student_service_counters",
        "student_service_categories",
        "student_service_requests",
        "student_service_messages",
        "student_service_assignments",
        "student_service_status_history",
        "student_service_audit_events",
    )
    for tbl in ssvc_tables:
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

    # 11. Least-privilege runtime grants for campusos_app
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'campusos_app') THEN
            REVOKE ALL ON TABLE
              student_service_counters,
              student_service_categories,
              student_service_requests,
              student_service_messages,
              student_service_assignments,
              student_service_status_history,
              student_service_audit_events
            FROM campusos_app;

            GRANT SELECT, INSERT, UPDATE ON TABLE
              student_service_counters,
              student_service_categories,
              student_service_requests
            TO campusos_app;

            GRANT SELECT, INSERT ON TABLE
              student_service_messages,
              student_service_assignments,
              student_service_status_history,
              student_service_audit_events
            TO campusos_app;
          END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_verify_ssvc_request_audit ON student_service_requests;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_verify_ssvc_request_audit();")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_verify_ssvc_request_history ON student_service_requests;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_verify_ssvc_request_history();")

    for tbl, fn_prefix in (
        ("student_service_audit_events", "ssvc_audit"),
        ("student_service_status_history", "ssvc_hist"),
        ("student_service_assignments", "ssvc_assign"),
    ):
        op.execute(f"DROP TRIGGER IF EXISTS trg_prevent_{fn_prefix}_mutation ON {tbl};")
        op.execute(f"DROP FUNCTION IF EXISTS campusos_prevent_{fn_prefix}_mutation();")
        op.execute(f"DROP TRIGGER IF EXISTS trg_set_{fn_prefix}_txid ON {tbl};")
        op.execute(f"DROP FUNCTION IF EXISTS campusos_set_{fn_prefix}_txid();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_ssvc_message_rules ON student_service_messages;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_ssvc_message_rules();")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_ssvc_request_rules ON student_service_requests;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_ssvc_request_rules();")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_ssvc_category_rules ON student_service_categories;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_ssvc_category_rules();")

    ssvc_tables_rev = (
        "student_service_audit_events",
        "student_service_status_history",
        "student_service_assignments",
        "student_service_messages",
        "student_service_requests",
        "student_service_categories",
        "student_service_counters",
    )
    for tbl in ssvc_tables_rev:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{tbl} ON {tbl};")
        op.execute(f"DROP POLICY IF EXISTS tenant_allow_app_{tbl} ON {tbl};")
        op.drop_table(tbl)

    conn = op.get_bind()
    ssvc_perm_ids = [p.id for p in STUDENT_SERVICES_PERMISSION_CATALOG]
    conn.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_id = ANY(:ids)").bindparams(
            sa.bindparam(
                "ids", ssvc_perm_ids, type_=postgresql.ARRAY(postgresql.UUID(as_uuid=True))
            )
        )
    )
    conn.execute(
        sa.text("DELETE FROM permissions WHERE id = ANY(:ids)").bindparams(
            sa.bindparam(
                "ids", ssvc_perm_ids, type_=postgresql.ARRAY(postgresql.UUID(as_uuid=True))
            )
        )
    )
    _ = RoleKey  # keep RoleKey referenced cleanly
