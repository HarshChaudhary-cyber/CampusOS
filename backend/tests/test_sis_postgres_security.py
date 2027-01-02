import asyncio
import os
import subprocess
import sys
import uuid
from datetime import UTC, datetime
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
TEST_SECRET = "campusos-sis-postgres-security-test-secret-key-2026"

SIS_TABLES = (
    "student_number_counters",
    "students",
    "student_academic_associations",
)


def _require_live_postgres_settings() -> tuple[str, str]:
    runtime_url = os.getenv("TEST_DATABASE_URL", "").strip()
    migration_url = os.getenv("TEST_MIGRATION_DATABASE_URL", "").strip()
    if not runtime_url or not migration_url:
        pytest.fail(
            "BLOCKED: TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL must be set for "
            "live PostgreSQL SIS security tests."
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


async def test_sis_rls_fks_rbac_conversion_lifecycle_and_concurrency() -> None:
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

        # 1. Verify RLS forced + least-privilege grants (no DELETE) on all SIS tables
        async with mig_db.unscoped_session() as s:
            await s.execute(
                text(
                    "TRUNCATE TABLE student_academic_associations, students, "
                    "student_number_counters, application_status_history, applications, "
                    "applicants, admission_cycle_programs, admission_cycles, "
                    "program_curricula, courses, programs, academic_terms, academic_years, "
                    "authz_audit_events, membership_role_assignments, membership_invitations, "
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
                    {"tbls": list(SIS_TABLES)},
                )
            ).all()
            assert {r[0] for r in rls_rows} == set(SIS_TABLES)
            assert all(r[1] and r[2] for r in rls_rows)

            grants = (
                await s.execute(
                    text(
                        "SELECT table_name, privilege_type "
                        "FROM information_schema.role_table_grants "
                        "WHERE grantee = 'campusos_app' AND table_name = ANY(:tbls)"
                    ),
                    {"tbls": list(SIS_TABLES)},
                )
            ).all()
            privs_by_table: dict[str, set[str]] = {}
            for tname, priv in grants:
                privs_by_table.setdefault(tname, set()).add(priv)
            for tname in SIS_TABLES:
                assert privs_by_table[tname] == {"SELECT", "INSERT", "UPDATE"}

        # 2. Seed Alpha & Beta institutions, departments, academic years/terms, programs, users,
        # and Admissions cycles/applicants/applications (approved + draft + rejected)
        ta = uuid.uuid4()
        tb = uuid.uuid4()
        dept_cs = uuid.uuid4()
        dept_me = uuid.uuid4()
        dept_beta = uuid.uuid4()
        prog_cs = uuid.uuid4()
        prog_me = uuid.uuid4()
        prog_beta = uuid.uuid4()
        ay_2027 = uuid.uuid4()
        ay_other = uuid.uuid4()
        term_sem1 = uuid.uuid4()
        term_other = uuid.uuid4()

        reg_a_id = uuid.uuid4()
        hod_cs_id = uuid.uuid4()
        stu_user_id = uuid.uuid4()
        reg_b_id = uuid.uuid4()

        mid_reg_a = uuid.uuid4()
        mid_hod_cs = uuid.uuid4()
        mid_stu_a = uuid.uuid4()
        mid_reg_b = uuid.uuid4()

        async with mig_db.unscoped_session() as s:
            await s.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'Alpha SIS Univ', 'alpha-sis', 'IN', 'active'), "
                    "(:tb, 'Beta SIS Univ', 'beta-sis', 'IN', 'active')"
                ),
                {"ta": ta, "tb": tb},
            )
            for uid, em, fn in (
                (reg_a_id, "reg.a@sis.edu", "Registrar Alpha"),
                (hod_cs_id, "hod.cs@sis.edu", "HOD CS"),
                (stu_user_id, "student.a@sis.edu", "Student Alpha"),
                (reg_b_id, "reg.b@sis.edu", "Registrar Beta"),
            ):
                await s.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:uid, :em, :fn, 'active', true)"
                    ),
                    {"uid": uid, "em": em, "fn": fn},
                )
            roles = {
                str(k): v for k, v in (await s.execute(text("SELECT key, id FROM roles"))).all()
            }

        now = datetime.now(UTC)
        async with app_db.tenant_session(
            TenantContext(tenant_id=ta, tenant_slug="alpha-sis", source="test")
        ) as s:
            await s.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:dcs, :ta, 'CS', 'Computer Science', 'active'), "
                    "(:dme, :ta, 'ME', 'Mechanical', 'active')"
                ),
                {"dcs": dept_cs, "dme": dept_me, "ta": ta},
            )
            await s.execute(
                text(
                    "INSERT INTO academic_years "
                    "(id, tenant_id, name, code, start_date, end_date, status) VALUES "
                    "(:y1, :ta, 'AY 2027-28', 'AY27', '2027-07-01', '2028-06-30', 'active'), "
                    "(:y2, :ta, 'AY 2028-29', 'AY28', '2028-07-01', '2029-06-30', 'draft')"
                ),
                {"y1": ay_2027, "y2": ay_other, "ta": ta},
            )
            await s.execute(
                text(
                    "INSERT INTO academic_terms "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, status) "
                    "VALUES "
                    "(:t1, :ta, :y1, 'Sem 1', 'SEM1', '2027-07-15', '2027-12-15', 'active'), "
                    "(:t2, :ta, :y2, 'Sem 1 28', 'SEM1_28', '2028-07-15', '2028-12-15', 'draft')"
                ),
                {"t1": term_sem1, "t2": term_other, "y1": ay_2027, "y2": ay_other, "ta": ta},
            )
            await s.execute(
                text(
                    "INSERT INTO programs "
                    "(id, tenant_id, department_id, name, code, degree_type, "
                    "duration_semesters, status) VALUES "
                    "(:pcs, :ta, :dcs, 'B.Tech CSE', 'BTCSE', 'undergraduate', 8, 'active'), "
                    "(:pme, :ta, :dme, 'B.Tech ME', 'BTME', 'undergraduate', 8, 'active')"
                ),
                {"pcs": prog_cs, "pme": prog_me, "ta": ta, "dcs": dept_cs, "dme": dept_me},
            )
            for mid, uid, rk, stype, sid in (
                (mid_reg_a, reg_a_id, "registrar", "INSTITUTION", None),
                (mid_hod_cs, hod_cs_id, "department_head", "DEPARTMENT", dept_cs),
                (mid_stu_a, stu_user_id, "student", "SELF", stu_user_id),
            ):
                await s.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :ta, :uid, 'active', :now, :now)"
                    ),
                    {"mid": mid, "ta": ta, "uid": uid, "now": now},
                )
                await s.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:aid, :ta, :mid, :rid, :st, :sid)"
                    ),
                    {
                        "aid": uuid.uuid4(),
                        "ta": ta,
                        "mid": mid,
                        "rid": roles[rk],
                        "st": stype,
                        "sid": sid,
                    },
                )

            cycle_a = uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO admission_cycles "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                    "application_open_date, application_close_date, status, application_seq) "
                    "VALUES (:cid, :ta, :ay, 'SIS 2027', 'SIS27', '2027-01-01', '2027-06-30', "
                    "'2027-01-10', '2027-03-30', 'open', 5)"
                ),
                {"cid": cycle_a, "ta": ta, "ay": ay_2027},
            )
            await s.execute(
                text(
                    "INSERT INTO admission_cycle_programs "
                    "(id, tenant_id, cycle_id, program_id, intake_capacity, is_active) VALUES "
                    "(:id1, :ta, :cid, :pcs, 60, true), "
                    "(:id2, :ta, :cid, :pme, 60, true)"
                ),
                {
                    "id1": uuid.uuid4(),
                    "id2": uuid.uuid4(),
                    "ta": ta,
                    "cid": cycle_a,
                    "pcs": prog_cs,
                    "pme": prog_me,
                },
            )

            app_1_applicant = uuid.uuid4()
            app_2_applicant = uuid.uuid4()
            app_3_applicant = uuid.uuid4()
            for aid, fn, em, ph, gn, gp in (
                (
                    app_1_applicant,
                    "Aarav Verma",
                    "aarav@ex.edu",
                    "+919811111111",
                    "Suresh Verma",
                    "+919822222222",
                ),
                (
                    app_2_applicant,
                    "Meera Nair",
                    "meera@ex.edu",
                    "+919833333333",
                    "Latha Nair",
                    "+919844444444",
                ),
                (app_3_applicant, "Kabir Sen", "kabir@ex.edu", None, None, None),
            ):
                await s.execute(
                    text(
                        "INSERT INTO applicants "
                        "(id, tenant_id, full_name, normalized_email, phone_number, "
                        "guardian_name, guardian_phone, status) VALUES "
                        "(:aid, :ta, :fn, :em, :ph, :gn, :gp, 'active')"
                    ),
                    {"aid": aid, "ta": ta, "fn": fn, "em": em, "ph": ph, "gn": gn, "gp": gp},
                )

            app_cs_approved = uuid.uuid4()
            app_cs_draft = uuid.uuid4()
            app_me_approved = uuid.uuid4()
            app_cs_approved_2 = uuid.uuid4()
            app_cs_approved_3 = uuid.uuid4()
            for apid, aid, pid, num, st in (
                (app_cs_approved, app_1_applicant, prog_cs, "ADM-SIS27-000001", "approved"),
                (app_cs_draft, app_2_applicant, prog_cs, "ADM-SIS27-000002", "draft"),
                (app_me_approved, app_1_applicant, prog_me, "ADM-SIS27-000003", "approved"),
                (app_cs_approved_2, app_2_applicant, prog_me, "ADM-SIS27-000004", "approved"),
                (app_cs_approved_3, app_3_applicant, prog_cs, "ADM-SIS27-000005", "approved"),
            ):
                await s.execute(
                    text(
                        "INSERT INTO applications "
                        "(id, tenant_id, cycle_id, applicant_id, program_id, "
                        "application_number, status) "
                        "VALUES (:apid, :ta, :cid, :aid, :pid, :num, :st)"
                    ),
                    {
                        "apid": apid,
                        "ta": ta,
                        "cid": cycle_a,
                        "aid": aid,
                        "pid": pid,
                        "num": num,
                        "st": st,
                    },
                )

        async with app_db.tenant_session(
            TenantContext(tenant_id=tb, tenant_slug="beta-sis", source="test")
        ) as s:
            await s.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:db, :tb, 'BETA', 'Beta Dept', 'active')"
                ),
                {"db": dept_beta, "tb": tb},
            )
            await s.execute(
                text(
                    "INSERT INTO programs "
                    "(id, tenant_id, department_id, name, code, degree_type, "
                    "duration_semesters, status) VALUES "
                    "(:pb, :tb, :db, 'Beta B.Sc', 'BBSC', 'undergraduate', 6, 'active')"
                ),
                {"pb": prog_beta, "tb": tb, "db": dept_beta},
            )
            await s.execute(
                text(
                    "INSERT INTO institutional_memberships "
                    "(id, tenant_id, user_id, status, starts_at, approved_at) "
                    "VALUES (:mid, :tb, :uid, 'active', :now, :now)"
                ),
                {"mid": mid_reg_b, "tb": tb, "uid": reg_b_id, "now": now},
            )
            await s.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                    "VALUES (:aid, :tb, :mid, :rid, 'INSTITUTION', NULL)"
                ),
                {"aid": uuid.uuid4(), "tb": tb, "mid": mid_reg_b, "rid": roles["registrar"]},
            )

        await _bootstrap_session(
            mig_db,
            user_id=reg_a_id,
            tenant_id=ta,
            membership_id=mid_reg_a,
            session_token="tok-reg-a",
            csrf_token="csrf-reg-a",
        )
        await _bootstrap_session(
            mig_db,
            user_id=hod_cs_id,
            tenant_id=ta,
            membership_id=mid_hod_cs,
            session_token="tok-hod-cs",
            csrf_token="csrf-hod-cs",
        )
        await _bootstrap_session(
            mig_db,
            user_id=stu_user_id,
            tenant_id=ta,
            membership_id=mid_stu_a,
            session_token="tok-stu-a",
            csrf_token="csrf-stu-a",
        )
        await _bootstrap_session(
            mig_db,
            user_id=reg_b_id,
            tenant_id=tb,
            membership_id=mid_reg_b,
            session_token="tok-reg-b",
            csrf_token="csrf-reg-b",
        )

        # Unscoped session fails closed across all SIS tables
        async with app_db.unscoped_session() as s:
            for tbl in SIS_TABLES:
                cnt = (await s.execute(text(f"SELECT count(*) FROM {tbl}"))).scalar_one()
                assert cnt == 0

        async with (
            app.router.lifespan_context(app),
            _auth_client(app, session_token="tok-reg-a", csrf_token="csrf-reg-a") as reg_client,
            _auth_client(app, session_token="tok-hod-cs", csrf_token="csrf-hod-cs") as hod_client,
            _auth_client(app, session_token="tok-stu-a", csrf_token="csrf-stu-a") as stu_client,
            _auth_client(app, session_token="tok-reg-b", csrf_token="csrf-reg-b") as beta_client,
        ):
            # 3. Student role denied across SIS endpoints
            assert (await stu_client.get("/api/v1/sis/students")).status_code == 403
            r_stu_conv = await stu_client.post(
                "/api/v1/sis/students/convert",
                json={"application_id": str(app_cs_approved)},
            )
            assert r_stu_conv.status_code == 403

            # 4. Non-approved (draft) application rejected cleanly without counter waste
            r_draft_conv = await reg_client.post(
                "/api/v1/sis/students/convert",
                json={"application_id": str(app_cs_draft)},
            )
            assert r_draft_conv.status_code == 409
            assert r_draft_conv.json()["code"] == "APPLICATION_NOT_ELIGIBLE"
            async with app_db.tenant_session(
                TenantContext(tenant_id=ta, tenant_slug="alpha-sis", source="test")
            ) as s:
                cnt_seq = (
                    await s.execute(text("SELECT count(*) FROM student_number_counters"))
                ).scalar_one()
                assert cnt_seq == 0

            # 5. Valid conversion assigns STU-2027-000001 + academic association + audit
            r_ok = await reg_client.post(
                "/api/v1/sis/students/convert",
                json={
                    "application_id": str(app_cs_approved),
                    "academic_term_id": str(term_sem1),
                    "preferred_name": "Aarav V.",
                    "institutional_email": "aarav.verma@alpha.edu",
                    "notes": "Verified at enrollment desk",
                },
            )
            assert r_ok.status_code == 201, r_ok.text
            stu1 = r_ok.json()
            assert stu1["student_number"] == "STU-2027-000001"
            assert stu1["status"] == "enrolled"
            assert stu1["program_code"] == "BTCSE"
            assert stu1["cohort_label"] == "AY27"
            assert stu1["application_number"] == "ADM-SIS27-000001"
            assert stu1["academic_associations"][0]["academic_term_code"] == "SEM1"

            # Admissions endpoint reports converted_student_id/number & blocks withdraw
            r_adm = await reg_client.get(f"/api/v1/admissions/applications/{app_cs_approved}")
            assert r_adm.status_code == 200
            assert r_adm.json()["converted_student_id"] == stu1["id"]
            assert r_adm.json()["converted_student_number"] == "STU-2027-000001"

            r_wd = await reg_client.post(
                f"/api/v1/admissions/applications/{app_cs_approved}/withdraw",
                json={"reason": "Too late after enrollment"},
            )
            assert r_wd.status_code == 409
            assert r_wd.json()["code"] == "APPLICATION_ALREADY_CONVERTED"

            # 6. Duplicate conversion rejected without consuming student number
            r_dup = await reg_client.post(
                "/api/v1/sis/students/convert",
                json={"application_id": str(app_cs_approved)},
            )
            assert r_dup.status_code == 409
            assert r_dup.json()["code"] == "APPLICATION_ALREADY_CONVERTED"

            # 7. Concurrent conversion race on SAME application: 1 wins (201), 1 conflicts (409)
            res_same = await asyncio.gather(
                reg_client.post(
                    "/api/v1/sis/students/convert",
                    json={"application_id": str(app_me_approved)},
                ),
                reg_client.post(
                    "/api/v1/sis/students/convert",
                    json={"application_id": str(app_me_approved)},
                ),
            )
            statuses_same = sorted(r.status_code for r in res_same)
            assert statuses_same == [201, 409]
            winner = next(r for r in res_same if r.status_code == 201).json()
            assert winner["student_number"] == "STU-2027-000002"
            assert next(r for r in res_same if r.status_code == 409).json()["code"] == (
                "APPLICATION_ALREADY_CONVERTED"
            )

            # 8. Concurrent conversion of TWO DIFFERENT apps: sequential unique numbers
            res_diff = await asyncio.gather(
                reg_client.post(
                    "/api/v1/sis/students/convert",
                    json={"application_id": str(app_cs_approved_2)},
                ),
                reg_client.post(
                    "/api/v1/sis/students/convert",
                    json={"application_id": str(app_cs_approved_3)},
                ),
            )
            assert all(r.status_code == 201 for r in res_diff)
            allocated_nums = sorted(r.json()["student_number"] for r in res_diff)
            assert allocated_nums == ["STU-2027-000003", "STU-2027-000004"]

            # 9. List minimizes PII; HOD only sees CS students & cannot access ME students
            r_list_reg = await reg_client.get("/api/v1/sis/students")
            assert r_list_reg.status_code == 200
            list_data = r_list_reg.json()
            assert list_data["total"] == 4
            for forbidden_key in (
                "phone_number",
                "emergency_contact_name",
                "emergency_contact_phone",
                "institutional_email",
                "applicant_id",
            ):
                assert forbidden_key not in list_data["items"][0]

            r_list_hod = await hod_client.get("/api/v1/sis/students")
            assert r_list_hod.status_code == 200
            assert r_list_hod.json()["total"] == 2
            assert all(i["department_code"] == "CS" for i in r_list_hod.json()["items"])

            me_student_id = winner["id"]
            assert (
                await hod_client.get(f"/api/v1/sis/students/{me_student_id}")
            ).status_code == 403
            assert (
                await hod_client.patch(
                    f"/api/v1/sis/students/{me_student_id}",
                    json={"preferred_name": "Unauthorized"},
                )
            ).status_code == 403

            # 10. Profile update, terminal transition guard, and academic assoc validation
            r_upd = await hod_client.patch(
                f"/api/v1/sis/students/{stu1['id']}",
                json={
                    "preferred_name": "Aarav Verma Updated",
                    "emergency_contact_name": "R. Verma",
                },
            )
            assert r_upd.status_code == 200
            assert r_upd.json()["preferred_name"] == "Aarav Verma Updated"

            # Invalid term belonging to AY28 when association uses AY27 -> 422
            r_bad_term = await hod_client.patch(
                f"/api/v1/sis/students/{stu1['id']}/academic",
                json={"academic_term_id": str(term_other)},
            )
            assert r_bad_term.status_code == 422
            assert r_bad_term.json()["code"] == "ACADEMIC_TERM_YEAR_MISMATCH"

            # Valid academic status update -> deferred
            r_acad_ok = await reg_client.patch(
                f"/api/v1/sis/students/{stu1['id']}/academic",
                json={"academic_status": "deferred", "notes": "Medical deferment approved"},
            )
            assert r_acad_ok.status_code == 200
            assert r_acad_ok.json()["academic_status"] == "deferred"

            # Graduated terminal state check
            assert (
                await reg_client.patch(
                    f"/api/v1/sis/students/{stu1['id']}", json={"status": "graduated"}
                )
            ).status_code == 200
            r_re_enroll = await reg_client.patch(
                f"/api/v1/sis/students/{stu1['id']}", json={"status": "enrolled"}
            )
            assert r_re_enroll.status_code == 409
            assert r_re_enroll.json()["code"] == "INVALID_STUDENT_STATUS_TRANSITION"

            # 11. Tenant Beta isolation via HTTP + RLS
            r_beta_list = await beta_client.get("/api/v1/sis/students")
            assert r_beta_list.status_code == 200
            assert r_beta_list.json()["total"] == 0
            assert (await beta_client.get(f"/api/v1/sis/students/{stu1['id']}")).status_code == 404
            assert (
                await beta_client.post(
                    "/api/v1/sis/students/convert",
                    json={"application_id": str(app_cs_approved)},
                )
            ).status_code == 404

        # 12. Direct PostgreSQL composite FK rejects cross-tenant parent references (SQLSTATE 23503)
        with pytest.raises(IntegrityError) as fk_exc:
            async with app_db.tenant_session(
                TenantContext(tenant_id=tb, tenant_slug="beta-sis", source="test")
            ) as s:
                await s.execute(
                    text(
                        "INSERT INTO students "
                        "(id, tenant_id, student_number, admission_application_id, "
                        "applicant_id, status, enrolled_at) VALUES "
                        "(:sid, :tb, 'STU-BETA-999', :app_a, :ap_a, 'enrolled', now())"
                    ),
                    {
                        "sid": uuid.uuid4(),
                        "tb": tb,
                        "app_a": app_cs_approved,
                        "ap_a": app_1_applicant,
                    },
                )
        assert _extract_pg_sqlstate(fk_exc.value) == "23503"

        # 13. Transactional AuthzAuditEvent recorded for successful conversion
        async with app_db.tenant_session(
            TenantContext(tenant_id=ta, tenant_slug="alpha-sis", source="test")
        ) as s:
            audit_cnt = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM authz_audit_events "
                        "WHERE action = 'sis.student.converted_from_application' "
                        "AND outcome = 'success'"
                    )
                )
            ).scalar_one()
            assert audit_cnt == 4

    finally:
        await app_db.dispose()
        await mig_db.dispose()


