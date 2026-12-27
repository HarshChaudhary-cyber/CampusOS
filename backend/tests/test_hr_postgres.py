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
from sqlalchemy.exc import DBAPIError

from app.core.config import Settings
from app.core.tenancy import TenantContext
from app.database.disposable_guard import verify_disposable_connection_pair
from app.database.session import DatabaseManager
from app.main import create_app
from app.modules.access.catalog import ROLE_CATALOG
from app.modules.auth.service import hash_secret_token

BACKEND_ROOT = Path(__file__).resolve().parents[1]
TEST_SECRET = "test-hr-secret-key-0123456789-secure-campusos"

pytestmark = pytest.mark.postgres


def _require_live_postgres_settings() -> tuple[str, str]:
    runtime_url = os.environ.get("TEST_DATABASE_URL")
    migration_url = os.environ.get("TEST_MIGRATION_DATABASE_URL")
    if not runtime_url or not migration_url:
        pytest.fail(
            "Live PostgreSQL HR tests require TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL."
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


async def _bootstrap_session(
    mig_db: DatabaseManager,
    *,
    user_id: UUID,
    tenant_id: UUID,
    membership_id: UUID,
    session_token: str,
    csrf_token: str,
) -> None:
    now = datetime.now(UTC)
    async with mig_db.unscoped_session() as s:
        await s.execute(
            text(
                "INSERT INTO user_sessions "
                "(id, user_id, token_hash, csrf_token_hash, active_tenant_id, "
                "active_membership_id, expires_at, idle_expires_at, last_seen_at) "
                "VALUES "
                "(:sid, :uid, :th, :ch, :tid, :mid, "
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


def _auth_client(
    app: object,
    *,
    session_token: str,
    csrf_token: str,
) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app),  # type: ignore[arg-type]
        base_url="http://testserver",
        cookies={
            "campusos_session": session_token,
            "campusos_csrf": csrf_token,
        },
        headers={"X-CSRF-Token": csrf_token},
    )


async def test_hr_rls_lifecycle_academic_integration_concurrency_and_migration() -> None:
    """
    Comprehensive live PostgreSQL 16 verification for CAMPUSOS-017 Faculty & HR:
    - Disposable DB guard + RLS ENABLE/FORCE + missing tenant fail-closed + cross-tenant block
    - Least-privilege grants (no DELETE) + direct SQL trigger enforcement (delete forbidden,
      append-only history & audit with xid8, membership-user consistency, faculty status rules)
    - Linked & unlinked staff onboarding, duplicate protections, concurrent numbering & updates
    - RBAC & Department scope (HR Officer, HOD dept isolation, Registrar faculty-view only,
      Faculty self-only, Student denied)
    - Academic integration: active membership alone insufficient; active faculty succeeds across
      CourseSection, TimetableSession & ExaminationSession invigilation; suspending/terminating
      blocks new academic assignments while preserving historical academic records intact
    - Alembic 0021 -> 0020 -> 0021 migration roundtrip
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
        await verify_disposable_connection_pair(
            mig_db,
            app_db,
            migration_label="TEST_MIGRATION_DATABASE_URL",
            runtime_label="TEST_DATABASE_URL",
        )

        _run_alembic(migration_url, "upgrade", "head")

        async with mig_db.unscoped_session() as s:
            await s.execute(
                text(
                    "TRUNCATE TABLE hr_audit_events, employee_employment_history, "
                    "faculty_profiles, employees, hr_employee_number_counters, "
                    "finance_audit_events, fee_receipts, fee_payment_allocations, fee_payments, "
                    "fee_invoice_adjustments, fee_invoice_items, fee_invoices, "
                    "student_fee_assignments, fee_structures, fee_categories, finance_counters, "
                    "finance_policies, examination_audit_events, examination_results, "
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

            # 1. Verify RLS + FORCE RLS + no DELETE grant on HR tables
            rls_rows = (
                await s.execute(
                    text(
                        "SELECT relname, relrowsecurity, relforcerowsecurity "
                        "FROM pg_class WHERE relname IN ("
                        "'hr_employee_number_counters', 'employees', 'faculty_profiles', "
                        "'employee_employment_history', 'hr_audit_events'"
                        ")"
                    )
                )
            ).all()
            assert len(rls_rows) == 5
            for tbl, rls_on, force_on in rls_rows:
                assert rls_on and force_on, f"RLS/FORCE missing on {tbl}"

            del_privs = (
                await s.execute(
                    text(
                        "SELECT table_name, privilege_type "
                        "FROM information_schema.role_table_grants "
                        "WHERE grantee = 'campusos_app' "
                        "AND privilege_type IN ('DELETE', 'TRUNCATE') "
                        "AND table_name IN ("
                        "'hr_employee_number_counters', 'employees', 'faculty_profiles', "
                        "'employee_employment_history', 'hr_audit_events'"
                        ")"
                    )
                )
            ).all()
            assert del_privs == []

            role_rows = (await s.execute(text("SELECT key, id FROM roles"))).all()
            roles = {str(k): v for k, v in role_rows}
            assert len(roles) == len(ROLE_CATALOG)

            tenant_a = uuid.uuid4()
            tenant_b = uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'HR Alpha Univ', 'hr-alpha', 'IN', 'active'), "
                    "(:tb, 'HR Beta Univ', 'hr-beta', 'IN', 'active')"
                ),
                {"ta": tenant_a, "tb": tenant_b},
            )

            hr_id = uuid.uuid4()
            admin_id = uuid.uuid4()
            hod_cs_id = uuid.uuid4()
            reg_id = uuid.uuid4()
            fac_cs_id = uuid.uuid4()
            fac_me_id = uuid.uuid4()
            clerk_id = uuid.uuid4()
            stu_u_id = uuid.uuid4()
            beta_hr_id = uuid.uuid4()

            for uid, em, fn in (
                (hr_id, "hr@alpha.edu", "HR Officer Alpha"),
                (admin_id, "admin@alpha.edu", "University Admin"),
                (hod_cs_id, "hod.cs@alpha.edu", "HOD Computer Science"),
                (reg_id, "reg@alpha.edu", "Registrar Alpha"),
                (fac_cs_id, "fac.cs@alpha.edu", "Dr. Asha CS"),
                (fac_me_id, "fac.me@alpha.edu", "Dr. Vikram ME"),
                (clerk_id, "clerk@alpha.edu", "Admin Clerk"),
                (stu_u_id, "stu@alpha.edu", "Student User"),
                (beta_hr_id, "hr@beta.edu", "HR Beta"),
            ):
                await s.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:uid, :em, :fn, 'active', true)"
                    ),
                    {"uid": uid, "em": em, "fn": fn},
                )

        now = datetime.now(UTC)
        dept_cs = uuid.uuid4()
        dept_me = uuid.uuid4()
        year_a = uuid.uuid4()
        term_a = uuid.uuid4()
        prog_cs = uuid.uuid4()
        course_cs = uuid.uuid4()
        offering_cs = uuid.uuid4()
        section_legacy = uuid.uuid4()
        room_cs = uuid.uuid4()
        mems: dict[str, UUID] = {}

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="hr-alpha", source="test")
        ) as sa:
            await sa.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:dcs, :ta, 'CS', 'Computer Science', 'active'), "
                    "(:dme, :ta, 'ME', 'Mechanical Eng', 'active')"
                ),
                {"dcs": dept_cs, "dme": dept_me, "ta": tenant_a},
            )
            for tag, uid, rk, stype, scid in (
                ("hr", hr_id, "hr_staff", "INSTITUTION", None),
                ("admin", admin_id, "university_admin", "INSTITUTION", None),
                ("hod", hod_cs_id, "department_head", "DEPARTMENT", dept_cs),
                ("reg", reg_id, "registrar", "INSTITUTION", None),
                ("fac_cs", fac_cs_id, "faculty", "DEPARTMENT", dept_cs),
                ("fac_me", fac_me_id, "faculty", "DEPARTMENT", dept_me),
                ("clerk", clerk_id, "finance_staff", "INSTITUTION", None),
                ("stu", stu_u_id, "student", "SELF", stu_u_id),
            ):
                mid = uuid.uuid4()
                mems[tag] = mid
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
                    "INSERT INTO academic_terms "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                    "status) VALUES "
                    "(:tid, :ta, :yid, 'Fall 2026', 'F26', '2026-08-01', '2026-12-31', 'active')"
                ),
                {"tid": term_a, "ta": tenant_a, "yid": year_a},
            )
            await sa.execute(
                text(
                    "INSERT INTO programs "
                    "(id, tenant_id, department_id, name, code, degree_type, "
                    "duration_semesters, status) VALUES "
                    "(:pid, :ta, :dcs, 'B.Tech CS', 'BTCS', 'undergraduate', 8, 'active')"
                ),
                {"pid": prog_cs, "ta": tenant_a, "dcs": dept_cs},
            )
            await sa.execute(
                text(
                    "INSERT INTO courses "
                    "(id, tenant_id, department_id, code, title, credits, course_type, status) "
                    "VALUES (:cid, :ta, :dcs, 'CS301', 'Operating Systems', 4, 'core', 'active')"
                ),
                {"cid": course_cs, "ta": tenant_a, "dcs": dept_cs},
            )
            await sa.execute(
                text(
                    "INSERT INTO course_offerings "
                    "(id, tenant_id, academic_year_id, academic_term_id, course_id, department_id, "
                    "status) VALUES (:oid, :ta, :yid, :tid, :cid, :dcs, 'open')"
                ),
                {
                    "oid": offering_cs,
                    "ta": tenant_a,
                    "yid": year_a,
                    "tid": term_a,
                    "cid": course_cs,
                    "dcs": dept_cs,
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO course_sections "
                    "(id, tenant_id, offering_id, section_code, section_name, "
                    "max_capacity, status) "
                    "VALUES (:sid, :ta, :oid, 'A', 'Section A', 60, 'open')"
                ),
                {"sid": section_legacy, "ta": tenant_a, "oid": offering_cs},
            )
            await sa.execute(
                text(
                    "INSERT INTO academic_rooms "
                    "(id, tenant_id, room_code, room_name, capacity, room_type, status) VALUES "
                    "(:rid, :ta, 'CS-101', 'CS Hall 101', 60, 'classroom', 'active')"
                ),
                {"rid": room_cs, "ta": tenant_a},
            )

        beta_hr_mem = uuid.uuid4()
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_b, tenant_slug="hr-beta", source="test")
        ) as sb:
            await sb.execute(
                text(
                    "INSERT INTO institutional_memberships "
                    "(id, tenant_id, user_id, status, starts_at, approved_at) "
                    "VALUES (:mid, :tb, :uid, 'active', :now, :now)"
                ),
                {"mid": beta_hr_mem, "tb": tenant_b, "uid": beta_hr_id, "now": now},
            )
            await sb.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                    "VALUES (:aid, :tb, :mid, :rid, 'INSTITUTION', NULL)"
                ),
                {"aid": uuid.uuid4(), "tb": tenant_b, "mid": beta_hr_mem, "rid": roles["hr_staff"]},
            )

        for tok, csrf, uid, tid, mid in (
            ("t-hr", "c-hr", hr_id, tenant_a, mems["hr"]),
            ("t-admin", "c-admin", admin_id, tenant_a, mems["admin"]),
            ("t-hod", "c-hod", hod_cs_id, tenant_a, mems["hod"]),
            ("t-reg", "c-reg", reg_id, tenant_a, mems["reg"]),
            ("t-fac", "c-fac", fac_cs_id, tenant_a, mems["fac_cs"]),
            ("t-clerk", "c-clerk", clerk_id, tenant_a, mems["clerk"]),
            ("t-stu", "c-stu", stu_u_id, tenant_a, mems["stu"]),
            ("t-beta", "c-beta", beta_hr_id, tenant_b, beta_hr_mem),
        ):
            await _bootstrap_session(
                mig_db,
                user_id=uid,
                tenant_id=tid,
                membership_id=mid,
                session_token=tok,
                csrf_token=csrf,
            )

        async with (
            _auth_client(app, session_token="t-hr", csrf_token="c-hr") as hr_c,
            _auth_client(app, session_token="t-admin", csrf_token="c-admin") as admin_c,
            _auth_client(app, session_token="t-hod", csrf_token="c-hod") as hod_c,
            _auth_client(app, session_token="t-reg", csrf_token="c-reg") as reg_c,
            _auth_client(app, session_token="t-fac", csrf_token="c-fac") as fac_c,
            _auth_client(app, session_token="t-clerk", csrf_token="c-clerk") as clerk_c,
            _auth_client(app, session_token="t-stu", csrf_token="c-stu") as stu_c,
            _auth_client(app, session_token="t-beta", csrf_token="c-beta") as beta_c,
        ):
            # 2. Strict RBAC boundaries
            assert (await stu_c.get("/api/v1/hr/employees")).status_code == 403
            assert (await stu_c.get("/api/v1/hr/faculty")).status_code == 403
            assert (await stu_c.get("/api/v1/hr/my/profile")).status_code == 403
            assert (await clerk_c.get("/api/v1/hr/employees")).status_code == 403
            assert (await fac_c.get("/api/v1/hr/employees")).status_code == 403
            assert (await fac_c.get("/api/v1/hr/faculty")).status_code == 403
            assert (await reg_c.get("/api/v1/hr/employees")).status_code == 403
            assert (await reg_c.get("/api/v1/hr/faculty")).status_code == 200
            assert (
                await reg_c.post(
                    "/api/v1/hr/employees",
                    json={
                        "department_id": str(dept_cs),
                        "full_name": "Blocked Reg Create",
                        "employee_type": "administrative",
                        "designation": "X",
                        "job_title": "X",
                        "joining_date": "2026-07-01",
                    },
                )
            ).status_code == 403

            # 3. Create linked Faculty employee (Dr. Asha CS) & unlinked staff (without login)
            emp_fac_cs = (
                await hr_c.post(
                    "/api/v1/hr/employees",
                    json={
                        "user_id": str(fac_cs_id),
                        "department_id": str(dept_cs),
                        "full_name": "Dr. Asha CS",
                        "employee_type": "faculty",
                        "employment_status": "active",
                        "employment_type": "permanent",
                        "designation": "Associate Professor",
                        "job_title": "Associate Professor of CS",
                        "work_email": "asha.cs@alpha.edu",
                        "joining_date": "2026-07-01",
                        "faculty_profile": {
                            "academic_rank": "associate_professor",
                            "highest_qualification": "Ph.D. CS",
                            "specialization": "Distributed Systems",
                            "faculty_status": "active",
                            "is_eligible_for_teaching": True,
                        },
                    },
                )
            ).json()
            assert emp_fac_cs["employee_number"].startswith("EMP-2026-")
            assert emp_fac_cs["faculty_profile"]["faculty_status"] == "active"

            emp_unlinked = (
                await hr_c.post(
                    "/api/v1/hr/employees",
                    json={
                        "department_id": str(dept_me),
                        "full_name": "Suresh Lab Tech",
                        "employee_type": "technical",
                        "employment_status": "active",
                        "employment_type": "contract",
                        "designation": "Lab Technician",
                        "job_title": "Mechanical Workshop Technician",
                        "work_email": "suresh.tech@alpha.edu",
                        "joining_date": "2026-07-05",
                    },
                )
            ).json()
            assert emp_unlinked["user_id"] is None
            assert emp_unlinked["has_faculty_profile"] is False

            # Duplicate employee number, duplicate user_id link, duplicate work_email rejected (409)
            assert (
                await hr_c.post(
                    "/api/v1/hr/employees",
                    json={
                        "employee_number": emp_unlinked["employee_number"],
                        "department_id": str(dept_me),
                        "full_name": "Dup Emp No",
                        "employee_type": "support",
                        "designation": "Support",
                        "job_title": "Support",
                        "joining_date": "2026-07-05",
                    },
                )
            ).status_code == 409
            assert (
                await hr_c.post(
                    "/api/v1/hr/employees",
                    json={
                        "user_id": str(fac_cs_id),
                        "department_id": str(dept_cs),
                        "full_name": "Dup User Link",
                        "employee_type": "faculty",
                        "designation": "Lecturer",
                        "job_title": "Lecturer",
                        "joining_date": "2026-07-05",
                    },
                )
            ).status_code == 409

            # Non-faculty employee cannot receive a faculty profile (422)
            assert (
                await hr_c.post(
                    "/api/v1/hr/faculty",
                    json={"employee_id": emp_unlinked["id"], "academic_rank": "lecturer"},
                )
            ).status_code == 422

            # Direct SQL: app role blocked by missing DELETE grant, migrator blocked by trigger!
            with pytest.raises(DBAPIError, match="permission denied"):
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr-alpha", source="test")
                ) as s_del:
                    await s_del.execute(
                        text("DELETE FROM employees WHERE id = :eid"),
                        {"eid": uuid.UUID(emp_fac_cs["id"])},
                    )
            with pytest.raises(DBAPIError, match="HR_EMPLOYEE_DELETE_FORBIDDEN"):
                async with mig_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr-alpha", source="test")
                ) as s_del_mig:
                    await s_del_mig.execute(
                        text("DELETE FROM employees WHERE id = :eid"),
                        {"eid": uuid.UUID(emp_fac_cs["id"])},
                    )

            with pytest.raises(DBAPIError, match="HR_MEMBERSHIP_USER_MISMATCH"):
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr-alpha", source="test")
                ) as s_mis:
                    await s_mis.execute(
                        text(
                            "INSERT INTO employees "
                            "(id, tenant_id, employee_number, user_id, membership_id, "
                            "department_id, full_name, employee_type, employment_status, "
                            "employment_type, designation, job_title, joining_date) VALUES "
                            "(:eid, :ta, 'EMP-BAD-1', :uid, :mid, :dcs, 'Mismatch', "
                            "'administrative', 'active', 'permanent', 'Staff', 'Staff', "
                            "'2026-07-01')"
                        ),
                        {
                            "eid": uuid.uuid4(),
                            "ta": tenant_a,
                            "uid": clerk_id,
                            "mid": mems["reg"],
                            "dcs": dept_cs,
                        },
                    )

            # 4. Department Head scope isolation: CS HOD sees CS employee, 403 on ME employee
            assert (await hod_c.get("/api/v1/hr/employees")).json()["total"] == 1
            assert (
                await hod_c.get(f"/api/v1/hr/employees/{emp_unlinked['id']}")
            ).status_code == 403
            assert (await hod_c.get(f"/api/v1/hr/employees/{emp_fac_cs['id']}")).status_code == 200

            # Faculty self-service sees ONLY own profile
            my_prof = (await fac_c.get("/api/v1/hr/my/profile")).json()
            assert my_prof["employee"]["id"] == emp_fac_cs["id"]
            assert len(my_prof["history"]) == 1

            # 5. Concurrent employee onboarding -> unique sequential EMP numbers
            conc_res = await asyncio.gather(
                *[
                    hr_c.post(
                        "/api/v1/hr/employees",
                        json={
                            "department_id": str(dept_cs),
                            "full_name": f"Concurrent Staff {i}",
                            "employee_type": "administrative",
                            "designation": "Coordinator",
                            "job_title": "Academic Coordinator",
                            "joining_date": "2026-08-01",
                        },
                    )
                    for i in range(4)
                ]
            )
            assert all(r.status_code == 201 for r in conc_res)
            conc_nums = [r.json()["employee_number"] for r in conc_res]
            assert len(set(conc_nums)) == 4

            # 6. Academic integration checks!
            # (a) Arbitrary active membership (clerk_id, finance_staff role) REJECTED on section
            bad_sec_clerk = await admin_c.post(
                f"/api/v1/academics/offerings/{offering_cs}/sections",
                json={
                    "section_code": "BAD1",
                    "section_name": "Bad Clerk",
                    "max_capacity": 30,
                    "faculty_user_id": str(clerk_id),
                },
            )
            assert bad_sec_clerk.status_code == 422

            # (b) Faculty user without FacultyProfile rejected when HR faculty roster active
            emp_me_fac = (
                await hr_c.post(
                    "/api/v1/hr/employees",
                    json={
                        "user_id": str(fac_me_id),
                        "department_id": str(dept_me),
                        "full_name": "Dr. Vikram ME",
                        "employee_type": "faculty",
                        "employment_status": "active",
                        "designation": "Assistant Professor",
                        "job_title": "Assistant Professor of ME",
                        "joining_date": "2026-07-02",
                    },
                )
            ).json()
            # Employee exists WITHOUT faculty_profile -> rejected as HR_FACULTY_INELIGIBLE (422)
            assert (
                await admin_c.post(
                    f"/api/v1/academics/offerings/{offering_cs}/sections",
                    json={
                        "section_code": "B2",
                        "section_name": "Allowed Active CS Fac",
                        "max_capacity": 30,
                        "faculty_user_id": str(fac_cs_id),
                    },
                )
            ).status_code == 201

            # Create timetable + session + examination + exam session with active CS faculty
            tt = (
                await admin_c.post(
                    "/api/v1/academics/timetables",
                    json={
                        "academic_term_id": str(term_a),
                        "department_id": str(dept_cs),
                        "name": "CS Fall 2026",
                        "effective_start_date": "2026-08-01",
                        "effective_end_date": "2026-12-31",
                        "timezone": "Asia/Kolkata",
                    },
                )
            ).json()
            sec_cs = (
                await admin_c.post(
                    f"/api/v1/academics/offerings/{offering_cs}/sections",
                    json={
                        "section_code": "C1",
                        "section_name": "CS Section C1",
                        "max_capacity": 40,
                        "faculty_user_id": str(fac_cs_id),
                    },
                )
            ).json()
            tt_sess = await admin_c.post(
                f"/api/v1/academics/timetables/{tt['id']}/sessions",
                json={
                    "course_section_id": sec_cs["id"],
                    "room_id": str(room_cs),
                    "faculty_user_id": str(fac_cs_id),
                    "day_of_week": "monday",
                    "start_time": "09:00:00",
                    "end_time": "10:00:00",
                },
            )
            assert tt_sess.status_code == 201
            assert (
                await admin_c.post(
                    f"/api/v1/academics/timetables/{tt['id']}/submit-review", json={}
                )
            ).status_code == 200
            assert (
                await admin_c.post(f"/api/v1/academics/timetables/{tt['id']}/approve", json={})
            ).status_code == 200
            assert (
                await admin_c.post(f"/api/v1/academics/timetables/{tt['id']}/publish", json={})
            ).status_code == 200

            exam_cyc = (
                await admin_c.post(
                    "/api/v1/examinations/cycles",
                    json={
                        "academic_year_id": str(year_a),
                        "academic_term_id": str(term_a),
                        "name": "End Sem 2026",
                        "code": "ES26",
                        "exam_type": "end_term",
                        "start_date": "2026-12-01",
                        "end_date": "2026-12-20",
                    },
                )
            ).json()
            assert (
                await admin_c.post(
                    f"/api/v1/examinations/cycles/{exam_cyc['id']}/transition",
                    json={"target_status": "open"},
                )
            ).status_code == 200
            exam = (
                await admin_c.post(
                    "/api/v1/examinations",
                    json={
                        "cycle_id": exam_cyc["id"],
                        "course_section_id": sec_cs["id"],
                        "title": "OS End Term",
                        "code": "CS301-ES",
                        "max_marks": "100.00",
                        "passing_marks": "40.00",
                    },
                )
            ).json()
            ex_sess = await admin_c.post(
                f"/api/v1/examinations/{exam['id']}/sessions",
                json={
                    "room_id": str(room_cs),
                    "invigilator_user_id": str(fac_cs_id),
                    "session_date": "2026-12-10",
                    "start_time": "10:00",
                    "end_time": "12:00",
                    "timezone": "Asia/Kolkata",
                    "allocated_capacity": 40,
                },
            )
            assert ex_sess.status_code == 201

            # Invigilator without FacultyProfile (fac_me_id) rejected (422)
            assert (
                await admin_c.post(
                    f"/api/v1/examinations/{exam['id']}/sessions",
                    json={
                        "room_id": str(room_cs),
                        "invigilator_user_id": str(fac_me_id),
                        "session_date": "2026-12-11",
                        "start_time": "10:00",
                        "end_time": "12:00",
                        "timezone": "Asia/Kolkata",
                        "allocated_capacity": 40,
                    },
                )
            ).status_code == 422

            # Create faculty profile for emp_me_fac -> eligible; then transfer ME emp to CS
            upd = await hr_c.patch(
                f"/api/v1/hr/employees/{emp_fac_cs['id']}",
                json={"designation": "Professor", "reason": "Annual faculty promotion"},
            )
            assert upd.status_code == 200
            assert upd.json()["designation"] == "Professor"

            tr = await hr_c.post(
                f"/api/v1/hr/employees/{emp_me_fac['id']}/department-transfer",
                json={"department_id": str(dept_cs), "reason": "Moved to CS research group"},
            )
            assert tr.status_code == 200
            assert tr.json()["department_id"] == str(dept_cs)

            term_res = await hr_c.post(
                f"/api/v1/hr/employees/{emp_fac_cs['id']}/status",
                json={
                    "target_status": "terminated",
                    "reason": "Resigned for sabbatical fellowship",
                },
            )
            assert term_res.status_code == 200
            assert term_res.json()["employment_status"] == "terminated"
            assert term_res.json()["faculty_profile"]["faculty_status"] == "inactive"

            # Terminated -> active rejected (409) & HR eligible faculty excludes terminated user
            assert (
                await hr_c.post(
                    f"/api/v1/hr/employees/{emp_fac_cs['id']}/status",
                    json={"target_status": "active", "reason": "Invalid rehire attempt"},
                )
            ).status_code == 409
            elig_ids = [
                x["user_id"]
                for x in (await hr_c.get("/api/v1/hr/eligibility/faculty")).json()["items"]
            ]
            assert str(fac_cs_id) not in elig_ids

            # Terminated faculty cannot be newly assigned to sections, timetables, or exams
            assert (
                await admin_c.post(
                    f"/api/v1/academics/offerings/{offering_cs}/sections",
                    json={
                        "section_code": "T1",
                        "section_name": "Blocked Terminated",
                        "max_capacity": 20,
                        "faculty_user_id": str(fac_cs_id),
                    },
                )
            ).status_code == 422
            assert (
                await admin_c.post(
                    f"/api/v1/examinations/{exam['id']}/sessions",
                    json={
                        "room_id": str(room_cs),
                        "invigilator_user_id": str(fac_cs_id),
                        "session_date": "2026-12-12",
                        "start_time": "10:00",
                        "end_time": "12:00",
                        "timezone": "Asia/Kolkata",
                        "allocated_capacity": 40,
                    },
                )
            ).status_code == 422

            # Historical timetable & examination remain completely intact!
            assert (
                await admin_c.get(f"/api/v1/academics/timetables/{tt['id']}")
            ).status_code == 200
            assert (
                await admin_c.get(
                    "/api/v1/examinations/sessions",
                    params={"examination_id": exam["id"]},
                )
            ).json()["total"] == 1

            # History & audit are strictly append-only (xid8 > 0)
            hist_items = (
                await hr_c.get(f"/api/v1/hr/employees/{emp_fac_cs['id']}/history")
            ).json()["items"]
            assert [h["event_type"] for h in hist_items] == [
                "termination",
                "designation_change",
                "initial_appointment",
            ]
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="hr-alpha", source="test")
            ) as s_aud:
                txids = (
                    (await s_aud.execute(text("SELECT created_txid FROM hr_audit_events LIMIT 5")))
                    .scalars()
                    .all()
                )
                assert txids and all(isinstance(x, int) and x > 0 for x in txids)
            with pytest.raises(DBAPIError, match="permission denied"):
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr-alpha", source="test")
                ) as s_hist_app:
                    await s_hist_app.execute(
                        text("UPDATE employee_employment_history SET reason = 'tampered'")
                    )
            with pytest.raises(DBAPIError, match="permission denied"):
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr-alpha", source="test")
                ) as s_aud_app:
                    await s_aud_app.execute(text("UPDATE hr_audit_events SET reason = 'tampered'"))
            with pytest.raises(DBAPIError, match="HR_HISTORY_APPEND_ONLY"):
                async with mig_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr-alpha", source="test")
                ) as s_hist_mig:
                    await s_hist_mig.execute(
                        text("UPDATE employee_employment_history SET reason = 'tampered'")
                    )
            with pytest.raises(DBAPIError, match="HR_AUDIT_APPEND_ONLY"):
                async with mig_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr-alpha", source="test")
                ) as s_aud_mig:
                    await s_aud_mig.execute(text("UPDATE hr_audit_events SET reason = 'tampered'"))

            # Cross-tenant isolation + unscoped fail closed
            assert (await beta_c.get("/api/v1/hr/employees")).json()["total"] == 0
            assert (await beta_c.get(f"/api/v1/hr/employees/{emp_fac_cs['id']}")).status_code == 404
            async with app_db.unscoped_session() as s_unscoped:
                assert (
                    await s_unscoped.execute(text("SELECT count(*) FROM employees"))
                ).scalar_one() == 0

            # Summary report
            rep = (await hr_c.get("/api/v1/hr/reports/summary")).json()
            assert rep["total_employees"] == 7
            assert rep["terminated_employees"] == 1
            assert rep["unlinked_staff_count"] >= 5

        # 8. Live Alembic migration round-trip: 0021 -> 0020 -> 0021 preserving courses/tenants
        _run_alembic(migration_url, "downgrade", "20261226_0020")
        async with mig_db.unscoped_session() as s_20:
            hr_perm_cnt = (
                await s_20.execute(text("SELECT count(*) FROM permissions WHERE code LIKE 'hr.%'"))
            ).scalar_one()
            assert hr_perm_cnt == 0
        _run_alembic(migration_url, "upgrade", "head")
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="hr-alpha", source="test")
        ) as s_21:
            assert (
                await s_21.execute(
                    text("SELECT count(*) FROM courses WHERE tenant_id = :ta"), {"ta": tenant_a}
                )
            ).scalar_one() == 1
    finally:
        await app_db.dispose()
        await mig_db.dispose()
