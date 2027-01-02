# CampusOS — Application-Wide Cross-Module Integration Assessment (`CAMPUSOS-023`)

> **Baseline Commit**: `a03b3b05638eca2260c51a378b2d803978ba3c49` (`main`)
> **Database Schema Head**: Alembic `20261230_0042` (PostgreSQL 16)
> **Scope**: Evidence-based inspection of actual backend (`backend/app/`) and frontend (`frontend/src/`) implementations compared against architectural documentation ([CORE_WORKFLOWS.md](../product/CORE_WORKFLOWS.md), [IMPLEMENTATION_STATUS.md](../project/IMPLEMENTATION_STATUS.md)).

---

## 1. Executive Summary

CampusOS has established strong, security-hardened vertical foundations across **Core (`auth`, `tenants`, `access`)** and **all 12 institutional modules**, backed by transaction-local PostgreSQL Row-Level Security (`ENABLE` + `FORCE ROW LEVEL SECURITY`), composite tenant-safe foreign keys, role separation (`campusos_app` vs `campusos_migrator`), DB-level `xid8` audit provenance triggers, and deterministic test suites (`148` collected backend tests, `16` Vitest files / `47` unit tests, `9` mocked E2E specs, `26` live full-stack E2E specs).

However, source-level inspection demonstrates that while **intra-module governance is mature**, **cross-module connectivity is uneven and heavily compartmentalized**:

1. **Verified working integrations** exist where explicit FK/service contracts were built: `Admissions <-> SIS` student conversion, `SIS + Academics -> Attendance`, `Academics + Attendance + HR + Facilities -> Examinations`, `SIS + Academics -> Finance`, `HR.eligibility -> Academics / Examinations`, `Facilities.availability -> Academics / Examinations`, and `Comms & Workflows -> shared-transaction approval adapters` for 4 external entity types (`research_proposal`, `admission_application`, `fee_payment`, `examination`).
2. **Several documented end-to-end flows remain disconnected in actual code**:
   - **Zero business modules import `comms_workflows`**: No business module automatically emits `CommsNotification` events or starts `WorkflowInstance` approvals (only `CommunicationService.submit_for_approval` inside `comms_workflows` auto-creates an announcement workflow).
   - **No Admission Fee or Clearance Gates**: `Admissions` has zero `Finance` linkage; `CourseRegistration` and `Examination` eligibility do not check `Finance` holds; `Examination` candidate evaluation computes attendance snapshots only informationally (when the caller holds `attendance.report.view`) without enforcing attendance shortage thresholds.
   - **No CGPA, Credit Ledger, Backlog Register, Transcripts, or Graduation Validation**: `ExaminationResult` rows remain isolated inside `examinations`. `Placement`'s `build_student_academic_snapshot` (`backend/app/modules/placement/helpers.py`) explicitly hardcodes `cumulative_cgpa = None`, `authoritative_cumulative_percentage = None`, and `authoritative_active_backlogs = None`, forcing placement applications through `requires_review`; `Student.status = 'graduated'` is a manual status edit with no curriculum or no-dues check.
   - **HR Termination/Leave & Research Cost Centers Stop Short**: `Employee` status changes sync downward to `FacultyProfile` only, not to active research PIs, workflow assignees, maintenance assignees, support assignees, or `InstitutionalMembership` status; `ResearchFundingAward.finance_cost_center_code` is an unvalidated free-text string.
3. **Critical defects discovered during source inspection**:
   - **Frontend Multi-Tenant Context-Switch State Leakage**: `ExaminationsApp.tsx`, `StudentServicesApp.tsx`, and `ResearchApp.tsx` omit `user?.tenant_id` and `user?.active_membership_id` from their workspace loading hooks and do not clear state on institution switch; `AcademicsApp.tsx` (top-level) and `FinanceApp.tsx` reset only partially.
   - **Missing CSRF Guard on Tenant Setting Mutation**: `PUT /api/v1/tenants/current/settings/{setting_key}` in `backend/app/api/v1/tenants.py` uses `Depends(get_current_identity)` instead of `require_csrf_protected_session`.
   - **Broken Placement Metric in Analytics**: `AnalyticsService` (`backend/app/modules/comms_workflows/analytics_service.py`) filters `PlacementOutcome.verification_status == "verified_placed"`, but `ck_plc_outcomes_ver_status` allows only `'pending_verification' | 'verified' | 'revoked'`, causing `placement.verified_outcomes` to always return `0`.
   - **Analytics Permission Over-Exposure**: Analytics sections `announcements` and `workflows` do not intersect `comms.announcement.view` / `workflow.report.view`, exposing institution-wide announcement/workflow metrics to any role holding `analytics.institution.view` (such as `PLACEMENT_STAFF` or `FINANCE_STAFF`).
   - **Frontend Registry Permission Gap & Demo Copy**: `MODULE_REGISTRY` in `frontend/src/apps/registry.ts` defines no `requiredPermissions` for `"academics"`, `"Demo Student Workspace"` / `DemoBoundaryBanner` still render across live routes, `UniversalSearch` searches static manifest metadata only, notifications/tasks are isolated inside `CommsWorkflowsApp`, and there is no cross-module desktop window deep-linking.

