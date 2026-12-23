# CampusOS — Implementation Architecture & Stack Validation

> **Status**: Architecture Validation (`CAMPUSOS-002`) — Documentation only; no code or migrations created yet.

This document validates the proposed technology stack, defines the **12-module Modular Monolith** architecture and dependency rules, specifies the **File Storage** and **Notification** pipelines, and consolidates the **Final Architecture Decision Register**.

---

## 1. Technology Stack Validation

CampusOS retains a **Modular Monolith** backend initially. Microservices are explicitly rejected at this stage due to transactional coupling across admissions, SIS, finance, and examinations.

| Layer / Tech | Why Appropriate | Advantages | Limitations | Alternatives Considered | Compatibility Concerns | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Next.js (App Router) + React + TypeScript** | Supports both public applicant portals (fast initial load) and the rich interactive Desktop Shell SPA with strict typing. | Huge ecosystem, code-splitting per Desktop app window, strong TypeScript DX, SSR/RSC for public portals. | App Router mental model (Server vs Client Components) requires discipline so Desktop Shell stays cleanly client-side. | Vite + React SPA (simpler, zero SSR server); Angular (heavier boilerplate). | Must separate Client-only Window Manager (`'use client'`) from SSR routes; generate types from FastAPI OpenAPI. | **Recommended** *(Desktop prototype pending)* |
| **Python 3.12+ / FastAPI / Pydantic v2** | High-velocity typed REST APIs, native async I/O, automatic OpenAPI 3.1 specs, strong ecosystem for PDF/CSV/Excel/future AI. | Clean DI for RBAC policies, strict DTO validation (`Pydantic v2`), fast OpenAPI → TypeScript generation. | Less opinionated project layout than Django; async SQLAlchemy requires disciplined session/transaction scoping. | NestJS (TypeScript full-stack parity—viable if team prefers single language); Django + DRF (weaker async + OpenAPI ergonomics). | Requires strict `ruff`/import-linter rules to enforce module boundaries; `asyncpg` + PgBouncer prepared-statement config needed. | **Needs Approval** *(Recommended default)* |
| **PostgreSQL 16+** | University records demand ACID transactions, complex relational joins, composite tenant keys, and Row-Level Security (RLS). | Native RLS, JSONB for configurable forms, `pg_trgm`/FTS for Universal Search, mature backup/PITR tooling. | Requires careful index ordering (`tenant_id` first) and pooling discipline (`PgBouncer`). | MySQL 8 (lacks native RLS); MongoDB (poor fit for double-entry fee ledgers & curriculum FKs). | Must pair with non-owner app DB role + `FORCE ROW LEVEL SECURITY`. | **Accepted** |
| **SQLAlchemy 2.0 (async) + Alembic** | Industry-standard Python ORM with explicit 2.0 typing, async session control, and deterministic schema migrations. | Fine-grained SQL control, composite FK support, clean migration history via Alembic. | Async lazy-loading footguns (`MissingGreenlet`); must use explicit `selectinload`/`joinedload`. | SQLModel (thinner abstraction over SQLAlchemy, less mature complex FK patterns); Raw `asyncpg` (too verbose across 12 modules). | Disable implicit lazy loading globally (`lazy="raise"`) in models to catch N+1 queries in tests. | **Recommended** |
| **REST API (`/api/v1`) + OpenAPI 3.1** | Predictable resource semantics, straightforward HTTP caching, easy endpoint-level RBAC auditing and file upload flows. | Works cleanly with RFC 9457 errors, idempotency headers, and generated TS clients. | Over-fetching/under-fetching on complex composite views (mitigated via dedicated view/summary DTOs). | GraphQL (harder per-field auth auditing, N+1 risk, overkill for ERP workflows); tRPC (locks backend to Node/TS). | Maintain strict DTO versioning; avoid breaking schema changes inside `/api/v1`. | **Accepted** |
| **Redis + ARQ / Dramatiq** *(Deferred until async workloads)* | Offloads bursty PDF generation (hall tickets/receipts), bulk emails/SMS, and malware scanning without blocking HTTP workers. | Lightweight compared to Celery/RabbitMQ; Redis also serves rate limiting & session revocation cache. | Adds another stateful runtime dependency if introduced before needed. | Celery + RabbitMQ (heavy ops); DB-only polling worker (sufficient for tiny MVP, hits lock contention under high concurrency). | Use **PostgreSQL Transactional Outbox** first; attach Redis + ARQ when PDF/email/AV queues warrant it. | **Recommended (Deferred to M3/M4)** |
| **S3-Compatible Object Storage (MinIO / S3)** | Isolates large PDFs/images (admissions docs, transcripts, receipts) from transactional database backups. | Stateless backend containers, pre-signed direct upload/download, lifecycle retention rules. | Requires quarantine bucket/prefix + malware scan pipeline before promoting user uploads. | DB `BYTEA` blobs (bloats DB/PITR); local disk (breaks horizontal scaling). | MinIO in Docker dev must match S3 pre-signed URL & CORS behavior in production. | **Accepted** |
| **Docker + Docker Compose** *(Dev only in MVP)* | Guarantees identical Postgres 16, MinIO, Python, and Node environments across developer machines before production DevOps phase. | Eliminates "works on my machine" drift for RLS, Alembic, and integration tests. | Container overhead on Windows/WSL2 if volumes are misconfigured. | Local native installs (high drift risk for Postgres RLS/MinIO). | Keep Compose strictly for local dev/CI integration testing; defer Kubernetes/IaC until app stabilizes. | **Recommended** |

