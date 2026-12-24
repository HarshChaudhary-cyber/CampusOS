# CampusOS

> **"One university. One connected platform. Complete institutional management."**

**CampusOS** is a greenfield, commercial-grade **University Management and Operations Platform** designed to unify academic, administrative, and campus operations inside a distinctive, browser-based **desktop operating environment**.

---

## Project Status

| Attribute | Current State |
| :--- | :--- |
| **Phase** | Phase 1 — Institutional Academic Foundation Hardened (`CAMPUSOS-008R` complete) |
| **Code Status** | Production `frontend/` (Next.js/TS + auth, RBAC & Academic Management UI) & `backend/` (FastAPI/SQLAlchemy/Alembic + PostgreSQL RLS + GiST overlap/active-year DB constraints + scope-aware RBAC + `/api/v1/academics/*`); isolated UX reference preserved in `prototype/` |
| **Target Market (Initial Hypothesis)** | Higher Educational Institutions (HEIs) in India, with multi-country localization readiness |
| **Architecture Style** | Modular Monolith (Proposed) with multi-tenant isolation |
| **Repository** | `https://github.com/HarshChaudhary-cyber/CampusOS.git` (`main`) |

---

## Product Vision Summary

Universities typically operate across disconnected "module islands"—one tool for admissions, spreadsheets for timetables, legacy forms for examinations, separate portals for fees, and manual registers for facilities. **CampusOS** replaces fragmented tools with:

1. **Connected Student & Academic Lifecycle**: Single source of truth from applicant intake to alumni records without duplicate data entry.
2. **CampusOS Desktop Experience**: A responsive, web-based desktop shell (System Bar, Dock, App Launcher, Multi-Window Manager, Workspaces, Campus Explorer, Universal Search) tailored for institutional productivity.
3. **Strict Backend Authorization**: Multi-tenant isolation, scope-aware RBAC, immutable audit trails for high-stakes actions (exams, finance), and DPDP-aware privacy controls.
4. **Future-Ready Intelligence**: Architecture prepared for a permission-aware AI assistant that respects institutional boundaries and never acts autonomously on official decisions.

---

## Documentation Index

### Product & Discovery
- [Product Vision](docs/product/PRODUCT_VISION.md) — Purpose, target personas, problem statements, value proposition, and differentiation hypotheses.
- [Product Requirements](docs/product/PRODUCT_REQUIREMENTS.md) — Functional requirements across all 12 modules and cross-cutting non-functional requirements.
- [User Roles & Permissions](docs/product/USER_ROLES_AND_PERMISSIONS.md) — 18 institutional roles, 7 permission scopes, RBAC matrix, and sensitive operation controls.
- [Core Workflows](docs/product/CORE_WORKFLOWS.md) — End-to-end connected workflows, state transitions, and shared data ownership.
- [MVP & Roadmap](docs/product/MVP_AND_ROADMAP.md) — MVP boundary, Phase 2/3/Future classification, dependencies, and acceptance goals.
- [Market Discovery](docs/product/MARKET_DISCOVERY.md) — Competitor analysis, Indian regulatory landscape, verified findings vs. hypotheses, and customer discovery plan.

### Architecture, Data & Security
- [Production Application Structure](docs/architecture/PRODUCTION_APPLICATION_STRUCTURE.md) — Actual `frontend/`, `backend/`, `prototype/`, and `docs/` layout and foundation boundaries.
- [System Architecture](docs/architecture/SYSTEM_ARCHITECTURE.md) — High-level system architecture, boundaries, and component overview.
- [Implementation Architecture](docs/architecture/IMPLEMENTATION_ARCHITECTURE.md) — Stack validation, 12-module Modular Monolith design, dependency rules, file/notification pipelines, and Final Decision Register.
- [Multi-Tenancy & Data Isolation](docs/architecture/MULTI_TENANCY_AND_DATA_ISOLATION.md) — Tenant context lifecycle, PostgreSQL RLS, PgBouncer pooling safety, DB roles, and negative isolation test suite.
- [Authentication & User Identity](docs/architecture/AUTHENTICATION_AND_IDENTITY.md) — Global user identity, separated Argon2id credentials, server-side `HttpOnly` sessions, CSRF enforcement, audit events, and OIDC readiness.
- [API Design](docs/architecture/API_DESIGN.md) — REST `/api/v1` conventions, RFC 9457 errors, auth vs. authz flow, idempotency, and initial endpoint inventory.
- [Architecture Decisions (ADRs)](docs/architecture/ARCHITECTURE_DECISIONS.md) — Detailed architecture decision records and evaluated alternatives.
- [Conceptual Data Model](docs/architecture/CONCEPTUAL_DATA_MODEL.md) — Core domain entities, composite tenant keys, status machines, and immutability/soft-delete rules.
- [Security & Threat Model](docs/architecture/SECURITY_AND_THREAT_MODEL.md) — Threat analysis, pre-pilot security controls, Indian DPDP Act alignment, and open risks.
- [Testing & Quality Strategy](docs/architecture/TESTING_AND_QUALITY_STRATEGY.md) — 11-layer test matrix, merge-blocking CI gates, and technical security vs. legal boundaries.

