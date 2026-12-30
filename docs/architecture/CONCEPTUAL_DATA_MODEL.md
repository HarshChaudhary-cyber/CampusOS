# CampusOS — Conceptual Data Model (Refined)

This document defines canonical domain entities, module ownership, **primary/foreign keys, unique constraints, lifecycle state transitions, soft-delete vs. immutability policies**, and multi-tenant isolation rules. It remains conceptual—no SQL migrations or physical DDL are created in this milestone.

---

## 1. Universal Database & Integrity Invariants

1. **Composite Tenant-Safe Keys**:
   - Every tenant-owned table carries `tenant_id UUID NOT NULL REFERENCES core.tenants(id)`.
   - Primary keys or unique constraints follow `(tenant_id, id)` so **every foreign key is a composite `(tenant_id, ref_id)` constraint**. PostgreSQL physically prevents linking a record in Tenant A to a parent record in Tenant B.
2. **Audit Metadata**: All core tables include `created_at TIMESTAMPTZ NOT NULL`, `updated_at TIMESTAMPTZ NOT NULL`, `created_by UUID`, `updated_by UUID`.
3. **Soft Deletion vs. Strict Immutability Policy**:
   - **Never Hard-Delete Official Records**: `students`, `enrollment_terms`, `attendance_records`, `marks_entries`, `result_versions`, `fee_ledger_entries`, `payment_transactions`, and `audit_logs` prohibit `DELETE` at the application and policy level.
   - **Append-Only Ledgers & Logs**: `fee_ledger_entries`, `result_versions`, and `audit_logs` are strictly append-only; corrections create reversal entries (`Reversal`) or incremented `version_no`.
   - **Soft Delete (`deleted_at TIMESTAMPTZ NULL`)**: Permitted *only* for mutable non-official drafts (`admission_cycles` drafts, `draft` notices, unsubmitted `draft` applications, `draft` timetable versions).
4. **Financial Precision**: All monetary amounts use integer minor units (`amount_paise BIGINT`) paired with ISO currency (`CHAR(3)` default `'INR'`)—never floating-point types.

---

## 2. Conceptual Entity-Relationship Diagram (Core Spine)

```mermaid
erDiagram
    TENANT ||--o{ CAMPUS : owns
    TENANT ||--o{ USER_ACCOUNT : owns
    USER_ACCOUNT ||--o{ ROLE_ASSIGNMENT : holds
    TENANT ||--o{ DEPARTMENT : owns
    DEPARTMENT ||--o{ PROGRAM : offers
    PROGRAM ||--o{ COURSE : defines
    ACADEMIC_YEAR ||--o{ ACADEMIC_TERM : contains

    APPLICANT ||--o{ APPLICATION : submits
    ADMISSION_CYCLE ||--o{ APPLICATION : collects
    APPLICATION }o--|| PROGRAM : targets
    APPLICATION ||--o| STUDENT : promotes_idempotently

    STUDENT }o--|| USER_ACCOUNT : authenticates_via
    STUDENT }o--|| PROGRAM : enrolled_in
    STUDENT ||--o{ ENROLLMENT_TERM : progresses
    ENROLLMENT_TERM ||--o{ COURSE_REGISTRATION : registers

    COURSE ||--o{ COURSE_OFFERING : offered_as
    ACADEMIC_TERM ||--o{ COURSE_OFFERING : hosts
    COURSE_OFFERING ||--o{ SECTION : divided_into
    SECTION ||--o{ TIMETABLE_SESSION : scheduled_in
    ROOM ||--o{ TIMETABLE_SESSION : occupies
    FACULTY_PROFILE ||--o{ TIMETABLE_SESSION : teaches

    TIMETABLE_SESSION ||--o{ CLASS_SESSION_INSTANCE : realizes
    CLASS_SESSION_INSTANCE ||--o{ ATTENDANCE_RECORD : records
    STUDENT ||--o{ ATTENDANCE_RECORD : marked_in
    ATTENDANCE_RECORD ||--o{ ATTENDANCE_CORRECTION : amended_by

    STUDENT ||--|| STUDENT_FEE_ACCOUNT : owns
    STUDENT_FEE_ACCOUNT ||--o{ FEE_LEDGER_ENTRY : posts_append_only
    FEE_STRUCTURE ||--o{ FEE_LEDGER_ENTRY : bills
    PAYMENT_TRANSACTION ||--o| FEE_LEDGER_ENTRY : settles

    EXAM_CYCLE ||--o{ EXAM_REGISTRATION : opens
    STUDENT ||--o{ EXAM_REGISTRATION : registers
    EXAM_REGISTRATION ||--o| HALL_TICKET : generates
    EXAM_REGISTRATION ||--o{ MARKS_ENTRY : assessed_in
    STUDENT ||--o{ RESULT_VERSION : publishes_versioned
```