---

## 2. Modular Monolith Architecture (All 12 Domains)

### 2.1 Structural Pattern Inside the Backend
Each business domain lives under `backend/app/modules/<module_name>/` with five strict internal layers:
- `router.py` — HTTP endpoints, Pydantic DTO binding, `require_permission(...)` dependencies.
- `schemas.py` — Request/response DTOs (no SQLAlchemy models leaked directly).
- `service.py` — Domain invariants, state machines, and audit emission.
- `repository.py` / `models.py` — Tenant-scoped SQLAlchemy 2.0 persistence.
- `contracts.py` — Public synchronous query/command interface & domain event schemas exposed to sibling modules.

### 2.2 Dependency Rules (Preventing Spaghetti & Circular Imports)
1. **Strict Acyclic Dependency Graph (DAG)**: Lower layers cannot import upper layers.
2. **No Cross-Module Table Joins on Private Tables**: Module A never imports Module B's `models.py` directly for mutations or ad-hoc joins; it calls Module B's `contracts.py` service or subscribes via the **Transactional Outbox** (`core.outbox`).
3. **Shared Kernel (`app/core/`)**: Only `core` primitives (`Tenant`, `UserContext`, `PolicyEngine`, `AuditService`, `OutboxEvent`, `StoragePort`) may be imported by all domain modules. `core` never imports any business module.
4. **CI Enforcement**: Automated import-linting (`import-linter` or AST check in CI) fails builds on forbidden cross-module model imports or cycles.

