# CampusOS — Implementation Status

> **Current Milestone**: `CAMPUSOS-004 — Production Application Foundation`  
> **Code Separation**: `frontend/` and `backend/` form the production foundation; `prototype/` remains an isolated UX reference.

---

## 1. Implemented vs. Planned Status Matrix

| Area | Implemented (`CAMPUSOS-004`) | Planned / Not Yet Implemented |
| :--- | :--- | :--- |
| **Frontend Shell (`frontend/`)** | Next.js App Router, strict TypeScript, CampusOS tokens (`#10182B`, `#2864E8`, `#8264E8`, `#F3F5FA`, `#FFFFFF`), Light/Dark/Auto theme, Reduced Motion, System Bar, Dock, App Launcher, Universal Search (`Ctrl+K`), Control Centre, WindowHost (min/max/close/left-right snap), MobileShell (`<768px`), Error/Loading states, `/workspace/[module]` routes, Vitest + Playwright/axe E2E tests. | Real authenticated user state, persisted user layouts, full drag/resize windowing, all 12 domain UI apps. |
| **Backend API (`backend/`)** | Python 3.13 / FastAPI / Pydantic v2, env config (`Settings`), restricted CORS, structured JSON logging w/ correlation IDs, RFC 9457 error handlers, `GET /api/v1/health`, `GET /api/v1/ready`, OpenAPI docs. | Domain routers (`/auth`, `/admissions`, `/students`, `/academics`, `/attendance`, `/examinations`, `/finance`, etc.). |
| **Database (`backend/alembic/`)** | SQLAlchemy 2.0 async engine/session lifecycle, naming conventions, initial Alembic migration `20261223_0001_initial_tenant_foundation.py` (`tenants` table). | Live PostgreSQL provisioning, `campusos_app` (`NOBYPASSRLS`) role setup, RLS policies, domain tables (`M1–M12`). |
| **Multi-Tenancy** | `TenantContext`, `TenantResolutionPort`, untrusted `X-Tenant-ID` header rejection guard (`validate_tenant_header_against_session`). | Live domain/session tenant resolution, `SET LOCAL app.current_tenant_id`, PgBouncer transaction pooling, negative RLS DB tests. |
| **Auth & Authorization** | `RoleKey` (18 roles), `PermissionScope`, `PermissionAction`, `Argon2PasswordService`, `AuthenticationBoundary` / `AuthorizationBoundary` protocols, fail-closed `require_authenticated_identity`. | Login/logout endpoints, OIDC SSO integration, rotating `HttpOnly` session store, TOTP MFA, endpoint RBAC enforcement. |
| **Prototype (`prototype/`)** | Preserved intact and runnable separately (`CAMPUSOS-003`). | Deprecated only after production `frontend/` absorbs validated UX workflows in `R1+`. |

---

## 2. Explicit Non-Claims

- CampusOS is **not** yet tenant-isolated in a live database until PostgreSQL RLS policies, restricted DB roles, and automated cross-tenant negative tests run against PostgreSQL.
- CampusOS does **not** have live user authentication or authorization yet; demonstration workspace layouts in `frontend/` are strictly unauthenticated previews.
- No Cloud/DevOps deployment (Terraform, Kubernetes, CI/CD cloud deploy) is started until application features stabilize.