---

## 3. Keys, Constraints & Ownership by Module

### 3.1 Platform, Identity & Governance (`core`)
| Entity | Primary / Unique Keys | Key Foreign Keys | Special Constraints / Lifecycle |
| :--- | :--- | :--- | :--- |
| `Tenant` | PK `(id)`; UQ `(slug)` | — | `status`: `Provisioning → Active → Suspended → Archived`. |
| `UserAccount` | PK `(id)`; UQ `(tenant_id, email)` *(partial index where `tenant_id IS NOT NULL`)* | FK `(tenant_id) → tenants(id)` | `tenant_id` nullable *only* for `platform_super_admin`. |
| `RoleAssignment` | PK `(tenant_id, id)`; UQ `(tenant_id, user_id, role_key, scope_type, scope_id)` | FK `(tenant_id, user_id)` | `expires_at` optional; check constraint on valid 18 `role_key` & 7 `scope_type` values. |
| `SupportAccessGrant` | PK `(tenant_id, id)` | FK `(tenant_id, approved_by_user_id)`, `(platform_user_id)` | Time-bounded (`expires_at <= created_at + 24h`); `revoked_at` optional. |
| `AuditLog` | PK `(id)` | `tenant_id` nullable for platform events | **Append-only**; `campusos_app` has `INSERT, SELECT` only. |
| `OutboxEvent` | PK `(id)` | `tenant_id` NOT NULL for tenant events | `status`: `Pending → Processing → Dispatched | FailedPermanent`. |

### 3.2 Admissions (`admissions` — Module 1)
Core staff-operated intake tables implemented in `20261224_0007` (`CAMPUSOS-009`) with RLS + `FORCE ROW LEVEL SECURITY` and archive-preserving grants (document upload, merit lists, fee linkage, and SIS promotion remain planned):

| Entity | Primary / Unique Keys | Key Foreign Keys | Special Constraints / Lifecycle |
| :--- | :--- | :--- | :--- |
| `AdmissionCycle` (`admission_cycles`) | PK `id`; UQ `(tenant_id, id)`; UQ `(tenant_id, code)` | Optional FK `(tenant_id, academic_year_id) → academic_years(tenant_id, id)` | `start_date < end_date`, `application_open_date <= application_close_date` inside cycle dates; `draft → scheduled → open → closed → archived`; `SELECT, INSERT, UPDATE` only. |
| `AdmissionCycleProgram` (`admission_cycle_programs`) | PK `id`; UQ `(tenant_id, cycle_id, program_id)` | FK `(tenant_id, cycle_id)`, `(tenant_id, program_id) → programs(tenant_id, id)` | `intake_capacity IS NULL OR intake_capacity > 0`; `is_active` toggle. |
| `Applicant` (`applicants`) | PK `id`; UQ `(tenant_id, id)`; UQ `(tenant_id, normalized_email)` | FK `(tenant_id) → tenants(id)` | `active | inactive | archived`; `country_code` ISO-2 check; `SELECT, INSERT, UPDATE` only. |
| `Application` (`applications`) | PK `id`; UQ `(tenant_id, id)`; UQ `(tenant_id, application_number)`; UQ `(tenant_id, cycle_id, applicant_id, program_id)` | FK `(tenant_id, cycle_id)`, `(tenant_id, applicant_id)`, `(tenant_id, program_id)`, `(tenant_id, cycle_id, program_id) → admission_cycle_programs` | Foundation lifecycle `draft → submitted → under_review → approved | rejected` (+ `withdrawn`); maker-checker approval guard; `SELECT, INSERT, UPDATE` only. |
| `ApplicationStatusHistory` (`application_status_history`) | PK `id` | FK `(tenant_id, application_id) → applications(tenant_id, id)` | **Append-only** status provenance (`SELECT, INSERT` only). |
| `ApplicationDocument` *(Planned)* | PK `(tenant_id, id)` | FK `(tenant_id, application_id)` | `scan_status`: `Quarantined → Clean | Infected`; `verification_status`: `Pending | Verified | ReuploadRequired | Rejected`. |

