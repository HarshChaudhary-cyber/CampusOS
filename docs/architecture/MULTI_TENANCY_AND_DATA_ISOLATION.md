# CampusOS — Multi-Tenancy & Data Isolation Architecture

> **Critical Security Principle**: PostgreSQL Row-Level Security (RLS) is a **mandatory defense-in-depth layer**, **NOT a standalone guarantee** of tenant isolation. Isolation relies on five coordinated layers: Edge/Host Resolution → Auth Session Binding → Application Policy Scope → Explicit `tenant_id` Repository Filtering → PostgreSQL RLS.

---

## 1. Tenant Identification & Trust Boundaries

1. **Authoritative Sources Only**:
   - During authenticated requests, `tenant_id` is derived strictly from the **verified server-side session / token claims** cross-checked against the request **subdomain / custom domain** (`{tenant_slug}.campusos.in`).
   - Unauthenticated public endpoints (e.g., applicant portal login or form load) resolve `tenant_id` solely from the mapped domain/slug lookup in `core.tenants`.
2. **Untrusted Headers Rejected**:
   - CampusOS **never** trusts a client-supplied `X-Tenant-ID` header or query parameter to switch tenants. If present and mismatched with the authenticated session's `tenant_id`, the API fails closed with `403 Forbidden` and logs a security anomaly.
3. **Platform Super Admin Exception**:
   - `platform_super_admin` accounts carry `tenant_id = NULL`. They **cannot** obtain a tenant-scoped DB context unless an active, tenant-approved, time-bounded `SupportAccessGrant` exists.

---

## 2. Tenant-Scoped Database Design & Keys

1. **Mandatory Column**: Every institutional table includes `tenant_id UUID NOT NULL REFERENCES core.tenants(id)`.
2. **Composite Keys Prevent Cross-Tenant Foreign Key Links**:
   - Standard single-column `id` foreign keys alone allow a hypothetical bug to link Tenant A's `CourseRegistration` to Tenant B's `Student`.
   - **Rule**: Tenant-owned parent tables define `UNIQUE (tenant_id, id)` (or composite PK `(tenant_id, id)`), and child tables reference `FOREIGN KEY (tenant_id, student_id) REFERENCES sis.students(tenant_id, id)`. This makes cross-tenant relational links **mathematically impossible** in PostgreSQL.
3. **Index Discipline**: All primary lookup indexes on tenant-owned tables lead with `tenant_id` (e.g., `(tenant_id, student_code)`, `(tenant_id, academic_term_id, section_id)`).

---

## 3. Request-to-Database Context Lifecycle (Fail-Closed)

```mermaid
sequenceDiagram
    participant Client as Browser / Desktop Shell
    participant API as FastAPI Auth & Tenant Middleware
    participant Pool as PgBouncer (Transaction Mode)
    participant PG as PostgreSQL 16 (RLS Enforced)

    Client->>API: HTTPS Request (Host + HttpOnly Session Cookie)
    API->>API: Verify Session, Extract (user_id, session_tenant_id)
    API->>API: Verify Host tenant_id == session_tenant_id
    API->>Pool: Acquire connection & BEGIN TRANSACTION
    API->>PG: SELECT set_config('app.current_tenant_id', :tid, true)
    Note over PG: is_local=true -> scoped strictly to current TX
    API->>PG: Execute SQL (app also filters WHERE tenant_id = :tid)
    PG->>PG: RLS evaluates tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
    PG-->>API: Only matching tenant rows returned (NULL -> 0 rows)
    API->>Pool: COMMIT / ROLLBACK (clears SET LOCAL automatically)
```

### Mandatory RLS Policy Template (Fail-Closed — Implemented in Migration `20261224_0002`)
PostgreSQL requires at least one `PERMISSIVE` policy on an RLS-enabled table for non-bypass roles to access any rows. CampusOS pairs a role-scoped `PERMISSIVE` policy (`current_user = 'campusos_app'`) with a `RESTRICTIVE` tenant-isolation policy (`FORCE ROW LEVEL SECURITY`) so future permissive feature policies can never OR-bypass tenant isolation:

```sql
ALTER TABLE tenant_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenant_settings FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant_allow_app_tenant_settings ON tenant_settings
  AS PERMISSIVE
  FOR ALL
  TO PUBLIC
  USING (current_user = 'campusos_app')
  WITH CHECK (current_user = 'campusos_app');

CREATE POLICY tenant_isolation_tenant_settings ON tenant_settings
  AS RESTRICTIVE
  FOR ALL
  USING (
    tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
  )
  WITH CHECK (
    tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
  );
```

- **Why `current_setting(..., true)` + `NULLIF(..., '')`?**
  If any code path forgets to set `app.current_tenant_id`, PostgreSQL returns `NULL` instead of throwing or reading stale text. Since `tenant_id = NULL` evaluates to `UNKNOWN` (false), **zero rows are returned and writes fail closed**.
- **Composite Foreign Keys Implemented**: `tenant_profiles` exposes `UNIQUE (tenant_id, id)` and `tenant_settings` enforces `FOREIGN KEY (tenant_id, profile_id) REFERENCES tenant_profiles(tenant_id, id)` (`fk_tenant_settings_tenant_profile`), rejecting cross-tenant links at the database level.

