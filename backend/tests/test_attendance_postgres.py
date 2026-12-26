import asyncio
import os
import subprocess
import sys
import uuid
from contextlib import AsyncExitStack
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.config import Settings
from app.core.tenancy import TenantContext
from app.database.disposable_guard import verify_disposable_connection_pair
from app.database.session import DatabaseManager
from app.main import create_app

pytestmark = pytest.mark.postgres

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_SECRET = "campusos-attendance-postgres-security-secret-2026"

ATTENDANCE_TABLES = (
    "attendance_sessions",
    "attendance_records",
    "attendance_audit_events",
)


def _require_live_postgres_settings() -> tuple[str, str]:
    runtime_url = os.getenv("TEST_DATABASE_URL", "").strip()
    migration_url = os.getenv("TEST_MIGRATION_DATABASE_URL", "").strip()
    if not runtime_url or not migration_url:
        pytest.fail(
            "BLOCKED: TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL must be set for "
            "live PostgreSQL attendance security tests."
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
    orig = getattr(exc, "orig", None)
    cause = getattr(orig, "__cause__", None)
    return getattr(cause, "sqlstate", None) or getattr(orig, "sqlstate", None)


def _extract_pg_constraint(exc: DBAPIError) -> str | None:
    orig = getattr(exc, "orig", None)
    cause = getattr(orig, "__cause__", None)
    return getattr(cause, "constraint_name", None) or getattr(orig, "constraint_name", None)


async def _bootstrap_session(
    mig_db: DatabaseManager,
    *,
    user_id: UUID,
    tenant_id: UUID,
    membership_id: UUID,
    session_token: str,
    csrf_token: str,
) -> None:
    from app.modules.auth.service import hash_secret_token

    now = datetime.now(UTC)
    async with mig_db.unscoped_session() as s:
        await s.execute(
            text(
                "INSERT INTO user_sessions "
                "(id, user_id, token_hash, csrf_token_hash, active_tenant_id, "
                "active_membership_id, expires_at, idle_expires_at, last_seen_at) "
                "VALUES (:sid, :uid, :th, :ch, :tid, :mid, "
                "now() + interval '1 day', now() + interval '4 hours', :now)"
            ),
            {
                "sid": uuid.uuid4(),
                "uid": user_id,
                "th": hash_secret_token(session_token, TEST_SECRET),
                "ch": hash_secret_token(csrf_token, TEST_SECRET),
                "tid": tenant_id,
                "mid": membership_id,
                "now": now,
            },
        )


def _auth_client(app, *, session_token: str, csrf_token: str) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
        cookies={"campusos_session": session_token, "campusos_csrf": csrf_token},
        headers={"X-CSRF-Token": csrf_token},
    )


def _next_weekday(start: date, target_weekday: int) -> date:
    delta = (target_weekday - start.weekday()) % 7
    return start + timedelta(days=delta)


