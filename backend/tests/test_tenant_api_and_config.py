import uuid
from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.core.config import Settings
from app.main import create_app


def test_settings_rejects_shared_runtime_and_migration_role() -> None:
    with pytest.raises(ValidationError, match="distinct database roles"):
        Settings(
            DATABASE_URL="postgresql+asyncpg://campusos_migrator:pw@localhost:5432/campusos",
            MIGRATION_DATABASE_URL="postgresql+asyncpg://campusos_migrator:pw@localhost:5432/campusos",
        )


def test_settings_require_helpers_fail_safely_when_unset() -> None:
    settings = Settings(
        APP_ENV="development",
        DATABASE_URL=None,
        MIGRATION_DATABASE_URL=None,
        TEST_DATABASE_URL=None,
        TEST_MIGRATION_DATABASE_URL=None,
    )
    with pytest.raises(ValueError, match="Runtime database URL"):
        settings.require_database_url()
    with pytest.raises(ValueError, match="MIGRATION_DATABASE_URL"):
        settings.require_migration_url()


async def test_no_public_tenant_enumeration_endpoint(api_client: AsyncClient) -> None:
    res = await api_client.get("/api/v1/tenants")
    assert res.status_code == 404


async def test_tenant_settings_endpoints_fail_closed_even_with_x_tenant_id(
    api_client: AsyncClient,
) -> None:
    tid = str(uuid.uuid4())
    get_res = await api_client.get(
        "/api/v1/tenants/current/settings",
        headers={"X-Tenant-ID": tid},
    )
    assert get_res.status_code == 401
    assert get_res.json()["code"] == "AUTHENTICATION_REQUIRED"

    put_res = await api_client.put(
        "/api/v1/tenants/current/settings/theme.default",
        headers={"X-Tenant-ID": tid},
        json={"setting_value": "dark"},
    )
    assert put_res.status_code == 401


async def test_verified_identity_still_rejects_mismatched_x_tenant_id() -> None:
    from app.api.v1.tenants import get_current_identity
    from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity

    session_tid = uuid.uuid4()
    other_tid = uuid.uuid4()

    app = create_app(Settings(APP_ENV="test", DATABASE_URL=None, TEST_DATABASE_URL=None))
    app.dependency_overrides[get_current_identity] = lambda: UserIdentity(
        user_id=uuid.uuid4(),
        tenant_id=session_tid,
        email="admin@sample.edu",
        roles=(RoleBinding(role=RoleKey.UNIVERSITY_ADMIN, scope_type=PermissionScope.INSTITUTION),),
    )

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        res = await client.get(
            "/api/v1/tenants/current/settings",
            headers={"X-Tenant-ID": str(other_tid)},
        )
        assert res.status_code == 403
        assert res.json()["code"] == "TENANT_MISMATCH"

async def test_put_tenant_setting_does_not_accept_get_current_identity_override() -> None:
    """
    Ensure PUT /tenants/current/settings/{setting_key} no longer relies on
    `get_current_identity` and requires CSRF-protected session validation.
    """
    from app.api.v1.tenants import get_current_identity
    from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity

    session_tid = uuid.uuid4()
    app = create_app(Settings(APP_ENV="test", DATABASE_URL=None, TEST_DATABASE_URL=None))
    app.dependency_overrides[get_current_identity] = lambda: UserIdentity(
        user_id=uuid.uuid4(),
        tenant_id=session_tid,
        email="admin@sample.edu",
        roles=(RoleBinding(role=RoleKey.UNIVERSITY_ADMIN, scope_type=PermissionScope.INSTITUTION),),
    )

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        get_res = await client.get("/api/v1/tenants/current/settings")
        # Reaches DB check (503) because get_current_identity is still honored on GET
        assert get_res.status_code == 503

        put_res = await client.put(
            "/api/v1/tenants/current/settings/theme.default",
            json={"setting_value": "dark"},
        )
        assert put_res.status_code == 401
        assert put_res.json()["code"] == "AUTHENTICATION_REQUIRED"


async def test_put_tenant_setting_enforces_tenant_mismatch_even_when_csrf_session_present() -> None:
    from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity
    from app.modules.auth.dependencies import (
        AuthenticatedSessionContext,
        require_csrf_protected_session,
    )
    from app.modules.auth.models import User, UserSession

    session_tid = uuid.uuid4()
    other_tid = uuid.uuid4()
    uid = uuid.uuid4()
    app = create_app(Settings(APP_ENV="test", DATABASE_URL=None, TEST_DATABASE_URL=None))
    dummy_user = User(id=uid, email="admin@sample.edu", full_name="Admin", status="active")
    dummy_session = UserSession(
        id=uuid.uuid4(),
        user_id=uid,
        token_hash="h",
        csrf_token_hash="c",
        expires_at=datetime.now(UTC),
    )
    app.dependency_overrides[require_csrf_protected_session] = lambda: AuthenticatedSessionContext(
        identity=UserIdentity(
            user_id=uid,
            tenant_id=session_tid,
            email="admin@sample.edu",
            roles=(
                RoleBinding(role=RoleKey.UNIVERSITY_ADMIN, scope_type=PermissionScope.INSTITUTION),
            ),
        ),
        user=dummy_user,
        session=dummy_session,
    )

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        res = await client.put(
            "/api/v1/tenants/current/settings/theme.default",
            headers={"X-Tenant-ID": str(other_tid)},
            json={"setting_value": "dark"},
        )
        assert res.status_code == 403
        assert res.json()["code"] == "TENANT_MISMATCH"
