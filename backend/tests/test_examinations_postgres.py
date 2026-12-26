import asyncio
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
                await fac_b_client.get(
                    f"/api/v1/examinations/sessions?examination_id={exam_id}"
                )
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

        # 14. Verify Alembic downgrade 20261226_0015 -> 20261226_0014 -> head roundtrip
        _run_alembic(migration_url, "downgrade", "20261226_0014")
        _run_alembic(migration_url, "upgrade", "head")
    finally:
        await app_db.dispose()
        await mig_db.dispose()
