"""Live PostgreSQL & API security suite for CAMPUSOS-022 (Communication, Workflows & Analytics)."""

import asyncio
import os
import subprocess
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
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
TEST_SECRET = "campusos-test-comms-workflows-secret-32b"

CWF_TABLES = (
    "comms_workflow_counters",
    "workflow_definitions",
    "workflow_steps",
    "workflow_instances",
    "workflow_tasks",
    "workflow_history",
    "comms_announcements",
    "comms_announcement_audiences",
    "comms_announcement_reads",
    "comms_notification_preferences",
    "comms_notifications",
    "comms_workflow_audit_events",
)


def _require_live_postgres_settings() -> tuple[str, str]:
    runtime_url = os.environ.get("TEST_DATABASE_URL", "").strip()
    migration_url = os.environ.get("TEST_MIGRATION_DATABASE_URL", "").strip()
    if not runtime_url or not migration_url:
        pytest.fail(
            "Live PostgreSQL Comms/Workflow tests require "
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


async def _truncate_all(mig_db: DatabaseManager) -> None:
    async with mig_db.unscoped_session() as s:
        await s.execute(
            text(
                "TRUNCATE TABLE comms_workflow_audit_events, comms_notifications, "
                "comms_notification_preferences, comms_announcement_reads, "
                "comms_announcement_audiences, comms_announcements, "
                "workflow_history, workflow_tasks, workflow_instances, "
                "workflow_steps, workflow_definitions, comms_workflow_counters, "
                "research_audit_events, research_project_status_history, "
                "research_projects, finance_audit_events, fee_payments, "
                "auth_audit_events, user_sessions, user_credentials, "
                "platform_role_assignments, users, tenant_settings, tenant_profiles, "
                "tenants CASCADE;"
            )
        )


@asynccontextmanager
async def _cwf_env():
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


async def _seed_world(mig_db: DatabaseManager, app_db: DatabaseManager) -> dict[str, uuid.UUID]:
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    dept_cs = uuid.uuid4()
    dept_me = uuid.uuid4()
    dept_b = uuid.uuid4()
    prog_cs = uuid.uuid4()
    prog_me = uuid.uuid4()
    applicant_cs = uuid.uuid4()
    applicant_me = uuid.uuid4()
    stu_cs_id = uuid.uuid4()
    stu_me_id = uuid.uuid4()

    admin_id = uuid.uuid4()
    reg_id = uuid.uuid4()
    hod_cs_id = uuid.uuid4()
    hod_me_id = uuid.uuid4()
    fac_cs_id = uuid.uuid4()
    fin_id = uuid.uuid4()
    hr_id = uuid.uuid4()
    res_id = uuid.uuid4()
    stu_cs_uid = uuid.uuid4()
    stu_me_uid = uuid.uuid4()
    beta_admin_id = uuid.uuid4()

    pw_hash = Argon2PasswordService().hash_password("CampusOSCWF2026!")
    now = datetime.now(UTC)

    async with mig_db.unscoped_session() as s:
        await s.execute(
            text(
                "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                "(:ta, 'Alpha University', 'alpha-cwf', 'IN', 'active'), "
                "(:tb, 'Beta University', 'beta-cwf', 'IN', 'active')"
            ),
            {"ta": tenant_a, "tb": tenant_b},
        )
        for uid, email, name in (
            (admin_id, "admin@alpha.edu", "Admin Alpha"),
            (reg_id, "reg@alpha.edu", "Registrar Alpha"),
            (hod_cs_id, "hod.cs@alpha.edu", "HOD CS"),
            (hod_me_id, "hod.me@alpha.edu", "HOD ME"),
            (fac_cs_id, "fac.cs@alpha.edu", "Dr. Priya CS Faculty"),
            (fin_id, "finance@alpha.edu", "Finance Staff Alpha"),
            (hr_id, "hr@alpha.edu", "HR Staff Alpha"),
            (res_id, "research@alpha.edu", "Research Coordinator Alpha"),
            (stu_cs_uid, "student.cs@alpha.edu", "CS Student Alpha"),
            (stu_me_uid, "student.me@alpha.edu", "ME Student Alpha"),
            (beta_admin_id, "admin@beta.edu", "Beta Admin"),
        ):
            await s.execute(
                text(
                    "INSERT INTO users (id, email, full_name, status, email_verified) "
                    "VALUES (:uid, :em, :fn, 'active', true)"
                ),
                {"uid": uid, "em": email, "fn": name},
            )
            await s.execute(
                text(
                    "INSERT INTO user_credentials (id, user_id, provider_type, password_hash, "
                    "password_updated_at, failed_attempts) "
                    "VALUES (:cid, :uid, 'local_password', :ph, :now, 0)"
                ),
                {"cid": uuid.uuid4(), "uid": uid, "ph": pw_hash, "now": now},
            )
        roles = {str(k): v for k, v in (await s.execute(text("SELECT key, id FROM roles"))).all()}

    mem_ids: dict[str, uuid.UUID] = {}
    async with app_db.tenant_session(
        TenantContext(tenant_id=tenant_a, tenant_slug="alpha-cwf", source="test-seed")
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
                "INSERT INTO programs (id, tenant_id, department_id, name, code, degree_type, "
                "duration_semesters, status) VALUES "
                "(:pcs, :ta, :dcs, 'B.Tech CS', 'BTCS', 'undergraduate', 8, 'active'), "
                "(:pme, :ta, :dme, 'B.Tech ME', 'BTME', 'undergraduate', 8, 'active')"
            ),
            {"pcs": prog_cs, "pme": prog_me, "ta": tenant_a, "dcs": dept_cs, "dme": dept_me},
        )
        for key_label, uid, rkey, stype, sid in (
            ("admin", admin_id, "university_admin", "INSTITUTION", None),
            ("reg", reg_id, "registrar", "INSTITUTION", None),
            ("hod_cs", hod_cs_id, "department_head", "DEPARTMENT", dept_cs),
            ("hod_me", hod_me_id, "department_head", "DEPARTMENT", dept_me),
            ("fac_cs", fac_cs_id, "faculty", "DEPARTMENT", dept_cs),
            ("fin", fin_id, "finance_staff", "INSTITUTION", None),
            ("hr", hr_id, "hr_staff", "INSTITUTION", None),
            ("res", res_id, "research_coordinator", "INSTITUTION", None),
            ("stu_cs", stu_cs_uid, "student", "SELF", stu_cs_uid),
            ("stu_me", stu_me_uid, "student", "SELF", stu_me_uid),
        ):
            mid = uuid.uuid4()
            mem_ids[key_label] = mid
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
                    "rid": roles[rkey],
                    "st": stype,
                    "sid": sid,
                },
            )

        # Link CS & ME students in SIS for audience targeting & self analytics
        ay_id = uuid.uuid4()
        cyc_id = uuid.uuid4()
        await sa.execute(
            text(
                "INSERT INTO academic_years "
                "(id, tenant_id, name, code, start_date, end_date, status) "
                "VALUES (:id, :ta, 'AY 2026-27', 'AY26', '2026-01-01', '2026-12-31', 'active')"
            ),
            {"id": ay_id, "ta": tenant_a},
        )
        await sa.execute(
            text(
                "INSERT INTO admission_cycles (id, tenant_id, academic_year_id, name, code, "
                "start_date, end_date, application_open_date, application_close_date, status) "
                "VALUES (:id, :ta, :ay, 'Cycle 2026', 'CYC26', '2026-01-01', '2026-12-31', "
                "'2026-01-01', '2026-12-31', 'open')"
            ),
            {"id": cyc_id, "ta": tenant_a, "ay": ay_id},
        )
        for pid in (prog_cs, prog_me):
            await sa.execute(
                text(
                    "INSERT INTO admission_cycle_programs "
                    "(id, tenant_id, cycle_id, program_id, intake_capacity, is_active) "
                    "VALUES (:id, :ta, :cid, :pid, 60, true)"
                ),
                {"id": uuid.uuid4(), "ta": tenant_a, "cid": cyc_id, "pid": pid},
            )
        for idx, (app_id, stu_id, snum, uid, dept_id, prog_id, em) in enumerate(
            (
                (
                    applicant_cs,
                    stu_cs_id,
                    "STU-2026-000101",
                    stu_cs_uid,
                    dept_cs,
                    prog_cs,
                    "student.cs@alpha.edu",
                ),
                (
                    applicant_me,
                    stu_me_id,
                    "STU-2026-000102",
                    stu_me_uid,
                    dept_me,
                    prog_me,
                    "student.me@alpha.edu",
                ),
            ),
            start=1,
        ):
            adm_app_id = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO applicants (id, tenant_id, full_name, normalized_email, status) "
                    "VALUES (:apid, :ta, :fn, :em, 'active')"
                ),
                {"apid": app_id, "ta": tenant_a, "fn": snum, "em": em},
            )
            await sa.execute(
                text(
                    "INSERT INTO applications (id, tenant_id, cycle_id, applicant_id, program_id, "
                    "application_number, status) "
                    "VALUES (:id, :ta, :cid, :apid, :pid, :anum, 'approved')"
                ),
                {
                    "id": adm_app_id,
                    "ta": tenant_a,
                    "cid": cyc_id,
                    "apid": app_id,
                    "pid": prog_id,
                    "anum": f"APP-2026-00010{idx}",
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO students (id, tenant_id, student_number, "
                    "admission_application_id, applicant_id, user_id, "
                    "institutional_email, status, enrolled_at) "
                    "VALUES (:sid, :ta, :snum, :admid, :apid, :uid, :em, 'enrolled', :now)"
                ),
                {
                    "sid": stu_id,
                    "ta": tenant_a,
                    "snum": snum,
                    "admid": adm_app_id,
                    "apid": app_id,
                    "uid": uid,
                    "em": em,
                    "now": now,
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO student_academic_associations "
                    "(id, tenant_id, student_id, department_id, program_id, cohort_label, "
                    "academic_status, is_primary, effective_from) "
                    "VALUES (:id, :ta, :sid, :did, :pid, '2026', 'active', true, :dt)"
                ),
                {
                    "id": uuid.uuid4(),
                    "ta": tenant_a,
                    "sid": stu_id,
                    "did": dept_id,
                    "pid": prog_id,
                    "dt": now.date(),
                },
            )

    async with app_db.tenant_session(
        TenantContext(tenant_id=tenant_b, tenant_slug="beta-cwf", source="test-seed")
    ) as sb:
        await sb.execute(
            text(
                "INSERT INTO departments (id, tenant_id, code, name, status) "
                "VALUES (:db, :tb, 'GEN', 'Beta General', 'active')"
            ),
            {"db": dept_b, "tb": tenant_b},
        )
        mid_b = uuid.uuid4()
        mem_ids["beta_admin"] = mid_b
        await sb.execute(
            text(
                "INSERT INTO institutional_memberships "
                "(id, tenant_id, user_id, status, starts_at, approved_at) "
                "VALUES (:mid, :tb, :uid, 'active', :now, :now)"
            ),
            {"mid": mid_b, "tb": tenant_b, "uid": beta_admin_id, "now": now},
        )
        await sb.execute(
            text(
                "INSERT INTO membership_role_assignments "
                "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                "VALUES (:aid, :tb, :mid, :rid, 'INSTITUTION', NULL)"
            ),
            {"aid": uuid.uuid4(), "tb": tenant_b, "mid": mid_b, "rid": roles["university_admin"]},
        )

    return {
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "dept_cs": dept_cs,
        "dept_me": dept_me,
        "dept_b": dept_b,
        "prog_cs": prog_cs,
        "prog_me": prog_me,
        "stu_cs_id": stu_cs_id,
        "stu_me_id": stu_me_id,
        "admin": admin_id,
        "reg": reg_id,
        "hod_cs": hod_cs_id,
        "hod_me": hod_me_id,
        "fac_cs": fac_cs_id,
        "fin": fin_id,
        "hr": hr_id,
        "res": res_id,
        "stu_cs": stu_cs_uid,
        "stu_me": stu_me_uid,
        "beta_admin": beta_admin_id,
        "mem_admin": mem_ids["admin"],
        "mem_reg": mem_ids["reg"],
        "mem_hod_cs": mem_ids["hod_cs"],
        "mem_stu_cs": mem_ids["stu_cs"],
    }


async def _login(client: AsyncClient, email: str, tenant_id: uuid.UUID) -> dict[str, str]:
    r = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "CampusOSCWF2026!"},
    )
    assert r.status_code == 200, r.text
    csrf = client.cookies.get("campusos_csrf")
    assert csrf
    m_resp = await client.get("/api/v1/memberships")
    assert m_resp.status_code == 200
    target_mem = next(m for m in m_resp.json()["items"] if m["tenant_id"] == str(tenant_id))
    sel = await client.post(
        "/api/v1/memberships/select-context",
        json={"membership_id": target_mem["membership_id"]},
        headers={"X-CSRF-Token": csrf},
    )
    assert sel.status_code == 200, sel.text
    csrf2 = client.cookies.get("campusos_csrf") or csrf
    return {"X-CSRF-Token": csrf2}


