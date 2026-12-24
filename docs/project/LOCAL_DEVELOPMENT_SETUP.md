# CampusOS — Local Development Setup (Windows PowerShell)

> **Important Note**: PostgreSQL is **optional** for running initial API liveness (`GET /api/v1/health`), backend unit tests, and the frontend Desktop Shell foundation. When PostgreSQL is not configured (`DATABASE_URL` empty), `GET /api/v1/ready` accurately reports `database: not_configured` (HTTP `503`).

---

## 1. Prerequisites

| Tool | Required Version | Notes |
| :--- | :--- | :--- |
| **Node.js & npm** | Node `20+` (verified on `v24.18.0`), npm `10+` | Required for `frontend/` and `prototype/`. |
| **Python** | Python `3.12+` (verified on `3.13.15` via `py -3.13` / `uv`) | Required for `backend/`. |
| **uv** *(Recommended)* or `venv`/`pip` | Latest `uv` or standard `pip` | Fast Python environment & package management. |
| **PostgreSQL** *(Optional in Foundation)* | PostgreSQL `16+` | Needed only when running Alembic migrations or testing live DB readiness (`ready` = `200`). |
| **Google Chrome** *(For E2E Browser Tests)* | Installed locally | Used by Playwright (`channel: "chrome"`). |

---

## 2. Environment Variables

Never commit real `.env` files or secrets. Copy `.env.example` templates locally when configuring values:

### Backend (`backend/.env.example`)
- `APP_ENV`: `development` | `test` | `staging` | `production`
- `CORS_ORIGINS`: JSON array of allowed origins (default `["http://localhost:3000","http://127.0.0.1:3000"]`; wildcard `*` rejected)
- `DATABASE_URL`: Async PostgreSQL runtime URL (`postgresql+asyncpg://<app_user>:<password>@localhost:5432/campusos`) — leave empty if DB is not provisioned yet.
- `MIGRATION_DATABASE_URL`: Separate privileged migrator URL used **only** by Alembic (`alembic upgrade head`).
- `TEST_DATABASE_URL`: Separate isolated test database URL.
- `SESSION_SECRET`: High-entropy HMAC secret (`>=32` characters required in staging/production; development placeholder never accepted in staging/production).
- `ALLOW_SELF_REGISTRATION`: Enables/disables `POST /api/v1/auth/register` (`true` by default for local development).
- `REQUIRE_EMAIL_VERIFICATION`: Tracks pending email verification state (outbound email delivery requires configuring an email provider).
- `SESSION_COOKIE_SECURE` / `SESSION_COOKIE_SAMESITE` / `SESSION_TTL_SECONDS` / `SESSION_IDLE_TIMEOUT_SECONDS`: Server-side cookie & expiry policy (`SESSION_COOKIE_SECURE=true` enforced in staging/production).
- `OIDC_ISSUER_URL` / `OIDC_CLIENT_ID`: Future institutional OIDC provider placeholders (OIDC login remains disabled until configured and callback verification is implemented).

### Frontend (`frontend/.env.example`)
- `NEXT_PUBLIC_API_BASE_URL`: Backend REST base URL (default `http://localhost:8000/api/v1`).

---

## 3. PostgreSQL Setup (Docker Compose Recommended)

CampusOS provides a reproducible local PostgreSQL 16 environment via [docker-compose.yml](../../docker-compose.yml) and [01-init-roles-and-dbs.sh](../../backend/postgres/init/01-init-roles-and-dbs.sh).

### Option A — Docker Desktop (Windows PowerShell)
1. Open **Docker Desktop** from the Windows Start Menu and wait until it reports **Engine running** (verifiable via `docker info`).
2. Start PostgreSQL from the repository root:
```powershell
cd "D:\Personal project\CampusOS"
docker compose up -d postgres
docker compose ps
```
The initialization script automatically provisions:
- Databases: `campusos` (development) and `campusos_test` (disposable test database).
- Roles: `campusos_migrator` (owns databases/tables for Alembic) and `campusos_app` (`NOSUPERUSER NOBYPASSRLS` least-privilege runtime role).

Set these local values in `backend/.env` (copy from `backend/.env.example`, never commit `.env`):
```env
DATABASE_URL=postgresql+asyncpg://campusos_app:campusos_local_app_pw@127.0.0.1:5432/campusos
MIGRATION_DATABASE_URL=postgresql+asyncpg://campusos_migrator:campusos_local_migrator_pw@127.0.0.1:5432/campusos
TEST_DATABASE_URL=postgresql+asyncpg://campusos_app:campusos_local_app_pw@127.0.0.1:5432/campusos_test
TEST_MIGRATION_DATABASE_URL=postgresql+asyncpg://campusos_migrator:campusos_local_migrator_pw@127.0.0.1:5432/campusos_test
```

