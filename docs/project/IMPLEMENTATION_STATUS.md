# CampusOS — Implementation Status

> **Current Milestone**: `CAMPUSOS-005 — PostgreSQL Tenant Foundation and Isolation` *(Implementation complete; live PostgreSQL test execution **BLOCKED** until Docker Desktop / PostgreSQL is running locally)*  
> **Code Separation**: `frontend/` and `backend/` form the production foundation; `prototype/` remains an isolated UX reference.

---

## 1. Implemented vs. Planned Status Matrix

| Area | Implemented (`CAMPUSOS-004` + `CAMPUSOS-005`) | Planned / Not Yet Verified or Implemented |
| :--- | :--- | :--- |
| **PostgreSQL Dev Setup** | `docker-compose.yml` (`postgres:16-alpine` + persistent volume + healthcheck) and `backend/postgres/init/01-init-roles-and-dbs.sh` (`campusos_migrator` + `campusos_app` `NOBYPASSRLS` + `campusos` & `campusos_test` DBs). | Live execution blocked in current environment because Docker Desktop Linux engine (`dockerDesktopLinuxEngine`) is not running and local `psql` is absent. |
| **Database & Migrations (`backend/alembic/`)** | `Settings` role-separation validation (`DATABASE_URL` != `MIGRATION_DATABASE_URL` username), `20261223_0001_initial_tenant_foundation.py`, and follow-up `20261224_0002_tenant_isolation_and_settings.py` (drops redundant `ix_tenants_slug`, adds `tenants` check constraints, creates `tenant_profiles` & `tenant_settings` with composite FK + RLS). | Live `alembic upgrade head` / `downgrade base` / `upgrade head` execution against running PostgreSQL. |
| **Multi-Tenancy & RLS** | `DatabaseManager.tenant_session()` (`SELECT set_config('app.current_tenant_id', :tenant_id, true)` inside explicit `db_session.begin()`), `PERMISSIVE` role gate + `RESTRICTIVE` `FORCE ROW LEVEL SECURITY` policies, fail-closed `unscoped_session()`, `TenantSettingsService`, scoped `/api/v1/tenants/current/settings` endpoints (no public `/tenants` list), and 12-case `test_postgres_rls_isolation.py`. | **Live execution of `pytest -m postgres` against PostgreSQL with `campusos_app`**; future domain tables (`M1–M12`) and live PgBouncer testing. |
| **Auth & Authorization** | `RoleKey` (18 roles), `PermissionScope`, `PermissionAction`, `Argon2PasswordService`, fail-closed `require_authenticated_identity`, `validate_tenant_header_against_session`. | Login/logout endpoints, OIDC SSO integration, rotating `HttpOnly` session store, TOTP MFA, endpoint RBAC enforcement. |
| **Backend API (`backend/`)** | Python 3.13 / FastAPI / Pydantic v2, restricted CORS, structured JSON logging w/ correlation IDs, RFC 9457 error handlers, `GET /api/v1/health`, `GET /api/v1/ready`, scoped `GET/PUT /api/v1/tenants/current/settings`. | Domain routers (`/auth`, `/admissions`, `/students`, `/academics`, `/attendance`, `/examinations`, `/finance`, etc.). |
| **Frontend Shell (`frontend/`)** | Preserved Next.js App Router production shell (`CAMPUSOS-004`) with unauthenticated demo preview banner, MobileShell, Vitest + Playwright/axe E2E tests. | Real authenticated user state and all 12 domain UI apps. |
| **Prototype (`prototype/`)** | Preserved intact and runnable separately (`CAMPUSOS-003`). | Deprecated only after production `frontend/` absorbs validated UX workflows in `R1+`. |

---

## 2. Explicit Non-Claims & Verification Status

- **Live PostgreSQL RLS Verification (`BLOCKED`)**: Because Docker Desktop's engine daemon is not running and PostgreSQL is not installed on the current host, live SQL execution of RLS policies, role privilege checks, and Alembic reversibility has **not** run yet. Unit/API tests (`pytest -m "not postgres"`) do **not** prove live PostgreSQL RLS enforcement.
- CampusOS does **not** have live user authentication or authorization yet; demonstration workspace layouts in `frontend/` remain strictly unauthenticated previews.
- No Cloud/DevOps deployment (Terraform, Kubernetes, CI/CD cloud deploy) is started until application features stabilize.