### UI / UX
- [CampusOS Desktop Experience](docs/ui-ux/CAMPUSOS_DESKTOP_EXPERIENCE.md) — Desktop OS shell concept, components, role defaults, theming, and mobile behavior.
- [Frontend Desktop Architecture](docs/architecture/FRONTEND_DESKTOP_ARCHITECTURE.md) — Separation of Desktop Shell from business micro-apps, intents, accessibility, and prototype-validation plan.

### Project Governance & Discovery
- [Implementation Status](docs/project/IMPLEMENTATION_STATUS.md) — Implemented foundation vs. planned modules and security features not yet active.
- [Local Development Setup](docs/project/LOCAL_DEVELOPMENT_SETUP.md) — Windows PowerShell prerequisites, environment variables, and run/test commands.
- [Development Roadmap](docs/project/DEVELOPMENT_ROADMAP.md) — Engineering milestones, dependency sequence, and verification gates.
- [Implementation Readiness](docs/project/IMPLEMENTATION_READINESS.md) — First end-to-end vertical slice, testable release sequence, consistency audit, and pre-coding approvals.
- [Gate 0 Approval](docs/project/GATE_0_APPROVAL.md) — Architecture decision review, Final Decision Register, and Gate 0 blockers.
- [Desktop Prototype Evaluation](docs/project/DESKTOP_PROTOTYPE_EVALUATION.md) — Internal UX/task evaluation of the isolated Desktop Shell prototype.
- [University Discovery Interview Guide](docs/product/UNIVERSITY_DISCOVERY_INTERVIEW_GUIDE.md) — Stakeholder interview questions and recording template.
- [Open Questions & Assumptions](docs/project/OPEN_QUESTIONS_AND_ASSUMPTIONS.md) — Unresolved product/technical decisions and commercial assumptions awaiting validation.

---

## Development Commands (Windows PowerShell)

Full instructions and environment details are in [Local Development Setup](docs/project/LOCAL_DEVELOPMENT_SETUP.md).

### Production Backend (`backend/`)
- `uv venv .venv --python 3.13; uv pip install --python .venv\Scripts\python.exe -e ".[dev]"` — Creates the Python virtualenv and installs FastAPI, SQLAlchemy 2.0, Alembic, Argon2, pytest, and Ruff.
- `.\.venv\Scripts\uvicorn.exe app.main:app --reload --host 127.0.0.1 --port 8000` — Starts the FastAPI API server (`/api/v1/health`, `/api/v1/ready`, `/api/v1/docs`).
- `.\.venv\Scripts\pytest.exe` — Runs backend unit, configuration, tenancy-boundary, auth-boundary, and API health/readiness tests.
- `.\.venv\Scripts\ruff.exe check app tests` — Lints and checks formatting/imports across backend Python code.
- `.\.venv\Scripts\alembic.exe upgrade head` — Applies PostgreSQL schema migrations (requires `MIGRATION_DATABASE_URL` or `DATABASE_URL`).

### Production Frontend (`frontend/`)
- `npm install` — Installs Next.js, React, TypeScript, Tailwind CSS, Vitest, and Playwright dependencies.
- `npm run dev` — Starts the production frontend foundation at `http://localhost:3000`.
- `npm run lint` — Runs ESLint checks on the frontend source and tests.
- `npm run typecheck` — Runs strict TypeScript (`tsc --noEmit`) verification.
- `npm run test` — Runs Vitest unit/component tests.
- `npm run build` — Compiles the optimized Next.js production build.
- `npm run test:e2e` — Runs Playwright headless Chrome & mobile E2E + `axe-core` accessibility tests.

---

## Desktop Experience Prototype (`prototype/`)

An **isolated, clickable UX prototype** from `CAMPUSOS-003` remains preserved in `prototype/` using sample data only, strictly separate from `frontend/` and `backend/`.

### Run Prototype Locally
```powershell
cd prototype
npm install
npm run dev
```

---

## Non-Goals for `CAMPUSOS-001` – `CAMPUSOS-004`

- Business modules (`Admissions`, `SIS`, `Academics`, `Attendance`, `Exams`, `Finance`, etc.), real authentication/MFA, and live PostgreSQL RLS enforcement are not implemented yet.
- The `frontend/` demo workspaces and `prototype/` app use demonstration/sample data only and do not connect to real university records.
- No prior codebase or assumptions from SyncShift are reused.
- No Cloud/DevOps production deployment (Kubernetes, Terraform) is started in this milestone.
