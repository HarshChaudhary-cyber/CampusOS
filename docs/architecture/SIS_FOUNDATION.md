# CampusOS — Student Information System (SIS) Foundation (`CAMPUSOS-011`)

> **Scope**: First production vertical slice of Module 2 (`Student Information System`), establishing canonical student master records, concurrency-safe student number allocation, approved-admission conversion, academic program/cohort associations, and desktop/mobile SIS workspace integration.

---

## 1. SIS Domain Model & Database Design

Implemented in [models.py](../../backend/app/modules/sis/models.py) and Alembic migration [20261225_0008_sis_foundation.py](../../backend/alembic/versions/20261225_0008_sis_foundation.py):

1. **`students`**:
   - Canonical tenant-owned student record (`id`, `tenant_id`, `student_number`, `admission_application_id`, `applicant_id`, optional `user_id`, permitted profile fields, `status`, `enrolled_at`, actor/timestamp metadata).
   - **No unnecessary PII duplication**: prospective-student personal/guardian/demographic records stay owned by [Applicant](../../backend/app/modules/admissions/models.py) via `(tenant_id, applicant_id)`.
   - **Database uniqueness invariants**:
     - `uq_students_tenant_id_id` `(tenant_id, id)` for child FKs.
     - `uq_students_tenant_number` `(tenant_id, student_number)`.
     - `uq_students_tenant_application` `(tenant_id, admission_application_id)` guarantees at most one student record can ever be created from any approved admission application.
     - `uq_students_tenant_user` partial unique index `(tenant_id, user_id) WHERE user_id IS NOT NULL`.
   - **Status lifecycle**: `enrolled`, `on_leave`, `suspended`, `graduated`, `withdrawn` (`graduated` and `withdrawn` are terminal).

2. **`student_academic_associations`**:
   - Connects a student to their university `Department`, `Program`, optional `AcademicYear`, optional `AcademicTerm`, `cohort_label`, `academic_status` (`active`, `completed`, `deferred`, `discontinued`), `is_primary`, `effective_from`, and notes.
   - Enforces tenant isolation across every dimension via composite foreign keys `(tenant_id, student_id)`, `(tenant_id, department_id)`, `(tenant_id, program_id)`, `(tenant_id, academic_year_id)`, and `(tenant_id, academic_term_id)`.
   - `uq_student_assoc_one_primary` partial unique index guarantees at most one primary association per student.

3. **`student_number_counters`**:
   - Primary key `(tenant_id, cohort_key)` storing monotonic `last_seq` for atomic student number generation.

---

## 2. Student-Number Allocation (`STU-<YEAR>-<SEQ>`)

Student numbers are generated inside the same ACID conversion transaction using PostgreSQL atomic upsert locking:

```sql
INSERT INTO student_number_counters (tenant_id, cohort_key, last_seq)
VALUES (:tenant_id, :cohort_key, 1)
ON CONFLICT (tenant_id, cohort_key)
DO UPDATE SET last_seq = student_number_counters.last_seq + 1, updated_at = now()
RETURNING last_seq;
```

- `cohort_year` resolves from the associated `AcademicYear.start_date.year` (or falls back to the originating `AdmissionCycle.start_date.year`), formatted as `STU-<YYYY>-<NNNNNN>`.
- Because sequence allocation occurs only after RBAC/department scope checks, `FOR UPDATE` row locking on `applications`, duplicate conversion check, `status == 'approved'` validation, and year/term checks—all within the same PostgreSQL transaction—failed or rejected conversions roll back cleanly without leaking or burning sequence numbers, and concurrent requests serialize safely.

---

## 3. Approved Application Conversion Workflow

Implemented in [service.py](../../backend/app/modules/sis/service.py):

1. Pre-check application existence and owning program `department_id`; enforce `sis.student.convert` at `ResourceTarget(tenant_id, department_id)` (recording an audited denial on `403`).
2. Lock the target `Application` row (`FOR UPDATE OF Application`) within `tenant_session`.
3. Reject duplicate conversions (`uq_students_tenant_application` or existing `Student` check -> HTTP `409 APPLICATION_ALREADY_CONVERTED`).
4. Require `Application.status == 'approved'` (the final approved Admissions status; non-approved `draft`, `submitted`, `under_review`, `rejected`, and `withdrawn` applications return HTTP `409 APPLICATION_NOT_ELIGIBLE`).
5. Validate optional `academic_year_id` and `academic_term_id` (same tenant; term must belong to the resolved year).
6. Allocate student number atomically, insert `Student` + primary `StudentAcademicAssociation`, and write an `AuthzAuditEvent` (`sis.student.converted_from_application`) atomically in the same transaction.
7. Admissions [service.py](../../backend/app/modules/admissions/service.py) surfaces read-only `converted_student_id` / `converted_student_number` on application payloads and blocks post-conversion withdrawals (`409 APPLICATION_ALREADY_CONVERTED`).

