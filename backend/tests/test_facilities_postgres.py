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
from app.modules.facilities.availability import validate_academic_room_operational_and_lock

BACKEND_ROOT = Path(__file__).resolve().parents[1]
TEST_SECRET = "test-facilities-secret-key-0123456789-campusos"

pytestmark = pytest.mark.postgres

FACILITY_TABLES: tuple[str, ...] = (
    "facility_counters",
    "facility_campuses",
    "facility_buildings",
    "facility_floors",
    "facility_rooms",
    "facility_assets",
    "facility_maintenance_requests",
    "facility_maintenance_history",
    "facility_audit_events",
)


def _require_live_postgres_settings() -> tuple[str, str]:
    runtime_url = os.environ.get("TEST_DATABASE_URL")
    migration_url = os.environ.get("TEST_MIGRATION_DATABASE_URL")
    if not runtime_url or not migration_url:
        pytest.fail(
            "Live PostgreSQL Facilities tests require "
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
    return (
        str(sqlstate or ""),
        str(constraint or ""),
        str(orig),
    )


async def _wait_for_blocked_backend(
    app_db: DatabaseManager,
    *,
    backend_pid: int,
    expected_wait_event_type: str = "Lock",
    timeout_s: float = 5.0,
) -> None:
    deadline = asyncio.get_running_loop().time() + timeout_s
    while asyncio.get_running_loop().time() < deadline:
        async with app_db.unscoped_session() as s:
            row = (
                await s.execute(
                    text("SELECT state, wait_event_type FROM pg_stat_activity WHERE pid = :pid"),
                    {"pid": backend_pid},
                )
            ).one_or_none()
            if row is not None and row[0] == "active" and row[1] == expected_wait_event_type:
                return
        await asyncio.sleep(0.05)
    raise AssertionError(
        f"Timed out waiting for PostgreSQL backend pid={backend_pid} to enter "
        f"wait_event_type={expected_wait_event_type}"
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


def _auth_client(app: object, *, session_token: str, csrf_token: str) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app),  # type: ignore[arg-type]
        base_url="http://testserver",
        cookies={"campusos_session": session_token, "campusos_csrf": csrf_token},
        headers={"X-CSRF-Token": csrf_token},
    )


async def _truncate_all(mig_db: DatabaseManager) -> None:
    async with mig_db.unscoped_session() as s:
        await s.execute(
            text(
                "TRUNCATE TABLE facility_audit_events, facility_maintenance_history, "
                "facility_maintenance_requests, facility_assets, facility_rooms, "
                "facility_floors, facility_buildings, facility_campuses, facility_counters, "
                "hr_audit_events, employee_employment_history, faculty_profiles, employees, "
                "hr_employee_number_counters, finance_audit_events, fee_receipts, "
                "fee_payment_allocations, fee_payments, fee_invoice_adjustments, "
                "fee_invoice_items, fee_invoices, student_fee_assignments, fee_structures, "
                "fee_categories, finance_counters, finance_policies, examination_audit_events, "
                "examination_results, examination_marks, examination_seating, "
                "examination_candidates, examination_sessions, "
                "examination_assessment_components, examinations, examination_cycles, "
                "attendance_audit_events, attendance_records, attendance_sessions, "
                "timetable_sessions, timetables, academic_rooms, course_registrations, "
                "course_sections, course_offerings, student_academic_associations, students, "
                "student_number_counters, application_status_history, applications, applicants, "
                "admission_cycle_programs, admission_cycles, program_curricula, courses, "
                "programs, academic_terms, academic_years, authz_audit_events, "
                "membership_role_assignments, membership_invitations, institutional_memberships, "
                "departments, platform_role_assignments, auth_audit_events, user_sessions, "
                "user_credentials, users, tenant_settings, tenant_profiles, tenants CASCADE;"
            )
        )


