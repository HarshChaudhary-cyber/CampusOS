# CampusOS — Gate 0 Pre-Implementation Approval & Architecture Decision Review

> **Overall Gate 0 Status**: **IN PROGRESS — NOT YET PASSED**  
> **Reason**: Technical architecture is validated and the isolated Desktop Experience Prototype (`prototype/`) is built, **but** final user sign-off on core decisions (`Pending user approval`) and external university validation (`Pending university validation`) remain outstanding.

---

## 1. Architecture Decision Review

### 1.1 Backend Comparison: FastAPI (Python 3.12+) vs. NestJS (TypeScript)
**Recommended Default**: **Python 3.12+ with FastAPI and Pydantic v2** inside a **Modular Monolith**.

| Criterion | FastAPI + Pydantic v2 (Recommended) | NestJS (TypeScript Alternative) |
| :--- | :--- | :--- |
| **Maintainability** | Clean router/schema/service/repo modules; requires explicit `import-linter` rules in CI to prevent boundary drift. | Enforces Angular-inspired module DI structure out of the box, reducing structural drift for large teams. |
| **Developer Productivity** | Rapid endpoint authoring, concise Pydantic DTOs, minimal boilerplate. | Slightly more boilerplate (decorators, module wiring), very productive for TypeScript-first teams. |
| **Type Safety** | Strong runtime + static typing via Pydantic v2 & `mypy`/`pyright`; OpenAPI schema bridges cleanly to TS frontend. | Native end-to-end TypeScript type sharing with Next.js without an OpenAPI codegen step. |
| **API Generation** | First-class native OpenAPI 3.1 generation directly from route signatures and Pydantic models. | Requires `@nestjs/swagger` decorators alongside DTO classes. |
| **Testing** | Rich `pytest` + `httpx` + `testcontainers` ecosystem for RBAC matrices and PostgreSQL RLS tests. | Strong Jest/Vitest + Supertest integration ecosystem. |
| **Performance** | High async I/O throughput (`uvicorn`/`asyncpg`); CPU-bound PDF/CSV generation offloaded to workers. | High async I/O throughput (Node.js V8 event loop); CPU-bound PDF tasks also require workers. |
| **Future AI Integration** | **Decisive advantage**: native Python ecosystem (LLM SDKs, vector clients, evals, document parsing) without a separate AI microservice initially. | Typically requires calling external Python AI services or thinner JS wrappers later. |
| **Next.js Integration** | Clean boundary via versioned REST `/api/v1` + generated TypeScript client (`openapi-typescript`). | Shares monorepo types directly; still communicates over REST/HTTP. |

**Recommendation**: Adopt **Python 3.12+ / FastAPI / Pydantic v2** if the engineering team is comfortable maintaining dual-language (`Python` + `TypeScript`) tooling and wants seamless future AI/PDF/reporting integration. Select **NestJS** only if the team strongly prefers single-language TypeScript across backend and frontend.

### 1.2 Database & Multi-Tenancy Validation
**Recommended Default**: **PostgreSQL 16+ with Shared Schema, `tenant_id`, Composite `(tenant_id, id)` Keys, and Row-Level Security (RLS)** ([Multi-Tenancy & Data Isolation](../architecture/MULTI_TENANCY_AND_DATA_ISOLATION.md)).
- **Validated Controls**:
  - `SET LOCAL` (`set_config('app.current_tenant_id', :tid, true)`) strictly inside explicit `BEGIN...COMMIT` transactions.
  - `PgBouncer` transaction pooling with `asyncpg` `statement_cache_size=0` to prevent plan/session collisions.
  - `RESTRICTIVE` RLS policies using fail-closed `NULLIF(current_setting('app.current_tenant_id', true), '')::uuid` (returns 0 rows on missing context).
  - Strict role separation: `campusos_app` (`NOBYPASSRLS`) vs `campusos_migrator`, plus `FORCE ROW LEVEL SECURITY`.
  - Composite `(tenant_id, id)` foreign keys preventing cross-tenant relational links.
  - Five mandatory negative isolation tests (missing context, invalid context, cross-tenant IDOR, worker wrong tenant, pooled connection reuse).
- **Important Caveat**: **The database architecture is NOT claimed to be secure in practice until implemented and verified by the automated negative isolation suite and VAPT.**

### 1.3 Authentication Review
**Recommended Default** ([API Design](../architecture/API_DESIGN.md) & [Security & Threat Model](../architecture/SECURITY_AND_THREAT_MODEL.md)):
- `Argon2id` password hashing for local credentials.
- University **OIDC SSO** adapter (Google Workspace / Microsoft Entra ID).
- Secure `HttpOnly; Secure; SameSite=Lax` rotating session cookies (short-lived access + server-tracked revocation).
- Mandatory **TOTP MFA** for privileged roles (`platform_super_admin`, `university_admin`, `registrar`, `exam_controller`, `finance_staff`).

### 1.4 Frontend & Desktop Shell Review
**Recommended Default** ([Frontend Desktop Architecture](../architecture/FRONTEND_DESKTOP_ARCHITECTURE.md)):
- **Next.js App Router + React + TypeScript** with accessible reusable primitives.
- Strict separation between `src/shell/` (window manager, workspace router, mobile shell) and `src/apps/` (business modules).
- **Prototype Status**: Isolated clickable prototype implemented in `prototype/` for evaluation prior to committing full production windowing complexity.

---

## 2. Final Proposed Decision Register

> **Rule**: Statuses accurately reflect current reality; no user or university approval is fabricated.

