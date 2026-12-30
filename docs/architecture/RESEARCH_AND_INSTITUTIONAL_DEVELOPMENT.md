# CampusOS — Research & Institutional Development Management Foundation (`CAMPUSOS-021` + `021R`)

## 1. Domain Model & Integration Architecture

Research & Institutional Development provides a tenant-isolated university research administration workflow anchored directly onto existing CampusOS Identity (`users`), Institutional Memberships (`institutional_memberships`), Scoped RBAC (`membership_role_assignments`), Departments (`departments`), Academic Programs & Terms (`programs`, `academic_terms`), HR/Faculty (`employees`, `faculty_profiles`), and the Student Information System (`students`). Every table enforces `tenant_id`, composite tenant-safe foreign keys, and PostgreSQL `ENABLE` + `FORCE ROW LEVEL SECURITY`.

| Entity | Table | Purpose & Key Invariants |
| :--- | :--- | :--- |
| **Sequence Counter** | `research_counters` | Per-tenant, per-year monotonic counters (`RES-<YYYY>-<NNNNNN>`, `PRP-<YYYY>-<NNNNNN>`, `AWD-<YYYY>-<NNNNNN>`, `ROP-<YYYY>-<NNNNNN>`) allocated transactionally via `INSERT ... ON CONFLICT DO UPDATE ... RETURNING last_seq`. |
| **Research Project** | `research_projects` | Core institutional project anchored to `departments`, optional `programs`/`academic_terms`, and a validated tenant PI (`users`, `institutional_memberships`, optional `employees`/`faculty_profiles`). Enforces lifecycle `draft -> submitted -> under_review -> approved -> active -> completed` plus `suspended`, `rejected`, and `cancelled`; confidentiality levels (`public \| internal \| confidential \| restricted`); `internal_notes` stripped from student/non-staff views; and terminal-state protection. |
| **Project Team Member** | `research_team_members` | Tracks project contributors across `faculty`, `employee`, `student`, and `external_collaborator` participant types with identity-partition CHECK constraints, active single-PI partial unique index (`uq_res_team_active_pi`), active user partial unique index (`uq_res_team_active_user`), normalized external email uniqueness (`uq_res_team_active_ext_email`), and DB trigger verification of tenant `institutional_memberships`, `students`, `employees`, and `faculty_profiles`. Deactivation replaces physical deletion. |
| **Research Proposal** | `research_proposals` | Grant/project proposal workflow (`draft -> submitted -> under_review -> approved \| rejected`) with controlled revision (`rejected -> draft` incrementing `version_number` by 1) while never mutating `approved` proposals. Enforces non-negative two-decimal `NUMERIC(14, 2)` `estimated_budget >= requested_funding_amount`, ISO-4217 3-letter `currency`, anti-self-reviewer and anti-self-decision DB CHECK constraints (`submitted_by_user_id <> assigned_reviewer_user_id`, `<> decided_by_user_id`), and strict separation of `applicant_feedback` vs `internal_reviewer_notes`. |
| **Proposal Version Snapshot** | `research_proposal_versions` | Strictly append-only (`SELECT, INSERT` only for `campusos_app` + `BEFORE UPDATE OR DELETE` trigger + `xid8 created_txid`) immutable snapshot created in the same transaction on every proposal submission, verified by deferred trigger `trg_verify_research_proposal_audit_and_history`. |
| **Proposal Review History** | `research_proposal_reviews` | Strictly append-only (`xid8 created_txid`) institutional review event log covering `submitted`, `reviewer_assigned`, `review_started`, `review_noted`, `approved`, `rejected`, and `revised` without losing prior review cycles. |
| **Funding Award** | `research_funding_awards` | Non-ledger institutional grant/award tracking (`awarded_amount > 0`, ISO-4217 `currency`, `internal_seed \| government_grant \| industry_sponsored \| international_grant \| philanthropic \| consultancy \| other`, `draft -> active \| cancelled`, `active -> on_hold \| completed \| cancelled`, unique `normalized_award_ref` per tenant) with optional `finance_cost_center_code` reference back to Finance (never duplicating `fee_invoices` or general ledger tables). |
| **Funding Allocation** | `research_funding_allocations` | Budget-head breakdowns (`equipment`, `consumables`, `travel`, `fellowship_stipend`, `manpower`, `publication_fee`, `overhead`, `other`) referencing `(tenant_id, award_id, currency)` via composite FK. Trigger `campusos_enforce_research_funding_allocation_rules()` takes an exclusive `FOR UPDATE` lock on `research_funding_awards` and rejects any allocation where `SUM(allocated_amount) > awarded_amount` (`RESEARCH_ALLOCATION_EXCEEDS_AWARD`) and enforces `0 <= utilized_amount <= allocated_amount`. |
| **Project Milestone** | `research_milestones` | Deliverable & progress tracking (`pending -> in_progress -> submitted -> completed` or `cancelled`, `submission_state: not_submitted -> submitted -> approved \| revision_requested`). Rejects arbitrary filesystem paths and untrusted URLs (`file://`, drive letters, `../`, `http(s)://`) in `evidence_reference_code` at both Pydantic DTO and PostgreSQL trigger layers (`RESEARCH_INVALID_EVIDENCE_REF`). |
| **Research Output / Publication** | `research_publications` | Research outputs (`journal_article`, `conference_paper`, `book`, `book_chapter`, `patent_reference`, `dataset`, `other`) with normalized DOI uniqueness (`uq_res_pub_tenant_doi`), optional external ID uniqueness, explicit institutional verification workflow (`unverified \| pending_verification -> verified \| needs_revision \| rejected`), and DB trigger + CHECK guarantees that outputs cannot be pre-created as `verified` simply by supplying a DOI (`RESEARCH_PUBLICATION_UNVERIFIED_ON_CREATE`). |
| **Publication Authors** | `research_publication_authors` | Structured author list per output (`author_order`, `is_corresponding`, optional `team_member_id` / `user_id`) enforcing active author-order uniqueness (`uq_res_pub_auth_active_order`). |
| **Project Status History** | `research_project_status_history` | Strictly append-only lifecycle audit log (`xid8 created_txid`) paired on every project `INSERT` or status `UPDATE` via deferred trigger `trg_verify_research_project_audit_and_history`. |
| **Research Audit Trail** | `research_audit_events` | Strictly append-only institutional governance log (`xid8 created_txid`, `SELECT, INSERT` only for `campusos_app`) paired via deferred triggers on projects, team memberships, proposals, awards, allocations, milestones, and publications. |