---

## 2. Module-by-Module Implementation Assessment

### Baseline Core (`core/tenancy.py`, `core/security.py`, `modules/auth`, `modules/tenants`, `modules/access`)
- **Models & DB**: `tenants`, `tenant_profiles`, `tenant_settings`; global `users`, `user_credentials`, `user_sessions` (FKs to `tenants` and `institutional_memberships`), append-only `auth_audit_events`; `roles`, `permissions`, `role_permissions`, `departments`, `institutional_memberships`, `membership_invitations`, `membership_role_assignments` (unlinked polymorphic `scope_id`), `platform_role_assignments`, append-only `authz_audit_events`.
- **RBAC & Scope**: 18 seeded `RoleKey` roles across `PLATFORM`, `INSTITUTION`, `DEPARTMENT`, `COURSE`, and `SELF` scopes (`backend/app/modules/access/catalog.py`). `evaluate_institutional_authorization` and `resolve_institutional_scope_filter` prevent cross-binding privilege composition. Note that catalog view permissions (`academic.structure.view`, `admissions.cycle.view`, `exams.cycle.view`) map to `institution_wide=True` regardless of sub-scope binding.
- **Security Findings**:
  - `validate_tenant_header_against_session` strictly rejects missing session context and `X-Tenant-ID` mismatches (`403`).
  - **Gap**: `PUT /api/v1/tenants/current/settings/{setting_key}` (`backend/app/api/v1/tenants.py`) relies on `get_current_identity` rather than `require_csrf_protected_session`.
  - **Coupling**: `auth` <-> `access` has a package-level bidirectional dependency (`auth/service.py` imports `access.catalog` and `access.models`; `access/service.py` and `access/dependencies.py` import `auth.models`, `auth.service`, and `auth.dependencies`).

### Module 1 — Admissions and Enrollment (`modules/admissions/`, `api/v1/admissions.py`)
- **DB & Endpoints**: `admission_cycles` (composite FK to `academic_years`), `admission_cycle_programs` (composite FKs to `admission_cycles` and `programs`), `applicants`, `applications` (composite FKs to `admission_cycles`, `applicants`, `programs`, `admission_cycle_programs`), and append-only `application_status_history`. Routes under `/api/v1/admissions/*` (`cycles`, `applicants`, `applications`).
- **Permissions & Lifecycle**: Staff-operated (`UNIVERSITY_ADMIN`, `REGISTRAR`, department-scoped `DEPARTMENT_HEAD`). Enforces inclusive `[application_open_date, application_close_date]` window checks under `AdmissionCycle` `FOR UPDATE` row lock and maker-checker separation on `decide_application`.
- **Cross-Module Integration & Gaps**:
  - Linked to `Academics` (`AcademicYear`, `Program`) and `SIS` (`converted_student_id` back-checked before post-approval withdrawal).
  - Connected to `Comms & Workflows` via `AdmissionsService.decide_application(..., session=db)` (`session: AsyncSession | None = None`).
  - **Missing**: Zero `Finance` linkage (no application fee or admission deposit check/invoice), no self-service applicant portal (`Applicant` has no `user_id` and `STUDENT` lacks `admissions.*` permissions).
  - **Consistency Risk**: Most `AdmissionsService` methods (except `decide_application`) open two separate `tenant_session` transactions (read `department_id` -> close -> check scope -> reopen to mutate).
- **Tests**: `test_admissions_unit.py` (`4`), `test_admissions_postgres_security.py` (`2`), `admissions-app.test.tsx`, `admissions-live.spec.ts`.

### Module 2 — Student Information System (`modules/sis/`, `api/v1/sis.py`)
- **DB & Endpoints**: `student_number_counters` (`STU-YYYY-NNNNNN`), `students` (unique composite FK `(tenant_id, admission_application_id)` to `applications`, composite FK to `applicants`, nullable `user_id` -> `users.id`), and `student_academic_associations` (composite FKs to `students`, `departments`, `programs`, `academic_years`, `academic_terms`; partial unique `is_primary=true`). Routes under `/api/v1/sis/*`.
- **Permissions & Lifecycle**: SQL department pushdown on `list_students`; `_assert_department_scope` on mutations (`convert_approved_application`, `update_student`, `update_student_academic_association`). Transitions: `enrolled -> enrolled|on_leave|graduated|withdrawn|suspended`; `graduated`/`withdrawn` are terminal.
- **Cross-Module Integration & Gaps**:
  - Authoritative student identity imported by `Academics`, `Attendance`, `Examinations`, `Finance`, `Placement`, `Student Services`, and `Research`.
  - **Missing**: `RoleKey.STUDENT` holds `student.self.view` in `access/catalog.py`, yet `api/v1/sis.py` provides no student self-service profile endpoint.
  - **Missing**: Zero CGPA/SGPA, credit accumulation, backlog ledger, transcript model, or graduation validation—transitioning to `graduated` performs no curriculum/result/no-dues checks.
  - **Consistency Risk**: Like `Admissions`, mutating methods split department lookup and write across two `tenant_session` transactions and do not accept `session=db`.
