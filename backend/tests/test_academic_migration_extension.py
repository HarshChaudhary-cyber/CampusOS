import contextlib
import logging
import os
import secrets
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import pytest
from sqlalchemy import text

from app.core.config import Settings
from app.database.session import DatabaseManager

pytestmark = pytest.mark.postgres
logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _require_migration_url() -> str:
    url = os.getenv("TEST_MIGRATION_DATABASE_URL", "").strip()
    if not url:
        pytest.fail("BLOCKED: TEST_MIGRATION_DATABASE_URL must be set for migration tests.")
    return url


def _resolve_admin_url(migration_url: str) -> str:
    explicit = os.getenv("TEST_ADMIN_DATABASE_URL", "").strip()
    if explicit:
        return explicit
    parsed = urlparse(migration_url)
    if parsed.hostname not in ("127.0.0.1", "localhost"):
        pytest.fail(
            "BLOCKED: TEST_ADMIN_DATABASE_URL must be set for non-local PostgreSQL hosts "
            "to test DBA-owned extension provisioning."
        )
    admin_user = os.getenv("POSTGRES_USER", "campusos_bootstrap").strip() or "campusos_bootstrap"
    admin_pw = (
        os.getenv("POSTGRES_PASSWORD", "campusos_local_dev_bootstrap").strip()
        or "campusos_local_dev_bootstrap"
    )
    port = parsed.port or 5432
    netloc = f"{admin_user}:{admin_pw}@{parsed.hostname}:{port}"
    return urlunparse(parsed._replace(netloc=netloc))


def _replace_url_credentials(base_url: str, username: str, password: str) -> str:
    parsed = urlparse(base_url)
    port = parsed.port or 5432
    return urlunparse(parsed._replace(netloc=f"{username}:{password}@{parsed.hostname}:{port}"))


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


async def _get_btree_gist_info(db: DatabaseManager) -> tuple[int, str, str] | None:
    async with db.unscoped_session() as s:
        row = (
            await s.execute(
                text(
                    "SELECT oid::int, pg_get_userbyid(extowner), extversion "
                    "FROM pg_extension WHERE extname = 'btree_gist'"
                )
            )
        ).one_or_none()
        return (int(row[0]), str(row[1]), str(row[2])) if row else None


async def _get_hardening_objects(db: DatabaseManager) -> tuple[set[str], set[str]]:
    async with db.unscoped_session() as s:
        constraints = {
            r[0]
            for r in (
                await s.execute(
                    text(
                        "SELECT conname FROM pg_constraint WHERE conname IN "
                        "('excl_academic_years_no_overlap', 'excl_academic_terms_no_overlap')"
                    )
                )
            ).all()
        }
        indexes = {
            r[0]
            for r in (
                await s.execute(
                    text(
                        "SELECT indexname FROM pg_indexes WHERE indexname = "
                        "'uq_academic_years_one_active_per_tenant'"
                    )
                )
            ).all()
        }
        return constraints, indexes


