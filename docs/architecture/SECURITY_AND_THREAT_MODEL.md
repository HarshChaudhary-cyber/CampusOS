# CampusOS — Security, Privacy & Threat Model

> [!WARNING]
> **Compliance Disclaimer**: This document establishes engineering security controls and privacy architecture. **It does not constitute legal advice or certify legal compliance.** CampusOS makes no claim of being "fully secure" or "legally compliant" prior to external penetration testing, institutional legal review, and formal DPDP/regulatory sign-off.

---

## 1. Threat Model (STRIDE & Domain-Specific Risks)

| # | Threat Category | Concrete Attack / Failure Scenario | Severity | Primary Mitigations |
| :--- | :--- | :--- | :--- | :--- |
| 1 | **Cross-Tenant Data Exposure** | Forged `student_id` or missing `WHERE tenant_id` filter returns Tenant B grades/PII to Tenant A user. | **Critical** | Mandatory `tenant_id` derived from verified session/domain + **PostgreSQL Row-Level Security (RLS)** on every tenant table + automated CI cross-tenant breach tests. |
| 2 | **Unauthorized Access (Broken Object-Level Auth / BOLA)** | Department Head queries students from another department; Student views peer attendance. | **Critical** | Centralized backend policy engine enforcing `(role, action, scope_type, scope_id)` on every endpoint; Desktop icon hiding treated strictly as non-security UX. |
| 3 | **Privilege Escalation** | Student tampers with registration payload or profile API to assign `exam_controller` or `university_admin` role. | **Critical** | Role assignment isolated to dedicated admin endpoints; strict allowlists (`Pydantic` DTOs disallow mass assignment); actor cannot grant roles >= own privilege. |
| 4 | **Account Compromise** | Credential stuffing or phishing compromises Exam Controller or Finance officer account. | **High** | Argon2id password hashing, mandatory MFA (TOTP) for privileged roles, OIDC university SSO support, login anomaly alerts, account lockout/throttling. |
| 5 | **Session & Auth Security** | XSS steals token from `localStorage`, or revoked user retains valid long-lived JWT. | **High** | `HttpOnly; Secure; SameSite=Lax` cookies, short access TTL (e.g., 10–15 min) + rotating refresh tokens tracked server-side for instant revocation. |
| 6 | **API Abuse & Rate Limiting** | Bots flood admission upload forms, Universal Search, or payment confirmation endpoints. | **Medium–High** | Edge/proxy rate limiting per IP & user, strict pagination caps, query cost guards on search, CAPTCHA/bot protection only on public unauthenticated intake if needed. |
| 7 | **SQL Injection & Input Validation** | Malicious filter/sort strings or JSON form payloads inject SQL. | **High** | SQLAlchemy parameterized queries exclusively (zero string-interpolated SQL), strict Pydantic v2 schema validation, allowlisted sort columns. |
| 8 | **XSS & CSRF** | Malicious HTML/script inside student bio, notice body, or support ticket executes in admin's Desktop window. | **High** | React JSX escaping + strict HTML sanitization for rich notices, strict **Content-Security-Policy (CSP)**, `SameSite` cookies + CSRF token on state-changing cookie requests. |
| 9 | **Malicious File Uploads** | Applicant uploads disguised `.exe`/SVG-with-JS or zip bomb as marksheet PDF. | **High** | Pre-signed upload to isolated quarantine prefix, magic-byte & file-size validation, SVG/HTML disallowed for user uploads, ClamAV malware scan, served with `Content-Disposition: attachment` or sandboxed PDF viewer from separate domain. |
| 10 | **Sensitive Document Exposure** | Public/guessable S3 URLs leak student ID proofs, transcripts, or HR files. | **Critical** | Private buckets only (block public access); short-lived pre-signed download URLs (e.g., 60–120s) generated only after backend RBAC check. |
| 11 | **Exam & Financial Record Manipulation** | Insider silently alters published marks or deletes a fee receipt to pocket cash. | **Critical** | State machines (`Draft → Verified → Moderated → Approved → Published`), maker-checker approvals, append-only fee ledger (no deletions, reversals only), immutable `audit_logs` table without DB `UPDATE/DELETE` privileges. |
| 12 | **Insider Misuse (Incl. Platform Admin)** | SaaS Platform Admin browses university exam papers or counseling notes; University Admin reads confidential therapy notes. | **High** | `platform_super_admin` has zero default tenant data access (requires tenant-approved, time-boxed JIT `SupportAccessGrant` + alert); Counseling records (`SUP-04`) isolated behind counselor-only ACL/encryption. |
| 13 | **Data Loss & Backup Failures** | Accidental mass script error, ransomware, or storage corruption destroys academic history. | **Critical** | Automated daily encrypted PostgreSQL snapshots + WAL PITR, cross-AZ/region object versioning, quarterly tested restore drills before pilot. |
| 14 | **AI Permission Leakage (Future)** | RAG vector index returns another tenant's or restricted department's documents; prompt injection tricks AI into modifying grades. | **Critical** | Metadata-filtered retrieval enforcing exact caller `(tenant_id, role, scope)` *before* prompt assembly; AI has zero write tools for exams, admissions approval, fees, or roles. |

---

## 2. Indian Privacy & DPDP Framework Analysis