```mermaid
flowchart TB
    CORE["Shared Kernel: Auth, Tenant Context, RBAC Policy, AuditLog, Outbox, StoragePort"]
    
    M3["M3 Academics (Org, Courses, Rooms, Timetable)"]
    M7["M7 HR (Minimal Staff/Faculty Directory in MVP)"]
    M1["M1 Admissions"]
    M2["M2 SIS (Canonical Student Master)"]
    M6["M6 Finance Sub-Ledger"]
    M4["M4 Attendance"]
    M5["M5 Exams & Results"]
    M8["M8 Campus Facilities"]
    M9["M9 Placement & Career"]
    M10["M10 Student Support"]
    M11["M11 Research & Accreditation"]
    M12["M12 Comms, Workflows & BI"]

    M1 --> CORE
    M2 --> CORE
    M3 --> CORE
    M7 --> CORE

    M1 -->|"program catalog check"| M3
    M1 -->|"admission fee charge"| M6
    M1 -->|"promote applicant"| M2

    M2 -->|"program/term/section"| M3
    M3 -->|"faculty assignment"| M7
    M4 -->|"session roster"| M3
    M4 -->|"student ref"| M2

    M5 -->|"attendance eligibility"| M4
    M5 -->|"fee clearance check"| M6
    M5 -->|"exam courses & rooms"| M3
    M5 -->|"publish term progression"| M2

    M8 -->|"resident/borrower ref"| M2
    M8 -->|"post fines/hostel dues"| M6
    M9 -->|"verified CGPA/backlogs"| M5
    M9 -->|"career profile ref"| M2
    M10 -->|"student/advising ref"| M2
    M10 -->|"attendance risk flags"| M4
    M11 -->|"faculty/student/results/placement feeds"| M2
    M11 -->|"faculty count"| M7
    M11 -->|"placement stats"| M9

    M12 -.->|"consumes outbox events from all"| CORE
```

### 2.3 Detailed Specification of All 12 Modules

