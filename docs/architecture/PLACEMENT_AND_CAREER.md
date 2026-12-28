# CampusOS — Placement & Career Management Foundation (`CAMPUSOS-019` + `019R` + `019S`)

## 1. Domain Model & Separation of Concerns

Placement & Career Management models university-coordinated hiring workflows on top of existing Student Information (`students`, `student_academic_associations`), Academic (`academic_years`, `programs`, `departments`), Examinations (`examination_results`), and institutional RBAC foundations, with strict tenant isolation (`tenant_id`, composite foreign keys, and `ENABLE` + `FORCE ROW LEVEL SECURITY`).

| Entity | Table | Purpose & Key Invariants |
| :--- | :--- | :--- |
| **Placement Counter** | `placement_counters` | Per-tenant, per-year monotonic sequence allocator (`EMPR`, `OPP`, `DRV`, `PLC`, `OFR`, `OUT`) via `INSERT ... ON CONFLICT DO UPDATE ... RETURNING last_seq`. |
| **Employer** | `placement_employers` | External recruiting company (`active \| inactive \| suspended \| archived`). DB trigger `campusos_enforce_placement_employer_rules` normalizes `normalized_name` via `regexp_replace(lower(btrim(name)), '[[:space:]]+', ' ', 'g')` and guards key immutability; partial unique index prevents duplicate non-archived active names per tenant. |
| **Employer Contact** | `placement_employer_contacts` | Recruiter contact email/phone attached via composite FK `(tenant_id, employer_id)`. PII restricted to `placement.employer.contact.view` (omitted from student and unprivileged views). |
| **Opportunity** | `placement_opportunities` | Job/internship posting (`full_time \| internship \| trainee`) with lifecycle (`draft -> open -> paused -> closed -> archived`), optional program/department eligibility filters, `vacancy_count`, `criteria_version` auto-incremented by DB trigger on eligibility-rule changes, and composite FKs to `academic_years`, `programs`, and `departments`. |
| **Placement Drive & Links** | `placement_drives`, `placement_drive_opportunities` | Multi-role campus recruitment drive (`draft -> scheduled -> open -> in_progress -> completed -> closed \| archived`) with explicit `[application_open_at, application_close_at]` window and tenant-safe employer matching enforced by DB triggers. |
| **Application** | `placement_applications` | Student application (`draft -> submitted -> shortlisted \| ineligible \| rejected -> selected -> offered -> placed`, plus `withdrawn`). Captures immutable `evaluated_criteria_version`, `evaluated_criteria_json` (including `preliminary_eligibility_status`), and `eligibility_reasons_json`; new rows start fail-closed in `requires_review` (or `ineligible` on failed structural rules) with zero pre-set verifier metadata and require audited manual staff verification (`eligible`) before shortlisting, selection, offers, or placement outcomes. |
| **Application History** | `placement_application_status_history` | Append-only lifecycle transition log with `xid8` `created_txid := pg_current_xact_id()` and deferred constraint trigger `campusos_verify_placement_app_history` guaranteeing same-transaction history pairing on status changes. |
| **Interview Stages & Schedules** | `placement_interview_stages`, `placement_interviews` | Configurable per-opportunity stages and per-application interviews (`scheduled -> completed \| cancelled \| no_show`, outcomes `pending \| passed \| failed \| on_hold`). `staff_notes` redacted from student endpoints and responses. |
| **Offer** | `placement_offers` | Employer offer (`issued -> accepted \| declined \| withdrawn \| expired`). DB trigger `campusos_enforce_placement_offer_rules` locks `placement_opportunities ... FOR UPDATE` and counts `accepted` offers to reject oversubscription (`PLACEMENT_VACANCY_LIMIT_REACHED`) under concurrency. |
| **Verified Outcome** | `placement_outcomes` | Final verified placement record (`verified_placed`) derived from a `student_accepted` offer; non-destructive updates require non-empty `correction_reason` and trigger deferred audit pairing (`campusos_verify_placement_outcome_audit`). |
| **Placement Audit Log** | `placement_audit_events` | Append-only governance log (`SELECT, INSERT` only for `campusos_app`) protected by `trg_prevent_placement_audit_mutation`, with `xid8` `created_txid`. |

