# CampusOS — User Roles, Scopes & Permissions

## 1. Authentication vs. Authorization (Clear Separation)

CampusOS strictly separates **Authentication** (*verifying who the user is*) from **Authorization** (*deciding what that verified user can do inside a specific tenant and scope*):

| Layer | Responsibility | Mechanisms in CampusOS |
| :--- | :--- | :--- |
| **Authentication (Identity)** | Proves actor identity and binds them to an active university `tenant_id` (or `PLATFORM` for SaaS ops). | `Argon2id` password verification or University **OIDC SSO** (Google Workspace / Microsoft Entra ID); **TOTP MFA** mandatory for privileged roles (`university_admin`, `registrar`, `exam_controller`, `finance_staff`, `platform_super_admin`); `HttpOnly; Secure; SameSite=Lax` rotating session cookies. |
| **Authorization (Access Control)** | Evaluates whether the authenticated actor may execute `action` on `target_record` within `tenant_id`. | Backend policy engine checking `(tenant_id, role_key, action, scope_type, scope_id, record_state)` + PostgreSQL Row-Level Security (RLS). |

### Non-Negotiable Security Rules
1. **Strict Tenant Isolation**: Every institutional record belongs to exactly one `tenant_id` (University). Cross-tenant reads or writes are impossible by construction (enforced in both API policy middleware and PostgreSQL Row-Level Security).
2. **Backend Enforcement Only**: The CampusOS Desktop Shell hides unauthorized apps purely for usability. **Hiding an icon is never security.** Every REST endpoint and resource query validates `(actor_id, tenant_id, role, scope, action, target_record)`.
3. **No Self-Privilege Escalation**: Students, applicants, faculty, and general staff cannot assign or modify roles, scopes, or permissions—neither for themselves nor others.
4. **Departmental Isolation**: A Department Head (`department_head`) has authority *only* within explicitly assigned Department IDs and never inherits automatic access to unrelated departments.
5. **Platform Super Admin Zero-Default-Data-Access**: `platform_super_admin` manages SaaS tenant provisioning, billing, and health metrics. It has **no unrestricted access to private university records** (student PII, grades, counseling notes, fee ledgers). Troubleshooting requires a time-bound, tenant-approved **Support Access Grant** (Just-in-Time break-glass) with mandatory reason and immutable audit logging.

---

## 2. Permission Scopes (7 Hierarchy Levels)

A role assignment is always paired with one or more **Scope Bindings** (`role_assignments(user_id, tenant_id, role, scope_type, scope_id)`):

| Scope Level | Code | Description & Example |
| :--- | :--- | :--- |
| **Platform** *(Non-Tenant)* | `PLATFORM` | SaaS infrastructure & tenant metadata only (never private institutional records without JIT grant). |
| **Institution** | `INSTITUTION` | Entire university tenant across all campuses. |
| **Campus** | `CAMPUS` | Specific physical campus within a multi-campus university. |
| **Department** | `DEPARTMENT` | Specific academic or administrative department (e.g., Computer Science). |
| **Program** | `PROGRAM` | Specific degree/program (e.g., B.Tech CSE, MBA). |
| **Course** | `COURSE` | Specific course offering in a term (e.g., CS301 — Fall 2026). |
| **Class / Section** | `SECTION` | Specific student cohort/section (e.g., B.Tech CSE Sem 5 — Section A). |
| **Individual Record** | `SELF` / `ASSIGNED` | Actor's own profile/records, assigned advisees, or linked ward(s) for verified Parents/Guardians. |

---

## 3. Action Primitives

Permissions distinguish five explicit action primitives (plus `PUBLISH`/`EXPORT` sub-capabilities inside sensitive workflows):

- **`V` (View)**: Read record metadata/details within bound scope.
- **`C` (Create)**: Create new draft/pending records within bound scope.
- **`E` (Edit)**: Modify mutable fields on existing records before state lock.
- **`A` (Approve)**: Transition workflow states (e.g., approve admission, publish timetable, approve attendance correction, finalize & publish exam results, approve refunds).
- **`D` (Delete)**: Soft-delete/archive non-official drafts only. **Official academic, financial, and audit records cannot be hard-deleted by any role.**

---

## 4. Catalog of the 18 Roles

