import logging
import os
import re
import secrets
import subprocess
import sys
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

import pytest
from sqlalchemy import text

from app.core.config import Settings
from app.database.session import DatabaseManager

pytestmark = pytest.mark.postgres
logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[1]
DISPOSABLE_DB_NAME = "campusos_test"
TEMP_DBA_ROLE_PREFIX = "campusos_test_dba_"
_SAFE_IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{1,62}$")


@dataclass(frozen=True)
class _PgTargetIdentity:
    current_database: str | None
    db_oid: int | None
    server_addr: str | None
    server_port: int | None
    postmaster_start_time: str | None


def _assert_disposable_db_url(url: str, source_name: str) -> str:
    parsed = urlparse(url)
    db_name = parsed.path.lstrip("/")
    if db_name != DISPOSABLE_DB_NAME:
        pytest.fail(
            f"SAFETY BLOCK: {source_name} must target disposable database "
            f"{DISPOSABLE_DB_NAME!r}, got {db_name!r}."
        )
    return url


def _require_migration_url() -> str:
    url = os.getenv("TEST_MIGRATION_DATABASE_URL", "").strip()
    if not url:
        pytest.fail("BLOCKED: TEST_MIGRATION_DATABASE_URL must be set for migration tests.")
    return _assert_disposable_db_url(url, "TEST_MIGRATION_DATABASE_URL")


def _resolve_admin_url(migration_url: str) -> str:
    explicit = os.getenv("TEST_ADMIN_DATABASE_URL", "").strip()
    if explicit:
        return _assert_disposable_db_url(explicit, "TEST_ADMIN_DATABASE_URL")
    parsed = urlparse(_assert_disposable_db_url(migration_url, "TEST_MIGRATION_DATABASE_URL"))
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
    return urlunparse(parsed._replace(netloc=netloc, path=f"/{DISPOSABLE_DB_NAME}"))


def _replace_url_credentials(base_url: str, username: str, password: str) -> str:
    parsed = urlparse(_assert_disposable_db_url(base_url, "base_url"))
    port = parsed.port or 5432
    return urlunparse(parsed._replace(netloc=f"{username}:{password}@{parsed.hostname}:{port}"))


async def _fetch_pg_identity(db: Any) -> _PgTargetIdentity:
    """
    Query PostgreSQL directly for server and database identity without masking NULLs.
    Requires explicit TCP network metadata (`inet_server_addr`, `inet_server_port`) so
    missing/unavailable identity information always fails closed.
    """
    async with db.unscoped_session() as s:
        row = (
            await s.execute(
                text(
                    "SELECT "
                    "current_database()::text, "
                    "(SELECT oid::int FROM pg_database WHERE datname = current_database()), "
                    "inet_server_addr()::text, "
                    "inet_server_port()::int, "
                    "pg_postmaster_start_time()::text"
                )
            )
        ).one()
    return _PgTargetIdentity(
        current_database=row[0] if row[0] is None else str(row[0]),
        db_oid=row[1] if row[1] is None or isinstance(row[1], bool) else int(row[1]),
        server_addr=row[2] if row[2] is None else str(row[2]),
        server_port=row[3] if row[3] is None or isinstance(row[3], bool) else int(row[3]),
        postmaster_start_time=row[4] if row[4] is None else str(row[4]),
    )


def _validate_pg_identity(identity: _PgTargetIdentity, label: str) -> _PgTargetIdentity:
    """
    Fail closed unless all 5 server/database identity fields are present, valid, and
    `current_database` is strictly `campusos_test`. Never compares usernames or passwords.
    """
    if not isinstance(identity.current_database, str) or not identity.current_database.strip():
        pytest.fail(
            f"SAFETY BLOCK: {label} PostgreSQL connection returned missing current_database()."
        )
    if identity.current_database != DISPOSABLE_DB_NAME:
        pytest.fail(
            f"SAFETY BLOCK: {label} PostgreSQL connection reported "
            f"current_database()={identity.current_database!r}; expected {DISPOSABLE_DB_NAME!r}."
        )
    if (
        isinstance(identity.db_oid, bool)
        or not isinstance(identity.db_oid, int)
        or identity.db_oid <= 0
    ):
        pytest.fail(
            f"SAFETY BLOCK: {label} PostgreSQL connection returned invalid db_oid="
            f"{identity.db_oid!r}."
        )
    if not isinstance(identity.server_addr, str) or not identity.server_addr.strip():
        pytest.fail(
            f"SAFETY BLOCK: {label} PostgreSQL connection returned missing server_addr="
            f"{identity.server_addr!r}."
        )
    if (
        isinstance(identity.server_port, bool)
        or not isinstance(identity.server_port, int)
        or not (1 <= identity.server_port <= 65535)
    ):
        pytest.fail(
            f"SAFETY BLOCK: {label} PostgreSQL connection returned invalid server_port="
            f"{identity.server_port!r}."
        )
    if (
        not isinstance(identity.postmaster_start_time, str)
        or not identity.postmaster_start_time.strip()
    ):
        pytest.fail(
            f"SAFETY BLOCK: {label} PostgreSQL connection returned missing "
            f"postmaster_start_time={identity.postmaster_start_time!r}."
        )
    return identity


