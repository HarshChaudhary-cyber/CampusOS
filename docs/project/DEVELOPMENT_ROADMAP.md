# CampusOS — Engineering Development Roadmap

This roadmap translates the [MVP & Product Roadmap](../product/MVP_AND_ROADMAP.md) and [System Architecture](../architecture/SYSTEM_ARCHITECTURE.md) into concrete engineering milestones with strict **verification gates**.

> [!NOTE]
> **Current Progress**: Platform Foundation (`CAMPUSOS-004`–`007`), Institutional Academic Foundation (`CAMPUSOS-008`/`008R`–`008V`), and **Admissions Domain Foundation (`CAMPUSOS-009`)** are implemented and verified against PostgreSQL 16 (see [Implementation Status](IMPLEMENTATION_STATUS.md) and [Admissions Foundation](../architecture/ADMISSIONS_FOUNDATION.md)). Next planned work (`CAMPUSOS-010+`) covers Admissions frontend integration, document quarantine uploads, fee-linked confirmation, and SIS Student promotion.

---

## 1. Phase Sequence Overview

```mermaid
flowchart LR
    M0["M0: Blueprint & Customer Discovery"] --> M1["M1: Core Platform, Auth, RLS & Desktop Shell"]
    M1 --> M2["M2: Admissions, SIS & Academic Core"]
    M2 --> M3["M3: Timetable, Attendance & Fee Sub-Ledger"]
    M3 --> M4["M4: Examination Engine, Results & Core Reports"]
    M4 --> M5["M5: MVP Hardening, Security Audit & Pilot Readiness"]
    M5 --> P2["Phase 2: HR, Library/Hostel, Helpdesk & Statutory Exports"]
    P2 --> P3["Phase 3: Placement, Research, Counseling & AI Copilot"]
```

---

## 2. Detailed Milestones & Verification Gates

### M0 — Blueprint, Discovery & ADR Sign-Off *(Current)*
- **Deliverables**: Complete 14-document blueprint, clickable Desktop Shell UX wireframe/prototype, 10–15 stakeholder discovery interviews ([Market Discovery](../product/MARKET_DISCOVERY.md)).
- **Verification Gate 0**:
  - Product owner approves open ADRs (`ADR-002`, `ADR-005`, `ADR-007`) and resolves blocking items in [Open Questions](OPEN_QUESTIONS_AND_ASSUMPTIONS.md).
  - Desktop Shell prototype validated with Registrar, Faculty, Finance, and Student representatives.

---

### M1 — Foundation: Monolith Skeleton, Auth, Tenant RLS & Desktop Shell
- **Scope**:
  - Docker Compose local environment (`Next.js`, `FastAPI`, `PostgreSQL`, `MinIO`).
  - CI pipeline (linting, type-checking, module boundary checks, pytest, Playwright).
  - `core` module: `Tenant`, `UserAccount`, `RoleAssignment`, PostgreSQL RLS session middleware, Argon2id auth + session cookies + MFA + `AuditLog`.
  - CampusOS Desktop Shell v1: System Bar, Dock, App Launcher, Window Manager (open/min/max/move/resize/snap), Workspaces, Control Centre (Light/Dark), Responsive Mobile Shell.
- **Verification Gate 1**:
  - Automated integration test proves **zero cross-tenant leakage** under PostgreSQL RLS.
  - RBAC matrix unit/API tests cover all 18 role keys and 7 scope levels.
  - Desktop Shell passes keyboard accessibility & mobile viewport tests.

---

### M2 — Academic Spine Part A: Admissions (M1) + SIS (M2) + Org/Catalog (M3)
- **Scope**:
  - Organizational hierarchy (`Campus → Department → Program → Curriculum → Course`) and `AcademicTerm`.
  - Configurable application forms, secure quarantine/pre-signed document upload, verification queue, admission approval, and atomic promotion to `Student` + `StudentID` generation.
  - Minimal `FacultyProfile` directory (`M7` stub) for academic assignment.
- **Verification Gate 2**:
  - End-to-end test: Applicant submits form + PDF → Staff verifies & approves → `Student` record created idempotently with zero duplicate entry.
  - Malicious file upload test (disguised MIME/oversized/SVG) rejected by quarantine pipeline.

---

### M3 — Academic Spine Part B: Timetable (M3) + Attendance (M4) + Finance Sub-Ledger (M6)
- **Scope**:
  - Course registration & sectioning, room inventory, manual/assisted timetable builder with **conflict detection** + versioning + publishing.
  - Session attendance marking tied to published timetable, maker-checker post-lock correction workflow, shortage alerts, CSV import.
  - Fee structures, append-only `FeeLedgerEntry`, payment gateway adapter (webhook signature + idempotency), manual receipt entry, PDF receipts, Tally/Zoho structured CSV export.
- **Verification Gate 3**:
  - Conflict detector blocks 100% of overlapping faculty, room, and section bookings.
  - Duplicate payment webhook replay produces zero double-credits.
  - Attendance shortage alert triggers accurately in Module 12 Notification Centre.

---

### M4 — Examination Engine (M5) & Core Analytics/Exports (M12)
- **Scope**:
  - Exam cycles, registration, automated M4 + M6 eligibility checks + auditable override, QR hall tickets, room seating & invigilation.
  - Assessment schemas, marks entry, second-reviewer verification, moderation, Controller approval, atomic result publication, PDF grade cards/transcripts.
  - Scoped notices, email notifications, core operational reports, and audited CSV/PDF exports.
- **Verification Gate 4**:
  - State machine rejects direct `Draft → Published` marks transitions or Faculty self-approval.
  - Complete end-to-end cohort lifecycle test runs from Admission to Published Semester Result & Term Promotion.

---

### M5 — MVP Security Hardening & Pilot Readiness
- **Scope**:
  - Load testing simulating peak admission/registration/result-day concurrency.
  - Backup & Point-in-Time Recovery (PITR) restore drill.
  - External/independent VAPT remediation and pre-pilot security checklist sign-off ([Security & Threat Model](../architecture/SECURITY_AND_THREAT_MODEL.md)).
- **Verification Gate 5 (Go-Live Gate)**:
  - All 9 pre-pilot security controls checked off; zero critical/high findings open.

---

### Post-MVP Releases (Summary)
- **Phase 2 (`M6–M8`)**: Admissions merit engine, revaluation/supplementary exams, NAD/ABC & AISHE/NIRF exports, Scholarships/refunds, Full HR/Leave/Workload (M7), Library & Hostel (M8), Student Helpdesk & Certificates (M10), Configurable workflow builder & SMS/WhatsApp (M12).
- **Phase 3 (`M9–M11`)**: Placement & Career (M9), Transport/Lab Equipment/Assets (M8), Restricted Counseling & Clubs (M10), Research/Grants/Patents/PhD (M11).
- **Future (`M12+`)**: Permission-aware CampusOS AI Assistant, validated mobile native apps, optional international localization packs.
