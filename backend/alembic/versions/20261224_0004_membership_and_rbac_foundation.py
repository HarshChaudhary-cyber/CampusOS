"""Add institutional memberships, invitations, scope-aware RBAC, and authz audit logs.

Revision ID: 20261224_0004
Revises: 20261224_0003
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.modules.access.catalog import (
    BASE_PERMISSION_CATALOG,
    BASE_ROLE_PERMISSION_MATRIX,
    PERM_BY_CODE,
    ROLE_BY_KEY,
    ROLE_CATALOG,
)

revision: str = "20261224_0004"
down_revision: str | Sequence[str] | None = "20261224_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Seeded Role & Permission catalog tables (runtime SELECT-only)
    op.create_table(
        "roles",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("scope_category", sa.String(length=32), nullable=False),
        sa.Column("max_scope", sa.String(length=32), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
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
            "scope_category IN ('platform', 'institutional')",
            name="ck_roles_scope_category_valid",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_roles"),
        sa.UniqueConstraint("key", name="uq_roles_key"),
    )

    op.create_table(
        "permissions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=120), nullable=False),
        sa.Column("scope_category", sa.String(length=32), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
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
            "scope_category IN ('platform', 'institutional')",
            name="ck_permissions_scope_category_valid",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_permissions"),
        sa.UniqueConstraint("code", name="uq_permissions_code"),
    )

    op.create_table(
        "role_permissions",
        sa.Column("role_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("permission_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["roles.id"],
            name="fk_role_permissions_role_id_roles",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["permission_id"],
            ["permissions.id"],
            name="fk_role_permissions_permission_id_permissions",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("role_id", "permission_id", name="pk_role_permissions"),
    )

    # Seed canonical roles, permissions, and baseline mappings
    roles_table = sa.table(
        "roles",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("key", sa.String),
        sa.column("name", sa.String),
        sa.column("scope_category", sa.String),
        sa.column("max_scope", sa.String),
        sa.column("description", sa.Text),
    )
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
        roles_table,
        [
            {
                "id": r.id,
                "key": str(r.key),
                "name": r.name,
                "scope_category": r.scope_category,
                "max_scope": str(r.max_scope),
                "description": r.description,
            }
            for r in ROLE_CATALOG
        ],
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
            for p in BASE_PERMISSION_CATALOG
        ],
    )
    rp_rows = []
    for role_key, perm_codes in BASE_ROLE_PERMISSION_MATRIX.items():
        role_def = ROLE_BY_KEY[role_key]
        for perm_code in perm_codes:
            perm_def = PERM_BY_CODE[perm_code]
            rp_rows.append({"role_id": role_def.id, "permission_id": perm_def.id})
    op.bulk_insert(role_permissions_table, rp_rows)

    # 2. Tenant-owned organizational scope anchor: departments
    op.create_table(
        "departments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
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
        sa.CheckConstraint("status IN ('active', 'inactive')", name="ck_departments_status_valid"),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_departments_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_departments"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_departments_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_departments_tenant_code"),
    )

    # 3. Institutional Memberships
    op.create_table(
        "institutional_memberships",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("invited_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("approved_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("suspended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status_reason", sa.String(length=255), nullable=True),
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
            "status IN ('invited', 'pending_approval', 'active', 'suspended', 'revoked')",
            name="ck_institutional_memberships_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_institutional_memberships_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_institutional_memberships_user_id_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["invited_by_user_id"],
            ["users.id"],
            name="fk_institutional_memberships_invited_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["approved_by_user_id"],
            ["users.id"],
            name="fk_institutional_memberships_approved_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_institutional_memberships"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_institutional_memberships_tenant_id_id"),
    )
    op.create_index(
        "uq_institutional_memberships_tenant_user_live",
        "institutional_memberships",
        ["tenant_id", "user_id"],
        unique=True,
        postgresql_where=sa.text(
            "status IN ('invited', 'pending_approval', 'active', 'suspended')"
        ),
    )
    op.create_index(
        "ix_institutional_memberships_user_id",
        "institutional_memberships",
        ["user_id"],
        unique=False,
    )

    # 4. Membership Invitations (single-use hashed tokens)
    op.create_table(
        "membership_invitations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("invited_email", sa.String(length=320), nullable=False),
        sa.Column("invited_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("initial_role_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("initial_scope_type", sa.String(length=32), nullable=False),
        sa.Column("initial_scope_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("invited_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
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
            "invited_email = lower(btrim(invited_email))",
            name="ck_membership_invitations_invited_email_normalized",
        ),
        sa.CheckConstraint(
            "initial_scope_type IN ('INSTITUTION', 'DEPARTMENT', 'COURSE', 'SELF')",
            name="ck_membership_invitations_initial_scope_type_valid",
        ),
        sa.CheckConstraint(
            "(initial_scope_type = 'INSTITUTION' AND initial_scope_id IS NULL) OR "
            "(initial_scope_type IN ('DEPARTMENT', 'COURSE', 'SELF') "
            "AND initial_scope_id IS NOT NULL)",
            name="ck_membership_invitations_initial_scope_binding_consistent",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_membership_invitations_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["invited_user_id"],
            ["users.id"],
            name="fk_membership_invitations_invited_user_id_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["initial_role_id"],
            ["roles.id"],
            name="fk_membership_invitations_initial_role_id_roles",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["accepted_by_user_id"],
            ["users.id"],
            name="fk_membership_invitations_accepted_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["invited_by_user_id"],
            ["users.id"],
            name="fk_membership_invitations_invited_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_membership_invitations"),
        sa.UniqueConstraint("token_hash", name="uq_membership_invitations_token_hash"),
    )
    op.create_index(
        "ix_membership_invitations_tenant_email",
        "membership_invitations",
        ["tenant_id", "invited_email"],
        unique=False,
    )

    # 5. Membership Role Assignments (composite tenant FK -> institutional_memberships)
    op.create_table(
        "membership_role_assignments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("scope_type", sa.String(length=32), nullable=False),
        sa.Column("scope_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("assigned_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("revocation_reason", sa.String(length=255), nullable=True),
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
            "scope_type IN ('INSTITUTION', 'DEPARTMENT', 'COURSE', 'SELF')",
            name="ck_mra_scope_type_valid",
        ),
        sa.CheckConstraint(
            "(scope_type = 'INSTITUTION' AND scope_id IS NULL) OR "
            "(scope_type IN ('DEPARTMENT', 'COURSE', 'SELF') AND scope_id IS NOT NULL)",
            name="ck_mra_scope_binding_consistent",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_mra_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "membership_id"],
            ["institutional_memberships.tenant_id", "institutional_memberships.id"],
            name="fk_mra_tenant_membership",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["roles.id"],
            name="fk_mra_role_id_roles",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["assigned_by_user_id"],
            ["users.id"],
            name="fk_mra_assigned_by_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["revoked_by_user_id"],
            ["users.id"],
            name="fk_mra_revoked_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_membership_role_assignments"),
    )
    op.create_index(
        "uq_mra_active_binding",
        "membership_role_assignments",
        [
            "tenant_id",
            "membership_id",
            "role_id",
            "scope_type",
            sa.text("COALESCE(scope_id, '00000000-0000-0000-0000-000000000000'::uuid)"),
        ],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_index(
        "ix_mra_tenant_membership",
        "membership_role_assignments",
        ["tenant_id", "membership_id"],
        unique=False,
    )

    # 6. Platform Role Assignments (non-tenant SaaS operations, isolated from institutional access)
    op.create_table(
        "platform_role_assignments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("assigned_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revocation_reason", sa.String(length=255), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_platform_role_assignments_user_id_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["roles.id"],
            name="fk_platform_role_assignments_role_id_roles",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["assigned_by_user_id"],
            ["users.id"],
            name="fk_platform_role_assignments_assigned_by_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_platform_role_assignments"),
    )
    op.create_index(
        "uq_platform_role_active",
        "platform_role_assignments",
        ["user_id", "role_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )

    # 7. Append-only Authorization & Membership Audit Events
    op.create_table(
        "authz_audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("target_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("membership_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=True),
        sa.Column("resource_id", sa.String(length=128), nullable=True),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column("correlation_id", sa.String(length=64), nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "outcome IN ('success', 'denied', 'failure')",
            name="ck_authz_audit_events_outcome_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_authz_audit_events_tenant_id_tenants",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_authz_audit_events_actor_user_id_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["target_user_id"],
            ["users.id"],
            name="fk_authz_audit_events_target_user_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_authz_audit_events"),
    )
    op.create_index(
        "ix_authz_audit_events_tenant_occurred",
        "authz_audit_events",
        ["tenant_id", "occurred_at"],
        unique=False,
    )
    op.create_index(
        "ix_authz_audit_events_occurred",
        "authz_audit_events",
        ["occurred_at"],
        unique=False,
    )

    # 8. Extend user_sessions with active institutional context (composite FK)
    op.add_column(
        "user_sessions",
        sa.Column("active_tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "user_sessions",
        sa.Column("active_membership_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "user_sessions",
        sa.Column("context_selected_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_user_sessions_active_tenant_id_tenants",
        "user_sessions",
        "tenants",
        ["active_tenant_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_user_sessions_active_tenant_membership",
        "user_sessions",
        "institutional_memberships",
        ["active_tenant_id", "active_membership_id"],
        ["tenant_id", "id"],
        ondelete="SET NULL",
    )

    # 9. Enable & Force PostgreSQL Row-Level Security on tenant-owned authorization tables
    op.execute("ALTER TABLE departments ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE departments FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY tenant_allow_app_departments ON departments
          AS PERMISSIVE
          FOR ALL
          TO PUBLIC
          USING (current_user = 'campusos_app')
          WITH CHECK (current_user = 'campusos_app');
        """
    )
    op.execute(
        """
        CREATE POLICY tenant_isolation_departments ON departments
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

    op.execute("ALTER TABLE institutional_memberships ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE institutional_memberships FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY tenant_allow_app_institutional_memberships ON institutional_memberships
          AS PERMISSIVE
          FOR ALL
          TO PUBLIC
          USING (current_user = 'campusos_app')
          WITH CHECK (current_user = 'campusos_app');
        """
    )
    op.execute(
        """
        CREATE POLICY tenant_isolation_memberships_select ON institutional_memberships
          AS RESTRICTIVE
          FOR SELECT
          USING (
            tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
            OR user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid
          );
        """
    )
    op.execute(
        """
        CREATE POLICY tenant_isolation_memberships_insert ON institutional_memberships
          AS RESTRICTIVE
          FOR INSERT
          WITH CHECK (
            tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
          );
        """
    )
    op.execute(
        """
        CREATE POLICY tenant_isolation_memberships_update ON institutional_memberships
          AS RESTRICTIVE
          FOR UPDATE
          USING (
            tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
          )
          WITH CHECK (
            tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
          );
        """
    )
    op.execute(
        """
        CREATE POLICY tenant_isolation_memberships_delete ON institutional_memberships
          AS RESTRICTIVE
          FOR DELETE
          USING (
            tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
          );
        """
    )

    op.execute("ALTER TABLE membership_invitations ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE membership_invitations FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY tenant_allow_app_membership_invitations ON membership_invitations
          AS PERMISSIVE
          FOR ALL
          TO PUBLIC
          USING (current_user = 'campusos_app')
          WITH CHECK (current_user = 'campusos_app');
        """
    )
    op.execute(
        """
        CREATE POLICY tenant_isolation_invitations_select ON membership_invitations
          AS RESTRICTIVE
          FOR SELECT
          USING (
            tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
            OR (
              token_hash = NULLIF(current_setting('app.invitation_token_hash', true), '')
              AND revoked_at IS NULL
            )
          );
        """
    )
    op.execute(
        """
        CREATE POLICY tenant_isolation_invitations_insert ON membership_invitations
          AS RESTRICTIVE
          FOR INSERT
          WITH CHECK (
            tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
          );
        """
    )
    op.execute(
        """
        CREATE POLICY tenant_isolation_invitations_update ON membership_invitations
          AS RESTRICTIVE
          FOR UPDATE
          USING (
            tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
          )
          WITH CHECK (
            tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
          );
        """
    )
    op.execute(
        """
        CREATE POLICY tenant_isolation_invitations_delete ON membership_invitations
          AS RESTRICTIVE
          FOR DELETE
          USING (
            tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
          );
        """
    )

    op.execute("ALTER TABLE membership_role_assignments ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE membership_role_assignments FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY tenant_allow_app_mra ON membership_role_assignments
          AS PERMISSIVE
          FOR ALL
          TO PUBLIC
          USING (current_user = 'campusos_app')
          WITH CHECK (current_user = 'campusos_app');
        """
    )
    op.execute(
        """
        CREATE POLICY tenant_isolation_mra ON membership_role_assignments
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

    op.execute("ALTER TABLE authz_audit_events ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE authz_audit_events FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY tenant_allow_app_authz_audit ON authz_audit_events
          AS PERMISSIVE
          FOR SELECT
          TO PUBLIC
          USING (current_user = 'campusos_app');
        """
    )
    op.execute(
        """
        CREATE POLICY tenant_allow_app_authz_audit_insert ON authz_audit_events
          AS PERMISSIVE
          FOR INSERT
          TO PUBLIC
          WITH CHECK (current_user = 'campusos_app');
        """
    )
    op.execute(
        """
        CREATE POLICY tenant_isolation_authz_audit_select ON authz_audit_events
          AS RESTRICTIVE
          FOR SELECT
          USING (
            tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
            OR (
              tenant_id IS NULL
              AND NULLIF(current_setting('app.platform_audit_access', true), '') = 'true'
            )
          );
        """
    )

    # 10. Explicit least-privilege runtime grants for campusos_app
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'campusos_app') THEN
            REVOKE ALL ON TABLE
              roles,
              permissions,
              role_permissions,
              departments,
              institutional_memberships,
              membership_invitations,
              membership_role_assignments,
              platform_role_assignments,
              authz_audit_events
            FROM campusos_app;

            GRANT SELECT ON TABLE roles, permissions, role_permissions TO campusos_app;

            GRANT SELECT, INSERT, UPDATE ON TABLE
              departments,
              institutional_memberships,
              membership_invitations,
              membership_role_assignments,
              platform_role_assignments
            TO campusos_app;

            GRANT SELECT, INSERT ON TABLE authz_audit_events TO campusos_app;
          END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation_authz_audit_select ON authz_audit_events;")
    op.execute("DROP POLICY IF EXISTS tenant_allow_app_authz_audit_insert ON authz_audit_events;")
    op.execute("DROP POLICY IF EXISTS tenant_allow_app_authz_audit ON authz_audit_events;")
    op.execute("ALTER TABLE authz_audit_events NO FORCE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE authz_audit_events DISABLE ROW LEVEL SECURITY;")

    op.execute("DROP POLICY IF EXISTS tenant_isolation_mra ON membership_role_assignments;")
    op.execute("DROP POLICY IF EXISTS tenant_allow_app_mra ON membership_role_assignments;")
    op.execute("ALTER TABLE membership_role_assignments NO FORCE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE membership_role_assignments DISABLE ROW LEVEL SECURITY;")

    op.execute(
        "DROP POLICY IF EXISTS tenant_isolation_invitations_delete ON membership_invitations;"
    )
    op.execute(
        "DROP POLICY IF EXISTS tenant_isolation_invitations_update ON membership_invitations;"
    )
    op.execute(
        "DROP POLICY IF EXISTS tenant_isolation_invitations_insert ON membership_invitations;"
    )
    op.execute(
        "DROP POLICY IF EXISTS tenant_isolation_invitations_select ON membership_invitations;"
    )
    op.execute(
        "DROP POLICY IF EXISTS tenant_allow_app_membership_invitations ON membership_invitations;"
    )
    op.execute("ALTER TABLE membership_invitations NO FORCE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE membership_invitations DISABLE ROW LEVEL SECURITY;")

    op.execute(
        "DROP POLICY IF EXISTS tenant_isolation_memberships_delete ON institutional_memberships;"
    )
    op.execute(
        "DROP POLICY IF EXISTS tenant_isolation_memberships_update ON institutional_memberships;"
    )
    op.execute(
        "DROP POLICY IF EXISTS tenant_isolation_memberships_insert ON institutional_memberships;"
    )
    op.execute(
        "DROP POLICY IF EXISTS tenant_isolation_memberships_select ON institutional_memberships;"
    )
    op.execute(
        "DROP POLICY IF EXISTS tenant_allow_app_institutional_memberships "
        "ON institutional_memberships;"
    )
    op.execute("ALTER TABLE institutional_memberships NO FORCE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE institutional_memberships DISABLE ROW LEVEL SECURITY;")

    op.execute("DROP POLICY IF EXISTS tenant_isolation_departments ON departments;")
    op.execute("DROP POLICY IF EXISTS tenant_allow_app_departments ON departments;")
    op.execute("ALTER TABLE departments NO FORCE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE departments DISABLE ROW LEVEL SECURITY;")

    op.drop_constraint(
        "fk_user_sessions_active_tenant_membership", "user_sessions", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_user_sessions_active_tenant_id_tenants", "user_sessions", type_="foreignkey"
    )
    op.drop_column("user_sessions", "context_selected_at")
    op.drop_column("user_sessions", "active_membership_id")
    op.drop_column("user_sessions", "active_tenant_id")

    op.drop_index("ix_authz_audit_events_occurred", table_name="authz_audit_events")
    op.drop_index("ix_authz_audit_events_tenant_occurred", table_name="authz_audit_events")
    op.drop_table("authz_audit_events")

    op.drop_index("uq_platform_role_active", table_name="platform_role_assignments")
    op.drop_table("platform_role_assignments")

    op.drop_index("ix_mra_tenant_membership", table_name="membership_role_assignments")
    op.drop_index("uq_mra_active_binding", table_name="membership_role_assignments")
    op.drop_table("membership_role_assignments")

    op.drop_index("ix_membership_invitations_tenant_email", table_name="membership_invitations")
    op.drop_table("membership_invitations")

    op.drop_index("ix_institutional_memberships_user_id", table_name="institutional_memberships")
    op.drop_index(
        "uq_institutional_memberships_tenant_user_live",
        table_name="institutional_memberships",
    )
    op.drop_table("institutional_memberships")

    op.drop_table("departments")

    op.drop_table("role_permissions")
    op.drop_table("permissions")
    op.drop_table("roles")