async def test_migration_0006_extension_absent_and_present_safety() -> None:
    migration_url = _require_migration_url()
    mig_db = DatabaseManager(
        Settings(
            APP_ENV="test",
            TEST_DATABASE_URL=migration_url,
            TEST_MIGRATION_DATABASE_URL=None,
            DB_POOL_SIZE=1,
            DB_MAX_OVERFLOW=0,
        )
    )
    try:
        # Prepare clean baseline at 20261224_0005 and remove btree_gist if present
        _run_alembic(migration_url, "upgrade", "head")
        _run_alembic(migration_url, "downgrade", "20261224_0005")
        async with mig_db.unscoped_session() as s:
            await s.execute(text("DROP EXTENSION IF EXISTS btree_gist;"))
        assert await _get_btree_gist_info(mig_db) is None

        # Case 1: Extension absent before upgrade -> 0006 creates it + constraints
        _run_alembic(migration_url, "upgrade", "head")
        ext_after_upgrade = await _get_btree_gist_info(mig_db)
        assert ext_after_upgrade is not None
        constraints, indexes = await _get_hardening_objects(mig_db)
        assert constraints == {
            "excl_academic_years_no_overlap",
            "excl_academic_terms_no_overlap",
        }
        assert indexes == {"uq_academic_years_one_active_per_tenant"}

        # Downgrade drops 0006 constraints/index while safely retaining trusted extension
        _run_alembic(migration_url, "downgrade", "20261224_0005")
        constraints_down, indexes_down = await _get_hardening_objects(mig_db)
        assert constraints_down == set()
        assert indexes_down == set()
        ext_retained = await _get_btree_gist_info(mig_db)
        assert ext_retained == ext_after_upgrade

        # Case 2: Extension ALREADY present before upgrade -> preserved across upgrade & downgrade
        _run_alembic(migration_url, "upgrade", "head")
        ext_case2_up = await _get_btree_gist_info(mig_db)
        assert ext_case2_up == ext_retained
        constraints2, indexes2 = await _get_hardening_objects(mig_db)
        assert constraints2 == {
            "excl_academic_years_no_overlap",
            "excl_academic_terms_no_overlap",
        }
        assert indexes2 == {"uq_academic_years_one_active_per_tenant"}

        _run_alembic(migration_url, "downgrade", "20261224_0005")
        assert await _get_btree_gist_info(mig_db) == ext_retained
        c_down2, i_down2 = await _get_hardening_objects(mig_db)
        assert c_down2 == set()
        assert i_down2 == set()
    finally:
        _run_alembic(migration_url, "upgrade", "head")
        await mig_db.dispose()