| # | Role Key | Role Name | Default Max Scope | Primary Responsibility |
| :--- | :--- | :--- | :--- | :--- |
| 1 | `platform_super_admin` | Platform Super Administrator | `PLATFORM` | Tenant lifecycle, platform health, audited JIT support access only. |
| 2 | `university_admin` | University Administrator | `INSTITUTION` / `CAMPUS` | Institutional setup, role assignments, campus configuration, oversight. |
| 3 | `registrar` | Registrar / Academic Administrator | `INSTITUTION` / `CAMPUS` | Admissions sign-off, SIS master governance, calendars, graduation, statutory exports. |
| 4 | `department_head` | Department Head (HOD) | `DEPARTMENT` | Department curricula, faculty allocation, timetable review, attendance overrides/approvals. |
| 5 | `faculty` | Faculty Member | `COURSE` / `SECTION` / `SELF` | Course delivery, session attendance marking, internal marks entry, advisee view. |
| 6 | `exam_controller` | Examination Controller | `INSTITUTION` / `CAMPUS` | Exam schedules, hall tickets, seating, moderation, official result approval & publishing. |
| 7 | `finance_staff` | Finance Department | `INSTITUTION` / `CAMPUS` | Fee structures, ledger adjustments, payment verification, receipts, refunds, accounting exports. |
| 8 | `hr_staff` | HR Department | `INSTITUTION` / `CAMPUS` | Employee profiles, recruitment, leave rules, payroll inputs, confidential HR docs. |
| 9 | `placement_staff` | Placement Department | `INSTITUTION` / `CAMPUS` | Companies, job postings, eligibility checks, placement drives, analytics. |
| 10 | `student` | Student | `SELF` | Own timetable, attendance, fee payments/receipts, exam registration/results, support tickets. |
| 11 | `parent_guardian` | Parent / Guardian *(Optional)* | `ASSIGNED` (Ward) | View-only (unless fee-paying) access to linked student's attendance, timetable, fees, published results (subject to tenant policy & DPDP consent/age rules). |
| 12 | `librarian` | Librarian | `CAMPUS` | Library catalog, circulation (issue/return/reservations), library fines & no-dues. |
| 13 | `hostel_warden` | Hostel Warden | `CAMPUS` (Assigned Block) | Hostel room inventory, allotments, student curfew/leave logs, hostel complaints. |
| 14 | `transport_admin` | Transport Administrator | `CAMPUS` | Routes, vehicles, drivers, bus pass allocations. |
| 15 | `lab_manager` | Laboratory Manager | `DEPARTMENT` / `CAMPUS` (Assigned Labs) | Lab equipment inventory, safety/calibration logs, lab slot approvals. |
| 16 | `research_coordinator` | Research Coordinator | `INSTITUTION` / `DEPARTMENT` | Grants, proposals, publications, patents/IP, PhD milestones, accreditation research packs. |
| 17 | `student_support_staff` | Student Support Staff | `CAMPUS` / `ASSIGNED` | Helpdesk tickets, grievances, welfare requests; *only certified Counselors* see counseling notes. |
| 18 | `maintenance_staff` | Maintenance Staff | `CAMPUS` / `ASSIGNED` | View & update assigned campus facility maintenance work orders. |

---

## 5. Role–Permission Matrix Across the 12 Modules

**Legend**: `V` View | `C` Create | `E` Edit | `A` Approve | `D` Delete (Drafts) | `—` No Access | `*` Strictly scoped to own/assigned records or sub-domain.

