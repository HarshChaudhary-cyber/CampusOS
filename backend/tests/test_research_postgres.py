"""Live PostgreSQL & API security suite for CAMPUSOS-021 (Research & Institutional Development)."""

import asyncio
import json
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
        await s.execute(
            text(
                "DO $$ BEGIN "
                "IF to_regclass('campusos_internal.research_consumed_events') IS NOT NULL THEN "
                "TRUNCATE TABLE campusos_internal.research_consumed_events; "
                "END IF; "
                "IF to_regclass('campusos_internal.retention_leases') IS NOT NULL THEN "
                "TRUNCATE TABLE campusos_internal.retention_leases; "
                "END IF; "
                "END $$;"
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

        # Verify 0036 private schema, table, triggers & zero privileges for PUBLIC / campusos_app
        async with mig_db.unscoped_session() as s:
            schema_exists = (
                await s.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM pg_namespace "
                        "WHERE nspname = 'campusos_internal')"
                    )
                )
            ).scalar_one()
            assert schema_exists is True

            cons_tbl = (
                await s.execute(
                    text(
                        "SELECT c.relrowsecurity, c.relforcerowsecurity "
                        "FROM pg_class c "
                        "JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE n.nspname = 'campusos_internal' "
                        "  AND c.relname = 'research_consumed_events'"
                    )
                )
            ).one()
            assert cons_tbl.relrowsecurity is True
            assert cons_tbl.relforcerowsecurity is True

            mig_bypass = (
                await s.execute(
                    text("SELECT rolbypassrls FROM pg_roles WHERE rolname = 'campusos_migrator'")
                )
            ).scalar_one()
            assert mig_bypass is False

            priv_checks = (
                await s.execute(
                    text(
                        "SELECT "
                        "has_schema_privilege('campusos_app', 'campusos_internal', 'USAGE'), "
                        "has_schema_privilege('campusos_app', 'campusos_internal', 'CREATE'), "
                        "has_schema_privilege('public', 'campusos_internal', 'USAGE'), "
                        "has_table_privilege('campusos_app', "
                        "'campusos_internal.research_consumed_events', 'SELECT'), "
                        "has_table_privilege('campusos_app', "
                        "'campusos_internal.research_consumed_events', 'INSERT'), "
                        "has_table_privilege('campusos_app', "
                        "'campusos_internal.research_consumed_events', 'UPDATE'), "
                        "has_table_privilege('campusos_app', "
                        "'campusos_internal.research_consumed_events', 'DELETE'), "
                        "has_table_privilege('public', "
                        "'campusos_internal.research_consumed_events', 'SELECT'), "
                        "has_table_privilege('public', "
                        "'campusos_internal.research_consumed_events', 'INSERT'), "
                        "has_function_privilege('campusos_app', "
                        "'campusos_internal.claim_research_event(text, uuid, uuid)', 'EXECUTE'), "
                        "has_function_privilege('public', "
                        "'campusos_internal.claim_research_event(text, uuid, uuid)', 'EXECUTE')"
                    )
                )
            ).one()
            assert all(flag is False for flag in priv_checks), priv_checks

            guc_fn_cnt = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM pg_proc p "
                        "JOIN pg_namespace n ON n.oid = p.pronamespace "
                        "WHERE n.nspname = 'public' "
                        "  AND p.proname IN "
                        "  ('campusos_res_mark_consumed', 'campusos_res_is_consumed')"
                    )
                )
            ).scalar_one()
            assert guc_fn_cnt == 0

            secdef_rows = (
                await s.execute(
                    text(
                        "SELECT p.proname, p.prosecdef, p.proconfig, "
                        "has_function_privilege('campusos_app', p.oid, 'EXECUTE') AS app_exec, "
                        "has_function_privilege('public', p.oid, 'EXECUTE') AS pub_exec "
                        "FROM pg_proc p "
                        "JOIN pg_namespace n ON n.oid = p.pronamespace "
                        "WHERE n.nspname = 'public' "
                        "  AND p.proname IN ("
                        "    'campusos_verify_research_project_audit_and_history', "
                        "    'campusos_verify_res_team_audit', "
                        "    'campusos_verify_research_proposal_audit_and_history', "
                        "    'campusos_verify_res_fund_audit', "
                        "    'campusos_verify_res_alloc_audit', "
                        "    'campusos_verify_res_mile_audit', "
                        "    'campusos_verify_res_pub_audit'"
                        "  )"
                    )
                )
            ).all()
            assert len(secdef_rows) == 7
            for row in secdef_rows:
                assert row.prosecdef is True, row
                assert row.proconfig and any(
                    cfg == "search_path=pg_catalog, public" for cfg in row.proconfig
                ), row
                assert row.app_exec is False, row
                assert row.pub_exec is False, row

            # Verify 0037 retention index, retention_leases, and purge function security
            ret_idx = (
                await s.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM pg_indexes "
                        "WHERE schemaname = 'campusos_internal' "
                        "  AND tablename = 'research_consumed_events' "
                        "  AND indexname = 'ix_res_cons_consumed_at_txid')"
                    )
                )
            ).scalar_one()
            assert ret_idx is True

            lease_tbl = (
                await s.execute(
                    text(
                        "SELECT c.relrowsecurity, c.relforcerowsecurity "
                        "FROM pg_class c "
                        "JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE n.nspname = 'campusos_internal' "
                        "  AND c.relname = 'retention_leases'"
                    )
                )
            ).one()
            assert lease_tbl.relrowsecurity is True
            assert lease_tbl.relforcerowsecurity is True

            purge_proc = (
                await s.execute(
                    text(
                        "SELECT p.prosecdef, p.proconfig, "
                        "pg_get_userbyid(p.proowner) AS owner_name, "
                        "has_function_privilege('campusos_app', p.oid, 'EXECUTE') AS app_exec, "
                        "has_function_privilege('public', p.oid, 'EXECUTE') AS pub_exec, "
                        "has_function_privilege('campusos_migrator', p.oid, 'EXECUTE') "
                        "AS mig_exec "
                        "FROM pg_proc p "
                        "JOIN pg_namespace n ON n.oid = p.pronamespace "
                        "WHERE n.nspname = 'campusos_internal' "
                        "  AND p.proname = 'purge_expired_research_consumed_events'"
                    )
                )
            ).one()
            assert purge_proc.prosecdef is False
            assert purge_proc.owner_name == "campusos_migrator"
            assert purge_proc.app_exec is False
            assert purge_proc.pub_exec is False
            assert purge_proc.mig_exec is True
            assert purge_proc.proconfig and any(
                cfg == "search_path=pg_catalog, public" for cfg in purge_proc.proconfig
            )

            ret_privs = (
                await s.execute(
                    text(
                        "SELECT "
                        "has_table_privilege('campusos_app', "
                        "'campusos_internal.retention_leases', 'SELECT'), "
                        "has_table_privilege('campusos_app', "
                        "'campusos_internal.retention_leases', 'INSERT'), "
                        "has_table_privilege('campusos_app', "
                        "'campusos_internal.retention_leases', 'DELETE'), "
                        "has_table_privilege('public', "
                        "'campusos_internal.retention_leases', 'SELECT')"
                    )
                )
            ).one()
            assert all(flag is False for flag in ret_privs), ret_privs

            # Verify 0038 retention-lease guard functions, statement triggers, strict RLS
            # policies, and role attributes (`NOBYPASSRLS`, zero unintended memberships)
            stack_proc = (
                await s.execute(
                    text(
                        "SELECT p.prosecdef, p.proconfig, "
                        "pg_get_userbyid(p.proowner) AS owner_name, "
                        "has_function_privilege('campusos_app', p.oid, 'EXECUTE') AS app_exec, "
                        "has_function_privilege('public', p.oid, 'EXECUTE') AS pub_exec, "
                        "has_function_privilege('campusos_migrator', p.oid, 'EXECUTE') AS mig_exec "
                        "FROM pg_proc p "
                        "JOIN pg_namespace n ON n.oid = p.pronamespace "
                        "WHERE n.nspname = 'campusos_internal' "
                        "  AND p.proname = 'is_active_purge_execution'"
                    )
                )
            ).one()
            assert stack_proc.prosecdef is False
            assert stack_proc.owner_name == "campusos_migrator"
            assert stack_proc.app_exec is False
            assert stack_proc.pub_exec is False
            assert stack_proc.mig_exec is True
            assert stack_proc.proconfig and any(
                cfg == "search_path=pg_catalog, public" for cfg in stack_proc.proconfig
            )

            guard_proc = (
                await s.execute(
                    text(
                        "SELECT p.prosecdef, "
                        "pg_get_userbyid(p.proowner) AS owner_name, "
                        "has_function_privilege('campusos_app', p.oid, 'EXECUTE') AS app_exec, "
                        "has_function_privilege('public', p.oid, 'EXECUTE') AS pub_exec "
                        "FROM pg_proc p "
                        "JOIN pg_namespace n ON n.oid = p.pronamespace "
                        "WHERE n.nspname = 'campusos_internal' "
                        "  AND p.proname = 'guard_retention_leases'"
                    )
                )
            ).one()
            assert guard_proc.prosecdef is False
            assert guard_proc.owner_name == "campusos_migrator"
            assert guard_proc.app_exec is False
            assert guard_proc.pub_exec is False

            lease_policies = {
                row[0]
                for row in (
                    await s.execute(
                        text(
                            "SELECT policyname FROM pg_policies "
                            "WHERE schemaname = 'campusos_internal' "
                            "  AND tablename = 'retention_leases'"
                        )
                    )
                ).all()
            }
            assert lease_policies == {
                "research_retention_lease_select",
                "research_retention_lease_insert_purge_only",
                "research_retention_lease_update_deny",
                "research_retention_lease_delete_purge_only",
            }

            triggers_0038 = {
                row[0]
                for row in (
                    await s.execute(
                        text(
                            "SELECT tgname FROM pg_trigger t "
                            "JOIN pg_class c ON c.oid = t.tgrelid "
                            "JOIN pg_namespace n ON n.oid = c.relnamespace "
                            "WHERE n.nspname = 'campusos_internal' "
                            "  AND NOT t.tgisinternal"
                        )
                    )
                ).all()
            }
            assert {
                "trg_guard_research_retention_leases_stmt",
                "trg_guard_research_retention_leases_row",
                "trg_prevent_research_consumption_mutation",
                "trg_prevent_research_consumption_mutation_stmt",
            }.issubset(triggers_0038)

            role_audit = (
                await s.execute(
                    text(
                        "SELECT rolname, rolsuper, rolcreaterole, rolbypassrls "
                        "FROM pg_roles "
                        "WHERE rolname IN ('campusos_app', 'campusos_migrator') "
                        "ORDER BY rolname"
                    )
                )
            ).all()
            assert [
                (r.rolname, r.rolsuper, r.rolcreaterole, r.rolbypassrls) for r in role_audit
            ] == [
                ("campusos_app", False, False, False),
                ("campusos_migrator", False, False, False),
            ]
            app_memberships = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM pg_auth_members m "
                        "JOIN pg_roles r ON r.oid = m.member "
                        "WHERE r.rolname = 'campusos_app'"
                    )
                )
            ).scalar_one()
            assert app_memberships == 0

        # Downgrade 0038 -> 0037 restores 0037 lease policy & removes 0038 guards cleanly;
        # then upgrade 0037 -> 0038 restores them while preserving consumption rows.
        _run_alembic(migration_url, "downgrade", "20261230_0037")
        async with mig_db.unscoped_session() as s:
            assert (
                await s.execute(
                    text(
                        "SELECT count(*) FROM pg_proc p "
                        "JOIN pg_namespace n ON n.oid = p.pronamespace "
                        "WHERE n.nspname = 'campusos_internal' "
                        "  AND p.proname IN ('is_active_purge_execution', 'guard_retention_leases')"
                    )
                )
            ).scalar_one() == 0
            assert {
                row[0]
                for row in (
                    await s.execute(
                        text(
                            "SELECT policyname FROM pg_policies "
                            "WHERE schemaname = 'campusos_internal' "
                            "  AND tablename = 'retention_leases'"
                        )
                    )
                ).all()
            } == {"research_retention_lease_migrator_only"}
        _run_alembic(migration_url, "upgrade", "20261230_0038")
        async with mig_db.unscoped_session() as s:
            assert (
                await s.execute(
                    text(
                        "SELECT count(*) FROM pg_proc p "
                        "JOIN pg_namespace n ON n.oid = p.pronamespace "
                        "WHERE n.nspname = 'campusos_internal' "
                        "  AND p.proname IN ('is_active_purge_execution', 'guard_retention_leases')"
                    )
                )
            ).scalar_one() == 2

        # Downgrade 0038 -> 0036 removes retention objects cleanly without removing 0036 ledger;
        # then upgrade 0036 -> head restores them.
        _run_alembic(migration_url, "downgrade", "20261228_0036")
        async with mig_db.unscoped_session() as s:
            assert (
                await s.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM pg_tables "
                        "WHERE schemaname = 'campusos_internal' "
                        "  AND tablename = 'research_consumed_events')"
                    )
                )
            ).scalar_one() is True
            assert (
                await s.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM pg_tables "
                        "WHERE schemaname = 'campusos_internal' "
                        "  AND tablename = 'retention_leases')"
                    )
                )
            ).scalar_one() is False
            assert (
                await s.execute(
                    text(
                        "SELECT count(*) FROM pg_proc p "
                        "JOIN pg_namespace n ON n.oid = p.pronamespace "
                        "WHERE n.nspname = 'campusos_internal' "
                        "  AND p.proname = 'purge_expired_research_consumed_events'"
                    )
                )
            ).scalar_one() == 0
        _run_alembic(migration_url, "upgrade", "head")
        async with mig_db.unscoped_session() as s:
            assert (
                await s.execute(
                    text(
                        "SELECT count(*) FROM pg_proc p "
                        "JOIN pg_namespace n ON n.oid = p.pronamespace "
                        "WHERE n.nspname = 'campusos_internal' "
                        "  AND p.proname = 'purge_expired_research_consumed_events'"
                    )
                )
            ).scalar_one() == 1

        # Downgrade 0037 -> 0035 removes campusos_internal & restores GUC helpers; upgrade -> head
        _run_alembic(migration_url, "downgrade", "20261228_0035")
        async with mig_db.unscoped_session() as s:
            assert (
                await s.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM pg_namespace "
                        "WHERE nspname = 'campusos_internal')"
                    )
                )
            ).scalar_one() is False
            guc_fn_restored = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM pg_proc p "
                        "JOIN pg_namespace n ON n.oid = p.pronamespace "
                        "WHERE n.nspname = 'public' "
                        "  AND p.proname IN "
                        "  ('campusos_res_mark_consumed', 'campusos_res_is_consumed')"
                    )
                )
            ).scalar_one()
            assert guc_fn_restored == 2
        _run_alembic(migration_url, "upgrade", "head")
        async with mig_db.unscoped_session() as s:
            assert (
                await s.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM pg_namespace "
                        "WHERE nspname = 'campusos_internal')"
                    )
                )
            ).scalar_one() is True
            assert (
                await s.execute(
                    text(
                        "SELECT count(*) FROM pg_proc p "
                        "JOIN pg_namespace n ON n.oid = p.pronamespace "
                        "WHERE n.nspname = 'public' "
                        "  AND p.proname IN "
                        "  ('campusos_res_mark_consumed', 'campusos_res_is_consumed')"
                    )
                )
            ).scalar_one() == 0

        # Downgrade 0037 -> 0034 and confirm 0034 helpers/triggers restored, then upgrade -> head
        _run_alembic(migration_url, "downgrade", "20261228_0034")
        async with mig_db.unscoped_session() as s:
            helper_cnt = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM pg_proc "
                        "WHERE proname LIKE 'campusos_res_match_%' "
                        "   OR proname LIKE 'campusos_res_jsonb_%'"
                    )
                )
            ).scalar_one()
            assert helper_cnt == 0
            assert (
                await s.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM pg_namespace "
                        "WHERE nspname = 'campusos_internal')"
                    )
                )
            ).scalar_one() is False
        _run_alembic(migration_url, "upgrade", "head")
        async with mig_db.unscoped_session() as s:
            helper_cnt_up = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM pg_proc "
                        "WHERE proname LIKE 'campusos_res_match_%' "
                        "   OR proname LIKE 'campusos_res_jsonb_%'"
                    )
                )
            ).scalar_one()
            assert helper_cnt_up >= 10
            assert (
                await s.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM pg_tables "
                        "WHERE schemaname = 'campusos_internal' "
                        "  AND tablename = 'research_consumed_events')"
                    )
                )
            ).scalar_one() is True

        # Downgrade 0037 -> 0033 and confirm clean object removal, then upgrade back -> head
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

        # 3. Valid direct SQL insert with exact same-tx history + snapshot audit + PI member
        pi_tm_id = uuid.uuid4()
        hist_id = uuid.uuid4()
        audit_id = uuid.uuid4()
        proj_snap = {
            "project_code": "RES-2026-000001",
            "title": "Distributed Campus Grid",
            "abstract": "Campus microgrid optimization abstract text.",
            "detailed_description": None,
            "internal_notes": None,
            "research_area": "Energy Systems",
            "research_category": "applied_research",
            "department_id": str(w["dept_cs"]),
            "academic_program_id": None,
            "academic_term_id": None,
            "pi_user_id": str(w["fac_cs_id"]),
            "pi_membership_id": str(w["fac_cs_mem"]),
            "pi_employee_id": str(w["fac_emp_id"]),
            "pi_faculty_profile_id": str(w["fac_fp_id"]),
            "start_date": "2026-01-01",
            "planned_end_date": "2026-12-31",
            "actual_completion_date": None,
            "status": "draft",
            "confidentiality_level": "internal",
            "status_reason": None,
        }
        pi_snap = {
            "project_id": str(proj_id),
            "participant_type": "faculty",
            "role_in_project": "principal_investigator",
            "user_id": str(w["fac_cs_id"]),
            "membership_id": str(w["fac_cs_mem"]),
            "employee_id": str(w["fac_emp_id"]),
            "faculty_profile_id": str(w["fac_fp_id"]),
            "student_id": None,
            "external_name": None,
            "external_email": None,
            "external_affiliation": None,
            "external_orcid": None,
            "start_date": "2026-01-01",
            "end_date": None,
            "is_active": True,
            "notes": None,
        }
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
                    "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                    "new_value_json) "
                    "VALUES (:eid, :ta, 'project', :pid, :fac, 'research.project.created', "
                    "CAST(:nv AS jsonb))"
                ),
                {
                    "eid": audit_id,
                    "ta": w["tenant_a"],
                    "pid": proj_id,
                    "fac": w["fac_cs_id"],
                    "nv": json.dumps(proj_snap),
                },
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
                    "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                    "new_value_json) "
                    "VALUES (:eid, :ta, 'team_member', :tmid, :fac, "
                    "'research.team_member.added', CAST(:nv AS jsonb))"
                ),
                {
                    "eid": uuid.uuid4(),
                    "ta": w["tenant_a"],
                    "tmid": pi_tm_id,
                    "fac": w["fac_cs_id"],
                    "nv": json.dumps(pi_snap),
                },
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


