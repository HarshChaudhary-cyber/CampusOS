import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError

from app.core.config import Settings
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.tenants.contracts import TenantSettingUpsert
from app.modules.tenants.service import TenantSettingsService

pytestmark = pytest.mark.postgres

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _require_live_postgres_settings() -> tuple[str, str]:
    runtime_url = os.getenv("TEST_DATABASE_URL", "").strip()
    migration_url = os.getenv("TEST_MIGRATION_DATABASE_URL", "").strip()
    if not runtime_url or not migration_url:
        pytest.fail(
            "BLOCKED: TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL must be set to run "
            "live PostgreSQL RLS security tests."
        )
    return runtime_url, migration_url


def _run_alembic(migration_url: str, *args: str) -> None:
    env = os.environ.copy()
    env["APP_ENV"] = "test"
    env["TEST_MIGRATION_DATABASE_URL"] = migration_url
    subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(BACKEND_DIR),
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
async def live_db_pair() -> AsyncIterator[tuple[DatabaseManager, DatabaseManager]]:
    """
    Provide:
    - migrator_db: runs Alembic upgrade/downgrade/upgrade & seeds two tenants
    - app_db: restricted `campusos_app` runtime pool (`pool_size=1`, `max_overflow=0`)
      so connection-reuse tests deterministically hit the exact same backend connection.
    """
    runtime_url, migration_url = _require_live_postgres_settings()

    # Verify Alembic upgrade -> downgrade -> upgrade reversibility in disposable test DB
    _run_alembic(migration_url, "upgrade", "head")
    _run_alembic(migration_url, "downgrade", "base")
    _run_alembic(migration_url, "upgrade", "head")

    migrator_db = DatabaseManager(
        Settings(
            APP_ENV="test",
            TEST_DATABASE_URL=migration_url,
            TEST_MIGRATION_DATABASE_URL=None,
            DB_POOL_SIZE=1,
            DB_MAX_OVERFLOW=0,
        )
    )
    app_db = DatabaseManager(
        Settings(
            APP_ENV="test",
            TEST_DATABASE_URL=runtime_url,
            TEST_MIGRATION_DATABASE_URL=migration_url,
            DB_POOL_SIZE=1,
            DB_MAX_OVERFLOW=0,
            DB_STATEMENT_CACHE_SIZE=0,
        )
    )
    try:
        async with migrator_db.unscoped_session() as session:
            await session.execute(
                text("TRUNCATE TABLE tenant_settings, tenant_profiles, tenants CASCADE;")
            )
        yield migrator_db, app_db
    finally:
        await app_db.dispose()
        await migrator_db.dispose()


async def _seed_tenants(migrator_db: DatabaseManager) -> tuple[TenantContext, TenantContext]:
    tid_a = uuid.uuid4()
    tid_b = uuid.uuid4()
    async with migrator_db.unscoped_session() as session:
        await session.execute(
            text(
                "INSERT INTO tenants (id, slug, name, country_code, status) "
                "VALUES (:id_a, :slug_a, 'Tenant A University', 'IN', 'active'), "
                "       (:id_b, :slug_b, 'Tenant B University', 'IN', 'active')"
            ),
            {
                "id_a": tid_a,
                "slug_a": f"tenant-a-{tid_a.hex[:8]}",
                "id_b": tid_b,
                "slug_b": f"tenant-b-{tid_b.hex[:8]}",
            },
        )
    return (
        TenantContext(tenant_id=tid_a, tenant_slug="tenant-a", source="controlled_test"),
        TenantContext(tenant_id=tid_b, tenant_slug="tenant-b", source="controlled_test"),
    )


