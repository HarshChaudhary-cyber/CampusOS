"""Live PostgreSQL & API security suite for CAMPUSOS-020 (Student Services & Support)."""

import asyncio
import os
import subprocess
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.config import Settings
from app.core.security import Argon2PasswordService
from app.core.tenancy import TenantContext
from app.database.disposable_guard import verify_disposable_connection_pair
from app.database.session import DatabaseManager
from app.main import create_app

pytestmark = pytest.mark.postgres

BACKEND_ROOT = Path(__file__).resolve().parents[1]
TEST_SECRET = "campusos-test-ssvc-secret-key-minimum-32bytes"

SSVC_TABLES = (
    "student_service_counters",
    "student_service_categories",
    "student_service_requests",
    "student_service_messages",
    "student_service_assignments",
    "student_service_status_history",
    "student_service_audit_events",
)


def _require_live_postgres_settings() -> tuple[str, str]:
    runtime_url = os.environ.get("TEST_DATABASE_URL")
    migration_url = os.environ.get("TEST_MIGRATION_DATABASE_URL")
    if not runtime_url or not migration_url:
        pytest.fail(
            "Live PostgreSQL Student Services tests require "
            "TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL."
        )
    return runtime_url, migration_url


def _run_alembic(migration_url: str, *args: str) -> None:
    env = os.environ.copy()
    env["APP_ENV"] = "test"
    env["TEST_MIGRATION_DATABASE_URL"] = migration_url
    res = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(BACKEND_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise AssertionError(
            f"alembic {' '.join(args)} failed ({res.returncode}):\n{res.stdout}\n{res.stderr}"
        )


def _extract_pg_err(exc: BaseException) -> tuple[str, str, str]:
    orig = getattr(exc, "orig", exc)
    cause = getattr(orig, "__cause__", None)
    constraint = getattr(cause, "constraint_name", None) or getattr(orig, "constraint_name", None)
    sqlstate = getattr(cause, "sqlstate", None) or getattr(orig, "sqlstate", None)
    return str(sqlstate or ""), str(constraint or ""), str(orig)


async def _truncate_all(mig_db: DatabaseManager) -> None:
    async with mig_db.unscoped_session() as s:
        await s.execute(
            text(
                "TRUNCATE TABLE "
                "student_service_audit_events, student_service_status_history, "
                "student_service_assignments, student_service_messages, "
                "student_service_requests, student_service_categories, "
                "student_service_counters, facility_audit_events, "
                "facility_maintenance_history, facility_maintenance_requests, "
                "facility_assets, facility_rooms, facility_floors, facility_buildings, "
                "facility_campuses, facility_counters, hr_audit_events, "
                "employee_employment_history, faculty_profiles, employees, "
                "hr_employee_number_counters, finance_audit_events, fee_receipts, "
                "fee_payment_allocations, fee_payments, fee_invoice_adjustments, "
                "fee_invoice_items, fee_invoices, student_fee_assignments, "
                "fee_structures, fee_categories, finance_counters, finance_policies, "
                "examination_audit_events, examination_results, examination_marks, "
                "examination_seating, examination_candidates, examination_sessions, "
                "examination_assessment_components, examinations, examination_cycles, "
                "attendance_audit_events, attendance_records, attendance_sessions, "
                "timetable_sessions, timetables, academic_rooms, course_registrations, "
                "course_sections, course_offerings, student_academic_associations, "
                "students, student_number_counters, application_status_history, "
                "applications, applicants, admission_cycle_programs, admission_cycles, "
                "program_curricula, courses, programs, academic_terms, academic_years, "
                "authz_audit_events, membership_role_assignments, membership_invitations, "
                "institutional_memberships, departments, platform_role_assignments, "
                "auth_audit_events, user_sessions, user_credentials, users, "
                "tenant_settings, tenant_profiles, tenants CASCADE;"
            )
        )


@asynccontextmanager
async def _ssvc_env():
    runtime_url, migration_url = _require_live_postgres_settings()
    settings = Settings(
        APP_ENV="test",
        TEST_DATABASE_URL=runtime_url,
        TEST_MIGRATION_DATABASE_URL=migration_url,
        SESSION_SECRET=TEST_SECRET,
        SESSION_COOKIE_SECURE=False,
        DB_POOL_SIZE=8,
        DB_MAX_OVERFLOW=4,
        DB_STATEMENT_CACHE_SIZE=0,
        AUTH_RATE_LIMIT_MAX_ATTEMPTS=1000,
    )
    app_db = DatabaseManager(settings)
    mig_db = DatabaseManager(
        Settings(
            APP_ENV="test",
            TEST_DATABASE_URL=migration_url,
            TEST_MIGRATION_DATABASE_URL=None,
            DB_POOL_SIZE=4,
            DB_MAX_OVERFLOW=2,
        )
    )
    try:
        await verify_disposable_connection_pair(
            mig_db,
            app_db,
            migration_label="TEST_MIGRATION_DATABASE_URL",
            runtime_label="TEST_DATABASE_URL",
        )
        _run_alembic(migration_url, "upgrade", "head")
        await _truncate_all(mig_db)

        tenant_alpha = uuid.uuid4()
        tenant_beta = uuid.uuid4()
        dept_cs = uuid.uuid4()
        dept_me = uuid.uuid4()
        dept_beta = uuid.uuid4()
        prog_cs = uuid.uuid4()
        prog_me = uuid.uuid4()
        prog_beta = uuid.uuid4()

        hasher = Argon2PasswordService()
        pw_hash = hasher.hash_password("CorrectHorse!23")
        now = datetime.now(UTC)

        support_id = uuid.uuid4()
        admin_id = uuid.uuid4()
        hod_cs_id = uuid.uuid4()
        registrar_id = uuid.uuid4()
        faculty_id = uuid.uuid4()
        hr_id = uuid.uuid4()
        student_a_user_id = uuid.uuid4()
        student_b_user_id = uuid.uuid4()
        beta_support_id = uuid.uuid4()
        beta_student_user_id = uuid.uuid4()

        async with mig_db.unscoped_session() as s:
            await s.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'Alpha University', 'alpha-ssvc', 'IN', 'active'), "
                    "(:tb, 'Beta University', 'beta-ssvc', 'IN', 'active')"
                ),
                {"ta": tenant_alpha, "tb": tenant_beta},
            )
            for uid, email, name in (
                (support_id, "support@alpha.edu", "Support Alpha"),
                (admin_id, "admin@alpha.edu", "Admin Alpha"),
                (hod_cs_id, "hod.cs@alpha.edu", "HOD CS"),
                (registrar_id, "reg@alpha.edu", "Registrar Alpha"),
                (faculty_id, "faculty@alpha.edu", "Faculty Alpha"),
                (hr_id, "hr@alpha.edu", "HR Alpha"),
                (student_a_user_id, "student.a@alpha.edu", "Student A"),
                (student_b_user_id, "student.b@alpha.edu", "Student B"),
                (beta_support_id, "support@beta.edu", "Support Beta"),
                (beta_student_user_id, "student@beta.edu", "Student Beta"),
            ):
                await s.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:uid, :em, :fn, 'active', true)"
                    ),
                    {"uid": uid, "em": email, "fn": name},
                )
                await s.execute(
                    text(
                        "INSERT INTO user_credentials "
                        "(id, user_id, provider_type, password_hash, "
                        "password_updated_at, failed_attempts) "
                        "VALUES (:cid, :uid, 'local_password', :ph, :now, 0)"
                    ),
                    {"cid": uuid.uuid4(), "uid": uid, "ph": pw_hash, "now": now},
                )
            roles = {
                str(k): v for k, v in (await s.execute(text("SELECT key, id FROM roles"))).all()
            }

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-ssvc", source="ssvc-test")
        ) as sa:
            await sa.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:dcs, :ta, 'CS', 'Computer Science', 'active'), "
                    "(:dme, :ta, 'ME', 'Mechanical Engineering', 'active')"
                ),
                {"dcs": dept_cs, "dme": dept_me, "ta": tenant_alpha},
            )
            await sa.execute(
                text(
                    "INSERT INTO programs "
                    "(id, tenant_id, department_id, name, code, degree_type, "
                    "duration_semesters, status) VALUES "
                    "(:pcs, :ta, :dcs, 'B.Tech CSE', 'BTCSE', 'undergraduate', 8, 'active'), "
                    "(:pme, :ta, :dme, 'B.Tech ME', 'BTME', 'undergraduate', 8, 'active')"
                ),
                {
                    "pcs": prog_cs,
                    "pme": prog_me,
                    "ta": tenant_alpha,
                    "dcs": dept_cs,
                    "dme": dept_me,
                },
            )
            for uid, rk, stype, scid in (
                (support_id, "student_support_staff", "INSTITUTION", None),
                (admin_id, "university_admin", "INSTITUTION", None),
                (hod_cs_id, "department_head", "DEPARTMENT", dept_cs),
                (registrar_id, "registrar", "INSTITUTION", None),
                (faculty_id, "faculty", "DEPARTMENT", dept_cs),
                (hr_id, "hr_staff", "INSTITUTION", None),
                (student_a_user_id, "student", "SELF", student_a_user_id),
                (student_b_user_id, "student", "SELF", student_b_user_id),
            ):
                mid = uuid.uuid4()
                await sa.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :ta, :uid, 'active', :now, :now)"
                    ),
                    {"mid": mid, "ta": tenant_alpha, "uid": uid, "now": now},
                )
                await sa.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:aid, :ta, :mid, :rid, :st, :sid)"
                    ),
                    {
                        "aid": uuid.uuid4(),
                        "ta": tenant_alpha,
                        "mid": mid,
                        "rid": roles[rk],
                        "st": stype,
                        "sid": scid,
                    },
                )

            year_a = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO academic_years "
                    "(id, tenant_id, name, code, start_date, end_date, status) "
                    "VALUES (:yid, :ta, '2026-27', 'AY2026', '2026-07-01', '2027-06-30', 'active')"
                ),
                {"yid": year_a, "ta": tenant_alpha},
            )
            cyc_a = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO admission_cycles "
                    "(id, tenant_id, name, code, academic_year_id, "
                    "start_date, end_date, application_open_date, application_close_date, status) "
                    "VALUES (:cid, :ta, 'Intake 2026', 'INT26A', :y, "
                    "'2026-01-01', '2026-12-31', '2026-01-01', '2026-12-31', 'open')"
                ),
                {"cid": cyc_a, "ta": tenant_alpha, "y": year_a},
            )
            for pid in (prog_cs, prog_me):
                await sa.execute(
                    text(
                        "INSERT INTO admission_cycle_programs "
                        "(id, tenant_id, cycle_id, program_id) "
                        "VALUES (:id, :ta, :cid, :pid)"
                    ),
                    {"id": uuid.uuid4(), "ta": tenant_alpha, "cid": cyc_a, "pid": pid},
                )

            student_a_id = uuid.uuid4()
            student_b_id = uuid.uuid4()
            for idx, (stid, uid, snum, fname, em, did, pid) in enumerate(
                (
                    (
                        student_a_id,
                        student_a_user_id,
                        "STU-2026-001",
                        "Student A",
                        "student.a@alpha.edu",
                        dept_cs,
                        prog_cs,
                    ),
                    (
                        student_b_id,
                        student_b_user_id,
                        "STU-2026-002",
                        "Student B",
                        "student.b@alpha.edu",
                        dept_me,
                        prog_me,
                    ),
                ),
                start=1,
            ):
                aplt_id = uuid.uuid4()
                appl_id = uuid.uuid4()
                await sa.execute(
                    text(
                        "INSERT INTO applicants "
                        "(id, tenant_id, full_name, normalized_email, status) "
                        "VALUES (:id, :ta, :fn, :em, 'active')"
                    ),
                    {"id": aplt_id, "ta": tenant_alpha, "fn": fname, "em": em},
                )
                await sa.execute(
                    text(
                        "INSERT INTO applications "
                        "(id, tenant_id, application_number, cycle_id, "
                        "applicant_id, program_id, status) VALUES "
                        "(:id, :ta, :ano, :cid, :aplt, :pid, 'approved')"
                    ),
                    {
                        "id": appl_id,
                        "ta": tenant_alpha,
                        "ano": f"ADM-A-{idx}",
                        "cid": cyc_a,
                        "aplt": aplt_id,
                        "pid": pid,
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO students (id, tenant_id, student_number, "
                        "admission_application_id, applicant_id, user_id, preferred_name, "
                        "institutional_email, status, enrolled_at) VALUES "
                        "(:sid, :ta, :snum, :appl, :aplt, :uid, :fn, :em, 'enrolled', :now)"
                    ),
                    {
                        "sid": stid,
                        "ta": tenant_alpha,
                        "snum": snum,
                        "appl": appl_id,
                        "aplt": aplt_id,
                        "uid": uid,
                        "fn": fname,
                        "em": em,
                        "now": now,
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO student_academic_associations "
                        "(id, tenant_id, student_id, department_id, program_id, academic_year_id, "
                        "cohort_label, academic_status, is_primary, effective_from) VALUES "
                        "(:id, :ta, :sid, :did, :pid, :y, "
                        "'2026-2030', 'active', true, '2026-07-01')"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ta": tenant_alpha,
                        "sid": stid,
                        "did": did,
                        "pid": pid,
                        "y": year_a,
                    },
                )

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_beta, tenant_slug="beta-ssvc", source="ssvc-test")
        ) as sb:
            await sb.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) "
                    "VALUES (:db, :tb, 'BETA-GEN', 'Beta General', 'active')"
                ),
                {"db": dept_beta, "tb": tenant_beta},
            )
            await sb.execute(
                text(
                    "INSERT INTO programs "
                    "(id, tenant_id, department_id, name, code, degree_type, "
                    "duration_semesters, status) VALUES "
                    "(:pb, :tb, :db, 'B.Tech Beta', 'BTB', 'undergraduate', 8, 'active')"
                ),
                {"pb": prog_beta, "tb": tenant_beta, "db": dept_beta},
            )
            for uid, rk, stype, scid in (
                (beta_support_id, "student_support_staff", "INSTITUTION", None),
                (beta_student_user_id, "student", "SELF", beta_student_user_id),
            ):
                mid = uuid.uuid4()
                await sb.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :tb, :uid, 'active', :now, :now)"
                    ),
                    {"mid": mid, "tb": tenant_beta, "uid": uid, "now": now},
                )
                await sb.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:aid, :tb, :mid, :rid, :st, :sid)"
                    ),
                    {
                        "aid": uuid.uuid4(),
                        "tb": tenant_beta,
                        "mid": mid,
                        "rid": roles[rk],
                        "st": stype,
                        "sid": scid,
                    },
                )
            year_b = uuid.uuid4()
            await sb.execute(
                text(
                    "INSERT INTO academic_years "
                    "(id, tenant_id, name, code, start_date, end_date, status) "
                    "VALUES (:yid, :tb, '2026-27', 'AY2026B', '2026-07-01', '2027-06-30', 'active')"
                ),
                {"yid": year_b, "tb": tenant_beta},
            )
            cyc_b = uuid.uuid4()
            await sb.execute(
                text(
                    "INSERT INTO admission_cycles "
                    "(id, tenant_id, name, code, academic_year_id, "
                    "start_date, end_date, application_open_date, application_close_date, status) "
                    "VALUES (:cid, :tb, 'Beta Intake', 'INT26B', :y, "
                    "'2026-01-01', '2026-12-31', '2026-01-01', '2026-12-31', 'open')"
                ),
                {"cid": cyc_b, "tb": tenant_beta, "y": year_b},
            )
            await sb.execute(
                text(
                    "INSERT INTO admission_cycle_programs "
                    "(id, tenant_id, cycle_id, program_id) VALUES (:id, :tb, :cid, :pid)"
                ),
                {"id": uuid.uuid4(), "tb": tenant_beta, "cid": cyc_b, "pid": prog_beta},
            )
            aplt_b = uuid.uuid4()
            appl_b = uuid.uuid4()
            await sb.execute(
                text(
                    "INSERT INTO applicants "
                    "(id, tenant_id, full_name, normalized_email, status) "
                    "VALUES (:id, :tb, 'Student Beta', 'student@beta.edu', 'active')"
                ),
                {"id": aplt_b, "tb": tenant_beta},
            )
            await sb.execute(
                text(
                    "INSERT INTO applications "
                    "(id, tenant_id, application_number, cycle_id, "
                    "applicant_id, program_id, status) VALUES "
                    "(:id, :tb, 'ADM-B-1', :cid, :aplt, :pid, 'approved')"
                ),
                {"id": appl_b, "tb": tenant_beta, "cid": cyc_b, "aplt": aplt_b, "pid": prog_beta},
            )
            student_beta_id = uuid.uuid4()
            await sb.execute(
                text(
                    "INSERT INTO students (id, tenant_id, student_number, "
                    "admission_application_id, applicant_id, user_id, preferred_name, "
                    "institutional_email, status, enrolled_at) VALUES "
                    "(:sid, :tb, 'BETA-001', :appl, :aplt, :uid, 'Student Beta', "
                    "'student@beta.edu', 'enrolled', :now)"
                ),
                {
                    "sid": student_beta_id,
                    "tb": tenant_beta,
                    "appl": appl_b,
                    "aplt": aplt_b,
                    "uid": beta_student_user_id,
                    "now": now,
                },
            )
            await sb.execute(
                text(
                    "INSERT INTO student_academic_associations "
                    "(id, tenant_id, student_id, department_id, program_id, academic_year_id, "
                    "cohort_label, academic_status, is_primary, effective_from) VALUES "
                    "(:id, :tb, :sid, :db, :pb, :y, '2026-2030', 'active', true, '2026-07-01')"
                ),
                {
                    "id": uuid.uuid4(),
                    "tb": tenant_beta,
                    "sid": student_beta_id,
                    "db": dept_beta,
                    "pb": prog_beta,
                    "y": year_b,
                },
            )

        app = create_app(settings)
        app.state.db_manager = app_db
        yield {
            "app": app,
            "app_db": app_db,
            "mig_db": mig_db,
            "migration_url": migration_url,
            "tenant_alpha": tenant_alpha,
            "tenant_beta": tenant_beta,
            "dept_cs": dept_cs,
            "dept_me": dept_me,
            "dept_beta": dept_beta,
            "support_id": support_id,
            "admin_id": admin_id,
            "hod_cs_id": hod_cs_id,
            "registrar_id": registrar_id,
            "faculty_id": faculty_id,
            "hr_id": hr_id,
            "student_a_user_id": student_a_user_id,
            "student_a_id": student_a_id,
            "student_b_user_id": student_b_user_id,
            "student_b_id": student_b_id,
            "beta_support_id": beta_support_id,
            "beta_student_user_id": beta_student_user_id,
            "student_beta_id": student_beta_id,
        }
    finally:
        await app_db.dispose()
        await mig_db.dispose()


