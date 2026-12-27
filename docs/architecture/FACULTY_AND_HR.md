# CampusOS — Faculty & HR Management Foundation (`CAMPUSOS-017`)

## 1. Domain Model & Separation of Concerns

The Faculty & HR Management module separates institutional HR employment records from general login identity (`users`) and academic teaching attributes (`faculty_profiles`), while preserving strict tenant isolation (`tenant_id` + PostgreSQL RLS).

| Entity | Table | Purpose & Key Invariants |
| :--- | :--- | :--- |
| **HR Counter** | `hr_employee_number_counters` | Per-tenant, per-year sequence allocator for `EMP-<YYYY>-<NNNNNN>` via `INSERT ... ON CONFLICT DO UPDATE ... RETURNING last_seq`. |
| **Employee** | `employees` | Institutional employment record anchored to `departments` (`(tenant_id, department_id)`), optional `users` (`user_id`), optional `(tenant_id, membership_id)` (`institutional_memberships`), and optional self-referential `reporting_manager_employee_id` (`<> id`). Staff without login accounts (`user_id IS NULL`) are first-class supported. Employee deletion is blocked at DB grant and trigger levels. |
| **Faculty Profile** | `faculty_profiles` | Academic profile separated 1:1 per faculty employee (`(tenant_id, employee_id)`). Requires parent `employees.employee_type = 'faculty'`. Stores `academic_rank`, `highest_qualification`, `specialization`, `research_interests`, `professional_bio`, `orcid_or_scholar_id`, `faculty_joining_date`, `faculty_status` (`active \| on_leave \| inactive \| retired`), and `is_eligible_for_teaching`. |
| **Employment History** | `employee_employment_history` | Append-only chronological record (`initial_appointment`, `profile_update`, `designation_change`, `department_transfer`, `employment_type_change`, `status_change`, `leave_change`, `suspension`, `termination`, `reactivation`) capturing `previous_values_json`, `new_values_json`, `effective_date`, `reason`, and `actor_user_id`. Protected by `SELECT, INSERT` grants and `trg_prevent_hr_history_mutation`. |
| **HR Audit Trail** | `hr_audit_events` | Append-only audit log with server-enforced `xid8` transaction provenance (`created_txid`) and `trg_prevent_hr_audit_mutation`. Generic logs/audit payloads redact sensitive free-text values (`work_phone`, `notes`). |

---

## 2. Identity & Membership Integration

- **No Second Authentication System**: Authentication continues exclusively through `users`, `user_credentials`, and `user_sessions`.
- **Optional Safe Linking**: Linking an employee to a global user requires the user to hold an `active`, `invited`, or `pending_approval` `InstitutionalMembership` in the same tenant, enforced both in `HrService._resolve_user_and_membership` and at PostgreSQL trigger level (`HR_MEMBERSHIP_USER_MISMATCH` in `campusos_enforce_employee_rules()`).
- **Partial Unique Constraints**: At most one employee per linked `user_id` (`uq_employees_tenant_user`) and unique non-null `work_email` (`uq_employees_tenant_work_email`) per tenant.

---

## 3. Employment Lifecycle & Academic Integration

- **Allowed Status Transitions**:
  - `draft -> active | terminated`
  - `active -> on_leave | suspended | terminated`
  - `on_leave -> active | suspended | terminated`
  - `suspended -> active | terminated`
  - `terminated -> []` (final; `employment_end_date` set >= `joining_date`)
- **Automatic Faculty Synchronization**: Suspending or terminating an employee automatically sets their `FacultyProfile.faculty_status = 'inactive'` and `is_eligible_for_teaching = false`; placing an active faculty member `on_leave` sets `faculty_status = 'on_leave'` (`is_eligible_for_teaching = false`). PostgreSQL trigger `campusos_enforce_faculty_profile_rules` rejects direct-SQL activation while the parent employee is `draft`, `suspended`, or `terminated`.
- **Shared Academic Faculty Eligibility (`app/modules/hr/eligibility.py`)**:
  - Wired into `CourseOfferingsService` (`course_sections.faculty_user_id`), `TimetableService` (`timetable_sessions.faculty_user_id` & `list_eligible_faculty`), and `ExaminationManagementService` (`examination_sessions.invigilator_user_id`).
  - Requires active `User` + active `InstitutionalMembership` + active `RoleKey.FACULTY` role assignment (never treating arbitrary institutional membership as proof of faculty).
  - Enforces active HR `Employee` (`employee_type = 'faculty'`, `employment_status = 'active'`) + active `FacultyProfile` (`faculty_status = 'active'`, `is_eligible_for_teaching = true`) whenever an employee record exists OR the tenant maintains HR `faculty_profiles`.
  - Terminated, suspended, or on-leave faculty cannot receive new teaching or invigilation assignments, while all existing historical course sections, published timetables, attendance logs, and examination sessions remain completely intact.