| Role | M1 Admissions | M2 SIS | M3 Academics | M4 Attendance | M5 Exams & Results | M6 Finance & Fees | M7 HR | M8 Facilities | M9 Placement | M10 Support | M11 Research | M12 Comms & BI |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Platform Super Admin** | — *(JIT)* | — *(JIT)* | — *(JIT)* | — *(JIT)* | — *(JIT)* | — *(JIT)* | — *(JIT)* | — *(JIT)* | — *(JIT)* | — *(JIT)* | — *(JIT)* | Platform Ops |
| **University Admin** | V | V,E,A | V,C,E,A | V | V *(No Marks Edit)* | V,A | V,A | V,A | V | V *(No Counseling)* | V | V,C,E,A |
| **Registrar** | V,C,E,A | V,C,E,A | V,C,E,A | V,A | V,A *(Co-sign)* | V | V *(Faculty)* | V *(No-dues)* | V | V,A *(Certs)* | V | V,C,E,A |
| **Department Head** | V,A *(Dept)* | V *(Dept)* | V,C,E,A *(Dept)* | V,A *(Dept)* | V *(Dept Summary)* | — | V,A *(Dept Leave)* | V *(Dept Labs)* | V *(Dept Stats)* | V *(Advising)* | V,A *(Dept)* | V,C *(Dept)* |
| **Faculty Member** | V *(Reviewer)* | V *(Course/Adv)* | V *(Assigned)* | V,C,E *(Course)* | V,C,E *(Assigned Marks)* | — | V,C *(Own Leave)* | V,C *(Lab Book)* | — | V,C *(Advising)* | V,C,E *(Own)* | V,C *(Class)* |
| **Exam Controller** | — | V *(Exam Data)* | V *(Courses)* | V *(Eligibility)* | V,C,E,A *(Full)* | V *(Exam Fee Status)* | — | V *(Exam Rooms)* | — | V *(Exam Griev)* | — | V,C *(Exam)* |
| **Finance Staff** | V *(Fee Check)* | V *(Billing)* | V *(Programs)* | — | V *(Clearance Flag)* | V,C,E,A | V *(Payroll Sync)* | V *(Fines/Hostel)* | — | V *(Scholarships)* | V *(Grant Spend)* | V,C *(Finance)* |
| **HR Staff** | — | — | V *(Workload)* | — | — | V *(Payroll Export)* | V,C,E,A | — | — | — | V *(Faculty Output)* | V,C *(HR)* |
| **Placement Staff** | — | V *(Career/CGPA)* | V *(Programs)* | — | V *(CGPA/Backlogs)* | — | — | — | V,C,E,A | — | — | V,C *(Placement)* |
| **Student** | V,C *(Applicant)* | V *(Self)* | V,C *(Reg Self)* | V *(Self)* | V,C *(Reg/Self)* | V,C *(Pay Self)* | — | V,C *(Req Self)* | V,C,E *(Profile)* | V,C *(Self)* | V,C *(PhD/Pub Self)* | V *(Scoped)* |
| **Parent / Guardian** | V *(Ward)* | V *(Ward)* | V *(Ward TT)* | V *(Ward)* | V *(Ward Published)* | V,C *(Pay Ward)* | — | V *(Hostel Info)* | — | V,C *(Ward Req)* | — | V *(Scoped)* |
| **Librarian** | — | V *(ID/Status)* | — | — | — | V,C *(Fine Post)* | — | V,C,E,A *(Library)* | — | — | V *(Repo)* | V,C *(Library)* |
| **Hostel Warden** | — | V *(Resident)* | — | — | — | V *(Hostel Dues)* | — | V,C,E,A *(Hostel)* | — | V *(Hostel)* | — | V,C *(Hostel)* |
| **Transport Admin** | — | V *(Subscriber)* | — | — | — | V *(Route Dues)* | — | V,C,E,A *(Transport)* | — | V *(Transport)* | — | V,C *(Transport)* |
| **Lab Manager** | — | V *(Lab Roster)* | V *(Lab TT)* | — | — | — | — | V,C,E,A *(Labs)* | — | — | V *(Lab Assets)* | V *(Lab)* |
| **Research Coordinator** | — | V *(PhD)* | V *(PhD Regs)* | — | — | V *(Grants)* | V *(Faculty)* | V *(Lab Grants)* | — | — | V,C,E,A | V,C *(Research)* |
| **Student Support Staff** | — | V *(Basic)* | V *(TT)* | V *(Flags)* | — | — | — | V *(Hostel/Ref)* | — | V,C,E,A *(Sub-scoped)* | — | V,C *(Support)* |
| **Maintenance Staff** | — | — | — | — | — | — | — | V,E *(Assigned WO)* | — | — | — | V *(Work Orders)* |

> [!CAUTION]
> **Confidentiality Partition (M10 Counseling & M7 HR)**: `university_admin` and `registrar` do **NOT** gain access to individual psychological counseling notes (`SUP-04`) or raw employee disciplinary/medical files (`HRM-06`). Those require explicit sub-role privileges (`counselor`, `hr_confidential`) enforced at the API and database policy layers.

---

## 6. Especially Sensitive Operations & Safeguards

The following operations require elevated controls beyond basic role checks:

| Operation | Authorized Roles | Mandatory Control |
| :--- | :--- | :--- |
| **Role Assignment / Privilege Grant** | `university_admin` | Cannot grant higher privilege than self; MFA required; audit-logged + alert to security contacts. |
| **Admission Final Approval & ID Issuance** | `registrar`, `university_admin` | Requires verified documents + payment confirmation (or logged waiver); immutable intake snapshot. |
| **Post-Lock Attendance Modification** | `faculty` (request) → `department_head` (approve) | Dual-actor maker-checker after configurable edit window (e.g., 24–48h); preserves before/after values. |
| **Exam Eligibility Override** | `exam_controller`, `registrar` | Requires written justification code; visible in Exam Audit Report; blocked for Faculty/Students. |
| **Marks Moderation & Result Publishing** | `exam_controller` (with optional `registrar` co-sign) | Strict state machine (`Draft → Verified → Moderated → Approved → Published`); MFA recommended; **AI strictly forbidden**. |
| **Post-Publication Marks Change (Revaluation)** | `exam_controller` | Creates version `v(N+1)` of result record; never overwrites `v(N)` silently. |
| **Fee Waiver / Ledger Credit Note / Refund** | `finance_staff` (create) → Senior Finance / `university_admin` (approve) | Maker-checker above configurable amount threshold; append-only ledger entry. |
| **Bulk PII Export (Students / Staff / Results)** | `registrar`, `exam_controller`, `finance_staff`, `hr_staff` | Scoped to domain, watermarked/logged in `audit_logs` with row count and filter criteria. |
| **Counseling Record Access** | Assigned `counselor` sub-role only | Isolated table/ACL; zero admin/faculty/support-impersonation visibility. |
| **Platform Support Tenant Access (JIT)** | `platform_super_admin` | Requires active tenant-approved ticket ID + expiry (e.g., 2 hours); tenant admin receives notification and audit transcript. |

