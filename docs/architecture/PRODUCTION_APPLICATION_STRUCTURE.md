# CampusOS — Production Application Structure

> **Milestone**: `CAMPUSOS-004 — Production Application Foundation`  
> **Important Separation**: The `prototype/` directory is preserved intact as an isolated UX reference. Production development lives strictly in `frontend/` and `backend/`.

---

## 1. Repository Layout

```text
CampusOS/
├── frontend/                              # Production Next.js App Router + React + TypeScript
│   ├── src/
│   │   ├── app/                           # App Router pages, layout, loading, error, /workspace/[module]
│   │   ├── shell/                         # DesktopShell, SystemBar, Dock, AppLauncher, UniversalSearch, ControlCentre, WindowHost, MobileShell
│   │   ├── apps/                          # Module registry & WorkspaceOverviewApp (future 12 micro-apps)
│   │   ├── components/ui/                 # ThemeProvider & StatusStates (Loading, Error, Empty, DemoBanner)
│   │   ├── lib/                           # Typed REST api-client & demo-only workspace layouts
│   │   └── types/                         # Strict TS interfaces for desktop & API contracts
│   ├── tests/
│   │   ├── unit/                          # Vitest + React Testing Library
│   │   └── e2e/                           # Playwright + axe-core browser tests
│   ├── .env.example
│   ├── package.json
│   ├── tsconfig.json
│   ├── vitest.config.ts
│   └── playwright.config.ts
├── backend/                               # Production FastAPI Modular Monolith (Python 3.12+/3.13)
│   ├── app/
│   │   ├── core/                          # config.py, logging.py, errors.py (RFC 9457), tenancy.py, security.py
│   │   ├── database/                      # base.py (SQLAlchemy 2.0), session.py (async pool & readiness)
│   │   ├── api/v1/                        # router.py, health.py (/api/v1/health, /api/v1/ready)
│   │   ├── modules/tenants/               # Minimal foundational Tenant model & contracts
│   │   └── main.py                        # FastAPI app factory, lifespan, restricted CORS, correlation IDs
│   ├── alembic/                           # Database migration environment & initial tenants migration
│   ├── tests/                             # pytest unit & API tests
│   ├── .env.example
│   ├── alembic.ini
│   └── pyproject.toml
├── prototype/                             # Preserved CAMPUSOS-003 UX prototype (isolated, sample data only)
├── docs/                                  # Product, Architecture, UI/UX, and Project governance docs
├── .gitignore
└── README.md
```

---

## 2. Frontend Architecture (`frontend/`)

- **Strict TypeScript (`strict: true`, `noUncheckedIndexedAccess: true`)** with clear boundaries between:
  - `src/shell/`: OS-style windowing, workspace routing (`General`, `Academics`, `Examinations`, `Finance`, `Reports`), keyboard search (`Ctrl+K`), Control Centre, and responsive `<768px` `MobileShell`.
  - `src/apps/`: Domain module manifests (`registry.ts`) and views (`WorkspaceOverviewApp.tsx`), plus dedicated App Router pages at `/workspace/[module]`.
  - `src/lib/api-client.ts`: Typed REST client probing `/api/v1/health` and `/api/v1/ready` cleanly with degraded/unreachable state handling.
- **Honest Demo Labeling**: Persona previews (`Student`, `Faculty`, `University Admin`) in `demo-workspaces.ts` display an explicit unauthenticated demonstration banner—no fake login or university database claims.

---

## 3. Backend Architecture (`backend/`)

- **FastAPI Modular Monolith**:
  - `app/core/config.py`: Pydantic `BaseSettings` loading environment variables, rejecting wildcard `*` CORS, masking `SecretStr` values, and separating `DATABASE_URL`, `MIGRATION_DATABASE_URL`, and `TEST_DATABASE_URL`.
  - `app/core/errors.py`: RFC 9457 Problem Details formatter (`correlation_id` included; stack traces/secrets never exposed).
  - `app/core/tenancy.py`: Defines `TenantContext`, `TenantResolutionPort`, and `validate_tenant_header_against_session()` which fails closed if a client attempts to establish tenant identity solely via `X-Tenant-ID`.
  - `app/core/security.py`: Defines the 18 `RoleKey` values, 9 `PermissionScope` levels, 5 `PermissionAction` primitives, `Argon2PasswordService`, `AuthenticationBoundary`, `AuthorizationBoundary`, and fail-closed `require_authenticated_identity()`.
- **Database Foundation (`app/database/` & `alembic/`)**:
  - SQLAlchemy 2.0 async engine (`pool_pre_ping=True`, configurable `statement_cache_size=0` for PgBouncer compatibility).
  - Initial migration `20261223_0001_initial_tenant_foundation.py` creates only the foundational `tenants` table. Full PostgreSQL RLS policies, `campusos_app` (`NOBYPASSRLS`) role setup, and business tables are scheduled for upcoming milestones.

---

## 4. Security Features Not Yet Implemented (Explicit Boundaries)

- Full user authentication flow (`POST /api/v1/auth/login`, OIDC SSO callbacks, rotating `HttpOnly` sessions, TOTP MFA).
- Database-enforced PostgreSQL Row-Level Security (`ENABLE/FORCE ROW LEVEL SECURITY`, `SET LOCAL app.current_tenant_id`, and negative cross-tenant RLS integration tests against live Postgres).
- Business domain endpoints (`/admissions`, `/students`, `/academics`, `/attendance`, `/examinations`, `/finance`).
- Object storage quarantine pipeline and PostgreSQL transactional outbox workers.
