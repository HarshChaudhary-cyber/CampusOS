# CampusOS — Examination Management Foundation (`CAMPUSOS-015` + `015R` + `015S` + `015T`)

## 1. Domain & Workflow Overview

The Examination Management module integrates institutional examination cycles, course-section assessments, room scheduling and conflict detection, candidate eligibility, room seating, component marks entry & verification, maker-checker result approval, result publication, audited post-publication corrections, and student self-service result viewing within the CampusOS modular monolith.

End-to-end lifecycle:

```
Academic Term -> Examination Cycle -> Examination + Assessment Components
  -> Examination Session Scheduling & UTC/DST Conflict Detection
  -> Candidate Eligibility Evaluation (Course Registrations + Explicit Decisions)
  -> Room Seating Allocation (Exam-Scoped Active Uniqueness + Historical Cancellation/Reassignment)
  -> Marks Entry & Verification
  -> Result Calculation & Maker-Checker Approval
  -> Result Publication -> Student Official Self-View & Audited Post-Publication Corrections
```

---

## 2. Database Schema & Relational Integrity (`20261226_0015` – `20261226_0018`)

Nine tenant-owned tables protected by `ENABLE` + `FORCE ROW LEVEL SECURITY` (`app.current_tenant_id`) and least-privilege `campusos_app` grants (no `DELETE` privilege on any examination entity table; `SELECT, INSERT` only on `examination_audit_events`):

| Table | Primary Responsibilities & Composite Anchors |
| :--- | :--- |
| `examination_cycles` | Anchored to `(tenant_id, academic_year_id)` and `(tenant_id, academic_term_id)`; explicit optional `grading_scale_json` (no universal scale assumed); `allow_self_approval` boolean (defaults `false`); lifecycle `draft -> scheduled -> open -> in_progress -> completed -> results_processing -> results_published -> archived`. |
| `examinations` | Anchored to `(tenant_id, academic_term_id, cycle_id)`, `(tenant_id, department_id, academic_term_id, course_id, course_offering_id)` via `uq_course_offerings_tenant_ctx`, and `(tenant_id, course_offering_id, course_section_id)` via `course_sections`. |
| `examination_assessment_components` | Normalized theory/practical/internal/viva/project sub-components inside an `Examination` (`uq_exam_comp_tenant_exam_code`, sum of component `max_marks` validated against `examinations.max_marks`). |
| `examination_sessions` | Sittings anchored to `academic_rooms` (`fk_exam_sess_tenant_room`), storing `session_date`, `[start_time, end_time)`, `timezone` (IANA), `allocated_capacity`, and optional `invigilator_user_id`. |
| `examination_candidates` | Canonical candidate link anchored via composite FKs to `(tenant_id, course_section_id, examination_id)`, `(tenant_id, student_id)`, and `(tenant_id, course_section_id, student_id, course_registration_id)`. Current active session/seat is resolved from active `'assigned'` rows in `examination_seating` rather than a session-pinned candidate column, preserving cancellation and cross-session reassignment history (`20261226_0016`). |
| `examination_seating` | Seat assignments anchored to `(tenant_id, examination_id, examination_session_id)`, `(tenant_id, room_id, examination_session_id)`, and `(tenant_id, examination_id, candidate_id)` (`fk_exam_seat_tenant_exam_cand`); partial unique indexes `uq_exam_seating_active_seat` (per session) and `uq_exam_seating_active_exam_cand` (`(tenant_id, examination_id, candidate_id) WHERE status = 'assigned'`) enforce one active seat per candidate across the entire examination while retaining cancelled seating history. |
| `examination_marks` | Component marks keyed by `(tenant_id, candidate_id, component_id)` with composite FKs to components and candidates, DB `CHECK` bounds, and trigger enforcement. |
| `examination_results` | Aggregated candidate result (`total_marks_obtained`, `max_marks`, `percentage`, optional `grade`, `result_status`, `approval_status`, `is_published`) plus post-publication correction metadata (`last_corrected_*`). |
| `examination_audit_events` | Append-only audit trail for cycles, exams, scheduling, eligibility, seating, marks, approvals, publication, and corrections. Includes trigger-enforced `created_txid xid8 DEFAULT pg_current_xact_id()` (`20261226_0017`) and partial index `ix_exam_audit_tenant_result_txid` (`WHERE result_id IS NOT NULL`). Historical pre-0017 rows retain `created_txid IS NULL`. |

