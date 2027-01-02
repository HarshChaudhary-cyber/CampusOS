# CampusOS — Integration Implementation Roadmap (`CAMPUSOS-023`)

> **Baseline Commit**: `a03b3b05638eca2260c51a378b2d803978ba3c49`
> **Architecture Constraint**: Maintain the CampusOS modular monolith (FastAPI + PostgreSQL 16 + SQLAlchemy + Alembic + Next.js desktop shell). Do **not** split into microservices, introduce external message brokers/Kubernetes, or relax RLS/RBAC/audit provenance guarantees.

---

## 1. Integration State Summary & Ranking Criteria

| Classification | Current Scope |
| :--- | :--- |
| **1. Verified Working** | PostgreSQL RLS + tenant session isolation across all 12 modules; Admissions -> SIS conversion; SIS + Academics -> Registration; Academics -> Attendance; Academics + HR + Facilities -> Timetable & Exam scheduling; SIS + Academics -> Finance invoicing/payments/maker-checker receipts; HR eligibility -> Academics & Exams; Facilities room lock & `0024` room sync; Placement DB eligibility verifier provenance; Student Services DB assignment/reason provenance; Research DB retention/lease ledger; Comms & Workflows shared-tx (`session=db`) adapters for `research_proposal`, `admission_application`, `fee_payment`, `examination`, and `comms_announcement`. |
| **2. Partially Implemented** | Attendance -> Examination eligibility (informational snapshot only, no shortage gate); Placement eligibility (CGPA/backlog inputs hardcoded `None`); Workflow triggers (auto-start on announcements only, manual elsewhere; `resubmit_instance` omits notifications; `fee_payment`/`examination` workflow rejection does not transition entity); HR status sync (faculty profile only, not research/support/facilities/memberships); Facilities unlinked legacy rooms & hidden UI maintenance status; Analytics (12 categories exist, but Placement verified outcomes filter bug + `announcements`/`workflows` perm bypass); Frontend shell context reset (3 apps broken, 2 partial). |
| **3. Missing** | In-process notification emission (`CommsNotification`) from external business modules; SystemBar notification bell & workflow-task drawer; Admissions <-> Finance deposit/fee confirmation; Finance holds on Course Registration, Examination eligibility, & Graduation; Consolidated CGPA/SGPA/credit/backlog ledger, transcripts & graduation validation; Research <-> Finance cost-center ledger; Student & Faculty self-service portals for SIS/Academics/Timetables; Live cross-module search (`UniversalSearch`) and window deep-linking; Multi-module end-to-end journey tests. |

Each roadmap phase below is prioritized using four weighted criteria:
1. **Security**: Eliminating CSRF, cross-tenant state leakage, and analytics/permission gaps.
2. **Data Integrity**: Closing split-transaction scope windows, missing DB FKs, and broken metric/status invariants.
3. **User Impact**: Turning 12 isolated module apps into daily connected workflows for students, faculty, and staff.
4. **Technical Dependencies**: Building shared prerequisites (e.g., in-process notification helper, academic ledger) before downstream consumers (Placement, Graduation, Workflows).

---

## 2. Prioritized Implementation Roadmap

### Phase 0 (`P0` / `CAMPUSOS-023R`) — Security, Context-Switch & Integrity Prerequisites
*Must execute before adding new cross-module business automation.*