async def test_sis_migration_round_trip() -> None:
    runtime_url, migration_url = _require_live_postgres_settings()

    mig_db = DatabaseManager(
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
        )
    )

    try:
        await verify_disposable_connection_pair(mig_db, app_db)
        _run_alembic(migration_url, "upgrade", "head")
        _run_alembic(migration_url, "downgrade", "20261224_0007")

        async with mig_db.unscoped_session() as s:
            for tbl in SIS_TABLES:
                reg = (
                    await s.execute(text("SELECT to_regclass(:t)::text"), {"t": f"public.{tbl}"})
                ).scalar_one()
                assert reg is None
            sis_perm_cnt = (
                await s.execute(text("SELECT count(*) FROM permissions WHERE code LIKE 'sis.%'"))
            ).scalar_one()
            assert sis_perm_cnt == 0
            # Verify earlier btree_gist extension untouched
            ext_present = (
                await s.execute(
                    text("SELECT count(*) FROM pg_extension WHERE extname = 'btree_gist'")
                )
            ).scalar_one()
            assert ext_present == 1
    finally:
        _run_alembic(migration_url, "upgrade", "head")
        await app_db.dispose()
        await mig_db.dispose()


async def test_sis_single_tx_locking_concurrency_and_isolation() -> None:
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

        async with mig_db.unscoped_session() as s:
            await s.execute(
                text(
                    "TRUNCATE TABLE student_academic_associations, students, "
                    "student_number_counters, application_status_history, applications, "
                    "applicants, admission_cycle_programs, admission_cycles, "
                    "program_curricula, courses, programs, academic_terms, academic_years, "
                    "authz_audit_events, membership_role_assignments, membership_invitations, "
                    "institutional_memberships, departments, platform_role_assignments, "
                    "auth_audit_events, user_sessions, user_credentials, users, "
                    "tenant_settings, tenant_profiles, tenants CASCADE;"
                )
            )
            ta = uuid.uuid4()
            tb = uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'SIS Lock Alpha', 'sis-lock-a', 'IN', 'active'), "
                    "(:tb, 'SIS Lock Beta', 'sis-lock-b', 'IN', 'active')"
                ),
                {"ta": ta, "tb": tb},
            )
            reg_a_id, hod_me_id, reg_b_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
            for uid, em, fn in (
                (reg_a_id, "reg.lock@sis.edu", "Registrar Lock"),
                (hod_me_id, "hod.me.lock@sis.edu", "HOD ME Lock"),
                (reg_b_id, "reg.b.lock@sis.edu", "Beta Reg Lock"),
            ):
                await s.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:uid, :em, :fn, 'active', true)"
                    ),
                    {"uid": uid, "em": em, "fn": fn},
                )
            roles = {
                str(k): v for k, v in (await s.execute(text("SELECT key, id FROM roles"))).all()
            }

        dept_cs = uuid.uuid4()
        dept_me = uuid.uuid4()
        prog_cs = uuid.uuid4()
        ay_id = uuid.uuid4()
        term_id = uuid.uuid4()
        cycle_id = uuid.uuid4()
        ap1_id, ap2_id = uuid.uuid4(), uuid.uuid4()
        app1_id, app2_id = uuid.uuid4(), uuid.uuid4()
        mid_reg_a, mid_hod_me, mid_reg_b = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        now = datetime.now(UTC)

        async with app_db.tenant_session(
            TenantContext(tenant_id=ta, tenant_slug="sis-lock-a", source="test")
        ) as s:
            await s.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:dcs, :ta, 'CS', 'Computer Science', 'active'), "
                    "(:dme, :ta, 'ME', 'Mechanical Engineering', 'active')"
                ),
                {"dcs": dept_cs, "dme": dept_me, "ta": ta},
            )
            await s.execute(
                text(
                    "INSERT INTO academic_years "
                    "(id, tenant_id, name, code, start_date, end_date, status) VALUES "
                    "(:ay, :ta, 'AY 2027', 'AY27', '2027-07-01', '2028-06-30', 'active')"
                ),
                {"ay": ay_id, "ta": ta},
            )
            await s.execute(
                text(
                    "INSERT INTO academic_terms "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, status) "
                    "VALUES (:tm, :ta, :ay, 'Sem 1', 'S1', '2027-07-15', '2027-12-15', 'active')"
                ),
                {"tm": term_id, "ta": ta, "ay": ay_id},
            )
            await s.execute(
                text(
                    "INSERT INTO programs "
                    "(id, tenant_id, department_id, name, code, degree_type, "
                    "duration_semesters, status) VALUES "
                    "(:pcs, :ta, :dcs, 'B.Tech CSE', 'BTCSE', 'undergraduate', 8, 'active')"
                ),
                {"pcs": prog_cs, "ta": ta, "dcs": dept_cs},
            )
            for mid, uid, rk, stype, sid in (
                (mid_reg_a, reg_a_id, "registrar", "INSTITUTION", None),
                (mid_hod_me, hod_me_id, "department_head", "DEPARTMENT", dept_me),
            ):
                await s.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :ta, :uid, 'active', :now, :now)"
                    ),
                    {"mid": mid, "ta": ta, "uid": uid, "now": now},
                )
                await s.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:aid, :ta, :mid, :rid, :st, :sid)"
                    ),
                    {
                        "aid": uuid.uuid4(),
                        "ta": ta,
                        "mid": mid,
                        "rid": roles[rk],
                        "st": stype,
                        "sid": sid,
                    },
                )
            await s.execute(
                text(
                    "INSERT INTO admission_cycles "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                    "application_open_date, application_close_date, status, application_seq) "
                    "VALUES (:cid, :ta, :ay, 'SIS Lock', 'SL27', '2027-01-01', '2027-06-30', "
                    "'2027-01-10', '2027-03-30', 'open', 2)"
                ),
                {"cid": cycle_id, "ta": ta, "ay": ay_id},
            )
            await s.execute(
                text(
                    "INSERT INTO admission_cycle_programs "
                    "(id, tenant_id, cycle_id, program_id, intake_capacity, is_active) "
                    "VALUES (:id1, :ta, :cid, :pcs, 60, true)"
                ),
                {"id1": uuid.uuid4(), "ta": ta, "cid": cycle_id, "pcs": prog_cs},
            )
            for aid, fn, em in (
                (ap1_id, "Lock Student 1", "l1@sis.edu"),
                (ap2_id, "Lock Student 2", "l2@sis.edu"),
            ):
                await s.execute(
                    text(
                        "INSERT INTO applicants "
                        "(id, tenant_id, full_name, normalized_email, status) "
                        "VALUES (:aid, :ta, :fn, :em, 'active')"
                    ),
                    {"aid": aid, "ta": ta, "fn": fn, "em": em},
                )
            for app_id, ap_id, num in (
                (app1_id, ap1_id, "ADM-SL27-000001"),
                (app2_id, ap2_id, "ADM-SL27-000002"),
            ):
                await s.execute(
                    text(
                        "INSERT INTO applications "
                        "(id, tenant_id, cycle_id, applicant_id, program_id, "
                        "application_number, submitted_data, status) "
                        "VALUES (:aid, :ta, :cy, :ap, :pcs, :num, '{}'::jsonb, 'approved')"
                    ),
                    {
                        "aid": app_id,
                        "ta": ta,
                        "cy": cycle_id,
                        "ap": ap_id,
                        "pcs": prog_cs,
                        "num": num,
                    },
                )

        async with app_db.tenant_session(
            TenantContext(tenant_id=tb, tenant_slug="sis-lock-b", source="test")
        ) as s:
            await s.execute(
                text(
                    "INSERT INTO institutional_memberships "
                    "(id, tenant_id, user_id, status, starts_at, approved_at) "
                    "VALUES (:mid, :tb, :uid, 'active', :now, :now)"
                ),
                {"mid": mid_reg_b, "tb": tb, "uid": reg_b_id, "now": now},
            )
            await s.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                    "VALUES (:aid, :tb, :mid, :rid, 'INSTITUTION', NULL)"
                ),
                {"aid": uuid.uuid4(), "tb": tb, "mid": mid_reg_b, "rid": roles["registrar"]},
            )

        await _bootstrap_session(
            mig_db,
            user_id=reg_a_id,
            tenant_id=ta,
            membership_id=mid_reg_a,
            session_token="s-lock-reg",
            csrf_token="c-lock-reg",
        )
        await _bootstrap_session(
            mig_db,
            user_id=hod_me_id,
            tenant_id=ta,
            membership_id=mid_hod_me,
            session_token="s-lock-me",
            csrf_token="c-lock-me",
        )
        await _bootstrap_session(
            mig_db,
            user_id=reg_b_id,
            tenant_id=tb,
            membership_id=mid_reg_b,
            session_token="s-lock-beta",
            csrf_token="c-lock-beta",
        )

        async with (
            app.router.lifespan_context(app),
            _auth_client(app, session_token="s-lock-reg", csrf_token="c-lock-reg") as reg_client,
            _auth_client(
                app, session_token="s-lock-me", csrf_token="c-lock-me"
            ) as hod_me_client,
            _auth_client(
                app, session_token="s-lock-beta", csrf_token="c-lock-beta"
            ) as beta_client,
        ):
        # 1. Held Application FOR UPDATE serializes conversion & prevents wasted sequence
            async with app_db.tenant_session(
                TenantContext(tenant_id=ta, tenant_slug="sis-lock-a", source="test")
            ) as lock_tx:
                await lock_tx.execute(
                    text(
                        "SELECT id FROM applications "
                        "WHERE tenant_id = :ta AND id = :aid FOR UPDATE"
                    ),
                    {"ta": ta, "aid": app1_id},
                )
                stu1_id = uuid.uuid4()
                await lock_tx.execute(
                    text(
                        "INSERT INTO student_number_counters (tenant_id, cohort_key, last_seq) "
                        "VALUES (:ta, '2027', 1) "
                        "ON CONFLICT (tenant_id, cohort_key) DO UPDATE SET last_seq = "
                        "student_number_counters.last_seq + 1"
                    ),
                    {"ta": ta},
                )
                await lock_tx.execute(
                    text(
                        "INSERT INTO students "
                        "(id, tenant_id, student_number, admission_application_id, "
                        "applicant_id, status, enrolled_at) "
                        "VALUES (:sid, :ta, 'STU-2027-000001', :app_id, :ap_id, 'enrolled', :now)"
                    ),
                    {"sid": stu1_id, "ta": ta, "app_id": app1_id, "ap_id": ap1_id, "now": now},
                )
                await lock_tx.execute(
                    text(
                        "INSERT INTO student_academic_associations "
                        "(id, tenant_id, student_id, department_id, program_id, academic_year_id, "
                        "academic_term_id, cohort_label, academic_status, "
                        "is_primary, effective_from) "
                        "VALUES (:id, :ta, :sid, :dcs, :pcs, :ay, :tm, 'AY27', 'active', true, :dt)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ta": ta,
                        "sid": stu1_id,
                        "dcs": dept_cs,
                        "pcs": prog_cs,
                        "ay": ay_id,
                        "tm": term_id,
                        "dt": now.date(),
                    },
                )
                conv_wait = asyncio.create_task(
                    reg_client.post(
                        "/api/v1/sis/students/convert",
                        json={"application_id": str(app1_id)},
                    )
                )
                await asyncio.sleep(0.15)
            conv_wait_res = await conv_wait
            assert conv_wait_res.status_code == 409
            assert conv_wait_res.json()["code"] == "APPLICATION_ALREADY_CONVERTED"

            async with app_db.tenant_session(
                TenantContext(tenant_id=ta, tenant_slug="sis-lock-a", source="test")
            ) as seq_chk:
                assert (
                    await seq_chk.execute(
                        text(
                            "SELECT last_seq FROM student_number_counters WHERE cohort_key = '2027'"
                        )
                    )
                ).scalar_one() == 1

            # 2. Convert app2 and run concurrent student + academic association updates
            conv2 = await reg_client.post(
                "/api/v1/sis/students/convert",
                json={"application_id": str(app2_id)},
            )
            assert conv2.status_code == 201, conv2.text
            stu2_id = conv2.json()["id"]

            upd_stu_res, upd_assoc_res = await asyncio.gather(
                reg_client.patch(
                    f"/api/v1/sis/students/{stu2_id}",
                    json={"preferred_name": "Concurrent Preferred"},
                ),
                reg_client.patch(
                    f"/api/v1/sis/students/{stu2_id}/academic",
                    json={"notes": "Concurrent Assoc Note"},
                ),
            )
            assert upd_stu_res.status_code == 200, upd_stu_res.text
            assert upd_assoc_res.status_code == 200, upd_assoc_res.text

            final_stu = await reg_client.get(f"/api/v1/sis/students/{stu2_id}")
            assert final_stu.status_code == 200
            assert final_stu.json()["preferred_name"] == "Concurrent Preferred"
            assert final_stu.json()["academic_associations"][0]["notes"] == "Concurrent Assoc Note"

            # 3. Single-TX department scope enforcement & cross-tenant isolation
            assert (
                await hod_me_client.get(f"/api/v1/sis/students/{stu2_id}")
            ).status_code == 403
            assert (
                await hod_me_client.get(f"/api/v1/sis/students/{stu2_id}/academic")
            ).status_code == 403
            assert (
                await hod_me_client.patch(
                    f"/api/v1/sis/students/{stu2_id}",
                    json={"preferred_name": "Denied"},
                )
            ).status_code == 403
            assert (
                await hod_me_client.patch(
                    f"/api/v1/sis/students/{stu2_id}/academic",
                    json={"notes": "Denied"},
                )
            ).status_code == 403
            assert (
                await hod_me_client.post(
                    "/api/v1/sis/students/convert",
                    json={"application_id": str(app1_id)},
                )
            ).status_code == 403

            assert (
                await beta_client.get(f"/api/v1/sis/students/{stu2_id}")
            ).status_code == 404
            assert (
                await beta_client.get(f"/api/v1/sis/students/{stu2_id}/academic")
            ).status_code == 404
    finally:
        await app_db.dispose()
        await mig_db.dispose()
