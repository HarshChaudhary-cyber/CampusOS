# CampusOS — Testing, Quality & Security Verification Strategy

> **Status**: Architecture Validation (`CAMPUSOS-002`) — Defines test layers, CI merge gates, and technical security vs. legal boundaries.

---

## 1. Practical 11-Layer Test Matrix

| # | Test Category | Tools / Approach | Scope & Examples | Merge-Blocking in CI? |
| :--- | :--- | :--- | :--- | :--- |
| 1 | **Unit Tests** | `pytest` (Backend), `Vitest` (Frontend) | State machines (exam marks `Draft→Verified→Approved→Published`), CGPA math, attendance %, fee ledger integer-paise math, timetable conflict detector. | **Yes (Every PR)** |
| 2 | **Backend Integration Tests** | `pytest` + real PostgreSQL 16 Docker container | SQLAlchemy transactions, transactional outbox inserts, payment webhook idempotency, atomic applicant promotion. | **Yes (Every PR)** |
| 3 | **API Contract Tests** | FastAPI `TestClient`/`httpx` + OpenAPI schema diff | Verify `/api/v1` endpoints match generated TypeScript client, RFC 9457 error shapes, pagination, and `extra="forbid"` validation. | **Yes (Every PR)** |
| 4 | **Frontend Component Tests** | `Vitest` + React Testing Library | Window Manager state (open/minimize/snap/dirty-form guard), MobileShell fallback, Control Centre theme switch, domain form validation. | **Yes (Every PR)** |
| 5 | **Authorization Matrix Tests** | `pytest` parameterized `(role, scope, endpoint)` matrix | Verify all 18 roles across 7 scope levels: e.g., HOD denied other dept, Student denied role edit, Faculty denied marks approval, Admin denied counseling notes. | **Yes (Every PR)** |
| 6 | **Tenant Isolation Negative Tests** | `pytest` against PostgreSQL with `campusos_app` (`NOBYPASSRLS`) + PgBouncer | Missing context (`0 rows`), invalid context (`403`), cross-tenant IDOR (`404/403`), worker wrong `tenant_id`, pooled connection reuse leak test. | **Yes (Every PR)** |
| 7 | **Database Migration Tests** | Alembic upgrade/downgrade + schema linter against Postgres | Forward migrate from empty DB, verify every new tenant table has `tenant_id`, composite FKs, `ENABLE/FORCE ROW LEVEL SECURITY`, and `RESTRICTIVE` policy. | **Yes (Every PR)** |
| 8 | **File-Upload Security Tests** | `pytest` + MinIO container + test payloads | Disguised `.exe`/SVG/HTML payloads, oversized files, missing magic bytes, direct unauthenticated URL access blocked, expired pre-signed URL rejected. | **Yes (Every PR)** |
| 9 | **End-to-End (E2E) Tests** | Playwright (`Desktop 1440x900` + `Mobile 390x844`) | Vertical slice journeys: Applicant → Enrollment → Course Reg → Timetable → Attendance → Fee Receipt → Exam Result. | **Yes (Main / Release PRs; smoke on every PR)** |
| 10 | **Accessibility Tests** | `axe-core` (Playwright) + keyboard-tab audit | WCAG 2.1 AA contrast across Light/Dark themes, keyboard navigation of Desktop Shell (`Cmd+K`, Dock, Window controls), focus-trap absence. | **Yes (Shell/UI PRs)** |
| 11 | **Performance & Load Tests** | `k6` or `Locust` against staging-like Docker/DB | Simulate peak windows: 500+ concurrent course registrations, 1,000+ result lookups, bulk hall-ticket generation, RLS index scan verification (`EXPLAIN ANALYZE`). | **Pre-Release / Milestone Gate (M3, M4, M5)** |