| ID | Work Item | Exact Source Target | Priority Rationale | Status |
| :--- | :--- | :--- | :--- | :--- |
| **P0-1** | Require `require_csrf_protected_session` on `PUT /api/v1/tenants/current/settings/{setting_key}` | [`backend/app/api/v1/tenants.py`](../../backend/app/api/v1/tenants.py) | Closes state-mutating endpoint lacking `X-CSRF-Token` validation. | **Completed (`CAMPUSOS-023R1`)** |
| **P0-2** | Enforce `user?.tenant_id` + `user?.active_membership_id` reset & request-sequence guards on institution switch across all frontend apps | `ExaminationsApp.tsx`, `StudentServicesApp.tsx`, `ResearchApp.tsx`, `AcademicsApp.tsx` (top-level lookups), `FinanceApp.tsx` (academic lookups), `AttendanceApp.tsx` (eager reset), `AccessControlApp.tsx`, plus `DesktopShell.tsx` optional window cleanup | Prevents cross-tenant data remnants in React state when switching institutions. | **Completed (`CAMPUSOS-023R2`)** |
| **P0-3** | Fix `AnalyticsService` `PlacementOutcome.verification_status` bug (`"verified_placed"` -> `"verified"`) and require `comms.announcement.view` / `workflow.report.view` intersection on categories 11 & 12 | [`backend/app/modules/comms_workflows/analytics_service.py`](../../backend/app/modules/comms_workflows/analytics_service.py) | Fixes permanently zeroed `placement.verified_outcomes` and prevents analytics permission over-exposure. | **Completed (`CAMPUSOS-023R3`)** |
| **P0-4** | Add `requiredPermissions` for `"academics"` in `MODULE_REGISTRY`, decouple `auth`/`rbac` visibility from `demoVisibleTo` / `pinnedModules` when real user roles exist, and replace `"Demo Student Workspace"` / `DemoBoundaryBanner` notices on live routes | [`registry.ts`](../../frontend/src/apps/registry.ts), [`workspace/[module]/page.tsx`](../../frontend/src/app/workspace/%5Bmodule%5D/page.tsx), `WorkspaceOverviewApp.tsx`, `SystemBar.tsx`, `DesktopShell.tsx`, `MobileShell.tsx` | Prevents misleading "preview/mocked" banners on live routes and fixes module visibility discrepancies for real authenticated roles. | **Completed (`CAMPUSOS-023R5`)** |
| **P0-5** | Unify split two-transaction `tenant_session` read-check-mutate patterns in `AdmissionsService` and `SisService` into single-transaction lock + scope check; block `ExaminationManagementService.transition_examination` from bypassing `approve_results` / `publish_results` row invariants | [`admissions/service.py`](../../backend/app/modules/admissions/service.py), [`sis/service.py`](../../backend/app/modules/sis/service.py), [`examinations/service.py`](../../backend/app/modules/examinations/service.py) | Eliminates TOCTOU windows and result publication state bypasses. | **Completed (`CAMPUSOS-023R4`)** |

---

### Phase 1 (`P1`) — Recommended First Integration Workflow: **In-Process Event & Notification Backbone (`CommsNotification` + Shell Surface + Support/Placement/Facilities Wiring)**

**Why this should be the FIRST cross-module business workflow implemented:**
1. **Zero Schema Bloat / Reuses Proven `0039`–`0042` Infrastructure**: `comms_notifications` (`dedupe_key`, `is_mandatory`, `entity_type`, `entity_id`), `CommsNotificationPreference`, and `WorkflowService` already exist and pass RLS/audit verification—yet zero external modules call them.
2. **Highest Cross-Module User Value with Lowest Dependency Risk**: Connects **Student Services** (completing Journey E end-to-end), **Placement** (interview/offer notifications in Journey F), **Facilities** (blocking maintenance alerts to scheduled faculty/exam controllers in Journey B/D), **Examinations** (result publication notices), **Finance** (payment receipt notices), and **Workflows** (`resubmit_instance` assignee notifications + SystemBar unread badge).
3. **Clean Monolith Boundary**: Exposing a small, dedicated in-process notification service/contract (`app/modules/comms_workflows/notifications.py` or a neutral `core/events` dispatch contract injected/imported cleanly without importing domain services back into business modules) adds zero circular dependencies!

**Deliverables in Phase 1:**
- Lightweight `NotificationPublisher` / `dispatch_module_notifications(..., session=db)` helper inside `comms_workflows` (importing only `access`/`tenants`/`comms_workflows` models—**zero imports of business modules**, guaranteeing acyclic direction `Any Business Module -> comms_workflows.notifications`).
- Wire `session=db` transactional `CommsNotification` emission (`dedupe_key` idempotent) into:
  1. **Student Services (`Journey E` completion)**: ticket created -> department staff notified; ticket assigned/reassigned -> assignee notified; public staff reply / resolved / closed / reopened -> student & assignee notified.
  2. **Workflows (`Journey G`)**: `resubmit_instance` notifies step-1 assignees; optional auto-start policy setting on `ResearchProposal.submit`, `AdmissionApplication.submit`, and `FeePayment` (when active `WorkflowDefinition` exists for that `target_domain`, matching `CommunicationService.submit_for_approval`!).
  3. **Facilities -> Academics / Examinations (`Journey B/D`)**: creating a `blocks_scheduling=True` maintenance request notifies assigned faculty on affected `TimetableSession`s and invigilators/exam controllers on affected `ExaminationSession`s (fixing `compute_room_schedule_impact` to distinguish `published` vs `draft` timetables).
  4. **Examinations, Finance & Placement**: notify student on `publish_results`, `verify_payment` receipt issuance, interview scheduling, and offer creation.
