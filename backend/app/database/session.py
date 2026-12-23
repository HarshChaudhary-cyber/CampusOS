from collections.abc import AsyncIterator
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import Settings, get_settings


@dataclass(frozen=True, slots=True)
class DatabaseReadiness:
    status: str  # "ready" | "not_configured" | "unavailable"
    detail: str


class DatabaseManager:
    """Manages SQLAlchemy async engine lifecycle and safe transaction boundaries."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._engine: AsyncEngine | None = None
        self._session_factory: async_sessionmaker[AsyncSession] | None = None

        db_url = settings.effective_database_url()
        if db_url:
            connect_args = {}
            if db_url.startswith("postgresql+asyncpg"):
                connect_args["statement_cache_size"] = settings.DB_STATEMENT_CACHE_SIZE

            self._engine = create_async_engine(
                db_url,
                pool_pre_ping=True,
                pool_size=settings.DB_POOL_SIZE,
                max_overflow=settings.DB_MAX_OVERFLOW,
                connect_args=connect_args,
            )
            self._session_factory = async_sessionmaker(
                bind=self._engine,
                class_=AsyncSession,
                expire_on_commit=False,
                autoflush=False,
            )

    @property
    def is_configured(self) -> bool:
        return self._engine is not None

    async def dispose(self) -> None:
        if self._engine is not None:
            await self._engine.dispose()

    async def session(self) -> AsyncIterator[AsyncSession]:
        if self._session_factory is None:
            raise RuntimeError("Database is not configured (DATABASE_URL is unset).")
        async with self._session_factory() as db_session:
            try:
                yield db_session
                await db_session.commit()
            except Exception:
                await db_session.rollback()
                raise

    async def check_readiness(self) -> DatabaseReadiness:
        """Probe PostgreSQL connectivity safely without leaking credentials or URLs."""
        if self._engine is None:
            return DatabaseReadiness(
                status="not_configured",
                detail="DATABASE_URL is not configured in environment.",
            )
        try:
            async with self._engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            return DatabaseReadiness(
                status="ready",
                detail="PostgreSQL connection verified.",
            )
        except Exception:
            return DatabaseReadiness(
                status="unavailable",
                detail="PostgreSQL connection check failed.",
            )


def create_database_manager(settings: Settings | None = None) -> DatabaseManager:
    return DatabaseManager(settings or get_settings())