def _assert_matching_disposable_identities(
    reference_identity: _PgTargetIdentity,
    candidate_identity: _PgTargetIdentity,
    *,
    reference_label: str = "migration",
    candidate_label: str = "admin",
) -> None:
    """
    Require exact match across all 5 PostgreSQL server/database identity fields
    (`current_database`, `db_oid`, `server_addr`, `server_port`, `postmaster_start_time`).
    """
    ref = _validate_pg_identity(reference_identity, reference_label)
    cand = _validate_pg_identity(candidate_identity, candidate_label)

    mismatches: list[str] = []
    if ref.current_database != cand.current_database:
        mismatches.append("current_database")
    if ref.db_oid != cand.db_oid:
        mismatches.append("db_oid")
    if ref.server_addr != cand.server_addr:
        mismatches.append("server_addr")
    if ref.server_port != cand.server_port:
        mismatches.append("server_port")
    if ref.postmaster_start_time != cand.postmaster_start_time:
        mismatches.append("postmaster_start_time")

    if mismatches:
        pytest.fail(
            f"SAFETY BLOCK: {reference_label} and {candidate_label} connections do not point to "
            f"the same PostgreSQL server/database instance (mismatched {', '.join(mismatches)}): "
            f"{reference_label}={ref}, {candidate_label}={cand}."
        )


async def _verify_disposable_database(db: Any, *, label: str) -> _PgTargetIdentity:
    identity = await _fetch_pg_identity(db)
    return _validate_pg_identity(identity, label)


async def _verify_matching_disposable_database(
    reference_identity: _PgTargetIdentity,
    candidate_db: Any,
    *,
    reference_label: str = "migration",
    candidate_label: str,
) -> _PgTargetIdentity:
    candidate_identity = await _fetch_pg_identity(candidate_db)
    _assert_matching_disposable_identities(
        reference_identity,
        candidate_identity,
        reference_label=reference_label,
        candidate_label=candidate_label,
    )
    return candidate_identity


async def _verify_same_disposable_database(
    mig_db: Any,
    admin_db: Any,
) -> tuple[_PgTargetIdentity, _PgTargetIdentity]:
    mig_identity = await _verify_disposable_database(mig_db, label="migration")
    admin_identity = await _verify_matching_disposable_database(
        mig_identity,
        admin_db,
        reference_label="migration",
        candidate_label="admin",
    )
    return mig_identity, admin_identity


def _get_alembic_head_revision() -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    script = ScriptDirectory.from_config(cfg)
    head = script.get_current_head()
    assert head is not None
    return head


def _run_alembic(migration_url: str, *args: str) -> None:
    safe_url = _assert_disposable_db_url(migration_url, "TEST_MIGRATION_DATABASE_URL")
    env = os.environ.copy()
    env["APP_ENV"] = "test"
    env["TEST_MIGRATION_DATABASE_URL"] = safe_url
    subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(BACKEND_DIR),
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


async def _get_alembic_revision(db: DatabaseManager) -> str | None:
    async with db.unscoped_session() as s:
        return (
            await s.execute(text("SELECT version_num FROM alembic_version"))
        ).scalar_one_or_none()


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


async def _dispose_safely(
    db: DatabaseManager | None,
    label: str,
    cleanup_errors: list[str],
) -> None:
    if db is None:
        return
    try:
        await db.dispose()
    except Exception as exc:
        cleanup_errors.append(f"dispose {label}: {type(exc).__name__}: {exc}")