async def test_attendance_rls_grants_lifecycle_faculty_isolation_and_concurrency() -> None:
    runtime_url, migration_url = _require_live_postgres_settings()

    mig_db = DatabaseManager(
        Settings(
            APP_ENV="test",
            TEST_DATABASE_URL=migration_url,
            TEST_MIGRATION_DATABASE_URL=None,
            DB_POOL_SIZE=2,
            DB_MAX_OVERFLOW=0,
        )
    )
    app_db = DatabaseManager(
        Settings(
            APP_ENV="test",
            TEST_DATABASE_URL=runtime_url,
            TEST_MIGRATION_DATABASE_URL=migration_url,
            DB_POOL_SIZE=8,
            DB_MAX_OVERFLOW=4,
            DB_STATEMENT_CACHE_SIZE=0,
        )
    )
    app = create_app(
        Settings(
            APP_ENV="test",
            TEST_DATABASE_URL=runtime_url,
            TEST_MIGRATION_DATABASE_URL=migration_url,
            SESSION_SECRET=TEST_SECRET,
            DB_POOL_SIZE=8,
            DB_MAX_OVERFLOW=4,
            DB_STATEMENT_CACHE_SIZE=0,
        )
    )
    app.state.db_manager = app_db

    try:
        await verify_disposable_connection_pair(mig_db, app_db)
        _run_alembic(migration_url, "upgrade", "head")

        async with mig_db.unscoped_session() as s:
            await s.execute(
                text(
                    "TRUNCATE TABLE attendance_audit_events, attendance_records, "
                    "attendance_sessions, timetable_sessions, timetables, academic_rooms, "
                    "course_registrations, course_sections, course_offerings, "
                    "student_academic_associations, students, student_number_counters, "
                    "application_status_history, applications, applicants, "
                    "admission_cycle_programs, admission_cycles, program_curricula, courses, "
                    "programs, academic_terms, academic_years, authz_audit_events, "
                    "membership_role_assignments, membership_invitations, "
                    "institutional_memberships, departments, platform_role_assignments, "
                    "auth_audit_events, user_sessions, user_credentials, users, "
                    "tenant_settings, tenant_profiles, tenants CASCADE;"
                )
            )

            # 1. Verify RLS forced & least-privilege grants
            rls_rows = (
                await s.execute(
                    text(
                        "SELECT relname, relrowsecurity, relforcerowsecurity "
                        "FROM pg_class WHERE relname = ANY(:tbls)"
                    ),
                    {"tbls": list(ATTENDANCE_TABLES)},
                )
            ).all()
            assert {r[0] for r in rls_rows} == set(ATTENDANCE_TABLES)
            assert all(r[1] and r[2] for r in rls_rows)

            grants = (
                await s.execute(
                    text(
                        "SELECT table_name, privilege_type "
                        "FROM information_schema.role_table_grants "
                        "WHERE grantee = 'campusos_app' AND table_name = ANY(:tbls)"
                    ),
                    {"tbls": list(ATTENDANCE_TABLES)},
                )
            ).all()
            grant_map: dict[str, set[str]] = {t: set() for t in ATTENDANCE_TABLES}
            for tbl, priv in grants:
                grant_map[tbl].add(priv)
            assert grant_map["attendance_sessions"] == {"SELECT", "INSERT", "UPDATE"}
            assert grant_map["attendance_records"] == {"SELECT", "INSERT", "UPDATE"}
            assert grant_map["attendance_audit_events"] == {"SELECT", "INSERT"}

            role_rows = (await s.execute(text("SELECT key, id FROM roles"))).all()
            roles = {str(k): v for k, v in role_rows}

            tenant_a = uuid.uuid4()
            tenant_b = uuid.uuid4()
            dept_cs = uuid.uuid4()
            dept_me = uuid.uuid4()
            dept_beta = uuid.uuid4()

            await s.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'Alpha University', 'alpha-att', 'IN', 'active'), "
                    "(:tb, 'Beta University', 'beta-att', 'IN', 'active')"
                ),
                {"ta": tenant_a, "tb": tenant_b},
            )

            u_reg = uuid.uuid4()
            u_hod_cs = uuid.uuid4()
            u_hod_me = uuid.uuid4()
            u_fac_a = uuid.uuid4()
            u_fac_b = uuid.uuid4()
            u_stu_1 = uuid.uuid4()
            u_beta = uuid.uuid4()

            for uid, email, name in (
                (u_reg, "reg@alpha.edu", "Alpha Registrar"),
                (u_hod_cs, "hod.cs@alpha.edu", "HOD CS"),
                (u_hod_me, "hod.me@alpha.edu", "HOD ME"),
                (u_fac_a, "faculty.a@alpha.edu", "Prof. Priya A"),
                (u_fac_b, "faculty.b@alpha.edu", "Prof. Vikram B"),
                (u_stu_1, "student.1@alpha.edu", "Student One"),
                (u_beta, "admin@beta.edu", "Beta Admin"),
            ):
                await s.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:uid, :em, :fn, 'active', true)"
                    ),
                    {"uid": uid, "em": email, "fn": name},
                )

        # Seed Tenant A structures via app_db tenant session
        m_reg = uuid.uuid4()
        m_hod_cs = uuid.uuid4()
        m_hod_me = uuid.uuid4()
        m_fac_a = uuid.uuid4()
        m_fac_b = uuid.uuid4()
        m_stu_1 = uuid.uuid4()
        m_beta = uuid.uuid4()

        year_id = uuid.uuid4()
        term_id = uuid.uuid4()
        prog_cs = uuid.uuid4()
        course_cs301 = uuid.uuid4()
        course_cs302 = uuid.uuid4()
        offering_301 = uuid.uuid4()
        offering_302 = uuid.uuid4()
        sec_301a = uuid.uuid4()
        sec_302a = uuid.uuid4()
        room_id = uuid.uuid4()
        tt_pub_id = uuid.uuid4()
        tt_draft_id = uuid.uuid4()
        tt_sess_pub_a = uuid.uuid4()
        tt_sess_pub_b = uuid.uuid4()
        tt_sess_draft = uuid.uuid4()

        stu_1_id = uuid.uuid4()
        stu_2_id = uuid.uuid4()
        stu_3_dropped_id = uuid.uuid4()
        reg_1_id = uuid.uuid4()
        reg_2_id = uuid.uuid4()
        reg_3_dropped_id = uuid.uuid4()

        term_start = date(2029, 8, 1)
        term_end = date(2029, 12, 20)
        first_monday = _next_weekday(term_start, 0)
        second_monday = first_monday + timedelta(days=7)
        first_tuesday = _next_weekday(term_start, 1)

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="alpha-att", source="test")
        ) as sa_conn:
            await sa_conn.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:dcs, :t, 'CS', 'Computer Science', 'active'), "
                    "(:dme, :t, 'ME', 'Mechanical Engineering', 'active')"
                ),
                {"dcs": dept_cs, "dme": dept_me, "t": tenant_a},
            )
            for mid, uid, rk, sc_type, sc_id in (
                (m_reg, u_reg, "registrar", "INSTITUTION", None),
                (m_hod_cs, u_hod_cs, "department_head", "DEPARTMENT", dept_cs),
                (m_hod_me, u_hod_me, "department_head", "DEPARTMENT", dept_me),
                (m_fac_a, u_fac_a, "faculty", "DEPARTMENT", dept_cs),
                (m_fac_b, u_fac_b, "faculty", "DEPARTMENT", dept_cs),
                (m_stu_1, u_stu_1, "student", "SELF", u_stu_1),
            ):
                await sa_conn.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at) "
                        "VALUES (:mid, :t, :uid, 'active', now())"
                    ),
                    {"mid": mid, "t": tenant_a, "uid": uid},
                )
                await sa_conn.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:aid, :t, :mid, :rid, :st, :sid)"
                    ),
                    {
                        "aid": uuid.uuid4(),
                        "t": tenant_a,
                        "mid": mid,
                        "rid": roles[rk],
                        "st": sc_type,
                        "sid": sc_id,
                    },
                )

            await sa_conn.execute(
                text(
                    "INSERT INTO academic_years "
                    "(id, tenant_id, name, code, start_date, end_date, status) VALUES "
                    "(:y, :t, '2029-2030', 'AY2029', :sd, :ed, 'active')"
                ),
                {"y": year_id, "t": tenant_a, "sd": date(2029, 7, 1), "ed": date(2030, 6, 30)},
            )
            await sa_conn.execute(
                text(
                    "INSERT INTO academic_terms "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, status) "
                    "VALUES (:tm, :t, :y, 'Monsoon 2029', 'MON2029', :sd, :ed, 'active')"
                ),
                {"tm": term_id, "t": tenant_a, "y": year_id, "sd": term_start, "ed": term_end},
            )
            await sa_conn.execute(
                text(
                    "INSERT INTO programs "
                    "(id, tenant_id, department_id, name, code, degree_type, "
                    "duration_semesters, status) "
                    "VALUES (:p, :t, :d, 'B.Tech CS', 'BTCS', 'undergraduate', 8, 'active')"
                ),
                {"p": prog_cs, "t": tenant_a, "d": dept_cs},
            )
            await sa_conn.execute(
                text(
                    "INSERT INTO courses (id, tenant_id, department_id, code, title, credits, "
                    "course_type, status) VALUES "
                    "(:c1, :t, :d, 'CS301', 'Algorithms', 4, 'core', 'active'), "
                    "(:c2, :t, :d, 'CS302', 'Systems', 4, 'core', 'active')"
                ),
                {"c1": course_cs301, "c2": course_cs302, "t": tenant_a, "d": dept_cs},
            )
            await sa_conn.execute(
                text(
                    "INSERT INTO course_offerings "
                    "(id, tenant_id, department_id, course_id, academic_year_id, "
                    "academic_term_id, program_id, status) VALUES "
                    "(:o1, :t, :d, :c1, :y, :tm, :p, 'open'), "
                    "(:o2, :t, :d, :c2, :y, :tm, :p, 'open')"
                ),
                {
                    "o1": offering_301,
                    "o2": offering_302,
                    "t": tenant_a,
                    "d": dept_cs,
                    "c1": course_cs301,
                    "c2": course_cs302,
                    "y": year_id,
                    "tm": term_id,
                    "p": prog_cs,
                },
            )
            await sa_conn.execute(
                text(
                    "INSERT INTO course_sections "
                    "(id, tenant_id, offering_id, section_code, section_name, "
                    "max_capacity, current_enrollment, status, faculty_user_id) VALUES "
                    "(:s1, :t, :o1, 'SEC-A', 'Section A', 60, 2, 'open', :fa), "
                    "(:s2, :t, :o2, 'SEC-B', 'Section B', 60, 1, 'open', :fb)"
                ),
                {
                    "s1": sec_301a,
                    "s2": sec_302a,
                    "t": tenant_a,
                    "o1": offering_301,
                    "o2": offering_302,
                    "fa": u_fac_a,
                    "fb": u_fac_b,
                },
            )

            # Seed cycle/applicants/applications/students cleanly
            cyc_id = uuid.uuid4()
            await sa_conn.execute(
                text(
                    "INSERT INTO admission_cycles "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                    "application_open_date, application_close_date, status, form_schema, "
                    "application_seq) "
                    "VALUES (:cy, :t, :y, 'Cycle 2029', 'CY2029', :sd, :ed, "
                    ":sd, :ed, 'open', '{\"fields\": []}'::jsonb, 10)"
                ),
                {
                    "cy": cyc_id,
                    "t": tenant_a,
                    "y": year_id,
                    "sd": term_start,
                    "ed": term_end,
                },
            )
            await sa_conn.execute(
                text(
                    "INSERT INTO admission_cycle_programs "
                    "(id, tenant_id, cycle_id, program_id, intake_capacity) "
                    "VALUES (:id, :t, :cy, :p, 100)"
                ),
                {"id": uuid.uuid4(), "t": tenant_a, "cy": cyc_id, "p": prog_cs},
            )

            for idx, (st_id, uid_link, stu_num, full_name, email) in enumerate(
                [
                    (stu_1_id, u_stu_1, "STU-2029-000001", "Aarav Sharma", "aarav@alpha.edu"),
                    (stu_2_id, None, "STU-2029-000002", "Diya Patel", "diya@alpha.edu"),
                    (
                        stu_3_dropped_id,
                        None,
                        "STU-2029-000003",
                        "Kabir Dropped",
                        "kabir@alpha.edu",
                    ),
                ],
                start=1,
            ):
                ap_id = uuid.uuid4()
                app_id = uuid.uuid4()
                await sa_conn.execute(
                    text(
                        "INSERT INTO applicants "
                        "(id, tenant_id, full_name, normalized_email, status) "
                        "VALUES (:id, :t, :fn, :em, 'active')"
                    ),
                    {"id": ap_id, "t": tenant_a, "fn": full_name, "em": email},
                )
                await sa_conn.execute(
                    text(
                        "INSERT INTO applications "
                        "(id, tenant_id, cycle_id, applicant_id, program_id, "
                        "application_number, status, submitted_data) "
                        "VALUES (:id, :t, :cy, :ap, :p, :num, 'approved', '{}'::jsonb)"
                    ),
                    {
                        "id": app_id,
                        "t": tenant_a,
                        "cy": cyc_id,
                        "ap": ap_id,
                        "p": prog_cs,
                        "num": f"APP-2029-000{idx}",
                    },
                )
                await sa_conn.execute(
                    text(
                        "INSERT INTO students "
                        "(id, tenant_id, student_number, admission_application_id, "
                        "applicant_id, user_id, preferred_name, institutional_email, "
                        "status, enrolled_at) "
                        "VALUES (:id, :t, :snum, :app, :ap, :uid, :fn, :em, 'enrolled', now())"
                    ),
                    {
                        "id": st_id,
                        "t": tenant_a,
                        "snum": stu_num,
                        "app": app_id,
                        "ap": ap_id,
                        "uid": uid_link,
                        "fn": full_name,
                        "em": email,
                    },
                )
                await sa_conn.execute(
                    text(
                        "INSERT INTO student_academic_associations "
                        "(id, tenant_id, student_id, department_id, program_id, "
                        "academic_year_id, academic_term_id, cohort_label, "
                        "academic_status, is_primary, effective_from) "
                        "VALUES (:id, :t, :st, :d, :p, :y, :tm, 'COHORT-2029', "
                        "'active', true, :ef)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "t": tenant_a,
                        "st": st_id,
                        "d": dept_cs,
                        "p": prog_cs,
                        "y": year_id,
                        "tm": term_id,
                        "ef": term_start,
                    },
                )

            # Active + dropped course registrations in CS301 SEC-A
            await sa_conn.execute(
                text(
                    "INSERT INTO course_registrations "
                    "(id, tenant_id, student_id, offering_id, section_id, status, registered_at) "
                    "VALUES "
                    "(:r1, :t, :s1, :o1, :sec1, 'registered', now()), "
                    "(:r2, :t, :s2, :o1, :sec1, 'registered', now()), "
                    "(:r3, :t, :s3, :o1, :sec1, 'dropped', now())"
                ),
                {
                    "r1": reg_1_id,
                    "r2": reg_2_id,
                    "r3": reg_3_dropped_id,
                    "t": tenant_a,
                    "s1": stu_1_id,
                    "s2": stu_2_id,
                    "s3": stu_3_dropped_id,
                    "o1": offering_301,
                    "sec1": sec_301a,
                },
            )

            await sa_conn.execute(
                text(
                    "INSERT INTO academic_rooms "
                    "(id, tenant_id, department_id, room_code, room_name, capacity, "
                    "room_type, status) "
                    "VALUES (:rm, :t, :d, 'AB-101', 'Main Hall', 80, 'lecture_hall', 'active')"
                ),
                {"rm": room_id, "t": tenant_a, "d": dept_cs},
            )

            # Insert both timetables as 'draft' first (trigger enforces draft-only session writes),
            # add sessions, then publish v1.
            await sa_conn.execute(
                text(
                    "INSERT INTO timetables "
                    "(id, tenant_id, academic_year_id, academic_term_id, department_id, "
                    "program_id, version_number, name, status, timezone, "
                    "effective_start_date, effective_end_date) VALUES "
                    "(:tp, :t, :y, :tm, :d, :p, 1, 'CS Published v1', 'draft', "
                    "'Asia/Kolkata', :sd, :ed), "
                    "(:td, :t, :y, :tm, :d, :p, 2, 'CS Draft v2', 'draft', "
                    "'Asia/Kolkata', :sd, :ed)"
                ),
                {
                    "tp": tt_pub_id,
                    "td": tt_draft_id,
                    "t": tenant_a,
                    "y": year_id,
                    "tm": term_id,
                    "d": dept_cs,
                    "p": prog_cs,
                    "sd": term_start,
                    "ed": term_end,
                },
            )

            await sa_conn.execute(
                text(
                    "INSERT INTO timetable_sessions "
                    "(id, tenant_id, timetable_id, course_offering_id, course_section_id, "
                    "faculty_user_id, room_id, day_of_week, start_time, end_time, "
                    "effective_start_date, effective_end_date, session_type) VALUES "
                    "(:tsa, :t, :tp, :o1, :sec1, :fa, :rm, 'monday', :st1, :et1, "
                    ":sd, :ed, 'lecture'), "
                    "(:tsb, :t, :tp, :o2, :sec2, :fb, :rm, 'tuesday', :st1, :et1, "
                    ":sd, :ed, 'lecture'), "
                    "(:tsd, :t, :td, :o1, :sec1, :fa, :rm, 'wednesday', :st1, :et1, "
                    ":sd, :ed, 'lecture')"
                ),
                {
                    "tsa": tt_sess_pub_a,
                    "tsb": tt_sess_pub_b,
                    "tsd": tt_sess_draft,
                    "t": tenant_a,
                    "tp": tt_pub_id,
                    "td": tt_draft_id,
                    "o1": offering_301,
                    "o2": offering_302,
                    "sec1": sec_301a,
                    "sec2": sec_302a,
                    "fa": u_fac_a,
                    "fb": u_fac_b,
                    "rm": room_id,
                    "st1": time(9, 0),
                    "et1": time(10, 0),
                    "sd": term_start,
                    "ed": term_end,
                },
            )
            await sa_conn.execute(
                text(
                    "UPDATE timetables SET status = 'published', published_at = now() "
                    "WHERE id = :tp AND tenant_id = :t"
                ),
                {"tp": tt_pub_id, "t": tenant_a},
            )

        # Seed Tenant B admin
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_b, tenant_slug="beta-att", source="test")
        ) as sb_conn:
            await sb_conn.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) "
                    "VALUES (:db, :t, 'GEN', 'General', 'active')"
                ),
                {"db": dept_beta, "t": tenant_b},
            )
            await sb_conn.execute(
                text(
                    "INSERT INTO institutional_memberships "
                    "(id, tenant_id, user_id, status, starts_at) "
                    "VALUES (:mid, :t, :uid, 'active', now())"
                ),
                {"mid": m_beta, "t": tenant_b, "uid": u_beta},
            )
            await sb_conn.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                    "VALUES (:aid, :t, :mid, :rid, 'INSTITUTION', NULL)"
                ),
                {
                    "aid": uuid.uuid4(),
                    "t": tenant_b,
                    "mid": m_beta,
                    "rid": roles["university_admin"],
                },
            )

        for uid, tid, mid, tok in (
            (u_reg, tenant_a, m_reg, "sess-reg"),
            (u_hod_cs, tenant_a, m_hod_cs, "sess-hod-cs"),
            (u_hod_me, tenant_a, m_hod_me, "sess-hod-me"),
            (u_fac_a, tenant_a, m_fac_a, "sess-fac-a"),
            (u_fac_b, tenant_a, m_fac_b, "sess-fac-b"),
            (u_stu_1, tenant_a, m_stu_1, "sess-stu-1"),
            (u_beta, tenant_b, m_beta, "sess-beta"),
        ):
            await _bootstrap_session(
                mig_db,
                user_id=uid,
                tenant_id=tid,
                membership_id=mid,
                session_token=tok,
                csrf_token=f"csrf-{tok}",
            )

        async with AsyncExitStack() as stack:
            c_reg = await stack.enter_async_context(
                _auth_client(app, session_token="sess-reg", csrf_token="csrf-sess-reg")
            )
            c_hod_cs = await stack.enter_async_context(
                _auth_client(app, session_token="sess-hod-cs", csrf_token="csrf-sess-hod-cs")
            )
            c_hod_me = await stack.enter_async_context(
                _auth_client(app, session_token="sess-hod-me", csrf_token="csrf-sess-hod-me")
            )
            c_fac_a = await stack.enter_async_context(
                _auth_client(app, session_token="sess-fac-a", csrf_token="csrf-sess-fac-a")
            )
            c_fac_b = await stack.enter_async_context(
                _auth_client(app, session_token="sess-fac-b", csrf_token="csrf-sess-fac-b")
            )
            c_stu_1 = await stack.enter_async_context(
                _auth_client(app, session_token="sess-stu-1", csrf_token="csrf-sess-stu-1")
            )
            c_beta = await stack.enter_async_context(
                _auth_client(app, session_token="sess-beta", csrf_token="csrf-sess-beta")
            )

            # 2. Scheduled occurrences: Faculty A sees own; HOD CS sees both; HOD ME/Beta see 0
            r_occ_fa = await c_fac_a.get(
                f"/api/v1/attendance/occurrences?from_date={first_monday}&to_date={first_tuesday}"
            )
            assert r_occ_fa.status_code == 200
            assert r_occ_fa.json()["total"] == 1
            assert r_occ_fa.json()["items"][0]["timetable_session_id"] == str(tt_sess_pub_a)
            assert r_occ_fa.json()["items"][0]["eligible_student_count"] == 2
            assert r_occ_fa.json()["items"][0]["can_open"] is True

            r_occ_hod = await c_hod_cs.get(
                f"/api/v1/attendance/occurrences?from_date={first_monday}&to_date={first_tuesday}"
            )
            assert r_occ_hod.status_code == 200
            assert r_occ_hod.json()["total"] == 2

            r_occ_me = await c_hod_me.get(
                f"/api/v1/attendance/occurrences?from_date={first_monday}&to_date={first_tuesday}"
            )
            assert r_occ_me.status_code == 200
            assert r_occ_me.json()["total"] == 0

            r_occ_beta = await c_beta.get(
                f"/api/v1/attendance/occurrences?from_date={first_monday}&to_date={first_tuesday}"
            )
            assert r_occ_beta.status_code == 200
            assert r_occ_beta.json()["total"] == 0

            # 3. Occurrence validation: draft timetable, wrong weekday, out of range rejected
            assert (
                await c_fac_a.post(
                    "/api/v1/attendance/sessions",
                    json={
                        "timetable_session_id": str(tt_sess_draft),
                        "occurrence_date": _next_weekday(term_start, 2).isoformat(),
                    },
                )
            ).status_code == 409

            assert (
                await c_fac_a.post(
                    "/api/v1/attendance/sessions",
                    json={
                        "timetable_session_id": str(tt_sess_pub_a),
                        "occurrence_date": first_tuesday.isoformat(),
                    },
                )
            ).status_code == 422

            assert (
                await c_fac_a.post(
                    "/api/v1/attendance/sessions",
                    json={
                        "timetable_session_id": str(tt_sess_pub_a),
                        "occurrence_date": (term_start - timedelta(days=20)).isoformat(),
                    },
                )
            ).status_code == 422

            # Unassigned faculty B (same CS department!) cannot open Faculty A's session
            r_unassigned = await c_fac_b.post(
                "/api/v1/attendance/sessions",
                json={
                    "timetable_session_id": str(tt_sess_pub_a),
                    "occurrence_date": first_monday.isoformat(),
                },
            )
            assert r_unassigned.status_code == 403
            assert r_unassigned.json()["code"] == "ATTENDANCE_FACULTY_NOT_ASSIGNED"

            # 4. Concurrent session opening race -> 1 wins (201), 1 conflicts (409)
            r1, r2 = await asyncio.gather(
                c_fac_a.post(
                    "/api/v1/attendance/sessions",
                    json={
                        "timetable_session_id": str(tt_sess_pub_a),
                        "occurrence_date": first_monday.isoformat(),
                    },
                ),
                c_hod_cs.post(
                    "/api/v1/attendance/sessions",
                    json={
                        "timetable_session_id": str(tt_sess_pub_a),
                        "occurrence_date": first_monday.isoformat(),
                    },
                ),
            )
            statuses = sorted([r1.status_code, r2.status_code])
            assert statuses == [201, 409]
            winner = r1 if r1.status_code == 201 else r2
            sess_data = winner.json()
            sess_id = sess_data["id"]

            # Never auto-marks absent on session creation!
            assert sess_data["status"] == "open"
            assert sess_data["summary"]["eligible_count"] == 2
            assert sess_data["summary"]["marked_count"] == 0
            assert sess_data["summary"]["unmarked_count"] == 2
            assert sess_data["summary"]["absent_count"] == 0

            # Faculty B & HOD ME & Tenant Beta denied on Faculty A's opened session
            assert (await c_fac_b.get(f"/api/v1/attendance/sessions/{sess_id}")).status_code == 403
            assert (await c_hod_me.get(f"/api/v1/attendance/sessions/{sess_id}")).status_code == 403
            assert (await c_beta.get(f"/api/v1/attendance/sessions/{sess_id}")).status_code == 404

            # Dropped / unregistered student rejected
            r_dropped_mark = await c_fac_a.put(
                f"/api/v1/attendance/sessions/{sess_id}/records",
                json={"records": [{"student_id": str(stu_3_dropped_id), "status": "present"}]},
            )
            assert r_dropped_mark.status_code == 422
            assert r_dropped_mark.json()["code"] == "STUDENT_NOT_ELIGIBLE_FOR_SESSION"

            # Incomplete submission rejected (only 1 of 2 marked)
            assert (
                await c_fac_a.put(
                    f"/api/v1/attendance/sessions/{sess_id}/records",
                    json={"records": [{"student_id": str(stu_1_id), "status": "present"}]},
                )
            ).status_code == 200
            r_incomplete = await c_fac_a.post(f"/api/v1/attendance/sessions/{sess_id}/submit")
            assert r_incomplete.status_code == 422
            assert r_incomplete.json()["code"] == "ATTENDANCE_ROSTER_INCOMPLETE"

            # Mark student 2 as late -> submit -> idempotent submit
            r_mark2 = await c_fac_a.put(
                f"/api/v1/attendance/sessions/{sess_id}/records",
                json={
                    "records": [
                        {"student_id": str(stu_2_id), "status": "late", "remark": "Bus delay"}
                    ]
                },
            )
            assert r_mark2.status_code == 200
            r_sub1 = await c_fac_a.post(f"/api/v1/attendance/sessions/{sess_id}/submit")
            assert r_sub1.status_code == 200
            assert r_sub1.json()["status"] == "submitted"
            r_sub2 = await c_fac_a.post(f"/api/v1/attendance/sessions/{sess_id}/submit")
            assert r_sub2.status_code == 200
            assert r_sub2.json()["status"] == "submitted"

            # Faculty cannot edit after submission and cannot lock or correct
            assert (
                await c_fac_a.put(
                    f"/api/v1/attendance/sessions/{sess_id}/records",
                    json={"records": [{"student_id": str(stu_2_id), "status": "present"}]},
                )
            ).status_code == 409
            assert (
                await c_fac_a.post(f"/api/v1/attendance/sessions/{sess_id}/lock")
            ).status_code == 403
            assert (
                await c_fac_a.post(
                    f"/api/v1/attendance/sessions/{sess_id}/correct",
                    json={
                        "reason": "Faculty unauthorized correction attempt",
                        "corrections": [{"student_id": str(stu_2_id), "status": "present"}],
                    },
                )
            ).status_code == 403

            # HOD locks the submitted session
            r_lock = await c_hod_cs.post(f"/api/v1/attendance/sessions/{sess_id}/lock")
            assert r_lock.status_code == 200
            assert r_lock.json()["status"] == "locked"

            # Ordinary marking blocked even for registrar once locked
            r_locked_mark = await c_reg.put(
                f"/api/v1/attendance/sessions/{sess_id}/records",
                json={"records": [{"student_id": str(stu_2_id), "status": "present"}]},
            )
            assert r_locked_mark.status_code == 409
            assert r_locked_mark.json()["code"] == "ATTENDANCE_SESSION_LOCKED"

            # 5. Direct SQL PostgreSQL trigger & RLS & composite FK & audit immutability checks
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="alpha-att", source="test-sql")
            ) as sql_a:
                with pytest.raises(DBAPIError) as exc_lock_upd:
                    await sql_a.execute(
                        text(
                            "UPDATE attendance_records SET status = 'present' "
                            "WHERE attendance_session_id = :sid AND student_id = :st"
                        ),
                        {"sid": UUID(sess_id), "st": stu_2_id},
                    )
                assert "ATTENDANCE_SESSION_LOCKED" in str(exc_lock_upd.value)

            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="alpha-att", source="test-sql-del")
            ) as sql_a2:
                with pytest.raises(DBAPIError):
                    await sql_a2.execute(
                        text("DELETE FROM attendance_records WHERE attendance_session_id = :sid"),
                        {"sid": UUID(sess_id)},
                    )

            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="alpha-att", source="test-sql-audit")
            ) as sql_a3:
                with pytest.raises(DBAPIError):
                    await sql_a3.execute(
                        text("UPDATE attendance_audit_events SET reason = 'tampered'")
                    )

            # Unscoped session without tenant context cannot see any attendance rows
            async with app_db.unscoped_session() as unscoped:
                cnt = int(
                    (
                        await unscoped.execute(text("SELECT COUNT(*) FROM attendance_sessions"))
                    ).scalar_one()
                )
                assert cnt == 0

            # Cross-tenant reference into Tenant A's session rejected fail-closed in DB trigger
            # (RLS + tenant match yields NULL parent -> ATTENDANCE_SESSION_NOT_OPEN / P0001)
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_b, tenant_slug="beta-att", source="test-fk")
            ) as sql_b:
                with pytest.raises(DBAPIError) as exc_cross:
                    await sql_b.execute(
                        text(
                            "INSERT INTO attendance_records "
                            "(id, tenant_id, attendance_session_id, course_section_id, "
                            "student_id, course_registration_id, status, marked_at) VALUES "
                            "(:id, :tb, :sid, :sec, :st, :reg, 'present', now())"
                        ),
                        {
                            "id": uuid.uuid4(),
                            "tb": tenant_b,
                            "sid": UUID(sess_id),
                            "sec": sec_301a,
                            "st": stu_1_id,
                            "reg": reg_1_id,
                        },
                    )
                assert _extract_pg_sqlstate(exc_cross.value) in {"23503", "P0001"}

            # Composite FK rejects same-tenant session referencing another tenant's student/year
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_b, tenant_slug="beta-att", source="test-fk2")
            ) as sql_b2:
                with pytest.raises(IntegrityError) as exc_fk:
                    await sql_b2.execute(
                        text(
                            "INSERT INTO attendance_sessions "
                            "(id, tenant_id, academic_year_id, academic_term_id, department_id, "
                            "timetable_id, timetable_session_id, course_offering_id, "
                            "course_section_id, occurrence_date, scheduled_start_time, "
                            "scheduled_end_time, timezone, status, opened_at) VALUES "
                            "(:id, :tb, :y, :tm, :d, :tt, :tts, :off, :sec, :od, "
                            ":st, :et, 'Asia/Kolkata', 'open', now())"
                        ),
                        {
                            "id": uuid.uuid4(),
                            "tb": tenant_b,
                            "y": year_id,
                            "tm": term_id,
                            "d": dept_cs,
                            "tt": tt_pub_id,
                            "tts": tt_sess_pub_a,
                            "off": offering_301,
                            "sec": sec_301a,
                            "od": first_monday,
                            "st": time(9, 0),
                            "et": time(10, 0),
                        },
                    )
                assert _extract_pg_sqlstate(exc_fk.value) == "23503"

            # 6. Audited correction while locked + historical dropped preservation + self view
            r_corr = await c_hod_cs.post(
                f"/api/v1/attendance/sessions/{sess_id}/correct",
                json={
                    "reason": "Verified late pass from Dean office",
                    "corrections": [
                        {
                            "student_id": str(stu_2_id),
                            "status": "excused",
                            "remark": "Excused per Dean pass",
                        }
                    ],
                },
            )
            assert r_corr.status_code == 200
            corr_json = r_corr.json()
            assert corr_json["status"] == "locked"
            stu2_entry = next(r for r in corr_json["roster"] if r["student_id"] == str(stu_2_id))
            assert stu2_entry["attendance_status"] == "excused"
            assert stu2_entry["last_correction_reason"] == "Verified late pass from Dean office"
            assert any(
                ev["action"] == "record_corrected"
                and ev["previous_status"] == "late"
                and ev["new_status"] == "excused"
                and ev["reason"] == "Verified late pass from Dean office"
                for ev in corr_json["audit_events"]
            )

            # Student self-view shows only own data
            r_self = await c_stu_1.get("/api/v1/attendance/self/summary")
            assert r_self.status_code == 200
            assert r_self.json()["student_id"] == str(stu_1_id)
            assert r_self.json()["course_summaries"][0]["present_count"] == 1
            assert len(r_self.json()["recent_records"]) == 1

            # Drop student 2 AFTER session 1 -> session 1 preserves history,
            # while session 2 on second_monday excludes dropped student from active roster!
            r_drop = await c_reg.post(
                f"/api/v1/academics/registrations/{reg_2_id}/drop",
                json={"reason": "Student transferred elective"},
            )
            assert r_drop.status_code == 200

            r_sess1_after_drop = await c_hod_cs.get(f"/api/v1/attendance/sessions/{sess_id}")
            assert r_sess1_after_drop.status_code == 200
            hist_stu2 = next(
                r for r in r_sess1_after_drop.json()["roster"] if r["student_id"] == str(stu_2_id)
            )
            assert hist_stu2["registration_active"] is False
            assert hist_stu2["attendance_status"] == "excused"

            r_sess2 = await c_fac_a.post(
                "/api/v1/attendance/sessions",
                json={
                    "timetable_session_id": str(tt_sess_pub_a),
                    "occurrence_date": second_monday.isoformat(),
                },
            )
            assert r_sess2.status_code == 201
            sess2_id = r_sess2.json()["id"]
            assert [r["student_id"] for r in r_sess2.json()["roster"]] == [str(stu_1_id)]

            # Course summaries report
            r_sum = await c_hod_cs.get("/api/v1/attendance/summaries/courses")
            assert r_sum.status_code == 200
            assert len(r_sum.json()["sections"]) == 1
            assert r_sum.json()["sections"][0]["locked_sessions"] == 1
            assert r_sum.json()["sections"][0]["open_sessions"] == 1

            # 7. Deterministic multi-connection lock race: TX1 locks while TX2 tries SQL write
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="alpha-att", source="race-1")
            ) as tx1:
                await tx1.execute(
                    text("SELECT status FROM attendance_sessions WHERE id = :sid FOR UPDATE"),
                    {"sid": UUID(sess2_id)},
                )
                await tx1.execute(
                    text("UPDATE attendance_sessions SET status = 'locked' WHERE id = :sid"),
                    {"sid": UUID(sess2_id)},
                )

                async def _competing_insert() -> Exception | None:
                    async with app_db.tenant_session(
                        TenantContext(tenant_id=tenant_a, tenant_slug="alpha-att", source="race-2")
                    ) as tx2:
                        try:
                            await tx2.execute(
                                text(
                                    "INSERT INTO attendance_records "
                                    "(id, tenant_id, attendance_session_id, course_section_id, "
                                    "student_id, course_registration_id, status, marked_at) VALUES "
                                    "(:id, :t, :sid, :sec, :st, :reg, 'present', now())"
                                ),
                                {
                                    "id": uuid.uuid4(),
                                    "t": tenant_a,
                                    "sid": UUID(sess2_id),
                                    "sec": sec_301a,
                                    "st": stu_1_id,
                                    "reg": reg_1_id,
                                },
                            )
                            return None
                        except Exception as exc:  # noqa: BLE001
                            return exc

                task2 = asyncio.create_task(_competing_insert())
                await asyncio.sleep(0.15)
                await tx1.commit()
                race_err = await task2
                assert race_err is not None
                assert "ATTENDANCE_SESSION_LOCKED" in str(race_err)

        # 8. Alembic 0014 -> 0013 -> 0012 -> head roundtrip on disposable campusos_test
        _run_alembic(migration_url, "downgrade", "20261226_0013")
        async with mig_db.unscoped_session() as s:
            col_gone = (
                await s.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'attendance_records' "
                        "AND column_name = 'course_section_id'"
                    )
                )
            ).scalar_one_or_none()
            assert col_gone is None

        _run_alembic(migration_url, "downgrade", "20261226_0012")
        async with mig_db.unscoped_session() as s:
            for tbl in ATTENDANCE_TABLES:
                reg = (
                    await s.execute(text("SELECT to_regclass(:t)"), {"t": f"public.{tbl}"})
                ).scalar_one()
                assert reg is None

        _run_alembic(migration_url, "upgrade", "head")
        async with mig_db.unscoped_session() as s:
            for tbl in ATTENDANCE_TABLES:
                reg = (
                    await s.execute(text("SELECT to_regclass(:t)"), {"t": f"public.{tbl}"})
                ).scalar_one()
                assert reg == tbl
    finally:
        await app_db.dispose()
        await mig_db.dispose()