---

## 4. Connection Pooling & Prepared Statement Pitfalls

Using **PgBouncer in Transaction Pooling Mode** (recommended for production scalability) introduces two critical failure modes that CampusOS must prevent explicitly:

1. **Pitfall 1 — Session-Level `SET` Leakage**:
   - Issuing `SET app.current_tenant_id = ...` (without `LOCAL`) or `set_config(..., false)` persists on the underlying PostgreSQL backend connection after PgBouncer returns it to the pool, leaking Tenant A's context to Tenant B.
   - **Rule**: Only `SET LOCAL` / `set_config('app.current_tenant_id', tid, true)` is permitted, and **only inside an explicit `BEGIN ... COMMIT` transaction**. Because `SET LOCAL` outside a transaction is silently ignored by PostgreSQL, the SQLAlchemy session factory must guarantee autocommit is disabled and an explicit transaction is active before setting tenant context.
2. **Pitfall 2 — `asyncpg` / PgBouncer Prepared Statement Cache Collisions**:
   - With PgBouncer transaction pooling, `asyncpg`'s default `statement_cache_size` can cause `prepared statement already exists` errors or stale query-plan reuse across tenants with vastly different row distributions.
   - **Rule**: Configure `statement_cache_size=0` on `asyncpg` when routing through PgBouncer transaction mode, and verify query plans across skewed tenant sizes during performance testing.

---

## 5. Background Workers & Outbox Context Propagation

Background jobs (PDF rendering, notifications, CSV exports, AV scans) run outside HTTP requests and therefore lack cookies/headers:

1. **Explicit Payload Binding**: Every `outbox_events` row and worker job payload **must** include `tenant_id` (`UUID`, NOT NULL) and `actor_user_id` (if user-initiated).
2. **Worker Startup Guard**: The worker job wrapper validates `tenant_id` exists and is `Active` before opening a DB transaction, then opens `BEGIN`, executes `set_config('app.current_tenant_id', job.tenant_id, true)`, runs the job, and `COMMIT`s.
3. **Never Run Bulk Cross-Tenant Loops Under One Context**: A scheduled job (e.g., daily fee due reminders) first fetches active `tenant_ids` via a narrow, dedicated system scheduler query, then enqueues **one isolated job per `tenant_id`** so no single transaction ever holds multi-tenant context.

---

## 6. Database Roles, Privileges & Migrations

Separating database roles is mandatory because PostgreSQL **superusers and table owners bypass RLS** unless `FORCE ROW LEVEL SECURITY` is set—and even then, superusers always bypass RLS:

| PostgreSQL Role | Purpose | Privileges | RLS Bypass? |
| :--- | :--- | :--- | :--- |
| **`campusos_migrator`** | Runs Alembic schema migrations only (CI/CD deploy step) | `CREATE`, `ALTER`, owns schemas/tables (`NOSUPERUSER`) | Table owner during DDL only; never used by runtime app |
| **`campusos_app`** | Runtime FastAPI & Worker role | `SELECT`, `INSERT`, `UPDATE`, `DELETE` on domain tables (`INSERT/SELECT` only on `audit_logs`); **`NOBYPASSRLS`** | **Never** (subject to `FORCE ROW LEVEL SECURITY`) |
| **`campusos_readonly_ops`** *(Optional)* | Platform health metrics (row counts/health only, no PII tables) | Narrow views on `core.tenants` / job queues | Never accesses tenant PII tables |

**Migration Rule**: Every Alembic migration creating a tenant-owned table **must** include `ENABLE ROW LEVEL SECURITY`, `FORCE ROW LEVEL SECURITY`, and the `RESTRICTIVE` tenant policy in the same migration revision. CI includes an automated schema-audit test failing if any non-platform table lacks RLS or a `tenant_id` column.

---

## 7. Administrative & Break-Glass Access (`SupportAccessGrant`)

Platform operators cannot query university student records directly:
1. University Administrator opens a support ticket and generates a time-limited **`SupportAccessGrant`** (e.g., 2 hours, read-only or scoped troubleshooting).
2. Platform Super Admin activates the grant via MFA-verified endpoint; every action emits dual-tagged `AuditLog` entries (`actor_user_id = platform_admin`, `impersonated_tenant_id`, `grant_id`).
3. University Admin receives real-time notification when support access begins and ends, and can revoke the grant immediately.

---

## 8. Mandatory Negative Isolation Test Suite

Automated CI integration tests running against real PostgreSQL (and PgBouncer in staging/CI) must verify all five negative cases before merges:

