# CampusOS — System Architecture

## 1. Architectural Style: Modular Monolith First

CampusOS adopts a **Modular Monolith** backend architecture paired with a **TypeScript/React (Next.js)** desktop-shell frontend and a **PostgreSQL** relational core.

> [!IMPORTANT]
> **Why Not Microservices Initially?**
> CampusOS workflows are deeply transactional across domains (e.g., Admission confirmation → Student ID creation → Fee ledger posting; Attendance % + Fee dues → Exam eligibility). Microservices would introduce distributed transactions, network latency, schema duplication, and heavy DevOps overhead with zero early benefit. A **Modular Monolith** preserves strict internal package boundaries so individual high-load modules (e.g., Notifications or Exam PDF generation) can be extracted into separate workers/services later *only if* measured load justifies it.

---

## 2. High-Level System Architecture

```mermaid
flowchart TB
    subgraph Client["Browser Client (Next.js + React + TypeScript)"]
        Shell["CampusOS Desktop Shell (Window Manager, Dock, Launcher, Search)"]
        Mobile["Responsive Mobile Shell"]
        Apps["Domain Micro-Apps (Admissions, SIS, Academics, Attendance, Exams, Finance)"]
    end

    subgraph Edge["Edge / Reverse Proxy (TLS, WAF, Rate Limiting)"]
        Proxy["HTTPS / Ingress"]
    end

    subgraph Backend["CampusOS Modular Monolith (FastAPI / Python)"]
        Auth["Auth & Session Module"]
        Policy["RBAC + Scope + Tenant Policy Engine"]
        Audit["Immutable Audit Trail Service"]
        
        subgraph Domains["Isolated Domain Modules"]
            M1["M1 Admissions"]
            M2["M2 SIS"]
            M3["M3 Academics"]
            M4["M4 Attendance"]
            M5["M5 Exams & Results"]
            M6["M6 Finance Sub-Ledger"]
            M12["M12 Comms & Workflows"]
        end
        
        Jobs["Background Worker (ARQ/Dramatiq - when justified)"]
        AI["Future: Permission-Aware AI Copilot Gateway"]
    end

    subgraph Data["Data & Infrastructure"]
        PG[("PostgreSQL 16+ (Tenant-Scoped + RLS)")]
        OBJ[("S3-Compatible Object Storage (MinIO / S3)")]
        RED[("Redis (Rate Limits, Cache, Job Queue - when needed)")]
    end

    subgraph External["External Integrations (Adapters)"]
        Pay["Payment Gateways (Razorpay/Cashfree/PayU)"]
        Acc["Accounting Exports (TallyPrime / Zoho Books)"]
        Msg["Email (SMTP/SES) & DLT SMS"]
        IdP["University SSO (OIDC / Google / Entra ID)"]
    end

    Client --> Proxy --> Backend
    Domains --> Policy
    Domains --> Audit
    Domains --> PG
    Domains --> OBJ
    Jobs --> RED
    Jobs --> PG
    Jobs --> External
    Domains --> External
    AI -.-> Policy
```

---

## 3. Evaluation of the 14 Architectural Dimensions

### 3.1 Frontend & Backend Boundaries
- **Frontend**: Next.js (App Router), React, TypeScript. Serves the CampusOS Desktop Shell, window state manager (client-side + optional saved workspace prefs), and domain UI modules. Communicates strictly via versioned REST JSON APIs (`/api/v1/...`) with TypeScript types generated automatically from the backend OpenAPI specification.
- **Backend**: FastAPI (Python 3.12+) + Pydantic v2. Owns all business invariants, state machines, authorization, calculations (CGPA, attendance %, fee balances), PDF generation, and database transactions. **Zero business security or eligibility logic lives solely in the browser.**

### 3.2 Module Boundaries (Inside the Monolith)
Each product module resides in a dedicated backend package (e.g., `app/modules/admissions`, `app/modules/sis`, `app/modules/academics`, `app/modules/exams`, `app/modules/finance`) with explicit layers:
- `router.py` (HTTP/REST endpoints + policy dependencies)
- `schemas.py` (Pydantic request/response DTOs)
- `service.py` (domain business rules & state transitions)
- `models.py` / `repository.py` (SQLAlchemy persistence)
- `contracts.py` (public Python interface & domain events exposed to other modules)