| # | Decision | Recommended Choice | Alternative | Reason | Risk | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `D-01` | **Architecture Style** | Modular Monolith (`contracts.py` + Outbox) | Microservices from Day 1 | Preserves ACID transactions across admissions/SIS/finance/exams without distributed ops overhead. | Module boundary erosion if `import-linter` is not enforced in CI. | **Recommended** |
| `D-02` | **Backend Stack** | Python 3.12+ / FastAPI / Pydantic v2 | NestJS (TypeScript) | Clean OpenAPI 3.1 generation, async SQLAlchemy, strong reporting/PDF and future AI ecosystem. | Dual-language repo (`Python` + `TS`); async SQLAlchemy discipline required. | **Pending user approval** |
| `D-03` | **Primary Database** | PostgreSQL 16+ (SQLAlchemy 2.0 + Alembic) | MySQL 8 / MongoDB | Native RLS, composite keys, JSONB, mature ACID & PITR tooling. | Index/pooler misconfiguration degrades RLS query performance. | **Recommended** |
| `D-04` | **Multi-Tenant Isolation** | Shared Schema + `tenant_id` + PostgreSQL RLS (`SET LOCAL`) | Schema-per-tenant or DB-per-tenant | Scales migrations cleanly while adding DB-level defense-in-depth. | Connection-pool context leak if `SET LOCAL` or PgBouncer misconfigured. | **Pending user approval** |
| `D-05` | **Authentication & Sessions** | Monolith `Argon2id` + OIDC SSO + `HttpOnly` rotating sessions + MFA | Commercial per-MAU Auth SaaS (Auth0/Clerk) | Cost-effective for 10,000+ student universities; instant revocation & tenant-bound RBAC. | Auth implementation errors carry high severity; requires rigorous security tests. | **Pending user approval** |
| `D-06` | **Frontend Stack** | Next.js App Router + React + TypeScript | Vite + React SPA | Supports public applicant forms + code-split Desktop Shell with OpenAPI TS types. | RSC vs Client Component boundary mistakes if shell is not cleanly `'use client'`. | **Recommended** |
| `D-07` | **Desktop Shell Complexity** | Prototype-validated Desktop Shell (w/ Auto-Max + 2-Pane Split + MobileShell) | Traditional multi-tab web ERP | Solves multi-record cross-referencing fatigue for back-office staff while staying fast for students/faculty. | Floating windows may feel unnecessary for occasional users if quick actions are weak. | **Pending university validation** |
| `D-08` | **API Contract Style** | REST `/api/v1` + OpenAPI 3.1 + RFC 9457 | GraphQL | Clear endpoint RBAC auditing, caching, idempotency, and file flows. | Composite dashboards need summary endpoints to avoid chattiness. | **Recommended** |
| `D-09` | **Object Storage & Async Jobs** | S3-compatible (MinIO dev) + AV quarantine; Outbox → Redis/ARQ when justified | DB BLOBs; Celery + RabbitMQ Day 1 | Keeps DB lean and avoids premature distributed broker overhead. | Polling outbox must transition to Redis/ARQ before high-volume exam/email bursts. | **Recommended** |
| `D-10` | **Accounting Boundary** | Student Fee Sub-Ledger + TallyPrime/Zoho Export | Build full double-entry institutional GL | Accelerates MVP Finance delivery and matches Indian university audit practices. | Exact Tally/Zoho voucher schemas still need confirmation from Finance Officers. | **Pending university validation** |
| `D-11` | **Biometric / Facial Attendance** | Excluded from MVP & Phase 2 | Build native biometric/face capture | Avoids severe DPDP, consent, accuracy, and hardware lock-in liabilities. | Institutions with biometric gates must use CSV/API imports initially. | **Approved (Guardrail)** |
| `D-12` | **CampusOS AI Assistant** | Architecture-ready read-only guardrails only | Build AI copilot in MVP | Prevents permission leakage or unverified mutations before RBAC stabilizes. | Delayed AI marketing feature; safer and more accurate post-MVP. | **Deferred** |

---

## 3. Gate 0 Readiness Checklist

| Category | Current Status | Requirement to Clear Gate 0 |
| :--- | :--- | :--- |
| **Technical Architecture & Specs** | **Complete** (`CAMPUSOS-001` & `CAMPUSOS-002`) | User signs off on `D-02`, `D-04`, `D-05` (`Pending user approval`). |
| **Desktop UX Validation** | **Internal Prototype Built** (`prototype/`) | Conduct usability sessions using [University Discovery Interview Guide](../product/UNIVERSITY_DISCOVERY_INTERVIEW_GUIDE.md) (`Pending university validation`). |
| **Market Discovery** | **Desk Research + Interview Guide Ready** | Complete 10–15 stakeholder interviews across 3+ institutions (`Pending university validation`). |
| **Product Assumptions** | **Documented** (`OPEN_QUESTIONS_AND_ASSUMPTIONS.md`) | Validate target segment (`OQ-P1`), gateway (`OQ-T4`), and Tally/Zoho schema (`OQ-T5`). |
| **Security Prerequisites** | **Threat Model & CI Gate Spec Complete** | Enforce RLS negative suite, RBAC matrix, and pre-pilot controls during `R1–R4` (VAPT before live pilot). |

### Implementation Blockers (Must Clear Before Coding `R1`)
1. Explicit user approval of `D-02` (FastAPI), `D-04` (Shared Schema + RLS), and `D-05` (Monolith Auth + MFA).
2. Confirmation of Desktop Shell interaction direction (full floating windows vs. Auto-Maximize + 2-Pane Split default) after reviewing the prototype.
3. Completion of initial university stakeholder interviews (`R0`)—or explicit user decision to proceed with `R1` purely as a software-engineering portfolio build while commercial discovery runs in parallel.
