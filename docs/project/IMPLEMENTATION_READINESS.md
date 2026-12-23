# CampusOS — Implementation Readiness & MVP Vertical Slice Plan

> **Status**: `CAMPUSOS-002` Architecture Validation Complete — Ready for Pre-Coding Approvals (`Gate 0`).  
> **Application Code Status**: Not started (strictly out of scope for `CAMPUSOS-001` and `CAMPUSOS-002`).

---

## 1. First Complete End-to-End Vertical Slice (Release `V1` — Why Build This First?)

Rather than building isolated CRUD screens across all 12 modules, CampusOS **must first ship one thin, complete, production-grade vertical slice** proving the hardest architectural risks immediately:

### Selected Vertical Slice: **Tenant Setup & Auth → Admissions Intake → Student Enrollment → Course/Timetable → Session Attendance**

**Exact User Journey Executed End-to-End**:
1. `Platform Super Admin` provisions a University Tenant (`tenant_id`), `University Admin` logs in with MFA and configures 1 Campus, 1 Department, 1 Program, 1 Academic Term, and 1 Course + Room + Faculty profile.
2. `Applicant` submits an online application + PDF marksheet (quarantined & scanned in MinIO/S3).
3. `Registrar` verifies documents, approves admission, and promotes the applicant into an active `Student` with an auto-generated institutional ID (zero duplicate entry).
4. `Department Head` registers the student into a Section, publishes a conflict-checked Timetable session, and `Faculty` marks class Attendance inside the CampusOS Desktop Shell (and Mobile Shell).
5. `Student` logs into CampusOS, views their published timetable and live attendance % in their scoped workspace—while negative tests prove Tenant B and unrelated departments see zero records.

### Why This Vertical Slice First?
- **Proves Multi-Tenancy & RBAC Early**: Tests PostgreSQL RLS (`SET LOCAL`), composite `(tenant_id, id)` FKs, `campusos_app` (`NOBYPASSRLS`), and scope restrictions (`Department`, `Course`, `Self`) on real data before 100+ endpoints exist.
- **Proves Shared Data Ownership**: Validates the critical handoff `M1 Admissions → M2 SIS → M3 Academics → M4 Attendance` without duplicate data entry.
- **Tests Desktop Shell + Mobile Reality**: Validates whether faculty/students smoothly complete daily tasks inside the Desktop/Mobile shell before heavy investment in Exams & Finance UIs.
- **De-Risks File Pipeline & Outbox Early**: Exercises pre-signed S3 uploads, quarantine scanning, and `AuditLog` + `OutboxEvent` persistence from Week 1.

---

## 2. Independently Testable Implementation Sequence

