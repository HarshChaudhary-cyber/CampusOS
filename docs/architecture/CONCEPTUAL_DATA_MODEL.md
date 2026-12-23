# CampusOS — Conceptual Data Model

This document defines the canonical domain entities, module ownership, relationships, and multi-tenant isolation rules. It is conceptual (technology-agnostic relational design), not a physical SQL migration.

---

## 1. Universal Data Invariants

1. **Mandatory Tenant Key**: Every institutional entity carries `tenant_id` (`UUID`, NOT NULL, indexed) referencing `tenants.id`—with PostgreSQL RLS enforcing isolation.
2. **Audit Metadata**: All core tables include `created_at`, `updated_at`, `created_by`, and `updated_by`.
3. **No Hard Deletes on Official Records**: Student profiles, enrollment history, attendance logs, marks/results, and fee ledger transactions are **never hard-deleted**. Use status transitions, reversals (credit/debit notes), or versioned records (`version_no`).
4. **Single Source of Truth**: Downstream modules reference foreign keys (`student_id`, `course_offering_id`, `academic_term_id`) rather than duplicating mutable strings (e.g., student name or CGPA).

---

## 2. Conceptual Entity-Relationship Diagram (Core MVP Spine)

```mermaid
erDiagram
    TENANT ||--o{ CAMPUS : has
    TENANT ||--o{ USER_ACCOUNT : has
    USER_ACCOUNT ||--o{ ROLE_ASSIGNMENT : holds
    TENANT ||--o{ DEPARTMENT : owns
    DEPARTMENT ||--o{ PROGRAM : offers
    PROGRAM ||--o{ COURSE : defines
    ACADEMIC_YEAR ||--o{ ACADEMIC_TERM : contains

    APPLICANT ||--o{ APPLICATION : submits
    APPLICATION }o--|| PROGRAM : applies_to
    APPLICATION ||--o| STUDENT : promotes_to

    STUDENT }o--|| USER_ACCOUNT : authenticates_via
    STUDENT }o--|| PROGRAM : enrolled_in
    STUDENT ||--o{ ENROLLMENT_TERM : progresses_through
    ENROLLMENT_TERM ||--o{ COURSE_REGISTRATION : includes

    COURSE ||--o{ COURSE_OFFERING : scheduled_in
    ACADEMIC_TERM ||--o{ COURSE_OFFERING : hosts
    COURSE_OFFERING ||--o{ SECTION : splits_into
    SECTION ||--o{ TIMETABLE_SESSION : scheduled_as
    ROOM ||--o{ TIMETABLE_SESSION : hosts
    FACULTY_PROFILE ||--o{ TIMETABLE_SESSION : teaches

    TIMETABLE_SESSION ||--o{ ATTENDANCE_RECORD : records
    STUDENT ||--o{ ATTENDANCE_RECORD : marked_in

    STUDENT ||--o{ FEE_LEDGER_ENTRY : billed_and_paid
    FEE_STRUCTURE ||--o{ FEE_LEDGER_ENTRY : generates
    PAYMENT_TRANSACTION ||--o| FEE_LEDGER_ENTRY : settles

    EXAM_CYCLE ||--o{ EXAM_REGISTRATION : opens
    STUDENT ||--o{ EXAM_REGISTRATION : registers_for
    EXAM_REGISTRATION ||--o| HALL_TICKET : issues
    EXAM_REGISTRATION ||--o{ MARKS_ENTRY : evaluated_in
    MARKS_ENTRY ||--o{ RESULT_VERSION : published_as
```

---

## 3. Core Entities by Domain Ownership

### 3.1 Platform, Identity & Governance (`core`)
- **`Tenant`**: `id`, `slug`, `name`, `country_code` (default `IN`), `status`, `branding_config` (crest, theme overrides).
- **`UserAccount`**: `id`, `tenant_id` (nullable only for `platform_super_admin`), `email`, `password_hash`, `sso_subject`, `mfa_enabled`, `status`.
- **`RoleAssignment`**: `id`, `tenant_id`, `user_id`, `role_key` (one of 18 roles), `scope_type` (`INSTITUTION` | `CAMPUS` | `DEPARTMENT` | `PROGRAM` | `COURSE` | `SECTION` | `SELF`), `scope_id`, `granted_by`, `expires_at`.
- **`SupportAccessGrant`**: `id`, `tenant_id`, `platform_user_id`, `ticket_ref`, `approved_by_user_id`, `expires_at`, `revoked_at`.
- **`AuditLog`** *(Append-Only)*: `id`, `tenant_id`, `actor_user_id`, `impersonated_by`, `action`, `entity_type`, `entity_id`, `before_json`, `after_json`, `reason`, `correlation_id`, `created_at`.

### 3.2 Admissions (`admissions` — Module 1)
- **`AdmissionCycle`**: `id`, `tenant_id`, `academic_year_id`, `name`, `form_schema_json`, `open_at`, `close_at`.
- **`Applicant`**: `id`, `tenant_id`, `user_id` (optional portal login), `full_name`, `email`, `phone`, `dob`.
- **`Application`**: `id`, `tenant_id`, `cycle_id`, `applicant_id`, `program_id`, `form_data_json`, `status` (`Draft` → `Submitted` → `DocsVerified` → `Approved` → `Offered` → `FeePaid` → `Enrolled` | `Rejected`).
- **`ApplicationDocument`**: `id`, `tenant_id`, `application_id`, `doc_type`, `object_key`, `scan_status`, `verification_status`, `verified_by`.

