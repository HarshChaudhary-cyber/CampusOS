import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import text

from app.core.config import Settings
from app.database.session import DatabaseManager

pytestmark = pytest.mark.postgres

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _require_migration_url() -> str:
    url = os.getenv("TEST_MIGRATION_DATABASE_URL", "").strip()
    if not url:
        pytest.fail("BLOCKED: TEST_MIGRATION_DATABASE_URL must be set for migration tests.")
    return url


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


async def _get_btree_gist_info(db: DatabaseManager) -> tuple[int, str] | None:
    async with db.unscoped_session() as s:
        row = (
            await s.execute(
                text(
                    "SELECT oid::int, pg_get_userbyid(extowner) "
                    "FROM pg_extension WHERE extname = 'btree_gist'"
                )
            )
        ).one_or_none()
        return (int(row[0]), str(row[1])) if row else None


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