### Option B — Local Native PostgreSQL (If Docker Is Unavailable)
If Docker Desktop cannot run on your machine:
1. Install PostgreSQL 16+ locally (Windows installer or `winget install PostgreSQL.PostgreSQL.16`).
2. Create `campusos_migrator` and `campusos_app` (`NOSUPERUSER NOBYPASSRLS`), plus `campusos` and `campusos_test` databases owned by `campusos_migrator`, mirroring `backend/postgres/init/01-init-roles-and-dbs.sh`.
3. Configure `backend/.env` using your local passwords and run Alembic + `pytest -m postgres`.

---

## 4. Backend Setup & Commands (`backend/`)

### Install Dependencies
```powershell
cd "D:\Personal project\CampusOS\backend"
uv venv .venv --python 3.13
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
```
*(Or using standard Python: `py -3.13 -m venv .venv; .\.venv\Scripts\python.exe -m pip install -e ".[dev]"`)*.

### Run Database Migrations (Requires Running PostgreSQL)
```powershell
cd "D:\Personal project\CampusOS\backend"
.\.venv\Scripts\alembic.exe upgrade head
```

### Run Backend Server
```powershell
cd "D:\Personal project\CampusOS\backend"
.\.venv\Scripts\uvicorn.exe app.main:app --reload --host 127.0.0.1 --port 8000
```
- Liveness: `http://127.0.0.1:8000/api/v1/health`
- Readiness: `http://127.0.0.1:8000/api/v1/ready` (`200 ready` when PostgreSQL is reachable)
- OpenAPI Docs: `http://127.0.0.1:8000/api/v1/docs`

### Run Backend Checks & Tests
```powershell
cd "D:\Personal project\CampusOS\backend"
.\.venv\Scripts\python.exe -m compileall -q app tests alembic
.\.venv\Scripts\ruff.exe format --check app tests alembic
.\.venv\Scripts\ruff.exe check app tests alembic
# Full backend suite (all 36 tests including live PostgreSQL RLS, auth, RBAC, Academics & Alembic reversibility):
$env:APP_ENV = "test"
$env:TEST_DATABASE_URL = "postgresql+asyncpg://campusos_app:campusos_local_app_pw@127.0.0.1:5432/campusos_test"
$env:TEST_MIGRATION_DATABASE_URL = "postgresql+asyncpg://campusos_migrator:campusos_local_migrator_pw@127.0.0.1:5432/campusos_test"
.\.venv\Scripts\pytest.exe -v
# Non-DB unit & API boundary tests only (no DB required):
.\.venv\Scripts\pytest.exe -m "not postgres" -v
# Live PostgreSQL isolation & auth security suite only (requires running PostgreSQL + TEST_* env vars):
.\.venv\Scripts\pytest.exe -m postgres -v
```

### Creating & Testing a Local Account
1. Start PostgreSQL (`docker compose up -d postgres`) and run `.\.venv\Scripts\alembic.exe upgrade head` inside `backend\`.
2. Start the FastAPI server on `http://localhost:8000` (match `localhost` with Next.js so `HttpOnly` and CSRF cookies share the host):
```powershell
cd "D:\Personal project\CampusOS\backend"
.\.venv\Scripts\uvicorn.exe app.main:app --reload --host localhost --port 8000
```
3. Start the Next.js frontend on `http://localhost:3000` (`npm run dev` inside `frontend\`).
4. Visit `http://localhost:3000` (redirects to `/login`), click **Create account →** (`/register`), and register a user (minimum 12-character password). Visit `/account` or click **Account & Security** to inspect active sessions and change your password.
5. **Bootstrap First Tenant & Institutional Admin (Restricted CLI, No Open Endpoint)**:
   With `DATABASE_URL` and `MIGRATION_DATABASE_URL` set in `backend\.env`, run:
```powershell
cd "D:\Personal project\CampusOS\backend"
.\.venv\Scripts\python.exe -m app.cli.bootstrap create-tenant --slug sample-uni --name "Sample University"
.\.venv\Scripts\python.exe -m app.cli.bootstrap grant-university-admin --email admin@sample.edu --slug sample-uni
# Optional platform super-admin assignment (isolated from university tenant data):
.\.venv\Scripts\python.exe -m app.cli.bootstrap grant-platform-super-admin --email ops@campusos.in
```
   Refresh the UI (or open **Institutions & Access**), select **Sample University**, and invite additional users (outbound email delivery is not configured yet, so development returns `invitation_token_dev_preview` once on creation).

---

## 5. Production Frontend Setup & Commands (`frontend/`)

### Install Dependencies
```powershell
cd "D:\Personal project\CampusOS\frontend"
npm install
```

### Run Frontend Development Server
```powershell
cd "D:\Personal project\CampusOS\frontend"
npm run dev
```
Open `http://localhost:3000`.

### Run Frontend Quality, Unit & Browser Tests
```powershell
cd "D:\Personal project\CampusOS\frontend"
npm run lint
npm run typecheck
npm run test
npm run build
npm run test:e2e
```

---

## 6. Preserved UX Prototype (`prototype/`)

The `CAMPUSOS-003` desktop UX prototype remains isolated and runnable independently:
```powershell
cd "D:\Personal project\CampusOS\prototype"
npm install
npm run dev
```
