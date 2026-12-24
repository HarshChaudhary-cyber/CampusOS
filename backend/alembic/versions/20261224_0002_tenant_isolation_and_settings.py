"""Refine tenants constraints and add RLS-protected tenant_profiles and tenant_settings.

Revision ID: 20261224_0002
Revises: 20261223_0001
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261224_0002"
down_revision: str | Sequence[str] | None = "20261223_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Remove redundant unique index (uq_tenants_slug already backs slug uniqueness)
    op.drop_index("ix_tenants_slug", table_name="tenants")

    # 2. Enforce country_code ISO-2 uppercase & valid lifecycle statuses on tenants
    op.create_check_constraint(
        "ck_tenants_country_code_iso2",
        "tenants",
        "char_length(country_code) = 2 AND country_code = upper(country_code)",
    )
    op.create_check_constraint(
        "ck_tenants_status_valid",
        "tenants",
        "status IN ('provisioning', 'active', 'suspended', 'archived')",
    )

    # 3. Create foundational tenant-owned tables
    op.create_table(
        "tenant_profiles",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("default_timezone", sa.String(length=64), nullable=False),
        sa.Column("academic_year_start_month", sa.SmallInteger(), nullable=False),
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
            ["tenant_id"],
            ["tenants.id"],
            name="fk_tenant_profiles_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_tenant_profiles"),
        sa.UniqueConstraint("tenant_id", name="uq_tenant_profiles_tenant_id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_tenant_profiles_tenant_id_id"),
    )

    op.create_table(
        "tenant_settings",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("profile_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("setting_key", sa.String(length=120), nullable=False),
        sa.Column("setting_value", sa.String(length=1000), nullable=False),
        sa.Column("is_sensitive", sa.Boolean(), nullable=False),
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
            ["tenant_id"],
            ["tenants.id"],
            name="fk_tenant_settings_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "profile_id"],
            ["tenant_profiles.tenant_id", "tenant_profiles.id"],
            name="fk_tenant_settings_tenant_profile",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_tenant_settings"),
        sa.UniqueConstraint("tenant_id", "setting_key", name="uq_tenant_settings_tenant_key"),
    )
    op.create_index(
        "ix_tenant_settings_tenant_profile",
        "tenant_settings",
        ["tenant_id", "profile_id"],
        unique=False,
    )

    # 4. Enable & force PostgreSQL Row-Level Security.
    # PostgreSQL requires at least one PERMISSIVE policy to grant access at all;
    # combining a role-scoped PERMISSIVE policy with a RESTRICTIVE tenant check ensures
    # future permissive policies can NEVER OR-bypass tenant isolation.
    op.execute("ALTER TABLE tenant_profiles ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE tenant_profiles FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY tenant_allow_app_tenant_profiles ON tenant_profiles
          AS PERMISSIVE
          FOR ALL
          TO PUBLIC
          USING (current_user = 'campusos_app')
          WITH CHECK (current_user = 'campusos_app');
        """
    )
    op.execute(
        """
        CREATE POLICY tenant_isolation_tenant_profiles ON tenant_profiles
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

    op.execute("ALTER TABLE tenant_settings ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE tenant_settings FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY tenant_allow_app_tenant_settings ON tenant_settings
          AS PERMISSIVE
          FOR ALL
          TO PUBLIC
          USING (current_user = 'campusos_app')
          WITH CHECK (current_user = 'campusos_app');
        """
    )
    op.execute(
        """
        CREATE POLICY tenant_isolation_tenant_settings ON tenant_settings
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

    # 5. Grant minimal runtime privileges to campusos_app when role is provisioned
    # Explicitly revoke any default privileges on tenants and alembic_version.
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'campusos_app') THEN
            IF to_regclass('public.alembic_version') IS NOT NULL THEN
              REVOKE ALL ON TABLE alembic_version FROM campusos_app;
            END IF;
            REVOKE ALL ON TABLE tenants FROM campusos_app;
            GRANT SELECT ON TABLE tenants TO campusos_app;
            REVOKE ALL ON TABLE tenant_profiles, tenant_settings FROM campusos_app;
            GRANT SELECT, INSERT, UPDATE, DELETE
              ON TABLE tenant_profiles, tenant_settings TO campusos_app;
          END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation_tenant_settings ON tenant_settings;")
    op.execute("DROP POLICY IF EXISTS tenant_allow_app_tenant_settings ON tenant_settings;")
    op.execute("ALTER TABLE tenant_settings NO FORCE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE tenant_settings DISABLE ROW LEVEL SECURITY;")

    op.execute("DROP POLICY IF EXISTS tenant_isolation_tenant_profiles ON tenant_profiles;")
    op.execute("DROP POLICY IF EXISTS tenant_allow_app_tenant_profiles ON tenant_profiles;")
    op.execute("ALTER TABLE tenant_profiles NO FORCE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE tenant_profiles DISABLE ROW LEVEL SECURITY;")

    op.drop_index("ix_tenant_settings_tenant_profile", table_name="tenant_settings")
    op.drop_table("tenant_settings")
    op.drop_table("tenant_profiles")

    op.drop_constraint("ck_tenants_status_valid", "tenants", type_="check")
    op.drop_constraint("ck_tenants_country_code_iso2", "tenants", type_="check")
    op.create_index("ix_tenants_slug", "tenants", ["slug"], unique=True)