- **Tests**: `test_sis_unit.py` (`3`), `test_sis_postgres_security.py` (`2`), `sis-app.test.tsx`, `sis-live.spec.ts`.

### Module 3 — Academic Management (`modules/academics/`, `api/v1/academics.py`, `academics_timetables.py`)
- **DB & Endpoints**: `academic_years` (GiST non-overlap + one active index), `academic_terms` (GiST non-overlap), `programs`, `courses`, `program_curricula`, `course_offerings`, `course_sections` (`faculty_user_id -> users.id`, unlinked string `room_reference`), `course_registrations` (partial unique one active per student/offering), `academic_rooms` (nullable composite FK `facility_room_id -> facility_rooms`), `timetables` (`draft -> review -> approved -> published` + version forking), and `timetable_sessions`. Routes under `/api/v1/academics/*`.
- **Cross-Module Integration & Gaps**:
  - Validates faculty assignments in `CourseSection` and `TimetableSession` via `hr.eligibility.validate_eligible_faculty_user` and room readiness via `facilities.availability.validate_academic_room_operational_and_lock`.
  - Uses `pg_advisory_xact_lock`, ascending-UUID row locks, PostgreSQL published-timetable triggers, and IANA `tzdata`/DST interval-spanning conflict detection.
  - **Missing**: Zero student self-service registration or timetable view (`STUDENT` has zero `academic.*` permissions), and `FACULTY` lacks `academic.timetable.view` / `academic.section.view` for self-timetable access.
  - **Missing**: `CourseRegistration` does not check `Finance` fee holds; `AcademicRoomItem` omits `facility_room_id` and maintenance impact fields.
  - **Frontend Security Gap**: `AcademicsApp` (`registry.ts`) lacks `requiredPermissions` in the launcher/dock manifest and only partially clears top-level academic state on institution switch.
- **Tests**: `test_academics_unit.py` (`3`), `test_academics_postgres_security.py` (`1`), `test_academics_concurrency_and_lifecycle.py` (`1`), `test_academic_migration_extension.py` (`6`), `test_offerings_registration_unit.py` (`4`), `test_offerings_registration_postgres.py` (`1`), `test_timetables_unit.py` (`8`), `test_timetables_postgres.py` (`1`), `academics-app.test.tsx`, `academics-offerings.test.tsx`, `academics-timetables.test.tsx`, `academics-registration-live.spec.ts`, `academics-timetables-live.spec.ts`.

### Module 4 — Attendance (`modules/attendance/`, `api/v1/attendance.py`)
- **DB & Endpoints**: `attendance_sessions` (`open -> submitted -> locked` with reopen/correct; 5-col composite FK to `timetable_sessions`), `attendance_records` (`present | absent | late | excused`; composite FKs enforcing matching tenant/section/student across session and registration), and append-only `attendance_audit_events`. Routes under `/api/v1/attendance/*` including `/self/summary`.
- **Cross-Module Integration & Gaps**:
  - Anchored strictly to published `TimetableSession` occurrences and `CourseRegistration` rosters with faculty-assignment SQL pushdown (`TimetableSession.faculty_user_id == identity.user_id`).
  - **Missing**: No institutional attendance shortage policy engine, detention/condonation state, automatic alerts/notifications (`CommsNotification`), or automated workflow escalation for low attendance.
- **Tests**: `test_attendance_unit.py` (`3`), `test_attendance_postgres.py` (`2`), `attendance-app.test.tsx`, `attendance-live.spec.ts`.

### Module 5 — Examination and Results (`modules/examinations/`, `api/v1/examinations.py`)
- **DB & Endpoints**: `examination_cycles`, `examinations` (5-col composite FK to `course_offerings` and `course_sections`), `examination_assessment_components`, `examination_sessions` (composite FK to `academic_rooms`, `invigilator_user_id -> users.id`), `examination_candidates` (composite FK to `course_registrations`, informational attendance snapshots), `examination_seating` (active seat uniqueness & reassignment history), `examination_marks`, `examination_results`, and append-only `examination_audit_events` (`created_txid xid8`). Routes under `/api/v1/examinations/*` including `/my/results`.
- **Cross-Module Integration & Gaps**:
  - Integrates `Academics` (published timetable rooms/faculty), `HR` (invigilator eligibility), `Facilities` (room lock/blocking maintenance), `Attendance` (informational snapshot gated on `attendance.report.view`), and `Comms & Workflows` (`ExaminationMarksResultsService.approve_results(..., session=db)`).
  - **Missing**: Zero `Finance` no-dues hold checks; `evaluate_candidates` treats attendance purely informationally (`default_eligible_if_registered` marks registered students eligible regardless of attendance %); no CGPA/SGPA/transcript/credit output to `SIS` or `Placement`.
  - **Lifecycle/Consistency Gap**: `POST /examinations/{examination_id}/transition` (`transition_examination`) can advance `Examination.status` to `'approved'` or `'published'` without running `approve_results`/`publish_results` row validation; `ExaminationsApp.tsx` omits `tenant_id` from `useEffect`, causing stale UI state across institution switches.
