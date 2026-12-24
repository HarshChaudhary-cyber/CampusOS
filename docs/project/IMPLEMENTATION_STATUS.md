# CampusOS — Implementation Status

> **Current Milestone**: `CAMPUSOS-007 — Institutional Memberships, Scope-Aware RBAC and Authorization Foundation` (**Verified** against PostgreSQL 16.16)  
> **Code Separation**: `frontend/` and `backend/` form the production foundation; `prototype/` remains an isolated UX reference.

---

## 1. Implemented vs. Verified Status Matrix

| Area | Implemented (`CAMPUSOS-004` through `007`) | Verification Status & Remaining Scope |
| :--- | :--- | :--- |
| **PostgreSQL Dev Setup** | `docker-compose.yml` (`postgres:16-alpine` + persistent `campusos_pgdata` volume + healthcheck) and `backend/postgres/init/01-init-roles-and-dbs.sh` (`campusos_migrator` + `campusos_app` `NOBYPASSRLS` + `campusos` & `campusos_test` DBs). | **PASSED**: Docker `campusos-postgres` healthy (`PostgreSQL 16.16`); both DBs and roles verified. |
| **Database & Migrations (`backend/alembic/`)** | Migrations `20261223_0001` through `20261224_0004` (`tenants`, `tenant_profiles`, `tenant_settings`, `users`, `user_credentials`, `user_sessions`, `auth_audit_events`, `roles`, `permissions`, `role_permissions`, `departments`, `institutional_memberships`, `membership_invitations`, `membership_role_assignments`, `platform_role_assignments`, `authz_audit_events`). | **PASSED**: Live Alembic `upgrade head` (`20261224_0004`) -> `downgrade base` -> `upgrade head` verified on disposable `campusos_test`. |
| **Multi-Tenancy & RLS** | Transaction-local `set_config(..., true)`, `PERMISSIVE` role gate + `RESTRICTIVE` `FORCE ROW LEVEL SECURITY`, composite foreign keys (`fk_mra_tenant_membership`, `fk_user_sessions_active_tenant_membership`), least-privilege grants, and restricted self-discovery / hashed-token lookup RLS policies. | **PASSED**: Live `pytest -m postgres` cross-tenant R/W isolation, pooled connection reuse, rollback cleanup, `NOBYPASSRLS`/ownership/grants, and composite FK rejection verified. |
| **Authentication & Identity (`CAMPUSOS-006`)** | Separated `User`, Argon2id `UserCredential`, HMAC-SHA256 hashed `UserSession` (`HttpOnly` cookie + `X-CSRF-Token`), append-only `AuthAuditEvent`, lockout, and session rotation. | **PASSED**: Live PostgreSQL + unit auth security tests (`test_auth_unit_security.py`, `test_auth_postgres_security.py`). **Planned (`Future`)**: OIDC SSO callbacks, TOTP MFA, outbound email provider. |
| **Memberships & Scope-Aware RBAC (`CAMPUSOS-007`)** | Multi-institution memberships (`invited`/`pending_approval`/`active`/`suspended`/`revoked`), single-use hashed `MembershipInvitation`, 18 seeded roles + baseline permissions, deny-by-default `(User, Membership, Role, Permission, Scope, Resource)` evaluator (`PLATFORM`, `INSTITUTION`, `DEPARTMENT`, `COURSE`, `SELF`), server-verified `active_tenant_id` session context with instant revocation cleanup, `departments` scope anchor, and append-only `AuthzAuditEvent`. | **PASSED**: Unit evaluator (`test_rbac_unit.py`) and live PostgreSQL RBAC/RLS/audit suite (`test_rbac_postgres_security.py`). Domain business permissions (`M1–M12`), JIT support access, and MFA remain planned. |
| **Backend API (`backend/`)** | Python 3.13 / FastAPI / Pydantic v2, restricted CORS, correlation IDs, RFC 9457 error handlers, `/api/v1/auth/*`, `/api/v1/memberships*`, `/api/v1/roles`, `/api/v1/departments*`, `/api/v1/authz/check`, `/api/v1/tenants/current/*`, `/api/v1/platform/*`, plus operator CLI [bootstrap.py](../../backend/app/cli/bootstrap.py). | **PASSED**: Full `pytest -v` (`32/32` passed). Business module routers (`M1–M12`) remain planned (`CAMPUSOS-008+`). |
| **Frontend Shell (`frontend/`)** | Next.js App Router with `AuthProvider`, `ProtectedRoute`, `/login`, `/register`, `/account`, `/access`, authenticated `DesktopShell` + `MobileShell` showing active institution & role indicators, multi-institution context switcher, invitation acceptance, role-aware nav, `AccessDeniedState`, and admin Membership/Role/Department console. | **PASSED**: ESLint, `tsc --noEmit`, Vitest (`3/3`), `next build`, and Playwright Desktop + Mobile Chrome & `axe-core` WCAG 2.1 AA tests (`2/2`, API mocked at network route boundary). |
| **Prototype (`prototype/`)** | Preserved intact and runnable separately (`CAMPUSOS-003`). | Deprecated only after production `frontend/` absorbs validated UX workflows in `R1+`. |

---

## 2. Explicit Non-Claims & Remaining Scope

- **Scope Boundary**: Verification covers the foundational tenant, identity, membership, and RBAC/RLS layers and should **not** be read as full production security certification or regulatory/DPDP legal compliance.
- Business modules (`M1–M12`: Admissions, SIS, Academics, Attendance, Exams, Finance, HR, Facilities, Placement, Support, Research, Communications), OIDC SSO callbacks, privileged-role TOTP MFA, outbound email delivery, emergency impersonation, and JIT platform support grants are **not implemented yet**.
- Rate limiting (`InMemorySlidingWindowRateLimiter`) is single-process only; distributed Redis or edge rate limiting is required before multi-worker scaling.
- No Cloud/DevOps deployment (Terraform, Kubernetes, CI/CD cloud deploy) is started until application features stabilize.
