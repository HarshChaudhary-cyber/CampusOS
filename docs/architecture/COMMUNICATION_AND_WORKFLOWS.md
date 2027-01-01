# CampusOS — Communication, Workflows & Analytics Architecture (`CAMPUSOS-022`)

> **Milestone**: `CAMPUSOS-022` + `022R` + `022S` + `022T` — Communication, Workflows & Analytics Foundation & Integrity Hardening (M12)
>
> **Status**: `CAMPUSOS-022`, `022R`, `022S`, and `022T` implemented and verified against FastAPI + PostgreSQL 16 (tracked in `IMPLEMENTATION_STATUS.md`).

---

## 1. Product & Architectural Scope

**Communication, Workflows & Analytics** connects CampusOS's existing 11 institutional modules (`Access`, `Academics`, `Admissions`, `SIS`, `Attendance`, `Examinations`, `Finance`, `Faculty & HR`, `Facilities`, `Placement`, `Student Services`, `Research`) through:

1. **Institution-scoped Communication**: Draft/review/scheduled/published/archived announcements, audience targeting (`institution`, `department`, `role`, `program`), attachment metadata safety validation, read & acknowledgement receipts, user notification inbox (`unread`/`read`, mark one/all read), event-level deduplication (`uq_comms_notif_dedupe`), and category notification preferences with non-overridable mandatory security/operational notices.
2. **Configurable Maker-Checker Workflows**: Versioned workflow definitions (`workflow_definitions` + `workflow_steps`), runtime workflow instances (`workflow_instances`), sequential/role/department/specific-user tasks (`workflow_tasks`), return-for-correction & resubmission, escalation metadata, cancellation with mandatory reason, append-only `xid8` `workflow_history`, and controlled integration adapters into existing domain modules (`comms_announcement`, `research_proposal`, `admission_application`, `fee_payment`, `examination`).
3. **Role-Authorized Operational Analytics**: SQL-pushed bounded-window (`1–365` days) reporting across 12 institutional categories with explicit metric definitions, strict unavailable-vs-zero semantics, departmental SQL pushdown, protected Finance/HR permission gates, and self-only personal metrics for `STUDENT` and `FACULTY`.

---

## 2. Database Schema & Security (`20261230_0039`..`20261230_0042`)

Added 12 tenant-scoped tables in `public`, all protected with `ENABLE ROW LEVEL SECURITY`, `FORCE ROW LEVEL SECURITY`, `tenant_isolation` `RESTRICTIVE` policy (`app.current_tenant_id`), `campusos_migrator` ownership, and least-privilege `campusos_app` grants. Migration `20261230_0040` adds tamper-resistant `campusos_internal.cwf_consumed_events` (`FORCE ROW LEVEL SECURITY`, zero `PUBLIC`/`campusos_app` privileges, append-only mutation trigger), durable orchestration state columns + `ck_wf_inst_domain_finality` on `workflow_instances`, `created_by_user_id`/`updated_by_user_id` on `workflow_tasks`, and `SECURITY DEFINER SET search_path = pg_catalog, public` deferred triggers. Migration `20261230_0041` upgrades snapshot matching and synchronous lifecycle triggers to verify exact timezone-aware `TIMESTAMPTZ` values (`completed_at`, `domain_action_executed_at`, `due_at`, `escalated_at`, `acted_at`) plus `updated_by_user_id`, `cancelled_by_user_id`, `created_by_user_id`, `summary`, and `requester_membership_id`, and enforces audited `workflow_task.due_date_updated` provenance. Migration `20261230_0042` removes `workflow.report.view` from PostgreSQL write authorization in `campusos_enforce_wf_task_rules()`, enforces the dedicated `workflow.task.manage` permission for both `due_at` updates and `escalated` transitions, and hardens `campusos_has_cwf_permission()` plus synchronous task triggers to require `m.revoked_at IS NULL` and `mra.revoked_at IS NULL`:

