import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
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
TEST_SECRET = "campusos-academics-postgres-security-test-secret-key-2026"

ACADEMIC_TABLES = (
    "academic_years",
    "academic_terms",
    "programs",
    "courses",
    "program_curricula",
)


def _require_live_postgres_settings() -> tuple[str, str]:
    runtime_url = os.getenv("TEST_DATABASE_URL", "").strip()
    migration_url = os.getenv("TEST_MIGRATION_DATABASE_URL", "").strip()
    if not runtime_url or not migration_url:
        pytest.fail(
            "BLOCKED: TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL must be set for "
            "live PostgreSQL Academic Foundation security tests."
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
async def academics_app_and_dbs() -> AsyncIterator[tuple[object, DatabaseManager, DatabaseManager]]:
    runtime_url, migration_url = _require_live_postgres_settings()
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
                "TRUNCATE TABLE program_curricula, courses, programs, academic_terms, "
                "academic_years, authz_audit_events, membership_role_assignments, "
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
        AUTH_RATE_LIMIT_MAX_ATTEMPTS=300,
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


async def _select_context(client: AsyncClient, csrf: str, membership_id: UUID) -> None:
    res = await client.post(
        "/api/v1/memberships/select-context",
        headers={"X-CSRF-Token": csrf},
        json={"membership_id": str(membership_id)},
    )
    assert res.status_code == 200


async def test_academics_rls_grants_fks_rbac_and_lifecycle_against_postgres(
    academics_app_and_dbs: tuple[object, DatabaseManager, DatabaseManager],
) -> None:
    app, migrator_db, app_db = academics_app_and_dbs

    tenant_a_id = uuid.uuid4()
    tenant_b_id = uuid.uuid4()
    dept_a_cse = uuid.uuid4()
    dept_a_ece = uuid.uuid4()
    dept_b_it = uuid.uuid4()

    # Seed tenants & verify RLS metadata via migrator role
    async with migrator_db.unscoped_session() as mig:
        await mig.execute(
            text(
                "INSERT INTO tenants (id, slug, name, country_code, status) "
                "VALUES (:ta, 'alpha-acad', 'Alpha Academy', 'IN', 'active'), "
                "       (:tb, 'beta-acad', 'Beta Academy', 'IN', 'active')"
            ),
            {"ta": tenant_a_id, "tb": tenant_b_id},
        )

        # 1. Verify RLS enabled & forced, non-ownership, and exact least-privilege grants
        rls_rows = (
            await mig.execute(
                text(
                    "SELECT relname, pg_get_userbyid(relowner) AS owner_name, "
                    "relrowsecurity, relforcerowsecurity "
                    "FROM pg_class WHERE relname = ANY(:tables) ORDER BY relname"
                ),
                {"tables": list(ACADEMIC_TABLES)},
            )
        ).all()
        assert len(rls_rows) == 5
        for relname, owner_name, rls_on, rls_forced in rls_rows:
            assert owner_name != "campusos_app", f"{relname} must not be owned by campusos_app"
            assert rls_on is True, f"{relname} missing ENABLE ROW LEVEL SECURITY"
            assert rls_forced is True, f"{relname} missing FORCE ROW LEVEL SECURITY"

        priv_rows = (
            await mig.execute(
                text(
                    "SELECT table_name, privilege_type FROM information_schema.role_table_grants "
                    "WHERE grantee = 'campusos_app' AND table_name = ANY(:tables)"
                ),
                {"tables": list(ACADEMIC_TABLES)},
            )
        ).all()
        grants_by_table: dict[str, set[str]] = {t: set() for t in ACADEMIC_TABLES}
        for tname, ptype in priv_rows:
            grants_by_table[tname].add(ptype)

        for protected_immutable in ("academic_years", "academic_terms", "programs", "courses"):
            assert grants_by_table[protected_immutable] == {"SELECT", "INSERT", "UPDATE"}
        assert grants_by_table["program_curricula"] == {"SELECT", "INSERT", "UPDATE", "DELETE"}

    async with app_db.tenant_session(
        TenantContext(tenant_id=tenant_a_id, tenant_slug="alpha-acad", source="seed")
    ) as seed_a:
        await seed_a.execute(
            text(
                "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                "(:dcse, :ta, 'CSE', 'Computer Science & Engineering', 'active'), "
                "(:dece, :ta, 'ECE', 'Electronics Engineering', 'active')"
            ),
            {"dcse": dept_a_cse, "dece": dept_a_ece, "ta": tenant_a_id},
        )
    async with app_db.tenant_session(
        TenantContext(tenant_id=tenant_b_id, tenant_slug="beta-acad", source="seed")
    ) as seed_b:
        await seed_b.execute(
            text(
                "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                "(:dbit, :tb, 'IT', 'Information Technology', 'active')"
            ),
            {"dbit": dept_b_it, "tb": tenant_b_id},
        )

    # Register users cleanly via /auth/register and provision institutional memberships
    async with (
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as registrar_a,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as hod_cse_a,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as faculty_cse_a,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as student_a,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as admin_b,
    ):
        reg_uid, reg_csrf = await _register_and_csrf(
            registrar_a, "registrar@alpha.edu", "Registrar A"
        )
        hod_uid, hod_csrf = await _register_and_csrf(hod_cse_a, "hod.cse@alpha.edu", "HOD CSE")
        fac_uid, fac_csrf = await _register_and_csrf(
            faculty_cse_a, "prof.cse@alpha.edu", "Prof CSE"
        )
        stu_uid, stu_csrf = await _register_and_csrf(student_a, "student@alpha.edu", "Student A")
        adm_b_uid, adm_b_csrf = await _register_and_csrf(admin_b, "admin@beta.edu", "Admin Beta")

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a_id, tenant_slug="alpha-acad", source="seed")
        ) as seed_a:
            m_reg = await _provision_active_member(
                seed_a,
                tenant_id=tenant_a_id,
                user_id=reg_uid,
                role_key="registrar",
                scope_type="INSTITUTION",
            )
            m_hod = await _provision_active_member(
                seed_a,
                tenant_id=tenant_a_id,
                user_id=hod_uid,
                role_key="department_head",
                scope_type="DEPARTMENT",
                scope_id=dept_a_cse,
            )
            m_fac = await _provision_active_member(
                seed_a,
                tenant_id=tenant_a_id,
                user_id=fac_uid,
                role_key="faculty",
                scope_type="DEPARTMENT",
                scope_id=dept_a_cse,
            )
            m_stu = await _provision_active_member(
                seed_a,
                tenant_id=tenant_a_id,
                user_id=stu_uid,
                role_key="student",
                scope_type="SELF",
                scope_id=stu_uid,
            )
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_b_id, tenant_slug="beta-acad", source="seed")
        ) as seed_b:
            m_admb = await _provision_active_member(
                seed_b,
                tenant_id=tenant_b_id,
                user_id=adm_b_uid,
                role_key="university_admin",
                scope_type="INSTITUTION",
            )

        await _select_context(registrar_a, reg_csrf, m_reg)
        await _select_context(hod_cse_a, hod_csrf, m_hod)
        await _select_context(faculty_cse_a, fac_csrf, m_fac)
        await _select_context(student_a, stu_csrf, m_stu)
        await _select_context(admin_b, adm_b_csrf, m_admb)

        # 2. Student cannot access staff academic endpoints (403)
        stu_years = await student_a.get("/api/v1/academics/years")
        assert stu_years.status_code == 403
        stu_progs = await student_a.get("/api/v1/academics/programs")
        assert stu_progs.status_code == 403

        # 3. Registrar A creates Academic Year + Term + ECE Program/Course
        y_res = await registrar_a.post(
            "/api/v1/academics/years",
            headers={"X-CSRF-Token": reg_csrf},
            json={
                "name": "Academic Year 2027-2028",
                "code": "AY-2027-28",
                "start_date": "2027-08-01",
                "end_date": "2028-05-31",
            },
        )
        assert y_res.status_code == 201
        year_a_id = y_res.json()["id"]

        # Overlapping academic year rejected (409)
        y_overlap = await registrar_a.post(
            "/api/v1/academics/years",
            headers={"X-CSRF-Token": reg_csrf},
            json={
                "name": "Overlapping Year",
                "code": "AY-2027-DUP",
                "start_date": "2028-01-01",
                "end_date": "2028-12-31",
            },
        )
        assert y_overlap.status_code == 409

        # Activate year
        y_act = await registrar_a.post(
            f"/api/v1/academics/years/{year_a_id}/status",
            headers={"X-CSRF-Token": reg_csrf},
            json={"status": "active"},
        )
        assert y_act.status_code == 200
        assert y_act.json()["status"] == "active"

        # Term outside year boundaries rejected (422)
        t_out = await registrar_a.post(
            "/api/v1/academics/terms",
            headers={"X-CSRF-Token": reg_csrf},
            json={
                "academic_year_id": year_a_id,
                "name": "Early Term",
                "code": "EARLY",
                "start_date": "2027-06-01",
                "end_date": "2027-09-01",
            },
        )
        assert t_out.status_code == 422

        # Valid Term created & activated
        t_res = await registrar_a.post(
            "/api/v1/academics/terms",
            headers={"X-CSRF-Token": reg_csrf},
            json={
                "academic_year_id": year_a_id,
                "name": "Semester 1 (Monsoon 2027)",
                "code": "SEM-1",
                "start_date": "2027-08-01",
                "end_date": "2027-12-15",
            },
        )
        assert t_res.status_code == 201
        term_a_id = t_res.json()["id"]

        t_act = await registrar_a.post(
            f"/api/v1/academics/terms/{term_a_id}/status",
            headers={"X-CSRF-Token": reg_csrf},
            json={"status": "active"},
        )
        assert t_act.status_code == 200

        # Cannot archive academic year while active term exists (409)
        y_arch_blocked = await registrar_a.post(
            f"/api/v1/academics/years/{year_a_id}/status",
            headers={"X-CSRF-Token": reg_csrf},
            json={"status": "archived"},
        )
        assert y_arch_blocked.status_code == 409

        # Registrar creates an ECE program (sibling department to HOD CSE)
        ece_prog_res = await registrar_a.post(
            "/api/v1/academics/programs",
            headers={"X-CSRF-Token": reg_csrf},
            json={
                "department_id": str(dept_a_ece),
                "name": "B.Tech Electronics",
                "code": "BTECH-ECE",
                "degree_type": "undergraduate",
                "duration_semesters": 8,
                "status": "active",
            },
        )
        assert ece_prog_res.status_code == 201
        ece_prog_id = ece_prog_res.json()["id"]

        # 4. Department Head (CSE) scope checks
        # Can read academic calendar
        hod_years = await hod_cse_a.get("/api/v1/academics/years")
        assert hod_years.status_code == 200
        assert hod_years.json()["total"] == 1

        # Denied managing Academic Years / Terms
        hod_year_deny = await hod_cse_a.post(
            "/api/v1/academics/years",
            headers={"X-CSRF-Token": hod_csrf},
            json={
                "name": "Unauthorized Year",
                "code": "AY-NOPE",
                "start_date": "2029-08-01",
                "end_date": "2030-05-31",
            },
        )
        assert hod_year_deny.status_code == 403

        # Denied creating program in sibling ECE department
        hod_ece_deny = await hod_cse_a.post(
            "/api/v1/academics/programs",
            headers={"X-CSRF-Token": hod_csrf},
            json={
                "department_id": str(dept_a_ece),
                "name": "Rogue ECE Program",
                "code": "ECE-ROGUE",
                "degree_type": "undergraduate",
                "duration_semesters": 8,
            },
        )
        assert hod_ece_deny.status_code == 403

        # Denied updating/archiving sibling ECE program
        hod_ece_patch = await hod_cse_a.patch(
            f"/api/v1/academics/programs/{ece_prog_id}",
            headers={"X-CSRF-Token": hod_csrf},
            json={"name": "Hijacked ECE"},
        )
        assert hod_ece_patch.status_code == 403

        # Allowed creating & updating CSE Program, Course, and Curriculum
        cse_prog_res = await hod_cse_a.post(
            "/api/v1/academics/programs",
            headers={"X-CSRF-Token": hod_csrf},
            json={
                "department_id": str(dept_a_cse),
                "name": "B.Tech Computer Science",
                "code": "BTECH-CSE",
                "degree_type": "undergraduate",
                "duration_semesters": 8,
                "status": "active",
            },
        )
        assert cse_prog_res.status_code == 201
        cse_prog_id = cse_prog_res.json()["id"]

        # HOD list_programs sees only CSE (1 program), Registrar sees both (2 programs)
        hod_progs = await hod_cse_a.get("/api/v1/academics/programs")
        assert hod_progs.status_code == 200
        assert [p["code"] for p in hod_progs.json()["items"]] == ["BTECH-CSE"]

        reg_progs = await registrar_a.get("/api/v1/academics/programs")
        assert reg_progs.status_code == 200
        assert reg_progs.json()["total"] == 2

        cse_course_res = await hod_cse_a.post(
            "/api/v1/academics/courses",
            headers={"X-CSRF-Token": hod_csrf},
            json={
                "department_id": str(dept_a_cse),
                "code": "CS101",
                "title": "Introduction to Computing",
                "credits": 4.0,
                "course_type": "core",
                "status": "active",
            },
        )
        assert cse_course_res.status_code == 201
        cse_course_id = cse_course_res.json()["id"]

        # Curriculum semester exceeding program.duration_semesters rejected (422)
        curr_bad_sem = await hod_cse_a.post(
            "/api/v1/academics/curricula",
            headers={"X-CSRF-Token": hod_csrf},
            json={
                "program_id": cse_prog_id,
                "course_id": cse_course_id,
                "semester_number": 9,
                "course_category": "core",
            },
        )
        assert curr_bad_sem.status_code == 422

        curr_res = await hod_cse_a.post(
            "/api/v1/academics/curricula",
            headers={"X-CSRF-Token": hod_csrf},
            json={
                "program_id": cse_prog_id,
                "course_id": cse_course_id,
                "curriculum_version": 1,
                "academic_year_id": year_a_id,
                "semester_number": 1,
                "course_category": "core",
                "is_mandatory": True,
            },
        )
        assert curr_res.status_code == 201
        curr_id = curr_res.json()["id"]

        # 5. Faculty (CSE) is strictly read-only
        fac_courses = await faculty_cse_a.get("/api/v1/academics/courses")
        assert fac_courses.status_code == 200
        assert fac_courses.json()["total"] == 1
        fac_create_deny = await faculty_cse_a.post(
            "/api/v1/academics/courses",
            headers={"X-CSRF-Token": fac_csrf},
            json={
                "department_id": str(dept_a_cse),
                "code": "CS199",
                "title": "Blocked",
                "credits": 3.0,
                "course_type": "elective",
            },
        )
        assert fac_create_deny.status_code == 403

        # 6. Tenant B Admin isolation via API + spoofed X-Tenant-ID rejected
        beta_progs = await admin_b.get("/api/v1/academics/programs")
        assert beta_progs.status_code == 200
        assert beta_progs.json()["total"] == 0

        beta_spoof = await admin_b.get(
            "/api/v1/academics/programs",
            headers={"X-Tenant-ID": str(tenant_a_id)},
        )
        assert beta_spoof.status_code == 403

        # Cross-tenant PATCH/DELETE against Tenant A fails with 404 (RLS hides rows)
        beta_patch_a = await admin_b.patch(
            f"/api/v1/academics/programs/{cse_prog_id}",
            headers={"X-CSRF-Token": adm_b_csrf},
            json={"name": "Cross-tenant tamper"},
        )
        assert beta_patch_a.status_code == 404

        beta_del_curr = await admin_b.delete(
            f"/api/v1/academics/curricula/{curr_id}",
            headers={"X-CSRF-Token": adm_b_csrf},
        )
        assert beta_del_curr.status_code == 404

        # Course archiving check: archive course -> stays in historical table
        arch_course = await hod_cse_a.post(
            f"/api/v1/academics/courses/{cse_course_id}/archive",
            headers={"X-CSRF-Token": hod_csrf},
        )
        assert arch_course.status_code == 200
        assert arch_course.json()["status"] == "archived"

    # 7. Direct PostgreSQL RLS, missing/invalid context, pooled reuse, grants, and composite FKs
    async with app_db.unscoped_session() as unscoped:
        for tname in ACADEMIC_TABLES:
            count = (await unscoped.execute(text(f"SELECT COUNT(*) FROM {tname}"))).scalar_one()
            assert count == 0, f"Unscoped session saw rows in {tname}"

        with pytest.raises(DBAPIError):
            await unscoped.execute(text("SET LOCAL app.current_tenant_id = 'invalid-uuid-value'"))
            await unscoped.execute(text("SELECT COUNT(*) FROM academic_years"))

    # Verify campusos_app cannot DELETE from courses/programs/years/terms (history preservation)
    with pytest.raises(ProgrammingError):
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a_id, tenant_slug="alpha-acad", source="test")
        ) as db_a:
            await db_a.execute(text("DELETE FROM courses"))

    # Pooled connection reuse: Tenant A sees rows -> Tenant B sees 0 -> unscoped sees 0
    async with app_db.tenant_session(
        TenantContext(tenant_id=tenant_a_id, tenant_slug="alpha-acad", source="test")
    ) as db_a:
        assert (await db_a.execute(text("SELECT COUNT(*) FROM courses"))).scalar_one() == 1
    async with app_db.tenant_session(
        TenantContext(tenant_id=tenant_b_id, tenant_slug="beta-acad", source="test")
    ) as db_b:
        assert (await db_b.execute(text("SELECT COUNT(*) FROM courses"))).scalar_one() == 0
    async with app_db.unscoped_session() as unscoped_after:
        assert (
            await unscoped_after.execute(text("SELECT COUNT(*) FROM courses"))
        ).scalar_one() == 0

    # Composite FK rejection at DB level: Tenant B cannot point to Tenant A's department
    with pytest.raises(IntegrityError):
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_b_id, tenant_slug="beta-acad", source="test")
        ) as db_b:
            await db_b.execute(
                text(
                    "INSERT INTO programs (id, tenant_id, department_id, name, code, "
                    "degree_type, duration_semesters, status) "
                    "VALUES (:pid, :tb, :dept_a, 'Cross Tenant Prog', 'XT-1', "
                    "'undergraduate', 8, 'draft')"
                ),
                {"pid": uuid.uuid4(), "tb": tenant_b_id, "dept_a": dept_a_cse},
            )

    # Composite FK rejection at DB level: Tenant B cannot point to Tenant A's program/course
    with pytest.raises(IntegrityError):
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_b_id, tenant_slug="beta-acad", source="test")
        ) as db_b:
            await db_b.execute(
                text(
                    "INSERT INTO program_curricula (id, tenant_id, program_id, course_id, "
                    "curriculum_version, semester_number, course_category) "
                    "VALUES (:cid, :tb, :prog_a, :course_a, 1, 1, 'core')"
                ),
                {
                    "cid": uuid.uuid4(),
                    "tb": tenant_b_id,
                    "prog_a": UUID(cse_prog_id),
                    "course_a": UUID(cse_course_id),
                },
            )

    # 8. Verify append-only authz_audit_events captured academic mutations and denied attempts
    async with app_db.tenant_session(
        TenantContext(tenant_id=tenant_a_id, tenant_slug="alpha-acad", source="verify")
    ) as verify_a:
        actions = (
            await verify_a.execute(
                text(
                    "SELECT action, outcome FROM authz_audit_events "
                    "WHERE tenant_id = :ta ORDER BY occurred_at ASC"
                ),
                {"ta": tenant_a_id},
            )
        ).all()
        action_pairs = {(a, o) for a, o in actions}
        assert ("academic.year.created", "success") in action_pairs
        assert ("academic.year.activated", "success") in action_pairs
        assert ("academic.term.created", "success") in action_pairs
        assert ("academic.program.created", "success") in action_pairs
        assert ("academic.course.created", "success") in action_pairs
        assert ("academic.course.archived", "success") in action_pairs
        assert ("academic.curriculum.created", "success") in action_pairs
        assert ("authz.denied", "denied") in action_pairs
