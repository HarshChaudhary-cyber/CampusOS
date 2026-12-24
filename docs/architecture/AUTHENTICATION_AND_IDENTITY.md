# CampusOS — Authentication & User Identity Architecture

> **Milestone**: `CAMPUSOS-006 — Secure Authentication and User Identity Foundation`  
> **Scope Boundary**: Global identity verification and server-side sessions only. Institutional membership, tenant assignment, departmental RBAC, OIDC SSO callbacks, and MFA live in dedicated upcoming milestones (`CAMPUSOS-007+`).

---

## 1. Identity vs. Authorization Separation

CampusOS separates **who the actor is** (Authentication) from **which university they belong to and what they may do** (Authorization):

| Concept | Implemented in `CAMPUSOS-006` | Architectural Responsibility |
| :--- | :--- | :--- |
| **`User`** (`users`) | **Yes** | Global person identity (`id`, normalized unique `email`, `full_name`, `status`, `email_verified`). |
| **`UserCredential`** (`user_credentials`) | **Yes** | Separated credential record (`provider_type="local_password"`, `password_hash` via Argon2id, `failed_attempts`, `locked_until`, `password_updated_at`). |
| **`UserSession`** (`user_sessions`) | **Yes** | Stateful server-side session (`token_hash`, `csrf_token_hash`, `expires_at`, `idle_expires_at`, `last_seen_at`, `revoked_at`, `revocation_reason`, truncated `ip_prefix`, `user_agent_summary`). |
| **`AuthAuditEvent`** (`auth_audit_events`) | **Yes** | Append-only privacy-conscious authentication audit log (`campusos_app` granted `SELECT, INSERT` only). |
| **Institutional Membership & RBAC** | **No (`CAMPUSOS-007+`)** | Binding a `User` to a `Tenant` (`tenant_id`) with scoped `RoleKey` assignments. |

Because institutional memberships are not implemented yet:
- Signing in globally sets `tenant_id = None` and `membership_status = "none_assigned"` on `/api/v1/auth/me`.
- Verified global login **never** grants access to tenant-scoped API routes (such as `GET/PUT /api/v1/tenants/current/settings`, which continue to fail closed with `403 TENANT_CONTEXT_REQUIRED`).
- Arbitrary client-supplied `role`, `tenant_id`, or `X-Tenant-ID` headers are ignored or rejected by Pydantic (`extra="forbid"`) and backend dependencies.

---

## 2. Database Schema & Least-Privilege Grants

Migration [20261224_0003_auth_identity_foundation.py](../../backend/alembic/versions/20261224_0003_auth_identity_foundation.py) creates:

- `users`: UUID PK, normalized `email` (`CHECK (email = lower(btrim(email)))`), `status` (`active | pending_verification | suspended | disabled`), `email_verified` boolean, UTC timestamps.
- `user_credentials`: UUID PK, FK `user_id -> users.id ON DELETE CASCADE`, extensible `provider_type` (`local_password | oidc`) + nullable `provider_subject` with partial unique index `(provider_type, provider_subject)` for future OIDC linking, `password_hash` (Argon2id PHC string), lockout tracking (`failed_attempts`, `locked_until`).
- `user_sessions`: UUID PK, FK `user_id -> users.id ON DELETE CASCADE`, `token_hash` (unique), `csrf_token_hash`, `expires_at`, `idle_expires_at`, `last_seen_at`, `revoked_at`, `revocation_reason`, `ip_prefix` (`/24` IPv4 or `/48` IPv6 prefix), `user_agent_summary` (truncated, sanitized).
- `auth_audit_events`: UUID PK, nullable `user_id -> users.id ON DELETE SET NULL`, `session_id`, `event_type`, `outcome` (`success | failure | revoked`), `failure_reason`, `ip_prefix`, `user_agent_summary`, `correlation_id`, `occurred_at`.

