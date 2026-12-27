# CampusOS — Faculty & HR Management Foundation (`CAMPUSOS-017` + `017R`)

## 1. Domain Model & Separation of Concerns

The Faculty & HR Management module separates institutional HR employment records from general login identity (`users`) and academic teaching attributes (`faculty_profiles`), while preserving strict tenant isolation (`tenant_id` + PostgreSQL RLS).

| Entity | Table | Purpose & Key Invariants |
| :--- | :--- | :--- |
| **HR Counter** | `hr_employee_number_counters` | Per-tenant, per-year sequence allocator for `EMP-<YYYY>-<NNNNNN>` via `INSERT ... ON CONFLICT DO UPDATE ... RETURNING last_seq`. |
| **Employee** | `employees` | Institutional employment record anchored to `departments` (`(tenant_id, department_id)`), optional `users` (`user_id`), optional `(tenant_id, membership_id)` (`institutional_memberships`), and optional self-referential `reporting_manager_employee_id` (`<> id`). Staff without login accounts (`user_id IS NULL`) are first-class supported. Protected by `ck_employees_ck_employees_dates` (`ck_employees_dates`), `ck_employees_end_date_lifecycle`, DB status-transition trigger `trg_enforce_employee_rules`, downward sync trigger `trg_sync_faculty_profile_on_employee_status`, deferred `xid8` pairing trigger `trg_verify_employee_status_transition_audit`, and zero `DELETE` grants. |
| **Faculty Profile** | `faculty_profiles` | Academic profile separated 1:1 per faculty employee (`(tenant_id, employee_id)`). Requires parent `employees.employee_type = 'faculty'`. Stores `academic_rank`, `highest_qualification`, `specialization`, `research_interests`, `professional_bio`, `orcid_or_scholar_id`, `faculty_joining_date`, `faculty_status` (`active \| on_leave \| inactive \| retired`), and `is_eligible_for_teaching`. Enforces `ck_fac_prof_teaching_requires_active` (`NOT is_eligible_for_teaching OR faculty_status = 'active'`) and DB trigger `trg_enforce_faculty_profile_rules` requiring parent `employees.employment_status = 'active'` for any `active` or `is_eligible_for_teaching = true` state. |
| **Employment History** | `employee_employment_history` | Append-only chronological record with trigger-forced `xid8` `created_txid` (`pg_current_xact_id()`), `event_type`, `previous_values_json`, `new_values_json`, `effective_date`, `reason`, and `actor_user_id`. Protected by `SELECT, INSERT` grants and `trg_prevent_hr_history_mutation`. |
| **HR Audit Trail** | `hr_audit_events` | Append-only audit log with server-enforced `xid8` transaction provenance (`created_txid`) and `trg_prevent_hr_audit_mutation`. Generic logs/audit payloads redact sensitive free-text values (`work_phone`, `notes`). |

---

## 2. Identity & Membership Integration

- **No Second Authentication System**: Authentication continues exclusively through `users`, `user_credentials`, and `user_sessions`.
- **Optional Safe Linking**: Linking an employee to a global user requires the user to hold an `active`, `invited`, or `pending_approval` `InstitutionalMembership` in the same tenant, enforced both in `HrService._resolve_user_and_membership` and at PostgreSQL trigger level (`HR_MEMBERSHIP_USER_MISMATCH` in `campusos_enforce_employee_rules()`).
- **Partial Unique Constraints**: At most one employee per linked `user_id` (`uq_employees_tenant_user`) and unique non-null `work_email` (`uq_employees_tenant_work_email`) per tenant.

---

## 3. Database Lifecycle, Faculty Consistency & Eligibility Concurrency (`20261227_0022`)

- **Database-Enforced Status Matrix (`campusos_enforce_employee_rules`)**:
  - `draft -> active | terminated`
  - `active -> on_leave | suspended | terminated`
  - `on_leave -> active | suspended | terminated`
  - `suspended -> active | terminated`
  - `terminated -> []` (final; `HR_INVALID_STATUS_TRANSITION` raised on invalid direct SQL transitions).
  - `ck_employees_end_date_lifecycle` + `ck_employees_ck_employees_dates` guarantee `terminated` employees always have a non-null `employment_end_date >= joining_date`, while non-terminated employees retain `employment_end_date IS NULL`.
  - `employee_number`, `tenant_id`, and faculty linkage (`employee_type = 'faculty'` while a `FacultyProfile` exists) are immutable in DB triggers.