- **Frontend SystemBar Integration**: Lightweight polling/focus-refresh unread badge + compact notification & pending-task popover in `SystemBar.tsx` and `MobileShell.tsx`, backed by shared refresh trigger cleanly clearing on tenant switch.

---

### Phase 2 (`P2`) — **Consolidated Academic Standing, Credit/CGPA/Backlog Ledger & Clearance Engine (`M4 + M6 → M5 → M2 & M9`)**
*Unblocks Journeys A (Graduation/Standing), C (Finance Clearance), and F (Automated Placement Eligibility).*

1. **Authoritative Student Academic Ledger (`academics` / `sis` / `examinations`)**:
   - Aggregate published, approved `ExaminationResult` records weighted by `Course.credits` per term (`SGPA`) and cumulatively (`CGPA`, `cumulative_percentage`, `earned_credits`, `active_backlogs`), updated transactionally on `ExaminationMarksResultsService.publish_results` and post-publication result corrections.
   - Replace hardcoded `None` fields in `PlacementHelpers.build_student_academic_snapshot` (`placement/helpers.py`) with real ledger queries while retaining staff verification (`placement.eligibility.evaluate`) for overrides/unmapped external cohorts.
2. **Configurable Institutional Clearance & Policy Engine**:
   - **Attendance Shortage Rule (`M4 → M5`)**: Tenant policy threshold (e.g., 75%) evaluated during `ExaminationsService.evaluate_candidates`, placing sub-threshold candidates in `pending_condonation` / `ineligible_attendance` unless explicitly overridden with mandatory audited justification.
   - **Finance No-Dues Clearance (`M6 → M3, M5, M2`)**: Query `FeeInvoice` overdue/unpaid balances during `CourseRegistration` (optional hold flag), `Examination` candidate eligibility/hall tickets, and `SIS` graduation.
   - **Graduation Validation (`M3 + M5 + M6 → M2`)**: Require curriculum credit completion, zero unresolved backlogs, and zero overdue finance dues before transitioning `Student.status` to `'graduated'` (or audited institutional override), plus read-only academic transcript DTO/view.

---

### Phase 3 (`P3`) — **Admissions → Finance Deposit Handoff & Self-Service Student / Faculty Portals (`M1 → M6 → M2`, `M2/M3/M5`)**

1. **Admissions Fee & Deposit Flow (`M1 → M6 → M2`)**:
   - Optional `AdmissionCycle` deposit/fee structure linkage generating a `FeeInvoice` on admission offer acceptance/approval and validating `paid`/waived clearance before `SisService.convert_approved_application` completes enrollment (matching [CORE_WORKFLOWS.md](../product/CORE_WORKFLOWS.md) Step 4).
2. **Student & Faculty Self-Service Backend + UI Endpoints**:
   - Add `GET /api/v1/sis/my/profile` honoring existing `student.self.view` permission (`RoleKey.STUDENT`).
   - Add read-only self-service `GET /api/v1/academics/my/registrations` and `GET /api/v1/academics/my/timetable` for `STUDENT` (`academic.self.view`), and grant `academic.timetable.view` / `academic.section.view` scope (department / assigned-session scoped) to `RoleKey.FACULTY`.

---

### Phase 4 (`P4`) — **Identity Lifecycle Sync, HR-Research Alignment & Research-Finance Governance (`M7 + M11 ↔ M6`)**

1. **Unified Identity & Employee Lifecycle Propagation**:
   - Enforce DB parity constraint or explicit linkage workflow for `(employees.user_id, employees.membership_id)`; trigger advisory review or status alert when an `Employee` transitions to `suspended` or `terminated` so active `InstitutionalMembership`, pending `WorkflowTask`s, open `FacilityMaintenanceRequest` / `StudentServiceRequest` assignments, `ResearchProject` PIs, and future published `TimetableSession` / `ExaminationSession` slots are surfaced and reassigned safely.