def _raise_with_cleanup_status(
    orig_exc: BaseException | None,
    cleanup_errors: list[str],
) -> None:
    if not cleanup_errors:
        return
    joined = "; ".join(cleanup_errors)
    if orig_exc is not None:
        raise RuntimeError(
            f"Original test failure: {type(orig_exc).__name__}: {orig_exc}; "
            f"Cleanup failures: {joined}"
        ) from orig_exc
    raise AssertionError(f"Cleanup/post-condition verification failed: {joined}")


class _FakeIdentityResult:
    def __init__(self, row: tuple[Any, ...]) -> None:
        self._row = row

    def one(self) -> tuple[Any, ...]:
        return self._row


class _FakeIdentitySession:
    def __init__(self, row: tuple[Any, ...]) -> None:
        self._row = row
        self.statements: list[str] = []

    async def execute(self, statement: Any) -> _FakeIdentityResult:
        self.statements.append(str(statement))
        return _FakeIdentityResult(self._row)


class _FakeIdentityDb:
    def __init__(self, row: tuple[Any, ...]) -> None:
        self.session = _FakeIdentitySession(row)

    @asynccontextmanager
    async def unscoped_session(self):  # type: ignore[no-untyped-def]
        yield self.session


def test_disposable_database_guard_rejects_non_test_targets() -> None:
    for bad_url in (
        "postgresql+asyncpg://u:p@127.0.0.1:5432/campusos",
        "postgresql+asyncpg://u:p@127.0.0.1:5432/campusos_prod",
        "postgresql+asyncpg://u:p@127.0.0.1:5432/postgres",
        "postgresql+asyncpg://u:p@127.0.0.1:5432/",
    ):
        with pytest.raises(pytest.fail.Exception, match="SAFETY BLOCK"):
            _assert_disposable_db_url(bad_url, "TEST_MIGRATION_DATABASE_URL")

    ok_url = "postgresql+asyncpg://u:p@127.0.0.1:5432/campusos_test"
    assert _assert_disposable_db_url(ok_url, "TEST_MIGRATION_DATABASE_URL") == ok_url


def test_disposable_database_guard_accepts_identical_and_rejects_mismatched_pg_identity() -> None:
    good_mig = _PgTargetIdentity(
        "campusos_test", 16385, "172.17.0.2/32", 5432, "2026-12-24 10:00:00"
    )
    good_admin = _PgTargetIdentity(
        "campusos_test", 16385, "172.17.0.2/32", 5432, "2026-12-24 10:00:00"
    )
    _assert_matching_disposable_identities(good_mig, good_admin)

    # Different database name
    wrong_db = _PgTargetIdentity("campusos", 16384, "172.17.0.2/32", 5432, "2026-12-24 10:00:00")
    with pytest.raises(pytest.fail.Exception, match="current_database\\(\\)='campusos'"):
        _assert_matching_disposable_identities(good_mig, wrong_db)

    # Different database OID
    different_oid = _PgTargetIdentity(
        "campusos_test", 99999, "172.17.0.2/32", 5432, "2026-12-24 10:00:00"
    )
    with pytest.raises(pytest.fail.Exception, match="mismatched db_oid"):
        _assert_matching_disposable_identities(good_mig, different_oid)

    # Different server address
    different_addr = _PgTargetIdentity(
        "campusos_test", 16385, "10.0.0.42/32", 5432, "2026-12-24 10:00:00"
    )
    with pytest.raises(pytest.fail.Exception, match="mismatched server_addr"):
        _assert_matching_disposable_identities(good_mig, different_addr)

    # Different server port
    different_port = _PgTargetIdentity(
        "campusos_test", 16385, "172.17.0.2/32", 5433, "2026-12-24 10:00:00"
    )
    with pytest.raises(pytest.fail.Exception, match="mismatched server_port"):
        _assert_matching_disposable_identities(good_mig, different_port)

    # Different postmaster start time
    different_server = _PgTargetIdentity(
        "campusos_test", 16385, "172.17.0.2/32", 5432, "2026-12-24 11:00:00"
    )
    with pytest.raises(pytest.fail.Exception, match="mismatched postmaster_start_time"):
        _assert_matching_disposable_identities(good_mig, different_server)