---

## 4. Permissions & Scoped Authorization

Seeded in migration `20261225_0008` from [catalog.py](../../backend/app/modules/access/catalog.py):

| Permission Code | Purpose | Baseline Roles |
| :--- | :--- | :--- |
| `sis.student.view` | List student directory and view profiles within authorized scope | `university_admin`, `registrar` (`INSTITUTION`); `department_head` (`DEPARTMENT`) |
| `sis.student.convert` | Convert eligible approved applications into student records | `university_admin`, `registrar` (`INSTITUTION`); `department_head` (`DEPARTMENT`) |
| `sis.student.manage` | Update permitted student profile fields & status | `university_admin`, `registrar` (`INSTITUTION`); `department_head` (`DEPARTMENT`) |
| `sis.academic.view` | View student academic/program associations within scope | `university_admin`, `registrar` (`INSTITUTION`); `department_head` (`DEPARTMENT`) |
| `sis.academic.manage` | Update student cohort, year/term, and academic status associations | `university_admin`, `registrar` (`INSTITUTION`); `department_head` (`DEPARTMENT`) |

- Directory queries (`GET /api/v1/sis/students`) enforce SQL-level department scope pushdown via `resolve_institutional_scope_filter`.
- Students (`student`), faculty, and unrelated institutional roles receive HTTP `403 FORBIDDEN`.

---

## 5. Versioned API Endpoints (`/api/v1/sis/*`)

Mounted in [sis.py](../../backend/app/api/v1/sis.py) with strict Pydantic validation (`ConfigDict(extra="forbid")` on all writes) and RFC 9457 errors:

| Method & Route | Description | Authz + CSRF |
| :--- | :--- | :--- |
| `GET /api/v1/sis/students` | Paginated directory (`q`, `program_id`, `academic_year_id`, `status`), omits contact/emergency PII | `sis.student.view` (`allow_subscope`) |
| `POST /api/v1/sis/students/convert` | Convert `approved` application to student + primary academic association | `sis.student.convert` + CSRF + dept scope |
| `GET /api/v1/sis/students/{student_id}` | Full student profile, origin application reference, and associations | `sis.student.view` + dept scope |
| `PATCH /api/v1/sis/students/{student_id}` | Update permitted profile fields (`preferred_name`, `institutional_email`, `phone_number`, emergency contacts, `status`) | `sis.student.manage` + CSRF + dept scope |
| `GET /api/v1/sis/students/{student_id}/academic` | List academic associations for a student | `sis.academic.view` + dept scope |
| `PATCH /api/v1/sis/students/{student_id}/academic` | Update primary academic year, term, cohort label, academic status, and notes | `sis.academic.manage` + CSRF + dept scope |

---

## 6. Security, RLS & Least-Privilege Grants

- PostgreSQL Row-Level Security is enabled and **forced** (`ALTER TABLE ... FORCE ROW LEVEL SECURITY`) on `students`, `student_academic_associations`, and `student_number_counters`.
- Transaction-local `app.current_tenant_id` ensures unscoped connections fail closed (`0` rows).
- Runtime role `campusos_app` is restricted to `SELECT, INSERT, UPDATE` only (no `DELETE`) on all 3 SIS tables.
- Migration downgrade cleanly removes SIS policies, tables, and `sis.*` permissions without modifying shared extensions (`btree_gist`) or earlier modules.

---

## 7. Frontend Workspace Integration & Known Limitations

- **Frontend Integration**: Typed client [sis-client.ts](../../frontend/src/lib/sis-client.ts), [SisApp.tsx](../../frontend/src/apps/SisApp.tsx), [SisOverviewTab.tsx](../../frontend/src/apps/sis/SisOverviewTab.tsx), and [SisDirectoryTab.tsx](../../frontend/src/apps/sis/SisDirectoryTab.tsx) registered in [registry.ts](../../frontend/src/apps/registry.ts), mounted across `DesktopShell`, `MobileShell`, `/workspace/sis`, and wired into [AdmissionsApplicationsTab.tsx](../../frontend/src/apps/admissions/AdmissionsApplicationsTab.tsx) for confirmed approved-application conversion.
- **Known Limitations / Deferred Scope (`CAMPUSOS-012+`)**:
  - Automatic linking of student `User` accounts / campus membership provisioning (`students.user_id`) and student self-service portal (`student.self.view` profile endpoint) remain deferred.
  - Program transfers (creating historical non-primary association rows), bulk imports, documents, attendance, examinations, timetables, and student fee ledgers belong to upcoming milestones.
