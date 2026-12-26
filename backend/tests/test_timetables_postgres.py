import asyncio
import os
import subprocess
import sys
import uuid
from contextlib import AsyncExitStack
from datetime import UTC, date, datetime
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
TEST_SECRET = "campusos-timetables-postgres-security-secret-2026"

TIMETABLE_TABLES = (
    "academic_rooms",
    "timetables",
    "timetable_sessions",
)


def _require_live_postgres_settings() -> tuple[str, str]:
    runtime_url = os.getenv("TEST_DATABASE_URL", "").strip()
    migration_url = os.getenv("TEST_MIGRATION_DATABASE_URL", "").strip()
    if not runtime_url or not migration_url:
        pytest.fail(
            "BLOCKED: TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL must be set for "
            "live PostgreSQL timetable security tests."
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


async def test_timetables_rls_fks_conflicts_immutability_versioning_and_concurrency() -> None:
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

        # 1. Verify RLS forced & least-privilege grants
        async with mig_db.unscoped_session() as s:
            await s.execute(
                text(
                    "TRUNCATE TABLE timetable_sessions, timetables, academic_rooms, "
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

            rls_rows = (
                await s.execute(
                    text(
                        "SELECT relname, relrowsecurity, relforcerowsecurity "
                        "FROM pg_class WHERE relname = ANY(:tbls)"
                    ),
                    {"tbls": list(TIMETABLE_TABLES)},
                )
            ).all()
            assert {r[0] for r in rls_rows} == set(TIMETABLE_TABLES)
            assert all(r[1] and r[2] for r in rls_rows)

            grants = (
                await s.execute(
                    text(
                        "SELECT table_name, privilege_type "
                        "FROM information_schema.role_table_grants "
                        "WHERE grantee = 'campusos_app' AND table_name = ANY(:tbls)"
                    ),
                    {"tbls": list(TIMETABLE_TABLES)},
                )
            ).all()
            privs_by_table: dict[str, set[str]] = {t: set() for t in TIMETABLE_TABLES}
            for tbl, priv in grants:
                privs_by_table[str(tbl)].add(str(priv))
            assert privs_by_table["academic_rooms"] == {"SELECT", "INSERT", "UPDATE"}
            assert privs_by_table["timetables"] == {"SELECT", "INSERT", "UPDATE"}
            assert privs_by_table["timetable_sessions"] == {
                "SELECT",
                "INSERT",
                "UPDATE",
                "DELETE",
            }

            tenant_alpha = uuid.uuid4()
            tenant_beta = uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'Alpha University', 'alpha-u', 'IN', 'active'), "
                    "(:tb, 'Beta University', 'beta-u', 'IN', 'active')"
                ),
                {"ta": tenant_alpha, "tb": tenant_beta},
            )

            reg_user = uuid.uuid4()
            hod_cs_user = uuid.uuid4()
            fac_cs_user = uuid.uuid4()
            fac_me_user = uuid.uuid4()
            student_user = uuid.uuid4()
            for uid, email, name in (
                (reg_user, "reg@alpha.edu", "Alpha Registrar"),
                (hod_cs_user, "hod.cs@alpha.edu", "CS Head"),
                (fac_cs_user, "fac.cs@alpha.edu", "Dr. Ada CS"),
                (fac_me_user, "fac.me@alpha.edu", "Dr. Watt ME"),
                (student_user, "student@alpha.edu", "Student User"),
            ):
                await s.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:uid, :em, :fn, 'active', true)"
                    ),
                    {"uid": uid, "em": email, "fn": name},
                )

            role_rows = (await s.execute(text("SELECT key, id FROM roles"))).all()
            roles = {str(k): v for k, v in role_rows}

        dept_cs = uuid.uuid4()
        dept_me = uuid.uuid4()
        dept_beta = uuid.uuid4()

        year_alpha = uuid.uuid4()
        term_alpha = uuid.uuid4()
        year_beta = uuid.uuid4()
        term_beta = uuid.uuid4()

        prog_cs = uuid.uuid4()
        course_cs1 = uuid.uuid4()
        course_cs2 = uuid.uuid4()
        course_me1 = uuid.uuid4()

        off_cs1 = uuid.uuid4()
        off_cs2 = uuid.uuid4()
        off_me1 = uuid.uuid4()
        sec_cs1_a = uuid.uuid4()
        sec_cs2_a = uuid.uuid4()
        sec_me1_a = uuid.uuid4()
        stu_1 = uuid.uuid4()

        now = datetime.now(UTC)
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-u", source="test")
        ) as sa:
            await sa.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:d1, :t, 'CS', 'Computer Science', 'active'), "
                    "(:d2, :t, 'ME', 'Mechanical Engineering', 'active')"
                ),
                {"d1": dept_cs, "d2": dept_me, "t": tenant_alpha},
            )
            await sa.execute(
                text(
                    "INSERT INTO academic_years "
                    "(id, tenant_id, name, code, start_date, end_date, status) VALUES "
                    "(:y, :t, '2029-2030', 'AY29', '2029-07-01', '2030-06-30', 'active')"
                ),
                {"y": year_alpha, "t": tenant_alpha},
            )
            await sa.execute(
                text(
                    "INSERT INTO academic_terms "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, status) "
                    "VALUES "
                    "(:tm, :t, :y, 'Fall 2029', 'FALL29', '2029-08-01', '2029-12-15', 'active')"
                ),
                {"tm": term_alpha, "t": tenant_alpha, "y": year_alpha},
            )
            await sa.execute(
                text(
                    "INSERT INTO programs "
                    "(id, tenant_id, department_id, name, code, degree_type, "
                    "duration_semesters, status) VALUES "
                    "(:p, :t, :d1, 'B.Tech CSE', 'BTCSE', 'undergraduate', 8, 'active')"
                ),
                {"p": prog_cs, "t": tenant_alpha, "d1": dept_cs},
            )
            await sa.execute(
                text(
                    "INSERT INTO courses "
                    "(id, tenant_id, department_id, code, title, credits, course_type, status) "
                    "VALUES "
                    "(:c1, :t, :d1, 'CS301', 'Operating Systems', 4.0, 'core', 'active'), "
                    "(:c2, :t, :d1, 'CS302', 'Computer Networks', 4.0, 'core', 'active'), "
                    "(:c3, :t, :d2, 'ME101', 'Statics', 3.0, 'core', 'active')"
                ),
                {
                    "c1": course_cs1,
                    "c2": course_cs2,
                    "c3": course_me1,
                    "t": tenant_alpha,
                    "d1": dept_cs,
                    "d2": dept_me,
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO course_offerings "
                    "(id, tenant_id, department_id, course_id, academic_year_id, "
                    "academic_term_id, program_id, status) VALUES "
                    "(:o1, :t, :d1, :c1, :y, :tm, :p, 'open'), "
                    "(:o2, :t, :d1, :c2, :y, :tm, :p, 'open'), "
                    "(:o3, :t, :d2, :c3, :y, :tm, NULL, 'open')"
                ),
                {
                    "o1": off_cs1,
                    "o2": off_cs2,
                    "o3": off_me1,
                    "t": tenant_alpha,
                    "d1": dept_cs,
                    "d2": dept_me,
                    "c1": course_cs1,
                    "c2": course_cs2,
                    "c3": course_me1,
                    "y": year_alpha,
                    "tm": term_alpha,
                    "p": prog_cs,
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO course_sections "
                    "(id, tenant_id, offering_id, section_code, section_name, "
                    "max_capacity, current_enrollment, status) VALUES "
                    "(:s1, :t, :o1, 'SEC-A', 'CS301 A', 30, 1, 'open'), "
                    "(:s2, :t, :o2, 'SEC-A', 'CS302 A', 30, 1, 'open'), "
                    "(:s3, :t, :o3, 'SEC-A', 'ME101 A', 30, 0, 'open')"
                ),
                {
                    "s1": sec_cs1_a,
                    "s2": sec_cs2_a,
                    "s3": sec_me1_a,
                    "t": tenant_alpha,
                    "o1": off_cs1,
                    "o2": off_cs2,
                    "o3": off_me1,
                },
            )

            # Active student registered in BOTH CS301 SEC-A and CS302 SEC-A
            cyc_id = uuid.uuid4()
            app_id = uuid.uuid4()
            appl_id = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO admission_cycles "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                    "application_open_date, application_close_date, status, form_schema) "
                    "VALUES (:cid, :t, :y, 'Intake 29', 'INT29', '2029-01-01', '2029-12-31', "
                    "'2029-01-01', '2029-12-31', 'open', '{\"fields\": []}')"
                ),
                {"cid": cyc_id, "t": tenant_alpha, "y": year_alpha},
            )
            await sa.execute(
                text(
                    "INSERT INTO admission_cycle_programs "
                    "(id, tenant_id, cycle_id, program_id, intake_capacity) "
                    "VALUES (:id, :t, :c, :p, 100)"
                ),
                {"id": uuid.uuid4(), "t": tenant_alpha, "c": cyc_id, "p": prog_cs},
            )
            await sa.execute(
                text(
                    "INSERT INTO applicants (id, tenant_id, full_name, normalized_email, status) "
                    "VALUES (:aid, :t, 'Student One', 's1@alpha.edu', 'active')"
                ),
                {"aid": appl_id, "t": tenant_alpha},
            )
            await sa.execute(
                text(
                    "INSERT INTO applications "
                    "(id, tenant_id, cycle_id, applicant_id, program_id, application_number, "
                    "status, submitted_data) VALUES "
                    "(:appid, :t, :cid, :aid, :pid, 'ADM-1', 'approved', '{}')"
                ),
                {
                    "appid": app_id,
                    "t": tenant_alpha,
                    "cid": cyc_id,
                    "aid": appl_id,
                    "pid": prog_cs,
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO students "
                    "(id, tenant_id, student_number, admission_application_id, applicant_id, "
                    "status, enrolled_at) VALUES "
                    "(:sid, :t, 'STU-2029-000001', :appid, :aid, 'enrolled', :now)"
                ),
                {"sid": stu_1, "t": tenant_alpha, "appid": app_id, "aid": appl_id, "now": now},
            )
            await sa.execute(
                text(
                    "INSERT INTO course_registrations "
                    "(id, tenant_id, student_id, offering_id, section_id, status, registered_at) "
                    "VALUES "
                    "(:r1, :t, :stu, :o1, :s1, 'registered', :now), "
                    "(:r2, :t, :stu, :o2, :s2, 'registered', :now)"
                ),
                {
                    "r1": uuid.uuid4(),
                    "r2": uuid.uuid4(),
                    "t": tenant_alpha,
                    "stu": stu_1,
                    "o1": off_cs1,
                    "s1": sec_cs1_a,
                    "o2": off_cs2,
                    "s2": sec_cs2_a,
                    "now": now,
                },
            )

            memberships: dict[str, UUID] = {}
            for key, uid, rk, stype, scid in (
                ("reg", reg_user, "registrar", "INSTITUTION", None),
                ("hod", hod_cs_user, "department_head", "DEPARTMENT", dept_cs),
                ("fac_cs", fac_cs_user, "faculty", "DEPARTMENT", dept_cs),
                ("fac_me", fac_me_user, "faculty", "DEPARTMENT", dept_me),
                ("stu", student_user, "student", "SELF", student_user),
            ):
                mid = uuid.uuid4()
                memberships[key] = mid
                await sa.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :t, :uid, 'active', :now, :now)"
                    ),
                    {"mid": mid, "t": tenant_alpha, "uid": uid, "now": now},
                )
                await sa.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:id, :t, :mid, :rid, :st, :sid)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "t": tenant_alpha,
                        "mid": mid,
                        "rid": roles[rk],
                        "st": stype,
                        "sid": scid,
                    },
                )

        # Seed Beta tenant timetable to verify cross-tenant isolation
        beta_tt_id = uuid.uuid4()
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_beta, tenant_slug="beta-u", source="test")
        ) as sb:
            await sb.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) "
                    "VALUES (:d, :t, 'GEN', 'General', 'active')"
                ),
                {"d": dept_beta, "t": tenant_beta},
            )
            await sb.execute(
                text(
                    "INSERT INTO academic_years "
                    "(id, tenant_id, name, code, start_date, end_date, status) VALUES "
                    "(:y, :t, '2029-2030', 'AY29B', '2029-07-01', '2030-06-30', 'active')"
                ),
                {"y": year_beta, "t": tenant_beta},
            )
            await sb.execute(
                text(
                    "INSERT INTO academic_terms "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, status) "
                    "VALUES "
                    "(:tm, :t, :y, 'Beta Fall', 'BFALL', '2029-08-01', '2029-12-15', 'active')"
                ),
                {"tm": term_beta, "t": tenant_beta, "y": year_beta},
            )
            await sb.execute(
                text(
                    "INSERT INTO timetables "
                    "(id, tenant_id, academic_year_id, academic_term_id, department_id, "
                    "version_number, name, status, timezone, effective_start_date, "
                    "effective_end_date) VALUES "
                    "(:tt, :t, :y, :tm, :d, 1, 'Beta TT', 'draft', 'Asia/Kolkata', "
                    ":sd, :ed)"
                ),
                {
                    "tt": beta_tt_id,
                    "t": tenant_beta,
                    "y": year_beta,
                    "tm": term_beta,
                    "d": dept_beta,
                    "sd": date(2029, 8, 1),
                    "ed": date(2029, 12, 15),
                },
            )

        for key, uid, st, ct in (
            ("reg", reg_user, "sess-tt-reg", "csrf-tt-reg"),
            ("hod", hod_cs_user, "sess-tt-hod", "csrf-tt-hod"),
            ("fac_cs", fac_cs_user, "sess-tt-fac", "csrf-tt-fac"),
            ("stu", student_user, "sess-tt-stu", "csrf-tt-stu"),
        ):
            await _bootstrap_session(
                mig_db,
                user_id=uid,
                tenant_id=tenant_alpha,
                membership_id=memberships[key],
                session_token=st,
                csrf_token=ct,
            )

        # 2. Unscoped fail-closed & cross-tenant composite FK rejection
        async with app_db.unscoped_session() as udb:
            for tbl in TIMETABLE_TABLES:
                assert (await udb.execute(text(f"SELECT count(*) FROM {tbl}"))).scalar_one() == 0

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-u", source="test")
        ) as sa:
            with pytest.raises(IntegrityError) as fk_exc:
                await sa.execute(
                    text(
                        "INSERT INTO timetables "
                        "(id, tenant_id, academic_year_id, academic_term_id, department_id, "
                        "version_number, name, status, timezone, effective_start_date, "
                        "effective_end_date) VALUES "
                        "(:tt, :ta, :y, :tm, :db, 1, 'Cross Tenant', 'draft', 'Asia/Kolkata', "
                        ":sd, :ed)"
                    ),
                    {
                        "tt": uuid.uuid4(),
                        "ta": tenant_alpha,
                        "y": year_alpha,
                        "tm": term_alpha,
                        "db": dept_beta,
                        "sd": date(2029, 8, 1),
                        "ed": date(2029, 12, 15),
                    },
                )
            assert _extract_pg_sqlstate(fk_exc.value) == "23503"

        # 3. Unprivileged Faculty / Student denied
        async with _auth_client(
            app, session_token="sess-tt-stu", csrf_token="csrf-tt-stu"
        ) as stu_c:
            assert (await stu_c.get("/api/v1/academics/timetables")).status_code == 403
        async with _auth_client(
            app, session_token="sess-tt-fac", csrf_token="csrf-tt-fac"
        ) as fac_c:
            assert (
                await fac_c.post(
                    "/api/v1/academics/rooms",
                    json={"room_code": "R1", "room_name": "R1", "capacity": 10},
                )
            ).status_code == 403

        # 4. Registrar creates rooms & ME timetable (to check HOD department boundary)
        async with _auth_client(
            app, session_token="sess-tt-reg", csrf_token="csrf-tt-reg"
        ) as reg_c:
            r_rm1 = await reg_c.post(
                "/api/v1/academics/rooms",
                json={
                    "department_id": str(dept_cs),
                    "room_code": "cs-101",
                    "room_name": "CS Room 101",
                    "capacity": 60,
                    "room_type": "classroom",
                },
            )
            assert r_rm1.status_code == 201
            room_cs_1 = r_rm1.json()["id"]

            r_rm2 = await reg_c.post(
                "/api/v1/academics/rooms",
                json={
                    "room_code": "AUD-1",
                    "room_name": "Main Auditorium",
                    "capacity": 200,
                    "room_type": "auditorium",
                },
            )
            assert r_rm2.status_code == 201
            room_shared = r_rm2.json()["id"]

            r_tt_me = await reg_c.post(
                "/api/v1/academics/timetables",
                json={
                    "academic_term_id": str(term_alpha),
                    "department_id": str(dept_me),
                    "name": "ME Fall 2029",
                },
            )
            assert r_tt_me.status_code == 201
            me_tt_id = r_tt_me.json()["id"]

        # 5. HOD CS: cross-tenant/dept isolation, faculty/room checks, conflicts, lifecycle
        async with _auth_client(
            app, session_token="sess-tt-hod", csrf_token="csrf-tt-hod"
        ) as hod_c:
            assert (
                await hod_c.get(f"/api/v1/academics/timetables/{beta_tt_id}")
            ).status_code == 404
            assert (await hod_c.get(f"/api/v1/academics/timetables/{me_tt_id}")).status_code == 403

            r_tt_cs = await hod_c.post(
                "/api/v1/academics/timetables",
                json={
                    "academic_term_id": str(term_alpha),
                    "department_id": str(dept_cs),
                    "program_id": str(prog_cs),
                    "name": "BTCSE Fall 2029",
                },
            )
            assert r_tt_cs.status_code == 201
            cs_tt_id = r_tt_cs.json()["id"]
            assert r_tt_cs.json()["version_number"] == 1

            # Non-faculty member rejected (registrar has no faculty role)
            r_bad_fac = await hod_c.post(
                f"/api/v1/academics/timetables/{cs_tt_id}/sessions",
                json={
                    "course_section_id": str(sec_cs1_a),
                    "room_id": room_cs_1,
                    "faculty_user_id": str(reg_user),
                    "day_of_week": "monday",
                    "start_time": "09:00:00",
                    "end_time": "10:00:00",
                },
            )
            assert r_bad_fac.status_code == 422
            assert r_bad_fac.json()["code"] == "USER_NOT_FACULTY_ROLE"

            # ME faculty rejected on CS offering
            r_me_fac = await hod_c.post(
                f"/api/v1/academics/timetables/{cs_tt_id}/sessions",
                json={
                    "course_section_id": str(sec_cs1_a),
                    "room_id": room_cs_1,
                    "faculty_user_id": str(fac_me_user),
                    "day_of_week": "monday",
                    "start_time": "09:00:00",
                    "end_time": "10:00:00",
                },
            )
            assert r_me_fac.status_code == 422
            assert r_me_fac.json()["code"] == "FACULTY_SCOPE_MISMATCH"

            # Valid CS301 session on Mon 09:00-10:00
            r_s1 = await hod_c.post(
                f"/api/v1/academics/timetables/{cs_tt_id}/sessions",
                json={
                    "course_section_id": str(sec_cs1_a),
                    "room_id": room_cs_1,
                    "faculty_user_id": str(fac_cs_user),
                    "day_of_week": "monday",
                    "start_time": "09:00:00",
                    "end_time": "10:00:00",
                    "session_type": "lecture",
                },
            )
            assert r_s1.status_code == 201
            assert r_s1.json()["validation"]["has_blocking_conflicts"] is False
            s1_id = r_s1.json()["session"]["id"]

            # Conflicting CS302 session (same student + same faculty + room CS-101, 09:30-10:30)
            r_s2 = await hod_c.post(
                f"/api/v1/academics/timetables/{cs_tt_id}/sessions",
                json={
                    "course_section_id": str(sec_cs2_a),
                    "room_id": room_cs_1,
                    "faculty_user_id": str(fac_cs_user),
                    "day_of_week": "monday",
                    "start_time": "09:30:00",
                    "end_time": "10:30:00",
                    "session_type": "lecture",
                },
            )
            assert r_s2.status_code == 201
            s2_id = r_s2.json()["session"]["id"]
            val_types = {c["conflict_type"] for c in r_s2.json()["validation"]["conflicts"]}
            assert {"ROOM_CONFLICT", "FACULTY_CONFLICT", "STUDENT_CONFLICT"}.issubset(val_types)

            # Submit for review MUST fail with 409 while conflicts exist
            r_sub_fail = await hod_c.post(
                f"/api/v1/academics/timetables/{cs_tt_id}/submit-review", json={}
            )
            assert r_sub_fail.status_code == 409
            assert r_sub_fail.json()["code"] == "TIMETABLE_HAS_CONFLICTS"

            # Resolve by moving CS302 to adjacent slot 10:00-11:00 in AUD-1 (and TBA faculty)
            r_s2_fix = await hod_c.patch(
                f"/api/v1/academics/timetable-sessions/{s2_id}",
                json={
                    "room_id": room_shared,
                    "faculty_user_id": None,
                    "start_time": "10:00:00",
                    "end_time": "11:00:00",
                },
            )
            assert r_s2_fix.status_code == 200
            assert r_s2_fix.json()["validation"]["has_blocking_conflicts"] is False

            # Submit -> Return to draft -> Re-submit -> Approve
            assert (
                await hod_c.post(f"/api/v1/academics/timetables/{cs_tt_id}/submit-review", json={})
            ).status_code == 200
            assert (
                await hod_c.post(f"/api/v1/academics/timetables/{cs_tt_id}/return-draft", json={})
            ).status_code == 200
            assert (
                await hod_c.post(f"/api/v1/academics/timetables/{cs_tt_id}/submit-review", json={})
            ).status_code == 200
            assert (
                await hod_c.post(f"/api/v1/academics/timetables/{cs_tt_id}/approve", json={})
            ).status_code == 200

            # HOD cannot publish (403)
            assert (
                await hod_c.post(f"/api/v1/academics/timetables/{cs_tt_id}/publish", json={})
            ).status_code == 403

        # 6. Registrar publishes -> verified immutable in API AND PostgreSQL triggers
        async with _auth_client(
            app, session_token="sess-tt-reg", csrf_token="csrf-tt-reg"
        ) as reg_c:
            r_pub = await reg_c.post(f"/api/v1/academics/timetables/{cs_tt_id}/publish", json={})
            assert r_pub.status_code == 200
            assert r_pub.json()["status"] == "published"

            # Direct mutation attempts rejected with 409
            r_mut_tt = await reg_c.patch(
                f"/api/v1/academics/timetables/{cs_tt_id}",
                json={"name": "Mutated Name"},
            )
            assert r_mut_tt.status_code == 409
            assert r_mut_tt.json()["code"] == "TIMETABLE_PUBLISHED_IMMUTABLE"

            r_mut_sess = await reg_c.delete(f"/api/v1/academics/timetable-sessions/{s2_id}")
            assert r_mut_sess.status_code == 409
            assert r_mut_sess.json()["code"] == "TIMETABLE_PUBLISHED_IMMUTABLE"

            # DB trigger also enforces immutability even on raw SQL UPDATE/DELETE
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-u", source="test")
            ) as sa:
                with pytest.raises(DBAPIError, match="TIMETABLE_PUBLISHED_IMMUTABLE"):
                    await sa.execute(
                        text("UPDATE timetables SET name = 'SQL Hack' WHERE id = :id"),
                        {"id": UUID(cs_tt_id)},
                    )
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-u", source="test")
            ) as sa:
                with pytest.raises(DBAPIError, match="TIMETABLE_PUBLISHED_IMMUTABLE"):
                    await sa.execute(
                        text("DELETE FROM timetable_sessions WHERE id = :id"),
                        {"id": UUID(s2_id)},
                    )

            # Concurrent new-version forking safely assigns distinct sequential versions
            v_resp_a, v_resp_b = await asyncio.gather(
                reg_c.post(f"/api/v1/academics/timetables/{cs_tt_id}/new-version"),
                reg_c.post(f"/api/v1/academics/timetables/{cs_tt_id}/new-version"),
            )
            assert v_resp_a.status_code == 201
            assert v_resp_b.status_code == 201
            versions = sorted(
                [v_resp_a.json()["version_number"], v_resp_b.json()["version_number"]]
            )
            assert versions == [2, 3]
            assert len(v_resp_a.json()["sessions"]) == 2
            assert len(v_resp_b.json()["sessions"]) == 2
            v2_id = v_resp_a.json()["id"]
            v2_sess_id = v_resp_a.json()["sessions"][0]["id"]
            v3_sess_id = v_resp_b.json()["sessions"][1]["id"]

            # 6b. Published-session reparenting & trigger hardening (direct SQL as campusos_app)
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-u", source="test")
            ) as sa:
                # Published -> Draft reparenting MUST be rejected by PostgreSQL trigger
                with pytest.raises(DBAPIError, match="TIMETABLE_PUBLISHED_IMMUTABLE"):
                    await sa.execute(
                        text(
                            "UPDATE timetable_sessions SET timetable_id = :draft_id WHERE id = :sid"
                        ),
                        {"draft_id": UUID(v2_id), "sid": UUID(s1_id)},
                    )

            # Verify published session stayed unchanged on cs_tt_id and v2_id did not receive it
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-u", source="test")
            ) as sa:
                row_pub = (
                    await sa.execute(
                        text(
                            "SELECT timetable_id, start_time "
                            "FROM timetable_sessions WHERE id = :sid"
                        ),
                        {"sid": UUID(s1_id)},
                    )
                ).one()
                assert row_pub[0] == UUID(cs_tt_id)
                assert str(row_pub[1]) == "09:00:00"
                assert (
                    await sa.execute(
                        text("SELECT count(*) FROM timetable_sessions WHERE timetable_id = :tid"),
                        {"tid": UUID(v2_id)},
                    )
                ).scalar_one() == 2

                # Draft -> Published reparenting MUST also be rejected
                with pytest.raises(DBAPIError, match="TIMETABLE_PUBLISHED_IMMUTABLE"):
                    await sa.execute(
                        text(
                            "UPDATE timetable_sessions SET timetable_id = :pub_id WHERE id = :sid"
                        ),
                        {"pub_id": UUID(cs_tt_id), "sid": UUID(v2_sess_id)},
                    )

            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-u", source="test")
            ) as sa:
                # Cross-tenant session transfer MUST be rejected
                with pytest.raises(DBAPIError):
                    await sa.execute(
                        text(
                            "UPDATE timetable_sessions SET tenant_id = :bt, timetable_id = :btt "
                            "WHERE id = :sid"
                        ),
                        {"bt": tenant_beta, "btt": beta_tt_id, "sid": UUID(v2_sess_id)},
                    )

            # Legitimate draft edit, draft-to-draft move, and draft delete continue working
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-u", source="test")
            ) as sa:
                await sa.execute(
                    text(
                        "UPDATE timetable_sessions "
                        "SET start_time = '11:00:00', end_time = '12:00:00' "
                        "WHERE id = :sid"
                    ),
                    {"sid": UUID(v2_sess_id)},
                )
                await sa.execute(
                    text("UPDATE timetable_sessions SET timetable_id = :dest WHERE id = :sid"),
                    {"dest": UUID(v2_id), "sid": UUID(v3_sess_id)},
                )
                await sa.execute(
                    text("DELETE FROM timetable_sessions WHERE id = :sid"),
                    {"sid": UUID(v3_sess_id)},
                )

            # Review -> Draft reparenting via SQL is also rejected (`TIMETABLE_NOT_DRAFT`)
            r_me_sess = await reg_c.post(
                f"/api/v1/academics/timetables/{me_tt_id}/sessions",
                json={
                    "course_section_id": str(sec_me1_a),
                    "room_id": room_shared,
                    "faculty_user_id": str(fac_me_user),
                    "day_of_week": "wednesday",
                    "start_time": "09:00:00",
                    "end_time": "10:00:00",
                    "session_type": "lecture",
                },
            )
            assert r_me_sess.status_code == 201
            me_sess_id = r_me_sess.json()["session"]["id"]
            assert (
                await reg_c.post(f"/api/v1/academics/timetables/{me_tt_id}/submit-review", json={})
            ).status_code == 200
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-u", source="test")
            ) as sa:
                with pytest.raises(DBAPIError, match="TIMETABLE_NOT_DRAFT"):
                    await sa.execute(
                        text("UPDATE timetable_sessions SET timetable_id = :dest WHERE id = :sid"),
                        {"dest": UUID(v2_id), "sid": UUID(me_sess_id)},
                    )
            assert (
                await reg_c.post(f"/api/v1/academics/timetables/{me_tt_id}/return-draft", json={})
            ).status_code == 200
            assert (
                await reg_c.delete(f"/api/v1/academics/timetable-sessions/{me_sess_id}")
            ).status_code == 200

            # 6c. Cross-timezone DST conflict detection & concurrent publication revalidation race
            #     CS dept-wide timetable (Asia/Kolkata) Tuesday 14:00-15:00 IST == 08:30-09:30 UTC
            #     ME timetable (Europe/London) Tuesday 08:30-09:30:
            #       2029-10-02..23 (BST +01:00) == 07:30-08:30 UTC (adjacent, NO overlap)
            #       2029-10-30..11-27 (GMT +00:00) == 08:30-09:30 UTC (CONFLICT!)
            r_cs_dept = await reg_c.post(
                "/api/v1/academics/timetables",
                json={
                    "academic_term_id": str(term_alpha),
                    "department_id": str(dept_cs),
                    "name": "CS Dept Fall 2029 IST",
                    "timezone": "Asia/Kolkata",
                    "effective_start_date": "2029-10-01",
                    "effective_end_date": "2029-11-30",
                },
            )
            assert r_cs_dept.status_code == 201
            cs_dept_id = r_cs_dept.json()["id"]
            r_cs_dst_s = await reg_c.post(
                f"/api/v1/academics/timetables/{cs_dept_id}/sessions",
                json={
                    "course_section_id": str(sec_cs1_a),
                    "room_id": room_shared,
                    "day_of_week": "tuesday",
                    "start_time": "14:00:00",
                    "end_time": "15:00:00",
                },
            )
            assert r_cs_dst_s.status_code == 201

            r_me_patch = await reg_c.patch(
                f"/api/v1/academics/timetables/{me_tt_id}",
                json={
                    "timezone": "Europe/London",
                    "effective_start_date": "2029-10-01",
                    "effective_end_date": "2029-11-30",
                },
            )
            assert r_me_patch.status_code == 200
            r_me_dst_s = await reg_c.post(
                f"/api/v1/academics/timetables/{me_tt_id}/sessions",
                json={
                    "course_section_id": str(sec_me1_a),
                    "room_id": room_shared,
                    "day_of_week": "tuesday",
                    "start_time": "08:30:00",
                    "end_time": "09:30:00",
                },
            )
            assert r_me_dst_s.status_code == 201
            me_dst_sess_id = r_me_dst_s.json()["session"]["id"]

            # Approve both before either publishes (simulates simultaneous pre-publication approval)
            for tid in (cs_dept_id, me_tt_id):
                assert (
                    await reg_c.post(f"/api/v1/academics/timetables/{tid}/submit-review", json={})
                ).status_code == 200
                assert (
                    await reg_c.post(f"/api/v1/academics/timetables/{tid}/approve", json={})
                ).status_code == 200

            # Concurrent publish MUST allow only one and reject the second with 409 DST conflict!
            pub_cs_r, pub_me_r = await asyncio.gather(
                reg_c.post(f"/api/v1/academics/timetables/{cs_dept_id}/publish", json={}),
                reg_c.post(f"/api/v1/academics/timetables/{me_tt_id}/publish", json={}),
            )
            pub_codes = sorted([pub_cs_r.status_code, pub_me_r.status_code])
            assert pub_codes == [200, 409]
            blocked_resp = pub_me_r if pub_me_r.status_code == 409 else pub_cs_r
            blocked_tid = me_tt_id if pub_me_r.status_code == 409 else cs_dept_id
            assert blocked_resp.json()["code"] == "TIMETABLE_HAS_CONFLICTS"

            # Moving the blocked session before the 2029-10-28 DST transition clears conflict
            cs_dst_sess_id = r_cs_dst_s.json()["session"]["id"]
            assert (
                await reg_c.post(
                    f"/api/v1/academics/timetables/{blocked_tid}/return-draft", json={}
                )
            ).status_code == 200
            fix_sid = me_dst_sess_id if blocked_tid == me_tt_id else cs_dst_sess_id
            r_dst_fixed = await reg_c.patch(
                f"/api/v1/academics/timetable-sessions/{fix_sid}",
                json={"effective_end_date": "2029-10-27"},
            )
            assert r_dst_fixed.status_code == 200
            assert r_dst_fixed.json()["validation"]["has_blocking_conflicts"] is False

        # 7. Verify RLS flags, least-privilege grants, trigger presence & audit events
        async with mig_db.unscoped_session() as mdb:
            for tbl in TIMETABLE_TABLES:
                rls_row = (
                    await mdb.execute(
                        text(
                            "SELECT relrowsecurity, relforcerowsecurity "
                            "FROM pg_class WHERE relname = :t"
                        ),
                        {"t": tbl},
                    )
                ).one()
                assert rls_row == (True, True)
                pol_count = (
                    await mdb.execute(
                        text("SELECT count(*) FROM pg_policies WHERE tablename = :t"),
                        {"t": tbl},
                    )
                ).scalar_one()
                assert pol_count == 2

                grants = {
                    r[0]
                    for r in (
                        await mdb.execute(
                            text(
                                "SELECT privilege_type FROM information_schema.role_table_grants "
                                "WHERE grantee = 'campusos_app' AND table_name = :t"
                            ),
                            {"t": tbl},
                        )
                    ).all()
                }
                if tbl == "timetable_sessions":
                    assert grants == {"SELECT", "INSERT", "UPDATE", "DELETE"}
                else:
                    assert grants == {"SELECT", "INSERT", "UPDATE"}

            trg_fn_src = (
                await mdb.execute(
                    text(
                        "SELECT prosrc FROM pg_proc "
                        "WHERE proname = 'campusos_enforce_draft_timetable_session_write'"
                    )
                )
            ).scalar_one()
            assert "TIMETABLE_SESSION_TENANT_IMMUTABLE" in trg_fn_src
            assert "FOR UPDATE" in trg_fn_src
            assert "LEAST(" in trg_fn_src and "GREATEST(" in trg_fn_src

        # 7b. Deterministic PostgreSQL lock concurrency races using independent connections
        async def _wait_for_pg_lock(backend_pid: int) -> None:
            # Query via app_db (same campusos_app role) so pg_stat_activity / pg_locks are visible
            for _ in range(200):
                async with app_db.unscoped_session() as probe:
                    blocked = (
                        await probe.execute(
                            text(
                                "SELECT EXISTS ("
                                "  SELECT 1 FROM pg_locks "
                                "  WHERE pid = :pid AND NOT granted"
                                ") OR EXISTS ("
                                "  SELECT 1 FROM pg_stat_activity "
                                "  WHERE pid = :pid AND wait_event_type = 'Lock'"
                                ")"
                            ),
                            {"pid": backend_pid},
                        )
                    ).scalar_one()
                    if blocked:
                        return
                await asyncio.sleep(0.01)
            pytest.fail(f"Expected backend pid {backend_pid} to block on PostgreSQL row lock.")

        # Prepare dedicated draft timetables for deterministic locking proofs (via campusos_app)
        async with _auth_client(
            app, session_token="sess-tt-reg", csrf_token="csrf-tt-reg"
        ) as reg_c:
            race_year = uuid.uuid4()
            race_term = uuid.uuid4()
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-u", source="test")
            ) as sa:
                await sa.execute(
                    text(
                        "INSERT INTO academic_years "
                        "(id, tenant_id, name, code, start_date, end_date, status) VALUES "
                        "(:y, :t, '2031-2032', 'AY31', '2031-07-01', '2032-06-30', 'draft')"
                    ),
                    {"y": race_year, "t": tenant_alpha},
                )
                await sa.execute(
                    text(
                        "INSERT INTO academic_terms "
                        "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                        "status) VALUES "
                        "(:tm, :t, :y, 'Fall 2031', 'FALL31', '2031-08-01', '2031-12-15', 'draft')"
                    ),
                    {"tm": race_term, "t": tenant_alpha, "y": race_year},
                )

            async def _mk_draft_tt(name: str, dept: UUID, ver: int) -> tuple[UUID, UUID]:
                tt_uid = uuid.uuid4()
                sess_uid = uuid.uuid4()
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-u", source="test")
                ) as sa:
                    await sa.execute(
                        text(
                            "INSERT INTO timetables "
                            "(id, tenant_id, academic_year_id, academic_term_id, department_id, "
                            "version_number, name, status, timezone, effective_start_date, "
                            "effective_end_date) VALUES "
                            "(:tt, :t, :y, :tm, :d, :ver, :nm, 'draft', 'Asia/Kolkata', "
                            "'2031-08-01', '2031-12-15')"
                        ),
                        {
                            "tt": tt_uid,
                            "t": tenant_alpha,
                            "y": race_year,
                            "tm": race_term,
                            "d": dept,
                            "ver": ver,
                            "nm": name,
                        },
                    )
                    await sa.execute(
                        text(
                            "INSERT INTO timetable_sessions "
                            "(id, tenant_id, timetable_id, course_offering_id, course_section_id, "
                            "room_id, day_of_week, start_time, end_time, effective_start_date, "
                            "effective_end_date, session_type) VALUES "
                            "(:sid, :t, :tt, :off, :sec, :rm, 'thursday', '09:00:00', '10:00:00', "
                            "'2031-08-01', '2031-12-15', 'lecture')"
                        ),
                        {
                            "sid": sess_uid,
                            "t": tenant_alpha,
                            "tt": tt_uid,
                            "off": off_cs1,
                            "sec": sec_cs1_a,
                            "rm": UUID(room_cs_1),
                        },
                    )
                return tt_uid, sess_uid

            tt_race_ins, _ = await _mk_draft_tt("Race Insert TT", dept_cs, 1)
            tt_race_upd, s_race_upd = await _mk_draft_tt("Race Update TT", dept_me, 2)
            tt_race_del, s_race_del = await _mk_draft_tt("Race Delete TT", dept_cs, 3)
            tt_draft_a, s_draft_a = await _mk_draft_tt("Draft A", dept_cs, 4)
            tt_draft_b, s_draft_b = await _mk_draft_tt("Draft B", dept_me, 5)
            del reg_c  # used only for tenant context reminder; raw SQL below uses app_db

            async def _begin_tenant_tx():
                stack = AsyncExitStack()
                sess = await stack.enter_async_context(
                    app_db.tenant_session(
                        TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-u", source="test")
                    )
                )
                pid = (await sess.execute(text("SELECT pg_backend_pid()"))).scalar_one()
                return stack, sess, int(pid)

            # Race 1a: Pub locks 'published' -> INSERT blocks -> pub commits -> INSERT rejected
            st_pub, c_pub, _ = await _begin_tenant_tx()
            st_ins, c_ins, pid_ins = await _begin_tenant_tx()
            ins_sid = uuid.uuid4()
            try:
                await c_pub.execute(
                    text(
                        "UPDATE timetables SET status = 'published', published_at = now() "
                        "WHERE id = :tid"
                    ),
                    {"tid": tt_race_ins},
                )
                ins_task = asyncio.create_task(
                    c_ins.execute(
                        text(
                            "INSERT INTO timetable_sessions "
                            "(id, tenant_id, timetable_id, course_offering_id, course_section_id, "
                            "room_id, day_of_week, start_time, end_time, effective_start_date, "
                            "effective_end_date, session_type) VALUES "
                            "(:sid, :t, :tt, :off, :sec, :rm, 'friday', '09:00:00', '10:00:00', "
                            "'2031-08-01', '2031-12-15', 'lecture')"
                        ),
                        {
                            "sid": ins_sid,
                            "t": tenant_alpha,
                            "tt": tt_race_ins,
                            "off": off_cs2,
                            "sec": sec_cs2_a,
                            "rm": UUID(room_shared),
                        },
                    )
                )
                await _wait_for_pg_lock(pid_ins)
                await c_pub.commit()
                with pytest.raises(DBAPIError, match="TIMETABLE_PUBLISHED_IMMUTABLE"):
                    await ins_task
                await c_ins.rollback()
            finally:
                await st_pub.aclose()
                await st_ins.aclose()

            # Race 1b: INSERT locks parent -> pub blocks -> INSERT commits -> pub sees new session
            st_s1, c_sess_first, _ = await _begin_tenant_tx()
            st_p2, c_pub_second, pid_pub2 = await _begin_tenant_tx()
            try:
                await c_sess_first.execute(
                    text(
                        "INSERT INTO timetable_sessions "
                        "(id, tenant_id, timetable_id, course_offering_id, course_section_id, "
                        "room_id, day_of_week, start_time, end_time, effective_start_date, "
                        "effective_end_date, session_type) VALUES "
                        "(:sid, :t, :tt, :off, :sec, :rm, 'friday', '11:00:00', '12:00:00', "
                        "'2031-08-01', '2031-12-15', 'lecture')"
                    ),
                    {
                        "sid": uuid.uuid4(),
                        "t": tenant_alpha,
                        "tt": tt_draft_a,
                        "off": off_cs2,
                        "sec": sec_cs2_a,
                        "rm": UUID(room_shared),
                    },
                )
                pub_wait_task = asyncio.create_task(
                    c_pub_second.execute(
                        text("SELECT status FROM timetables WHERE id = :tid FOR UPDATE"),
                        {"tid": tt_draft_a},
                    )
                )
                await _wait_for_pg_lock(pid_pub2)
                await c_sess_first.commit()
                res_row = (await pub_wait_task).one()
                assert res_row[0] == "draft"
                cnt_after = (
                    await c_pub_second.execute(
                        text("SELECT count(*) FROM timetable_sessions WHERE timetable_id = :tid"),
                        {"tid": tt_draft_a},
                    )
                ).scalar_one()
                assert cnt_after == 2
                await c_pub_second.rollback()
            finally:
                await st_s1.aclose()
                await st_p2.aclose()

            # Race 2: Pub locks 'published' -> UPDATE blocks -> pub commits -> UPDATE rejected
            st_pub, c_pub, _ = await _begin_tenant_tx()
            st_upd, c_upd, pid_upd = await _begin_tenant_tx()
            try:
                await c_pub.execute(
                    text(
                        "UPDATE timetables SET status = 'published', published_at = now() "
                        "WHERE id = :tid"
                    ),
                    {"tid": tt_race_upd},
                )
                upd_task = asyncio.create_task(
                    c_upd.execute(
                        text(
                            "UPDATE timetable_sessions SET start_time = '14:00:00', "
                            "end_time = '15:00:00' WHERE id = :sid"
                        ),
                        {"sid": s_race_upd},
                    )
                )
                await _wait_for_pg_lock(pid_upd)
                await c_pub.commit()
                with pytest.raises(DBAPIError, match="TIMETABLE_PUBLISHED_IMMUTABLE"):
                    await upd_task
                await c_upd.rollback()
            finally:
                await st_pub.aclose()
                await st_upd.aclose()

            # Race 3: Pub locks 'published' -> DELETE blocks -> pub commits -> DELETE rejected
            st_pub, c_pub, _ = await _begin_tenant_tx()
            st_del, c_del, pid_del = await _begin_tenant_tx()
            try:
                await c_pub.execute(
                    text(
                        "UPDATE timetables SET status = 'published', published_at = now() "
                        "WHERE id = :tid"
                    ),
                    {"tid": tt_race_del},
                )
                del_task = asyncio.create_task(
                    c_del.execute(
                        text("DELETE FROM timetable_sessions WHERE id = :sid"),
                        {"sid": s_race_del},
                    )
                )
                await _wait_for_pg_lock(pid_del)
                await c_pub.commit()
                with pytest.raises(DBAPIError, match="TIMETABLE_PUBLISHED_IMMUTABLE"):
                    await del_task
                await c_del.rollback()
            finally:
                await st_pub.aclose()
                await st_del.aclose()

            # Verify none of the aborted post-publish writes took effect
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-u", source="test")
            ) as sa:
                assert (
                    await sa.execute(
                        text("SELECT count(*) FROM timetable_sessions WHERE id = :sid"),
                        {"sid": ins_sid},
                    )
                ).scalar_one() == 0
                assert (
                    str(
                        (
                            await sa.execute(
                                text("SELECT start_time FROM timetable_sessions WHERE id = :sid"),
                                {"sid": s_race_upd},
                            )
                        ).scalar_one()
                    )
                    == "09:00:00"
                )
                assert (
                    await sa.execute(
                        text("SELECT count(*) FROM timetable_sessions WHERE id = :sid"),
                        {"sid": s_race_del},
                    )
                ).scalar_one() == 1

            # Race 4: Two concurrent draft session operations on the SAME parent serialize safely
            st_d1, c_d1, _ = await _begin_tenant_tx()
            st_d2, c_d2, pid_d2 = await _begin_tenant_tx()
            d2_new_sid = uuid.uuid4()
            try:
                await c_d1.execute(
                    text(
                        "UPDATE timetable_sessions SET start_time = '10:00:00', "
                        "end_time = '11:00:00' WHERE id = :sid"
                    ),
                    {"sid": s_draft_a},
                )
                d2_task = asyncio.create_task(
                    c_d2.execute(
                        text(
                            "INSERT INTO timetable_sessions "
                            "(id, tenant_id, timetable_id, course_offering_id, course_section_id, "
                            "room_id, day_of_week, start_time, end_time, effective_start_date, "
                            "effective_end_date, session_type) VALUES "
                            "(:sid, :t, :tt, :off, :sec, :rm, 'saturday', '09:00:00', '10:00:00', "
                            "'2031-08-01', '2031-12-15', 'lecture')"
                        ),
                        {
                            "sid": d2_new_sid,
                            "t": tenant_alpha,
                            "tt": tt_draft_a,
                            "off": off_cs1,
                            "sec": sec_cs1_a,
                            "rm": UUID(room_cs_1),
                        },
                    )
                )
                await _wait_for_pg_lock(pid_d2)
                await c_d1.commit()
                await d2_task
                await c_d2.commit()
            finally:
                await st_d1.aclose()
                await st_d2.aclose()

            # Race 5: Concurrent bidirectional session moves (Draft A <-> Draft B)
            # serialize cleanly via canonical UUID ascending lock order
            st_m1, c_m1, _ = await _begin_tenant_tx()
            st_m2, c_m2, pid_m2 = await _begin_tenant_tx()
            try:
                await c_m1.execute(
                    text("UPDATE timetable_sessions SET timetable_id = :dest WHERE id = :sid"),
                    {"dest": tt_draft_b, "sid": s_draft_a},
                )
                m2_task = asyncio.create_task(
                    c_m2.execute(
                        text("UPDATE timetable_sessions SET timetable_id = :dest WHERE id = :sid"),
                        {"dest": tt_draft_a, "sid": s_draft_b},
                    )
                )
                await _wait_for_pg_lock(pid_m2)
                await c_m1.commit()
                await m2_task
                await c_m2.commit()
            finally:
                await st_m1.aclose()
                await st_m2.aclose()

            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-u", source="test")
            ) as sa:
                assert (
                    await sa.execute(
                        text("SELECT timetable_id FROM timetable_sessions WHERE id = :sid"),
                        {"sid": s_draft_a},
                    )
                ).scalar_one() == tt_draft_b
                assert (
                    await sa.execute(
                        text("SELECT timetable_id FROM timetable_sessions WHERE id = :sid"),
                        {"sid": s_draft_b},
                    )
                ).scalar_one() == tt_draft_a

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-u", source="test")
        ) as sa:
            actions = {
                r[0]
                for r in (
                    await sa.execute(text("SELECT DISTINCT action FROM authz_audit_events"))
                ).all()
            }
            assert {
                "academic.room.created",
                "academic.timetable.created",
                "academic.timetable.submitted_for_review",
                "academic.timetable.approved",
                "academic.timetable.published",
                "academic.timetable.version_created",
            }.issubset(actions)

        # 8. Verify 0012 -> 0011 -> 0012 (head) downgrade & re-upgrade round-trip
        _run_alembic(migration_url, "downgrade", "20261226_0011")
        _run_alembic(migration_url, "upgrade", "head")
    finally:
        await app_db.dispose()
        await mig_db.dispose()