---

## 3. PostgreSQL Triggers & Concurrency Controls

1. **Seating Capacity & Cancellation Enforcement (`trg_enforce_exam_seating_capacity`)**: Locks the parent `examination_sessions` row with `FOR UPDATE`, rejects cancelled sessions (`EXAM_SESSION_CANCELLED`), enforces immutable key anchors, and guarantees concurrent seat inserts never exceed `allocated_capacity` (`EXAM_SESSION_CAPACITY_EXCEEDED`).
2. **Marks Bounds & Post-Publication Lock (`trg_enforce_exam_mark_bounds_and_lock`)**: Locks parent `examination_assessment_components` (`FOR SHARE`) to validate `marks_obtained <= component.max_marks` (`EXAM_MARK_OUT_OF_RANGE`), validates `max_marks_snapshot`, and locks `examination_results` (`FOR UPDATE`) to block silent INSERT/UPDATE/DELETE of marks after result publication (`EXAM_MARK_PUBLISHED_LOCKED`).
3. **Published Result Immutability & Deferred Audit Pairing (`trg_prevent_published_exam_result_overwrite` + `trg_verify_published_exam_result_audit` + `trg_set_exam_audit_created_txid`)**:
   - `BEFORE UPDATE OR DELETE` trigger blocks `DELETE` (`EXAM_RESULT_DELETE_FORBIDDEN`), blocks unpublishing (`EXAM_RESULT_UNPUBLISH_FORBIDDEN`), blocks key mutations, freezes non-correction workflow columns (`max_marks`, `approval_status`, `calculated_*`, `approved_*`, `published_*`) after publication (`EXAM_RESULT_PUBLISHED_IMMUTABLE`), and requires non-trivial correction metadata.
   - `BEFORE INSERT` trigger `trg_set_exam_audit_created_txid` (`20261226_0017`) unconditionally overwrites `NEW.created_txid := pg_current_xact_id()` (`xid8`), preventing callers from omitting or forging transaction IDs while remaining immune to 32-bit XID wraparound and `VACUUM FREEZE`.
   - `AFTER UPDATE ... DEFERRABLE INITIALLY DEFERRED` constraint trigger (`20261226_0017`, decimal parser corrected in `20261226_0018`) verifies at transaction commit that a same-transaction (`ev.created_txid IS NOT NULL AND ev.created_txid = pg_current_xact_id()`) `result_corrected_post_publication` row exists in `examination_audit_events` matching `tenant_id`, `examination_id`, `result_id`, `actor_user_id`, trimmed `reason`, distinct `previous_value_json`/`new_value_json`, and complete before/after snapshots for `total_marks_obtained`, `percentage`, `grade` (strictly distinguishing missing keys from JSON `null` / SQL `NULL` via `campusos_jsonb_matches_grade`), and `result_status` using safe non-throwing decimal parsing (`campusos_jsonb_to_numeric` with `[.]` character class `^[0-9]{1,6}([.][0-9]{1,2})?$` aligned to non-negative `Numeric(8,2)`/`Numeric(6,2)` domain bounds) (`EXAM_RESULT_AUDIT_REQUIRED`).
4. **Shared-Resource Scheduling Locks**: `create_session` and `update_session` derive deterministic SHA-256 64-bit transaction-local PostgreSQL advisory lock keys (`pg_advisory_xact_lock`) for the target `examination_id`, room(s), invigilator(s), and enrolled section students, acquiring them in sorted integer order before row locks and UTC conflict queries so concurrent cross-exam scheduling cannot race or deadlock.
5. **Append-Only Audit Trail (`trg_prevent_exam_audit_mutation`)**: Rejects `UPDATE` and `DELETE` on `examination_audit_events` (`EXAM_AUDIT_APPEND_ONLY`).

---

## 4. Security, RBAC, Maker-Checker & Privacy Boundaries

