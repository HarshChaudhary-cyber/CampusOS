# CampusOS — Architecture Decision Records (ADRs)

Each decision below is explicitly labeled as **Proposed**, **Accepted**, or **Requiring Approval** so product owners and future engineers know what is settled versus open for validation.

---

## ADR-001: Modular Monolith Over Microservices
- **Status**: **Proposed** *(Strongly Recommended)*
- **Context**: CampusOS spans 12 modules with tightly coupled ACID workflows (admissions → SIS → finance → exams) built by a lean initial engineering team.
- **Decision**: Build a single deployable backend (**Modular Monolith**) with strict internal module boundaries (`contracts.py` + domain-prefixed schemas) and an internal outbox pattern.
- **Alternatives Considered**: Microservices from Day 1 (rejected: premature distributed complexity, dual-write failure modes, high DevOps overhead); Unstructured monolith (rejected: becomes "spaghetti" across 12 modules).
- **Consequences**: Fast local dev, single DB transactions, easy refactoring; requires disciplined CI module-import linting so modules don't bypass boundaries.

---

## ADR-002: Backend Framework — FastAPI (Python)
- **Status**: **Proposed** *(Requiring Final Team Confirmation)*
- **Context**: Need a strongly typed, maintainable REST backend supporting async I/O, rich validation, OpenAPI schema generation, PDF/CSV processing, and future Python AI integrations.
- **Decision**: Use **Python 3.12+ with FastAPI and Pydantic v2**.
- **Alternatives Considered**:
  - *NestJS (TypeScript)*: Strong monorepo type sharing with Next.js, great enterprise structure; viable alternative if team is purely TypeScript-focused.
  - *Django + DRF*: Batteries-included admin/ORM, but weaker async typing and OpenAPI ergonomics than FastAPI; synchronous ORM patterns can fight modern async workers.
