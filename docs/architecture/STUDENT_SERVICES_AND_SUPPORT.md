# CampusOS — Student Services & Support Management Foundation (`CAMPUSOS-020`..`020U`)

## 1. Domain Model & Separation of Concerns

Student Services & Support Management provides a tenant-isolated university helpdesk and student support workflow built directly onto the CampusOS Student Information System (`students`), Institutional Departments (`departments`), Membership/RBAC engine (`institutional_memberships`, `membership_role_assignments`), and Desktop/Mobile shell. Every table enforces `tenant_id`, composite tenant-safe foreign keys, and PostgreSQL `ENABLE` + `FORCE ROW LEVEL SECURITY`.

| Entity | Table | Purpose & Key Invariants |
| :--- | :--- | :--- |
| **Sequence Counter** | `student_service_counters` | Per-tenant, per-year monotonic sequence (`SSR-<YYYY>-<NNNNNN>`) allocated transactionally via `INSERT ... ON CONFLICT DO UPDATE ... RETURNING last_seq`. |
| **Service Category** | `student_service_categories` | Configurable request categories (`code`, `name`, optional `department_id` responsible team or `NULL` for Central Student Services, `default_priority`, `display_order`, `status = active \| inactive`). Immutable `tenant_id` and `code` enforced by `campusos_enforce_ssvc_category_rules()`. Historical requests remain readable after deactivation while new requests on `inactive` categories are rejected at both service and trigger layers (`STUDENT_SERVICE_CATEGORY_INACTIVE`). |
| **Service Request** | `student_service_requests` | Core student support ticket anchored to `student_service_categories`, `students`, `users` (`requester_user_id`), and optional `departments`. Enforces explicit status state machine (`submitted -> triaged -> in_progress -> waiting_for_student -> resolved -> closed`, plus `withdrawn` and `cancelled`), separates internal `status_reason` from student-visible `public_status_reason`, enforces student priority ceiling (`low \| normal \| high`, reserving `urgent` for staff), bounded reopen rules (resolved requests only, up to `reopen_count < 2` within 14 days), and DB-enforced actor, department-reassignment, and assignee validation. |
| **Conversation & Notes** | `student_service_messages` | Append-only message thread (`visibility = public \| internal_note`, `sender_role = student \| staff \| system`). Trigger `campusos_enforce_ssvc_message_rules()` blocks students from reading or writing `internal_note` entries (`STUDENT_SERVICE_INTERNAL_NOTE_FORBIDDEN`) and enforces `SELECT, INSERT`-only least-privilege grants. |
| **Assignment History** | `student_service_assignments` | Append-only routing ledger capturing `assigned`, `reassigned`, and `unassigned` events across department/central teams and individual staff assignees. |
| **Status History** | `student_service_status_history` | Append-only lifecycle log with separate internal `reason` and student-visible `public_reason` plus `created_txid xid8` provenance paired via deferred constraint trigger `trg_verify_ssvc_request_history`. |
| **Audit Log** | `student_service_audit_events` | Append-only governance event stream (`SELECT, INSERT` only for `campusos_app`) with `created_txid xid8` provenance paired on creates, status changes, and assignments via `trg_verify_ssvc_request_audit`. |

---

## 2. Lifecycle, Privacy & Authorization Boundaries

### Request Lifecycle State Machine
- **Student actions**:
  - Submit request (`submitted`) under an active category (optional requested priority capped at `low | normal | high`).
  - Post `public` follow-up messages while status is active (`submitted`, `triaged`, `in_progress`, `waiting_for_student`). Posting a student reply while `waiting_for_student` transitions back to `in_progress`.
  - Withdraw request (`withdrawn`) while in `submitted`, `triaged`, or `waiting_for_student`.
  - Reopen a `resolved` request (`resolved -> in_progress`) with a required reason within 14 days and up to 2 total reopens.
- **Staff actions**:
  - Transition across `submitted -> triaged | in_progress | waiting_for_student | resolved | cancelled`, `triaged -> in_progress | waiting_for_student | resolved | cancelled`, `in_progress <-> waiting_for_student -> resolved | cancelled`, `resolved -> closed | in_progress`.
  - Escalate or adjust `priority` including `urgent`.
  - Resolving requires `resolution_summary` and `resolved_by_user_id`; closing requires `closed_at` and `closed_by_user_id`; cancelling requires a status reason.

