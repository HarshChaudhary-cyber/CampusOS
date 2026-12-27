# CampusOS — Placement & Career Management Foundation (`CAMPUSOS-019`)

## 1. Domain Model & Separation of Concerns

Placement & Career Management models university-coordinated hiring workflows on top of existing Student Information (`students`, `student_academic_associations`), Academic (`academic_years`, `programs`, `departments`), Examinations (`examination_results`), and institutional RBAC foundations, with strict tenant isolation (`tenant_id`, composite foreign keys, and `ENABLE` + `FORCE ROW LEVEL SECURITY`).

| Entity | Table | Purpose & Key Invariants |
| :--- | :--- | :--- |
| **Placement Counter** | `placement_counters` | Per-tenant, per-year monotonic sequence allocator (`EMPR`, `OPP`, `DRV`, `PLC`, `OFR`, `OUT`) via `INSERT ... ON CONFLICT DO UPDATE ... RETURNING last_seq`. |
| **Employer** | `placement_employers` | External recruiting company (`active \| inactive \| suspended \| archived`). DB trigger `campusos_enforce_placement_employer_rules` normalizes `normalized_name` via `regexp_replace(lower(btrim(name)), '[[:space:]]+', ' ', 'g')` and guards key immutability; partial unique index prevents duplicate non-archived active names per tenant. |
| **Employer Contact** | `placement_employer_contacts` | Recruiter contact email/phone attached via composite FK `(tenant_id, employer_id)`. PII restricted to `placement.employer.contact.view` (omitted from student and unprivileged views). |
| **Opportunity** | `placement_opportunities` | Job/internship posting (`full_time \| internship \| trainee`) with lifecycle (`draft -> open -> paused -> closed -> archived`), optional program/department eligibility filters, `vacancy_count`, `criteria_version` auto-incremented by DB trigger on eligibility-rule changes, and composite FKs to `academic_years`, `programs`, and `departments`. |
| **Placement Drive & Links** | `placement_drives`, `placement_drive_opportunities` | Multi-role campus recruitment drive (`draft -> scheduled -> open -> in_progress -> completed -> closed \| archived`) with explicit `[application_open_at, application_close_at]` window and tenant-safe employer matching enforced by DB triggers. |
| **Application** | `placement_applications` | Student application (`draft -> submitted -> shortlisted \| ineligible \| rejected -> selected -> offered -> placed`, plus `withdrawn`). Captures immutable `evaluated_criteria_version`, `evaluated_criteria_json`, `eligibility_status`, and `eligibility_summary` at submission time; protected by active-application partial unique indexes and open-window + eligibility DB triggers. |
| **Application History** | `placement_application_status_history` | Append-only lifecycle transition log with `xid8` `created_txid := pg_current_xact_id()` and deferred constraint trigger `campusos_verify_placement_app_history` guaranteeing same-transaction history pairing on status changes. |
| **Interview Stages & Schedules** | `placement_interview_stages`, `placement_interviews` | Configurable per-opportunity stages and per-application interviews (`scheduled -> completed \| cancelled \| no_show`, outcomes `pending \| passed \| failed \| on_hold`). `staff_notes` redacted from student endpoints and responses. |
| **Offer** | `placement_offers` | Employer offer (`issued -> accepted \| declined \| withdrawn \| expired`). DB trigger `campusos_enforce_placement_offer_rules` locks `placement_opportunities ... FOR UPDATE` and counts `accepted` offers to reject oversubscription (`PLACEMENT_VACANCY_LIMIT_REACHED`) under concurrency. |
| **Verified Outcome** | `placement_outcomes` | Final verified placement record (`verified_placed`) derived from a `student_accepted` offer; non-destructive updates require non-empty `correction_reason` and trigger deferred audit pairing (`campusos_verify_placement_outcome_audit`). |
| **Placement Audit Log** | `placement_audit_events` | Append-only governance log (`SELECT, INSERT` only for `campusos_app`) protected by `trg_prevent_placement_audit_mutation`, with `xid8` `created_txid`. |

---

## 2. Server-Side Eligibility & Unknown-Metric Handling

Eligibility evaluation executes strictly server-side (`app/modules/placement/eligibility.py` and `helpers.py`) using verified institutional records:

- **Student Record Grounding**: Verified via `students` (`enrolled` or `active`) + primary `student_academic_associations` (`program_id`, `department_id`, `cohort_label`, `academic_status`) + published and approved `examination_results` (`is_published = true AND approval_status = 'approved'`).
- **Explicit Distinction Between Ineligible and Unknown Data**:
  - `students` and `student_academic_associations` do **not** currently store cumulative CGPA or aggregate backlog count columns.
  - Opportunities with `min_cgpa` or `max_backlogs` evaluate unknown institutional metrics as **`requires_review`** (never fabricating CGPA values and never auto-rejecting for missing centralized metrics).
  - Structural mismatches (inactive student status, wrong cohort, disallowed program or department) return **`ineligible`** with human-readable rule reasons (`ineligible` blocks student submission; `requires_review` permits submission and queues manual staff verification via `POST /applications/{id}/verify-eligibility` before shortlisting is permitted).
- **Criteria Version Snapshotting**: Updating eligibility fields on `placement_opportunities` or `placement_drives` increments `criteria_version` in PostgreSQL without altering `evaluated_criteria_version` or `evaluated_criteria_json` already stored on submitted `placement_applications`.

---

## 3. RBAC Permissions, Scope & Privacy Boundaries

