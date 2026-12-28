"""Live PostgreSQL verification suite for CAMPUSOS-019 (Placement & Career Management)."""

import asyncio
import os
import subprocess
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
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
TEST_SECRET = "campusos-test-placement-secret-key-minimum-32bytes"

PLACEMENT_TABLES = (
    "placement_counters",
    "placement_employers",
    "placement_employer_contacts",
    "placement_opportunities",
    "placement_drives",
    "placement_drive_opportunities",
    "placement_applications",
    "placement_application_status_history",
    "placement_interview_stages",
    "placement_interviews",
    "placement_offers",
    "placement_outcomes",
    "placement_audit_events",
)


def _require_live_postgres_settings() -> tuple[str, str]:
    runtime_url = os.environ.get("TEST_DATABASE_URL")
    migration_url = os.environ.get("TEST_MIGRATION_DATABASE_URL")
    if not runtime_url or not migration_url:
        pytest.fail(
            "Live PostgreSQL Placement tests require "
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
                "placement_audit_events, placement_outcomes, placement_offers, "
                "placement_interviews, placement_interview_stages, "
                "placement_application_status_history, placement_applications, "
                "placement_drive_opportunities, placement_drives, placement_opportunities, "
                "placement_employer_contacts, placement_employers, placement_counters, "
                "examination_audit_events, examination_results, examination_marks, "
                "examination_seating, examination_candidates, examination_sessions, "
                "examination_assessment_components, examinations, examination_cycles, "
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


@asynccontextmanager
async def _login(app: object, *, email: str, password: str, tenant_id: UUID | None = None):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:  # type: ignore[arg-type]
        r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        csrf = r.cookies.get("campusos_csrf")
        if csrf:
            client.headers["X-CSRF-Token"] = csrf
        if tenant_id is not None:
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
        yield client


@pytest.mark.asyncio
async def test_placement_rls_grants_lifecycle_eligibility_privacy_concurrency_and_migrations() -> (
    None
):
    runtime_url, migration_url = _require_live_postgres_settings()
    _run_alembic(migration_url, "upgrade", "head")

    app_settings = Settings(
        APP_ENV="test",
        TEST_DATABASE_URL=runtime_url,
        TEST_MIGRATION_DATABASE_URL=migration_url,
        SESSION_SECRET=TEST_SECRET,
        SESSION_COOKIE_SECURE=False,
        DB_POOL_SIZE=12,
        DB_MAX_OVERFLOW=4,
        DB_STATEMENT_CACHE_SIZE=0,
    )
    app_db = DatabaseManager(app_settings)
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
        # 0. Mandatory disposable database identity verification
        await verify_disposable_connection_pair(
            mig_db,
            app_db,
            migration_label="TEST_MIGRATION_DATABASE_URL",
            runtime_label="TEST_DATABASE_URL",
        )
        await _truncate_all(mig_db)

        # 1. Verify RLS ENABLE/FORCE, NOBYPASSRLS, and least-privilege grants
        async with mig_db.unscoped_session() as sm:
            rls_rows = (
                await sm.execute(
                    text(
                        "SELECT relname, relrowsecurity, relforcerowsecurity "
                        "FROM pg_class WHERE relname = ANY(:tbls)"
                    ),
                    {"tbls": list(PLACEMENT_TABLES)},
                )
            ).all()
            assert len(rls_rows) == len(PLACEMENT_TABLES)
            for name, rls_on, rls_forced in rls_rows:
                assert rls_on is True, f"{name} missing ENABLE ROW LEVEL SECURITY"
                assert rls_forced is True, f"{name} missing FORCE ROW LEVEL SECURITY"

            app_role = (
                await sm.execute(
                    text(
                        "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'campusos_app'"
                    )
                )
            ).one()
            assert app_role == (False, False)

            del_privs = (
                await sm.execute(
                    text(
                        "SELECT table_name, privilege_type "
                        "FROM information_schema.table_privileges "
                        "WHERE grantee = 'campusos_app' AND table_name = ANY(:tbls) "
                        "AND privilege_type IN ('DELETE', 'TRUNCATE', 'UPDATE')"
                    ),
                    {"tbls": list(PLACEMENT_TABLES)},
                )
            ).all()
            assert all(priv != "DELETE" and priv != "TRUNCATE" for _, priv in del_privs)
            upd_tbls = {tbl for tbl, priv in del_privs if priv == "UPDATE"}
            assert "placement_application_status_history" not in upd_tbls
            assert "placement_audit_events" not in upd_tbls

        # Seed two isolated tenants + departments + programs + users + CS & ME students
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        dept_cs = uuid.uuid4()
        dept_me = uuid.uuid4()
        dept_b = uuid.uuid4()
        prog_cs = uuid.uuid4()
        prog_me = uuid.uuid4()
        year_a = uuid.uuid4()

        plc_uid = uuid.uuid4()
        hod_cs_uid = uuid.uuid4()
        hr_uid = uuid.uuid4()
        stu_cs1_uid = uuid.uuid4()
        stu_cs2_uid = uuid.uuid4()
        stu_me_uid = uuid.uuid4()
        plc_b_uid = uuid.uuid4()

        stu_cs1_id = uuid.uuid4()
        stu_cs2_id = uuid.uuid4()
        stu_me_id = uuid.uuid4()

        now = datetime.now(UTC)
        pw_hash = Argon2PasswordService().hash_password("CampusOSPlc2026!")

        async with mig_db.unscoped_session() as s:
            await s.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'Alpha Univ', 'alpha-plc', 'IN', 'active'), "
                    "(:tb, 'Beta Univ', 'beta-plc', 'IN', 'active')"
                ),
                {"ta": tenant_a, "tb": tenant_b},
            )
            for uid, em, fn in (
                (plc_uid, "placement@alpha.edu", "Placement Officer Alpha"),
                (hod_cs_uid, "hod.cs@alpha.edu", "CS HOD Alpha"),
                (hr_uid, "hr@alpha.edu", "HR Officer Alpha"),
                (stu_cs1_uid, "cs1@alpha.edu", "Aarav CS"),
                (stu_cs2_uid, "cs2@alpha.edu", "Diya CS"),
                (stu_me_uid, "me1@alpha.edu", "Rohan ME"),
                (plc_b_uid, "placement@beta.edu", "Placement Officer Beta"),
            ):
                await s.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:id, :em, :fn, 'active', true)"
                    ),
                    {"id": uid, "em": em, "fn": fn},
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

        ctx_a = TenantContext(tenant_id=tenant_a, tenant_slug="alpha-plc", source="test")
        ctx_b = TenantContext(tenant_id=tenant_b, tenant_slug="beta-plc", source="test")

        async with app_db.tenant_session(ctx_a) as sa:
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
                    "INSERT INTO programs (id, tenant_id, department_id, name, code, "
                    "degree_type, duration_semesters, status) VALUES "
                    "(:pcs, :ta, :dcs, 'BTech CS', 'BTCSE', 'undergraduate', 8, 'active'), "
                    "(:pme, :ta, :dme, 'BTech ME', 'BTME', 'undergraduate', 8, 'active')"
                ),
                {"pcs": prog_cs, "pme": prog_me, "ta": tenant_a, "dcs": dept_cs, "dme": dept_me},
            )
            await sa.execute(
                text(
                    "INSERT INTO academic_years (id, tenant_id, name, code, start_date, "
                    "end_date, status) VALUES "
                    "(:y, :ta, 'AY 2026-27', 'AY26', '2026-07-01', '2027-06-30', 'active')"
                ),
                {"y": year_a, "ta": tenant_a},
            )

            for uid, rk, stype, scid in (
                (plc_uid, "placement_staff", "INSTITUTION", None),
                (hod_cs_uid, "department_head", "DEPARTMENT", dept_cs),
                (hr_uid, "hr_staff", "INSTITUTION", None),
                (stu_cs1_uid, "student", "SELF", stu_cs1_uid),
                (stu_cs2_uid, "student", "SELF", stu_cs2_uid),
                (stu_me_uid, "student", "SELF", stu_me_uid),
            ):
                mid = uuid.uuid4()
                await sa.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :ta, :uid, 'active', :now, :now)"
                    ),
                    {"mid": mid, "ta": tenant_a, "uid": uid, "now": now},
                )
                await sa.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:aid, :ta, :mid, :rid, :st, :sid)"
                    ),
                    {
                        "aid": uuid.uuid4(),
                        "ta": tenant_a,
                        "mid": mid,
                        "rid": roles[rk],
                        "st": stype,
                        "sid": scid,
                    },
                )

            # Seed admission cycle/applicants/applications -> SIS students cleanly
            cyc_id = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO admission_cycles (id, tenant_id, name, code, academic_year_id, "
                    "start_date, end_date, application_open_date, application_close_date, status) "
                    "VALUES (:cid, :ta, 'Intake 2026', 'INT26', :y, "
                    "'2026-01-01', '2026-12-31', '2026-01-01', '2026-12-31', 'open')"
                ),
                {"cid": cyc_id, "ta": tenant_a, "y": year_a},
            )
            for pid in (prog_cs, prog_me):
                await sa.execute(
                    text(
                        "INSERT INTO admission_cycle_programs "
                        "(id, tenant_id, cycle_id, program_id) "
                        "VALUES (:id, :ta, :cid, :pid)"
                    ),
                    {"id": uuid.uuid4(), "ta": tenant_a, "cid": cyc_id, "pid": pid},
                )
            for idx, (sid, uid, fname, sno, did, pid) in enumerate(
                [
                    (stu_cs1_id, stu_cs1_uid, "Aarav CS", "STU-2026-000001", dept_cs, prog_cs),
                    (stu_cs2_id, stu_cs2_uid, "Diya CS", "STU-2026-000002", dept_cs, prog_cs),
                    (stu_me_id, stu_me_uid, "Rohan ME", "STU-2026-000003", dept_me, prog_me),
                ],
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
                    {"id": aplt_id, "ta": tenant_a, "fn": fname, "em": f"aplt{idx}@alpha.edu"},
                )
                await sa.execute(
                    text(
                        "INSERT INTO applications (id, tenant_id, application_number, cycle_id, "
                        "applicant_id, program_id, status) VALUES "
                        "(:id, :ta, :ano, :cid, :aplt, :pid, 'approved')"
                    ),
                    {
                        "id": appl_id,
                        "ta": tenant_a,
                        "ano": f"ADM-2026-00000{idx}",
                        "cid": cyc_id,
                        "aplt": aplt_id,
                        "pid": pid,
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO students (id, tenant_id, student_number, "
                        "admission_application_id, applicant_id, user_id, preferred_name, "
                        "status, enrolled_at) VALUES "
                        "(:sid, :ta, :sno, :appl, :aplt, :uid, :fn, 'enrolled', :now)"
                    ),
                    {
                        "sid": sid,
                        "ta": tenant_a,
                        "sno": sno,
                        "appl": appl_id,
                        "aplt": aplt_id,
                        "uid": uid,
                        "fn": fname,
                        "now": now,
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO student_academic_associations (id, tenant_id, student_id, "
                        "department_id, program_id, academic_year_id, cohort_label, "
                        "academic_status, is_primary, effective_from) VALUES "
                        "(:id, :ta, :sid, :did, :pid, :y, "
                        "'2026-2030', 'active', true, '2026-07-01')"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ta": tenant_a,
                        "sid": sid,
                        "did": did,
                        "pid": pid,
                        "y": year_a,
                    },
                )

        async with app_db.tenant_session(ctx_b) as sb:
            await sb.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:db, :tb, 'GEN', 'General Studies', 'active')"
                ),
                {"db": dept_b, "tb": tenant_b},
            )
            mid_b = uuid.uuid4()
            await sb.execute(
                text(
                    "INSERT INTO institutional_memberships "
                    "(id, tenant_id, user_id, status, starts_at, approved_at) "
                    "VALUES (:mid, :tb, :uid, 'active', :now, :now)"
                ),
                {"mid": mid_b, "tb": tenant_b, "uid": plc_b_uid, "now": now},
            )
            await sb.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                    "VALUES (:aid, :tb, :mid, :rid, 'INSTITUTION', NULL)"
                ),
                {
                    "aid": uuid.uuid4(),
                    "tb": tenant_b,
                    "mid": mid_b,
                    "rid": roles["placement_staff"],
                },
            )

        app = create_app(app_settings)
        app.state.db_manager = app_db

        async with (
            _login(
                app, email="placement@alpha.edu", password="CampusOSPlc2026!", tenant_id=tenant_a
            ) as plc_c,
            _login(
                app, email="hod.cs@alpha.edu", password="CampusOSPlc2026!", tenant_id=tenant_a
            ) as hod_c,
            _login(
                app, email="hr@alpha.edu", password="CampusOSPlc2026!", tenant_id=tenant_a
            ) as hr_c,
            _login(
                app, email="cs1@alpha.edu", password="CampusOSPlc2026!", tenant_id=tenant_a
            ) as cs1_c,
            _login(
                app, email="cs2@alpha.edu", password="CampusOSPlc2026!", tenant_id=tenant_a
            ) as cs2_c,
            _login(
                app, email="me1@alpha.edu", password="CampusOSPlc2026!", tenant_id=tenant_a
            ) as me1_c,
            _login(
                app, email="placement@beta.edu", password="CampusOSPlc2026!", tenant_id=tenant_b
            ) as beta_c,
        ):
            # 2. Employer normalized duplicate protection & contact privacy
            r_emp = await plc_c.post(
                "/api/v1/placement/employers",
                json={
                    "name": "Acme Cloud Systems",
                    "industry": "Cloud Computing",
                    "business_email": "campus@acme.example",
                    "business_phone": "+91-80-1234-5678",
                },
            )
            assert r_emp.status_code == 201, r_emp.text
            emp = r_emp.json()

            # Duplicate active employer (varying case/spacing) rejected with exact code
            r_dup = await plc_c.post(
                "/api/v1/placement/employers",
                json={"name": "  acme   cloud systems ", "industry": "Cloud Computing"},
            )
            assert r_dup.status_code == 409
            assert r_dup.json()["code"] == "PLACEMENT_DUPLICATE_EMPLOYER"

            r_cnt = await plc_c.post(
                f"/api/v1/placement/employers/{emp['id']}/contacts",
                json={
                    "full_name": "Neha Recruiter",
                    "email": "neha@acme.example",
                    "is_primary": True,
                },
            )
            assert r_cnt.status_code == 201

            # HOD cannot view employer business_email / contacts (privacy check)
            hod_emps = (await hod_c.get("/api/v1/placement/employers")).json()
            assert len(hod_emps["items"]) == 1
            assert hod_emps["items"][0]["business_email"] is None
            assert hod_emps["items"][0]["contacts"] == []

            # HR denied across placement endpoints
            assert (await hr_c.get("/api/v1/placement/employers")).status_code == 403
            assert (await hr_c.get("/api/v1/placement/applications")).status_code == 403

            # 3. Create 1-vacancy CS-only opportunity + drive, plus closed-window opportunity
            open_at = (now - timedelta(hours=2)).isoformat()
            close_at = (now + timedelta(days=7)).isoformat()
            opp = (
                await plc_c.post(
                    "/api/v1/placement/opportunities",
                    json={
                        "employer_id": emp["id"],
                        "title": "Platform Engineer",
                        "opportunity_type": "full_time",
                        "work_mode": "hybrid",
                        "eligible_program_ids": [str(prog_cs)],
                        "compensation_amount": "1500000.00",
                        "compensation_currency": "INR",
                        "compensation_interval": "annual",
                        "vacancy_count": 1,
                        "applications_open_at": open_at,
                        "applications_close_at": close_at,
                    },
                )
            ).json()
            assert (
                await plc_c.post(
                    f"/api/v1/placement/opportunities/{opp['id']}/transition",
                    json={"target_status": "open"},
                )
            ).status_code == 200

            drv = (
                await plc_c.post(
                    "/api/v1/placement/drives",
                    json={
                        "employer_id": emp["id"],
                        "name": "Acme Campus Drive 2026",
                        "application_open_at": open_at,
                        "application_close_at": close_at,
                        "opportunity_ids": [opp["id"]],
                    },
                )
            ).json()
            assert (
                await plc_c.post(
                    f"/api/v1/placement/drives/{drv['id']}/transition",
                    json={"target_status": "open"},
                )
            ).status_code == 200

            # Student cannot view draft/unauthorized endpoints or apply for ME
            me_elig = (
                await me1_c.get(
                    f"/api/v1/placement/me/eligibility?opportunity_id={opp['id']}&drive_id={drv['id']}"
                )
            ).json()
            assert me_elig["eligibility_status"] == "ineligible"
            assert me_elig["can_submit_application"] is False

            r_me_apply = await me1_c.post(
                "/api/v1/placement/me/applications",
                json={
                    "opportunity_id": opp["id"],
                    "drive_id": drv["id"],
                    "submit_immediately": True,
                },
            )
            assert r_me_apply.status_code == 409
            assert r_me_apply.json()["code"] == "PLACEMENT_STUDENT_INELIGIBLE"

            # 4. Concurrent duplicate submissions by cs1_c -> 1 succeeds (201), 1 fails (409)
            r_dup_1, r_dup_2 = await asyncio.gather(
                cs1_c.post(
                    "/api/v1/placement/me/applications",
                    json={
                        "opportunity_id": opp["id"],
                        "drive_id": drv["id"],
                        "submit_immediately": True,
                    },
                ),
                cs1_c.post(
                    "/api/v1/placement/me/applications",
                    json={
                        "opportunity_id": opp["id"],
                        "drive_id": drv["id"],
                        "submit_immediately": True,
                    },
                ),
            )
            statuses = sorted([r_dup_1.status_code, r_dup_2.status_code])
            assert statuses == [201, 409], (r_dup_1.text, r_dup_2.text)
            app1 = (r_dup_1 if r_dup_1.status_code == 201 else r_dup_2).json()
            assert app1["evaluated_criteria_version"] == 1001  # opp v1 + drive v1 * 1000
            assert app1["eligibility_status"] == "requires_review"
            assert app1["evaluated_criteria"]["preliminary_eligibility_status"] == "eligible"
            assert app1["is_eligibility_verified"] is False
            assert app1["pending_staff_verification"] is True

            # Even app1 (preliminary passed) cannot be shortlisted before staff verification
            r_blk_app1 = await plc_c.post(
                f"/api/v1/placement/applications/{app1['id']}/review",
                json={"target_status": "shortlisted", "reason": "Try before manual verification"},
            )
            assert r_blk_app1.status_code == 409
            assert r_blk_app1.json()["code"] == "PLACEMENT_ELIGIBILITY_REVIEW_PENDING"

            # Verify app1 eligibility manually -> now ready for shortlisting
            v_app1 = await plc_c.post(
                f"/api/v1/placement/applications/{app1['id']}/verify-eligibility",
                json={"eligibility_status": "eligible", "notes": "Standing verified cleanly."},
            )
            assert v_app1.status_code == 200
            assert v_app1.json()["eligibility_status"] == "eligible"
            assert v_app1.json()["is_eligibility_verified"] is True

            # Updating opportunity min_cgpa bumps criteria_version WITHOUT altering app1's snapshot
            opp_upd = (
                await plc_c.patch(
                    f"/api/v1/placement/opportunities/{opp['id']}",
                    json={"min_cgpa": "8.0"},
                )
            ).json()
            assert opp_upd["criteria_version"] == 2
            app1_detail_chk = (
                await plc_c.get(f"/api/v1/placement/applications/{app1['id']}")
            ).json()
            assert app1_detail_chk["application"]["evaluated_criteria_version"] == 1001

            # Student 2 (cs2_c) -> requires_review because min_cgpa=8.0 has no CGPA source
            r_cs2_app = await cs2_c.post(
                "/api/v1/placement/me/applications",
                json={
                    "opportunity_id": opp["id"],
                    "drive_id": drv["id"],
                    "submit_immediately": True,
                },
            )
            assert r_cs2_app.status_code == 201, r_cs2_app.text
            app2 = r_cs2_app.json()
            assert app2["eligibility_status"] == "requires_review"

            # Cannot shortlist app2 before manual verification
            r_blk_short = await plc_c.post(
                f"/api/v1/placement/applications/{app2['id']}/review",
                json={"target_status": "shortlisted", "reason": "Try early shortlist"},
            )
            assert r_blk_short.status_code == 409
            assert r_blk_short.json()["code"] == "PLACEMENT_ELIGIBILITY_REVIEW_PENDING"

            # Verify app2 eligibility manually -> now shortlisting succeeds
            assert (
                await plc_c.post(
                    f"/api/v1/placement/applications/{app2['id']}/verify-eligibility",
                    json={"eligibility_status": "eligible", "notes": "Transcript verified."},
                )
            ).status_code == 200

            # Student cannot review own application or view another student's application
            assert (
                await cs1_c.post(
                    f"/api/v1/placement/applications/{app1['id']}/review",
                    json={"target_status": "shortlisted", "reason": "Self boost"},
                )
            ).status_code == 403
            assert (
                await cs1_c.get(f"/api/v1/placement/applications/{app2['id']}")
            ).status_code == 403

            # Cross-tenant isolation: Beta cannot read Alpha records
            assert (await beta_c.get("/api/v1/placement/employers")).json()["total"] == 0
            assert (await beta_c.get("/api/v1/placement/opportunities")).json()["total"] == 0
            assert (
                await beta_c.get(f"/api/v1/placement/applications/{app1['id']}")
            ).status_code == 404

            # 5. Shortlist, Interview (staff_notes stripped), Offer & Concurrent Vacancy Race!
            for aid in (app1["id"], app2["id"]):
                assert (
                    await plc_c.post(
                        f"/api/v1/placement/applications/{aid}/review",
                        json={
                            "target_status": "shortlisted",
                            "reason": "Strong CS background",
                            "staff_review_notes": "SECRET_STAFF_NOTE",
                        },
                    )
                ).status_code == 200

            # Student does NOT see SECRET_STAFF_NOTE
            stu1_detail = (await cs1_c.get(f"/api/v1/placement/applications/{app1['id']}")).json()
            assert stu1_detail["application"]["staff_review_notes"] is None

            stage = (
                await plc_c.post(
                    "/api/v1/placement/interview-stages",
                    json={
                        "opportunity_id": opp["id"],
                        "stage_order": 1,
                        "name": "Technical Panel",
                        "stage_type": "technical",
                    },
                )
            ).json()
            iv1 = (
                await plc_c.post(
                    "/api/v1/placement/interviews",
                    json={
                        "application_id": app1["id"],
                        "stage_id": stage["id"],
                        "interviewer_name": "Panel Lead",
                        "scheduled_start_at": (now + timedelta(hours=24)).isoformat(),
                        "scheduled_end_at": (now + timedelta(hours=25)).isoformat(),
                        "mode": "in_person",
                        "location_or_instructions": "Placement Room B",
                        "staff_notes": "PRIVATE_INTERVIEWER_NOTE",
                    },
                )
            ).json()
            assert (
                await plc_c.patch(
                    f"/api/v1/placement/interviews/{iv1['id']}",
                    json={"status": "completed", "outcome": "passed"},
                )
            ).status_code == 200

            stu1_ivs = (await cs1_c.get("/api/v1/placement/me/interviews")).json()
            assert stu1_ivs["total"] == 1
            assert stu1_ivs["items"][0]["staff_notes"] is None

            for aid in (app1["id"], app2["id"]):
                assert (
                    await plc_c.post(
                        f"/api/v1/placement/applications/{aid}/review",
                        json={"target_status": "selected", "reason": "Passed final panel"},
                    )
                ).status_code == 200

            # Issue offers to both selected candidates for 1-vacancy opportunity
            off1 = (
                await plc_c.post(
                    "/api/v1/placement/offers",
                    json={
                        "application_id": app1["id"],
                        "compensation_amount": "1500000.00",
                        "compensation_currency": "INR",
                        "compensation_interval": "annual",
                        "offer_date": date.today().isoformat(),
                        "response_deadline": (date.today() + timedelta(days=5)).isoformat(),
                    },
                )
            ).json()
            off2 = (
                await plc_c.post(
                    "/api/v1/placement/offers",
                    json={
                        "application_id": app2["id"],
                        "compensation_amount": "1500000.00",
                        "compensation_currency": "INR",
                        "compensation_interval": "annual",
                        "offer_date": date.today().isoformat(),
                        "response_deadline": (date.today() + timedelta(days=5)).isoformat(),
                    },
                )
            ).json()

            # Concurrent offer acceptance race on vacancy=1 -> 1 accepted (200), 1 blocked (409)
            acc1, acc2 = await asyncio.gather(
                cs1_c.post(
                    f"/api/v1/placement/me/offers/{off1['id']}/respond",
                    json={"decision": "accepted", "note": "Excited to join!"},
                ),
                cs2_c.post(
                    f"/api/v1/placement/me/offers/{off2['id']}/respond",
                    json={"decision": "accepted", "note": "Accepting offer!"},
                ),
            )
            acc_codes = sorted([acc1.status_code, acc2.status_code])
            assert acc_codes == [200, 409], (acc1.text, acc2.text)
            loser = acc1 if acc1.status_code == 409 else acc2
            assert loser.json()["code"] == "PLACEMENT_VACANCY_LIMIT_REACHED"
            winning_offer = (acc1 if acc1.status_code == 200 else acc2).json()

            # Before outcome verification, verified_placements must still be 0
            pre_summary = (await plc_c.get("/api/v1/placement/reports/summary")).json()
            assert pre_summary["offers_accepted"] == 1
            assert pre_summary["verified_placements"] == 0

            # Verify final placement outcome -> now counted!
            r_out = await plc_c.post(
                "/api/v1/placement/outcomes/verify",
                json={
                    "offer_id": winning_offer["id"],
                    "verification_notes": "Signed offer letter verified",
                },
            )
            assert r_out.status_code == 201, r_out.text
            post_summary = (await plc_c.get("/api/v1/placement/reports/summary")).json()
            assert post_summary["verified_placements"] == 1

            # 6. Direct-SQL campusos_app bypass rejections (exact error identifiers & SQLSTATE)
            async with app_db.tenant_session(ctx_a) as sa_sql:
                # 6a. Cross-tenant employer rejected cleanly by trigger BEFORE INSERT
                with pytest.raises(DBAPIError) as e_emp_fk:
                    await sa_sql.execute(
                        text(
                            "INSERT INTO placement_opportunities (id, tenant_id, opportunity_code, "
                            "employer_id, title, opportunity_type, applications_open_at, "
                            "applications_close_at) VALUES (:id, :ta, 'OPP-BAD-1', :bad_emp, "
                            "'Bad Cross Tenant', 'full_time', :o, :c)"
                        ),
                        {
                            "id": uuid.uuid4(),
                            "ta": tenant_a,
                            "bad_emp": uuid.uuid4(),
                            "o": now,
                            "c": now + timedelta(days=5),
                        },
                    )
                assert "PLACEMENT_INVALID_EMPLOYER" in _extract_pg_err(e_emp_fk.value)[2]
                await sa_sql.rollback()

            async with app_db.tenant_session(ctx_a) as sa_sql:
                # 6a2. Cross-tenant/bogus academic_year composite FK rejection (SQLSTATE 23503)
                with pytest.raises(DBAPIError) as e_fk:
                    await sa_sql.execute(
                        text(
                            "INSERT INTO placement_opportunities (id, tenant_id, opportunity_code, "
                            "employer_id, academic_year_id, title, opportunity_type, "
                            "applications_open_at, applications_close_at) VALUES "
                            "(:id, :ta, 'OPP-BAD-2', :emp, :bad_ay, "
                            "'Bad AY FK', 'full_time', :o, :c)"
                        ),
                        {
                            "id": uuid.uuid4(),
                            "ta": tenant_a,
                            "emp": emp["id"],
                            "bad_ay": uuid.uuid4(),
                            "o": now,
                            "c": now + timedelta(days=5),
                        },
                    )
                assert _extract_pg_err(e_fk.value)[0] == "23503"
                await sa_sql.rollback()

            async with app_db.tenant_session(ctx_a) as sa_sql:
                # 6b. Append-only audit immutability: campusos_app blocked by grant (42501)
                with pytest.raises(DBAPIError) as e_aud_grant:
                    await sa_sql.execute(
                        text(
                            "UPDATE placement_audit_events "
                            "SET reason = 'tampered' WHERE tenant_id = :ta"
                        ),
                        {"ta": tenant_a},
                    )
                assert _extract_pg_err(e_aud_grant.value)[0] == "42501"
                await sa_sql.rollback()

            async with mig_db.tenant_session(ctx_a) as sm_sql:
                # 6b2. Even privileged owner role blocked by append-only trigger
                with pytest.raises(DBAPIError) as e_aud:
                    await sm_sql.execute(
                        text(
                            "UPDATE placement_audit_events "
                            "SET reason = 'tampered' WHERE tenant_id = :ta"
                        ),
                        {"ta": tenant_a},
                    )
                assert "PLACEMENT_AUDIT_APPEND_ONLY" in _extract_pg_err(e_aud.value)[2]
                await sm_sql.rollback()

            async with app_db.tenant_session(ctx_a) as sa_sql:
                # 6c. Direct-SQL outcome edit without correction_reason blocked
                with pytest.raises(DBAPIError) as e_corr:
                    await sa_sql.execute(
                        text(
                            "UPDATE placement_outcomes SET verification_notes = 'silent edit' "
                            "WHERE tenant_id = :ta"
                        ),
                        {"ta": tenant_a},
                    )
                assert (
                    "PLACEMENT_OUTCOME_CORRECTION_REASON_REQUIRED"
                    in _extract_pg_err(e_corr.value)[2]
                )
                await sa_sql.rollback()

        # 7. Alembic 0028 -> 0027 -> 0026 -> 0025 -> head AND 0024 round-trips
        _run_alembic(migration_url, "downgrade", "20261227_0027")
        _run_alembic(migration_url, "downgrade", "20261227_0026")
        _run_alembic(migration_url, "downgrade", "20261227_0025")
        async with mig_db.unscoped_session() as sd25:
            cnt25 = (
                await sd25.execute(
                    text(
                        "SELECT count(*) FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_name = ANY(:tbls)"
                    ),
                    {"tbls": list(PLACEMENT_TABLES)},
                )
            ).scalar_one()
            assert cnt25 == len(PLACEMENT_TABLES)
        _run_alembic(migration_url, "upgrade", "head")

        _run_alembic(migration_url, "downgrade", "20261227_0024")
        async with mig_db.unscoped_session() as sd:
            cnt = (
                await sd.execute(
                    text(
                        "SELECT count(*) FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_name = ANY(:tbls)"
                    ),
                    {"tbls": list(PLACEMENT_TABLES)},
                )
            ).scalar_one()
            assert cnt == 0
            # Existing facility tables preserved cleanly
            assert (
                await sd.execute(
                    text(
                        "SELECT count(*) FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_name = 'facility_rooms'"
                    )
                )
            ).scalar_one() == 1
        _run_alembic(migration_url, "upgrade", "head")

        async with mig_db.unscoped_session() as sd_final:
            rls_final = (
                await sd_final.execute(
                    text(
                        "SELECT count(*) FROM pg_class "
                        "WHERE relname = ANY(:tbls) AND relrowsecurity AND relforcerowsecurity"
                    ),
                    {"tbls": list(PLACEMENT_TABLES)},
                )
            ).scalar_one()
            assert rls_final == len(PLACEMENT_TABLES)
    finally:
        await app_db.dispose()
        await mig_db.dispose()


