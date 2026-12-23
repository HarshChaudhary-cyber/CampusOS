import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_settings_rejects_wildcard_cors() -> None:
    with pytest.raises(ValidationError, match="Wildcard '\\*' is not allowed"):
        Settings(CORS_ORIGINS=["*"])


def test_settings_prefers_test_database_url_in_test_env() -> None:
    settings = Settings(
        APP_ENV="test",
        DATABASE_URL="postgresql+asyncpg://app:pass@localhost/devdb",
        TEST_DATABASE_URL="postgresql+asyncpg://app:pass@localhost/testdb",
    )
    assert settings.effective_database_url() == "postgresql+asyncpg://app:pass@localhost/testdb"


def test_settings_masks_session_secret() -> None:
    settings = Settings(SESSION_SECRET="super-sensitive-secret-value-123456")
    assert "super-sensitive-secret-value" not in repr(settings)