- **RBAC Permissions (`exams.*`)**: 15 granular institutional/self permissions spanning cycles, exams, scheduling, candidates, eligibility, seating, marks entry, verification, result approval, publication, post-publication corrections, reporting, and student self-view.
- **`RoleKey.EXAM_CONTROLLER` Cross-Module Boundary**: Granted read-only academic/SIS lookup permissions (`academic.offering.view`, `academic.section.view`, `academic.room.view`, `academic.registration.view`, `academic.timetable.view`, `sis.student.view`, `audit.view`) WITHOUT granting `attendance.report.view`. During candidate eligibility evaluation and listing, informational attendance summaries are computed and returned **only** when the caller holds `attendance.report.view` in matching scope (`attendance_visible = True`); otherwise redacted (`attendance_visible = False`, `attendance_info = None`). No automated attendance detention threshold is enforced.
- **Faculty Scope Isolation**: Users with `RoleKey.FACULTY` only access examinations where they are `Examination.primary_examiner_user_id`, `CourseSection.faculty_user_id`, an assigned `TimetableSession.faculty_user_id` on a published timetable, or an active `ExaminationSession.invigilator_user_id`.
- **Maker-Checker Approval**: `approve_results` verifies that marks are verified and that the approving user did not enter component marks for the candidate unless `ExaminationCycle.allow_self_approval` is explicitly `True`.
- **Timezone-Aware Scheduling & DST Integrity**: Reuses [conflict_service.py](../../backend/app/modules/academics/conflict_service.py) (`resolve_iana_tzinfo`, `check_interval_dst`) and `resolve_session_utc_interval` / `utc_intervals_overlap` in [service.py](../../backend/app/modules/examinations/service.py) to convert `[session_date, start_time, end_time, timezone)` into unambiguous half-open UTC intervals `[utc_start, utc_end)` and search adjacent calendar dates (`utc_start.date() - 1d .. utc_end.date() + 1d`) across sibling examination sessions and published `TimetableSession` occurrences (`Timetable.timezone`). Rejects room double-bookings, published timetable overlaps, invigilator clashes, student exam clashes, capacity over-allocation, out-of-cycle dates, unknown timezones, and DST spring-forward/fall-back transitions (`DST_NONEXISTENT_TIME`, `DST_AMBIGUOUS_TIME`).
- **Explicit Grading Policy**: Grades are assigned strictly from `ExaminationCycle.grading_scale_json` when explicitly configured; otherwise `grade` remains `None` and pass/fail relies strictly on exam and component `passing_marks`.
- **Student Self-View Isolation**: `GET /api/v1/examinations/my/results` resolves `Student` strictly by `(tenant_id, user_id)` and filters `ExaminationResult.is_published = TRUE` so draft, unverified, approved-but-unpublished, and withheld results remain invisible to students.

---

## 5. Key Implementation Files

- Backend models, schemas & services: [models.py](../../backend/app/modules/examinations/models.py), [schemas.py](../../backend/app/modules/examinations/schemas.py), [access_helpers.py](../../backend/app/modules/examinations/access_helpers.py), [service.py](../../backend/app/modules/examinations/service.py), [marks_results_service.py](../../backend/app/modules/examinations/marks_results_service.py)
- API router & migrations: [examinations.py](../../backend/app/api/v1/examinations.py), [20261226_0015_examination_management.py](../../backend/alembic/versions/20261226_0015_examination_management.py), [20261226_0016_examination_integrity_hardening.py](../../backend/alembic/versions/20261226_0016_examination_integrity_hardening.py), [20261226_0017_exam_result_audit_snapshot_integrity.py](../../backend/alembic/versions/20261226_0017_exam_result_audit_snapshot_integrity.py), [20261226_0018_exam_decimal_snapshot_parser.py](../../backend/alembic/versions/20261226_0018_exam_decimal_snapshot_parser.py)
- Frontend types, client & app: [api.ts](../../frontend/src/types/api.ts), [examinations-client.ts](../../frontend/src/lib/examinations-client.ts), [ExaminationsApp.tsx](../../frontend/src/apps/ExaminationsApp.tsx)