---

## 2. Server-Side Eligibility & Authoritative Academic Metrics (`CAMPUSOS-019R`)

Eligibility evaluation executes strictly server-side (`app/modules/placement/eligibility.py` and `helpers.py`) using verified institutional records:

- **Authoritative Institutional Sources**:
  - Student standing (`students.status == 'enrolled'`) and primary academic program/department/cohort (`student_academic_associations` with `academic_status == 'active'`) **are** authoritative and deterministically pass or reject (`ineligible`) structural eligibility checks (student status, department, program, cohort).
  - Published and approved `examination_results` (`is_published = true AND approval_status = 'approved'`) provide read-only `published_exam_count` context only.
- **Why Cumulative CGPA, Cumulative Percentage & Active Backlogs Require Manual Review (`requires_review`)**:
  - **Cumulative CGPA (`min_cgpa`)**: Neither `students`, `student_academic_associations`, nor `examination_results` stores a centralized cumulative CGPA ledger. Missing CGPA evaluates to `unknown_requires_review` → overall `requires_review`.
  - **Cumulative Percentage (`min_percentage_score`)**: `examination_results` holds per-examination outcomes across heterogeneous courses, credit weights, assessment types, and retakes—**not** a credit-weighted institutional cumulative percentage. CampusOS refuses to present an unweighted arithmetic mean of arbitrary exam rows as a cumulative percentage, so `authoritative_cumulative_percentage` remains `None` (`unknown_requires_review` → `requires_review`) unless an authoritative transcript aggregate source is provided.
  - **Active Backlogs (`max_active_backlogs`)**: `examination_results` logs individual exam attempts rather than resolved course-level backlog status. A historical `"fail"` row followed by a passing retake, or an `"absent"` / `"incomplete"` record (e.g., excused medical deferral), must **not** be automatically treated as an unresolved active backlog. Because no authoritative active-backlog ledger exists yet, `authoritative_active_backlogs` remains `None` (`unknown_requires_review` → `requires_review`).
- **No Auto-Rejection on Missing Metrics & Criteria Snapshots**: Unavailable metrics never cause `ineligible` rejection; instead, students with valid standing can submit (`requires_review`) while `evaluated_criteria_version`, `evaluated_criteria_json` (including `metric_sources`), and `eligibility_reasons_json` remain preserved against later criteria edits. Staff must verify via `POST /applications/{id}/verify-eligibility` before progression.

---

## 3. RBAC Permissions, Scope & Privacy Boundaries

