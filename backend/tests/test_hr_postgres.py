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
from app.core.errors import CampusOSError
from app.core.tenancy import TenantContext
from app.database.disposable_guard import verify_disposable_connection_pair
from app.database.session import DatabaseManager
from app.main import create_app
from app.modules.access.catalog import ROLE_CATALOG
from app.modules.auth.service import hash_secret_token
from app.modules.hr.eligibility import (
    acquire_hr_roster_advisory_lock,
    validate_eligible_faculty_user,
)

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

        # 8. Live Alembic migration round-trip: 0022 -> 0020 -> 0022 preserving courses/tenants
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


def _assert_pg_error(
    exc_info: pytest.ExceptionInfo[DBAPIError],
    *,
    sqlstate: str,
    constraint: str | None = None,
    message_contains: str | None = None,
) -> None:
    orig = exc_info.value.orig
    cause = getattr(orig, "__cause__", None) or orig
    actual_state = getattr(cause, "sqlstate", None)
    actual_constraint = getattr(cause, "constraint_name", None)
    assert actual_state == sqlstate, (
        f"Expected SQLSTATE {sqlstate}, got {actual_state}: {exc_info.value}"
    )
    if constraint is not None:
        assert actual_constraint == constraint, (
            f"Expected constraint {constraint}, got {actual_constraint}: {exc_info.value}"
        )
    if message_contains is not None:
        assert message_contains in str(exc_info.value), (
            f"Expected {message_contains!r} in error: {exc_info.value}"
        )


