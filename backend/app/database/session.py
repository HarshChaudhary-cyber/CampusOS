from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import Settings, get_settings
from app.core.tenancy import TenantContext


@dataclass(frozen=True, slots=True)
class DatabaseReadiness:
    status: str  # "ready" | "not_configured" | "unavailable"
    detail: str


class DatabaseManager:
    """Manages SQLAlchemy async engine lifecycle and safe transaction-local tenant context."""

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

    @asynccontextmanager
    async def unscoped_session(self) -> AsyncIterator[AsyncSession]:
        """
        Open a transaction without setting `app.current_tenant_id`.
        Used for non-tenant lookups or fail-closed RLS tests (0 rows on tenant tables).
        """
        if self._session_factory is None:
            raise RuntimeError("Database is not configured (DATABASE_URL is unset).")
        async with self._session_factory() as db_session, db_session.begin():
            yield db_session

    @asynccontextmanager
    async def user_discovery_session(self, user_id: UUID) -> AsyncIterator[AsyncSession]:
        """
        Open a transaction with `app.current_user_id` set transaction-locally so an
        authenticated global user can list ONLY their own institutional memberships.
        Does NOT set `app.current_tenant_id` and grants zero tenant write authority.
        """
        if self._session_factory is None:
            raise RuntimeError("Database is not configured (DATABASE_URL is unset).")
        async with self._session_factory() as db_session, db_session.begin():
            await db_session.execute(
                text("SELECT set_config('app.current_user_id', :user_id, true)"),
                {"user_id": str(user_id)},
            )
            yield db_session

    @asynccontextmanager
    async def invitation_lookup_session(self, token_hash: str) -> AsyncIterator[AsyncSession]:
        """
        Open a transaction with `app.invitation_token_hash` set transaction-locally so
        a specific single-use invitation token can be validated without weakening RLS.
        """
        if self._session_factory is None:
            raise RuntimeError("Database is not configured (DATABASE_URL is unset).")
        async with self._session_factory() as db_session, db_session.begin():
            await db_session.execute(
                text("SELECT set_config('app.invitation_token_hash', :token_hash, true)"),
                {"token_hash": token_hash},
            )
            yield db_session

    @asynccontextmanager
    async def platform_audit_session(self) -> AsyncIterator[AsyncSession]:
        """
        Open a transaction with `app.platform_audit_access='true'` set transaction-locally
        for explicitly authorized platform_super_admin platform audit queries.
        Does NOT bypass tenant RLS (`app.current_tenant_id` remains unset).
        """
        if self._session_factory is None:
            raise RuntimeError("Database is not configured (DATABASE_URL is unset).")
        async with self._session_factory() as db_session, db_session.begin():
            await db_session.execute(
                text("SELECT set_config('app.platform_audit_access', 'true', true)")
            )
            yield db_session

    @asynccontextmanager
    async def tenant_session(self, tenant_ctx: TenantContext) -> AsyncIterator[AsyncSession]:
        """
        Open an explicit database transaction and apply `app.current_tenant_id` transaction-locally
        via parameterized `set_config(..., is_local=true)`.

        Guarantees:
        - `SET LOCAL` / `set_config(..., true)` only takes effect inside an explicit transaction.
        - On commit or rollback, PostgreSQL automatically clears the setting so pooled
          connections never leak tenant context.
        """
        if self._session_factory is None:
            raise RuntimeError("Database is not configured (DATABASE_URL is unset).")
        async with self._session_factory() as db_session, db_session.begin():
            await db_session.execute(
                text("SELECT set_config('app.current_tenant_id', :tenant_id, true)"),
                {"tenant_id": str(tenant_ctx.tenant_id)},
            )
            yield db_session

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
