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
- `SESSION_SECRET`: High-entropy placeholder for future session signing.

### Frontend (`frontend/.env.example`)
- `NEXT_PUBLIC_API_BASE_URL`: Backend REST base URL (default `http://localhost:8000/api/v1`).

---

## 3. Backend Setup & Commands (`backend/`)

### Install Dependencies
```powershell
cd "D:\Personal project\CampusOS\backend"
uv venv .venv --python 3.13
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
```
*(Or using standard Python: `py -3.13 -m venv .venv; .\.venv\Scripts\python.exe -m pip install -e ".[dev]"`)*.

### Run Backend Server
```powershell
cd "D:\Personal project\CampusOS\backend"
.\.venv\Scripts\uvicorn.exe app.main:app --reload --host 127.0.0.1 --port 8000
```
- Liveness: `http://127.0.0.1:8000/api/v1/health`
- Readiness: `http://127.0.0.1:8000/api/v1/ready`
- OpenAPI Docs: `http://127.0.0.1:8000/api/v1/docs`

### Run Backend Checks & Tests
```powershell
cd "D:\Personal project\CampusOS\backend"
.\.venv\Scripts\python.exe -m compileall app tests
.\.venv\Scripts\ruff.exe check app tests
.\.venv\Scripts\pytest.exe
```

### Run Database Migrations (When PostgreSQL Is Provisioned)
```powershell
cd "D:\Personal project\CampusOS\backend"
# Ensure MIGRATION_DATABASE_URL (or DATABASE_URL) is set in backend/.env
.\.venv\Scripts\alembic.exe upgrade head
```

---

## 4. Production Frontend Setup & Commands (`frontend/`)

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

## 5. Preserved UX Prototype (`prototype/`)

The `CAMPUSOS-003` desktop UX prototype remains isolated and runnable independently:
```powershell
cd "D:\Personal project\CampusOS\prototype"
npm install
npm run dev
```