| Table | Role & Grants (`campusos_app`) | Core Security & Integrity Invariants |
| :--- | :--- | :--- |
| `comms_workflow_counters` | `SELECT, INSERT, UPDATE` | Per-tenant annual sequence allocation (`ANN-YYYY-NNNNNN`, `WFI-YYYY-NNNNNN`) serialized via `pg_advisory_xact_lock`. |
| `workflow_definitions` | `SELECT, INSERT, UPDATE` | Unique `(tenant_id, definition_key, version_number)`; partial unique `uq_wf_def_one_active_per_key`; immutable key/version/domain & active policy fields. |
| `workflow_steps` | `SELECT, INSERT, UPDATE, DELETE` | `trg_enforce_wf_step_rules` locks parent definition `FOR UPDATE` and forbids step edits unless parent `status = 'draft'`. |
| `workflow_instances` | `SELECT, INSERT, UPDATE` | Partial unique `uq_wf_inst_active_entity`; partial unique `uq_wf_inst_tenant_domain_idem`; `ck_wf_inst_domain_finality` blocking `approved`/`rejected` finality while domain action is pending/failed; terminal & timestamp immutability (`completed_at`, `domain_action_executed_at`, cancellation metadata); deferred `SECURITY DEFINER` `xid8` trigger verifying exact actor, action, `status_reason`, 24-field `OLD`/`NEW` JSONB snapshots (including exact `TIMESTAMPTZ` matchers), matching `workflow_history`, and 1-to-1 consumption via `campusos_internal.cwf_consumed_events`. |
| `workflow_tasks` | `SELECT, INSERT, UPDATE` | One open task (`uq_wf_task_one_open_per_instance`); `trg_enforce_wf_task_rules` checks `FOR SHARE` active non-revoked membership + `FOR SHARE OF mra` non-revoked `workflow.task.act` + optional `required_domain_permission` + dedicated `workflow.task.manage` (`due_at` & escalation authorization, keeping `workflow.report.view` strictly read-only) + `workflow.definition.manage` cancellation + maker-checker (`acted_by_user_id <> requester_user_id`) + `acted_at`/`escalated_at`/`due_at` invariants; deferred `SECURITY DEFINER` `xid8` trigger verifying exact actor, action (`due_date_updated`, decisions, escalation, cancellation), reason, 19-field `OLD`/`NEW` JSONB snapshots (including exact `due_at`, `escalated_at`, `acted_at`), matching `workflow_history`, and 1-to-1 event consumption. |
| `workflow_history` | `SELECT, INSERT` (append-only) | `created_txid xid8` trigger stamp; `trg_prevent_cwf_wf_hist_mutation` blocks all `UPDATE`/`DELETE`. |
| `comms_announcements` | `SELECT, INSERT, UPDATE` | `trg_enforce_comms_announcement_rules` enforces attachment reference safety, department-scoped staff restriction (`COMMS_ANNOUNCEMENT_SCOPE_DENIED`), approval gating, and maker-checker self-approval denial. |
| `comms_announcement_audiences` | `SELECT, INSERT, UPDATE, DELETE` | `trg_enforce_comms_audience_rules` locks parent announcement `FOR SHARE` and rejects mutations once `published` or `archived`. |
| `comms_announcement_reads` | `SELECT, INSERT, UPDATE` | Preserves read/acknowledgement timestamps (`acknowledged_at` immutable once recorded). |
| `comms_notification_preferences` | `SELECT, INSERT, UPDATE` | Unique `(tenant_id, user_id)` with valid `digest_mode`. |
| `comms_notifications` | `SELECT, INSERT, UPDATE` | Unique `(tenant_id, recipient_user_id, dedupe_key)` (`uq_comms_notif_dedupe`); `trg_enforce_comms_notification_rules` freezes payload/routing fields so only `status`/`read_at` can change. |
| `comms_workflow_audit_events` | `SELECT, INSERT` (append-only) | `created_txid xid8` trigger stamp; `trg_prevent_cwf_audit_mutation` blocks all `UPDATE`/`DELETE`. |

---

## 3. RBAC Permissions & Audience Rules

15 canonical permissions added in `COMMS_WORKFLOW_ANALYTICS_PERMISSION_CATALOG` (mapped with least privilege across institutional roles; never granted to `PLATFORM_SUPER_ADMIN`):

