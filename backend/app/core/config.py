from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    APP_ENV: Literal["development", "test", "staging", "production"] = "development"
    APP_NAME: str = "CampusOS API"
    APP_VERSION: str = "0.1.0"
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    CORS_ORIGINS: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )

    # Runtime database URL (least-privilege non-superuser role, e.g. campusos_app)
    DATABASE_URL: str | None = None
    # Separate privileged URL used exclusively by Alembic migrations (campusos_migrator)
    MIGRATION_DATABASE_URL: str | None = None
    # Dedicated runtime test database URL
    TEST_DATABASE_URL: str | None = None
    # Dedicated migration test database URL
    TEST_MIGRATION_DATABASE_URL: str | None = None

    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    DB_STATEMENT_CACHE_SIZE: int = 0

    SESSION_SECRET: SecretStr = SecretStr("dev-placeholder-change-before-real-auth")
    SESSION_COOKIE_NAME: str = "campusos_session"
    SESSION_COOKIE_SECURE: bool = False
    OIDC_ISSUER_URL: str | None = None
    OIDC_CLIENT_ID: str | None = None

    @field_validator("CORS_ORIGINS")
    @classmethod
    def validate_cors_origins(cls, origins: list[str]) -> list[str]:
        """Reject wildcard origins to keep credentialed cross-origin access strictly bounded."""
        cleaned = [o.strip() for o in origins if o.strip()]
        if "*" in cleaned:
            raise ValueError("Wildcard '*' is not allowed in CORS_ORIGINS.")
        return cleaned

    @field_validator(
        "DATABASE_URL",
        "MIGRATION_DATABASE_URL",
        "TEST_DATABASE_URL",
        "TEST_MIGRATION_DATABASE_URL",
        mode="before",
    )
    @classmethod
    def empty_str_to_none(cls, value: str | None) -> str | None:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def validate_role_separation(self) -> "Settings":
        """Prevent runtime API processes from reusing privileged migration credentials."""
        pairs = [
            (
                self.DATABASE_URL,
                self.MIGRATION_DATABASE_URL,
                "DATABASE_URL / MIGRATION_DATABASE_URL",
            ),
            (
                self.TEST_DATABASE_URL,
                self.TEST_MIGRATION_DATABASE_URL,
                "TEST_DATABASE_URL / TEST_MIGRATION_DATABASE_URL",
            ),
        ]
        for runtime_dsn, migration_dsn, label in pairs:
            if runtime_dsn and migration_dsn:
                runtime_user = make_url(runtime_dsn).username
                migration_user = make_url(migration_dsn).username
                if runtime_user and migration_user and runtime_user == migration_user:
                    raise ValueError(
                        f"{label} must use distinct database roles "
                        "(runtime cannot use migration user)."
                    )
        return self

    def effective_database_url(self) -> str | None:
        """Select test database URL when running in test mode if explicitly configured."""
        if self.APP_ENV == "test" and self.TEST_DATABASE_URL:
            return self.TEST_DATABASE_URL
        return self.DATABASE_URL

    def require_database_url(self) -> str:
        """Fail safely if runtime database URL is required but missing."""
        url = self.effective_database_url()
        if not url:
            raise ValueError("Runtime database URL (DATABASE_URL / TEST_DATABASE_URL) is required.")
        return url

    def require_migration_url(self) -> str:
        """Select and require separate migration credentials for Alembic."""
        if self.APP_ENV == "test" and self.TEST_MIGRATION_DATABASE_URL:
            return self.TEST_MIGRATION_DATABASE_URL
        if self.MIGRATION_DATABASE_URL:
            return self.MIGRATION_DATABASE_URL
        raise ValueError(
            "MIGRATION_DATABASE_URL (or TEST_MIGRATION_DATABASE_URL in test env) must be set."
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
