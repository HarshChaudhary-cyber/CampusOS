import pytest

from app.core.errors import CampusOSError
from app.core.security import (
    PRIVILEGED_MFA_ROLES,
    Argon2PasswordService,
    PermissionAction,
    PermissionScope,
    RoleKey,
    require_authenticated_identity,
)


def test_role_and_scope_catalog_completeness() -> None:
    assert len(RoleKey) == 18
    assert len(PermissionScope) == 9
    assert len(PermissionAction) == 5
    assert RoleKey.EXAM_CONTROLLER in PRIVILEGED_MFA_ROLES
    assert RoleKey.STUDENT not in PRIVILEGED_MFA_ROLES


def test_argon2_password_hashing_and_verification() -> None:
    hasher = Argon2PasswordService()
    pw_hash = hasher.hash_password("CampusOS-Secure-Pass-2026!")
    assert pw_hash.startswith("$argon2id$")
    assert hasher.verify_password("CampusOS-Secure-Pass-2026!", pw_hash) is True
    assert hasher.verify_password("WrongPassword1234!", pw_hash) is False


def test_argon2_rejects_short_password() -> None:
    hasher = Argon2PasswordService()
    with pytest.raises(ValueError, match="at least 12 characters"):
        hasher.hash_password("short")


def test_require_authenticated_identity_fails_closed() -> None:
    with pytest.raises(CampusOSError) as exc_info:
        require_authenticated_identity(None)
    assert exc_info.value.status_code == 401
    assert exc_info.value.code == "AUTHENTICATION_REQUIRED"