async def test_migration_0006_dba_owned_preinstalled_extension_compatibility() -> None:
    """
    Verifies migration 20261224_0006 succeeds and preserves ownership when `btree_gist`
    is pre-installed and owned by a separate non-superuser DBA role (`campusos_test_dba`)
    rather than `campusos_migrator`.
    """
    migration_url = _require_migration_url()
    admin_url = _resolve_admin_url(migration_url)
    dba_role = "campusos_test_dba"
    dba_password = f"dba_{secrets.token_hex(12)}"
    db_name = urlparse(migration_url).path.lstrip("/") or "campusos_test"

    mig_db = DatabaseManager(
        Settings(
            APP_ENV="test",
            TEST_DATABASE_URL=migration_url,
            TEST_MIGRATION_DATABASE_URL=None,
            DB_POOL_SIZE=1,
            DB_MAX_OVERFLOW=0,
        )
    )
    try:
        admin_db = DatabaseManager(
            Settings(
                APP_ENV="test",
                TEST_DATABASE_URL=admin_url,
                TEST_MIGRATION_DATABASE_URL=None,
                DB_POOL_SIZE=1,
                DB_MAX_OVERFLOW=0,
            )
        )
    except Exception as exc:  # pragma: no cover - defensive URL failure
        await mig_db.dispose()
        pytest.fail(f"BLOCKED: Unable to initialize admin DB manager: {exc}")

    dba_db: DatabaseManager | None = None
    try:
        # Verify admin connectivity before mutating test state
        try:
            async with admin_db.unscoped_session() as s:
                await s.execute(text("SELECT 1"))
        except Exception as exc:
            pytest.fail(
                f"BLOCKED: PostgreSQL admin connection failed ({type(exc).__name__}: {exc})."
            )

        # 1. Start cleanly at revision 20261224_0005 with btree_gist absent initially
        _run_alembic(migration_url, "upgrade", "head")
        _run_alembic(migration_url, "downgrade", "20261224_0005")
        async with admin_db.unscoped_session() as s:
            await s.execute(text("DROP EXTENSION IF EXISTS btree_gist;"))
        assert await _get_btree_gist_info(mig_db) is None

        # 2. Provision a separate non-superuser test DBA role (not campusos_migrator)
        async with admin_db.unscoped_session() as s:
            await s.execute(
                text(
                    f"""
                    DO $$
                    BEGIN
                      IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{dba_role}') THEN
                        EXECUTE format('REVOKE ALL ON SCHEMA public FROM %I', '{dba_role}');
                        EXECUTE format(
                          'REVOKE ALL ON DATABASE %I FROM %I', '{db_name}', '{dba_role}'
                        );
                        EXECUTE format('DROP ROLE %I', '{dba_role}');
                      END IF;
                      EXECUTE format(
                        'CREATE ROLE %I WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE '
                        'NOREPLICATION NOBYPASSRLS PASSWORD %L',
                        '{dba_role}',
                        '{dba_password}'
                      );
                    END
                    $$;
                    """
                )
            )
            await s.execute(text(f'GRANT CREATE ON DATABASE "{db_name}" TO "{dba_role}";'))
            await s.execute(text(f'GRANT USAGE, CREATE ON SCHEMA public TO "{dba_role}";'))

            is_super = (
                await s.execute(
                    text("SELECT rolsuper FROM pg_roles WHERE rolname = :r"),
                    {"r": dba_role},
                )
            ).scalar_one()
            assert is_super is False

        # 3. Connect as the separate non-superuser DBA role and pre-install btree_gist
        dba_url = _replace_url_credentials(migration_url, dba_role, dba_password)
        dba_db = DatabaseManager(
            Settings(
                APP_ENV="test",
                TEST_DATABASE_URL=dba_url,
                TEST_MIGRATION_DATABASE_URL=None,
                DB_POOL_SIZE=1,
                DB_MAX_OVERFLOW=0,
            )
        )
        async with dba_db.unscoped_session() as s:
            await s.execute(text("CREATE EXTENSION btree_gist;"))

        # 4. Record OID, owner, and version; confirm owner is DBA role != migrator role
        ext_initial = await _get_btree_gist_info(mig_db)
        assert ext_initial is not None
        ext_oid, ext_owner, ext_version = ext_initial
        migrator_user = urlparse(migration_url).username
        assert ext_owner == dba_role
        assert ext_owner != migrator_user
        logger.info(
            "DBA pre-installed btree_gist: oid=%s owner=%s version=%s (migrator=%s)",
            ext_oid,
            ext_owner,
            ext_version,
            migrator_user,
        )

        # 5. Run Alembic upgrade to head using normal campusos_migrator connection
        _run_alembic(migration_url, "upgrade", "head")

        # 6-8. Verify extension OID/owner/version unchanged and 0006 constraints/indexes exist
        ext_after_upgrade = await _get_btree_gist_info(mig_db)
        assert ext_after_upgrade == (ext_oid, ext_owner, ext_version)
        logger.info("After 0006 upgrade: %s", ext_after_upgrade)
        constraints, indexes = await _get_hardening_objects(mig_db)
        assert constraints == {
            "excl_academic_years_no_overlap",
            "excl_academic_terms_no_overlap",
        }
        assert indexes == {"uq_academic_years_one_active_per_tenant"}

        # 9-10. Downgrade to 20261224_0005 as campusos_migrator -> constraints removed,
        # DBA-owned extension retained with identical OID, owner, and version
        _run_alembic(migration_url, "downgrade", "20261224_0005")
        c_down, i_down = await _get_hardening_objects(mig_db)
        assert c_down == set()
        assert i_down == set()
        ext_after_downgrade = await _get_btree_gist_info(mig_db)
        assert ext_after_downgrade == (ext_oid, ext_owner, ext_version)
        logger.info("After 0006 downgrade: %s", ext_after_downgrade)
    finally:
        # 11. Restore clean campusos_test state owned by campusos_migrator at head
        with contextlib.suppress(Exception):
            _run_alembic(migration_url, "downgrade", "20261224_0005")
        with contextlib.suppress(Exception):
            async with admin_db.unscoped_session() as s:
                await s.execute(text("DROP EXTENSION IF EXISTS btree_gist;"))
                await s.execute(
                    text(
                        f"""
                        DO $$
                        BEGIN
                          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{dba_role}') THEN
                            EXECUTE format('REVOKE ALL ON SCHEMA public FROM %I', '{dba_role}');
                            EXECUTE format(
                              'REVOKE ALL ON DATABASE %I FROM %I', '{db_name}', '{dba_role}'
                            );
                            EXECUTE format('DROP ROLE %I', '{dba_role}');
                          END IF;
                        END
                        $$;
                        """
                    )
                )
        with contextlib.suppress(Exception):
            _run_alembic(migration_url, "upgrade", "head")
        if dba_db is not None:
            await dba_db.dispose()
        await admin_db.dispose()
        await mig_db.dispose()
