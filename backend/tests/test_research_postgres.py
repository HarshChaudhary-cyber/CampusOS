"""Live PostgreSQL & API security suite for CAMPUSOS-021 (Research & Institutional Development)."""

import asyncio
import os
import subprocess
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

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
TEST_SECRET = "campusos-test-research-secret-key-min-32b"

RESEARCH_TABLES = (
    "research_counters",
    "research_projects",
    "research_team_members",
    "research_proposals",
    "research_proposal_versions",
    "research_proposal_reviews",
    "research_funding_awards",
    "research_funding_allocations",
    "research_milestones",
    "research_publications",
    "research_publication_authors",
    "research_project_status_history",
    "research_audit_events",
)

APPEND_ONLY_TABLES = (
    "research_project_status_history",
    "research_proposal_versions",
    "research_proposal_reviews",
    "research_audit_events",
)


def _require_live_postgres_settings() -> tuple[str, str]:
    runtime_url = os.environ.get("TEST_DATABASE_URL", "").strip()
    migration_url = os.environ.get("TEST_MIGRATION_DATABASE_URL", "").strip()
    if not runtime_url or not migration_url:
        pytest.fail(
            "Live PostgreSQL Research tests require "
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
                "TRUNCATE TABLE research_audit_events, research_project_status_history, "
                "research_publication_authors, research_publications, research_milestones, "
                "research_funding_allocations, research_funding_awards, "
                "research_proposal_reviews, research_proposal_versions, research_proposals, "
                "research_team_members, research_projects, research_counters, "
                "auth_audit_events, user_sessions, user_credentials, "
                "platform_role_assignments, users, tenant_settings, tenant_profiles, "
                "tenants CASCADE;"
            )
        )


@asynccontextmanager
async def _research_env():
    runtime_url, migration_url = _require_live_postgres_settings()
    settings = Settings(
        APP_ENV="test",
        TEST_DATABASE_URL=runtime_url,
        TEST_MIGRATION_DATABASE_URL=migration_url,
        SESSION_SECRET=TEST_SECRET,
        SESSION_COOKIE_SECURE=False,
        DB_POOL_SIZE=8,
        DB_MAX_OVERFLOW=4,
        DB_STATEMENT_CACHE_SIZE=0,
        AUTH_RATE_LIMIT_MAX_ATTEMPTS=1000,
    )
    app_db = DatabaseManager(settings)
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
        _run_alembic(migration_url, "upgrade", "head")
        await _truncate_all(mig_db)
        app = create_app(settings)
        app.state.db_manager = app_db
        yield app, app_db, mig_db, migration_url
    finally:
        await app_db.dispose()
        await mig_db.dispose()


