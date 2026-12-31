# CampusOS — API Architecture & Endpoint Inventory

> **Status**: Architecture Validation (`CAMPUSOS-002`) — Specification only; no endpoints implemented yet.

---

## 1. API Conventions & Standards

### 1.1 Versioning & URL Naming
- **URI Versioning**: All endpoints sit under `/api/v1/<module_resource>` (e.g., `/api/v1/students`, `/api/v1/examinations`). Breaking contract changes require `/api/v2/`; additive optional fields remain inside `/api/v1/`.
- **Naming Rules**: Plural lowercase nouns (`kebab-case` for multi-word resources, e.g., `/api/v1/academics/timetable-versions`), sub-resources for ownership (`/api/v1/students/{student_id}/documents`), and explicit action verbs only for state-machine transitions (`/approve`, `/publish`, `/verify`, `/promote`).
- **OpenAPI Contract**: FastAPI generates OpenAPI 3.1 JSON (`/api/v1/openapi.json` — disabled or auth-gated in production if desired, used in CI to generate TypeScript SDK types for the Next.js frontend).

### 1.2 Request/Response Structure & Validation
- **Validation**: Strict `Pydantic v2` models with `extra="forbid"` on write DTOs to block mass-assignment / privilege tampering.
- **Standard Collection Envelope**:
  ```json
  {
    "items": [...],
    "pagination": {
      "limit": 25,
      "next_cursor": "eyJpZCI6Ii4uLiJ9",
      "total_estimate": 412
    }
  }
  ```
- **Pagination**: Cursor-based (`cursor`, `limit` default 25, max 100) for high-volume ledgers, attendance logs, and audit trails; offset-based (`page`, `page_size`) permitted only for bounded administrative tables.
- **Filtering & Sorting**: Allowlisted query parameters per endpoint (`?status=Active&department_id=...&sort=-created_at`). Unrecognized sort fields return `422 Unprocessable Entity` (never raw SQL interpolation).

### 1.3 Standardized Error Format (RFC 9457 Problem Details)
```json
{
  "type": "https://campusos.in/errors/exam-eligibility-failed",
  "title": "Exam Eligibility Check Failed",
  "status": 422,
  "detail": "Attendance is 68.5%, below required 75.0% threshold.",
  "code": "EXAM_ATTENDANCE_SHORTAGE",
  "correlation_id": "req_01J...",
  "errors": [{ "field": "course_offering_id", "message": "Ineligible without approved override" }]
}
```

---

## 2. Authentication vs. Authorization Flow

CampusOS strictly separates **Authentication** (*who the actor is*) from **Authorization** (*what the actor may do in this tenant and scope*):

1. **Authentication Middleware**:
   - Reads `HttpOnly; Secure; SameSite=Lax` session cookie (or verified OIDC exchange token), validates non-revoked session in store, verifies tenant domain matches `session.tenant_id`, and attaches `AuthContext(user_id, tenant_id, active_roles, mfa_verified, impersonated_by)`.
2. **Authorization Policy Dependency (`require_permission`)**:
   - Every protected route declares `Depends(require_permission("exams", "marks_entry", Action.APPROVE, scope_from=...))`.
   - Policy checks: `RoleAssignment` active + `Scope` contains target resource (`Institution` / `Campus` / `Department` / `Program` / `Course` / `Section` / `Self`) + state-machine precondition.
   - **Fail-Closed**: Endpoints without an explicit permission dependency fail startup tests in CI (unless explicitly marked `@public_endpoint` such as `/auth/login` or `/admissions/public/{cycle_slug}`).

---

## 3. Rate Limiting, Idempotency & Audit Hooks

- **Rate Limiting**: Tiered limits at edge/Redis middleware:
  - Auth endpoints (`/auth/login`, `/auth/mfa/verify`): strict IP + account burst limits (e.g., 10/min).
  - Public admission form submissions & uploads: IP + applicant throttling.
  - Universal Search (`/api/v1/search`): per-user throttle (e.g., 60/min) + query length bounds.
