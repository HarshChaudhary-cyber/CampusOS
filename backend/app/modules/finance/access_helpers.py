from datetime import UTC, datetime
from typing import Any, Literal, NoReturn
from uuid import UUID

from fastapi import status
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.logging import correlation_id_ctx
from app.core.security import UserIdentity
from app.database.session import DatabaseManager
from app.modules.access.dependencies import record_authz_denial
from app.modules.finance.models import FinanceAuditEvent, FinancePolicy
from app.modules.finance.schemas import FinanceEntityType
from app.modules.sis.models import Student


def extract_pg_detail(exc: DBAPIError) -> tuple[str, str, str]:
    cause = getattr(exc.orig, "__cause__", None)
    constraint = getattr(cause, "constraint_name", None) or getattr(
        exc.orig, "constraint_name", None
    )
    sqlstate = getattr(cause, "sqlstate", None) or getattr(exc.orig, "sqlstate", None)
    msg = str(exc.orig or exc)
    return (
        (constraint if isinstance(constraint, str) else ""),
        (sqlstate if isinstance(sqlstate, str) else ""),
        msg,
    )


def raise_finance_conflict(exc: DBAPIError, *, fallback_detail: str) -> NoReturn:
    constraint, sqlstate, msg = extract_pg_detail(exc)
    if sqlstate in {"40P01", "40001"}:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FINANCE_CONCURRENCY_CONFLICT",
            title="Concurrent Finance Modification",
            detail=(
                "A concurrent financial update or allocation conflicted with this request. "
                "Please reload and retry."
            ),
        ) from exc
    if "uq_fee_categories_tenant_code" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FINANCE_CATEGORY_CODE_EXISTS",
            title="Duplicate Fee Category Code",
            detail="A fee category with this code already exists for this institution.",
        ) from exc
    if "excl_fee_structures_active_overlap" in constraint or sqlstate == "23P01":
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FINANCE_STRUCTURE_OVERLAP",
            title="Overlapping Active Fee Structure",
            detail=(
                "An active fee structure already covers an overlapping effective date range "
                "for the same category, academic year, term, and program scope."
            ),
        ) from exc
    if "uq_fee_assign_active_dup" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FINANCE_ASSIGNMENT_EXISTS",
            title="Duplicate Student Fee Assignment",
            detail="An active or invoiced fee assignment for this fee structure already exists.",
        ) from exc
    if "uq_fee_inv_items_assign_once" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FINANCE_ASSIGNMENT_ALREADY_INVOICED",
            title="Assignment Already Invoiced",
            detail="This fee assignment has already been linked to an invoice.",
        ) from exc
    if "uq_fee_invoices_tenant_number" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FINANCE_INVOICE_NUMBER_CONFLICT",
            title="Invoice Number Conflict",
            detail="Concurrent invoice numbering conflicted. Please retry.",
        ) from exc
    if (
        "uq_fee_receipts_tenant_number" in constraint
        or "uq_fee_receipts_tenant_payment" in constraint
    ):
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FINANCE_RECEIPT_EXISTS",
            title="Receipt Already Exists",
            detail="A receipt has already been issued for this verified payment.",
        ) from exc
    if "uq_fee_payments_tenant_method_ref" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FINANCE_DUPLICATE_PAYMENT_REFERENCE",
            title="Duplicate External Payment Reference",
            detail=(
                "An active or pending payment with the same payment method and external "
                "reference already exists in this institution."
            ),
        ) from exc
    if "uq_fee_invoices_tenant_idem" in constraint or "uq_fee_payments_tenant_idem" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FINANCE_IDEMPOTENCY_CONFLICT",
            title="Duplicate Idempotency Request",
            detail="A request with this idempotency key was processed concurrently.",
        ) from exc
    if "FINANCE_SELF_VERIFICATION_FORBIDDEN" in msg:
        raise CampusOSError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="FINANCE_SELF_VERIFICATION_FORBIDDEN",
            title="Maker-Checker Separation Violation",
            detail=(
                "A payment recorder cannot verify or reject their own payment under the active "
                "institutional finance policy."
            ),
        ) from exc
    if "FINANCE_ALLOCATION_EXCEEDS_INVOICE" in msg or "ck_fee_invoices_paid_bounds" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FINANCE_ALLOCATION_EXCEEDS_INVOICE",
            title="Allocation Exceeds Invoice Balance",
            detail="Allocated amounts cannot exceed the invoice's outstanding payable balance.",
        ) from exc
    if (
        "FINANCE_ALLOCATION_EXCEEDS_PAYMENT" in msg
        or "ck_fee_payments_allocation_refund_bounds" in constraint
    ):
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FINANCE_ALLOCATION_EXCEEDS_PAYMENT",
            title="Allocation Exceeds Verified Payment",
            detail="Total allocations cannot exceed the verified available payment amount.",
        ) from exc
    if "FINANCE_INVOICE_HAS_PAYMENTS" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FINANCE_INVOICE_HAS_PAYMENTS",
            title="Invoice Has Active Payments",
            detail="Reverse verified payment allocations before cancelling this invoice.",
        ) from exc
    if (
        "FINANCE_INVOICE_ISSUED_IMMUTABLE" in msg
        or "FINANCE_INVOICE_CANCELLED_IMMUTABLE" in msg
        or "FINANCE_INVOICE_ADJUSTMENT_MISMATCH" in msg
        or "FINANCE_INVOICE_PAID_MISMATCH" in msg
    ):
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FINANCE_INVOICE_IMMUTABLE",
            title="Invoice Snapshot Immutable",
            detail="Issued or cancelled invoice snapshots cannot be silently altered.",
        ) from exc
    if (
        "FINANCE_PAYMENT_REJECTED_FINAL" in msg
        or "FINANCE_PAYMENT_REVERSED_FINAL" in msg
        or "FINANCE_PAYMENT_NOT_VERIFIED" in msg
        or "FINANCE_PAYMENT_ACTIVE_ALLOCATIONS_EXIST" in msg
        or "FINANCE_UNVERIFIED_PAYMENT_CANNOT_ALLOCATE" in msg
    ):
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FINANCE_PAYMENT_STATE_INVALID",
            title="Invalid Payment State Transition",
            detail="This payment cannot perform the requested operation in its current state.",
        ) from exc
    if "FINANCE_ALLOCATION_INVOICE_NOT_PAYABLE" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FINANCE_INVOICE_NOT_PAYABLE",
            title="Invoice Not Payable",
            detail=(
                "Allocations can only be applied to issued, partially paid, or overdue invoices."
            ),
        ) from exc
    if "FINANCE_RECEIPT_REQUIRES_VERIFIED_PAYMENT" in msg or "FINANCE_RECEIPT_IMMUTABLE" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FINANCE_RECEIPT_STATE_INVALID",
            title="Receipt Integrity Violation",
            detail="Receipts can only represent verified payments and cannot be silently mutated.",
        ) from exc
    if "FINANCE_HISTORY_DELETE_FORBIDDEN" in msg or "FINANCE_AUDIT_APPEND_ONLY" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FINANCE_HISTORY_IMMUTABLE",
            title="Financial History Immutable",
            detail="Financial records and audit events are history-preserving and append-only.",
        ) from exc
    if (
        "ck_fee_invoices_total_nonneg" in constraint
        or "ck_fee_invoices_outstanding_math" in constraint
    ):
        raise CampusOSError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="FINANCE_NEGATIVE_BALANCE_FORBIDDEN",
            title="Negative Invoice Balance Forbidden",
            detail="Invoice totals and outstanding balances must never become negative.",
        ) from exc
    raise CampusOSError(
        status_code=status.HTTP_409_CONFLICT,
        code="FINANCE_INTEGRITY_CONFLICT",
        title="Finance Integrity Conflict",
        detail=fallback_detail,
    ) from exc