### Confidentiality of `internal_note` Messages, Internal Reasons & Assignee Identity
- `GET /me/requests` and `GET /me/requests/{id}` strictly filter `StudentServiceMessage.visibility == 'public'`, hiding `internal_note` entries both in PostgreSQL query predicates and DTO serialization.
- Internal operational `status_reason` (`student_service_requests.status_reason`) and `reason` (`student_service_status_history.reason`) are separated from `public_status_reason` and `public_reason` (staff set student-facing explanations via `student_visible_reason` when transitioning). Student views return only `public_status_reason` / `public_reason` and never expose staff-only operational reasons.
- Staff endpoints similarly strip `internal_note` messages unless the caller holds `student_service.request.internal_note` (for example, `REGISTRAR` has view/report access without internal notes).
- Student-facing detail responses mask individual staff actor identities on history entries as `"Student Support Team"` unless explicit staff identity exposure applies.
- `GET /student-services/departments` pushes institutional scope into SQL (`UNIVERSITY_ADMIN`, `STUDENT_SUPPORT_STAFF`, and `REGISTRAR` receive all active tenant departments; `DEPARTMENT_HEAD` receives only assigned active departments; `STUDENT` and `FACULTY` receive `[]`). `GET /student-services/assignees` when `department_id` is omitted (`NULL`, central requests) returns only `INSTITUTION`-scoped assignees (`student_service.request.manage` / `student_service.request.respond`), excluding department-only `DEPARTMENT_HEAD` members.

### RBAC Permissions & Department Scope

| Role | Granted `student_service.*` Permissions | Scope & Restrictions |
| :--- | :--- | :--- |
| **University Admin (`UNIVERSITY_ADMIN`)** | All 8 staff/ops permissions (`category.*`, `request.*`, `report.view`) | Full institution-wide access across all departments and central tickets. |
| **Student Support Staff (`STUDENT_SUPPORT_STAFF`)** | All 8 staff/ops permissions (`category.*`, `request.*`, `report.view`) | Full institution-wide helpdesk triage, routing, internal notes, categories, and reporting. |
| **Department Head (`DEPARTMENT_HEAD`)** | `category.view`, `request.view`, `request.assign`, `request.manage`, `request.respond`, `request.internal_note`, `report.view` | Strict `DEPARTMENT` scope via `resolve_institutional_scope_filter`: views and operates strictly on requests routed to their department (excluded from other departments and `department_id IS NULL` central requests). |
| **Registrar (`REGISTRAR`)** | `category.view`, `request.view`, `report.view` | Read-only queue and workload oversight; internal notes filtered out; no assign, manage, respond, or category writes. |
| **Faculty (`FACULTY`)** | `category.view` | Read-only access to service category catalog; denied (`403`) on requests, queue, and reports. |
| **Student (`STUDENT`)** | `category.view`, `self.view`, `self.create`, `self.update` | Strict `SELF` scope: submits and tracks own requests; denied (`403`) on sibling students' requests, staff queue, internal notes, and assignments. |
| **HR Staff, Finance Staff, Maintenance Staff, Placement Staff, Exam Controller** | None | Denied (`403`) across all `/api/v1/student-services/*` routes. |

---

## 3. PostgreSQL Trigger & Concurrency Hardening (`20261228_0029` – `20261228_0033`)

1. **Tenant RLS & Least-Privilege Grants**:
   - All 7 `student_service_*` tables have `ENABLE` + `FORCE ROW LEVEL SECURITY` scoped by `app.current_tenant_id`.
   - `campusos_app` runs with `NOBYPASSRLS` and zero `DELETE`/`TRUNCATE` privileges on all 7 tables, plus `SELECT, INSERT`-only privileges on `student_service_messages`, `student_service_assignments`, `student_service_status_history`, and `student_service_audit_events`.
2. **Database-Enforced Actor, Cross-Department Reassignment & Assignee Authorization (`0030` + `0031`)**:
   - `campusos_enforce_ssvc_request_rules()` locks involved rows in deterministic canonical order (`student_service_requests -> student_service_categories -> students -> institutional_memberships (im.id ASC FOR SHARE) -> membership_role_assignments (mra.id ASC FOR SHARE OF mra)` without locking read-only RBAC catalog tables `roles`, `role_permissions`, `permissions`).
   - Enforces active non-expired actor membership (`institutional_memberships`), optional session verification when `app.current_user_id` is set, single-role-assignment `student_service.request.manage` permission & `INSTITUTION`/`DEPARTMENT` scope for staff transitions, and strict `requester_user_id == students.user_id` + `student_service.self.update` limits for student actions (blocking priority changes and staff-only states).
   - **Cross-department reassignment (`0031`)**: An active `INSTITUTION`-scoped `student_service.request.assign` role assignment authorizes any department move (including central `NULL <-> department`). Otherwise, central `NULL` source or target moves are denied fail-closed, and department-to-department moves (`OLD.department_id -> NEW.department_id`) independently verify an active unrevoked `student_service.request.assign` + `DEPARTMENT` assignment for `OLD.department_id` **and** an active unrevoked `student_service.request.assign` + `DEPARTMENT` assignment for `NEW.department_id` on the same active actor membership (allowing dual-department holders to reassign between their departments without ever combining a permission from one binding with a scope from another).
   - Assignee eligibility/scope (`student_service.request.manage` or `student_service.request.respond`) remains enforced on assignments and cross-department reassignments.
