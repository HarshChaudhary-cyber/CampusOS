import asyncio
import os
import subprocess
import sys
import uuid
from datetime import UTC, datetime
from decimal import Decimal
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

pytestmark = pytest.mark.postgres

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_SECRET = "campusos-finance-postgres-security-secret-2026"

FINANCE_TABLES = (
    "finance_policies",
    "finance_counters",
    "fee_categories",
    "fee_structures",
    "student_fee_assignments",
    "fee_invoices",
    "fee_invoice_items",
    "fee_invoice_adjustments",
    "fee_payments",
    "fee_payment_allocations",
    "fee_receipts",
    "finance_audit_events",
)


def _require_live_postgres_settings() -> tuple[str, str]:
    runtime_url = os.getenv("TEST_DATABASE_URL", "").strip()
    migration_url = os.getenv("TEST_MIGRATION_DATABASE_URL", "").strip()
    if not runtime_url or not migration_url:
        pytest.fail(
            "BLOCKED: TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL must be set for "
            "live PostgreSQL finance security tests."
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


async def test_finance_rls_invariants_maker_checker_concurrency_and_migrations() -> None:
    """
    Comprehensive live PostgreSQL 16 verification for CAMPUSOS-016 Finance & Fees:
    - RLS & FORCE ROW LEVEL SECURITY + fail-closed missing tenant context + cross-tenant block
    - Least-privilege grants (no DELETE on history/audit tables) + append-only triggers
    - Composite FKs rejecting cross-tenant/cross-student/cross-currency links
    - Fee structure active GiST overlap exclusion + post-edit assignment/invoice snapshot isolation
    - Individual & Bulk assignments with dry-run explainability & atomic duplicate rejection
    - Concurrent invoice numbering & concurrent receipt numbering (zero collisions)
    - Issued invoice & adjustment immutability + direct-SQL bypass rejection
    - Pending payment isolation + maker-checker self-verification block (API & SQL trigger)
    - Policy override toggle for self-verification + duplicate external reference rejection
    - Partial payment, overpayment tracking + refund, and concurrent double-payment race
    - Payment reversal restoring exact invoice balance & marking receipt reversed
    - Student self-service isolation (`finance.self.view` only sees own non-draft records)
    - Currency mismatch rejection & per-currency multi-currency totals isolation
    - Migration 0019 -> 0018 -> 0019 roundtrip with existing academic/SIS/exam data intact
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

    truncate_all_sql = (
        "TRUNCATE TABLE finance_audit_events, fee_receipts, fee_payment_allocations, "
        "fee_payments, fee_invoice_adjustments, fee_invoice_items, fee_invoices, "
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

    try:
        await verify_disposable_connection_pair(mig_db, app_db)
        _run_alembic(migration_url, "upgrade", "head")

        async with mig_db.unscoped_session() as s:
            await s.execute(text(truncate_all_sql))

            # 1. Verify RLS, FORCE RLS, and least-privilege grants
            rls_rows = (
                await s.execute(
                    text(
                        "SELECT relname, relrowsecurity, relforcerowsecurity "
                        "FROM pg_class WHERE relname = ANY(:tbls)"
                    ),
                    {"tbls": list(FINANCE_TABLES)},
                )
            ).all()
            assert len(rls_rows) == len(FINANCE_TABLES)
            for relname, rls_on, rls_force in rls_rows:
                assert rls_on and rls_force, f"RLS not forced on {relname}"

            del_grants = (
                (
                    await s.execute(
                        text(
                            "SELECT table_name FROM information_schema.role_table_grants "
                            "WHERE grantee = 'campusos_app' AND privilege_type = 'DELETE' "
                            "AND table_name = ANY(:tbls)"
                        ),
                        {"tbls": list(FINANCE_TABLES)},
                    )
                )
                .scalars()
                .all()
            )
            # Only fee_invoice_items grants DELETE (trigger-guarded to draft-only)
            assert set(del_grants) == {"fee_invoice_items"}

            upd_audit_grants = (
                (
                    await s.execute(
                        text(
                            "SELECT table_name FROM information_schema.role_table_grants "
                            "WHERE grantee = 'campusos_app' AND privilege_type = 'UPDATE' "
                            "AND table_name IN ('finance_audit_events', 'fee_invoice_adjustments')"
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert list(upd_audit_grants) == []

            role_rows = (await s.execute(text("SELECT key, id FROM roles"))).all()
            roles = {str(k): v for k, v in role_rows}

            tenant_a = uuid.uuid4()
            tenant_b = uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'Finance Alpha Univ', 'fin-alpha', 'IN', 'active'), "
                    "(:tb, 'Finance Beta Univ', 'fin-beta', 'IN', 'active')"
                ),
                {"ta": tenant_a, "tb": tenant_b},
            )

            admin_id = uuid.uuid4()
            fin1_id = uuid.uuid4()
            fin2_id = uuid.uuid4()
            reg_id = uuid.uuid4()
            fac_id = uuid.uuid4()
            stu1_u_id = uuid.uuid4()
            stu2_u_id = uuid.uuid4()
            beta_fin_id = uuid.uuid4()
            for uid, em, fn in (
                (admin_id, "admin@alpha.edu", "University Admin Alpha"),
                (fin1_id, "fin1@alpha.edu", "Finance Officer 1"),
                (fin2_id, "fin2@alpha.edu", "Finance Manager 2"),
                (reg_id, "reg@alpha.edu", "Registrar Alpha"),
                (fac_id, "fac@alpha.edu", "Faculty Alpha"),
                (stu1_u_id, "stu1@alpha.edu", "Student One"),
                (stu2_u_id, "stu2@alpha.edu", "Student Two"),
                (beta_fin_id, "fin@beta.edu", "Finance Beta"),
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
        prog_me = uuid.uuid4()
        stu1_id = uuid.uuid4()
        stu2_id = uuid.uuid4()
        stu_withdrawn_id = uuid.uuid4()
        mems: dict[str, UUID] = {}

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="fin-alpha", source="test")
        ) as s:
            await s.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:dcs, :ta, 'CS', 'Computer Science', 'active'), "
                    "(:dme, :ta, 'ME', 'Mechanical Eng', 'active')"
                ),
                {"dcs": dept_cs, "dme": dept_me, "ta": tenant_a},
            )
            for tag, uid, rk, stype, scid in (
                ("admin", admin_id, "university_admin", "INSTITUTION", None),
                ("fin1", fin1_id, "finance_staff", "INSTITUTION", None),
                ("fin2", fin2_id, "finance_staff", "INSTITUTION", None),
                ("reg", reg_id, "registrar", "INSTITUTION", None),
                ("fac", fac_id, "faculty", "DEPARTMENT", dept_cs),
                ("stu1", stu1_u_id, "student", "SELF", stu1_u_id),
                ("stu2", stu2_u_id, "student", "SELF", stu2_u_id),
            ):
                mid = uuid.uuid4()
                mems[tag] = mid
                await s.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :ta, :uid, 'active', :now, :now)"
                    ),
                    {"mid": mid, "ta": tenant_a, "uid": uid, "now": now},
                )
                await s.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:rid, :ta, :mid, :role_id, :stype, :scid)"
                    ),
                    {
                        "rid": uuid.uuid4(),
                        "ta": tenant_a,
                        "mid": mid,
                        "role_id": roles[rk],
                        "stype": stype,
                        "scid": scid,
                    },
                )

            await s.execute(
                text(
                    "INSERT INTO academic_years "
                    "(id, tenant_id, name, code, start_date, end_date, status) VALUES "
                    "(:yid, :ta, 'AY 2026-27', 'AY26', '2026-07-01', '2027-06-30', 'active')"
                ),
                {"yid": year_a, "ta": tenant_a},
            )
            await s.execute(
                text(
                    "INSERT INTO academic_terms "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                    "status) VALUES "
                    "(:tid, :ta, :yid, 'Fall 2026', 'F26', '2026-08-01', '2026-12-31', 'active')"
                ),
                {"tid": term_a, "ta": tenant_a, "yid": year_a},
            )
            await s.execute(
                text(
                    "INSERT INTO programs "
                    "(id, tenant_id, department_id, name, code, degree_type, "
                    "duration_semesters, status) VALUES "
                    "(:pcs, :ta, :dcs, 'B.Tech CS', 'BTCS', 'undergraduate', 8, 'active'), "
                    "(:pme, :ta, :dme, 'B.Tech ME', 'BTME', 'undergraduate', 8, 'active')"
                ),
                {"pcs": prog_cs, "pme": prog_me, "ta": tenant_a, "dcs": dept_cs, "dme": dept_me},
            )
            adm_cyc = uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO admission_cycles "
                    "(id, tenant_id, academic_year_id, name, code, start_date, end_date, "
                    "application_open_date, application_close_date, status, form_schema, "
                    "application_seq) VALUES "
                    "(:cy, :ta, :yid, 'Adm 26', 'ADM26', '2026-01-01', '2026-07-31', "
                    "'2026-01-01', '2026-07-31', 'closed', '{\"fields\": []}'::jsonb, 3)"
                ),
                {"cy": adm_cyc, "ta": tenant_a, "yid": year_a},
            )
            await s.execute(
                text(
                    "INSERT INTO admission_cycle_programs "
                    "(id, tenant_id, cycle_id, program_id, intake_capacity) VALUES "
                    "(:id1, :ta, :cy, :pcs, 100), (:id2, :ta, :cy, :pme, 100)"
                ),
                {
                    "id1": uuid.uuid4(),
                    "id2": uuid.uuid4(),
                    "ta": tenant_a,
                    "cy": adm_cyc,
                    "pcs": prog_cs,
                    "pme": prog_me,
                },
            )
            for sid, suid, snum, fn, em, pid, sstatus in (
                (
                    stu1_id,
                    stu1_u_id,
                    "STU-2026-000001",
                    "Student One",
                    "s1@a.edu",
                    prog_cs,
                    "enrolled",
                ),
                (
                    stu2_id,
                    stu2_u_id,
                    "STU-2026-000002",
                    "Student Two",
                    "s2@a.edu",
                    prog_me,
                    "enrolled",
                ),
                (
                    stu_withdrawn_id,
                    None,
                    "STU-2026-000003",
                    "Student Withdrawn",
                    "s3@a.edu",
                    prog_cs,
                    "withdrawn",
                ),
            ):
                ap = uuid.uuid4()
                aid = uuid.uuid4()
                did = dept_cs if pid == prog_cs else dept_me
                await s.execute(
                    text(
                        "INSERT INTO applicants "
                        "(id, tenant_id, full_name, normalized_email, status) "
                        "VALUES (:ap, :ta, :fn, :em, 'active')"
                    ),
                    {"ap": ap, "ta": tenant_a, "fn": fn, "em": em},
                )
                await s.execute(
                    text(
                        "INSERT INTO applications "
                        "(id, tenant_id, cycle_id, applicant_id, program_id, application_number, "
                        "status, submitted_data) VALUES "
                        "(:aid, :ta, :cy, :ap, :pid, :num, 'approved', '{}'::jsonb)"
                    ),
                    {"aid": aid, "ta": tenant_a, "cy": adm_cyc, "ap": ap, "pid": pid, "num": snum},
                )
                await s.execute(
                    text(
                        "INSERT INTO students "
                        "(id, tenant_id, student_number, admission_application_id, applicant_id, "
                        "user_id, status, enrolled_at) VALUES "
                        "(:sid, :ta, :snum, :aid, :ap, :uid, :st, :now)"
                    ),
                    {
                        "sid": sid,
                        "ta": tenant_a,
                        "snum": snum,
                        "aid": aid,
                        "ap": ap,
                        "uid": suid,
                        "st": sstatus,
                        "now": now,
                    },
                )
                await s.execute(
                    text(
                        "INSERT INTO student_academic_associations "
                        "(id, tenant_id, student_id, department_id, program_id, academic_year_id, "
                        "academic_term_id, cohort_label, academic_status, is_primary, "
                        "effective_from) VALUES "
                        "(:asid, :ta, :sid, :did, :pid, :yid, :tid, '2026-B1', 'active', true, "
                        "'2026-08-01')"
                    ),
                    {
                        "asid": uuid.uuid4(),
                        "ta": tenant_a,
                        "sid": sid,
                        "did": did,
                        "pid": pid,
                        "yid": year_a,
                        "tid": term_a,
                    },
                )

        # Beta tenant membership
        beta_fin_mem = uuid.uuid4()
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_b, tenant_slug="fin-beta", source="test")
        ) as s_b:
            await s_b.execute(
                text(
                    "INSERT INTO institutional_memberships "
                    "(id, tenant_id, user_id, status, starts_at, approved_at) "
                    "VALUES (:mid, :tb, :uid, 'active', :now, :now)"
                ),
                {"mid": beta_fin_mem, "tb": tenant_b, "uid": beta_fin_id, "now": now},
            )
            await s_b.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                    "VALUES (:rid, :tb, :mid, :role_id, 'INSTITUTION', NULL)"
                ),
                {
                    "rid": uuid.uuid4(),
                    "tb": tenant_b,
                    "mid": beta_fin_mem,
                    "role_id": roles["finance_staff"],
                },
            )

        for tok, csrf, uid, tid, mid in (
            ("t-admin", "c-admin", admin_id, tenant_a, mems["admin"]),
            ("t-fin1", "c-fin1", fin1_id, tenant_a, mems["fin1"]),
            ("t-fin2", "c-fin2", fin2_id, tenant_a, mems["fin2"]),
            ("t-reg", "c-reg", reg_id, tenant_a, mems["reg"]),
            ("t-fac", "c-fac", fac_id, tenant_a, mems["fac"]),
            ("t-stu1", "c-stu1", stu1_u_id, tenant_a, mems["stu1"]),
            ("t-stu2", "c-stu2", stu2_u_id, tenant_a, mems["stu2"]),
            ("t-beta", "c-beta", beta_fin_id, tenant_b, beta_fin_mem),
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
            _auth_client(app, session_token="t-admin", csrf_token="c-admin") as admin_c,
            _auth_client(app, session_token="t-fin1", csrf_token="c-fin1") as fin1_c,
            _auth_client(app, session_token="t-fin2", csrf_token="c-fin2") as fin2_c,
            _auth_client(app, session_token="t-reg", csrf_token="c-reg") as reg_c,
            _auth_client(app, session_token="t-fac", csrf_token="c-fac") as fac_c,
            _auth_client(app, session_token="t-stu1", csrf_token="c-stu1") as stu1_c,
            _auth_client(app, session_token="t-stu2", csrf_token="c-stu2") as stu2_c,
            _auth_client(app, session_token="t-beta", csrf_token="c-beta") as beta_c,
        ):
            # 2. RBAC checks: Faculty blocked (403); Registrar read-only (200 GET / 403 POST)
            assert (await fac_c.get("/api/v1/finance/categories")).status_code == 403
            assert (await reg_c.get("/api/v1/finance/categories")).status_code == 200
            assert (
                await reg_c.post(
                    "/api/v1/finance/categories",
                    json={"code": "X", "name": "Registrar Forbidden"},
                )
            ).status_code == 403

            # Policy authorization: only University Admin may update FinancePolicy
            default_pol = await fin1_c.get("/api/v1/finance/policy")
            assert default_pol.status_code == 200
            assert default_pol.json()["allow_self_payment_verification"] is False
            for unauthorized_client in (fin1_c, reg_c, fac_c, stu1_c):
                denied_pol = await unauthorized_client.put(
                    "/api/v1/finance/policy",
                    json={
                        "default_currency": "INR",
                        "allow_self_payment_verification": True,
                    },
                )
                assert denied_pol.status_code == 403

            # Missing CSRF on University Admin policy update must fail with 403
            no_csrf_pol = await admin_c.put(
                "/api/v1/finance/policy",
                headers={"X-CSRF-Token": ""},
                json={"default_currency": "INR", "allow_self_payment_verification": True},
            )
            assert no_csrf_pol.status_code == 403

            # University Admin updates default policy (enables then immediately disables back
            # so maker-checker remains enforced by default; audit events captured).
            adm_on = await admin_c.put(
                "/api/v1/finance/policy",
                json={"default_currency": "INR", "allow_self_payment_verification": True},
            )
            assert adm_on.status_code == 200
            assert adm_on.json()["allow_self_payment_verification"] is True
            adm_off = await admin_c.put(
                "/api/v1/finance/policy",
                json={"default_currency": "INR", "allow_self_payment_verification": False},
            )
            assert adm_off.status_code == 200
            assert adm_off.json()["allow_self_payment_verification"] is False
            pol_audits = (
                await fin1_c.get("/api/v1/finance/audit-events", params={"entity_type": "policy"})
            ).json()
            assert pol_audits["total"] >= 2

            # 3. Create categories + Fee Structure + GiST active overlap prevention
            cat_tuition = (
                await fin1_c.post(
                    "/api/v1/finance/categories",
                    json={"code": "TUITION", "name": "Tuition Fee", "is_mandatory_default": True},
                )
            ).json()
            cat_lab = (
                await fin1_c.post(
                    "/api/v1/finance/categories",
                    json={"code": "LAB", "name": "Laboratory Fee", "is_mandatory_default": False},
                )
            ).json()

            fs_cs = (
                await fin1_c.post(
                    "/api/v1/finance/fee-structures",
                    json={
                        "fee_category_id": cat_tuition["id"],
                        "academic_year_id": str(year_a),
                        "academic_term_id": str(term_a),
                        "program_id": str(prog_cs),
                        "name": "CS Fall Tuition 2026",
                        "currency": "INR",
                        "amount": "50000.00",
                        "effective_from": "2026-08-01",
                        "effective_to": "2026-12-31",
                        "is_mandatory": True,
                        "activate": True,
                    },
                )
            ).json()

            # Overlapping active structure rejected by PostgreSQL GiST exclusion constraint -> 409
            ov_resp = await fin1_c.post(
                "/api/v1/finance/fee-structures",
                json={
                    "fee_category_id": cat_tuition["id"],
                    "academic_year_id": str(year_a),
                    "academic_term_id": str(term_a),
                    "program_id": str(prog_cs),
                    "name": "Duplicate Overlapping CS Tuition",
                    "currency": "INR",
                    "amount": "55000.00",
                    "effective_from": "2026-09-01",
                    "effective_to": "2026-11-30",
                    "activate": True,
                },
            )
            assert ov_resp.status_code == 409
            assert ov_resp.json()["code"] == "FINANCE_STRUCTURE_OVERLAP"

            # Multi-currency structure (USD) for currency isolation check
            fs_usd = (
                await fin1_c.post(
                    "/api/v1/finance/fee-structures",
                    json={
                        "fee_category_id": cat_lab["id"],
                        "academic_year_id": str(year_a),
                        "name": "International Lab Deposit",
                        "currency": "USD",
                        "amount": "200.00",
                        "effective_from": "2026-08-01",
                        "effective_to": "2026-12-31",
                        "is_mandatory": False,
                        "activate": True,
                    },
                )
            ).json()

            # 4. Bulk Assignment dry-run + explainable exclusions + atomic execute
            dry = await fin1_c.post(
                "/api/v1/finance/assignments/bulk",
                json={
                    "fee_structure_id": fs_cs["id"],
                    "student_ids": [str(stu1_id), str(stu2_id), str(stu_withdrawn_id)],
                    "due_date": "2026-09-15",
                    "dry_run": True,
                },
            )
            assert dry.status_code == 200
            assert dry.json()["assigned_count"] == 1
            assert dry.json()["excluded_count"] == 2
            excl_reasons = {e["student_id"]: e["reason"] for e in dry.json()["excluded"]}
            assert "program" in excl_reasons[str(stu2_id)].lower()
            assert "withdrawn" in excl_reasons[str(stu_withdrawn_id)].lower()

            bulk_exec = await fin1_c.post(
                "/api/v1/finance/assignments/bulk",
                json={
                    "fee_structure_id": fs_cs["id"],
                    "student_ids": [str(stu1_id), str(stu2_id), str(stu_withdrawn_id)],
                    "due_date": "2026-09-15",
                    "dry_run": False,
                },
            )
            assert bulk_exec.status_code == 200
            assert bulk_exec.json()["assigned_count"] == 1
            assign_cs_id = bulk_exec.json()["assigned"][0]["id"]

            # Duplicate assignment rejected (409)
            dup_asg = await fin1_c.post(
                "/api/v1/finance/assignments",
                json={"student_id": str(stu1_id), "fee_structure_id": fs_cs["id"]},
            )
            assert dup_asg.status_code == 409

            # Editing fee structure amount does NOT change assigned snapshot
            await fin1_c.patch(
                f"/api/v1/finance/fee-structures/{fs_cs['id']}",
                json={"amount": "60000.00"},
            )
            asg_list = (
                await fin1_c.get("/api/v1/finance/assignments", params={"student_id": str(stu1_id)})
            ).json()
            assert Decimal(asg_list["items"][0]["amount_snapshot"]) == Decimal("50000.00")

            # Currency mismatch when combining INR assignment into USD invoice -> 422
            bad_curr_inv = await fin1_c.post(
                "/api/v1/finance/invoices",
                json={
                    "student_id": str(stu1_id),
                    "due_date": "2026-09-30",
                    "currency": "USD",
                    "assignment_ids": [assign_cs_id],
                },
            )
            assert bad_curr_inv.status_code == 422

            # 5. Issue invoice #1 (from assignment = INR 50000.00) & verify immutability
            inv1_draft = (
                await fin1_c.post(
                    "/api/v1/finance/invoices",
                    json={
                        "student_id": str(stu1_id),
                        "due_date": "2026-09-30",
                        "currency": "INR",
                        "assignment_ids": [assign_cs_id],
                        "issue_immediately": False,
                    },
                )
            ).json()
            assert inv1_draft["status"] == "draft"
            assert inv1_draft["invoice_number"] is None

            inv1 = (
                await fin1_c.post(
                    f"/api/v1/finance/invoices/{inv1_draft['id']}/issue",
                    json={"issue_date": "2026-09-01"},
                )
            ).json()
            assert inv1["status"] == "issued"
            assert inv1["invoice_number"].startswith("INV-2026-")
            assert Decimal(inv1["total_amount"]) == Decimal("50000.00")

            # Direct SQL attempts via campusos_app to tamper issued invoice / line items -> REJECTED
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="fin-alpha", source="test")
            ) as s_sql:
                with pytest.raises(DBAPIError, match="FINANCE_INVOICE_ISSUED_IMMUTABLE"):
                    await s_sql.execute(
                        text(
                            "UPDATE fee_invoice_items SET unit_amount = 1000, line_total = 1000 "
                            "WHERE invoice_id = :iid"
                        ),
                        {"iid": inv1["id"]},
                    )
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="fin-alpha", source="test")
            ) as s_sql2:
                with pytest.raises(DBAPIError, match="FINANCE_INVOICE_PAID_MISMATCH"):
                    await s_sql2.execute(
                        text(
                            "UPDATE fee_invoices SET paid_amount = 50000, "
                            "outstanding_amount = 0 WHERE id = :iid"
                        ),
                        {"iid": inv1["id"]},
                    )

            # Reasoned adjustment (-5000.00 scholarship waiver -> total 45000.00)
            inv1_adj = (
                await fin1_c.post(
                    f"/api/v1/finance/invoices/{inv1['id']}/adjust",
                    json={
                        "adjustment_type": "waiver",
                        "amount": "-5000.00",
                        "reason": "Merit scholarship tier-1 partial tuition waiver",
                    },
                )
            ).json()
            assert Decimal(inv1_adj["total_amount"]) == Decimal("45000.00")
            assert Decimal(inv1_adj["outstanding_amount"]) == Decimal("45000.00")

            # 6. Payment recording + unverified isolation + maker-checker + partial + receipt
            pay1 = (
                await fin1_c.post(
                    "/api/v1/finance/payments",
                    json={
                        "student_id": str(stu1_id),
                        "currency": "INR",
                        "amount": "20000.00",
                        "payment_date": "2026-09-05",
                        "payment_method": "bank_transfer",
                        "external_reference": "UTR-ALPHA-1001",
                        "target_invoice_id": inv1["id"],
                    },
                )
            ).json()
            assert pay1["status"] == "pending_verification"

            # Unverified payment MUST NOT reduce invoice balance
            inv1_check = (await fin1_c.get(f"/api/v1/finance/invoices/{inv1['id']}")).json()
            assert Decimal(inv1_check["outstanding_amount"]) == Decimal("45000.00")

            # Duplicate active/pending external reference rejected (409)
            dup_pay = await fin1_c.post(
                "/api/v1/finance/payments",
                json={
                    "student_id": str(stu1_id),
                    "currency": "INR",
                    "amount": "1000.00",
                    "payment_date": "2026-09-06",
                    "payment_method": "bank_transfer",
                    "external_reference": "utr-alpha-1001",
                },
            )
            assert dup_pay.status_code == 409
            assert dup_pay.json()["code"] == "FINANCE_DUPLICATE_PAYMENT_REFERENCE"

            # Maker-checker: fin1_c cannot verify their own recorded payment (403)
            self_ver = await fin1_c.post(
                f"/api/v1/finance/payments/{pay1['id']}/verify",
                json={"auto_allocate": True},
            )
            assert self_ver.status_code == 403
            assert self_ver.json()["code"] == "FINANCE_SELF_VERIFICATION_FORBIDDEN"

            # Maker-checker also enforced directly at PostgreSQL trigger level!
            with pytest.raises(DBAPIError, match="FINANCE_SELF_VERIFICATION_FORBIDDEN"):
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="fin-alpha", source="test")
                ) as s_trig:
                    await s_trig.execute(
                        text(
                            "UPDATE fee_payments SET status = 'verified', "
                            "verified_by_user_id = :u, verified_at = now() "
                            "WHERE id = :pid"
                        ),
                        {"u": fin1_id, "pid": pay1["id"]},
                    )

            # Distinct checker fin2_c verifies payment 1 -> partially_paid + receipt
            pay1_ver = (
                await fin2_c.post(
                    f"/api/v1/finance/payments/{pay1['id']}/verify",
                    json={
                        "verification_note": "Confirmed on bank statement",
                        "auto_allocate": True,
                    },
                )
            ).json()
            assert pay1_ver["status"] == "verified"
            assert Decimal(pay1_ver["allocated_amount"]) == Decimal("20000.00")
            assert pay1_ver["receipt"]["receipt_number"].startswith(
                f"RCPT-{datetime.now(UTC).year}-"
            )

            inv1_after_p1 = (await fin1_c.get(f"/api/v1/finance/invoices/{inv1['id']}")).json()
            assert inv1_after_p1["status"] == "partially_paid"
            assert Decimal(inv1_after_p1["paid_amount"]) == Decimal("20000.00")
            assert Decimal(inv1_after_p1["outstanding_amount"]) == Decimal("25000.00")

            # Cannot cancel invoice with active verified payments (409)
            bad_cancel = await fin1_c.post(
                f"/api/v1/finance/invoices/{inv1['id']}/cancel",
                json={"reason": "Attempt cancel while paid"},
            )
            assert bad_cancel.status_code == 409

            # 7. Overpayment (30000 on 25000 remaining -> allocates 25000, leaves 5000 credit)
            pay2 = (
                await fin1_c.post(
                    "/api/v1/finance/payments",
                    json={
                        "student_id": str(stu1_id),
                        "currency": "INR",
                        "amount": "30000.00",
                        "payment_date": "2026-09-07",
                        "payment_method": "upi_external",
                        "external_reference": "UPI-2026-9991",
                        "target_invoice_id": inv1["id"],
                    },
                )
            ).json()
            pay2_ver = (
                await fin2_c.post(
                    f"/api/v1/finance/payments/{pay2['id']}/verify",
                    json={"auto_allocate": True},
                )
            ).json()
            assert Decimal(pay2_ver["allocated_amount"]) == Decimal("25000.00")
            assert Decimal(pay2_ver["unallocated_amount"]) == Decimal("5000.00")

            inv1_paid = (await fin1_c.get(f"/api/v1/finance/invoices/{inv1['id']}")).json()
            assert inv1_paid["status"] == "paid"
            assert Decimal(inv1_paid["outstanding_amount"]) == Decimal("0.00")

            # Refund the 5000.00 overpayment credit
            pay2_ref = (
                await fin2_c.post(
                    f"/api/v1/finance/payments/{pay2['id']}/refund-overpayment",
                    json={"amount": "5000.00", "reason": "Refund excess payment to student"},
                )
            ).json()
            assert Decimal(pay2_ref["refunded_amount"]) == Decimal("5000.00")
            assert Decimal(pay2_ref["unallocated_amount"]) == Decimal("0.00")

            # 8. Student self-service view + Student 2 isolation
            # Create an unissued draft invoice + issued USD invoice for stu1 to verify draft hiding
            # and per-currency statement isolation
            usd_asg = (
                await fin1_c.post(
                    "/api/v1/finance/assignments",
                    json={"student_id": str(stu1_id), "fee_structure_id": fs_usd["id"]},
                )
            ).json()
            await fin1_c.post(
                "/api/v1/finance/invoices",
                json={
                    "student_id": str(stu1_id),
                    "due_date": "2026-10-15",
                    "currency": "USD",
                    "assignment_ids": [usd_asg["id"]],
                    "issue_immediately": False,  # Draft: MUST stay hidden from /my/statement
                },
            )
            my_stmt = (await stu1_c.get("/api/v1/finance/my/statement")).json()
            assert my_stmt["student_id"] == str(stu1_id)
            assert all(inv["status"] != "draft" for inv in my_stmt["invoices"])
            assert len(my_stmt["receipts"]) == 2
            # Student 1 cannot read Student 2's institutional statement (403)
            assert (
                await stu1_c.get(f"/api/v1/finance/students/{stu2_id}/statement")
            ).status_code == 403
            # Student 2 self-statement does NOT contain Student 1's records
            stu2_stmt = (await stu2_c.get("/api/v1/finance/my/statement")).json()
            assert stu2_stmt["student_id"] == str(stu2_id)
            assert len(stu2_stmt["invoices"]) == 0

            # 9. Reverse Payment 2 -> invoice restores to partially_paid & receipt reversed
            pay2_rev = (
                await fin2_c.post(
                    f"/api/v1/finance/payments/{pay2['id']}/reverse",
                    json={"reason": "Bank settlement bounced after manual entry"},
                )
            ).json()
            assert pay2_rev["status"] == "reversed"
            assert pay2_rev["receipt"]["status"] == "reversed"
            inv1_after_rev = (await fin1_c.get(f"/api/v1/finance/invoices/{inv1['id']}")).json()
            assert inv1_after_rev["status"] == "partially_paid"
            assert Decimal(inv1_after_rev["paid_amount"]) == Decimal("20000.00")
            assert Decimal(inv1_after_rev["outstanding_amount"]) == Decimal("25000.00")

            # 10. Concurrency tests:
            # (a) Concurrent invoice issuance (5 invoices issued via asyncio.gather)
            draft_ids: list[str] = []
            for idx in range(5):
                d_inv = (
                    await fin1_c.post(
                        "/api/v1/finance/invoices",
                        json={
                            "student_id": str(stu2_id),
                            "due_date": "2026-10-30",
                            "currency": "INR",
                            "items": [
                                {
                                    "fee_category_id": cat_lab["id"],
                                    "description": f"Concurrent Lab Fee #{idx}",
                                    "quantity": 1,
                                    "unit_amount": "1000.00",
                                }
                            ],
                            "issue_immediately": False,
                        },
                    )
                ).json()
                draft_ids.append(d_inv["id"])

            issued_race = await asyncio.gather(
                *[
                    fin1_c.post(
                        f"/api/v1/finance/invoices/{iid}/issue",
                        json={"issue_date": "2026-09-10"},
                    )
                    for iid in draft_ids
                ]
            )
            assert all(r.status_code == 200 for r in issued_race)
            inv_nums = [r.json()["invoice_number"] for r in issued_race]
            assert len(set(inv_nums)) == 5

            # (b) Concurrent allocations against the SAME invoice (race on first concurrent invoice)
            target_race_inv = issued_race[0].json()  # INR 1000.00
            race_pays = [
                (
                    await fin1_c.post(
                        "/api/v1/finance/payments",
                        json={
                            "student_id": str(stu2_id),
                            "currency": "INR",
                            "amount": "1000.00",
                            "payment_date": "2026-09-11",
                            "payment_method": "cash",
                            "target_invoice_id": target_race_inv["id"],
                        },
                    )
                ).json()
                for _ in range(2)
            ]
            # Explicit allocation of 1000.00 by concurrent verifiers against 1000.00 invoice:
            # EXACTLY ONE succeeds (200), second fails (409 FINANCE_ALLOCATION_EXCEEDS_INVOICE)
            ver_race = await asyncio.gather(
                fin2_c.post(
                    f"/api/v1/finance/payments/{race_pays[0]['id']}/verify",
                    json={
                        "allocations": [{"invoice_id": target_race_inv["id"], "amount": "1000.00"}]
                    },
                ),
                fin2_c.post(
                    f"/api/v1/finance/payments/{race_pays[1]['id']}/verify",
                    json={
                        "allocations": [{"invoice_id": target_race_inv["id"], "amount": "1000.00"}]
                    },
                ),
            )
            assert sorted(r.status_code for r in ver_race) == [200, 409]
            after_race = (
                await fin1_c.get(f"/api/v1/finance/invoices/{target_race_inv['id']}")
            ).json()
            assert Decimal(after_race["paid_amount"]) == Decimal("1000.00")
            assert Decimal(after_race["outstanding_amount"]) == Decimal("0.00")

            # (c) Concurrent receipt numbering on distinct invoices -> unique RCPT numbers
            rcpt_pays = [
                (
                    await fin1_c.post(
                        "/api/v1/finance/payments",
                        json={
                            "student_id": str(stu2_id),
                            "currency": "INR",
                            "amount": "1000.00",
                            "payment_date": "2026-09-12",
                            "payment_method": "cash",
                            "target_invoice_id": issued_race[idx + 1].json()["id"],
                        },
                    )
                ).json()
                for idx in range(3)
            ]
            rcpt_race = await asyncio.gather(
                *[
                    fin2_c.post(
                        f"/api/v1/finance/payments/{rp['id']}/verify",
                        json={"auto_allocate": True},
                    )
                    for rp in rcpt_pays
                ]
            )
            assert all(r.status_code == 200 for r in rcpt_race)
            rcpt_nums = [r.json()["receipt"]["receipt_number"] for r in rcpt_race]
            assert len(set(rcpt_nums)) == 3

            # 11. Cancelled invoice preserves payment history (cancel inv #5 with pending pay)
            unpaid_inv = issued_race[4].json()
            pend_on_unpaid = (
                await fin1_c.post(
                    "/api/v1/finance/payments",
                    json={
                        "student_id": str(stu2_id),
                        "currency": "INR",
                        "amount": "500.00",
                        "payment_date": "2026-09-13",
                        "payment_method": "cash",
                        "target_invoice_id": unpaid_inv["id"],
                    },
                )
            ).json()
            can_res = await fin1_c.post(
                f"/api/v1/finance/invoices/{unpaid_inv['id']}/cancel",
                json={"reason": "Student shifted lab section cleanly"},
            )
            assert can_res.status_code == 200
            assert can_res.json()["status"] == "cancelled"
            # Recorded payment still preserved cleanly!
            pays_stu2 = (
                await fin1_c.get("/api/v1/finance/payments", params={"student_id": str(stu2_id)})
            ).json()
            assert any(p["id"] == pend_on_unpaid["id"] for p in pays_stu2["items"])

            # 12. Tenant B cross-tenant isolation
            assert (await beta_c.get("/api/v1/finance/categories")).json()["total"] == 0
            assert (await beta_c.get(f"/api/v1/finance/invoices/{inv1['id']}")).status_code == 404
            assert (
                await beta_c.get(f"/api/v1/finance/students/{stu1_id}/statement")
            ).status_code == 404

            # Missing tenant context fails closed (0 rows) & composite FK cross-tenant rejected
            async with app_db.unscoped_session() as s_unscoped:
                assert (
                    await s_unscoped.execute(text("SELECT count(*) FROM fee_invoices"))
                ).scalar_one() == 0

            with pytest.raises(DBAPIError):
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_b, tenant_slug="fin-beta", source="test")
                ) as s_cross:
                    await s_cross.execute(
                        text(
                            "INSERT INTO fee_invoices "
                            "(id, tenant_id, student_id, due_date, currency, subtotal_amount, "
                            "adjustment_amount, total_amount, paid_amount, outstanding_amount, "
                            "status) VALUES "
                            "(:id, :tb, :stu1, '2026-10-01', 'INR', 100, 0, 100, 0, 100, 'draft')"
                        ),
                        {"id": uuid.uuid4(), "tb": tenant_b, "stu1": stu1_id},
                    )

            # Audit immutability & xid8 check
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="fin-alpha", source="test")
            ) as s_aud:
                txids = (
                    (
                        await s_aud.execute(
                            text("SELECT created_txid FROM finance_audit_events LIMIT 5")
                        )
                    )
                    .scalars()
                    .all()
                )
                assert txids and all(isinstance(x, int) and x > 0 for x in txids)
                with pytest.raises(DBAPIError):
                    await s_aud.execute(text("UPDATE finance_audit_events SET reason = 'tampered'"))

            # Summary report exposes per-currency buckets cleanly (zero floats)
            rep = (await fin1_c.get("/api/v1/finance/reports/summary")).json()
            assert any(cs["currency"] == "INR" for cs in rep["currency_summaries"])

            # 12b. Maker-checker override lifecycle & concurrent policy-vs-verification race
            # Previously verified/reversed records stay immutable across policy changes,
            # while enabling self-verification allows self-verify ONLY when explicitly active.
            self_pay_a = (
                await fin1_c.post(
                    "/api/v1/finance/payments",
                    json={
                        "student_id": str(stu2_id),
                        "currency": "INR",
                        "amount": "250.00",
                        "payment_date": "2026-09-14",
                        "payment_method": "cash",
                    },
                )
            ).json()
            assert (
                await fin1_c.post(
                    f"/api/v1/finance/payments/{self_pay_a['id']}/verify",
                    json={"auto_allocate": False},
                )
            ).status_code == 403

            assert (
                await admin_c.put(
                    "/api/v1/finance/policy",
                    json={"default_currency": "INR", "allow_self_payment_verification": True},
                )
            ).status_code == 200
            self_ok = await fin1_c.post(
                f"/api/v1/finance/payments/{self_pay_a['id']}/verify",
                json={"auto_allocate": False, "verification_note": "Admin-enabled policy"},
            )
            assert self_ok.status_code == 200

            # Disabling policy fails closed on concurrent verify + direct SQL FOR SHARE lock
            self_pay_b = (
                await fin1_c.post(
                    "/api/v1/finance/payments",
                    json={
                        "student_id": str(stu2_id),
                        "currency": "INR",
                        "amount": "300.00",
                        "payment_date": "2026-09-15",
                        "payment_method": "cash",
                    },
                )
            ).json()
            lock_acquired = asyncio.Event()
            release_lock = asyncio.Event()

            async def _hold_policy_disable() -> None:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a, tenant_slug="fin-alpha", source="test")
                ) as s_lock:
                    await s_lock.execute(
                        text(
                            "SELECT pg_advisory_xact_lock("
                            "hashtext('campusos_fin_policy'), hashtext(:tid))"
                        ),
                        {"tid": str(tenant_a)},
                    )
                    await s_lock.execute(
                        text(
                            "UPDATE finance_policies SET allow_self_payment_verification = FALSE "
                            "WHERE tenant_id = :ta"
                        ),
                        {"ta": tenant_a},
                    )
                    lock_acquired.set()
                    await release_lock.wait()

            blocker = asyncio.create_task(_hold_policy_disable())
            await lock_acquired.wait()
            verify_task = asyncio.create_task(
                fin1_c.post(
                    f"/api/v1/finance/payments/{self_pay_b['id']}/verify",
                    json={"auto_allocate": False},
                )
            )
            await asyncio.sleep(0.05)
            assert not verify_task.done()
            release_lock.set()
            await blocker
            race_res = await verify_task
            assert race_res.status_code == 403
            assert race_res.json()["code"] == "FINANCE_SELF_VERIFICATION_FORBIDDEN"

            # Rejected payment history must stay final regardless of policy re-enabling
            rej_res = await fin2_c.post(
                f"/api/v1/finance/payments/{self_pay_b['id']}/reject",
                json={"reason": "Cash drawer discrepancy"},
            )
            assert rej_res.status_code == 200
            assert rej_res.json()["status"] == "rejected"
            assert (
                await admin_c.put(
                    "/api/v1/finance/policy",
                    json={"default_currency": "INR", "allow_self_payment_verification": True},
                )
            ).status_code == 200
            assert (
                await fin2_c.post(
                    f"/api/v1/finance/payments/{self_pay_b['id']}/verify",
                    json={"auto_allocate": False},
                )
            ).status_code == 409
            assert (
                await admin_c.put(
                    "/api/v1/finance/policy",
                    json={"default_currency": "INR", "allow_self_payment_verification": False},
                )
            ).status_code == 200

            # Verified self_pay_a remains verified & immutable even after policy reverted to False
            assert (
                await fin1_c.get("/api/v1/finance/payments", params={"status": "verified"})
            ).json()["total"] >= 1

            # Direct SQL trigger check with row-level FOR UPDATE on finance_policies:
            # connection 2 calling direct SQL UPDATE fee_payments blocks on trigger FOR SHARE
            # until connection 1 commits, then rejects self-verification.
            self_pay_c = (
                await fin1_c.post(
                    "/api/v1/finance/payments",
                    json={
                        "student_id": str(stu2_id),
                        "currency": "INR",
                        "amount": "150.00",
                        "payment_date": "2026-09-16",
                        "payment_method": "cash",
                    },
                )
            ).json()
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a, tenant_slug="fin-alpha", source="test")
            ) as s_sql1:
                await s_sql1.execute(
                    text("SELECT id FROM finance_policies WHERE tenant_id = :ta FOR UPDATE"),
                    {"ta": tenant_a},
                )
                sql_err: BaseException | None = None

                async def _direct_sql_verify() -> None:
                    nonlocal sql_err
                    try:
                        async with app_db.tenant_session(
                            TenantContext(
                                tenant_id=tenant_a, tenant_slug="fin-alpha", source="test"
                            )
                        ) as s_sql2:
                            await s_sql2.execute(
                                text(
                                    "UPDATE fee_payments SET status = 'verified', "
                                    "verified_by_user_id = :u, verified_at = now() "
                                    "WHERE id = :pid"
                                ),
                                {"u": fin1_id, "pid": self_pay_c["id"]},
                            )
                    except BaseException as exc:  # pragma: no cover - captured for assertion
                        sql_err = exc

                t_sql = asyncio.create_task(_direct_sql_verify())
                await asyncio.sleep(0.05)
                await s_sql1.commit()
                await t_sql
                assert isinstance(sql_err, DBAPIError)
                assert "FINANCE_SELF_VERIFICATION_FORBIDDEN" in str(sql_err)

        # 13. Live migration roundtrip: 0020 -> 0019 -> 0018 -> 0020
        _run_alembic(migration_url, "downgrade", "20261226_0019")
        async with mig_db.unscoped_session() as s_m19:
            perm_019 = (
                await s_m19.execute(
                    text("SELECT count(*) FROM permissions WHERE code = 'finance.policy.manage'")
                )
            ).scalar_one()
            assert perm_019 == 0
            struct_perm_019 = (
                await s_m19.execute(
                    text("SELECT count(*) FROM permissions WHERE code = 'finance.structure.manage'")
                )
            ).scalar_one()
            assert struct_perm_019 == 1

        _run_alembic(migration_url, "downgrade", "20261226_0018")
        _run_alembic(migration_url, "upgrade", "head")
        async with mig_db.unscoped_session() as s_m20:
            role_keys = (
                (
                    await s_m20.execute(
                        text(
                            "SELECT r.key FROM role_permissions rp "
                            "JOIN roles r ON r.id = rp.role_id "
                            "JOIN permissions p ON p.id = rp.permission_id "
                            "WHERE p.code = 'finance.policy.manage'"
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert role_keys == ["university_admin"]
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a, tenant_slug="fin-alpha", source="test")
        ) as s_after:
            stu_count = (
                await s_after.execute(
                    text("SELECT count(*) FROM students WHERE tenant_id = :ta"),
                    {"ta": tenant_a},
                )
            ).scalar_one()
            assert stu_count == 3
    finally:
        await app_db.dispose()
        await mig_db.dispose()