async def _login_client(app: object, *, email: str, tenant_id: UUID) -> AsyncClient:
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")  # type: ignore[arg-type]
    r = await client.post(
        "/api/v1/auth/login", json={"email": email, "password": "CorrectHorse!23"}
    )
    assert r.status_code == 200, r.text
    csrf = r.cookies.get("campusos_csrf")
    if csrf:
        client.headers["X-CSRF-Token"] = csrf
    m = await client.get("/api/v1/memberships")
    assert m.status_code == 200, m.text
    match = next(x for x in m.json()["items"] if x["tenant_id"] == str(tenant_id))
    sel = await client.post(
        "/api/v1/memberships/select-context",
        json={"membership_id": match["membership_id"]},
    )
    assert sel.status_code == 200, sel.text
    new_csrf = sel.cookies.get("campusos_csrf")
    if new_csrf:
        client.headers["X-CSRF-Token"] = new_csrf
    return client


@pytest.mark.asyncio
async def test_ssvc_rls_grants_and_migration_roundtrip() -> None:
    async with _ssvc_env() as env:
        mig_db: DatabaseManager = env["mig_db"]
        app_db: DatabaseManager = env["app_db"]
        migration_url: str = env["migration_url"]

        async with mig_db.unscoped_session() as s:
            role_row = (
                await s.execute(
                    text(
                        "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'campusos_app'"
                    )
                )
            ).one()
            assert role_row.rolsuper is False
            assert role_row.rolbypassrls is False

            for tbl in SSVC_TABLES:
                rls = (
                    await s.execute(
                        text(
                            "SELECT c.relrowsecurity, c.relforcerowsecurity, "
                            "pg_get_userbyid(c.relowner) AS owner_name "
                            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                            "WHERE n.nspname = 'public' AND c.relname = :tbl"
                        ),
                        {"tbl": tbl},
                    )
                ).one()
                assert rls.relrowsecurity is True
                assert rls.relforcerowsecurity is True
                assert rls.owner_name != "campusos_app"

                del_priv = (
                    await s.execute(
                        text("SELECT has_table_privilege('campusos_app', :tbl, 'DELETE')"),
                        {"tbl": tbl},
                    )
                ).scalar_one()
                assert del_priv is False

        # Verify app role without tenant fails closed (returns 0 rows)
        async with app_db.unscoped_session() as us:
            cnt = (
                await us.execute(text("SELECT COUNT(*) FROM student_service_requests"))
            ).scalar_one()
            assert cnt == 0

        # Alembic 0029 -> 0028 -> head roundtrip
        _run_alembic(migration_url, "downgrade", "20261227_0028")
        async with mig_db.unscoped_session() as s:
            for tbl in SSVC_TABLES:
                exists = (
                    await s.execute(
                        text(
                            "SELECT EXISTS (SELECT 1 FROM pg_tables "
                            "WHERE schemaname='public' AND tablename=:t)"
                        ),
                        {"t": tbl},
                    )
                ).scalar_one()
                assert exists is False
        _run_alembic(migration_url, "upgrade", "head")