| Release | Features Included | Dependencies | Key Deliverables | Acceptance Criteria | Testing Requirements | Primary Risks & Mitigations |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **R0: Pre-Code Discovery & Prototype** | Open ADR approvals, 10–15 university interviews, clickable Desktop Shell prototype. | None (`CAMPUSOS-002` docs). | Signed ADR register, UX prototype report, sample university rulebooks. | `>= 80%` prototype task completion; `OQ-T1..T5` and `OQ-P1..P5` decided. | Manual moderated UX usability sessions & keyboard dry run. | *Risk*: Skipping discovery locks wrong UX/Tally assumptions. *Mitigation*: Hard Gate 0 block. |
| **R1: Vertical Slice 1 (Platform + Intake + Academic Core + Attendance)** | Docker dev stack, `core` Auth/MFA/RLS/Audit/Outbox, Desktop Shell v1 + Mobile Shell, `M1` intake/promote, `M2` Student master, `M3` org/catalog/timetable+clash check, `M4` session attendance + corrections. | `R0` approvals. | Working vertical slice from Tenant Setup → Student Enrollment → Timetable → Attendance. | 100% RLS negative tests pass; Applicant promoted to Student with 0 duplicate input; Faculty marks attendance in `<= 3` clicks. | Unit, Postgres RLS negative suite, PgBouncer pool-leak test, RBAC matrix, File upload security, Playwright E2E, `axe-core` a11y. | *Risk*: Desktop window manager delays backend delivery. *Mitigation*: Ship maximized workspace + 2-pane split first if prototype flags friction. |
| **R2: Finance Sub-Ledger (`M6`) & Fee-Gated Enrollment** | Fee structures, append-only `FeeLedgerEntry` (`amount_paise`), gateway adapter + HMAC webhook, offline receipts, PDF receipt, Tally/Zoho CSV export, M1 fee-gate hook. | `R1` (`M1`, `M2`, `M3`, `core` Outbox/Storage). | End-to-end fee billing, online/offline payment, receipts, and accounting export. | Duplicate webhook delivers 0 double-credits; ledger balances reconcile to exact paise; zero deletions allowed. | Webhook replay/idempotency tests, integer ledger invariant tests, PDF SSRF/sandbox check. | *Risk*: Gateway/Tally schema mismatch. *Mitigation*: Validate export CSV/XML with Finance Officers in `R0`. |
| **R3: Examinations & Results (`M5`) + Core Comms (`M12`)** | Exam cycles, automated `M4`+`M6` eligibility + audited overrides, QR hall tickets, seating/invigilation, marks entry → verification → moderation → Controller approval → atomic publish, transcripts, scoped notices + Email outbox. | `R1` (`M4`), `R2` (`M6`). | Complete semester loop through published results and term progression. | `Draft → Published` bypass blocked 100%; AI has 0 mutation paths; 1,000-student result publish & PDF generation stays responsive. | State-machine negative tests, `k6` peak load test (result day + registration), outbox retry/DLQ tests. | *Risk*: Peak result-day DB/PDF saturation. *Mitigation*: Pre-signed S3 cached PDFs + Redis/ARQ worker enabled in R3. |
| **R4: MVP Hardening & Pilot Readiness** | Backup/PITR restore drills, performance tuning, external VAPT, DPDP institutional notice/retention config. | `R1–R3`. | Hardened MVP ready for controlled single-campus pilot (and ready for Cloud/DevOps deployment phase). | All 9 pre-pilot security controls in `SECURITY_AND_THREAT_MODEL.md` verified; 0 Critical/High VAPT issues. | Full regression, `k6` stress suite, PITR restore drill, third-party VAPT. | *Risk*: Operational/data-loss incident during first pilot. *Mitigation*: Strictly gate pilot on PITR drill + VAPT. |
| **R5: Phase 2 Expansion** | Revaluation/supplementary (`M5`), Scholarships/refunds (`M6`), Full HR/Leave/Workload (`M7`), Library & Hostel (`M8`), Helpdesk & Certificates (`M10`), AISHE/NIRF/NAAC/ABC exports (`M11`), SMS/Workflow engine (`M12`). | Stable `R4` MVP. | Operational campus expansion & Indian statutory export readiness. | Zero regression in MVP core; statutory exports validated against sample templates. | Per-module integration, RBAC matrix updates, migration/RLS CI checks. | *Risk*: Scope creep across 6 modules simultaneously. *Mitigation*: Release `M7/M8` and `M10/M11` as independent sub-waves. |
| **R6: Phase 3 & Future** | Placement (`M9`), Transport/Lab/Assets (`M8`), Restricted Counseling (`M10`), Research/Grants/PhD (`M11`), Permission-aware AI Assistant (`Future`). | `R5` + stabilized RBAC. | Full 12-module institutional OS. | Counseling ACL isolation verified; AI RAG enforces caller `(tenant_id, role, scope)` on every retrieval. | AI prompt-injection & cross-tenant RAG leakage red-team suite. | *Risk*: AI permission leak or hallucinated official data. *Mitigation*: Read-only citations + zero official write tools. |

---

