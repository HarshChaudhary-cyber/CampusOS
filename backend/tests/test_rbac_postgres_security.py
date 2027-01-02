import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError

from app.core.config import Settings
from app.core.security import RoleKey
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.main import create_app
from app.modules.access.catalog import ROLE_BY_KEY
from app.modules.auth.service import hash_secret_token

pytestmark = pytest.mark.postgres

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_SECRET = "campusos-rbac-postgres-security-test-secret-key-2026"


def _require_live_postgres_settings() -> tuple[str, str]:
    runtime_url = os.getenv("TEST_DATABASE_URL", "").strip()
    migration_url = os.getenv("TEST_MIGRATION_DATABASE_URL", "").strip()
    if not runtime_url or not migration_url:
        pytest.fail(
            "BLOCKED: TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL must be set for "
            "live PostgreSQL RBAC and RLS security tests."
        )
    return runtime_url, migration_url


def _run_alembic(migration_url: str, *args: str) -> None:
    env = os.environ.copy()
    env["APP_ENV"] = "test"
    env["TEST_MIGRATION_DATABASE_URL"] = migration_url
    subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(BACKEND_DIR),
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
async def rbac_app_and_dbs() -> AsyncIterator[tuple[object, DatabaseManager, DatabaseManager]]:
    runtime_url, migration_url = _require_live_postgres_settings()
    _run_alembic(migration_url, "upgrade", "head")
    _run_alembic(migration_url, "downgrade", "base")
    _run_alembic(migration_url, "upgrade", "head")

    migrator_db = DatabaseManager(
        Settings(
            APP_ENV="test",
            TEST_DATABASE_URL=migration_url,
            TEST_MIGRATION_DATABASE_URL=None,
            DB_POOL_SIZE=1,
            DB_MAX_OVERFLOW=0,
        )
    )
    app_db = DatabaseManager(
        Settings(
            APP_ENV="test",
            TEST_DATABASE_URL=runtime_url,
            TEST_MIGRATION_DATABASE_URL=migration_url,
            DB_POOL_SIZE=1,
            DB_MAX_OVERFLOW=0,
            DB_STATEMENT_CACHE_SIZE=0,
        )
    )
    async with migrator_db.unscoped_session() as db:
        await db.execute(
            text(
                "TRUNCATE TABLE authz_audit_events, membership_role_assignments, "
                "membership_invitations, institutional_memberships, departments, "
                "platform_role_assignments, auth_audit_events, user_sessions, "
                "user_credentials, users, tenant_settings, tenant_profiles, tenants CASCADE;"
            )
        )

    settings = Settings(
        APP_ENV="test",
        TEST_DATABASE_URL=runtime_url,
        TEST_MIGRATION_DATABASE_URL=migration_url,
        SESSION_SECRET=TEST_SECRET,
        SESSION_COOKIE_SECURE=False,
        SESSION_COOKIE_SAMESITE="lax",
        ALLOW_SELF_REGISTRATION=True,
        AUTH_RATE_LIMIT_MAX_ATTEMPTS=200,
        DB_POOL_SIZE=1,
        DB_MAX_OVERFLOW=0,
        DB_STATEMENT_CACHE_SIZE=0,
    )
    app = create_app(settings)
    try:
        async with app.router.lifespan_context(app):
            yield app, migrator_db, app_db
    finally:
        await app_db.dispose()
        await migrator_db.dispose()


async def _register_and_csrf(client: AsyncClient, email: str, full_name: str) -> tuple[UUID, str]:
    res = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "full_name": full_name, "password": "StrongPassword2026!"},
    )
    assert res.status_code == 201
    csrf = res.cookies.get("campusos_csrf")
    assert csrf
    return UUID(res.json()["id"]), csrf


