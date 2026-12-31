from collections import defaultdict
from contextlib import nullcontext
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.security import UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.access.dependencies import record_authz_denial
from app.modules.admissions.models import Applicant
from app.modules.finance.access_helpers import (
    acquire_tenant_finance_policy_lock,
    add_finance_audit_event,
    allocate_next_finance_number,
    get_tenant_finance_policy,
    raise_finance_conflict,
    resolve_default_currency,
    resolve_linked_student_for_self,
)
from app.modules.finance.models import (
    FeeInvoice,
    FeePayment,
    FeePaymentAllocation,
    FeeReceipt,
    FeeStructure,
    FinanceAuditEvent,
)
from app.modules.finance.schemas import (
    CurrencySummaryItem,
    FeeAllocationItem,
    FeePaymentItem,
    FeeReceiptSummary,
    FinanceAuditEventItem,
    FinanceEntityType,
    FinanceSummaryReportResponse,
    PaymentAllocateRequest,
    PaymentRecordRequest,
    PaymentRefundOverpaymentRequest,
    PaymentRejectRequest,
    PaymentReverseRequest,
    PaymentStatus,
    PaymentVerifyRequest,
    StudentFeeStatementResponse,
)
from app.modules.finance.service import FinanceManagementService
from app.modules.sis.models import Student


def _money_str(val: Decimal) -> str:
    return f"{val.quantize(Decimal('0.01'))}"