async def test_attendance_relational_integrity_constraints_postgres() -> None:
    """
    CAMPUSOS-014R: Direct SQL verification via runtime `campusos_app` role proving
    PostgreSQL enforces cross-entity consistency (Composite FKs, Check, and Triggers).
    """
    runtime_url, migration_url = _require_live_postgres_settings()

    mig_db = DatabaseManager(
        Settings(
            APP_ENV="test",
            TEST_DATABASE_URL=migration_url,
            TEST_MIGRATION_DATABASE_URL=None,
            DB_POOL_SIZE=2,
            DB_MAX_OVERFLOW=0,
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

    try:
        await verify_disposable_connection_pair(mig_db, app_db)
        _run_alembic(migration_url, "upgrade", "head")

        async with mig_db.unscoped_session() as s:
            await s.execute(
                text(
                    "TRUNCATE TABLE attendance_audit_events, attendance_records, "
                    "attendance_sessions, timetable_sessions, timetables, academic_rooms, "
                    "course_registrations, course_sections, course_offerings, "
                    "student_academic_associations, students, student_number_counters, "
                    "application_status_history, applications, applicants, "
                    "admission_cycle_programs, admission_cycles, program_curricula, courses, "
                    "programs, academic_terms, academic_years, authz_audit_events, "
                    "membership_role_assignments, membership_invitations, "
                    "institutional_memberships, departments, platform_role_assignments, "
                    "auth_audit_events, user_sessions, user_credentials, users, "
                    "tenant_settings, tenant_profiles, tenants CASCADE;"
                )
            )

            tenant_a = uuid.uuid4()
            tenant_b = uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'Alpha University', 'alpha-rel', 'IN', 'active'), "
                    "(:tb, 'Beta University', 'beta-rel', 'IN', 'active')"
                ),
                {"ta": tenant_a, "tb": tenant_b},
            )

        dept_cs = uuid.uuid4()
        dept_b = uuid.uuid4()
        year_a = uuid.uuid4()
        term_a = uuid.uuid4()
        prog_a = uuid.uuid4()
        c_301 = uuid.uuid4()
        c_302 = uuid.uuid4()
        off_301 = uuid.uuid4()
        off_302 = uuid.uuid4()
        sec_301 = uuid.uuid4()
        sec_302 = uuid.uuid4()
        rm_a = uuid.uuid4()
        tt_a = uuid.uuid4()
        tt_other = uuid.uuid4()
        tts_301 = uuid.uuid4()
        tts_302 = uuid.uuid4()
        stu_a = uuid.uuid4()
        stu_b = uuid.uuid4()
        reg_a_301 = uuid.uuid4()
        reg_b_301 = uuid.uuid4()
        reg_b_302 = uuid.uuid4()
        att_sess_301 = uuid.uuid4()
        att_sess_302 = uuid.uuid4()
        rec_a_301 = uuid.uuid4()

        year_b = uuid.uuid4()
        term_b = uuid.uuid4()
        prog_b = uuid.uuid4()
        c_b = uuid.uuid4()
        off_b = uuid.uuid4()
        sec_b = uuid.uuid4()
        stu_beta = uuid.uuid4()
        reg_beta = uuid.uuid4()

        sd = date(2029, 8, 1)
        ed = date(2029, 12, 20)
        mon = _next_weekday(sd, 0)
        tue = mon + timedelta(days=1)

        # Populate Tenant A via app_db (campusos_app)
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="alpha-rel", source="rel-seed-a")
        ) as conn:
            await conn.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:d, :t, 'CS', 'Computer Science', 'active')"
                ),
                {"d": dept_cs, "t": tenant_a},
            )
            await conn.execute(
                text(
                    "INSERT INTO academic_years "
                    "(id, tenant_id, name, code, start_date, end_date, status) VALUES "
                    "(:y, :t, '2029-2030', 'AY29', :sd, :ed, 'active')"
                ),
                {"y": year_a, "t": tenant_a, "sd": sd, "ed": ed},
            )
            await conn.execute(
                text(
                    "INSERT INTO academic_terms "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, status) "
                    "VALUES (:tm, :t, :y, 'Monsoon 2029', 'MON29', :sd, :ed, 'active')"
                ),
                {"tm": term_a, "t": tenant_a, "y": year_a, "sd": sd, "ed": ed},
            )
            await conn.execute(
                text(
                    "INSERT INTO programs (id, tenant_id, department_id, name, code, "
                    "degree_type, duration_semesters, status) VALUES "
                    "(:p, :t, :d, 'B.Tech CS', 'BTCS', 'undergraduate', 8, 'active')"
                ),
                {"p": prog_a, "t": tenant_a, "d": dept_cs},
            )
            await conn.execute(
                text(
                    "INSERT INTO courses (id, tenant_id, department_id, code, title, credits, "
                    "course_type, status) VALUES "
                    "(:c1, :t, :d, 'CS301', 'Algorithms', 4, 'core', 'active'), "
                    "(:c2, :t, :d, 'CS302', 'Systems', 4, 'core', 'active')"
                ),
                {"c1": c_301, "c2": c_302, "t": tenant_a, "d": dept_cs},
            )
            await conn.execute(
                text(
                    "INSERT INTO course_offerings (id, tenant_id, department_id, course_id, "
                    "academic_year_id, academic_term_id, program_id, status) VALUES "
                    "(:o1, :t, :d, :c1, :y, :tm, :p, 'open'), "
                    "(:o2, :t, :d, :c2, :y, :tm, :p, 'open')"
                ),
                {
                    "o1": off_301,
                    "o2": off_302,
                    "t": tenant_a,
                    "d": dept_cs,
                    "c1": c_301,
                    "c2": c_302,
                    "y": year_a,
                    "tm": term_a,
                    "p": prog_a,
                },
            )
            await conn.execute(
                text(
                    "INSERT INTO course_sections (id, tenant_id, offering_id, section_code, "
                    "section_name, max_capacity, current_enrollment, status) VALUES "
                    "(:s1, :t, :o1, 'SEC-A', 'Section A', 60, 2, 'open'), "
                    "(:s2, :t, :o2, 'SEC-B', 'Section B', 60, 1, 'open')"
                ),
                {"s1": sec_301, "s2": sec_302, "t": tenant_a, "o1": off_301, "o2": off_302},
            )

            cyc = uuid.uuid4()
            await conn.execute(
                text(
                    "INSERT INTO admission_cycles (id, tenant_id, academic_year_id, name, code, "
                    "start_date, end_date, application_open_date, application_close_date, "
                    "status, form_schema, application_seq) VALUES "
                    "(:cy, :t, :y, 'C29', 'CY29', :sd, :ed, :sd, :ed, 'open', "
                    "'{\"fields\": []}'::jsonb, 10)"
                ),
                {"cy": cyc, "t": tenant_a, "y": year_a, "sd": sd, "ed": ed},
            )
            await conn.execute(
                text(
                    "INSERT INTO admission_cycle_programs "
                    "(id, tenant_id, cycle_id, program_id, intake_capacity) VALUES "
                    "(:id, :t, :cy, :p, 100)"
                ),
                {"id": uuid.uuid4(), "t": tenant_a, "cy": cyc, "p": prog_a},
            )

            for idx, (st_id, num, fname, em) in enumerate(
                [
                    (stu_a, "STU-2029-100001", "Student A", "sa@alpha.edu"),
                    (stu_b, "STU-2029-100002", "Student B", "sb@alpha.edu"),
                ],
                start=1,
            ):
                ap = uuid.uuid4()
                app_id = uuid.uuid4()
                await conn.execute(
                    text(
                        "INSERT INTO applicants (id, tenant_id, full_name, normalized_email, "
                        "status) VALUES (:id, :t, :fn, :em, 'active')"
                    ),
                    {"id": ap, "t": tenant_a, "fn": fname, "em": em},
                )
                await conn.execute(
                    text(
                        "INSERT INTO applications (id, tenant_id, cycle_id, applicant_id, "
                        "program_id, application_number, status, submitted_data) VALUES "
                        "(:id, :t, :cy, :ap, :p, :num, 'approved', '{}'::jsonb)"
                    ),
                    {
                        "id": app_id,
                        "t": tenant_a,
                        "cy": cyc,
                        "ap": ap,
                        "p": prog_a,
                        "num": f"APP-REL-{idx}",
                    },
                )
                await conn.execute(
                    text(
                        "INSERT INTO students (id, tenant_id, student_number, "
                        "admission_application_id, applicant_id, preferred_name, status, "
                        "enrolled_at) VALUES (:id, :t, :sn, :app, :ap, :fn, 'enrolled', now())"
                    ),
                    {"id": st_id, "t": tenant_a, "sn": num, "app": app_id, "ap": ap, "fn": fname},
                )

            await conn.execute(
                text(
                    "INSERT INTO course_registrations (id, tenant_id, student_id, offering_id, "
                    "section_id, status, registered_at) VALUES "
                    "(:r1, :t, :sa, :o1, :s1, 'registered', now()), "
                    "(:r2, :t, :sb, :o1, :s1, 'registered', now()), "
                    "(:r3, :t, :sb, :o2, :s2, 'registered', now())"
                ),
                {
                    "r1": reg_a_301,
                    "r2": reg_b_301,
                    "r3": reg_b_302,
                    "t": tenant_a,
                    "sa": stu_a,
                    "sb": stu_b,
                    "o1": off_301,
                    "o2": off_302,
                    "s1": sec_301,
                    "s2": sec_302,
                },
            )
            await conn.execute(
                text(
                    "INSERT INTO academic_rooms (id, tenant_id, department_id, room_code, "
                    "room_name, capacity, room_type, status) VALUES "
                    "(:rm, :t, :d, 'REL-101', 'Room 101', 80, 'lecture_hall', 'active')"
                ),
                {"rm": rm_a, "t": tenant_a, "d": dept_cs},
            )
            await conn.execute(
                text(
                    "INSERT INTO timetables (id, tenant_id, academic_year_id, academic_term_id, "
                    "department_id, program_id, version_number, name, status, timezone, "
                    "effective_start_date, effective_end_date) VALUES "
                    "(:t1, :t, :y, :tm, :d, :p, 1, 'TT v1', 'draft', 'Asia/Kolkata', :sd, :ed), "
                    "(:t2, :t, :y, :tm, :d, :p, 2, 'TT v2', 'draft', 'Asia/Kolkata', :sd, :ed)"
                ),
                {
                    "t1": tt_a,
                    "t2": tt_other,
                    "t": tenant_a,
                    "y": year_a,
                    "tm": term_a,
                    "d": dept_cs,
                    "p": prog_a,
                    "sd": sd,
                    "ed": ed,
                },
            )
            await conn.execute(
                text(
                    "INSERT INTO timetable_sessions (id, tenant_id, timetable_id, "
                    "course_offering_id, course_section_id, room_id, day_of_week, "
                    "start_time, end_time, effective_start_date, effective_end_date, "
                    "session_type) VALUES "
                    "(:ts1, :t, :t1, :o1, :s1, :rm, 'monday', :st, :et, :sd, :ed, 'lecture'), "
                    "(:ts2, :t, :t1, :o2, :s2, :rm, 'tuesday', :st, :et, :sd, :ed, 'lecture')"
                ),
                {
                    "ts1": tts_301,
                    "ts2": tts_302,
                    "t": tenant_a,
                    "t1": tt_a,
                    "o1": off_301,
                    "o2": off_302,
                    "s1": sec_301,
                    "s2": sec_302,
                    "rm": rm_a,
                    "st": time(9, 0),
                    "et": time(10, 0),
                    "sd": sd,
                    "ed": ed,
                },
            )
            await conn.execute(
                text(
                    "INSERT INTO attendance_sessions (id, tenant_id, academic_year_id, "
                    "academic_term_id, department_id, timetable_id, timetable_session_id, "
                    "course_offering_id, course_section_id, occurrence_date, "
                    "scheduled_start_time, scheduled_end_time, timezone, status, opened_at) "
                    "VALUES "
                    "(:as1, :t, :y, :tm, :d, :tt, :ts1, :o1, :s1, :mon, "
                    ":st, :et, 'Asia/Kolkata', 'open', now()), "
                    "(:as2, :t, :y, :tm, :d, :tt, :ts2, :o2, :s2, :tue, "
                    ":st, :et, 'Asia/Kolkata', 'open', now())"
                ),
                {
                    "as1": att_sess_301,
                    "as2": att_sess_302,
                    "t": tenant_a,
                    "y": year_a,
                    "tm": term_a,
                    "d": dept_cs,
                    "tt": tt_a,
                    "ts1": tts_301,
                    "ts2": tts_302,
                    "o1": off_301,
                    "o2": off_302,
                    "s1": sec_301,
                    "s2": sec_302,
                    "mon": mon,
                    "tue": tue,
                    "st": time(9, 0),
                    "et": time(10, 0),
                },
            )
            # Valid record and valid session-level + record-level audit events succeed
            await conn.execute(
                text(
                    "INSERT INTO attendance_records (id, tenant_id, attendance_session_id, "
                    "course_section_id, student_id, course_registration_id, status, marked_at) "
                    "VALUES (:rid, :t, :as1, :s1, :sa, :r1, 'present', now())"
                ),
                {
                    "rid": rec_a_301,
                    "t": tenant_a,
                    "as1": att_sess_301,
                    "s1": sec_301,
                    "sa": stu_a,
                    "r1": reg_a_301,
                },
            )
            await conn.execute(
                text(
                    "INSERT INTO attendance_audit_events (id, tenant_id, attendance_session_id, "
                    "attendance_record_id, student_id, action, new_status) VALUES "
                    "(:e1, :t, :as1, NULL, NULL, 'session_opened', 'open'), "
                    "(:e2, :t, :as1, :rid, :sa, 'record_corrected', 'present')"
                ),
                {
                    "e1": uuid.uuid4(),
                    "e2": uuid.uuid4(),
                    "t": tenant_a,
                    "as1": att_sess_301,
                    "rid": rec_a_301,
                    "sa": stu_a,
                },
            )

        # Populate Tenant B registration for cross-tenant registration FK test
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_b, tenant_slug="beta-rel", source="rel-seed-b")
        ) as conn_b:
            await conn_b.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:d, :t, 'BG', 'Beta Gen', 'active')"
                ),
                {"d": dept_b, "t": tenant_b},
            )
            await conn_b.execute(
                text(
                    "INSERT INTO academic_years "
                    "(id, tenant_id, name, code, start_date, end_date, status) VALUES "
                    "(:y, :t, '2029-2030', 'BY29', :sd, :ed, 'active')"
                ),
                {"y": year_b, "t": tenant_b, "sd": sd, "ed": ed},
            )
            await conn_b.execute(
                text(
                    "INSERT INTO academic_terms "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, status) "
                    "VALUES (:tm, :t, :y, 'BM29', 'BM29', :sd, :ed, 'active')"
                ),
                {"tm": term_b, "t": tenant_b, "y": year_b, "sd": sd, "ed": ed},
            )
            await conn_b.execute(
                text(
                    "INSERT INTO programs (id, tenant_id, department_id, name, code, "
                    "degree_type, duration_semesters, status) VALUES "
                    "(:p, :t, :d, 'Beta Prog', 'BP1', 'undergraduate', 8, 'active')"
                ),
                {"p": prog_b, "t": tenant_b, "d": dept_b},
            )
            await conn_b.execute(
                text(
                    "INSERT INTO courses (id, tenant_id, department_id, code, title, credits, "
                    "course_type, status) VALUES "
                    "(:c, :t, :d, 'B101', 'Beta Course', 4, 'core', 'active')"
                ),
                {"c": c_b, "t": tenant_b, "d": dept_b},
            )
            await conn_b.execute(
                text(
                    "INSERT INTO course_offerings (id, tenant_id, department_id, course_id, "
                    "academic_year_id, academic_term_id, program_id, status) VALUES "
                    "(:o, :t, :d, :c, :y, :tm, :p, 'open')"
                ),
                {
                    "o": off_b,
                    "t": tenant_b,
                    "d": dept_b,
                    "c": c_b,
                    "y": year_b,
                    "tm": term_b,
                    "p": prog_b,
                },
            )
            await conn_b.execute(
                text(
                    "INSERT INTO course_sections (id, tenant_id, offering_id, section_code, "
                    "section_name, max_capacity, current_enrollment, status) VALUES "
                    "(:s, :t, :o, 'B-A', 'Beta Sec', 60, 1, 'open')"
                ),
                {"s": sec_b, "t": tenant_b, "o": off_b},
            )
            cyc_b = uuid.uuid4()
            ap_b = uuid.uuid4()
            app_b = uuid.uuid4()
            await conn_b.execute(
                text(
                    "INSERT INTO admission_cycles (id, tenant_id, academic_year_id, name, code, "
                    "start_date, end_date, application_open_date, application_close_date, "
                    "status, form_schema, application_seq) VALUES "
                    "(:cy, :t, :y, 'BC29', 'BC29', :sd, :ed, :sd, :ed, 'open', "
                    "'{\"fields\": []}'::jsonb, 1)"
                ),
                {"cy": cyc_b, "t": tenant_b, "y": year_b, "sd": sd, "ed": ed},
            )
            await conn_b.execute(
                text(
                    "INSERT INTO admission_cycle_programs "
                    "(id, tenant_id, cycle_id, program_id, intake_capacity) VALUES "
                    "(:id, :t, :cy, :p, 50)"
                ),
                {"id": uuid.uuid4(), "t": tenant_b, "cy": cyc_b, "p": prog_b},
            )
            await conn_b.execute(
                text(
                    "INSERT INTO applicants (id, tenant_id, full_name, normalized_email, "
                    "status) VALUES (:id, :t, 'Beta Stu', 'bs@beta.edu', 'active')"
                ),
                {"id": ap_b, "t": tenant_b},
            )
            await conn_b.execute(
                text(
                    "INSERT INTO applications (id, tenant_id, cycle_id, applicant_id, "
                    "program_id, application_number, status, submitted_data) VALUES "
                    "(:id, :t, :cy, :ap, :p, 'BAPP-1', 'approved', '{}'::jsonb)"
                ),
                {"id": app_b, "t": tenant_b, "cy": cyc_b, "ap": ap_b, "p": prog_b},
            )
            await conn_b.execute(
                text(
                    "INSERT INTO students (id, tenant_id, student_number, "
                    "admission_application_id, applicant_id, preferred_name, status, "
                    "enrolled_at) VALUES (:id, :t, 'BSTU-1', :app, :ap, 'Beta Stu', "
                    "'enrolled', now())"
                ),
                {"id": stu_beta, "t": tenant_b, "app": app_b, "ap": ap_b},
            )
            await conn_b.execute(
                text(
                    "INSERT INTO course_registrations (id, tenant_id, student_id, offering_id, "
                    "section_id, status, registered_at) VALUES "
                    "(:r, :t, :st, :o, :s, 'registered', now())"
                ),
                {"r": reg_beta, "t": tenant_b, "st": stu_beta, "o": off_b, "s": sec_b},
            )

        ctx_a = TenantContext(tenant_id=tenant_a, tenant_slug="alpha-rel", source="rel-sql-checks")

        # Test 1: AttendanceRecord Student B + Student A's registration
        async with app_db.tenant_session(ctx_a) as c1:
            with pytest.raises(IntegrityError) as exc1:
                await c1.execute(
                    text(
                        "INSERT INTO attendance_records (id, tenant_id, attendance_session_id, "
                        "course_section_id, student_id, course_registration_id, status, "
                        "marked_at) VALUES (:id, :t, :as1, :s1, :sb, :r_a, 'present', now())"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "t": tenant_a,
                        "as1": att_sess_301,
                        "s1": sec_301,
                        "sb": stu_b,
                        "r_a": reg_a_301,
                    },
                )
            assert _extract_pg_sqlstate(exc1.value) == "23503"
            assert _extract_pg_constraint(exc1.value) == "fk_att_records_tenant_reg_sec_student"

        # Test 2a: AttendanceRecord references registration belonging to a different CourseSection
        async with app_db.tenant_session(ctx_a) as c2a:
            with pytest.raises(IntegrityError) as exc2a:
                await c2a.execute(
                    text(
                        "INSERT INTO attendance_records (id, tenant_id, attendance_session_id, "
                        "course_section_id, student_id, course_registration_id, status, "
                        "marked_at) VALUES (:id, :t, :as1, :s1, :sb, :r302, 'present', now())"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "t": tenant_a,
                        "as1": att_sess_301,
                        "s1": sec_301,
                        "sb": stu_b,
                        "r302": reg_b_302,
                    },
                )
            assert _extract_pg_sqlstate(exc2a.value) == "23503"
            assert _extract_pg_constraint(exc2a.value) == "fk_att_records_tenant_reg_sec_student"

        # Test 2b: Attempting to spoof course_section_id to match reg_302 fails against session FK
        async with app_db.tenant_session(ctx_a) as c2b:
            with pytest.raises(IntegrityError) as exc2b:
                await c2b.execute(
                    text(
                        "INSERT INTO attendance_records (id, tenant_id, attendance_session_id, "
                        "course_section_id, student_id, course_registration_id, status, "
                        "marked_at) VALUES (:id, :t, :as1, :s2, :sb, :r302, 'present', now())"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "t": tenant_a,
                        "as1": att_sess_301,
                        "s2": sec_302,
                        "sb": stu_b,
                        "r302": reg_b_302,
                    },
                )
            assert _extract_pg_sqlstate(exc2b.value) == "23503"
            assert _extract_pg_constraint(exc2b.value) == "fk_att_records_tenant_session_section"

        # Test 3: AttendanceRecord references Tenant B's registration
        async with app_db.tenant_session(ctx_a) as c3:
            with pytest.raises(IntegrityError) as exc3:
                await c3.execute(
                    text(
                        "INSERT INTO attendance_records (id, tenant_id, attendance_session_id, "
                        "course_section_id, student_id, course_registration_id, status, "
                        "marked_at) VALUES (:id, :t, :as1, :s1, :sb, :rbeta, 'present', now())"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "t": tenant_a,
                        "as1": att_sess_301,
                        "s1": sec_301,
                        "sb": stu_b,
                        "rbeta": reg_beta,
                    },
                )
            assert _extract_pg_sqlstate(exc3.value) == "23503"
            assert _extract_pg_constraint(exc3.value) in {
                "fk_att_records_tenant_reg_sec_student",
                "fk_att_records_tenant_registration",
            }

        # Test 4: AttendanceSession references TimetableSession but wrong timetable_id
        async with app_db.tenant_session(ctx_a) as c4:
            with pytest.raises(IntegrityError) as exc4:
                await c4.execute(
                    text(
                        "INSERT INTO attendance_sessions (id, tenant_id, academic_year_id, "
                        "academic_term_id, department_id, timetable_id, timetable_session_id, "
                        "course_offering_id, course_section_id, occurrence_date, "
                        "scheduled_start_time, scheduled_end_time, timezone, status, opened_at) "
                        "VALUES (:id, :t, :y, :tm, :d, :tt_bad, :ts1, :o1, :s1, :od, "
                        ":st, :et, 'Asia/Kolkata', 'open', now())"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "t": tenant_a,
                        "y": year_a,
                        "tm": term_a,
                        "d": dept_cs,
                        "tt_bad": tt_other,
                        "ts1": tts_301,
                        "o1": off_301,
                        "s1": sec_301,
                        "od": mon + timedelta(days=7),
                        "st": time(9, 0),
                        "et": time(10, 0),
                    },
                )
            assert _extract_pg_sqlstate(exc4.value) == "23503"
            assert _extract_pg_constraint(exc4.value) == "fk_att_sessions_tenant_tt_ctx"

        # Test 5: AttendanceSession references TimetableSession but mismatched offering/section
        async with app_db.tenant_session(ctx_a) as c5:
            with pytest.raises(IntegrityError) as exc5:
                await c5.execute(
                    text(
                        "INSERT INTO attendance_sessions (id, tenant_id, academic_year_id, "
                        "academic_term_id, department_id, timetable_id, timetable_session_id, "
                        "course_offering_id, course_section_id, occurrence_date, "
                        "scheduled_start_time, scheduled_end_time, timezone, status, opened_at) "
                        "VALUES (:id, :t, :y, :tm, :d, :tt, :ts1, :o2, :s2, :od, "
                        ":st, :et, 'Asia/Kolkata', 'open', now())"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "t": tenant_a,
                        "y": year_a,
                        "tm": term_a,
                        "d": dept_cs,
                        "tt": tt_a,
                        "ts1": tts_301,
                        "o2": off_302,
                        "s2": sec_302,
                        "od": mon + timedelta(days=14),
                        "st": time(9, 0),
                        "et": time(10, 0),
                    },
                )
            assert _extract_pg_sqlstate(exc5.value) == "23503"
            assert _extract_pg_constraint(exc5.value) == "fk_att_sessions_tenant_tt_ctx"

        # Test 6a: AttendanceAuditEvent references a record with wrong student_id
        async with app_db.tenant_session(ctx_a) as c6a:
            with pytest.raises(IntegrityError) as exc6a:
                await c6a.execute(
                    text(
                        "INSERT INTO attendance_audit_events (id, tenant_id, "
                        "attendance_session_id, attendance_record_id, student_id, action, "
                        "new_status) VALUES (:id, :t, :as1, :rid, :sb, 'record_corrected', "
                        "'late')"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "t": tenant_a,
                        "as1": att_sess_301,
                        "rid": rec_a_301,
                        "sb": stu_b,
                    },
                )
            assert _extract_pg_sqlstate(exc6a.value) == "23503"
            assert _extract_pg_constraint(exc6a.value) == "fk_att_audit_tenant_record_ctx"

        # Test 6b: AttendanceAuditEvent with non-null attendance_record_id must supply student_id
        async with app_db.tenant_session(ctx_a) as c6b:
            with pytest.raises(IntegrityError) as exc6b:
                await c6b.execute(
                    text(
                        "INSERT INTO attendance_audit_events (id, tenant_id, "
                        "attendance_session_id, attendance_record_id, student_id, action, "
                        "new_status) VALUES (:id, :t, :as1, :rid, NULL, 'record_corrected', "
                        "'late')"
                    ),
                    {"id": uuid.uuid4(), "t": tenant_a, "as1": att_sess_301, "rid": rec_a_301},
                )
            assert _extract_pg_sqlstate(exc6b.value) == "23514"
            assert (
                _extract_pg_constraint(exc6b.value)
                == "ck_attendance_audit_events_ck_att_audit_record_requires_student"
            )

        # Test 7: AttendanceAuditEvent references record from session 301 under session 302
        async with app_db.tenant_session(ctx_a) as c7:
            with pytest.raises(IntegrityError) as exc7:
                await c7.execute(
                    text(
                        "INSERT INTO attendance_audit_events (id, tenant_id, "
                        "attendance_session_id, attendance_record_id, student_id, action, "
                        "new_status) VALUES (:id, :t, :as2, :rid, :sa, 'record_corrected', "
                        "'late')"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "t": tenant_a,
                        "as2": att_sess_302,
                        "rid": rec_a_301,
                        "sa": stu_a,
                    },
                )
            assert _extract_pg_sqlstate(exc7.value) == "23503"
            assert _extract_pg_constraint(exc7.value) == "fk_att_audit_tenant_record_ctx"

        # Test 8a: Mutating identity keys on existing AttendanceRecord rejected by trigger
        async with app_db.tenant_session(ctx_a) as c8a:
            with pytest.raises(DBAPIError) as exc8a:
                await c8a.execute(
                    text(
                        "UPDATE attendance_records SET student_id = :sb, "
                        "course_registration_id = :rb WHERE id = :rid"
                    ),
                    {"sb": stu_b, "rb": reg_b_301, "rid": rec_a_301},
                )
            assert _extract_pg_sqlstate(exc8a.value) == "P0001"
            assert "ATTENDANCE_RECORD_KEY_IMMUTABLE" in str(exc8a.value)

        # Test 8b: Mutating context keys on AttendanceSession rejected by trigger
        async with app_db.tenant_session(ctx_a) as c8b:
            with pytest.raises(DBAPIError) as exc8b:
                await c8b.execute(
                    text("UPDATE attendance_sessions SET course_section_id = :s2 WHERE id = :as2"),
                    {"s2": sec_301, "as2": att_sess_302},
                )
            assert _extract_pg_sqlstate(exc8b.value) == "P0001"
            assert "ATTENDANCE_SESSION_KEY_IMMUTABLE" in str(exc8b.value)
    finally:
        await app_db.dispose()
        await mig_db.dispose()