---

## 2. Confidentiality, Workflow & RBAC Boundaries

### RBAC Permissions & Scopes (`RESEARCH_PERMISSION_CATALOG`)

19 `research.*` permissions govern access across roles without weakening existing institutional RBAC:

| Role | Granted `research.*` Permissions | Scope & Functional Boundaries |
| :--- | :--- | :--- |
| **University Admin (`UNIVERSITY_ADMIN`)** | All 19 `research.*` permissions | Institution-wide access across all departments, confidential/restricted records, funding, reviews, verification, and reports. |
| **Research Coordinator (`RESEARCH_COORDINATOR`)** | All 19 `research.*` permissions + `audit.view` | Institution-wide oversight of research projects, teams, proposal reviews/decisions, awards, milestones, publication verification, and audit events. |
| **Department Head (`DEPARTMENT_HEAD`)** | All 19 `research.*` permissions | Strictly scoped by `DEPARTMENT` (`department_id`): manages projects, teams, proposal reviews, awards, milestones, publications, and breakdowns strictly within assigned department(s). Denied (`403`/`404`) on sibling departments. |
| **Faculty (`FACULTY`)** | `research.project.view`, `.create`, `.update`, `research.team.view`, `research.proposal.view`, `.submit`, `research.funding.view`, `research.milestone.view`, `.submit`, `research.publication.view`, `.manage` | Own/participating-project scope (even if role assignment carries `DEPARTMENT` scope): creates draft projects as PI, submits own draft projects for review, submits/revises own proposals, submits deliverables on participating projects, registers/updates own outputs (`unverified` / `pending_verification`), and views team/funding summaries only for participating projects. Cannot review/approve proposals, create awards, review milestones, verify outputs, or view internal reviewer/coordinator notes. |
| **Student (`STUDENT`)** | `research.project.view`, `research.team.view`, `research.proposal.view`, `research.milestone.view`, `research.publication.view` | Strictly read-only on non-`restricted` projects where student is an active team member and `public` metadata outputs (`is_public_metadata = true` non-rejected). Sees zero funding data, zero institutional reports, zero `internal_notes`, and zero `internal_reviewer_notes`. Cannot write or mutate any Research record (`403`). |
| **Finance Staff (`FINANCE_STAFF`)** | `research.funding.view` | Read-only visibility into research funding awards and allocations to align grant budgets and cost centers. Denied (`403`) on non-funding workflows and funding mutations. |
| **Registrar, HR Staff, Placement Staff, Maintenance Staff, Student Support Staff, Exam Controller** | None | Denied (`403`) across all `/api/v1/research/*` routes. |