### 3.3 Student Information System (`sis` — Module 2)
| Entity | Primary / Unique Keys | Key Foreign Keys | Special Constraints / Lifecycle |
| :--- | :--- | :--- | :--- |
| `Student` | PK `(tenant_id, id)`; UQ `(tenant_id, student_code)`; UQ `(tenant_id, source_application_id)` | FK `(tenant_id, user_id)`, `(tenant_id, current_program_id)`, `(tenant_id, source_application_id)` | Unique `source_application_id` guarantees idempotent admission-to-student promotion. |
| `StudentGuardianLink` | PK `(tenant_id, id)`; UQ `(tenant_id, student_id, guardian_user_id)` | FK `(tenant_id, student_id)`, `(tenant_id, guardian_user_id)` | Tracks `dpdp_consent_flag` & emergency flag. |
| `EnrollmentTerm` | PK `(tenant_id, id)`; UQ `(tenant_id, student_id, academic_term_id)` | FK `(tenant_id, student_id)`, `(tenant_id, academic_term_id)`, `(tenant_id, section_id)` | `progression_status`: `Enrolled | Promoted | Probation | Detained`. |
| `StudentDocument` | PK `(tenant_id, id)` | FK `(tenant_id, student_id)` | `is_immutable_intake_copy = true` blocks deletion/overwrite. |

### 3.4 Academic Management (`academics` — Module 3)
Implemented in `20261224_0005` (`CAMPUSOS-008`) & hardened in `20261224_0006` (`CAMPUSOS-008R`):
- `AcademicYear`: PK `id`, UQ `(tenant_id, id)`, UQ `(tenant_id, code)`, check `start_date < end_date`, status `draft | active | completed | archived`, PostgreSQL GiST exclusion `excl_academic_years_no_overlap` (`tenant_id WITH =, daterange(start_date, end_date, '[]') WITH && WHERE status <> 'archived'`), partial unique index `uq_academic_years_one_active_per_tenant` (`ON (tenant_id) WHERE status = 'active'`), RLS + `SELECT/INSERT/UPDATE` only (no `DELETE`).
- `AcademicTerm`: PK `id`, UQ `(tenant_id, id)`, UQ `(tenant_id, academic_year_id, code)`, composite FK `(tenant_id, academic_year_id) -> academic_years(tenant_id, id)`, check `start_date < end_date`, bounded inside parent year dates, PostgreSQL GiST exclusion `excl_academic_terms_no_overlap` (`tenant_id WITH =, academic_year_id WITH =, daterange(start_date, end_date, '[]') WITH && WHERE status <> 'archived'`), RLS + `SELECT/INSERT/UPDATE` only.
- `Program`: PK `id`, UQ `(tenant_id, id)`, UQ `(tenant_id, code)`, composite FK `(tenant_id, department_id) -> departments(tenant_id, id)`, check `duration_semesters BETWEEN 1 AND 16`, cannot reduce duration below existing curriculum `MAX(semester_number)`, status `draft | active | archived`, RLS + `SELECT/INSERT/UPDATE` only (archive-preserved).
- `Course`: PK `id`, UQ `(tenant_id, id)`, UQ `(tenant_id, code)`, composite FK `(tenant_id, department_id) -> departments(tenant_id, id)`, check `credits > 0 AND credits <= 40` (aligned across DB, Pydantic, and UI), status `draft | active | archived`, RLS + `SELECT/INSERT/UPDATE` only (archive-preserved).
- `ProgramCurriculum`: PK `id`, UQ `(tenant_id, id)`, composite FKs to `programs(tenant_id, id)`, `courses(tenant_id, id)`, and optional `academic_years(tenant_id, id)` (`ON DELETE RESTRICT`), **UQ `(tenant_id, program_id, curriculum_version, course_id)`** (`uq_curricula_program_version_course` — enforces at most one slot per course within a curriculum version to preserve credit sums across semesters), check `curriculum_version >= 1` and `semester_number BETWEEN 1 AND 16`, RLS + `SELECT/INSERT/UPDATE/DELETE`.

