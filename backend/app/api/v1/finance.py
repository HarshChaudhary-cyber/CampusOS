from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status

from app.modules.access.dependencies import (
    AuthorizedTenantContext,
    require_institutional_permission,
)
from app.modules.auth.dependencies import get_db_manager_required
from app.modules.finance.payments_service import FinancePaymentsService
from app.modules.finance.schemas import (
    CategoryStatus,
    FeeAssignmentCancelRequest,
    FeeAssignmentCreateRequest,
    FeeAssignmentItem,
    FeeAssignmentListResponse,
    FeeBulkAssignmentRequest,
    FeeBulkAssignmentResponse,
    FeeCategoryCreateRequest,
    FeeCategoryItem,
    FeeCategoryListResponse,
    FeeCategoryUpdateRequest,
    FeeInvoiceItem,
    FeeInvoiceListResponse,
    FeePaymentItem,
    FeePaymentListResponse,
    FeeReceiptListResponse,
    FeeStructureCreateRequest,
    FeeStructureItem,
    FeeStructureListResponse,
    FeeStructureStatus,
    FeeStructureUpdateRequest,
    FinanceAuditEventListResponse,
    FinanceEntityType,
    FinancePolicyItem,
    FinancePolicyUpdateRequest,
    FinanceSummaryReportResponse,
    InvoiceAdjustRequest,
    InvoiceCancelRequest,
    InvoiceCreateRequest,
    InvoiceIssueRequest,
    InvoiceStatus,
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

router = APIRouter(prefix="/finance", tags=["finance"])

_DEP_CATEGORY_VIEW = Depends(require_institutional_permission("finance.category.view"))
_DEP_CATEGORY_MANAGE = Depends(
    require_institutional_permission("finance.category.manage", require_csrf=True)
)
_DEP_STRUCTURE_VIEW = Depends(require_institutional_permission("finance.structure.view"))
_DEP_STRUCTURE_MANAGE = Depends(
    require_institutional_permission("finance.structure.manage", require_csrf=True)
)
_DEP_ASSIGN_VIEW = Depends(require_institutional_permission("finance.assignment.view"))
_DEP_ASSIGN_MANAGE = Depends(
    require_institutional_permission("finance.assignment.manage", require_csrf=True)
)
_DEP_INVOICE_VIEW = Depends(require_institutional_permission("finance.invoice.view"))
_DEP_INVOICE_MANAGE = Depends(
    require_institutional_permission("finance.invoice.manage", require_csrf=True)
)
_DEP_INVOICE_ISSUE = Depends(
    require_institutional_permission("finance.invoice.issue", require_csrf=True)
)
_DEP_INVOICE_ADJUST = Depends(
    require_institutional_permission("finance.invoice.adjust", require_csrf=True)
)
_DEP_PAYMENT_VIEW = Depends(require_institutional_permission("finance.payment.view"))
_DEP_PAYMENT_RECORD = Depends(
    require_institutional_permission("finance.payment.record", require_csrf=True)
)
_DEP_PAYMENT_VERIFY = Depends(
    require_institutional_permission("finance.payment.verify", require_csrf=True)
)
_DEP_PAYMENT_REVERSE = Depends(
    require_institutional_permission("finance.payment.reverse", require_csrf=True)
)
_DEP_RECEIPT_VIEW = Depends(require_institutional_permission("finance.receipt.view"))
_DEP_REPORT_VIEW = Depends(require_institutional_permission("finance.report.view"))
_DEP_POLICY_MANAGE = Depends(
    require_institutional_permission("finance.policy.manage", require_csrf=True)
)
_DEP_SELF_VIEW = Depends(require_institutional_permission("finance.self.view", allow_subscope=True))


# ---------------------------------------------------------------------------
# Policy Configuration
# ---------------------------------------------------------------------------


@router.get("/policy", response_model=FinancePolicyItem)
async def get_finance_policy(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_REPORT_VIEW],
) -> FinancePolicyItem:
    service = FinanceManagementService(get_db_manager_required(request))
    return await service.get_policy(tenant_ctx=authz.tenant_ctx)


@router.put("/policy", response_model=FinancePolicyItem)
async def upsert_finance_policy(
    request: Request,
    payload: FinancePolicyUpdateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_POLICY_MANAGE],
) -> FinancePolicyItem:
    service = FinanceManagementService(get_db_manager_required(request))
    return await service.upsert_policy(
        identity=authz.identity, tenant_ctx=authz.tenant_ctx, payload=payload
    )


# ---------------------------------------------------------------------------
# Fee Categories
# ---------------------------------------------------------------------------