@pytest.mark.asyncio
async def test_placement_019r_eligibility_visibility_scope_and_db_verification() -> None:
    """
    CAMPUSOS-019R verification:
    - Real PostgreSQL exam results (historical fail + retake pass + absent/incomplete + 0 results)
    - Catalog visibility (draft/cancelled/archived blocked across list/detail/stages/eligibility)
    - Strict HOD department scope on lists, details, nested drive opportunities, and summary counts
    - Direct-SQL `campusos_app` trigger & deferred audit enforcement for manual verification
    """
    runtime_url, migration_url = _require_live_postgres_settings()
    _run_alembic(migration_url, "upgrade", "head")

    app_settings = Settings(
        APP_ENV="test",
        TEST_DATABASE_URL=runtime_url,
        TEST_MIGRATION_DATABASE_URL=migration_url,
        SESSION_SECRET=TEST_SECRET,
        SESSION_COOKIE_SECURE=False,
        DB_POOL_SIZE=12,
        DB_MAX_OVERFLOW=4,
        DB_STATEMENT_CACHE_SIZE=0,
    )
    app_db = DatabaseManager(app_settings)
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
        await _truncate_all(mig_db)

        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        dept_cs = uuid.uuid4()
        dept_me = uuid.uuid4()
        dept_b = uuid.uuid4()
        prog_cs = uuid.uuid4()
        prog_me = uuid.uuid4()
        year_a = uuid.uuid4()
        term1_id = uuid.uuid4()
        term2_id = uuid.uuid4()
        course1_id = uuid.uuid4()
        course2_id = uuid.uuid4()

        admin_uid = uuid.uuid4()
        plc_uid = uuid.uuid4()
        reg_uid = uuid.uuid4()
        hod_cs_uid = uuid.uuid4()
        hod_me_uid = uuid.uuid4()
        fac_uid = uuid.uuid4()
        stu_cs1_uid = uuid.uuid4()
        stu_cs2_uid = uuid.uuid4()
        stu_me_uid = uuid.uuid4()
        plc_b_uid = uuid.uuid4()

        stu_cs1_id = uuid.uuid4()
        stu_cs2_id = uuid.uuid4()
        stu_me_id = uuid.uuid4()

        now = datetime.now(UTC)
        pw_hash = Argon2PasswordService().hash_password("CampusOSPlc2026!")

        async with mig_db.unscoped_session() as s:
            await s.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'Alpha Univ 19R', 'alpha-19r', 'IN', 'active'), "
                    "(:tb, 'Beta Univ 19R', 'beta-19r', 'IN', 'active')"
                ),
                {"ta": tenant_a, "tb": tenant_b},
            )
            for uid, em, fn in (
                (admin_uid, "admin@alpha19r.edu", "University Admin"),
                (plc_uid, "placement@alpha19r.edu", "Placement Officer"),
                (reg_uid, "reg@alpha19r.edu", "Registrar Alpha"),
                (hod_cs_uid, "hod.cs@alpha19r.edu", "CS HOD Alpha"),
                (hod_me_uid, "hod.me@alpha19r.edu", "ME HOD Alpha"),
                (fac_uid, "faculty@alpha19r.edu", "Faculty CS"),
                (stu_cs1_uid, "cs1@alpha19r.edu", "Aarav CS"),
                (stu_cs2_uid, "cs2@alpha19r.edu", "Diya CS"),
                (stu_me_uid, "me1@alpha19r.edu", "Rohan ME"),
                (plc_b_uid, "placement@beta19r.edu", "Placement Beta"),
            ):
                await s.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:id, :em, :fn, 'active', true)"
                    ),
                    {"id": uid, "em": em, "fn": fn},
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

        ctx_a = TenantContext(tenant_id=tenant_a, tenant_slug="alpha-19r", source="test")
        ctx_b = TenantContext(tenant_id=tenant_b, tenant_slug="beta-19r", source="test")

        async with app_db.tenant_session(ctx_a) as sa:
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
                    "INSERT INTO programs (id, tenant_id, department_id, name, code, "
                    "degree_type, duration_semesters, status) VALUES "
                    "(:pcs, :ta, :dcs, 'BTech CS', 'BTCSE', 'undergraduate', 8, 'active'), "
                    "(:pme, :ta, :dme, 'BTech ME', 'BTME', 'undergraduate', 8, 'active')"
                ),
                {"pcs": prog_cs, "pme": prog_me, "ta": tenant_a, "dcs": dept_cs, "dme": dept_me},
            )
            await sa.execute(
                text(
                    "INSERT INTO academic_years (id, tenant_id, name, code, start_date, "
                    "end_date, status) VALUES "
                    "(:y, :ta, 'AY 2026-27', 'AY26R', '2026-07-01', '2027-06-30', 'active')"
                ),
                {"y": year_a, "ta": tenant_a},
            )
            await sa.execute(
                text(
                    "INSERT INTO academic_terms (id, tenant_id, academic_year_id, name, code, "
                    "start_date, end_date, status) VALUES "
                    "(:t1, :ta, :y, 'Sem 1', 'S1', '2026-07-01', '2026-12-20', 'completed'), "
                    "(:t2, :ta, :y, 'Sem 2', 'S2', '2027-01-05', '2027-06-20', 'active')"
                ),
                {"t1": term1_id, "t2": term2_id, "ta": tenant_a, "y": year_a},
            )
            await sa.execute(
                text(
                    "INSERT INTO courses (id, tenant_id, department_id, code, title, "
                    "credits, course_type, status) VALUES "
                    "(:c1, :ta, :dcs, 'CS101', 'Algorithms', 4.0, 'core', 'active'), "
                    "(:c2, :ta, :dcs, 'CS102', 'Systems', 3.0, 'core', 'active')"
                ),
                {"c1": course1_id, "c2": course2_id, "ta": tenant_a, "dcs": dept_cs},
            )

            for uid, rk, stype, scid in (
                (admin_uid, "university_admin", "INSTITUTION", None),
                (plc_uid, "placement_staff", "INSTITUTION", None),
                (reg_uid, "registrar", "INSTITUTION", None),
                (hod_cs_uid, "department_head", "DEPARTMENT", dept_cs),
                (hod_me_uid, "department_head", "DEPARTMENT", dept_me),
                (fac_uid, "faculty", "COURSE", course1_id),
                (stu_cs1_uid, "student", "SELF", stu_cs1_uid),
                (stu_cs2_uid, "student", "SELF", stu_cs2_uid),
                (stu_me_uid, "student", "SELF", stu_me_uid),
            ):
                mid = uuid.uuid4()
                await sa.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :ta, :uid, 'active', :now, :now)"
                    ),
                    {"mid": mid, "ta": tenant_a, "uid": uid, "now": now},
                )
                await sa.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:aid, :ta, :mid, :rid, :st, :sid)"
                    ),
                    {
                        "aid": uuid.uuid4(),
                        "ta": tenant_a,
                        "mid": mid,
                        "rid": roles[rk],
                        "st": stype,
                        "sid": scid,
                    },
                )

            cyc_id = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO admission_cycles (id, tenant_id, name, code, academic_year_id, "
                    "start_date, end_date, application_open_date, application_close_date, status) "
                    "VALUES (:cid, :ta, 'Intake 19R', 'I19R', :y, "
                    "'2026-01-01', '2026-12-31', '2026-01-01', '2026-12-31', 'open')"
                ),
                {"cid": cyc_id, "ta": tenant_a, "y": year_a},
            )
            for pid in (prog_cs, prog_me):
                await sa.execute(
                    text(
                        "INSERT INTO admission_cycle_programs "
                        "(id, tenant_id, cycle_id, program_id) VALUES (:id, :ta, :cid, :pid)"
                    ),
                    {"id": uuid.uuid4(), "ta": tenant_a, "cid": cyc_id, "pid": pid},
                )
            for idx, (sid, uid, fname, sno, did, pid) in enumerate(
                [
                    (stu_cs1_id, stu_cs1_uid, "Aarav CS", "STU-2026-000101", dept_cs, prog_cs),
                    (stu_cs2_id, stu_cs2_uid, "Diya CS", "STU-2026-000102", dept_cs, prog_cs),
                    (stu_me_id, stu_me_uid, "Rohan ME", "STU-2026-000103", dept_me, prog_me),
                ],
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
                    {"id": aplt_id, "ta": tenant_a, "fn": fname, "em": f"a19r{idx}@alpha.edu"},
                )
                await sa.execute(
                    text(
                        "INSERT INTO applications (id, tenant_id, application_number, cycle_id, "
                        "applicant_id, program_id, status) VALUES "
                        "(:id, :ta, :ano, :cid, :aplt, :pid, 'approved')"
                    ),
                    {
                        "id": appl_id,
                        "ta": tenant_a,
                        "ano": f"ADM-2026-00010{idx}",
                        "cid": cyc_id,
                        "aplt": aplt_id,
                        "pid": pid,
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO students (id, tenant_id, student_number, "
                        "admission_application_id, applicant_id, user_id, preferred_name, "
                        "status, enrolled_at) VALUES "
                        "(:sid, :ta, :sno, :appl, :aplt, :uid, :fn, 'enrolled', :now)"
                    ),
                    {
                        "sid": sid,
                        "ta": tenant_a,
                        "sno": sno,
                        "appl": appl_id,
                        "aplt": aplt_id,
                        "uid": uid,
                        "fn": fname,
                        "now": now,
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO student_academic_associations (id, tenant_id, student_id, "
                        "department_id, program_id, academic_year_id, cohort_label, "
                        "academic_status, is_primary, effective_from) VALUES "
                        "(:id, :ta, :sid, :did, :pid, :y, "
                        "'2026-2030', 'active', true, '2026-07-01')"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ta": tenant_a,
                        "sid": sid,
                        "did": did,
                        "pid": pid,
                        "y": year_a,
                    },
                )

            # Seed realistic ExaminationResult records for CS1:
            # historical fail + passing retake + absent + incomplete across terms
            off1_id, sec1_id, reg1_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
            off2_id, sec2_id, reg2_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
            for oid, tid, cid in (
                (off1_id, term1_id, course1_id),
                (off2_id, term2_id, course2_id),
            ):
                await sa.execute(
                    text(
                        "INSERT INTO course_offerings (id, tenant_id, department_id, course_id, "
                        "academic_year_id, academic_term_id, program_id, status) "
                        "VALUES (:oid, :ta, :dcs, :cid, :y, :t, :pcs, 'open')"
                    ),
                    {
                        "oid": oid,
                        "ta": tenant_a,
                        "dcs": dept_cs,
                        "cid": cid,
                        "y": year_a,
                        "t": tid,
                        "pcs": prog_cs,
                    },
                )
            for sid_row, oid, scode, rid in (
                (sec1_id, off1_id, "SEC1", reg1_id),
                (sec2_id, off2_id, "SEC2", reg2_id),
            ):
                await sa.execute(
                    text(
                        "INSERT INTO course_sections (id, tenant_id, offering_id, "
                        "section_code, section_name, max_capacity, current_enrollment, status) "
                        "VALUES (:sid, :ta, :oid, :sc, :sc, 60, 1, 'open')"
                    ),
                    {"sid": sid_row, "ta": tenant_a, "oid": oid, "sc": scode},
                )
                await sa.execute(
                    text(
                        "INSERT INTO course_registrations (id, tenant_id, student_id, "
                        "offering_id, section_id, status, registered_at) VALUES "
                        "(:rid, :ta, :stu, :oid, :sid, 'registered', :now)"
                    ),
                    {
                        "rid": rid,
                        "ta": tenant_a,
                        "stu": stu_cs1_id,
                        "oid": oid,
                        "sid": sid_row,
                        "now": now,
                    },
                )

            ex_cyc_1_id = uuid.uuid4()
            ex_cyc_2_id = uuid.uuid4()
            for xcid, tid, code, name in (
                (ex_cyc_1_id, term1_id, "EX19R1", "Exams 19R Term 1"),
                (ex_cyc_2_id, term2_id, "EX19R2", "Exams 19R Term 2"),
            ):
                await sa.execute(
                    text(
                        "INSERT INTO examination_cycles (id, tenant_id, academic_year_id, "
                        "academic_term_id, name, code, exam_type, start_date, end_date, status) "
                        "VALUES (:cid, :ta, :y, :tid, :nm, :cd, 'end_term', "
                        "'2026-07-10', '2027-06-15', 'results_published')"
                    ),
                    {"cid": xcid, "ta": tenant_a, "y": year_a, "tid": tid, "nm": name, "cd": code},
                )
            exam_specs = [
                (
                    "EX-FAIL",
                    ex_cyc_1_id,
                    term1_id,
                    course1_id,
                    off1_id,
                    sec1_id,
                    reg1_id,
                    Decimal("32.00"),
                    "fail",
                ),
                (
                    "EX-RETAKE-PASS",
                    ex_cyc_1_id,
                    term1_id,
                    course1_id,
                    off1_id,
                    sec1_id,
                    reg1_id,
                    Decimal("82.00"),
                    "pass",
                ),
                (
                    "EX-ABSENT",
                    ex_cyc_2_id,
                    term2_id,
                    course2_id,
                    off2_id,
                    sec2_id,
                    reg2_id,
                    Decimal("0.00"),
                    "absent",
                ),
                (
                    "EX-INCOMPLETE",
                    ex_cyc_2_id,
                    term2_id,
                    course2_id,
                    off2_id,
                    sec2_id,
                    reg2_id,
                    Decimal("0.00"),
                    "incomplete",
                ),
            ]
            for ecode, xcid, tid, cid, oid, secid, rid, pct, rstat in exam_specs:
                eid, cand_id = uuid.uuid4(), uuid.uuid4()
                await sa.execute(
                    text(
                        "INSERT INTO examinations (id, tenant_id, cycle_id, academic_term_id, "
                        "department_id, course_id, course_offering_id, course_section_id, "
                        "code, title, category, max_marks, passing_marks, duration_minutes, "
                        "status) VALUES "
                        "(:eid, :ta, :xc, :tid, :dcs, :cid, :oid, :sec, :ec, :ec, 'written', "
                        "100.00, 40.00, 180, 'published')"
                    ),
                    {
                        "eid": eid,
                        "ta": tenant_a,
                        "xc": xcid,
                        "tid": tid,
                        "dcs": dept_cs,
                        "cid": cid,
                        "oid": oid,
                        "sec": secid,
                        "ec": ecode,
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO examination_candidates (id, tenant_id, examination_id, "
                        "course_section_id, student_id, course_registration_id, "
                        "eligibility_status, enrollment_status) VALUES "
                        "(:cid, :ta, :eid, :sec, :stu, :reg, 'eligible', 'enrolled')"
                    ),
                    {
                        "cid": cand_id,
                        "ta": tenant_a,
                        "eid": eid,
                        "sec": secid,
                        "stu": stu_cs1_id,
                        "reg": rid,
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO examination_results (id, tenant_id, examination_id, "
                        "candidate_id, student_id, total_marks_obtained, max_marks, percentage, "
                        "grade, result_status, approval_status, calculated_at, approved_at, "
                        "is_published, published_at) VALUES "
                        "(:id, :ta, :eid, :cand, :stu, :pct, 100.00, :pct, "
                        "'B', :rstat, 'approved', :now, :now, true, :now)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ta": tenant_a,
                        "eid": eid,
                        "cand": cand_id,
                        "stu": stu_cs1_id,
                        "pct": pct,
                        "rstat": rstat,
                        "now": now,
                    },
                )

        async with app_db.tenant_session(ctx_b) as sb:
            await sb.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:db, :tb, 'GEN', 'General', 'active')"
                ),
                {"db": dept_b, "tb": tenant_b},
            )
            mid_b = uuid.uuid4()
            await sb.execute(
                text(
                    "INSERT INTO institutional_memberships "
                    "(id, tenant_id, user_id, status, starts_at, approved_at) "
                    "VALUES (:mid, :tb, :uid, 'active', :now, :now)"
                ),
                {"mid": mid_b, "tb": tenant_b, "uid": plc_b_uid, "now": now},
            )
            await sb.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                    "VALUES (:aid, :tb, :mid, :rid, 'INSTITUTION', NULL)"
                ),
                {
                    "aid": uuid.uuid4(),
                    "tb": tenant_b,
                    "mid": mid_b,
                    "rid": roles["placement_staff"],
                },
            )

        app = create_app(app_settings)
        app.state.db_manager = app_db

        async with (
            _login(
                app, email="admin@alpha19r.edu", password="CampusOSPlc2026!", tenant_id=tenant_a
            ) as admin_c,
            _login(
                app, email="placement@alpha19r.edu", password="CampusOSPlc2026!", tenant_id=tenant_a
            ) as plc_c,
            _login(
                app, email="reg@alpha19r.edu", password="CampusOSPlc2026!", tenant_id=tenant_a
            ) as reg_c,
            _login(
                app, email="hod.cs@alpha19r.edu", password="CampusOSPlc2026!", tenant_id=tenant_a
            ) as hod_cs_c,
            _login(
                app, email="hod.me@alpha19r.edu", password="CampusOSPlc2026!", tenant_id=tenant_a
            ) as hod_me_c,
            _login(
                app, email="faculty@alpha19r.edu", password="CampusOSPlc2026!", tenant_id=tenant_a
            ) as fac_c,
            _login(
                app, email="cs1@alpha19r.edu", password="CampusOSPlc2026!", tenant_id=tenant_a
            ) as cs1_c,
            _login(
                app, email="cs2@alpha19r.edu", password="CampusOSPlc2026!", tenant_id=tenant_a
            ) as cs2_c,
            _login(
                app, email="me1@alpha19r.edu", password="CampusOSPlc2026!", tenant_id=tenant_a
            ) as me1_c,
            _login(
                app, email="placement@beta19r.edu", password="CampusOSPlc2026!", tenant_id=tenant_b
            ) as beta_c,
        ):
            open_at = (now - timedelta(hours=2)).isoformat()
            close_at = (now + timedelta(days=7)).isoformat()

            emp_cs = (
                await plc_c.post(
                    "/api/v1/placement/employers",
                    json={
                        "name": "Alpha Tech Systems",
                        "industry": "Software",
                        "business_email": "recruit@alphatech.example",
                    },
                )
            ).json()
            emp_me = (
                await plc_c.post(
                    "/api/v1/placement/employers",
                    json={"name": "Mecha Robotics", "industry": "Robotics"},
                )
            ).json()

            # CS open opp requiring cumulative %, max_backlogs=0, min_cgpa=8.0
            opp_cs = (
                await plc_c.post(
                    "/api/v1/placement/opportunities",
                    json={
                        "employer_id": emp_cs["id"],
                        "department_id": str(dept_cs),
                        "eligible_department_ids": [str(dept_cs)],
                        "title": "CS Quantitative Role",
                        "opportunity_type": "full_time",
                        "min_cgpa": "8.0",
                        "min_percentage_score": "70.00",
                        "max_active_backlogs": 0,
                        "applications_open_at": open_at,
                        "applications_close_at": close_at,
                    },
                )
            ).json()
            await plc_c.post(
                f"/api/v1/placement/opportunities/{opp_cs['id']}/transition",
                json={"target_status": "open"},
            )
            stage_cs = (
                await plc_c.post(
                    "/api/v1/placement/interview-stages",
                    json={
                        "opportunity_id": opp_cs["id"],
                        "stage_order": 1,
                        "name": "CS Algo Round",
                        "stage_type": "technical",
                    },
                )
            ).json()
            assert stage_cs["name"] == "CS Algo Round"

            # Institution-wide open opp
            opp_inst = (
                await plc_c.post(
                    "/api/v1/placement/opportunities",
                    json={
                        "employer_id": emp_cs["id"],
                        "title": "Graduate Analyst All Depts",
                        "opportunity_type": "full_time",
                        "applications_open_at": open_at,
                        "applications_close_at": close_at,
                    },
                )
            ).json()
            assert opp_inst["scope_classification"] == "institution_wide"
            await plc_c.post(
                f"/api/v1/placement/opportunities/{opp_inst['id']}/transition",
                json={"target_status": "open"},
            )

            # ME-only open opp + draft, cancelled, and archived opps
            opp_me = (
                await plc_c.post(
                    "/api/v1/placement/opportunities",
                    json={
                        "employer_id": emp_me["id"],
                        "department_id": str(dept_me),
                        "eligible_department_ids": [str(dept_me)],
                        "title": "ME Robotics Engineer",
                        "opportunity_type": "full_time",
                        "applications_open_at": open_at,
                        "applications_close_at": close_at,
                    },
                )
            ).json()
            await plc_c.post(
                f"/api/v1/placement/opportunities/{opp_me['id']}/transition",
                json={"target_status": "open"},
            )
            await plc_c.post(
                "/api/v1/placement/interview-stages",
                json={
                    "opportunity_id": opp_me["id"],
                    "stage_order": 1,
                    "name": "ME CAD Round",
                    "stage_type": "technical",
                },
            )

            opp_draft = (
                await plc_c.post(
                    "/api/v1/placement/opportunities",
                    json={
                        "employer_id": emp_cs["id"],
                        "title": "Confidential Draft Role",
                        "opportunity_type": "full_time",
                        "applications_open_at": open_at,
                        "applications_close_at": close_at,
                    },
                )
            ).json()
            await plc_c.post(
                "/api/v1/placement/interview-stages",
                json={
                    "opportunity_id": opp_draft["id"],
                    "stage_order": 1,
                    "name": "Draft Secret Round",
                    "stage_type": "hr",
                },
            )

            opp_cancelled = (
                await plc_c.post(
                    "/api/v1/placement/opportunities",
                    json={
                        "employer_id": emp_cs["id"],
                        "title": "Cancelled Role",
                        "opportunity_type": "full_time",
                        "applications_open_at": open_at,
                        "applications_close_at": close_at,
                    },
                )
            ).json()
            await plc_c.post(
                f"/api/v1/placement/opportunities/{opp_cancelled['id']}/transition",
                json={"target_status": "cancelled"},
            )

            opp_archived = (
                await plc_c.post(
                    "/api/v1/placement/opportunities",
                    json={
                        "employer_id": emp_cs["id"],
                        "title": "Archived Role",
                        "opportunity_type": "full_time",
                        "applications_open_at": open_at,
                        "applications_close_at": close_at,
                    },
                )
            ).json()
            await plc_c.post(
                f"/api/v1/placement/opportunities/{opp_archived['id']}/transition",
                json={"target_status": "archived"},
            )

            # Drives: open mix (with draft stripped), drafts/cancelled/archived, and ME-only drive
            drv_mix = (
                await plc_c.post(
                    "/api/v1/placement/drives",
                    json={
                        "employer_id": emp_cs["id"],
                        "name": "Mixed CS + Draft Drive",
                        "application_open_at": open_at,
                        "application_close_at": close_at,
                        "opportunity_ids": [opp_cs["id"], opp_draft["id"], opp_inst["id"]],
                    },
                )
            ).json()
            await plc_c.post(
                f"/api/v1/placement/drives/{drv_mix['id']}/transition",
                json={"target_status": "open"},
            )
            drv_draft = (
                await plc_c.post(
                    "/api/v1/placement/drives",
                    json={
                        "employer_id": emp_cs["id"],
                        "name": "Secret Draft Drive",
                        "application_open_at": open_at,
                        "application_close_at": close_at,
                    },
                )
            ).json()
            drv_cancelled = (
                await plc_c.post(
                    "/api/v1/placement/drives",
                    json={
                        "employer_id": emp_cs["id"],
                        "name": "Cancelled Drive",
                        "application_open_at": open_at,
                        "application_close_at": close_at,
                    },
                )
            ).json()
            await plc_c.post(
                f"/api/v1/placement/drives/{drv_cancelled['id']}/transition",
                json={"target_status": "cancelled"},
            )
            drv_archived = (
                await plc_c.post(
                    "/api/v1/placement/drives",
                    json={
                        "employer_id": emp_cs["id"],
                        "name": "Archived Drive",
                        "application_open_at": open_at,
                        "application_close_at": close_at,
                    },
                )
            ).json()
            await plc_c.post(
                f"/api/v1/placement/drives/{drv_archived['id']}/transition",
                json={"target_status": "archived"},
            )
            drv_me_untagged = (
                await plc_c.post(
                    "/api/v1/placement/drives",
                    json={
                        "employer_id": emp_me["id"],
                        "name": "Robotics Untagged Drive",
                        "application_open_at": open_at,
                        "application_close_at": close_at,
                        "opportunity_ids": [opp_me["id"]],
                    },
                )
            ).json()
            await plc_c.post(
                f"/api/v1/placement/drives/{drv_me_untagged['id']}/transition",
                json={"target_status": "open"},
            )

            # A. Academic eligibility checks against real PostgreSQL exam rows:
            # neither CS1 (fail+retake+absent+incomplete) nor CS2 (no results) is auto-rejected
            for sc in (cs1_c, cs2_c):
                r_el = await sc.get(
                    f"/api/v1/placement/me/eligibility?opportunity_id={opp_cs['id']}"
                )
                assert r_el.status_code == 200
                body = r_el.json()
                assert body["eligibility_status"] == "requires_review"
                assert body["can_submit_application"] is True
                rules = {r["rule"]: r for r in body["reasons"]}
                assert rules["min_cgpa"]["status"] == "unknown_requires_review"
                assert rules["min_percentage_score"]["status"] == "unknown_requires_review"
                assert rules["max_active_backlogs"]["status"] == "unknown_requires_review"
                assert body["evaluated_criteria"]["metric_sources"] == {
                    "cgpa": "unavailable_requires_review",
                    "cumulative_percentage": "unavailable_requires_review",
                    "active_backlogs": "unavailable_requires_review",
                }

            # CS1 & CS2 submit requires_review applications cleanly; snapshot preserves criteria v1
            app_cs1 = (
                await cs1_c.post(
                    "/api/v1/placement/me/applications",
                    json={"opportunity_id": opp_cs["id"], "submit_immediately": True},
                )
            ).json()
            app_cs2 = (
                await cs2_c.post(
                    "/api/v1/placement/me/applications",
                    json={"opportunity_id": opp_cs["id"], "submit_immediately": True},
                )
            ).json()
            # ME saves draft for opp_cs (ineligible because wrong dept) and submits app to opp_me
            r_me_blk = await me1_c.post(
                "/api/v1/placement/me/applications",
                json={"opportunity_id": opp_cs["id"], "submit_immediately": True},
            )
            assert r_me_blk.status_code == 409
            me_draft_inelig = (
                await me1_c.post(
                    "/api/v1/placement/me/applications",
                    json={"opportunity_id": opp_cs["id"], "submit_immediately": False},
                )
            ).json()
            assert me_draft_inelig["eligibility_status"] == "ineligible"
            assert me_draft_inelig["status"] == "draft"
            app_me = (
                await me1_c.post(
                    "/api/v1/placement/me/applications",
                    json={"opportunity_id": opp_me["id"], "submit_immediately": True},
                )
            ).json()

            # Policy bump after submission does NOT rewrite historical application snapshot
            await plc_c.patch(
                f"/api/v1/placement/opportunities/{opp_cs['id']}",
                json={"min_percentage_score": "85.00"},
            )
            snap_chk = (await plc_c.get(f"/api/v1/placement/applications/{app_cs1['id']}")).json()[
                "application"
            ]
            assert snap_chk["evaluated_criteria_version"] == 1
            assert snap_chk["evaluated_criteria"]["min_percentage_score"] == "70.00"

            # B. Catalog visibility & department scope across all roles
            assert len((await admin_c.get("/api/v1/placement/opportunities")).json()["items"]) == 6
            assert len((await plc_c.get("/api/v1/placement/opportunities")).json()["items"]) == 6
            assert len((await admin_c.get("/api/v1/placement/drives")).json()["items"]) == 5

            # Registrar sees published catalog only, NO employer contacts
            reg_opps = (await reg_c.get("/api/v1/placement/opportunities")).json()["items"]
            assert {o["status"] for o in reg_opps} <= {"open", "closed", "filled"}
            assert len(reg_opps) == 3
            assert (
                await reg_c.get(f"/api/v1/placement/opportunities/{opp_draft['id']}")
            ).status_code == 404
            assert (await reg_c.get(f"/api/v1/placement/employers/{emp_cs['id']}")).json()[
                "contacts"
            ] == []

            # CS HOD sees only CS-scoped + explicitly institution_wide open opps
            hod_cs_opps = (await hod_cs_c.get("/api/v1/placement/opportunities")).json()["items"]
            hod_cs_opp_ids = {o["id"] for o in hod_cs_opps}
            assert hod_cs_opp_ids == {opp_cs["id"], opp_inst["id"]}
            inst_dto = next(o for o in hod_cs_opps if o["id"] == opp_inst["id"])
            assert inst_dto["scope_classification"] == "institution_wide"
            assert (
                next(o for o in hod_cs_opps if o["id"] == opp_cs["id"])["scope_classification"]
                == "department_scoped"
            )
            for hidden_id in (
                opp_me["id"],
                opp_draft["id"],
                opp_cancelled["id"],
                opp_archived["id"],
            ):
                assert (
                    await hod_cs_c.get(f"/api/v1/placement/opportunities/{hidden_id}")
                ).status_code == 404
                assert (
                    await hod_cs_c.get(f"/api/v1/placement/opportunities/{hidden_id}/stages")
                ).status_code == 404

            # CS HOD drive view strips draft opps and hides ME untagged drive
            hod_cs_drvs = (await hod_cs_c.get("/api/v1/placement/drives")).json()["items"]
            assert [d["id"] for d in hod_cs_drvs] == [drv_mix["id"]]
            assert {o["id"] for o in hod_cs_drvs[0]["opportunities"]} == {
                opp_cs["id"],
                opp_inst["id"],
            }
            for hidden_drv in (
                drv_draft["id"],
                drv_cancelled["id"],
                drv_archived["id"],
                drv_me_untagged["id"],
            ):
                assert (
                    await hod_cs_c.get(f"/api/v1/placement/drives/{hidden_drv}")
                ).status_code == 404

            # CS HOD cannot view ME application detail, ME eligibility, or ME counts in summary
            assert (
                await hod_cs_c.get(f"/api/v1/placement/applications/{app_me['id']}")
            ).status_code == 403
            assert (
                await hod_cs_c.get(
                    f"/api/v1/placement/eligibility/evaluate?student_id={stu_me_id}&opportunity_id={opp_inst['id']}"
                )
            ).status_code == 403
            assert (
                await hod_cs_c.get(
                    f"/api/v1/placement/eligibility/evaluate?student_id={stu_cs1_id}&opportunity_id={opp_me['id']}"
                )
            ).status_code == 404

            hod_cs_sum = (await hod_cs_c.get("/api/v1/placement/reports/summary")).json()
            assert hod_cs_sum["active_employers"] == 1  # Excludes emp_me!
            assert (
                hod_cs_sum["open_opportunities"] == 2
            )  # Excludes opp_me, draft, cancelled, archived!
            assert hod_cs_sum["active_drives"] == 1  # Excludes drv_me_untagged & drafts!
            assert (
                hod_cs_sum["total_applications"] == 2
            )  # CS apps only (app_cs1, app_cs2, not ME apps)!

            # ME HOD summary includes only ME data
            hod_me_sum = (await hod_me_c.get("/api/v1/placement/reports/summary")).json()
            assert hod_me_sum["total_applications"] == 2  # app_me + me_draft_inelig
            assert hod_me_sum["open_opportunities"] == 2  # opp_me + opp_inst

            # Faculty: published catalog only; blocked from internal operational & private views
            fac_opps = (await fac_c.get("/api/v1/placement/opportunities")).json()["items"]
            assert {o["id"] for o in fac_opps} == {opp_cs["id"], opp_inst["id"], opp_me["id"]}
            assert (
                await fac_c.get(f"/api/v1/placement/opportunities/{opp_draft['id']}")
            ).status_code == 404
            assert (
                await fac_c.get(f"/api/v1/placement/drives/{drv_draft['id']}")
            ).status_code == 404
            for url in (
                "/api/v1/placement/employers",
                "/api/v1/placement/applications",
                "/api/v1/placement/interviews",
                "/api/v1/placement/offers",
                "/api/v1/placement/outcomes",
                "/api/v1/placement/reports/summary",
                "/api/v1/placement/audit-events",
            ):
                assert (await fac_c.get(url)).status_code == 403

            # Student cannot view draft/cancelled/archived opps/drives/stages/eligibility by UUID
            for hidden_id in (opp_draft["id"], opp_cancelled["id"], opp_archived["id"]):
                assert (
                    await cs1_c.get(f"/api/v1/placement/opportunities/{hidden_id}")
                ).status_code == 404
                assert (
                    await cs1_c.get(f"/api/v1/placement/opportunities/{hidden_id}/stages")
                ).status_code == 404
                assert (
                    await cs1_c.get(f"/api/v1/placement/me/eligibility?opportunity_id={hidden_id}")
                ).status_code == 404
            assert (
                await cs1_c.get(f"/api/v1/placement/drives/{drv_draft['id']}")
            ).status_code == 404
            # Cross-tenant remains 0/404
            assert (
                await beta_c.get(f"/api/v1/placement/opportunities/{opp_cs['id']}")
            ).status_code == 404
            assert (
                await beta_c.get(f"/api/v1/placement/drives/{drv_mix['id']}")
            ).status_code == 404

            # C. Direct-SQL campusos_app Manual Verification Enforcement Tests (9 cases)
            async def _expect_app_sql_fail(
                sql_stmt: str, params: dict[str, object], marker: str
            ) -> None:
                async with app_db.tenant_session(ctx_a) as sa_sql:
                    with pytest.raises(DBAPIError) as exc_info:
                        await sa_sql.execute(text(sql_stmt), params)
                        await sa_sql.commit()
                    assert marker in _extract_pg_err(exc_info.value)[2], (
                        f"Expected {marker}, got {_extract_pg_err(exc_info.value)}"
                    )
                    await sa_sql.rollback()

            # 1) Shortlist requires_review without verification -> reject
            await _expect_app_sql_fail(
                "UPDATE placement_applications SET status = 'shortlisted' WHERE id = :id",
                {"id": app_cs1["id"]},
                "PLACEMENT_ELIGIBILITY_REVIEW_PENDING",
            )
            # 2) Select requires_review without verification -> reject
            await _expect_app_sql_fail(
                "UPDATE placement_applications SET status = 'selected' WHERE id = :id",
                {"id": app_cs1["id"]},
                "PLACEMENT_ELIGIBILITY_REVIEW_PENDING",
            )
            # 3) Advance ineligible draft past draft -> reject
            await _expect_app_sql_fail(
                "UPDATE placement_applications SET status = 'submitted' WHERE id = :id",
                {"id": me_draft_inelig["id"]},
                "PLACEMENT_STUDENT_INELIGIBLE",
            )
            # 4) Change eligibility to eligible without verifier metadata -> reject
            await _expect_app_sql_fail(
                "UPDATE placement_applications SET eligibility_status = 'eligible' WHERE id = :id",
                {"id": app_cs1["id"]},
                "PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_REQUIRED",
            )
            # 5a) Forge incomplete metadata (missing verification notes) -> reject
            await _expect_app_sql_fail(
                "UPDATE placement_applications SET eligibility_status = 'eligible', "
                "eligibility_verified_by_user_id = :u, eligibility_verified_at = now(), "
                "eligibility_verification_notes = 'x' WHERE id = :id",
                {"id": app_cs1["id"], "u": plc_uid},
                "PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_REQUIRED",
            )
            # 5b) Forge cross-tenant / non-member verifier UUID -> reject
            await _expect_app_sql_fail(
                "UPDATE placement_applications SET eligibility_status = 'eligible', "
                "eligibility_verified_by_user_id = :u, eligibility_verified_at = now(), "
                "eligibility_verification_notes = 'Forged verifier' WHERE id = :id",
                {"id": app_cs1["id"], "u": plc_b_uid},
                "PLACEMENT_INVALID_VERIFIER_MEMBERSHIP",
            )
            # 5c) Forge student self-verification -> reject
            await _expect_app_sql_fail(
                "UPDATE placement_applications SET eligibility_status = 'eligible', "
                "eligibility_verified_by_user_id = :u, eligibility_verified_at = now(), "
                "eligibility_verification_notes = 'Self verify' WHERE id = :id",
                {"id": app_cs1["id"], "u": stu_cs1_uid},
                "PLACEMENT_SELF_ELIGIBILITY_VERIFICATION_FORBIDDEN",
            )
            # 5d) Valid staff metadata WITHOUT audit event -> rejected on COMMIT
            await _expect_app_sql_fail(
                "UPDATE placement_applications SET eligibility_status = 'eligible', "
                "eligibility_verified_by_user_id = :u, eligibility_verified_at = now(), "
                "eligibility_verification_notes = 'Direct SQL no audit' WHERE id = :id",
                {"id": app_cs1["id"], "u": plc_uid},
                "PLACEMENT_ELIGIBILITY_AUDIT_REQUIRED",
            )
            async with app_db.tenant_session(ctx_a) as sa_chk:
                row_after_rb = (
                    await sa_chk.execute(
                        text(
                            "SELECT eligibility_status, eligibility_verified_by_user_id "
                            "FROM placement_applications WHERE id = :id"
                        ),
                        {"id": app_cs1["id"]},
                    )
                ).one()
                assert row_after_rb == ("requires_review", None)

            # 6) Legitimate API verification -> shortlist -> select passes with full audit + history
            v_ok = await plc_c.post(
                f"/api/v1/placement/applications/{app_cs1['id']}/verify-eligibility",
                json={"eligibility_status": "eligible", "notes": "Official transcript checked."},
            )
            assert v_ok.status_code == 200
            assert v_ok.json()["eligibility_status"] == "eligible"

            s_ok = await plc_c.post(
                f"/api/v1/placement/applications/{app_cs1['id']}/review",
                json={
                    "target_status": "shortlisted",
                    "reason": "Verified shortlist",
                    "staff_review_notes": "PRIVATE_REVIEW_MEMO",
                },
            )
            assert s_ok.status_code == 200
            # HOD cannot see PRIVATE_REVIEW_MEMO!
            hod_detail = (
                await hod_cs_c.get(f"/api/v1/placement/applications/{app_cs1['id']}")
            ).json()
            assert hod_detail["application"]["staff_review_notes"] is None
            assert hod_detail["application"]["eligibility_verification_notes"] is None

            sel_ok = await plc_c.post(
                f"/api/v1/placement/applications/{app_cs1['id']}/review",
                json={"target_status": "selected", "reason": "Final selection"},
            )
            assert sel_ok.status_code == 200

            # 7) Legitimate API ineligible decision on CS2 auto-rejects active submitted app cleanly
            v_rej = await plc_c.post(
                f"/api/v1/placement/applications/{app_cs2['id']}/verify-eligibility",
                json={"eligibility_status": "ineligible", "notes": "Transcript failed cutoff."},
            )
            assert v_rej.status_code == 200
            assert v_rej.json()["eligibility_status"] == "ineligible"
            assert v_rej.json()["status"] == "rejected"

            # Verify consistent history + audit events for app_cs1 and app_cs2
            async with app_db.tenant_session(ctx_a) as sa_hist:
                cs1_hist = [
                    r[0]
                    for r in (
                        await sa_hist.execute(
                            text(
                                "SELECT to_status FROM placement_application_status_history "
                                "WHERE application_id = :id ORDER BY created_at ASC"
                            ),
                            {"id": app_cs1["id"]},
                        )
                    ).all()
                ]
                assert cs1_hist == ["submitted", "shortlisted", "selected"]
                cs1_aud = [
                    r[0]
                    for r in (
                        await sa_hist.execute(
                            text(
                                "SELECT action FROM placement_audit_events "
                                "WHERE entity_type = 'application' AND entity_id = :id "
                                "ORDER BY created_at ASC"
                            ),
                            {"id": app_cs1["id"]},
                        )
                    ).all()
                ]
                assert "application_eligibility_verified" in cs1_aud
                assert "application_selected" in cs1_aud
    finally:
        await app_db.dispose()
        await mig_db.dispose()


