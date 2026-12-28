# CampusOS — Student Services & Support Management Foundation (`CAMPUSOS-020`)

## 1. Domain Model & Separation of Concerns

Student Services & Support Management provides a tenant-isolated university helpdesk and student support workflow built directly onto the CampusOS Student Information System (`students`), Institutional Departments (`departments`), Membership/RBAC engine (`institutional_memberships`, `membership_role_assignments`), and Desktop/Mobile shell. Every table enforces `tenant_id`, composite tenant-safe foreign keys, and PostgreSQL `ENABLE` + `FORCE ROW LEVEL SECURITY`.

| Entity | Table | Purpose & Key Invariants |
| :--- | :--- | :--- |
| **Sequence Counter** | `student_service_counters` | Per-tenant, per-year monotonic sequence (`SSR-<YYYY>-<NNNNNN>`) allocated transactionally via `INSERT ... ON CONFLICT DO UPDATE ... RETURNING last_seq`. |
| **Service Category** | `student_service_categories` | Configurable request categories (`code`, `name`, optional `department_id` responsible team or `NULL` for Central Student Services, `default_priority`, `display_order`, `status = active \| inactive`). Immutable `tenant_id` and `code` enforced by `campusos_enforce_ssvc_category_rules()`. Historical requests remain readable after deactivation while new requests on `inactive` categories are rejected at both service and trigger layers (`STUDENT_SERVICE_CATEGORY_INACTIVE`). |
| **Service Request** | `student_service_requests` | Core student support ticket anchored to `student_service_categories`, `students`, `users` (`requester_user_id`), and optional `departments`. Enforces explicit status state machine (`submitted -> triaged -> in_progress -> waiting_for_student -> resolved -> closed`, plus `withdrawn` and `cancelled`), student priority ceiling (`low \| normal \| high`, reserving `urgent` for staff), bounded reopen rules (resolved requests only, up to `reopen_count < 2` within 14 days), and DB-enforced assignee validation. |
| **Conversation & Notes** | `student_service_messages` | Append-only message thread (`visibility = public \| internal_note`, `sender_role = student \| staff \| system`). Trigger `campusos_enforce_ssvc_message_rules()` blocks students from reading or writing `internal_note` entries (`STUDENT_SERVICE_INTERNAL_NOTE_FORBIDDEN`) and enforces `SELECT, INSERT`-only least-privilege grants. |
| **Assignment History** | `student_service_assignments` | Append-only routing ledger capturing `assigned`, `reassigned`, and `unassigned` events across department/central teams and individual staff assignees. |
| **Status History** | `student_service_status_history` | Append-only lifecycle log with `created_txid xid8` provenance paired via deferred constraint trigger `trg_verify_ssvc_request_history`. |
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

### Confidentiality of `internal_note` Messages & Assignee Identity
- `GET /me/requests` and `GET /me/requests/{id}` strictly filter `StudentServiceMessage.visibility == 'public'`, hiding `internal_note` entries both in PostgreSQL query predicates and DTO serialization.
- Staff endpoints similarly strip `internal_note` messages unless the caller holds `student_service.request.internal_note` (for example, `REGISTRAR` has view/report access without internal notes).
- Student-facing detail responses mask individual staff actor identities on history entries as `"Student Support Team"` unless explicit staff identity exposure applies.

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

## 3. PostgreSQL Trigger & Concurrency Hardening (`20261228_0029_student_services_foundation`)

1. **Tenant RLS & Least-Privilege Grants**:
   - All 7 `student_service_*` tables have `ENABLE` + `FORCE ROW LEVEL SECURITY` scoped by `app.current_tenant_id`.
   - `campusos_app` runs with `NOBYPASSRLS` and zero `DELETE`/`TRUNCATE` privileges on all 7 tables, plus `SELECT, INSERT`-only privileges on `student_service_messages`, `student_service_assignments`, `student_service_status_history`, and `student_service_audit_events`.
2. **Database-Enforced Assignment Permission & Scope Lock**:
   - When `assigned_to_user_id` is set or changed on `student_service_requests`, `campusos_enforce_ssvc_request_rules()` locks the assignee's `institutional_memberships` (`FOR SHARE`) and `membership_role_assignments` (`FOR SHARE OF mra`) rows, verifies active non-expired membership, verifies at least one granted operational permission (`student_service.request.manage` or `student_service.request.respond`), and verifies matching `INSTITUTION` or `DEPARTMENT` scope for `NEW.department_id`. Concurrent role revocation serializes cleanly without locking read-only RBAC catalog tables.
3. **Same-Transaction Deferred Provenance (`xid8`)**:
   - `trg_verify_ssvc_request_history` and `trg_verify_ssvc_request_audit` (`DEFERRABLE INITIALLY DEFERRED`) verify via `pg_current_xact_id()` that direct SQL mutations cannot bypass status history, assignment logs, or audit events.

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