---

## 4. RBAC Permissions & Scope Enforcement (`20261227_0021_faculty_and_hr`)

| Role | Granted `hr.*` Permissions | Restrictions & Scope |
| :--- | :--- | :--- |
| **University Admin (`UNIVERSITY_ADMIN`)** | `hr.employee.view`, `hr.employee.create`, `hr.employee.manage`, `hr.employee.status.manage`, `hr.employee.history.view`, `hr.faculty.view`, `hr.faculty.manage`, `hr.department.assignment.manage`, `hr.report.view` | Institution-wide HR & faculty administration. |
| **HR Officer (`HR_STAFF`)** | Same 9 institutional permissions as University Admin | Institution-wide HR administration; no write access to Academics, Admissions, SIS, Attendance, Examinations, or Finance. |
| **Department Head (`DEPARTMENT_HEAD`)** | `hr.employee.view`, `hr.employee.history.view`, `hr.faculty.view`, `hr.faculty.manage`, `hr.report.view` | Strictly `DEPARTMENT`-scoped (`scope_id` match enforced on directory queries, profile inspection, history, reports, and faculty profile edits). Cannot create employees, alter employment status, or transfer departments across the institution. |
| **Registrar (`REGISTRAR`)** | `hr.faculty.view` | Read-only faculty academic profile & eligibility view only. Blocked (`403`) from private employee directory, employment history, reports, and HR writes. |
| **Faculty (`FACULTY`)** | `hr.self.view` | Own linked employee record, faculty profile, and employment history via `/api/v1/hr/my/profile` only. Blocked (`403`) from employee and faculty directories. |
| **Students & Other Roles** | None | Blocked (`403`) from all `/api/v1/hr/*` routes. |

---

## 5. API Endpoints (`/api/v1/hr/*`)

- `GET / POST /api/v1/hr/employees` (directory search, filters, sorting, pagination; employee onboarding with optional login link and optional inline faculty profile)
- `GET / PATCH /api/v1/hr/employees/{employee_id}`
- `POST /api/v1/hr/employees/{employee_id}/status`
- `POST /api/v1/hr/employees/{employee_id}/department-transfer`
- `GET /api/v1/hr/employees/{employee_id}/history`
- `GET / POST /api/v1/hr/faculty`, `PATCH /api/v1/hr/faculty/{profile_id}`
- `GET /api/v1/hr/eligibility/faculty`
- `GET /api/v1/hr/linkable-users`
- `GET /api/v1/hr/reports/summary`
- `GET /api/v1/hr/audit-events`
- `GET /api/v1/hr/my/profile`

---

## 6. Known Limitations & Planned Future Extensions

- Intentionally excludes **Payroll**, **Salary Disbursement / Tax Deductions / Statutory Compliance**, **Biometric Attendance Devices**, **Leave Workflow Approval Engine**, **Recruitment / Applicant Tracking**, and **Performance Appraisal**.
- Key files: [models.py](../../backend/app/modules/hr/models.py), [schemas.py](../../backend/app/modules/hr/schemas.py), [eligibility.py](../../backend/app/modules/hr/eligibility.py), [service.py](../../backend/app/modules/hr/service.py), [hr.py](../../backend/app/api/v1/hr.py), [20261227_0021_faculty_and_hr.py](../../backend/alembic/versions/20261227_0021_faculty_and_hr.py), [hr-client.ts](../../frontend/src/lib/hr-client.ts), [HRApp.tsx](../../frontend/src/apps/HRApp.tsx).