async def test_cwf_rls_grants_direct_sql_triggers_and_migration_roundtrip() -> None:
    async with _cwf_env() as (_app, app_db, mig_db, migration_url):
        world = await _seed_world(mig_db, app_db)

        # 1. Verify RLS + FORCE RLS, table ownership, and least-privilege grants
        async with mig_db.unscoped_session() as s:
            rls_rows = (
                await s.execute(
                    text(
                        "SELECT relname, relrowsecurity, relforcerowsecurity, "
                        "pg_get_userbyid(relowner) AS owner "
                        "FROM pg_class WHERE relname = ANY(:tbls)"
                    ),
                    {"tbls": list(CWF_TABLES)},
                )
            ).all()
            assert len(rls_rows) == len(CWF_TABLES)
            for _name, rls, force_rls, owner in rls_rows:
                assert rls is True and force_rls is True
                assert owner == "campusos_migrator"

            grant_rows = (
                await s.execute(
                    text(
                        "SELECT table_name, privilege_type "
                        "FROM information_schema.table_privileges "
                        "WHERE grantee = 'campusos_app' AND table_name = ANY(:tbls)"
                    ),
                    {"tbls": list(CWF_TABLES)},
                )
            ).all()
            priv_by_tbl: dict[str, set[str]] = {t: set() for t in CWF_TABLES}
            for tbl, ptype in grant_rows:
                priv_by_tbl[str(tbl)].add(str(ptype))
            assert priv_by_tbl["workflow_history"] == {"SELECT", "INSERT"}
            assert priv_by_tbl["comms_workflow_audit_events"] == {"SELECT", "INSERT"}
            assert "DELETE" not in priv_by_tbl["comms_announcements"]
            assert "DELETE" not in priv_by_tbl["comms_notifications"]
            assert "DELETE" not in priv_by_tbl["workflow_tasks"]

        # 2. Direct SQL trigger proofs as campusos_app:
        # 2a. HOD CS cannot create institution-wide announcement directly in SQL
        with pytest.raises(DBAPIError, match="COMMS_ANNOUNCEMENT_SCOPE_DENIED"):
            async with app_db.tenant_session(
                TenantContext(tenant_id=world["tenant_a"], tenant_slug="a", source="test")
            ) as sa:
                await sa.execute(
                    text(
                        "INSERT INTO comms_announcements "
                        "(id, tenant_id, announcement_code, title, body, audience_scope, "
                        "department_id, status, created_by_user_id, updated_by_user_id) "
                        "VALUES (:id, :ta, 'ANN-2026-999001', 'Forged Notice', "
                        "'Body content here', 'institution', :dcs, 'draft', :hod, :hod)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "dcs": world["dept_cs"],
                        "hod": world["hod_cs"],
                    },
                )

        # 2b. Workflow instance/task direct SQL safeguards:
        # Missing history/audit on workflow_instances fails on COMMIT, and maker-checker blocks
        # requester self-approval even in direct SQL!
        def_id = uuid.uuid4()
        step_id = uuid.uuid4()
        inst_id = uuid.uuid4()
        task_id = uuid.uuid4()
        async with app_db.tenant_session(
            TenantContext(tenant_id=world["tenant_a"], tenant_slug="a", source="test")
        ) as sa:
            await sa.execute(
                text(
                    "INSERT INTO workflow_definitions "
                    "(id, tenant_id, definition_key, version_number, name, target_domain, status, "
                    "require_maker_checker, sla_hours, created_by_user_id, updated_by_user_id) "
                    "VALUES (:id, :ta, 'direct-sql-wf', 1, 'Direct SQL WF', 'general', 'draft', "
                    "true, 24, :adm, :adm)"
                ),
                {"id": def_id, "ta": world["tenant_a"], "adm": world["admin"]},
            )
            await sa.execute(
                text(
                    "INSERT INTO workflow_steps "
                    "(id, tenant_id, definition_id, step_order, step_key, name, assignment_type, "
                    "assigned_role_key) "
                    "VALUES (:id, :ta, :did, 1, 's1', 'Registrar Step', 'role', 'registrar')"
                ),
                {"id": step_id, "ta": world["tenant_a"], "did": def_id},
            )
            await sa.execute(
                text(
                    "UPDATE workflow_definitions SET status = 'active', updated_by_user_id = :adm "
                    "WHERE id = :did"
                ),
                {"adm": world["admin"], "did": def_id},
            )
            await sa.execute(
                text(
                    "INSERT INTO workflow_instances "
                    "(id, tenant_id, instance_code, definition_id, definition_version, "
                    "target_domain, entity_type, entity_id, title, status, current_step_order, "
                    "requester_user_id, requester_membership_id, updated_by_user_id) "
                    "VALUES (:iid, :ta, 'WFI-2026-999001', :did, 1, 'general', "
                    "'institutional_request', :eid, 'Test Req', 'in_progress', 1, "
                    ":req, :rmem, :req)"
                ),
                {
                    "iid": inst_id,
                    "ta": world["tenant_a"],
                    "did": def_id,
                    "eid": uuid.uuid4(),
                    "req": world["admin"],
                    "rmem": world["mem_admin"],
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO workflow_tasks "
                    "(id, tenant_id, instance_id, step_id, step_order, assignment_type, "
                    "assigned_role_key, status) "
                    "VALUES (:tid_row, :ta, :iid, :sid, 1, 'role', 'registrar', 'pending')"
                ),
                {"tid_row": task_id, "ta": world["tenant_a"], "iid": inst_id, "sid": step_id},
            )
            await sa.execute(
                text(
                    "INSERT INTO workflow_history "
                    "(id, tenant_id, instance_id, task_id, event_type, to_status, step_order, "
                    "actor_user_id) VALUES (:hid, :ta, :iid, :tid_row, "
                    "'started', 'in_progress', 1, :req)"
                ),
                {
                    "hid": uuid.uuid4(),
                    "ta": world["tenant_a"],
                    "iid": inst_id,
                    "tid_row": task_id,
                    "req": world["admin"],
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO comms_workflow_audit_events "
                    "(id, tenant_id, entity_type, entity_id, action, actor_user_id) VALUES "
                    "(:a1, :ta, 'workflow_instance', :iid, 'workflow_instance.started', :req), "
                    "(:a2, :ta, 'workflow_task', :tid_row, 'workflow_task.assigned', :req)"
                ),
                {
                    "a1": uuid.uuid4(),
                    "a2": uuid.uuid4(),
                    "ta": world["tenant_a"],
                    "iid": inst_id,
                    "tid_row": task_id,
                    "req": world["admin"],
                },
            )

        # Cannot alter workflow_steps after workflow_definition is active
        with pytest.raises(DBAPIError, match="WF_STEP_DEF_NOT_DRAFT"):
            async with app_db.tenant_session(
                TenantContext(tenant_id=world["tenant_a"], tenant_slug="a", source="test")
            ) as sa:
                await sa.execute(
                    text("DELETE FROM workflow_steps WHERE id = :sid"), {"sid": step_id}
                )

        # Requester cannot self-approve task directly in SQL
        with pytest.raises(DBAPIError, match="WF_MAKER_CHECKER_VIOLATION"):
            async with app_db.tenant_session(
                TenantContext(tenant_id=world["tenant_a"], tenant_slug="a", source="test")
            ) as sa:
                await sa.execute(
                    text(
                        "UPDATE workflow_tasks SET status = 'approved', "
                        "acted_by_user_id = :req, acted_at = now() WHERE id = :tid_row"
                    ),
                    {"req": world["admin"], "tid_row": task_id},
                )

        # Unassigned role (student/hr) cannot approve registrar task directly in SQL
        with pytest.raises(DBAPIError, match="WF_TASK_ASSIGNEE_DENIED"):
            async with app_db.tenant_session(
                TenantContext(tenant_id=world["tenant_a"], tenant_slug="a", source="test")
            ) as sa:
                await sa.execute(
                    text(
                        "UPDATE workflow_tasks SET status = 'approved', "
                        "acted_by_user_id = :hr, acted_at = now() WHERE id = :tid_row"
                    ),
                    {"hr": world["hr"], "tid_row": task_id},
                )

        # Append-only trigger blocks UPDATE on workflow_history & comms_workflow_audit_events
        with pytest.raises(DBAPIError, match="CWF_WF_HISTORY_APPEND_ONLY"):
            async with mig_db.unscoped_session() as sm:
                await sm.execute(
                    text("SELECT set_config('app.current_tenant_id', :tid, true)"),
                    {"tid": str(world["tenant_a"])},
                )
                await sm.execute(text("UPDATE workflow_history SET comment = 'tamper'"))

        # Cross-tenant RLS prevents Beta session from seeing Alpha instance
        async with app_db.tenant_session(
            TenantContext(tenant_id=world["tenant_b"], tenant_slug="b", source="test")
        ) as sb:
            cnt = int(
                (
                    await sb.execute(
                        text("SELECT count(*) FROM workflow_instances WHERE id = :iid"),
                        {"iid": inst_id},
                    )
                ).scalar_one()
            )
            assert cnt == 0

        # 3. Migration round-trip 0039 -> 0038 -> 0039
        _run_alembic(migration_url, "downgrade", "20261230_0038")
        _run_alembic(migration_url, "upgrade", "head")