### Confidentiality Redaction & SQL Scope Pushdown
- Student/non-staff views strip `research_projects.internal_notes`, `research_proposals.internal_reviewer_notes`, `research_proposal_reviews.internal_reviewer_notes`, and `research_publications.internal_notes` at serialization and query boundaries, and mask confidential review/admin fields cleanly.
- Project lists, proposals, awards, milestones, publications, participant candidates, and summary/report aggregates enforce caller scope (`INSTITUTION`, `DEPARTMENT`, or `SELF`/participating faculty & student membership predicates) directly in SQLAlchemy `WHERE` clauses before counting or fetching.
- Participant candidate lookups for project creation/team assignment avoid leaking unrelated institutional user directories by restricting candidates to authorized `department_id` or institutional staff scopes according to caller permissions.

---

## 3. PostgreSQL Trigger, Concurrency & Audit Provenance Controls (`20261228_0034` – `20261228_0035`)

1. **Tenant RLS & Least-Privilege Grants**:
   - All 13 `research_*` tables enforce `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY` bound to `app.current_tenant_id`.
   - Runtime database role `campusos_app` has `NOBYPASSRLS`, zero `DELETE`/`TRUNCATE` grants on all 13 tables, `SELECT, INSERT, UPDATE` only on mutable tables (`research_counters`, `research_projects`, `research_team_members`, `research_proposals`, `research_funding_awards`, `research_funding_allocations`, `research_milestones`, `research_publications`, `research_publication_authors`), and `SELECT, INSERT` only on append-only ledger tables (`research_project_status_history`, `research_proposal_versions`, `research_proposal_reviews`, `research_audit_events`).
2. **Database-Enforced Authorization (`campusos_has_research_permission`)**:
   - Locks active non-expired `institutional_memberships` (`FOR SHARE`) and matching single-role `membership_role_assignments` (`FOR SHARE OF mra`) to ensure permission code, institutional scope (`INSTITUTION`, matching `DEPARTMENT`, or faculty participation scope), and non-revoked status all originate from one active assignment without ever combining a permission from one binding with a scope from another.
   - `p_disallow_faculty := TRUE` prevents `faculty`-keyed role bindings from performing institutional management actions (project approval/activation, team mutation, proposal review/decision, funding award/allocation management, milestone review, or publication verification) even when issued directly via SQL by `campusos_app`.