Explicit PostgreSQL grants for runtime role `campusos_app`:
- `users`, `user_credentials`, `user_sessions`: `SELECT, INSERT, UPDATE` (no `DELETE`, no schema DDL).
- `auth_audit_events`: `SELECT, INSERT` only (`UPDATE` and `DELETE` rejected by PostgreSQL).

---

## 3. Password & Session Security Mechanics

### 3.1 Password Security
- **Hashing**: `Argon2PasswordService` (`argon2-cffi` Argon2id), minimum 12 characters, maximum 128 characters. Plaintext passwords are never stored or logged.
- **Timing & Account-Enumeration Defense**: Login verifies against a pre-computed dummy Argon2id hash when an email does not exist, returning the identical `401 Invalid email or password.` response.
- **Brute-Force & Lockout**: Configurable sliding-window rate limiter (`AUTH_RATE_LIMIT_MAX_ATTEMPTS`, `AUTH_RATE_LIMIT_WINDOW_SECONDS`) plus per-credential temporary lockout (`AUTH_LOCKOUT_THRESHOLD`, `AUTH_LOCKOUT_SECONDS`).
- **Registration Policy**: Controlled by `ALLOW_SELF_REGISTRATION` (`true` in local dev default; configurable to `false` when onboarding relies on admin invitations or OIDC). Email verification state (`REQUIRE_EMAIL_VERIFICATION`, `pending_verification` / `email_verified`) is persisted, while outbound verification email delivery remains deferred until an email provider is configured.

### 3.2 Session & CSRF Security
- **Opaque Cryptographic Tokens**: 256-bit `secrets.token_urlsafe(32)` session and CSRF tokens; only HMAC-SHA256 digests (`SESSION_SECRET`) are stored in PostgreSQL (`user_sessions.token_hash` and `csrf_token_hash`).
- **HttpOnly Cookie Transport**: Session token travels exclusively in `campusos_session` (`HttpOnly`, `SameSite=Lax` default, `Secure=True` required in staging/production). Never stored in `localStorage`, `sessionStorage`, URLs, or React state.
- **Session Fixation & Rotation**: Every `/login` and `/register` creates a fresh session token; `/change-password` revokes all existing sessions for the user and issues a newly rotated session + CSRF cookie pair.
- **Idle & Absolute Expiry**: Enforced on every `require_authenticated_session` check against `SESSION_TTL_SECONDS` and `SESSION_IDLE_TIMEOUT_SECONDS`.
- **CSRF Protection**: State-changing authenticated endpoints (`/auth/logout`, `/auth/logout-all`, `DELETE /auth/sessions/{id}`, `/auth/change-password`) require `X-CSRF-Token` matching both `campusos_csrf` cookie and `user_sessions.csrf_token_hash` in constant time.
- **Fail-Closed Startup Guards**: `Settings` rejects default/short `SESSION_SECRET` and `SESSION_COOKIE_SECURE=False` when `APP_ENV` is `staging` or `production`.

---

## 4. Planned Future Authentication Extensions (Not Yet Implemented)

1. **OIDC / SSO (`Google Workspace`, `Microsoft Entra ID`)**: `user_credentials` already includes `(provider_type, provider_subject)` and `GET /api/v1/auth/policy` exposes `oidc_configured: false` until `OIDC_ISSUER_URL` / `OIDC_CLIENT_ID` and callback exchange verification are implemented.
2. **MFA (TOTP)**: Planned for privileged institutional roles (`platform_super_admin`, `university_admin`, `registrar`, `exam_controller`, finance staff) in `CAMPUSOS-007+`.
3. **Email Provider Integration**: Verification tokens and password reset emails require configuring an external transactional SMTP/SES/Postmark adapter via the PostgreSQL outbox pattern.
4. **Distributed Rate Limiter**: `InMemorySlidingWindowRateLimiter` is single-process only; multi-worker deployments require Redis or API-gateway rate limiting.