@pytest.mark.asyncio
async def test_ssvc_end_to_end_workflow_privacy_and_rbac() -> None:
    async with _ssvc_env() as env:
        app = env["app"]
        dept_cs = env["dept_cs"]
        dept_me = env["dept_me"]

        ta = env["tenant_alpha"]
        tb = env["tenant_beta"]

        support = await _login_client(app, email="support@alpha.edu", tenant_id=ta)
        hod_cs = await _login_client(app, email="hod.cs@alpha.edu", tenant_id=ta)
        registrar = await _login_client(app, email="reg@alpha.edu", tenant_id=ta)
        faculty = await _login_client(app, email="faculty@alpha.edu", tenant_id=ta)
        hr = await _login_client(app, email="hr@alpha.edu", tenant_id=ta)
        stu_a = await _login_client(app, email="student.a@alpha.edu", tenant_id=ta)
        stu_b = await _login_client(app, email="student.b@alpha.edu", tenant_id=ta)
        beta_sup = await _login_client(app, email="support@beta.edu", tenant_id=tb)
        beta_stu = await _login_client(app, email="student@beta.edu", tenant_id=tb)

        try:
            # Support configures CS-routed and Central categories
            c_cs_res = await support.post(
                "/api/v1/student-services/categories",
                json={
                    "code": "CS_ADVISING",
                    "name": "CS Academic Advising",
                    "department_id": str(dept_cs),
                    "default_priority": "normal",
                },
            )
            assert c_cs_res.status_code == 201, c_cs_res.text
            cat_cs_id = c_cs_res.json()["id"]

            c_me_res = await support.post(
                "/api/v1/student-services/categories",
                json={
                    "code": "ME_LAB",
                    "name": "ME Lab Clearance",
                    "department_id": str(dept_me),
                    "default_priority": "low",
                },
            )
            assert c_me_res.status_code == 201, c_me_res.text
            cat_me_id = c_me_res.json()["id"]

            c_cen_res = await support.post(
                "/api/v1/student-services/categories",
                json={
                    "code": "ID_CARD",
                    "name": "Campus ID Card",
                    "department_id": None,
                    "default_priority": "high",
                },
            )
            assert c_cen_res.status_code == 201, c_cen_res.text
            cat_cen_id = c_cen_res.json()["id"]

            # Student cannot manage categories or hit staff queue
            assert (
                await stu_a.post(
                    "/api/v1/student-services/categories",
                    json={"code": "BAD", "name": "Bad"},
                )
            ).status_code == 403
            assert (await stu_a.get("/api/v1/student-services/requests")).status_code == 403

            # Faculty can view categories only, HR is denied
            assert (await faculty.get("/api/v1/student-services/categories")).status_code == 200
            assert (await faculty.get("/api/v1/student-services/requests")).status_code == 403
            assert (await hr.get("/api/v1/student-services/categories")).status_code == 403
            assert (await hr.get("/api/v1/student-services/requests")).status_code == 403

            # Student A submits CS & Central requests; Student B submits ME request
            r_cs = await stu_a.post(
                "/api/v1/student-services/me/requests",
                json={
                    "category_id": cat_cs_id,
                    "subject": "Need CS elective prerequisite waiver",
                    "description": "Completed equivalent systems lab last summer.",
                    "priority": "high",
                },
            )
            assert r_cs.status_code == 201, r_cs.text
            req_cs_id = r_cs.json()["id"]
            assert r_cs.json()["request_number"].startswith("SSR-")

            r_me = await stu_b.post(
                "/api/v1/student-services/me/requests",
                json={
                    "category_id": cat_me_id,
                    "subject": "ME workshop locker key replacement",
                    "description": "Original workshop locker key broke during lab.",
                },
            )
            assert r_me.status_code == 201, r_me.text
            req_me_id = r_me.json()["id"]

            r_cen = await stu_a.post(
                "/api/v1/student-services/me/requests",
                json={
                    "category_id": cat_cen_id,
                    "subject": "Lost university student ID card",
                    "description": "Need replacement student smart ID card issued.",
                },
            )
            assert r_cen.status_code == 201, r_cen.text
            req_cen_id = r_cen.json()["id"]

            # Student A cannot set urgent priority
            assert (
                await stu_a.post(
                    "/api/v1/student-services/me/requests",
                    json={
                        "category_id": cat_cen_id,
                        "subject": "Attempt urgent",
                        "description": "Testing student priority cap validation.",
                        "priority": "urgent",
                    },
                )
            ).status_code == 422

            # Student isolation: Student B cannot inspect or modify Student A's request
            assert (
                await stu_b.get(f"/api/v1/student-services/me/requests/{req_cs_id}")
            ).status_code in (403, 404)
            assert (
                await stu_b.post(
                    f"/api/v1/student-services/me/requests/{req_cs_id}/withdraw",
                    json={"reason": "cross student"},
                )
            ).status_code in (403, 404)

            # HOD CS sees ONLY CS request in queue, cannot see ME or central requests
            hod_list = (await hod_cs.get("/api/v1/student-services/requests")).json()["items"]
            assert [it["id"] for it in hod_list] == [req_cs_id]
            assert (
                await hod_cs.get(f"/api/v1/student-services/requests/{req_me_id}")
            ).status_code == 403
            assert (
                await hod_cs.get(f"/api/v1/student-services/requests/{req_cen_id}")
            ).status_code == 403

            # Registrar has view + report, NOT internal notes, assign, manage, or respond
            assert (await registrar.get("/api/v1/student-services/requests")).status_code == 200
            assert (
                await registrar.get("/api/v1/student-services/reports/summary")
            ).status_code == 200
            assert (
                await registrar.post(
                    f"/api/v1/student-services/requests/{req_cs_id}/messages",
                    json={"visibility": "public", "body": "Trying response"},
                )
            ).status_code == 403

            # Assign CS request to HOD CS, post both internal_note and public reply
            assign_res = await support.post(
                f"/api/v1/student-services/requests/{req_cs_id}/assign",
                json={
                    "department_id": str(dept_cs),
                    "assigned_to_user_id": str(env["hod_cs_id"]),
                    "reason": "Route to CS HOD for prerequisite check",
                },
            )
            assert assign_res.status_code == 200, assign_res.text

            # Reject assigning ME request to HOD CS (scope mismatch)
            assert (
                await support.post(
                    f"/api/v1/student-services/requests/{req_me_id}/assign",
                    json={
                        "department_id": str(dept_me),
                        "assigned_to_user_id": str(env["hod_cs_id"]),
                        "reason": "Should fail department scope",
                    },
                )
            ).status_code in (400, 409)

            # Reject assigning HR user (no permission)
            assert (
                await support.post(
                    f"/api/v1/student-services/requests/{req_cs_id}/assign",
                    json={
                        "department_id": str(dept_cs),
                        "assigned_to_user_id": str(env["hr_id"]),
                        "reason": "Unauthorized staff assignee",
                    },
                )
            ).status_code in (400, 409)

            # Staff adds internal note + public reply + transitions lifecycle
            assert (
                await support.post(
                    f"/api/v1/student-services/requests/{req_cs_id}/messages",
                    json={
                        "visibility": "internal_note",
                        "body": "INTERNAL ONLY: Check transcript grade before waiving.",
                    },
                )
            ).status_code == 201
            assert (
                await support.post(
                    f"/api/v1/student-services/requests/{req_cs_id}/messages",
                    json={
                        "visibility": "public",
                        "body": "Please confirm course code CS-402.",
                    },
                )
            ).status_code == 201

            # Student detail MUST NOT leak internal_note
            stu_detail = (
                await stu_a.get(f"/api/v1/student-services/me/requests/{req_cs_id}")
            ).json()
            assert len(stu_detail["messages"]) == 1
            assert stu_detail["messages"][0]["visibility"] == "public"
            assert "INTERNAL ONLY" not in str(stu_detail)

            # Registrar detail strips internal notes because Registrar lacks permission
            reg_detail = (
                await registrar.get(f"/api/v1/student-services/requests/{req_cs_id}")
            ).json()
            assert all(m["visibility"] != "internal_note" for m in reg_detail["messages"])

            # Support detail sees both messages including internal note
            sup_detail = (
                await support.get(f"/api/v1/student-services/requests/{req_cs_id}")
            ).json()
            assert len(sup_detail["messages"]) == 2

            # Waiting for student -> student replies -> staff resolves -> student reopens -> closed
            t1 = await hod_cs.post(
                f"/api/v1/student-services/requests/{req_cs_id}/transition",
                json={
                    "target_status": "waiting_for_student",
                    "reason": "Need syllabus confirmation",
                },
            )
            assert t1.status_code == 200, t1.text

            rep = await stu_a.post(
                f"/api/v1/student-services/me/requests/{req_cs_id}/messages",
                json={"body": "Yes, CS-402 Distributed Systems."},
            )
            assert rep.status_code == 201, rep.text

            res = await support.post(
                f"/api/v1/student-services/requests/{req_cs_id}/transition",
                json={
                    "target_status": "resolved",
                    "priority": "urgent",
                    "resolution_summary": "Prerequisite waiver approved cleanly.",
                },
            )
            assert res.status_code == 200, res.text
            assert res.json()["status"] == "resolved"
            assert res.json()["priority"] == "urgent"

            reopen = await stu_a.post(
                f"/api/v1/student-services/me/requests/{req_cs_id}/reopen",
                json={"reason": "Portal still blocks registration."},
            )
            assert reopen.status_code == 200, reopen.text
            assert reopen.json()["reopen_count"] == 1
            assert reopen.json()["status"] == "in_progress"

            # Withdraw central request
            wd = await stu_a.post(
                f"/api/v1/student-services/me/requests/{req_cen_id}/withdraw",
                json={"reason": "Found my ID card in library"},
            )
            assert wd.status_code == 200, wd.text
            assert wd.json()["status"] == "withdrawn"

            # Deactivate category: existing request still readable & operable, new insert blocked
            deact = await support.patch(
                f"/api/v1/student-services/categories/{cat_cs_id}",
                json={"status": "inactive"},
            )
            assert deact.status_code == 200
            assert (
                await stu_a.get(f"/api/v1/student-services/me/requests/{req_cs_id}")
            ).status_code == 200
            assert (
                await stu_a.post(
                    "/api/v1/student-services/me/requests",
                    json={
                        "category_id": cat_cs_id,
                        "subject": "New on inactive",
                        "description": "Should be rejected cleanly.",
                    },
                )
            ).status_code == 409

            # Cross-tenant isolation: Beta cannot see Alpha categories or requests
            assert (await beta_stu.get("/api/v1/student-services/categories")).json()["items"] == []
            assert (await beta_sup.get("/api/v1/student-services/requests")).json()["items"] == []
            assert (
                await beta_sup.get(f"/api/v1/student-services/requests/{req_cs_id}")
            ).status_code == 404
        finally:
            for c in (
                support,
                hod_cs,
                registrar,
                faculty,
                hr,
                stu_a,
                stu_b,
                beta_sup,
                beta_stu,
            ):
                await c.aclose()


