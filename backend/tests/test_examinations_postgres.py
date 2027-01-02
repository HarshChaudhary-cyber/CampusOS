import asyncio
import json
import os
import subprocess
import sys
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from app.core.tenancy import TenantContext
from app.database.disposable_guard import verify_disposable_connection_pair
from app.database.session import DatabaseManager
from app.main import create_app

pytestmark = pytest.mark.postgres

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_SECRET = "campusos-examinations-postgres-security-secret-2026"

EXAM_DOMAIN_TABLES = (
    "examination_cycles",
    "examinations",
    "examination_assessment_components",
    "examination_sessions",
    "examination_candidates",
    "examination_seating",
    "examination_marks",
    "examination_results",
)
ALL_EXAM_TABLES = (*EXAM_DOMAIN_TABLES, "examination_audit_events")


def _require_live_postgres_settings() -> tuple[str, str]:
    runtime_url = os.getenv("TEST_DATABASE_URL", "").strip()
    migration_url = os.getenv("TEST_MIGRATION_DATABASE_URL", "").strip()
    if not runtime_url or not migration_url:
        pytest.fail(
            "BLOCKED: TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL must be set for "
            "live PostgreSQL examination security tests."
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


async def test_examinations_rls_constraints_and_lifecycle() -> None:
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
                    "TRUNCATE TABLE examination_audit_events, examination_results, "
                    "examination_marks, examination_seating, examination_candidates, "
                    "examination_sessions, examination_assessment_components, examinations, "
                    "examination_cycles, attendance_audit_events, attendance_records, "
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
                    {"tbls": list(ALL_EXAM_TABLES)},
                )
            ).all()
            assert {r[0] for r in rls_rows} == set(ALL_EXAM_TABLES)
            assert all(r[1] and r[2] for r in rls_rows)

            grants = (
                await s.execute(
                    text(
                        "SELECT table_name, privilege_type "
                        "FROM information_schema.role_table_grants "
                        "WHERE grantee = 'campusos_app' AND table_name = ANY(:tbls)"
                    ),
                    {"tbls": list(ALL_EXAM_TABLES)},
                )
            ).all()
            grant_map: dict[str, set[str]] = {t: set() for t in ALL_EXAM_TABLES}
            for tbl, priv in grants:
                grant_map[tbl].add(priv)
            for tbl in EXAM_DOMAIN_TABLES:
                assert grant_map[tbl] == {"SELECT", "INSERT", "UPDATE"}
            assert grant_map["examination_audit_events"] == {"SELECT", "INSERT"}

            role_rows = (await s.execute(text("SELECT key, id FROM roles"))).all()
            roles = {str(k): v for k, v in role_rows}

            tenant_a = uuid.uuid4()
            tenant_b = uuid.uuid4()
            dept_cs = uuid.uuid4()
            dept_me = uuid.uuid4()
            dept_b = uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'Exam Alpha Univ', 'exam-alpha', 'IN', 'active'), "
                    "(:tb, 'Exam Beta Univ', 'exam-beta', 'IN', 'active')"
                ),
                {"ta": tenant_a, "tb": tenant_b},
            )

            exam_ctrl_id = uuid.uuid4()
            hod_cs_id = uuid.uuid4()
            faculty_assigned_id = uuid.uuid4()
            faculty_other_id = uuid.uuid4()
            stu1_user_id = uuid.uuid4()
            stu2_user_id = uuid.uuid4()
            beta_ctrl_id = uuid.uuid4()
            for uid, email, name in (
                (exam_ctrl_id, "controller@alpha.edu", "Exam Controller"),
                (hod_cs_id, "hodcs@alpha.edu", "HOD CS"),
                (faculty_assigned_id, "fac.a@alpha.edu", "Faculty A"),
                (faculty_other_id, "fac.b@alpha.edu", "Faculty B"),
                (stu1_user_id, "stu1@alpha.edu", "Student One"),
                (stu2_user_id, "stu2@alpha.edu", "Student Two"),
                (beta_ctrl_id, "controller@beta.edu", "Beta Controller"),
            ):
                await s.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:uid, :em, :fn, 'active', true)"
                    ),
                    {"uid": uid, "em": email, "fn": name},
                )

            now = datetime.now(UTC)

            year_a = uuid.uuid4()
            term_a = uuid.uuid4()
            prog_cs = uuid.uuid4()
            course_cs = uuid.uuid4()
            off_cs = uuid.uuid4()
            sec_cs_a = uuid.uuid4()
            sec_cs_b = uuid.uuid4()
            room_a = uuid.uuid4()
            tt_a = uuid.uuid4()
            tts_a = uuid.uuid4()
            adm_cycle_a = uuid.uuid4()
            app1_id = uuid.uuid4()
            app2_id = uuid.uuid4()
            appl1_id = uuid.uuid4()
            appl2_id = uuid.uuid4()
            stu1_id = uuid.uuid4()
            stu2_id = uuid.uuid4()
            reg1_id = uuid.uuid4()
            reg2_id = uuid.uuid4()
            reg_sec_b_id = uuid.uuid4()
            year_b = uuid.uuid4()
            term_b = uuid.uuid4()

        memberships: dict[str, UUID] = {}
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="exam-alpha", source="test")
        ) as sa:
            await sa.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:dcs, :ta, 'CS', 'Computer Science', 'active'), "
                    "(:dme, :ta, 'ME', 'Mechanical Engineering', 'active')"
                ),
                {"dcs": dept_cs, "dme": dept_me, "ta": tenant_a},
            )
            await sa.execute(
                text(
                    "INSERT INTO academic_years "
                    "(id, tenant_id, name, code, start_date, end_date, status) VALUES "
                    "(:yid, :ta, 'AY 2026-27', 'AY26', '2026-07-01', '2027-06-30', 'active')"
                ),
                {"yid": year_a, "ta": tenant_a},
            )
            await sa.execute(
                text(
                    "INSERT INTO academic_terms (id, tenant_id, academic_year_id, name, code, "
                    "start_date, end_date, status) VALUES "
                    "(:tid, :ta, :yid, 'Fall 2026', 'F26', '2026-08-01', '2026-12-31', 'active')"
                ),
                {"tid": term_a, "ta": tenant_a, "yid": year_a},
            )
            await sa.execute(
                text(
                    "INSERT INTO programs (id, tenant_id, department_id, name, code, degree_type, "
                    "duration_semesters, status) VALUES "
                    "(:pid, :ta, :dcs, 'BTech CS', 'BTCS', 'undergraduate', 8, 'active')"
                ),
                {"pid": prog_cs, "ta": tenant_a, "dcs": dept_cs},
            )
            await sa.execute(
                text(
                    "INSERT INTO courses (id, tenant_id, department_id, code, title, credits, "
                    "course_type, status) VALUES "
                    "(:cid, :ta, :dcs, 'CS101', 'Algorithms', 4.0, 'core', 'active')"
                ),
                {"cid": course_cs, "ta": tenant_a, "dcs": dept_cs},
            )
            await sa.execute(
                text(
                    "INSERT INTO course_offerings (id, tenant_id, course_id, department_id, "
                    "academic_year_id, academic_term_id, program_id, status) VALUES "
                    "(:oid, :ta, :cid, :dcs, :yid, :tid, :pid, 'open')"
                ),
                {
                    "oid": off_cs,
                    "ta": tenant_a,
                    "cid": course_cs,
                    "dcs": dept_cs,
                    "yid": year_a,
                    "tid": term_a,
                    "pid": prog_cs,
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO course_sections (id, tenant_id, offering_id, section_code, "
                    "section_name, max_capacity, current_enrollment, status, faculty_user_id) "
                    "VALUES "
                    "(:sa, :ta, :oid, 'SEC-A', 'Section A', 30, 2, 'open', :fa), "
                    "(:sb, :ta, :oid, 'SEC-B', 'Section B', 30, 0, 'open', :fb)"
                ),
                {
                    "sa": sec_cs_a,
                    "sb": sec_cs_b,
                    "ta": tenant_a,
                    "oid": off_cs,
                    "fa": faculty_assigned_id,
                    "fb": faculty_other_id,
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO academic_rooms (id, tenant_id, department_id, room_code, "
                    "room_name, capacity, room_type, status) VALUES "
                    "(:rid, :ta, :dcs, 'EX-HALL-1', 'Exam Hall 1', 2, 'lecture_hall', 'active')"
                ),
                {"rid": room_a, "ta": tenant_a, "dcs": dept_cs},
            )
            await sa.execute(
                text(
                    "INSERT INTO timetables (id, tenant_id, academic_year_id, academic_term_id, "
                    "department_id, name, version_number, status, timezone, "
                    "effective_start_date, effective_end_date) VALUES "
                    "(:ttid, :ta, :yid, :tid, :dcs, 'CS TT v1', 1, 'draft', 'Asia/Kolkata', "
                    "'2026-12-01', '2026-12-20')"
                ),
                {"ttid": tt_a, "ta": tenant_a, "yid": year_a, "tid": term_a, "dcs": dept_cs},
            )
            await sa.execute(
                text(
                    "INSERT INTO timetable_sessions "
                    "(id, tenant_id, timetable_id, course_offering_id, "
                    "course_section_id, faculty_user_id, room_id, day_of_week, start_time, "
                    "end_time, effective_start_date, effective_end_date, session_type) VALUES "
                    "(:ttsid, :ta, :ttid, :oid, :sa, :fa, :rid, 'wednesday', '14:00', '15:00', "
                    "'2026-12-01', '2026-12-20', 'lecture')"
                ),
                {
                    "ttsid": tts_a,
                    "ta": tenant_a,
                    "ttid": tt_a,
                    "oid": off_cs,
                    "sa": sec_cs_a,
                    "fa": faculty_assigned_id,
                    "rid": room_a,
                },
            )
            await sa.execute(
                text("UPDATE timetables SET status = 'published' WHERE id = :ttid"),
                {"ttid": tt_a},
            )
            await sa.execute(
                text(
                    "INSERT INTO admission_cycles "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                    "application_open_date, application_close_date, status, form_schema, "
                    "application_seq) VALUES "
                    "(:ac, :ta, :yid, 'Adm 2026', 'ADM26', '2026-01-01', '2026-07-01', "
                    "'2026-01-01', '2026-07-01', 'closed', '{\"fields\": []}'::jsonb, 2)"
                ),
                {"ac": adm_cycle_a, "ta": tenant_a, "yid": year_a},
            )
            await sa.execute(
                text(
                    "INSERT INTO admission_cycle_programs "
                    "(id, tenant_id, cycle_id, program_id, intake_capacity) "
                    "VALUES (:id, :ta, :ac, :pid, 100)"
                ),
                {"id": uuid.uuid4(), "ta": tenant_a, "ac": adm_cycle_a, "pid": prog_cs},
            )
            await sa.execute(
                text(
                    "INSERT INTO applicants "
                    "(id, tenant_id, full_name, normalized_email, status) VALUES "
                    "(:ap1, :ta, 'Aarav Sharma', 'stu1@alpha.edu', 'active'), "
                    "(:ap2, :ta, 'Diya Patel', 'stu2@alpha.edu', 'active')"
                ),
                {"ap1": app1_id, "ap2": app2_id, "ta": tenant_a},
            )
            await sa.execute(
                text(
                    "INSERT INTO applications "
                    "(id, tenant_id, cycle_id, applicant_id, program_id, application_number, "
                    "status, submitted_data) VALUES "
                    "(:al1, :ta, :ac, :ap1, :pid, 'APP-1', 'approved', '{}'::jsonb), "
                    "(:al2, :ta, :ac, :ap2, :pid, 'APP-2', 'approved', '{}'::jsonb)"
                ),
                {
                    "al1": appl1_id,
                    "al2": appl2_id,
                    "ta": tenant_a,
                    "ac": adm_cycle_a,
                    "ap1": app1_id,
                    "ap2": app2_id,
                    "pid": prog_cs,
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO students "
                    "(id, tenant_id, student_number, admission_application_id, "
                    "applicant_id, user_id, status, enrolled_at) VALUES "
                    "(:s1, :ta, '2026-CS-001', :al1, :ap1, :u1, 'enrolled', :now), "
                    "(:s2, :ta, '2026-CS-002', :al2, :ap2, :u2, 'enrolled', :now)"
                ),
                {
                    "s1": stu1_id,
                    "s2": stu2_id,
                    "ta": tenant_a,
                    "al1": appl1_id,
                    "ap1": app1_id,
                    "u1": stu1_user_id,
                    "al2": appl2_id,
                    "ap2": app2_id,
                    "u2": stu2_user_id,
                    "now": now,
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO course_registrations (id, tenant_id, student_id, offering_id, "
                    "section_id, status, registered_at) VALUES "
                    "(:r1, :ta, :s1, :oid, :sa, 'registered', :now), "
                    "(:r2, :ta, :s2, :oid, :sa, 'registered', :now)"
                ),
                {
                    "r1": reg1_id,
                    "r2": reg2_id,
                    "ta": tenant_a,
                    "s1": stu1_id,
                    "s2": stu2_id,
                    "oid": off_cs,
                    "sa": sec_cs_a,
                    "now": now,
                },
            )
            for key, tid, uid, rk, stype, scid in (
                ("ctrl", tenant_a, exam_ctrl_id, "exam_controller", "INSTITUTION", None),
                ("hod", tenant_a, hod_cs_id, "department_head", "DEPARTMENT", dept_cs),
                ("fac_a", tenant_a, faculty_assigned_id, "faculty", "DEPARTMENT", dept_cs),
                ("fac_b", tenant_a, faculty_other_id, "faculty", "DEPARTMENT", dept_cs),
                ("stu1", tenant_a, stu1_user_id, "student", "SELF", stu1_user_id),
            ):
                mid = uuid.uuid4()
                memberships[key] = mid
                await sa.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :tid, :uid, 'active', :now, :now)"
                    ),
                    {"mid": mid, "tid": tid, "uid": uid, "now": now},
                )
                await sa.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:aid, :tid, :mid, :rid, :st, :sid)"
                    ),
                    {
                        "aid": uuid.uuid4(),
                        "tid": tid,
                        "mid": mid,
                        "rid": roles[rk],
                        "st": stype,
                        "sid": scid,
                    },
                )

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_b, tenant_slug="exam-beta", source="test")
        ) as sb:
            await sb.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:db, :tb, 'GEN', 'Beta Dept', 'active')"
                ),
                {"db": dept_b, "tb": tenant_b},
            )
            await sb.execute(
                text(
                    "INSERT INTO academic_years "
                    "(id, tenant_id, name, code, start_date, end_date, status) VALUES "
                    "(:yb, :tb, 'Beta AY26', 'BAY26', '2026-07-01', '2027-06-30', 'active')"
                ),
                {"yb": year_b, "tb": tenant_b},
            )
            await sb.execute(
                text(
                    "INSERT INTO academic_terms (id, tenant_id, academic_year_id, name, code, "
                    "start_date, end_date, status) VALUES "
                    "(:tbterm, :tb, :yb, 'Beta Fall', 'BF26', "
                    "'2026-08-01', '2026-12-31', 'active')"
                ),
                {"tbterm": term_b, "tb": tenant_b, "yb": year_b},
            )
            beta_mid = uuid.uuid4()
            memberships["beta_ctrl"] = beta_mid
            await sb.execute(
                text(
                    "INSERT INTO institutional_memberships "
                    "(id, tenant_id, user_id, status, starts_at, approved_at) "
                    "VALUES (:mid, :tid, :uid, 'active', :now, :now)"
                ),
                {"mid": beta_mid, "tid": tenant_b, "uid": beta_ctrl_id, "now": now},
            )
            await sb.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                    "VALUES (:aid, :tid, :mid, :rid, 'INSTITUTION', NULL)"
                ),
                {
                    "aid": uuid.uuid4(),
                    "tid": tenant_b,
                    "mid": beta_mid,
                    "rid": roles["exam_controller"],
                },
            )

        # Sessions
        tokens = {
            "ctrl": ("s-ctrl", "c-ctrl", exam_ctrl_id, tenant_a, memberships["ctrl"]),
            "hod": ("s-hod", "c-hod", hod_cs_id, tenant_a, memberships["hod"]),
            "fac_a": ("s-faca", "c-faca", faculty_assigned_id, tenant_a, memberships["fac_a"]),
            "fac_b": ("s-facb", "c-facb", faculty_other_id, tenant_a, memberships["fac_b"]),
            "stu1": ("s-stu1", "c-stu1", stu1_user_id, tenant_a, memberships["stu1"]),
            "beta_ctrl": ("s-beta", "c-beta", beta_ctrl_id, tenant_b, memberships["beta_ctrl"]),
        }
        for s_tok, c_tok, uid, tid, mid in tokens.values():
            await _bootstrap_session(
                mig_db,
                user_id=uid,
                tenant_id=tid,
                membership_id=mid,
                session_token=s_tok,
                csrf_token=c_tok,
            )

        async with (
            _auth_client(app, session_token="s-ctrl", csrf_token="c-ctrl") as ctrl_client,
            _auth_client(app, session_token="s-hod", csrf_token="c-hod") as hod_client,
            _auth_client(app, session_token="s-faca", csrf_token="c-faca") as fac_a_client,
            _auth_client(app, session_token="s-facb", csrf_token="c-facb") as fac_b_client,
            _auth_client(app, session_token="s-stu1", csrf_token="c-stu1") as stu1_client,
            _auth_client(app, session_token="s-beta", csrf_token="c-beta") as beta_client,
        ):
            # 2. Cycle creation + transition
            cyc_resp = await ctrl_client.post(
                "/api/v1/examinations/cycles",
                json={
                    "academic_year_id": str(year_a),
                    "academic_term_id": str(term_a),
                    "name": "Fall 2026 End Term",
                    "code": "END-26",
                    "exam_type": "end_term",
                    "start_date": "2026-12-01",
                    "end_date": "2026-12-20",
                    "allow_self_approval": False,
                    "grading_scale": {
                        "bands": [
                            {"grade": "A", "min_percentage": 80, "max_percentage": 100},
                            {"grade": "B", "min_percentage": 60, "max_percentage": 79.99},
                            {"grade": "P", "min_percentage": 40, "max_percentage": 59.99},
                            {"grade": "F", "min_percentage": 0, "max_percentage": 39.99},
                        ]
                    },
                },
            )
            assert cyc_resp.status_code == 201, cyc_resp.text
            cycle_id = cyc_resp.json()["id"]

            tr_resp = await ctrl_client.post(
                f"/api/v1/examinations/cycles/{cycle_id}/transition",
                json={"target_status": "open"},
            )
            assert tr_resp.status_code == 200

            # 3. Create multi-component examination
            ex_resp = await ctrl_client.post(
                "/api/v1/examinations",
                json={
                    "cycle_id": cycle_id,
                    "course_section_id": str(sec_cs_a),
                    "code": "CS101-END",
                    "title": "Algorithms Final",
                    "category": "combined",
                    "max_marks": 100,
                    "passing_marks": 40,
                    "duration_minutes": 180,
                    "primary_examiner_user_id": str(faculty_assigned_id),
                    "components": [
                        {
                            "code": "TH",
                            "name": "Written Theory",
                            "component_type": "theory",
                            "max_marks": 70,
                            "passing_marks": 28,
                            "display_order": 1,
                        },
                        {
                            "code": "PR",
                            "name": "Practical Lab",
                            "component_type": "practical",
                            "max_marks": 30,
                            "passing_marks": 12,
                            "display_order": 2,
                        },
                    ],
                },
            )
            assert ex_resp.status_code == 201, ex_resp.text
            exam_data = ex_resp.json()
            exam_id = exam_data["id"]
            comp_th_id = next(c["id"] for c in exam_data["components"] if c["code"] == "TH")
            comp_pr_id = next(c["id"] for c in exam_data["components"] if c["code"] == "PR")

            # 4. Scheduling conflict rejections:
            #    (a) Room capacity exceeded (room capacity = 2)
            over_cap = await ctrl_client.post(
                f"/api/v1/examinations/{exam_id}/sessions",
                json={
                    "room_id": str(room_a),
                    "session_date": "2026-12-09",
                    "start_time": "09:30",
                    "end_time": "12:30",
                    "timezone": "Asia/Kolkata",
                    "allocated_capacity": 5,
                },
            )
            assert over_cap.status_code == 409

            #    (b) Timetable room & invigilator conflict (Wednesday 2026-12-09 14:00-15:00)
            tt_conf = await ctrl_client.post(
                f"/api/v1/examinations/{exam_id}/sessions",
                json={
                    "room_id": str(room_a),
                    "invigilator_user_id": str(faculty_assigned_id),
                    "session_date": "2026-12-09",
                    "start_time": "13:30",
                    "end_time": "15:30",
                    "timezone": "Asia/Kolkata",
                    "allocated_capacity": 2,
                },
            )
            assert tt_conf.status_code == 409

            #    (c) Valid non-conflicting session on 2026-12-10
            sess_ok = await ctrl_client.post(
                f"/api/v1/examinations/{exam_id}/sessions",
                json={
                    "room_id": str(room_a),
                    "invigilator_user_id": str(faculty_assigned_id),
                    "session_date": "2026-12-10",
                    "start_time": "09:30",
                    "end_time": "12:30",
                    "timezone": "Asia/Kolkata",
                    "allocated_capacity": 2,
                },
            )
            assert sess_ok.status_code == 201, sess_ok.text
            sess_id = sess_ok.json()["id"]

            #    Activate exam for marks entry later
            act_resp = await ctrl_client.post(
                f"/api/v1/examinations/{exam_id}/transition",
                json={"target_status": "active"},
            )
            assert act_resp.status_code == 200

            # 5. Evaluate candidates & attendance privacy boundary
            eval_resp = await ctrl_client.post(
                f"/api/v1/examinations/{exam_id}/candidates/evaluate",
                json={"default_eligible_if_registered": True, "assign_hall_tickets": True},
            )
            assert eval_resp.status_code == 200
            cands_ctrl = eval_resp.json()["items"]
            assert len(cands_ctrl) == 2
            # Exam controller lacks attendance.report.view -> attendance_visible MUST be False!
            assert all(
                c["attendance_visible"] is False and c["attendance_info"] is None
                for c in cands_ctrl
            )
            cand1 = next(c for c in cands_ctrl if c["student_id"] == str(stu1_id))
            cand2 = next(c for c in cands_ctrl if c["student_id"] == str(stu2_id))
            assert cand1["hall_ticket_number"] == "CS101-END-2026-CS-001"

            # HOD holds attendance.report.view -> attendance_visible MUST be True (info only)
            hod_cands = await hod_client.get(f"/api/v1/examinations/{exam_id}/candidates")
            assert hod_cands.status_code == 200
            assert all(c["attendance_visible"] is True for c in hod_cands.json()["items"])

            # 6. Faculty assignment enforcement
            assert (await fac_a_client.get(f"/api/v1/examinations/{exam_id}")).status_code == 200
            fac_a_sess = await fac_a_client.get(
                f"/api/v1/examinations/sessions?examination_id={exam_id}"
            )
            assert fac_a_sess.status_code == 200, fac_a_sess.text
            assert fac_a_sess.json()["total"] == 1
            assert (await fac_b_client.get(f"/api/v1/examinations/{exam_id}")).status_code == 403
            assert (
                await fac_b_client.get(f"/api/v1/examinations/sessions?examination_id={exam_id}")
            ).status_code == 403

            # 7. Cross-tenant RLS isolation (Beta Controller must see 404/empty)
            assert (await beta_client.get(f"/api/v1/examinations/{exam_id}")).status_code == 404
            beta_cycles = await beta_client.get("/api/v1/examinations/cycles")
            assert beta_cycles.status_code == 200 and beta_cycles.json()["total"] == 0

            # Direct missing/invalid tenant context fails closed on examination_cycles
            async with app_db.unscoped_session() as s_unscoped:
                unscoped_cnt = (
                    await s_unscoped.execute(text("SELECT COUNT(*) FROM examination_cycles"))
                ).scalar_one()
                assert unscoped_cnt == 0
                with pytest.raises(DBAPIError):
                    await s_unscoped.execute(
                        text("SELECT set_config('app.current_tenant_id', 'not-a-uuid', true)")
                    )
                    await s_unscoped.execute(text("SELECT COUNT(*) FROM examination_cycles"))
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_b, tenant_slug="exam-beta", source="test")
            ) as s_b:
                count_b = (
                    await s_b.execute(
                        text("SELECT COUNT(*) FROM examination_cycles WHERE id = :cid"),
                        {"cid": cycle_id},
                    )
                ).scalar_one()
                assert count_b == 0

            # 8. Composite FK SQL check via campusos_app: forged candidate referencing student 1
            #    with student 2's registration must fail fk_exam_cand_tenant_reg_sec_student!
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="exam-alpha", source="test")
            ) as s_a:
                with pytest.raises(DBAPIError):
                    await s_a.execute(
                        text(
                            "INSERT INTO examination_candidates "
                            "(id, tenant_id, examination_id, course_section_id, student_id, "
                            "course_registration_id, eligibility_status, enrollment_status) "
                            "VALUES (:id, :ta, :eid, :sec, :s1, :r2, 'eligible', 'enrolled')"
                        ),
                        {
                            "id": uuid.uuid4(),
                            "ta": tenant_a,
                            "eid": exam_id,
                            "sec": sec_cs_a,
                            "s1": stu1_id,
                            "r2": reg2_id,
                        },
                    )

            # 9. Concurrent seating race: 2 parallel requests for cand1 in capacity-2 session
            seat_race = await asyncio.gather(
                ctrl_client.post(
                    f"/api/v1/examinations/sessions/{sess_id}/seating",
                    json={"assignments": [{"candidate_id": cand1["id"], "seat_code": "H1-01"}]},
                ),
                ctrl_client.post(
                    f"/api/v1/examinations/sessions/{sess_id}/seating",
                    json={"assignments": [{"candidate_id": cand1["id"], "seat_code": "H1-02"}]},
                ),
            )
            statuses = sorted(r.status_code for r in seat_race)
            assert statuses == [200, 409], (
                f"Unexpected duplicate-candidate seat race statuses: {statuses}"
            )

            # Assign cand2 cleanly to remaining seat
            seat2_resp = await ctrl_client.post(
                f"/api/v1/examinations/sessions/{sess_id}/seating",
                json={"assignments": [{"candidate_id": cand2["id"], "seat_code": "H1-02"}]},
            )
            assert seat2_resp.status_code == 200

            # 10. Marks entry by Faculty A (bounds check + submit)
            bad_marks = await fac_a_client.put(
                f"/api/v1/examinations/{exam_id}/marks",
                json={
                    "entries": [
                        {
                            "candidate_id": cand1["id"],
                            "component_id": comp_th_id,
                            "attendance_status": "present",
                            "marks_obtained": 85,  # > TH max 70!
                        }
                    ]
                },
            )
            assert bad_marks.status_code == 422

            ok_marks = await fac_a_client.put(
                f"/api/v1/examinations/{exam_id}/marks",
                json={
                    "submit_for_verification": True,
                    "entries": [
                        {
                            "candidate_id": cand1["id"],
                            "component_id": comp_th_id,
                            "attendance_status": "present",
                            "marks_obtained": 62,
                        },
                        {
                            "candidate_id": cand1["id"],
                            "component_id": comp_pr_id,
                            "attendance_status": "present",
                            "marks_obtained": 26,
                        },
                        {
                            "candidate_id": cand2["id"],
                            "component_id": comp_th_id,
                            "attendance_status": "present",
                            "marks_obtained": 20,
                        },
                        {
                            "candidate_id": cand2["id"],
                            "component_id": comp_pr_id,
                            "attendance_status": "present",
                            "marks_obtained": 15,
                        },
                    ],
                },
            )
            assert ok_marks.status_code == 200, ok_marks.text

            # Faculty A cannot verify marks
            assert (
                await fac_a_client.post(f"/api/v1/examinations/{exam_id}/marks/verify", json={})
            ).status_code == 403

            # Exam Controller verifies & calculates
            ver_resp = await ctrl_client.post(
                f"/api/v1/examinations/{exam_id}/marks/verify", json={}
            )
            assert ver_resp.status_code == 200
            calc_resp = await ctrl_client.post(
                f"/api/v1/examinations/{exam_id}/results/calculate", json={}
            )
            assert calc_resp.status_code == 200
            res_items = calc_resp.json()["items"]
            res1 = next(r for r in res_items if r["candidate_id"] == cand1["id"])
            res2 = next(r for r in res_items if r["candidate_id"] == cand2["id"])
            assert Decimal(res1["total_marks_obtained"]) == Decimal("88.00")
            assert res1["grade"] == "A"
            assert res1["result_status"] == "pass"
            assert res2["result_status"] == "fail"

            # Student self-view MUST NOT expose un-published results
            stu_before = await stu1_client.get("/api/v1/examinations/my/results")
            assert stu_before.status_code == 200
            assert stu_before.json()["total"] == 0

            # Maker-checker enforcement: grant HOD temporary marks enter check vs Faculty A, or test
            # Exam Controller approving marks entered by Faculty A (distinct users -> succeeds!)
            app_resp = await ctrl_client.post(
                f"/api/v1/examinations/{exam_id}/results/approve", json={}
            )
            assert app_resp.status_code == 200

            # Still NOT published -> student self-view remains 0
            assert (await stu1_client.get("/api/v1/examinations/my/results")).json()["total"] == 0

            # HOD cannot publish results
            assert (
                await hod_client.post(f"/api/v1/examinations/{exam_id}/results/publish", json={})
            ).status_code == 403

            # Concurrent publish race by Exam Controller -> only 1 succeeds, 1 returns 409
            pub_race = await asyncio.gather(
                ctrl_client.post(f"/api/v1/examinations/{exam_id}/results/publish", json={}),
                ctrl_client.post(f"/api/v1/examinations/{exam_id}/results/publish", json={}),
            )
            assert sorted(r.status_code for r in pub_race) == [200, 409]

            # Student 1 now sees ONLY their own published result
            stu_after = await stu1_client.get("/api/v1/examinations/my/results")
            assert stu_after.status_code == 200
            stu_data = stu_after.json()
            assert stu_data["total"] == 1
            assert stu_data["items"][0]["grade"] == "A"
            assert Decimal(stu_data["items"][0]["total_marks_obtained"]) == Decimal("88.00")

            # 11. Immutability DB triggers via direct SQL as campusos_app
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="exam-alpha", source="test")
            ) as s_imm:
                with pytest.raises(DBAPIError, match="EXAM_RESULT_PUBLISHED_IMMUTABLE"):
                    await s_imm.execute(
                        text(
                            "UPDATE examination_results SET total_marks_obtained = 99 "
                            "WHERE id = :rid"
                        ),
                        {"rid": res1["id"]},
                    )
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="exam-alpha", source="test")
            ) as s_imm2:
                with pytest.raises(DBAPIError, match="EXAM_MARK_PUBLISHED_LOCKED"):
                    await s_imm2.execute(
                        text(
                            "UPDATE examination_marks SET marks_obtained = 69 "
                            "WHERE examination_id = :eid AND candidate_id = :cid "
                            "AND component_id = :comp"
                        ),
                        {"eid": exam_id, "cid": cand1["id"], "comp": comp_th_id},
                    )
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="exam-alpha", source="test")
            ) as s_aud:
                with pytest.raises(DBAPIError):
                    await s_aud.execute(
                        text("DELETE FROM examination_audit_events WHERE examination_id = :eid"),
                        {"eid": exam_id},
                    )

            # 12. Post-publication audited correction succeeds with reason & logs audit event
            corr_resp = await ctrl_client.post(
                f"/api/v1/examinations/results/{res2['id']}/correct",
                json={
                    "total_marks_obtained": 42,
                    "reason": "Re-evaluation committee awarded 7 grace/recheck marks.",
                },
            )
            assert corr_resp.status_code == 200, corr_resp.text
            assert corr_resp.json()["result_status"] == "pass"

            aud_resp = await ctrl_client.get(
                "/api/v1/examinations/audit-events", params={"examination_id": exam_id}
            )
            assert aud_resp.status_code == 200
            actions = {ev["action"] for ev in aud_resp.json()["items"]}
            assert {
                "exam_created",
                "marks_entered",
                "marks_verified",
                "results_approved",
                "results_published",
                "result_corrected_post_publication",
            } <= actions

            # 12b. Fix D: DB-enforced audit pairing for published-result corrections (campusos_app)
            # (i) Metadata-only SQL update WITHOUT audit event -> rejected on commit
            with pytest.raises(DBAPIError, match="EXAM_RESULT_AUDIT_REQUIRED"):
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="exam-alpha", source="test")
                ) as s_no_aud:
                    await s_no_aud.execute(
                        text(
                            "UPDATE examination_results SET "
                            "total_marks_obtained = 55, "
                            "last_corrected_at = now(), "
                            "last_corrected_by_user_id = :actor, "
                            "last_correction_reason = 'Silent metadata spoof attempt' "
                            "WHERE id = :rid"
                        ),
                        {"actor": exam_ctrl_id, "rid": res2["id"]},
                    )

            # (ii) Audit event pointing to a DIFFERENT result_id -> rejected
            with pytest.raises(DBAPIError, match="EXAM_RESULT_AUDIT_REQUIRED"):
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="exam-alpha", source="test")
                ) as s_wrong_res:
                    await s_wrong_res.execute(
                        text(
                            "UPDATE examination_results SET "
                            "total_marks_obtained = 55, "
                            "last_corrected_at = now(), "
                            "last_corrected_by_user_id = :actor, "
                            "last_correction_reason = 'Mismatched result audit test' "
                            "WHERE id = :rid"
                        ),
                        {"actor": exam_ctrl_id, "rid": res2["id"]},
                    )
                    await s_wrong_res.execute(
                        text(
                            "INSERT INTO examination_audit_events "
                            "(id, tenant_id, examination_id, result_id, actor_user_id, action, "
                            "previous_value_json, new_value_json, reason) VALUES "
                            "(:evid, :ta, :eid, :other_rid, :actor, "
                            "'result_corrected_post_publication', "
                            '\'{"total_marks_obtained": "42.00"}\'::jsonb, '
                            '\'{"total_marks_obtained": "55.00"}\'::jsonb, '
                            "'Mismatched result audit test')"
                        ),
                        {
                            "evid": uuid.uuid4(),
                            "ta": tenant_a,
                            "eid": exam_id,
                            "other_rid": res1["id"],
                            "actor": exam_ctrl_id,
                        },
                    )

            # (iii) Audit event with mismatched actor or reason -> rejected
            with pytest.raises(DBAPIError, match="EXAM_RESULT_AUDIT_REQUIRED"):
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="exam-alpha", source="test")
                ) as s_wrong_actor:
                    await s_wrong_actor.execute(
                        text(
                            "UPDATE examination_results SET "
                            "total_marks_obtained = 55, "
                            "last_corrected_at = now(), "
                            "last_corrected_by_user_id = :actor, "
                            "last_correction_reason = 'Mismatched actor audit test' "
                            "WHERE id = :rid"
                        ),
                        {"actor": exam_ctrl_id, "rid": res2["id"]},
                    )
                    await s_wrong_actor.execute(
                        text(
                            "INSERT INTO examination_audit_events "
                            "(id, tenant_id, examination_id, result_id, actor_user_id, action, "
                            "previous_value_json, new_value_json, reason) VALUES "
                            "(:evid, :ta, :eid, :rid, :other_actor, "
                            "'result_corrected_post_publication', "
                            '\'{"total_marks_obtained": "42.00"}\'::jsonb, '
                            '\'{"total_marks_obtained": "55.00"}\'::jsonb, '
                            "'Different reason string')"
                        ),
                        {
                            "evid": uuid.uuid4(),
                            "ta": tenant_a,
                            "eid": exam_id,
                            "rid": res2["id"],
                            "other_actor": hod_cs_id,
                        },
                    )

            # (iv) Verify audit events remain immutable (UPDATE rejected) & res2 unchanged at 42.00
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="exam-alpha", source="test")
            ) as s_chk:
                res2_tot = (
                    await s_chk.execute(
                        text(
                            "SELECT total_marks_obtained FROM examination_results WHERE id = :rid"
                        ),
                        {"rid": res2["id"]},
                    )
                ).scalar_one()
                assert Decimal(str(res2_tot)) == Decimal("42.00")
                with pytest.raises(DBAPIError):
                    await s_chk.execute(
                        text(
                            "UPDATE examination_audit_events SET reason = 'tampered' "
                            "WHERE examination_id = :eid"
                        ),
                        {"eid": exam_id},
                    )

            # 13. Maker-checker violation & DST boundary conflict in a supplementary cycle
            sup_course_id = uuid.uuid4()
            sup_off_id = uuid.uuid4()
            sup_sec_id = uuid.uuid4()
            sup_reg_id = uuid.uuid4()
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="exam-alpha", source="test")
            ) as s_sup:
                await s_sup.execute(
                    text(
                        "INSERT INTO courses (id, tenant_id, department_id, code, title, credits, "
                        "course_type, status) VALUES "
                        "(:cid, :ta, :dcs, 'CS201', 'Systems Programming', 4.0, 'core', 'active')"
                    ),
                    {"cid": sup_course_id, "ta": tenant_a, "dcs": dept_cs},
                )
                await s_sup.execute(
                    text(
                        "INSERT INTO course_offerings (id, tenant_id, course_id, department_id, "
                        "academic_year_id, academic_term_id, program_id, status) VALUES "
                        "(:oid, :ta, :cid, :dcs, :yid, :tid, :pid, 'open')"
                    ),
                    {
                        "oid": sup_off_id,
                        "ta": tenant_a,
                        "cid": sup_course_id,
                        "dcs": dept_cs,
                        "yid": year_a,
                        "tid": term_a,
                        "pid": prog_cs,
                    },
                )
                await s_sup.execute(
                    text(
                        "INSERT INTO course_sections (id, tenant_id, offering_id, section_code, "
                        "section_name, max_capacity, current_enrollment, status) VALUES "
                        "(:sid, :ta, :oid, 'SUP-A', 'Systems Section A', 30, 1, 'open')"
                    ),
                    {"sid": sup_sec_id, "ta": tenant_a, "oid": sup_off_id},
                )
                await s_sup.execute(
                    text(
                        "INSERT INTO course_registrations (id, tenant_id, student_id, offering_id, "
                        "section_id, status, registered_at) VALUES "
                        "(:rid, :ta, :s1, :oid, :sid, 'registered', :now)"
                    ),
                    {
                        "rid": sup_reg_id,
                        "ta": tenant_a,
                        "s1": stu1_id,
                        "oid": sup_off_id,
                        "sid": sup_sec_id,
                        "now": now,
                    },
                )

            sup_cyc = (
                await ctrl_client.post(
                    "/api/v1/examinations/cycles",
                    json={
                        "academic_year_id": str(year_a),
                        "academic_term_id": str(term_a),
                        "name": "Spring DST & Maker-Checker Cycle",
                        "code": "SUP-26",
                        "exam_type": "supplementary",
                        "start_date": "2026-03-01",
                        "end_date": "2026-04-15",
                        "allow_self_approval": False,
                    },
                )
            ).json()
            sup_ex = (
                await ctrl_client.post(
                    "/api/v1/examinations",
                    json={
                        "cycle_id": sup_cyc["id"],
                        "course_section_id": str(sup_sec_id),
                        "code": "CS201-SUP",
                        "title": "Systems Supplementary",
                        "max_marks": 100,
                        "passing_marks": 40,
                    },
                )
            ).json()
            sup_ex_id = sup_ex["id"]
            sup_comp_id = sup_ex["components"][0]["id"]

            # DST spring-forward interval hazard in Europe/London on 2026-03-29
            dst_bad = await ctrl_client.post(
                f"/api/v1/examinations/{sup_ex_id}/sessions",
                json={
                    "room_id": str(room_a),
                    "session_date": "2026-03-29",
                    "start_time": "00:30",
                    "end_time": "02:30",
                    "timezone": "Europe/London",
                    "allocated_capacity": 2,
                },
            )
            assert dst_bad.status_code == 409
            assert "DST" in dst_bad.text or "spring-forward" in dst_bad.text

            await ctrl_client.post(
                f"/api/v1/examinations/{sup_ex_id}/transition",
                json={"target_status": "active"},
            )
            sup_cands = (
                await ctrl_client.post(
                    f"/api/v1/examinations/{sup_ex_id}/candidates/evaluate",
                    json={"default_eligible_if_registered": True},
                )
            ).json()["items"]
            # Exam Controller enters marks -> verifies -> calculates -> self-approval -> 409!
            await ctrl_client.put(
                f"/api/v1/examinations/{sup_ex_id}/marks",
                json={
                    "submit_for_verification": True,
                    "entries": [
                        {
                            "candidate_id": sup_cands[0]["id"],
                            "component_id": sup_comp_id,
                            "attendance_status": "present",
                            "marks_obtained": 75,
                        }
                    ],
                },
            )
            await ctrl_client.post(f"/api/v1/examinations/{sup_ex_id}/marks/verify", json={})
            await ctrl_client.post(f"/api/v1/examinations/{sup_ex_id}/results/calculate", json={})
            self_app_fail = await ctrl_client.post(
                f"/api/v1/examinations/{sup_ex_id}/results/approve", json={}
            )
            assert self_app_fail.status_code == 409
            assert self_app_fail.json()["code"] == "MAKER_CHECKER_VIOLATION"
            _ = reg_sec_b_id

        # 14. Verify Alembic downgrade 20261226_0016 -> 20261226_0015 -> 20261226_0014 -> head
        _run_alembic(migration_url, "downgrade", "20261226_0015")
        _run_alembic(migration_url, "downgrade", "20261226_0014")
        _run_alembic(migration_url, "upgrade", "head")
    finally:
        await app_db.dispose()
        await mig_db.dispose()


