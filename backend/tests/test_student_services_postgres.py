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

        # Alembic 0033 -> 0032 -> 0033 hardening roundtrip
        _run_alembic(migration_url, "downgrade", "20261228_0032")
        async with mig_db.unscoped_session() as s:
            aud_32 = (
                await s.execute(
                    text(
                        "SELECT prosrc FROM pg_proc "
                        "WHERE proname='campusos_verify_ssvc_request_audit'"
                    )
                )
            ).scalar_one()
            assert "OLD.status IS NOT DISTINCT FROM NEW.status\n" in aud_32
            assert "char_length(btrim(e.reason)) >= 3" in aud_32
        _run_alembic(migration_url, "upgrade", "20261228_0033")
        async with mig_db.unscoped_session() as s:
            aud_33 = (
                await s.execute(
                    text(
                        "SELECT prosrc FROM pg_proc "
                        "WHERE proname='campusos_verify_ssvc_request_audit'"
                    )
                )
            ).scalar_one()
            # In 0033 the priority-only OR e.reason IS NULL bypass is removed
            assert "OR e.reason IS NULL" not in aud_33

        # Alembic 0033 -> 0031 -> 0033 hardening roundtrip
        _run_alembic(migration_url, "downgrade", "20261228_0031")
        async with mig_db.unscoped_session() as s:
            has_opt_31 = (
                await s.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM pg_proc "
                        "WHERE proname='campusos_ssvc_jsonb_matches_opt_text')"
                    )
                )
            ).scalar_one()
            assert has_opt_31 is False
        _run_alembic(migration_url, "upgrade", "20261228_0033")
        async with mig_db.unscoped_session() as s:
            has_opt_33 = (
                await s.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM pg_proc "
                        "WHERE proname='campusos_ssvc_jsonb_matches_opt_text')"
                    )
                )
            ).scalar_one()
            assert has_opt_33 is True

        # Alembic 0033 -> 0030 -> 0033 hardening roundtrip
        _run_alembic(migration_url, "downgrade", "20261228_0030")
        async with mig_db.unscoped_session() as s:
            prosrc_30 = (
                await s.execute(
                    text(
                        "SELECT prosrc FROM pg_proc "
                        "WHERE proname='campusos_enforce_ssvc_request_rules'"
                    )
                )
            ).scalar_one()
            assert "source_assign_mra_id" not in prosrc_30
        _run_alembic(migration_url, "upgrade", "20261228_0033")
        async with mig_db.unscoped_session() as s:
            prosrc_33 = (
                await s.execute(
                    text(
                        "SELECT prosrc FROM pg_proc "
                        "WHERE proname='campusos_enforce_ssvc_request_rules'"
                    )
                )
            ).scalar_one()
            assert "source_assign_mra_id" in prosrc_33

        # Alembic 0033 -> 0029 -> 0033 hardening roundtrip
        _run_alembic(migration_url, "downgrade", "20261228_0029")
        async with mig_db.unscoped_session() as s:
            col_gone = (
                await s.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                        "WHERE table_schema='public' AND table_name='student_service_requests' "
                        "AND column_name='public_status_reason')"
                    )
                )
            ).scalar_one()
            assert col_gone is False
        _run_alembic(migration_url, "upgrade", "20261228_0033")
        async with mig_db.unscoped_session() as s:
            col_back = (
                await s.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                        "WHERE table_schema='public' AND table_name='student_service_requests' "
                        "AND column_name='public_status_reason')"
                    )
                )
            ).scalar_one()
            assert col_back is True

        # Alembic 0033 -> 0028 -> head full module roundtrip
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
                            "requester_user_id, created_by_user_id, updated_by_user_id, "
                            "subject, description) VALUES "
                            "(:rid, :ta, 'SSR-SQL-1', :ic, :sid, :uid, :uid, :uid, "
                            "'Bad', 'Inactive cat')"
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
                            "requester_user_id, created_by_user_id, updated_by_user_id, "
                            "assigned_to_user_id, subject, description) "
                            "VALUES (:rid, :ta, 'SSR-SQL-2', :ac, :sid, :uid, :uid, :uid, :uid, "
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

            # 3. Valid paired insert with created_by/updated_by & strict xid8 rows
            req_id = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO student_service_requests "
                    "(id, tenant_id, request_number, category_id, student_id, "
                    "requester_user_id, created_by_user_id, updated_by_user_id, "
                    "department_id, subject, description, status) VALUES "
                    "(:rid, :ta, 'SSR-SQL-3', :ac, :sid, :uid, :uid, :uid, :dcs, "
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
                    "(id, tenant_id, request_id, from_status, to_status, actor_user_id, "
                    "reason, public_reason) VALUES "
                    "(:hid, :ta, :rid, NULL, 'submitted', :uid, "
                    "'Submitted by student', 'Submitted by student')"
                ),
                {"hid": uuid.uuid4(), "ta": ta, "rid": req_id, "uid": stu_a_uid},
            )
            await sa.execute(
                text(
                    "INSERT INTO student_service_audit_events "
                    "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                    "new_value_json) VALUES (:eid, :ta, 'request', :rid, :uid, "
                    "'request_submitted', CAST(:nv AS jsonb))"
                ),
                {
                    "eid": uuid.uuid4(),
                    "ta": ta,
                    "rid": req_id,
                    "uid": stu_a_uid,
                    "nv": (
                        '{"request_number": "SSR-SQL-3", "priority": "normal", '
                        '"status": "submitted", "status_reason": null, '
                        '"public_status_reason": null}'
                    ),
                },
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
                            "UPDATE student_service_requests "
                            "SET assigned_to_user_id = :hr, assigned_at = now(), "
                            "assigned_by_user_id = :sup, updated_by_user_id = :sup "
                            "WHERE id = :rid"
                        ),
                        {"hr": hr_id, "sup": support_id, "rid": req_id},
                    )
            assert "STUDENT_SERVICE_ASSIGNEE_PERMISSION_DENIED" in _extract_pg_err(exc5.value)[2]

            # 6. Out-of-scope CS HOD cannot be assigned when request department is ME
            with pytest.raises(DBAPIError) as exc6:
                async with sa.begin_nested():
                    await sa.execute(
                        text(
                            "UPDATE student_service_requests "
                            "SET department_id = :dme, assigned_to_user_id = :hod, "
                            "assigned_at = now(), assigned_by_user_id = :sup, "
                            "updated_by_user_id = :sup WHERE id = :rid"
                        ),
                        {"dme": dept_me, "hod": hod_cs_id, "sup": support_id, "rid": req_id},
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
                            "UPDATE student_service_requests "
                            "SET status = 'closed', updated_by_user_id = :sup, "
                            "closed_at = now(), closed_by_user_id = :sup WHERE id = :rid"
                        ),
                        {"sup": support_id, "rid": req_id},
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
                        "requester_user_id, created_by_user_id, updated_by_user_id, "
                        "subject, description) VALUES "
                        "(:rid, :tb, 'BETA-BAD', :ac, :sid, :uid, :uid, :uid, "
                        "'Cross tenant', 'Should fail FK')"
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
                    text(
                        "UPDATE student_service_requests "
                        "SET status = 'triaged', updated_by_user_id = :sup WHERE id = :rid"
                    ),
                    {"sup": support_id, "rid": req_id},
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
                            "SET assigned_to_user_id = :sup, assigned_at = now(), "
                            "assigned_by_user_id = :sup, updated_by_user_id = :sup "
                            "WHERE id = :rid"
                        ),
                        {"sup": support_id, "rid": req_id},
                    )
                    await s2.execute(
                        text(
                            "INSERT INTO student_service_assignments "
                            "(id, tenant_id, request_id, event_type, "
                            "from_department_id, to_department_id, "
                            "from_assignee_user_id, to_assignee_user_id, "
                            "actor_user_id, reason) VALUES "
                            "(:aid, :ta, :rid, 'assigned', :dcs, :dcs, NULL, :sup, "
                            ":sup, 'Concurrent test')"
                        ),
                        {
                            "aid": uuid.uuid4(),
                            "ta": ta,
                            "rid": req_id,
                            "dcs": dept_cs,
                            "sup": support_id,
                        },
                    )
                    await s2.execute(
                        text(
                            "INSERT INTO student_service_audit_events "
                            "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                            "previous_value_json, new_value_json, reason) VALUES "
                            "(:eid, :ta, 'request', :rid, :sup, 'request_assigned', "
                            "CAST(:pv AS jsonb), CAST(:nv AS jsonb), 'Concurrent test')"
                        ),
                        {
                            "eid": uuid.uuid4(),
                            "ta": ta,
                            "rid": req_id,
                            "sup": support_id,
                            "pv": (
                                f'{{"department_id": "{dept_cs}", "assigned_to_user_id": null}}'
                            ),
                            "nv": (
                                f'{{"department_id": "{dept_cs}", '
                                f'"assigned_to_user_id": "{support_id}"}}'
                            ),
                        },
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


async def _wait_for_pg_lock(
    observer_db: DatabaseManager,
    ctx: TenantContext,
    backend_pid: int,
    worker_done: asyncio.Event,
    worker_res_box: list[str],
    timeout_s: float = 5.0,
):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while loop.time() < deadline:
        if worker_done.is_set():
            raise AssertionError(
                f"Worker backend pid={backend_pid} finished without waiting for PostgreSQL Lock "
                f"(result={worker_res_box})"
            )
        async with observer_db.tenant_session(ctx) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT a.wait_event_type, "
                        "EXISTS(SELECT 1 FROM pg_locks l WHERE l.pid = a.pid AND NOT l.granted) "
                        "FROM pg_stat_activity a "
                        "WHERE a.pid = :pid AND a.state = 'active'"
                    ),
                    {"pid": backend_pid},
                )
            ).one_or_none()
            if row is not None and (row[0] == "Lock" or bool(row[1])):
                return
        await asyncio.sleep(0.02)
    raise AssertionError(f"Timed out waiting for PostgreSQL backend pid={backend_pid} Lock")