def add_finance_audit_event(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_user_id: UUID,
    entity_type: FinanceEntityType,
    entity_id: UUID,
    action: str,
    student_id: UUID | None = None,
    previous_value: dict[str, Any] | None = None,
    new_value: dict[str, Any] | None = None,
    reason: str | None = None,
) -> None:
    db.add(
        FinanceAuditEvent(
            tenant_id=tenant_id,
            entity_type=entity_type,
            entity_id=entity_id,
            student_id=student_id,
            actor_user_id=actor_user_id,
            action=action,
            previous_value_json=previous_value,
            new_value_json=new_value,
            reason=reason,
            correlation_id=correlation_id_ctx.get(),
            created_at=datetime.now(UTC),
        )
    )


async def acquire_tenant_finance_policy_lock(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    exclusive: bool,
) -> None:
    """
    Documented Finance Policy & Maker-Checker Lock Hierarchy:
      1. Tenant policy advisory xact lock (`pg_advisory_xact_lock` for writes;
         `pg_advisory_xact_lock_shared` for verification/rejection checks — shared
         so unrelated verifications run concurrently while serializing cleanly
         against concurrent policy creation or updates even before a row exists).
      2. `finance_policies` row (`FOR UPDATE` in upsert_policy; `FOR SHARE` in
         verify_payment / reject_payment and trg_enforce_fee_payment_rules).
      3. `fee_payments` row (`FOR UPDATE`).
      4. `fee_invoices` rows (`FOR UPDATE` in sorted ascending UUID order).
      5. `finance_counters` sequence row.
    """
    from sqlalchemy import text

    fn_name = "pg_advisory_xact_lock" if exclusive else "pg_advisory_xact_lock_shared"
    await db.execute(
        text(f"SELECT {fn_name}(hashtext('campusos_fin_policy'), hashtext(:tid_str))"),
        {"tid_str": str(tenant_id)},
    )


