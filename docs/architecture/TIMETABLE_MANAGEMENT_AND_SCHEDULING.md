# Timetable Management and Scheduling Architecture (`CAMPUSOS-013`)

## 1. Domain Model & Tenant-Safe Boundaries

`CAMPUSOS-013` connects the Institutional Academic Foundation (`AcademicYear`, `AcademicTerm`, `Program`, `CourseOffering`, `CourseSection`), Course Registration (`CourseRegistration`), and institutional role bindings (`InstitutionalMembership`, `MembershipRoleAssignment`, `Role`, `User`) through three tenant-owned tables (`backend/app/modules/academics/models.py`):

| Entity (`table`) | Purpose | Key Constraints, Composite FKs & Triggers |
| :--- | :--- | :--- |
| **`AcademicRoom`** (`academic_rooms`) | Minimal classroom, laboratory, seminar, or auditorium inventory (future Facilities `M8` anchor) | `UNIQUE(tenant_id, id)`, `UNIQUE(tenant_id, room_code)`, optional composite FK `(tenant_id, department_id) -> departments(tenant_id, id)` (`NULL` = campus-shared room), `CHECK(capacity > 0 AND capacity <= 5000)`, `room_type IN ('lecture_hall', 'classroom', 'laboratory', 'seminar_room', 'auditorium')`, `status IN ('active', 'inactive', 'maintenance', 'archived')`. |
| **`Timetable`** (`timetables`) | Versioned institutional schedule header per `(tenant_id, academic_term_id, department_id, program_id)` context | Composite FKs to `academic_years`, `academic_terms`, `departments`, optional `programs`, and self-referential `(tenant_id, source_timetable_id)`. Partial unique indexes `uq_timetables_ctx_prog_ver` (`program_id IS NOT NULL`) and `uq_timetables_ctx_dept_ver` (`program_id IS NULL`) enforce strictly unique `version_number >= 1` per context. PostgreSQL `BEFORE UPDATE` trigger `trg_prevent_published_timetable_update` rejects any mutation once `status = 'published'`. |
| **`TimetableSession`** (`timetable_sessions`) | Weekly recurring teaching activity for a `CourseSection` inside a `Timetable` | Composite FKs `(tenant_id, timetable_id) -> timetables`, `(tenant_id, course_offering_id) -> course_offerings`, `(tenant_id, course_offering_id, course_section_id) -> course_sections` (guarantees section belongs to exact offering), and `(tenant_id, room_id) -> academic_rooms`. `CHECK(start_time < end_time)`, `CHECK(effective_start_date <= effective_end_date)`, valid ISO weekday `'monday'..'sunday'`, `session_type IN ('lecture', 'tutorial', 'practical', 'laboratory', 'seminar')`. Trigger `trg_enforce_draft_timetable_session_write` (hardened in `20261226_0011` and serialized in `20261226_0012`) acquires `FOR UPDATE` row locks on both `OLD` and `NEW` parent `timetables` rows in ascending UUID order (`LEAST`/`GREATEST`), serializing session writes against timetable publication without AB-BA deadlocks, blocking published-session reparenting (`TIMETABLE_PUBLISHED_IMMUTABLE`), and rejecting cross-tenant transfers (`TIMETABLE_SESSION_TENANT_IMMUTABLE`). |

---

## 2. Timetable Versioning & Controlled Lifecycle

- **Lifecycle States**: `draft -> review -> approved -> published` (with pre-publication revision returns `review -> draft` and `approved -> draft`).
- **Immutability**: Once published (`published_at`, `published_by_user_id`), both the service layer (`409 TIMETABLE_PUBLISHED_IMMUTABLE`) and PostgreSQL row triggers block any modification or deletion of the published timetable and its sessions.
- **Version Forking**: Changes to a published schedule require invoking `POST /timetables/{id}/new-version`, which acquires a context-scoped transaction-local advisory lock (`pg_advisory_xact_lock('campusos_tt_ctx', ...)`) and atomically allocates `MAX(version_number) + 1`, cloning all sessions into a new `draft` linked via `source_timetable_id`. Published `v1` history remains completely untouched.
- **Concurrent Publication Safety**: `publish_timetable` acquires a term-level advisory lock (`pg_advisory_xact_lock('campusos_tt_pub', ...)`) + row-level `FOR UPDATE` on the `Timetable`, re-validating cross-context published schedules and live student registrations immediately before transitioning to `'published'`.

---

## 3. Conflict Detection Algorithms (`conflict_service.py`)