| Role | Granted `placement.*` Permissions | Restrictions & Scope |
| :--- | :--- | :--- |
| **University Admin (`UNIVERSITY_ADMIN`)** | All 16 permissions (`employer`, `employer.contact.view`, `opportunity`, `drive`, `eligibility.evaluate`, `application`, `interview`, `offer`, `outcome`, `report`, excluding student self-apply overrides unless also a student) | Full institution-wide placement oversight. |
| **Placement Staff (`PLACEMENT_STAFF`)** | Employer, Contact PII, Opportunity, Drive, Eligibility, Application, Interview, Offer, Outcome, Report permissions (plus read-only `sis.student.view`, `academics.program.view`, `academics.year.view`, `access.department.view`) | Institution-wide placement execution without edit access to SIS, Academics, HR, or Finance writes. |
| **Registrar (`REGISTRAR`)** | `employer.view`, `opportunity.view`, `drive.view`, `eligibility.evaluate`, `application.view`, `report.view` | Institution-wide oversight; no employer PII (`employer.contact.view`) and no operational offer/interview mutations. |
| **Department Head (`DEPARTMENT_HEAD`)** | `employer.view`, `opportunity.view`, `drive.view`, `eligibility.evaluate`, `application.view`, `application.review`, `report.view` | Strict `DEPARTMENT` scope (`department_id` matches HOD's department scope) on applications, eligibility, and reports. |
| **Faculty (`FACULTY`)** | `opportunity.view`, `drive.view` | Read-only catalog visibility; denied student applications, offers, outcomes, and recruiter contacts (`403 FORBIDDEN`). |
| **Student (`STUDENT`)** | `placement.self.view`, `placement.self.apply` | Strict `SELF` scope: inspect open opportunities/drives, evaluate own eligibility, manage own applications/interviews (redacting `staff_notes` and `staff_review_notes`), and accept/decline own offers. Never sees recruiter contacts or other students' data (`403`). |
| **HR Staff, Finance Staff, Maintenance Staff, Admissions Staff** | None | Denied (`403`) across all `/api/v1/placement/*` routes. |

---

## 4. Concurrency Lock Ordering & Database Security

- **Canonical Lock DAG** (preventing AB-BA deadlocks across triggers and services):
  `pg_advisory_xact_lock(0x504C4341, hash(tenant, student, opportunity, drive)) -> placement_opportunities (FOR UPDATE) -> placement_drives -> placement_applications (FOR UPDATE) -> placement_offers (FOR UPDATE) -> placement_outcomes`
- **Advisory Lock Serialization**: Simultaneous duplicate submissions for `(tenant_id, student_id, opportunity_id[, drive_id])` serialize on the deterministic transaction-local advisory lock alongside partial unique indexes (`uq_plc_apps_no_drive_active`, `uq_plc_apps_with_drive_active`), yielding `201 Created` for one caller and `409 PLACEMENT_DUPLICATE_APPLICATION` cleanly for the other.
- **Offer Vacancy Guard**: `campusos_enforce_placement_offer_rules` locks the parent `placement_opportunities` row `FOR UPDATE` and counts committed `accepted` offers in real time rather than storing a mutable counter column.
- **Database Hardening (`20261227_0025_placement_and_career`)**: All 13 `placement_*` tables have `ENABLE` + `FORCE ROW LEVEL SECURITY` scoped by `app.current_tenant_id`; `campusos_app` has `NOBYPASSRLS`, zero `DELETE`/`TRUNCATE` grants on any placement table, and `SELECT, INSERT`-only privileges on `placement_application_status_history` and `placement_audit_events`.

---

## 5. API Endpoints (`/api/v1/placement/*`)

- `GET / POST / PATCH /placement/employers`, `POST /placement/employers/{employer_id}/contacts`, `PATCH /placement/employer-contacts/{contact_id}`
- `GET / POST / PATCH /placement/opportunities`, `POST /placement/opportunities/{opportunity_id}/transition`, `GET / POST /placement/opportunities/{opportunity_id}/stages`
- `GET / POST / PATCH /placement/drives`, `POST /placement/drives/{drive_id}/transition`
- `GET /placement/me/eligibility`, `GET /placement/eligibility/evaluate`
- `GET / POST /placement/me/applications`, `POST /placement/me/applications/{application_id}/submit`, `POST /placement/me/applications/{application_id}/withdraw`
- `GET /placement/applications`, `GET /placement/applications/{application_id}`, `POST /placement/applications/{application_id}/verify-eligibility`, `POST /placement/applications/{application_id}/review`
- `GET /placement/me/interviews`, `GET / POST /placement/interviews`, `PATCH /placement/interviews/{interview_id}`
- `GET /placement/me/offers`, `POST /placement/me/offers/{offer_id}/respond`, `GET / POST /placement/offers`, `POST /placement/offers/{offer_id}/withdraw`
- `GET /placement/me/outcomes`, `GET /placement/outcomes`, `POST /placement/outcomes/verify`, `PATCH /placement/outcomes/{outcome_id}`
- `GET /placement/reports/summary`, `GET /placement/audit-events`

---

## 6. Explicit Non-Claims & Scope Exclusions (`CAMPUSOS-019`)

- Centralized GPA calculation, automated backlog tracking, AI resume parsing, employer self-service external login portals, bulk offer-letter PDF generation, alumni referral networks, compensation tax/payroll disbursement, and third-party job-board integrations are **not implemented** in `CAMPUSOS-019`.
- Verification metrics confirm domain invariants, RLS isolation, concurrency safety, and desktop/mobile accessibility against `campusos_test` only and must not be represented as external production or regulatory compliance certification.