- **Tests**: `test_examinations_unit.py` (`5`), `test_examinations_postgres.py` (`4`), `examinations-app.test.tsx`, `examinations-live.spec.ts`.

### Module 6 — Finance and Fees (`modules/finance/`, `api/v1/finance.py`)
- **DB & Endpoints**: 12 tenant-isolated tables: `finance_policies` (`allow_self_payment_verification`), `finance_counters` (`INV/RCPT`), `fee_categories`, `fee_structures` (GiST overlap exclusion), `student_fee_assignments`, `fee_invoices`, `fee_invoice_items`, `fee_invoice_adjustments`, `fee_payments`, `fee_payment_allocations`, `fee_receipts`, and `finance_audit_events` (`xid8`). 20 endpoints under `/api/v1/finance/*` including `/my/statement`.
- **Permissions & Integrity**: Maker-checker payment verification enforced in PostgreSQL (`0020`, `FOR SHARE` policy lock), `finance.policy.manage` strictly restricted to `UNIVERSITY_ADMIN`, deterministic lock hierarchy (`policy lock -> policies -> payments -> invoices -> counters`).
- **Cross-Module Integration & Gaps**:
  - Reads `SIS` (`Student`, `StudentAcademicAssociation`), `Academics` (`AcademicYear`, `AcademicTerm`, `Program`), and `Admissions` (`Applicant.full_name`); supports `session=db` in `FinancePaymentsService.verify_payment` for `WorkflowService`.
  - **Missing**: No inbound/outbound links with `Admissions` (admission fee deposits), `Academics` (registration holds), `Examinations` (hall ticket holds), `Research` (grant cost centers/disbursements), `Facilities` (work-order/vendor billing), or `HR` (payroll/reimbursements), and no `CommsNotification` on invoice issuance or receipt generation.
  - **Frontend Gap**: `FinanceApp.tsx` clears core financial state on tenant switch but retains academic reference dropdown lists (`years`, `terms`, `programs`, `students`) and form selections.
- **Tests**: `test_finance_unit.py` (`3`), `test_finance_postgres.py` (`1` suite covering RLS, triggers, maker-checker concurrency, migrations), `finance-app.test.tsx`, `finance-mocked.spec.ts`, `finance-live.spec.ts`.

### Module 7 — Faculty and HR (`modules/hr/`, `api/v1/hr.py`)
- **DB & Endpoints**: `hr_employee_number_counters` (`EMP-YYYY-NNNNNN`), `employees` (nullable `user_id` + `membership_id`, reporting hierarchy, strict transition matrix trigger `0022`), `faculty_profiles` (`ck_fac_prof_teaching_requires_active`, downward DB sync trigger on non-active employee transitions), append-only `employee_employment_history` (`xid8`), and `hr_audit_events` (`xid8`). 14 routes under `/api/v1/hr/*` including `/my/profile` and `/eligibility/faculty`.
- **Cross-Module Integration & Gaps**:
  - Enforces authoritative faculty teaching/invigilation eligibility (`modules/hr/eligibility.py`) inside `AcademicsOfferingsService`, `TimetablesService`, and `ExaminationsService` using `HRRO` advisory locking and `FOR SHARE` row locks.
  - **Missing / Identity Gaps**: `ResearchProjectsService` checks only `employment_status != 'terminated'` and `faculty_status != 'retired'` directly instead of `hr.eligibility`, leaving `on_leave` and `suspended` staff linkable as PIs/members. Employee suspension/termination/leave does **not** propagate to `InstitutionalMembership` status, `WorkflowTask` approvers, `FacilityMaintenanceRequest` assignees, `StudentServiceRequest` assignees, or already-published timetables/exam sessions. `employees` also lacks a DB check enforcing `(user_id IS NULL) = (membership_id IS NULL)` and permits unlinking.
- **Tests**: `test_hr_unit.py` (`3`), `test_hr_postgres.py` (`2`), `hr-app.test.tsx`, `hr-mocked.spec.ts`, `hr-live.spec.ts`.

### Module 8 — Campus Facilities (`modules/facilities/`, `api/v1/facilities.py`)
- **DB & Endpoints**: `facility_counters` (`AST/MNT`), `facility_campuses`, `facility_buildings`, `facility_floors`, `facility_rooms`, `facility_assets`, `facility_maintenance_requests` (`submitted -> acknowledged -> assigned -> in_progress -> resolved -> closed` + reopen + `blocks_scheduling`), append-only `facility_maintenance_history` (`xid8`), and `facility_audit_events` (`xid8`). 22 routes under `/api/v1/facilities/*`.
- **Cross-Module Integration & Gaps**:
  - Canonical 1:1 link via `academic_rooms.facility_room_id` (`0023`, `0024`), one-way 6-field DB sync triggers (`facility_rooms` / `facility_buildings` -> `academic_rooms`), API lock-out of direct edits to linked academic rooms (`ACADEMIC_ROOM_MANAGED_BY_FACILITIES`), and real-time scheduling gate `validate_academic_room_operational_and_lock` (`FACR` lock) in `TimetablesService` and `ExaminationsService`.
  - **Gaps**: Unlinked legacy `AcademicRoom` rows (`facility_room_id IS NULL`) still bypass facility hierarchy and maintenance blocks; `AcademicRoomItem` does not surface link or maintenance status in Academics/Examinations UIs; `FacilityRoom.capacity` allows `10000` vs `AcademicRoom` `5000`; `compute_room_schedule_impact` includes `draft`/`archived` timetables alongside `published`; creating blocking maintenance neither auto-notifies affected faculty/controllers (`CommsNotification`) nor checks assignee HR employment status; bidirectional package dependency exists between `facilities/availability.py` and `examinations/models.py`.