async def _seed_research_world(
    mig_db: DatabaseManager, app_db: DatabaseManager
) -> dict[str, uuid.UUID]:
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    dept_cs = uuid.uuid4()
    dept_me = uuid.uuid4()
    dept_b = uuid.uuid4()

    coord_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    hod_cs_id = uuid.uuid4()
    hod_me_id = uuid.uuid4()
    fac_cs_id = uuid.uuid4()
    fac_peer_id = uuid.uuid4()
    stu_id = uuid.uuid4()
    stu_other_id = uuid.uuid4()
    fin_id = uuid.uuid4()
    reg_id = uuid.uuid4()
    beta_coord_id = uuid.uuid4()

    pw_hash = Argon2PasswordService().hash_password("CampusOSResearch2026!")
    now = datetime.now(UTC)

    async with mig_db.unscoped_session() as s:
        await s.execute(
            text(
                "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                "(:ta, 'Alpha University', 'alpha-res', 'IN', 'active'), "
                "(:tb, 'Beta University', 'beta-res', 'IN', 'active')"
            ),
            {"ta": tenant_a, "tb": tenant_b},
        )
        users_meta = [
            (coord_id, "coord@alpha.edu", "Dr. Kavita Coordinator"),
            (admin_id, "admin@alpha.edu", "Admin Alpha"),
            (hod_cs_id, "hod.cs@alpha.edu", "HOD CS"),
            (hod_me_id, "hod.me@alpha.edu", "HOD ME"),
            (fac_cs_id, "fac.cs@alpha.edu", "Dr. Priya Faculty"),
            (fac_peer_id, "fac.peer@alpha.edu", "Dr. Arjun Peer"),
            (stu_id, "stu.cs@alpha.edu", "Student Researcher"),
            (stu_other_id, "stu.other@alpha.edu", "Student Bystander"),
            (fin_id, "finance@alpha.edu", "Finance Staff"),
            (reg_id, "reg@alpha.edu", "Registrar Alpha"),
            (beta_coord_id, "coord@beta.edu", "Beta Coordinator"),
        ]
        for uid, email, name in users_meta:
            await s.execute(
                text(
                    "INSERT INTO users (id, email, full_name, status, email_verified) "
                    "VALUES (:uid, :em, :fn, 'active', true)"
                ),
                {"uid": uid, "em": email, "fn": name},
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
        roles = {str(k): v for k, v in (await s.execute(text("SELECT key, id FROM roles"))).all()}

    # Tenant Alpha setup via campusos_app
    ctx_a = TenantContext(tenant_id=tenant_a, tenant_slug="alpha-res", source="test")
    async with app_db.tenant_session(ctx_a) as sa:
        await sa.execute(
            text(
                "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                "(:cs, :ta, 'CS', 'Computer Science', 'active'), "
                "(:me, :ta, 'ME', 'Mechanical Engineering', 'active')"
            ),
            {"cs": dept_cs, "me": dept_me, "ta": tenant_a},
        )
        mids: dict[str, uuid.UUID] = {}
        for key, uid, rk, stype, scid in (
            ("coord", coord_id, "research_coordinator", "INSTITUTION", None),
            ("admin", admin_id, "university_admin", "INSTITUTION", None),
            ("hod_cs", hod_cs_id, "department_head", "DEPARTMENT", dept_cs),
            ("hod_me", hod_me_id, "department_head", "DEPARTMENT", dept_me),
            ("fac_cs", fac_cs_id, "faculty", "DEPARTMENT", dept_cs),
            ("fac_peer", fac_peer_id, "faculty", "DEPARTMENT", dept_cs),
            ("stu", stu_id, "student", "SELF", stu_id),
            ("stu_other", stu_other_id, "student", "SELF", stu_other_id),
            ("fin", fin_id, "finance_staff", "INSTITUTION", None),
            ("reg", reg_id, "registrar", "INSTITUTION", None),
        ):
            mid = uuid.uuid4()
            mids[key] = mid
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

        # HR Employee & FacultyProfile for fac_cs
        fac_emp_id = uuid.uuid4()
        fac_fp_id = uuid.uuid4()
        await sa.execute(
            text(
                "INSERT INTO employees "
                "(id, tenant_id, employee_number, user_id, membership_id, department_id, "
                "full_name, employee_type, employment_status, employment_type, designation, "
                "job_title, work_email, joining_date, created_by_user_id, updated_by_user_id) "
                "VALUES (:eid, :ta, 'EMP-2026-900001', :uid, :mid, :cs, "
                "'Dr. Priya Faculty', 'faculty', 'active', 'permanent', "
                "'Associate Professor', 'Associate Professor CS', 'fac.cs@alpha.edu', "
                "'2026-01-01', :uid, :uid)"
            ),
            {
                "eid": fac_emp_id,
                "ta": tenant_a,
                "uid": fac_cs_id,
                "mid": mids["fac_cs"],
                "cs": dept_cs,
            },
        )
        await sa.execute(
            text(
                "INSERT INTO faculty_profiles "
                "(id, tenant_id, employee_id, department_id, academic_rank, "
                "faculty_joining_date, faculty_status, is_eligible_for_teaching, "
                "created_by_user_id, updated_by_user_id) "
                "VALUES (:fpid, :ta, :eid, :cs, 'associate_professor', '2026-01-01', "
                "'active', true, :uid, :uid)"
            ),
            {"fpid": fac_fp_id, "ta": tenant_a, "eid": fac_emp_id, "cs": dept_cs, "uid": fac_cs_id},
        )
        await sa.execute(
            text(
                "INSERT INTO employee_employment_history "
                "(id, tenant_id, employee_id, event_type, effective_date, "
                "new_values_json, reason, actor_user_id) "
                "VALUES (:hid, :ta, :eid, 'initial_appointment', '2026-01-01', "
                "'{\"employment_status\": \"active\"}', 'Seed', :uid)"
            ),
            {"hid": uuid.uuid4(), "ta": tenant_a, "eid": fac_emp_id, "uid": fac_cs_id},
        )

        # SIS Students for stu_id and stu_other_id
        ay_id = uuid.uuid4()
        prog_cs_id = uuid.uuid4()
        cyc_id = uuid.uuid4()
        await sa.execute(
            text(
                "INSERT INTO academic_years "
                "(id, tenant_id, name, code, start_date, end_date, status) "
                "VALUES (:ay, :ta, 'AY 2026-27', 'AY2627', '2026-07-01', '2027-06-30', 'active')"
            ),
            {"ay": ay_id, "ta": tenant_a},
        )
        await sa.execute(
            text(
                "INSERT INTO programs "
                "(id, tenant_id, department_id, name, code, degree_type, "
                "duration_semesters, status) "
                "VALUES (:p, :ta, :cs, 'B.Tech CS', 'BTCSE', 'undergraduate', 8, 'active')"
            ),
            {"p": prog_cs_id, "ta": tenant_a, "cs": dept_cs},
        )
        await sa.execute(
            text(
                "INSERT INTO admission_cycles "
                "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                "application_open_date, application_close_date, status) "
                "VALUES (:c, :ta, :ay, 'Cycle 2026', 'CYC26', '2026-01-01', '2026-12-31', "
                "'2026-01-01', '2026-12-31', 'open')"
            ),
            {"c": cyc_id, "ta": tenant_a, "ay": ay_id},
        )
        await sa.execute(
            text(
                "INSERT INTO admission_cycle_programs "
                "(id, tenant_id, cycle_id, program_id) "
                "VALUES (:id, :ta, :cid, :pid)"
            ),
            {"id": uuid.uuid4(), "ta": tenant_a, "cid": cyc_id, "pid": prog_cs_id},
        )
        stu_rec_ids: dict[str, uuid.UUID] = {}
        for skey, suid, semail, sname, snum in (
            ("stu_rec", stu_id, "stu.cs@alpha.edu", "Student Researcher", "STU-2026-0001"),
            (
                "stu_other_rec",
                stu_other_id,
                "stu.other@alpha.edu",
                "Student Bystander",
                "STU-2026-0002",
            ),
        ):
            app_id = uuid.uuid4()
            appl_id = uuid.uuid4()
            srec_id = uuid.uuid4()
            stu_rec_ids[skey] = srec_id
            await sa.execute(
                text(
                    "INSERT INTO applicants "
                    "(id, tenant_id, full_name, normalized_email, status) "
                    "VALUES (:apid, :ta, :fn, :em, 'active')"
                ),
                {"apid": app_id, "ta": tenant_a, "fn": sname, "em": semail},
            )
            await sa.execute(
                text(
                    "INSERT INTO applications "
                    "(id, tenant_id, application_number, cycle_id, applicant_id, "
                    "program_id, status) "
                    "VALUES (:aid, :ta, :num, :cid, :apid, :pid, 'approved')"
                ),
                {
                    "aid": appl_id,
                    "ta": tenant_a,
                    "num": f"APP-{snum}",
                    "cid": cyc_id,
                    "apid": app_id,
                    "pid": prog_cs_id,
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO students "
                    "(id, tenant_id, student_number, admission_application_id, applicant_id, "
                    "user_id, preferred_name, institutional_email, status, enrolled_at) "
                    "VALUES (:sid, :ta, :snum, :aid, :apid, :uid, :fn, :em, 'enrolled', :now)"
                ),
                {
                    "sid": srec_id,
                    "ta": tenant_a,
                    "snum": snum,
                    "aid": appl_id,
                    "apid": app_id,
                    "uid": suid,
                    "fn": sname,
                    "em": semail,
                    "now": now,
                },
            )

    # Tenant Beta setup
    ctx_b = TenantContext(tenant_id=tenant_b, tenant_slug="beta-res", source="test")
    beta_mem_id = uuid.uuid4()
    async with app_db.tenant_session(ctx_b) as sb:
        await sb.execute(
            text(
                "INSERT INTO departments (id, tenant_id, code, name, status) "
                "VALUES (:db, :tb, 'BIO', 'Biosciences', 'active')"
            ),
            {"db": dept_b, "tb": tenant_b},
        )
        await sb.execute(
            text(
                "INSERT INTO institutional_memberships "
                "(id, tenant_id, user_id, status, starts_at, approved_at) "
                "VALUES (:mid, :tb, :uid, 'active', :now, :now)"
            ),
            {"mid": beta_mem_id, "tb": tenant_b, "uid": beta_coord_id, "now": now},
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
                "mid": beta_mem_id,
                "rid": roles["research_coordinator"],
            },
        )

    return {
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "dept_cs": dept_cs,
        "dept_me": dept_me,
        "dept_b": dept_b,
        "prog_cs": prog_cs_id,
        "coord_id": coord_id,
        "admin_id": admin_id,
        "hod_cs_id": hod_cs_id,
        "hod_me_id": hod_me_id,
        "fac_cs_id": fac_cs_id,
        "fac_peer_id": fac_peer_id,
        "stu_id": stu_id,
        "stu_other_id": stu_other_id,
        "fin_id": fin_id,
        "reg_id": reg_id,
        "beta_coord_id": beta_coord_id,
        "coord_mem": mids["coord"],
        "fac_cs_mem": mids["fac_cs"],
        "fac_peer_mem": mids["fac_peer"],
        "stu_mem": mids["stu"],
        "stu_other_mem": mids["stu_other"],
        "beta_mem": beta_mem_id,
        "fac_emp_id": fac_emp_id,
        "fac_fp_id": fac_fp_id,
        "stu_rec_id": stu_rec_ids["stu_rec"],
        "stu_other_rec_id": stu_rec_ids["stu_other_rec"],
    }


