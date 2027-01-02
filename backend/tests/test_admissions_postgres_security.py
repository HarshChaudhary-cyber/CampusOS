import asyncio
import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError

from app.core.config import Settings
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.main import create_app

pytestmark = pytest.mark.postgres

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_SECRET = "campusos-admissions-postgres-security-test-secret-key-2026"

ADMISSIONS_TABLES = (
    "admission_cycles",
    "admission_cycle_programs",
    "applicants",
    "applications",
    "application_status_history",
)


def _require_live_postgres_settings() -> tuple[str, str]:
    runtime_url = os.getenv("TEST_DATABASE_URL", "").strip()
    migration_url = os.getenv("TEST_MIGRATION_DATABASE_URL", "").strip()
    if not runtime_url or not migration_url:
        pytest.fail(
            "BLOCKED: TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL must be set for "
            "live PostgreSQL Admissions security tests."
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


def _extract_pg_sqlstate(exc: DBAPIError) -> str | None:
    cause = getattr(exc.orig, "__cause__", None)
    return getattr(cause, "sqlstate", None) or getattr(exc.orig, "sqlstate", None)


@pytest.fixture
async def admissions_app_and_dbs() -> AsyncIterator[
    tuple[object, DatabaseManager, DatabaseManager]
]:
    runtime_url, migration_url = _require_live_postgres_settings()
    _run_alembic(migration_url, "upgrade", "head")

    migrator_db = DatabaseManager(
        Settings(
            APP_ENV="test",
            TEST_DATABASE_URL=migration_url,
            TEST_MIGRATION_DATABASE_URL=None,
            DB_POOL_SIZE=4,
            DB_MAX_OVERFLOW=2,
        )
    )
    app_db = DatabaseManager(
        Settings(
            APP_ENV="test",
            TEST_DATABASE_URL=runtime_url,
            TEST_MIGRATION_DATABASE_URL=migration_url,
            DB_POOL_SIZE=4,
            DB_MAX_OVERFLOW=2,
            DB_STATEMENT_CACHE_SIZE=0,
        )
    )
    async with migrator_db.unscoped_session() as db:
        await db.execute(
            text(
                "TRUNCATE TABLE application_status_history, applications, applicants, "
                "admission_cycle_programs, admission_cycles, program_curricula, courses, "
                "programs, academic_terms, academic_years, authz_audit_events, "
                "membership_role_assignments, membership_invitations, "
                "institutional_memberships, departments, platform_role_assignments, "
                "auth_audit_events, user_sessions, user_credentials, users, "
                "tenant_settings, tenant_profiles, tenants CASCADE;"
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
        AUTH_RATE_LIMIT_MAX_ATTEMPTS=300,
        DB_POOL_SIZE=4,
        DB_MAX_OVERFLOW=2,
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


async def _provision_active_member(
    mig,
    *,
    tenant_id: UUID,
    user_id: UUID,
    role_key: str,
    scope_type: str,
    scope_id: UUID | None = None,
) -> UUID:
    membership_id = uuid.uuid4()
    now = datetime.now(UTC)
    await mig.execute(
        text(
            "INSERT INTO institutional_memberships "
            "(id, tenant_id, user_id, status, starts_at, approved_at) "
            "VALUES (:mid, :tid, :uid, 'active', :now, :now)"
        ),
        {"mid": membership_id, "tid": tenant_id, "uid": user_id, "now": now},
    )
    role_id = (
        await mig.execute(text("SELECT id FROM roles WHERE key = :rk"), {"rk": role_key})
    ).scalar_one()
    await mig.execute(
        text(
            "INSERT INTO membership_role_assignments "
            "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
            "VALUES (:aid, :tid, :mid, :rid, :st, :sid)"
        ),
        {
            "aid": uuid.uuid4(),
            "tid": tenant_id,
            "mid": membership_id,
            "rid": role_id,
            "st": scope_type,
            "sid": scope_id,
        },
    )
    return membership_id


async def _select_context(client: AsyncClient, csrf: str, membership_id: UUID) -> str:
    res = await client.post(
        "/api/v1/memberships/select-context",
        json={"membership_id": str(membership_id)},
        headers={"X-CSRF-Token": csrf},
    )
    assert res.status_code == 200
    return res.cookies.get("campusos_csrf") or csrf


async def test_admissions_rls_fks_rbac_lifecycle_maker_checker_and_concurrency(
    admissions_app_and_dbs: tuple[object, DatabaseManager, DatabaseManager],
) -> None:
    app, migrator_db, app_db = admissions_app_and_dbs

    # 1. Verify RLS, FORCE RLS, ownership, and least-privilege grants
    async with migrator_db.unscoped_session() as mig:
        rls_rows = (
            await mig.execute(
                text(
                    "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, "
                    "pg_get_userbyid(c.relowner) AS owner "
                    "FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relname = ANY(:tables) "
                    "ORDER BY c.relname"
                ),
                {"tables": list(ADMISSIONS_TABLES)},
            )
        ).all()
        assert len(rls_rows) == len(ADMISSIONS_TABLES)
        for relname, relrowsecurity, relforcerowsecurity, owner in rls_rows:
            assert relrowsecurity is True, f"RLS missing on {relname}"
            assert relforcerowsecurity is True, f"FORCE RLS missing on {relname}"
            assert owner == "campusos_migrator"
            assert owner != "campusos_app"

        grant_rows = (
            await mig.execute(
                text(
                    "SELECT table_name, string_agg(privilege_type, ',' ORDER BY privilege_type) "
                    "FROM information_schema.role_table_grants "
                    "WHERE grantee = 'campusos_app' AND table_name = ANY(:tables) "
                    "GROUP BY table_name ORDER BY table_name"
                ),
                {"tables": list(ADMISSIONS_TABLES)},
            )
        ).all()
        grants_by_table = {name: privs for name, privs in grant_rows}
        assert grants_by_table == {
            "admission_cycle_programs": "DELETE,INSERT,SELECT,UPDATE",
            "admission_cycles": "INSERT,SELECT,UPDATE",
            "applicants": "INSERT,SELECT,UPDATE",
            "application_status_history": "INSERT,SELECT",
            "applications": "INSERT,SELECT,UPDATE",
        }

        # Seed Tenant A and Tenant B (non-RLS global tenants table first)
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        dept_cs_a = uuid.uuid4()
        dept_me_a = uuid.uuid4()
        dept_b = uuid.uuid4()
        prog_cs_a = uuid.uuid4()
        prog_me_a = uuid.uuid4()
        prog_draft_a = uuid.uuid4()
        prog_b = uuid.uuid4()
        year_a = uuid.uuid4()

        await mig.execute(
            text(
                "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                "(:ta, 'Uni Alpha', 'alpha-adm', 'IN', 'active'), "
                "(:tb, 'Uni Beta', 'beta-adm', 'IN', 'active')"
            ),
            {"ta": tenant_a, "tb": tenant_b},
        )

    async with app_db.tenant_session(
        TenantContext(tenant_id=tenant_a, tenant_slug="alpha-adm", source="test")
    ) as seed_a:
        await seed_a.execute(
            text(
                "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                "(:dcs, :ta, 'CS', 'Computer Science', 'active'), "
                "(:dme, :ta, 'ME', 'Mechanical Engineering', 'active')"
            ),
            {"dcs": dept_cs_a, "dme": dept_me_a, "ta": tenant_a},
        )
        await seed_a.execute(
            text(
                "INSERT INTO academic_years "
                "(id, tenant_id, name, code, start_date, end_date, status) VALUES "
                "(:ya, :ta, '2027-2028', 'AY2027', '2027-07-01', '2028-06-30', 'draft')"
            ),
            {"ya": year_a, "ta": tenant_a},
        )
        await seed_a.execute(
            text(
                "INSERT INTO programs "
                "(id, tenant_id, department_id, name, code, degree_type, duration_semesters, "
                "status) VALUES "
                "(:pcs, :ta, :dcs, 'B.Tech CSE', 'BTCSE', 'undergraduate', 8, 'active'), "
                "(:pme, :ta, :dme, 'B.Tech ME', 'BTME', 'undergraduate', 8, 'active'), "
                "(:pdr, :ta, :dcs, 'M.Tech Draft', 'MTDR', 'postgraduate', 4, 'draft')"
            ),
            {
                "pcs": prog_cs_a,
                "pme": prog_me_a,
                "pdr": prog_draft_a,
                "ta": tenant_a,
                "dcs": dept_cs_a,
                "dme": dept_me_a,
            },
        )

    async with app_db.tenant_session(
        TenantContext(tenant_id=tenant_b, tenant_slug="beta-adm", source="test")
    ) as seed_b:
        await seed_b.execute(
            text(
                "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                "(:db, :tb, 'EE', 'Electrical Engineering', 'active')"
            ),
            {"db": dept_b, "tb": tenant_b},
        )
        await seed_b.execute(
            text(
                "INSERT INTO programs "
                "(id, tenant_id, department_id, name, code, degree_type, duration_semesters, "
                "status) VALUES "
                "(:pb, :tb, :db, 'B.Tech EE', 'BTEE', 'undergraduate', 8, 'active')"
            ),
            {"pb": prog_b, "tb": tenant_b, "db": dept_b},
        )

    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="http://testserver") as reg_client,
        AsyncClient(transport=transport, base_url="http://testserver") as hod_cs_client,
        AsyncClient(transport=transport, base_url="http://testserver") as faculty_client,
        AsyncClient(transport=transport, base_url="http://testserver") as beta_admin_client,
    ):
        reg_id, reg_csrf = await _register_and_csrf(reg_client, "reg@alpha.edu", "Registrar Alpha")
        hod_id, hod_csrf = await _register_and_csrf(hod_cs_client, "hodcs@alpha.edu", "HOD CS")
        fac_id, fac_csrf = await _register_and_csrf(
            faculty_client, "fac@alpha.edu", "Faculty Alpha"
        )
        beta_id, beta_csrf = await _register_and_csrf(beta_admin_client, "admin@beta.edu", "Beta")

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="alpha-adm", source="test")
        ) as seed_a:
            reg_mid = await _provision_active_member(
                seed_a,
                tenant_id=tenant_a,
                user_id=reg_id,
                role_key="registrar",
                scope_type="INSTITUTION",
            )
            hod_mid = await _provision_active_member(
                seed_a,
                tenant_id=tenant_a,
                user_id=hod_id,
                role_key="department_head",
                scope_type="DEPARTMENT",
                scope_id=dept_cs_a,
            )
            fac_mid = await _provision_active_member(
                seed_a,
                tenant_id=tenant_a,
                user_id=fac_id,
                role_key="faculty",
                scope_type="DEPARTMENT",
                scope_id=dept_cs_a,
            )
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_b, tenant_slug="beta-adm", source="test")
        ) as seed_b:
            beta_mid = await _provision_active_member(
                seed_b,
                tenant_id=tenant_b,
                user_id=beta_id,
                role_key="university_admin",
                scope_type="INSTITUTION",
            )

        # Unscoped / no tenant context selected fails closed
        no_ctx_res = await reg_client.get("/api/v1/admissions/cycles")
        assert no_ctx_res.status_code == 403

        reg_csrf = await _select_context(reg_client, reg_csrf, reg_mid)
        hod_csrf = await _select_context(hod_cs_client, hod_csrf, hod_mid)
        fac_csrf = await _select_context(faculty_client, fac_csrf, fac_mid)
        beta_csrf = await _select_context(beta_admin_client, beta_csrf, beta_mid)

        # Forged cross-tenant X-Tenant-ID rejected
        forged_hdr = await reg_client.get(
            "/api/v1/admissions/cycles",
            headers={"X-Tenant-ID": str(tenant_b)},
        )
        assert forged_hdr.status_code == 403

        # Unauthorized faculty rejected from cycles, applicants, and applications
        assert (await faculty_client.get("/api/v1/admissions/cycles")).status_code == 403
        assert (await faculty_client.get("/api/v1/admissions/applicants")).status_code == 403
        assert (await faculty_client.get("/api/v1/admissions/applications")).status_code == 403

        # 2. Admission Cycle Lifecycle & Validation
        today = date.today()
        # Reject non-active (draft) program on cycle creation
        bad_prog_cycle = await reg_client.post(
            "/api/v1/admissions/cycles",
            headers={"X-CSRF-Token": reg_csrf},
            json={
                "academic_year_id": str(year_a),
                "name": "Fall 2027 Intake",
                "code": "FALL27",
                "start_date": (today - timedelta(days=1)).isoformat(),
                "end_date": (today + timedelta(days=90)).isoformat(),
                "application_open_date": (today - timedelta(days=1)).isoformat(),
                "application_close_date": (today + timedelta(days=30)).isoformat(),
                "programs": [{"program_id": str(prog_draft_a)}],
            },
        )
        assert bad_prog_cycle.status_code == 409
        assert bad_prog_cycle.json()["code"] == "PROGRAM_NOT_ACTIVE"

        # Create cycle without programs first -> reject opening incomplete cycle
        cycle_res = await reg_client.post(
            "/api/v1/admissions/cycles",
            headers={"X-CSRF-Token": reg_csrf},
            json={
                "academic_year_id": str(year_a),
                "name": "Fall 2027 Intake",
                "code": "fall27",
                "description": "Main UG admission round",
                "start_date": (today - timedelta(days=1)).isoformat(),
                "end_date": (today + timedelta(days=90)).isoformat(),
                "application_open_date": (today - timedelta(days=1)).isoformat(),
                "application_close_date": (today + timedelta(days=30)).isoformat(),
                "form_schema": {
                    "fields": [
                        {
                            "key": "statement",
                            "label": "Statement of Purpose",
                            "field_type": "textarea",
                            "required": True,
                            "min_length": 10,
                        },
                        {
                            "key": "exam_pct",
                            "label": "Qualifying %",
                            "field_type": "number",
                            "required": True,
                            "min_value": 0,
                            "max_value": 100,
                        },
                    ]
                },
            },
        )
        assert cycle_res.status_code == 201
        cycle_a_id = UUID(cycle_res.json()["id"])
        assert cycle_res.json()["code"] == "FALL27"
        assert cycle_res.json()["status"] == "draft"

        empty_open = await reg_client.post(
            f"/api/v1/admissions/cycles/{cycle_a_id}/status",
            headers={"X-CSRF-Token": reg_csrf},
            json={"status": "open"},
        )
        assert empty_open.status_code == 409
        assert empty_open.json()["code"] == "INCOMPLETE_ADMISSION_CYCLE"

        # Attach active CS + ME programs, then open cycle: draft -> scheduled -> open
        upd_cycle = await reg_client.patch(
            f"/api/v1/admissions/cycles/{cycle_a_id}",
            headers={"X-CSRF-Token": reg_csrf},
            json={
                "programs": [
                    {"program_id": str(prog_cs_a), "intake_capacity": 120},
                    {"program_id": str(prog_me_a), "intake_capacity": 60},
                ]
            },
        )
        assert upd_cycle.status_code == 200
        assert upd_cycle.json()["program_count"] == 2

        sched_res = await reg_client.post(
            f"/api/v1/admissions/cycles/{cycle_a_id}/status",
            headers={"X-CSRF-Token": reg_csrf},
            json={"status": "scheduled"},
        )
        assert sched_res.status_code == 200
        assert sched_res.json()["status"] == "scheduled"

        open_res = await reg_client.post(
            f"/api/v1/admissions/cycles/{cycle_a_id}/status",
            headers={"X-CSRF-Token": reg_csrf},
            json={"status": "open"},
        )
        assert open_res.status_code == 200
        assert open_res.json()["status"] == "open"
        assert open_res.json()["opened_at"] is not None

        # Open cycle locks form_schema
        schema_lock = await reg_client.patch(
            f"/api/v1/admissions/cycles/{cycle_a_id}",
            headers={"X-CSRF-Token": reg_csrf},
            json={"form_schema": {"fields": []}},
        )
        assert schema_lock.status_code == 409
        assert schema_lock.json()["code"] == "OPEN_CYCLE_SCHEMA_LOCKED"

        # Department Head can view cycles, cannot manage cycles
        assert (await hod_cs_client.get("/api/v1/admissions/cycles")).status_code == 200
        assert (
            await hod_cs_client.post(
                f"/api/v1/admissions/cycles/{cycle_a_id}/status",
                headers={"X-CSRF-Token": hod_csrf},
                json={"status": "closed"},
            )
        ).status_code == 403

        # 3. Applicants: normalization, duplicates, PII-safe list, RBAC
        app_create_1 = await reg_client.post(
            "/api/v1/admissions/applicants",
            headers={"X-CSRF-Token": reg_csrf},
            json={
                "full_name": "Riya   Sharma",
                "email": "Riya.Sharma@Example.ORG",
                "phone_number": "+91 98111-22334",
                "date_of_birth": "2008-03-10",
                "contact_address": "12 Park Road",
                "city": "Pune",
                "country_code": "in",
                "guardian_name": "Suresh Sharma",
                "guardian_phone": "+91 98111-00001",
            },
        )
        assert app_create_1.status_code == 201
        applicant_1_id = UUID(app_create_1.json()["id"])
        assert app_create_1.json()["normalized_email"] == "riya.sharma@example.org"

        # Duplicate normalized email within Tenant A rejected
        dup_applicant = await reg_client.post(
            "/api/v1/admissions/applicants",
            headers={"X-CSRF-Token": reg_csrf},
            json={"full_name": "Riya S", "email": "riya.sharma@example.org"},
        )
        assert dup_applicant.status_code == 409
        assert dup_applicant.json()["code"] == "APPLICANT_EMAIL_EXISTS"

        # List endpoint must NOT leak phone_number, date_of_birth, contact_address, guardian_*
        list_applicants = await reg_client.get("/api/v1/admissions/applicants")
        assert list_applicants.status_code == 200
        row_0 = list_applicants.json()["items"][0]
        assert set(row_0.keys()) == {
            "id",
            "tenant_id",
            "full_name",
            "normalized_email",
            "status",
            "created_at",
            "updated_at",
        }
        # Detail endpoint returns full profile to authorized staff; Department Head denied
        detail_app = await reg_client.get(f"/api/v1/admissions/applicants/{applicant_1_id}")
        assert detail_app.status_code == 200
        assert detail_app.json()["phone_number"] == "+919811122334"
        assert (await hod_cs_client.get("/api/v1/admissions/applicants")).status_code == 403

        # Mass assignment rejected on applicant & application
        assert (
            await reg_client.post(
                "/api/v1/admissions/applicants",
                headers={"X-CSRF-Token": reg_csrf},
                json={
                    "full_name": "Mass Assign",
                    "email": "mass@example.org",
                    "tenant_id": str(tenant_b),
                },
            )
        ).status_code == 422

        # Create 2 additional applicants for concurrency & ME dept scoping
        app_2_res = await reg_client.post(
            "/api/v1/admissions/applicants",
            headers={"X-CSRF-Token": reg_csrf},
            json={"full_name": "Kabir Verma", "email": "kabir.verma@example.org"},
        )
        applicant_2_id = UUID(app_2_res.json()["id"])
        app_3_res = await reg_client.post(
            "/api/v1/admissions/applicants",
            headers={"X-CSRF-Token": reg_csrf},
            json={"full_name": "Neha Patel", "email": "neha.patel@example.org"},
        )
        applicant_3_id = UUID(app_3_res.json()["id"])

        # 4. Applications: form validation, draft -> submitted -> under_review -> approved/withdrawn
        # Cross-tenant program or cycle rejected cleanly
        cross_prog = await reg_client.post(
            "/api/v1/admissions/applications",
            headers={"X-CSRF-Token": reg_csrf},
            json={
                "cycle_id": str(cycle_a_id),
                "applicant_id": str(applicant_1_id),
                "program_id": str(prog_b),
                "submitted_data": {},
            },
        )
        assert cross_prog.status_code == 404

        # Unknown form field rejected
        bad_form = await reg_client.post(
            "/api/v1/admissions/applications",
            headers={"X-CSRF-Token": reg_csrf},
            json={
                "cycle_id": str(cycle_a_id),
                "applicant_id": str(applicant_1_id),
                "program_id": str(prog_cs_a),
                "submitted_data": {"unknown_key": "exploit"},
            },
        )
        assert bad_form.status_code == 422
        assert bad_form.json()["code"] == "APPLICATION_FORM_INVALID"

        # Create partial draft for Riya -> CS
        draft_cs = await reg_client.post(
            "/api/v1/admissions/applications",
            headers={"X-CSRF-Token": reg_csrf},
            json={
                "cycle_id": str(cycle_a_id),
                "applicant_id": str(applicant_1_id),
                "program_id": str(prog_cs_a),
                "submitted_data": {"exam_pct": 93.5},
            },
        )
        assert draft_cs.status_code == 201
        app_cs_id = UUID(draft_cs.json()["id"])
        assert draft_cs.json()["status"] == "draft"
        assert draft_cs.json()["application_number"] == "ADM-FALL27-000001"

        # Submit fails while required 'statement' field is missing
        incomplete_submit = await reg_client.post(
            f"/api/v1/admissions/applications/{app_cs_id}/submit",
            headers={"X-CSRF-Token": reg_csrf},
        )
        assert incomplete_submit.status_code == 422

        # Update draft with complete valid answers & submit
        upd_draft = await reg_client.patch(
            f"/api/v1/admissions/applications/{app_cs_id}",
            headers={"X-CSRF-Token": reg_csrf},
            json={
                "submitted_data": {
                    "statement": "Interested in distributed systems and compilers.",
                    "exam_pct": 93.5,
                }
            },
        )
        assert upd_draft.status_code == 200

        submit_res = await reg_client.post(
            f"/api/v1/admissions/applications/{app_cs_id}/submit",
            headers={"X-CSRF-Token": reg_csrf},
        )
        assert submit_res.status_code == 200
        assert submit_res.json()["status"] == "submitted"
        assert submit_res.json()["submitted_at"] is not None

        # Cannot edit submitted application
        post_submit_edit = await reg_client.patch(
            f"/api/v1/admissions/applications/{app_cs_id}",
            headers={"X-CSRF-Token": reg_csrf},
            json={"submitted_data": {"exam_pct": 99.9}},
        )
        assert post_submit_edit.status_code == 409
        assert post_submit_edit.json()["code"] == "APPLICATION_NOT_EDITABLE"

        # Create & submit ME application (out of CS HOD scope)
        draft_me = await reg_client.post(
            "/api/v1/admissions/applications",
            headers={"X-CSRF-Token": reg_csrf},
            json={
                "cycle_id": str(cycle_a_id),
                "applicant_id": str(applicant_1_id),
                "program_id": str(prog_me_a),
                "submitted_data": {
                    "statement": "Passionate about thermodynamics and robotics.",
                    "exam_pct": 89.0,
                },
            },
        )
        assert draft_me.status_code == 201
        app_me_id = UUID(draft_me.json()["id"])
        assert (
            await reg_client.post(
                f"/api/v1/admissions/applications/{app_me_id}/submit",
                headers={"X-CSRF-Token": reg_csrf},
            )
        ).status_code == 200

        # CS Department Head list only returns CS application, detail/review on ME denied (403)
        hod_list = await hod_cs_client.get("/api/v1/admissions/applications")
        assert hod_list.status_code == 200
        assert hod_list.json()["total"] == 1
        assert hod_list.json()["items"][0]["id"] == str(app_cs_id)

        assert (
            await hod_cs_client.get(f"/api/v1/admissions/applications/{app_me_id}")
        ).status_code == 403
        assert (
            await hod_cs_client.post(
                f"/api/v1/admissions/applications/{app_me_id}/review",
                headers={"X-CSRF-Token": hod_csrf},
                json={"notes": "Cross-dept attempt"},
            )
        ).status_code == 403

        # CS HOD reviews CS application -> under_review
        rev_res = await hod_cs_client.post(
            f"/api/v1/admissions/applications/{app_cs_id}/review",
            headers={"X-CSRF-Token": hod_csrf},
            json={"notes": "Verified prerequisites and strong SOP."},
        )
        assert rev_res.status_code == 200
        assert rev_res.json()["status"] == "under_review"

        # Maker-checker: Registrar who created & submitted CANNOT approve own application
        self_approve = await reg_client.post(
            f"/api/v1/admissions/applications/{app_cs_id}/decision",
            headers={"X-CSRF-Token": reg_csrf},
            json={"decision": "approved", "notes": "Self approval attempt"},
        )
        assert self_approve.status_code == 403
        assert self_approve.json()["code"] == "MAKER_CHECKER_VIOLATION"

        # Separate actor (CS HOD) approves CS application
        approve_res = await hod_cs_client.post(
            f"/api/v1/admissions/applications/{app_cs_id}/decision",
            headers={"X-CSRF-Token": hod_csrf},
            json={"decision": "approved", "notes": "Admitted to B.Tech CSE."},
        )
        assert approve_res.status_code == 200
        assert approve_res.json()["status"] == "approved"
        assert [h["to_status"] for h in approve_res.json()["status_history"]] == [
            "draft",
            "submitted",
            "under_review",
            "approved",
        ]

        # 5. Concurrency tests:
        # 5a. Concurrent duplicate application for same (cycle, applicant, program) -> 201 + 409
        dup_r1, dup_r2 = await asyncio.gather(
            reg_client.post(
                "/api/v1/admissions/applications",
                headers={"X-CSRF-Token": reg_csrf},
                json={
                    "cycle_id": str(cycle_a_id),
                    "applicant_id": str(applicant_2_id),
                    "program_id": str(prog_cs_a),
                    "submitted_data": {"exam_pct": 85},
                },
            ),
            reg_client.post(
                "/api/v1/admissions/applications",
                headers={"X-CSRF-Token": reg_csrf},
                json={
                    "cycle_id": str(cycle_a_id),
                    "applicant_id": str(applicant_2_id),
                    "program_id": str(prog_cs_a),
                    "submitted_data": {"exam_pct": 85},
                },
            ),
        )
        statuses = sorted([dup_r1.status_code, dup_r2.status_code])
        assert statuses == [201, 409]
        conflict_resp = dup_r1 if dup_r1.status_code == 409 else dup_r2
        assert conflict_resp.json()["code"] == "DUPLICATE_APPLICATION"

        # 5b. Concurrent distinct applicants -> sequential unique application_number values
        # Reset cycle_a + create fresh open cycle or create 2 distinct applications in cycle_a
        conc_a, conc_b = await asyncio.gather(
            reg_client.post(
                "/api/v1/admissions/applications",
                headers={"X-CSRF-Token": reg_csrf},
                json={
                    "cycle_id": str(cycle_a_id),
                    "applicant_id": str(applicant_3_id),
                    "program_id": str(prog_cs_a),
                    "submitted_data": {"exam_pct": 88},
                },
            ),
            reg_client.post(
                "/api/v1/admissions/applications",
                headers={"X-CSRF-Token": reg_csrf},
                json={
                    "cycle_id": str(cycle_a_id),
                    "applicant_id": str(applicant_2_id),
                    "program_id": str(prog_me_a),
                    "submitted_data": {"exam_pct": 86},
                },
            ),
        )
        assert conc_a.status_code == 201
        assert conc_b.status_code == 201
        assert conc_a.json()["application_number"] != conc_b.json()["application_number"]
        app_kabir_me_id = UUID(conc_b.json()["id"])

        # Withdraw Kabir's ME draft -> terminal 'withdrawn' rejects submit
        withdraw_res = await reg_client.post(
            f"/api/v1/admissions/applications/{app_kabir_me_id}/withdraw",
            headers={"X-CSRF-Token": reg_csrf},
            json={"reason": "Applicant selected another program."},
        )
        assert withdraw_res.status_code == 200
        assert withdraw_res.json()["status"] == "withdrawn"
        assert (
            await reg_client.post(
                f"/api/v1/admissions/applications/{app_kabir_me_id}/submit",
                headers={"X-CSRF-Token": reg_csrf},
            )
        ).status_code == 409

        # Close and archive cycle -> rejects new applications & updates; preserves existing history
        assert (
            await reg_client.post(
                f"/api/v1/admissions/cycles/{cycle_a_id}/status",
                headers={"X-CSRF-Token": reg_csrf},
                json={"status": "closed"},
            )
        ).status_code == 200

        after_close_create = await reg_client.post(
            "/api/v1/admissions/applications",
            headers={"X-CSRF-Token": reg_csrf},
            json={
                "cycle_id": str(cycle_a_id),
                "applicant_id": str(applicant_3_id),
                "program_id": str(prog_me_a),
                "submitted_data": {},
            },
        )
        assert after_close_create.status_code == 409
        assert after_close_create.json()["code"] == "ADMISSION_CYCLE_NOT_OPEN"

        assert (
            await reg_client.post(
                f"/api/v1/admissions/cycles/{cycle_a_id}/status",
                headers={"X-CSRF-Token": reg_csrf},
                json={"status": "archived"},
            )
        ).status_code == 200
        assert (
            await reg_client.patch(
                f"/api/v1/admissions/cycles/{cycle_a_id}",
                headers={"X-CSRF-Token": reg_csrf},
                json={"description": "Post-archive tamper"},
            )
        ).status_code == 409
        # Historical application records remain readable
        assert (
            await reg_client.get(f"/api/v1/admissions/applications/{app_cs_id}")
        ).status_code == 200

        # 6. Cross-Tenant Isolation (HTTP + Direct PostgreSQL RLS + Composite FK Rejection)
        assert (await beta_admin_client.get("/api/v1/admissions/cycles")).json()["total"] == 0
        assert (
            await beta_admin_client.get(f"/api/v1/admissions/cycles/{cycle_a_id}")
        ).status_code == 404
        assert (
            await beta_admin_client.get(f"/api/v1/admissions/applicants/{applicant_1_id}")
        ).status_code == 404
        assert (
            await beta_admin_client.get(f"/api/v1/admissions/applications/{app_cs_id}")
        ).status_code == 404

    # Direct PostgreSQL RLS checks using runtime `campusos_app` role
    async with app_db.unscoped_session() as unscoped:
        for tbl in ADMISSIONS_TABLES:
            cnt = (await unscoped.execute(text(f"SELECT count(*) FROM {tbl}"))).scalar_one()
            assert cnt == 0, f"Unscoped query exposed rows in {tbl}"

    async with app_db.tenant_session(
        TenantContext(tenant_id=tenant_b, tenant_slug="beta-adm", source="test")
    ) as tb_session:
        for tbl in ADMISSIONS_TABLES:
            cnt = (await tb_session.execute(text(f"SELECT count(*) FROM {tbl}"))).scalar_one()
            assert cnt == 0, f"Tenant B RLS exposed Tenant A rows in {tbl}"

        # Runtime role cannot disable RLS
        with pytest.raises(ProgrammingError):
            await tb_session.execute(text("ALTER TABLE applications DISABLE ROW LEVEL SECURITY;"))

    # Forged cross-tenant composite FK fails with SQLSTATE 23503
    async with app_db.tenant_session(
        TenantContext(tenant_id=tenant_b, tenant_slug="beta-adm", source="test")
    ) as tb_fk:
        with pytest.raises(IntegrityError) as fk_exc:
            await tb_fk.execute(
                text(
                    "INSERT INTO admission_cycle_programs "
                    "(id, tenant_id, cycle_id, program_id) "
                    "VALUES (:id, :tb, :ca, :pb)"
                ),
                {"id": uuid.uuid4(), "tb": tenant_b, "ca": cycle_a_id, "pb": prog_b},
            )
        assert _extract_pg_sqlstate(fk_exc.value) == "23503"

    # Direct SQL duplicate application constraint emits SQLSTATE 23505
    async with app_db.tenant_session(
        TenantContext(tenant_id=tenant_a, tenant_slug="alpha-adm", source="test")
    ) as ta_dup:
        with pytest.raises(IntegrityError) as dup_exc:
            await ta_dup.execute(
                text(
                    "INSERT INTO applications "
                    "(id, tenant_id, cycle_id, applicant_id, program_id, application_number, "
                    "status) VALUES (:id, :ta, :cid, :aid, :pid, 'ADM-DIRECT-999999', 'draft')"
                ),
                {
                    "id": uuid.uuid4(),
                    "ta": tenant_a,
                    "cid": cycle_a_id,
                    "aid": applicant_1_id,
                    "pid": prog_cs_a,
                },
            )
        assert _extract_pg_sqlstate(dup_exc.value) == "23505"

    # Verify audit events were committed in Tenant A
    async with app_db.tenant_session(
        TenantContext(tenant_id=tenant_a, tenant_slug="alpha-adm", source="test")
    ) as ta_audit:
        actions = set(
            (
                await ta_audit.execute(
                    text("SELECT DISTINCT action FROM authz_audit_events WHERE tenant_id = :ta"),
                    {"ta": tenant_a},
                )
            )
            .scalars()
            .all()
        )
        assert {
            "admissions.cycle.created",
            "admissions.cycle.opened",
            "admissions.cycle.closed",
            "admissions.cycle.archived",
            "admissions.applicant.created",
            "admissions.application.created",
            "admissions.application.submitted",
            "admissions.application.reviewed",
            "admissions.application.approved",
            "admissions.application.withdrawn",
            "admissions.application.approve_self_denied",
            "authz.denied",
        }.issubset(actions)


