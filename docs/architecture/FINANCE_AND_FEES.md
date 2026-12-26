# CampusOS — Finance & Fees Management Foundation (`CAMPUSOS-016`)

## 1. Scope & Product Boundary

The Finance & Fees Management module provides an institutional student fee billing, offline/manual payment recording, maker-checker payment verification, transactional allocation, institutional receipt, reversal, and student statement foundation within CampusOS.

### Explicit Boundary (Non-Claims)
This milestone is **not** a complete general-ledger ERP and intentionally excludes:
- Double-entry general ledger / chart of accounts / statutory tax filing.
- Payroll, vendor accounts payable, or statutory/regulatory compliance certification.
- Live payment gateway webhooks or automated bank feed reconciliation (`bank_transfer`, `card_external`, `upi_external`, `cheque`, `cash`, and `other_manual` are **staff-recorded** offline/manual entries, never independent bank confirmations).
- Institutional receipts (`RCPT-...`) explicitly state they are acknowledgments of verified manual payment records and **not** statutory tax invoices.

---

## 2. Domain Model & Database Schema (`20261226_0019_finance_and_fees` + `20261226_0020_finance_policy_authorization`)

Twelve tenant-owned tables protected by `ENABLE` + `FORCE ROW LEVEL SECURITY` (`app.current_tenant_id`) and least-privilege `campusos_app` grants:

| Table | Responsibility, Composite Anchors & Integrity Controls |
| :--- | :--- |
| `finance_policies` | One row per tenant (`uq_finance_policies_tenant`) storing ISO-4217 `default_currency` (`^[A-Z]{3}$`, default `INR`) and `allow_self_payment_verification` boolean (default `false`). Mutable exclusively by `finance.policy.manage` (`RoleKey.UNIVERSITY_ADMIN`). |
| `finance_counters` | Concurrency-safe per-tenant, per-year sequence counters (`counter_type IN ('invoice', 'receipt')`, `INSERT ... ON CONFLICT DO UPDATE ... RETURNING last_seq`). Rolled-back transactions roll back allocated sequences automatically. |
| `fee_categories` | Tenant-unique fee codes (`uq_fee_categories_tenant_code`), active/inactive lifecycle (`ck_fee_categories_status`), protected against deletion via `RESTRICT` foreign keys and revoked `DELETE` grant. |
| `fee_structures` | Anchored via composite FKs to `fee_categories`, `academic_years`, optional `academic_terms`, and optional `programs`. `NUMERIC(14, 2)` non-negative amounts (`ck_fee_structures_amount_nonneg`), explicit `currency`, lifecycle `draft -> active -> archived`, and PostgreSQL GiST exclusion constraint (`excl_fee_structures_active_overlap`) preventing overlapping effective date ranges (`daterange(effective_from, COALESCE(effective_to + 1, 'infinity'::date), '[)')`) across active structures with matching category/year/term/program scope. |
| `student_fee_assignments` | Linked via composite FKs to `students(tenant_id, id)` and `student_academic_associations(tenant_id, student_id, id)` (`uq_student_assoc_tenant_student_id`), plus `fee_structures(tenant_id, currency, id)`. Captures immutable `structure_name_snapshot`, `category_code_snapshot`, `currency`, and `amount_snapshot` at assignment time. Partial unique index `uq_fee_assign_active_dup` forbids duplicate active/invoiced assignments per `(tenant_id, student_id, fee_structure_id)`. Bulk assignments provide dry-run explainable exclusions (`BulkAssignmentExclusion`) and execute all-or-nothing atomically. |
| `fee_invoices` | Composite FK to `students`, optional year/term/program, `NUMERIC(14, 2)` server-computed totals (`total_amount = subtotal_amount + adjustment_amount`, `paid_amount >= 0 AND paid_amount <= total_amount`, `outstanding_amount = total_amount - paid_amount >= 0`), optional `idempotency_key`, lifecycle `draft -> issued -> partially_paid -> paid \| overdue \| cancelled`. Drafts hold `invoice_number IS NULL`; issuing atomically allocates `INV-<YYYY>-<NNNNNN>`. |
| `fee_invoice_items` | Immutable line snapshots (`category_*_snapshot`, `description_snapshot`, `quantity`, `unit_amount`, `line_total = unit_amount * quantity`) anchored to `(tenant_id, student_id, currency, invoice_id)` and optional `(tenant_id, student_id, currency, student_fee_assignment_id)` (`uq_fee_inv_items_assign_once`). Protected by `trg_protect_issued_fee_invoice_items` locking the parent invoice and blocking `INSERT`/`UPDATE`/`DELETE` once outside `draft`. |
| `fee_invoice_adjustments` | Append-only reasoned post-issue adjustments (`waiver`, `discount`, `late_fee`, `correction`, mandatory `reason >= 5 chars`). `SELECT, INSERT` grants only + `trg_prevent_fee_adjustment_mutation`. |
| `fee_payments` | Anchored to `students`, optional `(tenant_id, student_id, currency, target_invoice_id)`. Starts strictly as `pending_verification` with `allocated_amount = 0`, `refunded_amount = 0` (`trg_enforce_fee_payment_rules`). Case-insensitive partial unique index `uq_fee_payments_tenant_method_ref` blocks duplicate active/pending `(tenant_id, payment_method, upper(btrim(external_reference)))`. Enforces maker-checker separation (`verified_by_user_id <> recorded_by_user_id` unless `finance_policies.allow_self_payment_verification = TRUE`) directly at DB trigger and service layers. |
| `fee_payment_allocations` | Links verified `fee_payments` to payable `fee_invoices` via composite FKs enforcing identical `(tenant_id, student_id, currency)`. Trigger `trg_enforce_fee_allocation_invariants` locks both parent rows `FOR UPDATE`, rejects non-verified payments (`FINANCE_ALLOCATION_PAYMENT_NOT_VERIFIED`), rejects non-payable invoices (`FINANCE_ALLOCATION_INVOICE_NOT_PAYABLE`), prevents over-allocation beyond payment capacity (`FINANCE_ALLOCATION_EXCEEDS_PAYMENT`) or invoice total (`FINANCE_ALLOCATION_EXCEEDS_INVOICE`), and preserves reversed allocations cleanly. |
| `fee_receipts` | Created strictly alongside verified payments (`trg_enforce_fee_receipt_integrity` checks `fee_payments.status = 'verified'` and exact `amount`/`currency`/`method`/`date`), uniquely indexed `(tenant_id, receipt_number)` (`RCPT-<YYYY>-<NNNNNN>`) and `(tenant_id, payment_id)`. Preserved immutably on payment reversal with `status = 'reversed'` and reversal metadata. |
| `finance_audit_events` | Append-only audit log (`SELECT, INSERT` only for `campusos_app`) with trigger-blocked `UPDATE`/`DELETE` (`FINANCE_AUDIT_APPEND_ONLY`) and trigger-enforced `created_txid xid8 DEFAULT pg_current_xact_id()`. |