## 3. Cross-Document Consistency Audit (`CAMPUSOS-001` → `CAMPUSOS-002`)

Reviewing all `CAMPUSOS-001` documents uncovered and resolved the following gaps and potential contradictions:

| Finding in `CAMPUSOS-001` | Resolution in `CAMPUSOS-002` |
| :--- | :--- |
| `SYSTEM_ARCHITECTURE.md` diagram showed only MVP modules (`M1–M6, M12`), omitting `M7–M11` boundaries. | `IMPLEMENTATION_ARCHITECTURE.md` now defines responsibilities, entities, APIs, dependencies, events, and exclusions for **all 12 modules** in an acyclic DAG. |
| `CONCEPTUAL_DATA_MODEL.md` lacked composite `(tenant_id, id)` FK rules, uniqueness constraints, and explicit status transition tables. | Updated `CONCEPTUAL_DATA_MODEL.md` with composite tenant-safe PK/FK constraints, unique keys, status state machines, and soft-delete vs. immutability policies. |
| `ADR-005` mentioned PgBouncer + RLS without addressing transaction-mode `SET LOCAL` outside-TX no-op and `asyncpg` prepared-statement hazards. | `MULTI_TENANCY_AND_DATA_ISOLATION.md` documents explicit `BEGIN...COMMIT` wrapping, `statement_cache_size=0`, `NOBYPASSRLS` roles, and 5 mandatory negative tests. |
| `DEVELOPMENT_ROADMAP.md` grouped `M1+M2+M3` before `M4` and `M6`, which could encourage horizontal layer building instead of a fast testable vertical slice. | `IMPLEMENTATION_READINESS.md` defines **Vertical Slice `R1`** (connecting Tenant Setup → Auth → Intake → SIS → Timetable → Attendance) as the first end-to-end milestone, followed by Finance (`R2`) and Exams (`R3`). |
| `API_DESIGN.md` and `TESTING_AND_QUALITY_STRATEGY.md` were missing as dedicated specifications. | Created complete `API_DESIGN.md`, `FRONTEND_DESKTOP_ARCHITECTURE.md`, and `TESTING_AND_QUALITY_STRATEGY.md`. |
| `MARKET_DISCOVERY.md` lacked direct official dates/details from PIB/MeitY/UGC/NAAC/Frappe/OpenEduCat/Ellucian. | Upgraded `MARKET_DISCOVERY.md` with verified dates (e.g., DPDP Act Aug 11, 2023; DPDP Rules Nov 14, 2025; Radhakrishnan Committee Binary/MBGL framework) and primary domain citations. |

---

## 4. Pre-Implementation Approval Checklist & DevOps Boundary

### Must Be Approved Before Writing Application Code
1. **Tech Stack Lock (`OQ-T1`)**: Approve Python 3.12+ / FastAPI / Pydantic v2 vs. NestJS.
2. **Multi-Tenancy Lock (`ADR-005` / `OQ-T2`)**: Approve Shared Schema + `tenant_id` + PostgreSQL RLS + PgBouncer transaction pooling.
3. **Auth Strategy Lock (`ADR-007`)**: Approve monolith Argon2id + OIDC SSO + `HttpOnly` rotating sessions + MFA.
4. **Desktop UX Scope (`OQ-P4`)**: Approve prototype-first validation before investing in full drag/resize/snap windowing.
5. **Initial Launch Integrations (`OQ-T4`, `OQ-T5`)**: Confirm primary Indian payment gateway adapter and Tally/Zoho export format target.

### Application Stabilization Before Cloud/DevOps Training
Per project goals, **CampusOS application code (`R1–R4`) must be completed, tested, and stabilized locally/in CI before beginning hands-on Cloud/DevOps production deployment training** (Terraform, Kubernetes/ECS, managed RDS/PgBouncer, WAF, observability stacks). Docker Compose serves strictly as a consistent local development and CI test harness during `R1–R4`.