async def test_admissions_application_window_boundaries_and_sequence_integrity(
    admissions_app_and_dbs: tuple[object, DatabaseManager, DatabaseManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Deterministic PostgreSQL regression suite verifying inclusive `[application_open_date,
    application_close_date]` enforcement across cycle opening, application creation, draft edits,
    submission, and sequence conservation on rejected creates.
    """
    app, migrator_db, app_db = admissions_app_and_dbs
    current_day = date(2027, 3, 9)
    monkeypatch.setattr(
        "app.modules.admissions.service._current_calendar_date",
        lambda: current_day,
    )

    tenant_id = uuid.uuid4()
    dept_id = uuid.uuid4()
    prog_id = uuid.uuid4()

    async with migrator_db.unscoped_session() as mig:
        await mig.execute(
            text(
                "INSERT INTO tenants (id, name, slug, country_code, status) "
                "VALUES (:tid, 'Window Test Uni', 'window-uni', 'IN', 'active')"
            ),
            {"tid": tenant_id},
        )
    async with app_db.tenant_session(
        TenantContext(tenant_id=tenant_id, tenant_slug="window-uni", source="test")
    ) as seed:
        await seed.execute(
            text(
                "INSERT INTO departments (id, tenant_id, code, name, status) "
                "VALUES (:did, :tid, 'CSE', 'Computer Science', 'active')"
            ),
            {"did": dept_id, "tid": tenant_id},
        )
        await seed.execute(
            text(
                "INSERT INTO programs "
                "(id, tenant_id, department_id, name, code, degree_type, duration_semesters, "
                "status) VALUES (:pid, :tid, :did, 'B.Tech CSE', 'BTCSE', 'undergraduate', 8, "
                "'active')"
            ),
            {"pid": prog_id, "tid": tenant_id, "did": dept_id},
        )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        uid, csrf = await _register_and_csrf(client, "reg@window.edu", "Registrar Window")
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_id, tenant_slug="window-uni", source="test")
        ) as seed_mem:
            mid = await _provision_active_member(
                seed_mem,
                tenant_id=tenant_id,
                user_id=uid,
                role_key="registrar",
                scope_type="INSTITUTION",
            )
        csrf = await _select_context(client, csrf, mid)

        # Create cycle with fixed window [2027-03-10, 2027-03-20]
        cycle_res = await client.post(
            "/api/v1/admissions/cycles",
            headers={"X-CSRF-Token": csrf},
            json={
                "name": "Window Verification Cycle",
                "code": "WIN27",
                "start_date": "2027-03-01",
                "end_date": "2027-04-30",
                "application_open_date": "2027-03-10",
                "application_close_date": "2027-03-20",
                "form_schema": {
                    "fields": [
                        {
                            "key": "sop",
                            "label": "Statement",
                            "field_type": "text",
                            "required": True,
                            "min_length": 5,
                        }
                    ]
                },
                "programs": [{"program_id": str(prog_id), "intake_capacity": 50}],
            },
        )
        assert cycle_res.status_code == 201
        cycle_id = UUID(cycle_res.json()["id"])

        # Seed 5 applicants for exact boundary operations
        applicant_ids: list[UUID] = []
        for idx in range(5):
            ar = await client.post(
                "/api/v1/admissions/applicants",
                headers={"X-CSRF-Token": csrf},
                json={"full_name": f"Applicant {idx}", "email": f"app{idx}@window.edu"},
            )
            assert ar.status_code == 201
            applicant_ids.append(UUID(ar.json()["id"]))

        # 1. Day = 2027-03-09 (one day before open): cannot open cycle
        before_open = await client.post(
            f"/api/v1/admissions/cycles/{cycle_id}/status",
            headers={"X-CSRF-Token": csrf},
            json={"status": "open"},
        )
        assert before_open.status_code == 409
        assert before_open.json()["code"] == "APPLICATION_WINDOW_NOT_OPEN"

        # Temporarily force cycle status='open' via SQL to prove create_application also checks
        # application_open_date independently even if an open cycle exists before open_date!
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_id, tenant_slug="window-uni", source="test")
        ) as force_s:
            await force_s.execute(
                text(
                    "UPDATE admission_cycles SET status = 'open' "
                    "WHERE tenant_id = :tid AND id = :cid"
                ),
                {"tid": tenant_id, "cid": cycle_id},
            )

        early_create = await client.post(
            "/api/v1/admissions/applications",
            headers={"X-CSRF-Token": csrf},
            json={
                "cycle_id": str(cycle_id),
                "applicant_id": str(applicant_ids[0]),
                "program_id": str(prog_id),
                "submitted_data": {"sop": "Early statement"},
            },
        )
        assert early_create.status_code == 409
        assert early_create.json()["code"] == "APPLICATION_WINDOW_NOT_OPEN"

        # Verify sequence was NOT consumed & restore status='draft' to test real open transition
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_id, tenant_slug="window-uni", source="test")
        ) as check_s:
            seq = (
                await check_s.execute(
                    text("SELECT application_seq FROM admission_cycles WHERE id = :cid"),
                    {"cid": cycle_id},
                )
            ).scalar_one()
            assert seq == 0
            await check_s.execute(
                text(
                    "UPDATE admission_cycles SET status = 'draft' "
                    "WHERE tenant_id = :tid AND id = :cid"
                ),
                {"tid": tenant_id, "cid": cycle_id},
            )

        # 2. Day = 2027-03-10 (exact opening date): opening, create, draft edit, submit ALL allowed
        current_day = date(2027, 3, 10)
        open_ok = await client.post(
            f"/api/v1/admissions/cycles/{cycle_id}/status",
            headers={"X-CSRF-Token": csrf},
            json={"status": "open"},
        )
        assert open_ok.status_code == 200
        assert open_ok.json()["status"] == "open"

        c_open = await client.post(
            "/api/v1/admissions/applications",
            headers={"X-CSRF-Token": csrf},
            json={
                "cycle_id": str(cycle_id),
                "applicant_id": str(applicant_ids[0]),
                "program_id": str(prog_id),
                "submitted_data": {"sop": "Opening day draft"},
            },
        )
        assert c_open.status_code == 201
        assert c_open.json()["application_number"] == "ADM-WIN27-000001"
        app0_id = UUID(c_open.json()["id"])

        assert (
            await client.post(
                f"/api/v1/admissions/applications/{app0_id}/submit",
                headers={"X-CSRF-Token": csrf},
            )
        ).status_code == 200

        # 3. Day = 2027-03-15 (mid-window): create + draft edit + submit allowed
        current_day = date(2027, 3, 15)
        c_mid = await client.post(
            "/api/v1/admissions/applications",
            headers={"X-CSRF-Token": csrf},
            json={
                "cycle_id": str(cycle_id),
                "applicant_id": str(applicant_ids[1]),
                "program_id": str(prog_id),
                "submitted_data": {},
            },
        )
        assert c_mid.status_code == 201
        assert c_mid.json()["application_number"] == "ADM-WIN27-000002"
        app1_id = UUID(c_mid.json()["id"])
        assert (
            await client.patch(
                f"/api/v1/admissions/applications/{app1_id}",
                headers={"X-CSRF-Token": csrf},
                json={"submitted_data": {"sop": "Mid-window completed SOP"}},
            )
        ).status_code == 200
        assert (
            await client.post(
                f"/api/v1/admissions/applications/{app1_id}/submit",
                headers={"X-CSRF-Token": csrf},
            )
        ).status_code == 200

        # Also prepare a draft inside the window (will attempt edit/submit after close AND pre-open)
        c_draft = await client.post(
            "/api/v1/admissions/applications",
            headers={"X-CSRF-Token": csrf},
            json={
                "cycle_id": str(cycle_id),
                "applicant_id": str(applicant_ids[2]),
                "program_id": str(prog_id),
                "submitted_data": {"sop": "Draft created inside window"},
            },
        )
        assert c_draft.status_code == 201
        assert c_draft.json()["application_number"] == "ADM-WIN27-000003"
        draft_id = UUID(c_draft.json()["id"])

        # Verify draft cannot be submitted or edited if evaluated before opening date
        current_day = date(2027, 3, 9)
        pre_open_edit = await client.patch(
            f"/api/v1/admissions/applications/{draft_id}",
            headers={"X-CSRF-Token": csrf},
            json={"submitted_data": {"sop": "Attempt pre-open edit"}},
        )
        assert pre_open_edit.status_code == 409
        assert pre_open_edit.json()["code"] == "APPLICATION_WINDOW_NOT_OPEN"

        pre_open_submit = await client.post(
            f"/api/v1/admissions/applications/{draft_id}/submit",
            headers={"X-CSRF-Token": csrf},
        )
        assert pre_open_submit.status_code == 409
        assert pre_open_submit.json()["code"] == "APPLICATION_WINDOW_NOT_OPEN"

        # 4. Day = 2027-03-20 (exact closing date): draft edit + NEW create allowed (inclusive!)
        current_day = date(2027, 3, 20)
        close_day_edit = await client.patch(
            f"/api/v1/admissions/applications/{draft_id}",
            headers={"X-CSRF-Token": csrf},
            json={"submitted_data": {"sop": "Updated on exact closing day"}},
        )
        assert close_day_edit.status_code == 200

        close_day_create = await client.post(
            "/api/v1/admissions/applications",
            headers={"X-CSRF-Token": csrf},
            json={
                "cycle_id": str(cycle_id),
                "applicant_id": str(applicant_ids[3]),
                "program_id": str(prog_id),
                "submitted_data": {"sop": "Created on exact closing date"},
            },
        )
        assert close_day_create.status_code == 201
        assert close_day_create.json()["application_number"] == "ADM-WIN27-000004"

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_id, tenant_slug="window-uni", source="test")
        ) as check_close_seq:
            seq_after_close_create = (
                await check_close_seq.execute(
                    text("SELECT application_seq FROM admission_cycles WHERE id = :cid"),
                    {"cid": cycle_id},
                )
            ).scalar_one()
            assert seq_after_close_create == 4

        # 5. Day = 2027-03-21 (one day after closing date): create, draft edit, submit all rejected
        current_day = date(2027, 3, 21)
        late_create = await client.post(
            "/api/v1/admissions/applications",
            headers={"X-CSRF-Token": csrf},
            json={
                "cycle_id": str(cycle_id),
                "applicant_id": str(applicant_ids[4]),
                "program_id": str(prog_id),
                "submitted_data": {"sop": "Late create attempt"},
            },
        )
        assert late_create.status_code == 409
        assert late_create.json()["code"] == "APPLICATION_WINDOW_CLOSED"

        late_edit = await client.patch(
            f"/api/v1/admissions/applications/{draft_id}",
            headers={"X-CSRF-Token": csrf},
            json={"submitted_data": {"sop": "Late edit attempt"}},
        )
        assert late_edit.status_code == 409
        assert late_edit.json()["code"] == "APPLICATION_WINDOW_CLOSED"

        late_submit = await client.post(
            f"/api/v1/admissions/applications/{draft_id}/submit",
            headers={"X-CSRF-Token": csrf},
        )
        assert late_submit.status_code == 409
        assert late_submit.json()["code"] == "APPLICATION_WINDOW_CLOSED"

        # Cycle cannot be opened after application_close_date either
        late_cycle_res = await client.post(
            "/api/v1/admissions/cycles",
            headers={"X-CSRF-Token": csrf},
            json={
                "name": "Expired Cycle",
                "code": "EXP27",
                "start_date": "2027-03-01",
                "end_date": "2027-04-30",
                "application_open_date": "2027-03-10",
                "application_close_date": "2027-03-20",
                "programs": [{"program_id": str(prog_id)}],
            },
        )
        assert late_cycle_res.status_code == 201
        late_cycle_id = late_cycle_res.json()["id"]
        late_open = await client.post(
            f"/api/v1/admissions/cycles/{late_cycle_id}/status",
            headers={"X-CSRF-Token": csrf},
            json={"status": "open"},
        )
        assert late_open.status_code == 409
        assert late_open.json()["code"] == "APPLICATION_WINDOW_CLOSED"

        # Verify rejected creations (both pre-open and post-close) did NOT consume application_seq
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_id, tenant_slug="window-uni", source="test")
        ) as verify_seq:
            final_seq = (
                await verify_seq.execute(
                    text("SELECT application_seq FROM admission_cycles WHERE id = :cid"),
                    {"cid": cycle_id},
                )
            ).scalar_one()
            assert final_seq == 4

        # Returning to closing date allows submission (proves rejected late calls mutated nothing)
        current_day = date(2027, 3, 20)
        on_close_submit = await client.post(
            f"/api/v1/admissions/applications/{draft_id}/submit",
            headers={"X-CSRF-Token": csrf},
        )
        assert on_close_submit.status_code == 200
        assert on_close_submit.json()["status"] == "submitted"


async def test_admissions_single_tx_concurrency_locking_and_isolation(
    admissions_app_and_dbs: tuple[object, DatabaseManager, DatabaseManager],
) -> None:
    app, migrator_db, app_db = admissions_app_and_dbs

    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    dept_cs = uuid.uuid4()
    dept_me = uuid.uuid4()
    prog_cs = uuid.uuid4()
    today = date.today()

    async with migrator_db.unscoped_session() as mig:
        await mig.execute(
            text(
                "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                "(:ta, 'Uni Lock Alpha', 'lock-alpha', 'IN', 'active'), "
                "(:tb, 'Uni Lock Beta', 'lock-beta', 'IN', 'active')"
            ),
            {"ta": tenant_a, "tb": tenant_b},
        )

    async with app_db.tenant_session(
        TenantContext(tenant_id=tenant_a, tenant_slug="lock-alpha", source="test")
    ) as seed_a:
        await seed_a.execute(
            text(
                "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                "(:dcs, :ta, 'CS', 'Computer Science', 'active'), "
                "(:dme, :ta, 'ME', 'Mechanical Engineering', 'active')"
            ),
            {"dcs": dept_cs, "dme": dept_me, "ta": tenant_a},
        )
        await seed_a.execute(
            text(
                "INSERT INTO programs "
                "(id, tenant_id, department_id, name, code, degree_type, duration_semesters, "
                "status) VALUES "
                "(:pcs, :ta, :dcs, 'B.Tech CSE', 'BTCSE', 'undergraduate', 8, 'active')"
            ),
            {"pcs": prog_cs, "ta": tenant_a, "dcs": dept_cs},
        )

    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="http://testserver") as reg_client,
        AsyncClient(transport=transport, base_url="http://testserver") as hod_cs_client,
        AsyncClient(transport=transport, base_url="http://testserver") as hod_me_client,
        AsyncClient(transport=transport, base_url="http://testserver") as beta_client,
    ):
        reg_id, reg_csrf = await _register_and_csrf(reg_client, "reg@lock.edu", "Registrar Lock")
        hod_cs_id, hod_cs_csrf = await _register_and_csrf(
            hod_cs_client, "hodcs@lock.edu", "HOD CS Lock"
        )
        hod_me_id, hod_me_csrf = await _register_and_csrf(
            hod_me_client, "hodme@lock.edu", "HOD ME Lock"
        )
        beta_id, beta_csrf = await _register_and_csrf(beta_client, "reg@betalock.edu", "Beta Reg")

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="lock-alpha", source="test")
        ) as seed_a:
            reg_mid = await _provision_active_member(
                seed_a,
                tenant_id=tenant_a,
                user_id=reg_id,
                role_key="registrar",
                scope_type="INSTITUTION",
            )
            hod_cs_mid = await _provision_active_member(
                seed_a,
                tenant_id=tenant_a,
                user_id=hod_cs_id,
                role_key="registrar",
                scope_type="DEPARTMENT",
                scope_id=dept_cs,
            )
            hod_me_mid = await _provision_active_member(
                seed_a,
                tenant_id=tenant_a,
                user_id=hod_me_id,
                role_key="registrar",
                scope_type="DEPARTMENT",
                scope_id=dept_me,
            )

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_b, tenant_slug="lock-beta", source="test")
        ) as seed_b:
            beta_mid = await _provision_active_member(
                seed_b,
                tenant_id=tenant_b,
                user_id=beta_id,
                role_key="registrar",
                scope_type="INSTITUTION",
            )

        reg_csrf = await _select_context(reg_client, reg_csrf, reg_mid)
        hod_cs_csrf = await _select_context(hod_cs_client, hod_cs_csrf, hod_cs_mid)
        hod_me_csrf = await _select_context(hod_me_client, hod_me_csrf, hod_me_mid)
        beta_csrf = await _select_context(beta_client, beta_csrf, beta_mid)
        assert beta_csrf

        cyc_res = await reg_client.post(
            "/api/v1/admissions/cycles",
            headers={"X-CSRF-Token": reg_csrf},
            json={
                "name": "Concurrent Lock Cycle",
                "code": "LOCK27",
                "start_date": (today - timedelta(days=5)).isoformat(),
                "end_date": (today + timedelta(days=60)).isoformat(),
                "application_open_date": (today - timedelta(days=1)).isoformat(),
                "application_close_date": (today + timedelta(days=10)).isoformat(),
                "form_schema": {
                    "fields": [
                        {
                            "key": "sop",
                            "label": "Statement",
                            "field_type": "text",
                            "required": True,
                            "min_length": 3,
                        }
                    ]
                },
                "programs": [{"program_id": str(prog_cs), "intake_capacity": 50}],
            },
        )
        assert cyc_res.status_code == 201, cyc_res.text
        cycle_id = UUID(cyc_res.json()["id"])

        assert (
            await reg_client.post(
                f"/api/v1/admissions/cycles/{cycle_id}/status",
                headers={"X-CSRF-Token": reg_csrf},
                json={"status": "open"},
            )
        ).status_code == 200

        app1_res = await reg_client.post(
            "/api/v1/admissions/applicants",
            headers={"X-CSRF-Token": reg_csrf},
            json={"full_name": "Concurrency Applicant", "email": "conc1@lock.edu"},
        )
        assert app1_res.status_code == 201
        applicant_id = app1_res.json()["id"]

        app2_res = await reg_client.post(
            "/api/v1/admissions/applicants",
            headers={"X-CSRF-Token": reg_csrf},
            json={"full_name": "Concurrency Applicant 2", "email": "conc2@lock.edu"},
        )
        assert app2_res.status_code == 201
        applicant2_id = app2_res.json()["id"]

        draft_res = await reg_client.post(
            "/api/v1/admissions/applications",
            headers={"X-CSRF-Token": reg_csrf},
            json={
                "cycle_id": str(cycle_id),
                "applicant_id": applicant_id,
                "program_id": str(prog_cs),
                "submitted_data": {"sop": "Initial statement"},
            },
        )
        assert draft_res.status_code == 201, draft_res.text
        app_id = draft_res.json()["id"]

        # 1. Wrong-dept HOD denied cleanly inside single transaction across operations
        assert (
            await hod_me_client.post(
                "/api/v1/admissions/applications",
                headers={"X-CSRF-Token": hod_me_csrf},
                json={
                    "cycle_id": str(cycle_id),
                    "applicant_id": applicant2_id,
                    "program_id": str(prog_cs),
                    "submitted_data": {"sop": "Cross-dept"},
                },
            )
        ).status_code == 403
        assert (
            await hod_me_client.patch(
                f"/api/v1/admissions/applications/{app_id}",
                headers={"X-CSRF-Token": hod_me_csrf},
                json={"submitted_data": {"sop": "Blocked edit"}},
            )
        ).status_code == 403
        assert (
            await hod_me_client.post(
                f"/api/v1/admissions/applications/{app_id}/submit",
                headers={"X-CSRF-Token": hod_me_csrf},
            )
        ).status_code == 403
        assert (
            await hod_me_client.post(
                f"/api/v1/admissions/applications/{app_id}/withdraw",
                headers={"X-CSRF-Token": hod_me_csrf},
                json={"reason": "Unauthorized"},
            )
        ).status_code == 403

        # 2. Concurrent draft edit vs submit serialize safely without inconsistent state
        edit_res, submit_res = await asyncio.gather(
            reg_client.patch(
                f"/api/v1/admissions/applications/{app_id}",
                headers={"X-CSRF-Token": reg_csrf},
                json={"submitted_data": {"sop": "Updated concurrent statement"}},
            ),
            reg_client.post(
                f"/api/v1/admissions/applications/{app_id}/submit",
                headers={"X-CSRF-Token": reg_csrf},
            ),
        )
        assert submit_res.status_code == 200
        assert edit_res.status_code in (200, 409)
        if edit_res.status_code == 409:
            assert edit_res.json()["code"] == "APPLICATION_NOT_EDITABLE"

        # 3. Wrong-dept HOD denied on review & decide; maker-checker blocks creator/submitter;
        # CS HOD succeeds; Tenant Beta sees 404
        assert (
            await hod_me_client.post(
                f"/api/v1/admissions/applications/{app_id}/review",
                headers={"X-CSRF-Token": hod_me_csrf},
                json={"notes": "Wrong dept"},
            )
        ).status_code == 403
        assert (
            await hod_cs_client.post(
                f"/api/v1/admissions/applications/{app_id}/review",
                headers={"X-CSRF-Token": hod_cs_csrf},
                json={"notes": "CS dept review"},
            )
        ).status_code == 200
        assert (
            await hod_me_client.post(
                f"/api/v1/admissions/applications/{app_id}/decision",
                headers={"X-CSRF-Token": hod_me_csrf},
                json={"decision": "approved", "notes": "Wrong dept"},
            )
        ).status_code == 403
        self_dec = await reg_client.post(
            f"/api/v1/admissions/applications/{app_id}/decision",
            headers={"X-CSRF-Token": reg_csrf},
            json={"decision": "approved", "notes": "Self approve attempt"},
        )
        assert self_dec.status_code == 403
        assert self_dec.json()["code"] == "MAKER_CHECKER_VIOLATION"

        assert (
            await beta_client.get(f"/api/v1/admissions/applications/{app_id}")
        ).status_code == 404

        cs_dec = await hod_cs_client.post(
            f"/api/v1/admissions/applications/{app_id}/decision",
            headers={"X-CSRF-Token": hod_cs_csrf},
            json={"decision": "approved", "notes": "CS HOD approved"},
        )
        assert cs_dec.status_code == 200
        assert cs_dec.json()["status"] == "approved"

        # 4. Cycle close lock serializes create_application in single transaction
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="lock-alpha", source="test")
        ) as lock_tx:
            await lock_tx.execute(
                text(
                    "UPDATE admission_cycles SET status = 'closed' "
                    "WHERE tenant_id = :tid AND id = :cid"
                ),
                {"tid": tenant_a, "cid": cycle_id},
            )
            create_task = asyncio.create_task(
                hod_cs_client.post(
                    "/api/v1/admissions/applications",
                    headers={"X-CSRF-Token": hod_cs_csrf},
                    json={
                        "cycle_id": str(cycle_id),
                        "applicant_id": applicant2_id,
                        "program_id": str(prog_cs),
                        "submitted_data": {"sop": "Concurrent create attempt"},
                    },
                )
            )
            await asyncio.sleep(0.15)
        create_resp = await create_task
        assert create_resp.status_code == 409
        assert create_resp.json()["code"] == "ADMISSION_CYCLE_NOT_OPEN"

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="lock-alpha", source="test")
        ) as seq_chk:
            assert (
                await seq_chk.execute(
                    text("SELECT application_seq FROM admission_cycles WHERE id = :cid"),
                    {"cid": cycle_id},
                )
            ).scalar_one() == 1
