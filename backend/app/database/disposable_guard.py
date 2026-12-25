"""
Reusable fail-closed PostgreSQL server/database identity validation for disposable test tooling.

Prevents destructive operations (TRUNCATE, schema drops, E2E seeding) unless BOTH configured
connections resolve to the exact same local/isolated `campusos_test` PostgreSQL instance.
"""

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import text

DISPOSABLE_DB_NAME = "campusos_test"


class DisposableDatabaseSafetyError(RuntimeError):
    """Raised when a disposable-database safety check fails (never includes secrets or DSNs)."""


@dataclass(frozen=True, slots=True)
class PgTargetIdentity:
    """Server and database identity attributes queried directly from PostgreSQL."""

    current_database: str | None
    db_oid: int | None
    server_addr: str | None
    server_port: int | None
    postmaster_start_time: str | None


def assert_disposable_db_url(url: str | None, source_name: str) -> str:
    """
    Validate that a configured database URL is non-empty and targets `campusos_test`.

    Never echoes credentials or the full DSN in error messages.
    """
    cleaned = (url or "").strip()
    if not cleaned:
        raise DisposableDatabaseSafetyError(
            f"SAFETY BLOCK: {source_name} must be configured and target {DISPOSABLE_DB_NAME!r}."
        )
    parsed = urlparse(cleaned)
    db_name = parsed.path.lstrip("/")
    if db_name != DISPOSABLE_DB_NAME:
        raise DisposableDatabaseSafetyError(
            f"SAFETY BLOCK: {source_name} must target disposable database "
            f"{DISPOSABLE_DB_NAME!r}, got {db_name!r}."
        )
    return cleaned


async def fetch_pg_identity(db: Any, *, label: str = "database") -> PgTargetIdentity:
    """
    Query PostgreSQL directly for server and database identity without masking NULL values.

    Requires explicit `inet_server_addr` / `inet_server_port` / `pg_postmaster_start_time` /
    database OID metadata and wraps driver failures without exposing credentials or DSNs.
    """
    try:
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
    except DisposableDatabaseSafetyError:
        raise
    except Exception as exc:
        raise DisposableDatabaseSafetyError(
            f"SAFETY BLOCK: Unable to verify PostgreSQL identity for {label} connection "
            f"({type(exc).__name__})."
        ) from exc

    return PgTargetIdentity(
        current_database=row[0] if row[0] is None else str(row[0]),
        db_oid=row[1] if row[1] is None or isinstance(row[1], bool) else int(row[1]),
        server_addr=row[2] if row[2] is None else str(row[2]),
        server_port=row[3] if row[3] is None or isinstance(row[3], bool) else int(row[3]),
        postmaster_start_time=row[4] if row[4] is None else str(row[4]),
    )


def validate_pg_identity(identity: PgTargetIdentity, label: str) -> PgTargetIdentity:
    """
    Fail closed unless all 5 server/database identity fields are present and valid and
    `current_database` strictly equals `campusos_test`. Never compares credentials.
    """
    if not isinstance(identity.current_database, str) or not identity.current_database.strip():
        raise DisposableDatabaseSafetyError(
            f"SAFETY BLOCK: {label} PostgreSQL connection returned missing current_database()."
        )
    if identity.current_database != DISPOSABLE_DB_NAME:
        raise DisposableDatabaseSafetyError(
            f"SAFETY BLOCK: {label} PostgreSQL connection reported "
            f"current_database()={identity.current_database!r}; expected {DISPOSABLE_DB_NAME!r}."
        )
    if (
        isinstance(identity.db_oid, bool)
        or not isinstance(identity.db_oid, int)
        or identity.db_oid <= 0
    ):
        raise DisposableDatabaseSafetyError(
            f"SAFETY BLOCK: {label} PostgreSQL connection returned invalid db_oid="
            f"{identity.db_oid!r}."
        )
    if not isinstance(identity.server_addr, str) or not identity.server_addr.strip():
        raise DisposableDatabaseSafetyError(
            f"SAFETY BLOCK: {label} PostgreSQL connection returned missing server_addr="
            f"{identity.server_addr!r}."
        )
    if (
        isinstance(identity.server_port, bool)
        or not isinstance(identity.server_port, int)
        or not (1 <= identity.server_port <= 65535)
    ):
        raise DisposableDatabaseSafetyError(
            f"SAFETY BLOCK: {label} PostgreSQL connection returned invalid server_port="
            f"{identity.server_port!r}."
        )
    if (
        not isinstance(identity.postmaster_start_time, str)
        or not identity.postmaster_start_time.strip()
    ):
        raise DisposableDatabaseSafetyError(
            f"SAFETY BLOCK: {label} PostgreSQL connection returned missing "
            f"postmaster_start_time={identity.postmaster_start_time!r}."
        )
    return identity


def assert_matching_disposable_identities(
    reference_identity: PgTargetIdentity,
    candidate_identity: PgTargetIdentity,
    *,
    reference_label: str = "migration",
    candidate_label: str = "runtime",
) -> None:
    """
    Require exact match across all 5 PostgreSQL server/database identity fields
    (`current_database`, `db_oid`, `server_addr`, `server_port`, `postmaster_start_time`).
    """
    ref = validate_pg_identity(reference_identity, reference_label)
    cand = validate_pg_identity(candidate_identity, candidate_label)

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
        raise DisposableDatabaseSafetyError(
            f"SAFETY BLOCK: {reference_label} and {candidate_label} connections do not point to "
            f"the same PostgreSQL server/database instance (mismatched {', '.join(mismatches)}): "
            f"{reference_label}={ref}, {candidate_label}={cand}."
        )


async def verify_disposable_connection_pair(
    migration_db: Any,
    runtime_db: Any,
    *,
    migration_label: str = "TEST_MIGRATION_DATABASE_URL",
    runtime_label: str = "TEST_DATABASE_URL",
) -> tuple[PgTargetIdentity, PgTargetIdentity]:
    """
    Verify BOTH PostgreSQL connections target the exact same disposable `campusos_test` instance.
    """
    mig_identity = await fetch_pg_identity(migration_db, label=migration_label)
    runtime_identity = await fetch_pg_identity(runtime_db, label=runtime_label)
    assert_matching_disposable_identities(
        mig_identity,
        runtime_identity,
        reference_label=migration_label,
        candidate_label=runtime_label,
    )
    return mig_identity, runtime_identity