3. **Complete Same-Transaction Deferred Provenance & Snapshot Contract (`xid8`, `0030` – `0033`)**:
   - `campusos_enforce_ssvc_request_rules()` rejects standalone `status_reason` / `public_status_reason` edits without a status transition, rejects blank non-null status reasons, and enforces non-blank required reasons (`>= 3` chars) for `withdrawn`, `cancelled`, reopen (`resolved -> in_progress`), and student reply (`waiting_for_student -> in_progress`).
   - **Creation (`INSERT`) provenance (`0032`)**: Preserves `create_my_request()` without `NULL` bypass — when `NEW.status_reason IS NULL AND NEW.public_status_reason IS NULL`, `campusos_verify_ssvc_request_history()` requires exact initial values `h.reason = 'Submitted by student' AND h.public_reason = 'Submitted by student'` (rejecting arbitrary forged strings); if explicitly populated at creation, `h.reason` and `h.public_reason` must match `NEW.status_reason` and `NEW.public_status_reason`. `request_submitted` audit events require `e.reason IS NOT DISTINCT FROM COALESCE(NEW.status_reason, NEW.public_status_reason)` (`NULL` on `create_my_request()`) plus complete `new_value_json` snapshot keys (`request_number`, `status`, `priority`, `status_reason`, `public_status_reason`).
   - **Status/Priority `UPDATE` provenance (`0032`)**: `campusos_verify_ssvc_request_history()` requires exact `h.reason IS NOT DISTINCT FROM NEW.status_reason` and `h.public_reason IS NOT DISTINCT FROM NEW.public_status_reason` in `pg_current_xact_id()`.
   - **Audit schema distinction, snapshot & priority-only verification (`0032` + `0033`)**: Because `student_service_audit_events` has a single top-level `reason` column (`e.reason`), one scalar column cannot independently represent two distinct reasons when staff record both an internal `status_reason` and a separate `public_status_reason`. Instead, top-level `e.reason` unconditionally requires `e.reason IS NOT DISTINCT FROM COALESCE(NEW.status_reason, NEW.public_status_reason)` across **both** status transitions and priority-only updates (`0033`: `OLD.status IS NOT DISTINCT FROM NEW.status` AND `OLD.priority IS DISTINCT FROM NEW.priority`), rejecting any fabricated or mismatched audit reason even when valid and non-blank. `campusos_verify_ssvc_request_audit()` independently verifies **all 4 fields** (`status`, `priority`, `status_reason`, `public_status_reason`) in **both** `previous_value_json` and `new_value_json` via `campusos_ssvc_jsonb_matches_opt_text()`, rejecting missing keys, wrong JSONB types, or mismatched values without copying internal reasons into student-visible fields. Assignment mutations require an atomic `JOIN` across `student_service_audit_events` and `student_service_assignments` matching endpoints, actor, event type, JSONB UUIDs, and non-blank reason in `pg_current_xact_id()`.

---

## 4. API Endpoints (`/api/v1/student-services/*`)

- `GET /student-services/departments`
- `GET / POST /student-services/categories`, `PATCH /student-services/categories/{category_id}`
- `GET / POST /student-services/me/requests`, `GET /student-services/me/requests/{request_id}`
- `POST /student-services/me/requests/{request_id}/messages`, `POST /student-services/me/requests/{request_id}/withdraw`, `POST /student-services/me/requests/{request_id}/reopen`
- `GET /student-services/assignees`
- `GET /student-services/requests`, `GET /student-services/requests/{request_id}`
- `POST /student-services/requests/{request_id}/assign`, `POST /student-services/requests/{request_id}/transition`, `POST /student-services/requests/{request_id}/messages`
- `GET /student-services/reports/summary`, `GET /student-services/audit-events`

---

## 5. Out-of-Scope Boundaries

This milestone provides the foundational Student Services & Support module and intentionally excludes:
- Full email ticketing or inbound SMTP/IMAP gateways.
- Live WebSocket/push notification chat servers or SMS integrations.
- Complex multi-branch SLA escalation engines or automated chatbot/AI routing.
- Generic attachment virus-scanning object-storage pipelines.
