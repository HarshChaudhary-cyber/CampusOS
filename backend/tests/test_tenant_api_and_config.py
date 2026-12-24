import uuid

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

    app = create_app(Settings(APP_ENV="test"))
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