async def test_membership_rbac_scopes_rls_and_auditing_against_postgres(
    rbac_app_and_dbs: tuple[object, DatabaseManager, DatabaseManager],
) -> None:
    app, migrator_db, app_db = rbac_app_and_dbs

    tenant_a_id = uuid.uuid4()
    tenant_b_id = uuid.uuid4()
    async with migrator_db.unscoped_session() as mig:
        await mig.execute(
            text(
                "INSERT INTO tenants (id, slug, name, country_code, status) "
                "VALUES (:ta, 'alpha-u', 'Alpha University', 'IN', 'active'), "
                "       (:tb, 'beta-u', 'Beta University', 'IN', 'active')"
            ),
            {"ta": tenant_a_id, "tb": tenant_b_id},
        )

    async with (
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as admin_a_client,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as hod_client,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as faculty_client,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as student_client,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as admin_b_client,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ops_client,
    ):
        admin_a_uid, admin_a_csrf = await _register_and_csrf(
            admin_a_client, "admin.a@alpha.edu", "Admin Alpha"
        )
        hod_uid, hod_csrf = await _register_and_csrf(hod_client, "hod@alpha.edu", "HOD CS")
        faculty_uid, faculty_csrf = await _register_and_csrf(
            faculty_client, "prof@alpha.edu", "Professor Alpha"
        )
        student_uid, student_csrf = await _register_and_csrf(
            student_client, "student@alpha.edu", "Student Alpha"
        )
        admin_b_uid, admin_b_csrf = await _register_and_csrf(
            admin_b_client, "admin.b@beta.edu", "Admin Beta"
        )
        ops_uid, _ = await _register_and_csrf(ops_client, "ops@campusos.in", "Platform Ops")

        # 1. User with no membership fails closed on all institutional endpoints
        assert (await hod_client.get("/api/v1/tenants/current/settings")).status_code == 403
        assert (await hod_client.get("/api/v1/departments")).status_code == 403
        assert (await hod_client.get("/api/v1/tenants/current/memberships")).status_code == 403

        # Seed initial university_admin for Tenant A & Tenant B, plus platform_super_admin for ops
        admin_a_mem_id = uuid.uuid4()
        admin_b_mem_id = uuid.uuid4()
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a_id, tenant_slug="alpha-u", source="seed")
        ) as mig:
            await mig.execute(
                text(
                    "INSERT INTO institutional_memberships (id, tenant_id, user_id, status) "
                    "VALUES (:mid, :tid, :uid, 'active')"
                ),
                {"mid": admin_a_mem_id, "tid": tenant_a_id, "uid": admin_a_uid},
            )
            await mig.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                    "VALUES (:id, :tid, :mid, :rid, 'INSTITUTION', NULL)"
                ),
                {
                    "id": uuid.uuid4(),
                    "tid": tenant_a_id,
                    "mid": admin_a_mem_id,
                    "rid": ROLE_BY_KEY[RoleKey.UNIVERSITY_ADMIN].id,
                },
            )

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_b_id, tenant_slug="beta-u", source="seed")
        ) as mig:
            await mig.execute(
                text(
                    "INSERT INTO institutional_memberships (id, tenant_id, user_id, status) "
                    "VALUES (:mid, :tid, :uid, 'active')"
                ),
                {"mid": admin_b_mem_id, "tid": tenant_b_id, "uid": admin_b_uid},
            )
            await mig.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                    "VALUES (:id, :tid, :mid, :rid, 'INSTITUTION', NULL)"
                ),
                {
                    "id": uuid.uuid4(),
                    "tid": tenant_b_id,
                    "mid": admin_b_mem_id,
                    "rid": ROLE_BY_KEY[RoleKey.UNIVERSITY_ADMIN].id,
                },
            )

        async with migrator_db.unscoped_session() as mig:
            await mig.execute(
                text(
                    "INSERT INTO platform_role_assignments (id, user_id, role_id) "
                    "VALUES (:id, :uid, :rid)"
                ),
                {
                    "id": uuid.uuid4(),
                    "uid": ops_uid,
                    "rid": ROLE_BY_KEY[RoleKey.PLATFORM_SUPER_ADMIN].id,
                },
            )

        # 2. Platform ops vs University Admin privilege separation
        assert (await ops_client.get("/api/v1/platform/tenants")).status_code == 200
        assert (await ops_client.get("/api/v1/tenants/current/settings")).status_code == 403

        # Admin A selects Tenant A context cleanly
        sel_a = await admin_a_client.post(
            "/api/v1/memberships/select-context",
            headers={"X-CSRF-Token": admin_a_csrf},
            json={"membership_id": str(admin_a_mem_id)},
        )
        assert sel_a.status_code == 200
        assert sel_a.json()["tenant_id"] == str(tenant_a_id)

        # University Admin cannot access platform endpoints
        assert (await admin_a_client.get("/api/v1/platform/tenants")).status_code == 403
        assert (await admin_a_client.get("/api/v1/platform/audit-events")).status_code == 403

        # Admin A cannot select Admin B's membership or forge X-Tenant-ID
        assert (
            await admin_a_client.post(
                "/api/v1/memberships/select-context",
                headers={"X-CSRF-Token": admin_a_csrf},
                json={"membership_id": str(admin_b_mem_id)},
            )
        ).status_code == 403
        assert (
            await admin_a_client.get(
                "/api/v1/tenants/current/settings",
                headers={"X-Tenant-ID": str(tenant_b_id)},
            )
        ).status_code == 403

        # Admin B selects Tenant B context
        assert (
            await admin_b_client.post(
                "/api/v1/memberships/select-context",
                headers={"X-CSRF-Token": admin_b_csrf},
                json={"membership_id": str(admin_b_mem_id)},
            )
        ).status_code == 200

        # 3. Create departments in Tenant A & Tenant B
        dept_cs_res = await admin_a_client.post(
            "/api/v1/departments",
            headers={"X-CSRF-Token": admin_a_csrf},
            json={"code": "CS", "name": "Computer Science"},
        )
        assert dept_cs_res.status_code == 201
        dept_cs_id = dept_cs_res.json()["id"]

        dept_ee_res = await admin_a_client.post(
            "/api/v1/departments",
            headers={"X-CSRF-Token": admin_a_csrf},
            json={"code": "EE", "name": "Electrical Engineering"},
        )
        assert dept_ee_res.status_code == 201
        dept_ee_id = dept_ee_res.json()["id"]

        dept_b_res = await admin_b_client.post(
            "/api/v1/departments",
            headers={"X-CSRF-Token": admin_b_csrf},
            json={"code": "ME", "name": "Mechanical Engineering"},
        )
        assert dept_b_res.status_code == 201
        dept_b_id = dept_b_res.json()["id"]

        # Admin A cannot view Tenant B's department (returns 404 via RLS inside Tenant A session)
        assert (await admin_a_client.get(f"/api/v1/departments/{dept_b_id}")).status_code == 404

        # 4. Invitation lifecycle & security invariants
        # 4a. Cannot invite platform_super_admin in a university
        plat_inv = await admin_a_client.post(
            "/api/v1/memberships/invitations",
            headers={"X-CSRF-Token": admin_a_csrf},
            json={
                "email": "hod@alpha.edu",
                "role_key": "platform_super_admin",
                "scope_type": "INSTITUTION",
            },
        )
        assert plat_inv.status_code == 403

        # 4b. Invite HOD scoped to CS department
        inv_hod_res = await admin_a_client.post(
            "/api/v1/memberships/invitations",
            headers={"X-CSRF-Token": admin_a_csrf},
            json={
                "email": "hod@alpha.edu",
                "role_key": "department_head",
                "scope_type": "DEPARTMENT",
                "scope_id": dept_cs_id,
            },
        )
        assert inv_hod_res.status_code == 201
        hod_raw_token = inv_hod_res.json()["invitation_token_dev_preview"]
        assert hod_raw_token

        # Verify raw invitation token is NOT persisted in DB or audit logs
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a_id, tenant_slug="alpha-u", source="test")
        ) as mig:
            stored_inv_hash = (
                await mig.execute(
                    text("SELECT token_hash FROM membership_invitations WHERE id = :id"),
                    {"id": UUID(inv_hod_res.json()["invitation_id"])},
                )
            ).scalar_one()
            assert stored_inv_hash == hash_secret_token(hod_raw_token, TEST_SECRET)
            assert stored_inv_hash != hod_raw_token

        # 4c. Student CANNOT accept HOD's invitation (different account)
        wrong_acct_accept = await student_client.post(
            "/api/v1/memberships/invitations/accept",
            headers={"X-CSRF-Token": student_csrf},
            json={"token": hod_raw_token},
        )
        assert wrong_acct_accept.status_code == 403

        # 4d. HOD accepts valid invitation -> becomes active
        hod_accept = await hod_client.post(
            "/api/v1/memberships/invitations/accept",
            headers={"X-CSRF-Token": hod_csrf},
            json={"token": hod_raw_token},
        )
        assert hod_accept.status_code == 200
        hod_mem_id = hod_accept.json()["membership_id"]

        # 4e. Single-use invitation cannot be reused
        reuse_accept = await hod_client.post(
            "/api/v1/memberships/invitations/accept",
            headers={"X-CSRF-Token": hod_csrf},
            json={"token": hod_raw_token},
        )
        assert reuse_accept.status_code == 409

        # 4f. Duplicate membership invitation for active member is rejected (409)
        dup_inv = await admin_a_client.post(
            "/api/v1/memberships/invitations",
            headers={"X-CSRF-Token": admin_a_csrf},
            json={
                "email": "hod@alpha.edu",
                "role_key": "faculty",
                "scope_type": "DEPARTMENT",
                "scope_id": dept_cs_id,
            },
        )
        assert dup_inv.status_code == 409

        # 4g. Expired invitation cannot be accepted
        exp_inv_res = await admin_a_client.post(
            "/api/v1/memberships/invitations",
            headers={"X-CSRF-Token": admin_a_csrf},
            json={
                "email": "expired.user@alpha.edu",
                "role_key": "student",
                "scope_type": "SELF",
                "scope_id": str(student_uid),
            },
        )
        assert exp_inv_res.status_code == 201
        exp_token = exp_inv_res.json()["invitation_token_dev_preview"]
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a_id, tenant_slug="alpha-u", source="test")
        ) as mig:
            await mig.execute(
                text("UPDATE membership_invitations SET expires_at = :past WHERE id = :id"),
                {
                    "past": datetime.now(UTC) - timedelta(hours=1),
                    "id": UUID(exp_inv_res.json()["invitation_id"]),
                },
            )
        assert (
            await student_client.post(
                "/api/v1/memberships/invitations/accept",
                headers={"X-CSRF-Token": student_csrf},
                json={"token": exp_token},
            )
        ).status_code == 400

        # 5. HOD selects Tenant A context & verifies Department Scope Isolation
        assert (
            await hod_client.post(
                "/api/v1/memberships/select-context",
                headers={"X-CSRF-Token": hod_csrf},
                json={"membership_id": hod_mem_id},
            )
        ).status_code == 200

        assert (await hod_client.get(f"/api/v1/departments/{dept_cs_id}")).status_code == 200
        assert (await hod_client.get(f"/api/v1/departments/{dept_ee_id}")).status_code == 403
        assert (
            await hod_client.post(
                "/api/v1/departments",
                headers={"X-CSRF-Token": hod_csrf},
                json={"code": "BIO", "name": "Biotech"},
            )
        ).status_code == 403

        # HOD sees ONLY CS department in GET /departments
        hod_depts = (await hod_client.get("/api/v1/departments")).json()["items"]
        assert [d["id"] for d in hod_depts] == [dept_cs_id]

        # 6. Multi-institution support + Faculty course scope + Student self scope
        course_101 = uuid.uuid4()
        course_202 = uuid.uuid4()

        inv_fac = await admin_a_client.post(
            "/api/v1/memberships/invitations",
            headers={"X-CSRF-Token": admin_a_csrf},
            json={
                "email": "prof@alpha.edu",
                "role_key": "faculty",
                "scope_type": "COURSE",
                "scope_id": str(course_101),
            },
        )
        assert inv_fac.status_code == 201
        fac_accept = await faculty_client.post(
            "/api/v1/memberships/invitations/accept",
            headers={"X-CSRF-Token": faculty_csrf},
            json={"token": inv_fac.json()["invitation_token_dev_preview"]},
        )
        assert fac_accept.status_code == 200
        fac_mem_id = fac_accept.json()["membership_id"]

        # Same faculty user ALSO invited to Tenant B (multi-institution!)
        inv_fac_b = await admin_b_client.post(
            "/api/v1/memberships/invitations",
            headers={"X-CSRF-Token": admin_b_csrf},
            json={
                "email": "prof@alpha.edu",
                "role_key": "faculty",
                "scope_type": "DEPARTMENT",
                "scope_id": dept_b_id,
            },
        )
        assert inv_fac_b.status_code == 201
        fac_b_accept = await faculty_client.post(
            "/api/v1/memberships/invitations/accept",
            headers={"X-CSRF-Token": faculty_csrf},
            json={"token": inv_fac_b.json()["invitation_token_dev_preview"]},
        )
        assert fac_b_accept.status_code == 200

        fac_mems = (await faculty_client.get("/api/v1/memberships")).json()["items"]
        assert len(fac_mems) == 2

        # Select Tenant A context for Faculty; verify course scope
        assert (
            await faculty_client.post(
                "/api/v1/memberships/select-context",
                headers={"X-CSRF-Token": faculty_csrf},
                json={"membership_id": fac_mem_id},
            )
        ).status_code == 200
        assert (
            await faculty_client.post(
                "/api/v1/authz/check",
                json={"permission": "course.resource.view", "course_id": str(course_101)},
            )
        ).json()["allowed"] is True
        assert (
            await faculty_client.post(
                "/api/v1/authz/check",
                json={"permission": "course.resource.view", "course_id": str(course_202)},
            )
        ).json()["allowed"] is False

        # Student invited & verified for SELF scope only
        inv_stu = await admin_a_client.post(
            "/api/v1/memberships/invitations",
            headers={"X-CSRF-Token": admin_a_csrf},
            json={
                "email": "student@alpha.edu",
                "role_key": "student",
                "scope_type": "SELF",
                "scope_id": str(student_uid),
            },
        )
        assert inv_stu.status_code == 201
        stu_accept = await student_client.post(
            "/api/v1/memberships/invitations/accept",
            headers={"X-CSRF-Token": student_csrf},
            json={"token": inv_stu.json()["invitation_token_dev_preview"]},
        )
        assert stu_accept.status_code == 200
        stu_mem_id = stu_accept.json()["membership_id"]
        assert (
            await student_client.post(
                "/api/v1/memberships/select-context",
                headers={"X-CSRF-Token": student_csrf},
                json={"membership_id": stu_mem_id},
            )
        ).status_code == 200

        # Student accesses own resource via /authz/check, denied for another student & admin routes
        assert (
            await student_client.post(
                "/api/v1/authz/check",
                json={"permission": "student.self.view", "owner_user_id": str(student_uid)},
            )
        ).json()["allowed"] is True
        assert (
            await student_client.post(
                "/api/v1/authz/check",
                json={"permission": "student.self.view", "owner_user_id": str(faculty_uid)},
            )
        ).json()["allowed"] is False
        assert (await student_client.get("/api/v1/tenants/current/memberships")).status_code == 403
        assert (await student_client.get("/api/v1/tenants/current/audit-events")).status_code == 403

        # 7. Privilege escalation defenses
        # 7a. Self-role assignment blocked even for University Admin
        self_assign = await admin_a_client.post(
            f"/api/v1/tenants/current/memberships/{admin_a_mem_id}/roles",
            headers={"X-CSRF-Token": admin_a_csrf},
            json={"role_key": "registrar", "scope_type": "INSTITUTION"},
        )
        assert self_assign.status_code == 403

        # 7b. Role assignment + immediate revocation stops working
        assign_extra = await admin_a_client.post(
            f"/api/v1/tenants/current/memberships/{fac_mem_id}/roles",
            headers={"X-CSRF-Token": admin_a_csrf},
            json={
                "role_key": "department_head",
                "scope_type": "DEPARTMENT",
                "scope_id": dept_cs_id,
            },
        )
        assert assign_extra.status_code == 201
        extra_assign_id = assign_extra.json()["assignment_id"]
        assert (await faculty_client.get(f"/api/v1/departments/{dept_cs_id}")).status_code == 200

        del_role = await admin_a_client.delete(
            f"/api/v1/tenants/current/role-assignments/{extra_assign_id}",
            headers={"X-CSRF-Token": admin_a_csrf},
        )
        assert del_role.status_code == 200
        # Course-scoped faculty without department binding can no longer read dept_cs by ID
        assert (await faculty_client.get(f"/api/v1/departments/{dept_cs_id}")).status_code == 403

        # 8. Suspend and revoke memberships -> active context immediately invalidated
        susp_res = await admin_a_client.post(
            f"/api/v1/tenants/current/memberships/{hod_mem_id}/suspend",
            headers={"X-CSRF-Token": admin_a_csrf},
            json={"reason": "Temporary review"},
        )
        assert susp_res.status_code == 200
        assert (await hod_client.get(f"/api/v1/departments/{dept_cs_id}")).status_code == 403
        assert (
            await hod_client.post(
                "/api/v1/memberships/select-context",
                headers={"X-CSRF-Token": hod_csrf},
                json={"membership_id": hod_mem_id},
            )
        ).status_code == 403

        rev_res = await admin_a_client.post(
            f"/api/v1/tenants/current/memberships/{stu_mem_id}/revoke",
            headers={"X-CSRF-Token": admin_a_csrf},
            json={"reason": "Graduated / left"},
        )
        assert rev_res.status_code == 200
        assert (await student_client.get("/api/v1/tenants/current/settings")).status_code == 403

        # 9. Tenant A vs Tenant B RLS, missing/invalid context, pooled reuse & composite FK
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a_id, tenant_slug="alpha-u", source="test")
        ) as s_a:
            mem_rows = (
                (await s_a.execute(text("SELECT tenant_id FROM institutional_memberships")))
                .scalars()
                .all()
            )
            assert len(mem_rows) >= 3
            assert all(tid == tenant_a_id for tid in mem_rows)
            # Tenant A cannot update Tenant B role assignments directly
            upd_b = await s_a.execute(
                text(
                    "UPDATE membership_role_assignments SET scope_type = 'INSTITUTION' "
                    "WHERE tenant_id = :tb"
                ),
                {"tb": tenant_b_id},
            )
            assert upd_b.rowcount == 0

        async with app_db.unscoped_session() as s_none:
            assert (await s_none.execute(text("SELECT id FROM departments"))).all() == []
            assert (
                await s_none.execute(text("SELECT id FROM institutional_memberships"))
            ).all() == []
            assert (
                await s_none.execute(text("SELECT id FROM membership_role_assignments"))
            ).all() == []
            assert (await s_none.execute(text("SELECT id FROM authz_audit_events"))).all() == []

            # Pooled connection has no leftover tenant_id from Tenant A
            guc = (
                await s_none.execute(text("SELECT current_setting('app.current_tenant_id', true)"))
            ).scalar_one()
            assert guc in (None, "")

            # Append-only audit events cannot be updated or deleted by campusos_app
            with pytest.raises(ProgrammingError):
                await s_none.execute(text("DELETE FROM authz_audit_events"))

        with pytest.raises(DBAPIError):
            async with app_db.unscoped_session() as s_bad:
                await s_bad.execute(
                    text("SELECT set_config('app.current_tenant_id', 'not-a-uuid', true)")
                )
                await s_bad.execute(text("SELECT id FROM departments"))

        # Composite FK prevents cross-tenant role assignment & cross-tenant session context
        with pytest.raises(IntegrityError):
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_b_id, tenant_slug="beta-u", source="test")
            ) as mig:
                await mig.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:id, :tb, :mem_a, :rid, 'INSTITUTION', NULL)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "tb": tenant_b_id,
                        "mem_a": admin_a_mem_id,
                        "rid": ROLE_BY_KEY[RoleKey.FACULTY].id,
                    },
                )

        # Verify audit events recorded and contain zero secrets
        audit_res = await admin_a_client.get("/api/v1/tenants/current/audit-events")
        assert audit_res.status_code == 200
        actions = {e["action"] for e in audit_res.json()["items"]}
        assert "membership.invited" in actions
        assert "membership.accepted" in actions
        assert "membership.suspended" in actions
        assert "membership.revoked" in actions
        assert "role.assigned" in actions
        assert "role.revoked" in actions
        assert "context.selected" in actions
        assert "authz.denied" in actions
        assert hod_raw_token not in audit_res.text
        assert "StrongPassword2026!" not in audit_res.text