| Role | Granted `placement.*` Permissions | Restrictions & Scope |
| :--- | :--- | :--- |
| **University Admin (`UNIVERSITY_ADMIN`)** | All 16 permissions (`employer`, `employer.contact.view`, `opportunity`, `drive`, `eligibility.evaluate`, `application`, `interview`, `offer`, `outcome`, `report`, excluding student self-apply overrides unless also a student) | Full institution-wide placement oversight. |
| **Placement Staff (`PLACEMENT_STAFF`)** | Employer, Contact PII, Opportunity, Drive, Eligibility, Application, Interview, Offer, Outcome, Report permissions (plus read-only `sis.student.view`, `academics.program.view`, `academics.year.view`, `access.department.view`) | Institution-wide placement execution without edit access to SIS, Academics, HR, or Finance writes. |
| **Registrar (`REGISTRAR`)** | `employer.view`, `opportunity.view`, `drive.view`, `application.view`, `outcome.verify`, `report.view` | Published catalog visibility (excludes `draft`, `cancelled`, `archived`); institution-wide applications & outcomes oversight; no recruiter PII (`employer.contact.view`), no staff review notes, and no operational posting edits. |
| **Department Head (`DEPARTMENT_HEAD`)** | `employer.view`, `opportunity.view`, `drive.view`, `eligibility.evaluate`, `application.view`, `report.view` | Strict `DEPARTMENT` scope in SQL (`evaluator.py` + `helpers.py`): sees only department-targeted or explicitly `institution_wide` non-draft/non-cancelled/non-archived opportunities & drives (`scope_classification`), department-only applications/interviews/offers/outcomes, and department-filtered summary counts (excluding other-department employers/opps/drives). Denied recruiter contacts and internal staff notes. |
| **Faculty (`FACULTY`)** | `opportunity.view`, `drive.view` | Published catalog visibility (`open \| closed \| filled` opps; `scheduled \| open \| in_progress \| completed \| closed` drives); never sees `draft`, `cancelled`, `archived`, applications, interviews, offers, outcomes, reports, or recruiter contacts (`403`/`404`). |
| **Student (`STUDENT`)** | `placement.self.view`, `placement.self.apply` | Strict `SELF` scope: inspect open opportunities/drives, evaluate own eligibility, manage own applications/interviews (redacting `staff_notes` and `staff_review_notes`), and accept/decline own offers. Never sees recruiter contacts or other students' data (`403`). |
| **HR Staff, Finance Staff, Maintenance Staff, Admissions Staff** | None | Denied (`403`) across all `/api/v1/placement/*` routes. |

---

## 4. Concurrency Lock Ordering & Database Security

- **Canonical Lock DAG** (preventing AB-BA deadlocks across triggers and services):
  `pg_advisory_xact_lock(0x504C4341, hash(tenant, student, opportunity, drive)) -> placement_opportunities (FOR UPDATE) -> placement_drives -> placement_applications (FOR UPDATE) -> placement_offers (FOR UPDATE) -> placement_outcomes`
- **Advisory Lock Serialization**: Simultaneous duplicate submissions for `(tenant_id, student_id, opportunity_id[, drive_id])` serialize on the deterministic transaction-local advisory lock alongside partial unique indexes (`uq_plc_apps_no_drive_active`, `uq_plc_apps_with_drive_active`), yielding `201 Created` for one caller and `409 PLACEMENT_DUPLICATE_APPLICATION` cleanly for the other.
- **Offer Vacancy Guard**: `campusos_enforce_placement_offer_rules` locks the parent `placement_opportunities` row `FOR UPDATE` and counts committed `accepted` offers in real time rather than storing a mutable counter column.
- **Catalog Visibility, Detail & Nested Builder Consistency (`service.py`, `workflow_service.py`)**: All listing endpoints, direct UUID detail endpoints (`/employers/{id}`, `/opportunities/{id}`, `/drives/{id}`, `/opportunities/{id}/stages`, `/me/eligibility`, `/eligibility/evaluate`), and nested `DriveItem.opportunities` builders reuse identical SQL predicates (`opportunity_visibility_conditions`, `drive_visibility_conditions`). Non-operational users cannot bypass visibility by requesting draft/cancelled/archived or out-of-department UUIDs directly.
- **Database Hardening (`20261227_0025` + `20261227_0026_placement_hardening` + `20261227_0027_placement_verification_provenance`)**:
  - All 13 `placement_*` tables enforce `ENABLE` + `FORCE ROW LEVEL SECURITY` scoped by `app.current_tenant_id`; `campusos_app` has `NOBYPASSRLS`, zero `DELETE`/`TRUNCATE` grants, and `SELECT, INSERT`-only privileges on `placement_application_status_history` and `placement_audit_events`.
  - Forward migration `20261227_0026` hardens `campusos_enforce_placement_offer_rules()` (requiring `eligibility_status = 'eligible'` on offers) and installs deferred `trg_verify_placement_app_eligibility_audit`.
  - Forward migration `20261227_0027` replaces `campusos_enforce_placement_application_rules()` and `campusos_verify_placement_app_eligibility_audit()` so PostgreSQL independently enforces:
    1. **Fail-closed initial insertion**: `INSERT` rejects `eligibility_status = 'eligible'` (`PLACEMENT_UNVERIFIED_INITIAL_ELIGIBILITY`) and rejects pre-set verifier user, timestamp, or notes (`PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_REQUIRED`). Applications requiring staff confirmation always start in `requires_review` (`ineligible` only when structural rules fail, draft-only).
    2. **Immutable verification provenance**: When `eligibility_status` is unchanged, `eligibility_verified_by_user_id`, `eligibility_verified_at`, and `eligibility_verification_notes` are strictly immutable (`PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_IMMUTABLE`). Legitimate subsequent eligibility transitions require valid verifier metadata, block student self-verification (`students FOR SHARE`), and lock the verifier's active non-expired membership row (`institutional_memberships ... FOR SHARE` in lock order `placement_applications -> students -> institutional_memberships`).
    3. **Complete deferred audit snapshot pairing**: `DEFERRABLE INITIALLY DEFERRED` `trg_verify_placement_app_eligibility_audit` verifies a same-transaction (`created_txid = pg_current_xact_id()`) `placement_audit_events` row (`action = 'application_eligibility_verified'`) matching tenant, entity, actor (`NEW.eligibility_verified_by_user_id`), exact `reason = NEW.eligibility_verification_notes`, `previous_value_json` (`eligibility_status = OLD.eligibility_status`, `status = OLD.status`), and `new_value_json` (`eligibility_status = NEW.eligibility_status`, `status = NEW.status`, including same-tx `rejected` transition when marked `ineligible`).

