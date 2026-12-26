from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

FinanceEntityType = Literal[
    "policy",
    "category",
    "fee_structure",
    "assignment",
    "invoice",
    "payment",
    "allocation",
    "receipt",
]
CategoryStatus = Literal["active", "inactive"]
FeeStructureStatus = Literal["draft", "active", "archived"]
AssignmentStatus = Literal["assigned", "invoiced", "waived", "cancelled"]
InvoiceStatus = Literal["draft", "issued", "partially_paid", "paid", "overdue", "cancelled"]
AdjustmentType = Literal["waiver", "discount", "late_fee", "correction"]
PaymentMethod = Literal[
    "cash",
    "bank_transfer",
    "card_external",
    "upi_external",
    "cheque",
    "other_manual",
]
PaymentStatus = Literal["pending_verification", "verified", "rejected", "reversed"]
AllocationStatus = Literal["active", "reversed"]
ReceiptStatus = Literal["issued", "reversed"]


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _clean_code(value: str) -> str:
    cleaned = value.strip().upper()
    if not cleaned:
        raise ValueError("Code must not be empty.")
    return cleaned


def _validate_currency(value: str) -> str:
    cleaned = value.strip().upper()
    if len(cleaned) != 3 or not cleaned.isalpha():
        raise ValueError("Currency must be a valid 3-letter ISO-4217 uppercase code (e.g. INR).")
    return cleaned


def _validate_money_scale(
    value: Decimal, *, allow_zero: bool, allow_negative: bool = False
) -> Decimal:
    if not value.is_finite():
        raise ValueError("Monetary amount must be finite.")
    exp = value.as_tuple().exponent
    if isinstance(exp, int) and exp < -2:
        raise ValueError("Monetary amount supports at most 2 decimal places (no silent rounding).")
    if not allow_negative and value < Decimal("0"):
        raise ValueError("Monetary amount must not be negative.")
    if not allow_zero and not allow_negative and value <= Decimal("0"):
        raise ValueError("Monetary amount must be greater than zero.")
    return value.quantize(Decimal("0.01"))


# ---------------------------------------------------------------------------
# Policy & Counter / Pagination Shared
# ---------------------------------------------------------------------------


class FinancePolicyUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_currency: str = Field(default="INR", min_length=3, max_length=12)
    allow_self_payment_verification: bool = False

    @field_validator("default_currency")
    @classmethod
    def _val_currency(cls, v: str) -> str:
        return _validate_currency(v)


class FinancePolicyItem(BaseModel):
    tenant_id: UUID
    default_currency: str
    allow_self_payment_verification: bool
    updated_by_user_id: UUID | None = None
    updated_at: datetime | None = None


# ---------------------------------------------------------------------------
# Fee Categories
# ---------------------------------------------------------------------------


class FeeCategoryCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=2, max_length=32)
    name: str = Field(min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    is_mandatory_default: bool = True

    @field_validator("code")
    @classmethod
    def _val_code(cls, v: str) -> str:
        return _clean_code(v)

    @field_validator("name")
    @classmethod
    def _val_name(cls, v: str) -> str:
        cleaned = _clean_text(v)
        if not cleaned or len(cleaned) < 2:
            raise ValueError("Category name must be at least 2 characters.")
        return cleaned

    @field_validator("description")
    @classmethod
    def _val_desc(cls, v: str | None) -> str | None:
        return _clean_text(v)


class FeeCategoryUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    is_mandatory_default: bool | None = None
    status: CategoryStatus | None = None

    @field_validator("name")
    @classmethod
    def _val_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = _clean_text(v)
        if not cleaned or len(cleaned) < 2:
            raise ValueError("Category name must be at least 2 characters.")
        return cleaned

    @field_validator("description")
    @classmethod
    def _val_desc(cls, v: str | None) -> str | None:
        return _clean_text(v)


class FeeCategoryItem(BaseModel):
    id: UUID
    code: str
    name: str
    description: str | None = None
    is_mandatory_default: bool
    status: CategoryStatus
    created_at: datetime
    updated_at: datetime


class FeeCategoryListResponse(BaseModel):
    items: list[FeeCategoryItem]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Fee Structures
# ---------------------------------------------------------------------------


class FeeStructureCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fee_category_id: UUID
    academic_year_id: UUID
    academic_term_id: UUID | None = None
    program_id: UUID | None = None
    name: str = Field(min_length=2, max_length=160)
    description: str | None = Field(default=None, max_length=1000)
    currency: str | None = Field(default=None, min_length=3, max_length=12)
    amount: Decimal
    effective_from: date
    effective_to: date | None = None
    is_mandatory: bool = True
    activate: bool = False

    @field_validator("name")
    @classmethod
    def _val_name(cls, v: str) -> str:
        cleaned = _clean_text(v)
        if not cleaned or len(cleaned) < 2:
            raise ValueError("Fee structure name must be at least 2 characters.")
        return cleaned

    @field_validator("description")
    @classmethod
    def _val_desc(cls, v: str | None) -> str | None:
        return _clean_text(v)

    @field_validator("currency")
    @classmethod
    def _val_currency(cls, v: str | None) -> str | None:
        return _validate_currency(v) if v is not None else None

    @field_validator("amount")
    @classmethod
    def _val_amount(cls, v: Decimal) -> Decimal:
        return _validate_money_scale(v, allow_zero=True)

    @model_validator(mode="after")
    def _val_dates(self) -> "FeeStructureCreateRequest":
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("effective_to must not be earlier than effective_from.")
        return self


class FeeStructureUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=160)
    description: str | None = Field(default=None, max_length=1000)
    amount: Decimal | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    clear_effective_to: bool = False
    is_mandatory: bool | None = None
    status: FeeStructureStatus | None = None

    @field_validator("name")
    @classmethod
    def _val_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = _clean_text(v)
        if not cleaned or len(cleaned) < 2:
            raise ValueError("Fee structure name must be at least 2 characters.")
        return cleaned

    @field_validator("description")
    @classmethod
    def _val_desc(cls, v: str | None) -> str | None:
        return _clean_text(v)

    @field_validator("amount")
    @classmethod
    def _val_amount(cls, v: Decimal | None) -> Decimal | None:
        return _validate_money_scale(v, allow_zero=True) if v is not None else None


class FeeStructureItem(BaseModel):
    id: UUID
    fee_category_id: UUID
    category_code: str
    category_name: str
    academic_year_id: UUID
    academic_year_code: str
    academic_year_name: str
    academic_term_id: UUID | None = None
    academic_term_code: str | None = None
    program_id: UUID | None = None
    program_code: str | None = None
    program_name: str | None = None
    name: str
    description: str | None = None
    currency: str
    amount: Decimal
    effective_from: date
    effective_to: date | None = None
    is_mandatory: bool
    status: FeeStructureStatus
    created_at: datetime
    updated_at: datetime


class FeeStructureListResponse(BaseModel):
    items: list[FeeStructureItem]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Student Fee Assignments
# ---------------------------------------------------------------------------


class FeeAssignmentCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: UUID
    fee_structure_id: UUID
    due_date: date | None = None
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("notes")
    @classmethod
    def _val_notes(cls, v: str | None) -> str | None:
        return _clean_text(v)


class FeeBulkAssignmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fee_structure_id: UUID
    program_id: UUID | None = None
    academic_year_id: UUID | None = None
    academic_term_id: UUID | None = None
    cohort_label: str | None = Field(default=None, max_length=32)
    student_ids: list[UUID] | None = None
    due_date: date | None = None
    notes: str | None = Field(default=None, max_length=1000)
    dry_run: bool = False

    @field_validator("cohort_label", "notes")
    @classmethod
    def _val_txt(cls, v: str | None) -> str | None:
        return _clean_text(v)