Planned in subsequent M3/Phase 2 milestones:
- `Campus` (multi-campus extension).
- `CourseOffering`: PK `(tenant_id, id)`, UQ `(tenant_id, academic_term_id, course_id)`.
- `Section`: PK `(tenant_id, id)`, UQ `(tenant_id, course_offering_id, section_code)`, check `max_capacity > 0`.
- `CourseRegistration`: PK `(tenant_id, id)`, UQ `(tenant_id, enrollment_term_id, section_id)` — prevents duplicate course/section enrollment.
- `TimetableVersion`: PK `(tenant_id, id)`, UQ `(tenant_id, academic_term_id, department_id, version_no)`.
- `TimetableSession`: PK `(tenant_id, id)`, FK `(tenant_id, timetable_version_id)`, `(tenant_id, section_id)`, `(tenant_id, room_id)`, `(tenant_id, faculty_id)`. Check `start_time < end_time`; conflict service + DB exclusion/validation prevent overlapping active slots.

### 3.5 Attendance (`attendance` — Module 4)
- `ClassSessionInstance`: PK `(tenant_id, id)`, UQ `(tenant_id, timetable_session_id, session_date)`.
- `AttendanceRecord`: PK `(tenant_id, id)`, UQ `(tenant_id, class_session_id, student_id)` — prevents duplicate attendance rows for one student in one session.
- `AttendanceCorrectionRequest`: PK `(tenant_id, id)`, FK `(tenant_id, attendance_record_id)`.

### 3.6 Examination & Results (`exams` — Module 5)
- `ExamCycle`: PK `(tenant_id, id)`, UQ `(tenant_id, academic_term_id, code)`.
- `ExamRegistration`: PK `(tenant_id, id)`, UQ `(tenant_id, exam_cycle_id, student_id, course_offering_id)`. Stores immutable snapshots `attendance_pct_snapshot` and `fee_cleared_snapshot` at registration/hall-ticket issuance.
- `HallTicket`: PK `(tenant_id, id)`, UQ `(tenant_id, exam_registration_id)`, UQ `(tenant_id, verification_code)`.
- `MarksEntry`: PK `(tenant_id, id)`, UQ `(tenant_id, exam_registration_id, component_id)`. Check `0 <= raw_marks <= max_marks`.
- `ResultVersion`: PK `(tenant_id, id)`, UQ `(tenant_id, student_id, exam_cycle_id, version_no)`. **Immutable once created**; revaluation appends `version_no + 1`.

### 3.7 Finance & Fees (`finance` — Module 6)
- `FeeStructure` & `FeeStructureItem`: Composite `(tenant_id, id)` PKs; `amount_paise > 0`.
- `StudentFeeAccount`: PK `(tenant_id, id)`, UQ `(tenant_id, student_id)`.
- `FeeLedgerEntry` *(Append-Only)*: PK `(tenant_id, id)`, FK `(tenant_id, account_id)`, check `amount_paise <> 0`. `UPDATE` and `DELETE` revoked/blocked.
- `PaymentTransaction`: PK `(tenant_id, id)`, UQ `(tenant_id, gateway_name, gateway_txn_id)`, UQ `(tenant_id, idempotency_key)`, UQ `(tenant_id, receipt_number)`. Guarantees duplicate webhooks never double-post credits.