def _assert_pg_error(exc: DBAPIError, expected_sqlstate: str, expected_code: str) -> None:
    sqlstate, constraint, msg = _extract_pg_err(exc)
    assert sqlstate == expected_sqlstate, (sqlstate, constraint, msg)
    assert expected_code in msg or constraint == expected_code, (sqlstate, constraint, msg)


@pytest.mark.asyncio
async def test_research_0035_exact_audit_provenance_direct_sql() -> None:
    """
    Direct-SQL (`campusos_app`) provenance verification covering all 6 Research entity
    families, cross-tx isolation, event reuse prevention, multi-mutation tx, rollback,
    savepoints, and revoked membership serialization (`CAMPUSOS-021R`).
    """
    async with _research_env() as (_, app_db, mig_db, _):
        w = await _seed_research_world(mig_db, app_db)
        ctx_a = TenantContext(tenant_id=w["tenant_a"], tenant_slug="alpha-res", source="test")
        ctx_b = TenantContext(tenant_id=w["tenant_b"], tenant_slug="beta-res", source="test")

        proj_id = uuid.uuid4()
        proj_snap_v1 = {
            "project_code": "RES-2026-010001",
            "title": "Provenance Microgrid",
            "abstract": "Initial microgrid research abstract text.",
            "detailed_description": "Phase 1 specification",
            "internal_notes": "Admin confidential note",
            "research_area": "Energy Systems",
            "research_category": "applied_research",
            "department_id": str(w["dept_cs"]),
            "academic_program_id": None,
            "academic_term_id": None,
            "pi_user_id": str(w["fac_cs_id"]),
            "pi_membership_id": str(w["fac_cs_mem"]),
            "pi_employee_id": str(w["fac_emp_id"]),
            "pi_faculty_profile_id": str(w["fac_fp_id"]),
            "start_date": "2026-01-01",
            "planned_end_date": "2027-01-01",
            "actual_completion_date": None,
            "status": "draft",
            "confidentiality_level": "internal",
            "status_reason": None,
        }

        async def _insert_audit(
            s,
            *,
            entity_type: str,
            entity_id: uuid.UUID,
            actor: uuid.UUID,
            action: str,
            prev: dict | None = None,
            new: dict | None = None,
            reason: str | None = None,
            tenant_id: uuid.UUID | None = None,
        ) -> None:
            await s.execute(
                text(
                    "INSERT INTO research_audit_events "
                    "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                    "previous_value_json, new_value_json, reason) "
                    "VALUES (:eid, :tid, :et, :enid, :act, :ac, "
                    "CAST(:pv AS jsonb), CAST(:nv AS jsonb), :rs)"
                ),
                {
                    "eid": uuid.uuid4(),
                    "tid": tenant_id or w["tenant_a"],
                    "et": entity_type,
                    "enid": entity_id,
                    "act": actor,
                    "ac": action,
                    "pv": None if prev is None else json.dumps(prev),
                    "nv": None if new is None else json.dumps(new),
                    "rs": reason,
                },
            )

        async def _insert_proj_base(s, *, pid: uuid.UUID, snap: dict) -> None:
            await s.execute(
                text(
                    "INSERT INTO research_projects "
                    "(id, tenant_id, project_code, title, abstract, detailed_description, "
                    "internal_notes, research_area, research_category, department_id, "
                    "pi_user_id, pi_membership_id, pi_employee_id, pi_faculty_profile_id, "
                    "start_date, planned_end_date, status, confidentiality_level, "
                    "created_by_user_id, updated_by_user_id) "
                    "VALUES (:id, :ta, :code, :title, :abs, :desc, :notes, :area, :cat, "
                    ":dept, :pi, :pimem, :piemp, :pifp, '2026-01-01', '2027-01-01', "
                    "'draft', 'internal', :actor, :actor)"
                ),
                {
                    "id": pid,
                    "ta": w["tenant_a"],
                    "code": snap["project_code"],
                    "title": snap["title"],
                    "abs": snap["abstract"],
                    "desc": snap["detailed_description"],
                    "notes": snap["internal_notes"],
                    "area": snap["research_area"],
                    "cat": snap["research_category"],
                    "dept": w["dept_cs"],
                    "pi": w["fac_cs_id"],
                    "pimem": w["fac_cs_mem"],
                    "piemp": w["fac_emp_id"],
                    "pifp": w["fac_fp_id"],
                    "actor": w["coord_id"],
                },
            )
            await s.execute(
                text(
                    "INSERT INTO research_project_status_history "
                    "(id, tenant_id, project_id, from_status, to_status, actor_user_id) "
                    "VALUES (:hid, :ta, :pid, NULL, 'draft', :actor)"
                ),
                {"hid": uuid.uuid4(), "ta": w["tenant_a"], "pid": pid, "actor": w["coord_id"]},
            )

        # Confirm session user is strictly least-privileged `campusos_app`
        async with app_db.tenant_session(ctx_a) as s:
            role_name = (await s.execute(text("SELECT current_user"))).scalar_one()
            assert role_name == "campusos_app"

        # ------------------------------------------------------------------
        # A. RESEARCH PROJECTS: adversarial matrix & multi-mutation in 1 tx
        # ------------------------------------------------------------------
        # Wrong action on project create rejected & transaction rolled back
        with pytest.raises(DBAPIError) as e_p_act:
            async with app_db.tenant_session(ctx_a) as s:
                await _insert_proj_base(s, pid=proj_id, snap=proj_snap_v1)
                await _insert_audit(
                    s,
                    entity_type="project",
                    entity_id=proj_id,
                    actor=w["coord_id"],
                    action="research.project.wrong_action",
                    new=proj_snap_v1,
                )
        _assert_pg_error(e_p_act.value, "P0001", "RESEARCH_PROJECT_AUDIT_REQUIRED")

        # Verify full tx rollback after deferred failure (0 projects persisted)
        async with app_db.tenant_session(ctx_a) as s:
            assert (
                await s.execute(
                    text("SELECT count(*) FROM research_projects WHERE id = :id"),
                    {"id": proj_id},
                )
            ).scalar_one() == 0

        # Multiple legitimate project mutations in ONE transaction: create (draft) + submit
        proj_snap_sub = {**proj_snap_v1, "status": "submitted"}
        async with app_db.tenant_session(ctx_a) as s:
            await _insert_proj_base(s, pid=proj_id, snap=proj_snap_v1)
            await _insert_audit(
                s,
                entity_type="project",
                entity_id=proj_id,
                actor=w["coord_id"],
                action="research.project.created",
                new=proj_snap_v1,
            )
            await s.execute(
                text(
                    "UPDATE research_projects SET status = 'submitted', "
                    "submitted_at = now(), updated_by_user_id = :act WHERE id = :pid"
                ),
                {"act": w["coord_id"], "pid": proj_id},
            )
            await s.execute(
                text(
                    "INSERT INTO research_project_status_history "
                    "(id, tenant_id, project_id, from_status, to_status, actor_user_id) "
                    "VALUES (:hid, :ta, :pid, 'draft', 'submitted', :act)"
                ),
                {"hid": uuid.uuid4(), "ta": w["tenant_a"], "pid": proj_id, "act": w["coord_id"]},
            )
            await _insert_audit(
                s,
                entity_type="project",
                entity_id=proj_id,
                actor=w["coord_id"],
                action="research.project.submitted",
                prev=proj_snap_v1,
                new=proj_snap_sub,
            )

        # Unrelated same-tx audit event + wrong actor + missing snapshot key all fail
        proj_snap_upd = {**proj_snap_sub, "title": "Tampered Title"}
        with pytest.raises(DBAPIError) as e_p_unrel:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "UPDATE research_projects SET title = 'Tampered Title', "
                        "updated_by_user_id = :act WHERE id = :pid"
                    ),
                    {"act": w["coord_id"], "pid": proj_id},
                )
                await _insert_audit(
                    s,
                    entity_type="project",
                    entity_id=proj_id,
                    actor=w["coord_id"],
                    action="research.project.unrelated_note",
                    prev=proj_snap_sub,
                    new=proj_snap_upd,
                )
        _assert_pg_error(e_p_unrel.value, "P0001", "RESEARCH_PROJECT_AUDIT_REQUIRED")

        with pytest.raises(DBAPIError) as e_p_actor:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "UPDATE research_projects SET abstract = 'Updated abstract content here.', "
                        "updated_by_user_id = :act WHERE id = :pid"
                    ),
                    {"act": w["coord_id"], "pid": proj_id},
                )
                await _insert_audit(
                    s,
                    entity_type="project",
                    entity_id=proj_id,
                    actor=w["admin_id"],  # wrong actor
                    action="research.project.updated",
                    prev=proj_snap_sub,
                    new={**proj_snap_sub, "abstract": "Updated abstract content here."},
                )
        _assert_pg_error(e_p_actor.value, "P0001", "RESEARCH_PROJECT_AUDIT_REQUIRED")

        # Stale previous-transaction audit cannot authorize a new transaction
        with pytest.raises(DBAPIError) as e_p_cross_tx:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "UPDATE research_projects SET research_area = 'Power Electronics', "
                        "updated_by_user_id = :act WHERE id = :pid"
                    ),
                    {"act": w["coord_id"], "pid": proj_id},
                )
        _assert_pg_error(e_p_cross_tx.value, "P0001", "RESEARCH_PROJECT_AUDIT_REQUIRED")

        # Valid transition submitted -> approved -> active before testing suspended reason
        proj_snap_app = {**proj_snap_sub, "status": "approved"}
        proj_snap_act = {**proj_snap_app, "status": "active"}
        async with app_db.tenant_session(ctx_a) as s:
            await s.execute(
                text(
                    "UPDATE research_projects SET status = 'approved', "
                    "approved_at = now(), approved_by_user_id = :act, "
                    "updated_by_user_id = :act WHERE id = :pid"
                ),
                {"act": w["coord_id"], "pid": proj_id},
            )
            await s.execute(
                text(
                    "INSERT INTO research_project_status_history "
                    "(id, tenant_id, project_id, from_status, to_status, actor_user_id) "
                    "VALUES (:hid, :ta, :pid, 'submitted', 'approved', :act)"
                ),
                {"hid": uuid.uuid4(), "ta": w["tenant_a"], "pid": proj_id, "act": w["coord_id"]},
            )
            await _insert_audit(
                s,
                entity_type="project",
                entity_id=proj_id,
                actor=w["coord_id"],
                action="research.project.approved",
                prev=proj_snap_sub,
                new=proj_snap_app,
            )
            await s.execute(
                text(
                    "UPDATE research_projects SET status = 'active', "
                    "activated_at = now(), updated_by_user_id = :act WHERE id = :pid"
                ),
                {"act": w["coord_id"], "pid": proj_id},
            )
            await s.execute(
                text(
                    "INSERT INTO research_project_status_history "
                    "(id, tenant_id, project_id, from_status, to_status, actor_user_id) "
                    "VALUES (:hid, :ta, :pid, 'approved', 'active', :act)"
                ),
                {"hid": uuid.uuid4(), "ta": w["tenant_a"], "pid": proj_id, "act": w["coord_id"]},
            )
            await _insert_audit(
                s,
                entity_type="project",
                entity_id=proj_id,
                actor=w["coord_id"],
                action="research.project.active",
                prev=proj_snap_app,
                new=proj_snap_act,
            )

        # Wrong transition reason in audit vs project fails
        proj_snap_susp = {
            **proj_snap_act,
            "status": "suspended",
            "status_reason": "Audit hold requested",
        }
        with pytest.raises(DBAPIError) as e_p_reason:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "UPDATE research_projects SET status = 'suspended', "
                        "status_reason = 'Audit hold requested', suspended_at = now(), "
                        "updated_by_user_id = :act WHERE id = :pid"
                    ),
                    {"act": w["coord_id"], "pid": proj_id},
                )
                await s.execute(
                    text(
                        "INSERT INTO research_project_status_history "
                        "(id, tenant_id, project_id, from_status, to_status, "
                        "actor_user_id, reason) "
                        "VALUES (:hid, :ta, :pid, 'active', 'suspended', :act, "
                        "'Audit hold requested')"
                    ),
                    {
                        "hid": uuid.uuid4(),
                        "ta": w["tenant_a"],
                        "pid": proj_id,
                        "act": w["coord_id"],
                    },
                )
                await _insert_audit(
                    s,
                    entity_type="project",
                    entity_id=proj_id,
                    actor=w["coord_id"],
                    action="research.project.suspended",
                    prev=proj_snap_act,
                    new=proj_snap_susp,
                    reason="Fabricated reason",  # mismatch
                )
        _assert_pg_error(e_p_reason.value, "P0001", "RESEARCH_PROJECT_AUDIT_REQUIRED")

        # ------------------------------------------------------------------
        # B. RESEARCH TEAM MEMBERS & SAVEPOINT RECOVERY
        # ------------------------------------------------------------------
        tm_id = uuid.uuid4()
        tm_snap_v1 = {
            "project_id": str(proj_id),
            "participant_type": "student",
            "role_in_project": "student_researcher",
            "user_id": str(w["stu_id"]),
            "membership_id": str(w["stu_mem"]),
            "employee_id": None,
            "faculty_profile_id": None,
            "student_id": str(w["stu_rec_id"]),
            "external_name": None,
            "external_email": None,
            "external_affiliation": None,
            "external_orcid": None,
            "start_date": "2026-02-01",
            "end_date": None,
            "is_active": True,
            "notes": None,
        }
        async with app_db.tenant_session(ctx_a) as s:
            await s.execute(
                text(
                    "INSERT INTO research_team_members "
                    "(id, tenant_id, project_id, participant_type, role_in_project, "
                    "user_id, membership_id, student_id, start_date, is_active, "
                    "created_by_user_id, updated_by_user_id) "
                    "VALUES (:id, :ta, :pid, 'student', 'student_researcher', "
                    ":su, :sm, :sr, '2026-02-01', true, :act, :act)"
                ),
                {
                    "id": tm_id,
                    "ta": w["tenant_a"],
                    "pid": proj_id,
                    "su": w["stu_id"],
                    "sm": w["stu_mem"],
                    "sr": w["stu_rec_id"],
                    "act": w["coord_id"],
                },
            )
            await _insert_audit(
                s,
                entity_type="team_member",
                entity_id=tm_id,
                actor=w["coord_id"],
                action="research.team_member.added",
                new=tm_snap_v1,
            )

        # Savepoint recovery + bogus JSONB deactivation attempt + valid deactivation
        tm_snap_v2 = {
            **tm_snap_v1,
            "is_active": False,
            "end_date": "2026-05-01",
            "notes": "Completed semester internship",
        }
        async with app_db.tenant_session(ctx_a) as s:
            sp = await s.begin_nested()
            try:
                await s.execute(
                    text(
                        "UPDATE research_team_members SET is_active = false, "
                        "end_date = '2026-05-01', updated_by_user_id = :act WHERE id = :id"
                    ),
                    {"act": w["coord_id"], "id": tm_id},
                )
                await _insert_audit(
                    s,
                    entity_type="team_member",
                    entity_id=tm_id,
                    actor=w["coord_id"],
                    action="research.team_member.updated",
                    prev=tm_snap_v1,
                    new={**tm_snap_v1, "is_active": True},  # falsified JSON
                )
                await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
                raise AssertionError("Expected deferred failure inside savepoint")
            except DBAPIError as e_sp:
                _assert_pg_error(e_sp, "P0001", "RESEARCH_AUDIT_REQUIRED")
                await sp.rollback()

            # Valid update after savepoint rollback commits cleanly
            await s.execute(
                text(
                    "UPDATE research_team_members SET is_active = false, "
                    "end_date = '2026-05-01', notes = 'Completed semester internship', "
                    "updated_by_user_id = :act WHERE id = :id"
                ),
                {"act": w["coord_id"], "id": tm_id},
            )
            await _insert_audit(
                s,
                entity_type="team_member",
                entity_id=tm_id,
                actor=w["coord_id"],
                action="research.team_member.updated",
                prev=tm_snap_v1,
                new=tm_snap_v2,
            )

        # ------------------------------------------------------------------
        # C. RESEARCH PROPOSALS: create -> submit -> assign -> review_noted -> reject -> revise
        # ------------------------------------------------------------------
        prop_id = uuid.uuid4()
        prop_v1 = {
            "proposal_code": "RPR-2026-010001",
            "project_id": str(proj_id),
            "department_id": str(w["dept_cs"]),
            "submitted_by_user_id": str(w["fac_cs_id"]),
            "title": "Direct SQL Grant Proposal",
            "abstract": "Detailed direct SQL provenance proposal abstract.",
            "research_area": "Energy Systems",
            "estimated_budget": "500000.00",
            "requested_funding_amount": "400000.00",
            "currency": "INR",
            "version_number": 1,
            "status": "draft",
            "assigned_reviewer_user_id": None,
            "assigned_reviewer_membership_id": None,
            "review_decision": None,
            "decision_reason": None,
            "applicant_feedback": None,
            "internal_reviewer_notes": None,
            "decided_by_user_id": None,
        }
        async with app_db.tenant_session(ctx_a) as s:
            await s.execute(
                text(
                    "INSERT INTO research_proposals "
                    "(id, tenant_id, proposal_code, project_id, department_id, "
                    "submitted_by_user_id, submitted_by_membership_id, title, abstract, "
                    "research_area, estimated_budget, requested_funding_amount, currency, "
                    "version_number, status, created_by_user_id, updated_by_user_id) "
                    "VALUES (:id, :ta, :code, :pid, :dept, :sub, :submem, :title, :abs, "
                    ":area, 500000.00, 400000.00, 'INR', 1, 'draft', :sub, :sub)"
                ),
                {
                    "id": prop_id,
                    "ta": w["tenant_a"],
                    "code": prop_v1["proposal_code"],
                    "pid": proj_id,
                    "dept": w["dept_cs"],
                    "sub": w["fac_cs_id"],
                    "submem": w["fac_cs_mem"],
                    "title": prop_v1["title"],
                    "abs": prop_v1["abstract"],
                    "area": prop_v1["research_area"],
                },
            )
            await _insert_audit(
                s,
                entity_type="proposal",
                entity_id=prop_id,
                actor=w["fac_cs_id"],
                action="research.proposal.created",
                new=prop_v1,
            )

        # Submit with mismatched version amount rejected
        prop_sub = {**prop_v1, "status": "submitted"}
        with pytest.raises(DBAPIError) as e_pr_ver:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "UPDATE research_proposals SET status = 'submitted', "
                        "submitted_at = now(), submission_date = CURRENT_DATE, "
                        "updated_by_user_id = :sub WHERE id = :id"
                    ),
                    {"sub": w["fac_cs_id"], "id": prop_id},
                )
                await s.execute(
                    text(
                        "INSERT INTO research_proposal_versions "
                        "(id, tenant_id, proposal_id, version_number, title, abstract, "
                        "research_area, estimated_budget, requested_funding_amount, currency, "
                        "submitted_by_user_id, created_by_user_id) "
                        "VALUES (:vid, :ta, :id, 1, :title, :abs, :area, 500000.00, "
                        "999.00, 'INR', :sub, :sub)"  # tampered version snapshot
                    ),
                    {
                        "vid": uuid.uuid4(),
                        "ta": w["tenant_a"],
                        "id": prop_id,
                        "title": prop_v1["title"],
                        "abs": prop_v1["abstract"],
                        "area": prop_v1["research_area"],
                        "sub": w["fac_cs_id"],
                    },
                )
                await s.execute(
                    text(
                        "INSERT INTO research_proposal_reviews "
                        "(id, tenant_id, proposal_id, version_number, event_type, "
                        "from_status, to_status, actor_user_id) "
                        "VALUES (:rid, :ta, :id, 1, 'submitted', 'draft', 'submitted', :sub)"
                    ),
                    {
                        "rid": uuid.uuid4(),
                        "ta": w["tenant_a"],
                        "id": prop_id,
                        "sub": w["fac_cs_id"],
                    },
                )
                await _insert_audit(
                    s,
                    entity_type="proposal",
                    entity_id=prop_id,
                    actor=w["fac_cs_id"],
                    action="research.proposal.submitted",
                    prev=prop_v1,
                    new=prop_sub,
                )
        _assert_pg_error(e_pr_ver.value, "P0001", "RESEARCH_PROPOSAL_VERSION_REQUIRED")

        # Valid submit -> assign reviewer -> reject (with separated feedback vs internal notes)
        async with app_db.tenant_session(ctx_a) as s:
            await s.execute(
                text(
                    "UPDATE research_proposals SET status = 'submitted', "
                    "submitted_at = now(), submission_date = CURRENT_DATE, "
                    "updated_by_user_id = :sub WHERE id = :id"
                ),
                {"sub": w["fac_cs_id"], "id": prop_id},
            )
            await s.execute(
                text(
                    "INSERT INTO research_proposal_versions "
                    "(id, tenant_id, proposal_id, version_number, title, abstract, "
                    "research_area, estimated_budget, requested_funding_amount, currency, "
                    "submitted_by_user_id, created_by_user_id) "
                    "VALUES (:vid, :ta, :id, 1, :title, :abs, :area, 500000.00, "
                    "400000.00, 'INR', :sub, :sub)"
                ),
                {
                    "vid": uuid.uuid4(),
                    "ta": w["tenant_a"],
                    "id": prop_id,
                    "title": prop_v1["title"],
                    "abs": prop_v1["abstract"],
                    "area": prop_v1["research_area"],
                    "sub": w["fac_cs_id"],
                },
            )
            await s.execute(
                text(
                    "INSERT INTO research_proposal_reviews "
                    "(id, tenant_id, proposal_id, version_number, event_type, "
                    "from_status, to_status, actor_user_id) "
                    "VALUES (:rid, :ta, :id, 1, 'submitted', 'draft', 'submitted', :sub)"
                ),
                {"rid": uuid.uuid4(), "ta": w["tenant_a"], "id": prop_id, "sub": w["fac_cs_id"]},
            )
            await _insert_audit(
                s,
                entity_type="proposal",
                entity_id=prop_id,
                actor=w["fac_cs_id"],
                action="research.proposal.submitted",
                prev=prop_v1,
                new=prop_sub,
            )

        # Assign reviewer with wrong actor on review log fails
        prop_rev = {
            **prop_sub,
            "status": "under_review",
            "assigned_reviewer_user_id": str(w["coord_id"]),
            "assigned_reviewer_membership_id": str(w["coord_mem"]),
        }
        with pytest.raises(DBAPIError) as e_pr_rev_act:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "UPDATE research_proposals SET status = 'under_review', "
                        "assigned_reviewer_user_id = :rev, "
                        "assigned_reviewer_membership_id = :rmem, "
                        "updated_by_user_id = :hod WHERE id = :id"
                    ),
                    {
                        "rev": w["coord_id"],
                        "rmem": w["coord_mem"],
                        "hod": w["hod_cs_id"],
                        "id": prop_id,
                    },
                )
                await s.execute(
                    text(
                        "INSERT INTO research_proposal_reviews "
                        "(id, tenant_id, proposal_id, version_number, event_type, "
                        "from_status, to_status, reviewer_user_id, actor_user_id) "
                        "VALUES (:rid, :ta, :id, 1, 'reviewer_assigned', 'submitted', "
                        "'under_review', :rev, :wrong_actor)"
                    ),
                    {
                        "rid": uuid.uuid4(),
                        "ta": w["tenant_a"],
                        "id": prop_id,
                        "rev": w["coord_id"],
                        "wrong_actor": w["coord_id"],  # mismatch vs hod_cs_id
                    },
                )
                await _insert_audit(
                    s,
                    entity_type="proposal",
                    entity_id=prop_id,
                    actor=w["hod_cs_id"],
                    action="research.proposal.reviewer_assigned",
                    prev=prop_sub,
                    new=prop_rev,
                )
        _assert_pg_error(e_pr_rev_act.value, "P0001", "RESEARCH_PROPOSAL_REVIEW_LOG_REQUIRED")

        # Valid assign reviewer -> reject -> revise in sequence
        async with app_db.tenant_session(ctx_a) as s:
            await s.execute(
                text(
                    "UPDATE research_proposals SET status = 'under_review', "
                    "assigned_reviewer_user_id = :rev, assigned_reviewer_membership_id = :rmem, "
                    "updated_by_user_id = :hod WHERE id = :id"
                ),
                {
                    "rev": w["coord_id"],
                    "rmem": w["coord_mem"],
                    "hod": w["hod_cs_id"],
                    "id": prop_id,
                },
            )
            await s.execute(
                text(
                    "INSERT INTO research_proposal_reviews "
                    "(id, tenant_id, proposal_id, version_number, event_type, "
                    "from_status, to_status, reviewer_user_id, actor_user_id) "
                    "VALUES (:rid, :ta, :id, 1, 'reviewer_assigned', 'submitted', "
                    "'under_review', :rev, :hod)"
                ),
                {
                    "rid": uuid.uuid4(),
                    "ta": w["tenant_a"],
                    "id": prop_id,
                    "rev": w["coord_id"],
                    "hod": w["hod_cs_id"],
                },
            )
            await _insert_audit(
                s,
                entity_type="proposal",
                entity_id=prop_id,
                actor=w["hod_cs_id"],
                action="research.proposal.reviewer_assigned",
                prev=prop_sub,
                new=prop_rev,
            )

        # ------------------------------------------------------------------
        # D. FUNDING AWARDS & ALLOCATIONS
        # ------------------------------------------------------------------
        award_id = uuid.uuid4()
        aw_snap_v1 = {
            "award_code": "RFA-2026-010001",
            "project_id": str(proj_id),
            "proposal_id": str(prop_id),
            "department_id": str(w["dept_cs"]),
            "funding_source": "DST Provenance Grant",
            "funding_type": "government_grant",
            "sponsor_name": "DST India",
            "award_reference_number": "DST-PROV-001",
            "awarded_amount": "250000.00",
            "currency": "INR",
            "start_date": "2026-03-01",
            "end_date": "2027-02-28",
            "status": "active",
            "finance_cost_center_code": "CC-101",
            "notes": None,
        }
        # Wrong entity_id in award audit rejected
        with pytest.raises(DBAPIError) as e_aw_eid:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "INSERT INTO research_funding_awards "
                        "(id, tenant_id, award_code, project_id, proposal_id, department_id, "
                        "funding_source, funding_type, sponsor_name, award_reference_number, "
                        "normalized_award_ref, awarded_amount, currency, start_date, end_date, "
                        "status, finance_cost_center_code, created_by_user_id, updated_by_user_id) "
                        "VALUES (:id, :ta, :code, :pid, :prid, :dept, :src, 'government_grant', "
                        ":spn, 'DST-PROV-001', 'DST-PROV-001', 250000.00, 'INR', "
                        "'2026-03-01', '2027-02-28', 'active', 'CC-101', :act, :act)"
                    ),
                    {
                        "id": award_id,
                        "ta": w["tenant_a"],
                        "code": aw_snap_v1["award_code"],
                        "pid": proj_id,
                        "prid": prop_id,
                        "dept": w["dept_cs"],
                        "src": aw_snap_v1["funding_source"],
                        "spn": aw_snap_v1["sponsor_name"],
                        "act": w["coord_id"],
                    },
                )
                await _insert_audit(
                    s,
                    entity_type="funding_award",
                    entity_id=uuid.uuid4(),  # wrong entity_id
                    actor=w["coord_id"],
                    action="research.funding_award.created",
                    new=aw_snap_v1,
                )
        _assert_pg_error(e_aw_eid.value, "P0001", "RESEARCH_AUDIT_REQUIRED")

        async with app_db.tenant_session(ctx_a) as s:
            await s.execute(
                text(
                    "INSERT INTO research_funding_awards "
                    "(id, tenant_id, award_code, project_id, proposal_id, department_id, "
                    "funding_source, funding_type, sponsor_name, award_reference_number, "
                    "normalized_award_ref, awarded_amount, currency, start_date, end_date, "
                    "status, finance_cost_center_code, created_by_user_id, updated_by_user_id) "
                    "VALUES (:id, :ta, :code, :pid, :prid, :dept, :src, 'government_grant', "
                    ":spn, 'DST-PROV-001', 'DST-PROV-001', 250000.00, 'INR', "
                    "'2026-03-01', '2027-02-28', 'active', 'CC-101', :act, :act)"
                ),
                {
                    "id": award_id,
                    "ta": w["tenant_a"],
                    "code": aw_snap_v1["award_code"],
                    "pid": proj_id,
                    "prid": prop_id,
                    "dept": w["dept_cs"],
                    "src": aw_snap_v1["funding_source"],
                    "spn": aw_snap_v1["sponsor_name"],
                    "act": w["coord_id"],
                },
            )
            await _insert_audit(
                s,
                entity_type="funding_award",
                entity_id=award_id,
                actor=w["coord_id"],
                action="research.funding_award.created",
                new=aw_snap_v1,
            )

        alloc_id = uuid.uuid4()
        al_snap_v1 = {
            "award_id": str(award_id),
            "budget_head": "equipment",
            "description": "Cluster nodes",
            "fiscal_year": "2026-27",
            "allocated_amount": "150000.00",
            "utilized_amount": "0.00",
            "currency": "INR",
            "status": "active",
        }
        async with app_db.tenant_session(ctx_a) as s:
            await s.execute(
                text(
                    "INSERT INTO research_funding_allocations "
                    "(id, tenant_id, award_id, budget_head, description, fiscal_year, "
                    "allocated_amount, utilized_amount, currency, status, "
                    "created_by_user_id, updated_by_user_id) "
                    "VALUES (:id, :ta, :aid, 'equipment', 'Cluster nodes', '2026-27', "
                    "150000.00, 0.00, 'INR', 'active', :act, :act)"
                ),
                {"id": alloc_id, "ta": w["tenant_a"], "aid": award_id, "act": w["coord_id"]},
            )
            await _insert_audit(
                s,
                entity_type="funding_allocation",
                entity_id=alloc_id,
                actor=w["coord_id"],
                action="research.funding_allocation.created",
                new=al_snap_v1,
            )

        # Cross-tenant allocation audit cannot satisfy Tenant Alpha
        with pytest.raises(DBAPIError) as e_al_xt:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "UPDATE research_funding_allocations SET utilized_amount = 50000.00, "
                        "updated_by_user_id = :act WHERE id = :id"
                    ),
                    {"act": w["coord_id"], "id": alloc_id},
                )
                await _insert_audit(
                    s,
                    entity_type="funding_allocation",
                    entity_id=alloc_id,
                    actor=w["coord_id"],
                    action="research.funding_allocation.updated",
                    prev=al_snap_v1,
                    new={**al_snap_v1, "utilized_amount": "50000.00"},
                    tenant_id=w["tenant_b"],
                )
        # RLS on research_audit_events blocks inserting tenant_b row under ctx_a!
        _assert_pg_error(e_al_xt.value, "42501", "research_audit_events")

        # ------------------------------------------------------------------
        # E. MILESTONES: reuse attack prevention & exact reason verification
        # ------------------------------------------------------------------
        mile_id = uuid.uuid4()
        m_snap_v1 = {
            "project_id": str(proj_id),
            "title": "Deliverable Zero",
            "description": None,
            "responsible_member_id": None,
            "planned_due_date": "2026-08-01",
            "actual_completion_date": None,
            "status": "pending",
            "submission_state": "not_submitted",
            "deliverable_description": None,
            "evidence_reference_code": None,
            "evidence_summary": None,
            "review_feedback": None,
            "submitted_by_user_id": None,
            "reviewed_by_user_id": None,
        }
        async with app_db.tenant_session(ctx_a) as s:
            await s.execute(
                text(
                    "INSERT INTO research_milestones "
                    "(id, tenant_id, project_id, title, planned_due_date, status, "
                    "submission_state, created_by_user_id, updated_by_user_id) "
                    "VALUES (:id, :ta, :pid, 'Deliverable Zero', '2026-08-01', "
                    "'pending', 'not_submitted', :act, :act)"
                ),
                {"id": mile_id, "ta": w["tenant_a"], "pid": proj_id, "act": w["coord_id"]},
            )
            await _insert_audit(
                s,
                entity_type="milestone",
                entity_id=mile_id,
                actor=w["coord_id"],
                action="research.milestone.created",
                new=m_snap_v1,
            )

        # Event reuse attack: two identical milestone updates in ONE tx with ONLY 1 audit event
        with pytest.raises(DBAPIError) as e_reuse:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "UPDATE research_milestones SET description = 'D1', "
                        "updated_by_user_id = :act WHERE id = :id"
                    ),
                    {"act": w["coord_id"], "id": mile_id},
                )
                await s.execute(
                    text(
                        "UPDATE research_milestones SET description = 'D1', "
                        "updated_by_user_id = :act WHERE id = :id"
                    ),
                    {"act": w["coord_id"], "id": mile_id},
                )
                await _insert_audit(
                    s,
                    entity_type="milestone",
                    entity_id=mile_id,
                    actor=w["coord_id"],
                    action="research.milestone.updated",
                    prev={**m_snap_v1, "description": "D1"},
                    new={**m_snap_v1, "description": "D1"},
                )
        _assert_pg_error(e_reuse.value, "P0001", "RESEARCH_AUDIT_REQUIRED")

        # Valid submit + wrong action ('updated' instead of 'approved') on review fails
        m_snap_sub = {
            **m_snap_v1,
            "status": "submitted",
            "submission_state": "submitted",
            "deliverable_description": "Full evaluation package",
            "evidence_reference_code": "DOC-2026-99",
            "submitted_by_user_id": str(w["fac_cs_id"]),
        }
        async with app_db.tenant_session(ctx_a) as s:
            await s.execute(
                text(
                    "UPDATE research_milestones SET status = 'submitted', "
                    "submission_state = 'submitted', deliverable_description = "
                    "'Full evaluation package', evidence_reference_code = 'DOC-2026-99', "
                    "submitted_at = now(), submitted_by_user_id = :fac, "
                    "updated_by_user_id = :fac WHERE id = :id"
                ),
                {"fac": w["fac_cs_id"], "id": mile_id},
            )
            await _insert_audit(
                s,
                entity_type="milestone",
                entity_id=mile_id,
                actor=w["fac_cs_id"],
                action="research.milestone.submitted",
                prev=m_snap_v1,
                new=m_snap_sub,
            )

        m_snap_app = {
            **m_snap_sub,
            "status": "completed",
            "submission_state": "approved",
            "actual_completion_date": "2026-06-15",
            "review_feedback": "Verified deliverables",
            "reviewed_by_user_id": str(w["coord_id"]),
        }
        with pytest.raises(DBAPIError) as e_m_act:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "UPDATE research_milestones SET status = 'completed', "
                        "submission_state = 'approved', actual_completion_date = '2026-06-15', "
                        "review_feedback = 'Verified deliverables', reviewed_at = now(), "
                        "reviewed_by_user_id = :act, updated_by_user_id = :act WHERE id = :id"
                    ),
                    {"act": w["coord_id"], "id": mile_id},
                )
                await _insert_audit(
                    s,
                    entity_type="milestone",
                    entity_id=mile_id,
                    actor=w["coord_id"],
                    action="research.milestone.updated",  # wrong action
                    prev=m_snap_sub,
                    new=m_snap_app,
                    reason="Verified deliverables",
                )
        _assert_pg_error(e_m_act.value, "P0001", "RESEARCH_AUDIT_REQUIRED")

        # ------------------------------------------------------------------
        # F. PUBLICATIONS: DOI never auto-verifies + revoked role checks
        # ------------------------------------------------------------------
        pub_id = uuid.uuid4()
        pub_snap_v1 = {
            "output_code": "ROP-2026-010001",
            "project_id": str(proj_id),
            "department_id": str(w["dept_cs"]),
            "title": "Direct SQL Provenance Paper",
            "output_type": "journal_article",
            "publication_date": "2026-07-01",
            "publication_year": 2026,
            "doi": "10.1000/prov.2026.1",
            "external_identifier": None,
            "venue_name": "CampusOS Journal",
            "publisher": "IEEE",
            "volume_issue_pages": None,
            "public_summary": None,
            "is_public_metadata": True,
            "internal_notes": None,
            "verification_status": "unverified",
            "verification_notes": None,
            "verified_by_user_id": None,
        }
        async with app_db.tenant_session(ctx_a) as s:
            await s.execute(
                text(
                    "INSERT INTO research_publications "
                    "(id, tenant_id, output_code, project_id, department_id, title, "
                    "output_type, publication_date, publication_year, doi, normalized_doi, "
                    "venue_name, publisher, is_public_metadata, verification_status, "
                    "created_by_user_id, updated_by_user_id) "
                    "VALUES (:id, :ta, :code, :pid, :dept, :title, 'journal_article', "
                    "'2026-07-01', 2026, '10.1000/prov.2026.1', '10.1000/prov.2026.1', "
                    "'CampusOS Journal', 'IEEE', true, 'unverified', :fac, :fac)"
                ),
                {
                    "id": pub_id,
                    "ta": w["tenant_a"],
                    "code": pub_snap_v1["output_code"],
                    "pid": proj_id,
                    "dept": w["dept_cs"],
                    "title": pub_snap_v1["title"],
                    "fac": w["fac_cs_id"],
                },
            )
            await _insert_audit(
                s,
                entity_type="publication",
                entity_id=pub_id,
                actor=w["fac_cs_id"],
                action="research.publication.created",
                new=pub_snap_v1,
            )

        # Publication verified with wrong verification_notes reason fails
        pub_snap_ver = {
            **pub_snap_v1,
            "verification_status": "verified",
            "verification_notes": "Confirmed DOI",
            "verified_by_user_id": str(w["coord_id"]),
        }
        with pytest.raises(DBAPIError) as e_pub_rs:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "UPDATE research_publications SET verification_status = 'verified', "
                        "verification_notes = 'Confirmed DOI', verified_by_user_id = :act, "
                        "verified_at = now(), updated_by_user_id = :act WHERE id = :id"
                    ),
                    {"act": w["coord_id"], "id": pub_id},
                )
                await _insert_audit(
                    s,
                    entity_type="publication",
                    entity_id=pub_id,
                    actor=w["coord_id"],
                    action="research.publication.verified",
                    prev=pub_snap_v1,
                    new=pub_snap_ver,
                    reason="Mismatched verification reason",
                )
        _assert_pg_error(e_pub_rs.value, "P0001", "RESEARCH_AUDIT_REQUIRED")

        # Valid verification succeeds
        async with app_db.tenant_session(ctx_a) as s:
            await s.execute(
                text(
                    "UPDATE research_publications SET verification_status = 'verified', "
                    "verification_notes = 'Confirmed DOI', verified_by_user_id = :act, "
                    "verified_at = now(), updated_by_user_id = :act WHERE id = :id"
                ),
                {"act": w["coord_id"], "id": pub_id},
            )
            await _insert_audit(
                s,
                entity_type="publication",
                entity_id=pub_id,
                actor=w["coord_id"],
                action="research.publication.verified",
                prev=pub_snap_v1,
                new=pub_snap_ver,
                reason="Confirmed DOI",
            )

        # Revoking Coordinator's role assignment immediately blocks direct-SQL mutations
        async with app_db.tenant_session(ctx_a) as s:
            await s.execute(
                text(
                    "UPDATE membership_role_assignments SET revoked_at = now() "
                    "WHERE membership_id = :cmem AND revoked_at IS NULL"
                ),
                {"cmem": w["coord_mem"]},
            )
        with pytest.raises(DBAPIError) as e_revoked:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "UPDATE research_projects SET title = 'After Revocation', "
                        "updated_by_user_id = :act WHERE id = :pid"
                    ),
                    {"act": w["coord_id"], "pid": proj_id},
                )
        _assert_pg_error(e_revoked.value, "P0001", "RESEARCH_ACTOR_PERMISSION_DENIED")

        # Beta Coordinator cannot spoof audit row into Alpha or read Alpha rows
        async with app_db.tenant_session(ctx_b) as sb:
            assert (
                await sb.execute(text("SELECT count(*) FROM research_projects"))
            ).scalar_one() == 0