---

## 3. Financial, Money & Currency Invariants

1. **Exact Decimal Arithmetic Only**: Every persisted and calculated money figure uses PostgreSQL `NUMERIC(14, 2)` and Python `Decimal` (`ROUND_HALF_UP` to 2 decimal places). Inputs exceeding 2 fractional digits fail validation explicitly (`422`) rather than silently rounding. Zero `float` arithmetic exists in monetary paths.
2. **Deliberate Currency Isolation**: Every fee structure, assignment, invoice, line item, adjustment, payment, allocation, and receipt carries an uppercase 3-letter ISO-4217 currency code. Composite foreign keys enforce identical currency across assignments/items/payments/allocations/receipts. Financial statements and summary reports aggregate strictly **per currency** (`currency_summaries`) and never combine different currencies.
3. **Unverified Payments Never Reduce Balances**: Newly recorded payments enter `pending_verification` with `allocated_amount = 0`. Only verification by an authorized checker triggers allocation updates and `FeeReceipt` creation.
4. **Overpayments & Refunds**: When a verified payment exceeds eligible invoice `outstanding_amount`, allocations cap strictly at invoice balance (`paid_amount <= total_amount`, `outstanding_amount >= 0`). Excess remains `unallocated_credit`, usable for future invoices (`/payments/{id}/allocate`) or explicitly refunded via audited `/payments/{id}/refund-overpayment`.
5. **History Preservation & Reversals**: Issued invoices cannot be silently modified or deleted; cancelled unpaid invoices retain historical payment records while paid invoices block cancellation until verified allocations are reversed. Reversing a payment flips allocations and its receipt to `'reversed'`, restores affected invoice balances, and writes an append-only `FinanceAuditEvent`.
6. **Concurrent Serialization**: Multi-invoice allocations acquire `FOR UPDATE` row locks in deterministic ascending UUID order (`sorted(invoice_ids)`), preventing ABBA deadlocks while serializing concurrent verifications against the same invoice. Policy writes and maker-checker payment verifications/rejections follow a strict lock hierarchy: `(1) tenant policy advisory xact lock (exclusive for upsert_policy, pg_advisory_xact_lock_shared for verify/reject)` → `(2) finance_policies row (FOR UPDATE / FOR SHARE, also enforced inside trg_enforce_fee_payment_rules)` → `(3) fee_payments row (FOR UPDATE)` → `(4) fee_invoices (sorted UUID FOR UPDATE)` → `(5) finance_counters`.

