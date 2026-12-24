# CampusOS — Admissions Domain Foundation (`CAMPUSOS-009`)

> **Status**: Implemented & Verified in `CAMPUSOS-009` + hardened in `CAMPUSOS-009R` (PostgreSQL 16 + FastAPI + SQLAlchemy 2.0 + Alembic `20261224_0007`)
>
> **Scope**: Staff-operated institutional Admissions foundation (`AdmissionCycle`, `AdmissionCycleProgram`, `Applicant`, `Application`, `ApplicationStatusHistory`).

---

## 1. Domain Design & Lifecycle Architecture

The Admissions domain anchors the institutional intake workflow before downstream document verification, fee payment, and idempotent SIS student promotion:

```mermaid
erDiagram
    TENANT ||--o{ ADMISSION_CYCLE : owns
    ACADEMIC_YEAR ||--o{ ADMISSION_CYCLE : optionally_groups
    ADMISSION_CYCLE ||--o{ ADMISSION_CYCLE_PROGRAM : enables
    PROGRAM ||--o{ ADMISSION_CYCLE_PROGRAM : offered_in
    TENANT ||--o{ APPLICANT : maintains
    ADMISSION_CYCLE_PROGRAM ||--o{ APPLICATION : validates_eligibility
    APPLICANT ||--o{ APPLICATION : submits_via_staff
    APPLICATION ||--o{ APPLICATION_STATUS_HISTORY : logs_append_only
```

### 1.1 Admission Cycle Lifecycle
```mermaid
stateDiagram-v2
    [*] --> draft
    draft --> scheduled : at least 1 active program
    draft --> open : >= 1 active program and open_date <= today <= close_date
    draft --> archived
    scheduled --> open : open_date <= today <= close_date
    scheduled --> closed
    scheduled --> archived
    open --> closed
    closed --> archived
    archived --> [*]
```
- **Guardrails & Inclusive Application-Window Policy (`CAMPUSOS-009R`)**:
  - `draft` allows editing dates, optional `academic_year_id`, `form_schema`, and supported `programs`.
  - **Inclusive Date Boundaries**: Both `application_open_date` and `application_close_date` are inclusive (`application_open_date <= today <= application_close_date`), evaluated using the server's institutional calendar date (`date.today()`, without arbitrary UTC-offset shifts on `DATE` columns; multi-timezone overrides remain deferred until explicitly configured).
  - **Blocked Outside Window**: Before `application_open_date` (`409 APPLICATION_WINDOW_NOT_OPEN`) and after `application_close_date` (`409 APPLICATION_WINDOW_CLOSED`), transitioning a cycle to `open`, creating new applications (`POST /applications` — without consuming `application_seq`), editing drafts (`PATCH /applications/{id}`), and submitting drafts (`POST /applications/{id}/submit`) are all rejected consistently via shared window validation under a `FOR UPDATE` cycle row lock.
  - **Open / Finalized Locks**: `open` locks `academic_year_id` and `form_schema`, prohibits moving window dates outside `today`, and blocks removing programs that already have applications. `closed` and `archived` cycles are read-only (`409 ADMISSION_CYCLE_IMMUTABLE`).
  - Transitioning to `scheduled` or `open` requires at least one active `AdmissionCycleProgram` referencing an `active` `Program`.

### 1.2 Application Lifecycle
```mermaid
stateDiagram-v2
    [*] --> draft
    draft --> submitted : cycle open, open_date <= today <= close_date, required schema fields valid
    draft --> withdrawn
    submitted --> under_review
    submitted --> withdrawn
    under_review --> approved : maker-checker actor != creator/submitter
    under_review --> rejected : non-empty rejection notes required
    under_review --> withdrawn
    approved --> withdrawn : withdrawal reason required
    rejected --> [*]
    withdrawn --> [*]
```

---

## 2. Database Tables, Constraints, RLS & Grants