@router.get("/categories", response_model=FeeCategoryListResponse)
async def list_fee_categories(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_CATEGORY_VIEW],
    status_filter: Annotated[CategoryStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> FeeCategoryListResponse:
    service = FinanceManagementService(get_db_manager_required(request))
    items, total = await service.list_categories(
        tenant_ctx=authz.tenant_ctx, status_filter=status_filter, limit=limit, offset=offset
    )
    return FeeCategoryListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post("/categories", response_model=FeeCategoryItem, status_code=status.HTTP_201_CREATED)
async def create_fee_category(
    request: Request,
    payload: FeeCategoryCreateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_CATEGORY_MANAGE],
) -> FeeCategoryItem:
    service = FinanceManagementService(get_db_manager_required(request))
    return await service.create_category(
        identity=authz.identity, tenant_ctx=authz.tenant_ctx, payload=payload
    )


@router.patch("/categories/{category_id}", response_model=FeeCategoryItem)
async def update_fee_category(
    request: Request,
    category_id: UUID,
    payload: FeeCategoryUpdateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_CATEGORY_MANAGE],
) -> FeeCategoryItem:
    service = FinanceManagementService(get_db_manager_required(request))
    return await service.update_category(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        category_id=category_id,
        payload=payload,
    )


# ---------------------------------------------------------------------------
# Fee Structures
# ---------------------------------------------------------------------------


@router.get("/fee-structures", response_model=FeeStructureListResponse)
async def list_fee_structures(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_STRUCTURE_VIEW],
    academic_year_id: Annotated[UUID | None, Query()] = None,
    program_id: Annotated[UUID | None, Query()] = None,
    fee_category_id: Annotated[UUID | None, Query()] = None,
    status_filter: Annotated[FeeStructureStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> FeeStructureListResponse:
    service = FinanceManagementService(get_db_manager_required(request))
    items, total = await service.list_structures(
        tenant_ctx=authz.tenant_ctx,
        academic_year_id=academic_year_id,
        program_id=program_id,
        fee_category_id=fee_category_id,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )
    return FeeStructureListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post(
    "/fee-structures", response_model=FeeStructureItem, status_code=status.HTTP_201_CREATED
)
async def create_fee_structure(
    request: Request,
    payload: FeeStructureCreateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_STRUCTURE_MANAGE],
) -> FeeStructureItem:
    service = FinanceManagementService(get_db_manager_required(request))
    return await service.create_structure(
        identity=authz.identity, tenant_ctx=authz.tenant_ctx, payload=payload
    )


@router.patch("/fee-structures/{structure_id}", response_model=FeeStructureItem)
async def update_fee_structure(
    request: Request,
    structure_id: UUID,
    payload: FeeStructureUpdateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_STRUCTURE_MANAGE],
) -> FeeStructureItem:
    service = FinanceManagementService(get_db_manager_required(request))
    return await service.update_structure(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        structure_id=structure_id,
        payload=payload,
    )


# ---------------------------------------------------------------------------
# Student Fee Assignments
# ---------------------------------------------------------------------------


@router.get("/assignments", response_model=FeeAssignmentListResponse)
async def list_fee_assignments(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_ASSIGN_VIEW],
    student_id: Annotated[UUID | None, Query()] = None,
    fee_structure_id: Annotated[UUID | None, Query()] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> FeeAssignmentListResponse:
    service = FinanceManagementService(get_db_manager_required(request))
    items, total = await service.list_assignments(
        tenant_ctx=authz.tenant_ctx,
        student_id=student_id,
        fee_structure_id=fee_structure_id,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )
    return FeeAssignmentListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post("/assignments", response_model=FeeAssignmentItem, status_code=status.HTTP_201_CREATED)
async def create_fee_assignment(
    request: Request,
    payload: FeeAssignmentCreateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_ASSIGN_MANAGE],
) -> FeeAssignmentItem:
    service = FinanceManagementService(get_db_manager_required(request))
    return await service.create_assignment(
        identity=authz.identity, tenant_ctx=authz.tenant_ctx, payload=payload
    )


@router.post("/assignments/bulk", response_model=FeeBulkAssignmentResponse)
async def bulk_assign_fees(
    request: Request,
    payload: FeeBulkAssignmentRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_ASSIGN_MANAGE],
) -> FeeBulkAssignmentResponse:
    service = FinanceManagementService(get_db_manager_required(request))
    return await service.bulk_assign(
        identity=authz.identity, tenant_ctx=authz.tenant_ctx, payload=payload
    )


