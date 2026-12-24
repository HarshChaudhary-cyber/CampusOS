import os
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from app.core.config import Settings
from app.database.session import DatabaseManager
from app.main import create_app
from app.modules.auth.service import hash_secret_token

pytestmark = pytest.mark.postgres

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_SECRET = "Test-Session-Secret-Key-At-Least-32-Chars-Long!"


def _require_live_urls() -> tuple[str, str]:
    runtime_url = os.getenv("TEST_DATABASE_URL", "").strip()
    migration_url = os.getenv("TEST_MIGRATION_DATABASE_URL", "").strip()
    if not runtime_url or not migration_url:
        pytest.fail("BLOCKED: TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL must be set.")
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
async def auth_app_and_dbs() -> AsyncIterator[tuple[object, DatabaseManager, DatabaseManager]]:
    runtime_url, migration_url = _require_live_urls()
    _run_alembic(migration_url, "upgrade", "head")
    _run_alembic(migration_url, "downgrade", "base")
    _run_alembic(migration_url, "upgrade", "head")

    migrator_db = DatabaseManager(
        Settings(
            APP_ENV="test",
            TEST_DATABASE_URL=migration_url,
            TEST_MIGRATION_DATABASE_URL=None,
            DB_POOL_SIZE=1,
            DB_MAX_OVERFLOW=0,
        )
    )
    async with migrator_db.unscoped_session() as session:
        await session.execute(
            text(
                "TRUNCATE TABLE auth_audit_events, user_sessions, user_credentials, users CASCADE;"
            )
        )

    app_settings = Settings(
        APP_ENV="test",
        TEST_DATABASE_URL=runtime_url,
        TEST_MIGRATION_DATABASE_URL=migration_url,
        SESSION_SECRET=TEST_SECRET,
        SESSION_COOKIE_SECURE=False,
        SESSION_COOKIE_SAMESITE="lax",
        ALLOW_SELF_REGISTRATION=True,
        AUTH_RATE_LIMIT_MAX_ATTEMPTS=50,
    )
    app = create_app(app_settings)
    try:
        async with app.router.lifespan_context(app):
            yield app, migrator_db, app.state.db_manager
    finally:
        await migrator_db.dispose()