| # | Module | Core Responsibilities | Authoritative Entities | Main Services | API Boundary | Upstream Deps | Events Produced / Consumed | Must NOT Handle |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **1** | **Admissions (`admissions`)** | Admission cycles, schema forms, eligibility, doc verification, offers, promotion to Student. | `AdmissionCycle`, `Applicant`, `Application`, `ApplicationDocument` | `CycleService`, `ReviewService`, `EnrollmentPromotionService` | `/api/v1/admissions/*` | `core`, `M3` (Programs), `M6` (Fee confirm), `M2` (Create Student) | **Prod**: `ApplicationSubmitted`, `AdmissionApproved`, `ApplicantEnrolled`. **Cons**: `PaymentConfirmed` (M6). | Ongoing student progression, general ledger accounting, course registration. |
| **2** | **SIS (`sis`)** | Canonical student profile, IDs (incl. APAAR/ABC), guardian links, term progression, status transitions, alumni. | `Student`, `StudentGuardianLink`, `EnrollmentTerm`, `StudentDocument` | `StudentMasterService`, `ProgressionService`, `ClearanceService` | `/api/v1/students/*` | `core`, `M3` (Program/Term/Section) | **Prod**: `StudentEnrolled`, `StudentStatusChanged`, `StudentGraduated`. **Cons**: `ResultPublished` (M5). | Admissions marketing forms, marks calculation, fee payment processing. |
| **3** | **Academics (`academics`)** | Campuses, depts, programs, CBCS courses, prerequisites, offerings, sections, rooms, timetable conflict check & versioning. | `Campus`, `Department`, `Program`, `AcademicTerm`, `Course`, `CourseOffering`, `Section`, `Room`, `TimetableVersion`, `TimetableSession` | `CatalogService`, `RegistrationService`, `TimetableService`, `ConflictDetector` | `/api/v1/academics/*` | `core`, `M7` (Faculty IDs) | **Prod**: `TermActivated`, `CourseRegistered`, `TimetablePublished`. **Cons**: `LeaveApproved` (M7 Phase 2). | Session attendance logs, exam grading, HR leave balances. |
| **4** | **Attendance (`attendance`)** | Session marking tied to timetable, daily/course % calculation, post-lock maker-checker corrections, shortage alerts, CSV import. | `ClassSessionInstance`, `AttendanceRecord`, `AttendanceCorrectionRequest` | `SessionAttendanceService`, `CorrectionWorkflowService`, `ShortageEvaluator` | `/api/v1/attendance/*` | `core`, `M2`, `M3` | **Prod**: `AttendanceShortageDetected`, `AttendanceCorrected`. **Cons**: `TimetablePublished` (M3). | Biometric/facial capture (excluded), exam eligibility overrides, faculty payroll LOP calc. |
| **5** | **Exams & Results (`exams`)** | Exam cycles, eligibility checks (+ auditable overrides), hall tickets, seating, invigilation, marks entry, moderation, result publish, transcripts. | `ExamCycle`, `ExamRegistration`, `HallTicket`, `ExamSeatingAssignment`, `MarksEntry`, `ResultVersion` | `EligibilityService`, `HallTicketService`, `MarksModerationService`, `ResultPublishService` | `/api/v1/examinations/*` | `core`, `M2`, `M3`, `M4`, `M6`, `M7` | **Prod**: `HallTicketIssued`, `ResultPublished`, `ResultRevised`. **Cons**: `FeeCleared` (M6). | AI-initiated marks edits/approvals (forbidden), fee collection, timetable generation. |
| **6** | **Finance & Fees (`finance`)** | Fee structures, append-only student fee sub-ledger, gateway webhooks, manual receipts, concessions, refunds, Tally/Zoho export. | `FeeStructure`, `StudentFeeAccount`, `FeeLedgerEntry`, `PaymentTransaction` | `FeeBillingService`, `PaymentWebhookService`, `ReceiptService`, `AccountingExportService` | `/api/v1/finance/*` | `core`, `M2`, `M3` | **Prod**: `PaymentConfirmed`, `FeeCleared`, `FeeDueReminder`. **Cons**: `AdmissionOffered` (M1), `LibraryFinePosted`/`HostelAllotted` (M8). | Full enterprise double-entry GL, vendor payables, statutory GST/ITR tax filing. |
| **7** | **Faculty & HR (`hr`)** | Minimal faculty/staff directory (MVP); employee profiles, leave/substitutes, workload aggregation, payroll input export (Phase 2+). | `FacultyProfile` (MVP), `EmployeeProfile`, `LeaveRequest`, `PayrollInputBatch` | `DirectoryService`, `LeaveService`, `WorkloadAggregator` | `/api/v1/hr/*` | `core`, `M3` (Workload read) | **Prod**: `StaffLeaveApproved`. **Cons**: `TimetablePublished` (M3). | Student records, direct bank salary disbursement / tax filing engine. |
| **8** | **Facilities (`facilities`)** | Library circulation/fines, hostel allotment, transport routes/passes, lab equipment bookings, asset maintenance (Phase 2/3). | `LibraryItem`, `BookLoan`, `HostelRoom`, `HostelAllotment`, `TransportRoute`, `LabBooking`, `MaintenanceTicket` | `LibraryService`, `HostelService`, `MaintenanceService` | `/api/v1/facilities/*` | `core`, `M2`, `M6` (post dues/fines) | **Prod**: `FacilityFeeChargeRequested`, `NoDuesCleared`. **Cons**: `StudentStatusChanged` (M2). | Core classroom timetable scheduling (owned by M3), fee receipt collection. |
| **9** | **Placement (`placement`)** | Student career profiles, employers, eligibility-filtered jobs, drives, offers, placement stats (Phase 3). | `Employer`, `JobPosting`, `PlacementApplication`, `PlacementOffer` | `EligibilityFilterService`, `DriveService`, `PlacementAnalyticsService` | `/api/v1/placements/*` | `core`, `M2`, `M5` (verified CGPA) | **Prod**: `PlacementDriveAnnounced`, `OfferRecorded`. **Cons**: `ResultPublished` (M5). | Self-reported unverified CGPA overrides, academic degree awarding. |
| **10** | **Student Support (`support`)** | Helpdesk tickets, grievances, certificates, advising, strictly isolated counseling records, clubs/events (Phase 2/3). | `SupportTicket`, `GrievanceCase`, `CounselingCase` *(isolated ACL)*, `CertificateRequest` | `TicketService`, `GrievanceService`, `CounselingVaultService`, `CertificateService` | `/api/v1/support/*` | `core`, `M2`, `M4` (risk flags) | **Prod**: `TicketEscalated`, `CertificateIssued`. **Cons**: `AttendanceShortageDetected` (M4). | Exposing counseling notes to admins/faculty, exam marks appeals (owned by M5). |
| **11** | **Research & Dev (`research`)** | Grants, proposals, publications, patents/IP, PhD scholar milestones, NAAC/NIRF/AISHE reporting packs (Phase 2/3). | `ResearchProject`, `Publication`, `PatentIP`, `PhdMilestone`, `AccreditationExportRun` | `GrantService`, `PhdAdminService`, `StatutoryExportService` | `/api/v1/research/*` | `core`, `M2`, `M5`, `M6`, `M7`, `M9` | **Prod**: `AccreditationPackReady`. **Cons**: `ResultPublished`, `OfferRecorded`. | Mutating undergraduate course grades or student fee ledgers. |
| **12** | **Comms, Workflows & BI (`communications`)** | Notices, notification preferences/delivery, reusable approval workflows, document circulation, reports & audited exports. | `Notice`, `NotificationDelivery`, `WorkflowDefinition`, `WorkflowInstance`, `ExportJob` | `NoticeService`, `NotificationDispatcher`, `ApprovalEngine`, `ExportService` | `/api/v1/communications/*`, `/api/v1/reports/*` | `core` (consumes events from all modules) | **Prod**: `NotificationDispatched`, `ApprovalCompleted`. **Cons**: All domain outbox events. | Owning domain state machines (exams/fees enforce their own authoritative transitions). |

