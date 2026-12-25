# Course Offerings, Sections & Student Course Registration Architecture (`CAMPUSOS-012`)

## 1. Domain Model & Authoritative Boundaries

`CAMPUSOS-012` connects the Institutional Academic Foundation (`AcademicYear`, `AcademicTerm`, `Program`, `Course`, `ProgramCurriculum`) with the Student Information System (`Student`, `StudentAcademicAssociation`) through three tenant-owned tables (`backend/app/modules/academics/models.py`):

| Entity (`table`) | Purpose | Key Constraints & Composite Foreign Keys |
| :--- | :--- | :--- |
| **`CourseOffering`** (`course_offerings`) | Course made available in a specific `AcademicTerm` | Composite FKs `(tenant_id, department_id) -> departments`, `(tenant_id, course_id) -> courses`, `(tenant_id, academic_year_id) -> academic_years`, `(tenant_id, academic_term_id) -> academic_terms`, optional `(tenant_id, program_id) -> programs`. Status in `{draft, open, closed, archived}`. Partial unique indexes prevent duplicate non-archived `(tenant_id, academic_term_id, course_id, program_id)` (restricted) and `(tenant_id, academic_term_id, course_id)` (`program_id IS NULL`). |
| **`CourseSection`** (`course_sections`) | Delivery group for a `CourseOffering` with bounded seat capacity | Composite FK `(tenant_id, offering_id) -> course_offerings`; unique `(tenant_id, offering_id, section_code)`; `CHECK (max_capacity > 0 AND max_capacity <= 2000)`; `CHECK (current_enrollment >= 0 AND current_enrollment <= max_capacity)`. Nullable `faculty_user_id` and `room_reference` prepare for `CAMPUSOS-013` Timetabling. |
| **`CourseRegistration`** (`course_registrations`) | Staff-assisted enrollment of an eligible `Student` in a `CourseSection` | Composite FKs `(tenant_id, student_id) -> students`, `(tenant_id, offering_id) -> course_offerings`, and `(tenant_id, offering_id, section_id) -> course_sections` (guarantees section belongs to the exact offering in the same tenant). Status in `{registered, dropped}`. Partial unique index `uq_course_registrations_one_active` on `(tenant_id, student_id, offering_id) WHERE status = 'registered'` prevents simultaneous duplicate section enrollments for the same offering. |

Course names, codes, and credits remain strictly owned by `Course`—never duplicated independently on offerings or registrations.

---

## 2. Server-Enforced Registration Eligibility & Lifecycle Rules

`AcademicOfferingsService.register_student` (`backend/app/modules/academics/offerings_service.py`) validates every rule inside a single `tenant_session` transaction:

1. **Row Lock & Order**: Locks `CourseSection` via `SELECT ... FOR UPDATE` first across both `register_student` and `drop_registration` to prevent deadlocks and race conditions.
2. **Term Alignment & Activity**: `term.academic_year_id == offering.academic_year_id` and `term.status == 'active'` (offerings/sections may be prepared in `draft` or `active` terms, but enrollment requires `active`).
3. **Catalog, Offering & Section Status**: `course.status == 'active'`, `offering.status == 'open'`, and `section.status == 'open'`.
4. **Student Eligibility**: `student.status == 'enrolled'` (rejects `graduated`, `withdrawn`, `suspended`, `on_leave` with HTTP 422 `STUDENT_NOT_ELIGIBLE_STATUS`).
5. **Active Academic Program Association**: Primary `StudentAcademicAssociation` (`is_primary = true`) must exist with `academic_status == 'active'`.
6. **Program & Curriculum Compatibility**:
   - If `offering.program_id` is set, the student's primary `program_id` must match (`422 PROGRAM_OFFERING_MISMATCH`).
   - If `ProgramCurriculum` entries exist for `(tenant_id, student_program_id)`, `offering.course_id` must appear in that program's curriculum (`422 COURSE_NOT_IN_CURRICULUM`). If a program has no curriculum entries configured yet and `offering.program_id` matches (or is `NULL`), registration is permitted rather than blocking unconfigured programs.