async def _login_client(app: object, *, email: str, tenant_slug: str) -> tuple[AsyncClient, str]:
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")
    resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "CampusOSResearch2026!"},
    )
    assert resp.status_code == 200, resp.text
    csrf = client.cookies["campusos_csrf"]
    mems = (await client.get("/api/v1/memberships")).json()["items"]
    target = next(m for m in mems if m["tenant_slug"] == tenant_slug)
    sel = await client.post(
        "/api/v1/memberships/select-context",
        headers={"X-CSRF-Token": csrf},
        json={"membership_id": target["membership_id"]},
    )
    assert sel.status_code == 200, sel.text
    return client, client.cookies["campusos_csrf"]


@pytest.mark.asyncio
async def test_research_rls_grants_and_migration_roundtrip() -> None:
    async with _research_env() as (_, _, mig_db, migration_url):
        async with mig_db.unscoped_session() as s:
            roles = {
                r[0]: (bool(r[1]), bool(r[2]))
                for r in (
                    await s.execute(
                        text(
                            "SELECT rolname, rolsuper, rolbypassrls FROM pg_roles "
                            "WHERE rolname IN ('campusos_app', 'campusos_migrator')"
                        )
                    )
                ).all()
            }
            assert roles["campusos_app"] == (False, False)
            assert roles["campusos_migrator"] == (False, False)

            rls_rows = (
                await s.execute(
                    text(
                        "SELECT relname, relrowsecurity, relforcerowsecurity, "
                        "has_table_privilege('campusos_app', c.oid, 'SELECT'), "
                        "has_table_privilege('campusos_app', c.oid, 'INSERT'), "
                        "has_table_privilege('campusos_app', c.oid, 'UPDATE'), "
                        "has_table_privilege('campusos_app', c.oid, 'DELETE'), "
                        "has_table_privilege('campusos_app', c.oid, 'TRUNCATE') "
                        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE n.nspname = 'public' AND relname = ANY(:tbls)"
                    ),
                    {"tbls": list(RESEARCH_TABLES)},
                )
            ).all()
            by_name = {row[0]: row[1:] for row in rls_rows}
            assert set(by_name) == set(RESEARCH_TABLES)
            for tbl in RESEARCH_TABLES:
                rls_on, rls_force, sel, ins, upd, delete, trunc = by_name[tbl]
                assert rls_on is True and rls_force is True, tbl
                assert sel is True and ins is True, tbl
                assert delete is False and trunc is False, tbl
                if tbl in APPEND_ONLY_TABLES:
                    assert upd is False, f"{tbl} must not grant UPDATE"
                else:
                    assert upd is True, f"{tbl} should grant UPDATE"

        # Downgrade 0034 -> 0033 and confirm clean object removal, then upgrade back
        _run_alembic(migration_url, "downgrade", "20261228_0033")
        async with mig_db.unscoped_session() as s:
            leftover = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_name = ANY(:tbls)"
                    ),
                    {"tbls": list(RESEARCH_TABLES)},
                )
            ).scalar_one()
            assert leftover == 0
            leftover_perms = (
                await s.execute(
                    text("SELECT count(*) FROM permissions WHERE code LIKE 'research.%'")
                )
            ).scalar_one()
            assert leftover_perms == 0

        _run_alembic(migration_url, "upgrade", "head")
        async with mig_db.unscoped_session() as s:
            restored = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_name = ANY(:tbls)"
                    ),
                    {"tbls": list(RESEARCH_TABLES)},
                )
            ).scalar_one()
            assert restored == len(RESEARCH_TABLES)