@pytest.mark.asyncio
async def test_research_0036_tamper_resistant_consumption_direct_sql() -> None:
    """
    Adversarial direct-SQL (`campusos_app`) verification for `CAMPUSOS-021S`:
    - Custom GUC tampering (`SET LOCAL` / `set_config` clearing, bogus UUIDs, appending,
      restoring prior values) cannot allow audit/history/version/review event reuse.
    - Event reuse is rejected across all 6 Research entity families plus
      `research_project_status_history`, `research_proposal_versions`, and
      `research_proposal_reviews`.
    - `campusos_app` is denied direct access to `campusos_internal.research_consumed_events`,
      `campusos_internal.claim_research_event`, and `SECURITY DEFINER` trigger functions,
      and legacy GUC helper functions no longer exist.
    - Transaction rollback, savepoint rollback (`SAVEPOINT` + `SET CONSTRAINTS ALL IMMEDIATE`),
      multi-transaction distinct events, and concurrent cross-tx isolation behave accurately.
    """
    async with _research_env() as (_, app_db, mig_db, _):
        w = await _seed_research_world(mig_db, app_db)
        ctx_a = TenantContext(tenant_id=w["tenant_a"], tenant_slug="alpha-res", source="test")

        async def _insert_audit(
            s,
            *,
            entity_type: str,
            entity_id: uuid.UUID,
            actor: uuid.UUID,
            action: str,
            prev: dict | None = None,
            new: dict | None = None,
            reason: str | None = None,
        ) -> uuid.UUID:
            eid = uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO research_audit_events "
                    "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                    "previous_value_json, new_value_json, reason) "
                    "VALUES (:eid, :tid, :et, :enid, :act, :ac, "
                    "CAST(:pv AS jsonb), CAST(:nv AS jsonb), :rs)"
                ),
                {
                    "eid": eid,
                    "tid": w["tenant_a"],
                    "et": entity_type,
                    "enid": entity_id,
                    "act": actor,
                    "ac": action,
                    "pv": None if prev is None else json.dumps(prev),
                    "nv": None if new is None else json.dumps(new),
                    "rs": reason,
                },
            )
            return eid

        # Seed baseline valid objects for all 6 entity families
        proj_id = uuid.uuid4()
        proj_v1 = {
            "project_code": "RES-2026-021001",
            "title": "Consumption Hardened Lab",
            "abstract": "Tamper-resistant audit consumption abstract.",
            "detailed_description": "Phase 1",
            "internal_notes": None,
            "research_area": "Distributed Systems",
            "research_category": "applied_research",
            "department_id": str(w["dept_cs"]),
            "academic_program_id": None,
            "academic_term_id": None,
            "pi_user_id": str(w["fac_cs_id"]),
            "pi_membership_id": str(w["fac_cs_mem"]),
            "pi_employee_id": str(w["fac_emp_id"]),
            "pi_faculty_profile_id": str(w["fac_fp_id"]),
            "start_date": "2026-01-01",
            "planned_end_date": "2027-01-01",
            "actual_completion_date": None,
            "status": "draft",
            "confidentiality_level": "internal",
            "status_reason": None,
        }
        tm_id = uuid.uuid4()
        tm_v1 = {
            "project_id": str(proj_id),
            "participant_type": "student",
            "role_in_project": "student_researcher",
            "user_id": str(w["stu_id"]),
            "membership_id": str(w["stu_mem"]),
            "employee_id": None,
            "faculty_profile_id": None,
            "student_id": str(w["stu_rec_id"]),
            "external_name": None,
            "external_email": None,
            "external_affiliation": None,
            "external_orcid": None,
            "start_date": "2026-02-01",
            "end_date": None,
            "is_active": True,
            "notes": None,
        }
        prop_id = uuid.uuid4()
        prop_v1 = {
            "proposal_code": "RPR-2026-021001",
            "project_id": str(proj_id),
            "department_id": str(w["dept_cs"]),
            "submitted_by_user_id": str(w["fac_cs_id"]),
            "title": "Tamper-Resistant Proposal",
            "abstract": "Proposal abstract for 021S verification.",
            "research_area": "Distributed Systems",
            "estimated_budget": "200000.00",
            "requested_funding_amount": "150000.00",
            "currency": "INR",
            "version_number": 1,
            "status": "draft",
            "assigned_reviewer_user_id": None,
            "assigned_reviewer_membership_id": None,
            "review_decision": None,
            "decision_reason": None,
            "applicant_feedback": None,
            "internal_reviewer_notes": None,
            "decided_by_user_id": None,
        }
        award_id = uuid.uuid4()
        aw_v1 = {
            "award_code": "RFA-2026-021001",
            "project_id": str(proj_id),
            "proposal_id": str(prop_id),
            "department_id": str(w["dept_cs"]),
            "funding_source": "DST Security Grant",
            "funding_type": "government_grant",
            "sponsor_name": "DST India",
            "award_reference_number": "DST-021S-001",
            "awarded_amount": "150000.00",
            "currency": "INR",
            "start_date": "2026-03-01",
            "end_date": "2027-02-28",
            "status": "active",
            "finance_cost_center_code": "CC-021S",
            "notes": None,
        }
        alloc_id = uuid.uuid4()
        al_v1 = {
            "award_id": str(award_id),
            "budget_head": "equipment",
            "description": "Compute node",
            "fiscal_year": "2026-27",
            "allocated_amount": "100000.00",
            "utilized_amount": "0.00",
            "currency": "INR",
            "status": "active",
        }
        mile_id = uuid.uuid4()
        m_v1 = {
            "project_id": str(proj_id),
            "title": "021S Milestone",
            "description": None,
            "responsible_member_id": None,
            "planned_due_date": "2026-09-01",
            "actual_completion_date": None,
            "status": "pending",
            "submission_state": "not_submitted",
            "deliverable_description": None,
            "evidence_reference_code": None,
            "evidence_summary": None,
            "review_feedback": None,
            "submitted_by_user_id": None,
            "reviewed_by_user_id": None,
        }
        pub_id = uuid.uuid4()
        pub_v1 = {
            "output_code": "ROP-2026-021001",
            "project_id": str(proj_id),
            "department_id": str(w["dept_cs"]),
            "title": "021S Provenance Paper",
            "output_type": "journal_article",
            "publication_date": "2026-08-01",
            "publication_year": 2026,
            "doi": "10.1000/021s.2026.1",
            "external_identifier": None,
            "venue_name": "Systems Security",
            "publisher": "ACM",
            "volume_issue_pages": None,
            "public_summary": None,
            "is_public_metadata": True,
            "internal_notes": None,
            "verification_status": "unverified",
            "verification_notes": None,
            "verified_by_user_id": None,
        }

        async with app_db.tenant_session(ctx_a) as s:
            await s.execute(
                text(
                    "INSERT INTO research_projects "
                    "(id, tenant_id, project_code, title, abstract, detailed_description, "
                    "research_area, research_category, department_id, pi_user_id, "
                    "pi_membership_id, pi_employee_id, pi_faculty_profile_id, start_date, "
                    "planned_end_date, status, confidentiality_level, "
                    "created_by_user_id, updated_by_user_id) "
                    "VALUES (:id, :ta, :code, :title, :abs, :desc, :area, 'applied_research', "
                    ":dept, :pi, :pimem, :piemp, :pifp, '2026-01-01', '2027-01-01', "
                    "'draft', 'internal', :act, :act)"
                ),
                {
                    "id": proj_id,
                    "ta": w["tenant_a"],
                    "code": proj_v1["project_code"],
                    "title": proj_v1["title"],
                    "abs": proj_v1["abstract"],
                    "desc": proj_v1["detailed_description"],
                    "area": proj_v1["research_area"],
                    "dept": w["dept_cs"],
                    "pi": w["fac_cs_id"],
                    "pimem": w["fac_cs_mem"],
                    "piemp": w["fac_emp_id"],
                    "pifp": w["fac_fp_id"],
                    "act": w["coord_id"],
                },
            )
            await s.execute(
                text(
                    "INSERT INTO research_project_status_history "
                    "(id, tenant_id, project_id, from_status, to_status, actor_user_id) "
                    "VALUES (:hid, :ta, :pid, NULL, 'draft', :act)"
                ),
                {"hid": uuid.uuid4(), "ta": w["tenant_a"], "pid": proj_id, "act": w["coord_id"]},
            )
            await _insert_audit(
                s,
                entity_type="project",
                entity_id=proj_id,
                actor=w["coord_id"],
                action="research.project.created",
                new=proj_v1,
            )

            await s.execute(
                text(
                    "INSERT INTO research_team_members "
                    "(id, tenant_id, project_id, participant_type, role_in_project, "
                    "user_id, membership_id, student_id, start_date, is_active, "
                    "created_by_user_id, updated_by_user_id) "
                    "VALUES (:id, :ta, :pid, 'student', 'student_researcher', "
                    ":su, :sm, :sr, '2026-02-01', true, :act, :act)"
                ),
                {
                    "id": tm_id,
                    "ta": w["tenant_a"],
                    "pid": proj_id,
                    "su": w["stu_id"],
                    "sm": w["stu_mem"],
                    "sr": w["stu_rec_id"],
                    "act": w["coord_id"],
                },
            )
            await _insert_audit(
                s,
                entity_type="team_member",
                entity_id=tm_id,
                actor=w["coord_id"],
                action="research.team_member.added",
                new=tm_v1,
            )

            await s.execute(
                text(
                    "INSERT INTO research_proposals "
                    "(id, tenant_id, proposal_code, project_id, department_id, "
                    "submitted_by_user_id, submitted_by_membership_id, title, abstract, "
                    "research_area, estimated_budget, requested_funding_amount, currency, "
                    "version_number, status, created_by_user_id, updated_by_user_id) "
                    "VALUES (:id, :ta, :code, :pid, :dept, :sub, :submem, :title, :abs, "
                    ":area, 200000.00, 150000.00, 'INR', 1, 'draft', :sub, :sub)"
                ),
                {
                    "id": prop_id,
                    "ta": w["tenant_a"],
                    "code": prop_v1["proposal_code"],
                    "pid": proj_id,
                    "dept": w["dept_cs"],
                    "sub": w["fac_cs_id"],
                    "submem": w["fac_cs_mem"],
                    "title": prop_v1["title"],
                    "abs": prop_v1["abstract"],
                    "area": prop_v1["research_area"],
                },
            )
            await _insert_audit(
                s,
                entity_type="proposal",
                entity_id=prop_id,
                actor=w["fac_cs_id"],
                action="research.proposal.created",
                new=prop_v1,
            )

            await s.execute(
                text(
                    "INSERT INTO research_funding_awards "
                    "(id, tenant_id, award_code, project_id, proposal_id, department_id, "
                    "funding_source, funding_type, sponsor_name, award_reference_number, "
                    "normalized_award_ref, awarded_amount, currency, start_date, end_date, "
                    "status, finance_cost_center_code, created_by_user_id, updated_by_user_id) "
                    "VALUES (:id, :ta, :code, :pid, :prid, :dept, :src, 'government_grant', "
                    "'DST India', 'DST-021S-001', 'DST-021S-001', 150000.00, 'INR', "
                    "'2026-03-01', '2027-02-28', 'active', 'CC-021S', :act, :act)"
                ),
                {
                    "id": award_id,
                    "ta": w["tenant_a"],
                    "code": aw_v1["award_code"],
                    "pid": proj_id,
                    "prid": prop_id,
                    "dept": w["dept_cs"],
                    "src": aw_v1["funding_source"],
                    "act": w["coord_id"],
                },
            )
            await _insert_audit(
                s,
                entity_type="funding_award",
                entity_id=award_id,
                actor=w["coord_id"],
                action="research.funding_award.created",
                new=aw_v1,
            )

            await s.execute(
                text(
                    "INSERT INTO research_funding_allocations "
                    "(id, tenant_id, award_id, budget_head, description, fiscal_year, "
                    "allocated_amount, utilized_amount, currency, status, "
                    "created_by_user_id, updated_by_user_id) "
                    "VALUES (:id, :ta, :aid, 'equipment', 'Compute node', '2026-27', "
                    "100000.00, 0.00, 'INR', 'active', :act, :act)"
                ),
                {"id": alloc_id, "ta": w["tenant_a"], "aid": award_id, "act": w["coord_id"]},
            )
            await _insert_audit(
                s,
                entity_type="funding_allocation",
                entity_id=alloc_id,
                actor=w["coord_id"],
                action="research.funding_allocation.created",
                new=al_v1,
            )

            await s.execute(
                text(
                    "INSERT INTO research_milestones "
                    "(id, tenant_id, project_id, title, planned_due_date, status, "
                    "submission_state, created_by_user_id, updated_by_user_id) "
                    "VALUES (:id, :ta, :pid, '021S Milestone', '2026-09-01', "
                    "'pending', 'not_submitted', :act, :act)"
                ),
                {"id": mile_id, "ta": w["tenant_a"], "pid": proj_id, "act": w["coord_id"]},
            )
            await _insert_audit(
                s,
                entity_type="milestone",
                entity_id=mile_id,
                actor=w["coord_id"],
                action="research.milestone.created",
                new=m_v1,
            )

            await s.execute(
                text(
                    "INSERT INTO research_publications "
                    "(id, tenant_id, output_code, project_id, department_id, title, "
                    "output_type, publication_date, publication_year, doi, normalized_doi, "
                    "venue_name, publisher, is_public_metadata, verification_status, "
                    "created_by_user_id, updated_by_user_id) "
                    "VALUES (:id, :ta, :code, :pid, :dept, :title, 'journal_article', "
                    "'2026-08-01', 2026, '10.1000/021s.2026.1', '10.1000/021s.2026.1', "
                    "'Systems Security', 'ACM', true, 'unverified', :fac, :fac)"
                ),
                {
                    "id": pub_id,
                    "ta": w["tenant_a"],
                    "code": pub_v1["output_code"],
                    "pid": proj_id,
                    "dept": w["dept_cs"],
                    "title": pub_v1["title"],
                    "fac": w["fac_cs_id"],
                },
            )
            await _insert_audit(
                s,
                entity_type="publication",
                entity_id=pub_id,
                actor=w["fac_cs_id"],
                action="research.publication.created",
                new=pub_v1,
            )

        # ------------------------------------------------------------------
        # 5A. GUC tampering attempts as campusos_app cannot reset consumption
        # ------------------------------------------------------------------
        bogus_uuid = str(uuid.uuid4())
        proj_upd_snap = {**proj_v1, "title": "GUC Tamper Attempt"}
        with pytest.raises(DBAPIError) as e_guc:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "UPDATE research_projects SET title = 'GUC Tamper Attempt', "
                        "updated_by_user_id = :act WHERE id = :pid"
                    ),
                    {"act": w["coord_id"], "pid": proj_id},
                )
                first_eid = await _insert_audit(
                    s,
                    entity_type="project",
                    entity_id=proj_id,
                    actor=w["coord_id"],
                    action="research.project.updated",
                    prev=proj_v1,
                    new=proj_upd_snap,
                )
                # Force deferred trigger to run & consume `first_eid` before tampering GUCs
                await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
                # Tamper all four legacy GUC variables via both SET LOCAL and set_config()
                for guc in (
                    "campusos.consumed_res_audit_ids",
                    "campusos.consumed_res_proj_hist_ids",
                    "campusos.consumed_res_prop_ver_ids",
                    "campusos.consumed_res_prop_rev_ids",
                ):
                    await s.execute(text(f"SET LOCAL {guc} = ''"))
                    await s.execute(
                        text("SELECT set_config(:guc, :val, true)"),
                        {"guc": guc, "val": bogus_uuid},
                    )
                    await s.execute(
                        text("SELECT set_config(:guc, :val, true)"),
                        {"guc": guc, "val": f"{bogus_uuid},{first_eid}"},
                    )
                    await s.execute(
                        text("SELECT set_config(:guc, '', true)"),
                        {"guc": guc},
                    )
                # Second identical mutation trying to reuse `first_eid`
                await s.execute(
                    text(
                        "UPDATE research_projects SET title = 'GUC Tamper Attempt', "
                        "updated_by_user_id = :act WHERE id = :pid"
                    ),
                    {"act": w["coord_id"], "pid": proj_id},
                )
        _assert_pg_error(e_guc.value, "P0001", "RESEARCH_PROJECT_AUDIT_REQUIRED")

        # Transaction rollback verified: title remains unchanged
        async with app_db.tenant_session(ctx_a) as s:
            title_now = (
                await s.execute(
                    text("SELECT title FROM research_projects WHERE id = :pid"),
                    {"pid": proj_id},
                )
            ).scalar_one()
            assert title_now == "Consumption Hardened Lab"

        # ------------------------------------------------------------------
        # 5B. Event reuse rejected across ALL 6 entity families + history/ver/review
        # ------------------------------------------------------------------
        # 1a. Project audit reuse (2 updates, 1 audit)
        with pytest.raises(DBAPIError) as e_p_reuse:
            async with app_db.tenant_session(ctx_a) as s:
                for _ in range(2):
                    await s.execute(
                        text(
                            "UPDATE research_projects SET detailed_description = 'Phase X', "
                            "updated_by_user_id = :act WHERE id = :pid"
                        ),
                        {"act": w["coord_id"], "pid": proj_id},
                    )
                await _insert_audit(
                    s,
                    entity_type="project",
                    entity_id=proj_id,
                    actor=w["coord_id"],
                    action="research.project.updated",
                    prev=proj_v1,
                    new={**proj_v1, "detailed_description": "Phase X"},
                )
        _assert_pg_error(e_p_reuse.value, "P0001", "RESEARCH_PROJECT_AUDIT_REQUIRED")

        # 1b. Project status history reuse: transition draft->submitted->approved->active cleanly,
        # then attempt active->suspended, suspended->active, active->suspended with ONLY ONE
        # active->suspended history row (relying on prior consumption prevention).
        proj_sub = {**proj_v1, "status": "submitted"}
        proj_app = {**proj_sub, "status": "approved"}
        proj_act = {**proj_app, "status": "active"}
        async with app_db.tenant_session(ctx_a) as s:
            for prev_st, next_st, p_snap, n_snap in (
                ("draft", "submitted", proj_v1, proj_sub),
                ("submitted", "approved", proj_sub, proj_app),
                ("approved", "active", proj_app, proj_act),
            ):
                await s.execute(
                    text(
                        "UPDATE research_projects SET status = :nst, "
                        "updated_by_user_id = :act WHERE id = :pid"
                    ),
                    {"nst": next_st, "act": w["coord_id"], "pid": proj_id},
                )
                await s.execute(
                    text(
                        "INSERT INTO research_project_status_history "
                        "(id, tenant_id, project_id, from_status, to_status, actor_user_id) "
                        "VALUES (:hid, :ta, :pid, :pst, :nst, :act)"
                    ),
                    {
                        "hid": uuid.uuid4(),
                        "ta": w["tenant_a"],
                        "pid": proj_id,
                        "pst": prev_st,
                        "nst": next_st,
                        "act": w["coord_id"],
                    },
                )
                await _insert_audit(
                    s,
                    entity_type="project",
                    entity_id=proj_id,
                    actor=w["coord_id"],
                    action=f"research.project.{next_st}",
                    prev=p_snap,
                    new=n_snap,
                )

        proj_susp = {**proj_act, "status": "suspended", "status_reason": "Audit check"}
        proj_reac = {**proj_susp, "status": "active", "status_reason": "Resumed"}
        with pytest.raises(DBAPIError) as e_hist_reuse:
            async with app_db.tenant_session(ctx_a) as s:
                # 1st active -> suspended WITH history + audit
                await s.execute(
                    text(
                        "UPDATE research_projects SET status = 'suspended', "
                        "status_reason = 'Audit check', updated_by_user_id = :act WHERE id = :pid"
                    ),
                    {"act": w["coord_id"], "pid": proj_id},
                )
                await s.execute(
                    text(
                        "INSERT INTO research_project_status_history "
                        "(id, tenant_id, project_id, from_status, to_status, "
                        "actor_user_id, reason) "
                        "VALUES (:hid, :ta, :pid, 'active', 'suspended', :act, 'Audit check')"
                    ),
                    {
                        "hid": uuid.uuid4(),
                        "ta": w["tenant_a"],
                        "pid": proj_id,
                        "act": w["coord_id"],
                    },
                )
                await _insert_audit(
                    s,
                    entity_type="project",
                    entity_id=proj_id,
                    actor=w["coord_id"],
                    action="research.project.suspended",
                    prev=proj_act,
                    new=proj_susp,
                    reason="Audit check",
                )
                await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))

                # suspended -> active WITH history + audit
                await s.execute(
                    text(
                        "UPDATE research_projects SET status = 'active', "
                        "status_reason = 'Resumed', updated_by_user_id = :act WHERE id = :pid"
                    ),
                    {"act": w["coord_id"], "pid": proj_id},
                )
                await s.execute(
                    text(
                        "INSERT INTO research_project_status_history "
                        "(id, tenant_id, project_id, from_status, to_status, "
                        "actor_user_id, reason) "
                        "VALUES (:hid, :ta, :pid, 'suspended', 'active', :act, 'Resumed')"
                    ),
                    {
                        "hid": uuid.uuid4(),
                        "ta": w["tenant_a"],
                        "pid": proj_id,
                        "act": w["coord_id"],
                    },
                )
                await _insert_audit(
                    s,
                    entity_type="project",
                    entity_id=proj_id,
                    actor=w["coord_id"],
                    action="research.project.active",
                    prev=proj_susp,
                    new=proj_reac,
                    reason="Resumed",
                )
                await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))

                # 2nd active -> suspended WITH audit ONLY (trying to reuse 1st history row!)
                await s.execute(
                    text(
                        "UPDATE research_projects SET status = 'suspended', "
                        "status_reason = 'Audit check', updated_by_user_id = :act WHERE id = :pid"
                    ),
                    {"act": w["coord_id"], "pid": proj_id},
                )
                await _insert_audit(
                    s,
                    entity_type="project",
                    entity_id=proj_id,
                    actor=w["coord_id"],
                    action="research.project.suspended",
                    prev=proj_reac,
                    new=proj_susp,
                    reason="Audit check",
                )
        _assert_pg_error(e_hist_reuse.value, "P0001", "RESEARCH_PROJECT_HISTORY_REQUIRED")

        # 2. Team member audit reuse (2 updates, 1 audit)
        with pytest.raises(DBAPIError) as e_tm_reuse:
            async with app_db.tenant_session(ctx_a) as s:
                for _ in range(2):
                    await s.execute(
                        text(
                            "UPDATE research_team_members SET notes = 'Reuse test', "
                            "updated_by_user_id = :act WHERE id = :id"
                        ),
                        {"act": w["coord_id"], "id": tm_id},
                    )
                await _insert_audit(
                    s,
                    entity_type="team_member",
                    entity_id=tm_id,
                    actor=w["coord_id"],
                    action="research.team_member.updated",
                    prev=tm_v1,
                    new={**tm_v1, "notes": "Reuse test"},
                )
        _assert_pg_error(e_tm_reuse.value, "P0001", "RESEARCH_AUDIT_REQUIRED")

        # 3a. Proposal audit reuse (2 draft updates, 1 audit)
        with pytest.raises(DBAPIError) as e_pr_reuse:
            async with app_db.tenant_session(ctx_a) as s:
                for _ in range(2):
                    await s.execute(
                        text(
                            "UPDATE research_proposals SET research_area = 'AI Systems', "
                            "updated_by_user_id = :sub WHERE id = :id"
                        ),
                        {"sub": w["fac_cs_id"], "id": prop_id},
                    )
                await _insert_audit(
                    s,
                    entity_type="proposal",
                    entity_id=prop_id,
                    actor=w["fac_cs_id"],
                    action="research.proposal.updated",
                    prev=prop_v1,
                    new={**prop_v1, "research_area": "AI Systems"},
                )
        _assert_pg_error(e_pr_reuse.value, "P0001", "RESEARCH_PROPOSAL_AUDIT_REQUIRED")

        # 3b & 3c. Proposal version consumption & proposal review reuse
        prop_sub = {**prop_v1, "status": "submitted"}
        prop_ur = {
            **prop_sub,
            "status": "under_review",
            "assigned_reviewer_user_id": str(w["coord_id"]),
            "assigned_reviewer_membership_id": str(w["coord_mem"]),
        }
        prop_ur_hod = {
            **prop_ur,
            "assigned_reviewer_user_id": str(w["fac_peer_id"]),
            "assigned_reviewer_membership_id": str(w["fac_peer_mem"]),
        }

        # Submit prop_id cleanly (consumes proposal_version, proposal_review, audit_event)
        ver_1_id = uuid.uuid4()
        rev_sub_id = uuid.uuid4()
        async with app_db.tenant_session(ctx_a) as s:
            await s.execute(
                text(
                    "UPDATE research_proposals SET status = 'submitted', "
                    "submitted_at = now(), submission_date = CURRENT_DATE, "
                    "updated_by_user_id = :sub WHERE id = :id"
                ),
                {"sub": w["fac_cs_id"], "id": prop_id},
            )
            await s.execute(
                text(
                    "INSERT INTO research_proposal_versions "
                    "(id, tenant_id, proposal_id, version_number, title, abstract, "
                    "research_area, estimated_budget, requested_funding_amount, currency, "
                    "submitted_by_user_id, created_by_user_id) "
                    "VALUES (:vid, :ta, :id, 1, :title, :abs, :area, 200000.00, "
                    "150000.00, 'INR', :sub, :sub)"
                ),
                {
                    "vid": ver_1_id,
                    "ta": w["tenant_a"],
                    "id": prop_id,
                    "title": prop_v1["title"],
                    "abs": prop_v1["abstract"],
                    "area": prop_v1["research_area"],
                    "sub": w["fac_cs_id"],
                },
            )
            await s.execute(
                text(
                    "INSERT INTO research_proposal_reviews "
                    "(id, tenant_id, proposal_id, version_number, event_type, "
                    "from_status, to_status, actor_user_id) "
                    "VALUES (:rid, :ta, :id, 1, 'submitted', 'draft', 'submitted', :sub)"
                ),
                {"rid": rev_sub_id, "ta": w["tenant_a"], "id": prop_id, "sub": w["fac_cs_id"]},
            )
            await _insert_audit(
                s,
                entity_type="proposal",
                entity_id=prop_id,
                actor=w["fac_cs_id"],
                action="research.proposal.submitted",
                prev=prop_v1,
                new=prop_sub,
            )

        # Verify via mig_db that proposal_version and proposal_review were claimed privately
        async with mig_db.tenant_session(ctx_a) as ms:
            claimed_kinds = {
                row[0]: row[1]
                for row in (
                    await ms.execute(
                        text(
                            "SELECT event_kind, event_id "
                            "FROM campusos_internal.research_consumed_events "
                            "WHERE event_id IN (:vid, :rid)"
                        ),
                        {"vid": ver_1_id, "rid": rev_sub_id},
                    )
                ).all()
            }
            assert claimed_kinds.get("proposal_version") == ver_1_id
            assert claimed_kinds.get("proposal_review") == rev_sub_id

        # Move prop_id submitted -> under_review cleanly
        async with app_db.tenant_session(ctx_a) as s:
            await s.execute(
                text(
                    "UPDATE research_proposals SET status = 'under_review', "
                    "assigned_reviewer_user_id = :rev, assigned_reviewer_membership_id = :rmem, "
                    "updated_by_user_id = :rev WHERE id = :id"
                ),
                {"rev": w["coord_id"], "rmem": w["coord_mem"], "id": prop_id},
            )
            await s.execute(
                text(
                    "INSERT INTO research_proposal_reviews "
                    "(id, tenant_id, proposal_id, version_number, event_type, "
                    "from_status, to_status, reviewer_user_id, actor_user_id) "
                    "VALUES (:rid, :ta, :id, 1, 'reviewer_assigned', 'submitted', "
                    "'under_review', :rev, :rev)"
                ),
                {"rid": uuid.uuid4(), "ta": w["tenant_a"], "id": prop_id, "rev": w["coord_id"]},
            )
            await _insert_audit(
                s,
                entity_type="proposal",
                entity_id=prop_id,
                actor=w["coord_id"],
                action="research.proposal.reviewer_assigned",
                prev=prop_sub,
                new=prop_ur,
            )

        # Proposal review reuse attack on same proposal + version_number:
        # reassign coord -> hod (with review+audit), hod -> coord (with review+audit),
        # then coord -> hod again (with audit ONLY, omitting 2nd review row)
        with pytest.raises(DBAPIError) as e_rev_reuse:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "UPDATE research_proposals SET assigned_reviewer_user_id = :hod, "
                        "assigned_reviewer_membership_id = :hmem, updated_by_user_id = :act "
                        "WHERE id = :id"
                    ),
                    {
                        "hod": w["fac_peer_id"],
                        "hmem": w["fac_peer_mem"],
                        "act": w["coord_id"],
                        "id": prop_id,
                    },
                )
                await s.execute(
                    text(
                        "INSERT INTO research_proposal_reviews "
                        "(id, tenant_id, proposal_id, version_number, event_type, "
                        "from_status, to_status, reviewer_user_id, actor_user_id) "
                        "VALUES (:rid, :ta, :id, 1, 'reviewer_assigned', 'under_review', "
                        "'under_review', :hod, :act)"
                    ),
                    {
                        "rid": uuid.uuid4(),
                        "ta": w["tenant_a"],
                        "id": prop_id,
                        "hod": w["fac_peer_id"],
                        "act": w["coord_id"],
                    },
                )
                await _insert_audit(
                    s,
                    entity_type="proposal",
                    entity_id=prop_id,
                    actor=w["coord_id"],
                    action="research.proposal.reviewer_assigned",
                    prev=prop_ur,
                    new=prop_ur_hod,
                )
                await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))

                await s.execute(
                    text(
                        "UPDATE research_proposals SET assigned_reviewer_user_id = :act, "
                        "assigned_reviewer_membership_id = :amem, updated_by_user_id = :act "
                        "WHERE id = :id"
                    ),
                    {"act": w["coord_id"], "amem": w["coord_mem"], "id": prop_id},
                )
                await s.execute(
                    text(
                        "INSERT INTO research_proposal_reviews "
                        "(id, tenant_id, proposal_id, version_number, event_type, "
                        "from_status, to_status, reviewer_user_id, actor_user_id) "
                        "VALUES (:rid, :ta, :id, 1, 'reviewer_assigned', 'under_review', "
                        "'under_review', :act, :act)"
                    ),
                    {
                        "rid": uuid.uuid4(),
                        "ta": w["tenant_a"],
                        "id": prop_id,
                        "act": w["coord_id"],
                    },
                )
                await _insert_audit(
                    s,
                    entity_type="proposal",
                    entity_id=prop_id,
                    actor=w["coord_id"],
                    action="research.proposal.reviewer_assigned",
                    prev=prop_ur_hod,
                    new=prop_ur,
                )
                await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))

                # Reuse attempt: coord -> hod with audit ONLY
                await s.execute(
                    text(
                        "UPDATE research_proposals SET assigned_reviewer_user_id = :hod, "
                        "assigned_reviewer_membership_id = :hmem, updated_by_user_id = :act "
                        "WHERE id = :id"
                    ),
                    {
                        "hod": w["fac_peer_id"],
                        "hmem": w["fac_peer_mem"],
                        "act": w["coord_id"],
                        "id": prop_id,
                    },
                )
                await _insert_audit(
                    s,
                    entity_type="proposal",
                    entity_id=prop_id,
                    actor=w["coord_id"],
                    action="research.proposal.reviewer_assigned",
                    prev=prop_ur,
                    new=prop_ur_hod,
                )
        _assert_pg_error(e_rev_reuse.value, "P0001", "RESEARCH_PROPOSAL_REVIEW_LOG_REQUIRED")

        # Also verify missing proposal_version when another proposal submits in same tx
        prop_2_id = uuid.uuid4()
        prop_2_v1 = {
            **prop_v1,
            "proposal_code": "RPR-2026-021002",
            "title": "Second Proposal Missing Version",
        }
        prop_2_sub = {**prop_2_v1, "status": "submitted"}
        with pytest.raises(DBAPIError) as e_ver_miss:
            async with app_db.tenant_session(ctx_a) as s:
                await s.execute(
                    text(
                        "INSERT INTO research_proposals "
                        "(id, tenant_id, proposal_code, project_id, department_id, "
                        "submitted_by_user_id, submitted_by_membership_id, title, abstract, "
                        "research_area, estimated_budget, requested_funding_amount, currency, "
                        "version_number, status, created_by_user_id, updated_by_user_id) "
                        "VALUES (:id, :ta, :code, :pid, :dept, :sub, :submem, :title, :abs, "
                        ":area, 200000.00, 150000.00, 'INR', 1, 'draft', :sub, :sub)"
                    ),
                    {
                        "id": prop_2_id,
                        "ta": w["tenant_a"],
                        "code": prop_2_v1["proposal_code"],
                        "pid": proj_id,
                        "dept": w["dept_cs"],
                        "sub": w["fac_cs_id"],
                        "submem": w["fac_cs_mem"],
                        "title": prop_2_v1["title"],
                        "abs": prop_2_v1["abstract"],
                        "area": prop_2_v1["research_area"],
                    },
                )
                await _insert_audit(
                    s,
                    entity_type="proposal",
                    entity_id=prop_2_id,
                    actor=w["fac_cs_id"],
                    action="research.proposal.created",
                    new=prop_2_v1,
                )
                await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
                await s.execute(
                    text(
                        "UPDATE research_proposals SET status = 'submitted', "
                        "submitted_at = now(), submission_date = CURRENT_DATE, "
                        "updated_by_user_id = :sub WHERE id = :id"
                    ),
                    {"sub": w["fac_cs_id"], "id": prop_2_id},
                )
                await s.execute(
                    text(
                        "INSERT INTO research_proposal_reviews "
                        "(id, tenant_id, proposal_id, version_number, event_type, "
                        "from_status, to_status, actor_user_id) "
                        "VALUES (:rid, :ta, :id, 1, 'submitted', 'draft', 'submitted', :sub)"
                    ),
                    {
                        "rid": uuid.uuid4(),
                        "ta": w["tenant_a"],
                        "id": prop_2_id,
                        "sub": w["fac_cs_id"],
                    },
                )
                await _insert_audit(
                    s,
                    entity_type="proposal",
                    entity_id=prop_2_id,
                    actor=w["fac_cs_id"],
                    action="research.proposal.submitted",
                    prev=prop_2_v1,
                    new=prop_2_sub,
                )
        _assert_pg_error(e_ver_miss.value, "P0001", "RESEARCH_PROPOSAL_VERSION_REQUIRED")

        # 4. Funding award audit reuse
        with pytest.raises(DBAPIError) as e_aw_reuse:
            async with app_db.tenant_session(ctx_a) as s:
                for _ in range(2):
                    await s.execute(
                        text(
                            "UPDATE research_funding_awards SET notes = 'Reuse aw', "
                            "updated_by_user_id = :act WHERE id = :id"
                        ),
                        {"act": w["coord_id"], "id": award_id},
                    )
                await _insert_audit(
                    s,
                    entity_type="funding_award",
                    entity_id=award_id,
                    actor=w["coord_id"],
                    action="research.funding_award.updated",
                    prev=aw_v1,
                    new={**aw_v1, "notes": "Reuse aw"},
                )
        _assert_pg_error(e_aw_reuse.value, "P0001", "RESEARCH_AUDIT_REQUIRED")

        # 5. Funding allocation audit reuse
        with pytest.raises(DBAPIError) as e_al_reuse:
            async with app_db.tenant_session(ctx_a) as s:
                for _ in range(2):
                    await s.execute(
                        text(
                            "UPDATE research_funding_allocations SET utilized_amount = 1000.00, "
                            "updated_by_user_id = :act WHERE id = :id"
                        ),
                        {"act": w["coord_id"], "id": alloc_id},
                    )
                await _insert_audit(
                    s,
                    entity_type="funding_allocation",
                    entity_id=alloc_id,
                    actor=w["coord_id"],
                    action="research.funding_allocation.updated",
                    prev=al_v1,
                    new={**al_v1, "utilized_amount": "1000.00"},
                )
        _assert_pg_error(e_al_reuse.value, "P0001", "RESEARCH_AUDIT_REQUIRED")

        # 6. Milestone audit reuse
        with pytest.raises(DBAPIError) as e_m_reuse:
            async with app_db.tenant_session(ctx_a) as s:
                for _ in range(2):
                    await s.execute(
                        text(
                            "UPDATE research_milestones SET description = 'Reuse m', "
                            "updated_by_user_id = :act WHERE id = :id"
                        ),
                        {"act": w["coord_id"], "id": mile_id},
                    )
                await _insert_audit(
                    s,
                    entity_type="milestone",
                    entity_id=mile_id,
                    actor=w["coord_id"],
                    action="research.milestone.updated",
                    prev=m_v1,
                    new={**m_v1, "description": "Reuse m"},
                )
        _assert_pg_error(e_m_reuse.value, "P0001", "RESEARCH_AUDIT_REQUIRED")

        # 7. Publication audit reuse
        with pytest.raises(DBAPIError) as e_pub_reuse:
            async with app_db.tenant_session(ctx_a) as s:
                for _ in range(2):
                    await s.execute(
                        text(
                            "UPDATE research_publications SET internal_notes = 'Reuse pub', "
                            "updated_by_user_id = :act WHERE id = :id"
                        ),
                        {"act": w["coord_id"], "id": pub_id},
                    )
                await _insert_audit(
                    s,
                    entity_type="publication",
                    entity_id=pub_id,
                    actor=w["coord_id"],
                    action="research.publication.updated",
                    prev=pub_v1,
                    new={**pub_v1, "internal_notes": "Reuse pub"},
                )
        _assert_pg_error(e_pub_reuse.value, "P0001", "RESEARCH_AUDIT_REQUIRED")

        # ------------------------------------------------------------------
        # 5C. Internal consumption schema/table/functions cannot be abused
        # ------------------------------------------------------------------
        for sql_stmt, exp_state, exp_code in (
            (
                "SELECT count(*) FROM campusos_internal.research_consumed_events",
                "42501",
                "permission denied",
            ),
            (
                "INSERT INTO campusos_internal.research_consumed_events "
                "(event_kind, event_id, tenant_id) "
                f"VALUES ('audit_event', '{uuid.uuid4()}', '{w['tenant_a']}')",
                "42501",
                "permission denied",
            ),
            (
                "DELETE FROM campusos_internal.research_consumed_events",
                "42501",
                "permission denied",
            ),
            (
                "UPDATE campusos_internal.research_consumed_events SET event_kind = 'audit_event'",
                "42501",
                "permission denied",
            ),
            ("TRUNCATE campusos_internal.research_consumed_events", "42501", "permission denied"),
            (
                f"SELECT campusos_internal.claim_research_event("
                f"'audit_event'::text, '{uuid.uuid4()}'::uuid, '{w['tenant_a']}'::uuid)",
                "42501",
                "permission denied",
            ),
        ):
            with pytest.raises(DBAPIError) as e_priv:
                async with app_db.tenant_session(ctx_a) as s:
                    await s.execute(text(sql_stmt))
            _assert_pg_error(e_priv.value, exp_state, exp_code)

        # Trigger-returning functions & dropped GUC helpers via simple-query protocol
        # (`asyncpg` prepare rejects pseudo-type `trigger` return before SQLSTATE check)
        for raw_sql, exp_state, exp_code in (
            (
                "SELECT public.campusos_verify_research_project_audit_and_history()",
                "42501",
                "permission denied",
            ),
            (
                "SELECT public.campusos_res_mark_consumed("
                "'campusos.consumed_res_audit_ids'::text, gen_random_uuid())",
                "42883",
                "does not exist",
            ),
            (
                "SELECT public.campusos_res_is_consumed("
                "'campusos.consumed_res_audit_ids'::text, gen_random_uuid())",
                "42883",
                "does not exist",
            ),
        ):
            async with app_db.tenant_session(ctx_a) as s:
                raw_conn = await (await s.connection()).get_raw_connection()
                with pytest.raises(Exception) as e_raw:
                    await raw_conn.driver_connection.execute(raw_sql)
                assert getattr(e_raw.value, "sqlstate", None) == exp_state
                assert exp_code in str(e_raw.value)

        # Under unscoped_session, FORCE RLS + NOBYPASSRLS hides rows even from owner
        async with mig_db.unscoped_session() as s:
            assert (
                await s.execute(
                    text("SELECT count(*) FROM campusos_internal.research_consumed_events")
                )
            ).scalar_one() == 0

        # Under tenant_session, even UPDATE/DELETE by owner (campusos_migrator) hits append-only
        with pytest.raises(DBAPIError) as e_mig_mut:
            async with mig_db.tenant_session(ctx_a) as s:
                await s.execute(text("DELETE FROM campusos_internal.research_consumed_events"))
        _assert_pg_error(e_mig_mut.value, "P0001", "RESEARCH_CONSUMPTION_APPEND_ONLY")

        # ------------------------------------------------------------------
        # 5D. Multi-mutation tx, rollback, savepoints & concurrent cross-tx
        # ------------------------------------------------------------------
        # Two updates in one tx with TWO distinct audits succeed
        m_v2 = {**m_v1, "description": "Distinct 1"}
        m_v3 = {**m_v2, "description": "Distinct 2"}
        async with app_db.tenant_session(ctx_a) as s:
            await s.execute(
                text(
                    "UPDATE research_milestones SET description = 'Distinct 1', "
                    "updated_by_user_id = :act WHERE id = :id"
                ),
                {"act": w["coord_id"], "id": mile_id},
            )
            await _insert_audit(
                s,
                entity_type="milestone",
                entity_id=mile_id,
                actor=w["coord_id"],
                action="research.milestone.updated",
                prev=m_v1,
                new=m_v2,
            )
            await s.execute(
                text(
                    "UPDATE research_milestones SET description = 'Distinct 2', "
                    "updated_by_user_id = :act WHERE id = :id"
                ),
                {"act": w["coord_id"], "id": mile_id},
            )
            await _insert_audit(
                s,
                entity_type="milestone",
                entity_id=mile_id,
                actor=w["coord_id"],
                action="research.milestone.updated",
                prev=m_v2,
                new=m_v3,
            )

        # Savepoint rollback releases claimed consumption + allows clean retry in same tx
        m_v4 = {**m_v3, "description": "After Savepoint Retry"}
        async with app_db.tenant_session(ctx_a) as s:
            sp = await s.begin_nested()
            await s.execute(
                text(
                    "UPDATE research_milestones SET description = 'After Savepoint Retry', "
                    "updated_by_user_id = :act WHERE id = :id"
                ),
                {"act": w["coord_id"], "id": mile_id},
            )
            await _insert_audit(
                s,
                entity_type="milestone",
                entity_id=mile_id,
                actor=w["coord_id"],
                action="research.milestone.updated",
                prev=m_v3,
                new=m_v4,
            )
            # Trigger fires and inserts into research_consumed_events inside savepoint
            await s.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            # Rollback savepoint: both mutation, audit, AND consumption claim roll back cleanly
            await sp.rollback()

            # Retry with fresh mutation + audit in the same outer transaction commits cleanly
            await s.execute(
                text(
                    "UPDATE research_milestones SET description = 'After Savepoint Retry', "
                    "updated_by_user_id = :act WHERE id = :id"
                ),
                {"act": w["coord_id"], "id": mile_id},
            )
            await _insert_audit(
                s,
                entity_type="milestone",
                entity_id=mile_id,
                actor=w["coord_id"],
                action="research.milestone.updated",
                prev=m_v3,
                new=m_v4,
            )

        # Two separate transactions using distinct events succeed
        m_v5 = {**m_v4, "description": "Separate Tx Next"}
        async with app_db.tenant_session(ctx_a) as s:
            await s.execute(
                text(
                    "UPDATE research_milestones SET description = 'Separate Tx Next', "
                    "updated_by_user_id = :act WHERE id = :id"
                ),
                {"act": w["coord_id"], "id": mile_id},
            )
            await _insert_audit(
                s,
                entity_type="milestone",
                entity_id=mile_id,
                actor=w["coord_id"],
                action="research.milestone.updated",
                prev=m_v4,
                new=m_v5,
            )

        # Concurrent transactions: Tx2 inserts audit row and holds open; Tx1 commits a
        # separate mutation and cannot see or reuse Tx2's uncommitted event (`created_txid`)
        async with app_db.tenant_session(ctx_a) as s1, app_db.tenant_session(ctx_a) as s2:
            await _insert_audit(
                s2,
                entity_type="milestone",
                entity_id=mile_id,
                actor=w["coord_id"],
                action="research.milestone.updated",
                prev=m_v5,
                new={**m_v5, "description": "Concurrent Tamper"},
            )
            with pytest.raises(DBAPIError) as e_conc:
                await s1.execute(
                    text(
                        "UPDATE research_milestones SET description = 'Concurrent Tamper', "
                        "updated_by_user_id = :act WHERE id = :id"
                    ),
                    {"act": w["coord_id"], "id": mile_id},
                )
                await s1.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            _assert_pg_error(e_conc.value, "P0001", "RESEARCH_AUDIT_REQUIRED")
            await s2.rollback()