async def test_tenant_settings_put_csrf_and_rbac_against_postgres(
    rbac_app_and_dbs: tuple[object, DatabaseManager, DatabaseManager],
) -> None:
    """
    Verify PUT /api/v1/tenants/current/settings/{setting_key} enforces CSRF tokens,
    session authentication, tenant context matching, and `institution.manage` RBAC
    while rejected requests never mutate `tenant_settings` and GET stays intact.
    """
    app, migrator_db, app_db = rbac_app_and_dbs

    tenant_a_id = uuid.uuid4()
    tenant_b_id = uuid.uuid4()
    async with migrator_db.unscoped_session() as mig:
        await mig.execute(
            text(
                "INSERT INTO tenants (id, slug, name, country_code, status) "
                "VALUES (:ta, 'alpha-csrf', 'Alpha CSRF Univ', 'IN', 'active'), "
                "       (:tb, 'beta-csrf', 'Beta CSRF Univ', 'IN', 'active')"
            ),
            {"ta": tenant_a_id, "tb": tenant_b_id},
        )

    async with (
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anon_client,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as admin_client,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as hod_client,
    ):
        admin_uid, admin_csrf = await _register_and_csrf(
            admin_client, "admin@alpha-csrf.edu", "Alpha Admin"
        )
        hod_uid, hod_csrf = await _register_and_csrf(
            hod_client, "hod@alpha-csrf.edu", "Alpha HOD"
        )

        admin_mem_id = uuid.uuid4()
        hod_mem_id = uuid.uuid4()
        dept_cs_id = uuid.uuid4()
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a_id, tenant_slug="alpha-csrf", source="test")
        ) as mig:
            await mig.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) "
                    "VALUES (:did, :ta, 'CS', 'Computer Science', 'active')"
                ),
                {"did": dept_cs_id, "ta": tenant_a_id},
            )
            await mig.execute(
                text(
                    "INSERT INTO institutional_memberships "
                    "(id, tenant_id, user_id, status) VALUES "
                    "(:ma, :ta, :ua, 'active'), "
                    "(:mh, :ta, :uh, 'active')"
                ),
                {
                    "ma": admin_mem_id,
                    "mh": hod_mem_id,
                    "ta": tenant_a_id,
                    "ua": admin_uid,
                    "uh": hod_uid,
                },
            )
            await mig.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) VALUES "
                    "(:ra, :ta, :ma, :r_admin, 'INSTITUTION', NULL), "
                    "(:rh, :ta, :mh, :r_hod, 'DEPARTMENT', :did)"
                ),
                {
                    "ra": uuid.uuid4(),
                    "rh": uuid.uuid4(),
                    "ta": tenant_a_id,
                    "ma": admin_mem_id,
                    "mh": hod_mem_id,
                    "r_admin": ROLE_BY_KEY[RoleKey.UNIVERSITY_ADMIN].id,
                    "r_hod": ROLE_BY_KEY[RoleKey.DEPARTMENT_HEAD].id,
                    "did": dept_cs_id,
                },
            )

        assert (
            await admin_client.post(
                "/api/v1/memberships/select-context",
                headers={"X-CSRF-Token": admin_csrf},
                json={"membership_id": str(admin_mem_id)},
            )
        ).status_code == 200
        assert (
            await hod_client.post(
                "/api/v1/memberships/select-context",
                headers={"X-CSRF-Token": hod_csrf},
                json={"membership_id": str(hod_mem_id)},
            )
        ).status_code == 200

        async def _db_setting_value(tid: UUID, key: str) -> object | None:
            async with app_db.tenant_session(
                TenantContext(tenant_id=tid, tenant_slug="test", source="test")
            ) as s:
                row = (
                    await s.execute(
                        text(
                            "SELECT setting_value FROM tenant_settings "
                            "WHERE tenant_id = :tid AND setting_key = :key"
                        ),
                        {"tid": tid, "key": key},
                    )
                ).one_or_none()
                return row[0] if row is not None else None

        setting_key = "theme.default"

        # 1. Unauthenticated request rejected (401), no DB write
        res_unauth = await anon_client.put(
            f"/api/v1/tenants/current/settings/{setting_key}",
            json={"setting_value": "hijacked"},
        )
        assert res_unauth.status_code == 401
        assert res_unauth.json()["code"] == "AUTHENTICATION_REQUIRED"
        assert await _db_setting_value(tenant_a_id, setting_key) is None

        # 2. Missing X-CSRF-Token header rejected (403), no DB write
        res_missing_hdr = await admin_client.put(
            f"/api/v1/tenants/current/settings/{setting_key}",
            json={"setting_value": "no_header"},
        )
        assert res_missing_hdr.status_code == 403
        assert res_missing_hdr.json()["code"] == "CSRF_TOKEN_MISSING"
        assert await _db_setting_value(tenant_a_id, setting_key) is None

        # 3. Missing CSRF cookie (header present) rejected (403), no DB write
        admin_session_cookie = admin_client.cookies.get("campusos_session")
        assert admin_session_cookie
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            cookies={"campusos_session": admin_session_cookie},
        ) as no_csrf_cookie_client:
            res_missing_cookie = await no_csrf_cookie_client.put(
                f"/api/v1/tenants/current/settings/{setting_key}",
                headers={"X-CSRF-Token": admin_csrf},
                json={"setting_value": "no_cookie"},
            )
            assert res_missing_cookie.status_code == 403
            assert res_missing_cookie.json()["code"] == "CSRF_TOKEN_MISSING"
            assert await _db_setting_value(tenant_a_id, setting_key) is None

        # 4. Invalid CSRF token (matching cookie+header, wrong token vs DB) rejected (403), no write
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            cookies={
                "campusos_session": admin_session_cookie,
                "campusos_csrf": "forged-csrf-token",
            },
        ) as forged_csrf_client:
            res_invalid_csrf = await forged_csrf_client.put(
                f"/api/v1/tenants/current/settings/{setting_key}",
                headers={"X-CSRF-Token": "forged-csrf-token"},
                json={"setting_value": "forged"},
            )
            assert res_invalid_csrf.status_code == 403
            assert res_invalid_csrf.json()["code"] == "CSRF_TOKEN_INVALID"
            assert await _db_setting_value(tenant_a_id, setting_key) is None

        # 5. Mismatched CSRF token (valid session/cookie + wrong/other user's header) rejected (403)
        res_mismatch_csrf = await admin_client.put(
            f"/api/v1/tenants/current/settings/{setting_key}",
            headers={"X-CSRF-Token": hod_csrf},
            json={"setting_value": "mismatched"},
        )
        assert res_mismatch_csrf.status_code == 403
        assert res_mismatch_csrf.json()["code"] == "CSRF_TOKEN_MISMATCH"
        assert await _db_setting_value(tenant_a_id, setting_key) is None

        # 6. Authenticated HOD without `institution.manage` rejected even with valid CSRF (403)
        res_forbidden = await hod_client.put(
            f"/api/v1/tenants/current/settings/{setting_key}",
            headers={"X-CSRF-Token": hod_csrf},
            json={"setting_value": "hod_override"},
        )
        assert res_forbidden.status_code == 403
        assert res_forbidden.json()["code"] == "AUTHORIZATION_DENIED"
        assert await _db_setting_value(tenant_a_id, setting_key) is None

        # 7. Tenant header mismatch rejected even with valid admin session & valid CSRF (403)
        res_tenant_mismatch = await admin_client.put(
            f"/api/v1/tenants/current/settings/{setting_key}",
            headers={"X-CSRF-Token": admin_csrf, "X-Tenant-ID": str(tenant_b_id)},
            json={"setting_value": "cross_tenant"},
        )
        assert res_tenant_mismatch.status_code == 403
        assert res_tenant_mismatch.json()["code"] == "TENANT_MISMATCH"
        assert await _db_setting_value(tenant_a_id, setting_key) is None
        assert await _db_setting_value(tenant_b_id, setting_key) is None

        # 8. Legitimate admin with valid CSRF succeeds (200) and persists value
        res_ok = await admin_client.put(
            f"/api/v1/tenants/current/settings/{setting_key}",
            headers={"X-CSRF-Token": admin_csrf, "X-Tenant-ID": str(tenant_a_id)},
            json={"setting_value": "dark", "is_sensitive": False},
        )
        assert res_ok.status_code == 200
        assert res_ok.json()["setting_key"] == setting_key
        assert res_ok.json()["setting_value"] == "dark"
        assert await _db_setting_value(tenant_a_id, setting_key) == "dark"

        # 9. Subsequent invalid CSRF/unauthorized overwrite attempts preserve existing setting value
        assert (
            await admin_client.put(
                f"/api/v1/tenants/current/settings/{setting_key}",
                json={"setting_value": "tampered"},
            )
        ).status_code == 403
        assert (
            await hod_client.put(
                f"/api/v1/tenants/current/settings/{setting_key}",
                headers={"X-CSRF-Token": hod_csrf},
                json={"setting_value": "tampered"},
            )
        ).status_code == 403
        assert await _db_setting_value(tenant_a_id, setting_key) == "dark"

        # 10. Read-only GET requires no X-CSRF-Token and returns persisted setting
        get_res = await admin_client.get("/api/v1/tenants/current/settings")
        assert get_res.status_code == 200
        assert any(
            item["setting_key"] == setting_key and item["setting_value"] == "dark"
            for item in get_res.json()["items"]
        )