**Boundary Rule**: Module A must never directly query or mutate Module B's private database tables. Cross-module interaction occurs through `contracts.py` service calls (in the same DB transaction when atomicity is required) or an internal **transactional outbox** event bus (for async side effects like notifications).

### 3.3 API Structure
- RESTful resource-oriented endpoints under `/api/v1/` (e.g., `/api/v1/tenants/{tenant_slug}/...` or tenant-resolved from authenticated host/session context—see ADR-005).
- Standardized error envelope (`code`, `message`, `details`, `correlation_id`) conforming to RFC 9457 / Problem Details style.
- Cursor or keyset/limit-offset pagination, explicit field filtering, and idempotency keys (`Idempotency-Key` header) on financial payments and admission promotions.

### 3.4 Database Organization
- **PostgreSQL 16+** as the single transactional store.
- **SQLAlchemy 2.0 (async)** + **Alembic** for explicit, versioned, forward-only schema migrations.
- Table organization uses domain table prefixes or PostgreSQL schemas per domain (`core`, `admissions`, `sis`, `academics`, `attendance`, `exams`, `finance`, `audit`) inside one database—enabling clean ownership while preserving ACID joins and foreign keys.

### 3.5 Authentication & Authorization
- **Authentication**: Email/institutional-ID + Argon2id password login, plus OIDC SSO adapter (Google Workspace / Microsoft Entra ID) for universities.
- **Sessions**: Short-lived access tokens + secure `HttpOnly; SameSite=Lax` rotating refresh tokens (or server-backed opaque sessions stored in Redis/DB for instant revocation). Mandatory MFA for privileged institutional roles (`university_admin`, `exam_controller`, `finance_staff`, `registrar`, `platform_super_admin`).
- **Authorization**: Centralized FastAPI dependency `require_permission(module, resource, action, scope_resolver)` evaluating:
  1. Tenant match (`actor.tenant_id == resource.tenant_id`)
  2. Role + Action (`View` / `Create` / `Edit` / `Approve` / `Delete`)
  3. Scope Binding (`Institution` / `Campus` / `Department` / `Program` / `Course` / `Section` / `Self`).

### 3.6 Multi-Tenant Architecture
- **Shared Database, Shared Schema with Mandatory `tenant_id` + PostgreSQL Row-Level Security (RLS)** (see ADR-005).
- Every request sets `SET LOCAL app.current_tenant_id = '<uuid>'` on the PostgreSQL connection/transaction before executing queries, ensuring even a missed `WHERE tenant_id = ...` filter in application code is blocked at the database engine level.
- Tenant resolution derives from subdomain (`<uni>.campusos.in`) or verified session context—never trusted blindly from an unvalidated client header.

### 3.7 File and Document Management
- Binary documents (admission marksheets, hall tickets, fee receipts, transcripts, circulars) are **never stored in PostgreSQL**.
- Stored in **S3-compatible object storage** (MinIO for local Docker dev; AWS S3 / Indian-region object store in production) under strict key prefixes: `tenants/{tenant_id}/{module}/{entity_id}/{uuid}`.
- **Upload flow**: Client requests short-lived pre-signed upload URL → file lands in `quarantine/` prefix → background check validates MIME/magic bytes, size limits, and malware scan (ClamAV) → promoted to clean bucket path. Downloads always use short-lived pre-signed URLs *after* backend RBAC verification.

### 3.8 Background Processing (Redis + Worker Only When Justified)
- Synchronous CRUD stays direct in FastAPI.
- **Background jobs** are introduced *only* for genuinely slow, bursty, or retryable tasks:
  - Bulk PDF generation (1,000+ hall tickets, receipts, grade cards).
  - Outbound Email / SMS notifications with retry & backoff.
  - Large CSV/XLSX institutional exports and malware scanning.