---

## 3. File Storage Lifecycle Architecture

Covers **Student documents**, **Admission documents**, **Faculty documents**, **Examination documents**, and **Institutional reports**:

1. **Private Storage Only**: All S3/MinIO buckets block public access (`BlockPublicAcls = true`). Every object key is strictly prefixed: `tenants/{tenant_id}/{module}/{entity_id}/{file_uuid}`.
2. **Upload & Quarantine Flow**:
   - Client requests upload intent → Backend checks RBAC + quota + allowed MIME types → Returns short-lived (5 min) pre-signed `PUT` URL targeting `quarantine/{tenant_id}/{file_uuid}`.
   - Upload completion callback / background scanner validates **magic bytes** (not just filename extension), file size cap (e.g., 10 MB per doc), rejects executable/HTML/SVG active content, and runs **ClamAV** malware scan.
   - Clean files move to `verified/{tenant_id}/...` with SHA-256 checksum recorded in `file_metadata`; infected/invalid files are purged and logged.
3. **Authorized Download Flow**:
   - Downloads never expose permanent S3 URLs. Backend verifies `(tenant_id, role, scope)` on `file_metadata`, logs access for sensitive categories (HR/Counseling/Bulk Reports), and returns a **60-second pre-signed `GET` URL** with `Content-Disposition: attachment` (or sandboxed separate-origin viewer).
4. **Retention & Deletion**:
   - Verified Student intake docs (`M2`), Official Exam transcripts/hall tickets (`M5`), and Fee receipts (`M6`) are marked **immutable / legal-hold**.
   - Rejected/expired draft admission files follow configurable tenant retention policies (e.g., purge after 180–365 days) aligned with DPDP minimization.

---

## 4. Notification & Outbox Architecture

### Evaluating the PostgreSQL Transactional Outbox Pattern
**Verdict**: **Accepted for MVP**.
- **Why**: Avoids introducing Kafka/RabbitMQ or distributed dual-write bugs. When `M5` publishes results or `M6` confirms a fee payment, it inserts domain state *and* an `outbox_events` row in the **same PostgreSQL ACID transaction**.
- **Execution**:
  - In early MVP, an in-process async task or lightweight worker polls `outbox_events` (`SKIP LOCKED`) to dispatch in-app notifications (stored in `notifications` table) and transactional emails (`SMTP`/`SES`).
  - As volume scales (1,000+ SMS/emails on result day), **Redis + ARQ** workers handle fan-out without altering domain code.
- **Channels & Preferences**:
  - **In-App**: Delivered via Notification Centre (polled or Server-Sent Events `/api/v1/communications/stream`).
  - **Email**: Enabled in MVP via `EmailProviderPort` (SES/SMTP).
  - **SMS (India DLT)**: Phase 2 optional `SmsProviderPort` requiring tenant-supplied TRAI DLT Entity/Template IDs.
  - **Preferences**: Users can mute non-mandatory alerts; **mandatory academic/legal notices** (exam schedules, fee due blocks, security/MFA alerts) cannot be opted out.