def test_disposable_database_guard_rejects_missing_or_invalid_identity_fields() -> None:
    good_mig = _PgTargetIdentity(
        "campusos_test", 16385, "172.17.0.2/32", 5432, "2026-12-24 10:00:00"
    )
    invalid_candidates = [
        _PgTargetIdentity(None, 16385, "172.17.0.2/32", 5432, "2026-12-24 10:00:00"),
        _PgTargetIdentity("   ", 16385, "172.17.0.2/32", 5432, "2026-12-24 10:00:00"),
        _PgTargetIdentity("campusos_test", None, "172.17.0.2/32", 5432, "2026-12-24 10:00:00"),
        _PgTargetIdentity("campusos_test", 0, "172.17.0.2/32", 5432, "2026-12-24 10:00:00"),
        _PgTargetIdentity("campusos_test", -1, "172.17.0.2/32", 5432, "2026-12-24 10:00:00"),
        _PgTargetIdentity("campusos_test", 16385, None, 5432, "2026-12-24 10:00:00"),
        _PgTargetIdentity("campusos_test", 16385, "", 5432, "2026-12-24 10:00:00"),
        _PgTargetIdentity("campusos_test", 16385, "172.17.0.2/32", None, "2026-12-24 10:00:00"),
        _PgTargetIdentity("campusos_test", 16385, "172.17.0.2/32", 0, "2026-12-24 10:00:00"),
        _PgTargetIdentity("campusos_test", 16385, "172.17.0.2/32", 70000, "2026-12-24 10:00:00"),
        _PgTargetIdentity("campusos_test", 16385, "172.17.0.2/32", 5432, None),
        _PgTargetIdentity("campusos_test", 16385, "172.17.0.2/32", 5432, " "),
    ]
    for bad in invalid_candidates:
        with pytest.raises(pytest.fail.Exception, match="SAFETY BLOCK"):
            _assert_matching_disposable_identities(good_mig, bad)


async def test_dba_connection_enforces_complete_identity_rules() -> None:
    mig_ref = _PgTargetIdentity(
        "campusos_test", 16385, "172.17.0.2/32", 5432, "2026-12-24 10:00:00"
    )

    matching_dba = _FakeIdentityDb(
        ("campusos_test", 16385, "172.17.0.2/32", 5432, "2026-12-24 10:00:00")
    )
    verified = await _verify_matching_disposable_database(
        mig_ref, matching_dba, reference_label="migration", candidate_label="dba"
    )
    assert verified == mig_ref

    for bad_row, expected_pattern in (
        (("campusos", 16385, "172.17.0.2/32", 5432, "2026-12-24 10:00:00"), "current_database"),
        (
            ("campusos_test", 16386, "172.17.0.2/32", 5432, "2026-12-24 10:00:00"),
            "mismatched db_oid",
        ),
        (
            ("campusos_test", 16385, "192.168.1.99/32", 5432, "2026-12-24 10:00:00"),
            "mismatched server_addr",
        ),
        (
            ("campusos_test", 16385, "172.17.0.2/32", 5433, "2026-12-24 10:00:00"),
            "mismatched server_port",
        ),
        (
            ("campusos_test", 16385, "172.17.0.2/32", 5432, "2026-12-24 10:05:00"),
            "mismatched postmaster_start_time",
        ),
        (
            ("campusos_test", 16385, None, 5432, "2026-12-24 10:00:00"),
            "missing server_addr",
        ),
    ):
        bad_dba = _FakeIdentityDb(bad_row)
        with pytest.raises(pytest.fail.Exception, match=expected_pattern):
            await _verify_matching_disposable_database(
                mig_ref, bad_dba, reference_label="migration", candidate_label="dba"
            )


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
    isolation_verified = False
    orig_exc: BaseException | None = None
    try:
        try:
            mig_identity = await _verify_disposable_database(mig_db, label="migration")
            isolation_verified = True
            logger.info(
                "Verified disposable migration target: db=%s oid=%s addr=%s port=%s postmaster=%s",
                mig_identity.current_database,
                mig_identity.db_oid,
                mig_identity.server_addr,
                mig_identity.server_port,
                mig_identity.postmaster_start_time,
            )

            # Prepare clean baseline at 20261224_0005 and remove btree_gist if present
            _run_alembic(migration_url, "upgrade", "head")
            _run_alembic(migration_url, "downgrade", "20261224_0005")
            async with mig_db.unscoped_session() as s:
                await s.execute(text("DROP EXTENSION IF EXISTS btree_gist;"))
            assert await _get_btree_gist_info(mig_db) is None

            # Case 1: Extension absent before upgrade -> 0006 creates it + constraints
            _run_alembic(migration_url, "upgrade", "20261224_0006")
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

            # Case 2: Extension already present before upgrade -> preserved across up/down
            _run_alembic(migration_url, "upgrade", "20261224_0006")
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
        except BaseException as exc:
            orig_exc = exc
            raise
    finally:
        cleanup_errors: list[str] = []
        if isolation_verified:
            try:
                _run_alembic(migration_url, "upgrade", "head")
                expected_head = _get_alembic_head_revision()
                final_rev = await _get_alembic_revision(mig_db)
                if final_rev != expected_head:
                    cleanup_errors.append(
                        f"expected final revision {expected_head!r}, got {final_rev!r}"
                    )
                if await _get_btree_gist_info(mig_db) is None:
                    cleanup_errors.append("btree_gist missing after cleanup upgrade to head")
                c_final, i_final = await _get_hardening_objects(mig_db)
                if c_final != {
                    "excl_academic_years_no_overlap",
                    "excl_academic_terms_no_overlap",
                } or i_final != {"uq_academic_years_one_active_per_tenant"}:
                    cleanup_errors.append(
                        f"unexpected post-cleanup objects constraints={c_final}, indexes={i_final}"
                    )
            except Exception as exc:
                cleanup_errors.append(f"restore head/verify state: {type(exc).__name__}: {exc}")
        await _dispose_safely(mig_db, "mig_db", cleanup_errors)
        _raise_with_cleanup_status(orig_exc, cleanup_errors)