### Temporal & Timezone Overlap Strategy

- **Timezone Consistency**: Timetables default `timezone` from `TenantProfile.default_timezone` (`Asia/Kolkata` fallback), validated strictly against IANA timezones via `resolve_iana_tzinfo` (`zoneinfo.ZoneInfo` backed by the `tzdata` dependency on Windows/minimal OS environments, retaining fixed-offset fallbacks strictly for non-DST zones and failing closed for invalid or missing DST zones). Session `start_time`/`end_time` store wall-clock times in the timetable's declared timezone.
- **Time Interval Overlap (Half-Open `[start_time, end_time)`)**: `a_start < b_end and b_start < a_end`. Adjacent slots such as `09:00–10:00` and `10:00–11:00` evaluate `10:00 < 10:00 -> False` (no false conflict).
- **Effective Date Range Overlap (Closed `[effective_start_date, effective_end_date]`)**: `a_start <= b_end and b_start <= a_end`.
- **Cross-Timezone Extreme Spread & DST Policy (`O(W)` weekly complexity)**:
  - **Weekday Search Window (`k ∈ {-2, -1, 0, +1, +2}`)**: Because single-day local intervals span `[00:00, 24:00)` and valid Earth IANA offsets span `[-12h, +14h]` (`|O_B - O_A| ≤ 26h`), `(s_A - e_B) + (O_B - O_A) < 24k < (e_A - s_B) + (O_B - O_A)` yields `-50h < 24k < +50h` (`k ∈ {-2, -1, 0, +1, +2}`), catching extreme two-day collisions such as `UTC-12` Monday `22:00–23:59` (`Tue 10:00–11:59 UTC`) vs `UTC+14` Wednesday `00:00–02:00` (`Tue 10:00–12:00 UTC`).
  - **DST Interval-Wide Transition Policy (`CAMPUSOS-013T`)**: Every weekly occurrence of `[start_time, end_time)` in non-fixed-offset zones is inspected across the entire interval using `check_interval_dst`:
    - Endpoint classification probes `start_time` and `end_probe = end_time - 1µs` so clean half-open boundaries ending exactly at a transition (e.g., `00:00–01:00` before `01:00`) or starting immediately after one remain valid.
    - Spanning classification compares `utcoffset(start_time)` against `utcoffset(end_probe)`: under single-day scheduling (`00:00 <= start_time < end_time < 24:00`) and standard IANA timezones with at most one DST transition per local calendar day, any spring-forward offset increase (`utcoffset(end_probe) > utcoffset(start_time)`) or fall-back offset decrease (`utcoffset(end_probe) < utcoffset(start_time)`) strictly inside `[start_time, end_time)`—including multi-hour spans like `00:30–02:30` and non-1-hour shifts—is detected analytically without fixed-step sampling.
    - **Spring-forward gap (`DST_NONEXISTENT_TIME`, `blocking`)**: Flagged whenever any occurrence contains nonexistent local times or spans across a spring-forward gap. Intervals with nonexistent endpoints return `None` from UTC instant normalization instead of silently shifting to post-gap UTC times.
    - **Fall-back fold (`DST_AMBIGUOUS_TIME`, `blocking`)**: Flagged whenever any occurrence falls inside or spans across a repeated hour. Cross-timezone comparisons cover the conservative union envelope `[min(fold=0), max(fold=1))` so overlaps in either fold are never missed.

### Evaluated Conflict Categories

Every validation run checks sessions in the target timetable against both peer sessions in the same timetable and the **latest published** timetable of every other `(department_id, program_id)` context in the same `academic_term_id` (excluding superseded versions of the same context):

1. **`ROOM_CONFLICT` (`blocking`)**: Same `room_id` booked for overlapping day, date window, and time.
2. **`FACULTY_CONFLICT` (`blocking`)**: Same `faculty_user_id` assigned to overlapping sessions.
3. **`SECTION_CONFLICT` (`blocking`)**: Same `course_section_id` scheduled across overlapping slots.
4. **`STUDENT_CONFLICT` (`blocking`)**: Derived dynamically from active `CourseRegistration` records (`status = 'registered'`) in the tenant. Detects whenever one or more enrolled students hold simultaneous registrations in both `A.course_section_id` and `B.course_section_id`. Responses report `affected_student_count`, `course_codes`, and `section_codes` with zero student PII (no names, emails, or IDs exposed).
5. **`ROOM_CAPACITY_EXCEEDED` (`blocking`) / `ROOM_CAPACITY_WARNING` (`warning`) / `ROOM_INACTIVE` (`blocking`)**: Blocks scheduling inactive rooms or rooms smaller than `section.current_enrollment`, and warns when `room.capacity < section.max_capacity`.