- **Same-Transaction `xid8` History & Audit Pairing**:
  - `trg_set_hr_history_created_txid` forces `created_txid := pg_current_xact_id()` on `employee_employment_history`.
  - `DEFERRABLE INITIALLY DEFERRED` constraint trigger `trg_verify_employee_status_transition_audit` verifies that every committed `employees.employment_status` change is paired in the same transaction (`created_txid = pg_current_xact_id()`) with matching `employee_employment_history` and `hr_audit_events` rows (`HR_STATUS_AUDIT_REQUIRED`), blocking direct-SQL status bypasses.
  - Existing pre-`0022` history rows safely retain `created_txid IS NULL`.
- **Faculty / Employment Consistency & Reactivation Safeguards**:
  - `ck_fac_prof_teaching_requires_active` (`NOT is_eligible_for_teaching OR faculty_status = 'active'`) + `campusos_enforce_faculty_profile_rules()` (`FOR SHARE` on parent `employees`) reject `faculty_status = 'active'` or `is_eligible_for_teaching = true` whenever the parent employee is in `draft`, `on_leave`, `suspended`, or `terminated`.
  - `trg_sync_faculty_profile_on_employee_status` automatically transitions child `faculty_profiles` downward (`on_leave` -> `on_leave`/`false`; `suspended`/`terminated` -> `inactive`/`false`, preserving `retired`) even on direct SQL status updates.
  - When returning an employee to `active` (`on_leave -> active` or `suspended -> active`), `HrService.transition_employee_status` inspects the latest `hr_audit_events` entry on `faculty_profile`: it ONLY restores `faculty_status = 'active'` and prior `is_eligible_for_teaching` if that latest event was `faculty_status_synced` from `'active'`. Intentionally `inactive`/`retired` profiles, `draft -> active` onboardings, and manually disabled `is_eligible_for_teaching = false` flags are never silently overwritten.
- **Canonical Lock Ordering & Faculty Eligibility Concurrency (`app/modules/hr/eligibility.py`)**:
  - Strict lock hierarchy across Academics, Examinations, and HR:
    `[Academic/Exam parent locks] -> pg_advisory_xact_lock[_shared](0x4852524F, tenant_id) -> employees (FOR SHARE / FOR UPDATE) -> faculty_profiles (FOR SHARE / FOR UPDATE)`
  - `validate_eligible_faculty_user` locks active `InstitutionalMembership` (`FOR SHARE`), then locks `Employee` (`FOR SHARE`) and `FacultyProfile` (`FOR SHARE`) until the academic assignment transaction commits (`CourseSection`, `TimetableSession`, `ExaminationSession` invigilation).
  - If `Employee` is absent initially, `validate_eligible_faculty_user` acquires `pg_advisory_xact_lock_shared` (`HRRO`) and re-checks `employees` + `EXISTS(faculty_profiles)` so concurrent creation of the tenant's first HR roster (`pg_advisory_xact_lock` exclusive in `HrService.create_employee` / `create_faculty_profile`) serializes cleanly with legacy-mode checks without broad table locks or deadlocks.
  - `HrService.update_faculty_profile` acquires locks in the same canonical `employees (FOR SHARE) -> faculty_profiles (FOR UPDATE)` order to prevent lock-order inversion deadlocks.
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
- **Retained Legacy Compatibility Boundary**: Tenants with `0` rows in `faculty_profiles` preserve legacy `RoleKey.FACULTY` eligibility for fixtures without HR rosters (serialized safely via the `HRRO` advisory lock when transitioning to an HR roster). Non-status metadata edits on terminated `employees` (when `employment_status` remains `'terminated'`, `employment_end_date >= joining_date`, and immutable keys are unchanged) remain subject to application-level guards.
- Key files: [models.py](../../backend/app/modules/hr/models.py), [schemas.py](../../backend/app/modules/hr/schemas.py), [eligibility.py](../../backend/app/modules/hr/eligibility.py), [service.py](../../backend/app/modules/hr/service.py), [hr.py](../../backend/app/api/v1/hr.py), [20261227_0021_faculty_and_hr.py](../../backend/alembic/versions/20261227_0021_faculty_and_hr.py), [20261227_0022_hr_lifecycle_and_eligibility_integrity.py](../../backend/alembic/versions/20261227_0022_hr_lifecycle_and_eligibility_integrity.py), [hr-client.ts](../../frontend/src/lib/hr-client.ts), [HRApp.tsx](../../frontend/src/apps/HRApp.tsx).