@pytest.mark.asyncio
async def test_research_0037_retention_and_restricted_maintenance_direct_sql() -> None:
    """
    Adversarial PostgreSQL verification for `CAMPUSOS-021T`:
    - `campusos_app` & `PUBLIC` cannot execute purge function or touch `retention_leases`
      or `research_consumed_events`, even when tampering with custom GUCs.
    - Ordinary direct UPDATE / DELETE remains blocked (`RESEARCH_CONSUMPTION_APPEND_ONLY`)
      even for `campusos_migrator` on expired rows.
    - Invalid retention (< 1 day) and invalid batch_size fail with `RESEARCH_RETENTION_INVALID`.
    - Batched cleanup removes strictly expired rows (> retention), respects batch limits,
      preserves recent rows (< retention), is safe to repeat, never touches or blocks active
      transactions (`txid >= pg_snapshot_xmin`), and preserves all 0036 event-reuse,
      savepoint rollback, and deferred trigger protections afterward.
    """
    from app.cli.maintenance import purge_research_consumption

    async with _research_env() as (_, app_db, mig_db, mig_url):
        w = await _seed_research_world(mig_db, app_db)
        ctx_a = TenantContext(tenant_id=w["tenant_a"], tenant_slug="alpha-res", source="test")
        ctx_b = TenantContext(tenant_id=w["tenant_b"], tenant_slug="beta-res", source="test")

        # 1. campusos_app cannot invoke purge or access retention_leases / research_consumed_events
        for sql_stmt in (
            "SELECT campusos_internal.purge_expired_research_consumed_events()",
            "SELECT campusos_internal.purge_expired_research_consumed_events("
            "INTERVAL '30 days', 100)",
            "SELECT count(*) FROM campusos_internal.retention_leases",
            "INSERT INTO campusos_internal.retention_leases "
            "(pid, txid, authorized_role, cutoff_at, safe_xmin) "
            "VALUES (pg_backend_pid(), pg_current_xact_id(), 'campusos_app', "
            "now() - INTERVAL '30 days', pg_current_xact_id())",
            "DELETE FROM campusos_internal.research_consumed_events",
            "UPDATE campusos_internal.research_consumed_events SET event_kind = 'audit_event'",
            "TRUNCATE campusos_internal.research_consumed_events",
        ):
            with pytest.raises(DBAPIError) as e_app:
                async with app_db.tenant_session(ctx_a) as sa:
                    # GUC tampering cannot escalate into internal cleanup or bypass privileges
                    await sa.execute(text("SET LOCAL app.retention_bypass = 'true'"))
                    await sa.execute(text("SET LOCAL campusos.allow_cleanup = 'true'"))
                    await sa.execute(text(sql_stmt))
            _assert_pg_error(e_app.value, "42501", "permission denied")

        # 2. Seed 5 expired rows (> 30 days) across tenants + 2 recent rows (<= 29 days)
        expired_ids: list[uuid.UUID] = []
        recent_ids: list[uuid.UUID] = []
        async with mig_db.tenant_session(ctx_a) as ms:
            for idx in range(4):
                eid = uuid.uuid4()
                expired_ids.append(eid)
                await ms.execute(
                    text(
                        "INSERT INTO campusos_internal.research_consumed_events "
                        "(txid, event_kind, event_id, tenant_id, consumed_at) "
                        "VALUES (pg_current_xact_id(), 'audit_event', :eid, :tid, "
                        "now() - make_interval(days => :age))"
                    ),
                    {"eid": eid, "tid": w["tenant_a"], "age": 31 + idx},
                )
            for age_days in (29, 0):
                rid = uuid.uuid4()
                recent_ids.append(rid)
                await ms.execute(
                    text(
                        "INSERT INTO campusos_internal.research_consumed_events "
                        "(txid, event_kind, event_id, tenant_id, consumed_at) "
                        "VALUES (pg_current_xact_id(), 'project_history', :eid, :tid, "
                        "now() - make_interval(days => :age))"
                    ),
                    {"eid": rid, "tid": w["tenant_a"], "age": age_days},
                )

        # Also seed 1 expired row in Tenant B (different txid)
        beta_exp_id = uuid.uuid4()
        expired_ids.append(beta_exp_id)
        async with mig_db.tenant_session(ctx_b) as ms_b:
            await ms_b.execute(
                text(
                    "INSERT INTO campusos_internal.research_consumed_events "
                    "(txid, event_kind, event_id, tenant_id, consumed_at) "
                    "VALUES (pg_current_xact_id(), 'proposal_version', :eid, :tid, "
                    "now() - INTERVAL '45 days')"
                ),
                {"eid": beta_exp_id, "tid": w["tenant_b"]},
            )

        # 3. Direct UPDATE / DELETE as campusos_migrator (even on expired rows) stays blocked!
        with pytest.raises(DBAPIError) as e_dir_del:
            async with mig_db.tenant_session(ctx_a) as ms:
                await ms.execute(text("DELETE FROM campusos_internal.research_consumed_events"))
        _assert_pg_error(e_dir_del.value, "P0001", "RESEARCH_CONSUMPTION_APPEND_ONLY")

        with pytest.raises(DBAPIError) as e_dir_upd:
            async with mig_db.tenant_session(ctx_a) as ms:
                await ms.execute(
                    text(
                        "UPDATE campusos_internal.research_consumed_events "
                        "SET consumed_at = now() - INTERVAL '60 days'"
                    )
                )
        _assert_pg_error(e_dir_upd.value, "P0001", "RESEARCH_CONSUMPTION_APPEND_ONLY")

        # 4. Invalid retention / batch_size parameters rejected explicitly
        for bad_sql in (
            "SELECT campusos_internal.purge_expired_research_consumed_events("
            "INTERVAL '0 days', 100)",
            "SELECT campusos_internal.purge_expired_research_consumed_events("
            "INTERVAL '-5 days', 100)",
            "SELECT campusos_internal.purge_expired_research_consumed_events("
            "INTERVAL '23 hours', 100)",
            "SELECT campusos_internal.purge_expired_research_consumed_events("
            "INTERVAL '30 days', 0)",
            "SELECT campusos_internal.purge_expired_research_consumed_events("
            "INTERVAL '30 days', 50001)",
        ):
            with pytest.raises(DBAPIError) as e_bad:
                async with mig_db.unscoped_session() as ms:
                    await ms.execute(text(bad_sql))
            _assert_pg_error(e_bad.value, "P0001", "RESEARCH_RETENTION_INVALID")

        # 5. Active-transaction protection:
        #    Tx_holder opens BEFORE Tx_late commits a backdated (>30d) row; while Tx_holder
        #    stays open, pg_snapshot_xmin <= Tx_holder.txid < Tx_late.txid so Tx_late must
        #    NOT be deleted until Tx_holder closes!
        late_exp_id = uuid.uuid4()
        async with app_db.tenant_session(ctx_a) as s_holder:
            # Force Tx_holder to obtain a real in-progress xid8 in ProcArray
            await s_holder.execute(text("SELECT pg_current_xact_id()"))
            async with mig_db.tenant_session(ctx_a) as ms_late:
                await ms_late.execute(
                    text(
                        "INSERT INTO campusos_internal.research_consumed_events "
                        "(txid, event_kind, event_id, tenant_id, consumed_at) "
                        "VALUES (pg_current_xact_id(), 'proposal_review', :eid, :tid, "
                        "now() - INTERVAL '40 days')"
                    ),
                    {"eid": late_exp_id, "tid": w["tenant_a"]},
                )

            # While s_holder is STILL open, run batched cleanup (batch_size=2 on 5 older rows):
            # - Deletes 2, then 2, then 1 (total 5) of the pre-holder expired rows
            # - Skips late_exp_id (txid >= snapshot xmin)
            # - Never blocks on s_holder or touches recent rows!
            async with mig_db.unscoped_session() as ms:
                d1 = (
                    await ms.execute(
                        text(
                            "SELECT campusos_internal.purge_expired_research_consumed_events("
                            "INTERVAL '30 days', 2)"
                        )
                    )
                ).scalar_one()
                assert d1 == 2
                # Unscoped session still sees 0 rows after purge clears retention_leases
                assert (
                    await ms.execute(
                        text("SELECT count(*) FROM campusos_internal.research_consumed_events")
                    )
                ).scalar_one() == 0

            async with mig_db.tenant_session(ctx_a) as ms:
                d2 = (
                    await ms.execute(
                        text(
                            "SELECT campusos_internal.purge_expired_research_consumed_events("
                            "INTERVAL '30 days', 2)"
                        )
                    )
                ).scalar_one()
                assert d2 == 2
                # Even inside the same tx after purge returns, lease is cleared so direct
                # DELETE must still fail cleanly (savepoint preserves d2 commit)!
                sp_del = await ms.begin_nested()
                with pytest.raises(DBAPIError) as e_post_call:
                    await ms.execute(text("DELETE FROM campusos_internal.research_consumed_events"))
                _assert_pg_error(e_post_call.value, "P0001", "RESEARCH_CONSUMPTION_APPEND_ONLY")
                await sp_del.rollback()

            async with mig_db.unscoped_session() as ms:
                d3 = (
                    await ms.execute(
                        text(
                            "SELECT campusos_internal.purge_expired_research_consumed_events("
                            "INTERVAL '30 days', 2)"
                        )
                    )
                ).scalar_one()
                assert d3 == 1

            async with mig_db.unscoped_session() as ms:
                d4 = (
                    await ms.execute(
                        text(
                            "SELECT campusos_internal.purge_expired_research_consumed_events("
                            "INTERVAL '30 days', 2)"
                        )
                    )
                ).scalar_one()
                assert d4 == 0

            # late_exp_id MUST still exist because s_holder is still active
            async with mig_db.tenant_session(ctx_a) as ms:
                late_present = (
                    await ms.execute(
                        text(
                            "SELECT count(*) FROM campusos_internal.research_consumed_events "
                            "WHERE event_id = :eid"
                        ),
                        {"eid": late_exp_id},
                    )
                ).scalar_one()
                assert late_present == 1

            await s_holder.rollback()

        # Once s_holder finishes, maintenance CLI cleanly purges late_exp_id and leaves recent rows
        rt_url, _ = _require_live_postgres_settings()
        cfg = Settings(
            APP_ENV="test",
            DATABASE_URL=rt_url,
            TEST_DATABASE_URL=rt_url,
            MIGRATION_DATABASE_URL=mig_url,
            TEST_MIGRATION_DATABASE_URL=mig_url,
        )
        cli_summary = await purge_research_consumption(
            retention_days=30, batch_size=10, max_batches=5, settings=cfg
        )
        assert cli_summary.total_deleted == 1
        assert cli_summary.exhausted is True

        # Repeated run is safe and deletes 0 rows
        cli_repeat = await purge_research_consumption(
            retention_days=30, batch_size=10, max_batches=5, settings=cfg
        )
        assert cli_repeat.total_deleted == 0
        assert cli_repeat.exhausted is True

        # Verify all 2 recent rows survived untouched & expired rows are gone
        async with mig_db.tenant_session(ctx_a) as ms:
            rem_exp = (
                await ms.execute(
                    text(
                        "SELECT count(*) FROM campusos_internal.research_consumed_events "
                        "WHERE event_id = ANY(:ids)"
                    ),
                    {"ids": expired_ids + [late_exp_id]},
                )
            ).scalar_one()
            assert rem_exp == 0
            rem_rec = (
                await ms.execute(
                    text(
                        "SELECT count(*) FROM campusos_internal.research_consumed_events "
                        "WHERE event_id = ANY(:ids)"
                    ),
                    {"ids": recent_ids},
                )
            ).scalar_one()
            assert rem_rec == 2

        async with mig_db.tenant_session(ctx_b) as ms_b:
            rem_b = (
                await ms_b.execute(
                    text(
                        "SELECT count(*) FROM campusos_internal.research_consumed_events "
                        "WHERE event_id = :eid"
                    ),
                    {"eid": beta_exp_id},
                )
            ).scalar_one()
            assert rem_b == 0

        # 6. Verify 0036 event-reuse, savepoint rollback, and deferred trigger integrity
        #    remain intact after retention cleanup!
        proj_id = uuid.uuid4()
        proj_v1 = {
            "project_code": "RES-2026-021999",
            "title": "Post-Retention Project",
            "abstract": "Verify consumption integrity after retention purge.",
            "detailed_description": None,
            "internal_notes": None,
            "research_area": "Databases",
            "research_category": "applied_research",
            "department_id": str(w["dept_cs"]),
            "academic_program_id": None,
            "academic_term_id": None,
            "pi_user_id": str(w["fac_cs_id"]),
            "pi_membership_id": str(w["fac_cs_mem"]),
            "pi_employee_id": str(w["fac_emp_id"]),
            "pi_faculty_profile_id": str(w["fac_fp_id"]),
            "start_date": "2026-01-01",
            "planned_end_date": "2027-01-01",
            "actual_completion_date": None,
            "status": "draft",
            "confidentiality_level": "internal",
            "status_reason": None,
        }
        async with app_db.tenant_session(ctx_a) as sa:
            await sa.execute(
                text(
                    "INSERT INTO research_projects "
                    "(id, tenant_id, project_code, title, abstract, research_area, "
                    "research_category, department_id, pi_user_id, pi_membership_id, "
                    "pi_employee_id, pi_faculty_profile_id, start_date, planned_end_date, "
                    "status, confidentiality_level, created_by_user_id, updated_by_user_id) "
                    "VALUES (:id, :ta, :code, :title, :abs, :area, 'applied_research', "
                    ":dept, :pi, :pimem, :piemp, :pifp, '2026-01-01', '2027-01-01', "
                    "'draft', 'internal', :act, :act)"
                ),
                {
                    "id": proj_id,
                    "ta": w["tenant_a"],
                    "code": proj_v1["project_code"],
                    "title": proj_v1["title"],
                    "abs": proj_v1["abstract"],
                    "area": proj_v1["research_area"],
                    "dept": w["dept_cs"],
                    "pi": w["fac_cs_id"],
                    "pimem": w["fac_cs_mem"],
                    "piemp": w["fac_emp_id"],
                    "pifp": w["fac_fp_id"],
                    "act": w["coord_id"],
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO research_project_status_history "
                    "(id, tenant_id, project_id, from_status, to_status, actor_user_id) "
                    "VALUES (:hid, :ta, :pid, NULL, 'draft', :act)"
                ),
                {"hid": uuid.uuid4(), "ta": w["tenant_a"], "pid": proj_id, "act": w["coord_id"]},
            )
            await sa.execute(
                text(
                    "INSERT INTO research_audit_events "
                    "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                    "new_value_json) "
                    "VALUES (:eid, :ta, 'project', :pid, :act, 'research.project.created', "
                    "CAST(:nv AS jsonb))"
                ),
                {
                    "eid": uuid.uuid4(),
                    "ta": w["tenant_a"],
                    "pid": proj_id,
                    "act": w["coord_id"],
                    "nv": json.dumps(proj_v1),
                },
            )

        # Savepoint + event reuse check post-cleanup
        with pytest.raises(DBAPIError) as e_reuse_post:
            async with app_db.tenant_session(ctx_a) as sa:
                sp = await sa.begin_nested()
                await sa.execute(
                    text(
                        "UPDATE research_projects SET title = 'SP Rolled Back', "
                        "updated_by_user_id = :act WHERE id = :pid"
                    ),
                    {"act": w["coord_id"], "pid": proj_id},
                )
                await sa.execute(
                    text(
                        "INSERT INTO research_audit_events "
                        "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                        "previous_value_json, new_value_json) "
                        "VALUES (:eid, :ta, 'project', :pid, :act, 'research.project.updated', "
                        "CAST(:pv AS jsonb), CAST(:nv AS jsonb))"
                    ),
                    {
                        "eid": uuid.uuid4(),
                        "ta": w["tenant_a"],
                        "pid": proj_id,
                        "act": w["coord_id"],
                        "pv": json.dumps(proj_v1),
                        "nv": json.dumps({**proj_v1, "title": "SP Rolled Back"}),
                    },
                )
                await sa.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
                await sp.rollback()

                for _ in range(2):
                    await sa.execute(
                        text(
                            "UPDATE research_projects SET title = 'Reuse Post Purge', "
                            "updated_by_user_id = :act WHERE id = :pid"
                        ),
                        {"act": w["coord_id"], "pid": proj_id},
                    )
                await sa.execute(
                    text(
                        "INSERT INTO research_audit_events "
                        "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                        "previous_value_json, new_value_json) "
                        "VALUES (:eid, :ta, 'project', :pid, :act, 'research.project.updated', "
                        "CAST(:pv AS jsonb), CAST(:nv AS jsonb))"
                    ),
                    {
                        "eid": uuid.uuid4(),
                        "ta": w["tenant_a"],
                        "pid": proj_id,
                        "act": w["coord_id"],
                        "pv": json.dumps(proj_v1),
                        "nv": json.dumps({**proj_v1, "title": "Reuse Post Purge"}),
                    },
                )
        _assert_pg_error(e_reuse_post.value, "P0001", "RESEARCH_PROJECT_AUDIT_REQUIRED")

        # Valid savepoint rollback recovery + commit succeeds cleanly post-cleanup
        async with app_db.tenant_session(ctx_a) as sa:
            sp2 = await sa.begin_nested()
            await sa.execute(
                text(
                    "UPDATE research_projects SET title = 'Temp SP Rollback', "
                    "updated_by_user_id = :act WHERE id = :pid"
                ),
                {"act": w["coord_id"], "pid": proj_id},
            )
            await sa.execute(
                text(
                    "INSERT INTO research_audit_events "
                    "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                    "previous_value_json, new_value_json) "
                    "VALUES (:eid, :ta, 'project', :pid, :act, 'research.project.updated', "
                    "CAST(:pv AS jsonb), CAST(:nv AS jsonb))"
                ),
                {
                    "eid": uuid.uuid4(),
                    "ta": w["tenant_a"],
                    "pid": proj_id,
                    "act": w["coord_id"],
                    "pv": json.dumps(proj_v1),
                    "nv": json.dumps({**proj_v1, "title": "Temp SP Rollback"}),
                },
            )
            await sa.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            await sp2.rollback()

            await sa.execute(
                text(
                    "UPDATE research_projects SET title = 'Post-Cleanup Valid', "
                    "updated_by_user_id = :act WHERE id = :pid"
                ),
                {"act": w["coord_id"], "pid": proj_id},
            )
            await sa.execute(
                text(
                    "INSERT INTO research_audit_events "
                    "(id, tenant_id, entity_type, entity_id, actor_user_id, action, "
                    "previous_value_json, new_value_json) "
                    "VALUES (:eid, :ta, 'project', :pid, :act, 'research.project.updated', "
                    "CAST(:pv AS jsonb), CAST(:nv AS jsonb))"
                ),
                {
                    "eid": uuid.uuid4(),
                    "ta": w["tenant_a"],
                    "pid": proj_id,
                    "act": w["coord_id"],
                    "pv": json.dumps(proj_v1),
                    "nv": json.dumps({**proj_v1, "title": "Post-Cleanup Valid"}),
                },
            )