async def _wait_for_pg_lock_waiter(
    observer_db: DatabaseManager,
    *,
    backend_pid: int,
    timeout_s: float = 5.0,
) -> None:
    """Poll pg_stat_activity + pg_locks using the same role (`campusos_app`)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while loop.time() < deadline:
        async with observer_db.unscoped_session() as s:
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
    raise AssertionError(
        f"Timed out waiting for PostgreSQL backend pid={backend_pid} to block on Lock"
    )


@pytest.mark.asyncio
async def test_placement_019s_verification_provenance_and_audit_snapshot() -> None:
    """
    CAMPUSOS-019S verification:
    1-5. Fail-closed initial insertion (DB INSERT blocks eligible & pre-set verifier metadata;
         API preserves preliminary_status & reasons while holding app at requires_review;
         ineligible drafts & missing academic metrics handled cleanly).
    6-13. Verification provenance immutability & membership locking (direct-SQL campusos_app
          rejections for replacing verifier, editing timestamp, editing notes, clearing/forging
          metadata, self-verification, cross-tenant/inactive/revoked/expired memberships; valid
          subsequent eligibility decision + audit history preservation; deterministic FOR SHARE
          membership-revocation concurrency tests).
    14-24. Complete deferred audit snapshot matching (missing event, wrong actor, wrong entity/
           tenant, wrong prev/new eligibility_status, wrong prev/new application status including
           auto-reject, mismatched reason, cross-tx xid8 event, bi-directional statement order,
           rollback atomicity) + 0027 -> 0026 -> 0027 downgrade/upgrade verification.
    """
    runtime_url, migration_url = _require_live_postgres_settings()
    _run_alembic(migration_url, "upgrade", "head")

    app_settings = Settings(
        APP_ENV="test",
        TEST_DATABASE_URL=runtime_url,
        TEST_MIGRATION_DATABASE_URL=migration_url,
        SESSION_SECRET=TEST_SECRET,
        SESSION_COOKIE_SECURE=False,
        DB_POOL_SIZE=12,
        DB_MAX_OVERFLOW=4,
        DB_STATEMENT_CACHE_SIZE=0,
    )
    app_db = DatabaseManager(app_settings)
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
        await _truncate_all(mig_db)

        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        dept_cs = uuid.uuid4()
        dept_me = uuid.uuid4()
        dept_b = uuid.uuid4()
        prog_cs = uuid.uuid4()
        prog_me = uuid.uuid4()
        year_a = uuid.uuid4()

        admin_uid = uuid.uuid4()
        plc_uid = uuid.uuid4()
        plc2_uid = uuid.uuid4()
        plc_susp_uid = uuid.uuid4()
        plc_exp_uid = uuid.uuid4()
        plc_b_uid = uuid.uuid4()
        stu_cs1_uid = uuid.uuid4()
        stu_cs2_uid = uuid.uuid4()
        stu_me_uid = uuid.uuid4()

        stu_cs1_id = uuid.uuid4()
        stu_cs2_id = uuid.uuid4()
        stu_me_id = uuid.uuid4()

        now = datetime.now(UTC)
        pw_hash = Argon2PasswordService().hash_password("CampusOS19S2026!")

        async with mig_db.unscoped_session() as s:
            await s.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'Alpha Univ 19S', 'alpha-19s', 'IN', 'active'), "
                    "(:tb, 'Beta Univ 19S', 'beta-19s', 'IN', 'active')"
                ),
                {"ta": tenant_a, "tb": tenant_b},
            )
            for uid, em, fn in (
                (admin_uid, "admin@alpha19s.edu", "Admin Alpha"),
                (plc_uid, "plc1@alpha19s.edu", "Placement One"),
                (plc2_uid, "plc2@alpha19s.edu", "Placement Two"),
                (plc_susp_uid, "plc.susp@alpha19s.edu", "Placement Suspended"),
                (plc_exp_uid, "plc.exp@alpha19s.edu", "Placement Expired"),
                (plc_b_uid, "plc@beta19s.edu", "Placement Beta"),
                (stu_cs1_uid, "cs1@alpha19s.edu", "CS Student One"),
                (stu_cs2_uid, "cs2@alpha19s.edu", "CS Student Two"),
                (stu_me_uid, "me1@alpha19s.edu", "ME Student One"),
            ):
                await s.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:id, :em, :fn, 'active', true)"
                    ),
                    {"id": uid, "em": em, "fn": fn},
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

        ctx_a = TenantContext(tenant_id=tenant_a, tenant_slug="alpha-19s", source="test")
        ctx_b = TenantContext(tenant_id=tenant_b, tenant_slug="beta-19s", source="test")

        plc2_mem_id = uuid.uuid4()
        async with app_db.tenant_session(ctx_a) as sa:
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
                    "INSERT INTO programs (id, tenant_id, department_id, name, code, "
                    "degree_type, duration_semesters, status) VALUES "
                    "(:pcs, :ta, :dcs, 'BTech CS', 'BTCSE', 'undergraduate', 8, 'active'), "
                    "(:pme, :ta, :dme, 'BTech ME', 'BTME', 'undergraduate', 8, 'active')"
                ),
                {"pcs": prog_cs, "pme": prog_me, "ta": tenant_a, "dcs": dept_cs, "dme": dept_me},
            )
            await sa.execute(
                text(
                    "INSERT INTO academic_years (id, tenant_id, name, code, start_date, "
                    "end_date, status) VALUES "
                    "(:y, :ta, 'AY 2026-27', 'AY26S', '2026-07-01', '2027-06-30', 'active')"
                ),
                {"y": year_a, "ta": tenant_a},
            )

            for uid, rk, stype, scid, mstatus, ends_at, mid_override in (
                (admin_uid, "university_admin", "INSTITUTION", None, "active", None, None),
                (plc_uid, "placement_staff", "INSTITUTION", None, "active", None, None),
                (plc2_uid, "placement_staff", "INSTITUTION", None, "active", None, plc2_mem_id),
                (plc_susp_uid, "placement_staff", "INSTITUTION", None, "suspended", None, None),
                (
                    plc_exp_uid,
                    "placement_staff",
                    "INSTITUTION",
                    None,
                    "active",
                    now - timedelta(hours=1),
                    None,
                ),
                (stu_cs1_uid, "student", "SELF", stu_cs1_uid, "active", None, None),
                (stu_cs2_uid, "student", "SELF", stu_cs2_uid, "active", None, None),
                (stu_me_uid, "student", "SELF", stu_me_uid, "active", None, None),
            ):
                mid = mid_override or uuid.uuid4()
                await sa.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, ends_at, approved_at) "
                        "VALUES (:id, :ta, :u, :ms, :now, :end, :now)"
                    ),
                    {
                        "id": mid,
                        "ta": tenant_a,
                        "u": uid,
                        "ms": mstatus,
                        "now": now,
                        "end": ends_at,
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:id, :ta, :mid, :rid, :st, :sid)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ta": tenant_a,
                        "mid": mid,
                        "rid": roles[rk],
                        "st": stype,
                        "sid": scid,
                    },
                )

            # Admissions + SIS conversion for CS1, CS2, ME1
            cyc_id = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO admission_cycles "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                    "application_open_date, application_close_date, status) VALUES "
                    "(:id, :ta, :y, 'Intake 2026', 'INT19S', '2026-01-01', '2027-06-30', "
                    "'2026-01-01', '2027-06-30', 'open')"
                ),
                {"id": cyc_id, "ta": tenant_a, "y": year_a},
            )
            await sa.execute(
                text(
                    "INSERT INTO admission_cycle_programs "
                    "(id, tenant_id, cycle_id, program_id) VALUES "
                    "(:id1, :ta, :cid, :pcs), (:id2, :ta, :cid, :pme)"
                ),
                {
                    "id1": uuid.uuid4(),
                    "id2": uuid.uuid4(),
                    "ta": tenant_a,
                    "cid": cyc_id,
                    "pcs": prog_cs,
                    "pme": prog_me,
                },
            )
            for idx, (sid, uid, full_n, did, pid, snum) in enumerate(
                (
                    (
                        stu_cs1_id,
                        stu_cs1_uid,
                        "CS Student One",
                        dept_cs,
                        prog_cs,
                        "STU-2026-700001",
                    ),
                    (
                        stu_cs2_id,
                        stu_cs2_uid,
                        "CS Student Two",
                        dept_cs,
                        prog_cs,
                        "STU-2026-700002",
                    ),
                    (stu_me_id, stu_me_uid, "ME Student One", dept_me, prog_me, "STU-2026-700003"),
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
                    {"id": aplt_id, "ta": tenant_a, "fn": full_n, "em": f"s{idx}19s@ex.org"},
                )
                await sa.execute(
                    text(
                        "INSERT INTO applications "
                        "(id, tenant_id, application_number, cycle_id, applicant_id, "
                        "program_id, status) VALUES "
                        "(:id, :ta, :ano, :cid, :aplt, :pid, 'approved')"
                    ),
                    {
                        "id": appl_id,
                        "ta": tenant_a,
                        "ano": f"APP19S-{idx}",
                        "cid": cyc_id,
                        "aplt": aplt_id,
                        "pid": pid,
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO students (id, tenant_id, student_number, "
                        "admission_application_id, applicant_id, user_id, preferred_name, "
                        "status, enrolled_at) VALUES "
                        "(:id, :ta, :snum, :aid, :aplt, :uid, :fn, 'enrolled', :now)"
                    ),
                    {
                        "id": sid,
                        "ta": tenant_a,
                        "snum": snum,
                        "aid": appl_id,
                        "aplt": aplt_id,
                        "uid": uid,
                        "fn": full_n,
                        "now": now,
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO student_academic_associations "
                        "(id, tenant_id, student_id, academic_year_id, program_id, department_id, "
                        "cohort_label, academic_status, is_primary, effective_from) VALUES "
                        "(:id, :ta, :sid, :y, :pid, :did, '2026-2030', "
                        "'active', true, '2026-07-01')"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ta": tenant_a,
                        "sid": sid,
                        "y": year_a,
                        "pid": pid,
                        "did": did,
                    },
                )

        async with app_db.tenant_session(ctx_b) as sb:
            await sb.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) "
                    "VALUES (:db, :tb, 'CS', 'Beta CS', 'active')"
                ),
                {"db": dept_b, "tb": tenant_b},
            )
            mb = uuid.uuid4()
            await sb.execute(
                text(
                    "INSERT INTO institutional_memberships "
                    "(id, tenant_id, user_id, status, starts_at, approved_at) "
                    "VALUES (:id, :tb, :u, 'active', :now, :now)"
                ),
                {"id": mb, "tb": tenant_b, "u": plc_b_uid, "now": now},
            )
            await sb.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                    "VALUES (:id, :tb, :mid, :rid, 'INSTITUTION', NULL)"
                ),
                {"id": uuid.uuid4(), "tb": tenant_b, "mid": mb, "rid": roles["placement_staff"]},
            )

        app = create_app(app_settings)
        app.state.db_manager = app_db

        open_at = (now - timedelta(hours=2)).isoformat()
        close_at = (now + timedelta(days=10)).isoformat()

        async with (
            _login(
                app, email="plc1@alpha19s.edu", password="CampusOS19S2026!", tenant_id=tenant_a
            ) as plc_c,
            _login(
                app, email="plc2@alpha19s.edu", password="CampusOS19S2026!", tenant_id=tenant_a
            ) as plc2_c,
            _login(
                app, email="cs1@alpha19s.edu", password="CampusOS19S2026!", tenant_id=tenant_a
            ) as cs1_c,
            _login(
                app, email="cs2@alpha19s.edu", password="CampusOS19S2026!", tenant_id=tenant_a
            ) as cs2_c,
            _login(
                app, email="me1@alpha19s.edu", password="CampusOS19S2026!", tenant_id=tenant_a
            ) as me1_c,
        ):
            emp = (
                await plc_c.post(
                    "/api/v1/placement/employers",
                    json={"name": "Provenance Tech 19S", "industry": "Cloud"},
                )
            ).json()
            opp_cs = (
                await plc_c.post(
                    "/api/v1/placement/opportunities",
                    json={
                        "employer_id": emp["id"],
                        "department_id": str(dept_cs),
                        "title": "Backend Security Role",
                        "eligible_department_ids": [str(dept_cs)],
                        "eligible_program_ids": [str(prog_cs)],
                        "applications_open_at": open_at,
                        "applications_close_at": close_at,
                    },
                )
            ).json()
            assert (
                await plc_c.post(
                    f"/api/v1/placement/opportunities/{opp_cs['id']}/transition",
                    json={"target_status": "open"},
                )
            ).status_code == 200

            opp_cgpa = (
                await plc_c.post(
                    "/api/v1/placement/opportunities",
                    json={
                        "employer_id": emp["id"],
                        "department_id": str(dept_cs),
                        "title": "CGPA Gated Role",
                        "eligible_department_ids": [str(dept_cs)],
                        "min_cgpa": "7.50",
                        "applications_open_at": open_at,
                        "applications_close_at": close_at,
                    },
                )
            ).json()
            assert (
                await plc_c.post(
                    f"/api/v1/placement/opportunities/{opp_cgpa['id']}/transition",
                    json={"target_status": "open"},
                )
            ).status_code == 200

            # Helper for direct-SQL campusos_app assertions expecting failure & clean rollback
            async def _expect_sql_fail(
                sql_stmt: str, params: dict[str, object], marker: str
            ) -> None:
                async with app_db.tenant_session(ctx_a) as sa_sql:
                    with pytest.raises(DBAPIError) as exc_info:
                        await sa_sql.execute(text(sql_stmt), params)
                        await sa_sql.commit()
                    assert marker in _extract_pg_err(exc_info.value)[2], (
                        f"Expected {marker}, got {_extract_pg_err(exc_info.value)}"
                    )
                    await sa_sql.rollback()

            # ---- A. Initial Insertion (Items 1-5) ----
            # 1. Direct SQL INSERT of submitted app with eligibility='eligible' -> reject
            bad_app_id = uuid.uuid4()
            await _expect_sql_fail(
                "INSERT INTO placement_applications "
                "(id, tenant_id, application_number, opportunity_id, student_id, "
                "department_id, program_id, eligibility_status, status, submitted_at) "
                "VALUES (:id, :ta, 'PLC-SQL-001', :opp, :stu, :dept, :prog, "
                "'eligible', 'submitted', now())",
                {
                    "id": bad_app_id,
                    "ta": tenant_a,
                    "opp": opp_cs["id"],
                    "stu": stu_cs1_id,
                    "dept": dept_cs,
                    "prog": prog_cs,
                },
                "PLACEMENT_UNVERIFIED_INITIAL_ELIGIBILITY",
            )
            # 2a. Direct SQL INSERT forging verifier user_id/timestamp -> rejected
            await _expect_sql_fail(
                "INSERT INTO placement_applications "
                "(id, tenant_id, application_number, opportunity_id, student_id, "
                "department_id, program_id, eligibility_status, status, "
                "eligibility_verified_by_user_id, eligibility_verified_at) "
                "VALUES (:id, :ta, 'PLC-SQL-002', :opp, :stu, :dept, :prog, "
                "'requires_review', 'draft', :u, now())",
                {
                    "id": uuid.uuid4(),
                    "ta": tenant_a,
                    "opp": opp_cs["id"],
                    "stu": stu_cs1_id,
                    "dept": dept_cs,
                    "prog": prog_cs,
                    "u": plc_uid,
                },
                "PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_REQUIRED",
            )
            # 2b. Direct SQL INSERT forging verification notes -> rejected
            await _expect_sql_fail(
                "INSERT INTO placement_applications "
                "(id, tenant_id, application_number, opportunity_id, student_id, "
                "department_id, program_id, eligibility_status, status, "
                "eligibility_verification_notes) "
                "VALUES (:id, :ta, 'PLC-SQL-003', :opp, :stu, :dept, :prog, "
                "'requires_review', 'draft', 'Pre-forged notes')",
                {
                    "id": uuid.uuid4(),
                    "ta": tenant_a,
                    "opp": opp_cs["id"],
                    "stu": stu_cs1_id,
                    "dept": dept_cs,
                    "prog": prog_cs,
                },
                "PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_REQUIRED",
            )

            # 3. API preview + draft create + submit stay fail-closed (requires_review)
            prev_resp = (
                await cs1_c.get(f"/api/v1/placement/me/eligibility?opportunity_id={opp_cs['id']}")
            ).json()
            assert prev_resp["preliminary_status"] == "eligible"
            assert prev_resp["eligibility_status"] == "requires_review"
            assert prev_resp["requires_staff_verification"] is True
            assert prev_resp["can_submit_application"] is True

            draft_cs1 = (
                await cs1_c.post(
                    "/api/v1/placement/me/applications",
                    json={"opportunity_id": opp_cs["id"], "submit_immediately": False},
                )
            ).json()
            assert draft_cs1["eligibility_status"] == "requires_review"
            assert draft_cs1["is_eligibility_verified"] is False
            assert draft_cs1["pending_staff_verification"] is True
            assert draft_cs1["evaluated_criteria"]["preliminary_eligibility_status"] == "eligible"

            sub_cs1 = (
                await cs1_c.post(f"/api/v1/placement/me/applications/{draft_cs1['id']}/submit")
            ).json()
            assert sub_cs1["status"] == "submitted"
            assert sub_cs1["eligibility_status"] == "requires_review"
            assert sub_cs1["is_eligibility_verified"] is False

            # 4. Ineligible draft remains ineligible and cannot be submitted
            me_draft = (
                await me1_c.post(
                    "/api/v1/placement/me/applications",
                    json={"opportunity_id": opp_cs["id"], "submit_immediately": False},
                )
            ).json()
            assert me_draft["eligibility_status"] == "ineligible"
            assert me_draft["status"] == "draft"
            r_me_sub = await me1_c.post(
                f"/api/v1/placement/me/applications/{me_draft['id']}/submit"
            )
            assert r_me_sub.status_code == 409
            assert r_me_sub.json()["code"] == "PLACEMENT_STUDENT_INELIGIBLE"

            # 5. Missing CGPA metric yields requires_review (not auto-rejected)
            app_cgpa = (
                await cs2_c.post(
                    "/api/v1/placement/me/applications",
                    json={"opportunity_id": opp_cgpa["id"], "submit_immediately": True},
                )
            ).json()
            assert app_cgpa["eligibility_status"] == "requires_review"
            assert app_cgpa["status"] == "submitted"

            # ---- B. Verification Metadata Immutability & Memberships (Items 6-13) ----
            # 6. Legitimate staff verification succeeds
            v_cs1 = await plc_c.post(
                f"/api/v1/placement/applications/{sub_cs1['id']}/verify-eligibility",
                json={"eligibility_status": "eligible", "notes": "Verified standing cleanly."},
            )
            assert v_cs1.status_code == 200, v_cs1.text
            assert v_cs1.json()["eligibility_status"] == "eligible"
            assert v_cs1.json()["is_eligibility_verified"] is True

            # Unchanged eligibility via API cleanly rejected with 409 PLACEMENT_ELIGIBILITY_UNCHANGED  # noqa: E501
            r_unchanged = await plc_c.post(
                f"/api/v1/placement/applications/{sub_cs1['id']}/verify-eligibility",
                json={"eligibility_status": "eligible", "notes": "Attempt duplicate unchanged."},
            )
            assert r_unchanged.status_code == 409
            assert r_unchanged.json()["code"] == "PLACEMENT_ELIGIBILITY_UNCHANGED"

            # 7. Direct SQL: replace verifier without changing eligibility -> rejected
            await _expect_sql_fail(
                "UPDATE placement_applications SET eligibility_verified_by_user_id = :u "
                "WHERE id = :id",
                {"u": plc2_uid, "id": sub_cs1["id"]},
                "PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_IMMUTABLE",
            )
            # 8. Direct SQL: rewrite timestamp without changing eligibility -> rejected
            await _expect_sql_fail(
                "UPDATE placement_applications "
                "SET eligibility_verified_at = now() + interval '1 day' "
                "WHERE id = :id",
                {"id": sub_cs1["id"]},
                "PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_IMMUTABLE",
            )
            # 9. Direct SQL: rewrite notes without changing eligibility -> rejected
            await _expect_sql_fail(
                "UPDATE placement_applications "
                "SET eligibility_verification_notes = 'Rewritten memo' "
                "WHERE id = :id",
                {"id": sub_cs1["id"]},
                "PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_IMMUTABLE",
            )
            # 10a. Direct SQL: clear verifier metadata -> rejected
            await _expect_sql_fail(
                "UPDATE placement_applications SET eligibility_verified_by_user_id = NULL, "
                "eligibility_verified_at = NULL, eligibility_verification_notes = NULL "
                "WHERE id = :id",
                {"id": sub_cs1["id"]},
                "PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_IMMUTABLE",
            )
            # 10b. Direct SQL: inject verifier metadata on unverified app -> rejected
            await _expect_sql_fail(
                "UPDATE placement_applications SET eligibility_verified_by_user_id = :u, "
                "eligibility_verified_at = now(), eligibility_verification_notes = 'Injected' "
                "WHERE id = :id",
                {"u": plc_uid, "id": app_cgpa["id"]},
                "PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_IMMUTABLE",
            )

            # 11. Self-verification rejected via direct SQL (student verifying own app_cgpa)
            await _expect_sql_fail(
                "UPDATE placement_applications SET eligibility_status = 'eligible', "
                "eligibility_verified_by_user_id = :u, eligibility_verified_at = now(), "
                "eligibility_verification_notes = 'Student self verify' WHERE id = :id",
                {"u": stu_cs2_uid, "id": app_cgpa["id"]},
                "PLACEMENT_SELF_ELIGIBILITY_VERIFICATION_FORBIDDEN",
            )
            # 12a. Cross-tenant membership rejected
            await _expect_sql_fail(
                "UPDATE placement_applications SET eligibility_status = 'eligible', "
                "eligibility_verified_by_user_id = :u, eligibility_verified_at = now(), "
                "eligibility_verification_notes = 'Beta staff verify' WHERE id = :id",
                {"u": plc_b_uid, "id": app_cgpa["id"]},
                "PLACEMENT_INVALID_VERIFIER_MEMBERSHIP",
            )
            # 12b. Suspended membership rejected
            await _expect_sql_fail(
                "UPDATE placement_applications SET eligibility_status = 'eligible', "
                "eligibility_verified_by_user_id = :u, eligibility_verified_at = now(), "
                "eligibility_verification_notes = 'Suspended staff verify' WHERE id = :id",
                {"u": plc_susp_uid, "id": app_cgpa["id"]},
                "PLACEMENT_INVALID_VERIFIER_MEMBERSHIP",
            )
            # 12c. Expired active membership (ends_at <= now()) rejected
            await _expect_sql_fail(
                "UPDATE placement_applications SET eligibility_status = 'eligible', "
                "eligibility_verified_by_user_id = :u, eligibility_verified_at = now(), "
                "eligibility_verification_notes = 'Expired staff verify' WHERE id = :id",
                {"u": plc_exp_uid, "id": app_cgpa["id"]},
                "PLACEMENT_INVALID_VERIFIER_MEMBERSHIP",
            )

            # 13. Valid subsequent eligibility decision (eligible -> ineligible) auto-rejects
            # and preserves BOTH audit events in append-only history
            v_subseq = await plc2_c.post(
                f"/api/v1/placement/applications/{sub_cs1['id']}/verify-eligibility",
                json={
                    "eligibility_status": "ineligible",
                    "notes": "Post-audit review found ineligible enrollment.",
                },
            )
            assert v_subseq.status_code == 200, v_subseq.text
            assert v_subseq.json()["eligibility_status"] == "ineligible"
            assert v_subseq.json()["status"] == "rejected"

            # Item 23 check: real old/new statuses in audit + history preserved cleanly
            async with app_db.tenant_session(ctx_a) as sa_aud:
                aud_rows = (
                    await sa_aud.execute(
                        text(
                            "SELECT actor_user_id, previous_value_json, new_value_json, reason "
                            "FROM placement_audit_events "
                            "WHERE entity_type = 'application' AND entity_id = :id "
                            "AND action = 'application_eligibility_verified' "
                            "ORDER BY created_at ASC"
                        ),
                        {"id": sub_cs1["id"]},
                    )
                ).all()
                assert len(aud_rows) == 2
                assert aud_rows[0][0] == plc_uid
                assert aud_rows[0][1] == {
                    "eligibility_status": "requires_review",
                    "status": "submitted",
                }
                assert aud_rows[0][2] == {"eligibility_status": "eligible", "status": "submitted"}
                assert aud_rows[0][3] == "Verified standing cleanly."

                assert aud_rows[1][0] == plc2_uid
                assert aud_rows[1][1] == {"eligibility_status": "eligible", "status": "submitted"}
                assert aud_rows[1][2] == {"eligibility_status": "ineligible", "status": "rejected"}
                assert aud_rows[1][3] == "Post-audit review found ineligible enrollment."

            # ---- C. Audit Snapshot Integrity (Items 14-24) ----
            # Seed second submitted requires_review app for cs2 on opp_cs
            app_cs2_sub = (
                await cs2_c.post(
                    "/api/v1/placement/me/applications",
                    json={"opportunity_id": opp_cs["id"], "submit_immediately": True},
                )
            ).json()

            async def _expect_commit_audit_fail(
                audit_insert_sql: str | None,
                audit_params: dict[str, object],
                *,
                marker: str = "PLACEMENT_ELIGIBILITY_AUDIT_REQUIRED",
                new_elig: str = "eligible",
                new_status: str = "submitted",
                notes: str = "Expected matching reason",
                target_app_id: str = app_cs2_sub["id"],
            ) -> None:
                async with app_db.tenant_session(ctx_a) as sa_t:
                    await sa_t.execute(
                        text(
                            "UPDATE placement_applications "
                            "SET eligibility_status = :ne, status = :ns, "
                            "eligibility_verified_by_user_id = :u, "
                            "eligibility_verified_at = now(), "
                            "eligibility_verification_notes = :notes "
                            "WHERE id = :aid"
                        ),
                        {
                            "ne": new_elig,
                            "ns": new_status,
                            "u": plc_uid,
                            "notes": notes,
                            "aid": target_app_id,
                        },
                    )
                    if audit_insert_sql is not None:
                        await sa_t.execute(text(audit_insert_sql), audit_params)
                    with pytest.raises(DBAPIError) as exc_info:
                        await sa_t.commit()
                    assert marker in _extract_pg_err(exc_info.value)[2], (
                        f"Expected {marker}, got {_extract_pg_err(exc_info.value)}"
                    )
                    await sa_t.rollback()

            base_prev = '{"eligibility_status": "requires_review", "status": "submitted"}'
            base_new = '{"eligibility_status": "eligible", "status": "submitted"}'

            # 14. Missing audit event
            await _expect_commit_audit_fail(None, {})
            # 15. Wrong actor
            await _expect_commit_audit_fail(
                "INSERT INTO placement_audit_events "
                "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                "previous_value_json, new_value_json, reason) VALUES "
                "(:id, :ta, 'application', :eid, :actor, 'application_eligibility_verified', "
                "CAST(:prev AS jsonb), CAST(:new AS jsonb), :reason)",
                {
                    "id": uuid.uuid4(),
                    "ta": tenant_a,
                    "eid": app_cs2_sub["id"],
                    "actor": plc2_uid,  # wrong actor!
                    "prev": base_prev,
                    "new": base_new,
                    "reason": "Expected matching reason",
                },
            )
            # 16a. Wrong entity_id
            await _expect_commit_audit_fail(
                "INSERT INTO placement_audit_events "
                "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                "previous_value_json, new_value_json, reason) VALUES "
                "(:id, :ta, 'application', :eid, :actor, 'application_eligibility_verified', "
                "CAST(:prev AS jsonb), CAST(:new AS jsonb), :reason)",
                {
                    "id": uuid.uuid4(),
                    "ta": tenant_a,
                    "eid": app_cgpa["id"],  # wrong entity!
                    "actor": plc_uid,
                    "prev": base_prev,
                    "new": base_new,
                    "reason": "Expected matching reason",
                },
            )
            # 16b. Wrong entity_type ('offer' instead of 'application')
            await _expect_commit_audit_fail(
                "INSERT INTO placement_audit_events "
                "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                "previous_value_json, new_value_json, reason) VALUES "
                "(:id, :ta, 'offer', :eid, :actor, 'application_eligibility_verified', "
                "CAST(:prev AS jsonb), CAST(:new AS jsonb), :reason)",
                {
                    "id": uuid.uuid4(),
                    "ta": tenant_a,
                    "eid": app_cs2_sub["id"],
                    "actor": plc_uid,
                    "prev": base_prev,
                    "new": base_new,
                    "reason": "Expected matching reason",
                },
            )
            # 16c. Audit event in DIFFERENT tenant (inserted cleanly in Tenant B)
            async with app_db.tenant_session(ctx_b) as sb_aud:
                await sb_aud.execute(
                    text(
                        "INSERT INTO placement_audit_events "
                        "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                        "previous_value_json, new_value_json, reason) VALUES "
                        "(:id, :tb, 'application', :eid, :actor, "
                        "'application_eligibility_verified', "
                        "CAST(:prev AS jsonb), CAST(:new AS jsonb), :reason)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "tb": tenant_b,
                        "eid": app_cs2_sub["id"],
                        "actor": plc_uid,
                        "prev": base_prev,
                        "new": base_new,
                        "reason": "Expected matching reason",
                    },
                )
            # 17. Wrong previous eligibility status
            await _expect_commit_audit_fail(
                "INSERT INTO placement_audit_events "
                "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                "previous_value_json, new_value_json, reason) VALUES "
                "(:id, :ta, 'application', :eid, :actor, 'application_eligibility_verified', "
                "CAST(:prev AS jsonb), CAST(:new AS jsonb), :reason)",
                {
                    "id": uuid.uuid4(),
                    "ta": tenant_a,
                    "eid": app_cs2_sub["id"],
                    "actor": plc_uid,
                    "prev": '{"eligibility_status": "ineligible", "status": "submitted"}',
                    "new": base_new,
                    "reason": "Expected matching reason",
                },
            )
            # 18. Wrong new eligibility status
            await _expect_commit_audit_fail(
                "INSERT INTO placement_audit_events "
                "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                "previous_value_json, new_value_json, reason) VALUES "
                "(:id, :ta, 'application', :eid, :actor, 'application_eligibility_verified', "
                "CAST(:prev AS jsonb), CAST(:new AS jsonb), :reason)",
                {
                    "id": uuid.uuid4(),
                    "ta": tenant_a,
                    "eid": app_cs2_sub["id"],
                    "actor": plc_uid,
                    "prev": base_prev,
                    "new": '{"eligibility_status": "requires_review", "status": "submitted"}',
                    "reason": "Expected matching reason",
                },
            )
            # 19a. Wrong previous status (spoofing 'draft' when OLD.status was 'submitted')
            await _expect_commit_audit_fail(
                "INSERT INTO placement_audit_events "
                "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                "previous_value_json, new_value_json, reason) VALUES "
                "(:id, :ta, 'application', :eid, :actor, 'application_eligibility_verified', "
                "CAST(:prev AS jsonb), CAST(:new AS jsonb), :reason)",
                {
                    "id": uuid.uuid4(),
                    "ta": tenant_a,
                    "eid": app_cs2_sub["id"],
                    "actor": plc_uid,
                    "prev": '{"eligibility_status": "requires_review", "status": "draft"}',
                    "new": base_new,
                    "reason": "Expected matching reason",
                },
            )
            # 19b. Wrong new application status & generic incomplete event
            await _expect_commit_audit_fail(
                "INSERT INTO placement_audit_events "
                "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                "previous_value_json, new_value_json, reason) VALUES "
                "(:id, :ta, 'application', :eid, :actor, 'application_eligibility_verified', "
                "CAST(:prev AS jsonb), CAST(:new AS jsonb), :reason)",
                {
                    "id": uuid.uuid4(),
                    "ta": tenant_a,
                    "eid": app_cs2_sub["id"],
                    "actor": plc_uid,
                    "prev": base_prev,
                    "new": '{"eligibility_status": "eligible", "status": "shortlisted"}',
                    "reason": "Expected matching reason",
                },
            )
            await _expect_commit_audit_fail(
                "INSERT INTO placement_audit_events "
                "(id, tenant_id, entity_type, entity_id, actor_user_id, action, reason) VALUES "
                "(:id, :ta, 'application', :eid, :actor, "
                "'application_eligibility_verified', :reason)",
                {
                    "id": uuid.uuid4(),
                    "ta": tenant_a,
                    "eid": app_cs2_sub["id"],
                    "actor": plc_uid,
                    "reason": "Expected matching reason",
                },
            )
            # 20. Mismatched verification reason
            await _expect_commit_audit_fail(
                "INSERT INTO placement_audit_events "
                "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                "previous_value_json, new_value_json, reason) VALUES "
                "(:id, :ta, 'application', :eid, :actor, 'application_eligibility_verified', "
                "CAST(:prev AS jsonb), CAST(:new AS jsonb), :reason)",
                {
                    "id": uuid.uuid4(),
                    "ta": tenant_a,
                    "eid": app_cs2_sub["id"],
                    "actor": plc_uid,
                    "prev": base_prev,
                    "new": base_new,
                    "reason": "Completely different fabricated reason",
                },
            )

            # 21. Audit event inserted in an EARLIER committed transaction (stale created_txid)
            async with app_db.tenant_session(ctx_a) as sa_old_tx:
                await sa_old_tx.execute(
                    text(
                        "INSERT INTO placement_audit_events "
                        "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                        "previous_value_json, new_value_json, reason) VALUES "
                        "(:id, :ta, 'application', :eid, :actor, "
                        "'application_eligibility_verified', "
                        "CAST(:prev AS jsonb), CAST(:new AS jsonb), :reason)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ta": tenant_a,
                        "eid": app_cs2_sub["id"],
                        "actor": plc_uid,
                        "prev": base_prev,
                        "new": base_new,
                        "reason": "Expected matching reason",
                    },
                )
            await _expect_commit_audit_fail(None, {})

            # 24. Rollback leaves zero partial state changes on app_cs2_sub
            async with app_db.tenant_session(ctx_a) as sa_chk:
                row_chk = (
                    await sa_chk.execute(
                        text(
                            "SELECT eligibility_status, status, eligibility_verified_by_user_id, "
                            "eligibility_verified_at, eligibility_verification_notes "
                            "FROM placement_applications WHERE id = :id"
                        ),
                        {"id": app_cs2_sub["id"]},
                    )
                ).one()
                assert row_chk == ("requires_review", "submitted", None, None, None)

            # 22. Same-transaction audit inserted BEFORE the UPDATE succeeds cleanly!
            async with app_db.tenant_session(ctx_a) as sa_ok_order:
                await sa_ok_order.execute(
                    text(
                        "INSERT INTO placement_audit_events "
                        "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                        "previous_value_json, new_value_json, reason) VALUES "
                        "(:id, :ta, 'application', :eid, :actor, "
                        "'application_eligibility_verified', "
                        "CAST(:prev AS jsonb), CAST(:new AS jsonb), :reason)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ta": tenant_a,
                        "eid": app_cs2_sub["id"],
                        "actor": plc_uid,
                        "prev": base_prev,
                        "new": base_new,
                        "reason": "Audit inserted before update",
                    },
                )
                await sa_ok_order.execute(
                    text(
                        "UPDATE placement_applications "
                        "SET eligibility_status = 'eligible', "
                        "eligibility_verified_by_user_id = :u, eligibility_verified_at = now(), "
                        "eligibility_verification_notes = 'Audit inserted before update' "
                        "WHERE id = :aid"
                    ),
                    {"u": plc_uid, "aid": app_cs2_sub["id"]},
                )

            # ---- D. Deterministic Concurrency: Membership Revocation vs Verification ----
            # Case D1: Admin TX1 locks plc2 membership FOR UPDATE -> TX2 blocks on Lock ->
            # Admin TX1 revokes -> TX2 unblocks & fails PLACEMENT_INVALID_VERIFIER_MEMBERSHIP
            tx1_locked = asyncio.Event()
            release_tx1 = asyncio.Event()

            async def _admin_revoke_first() -> None:
                async with app_db.tenant_session(ctx_a) as sa1:
                    await sa1.execute(
                        text(
                            "SELECT id FROM institutional_memberships "
                            "WHERE id = :mid AND tenant_id = :ta FOR UPDATE"
                        ),
                        {"mid": plc2_mem_id, "ta": tenant_a},
                    )
                    tx1_locked.set()
                    await release_tx1.wait()
                    await sa1.execute(
                        text(
                            "UPDATE institutional_memberships "
                            "SET status = 'revoked', revoked_at = now() WHERE id = :mid"
                        ),
                        {"mid": plc2_mem_id},
                    )

            async def _placement_verify_blocked() -> str:
                await tx1_locked.wait()
                async with app_db.tenant_session(ctx_a) as sa2:
                    pid2 = int((await sa2.execute(text("SELECT pg_backend_pid()"))).scalar_one())

                    async def _observer() -> None:
                        await _wait_for_pg_lock_waiter(app_db, backend_pid=pid2)
                        release_tx1.set()

                    obs_task = asyncio.create_task(_observer())
                    try:
                        await sa2.execute(
                            text(
                                "UPDATE placement_applications "
                                "SET eligibility_status = 'eligible', "
                                "eligibility_verified_by_user_id = :u, "
                                "eligibility_verified_at = now(), "
                                "eligibility_verification_notes = 'Race after revoke' "
                                "WHERE id = :aid"
                            ),
                            {"u": plc2_uid, "aid": app_cgpa["id"]},
                        )
                        return "unexpected_success"
                    except DBAPIError as exc:
                        await sa2.rollback()
                        return _extract_pg_err(exc)[2]
                    finally:
                        await obs_task

            _, tx2_err = await asyncio.gather(_admin_revoke_first(), _placement_verify_blocked())
            assert "PLACEMENT_INVALID_VERIFIER_MEMBERSHIP" in tx2_err, tx2_err

            # Case D2: Placement TX1 verifies with active plc1 membership (holds FOR SHARE on im) ->
            # Admin TX2 attempts to suspend plc1 membership -> TX2 blocks until TX1 commits cleanly!
            async with app_db.tenant_session(ctx_a) as sa_lookup:
                plc1_mem_id = (
                    await sa_lookup.execute(
                        text(
                            "SELECT id FROM institutional_memberships "
                            "WHERE tenant_id = :ta AND user_id = :u AND status = 'active'"
                        ),
                        {"ta": tenant_a, "u": plc_uid},
                    )
                ).scalar_one()

            verify_locked = asyncio.Event()
            release_verify = asyncio.Event()

            async def _placement_verify_first() -> None:
                async with app_db.tenant_session(ctx_a) as sa_v:
                    await sa_v.execute(
                        text(
                            "UPDATE placement_applications "
                            "SET eligibility_status = 'eligible', "
                            "eligibility_verified_by_user_id = :u, "
                            "eligibility_verified_at = now(), "
                            "eligibility_verification_notes = 'Active before suspend' "
                            "WHERE id = :aid"
                        ),
                        {"u": plc_uid, "aid": app_cgpa["id"]},
                    )
                    await sa_v.execute(
                        text(
                            "INSERT INTO placement_audit_events "
                            "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                            "previous_value_json, new_value_json, reason) VALUES "
                            "(:id, :ta, 'application', :eid, :actor, "
                            "'application_eligibility_verified', "
                            'CAST(\'{"eligibility_status": "requires_review", '
                            '"status": "submitted"}\' AS jsonb), '
                            'CAST(\'{"eligibility_status": "eligible", '
                            '"status": "submitted"}\' AS jsonb), '
                            "'Active before suspend')"
                        ),
                        {
                            "id": uuid.uuid4(),
                            "ta": tenant_a,
                            "eid": app_cgpa["id"],
                            "actor": plc_uid,
                        },
                    )
                    verify_locked.set()
                    await release_verify.wait()

            async def _admin_suspend_second() -> None:
                await verify_locked.wait()
                async with app_db.tenant_session(ctx_a) as sa_s:
                    pid_s = int((await sa_s.execute(text("SELECT pg_backend_pid()"))).scalar_one())

                    async def _observer_s() -> None:
                        await _wait_for_pg_lock_waiter(app_db, backend_pid=pid_s)
                        release_verify.set()

                    obs_s = asyncio.create_task(_observer_s())
                    try:
                        await sa_s.execute(
                            text(
                                "UPDATE institutional_memberships "
                                "SET status = 'suspended', suspended_at = now() "
                                "WHERE id = :mid AND tenant_id = :ta"
                            ),
                            {"mid": plc1_mem_id, "ta": tenant_a},
                        )
                    finally:
                        await obs_s

            await asyncio.gather(_placement_verify_first(), _admin_suspend_second())
            async with app_db.tenant_session(ctx_a) as sa_final:
                v_row = (
                    await sa_final.execute(
                        text(
                            "SELECT eligibility_status, eligibility_verified_by_user_id "
                            "FROM placement_applications WHERE id = :id"
                        ),
                        {"id": app_cgpa["id"]},
                    )
                ).one()
                assert v_row == ("eligible", plc_uid)
                m_row = (
                    await sa_final.execute(
                        text("SELECT status FROM institutional_memberships WHERE id = :id"),
                        {"id": plc1_mem_id},
                    )
                ).scalar_one()
                assert m_row == "suspended"

            # ---- E. Migration 20261227_0027 -> 20261227_0026 -> 20261227_0027 round-trip ----
            _run_alembic(migration_url, "downgrade", "20261227_0026")
            _run_alembic(migration_url, "upgrade", "head")
    finally:
        await app_db.dispose()
        await mig_db.dispose()


@pytest.mark.asyncio
async def test_placement_019t_verifier_permission_and_scope_db_enforcement() -> None:
    """
    CAMPUSOS-019T direct-SQL (`campusos_app`) verifier authorization & locking suite:
    1-3. Allowed verifiers: university_admin (INSTITUTION), placement_staff (INSTITUTION),
         department_head (DEPARTMENT matching NEW.department_id).
    4-13. Denied verifiers: student, faculty, registrar, cross-dept HOD, no-role membership,
          combined non-authorizing roles (registrar INSTITUTION + ME HOD DEPARTMENT),
          suspended/expired/cross-tenant memberships, and self-verifying applicant even when
          holding an institutional placement_staff binding.
    14-19. Concurrent role-assignment revocation & membership revocation locking (`FOR SHARE OF
           mra` / `FOR SHARE` vs `FOR UPDATE`), provenance immutability, deferred audit snapshot,
           subsequent ineligible auto-reject correction, rollback atomicity, and `0028 -> 0027 ->
           0028` migration round-trip restoring exact pre-0028 behavior.
    """
    runtime_url, migration_url = _require_live_postgres_settings()
    _run_alembic(migration_url, "upgrade", "head")

    app_settings = Settings(
        APP_ENV="test",
        TEST_DATABASE_URL=runtime_url,
        TEST_MIGRATION_DATABASE_URL=migration_url,
        SESSION_SECRET=TEST_SECRET,
        SESSION_COOKIE_SECURE=False,
        DB_POOL_SIZE=12,
        DB_MAX_OVERFLOW=4,
        DB_STATEMENT_CACHE_SIZE=0,
    )
    app_db = DatabaseManager(app_settings)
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
        await _truncate_all(mig_db)

        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        dept_cs = uuid.uuid4()
        dept_me = uuid.uuid4()
        dept_b = uuid.uuid4()
        prog_cs = uuid.uuid4()
        prog_me = uuid.uuid4()
        year_a = uuid.uuid4()
        course_cs = uuid.uuid4()

        admin_uid = uuid.uuid4()
        plc_uid = uuid.uuid4()
        plc_race_uid = uuid.uuid4()
        hod_cs_uid = uuid.uuid4()
        hod_me_uid = uuid.uuid4()
        fac_uid = uuid.uuid4()
        reg_uid = uuid.uuid4()
        norole_uid = uuid.uuid4()
        combo_bad_uid = uuid.uuid4()
        susp_uid = uuid.uuid4()
        exp_uid = uuid.uuid4()
        plc_b_uid = uuid.uuid4()
        stu_cs1_uid = uuid.uuid4()
        stu_cs2_uid = uuid.uuid4()
        stu_cs3_uid = uuid.uuid4()

        stu_cs1_id = uuid.uuid4()
        stu_cs2_id = uuid.uuid4()
        stu_cs3_id = uuid.uuid4()

        now = datetime.now(UTC)
        pw_hash = Argon2PasswordService().hash_password("CampusOS19T2026!")

        async with mig_db.unscoped_session() as s:
            await s.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'Alpha Univ 19T', 'alpha-19t', 'IN', 'active'), "
                    "(:tb, 'Beta Univ 19T', 'beta-19t', 'IN', 'active')"
                ),
                {"ta": tenant_a, "tb": tenant_b},
            )
            for uid, em, fn in (
                (admin_uid, "admin@alpha19t.edu", "University Admin"),
                (plc_uid, "plc@alpha19t.edu", "Placement Staff"),
                (plc_race_uid, "plcrace@alpha19t.edu", "Placement Race"),
                (hod_cs_uid, "hodcs@alpha19t.edu", "HOD CS"),
                (hod_me_uid, "hodme@alpha19t.edu", "HOD ME"),
                (fac_uid, "fac@alpha19t.edu", "Faculty Member"),
                (reg_uid, "reg@alpha19t.edu", "Registrar Alpha"),
                (norole_uid, "norole@alpha19t.edu", "Member Without Role"),
                (combo_bad_uid, "combo@alpha19t.edu", "Registrar Plus ME HOD"),
                (susp_uid, "susp@alpha19t.edu", "Suspended Placement"),
                (exp_uid, "exp@alpha19t.edu", "Expired Placement"),
                (plc_b_uid, "plc@beta19t.edu", "Placement Beta"),
                (stu_cs1_uid, "cs1@alpha19t.edu", "CS Student One"),
                (stu_cs2_uid, "cs2@alpha19t.edu", "CS Student Two"),
                (stu_cs3_uid, "cs3@alpha19t.edu", "CS Student Three"),
            ):
                await s.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:id, :em, :fn, 'active', true)"
                    ),
                    {"id": uid, "em": em, "fn": fn},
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

        ctx_a = TenantContext(tenant_id=tenant_a, tenant_slug="alpha-19t", source="test")
        ctx_b = TenantContext(tenant_id=tenant_b, tenant_slug="beta-19t", source="test")

        plc_mem_id = uuid.uuid4()
        plc_race_mra_id = uuid.uuid4()
        plc_race_mem_id = uuid.uuid4()
        hod_cs_mra_id = uuid.uuid4()

        async with app_db.tenant_session(ctx_a) as sa:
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
                    "INSERT INTO programs (id, tenant_id, department_id, name, code, "
                    "degree_type, duration_semesters, status) VALUES "
                    "(:pcs, :ta, :dcs, 'BTech CS', 'BTCSE', 'undergraduate', 8, 'active'), "
                    "(:pme, :ta, :dme, 'BTech ME', 'BTME', 'undergraduate', 8, 'active')"
                ),
                {"pcs": prog_cs, "pme": prog_me, "ta": tenant_a, "dcs": dept_cs, "dme": dept_me},
            )
            await sa.execute(
                text(
                    "INSERT INTO academic_years (id, tenant_id, name, code, start_date, "
                    "end_date, status) VALUES "
                    "(:y, :ta, 'AY 2026-27', 'AY26T', '2026-07-01', '2027-06-30', 'active')"
                ),
                {"y": year_a, "ta": tenant_a},
            )
            await sa.execute(
                text(
                    "INSERT INTO courses (id, tenant_id, department_id, code, title, "
                    "credits, course_type, status) VALUES "
                    "(:c, :ta, :dcs, 'CS101', 'Algorithms', 4.0, 'core', 'active')"
                ),
                {"c": course_cs, "ta": tenant_a, "dcs": dept_cs},
            )

            memberships_cfg: list[
                tuple[
                    uuid.UUID,
                    str,
                    datetime | None,
                    uuid.UUID | None,
                    list[tuple[uuid.UUID | None, str, str, uuid.UUID | None]],
                ]
            ] = [
                (
                    admin_uid,
                    "active",
                    None,
                    None,
                    [(None, "university_admin", "INSTITUTION", None)],
                ),
                (
                    plc_uid,
                    "active",
                    None,
                    plc_mem_id,
                    [(None, "placement_staff", "INSTITUTION", None)],
                ),
                (
                    plc_race_uid,
                    "active",
                    None,
                    plc_race_mem_id,
                    [(plc_race_mra_id, "placement_staff", "INSTITUTION", None)],
                ),
                (
                    hod_cs_uid,
                    "active",
                    None,
                    None,
                    [(hod_cs_mra_id, "department_head", "DEPARTMENT", dept_cs)],
                ),
                (
                    hod_me_uid,
                    "active",
                    None,
                    None,
                    [(None, "department_head", "DEPARTMENT", dept_me)],
                ),
                (fac_uid, "active", None, None, [(None, "faculty", "COURSE", course_cs)]),
                (reg_uid, "active", None, None, [(None, "registrar", "INSTITUTION", None)]),
                (norole_uid, "active", None, None, []),
                (
                    combo_bad_uid,
                    "active",
                    None,
                    None,
                    [
                        (None, "registrar", "INSTITUTION", None),
                        (None, "department_head", "DEPARTMENT", dept_me),
                    ],
                ),
                (
                    susp_uid,
                    "suspended",
                    None,
                    None,
                    [(None, "placement_staff", "INSTITUTION", None)],
                ),
                (
                    exp_uid,
                    "active",
                    now - timedelta(hours=2),
                    None,
                    [(None, "placement_staff", "INSTITUTION", None)],
                ),
                (
                    stu_cs1_uid,
                    "active",
                    None,
                    None,
                    [
                        (None, "student", "SELF", stu_cs1_uid),
                        # Deliberately ALSO grant placement_staff so Test 13 proves
                        # self-verification stays blocked regardless of admin role!
                        (None, "placement_staff", "INSTITUTION", None),
                    ],
                ),
                (stu_cs2_uid, "active", None, None, [(None, "student", "SELF", stu_cs2_uid)]),
                (stu_cs3_uid, "active", None, None, [(None, "student", "SELF", stu_cs3_uid)]),
            ]

            for uid, mstatus, ends_at, mid_override, bindings in memberships_cfg:
                mid = mid_override or uuid.uuid4()
                await sa.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, ends_at, approved_at) "
                        "VALUES (:id, :ta, :u, :ms, :now, :end, :now)"
                    ),
                    {
                        "id": mid,
                        "ta": tenant_a,
                        "u": uid,
                        "ms": mstatus,
                        "now": now - timedelta(days=1),
                        "end": ends_at,
                    },
                )
                for mra_id, rk, stype, scid in bindings:
                    await sa.execute(
                        text(
                            "INSERT INTO membership_role_assignments "
                            "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                            "VALUES (:id, :ta, :mid, :rid, :st, :sid)"
                        ),
                        {
                            "id": mra_id or uuid.uuid4(),
                            "ta": tenant_a,
                            "mid": mid,
                            "rid": roles[rk],
                            "st": stype,
                            "sid": scid,
                        },
                    )

            # Admissions + SIS conversion for CS1, CS2, CS3
            cyc_id = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO admission_cycles "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                    "application_open_date, application_close_date, status) VALUES "
                    "(:id, :ta, :y, 'Intake 2026', 'INT19T', '2026-01-01', '2027-06-30', "
                    "'2026-01-01', '2027-06-30', 'open')"
                ),
                {"id": cyc_id, "ta": tenant_a, "y": year_a},
            )
            await sa.execute(
                text(
                    "INSERT INTO admission_cycle_programs "
                    "(id, tenant_id, cycle_id, program_id) VALUES (:id, :ta, :cid, :pcs)"
                ),
                {"id": uuid.uuid4(), "ta": tenant_a, "cid": cyc_id, "pcs": prog_cs},
            )
            for idx, (sid, uid, full_n, snum) in enumerate(
                (
                    (stu_cs1_id, stu_cs1_uid, "CS Student One", "STU-2026-800001"),
                    (stu_cs2_id, stu_cs2_uid, "CS Student Two", "STU-2026-800002"),
                    (stu_cs3_id, stu_cs3_uid, "CS Student Three", "STU-2026-800003"),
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
                    {"id": aplt_id, "ta": tenant_a, "fn": full_n, "em": f"t19_{idx}@ex.org"},
                )
                await sa.execute(
                    text(
                        "INSERT INTO applications "
                        "(id, tenant_id, application_number, cycle_id, applicant_id, "
                        "program_id, status) VALUES "
                        "(:id, :ta, :ano, :cid, :aplt, :pid, 'approved')"
                    ),
                    {
                        "id": appl_id,
                        "ta": tenant_a,
                        "ano": f"APP19T-{idx}",
                        "cid": cyc_id,
                        "aplt": aplt_id,
                        "pid": prog_cs,
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO students (id, tenant_id, student_number, "
                        "admission_application_id, applicant_id, user_id, preferred_name, "
                        "status, enrolled_at) VALUES "
                        "(:id, :ta, :snum, :aid, :aplt, :uid, :fn, 'enrolled', :now)"
                    ),
                    {
                        "id": sid,
                        "ta": tenant_a,
                        "snum": snum,
                        "aid": appl_id,
                        "aplt": aplt_id,
                        "uid": uid,
                        "fn": full_n,
                        "now": now,
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO student_academic_associations "
                        "(id, tenant_id, student_id, academic_year_id, program_id, "
                        "department_id, cohort_label, academic_status, is_primary, "
                        "effective_from) VALUES "
                        "(:id, :ta, :sid, :y, :pid, :did, '2026-2030', 'active', true, "
                        "'2026-07-01')"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ta": tenant_a,
                        "sid": sid,
                        "y": year_a,
                        "pid": prog_cs,
                        "did": dept_cs,
                    },
                )

        # Tenant B placement officer (active in Tenant B)
        async with app_db.tenant_session(ctx_b) as sb:
            await sb.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) "
                    "VALUES (:db, :tb, 'CS', 'Beta CS', 'active')"
                ),
                {"db": dept_b, "tb": tenant_b},
            )
            mb = uuid.uuid4()
            await sb.execute(
                text(
                    "INSERT INTO institutional_memberships "
                    "(id, tenant_id, user_id, status, starts_at, approved_at) "
                    "VALUES (:id, :tb, :u, 'active', :now, :now)"
                ),
                {"id": mb, "tb": tenant_b, "u": plc_b_uid, "now": now},
            )
            await sb.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                    "VALUES (:id, :tb, :mid, :rid, 'INSTITUTION', NULL)"
                ),
                {
                    "id": uuid.uuid4(),
                    "tb": tenant_b,
                    "mid": mb,
                    "rid": roles["placement_staff"],
                },
            )

        app = create_app(app_settings)
        app.state.db_manager = app_db

        open_at = (now - timedelta(hours=2)).isoformat()
        close_at = (now + timedelta(days=10)).isoformat()

        async with (
            _login(
                app, email="plc@alpha19t.edu", password="CampusOS19T2026!", tenant_id=tenant_a
            ) as plc_c,
            _login(
                app, email="cs1@alpha19t.edu", password="CampusOS19T2026!", tenant_id=tenant_a
            ) as cs1_c,
            _login(
                app, email="cs2@alpha19t.edu", password="CampusOS19T2026!", tenant_id=tenant_a
            ) as cs2_c,
            _login(
                app, email="cs3@alpha19t.edu", password="CampusOS19T2026!", tenant_id=tenant_a
            ) as cs3_c,
        ):
            emp = (
                await plc_c.post(
                    "/api/v1/placement/employers",
                    json={"name": "RBAC Security Corp", "industry": "Systems"},
                )
            ).json()
            opp = (
                await plc_c.post(
                    "/api/v1/placement/opportunities",
                    json={
                        "employer_id": emp["id"],
                        "department_id": str(dept_cs),
                        "title": "PostgreSQL Security Engineer",
                        "eligible_department_ids": [str(dept_cs)],
                        "eligible_program_ids": [str(prog_cs)],
                        "applications_open_at": open_at,
                        "applications_close_at": close_at,
                    },
                )
            ).json()
            assert (
                await plc_c.post(
                    f"/api/v1/placement/opportunities/{opp['id']}/transition",
                    json={"target_status": "open"},
                )
            ).status_code == 200

            app1 = (
                await cs1_c.post(
                    "/api/v1/placement/me/applications",
                    json={"opportunity_id": opp["id"], "submit_immediately": True},
                )
            ).json()
            app2 = (
                await cs2_c.post(
                    "/api/v1/placement/me/applications",
                    json={"opportunity_id": opp["id"], "submit_immediately": True},
                )
            ).json()
            app3 = (
                await cs3_c.post(
                    "/api/v1/placement/me/applications",
                    json={"opportunity_id": opp["id"], "submit_immediately": True},
                )
            ).json()
            assert app1["eligibility_status"] == "requires_review"
            assert app2["eligibility_status"] == "requires_review"
            assert app3["eligibility_status"] == "requires_review"

            async def _direct_sql_verify_pass(
                target_app_id: str,
                verifier_uid: uuid.UUID,
                *,
                new_elig: str,
                old_elig: str,
                new_status: str,
                old_status: str,
                notes: str,
            ) -> None:
                async with app_db.tenant_session(ctx_a) as sa_ok:
                    await sa_ok.execute(
                        text(
                            "UPDATE placement_applications "
                            "SET eligibility_status = :ne, status = :ns, "
                            "eligibility_verified_by_user_id = :u, "
                            "eligibility_verified_at = now(), "
                            "eligibility_verification_notes = :notes "
                            "WHERE id = :aid"
                        ),
                        {
                            "ne": new_elig,
                            "ns": new_status,
                            "u": verifier_uid,
                            "notes": notes,
                            "aid": target_app_id,
                        },
                    )
                    await sa_ok.execute(
                        text(
                            "INSERT INTO placement_audit_events "
                            "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                            "previous_value_json, new_value_json, reason) VALUES "
                            "(:id, :ta, 'application', :eid, :actor, "
                            "'application_eligibility_verified', "
                            "CAST(:prev AS jsonb), CAST(:new AS jsonb), :reason)"
                        ),
                        {
                            "id": uuid.uuid4(),
                            "ta": tenant_a,
                            "eid": target_app_id,
                            "actor": verifier_uid,
                            "prev": (
                                f'{{"eligibility_status": "{old_elig}", "status": "{old_status}"}}'
                            ),
                            "new": (
                                f'{{"eligibility_status": "{new_elig}", "status": "{new_status}"}}'
                            ),
                            "reason": notes,
                        },
                    )
                    if new_status != old_status:
                        await sa_ok.execute(
                            text(
                                "INSERT INTO placement_application_status_history "
                                "(id, tenant_id, application_id, from_status, to_status, "
                                "reason, actor_user_id) VALUES "
                                "(:id, :ta, :eid, :fs, :ts, :reason, :actor)"
                            ),
                            {
                                "id": uuid.uuid4(),
                                "ta": tenant_a,
                                "eid": target_app_id,
                                "fs": old_status,
                                "ts": new_status,
                                "reason": notes,
                                "actor": verifier_uid,
                            },
                        )

            async def _direct_sql_verify_fail(
                target_app_id: str,
                verifier_uid: uuid.UUID,
                marker: str,
            ) -> None:
                async with app_db.tenant_session(ctx_a) as sa_err:
                    with pytest.raises(DBAPIError) as exc_info:
                        await sa_err.execute(
                            text(
                                "UPDATE placement_applications "
                                "SET eligibility_status = 'eligible', "
                                "eligibility_verified_by_user_id = :u, "
                                "eligibility_verified_at = now(), "
                                "eligibility_verification_notes = 'Unauthorized verify try' "
                                "WHERE id = :aid"
                            ),
                            {"u": verifier_uid, "aid": target_app_id},
                        )
                        await sa_err.commit()
                    assert marker in _extract_pg_err(exc_info.value)[2], (
                        f"Expected {marker}, got {_extract_pg_err(exc_info.value)}"
                    )
                    await sa_err.rollback()

            # ---- Items 4-13: Direct-SQL campusos_app Denied Verifiers ----
            # 4. Active student without permission verifying another student's app
            await _direct_sql_verify_fail(
                app1["id"], stu_cs2_uid, "PLACEMENT_VERIFIER_PERMISSION_DENIED"
            )
            # 5. Active faculty without permission
            await _direct_sql_verify_fail(
                app1["id"], fac_uid, "PLACEMENT_VERIFIER_PERMISSION_DENIED"
            )
            # 6. Active registrar without placement.eligibility.evaluate permission
            await _direct_sql_verify_fail(
                app1["id"], reg_uid, "PLACEMENT_VERIFIER_PERMISSION_DENIED"
            )
            # 7. Department head assigned to DIFFERENT department (ME HOD on CS application)
            await _direct_sql_verify_fail(
                app1["id"], hod_me_uid, "PLACEMENT_VERIFIER_PERMISSION_DENIED"
            )
            # 8. Active membership with zero role assignments
            await _direct_sql_verify_fail(
                app1["id"], norole_uid, "PLACEMENT_VERIFIER_PERMISSION_DENIED"
            )
            # 9. Combined roles (registrar INSTITUTION + ME HOD DEPARTMENT) cannot bypass binding
            await _direct_sql_verify_fail(
                app1["id"], combo_bad_uid, "PLACEMENT_VERIFIER_PERMISSION_DENIED"
            )
            # 10. Suspended membership with placement_staff role
            await _direct_sql_verify_fail(
                app1["id"], susp_uid, "PLACEMENT_INVALID_VERIFIER_MEMBERSHIP"
            )
            # 11. Expired active membership with placement_staff role
            await _direct_sql_verify_fail(
                app1["id"], exp_uid, "PLACEMENT_INVALID_VERIFIER_MEMBERSHIP"
            )
            # 12. Cross-tenant active membership
            await _direct_sql_verify_fail(
                app1["id"], plc_b_uid, "PLACEMENT_INVALID_VERIFIER_MEMBERSHIP"
            )
            # 13. Self-verification denied EVEN when applicant holds placement_staff binding!
            await _direct_sql_verify_fail(
                app1["id"], stu_cs1_uid, "PLACEMENT_SELF_ELIGIBILITY_VERIFICATION_FORBIDDEN"
            )

            # ---- Items 1-3: Direct-SQL campusos_app Allowed Verifiers ----
            # 1. university_admin (INSTITUTION scope)
            await _direct_sql_verify_pass(
                app1["id"],
                admin_uid,
                new_elig="eligible",
                old_elig="requires_review",
                new_status="submitted",
                old_status="submitted",
                notes="Verified directly by University Admin.",
            )
            # 2. placement_staff (INSTITUTION scope)
            await _direct_sql_verify_pass(
                app2["id"],
                plc_uid,
                new_elig="eligible",
                old_elig="requires_review",
                new_status="submitted",
                old_status="submitted",
                notes="Verified directly by Placement Staff.",
            )
            # 3. department_head (DEPARTMENT matching NEW.department_id)
            await _direct_sql_verify_pass(
                app3["id"],
                hod_cs_uid,
                new_elig="eligible",
                old_elig="requires_review",
                new_status="submitted",
                old_status="submitted",
                notes="Verified directly by CS Department Head.",
            )

            # ---- Items 16-19: Immutability, Snapshot, Subsequent Ineligible Correction ----
            # 16. Metadata rewrite without transition rejected
            async with app_db.tenant_session(ctx_a) as sa_imm:
                with pytest.raises(DBAPIError) as e_imm:
                    await sa_imm.execute(
                        text(
                            "UPDATE placement_applications "
                            "SET eligibility_verification_notes = 'Tampered note' WHERE id = :id"
                        ),
                        {"id": app3["id"]},
                    )
                    await sa_imm.commit()
                assert (
                    "PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_IMMUTABLE"
                    in _extract_pg_err(e_imm.value)[2]
                )
                await sa_imm.rollback()

            # 17. Deferred audit snapshot rejects spoofed actor or status
            async with app_db.tenant_session(ctx_a) as sa_bad_aud:
                await sa_bad_aud.execute(
                    text(
                        "UPDATE placement_applications "
                        "SET eligibility_status = 'ineligible', status = 'rejected', "
                        "eligibility_verified_by_user_id = :u, eligibility_verified_at = now(), "
                        "eligibility_verification_notes = 'Audit check correction' WHERE id = :id"
                    ),
                    {"u": hod_cs_uid, "id": app3["id"]},
                )
                await sa_bad_aud.execute(
                    text(
                        "INSERT INTO placement_audit_events "
                        "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                        "previous_value_json, new_value_json, reason) VALUES "
                        "(:id, :ta, 'application', :eid, :actor, "
                        "'application_eligibility_verified', "
                        'CAST(\'{"eligibility_status": "eligible", '
                        '"status": "submitted"}\' AS jsonb), '
                        'CAST(\'{"eligibility_status": "ineligible", '
                        '"status": "submitted"}\' AS jsonb), '
                        "'Audit check correction')"
                    ),
                    {"id": uuid.uuid4(), "ta": tenant_a, "eid": app3["id"], "actor": hod_cs_uid},
                )
                with pytest.raises(DBAPIError) as e_bad_aud:
                    await sa_bad_aud.commit()
                assert "PLACEMENT_ELIGIBILITY_AUDIT_REQUIRED" in _extract_pg_err(e_bad_aud.value)[2]
                await sa_bad_aud.rollback()

            # 19. Rollback left app3 untouched as eligible / submitted verified by hod_cs_uid
            async with app_db.tenant_session(ctx_a) as sa_chk_rb:
                rb_state = (
                    await sa_chk_rb.execute(
                        text(
                            "SELECT eligibility_status, status, eligibility_verified_by_user_id "
                            "FROM placement_applications WHERE id = :id"
                        ),
                        {"id": app3["id"]},
                    )
                ).one()
                assert rb_state == ("eligible", "submitted", hod_cs_uid)

            # 18. Valid subsequent ineligible correction by matching CS HOD succeeds & records audit
            await _direct_sql_verify_pass(
                app3["id"],
                hod_cs_uid,
                new_elig="ineligible",
                old_elig="eligible",
                new_status="rejected",
                old_status="submitted",
                notes="CS HOD revoked eligibility after backlog audit.",
            )

            # ---- Item 14: Deterministic Concurrent Role-Assignment Revocation vs Verification ----
            # Create a second open opportunity so CS2 and CS3 can submit fresh apps
            opp_c1 = (
                await plc_c.post(
                    "/api/v1/placement/opportunities",
                    json={
                        "employer_id": emp["id"],
                        "department_id": str(dept_cs),
                        "title": "Concurrency Opp One",
                        "eligible_department_ids": [str(dept_cs)],
                        "applications_open_at": open_at,
                        "applications_close_at": close_at,
                    },
                )
            ).json()
            assert (
                await plc_c.post(
                    f"/api/v1/placement/opportunities/{opp_c1['id']}/transition",
                    json={"target_status": "open"},
                )
            ).status_code == 200
            app_race_1 = (
                await cs2_c.post(
                    "/api/v1/placement/me/applications",
                    json={"opportunity_id": opp_c1["id"], "submit_immediately": True},
                )
            ).json()
            app_race_2 = (
                await cs3_c.post(
                    "/api/v1/placement/me/applications",
                    json={"opportunity_id": opp_c1["id"], "submit_immediately": True},
                )
            ).json()

            # Case 14b FIRST (before revoking plc_race_mra_id!):
            # Placement TX1 verifies app_race_1 using plc_race_uid -> holds FOR SHARE OF mra ->
            # Admin TX2 attempts to revoke plc_race_mra_id -> TX2 deterministically blocks on Lock
            # until TX1 commits cleanly!
            tx1_locked_b = asyncio.Event()
            release_tx1_b = asyncio.Event()

            async def _placement_verify_holds_mra() -> None:
                async with app_db.tenant_session(ctx_a) as sa_v:
                    await sa_v.execute(
                        text(
                            "UPDATE placement_applications "
                            "SET eligibility_status = 'eligible', "
                            "eligibility_verified_by_user_id = :u, "
                            "eligibility_verified_at = now(), "
                            "eligibility_verification_notes = 'Active role before revoke' "
                            "WHERE id = :aid"
                        ),
                        {"u": plc_race_uid, "aid": app_race_1["id"]},
                    )
                    await sa_v.execute(
                        text(
                            "INSERT INTO placement_audit_events "
                            "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                            "previous_value_json, new_value_json, reason) VALUES "
                            "(:id, :ta, 'application', :eid, :actor, "
                            "'application_eligibility_verified', "
                            'CAST(\'{"eligibility_status": "requires_review", '
                            '"status": "submitted"}\' AS jsonb), '
                            'CAST(\'{"eligibility_status": "eligible", '
                            '"status": "submitted"}\' AS jsonb), '
                            "'Active role before revoke')"
                        ),
                        {
                            "id": uuid.uuid4(),
                            "ta": tenant_a,
                            "eid": app_race_1["id"],
                            "actor": plc_race_uid,
                        },
                    )
                    tx1_locked_b.set()
                    await release_tx1_b.wait()

            async def _admin_revoke_blocked_by_share() -> None:
                await tx1_locked_b.wait()
                async with app_db.tenant_session(ctx_a) as sa_r:
                    pid_r = int((await sa_r.execute(text("SELECT pg_backend_pid()"))).scalar_one())

                    async def _obs_r() -> None:
                        await _wait_for_pg_lock_waiter(app_db, backend_pid=pid_r)
                        release_tx1_b.set()

                    obs_task = asyncio.create_task(_obs_r())
                    try:
                        await sa_r.execute(
                            text(
                                "UPDATE membership_role_assignments "
                                "SET revoked_at = now(), revocation_reason = 'Concurrent revoke' "
                                "WHERE id = :mra AND tenant_id = :ta"
                            ),
                            {"mra": plc_race_mra_id, "ta": tenant_a},
                        )
                    finally:
                        await obs_task

            await asyncio.gather(_placement_verify_holds_mra(), _admin_revoke_blocked_by_share())

            # Note: plc_race_mra_id is now revoked -> later direct verify attempt by plc_race_uid
            # immediately fails PLACEMENT_VERIFIER_PERMISSION_DENIED!
            await _direct_sql_verify_fail(
                app_race_2["id"], plc_race_uid, "PLACEMENT_VERIFIER_PERMISSION_DENIED"
            )

            # Case 14a: Admin TX1 locks hod_cs_mra_id FOR UPDATE -> Placement TX2 blocks on Lock ->
            # Admin TX1 revokes hod_cs_mra_id & commits -> TX2 unblocks & fails
            # PLACEMENT_VERIFIER_PERMISSION_DENIED!
            mra_locked = asyncio.Event()
            release_mra = asyncio.Event()

            async def _admin_revoke_mra_first() -> None:
                async with app_db.tenant_session(ctx_a) as sa1:
                    await sa1.execute(
                        text(
                            "SELECT id FROM membership_role_assignments "
                            "WHERE id = :mra AND tenant_id = :ta FOR UPDATE"
                        ),
                        {"mra": hod_cs_mra_id, "ta": tenant_a},
                    )
                    mra_locked.set()
                    await release_mra.wait()
                    await sa1.execute(
                        text(
                            "UPDATE membership_role_assignments "
                            "SET revoked_at = now(), revocation_reason = 'Race test' "
                            "WHERE id = :mra AND tenant_id = :ta"
                        ),
                        {"mra": hod_cs_mra_id, "ta": tenant_a},
                    )

            async def _placement_verify_blocked_by_mra() -> str:
                await mra_locked.wait()
                async with app_db.tenant_session(ctx_a) as sa2:
                    pid2 = int((await sa2.execute(text("SELECT pg_backend_pid()"))).scalar_one())

                    async def _obs_mra() -> None:
                        await _wait_for_pg_lock_waiter(app_db, backend_pid=pid2)
                        release_mra.set()

                    obs_task = asyncio.create_task(_obs_mra())
                    try:
                        await sa2.execute(
                            text(
                                "UPDATE placement_applications "
                                "SET eligibility_status = 'eligible', "
                                "eligibility_verified_by_user_id = :u, "
                                "eligibility_verified_at = now(), "
                                "eligibility_verification_notes = 'Verify after role revoke' "
                                "WHERE id = :aid"
                            ),
                            {"u": hod_cs_uid, "aid": app_race_2["id"]},
                        )
                        return "unexpected_success"
                    except DBAPIError as exc:
                        await sa2.rollback()
                        return _extract_pg_err(exc)[2]
                    finally:
                        await obs_task

            _, mra_err = await asyncio.gather(
                _admin_revoke_mra_first(), _placement_verify_blocked_by_mra()
            )
            assert "PLACEMENT_VERIFIER_PERMISSION_DENIED" in mra_err, mra_err

            # ---- Item 15: Deterministic Membership Revocation vs Verification Regression ----
            mem_locked = asyncio.Event()
            release_mem = asyncio.Event()

            async def _admin_revoke_mem_first() -> None:
                async with app_db.tenant_session(ctx_a) as sa1:
                    await sa1.execute(
                        text(
                            "SELECT id FROM institutional_memberships "
                            "WHERE id = :mid AND tenant_id = :ta FOR UPDATE"
                        ),
                        {"mid": plc_mem_id, "ta": tenant_a},
                    )
                    mem_locked.set()
                    await release_mem.wait()
                    await sa1.execute(
                        text(
                            "UPDATE institutional_memberships "
                            "SET status = 'revoked', revoked_at = now() WHERE id = :mid"
                        ),
                        {"mid": plc_mem_id},
                    )

            async def _placement_verify_blocked_by_mem() -> str:
                await mem_locked.wait()
                async with app_db.tenant_session(ctx_a) as sa2:
                    pid2 = int((await sa2.execute(text("SELECT pg_backend_pid()"))).scalar_one())

                    async def _obs_mem() -> None:
                        await _wait_for_pg_lock_waiter(app_db, backend_pid=pid2)
                        release_mem.set()

                    obs_task = asyncio.create_task(_obs_mem())
                    try:
                        await sa2.execute(
                            text(
                                "UPDATE placement_applications "
                                "SET eligibility_status = 'eligible', "
                                "eligibility_verified_by_user_id = :u, "
                                "eligibility_verified_at = now(), "
                                "eligibility_verification_notes = 'Verify after mem revoke' "
                                "WHERE id = :aid"
                            ),
                            {"u": plc_uid, "aid": app_race_2["id"]},
                        )
                        return "unexpected_success"
                    except DBAPIError as exc:
                        await sa2.rollback()
                        return _extract_pg_err(exc)[2]
                    finally:
                        await obs_task

            _, mem_err = await asyncio.gather(
                _admin_revoke_mem_first(), _placement_verify_blocked_by_mem()
            )
            assert "PLACEMENT_INVALID_VERIFIER_MEMBERSHIP" in mem_err, mem_err

            # ---- Item 20: Alembic 0028 -> 0027 -> 0028 round-trip ----
            _run_alembic(migration_url, "downgrade", "20261227_0027")
            # Under pre-0028 (0027), registrar (active membership without permission) was not
            # blocked by the permission check (only audit/membership). Verify 0027 downgrade
            # restored cleanly, then roll back cleanly and re-upgrade to 0028 and verify block!
            async with app_db.tenant_session(ctx_a) as sa_27:
                await sa_27.execute(
                    text(
                        "UPDATE placement_applications "
                        "SET eligibility_status = 'eligible', "
                        "eligibility_verified_by_user_id = :u, "
                        "eligibility_verified_at = now(), "
                        "eligibility_verification_notes = 'Pre-0028 check' "
                        "WHERE id = :aid"
                    ),
                    {"u": reg_uid, "aid": app_race_2["id"]},
                )
                await sa_27.rollback()

            _run_alembic(migration_url, "upgrade", "head")
            await _direct_sql_verify_fail(
                app_race_2["id"], reg_uid, "PLACEMENT_VERIFIER_PERMISSION_DENIED"
            )
            # Confirm historical verified records remain intact after round-trip
            async with app_db.tenant_session(ctx_a) as sa_preserve:
                app1_row = (
                    await sa_preserve.execute(
                        text(
                            "SELECT eligibility_status, eligibility_verified_by_user_id "
                            "FROM placement_applications WHERE id = :id"
                        ),
                        {"id": app1["id"]},
                    )
                ).one()
                assert app1_row == ("eligible", admin_uid)
    finally:
        await app_db.dispose()
        await mig_db.dispose()
