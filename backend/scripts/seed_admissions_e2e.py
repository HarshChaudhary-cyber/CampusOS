"""
Seed disposable `campusos_test` PostgreSQL database for live full-stack Admissions E2E tests.

Safety: fails closed unless both `TEST_DATABASE_URL` and PostgreSQL `current_database()`
strictly equal `campusos_test`. Never runs against the `campusos` development database.
"""

import asyncio
import json
import os
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import text

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import Settings  # noqa: E402
from app.core.security import Argon2PasswordService  # noqa: E402
from app.core.tenancy import TenantContext  # noqa: E402
from app.database.session import DatabaseManager  # noqa: E402

DISPOSABLE_DB_NAME = "campusos_test"
E2E_TEST_PASSWORD = os.getenv("CAMPUSOS_E2E_PASSWORD", "CampusOSLive2026!")


async def seed_e2e_data() -> dict[str, object]:
    runtime_url = os.getenv("TEST_DATABASE_URL", "").strip()
    migration_url = os.getenv("TEST_MIGRATION_DATABASE_URL", "").strip()
    if not runtime_url or not migration_url:
        raise RuntimeError("TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL must be set.")

    for label, dsn in (
        ("TEST_DATABASE_URL", runtime_url),
        ("TEST_MIGRATION_DATABASE_URL", migration_url),
    ):
        db_name = urlparse(dsn).path.lstrip("/")
        if db_name != DISPOSABLE_DB_NAME:
            raise RuntimeError(
                f"SAFETY BLOCK: {label} must target {DISPOSABLE_DB_NAME!r}, got {db_name!r}."
            )

    migrator_db = DatabaseManager(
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
            DB_POOL_SIZE=2,
            DB_MAX_OVERFLOW=0,
            DB_STATEMENT_CACHE_SIZE=0,
        )
    )

    try:
        async with migrator_db.unscoped_session() as mig:
            actual_db = (await mig.execute(text("SELECT current_database()"))).scalar_one()
            if actual_db != DISPOSABLE_DB_NAME:
                raise RuntimeError(
                    f"SAFETY BLOCK: PostgreSQL reported current_database()={actual_db!r}."
                )

            await mig.execute(
                text(
                    "TRUNCATE TABLE application_status_history, applications, applicants, "
                    "admission_cycle_programs, admission_cycles, program_curricula, courses, "
                    "programs, academic_terms, academic_years, authz_audit_events, "
                    "membership_role_assignments, membership_invitations, "
                    "institutional_memberships, departments, platform_role_assignments, "
                    "auth_audit_events, user_sessions, user_credentials, users, "
                    "tenant_settings, tenant_profiles, tenants CASCADE;"
                )
            )

        tenant_alpha = uuid.uuid4()
        tenant_beta = uuid.uuid4()
        dept_cs = uuid.uuid4()
        dept_me = uuid.uuid4()
        dept_beta = uuid.uuid4()
        prog_cs = uuid.uuid4()
        prog_me = uuid.uuid4()

        hasher = Argon2PasswordService()
        pw_hash = hasher.hash_password(E2E_TEST_PASSWORD)
        now = datetime.now(UTC)

        reg_id = uuid.uuid4()
        hod_id = uuid.uuid4()
        student_id = uuid.uuid4()

        async with migrator_db.unscoped_session() as mig:
            await mig.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'Alpha University', 'alpha-live', 'IN', 'active'), "
                    "(:tb, 'Beta University', 'beta-live', 'IN', 'active')"
                ),
                {"ta": tenant_alpha, "tb": tenant_beta},
            )
            for uid, email, name in (
                (reg_id, "reg@alpha.edu", "Registrar Alpha"),
                (hod_id, "hod.cs@alpha.edu", "HOD Computer Science"),
                (student_id, "student@alpha.edu", "Student Alpha"),
            ):
                await mig.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:uid, :em, :fn, 'active', true)"
                    ),
                    {"uid": uid, "em": email, "fn": name},
                )
                await mig.execute(
                    text(
                        "INSERT INTO user_credentials "
                        "(id, user_id, provider_type, password_hash, "
                        "password_updated_at, failed_attempts) "
                        "VALUES (:cid, :uid, 'local_password', :ph, :now, 0)"
                    ),
                    {"cid": uuid.uuid4(), "uid": uid, "ph": pw_hash, "now": now},
                )

            role_rows = (await mig.execute(text("SELECT key, id FROM roles"))).all()
            roles = {str(k): v for k, v in role_rows}

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-live", source="e2e-seed")
        ) as s_alpha:
            await s_alpha.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:dcs, :ta, 'CS', 'Computer Science', 'active'), "
                    "(:dme, :ta, 'ME', 'Mechanical Engineering', 'active')"
                ),
                {"dcs": dept_cs, "dme": dept_me, "ta": tenant_alpha},
            )
            await s_alpha.execute(
                text(
                    "INSERT INTO programs "
                    "(id, tenant_id, department_id, name, code, degree_type, "
                    "duration_semesters, status) "
                    "VALUES "
                    "(:pcs, :ta, :dcs, 'B.Tech Computer Science', 'BTCSE', "
                    "'undergraduate', 8, 'active'), "
                    "(:pme, :ta, :dme, 'B.Tech Mechanical', 'BTME', 'undergraduate', 8, 'active')"
                ),
                {
                    "pcs": prog_cs,
                    "pme": prog_me,
                    "ta": tenant_alpha,
                    "dcs": dept_cs,
                    "dme": dept_me,
                },
            )
            for mid, uid, rk, stype, sid in (
                (uuid.uuid4(), reg_id, "registrar", "INSTITUTION", None),
                (uuid.uuid4(), hod_id, "department_head", "DEPARTMENT", dept_cs),
                (uuid.uuid4(), student_id, "student", "SELF", student_id),
            ):
                await s_alpha.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :ta, :uid, 'active', :now, :now)"
                    ),
                    {"mid": mid, "ta": tenant_alpha, "uid": uid, "now": now},
                )
                await s_alpha.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:aid, :ta, :mid, :rid, :st, :sid)"
                    ),
                    {
                        "aid": uuid.uuid4(),
                        "ta": tenant_alpha,
                        "mid": mid,
                        "rid": roles[rk],
                        "st": stype,
                        "sid": sid,
                    },
                )

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_beta, tenant_slug="beta-live", source="e2e-seed")
        ) as s_beta:
            await s_beta.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:db, :tb, 'GEN', 'General Studies', 'active')"
                ),
                {"db": dept_beta, "tb": tenant_beta},
            )
            beta_reg_mid = uuid.uuid4()
            await s_beta.execute(
                text(
                    "INSERT INTO institutional_memberships "
                    "(id, tenant_id, user_id, status, starts_at, approved_at) "
                    "VALUES (:mid, :tb, :uid, 'active', :now, :now)"
                ),
                {"mid": beta_reg_mid, "tb": tenant_beta, "uid": reg_id, "now": now},
            )
            await s_beta.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                    "VALUES (:aid, :tb, :mid, :rid, 'SELF', :sid)"
                ),
                {
                    "aid": uuid.uuid4(),
                    "tb": tenant_beta,
                    "mid": beta_reg_mid,
                    "rid": roles["student"],
                    "sid": reg_id,
                },
            )

        return {
            "alpha_tenant_id": str(tenant_alpha),
            "beta_tenant_id": str(tenant_beta),
            "dept_cs_id": str(dept_cs),
            "prog_cs_id": str(prog_cs),
            "prog_me_id": str(prog_me),
        }
    finally:
        await app_db.dispose()
        await migrator_db.dispose()


if __name__ == "__main__":
    summary = asyncio.run(seed_e2e_data())
    print(json.dumps(summary))