class FeeAssignmentItem(BaseModel):
    id: UUID
    student_id: UUID
    student_number: str
    student_name: str
    student_academic_association_id: UUID
    fee_structure_id: UUID
    fee_category_id: UUID
    academic_year_id: UUID
    academic_term_id: UUID | None = None
    program_id: UUID | None = None
    program_code: str | None = None
    structure_name_snapshot: str
    category_code_snapshot: str
    currency: str
    amount_snapshot: Decimal
    due_date: date | None = None
    status: AssignmentStatus
    bulk_batch_id: UUID | None = None
    notes: str | None = None
    created_at: datetime
    updated_at: datetime


class BulkAssignmentExclusion(BaseModel):
    student_id: UUID
    student_number: str
    student_name: str
    reason: str


class FeeBulkAssignmentResponse(BaseModel):
    fee_structure_id: UUID
    dry_run: bool
    bulk_batch_id: UUID | None = None
    assigned_count: int
    excluded_count: int
    assigned: list[FeeAssignmentItem]
    excluded: list[BulkAssignmentExclusion]


class FeeAssignmentListResponse(BaseModel):
    items: list[FeeAssignmentItem]
    total: int
    limit: int
    offset: int


class FeeAssignmentCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["waived", "cancelled"] = "cancelled"
    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _val_reason(cls, v: str) -> str:
        cleaned = _clean_text(v)
        if not cleaned or len(cleaned) < 5:
            raise ValueError("Reason must be at least 5 characters.")
        return cleaned


# ---------------------------------------------------------------------------
# Invoices, Items & Adjustments
# ---------------------------------------------------------------------------


class InvoiceManualItemInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fee_category_id: UUID
    description: str = Field(min_length=2, max_length=240)
    quantity: int = Field(default=1, ge=1, le=100)
    unit_amount: Decimal

    @field_validator("description")
    @classmethod
    def _val_desc(cls, v: str) -> str:
        cleaned = _clean_text(v)
        if not cleaned or len(cleaned) < 2:
            raise ValueError("Description must be at least 2 characters.")
        return cleaned

    @field_validator("unit_amount")
    @classmethod
    def _val_amount(cls, v: Decimal) -> Decimal:
        return _validate_money_scale(v, allow_zero=True)


class InvoiceCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: UUID
    due_date: date
    academic_year_id: UUID | None = None
    academic_term_id: UUID | None = None
    program_id: UUID | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=12)
    assignment_ids: list[UUID] = Field(default_factory=list)
    items: list[InvoiceManualItemInput] = Field(default_factory=list)
    notes: str | None = Field(default=None, max_length=1000)
    issue_immediately: bool = False
    issue_date: date | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)

    @field_validator("currency")
    @classmethod
    def _val_currency(cls, v: str | None) -> str | None:
        return _validate_currency(v) if v is not None else None

    @field_validator("notes", "idempotency_key")
    @classmethod
    def _val_txt(cls, v: str | None) -> str | None:
        return _clean_text(v)

    @model_validator(mode="after")
    def _val_non_empty(self) -> "InvoiceCreateRequest":
        if not self.assignment_ids and not self.items:
            raise ValueError("At least one fee assignment or manual charge line item is required.")
        return self


class InvoiceIssueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issue_date: date | None = None


class InvoiceAdjustRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adjustment_type: AdjustmentType
    amount: Decimal
    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("amount")
    @classmethod
    def _val_amount(cls, v: Decimal) -> Decimal:
        cleaned = _validate_money_scale(v, allow_zero=False, allow_negative=True)
        if cleaned == Decimal("0.00"):
            raise ValueError("Adjustment amount must be non-zero.")
        return cleaned

    @field_validator("reason")
    @classmethod
    def _val_reason(cls, v: str) -> str:
        cleaned = _clean_text(v)
        if not cleaned or len(cleaned) < 5:
            raise ValueError("Adjustment reason must be at least 5 characters.")
        return cleaned


class InvoiceCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _val_reason(cls, v: str) -> str:
        cleaned = _clean_text(v)
        if not cleaned or len(cleaned) < 5:
            raise ValueError("Cancellation reason must be at least 5 characters.")
        return cleaned