- **Idempotency (`Idempotency-Key` Header)**: Mandatory on payment webhook callbacks, offline receipt creation, applicant-to-student promotion, and exam result publication so retries never double-credit ledgers or create duplicate student IDs.
- **Audit Middleware / Decorator**: Sensitive endpoints emit `AuditLog` inside the **same DB transaction** as the mutation (roles, admissions approval, attendance post-lock edits, marks/results, fee ledger entries, bulk exports, JIT support access).

---

## 4. Initial Endpoint Inventory (Major Modules)

### 4.1 Auth & Sessions (`/api/v1/auth`)
Implemented in `CAMPUSOS-006` (global identity + server-side sessions):

| Method & Path | Purpose | Status & Permissions |
| :--- | :--- | :--- |
| `GET /auth/policy` | Return registration policy, email-verification flag, and OIDC readiness (`oidc_configured`) | **Implemented** · Public |
| `POST /auth/register` | Create global `User` + Argon2id `UserCredential` and start `HttpOnly` session | **Implemented** · Public (policy & IP rate-limited; rejects `role`/`tenant_id` fields) |
| `POST /auth/login` | Verify normalized email + Argon2id password, enforce lockout/rate limit, set `HttpOnly` session + CSRF cookies | **Implemented** · Public (rate-limited; generic `401`) |
| `GET /auth/me` | Return authenticated `User` summary (`tenant_id: null`, `membership_status: "none_assigned"`) | **Implemented** · Authenticated (`HttpOnly` cookie) |
| `POST /auth/logout` | Revoke current session and clear cookies | **Implemented** · Authenticated + `X-CSRF-Token` |
| `POST /auth/logout-all` | Revoke all active sessions for current user | **Implemented** · Authenticated + `X-CSRF-Token` |
| `GET /auth/sessions` | List user's active sessions (safe metadata only, never token hashes) | **Implemented** · Authenticated |
| `DELETE /auth/sessions/{session_id}` | Revoke a specific session owned by the authenticated user | **Implemented** · Authenticated + `X-CSRF-Token` |
| `POST /auth/change-password` | Verify current password, update Argon2id hash, revoke all prior sessions, and rotate current session | **Implemented** · Authenticated + `X-CSRF-Token` |
| `POST /auth/sso/{provider}/callback` | Google Workspace / Microsoft Entra OIDC login callback | **Planned (`CAMPUSOS-007+`)** · Public (state/nonce/PKCE verified) |
| `POST /auth/mfa/verify` | Verify TOTP MFA step for privileged institutional roles | **Planned (`CAMPUSOS-007+`)** · Pending MFA session |

### 4.2 Memberships, Roles, Context & Departments (`CAMPUSOS-007`)
| Method & Path | Purpose | Status & Permissions |
| :--- | :--- | :--- |
| `GET /memberships` | List authenticated user's institutional memberships (RLS `user_id` self-scoped) | **Implemented** · Authenticated |
| `GET /memberships/context` | Return current server-verified active tenant, membership, roles, and effective permissions | **Implemented** · Authenticated |
| `POST /memberships/select-context` | Verify and bind active institutional membership to server session | **Implemented** · Authenticated + `X-CSRF-Token` |
| `POST /memberships/clear-context` | Clear active institutional context from server session | **Implemented** · Authenticated + `X-CSRF-Token` |
| `POST /memberships/invitations/accept` | Accept single-use hashed invitation matching authenticated user's email | **Implemented** · Authenticated + `X-CSRF-Token` |
| `POST /memberships/invitations` | Create tenant-scoped single-use invitation (`INSTITUTION` / `DEPARTMENT` / `COURSE` / `SELF`) | **Implemented** · `membership.invite` + `X-CSRF-Token` |
| `GET /tenants/current/memberships` / `/{id}` | List or inspect institutional memberships in active university | **Implemented** · `membership.view` |
| `POST /tenants/current/memberships/{id}/approve` | Approve or reactivate a non-self membership | **Implemented** · `membership.approve` + `X-CSRF-Token` |
| `POST /tenants/current/memberships/{id}/suspend` / `revoke` | Suspend/revoke membership and immediately clear active session context | **Implemented** · `membership.revoke` + `X-CSRF-Token` |
| `GET /roles` | View canonical 18 roles and baseline permission mappings | **Implemented** · `role.view` |
| `POST /tenants/current/memberships/{id}/roles` / `DELETE /tenants/current/role-assignments/{id}` | Assign or revoke scoped role bindings (blocks self-escalation and scope widening) | **Implemented** · `role.assign` + `X-CSRF-Token` |
| `GET /departments` / `/{id}` / `POST /departments` | Scope-filtered department catalog (`DEPARTMENT` vs `INSTITUTION` enforcement) | **Implemented** · `department.view` / `department.manage` |
| `POST /authz/check` | Evaluate caller's effective permission against a scope target descriptor | **Implemented** · Authenticated |
| `GET /tenants/current/audit-events` | Query append-only tenant authorization audit log | **Implemented** · `audit.view` |
| `GET /tenants/current/settings` / `PUT .../settings/{key}` | Tenant settings scoped by `institution.view` / `institution.manage` + RLS | **Implemented** · `institution.view` / `institution.manage` |
| `GET /platform/tenants` / `GET /platform/audit-events` | Non-tenant platform registry & platform audit log (zero tenant PII) | **Implemented** · `platform_super_admin` (`platform.*`) |
| `POST /admin/support-grants` | Time-bounded JIT support access for platform ops | **Planned (`Future`)** · `university_admin` (`INSTITUTION`) |