@pytest.mark.asyncio
async def test_facilities_rls_constraints_scheduling_concurrency_and_migrations() -> None:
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

        # ------------------------------------------------------------------
        # 1. Verify RLS ENABLE+FORCE, NOBYPASSRLS, Ownership & Least Privilege
        # ------------------------------------------------------------------
        async with mig_db.unscoped_session() as s:
            rls_rows = (
                await s.execute(
                    text(
                        "SELECT relname, relrowsecurity, relforcerowsecurity "
                        "FROM pg_class WHERE relname = ANY(:tbls)"
                    ),
                    {"tbls": list(FACILITY_TABLES)},
                )
            ).all()
            assert {r[0] for r in rls_rows} == set(FACILITY_TABLES)
            for name, rls_on, rls_forced in rls_rows:
                assert rls_on is True and rls_forced is True, f"RLS misconfigured on {name}"

            role_info = (
                await s.execute(
                    text("SELECT rolbypassrls FROM pg_roles WHERE rolname = 'campusos_app'")
                )
            ).scalar_one()
            assert role_info is False

            priv_rows = (
                await s.execute(
                    text(
                        "SELECT table_name, privilege_type "
                        "FROM information_schema.role_table_grants "
                        "WHERE grantee = 'campusos_app' AND table_name = ANY(:tbls)"
                    ),
                    {"tbls": list(FACILITY_TABLES)},
                )
            ).all()
            by_tbl: dict[str, set[str]] = {}
            for tbl, ptype in priv_rows:
                by_tbl.setdefault(tbl, set()).add(ptype)
            for tbl in FACILITY_TABLES:
                assert "DELETE" not in by_tbl.get(tbl, set()), f"DELETE granted on {tbl}"
            assert by_tbl["facility_maintenance_history"] == {"SELECT", "INSERT"}
            assert by_tbl["facility_audit_events"] == {"SELECT", "INSERT"}

        # Missing tenant setting fails closed under campusos_app
        async with app_db.unscoped_session() as s_unscoped:
            cnt = (
                await s_unscoped.execute(text("SELECT count(*) FROM facility_campuses"))
            ).scalar_one()
            assert cnt == 0
            with pytest.raises(DBAPIError) as exc_rls:
                await s_unscoped.execute(
                    text(
                        "INSERT INTO facility_campuses (id, tenant_id, code, name) "
                        "VALUES (:id, :tid, 'FAIL', 'Fail Closed')"
                    ),
                    {"id": uuid.uuid4(), "tid": uuid.uuid4()},
                )
            sqlstate, _, _ = _extract_pg_err(exc_rls.value)
            assert sqlstate == "42501"

        # ------------------------------------------------------------------
        # 2. Seed Tenant Alpha & Tenant Beta Identities and Academic Baseline
        # ------------------------------------------------------------------
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        dept_cs = uuid.uuid4()
        dept_me = uuid.uuid4()
        dept_b = uuid.uuid4()
        year_a = uuid.uuid4()
        term_a = uuid.uuid4()
        prog_cs = uuid.uuid4()
        course_cs = uuid.uuid4()
        offering_cs = uuid.uuid4()

        admin_a_uid = uuid.uuid4()
        maint_a_uid = uuid.uuid4()
        hod_cs_uid = uuid.uuid4()
        hr_a_uid = uuid.uuid4()
        fac_a_uid = uuid.uuid4()
        student_a_uid = uuid.uuid4()
        admin_b_uid = uuid.uuid4()
        now = datetime.now(UTC)

        async with mig_db.unscoped_session() as s:
            await s.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'Alpha Fac Univ', 'alpha-fac', 'IN', 'active'), "
                    "(:tb, 'Beta Fac Univ', 'beta-fac', 'IN', 'active')"
                ),
                {"ta": tenant_a, "tb": tenant_b},
            )
            for uid, email, fname in (
                (admin_a_uid, "admin@fac-alpha.edu", "Alpha Admin"),
                (maint_a_uid, "maint@fac-alpha.edu", "Alpha Maint Tech"),
                (hod_cs_uid, "hod.cs@fac-alpha.edu", "CS HOD"),
                (hr_a_uid, "hr@fac-alpha.edu", "HR Officer"),
                (fac_a_uid, "fac@fac-alpha.edu", "Dr. Priya CS"),
                (student_a_uid, "student@fac-alpha.edu", "Student One"),
                (admin_b_uid, "admin@fac-beta.edu", "Beta Admin"),
            ):
                await s.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:uid, :em, :fn, 'active', true)"
                    ),
                    {"uid": uid, "em": email, "fn": fname},
                )
            role_rows = (await s.execute(text("SELECT key, id FROM roles"))).all()
            roles = {str(k): v for k, v in role_rows}
            assert len(roles) == len(ROLE_CATALOG)

        mem_ids: dict[UUID, UUID] = {}
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="alpha-fac", source="test")
        ) as sa:
            await sa.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:dcs, :ta, 'CS', 'Computer Science', 'active'), "
                    "(:dme, :ta, 'ME', 'Mechanical', 'active')"
                ),
                {"dcs": dept_cs, "dme": dept_me, "ta": tenant_a},
            )
            for uid, rk, stype, scid in (
                (admin_a_uid, "university_admin", "INSTITUTION", None),
                (maint_a_uid, "maintenance_staff", "INSTITUTION", None),
                (hod_cs_uid, "department_head", "DEPARTMENT", dept_cs),
                (hr_a_uid, "hr_staff", "INSTITUTION", None),
                (fac_a_uid, "faculty", "DEPARTMENT", dept_cs),
                (student_a_uid, "student", "SELF", student_a_uid),
            ):
                mid = uuid.uuid4()
                mem_ids[uid] = mid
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
            # Active HR employee + faculty profile for Dr. Priya
            emp_id = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO hr_employee_number_counters "
                    "(id, tenant_id, period_key, last_seq) VALUES (:id, :ta, '2026', 1)"
                ),
                {"id": uuid.uuid4(), "ta": tenant_a},
            )
            await sa.execute(
                text(
                    "INSERT INTO employees "
                    "(id, tenant_id, employee_number, user_id, membership_id, department_id, "
                    "full_name, employee_type, employment_status, employment_type, designation, "
                    "job_title, joining_date, created_by_user_id, updated_by_user_id) "
                    "VALUES (:eid, :ta, 'EMP-2026-000001', :uid, :mid, :dcs, 'Dr. Priya CS', "
                    "'faculty', 'active', 'permanent', 'Professor', 'Professor', '2026-01-10', "
                    ":uid, :uid)"
                ),
                {
                    "eid": emp_id,
                    "ta": tenant_a,
                    "uid": fac_a_uid,
                    "mid": mem_ids[fac_a_uid],
                    "dcs": dept_cs,
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO faculty_profiles "
                    "(id, tenant_id, employee_id, department_id, academic_rank, "
                    "faculty_joining_date, faculty_status, is_eligible_for_teaching, "
                    "created_by_user_id, updated_by_user_id) "
                    "VALUES (:fpid, :ta, :eid, :dcs, 'professor', '2026-01-10', 'active', "
                    "true, :uid, :uid)"
                ),
                {
                    "fpid": uuid.uuid4(),
                    "ta": tenant_a,
                    "eid": emp_id,
                    "dcs": dept_cs,
                    "uid": fac_a_uid,
                },
            )
            # Academic setup + legacy unlinked academic room LEG-101
            await sa.execute(
                text(
                    "INSERT INTO academic_years "
                    "(id, tenant_id, name, code, start_date, end_date, status) "
                    "VALUES (:y, :ta, 'AY 2026-27', 'AY26', '2026-07-01', '2027-06-30', 'active')"
                ),
                {"y": year_a, "ta": tenant_a},
            )
            await sa.execute(
                text(
                    "INSERT INTO academic_terms "
                    "(id, tenant_id, academic_year_id, name, code, "
                    "start_date, end_date, status) "
                    "VALUES (:t, :ta, :y, 'Fall 2026', 'F26', '2026-08-01', '2026-12-31', 'active')"
                ),
                {"t": term_a, "ta": tenant_a, "y": year_a},
            )
            await sa.execute(
                text(
                    "INSERT INTO programs "
                    "(id, tenant_id, department_id, name, code, degree_type, "
                    "duration_semesters, status) "
                    "VALUES (:p, :ta, :dcs, 'BTech CS', 'BTCS', 'undergraduate', 8, 'active')"
                ),
                {"p": prog_cs, "ta": tenant_a, "dcs": dept_cs},
            )
            await sa.execute(
                text(
                    "INSERT INTO courses "
                    "(id, tenant_id, department_id, code, title, credits, course_type, status) "
                    "VALUES (:c, :ta, :dcs, 'CS101', 'Algorithms', 4, 'core', 'active')"
                ),
                {"c": course_cs, "ta": tenant_a, "dcs": dept_cs},
            )
            await sa.execute(
                text(
                    "INSERT INTO course_offerings "
                    "(id, tenant_id, academic_year_id, academic_term_id, "
                    "department_id, course_id, status) "
                    "VALUES (:o, :ta, :y, :t, :dcs, :c, 'open')"
                ),
                {
                    "o": offering_cs,
                    "ta": tenant_a,
                    "y": year_a,
                    "t": term_a,
                    "dcs": dept_cs,
                    "c": course_cs,
                },
            )
            legacy_acad_room_id = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO academic_rooms "
                    "(id, tenant_id, department_id, room_code, room_name, building, "
                    "capacity, room_type, status) "
                    "VALUES (:id, :ta, :dcs, 'LEG-101', 'Legacy Hall', 'Old Wing', "
                    "45, 'classroom', 'active')"
                ),
                {"id": legacy_acad_room_id, "ta": tenant_a, "dcs": dept_cs},
            )

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_b, tenant_slug="beta-fac", source="test")
        ) as sb:
            await sb.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) "
                    "VALUES (:db, :tb, 'GEN', 'General', 'active')"
                ),
                {"db": dept_b, "tb": tenant_b},
            )
            mid_b = uuid.uuid4()
            mem_ids[admin_b_uid] = mid_b
            await sb.execute(
                text(
                    "INSERT INTO institutional_memberships "
                    "(id, tenant_id, user_id, status, starts_at, approved_at) "
                    "VALUES (:mid, :tb, :uid, 'active', :now, :now)"
                ),
                {"mid": mid_b, "tb": tenant_b, "uid": admin_b_uid, "now": now},
            )
            await sb.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type) "
                    "VALUES (:aid, :tb, :mid, :rid, 'INSTITUTION')"
                ),
                {
                    "aid": uuid.uuid4(),
                    "tb": tenant_b,
                    "mid": mid_b,
                    "rid": roles["university_admin"],
                },
            )

        sessions = {
            admin_a_uid: ("s-adm-a", "c-adm-a", tenant_a),
            maint_a_uid: ("s-mnt-a", "c-mnt-a", tenant_a),
            hod_cs_uid: ("s-hod-a", "c-hod-a", tenant_a),
            hr_a_uid: ("s-hr-a", "c-hr-a", tenant_a),
            student_a_uid: ("s-stu-a", "c-stu-a", tenant_a),
            admin_b_uid: ("s-adm-b", "c-adm-b", tenant_b),
        }
        for uid, (stok, ctok, tid) in sessions.items():
            await _bootstrap_session(
                mig_db,
                user_id=uid,
                tenant_id=tid,
                membership_id=mem_ids[uid],
                session_token=stok,
                csrf_token=ctok,
            )

        app = create_app(app_settings)

        async with (
            app.router.lifespan_context(app),
            _auth_client(app, session_token="s-adm-a", csrf_token="c-adm-a") as admin_c,
            _auth_client(app, session_token="s-mnt-a", csrf_token="c-mnt-a") as maint_c,
            _auth_client(app, session_token="s-hod-a", csrf_token="c-hod-a") as hod_c,
            _auth_client(app, session_token="s-hr-a", csrf_token="c-hr-a") as hr_c,
            _auth_client(app, session_token="s-stu-a", csrf_token="c-stu-a") as student_c,
            _auth_client(app, session_token="s-adm-b", csrf_token="c-adm-b") as beta_c,
        ):
            # --------------------------------------------------------------
            # 3. Campus, Building, Floors, Canonical Rooms & Academic Sync
            # --------------------------------------------------------------
            campus_r = await admin_c.post(
                "/api/v1/facilities/campuses",
                json={"code": "MAIN", "name": "Main Urban Campus", "city": "Bengaluru"},
            )
            assert campus_r.status_code == 201, campus_r.text
            campus = campus_r.json()

            bldg_r = await admin_c.post(
                "/api/v1/facilities/buildings",
                json={
                    "campus_id": campus["id"],
                    "code": "CSB",
                    "name": "Computer Science Block",
                    "total_floors": 4,
                    "building_type": "academic",
                },
            )
            assert bldg_r.status_code == 201, bldg_r.text
            bldg = bldg_r.json()

            floor_b1 = (
                await admin_c.post(
                    f"/api/v1/facilities/buildings/{bldg['id']}/floors",
                    json={"floor_code": "B1", "display_name": "Basement 1", "sort_order": -1},
                )
            ).json()
            assert floor_b1["sort_order"] == -1
            floor_g = (
                await admin_c.post(
                    f"/api/v1/facilities/buildings/{bldg['id']}/floors",
                    json={"floor_code": "G", "display_name": "Ground Floor", "sort_order": 0},
                )
            ).json()

            # Create canonical CS-101 + auto-register in Academic Rooms
            room_cs_r = await admin_c.post(
                "/api/v1/facilities/rooms",
                json={
                    "floor_id": floor_g["id"],
                    "department_id": str(dept_cs),
                    "room_code": "CS-101",
                    "room_name": "Algorithms Lecture Hall",
                    "room_type": "lecture_hall",
                    "capacity": 80,
                    "register_for_academics": True,
                },
            )
            assert room_cs_r.status_code == 201, room_cs_r.text
            room_cs = room_cs_r.json()
            acad_cs_id = room_cs["linked_academic_room_id"]
            assert acad_cs_id is not None

            # Create ME-101 (unlinked to CS HOD scope check) & Legacy link
            room_me_r = await admin_c.post(
                "/api/v1/facilities/rooms",
                json={
                    "floor_id": floor_b1["id"],
                    "department_id": str(dept_me),
                    "room_code": "ME-LAB1",
                    "room_name": "Robotics Workshop",
                    "room_type": "laboratory",
                    "capacity": 40,
                },
            )
            assert room_me_r.status_code == 201
            room_me = room_me_r.json()

            # Legacy academic room LEG-101 appears in /academic-rooms/unlinked & links cleanly
            unlinked = (await admin_c.get("/api/v1/facilities/academic-rooms/unlinked")).json()
            assert any(r["id"] == str(legacy_acad_room_id) for r in unlinked["items"])

            room_leg_r = await admin_c.post(
                "/api/v1/facilities/rooms",
                json={
                    "floor_id": floor_g["id"],
                    "department_id": str(dept_cs),
                    "room_code": "LEG-101",
                    "room_name": "Legacy Hall Renovated",
                    "room_type": "classroom",
                    "capacity": 50,
                    "link_academic_room_id": str(legacy_acad_room_id),
                },
            )
            assert room_leg_r.status_code == 201, room_leg_r.text
            assert room_leg_r.json()["linked_academic_room_id"] == str(legacy_acad_room_id)

            # Direct Academic API mutation of linked room must reject cleanly
            acad_mut = await admin_c.patch(
                f"/api/v1/academics/rooms/{acad_cs_id}",
                json={"room_name": "Hijacked Name"},
            )
            assert acad_mut.status_code == 409
            assert acad_mut.json()["code"] == "ACADEMIC_ROOM_MANAGED_BY_FACILITIES"

            acad_status_mut = await admin_c.post(
                f"/api/v1/academics/rooms/{acad_cs_id}/status",
                json={"status": "maintenance"},
            )
            assert acad_status_mut.status_code == 409
            assert acad_status_mut.json()["code"] == "ACADEMIC_ROOM_MANAGED_BY_FACILITIES"

            # Canonical room update propagates to academic_rooms
            upd_cs = await admin_c.patch(
                f"/api/v1/facilities/rooms/{room_cs['id']}",
                json={"room_name": "Algorithms Hall Prime", "capacity": 90},
            )
            assert upd_cs.status_code == 200
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="alpha-fac", source="test")
            ) as s_chk:
                arow = (
                    await s_chk.execute(
                        text(
                            "SELECT room_name, capacity, status FROM academic_rooms "
                            "WHERE tenant_id = :ta AND id = :aid"
                        ),
                        {"ta": tenant_a, "aid": UUID(acad_cs_id)},
                    )
                ).one()
                assert tuple(arow) == ("Algorithms Hall Prime", 90, "active")

            # Asset creation with auto code AST-2026-000001
            asset_r = await admin_c.post(
                "/api/v1/facilities/assets",
                json={
                    "campus_id": campus["id"],
                    "building_id": bldg["id"],
                    "room_id": room_cs["id"],
                    "name": "Overhead 4K Laser Projector",
                    "category": "av_equipment",
                    "manufacturer": "Epson",
                    "serial_number": "EPS-4K-001",
                },
            )
            assert asset_r.status_code == 201, asset_r.text
            asset = asset_r.json()
            assert asset["asset_code"] == f"AST-{datetime.now(UTC).year}-000001"

            # --------------------------------------------------------------
            # 4. RBAC + Scope + Tenant Isolation
            # --------------------------------------------------------------
            assert (await hr_c.get("/api/v1/facilities/campuses")).status_code == 403
            assert (await hr_c.get("/api/v1/facilities/reports/summary")).status_code == 403
            assert (await beta_c.get("/api/v1/facilities/campuses")).json()["total"] == 0
            assert (
                await beta_c.get(f"/api/v1/facilities/rooms/{room_cs['id']}")
            ).status_code == 404

            # HOD scoped to CS sees CS room, denied on ME room
            hod_rooms = (await hod_c.get("/api/v1/facilities/rooms")).json()["items"]
            hod_codes = {r["room_code"] for r in hod_rooms}
            assert "CS-101" in hod_codes and "ME-LAB1" not in hod_codes
            assert (await hod_c.get(f"/api/v1/facilities/rooms/{room_me['id']}")).status_code == 403

            # Student cannot submit blocking request or list all others' requests
            stu_blk = await student_c.post(
                "/api/v1/facilities/maintenance/requests",
                json={
                    "campus_id": campus["id"],
                    "building_id": bldg["id"],
                    "room_id": room_cs["id"],
                    "title": "Blocked attempt",
                    "description": "Trying to block room without manager permission",
                    "category": "it_av",
                    "blocks_scheduling": True,
                },
            )
            assert stu_blk.status_code == 403
            assert stu_blk.json()["code"] == "FORBIDDEN"

            stu_req_r = await student_c.post(
                "/api/v1/facilities/maintenance/requests",
                json={
                    "campus_id": campus["id"],
                    "building_id": bldg["id"],
                    "room_id": room_cs["id"],
                    "asset_id": asset["id"],
                    "title": "Projector flicker during lecture",
                    "description": "HDMI signal flickers after 15 minutes",
                    "category": "it_av",
                    "priority": "high",
                },
            )
            assert stu_req_r.status_code == 201, stu_req_r.text
            stu_req = stu_req_r.json()
            assert stu_req["status"] == "submitted"
            assert stu_req["request_number"].startswith("MNT-")
            assert (
                await student_c.post(
                    f"/api/v1/facilities/maintenance/requests/{stu_req['id']}/transition",
                    json={"target_status": "resolved", "reason": "Unauthorized"},
                )
            ).status_code == 403

            # Admin assigns -> Maint starts -> resolves -> reopens -> resolves -> closes
            assert (
                await admin_c.post(
                    f"/api/v1/facilities/maintenance/requests/{stu_req['id']}/transition",
                    json={
                        "target_status": "assigned",
                        "assigned_to_user_id": str(maint_a_uid),
                        "reason": "Dispatch AV technician",
                    },
                )
            ).status_code == 200
            for step, extra in (
                ("in_progress", {"reason": "Inspecting cable harness"}),
                (
                    "resolved",
                    {
                        "reason": "Completed initial splitter repair",
                        "resolution_notes": "Replaced faulty HDMI splitter",
                    },
                ),
                ("in_progress", {"reason": "Reopened: flicker reported again"}),
                (
                    "resolved",
                    {
                        "reason": "Completed optical transceiver repair",
                        "resolution_notes": "Replaced optical transceiver",
                    },
                ),
                ("closed", {"reason": "Verified stable for 24h"}),
            ):
                tr_res = await maint_c.post(
                    f"/api/v1/facilities/maintenance/requests/{stu_req['id']}/transition",
                    json={"target_status": step, **extra},
                )
                assert tr_res.status_code == 200, tr_res.text

            hist_items = (
                await maint_c.get(
                    f"/api/v1/facilities/maintenance/requests/{stu_req['id']}/history"
                )
            ).json()
            assert [h["event_type"] for h in hist_items] == [
                "closed",
                "resolved",
                "reopened",
                "resolved",
                "started",
                "assigned",
                "created",
            ]

            # --------------------------------------------------------------
            # 5. Direct-SQL PostgreSQL Constraints & Append-Only Triggers
            # --------------------------------------------------------------
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="alpha-fac", source="test")
            ) as s_sql:
                # 5a. Hierarchy mismatch (room pointing to floor_b1 under different campus)
                with pytest.raises(DBAPIError) as exc_h:
                    async with s_sql.begin_nested():
                        await s_sql.execute(
                            text(
                                "INSERT INTO facility_rooms "
                                "(id, tenant_id, campus_id, building_id, floor_id, "
                                "room_code, room_name, room_type, capacity) "
                                "VALUES (:id, :ta, :cid, :bid, :fid, "
                                "'BAD-1', 'Bad', 'classroom', 20)"
                            ),
                            {
                                "id": uuid.uuid4(),
                                "ta": tenant_a,
                                "cid": uuid.uuid4(),
                                "bid": bldg["id"],
                                "fid": floor_g["id"],
                            },
                        )
                sqlstate, _, msg = _extract_pg_err(exc_h.value)
                assert sqlstate == "23503" or "FACILITIES_HIERARCHY_MISMATCH" in msg

                # 5b. Linked room capacity > 5000 blocked by DB trigger
                with pytest.raises(DBAPIError) as exc_cap:
                    async with s_sql.begin_nested():
                        await s_sql.execute(
                            text(
                                "UPDATE facility_rooms SET capacity = 6000 "
                                "WHERE tenant_id = :ta AND id = :rid"
                            ),
                            {"ta": tenant_a, "rid": UUID(room_cs["id"])},
                        )
                _, _, msg = _extract_pg_err(exc_cap.value)
                assert "FACILITIES_ACADEMIC_CAPACITY_EXCEEDED" in msg

                # 5c. Invalid maintenance transition closed -> in_progress rejected by trigger
                with pytest.raises(DBAPIError) as exc_tr:
                    async with s_sql.begin_nested():
                        await s_sql.execute(
                            text(
                                "UPDATE facility_maintenance_requests SET status = 'in_progress' "
                                "WHERE tenant_id = :ta AND id = :mid"
                            ),
                            {"ta": tenant_a, "mid": UUID(stu_req["id"])},
                        )
                _, _, msg = _extract_pg_err(exc_tr.value)
                assert "FACILITIES_INVALID_MAINTENANCE_TRANSITION" in msg

                # 5d. Append-only UPDATE/DELETE rejected on history & audit
                with pytest.raises(DBAPIError) as exc_hist:
                    async with s_sql.begin_nested():
                        await s_sql.execute(
                            text(
                                "UPDATE facility_maintenance_history SET reason = 'tampered' "
                                "WHERE tenant_id = :ta"
                            ),
                            {"ta": tenant_a},
                        )
                sqlstate, _, _ = _extract_pg_err(exc_hist.value)
                assert sqlstate == "42501"

                with pytest.raises(DBAPIError) as exc_hist_del:
                    async with s_sql.begin_nested():
                        await s_sql.execute(
                            text("DELETE FROM facility_maintenance_history WHERE tenant_id = :ta"),
                            {"ta": tenant_a},
                        )
                sqlstate_del, _, _ = _extract_pg_err(exc_hist_del.value)
                assert sqlstate_del == "42501"

                with pytest.raises(DBAPIError) as exc_aud_upd:
                    async with s_sql.begin_nested():
                        await s_sql.execute(
                            text(
                                "UPDATE facility_audit_events SET action = 'tampered' "
                                "WHERE tenant_id = :ta"
                            ),
                            {"ta": tenant_a},
                        )
                sqlstate, _, _ = _extract_pg_err(exc_aud_upd.value)
                assert sqlstate == "42501"

            # 5e. Deferred transition-without-history check fails ON COMMIT!
            bad_req = (
                await admin_c.post(
                    "/api/v1/facilities/maintenance/requests",
                    json={
                        "campus_id": campus["id"],
                        "building_id": bldg["id"],
                        "room_id": room_cs["id"],
                        "title": "Loose door hinge",
                        "description": "Front door hinge screw loose",
                        "category": "civil_structural",
                    },
                )
            ).json()
            with pytest.raises(DBAPIError) as exc_deferred:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="alpha-fac", source="test")
                ) as s_bad:
                    await s_bad.execute(
                        text(
                            "UPDATE facility_maintenance_requests SET status = 'acknowledged' "
                            "WHERE tenant_id = :ta AND id = :mid"
                        ),
                        {"ta": tenant_a, "mid": UUID(bad_req["id"])},
                    )
            _, _, msg_def = _extract_pg_err(exc_deferred.value)
            assert "FACILITIES_HISTORY_REQUIRED" in msg_def

            # --------------------------------------------------------------
            # 6. Timetable & Examination Scheduling Impact + Published Safety
            # --------------------------------------------------------------
            sec_r = await admin_c.post(
                f"/api/v1/academics/offerings/{offering_cs}/sections",
                json={
                    "section_code": "A",
                    "section_name": "CS Section A",
                    "max_capacity": 60,
                    "faculty_user_id": str(fac_a_uid),
                },
            )
            assert sec_r.status_code == 201, sec_r.text
            sec_cs = sec_r.json()

            tt_r = await admin_c.post(
                "/api/v1/academics/timetables",
                json={
                    "academic_term_id": str(term_a),
                    "department_id": str(dept_cs),
                    "name": "CS Fall Timetable",
                    "effective_start_date": "2026-08-01",
                    "effective_end_date": "2026-12-31",
                    "timezone": "Asia/Kolkata",
                },
            )
            assert tt_r.status_code == 201, tt_r.text
            tt_id = tt_r.json()["id"]

            tt_sess_r = await admin_c.post(
                f"/api/v1/academics/timetables/{tt_id}/sessions",
                json={
                    "course_section_id": sec_cs["id"],
                    "room_id": acad_cs_id,
                    "faculty_user_id": str(fac_a_uid),
                    "day_of_week": "monday",
                    "start_time": "09:00",
                    "end_time": "10:00",
                },
            )
            assert tt_sess_r.status_code == 201, tt_sess_r.text

            # Bounded blocking maintenance request on 2026-12-10 10:00..12:00 IST (04:30..06:30 UTC)
            blk_r = await maint_c.post(
                "/api/v1/facilities/maintenance/requests",
                json={
                    "campus_id": campus["id"],
                    "building_id": bldg["id"],
                    "room_id": room_cs["id"],
                    "title": "AC duct replacement",
                    "description": "Ceiling duct maintenance window",
                    "category": "hvac",
                    "priority": "high",
                    "blocks_scheduling": True,
                    "maintenance_start_at": "2026-12-10T04:30:00Z",
                    "maintenance_end_at": "2026-12-10T06:30:00Z",
                },
            )
            assert blk_r.status_code == 201, blk_r.text

            impact_r = await admin_c.get(
                f"/api/v1/facilities/rooms/{room_cs['id']}/maintenance-impact"
            )
            assert impact_r.status_code == 200
            impact = impact_r.json()
            assert impact["scheduling_available"] is False
            assert len(impact["active_blocking_maintenance"]) == 1
            assert len(impact["impacted_timetable_sessions"]) == 1

            # Exam inside maintenance window is BLOCKED; outside succeeds
            cyc_r = await admin_c.post(
                "/api/v1/examinations/cycles",
                json={
                    "academic_year_id": str(year_a),
                    "academic_term_id": str(term_a),
                    "name": "Fall Finals 2026",
                    "code": "FIN26",
                    "exam_type": "end_term",
                    "start_date": "2026-12-01",
                    "end_date": "2026-12-20",
                },
            )
            assert cyc_r.status_code == 201, cyc_r.text
            cyc_id = cyc_r.json()["id"]
            assert (
                await admin_c.post(
                    f"/api/v1/examinations/cycles/{cyc_id}/transition",
                    json={"target_status": "open"},
                )
            ).status_code == 200
            exam_r = await admin_c.post(
                "/api/v1/examinations",
                json={
                    "cycle_id": cyc_id,
                    "course_section_id": sec_cs["id"],
                    "code": "FIN-CS101",
                    "title": "Algorithms Final",
                    "max_marks": "100.00",
                    "passing_marks": "40.00",
                },
            )
            assert exam_r.status_code == 201
            exam_id = exam_r.json()["id"]

            ex_blocked = await admin_c.post(
                f"/api/v1/examinations/{exam_id}/sessions",
                json={
                    "room_id": acad_cs_id,
                    "invigilator_user_id": str(fac_a_uid),
                    "session_date": "2026-12-10",
                    "start_time": "10:30",
                    "end_time": "12:30",
                    "timezone": "Asia/Kolkata",
                    "allocated_capacity": 40,
                },
            )
            assert ex_blocked.status_code == 409
            assert ex_blocked.json()["code"] == "ROOM_MAINTENANCE_BLOCKED"

            # Outside maintenance window succeeds (2026-12-11)
            ex_ok = await admin_c.post(
                f"/api/v1/examinations/{exam_id}/sessions",
                json={
                    "room_id": acad_cs_id,
                    "invigilator_user_id": str(fac_a_uid),
                    "session_date": "2026-12-11",
                    "start_time": "14:00",
                    "end_time": "16:00",
                    "timezone": "Asia/Kolkata",
                    "allocated_capacity": 40,
                },
            )
            assert ex_ok.status_code == 201, ex_ok.text

            # Cancel blocking request and put room into direct operational_status='maintenance'
            assert (
                await maint_c.post(
                    f"/api/v1/facilities/maintenance/requests/{blk_r.json()['id']}/transition",
                    json={"target_status": "cancelled", "reason": "Scheduled emergency closure"},
                )
            ).status_code == 200
            st_maint = await admin_c.post(
                f"/api/v1/facilities/rooms/{room_cs['id']}/status",
                json={"operational_status": "maintenance", "reason": "Floor resurfacing"},
            )
            assert st_maint.status_code == 200

            # Pre-existing scheduled exam remains preserved; new session fails 409
            impact_maint = (
                await admin_c.get(f"/api/v1/facilities/rooms/{room_cs['id']}/maintenance-impact")
            ).json()
            assert impact_maint["scheduling_available"] is False
            assert len(impact_maint["impacted_examination_sessions"]) == 1

            ex_closed = await admin_c.post(
                f"/api/v1/examinations/{exam_id}/sessions",
                json={
                    "room_id": acad_cs_id,
                    "invigilator_user_id": str(fac_a_uid),
                    "session_date": "2026-12-12",
                    "start_time": "10:00",
                    "end_time": "12:00",
                    "timezone": "Asia/Kolkata",
                    "allocated_capacity": 40,
                },
            )
            assert ex_closed.status_code == 409
            assert ex_closed.json()["code"] == "ROOM_NOT_ACTIVE"

            # Restore room to operational -> new scheduling allowed again
            assert (
                await admin_c.post(
                    f"/api/v1/facilities/rooms/{room_cs['id']}/status",
                    json={"operational_status": "operational", "reason": "Resurfacing complete"},
                )
            ).status_code == 200

            # --------------------------------------------------------------
            # 7. Deterministic Concurrency Barriers (Both Lock Orderings)
            # --------------------------------------------------------------
            # Ordering 1: Exam validation locks facility_rooms FOR SHARE first ->
            # Facilities status transition waits on Lock until exam tx commits.
            exam_locked = asyncio.Event()
            release_exam = asyncio.Event()
            fac_pid: int | None = None
            fac_pid_ready = asyncio.Event()

            async def _tx_exam_holds_room() -> None:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="alpha-fac", source="test")
                ) as db_ex:
                    await validate_academic_room_operational_and_lock(
                        db_ex,
                        tenant_id=tenant_a,
                        academic_room_id=UUID(acad_cs_id),
                        lock_academic_exclusive=True,
                    )
                    exam_locked.set()
                    await release_exam.wait()

            async def _tx_fac_waits() -> None:
                nonlocal fac_pid
                await exam_locked.wait()
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="alpha-fac", source="test")
                ) as db_fac:
                    fac_pid = (await db_fac.execute(text("SELECT pg_backend_pid()"))).scalar_one()
                    fac_pid_ready.set()
                    await db_fac.execute(
                        text(
                            "UPDATE facility_rooms SET operational_status = 'maintenance' "
                            "WHERE tenant_id = :ta AND id = :rid"
                        ),
                        {"ta": tenant_a, "rid": UUID(room_cs["id"])},
                    )

            t1 = asyncio.create_task(_tx_exam_holds_room())
            t2 = asyncio.create_task(_tx_fac_waits())
            await fac_pid_ready.wait()
            assert fac_pid is not None
            try:
                await _wait_for_blocked_backend(app_db, backend_pid=fac_pid)
            finally:
                release_exam.set()
            await asyncio.gather(t1, t2)

            # Ordering 2: Facilities holds facility_rooms FOR UPDATE ->
            # Exam validation waits on Lock and REJECTS with ROOM_NOT_ACTIVE after commit!
            assert (
                await admin_c.post(
                    f"/api/v1/facilities/rooms/{room_cs['id']}/status",
                    json={"operational_status": "operational", "reason": "Reset for barrier 2"},
                )
            ).status_code == 200

            fac_locked_first = asyncio.Event()
            release_fac = asyncio.Event()
            ex_pid: int | None = None
            ex_pid_ready = asyncio.Event()

            async def _tx_fac_holds_first() -> None:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="alpha-fac", source="test")
                ) as db_f2:
                    await db_f2.execute(
                        text(
                            "SELECT id FROM facility_rooms WHERE tenant_id = :ta AND id = :rid "
                            "FOR UPDATE"
                        ),
                        {"ta": tenant_a, "rid": UUID(room_cs["id"])},
                    )
                    fac_locked_first.set()
                    await release_fac.wait()
                    await db_f2.execute(
                        text(
                            "UPDATE facility_rooms SET operational_status = 'maintenance' "
                            "WHERE tenant_id = :ta AND id = :rid"
                        ),
                        {"ta": tenant_a, "rid": UUID(room_cs["id"])},
                    )

            async def _tx_exam_waits_and_rejects() -> str:
                nonlocal ex_pid
                await fac_locked_first.wait()
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="alpha-fac", source="test")
                ) as db_e2:
                    ex_pid = (await db_e2.execute(text("SELECT pg_backend_pid()"))).scalar_one()
                    ex_pid_ready.set()
                    try:
                        await validate_academic_room_operational_and_lock(
                            db_e2,
                            tenant_id=tenant_a,
                            academic_room_id=UUID(acad_cs_id),
                            lock_academic_exclusive=True,
                        )
                        return "UNEXPECTED_OK"
                    except CampusOSError as ce:
                        return ce.code

            tb1 = asyncio.create_task(_tx_fac_holds_first())
            tb2 = asyncio.create_task(_tx_exam_waits_and_rejects())
            await ex_pid_ready.wait()
            assert ex_pid is not None
            try:
                await _wait_for_blocked_backend(app_db, backend_pid=ex_pid)
            finally:
                release_fac.set()
            _, ex_err_code = await asyncio.gather(tb1, tb2)
            assert ex_err_code == "ROOM_NOT_ACTIVE"

            # Summary report & audit check
            summary = (await admin_c.get("/api/v1/facilities/reports/summary")).json()
            assert summary["total_campuses"] == 1
            assert summary["total_buildings"] == 1
            assert summary["total_rooms"] == 3
            assert summary["linked_academic_rooms"] == 2
            assert summary["total_assets"] == 1

            audits = (await admin_c.get("/api/v1/facilities/audit-events")).json()
            assert audits["total"] >= 5

        # ------------------------------------------------------------------
        # 8. Focused Alembic 0023 -> 0022 -> head Migration Round-Trip
        # ------------------------------------------------------------------
        _run_alembic(migration_url, "downgrade", "20261227_0022")
        async with mig_db.unscoped_session() as s_down:
            cnt_fac = (
                await s_down.execute(
                    text(
                        "SELECT count(*) FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_name = ANY(:tbls)"
                    ),
                    {"tbls": list(FACILITY_TABLES)},
                )
            ).scalar_one()
            assert cnt_fac == 0
            # Existing non-facility tenants and academic_rooms preserved
            assert (
                await s_down.execute(
                    text("SELECT count(*) FROM tenants WHERE id = :ta"), {"ta": tenant_a}
                )
            ).scalar_one() == 1
        _run_alembic(migration_url, "upgrade", "head")
    finally:
        await app_db.dispose()
        await mig_db.dispose()