---

## 7. Realistic Authorization Decision Examples

| Scenario | Actor & Scope | Requested API Action | Decision & Enforcement Reason |
| :--- | :--- | :--- | :--- |
| **Cross-Department Lookup** | `department_head` (`DEPARTMENT: CSE`) | `GET /api/v1/students?department_id=MECH` | **DENY (`403`)** — Scope binding restricts actor to `CSE`; unrelated departments are isolated. |
| **Post-Lock Attendance Edit** | `faculty` (`COURSE: CS301`) | `POST /api/v1/attendance/sessions/{id}/mark` after 48h lock | **DENY (`409/403`)** — Lock expired; must submit `POST /attendance/corrections` for `department_head` approval. |
| **Faculty Approving Own Marks** | `faculty` (`COURSE: CS301`) | `POST /api/v1/examinations/cycles/{id}/publish-results` | **DENY (`403`)** — Publishing requires `exam_controller` role + `Moderated/Approved` state. |
| **Student Role Escalation** | `student` (`SELF`) | `PATCH /api/v1/students/me` with `{"role": "exam_controller"}` | **DENY (`422/403`)** — `Pydantic extra="forbid"` rejects unknown fields; role mutations allowed only via `/admin/role-assignments` by `university_admin`. |
| **Admin Reading Counseling Notes** | `university_admin` (`INSTITUTION`) | `GET /api/v1/support/counseling/{case_id}` | **DENY (`403`)** — Confidential counseling partition permits assigned `counselor` sub-role only. |
| **Platform Admin Viewing Student PII** | `platform_super_admin` (`PLATFORM`) without grant | `GET /api/v1/students/{id}` on Tenant A | **DENY (`403`)** — Zero default tenant data access; requires active tenant-approved `SupportAccessGrant`. |
| **Cross-Tenant ID Forgery** | `registrar` (`Tenant A`) | `GET /api/v1/students/{tenant_b_student_id}` | **DENY / NOT FOUND (`404`)** — Tenant context bound to Tenant A session + PostgreSQL RLS filters out Tenant B rows. |

---

## 8. Implemented Foundation RBAC Model (`CAMPUSOS-007`)

CAMPUSOS-007 implements the foundational membership, scope, and authorization engine in [catalog.py](../../backend/app/modules/access/catalog.py), [models.py](../../backend/app/modules/access/models.py), and [evaluator.py](../../backend/app/modules/access/evaluator.py):

- **Seeded Baseline Catalog (`roles`, `permissions`, `role_permissions`)**: Seeds all 18 canonical roles (`platform_super_admin` under `PLATFORM`; 17 institutional roles) and baseline foundation permissions (`institution.view`, `institution.manage`, `membership.view`, `membership.invite`, `membership.approve`, `membership.revoke`, `role.view`, `role.assign`, `role.manage`, `department.view`, `department.manage`, `audit.view`, `course.resource.view`, `student.self.view`, `platform.tenant.view`, `platform.tenant.manage`, `platform.role.assign`, `platform.audit.view`), extended by implemented domain catalogs (`academic.*`, `admissions.*`, `sis.*`, `attendance.*`, `exams.*`, `finance.*`, `hr.*`, `facilities.*`, `placement.*`, `student_service.*`, and `research.*` under `CAMPUSOS-021`: 19 permissions mapped across `university_admin`, `research_coordinator` + `audit.view`, department-scoped `department_head`, own/participating-scoped `faculty`, read-only `student`, and read-only `finance.funding.view` for `finance_staff`). Runtime DB role `campusos_app` receives `SELECT`-only access on these catalog tables.
- **Institutional vs. Platform Separation**: University roles bind exclusively to `(tenant_id, membership_id)` via `membership_role_assignments` (`INSTITUTION`, `DEPARTMENT`, `COURSE`, `SELF` scopes), whereas `platform_role_assignments` stays strictly non-tenant (`PLATFORM` only).
- **Deferred Module Permissions**: Remaining domain permissions for Communications & Analytics (`M12`) and future expanded capabilities remain deferred until their respective milestones.
