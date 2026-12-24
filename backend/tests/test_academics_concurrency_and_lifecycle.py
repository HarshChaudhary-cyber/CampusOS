import asyncio
import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.main import create_app

pytestmark = pytest.mark.postgres

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_SECRET = "campusos-academics-hardening-test-secret-key-2026"


def _pg_error_details(exc: BaseException) -> tuple[str | None, str | None]:
    orig = getattr(exc, "orig", exc)
    cause = getattr(orig, "__cause__", orig)
    sqlstate = getattr(cause, "sqlstate", None) or getattr(orig, "sqlstate", None)
    constraint = getattr(cause, "constraint_name", None) or getattr(orig, "constraint_name", None)
    return (
        str(sqlstate) if sqlstate else None,
        str(constraint) if constraint else None,
    )


def _require_live_postgres_settings() -> tuple[str, str]:
    runtime_url = os.getenv("TEST_DATABASE_URL", "").strip()
    migration_url = os.getenv("TEST_MIGRATION_DATABASE_URL", "").strip()
    if not runtime_url or not migration_url:
        pytest.fail(
            "BLOCKED: TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL must be set for "
            "live PostgreSQL Academic hardening tests."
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


@pytest.fixture
async def hardened_academics_env() -> AsyncIterator[
    tuple[object, DatabaseManager, DatabaseManager]
]:
    runtime_url, migration_url = _require_live_postgres_settings()
    _run_alembic(migration_url, "upgrade", "head")

    migrator_db = DatabaseManager(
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
            DB_POOL_SIZE=6,
            DB_MAX_OVERFLOW=4,
            DB_STATEMENT_CACHE_SIZE=0,
        )
    )
    async with migrator_db.unscoped_session() as db:
        await db.execute(
            text(
                "TRUNCATE TABLE program_curricula, courses, programs, academic_terms, "
                "academic_years, authz_audit_events, membership_role_assignments, "
                "membership_invitations, institutional_memberships, departments, "
                "platform_role_assignments, auth_audit_events, user_sessions, "
                "user_credentials, users, tenant_settings, tenant_profiles, tenants CASCADE;"
            )
        )

    settings = Settings(
        APP_ENV="test",
        TEST_DATABASE_URL=runtime_url,
        TEST_MIGRATION_DATABASE_URL=migration_url,
        SESSION_SECRET=TEST_SECRET,
        SESSION_COOKIE_SECURE=False,
        SESSION_COOKIE_SAMESITE="lax",
        ALLOW_SELF_REGISTRATION=True,
        AUTH_RATE_LIMIT_MAX_ATTEMPTS=500,
        DB_POOL_SIZE=6,
        DB_MAX_OVERFLOW=4,
        DB_STATEMENT_CACHE_SIZE=0,
    )
    app = create_app(settings)
    try:
        async with app.router.lifespan_context(app):
            yield app, migrator_db, app_db
    finally:
        await app_db.dispose()
        await migrator_db.dispose()


async def _register_and_csrf(client: AsyncClient, email: str, full_name: str) -> tuple[UUID, str]:
    res = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "full_name": full_name, "password": "StrongPassword2026!"},
    )
    assert res.status_code == 201
    csrf = res.cookies.get("campusos_csrf")
    assert csrf
    return UUID(res.json()["id"]), csrf


async def _provision_active_member(
    mig,
    *,
    tenant_id: UUID,
    user_id: UUID,
    role_key: str,
    scope_type: str,
    scope_id: UUID | None = None,
) -> UUID:
    membership_id = uuid.uuid4()
    now = datetime.now(UTC)
    await mig.execute(
        text(
            "INSERT INTO institutional_memberships "
            "(id, tenant_id, user_id, status, starts_at, approved_at) "
            "VALUES (:mid, :tid, :uid, 'active', :now, :now)"
        ),
        {"mid": membership_id, "tid": tenant_id, "uid": user_id, "now": now},
    )
    role_id = (
        await mig.execute(text("SELECT id FROM roles WHERE key = :rk"), {"rk": role_key})
    ).scalar_one()
    await mig.execute(
        text(
            "INSERT INTO membership_role_assignments "
            "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
            "VALUES (:aid, :tid, :mid, :rid, :st, :sid)"
        ),
        {
            "aid": uuid.uuid4(),
            "tid": tenant_id,
            "mid": membership_id,
            "rid": role_id,
            "st": scope_type,
            "sid": scope_id,
        },
    )
    return membership_id