3. **Concurrent Budget Cap & Exact Deferred Audit Provenance (`20261228_0035`)**:
   - `campusos_enforce_research_funding_allocation_rules()` takes an exclusive `FOR UPDATE` row lock on the parent `research_funding_awards` row before summing allocations, preventing concurrent requests from over-allocating beyond `awarded_amount`.
   - `BEFORE UPDATE OR DELETE` append-only triggers raise explicit domain exceptions (`RESEARCH_HISTORY_APPEND_ONLY`, `RESEARCH_VERSION_APPEND_ONLY`, `RESEARCH_REVIEW_APPEND_ONLY`, `RESEARCH_AUDIT_APPEND_ONLY`) even for table-owning roles with tenant context.
   - Deferred (`DEFERRABLE INITIALLY DEFERRED`) triggers verify exact same-transaction (`created_txid = pg_current_xact_id()`) provenance across all 6 entity families using null-aware type-checked full-row `OLD`/`NEW` JSONB snapshot helpers (`campusos_res_match_*_snapshot`) and transaction-local consumed-ID tracking (`set_config('campusos.consumed_res_*', ..., true)`):
     - **Projects (`research_projects`)**: `research.project.created` (`INSERT` + `research_project_status_history`), `research.project.<status>` (`UPDATE` status change + exact `research_project_status_history`), and `research.project.updated` (all non-status field mutations), verifying actor, `reason IS NOT DISTINCT FROM status_reason`, and full 20-field snapshots.
     - **Team Members (`research_team_members`)**: `research.team_member.added` (`INSERT`) and `research.team_member.updated` (`UPDATE` including deactivation/reactivation/role/date/note changes) with full 16-field snapshots.
     - **Proposals (`research_proposals`)**: `research.proposal.created` (`INSERT`), `research.proposal.updated` (draft edit), `research.proposal.submitted` (`draft -> submitted` paired with exact same-tx `research_proposal_versions` and `research_proposal_reviews`), `research.proposal.reviewer_assigned` and `research.proposal.review_noted` (paired `event_type` + `action` + reviewer + notes), `research.proposal.approved` / `research.proposal.rejected` (`decision`, `decision_reason`), and `research.proposal.revised` (`rejected -> draft`, `version_number + 1`, non-blank reason matching `applicant_feedback`), with full 19-field snapshots.
     - **Funding (`research_funding_awards`, `research_funding_allocations`)**: `research.funding_award.created` / `.updated` (15-field snapshots including currency, amount, status) and `research.funding_allocation.created` / `.updated` (8-field snapshots).
     - **Milestones (`research_milestones`)**: `research.milestone.created`, `.updated`, `.cancelled`, `.submitted` (`submitted_by_user_id = actor`), `.approved` (`reviewed_by_user_id = actor`, `reason IS NOT DISTINCT FROM review_feedback`), and `.revision_requested` (`reviewed_by_user_id = actor`, `reason IS NOT DISTINCT FROM review_feedback`) with full 14-field snapshots.
     - **Publications (`research_publications`)**: `research.publication.created`, `.updated`, `.submitted_for_verification`, and `.verified` / `.needs_revision` / `.rejected` (`reason IS NOT DISTINCT FROM verification_notes`) with full 18-field snapshots.
   - Downgrading `20261228_0035 -> 20261228_0034` restores the exact prior `0034` deferred trigger functions cleanly while preserving all Research tables and data.

---

## 4. API Endpoints (`/api/v1/research/*`)

- **Context & Helpers**: `GET /research/departments`, `GET /research/academic-options`, `GET /research/participant-candidates`
- **Projects & Team**: `GET / POST /research/projects`, `GET / PATCH /research/projects/{project_id}`, `POST /research/projects/{project_id}/status`, `GET / POST /research/projects/{project_id}/team`, `PATCH /research/projects/{project_id}/team/{member_id}`
- **Proposals & Reviews**: `GET / POST /research/proposals`, `GET / PATCH /research/proposals/{proposal_id}`, `POST /research/proposals/{proposal_id}/submit`, `POST /research/proposals/{proposal_id}/revise`, `POST /research/proposals/{proposal_id}/assign-reviewer`, `POST /research/proposals/{proposal_id}/review-note`, `POST /research/proposals/{proposal_id}/decide`
- **Funding**: `GET / POST /research/funding/awards`, `GET / PATCH /research/funding/awards/{award_id}`, `POST /research/funding/awards/{award_id}/allocations`, `PATCH /research/funding/allocations/{allocation_id}`
- **Milestones**: `GET / POST /research/milestones`, `PATCH /research/milestones/{milestone_id}`, `POST /research/milestones/{milestone_id}/submit`, `POST /research/milestones/{milestone_id}/review`
- **Outputs / Publications**: `GET / POST /research/publications`, `GET / PATCH /research/publications/{publication_id}`, `POST /research/publications/{publication_id}/verify`
- **Reporting & Audit**: `GET /research/summary`, `GET /research/reports`, `GET /research/audit-events`

---

## 5. Out-of-Scope Boundaries

This milestone delivers the foundational Research & Institutional Development workspace and intentionally excludes:
- Double-entry general ledger accounting, payroll/stipend disbursements, or automated bank feeds (delegated to future Finance/HR expansions).
- Automated external DOI/CrossRef/Scopus/WoS verification crawlers or AI literature mining.
- Dedicated PhD scholar supervision/thesis defense committees, ethics/IRB compliance boards, patent legal filing workflows, or NIRF/NAAC/AICTE statutory accreditation export packages.
- Arbitrary binary file-upload storage pipelines (evidence is tracked via structured metadata, summaries, and validated institutional reference codes).