2. **Research <-> HR & Finance Integration**:
   - Add `ResearchProjectsService` validation via `hr.eligibility` (or explicit PI eligibility helper rejecting `on_leave`/`suspended` staff) and enforce composite DB FKs for `pi_faculty_profile_id` / `team_member.faculty_profile_id`.
   - Replace free-text `ResearchFundingAward.finance_cost_center_code` with a validated `FinanceCostCenter` / grant budget ledger and route `ResearchFundingAllocation.utilized_amount` through audited Finance expenditure/voucher entries (with `WorkflowService` support on awards/allocations/milestones).

---

### Phase 5 (`P5`) — **Frontend Cross-Module Navigation, Live Search & Package Decoupling (`Architecture Hygiene`)**

1. **Desktop Window Deep-Linking & Record Jump Actions**:
   - Extend `DesktopWindow` / `openModule(moduleId, initialParams?)` (`src/types/desktop.ts`, `DesktopShell.tsx`, `WindowHost.tsx`) so clicking a converted student in `Admissions`, a student row in `SIS`, a room in `Timetables`/`Examinations`, or a pending task in `CommsWorkflowsApp` opens the target desktop window directly on the relevant tab and record ID (with mobile equivalent in `MobileShell.tsx`), while eliminating external `/workspace/[module]` route breaks from inside Desktop mode.
2. **Federated `UniversalSearch` (`Ctrl+K`)**:
   - Add a lightweight `GET /api/v1/search?q=...` endpoint (permission-filtered, SQL-scoped per module) enabling `Ctrl+K` to jump directly to Students, Courses, Invoices, Rooms, Research Projects, and Support Tickets alongside module apps.
3. **Package Dependency Decoupling (Acyclic Monolith Refactor)**:
   - Eliminate all bidirectional Python package edges (`facilities` <-> `examinations`, `admissions` <-> `sis`, `auth` <-> `access`, `academics` <-> `sis`) by moving shared read contracts/status queries or `session=db` interfaces into `contracts.py` / shared read helpers while keeping database schemas and public APIs unchanged.

---

## 3. Cross-Module Integration Testing Plan

Every integration phase above must land with tests in both `backend/tests/` (unit + live PostgreSQL RLS/trigger/concurrency) and `frontend/tests/` (`vitest` + Playwright `*-live.spec.ts`):

| Integration Test Suite (New / Extended) | Scopes Verified |
| :--- | :--- |
| **`test_cross_module_student_journey_postgres.py`** | Single PostgreSQL transaction/flow test chaining `Admission -> Decision (Workflow/Direct) -> SIS Conversion -> Offering Registration -> Attendance Marking -> Attendance Shortage -> Exam Eligibility & Finance Hold -> Results -> CGPA Ledger -> Graduation Guard` + tenant isolation. |
| **`test_cross_module_notifications_postgres.py`** | Verifies idempotent `dedupe_key` `CommsNotification` emission across `Student Services`, `Workflows` (`resubmit_instance`), `Facilities` maintenance blocks, `Placement` offers, `Examinations` publication, and rollback safety (no notification persisted when business transaction rolls back). |
| **`test_cross_module_hr_facilities_postgres.py`** | Verifies HR suspension/leave effects across `Research` PI selection, `Student Services` / `Facilities` assignee eligibility, and `Facilities` maintenance impact filtering (`published` vs `draft`). |
| **`frontend/tests/unit/context-switch-isolation.test.tsx`** | Parameterized Alpha -> Beta context-switch test asserting **zero** stale records across all 12 app components (`ExaminationsApp`, `StudentServicesApp`, `ResearchApp`, `FinanceApp`, `AcademicsApp`, etc.) and `AccessControlApp`. |
| **`frontend/tests/e2e/cross-module-journeys-live.spec.ts`** | Full-stack Playwright desktop + mobile journeys exercising deep links (`Admissions -> SIS -> Academics -> Finance/Exams -> SystemBar Notifications -> Workflow Approval`) and permission boundaries. |