### 3.8 Expansion Domains (Phase 2 & 3 Schema Readiness)
- **M7 HR**: `FacultyProfile` (MVP stub: PK `(tenant_id, id)`, UQ `(tenant_id, employee_code)`), `EmployeeProfile`, `LeaveRequest`, `PayrollInputBatch`.
- **M8 Facilities**: `LibraryItem`, `BookLoan`, `HostelBlock`, `HostelRoom`, `HostelAllotment`, `TransportRoute`, `LabEquipmentBooking`, `MaintenanceTicket`.
- **M9 Placement**: `Employer`, `JobPosting`, `PlacementApplication`, `PlacementOffer`.
- **M10 Support**: `SupportTicket`, `GrievanceCase`, `CounselingCase` *(strictly isolated table/ACL)*, `CertificateRequest`.
- **M11 Research** *(Implemented foundation `CAMPUSOS-021`)*: `ResearchCounter`, `ResearchProject`, `ResearchTeamMember`, `ResearchProposal`, `ResearchProposalVersion` (append-only), `ResearchProposalReview` (append-only), `ResearchFundingAward`, `ResearchFundingAllocation`, `ResearchMilestone`, `ResearchPublication`, `ResearchPublicationAuthor`, `ResearchProjectStatusHistory` (append-only), `ResearchAuditEvent` (append-only); *(Future M11 expansions)*: `PatentIP`, `PhdScholarMilestone`, `AccreditationExportRun`.
- **M12 Comms**: `Notice`, `NotificationDelivery`, `WorkflowDefinition`, `WorkflowInstance`, `ExportJob`.

---

## 4. Official Record Status Transitions (Enforced Server-Side)

| Entity | Valid State Machine Transitions | Terminal / Protected States |
| :--- | :--- | :--- |
| **`AcademicYear` (M3)** | `draft → active` \| `draft → archived` \| `active → completed` \| `completed → archived` | `archived` (terminal). `completed`/`archived` require zero `active` child terms; partial unique index limits `active` to 1 per tenant. |
| **`AcademicTerm` (M3)** | `draft → active` *(requires parent year `active`)* \| `draft → archived` \| `active → completed` \| `completed → archived` | `archived` (terminal). Non-archived overlap prevented per `(tenant_id, academic_year_id)` via GiST exclusion. |
| **`AdmissionCycle` (M1)** | `draft → scheduled → open → closed → archived` \| `draft → archived` \| `scheduled → closed / archived` | `closed`, `archived` immutable (`archived` terminal). Requires `>= 1` active program to schedule/open. |
| **`Application` (M1)** | *Foundation (`009`)*: `draft → submitted → under_review → approved \| rejected` (+ `withdrawn`) · *Full MVP target*: `→ Offered → FeePaid → Enrolled` | `rejected`, `withdrawn`, and future `Enrolled` terminal; maker-checker blocks self-approval. |
| **`Student.lifecycle_status` (M2)** | `Enrolled → Active ↔ Leave / Suspended → Graduated → Alumni` *(or `Active → Transferred / Withdrawn`)* | `Graduated`, `Alumni`, `Withdrawn` (require Registrar approval + reason to reopen). |
| **`TimetableVersion` (M3)** | `Draft → Reviewed → Approved → Published → Superseded` | `Published`, `Superseded` (immutable; edits spawn `version_no + 1`). |
| **`MarksEntry.workflow_state` (M5)** | `Draft → Verified → Moderated → Approved → Published` | `Published` (no direct overwrite; revaluation creates `ResultVersion` `v+1`). |
| **`PaymentTransaction.status` (M6)** | `Initiated → Pending → Succeeded \| Failed → Refunded` | `Succeeded` (idempotent; settles exactly one `FeeLedgerEntry`). |
| **`ResearchProject.status` (M11)** | `draft → submitted → under_review → approved → active → completed` (+ `suspended`, `rejected`, `cancelled`) | `completed`, `rejected`, `cancelled` terminal; status changes pair same-tx `xid8` `ResearchProjectStatusHistory` & `ResearchAuditEvent`. |
| **`ResearchProposal.status` (M11)** | `draft → submitted → under_review → approved \| rejected`; revision `rejected → draft` increments `version_number` | `approved` terminal; every submission snapshots immutable `ResearchProposalVersion` and append-only `ResearchProposalReview`. |
| **`ResearchPublication.verification_status` (M11)** | `unverified \| pending_verification → verified \| needs_revision \| rejected` | Starts `unverified` or `pending_verification` regardless of DOI; `verified` requires explicit verifier permission and provenance. |