- **Reliability**: Exponential backoff retries (up to 5 attempts), idempotency keys per recipient+event, dead-letter status (`FailedPermanent`) visible to tenant IT admins, and `notification_deliveries` tracking (`Queued → Sent → Failed`).

---

## 5. Final Architecture Decision Register

| Decision | Recommendation | Reason | Risk | Status |
| :--- | :--- | :--- | :--- | :--- |
| **Backend Architecture** | Modular Monolith (`contracts.py` + Outbox) | ACID workflows across admissions, SIS, finance, and exams without microservice overhead. | Boundary erosion if developers bypass `contracts.py` (mitigate via CI import-linter). | **Recommended** |
| **Frontend Stack** | Next.js App Router + React + TypeScript | Supports public portals + rich interactive Desktop Shell with generated OpenAPI types. | Complex window state hurting occasional users if over-engineered. | **Recommended** |
| **Backend Stack** | Python 3.12+ / FastAPI / Pydantic v2 | Strong typing, async I/O, OpenAPI 3.1 generation, PDF/reporting & future AI ecosystem. | Team must enforce structure & async SQLAlchemy discipline. | **Needs Approval** |
| **Primary Database** | PostgreSQL 16+ (SQLAlchemy 2.0 + Alembic) | Relational integrity, ACID ledgers, native RLS, JSONB for configurable forms. | Pooling & index misconfiguration can bottleneck RLS queries. | **Accepted** |
| **Multi-Tenant DB Pattern** | Shared schema + `tenant_id` + PostgreSQL RLS + `SET LOCAL` | Operational scalability across tenants while adding DB-level defense-in-depth. | Connection-pool context leak if `SET LOCAL` or PgBouncer prepared statements misconfigured. | **Needs Approval** |
| **API Style** | REST `/api/v1` + OpenAPI 3.1 + RFC 9457 | Simple caching, clear RBAC auditing, predictable contracts. | Composite desktop widgets may require summary endpoints to avoid chattiness. | **Accepted** |
| **Auth & Sessions** | Monolith Argon2id + OIDC SSO + `HttpOnly` rotating sessions + MFA | Avoids per-MAU SaaS auth pricing for large student bodies; supports instant revocation. | Security-critical auth code requires rigorous testing and review. | **Needs Approval** |
| **Object Storage** | S3-compatible (MinIO dev / S3 prod) + AV quarantine | Keeps DB lean; enforces private pre-signed downloads. | Unscanned uploads or misconfigured CORS/MIME headers. | **Accepted** |
| **Async Jobs & Outbox** | PostgreSQL Outbox initially; Redis + ARQ when justified | Zero premature infrastructure while keeping reliable event delivery. | Polling outbox under heavy burst needs transition to Redis worker by M4/Phase 2. | **Recommended** |
| **Accounting Integration** | Student Sub-Ledger + Tally/Zoho export | Avoids rebuilding full double-entry GL / GST / vendor payables. | Universities without accounting software may still ask for broader ledger features. | **Accepted** |
| **Biometric Attendance** | Excluded from MVP & Phase 2 | Severe DPDP, privacy, consent, and hardware-lock-in risks. | Campuses using biometric gates must use CSV/API import initially. | **Accepted** |
| **Desktop Shell Complexity** | Prototype-validate before full windowing commitment | Validates whether Desktop OS UX improves back-office speed without hurting faculty/students. | Sunk frontend effort if faculty/students strongly reject floating windows. | **Needs Approval** |
| **CampusOS AI Assistant** | Architecture-ready only; implementation deferred post-MVP | Prevents AI permission leakage or unreliable mutations before core RBAC stabilizes. | Delayed AI marketing story, outweighed by safety & accuracy gains. | **Deferred** |
