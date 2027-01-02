"""Live PostgreSQL & API security suite for CAMPUSOS-022 (Communication, Workflows & Analytics)."""

import asyncio
import json
import os
import subprocess
import sys
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta, timezone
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
        "cyc_id": cyc_id,
        "ay_id": ay_id,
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
        "mem_hod_me": mem_ids["hod_me"],
        "mem_fin": mem_ids["fin"],
        "mem_res": mem_ids["res"],
        "mem_stu_cs": mem_ids["stu_cs"],
        "mem_stu_me": mem_ids["stu_me"],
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
        entity_req_id = uuid.uuid4()
        inst_snap = json.dumps(
            {
                "instance_code": "WFI-2026-999001",
                "definition_id": str(def_id),
                "definition_version": 1,
                "target_domain": "general",
                "entity_type": "institutional_request",
                "entity_id": str(entity_req_id),
                "department_id": None,
                "title": "Test Req",
                "summary": None,
                "status": "in_progress",
                "current_step_order": 1,
                "requester_user_id": str(world["admin"]),
                "requester_membership_id": str(world["mem_admin"]),
                "completed_at": None,
                "cancelled_reason": None,
                "cancelled_by_user_id": None,
                "updated_by_user_id": str(world["admin"]),
                "status_reason": None,
                "domain_action_status": "not_required",
                "domain_action_type": None,
                "domain_action_idempotency_key": None,
                "domain_action_attempt_count": 0,
                "domain_action_last_error": None,
                "domain_action_executed_at": None,
            }
        )
        task_snap = json.dumps(
            {
                "instance_id": str(inst_id),
                "step_id": str(step_id),
                "step_order": 1,
                "assignment_type": "role",
                "assigned_role_key": "registrar",
                "assigned_department_id": None,
                "assigned_user_id": None,
                "required_domain_permission": None,
                "status": "pending",
                "due_at": None,
                "escalated_at": None,
                "escalated_to_role_key": None,
                "escalation_reason": None,
                "acted_by_user_id": None,
                "acted_at": None,
                "decision_comment": None,
                "decision_reason": None,
                "created_by_user_id": str(world["admin"]),
                "updated_by_user_id": str(world["admin"]),
            }
        )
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
                    "requester_user_id, requester_membership_id, updated_by_user_id, "
                    "domain_action_status) "
                    "VALUES (:iid, :ta, 'WFI-2026-999001', :did, 1, 'general', "
                    "'institutional_request', :eid, 'Test Req', 'in_progress', 1, "
                    ":req, :rmem, :req, 'not_required')"
                ),
                {
                    "iid": inst_id,
                    "ta": world["tenant_a"],
                    "did": def_id,
                    "eid": entity_req_id,
                    "req": world["admin"],
                    "rmem": world["mem_admin"],
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO workflow_tasks "
                    "(id, tenant_id, instance_id, step_id, step_order, assignment_type, "
                    "assigned_role_key, status, created_by_user_id, updated_by_user_id) "
                    "VALUES (:tid_row, :ta, :iid, :sid, 1, 'role', 'registrar', 'pending', "
                    ":req, :req)"
                ),
                {
                    "tid_row": task_id,
                    "ta": world["tenant_a"],
                    "iid": inst_id,
                    "sid": step_id,
                    "req": world["admin"],
                },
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
                    "(id, tenant_id, entity_type, entity_id, action, actor_user_id, "
                    "previous_snapshot, new_snapshot) VALUES "
                    "(:a1, :ta, 'workflow_instance', :iid, 'workflow_instance.started', :req, "
                    "NULL, CAST(:isnap AS jsonb)), "
                    "(:a2, :ta, 'workflow_task', :tid_row, 'workflow_task.assigned', :req, "
                    "NULL, CAST(:tsnap AS jsonb))"
                ),
                {
                    "a1": uuid.uuid4(),
                    "a2": uuid.uuid4(),
                    "ta": world["tenant_a"],
                    "iid": inst_id,
                    "tid_row": task_id,
                    "req": world["admin"],
                    "isnap": inst_snap,
                    "tsnap": task_snap,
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
                        "acted_by_user_id = :hr, updated_by_user_id = :hr, "
                        "acted_at = now() WHERE id = :tid_row"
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

        # 3. Migration round-trip 0042 -> 0041 -> 0042 -> 0040 -> 0042 -> 0039 -> 0042
        _run_alembic(migration_url, "downgrade", "20261230_0041")
        _run_alembic(migration_url, "upgrade", "head")
        _run_alembic(migration_url, "downgrade", "20261230_0040")
        _run_alembic(migration_url, "upgrade", "head")
        _run_alembic(migration_url, "downgrade", "20261230_0039")
        async with mig_db.unscoped_session() as s:
            await s.execute(
                text("SELECT set_config('app.current_tenant_id', :tid, true)"),
                {"tid": str(world["tenant_a"])},
            )
            preserved = int(
                (
                    await s.execute(
                        text("SELECT count(*) FROM workflow_instances WHERE id = :iid"),
                        {"iid": inst_id},
                    )
                ).scalar_one()
            )
            assert preserved == 1
        _run_alembic(migration_url, "upgrade", "head")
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


async def test_cwf_022r_workflow_audit_provenance_adversarial() -> None:
    """Priority A adversarial direct-SQL proofs as campusos_app against 0040."""
    async with _cwf_env() as (_app, app_db, mig_db, _url):
        world = await _seed_world(mig_db, app_db)
        ctx_a = TenantContext(tenant_id=world["tenant_a"], tenant_slug="alpha-cwf", source="test")

        # Verify campusos_internal.cwf_consumed_events and trigger fns reject direct campusos_app
        async with mig_db.unscoped_session() as sm:
            row = (
                await sm.execute(
                    text(
                        "SELECT c.relrowsecurity, c.relforcerowsecurity, "
                        "pg_get_userbyid(c.relowner) AS owner "
                        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE n.nspname = 'campusos_internal' "
                        "AND c.relname = 'cwf_consumed_events'"
                    )
                )
            ).one()
            assert row[0] is True and row[1] is True and row[2] == "campusos_migrator"

        for sql_stmt in (
            "SELECT count(*) FROM campusos_internal.cwf_consumed_events",
            "SELECT campusos_internal.claim_cwf_event("
            "'audit_event', gen_random_uuid(), gen_random_uuid())",
            "SELECT public.campusos_verify_wf_instance_audit()",
        ):
            with pytest.raises(DBAPIError):
                async with app_db.tenant_session(ctx_a) as sa:
                    await sa.execute(text(sql_stmt))

        def_id = uuid.uuid4()
        s1_id = uuid.uuid4()
        s2_id = uuid.uuid4()
        async with app_db.tenant_session(ctx_a) as sa:
            await sa.execute(
                text(
                    "INSERT INTO workflow_definitions "
                    "(id, tenant_id, definition_key, version_number, name, target_domain, "
                    "status, require_maker_checker, sla_hours, created_by_user_id, "
                    "updated_by_user_id) "
                    "VALUES (:id, :ta, 'adv-two-step', 1, 'Adv 2 Step', 'general', 'draft', "
                    "true, 48, :adm, :adm)"
                ),
                {"id": def_id, "ta": world["tenant_a"], "adm": world["admin"]},
            )
            for idx, (sid, rkey) in enumerate(
                ((s1_id, "department_head"), (s2_id, "registrar")), 1
            ):
                await sa.execute(
                    text(
                        "INSERT INTO workflow_steps "
                        "(id, tenant_id, definition_id, step_order, step_key, name, "
                        "assignment_type, assigned_role_key) "
                        "VALUES (:sid, :ta, :did, :ord, :sk, :nm, 'role', :rk)"
                    ),
                    {
                        "sid": sid,
                        "ta": world["tenant_a"],
                        "did": def_id,
                        "ord": idx,
                        "sk": f"step-{idx}",
                        "nm": f"Step {idx}",
                        "rk": rkey,
                    },
                )
            await sa.execute(
                text(
                    "UPDATE workflow_definitions SET status = 'active', updated_by_user_id = :adm "
                    "WHERE id = :did"
                ),
                {"adm": world["admin"], "did": def_id},
            )

        def _inst_snap(
            iid: uuid.UUID,
            *,
            code: str,
            eid: uuid.UUID,
            status_val: str = "in_progress",
            step: int = 1,
            completed_at: datetime | None = None,
            cancelled_reason: str | None = None,
            cancelled_by: uuid.UUID | None = None,
            updated_by: uuid.UUID | None = None,
            status_reason: str | None = None,
            etype: str = "institutional_request",
            dom_status: str = "not_required",
            dom_executed_at: datetime | None = None,
        ) -> str:
            upd = updated_by or world["admin"]
            return json.dumps(
                {
                    "instance_code": code,
                    "definition_id": str(def_id),
                    "definition_version": 1,
                    "target_domain": "general",
                    "entity_type": etype,
                    "entity_id": str(eid),
                    "department_id": str(world["dept_cs"]),
                    "title": "Adversarial Inst",
                    "summary": None,
                    "status": status_val,
                    "current_step_order": step,
                    "requester_user_id": str(world["admin"]),
                    "requester_membership_id": str(world["mem_admin"]),
                    "completed_at": completed_at.astimezone(UTC).isoformat()
                    if completed_at
                    else None,
                    "cancelled_reason": cancelled_reason,
                    "cancelled_by_user_id": str(cancelled_by) if cancelled_by else None,
                    "updated_by_user_id": str(upd),
                    "status_reason": status_reason,
                    "domain_action_status": dom_status,
                    "domain_action_type": None,
                    "domain_action_idempotency_key": None,
                    "domain_action_attempt_count": 0,
                    "domain_action_last_error": None,
                    "domain_action_executed_at": dom_executed_at.astimezone(UTC).isoformat()
                    if dom_executed_at
                    else None,
                }
            )

        def _task_snap(
            iid: uuid.UUID,
            *,
            sid: uuid.UUID,
            step: int,
            rkey: str,
            assigned_dept: uuid.UUID | None = None,
            status_val: str = "pending",
            due_at: datetime | None = None,
            escalated_at: datetime | None = None,
            acted_by: uuid.UUID | None = None,
            acted_at: datetime | None = None,
            comment: str | None = None,
            reason: str | None = None,
            created_by: uuid.UUID | None = None,
            updated_by: uuid.UUID | None = None,
        ) -> str:
            cby = created_by or world["admin"]
            uby = updated_by or world["admin"]
            return json.dumps(
                {
                    "instance_id": str(iid),
                    "step_id": str(sid),
                    "step_order": step,
                    "assignment_type": "role",
                    "assigned_role_key": rkey,
                    "assigned_department_id": str(assigned_dept) if assigned_dept else None,
                    "assigned_user_id": None,
                    "required_domain_permission": None,
                    "status": status_val,
                    "due_at": due_at.astimezone(UTC).isoformat() if due_at else None,
                    "escalated_at": escalated_at.astimezone(UTC).isoformat()
                    if escalated_at
                    else None,
                    "escalated_to_role_key": None,
                    "escalation_reason": None,
                    "acted_by_user_id": str(acted_by) if acted_by else None,
                    "acted_at": acted_at.astimezone(UTC).isoformat() if acted_at else None,
                    "decision_comment": comment,
                    "decision_reason": reason,
                    "created_by_user_id": str(cby),
                    "updated_by_user_id": str(uby),
                }
            )

        # Create one legitimate baseline instance & task via SQL so we can test adversarial UPDATEs
        iid = uuid.uuid4()
        t1_id = uuid.uuid4()
        req_eid = uuid.uuid4()
        snap_i0 = _inst_snap(iid, code="WFI-2026-990001", eid=req_eid)
        snap_t1_0 = _task_snap(
            iid, sid=s1_id, step=1, rkey="department_head", assigned_dept=world["dept_cs"]
        )

        async with app_db.tenant_session(ctx_a) as sa:
            await sa.execute(
                text(
                    "INSERT INTO workflow_instances "
                    "(id, tenant_id, instance_code, definition_id, definition_version, "
                    "target_domain, entity_type, entity_id, department_id, title, status, "
                    "current_step_order, requester_user_id, requester_membership_id, "
                    "updated_by_user_id, domain_action_status) "
                    "VALUES (:iid, :ta, 'WFI-2026-990001', :did, 1, 'general', "
                    "'institutional_request', :eid, :dcs, 'Adversarial Inst', 'in_progress', 1, "
                    ":req, :rmem, :req, 'not_required')"
                ),
                {
                    "iid": iid,
                    "ta": world["tenant_a"],
                    "did": def_id,
                    "eid": req_eid,
                    "dcs": world["dept_cs"],
                    "req": world["admin"],
                    "rmem": world["mem_admin"],
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO workflow_tasks "
                    "(id, tenant_id, instance_id, step_id, step_order, assignment_type, "
                    "assigned_role_key, assigned_department_id, status, "
                    "created_by_user_id, updated_by_user_id) "
                    "VALUES (:tid, :ta, :iid, :sid, 1, 'role', 'department_head', "
                    ":dcs, 'pending', :req, :req)"
                ),
                {
                    "tid": t1_id,
                    "ta": world["tenant_a"],
                    "iid": iid,
                    "sid": s1_id,
                    "dcs": world["dept_cs"],
                    "req": world["admin"],
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO workflow_history "
                    "(id, tenant_id, instance_id, task_id, event_type, to_status, "
                    "step_order, actor_user_id) "
                    "VALUES (:hid, :ta, :iid, :tid, 'started', 'in_progress', 1, :req)"
                ),
                {
                    "hid": uuid.uuid4(),
                    "ta": world["tenant_a"],
                    "iid": iid,
                    "tid": t1_id,
                    "req": world["admin"],
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO comms_workflow_audit_events "
                    "(id, tenant_id, entity_type, entity_id, action, actor_user_id, "
                    "previous_snapshot, new_snapshot) "
                    "VALUES (:a1, :ta, 'workflow_instance', :iid, 'workflow_instance.started', "
                    ":req, NULL, CAST(:si AS jsonb)), "
                    "(:a2, :ta, 'workflow_task', :tid, 'workflow_task.assigned', :req, "
                    "NULL, CAST(:st AS jsonb))"
                ),
                {
                    "a1": uuid.uuid4(),
                    "a2": uuid.uuid4(),
                    "ta": world["tenant_a"],
                    "iid": iid,
                    "tid": t1_id,
                    "req": world["admin"],
                    "si": snap_i0,
                    "st": snap_t1_0,
                },
            )

        # Attack 1: Missing audit event on task update
        with pytest.raises(DBAPIError, match="WF_TASK_MISSING_AUDIT"):
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "UPDATE workflow_tasks SET status = 'approved', acted_by_user_id = :hod, "
                        "updated_by_user_id = :hod, acted_at = now() WHERE id = :tid"
                    ),
                    {"hod": world["hod_cs"], "tid": t1_id},
                )
                await sa.execute(
                    text(
                        "INSERT INTO workflow_history (id, tenant_id, instance_id, task_id, "
                        "event_type, from_status, to_status, step_order, actor_user_id) "
                        "VALUES (:hid, :ta, :iid, :tid, 'approved', 'in_progress', "
                        "'in_progress', 1, :hod)"
                    ),
                    {
                        "hid": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "iid": iid,
                        "tid": t1_id,
                        "hod": world["hod_cs"],
                    },
                )

        # Helper to run adversarial step-1 update attempts cleanly
        ts_step1 = datetime(2027, 1, 1, 10, 5, 0, 111111, tzinfo=UTC)
        snap_t1_ok = _task_snap(
            iid,
            sid=s1_id,
            step=1,
            rkey="department_head",
            assigned_dept=world["dept_cs"],
            status_val="approved",
            acted_by=world["hod_cs"],
            acted_at=ts_step1,
            reason="OK",
            updated_by=world["hod_cs"],
        )
        snap_i_step2 = _inst_snap(
            iid,
            code="WFI-2026-990001",
            eid=req_eid,
            step=2,
            updated_by=world["hod_cs"],
            status_reason="OK",
        )

        _omit = object()

        async def _try_step1_sql(
            *,
            audit_actor: uuid.UUID | None = None,
            audit_action: str = "workflow_instance.step_approved",
            audit_entity: uuid.UUID | None = None,
            audit_reason: str | None = "OK",
            audit_prev: str | None = None,
            audit_new: str | None = None,
            hist_actor: uuid.UUID | None = None,
            hist_event: str = "approved",
            hist_task: object = _omit,
        ) -> None:
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "UPDATE workflow_tasks SET status = 'approved', acted_by_user_id = :hod, "
                        "updated_by_user_id = :hod, acted_at = :ts, decision_reason = 'OK' "
                        "WHERE id = :tid"
                    ),
                    {"hod": world["hod_cs"], "tid": t1_id, "ts": ts_step1},
                )
                await sa.execute(
                    text(
                        "UPDATE workflow_instances SET current_step_order = 2, "
                        "status_reason = 'OK', updated_by_user_id = :hod WHERE id = :iid"
                    ),
                    {"hod": world["hod_cs"], "iid": iid},
                )
                await sa.execute(
                    text(
                        "INSERT INTO workflow_history (id, tenant_id, instance_id, task_id, "
                        "event_type, from_status, to_status, step_order, actor_user_id, reason) "
                        "VALUES (:hid, :ta, :iid, :htid, :hev, 'in_progress', "
                        "'in_progress', 1, :ha, 'OK')"
                    ),
                    {
                        "hid": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "iid": iid,
                        "htid": t1_id if hist_task is _omit else hist_task,
                        "hev": hist_event,
                        "ha": hist_actor or world["hod_cs"],
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO comms_workflow_audit_events "
                        "(id, tenant_id, entity_type, entity_id, action, actor_user_id, reason, "
                        "previous_snapshot, new_snapshot) VALUES "
                        "(:a1, :ta, 'workflow_task', :tid, 'workflow_task.approved', :hod, 'OK', "
                        "CAST(:tp AS jsonb), CAST(:tn AS jsonb)), "
                        "(:a2, :ta, 'workflow_instance', :aeid, :aact, :aa, :ar, "
                        "CAST(:ip AS jsonb), CAST(:inw AS jsonb))"
                    ),
                    {
                        "a1": uuid.uuid4(),
                        "a2": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "tid": t1_id,
                        "hod": world["hod_cs"],
                        "tp": snap_t1_0,
                        "tn": snap_t1_ok,
                        "aeid": audit_entity or iid,
                        "aact": audit_action,
                        "aa": audit_actor or world["hod_cs"],
                        "ar": audit_reason,
                        "ip": audit_prev if audit_prev is not None else snap_i0,
                        "inw": audit_new if audit_new is not None else snap_i_step2,
                    },
                )

        # Attack 2: Wrong actor in audit
        with pytest.raises(DBAPIError, match="WF_MISSING_AUDIT"):
            await _try_step1_sql(audit_actor=world["reg"])
        # Attack 3: Wrong action
        with pytest.raises(DBAPIError, match="WF_MISSING_AUDIT"):
            await _try_step1_sql(audit_action="workflow_instance.approved")
        # Attack 4: Wrong entity_id
        with pytest.raises(DBAPIError, match="WF_MISSING_AUDIT"):
            await _try_step1_sql(audit_entity=uuid.uuid4())
        # Attack 5a: Tampered previous snapshot
        with pytest.raises(DBAPIError, match="WF_MISSING_AUDIT"):
            await _try_step1_sql(
                audit_prev=snap_i0.replace('"current_step_order": 1', '"current_step_order": 9')
            )
        # Attack 5b: Incomplete new snapshot (missing key)
        with pytest.raises(DBAPIError, match="WF_MISSING_AUDIT"):
            await _try_step1_sql(audit_new='{"status": "in_progress"}')
        # Attack 6: Wrong audit reason
        with pytest.raises(DBAPIError, match="WF_MISSING_AUDIT"):
            await _try_step1_sql(audit_reason="Forged reason")
        # Attack 7: Forged history (wrong event / wrong task_id / wrong actor)
        with pytest.raises(DBAPIError, match="(WF_TASK_HISTORY_REQUIRED|WF_MISSING_HISTORY)"):
            await _try_step1_sql(hist_event="commented")
        with pytest.raises(DBAPIError, match="(WF_TASK_HISTORY_REQUIRED|WF_MISSING_HISTORY)"):
            await _try_step1_sql(hist_task=None)
        with pytest.raises(DBAPIError, match="(WF_TASK_HISTORY_REQUIRED|WF_MISSING_HISTORY)"):
            await _try_step1_sql(hist_actor=world["reg"])

        # Attack 8: Cross-transaction event reuse & GUC spoofing cannot satisfy a subsequent update
        async with app_db.tenant_session(ctx_a) as sa:
            await sa.execute(
                text(
                    "INSERT INTO comms_workflow_audit_events "
                    "(id, tenant_id, entity_type, entity_id, action, actor_user_id, reason, "
                    "previous_snapshot, new_snapshot) VALUES "
                    "(:a1, :ta, 'workflow_instance', :iid, "
                    "'workflow_instance.step_approved', :hod, "
                    "'OK', CAST(:ip AS jsonb), CAST(:inw AS jsonb))"
                ),
                {
                    "a1": uuid.uuid4(),
                    "ta": world["tenant_a"],
                    "iid": iid,
                    "hod": world["hod_cs"],
                    "ip": snap_i0,
                    "inw": snap_i_step2,
                },
            )
        with pytest.raises(DBAPIError, match="WF_MISSING_AUDIT"):
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text("SELECT set_config('campusos.consumed_cwf_audit_ids', '', true)")
                )
                await sa.execute(
                    text(
                        "UPDATE workflow_tasks SET status = 'approved', acted_by_user_id = :hod, "
                        "updated_by_user_id = :hod, acted_at = :ts1, decision_reason = 'OK' "
                        "WHERE id = :tid"
                    ),
                    {"hod": world["hod_cs"], "tid": t1_id, "ts1": ts_step1},
                )
                await sa.execute(
                    text(
                        "INSERT INTO comms_workflow_audit_events "
                        "(id, tenant_id, entity_type, entity_id, action, actor_user_id, reason, "
                        "previous_snapshot, new_snapshot) VALUES "
                        "(:a_t, :ta, 'workflow_task', :tid, 'workflow_task.approved', :hod, 'OK', "
                        "CAST(:tp AS jsonb), CAST(:tn AS jsonb))"
                    ),
                    {
                        "a_t": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "tid": t1_id,
                        "hod": world["hod_cs"],
                        "tp": snap_t1_0,
                        "tn": snap_t1_ok,
                    },
                )
                await sa.execute(
                    text(
                        "UPDATE workflow_instances SET current_step_order = 2, "
                        "status_reason = 'OK', updated_by_user_id = :hod WHERE id = :iid"
                    ),
                    {"hod": world["hod_cs"], "iid": iid},
                )
                await sa.execute(
                    text(
                        "INSERT INTO workflow_history (id, tenant_id, instance_id, task_id, "
                        "event_type, from_status, to_status, step_order, actor_user_id, reason) "
                        "VALUES (:hid, :ta, :iid, :tid, 'approved', 'in_progress', "
                        "'in_progress', 1, :hod, 'OK')"
                    ),
                    {
                        "hid": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "iid": iid,
                        "tid": t1_id,
                        "hod": world["hod_cs"],
                    },
                )

        # Attack 9: Domain finality blocked in SQL while domain_action_status='pending'
        ext_iid = uuid.uuid4()
        ext_t1 = uuid.uuid4()
        prop_eid = uuid.uuid4()
        async with app_db.tenant_session(ctx_a) as sa:
            await sa.execute(
                text(
                    "INSERT INTO workflow_instances "
                    "(id, tenant_id, instance_code, definition_id, definition_version, "
                    "target_domain, entity_type, entity_id, title, status, current_step_order, "
                    "requester_user_id, requester_membership_id, updated_by_user_id, "
                    "domain_action_status) "
                    "VALUES (:iid, :ta, 'WFI-2026-990002', :did, 1, 'general', "
                    "'research_proposal', :eid, 'Ext Final Guard', 'in_progress', 1, "
                    ":req, :rmem, :req, 'pending')"
                ),
                {
                    "iid": ext_iid,
                    "ta": world["tenant_a"],
                    "did": def_id,
                    "eid": prop_eid,
                    "req": world["admin"],
                    "rmem": world["mem_admin"],
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO workflow_tasks "
                    "(id, tenant_id, instance_id, step_id, step_order, assignment_type, "
                    "assigned_role_key, status, created_by_user_id, updated_by_user_id) "
                    "VALUES (:tid, :ta, :iid, :sid, 1, 'role', 'department_head', "
                    "'pending', :req, :req)"
                ),
                {
                    "tid": ext_t1,
                    "ta": world["tenant_a"],
                    "iid": ext_iid,
                    "sid": s1_id,
                    "req": world["admin"],
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO workflow_history "
                    "(id, tenant_id, instance_id, task_id, event_type, to_status, "
                    "step_order, actor_user_id) "
                    "VALUES (:hid, :ta, :iid, :tid, 'started', 'in_progress', 1, :req)"
                ),
                {
                    "hid": uuid.uuid4(),
                    "ta": world["tenant_a"],
                    "iid": ext_iid,
                    "tid": ext_t1,
                    "req": world["admin"],
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO comms_workflow_audit_events "
                    "(id, tenant_id, entity_type, entity_id, action, actor_user_id, "
                    "previous_snapshot, new_snapshot) "
                    "VALUES (:a1, :ta, 'workflow_instance', :iid, 'workflow_instance.started', "
                    ":req, NULL, CAST(:si AS jsonb)), "
                    "(:a2, :ta, 'workflow_task', :tid, 'workflow_task.assigned', :req, "
                    "NULL, CAST(:st AS jsonb))"
                ),
                {
                    "a1": uuid.uuid4(),
                    "a2": uuid.uuid4(),
                    "ta": world["tenant_a"],
                    "iid": ext_iid,
                    "tid": ext_t1,
                    "req": world["admin"],
                    "si": json.dumps(
                        {
                            "instance_code": "WFI-2026-990002",
                            "definition_id": str(def_id),
                            "definition_version": 1,
                            "target_domain": "general",
                            "entity_type": "research_proposal",
                            "entity_id": str(prop_eid),
                            "department_id": None,
                            "title": "Ext Final Guard",
                            "summary": None,
                            "status": "in_progress",
                            "current_step_order": 1,
                            "requester_user_id": str(world["admin"]),
                            "requester_membership_id": str(world["mem_admin"]),
                            "completed_at": None,
                            "cancelled_reason": None,
                            "cancelled_by_user_id": None,
                            "updated_by_user_id": str(world["admin"]),
                            "status_reason": None,
                            "domain_action_status": "pending",
                            "domain_action_type": None,
                            "domain_action_idempotency_key": None,
                            "domain_action_attempt_count": 0,
                            "domain_action_last_error": None,
                            "domain_action_executed_at": None,
                        }
                    ),
                    "st": _task_snap(ext_iid, sid=s1_id, step=1, rkey="department_head"),
                },
            )
        with pytest.raises(DBAPIError, match="WF_DOMAIN_FINALITY_REQUIRED"):
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "UPDATE workflow_instances SET status = 'approved', completed_at = now(), "
                        "updated_by_user_id = :hod WHERE id = :iid"
                    ),
                    {"hod": world["hod_cs"], "iid": ext_iid},
                )

        # Multi-step progression inside ONE TX + Savepoint rollback
        # Two updates to `iid` fail if only 1 audit exists, and succeed cleanly when BOTH
        # distinct exact audit+history rows exist, even after a rolled-back SAVEPOINT!
        t2_id = uuid.uuid4()
        ts_step2 = datetime(2027, 1, 1, 10, 10, 0, 222222, tzinfo=UTC)
        snap_t2_0 = _task_snap(
            iid,
            sid=s2_id,
            step=2,
            rkey="registrar",
            created_by=world["hod_cs"],
            updated_by=world["hod_cs"],
        )
        snap_t2_ok = _task_snap(
            iid,
            sid=s2_id,
            step=2,
            rkey="registrar",
            status_val="approved",
            acted_by=world["reg"],
            acted_at=ts_step2,
            reason="Final OK",
            created_by=world["hod_cs"],
            updated_by=world["reg"],
        )
        snap_i_final = _inst_snap(
            iid,
            code="WFI-2026-990001",
            eid=req_eid,
            status_val="approved",
            step=2,
            completed_at=ts_step2,
            updated_by=world["reg"],
            status_reason="Final OK",
        )
        async with app_db.tenant_session(ctx_a) as sa:
            # Rolled-back savepoint must NOT leak consumed claims or partial writes
            await sa.execute(text("SAVEPOINT sp_adv"))
            await sa.execute(
                text(
                    "UPDATE workflow_tasks SET status = 'approved', acted_by_user_id = :hod, "
                    "updated_by_user_id = :hod, acted_at = :ts1, decision_reason = 'OK' "
                    "WHERE id = :tid"
                ),
                {"hod": world["hod_cs"], "tid": t1_id, "ts1": ts_step1},
            )
            await sa.execute(text("ROLLBACK TO SAVEPOINT sp_adv"))

            # Step 1 -> Step 2 (mutation 1)
            await sa.execute(
                text(
                    "UPDATE workflow_tasks SET status = 'approved', acted_by_user_id = :hod, "
                    "updated_by_user_id = :hod, acted_at = :ts1, decision_reason = 'OK' "
                    "WHERE id = :tid"
                ),
                {"hod": world["hod_cs"], "tid": t1_id, "ts1": ts_step1},
            )
            await sa.execute(
                text(
                    "UPDATE workflow_instances SET current_step_order = 2, status_reason = 'OK', "
                    "updated_by_user_id = :hod WHERE id = :iid"
                ),
                {"hod": world["hod_cs"], "iid": iid},
            )
            await sa.execute(
                text(
                    "INSERT INTO workflow_tasks "
                    "(id, tenant_id, instance_id, step_id, step_order, assignment_type, "
                    "assigned_role_key, status, created_by_user_id, updated_by_user_id) "
                    "VALUES (:t2, :ta, :iid, :s2, 2, 'role', 'registrar', 'pending', :hod, :hod)"
                ),
                {
                    "t2": t2_id,
                    "ta": world["tenant_a"],
                    "iid": iid,
                    "s2": s2_id,
                    "hod": world["hod_cs"],
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO workflow_history (id, tenant_id, instance_id, task_id, "
                    "event_type, from_status, to_status, step_order, actor_user_id, reason) VALUES "
                    "(:h1, :ta, :iid, :t1, 'approved', 'in_progress', 'in_progress', "
                    "1, :hod, 'OK'), "
                    "(:h2, :ta, :iid, :t2, 'task_assigned', 'in_progress', 'in_progress', "
                    "2, :hod, NULL)"
                ),
                {
                    "h1": uuid.uuid4(),
                    "h2": uuid.uuid4(),
                    "ta": world["tenant_a"],
                    "iid": iid,
                    "t1": t1_id,
                    "t2": t2_id,
                    "hod": world["hod_cs"],
                },
            )
            # Step 2 -> Approved (mutation 2 in the SAME transaction!)
            await sa.execute(
                text(
                    "UPDATE workflow_tasks SET status = 'approved', acted_by_user_id = :reg, "
                    "updated_by_user_id = :reg, acted_at = :ts2, decision_reason = 'Final OK' "
                    "WHERE id = :t2"
                ),
                {"reg": world["reg"], "t2": t2_id, "ts2": ts_step2},
            )
            await sa.execute(
                text(
                    "UPDATE workflow_instances SET status = 'approved', completed_at = :ts2, "
                    "status_reason = 'Final OK', updated_by_user_id = :reg WHERE id = :iid"
                ),
                {"reg": world["reg"], "iid": iid, "ts2": ts_step2},
            )
            await sa.execute(
                text(
                    "INSERT INTO workflow_history (id, tenant_id, instance_id, task_id, "
                    "event_type, from_status, to_status, step_order, actor_user_id, reason) VALUES "
                    "(:h3, :ta, :iid, :t2, 'approved', 'in_progress', 'approved', "
                    "2, :reg, 'Final OK')"
                ),
                {
                    "h3": uuid.uuid4(),
                    "ta": world["tenant_a"],
                    "iid": iid,
                    "t2": t2_id,
                    "reg": world["reg"],
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO comms_workflow_audit_events "
                    "(id, tenant_id, entity_type, entity_id, action, actor_user_id, reason, "
                    "previous_snapshot, new_snapshot) VALUES "
                    "(:e1, :ta, 'workflow_task', :t1, 'workflow_task.approved', :hod, 'OK', "
                    "CAST(:t1p AS jsonb), CAST(:t1n AS jsonb)), "
                    "(:e2, :ta, 'workflow_instance', :iid, 'workflow_instance.step_approved', "
                    ":hod, 'OK', CAST(:i0 AS jsonb), CAST(:i1 AS jsonb)), "
                    "(:e3, :ta, 'workflow_task', :t2, 'workflow_task.assigned', :hod, "
                    "NULL, NULL, CAST(:t2p AS jsonb)), "
                    "(:e4, :ta, 'workflow_task', :t2, 'workflow_task.approved', :reg, "
                    "'Final OK', CAST(:t2p AS jsonb), CAST(:t2n AS jsonb)), "
                    "(:e5, :ta, 'workflow_instance', :iid, 'workflow_instance.approved', "
                    ":reg, 'Final OK', CAST(:i1 AS jsonb), CAST(:i2 AS jsonb))"
                ),
                {
                    "e1": uuid.uuid4(),
                    "e2": uuid.uuid4(),
                    "e3": uuid.uuid4(),
                    "e4": uuid.uuid4(),
                    "e5": uuid.uuid4(),
                    "ta": world["tenant_a"],
                    "iid": iid,
                    "t1": t1_id,
                    "t2": t2_id,
                    "hod": world["hod_cs"],
                    "reg": world["reg"],
                    "t1p": snap_t1_0,
                    "t1n": snap_t1_ok,
                    "t2p": snap_t2_0,
                    "t2n": snap_t2_ok,
                    "i0": snap_i0,
                    "i1": snap_i_step2,
                    "i2": snap_i_final,
                },
            )


async def test_cwf_022r_external_domain_orchestration_and_reconciliation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Priority B failure-injection, atomic shared-TX, concurrency & reconciliation tests."""
    from app.modules.comms_workflows.workflow_service import WorkflowService

    async with _cwf_env() as (app, app_db, mig_db, _url):
        world = await _seed_world(mig_db, app_db)
        transport = ASGITransport(app=app)
        ctx_a = TenantContext(tenant_id=world["tenant_a"], tenant_slug="alpha-cwf", source="test")

        async with (
            AsyncClient(transport=transport, base_url="http://test") as c_admin,
            AsyncClient(transport=transport, base_url="http://test") as c_hod_cs,
            AsyncClient(transport=transport, base_url="http://test") as c_reg,
            AsyncClient(transport=transport, base_url="http://test") as c_fin,
            AsyncClient(transport=transport, base_url="http://test") as c_res,
        ):
            h_admin = await _login(c_admin, "admin@alpha.edu", world["tenant_a"])
            h_hod_cs = await _login(c_hod_cs, "hod.cs@alpha.edu", world["tenant_a"])
            h_reg = await _login(c_reg, "reg@alpha.edu", world["tenant_a"])
            h_fin = await _login(c_fin, "finance@alpha.edu", world["tenant_a"])
            h_res = await _login(c_res, "research@alpha.edu", world["tenant_a"])

            # Create research proposal workflow assigned to HOD CS & Registrar bad-perm test
            for key, rkey, req_perm in (
                ("res-wf-ok", "department_head", None),
                ("res-wf-badperm", "registrar", None),
            ):
                d = await c_admin.post(
                    "/api/v1/comms-workflows/workflows/definitions",
                    headers=h_admin,
                    json={
                        "definition_key": key,
                        "name": f"Def {key}",
                        "target_domain": "research",
                        "require_maker_checker": True,
                        "steps": [
                            {
                                "step_order": 1,
                                "step_key": "decide",
                                "name": "Decide",
                                "assignment_type": "role",
                                "assigned_role_key": rkey,
                                "required_domain_permission": req_perm,
                            }
                        ],
                    },
                )
                assert d.status_code == 201
                await c_admin.post(
                    f"/api/v1/comms-workflows/workflows/definitions/{d.json()['id']}/activate",
                    headers=h_admin,
                )

            # Create Research project + 2 submitted proposals
            proj_r = await c_res.post(
                "/api/v1/research/projects",
                headers=h_res,
                json={
                    "title": "Orchestration Hardening Proj",
                    "abstract": "Testing shared transaction and durable reconciliation invariants.",
                    "research_area": "Distributed Systems",
                    "department_id": str(world["dept_cs"]),
                    "pi_user_id": str(world["res"]),
                    "start_date": datetime.now(UTC).date().isoformat(),
                    "planned_end_date": (datetime.now(UTC).date() + timedelta(days=90)).isoformat(),
                },
            )
            assert proj_r.status_code == 201
            proj_id = proj_r.json()["project"]["id"]

            async def _mk_prop(title: str) -> str:
                pr = await c_res.post(
                    "/api/v1/research/proposals",
                    headers=h_res,
                    json={
                        "project_id": proj_id,
                        "department_id": str(world["dept_cs"]),
                        "title": title,
                        "abstract": "Proposal abstract validating atomic workflow bridge.",
                        "research_area": "Distributed Systems",
                        "estimated_budget": "25000.00",
                        "requested_funding_amount": "15000.00",
                        "currency": "INR",
                    },
                )
                assert pr.status_code == 201
                pid = pr.json()["proposal"]["id"]
                assert (
                    await c_res.post(f"/api/v1/research/proposals/{pid}/submit", headers=h_res)
                ).status_code == 200
                return pid

            prop1 = await _mk_prop("Prop Failure Injection")
            prop2 = await _mk_prop("Prop Direct Reject Conflict")

            # 1. Failure BEFORE domain action (Registrar lacks research.proposal.decide) -> 403
            st_bad = await c_admin.post(
                "/api/v1/comms-workflows/workflows/instances",
                headers=h_admin,
                json={
                    "definition_key": "res-wf-badperm",
                    "target_domain": "research",
                    "entity_type": "research_proposal",
                    "entity_id": prop1,
                    "department_id": str(world["dept_cs"]),
                    "title": "Bad Perm Check",
                },
            )
            assert st_bad.status_code == 201
            bad_inst = st_bad.json()
            assert bad_inst["domain_action_status"] == "pending"
            bad_task = bad_inst["tasks"][0]
            r_403 = await c_reg.post(
                f"/api/v1/comms-workflows/workflows/tasks/{bad_task['id']}/act",
                headers=h_reg,
                json={"action": "approve"},
            )
            assert r_403.status_code == 403
            # Cancel bad_inst so prop1 can have an active workflow under res-wf-ok
            assert (
                await c_admin.post(
                    f"/api/v1/comms-workflows/workflows/instances/{bad_inst['id']}/cancel",
                    headers=h_admin,
                    json={"reason": "Switch to authorized HOD definition"},
                )
            ).status_code == 200

            # 2. Domain action flushes inside shared TX, then fault occurs BEFORE workflow commit:
            #    BOTH ResearchProposal AND WorkflowInstance MUST roll back cleanly, while durable
            #    failed_retryable metadata + attempt_count=1 is saved!
            st_ok = await c_admin.post(
                "/api/v1/comms-workflows/workflows/instances",
                headers=h_admin,
                json={
                    "definition_key": "res-wf-ok",
                    "target_domain": "research",
                    "entity_type": "research_proposal",
                    "entity_id": prop1,
                    "department_id": str(world["dept_cs"]),
                    "title": "Atomic Fault Test",
                },
            )
            assert st_ok.status_code == 201
            ok_inst = st_ok.json()
            ok_task = ok_inst["tasks"][0]

            async def _boom_hook(self, *, inst, task, action) -> None:
                raise RuntimeError("Simulated crash with secret postgresql://u:pw@host/db")

            monkeypatch.setattr(WorkflowService, "_after_domain_action_hook", _boom_hook)
            r_fault = await c_hod_cs.post(
                f"/api/v1/comms-workflows/workflows/tasks/{ok_task['id']}/act",
                headers=h_hod_cs,
                json={"action": "approve", "comment": "Approve 1"},
            )
            assert r_fault.status_code == 500
            monkeypatch.undo()

            async with app_db.tenant_session(ctx_a) as sa:
                # Authoritative ResearchProposal MUST STILL be 'submitted', zero review inserted!
                p_st = (
                    await sa.execute(
                        text("SELECT status FROM research_proposals WHERE id = :pid"),
                        {"pid": prop1},
                    )
                ).scalar_one()
                assert p_st == "submitted"
                rev_cnt = int(
                    (
                        await sa.execute(
                            text(
                                "SELECT count(*) FROM research_proposal_reviews "
                                "WHERE proposal_id = :pid AND decision IS NOT NULL"
                            ),
                            {"pid": prop1},
                        )
                    ).scalar_one()
                )
                assert rev_cnt == 0
                wi_row = (
                    await sa.execute(
                        text(
                            "SELECT status, domain_action_status, domain_action_attempt_count, "
                            "domain_action_last_error FROM workflow_instances WHERE id = :iid"
                        ),
                        {"iid": ok_inst["id"]},
                    )
                ).one()
                assert wi_row[0] == "in_progress"
                assert wi_row[1] == "failed_retryable"
                assert wi_row[2] == 1
                assert "pw@" not in (wi_row[3] or "")

            # 3. Retry / Reconcile succeeds cleanly, and concurrent duplicates never double-act
            rec_url = (
                f"/api/v1/comms-workflows/workflows/instances/{ok_inst['id']}"
                "/reconcile-domain-action"
            )
            r_rec, r_dup = await asyncio.gather(
                c_hod_cs.post(
                    rec_url,
                    headers=h_hod_cs,
                    json={"action": "approve", "comment": "Retry succeeded"},
                ),
                c_hod_cs.post(
                    f"/api/v1/comms-workflows/workflows/tasks/{ok_task['id']}/act",
                    headers=h_hod_cs,
                    json={"action": "approve", "comment": "Concurrent duplicate"},
                ),
            )
            assert sorted([r_rec.status_code, r_dup.status_code]) == [200, 409]
            # Idempotent re-call on reconcile-domain-action returns 200 without re-mutating proposal
            r_idem = await c_hod_cs.post(
                rec_url,
                headers=h_hod_cs,
                json={"action": "approve"},
            )
            assert r_idem.status_code == 200
            assert r_idem.json()["status"] == "approved"
            assert r_idem.json()["domain_action_status"] == "succeeded"

            # 4. Already-finalized CONFLICTING domain entity blocks false workflow approval
            rej_direct = await c_hod_cs.post(
                f"/api/v1/research/proposals/{prop2}/decide",
                headers=h_hod_cs,
                json={"decision": "rejected", "decision_reason": "Out of budget"},
            )
            assert rej_direct.status_code == 200
            st_conf = await c_admin.post(
                "/api/v1/comms-workflows/workflows/instances",
                headers=h_admin,
                json={
                    "definition_key": "res-wf-ok",
                    "target_domain": "research",
                    "entity_type": "research_proposal",
                    "entity_id": prop2,
                    "department_id": str(world["dept_cs"]),
                    "title": "Conflicting Finalization",
                },
            )
            assert st_conf.status_code == 201
            conf_inst = st_conf.json()
            conf_r = await c_hod_cs.post(
                f"/api/v1/comms-workflows/workflows/tasks/{conf_inst['tasks'][0]['id']}/act",
                headers=h_hod_cs,
                json={"action": "approve"},
            )
            assert conf_r.status_code == 409
            assert conf_r.json()["code"] == "WF_DOMAIN_ENTITY_CONFLICT"

            # 5. Reconcile matching finalized entity (AdmissionApplication already approved
            # directly in Admissions API before workflow reconciliation) + FeePayment race
            adm_app_id = uuid.uuid4()
            appnt_id = uuid.uuid4()
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "INSERT INTO applicants "
                        "(id, tenant_id, full_name, normalized_email, status) "
                        "VALUES (:aid, :ta, 'Reconcile Applicant', "
                        "'reconcile.app@alpha.edu', 'active')"
                    ),
                    {"aid": appnt_id, "ta": world["tenant_a"]},
                )
                await sa.execute(
                    text(
                        "INSERT INTO applications "
                        "(id, tenant_id, cycle_id, applicant_id, program_id, "
                        "application_number, status, created_by_user_id, updated_by_user_id) "
                        "VALUES (:id, :ta, :cid, :apid, :pid, 'APP-2026-990777', 'under_review', "
                        ":adm, :adm)"
                    ),
                    {
                        "id": adm_app_id,
                        "ta": world["tenant_a"],
                        "cid": world["cyc_id"],
                        "apid": appnt_id,
                        "pid": world["prog_cs"],
                        "adm": world["admin"],
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO application_status_history (id, tenant_id, application_id, "
                        "from_status, to_status, changed_by_user_id) VALUES "
                        "(:hid, :ta, :aid, 'submitted', 'under_review', :adm)"
                    ),
                    {
                        "hid": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "aid": adm_app_id,
                        "adm": world["admin"],
                    },
                )

            adm_wf = await c_admin.post(
                "/api/v1/comms-workflows/workflows/definitions",
                headers=h_admin,
                json={
                    "definition_key": "adm-wf",
                    "name": "Admissions WF",
                    "target_domain": "admissions",
                    "require_maker_checker": True,
                    "steps": [
                        {
                            "step_order": 1,
                            "step_key": "reg-adm",
                            "name": "Registrar Decide",
                            "assignment_type": "role",
                            "assigned_role_key": "registrar",
                        }
                    ],
                },
            )
            assert adm_wf.status_code == 201
            await c_admin.post(
                f"/api/v1/comms-workflows/workflows/definitions/{adm_wf.json()['id']}/activate",
                headers=h_admin,
            )
            adm_st = await c_admin.post(
                "/api/v1/comms-workflows/workflows/instances",
                headers=h_admin,
                json={
                    "definition_key": "adm-wf",
                    "target_domain": "admissions",
                    "entity_type": "admission_application",
                    "entity_id": str(adm_app_id),
                    "department_id": str(world["dept_cs"]),
                    "title": "Approve CS Applicant",
                },
            )
            assert adm_st.status_code == 201
            # Approve directly in Admissions API first
            assert (
                await c_reg.post(
                    f"/api/v1/admissions/applications/{adm_app_id}/decision",
                    headers=h_reg,
                    json={"decision": "approved", "notes": "Direct registrar approval"},
                )
            ).status_code == 200
            # Reconcile via workflow endpoint -> succeeds with domain_action_status = 'reconciled'
            adm_rec_url = (
                f"/api/v1/comms-workflows/workflows/instances/{adm_st.json()['id']}"
                "/reconcile-domain-action"
            )
            rec_adm = await c_reg.post(
                adm_rec_url,
                headers=h_reg,
                json={"action": "approve", "comment": "Reconciled external approval"},
            )
            assert rec_adm.status_code == 200, rec_adm.text
            assert rec_adm.json()["status"] == "approved"
            assert rec_adm.json()["domain_action_status"] == "reconciled"

            # 6. Fee payment shared-TX concurrent verification test
            pay_id = uuid.uuid4()
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "INSERT INTO fee_payments (id, tenant_id, student_id, currency, amount, "
                        "payment_date, payment_method, external_reference, status, "
                        "recorded_by_user_id) "
                        "VALUES (:pid, :ta, :sid, 'INR', 12000.00, current_date, 'bank_transfer', "
                        "'UTR-CWF-022R-1', 'pending_verification', :adm)"
                    ),
                    {
                        "pid": pay_id,
                        "ta": world["tenant_a"],
                        "sid": world["stu_cs_id"],
                        "adm": world["admin"],
                    },
                )
            fin_wf = await c_admin.post(
                "/api/v1/comms-workflows/workflows/definitions",
                headers=h_admin,
                json={
                    "definition_key": "fin-wf",
                    "name": "Finance Verify WF",
                    "target_domain": "finance",
                    "require_maker_checker": True,
                    "steps": [
                        {
                            "step_order": 1,
                            "step_key": "fin-verify",
                            "name": "Finance Verify",
                            "assignment_type": "role",
                            "assigned_role_key": "finance_staff",
                        }
                    ],
                },
            )
            assert fin_wf.status_code == 201
            await c_admin.post(
                f"/api/v1/comms-workflows/workflows/definitions/{fin_wf.json()['id']}/activate",
                headers=h_admin,
            )
            fin_st = await c_admin.post(
                "/api/v1/comms-workflows/workflows/instances",
                headers=h_admin,
                json={
                    "definition_key": "fin-wf",
                    "target_domain": "finance",
                    "entity_type": "fee_payment",
                    "entity_id": str(pay_id),
                    "department_id": str(world["dept_cs"]),
                    "title": "Verify Bank Payment",
                },
            )
            assert fin_st.status_code == 201
            ft_id = fin_st.json()["tasks"][0]["id"]
            f1, f2 = await asyncio.gather(
                c_fin.post(
                    f"/api/v1/comms-workflows/workflows/tasks/{ft_id}/act",
                    headers=h_fin,
                    json={"action": "approve", "comment": "Concurrent 1"},
                ),
                c_fin.post(
                    f"/api/v1/comms-workflows/workflows/tasks/{ft_id}/act",
                    headers=h_fin,
                    json={"action": "approve", "comment": "Concurrent 2"},
                ),
            )
            assert sorted([f1.status_code, f2.status_code]) == [200, 409]
            async with app_db.tenant_session(ctx_a) as sa:
                rcpt_cnt = int(
                    (
                        await sa.execute(
                            text("SELECT count(*) FROM fee_receipts WHERE payment_id = :pid"),
                            {"pid": pay_id},
                        )
                    ).scalar_one()
                )
                assert rcpt_cnt == 1


async def test_cwf_022r_department_scoped_analytics_correctness() -> None:
    """Priority C multi-department SQL scoping and unavailable-metric isolation tests."""
    async with _cwf_env() as (app, app_db, mig_db, _url):
        world = await _seed_world(mig_db, app_db)
        transport = ASGITransport(app=app)
        ctx_a = TenantContext(tenant_id=world["tenant_a"], tenant_slug="alpha-cwf", source="test")

        # Seed distinct records across Dept CS, Dept ME, and institution-wide (NULL dept):
        # 1. Admission cycles: close shared cyc_id, create cyc_cs + cyc_me
        cyc_cs = uuid.uuid4()
        cyc_me = uuid.uuid4()
        # 2. Announcements: CS notice (1 read), ME notice (1 read), Institution notice (2 reads)
        ann_cs = uuid.uuid4()
        ann_me = uuid.uuid4()
        ann_inst = uuid.uuid4()
        # 3. Finance invoices & payments: CS invoice+payment, ME invoice+payment, unallocated pay
        cat_id = uuid.uuid4()
        inv_cs = uuid.uuid4()
        inv_me = uuid.uuid4()
        pay_cs = uuid.uuid4()
        pay_me = uuid.uuid4()
        pay_unalloc = uuid.uuid4()
        # 4. Placement opportunities: CS opp, ME opp, Campus-wide NULL opp
        emp_id = uuid.uuid4()
        opp_cs = uuid.uuid4()
        opp_me = uuid.uuid4()
        opp_campus = uuid.uuid4()
        # 5. Assign finance_staff & placement_staff at DEPARTMENT scope cleanly:
        async with mig_db.unscoped_session() as sm:
            fin_role_id = (
                await sm.execute(text("SELECT id FROM roles WHERE key = 'finance_staff'"))
            ).scalar_one()
            plc_role_id = (
                await sm.execute(text("SELECT id FROM roles WHERE key = 'placement_staff'"))
            ).scalar_one()

        async with app_db.tenant_session(ctx_a) as sa:
            # Give HOD CS and HOD ME strict per-department finance & placement report visibility:
            for mid, rid, did in (
                (world["mem_hod_cs"], fin_role_id, world["dept_cs"]),
                (world["mem_hod_cs"], plc_role_id, world["dept_cs"]),
                (world["mem_hod_me"], fin_role_id, world["dept_me"]),
                (world["mem_hod_me"], plc_role_id, world["dept_me"]),
            ):
                await sa.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:id, :ta, :mid, :rid, 'DEPARTMENT', :did)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "mid": mid,
                        "rid": rid,
                        "did": did,
                    },
                )

            # Open admission cycles: make existing cyc_id 'closed' so counts are exact:
            await sa.execute(
                text("UPDATE admission_cycles SET status = 'closed' WHERE id = :cid"),
                {"cid": world["cyc_id"]},
            )
            for cid, code, pid in (
                (cyc_cs, "CYC-CS", world["prog_cs"]),
                (cyc_me, "CYC-ME", world["prog_me"]),
            ):
                await sa.execute(
                    text(
                        "INSERT INTO admission_cycles "
                        "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                        "application_open_date, application_close_date, status) "
                        "VALUES (:id, :ta, :ay, :cd, :cd, '2026-01-01', '2026-12-31', "
                        "'2026-01-01', '2026-12-31', 'open')"
                    ),
                    {"id": cid, "ta": world["tenant_a"], "ay": world["ay_id"], "cd": code},
                )
                await sa.execute(
                    text(
                        "INSERT INTO admission_cycle_programs "
                        "(id, tenant_id, cycle_id, program_id, intake_capacity, is_active) "
                        "VALUES (:id, :ta, :cid, :pid, 30, true)"
                    ),
                    {"id": uuid.uuid4(), "ta": world["tenant_a"], "cid": cid, "pid": pid},
                )

            # Announcements (CS, ME, Institution) + reads (start as draft then publish cleanly)
            for aid, code, sc, did, uid_read, mid_read in (
                (
                    ann_cs,
                    "ANN-AN-CS",
                    "department",
                    world["dept_cs"],
                    world["stu_cs"],
                    world["mem_stu_cs"],
                ),
                (
                    ann_me,
                    "ANN-AN-ME",
                    "department",
                    world["dept_me"],
                    world["stu_me"],
                    world["mem_stu_me"],
                ),
                (
                    ann_inst,
                    "ANN-AN-ALL",
                    "institution",
                    None,
                    world["stu_cs"],
                    world["mem_stu_cs"],
                ),
            ):
                await sa.execute(
                    text(
                        "INSERT INTO comms_announcements (id, tenant_id, announcement_code, title, "
                        "body, category, priority, audience_scope, department_id, status, "
                        "created_by_user_id, updated_by_user_id) "
                        "VALUES (:aid, :ta, :cd, :cd, 'Notice body text', 'general', 'normal', "
                        ":sc, :did, 'draft', :adm, :adm)"
                    ),
                    {
                        "aid": aid,
                        "ta": world["tenant_a"],
                        "cd": code,
                        "sc": sc,
                        "did": did,
                        "adm": world["admin"],
                    },
                )
                await sa.execute(
                    text(
                        "UPDATE comms_announcements SET status = 'published', "
                        "published_at = now(), published_by_user_id = :adm, "
                        "updated_by_user_id = :adm WHERE id = :aid"
                    ),
                    {"aid": aid, "adm": world["admin"]},
                )
                await sa.execute(
                    text(
                        "INSERT INTO comms_announcement_reads "
                        "(id, tenant_id, announcement_id, user_id, membership_id, read_at) "
                        "VALUES (:id, :ta, :aid, :uid, :mid, now())"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "aid": aid,
                        "uid": uid_read,
                        "mid": mid_read,
                    },
                )
            # Extra read on institution notice by ME student
            await sa.execute(
                text(
                    "INSERT INTO comms_announcement_reads "
                    "(id, tenant_id, announcement_id, user_id, membership_id, read_at) "
                    "VALUES (:id, :ta, :aid, :uid, :mid, now())"
                ),
                {
                    "id": uuid.uuid4(),
                    "ta": world["tenant_a"],
                    "aid": ann_inst,
                    "uid": world["stu_me"],
                    "mid": world["mem_stu_me"],
                },
            )

            # Finance invoices, payments & allocations
            await sa.execute(
                text(
                    "INSERT INTO fee_categories (id, tenant_id, code, name, status) "
                    "VALUES (:id, :ta, 'TUITION', 'Tuition Fee', 'active')"
                ),
                {"id": cat_id, "ta": world["tenant_a"]},
            )
            for iid, num, sid, pid, amt in (
                (inv_cs, "INV-2026-880001", world["stu_cs_id"], world["prog_cs"], 10000),
                (inv_me, "INV-2026-880002", world["stu_me_id"], world["prog_me"], 20000),
            ):
                await sa.execute(
                    text(
                        "INSERT INTO fee_invoices (id, tenant_id, invoice_number, student_id, "
                        "academic_year_id, program_id, issue_date, due_date, currency, "
                        "subtotal_amount, adjustment_amount, total_amount, paid_amount, "
                        "outstanding_amount, status, issued_at) "
                        "VALUES (:id, :ta, :num, :sid, :ay, :pid, current_date, current_date + 30, "
                        "'INR', :amt, 0, :amt, 0, :amt, 'issued', now())"
                    ),
                    {
                        "id": iid,
                        "ta": world["tenant_a"],
                        "num": num,
                        "sid": sid,
                        "ay": world["ay_id"],
                        "pid": pid,
                        "amt": amt,
                    },
                )
            for pid, sid, iid, ref, amt, alloc in (
                (pay_cs, world["stu_cs_id"], inv_cs, "UTR-AN-CS", 10000, 10000),
                (pay_me, world["stu_me_id"], inv_me, "UTR-AN-ME", 20000, 20000),
                (pay_unalloc, world["stu_cs_id"], None, "UTR-AN-UNALLOC", 5000, 0),
            ):
                await sa.execute(
                    text(
                        "INSERT INTO fee_payments (id, tenant_id, student_id, target_invoice_id, "
                        "currency, amount, allocated_amount, payment_date, payment_method, "
                        "external_reference, status, recorded_by_user_id) "
                        "VALUES (:pid, :ta, :sid, :iid, 'INR', :amt, 0, current_date, "
                        "'bank_transfer', :ref, 'pending_verification', :adm)"
                    ),
                    {
                        "pid": pid,
                        "ta": world["tenant_a"],
                        "sid": sid,
                        "iid": iid,
                        "amt": amt,
                        "ref": ref,
                        "adm": world["admin"],
                    },
                )
                await sa.execute(
                    text(
                        "UPDATE fee_payments SET status = 'verified', verified_by_user_id = :fin, "
                        "verified_at = now() WHERE id = :pid"
                    ),
                    {"pid": pid, "fin": world["fin"]},
                )
                if iid is not None:
                    await sa.execute(
                        text(
                            "INSERT INTO fee_payment_allocations "
                            "(id, tenant_id, payment_id, invoice_id, "
                            "student_id, currency, amount, status, created_by_user_id) "
                            "VALUES (:id, :ta, :pid, :iid, :sid, 'INR', :al, 'active', :fin)"
                        ),
                        {
                            "id": uuid.uuid4(),
                            "ta": world["tenant_a"],
                            "pid": pid,
                            "iid": iid,
                            "sid": sid,
                            "al": alloc,
                            "fin": world["fin"],
                        },
                    )
                    await sa.execute(
                        text("UPDATE fee_payments SET allocated_amount = :al WHERE id = :pid"),
                        {"pid": pid, "al": alloc},
                    )
                    await sa.execute(
                        text(
                            "UPDATE fee_invoices SET paid_amount = :al, outstanding_amount = 0, "
                            "status = 'paid' WHERE id = :iid"
                        ),
                        {"iid": iid, "al": alloc},
                    )

            # Placement opportunities (CS, ME, Campus-wide NULL)
            await sa.execute(
                text(
                    "INSERT INTO placement_employers (id, tenant_id, employer_code, name, "
                    "normalized_name, industry, status) "
                    "VALUES (:id, :ta, 'EMP-C01', 'Acme Corp', 'acme corp', 'Technology', 'active')"
                ),
                {"id": emp_id, "ta": world["tenant_a"]},
            )
            for oid, code, did in (
                (opp_cs, "OPP-CS-1", world["dept_cs"]),
                (opp_me, "OPP-ME-1", world["dept_me"]),
                (opp_campus, "OPP-ALL-1", None),
            ):
                await sa.execute(
                    text(
                        "INSERT INTO placement_opportunities (id, tenant_id, opportunity_code, "
                        "employer_id, academic_year_id, department_id, title, opportunity_type, "
                        "applications_open_at, applications_close_at, status) "
                        "VALUES (:id, :ta, :cd, :eid, :ay, :did, :cd, 'full_time', "
                        "now() - interval '1 day', now() + interval '10 days', 'open')"
                    ),
                    {
                        "id": oid,
                        "ta": world["tenant_a"],
                        "cd": code,
                        "eid": emp_id,
                        "ay": world["ay_id"],
                        "did": did,
                    },
                )

        async with (
            AsyncClient(transport=transport, base_url="http://test") as c_admin,
            AsyncClient(transport=transport, base_url="http://test") as c_hod_cs,
            AsyncClient(transport=transport, base_url="http://test") as c_hod_me,
        ):
            await _login(c_admin, "admin@alpha.edu", world["tenant_a"])
            await _login(c_hod_cs, "hod.cs@alpha.edu", world["tenant_a"])
            await _login(c_hod_me, "hod.me@alpha.edu", world["tenant_a"])

            adm_r = await c_admin.get("/api/v1/comms-workflows/analytics/dashboard")
            cs_r = await c_hod_cs.get("/api/v1/comms-workflows/analytics/dashboard")
            me_r = await c_hod_me.get("/api/v1/comms-workflows/analytics/dashboard")
            assert adm_r.status_code == 200 and cs_r.status_code == 200 and me_r.status_code == 200

            # HOD CS cannot request HOD ME's department or vice versa
            assert (
                await c_hod_cs.get(
                    f"/api/v1/comms-workflows/analytics/dashboard?department_id={world['dept_me']}"
                )
            ).status_code == 403
            assert (
                await c_hod_me.get(
                    f"/api/v1/comms-workflows/analytics/dashboard?department_id={world['dept_cs']}"
                )
            ).status_code == 403

            adm_s = {s["category"]: s for s in adm_r.json()["sections"]}
            cs_s = {s["category"]: s for s in cs_r.json()["sections"]}
            me_s = {s["category"]: s for s in me_r.json()["sections"]}

            # Admissions open_cycles scoped strictly by cycle/program association
            assert adm_s["admissions"]["metrics"]["open_cycles"] == 2
            assert cs_s["admissions"]["metrics"]["open_cycles"] == 1
            assert me_s["admissions"]["metrics"]["open_cycles"] == 1

            # Finance verified_payments strictly attributed via FeePaymentAllocation/target invoice
            # (unallocated & ME payments never included in CS!)
            assert adm_s["finance"]["metrics"]["verified_payments"] == 3
            assert adm_s["finance"]["metrics"]["collected_total"] == 35000.0
            assert cs_s["finance"]["scope"] == "department"
            assert cs_s["finance"]["metrics"]["verified_payments"] == 1
            assert cs_s["finance"]["metrics"]["allocated_collected_total"] == 10000.0
            assert cs_s["finance"]["metrics"]["collected_total"] is None
            assert me_s["finance"]["metrics"]["verified_payments"] == 1
            assert me_s["finance"]["metrics"]["allocated_collected_total"] == 20000.0

            # Placement opportunities exclude campus-wide NULL & sibling dept under dept scope
            assert adm_s["placement"]["metrics"]["open_opportunities"] == 3
            assert cs_s["placement"]["metrics"]["open_opportunities"] == 1
            assert me_s["placement"]["metrics"]["open_opportunities"] == 1

            # Announcements exclude institution-wide announcements & reads under dept scope
            assert adm_s["announcements"]["metrics"]["published_count"] == 3
            assert adm_s["announcements"]["metrics"]["total_reads"] == 4
            assert cs_s["announcements"]["metrics"]["published_count"] == 1
            assert cs_s["announcements"]["metrics"]["total_reads"] == 1
            assert me_s["announcements"]["metrics"]["published_count"] == 1
            assert me_s["announcements"]["metrics"]["total_reads"] == 1


async def test_cwf_022s_timestamp_audit_provenance_adversarial() -> None:
    """Direct-SQL adversarial verification for CAMPUSOS-022S exact timestamp audit provenance."""
    async with _cwf_env() as (_app, app_db, mig_db, _url):
        world = await _seed_world(mig_db, app_db)
        ctx_a = TenantContext(tenant_id=world["tenant_a"], tenant_slug="alpha", source="test")

        def_id = uuid.uuid4()
        step_id = uuid.uuid4()
        async with app_db.tenant_session(ctx_a) as sa:
            await sa.execute(
                text(
                    "INSERT INTO workflow_definitions "
                    "(id, tenant_id, definition_key, version_number, name, target_domain, status, "
                    "require_maker_checker, sla_hours, created_by_user_id, updated_by_user_id) "
                    "VALUES (:id, :ta, 'ts-adv-wf', 1, 'Timestamp Adv WF', 'general', 'draft', "
                    "true, 24, :adm, :adm)"
                ),
                {"id": def_id, "ta": world["tenant_a"], "adm": world["admin"]},
            )
            await sa.execute(
                text(
                    "INSERT INTO workflow_steps "
                    "(id, tenant_id, definition_id, step_order, step_key, name, assignment_type, "
                    "assigned_role_key, assigned_department_id) "
                    "VALUES (:sid, :ta, :did, 1, 'dept', 'HOD Approval', 'department_role', "
                    "'department_head', :dcs)"
                ),
                {
                    "sid": step_id,
                    "ta": world["tenant_a"],
                    "did": def_id,
                    "dcs": world["dept_cs"],
                },
            )
            await sa.execute(
                text(
                    "UPDATE workflow_definitions SET status = 'active', updated_by_user_id = :adm "
                    "WHERE id = :did"
                ),
                {"adm": world["admin"], "did": def_id},
            )

        ist_tz = timezone(timedelta(hours=5, minutes=30))
        ts_due_0 = datetime(2027, 1, 5, 9, 0, 0, 123456, tzinfo=UTC)
        ts_due_1 = datetime(2027, 1, 6, 15, 30, 0, 654321, tzinfo=UTC)
        ts_esc = datetime(2027, 1, 2, 10, 15, 30, 111222, tzinfo=UTC)
        ts_act = datetime(2027, 1, 2, 11, 20, 40, 333444, tzinfo=UTC)
        ts_wrong = datetime(2027, 1, 2, 11, 20, 40, 333445, tzinfo=UTC)

        def _snap_inst(
            eid: uuid.UUID,
            *,
            code: str,
            etype: str = "institutional_request",
            status_val: str = "in_progress",
            completed_at: object = None,
            updated_by: uuid.UUID | None = None,
            cancelled_by: uuid.UUID | None = None,
            cancelled_reason: str | None = None,
            status_reason: str | None = None,
            dom_status: str = "not_required",
            dom_type: str | None = None,
            dom_executed_at: object = None,
            omit_keys: tuple[str, ...] = (),
        ) -> str:
            def _ser(v: object) -> object:
                if isinstance(v, datetime):
                    return v.astimezone(UTC).isoformat()
                return v

            payload: dict[str, object] = {
                "instance_code": code,
                "definition_id": str(def_id),
                "definition_version": 1,
                "target_domain": "general",
                "entity_type": etype,
                "entity_id": str(eid),
                "department_id": str(world["dept_cs"]),
                "title": "Timestamp Guarded WF",
                "summary": None,
                "status": status_val,
                "current_step_order": 1,
                "requester_user_id": str(world["admin"]),
                "requester_membership_id": str(world["mem_admin"]),
                "completed_at": _ser(completed_at),
                "cancelled_reason": cancelled_reason,
                "cancelled_by_user_id": str(cancelled_by) if cancelled_by else None,
                "updated_by_user_id": str(updated_by or world["admin"]),
                "status_reason": status_reason,
                "domain_action_status": dom_status,
                "domain_action_type": dom_type,
                "domain_action_idempotency_key": None,
                "domain_action_attempt_count": 0,
                "domain_action_last_error": None,
                "domain_action_executed_at": _ser(dom_executed_at),
            }
            for k in omit_keys:
                payload.pop(k, None)
            return json.dumps(payload)

        def _snap_task(
            iid: uuid.UUID,
            *,
            status_val: str = "pending",
            due_at: object = ts_due_0,
            escalated_at: object = None,
            escalated_to: str | None = None,
            esc_reason: str | None = None,
            acted_by: uuid.UUID | None = None,
            acted_at: object = None,
            reason: str | None = None,
            updated_by: uuid.UUID | None = None,
            omit_keys: tuple[str, ...] = (),
        ) -> str:
            def _ser(v: object) -> object:
                if isinstance(v, datetime):
                    return v.astimezone(UTC).isoformat()
                return v

            payload: dict[str, object] = {
                "instance_id": str(iid),
                "step_id": str(step_id),
                "step_order": 1,
                "assignment_type": "department_role",
                "assigned_role_key": "department_head",
                "assigned_department_id": str(world["dept_cs"]),
                "assigned_user_id": None,
                "required_domain_permission": None,
                "status": status_val,
                "due_at": _ser(due_at),
                "escalated_at": _ser(escalated_at),
                "escalated_to_role_key": escalated_to,
                "escalation_reason": esc_reason,
                "acted_by_user_id": str(acted_by) if acted_by else None,
                "acted_at": _ser(acted_at),
                "decision_comment": None,
                "decision_reason": reason,
                "created_by_user_id": str(world["admin"]),
                "updated_by_user_id": str(updated_by or world["admin"]),
            }
            for k in omit_keys:
                payload.pop(k, None)
            return json.dumps(payload)

        async def _seed_open_pair(
            *, code: str, etype: str = "institutional_request", dom_status: str = "not_required"
        ) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
            iid = uuid.uuid4()
            tid = uuid.uuid4()
            eid = uuid.uuid4()
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "INSERT INTO workflow_instances "
                        "(id, tenant_id, instance_code, definition_id, definition_version, "
                        "target_domain, entity_type, entity_id, department_id, title, status, "
                        "current_step_order, requester_user_id, requester_membership_id, "
                        "updated_by_user_id, domain_action_status) "
                        "VALUES (:iid, :ta, :cd, :did, 1, 'general', :et, :eid, :dcs, "
                        "'Timestamp Guarded WF', 'in_progress', 1, :req, :rmem, :req, :ds)"
                    ),
                    {
                        "iid": iid,
                        "ta": world["tenant_a"],
                        "cd": code,
                        "did": def_id,
                        "et": etype,
                        "eid": eid,
                        "dcs": world["dept_cs"],
                        "req": world["admin"],
                        "rmem": world["mem_admin"],
                        "ds": dom_status,
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO workflow_tasks "
                        "(id, tenant_id, instance_id, step_id, step_order, assignment_type, "
                        "assigned_role_key, assigned_department_id, status, due_at, "
                        "created_by_user_id, updated_by_user_id) "
                        "VALUES (:tid, :ta, :iid, :sid, 1, 'department_role', "
                        "'department_head', :dcs, 'pending', :due, :req, :req)"
                    ),
                    {
                        "tid": tid,
                        "ta": world["tenant_a"],
                        "iid": iid,
                        "sid": step_id,
                        "dcs": world["dept_cs"],
                        "due": ts_due_0,
                        "req": world["admin"],
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO workflow_history "
                        "(id, tenant_id, instance_id, task_id, event_type, to_status, "
                        "step_order, actor_user_id) VALUES "
                        "(:hid, :ta, :iid, :tid, 'started', 'in_progress', 1, :req)"
                    ),
                    {
                        "hid": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "iid": iid,
                        "tid": tid,
                        "req": world["admin"],
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO comms_workflow_audit_events "
                        "(id, tenant_id, entity_type, entity_id, action, actor_user_id, "
                        "previous_snapshot, new_snapshot) VALUES "
                        "(:a1, :ta, 'workflow_instance', :iid, 'workflow_instance.started', "
                        ":req, NULL, CAST(:si AS jsonb)), "
                        "(:a2, :ta, 'workflow_task', :tid, 'workflow_task.assigned', :req, "
                        "NULL, CAST(:st AS jsonb))"
                    ),
                    {
                        "a1": uuid.uuid4(),
                        "a2": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "iid": iid,
                        "tid": tid,
                        "req": world["admin"],
                        "si": _snap_inst(eid, code=code, etype=et, dom_status=dom_status)
                        if (et := etype)
                        else "",
                        "st": _snap_task(iid),
                    },
                )
            return iid, tid, eid

        iid, tid, eid = await _seed_open_pair(code="WFI-2027-000101")
        inst_prev = _snap_inst(eid, code="WFI-2027-000101")
        task_prev = _snap_task(iid)

        # Attack 1 & 2: Approve workflow with wrong/forged historical completed_at
        # (including 1-microsecond drift, NULL, wrong JSON types, malformed & naive strings)
        for bad_ts in (
            ts_wrong,
            None,
            True,
            1735689600,
            {"ts": ts_act.isoformat()},
            "2027-01-02",
            "2027-01-02T11:20:40",
            "2027-02-30T11:20:40+00:00",
            "not-a-timestamp",
        ):
            with pytest.raises(DBAPIError, match="WF_MISSING_AUDIT"):
                async with app_db.tenant_session(ctx_a) as sa:
                    await sa.execute(
                        text(
                            "UPDATE workflow_tasks SET status = 'approved', "
                            "acted_by_user_id = :hod, updated_by_user_id = :hod, "
                            "acted_at = :tact, decision_reason = 'OK' WHERE id = :tid"
                        ),
                        {"hod": world["hod_cs"], "tact": ts_act, "tid": tid},
                    )
                    await sa.execute(
                        text(
                            "UPDATE workflow_instances SET status = 'approved', "
                            "completed_at = :tact, status_reason = 'OK', "
                            "updated_by_user_id = :hod WHERE id = :iid"
                        ),
                        {"tact": ts_act, "hod": world["hod_cs"], "iid": iid},
                    )
                    await sa.execute(
                        text(
                            "INSERT INTO workflow_history (id, tenant_id, instance_id, task_id, "
                            "event_type, from_status, to_status, step_order, actor_user_id, "
                            "reason) VALUES (:hid, :ta, :iid, :tid, 'approved', 'in_progress', "
                            "'approved', 1, :hod, 'OK')"
                        ),
                        {
                            "hid": uuid.uuid4(),
                            "ta": world["tenant_a"],
                            "iid": iid,
                            "tid": tid,
                            "hod": world["hod_cs"],
                        },
                    )
                    await sa.execute(
                        text(
                            "INSERT INTO comms_workflow_audit_events "
                            "(id, tenant_id, entity_type, entity_id, action, actor_user_id, "
                            "reason, previous_snapshot, new_snapshot) VALUES "
                            "(:e1, :ta, 'workflow_task', :tid, 'workflow_task.approved', :hod, "
                            "'OK', CAST(:tp AS jsonb), CAST(:tn AS jsonb)), "
                            "(:e2, :ta, 'workflow_instance', :iid, 'workflow_instance.approved', "
                            ":hod, 'OK', CAST(:ip AS jsonb), CAST(:inw AS jsonb))"
                        ),
                        {
                            "e1": uuid.uuid4(),
                            "e2": uuid.uuid4(),
                            "ta": world["tenant_a"],
                            "tid": tid,
                            "iid": iid,
                            "hod": world["hod_cs"],
                            "tp": task_prev,
                            "tn": _snap_task(
                                iid,
                                status_val="approved",
                                acted_by=world["hod_cs"],
                                acted_at=ts_act,
                                reason="OK",
                                updated_by=world["hod_cs"],
                            ),
                            "ip": inst_prev,
                            "inw": _snap_inst(
                                eid,
                                code="WFI-2027-000101",
                                status_val="approved",
                                completed_at=bad_ts,
                                updated_by=world["hod_cs"],
                                status_reason="OK",
                            ),
                        },
                    )

        # Attack 4 & 8 & 9: Approve task with wrong acted_at, missing acted_at/due_at keys,
        # or mismatched updated_by_user_id in snapshot -> WF_TASK_MISSING_AUDIT
        bad_task_snaps = (
            _snap_task(
                iid,
                status_val="approved",
                acted_by=world["hod_cs"],
                acted_at=ts_wrong,
                reason="OK",
                updated_by=world["hod_cs"],
            ),
            _snap_task(
                iid,
                status_val="approved",
                acted_by=world["hod_cs"],
                acted_at=ts_act,
                reason="OK",
                updated_by=world["hod_cs"],
                omit_keys=("acted_at",),
            ),
            _snap_task(
                iid,
                status_val="approved",
                acted_by=world["hod_cs"],
                acted_at=ts_act,
                reason="OK",
                updated_by=world["hod_cs"],
                omit_keys=("due_at",),
            ),
            _snap_task(
                iid,
                status_val="approved",
                acted_by=world["hod_cs"],
                acted_at=ts_act,
                reason="OK",
                updated_by=world["reg"],
            ),
        )
        for idx, bad_tn in enumerate(bad_task_snaps):
            with pytest.raises(DBAPIError, match="WF_TASK_MISSING_AUDIT"):
                async with app_db.tenant_session(ctx_a) as sa:
                    await sa.execute(
                        text(
                            "UPDATE workflow_tasks SET status = 'approved', "
                            "acted_by_user_id = :hod, updated_by_user_id = :hod, "
                            "acted_at = :tact, decision_reason = 'OK' WHERE id = :tid"
                        ),
                        {"hod": world["hod_cs"], "tact": ts_act, "tid": tid},
                    )
                    await sa.execute(
                        text(
                            "UPDATE workflow_instances SET status = 'approved', "
                            "completed_at = :tact, status_reason = 'OK', "
                            "updated_by_user_id = :hod WHERE id = :iid"
                        ),
                        {"tact": ts_act, "hod": world["hod_cs"], "iid": iid},
                    )
                    await sa.execute(
                        text(
                            "INSERT INTO workflow_history (id, tenant_id, instance_id, task_id, "
                            "event_type, from_status, to_status, step_order, actor_user_id, "
                            "reason) VALUES (:hid, :ta, :iid, :tid, 'approved', 'in_progress', "
                            "'approved', 1, :hod, 'OK')"
                        ),
                        {
                            "hid": uuid.uuid4(),
                            "ta": world["tenant_a"],
                            "iid": iid,
                            "tid": tid,
                            "hod": world["hod_cs"],
                        },
                    )
                    await sa.execute(
                        text(
                            "INSERT INTO comms_workflow_audit_events "
                            "(id, tenant_id, entity_type, entity_id, action, actor_user_id, "
                            "reason, previous_snapshot, new_snapshot) VALUES "
                            "(:e1, :ta, 'workflow_task', :tid, 'workflow_task.approved', :hod, "
                            "'OK', CAST(:tp AS jsonb), CAST(:tn AS jsonb)), "
                            "(:e2, :ta, 'workflow_instance', :iid, 'workflow_instance.approved', "
                            ":hod, 'OK', CAST(:ip AS jsonb), CAST(:inw AS jsonb))"
                        ),
                        {
                            "e1": uuid.uuid4(),
                            "e2": uuid.uuid4(),
                            "ta": world["tenant_a"],
                            "tid": tid,
                            "iid": iid,
                            "hod": world["hod_cs"],
                            "tp": (_snap_task(iid, due_at=ts_due_1) if idx == 0 else task_prev),
                            "tn": bad_tn,
                            "ip": inst_prev,
                            "inw": _snap_inst(
                                eid,
                                code="WFI-2027-000101",
                                status_val="approved",
                                completed_at=ts_act,
                                updated_by=world["hod_cs"],
                                status_reason="OK",
                            ),
                        },
                    )

        # Attack 8 & 9 on instance: missing completed_at / domain_action_executed_at key
        for bad_inst_new in (
            _snap_inst(
                eid,
                code="WFI-2027-000101",
                status_val="approved",
                completed_at=ts_act,
                updated_by=world["hod_cs"],
                status_reason="OK",
                omit_keys=("completed_at",),
            ),
            _snap_inst(
                eid,
                code="WFI-2027-000101",
                status_val="approved",
                completed_at=ts_act,
                updated_by=world["hod_cs"],
                status_reason="OK",
                omit_keys=("domain_action_executed_at",),
            ),
        ):
            with pytest.raises(DBAPIError, match="WF_MISSING_AUDIT"):
                async with app_db.tenant_session(ctx_a) as sa:
                    await sa.execute(
                        text(
                            "UPDATE workflow_tasks SET status = 'approved', "
                            "acted_by_user_id = :hod, updated_by_user_id = :hod, "
                            "acted_at = :tact, decision_reason = 'OK' WHERE id = :tid"
                        ),
                        {"hod": world["hod_cs"], "tact": ts_act, "tid": tid},
                    )
                    await sa.execute(
                        text(
                            "UPDATE workflow_instances SET status = 'approved', "
                            "completed_at = :tact, status_reason = 'OK', "
                            "updated_by_user_id = :hod WHERE id = :iid"
                        ),
                        {"tact": ts_act, "hod": world["hod_cs"], "iid": iid},
                    )
                    await sa.execute(
                        text(
                            "INSERT INTO workflow_history (id, tenant_id, instance_id, task_id, "
                            "event_type, from_status, to_status, step_order, actor_user_id, "
                            "reason) VALUES (:hid, :ta, :iid, :tid, 'approved', 'in_progress', "
                            "'approved', 1, :hod, 'OK')"
                        ),
                        {
                            "hid": uuid.uuid4(),
                            "ta": world["tenant_a"],
                            "iid": iid,
                            "tid": tid,
                            "hod": world["hod_cs"],
                        },
                    )
                    await sa.execute(
                        text(
                            "INSERT INTO comms_workflow_audit_events "
                            "(id, tenant_id, entity_type, entity_id, action, actor_user_id, "
                            "reason, previous_snapshot, new_snapshot) VALUES "
                            "(:e1, :ta, 'workflow_task', :tid, 'workflow_task.approved', :hod, "
                            "'OK', CAST(:tp AS jsonb), CAST(:tn AS jsonb)), "
                            "(:e2, :ta, 'workflow_instance', :iid, 'workflow_instance.approved', "
                            ":hod, 'OK', CAST(:ip AS jsonb), CAST(:inw AS jsonb))"
                        ),
                        {
                            "e1": uuid.uuid4(),
                            "e2": uuid.uuid4(),
                            "ta": world["tenant_a"],
                            "tid": tid,
                            "iid": iid,
                            "hod": world["hod_cs"],
                            "tp": task_prev,
                            "tn": _snap_task(
                                iid,
                                status_val="approved",
                                acted_by=world["hod_cs"],
                                acted_at=ts_act,
                                reason="OK",
                                updated_by=world["hod_cs"],
                            ),
                            "ip": inst_prev,
                            "inw": bad_inst_new,
                        },
                    )

        # Attack 5: Task due_at changes without exact audit / wrong actor / during approval
        with pytest.raises(DBAPIError, match="WF_TASK_DUE_DATE_DENIED"):
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "UPDATE workflow_tasks SET due_at = :dnew, "
                        "updated_by_user_id = :stu WHERE id = :tid"
                    ),
                    {"dnew": ts_due_1, "stu": world["stu_cs"], "tid": tid},
                )
        with pytest.raises(DBAPIError, match="WF_TASK_MISSING_AUDIT"):
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "UPDATE workflow_tasks SET due_at = :dnew, "
                        "updated_by_user_id = :adm WHERE id = :tid"
                    ),
                    {"dnew": ts_due_1, "adm": world["admin"], "tid": tid},
                )
        with pytest.raises(DBAPIError, match="WF_TASK_MISSING_AUDIT"):
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "UPDATE workflow_tasks SET due_at = :dnew, "
                        "updated_by_user_id = :adm WHERE id = :tid"
                    ),
                    {"dnew": ts_due_1, "adm": world["admin"], "tid": tid},
                )
                await sa.execute(
                    text(
                        "INSERT INTO comms_workflow_audit_events "
                        "(id, tenant_id, entity_type, entity_id, action, actor_user_id, "
                        "previous_snapshot, new_snapshot) VALUES "
                        "(:e1, :ta, 'workflow_task', :tid, 'workflow_task.due_date_updated', "
                        ":adm, CAST(:tp AS jsonb), CAST(:tn AS jsonb))"
                    ),
                    {
                        "e1": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "tid": tid,
                        "adm": world["admin"],
                        "tp": _snap_task(iid, due_at=ts_due_1),
                        "tn": _snap_task(iid, due_at=ts_due_1),
                    },
                )
        with pytest.raises(DBAPIError, match="WF_TASK_TIMESTAMP_INVALID"):
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "UPDATE workflow_tasks SET status = 'approved', due_at = :dnew, "
                        "acted_by_user_id = :hod, updated_by_user_id = :hod, "
                        "acted_at = :tact WHERE id = :tid"
                    ),
                    {"dnew": ts_due_1, "hod": world["hod_cs"], "tact": ts_act, "tid": tid},
                )

        # Legitimate due_at update with exact OLD & NEW timestamps (using non-UTC +05:30 offset!)
        async with app_db.tenant_session(ctx_a) as sa:
            await sa.execute(
                text(
                    "UPDATE workflow_tasks SET due_at = :dnew, "
                    "updated_by_user_id = :adm WHERE id = :tid"
                ),
                {"dnew": ts_due_1, "adm": world["admin"], "tid": tid},
            )
            tn_due_ist = json.loads(_snap_task(iid, due_at=ts_due_1))
            tn_due_ist["due_at"] = ts_due_1.astimezone(ist_tz).isoformat()
            await sa.execute(
                text(
                    "INSERT INTO comms_workflow_audit_events "
                    "(id, tenant_id, entity_type, entity_id, action, actor_user_id, "
                    "previous_snapshot, new_snapshot) VALUES "
                    "(:e1, :ta, 'workflow_task', :tid, 'workflow_task.due_date_updated', "
                    ":adm, CAST(:tp AS jsonb), CAST(:tn AS jsonb))"
                ),
                {
                    "e1": uuid.uuid4(),
                    "ta": world["tenant_a"],
                    "tid": tid,
                    "adm": world["admin"],
                    "tp": task_prev,
                    "tn": json.dumps(tn_due_ist),
                },
            )

        # Attack 6: Escalation without escalated_at or with wrong escalated_at in audit
        with pytest.raises(DBAPIError, match="WF_TASK_TIMESTAMP_INVALID"):
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "UPDATE workflow_tasks SET status = 'escalated', "
                        "escalated_to_role_key = 'registrar', escalation_reason = 'SLA', "
                        "updated_by_user_id = :adm WHERE id = :tid"
                    ),
                    {"adm": world["admin"], "tid": tid},
                )
        task_due_snap = _snap_task(iid, due_at=ts_due_1)
        with pytest.raises(DBAPIError, match="WF_TASK_MISSING_AUDIT"):
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "UPDATE workflow_tasks SET status = 'escalated', "
                        "escalated_at = :tesc, escalated_to_role_key = 'registrar', "
                        "escalation_reason = 'SLA', updated_by_user_id = :adm WHERE id = :tid"
                    ),
                    {"tesc": ts_esc, "adm": world["admin"], "tid": tid},
                )
                await sa.execute(
                    text(
                        "INSERT INTO workflow_history (id, tenant_id, instance_id, task_id, "
                        "event_type, from_status, to_status, step_order, actor_user_id, reason) "
                        "VALUES (:hid, :ta, :iid, :tid, 'escalated', 'in_progress', 'in_progress', "
                        "1, :adm, 'SLA')"
                    ),
                    {
                        "hid": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "iid": iid,
                        "tid": tid,
                        "adm": world["admin"],
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO comms_workflow_audit_events "
                        "(id, tenant_id, entity_type, entity_id, action, actor_user_id, reason, "
                        "previous_snapshot, new_snapshot) VALUES "
                        "(:e1, :ta, 'workflow_task', :tid, 'workflow_task.escalated', :adm, 'SLA', "
                        "CAST(:tp AS jsonb), CAST(:tn AS jsonb))"
                    ),
                    {
                        "e1": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "tid": tid,
                        "adm": world["admin"],
                        "tp": task_due_snap,
                        "tn": _snap_task(
                            iid,
                            status_val="escalated",
                            due_at=ts_due_1,
                            escalated_at=ts_wrong,
                            escalated_to="registrar",
                            esc_reason="SLA",
                        ),
                    },
                )

        # Legitimate escalation -> verify prior rollbacks leaked nothing and transition passes!
        async with app_db.tenant_session(ctx_a) as sa:
            await sa.execute(
                text(
                    "UPDATE workflow_tasks SET status = 'escalated', "
                    "escalated_at = :tesc, escalated_to_role_key = 'registrar', "
                    "escalation_reason = 'SLA', updated_by_user_id = :adm WHERE id = :tid"
                ),
                {"tesc": ts_esc, "adm": world["admin"], "tid": tid},
            )
            await sa.execute(
                text(
                    "INSERT INTO workflow_history (id, tenant_id, instance_id, task_id, "
                    "event_type, from_status, to_status, step_order, actor_user_id, reason) "
                    "VALUES (:hid, :ta, :iid, :tid, 'escalated', 'in_progress', 'in_progress', "
                    "1, :adm, 'SLA')"
                ),
                {
                    "hid": uuid.uuid4(),
                    "ta": world["tenant_a"],
                    "iid": iid,
                    "tid": tid,
                    "adm": world["admin"],
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO comms_workflow_audit_events "
                    "(id, tenant_id, entity_type, entity_id, action, actor_user_id, reason, "
                    "previous_snapshot, new_snapshot) VALUES "
                    "(:e1, :ta, 'workflow_task', :tid, 'workflow_task.escalated', :adm, 'SLA', "
                    "CAST(:tp AS jsonb), CAST(:tn AS jsonb))"
                ),
                {
                    "e1": uuid.uuid4(),
                    "ta": world["tenant_a"],
                    "tid": tid,
                    "adm": world["admin"],
                    "tp": task_due_snap,
                    "tn": _snap_task(
                        iid,
                        status_val="escalated",
                        due_at=ts_due_1,
                        escalated_at=ts_esc,
                        escalated_to="registrar",
                        esc_reason="SLA",
                    ),
                },
            )

        # Attack 6b: Mutating historical escalated_at while approving -> WF_TASK_TIMESTAMP_INVALID
        with pytest.raises(DBAPIError, match="WF_TASK_TIMESTAMP_INVALID"):
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "UPDATE workflow_tasks SET status = 'approved', escalated_at = :tw, "
                        "acted_by_user_id = :hod, updated_by_user_id = :hod, acted_at = :tact "
                        "WHERE id = :tid"
                    ),
                    {"tw": ts_wrong, "hod": world["hod_cs"], "tact": ts_act, "tid": tid},
                )

        # Attack 3 & 10: Domain action execution timestamp provenance & valid final completion
        ext_iid, ext_tid, ext_eid = await _seed_open_pair(
            code="WFI-2027-000102", etype="research_proposal", dom_status="pending"
        )
        # Missing domain_action_executed_at when succeeded -> WF_INST_TIMESTAMP_INVALID
        with pytest.raises(DBAPIError, match="WF_INST_TIMESTAMP_INVALID"):
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "UPDATE workflow_instances SET status = 'approved', completed_at = :tact, "
                        "domain_action_status = 'succeeded', "
                        "domain_action_type = 'research_proposal.approved', "
                        "updated_by_user_id = :hod WHERE id = :iid"
                    ),
                    {"tact": ts_act, "hod": world["hod_cs"], "iid": ext_iid},
                )
        # Forged domain_action_executed_at mismatch in audit -> WF_MISSING_AUDIT
        with pytest.raises(DBAPIError, match="WF_MISSING_AUDIT"):
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "UPDATE workflow_tasks SET status = 'approved', acted_by_user_id = :hod, "
                        "updated_by_user_id = :hod, acted_at = :tact, decision_reason = 'OK' "
                        "WHERE id = :tid"
                    ),
                    {"hod": world["hod_cs"], "tact": ts_act, "tid": ext_tid},
                )
                await sa.execute(
                    text(
                        "UPDATE workflow_instances SET status = 'approved', completed_at = :tact, "
                        "domain_action_status = 'succeeded', "
                        "domain_action_type = 'research_proposal.approved', "
                        "domain_action_executed_at = :tact, status_reason = 'OK', "
                        "updated_by_user_id = :hod WHERE id = :iid"
                    ),
                    {"tact": ts_act, "hod": world["hod_cs"], "iid": ext_iid},
                )
                await sa.execute(
                    text(
                        "INSERT INTO workflow_history (id, tenant_id, instance_id, task_id, "
                        "event_type, from_status, to_status, step_order, actor_user_id, reason) "
                        "VALUES (:hid, :ta, :iid, :tid, 'approved', 'in_progress', 'approved', "
                        "1, :hod, 'OK')"
                    ),
                    {
                        "hid": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "iid": ext_iid,
                        "tid": ext_tid,
                        "hod": world["hod_cs"],
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO comms_workflow_audit_events "
                        "(id, tenant_id, entity_type, entity_id, action, actor_user_id, reason, "
                        "previous_snapshot, new_snapshot) VALUES "
                        "(:e1, :ta, 'workflow_task', :tid, 'workflow_task.approved', :hod, 'OK', "
                        "CAST(:tp AS jsonb), CAST(:tn AS jsonb)), "
                        "(:e2, :ta, 'workflow_instance', :iid, 'workflow_instance.approved', "
                        ":hod, 'OK', CAST(:ip AS jsonb), CAST(:inw AS jsonb))"
                    ),
                    {
                        "e1": uuid.uuid4(),
                        "e2": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "tid": ext_tid,
                        "iid": ext_iid,
                        "hod": world["hod_cs"],
                        "tp": _snap_task(ext_iid),
                        "tn": _snap_task(
                            ext_iid,
                            status_val="approved",
                            acted_by=world["hod_cs"],
                            acted_at=ts_act,
                            reason="OK",
                            updated_by=world["hod_cs"],
                        ),
                        "ip": _snap_inst(
                            ext_eid,
                            code="WFI-2027-000102",
                            etype="research_proposal",
                            dom_status="pending",
                        ),
                        "inw": _snap_inst(
                            ext_eid,
                            code="WFI-2027-000102",
                            etype="research_proposal",
                            status_val="approved",
                            completed_at=ts_act,
                            updated_by=world["hod_cs"],
                            status_reason="OK",
                            dom_status="succeeded",
                            dom_type="research_proposal.approved",
                            dom_executed_at=ts_wrong,
                        ),
                    },
                )

        # Verify rejected external TX rolled back completely before valid approval succeeds
        async with app_db.tenant_session(ctx_a) as sa:
            row = (
                await sa.execute(
                    text(
                        "SELECT status, completed_at, domain_action_status, "
                        "domain_action_executed_at FROM workflow_instances WHERE id = :iid"
                    ),
                    {"iid": ext_iid},
                )
            ).one()
            assert row.status == "in_progress"
            assert row.completed_at is None
            assert row.domain_action_status == "pending"
            assert row.domain_action_executed_at is None

            await sa.execute(
                text(
                    "UPDATE workflow_tasks SET status = 'approved', acted_by_user_id = :hod, "
                    "updated_by_user_id = :hod, acted_at = :tact, decision_reason = 'OK' "
                    "WHERE id = :tid"
                ),
                {"hod": world["hod_cs"], "tact": ts_act, "tid": ext_tid},
            )
            await sa.execute(
                text(
                    "UPDATE workflow_instances SET status = 'approved', completed_at = :tact, "
                    "domain_action_status = 'succeeded', "
                    "domain_action_type = 'research_proposal.approved', "
                    "domain_action_executed_at = :tact, status_reason = 'OK', "
                    "updated_by_user_id = :hod WHERE id = :iid"
                ),
                {"tact": ts_act, "hod": world["hod_cs"], "iid": ext_iid},
            )
            await sa.execute(
                text(
                    "INSERT INTO workflow_history (id, tenant_id, instance_id, task_id, "
                    "event_type, from_status, to_status, step_order, actor_user_id, reason) "
                    "VALUES (:hid, :ta, :iid, :tid, 'approved', 'in_progress', 'approved', "
                    "1, :hod, 'OK')"
                ),
                {
                    "hid": uuid.uuid4(),
                    "ta": world["tenant_a"],
                    "iid": ext_iid,
                    "tid": ext_tid,
                    "hod": world["hod_cs"],
                },
            )
            await sa.execute(
                text(
                    "INSERT INTO comms_workflow_audit_events "
                    "(id, tenant_id, entity_type, entity_id, action, actor_user_id, reason, "
                    "previous_snapshot, new_snapshot) VALUES "
                    "(:e1, :ta, 'workflow_task', :tid, 'workflow_task.approved', :hod, 'OK', "
                    "CAST(:tp AS jsonb), CAST(:tn AS jsonb)), "
                    "(:e2, :ta, 'workflow_instance', :iid, 'workflow_instance.approved', "
                    ":hod, 'OK', CAST(:ip AS jsonb), CAST(:inw AS jsonb))"
                ),
                {
                    "e1": uuid.uuid4(),
                    "e2": uuid.uuid4(),
                    "ta": world["tenant_a"],
                    "tid": ext_tid,
                    "iid": ext_iid,
                    "hod": world["hod_cs"],
                    "tp": _snap_task(ext_iid),
                    "tn": _snap_task(
                        ext_iid,
                        status_val="approved",
                        acted_by=world["hod_cs"],
                        acted_at=ts_act,
                        reason="OK",
                        updated_by=world["hod_cs"],
                    ),
                    "ip": _snap_inst(
                        ext_eid,
                        code="WFI-2027-000102",
                        etype="research_proposal",
                        dom_status="pending",
                    ),
                    "inw": _snap_inst(
                        ext_eid,
                        code="WFI-2027-000102",
                        etype="research_proposal",
                        status_val="approved",
                        completed_at=ts_act,
                        updated_by=world["hod_cs"],
                        status_reason="OK",
                        dom_status="succeeded",
                        dom_type="research_proposal.approved",
                        dom_executed_at=ts_act,
                    ),
                },
            )


async def test_cwf_022t_task_mutation_authorization_adversarial() -> None:
    """Verify CAMPUSOS-022T least-privilege workflow.task.manage across DB triggers and API."""
    async with _cwf_env() as (app, app_db, mig_db, _url):
        world = await _seed_world(mig_db, app_db)
        transport = ASGITransport(app=app)
        ctx_a = TenantContext(
            tenant_id=world["tenant_a"],
            tenant_slug="alpha-cwf",
            source="test",
        )
        ts_due_1 = datetime(2027, 1, 8, 9, 30, 0, 123456, tzinfo=UTC)
        ts_due_2 = datetime(2027, 1, 9, 10, 45, 0, 654321, tzinfo=UTC)
        ts_esc = datetime(2027, 1, 7, 14, 15, 30, 222222, tzinfo=UTC)

        async with (
            AsyncClient(transport=transport, base_url="http://test") as c_admin,
            AsyncClient(transport=transport, base_url="http://test") as c_reg,
            AsyncClient(transport=transport, base_url="http://test") as c_hod_cs,
            AsyncClient(transport=transport, base_url="http://test") as c_hod_me,
            AsyncClient(transport=transport, base_url="http://test") as c_fac,
            AsyncClient(transport=transport, base_url="http://test") as c_fin,
        ):
            h_admin = await _login(c_admin, "admin@alpha.edu", tenant_id=world["tenant_a"])
            _h_reg = await _login(c_reg, "reg@alpha.edu", tenant_id=world["tenant_a"])
            h_hod_cs = await _login(c_hod_cs, "hod.cs@alpha.edu", tenant_id=world["tenant_a"])
            h_hod_me = await _login(c_hod_me, "hod.me@alpha.edu", tenant_id=world["tenant_a"])
            h_fac = await _login(c_fac, "fac.cs@alpha.edu", tenant_id=world["tenant_a"])
            h_fin = await _login(c_fin, "finance@alpha.edu", tenant_id=world["tenant_a"])

            async def _create_def(key: str) -> tuple[uuid.UUID, uuid.UUID]:
                r = await c_admin.post(
                    "/api/v1/comms-workflows/workflows/definitions",
                    headers=h_admin,
                    json={
                        "definition_key": key,
                        "name": f"Def {key}",
                        "target_domain": "research",
                        "require_maker_checker": True,
                        "sla_hours": 48,
                        "steps": [
                            {
                                "step_order": 1,
                                "step_key": "review",
                                "name": "Department Review",
                                "assignment_type": "department_role",
                                "assigned_role_key": "department_head",
                                "escalation_hours": 48,
                            }
                        ],
                    },
                )
                assert r.status_code == 201, r.text
                d = r.json()
                act = await c_admin.post(
                    f"/api/v1/comms-workflows/workflows/definitions/{d['id']}/activate",
                    headers=h_admin,
                    json={},
                )
                assert act.status_code == 200, act.text
                return uuid.UUID(d["id"]), uuid.UUID(d["steps"][0]["id"])

            def_id, step_id = await _create_def("task_auth_022t")

            def _snap_task(
                iid: uuid.UUID,
                *,
                dept_id: uuid.UUID | None,
                status_val: str = "pending",
                due_at: datetime | None = None,
                escalated_at: datetime | None = None,
                escalated_to: str | None = None,
                esc_reason: str | None = None,
                updated_by: uuid.UUID | None = None,
            ) -> str:
                return json.dumps(
                    {
                        "instance_id": str(iid),
                        "step_id": str(step_id),
                        "step_order": 1,
                        "assignment_type": "department_role",
                        "assigned_role_key": "department_head",
                        "assigned_department_id": str(dept_id) if dept_id else None,
                        "assigned_user_id": None,
                        "required_domain_permission": None,
                        "status": status_val,
                        "due_at": due_at.astimezone(UTC).isoformat() if due_at else None,
                        "escalated_at": (
                            escalated_at.astimezone(UTC).isoformat() if escalated_at else None
                        ),
                        "escalated_to_role_key": escalated_to,
                        "escalation_reason": esc_reason,
                        "acted_by_user_id": None,
                        "acted_at": None,
                        "decision_comment": None,
                        "decision_reason": None,
                        "created_by_user_id": str(world["admin"]),
                        "updated_by_user_id": (
                            str(updated_by) if updated_by else str(world["admin"])
                        ),
                    },
                    sort_keys=True,
                )

            async def _seed_task(
                code: str, dept_id: uuid.UUID | None
            ) -> tuple[uuid.UUID, uuid.UUID]:
                iid = uuid.uuid4()
                tid = uuid.uuid4()
                eid = uuid.uuid4()
                inst_snap = json.dumps(
                    {
                        "instance_code": code,
                        "definition_id": str(def_id),
                        "definition_version": 1,
                        "target_domain": "research",
                        "entity_type": "research_proposal",
                        "entity_id": str(eid),
                        "department_id": str(dept_id) if dept_id else None,
                        "title": f"Task {code}",
                        "summary": None,
                        "status": "in_progress",
                        "current_step_order": 1,
                        "requester_user_id": str(world["admin"]),
                        "requester_membership_id": str(world["mem_admin"]),
                        "completed_at": None,
                        "cancelled_reason": None,
                        "cancelled_by_user_id": None,
                        "updated_by_user_id": str(world["admin"]),
                        "status_reason": None,
                        "domain_action_status": "not_required",
                        "domain_action_type": None,
                        "domain_action_idempotency_key": None,
                        "domain_action_attempt_count": 0,
                        "domain_action_last_error": None,
                        "domain_action_executed_at": None,
                    },
                    sort_keys=True,
                )
                async with app_db.tenant_session(ctx_a) as sa:
                    await sa.execute(
                        text(
                            "INSERT INTO workflow_instances (id, tenant_id, instance_code, "
                            "definition_id, definition_version, target_domain, entity_type, "
                            "entity_id, department_id, title, status, current_step_order, "
                            "requester_user_id, requester_membership_id, updated_by_user_id, "
                            "domain_action_status) VALUES (:iid, :ta, :code, :did, 1, 'research', "
                            "'research_proposal', :eid, :dept, :title, 'in_progress', 1, :req, "
                            ":rmem, :req, 'not_required')"
                        ),
                        {
                            "iid": iid,
                            "ta": world["tenant_a"],
                            "code": code,
                            "did": def_id,
                            "eid": eid,
                            "dept": dept_id,
                            "title": f"Task {code}",
                            "req": world["admin"],
                            "rmem": world["mem_admin"],
                        },
                    )
                    await sa.execute(
                        text(
                            "INSERT INTO workflow_tasks (id, tenant_id, instance_id, step_id, "
                            "step_order, assignment_type, assigned_role_key, "
                            "assigned_department_id, status, created_by_user_id, "
                            "updated_by_user_id) VALUES "
                            "(:tid, :ta, :iid, :sid, 1, 'department_role', 'department_head', "
                            ":dept, 'pending', :req, :req)"
                        ),
                        {
                            "tid": tid,
                            "ta": world["tenant_a"],
                            "iid": iid,
                            "sid": step_id,
                            "dept": dept_id,
                            "req": world["admin"],
                        },
                    )
                    await sa.execute(
                        text(
                            "INSERT INTO workflow_history (id, tenant_id, instance_id, task_id, "
                            "event_type, to_status, step_order, actor_user_id) VALUES "
                            "(:hid, :ta, :iid, :tid, 'started', 'in_progress', 1, :req)"
                        ),
                        {
                            "hid": uuid.uuid4(),
                            "ta": world["tenant_a"],
                            "iid": iid,
                            "tid": tid,
                            "req": world["admin"],
                        },
                    )
                    await sa.execute(
                        text(
                            "INSERT INTO comms_workflow_audit_events "
                            "(id, tenant_id, entity_type, entity_id, action, actor_user_id, "
                            "previous_snapshot, new_snapshot) VALUES "
                            "(:a1, :ta, 'workflow_instance', :iid, 'workflow_instance.started', "
                            ":req, NULL, CAST(:si AS jsonb)), "
                            "(:a2, :ta, 'workflow_task', :tid, 'workflow_task.assigned', "
                            ":req, NULL, CAST(:st AS jsonb))"
                        ),
                        {
                            "a1": uuid.uuid4(),
                            "a2": uuid.uuid4(),
                            "ta": world["tenant_a"],
                            "iid": iid,
                            "tid": tid,
                            "req": world["admin"],
                            "si": inst_snap,
                            "st": _snap_task(iid, dept_id=dept_id),
                        },
                    )
                return iid, tid

            cs_iid, cs_tid = await _seed_task("WFI-2027-022T01", world["dept_cs"])
            me_iid, me_tid = await _seed_task("WFI-2027-022T02", world["dept_me"])
            global_iid, global_tid = await _seed_task("WFI-2027-022T03", None)

            # 1 & 2. Read-only workflow.report.view (finance_staff) & faculty WITHOUT manage denied
            for actor_id in (world["fin"], world["hr"], world["res"], world["fac_cs"]):
                with pytest.raises(DBAPIError, match="WF_TASK_DUE_DATE_DENIED"):
                    async with app_db.tenant_session(ctx_a) as sa:
                        await sa.execute(
                            text(
                                "UPDATE workflow_tasks SET due_at = :dnew, "
                                "updated_by_user_id = :uid WHERE id = :tid"
                            ),
                            {"dnew": ts_due_1, "uid": actor_id, "tid": cs_tid},
                        )
                with pytest.raises(DBAPIError, match="WF_TASK_ESCALATION_DENIED"):
                    async with app_db.tenant_session(ctx_a) as sa:
                        await sa.execute(
                            text(
                                "UPDATE workflow_tasks SET status = 'escalated', "
                                "escalated_at = :tesc, escalated_to_role_key = 'registrar', "
                                "escalation_reason = 'SLA', updated_by_user_id = :uid "
                                "WHERE id = :tid"
                            ),
                            {"tesc": ts_esc, "uid": actor_id, "tid": cs_tid},
                        )

            # API escalation denied (403) for workflow.report.view-only & faculty
            esc_fin = await c_fin.post(
                f"/api/v1/comms-workflows/workflows/tasks/{cs_tid}/escalate",
                headers=h_fin,
                json={"escalate_to_role_key": "university_admin", "reason": "Unauthorized SLA"},
            )
            assert esc_fin.status_code == 403
            esc_fac = await c_fac.post(
                f"/api/v1/comms-workflows/workflows/tasks/{cs_tid}/escalate",
                headers=h_fac,
                json={"escalate_to_role_key": "university_admin", "reason": "Unauthorized SLA"},
            )
            assert esc_fac.status_code == 403

            # 3 & 5. Department-scoped HOD CS denied on ME dept & NULL-dept tasks
            for target_tid in (me_tid, global_tid):
                with pytest.raises(DBAPIError, match="WF_TASK_DUE_DATE_DENIED"):
                    async with app_db.tenant_session(ctx_a) as sa:
                        await sa.execute(
                            text(
                                "UPDATE workflow_tasks SET due_at = :dnew, "
                                "updated_by_user_id = :uid WHERE id = :tid"
                            ),
                            {"dnew": ts_due_1, "uid": world["hod_cs"], "tid": target_tid},
                        )
                with pytest.raises(DBAPIError, match="WF_TASK_ESCALATION_DENIED"):
                    async with app_db.tenant_session(ctx_a) as sa:
                        await sa.execute(
                            text(
                                "UPDATE workflow_tasks SET status = 'escalated', "
                                "escalated_at = :tesc, escalated_to_role_key = 'registrar', "
                                "escalation_reason = 'Cross-dept SLA', updated_by_user_id = :uid "
                                "WHERE id = :tid"
                            ),
                            {"tesc": ts_esc, "uid": world["hod_cs"], "tid": target_tid},
                        )
            esc_cross_api = await c_hod_cs.post(
                f"/api/v1/comms-workflows/workflows/tasks/{me_tid}/escalate",
                headers=h_hod_cs,
                json={"escalate_to_role_key": "registrar", "reason": "Cross-dept API SLA"},
            )
            assert esc_cross_api.status_code == 403

            # 6. Suspended & expired membership denied even if role holds workflow.task.manage
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "UPDATE institutional_memberships SET status = 'suspended' "
                        "WHERE tenant_id = :ta AND id = :mid"
                    ),
                    {"ta": world["tenant_a"], "mid": world["mem_hod_cs"]},
                )
            with pytest.raises(DBAPIError, match="WF_TASK_MEMBERSHIP_INVALID"):
                async with app_db.tenant_session(ctx_a) as sa:
                    await sa.execute(
                        text(
                            "UPDATE workflow_tasks SET due_at = :dnew, "
                            "updated_by_user_id = :uid WHERE id = :tid"
                        ),
                        {"dnew": ts_due_1, "uid": world["hod_cs"], "tid": cs_tid},
                    )
            with pytest.raises(DBAPIError, match="WF_TASK_MEMBERSHIP_INVALID"):
                async with app_db.tenant_session(ctx_a) as sa:
                    await sa.execute(
                        text(
                            "UPDATE workflow_tasks SET status = 'escalated', "
                            "escalated_at = :tesc, escalated_to_role_key = 'registrar', "
                            "escalation_reason = 'Suspended', updated_by_user_id = :uid "
                            "WHERE id = :tid"
                        ),
                        {"tesc": ts_esc, "uid": world["hod_cs"], "tid": cs_tid},
                    )
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "UPDATE institutional_memberships SET status = 'active', "
                        "ends_at = now() - interval '1 minute' "
                        "WHERE tenant_id = :ta AND id = :mid"
                    ),
                    {"ta": world["tenant_a"], "mid": world["mem_hod_cs"]},
                )
            with pytest.raises(DBAPIError, match="WF_TASK_MEMBERSHIP_INVALID"):
                async with app_db.tenant_session(ctx_a) as sa:
                    await sa.execute(
                        text(
                            "UPDATE workflow_tasks SET due_at = :dnew, "
                            "updated_by_user_id = :uid WHERE id = :tid"
                        ),
                        {"dnew": ts_due_1, "uid": world["hod_cs"], "tid": cs_tid},
                    )
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "UPDATE institutional_memberships SET ends_at = NULL "
                        "WHERE tenant_id = :ta AND id = :mid"
                    ),
                    {"ta": world["tenant_a"], "mid": world["mem_hod_cs"]},
                )

            # 7 & 8. Split-role composition & role-revocation attacks
            # Grant hod_cs an extra Faculty role scoped to ME dept -> still CANNOT manage ME tasks!
            async with app_db.tenant_session(ctx_a) as sa:
                fac_role_id = (
                    await sa.execute(text("SELECT id FROM roles WHERE key = 'faculty'"))
                ).scalar_one()
                hod_role_id = (
                    await sa.execute(text("SELECT id FROM roles WHERE key = 'department_head'"))
                ).scalar_one()
                split_mra_id = uuid.uuid4()
                await sa.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:aid, :ta, :mid, :rid, 'DEPARTMENT', :dme)"
                    ),
                    {
                        "aid": split_mra_id,
                        "ta": world["tenant_a"],
                        "mid": world["mem_hod_cs"],
                        "rid": fac_role_id,
                        "dme": world["dept_me"],
                    },
                )
            with pytest.raises(DBAPIError, match="WF_TASK_DUE_DATE_DENIED"):
                async with app_db.tenant_session(ctx_a) as sa:
                    await sa.execute(
                        text(
                            "UPDATE workflow_tasks SET due_at = :dnew, "
                            "updated_by_user_id = :uid WHERE id = :tid"
                        ),
                        {"dnew": ts_due_1, "uid": world["hod_cs"], "tid": me_tid},
                    )
            with pytest.raises(DBAPIError, match="WF_TASK_ESCALATION_DENIED"):
                async with app_db.tenant_session(ctx_a) as sa:
                    await sa.execute(
                        text(
                            "UPDATE workflow_tasks SET status = 'escalated', "
                            "escalated_at = :tesc, escalated_to_role_key = 'registrar', "
                            "escalation_reason = 'Split role', updated_by_user_id = :uid "
                            "WHERE id = :tid"
                        ),
                        {"tesc": ts_esc, "uid": world["hod_cs"], "tid": me_tid},
                    )

            # Revoke department_head role (soft-revocation revoked_at = now()) while keeping
            # faculty role -> denied even on CS task!
            async with app_db.tenant_session(ctx_a) as sa:
                upd_rev = await sa.execute(
                    text(
                        "UPDATE membership_role_assignments SET revoked_at = now(), "
                        "revocation_reason = 'Test role revocation' "
                        "WHERE tenant_id = :ta AND membership_id = :mid "
                        "AND role_id = :rid AND revoked_at IS NULL"
                    ),
                    {"ta": world["tenant_a"], "mid": world["mem_hod_cs"], "rid": hod_role_id},
                )
                assert upd_rev.rowcount == 1
            with pytest.raises(DBAPIError, match="WF_TASK_DUE_DATE_DENIED"):
                async with app_db.tenant_session(ctx_a) as sa:
                    await sa.execute(
                        text(
                            "UPDATE workflow_tasks SET due_at = :dnew, "
                            "updated_by_user_id = :uid WHERE id = :tid"
                        ),
                        {"dnew": ts_due_1, "uid": world["hod_cs"], "tid": cs_tid},
                    )
            with pytest.raises(DBAPIError, match="WF_TASK_ESCALATION_DENIED"):
                async with app_db.tenant_session(ctx_a) as sa:
                    await sa.execute(
                        text(
                            "UPDATE workflow_tasks SET status = 'escalated', "
                            "escalated_at = :tesc, escalated_to_role_key = 'registrar', "
                            "escalation_reason = 'Revoked role', updated_by_user_id = :uid "
                            "WHERE id = :tid"
                        ),
                        {"tesc": ts_esc, "uid": world["hod_cs"], "tid": cs_tid},
                    )
            # Restore HOD CS exact CS role assignment & revoke temporary split ME faculty row
            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "UPDATE membership_role_assignments SET revoked_at = now(), "
                        "revocation_reason = 'Cleanup split row' "
                        "WHERE tenant_id = :ta AND id = :aid"
                    ),
                    {"ta": world["tenant_a"], "aid": split_mra_id},
                )
                await sa.execute(
                    text(
                        "UPDATE membership_role_assignments SET revoked_at = NULL, "
                        "revocation_reason = NULL "
                        "WHERE tenant_id = :ta AND membership_id = :mid AND role_id = :rid"
                    ),
                    {"ta": world["tenant_a"], "mid": world["mem_hod_cs"], "rid": hod_role_id},
                )

            # 9. Verify failed/rolled-back attempts left tasks, history & audit completely clean
            async with app_db.tenant_session(ctx_a) as sa:
                row = (
                    await sa.execute(
                        text(
                            "SELECT status, due_at, escalated_at "
                            "FROM workflow_tasks WHERE id = :tid"
                        ),
                        {"tid": cs_tid},
                    )
                ).one()
                assert row[0] == "pending"
                assert row[1] is None
                assert row[2] is None
                hist_cnt = int(
                    (
                        await sa.execute(
                            text("SELECT count(*) FROM workflow_history WHERE task_id = :tid"),
                            {"tid": cs_tid},
                        )
                    ).scalar_one()
                )
                assert hist_cnt == 1

            # 4 & 10. Authorized scoped HOD CS due_at update + exact audit (audit forgery
            # still fails!), then scoped HOD ME escalation & Registrar global escalation via API
            with pytest.raises(DBAPIError, match="WF_TASK_MISSING_AUDIT"):
                async with app_db.tenant_session(ctx_a) as sa:
                    await sa.execute(
                        text(
                            "UPDATE workflow_tasks SET due_at = :dnew, "
                            "updated_by_user_id = :hod WHERE id = :tid"
                        ),
                        {"dnew": ts_due_1, "hod": world["hod_cs"], "tid": cs_tid},
                    )
                    await sa.execute(
                        text(
                            "INSERT INTO comms_workflow_audit_events "
                            "(id, tenant_id, entity_type, entity_id, action, actor_user_id, "
                            "previous_snapshot, new_snapshot) VALUES "
                            "(:e1, :ta, 'workflow_task', :tid, 'workflow_task.due_date_updated', "
                            ":hod, CAST(:tp AS jsonb), CAST(:tn AS jsonb))"
                        ),
                        {
                            "e1": uuid.uuid4(),
                            "ta": world["tenant_a"],
                            "tid": cs_tid,
                            "hod": world["hod_cs"],
                            "tp": _snap_task(cs_iid, dept_id=world["dept_cs"]),
                            "tn": _snap_task(
                                cs_iid,
                                dept_id=world["dept_cs"],
                                due_at=ts_due_2,
                                updated_by=world["hod_cs"],
                            ),
                        },
                    )

            async with app_db.tenant_session(ctx_a) as sa:
                await sa.execute(
                    text(
                        "UPDATE workflow_tasks SET due_at = :dnew, "
                        "updated_by_user_id = :hod WHERE id = :tid"
                    ),
                    {"dnew": ts_due_1, "hod": world["hod_cs"], "tid": cs_tid},
                )
                await sa.execute(
                    text(
                        "INSERT INTO comms_workflow_audit_events "
                        "(id, tenant_id, entity_type, entity_id, action, actor_user_id, "
                        "previous_snapshot, new_snapshot) VALUES "
                        "(:e1, :ta, 'workflow_task', :tid, 'workflow_task.due_date_updated', "
                        ":hod, CAST(:tp AS jsonb), CAST(:tn AS jsonb))"
                    ),
                    {
                        "e1": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "tid": cs_tid,
                        "hod": world["hod_cs"],
                        "tp": _snap_task(cs_iid, dept_id=world["dept_cs"]),
                        "tn": _snap_task(
                            cs_iid,
                            dept_id=world["dept_cs"],
                            due_at=ts_due_1,
                            updated_by=world["hod_cs"],
                        ),
                    },
                )

            esc_hod_cs = await c_hod_cs.post(
                f"/api/v1/comms-workflows/workflows/tasks/{cs_tid}/escalate",
                headers=h_hod_cs,
                json={"escalate_to_role_key": "registrar", "reason": "Scoped HOD escalation"},
            )
            assert esc_hod_cs.status_code == 200, esc_hod_cs.text
            esc_hod_me = await c_hod_me.post(
                f"/api/v1/comms-workflows/workflows/tasks/{me_tid}/escalate",
                headers=h_hod_me,
                json={"escalate_to_role_key": "registrar", "reason": "Scoped ME escalation"},
            )
            assert esc_hod_me.status_code == 200, esc_hod_me.text
            esc_reg_global = await c_reg.post(
                f"/api/v1/comms-workflows/workflows/tasks/{global_tid}/escalate",
                headers=_h_reg,
                json={"escalate_to_role_key": "university_admin", "reason": "Registrar global SLA"},
            )
            assert esc_reg_global.status_code == 200, esc_reg_global.text

            # HOD cannot define new workflows (workflow.definition.manage stays separated!)
            deny_def = await c_hod_cs.post(
                "/api/v1/comms-workflows/workflows/definitions",
                headers=h_hod_cs,
                json={
                    "definition_key": "hod_forbidden_def",
                    "name": "HOD Def",
                    "target_domain": "research",
                    "steps": [
                        {
                            "step_order": 1,
                            "step_key": "s1",
                            "name": "Step",
                            "assignment_type": "role",
                            "assigned_role_key": "registrar",
                        }
                    ],
                },
            )
            assert deny_def.status_code == 403


async def test_cwf_023r3_placement_outcome_and_analytics_domain_permissions() -> None:
    """Verify placement outcome status counts and domain RBAC intersection against Postgres."""
    from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity
    from app.modules.access.catalog import ROLE_PERMISSION_MATRIX
    from app.modules.comms_workflows.analytics_service import AnalyticsService

    async with _cwf_env() as (app, app_db, mig_db, _url):
        world = await _seed_world(mig_db, app_db)
        transport = ASGITransport(app=app)
        ctx_a = TenantContext(tenant_id=world["tenant_a"], tenant_slug="alpha-cwf", source="test")

        plc_uid = uuid.uuid4()
        sup_uid = uuid.uuid4()
        parent_uid = uuid.uuid4()
        mixed_wf_uid = uuid.uuid4()
        pw_hash = Argon2PasswordService().hash_password("CampusOSCWF2026!")
        now = datetime.now(UTC)

        async with mig_db.unscoped_session() as sm:
            for uid, email, name in (
                (plc_uid, "placement@alpha.edu", "Placement Officer"),
                (sup_uid, "support@alpha.edu", "Support Staff"),
                (parent_uid, "parent@alpha.edu", "Guardian User"),
                (mixed_wf_uid, "mixed.wf@alpha.edu", "Mixed Scope User"),
            ):
                await sm.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:uid, :em, :fn, 'active', true)"
                    ),
                    {"uid": uid, "em": email, "fn": name},
                )
                await sm.execute(
                    text(
                        "INSERT INTO user_credentials (id, user_id, provider_type, "
                        "password_hash, password_updated_at, failed_attempts) "
                        "VALUES (:cid, :uid, 'local_password', :ph, :now, 0)"
                    ),
                    {"cid": uuid.uuid4(), "uid": uid, "ph": pw_hash, "now": now},
                )
            role_rows = {
                str(k): v
                for k, v in (await sm.execute(text("SELECT key, id FROM roles"))).all()
            }
            perm_rows = {
                str(c): v
                for c, v in (await sm.execute(text("SELECT code, id FROM permissions"))).all()
            }

        async with app_db.tenant_session(ctx_a) as sa:
            # Give HOD CS and HOD ME department placement_staff access for dept outcome assertions
            for mid, did in (
                (world["mem_hod_cs"], world["dept_cs"]),
                (world["mem_hod_me"], world["dept_me"]),
            ):
                await sa.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:id, :ta, :mid, :rid, 'DEPARTMENT', :did)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "mid": mid,
                        "rid": role_rows["placement_staff"],
                        "did": did,
                    },
                )

            # Create memberships for placement_staff, student_support_staff, parent_guardian
            for uid, rkey, stype, scid in (
                (plc_uid, "placement_staff", "INSTITUTION", None),
                (sup_uid, "student_support_staff", "INSTITUTION", None),
                (parent_uid, "parent_guardian", "SELF", parent_uid),
            ):
                mid = uuid.uuid4()
                await sa.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :ta, :uid, 'active', :now, :now)"
                    ),
                    {"mid": mid, "ta": world["tenant_a"], "uid": uid, "now": now},
                )
                await sa.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:id, :ta, :mid, :rid, :st, :sid)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "mid": mid,
                        "rid": role_rows[rkey],
                        "st": stype,
                        "sid": scid,
                    },
                )

            # Mixed-scope user: placement_staff
            # (analytics.institution.view, NO workflow.report.view)
            # + department_head bound ONLY to CS (workflow.report.view ONLY in CS)
            mixed_mid = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO institutional_memberships "
                    "(id, tenant_id, user_id, status, starts_at, approved_at) "
                    "VALUES (:mid, :ta, :uid, 'active', :now, :now)"
                ),
                {"mid": mixed_mid, "ta": world["tenant_a"], "uid": mixed_wf_uid, "now": now},
            )
            await sa.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) VALUES "
                    "(:a1, :ta, :mid, :rplc, 'INSTITUTION', NULL), "
                    "(:a2, :ta, :mid, :rhod, 'DEPARTMENT', :dcs)"
                ),
                {
                    "a1": uuid.uuid4(),
                    "a2": uuid.uuid4(),
                    "ta": world["tenant_a"],
                    "mid": mixed_mid,
                    "rplc": role_rows["placement_staff"],
                    "rhod": role_rows["department_head"],
                    "dcs": world["dept_cs"],
                },
            )

            # Seed Placement employer, opportunities, applications, accepted offers, and outcomes:
            # CS: 1 verified, 1 pending_verification, 1 revoked
            # ME: 2 verified
            emp_id = uuid.uuid4()
            await sa.execute(
                text(
                    "INSERT INTO placement_employers "
                    "(id, tenant_id, employer_code, name, normalized_name, industry, status) "
                    "VALUES (:id, :ta, 'EMP-R3', 'BetaWorks', 'betaworks', 'Software', 'active')"
                ),
                {"id": emp_id, "ta": world["tenant_a"]},
            )
            outcome_specs = [
                (
                    "CS-VER-1",
                    world["dept_cs"],
                    world["prog_cs"],
                    world["stu_cs_id"],
                    "verified",
                ),
                (
                    "CS-PND-1",
                    world["dept_cs"],
                    world["prog_cs"],
                    world["stu_cs_id"],
                    "pending_verification",
                ),
                (
                    "CS-REV-1",
                    world["dept_cs"],
                    world["prog_cs"],
                    world["stu_cs_id"],
                    "revoked",
                ),
                (
                    "ME-VER-1",
                    world["dept_me"],
                    world["prog_me"],
                    world["stu_me_id"],
                    "verified",
                ),
                (
                    "ME-VER-2",
                    world["dept_me"],
                    world["prog_me"],
                    world["stu_me_id"],
                    "verified",
                ),
            ]
            for idx, (label, did, pid, sid, ver_status) in enumerate(outcome_specs, start=1):
                opp_id = uuid.uuid4()
                app_id = uuid.uuid4()
                off_id = uuid.uuid4()
                out_id = uuid.uuid4()
                await sa.execute(
                    text(
                        "INSERT INTO placement_opportunities "
                        "(id, tenant_id, opportunity_code, employer_id, academic_year_id, "
                        "department_id, title, opportunity_type, applications_open_at, "
                        "applications_close_at, status) "
                        "VALUES (:oid, :ta, :ocd, :eid, :ay, :did, :ttl, 'full_time', "
                        "now() - interval '2 days', now() + interval '10 days', 'open')"
                    ),
                    {
                        "oid": opp_id,
                        "ta": world["tenant_a"],
                        "ocd": f"OPP-R3-{idx}",
                        "eid": emp_id,
                        "ay": world["ay_id"],
                        "did": did,
                        "ttl": label,
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO placement_applications "
                        "(id, tenant_id, application_number, opportunity_id, student_id, "
                        "department_id, program_id, eligibility_status, status) "
                        "VALUES (:aid, :ta, :anu, :oid, :sid, :did, :pid, "
                        "'requires_review', 'submitted')"
                    ),
                    {
                        "aid": app_id,
                        "ta": world["tenant_a"],
                        "anu": f"PLA-R3-{idx}",
                        "oid": opp_id,
                        "sid": sid,
                        "did": did,
                        "pid": pid,
                    },
                )
                await sa.execute(
                    text(
                        "UPDATE placement_applications SET eligibility_status = 'eligible', "
                        "eligibility_verified_by_user_id = :adm, "
                        "eligibility_verified_at = now(), "
                        "eligibility_verification_notes = 'Verified in test' "
                        "WHERE tenant_id = :ta AND id = :aid"
                    ),
                    {"adm": world["admin"], "ta": world["tenant_a"], "aid": app_id},
                )
                await sa.execute(
                    text(
                        "INSERT INTO placement_audit_events "
                        "(id, tenant_id, entity_type, entity_id, action, actor_user_id, reason, "
                        "previous_value_json, new_value_json) "
                        "VALUES (:aeid, :ta, 'application', :aid, "
                        "'application_eligibility_verified', :adm, 'Verified in test', "
                        "jsonb_build_object('eligibility_status', 'requires_review', "
                        "'status', 'submitted'), "
                        "jsonb_build_object('eligibility_status', 'eligible', "
                        "'status', 'submitted'))"
                    ),
                    {
                        "aeid": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "aid": app_id,
                        "adm": world["admin"],
                    },
                )
                await sa.execute(
                    text(
                        "INSERT INTO placement_application_status_history "
                        "(id, tenant_id, application_id, from_status, to_status, actor_user_id) "
                        "VALUES (:hid, :ta, :aid, NULL, 'submitted', :adm)"
                    ),
                    {
                        "hid": uuid.uuid4(),
                        "ta": world["tenant_a"],
                        "aid": app_id,
                        "adm": world["admin"],
                    },
                )
                for prev_st, app_step in (
                    ("submitted", "shortlisted"),
                    ("shortlisted", "selected"),
                ):
                    await sa.execute(
                        text(
                            "UPDATE placement_applications SET status = :st "
                            "WHERE tenant_id = :ta AND id = :aid"
                        ),
                        {"st": app_step, "ta": world["tenant_a"], "aid": app_id},
                    )
                    await sa.execute(
                        text(
                            "INSERT INTO placement_application_status_history "
                            "(id, tenant_id, application_id, from_status, to_status, "
                            "actor_user_id) "
                            "VALUES (:hid, :ta, :aid, :fst, :tst, :adm)"
                        ),
                        {
                            "hid": uuid.uuid4(),
                            "ta": world["tenant_a"],
                            "aid": app_id,
                            "fst": prev_st,
                            "tst": app_step,
                            "adm": world["admin"],
                        },
                    )
                await sa.execute(
                    text(
                        "INSERT INTO placement_offers "
                        "(id, tenant_id, offer_number, application_id, opportunity_id, "
                        "employer_id, student_id, offer_date, response_deadline, status, "
                        "created_by_user_id, updated_by_user_id) "
                        "VALUES (:ofid, :ta, :onu, :aid, :oid, :eid, :sid, current_date, "
                        "current_date + 7, 'pending_student_response', :adm, :adm)"
                    ),
                    {
                        "ofid": off_id,
                        "ta": world["tenant_a"],
                        "onu": f"PLO-R3-{idx}",
                        "aid": app_id,
                        "oid": opp_id,
                        "eid": emp_id,
                        "sid": sid,
                        "adm": world["admin"],
                    },
                )
                await sa.execute(
                    text(
                        "UPDATE placement_offers SET status = 'accepted', "
                        "student_response_at = now() WHERE id = :ofid"
                    ),
                    {"ofid": off_id},
                )
                await sa.execute(
                    text(
                        "INSERT INTO placement_outcomes "
                        "(id, tenant_id, outcome_number, offer_id, application_id, opportunity_id, "
                        "employer_id, student_id, department_id, program_id, outcome_category, "
                        "verification_status, verified_by_user_id, verified_at, "
                        "created_by_user_id, updated_by_user_id) "
                        "VALUES (:outid, :ta, :onum, :ofid, :aid, :oid, :eid, :sid, :did, :pid, "
                        "'full_time', :vst, :vuid, :vat, :adm, :adm)"
                    ),
                    {
                        "outid": out_id,
                        "ta": world["tenant_a"],
                        "onum": f"PLC-R3-{idx}",
                        "ofid": off_id,
                        "aid": app_id,
                        "oid": opp_id,
                        "eid": emp_id,
                        "sid": sid,
                        "did": did,
                        "pid": pid,
                        "vst": ver_status,
                        "vuid": world["admin"] if ver_status in ("verified", "revoked") else None,
                        "vat": now if ver_status in ("verified", "revoked") else None,
                        "adm": world["admin"],
                    },
                )
                if ver_status in ("verified", "revoked"):
                    await sa.execute(
                        text(
                            "INSERT INTO placement_audit_events "
                            "(id, tenant_id, entity_type, entity_id, action, actor_user_id) "
                            "VALUES (:aeid, :ta, 'outcome', :outid, :act, :adm)"
                        ),
                        {
                            "aeid": uuid.uuid4(),
                            "ta": world["tenant_a"],
                            "outid": out_id,
                            "act": f"outcome_{ver_status}",
                            "adm": world["admin"],
                        },
                    )

            # Seed Announcements across CS, ME, Institution-wide (draft -> published via trigger)
            for code, sc, did in (
                ("ANN-R3-CS", "department", world["dept_cs"]),
                ("ANN-R3-ME", "department", world["dept_me"]),
                ("ANN-R3-INST", "institution", None),
            ):
                aid = uuid.uuid4()
                await sa.execute(
                    text(
                        "INSERT INTO comms_announcements (id, tenant_id, announcement_code, "
                        "title, body, category, priority, audience_scope, department_id, status, "
                        "created_by_user_id, updated_by_user_id) "
                        "VALUES (:aid, :ta, :cd, :cd, 'Notice body', 'general', 'normal', "
                        ":sc, :did, 'draft', :adm, :adm)"
                    ),
                    {
                        "aid": aid,
                        "ta": world["tenant_a"],
                        "cd": code,
                        "sc": sc,
                        "did": did,
                        "adm": world["admin"],
                    },
                )
                await sa.execute(
                    text(
                        "UPDATE comms_announcements SET status = 'published', "
                        "published_at = now(), published_by_user_id = :adm, "
                        "updated_by_user_id = :adm WHERE id = :aid"
                    ),
                    {"aid": aid, "adm": world["admin"]},
                )

        async with (
            AsyncClient(transport=transport, base_url="http://test") as c_admin,
            AsyncClient(transport=transport, base_url="http://test") as c_reg,
            AsyncClient(transport=transport, base_url="http://test") as c_hod_cs,
            AsyncClient(transport=transport, base_url="http://test") as c_hod_me,
            AsyncClient(transport=transport, base_url="http://test") as c_plc,
            AsyncClient(transport=transport, base_url="http://test") as c_sup,
            AsyncClient(transport=transport, base_url="http://test") as c_hr,
            AsyncClient(transport=transport, base_url="http://test") as c_parent,
            AsyncClient(transport=transport, base_url="http://test") as c_mixed,
        ):
            h_admin = await _login(c_admin, "admin@alpha.edu", world["tenant_a"])
            h_reg = await _login(c_reg, "reg@alpha.edu", world["tenant_a"])
            await _login(c_hod_cs, "hod.cs@alpha.edu", world["tenant_a"])
            await _login(c_hod_me, "hod.me@alpha.edu", world["tenant_a"])
            await _login(c_plc, "placement@alpha.edu", world["tenant_a"])
            await _login(c_sup, "support@alpha.edu", world["tenant_a"])
            await _login(c_hr, "hr@alpha.edu", world["tenant_a"])
            await _login(c_parent, "parent@alpha.edu", world["tenant_a"])
            await _login(c_mixed, "mixed.wf@alpha.edu", world["tenant_a"])

            # Seed workflows across CS, ME, and Institution-wide via real workflow APIs
            wf_def_r = await c_admin.post(
                "/api/v1/comms-workflows/workflows/definitions",
                headers=h_admin,
                json={
                    "definition_key": "r3-wf-def",
                    "name": "R3 Analytics WF",
                    "target_domain": "general",
                    "require_maker_checker": True,
                    "sla_hours": 24,
                    "steps": [
                        {
                            "step_order": 1,
                            "step_key": "s1",
                            "name": "Registrar Review",
                            "assignment_type": "role",
                            "assigned_role_key": "registrar",
                        }
                    ],
                },
            )
            assert wf_def_r.status_code == 201, wf_def_r.text
            wf_def_id = wf_def_r.json()["id"]
            act_r = await c_admin.post(
                f"/api/v1/comms-workflows/workflows/definitions/{wf_def_id}/activate",
                headers=h_admin,
            )
            assert act_r.status_code == 200, act_r.text

            for did, outcome in (
                (str(world["dept_cs"]), "pending"),
                (str(world["dept_cs"]), "approve"),
                (str(world["dept_me"]), "escalate"),
                (None, "escalate"),
                (None, "approve"),
            ):
                inst_r = await c_admin.post(
                    "/api/v1/comms-workflows/workflows/instances",
                    headers=h_admin,
                    json={
                        "definition_key": "r3-wf-def",
                        "target_domain": "general",
                        "entity_type": "institutional_request",
                        "entity_id": str(uuid.uuid4()),
                        "department_id": did,
                        "title": f"R3 Analytics Case ({outcome})",
                    },
                )
                assert inst_r.status_code == 201, inst_r.text
                task_id = inst_r.json()["tasks"][0]["id"]
                if outcome == "approve":
                    ar = await c_reg.post(
                        f"/api/v1/comms-workflows/workflows/tasks/{task_id}/act",
                        headers=h_reg,
                        json={"action": "approve", "comment": "Approved in test"},
                    )
                    assert ar.status_code == 200, ar.text
                elif outcome == "escalate":
                    er = await c_reg.post(
                        f"/api/v1/comms-workflows/workflows/tasks/{task_id}/escalate",
                        headers=h_reg,
                        json={
                            "escalate_to_role_key": "university_admin",
                            "reason": "SLA escalated",
                        },
                    )
                    assert er.status_code == 200, er.text

            adm_res = await c_admin.get("/api/v1/comms-workflows/analytics/dashboard")
            cs_res = await c_hod_cs.get("/api/v1/comms-workflows/analytics/dashboard")
            me_res = await c_hod_me.get("/api/v1/comms-workflows/analytics/dashboard")
            plc_res = await c_plc.get("/api/v1/comms-workflows/analytics/dashboard")
            sup_res = await c_sup.get("/api/v1/comms-workflows/analytics/dashboard")
            mixed_res = await c_mixed.get("/api/v1/comms-workflows/analytics/dashboard")
            assert all(
                r.status_code == 200
                for r in (adm_res, cs_res, me_res, plc_res, sup_res, mixed_res)
            )

            # Domain permissions without analytics.* -> 403
            parent_res = await c_parent.get("/api/v1/comms-workflows/analytics/dashboard")
            assert parent_res.status_code == 403

            # Verify placement metric definition and verified outcome counts
            adm_body = adm_res.json()
            plc_def = next(
                m
                for m in adm_body["metric_definitions"]
                if m["key"] == "placement.verified_outcomes"
            )
            assert "verification_status = 'verified'" in plc_def["formula"]
            assert "verified_placed" not in plc_def["formula"]

            adm_s = {s["category"]: s for s in adm_body["sections"]}
            cs_s = {s["category"]: s for s in cs_res.json()["sections"]}
            me_s = {s["category"]: s for s in me_res.json()["sections"]}
            plc_s = {s["category"]: s for s in plc_res.json()["sections"]}
            sup_s = {s["category"]: s for s in sup_res.json()["sections"]}
            mixed_s = {s["category"]: s for s in mixed_res.json()["sections"]}

            # Verified placement counts: 3 total (1 CS, 2 ME);
            # pending_verification and revoked outcomes are excluded
            assert adm_s["placement"]["metrics"]["verified_outcomes"] == 3
            assert cs_s["placement"]["scope"] == "department"
            assert cs_s["placement"]["metrics"]["verified_outcomes"] == 1
            assert me_s["placement"]["scope"] == "department"
            assert me_s["placement"]["metrics"]["verified_outcomes"] == 2

            # Institution-wide admin sees all announcements (3) and workflows
            # (3 open: 1 CS, 1 ME, 1 NULL)
            assert adm_s["announcements"]["scope"] == "institution"
            assert adm_s["announcements"]["metrics"]["published_count"] == 3
            assert adm_s["workflows"]["scope"] == "institution"
            assert adm_s["workflows"]["metrics"]["pending_tasks"] == 3
            assert adm_s["workflows"]["metrics"]["escalated_tasks"] == 2
            assert adm_s["workflows"]["metrics"]["avg_turnaround_hours"] is not None

            # Department HOD CS / ME: strictly dept-filtered (institution-wide NULL excluded)
            assert cs_s["announcements"]["scope"] == "department"
            assert cs_s["announcements"]["metrics"]["published_count"] == 1
            assert cs_s["workflows"]["scope"] == "department"
            assert cs_s["workflows"]["metrics"]["pending_tasks"] == 1
            assert cs_s["workflows"]["metrics"]["escalated_tasks"] == 0
            assert me_s["announcements"]["metrics"]["published_count"] == 1
            assert me_s["workflows"]["metrics"]["pending_tasks"] == 1
            assert me_s["workflows"]["metrics"]["escalated_tasks"] == 1

            # Cross-department query strictly denied (403)
            cross_dept = await c_hod_cs.get(
                f"/api/v1/comms-workflows/analytics/dashboard?department_id={world['dept_me']}"
            )
            assert cross_dept.status_code == 403

            # Placement & Support staff: analytics.institution.view WITHOUT workflow.report.view
            assert plc_s["placement"]["available"] is True
            assert plc_s["placement"]["metrics"]["verified_outcomes"] == 3
            assert plc_s["announcements"]["available"] is True
            assert plc_s["workflows"]["available"] is False
            assert plc_s["workflows"]["scope"] == "unavailable"
            assert plc_s["workflows"]["metrics"] == {}
            assert sup_s["workflows"]["available"] is False
            assert sup_s["workflows"]["scope"] == "unavailable"
            assert sup_s["workflows"]["metrics"] == {}

            # Mixed-scope user (analytics.institution.view + workflow.report.view only at CS) ->
            # workflows strictly narrowed to CS department (no ME, no institution-wide)
            assert mixed_s["workflows"]["available"] is True
            assert mixed_s["workflows"]["scope"] == "department"
            assert mixed_s["workflows"]["metrics"]["pending_tasks"] == 1
            assert mixed_s["workflows"]["metrics"]["escalated_tasks"] == 0

            # Institution analytics WITHOUT comms.announcement.view via DB role_permissions
            hr_role_id = role_rows["hr_staff"]
            ann_perm_id = perm_rows["comms.announcement.view"]
            try:
                async with mig_db.unscoped_session() as sm:
                    await sm.execute(
                        text(
                            "DELETE FROM role_permissions "
                            "WHERE role_id = :rid AND permission_id = :pid"
                        ),
                        {"rid": hr_role_id, "pid": ann_perm_id},
                    )
                hr_no_ann = await c_hr.get("/api/v1/comms-workflows/analytics/dashboard")
                assert hr_no_ann.status_code == 200
                hr_s = {s["category"]: s for s in hr_no_ann.json()["sections"]}
                assert hr_s["hr"]["available"] is True
                assert hr_s["workflows"]["available"] is True
                assert hr_s["announcements"]["available"] is False
                assert hr_s["announcements"]["scope"] == "unavailable"
                assert hr_s["announcements"]["metrics"] == {}
            finally:
                async with mig_db.unscoped_session() as sm:
                    await sm.execute(
                        text(
                            "INSERT INTO role_permissions (role_id, permission_id) "
                            "VALUES (:rid, :pid) ON CONFLICT DO NOTHING"
                        ),
                        {"rid": hr_role_id, "pid": ann_perm_id},
                    )

            # Department analytics with mismatched domain permission -> unavailable in Postgres
            mismatched_ident = UserIdentity(
                user_id=world["hod_cs"],
                tenant_id=world["tenant_a"],
                email="mismatch@alpha.edu",
                roles=(
                    RoleBinding(
                        role=RoleKey.DEPARTMENT_HEAD,
                        scope_type=PermissionScope.DEPARTMENT,
                        scope_id=world["dept_cs"],
                    ),
                ),
                membership_status="active",
                permissions=frozenset(
                    p
                    for p in ROLE_PERMISSION_MATRIX[RoleKey.DEPARTMENT_HEAD]
                    if p not in {"comms.announcement.view", "workflow.report.view"}
                ),
            )
            svc = AnalyticsService(app_db)
            mismatch_dash = await svc.get_dashboard(
                tenant_context=ctx_a,
                identity=mismatched_ident,
                requested_department_id=world["dept_cs"],
            )
            mm_s = {s.category: s for s in mismatch_dash.sections}
            assert mm_s["announcements"].available is False
            assert mm_s["announcements"].scope == "unavailable"
            assert mm_s["announcements"].metrics == {}
            assert mm_s["workflows"].available is False
            assert mm_s["workflows"].scope == "unavailable"
            assert mm_s["workflows"].metrics == {}