| Negative Test Case | Setup | Expected Fail-Closed Outcome |
| :--- | :--- | :--- |
| **1. Missing Tenant Context** | Execute `SELECT` and `INSERT` as `campusos_app` without `set_config('app.current_tenant_id', ...)` | `SELECT` returns **0 rows**; `INSERT` fails RLS `WITH CHECK` violation. |
| **2. Invalid / Malformed Tenant Context** | Supply non-existent UUID or forged `X-Tenant-ID` header differing from session | Middleware rejects with `403`; SQL query returns 0 rows. |
| **3. Cross-Tenant ID Access (BOLA/IDOR)** | Authenticated Tenant A user requests `GET /api/v1/students/{tenant_b_student_id}` | `404` / `403` from API; even raw repository call under Tenant A RLS returns `None`. |
| **4. Background Worker Wrong/Missing Tenant Context** | Enqueue job with `tenant_id = NULL` or mismatched `entity.tenant_id` | Worker aborts immediately before DB mutation and logs security error. |
| **5. Pooled Connection Reuse Leakage** | Run Tenant A transaction on pool size = 1, commit/rollback (including forced mid-TX exception), then run unconfigured query on same pooled connection | Subsequent unconfigured query sees `NULL` `app.current_tenant_id` and **0 rows**—zero context bleed. |

---

## 9. Implementation Status, Security Limitations & Decisions Requiring Approval

### Current Implementation & Live Verification Status (`CAMPUSOS-005R` + `006` + `007` + `008R`)
- **Live Database Verified**: `PostgreSQL 16.16` (`postgres:16-alpine` via `docker-compose.yml`, persistent volume `campusos_pgdata`) with trusted `btree_gist` extension (installed conditionally if absent by `20261224_0006` and intentionally retained on downgrade so pre-existing shared database objects/ownership are never disrupted).
- **Role & Privilege Audit (`campusos` & `campusos_test`)**:
  - `campusos_migrator`: `rolsuper = f`, `rolbypassrls = f`, `rolcreatedb = f`, `rolcreaterole = f`; owns `campusos`, `campusos_test`, and migrated tables; blocked by `FORCE ROW LEVEL SECURITY` on runtime queries without policy access.
  - `campusos_app`: `rolsuper = f`, `rolbypassrls = f`, `rolcreatedb = f`, `rolcreaterole = f`; owns **no** tables; verified via `information_schema.role_table_grants` to hold **zero** privileges on `alembic_version`, `SELECT`-only on `tenants`, `roles`, `permissions`, `role_permissions`, `SELECT/INSERT`-only on `auth_audit_events` & `authz_audit_events`, `SELECT/INSERT/UPDATE` (no `DELETE`) on `academic_years`, `academic_terms`, `programs`, `courses`, and least-privilege DML on `tenant_profiles`, `tenant_settings`, `departments`, `institutional_memberships`, `membership_invitations`, `membership_role_assignments`, `platform_role_assignments`, and `program_curricula`.
- **Migration & RLS Verification (`campusos_test`)**:
  - Alembic reversibility verified across `20261223_0001` through `20261224_0006` (`upgrade head` -> `downgrade base` -> `upgrade head`).
  - `pg_policies` enforces `PERMISSIVE` role gates (`current_user = 'campusos_app'`) paired with `RESTRICTIVE` fail-closed policies (`FORCE ROW LEVEL SECURITY`) across all tenant tables including all 5 academic foundation tables (`academic_years`, `academic_terms`, `programs`, `courses`, `program_curricula`).
  - Self-discovery (`app.current_user_id`) and single-use invitation lookup (`app.invitation_token_hash`) remain read-only (`FOR SELECT` only), while every write (`INSERT`/`UPDATE`/`DELETE`) on tenant tables strictly requires `tenant_id = app.current_tenant_id`.
  - Composite foreign keys `fk_mra_tenant_membership`, `fk_user_sessions_active_tenant_membership`, `fk_academic_terms_tenant_year`, `fk_programs_tenant_department`, `fk_courses_tenant_department`, `fk_curricula_tenant_program`, `fk_curricula_tenant_course`, and `fk_curricula_tenant_academic_year` prevent cross-tenant bindings directly in PostgreSQL, alongside GiST overlap constraints (`excl_academic_years_no_overlap`, `excl_academic_terms_no_overlap`) and partial active-year uniqueness (`uq_academic_years_one_active_per_tenant`).

### Known Security Limitations (Non-Compliance Disclaimer)
- Live PostgreSQL RLS verification covers the foundational tenant, identity, membership, and RBAC schema; future business modules (`M1–M12`) must each enforce composite `(tenant_id, id)` keys, RLS policies, and CI isolation tests.
- `campusos_migrator` owns tables to execute DDL and could alter RLS if compromised; runtime environments must never hold `MIGRATION_DATABASE_URL` credentials (enforced by `Settings.validate_role_separation`).
- OIDC/SSO callbacks, privileged-role TOTP MFA, JIT `SupportAccessGrant` workflows, and live PgBouncer load testing are not yet implemented; this verification does **not** certify production security or regulatory compliance.

### Decisions Requiring Approval
- **Approval Needed (`ADR-005`)**: Confirm **Shared Schema + PostgreSQL RLS** as the launch multi-tenancy model, with optional single-tenant database deployment reserved only for future enterprise contracts willing to fund dedicated infrastructure.
- **Approval Needed**: Confirm **PgBouncer transaction pooling** + `statement_cache_size=0` as the target production pooling topology.