@pytest.mark.asyncio
async def test_ssvc_020r_direct_sql_actor_authz_and_tampering_matrix() -> None:
    async with _ssvc_env() as env:
        app_db: DatabaseManager = env["app_db"]
        mig_db: DatabaseManager = env["mig_db"]
        ta: UUID = env["tenant_alpha"]
        dept_cs: UUID = env["dept_cs"]
        dept_me: UUID = env["dept_me"]
        support_id: UUID = env["support_id"]
        admin_id: UUID = env["admin_id"]
        hod_cs_id: UUID = env["hod_cs_id"]
        registrar_id: UUID = env["registrar_id"]
        faculty_id: UUID = env["faculty_id"]
        hr_id: UUID = env["hr_id"]
        beta_support_id: UUID = env["beta_support_id"]
        stu_a_id: UUID = env["student_a_id"]
        stu_a_uid: UUID = env["student_a_user_id"]
        stu_b_uid: UUID = env["student_b_user_id"]

        ctx_a = TenantContext(tenant_id=ta, tenant_slug="alpha-020r", source="sql-authz")

        async def _seed_sql_req(s, *, req_num: str, cat_id: UUID, dept_id: UUID | None) -> UUID:
            rid = uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO student_service_requests "
                    "(id, tenant_id, request_number, category_id, student_id, "
                    "requester_user_id, created_by_user_id, updated_by_user_id, "
                    "department_id, subject, description, status) VALUES "
                    "(:rid, :ta, :rn, :cid, :sid, :uid, :uid, :uid, :did, "
                    "'Authz test req', 'Testing strict DB actor authorization', 'submitted')"
                ),
                {
                    "rid": rid,
                    "ta": ta,
                    "rn": req_num,
                    "cid": cat_id,
                    "sid": stu_a_id,
                    "uid": stu_a_uid,
                    "did": dept_id,
                },
            )
            await s.execute(
                text(
                    "INSERT INTO student_service_status_history "
                    "(id, tenant_id, request_id, from_status, to_status, actor_user_id, "
                    "reason, public_reason) VALUES "
                    "(:hid, :ta, :rid, NULL, 'submitted', :uid, "
                    "'Submitted by student', 'Submitted by student')"
                ),
                {"hid": uuid.uuid4(), "ta": ta, "rid": rid, "uid": stu_a_uid},
            )
            await s.execute(
                text(
                    "INSERT INTO student_service_audit_events "
                    "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                    "new_value_json) VALUES (:eid, :ta, 'request', :rid, :uid, "
                    "'request_submitted', CAST(:nv AS jsonb))"
                ),
                {
                    "eid": uuid.uuid4(),
                    "ta": ta,
                    "rid": rid,
                    "uid": stu_a_uid,
                    "nv": (
                        f'{{"request_number": "{req_num}", "priority": "normal", '
                        '"status": "submitted", "status_reason": null, '
                        '"public_status_reason": null}'
                    ),
                },
            )
            return rid

        async with app_db.tenant_session(ctx_a) as sa:
            cat_cs = uuid.uuid4()
            cat_me = uuid.uuid4()
            cat_cen = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO student_service_categories "
                    "(id, tenant_id, code, name, department_id, default_priority, status) VALUES "
                    "(:ccs, :ta, 'SQL_CS', 'CS Cat', :dcs, 'normal', 'active'), "
                    "(:cme, :ta, 'SQL_ME', 'ME Cat', :dme, 'normal', 'active'), "
                    "(:ccn, :ta, 'SQL_CN', 'Central Cat', NULL, 'normal', 'active')"
                ),
                {
                    "ccs": cat_cs,
                    "cme": cat_me,
                    "ccn": cat_cen,
                    "ta": ta,
                    "dcs": dept_cs,
                    "dme": dept_me,
                },
            )
            req_cs = await _seed_sql_req(sa, req_num="SSR-020R-CS", cat_id=cat_cs, dept_id=dept_cs)
            req_me = await _seed_sql_req(sa, req_num="SSR-020R-ME", cat_id=cat_me, dept_id=dept_me)
            req_cen = await _seed_sql_req(sa, req_num="SSR-020R-CN", cat_id=cat_cen, dept_id=None)

            # Seed extra multi-role user: Registrar (INSTITUTION) + HOD (dept_me)
            # Verifies no privilege combination across unrelated role bindings.
            mixed_uid = uuid.uuid4()
            mixed_mem_id = uuid.uuid4()
            async with mig_db.unscoped_session() as sm:
                await sm.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:uid, 'mixed@alpha.edu', 'Mixed Scope User', 'active', true)"
                    ),
                    {"uid": mixed_uid},
                )
                r_rows = {
                    str(k): v
                    for k, v in (await sm.execute(text("SELECT key, id FROM roles"))).all()
                }
            await sa.execute(
                text(
                    "INSERT INTO institutional_memberships "
                    "(id, tenant_id, user_id, status, starts_at, approved_at) "
                    "VALUES (:mid, :ta, :uid, 'active', now(), now())"
                ),
                {"mid": mixed_mem_id, "ta": ta, "uid": mixed_uid},
            )
            await sa.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) VALUES "
                    "(:id1, :ta, :mid, :r_reg, 'INSTITUTION', NULL), "
                    "(:id2, :ta, :mid, :r_hod, 'DEPARTMENT', :dme)"
                ),
                {
                    "id1": uuid.uuid4(),
                    "id2": uuid.uuid4(),
                    "ta": ta,
                    "mid": mixed_mem_id,
                    "r_reg": r_rows["registrar"],
                    "r_hod": r_rows["department_head"],
                    "dme": dept_me,
                },
            )

            # 1-3: Authorized University Admin, Support Staff, and Matching HOD succeed
            for actor, rid_t, to_st in (
                (admin_id, req_cen, "triaged"),
                (support_id, req_me, "triaged"),
                (hod_cs_id, req_cs, "triaged"),
            ):
                async with sa.begin_nested():
                    await sa.execute(
                        text(
                            "UPDATE student_service_requests "
                            "SET status = :st, updated_by_user_id = :act WHERE id = :rid"
                        ),
                        {"st": to_st, "act": actor, "rid": rid_t},
                    )
                    await sa.execute(
                        text(
                            "INSERT INTO student_service_status_history "
                            "(id, tenant_id, request_id, from_status, to_status, actor_user_id) "
                            "VALUES (:hid, :ta, :rid, 'submitted', :st, :act)"
                        ),
                        {"hid": uuid.uuid4(), "ta": ta, "rid": rid_t, "st": to_st, "act": actor},
                    )
                    await sa.execute(
                        text(
                            "INSERT INTO student_service_audit_events "
                            "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                            "previous_value_json, new_value_json) VALUES "
                            "(:eid, :ta, 'request', :rid, :act, :actn, "
                            "CAST(:pv AS jsonb), CAST(:nv AS jsonb))"
                        ),
                        {
                            "eid": uuid.uuid4(),
                            "ta": ta,
                            "rid": rid_t,
                            "act": actor,
                            "actn": f"request_{to_st}",
                            "pv": (
                                '{"status": "submitted", "priority": "normal", '
                                '"status_reason": null, "public_status_reason": null}'
                            ),
                            "nv": (
                                f'{{"status": "{to_st}", "priority": "normal", '
                                '"status_reason": null, "public_status_reason": null}'
                            ),
                        },
                    )

            # 4-7 + multi-role: Wrong-dept HOD, Central HOD, Registrar, Faculty, HR, Mixed denied
            for bad_actor, target_req in (
                (hod_cs_id, req_me),
                (hod_cs_id, req_cen),
                (registrar_id, req_cs),
                (faculty_id, req_cs),
                (hr_id, req_cs),
                (mixed_uid, req_cs),
                (mixed_uid, req_cen),
                (stu_b_uid, req_cs),
            ):
                with pytest.raises(DBAPIError) as exc_d:
                    async with sa.begin_nested():
                        await sa.execute(
                            text(
                                "UPDATE student_service_requests "
                                "SET status = 'in_progress', updated_by_user_id = :act "
                                "WHERE id = :rid"
                            ),
                            {"act": bad_actor, "rid": target_req},
                        )
                assert "STUDENT_SERVICE_ACTOR_PERMISSION_DENIED" in _extract_pg_err(exc_d.value)[2]

            # 8: Student cannot perform staff-only transitions or priority changes
            for stu_bad_st in ("waiting_for_student", "resolved", "cancelled"):
                with pytest.raises(DBAPIError) as exc_s:
                    async with sa.begin_nested():
                        await sa.execute(
                            text(
                                "UPDATE student_service_requests "
                                "SET status = :st, updated_by_user_id = :uid, "
                                "resolution_summary = 'Self resolved attempt', "
                                "resolved_at = now(), resolved_by_user_id = :uid, "
                                "cancelled_at = now(), status_reason = 'self cancel' "
                                "WHERE id = :rid"
                            ),
                            {"st": stu_bad_st, "uid": stu_a_uid, "rid": req_cs},
                        )
                assert (
                    "STUDENT_SERVICE_INVALID_STUDENT_TRANSITION" in _extract_pg_err(exc_s.value)[2]
                )

            with pytest.raises(DBAPIError) as exc_sp:
                async with sa.begin_nested():
                    await sa.execute(
                        text(
                            "UPDATE student_service_requests "
                            "SET priority = 'urgent', updated_by_user_id = :uid WHERE id = :rid"
                        ),
                        {"uid": stu_a_uid, "rid": req_cs},
                    )
            assert "STUDENT_SERVICE_ACTOR_PERMISSION_DENIED" in _extract_pg_err(exc_sp.value)[2]

            # 9: Student legitimate owner withdrawal succeeds
            async with sa.begin_nested():
                await sa.execute(
                    text(
                        "UPDATE student_service_requests "
                        "SET status = 'withdrawn', withdrawn_at = now(), "
                        "status_reason = 'No longer needed', "
                        "public_status_reason = 'No longer needed', "
                        "updated_by_user_id = :uid WHERE id = :rid"
                    ),
                    {"uid": stu_a_uid, "rid": req_cen},
                )
                await sa.execute(
                    text(
                        "INSERT INTO student_service_status_history "
                        "(id, tenant_id, request_id, from_status, to_status, actor_user_id, "
                        "reason, public_reason) VALUES "
                        "(:hid, :ta, :rid, 'triaged', 'withdrawn', :uid, "
                        "'No longer needed', 'No longer needed')"
                    ),
                    {"hid": uuid.uuid4(), "ta": ta, "rid": req_cen, "uid": stu_a_uid},
                )
                await sa.execute(
                    text(
                        "INSERT INTO student_service_audit_events "
                        "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                        "previous_value_json, new_value_json, reason) VALUES "
                        "(:eid, :ta, 'request', :rid, :uid, 'request_withdrawn', "
                        "CAST(:pv AS jsonb), CAST(:nv AS jsonb), 'No longer needed')"
                    ),
                    {
                        "eid": uuid.uuid4(),
                        "ta": ta,
                        "rid": req_cen,
                        "uid": stu_a_uid,
                        "pv": (
                            '{"status": "triaged", "priority": "normal", '
                            '"status_reason": null, "public_status_reason": null}'
                        ),
                        "nv": (
                            '{"status": "withdrawn", "priority": "normal", '
                            '"status_reason": "No longer needed", '
                            '"public_status_reason": "No longer needed"}'
                        ),
                    },
                )

            # 10-12: Unauthorized department reassignment (even with assigned_to_user_id IS NULL)
            for dept_actor, src_req, dst_dept in (
                (registrar_id, req_cs, dept_me),
                (faculty_id, req_cs, dept_me),
                (hr_id, req_cs, dept_me),
                (hod_cs_id, req_cs, dept_me),
                (hod_cs_id, req_cs, None),
                (hod_cs_id, req_me, dept_cs),
                (mixed_uid, req_me, dept_cs),
                (mixed_uid, req_cs, None),
            ):
                with pytest.raises(DBAPIError) as exc_dep:
                    async with sa.begin_nested():
                        await sa.execute(
                            text(
                                "UPDATE student_service_requests "
                                "SET department_id = :dst, updated_by_user_id = :act "
                                "WHERE id = :rid"
                            ),
                            {"dst": dst_dept, "act": dept_actor, "rid": src_req},
                        )
                err_dep = _extract_pg_err(exc_dep.value)[2]
                assert "STUDENT_SERVICE_ASSIGN_PERMISSION_DENIED" in err_dep

            # 13-14: Cross-tenant, expired, suspended, revoked, and revoked-mra actor rejections
            with pytest.raises(DBAPIError) as exc_ct:
                async with sa.begin_nested():
                    await sa.execute(
                        text(
                            "UPDATE student_service_requests "
                            "SET status = 'in_progress', updated_by_user_id = :act WHERE id = :rid"
                        ),
                        {"act": beta_support_id, "rid": req_cs},
                    )
            assert "STUDENT_SERVICE_INVALID_ACTOR_MEMBERSHIP" in _extract_pg_err(exc_ct.value)[2]

            # 15: Self-assignment directly blocked
            with pytest.raises(DBAPIError) as exc_sa:
                async with sa.begin_nested():
                    await sa.execute(
                        text(
                            "UPDATE student_service_requests "
                            "SET assigned_to_user_id = :uid, assigned_at = now(), "
                            "assigned_by_user_id = :sup, updated_by_user_id = :sup "
                            "WHERE id = :rid"
                        ),
                        {"uid": stu_a_uid, "sup": support_id, "rid": req_cs},
                    )
            assert "STUDENT_SERVICE_SELF_ASSIGNMENT_FORBIDDEN" in _extract_pg_err(exc_sa.value)[2]

            # Expired actor membership
            exp_uid = uuid.uuid4()
            exp_mid = uuid.uuid4()
            async with mig_db.unscoped_session() as sm:
                await sm.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:uid, 'expired@alpha.edu', 'Expired User', 'active', true)"
                    ),
                    {"uid": exp_uid},
                )
            await sa.execute(
                text(
                    "INSERT INTO institutional_memberships "
                    "(id, tenant_id, user_id, status, starts_at, ends_at, approved_at) "
                    "VALUES (:mid, :ta, :uid, 'active', now() - interval '10 days', "
                    "now() - interval '1 minute', now() - interval '10 days')"
                ),
                {"mid": exp_mid, "ta": ta, "uid": exp_uid},
            )
            await sa.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                    "VALUES (:aid, :ta, :mid, :rid, 'INSTITUTION', NULL)"
                ),
                {
                    "aid": uuid.uuid4(),
                    "ta": ta,
                    "mid": exp_mid,
                    "rid": r_rows["student_support_staff"],
                },
            )
            with pytest.raises(DBAPIError) as exc_exp:
                async with sa.begin_nested():
                    await sa.execute(
                        text(
                            "UPDATE student_service_requests "
                            "SET status = 'in_progress', updated_by_user_id = :act WHERE id = :rid"
                        ),
                        {"act": exp_uid, "rid": req_cs},
                    )
            assert "STUDENT_SERVICE_INVALID_ACTOR_MEMBERSHIP" in _extract_pg_err(exc_exp.value)[2]

            # Revoked MRA actor
            await sa.execute(
                text(
                    "UPDATE institutional_memberships "
                    "SET ends_at = now() + interval '10 days' WHERE id = :mid"
                ),
                {"mid": exp_mid},
            )
            await sa.execute(
                text(
                    "UPDATE membership_role_assignments "
                    "SET revoked_at = now() WHERE membership_id = :mid"
                ),
                {"mid": exp_mid},
            )
            with pytest.raises(DBAPIError) as exc_rmra:
                async with sa.begin_nested():
                    await sa.execute(
                        text(
                            "UPDATE student_service_requests "
                            "SET status = 'in_progress', updated_by_user_id = :act WHERE id = :rid"
                        ),
                        {"act": exp_uid, "rid": req_cs},
                    )
            assert "STUDENT_SERVICE_ACTOR_PERMISSION_DENIED" in _extract_pg_err(exc_rmra.value)[2]

        # Audit & History Tampering Matrix (each tested cleanly on real COMMIT boundary)
        async def _try_status_commit(
            *,
            hist_from: str = "triaged",
            hist_to: str = "in_progress",
            hist_actor: UUID | None = None,
            audit_action: str = "request_in_progress",
            audit_actor: UUID | None = None,
            audit_prev: str = (
                '{"status": "triaged", "priority": "normal", '
                '"status_reason": null, "public_status_reason": null}'
            ),
            audit_new: str = (
                '{"status": "in_progress", "priority": "normal", '
                '"status_reason": null, "public_status_reason": null}'
            ),
            omit_hist: bool = False,
            omit_audit: bool = False,
        ) -> str:
            h_act = hist_actor or support_id
            a_act = audit_actor or support_id
            try:
                async with app_db.tenant_session(ctx_a) as sx:
                    await sx.execute(
                        text(
                            "UPDATE student_service_requests "
                            "SET status = 'in_progress', updated_by_user_id = :sup WHERE id = :rid"
                        ),
                        {"sup": support_id, "rid": req_cs},
                    )
                    if not omit_hist:
                        await sx.execute(
                            text(
                                "INSERT INTO student_service_status_history "
                                "(id, tenant_id, request_id, from_status, to_status, "
                                "actor_user_id) VALUES "
                                "(:hid, :ta, :rid, :fs, :ts, :act)"
                            ),
                            {
                                "hid": uuid.uuid4(),
                                "ta": ta,
                                "rid": req_cs,
                                "fs": hist_from,
                                "ts": hist_to,
                                "act": h_act,
                            },
                        )
                    if not omit_audit:
                        await sx.execute(
                            text(
                                "INSERT INTO student_service_audit_events "
                                "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                                "previous_value_json, new_value_json) VALUES "
                                "(:eid, :ta, 'request', :rid, :act, :actn, "
                                "CAST(:pv AS jsonb), CAST(:nv AS jsonb))"
                            ),
                            {
                                "eid": uuid.uuid4(),
                                "ta": ta,
                                "rid": req_cs,
                                "act": a_act,
                                "actn": audit_action,
                                "pv": audit_prev,
                                "nv": audit_new,
                            },
                        )
                return "ok"
            except DBAPIError as err:
                return _extract_pg_err(err)[2]

        assert "STUDENT_SERVICE_HISTORY_REQUIRED" in await _try_status_commit(omit_hist=True)
        assert "STUDENT_SERVICE_HISTORY_REQUIRED" in await _try_status_commit(hist_from="submitted")
        assert "STUDENT_SERVICE_HISTORY_REQUIRED" in await _try_status_commit(hist_to="resolved")
        assert "STUDENT_SERVICE_HISTORY_REQUIRED" in await _try_status_commit(hist_actor=admin_id)
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_status_commit(omit_audit=True)
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_status_commit(
            audit_action="request_resolved"
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_status_commit(audit_actor=admin_id)
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_status_commit(
            audit_prev=(
                '{"status": "submitted", "priority": "normal", '
                '"status_reason": null, "public_status_reason": null}'
            )
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_status_commit(
            audit_new=(
                '{"status": "resolved", "priority": "normal", '
                '"status_reason": null, "public_status_reason": null}'
            )
        )

        # Assignment history tampering checks
        async def _try_assign_commit(
            *,
            ev_type: str = "reassigned",
            from_dept: UUID | None = None,
            to_dept: UUID | None = None,
            a_reason: str = "Move to ME",
            aud_action: str = "request_reassigned",
            aud_new_dept: UUID | None = None,
        ) -> str:
            fd = dept_cs if from_dept is None else from_dept
            td = dept_me if to_dept is None else to_dept
            andep = td if aud_new_dept is None else aud_new_dept
            try:
                async with app_db.tenant_session(ctx_a) as sx:
                    await sx.execute(
                        text(
                            "UPDATE student_service_requests "
                            "SET department_id = :dme, updated_by_user_id = :sup "
                            "WHERE id = :rid"
                        ),
                        {"dme": dept_me, "sup": support_id, "rid": req_cs},
                    )
                    await sx.execute(
                        text(
                            "INSERT INTO student_service_assignments "
                            "(id, tenant_id, request_id, event_type, "
                            "from_department_id, to_department_id, actor_user_id, reason) "
                            "VALUES (:aid, :ta, :rid, :evt, :fd, :td, :sup, :rsn)"
                        ),
                        {
                            "aid": uuid.uuid4(),
                            "ta": ta,
                            "rid": req_cs,
                            "evt": ev_type,
                            "fd": fd,
                            "td": td,
                            "sup": support_id,
                            "rsn": a_reason,
                        },
                    )
                    await sx.execute(
                        text(
                            "INSERT INTO student_service_audit_events "
                            "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                            "previous_value_json, new_value_json, reason) VALUES "
                            "(:eid, :ta, 'request', :rid, :sup, :actn, "
                            "CAST(:pv AS jsonb), CAST(:nv AS jsonb), :rsn)"
                        ),
                        {
                            "eid": uuid.uuid4(),
                            "ta": ta,
                            "rid": req_cs,
                            "sup": support_id,
                            "actn": aud_action,
                            "pv": f'{{"department_id": "{dept_cs}", "assigned_to_user_id": null}}',
                            "nv": f'{{"department_id": "{andep}", "assigned_to_user_id": null}}',
                            "rsn": a_reason,
                        },
                    )
                return "ok"
            except DBAPIError as err:
                return _extract_pg_err(err)[2]

        assert "STUDENT_SERVICE_ASSIGNMENT_LOG_REQUIRED" in await _try_assign_commit(
            ev_type="assigned"
        )
        assert "STUDENT_SERVICE_ASSIGNMENT_LOG_REQUIRED" in await _try_assign_commit(
            to_dept=dept_cs
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_assign_commit(aud_new_dept=dept_cs)
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_assign_commit(
            aud_action="request_assigned"
        )

        # Rollback atomicity: req_cs must still be unmodified 'triaged' in dept_cs
        async with app_db.tenant_session(ctx_a) as sv:
            row = (
                await sv.execute(
                    text(
                        "SELECT status, department_id FROM student_service_requests WHERE id = :r"
                    ),
                    {"r": req_cs},
                )
            ).one()
            assert row.status == "triaged"
            assert row.department_id == dept_cs


@pytest.mark.asyncio
async def test_ssvc_020r_concurrency_barriers_privacy_and_scope() -> None:
    async with _ssvc_env() as env:
        app = env["app"]
        app_db: DatabaseManager = env["app_db"]
        mig_db: DatabaseManager = env["mig_db"]
        ta: UUID = env["tenant_alpha"]
        dept_cs: UUID = env["dept_cs"]
        dept_me: UUID = env["dept_me"]
        support_id: UUID = env["support_id"]
        admin_id: UUID = env["admin_id"]
        hod_cs_id: UUID = env["hod_cs_id"]

        ctx_a = TenantContext(tenant_id=ta, tenant_slug="alpha-020r2", source="conc-privacy")

        # Part A: Privacy & Department Scope Filtering across API
        support = await _login_client(app, email="support@alpha.edu", tenant_id=ta)
        admin = await _login_client(app, email="admin@alpha.edu", tenant_id=ta)
        hod_cs = await _login_client(app, email="hod.cs@alpha.edu", tenant_id=ta)
        registrar = await _login_client(app, email="reg@alpha.edu", tenant_id=ta)
        faculty = await _login_client(app, email="faculty@alpha.edu", tenant_id=ta)
        stu_a = await _login_client(app, email="student.a@alpha.edu", tenant_id=ta)

        try:
            c_cs = (
                await support.post(
                    "/api/v1/student-services/categories",
                    json={
                        "code": "PRIV_CS",
                        "name": "CS Privacy Cat",
                        "department_id": str(dept_cs),
                    },
                )
            ).json()["id"]
            await support.post(
                "/api/v1/student-services/categories",
                json={"code": "PRIV_ME", "name": "ME Privacy Cat", "department_id": str(dept_me)},
            )
            await support.post(
                "/api/v1/student-services/categories",
                json={"code": "PRIV_CN", "name": "Central Privacy Cat", "department_id": None},
            )

            # Department list SQL scope checks
            adm_depts = (await admin.get("/api/v1/student-services/departments")).json()
            assert {d["code"] for d in adm_depts} == {"CS", "ME"}
            sup_depts = (await support.get("/api/v1/student-services/departments")).json()
            assert {d["code"] for d in sup_depts} == {"CS", "ME"}
            reg_depts = (await registrar.get("/api/v1/student-services/departments")).json()
            assert {d["code"] for d in reg_depts} == {"CS", "ME"}
            hod_depts = (await hod_cs.get("/api/v1/student-services/departments")).json()
            assert [d["code"] for d in hod_depts] == ["CS"]
            assert (await stu_a.get("/api/v1/student-services/departments")).json() == []
            assert (await faculty.get("/api/v1/student-services/departments")).json() == []

            # Categories for HOD CS hide ME-specific category
            hod_cats = (await hod_cs.get("/api/v1/student-services/categories")).json()["items"]
            assert all(c["code"] != "PRIV_ME" for c in hod_cats)

            # Central assignees (department_id omitted) exclude department-only HOD CS
            cen_assignees = (await support.get("/api/v1/student-services/assignees")).json()
            assert all(a["user_id"] != str(hod_cs_id) for a in cen_assignees)

            # Create student request and verify staff reason vs student_visible_reason
            req_id = (
                await stu_a.post(
                    "/api/v1/student-services/me/requests",
                    json={
                        "category_id": c_cs,
                        "subject": "Transcript attestation inquiry",
                        "description": "Need stamped transcript copies for visa application.",
                    },
                )
            ).json()["id"]

            tr = await support.post(
                f"/api/v1/student-services/requests/{req_id}/transition",
                json={
                    "target_status": "waiting_for_student",
                    "reason": "SECRET_STAFF_OPERATIONAL_REASON_DO_NOT_LEAK",
                    "student_visible_reason": "Please attach your passport scan.",
                },
            )
            assert tr.status_code == 200, tr.text
            assert tr.json()["status_reason"] == "SECRET_STAFF_OPERATIONAL_REASON_DO_NOT_LEAK"
            assert tr.json()["public_status_reason"] == "Please attach your passport scan."

            # Student endpoints must NEVER expose SECRET_STAFF_OPERATIONAL_REASON_DO_NOT_LEAK
            stu_list = (await stu_a.get("/api/v1/student-services/me/requests")).json()
            assert "SECRET_STAFF_OPERATIONAL_REASON_DO_NOT_LEAK" not in str(stu_list)
            assert stu_list["items"][0]["status_reason"] == "Please attach your passport scan."

            stu_det = (await stu_a.get(f"/api/v1/student-services/me/requests/{req_id}")).json()
            assert "SECRET_STAFF_OPERATIONAL_REASON_DO_NOT_LEAK" not in str(stu_det)
            assert stu_det["request"]["status_reason"] == "Please attach your passport scan."
            assert any(
                h["reason"] == "Please attach your passport scan."
                for h in stu_det["status_history"]
            )

            stu_rep = await stu_a.post(
                f"/api/v1/student-services/me/requests/{req_id}/messages",
                json={"body": "Passport scan uploaded at portal."},
            )
            assert stu_rep.status_code == 201
            assert "SECRET_STAFF_OPERATIONAL_REASON_DO_NOT_LEAK" not in stu_rep.text

            # Staff resolve with resolution + staff-only reason, then reopen, withdraw, etc.
            res = await support.post(
                f"/api/v1/student-services/requests/{req_id}/transition",
                json={
                    "target_status": "resolved",
                    "resolution_summary": "Attested transcript ready.",
                    "reason": "STAFF_INTERNAL_ARCHIVE_NOTE_XYZ",
                },
            )
            assert res.status_code == 200
            stu_det2 = (await stu_a.get(f"/api/v1/student-services/me/requests/{req_id}")).json()
            assert "STAFF_INTERNAL_ARCHIVE_NOTE_XYZ" not in str(stu_det2)

            reop = await stu_a.post(
                f"/api/v1/student-services/me/requests/{req_id}/reopen",
                json={"reason": "One page missing stamp"},
            )
            assert reop.status_code == 200
            assert "STAFF_INTERNAL_ARCHIVE_NOTE_XYZ" not in reop.text

            wd = await stu_a.post(
                f"/api/v1/student-services/me/requests/{req_id}/withdraw",
                json={"reason": "Collected in person"},
            )
            assert wd.status_code == 200
            assert "STAFF_INTERNAL_ARCHIVE_NOTE_XYZ" not in wd.text

            # Staff detail still sees full internal audit reasons
            staff_det = (await support.get(f"/api/v1/student-services/requests/{req_id}")).json()
            assert any(
                h["reason"] == "STAFF_INTERNAL_ARCHIVE_NOTE_XYZ"
                for h in staff_det["status_history"]
            )

            # Part B: 4 Deterministic Concurrency Lock-Barrier Tests
            # Create a fresh active request for concurrency tests
            req_conc = (
                await stu_a.post(
                    "/api/v1/student-services/me/requests",
                    json={
                        "category_id": c_cs,
                        "subject": "Lock barrier concurrency ticket",
                        "description": "Testing deterministic PostgreSQL lock barriers.",
                    },
                )
            ).json()["id"]
        finally:
            for c in (support, admin, hod_cs, registrar, faculty, stu_a):
                await c.aclose()

        async def _run_lock_barrier(
            *,
            blocker_sql: str,
            blocker_params: dict[str, object],
            worker_sql_list: list[tuple[str, dict[str, object]]],
            expected_err: str,
        ) -> None:
            gate_locked = asyncio.Event()
            worker_done = asyncio.Event()
            worker_pid_box: list[int] = []
            worker_res_box: list[str] = []

            async def _blocker() -> None:
                async with app_db.tenant_session(ctx_a) as sb:
                    res = await sb.execute(text(blocker_sql), blocker_params)
                    assert res.rowcount >= 1, f"Blocker SQL matched 0 rows: {blocker_sql}"
                    gate_locked.set()
                    while not worker_pid_box and not worker_done.is_set():
                        await asyncio.sleep(0.01)
                    if worker_done.is_set():
                        raise AssertionError(
                            f"Worker finished before reporting backend pid: {worker_res_box}"
                        )
                    await _wait_for_pg_lock(
                        app_db, ctx_a, worker_pid_box[0], worker_done, worker_res_box
                    )
                # Exiting context commits blocker SQL cleanly, releasing lock for worker!

            async def _worker() -> str:
                await gate_locked.wait()
                res = "unstarted"
                try:
                    async with app_db.tenant_session(ctx_a) as sw:
                        pid = int((await sw.execute(text("SELECT pg_backend_pid()"))).scalar_one())
                        worker_pid_box.append(pid)
                        for q, p in worker_sql_list:
                            await sw.execute(text(q), p)
                    res = "unexpected_commit"
                    return res
                except DBAPIError as err:
                    res = _extract_pg_err(err)[2]
                    return res
                finally:
                    worker_res_box.append(res)
                    worker_done.set()

            _, res_msg = await asyncio.gather(_blocker(), _worker())
            assert expected_err in res_msg, f"Expected {expected_err}, got: {res_msg}"

        # 1. Membership revocation vs status transition (admin_id revoked during transition)
        await _run_lock_barrier(
            blocker_sql=(
                "UPDATE institutional_memberships SET status = 'revoked' "
                "WHERE tenant_id = :ta AND user_id = :uid"
            ),
            blocker_params={"ta": ta, "uid": admin_id},
            worker_sql_list=[
                (
                    "UPDATE student_service_requests "
                    "SET status = 'triaged', updated_by_user_id = :uid WHERE id = :rid",
                    {"uid": admin_id, "rid": req_conc},
                )
            ],
            expected_err="STUDENT_SERVICE_INVALID_ACTOR_MEMBERSHIP",
        )

        # 2. Role-assignment revocation vs status transition (hod_cs_id MRA revoked)
        await _run_lock_barrier(
            blocker_sql=(
                "UPDATE membership_role_assignments SET revoked_at = now() "
                "WHERE tenant_id = :ta AND membership_id = ("
                "  SELECT id FROM institutional_memberships "
                "  WHERE tenant_id = :ta AND user_id = :uid LIMIT 1"
                ")"
            ),
            blocker_params={"ta": ta, "uid": hod_cs_id},
            worker_sql_list=[
                (
                    "UPDATE student_service_requests "
                    "SET status = 'triaged', updated_by_user_id = :uid WHERE id = :rid",
                    {"uid": hod_cs_id, "rid": req_conc},
                )
            ],
            expected_err="STUDENT_SERVICE_ACTOR_PERMISSION_DENIED",
        )

        # 3. Membership revocation vs assignment (support_id revoked as assignee)
        # Re-activate support_id or seed a clean admin actor B first
        actor2_id = uuid.uuid4()
        actor2_mid = uuid.uuid4()
        async with mig_db.unscoped_session() as sm:
            r_id = (
                await sm.execute(text("SELECT id FROM roles WHERE key = 'university_admin'"))
            ).scalar_one()
            await sm.execute(
                text(
                    "INSERT INTO users (id, email, full_name, status, email_verified) "
                    "VALUES (:uid, 'admin2@alpha.edu', 'Admin Two', 'active', true)"
                ),
                {"uid": actor2_id},
            )
        async with app_db.tenant_session(ctx_a) as sa2:
            await sa2.execute(
                text(
                    "INSERT INTO institutional_memberships "
                    "(id, tenant_id, user_id, status, starts_at, approved_at) "
                    "VALUES (:mid, :ta, :uid, 'active', now(), now())"
                ),
                {"mid": actor2_mid, "ta": ta, "uid": actor2_id},
            )
            await sa2.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                    "VALUES (:aid, :ta, :mid, :rid, 'INSTITUTION', NULL)"
                ),
                {"aid": uuid.uuid4(), "ta": ta, "mid": actor2_mid, "rid": r_id},
            )

        await _run_lock_barrier(
            blocker_sql=(
                "UPDATE institutional_memberships SET status = 'revoked' "
                "WHERE tenant_id = :ta AND user_id = :uid"
            ),
            blocker_params={"ta": ta, "uid": support_id},
            worker_sql_list=[
                (
                    "UPDATE student_service_requests "
                    "SET assigned_to_user_id = :tgt, assigned_at = now(), "
                    "assigned_by_user_id = :act, updated_by_user_id = :act "
                    "WHERE id = :rid",
                    {"tgt": support_id, "act": actor2_id, "rid": req_conc},
                )
            ],
            expected_err="STUDENT_SERVICE_INVALID_ASSIGNEE_MEMBERSHIP",
        )

        # 4. Role-assignment revocation vs department reassignment (actor2 MRA revoked mid-flight)
        await _run_lock_barrier(
            blocker_sql=(
                "UPDATE membership_role_assignments SET revoked_at = now() "
                "WHERE tenant_id = :ta AND membership_id = :mid"
            ),
            blocker_params={"ta": ta, "mid": actor2_mid},
            worker_sql_list=[
                (
                    "UPDATE student_service_requests "
                    "SET department_id = :dme, updated_by_user_id = :act "
                    "WHERE id = :rid",
                    {"dme": dept_me, "act": actor2_id, "rid": req_conc},
                )
            ],
            expected_err="STUDENT_SERVICE_ASSIGN_PERMISSION_DENIED",
        )