async def test_examinations_seating_timezone_and_scheduling_concurrency() -> None:
    """
    CAMPUSOS-015R live PostgreSQL hardening regression tests:
    - Fix A1/A2/A3: Seating cancellation (3 seats, cancel middle), cross-session reassignment,
      preserved cancellation history, exam-scoped active seat uniqueness (direct SQL & race).
    - Fix B1/B2/B3: UTC timezone interval comparisons across date rollovers, rooms,
      invigilators, students, published timetables, half-open boundaries, and DST hazards.
    - Fix C: Multi-connection shared-resource advisory lock serialization across exams sharing
      rooms, invigilators, or students, plus non-overlapping concurrency and migration guard.
    """
    runtime_url, migration_url = _require_live_postgres_settings()

    mig_db = DatabaseManager(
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
            DB_POOL_SIZE=12,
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
            DB_POOL_SIZE=12,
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
                    "TRUNCATE TABLE examination_audit_events, examination_results, "
                    "examination_marks, examination_seating, examination_candidates, "
                    "examination_sessions, examination_assessment_components, examinations, "
                    "examination_cycles, attendance_audit_events, attendance_records, "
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
            role_rows = (await s.execute(text("SELECT key, id FROM roles"))).all()
            roles = {str(k): v for k, v in role_rows}

            tenant_a = uuid.uuid4()
            dept_cs = uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'Exam Harden Univ', 'exam-harden', 'IN', 'active')"
                ),
                {"ta": tenant_a},
            )
            ctrl_id = uuid.uuid4()
            invig1_id = uuid.uuid4()
            invig2_id = uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO users (id, email, full_name, status, email_verified) VALUES "
                    "(:ctrl, 'ctrl@harden.edu', 'Controller', 'active', true), "
                    "(:i1, 'invig1@harden.edu', 'Invigilator 1', 'active', true), "
                    "(:i2, 'invig2@harden.edu', 'Invigilator 2', 'active', true)"
                ),
                {"ctrl": ctrl_id, "i1": invig1_id, "i2": invig2_id},
            )

        now = datetime.now(UTC)
        ctrl_mem = uuid.uuid4()
        year_a = uuid.uuid4()
        term_a = uuid.uuid4()
        prog_cs = uuid.uuid4()
        c1_id = uuid.uuid4()
        c2_id = uuid.uuid4()
        off1_id = uuid.uuid4()
        off2_id = uuid.uuid4()
        sec1_id = uuid.uuid4()
        sec2_id = uuid.uuid4()
        room1_id = uuid.uuid4()
        room2_id = uuid.uuid4()
        room3_id = uuid.uuid4()

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="exam-harden", source="test")
        ) as s:
            await s.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:dcs, :ta, 'CS', 'Computer Science', 'active')"
                ),
                {"dcs": dept_cs, "ta": tenant_a},
            )
            for mid, uid, rk, stype, scid in (
                (ctrl_mem, ctrl_id, "exam_controller", "INSTITUTION", None),
                (uuid.uuid4(), invig1_id, "faculty", "DEPARTMENT", dept_cs),
                (uuid.uuid4(), invig2_id, "faculty", "DEPARTMENT", dept_cs),
            ):
                await s.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :ta, :uid, 'active', :now, :now)"
                    ),
                    {"mid": mid, "ta": tenant_a, "uid": uid, "now": now},
                )
                await s.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:rid, :ta, :mid, :role_id, :stype, :scid)"
                    ),
                    {
                        "rid": uuid.uuid4(),
                        "ta": tenant_a,
                        "mid": mid,
                        "role_id": roles[rk],
                        "stype": stype,
                        "scid": scid,
                    },
                )

            await s.execute(
                text(
                    "INSERT INTO academic_years "
                    "(id, tenant_id, name, code, start_date, end_date, status) VALUES "
                    "(:yid, :ta, 'AY 2026', 'AY26', '2026-01-01', '2026-12-31', 'active')"
                ),
                {"yid": year_a, "ta": tenant_a},
            )
            await s.execute(
                text(
                    "INSERT INTO academic_terms "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                    "status) VALUES "
                    "(:tid, :ta, :yid, 'Fall 2026', 'F26', '2026-08-01', '2026-12-31', 'active')"
                ),
                {"tid": term_a, "ta": tenant_a, "yid": year_a},
            )
            await s.execute(
                text(
                    "INSERT INTO programs "
                    "(id, tenant_id, department_id, name, code, degree_type, "
                    "duration_semesters, status) VALUES "
                    "(:pid, :ta, :dcs, 'B.Tech CS', 'BTCS', 'undergraduate', 8, 'active')"
                ),
                {"pid": prog_cs, "ta": tenant_a, "dcs": dept_cs},
            )
            await s.execute(
                text(
                    "INSERT INTO courses "
                    "(id, tenant_id, department_id, code, title, credits, course_type, status) "
                    "VALUES "
                    "(:c1, :ta, :dcs, 'CS301', 'Algorithms', 4.0, 'core', 'active'), "
                    "(:c2, :ta, :dcs, 'CS302', 'Compilers', 4.0, 'core', 'active')"
                ),
                {"c1": c1_id, "c2": c2_id, "ta": tenant_a, "dcs": dept_cs},
            )
            await s.execute(
                text(
                    "INSERT INTO course_offerings "
                    "(id, tenant_id, course_id, department_id, academic_year_id, academic_term_id, "
                    "program_id, status) VALUES "
                    "(:o1, :ta, :c1, :dcs, :yid, :tid, :pid, 'open'), "
                    "(:o2, :ta, :c2, :dcs, :yid, :tid, :pid, 'open')"
                ),
                {
                    "o1": off1_id,
                    "o2": off2_id,
                    "ta": tenant_a,
                    "c1": c1_id,
                    "c2": c2_id,
                    "dcs": dept_cs,
                    "yid": year_a,
                    "tid": term_a,
                    "pid": prog_cs,
                },
            )
            await s.execute(
                text(
                    "INSERT INTO course_sections "
                    "(id, tenant_id, offering_id, section_code, section_name, max_capacity, "
                    "current_enrollment, status) VALUES "
                    "(:s1, :ta, :o1, 'A', 'CS301-A', 30, 3, 'open'), "
                    "(:s2, :ta, :o2, 'A', 'CS302-A', 30, 1, 'open')"
                ),
                {"s1": sec1_id, "s2": sec2_id, "ta": tenant_a, "o1": off1_id, "o2": off2_id},
            )
            await s.execute(
                text(
                    "INSERT INTO academic_rooms "
                    "(id, tenant_id, department_id, room_code, room_name, capacity, "
                    "room_type, status) VALUES "
                    "(:r1, :ta, :dcs, 'H1', 'Hall 1', 10, 'lecture_hall', 'active'), "
                    "(:r2, :ta, :dcs, 'H2', 'Hall 2', 10, 'lecture_hall', 'active'), "
                    "(:r3, :ta, :dcs, 'H3', 'Hall 3', 10, 'lecture_hall', 'active')"
                ),
                {"r1": room1_id, "r2": room2_id, "r3": room3_id, "ta": tenant_a, "dcs": dept_cs},
            )

            # 3 students in sec1; Student 1 also in sec2 (shared-student exam clash test)
            adm_cyc_id = uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO admission_cycles "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                    "application_open_date, application_close_date, status, form_schema, "
                    "application_seq) "
                    "VALUES (:cy, :ta, :yid, 'Adm 26', 'ADM26', '2026-01-01', '2026-07-31', "
                    "'2026-01-01', '2026-07-31', 'closed', '{\"fields\": []}'::jsonb, 3)"
                ),
                {"cy": adm_cyc_id, "ta": tenant_a, "yid": year_a},
            )
            await s.execute(
                text(
                    "INSERT INTO admission_cycle_programs "
                    "(id, tenant_id, cycle_id, program_id, intake_capacity) "
                    "VALUES (:id, :ta, :cy, :pid, 100)"
                ),
                {"id": uuid.uuid4(), "ta": tenant_a, "cy": adm_cyc_id, "pid": prog_cs},
            )
            stu_ids = [uuid.uuid4(), uuid.uuid4(), uuid.uuid4()]
            for idx, st_id in enumerate(stu_ids, start=1):
                ap_id = uuid.uuid4()
                app_id = uuid.uuid4()
                await s.execute(
                    text(
                        "INSERT INTO applicants "
                        "(id, tenant_id, full_name, normalized_email, status) "
                        "VALUES (:ap, :ta, :nm, :em, 'active')"
                    ),
                    {
                        "ap": ap_id,
                        "ta": tenant_a,
                        "nm": f"Student {idx}",
                        "em": f"s{idx}@harden.edu",
                    },
                )
                await s.execute(
                    text(
                        "INSERT INTO applications "
                        "(id, tenant_id, cycle_id, applicant_id, program_id, application_number, "
                        "status, submitted_data) VALUES "
                        "(:aid, :ta, :cy, :ap, :pid, :num, 'approved', '{}'::jsonb)"
                    ),
                    {
                        "aid": app_id,
                        "ta": tenant_a,
                        "cy": adm_cyc_id,
                        "ap": ap_id,
                        "pid": prog_cs,
                        "num": f"ADM-{idx}",
                    },
                )
                await s.execute(
                    text(
                        "INSERT INTO students "
                        "(id, tenant_id, student_number, admission_application_id, applicant_id, "
                        "status, enrolled_at) VALUES "
                        "(:sid, :ta, :sno, :aid, :ap, 'enrolled', :now)"
                    ),
                    {
                        "sid": st_id,
                        "ta": tenant_a,
                        "sno": f"STU-2026-0000{idx}",
                        "aid": app_id,
                        "ap": ap_id,
                        "now": now,
                    },
                )
                await s.execute(
                    text(
                        "INSERT INTO course_registrations "
                        "(id, tenant_id, student_id, offering_id, section_id, "
                        "status, registered_at) "
                        "VALUES (:rid, :ta, :sid, :oid, :sec, 'registered', :now)"
                    ),
                    {
                        "rid": uuid.uuid4(),
                        "ta": tenant_a,
                        "sid": st_id,
                        "oid": off1_id,
                        "sec": sec1_id,
                        "now": now,
                    },
                )
            # Register Student 1 in sec2 as well
            await s.execute(
                text(
                    "INSERT INTO course_registrations "
                    "(id, tenant_id, student_id, offering_id, section_id, status, registered_at) "
                    "VALUES (:rid, :ta, :sid, :oid, :sec, 'registered', :now)"
                ),
                {
                    "rid": uuid.uuid4(),
                    "ta": tenant_a,
                    "sid": stu_ids[0],
                    "oid": off2_id,
                    "sec": sec2_id,
                    "now": now,
                },
            )

            # Published timetable in UTC on Thursday 2026-12-10 19:00-21:00 UTC
            # (= Friday 2026-12-11 00:30-02:30 Asia/Kolkata -> UTC date rollover check!)
            tt_id = uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO timetables "
                    "(id, tenant_id, academic_year_id, academic_term_id, department_id, name, "
                    "version_number, status, timezone, effective_start_date, effective_end_date) "
                    "VALUES (:tt, :ta, :yid, :tid, :dcs, 'UTC Timetable', 1, 'draft', 'UTC', "
                    "'2026-12-01', '2026-12-20')"
                ),
                {"tt": tt_id, "ta": tenant_a, "yid": year_a, "tid": term_a, "dcs": dept_cs},
            )
            await s.execute(
                text(
                    "INSERT INTO timetable_sessions "
                    "(id, tenant_id, timetable_id, course_offering_id, course_section_id, "
                    "room_id, faculty_user_id, day_of_week, start_time, end_time, session_type, "
                    "effective_start_date, effective_end_date) VALUES "
                    "(:ts, :ta, :tt, :off, :sec, :r3, :i2, 'thursday', '19:00', '21:00', "
                    "'lecture', '2026-12-01', '2026-12-20')"
                ),
                {
                    "ts": uuid.uuid4(),
                    "ta": tenant_a,
                    "tt": tt_id,
                    "off": off2_id,
                    "sec": sec2_id,
                    "r3": room3_id,
                    "i2": invig2_id,
                },
            )
            await s.execute(
                text("UPDATE timetables SET status = 'published' WHERE id = :tt"),
                {"tt": tt_id},
            )

        tok_ctrl, csrf_ctrl = "tok-harden-ctrl", "csrf-harden-ctrl"
        await _bootstrap_session(
            mig_db,
            user_id=ctrl_id,
            tenant_id=tenant_a,
            membership_id=ctrl_mem,
            session_token=tok_ctrl,
            csrf_token=csrf_ctrl,
        )

        async with (
            _auth_client(app, session_token=tok_ctrl, csrf_token=csrf_ctrl) as c1,
            _auth_client(app, session_token=tok_ctrl, csrf_token=csrf_ctrl) as c2,
        ):
            cyc = (
                await c1.post(
                    "/api/v1/examinations/cycles",
                    json={
                        "academic_year_id": str(year_a),
                        "academic_term_id": str(term_a),
                        "name": "Harden Cycle",
                        "code": "HRD-26",
                        "exam_type": "end_term",
                        "start_date": "2026-12-01",
                        "end_date": "2026-12-20",
                    },
                )
            ).json()
            await c1.post(
                f"/api/v1/examinations/cycles/{cyc['id']}/transition",
                json={"target_status": "open"},
            )

            ex1 = (
                await c1.post(
                    "/api/v1/examinations",
                    json={
                        "cycle_id": cyc["id"],
                        "course_section_id": str(sec1_id),
                        "code": "CS301-EX",
                        "title": "Algorithms Exam",
                        "max_marks": 100,
                        "passing_marks": 40,
                    },
                )
            ).json()
            ex2 = (
                await c1.post(
                    "/api/v1/examinations",
                    json={
                        "cycle_id": cyc["id"],
                        "course_section_id": str(sec2_id),
                        "code": "CS302-EX",
                        "title": "Compilers Exam",
                        "max_marks": 100,
                        "passing_marks": 40,
                    },
                )
            ).json()
            ex1_id, ex2_id = ex1["id"], ex2["id"]

            cands_ex1 = (
                await c1.post(
                    f"/api/v1/examinations/{ex1_id}/candidates/evaluate",
                    json={"default_eligible_if_registered": True},
                )
            ).json()["items"]
            assert len(cands_ex1) == 3

            # --- FIX A1/A2/A3: 3 seats, cancel middle, reassign to Session B ---
            sess_a = (
                await c1.post(
                    f"/api/v1/examinations/{ex1_id}/sessions",
                    json={
                        "room_id": str(room1_id),
                        "invigilator_user_id": str(invig1_id),
                        "session_date": "2026-12-10",
                        "start_time": "09:30",
                        "end_time": "11:30",
                        "timezone": "Asia/Kolkata",
                        "allocated_capacity": 3,
                    },
                )
            ).json()
            sess_b = (
                await c1.post(
                    f"/api/v1/examinations/{ex1_id}/sessions",
                    json={
                        "room_id": str(room2_id),
                        "invigilator_user_id": str(invig2_id),
                        "session_date": "2026-12-12",
                        "start_time": "09:30",
                        "end_time": "11:30",
                        "timezone": "Asia/Kolkata",
                        "allocated_capacity": 2,
                    },
                )
            ).json()
            sa_id, sb_id = sess_a["id"], sess_b["id"]

            seats_a = (
                await c1.post(
                    f"/api/v1/examinations/sessions/{sa_id}/seating",
                    json={
                        "assignments": [
                            {"candidate_id": cands_ex1[0]["id"], "seat_code": "A-01"},
                            {"candidate_id": cands_ex1[1]["id"], "seat_code": "A-02"},
                            {"candidate_id": cands_ex1[2]["id"], "seat_code": "A-03"},
                        ]
                    },
                )
            ).json()["items"]
            assert len(seats_a) == 3
            mid_seat = next(x for x in seats_a if x["seat_code"] == "A-02")
            first_seat = next(x for x in seats_a if x["seat_code"] == "A-01")

            # A1 regression: cancelling middle seat must return 200 (not SEAT_HYDRATION_FAILED)
            cancel_mid = await c1.post(
                f"/api/v1/examinations/seating/{mid_seat['id']}/cancel",
                json={"reason": "Moved to overflow room B"},
            )
            assert cancel_mid.status_code == 200, cancel_mid.text
            assert cancel_mid.json()["id"] == mid_seat["id"]
            assert cancel_mid.json()["status"] == "cancelled"

            # Reassign cancelled middle candidate to Session B -> succeeds & preserves Session A row
            reassign_b = await c1.post(
                f"/api/v1/examinations/sessions/{sb_id}/seating",
                json={
                    "assignments": [{"candidate_id": mid_seat["candidate_id"], "seat_code": "B-01"}]
                },
            )
            assert reassign_b.status_code == 200, reassign_b.text
            assert len(reassign_b.json()["items"]) == 1

            sess_a_after = (await c1.get(f"/api/v1/examinations/sessions/{sa_id}/seating")).json()[
                "items"
            ]
            assert any(
                x["id"] == mid_seat["id"] and x["status"] == "cancelled" for x in sess_a_after
            )
            cands_after = (await c1.get(f"/api/v1/examinations/{ex1_id}/candidates")).json()[
                "items"
            ]
            moved_cand = next(x for x in cands_after if x["id"] == mid_seat["candidate_id"])
            assert moved_cand["examination_session_id"] == sb_id
            assert moved_cand["seat_code"] == "B-01"

            # Candidate already seated in Session A cannot be seated in Session B (API + direct SQL)
            dup_cross = await c1.post(
                f"/api/v1/examinations/sessions/{sb_id}/seating",
                json={
                    "assignments": [
                        {"candidate_id": first_seat["candidate_id"], "seat_code": "B-02"}
                    ]
                },
            )
            assert dup_cross.status_code == 409
            assert dup_cross.json()["code"] == "EXAM_CANDIDATE_ALREADY_SEATED"

            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="exam-harden", source="test")
            ) as s_dup:
                with pytest.raises(DBAPIError):
                    await s_dup.execute(
                        text(
                            "INSERT INTO examination_seating "
                            "(id, tenant_id, examination_id, examination_session_id, candidate_id, "
                            "room_id, seat_code, status, assigned_at) VALUES "
                            "(:id, :ta, :eid, :sb, :cid, :r2, 'B-02', 'assigned', now())"
                        ),
                        {
                            "id": uuid.uuid4(),
                            "ta": tenant_a,
                            "eid": ex1_id,
                            "sb": sb_id,
                            "cid": first_seat["candidate_id"],
                            "r2": room2_id,
                        },
                    )

            # Concurrent attempt to seat 3rd candidate into Session A vs Session B simultaneously
            third_seat = next(x for x in seats_a if x["seat_code"] == "A-03")
            await c1.post(
                f"/api/v1/examinations/seating/{third_seat['id']}/cancel",
                json={"reason": "Reset for concurrent cross-session test"},
            )
            cross_race = await asyncio.gather(
                c1.post(
                    f"/api/v1/examinations/sessions/{sa_id}/seating",
                    json={
                        "assignments": [
                            {"candidate_id": third_seat["candidate_id"], "seat_code": "A-04"}
                        ]
                    },
                ),
                c2.post(
                    f"/api/v1/examinations/sessions/{sb_id}/seating",
                    json={
                        "assignments": [
                            {"candidate_id": third_seat["candidate_id"], "seat_code": "B-02"}
                        ]
                    },
                ),
            )
            assert sorted(r.status_code for r in cross_race) == [200, 409]

            # --- FIX B: Cross-timezone UTC instant comparisons (including UTC date rollover) ---
            # ex1 Session A is 2026-12-10 09:30-11:30 IST == 04:00-06:00 UTC (room1/invig1/stu1).
            # Same UTC instant in UTC timezone -> MUST conflict on room/invig/student!
            tz_room_conf = await c1.post(
                f"/api/v1/examinations/{ex2_id}/sessions",
                json={
                    "room_id": str(room1_id),
                    "invigilator_user_id": str(invig2_id),
                    "session_date": "2026-12-10",
                    "start_time": "04:30",
                    "end_time": "06:30",
                    "timezone": "UTC",
                    "allocated_capacity": 5,
                },
            )
            assert tz_room_conf.status_code == 409
            assert tz_room_conf.json()["code"] == "EXAM_SCHEDULING_CONFLICT"

            # Published UTC timetable on Thursday 2026-12-10 19:00-21:00 UTC (room3, invig2)
            # conflicts with Friday 2026-12-11 00:30-02:30 Asia/Kolkata across local date boundary!
            rollover_tt_conf = await c1.post(
                f"/api/v1/examinations/{ex2_id}/sessions",
                json={
                    "room_id": str(room3_id),
                    "invigilator_user_id": str(invig1_id),
                    "session_date": "2026-12-11",
                    "start_time": "00:30",
                    "end_time": "02:30",
                    "timezone": "Asia/Kolkata",
                    "allocated_capacity": 5,
                },
            )
            assert rollover_tt_conf.status_code == 409
            assert "UTC Timetable" in rollover_tt_conf.text

            # Half-open exact boundary: 2026-12-10 06:00-08:00 UTC starts when Session A ends
            boundary_ok = await c1.post(
                f"/api/v1/examinations/{ex2_id}/sessions",
                json={
                    "room_id": str(room1_id),
                    "invigilator_user_id": str(invig1_id),
                    "session_date": "2026-12-10",
                    "start_time": "06:00",
                    "end_time": "08:00",
                    "timezone": "UTC",
                    "allocated_capacity": 5,
                },
            )
            assert boundary_ok.status_code == 201, boundary_ok.text

            # --- FIX C: Real concurrent scheduling across two different exams ---
            # Create ex3 on a disjoint section/course for isolated room and invigilator races.
            c3_id = uuid.uuid4()
            off3_id = uuid.uuid4()
            sec3_id = uuid.uuid4()
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="exam-harden", source="test")
            ) as s3:
                await s3.execute(
                    text(
                        "INSERT INTO courses "
                        "(id, tenant_id, department_id, code, title, credits, course_type, status) "
                        "VALUES (:c3, :ta, :dcs, 'CS303', 'Networks', 4.0, 'core', 'active')"
                    ),
                    {"c3": c3_id, "ta": tenant_a, "dcs": dept_cs},
                )
                await s3.execute(
                    text(
                        "INSERT INTO course_offerings "
                        "(id, tenant_id, course_id, department_id, academic_year_id, "
                        "academic_term_id, program_id, status) "
                        "VALUES (:o3, :ta, :c3, :dcs, :yid, :tid, :pid, 'open')"
                    ),
                    {
                        "o3": off3_id,
                        "ta": tenant_a,
                        "c3": c3_id,
                        "dcs": dept_cs,
                        "yid": year_a,
                        "tid": term_a,
                        "pid": prog_cs,
                    },
                )
                await s3.execute(
                    text(
                        "INSERT INTO course_sections "
                        "(id, tenant_id, offering_id, section_code, section_name, max_capacity, "
                        "current_enrollment, status) "
                        "VALUES (:s3, :ta, :o3, 'A', 'CS303-A', 30, 0, 'open')"
                    ),
                    {"s3": sec3_id, "ta": tenant_a, "o3": off3_id},
                )
            ex3 = (
                await c1.post(
                    "/api/v1/examinations",
                    json={
                        "cycle_id": cyc["id"],
                        "course_section_id": str(sec3_id),
                        "code": "CS303-EX",
                        "title": "Networks Exam",
                        "max_marks": 100,
                        "passing_marks": 40,
                    },
                )
            ).json()
            ex3_id = ex3["id"]

            # Race 1: Concurrent SAME ROOM on two different exams (disjoint invigilators & students)
            room_race = await asyncio.gather(
                c1.post(
                    f"/api/v1/examinations/{ex2_id}/sessions",
                    json={
                        "room_id": str(room1_id),
                        "invigilator_user_id": str(invig1_id),
                        "session_date": "2026-12-15",
                        "start_time": "09:00",
                        "end_time": "11:00",
                        "timezone": "Asia/Kolkata",
                        "allocated_capacity": 5,
                    },
                ),
                c2.post(
                    f"/api/v1/examinations/{ex3_id}/sessions",
                    json={
                        "room_id": str(room1_id),
                        "invigilator_user_id": str(invig2_id),
                        "session_date": "2026-12-15",
                        "start_time": "04:00",
                        "end_time": "06:00",
                        "timezone": "UTC",
                        "allocated_capacity": 5,
                    },
                ),
            )
            assert sorted(r.status_code for r in room_race) == [201, 409]

            # Race 2: Concurrent SAME INVIGILATOR across DIFFERENT rooms & exams
            invig_race = await asyncio.gather(
                c1.post(
                    f"/api/v1/examinations/{ex2_id}/sessions",
                    json={
                        "room_id": str(room2_id),
                        "invigilator_user_id": str(invig1_id),
                        "session_date": "2026-12-16",
                        "start_time": "10:00",
                        "end_time": "12:00",
                        "timezone": "Asia/Kolkata",
                        "allocated_capacity": 5,
                    },
                ),
                c2.post(
                    f"/api/v1/examinations/{ex3_id}/sessions",
                    json={
                        "room_id": str(room3_id),
                        "invigilator_user_id": str(invig1_id),
                        "session_date": "2026-12-16",
                        "start_time": "05:00",
                        "end_time": "07:00",
                        "timezone": "UTC",
                        "allocated_capacity": 5,
                    },
                ),
            )
            assert sorted(r.status_code for r in invig_race) == [201, 409]

            # Race 3: Concurrent SAME STUDENT (Student 1 in ex1 & ex2), different rooms/invigilators
            # Ensure ex2 has candidates evaluated so ex1/ex2 student clash triggers symmetrically
            await c1.post(
                f"/api/v1/examinations/{ex2_id}/candidates/evaluate",
                json={"default_eligible_if_registered": True},
            )
            stu_race = await asyncio.gather(
                c1.post(
                    f"/api/v1/examinations/{ex1_id}/sessions",
                    json={
                        "room_id": str(room2_id),
                        "invigilator_user_id": str(invig1_id),
                        "session_date": "2026-12-17",
                        "start_time": "09:00",
                        "end_time": "11:00",
                        "timezone": "Asia/Kolkata",
                        "allocated_capacity": 5,
                    },
                ),
                c2.post(
                    f"/api/v1/examinations/{ex2_id}/sessions",
                    json={
                        "room_id": str(room3_id),
                        "invigilator_user_id": str(invig2_id),
                        "session_date": "2026-12-17",
                        "start_time": "04:00",
                        "end_time": "06:00",
                        "timezone": "UTC",
                        "allocated_capacity": 5,
                    },
                ),
            )
            assert sorted(r.status_code for r in stu_race) == [201, 409]

            # Race 4: Concurrent NON-OVERLAPPING sessions sharing room/invigilator -> both ok!
            non_ov_race = await asyncio.gather(
                c1.post(
                    f"/api/v1/examinations/{ex1_id}/sessions",
                    json={
                        "room_id": str(room1_id),
                        "invigilator_user_id": str(invig1_id),
                        "session_date": "2026-12-18",
                        "start_time": "09:00",
                        "end_time": "11:00",
                        "timezone": "Asia/Kolkata",
                        "allocated_capacity": 5,
                    },
                ),
                c2.post(
                    f"/api/v1/examinations/{ex2_id}/sessions",
                    json={
                        "room_id": str(room1_id),
                        "invigilator_user_id": str(invig1_id),
                        "session_date": "2026-12-18",
                        "start_time": "11:00",
                        "end_time": "13:00",
                        "timezone": "Asia/Kolkata",
                        "allocated_capacity": 5,
                    },
                ),
            )
            assert [r.status_code for r in non_ov_race] == [201, 201]

        # Downgrade 0016 -> 0015 MUST fail closed while multi-session seating history exists
        with pytest.raises(subprocess.CalledProcessError):
            _run_alembic(migration_url, "downgrade", "20261226_0015")

        # Clean disposable schema & verify 0016 -> 0015 -> 0016 upgrade/downgrade/upgrade succeeds
        async with mig_db.unscoped_session() as s_clean:
            await s_clean.execute(
                text(
                    "TRUNCATE TABLE examination_audit_events, examination_results, "
                    "examination_marks, examination_seating, examination_candidates, "
                    "examination_sessions, examination_assessment_components, examinations, "
                    "examination_cycles, timetable_sessions, timetables, academic_rooms, "
                    "course_registrations, course_sections, course_offerings, "
                    "students, applications, applicants, admission_cycles, courses, "
                    "programs, academic_terms, academic_years, institutional_memberships, "
                    "departments, user_sessions, users, tenants CASCADE;"
                )
            )
        _run_alembic(migration_url, "downgrade", "20261226_0015")
        _run_alembic(migration_url, "upgrade", "head")
    finally:
        await app_db.dispose()
        await mig_db.dispose()