@router.post("/assignments/{assignment_id}/cancel", response_model=FeeAssignmentItem)
async def cancel_or_waive_fee_assignment(
    request: Request,
    assignment_id: UUID,
    payload: FeeAssignmentCancelRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_ASSIGN_MANAGE],
) -> FeeAssignmentItem:
    service = FinanceManagementService(get_db_manager_required(request))
    return await service.cancel_or_waive_assignment(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        assignment_id=assignment_id,
        payload=payload,
    )


# ---------------------------------------------------------------------------
# Invoices
# ---------------------------------------------------------------------------


@router.get("/invoices", response_model=FeeInvoiceListResponse)
async def list_fee_invoices(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_INVOICE_VIEW],
    student_id: Annotated[UUID | None, Query()] = None,
    status_filter: Annotated[InvoiceStatus | None, Query(alias="status")] = None,
    overdue_only: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> FeeInvoiceListResponse:
    service = FinanceManagementService(get_db_manager_required(request))
    items, total = await service.list_invoices(
        tenant_ctx=authz.tenant_ctx,
        student_id=student_id,
        status_filter=status_filter,
        overdue_only=overdue_only,
        limit=limit,
        offset=offset,
    )
    return FeeInvoiceListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post("/invoices", response_model=FeeInvoiceItem, status_code=status.HTTP_201_CREATED)
async def create_fee_invoice(
    request: Request,
    payload: InvoiceCreateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_INVOICE_MANAGE],
) -> FeeInvoiceItem:
    if payload.issue_immediately:
        # Enforce issue permission in addition to invoice manage when issuing immediately
        has_issue = "finance.invoice.issue" in authz.identity.permissions
        if not has_issue:
            from app.core.errors import CampusOSError

            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="INSUFFICIENT_PERMISSION",
                title="Forbidden",
                detail="Missing required permission 'finance.invoice.issue' for immediate issue.",
            )
    service = FinanceManagementService(get_db_manager_required(request))
    return await service.create_invoice(
        identity=authz.identity, tenant_ctx=authz.tenant_ctx, payload=payload
    )


@router.get("/invoices/{invoice_id}", response_model=FeeInvoiceItem)
async def get_fee_invoice(
    request: Request,
    invoice_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_INVOICE_VIEW],
) -> FeeInvoiceItem:
    service = FinanceManagementService(get_db_manager_required(request))
    return await service.get_invoice(tenant_ctx=authz.tenant_ctx, invoice_id=invoice_id)


@router.post("/invoices/{invoice_id}/issue", response_model=FeeInvoiceItem)
async def issue_fee_invoice(
    request: Request,
    invoice_id: UUID,
    payload: InvoiceIssueRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_INVOICE_ISSUE],
) -> FeeInvoiceItem:
    service = FinanceManagementService(get_db_manager_required(request))
    return await service.issue_invoice(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        invoice_id=invoice_id,
        payload=payload,
    )


@router.post("/invoices/{invoice_id}/adjust", response_model=FeeInvoiceItem)
async def adjust_fee_invoice(
    request: Request,
    invoice_id: UUID,
    payload: InvoiceAdjustRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_INVOICE_ADJUST],
) -> FeeInvoiceItem:
    service = FinanceManagementService(get_db_manager_required(request))
    return await service.adjust_invoice(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        invoice_id=invoice_id,
        payload=payload,
    )


@router.post("/invoices/{invoice_id}/cancel", response_model=FeeInvoiceItem)
async def cancel_fee_invoice(
    request: Request,
    invoice_id: UUID,
    payload: InvoiceCancelRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_INVOICE_ADJUST],
) -> FeeInvoiceItem:
    service = FinanceManagementService(get_db_manager_required(request))
    return await service.cancel_invoice(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        invoice_id=invoice_id,
        payload=payload,
    )


# ---------------------------------------------------------------------------
# Payments, Verification, Allocation, Reversals & Receipts
# ---------------------------------------------------------------------------


@router.get("/payments", response_model=FeePaymentListResponse)
async def list_fee_payments(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_PAYMENT_VIEW],
    student_id: Annotated[UUID | None, Query()] = None,
    status_filter: Annotated[PaymentStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> FeePaymentListResponse:
    service = FinancePaymentsService(get_db_manager_required(request))
    items, total = await service.list_payments(
        tenant_ctx=authz.tenant_ctx,
        student_id=student_id,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )
    return FeePaymentListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post("/payments", response_model=FeePaymentItem, status_code=status.HTTP_201_CREATED)
async def record_fee_payment(
    request: Request,
    payload: PaymentRecordRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_PAYMENT_RECORD],
) -> FeePaymentItem:
    service = FinancePaymentsService(get_db_manager_required(request))
    return await service.record_payment(
        identity=authz.identity, tenant_ctx=authz.tenant_ctx, payload=payload
    )