Unresolved `blocking` conflicts prevent transitioning a timetable through `submit-review`, `approve`, or `publish` (`409 TIMETABLE_HAS_CONFLICTS`).

---

## 4. Faculty Assignment & Room Suitability Validation

- Assigning a non-null `faculty_user_id` requires:
  1. An active `User` and active `InstitutionalMembership` in `tenant_id`.
  2. At least one unrevoked `MembershipRoleAssignment` holding `Role.key == 'faculty'` (`422 USER_NOT_FACULTY_ROLE` if absent—active membership alone is insufficient).
  3. Scope match (`INSTITUTION`, `DEPARTMENT` matching `offering.department_id`, or `COURSE` matching `offering.course_id`; else `422 FACULTY_SCOPE_MISMATCH`).
- Assigning `room_id` requires `status = 'active'` and ownership matching `department_id IS NULL` (campus-shared) or `timetable.department_id`.

---

## 5. RBAC, Multi-Tenancy & Least-Privilege Grants

- **Permissions (`catalog.py`)**: `academic.room.view`, `academic.room.manage`, `academic.timetable.view`, `academic.timetable.manage`, `academic.timetable.review`, `academic.timetable.approve`, `academic.timetable.publish`, `academic.timetable.conflict.view`.
- **Roles**:
  - `university_admin`, `registrar`: Full `INSTITUTION`-scoped access to all 8 permissions.
  - `department_head`: `DEPARTMENT`-scoped access to manage/review/approve their department's timetables and manage department-owned rooms (shared rooms view-only); **cannot publish** (`academic.timetable.publish` omitted) and receives `403` on other departments.
  - `faculty`, `student`: Zero timetable-management privileges (`403` fail-closed).
- **PostgreSQL RLS & Grants (`20261225_0010`, hardened `20261226_0011`..`0012`)**:
  - `ENABLE`/`FORCE ROW LEVEL SECURITY` with `RESTRICTIVE` tenant isolation policies on all 3 tables.
  - `campusos_app` receives `SELECT, INSERT, UPDATE` only on `academic_rooms` and `timetables`, and `SELECT, INSERT, UPDATE, DELETE` on `timetable_sessions` (draft session writes/deletes serialized under `FOR UPDATE` locks on both `OLD` and `NEW` parents by `trg_enforce_draft_timetable_session_write`).

---

## 6. API Design (`/api/v1/academics/*`)

- **Rooms**: `GET /rooms`, `POST /rooms`, `PATCH /rooms/{id}`, `POST /rooms/{id}/status`, `GET /rooms/{id}/availability`
- **Timetables & Lifecycle**: `GET /timetables/eligible-faculty`, `GET /timetables`, `POST /timetables`, `GET /timetables/{id}`, `PATCH /timetables/{id}`, `GET /timetables/{id}/versions`, `POST /timetables/{id}/new-version`, `POST /timetables/{id}/submit-review`, `POST /timetables/{id}/return-draft`, `POST /timetables/{id}/approve`, `POST /timetables/{id}/publish`
- **Sessions & Conflict Detection**: `GET /timetables/{id}/sessions`, `POST /timetables/{id}/sessions/check`, `POST /timetables/{id}/sessions`, `GET /timetable-sessions/{id}`, `PATCH /timetable-sessions/{id}`, `DELETE /timetable-sessions/{id}`, `POST /timetables/{id}/validate`, `GET /timetables/{id}/conflicts`

All write endpoints require valid session cookies + `X-CSRF-Token`, reject unmodeled payload fields (`extra="forbid"`), and emit `AuthzAuditEvent` rows.

---

## 7. Known Limitations & Planned Extensions

- **Attendance, Examinations & Self-Service Portals**: Attendance marking (`M4`), exam timetabling (`M5`), faculty teaching-schedule portals, and student personal schedule views remain planned for subsequent milestones.
- **Optimization, Constraints & DST Assumptions**: Automated solver scheduling, faculty credit-hour load balancing, and holiday-calendar single-date exceptions are out of scope for `CAMPUSOS-013`. Additionally, the analytical endpoint-offset DST detector assumes single-day sessions (`00:00 <= start_time < end_time < 24:00`) and IANA timezones with at most one offset transition within a single local calendar day.
