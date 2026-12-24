# CampusOS — Implementation Status

> **Current Milestone**: `CAMPUSOS-005R — Live PostgreSQL Verification and Security Gate` (**BLOCKED** on Docker Desktop engine startup in non-interactive session)  
> **Code Separation**: `frontend/` and `backend/` form the production foundation; `prototype/` remains an isolated UX reference.

---

## 1. Implemented vs. Verified Status Matrix

| Area | Implemented (`CAMPUSOS-004` + `CAMPUSOS-005`) | Live Verification Status (`CAMPUSOS-005R`) |
| :--- | :--- | :--- |
| **PostgreSQL Dev Setup** | `docker-compose.yml` (`postgres:16-alpine` + persistent volume + healthcheck) and `backend/postgres/init/01-init-roles-and-dbs.sh` (`campusos_migrator` + `campusos_app` `NOBYPASSRLS` + `campusos` & `campusos_test` DBs). | **BLOCKED**: `dockerDesktopLinuxEngine` pipe absent (`wsl -l -v`: `docker-desktop Stopped`; `com.docker.backend.exe` requires interactive Docker Desktop startup) and native `psql` not installed. |
| **Database & Migrations (`backend/alembic/`)** | `Settings` role-separation validation, `20261223_0001_initial_tenant_foundation.py`, and `20261224_0002_tenant_isolation_and_settings.py` (drops redundant `ix_tenants_slug`, adds check constraints, creates `tenant_profiles` & `tenant_settings` with composite FK + RLS). | **BLOCKED**: Live `alembic upgrade head` → `downgrade base` → `upgrade head` not executed against PostgreSQL yet. |
| **Multi-Tenancy & RLS** | `DatabaseManager.tenant_session()` (`set_config(..., true)` inside `begin()`), `PERMISSIVE` role gate + `RESTRICTIVE` `FORCE ROW LEVEL SECURITY`, `TenantSettingsService`, scoped `/api/v1/tenants/current/settings`, and 13-check `test_postgres_rls_isolation.py`. | **Unit/Boundary Verified (`23/23` non-DB tests passed)**; **Live PostgreSQL RLS Verification (`pytest -m postgres`) BLOCKED**. |
| **Auth & Authorization** | `RoleKey` (18 roles), `PermissionScope`, `PermissionAction`, `Argon2PasswordService`, fail-closed `require_authenticated_identity`, `validate_tenant_header_against_session`. | Login/logout endpoints, OIDC SSO integration, rotating `HttpOnly` session store, TOTP MFA, endpoint RBAC enforcement. |
| **Backend API (`backend/`)** | Python 3.13 / FastAPI / Pydantic v2, restricted CORS, structured JSON logging w/ correlation IDs, RFC 9457 error handlers, `GET /api/v1/health`, `GET /api/v1/ready`, scoped `GET/PUT /api/v1/tenants/current/settings`. | Domain routers (`/auth`, `/admissions`, `/students`, `/academics`, `/attendance`, `/examinations`, `/finance`, etc.). |
| **Frontend Shell (`frontend/`)** | Preserved Next.js App Router production shell (`CAMPUSOS-004`) with unauthenticated demo preview banner, MobileShell, Vitest + Playwright/axe E2E tests. | Real authenticated user state and all 12 domain UI apps. |
| **Prototype (`prototype/`)** | Preserved intact and runnable separately (`CAMPUSOS-003`). | Deprecated only after production `frontend/` absorbs validated UX workflows in `R1+`. |

---

## 2. Explicit Non-Claims & Verification Status

- **Live PostgreSQL RLS Verification (`BLOCKED`)**: Because Docker Desktop's engine daemon is not running and PostgreSQL is not installed on the current host, live SQL execution of RLS policies, role privilege checks, and Alembic reversibility has **not** run yet. Unit/API tests (`pytest -m "not postgres"`) do **not** prove live PostgreSQL RLS enforcement.
- CampusOS does **not** have live user authentication or authorization yet; demonstration workspace layouts in `frontend/` remain strictly unauthenticated previews.
- No Cloud/DevOps deployment (Terraform, Kubernetes, CI/CD cloud deploy) is started until application features stabilize.