async def get_tenant_finance_policy(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    lock_mode: Literal["none", "for_share", "for_update"] = "none",
) -> FinancePolicy | None:
    stmt = select(FinancePolicy).where(FinancePolicy.tenant_id == tenant_id)
    if lock_mode == "for_update":
        stmt = stmt.with_for_update()
    elif lock_mode == "for_share":
        stmt = stmt.with_for_update(read=True)
    return (await db.execute(stmt)).scalar_one_or_none()


async def resolve_default_currency(db: AsyncSession, *, tenant_id: UUID) -> str:
    policy = await get_tenant_finance_policy(db, tenant_id=tenant_id)
    return policy.default_currency if policy is not None else "INR"


async def allocate_next_finance_number(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    counter_type: str,
    year: int,
) -> str:
    """Atomically increment per-tenant, per-year sequence counter for invoice/receipt."""
    from sqlalchemy import text

    period_key = str(year)
    seq = (
        await db.execute(
            text(
                "INSERT INTO finance_counters (tenant_id, counter_type, period_key, last_seq) "
                "VALUES (:tid, :ctype, :pkey, 1) "
                "ON CONFLICT (tenant_id, counter_type, period_key) DO UPDATE "
                "SET last_seq = finance_counters.last_seq + 1, updated_at = now() "
                "RETURNING last_seq"
            ),
            {"tid": tenant_id, "ctype": counter_type, "pkey": period_key},
        )
    ).scalar_one()
    prefix = "INV" if counter_type == "invoice" else "RCPT"
    return f"{prefix}-{period_key}-{int(seq):06d}"


async def resolve_linked_student_for_self(
    db: AsyncSession,
    *,
    identity: UserIdentity,
    tenant_id: UUID,
    db_manager: DatabaseManager,
) -> Student:
    student = (
        await db.execute(
            select(Student).where(
                Student.tenant_id == tenant_id,
                Student.user_id == identity.user_id,
            )
        )
    ).scalar_one_or_none()
    if student is None:
        await record_authz_denial(
            db_manager,
            actor_user_id=identity.user_id,
            tenant_id=tenant_id,
            membership_id=identity.membership_id,
            action="finance.self.view",
            resource_type="student_fee_statement",
            resource_id=None,
            reason="NO_LINKED_STUDENT_RECORD",
        )
        raise CampusOSError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="STUDENT_LINK_NOT_FOUND",
            title="Student Record Not Linked",
            detail="No student profile in this institution is linked to your signed-in account.",
        )
    return student