async def test_auth_lifecycle_password_hashing_sessions_csrf_and_isolation(
    auth_app_and_dbs: tuple[object, DatabaseManager, DatabaseManager],
) -> None:
    app, migrator_db, app_db = auth_app_and_dbs

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Unauthenticated API access rejected
        assert (await client.get("/api/v1/auth/me")).status_code == 401
        assert (await client.get("/api/v1/auth/sessions")).status_code == 401

        # 2. Privilege escalation fields in registration payload rejected (422 extra=forbid)
        esc_res = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "attacker@campus.edu",
                "full_name": "Attacker",
                "password": "ValidPassword1234!",
                "role": "university_admin",
                "tenant_id": str(uuid.uuid4()),
            },
        )
        assert esc_res.status_code == 422

        # 3. Register User A cleanly; verify cookie security flags and no hash leakage
        reg_a = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "  Alice@Campus.EDU ",
                "full_name": "Alice Identity",
                "password": "AliceSecurePass2026!",
            },
        )
        assert reg_a.status_code == 201
        reg_a_body = reg_a.json()
        assert reg_a_body["email"] == "alice@campus.edu"
        assert reg_a_body["tenant_id"] is None
        assert reg_a_body["membership_status"] == "none_assigned"
        assert "password" not in reg_a.text
        assert "token_hash" not in reg_a.text

        set_cookie_headers = reg_a.headers.get_list("set-cookie")
        session_cookie_hdr = next(h for h in set_cookie_headers if "campusos_session=" in h)
        assert "httponly" in session_cookie_hdr.lower()
        assert "samesite=lax" in session_cookie_hdr.lower()
        raw_token_a1 = client.cookies.get("campusos_session")
        raw_csrf_a1 = client.cookies.get("campusos_csrf")
        assert raw_token_a1 and raw_csrf_a1

        # 4. Duplicate normalized email rejected (409)
        dup_res = await client.post(
            "/api/v1/auth/register",
            json={
                "email": "ALICE@campus.edu",
                "full_name": "Duplicate Alice",
                "password": "AnotherSecurePass2026!",
            },
        )
        assert dup_res.status_code == 409

        # 5. Verify no plaintext password or raw token stored in PostgreSQL
        async with app_db.unscoped_session() as db_s:
            cred_hash = (
                await db_s.execute(
                    text(
                        "SELECT password_hash FROM user_credentials uc "
                        "JOIN users u ON u.id = uc.user_id WHERE u.email = 'alice@campus.edu'"
                    )
                )
            ).scalar_one()
            assert cred_hash.startswith("$argon2id$")
            assert "AliceSecurePass2026!" not in cred_hash

            stored_token_hash = (
                await db_s.execute(text("SELECT token_hash FROM user_sessions"))
            ).scalar_one()
            assert stored_token_hash == hash_secret_token(raw_token_a1, TEST_SECRET)
            assert stored_token_hash != raw_token_a1

            # Verify campusos_app cannot UPDATE or DELETE auth_audit_events (append-only)
            with pytest.raises(ProgrammingError):
                await db_s.execute(text("DELETE FROM auth_audit_events"))

        # 6. Signing in globally does NOT grant access to tenant-scoped endpoints
        tenant_attempt = await client.get(
            "/api/v1/tenants/current/settings",
            headers={"X-Tenant-ID": str(uuid.uuid4())},
        )
        assert tenant_attempt.status_code == 403

        # 7. CSRF protection on state-changing routes
        no_csrf_logout = await client.post("/api/v1/auth/logout")
        assert no_csrf_logout.status_code == 403

        bad_csrf_logout = await client.post(
            "/api/v1/auth/logout",
            headers={"X-CSRF-Token": "forged-csrf-token"},
        )
        assert bad_csrf_logout.status_code == 403

        # 8. Logout invalidates session and rejects subsequent /me
        good_logout = await client.post(
            "/api/v1/auth/logout",
            headers={"X-CSRF-Token": raw_csrf_a1},
        )
        assert good_logout.status_code == 200
        client.cookies.clear()
        client.cookies.set("campusos_session", raw_token_a1, domain="test.local")
        assert (await client.get("/api/v1/auth/me")).status_code == 401

        # 9. Generic authentication failures (wrong password & unknown email match identically)
        wrong_pw = await client.post(
            "/api/v1/auth/login",
            json={"email": "alice@campus.edu", "password": "WrongPassword123!"},
        )
        unknown_email = await client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@campus.edu", "password": "WrongPassword123!"},
        )
        assert wrong_pw.status_code == 401
        assert unknown_email.status_code == 401
        assert (
            wrong_pw.json()["detail"]
            == unknown_email.json()["detail"]
            == "Invalid email or password."
        )

        # 10. Session fixation resistance + valid login + second session creation
        client.cookies.set("campusos_session", "attacker-fixed-cookie", domain="test.local")
        login_a2 = await client.post(
            "/api/v1/auth/login",
            json={"email": "alice@campus.edu", "password": "AliceSecurePass2026!"},
        )
        assert login_a2.status_code == 200
        raw_token_a2 = login_a2.cookies.get("campusos_session")
        raw_csrf_a2 = login_a2.cookies.get("campusos_csrf")
        assert raw_token_a2 not in ("attacker-fixed-cookie", raw_token_a1, None)

        # Create another concurrent session for Alice via second client
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client2:
            login_a3 = await client2.post(
                "/api/v1/auth/login",
                json={"email": "alice@campus.edu", "password": "AliceSecurePass2026!"},
            )
            assert login_a3.status_code == 200
            raw_token_a3 = client2.cookies.get("campusos_session")

            # 11. Password change revokes ALL prior sessions and rotates current session token
            pw_change = await client.post(
                "/api/v1/auth/change-password",
                headers={"X-CSRF-Token": raw_csrf_a2 or ""},
                json={
                    "current_password": "AliceSecurePass2026!",
                    "new_password": "AliceRotatedPass2026!",
                },
            )
            assert pw_change.status_code == 200
            raw_token_a4 = client.cookies.get("campusos_session")
            raw_csrf_a4 = client.cookies.get("campusos_csrf")
            assert raw_token_a4 and raw_token_a4 not in (raw_token_a2, raw_token_a3)

            # Old session a2 and other device session a3 are both rejected now
            assert (await client2.get("/api/v1/auth/me")).status_code == 401
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as replay_client:
                replay_client.cookies.set("campusos_session", raw_token_a2 or "")
                assert (await replay_client.get("/api/v1/auth/me")).status_code == 401

            # New rotated session a4 works cleanly
            me_ok = await client.get("/api/v1/auth/me")
            assert me_ok.status_code == 200

        # 12. Register User B and verify user isolation across sessions
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client_b:
            reg_b = await client_b.post(
                "/api/v1/auth/register",
                json={
                    "email": "bob@campus.edu",
                    "full_name": "Bob Identity",
                    "password": "BobSecurePass2026!",
                },
            )
            assert reg_b.status_code == 201
            bob_session_id = reg_b.json()["active_session_id"]

            # Alice sees only Alice's sessions and cannot revoke Bob's session
            alice_sessions = (await client.get("/api/v1/auth/sessions")).json()["items"]
            assert all(s["id"] != bob_session_id for s in alice_sessions)
            assert all("token_hash" not in s and "csrf_token_hash" not in s for s in alice_sessions)

            cross_revoke = await client.delete(
                f"/api/v1/auth/sessions/{bob_session_id}",
                headers={"X-CSRF-Token": raw_csrf_a4 or ""},
            )
            assert cross_revoke.status_code == 404
            # Bob's session remains active
            assert (await client_b.get("/api/v1/auth/me")).status_code == 200

        # 13. Expired session rejection (simulate DB expiry)
        async with app_db.unscoped_session() as db_s:
            await db_s.execute(
                text("UPDATE user_sessions SET expires_at = :past WHERE token_hash = :th"),
                {
                    "past": datetime.now(UTC) - timedelta(minutes=5),
                    "th": hash_secret_token(raw_token_a4 or "", TEST_SECRET),
                },
            )
        assert (await client.get("/api/v1/auth/me")).status_code == 401

        # 14. Invalid forged session cookie rejected
        client.cookies.clear()
        client.cookies.set(
            "campusos_session", "completely-invalid-random-token", domain="test.local"
        )
        assert (await client.get("/api/v1/auth/me")).status_code == 401