class FeeInvoiceItemDTO(BaseModel):
    id: UUID
    student_fee_assignment_id: UUID | None = None
    fee_category_id: UUID
    category_code_snapshot: str
    category_name_snapshot: str
    description_snapshot: str
    currency: str
    quantity: int
    unit_amount: Decimal
    line_total: Decimal


class FeeInvoiceAdjustmentDTO(BaseModel):
    id: UUID
    adjustment_type: AdjustmentType
    currency: str
    amount: Decimal
    reason: str
    created_by_user_id: UUID | None = None
    created_at: datetime


class FeeInvoiceItem(BaseModel):
    id: UUID
    invoice_number: str | None = None
    student_id: UUID
    student_number: str
    student_name: str
    academic_year_id: UUID | None = None
    academic_term_id: UUID | None = None
    program_id: UUID | None = None
    program_code: str | None = None
    issue_date: date | None = None
    due_date: date
    is_overdue: bool = False
    currency: str
    subtotal_amount: Decimal
    adjustment_amount: Decimal
    total_amount: Decimal
    paid_amount: Decimal
    outstanding_amount: Decimal
    status: InvoiceStatus
    notes: str | None = None
    issued_at: datetime | None = None
    cancelled_at: datetime | None = None
    cancellation_reason: str | None = None
    items: list[FeeInvoiceItemDTO] = Field(default_factory=list)
    adjustments: list[FeeInvoiceAdjustmentDTO] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class FeeInvoiceListResponse(BaseModel):
    items: list[FeeInvoiceItem]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Payments, Allocations & Receipts
# ---------------------------------------------------------------------------


class PaymentAllocationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    invoice_id: UUID
    amount: Decimal

    @field_validator("amount")
    @classmethod
    def _val_amount(cls, v: Decimal) -> Decimal:
        return _validate_money_scale(v, allow_zero=False)


class PaymentRecordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: UUID
    currency: str | None = Field(default=None, min_length=3, max_length=12)
    amount: Decimal
    payment_date: date
    payment_method: PaymentMethod
    external_reference: str | None = Field(default=None, max_length=128)
    target_invoice_id: UUID | None = None
    payer_name: str | None = Field(default=None, max_length=160)
    notes: str | None = Field(default=None, max_length=1000)
    idempotency_key: str | None = Field(default=None, max_length=128)

    @field_validator("currency")
    @classmethod
    def _val_currency(cls, v: str | None) -> str | None:
        return _validate_currency(v) if v is not None else None

    @field_validator("amount")
    @classmethod
    def _val_amount(cls, v: Decimal) -> Decimal:
        return _validate_money_scale(v, allow_zero=False)

    @field_validator("external_reference", "payer_name", "notes", "idempotency_key")
    @classmethod
    def _val_txt(cls, v: str | None) -> str | None:
        return _clean_text(v)

    @model_validator(mode="after")
    def _val_ref(self) -> "PaymentRecordRequest":
        if (
            self.payment_method in {"bank_transfer", "card_external", "upi_external", "cheque"}
            and not self.external_reference
        ):
            raise ValueError(
                f"external_reference is required for payment_method '{self.payment_method}'."
            )
        return self


class PaymentVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verification_note: str | None = Field(default=None, max_length=1000)
    allocations: list[PaymentAllocationInput] | None = None
    auto_allocate: bool = True

    @field_validator("verification_note")
    @classmethod
    def _val_note(cls, v: str | None) -> str | None:
        return _clean_text(v)


class PaymentAllocateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allocations: list[PaymentAllocationInput] = Field(min_length=1)


class PaymentRejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _val_reason(cls, v: str) -> str:
        cleaned = _clean_text(v)
        if not cleaned or len(cleaned) < 5:
            raise ValueError("Rejection reason must be at least 5 characters.")
        return cleaned


class PaymentReverseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _val_reason(cls, v: str) -> str:
        cleaned = _clean_text(v)
        if not cleaned or len(cleaned) < 5:
            raise ValueError("Reversal reason must be at least 5 characters.")
        return cleaned


class PaymentRefundOverpaymentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: Decimal
    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("amount")
    @classmethod
    def _val_amount(cls, v: Decimal) -> Decimal:
        return _validate_money_scale(v, allow_zero=False)

    @field_validator("reason")
    @classmethod
    def _val_reason(cls, v: str) -> str:
        cleaned = _clean_text(v)
        if not cleaned or len(cleaned) < 5:
            raise ValueError("Refund reason must be at least 5 characters.")
        return cleaned


class FeeAllocationItem(BaseModel):
    id: UUID
    payment_id: UUID
    invoice_id: UUID
    invoice_number: str | None = None
    currency: str
    amount: Decimal
    status: AllocationStatus
    created_at: datetime
    reversed_at: datetime | None = None
    reversal_reason: str | None = None


class FeeReceiptSummary(BaseModel):
    id: UUID
    receipt_number: str
    payment_id: UUID
    student_id: UUID
    student_number: str
    student_name: str
    currency: str
    amount: Decimal
    payment_method: PaymentMethod
    payment_date: date
    external_reference: str | None = None
    status: ReceiptStatus
    issued_at: datetime
    reversed_at: datetime | None = None
    reversal_reason: str | None = None
    notice: str = (
        "Institutional acknowledgment of verified manual payment record; "
        "not a statutory tax invoice or bank gateway confirmation."
    )


class FeeReceiptListResponse(BaseModel):
    items: list[FeeReceiptSummary]
    total: int
    limit: int
    offset: int


class FeePaymentItem(BaseModel):
    id: UUID
    student_id: UUID
    student_number: str
    student_name: str
    target_invoice_id: UUID | None = None
    currency: str
    amount: Decimal
    allocated_amount: Decimal
    refunded_amount: Decimal
    unallocated_amount: Decimal
    payment_date: date
    payment_method: PaymentMethod
    external_reference: str | None = None
    payer_name: str | None = None
    notes: str | None = None
    status: PaymentStatus
    recorded_by_user_id: UUID
    verified_by_user_id: UUID | None = None
    verified_at: datetime | None = None
    verification_note: str | None = None
    rejection_reason: str | None = None
    reversed_by_user_id: UUID | None = None
    reversed_at: datetime | None = None
    reversal_reason: str | None = None
    receipt: FeeReceiptSummary | None = None
    allocations: list[FeeAllocationItem] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class FeePaymentListResponse(BaseModel):
    items: list[FeePaymentItem]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Statements, Reports & Audit Events
# ---------------------------------------------------------------------------


class CurrencySummaryItem(BaseModel):
    currency: str
    total_invoiced: Decimal
    verified_paid: Decimal
    pending_verification_amount: Decimal
    unallocated_credit: Decimal
    refunded_amount: Decimal
    outstanding_balance: Decimal
    overdue_balance: Decimal


class StudentFeeStatementResponse(BaseModel):
    student_id: UUID
    student_number: str
    student_name: str
    student_status: str
    currency_summaries: list[CurrencySummaryItem]
    assignments: list[FeeAssignmentItem]
    invoices: list[FeeInvoiceItem]
    verified_payments: list[FeePaymentItem]
    pending_payments: list[FeePaymentItem]
    other_payments: list[FeePaymentItem]
    receipts: list[FeeReceiptSummary]


class FinanceSummaryReportResponse(BaseModel):
    currency_summaries: list[CurrencySummaryItem]
    invoice_counts_by_status: dict[str, int]
    payment_counts_by_status: dict[str, int]
    overdue_invoice_count: int
    active_fee_structures_count: int


class FinanceAuditEventItem(BaseModel):
    id: UUID
    entity_type: FinanceEntityType
    entity_id: UUID
    student_id: UUID | None = None
    actor_user_id: UUID | None = None
    action: str
    previous_value_json: dict[str, object] | None = None
    new_value_json: dict[str, object] | None = None
    reason: str | None = None
    correlation_id: str | None = None
    created_at: datetime


class FinanceAuditEventListResponse(BaseModel):
    items: list[FinanceAuditEventItem]
    total: int
    limit: int
    offset: int