Implemented in [20261224_0007_admissions_foundation.py](../../backend/alembic/versions/20261224_0007_admissions_foundation.py) and [models.py](../../backend/app/modules/admissions/models.py):

| Table | Key Constraints & Composite FKs | `campusos_app` Grants |
| :--- | :--- | :--- |
| `admission_cycles` | PK `id`; UQ `(tenant_id, id)`, UQ `(tenant_id, code)`; FK `(tenant_id, academic_year_id) -> academic_years(tenant_id, id)`; `start_date < end_date`, `application_open_date <= application_close_date`, window within `[start_date, end_date]`, `application_seq >= 0`. | `SELECT, INSERT, UPDATE` *(no `DELETE`)* |
| `admission_cycle_programs` | PK `id`; UQ `(tenant_id, cycle_id, program_id)`; composite FKs to `admission_cycles` and `programs`; `intake_capacity IS NULL OR intake_capacity > 0`. | `SELECT, INSERT, UPDATE, DELETE` *(FK `RESTRICT` blocks delete once applications exist)* |
| `applicants` | PK `id`; UQ `(tenant_id, id)`, UQ `(tenant_id, normalized_email)`; `country_code IS NULL OR char_length(country_code) = 2`; `status IN ('active', 'inactive', 'archived')`. | `SELECT, INSERT, UPDATE` *(no `DELETE`)* |
| `applications` | PK `id`; UQ `(tenant_id, id)`, UQ `(tenant_id, application_number)`, UQ `(tenant_id, cycle_id, applicant_id, program_id)`; composite FKs to `admission_cycles`, `applicants`, `programs`, and `(tenant_id, cycle_id, program_id) -> admission_cycle_programs`. | `SELECT, INSERT, UPDATE` *(never hard-deleted)* |
| `application_status_history` | PK `id`; composite FK `(tenant_id, application_id) -> applications(tenant_id, id)`; append-only status provenance. | `SELECT, INSERT` *(append-only)* |

Every table has `ENABLE ROW LEVEL SECURITY`, `FORCE ROW LEVEL SECURITY`, `PERMISSIVE` role gate (`current_user = 'campusos_app'`), and `RESTRICTIVE` tenant isolation (`tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid`).

### 2.1 Concurrency & Deduplication
- **Application Reference Number (`application_number`)**: Generated transactionally via `UPDATE admission_cycles SET application_seq = application_seq + 1 WHERE tenant_id = :tid AND id = :cid AND status = 'open' RETURNING application_seq` (`ADM-<CODE>-<000001>`), eliminating sequence race conditions under concurrent requests while remaining backed by `UQ (tenant_id, application_number)`. Window/eligibility/form checks execute under a row lock (`FOR UPDATE`) before incrementing `application_seq`, and PostgreSQL transactions roll back `application_seq` cleanly on any failure.
- **Duplicate Applications**: `uq_applications_cycle_applicant_program` enforces at most one application per `(tenant_id, cycle_id, applicant_id, program_id)` and maps SQLSTATE `23505` to HTTP `409 DUPLICATE_APPLICATION`.
- **Applicant Email Deduplication Limitation (Documented Follow-Up)**: `uq_applicants_tenant_email` enforces one `Applicant` row per `(tenant_id, normalized_email)` (`strip().lower()`, returning `409 APPLICANT_EMAIL_EXISTS`). Normalized email is an administrative deduplication key only and **never** proves verified identity or grants authentication/authorization privileges. Because siblings or household members may share a family or guardian email address in real university admissions, future milestones may introduce configurable institution-level duplicate detection or multi-attribute matching (e.g., full name + date of birth + phone/email) rather than permanent email-only uniqueness.

---

## 3. Permissions & Access Control Matrix

