from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

DEFAULT_DEV_SESSION_SECRET = "dev-placeholder-change-before-real-auth"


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

    # Authentication & session settings
    ALLOW_SELF_REGISTRATION: bool = True
    REQUIRE_EMAIL_VERIFICATION: bool = False
    SESSION_SECRET: SecretStr = SecretStr(DEFAULT_DEV_SESSION_SECRET)
    SESSION_COOKIE_NAME: str = "campusos_session"
    CSRF_COOKIE_NAME: str = "campusos_csrf"
    SESSION_COOKIE_SECURE: bool = False
    SESSION_COOKIE_SAMESITE: Literal["lax", "strict", "none"] = "lax"
    SESSION_TTL_SECONDS: int = 86_400
    SESSION_IDLE_TIMEOUT_SECONDS: int = 3_600
    AUTH_RATE_LIMIT_MAX_ATTEMPTS: int = 10
    AUTH_RATE_LIMIT_WINDOW_SECONDS: int = 60
    AUTH_LOCKOUT_THRESHOLD: int = 5
    AUTH_LOCKOUT_SECONDS: int = 900

    # Future OIDC configuration (never mocked or hardcoded)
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
        "OIDC_ISSUER_URL",
        "OIDC_CLIENT_ID",
        mode="before",
    )
    @classmethod
    def empty_str_to_none(cls, value: str | None) -> str | None:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def validate_security_and_role_separation(self) -> "Settings":
        """Enforce DB role separation and safe production session/cookie defaults."""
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

        if self.SESSION_IDLE_TIMEOUT_SECONDS > self.SESSION_TTL_SECONDS:
            raise ValueError("SESSION_IDLE_TIMEOUT_SECONDS cannot exceed SESSION_TTL_SECONDS.")

        if self.SESSION_COOKIE_SAMESITE == "none" and not self.SESSION_COOKIE_SECURE:
            raise ValueError("SESSION_COOKIE_SECURE must be true when SameSite is 'none'.")

        if self.APP_ENV in ("staging", "production"):
            secret_val = self.SESSION_SECRET.get_secret_value()
            if secret_val == DEFAULT_DEV_SESSION_SECRET or len(secret_val) < 32:
                raise ValueError(
                    "SESSION_SECRET must be replaced with a >=32 character secret "
                    "in staging/production."
                )
            if not self.SESSION_COOKIE_SECURE:
                raise ValueError("SESSION_COOKIE_SECURE must be true in staging/production.")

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