- **Communication**: `comms.announcement.view`, `comms.announcement.manage`, `comms.announcement.publish`, `comms.announcement.audience.manage`, `comms.notification.self`, `comms.notification.send`
- **Workflows**: `workflow.definition.view`, `workflow.definition.manage`, `workflow.task.view`, `workflow.task.act`, `workflow.task.manage`, `workflow.report.view`
- **Analytics**: `analytics.self.view`, `analytics.department.view`, `analytics.institution.view`

### Security Boundaries Enforced Server-Side
- `workflow.task.manage` separates task deadline (`due_at`) and SLA escalation governance (`UNIVERSITY_ADMIN`, `REGISTRAR`, and department-scoped `DEPARTMENT_HEAD`) from `workflow.definition.manage` (workflow templates), `workflow.task.act` (assigned task decisions), and strictly read-only `workflow.report.view` (never authorizing task writes; excluded from `FACULTY`, `STUDENT`, and finance/HR/exam/placement/student-support/research/maintenance roles).
- `DEPARTMENT_HEAD` holds department-scoped `comms.announcement.manage`/`publish`, `workflow.task.manage`, and `analytics.department.view`; PostgreSQL trigger and service validation reject attempts to manage sibling-department or campus-wide tasks, create/publish `institution`-wide announcements, or query sibling departments.
- Students and non-managing staff cannot see non-published drafts, out-of-audience notices (enforced identically on both list and detail endpoints), `internal_notes`, or `reviewer_comments`.

---

## 4. Safe External Domain Action Orchestration & Recovery

`WorkflowService.act_on_task` executes final external domain decisions (`research_proposal`, `admission_application`, `fee_payment`, `examination`) inside **the same PostgreSQL transaction (`session=db`)** as the `workflow_instances` and `workflow_tasks` transition:
- **Authoritative Shared-TX Execution**: Locks `workflow_instances` and `workflow_tasks` `FOR UPDATE`, verifies task RBAC + maker-checker + domain permission, inspects authoritative domain state (`FOR UPDATE`), and invokes `ResearchProposalsService.decide_proposal(..., session=db)`, `AdmissionsService.decide_application(..., session=db)`, `FinancePaymentsService.verify_payment(..., session=db)`, or `ExaminationMarksResultsService.approve_results(..., session=db)`. Any failure before or after domain flush rolls back the entire PostgreSQL transaction atomically — zero split/partial domain commits occur.
- **Durable Failure & Idempotent Reconciliation**: If domain execution or post-domain workflow persistence fails, the shared transaction rolls back completely and a short isolated transaction records `domain_action_status = 'failed_retryable'`, increments `domain_action_attempt_count`, and stores a secret-free `domain_action_last_error` (`workflow_instance.domain_action_failed` audit event) while keeping `workflow_instances.status = 'in_progress'` and the task open (`pending`/`escalated`).
- **Recovery Procedure (`POST /api/v1/comms-workflows/workflows/instances/{id}/reconcile-domain-action`)**:
  1. Inspect `domain_action_last_error` on the open instance (e.g., unverified exam marks or transient lock conflict).
  2. Resolve the domain prerequisite in the owning module if needed, then trigger **Retry / Reconcile Domain Action** (or call `/reconcile-domain-action` with CSRF + `workflow.task.act`).
  3. If the authoritative domain entity is still pending, it executes cleanly inside a shared transaction (`domain_action_status = 'succeeded'`). If the entity was already finalized in the exact matching outcome (e.g., approved directly in the domain module) and actor permissions + maker-checker hold, it reconciles without re-executing non-idempotent side effects (`domain_action_status = 'reconciled'`). If finalized in a conflicting state (e.g., already rejected), it fails closed with `409 WF_DOMAIN_ENTITY_CONFLICT`.

---

## 5. Analytics Scope Rules, Unavailable Metrics & Definitions (12 Categories)