- **Tests**: `test_facilities_unit.py` (`5`), `test_facilities_postgres.py` (`2`), `facilities-app.test.tsx`, `facilities-mocked.spec.ts`, `facilities-live.spec.ts`.

### Module 9 — Placement and Career (`modules/placement/`, `api/v1/placement.py`)
- **DB & Endpoints**: `placement_counters` (`EMPR/OPP/DRV/PLC/OFR/OUT`), `placement_employers`, `placement_employer_contacts`, `placement_opportunities`, `placement_drives`, `placement_drive_opportunities`, `placement_applications`, append-only `placement_application_status_history`, `placement_interview_stages`, `placement_interviews`, `placement_offers` (vacancy lock trigger), `placement_outcomes`, and append-only `placement_audit_events` (`0025`–`0028` DB verifier RBAC & `xid8` provenance).
- **Cross-Module Integration & Gaps**:
  - Joins `Student`, `StudentAcademicAssociation`, `Department`, `Program`, `AcademicYear`, and counts published `ExaminationResult` rows (`published_exam_count`).
  - **Missing**: Authoritative CGPA, cumulative percentage, and active-backlog checks are unimplemented (`build_student_academic_snapshot` hardcodes `None`), forcing `requires_review` + manual verification before shortlisting; employer/opportunity department/program filters use JSONB arrays validated in Python rather than join tables with FKs; zero `CommsNotification` emissions for interview schedules or offers; `AnalyticsService` currently undercounts `verified_outcomes` as `0` due to filtering `verification_status == "verified_placed"`.
- **Tests**: `test_placement_unit.py` (`4`), `test_placement_postgres.py` (`4`), `placement-app.test.tsx`, `placement-mocked.spec.ts`, `placement-live.spec.ts`.

### Module 10 — Student Services and Support (`modules/student_services/`, `api/v1/student_services.py`)
- **DB & Endpoints**: `student_service_counters` (`SSR`), `student_service_categories` (department or central `NULL`), `student_service_requests`, `student_service_messages` (`public | internal_note`), append-only `student_service_assignments`, `student_service_status_history`, and `student_service_audit_events` (`0029`–`0033` actor/reassignment/reason DB provenance).
- **Cross-Module Integration & Gaps**:
  - Links `Student`, `Department`, `User` via composite tenant FKs and enforces department/central assignment scope in PostgreSQL.
  - **Missing**: Zero integration with `comms_workflows` — ticket creation, staff assignment, status resolution, closure, and message replies emit **no** `CommsNotification`; `WorkflowInstance` does not support support-ticket approval/escalation workflows; `list_assignees` does not check HR `Employee` status; `StudentServicesApp.tsx` leaks previous-tenant state on institution switch.
- **Tests**: `test_student_services_unit.py` (`4`), `test_student_services_postgres.py` (`8`), `student-services-app.test.tsx`, `student-services-mocked.spec.ts`, `student-services-live.spec.ts`.

### Module 11 — Research and Institutional Development (`modules/research/`, `api/v1/research.py`)
- **DB & Endpoints**: 12 `research_*` tables (`research_counters`, `research_projects`, `research_team_members`, `research_proposals`, `research_proposal_versions`, `research_proposal_reviews`, `research_funding_awards`, `research_funding_allocations`, `research_milestones`, `research_publications`, `research_publication_authors`, `research_project_status_history`, `research_audit_events`), plus internal consumption/retention ledger (`campusos_internal.research_consumed_events`, `retention_leases` in `0034`–`0038`).
- **Cross-Module Integration & Gaps**:
  - Links `Department`, `Program`, `AcademicTerm`, `InstitutionalMembership`, `Employee`, and `Student`, and integrates `ResearchProposalsService.decide_proposal(..., session=db)` with `WorkflowService`.
  - **Gaps**: `pi_faculty_profile_id` and `team_member.faculty_profile_id` lack DB FKs to `faculty_profiles`, and `RoleKey.FACULTY` users without HR rows can hold `"faculty"` participant entries; `finance_cost_center_code` is an unvalidated text field and allocation `utilized_amount` is updated manually without `Finance` transactions; `ResearchApp.tsx` fails to clear or reload workspace state on institution switch.
- **Tests**: `test_research_unit.py` (`6`), `test_research_postgres.py` (`7`), `research-app.test.tsx`, `research-mocked.spec.ts`, `research-live.spec.ts`.