### 3.3 Student Information System (`sis` — Module 2)
- **`Student`**: `id`, `tenant_id`, `user_id`, `student_code` (institutional ID), `apaar_id` (optional, India), `abc_id` (optional), `current_program_id`, `current_department_id`, `admission_batch`, `lifecycle_status` (`Enrolled` | `Active` | `Leave` | `Suspended` | `Withdrawn` | `Graduated` | `Alumni`), `source_application_id`.
- **`StudentGuardianLink`**: `id`, `tenant_id`, `student_id`, `guardian_user_id`, `relationship`, `dpdp_consent_flag`, `is_emergency_contact`.
- **`EnrollmentTerm`**: `id`, `tenant_id`, `student_id`, `academic_term_id`, `semester_no`, `section_id`, `progression_status`.
- **`StudentDocument`**: `id`, `tenant_id`, `student_id`, `doc_type`, `object_key`, `is_immutable_intake_copy`.

### 3.4 Academic Management (`academics` — Module 3)
- **`Campus`**, **`Department`**, **`Program`** (includes degree level, duration, credit rules), **`CurriculumRegulation`** (CBCS/NEP credit structure).
- **`AcademicYear`**, **`AcademicTerm`** (`Draft` | `Active` | `Closed`).
- **`Course`**: `id`, `tenant_id`, `department_id`, `code`, `title`, `credits`, `ltp_hours`, `course_type` (`Core` | `Elective` | `Lab`), `prerequisite_course_ids`.
- **`CourseOffering`**, **`Section`**, **`CourseRegistration`** (`Registered` | `Dropped` | `Completed`).
- **`Room`**: `id`, `tenant_id`, `campus_id`, `code`, `room_type` (`Classroom` | `Lab` | `ExamHall`), `capacity`.
- **`TimetableVersion`**: `id`, `tenant_id`, `academic_term_id`, `department_id`, `version_no`, `status` (`Draft` | `Reviewed` | `Approved` | `Published` | `Superseded`).
- **`TimetableSession`**: `id`, `tenant_id`, `timetable_version_id`, `section_id`, `course_offering_id`, `faculty_id`, `room_id`, `day_of_week`, `start_time`, `end_time`, `effective_from`, `effective_to`.

### 3.5 Attendance (`attendance` — Module 4)
- **`ClassSessionInstance`**: `id`, `tenant_id`, `timetable_session_id`, `session_date`, `conducted_by_faculty_id`, `lock_at`.
- **`AttendanceRecord`**: `id`, `tenant_id`, `class_session_id`, `student_id`, `status` (`Present` | `Absent` | `Late` | `Excused`), `marked_by`, `marked_at`.
- **`AttendanceCorrectionRequest`**: `id`, `tenant_id`, `attendance_record_id`, `requested_status`, `reason`, `requested_by`, `approved_by`, `decision` (`Pending` | `Approved` | `Rejected`).

### 3.6 Examination & Results (`exams` — Module 5)
- **`ExamCycle`**: `id`, `tenant_id`, `academic_term_id`, `name`, `exam_type` (`Regular` | `Supplementary`), `status`.
- **`ExamRegistration`**: `id`, `tenant_id`, `exam_cycle_id`, `student_id`, `course_offering_id`, `attendance_pct_snapshot`, `fee_cleared_snapshot`, `eligibility_status`, `override_reason`, `override_approved_by`.
- **`HallTicket`**, **`ExamSeatingAssignment`**, **`InvigilatorAssignment`**.
- **`AssessmentComponent`** (Internal, Practical, External weights) & **`MarksEntry`** (`student_id`, `component_id`, `raw_marks`, `moderated_marks`, `workflow_state`: `Draft` → `Verified` → `Moderated` → `Approved` → `Published`, `entered_by`, `verified_by`).
- **`ResultVersion`**: `id`, `tenant_id`, `student_id`, `exam_cycle_id`, `version_no`, `sgpa`, `cgpa`, `result_status`, `published_at`, `published_by`.

### 3.7 Finance & Fees (`finance` — Module 6)
- **`FeeStructure`** & **`FeeStructureItem`** (Tuition, Exam, Hostel, Lab components).
- **`StudentFeeAccount`**: `id`, `tenant_id`, `student_id`, `currency` (default `INR`).
- **`FeeLedgerEntry`** *(Append-Only)*: `id`, `tenant_id`, `account_id`, `entry_type` (`Charge` | `Payment` | `Waiver` | `Refund` | `Reversal`), `amount_paise` (integer minor units to prevent floating-point rounding bugs), `reference_id`, `created_at`.
- **`PaymentTransaction`**: `id`, `tenant_id`, `account_id`, `gateway_name`, `gateway_txn_id`, `idempotency_key`, `amount_paise`, `status`, `receipt_number`.

### 3.8 Expansion Domains (Phase 2 & 3 Schema Readiness)
- **M7 HR**: `EmployeeProfile` (minimal `FacultyProfile` active in MVP), `LeaveRequest`, `PayrollInputBatch`.
- **M8 Facilities**: `LibraryItem`, `BookLoan`, `HostelBlock`, `HostelRoom`, `HostelAllotment`, `TransportRoute`, `LabEquipmentBooking`, `MaintenanceTicket`.
- **M9 Placement**: `Employer`, `JobPosting`, `PlacementApplication`, `PlacementOffer`.
- **M10 Support**: `SupportTicket`, `GrievanceCase`, `CounselingCase` *(strict isolated schema/ACL)*, `CertificateRequest`.
- **M11 Research**: `ResearchProject`, `GrantDisbursement`, `Publication`, `PatentIP`, `PhdScholarMilestone`, `AccreditationExportRun`.
- **M12 Comms**: `Notice`, `NotificationDelivery`, `WorkflowDefinition`, `WorkflowInstance`, `ExportJob`.