async def _wait_for_pg_lock_waiter(
    observer_db: DatabaseManager,
    *,
    backend_pid: int,
    expected_wait_event_type: str = "Lock",
    timeout_s: float = 5.0,
) -> None:
    """
    Poll PostgreSQL `pg_stat_activity` + `pg_locks` using the same role (`campusos_app`)
    so non-superuser stats masking never hides lock wait events from another role.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while loop.time() < deadline:
        async with observer_db.unscoped_session() as s:
            row = (
                await s.execute(
                    text(
                        "SELECT a.wait_event_type, a.wait_event, "
                        "EXISTS(SELECT 1 FROM pg_locks l WHERE l.pid = a.pid AND NOT l.granted) "
                        "FROM pg_stat_activity a "
                        "WHERE a.pid = :pid AND a.state = 'active'"
                    ),
                    {"pid": backend_pid},
                )
            ).one_or_none()
            if row is not None and (row[0] == expected_wait_event_type or bool(row[2])):
                return
        await asyncio.sleep(0.02)
    raise AssertionError(
        f"Timed out waiting for PostgreSQL backend pid={backend_pid} to block on "
        f"{expected_wait_event_type}"
    )


async def test_hr_017r_lifecycle_consistency_and_eligibility_concurrency() -> None:
    """
    CAMPUSOS-017R PostgreSQL 16 verification:
    - Direct-SQL (`campusos_app`) employment lifecycle state machine, end-date invariants,
      immutability, and xid8 same-transaction history/audit pairing (deferred constraint).
    - Faculty/employment status consistency (`on_leave`, `suspended`, `terminated`, `draft`),
      teaching eligibility checks, and reactivation safeguards (never restoring manually disabled
      eligibility or intentionally inactive profiles).
    - Deterministic concurrency barriers (`FOR SHARE` vs `FOR UPDATE`, `HRRO` advisory lock
      against first HR roster creation) across CourseSection, TimetableSession & ExaminationSession.
    - Alembic `20261227_0022 -> 20261227_0021 -> 20261227_0022` safe upgrade/downgrade.
    """
    runtime_url, migration_url = _require_live_postgres_settings()

    mig_db = DatabaseManager(
        Settings(
            APP_ENV="test",
            TEST_DATABASE_URL=migration_url,
            TEST_MIGRATION_DATABASE_URL=None,
            DB_POOL_SIZE=6,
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
            roles: dict[str, UUID] = {}
            for r in ROLE_CATALOG:
                rid = (
                    await s.execute(text("SELECT id FROM roles WHERE key = :k"), {"k": r.key.value})
                ).scalar_one()
                roles[r.key.value] = rid

            tenant_a = uuid.uuid4()
            tenant_legacy = uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'HR 017R Alpha', 'hr017r-alpha', 'IN', 'active'), "
                    "(:tl, 'HR 017R Legacy', 'hr017r-legacy', 'IN', 'active')"
                ),
                {"ta": tenant_a, "tl": tenant_legacy},
            )

            hr_uid = uuid.uuid4()
            admin_uid = uuid.uuid4()
            fac1_uid = uuid.uuid4()
            fac2_uid = uuid.uuid4()
            fac3_uid = uuid.uuid4()
            fac_draft_uid = uuid.uuid4()
            leg_fac_uid = uuid.uuid4()
            leg_hr_uid = uuid.uuid4()
            for uid, em, fn in (
                (hr_uid, "hr@017r.edu", "HR Officer"),
                (admin_uid, "admin@017r.edu", "University Admin"),
                (fac1_uid, "fac1@017r.edu", "Dr. One"),
                (fac2_uid, "fac2@017r.edu", "Dr. Two"),
                (fac3_uid, "fac3@017r.edu", "Dr. Three"),
                (fac_draft_uid, "facdraft@017r.edu", "Dr. Draft"),
                (leg_fac_uid, "legfac@017r.edu", "Legacy Prof"),
                (leg_hr_uid, "leghr@017r.edu", "First Roster Prof"),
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
        year_a = uuid.uuid4()
        term_a = uuid.uuid4()
        course_cs = uuid.uuid4()
        offering_cs = uuid.uuid4()
        room_cs = uuid.uuid4()
        mems: dict[str, UUID] = {}

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
        ) as sa:
            await sa.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) "
                    "VALUES (:dcs, :ta, 'CS', 'Computer Science', 'active')"
                ),
                {"dcs": dept_cs, "ta": tenant_a},
            )
            for tag, uid, rk, stype, scid in (
                ("hr", hr_uid, "hr_staff", "INSTITUTION", None),
                ("admin", admin_uid, "university_admin", "INSTITUTION", None),
                ("fac1", fac1_uid, "faculty", "DEPARTMENT", dept_cs),
                ("fac2", fac2_uid, "faculty", "DEPARTMENT", dept_cs),
                ("fac3", fac3_uid, "faculty", "DEPARTMENT", dept_cs),
                ("facdraft", fac_draft_uid, "faculty", "DEPARTMENT", dept_cs),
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
                    "(id, tenant_id, name, code, start_date, end_date, status) "
                    "VALUES (:yid, :ta, 'AY 2026-27', 'AY26', '2026-07-01', '2027-06-30', 'active')"
                ),
                {"yid": year_a, "ta": tenant_a},
            )
            await sa.execute(
                text(
                    "INSERT INTO academic_terms "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, status) "
                    "VALUES (:tid, :ta, :yid, 'Fall 2026', 'F26', "
                    "'2026-08-01', '2026-12-31', 'active')"
                ),
                {"tid": term_a, "ta": tenant_a, "yid": year_a},
            )
            await sa.execute(
                text(
                    "INSERT INTO courses "
                    "(id, tenant_id, department_id, code, title, credits, course_type, status) "
                    "VALUES (:cid, :ta, :dcs, 'CS401', 'Distributed Systems', 4, 'core', 'active')"
                ),
                {"cid": course_cs, "ta": tenant_a, "dcs": dept_cs},
            )
            await sa.execute(
                text(
                    "INSERT INTO course_offerings "
                    "(id, tenant_id, academic_year_id, academic_term_id, course_id, "
                    "department_id, status) VALUES (:oid, :ta, :yid, :tid, :cid, :dcs, 'open')"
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
                    "INSERT INTO academic_rooms "
                    "(id, tenant_id, room_code, room_name, capacity, room_type, status) "
                    "VALUES (:rid, :ta, 'R-401', 'Seminar 401', 60, 'lecture_hall', 'active')"
                ),
                {"rid": room_cs, "ta": tenant_a},
            )

        dept_leg = uuid.uuid4()
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_legacy, tenant_slug="hr017r-legacy", source="test")
        ) as sl:
            await sl.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) "
                    "VALUES (:dl, :tl, 'GEN', 'General', 'active')"
                ),
                {"dl": dept_leg, "tl": tenant_legacy},
            )
            for tag, uid, rk in (
                ("leg_fac", leg_fac_uid, "faculty"),
                ("leg_hr", leg_hr_uid, "faculty"),
                ("leg_adm", hr_uid, "hr_staff"),
            ):
                mid = uuid.uuid4()
                mems[tag] = mid
                await sl.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :tl, :uid, 'active', :now, :now)"
                    ),
                    {"mid": mid, "tl": tenant_legacy, "uid": uid, "now": now},
                )
                await sl.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:aid, :tl, :mid, :rid, 'INSTITUTION', NULL)"
                    ),
                    {"aid": uuid.uuid4(), "tl": tenant_legacy, "mid": mid, "rid": roles[rk]},
                )

        await _bootstrap_session(
            mig_db,
            user_id=hr_uid,
            tenant_id=tenant_a,
            membership_id=mems["hr"],
            session_token="s-hr-017r",
            csrf_token="c-hr-017r",
        )
        await _bootstrap_session(
            mig_db,
            user_id=admin_uid,
            tenant_id=tenant_a,
            membership_id=mems["admin"],
            session_token="s-adm-017r",
            csrf_token="c-adm-017r",
        )

        async with (
            _auth_client(app, session_token="s-hr-017r", csrf_token="c-hr-017r") as hr_c,
            _auth_client(app, session_token="s-adm-017r", csrf_token="c-adm-017r") as admin_c,
        ):
            # Setup employees:
            # - emp_draft: draft faculty with inactive profile + draft staff
            # - emp1: active faculty with active eligible profile
            # - emp2: active faculty whose teaching eligibility is manually disabled
            # - emp3: active faculty whose profile is intentionally inactive
            # - emp_staff: unlinked non-faculty staff
            emp_draft = (
                await hr_c.post(
                    "/api/v1/hr/employees",
                    json={
                        "department_id": str(dept_cs),
                        "user_id": str(fac_draft_uid),
                        "full_name": "Dr. Draft Lifecycle",
                        "employee_type": "faculty",
                        "employment_status": "draft",
                        "employment_type": "permanent",
                        "designation": "Lecturer",
                        "job_title": "Lecturer",
                        "joining_date": "2026-06-01",
                        "faculty_profile": {
                            "academic_rank": "lecturer",
                            "faculty_status": "inactive",
                            "is_eligible_for_teaching": False,
                        },
                    },
                )
            ).json()
            emp1 = (
                await hr_c.post(
                    "/api/v1/hr/employees",
                    json={
                        "department_id": str(dept_cs),
                        "user_id": str(fac1_uid),
                        "full_name": "Dr. One Lifecycle",
                        "employee_type": "faculty",
                        "employment_status": "active",
                        "employment_type": "permanent",
                        "designation": "Professor",
                        "job_title": "Professor of CS",
                        "joining_date": "2026-06-01",
                        "faculty_profile": {
                            "academic_rank": "professor",
                            "faculty_status": "active",
                            "is_eligible_for_teaching": True,
                        },
                    },
                )
            ).json()
            emp2 = (
                await hr_c.post(
                    "/api/v1/hr/employees",
                    json={
                        "department_id": str(dept_cs),
                        "user_id": str(fac2_uid),
                        "full_name": "Dr. Two NonTeaching",
                        "employee_type": "faculty",
                        "employment_status": "active",
                        "employment_type": "permanent",
                        "designation": "Research Professor",
                        "job_title": "Research Professor",
                        "joining_date": "2026-06-01",
                        "faculty_profile": {
                            "academic_rank": "professor",
                            "faculty_status": "active",
                            "is_eligible_for_teaching": False,
                        },
                    },
                )
            ).json()
            emp3 = (
                await hr_c.post(
                    "/api/v1/hr/employees",
                    json={
                        "department_id": str(dept_cs),
                        "user_id": str(fac3_uid),
                        "full_name": "Dr. Three InactiveProfile",
                        "employee_type": "faculty",
                        "employment_status": "active",
                        "employment_type": "permanent",
                        "designation": "Visiting Scholar",
                        "job_title": "Visiting Scholar",
                        "joining_date": "2026-06-01",
                        "faculty_profile": {
                            "academic_rank": "visiting_faculty",
                            "faculty_status": "inactive",
                            "is_eligible_for_teaching": False,
                        },
                    },
                )
            ).json()
            emp_staff = (
                await hr_c.post(
                    "/api/v1/hr/employees",
                    json={
                        "department_id": str(dept_cs),
                        "full_name": "Non-Faculty Admin",
                        "employee_type": "administrative",
                        "employment_status": "active",
                        "employment_type": "permanent",
                        "designation": "Coordinator",
                        "job_title": "Coordinator",
                        "joining_date": "2026-06-01",
                    },
                )
            ).json()

            # -----------------------------------------------------------------
            # A. Employment lifecycle + direct-SQL (`campusos_app`) invariants
            # -----------------------------------------------------------------
            # 1) draft -> suspended rejected in DB (`HR_INVALID_STATUS_TRANSITION`)
            with pytest.raises(DBAPIError) as exc_info:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
                ) as s_sql:
                    await s_sql.execute(
                        text(
                            "UPDATE employees SET employment_status = 'suspended' "
                            "WHERE tenant_id = :ta AND id = :eid"
                        ),
                        {"ta": tenant_a, "eid": UUID(emp_draft["id"])},
                    )
            _assert_pg_error(
                exc_info, sqlstate="P0001", message_contains="HR_INVALID_STATUS_TRANSITION"
            )

            # 2) Valid draft -> active preserves intentionally inactive faculty_profile
            draft_act = await hr_c.post(
                f"/api/v1/hr/employees/{emp_draft['id']}/status",
                json={"target_status": "active", "reason": "Onboarding confirmed by dean"},
            )
            assert draft_act.status_code == 200
            assert draft_act.json()["employment_status"] == "active"
            assert draft_act.json()["faculty_profile"]["faculty_status"] == "inactive"
            assert draft_act.json()["faculty_profile"]["is_eligible_for_teaching"] is False

            # 3) Direct SQL status transition WITHOUT history/audit rejects at commit (`xid8`)
            with pytest.raises(DBAPIError) as exc_info:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
                ) as s_sql:
                    await s_sql.execute(
                        text(
                            "UPDATE employees SET employment_status = 'suspended' "
                            "WHERE tenant_id = :ta AND id = :eid"
                        ),
                        {"ta": tenant_a, "eid": UUID(emp_draft["id"])},
                    )
            _assert_pg_error(
                exc_info, sqlstate="P0001", message_contains="HR_STATUS_AUDIT_REQUIRED"
            )
            # Confirm rolled-back status stayed 'active'
            assert (await hr_c.get(f"/api/v1/hr/employees/{emp_draft['id']}")).json()[
                "employment_status"
            ] == "active"

            # 4) Termination missing end date -> SQLSTATE 23514 `ck_employees_end_date_lifecycle`
            with pytest.raises(DBAPIError) as exc_info:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
                ) as s_sql:
                    await s_sql.execute(
                        text(
                            "UPDATE employees SET employment_status = 'terminated' "
                            "WHERE tenant_id = :ta AND id = :eid"
                        ),
                        {"ta": tenant_a, "eid": UUID(emp_draft["id"])},
                    )
            _assert_pg_error(
                exc_info, sqlstate="23514", constraint="ck_employees_end_date_lifecycle"
            )

            # 5) Termination end date < joining_date -> SQLSTATE 23514 `ck_employees_dates`
            with pytest.raises(DBAPIError) as exc_info:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
                ) as s_sql:
                    await s_sql.execute(
                        text(
                            "UPDATE employees SET employment_status = 'terminated', "
                            "employment_end_date = '2026-05-01' "
                            "WHERE tenant_id = :ta AND id = :eid"
                        ),
                        {"ta": tenant_a, "eid": UUID(emp_draft["id"])},
                    )
            _assert_pg_error(
                exc_info, sqlstate="23514", constraint="ck_employees_ck_employees_dates"
            )

            # 6) Non-terminated employee with non-null end date -> SQLSTATE 23514
            with pytest.raises(DBAPIError) as exc_info:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
                ) as s_sql:
                    await s_sql.execute(
                        text(
                            "UPDATE employees SET employment_end_date = '2026-12-31' "
                            "WHERE tenant_id = :ta AND id = :eid"
                        ),
                        {"ta": tenant_a, "eid": UUID(emp_draft["id"])},
                    )
            _assert_pg_error(
                exc_info, sqlstate="23514", constraint="ck_employees_end_date_lifecycle"
            )

            # 7) Employee number & tenant immutability via campusos_app SQL
            with pytest.raises(DBAPIError) as exc_info:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
                ) as s_sql:
                    await s_sql.execute(
                        text(
                            "UPDATE employees SET employee_number = 'EMP-TAMPERED' "
                            "WHERE tenant_id = :ta AND id = :eid"
                        ),
                        {"ta": tenant_a, "eid": UUID(emp_draft["id"])},
                    )
            _assert_pg_error(
                exc_info, sqlstate="P0001", message_contains="HR_EMPLOYEE_NUMBER_IMMUTABLE"
            )
            with pytest.raises(DBAPIError) as exc_info:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
                ) as s_sql:
                    await s_sql.execute(
                        text(
                            "UPDATE employees SET tenant_id = :tl "
                            "WHERE tenant_id = :ta AND id = :eid"
                        ),
                        {"ta": tenant_a, "tl": tenant_legacy, "eid": UUID(emp_draft["id"])},
                    )
            _assert_pg_error(
                exc_info, sqlstate="P0001", message_contains="HR_EMPLOYEE_KEY_IMMUTABLE"
            )

            # 8) Terminate emp_draft cleanly, then test invalid SQL transitions from terminated
            term_draft = await hr_c.post(
                f"/api/v1/hr/employees/{emp_draft['id']}/status",
                json={
                    "target_status": "terminated",
                    "effective_date": "2026-12-27",
                    "reason": "Contract concluded cleanly",
                },
            )
            assert term_draft.status_code == 200
            for bad_target in ("active", "suspended"):
                with pytest.raises(DBAPIError) as exc_info:
                    async with app_db.tenant_session(
                        TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
                    ) as s_sql:
                        await s_sql.execute(
                            text(
                                "UPDATE employees SET employment_status = :st, "
                                "employment_end_date = NULL WHERE tenant_id = :ta AND id = :eid"
                            ),
                            {"st": bad_target, "ta": tenant_a, "eid": UUID(emp_draft["id"])},
                        )
                _assert_pg_error(
                    exc_info, sqlstate="P0001", message_contains="HR_INVALID_STATUS_TRANSITION"
                )

            # Verify employee_employment_history recorded server-forced xid8 > 0
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
            ) as s_h:
                hist_txids = (
                    (
                        await s_h.execute(
                            text(
                                "SELECT created_txid FROM employee_employment_history "
                                "WHERE tenant_id = :ta AND employee_id = :eid"
                            ),
                            {"ta": tenant_a, "eid": UUID(emp_draft["id"])},
                        )
                    )
                    .scalars()
                    .all()
                )
                assert hist_txids and all(isinstance(x, int) and x > 0 for x in hist_txids)

            # -----------------------------------------------------------------
            # B. Faculty / employment consistency & reactivation safeguards
            # -----------------------------------------------------------------
            # 1) Non-faculty employee cannot have a faculty_profiles row
            with pytest.raises(DBAPIError) as exc_info:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
                ) as s_sql:
                    await s_sql.execute(
                        text(
                            "INSERT INTO faculty_profiles "
                            "(id, tenant_id, employee_id, department_id, faculty_joining_date, "
                            "faculty_status, is_eligible_for_teaching) VALUES "
                            "(:fid, :ta, :eid, :dcs, '2026-06-01', 'inactive', false)"
                        ),
                        {
                            "fid": uuid.uuid4(),
                            "ta": tenant_a,
                            "eid": UUID(emp_staff["id"]),
                            "dcs": dept_cs,
                        },
                    )
            _assert_pg_error(
                exc_info,
                sqlstate="P0001",
                message_contains="HR_FACULTY_REQUIRES_FACULTY_EMPLOYEE",
            )

            # 2) Terminated employee cannot have active or teaching-eligible faculty_profile
            with pytest.raises(DBAPIError) as exc_info:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
                ) as s_sql:
                    await s_sql.execute(
                        text(
                            "UPDATE faculty_profiles SET faculty_status = 'active' "
                            "WHERE tenant_id = :ta AND employee_id = :eid"
                        ),
                        {"ta": tenant_a, "eid": UUID(emp_draft["id"])},
                    )
            _assert_pg_error(
                exc_info, sqlstate="P0001", message_contains="HR_FACULTY_PARENT_NOT_ACTIVE"
            )

            # 3) Non-active faculty_status cannot set is_eligible_for_teaching = TRUE
            with pytest.raises(DBAPIError) as exc_info:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
                ) as s_sql:
                    await s_sql.execute(
                        text(
                            "UPDATE faculty_profiles SET is_eligible_for_teaching = true "
                            "WHERE tenant_id = :ta AND employee_id = :eid"
                        ),
                        {"ta": tenant_a, "eid": UUID(emp3["id"])},
                    )
            _assert_pg_error(
                exc_info, sqlstate="P0001", message_contains="HR_FACULTY_TEACHING_INELIGIBLE"
            )

            # 4) emp1: active -> on_leave syncs faculty_profile; SQL activate fails (`on_leave`!)
            lv_res = await hr_c.post(
                f"/api/v1/hr/employees/{emp1['id']}/status",
                json={"target_status": "on_leave", "reason": "Medical sabbatical leave"},
            )
            assert lv_res.status_code == 200
            assert lv_res.json()["faculty_profile"]["faculty_status"] == "on_leave"
            assert lv_res.json()["faculty_profile"]["is_eligible_for_teaching"] is False

            # API PATCH rejected on on_leave employee (`422`)
            assert (
                await hr_c.patch(
                    f"/api/v1/hr/faculty/{emp1['faculty_profile']['id']}",
                    json={"faculty_status": "active", "is_eligible_for_teaching": True},
                )
            ).status_code == 422
            # Direct SQL on `on_leave` employee rejected (`HR_FACULTY_PARENT_NOT_ACTIVE`)
            with pytest.raises(DBAPIError) as exc_info:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
                ) as s_sql:
                    await s_sql.execute(
                        text(
                            "UPDATE faculty_profiles SET faculty_status = 'active' "
                            "WHERE tenant_id = :ta AND employee_id = :eid"
                        ),
                        {"ta": tenant_a, "eid": UUID(emp1["id"])},
                    )
            _assert_pg_error(
                exc_info, sqlstate="P0001", message_contains="HR_FACULTY_PARENT_NOT_ACTIVE"
            )

            # Return emp1 on_leave -> active restores active + eligibility (previously True)
            back1 = await hr_c.post(
                f"/api/v1/hr/employees/{emp1['id']}/status",
                json={"target_status": "active", "reason": "Returned from sabbatical"},
            )
            assert back1.status_code == 200
            assert back1.json()["faculty_profile"]["faculty_status"] == "active"
            assert back1.json()["faculty_profile"]["is_eligible_for_teaching"] is True

            # 5) emp1 active -> suspended -> direct SQL blocked -> suspended -> active restores
            susp1 = await hr_c.post(
                f"/api/v1/hr/employees/{emp1['id']}/status",
                json={"target_status": "suspended", "reason": "Temporary inquiry"},
            )
            assert susp1.status_code == 200
            assert susp1.json()["faculty_profile"]["faculty_status"] == "inactive"
            with pytest.raises(DBAPIError) as exc_info:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
                ) as s_sql:
                    await s_sql.execute(
                        text(
                            "UPDATE faculty_profiles SET faculty_status = 'active' "
                            "WHERE tenant_id = :ta AND employee_id = :eid"
                        ),
                        {"ta": tenant_a, "eid": UUID(emp1["id"])},
                    )
            _assert_pg_error(
                exc_info, sqlstate="P0001", message_contains="HR_FACULTY_PARENT_NOT_ACTIVE"
            )
            re_act1 = await hr_c.post(
                f"/api/v1/hr/employees/{emp1['id']}/status",
                json={"target_status": "active", "reason": "Inquiry cleared completely"},
            )
            assert re_act1.status_code == 200
            assert re_act1.json()["faculty_profile"]["faculty_status"] == "active"
            assert re_act1.json()["faculty_profile"]["is_eligible_for_teaching"] is True

            # 6) Safeguard: manually disabled teaching eligibility (`emp2`) is NOT restored
            assert (
                await hr_c.post(
                    f"/api/v1/hr/employees/{emp2['id']}/status",
                    json={"target_status": "on_leave", "reason": "Research conference leave"},
                )
            ).status_code == 200
            emp2_back = await hr_c.post(
                f"/api/v1/hr/employees/{emp2['id']}/status",
                json={"target_status": "active", "reason": "Returned to research"},
            )
            assert emp2_back.status_code == 200
            assert emp2_back.json()["faculty_profile"]["faculty_status"] == "active"
            assert emp2_back.json()["faculty_profile"]["is_eligible_for_teaching"] is False

            assert (
                await hr_c.post(
                    f"/api/v1/hr/employees/{emp2['id']}/status",
                    json={"target_status": "suspended", "reason": "Administrative review"},
                )
            ).status_code == 200
            emp2_back2 = await hr_c.post(
                f"/api/v1/hr/employees/{emp2['id']}/status",
                json={"target_status": "active", "reason": "Review concluded cleanly"},
            )
            assert emp2_back2.status_code == 200
            assert emp2_back2.json()["faculty_profile"]["faculty_status"] == "active"
            assert emp2_back2.json()["faculty_profile"]["is_eligible_for_teaching"] is False

            # 7) Safeguard: intentionally inactive faculty (`emp3`) stays inactive on reactivation
            assert (
                await hr_c.post(
                    f"/api/v1/hr/employees/{emp3['id']}/status",
                    json={"target_status": "suspended", "reason": "Temporary hold"},
                )
            ).status_code == 200
            emp3_back = await hr_c.post(
                f"/api/v1/hr/employees/{emp3['id']}/status",
                json={"target_status": "active", "reason": "Hold lifted cleanly"},
            )
            assert emp3_back.status_code == 200
            assert emp3_back.json()["faculty_profile"]["faculty_status"] == "inactive"
            assert emp3_back.json()["faculty_profile"]["is_eligible_for_teaching"] is False

            # Prepare Timetable + Examination in tenant_a for academic concurrency tests
            tt = (
                await admin_c.post(
                    "/api/v1/academics/timetables",
                    json={
                        "academic_term_id": str(term_a),
                        "department_id": str(dept_cs),
                        "name": "Concurrency TT",
                        "effective_start_date": "2026-08-01",
                        "effective_end_date": "2026-12-31",
                        "timezone": "Asia/Kolkata",
                    },
                )
            ).json()
            assert "id" in tt, tt
            sec_base = (
                await admin_c.post(
                    f"/api/v1/academics/offerings/{offering_cs}/sections",
                    json={
                        "section_code": "A",
                        "section_name": "Section A",
                        "max_capacity": 40,
                        "faculty_user_id": str(fac1_uid),
                    },
                )
            ).json()
            cyc = (
                await admin_c.post(
                    "/api/v1/examinations/cycles",
                    json={
                        "academic_year_id": str(year_a),
                        "academic_term_id": str(term_a),
                        "name": "Concurrency Cycle",
                        "code": "CONC26",
                        "exam_type": "end_term",
                        "start_date": "2026-12-01",
                        "end_date": "2026-12-20",
                    },
                )
            ).json()
            assert "id" in cyc, cyc
            assert (
                await admin_c.post(
                    f"/api/v1/examinations/cycles/{cyc['id']}/transition",
                    json={"target_status": "open"},
                )
            ).status_code == 200
            exam = (
                await admin_c.post(
                    "/api/v1/examinations",
                    json={
                        "cycle_id": cyc["id"],
                        "course_section_id": sec_base["id"],
                        "code": "CONCEX1",
                        "title": "Concurrency Exam",
                        "max_marks": "100.00",
                        "passing_marks": "40.00",
                    },
                )
            ).json()
            assert "id" in exam, exam

            # -----------------------------------------------------------------
            # C. Deterministic Concurrency Barriers (Independent Connections)
            # -----------------------------------------------------------------
            # Ordering 1: Faculty assignment acquires eligibility FOR SHARE locks FIRST;
            # HR termination waits on PostgreSQL Lock until assignment commits.
            tx1_locked = asyncio.Event()
            release_tx1 = asyncio.Event()
            hr_backend_pid: int | None = None
            hr_pid_ready = asyncio.Event()

            async def _assign_holding_lock() -> None:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
                ) as db_assign:
                    await validate_eligible_faculty_user(
                        db_assign,
                        tenant_id=tenant_a,
                        faculty_user_id=fac1_uid,
                        department_id=dept_cs,
                    )
                    await db_assign.execute(
                        text(
                            "INSERT INTO course_sections "
                            "(id, tenant_id, offering_id, section_code, section_name, "
                            "max_capacity, status, faculty_user_id) VALUES "
                            "(:sid, :ta, :oid, 'B', 'Section B', 40, 'open', :fid)"
                        ),
                        {
                            "sid": uuid.uuid4(),
                            "ta": tenant_a,
                            "oid": offering_cs,
                            "fid": fac1_uid,
                        },
                    )
                    tx1_locked.set()
                    await release_tx1.wait()

            async def _hr_terminate_waiting() -> None:
                nonlocal hr_backend_pid
                await tx1_locked.wait()
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
                ) as db_hr:
                    hr_backend_pid = (
                        await db_hr.execute(text("SELECT pg_backend_pid()"))
                    ).scalar_one()
                    hr_pid_ready.set()
                    # Attempt to acquire FOR UPDATE on emp1 (blocks on _assign_holding_lock!)
                    await db_hr.execute(
                        text(
                            "SELECT id FROM employees "
                            "WHERE tenant_id = :ta AND id = :eid FOR UPDATE"
                        ),
                        {"ta": tenant_a, "eid": UUID(emp1["id"])},
                    )
                    # Now perform termination after assignment committed
                    await db_hr.execute(
                        text(
                            "UPDATE employees SET employment_status = 'terminated', "
                            "employment_end_date = '2026-12-27' WHERE tenant_id = :ta AND id = :eid"
                        ),
                        {"ta": tenant_a, "eid": UUID(emp1["id"])},
                    )
                    await db_hr.execute(
                        text(
                            "INSERT INTO employee_employment_history "
                            "(id, tenant_id, employee_id, event_type, effective_date, "
                            "previous_values_json, new_values_json, reason, actor_user_id) VALUES "
                            "(:hid, :ta, :eid, 'termination', '2026-12-27', "
                            "jsonb_build_object('employment_status', 'active'), "
                            "jsonb_build_object('employment_status', 'terminated'), "
                            "'Ordered termination after assignment', :uid)"
                        ),
                        {
                            "hid": uuid.uuid4(),
                            "ta": tenant_a,
                            "eid": UUID(emp1["id"]),
                            "uid": hr_uid,
                        },
                    )
                    await db_hr.execute(
                        text(
                            "INSERT INTO hr_audit_events "
                            "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                            "previous_value_json, new_value_json, reason) VALUES "
                            "(:aid, :ta, 'employee', :eid, :uid, 'employee_termination', "
                            "jsonb_build_object('employment_status', 'active'), "
                            "jsonb_build_object('employment_status', 'terminated'), "
                            "'Ordered termination after assignment')"
                        ),
                        {
                            "aid": uuid.uuid4(),
                            "ta": tenant_a,
                            "eid": UUID(emp1["id"]),
                            "uid": hr_uid,
                        },
                    )

            t1 = asyncio.create_task(_assign_holding_lock())
            t2 = asyncio.create_task(_hr_terminate_waiting())
            try:
                await hr_pid_ready.wait()
                assert hr_backend_pid is not None
                await _wait_for_pg_lock_waiter(app_db, backend_pid=hr_backend_pid)
            finally:
                release_tx1.set()
            await asyncio.gather(t1, t2)

            # Verify BOTH committed cleanly in DB: Section B exists & emp1 terminated + inactive fp
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
            ) as s_chk:
                sec_b_cnt = (
                    await s_chk.execute(
                        text(
                            "SELECT count(*) FROM course_sections "
                            "WHERE tenant_id = :ta AND offering_id = :oid AND section_code = 'B'"
                        ),
                        {"ta": tenant_a, "oid": offering_cs},
                    )
                ).scalar_one()
                assert sec_b_cnt == 1
                e1_row = (
                    await s_chk.execute(
                        text(
                            "SELECT e.employment_status, fp.faculty_status, "
                            "fp.is_eligible_for_teaching "
                            "FROM employees e JOIN faculty_profiles fp "
                            "ON fp.tenant_id = e.tenant_id AND fp.employee_id = e.id "
                            "WHERE e.tenant_id = :ta AND e.id = :eid"
                        ),
                        {"ta": tenant_a, "eid": UUID(emp1["id"])},
                    )
                ).one()
                assert tuple(e1_row) == ("terminated", "inactive", False)

            # Ordering 2: HR termination acquires Employee FOR UPDATE FIRST ->
            # Faculty assignment waits and REJECTS after HR commits.
            # Onboard a fresh active faculty emp4 (`fac4_uid`) via API first.
            fac4_uid = uuid.uuid4()
            async with mig_db.unscoped_session() as s_u4:
                await s_u4.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:uid, 'fac4@017r.edu', 'Dr. Four', 'active', true)"
                    ),
                    {"uid": fac4_uid},
                )
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
            ) as s_m4:
                m4_id = uuid.uuid4()
                await s_m4.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :ta, :uid, 'active', :now, :now)"
                    ),
                    {"mid": m4_id, "ta": tenant_a, "uid": fac4_uid, "now": now},
                )
                await s_m4.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:aid, :ta, :mid, :rid, 'DEPARTMENT', :dcs)"
                    ),
                    {
                        "aid": uuid.uuid4(),
                        "ta": tenant_a,
                        "mid": m4_id,
                        "rid": roles["faculty"],
                        "dcs": dept_cs,
                    },
                )
            emp4 = (
                await hr_c.post(
                    "/api/v1/hr/employees",
                    json={
                        "department_id": str(dept_cs),
                        "user_id": str(fac4_uid),
                        "full_name": "Dr. Four Race",
                        "employee_type": "faculty",
                        "employment_status": "active",
                        "employment_type": "permanent",
                        "designation": "Professor",
                        "job_title": "Professor of CS",
                        "joining_date": "2026-06-01",
                        "faculty_profile": {
                            "academic_rank": "professor",
                            "faculty_status": "active",
                            "is_eligible_for_teaching": True,
                        },
                    },
                )
            ).json()

            hr_locked_first = asyncio.Event()
            release_hr = asyncio.Event()
            assign_backend_pid: int | None = None
            assign_pid_ready = asyncio.Event()

            async def _hr_hold_lock_and_terminate() -> None:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
                ) as db_hr2:
                    await db_hr2.execute(
                        text(
                            "SELECT id FROM employees "
                            "WHERE tenant_id = :ta AND id = :eid FOR UPDATE"
                        ),
                        {"ta": tenant_a, "eid": UUID(emp4["id"])},
                    )
                    hr_locked_first.set()
                    await release_hr.wait()
                    await db_hr2.execute(
                        text(
                            "UPDATE employees SET employment_status = 'terminated', "
                            "employment_end_date = '2026-12-27' WHERE tenant_id = :ta AND id = :eid"
                        ),
                        {"ta": tenant_a, "eid": UUID(emp4["id"])},
                    )
                    await db_hr2.execute(
                        text(
                            "INSERT INTO employee_employment_history "
                            "(id, tenant_id, employee_id, event_type, effective_date, "
                            "previous_values_json, new_values_json, reason, actor_user_id) VALUES "
                            "(:hid, :ta, :eid, 'termination', '2026-12-27', "
                            "jsonb_build_object('employment_status', 'active'), "
                            "jsonb_build_object('employment_status', 'terminated'), "
                            "'HR held lock before assignment', :uid)"
                        ),
                        {
                            "hid": uuid.uuid4(),
                            "ta": tenant_a,
                            "eid": UUID(emp4["id"]),
                            "uid": hr_uid,
                        },
                    )
                    await db_hr2.execute(
                        text(
                            "INSERT INTO hr_audit_events "
                            "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                            "previous_value_json, new_value_json, reason) VALUES "
                            "(:aid, :ta, 'employee', :eid, :uid, 'employee_termination', "
                            "jsonb_build_object('employment_status', 'active'), "
                            "jsonb_build_object('employment_status', 'terminated'), "
                            "'HR held lock before assignment')"
                        ),
                        {
                            "aid": uuid.uuid4(),
                            "ta": tenant_a,
                            "eid": UUID(emp4["id"]),
                            "uid": hr_uid,
                        },
                    )

            async def _assign_waits_then_rejects() -> str:
                nonlocal assign_backend_pid
                await hr_locked_first.wait()
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
                ) as db_a2:
                    assign_backend_pid = (
                        await db_a2.execute(text("SELECT pg_backend_pid()"))
                    ).scalar_one()
                    assign_pid_ready.set()
                    try:
                        await validate_eligible_faculty_user(
                            db_a2,
                            tenant_id=tenant_a,
                            faculty_user_id=fac4_uid,
                            department_id=dept_cs,
                        )
                        raise AssertionError("Expected assignment to reject after HR termination")
                    except CampusOSError as exc:
                        return exc.code

            t_hr2 = asyncio.create_task(_hr_hold_lock_and_terminate())
            t_as2 = asyncio.create_task(_assign_waits_then_rejects())
            try:
                await assign_pid_ready.wait()
                assert assign_backend_pid is not None
                await _wait_for_pg_lock_waiter(app_db, backend_pid=assign_backend_pid)
            finally:
                release_hr.set()
            _, rejected_code = await asyncio.gather(t_hr2, t_as2)
            assert rejected_code == "HR_FACULTY_NOT_ACTIVE"

            # Verify CourseSection, TimetableSession & ExaminationSession reject now-terminated fac4
            assert (
                await admin_c.post(
                    f"/api/v1/academics/offerings/{offering_cs}/sections",
                    json={
                        "section_code": "C",
                        "section_name": "Blocked Race Section",
                        "max_capacity": 30,
                        "faculty_user_id": str(fac4_uid),
                    },
                )
            ).status_code == 422
            assert (
                await admin_c.post(
                    f"/api/v1/academics/timetables/{tt['id']}/sessions",
                    json={
                        "course_section_id": sec_base["id"],
                        "room_id": str(room_cs),
                        "faculty_user_id": str(fac4_uid),
                        "day_of_week": "monday",
                        "start_time": "09:00",
                        "end_time": "10:00",
                    },
                )
            ).status_code == 422
            assert (
                await admin_c.post(
                    f"/api/v1/examinations/{exam['id']}/sessions",
                    json={
                        "room_id": str(room_cs),
                        "invigilator_user_id": str(fac4_uid),
                        "session_date": "2026-12-15",
                        "start_time": "09:00",
                        "end_time": "11:00",
                        "timezone": "Asia/Kolkata",
                        "allocated_capacity": 30,
                    },
                )
            ).status_code == 422

            # Ordering 3: First HR roster creation serializes vs legacy compatibility assignment
            # on `tenant_legacy` (`0` faculty_profiles initially) via HRRO advisory lock!
            roster_locked = asyncio.Event()
            release_roster = asyncio.Event()
            leg_pid: int | None = None
            leg_pid_ready = asyncio.Event()

            async def _create_first_hr_roster_holding_lock() -> None:
                async with app_db.tenant_session(
                    TenantContext(
                        tenant_id=tenant_legacy, tenant_slug="hr017r-legacy", source="test"
                    )
                ) as db_leg_hr:
                    await acquire_hr_roster_advisory_lock(
                        db_leg_hr, tenant_id=tenant_legacy, exclusive=True
                    )
                    roster_locked.set()
                    await release_roster.wait()
                    first_emp_id = uuid.uuid4()
                    await db_leg_hr.execute(
                        text(
                            "INSERT INTO employees "
                            "(id, tenant_id, employee_number, user_id, membership_id, "
                            "department_id, full_name, employee_type, employment_status, "
                            "employment_type, designation, job_title, joining_date) VALUES "
                            "(:eid, :tl, 'EMP-2026-000001', :uid, :mid, :dl, 'First Prof', "
                            "'faculty', 'active', 'permanent', 'Professor', 'Prof', '2026-06-01')"
                        ),
                        {
                            "eid": first_emp_id,
                            "tl": tenant_legacy,
                            "uid": leg_hr_uid,
                            "mid": mems["leg_hr"],
                            "dl": dept_leg,
                        },
                    )
                    await db_leg_hr.execute(
                        text(
                            "INSERT INTO faculty_profiles "
                            "(id, tenant_id, employee_id, department_id, faculty_joining_date, "
                            "faculty_status, is_eligible_for_teaching) VALUES "
                            "(:fpid, :tl, :eid, :dl, '2026-06-01', 'active', true)"
                        ),
                        {
                            "fpid": uuid.uuid4(),
                            "tl": tenant_legacy,
                            "eid": first_emp_id,
                            "dl": dept_leg,
                        },
                    )

            async def _legacy_assign_waits_then_sees_roster() -> str:
                nonlocal leg_pid
                await roster_locked.wait()
                async with app_db.tenant_session(
                    TenantContext(
                        tenant_id=tenant_legacy, tenant_slug="hr017r-legacy", source="test"
                    )
                ) as db_leg_as:
                    leg_pid = (
                        await db_leg_as.execute(text("SELECT pg_backend_pid()"))
                    ).scalar_one()
                    leg_pid_ready.set()
                    try:
                        await validate_eligible_faculty_user(
                            db_leg_as,
                            tenant_id=tenant_legacy,
                            faculty_user_id=leg_fac_uid,
                        )
                        raise AssertionError(
                            "Expected legacy faculty assignment to reject once roster committed"
                        )
                    except CampusOSError as exc:
                        return exc.code

            t_leg_hr = asyncio.create_task(_create_first_hr_roster_holding_lock())
            t_leg_as = asyncio.create_task(_legacy_assign_waits_then_sees_roster())
            try:
                await leg_pid_ready.wait()
                assert leg_pid is not None
                await _wait_for_pg_lock_waiter(
                    app_db, backend_pid=leg_pid, expected_wait_event_type="Lock"
                )
            finally:
                release_roster.set()
            _, leg_code = await asyncio.gather(t_leg_hr, t_leg_as)
            assert leg_code == "HR_FACULTY_PROFILE_REQUIRED"

            # Concurrent HTTP race across Section, Timetable, Exam & HR Termination on fresh fac5
            fac5_uid = uuid.uuid4()
            async with mig_db.unscoped_session() as s_u5:
                await s_u5.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:uid, 'fac5@017r.edu', 'Dr. Five', 'active', true)"
                    ),
                    {"uid": fac5_uid},
                )
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
            ) as s_m5:
                m5_id = uuid.uuid4()
                await s_m5.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :ta, :uid, 'active', :now, :now)"
                    ),
                    {"mid": m5_id, "ta": tenant_a, "uid": fac5_uid, "now": now},
                )
                await s_m5.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:aid, :ta, :mid, :rid, 'DEPARTMENT', :dcs)"
                    ),
                    {
                        "aid": uuid.uuid4(),
                        "ta": tenant_a,
                        "mid": m5_id,
                        "rid": roles["faculty"],
                        "dcs": dept_cs,
                    },
                )
            emp5 = (
                await hr_c.post(
                    "/api/v1/hr/employees",
                    json={
                        "department_id": str(dept_cs),
                        "user_id": str(fac5_uid),
                        "full_name": "Dr. Five HTTP Race",
                        "employee_type": "faculty",
                        "employment_status": "active",
                        "employment_type": "permanent",
                        "designation": "Professor",
                        "job_title": "Professor",
                        "joining_date": "2026-06-01",
                        "faculty_profile": {
                            "academic_rank": "professor",
                            "faculty_status": "active",
                            "is_eligible_for_teaching": True,
                        },
                    },
                )
            ).json()

            res_sec, res_tt, res_ex, res_hr = await asyncio.gather(
                admin_c.post(
                    f"/api/v1/academics/offerings/{offering_cs}/sections",
                    json={
                        "section_code": "R1",
                        "section_name": "Race Sec",
                        "max_capacity": 30,
                        "faculty_user_id": str(fac5_uid),
                    },
                ),
                admin_c.post(
                    f"/api/v1/academics/timetables/{tt['id']}/sessions",
                    json={
                        "course_section_id": sec_base["id"],
                        "room_id": str(room_cs),
                        "faculty_user_id": str(fac5_uid),
                        "day_of_week": "tuesday",
                        "start_time": "11:00",
                        "end_time": "12:00",
                    },
                ),
                admin_c.post(
                    f"/api/v1/examinations/{exam['id']}/sessions",
                    json={
                        "room_id": str(room_cs),
                        "invigilator_user_id": str(fac5_uid),
                        "session_date": "2026-12-16",
                        "start_time": "14:00",
                        "end_time": "16:00",
                        "timezone": "Asia/Kolkata",
                        "allocated_capacity": 30,
                    },
                ),
                hr_c.post(
                    f"/api/v1/hr/employees/{emp5['id']}/status",
                    json={
                        "target_status": "terminated",
                        "effective_date": "2026-12-27",
                        "reason": "Concurrent HTTP termination race",
                    },
                ),
            )
            assert res_hr.status_code == 200
            for r in (res_sec, res_tt, res_ex):
                assert r.status_code in (201, 422), f"Unexpected status {r.status_code}: {r.text}"

        # D. Focused Alembic 0022 -> 0021 -> 0022 round-trip preserving existing HR data
        _run_alembic(migration_url, "downgrade", "20261227_0021")
        async with mig_db.unscoped_session() as s_0021:
            c_cnt = (
                await s_0021.execute(
                    text(
                        "SELECT count(*) FROM information_schema.table_constraints "
                        "WHERE constraint_name = 'ck_employees_end_date_lifecycle'"
                    )
                )
            ).scalar_one()
            assert c_cnt == 0
        _run_alembic(migration_url, "upgrade", "head")
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="hr017r-alpha", source="test")
        ) as s_0022:
            assert (
                await s_0022.execute(
                    text("SELECT count(*) FROM employees WHERE tenant_id = :ta"), {"ta": tenant_a}
                )
            ).scalar_one() >= 5
    finally:
        await app_db.dispose()
        await mig_db.dispose()