- **Consequences**: FastAPI gives automatic OpenAPI → TypeScript client generation and clean dependency injection for RBAC; team must consciously enforce project structure (unlike Django's rigid defaults).

---

## ADR-003: Frontend Stack — Next.js + React + TypeScript
- **Status**: **Proposed**
- **Context**: CampusOS requires a highly interactive browser-based Desktop OS experience (multi-window dragging, resizing, workspaces, keyboard command palette) plus a responsive mobile shell.
- **Decision**: Use **Next.js (App Router), React, and TypeScript**, sharing API types generated from FastAPI OpenAPI schemas.
- **Alternatives Considered**: Vite + React SPA (simpler static hosting, less SSR overhead—still viable if SEO/SSR isn't needed for public admission portals); Angular (heavier boilerplate).
- **Consequences**: Next.js supports both public Applicant Admission pages (SSR/fast initial load) and the authenticated Desktop Shell SPA cleanly. Desktop windowing state remains client-managed.

---

## ADR-004: Database & Migration Stack — PostgreSQL + SQLAlchemy 2.0 + Alembic
- **Status**: **Proposed**
- **Context**: University records require strict relational integrity (foreign keys across students, courses, grades, and financial ledgers), ACID transactions, and Row-Level Security.
- **Decision**: Use **PostgreSQL 16+**, **SQLAlchemy 2.0 (async)**, and **Alembic** for schema migrations.
- **Alternatives Considered**: MongoDB/NoSQL (rejected: poor fit for relational academic curricula, double-entry fee ledgers, and multi-entity joins); Prisma/Drizzle (tied to Node/TS backend).
- **Consequences**: Rock-solid transactional integrity, native RLS support, JSONB available for configurable admission forms without sacrificing relational core.

---

## ADR-005: Multi-Tenant Isolation — Shared Schema + `tenant_id` + PostgreSQL RLS
- **Status**: **Requiring Approval** *(Recommended Default)*
- **Context**: SaaS universities require absolute tenant isolation while keeping operational maintenance manageable across dozens or hundreds of tenants.
- **Decision**: Shared database and shared schema with mandatory `tenant_id` on all institutional tables, enforced via **PostgreSQL Row-Level Security (RLS)** bound to session variables (`app.current_tenant_id`), alongside application-level repository scoping.
- **Alternatives Considered**:
  - *Schema-per-tenant*: Good logical isolation, but Alembic migrations across 100+ schemas become slow/fragile and connection pooling is harder.
  - *Database-per-tenant*: Strongest isolation (may still be offered as an enterprise single-tenant tier later), but prohibitive cost/ops for early SaaS.
- **Consequences**: Simple migrations and efficient pooling; requires strict automated CI tests proving RLS policies cover every new table.

---

## ADR-006: API Style — REST Initially Over GraphQL
- **Status**: **Accepted (Baseline)** *(Pending Stack Lock)*
- **Context**: Modules need predictable, cacheable, audit-friendly endpoints with clear authorization boundaries and file upload/download support.
- **Decision**: Use versioned **REST JSON APIs (`/api/v1/...`)** with OpenAPI 3.1 contracts.
- **Alternatives Considered**: GraphQL (risks N+1 query complexity, harder per-field authorization auditing, unnecessary overhead for structured ERP forms).
- **Consequences**: Easy HTTP caching, straightforward rate limiting, clear audit logging per endpoint.

---

## ADR-007: Authentication & Session Strategy
- **Status**: **Requiring Approval**
- **Context**: Desktop OS web apps hold multiple open windows concurrently; sessions must survive reloads securely while supporting instant revocation (e.g., compromised student/staff account) and university SSO.
- **Decision**: Use **centralized auth inside the monolith** supporting local Argon2id credentials + **OIDC SSO** (Google Workspace / Microsoft Entra ID), issuing `HttpOnly; Secure; SameSite=Lax` session/refresh cookies paired with short-lived access tokens and MFA (TOTP) for privileged roles.
- **Alternatives Considered**: Pure stateless long-lived JWT in `localStorage` (rejected: XSS token theft risk and difficult instant revocation); External commercial Auth SaaS only (Auth0/Clerk — adds per-MAU cost prohibitive for 10,000+ student universities).
- **Consequences**: Cost-effective for large student populations and full control over tenant-scoped RBAC claims; requires careful security review of auth module.

---

## ADR-008: Object Storage for Documents & Binary Assets
- **Status**: **Proposed**
- **Context**: Admissions documents, receipts, hall tickets, and transcripts can grow to terabytes and must never bloat transactional DB backups.
- **Decision**: Store all binary files in **S3-compatible object storage** (MinIO locally, S3/Indian-region cloud store in prod) accessed exclusively via backend-authorized, short-lived pre-signed URLs after malware/MIME validation.
- **Alternatives Considered**: Storing BLOBs in PostgreSQL or local container filesystem (both rejected: unscalable and breaks stateless containers).
- **Consequences**: Stateless backend containers and lean DB backups; adds upload-quarantine/scan workflow requirement.

---

## ADR-009: Background Jobs & Redis Introduced Only When Justified
- **Status**: **Proposed**
- **Context**: Over-engineering Kafka/RabbitMQ/Celery before async workloads exist slows MVP development.
- **Decision**: Defer **Redis + lightweight async worker (ARQ or Dramatiq)** until implementing async PDF batches, outbound email/SMS dispatch, and malware scanning; use PostgreSQL transactional outbox to guarantee reliable event delivery.
- **Alternatives Considered**: Immediate Kafka + Celery cluster (rejected: operational overkill for MVP).
- **Consequences**: Minimal early infrastructure; clean path to scale async workers without rewriting domain logic.

---

## ADR-010: Integrate External Accounting Instead of Building Full GL
- **Status**: **Accepted (Product Guardrail)**
- **Context**: Universities in India rely heavily on TallyPrime, Zoho Books, or institutional auditors expecting standard accounting software. Rebuilding GST, fixed assets, vendor payables, and statutory balance sheets would delay CampusOS by years.
- **Decision**: CampusOS owns the **Student Fee Sub-Ledger** (charges, concessions, payments, receipts, refunds) and exports structured accounting journals/vouchers to external accounting tools.
- **Consequences**: Faster time-to-value in Finance (Module 6); must validate exact Tally/Zoho export schemas during customer discovery.

---

## ADR-011: Strict Exclusion of Biometric/Facial Attendance in MVP & Phase 2
- **Status**: **Accepted (Privacy & Risk Guardrail)**
- **Context**: Biometric and facial recognition data constitute highly sensitive personal data with severe legal, consent, accuracy, and security risks under Indian privacy law (DPDP Act).
- **Decision**: Exclude native biometric/facial recognition capture until a dedicated legal, privacy (DPIA), and security assessment is completed and approved. Support manual faculty marking and optional CSV/card-swipe log imports instead.
- **Consequences**: Dramatically lowers pre-pilot legal/security exposure while delivering reliable digital attendance.
