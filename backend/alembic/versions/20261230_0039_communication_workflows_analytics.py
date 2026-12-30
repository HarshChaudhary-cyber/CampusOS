"""Communication, Workflows & Analytics foundation schema and security triggers.

Revision ID: 20261230_0039
Revises: 20261230_0038
Create Date: 2026-12-30 22:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.modules.access.catalog import (
    COMMS_WORKFLOW_ANALYTICS_PERMISSION_CATALOG,
    COMMS_WORKFLOW_ANALYTICS_ROLE_PERMISSION_MATRIX,
    ROLE_BY_KEY,
)

# revision identifiers, used by Alembic.
revision: str = "20261230_0039"
down_revision: str | None = "20261230_0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INSTITUTIONAL_ROLE_CHECK = (
    "('university_admin', 'registrar', 'department_head', 'faculty', 'exam_controller', "
    "'finance_staff', 'hr_staff', 'placement_staff', 'student', 'parent_guardian', "
    "'librarian', 'hostel_warden', 'transport_admin', 'lab_manager', "
    "'research_coordinator', 'student_support_staff', 'maintenance_staff')"
)

_ALL_CWF_TABLES: tuple[str, ...] = (
    "comms_workflow_counters",
    "workflow_definitions",
    "workflow_steps",
    "workflow_instances",
    "workflow_tasks",
    "workflow_history",
    "comms_announcements",
    "comms_announcement_audiences",
    "comms_announcement_reads",
    "comms_notification_preferences",
    "comms_notifications",
    "comms_workflow_audit_events",
)

_MUTABLE_NO_DELETE_TABLES: tuple[str, ...] = (
    "comms_workflow_counters",
    "workflow_definitions",
    "workflow_instances",
    "workflow_tasks",
    "comms_announcements",
    "comms_announcement_reads",
    "comms_notification_preferences",
    "comms_notifications",
)

_MUTABLE_DRAFT_CHILD_TABLES: tuple[str, ...] = (
    "workflow_steps",
    "comms_announcement_audiences",
)

_APPEND_ONLY_TABLES: tuple[tuple[str, str, str], ...] = (
    ("workflow_history", "cwf_wf_hist", "CWF_WF_HISTORY_APPEND_ONLY"),
    ("comms_workflow_audit_events", "cwf_audit", "CWF_AUDIT_APPEND_ONLY"),
)


def upgrade() -> None:
    conn = op.get_bind()

    # 1. Seed Communication, Workflows & Analytics permissions and deliberate role mappings
    for perm in COMMS_WORKFLOW_ANALYTICS_PERMISSION_CATALOG:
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

    all_needed_codes = list(
        {
            *(p.code for p in COMMS_WORKFLOW_ANALYTICS_PERMISSION_CATALOG),
            *(
                code
                for codes in COMMS_WORKFLOW_ANALYTICS_ROLE_PERMISSION_MATRIX.values()
                for code in codes
            ),
        }
    )
    perm_ids = {
        str(code): pid
        for code, pid in conn.execute(
            sa.text("SELECT code, id FROM permissions WHERE code = ANY(:codes)"),
            {"codes": all_needed_codes},
        ).all()
    }
    role_ids = {str(k): rid for k, rid in conn.execute(sa.text("SELECT key, id FROM roles")).all()}

    for role_key, codes in COMMS_WORKFLOW_ANALYTICS_ROLE_PERMISSION_MATRIX.items():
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

    # 2. comms_workflow_counters
    op.create_table(
        "comms_workflow_counters",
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
        sa.PrimaryKeyConstraint("id", name="pk_comms_workflow_counters"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_cwf_counters_tenant", ondelete="RESTRICT"
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "counter_type",
            "period_key",
            name="uq_cwf_counters_tenant_type_period",
        ),
        sa.CheckConstraint(
            "counter_type IN ('announcement', 'workflow_instance')",
            name="ck_cwf_counters_type",
        ),
        sa.CheckConstraint("last_seq >= 0", name="ck_cwf_counters_nonneg"),
    )

    # 3. workflow_definitions
    op.create_table(
        "workflow_definitions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("definition_key", sa.String(length=64), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("target_domain", sa.String(length=32), nullable=False, server_default="general"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="draft"),
        sa.Column(
            "require_maker_checker",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("sla_hours", sa.Integer(), nullable=False, server_default="72"),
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
        sa.PrimaryKeyConstraint("id", name="pk_workflow_definitions"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_wf_def_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"], name="fk_wf_def_created_by", ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"], ["users.id"], name="fk_wf_def_updated_by", ondelete="SET NULL"
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_wf_def_tenant_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "definition_key",
            "version_number",
            name="uq_wf_def_tenant_key_ver",
        ),
        sa.CheckConstraint("char_length(btrim(definition_key)) >= 3", name="ck_wf_def_key_len"),
        sa.CheckConstraint("definition_key ~ '^[a-z0-9_.-]+$'", name="ck_wf_def_key_fmt"),
        sa.CheckConstraint("version_number >= 1", name="ck_wf_def_ver_pos"),
        sa.CheckConstraint("char_length(btrim(name)) >= 3", name="ck_wf_def_name_len"),
        sa.CheckConstraint(
            "target_domain IN ("
            "'admissions', 'examinations', 'finance', 'research', 'announcement', 'general'"
            ")",
            name="ck_wf_def_domain",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'active', 'deprecated')",
            name="ck_wf_def_status",
        ),
        sa.CheckConstraint("sla_hours >= 1 AND sla_hours <= 8760", name="ck_wf_def_sla_range"),
    )
    op.create_index(
        "uq_wf_def_one_active_per_key",
        "workflow_definitions",
        ["tenant_id", "definition_key"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_index(
        "ix_wf_def_tenant_domain_status",
        "workflow_definitions",
        ["tenant_id", "target_domain", "status"],
    )

    # 4. workflow_steps
    op.create_table(
        "workflow_steps",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("definition_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("step_order", sa.Integer(), nullable=False),
        sa.Column("step_key", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("assignment_type", sa.String(length=24), nullable=False),
        sa.Column("assigned_role_key", sa.String(length=64), nullable=True),
        sa.Column("assigned_department_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("assigned_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("required_domain_permission", sa.String(length=100), nullable=True),
        sa.Column("min_approvals", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "allow_return_for_correction",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("escalation_hours", sa.Integer(), nullable=True),
        sa.Column("escalate_to_role_key", sa.String(length=64), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_workflow_steps"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_wf_step_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "definition_id"],
            ["workflow_definitions.tenant_id", "workflow_definitions.id"],
            name="fk_wf_step_tenant_def",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "assigned_department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_wf_step_tenant_dept",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["assigned_user_id"], ["users.id"], name="fk_wf_step_user", ondelete="RESTRICT"
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_wf_step_tenant_id"),
        sa.UniqueConstraint(
            "tenant_id", "definition_id", "step_order", name="uq_wf_step_tenant_def_order"
        ),
        sa.CheckConstraint("step_order >= 1", name="ck_wf_step_order_pos"),
        sa.CheckConstraint("char_length(btrim(step_key)) >= 2", name="ck_wf_step_key_len"),
        sa.CheckConstraint("char_length(btrim(name)) >= 2", name="ck_wf_step_name_len"),
        sa.CheckConstraint(
            "assignment_type IN ('role', 'department_role', 'specific_user')",
            name="ck_wf_step_assign_type",
        ),
        sa.CheckConstraint(
            "(assignment_type = 'specific_user' AND assigned_user_id IS NOT NULL "
            "AND assigned_role_key IS NULL) "
            "OR (assignment_type = 'role' AND assigned_role_key IS NOT NULL "
            "AND assigned_user_id IS NULL) "
            "OR (assignment_type = 'department_role' AND assigned_role_key IS NOT NULL "
            "AND assigned_user_id IS NULL)",
            name="ck_wf_step_assign_target",
        ),
        sa.CheckConstraint(
            f"assigned_role_key IS NULL OR assigned_role_key IN {_INSTITUTIONAL_ROLE_CHECK}",
            name="ck_wf_step_role_valid",
        ),
        sa.CheckConstraint(
            f"escalate_to_role_key IS NULL OR escalate_to_role_key IN {_INSTITUTIONAL_ROLE_CHECK}",
            name="ck_wf_step_esc_role_valid",
        ),
        sa.CheckConstraint("min_approvals >= 1 AND min_approvals <= 5", name="ck_wf_step_min_app"),
        sa.CheckConstraint(
            "escalation_hours IS NULL OR (escalation_hours >= 1 AND escalation_hours <= 8760)",
            name="ck_wf_step_esc_hours",
        ),
    )

    # 5. workflow_instances
    op.create_table(
        "workflow_instances",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("instance_code", sa.String(length=32), nullable=False),
        sa.Column("definition_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("definition_version", sa.Integer(), nullable=False),
        sa.Column("target_domain", sa.String(length=32), nullable=False),
        sa.Column("entity_type", sa.String(length=40), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="in_progress"),
        sa.Column("current_step_order", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("requester_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("requester_membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_reason", sa.Text(), nullable=True),
        sa.Column("cancelled_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_workflow_instances"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_wf_inst_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "definition_id"],
            ["workflow_definitions.tenant_id", "workflow_definitions.id"],
            name="fk_wf_inst_tenant_def",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_wf_inst_tenant_dept",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "requester_membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_wf_inst_tenant_req_mem",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["requester_user_id"], ["users.id"], name="fk_wf_inst_req_user", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["cancelled_by_user_id"], ["users.id"], name="fk_wf_inst_cancel_by", ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"], ["users.id"], name="fk_wf_inst_updated_by", ondelete="SET NULL"
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_wf_inst_tenant_id"),
        sa.UniqueConstraint("tenant_id", "instance_code", name="uq_wf_inst_tenant_code"),
        sa.CheckConstraint("definition_version >= 1", name="ck_wf_inst_def_ver_pos"),
        sa.CheckConstraint(
            "target_domain IN ("
            "'admissions', 'examinations', 'finance', 'research', 'announcement', 'general'"
            ")",
            name="ck_wf_inst_domain",
        ),
        sa.CheckConstraint(
            "entity_type IN ("
            "'comms_announcement', 'admission_application', 'examination', "
            "'fee_payment', 'research_proposal', 'institutional_request'"
            ")",
            name="ck_wf_inst_entity_type",
        ),
        sa.CheckConstraint("char_length(btrim(title)) >= 3", name="ck_wf_inst_title_len"),
        sa.CheckConstraint(
            "status IN ("
            "'in_progress', 'returned_for_correction', 'approved', 'rejected', 'cancelled'"
            ")",
            name="ck_wf_inst_status",
        ),
        sa.CheckConstraint("current_step_order >= 1", name="ck_wf_inst_step_pos"),
        sa.CheckConstraint(
            "(status IN ('approved', 'rejected', 'cancelled') AND completed_at IS NOT NULL) "
            "OR (status IN ('in_progress', 'returned_for_correction') AND completed_at IS NULL)",
            name="ck_wf_inst_completion_lifecycle",
        ),
    )
    op.create_index(
        "uq_wf_inst_active_entity",
        "workflow_instances",
        ["tenant_id", "entity_type", "entity_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('in_progress', 'returned_for_correction')"),
    )
    op.create_index(
        "ix_wf_inst_tenant_status_domain",
        "workflow_instances",
        ["tenant_id", "status", "target_domain"],
    )
    op.create_index(
        "ix_wf_inst_tenant_dept_status",
        "workflow_instances",
        ["tenant_id", "department_id", "status"],
    )

    # 6. workflow_tasks
    op.create_table(
        "workflow_tasks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("instance_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("step_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("step_order", sa.Integer(), nullable=False),
        sa.Column("assignment_type", sa.String(length=24), nullable=False),
        sa.Column("assigned_role_key", sa.String(length=64), nullable=True),
        sa.Column("assigned_department_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("assigned_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("required_domain_permission", sa.String(length=100), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="pending"),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("escalated_to_role_key", sa.String(length=64), nullable=True),
        sa.Column("escalation_reason", sa.Text(), nullable=True),
        sa.Column("acted_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("acted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_comment", sa.Text(), nullable=True),
        sa.Column("decision_reason", sa.String(length=255), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_workflow_tasks"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_wf_task_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "instance_id"],
            ["workflow_instances.tenant_id", "workflow_instances.id"],
            name="fk_wf_task_tenant_inst",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "step_id"],
            ["workflow_steps.tenant_id", "workflow_steps.id"],
            name="fk_wf_task_tenant_step",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "assigned_department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_wf_task_tenant_dept",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["assigned_user_id"], ["users.id"], name="fk_wf_task_assign_user", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["acted_by_user_id"], ["users.id"], name="fk_wf_task_acted_by", ondelete="SET NULL"
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_wf_task_tenant_id"),
        sa.CheckConstraint("step_order >= 1", name="ck_wf_task_step_pos"),
        sa.CheckConstraint(
            "assignment_type IN ('role', 'department_role', 'specific_user')",
            name="ck_wf_task_assign_type",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'returned', 'cancelled', 'escalated')",
            name="ck_wf_task_status",
        ),
        sa.CheckConstraint(
            "(status IN ('approved', 'rejected', 'returned') "
            "AND acted_by_user_id IS NOT NULL AND acted_at IS NOT NULL) "
            "OR status IN ('pending', 'cancelled', 'escalated')",
            name="ck_wf_task_action_metadata",
        ),
    )
    op.create_index(
        "uq_wf_task_one_open_per_instance",
        "workflow_tasks",
        ["tenant_id", "instance_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'escalated')"),
    )
    op.create_index(
        "ix_wf_task_tenant_status_due",
        "workflow_tasks",
        ["tenant_id", "status", "due_at"],
    )
    op.create_index(
        "ix_wf_task_tenant_assign_role",
        "workflow_tasks",
        ["tenant_id", "assigned_role_key", "assigned_department_id", "status"],
    )
    op.create_index(
        "ix_wf_task_tenant_assign_user",
        "workflow_tasks",
        ["tenant_id", "assigned_user_id", "status"],
    )

    # 7. workflow_history (append-only, xid8 created_txid)
    conn.execute(
        sa.text(
            """
            CREATE TABLE workflow_history (
              id UUID NOT NULL,
              tenant_id UUID NOT NULL,
              instance_id UUID NOT NULL,
              task_id UUID NULL,
              event_type VARCHAR(32) NOT NULL,
              from_status VARCHAR(32) NULL,
              to_status VARCHAR(32) NOT NULL,
              step_order INTEGER NOT NULL DEFAULT 1,
              actor_user_id UUID NOT NULL,
              comment TEXT NULL,
              reason VARCHAR(255) NULL,
              snapshot_json JSONB NOT NULL DEFAULT '{}'::jsonb,
              created_txid xid8 NULL DEFAULT pg_current_xact_id(),
              created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
              CONSTRAINT pk_workflow_history PRIMARY KEY (id),
              CONSTRAINT fk_wf_hist_tenant
                FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE RESTRICT,
              CONSTRAINT fk_wf_hist_tenant_inst
                FOREIGN KEY (tenant_id, instance_id)
                REFERENCES workflow_instances(tenant_id, id) ON DELETE RESTRICT,
              CONSTRAINT fk_wf_hist_tenant_task
                FOREIGN KEY (tenant_id, task_id)
                REFERENCES workflow_tasks(tenant_id, id) ON DELETE RESTRICT,
              CONSTRAINT fk_wf_hist_actor
                FOREIGN KEY (actor_user_id) REFERENCES users(id) ON DELETE RESTRICT,
              CONSTRAINT ck_wf_hist_event_type CHECK (
                event_type IN (
                  'started', 'task_assigned', 'approved', 'rejected',
                  'returned', 'resubmitted', 'escalated', 'cancelled', 'commented'
                )
              ),
              CONSTRAINT ck_wf_hist_step_pos CHECK (step_order >= 1)
            )
            """
        )
    )
    conn.execute(
        sa.text(
            "CREATE INDEX ix_wf_hist_tenant_inst_created "
            "ON workflow_history (tenant_id, instance_id, created_at)"
        )
    )

    # 8. comms_announcements
    op.create_table(
        "comms_announcements",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("announcement_code", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("summary", sa.String(length=500), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("internal_notes", sa.Text(), nullable=True),
        sa.Column("reviewer_comments", sa.Text(), nullable=True),
        sa.Column("category", sa.String(length=32), nullable=False, server_default="general"),
        sa.Column("priority", sa.String(length=16), nullable=False, server_default="normal"),
        sa.Column(
            "audience_scope", sa.String(length=24), nullable=False, server_default="institution"
        ),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("academic_year_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("academic_term_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("program_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="draft"),
        sa.Column(
            "requires_approval", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column(
            "requires_acknowledgement",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("is_mandatory", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "attachment_refs_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("publish_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submitted_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("approved_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("workflow_instance_id", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_comms_announcements"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_comms_ann_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_comms_ann_tenant_dept",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_comms_ann_tenant_year",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_term_id"],
            ["academic_terms.tenant_id", "academic_terms.id"],
            name="fk_comms_ann_tenant_term",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_comms_ann_tenant_prog",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "workflow_instance_id"],
            ["workflow_instances.tenant_id", "workflow_instances.id"],
            name="fk_comms_ann_tenant_wf_inst",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["submitted_by_user_id"],
            ["users.id"],
            name="fk_comms_ann_submitted_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["approved_by_user_id"],
            ["users.id"],
            name="fk_comms_ann_approved_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["published_by_user_id"],
            ["users.id"],
            name="fk_comms_ann_published_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["archived_by_user_id"],
            ["users.id"],
            name="fk_comms_ann_archived_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_comms_ann_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_comms_ann_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_comms_ann_tenant_id"),
        sa.UniqueConstraint("tenant_id", "announcement_code", name="uq_comms_ann_tenant_code"),
        sa.CheckConstraint("char_length(btrim(title)) >= 3", name="ck_comms_ann_title_len"),
        sa.CheckConstraint("char_length(btrim(body)) >= 5", name="ck_comms_ann_body_len"),
        sa.CheckConstraint(
            "category IN ("
            "'general', 'academic', 'examination', 'finance', "
            "'placement', 'student_services', 'research', 'governance', 'emergency'"
            ")",
            name="ck_comms_ann_category",
        ),
        sa.CheckConstraint(
            "priority IN ('low', 'normal', 'high', 'urgent')",
            name="ck_comms_ann_priority",
        ),
        sa.CheckConstraint(
            "audience_scope IN ('institution', 'department', 'role', 'program')",
            name="ck_comms_ann_scope",
        ),
        sa.CheckConstraint(
            "status IN ("
            "'draft', 'pending_approval', 'approved', 'scheduled', "
            "'published', 'archived', 'rejected'"
            ")",
            name="ck_comms_ann_status",
        ),
        sa.CheckConstraint(
            "expires_at IS NULL OR starts_at IS NULL OR expires_at > starts_at",
            name="ck_comms_ann_window",
        ),
        sa.CheckConstraint(
            "(status <> 'scheduled') OR publish_at IS NOT NULL",
            name="ck_comms_ann_scheduled_publish_at",
        ),
        sa.CheckConstraint(
            "(audience_scope <> 'department') OR department_id IS NOT NULL",
            name="ck_comms_ann_dept_required",
        ),
        sa.CheckConstraint(
            "(audience_scope <> 'program') OR program_id IS NOT NULL",
            name="ck_comms_ann_prog_required",
        ),
    )
    op.create_index(
        "ix_comms_ann_tenant_status_pub",
        "comms_announcements",
        ["tenant_id", "status", "published_at"],
    )
    op.create_index(
        "ix_comms_ann_tenant_dept_status",
        "comms_announcements",
        ["tenant_id", "department_id", "status"],
    )

    # 9. comms_announcement_audiences
    op.create_table(
        "comms_announcement_audiences",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("announcement_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("target_type", sa.String(length=24), nullable=False),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("role_key", sa.String(length=64), nullable=True),
        sa.Column("program_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_comms_announcement_audiences"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_comms_aud_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "announcement_id"],
            ["comms_announcements.tenant_id", "comms_announcements.id"],
            name="fk_comms_aud_tenant_ann",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "department_id"],
            ["departments.tenant_id", "departments.id"],
            name="fk_comms_aud_tenant_dept",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_comms_aud_tenant_prog",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_comms_aud_created_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "target_type IN ('all_institution', 'department', 'role', 'program')",
            name="ck_comms_aud_type",
        ),
        sa.CheckConstraint(
            "(target_type = 'all_institution' AND department_id IS NULL "
            "AND role_key IS NULL AND program_id IS NULL) "
            "OR (target_type = 'department' AND department_id IS NOT NULL "
            "AND role_key IS NULL AND program_id IS NULL) "
            "OR (target_type = 'role' AND role_key IS NOT NULL "
            "AND department_id IS NULL AND program_id IS NULL) "
            "OR (target_type = 'program' AND program_id IS NOT NULL "
            "AND department_id IS NULL AND role_key IS NULL)",
            name="ck_comms_aud_target_consistency",
        ),
        sa.CheckConstraint(
            f"role_key IS NULL OR role_key IN {_INSTITUTIONAL_ROLE_CHECK}",
            name="ck_comms_aud_role_valid",
        ),
    )
    op.create_index(
        "ix_comms_aud_tenant_ann",
        "comms_announcement_audiences",
        ["tenant_id", "announcement_id"],
    )

    # 10. comms_announcement_reads
    op.create_table(
        "comms_announcement_reads",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("announcement_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "read_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledgement_note", sa.String(length=255), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_comms_announcement_reads"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_comms_read_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "announcement_id"],
            ["comms_announcements.tenant_id", "comms_announcements.id"],
            name="fk_comms_read_tenant_ann",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_comms_read_tenant_mem",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_comms_read_user", ondelete="CASCADE"
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "announcement_id",
            "user_id",
            name="uq_comms_ann_read_tenant_ann_user",
        ),
    )
    op.create_index(
        "ix_comms_read_tenant_ann_ack",
        "comms_announcement_reads",
        ["tenant_id", "announcement_id", "acknowledged_at"],
    )

    # 11. comms_notification_preferences
    op.create_table(
        "comms_notification_preferences",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "announcements_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
        sa.Column(
            "workflow_tasks_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
        sa.Column(
            "academics_exams_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")
        ),
        sa.Column("finance_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "placement_services_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column("digest_mode", sa.String(length=24), nullable=False, server_default="immediate"),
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
        sa.PrimaryKeyConstraint("id", name="pk_comms_notification_preferences"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_comms_pref_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_comms_pref_tenant_mem",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_comms_pref_user", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("tenant_id", "user_id", name="uq_comms_pref_tenant_user"),
        sa.CheckConstraint(
            "digest_mode IN ('immediate', 'daily_summary', 'in_app_only')",
            name="ck_comms_pref_digest_mode",
        ),
    )

    # 12. comms_notifications
    op.create_table(
        "comms_notifications",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("recipient_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("recipient_membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("priority", sa.String(length=16), nullable=False, server_default="normal"),
        sa.Column("is_mandatory", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.String(length=48), nullable=True),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action_url", sa.String(length=160), nullable=True),
        sa.Column("dedupe_key", sa.String(length=160), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="unread"),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_event_type", sa.String(length=64), nullable=False),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_comms_notifications"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_comms_notif_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "recipient_membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_comms_notif_tenant_mem",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["recipient_user_id"], ["users.id"], name="fk_comms_notif_user", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_comms_notif_created_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint(
            "tenant_id", "recipient_user_id", "dedupe_key", name="uq_comms_notif_dedupe"
        ),
        sa.CheckConstraint(
            "category IN ("
            "'announcement', 'workflow_task', 'academic', 'examination', "
            "'finance', 'placement', 'student_service', 'research', 'security', 'system'"
            ")",
            name="ck_comms_notif_category",
        ),
        sa.CheckConstraint(
            "priority IN ('low', 'normal', 'high', 'urgent')",
            name="ck_comms_notif_priority",
        ),
        sa.CheckConstraint("status IN ('unread', 'read')", name="ck_comms_notif_status"),
        sa.CheckConstraint(
            "(status = 'read' AND read_at IS NOT NULL) OR (status = 'unread' AND read_at IS NULL)",
            name="ck_comms_notif_read_at_sync",
        ),
        sa.CheckConstraint("char_length(btrim(title)) >= 2", name="ck_comms_notif_title_len"),
        sa.CheckConstraint("char_length(btrim(dedupe_key)) >= 3", name="ck_comms_notif_dedupe_len"),
        sa.CheckConstraint(
            "action_url IS NULL OR action_url ~ '^/[a-z0-9/_-]+$'",
            name="ck_comms_notif_action_url_safe",
        ),
    )
    op.create_index(
        "ix_comms_notif_inbox",
        "comms_notifications",
        ["tenant_id", "recipient_user_id", "status", "created_at"],
    )

    # 13. comms_workflow_audit_events (append-only, xid8 created_txid)
    conn.execute(
        sa.text(
            """
            CREATE TABLE comms_workflow_audit_events (
              id UUID NOT NULL,
              tenant_id UUID NOT NULL,
              entity_type VARCHAR(32) NOT NULL,
              entity_id UUID NOT NULL,
              action VARCHAR(64) NOT NULL,
              actor_user_id UUID NOT NULL,
              reason VARCHAR(255) NULL,
              previous_snapshot JSONB NULL,
              new_snapshot JSONB NULL,
              correlation_id VARCHAR(64) NOT NULL DEFAULT '-',
              created_txid xid8 NULL DEFAULT pg_current_xact_id(),
              created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
              CONSTRAINT pk_comms_workflow_audit_events PRIMARY KEY (id),
              CONSTRAINT fk_cwf_audit_tenant
                FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE RESTRICT,
              CONSTRAINT fk_cwf_audit_actor
                FOREIGN KEY (actor_user_id) REFERENCES users(id) ON DELETE RESTRICT,
              CONSTRAINT ck_cwf_audit_entity_type CHECK (
                entity_type IN (
                  'announcement', 'announcement_audience', 'notification',
                  'notification_preference', 'workflow_definition',
                  'workflow_instance', 'workflow_task'
                )
              )
            )
            """
        )
    )
    conn.execute(
        sa.text(
            "CREATE INDEX ix_cwf_audit_tenant_entity_created "
            "ON comms_workflow_audit_events (tenant_id, entity_type, entity_id, created_at)"
        )
    )

    # 14. Append-only protection & xid8 stamps on workflow_history & comms_workflow_audit_events
    for tbl, fn_prefix, err_code in _APPEND_ONLY_TABLES:
        op.execute(
            f"""
            CREATE OR REPLACE FUNCTION campusos_prevent_{fn_prefix}_mutation()
            RETURNS TRIGGER AS $$
            BEGIN
              RAISE EXCEPTION '{err_code}: {tbl} is append-only and immutable';
            END;
            $$ LANGUAGE plpgsql SET search_path = pg_catalog, public;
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
        op.execute(
            f"""
            CREATE OR REPLACE FUNCTION campusos_set_{fn_prefix}_txid()
            RETURNS TRIGGER AS $$
            BEGIN
              NEW.created_txid := pg_current_xact_id();
              RETURN NEW;
            END;
            $$ LANGUAGE plpgsql SET search_path = pg_catalog, public;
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

    # 15. Shared DB authorization helper (`campusos_has_cwf_permission`, FOR SHARE locking)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_has_cwf_permission(
          p_tenant_id UUID,
          p_user_id UUID,
          p_perm_code TEXT,
          p_department_id UUID DEFAULT NULL,
          p_allow_institution BOOLEAN DEFAULT TRUE
        )
        RETURNS TEXT AS $$
        DECLARE
          v_membership_id UUID;
          v_matched_role TEXT;
        BEGIN
          IF p_tenant_id IS NULL OR p_user_id IS NULL THEN
            RETURN NULL;
          END IF;

          SELECT m.id INTO v_membership_id
          FROM institutional_memberships m
          WHERE m.tenant_id = p_tenant_id
            AND m.user_id = p_user_id
            AND m.status = 'active'
            AND (m.ends_at IS NULL OR m.ends_at > now())
          FOR SHARE;

          IF v_membership_id IS NULL THEN
            RETURN NULL;
          END IF;

          SELECT r.key INTO v_matched_role
          FROM membership_role_assignments mra
          JOIN roles r ON r.id = mra.role_id
          JOIN role_permissions rp ON rp.role_id = r.id
          JOIN permissions p ON p.id = rp.permission_id
          WHERE mra.tenant_id = p_tenant_id
            AND mra.membership_id = v_membership_id
            AND p.code = p_perm_code
            AND (
              (mra.scope_type = 'INSTITUTION' AND p_allow_institution)
              OR (
                p_department_id IS NOT NULL
                AND mra.scope_type = 'DEPARTMENT'
                AND mra.scope_id = p_department_id
              )
            )
          LIMIT 1
          FOR SHARE OF mra;

          RETURN v_matched_role;
        END;
        $$ LANGUAGE plpgsql SET search_path = pg_catalog, public;
        """
    )

    # 16. Workflow definition & step governance triggers
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_wf_definition_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          v_session_uid UUID;
          v_actor_uid UUID;
          v_role TEXT;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'WF_DEF_DELETE_FORBIDDEN: workflow definitions cannot be deleted';
          END IF;

          v_session_uid := NULLIF(current_setting('app.current_user_id', true), '')::uuid;
          v_actor_uid := CASE WHEN TG_OP = 'INSERT'
                              THEN NEW.created_by_user_id
                              ELSE NEW.updated_by_user_id END;
          IF v_actor_uid IS NULL THEN
            RAISE EXCEPTION
              'WF_ACTOR_REQUIRED: workflow definition mutation requires actor user ID';
          END IF;
          IF v_session_uid IS NOT NULL AND v_session_uid IS DISTINCT FROM v_actor_uid THEN
            RAISE EXCEPTION 'WF_ACTOR_MISMATCH: actor does not match session identity';
          END IF;

          v_role := campusos_has_cwf_permission(
            NEW.tenant_id, v_actor_uid, 'workflow.definition.manage', NULL, TRUE
          );
          IF v_role IS NULL THEN
            RAISE EXCEPTION
              'WF_DEF_PERMISSION_DENIED: actor lacks INSTITUTION workflow.definition.manage';
          END IF;

          IF TG_OP = 'INSERT' THEN
            IF NEW.status <> 'draft' THEN
              RAISE EXCEPTION
                'WF_DEF_INITIAL_STATUS: new workflow definition versions must start in draft';
            END IF;
            RETURN NEW;
          END IF;

          IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
             OR NEW.definition_key IS DISTINCT FROM OLD.definition_key
             OR NEW.version_number IS DISTINCT FROM OLD.version_number
             OR NEW.target_domain IS DISTINCT FROM OLD.target_domain THEN
            RAISE EXCEPTION 'WF_DEF_IMMUTABLE_KEY: definition key/version/domain are immutable';
          END IF;

          IF OLD.status = 'deprecated' THEN
            RAISE EXCEPTION
              'WF_DEF_DEPRECATED_IMMUTABLE: deprecated workflow definition is immutable';
          END IF;

          IF OLD.status = 'active' AND NEW.status NOT IN ('active', 'deprecated') THEN
            RAISE EXCEPTION
              'WF_DEF_INVALID_TRANSITION: active definition can only transition to deprecated';
          END IF;

          IF OLD.status = 'active' AND (
            NEW.require_maker_checker IS DISTINCT FROM OLD.require_maker_checker
            OR NEW.sla_hours IS DISTINCT FROM OLD.sla_hours
          ) THEN
            RAISE EXCEPTION
              'WF_DEF_ACTIVE_IMMUTABLE: create a new version instead of mutating active policy';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql SET search_path = pg_catalog, public;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_wf_definition_rules
          BEFORE INSERT OR UPDATE OR DELETE ON workflow_definitions
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_wf_definition_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_wf_step_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          v_def_status TEXT;
          v_tenant_id UUID;
          v_def_id UUID;
        BEGIN
          v_tenant_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.tenant_id ELSE NEW.tenant_id END;
          v_def_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.definition_id ELSE NEW.definition_id END;

          SELECT d.status INTO v_def_status
          FROM workflow_definitions d
          WHERE d.tenant_id = v_tenant_id AND d.id = v_def_id
          FOR UPDATE;

          IF v_def_status IS DISTINCT FROM 'draft' THEN
            RAISE EXCEPTION
              'WF_STEP_DEF_NOT_DRAFT: steps can only be modified when workflow definition is draft';
          END IF;

          IF TG_OP = 'DELETE' THEN
            RETURN OLD;
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql SET search_path = pg_catalog, public;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_wf_step_rules
          BEFORE INSERT OR UPDATE OR DELETE ON workflow_steps
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_wf_step_rules();
        """
    )

    # 17. Workflow instance rules & deferred xid8 history/audit verification
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_wf_instance_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          v_session_uid UUID;
          v_actor_uid UUID;
          v_def_status TEXT;
          v_def_domain TEXT;
          v_def_ver INTEGER;
          v_req_status TEXT;
          v_req_uid UUID;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'WF_INST_DELETE_FORBIDDEN: workflow instances cannot be deleted';
          END IF;

          v_session_uid := NULLIF(current_setting('app.current_user_id', true), '')::uuid;
          v_actor_uid := CASE WHEN TG_OP = 'INSERT'
                              THEN NEW.requester_user_id
                              ELSE COALESCE(NEW.updated_by_user_id, NEW.cancelled_by_user_id) END;
          IF v_actor_uid IS NULL THEN
            RAISE EXCEPTION 'WF_ACTOR_REQUIRED: workflow instance mutation requires actor user ID';
          END IF;
          IF v_session_uid IS NOT NULL AND TG_OP = 'INSERT'
             AND v_session_uid IS DISTINCT FROM NEW.requester_user_id THEN
            RAISE EXCEPTION 'WF_ACTOR_MISMATCH: requester does not match session identity';
          END IF;

          IF TG_OP = 'INSERT' THEN
            SELECT d.status, d.target_domain, d.version_number
              INTO v_def_status, v_def_domain, v_def_ver
            FROM workflow_definitions d
            WHERE d.tenant_id = NEW.tenant_id AND d.id = NEW.definition_id
            FOR SHARE;

            IF v_def_status IS DISTINCT FROM 'active' THEN
              RAISE EXCEPTION
                'WF_DEF_NOT_ACTIVE: workflow instances require an active workflow definition';
            END IF;
            IF v_def_domain IS DISTINCT FROM NEW.target_domain
               OR v_def_ver IS DISTINCT FROM NEW.definition_version THEN
              RAISE EXCEPTION
                'WF_DEF_METADATA_MISMATCH: instance domain/version must match workflow definition';
            END IF;

            SELECT m.status, m.user_id INTO v_req_status, v_req_uid
            FROM institutional_memberships m
            WHERE m.tenant_id = NEW.tenant_id AND m.id = NEW.requester_membership_id
            FOR SHARE;

            IF v_req_status IS DISTINCT FROM 'active'
               OR v_req_uid IS DISTINCT FROM NEW.requester_user_id THEN
              RAISE EXCEPTION
                'WF_REQUESTER_INACTIVE: requester must have an active membership in this tenant';
            END IF;

            IF NEW.status <> 'in_progress' OR NEW.current_step_order <> 1 THEN
              RAISE EXCEPTION
                'WF_INST_INITIAL_STATE: workflow instances must begin at in_progress step 1';
            END IF;
            RETURN NEW;
          END IF;

          IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
             OR NEW.definition_id IS DISTINCT FROM OLD.definition_id
             OR NEW.entity_type IS DISTINCT FROM OLD.entity_type
             OR NEW.entity_id IS DISTINCT FROM OLD.entity_id
             OR NEW.requester_user_id IS DISTINCT FROM OLD.requester_user_id THEN
            RAISE EXCEPTION 'WF_INST_IMMUTABLE_KEY: workflow instance identity keys are immutable';
          END IF;

          IF OLD.status IN ('approved', 'rejected', 'cancelled') THEN
            RAISE EXCEPTION 'WF_INST_TERMINAL: terminal workflow instance cannot be modified';
          END IF;

          IF NOT (
            (OLD.status = 'in_progress' AND NEW.status IN (
              'in_progress', 'returned_for_correction', 'approved', 'rejected', 'cancelled'
            ))
            OR (
              OLD.status = 'returned_for_correction'
              AND NEW.status IN ('in_progress', 'cancelled')
            )
          ) THEN
            RAISE EXCEPTION
              'WF_INST_INVALID_TRANSITION: invalid workflow status transition from % to %',
              OLD.status, NEW.status;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql SET search_path = pg_catalog, public;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_wf_instance_rules
          BEFORE INSERT OR UPDATE OR DELETE ON workflow_instances
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_wf_instance_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_wf_instance_audit()
        RETURNS TRIGGER AS $$
        DECLARE
          v_txid xid8 := pg_current_xact_id();
          v_hist_exists BOOLEAN;
          v_audit_exists BOOLEAN;
        BEGIN
          IF TG_OP = 'UPDATE'
             AND NEW.status IS NOT DISTINCT FROM OLD.status
             AND NEW.current_step_order IS NOT DISTINCT FROM OLD.current_step_order THEN
            RETURN NULL;
          END IF;

          SELECT EXISTS (
            SELECT 1 FROM workflow_history h
            WHERE h.tenant_id = NEW.tenant_id
              AND h.instance_id = NEW.id
              AND h.to_status = NEW.status
              AND h.created_txid = v_txid
          ) INTO v_hist_exists;

          IF NOT v_hist_exists THEN
            RAISE EXCEPTION
              'WF_MISSING_HISTORY: same-tx workflow_history required for instance %',
              NEW.id;
          END IF;

          SELECT EXISTS (
            SELECT 1 FROM comms_workflow_audit_events a
            WHERE a.tenant_id = NEW.tenant_id
              AND a.entity_type = 'workflow_instance'
              AND a.entity_id = NEW.id
              AND a.created_txid = v_txid
          ) INTO v_audit_exists;

          IF NOT v_audit_exists THEN
            RAISE EXCEPTION
              'WF_MISSING_AUDIT: same-transaction audit event required for workflow instance %',
              NEW.id;
          END IF;

          RETURN NULL;
        END;
        $$ LANGUAGE plpgsql SET search_path = pg_catalog, public;
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_verify_wf_instance_audit
          AFTER INSERT OR UPDATE ON workflow_instances
          DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW
          EXECUTE FUNCTION campusos_verify_wf_instance_audit();
        """
    )

    # 18. Workflow task assignment, maker-checker, permission & deferred audit triggers
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_wf_task_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          v_inst_status TEXT;
          v_inst_req_uid UUID;
          v_inst_dept UUID;
          v_def_id UUID;
          v_require_mc BOOLEAN;
          v_actor_uid UUID;
          v_mem_id UUID;
          v_eligible BOOLEAN := FALSE;
          v_domain_ok BOOLEAN := FALSE;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'WF_TASK_DELETE_FORBIDDEN: workflow tasks cannot be deleted';
          END IF;

          SELECT wi.status, wi.requester_user_id, wi.department_id, wi.definition_id
            INTO v_inst_status, v_inst_req_uid, v_inst_dept, v_def_id
          FROM workflow_instances wi
          WHERE wi.tenant_id = NEW.tenant_id AND wi.id = NEW.instance_id
          FOR SHARE;

          SELECT wd.require_maker_checker INTO v_require_mc
          FROM workflow_definitions wd
          WHERE wd.tenant_id = NEW.tenant_id AND wd.id = v_def_id
          FOR SHARE;

          IF TG_OP = 'INSERT' THEN
            IF v_inst_status IS DISTINCT FROM 'in_progress' OR NEW.status <> 'pending' THEN
              RAISE EXCEPTION
                'WF_TASK_INITIAL_STATE: new workflow tasks must start pending on active instances';
            END IF;
            RETURN NEW;
          END IF;

          IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
             OR NEW.instance_id IS DISTINCT FROM OLD.instance_id
             OR NEW.step_id IS DISTINCT FROM OLD.step_id THEN
            RAISE EXCEPTION 'WF_TASK_IMMUTABLE_KEY: task identity keys are immutable';
          END IF;

          IF OLD.status IN ('approved', 'rejected', 'returned', 'cancelled') THEN
            RAISE EXCEPTION 'WF_TASK_TERMINAL: terminal workflow task cannot be modified';
          END IF;

          IF NEW.status IN ('approved', 'rejected', 'returned') THEN
            v_actor_uid := NEW.acted_by_user_id;
            IF v_actor_uid IS NULL THEN
              RAISE EXCEPTION 'WF_TASK_ACTOR_REQUIRED: decision requires acted_by_user_id';
            END IF;

            IF v_require_mc AND v_actor_uid = v_inst_req_uid THEN
              RAISE EXCEPTION
                'WF_MAKER_CHECKER_VIOLATION: requester cannot decide their own workflow task';
            END IF;

            -- Verify active membership + workflow.task.act (+ required_domain_permission)
            SELECT m.id INTO v_mem_id
            FROM institutional_memberships m
            WHERE m.tenant_id = NEW.tenant_id
              AND m.user_id = v_actor_uid
              AND m.status = 'active'
              AND (m.ends_at IS NULL OR m.ends_at > now())
            FOR SHARE;

            IF v_mem_id IS NULL THEN
              RAISE EXCEPTION 'WF_TASK_MEMBERSHIP_INVALID: actor lacks active tenant membership';
            END IF;

            SELECT EXISTS (
              SELECT 1
              FROM membership_role_assignments mra
              JOIN roles r ON r.id = mra.role_id
              JOIN role_permissions rp ON rp.role_id = r.id
              JOIN permissions p ON p.id = rp.permission_id
              WHERE mra.tenant_id = NEW.tenant_id
                AND mra.membership_id = v_mem_id
                AND p.code = 'workflow.task.act'
                AND (
                  (NEW.assignment_type = 'specific_user' AND v_actor_uid = NEW.assigned_user_id)
                  OR (
                    NEW.assignment_type = 'role'
                    AND r.key = NEW.assigned_role_key
                    AND (
                      mra.scope_type = 'INSTITUTION'
                      OR (
                        NEW.assigned_department_id IS NOT NULL
                        AND mra.scope_type = 'DEPARTMENT'
                        AND mra.scope_id = NEW.assigned_department_id
                      )
                    )
                  )
                  OR (
                    NEW.assignment_type = 'department_role'
                    AND r.key = NEW.assigned_role_key
                    AND (
                      mra.scope_type = 'INSTITUTION'
                      OR (
                        COALESCE(NEW.assigned_department_id, v_inst_dept) IS NOT NULL
                        AND mra.scope_type = 'DEPARTMENT'
                        AND mra.scope_id = COALESCE(NEW.assigned_department_id, v_inst_dept)
                      )
                    )
                  )
                )
              FOR SHARE OF mra
            ) INTO v_eligible;

            IF NOT v_eligible THEN
              RAISE EXCEPTION
                'WF_TASK_ASSIGNEE_DENIED: actor is not eligible or lacks workflow.task.act';
            END IF;

            IF NEW.required_domain_permission IS NOT NULL THEN
              SELECT EXISTS (
                SELECT 1
                FROM membership_role_assignments mra
                JOIN roles r ON r.id = mra.role_id
                JOIN role_permissions rp ON rp.role_id = r.id
                JOIN permissions p ON p.id = rp.permission_id
                WHERE mra.tenant_id = NEW.tenant_id
                  AND mra.membership_id = v_mem_id
                  AND p.code = NEW.required_domain_permission
                  AND (
                    mra.scope_type = 'INSTITUTION'
                    OR (
                      COALESCE(NEW.assigned_department_id, v_inst_dept) IS NOT NULL
                      AND mra.scope_type = 'DEPARTMENT'
                      AND mra.scope_id = COALESCE(NEW.assigned_department_id, v_inst_dept)
                    )
                  )
                FOR SHARE OF mra
              ) INTO v_domain_ok;

              IF NOT v_domain_ok THEN
                RAISE EXCEPTION
                  'WF_TASK_DOMAIN_PERM_DENIED: actor lacks required domain permission %',
                  NEW.required_domain_permission;
              END IF;
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql SET search_path = pg_catalog, public;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_wf_task_rules
          BEFORE INSERT OR UPDATE OR DELETE ON workflow_tasks
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_wf_task_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_wf_task_audit()
        RETURNS TRIGGER AS $$
        DECLARE
          v_txid xid8 := pg_current_xact_id();
          v_audit_exists BOOLEAN;
        BEGIN
          IF TG_OP = 'UPDATE' AND NEW.status IS NOT DISTINCT FROM OLD.status THEN
            RETURN NULL;
          END IF;

          SELECT EXISTS (
            SELECT 1 FROM comms_workflow_audit_events a
            WHERE a.tenant_id = NEW.tenant_id
              AND a.entity_type = 'workflow_task'
              AND a.entity_id = NEW.id
              AND a.created_txid = v_txid
          ) INTO v_audit_exists;

          IF NOT v_audit_exists THEN
            RAISE EXCEPTION
              'WF_TASK_MISSING_AUDIT: same-transaction audit event required for workflow task %',
              NEW.id;
          END IF;
          RETURN NULL;
        END;
        $$ LANGUAGE plpgsql SET search_path = pg_catalog, public;
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_verify_wf_task_audit
          AFTER INSERT OR UPDATE ON workflow_tasks
          DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW
          EXECUTE FUNCTION campusos_verify_wf_task_audit();
        """
    )

    # 19. Announcement rules (scope, attachment metadata, approval & lifecycle)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_comms_announcement_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          v_session_uid UUID;
          v_actor_uid UUID;
          v_role TEXT;
          v_has_inst_scope BOOLEAN;
          v_elem JSONB;
          v_ref TEXT;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'COMMS_ANNOUNCEMENT_DELETE_FORBIDDEN: announcements must be archived';
          END IF;

          IF jsonb_typeof(NEW.attachment_refs_json) <> 'array' THEN
            RAISE EXCEPTION 'COMMS_INVALID_ATTACHMENTS: attachment_refs_json must be a JSON array';
          END IF;
          FOR v_elem IN SELECT value FROM jsonb_array_elements(NEW.attachment_refs_json)
          LOOP
            v_ref := COALESCE(v_elem->>'ref_code', '');
            IF v_ref ~* '^(file://|[a-z]:\\\\|/etc/|/var/|/tmp/|https?://)'
               OR position('..' IN v_ref) > 0 THEN
              RAISE EXCEPTION
                'COMMS_INVALID_ATTACHMENT_REF: untrusted URLs or path traversal disallowed';
            END IF;
          END LOOP;

          v_session_uid := NULLIF(current_setting('app.current_user_id', true), '')::uuid;
          v_actor_uid := CASE WHEN TG_OP = 'INSERT'
                              THEN NEW.created_by_user_id
                              ELSE COALESCE(
                                NEW.updated_by_user_id,
                                NEW.published_by_user_id,
                                NEW.archived_by_user_id
                              ) END;
          IF v_actor_uid IS NULL THEN
            RAISE EXCEPTION 'COMMS_ACTOR_REQUIRED: announcement mutation requires actor user ID';
          END IF;
          IF v_session_uid IS NOT NULL AND TG_OP = 'INSERT'
             AND v_session_uid IS DISTINCT FROM v_actor_uid THEN
            RAISE EXCEPTION 'COMMS_ACTOR_MISMATCH: actor does not match session identity';
          END IF;

          -- Validate manage vs publish permission & scope enforcement
          IF (TG_OP = 'INSERT' AND NEW.status IN ('scheduled', 'published'))
             OR (TG_OP = 'UPDATE' AND NEW.status IS DISTINCT FROM OLD.status
                 AND NEW.status IN (
                   'approved', 'rejected', 'scheduled', 'published', 'archived'
                 )) THEN
            v_role := campusos_has_cwf_permission(
              NEW.tenant_id, v_actor_uid, 'comms.announcement.publish', NEW.department_id, TRUE
            );
            IF v_role IS NULL THEN
              RAISE EXCEPTION
                'COMMS_PUBLISH_DENIED: actor lacks comms.announcement.publish for scope';
            END IF;
            v_has_inst_scope := campusos_has_cwf_permission(
              NEW.tenant_id, v_actor_uid, 'comms.announcement.publish', NULL, TRUE
            ) IS NOT NULL AND EXISTS (
              SELECT 1
              FROM institutional_memberships m
              JOIN membership_role_assignments mra
                ON mra.tenant_id = m.tenant_id AND mra.membership_id = m.id
              JOIN roles r ON r.id = mra.role_id
              JOIN role_permissions rp ON rp.role_id = r.id
              JOIN permissions p ON p.id = rp.permission_id
              WHERE m.tenant_id = NEW.tenant_id AND m.user_id = v_actor_uid
                AND m.status = 'active' AND p.code = 'comms.announcement.publish'
                AND mra.scope_type = 'INSTITUTION'
            );
            IF NOT v_has_inst_scope AND NEW.audience_scope = 'institution' THEN
              RAISE EXCEPTION
                'COMMS_ANNOUNCEMENT_SCOPE_DENIED: dept staff cannot publish institution notices';
            END IF;
          ELSE
            v_role := campusos_has_cwf_permission(
              NEW.tenant_id, v_actor_uid, 'comms.announcement.manage', NEW.department_id, TRUE
            );
            IF v_role IS NULL THEN
              RAISE EXCEPTION
                'COMMS_MANAGE_DENIED: actor lacks comms.announcement.manage for announcement scope';
            END IF;
            v_has_inst_scope := EXISTS (
              SELECT 1
              FROM institutional_memberships m
              JOIN membership_role_assignments mra
                ON mra.tenant_id = m.tenant_id AND mra.membership_id = m.id
              JOIN roles r ON r.id = mra.role_id
              JOIN role_permissions rp ON rp.role_id = r.id
              JOIN permissions p ON p.id = rp.permission_id
              WHERE m.tenant_id = NEW.tenant_id AND m.user_id = v_actor_uid
                AND m.status = 'active' AND p.code = 'comms.announcement.manage'
                AND mra.scope_type = 'INSTITUTION'
            );
            IF NOT v_has_inst_scope AND NEW.audience_scope = 'institution' THEN
              RAISE EXCEPTION
                'COMMS_ANNOUNCEMENT_SCOPE_DENIED: dept staff cannot target institution scope';
            END IF;
          END IF;

          IF TG_OP = 'INSERT' THEN
            IF NEW.status <> 'draft' THEN
              RAISE EXCEPTION 'COMMS_INITIAL_STATUS: announcements must start in draft';
            END IF;
            RETURN NEW;
          END IF;

          IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
             OR NEW.announcement_code IS DISTINCT FROM OLD.announcement_code THEN
            RAISE EXCEPTION 'COMMS_IMMUTABLE_KEY: announcement identity keys are immutable';
          END IF;

          IF OLD.status = 'archived' THEN
            RAISE EXCEPTION 'COMMS_ARCHIVED_IMMUTABLE: archived announcement cannot be modified';
          END IF;

          IF NEW.requires_approval
             AND OLD.status = 'draft'
             AND NEW.status IN ('approved', 'scheduled', 'published') THEN
            RAISE EXCEPTION
              'COMMS_APPROVAL_REQUIRED: approval-required notices require pending_approval first';
          END IF;

          IF NEW.status = 'approved'
             AND NEW.approved_by_user_id IS NOT NULL
             AND NEW.submitted_by_user_id IS NOT NULL
             AND NEW.approved_by_user_id = NEW.submitted_by_user_id THEN
            RAISE EXCEPTION
              'COMMS_MAKER_CHECKER_VIOLATION: submitter cannot approve their own announcement';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql SET search_path = pg_catalog, public;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_comms_announcement_rules
          BEFORE INSERT OR UPDATE OR DELETE ON comms_announcements
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_comms_announcement_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_comms_audience_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          v_status TEXT;
          v_tenant_id UUID;
          v_ann_id UUID;
        BEGIN
          v_tenant_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.tenant_id ELSE NEW.tenant_id END;
          v_ann_id := CASE WHEN TG_OP = 'DELETE'
                           THEN OLD.announcement_id
                           ELSE NEW.announcement_id END;

          SELECT a.status INTO v_status
          FROM comms_announcements a
          WHERE a.tenant_id = v_tenant_id AND a.id = v_ann_id
          FOR SHARE;

          IF v_status IN ('published', 'archived') THEN
            RAISE EXCEPTION
              'COMMS_AUDIENCE_LOCKED: audience targets locked once published or archived';
          END IF;

          IF TG_OP = 'DELETE' THEN
            RETURN OLD;
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql SET search_path = pg_catalog, public;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_comms_audience_rules
          BEFORE INSERT OR UPDATE OR DELETE ON comms_announcement_audiences
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_comms_audience_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_comms_read_rules()
        RETURNS TRIGGER AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'COMMS_READ_DELETE_FORBIDDEN: read/acknowledgement receipts are preserved';
          END IF;
          IF TG_OP = 'UPDATE' AND OLD.acknowledged_at IS NOT NULL
             AND NEW.acknowledged_at IS DISTINCT FROM OLD.acknowledged_at THEN
            RAISE EXCEPTION 'COMMS_ACK_IMMUTABLE: acknowledgement timestamp is immutable';
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql SET search_path = pg_catalog, public;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_comms_read_rules
          BEFORE UPDATE OR DELETE ON comms_announcement_reads
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_comms_read_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_comms_notification_rules()
        RETURNS TRIGGER AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'COMMS_NOTIF_DELETE_FORBIDDEN: internal notifications cannot be deleted';
          END IF;
          IF TG_OP = 'UPDATE' THEN
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.recipient_user_id IS DISTINCT FROM OLD.recipient_user_id
               OR NEW.recipient_membership_id IS DISTINCT FROM OLD.recipient_membership_id
               OR NEW.category IS DISTINCT FROM OLD.category
               OR NEW.priority IS DISTINCT FROM OLD.priority
               OR NEW.is_mandatory IS DISTINCT FROM OLD.is_mandatory
               OR NEW.title IS DISTINCT FROM OLD.title
               OR NEW.body IS DISTINCT FROM OLD.body
               OR NEW.entity_type IS DISTINCT FROM OLD.entity_type
               OR NEW.entity_id IS DISTINCT FROM OLD.entity_id
               OR NEW.action_url IS DISTINCT FROM OLD.action_url
               OR NEW.dedupe_key IS DISTINCT FROM OLD.dedupe_key
               OR NEW.source_event_type IS DISTINCT FROM OLD.source_event_type THEN
              RAISE EXCEPTION
                'COMMS_NOTIFICATION_IMMUTABLE: notification payload and routing are immutable';
            END IF;
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql SET search_path = pg_catalog, public;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_comms_notification_rules
          BEFORE UPDATE OR DELETE ON comms_notifications
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_comms_notification_rules();
        """
    )

    # 20. Enable + FORCE RLS and least-privilege grants across all 12 tables
    for tbl in _ALL_CWF_TABLES:
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY;")
        op.execute(
            f"""
            CREATE POLICY cwf_app_role_access ON {tbl}
              AS PERMISSIVE FOR ALL TO campusos_app
              USING (true)
              WITH CHECK (true);
            """
        )
        op.execute(
            f"""
            CREATE POLICY cwf_migrator_role_access ON {tbl}
              AS PERMISSIVE FOR ALL TO campusos_migrator
              USING (true)
              WITH CHECK (true);
            """
        )
        op.execute(
            f"""
            CREATE POLICY cwf_tenant_isolation ON {tbl}
              AS RESTRICTIVE FOR ALL TO PUBLIC
              USING (
                tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
              )
              WITH CHECK (
                tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
              );
            """
        )
        op.execute(f"REVOKE ALL ON TABLE {tbl} FROM PUBLIC, campusos_app;")

    for tbl in _MUTABLE_NO_DELETE_TABLES:
        op.execute(f"GRANT SELECT, INSERT, UPDATE ON TABLE {tbl} TO campusos_app;")

    for tbl in _MUTABLE_DRAFT_CHILD_TABLES:
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {tbl} TO campusos_app;")

    for tbl, _, _ in _APPEND_ONLY_TABLES:
        op.execute(f"GRANT SELECT, INSERT ON TABLE {tbl} TO campusos_app;")