@pytest.mark.asyncio
async def test_research_direct_sql_triggers_rls_append_only_and_constraints() -> None:
    async with _research_env() as (_, app_db, mig_db, _):
        w = await _seed_research_world(mig_db, app_db)
        ctx_a = TenantContext(tenant_id=w["tenant_a"], tenant_slug="alpha-res", source="test")
        ctx_b = TenantContext(tenant_id=w["tenant_b"], tenant_slug="beta-res", source="test")

        # 1. Faculty direct SQL cannot create project as 'approved'
        with pytest.raises(DBAPIError) as e_init:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "INSERT INTO research_projects "
                        "(id, tenant_id, project_code, title, abstract, research_area, "
                        "department_id, pi_user_id, pi_membership_id, start_date, "
                        "planned_end_date, "
                        "status, created_by_user_id, updated_by_user_id) "
                        "VALUES (:id, :ta, 'RES-2026-000001', 'Bypass Attempt', "
                        "'Attempting direct approved insert.', 'AI', :cs, :fac, :fmem, "
                        "'2026-01-01', '2026-12-31', 'approved', :fac, :fac)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ta": w["tenant_a"],
                        "cs": w["dept_cs"],
                        "fac": w["fac_cs_id"],
                        "fmem": w["fac_cs_mem"],
                    },
                )
        assert "RESEARCH_PROJECT_INITIAL_STATUS" in _extract_pg_err(e_init.value)[2]

        # 2. Direct SQL insert without same-tx history/audit fails at deferred commit
        proj_id = uuid.uuid4()
        with pytest.raises(DBAPIError) as e_hist:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "INSERT INTO research_projects "
                        "(id, tenant_id, project_code, title, abstract, research_area, "
                        "department_id, pi_user_id, pi_membership_id, start_date, "
                        "planned_end_date, "
                        "status, created_by_user_id, updated_by_user_id) "
                        "VALUES (:id, :ta, 'RES-2026-000001', 'Missing Audit Proj', "
                        "'Long enough research abstract.', 'Systems', :cs, :fac, :fmem, "
                        "'2026-01-01', '2026-12-31', 'draft', :fac, :fac)"
                    ),
                    {
                        "id": proj_id,
                        "ta": w["tenant_a"],
                        "cs": w["dept_cs"],
                        "fac": w["fac_cs_id"],
                        "fmem": w["fac_cs_mem"],
                    },
                )
        assert "RESEARCH_PROJECT_HISTORY_REQUIRED" in _extract_pg_err(e_hist.value)[2]

        # 3. Valid direct SQL insert with same-tx history + audit + PI team member
        pi_tm_id = uuid.uuid4()
        hist_id = uuid.uuid4()
        audit_id = uuid.uuid4()
        async with app_db.tenant_session(ctx_a) as s:
            await s.execute(
                text(
                    "INSERT INTO research_projects "
                    "(id, tenant_id, project_code, title, abstract, research_area, "
                    "department_id, pi_user_id, pi_membership_id, pi_employee_id, "
                    "pi_faculty_profile_id, start_date, planned_end_date, status, "
                    "created_by_user_id, updated_by_user_id) "
                    "VALUES (:id, :ta, 'RES-2026-000001', 'Distributed Campus Grid', "
                    "'Campus microgrid optimization abstract text.', 'Energy Systems', "
                    ":cs, :fac, :fmem, :emp, :fp, '2026-01-01', '2026-12-31', 'draft', :fac, :fac)"
                ),
                {
                    "id": proj_id,
                    "ta": w["tenant_a"],
                    "cs": w["dept_cs"],
                    "fac": w["fac_cs_id"],
                    "fmem": w["fac_cs_mem"],
                    "emp": w["fac_emp_id"],
                    "fp": w["fac_fp_id"],
                },
            )
            await s.execute(
                text(
                    "INSERT INTO research_project_status_history "
                    "(id, tenant_id, project_id, from_status, to_status, actor_user_id) "
                    "VALUES (:hid, :ta, :pid, NULL, 'draft', :fac)"
                ),
                {"hid": hist_id, "ta": w["tenant_a"], "pid": proj_id, "fac": w["fac_cs_id"]},
            )
            await s.execute(
                text(
                    "INSERT INTO research_audit_events "
                    "(id, tenant_id, entity_type, entity_id, actor_user_id, action) "
                    "VALUES (:eid, :ta, 'project', :pid, :fac, 'research.project.created')"
                ),
                {"eid": audit_id, "ta": w["tenant_a"], "pid": proj_id, "fac": w["fac_cs_id"]},
            )
            await s.execute(
                text(
                    "INSERT INTO research_team_members "
                    "(id, tenant_id, project_id, participant_type, role_in_project, "
                    "user_id, membership_id, employee_id, faculty_profile_id, start_date, "
                    "is_active, created_by_user_id, updated_by_user_id) "
                    "VALUES (:tmid, :ta, :pid, 'faculty', 'principal_investigator', "
                    ":fac, :fmem, :emp, :fp, '2026-01-01', true, :fac, :fac)"
                ),
                {
                    "tmid": pi_tm_id,
                    "ta": w["tenant_a"],
                    "pid": proj_id,
                    "fac": w["fac_cs_id"],
                    "fmem": w["fac_cs_mem"],
                    "emp": w["fac_emp_id"],
                    "fp": w["fac_fp_id"],
                },
            )
            await s.execute(
                text(
                    "INSERT INTO research_audit_events "
                    "(id, tenant_id, entity_type, entity_id, actor_user_id, action) "
                    "VALUES (:eid, :ta, 'team_member', :tmid, :fac, 'research.team_member.added')"
                ),
                {"eid": uuid.uuid4(), "ta": w["tenant_a"], "tmid": pi_tm_id, "fac": w["fac_cs_id"]},
            )

        # 4. RLS cross-tenant isolation: Tenant Beta sees 0 rows and cannot FK into Tenant Alpha
        async with app_db.tenant_session(ctx_b) as sb:
            cnt = (await sb.execute(text("SELECT count(*) FROM research_projects"))).scalar_one()
            assert cnt == 0

        with pytest.raises(DBAPIError) as e_fk:
            async with app_db.tenant_session(ctx_b) as sb:
                await sb.execute(
                    text(
                        "INSERT INTO research_projects "
                        "(id, tenant_id, project_code, title, abstract, research_area, "
                        "department_id, pi_user_id, pi_membership_id, start_date, "
                        "planned_end_date, "
                        "status, created_by_user_id, updated_by_user_id) "
                        "VALUES (:id, :tb, 'RES-2026-000001', 'Cross Tenant Dept', "
                        "'Cross tenant department FK test.', 'AI', :cs_alpha, :buid, :bmem, "
                        "'2026-01-01', '2026-12-31', 'draft', :buid, :buid)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "tb": w["tenant_b"],
                        "cs_alpha": w["dept_cs"],
                        "buid": w["beta_coord_id"],
                        "bmem": w["beta_mem"],
                    },
                )
        assert _extract_pg_err(e_fk.value)[1] == "fk_res_proj_tenant_dept"

        # 5. Unauthorized direct SQL lifecycle & department-scope rejections
        # Faculty cannot directly transition draft -> approved or even draft -> under_review
        with pytest.raises(DBAPIError) as e_trans:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "UPDATE research_projects SET status = 'completed', "
                        "actual_completion_date = '2026-06-01', updated_by_user_id = :fac "
                        "WHERE id = :pid"
                    ),
                    {"fac": w["fac_cs_id"], "pid": proj_id},
                )
        assert "RESEARCH_PROJECT_INVALID_TRANSITION" in _extract_pg_err(e_trans.value)[2]

        # HOD ME cannot submit/manage CS project
        with pytest.raises(DBAPIError) as e_hod_me:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "UPDATE research_projects SET status = 'submitted', "
                        "submitted_at = now(), updated_by_user_id = :hme WHERE id = :pid"
                    ),
                    {"hme": w["hod_me_id"], "pid": proj_id},
                )
        assert "RESEARCH_ACTOR_PERMISSION_DENIED" in _extract_pg_err(e_hod_me.value)[2]

        # 6. Team membership uniqueness & student mismatch
        # Duplicate active PI rejected by uq_res_team_active_pi
        with pytest.raises(DBAPIError) as e_pi:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "INSERT INTO research_team_members "
                        "(id, tenant_id, project_id, participant_type, role_in_project, "
                        "user_id, membership_id, start_date, is_active, "
                        "created_by_user_id, updated_by_user_id) "
                        "VALUES (:id, :ta, :pid, 'faculty', 'principal_investigator', "
                        ":fpeer, :fpmem, '2026-01-01', true, :coord, :coord)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ta": w["tenant_a"],
                        "pid": proj_id,
                        "fpeer": w["fac_peer_id"],
                        "fpmem": w["fac_peer_mem"],
                        "coord": w["coord_id"],
                    },
                )
        assert _extract_pg_err(e_pi.value)[1] == "uq_res_team_active_pi"

        # Student record user_id mismatch rejected
        with pytest.raises(DBAPIError) as e_stu_mis:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "INSERT INTO research_team_members "
                        "(id, tenant_id, project_id, participant_type, role_in_project, "
                        "user_id, membership_id, student_id, start_date, is_active, "
                        "created_by_user_id, updated_by_user_id) "
                        "VALUES (:id, :ta, :pid, 'student', 'student_researcher', "
                        ":suid, :smem, :other_rec, '2026-01-01', true, :coord, :coord)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ta": w["tenant_a"],
                        "pid": proj_id,
                        "suid": w["stu_id"],
                        "smem": w["stu_mem"],
                        "other_rec": w["stu_other_rec_id"],
                        "coord": w["coord_id"],
                    },
                )
        assert "RESEARCH_INVALID_TEAM_STUDENT" in _extract_pg_err(e_stu_mis.value)[2]

        # 7. Append-only protection on history & audit tables (no UPDATE/DELETE grants)
        for tbl in APPEND_ONLY_TABLES:
            with pytest.raises(DBAPIError) as e_upd:
                async with app_db.tenant_session(ctx_a) as s:
                    await s.execute(
                        text(f"DELETE FROM {tbl} WHERE tenant_id = :ta"), {"ta": w["tenant_a"]}
                    )
            assert _extract_pg_err(e_upd.value)[0] == "42501"  # insufficient_privilege

        # Even migrator role hits BEFORE UPDATE/DELETE append-only trigger with tenant context set
        with pytest.raises(DBAPIError) as e_mig_mut:
            async with mig_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text("UPDATE research_audit_events SET action = 'tampered' WHERE id = :id"),
                    {"id": audit_id},
                )
        assert "RESEARCH_AUDIT_APPEND_ONLY" in _extract_pg_err(e_mig_mut.value)[2]

        # 8. Publication created with DOI via direct SQL cannot pre-verify
        with pytest.raises(DBAPIError) as e_pub_ver:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "INSERT INTO research_publications "
                        "(id, tenant_id, output_code, department_id, title, output_type, "
                        "doi, normalized_doi, verification_status, verified_by_user_id, "
                        "verified_at, created_by_user_id, updated_by_user_id) "
                        "VALUES (:id, :ta, 'ROP-2026-000001', :cs, 'Pre-verified Trick', "
                        "'journal_article', '10.1000/trick1', '10.1000/trick1', 'verified', "
                        ":coord, now(), :fac, :fac)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ta": w["tenant_a"],
                        "cs": w["dept_cs"],
                        "coord": w["coord_id"],
                        "fac": w["fac_cs_id"],
                    },
                )
        assert "RESEARCH_PUBLICATION_UNVERIFIED_ON_CREATE" in _extract_pg_err(e_pub_ver.value)[2]


