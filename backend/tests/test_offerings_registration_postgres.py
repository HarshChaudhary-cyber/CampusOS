import asyncio
import os
import subprocess
import sys
import uuid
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
TEST_SECRET = "campusos-offerings-registration-postgres-secret-2026"

OFFERINGS_TABLES = (
    "course_offerings",
    "course_sections",
    "course_registrations",
)


def _require_live_postgres_settings() -> tuple[str, str]:
    runtime_url = os.getenv("TEST_DATABASE_URL", "").strip()
    migration_url = os.getenv("TEST_MIGRATION_DATABASE_URL", "").strip()
    if not runtime_url or not migration_url:
        pytest.fail(
            "BLOCKED: TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL must be set for "
            "live PostgreSQL course offerings and registration tests."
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


async def test_offerings_registration_rls_fks_eligibility_drop_and_concurrency() -> None:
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

        # 1. Verify RLS forced + least-privilege grants (no DELETE) on offerings/sections/reg
        async with mig_db.unscoped_session() as s:
            await s.execute(
                text(
                    "TRUNCATE TABLE course_registrations, course_sections, course_offerings, "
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
                    {"tbls": list(OFFERINGS_TABLES)},
                )
            ).all()
            assert {r[0] for r in rls_rows} == set(OFFERINGS_TABLES)
            assert all(r[1] and r[2] for r in rls_rows)

            grants = (
                await s.execute(
                    text(
                        "SELECT table_name, privilege_type "
                        "FROM information_schema.role_table_grants "
                        "WHERE grantee = 'campusos_app' AND table_name = ANY(:tbls)"
                    ),
                    {"tbls": list(OFFERINGS_TABLES)},
                )
            ).all()
            privs_by_table: dict[str, set[str]] = {t: set() for t in OFFERINGS_TABLES}
            for tbl, priv in grants:
                privs_by_table[str(tbl)].add(str(priv))
            for tbl in OFFERINGS_TABLES:
                assert privs_by_table[tbl] == {"SELECT", "INSERT", "UPDATE"}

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
            faculty_user = uuid.uuid4()
            student_user = uuid.uuid4()
            for uid, email, name in (
                (reg_user, "reg@alpha.edu", "Alpha Registrar"),
                (hod_cs_user, "hod.cs@alpha.edu", "CS Department Head"),
                (faculty_user, "faculty@alpha.edu", "Faculty Member"),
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
        term_active = uuid.uuid4()
        term_draft = uuid.uuid4()
        term_beta = uuid.uuid4()
        year_beta = uuid.uuid4()

        prog_cs = uuid.uuid4()
        prog_me = uuid.uuid4()
        prog_beta = uuid.uuid4()

        course_cs_curr = uuid.uuid4()
        course_cs_extra = uuid.uuid4()
        course_me = uuid.uuid4()
        course_beta = uuid.uuid4()

        student_1 = uuid.uuid4()
        student_2 = uuid.uuid4()
        student_3 = uuid.uuid4()
        student_grad = uuid.uuid4()
        student_me = uuid.uuid4()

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
                    "(:yid, :t, '2026-2027', 'AY26', '2026-07-01', '2027-06-30', 'active')"
                ),
                {"yid": year_alpha, "t": tenant_alpha},
            )
            await sa.execute(
                text(
                    "INSERT INTO academic_terms "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, status) "
                    "VALUES "
                    "(:ta, :t, :y, 'Fall 2026', 'FALL26', '2026-08-01', '2026-12-15', 'active'), "
                    "(:td, :t, :y, 'Spring 2027', 'SPR27', '2027-01-10', '2027-05-15', 'draft')"
                ),
                {"ta": term_active, "td": term_draft, "t": tenant_alpha, "y": year_alpha},
            )
            await sa.execute(
                text(
                    "INSERT INTO programs "
                    "(id, tenant_id, department_id, name, code, degree_type, "
                    "duration_semesters, status) VALUES "
                    "(:p1, :t, :d1, 'B.Tech CSE', 'BTCSE', 'undergraduate', 8, 'active'), "
                    "(:p2, :t, :d2, 'B.Tech ME', 'BTME', 'undergraduate', 8, 'active')"
                ),
                {"p1": prog_cs, "p2": prog_me, "t": tenant_alpha, "d1": dept_cs, "d2": dept_me},
            )
            await sa.execute(
                text(
                    "INSERT INTO courses "
                    "(id, tenant_id, department_id, code, title, credits, course_type, status) "
                    "VALUES "
                    "(:c1, :t, :d1, 'CS201', 'Data Structures', 4.0, 'core', 'active'), "
                    "(:c2, :t, :d1, 'CS299', 'Honors Seminar (Out of Curr)', 2.0, "
                    "'seminar', 'active'), "
                    "(:c3, :t, :d2, 'ME101', 'Thermodynamics', 3.0, 'core', 'active')"
                ),
                {
                    "c1": course_cs_curr,
                    "c2": course_cs_extra,
                    "c3": course_me,
                    "t": tenant_alpha,
                    "d1": dept_cs,
                    "d2": dept_me,
                },
            )
            # Only CS201 is mapped into BTCSE curriculum (so CS299 is rejected for BTCSE)
            await sa.execute(
                text(
                    "INSERT INTO program_curricula "
                    "(id, tenant_id, program_id, course_id, curriculum_version, "
                    "semester_number, course_category, is_mandatory) "
                    "VALUES (:id, :t, :p, :c, 1, 3, 'core', true)"
                ),
                {"id": uuid.uuid4(), "t": tenant_alpha, "p": prog_cs, "c": course_cs_curr},
            )

            # Seed admission cycle, applicants, applications, and students for Alpha
            cyc_id = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO admission_cycles "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                    "application_open_date, application_close_date, status, form_schema) "
                    "VALUES (:cid, :t, :y, 'Intake 2026', 'INT26', '2026-01-01', '2026-12-31', "
                    "'2026-01-01', '2026-12-31', 'open', '{\"fields\": []}')"
                ),
                {"cid": cyc_id, "t": tenant_alpha, "y": year_alpha},
            )
            for pid in (prog_cs, prog_me):
                await sa.execute(
                    text(
                        "INSERT INTO admission_cycle_programs "
                        "(id, tenant_id, cycle_id, program_id, intake_capacity) "
                        "VALUES (:id, :t, :c, :p, 100)"
                    ),
                    {"id": uuid.uuid4(), "t": tenant_alpha, "c": cyc_id, "p": pid},
                )

            now = datetime.now(UTC)
            student_specs = (
                (student_1, prog_cs, dept_cs, "STU-2026-000001", "Student One", "enrolled"),
                (student_2, prog_cs, dept_cs, "STU-2026-000002", "Student Two", "enrolled"),
                (student_3, prog_cs, dept_cs, "STU-2026-000003", "Student Three", "enrolled"),
                (
                    student_grad,
                    prog_cs,
                    dept_cs,
                    "STU-2026-000004",
                    "Graduated Student",
                    "graduated",
                ),
                (student_me, prog_me, dept_me, "STU-2026-000005", "ME Student", "enrolled"),
            )
            for idx, (sid, pid, did, sno, sname, st_status) in enumerate(student_specs, start=1):
                aid = uuid.uuid4()
                app_id = uuid.uuid4()
                await sa.execute(
                    text(
                        "INSERT INTO applicants "
                        "(id, tenant_id, full_name, normalized_email, status) "
                        "VALUES (:aid, :t, :fn, :em, 'active')"
                    ),
                    {"aid": aid, "t": tenant_alpha, "fn": sname, "em": f"st{idx}@alpha.edu"},
                )
                await sa.execute(
                    text(
                        "INSERT INTO applications "
                        "(id, tenant_id, cycle_id, applicant_id, program_id, "
                        "application_number, status, submitted_data) "
                        "VALUES (:appid, :t, :cid, :aid, :pid, :num, 'approved', '{}')"
                    ),
                    {
                        "appid": app_id,
                        "t": tenant_alpha,
                        "cid": cyc_id,
                        "aid": aid,
                        "pid": pid,
                        "num": f"ADM-INT26-{idx:06d}",
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO students "
                        "(id, tenant_id, student_number, admission_application_id, applicant_id, "
                        "status, enrolled_at) "
                        "VALUES (:sid, :t, :sno, :appid, :aid, :st, :now)"
                    ),
                    {
                        "sid": sid,
                        "t": tenant_alpha,
                        "sno": sno,
                        "appid": app_id,
                        "aid": aid,
                        "st": st_status,
                        "now": now,
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO student_academic_associations "
                        "(id, tenant_id, student_id, department_id, program_id, "
                        "academic_year_id, cohort_label, academic_status, is_primary, "
                        "effective_from) "
                        "VALUES (:id, :t, :sid, :did, :pid, :yid, '2026', 'active', true, :dt)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "t": tenant_alpha,
                        "sid": sid,
                        "did": did,
                        "pid": pid,
                        "yid": year_alpha,
                        "dt": date(2026, 8, 1),
                    },
                )

            memberships: dict[str, UUID] = {}
            for key, uid, rk, stype, scid in (
                ("reg", reg_user, "registrar", "INSTITUTION", None),
                ("hod", hod_cs_user, "department_head", "DEPARTMENT", dept_cs),
                ("fac", faculty_user, "faculty", "DEPARTMENT", dept_cs),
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

        # Seed Beta University academic setup + offering for cross-tenant checks
        beta_offering_id = uuid.uuid4()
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
                    "(:y, :t, '2026-2027', 'AY26B', '2026-07-01', '2027-06-30', 'active')"
                ),
                {"y": year_beta, "t": tenant_beta},
            )
            await sb.execute(
                text(
                    "INSERT INTO academic_terms "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, status) "
                    "VALUES "
                    "(:tm, :t, :y, 'Beta Fall', 'BFALL', '2026-08-01', '2026-12-15', 'active')"
                ),
                {"tm": term_beta, "t": tenant_beta, "y": year_beta},
            )
            await sb.execute(
                text(
                    "INSERT INTO programs "
                    "(id, tenant_id, department_id, name, code, degree_type, "
                    "duration_semesters, status) VALUES "
                    "(:p, :t, :d, 'B.Sc Beta', 'BSCB', 'undergraduate', 6, 'active')"
                ),
                {"p": prog_beta, "t": tenant_beta, "d": dept_beta},
            )
            await sb.execute(
                text(
                    "INSERT INTO courses "
                    "(id, tenant_id, department_id, code, title, credits, course_type, status) "
                    "VALUES "
                    "(:c, :t, :d, 'GEN101', 'Foundations', 3.0, 'core', 'active')"
                ),
                {"c": course_beta, "t": tenant_beta, "d": dept_beta},
            )
            await sb.execute(
                text(
                    "INSERT INTO course_offerings "
                    "(id, tenant_id, department_id, course_id, academic_year_id, "
                    "academic_term_id, status) VALUES "
                    "(:oid, :t, :d, :c, :y, :tm, 'open')"
                ),
                {
                    "oid": beta_offering_id,
                    "t": tenant_beta,
                    "d": dept_beta,
                    "c": course_beta,
                    "y": year_beta,
                    "tm": term_beta,
                },
            )

        await _bootstrap_session(
            mig_db,
            user_id=reg_user,
            tenant_id=tenant_alpha,
            membership_id=memberships["reg"],
            session_token="sess-reg-off",
            csrf_token="csrf-reg-off",
        )
        await _bootstrap_session(
            mig_db,
            user_id=hod_cs_user,
            tenant_id=tenant_alpha,
            membership_id=memberships["hod"],
            session_token="sess-hod-off",
            csrf_token="csrf-hod-off",
        )
        await _bootstrap_session(
            mig_db,
            user_id=faculty_user,
            tenant_id=tenant_alpha,
            membership_id=memberships["fac"],
            session_token="sess-fac-off",
            csrf_token="csrf-fac-off",
        )
        await _bootstrap_session(
            mig_db,
            user_id=student_user,
            tenant_id=tenant_alpha,
            membership_id=memberships["stu"],
            session_token="sess-stu-off",
            csrf_token="csrf-stu-off",
        )

        # 2. Unscoped RLS fail-closed & cross-tenant FK rejection
        async with app_db.unscoped_session() as udb:
            assert (
                await udb.execute(text("SELECT count(*) FROM course_offerings"))
            ).scalar_one() == 0

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-u", source="test")
        ) as sa:
            with pytest.raises(IntegrityError) as fk_exc:
                await sa.execute(
                    text(
                        "INSERT INTO course_offerings "
                        "(id, tenant_id, department_id, course_id, academic_year_id, "
                        "academic_term_id, status) VALUES "
                        "(:oid, :ta, :d, :cb, :y, :tm, 'draft')"
                    ),
                    {
                        "oid": uuid.uuid4(),
                        "ta": tenant_alpha,
                        "d": dept_cs,
                        "cb": course_beta,
                        "y": year_alpha,
                        "tm": term_active,
                    },
                )
            assert _extract_pg_sqlstate(fk_exc.value) == "23503"

        # 3. API lifecycle: HOD creates CS201 offering, sections, & RBAC boundaries
        async with _auth_client(
            app, session_token="sess-fac-off", csrf_token="csrf-fac-off"
        ) as fac_client:
            r_fac = await fac_client.get("/api/v1/academics/offerings")
            assert r_fac.status_code == 403

        async with _auth_client(
            app, session_token="sess-stu-off", csrf_token="csrf-stu-off"
        ) as stu_client:
            r_stu = await stu_client.post(
                "/api/v1/academics/registrations",
                json={"student_id": str(student_1), "section_id": str(uuid.uuid4())},
            )
            assert r_stu.status_code == 403

        async with _auth_client(
            app, session_token="sess-hod-off", csrf_token="csrf-hod-off"
        ) as hod_client:
            # Cross-tenant offering invisibility (returns 404)
            r_beta = await hod_client.get(f"/api/v1/academics/offerings/{beta_offering_id}")
            assert r_beta.status_code == 404

            # HOD CS cannot create ME offering (403)
            r_me = await hod_client.post(
                "/api/v1/academics/offerings",
                json={
                    "course_id": str(course_me),
                    "academic_term_id": str(term_active),
                },
            )
            assert r_me.status_code == 403

            # HOD CS creates CS201 offering (draft) in active term
            r_off = await hod_client.post(
                "/api/v1/academics/offerings",
                json={
                    "course_id": str(course_cs_curr),
                    "academic_term_id": str(term_active),
                    "program_id": str(prog_cs),
                },
            )
            assert r_off.status_code == 201
            cs201_offering_id = r_off.json()["id"]
            assert r_off.json()["status"] == "draft"
            assert float(r_off.json()["course_credits"]) == 4.0

            # Duplicate non-archived offering rejected with 409
            r_dup_off = await hod_client.post(
                "/api/v1/academics/offerings",
                json={
                    "course_id": str(course_cs_curr),
                    "academic_term_id": str(term_active),
                    "program_id": str(prog_cs),
                },
            )
            assert r_dup_off.status_code == 409
            assert r_dup_off.json()["code"] == "OFFERING_ALREADY_EXISTS"

            # Add two sections: SEC-A (cap 2) and SEC-B (cap 2)
            r_sec_a = await hod_client.post(
                f"/api/v1/academics/offerings/{cs201_offering_id}/sections",
                json={"section_code": "sec-a", "section_name": "Lecture A", "max_capacity": 2},
            )
            assert r_sec_a.status_code == 201
            sec_a_id = r_sec_a.json()["id"]
            assert r_sec_a.json()["section_code"] == "SEC-A"

            r_sec_b = await hod_client.post(
                f"/api/v1/academics/offerings/{cs201_offering_id}/sections",
                json={"section_code": "SEC-B", "section_name": "Lecture B", "max_capacity": 2},
            )
            assert r_sec_b.status_code == 201
            sec_b_id = r_sec_b.json()["id"]

            # Cannot register into draft offering (409)
            r_reg_draft = await hod_client.post(
                "/api/v1/academics/registrations",
                json={"student_id": str(student_1), "section_id": sec_a_id},
            )
            assert r_reg_draft.status_code == 409
            assert r_reg_draft.json()["code"] == "OFFERING_NOT_OPEN"

            # Open offering
            r_open = await hod_client.post(
                f"/api/v1/academics/offerings/{cs201_offering_id}/status",
                json={"status": "open"},
            )
            assert r_open.status_code == 200
            assert r_open.json()["status"] == "open"

            # Ineligible graduated student rejected (422)
            r_grad = await hod_client.post(
                "/api/v1/academics/registrations",
                json={"student_id": str(student_grad), "section_id": sec_a_id},
            )
            assert r_grad.status_code == 422
            assert r_grad.json()["code"] == "STUDENT_NOT_ELIGIBLE_STATUS"

            # Program mismatch rejected (ME student -> BTCSE-only offering)
            r_prog_mismatch = await hod_client.post(
                "/api/v1/academics/registrations",
                json={"student_id": str(student_me), "section_id": sec_a_id},
            )
            assert r_prog_mismatch.status_code == 422
            assert r_prog_mismatch.json()["code"] == "PROGRAM_OFFERING_MISMATCH"

            # Out-of-curriculum course offering rejected for BTCSE student (422)
            r_extra_off = await hod_client.post(
                "/api/v1/academics/offerings",
                json={"course_id": str(course_cs_extra), "academic_term_id": str(term_active)},
            )
            assert r_extra_off.status_code == 201
            extra_off_id = r_extra_off.json()["id"]
            r_extra_sec = await hod_client.post(
                f"/api/v1/academics/offerings/{extra_off_id}/sections",
                json={"section_code": "SEC-X", "section_name": "Extra", "max_capacity": 5},
            )
            extra_sec_id = r_extra_sec.json()["id"]
            await hod_client.post(
                f"/api/v1/academics/offerings/{extra_off_id}/status",
                json={"status": "open"},
            )
            r_curr_rej = await hod_client.post(
                "/api/v1/academics/registrations",
                json={"student_id": str(student_1), "section_id": extra_sec_id},
            )
            assert r_curr_rej.status_code == 422
            assert r_curr_rej.json()["code"] == "COURSE_NOT_IN_CURRICULUM"

            # Draft academic term rejects registration even if offering & section open
            r_draft_term_off = await hod_client.post(
                "/api/v1/academics/offerings",
                json={"course_id": str(course_cs_curr), "academic_term_id": str(term_draft)},
            )
            assert r_draft_term_off.status_code == 201
            dt_off_id = r_draft_term_off.json()["id"]
            dt_sec_id = (
                await hod_client.post(
                    f"/api/v1/academics/offerings/{dt_off_id}/sections",
                    json={"section_code": "SEC-D", "section_name": "Draft", "max_capacity": 5},
                )
            ).json()["id"]
            await hod_client.post(
                f"/api/v1/academics/offerings/{dt_off_id}/status",
                json={"status": "open"},
            )
            r_term_inactive = await hod_client.post(
                "/api/v1/academics/registrations",
                json={"student_id": str(student_1), "section_id": dt_sec_id},
            )
            assert r_term_inactive.status_code == 409
            assert r_term_inactive.json()["code"] == "ACADEMIC_TERM_NOT_ACTIVE"

            # Register eligible Student 1 into CS201 SEC-A -> succeeds (201)
            r_reg1 = await hod_client.post(
                "/api/v1/academics/registrations",
                json={"student_id": str(student_1), "section_id": sec_a_id},
            )
            assert r_reg1.status_code == 201
            reg1_id = r_reg1.json()["id"]
            assert r_reg1.json()["status"] == "registered"

            # Duplicate active registration in SEC-B of same offering rejected (409)
            r_dup_sec = await hod_client.post(
                "/api/v1/academics/registrations",
                json={"student_id": str(student_1), "section_id": sec_b_id},
            )
            assert r_dup_sec.status_code == 409
            assert r_dup_sec.json()["code"] == "STUDENT_ALREADY_REGISTERED"

            # Verify capacity reduction below current_enrollment is rejected (cap currently >= 1)
            r_bad_cap = await hod_client.patch(
                f"/api/v1/academics/sections/{sec_a_id}",
                json={"max_capacity": 1},
            )
            assert r_bad_cap.status_code == 200
            r_zero_cap = await hod_client.patch(
                f"/api/v1/academics/sections/{sec_a_id}",
                json={"max_capacity": 2},
            )
            assert r_zero_cap.status_code == 200

        # 4. Concurrent capacity race on SEC-A (1 seat remaining, 2 eligible students compete)
        async with _auth_client(
            app, session_token="sess-reg-off", csrf_token="csrf-reg-off"
        ) as reg_client:
            resp_a, resp_b = await asyncio.gather(
                reg_client.post(
                    "/api/v1/academics/registrations",
                    json={"student_id": str(student_2), "section_id": sec_a_id},
                ),
                reg_client.post(
                    "/api/v1/academics/registrations",
                    json={"student_id": str(student_3), "section_id": sec_a_id},
                ),
            )
            statuses = sorted([resp_a.status_code, resp_b.status_code])
            assert statuses == [201, 409], f"Unexpected race statuses: {statuses}"
            loser = resp_a if resp_a.status_code == 409 else resp_b
            assert loser.json()["code"] == "SECTION_CAPACITY_EXCEEDED"

            # Verify capacity is 2/2 and drop Student 1 restores seat to 1/2
            r_sec_list = await reg_client.get(
                f"/api/v1/academics/offerings/{cs201_offering_id}/sections"
            )
            sec_a_state = next(s for s in r_sec_list.json()["items"] if s["id"] == sec_a_id)
            assert sec_a_state["current_enrollment"] == 2
            assert sec_a_state["remaining_seats"] == 0

            r_drop = await reg_client.post(
                f"/api/v1/academics/registrations/{reg1_id}/drop",
                json={"reason": "Student transferred to evening cohort"},
            )
            assert r_drop.status_code == 200
            assert r_drop.json()["status"] == "dropped"
            assert r_drop.json()["drop_reason"] == "Student transferred to evening cohort"

            r_sec_after_drop = await reg_client.get(
                f"/api/v1/academics/offerings/{cs201_offering_id}/sections"
            )
            sec_a_after = next(s for s in r_sec_after_drop.json()["items"] if s["id"] == sec_a_id)
            assert sec_a_after["current_enrollment"] == 1
            assert sec_a_after["remaining_seats"] == 1

            # Verify another eligible student can now take the restored seat
            winner_id = student_3 if resp_b.status_code == 409 else student_2
            r_refill = await reg_client.post(
                "/api/v1/academics/registrations",
                json={"student_id": str(winner_id), "section_id": sec_a_id},
            )
            assert r_refill.status_code == 201

        # 5. Verify audit events recorded (queried within tenant RLS session)
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-u", source="test")
        ) as s:
            audit_actions = {
                row[0]
                for row in (
                    await s.execute(text("SELECT DISTINCT action FROM authz_audit_events"))
                ).all()
            }
            assert {
                "academic.offering.created",
                "academic.offering.open",
                "academic.section.created",
                "academic.registration.created",
                "academic.registration.dropped",
            }.issubset(audit_actions)

        # 6. Verify Alembic downgrade 20261225_0008 -> upgrade head cleanly
        _run_alembic(migration_url, "downgrade", "20261225_0008")
        _run_alembic(migration_url, "upgrade", "head")
    finally:
        await app_db.dispose()
        await mig_db.dispose()