async def test_exam_0017_complete_snapshot_and_xid8_audit_integrity() -> None:
    """
    CAMPUSOS-015S live PostgreSQL verification on disposable campusos_test:
    - Historical 0016 -> 0017 upgrade preserves existing audit rows with created_txid IS NULL
      without rewriting the audit table.
    - Both graded and nullable-grade published results enforce complete snapshots
      (total_marks_obtained, percentage, grade including SQL NULL vs JSON null, result_status).
    - xid8 created_txid proves same-transaction audit provenance across savepoints,
      VACUUM FREEZE, concurrent transactions, and both INSERT/UPDATE orderings.
    - Non-correction published result metadata/unpublish and audit mutations fail closed.
    - Clean downgrade/upgrade roundtrip 0017 -> 0016 -> 0015 -> 0014 -> head.
    """
    runtime_url, migration_url = _require_live_postgres_settings()

    mig_db = DatabaseManager(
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
    autocommit_mig_engine = create_async_engine(migration_url, isolation_level="AUTOCOMMIT")

    truncate_all_sql = (
        "TRUNCATE TABLE examination_audit_events, examination_results, "
        "examination_marks, examination_seating, examination_candidates, "
        "examination_sessions, examination_assessment_components, examinations, "
        "examination_cycles, attendance_audit_events, attendance_records, "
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

    try:
        await verify_disposable_connection_pair(mig_db, app_db)
        _run_alembic(migration_url, "upgrade", "head")
        async with mig_db.unscoped_session() as s_init:
            await s_init.execute(text(truncate_all_sql))

        # Step 1: Verify historical 0016 -> 0017 upgrade preserves existing audit rows as NULL
        _run_alembic(migration_url, "downgrade", "20261226_0016")

        tenant_a = uuid.uuid4()
        dept_cs = uuid.uuid4()
        ctrl_id = uuid.uuid4()
        fac_id = uuid.uuid4()
        stu_user_id = uuid.uuid4()
        ctrl_mem = uuid.uuid4()
        fac_mem = uuid.uuid4()
        year_a = uuid.uuid4()
        term_a = uuid.uuid4()
        prog_cs = uuid.uuid4()
        c_graded_id = uuid.uuid4()
        c_null_id = uuid.uuid4()
        off_g_id = uuid.uuid4()
        off_n_id = uuid.uuid4()
        sec_g_id = uuid.uuid4()
        sec_n_id = uuid.uuid4()
        stu_id = uuid.uuid4()
        now = datetime.now(UTC)

        async with mig_db.unscoped_session() as s_roles:
            roles = {
                str(k): v
                for k, v in (await s_roles.execute(text("SELECT key, id FROM roles"))).all()
            }
            await s_roles.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'Exam 0017 Univ', 'exam-0017', 'IN', 'active')"
                ),
                {"ta": tenant_a},
            )
            await s_roles.execute(
                text(
                    "INSERT INTO users (id, email, full_name, status, email_verified) VALUES "
                    "(:ctrl, 'ctrl17@exam.edu', 'Controller 17', 'active', true), "
                    "(:fac, 'fac17@exam.edu', 'Faculty 17', 'active', true), "
                    "(:stu, 'stu17@exam.edu', 'Student 17', 'active', true)"
                ),
                {"ctrl": ctrl_id, "fac": fac_id, "stu": stu_user_id},
            )

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="exam-0017", source="test")
        ) as s:
            await s.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:dcs, :ta, 'CS', 'Computer Science', 'active')"
                ),
                {"dcs": dept_cs, "ta": tenant_a},
            )
            for mid, uid, rk, stype, scid in (
                (ctrl_mem, ctrl_id, "exam_controller", "INSTITUTION", None),
                (fac_mem, fac_id, "faculty", "DEPARTMENT", dept_cs),
            ):
                await s.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :ta, :uid, 'active', :now, :now)"
                    ),
                    {"mid": mid, "ta": tenant_a, "uid": uid, "now": now},
                )
                await s.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:rid, :ta, :mid, :role_id, :stype, :scid)"
                    ),
                    {
                        "rid": uuid.uuid4(),
                        "ta": tenant_a,
                        "mid": mid,
                        "role_id": roles[rk],
                        "stype": stype,
                        "scid": scid,
                    },
                )
            await s.execute(
                text(
                    "INSERT INTO academic_years "
                    "(id, tenant_id, name, code, start_date, end_date, status) VALUES "
                    "(:yid, :ta, 'AY 2026', 'AY26', '2026-01-01', '2026-12-31', 'active')"
                ),
                {"yid": year_a, "ta": tenant_a},
            )
            await s.execute(
                text(
                    "INSERT INTO academic_terms "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                    "status) VALUES "
                    "(:tid, :ta, :yid, 'Fall 2026', 'F26', '2026-08-01', '2026-12-31', 'active')"
                ),
                {"tid": term_a, "ta": tenant_a, "yid": year_a},
            )
            await s.execute(
                text(
                    "INSERT INTO programs "
                    "(id, tenant_id, department_id, name, code, degree_type, "
                    "duration_semesters, status) VALUES "
                    "(:pid, :ta, :dcs, 'B.Tech CS', 'BTCS', 'undergraduate', 8, 'active')"
                ),
                {"pid": prog_cs, "ta": tenant_a, "dcs": dept_cs},
            )
            await s.execute(
                text(
                    "INSERT INTO courses "
                    "(id, tenant_id, department_id, code, title, credits, course_type, status) "
                    "VALUES "
                    "(:cg, :ta, :dcs, 'CS401', 'Distributed Systems', 4.0, 'core', 'active'), "
                    "(:cn, :ta, :dcs, 'CS402', 'Pass Fail Seminar', 2.0, 'elective', 'active')"
                ),
                {"cg": c_graded_id, "cn": c_null_id, "ta": tenant_a, "dcs": dept_cs},
            )
            await s.execute(
                text(
                    "INSERT INTO course_offerings "
                    "(id, tenant_id, course_id, department_id, academic_year_id, "
                    "academic_term_id, program_id, status) VALUES "
                    "(:og, :ta, :cg, :dcs, :yid, :tid, :pid, 'open'), "
                    "(:on, :ta, :cn, :dcs, :yid, :tid, :pid, 'open')"
                ),
                {
                    "og": off_g_id,
                    "on": off_n_id,
                    "ta": tenant_a,
                    "cg": c_graded_id,
                    "cn": c_null_id,
                    "dcs": dept_cs,
                    "yid": year_a,
                    "tid": term_a,
                    "pid": prog_cs,
                },
            )
            await s.execute(
                text(
                    "INSERT INTO course_sections "
                    "(id, tenant_id, offering_id, section_code, section_name, max_capacity, "
                    "current_enrollment, status) VALUES "
                    "(:sg, :ta, :og, 'SEC-G', 'Graded Section', 30, 1, 'open'), "
                    "(:sn, :ta, :on, 'SEC-N', 'Null-Grade Section', 30, 1, 'open')"
                ),
                {
                    "sg": sec_g_id,
                    "sn": sec_n_id,
                    "ta": tenant_a,
                    "og": off_g_id,
                    "on": off_n_id,
                },
            )
            adm_cyc_id = uuid.uuid4()
            adm_ap_id = uuid.uuid4()
            adm_app_id = uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO admission_cycles "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                    "application_open_date, application_close_date, status, form_schema, "
                    "application_seq) "
                    "VALUES (:cy, :ta, :yid, 'Adm 26', 'ADM17', '2026-01-01', '2026-07-31', "
                    "'2026-01-01', '2026-07-31', 'closed', '{\"fields\": []}'::jsonb, 1)"
                ),
                {"cy": adm_cyc_id, "ta": tenant_a, "yid": year_a},
            )
            await s.execute(
                text(
                    "INSERT INTO admission_cycle_programs "
                    "(id, tenant_id, cycle_id, program_id, intake_capacity) "
                    "VALUES (:id, :ta, :cy, :pid, 100)"
                ),
                {"id": uuid.uuid4(), "ta": tenant_a, "cy": adm_cyc_id, "pid": prog_cs},
            )
            await s.execute(
                text(
                    "INSERT INTO applicants "
                    "(id, tenant_id, full_name, normalized_email, status) VALUES "
                    "(:ap, :ta, 'Test Student 17', 'stu17@exam.edu', 'active')"
                ),
                {"ap": adm_ap_id, "ta": tenant_a},
            )
            await s.execute(
                text(
                    "INSERT INTO applications "
                    "(id, tenant_id, cycle_id, applicant_id, program_id, application_number, "
                    "status, submitted_data) VALUES "
                    "(:aid, :ta, :cy, :ap, :pid, 'ADM-17-1', 'approved', '{}'::jsonb)"
                ),
                {
                    "aid": adm_app_id,
                    "ta": tenant_a,
                    "cy": adm_cyc_id,
                    "ap": adm_ap_id,
                    "pid": prog_cs,
                },
            )
            await s.execute(
                text(
                    "INSERT INTO students "
                    "(id, tenant_id, user_id, student_number, admission_application_id, "
                    "applicant_id, status, enrolled_at) VALUES "
                    "(:sid, :ta, :su, 'STU-2026-000017', :aid, :ap, 'enrolled', :now)"
                ),
                {
                    "sid": stu_id,
                    "ta": tenant_a,
                    "su": stu_user_id,
                    "aid": adm_app_id,
                    "ap": adm_ap_id,
                    "now": now,
                },
            )
            await s.execute(
                text(
                    "INSERT INTO course_registrations "
                    "(id, tenant_id, student_id, offering_id, section_id, status, registered_at) "
                    "VALUES "
                    "(:rg, :ta, :sid, :og, :sg, 'registered', :now), "
                    "(:rn, :ta, :sid, :on, :sn, 'registered', :now)"
                ),
                {
                    "rg": uuid.uuid4(),
                    "rn": uuid.uuid4(),
                    "ta": tenant_a,
                    "sid": stu_id,
                    "og": off_g_id,
                    "on": off_n_id,
                    "sg": sec_g_id,
                    "sn": sec_n_id,
                    "now": now,
                },
            )

        await _bootstrap_session(
            mig_db,
            user_id=ctrl_id,
            tenant_id=tenant_a,
            membership_id=ctrl_mem,
            session_token="tok17-ctrl",
            csrf_token="csrf17-ctrl",
        )
        await _bootstrap_session(
            mig_db,
            user_id=fac_id,
            tenant_id=tenant_a,
            membership_id=fac_mem,
            session_token="tok17-fac",
            csrf_token="csrf17-fac",
        )

        # Helper to publish an exam inside the current DB state
        async def _setup_published_exam(
            c_ctrl: AsyncClient,
            c_fac: AsyncClient,
            *,
            cycle_code: str,
            exam_code: str,
            section_id: UUID,
            initial_marks: float,
            grading_scale: dict[str, object] | None,
        ) -> tuple[str, str]:
            cyc_payload: dict[str, object] = {
                "academic_year_id": str(year_a),
                "academic_term_id": str(term_a),
                "name": f"Cycle {cycle_code}",
                "code": cycle_code,
                "exam_type": "end_term",
                "start_date": "2026-12-01",
                "end_date": "2026-12-20",
                "allow_self_approval": False,
            }
            if grading_scale is not None:
                cyc_payload["grading_scale"] = grading_scale
            cyc_resp = await c_ctrl.post("/api/v1/examinations/cycles", json=cyc_payload)
            assert cyc_resp.status_code == 201, cyc_resp.text
            cyc_id = cyc_resp.json()["id"]
            assert (
                await c_ctrl.post(
                    f"/api/v1/examinations/cycles/{cyc_id}/transition",
                    json={"target_status": "open"},
                )
            ).status_code == 200

            ex_resp = await c_ctrl.post(
                "/api/v1/examinations",
                json={
                    "cycle_id": cyc_id,
                    "course_section_id": str(section_id),
                    "code": exam_code,
                    "title": f"Exam {exam_code}",
                    "category": "written",
                    "max_marks": 100,
                    "passing_marks": 40,
                    "duration_minutes": 180,
                    "primary_examiner_user_id": str(fac_id),
                    "components": [
                        {
                            "code": "TH",
                            "name": "Theory",
                            "component_type": "theory",
                            "max_marks": 100,
                            "passing_marks": 40,
                            "display_order": 1,
                        }
                    ],
                },
            )
            assert ex_resp.status_code == 201, ex_resp.text
            ex_data = ex_resp.json()
            ex_id = ex_data["id"]
            comp_id = ex_data["components"][0]["id"]
            assert (
                await c_ctrl.post(
                    f"/api/v1/examinations/{ex_id}/transition",
                    json={"target_status": "active"},
                )
            ).status_code == 200
            ev_resp = await c_ctrl.post(
                f"/api/v1/examinations/{ex_id}/candidates/evaluate",
                json={"default_eligible_if_registered": True},
            )
            assert ev_resp.status_code == 200, ev_resp.text
            cand_id = ev_resp.json()["items"][0]["id"]
            assert (
                await c_fac.put(
                    f"/api/v1/examinations/{ex_id}/marks",
                    json={
                        "submit_for_verification": True,
                        "entries": [
                            {
                                "candidate_id": cand_id,
                                "component_id": comp_id,
                                "attendance_status": "present",
                                "marks_obtained": initial_marks,
                            }
                        ],
                    },
                )
            ).status_code == 200
            assert (
                await c_ctrl.post(f"/api/v1/examinations/{ex_id}/marks/verify", json={})
            ).status_code == 200
            calc = await c_ctrl.post(f"/api/v1/examinations/{ex_id}/results/calculate", json={})
            assert calc.status_code == 200, calc.text
            res_id = calc.json()["items"][0]["id"]
            assert (
                await c_ctrl.post(f"/api/v1/examinations/{ex_id}/results/approve", json={})
            ).status_code == 200
            assert (
                await c_ctrl.post(f"/api/v1/examinations/{ex_id}/results/publish", json={})
            ).status_code == 200
            return ex_id, res_id

        async with (
            _auth_client(app, session_token="tok17-ctrl", csrf_token="csrf17-ctrl") as c_ctrl,
            _auth_client(app, session_token="tok17-fac", csrf_token="csrf17-fac") as c_fac,
        ):
            # Seed a historical 0016 published result + audit row directly in SQL under 0016
            # schema before upgrading to 0017 (without created_txid column yet).
            hist_cyc_id = uuid.uuid4()
            ex_hist_id = uuid.uuid4()
            hist_cand_id = uuid.uuid4()
            res_hist_id = uuid.uuid4()
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="exam-0017", source="test")
            ) as s_pre17:
                reg_hist_id = (
                    await s_pre17.execute(
                        text("SELECT id FROM course_registrations WHERE section_id = :sg"),
                        {"sg": sec_g_id},
                    )
                ).scalar_one()
                await s_pre17.execute(
                    text(
                        "INSERT INTO examination_cycles "
                        "(id, tenant_id, academic_year_id, academic_term_id, name, code, "
                        "exam_type, start_date, end_date, allow_self_approval, status, "
                        "created_by_user_id, updated_by_user_id) VALUES "
                        "(:cid, :ta, :yid, :tid, 'Historical 0016 Cycle', 'HIST-16', "
                        "'end_term', '2026-12-01', '2026-12-20', false, 'open', :u, :u)"
                    ),
                    {
                        "cid": hist_cyc_id,
                        "ta": tenant_a,
                        "yid": year_a,
                        "tid": term_a,
                        "u": ctrl_id,
                    },
                )
                await s_pre17.execute(
                    text(
                        "INSERT INTO examinations "
                        "(id, tenant_id, cycle_id, academic_term_id, department_id, "
                        "course_id, course_offering_id, course_section_id, code, title, "
                        "category, max_marks, passing_marks, duration_minutes, status, "
                        "created_by_user_id, updated_by_user_id) VALUES "
                        "(:eid, :ta, :cid, :tid, :dcs, :cg, :og, :sg, 'CS401-H16', "
                        "'Hist 0016 Exam', 'written', 100.00, 40.00, 180, 'published', :u, :u)"
                    ),
                    {
                        "eid": ex_hist_id,
                        "ta": tenant_a,
                        "cid": hist_cyc_id,
                        "tid": term_a,
                        "dcs": dept_cs,
                        "cg": c_graded_id,
                        "og": off_g_id,
                        "sg": sec_g_id,
                        "u": ctrl_id,
                    },
                )
                await s_pre17.execute(
                    text(
                        "INSERT INTO examination_candidates "
                        "(id, tenant_id, examination_id, course_section_id, student_id, "
                        "course_registration_id, eligibility_status) VALUES "
                        "(:caid, :ta, :eid, :sg, :sid, :rid, 'eligible')"
                    ),
                    {
                        "caid": hist_cand_id,
                        "ta": tenant_a,
                        "eid": ex_hist_id,
                        "sg": sec_g_id,
                        "sid": stu_id,
                        "rid": reg_hist_id,
                    },
                )
                await s_pre17.execute(
                    text(
                        "INSERT INTO examination_results "
                        "(id, tenant_id, examination_id, candidate_id, student_id, "
                        "total_marks_obtained, max_marks, percentage, grade, result_status, "
                        "approval_status, is_published, calculated_at, calculated_by_user_id, "
                        "approved_at, approved_by_user_id, published_at, published_by_user_id, "
                        "created_by_user_id, updated_by_user_id) VALUES "
                        "(:rid, :ta, :eid, :caid, :sid, 45.00, 100.00, 45.00, 'P', 'pass', "
                        "'approved', true, :now, :u, :now, :u, :now, :u, :u, :u)"
                    ),
                    {
                        "rid": res_hist_id,
                        "ta": tenant_a,
                        "eid": ex_hist_id,
                        "caid": hist_cand_id,
                        "sid": stu_id,
                        "now": now,
                        "u": ctrl_id,
                    },
                )
                await s_pre17.execute(
                    text(
                        "INSERT INTO examination_audit_events "
                        "(id, tenant_id, cycle_id, examination_id, result_id, actor_user_id, "
                        "action, previous_value_json, new_value_json, reason) VALUES "
                        "(:evid, :ta, :cid, :eid, :rid, :u, "
                        "'result_corrected_post_publication', "
                        "CAST(:prev_j AS jsonb), CAST(:new_j AS jsonb), "
                        "'Historical 0016 correction')"
                    ),
                    {
                        "evid": uuid.uuid4(),
                        "ta": tenant_a,
                        "cid": hist_cyc_id,
                        "eid": ex_hist_id,
                        "rid": res_hist_id,
                        "u": ctrl_id,
                        "prev_j": json.dumps(
                            {
                                "total_marks_obtained": "32.00",
                                "percentage": "32.00",
                                "grade": "F",
                                "result_status": "fail",
                            }
                        ),
                        "new_j": json.dumps(
                            {
                                "total_marks_obtained": "45.00",
                                "percentage": "45.00",
                                "grade": "P",
                                "result_status": "pass",
                            }
                        ),
                    },
                )

            # Upgrade live schema from 0016 -> 0017 while historical audit rows exist
            _run_alembic(migration_url, "upgrade", "head")

            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="exam-0017", source="test")
            ) as s_hist:
                null_txids = (
                    await s_hist.execute(
                        text(
                            "SELECT count(*) FROM examination_audit_events "
                            "WHERE examination_id = :eid AND created_txid IS NULL"
                        ),
                        {"eid": ex_hist_id},
                    )
                ).scalar_one()
                assert null_txids >= 1

            # Historical created_txid IS NULL row CANNOT satisfy same-tx check under 0017!
            with pytest.raises(DBAPIError, match="EXAM_RESULT_AUDIT_REQUIRED"):
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="exam-0017", source="test")
                ) as s_reuse_hist:
                    await s_reuse_hist.execute(
                        text(
                            "UPDATE examination_results SET "
                            "total_marks_obtained = 45.00, percentage = 45.00, "
                            "grade = 'P', result_status = 'pass', "
                            "last_corrected_at = now(), "
                            "last_corrected_by_user_id = :actor, "
                            "last_correction_reason = 'Historical 0016 correction' "
                            "WHERE id = :rid"
                        ),
                        {"actor": ctrl_id, "rid": res_hist_id},
                    )

            # Setup TWO clean 0017 exams: graded (grading_scale) + nullable grade (no scale)
            ex_g_id, res_g_id = await _setup_published_exam(
                c_ctrl,
                c_fac,
                cycle_code="GRD-17",
                exam_code="CS401-G17",
                section_id=sec_g_id,
                initial_marks=35,
                grading_scale={
                    "bands": [
                        {"grade": "A", "min_percentage": 80, "max_percentage": 100},
                        {"grade": "B", "min_percentage": 60, "max_percentage": 79.99},
                        {"grade": "P", "min_percentage": 40, "max_percentage": 59.99},
                        {"grade": "F", "min_percentage": 0, "max_percentage": 39.99},
                    ]
                },
            )
            ex_n_id, res_n_id = await _setup_published_exam(
                c_ctrl,
                c_fac,
                cycle_code="NULL-17",
                exam_code="CS402-N17",
                section_id=sec_n_id,
                initial_marks=30,
                grading_scale=None,
            )

            # 6A. Authorized HTTP API corrections (graded F->B, and NULL grade fail->pass)
            corr_g = await c_ctrl.post(
                f"/api/v1/examinations/results/{res_g_id}/correct",
                json={"total_marks_obtained": 65, "reason": "Verified recheck +30 marks"},
            )
            assert corr_g.status_code == 200, corr_g.text
            assert corr_g.json()["grade"] == "B"
            assert corr_g.json()["result_status"] == "pass"

            corr_n = await c_ctrl.post(
                f"/api/v1/examinations/results/{res_n_id}/correct",
                json={"total_marks_obtained": 45, "reason": "Verified recheck +15 pass/fail"},
            )
            assert corr_n.status_code == 200, corr_n.text
            assert corr_n.json()["grade"] is None
            assert corr_n.json()["result_status"] == "pass"

            # Verify created_txid is positive int & JSON snapshots are complete (grade JSON null)
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="exam-0017", source="test")
            ) as s_chk:
                g_ev = (
                    await s_chk.execute(
                        text(
                            "SELECT created_txid, previous_value_json, new_value_json "
                            "FROM examination_audit_events "
                            "WHERE result_id = :rid "
                            "AND action = 'result_corrected_post_publication'"
                        ),
                        {"rid": res_g_id},
                    )
                ).one()
                assert isinstance(g_ev.created_txid, int) and g_ev.created_txid > 0
                assert g_ev.previous_value_json == {
                    "total_marks_obtained": "35.00",
                    "percentage": "35.00",
                    "grade": "F",
                    "result_status": "fail",
                }
                assert g_ev.new_value_json == {
                    "total_marks_obtained": "65.00",
                    "percentage": "65.00",
                    "grade": "B",
                    "result_status": "pass",
                }

                n_ev_type = (
                    await s_chk.execute(
                        text(
                            "SELECT created_txid, "
                            "jsonb_typeof(previous_value_json -> 'grade') AS pg_type, "
                            "jsonb_typeof(new_value_json -> 'grade') AS ng_type "
                            "FROM examination_audit_events "
                            "WHERE result_id = :rid "
                            "AND action = 'result_corrected_post_publication'"
                        ),
                        {"rid": res_n_id},
                    )
                ).one()
                assert isinstance(n_ev_type.created_txid, int) and n_ev_type.created_txid > 0
                assert n_ev_type.pg_type == "null"
                assert n_ev_type.ng_type == "null"

            # Unauthorized user cannot correct published results (403); audit-events listing ok
            aud_list = await c_ctrl.get(
                "/api/v1/examinations/audit-events", params={"examination_id": ex_g_id}
            )
            assert aud_list.status_code == 200
            assert aud_list.json()["total"] >= 1
            assert (
                await c_fac.post(
                    f"/api/v1/examinations/results/{res_g_id}/correct",
                    json={"total_marks_obtained": 99, "reason": "Unauthorized faculty edit"},
                )
            ).status_code == 403

        # Helper to exercise direct SQL mutations + audit inserts as campusos_app
        async def _attempt_sql_correction(
            *,
            res_id: str,
            exam_id: str,
            new_marks: str,
            new_pct: str,
            new_grade: str | None,
            new_status: str,
            prev_json: dict[str, object],
            new_json: dict[str, object],
            reason: str = "Direct SQL correction test",
            insert_audit_first: bool = False,
            forged_txid: int | None = None,
        ) -> int | None:
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="exam-0017", source="test")
            ) as s_sql:
                ev_id = uuid.uuid4()

                async def _do_update() -> None:
                    await s_sql.execute(
                        text(
                            "UPDATE examination_results SET "
                            "total_marks_obtained = :marks, percentage = :pct, "
                            "grade = :grade, result_status = :status, "
                            "last_corrected_at = clock_timestamp(), "
                            "last_corrected_by_user_id = :actor, "
                            "last_correction_reason = :reason "
                            "WHERE id = :rid"
                        ),
                        {
                            "marks": Decimal(new_marks),
                            "pct": Decimal(new_pct),
                            "grade": new_grade,
                            "status": new_status,
                            "actor": ctrl_id,
                            "reason": reason,
                            "rid": res_id,
                        },
                    )

                async def _do_insert() -> int:
                    if forged_txid is not None:
                        await s_sql.execute(
                            text(
                                "INSERT INTO examination_audit_events "
                                "(id, tenant_id, examination_id, result_id, actor_user_id, "
                                "action, previous_value_json, new_value_json, reason, "
                                "created_txid) "
                                "VALUES (:evid, :ta, :eid, :rid, :actor, "
                                "'result_corrected_post_publication', "
                                "CAST(:prev_j AS jsonb), CAST(:new_j AS jsonb), :reason, :txid)"
                            ),
                            {
                                "evid": ev_id,
                                "ta": tenant_a,
                                "eid": exam_id,
                                "rid": res_id,
                                "actor": ctrl_id,
                                "prev_j": json.dumps(prev_json),
                                "new_j": json.dumps(new_json),
                                "reason": reason,
                                "txid": forged_txid,
                            },
                        )
                    else:
                        await s_sql.execute(
                            text(
                                "INSERT INTO examination_audit_events "
                                "(id, tenant_id, examination_id, result_id, actor_user_id, "
                                "action, previous_value_json, new_value_json, reason) "
                                "VALUES (:evid, :ta, :eid, :rid, :actor, "
                                "'result_corrected_post_publication', "
                                "CAST(:prev_j AS jsonb), CAST(:new_j AS jsonb), :reason)"
                            ),
                            {
                                "evid": ev_id,
                                "ta": tenant_a,
                                "eid": exam_id,
                                "rid": res_id,
                                "actor": ctrl_id,
                                "prev_j": json.dumps(prev_json),
                                "new_j": json.dumps(new_json),
                                "reason": reason,
                            },
                        )
                    txid_val = (
                        await s_sql.execute(
                            text(
                                "SELECT created_txid FROM examination_audit_events WHERE id = :evid"
                            ),
                            {"evid": ev_id},
                        )
                    ).scalar_one()
                    return int(txid_val)

                if insert_audit_first:
                    recorded = await _do_insert()
                    await _do_update()
                    return recorded
                await _do_update()
                return await _do_insert()

        # 6B & 6C. Negative snapshot validation cases (graded: 65.00/65.00/'B'/'pass')
        graded_bad_cases: list[
            tuple[dict[str, object], dict[str, object], str, str, str | None, str]
        ] = [
            # Missing percentage
            (
                {"total_marks_obtained": "65.00", "grade": "B", "result_status": "pass"},
                {
                    "total_marks_obtained": "75.00",
                    "percentage": "75.00",
                    "grade": "B",
                    "result_status": "pass",
                },
                "75.00",
                "75.00",
                "B",
                "pass",
            ),
            # Missing grade key on graded result
            (
                {"total_marks_obtained": "65.00", "percentage": "65.00", "result_status": "pass"},
                {
                    "total_marks_obtained": "85.00",
                    "percentage": "85.00",
                    "grade": "A",
                    "result_status": "pass",
                },
                "85.00",
                "85.00",
                "A",
                "pass",
            ),
            # Missing result_status
            (
                {"total_marks_obtained": "65.00", "percentage": "65.00", "grade": "B"},
                {
                    "total_marks_obtained": "85.00",
                    "percentage": "85.00",
                    "grade": "A",
                    "result_status": "pass",
                },
                "85.00",
                "85.00",
                "A",
                "pass",
            ),
            # Mismatched previous percentage
            (
                {
                    "total_marks_obtained": "65.00",
                    "percentage": "64.00",
                    "grade": "B",
                    "result_status": "pass",
                },
                {
                    "total_marks_obtained": "85.00",
                    "percentage": "85.00",
                    "grade": "A",
                    "result_status": "pass",
                },
                "85.00",
                "85.00",
                "A",
                "pass",
            ),
            # Mismatched new percentage (grade-only or tampered percentage)
            (
                {
                    "total_marks_obtained": "65.00",
                    "percentage": "65.00",
                    "grade": "B",
                    "result_status": "pass",
                },
                {
                    "total_marks_obtained": "85.00",
                    "percentage": "80.00",
                    "grade": "A",
                    "result_status": "pass",
                },
                "85.00",
                "85.00",
                "A",
                "pass",
            ),
            # Fabricated grade in new snapshot
            (
                {
                    "total_marks_obtained": "65.00",
                    "percentage": "65.00",
                    "grade": "B",
                    "result_status": "pass",
                },
                {
                    "total_marks_obtained": "85.00",
                    "percentage": "85.00",
                    "grade": "C",
                    "result_status": "pass",
                },
                "85.00",
                "85.00",
                "A",
                "pass",
            ),
            # JSON null passed for non-null graded result
            (
                {
                    "total_marks_obtained": "65.00",
                    "percentage": "65.00",
                    "grade": None,
                    "result_status": "pass",
                },
                {
                    "total_marks_obtained": "85.00",
                    "percentage": "85.00",
                    "grade": "A",
                    "result_status": "pass",
                },
                "85.00",
                "85.00",
                "A",
                "pass",
            ),
            # Mismatched new result_status
            (
                {
                    "total_marks_obtained": "65.00",
                    "percentage": "65.00",
                    "grade": "B",
                    "result_status": "pass",
                },
                {
                    "total_marks_obtained": "25.00",
                    "percentage": "25.00",
                    "grade": "F",
                    "result_status": "pass",
                },
                "25.00",
                "25.00",
                "F",
                "fail",
            ),
            # Identical before/after snapshots rejected
            (
                {
                    "total_marks_obtained": "65.00",
                    "percentage": "65.00",
                    "grade": "B",
                    "result_status": "pass",
                },
                {
                    "total_marks_obtained": "65.00",
                    "percentage": "65.00",
                    "grade": "B",
                    "result_status": "pass",
                },
                "65.00",
                "65.00",
                "B",
                "pass",
            ),
            # Invalid JSONB types / huge exponent fail closed with EXAM_RESULT_AUDIT_REQUIRED
            (
                {
                    "total_marks_obtained": "not-a-number",
                    "percentage": "65.00",
                    "grade": "B",
                    "result_status": "pass",
                },
                {
                    "total_marks_obtained": "85.00",
                    "percentage": "85.00",
                    "grade": "A",
                    "result_status": "pass",
                },
                "85.00",
                "85.00",
                "A",
                "pass",
            ),
            (
                {
                    "total_marks_obtained": "65.00",
                    "percentage": "1e9999",
                    "grade": "B",
                    "result_status": "pass",
                },
                {
                    "total_marks_obtained": "85.00",
                    "percentage": "85.00",
                    "grade": "A",
                    "result_status": "pass",
                },
                "85.00",
                "85.00",
                "A",
                "pass",
            ),
            (
                {
                    "total_marks_obtained": True,
                    "percentage": "65.00",
                    "grade": "B",
                    "result_status": "pass",
                },
                {
                    "total_marks_obtained": "85.00",
                    "percentage": "85.00",
                    "grade": "A",
                    "result_status": "pass",
                },
                "85.00",
                "85.00",
                "A",
                "pass",
            ),
            (
                {
                    "total_marks_obtained": "65.00",
                    "percentage": "65.00",
                    "grade": 123,
                    "result_status": "pass",
                },
                {
                    "total_marks_obtained": "85.00",
                    "percentage": "85.00",
                    "grade": "A",
                    "result_status": "pass",
                },
                "85.00",
                "85.00",
                "A",
                "pass",
            ),
        ]
        for prev_j, new_j, nm, npct, ng, nst in graded_bad_cases:
            with pytest.raises(DBAPIError, match="EXAM_RESULT_AUDIT_REQUIRED"):
                await _attempt_sql_correction(
                    res_id=res_g_id,
                    exam_id=ex_g_id,
                    new_marks=nm,
                    new_pct=npct,
                    new_grade=ng,
                    new_status=nst,
                    prev_json=prev_j,
                    new_json=new_j,
                )

        # Missing `grade` key on nullable-grade result (SQL NULL vs missing JSON key!) -> MUST FAIL!
        null_bad_cases: list[tuple[dict[str, object], dict[str, object]]] = [
            (
                {"total_marks_obtained": "45.00", "percentage": "45.00", "result_status": "pass"},
                {
                    "total_marks_obtained": "55.00",
                    "percentage": "55.00",
                    "grade": None,
                    "result_status": "pass",
                },
            ),
            (
                {
                    "total_marks_obtained": "45.00",
                    "percentage": "45.00",
                    "grade": None,
                    "result_status": "pass",
                },
                {"total_marks_obtained": "55.00", "percentage": "55.00", "result_status": "pass"},
            ),
            (
                {
                    "total_marks_obtained": "45.00",
                    "percentage": "45.00",
                    "grade": "F",
                    "result_status": "pass",
                },
                {
                    "total_marks_obtained": "55.00",
                    "percentage": "55.00",
                    "grade": None,
                    "result_status": "pass",
                },
            ),
        ]
        for prev_j, new_j in null_bad_cases:
            with pytest.raises(DBAPIError, match="EXAM_RESULT_AUDIT_REQUIRED"):
                await _attempt_sql_correction(
                    res_id=res_n_id,
                    exam_id=ex_n_id,
                    new_marks="55.00",
                    new_pct="55.00",
                    new_grade=None,
                    new_status="pass",
                    prev_json=prev_j,
                    new_json=new_j,
                )

        # Verify positive BOTH orderings & forged txid overwrite (campusos_app):
        # (a) Insert audit BEFORE update on null-grade result (45 -> 55), passing forged_txid=1
        actual_txid_n = await _attempt_sql_correction(
            res_id=res_n_id,
            exam_id=ex_n_id,
            new_marks="55.00",
            new_pct="55.00",
            new_grade=None,
            new_status="pass",
            prev_json={
                "total_marks_obtained": "45.00",
                "percentage": "45.00",
                "grade": None,
                "result_status": "pass",
            },
            new_json={
                "total_marks_obtained": "55.00",
                "percentage": "55.00",
                "grade": None,
                "result_status": "pass",
            },
            reason="Insert audit before update & overwrite forged txid",
            insert_audit_first=True,
            forged_txid=1,
        )
        assert actual_txid_n is not None and actual_txid_n > 1

        # (b) Update BEFORE insert on graded result (65 -> 82, 'B' -> 'A')
        actual_txid_g = await _attempt_sql_correction(
            res_id=res_g_id,
            exam_id=ex_g_id,
            new_marks="82.00",
            new_pct="82.00",
            new_grade="A",
            new_status="pass",
            prev_json={
                "total_marks_obtained": "65.00",
                "percentage": "65.00",
                "grade": "B",
                "result_status": "pass",
            },
            new_json={
                "total_marks_obtained": "82.00",
                "percentage": "82.00",
                "grade": "A",
                "result_status": "pass",
            },
            reason="Update before insert valid complete snapshot",
            insert_audit_first=False,
        )
        assert actual_txid_g is not None and actual_txid_g > actual_txid_n

        # 6D. xid8 same-transaction provenance tests:
        # (i) Previously committed matching audit event + VACUUM FREEZE CANNOT be reused!
        pre_ev_id = uuid.uuid4()
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="exam-0017", source="test")
        ) as s_pre:
            await s_pre.execute(
                text(
                    "INSERT INTO examination_audit_events "
                    "(id, tenant_id, examination_id, result_id, actor_user_id, action, "
                    "previous_value_json, new_value_json, reason) VALUES "
                    "(:evid, :ta, :eid, :rid, :actor, 'result_corrected_post_publication', "
                    "CAST(:prev_j AS jsonb), CAST(:new_j AS jsonb), 'Pre-committed stale audit')"
                ),
                {
                    "evid": pre_ev_id,
                    "ta": tenant_a,
                    "eid": ex_g_id,
                    "rid": res_g_id,
                    "actor": ctrl_id,
                    "prev_j": json.dumps(
                        {
                            "total_marks_obtained": "82.00",
                            "percentage": "82.00",
                            "grade": "A",
                            "result_status": "pass",
                        }
                    ),
                    "new_j": json.dumps(
                        {
                            "total_marks_obtained": "84.00",
                            "percentage": "84.00",
                            "grade": "A",
                            "result_status": "pass",
                        }
                    ),
                },
            )

        with pytest.raises(DBAPIError, match="EXAM_RESULT_AUDIT_REQUIRED"):
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="exam-0017", source="test")
            ) as s_stale:
                await s_stale.execute(
                    text(
                        "UPDATE examination_results SET "
                        "total_marks_obtained = 84.00, percentage = 84.00, "
                        "last_corrected_at = clock_timestamp(), "
                        "last_corrected_by_user_id = :actor, "
                        "last_correction_reason = 'Pre-committed stale audit' "
                        "WHERE id = :rid"
                    ),
                    {"actor": ctrl_id, "rid": res_g_id},
                )

        # Freeze all audit rows with real VACUUM FREEZE on campusos_test
        async with autocommit_mig_engine.connect() as raw_mig_conn:
            await raw_mig_conn.execute(text("VACUUM FREEZE examination_audit_events;"))

        # Confirm frozen pre-committed audit preserves created_txid & fails in a new tx
        with pytest.raises(DBAPIError, match="EXAM_RESULT_AUDIT_REQUIRED"):
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="exam-0017", source="test")
            ) as s_frozen:
                tx_chk = (
                    await s_frozen.execute(
                        text(
                            "SELECT created_txid, pg_current_xact_id() AS cur_txid "
                            "FROM examination_audit_events WHERE id = :evid"
                        ),
                        {"evid": pre_ev_id},
                    )
                ).one()
                assert tx_chk.created_txid is not None
                assert int(tx_chk.created_txid) < int(tx_chk.cur_txid)
                await s_frozen.execute(
                    text(
                        "UPDATE examination_results SET "
                        "total_marks_obtained = 84.00, percentage = 84.00, "
                        "last_corrected_at = clock_timestamp(), "
                        "last_corrected_by_user_id = :actor, "
                        "last_correction_reason = 'Pre-committed stale audit' "
                        "WHERE id = :rid"
                    ),
                    {"actor": ctrl_id, "rid": res_g_id},
                )

        # (ii) Concurrent uncommitted audit event in Conn A cannot satisfy Conn B's update
        ready_a = asyncio.Event()
        done_b = asyncio.Event()

        async def _conn_a_uncommitted_audit() -> None:
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="exam-0017", source="test")
            ) as s_a:
                await s_a.execute(
                    text(
                        "INSERT INTO examination_audit_events "
                        "(id, tenant_id, examination_id, result_id, actor_user_id, action, "
                        "previous_value_json, new_value_json, reason) VALUES "
                        "(:evid, :ta, :eid, :rid, :actor, 'result_corrected_post_publication', "
                        "CAST(:prev_j AS jsonb), CAST(:new_j AS jsonb), "
                        "'Concurrent other tx audit')"
                    ),
                    {
                        "evid": uuid.uuid4(),
                        "ta": tenant_a,
                        "eid": ex_g_id,
                        "rid": res_g_id,
                        "actor": ctrl_id,
                        "prev_j": json.dumps(
                            {
                                "total_marks_obtained": "82.00",
                                "percentage": "82.00",
                                "grade": "A",
                                "result_status": "pass",
                            }
                        ),
                        "new_j": json.dumps(
                            {
                                "total_marks_obtained": "86.00",
                                "percentage": "86.00",
                                "grade": "A",
                                "result_status": "pass",
                            }
                        ),
                    },
                )
                ready_a.set()
                await done_b.wait()
                raise RuntimeError("abort conn A cleanly")

        async def _conn_b_update_without_own_audit() -> None:
            await ready_a.wait()
            try:
                with pytest.raises(DBAPIError, match="EXAM_RESULT_AUDIT_REQUIRED"):
                    async with app_db.tenant_session(
                        TenantContext(tenant_id=tenant_a, tenant_slug="exam-0017", source="test")
                    ) as s_b:
                        await s_b.execute(
                            text(
                                "UPDATE examination_results SET "
                                "total_marks_obtained = 86.00, percentage = 86.00, "
                                "last_corrected_at = clock_timestamp(), "
                                "last_corrected_by_user_id = :actor, "
                                "last_correction_reason = 'Concurrent other tx audit' "
                                "WHERE id = :rid"
                            ),
                            {"actor": ctrl_id, "rid": res_g_id},
                        )
            finally:
                done_b.set()

        t_a = asyncio.create_task(_conn_a_uncommitted_audit())
        t_b = asyncio.create_task(_conn_b_update_without_own_audit())
        await t_b
        with pytest.raises(RuntimeError, match="abort conn A cleanly"):
            await t_a

        # (iii) Savepoints inside the same outer transaction preserve matching created_txid
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="exam-0017", source="test")
        ) as s_sp:
            await s_sp.execute(
                text(
                    "INSERT INTO examination_audit_events "
                    "(id, tenant_id, examination_id, result_id, actor_user_id, action, "
                    "previous_value_json, new_value_json, reason) VALUES "
                    "(:evid, :ta, :eid, :rid, :actor, 'result_corrected_post_publication', "
                    "CAST(:prev_j AS jsonb), CAST(:new_j AS jsonb), 'Savepoint same-tx audit')"
                ),
                {
                    "evid": uuid.uuid4(),
                    "ta": tenant_a,
                    "eid": ex_g_id,
                    "rid": res_g_id,
                    "actor": ctrl_id,
                    "prev_j": json.dumps(
                        {
                            "total_marks_obtained": "82.00",
                            "percentage": "82.00",
                            "grade": "A",
                            "result_status": "pass",
                        }
                    ),
                    "new_j": json.dumps(
                        {
                            "total_marks_obtained": "83.00",
                            "percentage": "83.00",
                            "grade": "A",
                            "result_status": "pass",
                        }
                    ),
                },
            )
            async with s_sp.begin_nested() as sp_nested:
                await s_sp.execute(text("SELECT 1"))
                await sp_nested.rollback()
            await s_sp.execute(
                text(
                    "UPDATE examination_results SET "
                    "total_marks_obtained = 83.00, percentage = 83.00, "
                    "last_corrected_at = clock_timestamp(), "
                    "last_corrected_by_user_id = :actor, "
                    "last_correction_reason = 'Savepoint same-tx audit' "
                    "WHERE id = :rid"
                ),
                {"actor": ctrl_id, "rid": res_g_id},
            )

        # 6E. Non-correction metadata mutation, unpublishing & audit tampering all blocked
        with pytest.raises(DBAPIError, match="EXAM_RESULT_UNPUBLISH_FORBIDDEN"):
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="exam-0017", source="test")
            ) as s_unpub:
                await s_unpub.execute(
                    text(
                        "UPDATE examination_results SET is_published = false, "
                        "last_corrected_at = clock_timestamp(), "
                        "last_corrected_by_user_id = :actor, "
                        "last_correction_reason = 'Unpublish attempt' "
                        "WHERE id = :rid"
                    ),
                    {"actor": ctrl_id, "rid": res_g_id},
                )

        with pytest.raises(DBAPIError, match="EXAM_RESULT_PUBLISHED_IMMUTABLE"):
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="exam-0017", source="test")
            ) as s_meta:
                await s_meta.execute(
                    text(
                        "UPDATE examination_results SET max_marks = 200, "
                        "last_corrected_at = clock_timestamp(), "
                        "last_corrected_by_user_id = :actor, "
                        "last_correction_reason = 'Alter max_marks attempt' "
                        "WHERE id = :rid"
                    ),
                    {"actor": ctrl_id, "rid": res_g_id},
                )

        with pytest.raises(DBAPIError):
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="exam-0017", source="test")
            ) as s_aud_upd:
                await s_aud_upd.execute(
                    text(
                        "UPDATE examination_audit_events SET created_txid = 999 "
                        "WHERE result_id = :rid"
                    ),
                    {"rid": res_g_id},
                )

        with pytest.raises(DBAPIError):
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="exam-0017", source="test")
            ) as s_aud_del:
                await s_aud_del.execute(
                    text("DELETE FROM examination_audit_events WHERE result_id = :rid"),
                    {"rid": res_g_id},
                )

        # Clean disposable DB & verify 0017 -> 0016 -> 0015 -> 0014 -> head roundtrip
        async with mig_db.unscoped_session() as s_clean:
            await s_clean.execute(text(truncate_all_sql))
        _run_alembic(migration_url, "downgrade", "20261226_0016")
        _run_alembic(migration_url, "downgrade", "20261226_0015")
        _run_alembic(migration_url, "downgrade", "20261226_0014")
        _run_alembic(migration_url, "upgrade", "head")
    finally:
        await autocommit_mig_engine.dispose()
        await app_db.dispose()
        await mig_db.dispose()