@pytest.mark.asyncio
async def test_research_api_workflows_privacy_scope_and_concurrency() -> None:
    async with _research_env() as (app, app_db, mig_db, _):
        w = await _seed_research_world(mig_db, app_db)

        fac_cli, fac_csrf = await _login_client(
            app, email="fac.cs@alpha.edu", tenant_slug="alpha-res"
        )
        peer_cli, _ = await _login_client(app, email="fac.peer@alpha.edu", tenant_slug="alpha-res")
        coord_cli, coord_csrf = await _login_client(
            app, email="coord@alpha.edu", tenant_slug="alpha-res"
        )
        hod_cs_cli, hod_cs_csrf = await _login_client(
            app, email="hod.cs@alpha.edu", tenant_slug="alpha-res"
        )
        hod_me_cli, _ = await _login_client(app, email="hod.me@alpha.edu", tenant_slug="alpha-res")
        stu_cli, _ = await _login_client(app, email="stu.cs@alpha.edu", tenant_slug="alpha-res")
        stu_other_cli, _ = await _login_client(
            app, email="stu.other@alpha.edu", tenant_slug="alpha-res"
        )
        fin_cli, fin_csrf = await _login_client(
            app, email="finance@alpha.edu", tenant_slug="alpha-res"
        )
        reg_cli, _ = await _login_client(app, email="reg@alpha.edu", tenant_slug="alpha-res")
        beta_cli, _ = await _login_client(app, email="coord@beta.edu", tenant_slug="beta-res")

        try:
            # 1. Registrar has zero Research access
            assert (await reg_cli.get("/api/v1/research/projects")).status_code == 403
            assert (await reg_cli.get("/api/v1/research/funding/awards")).status_code == 403

            # 2. Faculty creates confidential project in CS -> draft -> submitted
            p_resp = await fac_cli.post(
                "/api/v1/research/projects",
                headers={"X-CSRF-Token": fac_csrf},
                json={
                    "title": "Confidential Quantum Scheduling",
                    "abstract": "Secure institutional optimization across multi-node clusters.",
                    "detailed_description": "Sensitive technical architecture blueprint.",
                    "internal_notes": "Secret PI governance note.",
                    "research_area": "Quantum Computing",
                    "research_category": "applied_research",
                    "department_id": str(w["dept_cs"]),
                    "academic_program_id": str(w["prog_cs"]),
                    "start_date": "2026-02-01",
                    "planned_end_date": "2027-01-31",
                    "confidentiality_level": "confidential",
                },
            )
            assert p_resp.status_code == 201, p_resp.text
            proj_id = p_resp.json()["project"]["id"]

            # Faculty submits draft -> submitted, but CANNOT self-approve
            sub_p = await fac_cli.post(
                f"/api/v1/research/projects/{proj_id}/status",
                headers={"X-CSRF-Token": fac_csrf},
                json={"status": "submitted"},
            )
            assert sub_p.status_code == 200
            assert sub_p.json()["project"]["status"] == "submitted"

            bad_approve = await fac_cli.post(
                f"/api/v1/research/projects/{proj_id}/status",
                headers={"X-CSRF-Token": fac_csrf},
                json={"status": "approved"},
            )
            assert bad_approve.status_code == 403

            # Peer CS faculty does NOT see Fac CS's non-participating confidential project
            peer_list = await peer_cli.get("/api/v1/research/projects")
            assert peer_list.status_code == 200
            assert peer_list.json()["total"] == 0
            assert (await peer_cli.get(f"/api/v1/research/projects/{proj_id}")).status_code == 404

            # HOD ME (other department) does NOT see CS project in list or detail
            assert (await hod_me_cli.get("/api/v1/research/projects")).json()["total"] == 0
            assert (await hod_me_cli.get(f"/api/v1/research/projects/{proj_id}")).status_code == 404

            # Tenant Beta cannot see Tenant Alpha project
            assert (await beta_cli.get("/api/v1/research/projects")).json()["total"] == 0
            assert (await beta_cli.get(f"/api/v1/research/projects/{proj_id}")).status_code == 404

            # HOD CS sees it, reviews -> approves -> activates
            assert (await hod_cs_cli.get(f"/api/v1/research/projects/{proj_id}")).status_code == 200
            for st in ("under_review", "approved", "active"):
                r = await coord_cli.post(
                    f"/api/v1/research/projects/{proj_id}/status",
                    headers={"X-CSRF-Token": coord_csrf},
                    json={"status": st},
                )
                assert r.status_code == 200, r.text

            # 3. Team members: add Student researcher + External collaborator
            tm_stu = await coord_cli.post(
                f"/api/v1/research/projects/{proj_id}/team",
                headers={"X-CSRF-Token": coord_csrf},
                json={
                    "participant_type": "student",
                    "role_in_project": "student_researcher",
                    "user_id": str(w["stu_id"]),
                    "student_id": str(w["stu_rec_id"]),
                    "start_date": "2026-02-15",
                    "notes": "Private staff stipend note",
                },
            )
            assert tm_stu.status_code == 201, tm_stu.text
            stu_member_id = tm_stu.json()["id"]

            tm_ext = await coord_cli.post(
                f"/api/v1/research/projects/{proj_id}/team",
                headers={"X-CSRF-Token": coord_csrf},
                json={
                    "participant_type": "external_collaborator",
                    "role_in_project": "external_collaborator",
                    "external_name": "Dr. Meera External",
                    "external_email": "meera@iitd.ac.in",
                    "external_affiliation": "IIT Delhi",
                    "start_date": "2026-02-15",
                },
            )
            assert tm_ext.status_code == 201, tm_ext.text

            # Student sees participating project; detailed_description & internal_notes redacted.
            stu_det = await stu_cli.get(f"/api/v1/research/projects/{proj_id}")
            assert stu_det.status_code == 200
            assert stu_det.json()["project"]["internal_notes"] is None
            assert stu_det.json()["project"]["detailed_description"] is None
            for m in stu_det.json()["team_members"]:
                assert m["notes"] is None

            # Non-participating student sees nothing
            assert (await stu_other_cli.get("/api/v1/research/projects")).json()["total"] == 0
            assert (
                await stu_other_cli.get(f"/api/v1/research/projects/{proj_id}")
            ).status_code == 404

            # 4. Proposal lifecycle: v1 draft -> submit -> reject -> revise v2 -> approve
            prop_create = await fac_cli.post(
                "/api/v1/research/proposals",
                headers={"X-CSRF-Token": fac_csrf},
                json={
                    "project_id": proj_id,
                    "department_id": str(w["dept_cs"]),
                    "title": "Quantum Grant Phase 1",
                    "abstract": "Detailed experimental grant proposal for campus cluster.",
                    "research_area": "Quantum Computing",
                    "estimated_budget": "500000.00",
                    "requested_funding_amount": "400000.00",
                    "currency": "INR",
                },
            )
            assert prop_create.status_code == 201, prop_create.text
            prop_id = prop_create.json()["proposal"]["id"]

            assert (
                await fac_cli.post(
                    f"/api/v1/research/proposals/{prop_id}/submit",
                    headers={"X-CSRF-Token": fac_csrf},
                )
            ).status_code == 200

            # Self-review & self-decision blocked
            assert (
                await hod_cs_cli.post(
                    f"/api/v1/research/proposals/{prop_id}/assign-reviewer",
                    headers={"X-CSRF-Token": hod_cs_csrf},
                    json={"reviewer_user_id": str(w["fac_cs_id"]), "start_review": True},
                )
            ).status_code == 409

            # Assign Coordinator as reviewer + record internal reviewer notes & applicant feedback
            assert (
                await hod_cs_cli.post(
                    f"/api/v1/research/proposals/{prop_id}/assign-reviewer",
                    headers={"X-CSRF-Token": hod_cs_csrf},
                    json={
                        "reviewer_user_id": str(w["coord_id"]),
                        "start_review": True,
                        "internal_notes": "Committee confidential concern on compute budget.",
                    },
                )
            ).status_code == 200

            # Reject v1 with both internal notes & applicant feedback
            rej = await hod_cs_cli.post(
                f"/api/v1/research/proposals/{prop_id}/decide",
                headers={"X-CSRF-Token": hod_cs_csrf},
                json={
                    "decision": "rejected",
                    "decision_reason": "Clarify equipment quotation.",
                    "applicant_feedback": "Please split cluster hardware vs stipend in v2.",
                    "internal_reviewer_notes": "INTERNAL ONLY: verify vendor quote.",
                },
            )
            assert rej.status_code == 200
            assert rej.json()["proposal"]["internal_reviewer_notes"] is not None

            # Faculty & Student NEVER see internal_reviewer_notes, while seeing applicant_feedback
            fac_prop = await fac_cli.get(f"/api/v1/research/proposals/{prop_id}")
            assert fac_prop.status_code == 200
            assert fac_prop.json()["proposal"]["internal_reviewer_notes"] is None
            assert (
                fac_prop.json()["proposal"]["applicant_feedback"]
                == "Please split cluster hardware vs stipend in v2."
            )
            for rev in fac_prop.json()["reviews"]:
                assert rev["internal_reviewer_notes"] is None

            stu_prop = await stu_cli.get(f"/api/v1/research/proposals/{prop_id}")
            assert stu_prop.status_code == 200
            assert stu_prop.json()["proposal"]["internal_reviewer_notes"] is None

            # Revise rejected -> draft (v2) -> edit -> submit v2 -> approve
            rev_resp = await fac_cli.post(
                f"/api/v1/research/proposals/{prop_id}/revise",
                headers={"X-CSRF-Token": fac_csrf},
                json={"reason": "Addressed committee equipment split."},
            )
            assert rev_resp.status_code == 200
            assert rev_resp.json()["proposal"]["version_number"] == 2
            assert rev_resp.json()["proposal"]["status"] == "draft"

            upd_v2 = await fac_cli.patch(
                f"/api/v1/research/proposals/{prop_id}",
                headers={"X-CSRF-Token": fac_csrf},
                json={"requested_funding_amount": "350000.00"},
            )
            assert upd_v2.status_code == 200
            assert (
                await fac_cli.post(
                    f"/api/v1/research/proposals/{prop_id}/submit",
                    headers={"X-CSRF-Token": fac_csrf},
                )
            ).status_code == 200
            app_v2 = await coord_cli.post(
                f"/api/v1/research/proposals/{prop_id}/decide",
                headers={"X-CSRF-Token": coord_csrf},
                json={
                    "decision": "approved",
                    "decision_reason": "Revised budget approved by Research Board.",
                    "applicant_feedback": "Proceed with award setup.",
                },
            )
            assert app_v2.status_code == 200
            assert len(app_v2.json()["versions"]) == 2
            assert app_v2.json()["versions"][0]["requested_funding_amount"] == "400000.00"
            assert app_v2.json()["versions"][1]["requested_funding_amount"] == "350000.00"

            # 5. Funding Award, Finance read-only check, and concurrent allocation race check
            aw_resp = await coord_cli.post(
                "/api/v1/research/funding/awards",
                headers={"X-CSRF-Token": coord_csrf},
                json={
                    "project_id": proj_id,
                    "proposal_id": prop_id,
                    "funding_source": "DST National Mission",
                    "funding_type": "government_grant",
                    "sponsor_name": "Department of Science & Technology",
                    "award_reference_number": "DST-QM-2026-001",
                    "awarded_amount": "350000.00",
                    "currency": "INR",
                    "start_date": "2026-03-01",
                    "end_date": "2027-02-28",
                    "status": "active",
                    "finance_cost_center_code": "CC-RES-CS-01",
                },
            )
            assert aw_resp.status_code == 201, aw_resp.text
            award_id = aw_resp.json()["award"]["id"]

            # Finance Staff views awards; cannot view projects/proposals or mutate funding
            assert (await fin_cli.get("/api/v1/research/funding/awards")).json()["total"] == 1
            assert (await fin_cli.get("/api/v1/research/projects")).status_code == 403
            assert (await fin_cli.get("/api/v1/research/proposals")).status_code == 403
            assert (
                await fin_cli.post(
                    f"/api/v1/research/funding/awards/{award_id}/allocations",
                    headers={"X-CSRF-Token": fin_csrf},
                    json={"budget_head": "equipment", "allocated_amount": "10000.00"},
                )
            ).status_code == 403
            # Student has zero funding access
            assert (await stu_cli.get("/api/v1/research/funding/awards")).status_code == 403

            # Concurrent allocations of 200,000 each against 350,000 award -> at most ONE succeeds!
            r1, r2 = await asyncio.gather(
                coord_cli.post(
                    f"/api/v1/research/funding/awards/{award_id}/allocations",
                    headers={"X-CSRF-Token": coord_csrf},
                    json={"budget_head": "equipment", "allocated_amount": "200000.00"},
                ),
                coord_cli.post(
                    f"/api/v1/research/funding/awards/{award_id}/allocations",
                    headers={"X-CSRF-Token": coord_csrf},
                    json={"budget_head": "manpower", "allocated_amount": "200000.00"},
                ),
            )
            codes = sorted([r1.status_code, r2.status_code])
            assert codes == [201, 409], (r1.text, r2.text)

            # 6. Milestones & Deliverables (Faculty submits, Coordinator approves)
            m_resp = await coord_cli.post(
                "/api/v1/research/milestones",
                headers={"X-CSRF-Token": coord_csrf},
                json={
                    "project_id": proj_id,
                    "title": "Cluster Benchmark Report",
                    "responsible_member_id": stu_member_id,
                    "planned_due_date": "2026-06-30",
                },
            )
            assert m_resp.status_code == 201, m_resp.text
            mile_id = m_resp.json()["id"]

            sub_m = await fac_cli.post(
                f"/api/v1/research/milestones/{mile_id}/submit",
                headers={"X-CSRF-Token": fac_csrf},
                json={
                    "deliverable_description": "Verified quantum simulator throughput benchmark.",
                    "evidence_reference_code": "ARCH-DOC-2026-07",
                },
            )
            assert sub_m.status_code == 200
            # Faculty cannot approve milestone deliverable
            assert (
                await fac_cli.post(
                    f"/api/v1/research/milestones/{mile_id}/review",
                    headers={"X-CSRF-Token": fac_csrf},
                    json={"decision": "approved"},
                )
            ).status_code == 403
            rev_m = await coord_cli.post(
                f"/api/v1/research/milestones/{mile_id}/review",
                headers={"X-CSRF-Token": coord_csrf},
                json={"decision": "approved", "review_feedback": "Deliverable accepted."},
            )
            assert rev_m.status_code == 200
            assert rev_m.json()["status"] == "completed"

            # 7. Publications: DOI does not auto-verify; duplicate DOI rejected; notes hidden
            pub_resp = await fac_cli.post(
                "/api/v1/research/publications",
                headers={"X-CSRF-Token": fac_csrf},
                json={
                    "project_id": proj_id,
                    "department_id": str(w["dept_cs"]),
                    "title": "Quantum Job Placement in University Grids",
                    "output_type": "journal_article",
                    "publication_date": "2026-08-10",
                    "doi": "10.1109/QGRID.2026.001",
                    "venue_name": "IEEE Transactions on Cloud",
                    "internal_notes": "Pending APC reimbursement check",
                    "submit_for_verification": True,
                    "authors": [
                        {
                            "user_id": str(w["fac_cs_id"]),
                            "author_name": "Dr. Priya Faculty",
                            "author_order": 1,
                            "is_corresponding": True,
                        },
                        {
                            "team_member_id": stu_member_id,
                            "user_id": str(w["stu_id"]),
                            "author_name": "Student Researcher",
                            "author_order": 2,
                        },
                    ],
                },
            )
            assert pub_resp.status_code == 201, pub_resp.text
            pub_id = pub_resp.json()["id"]
            assert pub_resp.json()["verification_status"] == "pending_verification"
            assert pub_resp.json()["internal_notes"] is None

            # Duplicate DOI rejected cleanly
            dup_pub = await coord_cli.post(
                "/api/v1/research/publications",
                headers={"X-CSRF-Token": coord_csrf},
                json={
                    "department_id": str(w["dept_cs"]),
                    "title": "Duplicate DOI Paper",
                    "output_type": "journal_article",
                    "doi": "https://doi.org/10.1109/qgrid.2026.001",
                    "authors": [{"author_name": "Someone", "author_order": 1}],
                },
            )
            assert dup_pub.status_code == 409
            assert dup_pub.json()["code"] == "RESEARCH_DUPLICATE_DOI"

            # Faculty cannot verify publication; Coordinator verifies it
            assert (
                await fac_cli.post(
                    f"/api/v1/research/publications/{pub_id}/verify",
                    headers={"X-CSRF-Token": fac_csrf},
                    json={"verification_status": "verified"},
                )
            ).status_code == 403
            ver_pub = await coord_cli.post(
                f"/api/v1/research/publications/{pub_id}/verify",
                headers={"X-CSRF-Token": coord_csrf},
                json={"verification_status": "verified", "verification_notes": "DOI confirmed."},
            )
            assert ver_pub.status_code == 200
            assert ver_pub.json()["verification_status"] == "verified"

            # 8. Reports & Audit Trail (Coordinator institutional; HOD CS only; others denied)
            rep_coord = await coord_cli.get("/api/v1/research/reports")
            assert rep_coord.status_code == 200
            assert rep_coord.json()["summary"]["active_projects"] == 1
            assert rep_coord.json()["summary"]["verified_publications"] == 1
            assert len(rep_coord.json()["department_breakdown"]) == 2

            rep_hod_me = await hod_me_cli.get("/api/v1/research/reports")
            assert rep_hod_me.status_code == 200
            assert rep_hod_me.json()["summary"]["total_projects"] == 0
            assert len(rep_hod_me.json()["department_breakdown"]) == 1

            assert (await fac_cli.get("/api/v1/research/reports")).status_code == 403
            assert (await stu_cli.get("/api/v1/research/reports")).status_code == 403

            aud = await coord_cli.get("/api/v1/research/audit-events")
            assert aud.status_code == 200
            assert aud.json()["total"] >= 8
        finally:
            for c in (
                fac_cli,
                peer_cli,
                coord_cli,
                hod_cs_cli,
                hod_me_cli,
                stu_cli,
                stu_other_cli,
                fin_cli,
                reg_cli,
                beta_cli,
            ):
                await c.aclose()