| Permission | Scope | `university_admin` | `registrar` | `department_head` | Other Roles |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `admissions.cycle.view` | Institution *(read)* / Dept read | Yes | Yes | Yes | Denied |
| `admissions.cycle.manage` | Institution | Yes | Yes | Denied | Denied |
| `admissions.applicant.view` | Institution | Yes | Yes | Denied | Denied |
| `admissions.applicant.manage` | Institution | Yes | Yes | Denied | Denied |
| `admissions.application.view` | Institution / Department | Yes | Yes | Own Dept Only | Denied |
| `admissions.application.create` | Institution / Department | Yes | Yes | Denied | Denied |
| `admissions.application.review` | Institution / Department | Yes | Yes | Own Dept Only | Denied |
| `admissions.application.decide` | Institution / Department | Yes | Yes | Own Dept Only | Denied |

- **Maker-Checker Enforcement**: `POST /api/v1/admissions/applications/{application_id}/decision` with `"decision": "approved"` rejects requests where `actor_user_id` equals `created_by_user_id` or `submitted_by_user_id` (`403 MAKER_CHECKER_VIOLATION` + audited `admissions.application.approve_self_denied` event).

---

## 4. API Endpoints (`/api/v1/admissions`)

| Method & Path | Purpose | Permission & Security |
| :--- | :--- | :--- |
| `GET /admissions/cycles` | List admission cycles (`status`, `academic_year_id`, `q`, `limit`, `offset`) | `admissions.cycle.view` (`allow_subscope`) |
| `POST /admissions/cycles` | Create `draft` admission cycle with validated `form_schema` & active `programs` | `admissions.cycle.manage` + CSRF |
| `GET /admissions/cycles/{cycle_id}` | Get full cycle detail, supported programs, and form schema | `admissions.cycle.view` (`allow_subscope`) |
| `PATCH /admissions/cycles/{cycle_id}` | Update mutable fields (`closed`/`archived` immutable; `open` locks schema & year) | `admissions.cycle.manage` + CSRF |
| `POST /admissions/cycles/{cycle_id}/status` | Transition cycle lifecycle (`draft → scheduled → open → closed → archived`) | `admissions.cycle.manage` + CSRF |
| `GET /admissions/applicants` | List applicants using summary projection (omits phone, DOB, address, guardian PII) | `admissions.applicant.view` |
| `POST /admissions/applicants` | Create normalized applicant record (`409` on duplicate email in tenant) | `admissions.applicant.manage` + CSRF |
| `GET /admissions/applicants/{applicant_id}` | Get full applicant profile | `admissions.applicant.view` |
| `PATCH /admissions/applicants/{applicant_id}` | Update non-archived applicant fields (audit logs field names only, not raw PII) | `admissions.applicant.manage` + CSRF |
| `GET /admissions/applications` | SQL scope-pushed application summary list (`cycle_id`, `program_id`, `applicant_id`, `status`, `q`) | `admissions.application.view` (`allow_subscope`) |
| `POST /admissions/applications` | Create `draft` application for an `open` cycle + active supported program | `admissions.application.create` + CSRF |
| `GET /admissions/applications/{application_id}` | Get full application detail, validated `submitted_data`, and `status_history` | `admissions.application.view` + dept scope |
| `PATCH /admissions/applications/{application_id}` | Update `submitted_data` while in `draft` against cycle `form_schema` | `admissions.application.create` + CSRF + dept scope |
| `POST /admissions/applications/{application_id}/submit` | Submit `draft → submitted` (requires all required schema fields + open window) | `admissions.application.create` + CSRF + dept scope |
| `POST /admissions/applications/{application_id}/review` | Transition `submitted → under_review` with review notes | `admissions.application.review` + CSRF + dept scope |
| `POST /admissions/applications/{application_id}/decision` | Approve or reject `under_review` application (maker-checker enforced on approval) | `admissions.application.decide` + CSRF + dept scope |
| `POST /admissions/applications/{application_id}/withdraw` | Withdraw application (`draft`/`submitted`/`under_review`/`approved` → `withdrawn`) | `admissions.application.create` + CSRF + dept scope |