class FinancePaymentsService:
    """
    Service layer for Payment recording, Maker-Checker verification/rejection,
    transactional invoice allocations, concurrency-safe Receipt issuance,
    Overpayment refunds, Reversals, Student Statements, and Finance Reporting.
    """

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db_manager = db_manager
        self._mgmt = FinanceManagementService(db_manager)

    # -----------------------------------------------------------------------
    # Hydration helpers
    # -----------------------------------------------------------------------

    async def _build_receipt_summary(self, db: AsyncSession, rcp: FeeReceipt) -> FeeReceiptSummary:
        stu_row = (
            await db.execute(
                select(Student.student_number, Student.preferred_name, Applicant.full_name)
                .join(
                    Applicant,
                    and_(
                        Applicant.tenant_id == Student.tenant_id,
                        Applicant.id == Student.applicant_id,
                    ),
                )
                .where(Student.tenant_id == rcp.tenant_id, Student.id == rcp.student_id)
            )
        ).one()
        return FeeReceiptSummary(
            id=rcp.id,
            receipt_number=rcp.receipt_number,
            payment_id=rcp.payment_id,
            student_id=rcp.student_id,
            student_number=str(stu_row[0]),
            student_name=str((stu_row[1] or stu_row[2]).strip()),
            currency=rcp.currency,
            amount=rcp.amount,
            payment_method=rcp.payment_method,  # type: ignore[arg-type]
            payment_date=rcp.payment_date,
            external_reference=rcp.external_reference,
            status=rcp.status,  # type: ignore[arg-type]
            issued_at=rcp.issued_at,
            reversed_at=rcp.reversed_at,
            reversal_reason=rcp.reversal_reason,
        )

    async def _build_payment_item(self, db: AsyncSession, pay: FeePayment) -> FeePaymentItem:
        stu_row = (
            await db.execute(
                select(Student.student_number, Student.preferred_name, Applicant.full_name)
                .join(
                    Applicant,
                    and_(
                        Applicant.tenant_id == Student.tenant_id,
                        Applicant.id == Student.applicant_id,
                    ),
                )
                .where(Student.tenant_id == pay.tenant_id, Student.id == pay.student_id)
            )
        ).one()
        alloc_rows = (
            await db.execute(
                select(FeePaymentAllocation, FeeInvoice.invoice_number)
                .join(
                    FeeInvoice,
                    and_(
                        FeeInvoice.tenant_id == FeePaymentAllocation.tenant_id,
                        FeeInvoice.id == FeePaymentAllocation.invoice_id,
                    ),
                )
                .where(
                    FeePaymentAllocation.tenant_id == pay.tenant_id,
                    FeePaymentAllocation.payment_id == pay.id,
                )
                .order_by(FeePaymentAllocation.created_at.asc())
            )
        ).all()
        rcp = (
            await db.execute(
                select(FeeReceipt).where(
                    FeeReceipt.tenant_id == pay.tenant_id,
                    FeeReceipt.payment_id == pay.id,
                )
            )
        ).scalar_one_or_none()
        rcp_dto = await self._build_receipt_summary(db, rcp) if rcp is not None else None
        unallocated = (pay.amount - pay.allocated_amount - pay.refunded_amount).quantize(
            Decimal("0.01")
        )
        return FeePaymentItem(
            id=pay.id,
            student_id=pay.student_id,
            student_number=str(stu_row[0]),
            student_name=str((stu_row[1] or stu_row[2]).strip()),
            target_invoice_id=pay.target_invoice_id,
            currency=pay.currency,
            amount=pay.amount,
            allocated_amount=pay.allocated_amount,
            refunded_amount=pay.refunded_amount,
            unallocated_amount=unallocated,
            payment_date=pay.payment_date,
            payment_method=pay.payment_method,  # type: ignore[arg-type]
            external_reference=pay.external_reference,
            payer_name=pay.payer_name,
            notes=pay.notes,
            status=pay.status,  # type: ignore[arg-type]
            recorded_by_user_id=pay.recorded_by_user_id,
            verified_by_user_id=pay.verified_by_user_id,
            verified_at=pay.verified_at,
            verification_note=pay.verification_note,
            rejection_reason=pay.rejection_reason,
            reversed_by_user_id=pay.reversed_by_user_id,
            reversed_at=pay.reversed_at,
            reversal_reason=pay.reversal_reason,
            receipt=rcp_dto,
            allocations=[
                FeeAllocationItem(
                    id=a.id,
                    payment_id=a.payment_id,
                    invoice_id=a.invoice_id,
                    invoice_number=inv_num,
                    currency=a.currency,
                    amount=a.amount,
                    status=a.status,  # type: ignore[arg-type]
                    created_at=a.created_at,
                    reversed_at=a.reversed_at,
                    reversal_reason=a.reversal_reason,
                )
                for a, inv_num in alloc_rows
            ],
            created_at=pay.created_at,
            updated_at=pay.updated_at,
        )

    async def _apply_allocations(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        actor_user_id: UUID,
        pay: FeePayment,
        requested: list[tuple[UUID, Decimal]],
    ) -> Decimal:
        """
        Lock target invoices in ascending UUID order, apply allocations up to exact
        invoice balance & verified payment capacity, and update invoice statuses.
        """
        if not requested:
            return Decimal("0.00")

        available = (pay.amount - pay.allocated_amount - pay.refunded_amount).quantize(
            Decimal("0.01")
        )
        total_req = sum((amt for _, amt in requested), Decimal("0.00")).quantize(Decimal("0.01"))
        if total_req > available:
            raise CampusOSError(
                status_code=status.HTTP_409_CONFLICT,
                code="FINANCE_ALLOCATION_EXCEEDS_PAYMENT",
                title="Allocation Exceeds Verified Payment",
                detail=(
                    f"Requested allocation ({total_req} {pay.currency}) exceeds remaining "
                    f"verified payment capacity ({available} {pay.currency})."
                ),
            )

        merged: dict[UUID, Decimal] = defaultdict(lambda: Decimal("0.00"))
        for inv_id, amt in requested:
            merged[inv_id] = (merged[inv_id] + amt).quantize(Decimal("0.01"))

        ordered_ids = sorted(merged.keys())
        invoices = {
            inv.id: inv
            for inv in (
                (
                    await db.execute(
                        select(FeeInvoice)
                        .where(
                            FeeInvoice.tenant_id == tenant_id,
                            FeeInvoice.id.in_(ordered_ids),
                        )
                        .order_by(FeeInvoice.id.asc())
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            )
        }
        if len(invoices) != len(ordered_ids):
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="FINANCE_INVOICE_NOT_FOUND",
                title="Target Invoice Not Found",
                detail="One or more allocation invoices were not found in this institution.",
            )

        allocated_now = Decimal("0.00")
        for inv_id in ordered_ids:
            inv = invoices[inv_id]
            alloc_amt = merged[inv_id]
            if inv.student_id != pay.student_id:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="FINANCE_STUDENT_MISMATCH",
                    title="Student Mismatch",
                    detail="Payment allocation invoice must belong to the same student.",
                )
            if inv.currency != pay.currency:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="FINANCE_CURRENCY_MISMATCH",
                    title="Currency Mismatch",
                    detail=(
                        f"Invoice currency '{inv.currency}' does not match payment currency "
                        f"'{pay.currency}'."
                    ),
                )
            if inv.status not in {"issued", "partially_paid", "overdue"}:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="FINANCE_INVOICE_NOT_PAYABLE",
                    title="Invoice Not Payable",
                    detail=f"Invoice '{inv.invoice_number}' is in '{inv.status}' status.",
                )
            if alloc_amt > inv.outstanding_amount:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="FINANCE_ALLOCATION_EXCEEDS_INVOICE",
                    title="Allocation Exceeds Invoice Balance",
                    detail=(
                        f"Allocation ({alloc_amt} {pay.currency}) exceeds outstanding balance "
                        f"({inv.outstanding_amount} {inv.currency}) on invoice "
                        f"{inv.invoice_number}."
                    ),
                )
            db.add(
                FeePaymentAllocation(
                    tenant_id=tenant_id,
                    payment_id=pay.id,
                    invoice_id=inv.id,
                    student_id=pay.student_id,
                    currency=pay.currency,
                    amount=alloc_amt,
                    status="active",
                    created_by_user_id=actor_user_id,
                )
            )
            await db.flush()

            inv.paid_amount = (inv.paid_amount + alloc_amt).quantize(Decimal("0.01"))
            inv.outstanding_amount = (inv.total_amount - inv.paid_amount).quantize(Decimal("0.01"))
            inv.status = "paid" if inv.outstanding_amount == Decimal("0.00") else "partially_paid"
            inv.updated_by_user_id = actor_user_id
            allocated_now += alloc_amt

        pay.allocated_amount = (pay.allocated_amount + allocated_now).quantize(Decimal("0.01"))
        await db.flush()
        return allocated_now

    # -----------------------------------------------------------------------
    # Payment Recording, Verification, Allocation, Rejection & Reversal
    # -----------------------------------------------------------------------

    async def list_payments(
        self,
        *,
        tenant_ctx: TenantContext,
        student_id: UUID | None = None,
        status_filter: PaymentStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[FeePaymentItem], int]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            conds = [FeePayment.tenant_id == tenant_ctx.tenant_id]
            if student_id is not None:
                conds.append(FeePayment.student_id == student_id)
            if status_filter is not None:
                conds.append(FeePayment.status == status_filter)
            total = int(
                (await db.execute(select(func.count(FeePayment.id)).where(*conds))).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        select(FeePayment)
                        .where(*conds)
                        .order_by(FeePayment.payment_date.desc(), FeePayment.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            return ([await self._build_payment_item(db, p) for p in rows], total)

    async def record_payment(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: PaymentRecordRequest,
    ) -> FeePaymentItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            if payload.idempotency_key is not None:
                existing = (
                    await db.execute(
                        select(FeePayment).where(
                            FeePayment.tenant_id == tenant_ctx.tenant_id,
                            FeePayment.idempotency_key == payload.idempotency_key,
                        )
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    if (
                        existing.student_id != payload.student_id
                        or existing.amount != payload.amount
                    ):
                        raise CampusOSError(
                            status_code=status.HTTP_409_CONFLICT,
                            code="FINANCE_IDEMPOTENCY_CONFLICT",
                            title="Idempotency Key Conflict",
                            detail="Idempotency key already belongs to another payment.",
                        )
                    return await self._build_payment_item(db, existing)

            student = (
                await db.execute(
                    select(Student).where(
                        Student.tenant_id == tenant_ctx.tenant_id,
                        Student.id == payload.student_id,
                    )
                )
            ).scalar_one_or_none()
            if student is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="STUDENT_NOT_FOUND",
                    title="Student Not Found",
                    detail="Student was not found in this institution.",
                )

            currency = payload.currency or await resolve_default_currency(
                db, tenant_id=tenant_ctx.tenant_id
            )
            if payload.target_invoice_id is not None:
                target_inv = (
                    await db.execute(
                        select(FeeInvoice).where(
                            FeeInvoice.tenant_id == tenant_ctx.tenant_id,
                            FeeInvoice.id == payload.target_invoice_id,
                        )
                    )
                ).scalar_one_or_none()
                if target_inv is None or target_inv.student_id != student.id:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="FINANCE_INVOICE_NOT_FOUND",
                        title="Target Invoice Not Found",
                        detail="Target invoice was not found for this student.",
                    )
                if target_inv.currency != currency:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        code="FINANCE_CURRENCY_MISMATCH",
                        title="Currency Mismatch",
                        detail="Payment currency does not match target invoice currency.",
                    )
                if target_inv.status not in {"issued", "partially_paid", "overdue"}:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="FINANCE_INVOICE_NOT_PAYABLE",
                        title="Target Invoice Not Payable",
                        detail=(f"Cannot record payment against invoice '{target_inv.status}'."),
                    )

            pay = FeePayment(
                tenant_id=tenant_ctx.tenant_id,
                student_id=student.id,
                target_invoice_id=payload.target_invoice_id,
                currency=currency,
                amount=payload.amount,
                allocated_amount=Decimal("0.00"),
                refunded_amount=Decimal("0.00"),
                payment_date=payload.payment_date,
                payment_method=payload.payment_method,
                external_reference=payload.external_reference,
                payer_name=payload.payer_name,
                notes=payload.notes,
                status="pending_verification",
                idempotency_key=payload.idempotency_key,
                recorded_by_user_id=identity.user_id,
            )
            try:
                db.add(pay)
                await db.flush()
                add_finance_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="payment",
                    entity_id=pay.id,
                    student_id=student.id,
                    action="payment_recorded",
                    new_value={
                        "currency": pay.currency,
                        "amount": _money_str(pay.amount),
                        "payment_method": pay.payment_method,
                        "status": pay.status,
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                raise_finance_conflict(exc, fallback_detail="Could not record payment.")
            await db.refresh(pay)
            return await self._build_payment_item(db, pay)

    async def verify_payment(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payment_id: UUID,
        payload: PaymentVerifyRequest,
        session: AsyncSession | None = None,
    ) -> FeePaymentItem:
        cm = (
            nullcontext(session)
            if session is not None
            else self._db_manager.tenant_session(tenant_ctx)
        )
        async with cm as db:
            # Lock hierarchy: policy shared lock & row FOR SHARE BEFORE fee_payments FOR UPDATE.
            await acquire_tenant_finance_policy_lock(
                db, tenant_id=tenant_ctx.tenant_id, exclusive=False
            )
            policy = await get_tenant_finance_policy(
                db, tenant_id=tenant_ctx.tenant_id, lock_mode="for_share"
            )
            allow_self = policy.allow_self_payment_verification if policy is not None else False

            pay = (
                await db.execute(
                    select(FeePayment)
                    .where(
                        FeePayment.tenant_id == tenant_ctx.tenant_id,
                        FeePayment.id == payment_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if pay is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FINANCE_PAYMENT_NOT_FOUND",
                    title="Payment Not Found",
                    detail="Payment record was not found in this institution.",
                )
            if pay.status != "pending_verification":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="FINANCE_PAYMENT_NOT_PENDING",
                    title="Payment Already Reviewed",
                    detail=f"Cannot verify payment in status '{pay.status}'.",
                )

            if not allow_self and pay.recorded_by_user_id == identity.user_id:
                await record_authz_denial(
                    self._db_manager,
                    actor_user_id=identity.user_id,
                    tenant_id=tenant_ctx.tenant_id,
                    membership_id=identity.membership_id,
                    action="finance.payment.verify",
                    resource_type="fee_payment",
                    resource_id=str(pay.id),
                    reason="MAKER_CHECKER_SELF_VERIFICATION",
                )
                raise CampusOSError(
                    status_code=status.HTTP_403_FORBIDDEN,
                    code="FINANCE_SELF_VERIFICATION_FORBIDDEN",
                    title="Maker-Checker Separation Violation",
                    detail="The staff member who recorded this payment cannot verify it.",
                )

            now = datetime.now(UTC)
            pay.status = "verified"
            pay.verified_by_user_id = identity.user_id
            pay.verified_at = now
            pay.verification_note = payload.verification_note

            try:
                await db.flush()
                req_allocs: list[tuple[UUID, Decimal]] = []
                if payload.allocations is not None:
                    req_allocs = [(a.invoice_id, a.amount) for a in payload.allocations]
                elif payload.auto_allocate:
                    remaining = pay.amount
                    if pay.target_invoice_id is not None:
                        target_inv = (
                            await db.execute(
                                select(FeeInvoice)
                                .where(
                                    FeeInvoice.tenant_id == tenant_ctx.tenant_id,
                                    FeeInvoice.id == pay.target_invoice_id,
                                )
                                .with_for_update()
                            )
                        ).scalar_one_or_none()
                        if (
                            target_inv is not None
                            and target_inv.status in {"issued", "partially_paid", "overdue"}
                            and target_inv.outstanding_amount > Decimal("0.00")
                        ):
                            alloc_val = min(remaining, target_inv.outstanding_amount)
                            if alloc_val > Decimal("0.00"):
                                req_allocs.append((target_inv.id, alloc_val))
                                remaining -= alloc_val
                    else:
                        open_invs = (
                            (
                                await db.execute(
                                    select(FeeInvoice)
                                    .where(
                                        FeeInvoice.tenant_id == tenant_ctx.tenant_id,
                                        FeeInvoice.student_id == pay.student_id,
                                        FeeInvoice.currency == pay.currency,
                                        FeeInvoice.status.in_(
                                            ("issued", "partially_paid", "overdue")
                                        ),
                                        FeeInvoice.outstanding_amount > Decimal("0.00"),
                                    )
                                    .order_by(FeeInvoice.due_date.asc(), FeeInvoice.id.asc())
                                    .with_for_update()
                                )
                            )
                            .scalars()
                            .all()
                        )
                        for inv in open_invs:
                            if remaining <= Decimal("0.00"):
                                break
                            alloc_val = min(remaining, inv.outstanding_amount)
                            if alloc_val > Decimal("0.00"):
                                req_allocs.append((inv.id, alloc_val))
                                remaining -= alloc_val

                if req_allocs:
                    await self._apply_allocations(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=identity.user_id,
                        pay=pay,
                        requested=req_allocs,
                    )

                receipt_num = await allocate_next_finance_number(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    counter_type="receipt",
                    year=now.year,
                )
                rcp = FeeReceipt(
                    tenant_id=tenant_ctx.tenant_id,
                    receipt_number=receipt_num,
                    payment_id=pay.id,
                    student_id=pay.student_id,
                    currency=pay.currency,
                    amount=pay.amount,
                    payment_method=pay.payment_method,
                    payment_date=pay.payment_date,
                    external_reference=pay.external_reference,
                    status="issued",
                    issued_at=now,
                    issued_by_user_id=identity.user_id,
                )
                db.add(rcp)
                await db.flush()

                add_finance_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="payment",
                    entity_id=pay.id,
                    student_id=pay.student_id,
                    action="payment_verified",
                    previous_value={"status": "pending_verification"},
                    new_value={
                        "status": "verified",
                        "allocated_amount": _money_str(pay.allocated_amount),
                        "receipt_number": rcp.receipt_number,
                    },
                    reason=payload.verification_note,
                )
                await db.flush()
            except DBAPIError as exc:
                raise_finance_conflict(exc, fallback_detail="Could not verify payment.")
            await db.refresh(pay)
            return await self._build_payment_item(db, pay)

    async def allocate_verified_payment(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payment_id: UUID,
        payload: PaymentAllocateRequest,
    ) -> FeePaymentItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            pay = (
                await db.execute(
                    select(FeePayment)
                    .where(
                        FeePayment.tenant_id == tenant_ctx.tenant_id,
                        FeePayment.id == payment_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if pay is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FINANCE_PAYMENT_NOT_FOUND",
                    title="Payment Not Found",
                    detail="Payment was not found.",
                )
            if pay.status != "verified":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="FINANCE_PAYMENT_NOT_VERIFIED",
                    title="Payment Not Verified",
                    detail="Only verified payments can allocate credit to invoices.",
                )
            prev_alloc = _money_str(pay.allocated_amount)
            try:
                await self._apply_allocations(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    pay=pay,
                    requested=[(a.invoice_id, a.amount) for a in payload.allocations],
                )
                add_finance_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="payment",
                    entity_id=pay.id,
                    student_id=pay.student_id,
                    action="payment_credit_allocated",
                    previous_value={"allocated_amount": prev_alloc},
                    new_value={"allocated_amount": _money_str(pay.allocated_amount)},
                )
                await db.flush()
            except DBAPIError as exc:
                raise_finance_conflict(exc, fallback_detail="Could not allocate payment credit.")
            await db.refresh(pay)
            return await self._build_payment_item(db, pay)

    async def reject_payment(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payment_id: UUID,
        payload: PaymentRejectRequest,
    ) -> FeePaymentItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            # Lock hierarchy: policy shared lock & row FOR SHARE BEFORE fee_payments FOR UPDATE.
            await acquire_tenant_finance_policy_lock(
                db, tenant_id=tenant_ctx.tenant_id, exclusive=False
            )
            policy = await get_tenant_finance_policy(
                db, tenant_id=tenant_ctx.tenant_id, lock_mode="for_share"
            )
            allow_self = policy.allow_self_payment_verification if policy is not None else False

            pay = (
                await db.execute(
                    select(FeePayment)
                    .where(
                        FeePayment.tenant_id == tenant_ctx.tenant_id,
                        FeePayment.id == payment_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if pay is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FINANCE_PAYMENT_NOT_FOUND",
                    title="Payment Not Found",
                    detail="Payment was not found.",
                )
            if pay.status != "pending_verification":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="FINANCE_PAYMENT_NOT_PENDING",
                    title="Payment Already Reviewed",
                    detail=f"Cannot reject payment in status '{pay.status}'.",
                )
            if not allow_self and pay.recorded_by_user_id == identity.user_id:
                await record_authz_denial(
                    self._db_manager,
                    actor_user_id=identity.user_id,
                    tenant_id=tenant_ctx.tenant_id,
                    membership_id=identity.membership_id,
                    action="finance.payment.verify",
                    resource_type="fee_payment",
                    resource_id=str(pay.id),
                    reason="MAKER_CHECKER_SELF_REJECTION",
                )
                raise CampusOSError(
                    status_code=status.HTTP_403_FORBIDDEN,
                    code="FINANCE_SELF_VERIFICATION_FORBIDDEN",
                    title="Maker-Checker Separation Violation",
                    detail="The staff member who recorded this payment cannot reject it.",
                )
            pay.status = "rejected"
            pay.verified_by_user_id = identity.user_id
            pay.verified_at = datetime.now(UTC)
            pay.rejection_reason = payload.reason
            try:
                add_finance_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="payment",
                    entity_id=pay.id,
                    student_id=pay.student_id,
                    action="payment_rejected",
                    previous_value={"status": "pending_verification"},
                    new_value={"status": "rejected"},
                    reason=payload.reason,
                )
                await db.flush()
            except DBAPIError as exc:
                raise_finance_conflict(exc, fallback_detail="Could not reject payment.")
            await db.refresh(pay)
            return await self._build_payment_item(db, pay)

    async def reverse_payment(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payment_id: UUID,
        payload: PaymentReverseRequest,
    ) -> FeePaymentItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            pay = (
                await db.execute(
                    select(FeePayment)
                    .where(
                        FeePayment.tenant_id == tenant_ctx.tenant_id,
                        FeePayment.id == payment_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if pay is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FINANCE_PAYMENT_NOT_FOUND",
                    title="Payment Not Found",
                    detail="Payment was not found.",
                )
            if pay.status != "verified":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="FINANCE_PAYMENT_NOT_VERIFIED",
                    title="Payment Cannot Be Reversed",
                    detail=f"Only verified payments can be reversed (current: '{pay.status}').",
                )

            now = datetime.now(UTC)
            active_allocs = (
                (
                    await db.execute(
                        select(FeePaymentAllocation)
                        .where(
                            FeePaymentAllocation.tenant_id == tenant_ctx.tenant_id,
                            FeePaymentAllocation.payment_id == pay.id,
                            FeePaymentAllocation.status == "active",
                        )
                        .order_by(FeePaymentAllocation.invoice_id.asc())
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            )

            reversed_by_inv: dict[UUID, Decimal] = defaultdict(lambda: Decimal("0.00"))
            for alloc in active_allocs:
                alloc.status = "reversed"
                alloc.reversed_by_user_id = identity.user_id
                alloc.reversed_at = now
                alloc.reversal_reason = payload.reason
                reversed_by_inv[alloc.invoice_id] += alloc.amount

            try:
                await db.flush()

                if reversed_by_inv:
                    ordered_inv_ids = sorted(reversed_by_inv.keys())
                    invs = (
                        (
                            await db.execute(
                                select(FeeInvoice)
                                .where(
                                    FeeInvoice.tenant_id == tenant_ctx.tenant_id,
                                    FeeInvoice.id.in_(ordered_inv_ids),
                                )
                                .order_by(FeeInvoice.id.asc())
                                .with_for_update()
                            )
                        )
                        .scalars()
                        .all()
                    )
                    for inv in invs:
                        inv.paid_amount = (inv.paid_amount - reversed_by_inv[inv.id]).quantize(
                            Decimal("0.01")
                        )
                        inv.outstanding_amount = (inv.total_amount - inv.paid_amount).quantize(
                            Decimal("0.01")
                        )
                        inv.status = (
                            "partially_paid"
                            if inv.paid_amount > Decimal("0.00")
                            else ("paid" if inv.total_amount == Decimal("0.00") else "issued")
                        )
                        inv.updated_by_user_id = identity.user_id
                    await db.flush()

                prev_allocated = _money_str(pay.allocated_amount)
                pay.allocated_amount = Decimal("0.00")
                pay.status = "reversed"
                pay.reversed_by_user_id = identity.user_id
                pay.reversed_at = now
                pay.reversal_reason = payload.reason
                await db.flush()

                rcp = (
                    await db.execute(
                        select(FeeReceipt)
                        .where(
                            FeeReceipt.tenant_id == tenant_ctx.tenant_id,
                            FeeReceipt.payment_id == pay.id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if rcp is not None:
                    rcp.status = "reversed"
                    rcp.reversed_by_user_id = identity.user_id
                    rcp.reversed_at = now
                    rcp.reversal_reason = payload.reason
                    await db.flush()

                add_finance_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="payment",
                    entity_id=pay.id,
                    student_id=pay.student_id,
                    action="payment_reversed",
                    previous_value={
                        "status": "verified",
                        "allocated_amount": prev_allocated,
                    },
                    new_value={
                        "status": "reversed",
                        "allocated_amount": "0.00",
                        "receipt_number": rcp.receipt_number if rcp else None,
                    },
                    reason=payload.reason,
                )
                await db.flush()
            except DBAPIError as exc:
                raise_finance_conflict(exc, fallback_detail="Could not reverse payment.")
            await db.refresh(pay)
            return await self._build_payment_item(db, pay)

    async def refund_overpayment(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payment_id: UUID,
        payload: PaymentRefundOverpaymentRequest,
    ) -> FeePaymentItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            pay = (
                await db.execute(
                    select(FeePayment)
                    .where(
                        FeePayment.tenant_id == tenant_ctx.tenant_id,
                        FeePayment.id == payment_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if pay is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FINANCE_PAYMENT_NOT_FOUND",
                    title="Payment Not Found",
                    detail="Payment was not found.",
                )
            if pay.status != "verified":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="FINANCE_PAYMENT_NOT_VERIFIED",
                    title="Payment Not Verified",
                    detail="Overpayment refunds apply only to verified payments.",
                )
            unallocated = (pay.amount - pay.allocated_amount - pay.refunded_amount).quantize(
                Decimal("0.01")
            )
            if payload.amount > unallocated:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="FINANCE_REFUND_EXCEEDS_OVERPAYMENT",
                    title="Refund Exceeds Available Overpayment Credit",
                    detail=(
                        f"Requested refund ({payload.amount} {pay.currency}) exceeds available "
                        f"unallocated credit ({unallocated} {pay.currency})."
                    ),
                )
            prev_ref = _money_str(pay.refunded_amount)
            pay.refunded_amount = (pay.refunded_amount + payload.amount).quantize(Decimal("0.01"))
            try:
                add_finance_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="payment",
                    entity_id=pay.id,
                    student_id=pay.student_id,
                    action="overpayment_refunded",
                    previous_value={"refunded_amount": prev_ref},
                    new_value={"refunded_amount": _money_str(pay.refunded_amount)},
                    reason=payload.reason,
                )
                await db.flush()
            except DBAPIError as exc:
                raise_finance_conflict(exc, fallback_detail="Could not record overpayment refund.")
            await db.refresh(pay)
            return await self._build_payment_item(db, pay)

    # -----------------------------------------------------------------------
    # Receipts, Statements, Reports & Audit Trail
    # -----------------------------------------------------------------------

    async def list_receipts(
        self,
        *,
        tenant_ctx: TenantContext,
        student_id: UUID | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[FeeReceiptSummary], int]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            conds = [FeeReceipt.tenant_id == tenant_ctx.tenant_id]
            if student_id is not None:
                conds.append(FeeReceipt.student_id == student_id)
            total = int(
                (await db.execute(select(func.count(FeeReceipt.id)).where(*conds))).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        select(FeeReceipt)
                        .where(*conds)
                        .order_by(FeeReceipt.issued_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            return ([await self._build_receipt_summary(db, r) for r in rows], total)

    async def _compute_student_statement(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        student: Student,
        include_draft_invoices: bool,
    ) -> StudentFeeStatementResponse:
        app_name = (
            await db.execute(
                select(Applicant.full_name).where(
                    Applicant.tenant_id == tenant_id,
                    Applicant.id == student.applicant_id,
                )
            )
        ).scalar_one()
        stu_name = (student.preferred_name or str(app_name)).strip()

        assigns, _ = await self._list_student_assignments(
            db, tenant_id=tenant_id, student_id=student.id
        )
        inv_conds = [FeeInvoice.tenant_id == tenant_id, FeeInvoice.student_id == student.id]
        if not include_draft_invoices:
            inv_conds.append(FeeInvoice.status != "draft")
        inv_rows = (
            (
                await db.execute(
                    select(FeeInvoice).where(*inv_conds).order_by(FeeInvoice.due_date.asc())
                )
            )
            .scalars()
            .all()
        )
        inv_dtos = [await self._mgmt.build_invoice_dto(db, i) for i in inv_rows]

        pay_rows = (
            (
                await db.execute(
                    select(FeePayment)
                    .where(FeePayment.tenant_id == tenant_id, FeePayment.student_id == student.id)
                    .order_by(FeePayment.payment_date.desc(), FeePayment.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        pay_dtos = [await self._build_payment_item(db, p) for p in pay_rows]

        verified_pays = [p for p in pay_dtos if p.status == "verified"]
        pending_pays = [p for p in pay_dtos if p.status == "pending_verification"]
        other_pays = [p for p in pay_dtos if p.status in {"rejected", "reversed"}]

        rcp_rows = (
            (
                await db.execute(
                    select(FeeReceipt)
                    .where(FeeReceipt.tenant_id == tenant_id, FeeReceipt.student_id == student.id)
                    .order_by(FeeReceipt.issued_at.desc())
                )
            )
            .scalars()
            .all()
        )
        rcp_dtos = [await self._build_receipt_summary(db, r) for r in rcp_rows]

        buckets: dict[str, dict[str, Decimal]] = defaultdict(
            lambda: {
                "total_invoiced": Decimal("0.00"),
                "verified_paid": Decimal("0.00"),
                "pending_verification_amount": Decimal("0.00"),
                "unallocated_credit": Decimal("0.00"),
                "refunded_amount": Decimal("0.00"),
                "outstanding_balance": Decimal("0.00"),
                "overdue_balance": Decimal("0.00"),
            }
        )
        for inv in inv_dtos:
            if inv.status in {"issued", "partially_paid", "paid", "overdue"}:
                b = buckets[inv.currency]
                b["total_invoiced"] += inv.total_amount
                b["outstanding_balance"] += inv.outstanding_amount
                if inv.is_overdue:
                    b["overdue_balance"] += inv.outstanding_amount
        for p in verified_pays:
            b = buckets[p.currency]
            b["verified_paid"] += p.amount
            b["unallocated_credit"] += p.unallocated_amount
            b["refunded_amount"] += p.refunded_amount
        for p in pending_pays:
            buckets[p.currency]["pending_verification_amount"] += p.amount

        summaries = [
            CurrencySummaryItem(currency=curr, **vals) for curr, vals in sorted(buckets.items())
        ]
        return StudentFeeStatementResponse(
            student_id=student.id,
            student_number=student.student_number,
            student_name=stu_name,
            student_status=student.status,
            currency_summaries=summaries,
            assignments=assigns,
            invoices=inv_dtos,
            verified_payments=verified_pays,
            pending_payments=pending_pays,
            other_payments=other_pays,
            receipts=rcp_dtos,
        )

    async def _list_student_assignments(
        self, db: AsyncSession, *, tenant_id: UUID, student_id: UUID
    ):
        from app.modules.finance.models import StudentFeeAssignment

        rows = (
            (
                await db.execute(
                    select(StudentFeeAssignment)
                    .where(
                        StudentFeeAssignment.tenant_id == tenant_id,
                        StudentFeeAssignment.student_id == student_id,
                    )
                    .order_by(StudentFeeAssignment.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return ([await self._mgmt._build_assignment_item(db, r) for r in rows], len(rows))

    async def get_student_statement(
        self, *, tenant_ctx: TenantContext, student_id: UUID
    ) -> StudentFeeStatementResponse:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            student = (
                await db.execute(
                    select(Student).where(
                        Student.tenant_id == tenant_ctx.tenant_id,
                        Student.id == student_id,
                    )
                )
            ).scalar_one_or_none()
            if student is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="STUDENT_NOT_FOUND",
                    title="Student Not Found",
                    detail="Student record was not found in this institution.",
                )
            return await self._compute_student_statement(
                db,
                tenant_id=tenant_ctx.tenant_id,
                student=student,
                include_draft_invoices=True,
            )

    async def get_my_statement(
        self, *, identity: UserIdentity, tenant_ctx: TenantContext
    ) -> StudentFeeStatementResponse:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            student = await resolve_linked_student_for_self(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                db_manager=self._db_manager,
            )
            return await self._compute_student_statement(
                db,
                tenant_id=tenant_ctx.tenant_id,
                student=student,
                include_draft_invoices=False,
            )

    async def get_summary_report(
        self, *, tenant_ctx: TenantContext
    ) -> FinanceSummaryReportResponse:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            today = datetime.now(UTC).date()
            inv_rows = (
                (
                    await db.execute(
                        select(FeeInvoice).where(FeeInvoice.tenant_id == tenant_ctx.tenant_id)
                    )
                )
                .scalars()
                .all()
            )
            pay_rows = (
                (
                    await db.execute(
                        select(FeePayment).where(FeePayment.tenant_id == tenant_ctx.tenant_id)
                    )
                )
                .scalars()
                .all()
            )
            active_structures_count = int(
                (
                    await db.execute(
                        select(func.count(FeeStructure.id)).where(
                            FeeStructure.tenant_id == tenant_ctx.tenant_id,
                            FeeStructure.status == "active",
                        )
                    )
                ).scalar_one()
            )

            buckets: dict[str, dict[str, Decimal]] = defaultdict(
                lambda: {
                    "total_invoiced": Decimal("0.00"),
                    "verified_paid": Decimal("0.00"),
                    "pending_verification_amount": Decimal("0.00"),
                    "unallocated_credit": Decimal("0.00"),
                    "refunded_amount": Decimal("0.00"),
                    "outstanding_balance": Decimal("0.00"),
                    "overdue_balance": Decimal("0.00"),
                }
            )
            inv_counts: dict[str, int] = defaultdict(int)
            overdue_cnt = 0
            for inv in inv_rows:
                inv_counts[inv.status] += 1
                if inv.status in {"issued", "partially_paid", "paid", "overdue"}:
                    b = buckets[inv.currency]
                    b["total_invoiced"] += inv.total_amount
                    b["outstanding_balance"] += inv.outstanding_amount
                    if inv.outstanding_amount > Decimal("0.00") and inv.due_date < today:
                        b["overdue_balance"] += inv.outstanding_amount
                        overdue_cnt += 1

            pay_counts: dict[str, int] = defaultdict(int)
            for p in pay_rows:
                pay_counts[p.status] += 1
                b = buckets[p.currency]
                if p.status == "verified":
                    b["verified_paid"] += p.amount
                    b["unallocated_credit"] += (
                        p.amount - p.allocated_amount - p.refunded_amount
                    ).quantize(Decimal("0.01"))
                    b["refunded_amount"] += p.refunded_amount
                elif p.status == "pending_verification":
                    b["pending_verification_amount"] += p.amount

            summaries = [
                CurrencySummaryItem(currency=curr, **vals) for curr, vals in sorted(buckets.items())
            ]
            return FinanceSummaryReportResponse(
                currency_summaries=summaries,
                invoice_counts_by_status=dict(inv_counts),
                payment_counts_by_status=dict(pay_counts),
                overdue_invoice_count=overdue_cnt,
                active_fee_structures_count=active_structures_count,
            )

    async def list_audit_events(
        self,
        *,
        tenant_ctx: TenantContext,
        entity_type: FinanceEntityType | None = None,
        entity_id: UUID | None = None,
        student_id: UUID | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[FinanceAuditEventItem], int]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            conds = [FinanceAuditEvent.tenant_id == tenant_ctx.tenant_id]
            if entity_type is not None:
                conds.append(FinanceAuditEvent.entity_type == entity_type)
            if entity_id is not None:
                conds.append(FinanceAuditEvent.entity_id == entity_id)
            if student_id is not None:
                conds.append(FinanceAuditEvent.student_id == student_id)
            total = int(
                (
                    await db.execute(select(func.count(FinanceAuditEvent.id)).where(*conds))
                ).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        select(FinanceAuditEvent)
                        .where(*conds)
                        .order_by(FinanceAuditEvent.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            return (
                [
                    FinanceAuditEventItem(
                        id=r.id,
                        entity_type=r.entity_type,  # type: ignore[arg-type]
                        entity_id=r.entity_id,
                        student_id=r.student_id,
                        actor_user_id=r.actor_user_id,
                        action=r.action,
                        previous_value_json=r.previous_value_json,
                        new_value_json=r.new_value_json,
                        reason=r.reason,
                        correlation_id=r.correlation_id,
                        created_at=r.created_at,
                    )
                    for r in rows
                ],
                total,
            )