@pytest.mark.asyncio
async def test_ssvc_direct_sql_invariants_and_concurrency() -> None:
    async with _ssvc_env() as env:
        app_db: DatabaseManager = env["app_db"]
        ta: UUID = env["tenant_alpha"]
        tb: UUID = env["tenant_beta"]
        dept_cs: UUID = env["dept_cs"]
        dept_me: UUID = env["dept_me"]
        support_id: UUID = env["support_id"]
        hod_cs_id: UUID = env["hod_cs_id"]
        hr_id: UUID = env["hr_id"]
        stu_a_id: UUID = env["student_a_id"]
        stu_a_uid: UUID = env["student_a_user_id"]

        ctx_a = TenantContext(tenant_id=ta, tenant_slug="alpha-ssvc", source="direct-sql")

        async with app_db.tenant_session(ctx_a) as sa:
            inactive_cat_id = uuid.uuid4()
            active_cat_id = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO student_service_categories "
                    "(id, tenant_id, code, name, department_id, default_priority, status) VALUES "
                    "(:ic, :ta, 'OLD_CAT', 'Old Category', NULL, 'normal', 'inactive'), "
                    "(:ac, :ta, 'CS_HELP', 'CS Help', :dcs, 'normal', 'active')"
                ),
                {"ic": inactive_cat_id, "ac": active_cat_id, "ta": ta, "dcs": dept_cs},
            )

            # 1. Direct SQL insert into inactive category rejected
            with pytest.raises(DBAPIError) as exc1:
                async with sa.begin_nested():
                    req_bad = uuid.uuid4()
                    await sa.execute(
                        text(
                            "INSERT INTO student_service_requests "
                            "(id, tenant_id, request_number, category_id, student_id, "
                            "requester_user_id, subject, description) VALUES "
                            "(:rid, :ta, 'SSR-SQL-1', :ic, :sid, :uid, 'Bad', 'Inactive cat')"
                        ),
                        {
                            "rid": req_bad,
                            "ta": ta,
                            "ic": inactive_cat_id,
                            "sid": stu_a_id,
                            "uid": stu_a_uid,
                        },
                    )
            assert "STUDENT_SERVICE_CATEGORY_INACTIVE" in _extract_pg_err(exc1.value)[2]

            # 2. Student cannot self-assign on direct SQL insert
            with pytest.raises(DBAPIError) as exc2:
                async with sa.begin_nested():
                    await sa.execute(
                        text(
                            "INSERT INTO student_service_requests "
                            "(id, tenant_id, request_number, category_id, student_id, "
                            "requester_user_id, assigned_to_user_id, subject, description) "
                            "VALUES (:rid, :ta, 'SSR-SQL-2', :ac, :sid, :uid, :uid, "
                            "'Bad', 'Self assign')"
                        ),
                        {
                            "rid": uuid.uuid4(),
                            "ta": ta,
                            "ac": active_cat_id,
                            "sid": stu_a_id,
                            "uid": stu_a_uid,
                        },
                    )
            assert "STUDENT_SERVICE_INVALID_TRANSITION" in _extract_pg_err(exc2.value)[2]

            # 3. Bypassing deferred history or audit triggers fails on COMMIT
            # Test valid paired insert first
            req_id = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO student_service_requests "
                    "(id, tenant_id, request_number, category_id, student_id, "
                    "requester_user_id, department_id, subject, description, status) VALUES "
                    "(:rid, :ta, 'SSR-SQL-3', :ac, :sid, :uid, :dcs, "
                    "'Valid SQL req', 'Testing triggers', 'submitted')"
                ),
                {
                    "rid": req_id,
                    "ta": ta,
                    "ac": active_cat_id,
                    "sid": stu_a_id,
                    "uid": stu_a_uid,
                    "dcs": dept_cs,
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO student_service_status_history "
                    "(id, tenant_id, request_id, from_status, to_status, actor_user_id) "
                    "VALUES (:hid, :ta, :rid, NULL, 'submitted', :uid)"
                ),
                {"hid": uuid.uuid4(), "ta": ta, "rid": req_id, "uid": stu_a_uid},
            )
            await sa.execute(
                text(
                    "INSERT INTO student_service_audit_events "
                    "(id, tenant_id, entity_type, entity_id, actor_user_id, action) "
                    "VALUES (:eid, :ta, 'request', :rid, :uid, 'created')"
                ),
                {"eid": uuid.uuid4(), "ta": ta, "rid": req_id, "uid": stu_a_uid},
            )

            # 4. Student cannot post internal_note directly in SQL
            with pytest.raises(DBAPIError) as exc4:
                async with sa.begin_nested():
                    await sa.execute(
                        text(
                            "INSERT INTO student_service_messages "
                            "(id, tenant_id, request_id, author_user_id, sender_role, "
                            "visibility, body) VALUES (:mid, :ta, :rid, :uid, 'student', "
                            "'internal_note', 'Hack note')"
                        ),
                        {"mid": uuid.uuid4(), "ta": ta, "rid": req_id, "uid": stu_a_uid},
                    )
            assert "STUDENT_SERVICE_INTERNAL_NOTE_FORBIDDEN" in _extract_pg_err(exc4.value)[2]

            # 5. Unauthorized staff user (HR) cannot be assigned at SQL level
            with pytest.raises(DBAPIError) as exc5:
                async with sa.begin_nested():
                    await sa.execute(
                        text(
                            "UPDATE student_service_requests SET assigned_to_user_id = :hr "
                            "WHERE id = :rid"
                        ),
                        {"hr": hr_id, "rid": req_id},
                    )
            assert "STUDENT_SERVICE_ASSIGNEE_PERMISSION_DENIED" in _extract_pg_err(exc5.value)[2]

            # 6. Out-of-scope CS HOD cannot be assigned when request department is ME
            with pytest.raises(DBAPIError) as exc6:
                async with sa.begin_nested():
                    await sa.execute(
                        text(
                            "UPDATE student_service_requests "
                            "SET department_id = :dme, assigned_to_user_id = :hod WHERE id = :rid"
                        ),
                        {"dme": dept_me, "hod": hod_cs_id, "rid": req_id},
                    )
            assert "STUDENT_SERVICE_ASSIGNEE_PERMISSION_DENIED" in _extract_pg_err(exc6.value)[2]

            # 7. Append-only history/audit/messages reject SQL UPDATE
            with pytest.raises(DBAPIError) as exc7:
                async with sa.begin_nested():
                    await sa.execute(
                        text(
                            "UPDATE student_service_audit_events SET action = 'tamper' "
                            "WHERE entity_id = :rid"
                        ),
                        {"rid": req_id},
                    )
            err7 = _extract_pg_err(exc7.value)[2]
            assert "permission denied" in err7 or "STUDENT_SERVICE_APPEND_ONLY" in err7

            # 8. Invalid transition closed <- submitted rejected
            with pytest.raises(DBAPIError) as exc8:
                async with sa.begin_nested():
                    await sa.execute(
                        text(
                            "UPDATE student_service_requests SET status = 'closed' WHERE id = :rid"
                        ),
                        {"rid": req_id},
                    )
            assert "STUDENT_SERVICE_INVALID_TRANSITION" in _extract_pg_err(exc8.value)[2]

        # 9. Cross-tenant FK check rejected
        with pytest.raises(DBAPIError):
            async with app_db.tenant_session(
                TenantContext(tenant_id=tb, tenant_slug="beta-ssvc", source="direct-sql")
            ) as sb:
                await sb.execute(
                    text(
                        "INSERT INTO student_service_requests "
                        "(id, tenant_id, request_number, category_id, student_id, "
                        "requester_user_id, subject, description) VALUES "
                        "(:rid, :tb, 'BETA-BAD', :ac, :sid, :uid, 'Cross tenant', 'Should fail FK')"
                    ),
                    {
                        "rid": uuid.uuid4(),
                        "tb": tb,
                        "ac": active_cat_id,
                        "sid": stu_a_id,
                        "uid": stu_a_uid,
                    },
                )

        # 10. Bypassing deferred audit pairing rejects COMMIT
        with pytest.raises(DBAPIError) as exc_bypass:
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text("UPDATE student_service_requests SET status = 'triaged' WHERE id = :rid"),
                    {"rid": req_id},
                )
        assert (
            "STUDENT_SERVICE_HISTORY_REQUIRED" in _extract_pg_err(exc_bypass.value)[2]
            or "STUDENT_SERVICE_AUDIT_REQUIRED" in _extract_pg_err(exc_bypass.value)[2]
        )

        # 11. Concurrency: role revocation vs concurrent assignment respects FOR SHARE OF mra lock
        async def _revoke_support() -> None:
            async with app_db.tenant_session(ctx_a) as s1:
                await s1.execute(
                    text(
                        "UPDATE institutional_memberships SET status = 'revoked' "
                        "WHERE tenant_id = :ta AND user_id = :sup"
                    ),
                    {"ta": ta, "sup": support_id},
                )

        async def _assign_support() -> str:
            try:
                async with app_db.tenant_session(ctx_a) as s2:
                    await s2.execute(
                        text(
                            "UPDATE student_service_requests "
                            "SET assigned_to_user_id = :sup, assigned_at = now() "
                            "WHERE id = :rid"
                        ),
                        {"sup": support_id, "rid": req_id},
                    )
                    await s2.execute(
                        text(
                            "INSERT INTO student_service_assignments "
                            "(id, tenant_id, request_id, event_type, to_assignee_user_id, "
                            "actor_user_id, reason) VALUES "
                            "(:aid, :ta, :rid, 'assigned', :sup, :sup, 'Concurrent test')"
                        ),
                        {"aid": uuid.uuid4(), "ta": ta, "rid": req_id, "sup": support_id},
                    )
                    await s2.execute(
                        text(
                            "INSERT INTO student_service_audit_events "
                            "(id, tenant_id, entity_type, entity_id, actor_user_id, action) "
                            "VALUES (:eid, :ta, 'request', :rid, :sup, 'assigned')"
                        ),
                        {"eid": uuid.uuid4(), "ta": ta, "rid": req_id, "sup": support_id},
                    )
                return "assigned"
            except DBAPIError as err:
                return _extract_pg_err(err)[2]

        rev_res, asg_res = await asyncio.gather(
            _revoke_support(), _assign_support(), return_exceptions=True
        )
        assert not isinstance(rev_res, Exception)
        # Depending on commit order, either assignment committed before revocation OR was blocked
        assert asg_res == "assigned" or "STUDENT_SERVICE_" in str(asg_res)
