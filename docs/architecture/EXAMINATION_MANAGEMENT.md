# CampusOS — Examination Management Foundation (`CAMPUSOS-015`)

## 1. Domain & Workflow Overview

The Examination Management module integrates institutional examination cycles, course-section assessments, room scheduling and conflict detection, candidate eligibility, room seating, component marks entry & verification, maker-checker result approval, result publication, audited post-publication corrections, and student self-service result viewing within the CampusOS modular monolith.

End-to-end lifecycle:

```
Academic Term -> Examination Cycle -> Examination + Assessment Components
  -> Examination Session Scheduling & Conflict Detection
  -> Candidate Eligibility Evaluation (Course Registrations + Explicit Decisions)
  -> Room Seating Allocation (Allocated Capacity & Seat Uniqueness)
  -> Marks Entry & Verification
  -> Result Calculation & Maker-Checker Approval
  -> Result Publication -> Student Official Self-View & Audited Post-Publication Corrections
```

---

## 2. Database Schema & Relational Integrity (`20261226_0015`)

Nine tenant-owned tables protected by `ENABLE` + `FORCE ROW LEVEL SECURITY` (`app.current_tenant_id`) and least-privilege `campusos_app` grants (no `DELETE` privilege on any examination entity table; `SELECT, INSERT` only on `examination_audit_events`):

| Table | Primary Responsibilities & Composite Anchors |
| :--- | :--- |
| `examination_cycles` | Anchored to `(tenant_id, academic_year_id)` and `(tenant_id, academic_term_id)`; explicit optional `grading_scale_json` (no universal scale assumed); `allow_self_approval` boolean (defaults `false`); lifecycle `draft -> scheduled -> open -> in_progress -> completed -> results_processing -> results_published -> archived`. |
| `examinations` | Anchored to `(tenant_id, academic_term_id, cycle_id)`, `(tenant_id, department_id, academic_term_id, course_id, course_offering_id)` via `uq_course_offerings_tenant_ctx`, and `(tenant_id, course_offering_id, course_section_id)` via `course_sections`. |
| `examination_assessment_components` | Normalized theory/practical/internal/viva/project sub-components inside an `Examination` (`uq_exam_comp_tenant_exam_code`, sum of component `max_marks` validated against `examinations.max_marks`). |
| `examination_sessions` | Sittings anchored to `academic_rooms` (`fk_exam_sess_tenant_room`), storing `session_date`, `[start_time, end_time)`, `timezone` (IANA), `allocated_capacity`, and optional `invigilator_user_id`. |
| `examination_candidates` | Canonical candidate link anchored via composite FKs to `(tenant_id, course_section_id, examination_id)`, `(tenant_id, student_id)`, `(tenant_id, course_section_id, student_id, course_registration_id)`, and `(tenant_id, examination_id, examination_session_id)`. |
| `examination_seating` | Seat assignments anchored to `(tenant_id, examination_id, examination_session_id, candidate_id)` and `(tenant_id, room_id, examination_session_id)`; partial unique indexes `uq_exam_seating_active_seat` and `uq_exam_seating_active_cand` enforce one active `'assigned'` seat per candidate and seat code. |
| `examination_marks` | Component marks keyed by `(tenant_id, candidate_id, component_id)` with composite FKs to components and candidates, DB `CHECK` bounds, and trigger enforcement. |
| `examination_results` | Aggregated candidate result (`total_marks_obtained`, `max_marks`, `percentage`, optional `grade`, `result_status`, `approval_status`, `is_published`) plus post-publication correction metadata (`last_corrected_*`). |
| `examination_audit_events` | Append-only audit trail for cycles, exams, scheduling, eligibility, seating, marks, approvals, publication, and corrections. |

---

## 3. PostgreSQL Triggers & Concurrency Controls

