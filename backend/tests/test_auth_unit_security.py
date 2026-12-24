import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.modules.auth.service import hash_secret_token, normalize_email, summarize_ip_prefix


def test_production_rejects_default_or_short_session_secret_and_insecure_cookie() -> None:
    with pytest.raises(ValidationError, match="SESSION_SECRET"):
        Settings(
            APP_ENV="production",
            SESSION_COOKIE_SECURE=True,
        )

    with pytest.raises(ValidationError, match="SESSION_COOKIE_SECURE"):
        Settings(
            APP_ENV="production",
            SESSION_SECRET="x" * 40,
            SESSION_COOKIE_SECURE=False,
        )

    prod = Settings(
        APP_ENV="production",
        SESSION_SECRET="x" * 40,
        SESSION_COOKIE_SECURE=True,
    )
    assert prod.SESSION_COOKIE_SECURE is True


def test_samesite_none_requires_secure_cookie() -> None:
    with pytest.raises(ValidationError, match="SESSION_COOKIE_SECURE must be true"):
        Settings(SESSION_COOKIE_SAMESITE="none", SESSION_COOKIE_SECURE=False)


def test_email_normalization_and_ip_truncation() -> None:
    assert normalize_email("  Alice.Admin@University.EDU ") == "alice.admin@university.edu"
    assert summarize_ip_prefix("203.0.113.42") == "203.0.113.0/24"
    assert summarize_ip_prefix("2001:db8:85a3::8a2e:370:7334") == "2001:db8:85a3::/48"
    assert hash_secret_token("raw-token", "secret") != "raw-token"
    assert len(hash_secret_token("raw-token", "secret")) == 64