async def test_postgres_rls_complete_isolation_suite(
    live_db_pair: tuple[DatabaseManager, DatabaseManager],
) -> None:
    migrator_db, app_db = live_db_pair
    ctx_a, ctx_b = await _seed_tenants(migrator_db)

    # 1 & 2. Tenant A and Tenant B can write and read their own data (same key allowed)
    async with app_db.tenant_session(ctx_a) as s_a:
        svc_a = TenantSettingsService(s_a, ctx_a)
        prof_a = await svc_a.get_or_create_profile(display_name="Alpha University")
        set_a = await svc_a.upsert_setting(
            "theme.default", TenantSettingUpsert(setting_value="light")
        )
        assert set_a.tenant_id == ctx_a.tenant_id

    async with app_db.tenant_session(ctx_b) as s_b:
        svc_b = TenantSettingsService(s_b, ctx_b)
        prof_b = await svc_b.get_or_create_profile(display_name="Beta University")
        set_b = await svc_b.upsert_setting(
            "theme.default", TenantSettingUpsert(setting_value="dark")
        )
        assert set_b.tenant_id == ctx_b.tenant_id
        assert prof_b.id != prof_a.id

    # 3. Tenant A cannot read Tenant B data even via raw SELECT without SQL WHERE clause
    async with app_db.tenant_session(ctx_a) as s_a:
        raw_rows = (
            await s_a.execute(text("SELECT tenant_id, setting_value FROM tenant_settings"))
        ).all()
        assert len(raw_rows) == 1
        assert raw_rows[0][0] == ctx_a.tenant_id
        assert raw_rows[0][1] == "light"

    # 4. Tenant A cannot update Tenant B data
    async with app_db.tenant_session(ctx_a) as s_a:
        upd = await s_a.execute(
            text("UPDATE tenant_settings SET setting_value = 'tampered' WHERE id = :target_id"),
            {"target_id": set_b.id},
        )
        assert upd.rowcount == 0

    # 5. Tenant A cannot delete Tenant B data
    async with app_db.tenant_session(ctx_a) as s_a:
        dlt = await s_a.execute(
            text("DELETE FROM tenant_settings WHERE id = :target_id"),
            {"target_id": set_b.id},
        )
        assert dlt.rowcount == 0

    # Verify Tenant B row remains intact
    async with app_db.tenant_session(ctx_b) as s_b:
        b_rows = await TenantSettingsService(s_b, ctx_b).list_settings()
        assert len(b_rows) == 1
        assert b_rows[0].setting_value == "dark"

    # 6. Missing tenant context returns 0 rows and rejects writes
    async with app_db.unscoped_session() as s_none:
        none_rows = (await s_none.execute(text("SELECT id FROM tenant_settings"))).all()
        assert none_rows == []

    with pytest.raises(DBAPIError):
        async with app_db.unscoped_session() as s_none:
            await s_none.execute(
                text(
                    "INSERT INTO tenant_profiles "
                    "(id, tenant_id, display_name, default_timezone, academic_year_start_month) "
                    "VALUES (:id, :tid, 'Illegal', 'UTC', 7)"
                ),
                {"id": uuid.uuid4(), "tid": ctx_a.tenant_id},
            )

    # 7. Invalid tenant context fails safely
    with pytest.raises(DBAPIError):
        async with app_db.unscoped_session() as s_bad:
            await s_bad.execute(
                text("SELECT set_config('app.current_tenant_id', 'not-a-uuid', true)")
            )
            await s_bad.execute(text("SELECT id FROM tenant_settings"))

    # 8. Reused pooled connection (pool_size=1) does NOT retain previous tenant context
    async with app_db.unscoped_session() as s_reused:
        setting_val = (
            await s_reused.execute(text("SELECT current_setting('app.current_tenant_id', true)"))
        ).scalar_one()
        assert setting_val in (None, "")
        assert (await s_reused.execute(text("SELECT id FROM tenant_settings"))).all() == []

    # 9. Rollback clears transaction's tenant context on reused pooled connection
    with pytest.raises(RuntimeError, match="force rollback"):
        async with app_db.tenant_session(ctx_a):
            raise RuntimeError("force rollback")

    async with app_db.unscoped_session() as s_after_rb:
        setting_val = (
            await s_after_rb.execute(text("SELECT current_setting('app.current_tenant_id', true)"))
        ).scalar_one()
        assert setting_val in (None, "")
        assert (await s_after_rb.execute(text("SELECT id FROM tenant_settings"))).all() == []

    # 10. Runtime role cannot bypass RLS and does not own protected tables
    async with app_db.unscoped_session() as s_role:
        role_info = (
            await s_role.execute(
                text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
            )
        ).one()
        assert role_info[0] is False
        assert role_info[1] is False

        owners = (
            await s_role.execute(
                text(
                    "SELECT tablename, tableowner FROM pg_tables "
                    "WHERE schemaname = 'public' "
                    "AND tablename IN ('tenants', 'tenant_profiles', 'tenant_settings')"
                )
            )
        ).all()
        assert len(owners) == 3
        for _, owner in owners:
            assert owner != "campusos_app"

        # 10a. Verify campusos_app effective table grants (no write on tenants or alembic_version)
        grants = (
            await s_role.execute(
                text(
                    "SELECT table_name, privilege_type FROM information_schema.role_table_grants "
                    "WHERE table_schema = 'public' AND grantee = 'campusos_app' "
                    "ORDER BY table_name, privilege_type"
                )
            )
        ).all()
        grant_map: dict[str, set[str]] = {}
        for tbl, priv in grants:
            grant_map.setdefault(tbl, set()).add(priv)
        assert grant_map.get("alembic_version", set()) == set()
        assert grant_map.get("tenants") == {"SELECT"}
        assert grant_map.get("tenant_profiles") == {"SELECT", "INSERT", "UPDATE", "DELETE"}
        assert grant_map.get("tenant_settings") == {"SELECT", "INSERT", "UPDATE", "DELETE"}

    # 10b. Even table owner (migrator) is blocked from SELECT on protected rows under FORCE RLS
    async with migrator_db.unscoped_session() as s_mig:
        mig_rows = (await s_mig.execute(text("SELECT id FROM tenant_settings"))).all()
        assert mig_rows == []

    # 11. Runtime role cannot disable RLS
    with pytest.raises(ProgrammingError):
        async with app_db.unscoped_session() as s_priv:
            await s_priv.execute(text("ALTER TABLE tenant_settings DISABLE ROW LEVEL SECURITY"))

    # 12. Cross-tenant foreign-key relationship (Tenant A setting -> Tenant B profile) rejected
    with pytest.raises(IntegrityError):
        async with app_db.tenant_session(ctx_a) as s_fk:
            await s_fk.execute(
                text(
                    "INSERT INTO tenant_settings "
                    "(id, tenant_id, profile_id, setting_key, setting_value, is_sensitive) "
                    "VALUES (:id, :tid_a, :prof_b, 'cross.fk', 'blocked', false)"
                ),
                {"id": uuid.uuid4(), "tid_a": ctx_a.tenant_id, "prof_b": prof_b.id},
            )