---

## 5. API Endpoints (`/api/v1/placement/*`)

- `GET / POST /placement/employers`, `GET / PATCH /placement/employers/{employer_id}`, `POST /placement/employers/{employer_id}/contacts`, `PATCH /placement/employer-contacts/{contact_id}`
- `GET / POST /placement/opportunities`, `GET / PATCH /placement/opportunities/{opportunity_id}`, `POST /placement/opportunities/{opportunity_id}/transition`, `GET / POST /placement/opportunities/{opportunity_id}/stages`
- `GET / POST /placement/drives`, `GET / PATCH /placement/drives/{drive_id}`, `POST /placement/drives/{drive_id}/transition`
- `GET /placement/me/eligibility`, `GET /placement/eligibility/evaluate`
- `GET / POST /placement/me/applications`, `POST /placement/me/applications/{application_id}/submit`, `POST /placement/me/applications/{application_id}/withdraw`
- `GET /placement/applications`, `GET /placement/applications/{application_id}`, `POST /placement/applications/{application_id}/verify-eligibility`, `POST /placement/applications/{application_id}/review`
- `GET /placement/me/interviews`, `GET / POST /placement/interviews`, `PATCH /placement/interviews/{interview_id}`
- `GET /placement/me/offers`, `POST /placement/me/offers/{offer_id}/respond`, `GET / POST /placement/offers`, `POST /placement/offers/{offer_id}/withdraw`
- `GET /placement/me/outcomes`, `GET /placement/outcomes`, `POST /placement/outcomes/verify`, `PATCH /placement/outcomes/{outcome_id}`
- `GET /placement/reports/summary`, `GET /placement/audit-events`

---

## 6. Explicit Non-Claims & Scope Exclusions (`CAMPUSOS-019` + `019R` + `019S`)

- Centralized CGPA calculation, credit-weighted cumulative percentage transcript computation, authoritative course-level active-backlog tracking, AI resume parsing, employer self-service external login portals, bulk offer-letter PDF generation, alumni referral networks, compensation tax/payroll disbursement, and third-party job-board integrations are **not implemented** in `CAMPUSOS-019` / `019R`.
- Whenever an opportunity or drive configures `min_cgpa`, `min_percentage_score`, or `max_active_backlogs`, CampusOS evaluates those criteria conservatively as `requires_review` rather than claiming automated transcript calculation.
- Verification metrics confirm domain invariants, RLS isolation, concurrency safety, and desktop/mobile accessibility against `campusos_test` only and must not be represented as external production or regulatory compliance certification.