All analytics endpoints compute live SQL aggregates bounded by `window_days` (`1..365`, default `90`) and intersect `analytics.department.view` with each category's authoritative domain report permission (`_authorized_depts_for_domain_perm`) so department-scoped callers never aggregate institution-wide or sibling-department data:
- **Admissions (`open_cycles`)**: Filtered strictly via active `admission_cycle_programs` → `programs.department_id`.
- **Finance (`verified_payments`, `collected_total`)**: Under `department` scope, `verified_payments` counts distinct verified payments attributed via active `fee_payment_allocations` (or unallocated `target_invoice_id`) → `fee_invoices` → `programs.department_id`, `allocated_collected_total` sums those allocated invoice amounts, and `collected_total` is returned as `None` (unavailable/N/A) because unallocated advance payments cannot be unambiguously attributed to a single department.
- **Placement (`open_opportunities`) & Announcements (`published_count`, `total_reads`)**: Exclude campus/institution-wide (`department_id IS NULL` / `audience_scope = 'institution'`) rows under `department` scope so department metrics never mix institution-wide aggregates.
- **Restricted Categories**: Missing domain report permissions return `available: false` with an explicit `unavailable_reason` rather than fabricated zeros.

| Category | Required Domain Gate | Core Formula / Definition |
| :--- | :--- | :--- |
| `admissions` | `admissions.application.view` or `admissions.cycle.view` | Open cycles + applications in window (`submitted`, `under_review`, `approved`, `rejected`), filtered by department via `programs`. |
| `sis` | `sis.student.view` | Distinct enrolled (`students.status = 'enrolled'`) & graduated students via primary `StudentAcademicAssociation`. |
| `attendance` | `attendance.report.view` | Sessions & `(present + late) * 100.0 / total marked records` in window (NULL when zero records). |
| `examinations` | `exams.reports.view` | Published `examination_results` count & pass percentage in window. |
| `finance` | `finance.report.view` | Non-cancelled active `fee_invoices` billed/outstanding + `verified` `fee_payments` total in window. |
| `hr` | `hr.report.view` | Active employees (`employees.employment_status = 'active'`) & teaching-eligible faculty (`faculty_profiles.is_eligible_for_teaching`). |
| `facilities` | `facilities.report.view` | Total/operational rooms + open maintenance & `blocks_scheduling` request counts. |
| `placement` | `placement.report.view` | Open `placement_opportunities`, applications in window, and `verified_placed` outcomes. |
| `student_services` | `student_service.report.view` | Service tickets in window, open backlog, and resolved/closed count. |
| `research` | `research.report.view` | Total & `approved`/`active` projects, active awarded funding total, and verified outputs. |
| `announcements` | Authorized analytics scope | Published announcements, total reads, and recorded acknowledgements. |
| `workflows` | Authorized analytics scope | Pending/escalated tasks and average turnaround hours (`completed_at - created_at`). |

---

## 6. REST API Endpoints (`/api/v1/comms-workflows`)

- **Context**: `GET /context-options`
- **Announcements**: `GET /announcements`, `GET /announcements/{id}`, `POST /announcements`, `PATCH /announcements/{id}`, `POST /announcements/{id}/submit`, `POST /announcements/{id}/decide`, `POST /announcements/{id}/publish`, `POST /announcements/{id}/archive`, `POST /announcements/{id}/acknowledge`
- **Notifications & Preferences**: `GET /notifications`, `POST /notifications/{id}/read`, `POST /notifications/read-all`, `GET /notifications/preferences`, `PUT /notifications/preferences`, `POST /notifications/dispatch`
- **Workflows & Audit**: `GET/POST /workflows/definitions`, `POST /workflows/definitions/{id}/activate`, `POST /workflows/definitions/{id}/deprecate`, `GET/POST /workflows/instances`, `POST /workflows/instances/{id}/resubmit`, `POST /workflows/instances/{id}/cancel`, `POST /workflows/instances/{id}/reconcile-domain-action`, `GET /workflows/tasks`, `POST /workflows/tasks/{id}/act`, `POST /workflows/tasks/{id}/escalate` (requires `workflow.task.manage`), `GET /audit-events`
- **Analytics**: `GET /analytics/dashboard?department_id=&window_days=`

---

## 7. Deliberately Deferred Scope

- External email (SMTP), SMS, and mobile push provider connectors (interfaces dispatch strictly to internal in-app inbox first).
- Scheduled background cron workers for automatic `scheduled` announcement promotion or SLA auto-escalation (models/columns exist for future scheduler integration).
- CSV/PDF analytics export jobs and arbitrary user-authored workflow scripting/expression engines.