async def test_exam_0018_decimal_snapshot_parser_and_migration() -> None:
    """
    CAMPUSOS-015T live PostgreSQL verification on disposable campusos_test:
    - Direct execution of `campusos_jsonb_to_numeric(JSONB)` as `campusos_app`:
      accepts JSON decimal/integer strings & numbers within domain bounds
      (`^[0-9]{1,6}([.][0-9]{1,2})?$`), rejects negative values per non-negative
      result domain constraints (`total_marks_obtained >= 0`, `percentage >= 0`),
      rejects malformed strings, excessive precision (>2 dp), excessive length (>6 digits),
      scientific notation, and null/boolean/array/object JSON types without silent rounding.
    - Full API-level decimal correction (`34.25` -> `67.75`) with complete decimal snapshot
      and `xid8` audit integrity verification plus malformed/stale rejection.
    - Live `0017 -> 0018 -> 0017 -> 0018` migration verification confirming `created_txid`,
      `xid8` trigger/index, and audit verification protections remain intact.
    """
    runtime_url, migration_url = _require_live_postgres_settings()

    mig_db = DatabaseManager(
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

    truncate_all_sql = (
        "TRUNCATE TABLE examination_audit_events, examination_results, "
        "examination_marks, examination_seating, examination_candidates, "
        "examination_sessions, examination_assessment_components, examinations, "
        "examination_cycles, attendance_audit_events, attendance_records, "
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

    async def _assert_parser_behavior(session_mgr: DatabaseManager) -> None:
        valid_cases: list[tuple[str, Decimal]] = [
            ('"42.00"', Decimal("42.00")),
            ("42.00", Decimal("42.00")),
            ('"42"', Decimal("42")),
            ("42", Decimal("42")),
            ('"0"', Decimal("0")),
            ("0", Decimal("0")),
            ('"0.25"', Decimal("0.25")),
            ("0.25", Decimal("0.25")),
            ('"34.25"', Decimal("34.25")),
            ('"67.75"', Decimal("67.75")),
            ('"99.5"', Decimal("99.5")),
            ('"999999.99"', Decimal("999999.99")),
        ]
        invalid_json_literals: list[str] = [
            '"-12.50"',  # Negative rejected per ck_exam_results_marks_bounds / pct >= 0
            "-12.50",
            '"-1"',
            '"+42.00"',
            '"42.00abc"',
            '"42..00"',
            '"42."',
            '".42"',
            '" 42.00"',
            '"42.00 "',
            '""',
            '"NaN"',
            '"Infinity"',
            '"42,00"',
            '"1e10"',
            "1e10",
            '"1e9999"',
            '"42.123"',  # Excessive precision (>2 decimal places)
            "42.123",
            '"0.001"',
            '"1234567"',  # Excessive integer length (>6 digits)
            '"1234567.89"',
            "1234567",
            '"0000001"',
            "null",
            "true",
            "false",
            "[42.00]",
            '{"value": 42.00}',
        ]
        async with session_mgr.unscoped_session() as s_parse:
            for literal, expected in valid_cases:
                parsed = (
                    await s_parse.execute(
                        text("SELECT campusos_jsonb_to_numeric(CAST(:raw AS jsonb))"),
                        {"raw": literal},
                    )
                ).scalar_one()
                assert parsed is not None, f"Expected {expected} for {literal}, got NULL"
                assert Decimal(str(parsed)) == expected
                assert str(parsed) == str(expected), (
                    f"Exact decimal representation mismatch for {literal}: "
                    f"{parsed!r} != {expected!r}"
                )

            for literal in invalid_json_literals:
                parsed = (
                    await s_parse.execute(
                        text("SELECT campusos_jsonb_to_numeric(CAST(:raw AS jsonb))"),
                        {"raw": literal},
                    )
                ).scalar_one()
                assert parsed is None, f"Expected NULL for invalid {literal}, got {parsed!r}"

            null_sql_res = (
                await s_parse.execute(text("SELECT campusos_jsonb_to_numeric(NULL::jsonb)"))
            ).scalar_one()
            assert null_sql_res is None

    async def _assert_0017_objects_intact(
        session_mgr: DatabaseManager,
        *,
        expected_parser_marker: str,
    ) -> None:
        async with session_mgr.unscoped_session() as s_meta:
            func_def = (
                await s_meta.execute(
                    text(
                        "SELECT pg_get_functiondef("
                        "'campusos_jsonb_to_numeric(jsonb)'::regprocedure)"
                    )
                )
            ).scalar_one()
            assert expected_parser_marker in func_def

            col_type = (
                await s_meta.execute(
                    text(
                        "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
                        "WHERE attrelid = 'examination_audit_events'::regclass "
                        "AND attname = 'created_txid' AND NOT attisdropped"
                    )
                )
            ).scalar_one()
            assert col_type == "xid8"

            idx_exists = (
                await s_meta.execute(
                    text(
                        "SELECT count(*) FROM pg_indexes "
                        "WHERE schemaname = 'public' "
                        "AND tablename = 'examination_audit_events' "
                        "AND indexname = 'ix_exam_audit_tenant_result_txid'"
                    )
                )
            ).scalar_one()
            assert idx_exists == 1

            triggers = set(
                (
                    await s_meta.execute(
                        text(
                            "SELECT tgname FROM pg_trigger "
                            "WHERE tgrelid IN ("
                            "'examination_audit_events'::regclass, "
                            "'examination_results'::regclass"
                            ") AND NOT tgisinternal"
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert {
                "trg_set_exam_audit_created_txid",
                "trg_prevent_exam_audit_mutation",
                "trg_prevent_published_exam_result_overwrite",
                "trg_verify_published_exam_result_audit",
            } <= triggers

    try:
        await verify_disposable_connection_pair(mig_db, app_db)
        _run_alembic(migration_url, "upgrade", "head")
        async with mig_db.unscoped_session() as s_init:
            await s_init.execute(text(truncate_all_sql))

        # 1. Verify 0017 -> 0018 -> 0017 -> 0018 migration sequence & intact xid8 protections
        _run_alembic(migration_url, "downgrade", "20261226_0017")
        await _assert_0017_objects_intact(
            app_db, expected_parser_marker="^[+-]?[0-9]{1,10}(\\.[0-9]{1,4})?$"
        )

        # Upgrade back 0017 -> 0018
        _run_alembic(migration_url, "upgrade", "head")
        await _assert_0017_objects_intact(
            app_db, expected_parser_marker="^[0-9]{1,6}([.][0-9]{1,2})?$"
        )
        await _assert_parser_behavior(app_db)

        # Downgrade 0018 -> 0017 once more and re-upgrade to 0018 cleanly
        _run_alembic(migration_url, "downgrade", "20261226_0017")
        _run_alembic(migration_url, "upgrade", "head")
        await _assert_0017_objects_intact(
            app_db, expected_parser_marker="^[0-9]{1,6}([.][0-9]{1,2})?$"
        )
        await _assert_parser_behavior(app_db)

        # 2. Seed institutional scenario and test API decimal correction + audit integrity
        tenant_a = uuid.uuid4()
        dept_cs = uuid.uuid4()
        ctrl_id = uuid.uuid4()
        fac_id = uuid.uuid4()
        ctrl_mem = uuid.uuid4()
        fac_mem = uuid.uuid4()
        year_a = uuid.uuid4()
        term_a = uuid.uuid4()
        prog_cs = uuid.uuid4()
        course_id = uuid.uuid4()
        off_id = uuid.uuid4()
        sec_id = uuid.uuid4()
        stu_id = uuid.uuid4()
        now = datetime.now(UTC)

        async with mig_db.unscoped_session() as s_seed:
            roles = {
                str(k): v
                for k, v in (await s_seed.execute(text("SELECT key, id FROM roles"))).all()
            }
            await s_seed.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'Exam 0018 Univ', 'exam-0018', 'IN', 'active')"
                ),
                {"ta": tenant_a},
            )
            await s_seed.execute(
                text(
                    "INSERT INTO users (id, email, full_name, status, email_verified) VALUES "
                    "(:ctrl, 'ctrl18@exam.edu', 'Controller 18', 'active', true), "
                    "(:fac, 'fac18@exam.edu', 'Faculty 18', 'active', true)"
                ),
                {"ctrl": ctrl_id, "fac": fac_id},
            )

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="exam-0018", source="test")
        ) as s:
            await s.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:dcs, :ta, 'CS', 'Computer Science', 'active')"
                ),
                {"dcs": dept_cs, "ta": tenant_a},
            )
            for mid, uid, rk, stype, scid in (
                (ctrl_mem, ctrl_id, "exam_controller", "INSTITUTION", None),
                (fac_mem, fac_id, "faculty", "DEPARTMENT", dept_cs),
            ):
                await s.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :ta, :uid, 'active', :now, :now)"
                    ),
                    {"mid": mid, "ta": tenant_a, "uid": uid, "now": now},
                )
                await s.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:rid, :ta, :mid, :role_id, :stype, :scid)"
                    ),
                    {
                        "rid": uuid.uuid4(),
                        "ta": tenant_a,
                        "mid": mid,
                        "role_id": roles[rk],
                        "stype": stype,
                        "scid": scid,
                    },
                )
            await s.execute(
                text(
                    "INSERT INTO academic_years "
                    "(id, tenant_id, name, code, start_date, end_date, status) VALUES "
                    "(:yid, :ta, 'AY 2026', 'AY26', '2026-01-01', '2026-12-31', 'active')"
                ),
                {"yid": year_a, "ta": tenant_a},
            )
            await s.execute(
                text(
                    "INSERT INTO academic_terms "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                    "status) VALUES "
                    "(:tid, :ta, :yid, 'Fall 2026', 'F26', '2026-08-01', '2026-12-31', 'active')"
                ),
                {"tid": term_a, "ta": tenant_a, "yid": year_a},
            )
            await s.execute(
                text(
                    "INSERT INTO programs "
                    "(id, tenant_id, department_id, name, code, degree_type, "
                    "duration_semesters, status) VALUES "
                    "(:pid, :ta, :dcs, 'B.Tech CS', 'BTCS', 'undergraduate', 8, 'active')"
                ),
                {"pid": prog_cs, "ta": tenant_a, "dcs": dept_cs},
            )
            await s.execute(
                text(
                    "INSERT INTO courses "
                    "(id, tenant_id, department_id, code, title, credits, course_type, status) "
                    "VALUES (:cid, :ta, :dcs, 'CS450', 'Database Internals', 4.0, 'core', 'active')"
                ),
                {"cid": course_id, "ta": tenant_a, "dcs": dept_cs},
            )
            await s.execute(
                text(
                    "INSERT INTO course_offerings "
                    "(id, tenant_id, course_id, department_id, academic_year_id, "
                    "academic_term_id, program_id, status) VALUES "
                    "(:oid, :ta, :cid, :dcs, :yid, :tid, :pid, 'open')"
                ),
                {
                    "oid": off_id,
                    "ta": tenant_a,
                    "cid": course_id,
                    "dcs": dept_cs,
                    "yid": year_a,
                    "tid": term_a,
                    "pid": prog_cs,
                },
            )
            await s.execute(
                text(
                    "INSERT INTO course_sections "
                    "(id, tenant_id, offering_id, section_code, section_name, max_capacity, "
                    "current_enrollment, status) VALUES "
                    "(:sid, :ta, :oid, 'SEC-18', 'Decimal Test Section', 30, 1, 'open')"
                ),
                {"sid": sec_id, "ta": tenant_a, "oid": off_id},
            )

            adm_cyc_id = uuid.uuid4()
            adm_ap_id = uuid.uuid4()
            adm_app_id = uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO admission_cycles "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                    "application_open_date, application_close_date, status, form_schema, "
                    "application_seq) VALUES "
                    "(:cy, :ta, :yid, 'Adm 26', 'ADM18', '2026-01-01', '2026-07-31', "
                    "'2026-01-01', '2026-07-31', 'closed', '{\"fields\": []}'::jsonb, 1)"
                ),
                {"cy": adm_cyc_id, "ta": tenant_a, "yid": year_a},
            )
            await s.execute(
                text(
                    "INSERT INTO admission_cycle_programs "
                    "(id, tenant_id, cycle_id, program_id, intake_capacity) "
                    "VALUES (:id, :ta, :cy, :pid, 100)"
                ),
                {"id": uuid.uuid4(), "ta": tenant_a, "cy": adm_cyc_id, "pid": prog_cs},
            )
            await s.execute(
                text(
                    "INSERT INTO applicants "
                    "(id, tenant_id, full_name, normalized_email, status) VALUES "
                    "(:ap, :ta, 'Decimal Student', 'stu18@exam.edu', 'active')"
                ),
                {"ap": adm_ap_id, "ta": tenant_a},
            )
            await s.execute(
                text(
                    "INSERT INTO applications "
                    "(id, tenant_id, cycle_id, applicant_id, program_id, application_number, "
                    "status, submitted_data) VALUES "
                    "(:aid, :ta, :cy, :ap, :pid, 'ADM-18-1', 'approved', '{}'::jsonb)"
                ),
                {
                    "aid": adm_app_id,
                    "ta": tenant_a,
                    "cy": adm_cyc_id,
                    "ap": adm_ap_id,
                    "pid": prog_cs,
                },
            )
            await s.execute(
                text(
                    "INSERT INTO students "
                    "(id, tenant_id, student_number, admission_application_id, "
                    "applicant_id, status, enrolled_at) VALUES "
                    "(:sid, :ta, 'STU-2026-000018', :aid, :ap, 'enrolled', :now)"
                ),
                {"sid": stu_id, "ta": tenant_a, "aid": adm_app_id, "ap": adm_ap_id, "now": now},
            )
            await s.execute(
                text(
                    "INSERT INTO course_registrations "
                    "(id, tenant_id, student_id, offering_id, section_id, status, registered_at) "
                    "VALUES (:rg, :ta, :sid, :oid, :sec, 'registered', :now)"
                ),
                {
                    "rg": uuid.uuid4(),
                    "ta": tenant_a,
                    "sid": stu_id,
                    "oid": off_id,
                    "sec": sec_id,
                    "now": now,
                },
            )

        await _bootstrap_session(
            mig_db,
            user_id=ctrl_id,
            tenant_id=tenant_a,
            membership_id=ctrl_mem,
            session_token="tok18-ctrl",
            csrf_token="csrf18-ctrl",
        )
        await _bootstrap_session(
            mig_db,
            user_id=fac_id,
            tenant_id=tenant_a,
            membership_id=fac_mem,
            session_token="tok18-fac",
            csrf_token="csrf18-fac",
        )

        async with (
            _auth_client(app, session_token="tok18-ctrl", csrf_token="csrf18-ctrl") as c_ctrl,
            _auth_client(app, session_token="tok18-fac", csrf_token="csrf18-fac") as c_fac,
        ):
            cyc_resp = await c_ctrl.post(
                "/api/v1/examinations/cycles",
                json={
                    "academic_year_id": str(year_a),
                    "academic_term_id": str(term_a),
                    "name": "Decimal Cycle 18",
                    "code": "DEC-18",
                    "exam_type": "end_term",
                    "start_date": "2026-12-01",
                    "end_date": "2026-12-20",
                    "allow_self_approval": False,
                    "grading_scale": {
                        "bands": [
                            {"grade": "A", "min_percentage": 80, "max_percentage": 100},
                            {"grade": "B", "min_percentage": 60, "max_percentage": 79.99},
                            {"grade": "P", "min_percentage": 40, "max_percentage": 59.99},
                            {"grade": "F", "min_percentage": 0, "max_percentage": 39.99},
                        ]
                    },
                },
            )
            assert cyc_resp.status_code == 201, cyc_resp.text
            cyc_id = cyc_resp.json()["id"]
            assert (
                await c_ctrl.post(
                    f"/api/v1/examinations/cycles/{cyc_id}/transition",
                    json={"target_status": "open"},
                )
            ).status_code == 200

            ex_resp = await c_ctrl.post(
                "/api/v1/examinations",
                json={
                    "cycle_id": cyc_id,
                    "course_section_id": str(sec_id),
                    "code": "CS450-E18",
                    "title": "Database Decimal Exam",
                    "category": "written",
                    "max_marks": 100,
                    "passing_marks": 40,
                    "duration_minutes": 180,
                    "primary_examiner_user_id": str(fac_id),
                    "components": [
                        {
                            "code": "TH",
                            "name": "Theory",
                            "component_type": "theory",
                            "max_marks": 100,
                            "passing_marks": 40,
                            "display_order": 1,
                        }
                    ],
                },
            )
            assert ex_resp.status_code == 201, ex_resp.text
            ex_id = ex_resp.json()["id"]
            comp_id = ex_resp.json()["components"][0]["id"]
            assert (
                await c_ctrl.post(
                    f"/api/v1/examinations/{ex_id}/transition",
                    json={"target_status": "active"},
                )
            ).status_code == 200
            ev_resp = await c_ctrl.post(
                f"/api/v1/examinations/{ex_id}/candidates/evaluate",
                json={"default_eligible_if_registered": True},
            )
            assert ev_resp.status_code == 200
            cand_id = ev_resp.json()["items"][0]["id"]

            assert (
                await c_fac.put(
                    f"/api/v1/examinations/{ex_id}/marks",
                    json={
                        "submit_for_verification": True,
                        "entries": [
                            {
                                "candidate_id": cand_id,
                                "component_id": comp_id,
                                "attendance_status": "present",
                                "marks_obtained": "34.25",
                            }
                        ],
                    },
                )
            ).status_code == 200
            assert (
                await c_ctrl.post(f"/api/v1/examinations/{ex_id}/marks/verify", json={})
            ).status_code == 200
            calc = await c_ctrl.post(f"/api/v1/examinations/{ex_id}/results/calculate", json={})
            assert calc.status_code == 200
            res_id = calc.json()["items"][0]["id"]
            assert (
                await c_ctrl.post(f"/api/v1/examinations/{ex_id}/results/approve", json={})
            ).status_code == 200
            assert (
                await c_ctrl.post(f"/api/v1/examinations/{ex_id}/results/publish", json={})
            ).status_code == 200

            # Perform legitimate decimal correction (34.25 -> 67.75) via API
            corr = await c_ctrl.post(
                f"/api/v1/examinations/results/{res_id}/correct",
                json={
                    "total_marks_obtained": "67.75",
                    "reason": "Decimal re-evaluation adjustment",
                },
            )
            assert corr.status_code == 200, corr.text
            corr_body = corr.json()
            assert Decimal(corr_body["total_marks_obtained"]) == Decimal("67.75")
            assert Decimal(corr_body["percentage"]) == Decimal("67.75")
            assert corr_body["grade"] == "B"
            assert corr_body["result_status"] == "pass"

        # Verify audit event captured decimal snapshots + valid xid8 transaction ID
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="exam-0018", source="test")
        ) as s_chk:
            ev_row = (
                await s_chk.execute(
                    text(
                        "SELECT created_txid, previous_value_json, new_value_json "
                        "FROM examination_audit_events "
                        "WHERE result_id = :rid AND action = 'result_corrected_post_publication'"
                    ),
                    {"rid": res_id},
                )
            ).one()
            assert isinstance(ev_row.created_txid, int) and ev_row.created_txid > 0
            assert ev_row.previous_value_json == {
                "total_marks_obtained": "34.25",
                "percentage": "34.25",
                "grade": "F",
                "result_status": "fail",
            }
            assert ev_row.new_value_json == {
                "total_marks_obtained": "67.75",
                "percentage": "67.75",
                "grade": "B",
                "result_status": "pass",
            }

        # Verify malformed/excess-precision audit snapshots and stale audit reuse stay rejected
        for bad_new_marks_json in ('"72.500"', '"72.50abc"', '"-72.50"', '"72.51"'):
            with pytest.raises(DBAPIError, match="EXAM_RESULT_AUDIT_REQUIRED"):
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="exam-0018", source="test")
                ) as s_bad:
                    await s_bad.execute(
                        text(
                            "UPDATE examination_results SET "
                            "total_marks_obtained = 72.50, percentage = 72.50, "
                            "last_corrected_at = clock_timestamp(), "
                            "last_corrected_by_user_id = :actor, "
                            "last_correction_reason = 'Malformed decimal snapshot test' "
                            "WHERE id = :rid"
                        ),
                        {"actor": ctrl_id, "rid": res_id},
                    )
                    await s_bad.execute(
                        text(
                            "INSERT INTO examination_audit_events "
                            "(id, tenant_id, examination_id, result_id, actor_user_id, action, "
                            "previous_value_json, new_value_json, reason) VALUES "
                            "(:evid, :ta, :eid, :rid, :actor, "
                            "'result_corrected_post_publication', "
                            "CAST(:prev_j AS jsonb), "
                            "jsonb_build_object("
                            "'total_marks_obtained', CAST(:bad_val AS jsonb), "
                            "'percentage', '72.50', "
                            "'grade', 'B', "
                            "'result_status', 'pass'"
                            "), 'Malformed decimal snapshot test')"
                        ),
                        {
                            "evid": uuid.uuid4(),
                            "ta": tenant_a,
                            "eid": ex_id,
                            "rid": res_id,
                            "actor": ctrl_id,
                            "prev_j": json.dumps(
                                {
                                    "total_marks_obtained": "67.75",
                                    "percentage": "67.75",
                                    "grade": "B",
                                    "result_status": "pass",
                                }
                            ),
                            "bad_val": bad_new_marks_json,
                        },
                    )

        # Confirm result remains unchanged at 67.75 after rejected direct SQL attempts
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="exam-0018", source="test")
        ) as s_final_chk:
            persisted = (
                await s_final_chk.execute(
                    text("SELECT total_marks_obtained FROM examination_results WHERE id = :rid"),
                    {"rid": res_id},
                )
            ).scalar_one()
            assert Decimal(str(persisted)) == Decimal("67.75")
    finally:
        await app_db.dispose()
        await mig_db.dispose()