### 4.3 Admissions (`/api/v1/admissions`) — Module 1
Staff-operated core foundation implemented in `CAMPUSOS-009` (see [Admissions Foundation](ADMISSIONS_FOUNDATION.md)); public applicant portal, document quarantine uploads, fee confirmation, and SIS student promotion remain planned (`CAMPUSOS-010+`):

| Method & Path | Purpose | Status & Permissions |
| :--- | :--- | :--- |
| `GET /admissions/cycles` / `POST /admissions/cycles` | List or create draft admission cycles (`form_schema`, `programs`) | **Implemented** · `admissions.cycle.view` (`allow_subscope`) / `admissions.cycle.manage` |
| `GET /admissions/cycles/{id}` / `PATCH ...` / `POST .../status` | Inspect, edit mutable cycle fields, or transition `draft → scheduled → open → closed → archived` | **Implemented** · `admissions.cycle.view` / `admissions.cycle.manage` |
| `GET /admissions/applicants` / `POST ...` / `GET/PATCH .../{id}` | PII-safe summary list, normalized creation, detail & update (`409` on duplicate email) | **Implemented** · `admissions.applicant.view` / `admissions.applicant.manage` |
| `GET /admissions/applications` / `POST ...` / `GET/PATCH .../{id}` | Dept-scoped list, draft creation (`ADM-<CODE>-<SEQ>`), detail with history, draft edit | **Implemented** · `admissions.application.view` / `admissions.application.create` |
| `POST /admissions/applications/{id}/submit` / `/withdraw` | Validate required schema answers & submit `draft → submitted`, or withdraw | **Implemented** · `admissions.application.create` (scoped) |
| `POST /admissions/applications/{id}/review` | Move `submitted → under_review` with review notes | **Implemented** · `admissions.application.review` (scoped) |
| `POST /admissions/applications/{id}/decision` | Approve or reject `under_review` application (maker-checker enforced on approval) | **Implemented** · `admissions.application.decide` (scoped) |
| `POST /admissions/applications/{id}/upload-url` / `.../verify-documents` | Request quarantined pre-signed S3 upload URL & verify applicant documents | **Planned (`M1 Phase 2`)** · `admissions.application.*` |
| `POST /admissions/applications/{id}/promote-student` | Idempotently create SIS `Student` + ID after fee confirmation | **Planned (`M2`)** · `registrar` (`INSTITUTION`) |