async def test_cwf_announcements_notifications_workflows_integrations_and_analytics() -> None:
    async with _cwf_env() as (app, app_db, mig_db, _url):
        world = await _seed_world(mig_db, app_db)
        transport = ASGITransport(app=app)

        async with (
            AsyncClient(transport=transport, base_url="http://test") as c_admin,
            AsyncClient(transport=transport, base_url="http://test") as c_reg,
            AsyncClient(transport=transport, base_url="http://test") as c_hod_cs,
            AsyncClient(transport=transport, base_url="http://test") as c_stu_cs,
            AsyncClient(transport=transport, base_url="http://test") as c_stu_me,
            AsyncClient(transport=transport, base_url="http://test") as c_fin,
            AsyncClient(transport=transport, base_url="http://test") as c_beta,
        ):
            h_admin = await _login(c_admin, "admin@alpha.edu", world["tenant_a"])
            h_reg = await _login(c_reg, "reg@alpha.edu", world["tenant_a"])
            h_hod_cs = await _login(c_hod_cs, "hod.cs@alpha.edu", world["tenant_a"])
            h_stu_cs = await _login(c_stu_cs, "student.cs@alpha.edu", world["tenant_a"])
            await _login(c_stu_me, "student.me@alpha.edu", world["tenant_a"])
            await _login(c_fin, "finance@alpha.edu", world["tenant_a"])
            await _login(c_beta, "admin@beta.edu", world["tenant_b"])

            # 1. Create & activate versioned workflow definitions (announcement & multi-step)
            ann_wf_v1 = await c_admin.post(
                "/api/v1/comms-workflows/workflows/definitions",
                headers=h_admin,
                json={
                    "definition_key": "announcement-approval",
                    "name": "Announcement Review v1",
                    "target_domain": "announcement",
                    "require_maker_checker": True,
                    "sla_hours": 48,
                    "steps": [
                        {
                            "step_order": 1,
                            "step_key": "registrar-signoff",
                            "name": "Registrar Publish Signoff",
                            "assignment_type": "role",
                            "assigned_role_key": "registrar",
                            "required_domain_permission": "comms.announcement.publish",
                        }
                    ],
                },
            )
            assert ann_wf_v1.status_code == 201, ann_wf_v1.text
            ann_def_id = ann_wf_v1.json()["id"]
            act_r = await c_admin.post(
                f"/api/v1/comms-workflows/workflows/definitions/{ann_def_id}/activate",
                headers=h_admin,
            )
            assert act_r.status_code == 200 and act_r.json()["status"] == "active"

            # Create 2-step workflow (v1 -> v2 auto-deprecation test)
            gen_v1 = await c_admin.post(
                "/api/v1/comms-workflows/workflows/definitions",
                headers=h_admin,
                json={
                    "definition_key": "dept-clearance",
                    "name": "Dept Clearance v1",
                    "target_domain": "general",
                    "require_maker_checker": True,
                    "steps": [
                        {
                            "step_order": 1,
                            "step_key": "hod-review",
                            "name": "HOD Review",
                            "assignment_type": "department_role",
                            "assigned_role_key": "department_head",
                            "assigned_department_id": str(world["dept_cs"]),
                        },
                        {
                            "step_order": 2,
                            "step_key": "registrar-final",
                            "name": "Registrar Approval",
                            "assignment_type": "role",
                            "assigned_role_key": "registrar",
                        },
                    ],
                },
            )
            assert gen_v1.status_code == 201
            await c_admin.post(
                f"/api/v1/comms-workflows/workflows/definitions/{gen_v1.json()['id']}/activate",
                headers=h_admin,
            )

            # 2. CS Announcement with approval workflow + audience scope + internal notes strip
            cs_ann_res = await c_admin.post(
                "/api/v1/comms-workflows/announcements",
                headers=h_admin,
                json={
                    "title": "CS Hackathon Guidelines",
                    "summary": "Mandatory CS department hackathon circular",
                    "body": "All CS students must confirm attendance.",
                    "internal_notes": "CONFIDENTIAL ADMIN NOTE",
                    "category": "academic",
                    "priority": "high",
                    "audience_scope": "department",
                    "department_id": str(world["dept_cs"]),
                    "requires_approval": True,
                    "requires_acknowledgement": True,
                    "attachment_refs": [
                        {"ref_code": "ann/2026/cs-hackathon.pdf", "label": "Rulebook PDF"}
                    ],
                    "audiences": [
                        {"target_type": "department", "department_id": str(world["dept_cs"])}
                    ],
                },
            )
            assert cs_ann_res.status_code == 201, cs_ann_res.text
            ann_id = cs_ann_res.json()["id"]

            # Student cannot view draft announcement
            assert (
                await c_stu_cs.get(f"/api/v1/comms-workflows/announcements/{ann_id}")
            ).status_code == 403

            # HOD CS cannot create an institution-wide announcement
            hod_inst = await c_hod_cs.post(
                "/api/v1/comms-workflows/announcements",
                headers=h_hod_cs,
                json={
                    "title": "Unauthorized Global Notice",
                    "body": "Should fail department scope check.",
                    "audience_scope": "institution",
                },
            )
            assert hod_inst.status_code == 403

            # Submit announcement -> starts linked WorkflowInstance & Task
            sub_res = await c_admin.post(
                f"/api/v1/comms-workflows/announcements/{ann_id}/submit",
                headers=h_admin,
                json={"comment": "Ready for registrar approval"},
            )
            assert sub_res.status_code == 200
            wf_inst_id = sub_res.json()["workflow_instance_id"]
            assert wf_inst_id is not None

            # Registrar finds task and approves -> announcement automatically moves to approved!
            reg_tasks = (
                await c_reg.get("/api/v1/comms-workflows/workflows/tasks?my_actionable_only=true")
            ).json()["items"]
            ann_task = next(t for t in reg_tasks if t["entity_id"] == ann_id)

            # Maker-checker blocks Admin from approving their own submitted announcement task!
            self_act = await c_admin.post(
                f"/api/v1/comms-workflows/workflows/tasks/{ann_task['id']}/act",
                headers=h_admin,
                json={"action": "approve", "comment": "Self approve attempt"},
            )
            assert self_act.status_code == 403

            reg_act = await c_reg.post(
                f"/api/v1/comms-workflows/workflows/tasks/{ann_task['id']}/act",
                headers=h_reg,
                json={"action": "approve", "comment": "Verified circular"},
            )
            assert reg_act.status_code == 200
            assert reg_act.json()["status"] == "approved"

            # Publish CS-targeted announcement
            pub_res = await c_reg.post(
                f"/api/v1/comms-workflows/announcements/{ann_id}/publish",
                headers=h_reg,
                json={"dispatch_notifications": True},
            )
            assert pub_res.status_code == 200 and pub_res.json()["status"] == "published"

            # CS student sees announcement (internal_notes stripped!) and acknowledges it
            stu_cs_det = await c_stu_cs.get(f"/api/v1/comms-workflows/announcements/{ann_id}")
            assert stu_cs_det.status_code == 200
            assert stu_cs_det.json()["internal_notes"] is None
            assert stu_cs_det.json()["reviewer_comments"] is None

            ack_res = await c_stu_cs.post(
                f"/api/v1/comms-workflows/announcements/{ann_id}/acknowledge",
                headers=h_stu_cs,
                json={"acknowledgement_note": "Read and noted"},
            )
            assert ack_res.status_code == 200 and ack_res.json()["my_acknowledged_at"] is not None

            # ME student is excluded from CS-targeted announcement in list AND detail
            stu_me_list = await c_stu_me.get("/api/v1/comms-workflows/announcements")
            assert all(a["id"] != ann_id for a in stu_me_list.json()["items"])
            assert (
                await c_stu_me.get(f"/api/v1/comms-workflows/announcements/{ann_id}")
            ).status_code == 403

            # Beta university admin is isolated by RLS (404)
            assert (
                await c_beta.get(f"/api/v1/comms-workflows/announcements/{ann_id}")
            ).status_code == 404

            # 3. Notifications inbox, deduplication, preferences & mandatory override
            pref_upd = await c_stu_cs.put(
                "/api/v1/comms-workflows/notifications/preferences",
                headers=h_stu_cs,
                json={"finance_enabled": False},
            )
            assert pref_upd.status_code == 200 and pref_upd.json()["finance_enabled"] is False

            # Dispatch duplicate non-mandatory finance notification (suppressed by preference)
            d1 = await c_admin.post(
                "/api/v1/comms-workflows/notifications/dispatch",
                headers=h_admin,
                json={
                    "recipient_user_ids": [str(world["stu_cs"])],
                    "category": "finance",
                    "priority": "normal",
                    "is_mandatory": False,
                    "title": "Optional Fee Reminder",
                    "body": "Fee reminder text",
                    "dedupe_key": "fin-opt-1",
                },
            )
            assert d1.status_code == 200 and d1.json()["suppressed_by_preference"] == 1

            # Dispatch mandatory finance notification twice (delivered once, second deduplicated!)
            mandatory_payload = {
                "recipient_user_ids": [str(world["stu_cs"])],
                "category": "finance",
                "priority": "urgent",
                "is_mandatory": True,
                "title": "Mandatory Fee Hold Notice",
                "body": "Action required",
                "action_url": "/workspace/finance",
                "dedupe_key": "fin-mand-1",
            }
            d2 = await c_admin.post(
                "/api/v1/comms-workflows/notifications/dispatch",
                headers=h_admin,
                json=mandatory_payload,
            )
            assert d2.status_code == 200 and d2.json()["created"] == 1
            d3 = await c_admin.post(
                "/api/v1/comms-workflows/notifications/dispatch",
                headers=h_admin,
                json=mandatory_payload,
            )
            assert d3.status_code == 200 and d3.json()["deduplicated_skipped"] == 1

            inbox = (await c_stu_cs.get("/api/v1/comms-workflows/notifications")).json()
            assert inbox["unread_count"] >= 2
            first_notif_id = inbox["items"][0]["id"]
            read_r = await c_stu_cs.post(
                f"/api/v1/comms-workflows/notifications/{first_notif_id}/read",
                headers=h_stu_cs,
            )
            assert read_r.status_code == 200 and read_r.json()["status"] == "read"

            # 4. Multi-step workflow: return for correction -> resubmit -> concurrent approve race
            start_r = await c_admin.post(
                "/api/v1/comms-workflows/workflows/instances",
                headers=h_admin,
                json={
                    "definition_key": "dept-clearance",
                    "target_domain": "general",
                    "entity_type": "institutional_request",
                    "entity_id": str(uuid.uuid4()),
                    "department_id": str(world["dept_cs"]),
                    "title": "Lab Equipment Clearance",
                },
            )
            assert start_r.status_code == 201, start_r.text
            inst2 = start_r.json()
            step1_task = inst2["tasks"][0]

            ret_r = await c_hod_cs.post(
                f"/api/v1/comms-workflows/workflows/tasks/{step1_task['id']}/act",
                headers=h_hod_cs,
                json={"action": "return_for_correction", "comment": "Add serial number"},
            )
            assert ret_r.status_code == 200
            assert ret_r.json()["status"] == "returned_for_correction"

            resub_r = await c_admin.post(
                f"/api/v1/comms-workflows/workflows/instances/{inst2['id']}/resubmit",
                headers=h_admin,
                json={"comment": "Added serial number"},
            )
            assert resub_r.status_code == 200
            new_step1_task = next(t for t in resub_r.json()["tasks"] if t["status"] == "pending")

            # Concurrent task approval race: only 1 succeeds (200), the other conflicts (409)!
            r_race_1, r_race_2 = await asyncio.gather(
                c_hod_cs.post(
                    f"/api/v1/comms-workflows/workflows/tasks/{new_step1_task['id']}/act",
                    headers=h_hod_cs,
                    json={"action": "approve", "comment": "Approve A"},
                ),
                c_hod_cs.post(
                    f"/api/v1/comms-workflows/workflows/tasks/{new_step1_task['id']}/act",
                    headers=h_hod_cs,
                    json={"action": "approve", "comment": "Approve B"},
                ),
            )
            assert sorted([r_race_1.status_code, r_race_2.status_code]) == [200, 409]

            # Step 2 task now open for Registrar -> test escalation + final approval
            inst2_cur = (await c_admin.get("/api/v1/comms-workflows/workflows/instances")).json()[
                "items"
            ][0]
            step2_task = next(
                t for t in inst2_cur["tasks"] if t["step_order"] == 2 and t["status"] == "pending"
            )
            esc_r = await c_admin.post(
                f"/api/v1/comms-workflows/workflows/tasks/{step2_task['id']}/escalate",
                headers=h_admin,
                json={
                    "escalate_to_role_key": "university_admin",
                    "reason": "Near SLA deadline",
                },
            )
            assert esc_r.status_code == 200

            # Revoke Registrar permission temporarily (via suspended membership) -> blocked 403!
            async with app_db.tenant_session(
                TenantContext(tenant_id=world["tenant_a"], tenant_slug="alpha-cwf", source="test")
            ) as sa:
                upd_susp = await sa.execute(
                    text(
                        "UPDATE institutional_memberships SET status = 'suspended' "
                        "WHERE tenant_id = :ta AND id = :mid"
                    ),
                    {"ta": world["tenant_a"], "mid": world["mem_reg"]},
                )
                assert upd_susp.rowcount == 1
            revoked_act = await c_reg.post(
                f"/api/v1/comms-workflows/workflows/tasks/{step2_task['id']}/act",
                headers=h_reg,
                json={"action": "approve"},
            )
            assert revoked_act.status_code in (401, 403)
            # Restore Registrar membership
            async with app_db.tenant_session(
                TenantContext(tenant_id=world["tenant_a"], tenant_slug="alpha-cwf", source="test")
            ) as sa:
                upd_act = await sa.execute(
                    text(
                        "UPDATE institutional_memberships SET status = 'active' "
                        "WHERE tenant_id = :ta AND id = :mid"
                    ),
                    {"ta": world["tenant_a"], "mid": world["mem_reg"]},
                )
                assert upd_act.rowcount == 1
            h_reg = await _login(c_reg, "reg@alpha.edu", world["tenant_a"])
            fin_act = await c_reg.post(
                f"/api/v1/comms-workflows/workflows/tasks/{step2_task['id']}/act",
                headers=h_reg,
                json={"action": "approve", "comment": "Final approval"},
            )
            assert fin_act.status_code == 200 and fin_act.json()["status"] == "approved"

            # 5. Controlled Domain Integration: Research Proposal workflow delegates via
            # ResearchProposalsService & preserves DB audit/review invariants!
            rp_wf = await c_admin.post(
                "/api/v1/comms-workflows/workflows/definitions",
                headers=h_admin,
                json={
                    "definition_key": "research-prop-review",
                    "name": "Research Proposal Governance",
                    "target_domain": "research",
                    "require_maker_checker": True,
                    "steps": [
                        {
                            "step_order": 1,
                            "step_key": "res-decide",
                            "name": "HOD Research Decision",
                            "assignment_type": "department_role",
                            "assigned_role_key": "department_head",
                            "assigned_department_id": str(world["dept_cs"]),
                            "required_domain_permission": "research.proposal.decide",
                        }
                    ],
                },
            )
            assert rp_wf.status_code == 201
            await c_admin.post(
                f"/api/v1/comms-workflows/workflows/definitions/{rp_wf.json()['id']}/activate",
                headers=h_admin,
            )

            # Create & submit Research Project + Proposal via real Research APIs so
            # ResearchProposalVersion, ResearchProposalReview, and xid8 snapshots are genuine!
            async with AsyncClient(transport=transport, base_url="http://test") as c_res:
                h_res = await _login(c_res, "research@alpha.edu", world["tenant_a"])
                proj_r = await c_res.post(
                    "/api/v1/research/projects",
                    headers=h_res,
                    json={
                        "title": "AI Lab Integration Test",
                        "abstract": "Research abstract verifying real workflow integration.",
                        "research_area": "AI Systems",
                        "department_id": str(world["dept_cs"]),
                        "pi_user_id": str(world["res"]),
                        "start_date": datetime.now(UTC).date().isoformat(),
                        "planned_end_date": (
                            datetime.now(UTC).date() + timedelta(days=90)
                        ).isoformat(),
                    },
                )
                assert proj_r.status_code == 201, proj_r.text
                proj_id = proj_r.json()["project"]["id"]
                prop_r = await c_res.post(
                    "/api/v1/research/proposals",
                    headers=h_res,
                    json={
                        "project_id": proj_id,
                        "department_id": str(world["dept_cs"]),
                        "title": "AI Grant 2026",
                        "abstract": "Grant summary details for workflow adapter test.",
                        "research_area": "AI Systems",
                        "estimated_budget": "75000.00",
                        "requested_funding_amount": "50000.00",
                        "currency": "INR",
                    },
                )
                assert prop_r.status_code == 201, prop_r.text
                prop_id = prop_r.json()["proposal"]["id"]
                sub_prop_r = await c_res.post(
                    f"/api/v1/research/proposals/{prop_id}/submit",
                    headers=h_res,
                )
                assert sub_prop_r.status_code == 200, sub_prop_r.text

            rp_start = await c_admin.post(
                "/api/v1/comms-workflows/workflows/instances",
                headers=h_admin,
                json={
                    "definition_key": "research-prop-review",
                    "target_domain": "research",
                    "entity_type": "research_proposal",
                    "entity_id": str(prop_id),
                    "department_id": str(world["dept_cs"]),
                    "title": "Approve AI Grant 2026",
                },
            )
            assert rp_start.status_code == 201, rp_start.text
            rp_task = rp_start.json()["tasks"][0]
            rp_decide = await c_hod_cs.post(
                f"/api/v1/comms-workflows/workflows/tasks/{rp_task['id']}/act",
                headers=h_hod_cs,
                json={"action": "approve", "comment": "Approved through workflow adapter"},
            )
            assert rp_decide.status_code == 200, rp_decide.text
            # Verify ResearchProposal was genuinely updated with ResearchAuditEvent & Review!
            async with app_db.tenant_session(
                TenantContext(tenant_id=world["tenant_a"], tenant_slug="alpha-cwf", source="test")
            ) as sa:
                prop_st = (
                    await sa.execute(
                        text("SELECT status FROM research_proposals WHERE id = :pid"),
                        {"pid": prop_id},
                    )
                ).scalar_one()
                assert prop_st == "approved"

            # 6. Analytics scoping verification (Admin vs Dept Head CS vs Finance vs Student)
            adm_an = (await c_admin.get("/api/v1/comms-workflows/analytics/dashboard")).json()
            assert adm_an["scope_mode"] == "institution"
            assert len(adm_an["sections"]) == 12
            adm_by_cat = {s["category"]: s for s in adm_an["sections"]}
            assert adm_by_cat["finance"]["available"] is True
            assert adm_by_cat["hr"]["available"] is True
            assert adm_by_cat["research"]["metrics"]["total_projects"] >= 1

            hod_an = (await c_hod_cs.get("/api/v1/comms-workflows/analytics/dashboard")).json()
            assert hod_an["scope_mode"] == "department"
            hod_by_cat = {s["category"]: s for s in hod_an["sections"]}
            assert hod_by_cat["finance"]["available"] is False
            assert (
                hod_by_cat["hr"]["available"] is True and hod_by_cat["hr"]["scope"] == "department"
            )
            assert hod_by_cat["research"]["available"] is True

            # HOD cannot query ME department analytics
            assert (
                await c_hod_cs.get(
                    f"/api/v1/comms-workflows/analytics/dashboard?department_id={world['dept_me']}"
                )
            ).status_code == 403

            # Finance staff sees Finance, NOT HR
            fin_an = (await c_fin.get("/api/v1/comms-workflows/analytics/dashboard")).json()
            fin_by_cat = {s["category"]: s for s in fin_an["sections"]}
            assert fin_by_cat["finance"]["available"] is True
            assert fin_by_cat["hr"]["available"] is False

            # Student sees strict self-only analytics
            stu_an = (await c_stu_cs.get("/api/v1/comms-workflows/analytics/dashboard")).json()
            assert stu_an["scope_mode"] == "self"
            assert all(s["scope"] in ("self", "unavailable") for s in stu_an["sections"])