async def test_migration_0006_dba_owned_preinstalled_extension_compatibility() -> None:
    """
    Verifies migration 20261224_0006 succeeds and preserves ownership when `btree_gist`
    is pre-installed and owned by a separate non-superuser DBA role rather than `campusos_migrator`.
    """
    migration_url = _require_migration_url()
    admin_url = _resolve_admin_url(migration_url)
    dba_role = f"{TEMP_DBA_ROLE_PREFIX}{secrets.token_hex(6)}"
    assert _SAFE_IDENT_RE.match(dba_role)
    dba_password = secrets.token_urlsafe(24)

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
    isolation_verified = False
    created_dba_role: str | None = None
    orig_exc: BaseException | None = None

    try:
        try:
            # 0. Verify both connections reach the exact same disposable campusos_test database
            try:
                mig_id, admin_id = await _verify_same_disposable_database(mig_db, admin_db)
            except pytest.fail.Exception:
                raise
            except Exception as exc:
                pytest.fail(
                    f"BLOCKED: PostgreSQL connectivity/identity check failed "
                    f"({type(exc).__name__}: {exc})."
                )
            isolation_verified = True
            logger.info(
                "Verified identical disposable target: mig=%s admin=%s",
                mig_id,
                admin_id,
            )

            # 1. Start cleanly at revision 20261224_0005 with btree_gist absent initially
            _run_alembic(migration_url, "upgrade", "head")
            _run_alembic(migration_url, "downgrade", "20261224_0005")
            async with admin_db.unscoped_session() as s:
                await s.execute(text("DROP EXTENSION IF EXISTS btree_gist;"))
            assert await _get_btree_gist_info(mig_db) is None

            # 2. Provision a unique separate non-superuser test DBA role (never delete pre-existing)
            async with admin_db.unscoped_session() as s:
                existing_role = (
                    await s.execute(
                        text("SELECT 1 FROM pg_roles WHERE rolname = :r"),
                        {"r": dba_role},
                    )
                ).scalar_one_or_none()
                if existing_role is not None:
                    pytest.fail(f"Refusing to overwrite pre-existing role {dba_role!r}.")

                await s.execute(
                    text(
                        f"""
                        DO $$
                        BEGIN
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
                created_dba_role = dba_role

                await s.execute(
                    text(f'GRANT CREATE ON DATABASE "{DISPOSABLE_DB_NAME}" TO "{dba_role}";')
                )
                await s.execute(text(f'GRANT USAGE, CREATE ON SCHEMA public TO "{dba_role}";'))

                role_attrs = (
                    await s.execute(
                        text(
                            "SELECT rolsuper, rolcreaterole, rolcreatedb, rolcanlogin, "
                            "rolreplication, rolbypassrls "
                            "FROM pg_roles WHERE rolname = :r"
                        ),
                        {"r": dba_role},
                    )
                ).one()
                assert role_attrs == (False, False, False, True, False, False)

            # 3. Connect as the separate non-superuser DBA role, verify full server identity,
            # and pre-install btree_gist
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
            dba_id = await _verify_matching_disposable_database(
                mig_id,
                dba_db,
                reference_label="migration",
                candidate_label="dba",
            )
            logger.info("Verified identical DBA target: dba=%s", dba_id)

            async with dba_db.unscoped_session() as s:
                await s.execute(text("CREATE EXTENSION btree_gist;"))

            # Dispose DBA connection immediately after extension creation so no idle session lingers
            await dba_db.dispose()
            dba_db = None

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

            # 5. Run Alembic upgrade to 20261224_0006 using normal campusos_migrator connection
            _run_alembic(migration_url, "upgrade", "20261224_0006")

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
        except BaseException as exc:
            orig_exc = exc
            raise
    finally:
        cleanup_errors: list[str] = []

        # Always close any active DBA connection before revoking privileges or dropping the role
        await _dispose_safely(dba_db, "dba_db", cleanup_errors)

        if isolation_verified:
            try:
                current_rev = await _get_alembic_revision(mig_db)
                if current_rev != "20261224_0005":
                    _run_alembic(migration_url, "downgrade", "20261224_0005")
            except Exception as exc:
                cleanup_errors.append(f"downgrade to 20261224_0005: {type(exc).__name__}: {exc}")

            try:
                async with admin_db.unscoped_session() as s:
                    await s.execute(text("DROP EXTENSION IF EXISTS btree_gist;"))
            except Exception as exc:
                cleanup_errors.append(f"drop extension btree_gist: {type(exc).__name__}: {exc}")

            if created_dba_role is not None:
                try:
                    async with admin_db.unscoped_session() as s:
                        await s.execute(
                            text(
                                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                                "WHERE usename = :r AND pid <> pg_backend_pid()"
                            ),
                            {"r": created_dba_role},
                        )
                        await s.execute(
                            text(f'REVOKE ALL ON SCHEMA public FROM "{created_dba_role}";')
                        )
                        await s.execute(
                            text(
                                f'REVOKE ALL ON DATABASE "{DISPOSABLE_DB_NAME}" '
                                f'FROM "{created_dba_role}";'
                            )
                        )
                        await s.execute(text(f'DROP ROLE "{created_dba_role}";'))

                        remaining = (
                            await s.execute(
                                text("SELECT rolname FROM pg_roles WHERE rolname = :r"),
                                {"r": created_dba_role},
                            )
                        ).scalar_one_or_none()
                        if remaining is not None:
                            cleanup_errors.append(
                                f"temporary role {created_dba_role!r} still exists after DROP ROLE"
                            )
                except Exception as exc:
                    cleanup_errors.append(
                        f"cleanup role {created_dba_role!r}: {type(exc).__name__}: {exc}"
                    )

            try:
                _run_alembic(migration_url, "upgrade", "head")
                expected_head = _get_alembic_head_revision()
                final_rev = await _get_alembic_revision(mig_db)
                if final_rev != expected_head:
                    cleanup_errors.append(
                        f"expected final revision {expected_head!r}, got {final_rev!r}"
                    )
                ext_final = await _get_btree_gist_info(mig_db)
                if ext_final is None:
                    cleanup_errors.append("btree_gist missing after cleanup upgrade to head")
                elif created_dba_role is not None and ext_final[1] == created_dba_role:
                    cleanup_errors.append(
                        f"btree_gist still owned by temporary role {created_dba_role!r}"
                    )
                c_final, i_final = await _get_hardening_objects(mig_db)
                if c_final != {
                    "excl_academic_years_no_overlap",
                    "excl_academic_terms_no_overlap",
                } or i_final != {"uq_academic_years_one_active_per_tenant"}:
                    cleanup_errors.append(
                        f"unexpected post-cleanup objects constraints={c_final}, indexes={i_final}"
                    )
            except Exception as exc:
                cleanup_errors.append(f"restore head/verify state: {type(exc).__name__}: {exc}")

        await _dispose_safely(admin_db, "admin_db", cleanup_errors)
        await _dispose_safely(mig_db, "mig_db", cleanup_errors)
        _raise_with_cleanup_status(orig_exc, cleanup_errors)