### 4.4 Student Information System (`/api/v1/students`) — Module 2
| Method & Path | Purpose | Expected Permissions |
| :--- | :--- | :--- |
| `GET /students` | Search/list students (strictly filtered by caller scope) | Staff within scope (`INSTITUTION`..`SECTION`) |
| `GET /students/{id}` / `PATCH /students/{id}` | View or update permitted student profile fields | `registrar` (`E`), `student` (`V` self, limited contact edit), `parent_guardian` (`V` ward) |
| `POST /students/{id}/status-transitions` | Transition lifecycle status (`Leave`, `Withdrawn`, `Graduated`) | `registrar`, `university_admin` (`A`) |
| `GET /students/{id}/documents` | List metadata & generate 60s pre-signed download URLs | Scoped staff / `student` (`SELF`) |

### 4.5 Academic Management (`/api/v1/academics`) — Module 3
Implemented in `CAMPUSOS-008` and concurrency/lifecycle-hardened in `CAMPUSOS-008R` (timetables, offerings, sections, and course registrations remain planned):

| Method & Path | Purpose | Status & Permissions |
| :--- | :--- | :--- |
| `GET /academics/years` | List/search academic years (`status`, `q`, `limit`, `offset`) | **Implemented** · `academic.structure.view` |
| `POST /academics/years` | Create academic year (`draft`) with DB-enforced GiST overlap exclusion (`409` on conflict) | **Implemented** · `academic.year.manage` + `X-CSRF-Token` |
| `PATCH /academics/years/{id}` / `POST .../status` | Update non-archived academic year or transition `draft → active → completed → archived` / `draft → archived` (partial unique `active` index + active-term guard) | **Implemented** · `academic.year.manage` + `X-CSRF-Token` |
| `GET /academics/terms` | List/filter academic terms (`academic_year_id`, `status`, `q`) | **Implemented** · `academic.structure.view` |
| `POST /academics/terms` / `PATCH ...` / `POST .../status` | Manage academic terms bounded inside parent year with DB GiST overlap exclusion & `draft → active` (requires active parent year) → `completed` → `archived` lifecycle | **Implemented** · `academic.term.manage` + `X-CSRF-Token` |
| `GET /academics/programs` | SQL scope-pushed degree programs (`DEPARTMENT` users filtered in SQL; preserves pagination `total`) | **Implemented** · `academic.program.view` |
| `POST /academics/programs` / `PATCH ...` / `POST .../archive` | Create, update (validates source/target dept scope + prevents reducing duration below curriculum), or archive programs | **Implemented** · `academic.program.manage` + `X-CSRF-Token` |
| `GET /academics/courses` | SQL scope-pushed course catalog (`0 < credits <= 40`, `course_type`, search) | **Implemented** · `academic.course.view` |
| `POST /academics/courses` / `PATCH ...` / `POST .../archive` | Create, update, or archive courses (`DELETE` disallowed by DB grants) | **Implemented** · `academic.course.manage` + `X-CSRF-Token` |
| `GET /academics/curricula` | SQL scope-pushed versioned curriculum mappings (`program_id`, `curriculum_version`, `semester_number`) | **Implemented** · `academic.curriculum.view` |
| `POST /academics/curricula` / `PATCH ...` / `DELETE ...` | Map/update/remove courses once per `(program_id, curriculum_version, course_id)` (rejects archived programs/courses) | **Implemented** · `academic.curriculum.manage` + `X-CSRF-Token` |
| `POST /academics/course-registrations` | Student course enrollment / add-drop against prereqs & capacity | **Planned (`M3 Phase 2`)** · `student` (`SELF`), `registrar`, `department_head` |
| `POST /academics/timetables` / `.../publish` | Create draft timetable version, clash check & immutable publish | **Planned (`M3 Phase 2`)** · `department_head`, `registrar` |
| `GET /academics/timetables/my-schedule` | Fast summary endpoint for Desktop widget / mobile view | **Planned (`M3 Phase 2`)** · `student`, `faculty` (`SELF`) |

### 4.6 Attendance (`/api/v1/attendance`) — Module 4
| Method & Path | Purpose | Expected Permissions |
| :--- | :--- | :--- |
| `POST /attendance/sessions/{session_id}/mark` | Mark/update session roster attendance before lock window | `faculty` (assigned to `COURSE`/`SECTION`) |
| `POST /attendance/corrections` | Request post-lock attendance edit with mandatory reason | `faculty` (assigned) |
| `POST /attendance/corrections/{id}/decision` | Approve/reject post-lock edit (maker-checker) | `department_head` (scoped to `DEPARTMENT`) |
| `GET /attendance/students/{id}/summary` | Course-wise and cumulative attendance % | `student` (`SELF`), `parent_guardian` (ward), scoped staff |