async def _select_context(client: AsyncClient, csrf: str, membership_id: UUID) -> None:
    res = await client.post(
        "/api/v1/memberships/select-context",
        headers={"X-CSRF-Token": csrf},
        json={"membership_id": str(membership_id)},
    )
    assert res.status_code == 200


async def test_academic_concurrency_lifecycle_curriculum_and_scope_hardening(
    hardened_academics_env: tuple[object, DatabaseManager, DatabaseManager],
) -> None:
    app, migrator_db, app_db = hardened_academics_env

    tenant_a_id = uuid.uuid4()
    tenant_b_id = uuid.uuid4()
    dept_cse = uuid.uuid4()
    dept_ece = uuid.uuid4()
    dept_b_it = uuid.uuid4()

    async with migrator_db.unscoped_session() as mig:
        await mig.execute(
            text(
                "INSERT INTO tenants (id, slug, name, country_code, status) "
                "VALUES (:ta, 'hard-a', 'Hardening Alpha Univ', 'IN', 'active'), "
                "       (:tb, 'hard-b', 'Hardening Beta Univ', 'IN', 'active')"
            ),
            {"ta": tenant_a_id, "tb": tenant_b_id},
        )

        # Verify PostgreSQL 0006 hardening constraints/indexes exist on live database
        constraints = {
            row[0]
            for row in (
                await mig.execute(
                    text(
                        "SELECT conname FROM pg_constraint WHERE conname IN "
                        "('excl_academic_years_no_overlap', 'excl_academic_terms_no_overlap', "
                        "'uq_curricula_program_version_course')"
                    )
                )
            ).all()
        }
        assert constraints == {
            "excl_academic_years_no_overlap",
            "excl_academic_terms_no_overlap",
            "uq_curricula_program_version_course",
        }
        active_idx = (
            await mig.execute(
                text(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE indexname = 'uq_academic_years_one_active_per_tenant'"
                )
            )
        ).scalar_one_or_none()
        assert active_idx == "uq_academic_years_one_active_per_tenant"

    async with app_db.tenant_session(
        TenantContext(tenant_id=tenant_a_id, tenant_slug="hard-a", source="seed")
    ) as seed_a:
        await seed_a.execute(
            text(
                "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                "(:dcse, :ta, 'CSE', 'Computer Science', 'active'), "
                "(:dece, :ta, 'ECE', 'Electronics', 'active')"
            ),
            {"dcse": dept_cse, "dece": dept_ece, "ta": tenant_a_id},
        )
    async with app_db.tenant_session(
        TenantContext(tenant_id=tenant_b_id, tenant_slug="hard-b", source="seed")
    ) as seed_b:
        await seed_b.execute(
            text(
                "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                "(:dbit, :tb, 'IT', 'Information Tech', 'active')"
            ),
            {"dbit": dept_b_it, "tb": tenant_b_id},
        )

    async with (
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as reg_1,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as reg_2,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as hod_cse,
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as admin_b,
    ):
        r1_uid, r1_csrf = await _register_and_csrf(reg_1, "reg1@alpha.edu", "Registrar One")
        r2_uid, r2_csrf = await _register_and_csrf(reg_2, "reg2@alpha.edu", "Registrar Two")
        hod_uid, hod_csrf = await _register_and_csrf(hod_cse, "hod@alpha.edu", "HOD CSE")
        ab_uid, ab_csrf = await _register_and_csrf(admin_b, "admin@beta.edu", "Admin Beta")

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a_id, tenant_slug="hard-a", source="seed")
        ) as seed_a:
            m1 = await _provision_active_member(
                seed_a,
                tenant_id=tenant_a_id,
                user_id=r1_uid,
                role_key="registrar",
                scope_type="INSTITUTION",
            )
            m2 = await _provision_active_member(
                seed_a,
                tenant_id=tenant_a_id,
                user_id=r2_uid,
                role_key="registrar",
                scope_type="INSTITUTION",
            )
            mh = await _provision_active_member(
                seed_a,
                tenant_id=tenant_a_id,
                user_id=hod_uid,
                role_key="department_head",
                scope_type="DEPARTMENT",
                scope_id=dept_cse,
            )
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_b_id, tenant_slug="hard-b", source="seed")
        ) as seed_b:
            mb = await _provision_active_member(
                seed_b,
                tenant_id=tenant_b_id,
                user_id=ab_uid,
                role_key="university_admin",
                scope_type="INSTITUTION",
            )

        await _select_context(reg_1, r1_csrf, m1)
        await _select_context(reg_2, r2_csrf, m2)
        await _select_context(hod_cse, hod_csrf, mh)
        await _select_context(admin_b, ab_csrf, mb)

        # ------------------------------------------------------------------
        # 1. CONCURRENT DB INSERT TEST: AcademicYear exclusion (SQLSTATE 23P01)
        # Exercises the exact tenant advisory-lock + GiST exclusion strategy.
        # Any deadlock (40P01) or unexpected SQLSTATE fails the test immediately.
        # ------------------------------------------------------------------
        barrier_yr = asyncio.Barrier(2)

        async def _locked_concurrent_year_insert(code: str, start: str, end: str) -> str:
            try:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a_id, tenant_slug="hard-a", source="race")
                ) as db:
                    await barrier_yr.wait()
                    await db.execute(
                        text(
                            "SELECT pg_advisory_xact_lock("
                            "hashtext('campusos_acad_calendar'), hashtext(:tid))"
                        ),
                        {"tid": str(tenant_a_id)},
                    )
                    await db.execute(
                        text(
                            "INSERT INTO academic_years "
                            "(id, tenant_id, name, code, start_date, end_date, status) "
                            "VALUES (:id, :tid, :name, :code, :sd, :ed, 'draft')"
                        ),
                        {
                            "id": uuid.uuid4(),
                            "tid": tenant_a_id,
                            "name": f"Race Year {code}",
                            "code": code,
                            "sd": datetime.strptime(start, "%Y-%m-%d").date(),
                            "ed": datetime.strptime(end, "%Y-%m-%d").date(),
                        },
                    )
                return "ok"
            except IntegrityError as exc:
                sqlstate, constraint = _pg_error_details(exc)
                assert sqlstate == "23P01", f"Unexpected SQLSTATE={sqlstate} ({exc})"
                assert constraint == "excl_academic_years_no_overlap", f"Got {constraint}"
                return "exclusion_23P01"

        yr_outcomes = await asyncio.gather(
            _locked_concurrent_year_insert("AY-RACE-1", "2027-08-01", "2028-05-31"),
            _locked_concurrent_year_insert("AY-RACE-2", "2028-01-01", "2028-10-31"),
        )
        assert sorted(yr_outcomes) == ["exclusion_23P01", "ok"]

        # Concurrent HTTP creation on overlapping range -> [201, 409] with ACADEMIC_YEAR_OVERLAP
        api_yr_race = await asyncio.gather(
            reg_1.post(
                "/api/v1/academics/years",
                headers={"X-CSRF-Token": r1_csrf},
                json={
                    "name": "API Race A",
                    "code": "AY-API-1",
                    "start_date": "2029-08-01",
                    "end_date": "2030-05-31",
                },
            ),
            reg_2.post(
                "/api/v1/academics/years",
                headers={"X-CSRF-Token": r2_csrf},
                json={
                    "name": "API Race B",
                    "code": "AY-API-2",
                    "start_date": "2030-03-01",
                    "end_date": "2030-11-30",
                },
            ),
        )
        assert sorted(r.status_code for r in api_yr_race) == [201, 409]
        yr_conflict_resp = next(r for r in api_yr_race if r.status_code == 409)
        assert yr_conflict_resp.json()["code"] == "ACADEMIC_YEAR_OVERLAP"
        winner_year_id = next(r.json()["id"] for r in api_yr_race if r.status_code == 201)

        # Cross-tenant advisory lock independence + rollback release check:
        # While Tenant A holds its calendar lock inside a rolled-back TX, Tenant B succeeds freely.
        hold_a_entered = asyncio.Event()
        release_a = asyncio.Event()

        async def _hold_and_rollback_tenant_a_lock() -> None:
            with pytest.raises(RuntimeError, match="intentional-rollback"):
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a_id, tenant_slug="hard-a", source="lock")
                ) as db:
                    await db.execute(
                        text(
                            "SELECT pg_advisory_xact_lock("
                            "hashtext('campusos_acad_calendar'), hashtext(:tid))"
                        ),
                        {"tid": str(tenant_a_id)},
                    )
                    hold_a_entered.set()
                    await release_a.wait()
                    raise RuntimeError("intentional-rollback")

        holder_task = asyncio.create_task(_hold_and_rollback_tenant_a_lock())
        await hold_a_entered.wait()
        beta_parallel = await asyncio.wait_for(
            admin_b.post(
                "/api/v1/academics/years",
                headers={"X-CSRF-Token": ab_csrf},
                json={
                    "name": "Beta Parallel Year",
                    "code": "BETA-PAR",
                    "start_date": "2027-08-01",
                    "end_date": "2028-05-31",
                },
            ),
            timeout=5.0,
        )
        assert beta_parallel.status_code == 201
        release_a.set()
        await holder_task

        # Adjacent non-overlapping years accepted cleanly (2031-2032 then 2032-2033)
        y_adj_base = await reg_1.post(
            "/api/v1/academics/years",
            headers={"X-CSRF-Token": r1_csrf},
            json={
                "name": "2031-2032 Base",
                "code": "AY-2031",
                "start_date": "2031-08-01",
                "end_date": "2032-05-31",
            },
        )
        assert y_adj_base.status_code == 201
        y_2031_id = y_adj_base.json()["id"]

        y_adj_next = await reg_1.post(
            "/api/v1/academics/years",
            headers={"X-CSRF-Token": r1_csrf},
            json={
                "name": "2032-2033 Adjacent",
                "code": "AY-2032",
                "start_date": "2032-06-01",
                "end_date": "2033-05-31",
            },
        )
        assert y_adj_next.status_code == 201
        y_2032_id = y_adj_next.json()["id"]

        # ------------------------------------------------------------------
        # 2. TRUE CONCURRENT ACTIVATION: uq_academic_years_one_active_per_tenant
        # ------------------------------------------------------------------
        act_race = await asyncio.gather(
            reg_1.post(
                f"/api/v1/academics/years/{y_2031_id}/status",
                headers={"X-CSRF-Token": r1_csrf},
                json={"status": "active"},
            ),
            reg_2.post(
                f"/api/v1/academics/years/{y_2032_id}/status",
                headers={"X-CSRF-Token": r2_csrf},
                json={"status": "active"},
            ),
        )
        assert sorted(r.status_code for r in act_race) == [200, 409]
        act_conflict_resp = next(r for r in act_race if r.status_code == 409)
        assert act_conflict_resp.json()["code"] == "ACTIVE_ACADEMIC_YEAR_EXISTS"
        active_year_id = y_2031_id if act_race[0].status_code == 200 else y_2032_id
        draft_year_id = y_2032_id if active_year_id == y_2031_id else y_2031_id

        # Verify uq_academic_years_one_active_per_tenant raises SQLSTATE 23505 directly
        with pytest.raises(IntegrityError) as unique_exc:
            async with app_db.tenant_session(
                TenantContext(tenant_id=tenant_a_id, tenant_slug="hard-a", source="db-check")
            ) as db:
                await db.execute(
                    text("UPDATE academic_years SET status = 'active' WHERE id = :yid"),
                    {"yid": UUID(draft_year_id)},
                )
        u_sqlstate, u_constraint = _pg_error_details(unique_exc.value)
        assert u_sqlstate == "23505"
        assert u_constraint == "uq_academic_years_one_active_per_tenant"

        # Archived year does NOT block new overlapping year
        arch_winner = await reg_1.post(
            f"/api/v1/academics/years/{winner_year_id}/status",
            headers={"X-CSRF-Token": r1_csrf},
            json={"status": "archived"},
        )
        assert arch_winner.status_code == 200
        # Archived year cannot be reactivated or moved
        assert (
            await reg_1.post(
                f"/api/v1/academics/years/{winner_year_id}/status",
                headers={"X-CSRF-Token": r1_csrf},
                json={"status": "active"},
            )
        ).status_code == 409
        # Re-create same dates as archived winner -> allowed
        recreated = await reg_1.post(
            "/api/v1/academics/years",
            headers={"X-CSRF-Token": r1_csrf},
            json={
                "name": "Replacement Draft Year",
                "code": "AY-REPL",
                "start_date": "2029-08-01",
                "end_date": "2030-05-31",
            },
        )
        assert recreated.status_code == 201

        # Same dates in Tenant B succeed cleanly (tenant isolation preserved)
        beta_year = await admin_b.post(
            "/api/v1/academics/years",
            headers={"X-CSRF-Token": ab_csrf},
            json={
                "name": "Beta 2031-2032",
                "code": "BETA-2031",
                "start_date": "2031-08-01",
                "end_date": "2032-05-31",
            },
        )
        assert beta_year.status_code == 201

        # ------------------------------------------------------------------
        # 3. ACADEMIC YEAR & TERM EXPLICIT LIFECYCLE TRANSITIONS + CONCURRENT TERMS
        # ------------------------------------------------------------------
        # Invalid draft -> completed on draft_year_id rejected
        assert (
            await reg_1.post(
                f"/api/v1/academics/years/{draft_year_id}/status",
                headers={"X-CSRF-Token": r1_csrf},
                json={"status": "completed"},
            )
        ).status_code == 409

        # Invalid active -> draft and active -> archived on active_year_id rejected
        assert (
            await reg_1.post(
                f"/api/v1/academics/years/{active_year_id}/status",
                headers={"X-CSRF-Token": r1_csrf},
                json={"status": "draft"},
            )
        ).status_code == 409
        assert (
            await reg_1.post(
                f"/api/v1/academics/years/{active_year_id}/status",
                headers={"X-CSRF-Token": r1_csrf},
                json={"status": "archived"},
            )
        ).status_code == 409

        # Create draft term inside draft_year_id -> cannot activate while parent year is draft
        draft_yr_obj = (
            await reg_1.get("/api/v1/academics/years", params={"q": draft_year_id[:4]})
        ).json()
        assert draft_yr_obj["total"] >= 0
        # Get exact dates for active_year_id & draft_year_id
        all_years = {
            y["id"]: y for y in (await reg_1.get("/api/v1/academics/years")).json()["items"]
        }
        dy = all_years[draft_year_id]
        ay = all_years[active_year_id]

        t_under_draft = await reg_1.post(
            "/api/v1/academics/terms",
            headers={"X-CSRF-Token": r1_csrf},
            json={
                "academic_year_id": draft_year_id,
                "name": "Term Under Draft",
                "code": "T-DRF",
                "start_date": dy["start_date"],
                "end_date": f"{dy['start_date'][:4]}-11-30"
                if dy["start_date"][:4] == "2031"
                else "2032-11-30",
            },
        )
        assert t_under_draft.status_code == 201
        t_draft_id = t_under_draft.json()["id"]
        t_act_fail = await reg_1.post(
            f"/api/v1/academics/terms/{t_draft_id}/status",
            headers={"X-CSRF-Token": r1_csrf},
            json={"status": "active"},
        )
        assert t_act_fail.status_code == 409
        assert t_act_fail.json()["code"] == "PARENT_ACADEMIC_YEAR_NOT_ACTIVE"

        # Concurrent DB term overlap test WITH tenant advisory lock (SQLSTATE 23P01)
        ay_start_year = ay["start_date"][:4]
        term_barrier = asyncio.Barrier(2)

        async def _locked_concurrent_term_insert(tcode: str, sd: str, ed: str) -> str:
            try:
                async with app_db.tenant_session(
                    TenantContext(tenant_id=tenant_a_id, tenant_slug="hard-a", source="term-race")
                ) as db:
                    await term_barrier.wait()
                    await db.execute(
                        text(
                            "SELECT pg_advisory_xact_lock("
                            "hashtext('campusos_acad_calendar'), hashtext(:tid))"
                        ),
                        {"tid": str(tenant_a_id)},
                    )
                    await db.execute(
                        text(
                            "INSERT INTO academic_terms "
                            "(id, tenant_id, academic_year_id, name, code, "
                            "start_date, end_date, status) "
                            "VALUES (:id, :tid, :yid, :name, :code, :sd, :ed, 'draft')"
                        ),
                        {
                            "id": uuid.uuid4(),
                            "tid": tenant_a_id,
                            "yid": UUID(active_year_id),
                            "name": f"Term {tcode}",
                            "code": tcode,
                            "sd": datetime.strptime(sd, "%Y-%m-%d").date(),
                            "ed": datetime.strptime(ed, "%Y-%m-%d").date(),
                        },
                    )
                return "ok"
            except IntegrityError as exc:
                sqlstate, constraint = _pg_error_details(exc)
                assert sqlstate == "23P01", f"Unexpected SQLSTATE={sqlstate} ({exc})"
                assert constraint == "excl_academic_terms_no_overlap", f"Got {constraint}"
                return "exclusion_23P01"

        t_race = await asyncio.gather(
            _locked_concurrent_term_insert(
                "TR1", f"{ay_start_year}-08-01", f"{ay_start_year}-12-15"
            ),
            _locked_concurrent_term_insert(
                "TR2", f"{ay_start_year}-10-01", f"{ay_start_year}-12-31"
            ),
        )
        assert sorted(t_race) == ["exclusion_23P01", "ok"]

        # Concurrent HTTP term overlap test -> [201, 409] with ACADEMIC_TERM_OVERLAP
        dy_next_year = str(int(dy["start_date"][:4]) + 1)
        api_term_race = await asyncio.gather(
            reg_1.post(
                "/api/v1/academics/terms",
                headers={"X-CSRF-Token": r1_csrf},
                json={
                    "academic_year_id": draft_year_id,
                    "name": "API Term A",
                    "code": "AT-1",
                    "start_date": f"{dy_next_year}-01-05",
                    "end_date": f"{dy_next_year}-03-15",
                },
            ),
            reg_2.post(
                "/api/v1/academics/terms",
                headers={"X-CSRF-Token": r2_csrf},
                json={
                    "academic_year_id": draft_year_id,
                    "name": "API Term B",
                    "code": "AT-2",
                    "start_date": f"{dy_next_year}-02-01",
                    "end_date": f"{dy_next_year}-04-15",
                },
            ),
        )
        assert sorted(r.status_code for r in api_term_race) == [201, 409]
        term_conflict_resp = next(r for r in api_term_race if r.status_code == 409)
        assert term_conflict_resp.json()["code"] == "ACADEMIC_TERM_OVERLAP"

        # Create term in active_year_id -> archive it -> create replacement on same dates
        ay_next_year = str(int(ay_start_year) + 1)
        t_arch_prep = await reg_1.post(
            "/api/v1/academics/terms",
            headers={"X-CSRF-Token": r1_csrf},
            json={
                "academic_year_id": active_year_id,
                "name": "Archived Term",
                "code": "TERM-OLD",
                "start_date": f"{ay_next_year}-01-05",
                "end_date": f"{ay_next_year}-05-15",
            },
        )
        assert t_arch_prep.status_code == 201
        t_old_id = t_arch_prep.json()["id"]
        assert (
            await reg_1.post(
                f"/api/v1/academics/terms/{t_old_id}/status",
                headers={"X-CSRF-Token": r1_csrf},
                json={"status": "archived"},
            )
        ).status_code == 200
        # Archived term cannot be reactivated
        assert (
            await reg_1.post(
                f"/api/v1/academics/terms/{t_old_id}/status",
                headers={"X-CSRF-Token": r1_csrf},
                json={"status": "active"},
            )
        ).status_code == 409

        # New term on exact same dates succeeds because TERM-OLD is archived
        t_live_res = await reg_1.post(
            "/api/v1/academics/terms",
            headers={"X-CSRF-Token": r1_csrf},
            json={
                "academic_year_id": active_year_id,
                "name": "Spring Live Term",
                "code": "TERM-LIVE",
                "start_date": f"{ay_next_year}-01-05",
                "end_date": f"{ay_next_year}-05-15",
            },
        )
        assert t_live_res.status_code == 201
        t_live_id = t_live_res.json()["id"]
        assert (
            await reg_1.post(
                f"/api/v1/academics/terms/{t_live_id}/status",
                headers={"X-CSRF-Token": r1_csrf},
                json={"status": "active"},
            )
        ).status_code == 200

        # Active term prevents parent year completion (409 ACTIVE_TERMS_EXIST)
        complete_yr_blocked = await reg_1.post(
            f"/api/v1/academics/years/{active_year_id}/status",
            headers={"X-CSRF-Token": r1_csrf},
            json={"status": "completed"},
        )
        assert complete_yr_blocked.status_code == 409
        assert complete_yr_blocked.json()["code"] == "ACTIVE_TERMS_EXIST"

        # Invalid term backward transition active -> draft rejected
        assert (
            await reg_1.post(
                f"/api/v1/academics/terms/{t_live_id}/status",
                headers={"X-CSRF-Token": r1_csrf},
                json={"status": "draft"},
            )
        ).status_code == 409

        # Complete term -> complete year -> archive term -> archive year
        assert (
            await reg_1.post(
                f"/api/v1/academics/terms/{t_live_id}/status",
                headers={"X-CSRF-Token": r1_csrf},
                json={"status": "completed"},
            )
        ).status_code == 200
        assert (
            await reg_1.post(
                f"/api/v1/academics/terms/{t_live_id}/status",
                headers={"X-CSRF-Token": r1_csrf},
                json={"status": "archived"},
            )
        ).status_code == 200
        assert (
            await reg_1.post(
                f"/api/v1/academics/years/{active_year_id}/status",
                headers={"X-CSRF-Token": r1_csrf},
                json={"status": "completed"},
            )
        ).status_code == 200
        # Completed year cannot be reactivated
        assert (
            await reg_1.post(
                f"/api/v1/academics/years/{active_year_id}/status",
                headers={"X-CSRF-Token": r1_csrf},
                json={"status": "active"},
            )
        ).status_code == 409
        assert (
            await reg_1.post(
                f"/api/v1/academics/years/{active_year_id}/status",
                headers={"X-CSRF-Token": r1_csrf},
                json={"status": "archived"},
            )
        ).status_code == 200

        # ------------------------------------------------------------------
        # 4. CURRICULUM UNIQUENESS, DURATION REDUCTION, ARCHIVED CHECKS, DEPT MOVE, PAGINATION
        # ------------------------------------------------------------------
        p_cse_1 = (
            await reg_1.post(
                "/api/v1/academics/programs",
                headers={"X-CSRF-Token": r1_csrf},
                json={
                    "department_id": str(dept_cse),
                    "name": "B.Tech CSE",
                    "code": "BT-CSE",
                    "degree_type": "undergraduate",
                    "duration_semesters": 8,
                },
            )
        ).json()["id"]
        p_cse_2 = (
            await reg_1.post(
                "/api/v1/academics/programs",
                headers={"X-CSRF-Token": r1_csrf},
                json={
                    "department_id": str(dept_cse),
                    "name": "M.Tech CSE",
                    "code": "MT-CSE",
                    "degree_type": "postgraduate",
                    "duration_semesters": 4,
                },
            )
        ).json()["id"]
        await reg_1.post(
            "/api/v1/academics/programs",
            headers={"X-CSRF-Token": r1_csrf},
            json={
                "department_id": str(dept_ece),
                "name": "B.Tech ECE",
                "code": "BT-ECE",
                "degree_type": "undergraduate",
                "duration_semesters": 8,
            },
        )

        # Department-scoped SQL pagination check (HOD sees total=2 CSE, Registrar total=3)
        hod_page = await hod_cse.get("/api/v1/academics/programs", params={"limit": 1, "offset": 1})
        assert hod_page.status_code == 200
        assert hod_page.json()["total"] == 2
        assert len(hod_page.json()["items"]) == 1
        assert hod_page.json()["items"][0]["code"] == "MT-CSE"

        # HOD cannot move CSE program into sibling ECE department
        assert (
            await hod_cse.patch(
                f"/api/v1/academics/programs/{p_cse_2}",
                headers={"X-CSRF-Token": hod_csrf},
                json={"department_id": str(dept_ece)},
            )
        ).status_code == 403

        # Registrar cannot move program to Tenant B department (404)
        assert (
            await reg_1.patch(
                f"/api/v1/academics/programs/{p_cse_2}",
                headers={"X-CSRF-Token": r1_csrf},
                json={"department_id": str(dept_b_it)},
            )
        ).status_code == 404

        # Course with 40.0 credits accepted (max boundary) and 40.5 rejected (422)
        c_max = await reg_1.post(
            "/api/v1/academics/courses",
            headers={"X-CSRF-Token": r1_csrf},
            json={
                "department_id": str(dept_cse),
                "code": "CS499",
                "title": "Annual Capstone",
                "credits": 40.0,
                "course_type": "project",
            },
        )
        assert c_max.status_code == 201
        c_max_id = c_max.json()["id"]

        assert (
            await reg_1.post(
                "/api/v1/academics/courses",
                headers={"X-CSRF-Token": r1_csrf},
                json={
                    "department_id": str(dept_cse),
                    "code": "CS500",
                    "title": "Too Many Credits",
                    "credits": 40.5,
                    "course_type": "project",
                },
            )
        ).status_code == 422

        # Map CS499 in semester 6 of BT-CSE v1
        curr_v1 = await hod_cse.post(
            "/api/v1/academics/curricula",
            headers={"X-CSRF-Token": hod_csrf},
            json={
                "program_id": p_cse_1,
                "course_id": c_max_id,
                "curriculum_version": 1,
                "semester_number": 6,
                "course_category": "project",
            },
        )
        assert curr_v1.status_code == 201

        # Rule A uniqueness: same course in (program, v1) even in another semester fails (409)
        curr_dup_diff_sem = await hod_cse.post(
            "/api/v1/academics/curricula",
            headers={"X-CSRF-Token": hod_csrf},
            json={
                "program_id": p_cse_1,
                "course_id": c_max_id,
                "curriculum_version": 1,
                "semester_number": 7,
                "course_category": "project",
            },
        )
        assert curr_dup_diff_sem.status_code == 409
        assert curr_dup_diff_sem.json()["code"] == "DUPLICATE_CURRICULUM_COURSE"

        # Same course in curriculum_version=2 is permitted
        curr_v2 = await hod_cse.post(
            "/api/v1/academics/curricula",
            headers={"X-CSRF-Token": hod_csrf},
            json={
                "program_id": p_cse_1,
                "course_id": c_max_id,
                "curriculum_version": 2,
                "semester_number": 6,
                "course_category": "project",
            },
        )
        assert curr_v2.status_code == 201

        # Reducing program duration_semesters below semester 6 rejected (422)
        dur_bad = await hod_cse.patch(
            f"/api/v1/academics/programs/{p_cse_1}",
            headers={"X-CSRF-Token": hod_csrf},
            json={"duration_semesters": 5},
        )
        assert dur_bad.status_code == 422
        assert dur_bad.json()["code"] == "DURATION_BELOW_CURRICULUM"

        # Archiving course/program blocks new curriculum links while preserving historical entries
        c_other_id = (
            await hod_cse.post(
                "/api/v1/academics/courses",
                headers={"X-CSRF-Token": hod_csrf},
                json={
                    "department_id": str(dept_cse),
                    "code": "CS102",
                    "title": "Discrete Math",
                    "credits": 4.0,
                    "course_type": "core",
                },
            )
        ).json()["id"]
        assert (
            await hod_cse.post(
                f"/api/v1/academics/programs/{p_cse_2}/archive",
                headers={"X-CSRF-Token": hod_csrf},
            )
        ).status_code == 200
        arch_prog_link = await hod_cse.post(
            "/api/v1/academics/curricula",
            headers={"X-CSRF-Token": hod_csrf},
            json={
                "program_id": p_cse_2,
                "course_id": c_other_id,
                "curriculum_version": 1,
                "semester_number": 1,
                "course_category": "core",
            },
        )
        assert arch_prog_link.status_code == 409
        assert arch_prog_link.json()["code"] == "PROGRAM_ARCHIVED"

        # Verify historical curriculum entries preserved on BT-CSE even after archiving CS499
        assert (
            await hod_cse.post(
                f"/api/v1/academics/courses/{c_max_id}/archive",
                headers={"X-CSRF-Token": hod_csrf},
            )
        ).status_code == 200
        preserved_curr = await hod_cse.get(
            "/api/v1/academics/curricula",
            params={"program_id": p_cse_1},
        )
        assert preserved_curr.status_code == 200
        assert preserved_curr.json()["total"] == 2

        # Verify lifecycle & denial audit trail accuracy
        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_a_id, tenant_slug="hard-a", source="verify")
        ) as verify_a:
            actions = {
                row[0]
                for row in (
                    await verify_a.execute(
                        text("SELECT action FROM authz_audit_events WHERE tenant_id = :ta"),
                        {"ta": tenant_a_id},
                    )
                ).all()
            }
            assert {
                "academic.year.activated",
                "academic.year.completed",
                "academic.year.archived",
                "academic.term.activated",
                "academic.term.completed",
                "academic.term.archived",
                "authz.denied",
            }.issubset(actions)