- **Implementation**: Start with a PostgreSQL-backed transactional outbox or lightweight **Redis + ARQ** worker once async workloads appear (avoiding heavy distributed Celery clusters in early MVP).

### 3.9 Notification Architecture
- Domain modules emit internal domain events (e.g., `ResultPublished`, `AttendanceShortageDetected`, `FeePaymentConfirmed`) into an outbox/notification dispatcher.
- Module 12 resolves target recipients, checks user preferences, logs in-app notifications in PostgreSQL (pushed to Desktop Notification Centre via polling or lightweight SSE/WebSocket), and dispatches Emails/SMS asynchronously via provider adapters.

### 3.10 Integration Architecture
- All external integrations sit behind **Port/Adapter interfaces** (`PaymentGatewayPort`, `AccountingExporterPort`, `SmsProviderPort`, `IdentityProviderPort`):
  - **Payments**: Razorpay / Cashfree / PayU adapters with HMAC webhook verification & reconciliation polling.
  - **Accounting**: Standardized voucher/ledger export format (Tally XML/CSV, Zoho Books CSV/API).
  - **Statutory**: Structured export mappers for AISHE, NIRF, NAAC, and ABC/NAD schemas.

### 3.11 Audit Logging
- Dedicated append-only `audit_logs` table (separate DB role without `UPDATE`/`DELETE` grants in production).
- Captures: `event_id`, `tenant_id`, `actor_user_id`, `actor_role`, `impersonated_by` (if JIT support), `action`, `resource_type`, `resource_id`, `before_state` (redacted PII where appropriate), `after_state`, `reason`, `ip_address`, `correlation_id`, `occurred_at`.
- Mandatory for: login/MFA events, role changes, admission approvals, attendance post-lock edits, exam marks/moderation/publication, fee adjustments/refunds, data exports, and future AI tool calls.

### 3.12 Testing Strategy
- **Unit Tests (`pytest` / Vitest)**: Domain state machines (exam workflow, fee ledger math, timetable conflict detection, CGPA calculation).
- **Authorization & Isolation Tests (Critical)**: Matrix tests verifying every role across all 12 modules and explicit cross-tenant breach tests with RLS active.
- **Integration Tests**: Real PostgreSQL container (`testcontainers` / Docker) testing Alembic migrations, transactions, and webhook idempotency.
- **End-to-End Tests (Playwright)**: Core student lifecycle inside the Desktop Shell and mobile views.

### 3.13 Scalability and Performance
- **Peak Windows**: Course registration opening, fee deadline day, and exam result declaration create sudden read/write spikes.
- **Mitigations**: Connection pooling (`PgBouncer` in production), composite indexes starting with `(tenant_id, ...)`, read-only caching (Redis) for immutable published timetables/results, pre-generated PDF caching in object storage, and rate limiting at the reverse proxy.

### 3.14 Future Deployment & DevOps Requirements
- **Local Development**: Docker & Docker Compose (`nextjs`, `fastapi`, `postgres`, `minio`, `redis` when async jobs active).
- **Production Path**: Containerized deployment (India data residency region such as `ap-south-1` Mumbai or MeitY-empaneled cloud), managed PostgreSQL with automated encrypted backups & PITR, CI/CD pipeline running linting, type checks, migration checks, SAST/dependency scans, and integration tests before deploy.

---

## 4. Future AI Assistant Architecture (Design Readiness Only)

The future **CampusOS AI Assistant** is **not** implemented in MVP, but architectural guardrails are established now:
1. **Strict Caller-Identity Execution**: AI tools invoke internal module read/query endpoints *as the authenticated user*—never using an elevated service account.
2. **Read-Only Default + Confirmation Gate**: AI may summarize schedules, flag timetable clashes, or explain pending approvals, citing exact record IDs. Any state-changing action (e.g., drafting a notice) requires explicit user confirmation.
3. **Hard Prohibition List**: AI has **zero tool bindings** to approve admissions, alter/publish exam marks, approve scholarships/refunds, or modify roles/permissions.
4. **Full Auditability**: Prompts, cited record IDs, and tool invocations are logged in `audit_logs`.