7. **Duplicate Offering Registration Prevention**: Checked both in service logic and enforced at the database layer via `uq_course_registrations_one_active` (`409 STUDENT_ALREADY_REGISTERED`).
8. **Seat Capacity Saturation**: `section.current_enrollment < section.max_capacity` checked under `FOR UPDATE` lock and enforced at the database layer via `ck_section_enrollment_bounds` (`409 SECTION_CAPACITY_EXCEEDED`).
9. **Drop & Seat Restoration**: `drop_registration` transitions `status` from `'registered'` to `'dropped'`, records `dropped_at`, `dropped_by_user_id`, and optional `drop_reason`, decrements `section.current_enrollment`, and preserves audit history without hard deletes (`DELETE` revoked from `campusos_app`).

### Offering Lifecycle Transitions

`draft -> open | archived`  
`open -> closed`  
`closed -> open | archived`  
`archived -> (terminal)`

---

## 3. Authorization, Multi-Tenancy, RLS & Privacy

- **Permissions (`backend/app/modules/access/catalog.py`)**:
  - `academic.offering.view`, `academic.offering.manage`
  - `academic.section.view`, `academic.section.manage`
  - `academic.registration.view`, `academic.registration.manage`, `academic.registration.drop`
- **Role Scope Matrix**:
  - `university_admin`, `registrar`: `INSTITUTION`-wide access to all 7 permissions.
  - `department_head`: `DEPARTMENT`-scoped access enforced via SQL pushdown (`CourseOffering.department_id IN allowed_department_ids`) and per-resource `evaluate_institutional_authorization(..., department_id=offering.department_id)` checks. Cross-department mutations and section roster reads return HTTP `403` and emit failure `AuthzAuditEvent` rows.
  - `faculty`, `student`: zero administrative access (`403` fail-closed; self-service registration & faculty roster workflows are out of scope for `CAMPUSOS-012`).
- **PostgreSQL RLS & Least-Privilege Grants (`20261225_0009_offerings_sections_registration.py`)**:
  - `ENABLE ROW LEVEL SECURITY` + `FORCE ROW LEVEL SECURITY` with `tenant_allow_app_*` (`PERMISSIVE`) and `tenant_isolation_*` (`RESTRICTIVE`).
  - `campusos_app` receives only `SELECT, INSERT, UPDATE` (no `DELETE`) on `course_offerings`, `course_sections`, and `course_registrations`.
- **PII Minimization**: `CourseRegistrationItem` excludes email addresses, phone numbers, date of birth, home addresses, and guardian contacts—exposing only student number, display name, status, program code, cohort label, course/section summary, and registration timestamps.

---

## 4. API Endpoints (`/api/v1/academics/*`)

- `GET /offerings`, `POST /offerings`, `GET /offerings/{offering_id}`, `PATCH /offerings/{offering_id}`, `POST /offerings/{offering_id}/status`
- `GET /offerings/{offering_id}/sections`, `POST /offerings/{offering_id}/sections`, `PATCH /sections/{section_id}`
- `GET /sections/{section_id}/registrations`
- `GET /registrations`, `POST /registrations`, `POST /registrations/{registration_id}/drop`

All write endpoints require valid session cookies + `X-CSRF-Token`, reject unmodeled payload keys (`ConfigDict(extra="forbid")`), and return structured RFC 9457 error responses.

---

## 5. Planned Integration Hooks (`CAMPUSOS-013` Timetabling & Future Modules)

- `course_sections.faculty_user_id` (verified active `InstitutionalMembership`) and `course_sections.room_reference` provide normalized anchors for faculty assignment, room allocation, weekly slot collision checks, and session attendance (`M4`) without altering `CourseOffering` or `CourseRegistration` ownership.
- Credit limits per term, waitlists/section swaps, student self-service registration, and faculty class-list views remain intentionally deferred to subsequent milestones.