def downgrade() -> None:
    conn = op.get_bind()

    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_comms_notification_rules ON comms_notifications;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_comms_notification_rules();")

    op.execute("DROP TRIGGER IF EXISTS trg_enforce_comms_read_rules ON comms_announcement_reads;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_comms_read_rules();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_comms_audience_rules ON comms_announcement_audiences;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_comms_audience_rules();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_comms_announcement_rules ON comms_announcements;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_comms_announcement_rules();")

    op.execute("DROP TRIGGER IF EXISTS trg_verify_wf_task_audit ON workflow_tasks;")
    op.execute("DROP FUNCTION IF EXISTS campusos_verify_wf_task_audit();")

    op.execute("DROP TRIGGER IF EXISTS trg_enforce_wf_task_rules ON workflow_tasks;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_wf_task_rules();")

    op.execute("DROP TRIGGER IF EXISTS trg_verify_wf_instance_audit ON workflow_instances;")
    op.execute("DROP FUNCTION IF EXISTS campusos_verify_wf_instance_audit();")

    op.execute("DROP TRIGGER IF EXISTS trg_enforce_wf_instance_rules ON workflow_instances;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_wf_instance_rules();")

    op.execute("DROP TRIGGER IF EXISTS trg_enforce_wf_step_rules ON workflow_steps;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_wf_step_rules();")

    op.execute("DROP TRIGGER IF EXISTS trg_enforce_wf_definition_rules ON workflow_definitions;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_wf_definition_rules();")

    op.execute(
        "DROP FUNCTION IF EXISTS campusos_has_cwf_permission(UUID, UUID, TEXT, UUID, BOOLEAN);"
    )

    for tbl, fn_prefix, _ in _APPEND_ONLY_TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS trg_prevent_{fn_prefix}_mutation ON {tbl};")
        op.execute(f"DROP FUNCTION IF EXISTS campusos_prevent_{fn_prefix}_mutation();")
        op.execute(f"DROP TRIGGER IF EXISTS trg_set_{fn_prefix}_txid ON {tbl};")
        op.execute(f"DROP FUNCTION IF EXISTS campusos_set_{fn_prefix}_txid();")

    for tbl in (
        "comms_workflow_audit_events",
        "comms_notifications",
        "comms_notification_preferences",
        "comms_announcement_reads",
        "comms_announcement_audiences",
        "comms_announcements",
        "workflow_history",
        "workflow_tasks",
        "workflow_instances",
        "workflow_steps",
        "workflow_definitions",
        "comms_workflow_counters",
    ):
        op.execute(f"DROP TABLE IF EXISTS {tbl};")

    cwf_codes = [p.code for p in COMMS_WORKFLOW_ANALYTICS_PERMISSION_CATALOG]
    conn.execute(
        sa.text(
            "DELETE FROM role_permissions "
            "WHERE permission_id IN (SELECT id FROM permissions WHERE code = ANY(:codes))"
        ),
        {"codes": cwf_codes},
    )
    conn.execute(
        sa.text("DELETE FROM permissions WHERE code = ANY(:codes)"),
        {"codes": cwf_codes},
    )