@pytest.mark.asyncio
async def test_research_0038_tamper_resistant_lease_authorization_direct_sql() -> None:
    """
    Adversarial PostgreSQL verification for `CAMPUSOS-021U`:
    - `campusos_migrator` cannot directly INSERT, UPDATE, or DELETE forged retention leases
      (including future cutoff_at, permissive safe_xmin, or DO $$ EXECUTE PG_CONTEXT spoofing).
    - Forged-lease INSERT fails BEFORE any direct ledger DELETE, and direct ledger DELETE /
      UPDATE as `campusos_migrator` (with or without GUC tampering) raises
      `RESEARCH_CONSUMPTION_APPEND_ONLY`.
    - Approved `campusos_internal.purge_expired_research_consumed_events` removes expired rows
      cleanly, preserves recent rows, clears its lease, and rejects subsequent direct DELETE
      in the same transaction.
    - `campusos_app` & `PUBLIC` remain completely isolated across functions and tables.
    """
    async with _research_env() as (_, app_db, mig_db, _):
        w = await _seed_research_world(mig_db, app_db)
        ctx_a = TenantContext(tenant_id=w["tenant_a"], tenant_slug="alpha-res", source="test")

        exp_id = uuid.uuid4()
        rec_id = uuid.uuid4()
        async with mig_db.tenant_session(ctx_a) as ms:
            await ms.execute(
                text(
                    "INSERT INTO campusos_internal.research_consumed_events "
                    "(txid, event_kind, event_id, tenant_id, consumed_at) "
                    "VALUES (pg_current_xact_id(), 'audit_event', :eid, :tid, "
                    "now() - INTERVAL '40 days')"
                ),
                {"eid": exp_id, "tid": w["tenant_a"]},
            )
            await ms.execute(
                text(
                    "INSERT INTO campusos_internal.research_consumed_events "
                    "(txid, event_kind, event_id, tenant_id, consumed_at) "
                    "VALUES (pg_current_xact_id(), 'audit_event', :eid, :tid, "
                    "now() - INTERVAL '5 days')"
                ),
                {"eid": rec_id, "tid": w["tenant_a"]},
            )

        # A. Direct forged-lease attack as campusos_migrator MUST fail before ledger DELETE
        async with mig_db.tenant_session(ctx_a) as ms:
            sp_forge = await ms.begin_nested()
            with pytest.raises(DBAPIError) as e_forge:
                await ms.execute(
                    text(
                        "INSERT INTO campusos_internal.retention_leases "
                        "(pid, txid, authorized_role, cutoff_at, safe_xmin) "
                        "VALUES (pg_backend_pid(), pg_current_xact_id(), 'campusos_migrator', "
                        "now() + INTERVAL '10 years', '999999999999'::xid8)"
                    )
                )
            _assert_pg_error(e_forge.value, "P0001", "RESEARCH_RETENTION_LEASE_FORBIDDEN")
            await sp_forge.rollback()

            # Dynamic EXECUTE comment spoofing PG_CONTEXT lines also fails cleanly
            sp_spoof = await ms.begin_nested()
            with pytest.raises(DBAPIError) as e_spoof:
                await ms.execute(
                    text(
                        "DO $$ BEGIN EXECUTE $q$INSERT /*\n"
                        "PL/pgSQL function campusos_internal."
                        "purge_expired_research_consumed_events(interval,integer) "
                        "line 1 at SQL statement\n"
                        "*/ INTO campusos_internal.retention_leases "
                        "(pid, txid, authorized_role, cutoff_at, safe_xmin) "
                        "VALUES (pg_backend_pid(), pg_current_xact_id(), 'campusos_migrator', "
                        "now() - INTERVAL '30 days', pg_snapshot_xmin(pg_current_snapshot()))$q$; "
                        "END $$;"
                    )
                )
            _assert_pg_error(e_spoof.value, "P0001", "RESEARCH_RETENTION_LEASE_FORBIDDEN")
            await sp_spoof.rollback()

            # Forged-lease failure did not permit subsequent direct ledger DELETE
            sp_after = await ms.begin_nested()
            with pytest.raises(DBAPIError) as e_del_after_forge:
                await ms.execute(text("DELETE FROM campusos_internal.research_consumed_events"))
            _assert_pg_error(e_del_after_forge.value, "P0001", "RESEARCH_CONSUMPTION_APPEND_ONLY")
            await sp_after.rollback()

        # Direct UPDATE and DELETE against retention_leases as campusos_migrator fail
        with pytest.raises(DBAPIError) as e_upd_lease:
            async with mig_db.unscoped_session() as ms:
                await ms.execute(
                    text(
                        "UPDATE campusos_internal.retention_leases "
                        "SET cutoff_at = now() + INTERVAL '10 years'"
                    )
                )
        _assert_pg_error(e_upd_lease.value, "P0001", "RESEARCH_RETENTION_LEASE_FORBIDDEN")

        with pytest.raises(DBAPIError) as e_del_lease:
            async with mig_db.unscoped_session() as ms:
                await ms.execute(text("DELETE FROM campusos_internal.retention_leases"))
        _assert_pg_error(e_del_lease.value, "P0001", "RESEARCH_RETENTION_LEASE_FORBIDDEN")

        # B. Direct ledger mutation as campusos_migrator with GUC tampering stays blocked
        with pytest.raises(DBAPIError) as e_guc_mig:
            async with mig_db.tenant_session(ctx_a) as ms:
                await ms.execute(text("SET LOCAL app.retention_bypass = 'true'"))
                await ms.execute(text("SET LOCAL campusos.allow_cleanup = 'true'"))
                await ms.execute(text("SET LOCAL campusos.retention_lease = 'active'"))
                await ms.execute(text("DELETE FROM campusos_internal.research_consumed_events"))
        _assert_pg_error(e_guc_mig.value, "P0001", "RESEARCH_CONSUMPTION_APPEND_ONLY")

        # C. Approved cleanup succeeds, clears lease, preserves recent, blocks post-call DELETE
        async with mig_db.tenant_session(ctx_a) as ms:
            assert (
                await ms.execute(text("SELECT campusos_internal.is_active_purge_execution()"))
            ).scalar_one() is False

            deleted_cnt = (
                await ms.execute(
                    text(
                        "SELECT campusos_internal.purge_expired_research_consumed_events("
                        "INTERVAL '30 days', 1000)"
                    )
                )
            ).scalar_one()
            assert deleted_cnt == 1

            # Lease cleared immediately on return & subsequent direct DELETE fails in same tx
            assert (
                await ms.execute(text("SELECT count(*) FROM campusos_internal.retention_leases"))
            ).scalar_one() == 0

            sp_post = await ms.begin_nested()
            with pytest.raises(DBAPIError) as e_post:
                await ms.execute(text("DELETE FROM campusos_internal.research_consumed_events"))
            _assert_pg_error(e_post.value, "P0001", "RESEARCH_CONSUMPTION_APPEND_ONLY")
            await sp_post.rollback()

            # Expired removed, recent preserved
            assert (
                await ms.execute(
                    text(
                        "SELECT count(*) FROM campusos_internal.research_consumed_events "
                        "WHERE event_id = :eid"
                    ),
                    {"eid": exp_id},
                )
            ).scalar_one() == 0
            assert (
                await ms.execute(
                    text(
                        "SELECT count(*) FROM campusos_internal.research_consumed_events "
                        "WHERE event_id = :eid"
                    ),
                    {"eid": rec_id},
                )
            ).scalar_one() == 1

        # D. campusos_app & PUBLIC cannot invoke 0038 helpers or touch retention_leases
        #    even with custom GUCs
        for sql_stmt in (
            "SELECT campusos_internal.is_active_purge_execution()",
            "SELECT campusos_internal.purge_expired_research_consumed_events()",
            "SELECT count(*) FROM campusos_internal.retention_leases",
            "INSERT INTO campusos_internal.retention_leases "
            "(pid, txid, authorized_role, cutoff_at, safe_xmin) "
            "VALUES (pg_backend_pid(), pg_current_xact_id(), 'campusos_app', "
            "now() - INTERVAL '30 days', pg_current_xact_id())",
            "UPDATE campusos_internal.retention_leases SET authorized_role = 'campusos_app'",
            "DELETE FROM campusos_internal.retention_leases",
        ):
            with pytest.raises(DBAPIError) as e_app:
                async with app_db.tenant_session(ctx_a) as sa:
                    await sa.execute(text("SET LOCAL app.retention_bypass = 'true'"))
                    await sa.execute(text("SET LOCAL campusos.allow_cleanup = 'true'"))
                    await sa.execute(text(sql_stmt))
            _assert_pg_error(e_app.value, "42501", "permission denied")