All write DTOs enforce `ConfigDict(extra="forbid")` to reject unexpected server-controlled properties (`tenant_id`, `status`, `application_number`, actor timestamps).

---

## 5. Documented Blueprint Decisions & Deferred Scope

1. **Blueprint Refinements**:
   - `AdmissionCycle.academic_year_id` is nullable (with tenant-safe composite FK when supplied) and `code` is unique per `(tenant_id, code)` rather than `(tenant_id, academic_year_id, code)`, ensuring clean institutional cycle codes (`ADM-<CODE>-<SEQ>`).
   - Application lifecycle in `CAMPUSOS-009` covers staff-managed `draft → submitted → under_review → approved | rejected` (+ `withdrawn`). Post-approval stages (`DocsVerified`, `Offered`, `FeePaid`, `Enrolled`) remain deferred until document quarantine storage (`S3`/antivirus), fee sub-ledger confirmation, and SIS student promotion are built.
2. **Frontend Integration (`CAMPUSOS-010` — Implemented & Verified)**:
   - Typed HTTP + CSRF client ([admissions-client.ts](../../frontend/src/lib/admissions-client.ts)) wired into [AdmissionsApp.tsx](../../frontend/src/apps/AdmissionsApp.tsx) (`Overview`, `Admission Cycles` with guided [FormSchemaBuilder](../../frontend/src/apps/admissions/admissions-helpers.tsx), `Applicants` summary + PII detail view, and `Applications` workflow with confirmation dialogs, maker-checker guard, and status history).
   - Registered in [registry.ts](../../frontend/src/apps/registry.ts) (gated by `admissions.*` permissions), integrated into `DesktopShell`, `Dock` (`effectivePermissions` filtered), `AppLauncher`, `UniversalSearch`, `MobileShell`, and standalone `/workspace/admissions`.
3. **Explicitly Deferred Scope**:
   - Public unauthenticated applicant submission & applicant self-service portal.
   - File upload, quarantined object storage, and malware scanning.
   - Fee payment gateway, merit list / seat matrix / waitlist automation, SIS Student ID promotion, AI pre-screening, and email/SMS notifications.

---

## 6. Testing Strategy

- **Unit & Domain Validation** ([test_admissions_unit.py](../../backend/tests/test_admissions_unit.py)): `FormSchemaDefinition` constraints, `validate_submitted_form_data` draft vs. submit behavior, email/phone/DOB/country normalization, `extra="forbid"` mass-assignment blocking, cycle date window checks, and RBAC permission/scope rules.
- **Live PostgreSQL Integration & Security** ([test_admissions_postgres_security.py](../../backend/tests/test_admissions_postgres_security.py)): Verifies RLS + `FORCE ROW LEVEL SECURITY`, `campusos_app` least-privilege table grants, cross-tenant read/update/header isolation, unscoped fail-closed reads, `SQLSTATE 23503` cross-tenant composite FK rejection, full cycle/applicant/application lifecycle, exact open/close-date boundary enforcement + atomic `application_seq` integrity, PII omission on `GET /applicants`, department-head scoping, maker-checker denial, concurrent application-number generation + `SQLSTATE 23505` duplicate conflict handling, and transactional `AuthzAuditEvent` + `ApplicationStatusHistory` persistence.
- **Frontend Unit & Live Full-Stack E2E** ([admissions-app.test.tsx](../../frontend/tests/unit/admissions-app.test.tsx), [admissions-live.spec.ts](../../frontend/tests/e2e/admissions-live.spec.ts)): Verifies fail-closed `403`/view-only gating, `409` conflict handling, maker-checker button disablement, `401` and multi-institution context-switch state clearing, plus live Playwright desktop + mobile + `axe-core` WCAG 2.1 AA runs against FastAPI + PostgreSQL 16 (`campusos_test` seeded via [seed_admissions_e2e.py](../../backend/scripts/seed_admissions_e2e.py)).