@router.post("/payments/{payment_id}/verify", response_model=FeePaymentItem)
async def verify_fee_payment(
    request: Request,
    payment_id: UUID,
    payload: PaymentVerifyRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_PAYMENT_VERIFY],
) -> FeePaymentItem:
    service = FinancePaymentsService(get_db_manager_required(request))
    return await service.verify_payment(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payment_id=payment_id,
        payload=payload,
    )


@router.post("/payments/{payment_id}/allocate", response_model=FeePaymentItem)
async def allocate_verified_fee_payment(
    request: Request,
    payment_id: UUID,
    payload: PaymentAllocateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_PAYMENT_VERIFY],
) -> FeePaymentItem:
    service = FinancePaymentsService(get_db_manager_required(request))
    return await service.allocate_verified_payment(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payment_id=payment_id,
        payload=payload,
    )


@router.post("/payments/{payment_id}/reject", response_model=FeePaymentItem)
async def reject_fee_payment(
    request: Request,
    payment_id: UUID,
    payload: PaymentRejectRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_PAYMENT_VERIFY],
) -> FeePaymentItem:
    service = FinancePaymentsService(get_db_manager_required(request))
    return await service.reject_payment(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payment_id=payment_id,
        payload=payload,
    )


@router.post("/payments/{payment_id}/reverse", response_model=FeePaymentItem)
async def reverse_fee_payment(
    request: Request,
    payment_id: UUID,
    payload: PaymentReverseRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_PAYMENT_REVERSE],
) -> FeePaymentItem:
    service = FinancePaymentsService(get_db_manager_required(request))
    return await service.reverse_payment(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payment_id=payment_id,
        payload=payload,
    )


@router.post("/payments/{payment_id}/refund-overpayment", response_model=FeePaymentItem)
async def refund_payment_overpayment(
    request: Request,
    payment_id: UUID,
    payload: PaymentRefundOverpaymentRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_PAYMENT_REVERSE],
) -> FeePaymentItem:
    service = FinancePaymentsService(get_db_manager_required(request))
    return await service.refund_overpayment(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payment_id=payment_id,
        payload=payload,
    )


@router.get("/receipts", response_model=FeeReceiptListResponse)
async def list_fee_receipts(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_RECEIPT_VIEW],
    student_id: Annotated[UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> FeeReceiptListResponse:
    service = FinancePaymentsService(get_db_manager_required(request))
    items, total = await service.list_receipts(
        tenant_ctx=authz.tenant_ctx, student_id=student_id, limit=limit, offset=offset
    )
    return FeeReceiptListResponse(items=items, total=total, limit=limit, offset=offset)


# ---------------------------------------------------------------------------
# Statements, Summary Reports & Audit Events
# ---------------------------------------------------------------------------


@router.get("/my/statement", response_model=StudentFeeStatementResponse)
async def get_my_fee_statement(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_SELF_VIEW],
) -> StudentFeeStatementResponse:
    service = FinancePaymentsService(get_db_manager_required(request))
    return await service.get_my_statement(identity=authz.identity, tenant_ctx=authz.tenant_ctx)


@router.get("/students/{student_id}/statement", response_model=StudentFeeStatementResponse)
async def get_student_fee_statement(
    request: Request,
    student_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_REPORT_VIEW],
) -> StudentFeeStatementResponse:
    service = FinancePaymentsService(get_db_manager_required(request))
    return await service.get_student_statement(tenant_ctx=authz.tenant_ctx, student_id=student_id)


@router.get("/reports/summary", response_model=FinanceSummaryReportResponse)
async def get_finance_summary_report(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_REPORT_VIEW],
) -> FinanceSummaryReportResponse:
    service = FinancePaymentsService(get_db_manager_required(request))
    return await service.get_summary_report(tenant_ctx=authz.tenant_ctx)


@router.get("/audit-events", response_model=FinanceAuditEventListResponse)
async def list_finance_audit_events(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_REPORT_VIEW],
    entity_type: Annotated[FinanceEntityType | None, Query()] = None,
    entity_id: Annotated[UUID | None, Query()] = None,
    student_id: Annotated[UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> FinanceAuditEventListResponse:
    service = FinancePaymentsService(get_db_manager_required(request))
    items, total = await service.list_audit_events(
        tenant_ctx=authz.tenant_ctx,
        entity_type=entity_type,
        entity_id=entity_id,
        student_id=student_id,
        limit=limit,
        offset=offset,
    )
    return FinanceAuditEventListResponse(items=items, total=total, limit=limit, offset=offset)