@pytest.mark.asyncio
async def test_ssvc_020s_reassignment_scope_and_audit_reason_integrity() -> None:
    async with _ssvc_env() as env:
        app = env["app"]
        app_db: DatabaseManager = env["app_db"]
        mig_db: DatabaseManager = env["mig_db"]
        ta: UUID = env["tenant_alpha"]
        dept_cs: UUID = env["dept_cs"]
        dept_me: UUID = env["dept_me"]
        support_id: UUID = env["support_id"]
        hod_cs_id: UUID = env["hod_cs_id"]
        faculty_id: UUID = env["faculty_id"]
        beta_support_id: UUID = env["beta_support_id"]
        stu_a_id: UUID = env["student_a_id"]
        stu_a_uid: UUID = env["student_a_user_id"]
        pw_hash: str = Argon2PasswordService().hash_password("CorrectHorse!23")

        ctx_a = TenantContext(tenant_id=ta, tenant_slug="alpha-020s", source="020s-test")

        # Seed extra users + dept_ee for multi-department and non-composition testing:
        # 1. hod_me_uid: HOD scoped ONLY to dept_me
        # 2. dual_hod_uid: Two active HOD bindings (dept_cs + dept_me)
        # 3. combo_uid: Registrar (INSTITUTION, no assign) + HOD(dept_cs) + Faculty(dept_me)
        dept_ee = uuid.uuid4()
        hod_me_uid = uuid.uuid4()
        dual_hod_uid = uuid.uuid4()
        combo_uid = uuid.uuid4()
        dual_hod_mid = uuid.uuid4()
        dual_hod_me_mra_id = uuid.uuid4()

        async with mig_db.unscoped_session() as sm:
            r_rows = {
                str(k): v for k, v in (await sm.execute(text("SELECT key, id FROM roles"))).all()
            }
            for uid, em, fn in (
                (hod_me_uid, "hod.me@alpha.edu", "HOD ME"),
                (dual_hod_uid, "dual.hod@alpha.edu", "Dual HOD CS+ME"),
                (combo_uid, "combo@alpha.edu", "Combo NoMix User"),
            ):
                await sm.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:uid, :em, :fn, 'active', true)"
                    ),
                    {"uid": uid, "em": em, "fn": fn},
                )
                await sm.execute(
                    text(
                        "INSERT INTO user_credentials "
                        "(id, user_id, provider_type, password_hash, "
                        "password_updated_at, failed_attempts) "
                        "VALUES (:cid, :uid, 'local_password', :ph, now(), 0)"
                    ),
                    {"cid": uuid.uuid4(), "uid": uid, "ph": pw_hash},
                )

        async def _seed_req(s, req_num: str, cat_id: UUID, dept_id: UUID | None) -> UUID:
            rid = uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO student_service_requests "
                    "(id, tenant_id, request_number, category_id, student_id, "
                    "requester_user_id, created_by_user_id, updated_by_user_id, "
                    "department_id, subject, description, status) VALUES "
                    "(:rid, :ta, :rn, :cid, :sid, :uid, :uid, :uid, :did, "
                    "'020S ticket', 'Testing scope & audit reason integrity', 'submitted')"
                ),
                {
                    "rid": rid,
                    "ta": ta,
                    "rn": req_num,
                    "cid": cat_id,
                    "sid": stu_a_id,
                    "uid": stu_a_uid,
                    "did": dept_id,
                },
            )
            await s.execute(
                text(
                    "INSERT INTO student_service_status_history "
                    "(id, tenant_id, request_id, from_status, to_status, actor_user_id, "
                    "reason, public_reason) VALUES "
                    "(:hid, :ta, :rid, NULL, 'submitted', :uid, "
                    "'Submitted by student', 'Submitted by student')"
                ),
                {"hid": uuid.uuid4(), "ta": ta, "rid": rid, "uid": stu_a_uid},
            )
            await s.execute(
                text(
                    "INSERT INTO student_service_audit_events "
                    "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                    "new_value_json) VALUES (:eid, :ta, 'request', :rid, :uid, "
                    "'request_submitted', CAST(:nv AS jsonb))"
                ),
                {
                    "eid": uuid.uuid4(),
                    "ta": ta,
                    "rid": rid,
                    "uid": stu_a_uid,
                    "nv": (
                        f'{{"request_number": "{req_num}", "priority": "normal", '
                        '"status": "submitted", "status_reason": null, '
                        '"public_status_reason": null}'
                    ),
                },
            )
            return rid

        async with app_db.tenant_session(ctx_a) as sa:
            await sa.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) "
                    "VALUES (:dee, :ta, 'EE', 'Electrical Engineering', 'active')"
                ),
                {"dee": dept_ee, "ta": ta},
            )
            hod_me_mid = uuid.uuid4()
            combo_mid = uuid.uuid4()
            for mid, uid in (
                (hod_me_mid, hod_me_uid),
                (dual_hod_mid, dual_hod_uid),
                (combo_mid, combo_uid),
            ):
                await sa.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :ta, :uid, 'active', now(), now())"
                    ),
                    {"mid": mid, "ta": ta, "uid": uid},
                )
            await sa.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) VALUES "
                    "(:id1, :ta, :m_me, :r_hod, 'DEPARTMENT', :dme), "
                    "(:id2, :ta, :m_dual, :r_hod, 'DEPARTMENT', :dcs), "
                    "(:id3, :ta, :m_dual, :r_hod, 'DEPARTMENT', :dme), "
                    "(:id4, :ta, :m_cmb, :r_reg, 'INSTITUTION', NULL), "
                    "(:id5, :ta, :m_cmb, :r_hod, 'DEPARTMENT', :dcs), "
                    "(:id6, :ta, :m_cmb, :r_fac, 'DEPARTMENT', :dme)"
                ),
                {
                    "id1": uuid.uuid4(),
                    "id2": uuid.uuid4(),
                    "id3": dual_hod_me_mra_id,
                    "id4": uuid.uuid4(),
                    "id5": uuid.uuid4(),
                    "id6": uuid.uuid4(),
                    "ta": ta,
                    "m_me": hod_me_mid,
                    "m_dual": dual_hod_mid,
                    "m_cmb": combo_mid,
                    "r_hod": r_rows["department_head"],
                    "r_reg": r_rows["registrar"],
                    "r_fac": r_rows["faculty"],
                    "dcs": dept_cs,
                    "dme": dept_me,
                },
            )

            cat_cs = uuid.uuid4()
            cat_cen = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO student_service_categories "
                    "(id, tenant_id, code, name, department_id, default_priority, status) VALUES "
                    "(:ccs, :ta, 'S20_CS', 'CS 020S Cat', :dcs, 'normal', 'active'), "
                    "(:ccn, :ta, 'S20_CN', 'Central 020S Cat', NULL, 'normal', 'active')"
                ),
                {"ccs": cat_cs, "ccn": cat_cen, "ta": ta, "dcs": dept_cs},
            )

            req_cs = await _seed_req(sa, "SSR-020S-CS", cat_cs, dept_cs)
            req_cen = await _seed_req(sa, "SSR-020S-CN", cat_cen, None)
            req_reasons = await _seed_req(sa, "SSR-020S-RSN", cat_cs, dept_cs)
            req_020s_conc = await _seed_req(sa, "SSR-020S-CONC", cat_cs, dept_cs)

            # Part A: Cross-department reassignment authorization (direct SQL via campusos_app)
            async def _attempt_reassign(
                rid: UUID,
                actor: UUID,
                old_dept: UUID | None,
                new_dept: UUID | None,
                assignee: UUID | None = None,
            ) -> None:
                ev = (
                    "unassigned"
                    if (new_dept is None and assignee is None)
                    else ("assigned" if old_dept is None else "reassigned")
                )
                await sa.execute(
                    text(
                        "UPDATE student_service_requests "
                        "SET department_id = :nd, assigned_to_user_id = CAST(:asg AS uuid), "
                        "assigned_at = CASE WHEN CAST(:asg AS uuid) IS NOT NULL "
                        "THEN now() ELSE NULL END, "
                        "assigned_by_user_id = CASE WHEN CAST(:asg AS uuid) IS NOT NULL "
                        "THEN CAST(:act AS uuid) ELSE NULL END, "
                        "updated_by_user_id = CAST(:act AS uuid) WHERE id = :rid"
                    ),
                    {"nd": new_dept, "asg": assignee, "act": actor, "rid": rid},
                )
                await sa.execute(
                    text(
                        "INSERT INTO student_service_assignments "
                        "(id, tenant_id, request_id, event_type, "
                        "from_department_id, to_department_id, "
                        "from_assignee_user_id, to_assignee_user_id, actor_user_id, reason) "
                        "VALUES (:aid, :ta, :rid, :evt, :fd, :td, NULL, :asg, :act, 'Valid move')"
                    ),
                    {
                        "aid": uuid.uuid4(),
                        "ta": ta,
                        "rid": rid,
                        "evt": ev,
                        "fd": old_dept,
                        "td": new_dept,
                        "asg": assignee,
                        "act": actor,
                    },
                )
                old_d_json = f'"{old_dept}"' if old_dept else "null"
                new_d_json = f'"{new_dept}"' if new_dept else "null"
                new_a_json = f'"{assignee}"' if assignee else "null"
                await sa.execute(
                    text(
                        "INSERT INTO student_service_audit_events "
                        "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                        "previous_value_json, new_value_json, reason) VALUES "
                        "(:eid, :ta, 'request', :rid, :act, :actn, "
                        "CAST(:pv AS jsonb), CAST(:nv AS jsonb), 'Valid move')"
                    ),
                    {
                        "eid": uuid.uuid4(),
                        "ta": ta,
                        "rid": rid,
                        "act": actor,
                        "actn": f"request_{ev}",
                        "pv": f'{{"department_id": {old_d_json}, "assigned_to_user_id": null}}',
                        "nv": (
                            f'{{"department_id": {new_d_json}, '
                            f'"assigned_to_user_id": {new_a_json}}}'
                        ),
                    },
                )

            # A1. Source-only HOD (CS), Target-only HOD (ME), Combo user (Registrar+HOD_CS+Fac_ME),
            #     and cross-tenant support denied on CS -> ME
            for bad_actor, err_code in (
                (hod_cs_id, "STUDENT_SERVICE_ASSIGN_PERMISSION_DENIED"),
                (hod_me_uid, "STUDENT_SERVICE_ASSIGN_PERMISSION_DENIED"),
                (combo_uid, "STUDENT_SERVICE_ASSIGN_PERMISSION_DENIED"),
                (beta_support_id, "STUDENT_SERVICE_INVALID_ACTOR_MEMBERSHIP"),
            ):
                with pytest.raises(DBAPIError) as exc_bad:
                    async with sa.begin_nested():
                        await _attempt_reassign(req_cs, bad_actor, dept_cs, dept_me)
                assert err_code in _extract_pg_err(exc_bad.value)[2]

            # A2. Dual-department HOD (CS + ME) CANNOT move CS -> EE, CS -> NULL, or NULL -> ME
            for src_r, src_d, dst_d in (
                (req_cs, dept_cs, dept_ee),
                (req_cs, dept_cs, None),
                (req_cen, None, dept_me),
            ):
                with pytest.raises(DBAPIError) as exc_lim:
                    async with sa.begin_nested():
                        await _attempt_reassign(src_r, dual_hod_uid, src_d, dst_d)
                assert (
                    "STUDENT_SERVICE_ASSIGN_PERMISSION_DENIED" in _extract_pg_err(exc_lim.value)[2]
                )

            # A3. Dual-department HOD cannot assign ineligible target-dept staff (hod_cs / faculty)
            for bad_assignee in (hod_cs_id, faculty_id):
                with pytest.raises(DBAPIError) as exc_asg:
                    async with sa.begin_nested():
                        await _attempt_reassign(
                            req_cs, dual_hod_uid, dept_cs, dept_me, assignee=bad_assignee
                        )
                assert (
                    "STUDENT_SERVICE_ASSIGNEE_PERMISSION_DENIED"
                    in _extract_pg_err(exc_asg.value)[2]
                )

            # A4. Dual-department HOD succeeds on CS -> ME (and assigning hod_me_uid),
            #     and institution-scoped support succeeds on NULL -> CS and CS -> NULL.
            async with sa.begin_nested():
                await _attempt_reassign(req_cs, dual_hod_uid, dept_cs, dept_me, assignee=hod_me_uid)
            async with sa.begin_nested():
                await _attempt_reassign(req_cen, support_id, None, dept_cs)
            async with sa.begin_nested():
                await _attempt_reassign(req_cen, support_id, dept_cs, None)

        # A5. API parity: Dual-department HOD reassigns back ME -> CS via HTTP endpoint
        dual_cli = await _login_client(app, email="dual.hod@alpha.edu", tenant_id=ta)
        try:
            api_mv = await dual_cli.post(
                f"/api/v1/student-services/requests/{req_cs}/assign",
                json={
                    "department_id": str(dept_cs),
                    "assigned_to_user_id": str(hod_cs_id),
                    "reason": "Cross-dept dual HOD move back to CS",
                },
            )
            assert api_mv.status_code == 200, api_mv.text
            assert api_mv.json()["department_id"] == str(dept_cs)
            assert (
                await dual_cli.post(
                    f"/api/v1/student-services/requests/{req_cs}/assign",
                    json={"clear_department": True, "reason": "Unauthorized central move"},
                )
            ).status_code == 403
        finally:
            await dual_cli.aclose()

        # Part B: Exact status audit reason pairing checks (across real COMMIT boundaries)
        async def _try_reason_tx(
            *,
            actor: UUID = support_id,
            old_st: str = "submitted",
            new_st: str = "triaged",
            req_reason: str | None = None,
            req_pub: str | None = None,
            hist_reason: str | None = None,
            hist_pub: str | None = None,
            hist_actor: UUID | None = None,
            audit_reason: str | None = None,
            audit_actor: UUID | None = None,
            audit_action: str | None = None,
            new_prio: str | None = None,
            res_summary: str | None = None,
            extra_split_forge: bool = False,
        ) -> str:
            h_act = hist_actor or actor
            a_act = audit_actor or actor
            actn = audit_action or f"request_{new_st}"
            try:
                async with app_db.tenant_session(ctx_a) as sx:
                    cur_row = (
                        await sx.execute(
                            text(
                                "SELECT priority, status_reason, public_status_reason "
                                "FROM student_service_requests WHERE id = :rid"
                            ),
                            {"rid": req_reasons},
                        )
                    ).one()
                    extra_set = ""
                    params: dict[str, object] = {
                        "st": new_st,
                        "sr": req_reason,
                        "pr": req_pub,
                        "act": actor,
                        "rid": req_reasons,
                    }
                    if new_prio is not None:
                        extra_set += ", priority = :prio"
                        params["prio"] = new_prio
                    if new_st == "resolved":
                        extra_set += (
                            ", resolution_summary = :rsum, resolved_at = now(), "
                            "resolved_by_user_id = :act"
                        )
                        params["rsum"] = res_summary or "Resolved via verification"
                    elif new_st == "cancelled":
                        extra_set += ", cancelled_at = now()"
                    elif new_st == "withdrawn":
                        extra_set += ", withdrawn_at = now()"
                    elif new_st == "closed":
                        extra_set += ", closed_at = now(), closed_by_user_id = :act"
                    elif old_st == "resolved" and new_st == "in_progress":
                        extra_set += ", reopen_count = reopen_count + 1, last_reopened_at = now()"

                    await sx.execute(
                        text(
                            "UPDATE student_service_requests "
                            f"SET status = :st, status_reason = :sr, "
                            f"public_status_reason = :pr, updated_by_user_id = :act{extra_set} "
                            "WHERE id = :rid"
                        ),
                        params,
                    )
                    if extra_split_forge:
                        # Forged row 1: right status/wrong reason; row 2: wrong status/right reason
                        await sx.execute(
                            text(
                                "INSERT INTO student_service_status_history "
                                "(id, tenant_id, request_id, from_status, to_status, "
                                "actor_user_id, reason, public_reason) VALUES "
                                "(:h1, :ta, :rid, :fs, :ts, :act, 'WRONG_SPLIT', :hp), "
                                "(:h2, :ta, :rid, 'triaged', :ts, :act, :hr, :hp)"
                            ),
                            {
                                "h1": uuid.uuid4(),
                                "h2": uuid.uuid4(),
                                "ta": ta,
                                "rid": req_reasons,
                                "fs": old_st,
                                "ts": new_st,
                                "act": h_act,
                                "hr": hist_reason,
                                "hp": hist_pub,
                            },
                        )
                    else:
                        await sx.execute(
                            text(
                                "INSERT INTO student_service_status_history "
                                "(id, tenant_id, request_id, from_status, to_status, "
                                "actor_user_id, reason, public_reason) VALUES "
                                "(:hid, :ta, :rid, :fs, :ts, :act, :hr, :hp)"
                            ),
                            {
                                "hid": uuid.uuid4(),
                                "ta": ta,
                                "rid": req_reasons,
                                "fs": old_st,
                                "ts": new_st,
                                "act": h_act,
                                "hr": hist_reason,
                                "hp": hist_pub,
                            },
                        )
                    eff_prio = new_prio if new_prio is not None else cur_row.priority
                    pv_dict: dict[str, object] = {
                        "status": old_st,
                        "priority": cur_row.priority,
                        "status_reason": cur_row.status_reason,
                        "public_status_reason": cur_row.public_status_reason,
                    }
                    nv_dict: dict[str, object] = {
                        "status": new_st,
                        "priority": eff_prio,
                        "status_reason": req_reason,
                        "public_status_reason": req_pub,
                    }
                    import json as _json

                    await sx.execute(
                        text(
                            "INSERT INTO student_service_audit_events "
                            "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                            "previous_value_json, new_value_json, reason) VALUES "
                            "(:eid, :ta, 'request', :rid, :act, :actn, "
                            "CAST(:pv AS jsonb), CAST(:nv AS jsonb), :ar)"
                        ),
                        {
                            "eid": uuid.uuid4(),
                            "ta": ta,
                            "rid": req_reasons,
                            "act": a_act,
                            "actn": actn,
                            "pv": _json.dumps(pv_dict),
                            "nv": _json.dumps(nv_dict),
                            "ar": audit_reason,
                        },
                    )
                return "ok"
            except DBAPIError as err:
                return _extract_pg_err(err)[2]

        # B1. Mismatched internal/public reasons on optional & non-optional transitions rejected
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_reason_tx(
            req_reason="INTERNAL_A",
            req_pub="PUBLIC_A",
            hist_reason="INTERNAL_A",
            hist_pub="PUBLIC_A",
            audit_reason="TAMPERED_AUDIT",
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_reason_tx(
            req_reason="INTERNAL_A",
            req_pub="PUBLIC_A",
            hist_reason="INTERNAL_A",
            hist_pub="PUBLIC_A",
            audit_reason=None,
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_reason_tx(
            req_reason=None,
            req_pub=None,
            hist_reason=None,
            hist_pub=None,
            audit_reason="FABRICATED_AUDIT_ON_NULL",
        )
        assert "STUDENT_SERVICE_HISTORY_REQUIRED" in await _try_reason_tx(
            req_reason="INTERNAL_A",
            req_pub="PUBLIC_A",
            hist_reason="WRONG_HIST",
            hist_pub="PUBLIC_A",
            audit_reason="INTERNAL_A",
        )
        assert "STUDENT_SERVICE_HISTORY_REQUIRED" in await _try_reason_tx(
            req_reason="INTERNAL_A",
            req_pub="PUBLIC_A",
            hist_reason="INTERNAL_A",
            hist_pub="INTERNAL_A",
            audit_reason="INTERNAL_A",
        )
        assert "STUDENT_SERVICE_HISTORY_REQUIRED" in await _try_reason_tx(
            req_reason="INTERNAL_A",
            req_pub=None,
            hist_reason="INTERNAL_A",
            hist_pub="LEAKED_INTERNAL",
            audit_reason="INTERNAL_A",
        )
        # Split-row forged history rejected
        assert "STUDENT_SERVICE_HISTORY_REQUIRED" in await _try_reason_tx(
            req_reason="INTERNAL_A",
            req_pub="PUBLIC_A",
            hist_reason="INTERNAL_A",
            hist_pub="PUBLIC_A",
            audit_reason="INTERNAL_A",
            extra_split_forge=True,
        )
        # Wrong actor with matching status/reason rejected
        assert "STUDENT_SERVICE_HISTORY_REQUIRED" in await _try_reason_tx(
            req_reason="INTERNAL_A",
            hist_reason="INTERNAL_A",
            hist_actor=hod_cs_id,
            audit_reason="INTERNAL_A",
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_reason_tx(
            req_reason="INTERNAL_A",
            hist_reason="INTERNAL_A",
            audit_reason="INTERNAL_A",
            audit_actor=hod_cs_id,
        )
        # Standalone status_reason update without status change rejected
        with pytest.raises(DBAPIError) as exc_standalone:
            async with app_db.tenant_session(ctx_a) as sx:
                await sx.execute(
                    text(
                        "UPDATE student_service_requests "
                        "SET status_reason = 'Silent tamper', updated_by_user_id = :sup "
                        "WHERE id = :rid"
                    ),
                    {"sup": support_id, "rid": req_reasons},
                )
        assert "STUDENT_SERVICE_INVALID_TRANSITION" in _extract_pg_err(exc_standalone.value)[2]

        # B2. Pre-existing history/audit rows from an earlier tx cannot satisfy a new tx
        async with app_db.tenant_session(ctx_a) as sx:
            await sx.execute(
                text(
                    "INSERT INTO student_service_status_history "
                    "(id, tenant_id, request_id, from_status, to_status, actor_user_id, "
                    "reason, public_reason) VALUES "
                    "(:hid, :ta, :rid, 'submitted', 'triaged', :sup, 'PRE_REASON', 'PRE_PUB')"
                ),
                {"hid": uuid.uuid4(), "ta": ta, "rid": req_reasons, "sup": support_id},
            )
            await sx.execute(
                text(
                    "INSERT INTO student_service_audit_events "
                    "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                    "previous_value_json, new_value_json, reason) VALUES "
                    "(:eid, :ta, 'request', :rid, :sup, 'request_triaged', "
                    '\'{"status": "submitted"}\'::jsonb, \'{"status": "triaged"}\'::jsonb, '
                    "'PRE_REASON')"
                ),
                {"eid": uuid.uuid4(), "ta": ta, "rid": req_reasons, "sup": support_id},
            )
        # Now mutate status in a NEW tx with neither new history nor new audit -> audit fails first
        with pytest.raises(DBAPIError) as exc_xtx_a:
            async with app_db.tenant_session(ctx_a) as sx:
                await sx.execute(
                    text(
                        "UPDATE student_service_requests "
                        "SET status = 'triaged', status_reason = 'PRE_REASON', "
                        "public_status_reason = 'PRE_PUB', updated_by_user_id = :sup "
                        "WHERE id = :rid"
                    ),
                    {"sup": support_id, "rid": req_reasons},
                )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in _extract_pg_err(exc_xtx_a.value)[2]

        # And even with a fresh same-tx audit row, pre-existing history still fails xid8 check
        with pytest.raises(DBAPIError) as exc_xtx_h:
            async with app_db.tenant_session(ctx_a) as sx:
                await sx.execute(
                    text(
                        "UPDATE student_service_requests "
                        "SET status = 'triaged', status_reason = 'PRE_REASON', "
                        "public_status_reason = 'PRE_PUB', updated_by_user_id = :sup "
                        "WHERE id = :rid"
                    ),
                    {"sup": support_id, "rid": req_reasons},
                )
                await sx.execute(
                    text(
                        "INSERT INTO student_service_audit_events "
                        "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                        "previous_value_json, new_value_json, reason) VALUES "
                        "(:eid, :ta, 'request', :rid, :sup, 'request_triaged', "
                        "CAST(:pv AS jsonb), CAST(:nv AS jsonb), 'PRE_REASON')"
                    ),
                    {
                        "eid": uuid.uuid4(),
                        "ta": ta,
                        "rid": req_reasons,
                        "sup": support_id,
                        "pv": (
                            '{"status": "submitted", "priority": "normal", '
                            '"status_reason": null, "public_status_reason": null}'
                        ),
                        "nv": (
                            '{"status": "triaged", "priority": "normal", '
                            '"status_reason": "PRE_REASON", "public_status_reason": "PRE_PUB"}'
                        ),
                    },
                )
        assert "STUDENT_SERVICE_HISTORY_REQUIRED" in _extract_pg_err(exc_xtx_h.value)[2]

        # B3. Legitimate optional-reason transition succeeds, plus internal-only & combined prio,
        #     student reply (missing reason blocked vs valid), resolve, reopen, cancel missing
        assert (
            await _try_reason_tx(
                old_st="submitted",
                new_st="triaged",
                req_reason=None,
                req_pub=None,
                hist_reason=None,
                hist_pub=None,
                audit_reason=None,
            )
            == "ok"
        )
        assert (
            await _try_reason_tx(
                old_st="triaged",
                new_st="waiting_for_student",
                req_reason="INTERNAL_STAFF_CHECK_99",
                req_pub="Please attach signed form",
                hist_reason="INTERNAL_STAFF_CHECK_99",
                hist_pub="Please attach signed form",
                audit_reason="INTERNAL_STAFF_CHECK_99",
                new_prio="urgent",
            )
            == "ok"
        )
        # Student reply missing reason rejected, valid student reply succeeds
        assert "STUDENT_SERVICE_RESOLUTION_REQUIRED" in await _try_reason_tx(
            actor=stu_a_uid,
            old_st="waiting_for_student",
            new_st="in_progress",
            req_reason=None,
            req_pub=None,
            hist_reason=None,
            hist_pub=None,
            audit_reason=None,
            audit_action="request_student_replied",
        )
        assert (
            await _try_reason_tx(
                actor=stu_a_uid,
                old_st="waiting_for_student",
                new_st="in_progress",
                req_reason="Attached signed form",
                req_pub="Attached signed form",
                hist_reason="Attached signed form",
                hist_pub="Attached signed form",
                audit_reason="Attached signed form",
                audit_action="request_student_replied",
            )
            == "ok"
        )
        # Resolve with internal reason only, then fail reopen without reason, then student reopen
        assert (
            await _try_reason_tx(
                old_st="in_progress",
                new_st="resolved",
                req_reason="Completed registrar audit",
                req_pub=None,
                hist_reason="Completed registrar audit",
                hist_pub=None,
                audit_reason="Completed registrar audit",
                res_summary="Certificate verified and issued",
            )
            == "ok"
        )
        assert "STUDENT_SERVICE_RESOLUTION_REQUIRED" in await _try_reason_tx(
            actor=stu_a_uid,
            old_st="resolved",
            new_st="in_progress",
            req_reason=None,
            req_pub=None,
            hist_reason=None,
            hist_pub=None,
            audit_reason=None,
            audit_action="request_reopened_by_student",
        )
        assert (
            await _try_reason_tx(
                actor=stu_a_uid,
                old_st="resolved",
                new_st="in_progress",
                req_reason="Stamp missing on page 2",
                req_pub="Stamp missing on page 2",
                hist_reason="Stamp missing on page 2",
                hist_pub="Stamp missing on page 2",
                audit_reason="Stamp missing on page 2",
                audit_action="request_reopened_by_student",
            )
            == "ok"
        )
        # Missing cancel / withdraw reason rejected; valid withdraw succeeds
        assert "STUDENT_SERVICE_RESOLUTION_REQUIRED" in await _try_reason_tx(
            old_st="in_progress",
            new_st="cancelled",
            req_reason=None,
            req_pub=None,
            hist_reason=None,
            hist_pub=None,
            audit_reason=None,
        )
        assert "STUDENT_SERVICE_RESOLUTION_REQUIRED" in await _try_reason_tx(
            actor=stu_a_uid,
            old_st="in_progress",
            new_st="withdrawn",
            req_reason="Only internal",
            req_pub=None,
            hist_reason="Only internal",
            hist_pub=None,
            audit_reason="Only internal",
            audit_action="request_withdrawn",
        )
        # Verify failed tx above rolled back cleanly (status still in_progress, no withdrawn row)
        async with app_db.tenant_session(ctx_a) as sv:
            row_r = (
                await sv.execute(
                    text(
                        "SELECT status, status_reason, public_status_reason "
                        "FROM student_service_requests WHERE id = :r"
                    ),
                    {"r": req_reasons},
                )
            ).one()
            assert row_r.status == "in_progress"
            assert row_r.status_reason == "Stamp missing on page 2"
            assert row_r.public_status_reason == "Stamp missing on page 2"

        # Student-visible API never exposes internal operational reasons recorded above
        stu_cli = await _login_client(app, email="student.a@alpha.edu", tenant_id=ta)
        try:
            s_det = await stu_cli.get(f"/api/v1/student-services/me/requests/{req_reasons}")
            assert s_det.status_code == 200, s_det.text
            assert "INTERNAL_STAFF_CHECK_99" not in s_det.text
            assert "Completed registrar audit" not in s_det.text
            s_hist_pub = [h["public_reason"] for h in s_det.json()["status_history"]]
            assert "Please attach signed form" in s_hist_pub
            assert "Stamp missing on page 2" in s_hist_pub
        finally:
            await stu_cli.aclose()

        # Part C: Concurrency lock barrier — revoking dual_hod's target dept_me role assignment
        #         mid-flight during CS -> ME reassignment deterministically blocks and denies.

        gate = asyncio.Event()
        w_done = asyncio.Event()
        w_pid: list[int] = []
        w_res: list[str] = []

        async def _blocker_dual() -> None:
            async with app_db.tenant_session(ctx_a) as sb:
                res = await sb.execute(
                    text(
                        "UPDATE membership_role_assignments SET revoked_at = now() "
                        "WHERE tenant_id = :ta AND id = :mra_id"
                    ),
                    {"ta": ta, "mra_id": dual_hod_me_mra_id},
                )
                assert res.rowcount == 1
                gate.set()
                while not w_pid and not w_done.is_set():
                    await asyncio.sleep(0.01)
                if w_done.is_set():
                    raise AssertionError(f"Worker finished without waiting: {w_res}")
                await _wait_for_pg_lock(app_db, ctx_a, w_pid[0], w_done, w_res)

        async def _worker_dual() -> str:
            await gate.wait()
            res = "unstarted"
            try:
                async with app_db.tenant_session(ctx_a) as sw:
                    w_pid.append(
                        int((await sw.execute(text("SELECT pg_backend_pid()"))).scalar_one())
                    )
                    await sw.execute(
                        text(
                            "UPDATE student_service_requests "
                            "SET department_id = :dme, updated_by_user_id = :act WHERE id = :rid"
                        ),
                        {"dme": dept_me, "act": dual_hod_uid, "rid": req_020s_conc},
                    )
                res = "unexpected_commit"
                return res
            except DBAPIError as err:
                res = _extract_pg_err(err)[2]
                return res
            finally:
                w_res.append(res)
                w_done.set()

        _, dual_res = await asyncio.gather(_blocker_dual(), _worker_dual())
        assert "STUDENT_SERVICE_ASSIGN_PERMISSION_DENIED" in dual_res


@pytest.mark.asyncio
async def test_ssvc_020t_complete_reason_and_snapshot_provenance() -> None:
    """Comprehensive live PostgreSQL verification of 0032 reason & snapshot provenance."""
    import json as _json

    async with _ssvc_env() as env:
        app = env["app"]
        app_db: DatabaseManager = env["app_db"]
        ta: UUID = env["tenant_alpha"]
        dept_cs: UUID = env["dept_cs"]
        dept_me: UUID = env["dept_me"]
        support_id: UUID = env["support_id"]
        admin_id: UUID = env["admin_id"]
        stu_a_id: UUID = env["student_a_id"]
        stu_a_uid: UUID = env["student_a_user_id"]

        ctx_a = TenantContext(tenant_id=ta, tenant_slug="alpha-020t", source="020t-test")

        async with app_db.tenant_session(ctx_a) as sa:
            cat_cs = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO student_service_categories "
                    "(id, tenant_id, code, name, department_id, default_priority, status) "
                    "VALUES (:cid, :ta, 'T20_CS', '020T CS Cat', :dcs, 'normal', 'active')"
                ),
                {"cid": cat_cs, "ta": ta, "dcs": dept_cs},
            )

        # 13a. Creation via HTTP API succeeds with exact history & full audit snapshot
        stu_cli = await _login_client(app, email="student.a@alpha.edu", tenant_id=ta)
        sup_cli = await _login_client(app, email="support@alpha.edu", tenant_id=ta)
        try:
            c_res = await stu_cli.post(
                "/api/v1/student-services/me/requests",
                json={
                    "category_id": str(cat_cs),
                    "subject": "020T API provenance check",
                    "description": "Verifying full creation and transition audit snapshots.",
                },
            )
            assert c_res.status_code == 201, c_res.text
            api_req_id = UUID(c_res.json()["id"])

            async with app_db.tenant_session(ctx_a) as sv:
                aud_row = (
                    await sv.execute(
                        text(
                            "SELECT action, reason, new_value_json "
                            "FROM student_service_audit_events "
                            "WHERE entity_id = :rid AND action = 'request_submitted'"
                        ),
                        {"rid": api_req_id},
                    )
                ).one()
                assert aud_row.reason is None
                assert aud_row.new_value_json["status"] == "submitted"
                assert aud_row.new_value_json["priority"] == "normal"
                assert aud_row.new_value_json["status_reason"] is None
                assert aud_row.new_value_json["public_status_reason"] is None

            # 11. Combined status + priority + distinct internal/public via API + privacy check
            tr_res = await sup_cli.post(
                f"/api/v1/student-services/requests/{api_req_id}/transition",
                json={
                    "target_status": "waiting_for_student",
                    "priority": "urgent",
                    "reason": "SECRET_020T_INTERNAL_AUDIT",
                    "student_visible_reason": "Please confirm enrollment term.",
                },
            )
            assert tr_res.status_code == 200, tr_res.text
            s_view = await stu_cli.get(f"/api/v1/student-services/me/requests/{api_req_id}")
            assert s_view.status_code == 200
            assert "SECRET_020T_INTERNAL_AUDIT" not in s_view.text
            assert s_view.json()["request"]["status_reason"] == "Please confirm enrollment term."
            assert s_view.json()["request"]["public_status_reason"] == (
                "Please confirm enrollment term."
            )
        finally:
            await stu_cli.aclose()
            await sup_cli.aclose()

        # 13b. Direct SQL INSERT NULL-reason bypass attempts rejected (history & audit)
        async def _try_sql_insert(
            *,
            hist_reason: str | None = "Submitted by student",
            hist_pub: str | None = "Submitted by student",
            aud_reason: str | None = None,
            aud_nv: dict[str, object] | None = None,
        ) -> str:
            rid = uuid.uuid4()
            rnum = f"SSR-020T-{str(rid)[:6]}"
            nv = (
                aud_nv
                if aud_nv is not None
                else {
                    "request_number": rnum,
                    "priority": "normal",
                    "status": "submitted",
                    "status_reason": None,
                    "public_status_reason": None,
                }
            )
            try:
                async with app_db.tenant_session(ctx_a) as sx:
                    await sx.execute(
                        text(
                            "INSERT INTO student_service_requests "
                            "(id, tenant_id, request_number, category_id, student_id, "
                            "requester_user_id, created_by_user_id, updated_by_user_id, "
                            "department_id, subject, description, status) VALUES "
                            "(:rid, :ta, :rn, :cid, :sid, :uid, :uid, :uid, :dcs, "
                            "'Direct SQL insert', 'Testing 0032 insert provenance', 'submitted')"
                        ),
                        {
                            "rid": rid,
                            "ta": ta,
                            "rn": rnum,
                            "cid": cat_cs,
                            "sid": stu_a_id,
                            "uid": stu_a_uid,
                            "dcs": dept_cs,
                        },
                    )
                    await sx.execute(
                        text(
                            "INSERT INTO student_service_status_history "
                            "(id, tenant_id, request_id, from_status, to_status, "
                            "actor_user_id, reason, public_reason) VALUES "
                            "(:hid, :ta, :rid, NULL, 'submitted', :uid, :hr, :hp)"
                        ),
                        {
                            "hid": uuid.uuid4(),
                            "ta": ta,
                            "rid": rid,
                            "uid": stu_a_uid,
                            "hr": hist_reason,
                            "hp": hist_pub,
                        },
                    )
                    await sx.execute(
                        text(
                            "INSERT INTO student_service_audit_events "
                            "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                            "new_value_json, reason) VALUES "
                            "(:eid, :ta, 'request', :rid, :uid, 'request_submitted', "
                            "CAST(:nv AS jsonb), :ar)"
                        ),
                        {
                            "eid": uuid.uuid4(),
                            "ta": ta,
                            "rid": rid,
                            "uid": stu_a_uid,
                            "nv": _json.dumps(nv),
                            "ar": aud_reason,
                        },
                    )
                return "ok"
            except DBAPIError as err:
                return _extract_pg_err(err)[2]

        # Arbitrary non-NULL history reason or public_reason mismatch rejected on INSERT
        assert "STUDENT_SERVICE_HISTORY_REQUIRED" in await _try_sql_insert(
            hist_reason="Forged SQL create reason"
        )
        assert "STUDENT_SERVICE_HISTORY_REQUIRED" in await _try_sql_insert(
            hist_pub="Forged public create reason"
        )
        assert "STUDENT_SERVICE_HISTORY_REQUIRED" in await _try_sql_insert(hist_pub=None)
        # Missing snapshot key / wrong JSONB type / extra audit reason rejected on INSERT
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_sql_insert(
            aud_nv={"request_number": "x", "priority": "normal", "status": "submitted"}
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_sql_insert(
            aud_reason="Arbitrary create audit reason"
        )

        # Seed a clean base ticket for UPDATE provenance tests
        sql_rid = uuid.uuid4()
        async with app_db.tenant_session(ctx_a) as sa:
            await sa.execute(
                text(
                    "INSERT INTO student_service_requests "
                    "(id, tenant_id, request_number, category_id, student_id, "
                    "requester_user_id, created_by_user_id, updated_by_user_id, "
                    "department_id, subject, description, status) VALUES "
                    "(:rid, :ta, 'SSR-020T-SQL', :cid, :sid, :uid, :uid, :uid, :dcs, "
                    "'020T SQL Ticket', 'Testing UPDATE provenance matrix', 'submitted')"
                ),
                {
                    "rid": sql_rid,
                    "ta": ta,
                    "cid": cat_cs,
                    "sid": stu_a_id,
                    "uid": stu_a_uid,
                    "dcs": dept_cs,
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO student_service_status_history "
                    "(id, tenant_id, request_id, from_status, to_status, actor_user_id, "
                    "reason, public_reason) VALUES "
                    "(:hid, :ta, :rid, NULL, 'submitted', :uid, "
                    "'Submitted by student', 'Submitted by student')"
                ),
                {"hid": uuid.uuid4(), "ta": ta, "rid": sql_rid, "uid": stu_a_uid},
            )
            await sa.execute(
                text(
                    "INSERT INTO student_service_audit_events "
                    "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                    "new_value_json) VALUES "
                    "(:eid, :ta, 'request', :rid, :uid, 'request_submitted', CAST(:nv AS jsonb))"
                ),
                {
                    "eid": uuid.uuid4(),
                    "ta": ta,
                    "rid": sql_rid,
                    "uid": stu_a_uid,
                    "nv": _json.dumps(
                        {
                            "request_number": "SSR-020T-SQL",
                            "priority": "normal",
                            "status": "submitted",
                            "status_reason": None,
                            "public_status_reason": None,
                        }
                    ),
                },
            )

        async def _try_update(
            *,
            actor: UUID = support_id,
            new_st: str = "triaged",
            sr: str | None = None,
            pr: str | None = None,
            hr: str | None = None,
            hp: str | None = None,
            ar: str | None = None,
            action: str | None = None,
            new_prio: str | None = None,
            pv_override: dict[str, object] | list[object] | None = None,
            nv_override: dict[str, object] | list[object] | None = None,
            split_audit_forge: bool = False,
            res_summary: str | None = None,
        ) -> str:
            actn = action or f"request_{new_st}"
            try:
                async with app_db.tenant_session(ctx_a) as sx:
                    cur = (
                        await sx.execute(
                            text(
                                "SELECT status, priority, status_reason, public_status_reason "
                                "FROM student_service_requests WHERE id = :rid"
                            ),
                            {"rid": sql_rid},
                        )
                    ).one()
                    extra_sql = ""
                    p: dict[str, object] = {
                        "st": new_st,
                        "sr": sr,
                        "pr": pr,
                        "act": actor,
                        "rid": sql_rid,
                    }
                    eff_prio = new_prio if new_prio is not None else cur.priority
                    if new_prio is not None:
                        extra_sql += ", priority = :prio"
                        p["prio"] = new_prio
                    if new_st == "resolved":
                        extra_sql += (
                            ", resolution_summary = :rsum, resolved_at = now(), "
                            "resolved_by_user_id = :act"
                        )
                        p["rsum"] = res_summary or "Verified in 020T suite"
                    elif new_st == "closed":
                        extra_sql += ", closed_at = now(), closed_by_user_id = :act"
                    elif new_st == "cancelled":
                        extra_sql += ", cancelled_at = now()"
                    elif new_st == "withdrawn":
                        extra_sql += ", withdrawn_at = now()"
                    elif cur.status == "resolved" and new_st == "in_progress":
                        extra_sql += ", reopen_count = reopen_count + 1, last_reopened_at = now()"

                    await sx.execute(
                        text(
                            "UPDATE student_service_requests "
                            f"SET status = :st, status_reason = :sr, "
                            f"public_status_reason = :pr, updated_by_user_id = :act{extra_sql} "
                            "WHERE id = :rid"
                        ),
                        p,
                    )
                    await sx.execute(
                        text(
                            "INSERT INTO student_service_status_history "
                            "(id, tenant_id, request_id, from_status, to_status, actor_user_id, "
                            "reason, public_reason) VALUES "
                            "(:hid, :ta, :rid, :fs, :ts, :act, :hr, :hp)"
                        ),
                        {
                            "hid": uuid.uuid4(),
                            "ta": ta,
                            "rid": sql_rid,
                            "fs": cur.status,
                            "ts": new_st,
                            "act": actor,
                            "hr": hr,
                            "hp": hp,
                        },
                    )
                    pv = (
                        pv_override
                        if pv_override is not None
                        else {
                            "status": cur.status,
                            "priority": cur.priority,
                            "status_reason": cur.status_reason,
                            "public_status_reason": cur.public_status_reason,
                        }
                    )
                    nv = (
                        nv_override
                        if nv_override is not None
                        else {
                            "status": new_st,
                            "priority": eff_prio,
                            "status_reason": sr,
                            "public_status_reason": pr,
                        }
                    )
                    if split_audit_forge:
                        # Row 1: exact snapshot, wrong reason; Row 2: wrong snapshot, exact reason
                        await sx.execute(
                            text(
                                "INSERT INTO student_service_audit_events "
                                "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                                "previous_value_json, new_value_json, reason) VALUES "
                                "(:e1, :ta, 'request', :rid, :act, :actn, "
                                "CAST(:pv AS jsonb), CAST(:nv AS jsonb), 'WRONG_SPLIT'), "
                                "(:e2, :ta, 'request', :rid, :act, :actn, "
                                "CAST(:pv AS jsonb), CAST(:bad_nv AS jsonb), :ar)"
                            ),
                            {
                                "e1": uuid.uuid4(),
                                "e2": uuid.uuid4(),
                                "ta": ta,
                                "rid": sql_rid,
                                "act": actor,
                                "actn": actn,
                                "pv": _json.dumps(pv),
                                "nv": _json.dumps(nv),
                                "bad_nv": _json.dumps(
                                    {
                                        "status": "closed",
                                        "priority": eff_prio,
                                        "status_reason": sr,
                                        "public_status_reason": pr,
                                    }
                                ),
                                "ar": ar,
                            },
                        )
                    else:
                        await sx.execute(
                            text(
                                "INSERT INTO student_service_audit_events "
                                "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                                "previous_value_json, new_value_json, reason) VALUES "
                                "(:eid, :ta, 'request', :rid, :act, :actn, "
                                "CAST(:pv AS jsonb), CAST(:nv AS jsonb), :ar)"
                            ),
                            {
                                "eid": uuid.uuid4(),
                                "ta": ta,
                                "rid": sql_rid,
                                "act": actor,
                                "actn": actn,
                                "pv": _json.dumps(pv),
                                "nv": _json.dumps(nv),
                                "ar": ar,
                            },
                        )
                return "ok"
            except DBAPIError as err:
                return _extract_pg_err(err)[2]

        # 2 & 3 & 4: History NULL / non-NULL / public reason tampering rejected
        assert "STUDENT_SERVICE_HISTORY_REQUIRED" in await _try_update(
            sr=None, pr=None, hr="Non-null sneaky history", hp=None, ar=None
        )
        assert "STUDENT_SERVICE_HISTORY_REQUIRED" in await _try_update(
            sr="Internal R1", pr=None, hr=None, hp=None, ar="Internal R1"
        )
        assert "STUDENT_SERVICE_HISTORY_REQUIRED" in await _try_update(
            sr="Internal R1", pr=None, hr="Other R2", hp=None, ar="Internal R1"
        )
        assert "STUDENT_SERVICE_HISTORY_REQUIRED" in await _try_update(
            sr="Internal R1", pr="Public P1", hr="Internal R1", hp="Internal R1", ar="Internal R1"
        )

        # 6 & 7: Missing keys, wrong JSONB types, mismatched OLD/NEW snapshots, split audit forge
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_update(
            pv_override={"status": "submitted", "priority": "normal"}
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_update(
            nv_override={"status": "triaged", "priority": "normal"}
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_update(
            nv_override={
                "status": "triaged",
                "priority": "normal",
                "status_reason": "null",
                "public_status_reason": None,
            }
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_update(
            nv_override={
                "status": "triaged",
                "priority": "normal",
                "status_reason": 12345,
                "public_status_reason": None,
            }
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_update(
            nv_override=["not", "an", "object"]
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_update(
            sr="Internal R1",
            hr="Internal R1",
            ar="Internal R1",
            pv_override={
                "status": "submitted",
                "priority": "normal",
                "status_reason": "Forged prev",
                "public_status_reason": None,
            },
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_update(
            sr="Internal R1",
            hr="Internal R1",
            ar="Internal R1",
            nv_override={
                "status": "triaged",
                "priority": "normal",
                "status_reason": "Tampered json",
                "public_status_reason": None,
            },
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_update(
            sr="Internal R1",
            pr="Public P1",
            hr="Internal R1",
            hp="Public P1",
            ar="Internal R1",
            nv_override={
                "status": "triaged",
                "priority": "normal",
                "status_reason": "Internal R1",
                "public_status_reason": "Tampered public json",
            },
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_update(
            sr="Internal R1", hr="Internal R1", ar="Internal R1", split_audit_forge=True
        )

        # 5: Audit reason mismatch rejected across every applicable action category
        for action_st, act_actor, act_name in (
            ("triaged", support_id, "request_triaged"),
            ("in_progress", support_id, "request_in_progress"),
            ("waiting_for_student", support_id, "request_waiting_for_student"),
            ("resolved", support_id, "request_resolved"),
            ("cancelled", support_id, "request_cancelled"),
            ("withdrawn", stu_a_uid, "request_withdrawn"),
        ):
            assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_update(
                actor=act_actor,
                new_st=action_st,
                sr="Valid reason text",
                pr="Valid reason text",
                hr="Valid reason text",
                hp="Valid reason text",
                ar="Mismatch audit text",
                action=act_name,
            )

        # 9 & 1 & 12: Valid lifecycle progression preserving OLD/NEW reason snapshots & priority
        # Step A: Optional triaged (NULL -> NULL)
        assert (
            await _try_update(new_st="triaged", sr=None, pr=None, hr=None, hp=None, ar=None) == "ok"
        )
        # Step B: waiting_for_student + priority urgent + separate internal & public reasons
        assert (
            await _try_update(
                new_st="waiting_for_student",
                new_prio="urgent",
                sr="INTERNAL_QUEUE_NOTE",
                pr="Please upload stamped ID",
                hr="INTERNAL_QUEUE_NOTE",
                hp="Please upload stamped ID",
                ar="INTERNAL_QUEUE_NOTE",
            )
            == "ok"
        )
        # Step C: Combined priority+status rollback check when previous_value_json has wrong OLD sr
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_update(
            actor=stu_a_uid,
            new_st="in_progress",
            sr="Uploaded ID",
            pr="Uploaded ID",
            hr="Uploaded ID",
            hp="Uploaded ID",
            ar="Uploaded ID",
            action="request_student_replied",
            pv_override={
                "status": "waiting_for_student",
                "priority": "urgent",
                "status_reason": None,
                "public_status_reason": "Please upload stamped ID",
            },
        )
        # Valid student reply
        assert (
            await _try_update(
                actor=stu_a_uid,
                new_st="in_progress",
                sr="Uploaded stamped ID",
                pr="Uploaded stamped ID",
                hr="Uploaded stamped ID",
                hp="Uploaded stamped ID",
                ar="Uploaded stamped ID",
                action="request_student_replied",
            )
            == "ok"
        )
        # Step D: Resolve with internal-only reason, then staff reopen requires reason, then close
        assert (
            await _try_update(
                new_st="resolved",
                sr="Resolved internally",
                pr=None,
                hr="Resolved internally",
                hp=None,
                ar="Resolved internally",
            )
            == "ok"
        )
        # Blank reopen reason rejected (10)
        assert "STUDENT_SERVICE_RESOLUTION_REQUIRED" in await _try_update(
            new_st="in_progress", sr="   ", pr=None, hr="   ", hp=None, ar="   "
        )
        # Optional closed transition with NULL reasons (9) succeeds even after non-NULL resolved sr
        assert (
            await _try_update(new_st="closed", sr=None, pr=None, hr=None, hp=None, ar=None) == "ok"
        )

        # 14 & 8: Verify failed attempts rolled back atomically and final row state is exact
        async with app_db.tenant_session(ctx_a) as sv:
            fin = (
                await sv.execute(
                    text(
                        "SELECT status, priority, status_reason, public_status_reason, "
                        "closed_by_user_id FROM student_service_requests WHERE id = :r"
                    ),
                    {"r": sql_rid},
                )
            ).one()
            assert fin.status == "closed"
            assert fin.priority == "urgent"
            assert fin.status_reason is None
            assert fin.public_status_reason is None
            assert fin.closed_by_user_id == support_id
            assert admin_id != support_id
            # Zero orphaned WRONG_SPLIT or Tampered audit rows
            orphan_cnt = (
                await sv.execute(
                    text(
                        "SELECT count(*) FROM student_service_audit_events "
                        "WHERE entity_id = :r AND reason IN ('WRONG_SPLIT', 'Mismatch audit text')"
                    ),
                    {"r": sql_rid},
                )
            ).scalar_one()
            assert orphan_cnt == 0
        # Also confirm no cross-dept move bypasses 0031 after 0032
        async with app_db.tenant_session(ctx_a) as sa_chk:
            prosrc_32 = (
                await sa_chk.execute(
                    text(
                        "SELECT prosrc FROM pg_proc "
                        "WHERE proname = 'campusos_enforce_ssvc_request_rules'"
                    )
                )
            ).scalar_one()
            assert "source_assign_mra_id" in prosrc_32
            assert dept_me != dept_cs


@pytest.mark.asyncio
async def test_ssvc_020u_priority_only_audit_reason_provenance() -> None:
    """Direct campusos_app PostgreSQL verification of 0033 priority-only audit reason integrity."""
    import json as _json

    async with _ssvc_env() as env:
        app_db: DatabaseManager = env["app_db"]
        ta: UUID = env["tenant_alpha"]
        tb: UUID = env["tenant_beta"]
        dept_cs: UUID = env["dept_cs"]
        support_id: UUID = env["support_id"]
        hod_cs_id: UUID = env["hod_cs_id"]
        registrar_id: UUID = env["registrar_id"]
        stu_a_id: UUID = env["student_a_id"]
        stu_a_uid: UUID = env["student_a_user_id"]

        ctx_a = TenantContext(tenant_id=ta, tenant_slug="alpha-020u", source="020u-test")

        async with app_db.tenant_session(ctx_a) as sa:
            cat_cs = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO student_service_categories "
                    "(id, tenant_id, code, name, department_id, default_priority, status) "
                    "VALUES (:cid, :ta, 'U20_CS', '020U CS Cat', :dcs, 'normal', 'active')"
                ),
                {"cid": cat_cs, "ta": ta, "dcs": dept_cs},
            )

            async def _seed_prio_ticket(
                num: str,
                *,
                status: str,
                priority: str = "normal",
                status_reason: str | None = None,
                public_status_reason: str | None = None,
            ) -> UUID:
                rid = uuid.uuid4()
                await sa.execute(
                    text(
                        "INSERT INTO student_service_requests "
                        "(id, tenant_id, request_number, category_id, student_id, "
                        "requester_user_id, created_by_user_id, updated_by_user_id, "
                        "department_id, subject, description, priority, status) VALUES "
                        "(:rid, :ta, :rn, :cid, :sid, :uid, :uid, :uid, :dcs, "
                        "'020U ticket', 'Priority audit test', :prio, 'submitted')"
                    ),
                    {
                        "rid": rid,
                        "ta": ta,
                        "rn": num,
                        "cid": cat_cs,
                        "sid": stu_a_id,
                        "uid": stu_a_uid,
                        "dcs": dept_cs,
                        "prio": priority,
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO student_service_status_history "
                        "(id, tenant_id, request_id, from_status, to_status, actor_user_id, "
                        "reason, public_reason) VALUES "
                        "(:hid, :ta, :rid, NULL, 'submitted', :uid, "
                        "'Submitted by student', 'Submitted by student')"
                    ),
                    {"hid": uuid.uuid4(), "ta": ta, "rid": rid, "uid": stu_a_uid},
                )
                await sa.execute(
                    text(
                        "INSERT INTO student_service_audit_events "
                        "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                        "new_value_json) VALUES "
                        "(:eid, :ta, 'request', :rid, :uid, "
                        "'request_submitted', CAST(:nv AS jsonb))"
                    ),
                    {
                        "eid": uuid.uuid4(),
                        "ta": ta,
                        "rid": rid,
                        "uid": stu_a_uid,
                        "nv": _json.dumps(
                            {
                                "request_number": num,
                                "priority": priority,
                                "status": "submitted",
                                "status_reason": None,
                                "public_status_reason": None,
                            }
                        ),
                    },
                )
                if status != "submitted":
                    await sa.execute(
                        text(
                            "UPDATE student_service_requests "
                            "SET status = :st, status_reason = :sr, "
                            "public_status_reason = :pr, updated_by_user_id = :sup "
                            "WHERE id = :rid"
                        ),
                        {
                            "st": status,
                            "sr": status_reason,
                            "pr": public_status_reason,
                            "sup": support_id,
                            "rid": rid,
                        },
                    )
                    await sa.execute(
                        text(
                            "INSERT INTO student_service_status_history "
                            "(id, tenant_id, request_id, from_status, to_status, actor_user_id, "
                            "reason, public_reason) VALUES "
                            "(:hid, :ta, :rid, 'submitted', :st, :sup, :sr, :pr)"
                        ),
                        {
                            "hid": uuid.uuid4(),
                            "ta": ta,
                            "rid": rid,
                            "st": status,
                            "sup": support_id,
                            "sr": status_reason,
                            "pr": public_status_reason,
                        },
                    )
                    await sa.execute(
                        text(
                            "INSERT INTO student_service_audit_events "
                            "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                            "previous_value_json, new_value_json, reason) VALUES "
                            "(:eid, :ta, 'request', :rid, :sup, :actn, "
                            "CAST(:pv AS jsonb), CAST(:nv AS jsonb), :ar)"
                        ),
                        {
                            "eid": uuid.uuid4(),
                            "ta": ta,
                            "rid": rid,
                            "sup": support_id,
                            "actn": f"request_{status}",
                            "pv": _json.dumps(
                                {
                                    "status": "submitted",
                                    "priority": priority,
                                    "status_reason": None,
                                    "public_status_reason": None,
                                }
                            ),
                            "nv": _json.dumps(
                                {
                                    "status": status,
                                    "priority": priority,
                                    "status_reason": status_reason,
                                    "public_status_reason": public_status_reason,
                                }
                            ),
                            "ar": status_reason
                            if status_reason is not None
                            else public_status_reason,
                        },
                    )
                return rid

            req_null = await _seed_prio_ticket("SSR-020U-NULL", status="triaged")
            req_int = await _seed_prio_ticket(
                "SSR-020U-INT",
                status="waiting_for_student",
                status_reason="INTERNAL_PRIORITY_CHECK",
                public_status_reason="Please attach signed form",
            )
            req_pub = await _seed_prio_ticket(
                "SSR-020U-PUB",
                status="waiting_for_student",
                status_reason=None,
                public_status_reason="Public-only waiting note",
            )

        async def _try_prio_only(
            rid: UUID,
            *,
            new_prio: str,
            audit_reason: str | None,
            actor: UUID = support_id,
            audit_actor: UUID | None = None,
            audit_action: str | None = None,
            audit_tenant: UUID | None = None,
            audit_entity: UUID | None = None,
            pv_override: dict[str, object] | None = None,
            nv_override: dict[str, object] | None = None,
            omit_audit: bool = False,
        ) -> str:
            a_act = audit_actor or actor
            a_ten = audit_tenant or ta
            a_ent = audit_entity or rid
            try:
                async with app_db.tenant_session(ctx_a) as sx:
                    cur = (
                        await sx.execute(
                            text(
                                "SELECT status, priority, status_reason, public_status_reason "
                                "FROM student_service_requests WHERE id = :rid"
                            ),
                            {"rid": rid},
                        )
                    ).one()
                    await sx.execute(
                        text(
                            "UPDATE student_service_requests "
                            "SET priority = :prio, updated_by_user_id = :act WHERE id = :rid"
                        ),
                        {"prio": new_prio, "act": actor, "rid": rid},
                    )
                    if not omit_audit:
                        pv = (
                            pv_override
                            if pv_override is not None
                            else {
                                "status": cur.status,
                                "priority": cur.priority,
                                "status_reason": cur.status_reason,
                                "public_status_reason": cur.public_status_reason,
                            }
                        )
                        nv = (
                            nv_override
                            if nv_override is not None
                            else {
                                "status": cur.status,
                                "priority": new_prio,
                                "status_reason": cur.status_reason,
                                "public_status_reason": cur.public_status_reason,
                            }
                        )
                        await sx.execute(
                            text(
                                "INSERT INTO student_service_audit_events "
                                "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                                "previous_value_json, new_value_json, reason) VALUES "
                                "(:eid, :ta, 'request', :ent, :act, :actn, "
                                "CAST(:pv AS jsonb), CAST(:nv AS jsonb), :ar)"
                            ),
                            {
                                "eid": uuid.uuid4(),
                                "ta": a_ten,
                                "ent": a_ent,
                                "act": a_act,
                                "actn": audit_action or f"request_{cur.status}",
                                "pv": _json.dumps(pv),
                                "nv": _json.dumps(nv),
                                "ar": audit_reason,
                            },
                        )
                return "ok"
            except DBAPIError as err:
                return _extract_pg_err(err)[2]

        # 4. Forged non-NULL audit reason when both request reason fields are NULL -> rejected
        for forged in ("Urgent escalation", "   ", "ok"):
            assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_prio_only(
                req_null, new_prio="urgent", audit_reason=forged
            )

        # 5. Mismatched audit reason when internal reason exists -> rejected (even public note!)
        for bad_int in ("Tampered internal reason", "Please attach signed form"):
            assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_prio_only(
                req_int, new_prio="high", audit_reason=bad_int
            )

        # 6. Mismatched audit reason when only public reason exists -> rejected
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_prio_only(
            req_pub, new_prio="high", audit_reason="Mismatched public audit"
        )

        # 7. Missing (NULL) audit reason when canonical reason is non-NULL -> rejected
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_prio_only(
            req_int, new_prio="high", audit_reason=None
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_prio_only(
            req_pub, new_prio="high", audit_reason=None
        )

        # 8. Incorrect OLD or NEW JSONB snapshot -> rejected
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_prio_only(
            req_int,
            new_prio="high",
            audit_reason="INTERNAL_PRIORITY_CHECK",
            pv_override={
                "status": "waiting_for_student",
                "priority": "low",
                "status_reason": "INTERNAL_PRIORITY_CHECK",
                "public_status_reason": "Please attach signed form",
            },
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_prio_only(
            req_int,
            new_prio="high",
            audit_reason="INTERNAL_PRIORITY_CHECK",
            nv_override={
                "status": "waiting_for_student",
                "priority": "high",
                "status_reason": "INTERNAL_PRIORITY_CHECK",
            },
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_prio_only(
            req_null,
            new_prio="high",
            audit_reason=None,
            nv_override={
                "status": "triaged",
                "priority": "low",
                "status_reason": None,
                "public_status_reason": None,
            },
        )

        # 9. Wrong actor, wrong action, wrong entity, cross-tx audit row -> rejected
        assert "STUDENT_SERVICE_ACTOR_PERMISSION_DENIED" in await _try_prio_only(
            req_null, new_prio="urgent", audit_reason=None, actor=registrar_id
        )
        assert "STUDENT_SERVICE_ACTOR_PERMISSION_DENIED" in await _try_prio_only(
            req_null, new_prio="urgent", audit_reason=None, actor=stu_a_uid
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_prio_only(
            req_null, new_prio="urgent", audit_reason=None, actor=hod_cs_id, audit_actor=support_id
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_prio_only(
            req_null, new_prio="urgent", audit_reason=None, audit_action="request_escalated"
        )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_prio_only(
            req_null, new_prio="urgent", audit_reason=None, audit_entity=req_int
        )
        err_ten = await _try_prio_only(
            req_null, new_prio="urgent", audit_reason=None, audit_tenant=tb
        )
        assert "row-level security" in err_ten or "STUDENT_SERVICE_" in err_ten
        # Pre-seeded audit row from earlier tx cannot satisfy priority-only update in new tx
        async with app_db.tenant_session(ctx_a) as sx:
            await sx.execute(
                text(
                    "INSERT INTO student_service_audit_events "
                    "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                    "previous_value_json, new_value_json, reason) VALUES "
                    "(:eid, :ta, 'request', :rid, :sup, 'request_triaged', "
                    "CAST(:pv AS jsonb), CAST(:nv AS jsonb), NULL)"
                ),
                {
                    "eid": uuid.uuid4(),
                    "ta": ta,
                    "rid": req_null,
                    "sup": support_id,
                    "pv": _json.dumps(
                        {
                            "status": "triaged",
                            "priority": "normal",
                            "status_reason": None,
                            "public_status_reason": None,
                        }
                    ),
                    "nv": _json.dumps(
                        {
                            "status": "triaged",
                            "priority": "urgent",
                            "status_reason": None,
                            "public_status_reason": None,
                        }
                    ),
                },
            )
        assert "STUDENT_SERVICE_AUDIT_REQUIRED" in await _try_prio_only(
            req_null, new_prio="urgent", audit_reason=None, omit_audit=True
        )

        # Verify failed transactions rolled back completely (priority unchanged, 0 extra rows)
        async with app_db.tenant_session(ctx_a) as sv:
            rows = (
                await sv.execute(
                    text(
                        "SELECT id, priority, status_reason, public_status_reason "
                        "FROM student_service_requests WHERE id IN (:r1, :r2, :r3)"
                    ),
                    {"r1": req_null, "r2": req_int, "r3": req_pub},
                )
            ).all()
            by_id = {r.id: r for r in rows}
            assert by_id[req_null].priority == "normal"
            assert by_id[req_int].priority == "normal"
            assert by_id[req_pub].priority == "normal"
            forged_cnt = (
                await sv.execute(
                    text(
                        "SELECT count(*) FROM student_service_audit_events "
                        "WHERE entity_id IN (:r1, :r2, :r3) "
                        "AND reason IN ('Urgent escalation', 'Tampered internal reason', "
                        "'Mismatched public audit')"
                    ),
                    {"r1": req_null, "r2": req_int, "r3": req_pub},
                )
            ).scalar_one()
            assert forged_cnt == 0

        # 1, 2 & 3: Valid priority-only updates across all 3 canonical reason states succeed
        assert await _try_prio_only(req_null, new_prio="urgent", audit_reason=None) == "ok"
        assert (
            await _try_prio_only(req_int, new_prio="high", audit_reason="INTERNAL_PRIORITY_CHECK")
            == "ok"
        )
        assert (
            await _try_prio_only(
                req_pub, new_prio="urgent", audit_reason="Public-only waiting note"
            )
            == "ok"
        )

        # 10. Combined status + priority transition remains valid with exact history/audit
        async with app_db.tenant_session(ctx_a) as sx:
            await sx.execute(
                text(
                    "UPDATE student_service_requests "
                    "SET status = 'in_progress', priority = 'high', "
                    "status_reason = 'Re-evaluating priority', "
                    "public_status_reason = 'Reviewing updated urgency', "
                    "updated_by_user_id = :sup WHERE id = :rid"
                ),
                {"sup": support_id, "rid": req_null},
            )
            await sx.execute(
                text(
                    "INSERT INTO student_service_status_history "
                    "(id, tenant_id, request_id, from_status, to_status, actor_user_id, "
                    "reason, public_reason) VALUES "
                    "(:hid, :ta, :rid, 'triaged', 'in_progress', :sup, "
                    "'Re-evaluating priority', 'Reviewing updated urgency')"
                ),
                {"hid": uuid.uuid4(), "ta": ta, "rid": req_null, "sup": support_id},
            )
            await sx.execute(
                text(
                    "INSERT INTO student_service_audit_events "
                    "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                    "previous_value_json, new_value_json, reason) VALUES "
                    "(:eid, :ta, 'request', :rid, :sup, 'request_in_progress', "
                    "CAST(:pv AS jsonb), CAST(:nv AS jsonb), 'Re-evaluating priority')"
                ),
                {
                    "eid": uuid.uuid4(),
                    "ta": ta,
                    "rid": req_null,
                    "sup": support_id,
                    "pv": _json.dumps(
                        {
                            "status": "triaged",
                            "priority": "urgent",
                            "status_reason": None,
                            "public_status_reason": None,
                        }
                    ),
                    "nv": _json.dumps(
                        {
                            "status": "in_progress",
                            "priority": "high",
                            "status_reason": "Re-evaluating priority",
                            "public_status_reason": "Reviewing updated urgency",
                        }
                    ),
                },
            )

        async with app_db.tenant_session(ctx_a) as sv:
            fin_rows = (
                await sv.execute(
                    text(
                        "SELECT id, status, priority, status_reason, public_status_reason "
                        "FROM student_service_requests WHERE id IN (:r1, :r2, :r3)"
                    ),
                    {"r1": req_null, "r2": req_int, "r3": req_pub},
                )
            ).all()
            fin_by_id = {r.id: r for r in fin_rows}
            assert fin_by_id[req_null].status == "in_progress"
            assert fin_by_id[req_null].priority == "high"
            assert fin_by_id[req_int].priority == "high"
            assert fin_by_id[req_pub].priority == "urgent"
