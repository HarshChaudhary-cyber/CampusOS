"""
Restricted operational maintenance CLI for CampusOS.

Requires `MIGRATION_DATABASE_URL` (or `TEST_MIGRATION_DATABASE_URL` when `APP_ENV=test`)
running as `campusos_migrator` — never accepts the application runtime `campusos_app` role
and never exposes cleanup over HTTP endpoints.

Usage (manual operator invocation or external scheduler):
  python -m app.cli.maintenance purge-research-consumption --retention-days 30 --batch-size 1000
"""

import argparse
import asyncio
import json
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.engine import make_url

from app.core.config import Settings, get_settings
from app.database.session import DatabaseManager

DEFAULT_RETENTION_DAYS = 30
MIN_RETENTION_DAYS = 1
DEFAULT_BATCH_SIZE = 1000
MAX_BATCH_SIZE = 50000
DEFAULT_MAX_BATCHES = 50


@dataclass(frozen=True, slots=True)
class PurgeSummary:
    retention_days: int
    batch_size: int
    max_batches: int
    batches_executed: int
    total_deleted: int
    exhausted: bool


def validate_purge_args(*, retention_days: int, batch_size: int, max_batches: int) -> None:
    """Validate bounded CLI retention arguments before connecting to PostgreSQL."""
    if retention_days < MIN_RETENTION_DAYS:
        raise ValueError(f"retention_days must be >= {MIN_RETENTION_DAYS} (got {retention_days}).")
    if batch_size < 1 or batch_size > MAX_BATCH_SIZE:
        raise ValueError(f"batch_size must be between 1 and {MAX_BATCH_SIZE} (got {batch_size}).")
    if max_batches < 1:
        raise ValueError(f"max_batches must be >= 1 (got {max_batches}).")


def _migrator_db(settings: Settings) -> DatabaseManager:
    mig_url = settings.require_migration_url()
    mig_user = make_url(mig_url).username
    if mig_user == "campusos_app":
        raise ValueError("Maintenance CLI cannot run with application runtime role campusos_app.")
    mig_settings = Settings(
        APP_ENV="test" if settings.APP_ENV == "test" else "development",
        DATABASE_URL=mig_url,
        TEST_DATABASE_URL=mig_url,
        TEST_MIGRATION_DATABASE_URL=None,
        MIGRATION_DATABASE_URL=None,
    )
    return DatabaseManager(mig_settings)


async def purge_research_consumption(
    *,
    retention_days: int = DEFAULT_RETENTION_DAYS,
    batch_size: int = DEFAULT_BATCH_SIZE,
    max_batches: int = DEFAULT_MAX_BATCHES,
    settings: Settings | None = None,
) -> PurgeSummary:
    """
    Execute bounded, per-transaction batches of
    `campusos_internal.purge_expired_research_consumed_events` using `campusos_migrator`.
    """
    validate_purge_args(
        retention_days=retention_days,
        batch_size=batch_size,
        max_batches=max_batches,
    )
    cfg = settings or get_settings()
    mig_db = _migrator_db(cfg)
    batches_executed = 0
    total_deleted = 0
    exhausted = False
    try:
        for _ in range(max_batches):
            async with mig_db.unscoped_session() as session:
                deleted = int(
                    (
                        await session.execute(
                            text(
                                "SELECT campusos_internal.purge_expired_research_consumed_events("
                                "pg_catalog.make_interval(days => :days), :batch_size)"
                            ),
                            {"days": retention_days, "batch_size": batch_size},
                        )
                    ).scalar_one()
                )
            batches_executed += 1
            total_deleted += deleted
            if deleted < batch_size:
                exhausted = True
                break
    finally:
        await mig_db.dispose()

    return PurgeSummary(
        retention_days=retention_days,
        batch_size=batch_size,
        max_batches=max_batches,
        batches_executed=batches_executed,
        total_deleted=total_deleted,
        exhausted=exhausted,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="CampusOS restricted database maintenance CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_purge = sub.add_parser(
        "purge-research-consumption",
        help=(
            "Purge expired rows from campusos_internal.research_consumed_events in bounded batches"
        ),
    )
    p_purge.add_argument("--retention-days", type=int, default=DEFAULT_RETENTION_DAYS)
    p_purge.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    p_purge.add_argument("--max-batches", type=int, default=DEFAULT_MAX_BATCHES)

    args = parser.parse_args()
    if args.cmd == "purge-research-consumption":
        summary = asyncio.run(
            purge_research_consumption(
                retention_days=args.retention_days,
                batch_size=args.batch_size,
                max_batches=args.max_batches,
            )
        )
        print(
            json.dumps(
                {
                    "retention_days": summary.retention_days,
                    "batch_size": summary.batch_size,
                    "max_batches": summary.max_batches,
                    "batches_executed": summary.batches_executed,
                    "total_deleted": summary.total_deleted,
                    "exhausted": summary.exhausted,
                }
            )
        )


if __name__ == "__main__":
    main()