async def test_examination_transition_cannot_bypass_marks_approval_or_publication() -> None:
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
            DB_POOL_SIZE=6,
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
            DB_POOL_SIZE=6,
            DB_MAX_OVERFLOW=4,
            DB_STATEMENT_CACHE_SIZE=0,
        )
    )

    try:
        await verify_disposable_connection_pair(mig_db, app_db)
        _run_alembic(migration_url, "upgrade", "head")

        async with mig_db.unscoped_session() as s_trunc:
            await s_trunc.execute(
                text(
                    "TRUNCATE TABLE examination_audit_events, examination_results, "
                    "examination_marks, examination_seating, examination_candidates, "
                    "examination_sessions, examination_assessment_components, examinations, "
                    "examination_cycles, course_registrations, course_sections, "
                    "course_offerings, courses, program_curricula, programs, "
                    "academic_terms, academic_years, student_academic_associations, students, "
                    "student_number_counters, application_status_history, applications, "
                    "applicants, admission_cycle_programs, admission_cycles, "
                    "authz_audit_events, membership_role_assignments, membership_invitations, "
                    "institutional_memberships, departments, platform_role_assignments, "
                    "auth_audit_events, user_sessions, user_credentials, users, "
                    "tenant_settings, tenant_profiles, tenants CASCADE;"
                )
            )
            roles = {
                str(k): v
                for k, v in (await s_trunc.execute(text("SELECT key, id FROM roles"))).all()
            }
            tenant_a = uuid.uuid4()
            dept_cs = uuid.uuid4()
            ctrl_id, hod_id, fac_id, stu_user_id = (
                uuid.uuid4(),
                uuid.uuid4(),
                uuid.uuid4(),
                uuid.uuid4(),
            )
            ctrl_mem, hod_mem, fac_mem, stu_mem = (
                uuid.uuid4(),
                uuid.uuid4(),
                uuid.uuid4(),
                uuid.uuid4(),
            )
            await s_trunc.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) "
                    "VALUES (:ta, 'Exam Guard Univ', 'exam-guard', 'IN', 'active')"
                ),
                {"ta": tenant_a},
            )
            for uid, em, fn in (
                (ctrl_id, "ctrl.guard@exam.edu", "Controller Guard"),
                (hod_id, "hod.guard@exam.edu", "HOD Guard"),
                (fac_id, "fac.guard@exam.edu", "Faculty Guard"),
                (stu_user_id, "stu.guard@exam.edu", "Student Guard"),
            ):
                await s_trunc.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:uid, :em, :fn, 'active', true)"
                    ),
                    {"uid": uid, "em": em, "fn": fn},
                )

        year_a, term_a, prog_cs = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        course_id, off_id, sec_id, sec2_id = (
            uuid.uuid4(),
            uuid.uuid4(),
            uuid.uuid4(),
            uuid.uuid4(),
        )
        stu_id = uuid.uuid4()
        now = datetime.now(UTC)

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="exam-guard", source="test")
        ) as s:
            await s.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) "
                    "VALUES (:dcs, :ta, 'CS', 'Computer Science', 'active')"
                ),
                {"dcs": dept_cs, "ta": tenant_a},
            )
            for mid, uid, rk, stype, scid in (
                (ctrl_mem, ctrl_id, "exam_controller", "INSTITUTION", None),
                (hod_mem, hod_id, "department_head", "DEPARTMENT", dept_cs),
                (fac_mem, fac_id, "faculty", "DEPARTMENT", dept_cs),
                (stu_mem, stu_user_id, "student", "SELF", stu_user_id),
            ):
                await s.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :ta, :uid, 'active', :now, :now)"
                    ),
                    {"mid": mid, "ta": tenant_a, "uid": uid, "now": now},
                )
                await s.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:rid, :ta, :mid, :role_id, :stype, :scid)"
                    ),
                    {
                        "rid": uuid.uuid4(),
                        "ta": tenant_a,
                        "mid": mid,
                        "role_id": roles[rk],
                        "stype": stype,
                        "scid": scid,
                    },
                )
            await s.execute(
                text(
                    "INSERT INTO academic_years "
                    "(id, tenant_id, name, code, start_date, end_date, status) "
                    "VALUES (:yid, :ta, 'AY 2027', 'AY27', '2027-01-01', '2027-12-31', 'active')"
                ),
                {"yid": year_a, "ta": tenant_a},
            )
            await s.execute(
                text(
                    "INSERT INTO academic_terms "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, status) "
                    "VALUES "
                    "(:tid, :ta, :yid, 'Fall 2027', 'F27', '2027-08-01', '2027-12-31', 'active')"
                ),
                {"tid": term_a, "ta": tenant_a, "yid": year_a},
            )
            await s.execute(
                text(
                    "INSERT INTO programs "
                    "(id, tenant_id, department_id, name, code, degree_type, "
                    "duration_semesters, status) "
                    "VALUES (:pid, :ta, :dcs, 'B.Tech CS', 'BTCS', 'undergraduate', 8, 'active')"
                ),
                {"pid": prog_cs, "ta": tenant_a, "dcs": dept_cs},
            )
            await s.execute(
                text(
                    "INSERT INTO courses "
                    "(id, tenant_id, department_id, code, title, credits, course_type, status) "
                    "VALUES "
                    "(:cid, :ta, :dcs, 'CS460', 'Distributed Systems', 4.0, 'core', 'active')"
                ),
                {"cid": course_id, "ta": tenant_a, "dcs": dept_cs},
            )
            await s.execute(
                text(
                    "INSERT INTO course_offerings "
                    "(id, tenant_id, course_id, department_id, academic_year_id, "
                    "academic_term_id, program_id, status) "
                    "VALUES (:oid, :ta, :cid, :dcs, :yid, :tid, :pid, 'open')"
                ),
                {
                    "oid": off_id,
                    "ta": tenant_a,
                    "cid": course_id,
                    "dcs": dept_cs,
                    "yid": year_a,
                    "tid": term_a,
                    "pid": prog_cs,
                },
            )
            for sid, scode in ((sec_id, "SEC-G1"), (sec2_id, "SEC-G2")):
                await s.execute(
                    text(
                        "INSERT INTO course_sections "
                        "(id, tenant_id, offering_id, section_code, section_name, max_capacity, "
                        "current_enrollment, status) "
                        "VALUES (:sid, :ta, :oid, :sc, :sn, 30, 1, 'open')"
                    ),
                    {"sid": sid, "ta": tenant_a, "oid": off_id, "sc": scode, "sn": scode},
                )
            adm_cyc_id, adm_ap_id, adm_app_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO admission_cycles "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                    "application_open_date, application_close_date, status, form_schema, "
                    "application_seq) VALUES "
                    "(:cy, :ta, :yid, 'Adm Guard', 'ADMG', '2027-01-01', '2027-07-31', "
                    "'2027-01-01', '2027-07-31', 'closed', '{\"fields\": []}'::jsonb, 1)"
                ),
                {"cy": adm_cyc_id, "ta": tenant_a, "yid": year_a},
            )
            await s.execute(
                text(
                    "INSERT INTO admission_cycle_programs "
                    "(id, tenant_id, cycle_id, program_id, intake_capacity) "
                    "VALUES (:id, :ta, :cy, :pid, 100)"
                ),
                {"id": uuid.uuid4(), "ta": tenant_a, "cy": adm_cyc_id, "pid": prog_cs},
            )
            await s.execute(
                text(
                    "INSERT INTO applicants "
                    "(id, tenant_id, full_name, normalized_email, status) "
                    "VALUES (:ap, :ta, 'Student Guard', 'stu.guard@exam.edu', 'active')"
                ),
                {"ap": adm_ap_id, "ta": tenant_a},
            )
            await s.execute(
                text(
                    "INSERT INTO applications "
                    "(id, tenant_id, cycle_id, applicant_id, program_id, application_number, "
                    "status, submitted_data) VALUES "
                    "(:aid, :ta, :cy, :ap, :pid, 'ADM-G-1', 'approved', '{}'::jsonb)"
                ),
                {
                    "aid": adm_app_id,
                    "ta": tenant_a,
                    "cy": adm_cyc_id,
                    "ap": adm_ap_id,
                    "pid": prog_cs,
                },
            )
            await s.execute(
                text(
                    "INSERT INTO students "
                    "(id, tenant_id, student_number, admission_application_id, applicant_id, "
                    "user_id, status, enrolled_at) VALUES "
                    "(:sid, :ta, 'STU-2027-000099', :aid, :ap, :uid, 'enrolled', :now)"
                ),
                {
                    "sid": stu_id,
                    "ta": tenant_a,
                    "aid": adm_app_id,
                    "ap": adm_ap_id,
                    "uid": stu_user_id,
                    "now": now,
                },
            )
            await s.execute(
                text(
                    "INSERT INTO course_registrations "
                    "(id, tenant_id, student_id, offering_id, section_id, status, registered_at) "
                    "VALUES (:rg, :ta, :sid, :oid, :sec, 'registered', :now)"
                ),
                {
                    "rg": uuid.uuid4(),
                    "ta": tenant_a,
                    "sid": stu_id,
                    "oid": off_id,
                    "sec": sec_id,
                    "now": now,
                },
            )

        for uid, s_tok, c_tok, mem_id in (
            (ctrl_id, "tg-ctrl", "cg-ctrl", ctrl_mem),
            (hod_id, "tg-hod", "cg-hod", hod_mem),
            (fac_id, "tg-fac", "cg-fac", fac_mem),
            (stu_user_id, "tg-stu", "cg-stu", stu_mem),
        ):
            await _bootstrap_session(
                mig_db,
                user_id=uid,
                tenant_id=tenant_a,
                membership_id=mem_id,
                session_token=s_tok,
                csrf_token=c_tok,
            )

        async with (
            app.router.lifespan_context(app),
            _auth_client(app, session_token="tg-ctrl", csrf_token="cg-ctrl") as c_ctrl,
            _auth_client(app, session_token="tg-hod", csrf_token="cg-hod") as c_hod,
            _auth_client(app, session_token="tg-fac", csrf_token="cg-fac") as c_fac,
            _auth_client(app, session_token="tg-stu", csrf_token="cg-stu") as c_stu,
        ):
            cyc_resp = await c_ctrl.post(
                "/api/v1/examinations/cycles",
                json={
                    "academic_year_id": str(year_a),
                    "academic_term_id": str(term_a),
                    "name": "Guard Cycle 27",
                    "code": "GRD-27",
                    "exam_type": "end_term",
                    "start_date": "2027-12-01",
                    "end_date": "2027-12-20",
                    "allow_self_approval": False,
                },
            )
            assert cyc_resp.status_code == 201, cyc_resp.text
            cyc_id = cyc_resp.json()["id"]
            assert (
                await c_ctrl.post(
                    f"/api/v1/examinations/cycles/{cyc_id}/transition",
                    json={"target_status": "open"},
                )
            ).status_code == 200

            ex_resp = await c_ctrl.post(
                "/api/v1/examinations",
                json={
                    "cycle_id": cyc_id,
                    "course_section_id": str(sec_id),
                    "code": "CS460-END",
                    "title": "Distributed Systems Final",
                    "category": "written",
                    "max_marks": 100,
                    "passing_marks": 40,
                    "duration_minutes": 180,
                    "primary_examiner_user_id": str(fac_id),
                    "components": [
                        {
                            "code": "TH",
                            "name": "Theory",
                            "component_type": "theory",
                            "max_marks": 100,
                            "passing_marks": 40,
                            "display_order": 1,
                        }
                    ],
                },
            )
            assert ex_resp.status_code == 201, ex_resp.text
            ex_id = ex_resp.json()["id"]
            comp_id = ex_resp.json()["components"][0]["id"]

            # Valid operational transitions: draft -> scheduled -> active -> marks_entry
            assert (
                await c_ctrl.post(
                    f"/api/v1/examinations/{ex_id}/transition",
                    json={"target_status": "scheduled"},
                )
            ).status_code == 200
            assert (
                await c_ctrl.post(
                    f"/api/v1/examinations/{ex_id}/transition",
                    json={"target_status": "active"},
                )
            ).status_code == 200
            assert (
                await c_ctrl.post(
                    f"/api/v1/examinations/{ex_id}/transition",
                    json={"target_status": "marks_entry"},
                )
            ).status_code == 200

            # Generic transition cannot bypass marks verification
            bypass_ver = await c_ctrl.post(
                f"/api/v1/examinations/{ex_id}/transition",
                json={"target_status": "verified"},
            )
            assert bypass_ver.status_code == 409
            assert bypass_ver.json()["code"] == "EXAM_VERIFICATION_WORKFLOW_REQUIRED"
            ex_check = await c_ctrl.get(f"/api/v1/examinations/{ex_id}")
            assert ex_check.json()["status"] == "marks_entry"

            # Evaluate candidates -> enter marks -> verify marks cleanly
            cand_id = (
                await c_ctrl.post(
                    f"/api/v1/examinations/{ex_id}/candidates/evaluate",
                    json={"default_eligible_if_registered": True},
                )
            ).json()["items"][0]["id"]
            assert (
                await c_fac.put(
                    f"/api/v1/examinations/{ex_id}/marks",
                    json={
                        "submit_for_verification": True,
                        "entries": [
                            {
                                "candidate_id": cand_id,
                                "component_id": comp_id,
                                "attendance_status": "present",
                                "marks_obtained": "78.00",
                            }
                        ],
                    },
                )
            ).status_code == 200
            assert (
                await c_ctrl.post(f"/api/v1/examinations/{ex_id}/marks/verify", json={})
            ).status_code == 200
            ver_check = await c_ctrl.get(f"/api/v1/examinations/{ex_id}")
            assert ver_check.json()["status"] == "verified"

            # Unauthorized faculty denied 403; controller/HOD blocked 409 bypassing /results/approve
            assert (
                await c_fac.post(
                    f"/api/v1/examinations/{ex_id}/transition",
                    json={"target_status": "approved"},
                )
            ).status_code == 403
            bypass_app = await c_ctrl.post(
                f"/api/v1/examinations/{ex_id}/transition",
                json={"target_status": "approved"},
            )
            assert bypass_app.status_code == 409
            assert bypass_app.json()["code"] == "EXAM_APPROVAL_WORKFLOW_REQUIRED"

            # Calculate & approve via authoritative workflow (HOD approves marks entered by faculty)
            assert (
                await c_ctrl.post(f"/api/v1/examinations/{ex_id}/results/calculate", json={})
            ).status_code == 200
            # Even after results are calculated, generic /transition to 'approved' is forbidden
            assert (
                await c_hod.post(
                    f"/api/v1/examinations/{ex_id}/transition",
                    json={"target_status": "approved"},
                )
            ).status_code == 409

            app_resp = await c_hod.post(
                f"/api/v1/examinations/{ex_id}/results/approve",
                json={"notes": "Approved by CS HOD"},
            )
            assert app_resp.status_code == 200, app_resp.text
            app_check = await c_ctrl.get(f"/api/v1/examinations/{ex_id}")
            assert app_check.json()["status"] == "approved"

            # Generic transition cannot bypass /results/publish
            assert (
                await c_hod.post(
                    f"/api/v1/examinations/{ex_id}/transition",
                    json={"target_status": "published"},
                )
            ).status_code == 403
            bypass_pub = await c_ctrl.post(
                f"/api/v1/examinations/{ex_id}/transition",
                json={"target_status": "published"},
            )
            assert bypass_pub.status_code == 409
            assert bypass_pub.json()["code"] == "EXAM_PUBLICATION_WORKFLOW_REQUIRED"
            assert (await c_stu.get("/api/v1/examinations/my/results")).json()["total"] == 0

            # Authoritative publish succeeds -> student sees result -> valid archive succeeds
            pub_resp = await c_ctrl.post(
                f"/api/v1/examinations/{ex_id}/results/publish",
                json={"notes": "Official result publication"},
            )
            assert pub_resp.status_code == 200, pub_resp.text
            pub_check = await c_ctrl.get(f"/api/v1/examinations/{ex_id}")
            assert pub_check.json()["status"] == "published"
            assert (await c_stu.get("/api/v1/examinations/my/results")).json()["total"] == 1

            arch_resp = await c_ctrl.post(
                f"/api/v1/examinations/{ex_id}/transition",
                json={"target_status": "archived"},
            )
            assert arch_resp.status_code == 200
            assert arch_resp.json()["status"] == "archived"

            # Concurrent operational transitions serialize cleanly: 1 wins (200), 1 conflicts (409)
            ex2_resp = await c_ctrl.post(
                "/api/v1/examinations",
                json={
                    "cycle_id": cyc_id,
                    "course_section_id": str(sec2_id),
                    "code": "CS460-LAB",
                    "title": "Distributed Systems Lab",
                    "category": "practical",
                    "max_marks": 50,
                    "passing_marks": 20,
                    "duration_minutes": 120,
                    "components": [
                        {
                            "code": "PR",
                            "name": "Practical",
                            "component_type": "practical",
                            "max_marks": 50,
                            "passing_marks": 20,
                            "display_order": 1,
                        }
                    ],
                },
            )
            assert ex2_resp.status_code == 201
            ex2_id = ex2_resp.json()["id"]
            r1, r2 = await asyncio.gather(
                c_ctrl.post(
                    f"/api/v1/examinations/{ex2_id}/transition",
                    json={"target_status": "scheduled"},
                ),
                c_ctrl.post(
                    f"/api/v1/examinations/{ex2_id}/transition",
                    json={"target_status": "archived"},
                ),
            )
            assert sorted((r1.status_code, r2.status_code)) == [200, 409]
    finally:
        await app_db.dispose()
        await mig_db.dispose()
