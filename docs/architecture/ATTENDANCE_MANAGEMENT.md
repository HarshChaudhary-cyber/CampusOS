# Attendance Management Architecture (`CAMPUSOS-014`)

## 1. Domain Model & Tenant-Safe Boundaries

`CAMPUSOS-014` connects Published Timetables (`Timetable`, `TimetableSession`), Course Offerings & Sections (`CourseOffering`, `CourseSection`), Course Registrations (`CourseRegistration`), Student Records (`Student`, `Applicant`), and institutional role bindings (`InstitutionalMembership`, `MembershipRoleAssignment`, `Role`, `User`) through three tenant-owned tables (`backend/app/modules/attendance/models.py`):

| Entity (`table`) | Purpose | Key Constraints, Composite FKs & Triggers |
| :--- | :--- | :--- |
| **`AttendanceSession`** (`attendance_sessions`) | One scheduled class occurrence anchored to a published `TimetableSession` on a specific `occurrence_date` | `UNIQUE(tenant_id, id)`, `UNIQUE(tenant_id, timetable_session_id, occurrence_date)` (prevents duplicate concurrent session creation), composite FKs to `academic_years`, `academic_terms`, `departments`, `timetables`, `timetable_sessions`, `course_offerings`, and `course_sections(tenant_id, offering_id, id)`. `CHECK(scheduled_start_time < scheduled_end_time)`, `status IN ('open', 'submitted', 'locked')`. Captures scheduled wall-clock window and `timezone` from the published timetable. |
| **`AttendanceRecord`** (`attendance_records`) | Explicit per-student attendance mark for one `AttendanceSession` | `UNIQUE(tenant_id, id)`, `UNIQUE(tenant_id, attendance_session_id, student_id)`. Composite FKs to `attendance_sessions`, `students`, and `course_registrations`. `status IN ('present', 'absent', 'late', 'excused')`. Rows are created only when explicitly marked (never auto-absent on session creation). Trigger `trg_enforce_open_attendance_record_write` locks the parent `attendance_sessions` row `FOR UPDATE`, rejects key mutations (`ATTENDANCE_RECORD_KEY_IMMUTABLE`), and blocks `INSERT`/`UPDATE`/`DELETE` unless parent `status = 'open'` (`ATTENDANCE_SESSION_LOCKED` / `ATTENDANCE_SESSION_SUBMITTED`). |
| **`AttendanceAuditEvent`** (`attendance_audit_events`) | Append-only institutional audit trail for attendance lifecycle & record edits | Composite FKs to `attendance_sessions`, optional `attendance_records`, and optional `students`. `action IN ('session_opened', 'records_marked', 'session_submitted', 'session_locked', 'session_reopened', 'record_corrected')`. Protected by `BEFORE UPDATE OR DELETE` trigger `trg_prevent_attendance_audit_mutation` (`ATTENDANCE_AUDIT_APPEND_ONLY`) and granted only `SELECT, INSERT` to `campusos_app`. |

All three tables enforce `ENABLE` and `FORCE ROW LEVEL SECURITY` (`tenant_isolation_*` restrictive policy comparing `tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid`) and least-privilege grants (`campusos_app` receives no `DELETE` on any attendance table).

---

## 2. Occurrence Eligibility, Lifecycle & Correction Workflow

- **Published Occurrence Validation**: Opening an `AttendanceSession` requires `Timetable.status == 'published'`, non-archived `AcademicTerm` covering `occurrence_date`, `occurrence_date` within both `Timetable` and `TimetableSession` `[effective_start_date, effective_end_date]`, and `occurrence_date` weekday matching `TimetableSession.day_of_week`.
- **Eligible Roster & Historical Drop Preservation**: Only active `CourseRegistration(status = 'registered')` paired with `Student(status = 'enrolled')` can receive new attendance marks. If a student drops after an earlier session was marked, their historical `AttendanceRecord` remains intact and readable (`registration_active = false`), while new sessions reflect only current active registrations.
- **Controlled Lifecycle (`open -> submitted -> locked`)**:
  - `open`: Marks (`present | absent | late | excused`) can be saved individually or in atomic batches (`PUT /api/v1/attendance/sessions/{id}/records`).
  - `submit`: Acquires `FOR UPDATE` on the session, verifies every currently active registered student has an explicit mark (`422 ATTENDANCE_ROSTER_INCOMPLETE` if unmarked students remain), transitions `open -> submitted` idempotently, and blocks ordinary edits.
  - `lock`: Available only to authorized institutional/departmental roles (`attendance.session.lock`); transitions `submitted -> locked` and permanently blocks ordinary editing in both FastAPI and PostgreSQL.
- **Authorized Reopen & Audited Corrections**: Requires `attendance.record.correct`, a non-empty `reason` (>= 5 non-whitespace characters), and writes permanent `AttendanceAuditEvent` records:
  - `POST /reopen`: Transitions `submitted | locked -> open` (`session_reopened`) for faculty/staff re-marking and re-submission.
  - `POST /correct`: Atomically applies specific student record corrections under a parent `FOR UPDATE` row lock, records `last_corrected_at/by/reason` plus `record_corrected` audit events with old/new statuses, and preserves the session's `submitted`/`locked` state.

---

## 3. Authorization & Faculty Assignment Isolation

Eight permissions in `backend/app/modules/access/catalog.py`:

| Role | Granted Attendance Permissions | Scope Rule |
| :--- | :--- | :--- |
| `university_admin`, `registrar` | `session.view`, `session.create`, `record.mark`, `session.submit`, `session.lock`, `record.correct`, `report.view` | Institution-wide oversight. |
| `department_head` | Same 7 institutional permissions | Scoped strictly to assigned `department_id`. |
| `faculty` | `session.view`, `session.create`, `record.mark`, `session.submit`, `report.view` | Denied oversight across colleagues' sections: `_authorize_teaching_target` & `_build_teaching_scope_clause` enforce `TimetableSession.faculty_user_id == identity.user_id` unless the actor holds a non-faculty oversight role covering that department/course. Cannot lock or rewrite submitted/locked sessions. |
| `student` | `attendance.self.view` | Read-only `/api/v1/attendance/self/summary` scoped strictly to `Student.user_id == identity.user_id`. |

---

## 4. Explicit Foundation Boundaries (`CAMPUSOS-014`)

- Biometric/RFID hardware, geofencing/GPS, QR check-ins, automated institutional minimum-% shortage penalties/detention, full student self-service portal screens, and Examination/Finance integrations remain outside `CAMPUSOS-014` scope.