### Additional Static & Security CI Checks (Merge-Blocking)
- **Dependency & Secret Scanning**: `pip-audit` / `npm audit` / `gitleaks` / `bandit` / `ruff`.
- **Module Boundary Linter**: `import-linter` enforcing the Modular Monolith DAG (blocks direct cross-module SQLAlchemy model imports).
- **Module Regression & Isolation Suites (M1–M12)**: Dedicated unit suites (`test_*_unit.py`, frontend `tests/unit/*.test.tsx`), disposable PostgreSQL RLS/trigger/concurrency suites (`tests/test_*_postgres.py`, including `test_research_unit.py` and `test_research_postgres.py` covering `CAMPUSOS-021`..`021U`, plus `test_comms_workflows_unit.py` and `test_comms_workflows_postgres.py` covering `CAMPUSOS-022`, `022R`, `022S`, and `022T` direct-SQL `campusos_app` scope/approval/maker-checker/workflow-step/notification triggers, dedicated `workflow.task.manage` authorization separating task mutations from `workflow.report.view` across active non-revoked memberships and single-`mra` `FOR SHARE OF mra` split-role/revocation/cross-dept attacks, append-only `xid8` `workflow_history` & `comms_workflow_audit_events`, tamper-resistant `campusos_internal.cwf_consumed_events` exact audit/snapshot/reason/timestamp provenance, shared-TX domain orchestration + atomic rollback/reconciliation/concurrency/conflict tests, multi-department 12-category scoped analytics, cross-tenant RLS isolation, and `0042 -> 0041 -> 0042` / `0042 -> 0040 -> 0042` / `0042 -> 0039 -> 0042` / `0042 -> 0038 -> head` migration roundtrips), mocked Playwright + `axe-core` WCAG 2.1 AA checks (`research-mocked.spec.ts`, `comms-workflows-mocked.spec.ts`), and full-stack live Playwright + `axe-core` workflows (`academics-timetables-live.spec.ts` order-independent desktop/mobile specs, `research-live.spec.ts`, `comms-workflows-live.spec.ts`, `26/26` across desktop & mobile) executing exclusively against disposable `campusos_test`.

---

## 2. Refined Threat Model: Technical Controls vs. Legal Conclusions

> [!WARNING]
> **Separation of Technical Security from Legal Compliance**: Engineering controls below reduce technical risk, but **do not establish legal compliance**. Formal compliance under India's DPDP Act, 2023 / DPDP Rules, 2025, UGC regulations, or institutional IT policies requires review by qualified legal counsel and external auditors prior to live pilot deployment.

| Threat Vector | Technical Security Control (Engineering Responsibility) | Operational / Legal Dependency (Non-Engineering) |
| :--- | :--- | :--- |
| **Cross-Tenant Exposure** | Session/domain `tenant_id` binding + composite `(tenant_id, id)` FKs + PostgreSQL `RESTRICTIVE` RLS (`SET LOCAL`) + `NOBYPASSRLS` role + negative CI leak suite. | Incident escalation SLA & tenant notification clauses in SaaS MSA/DPA. |
| **Privilege Escalation** | Strict DTO `extra="forbid"`, dedicated role-assignment endpoints, non-upward grant check, backend `require_permission` on all routes. | Institutional governance policy defining who holds `university_admin` & MFA recovery procedures. |
| **Account Compromise** | Argon2id hashing, TOTP MFA mandatory for privileged roles, OIDC university SSO, rate limiting, rotating `HttpOnly` sessions. | User security awareness; university IT policy on shared lab PCs. |
| **Insecure File Uploads** | Quarantine S3 prefix, magic-byte validation, active-content rejection (HTML/SVG), ClamAV scan, 60s pre-signed download URLs. | Institutional retention schedule deciding how long rejected applicant docs are retained vs. purged. |
| **Unauthorized Academic Record Changes** | State machine (`Draft → Verified → Moderated → Approved → Published`), maker-checker post-lock attendance edits, versioned results, append-only `audit_logs`. | University Examination Ordinance defining moderation thresholds and revaluation authority. |
| **Payment Manipulation** | Integer `amount_paise` arithmetic, append-only `FeeLedgerEntry` (reversals only), HMAC webhook signature verification, `Idempotency-Key` enforcement. | Reconciliation SLA with Finance Office & payment gateway merchant agreements. |
| **Session Attacks (XSS/CSRF)** | Strict CSP headers, React escaping + HTML sanitizer for notices, `HttpOnly; Secure; SameSite=Lax` cookies + CSRF token on mutations, idle screen lock. | Periodic third-party VAPT before pilot go-live. |
| **API Abuse** | Reverse-proxy & Redis rate limits, bounded query pagination, search cost limits. | Acceptable use policy & bot-protection rules for public admission portals. |
| **Sensitive Data Exposure (Counseling / HR / PII)** | Isolated schema/ACL for `CounselingCase`, field-level redaction in logs, TLS 1.3 in transit, KMS/AES-256 encrypted DB & S3 volumes, India-region hosting. | Legal counsel determination of DPDP Act Fourth Schedule educational exemptions & privacy notices. |