### Module 12 — Communication, Workflows and Analytics (`modules/comms_workflows/`, `api/v1/comms_workflows.py`)
- **DB & Endpoints**: `comms_workflow_counters` (`ANN/WFD/WFI/WFT`), `workflow_definitions`, `workflow_steps`, `workflow_instances` (durable `domain_action_*` columns + `ck_wf_inst_domain_finality`), `workflow_tasks`, append-only `workflow_history`, `comms_announcements`, `comms_announcement_audiences`, `comms_announcement_reads`, `comms_notification_preferences`, `comms_notifications`, and append-only `comms_workflow_audit_events` + private `campusos_internal.cwf_consumed_events` (`0039`–`0042`).
- **Cross-Module Integration & Gaps**:
  - `WorkflowService` (`act_on_task` / `reconcile_domain_action`) executes atomic same-transaction (`session=db`) callbacks for `research_proposal`, `admission_application`, `fee_payment` (`approve` verify-only), `examination` (`approve` results-only), and `comms_announcement`.
  - **Gaps**: Only announcements auto-start workflows; all other entity workflows require manual `POST /workflows/instances` creation; `resubmit_instance` does not notify new step-1 assignees; rejecting `fee_payment` or `examination` workflows marks the workflow `rejected` without rejecting the payment or exam results; Academics, Attendance, HR, Facilities, Placement, and Student Services have zero workflow actions; no automatic notifications flow into `comms_notifications` from external modules; `AnalyticsService` has the `verified_placed` bug (`placement.verified_outcomes = 0`) and lacks domain permission checks on `announcements` and `workflows` categories; `CommsNotification` and pending `WorkflowTask` counts are invisible in `SystemBar` and `WorkspaceOverviewApp`.
- **Tests**: `test_comms_workflows_unit.py` (`4`), `test_comms_workflows_postgres.py` (`7`), `comms-workflows-app.test.tsx`, `comms-workflows-mocked.spec.ts`, `comms-workflows-live.spec.ts`.

---

## 3. End-to-End Institutional Journey Validation

### Journey A — Student Lifecycle
`Applicant → admission approval → student creation → SIS → course registration → attendance → examination → approved results → graduation`

| Step | Status | Observed Source Evidence & Gap |
| :--- | :--- | :--- |
| 1. Applicant → Admission approval | **Verified Working** | Staff cycle/applicant/application lifecycle with window validation and maker-checker decision in `modules/admissions/service.py`. (Missing: self-service applicant portal & admission fee invoice.) |
| 2. Admission approval → Student creation → SIS | **Verified Working** | `SisService.convert_approved_application` atomically allocates `STU-YYYY-NNNNNN` under `Application` `FOR UPDATE` lock with unique composite FK to `applications` and `StudentAcademicAssociation`. |
| 3. SIS → Course registration | **Verified Working** | `AcademicsOfferingsService.register_student` locks `CourseSection`, enforces `Student.status == "enrolled"`, `StudentAcademicAssociation` program/term compatibility, curriculum check, and capacity bounds. (Missing: Finance fee hold check & student self-registration.) |
| 4. Course registration → Attendance | **Verified Working** | `AttendanceManagementService` anchors `AttendanceSession` to published `TimetableSession` occurrences and validates `AttendanceRecord` via 4-column composite FK `(tenant_id, course_section_id, student_id, course_registration_id)`. |
| 5. Attendance → Examination eligibility | **Partial** | `ExaminationManagementService.evaluate_candidates` checks `CourseRegistration` & `Student`, but treats attendance as purely informational snapshots (only when caller has `attendance.report.view`) and ignores `Finance` holds; no shortage threshold enforcement. |
| 6. Examination → Approved / Published results | **Verified Working** | Multi-stage marks -> verification -> maker-checker approval -> immutable result publication (`ExaminationResult`, `xid8` audit provenance), exposed via `GET /examinations/my/results`. |
| 7. Approved results → Graduation / Standing / Transcripts | **Missing** | No CGPA/SGPA engine, credit-earned calculation, backlog ledger, transcript generation, or graduation clearance. `PATCH /sis/students/{id}` manually sets `status='graduated'` without checking credits, exams, or fees. |

### Journey B — Academic Lifecycle
`Academic year → term → course offerings → faculty assignment → timetable → room allocation → publication → attendance`

| Step | Status | Observed Source Evidence & Gap |
| :--- | :--- | :--- |
| 1. Year → Term → Offerings & Sections | **Verified Working** | GiST overlap exclusions + advisory locks (`academics/service.py`), offerings/sections (`offerings_service.py`). |
| 2. Faculty assignment & eligibility | **Verified Working** | `hr.eligibility.validate_eligible_faculty_user` enforces active `User`, active membership, scoped `faculty` role, active HR `Employee`, and `FacultyProfile.is_eligible_for_teaching`. (Missing: propagation to active published classes when staff goes on leave/terminated.) |
| 3. Room allocation & Facilities link | **Partial** | Linked `AcademicRoom` rows sync from `FacilityRoom` (`0024`) and block scheduling during blocking maintenance (`FACR` lock). Gap: unlinked `POST /academics/rooms` can create bypass rooms; timetable/exam UIs do not surface Facilities maintenance status. |
| 4. Timetable draft → Conflict check → Publication → Attendance | **Verified Working** | DST-aware conflict detection + `FOR UPDATE` DB immutability triggers (`0012`) + `v2` cloning + direct `AttendanceSession` anchoring to published `TimetableSession`s. (Missing: automatic timetable publication notifications to students/faculty.) |