---

## 4. RBAC & Scope Matrix (`finance.*`)

| Role | Granted Permissions | Restrictions |
| :--- | :--- | :--- |
| **Finance Officer (`RoleKey.FINANCE_STAFF`)** | Cross-module read-only views (`academic.structure.view`, `academic.program.view`, `sis.student.view`, `sis.academic.view`, `audit.view`) + institutional `finance.category.*`, `finance.structure.*`, `finance.assignment.*`, `finance.invoice.*`, `finance.payment.*`, `finance.receipt.view`, `finance.report.view`. | Cannot manage finance policy (`finance.policy.manage` excluded -> `PUT /api/v1/finance/policy` returns HTTP 403 and policy controls are read-only in UI). Cannot verify/reject self-recorded payments (unless explicitly enabled by University Admin). No write privileges on Academics, Admissions, SIS, Attendance, or Examinations. |
| **University Admin (`RoleKey.UNIVERSITY_ADMIN`)** | All institutional `finance.*` permissions including `finance.policy.manage`. | Sole institutional role permitted to configure `finance_policies` (`default_currency`, `allow_self_payment_verification`); still subject to maker-checker separation on self-recorded payments when default policy is active. |
| **Registrar (`RoleKey.REGISTRAR`)** | Read-only institutional views (`finance.category.view`, `finance.structure.view`, `finance.assignment.view`, `finance.invoice.view`, `finance.payment.view`, `finance.receipt.view`, `finance.report.view`). | Cannot create, issue, adjust, cancel, record, verify, reverse financial records, or modify policy (`PUT /policy` returns HTTP 403). |
| **Student (`RoleKey.STUDENT`)** | `finance.self.view` only. | Resolves strictly via `(tenant_id, user_id)` (`Student.user_id`). Draft invoices hidden; no access to other students' records. |
| **Faculty / Exam Controller / Other Roles** | None. | Zero access to Finance endpoints. |

---

## 5. API Endpoints (`/api/v1/finance/*`)

- `GET /api/v1/finance/policy` (`finance.report.view`), `PUT /api/v1/finance/policy` (`finance.policy.manage` + CSRF; returns `403` for non-admin roles including `FINANCE_STAFF`)
- `GET / POST /api/v1/finance/categories`, `PATCH /api/v1/finance/categories/{category_id}`
- `GET / POST /api/v1/finance/fee-structures`, `PATCH /api/v1/finance/fee-structures/{structure_id}`
- `GET / POST /api/v1/finance/assignments`, `POST /api/v1/finance/assignments/bulk`, `POST /api/v1/finance/assignments/{assignment_id}/cancel`
- `GET / POST /api/v1/finance/invoices`, `GET /api/v1/finance/invoices/{invoice_id}`, `POST /api/v1/finance/invoices/{invoice_id}/issue`, `POST /api/v1/finance/invoices/{invoice_id}/adjust`, `POST /api/v1/finance/invoices/{invoice_id}/cancel`
- `GET / POST /api/v1/finance/payments`, `POST /api/v1/finance/payments/{payment_id}/verify`, `POST /api/v1/finance/payments/{payment_id}/allocate`, `POST /api/v1/finance/payments/{payment_id}/reject`, `POST /api/v1/finance/payments/{payment_id}/reverse`, `POST /api/v1/finance/payments/{payment_id}/refund-overpayment`
- `GET /api/v1/finance/receipts`
- `GET /api/v1/finance/my/statement` (Student self-service)
- `GET /api/v1/finance/students/{student_id}/statement`
- `GET /api/v1/finance/reports/summary`
- `GET /api/v1/finance/audit-events`

---

## 6. Key Files & Future Scope

- Backend: [models.py](../../backend/app/modules/finance/models.py), [schemas.py](../../backend/app/modules/finance/schemas.py), [access_helpers.py](../../backend/app/modules/finance/access_helpers.py), [service.py](../../backend/app/modules/finance/service.py), [payments_service.py](../../backend/app/modules/finance/payments_service.py), [finance.py](../../backend/app/api/v1/finance.py), [20261226_0019_finance_and_fees.py](../../backend/alembic/versions/20261226_0019_finance_and_fees.py), [20261226_0020_finance_policy_authorization.py](../../backend/alembic/versions/20261226_0020_finance_policy_authorization.py)
- Frontend: [finance-client.ts](../../frontend/src/lib/finance-client.ts), [FinanceApp.tsx](../../frontend/src/apps/FinanceApp.tsx)
- Planned Future Enhancements: Automated payment gateway checkout & webhooks, installment schedules, double-entry accounting export integration, scholarship fund rules, and downloadable PDF receipt rendering.
