import os
from urllib.parse import urlparse, urlunparse

import pytest
from scripts.seed_admissions_e2e import seed_e2e_data
from sqlalchemy import text

from app.core.config import Settings
from app.database.disposable_guard import (
    DISPOSABLE_DB_NAME,
    DisposableDatabaseSafetyError,
    verify_disposable_connection_pair,
)
from app.database.session import DatabaseManager

pytestmark = pytest.mark.postgres


def _require_disposable_urls() -> tuple[str, str]:
    runtime_url = os.getenv("TEST_DATABASE_URL", "").strip()
    migration_url = os.getenv("TEST_MIGRATION_DATABASE_URL", "").strip()
    if not runtime_url or not migration_url:
        pytest.fail(
            "BLOCKED: TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL must be set for "
            "live PostgreSQL seeder safety tests."
        )
    return runtime_url, migration_url


async def test_live_seeder_dual_connection_identity_and_fail_closed_guard() -> None:
    runtime_url, migration_url = _require_disposable_urls()

    mig_db = DatabaseManager(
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
        mig_id, app_id = await verify_disposable_connection_pair(mig_db, app_db)
        assert mig_id == app_id
        assert mig_id.current_database == DISPOSABLE_DB_NAME
        assert isinstance(mig_id.db_oid, int) and mig_id.db_oid > 0
        assert isinstance(mig_id.server_addr, str) and bool(mig_id.server_addr.strip())
        assert isinstance(mig_id.server_port, int) and 1 <= mig_id.server_port <= 65535
        assert isinstance(mig_id.postmaster_start_time, str) and bool(
            mig_id.postmaster_start_time.strip()
        )
    finally:
        await app_db.dispose()
        await mig_db.dispose()

    # Seed once cleanly when both connections point to the verified disposable campusos_test DB
    summary = await seed_e2e_data(runtime_url=runtime_url, migration_url=migration_url)
    assert "alpha_tenant_id" in summary
    assert "beta_tenant_id" in summary

    # Reject non-campusos_test URL cleanly without touching seeded rows in campusos_test
    parsed_runtime = urlparse(runtime_url)
    bad_runtime = urlunparse(parsed_runtime._replace(path="/campusos"))
    with pytest.raises(DisposableDatabaseSafetyError, match="campusos_test"):
        await seed_e2e_data(runtime_url=bad_runtime, migration_url=migration_url)

    # Reject unreachable port on runtime connection BEFORE migration executes TRUNCATE
    bad_host = parsed_runtime.hostname or "127.0.0.1"
    bad_user = parsed_runtime.username or "campusos_app"
    bad_pw = parsed_runtime.password or ""
    bad_port_runtime = urlunparse(
        parsed_runtime._replace(netloc=f"{bad_user}:{bad_pw}@{bad_host}:59999")
    )
    with pytest.raises(DisposableDatabaseSafetyError, match="TEST_DATABASE_URL"):
        await seed_e2e_data(runtime_url=bad_port_runtime, migration_url=migration_url)

    # Confirm migration DB's TRUNCATE never ran when runtime validation aborted
    check_db = DatabaseManager(
        Settings(
            APP_ENV="test",
            TEST_DATABASE_URL=migration_url,
            TEST_MIGRATION_DATABASE_URL=None,
            DB_POOL_SIZE=1,
            DB_MAX_OVERFLOW=0,
        )
    )
    try:
        async with check_db.unscoped_session() as s:
            tenant_count = (await s.execute(text("SELECT count(*) FROM tenants"))).scalar_one()
        assert tenant_count == 2
    finally:
        await check_db.dispose()