### Journey C — Finance Lifecycle
`Student enrollment → fee assignment → payment → verification → receipt → financial reporting`

| Step | Status | Observed Source Evidence & Gap |
| :--- | :--- | :--- |
| 1. Enrollment → Fee assignment | **Partial** | `FinanceManagementService` validates `Student.status == "enrolled"` and active `StudentAcademicAssociation` on individual and bulk fee assignments. Gap: not triggered automatically on SIS conversion or course registration; no Admissions deposit handoff. |
| 2. Assignment → Invoice → Payment → Verification → Receipt | **Verified Working** | Transactional invoicing, offline/manual payment recording, DB-locked maker-checker verification (`0020`), automatic/manual invoice allocation, `RCPT-YYYY-NNNNNN` receipt issuance, `/my/statement`, and reversal/refund flows. Optional `WorkflowInstance` `fee_payment` verification integration works atomically. |
| 3. Financial reporting & Downstream clearance | **Partial** | Currency-grouped `reports/summary` & `AnalyticsService` finance metrics work; however, Finance does not gate `CourseRegistration`, `ExaminationCandidate` eligibility, `Examination` hall tickets, `SisService` graduation, or `Research` awards/cost centers. |

### Journey D — Faculty Lifecycle
`Employee record → faculty profile → department assignment → course eligibility → timetable → examination duties`

| Step | Status | Observed Source Evidence & Gap |
| :--- | :--- | :--- |
| 1. Employee → Faculty profile → Department | **Verified Working** | `HrService` creates `EMP-YYYY-NNNNNN`, separates `FacultyProfile` (`is_eligible_for_teaching`), enforces forward/audited transitions (`0022`), and supports department transfer. Gap: `work_email` / `user_id` linking allows unlinked records and `Employee` suspension does not update `InstitutionalMembership`. |
| 2. Course eligibility → Timetable → Exam duties | **Verified Working** | `hr.eligibility` enforces HR + RBAC eligibility across `CourseSection`, `TimetableSession`, and `ExaminationSession` invigilation with deterministic locking (`pg_advisory_xact_lock` + `FOR SHARE`). |
| 3. Faculty self-service & downstream sync | **Partial** | `/hr/my/profile`, `/attendance/*`, and `/examinations/*` work for faculty; **gap**: faculty cannot view departmental/self timetables via `academic.timetable.view` (`ROLE_PERMISSION_MATRIX` omits it for `RoleKey.FACULTY`), `Research` bypasses `hr.eligibility` (permitting `on_leave`/`suspended` staff as PIs), and maintenance/support assignees do not validate HR status. |

### Journey E — Student Support Lifecycle
`Student request → support ticket → department assignment → resolution → notification → audit`

| Step | Status | Observed Source Evidence & Gap |
| :--- | :--- | :--- |
| 1. Student request → Ticket → Dept assignment → Resolution → Audit | **Verified Working** | `StudentServicesService` routes categories to departments or central support, enforces DB-level assignee scope and cross-dept reassignment (`0031`), separates internal notes vs public replies, enforces reopen windows, and writes exact `xid8`-verified audit/history records. |
| 2. Ticket lifecycle → Notification (`CommsNotification`) | **Missing** | `StudentServicesService` never imports `comms_workflows` or emits `CommsNotification` on ticket creation, assignment, public reply, resolution, closure, or reopen. |

### Journey F — Placement Lifecycle
`Student eligibility → placement opportunity → application → selection → placement outcome`

| Step | Status | Observed Source Evidence & Gap |
| :--- | :--- | :--- |
| 1. Opportunity/Drive → Eligibility check | **Partial** | Program/department/cohort checks work; **gap**: `CGPA`, cumulative percentage, and active backlogs are hardcoded `None` (`placement/helpers.py`), always yielding `requires_review` whenever numeric academic cutoffs are configured. |
| 2. Application → Staff eligibility verification → Selection → Offer → Outcome | **Verified Working** | Concurrent duplicate-app protection, DB-enforced verifier RBAC (`0028`), shortlist/selection blocks until verified `eligible`, interview scheduling, vacancy-locked `PlacementOffer`, and `PlacementOutcome` verification. |
| 3. Notifications & Institutional analytics | **Partial** | Missing `CommsNotification` on interview/offer steps; `AnalyticsService` reports `verified_outcomes = 0` due to `"verified_placed"` status string mismatch. |

### Journey G — Institutional Workflow
`Business event → approval workflow → assigned task → decision → audit history → notification → analytics`