1. **Seating Capacity & Cancellation Enforcement (`trg_enforce_exam_seating_capacity`)**: Locks the parent `examination_sessions` row with `FOR UPDATE`, rejects cancelled sessions (`EXAM_SESSION_CANCELLED`), enforces immutable key anchors, and guarantees concurrent seat inserts never exceed `allocated_capacity` (`EXAM_SESSION_CAPACITY_EXCEEDED`).
2. **Marks Bounds & Post-Publication Lock (`trg_enforce_exam_mark_bounds_and_lock`)**: Locks parent `examination_assessment_components` (`FOR SHARE`) to validate `marks_obtained <= component.max_marks` (`EXAM_MARK_OUT_OF_RANGE`), validates `max_marks_snapshot`, and locks `examination_results` (`FOR UPDATE`) to block silent INSERT/UPDATE/DELETE of marks after result publication (`EXAM_MARK_PUBLISHED_LOCKED`).
3. **Published Result Immutability (`trg_prevent_published_exam_result_overwrite`)**: Blocks `DELETE` (`EXAM_RESULT_DELETE_FORBIDDEN`), blocks unpublishing (`EXAM_RESULT_UNPUBLISH_FORBIDDEN`), and blocks silent overwrites of published results unless explicit audited correction fields (`last_corrected_at`, `last_corrected_by_user_id`, non-trivial `last_correction_reason`) are supplied (`EXAM_RESULT_PUBLISHED_IMMUTABLE`).
4. **Append-Only Audit Trail (`trg_prevent_exam_audit_mutation`)**: Rejects `UPDATE` and `DELETE` on `examination_audit_events` (`EXAM_AUDIT_APPEND_ONLY`).

---

## 4. Security, RBAC, Maker-Checker & Privacy Boundaries

- **RBAC Permissions (`exams.*`)**: 15 granular institutional/self permissions spanning cycles, exams, scheduling, candidates, eligibility, seating, marks entry, verification, result approval, publication, post-publication corrections, reporting, and student self-view.
- **`RoleKey.EXAM_CONTROLLER` Cross-Module Boundary**: Granted read-only academic/SIS lookup permissions (`academic.offering.view`, `academic.section.view`, `academic.room.view`, `academic.registration.view`, `academic.timetable.view`, `sis.student.view`, `audit.view`) WITHOUT granting `attendance.report.view`. During candidate eligibility evaluation and listing, informational attendance summaries are computed and returned **only** when the caller holds `attendance.report.view` in matching scope (`attendance_visible = True`); otherwise redacted (`attendance_visible = False`, `attendance_info = None`). No automated attendance detention threshold is enforced.
- **Faculty Scope Isolation**: Users with `RoleKey.FACULTY` only access examinations where they are `Examination.primary_examiner_user_id`, `CourseSection.faculty_user_id`, an assigned `TimetableSession.faculty_user_id` on a published timetable, or an active `ExaminationSession.invigilator_user_id`.
- **Maker-Checker Approval**: `approve_results` verifies that marks are verified and that the approving user did not enter component marks for the candidate unless `ExaminationCycle.allow_self_approval` is explicitly `True`.
- **Scheduling & DST Integrity**: Reuses [conflict_service.py](../../backend/app/modules/academics/conflict_service.py) (`resolve_iana_tzinfo`, `check_interval_dst`, `times_overlap`) to block room double-bookings, published timetable overlaps, invigilator clashes, student exam clashes, capacity over-allocation, out-of-cycle dates, and DST spring-forward/fall-back transitions (`DST_NONEXISTENT_TIME`, `DST_AMBIGUOUS_TIME`).
- **Explicit Grading Policy**: Grades are assigned strictly from `ExaminationCycle.grading_scale_json` when explicitly configured; otherwise `grade` remains `None` and pass/fail relies strictly on exam and component `passing_marks`.
- **Student Self-View Isolation**: `GET /api/v1/examinations/my/results` resolves `Student` strictly by `(tenant_id, user_id)` and filters `ExaminationResult.is_published = TRUE` so draft, unverified, approved-but-unpublished, and withheld results remain invisible to students.

---

## 5. Key Implementation Files

- Backend models, schemas & services: [models.py](../../backend/app/modules/examinations/models.py), [schemas.py](../../backend/app/modules/examinations/schemas.py), [access_helpers.py](../../backend/app/modules/examinations/access_helpers.py), [service.py](../../backend/app/modules/examinations/service.py), [marks_results_service.py](../../backend/app/modules/examinations/marks_results_service.py)
- API router & migration: [examinations.py](../../backend/app/api/v1/examinations.py), [20261226_0015_examination_management.py](../../backend/alembic/versions/20261226_0015_examination_management.py)
- Frontend types, client & app: [api.ts](../../frontend/src/types/api.ts), [examinations-client.ts](../../frontend/src/lib/examinations-client.ts), [ExaminationsApp.tsx](../../frontend/src/apps/ExaminationsApp.tsx)