### 4.7 Examinations & Results (`/api/v1/examinations`) — Module 5
| Method & Path | Purpose | Expected Permissions |
| :--- | :--- | :--- |
| `POST /examinations/cycles` | Create exam cycle & schedule | `exam_controller` |
| `POST /examinations/cycles/{id}/register` | Register eligible students; snapshot M4 attendance + M6 fees | `student` (`SELF`) / `exam_controller` |
| `POST /examinations/registrations/{id}/override-eligibility` | Audited override of attendance/fee hold with reason | `exam_controller`, `registrar` |
| `GET /examinations/hall-tickets/{reg_id}/download` | Short-lived PDF download for eligible student | `student` (`SELF`), `exam_controller` |
| `POST /examinations/marks/batch` | Enter or verify marks (`Draft` → `Verified`) | `faculty` (assigned course), reviewer (`exam_controller`) |
| `POST /examinations/cycles/{id}/publish-results` | Formal moderation sign-off & atomic result publication | `exam_controller` (+ optional `registrar` co-sign) |

### 4.8 Finance & Fees (`/api/v1/finance`) — Module 6
| Method & Path | Purpose | Expected Permissions |
| :--- | :--- | :--- |
| `CRUD /finance/fee-structures` | Configure program/batch fee templates | `finance_staff` |
| `GET /finance/accounts/{student_id}` | View append-only fee ledger entries & net balance | `finance_staff`, `student` (`SELF`), `parent_guardian` (ward) |
| `POST /finance/payments/initiate` | Create gateway payment intent with `Idempotency-Key` | `student` (`SELF`), `parent_guardian`, `finance_staff` |
| `POST /finance/webhooks/{gateway}` | Receive HMAC-signed gateway confirmation (idempotent) | Signed Gateway Webhook (no user cookie) |
| `POST /finance/ledger/adjustments` | Post waiver/reversal note (maker-checker above threshold) | `finance_staff` (`C`) → Senior Finance/`university_admin` (`A`) |
| `GET /finance/exports/accounting` | Generate audited TallyPrime/Zoho journal export | `finance_staff` |

### 4.9 Phase 2/3 & Cross-Cutting Reservations
- `/api/v1/hr/*` (`CAMPUSOS-017` + `017R` Faculty & HR Management foundation implemented)
- `/api/v1/facilities/*` (`CAMPUSOS-018` + `018R` Campus Facilities Management foundation implemented; library/hostel/transport in future milestones)
- `/api/v1/placement/*` (`CAMPUSOS-019` Placement & Career Management foundation implemented; see [Placement & Career Architecture](PLACEMENT_AND_CAREER.md))
- `/api/v1/student-services/*` (`CAMPUSOS-020`..`020U` Student Services & Support foundation implemented; see [Student Services & Support Architecture](STUDENT_SERVICES_AND_SUPPORT.md))
- `/api/v1/research/*` (`CAMPUSOS-021` Research & Institutional Development foundation implemented covering projects, teams, proposals/versions/reviews, funding awards/allocations, milestones, outputs/publications verification, reports, and audit trail; see [Research & Institutional Development Architecture](RESEARCH_AND_INSTITUTIONAL_DEVELOPMENT.md))
- `/api/v1/comms-workflows/*` (`CAMPUSOS-022` + `022R` Communication, Workflows & Analytics foundation covering announcements/audiences/receipts, notification inbox/preferences, versioned maker-checker workflows, shared-TX external domain orchestration + `/workflows/instances/{id}/reconcile-domain-action`, `xid8` audit trail, and SQL-scoped analytics; see [Communication, Workflows & Analytics Architecture](COMMUNICATION_AND_WORKFLOWS.md))
- `/api/v1/search` (Universal Search across permitted apps & records)