| Step | Status | Observed Source Evidence & Gap |
| :--- | :--- | :--- |
| 1. Business event → Workflow start | **Partial** | Only `CommsAnnouncement.submit_for_approval` auto-starts a `WorkflowInstance`. `ResearchProposal`, `AdmissionApplication`, `FeePayment`, and `Examination` require manual `POST /workflows/instances`; 7 other modules have no workflow hooks at all. |
| 2. Assigned task → Decision → Shared-tx domain execution → Audit history | **Verified Working** | `WorkflowService.act_on_task` executes shared-tx (`session=db`) adapters with durable `domain_action_*` tracking, idempotent reconciliation, `workflow.task.manage` split, maker-checker, `cwf_consumed_events` (`xid8`) audit provenance, and `WorkflowHistory`. |
| 3. Notifications & Analytics | **Partial** | `start_instance`, `act_on_task`, and `escalate_task` emit `CommsNotification`, but `resubmit_instance` does not notify step-1 assignees; notifications/tasks lack shell badges; analytics `workflows` category bypasses `workflow.report.view`. |

---

## 4. Architecture, Security & Frontend Integration Findings

### Security, Transactional & Dependency Review
1. **Tenant Isolation**: Verified across all 12 domain modules (`FORCE ROW LEVEL SECURITY` + `campusos_app NOBYPASSRLS` + composite `(tenant_id, ...)` FKs + no `DELETE` grants on immutable/audited tables).
2. **High-Priority CSRF Bug**: `PUT /api/v1/tenants/current/settings/{setting_key}` (`backend/app/api/v1/tenants.py:113-154`) does not require `X-CSRF-Token` (`get_current_identity` instead of `require_csrf_protected_session`).
3. **Analytics Correctness & Access Hygiene**:
   - `PlacementOutcome.verification_status == "verified_placed"` (`analytics_service.py:969`) mismatches `'verified'` -> permanently `0`.
   - `announcements` and `workflows` sections (`analytics_service.py:1105-1235`) do not enforce `comms.announcement.view` / `workflow.report.view`.
4. **Two-Transaction Scope Reads**: `AdmissionsService` (except `decide_application`) and `SisService` evaluate `_assert_department_scope` between two separate `tenant_session` transactions rather than locking/checking in one transaction.
5. **Package-Level Bidirectional Coupling**:
   - `facilities/availability.py` <-> `examinations/models.py` (while `examinations/service.py` -> `facilities/availability.py`).
   - `admissions/service.py` <-> `sis/models.py` (while `sis/service.py` -> `admissions/models.py`).
   - `auth` <-> `access` (`auth/service.py` -> `access/models.py`, `access/catalog.py`; `access/service.py` & `dependencies.py` -> `auth`).
   *(Runtime currently succeeds due to submodule import order, but package boundaries are not strictly acyclic DAGs.)*

### Frontend Coherency & UX Gaps
1. **Cross-Tenant State Reset Defects**:
   - **Critical**: `ExaminationsApp.tsx`, `StudentServicesApp.tsx`, and `ResearchApp.tsx` omit `user?.tenant_id` / `user?.active_membership_id` from their fetch dependencies and perform no state reset on institution switch.
   - **Partial**: `AcademicsApp.tsx` (top-level) and `FinanceApp.tsx` retain prior-tenant lookup lists/form selections across context switches; `AttendanceApp.tsx` retains stale arrays until reload finishes.
2. **Launcher & Demo Persona Leakage**:
   - `MODULE_REGISTRY` omits `requiredPermissions` on `academics` (`frontend/src/apps/registry.ts:74-83`).
   - `DesktopShell` / `AppLauncher` / `Dock` / `UniversalSearch` / `MobileShell` still filter by `demoVisibleTo` / `pinnedModules` (e.g., `Faculty (Demo)` hides `Finance` even for authorized staff) and display `"Demo Student Workspace"`, `"Module Preview Data"` banner on `/workspace/[module]`, and outdated `"M1–M12 remain scheduled"` overview text (`WorkspaceOverviewApp.tsx` / `demo-workspaces.ts`).
3. **Siloed Navigation & Search**:
   - `DesktopWindow` / `openModule(moduleId)` supports no deep-link `tab` or `recordId` parameters; `AdmissionsApplicationsTab` uses `<Link href="/workspace/sis">` (navigating out of the desktop shell without student context).
   - `UniversalSearch` (`Ctrl+K`) is static manifest substring search only; `SystemBar` and `ControlCentre` show zero live `CommsNotification` unread counts or pending `WorkflowTask` counts.
4. **Testing Coverage Gaps**:
   - Backend has `148` thorough intra-module unit/PostgreSQL tests (plus `workflow_service` orchestration across 4 domain services), **but** lacks multi-module lifecycle tests (Admission->SIS->Registration->Attendance->Exams->Results, Finance->Exam hold, HR leave->Research/Support, StudentServices->CommsNotification).
   - Frontend lacks unit tests for `MobileShell`, `ControlCentre`, `WorkspaceOverviewApp`, institution switching across `ExaminationsApp`/`StudentServicesApp`/`ResearchApp`/`FinanceApp`/`AcademicsApp`, and cross-module UI navigation E2E tests.