India's **Digital Personal Data Protection (DPDP) Act, 2023** and **DPDP Rules, 2025** (notified November 13, 2025, with phased enforcement) directly shape CampusOS data governance:

1. **Roles Under DPDP**:
   - The **University (Tenant)** acts as the **Data Fiduciary** determining purpose and means of student/staff data processing.
   - **CampusOS (SaaS Operator)** acts as a **Data Processor** processing data strictly on the university's documented instructions.
2. **Minors & Educational Exemption Nuance**:
   - Under Section 2(f), anyone under **18** is a child (relevant to incoming first-year UG applicants aged 17).
   - Under **Rule 12 / Part A of the Fourth Schedule** of the DPDP Rules, 2025, recognized educational institutions receive conditional exemptions from Section 9(1) (verifiable parental consent) and Section 9(3) (tracking/behavioral monitoring bans) *only when processing student data strictly for educational activities or child safety*.
   - **Design Consequence**: CampusOS must **not** embed behavioral ad tracking, analytics monetization, or cross-tenant profiling; doing so would jeopardize a university's educational exemption.
3. **Consent, Notices & Data Principal Rights**:
   - Configurable institutional privacy notices at admission intake (`ADM-01`).
   - Support workflows for **correction** (profile edit requests) and **erasure/retention policies** (archiving/anonymizing expired rejected applicant records while respecting statutory UGC/university record-retention mandates for transcripts/degrees).
4. **Data Residency & Breach Response**:
   - Host production databases and object storage within **India regions** by default.
   - Maintain audit trails and incident alerting to support timely breach reporting to the university Data Fiduciary and DPBI if an incident occurs.
5. **Biometrics Guardrail**:
   - Biometric/facial attendance remains **explicitly excluded** until a standalone Data Protection Impact Assessment (DPIA) and legal review are approved.

---

## 3. Mandatory Pre-Pilot Security Controls (Go-Live Gate)

No real university pilot may run with live student data until **all** controls below are implemented and verified:
- [x] **Foundational Identity & Session Security (`CAMPUSOS-006`)**: Global `users`, separated Argon2id `user_credentials`, server-side HMAC-SHA256 hashed `user_sessions` in `HttpOnly` cookies, CSRF header enforcement, session fixation/rotation on login & password change, and append-only `auth_audit_events` (`campusos_app` has `SELECT, INSERT` only).
- [x] **Institutional Membership & Scope-Aware RBAC Foundation (`CAMPUSOS-007`)**: `institutional_memberships`, single-use hashed `membership_invitations`, composite-FK `membership_role_assignments` (`INSTITUTION`, `DEPARTMENT`, `COURSE`, `SELF`), isolated `platform_role_assignments`, server-side `active_tenant_id`/`active_membership_id` binding with immediate suspension/revocation cleanup, and append-only `authz_audit_events` (`SELECT, INSERT` only for `campusos_app`), verified by live PostgreSQL RBAC/RLS security tests.
- [ ] PostgreSQL **RLS active and tested** on 100% of domain module tables *(active & verified on `tenant_profiles`, `tenant_settings`, `departments`, `institutional_memberships`, `membership_invitations`, `membership_role_assignments`, and `authz_audit_events`; pending `M1–M12` tables)*.
- [ ] Automated **RBAC & Scope authorization coverage** across future `M1–M12` endpoints *(baseline RBAC/scope tests passing on foundation endpoints)*.
- [ ] **MFA enforced** for `platform_super_admin`, `university_admin`, `registrar`, `exam_controller`, and `finance_staff` (`CAMPUSOS-007+`).
- [ ] **OIDC/SSO provider integration** and transactional **email verification / password reset delivery** configured.
- [ ] **Distributed rate limiting** (e.g., Redis/edge proxy) replacing the single-process in-memory limiter before multi-worker deployment.
- [ ] **Append-only `audit_logs`** verified across all domain mutations with DB-level permission separation.
- [ ] **Private object storage** with upload quarantine/malware scan and short-lived pre-signed URLs.
- [ ] **Payment webhook cryptographic signature verification** + idempotency tests passing.
- [ ] **Encrypted backups + verified restore test** documented.
- [ ] **External/Independent Vulnerability Assessment & Penetration Test (VAPT)** on MVP scope.
- [ ] Signed **Data Processing Addendum (DPA)** and institutional legal sign-off on DPDP notice & retention settings.

---

## 4. Open Security Risks Requiring Ongoing Tracking

1. **Desktop Multi-Window Memory/Session Exposure on Shared Lab PCs**: If a student uses a campus lab computer and forgets to sign out, open Desktop windows remain visible. *Mitigation*: Aggressive idle auto-lock / screen lock in Desktop Shell + explicit "Shared Computer" short session option.
2. **Third-Party Payment/SMS Provider Breach**: External gateways handle card/UPI details or SMS logs. *Mitigation*: Never store raw card/UPI credentials in CampusOS; use hosted checkout/tokenization and minimal PII in SMS bodies.
3. **PDF Generation Vulnerabilities**: HTML-to-PDF renderers (e.g., WeasyPrint/Puppeteer) can suffer SSRF if untrusted user HTML is rendered. *Mitigation*: Use strict server-owned templates with escaped variables only; block outbound network access from PDF worker containers.
