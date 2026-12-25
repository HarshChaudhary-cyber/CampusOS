from contextlib import asynccontextmanager
from dataclasses import dataclass

import pytest
from scripts.seed_admissions_e2e import seed_e2e_data

from app.database.disposable_guard import (
    DisposableDatabaseSafetyError,
    PgTargetIdentity,
    assert_disposable_db_url,
    assert_matching_disposable_identities,
    fetch_pg_identity,
    validate_pg_identity,
)


def _valid_identity(**overrides: object) -> PgTargetIdentity:
    base: dict[str, object] = {
        "current_database": "campusos_test",
        "db_oid": 16385,
        "server_addr": "127.0.0.1",
        "server_port": 5432,
        "postmaster_start_time": "2026-12-25 10:00:00+00",
    }
    base.update(overrides)
    return PgTargetIdentity(**base)  # type: ignore[arg-type]


def test_disposable_url_guard_and_secret_redaction() -> None:
    valid = "postgresql+asyncpg://campusos_app:SuperSecretPw99@127.0.0.1:5432/campusos_test"
    assert assert_disposable_db_url(valid, "TEST_DATABASE_URL") == valid

    for bad_dsn in (
        "",
        "   ",
        "postgresql+asyncpg://campusos_app:SuperSecretPw99@127.0.0.1:5432/campusos",
        "postgresql+asyncpg://campusos_app:SuperSecretPw99@127.0.0.1:5432/campusos_prod",
        "postgresql+asyncpg://campusos_app:SuperSecretPw99@127.0.0.1:5432/",
    ):
        with pytest.raises(DisposableDatabaseSafetyError) as exc_info:
            assert_disposable_db_url(bad_dsn, "TEST_DATABASE_URL")
        assert "SuperSecretPw99" not in str(exc_info.value)


def test_validate_pg_identity_accepts_valid_and_rejects_invalid_fields() -> None:
    valid = _valid_identity()
    assert validate_pg_identity(valid, "runtime") == valid

    invalid_cases: list[tuple[str, PgTargetIdentity]] = [
        ("missing db name", _valid_identity(current_database=None)),
        ("blank db name", _valid_identity(current_database="   ")),
        ("non-test db name", _valid_identity(current_database="campusos")),
        ("missing oid", _valid_identity(db_oid=None)),
        ("zero oid", _valid_identity(db_oid=0)),
        ("negative oid", _valid_identity(db_oid=-42)),
        ("boolean oid", _valid_identity(db_oid=True)),
        ("null server_addr", _valid_identity(server_addr=None)),
        ("empty server_addr", _valid_identity(server_addr="")),
        ("blank server_addr", _valid_identity(server_addr="   ")),
        ("null port", _valid_identity(server_port=None)),
        ("zero port", _valid_identity(server_port=0)),
        ("port above 65535", _valid_identity(server_port=65536)),
        ("boolean port", _valid_identity(server_port=True)),
        ("missing start time", _valid_identity(postmaster_start_time=None)),
        ("blank start time", _valid_identity(postmaster_start_time="   ")),
    ]
    for label, identity in invalid_cases:
        with pytest.raises(DisposableDatabaseSafetyError, match="SAFETY BLOCK"):
            validate_pg_identity(identity, label)


def test_assert_matching_disposable_identities_rejects_any_mismatch() -> None:
    ref = _valid_identity()
    same = _valid_identity()
    assert_matching_disposable_identities(ref, same)

    mismatch_cases: list[tuple[str, PgTargetIdentity]] = [
        ("db_oid", _valid_identity(db_oid=99999)),
        ("server_addr", _valid_identity(server_addr="10.0.0.15")),
        ("server_port", _valid_identity(server_port=5433)),
        ("postmaster_start_time", _valid_identity(postmaster_start_time="2026-12-25 11:00:00+00")),
    ]
    for field_name, candidate in mismatch_cases:
        with pytest.raises(DisposableDatabaseSafetyError, match=field_name):
            assert_matching_disposable_identities(ref, candidate)

    # Non-campusos_test database fails before mismatch comparison
    with pytest.raises(DisposableDatabaseSafetyError, match="campusos_test"):
        assert_matching_disposable_identities(ref, _valid_identity(current_database="campusos"))


@pytest.mark.asyncio
async def test_fetch_pg_identity_redacts_driver_errors() -> None:
    class BrokenDb:
        @asynccontextmanager
        async def unscoped_session(self):
            raise ConnectionError(
                "could not connect to postgresql://user:TopSecretPass123@host/campusos_test"
            )
            yield  # pragma: no cover

    with pytest.raises(DisposableDatabaseSafetyError) as exc_info:
        await fetch_pg_identity(BrokenDb(), label="TEST_DATABASE_URL")

    msg = str(exc_info.value)
    assert "TopSecretPass123" not in msg
    assert "ConnectionError" in msg


@dataclass
class _ScalarResult:
    row: tuple[object, ...]

    def one(self) -> tuple[object, ...]:
        return self.row


class _RecordingDbManager:
    def __init__(self, identity: PgTargetIdentity, recorded_sql: list[str], role: str) -> None:
        self.identity = identity
        self.recorded_sql = recorded_sql
        self.role = role
        self.disposed = False

    @asynccontextmanager
    async def unscoped_session(self):
        manager = self

        class _Session:
            async def execute(self, statement, params=None):  # noqa: ANN001, ARG002
                sql = str(statement)
                manager.recorded_sql.append(f"{manager.role}:{sql}")
                if "pg_postmaster_start_time" in sql:
                    return _ScalarResult(
                        (
                            manager.identity.current_database,
                            manager.identity.db_oid,
                            manager.identity.server_addr,
                            manager.identity.server_port,
                            manager.identity.postmaster_start_time,
                        )
                    )
                raise AssertionError(f"Unexpected destructive or non-identity SQL executed: {sql}")

        yield _Session()

    @asynccontextmanager
    async def tenant_session(self, tenant_ctx):  # noqa: ANN001, ARG002
        raise AssertionError("tenant_session must never be entered before identity verification")
        yield  # pragma: no cover

    async def dispose(self) -> None:
        self.disposed = True


@pytest.mark.asyncio
async def test_seeder_aborts_before_truncate_or_inserts_on_identity_mismatch() -> None:
    recorded_sql: list[str] = []
    created_managers: list[_RecordingDbManager] = []

    mig_identity = _valid_identity(db_oid=16385, server_port=5432)
    app_identity = _valid_identity(db_oid=16386, server_port=5432)

    def _factory(settings):  # noqa: ANN001
        role = "migrator" if settings.TEST_MIGRATION_DATABASE_URL is None else "runtime"
        identity = mig_identity if role == "migrator" else app_identity
        mgr = _RecordingDbManager(identity=identity, recorded_sql=recorded_sql, role=role)
        created_managers.append(mgr)
        return mgr

    with pytest.raises(DisposableDatabaseSafetyError, match="db_oid"):
        await seed_e2e_data(
            runtime_url="postgresql+asyncpg://campusos_app:app_pw@127.0.0.1:5432/campusos_test",
            migration_url="postgresql+asyncpg://campusos_migrator:mig_pw@127.0.0.1:5432/campusos_test",
            manager_factory=_factory,
        )

    assert len(recorded_sql) == 2
    assert recorded_sql[0].startswith("migrator:SELECT ")
    assert recorded_sql[1].startswith("runtime:SELECT ")
    assert not any("TRUNCATE" in s.upper() or "INSERT" in s.upper() for s in recorded_sql)
    assert len(created_managers) == 2
    assert all(m.disposed for m in created_managers)
