"""Live PostgreSQL verification suite for CAMPUSOS-019 (Placement & Career Management)."""

import asyncio
import os
import subprocess
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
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

        # 7. Alembic 20261227_0025 -> 20261227_0024 -> 20261227_0025 migration round-trip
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
    finally:
        await app_db.dispose()
        await mig_db.dispose()
