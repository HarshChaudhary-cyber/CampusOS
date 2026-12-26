import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID, ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

from app.database.base import Base, TimestampMixin


class _PgXid8(UserDefinedType):
    """PostgreSQL 64-bit transaction ID type (`xid8`) used for audit provenance."""

    cache_ok = True

    def get_col_spec(self, **kw: object) -> str:
        return "xid8"


class FinancePolicy(Base, TimestampMixin):
    """
    Tenant-scoped finance & fee configuration policy (`finance_policies` table).

    Controls default currency code and explicit maker-checker override policy
    (`allow_self_payment_verification` defaults to `false`).
    """

    __tablename__ = "finance_policies"
    __table_args__ = (
        UniqueConstraint("tenant_id", name="uq_finance_policies_tenant"),
        CheckConstraint(
            "char_length(default_currency) = 3 AND default_currency ~ '^[A-Z]{3}$'",
            name="ck_finance_policies_currency_iso3",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    default_currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    allow_self_payment_verification: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


class FinanceCounter(Base):
    """
    Concurrency-safe per-tenant sequence counters (`finance_counters` table).

    Updated atomically inside issuing/verification ACID transactions via
    `INSERT ... ON CONFLICT (tenant_id, counter_type, period_key) DO UPDATE ... RETURNING`.
    """

    __tablename__ = "finance_counters"
    __table_args__ = (
        CheckConstraint("counter_type IN ('invoice', 'receipt')", name="ck_fin_counters_type"),
        CheckConstraint("last_seq >= 0", name="ck_fin_counters_nonneg"),
        CheckConstraint("char_length(period_key) >= 1", name="ck_fin_counters_period"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    counter_type: Mapped[str] = mapped_column(String(16), primary_key=True)
    period_key: Mapped[str] = mapped_column(String(16), primary_key=True)
    last_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class FeeCategory(Base, TimestampMixin):
    """Tenant-owned fee classification catalog (`fee_categories` table)."""

    __tablename__ = "fee_categories"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_fee_categories_tenant_id_id"),
        UniqueConstraint("tenant_id", "code", name="uq_fee_categories_tenant_code"),
        CheckConstraint("status IN ('active', 'inactive')", name="ck_fee_categories_status"),
        Index("ix_fee_categories_tenant_status", "tenant_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_mandatory_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


class FeeStructure(Base, TimestampMixin):
    """
    Tenant-owned fee schedule & amount definition (`fee_structures` table).

    GiST exclusion prevents overlapping active structures for the same
    `(tenant_id, fee_category_id, academic_year_id, term/all, program/all)` effective range.
    """

    __tablename__ = "fee_structures"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_fee_structures_tenant_id_id"),
        UniqueConstraint(
            "tenant_id", "currency", "id", name="uq_fee_structures_tenant_currency_id"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "fee_category_id"],
            ["fee_categories.tenant_id", "fee_categories.id"],
            name="fk_fee_structures_tenant_category",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_fee_structures_tenant_year",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_term_id"],
            ["academic_terms.tenant_id", "academic_terms.id"],
            name="fk_fee_structures_tenant_term",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_fee_structures_tenant_program",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$'",
            name="ck_fee_structures_currency_iso3",
        ),
        CheckConstraint("amount >= 0", name="ck_fee_structures_amount_nonneg"),
        CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from",
            name="ck_fee_structures_dates_valid",
        ),
        CheckConstraint(
            "status IN ('draft', 'active', 'archived')",
            name="ck_fee_structures_status",
        ),
        ExcludeConstraint(
            ("tenant_id", "="),
            ("fee_category_id", "="),
            ("academic_year_id", "="),
            (
                func.coalesce(
                    text("academic_term_id"),
                    text("'00000000-0000-0000-0000-000000000000'::uuid"),
                ),
                "=",
            ),
            (
                func.coalesce(
                    text("program_id"),
                    text("'00000000-0000-0000-0000-000000000000'::uuid"),
                ),
                "=",
            ),
            (
                func.daterange(
                    text("effective_from"),
                    func.coalesce(text("effective_to + 1"), text("'infinity'::date")),
                    "[)",
                ),
                "&&",
            ),
            name="excl_fee_structures_active_overlap",
            where=text("status = 'active'"),
            using="gist",
        ),
        Index("ix_fee_structures_tenant_status", "tenant_id", "status"),
        Index("ix_fee_structures_tenant_year_prog", "tenant_id", "academic_year_id", "program_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    fee_category_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    academic_year_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    academic_term_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    program_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_mandatory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


class StudentFeeAssignment(Base, TimestampMixin):
    """
    Canonical SIS-anchored student fee assignment (`student_fee_assignments` table).

    Captures immutable structure/amount/category snapshots at assignment time and
    prevents duplicate active assignments for `(tenant_id, student_id, fee_structure_id)`.
    """

    __tablename__ = "student_fee_assignments"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_fee_assign_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "student_id",
            "currency",
            "id",
            name="uq_fee_assign_tenant_stu_curr_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_fee_assign_tenant_student",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "student_id", "student_academic_association_id"],
            [
                "student_academic_associations.tenant_id",
                "student_academic_associations.student_id",
                "student_academic_associations.id",
            ],
            name="fk_fee_assign_tenant_stu_assoc",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "currency", "fee_structure_id"],
            ["fee_structures.tenant_id", "fee_structures.currency", "fee_structures.id"],
            name="fk_fee_assign_tenant_struct_curr",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "fee_category_id"],
            ["fee_categories.tenant_id", "fee_categories.id"],
            name="fk_fee_assign_tenant_category",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_fee_assign_tenant_year",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_term_id"],
            ["academic_terms.tenant_id", "academic_terms.id"],
            name="fk_fee_assign_tenant_term",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_fee_assign_tenant_program",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$'",
            name="ck_fee_assign_currency_iso3",
        ),
        CheckConstraint("amount_snapshot >= 0", name="ck_fee_assign_amount_nonneg"),
        CheckConstraint(
            "status IN ('assigned', 'invoiced', 'waived', 'cancelled')",
            name="ck_fee_assign_status",
        ),
        Index(
            "uq_fee_assign_active_dup",
            "tenant_id",
            "student_id",
            "fee_structure_id",
            unique=True,
            postgresql_where=text("status IN ('assigned', 'invoiced')"),
        ),
        Index("ix_fee_assign_tenant_student", "tenant_id", "student_id", "status"),
        Index("ix_fee_assign_tenant_struct", "tenant_id", "fee_structure_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    student_academic_association_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    fee_structure_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    fee_category_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    academic_year_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    academic_term_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    program_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    structure_name_snapshot: Mapped[str] = mapped_column(String(160), nullable=False)
    category_code_snapshot: Mapped[str] = mapped_column(String(32), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    amount_snapshot: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="assigned")
    bulk_batch_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    assigned_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    cancelled_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class FeeInvoice(Base, TimestampMixin):
    """
    Tenant-owned student fee invoice (`fee_invoices` table).

    Enforces server-calculated totals, non-negative balances, concurrency-safe
    `invoice_number` allocation upon issue, and trigger-enforced immutability
    of issued line snapshots.
    """

    __tablename__ = "fee_invoices"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_fee_invoices_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "student_id",
            "currency",
            "id",
            name="uq_fee_invoices_tenant_stu_curr_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_fee_invoices_tenant_student",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_fee_invoices_tenant_year",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "academic_term_id"],
            ["academic_terms.tenant_id", "academic_terms.id"],
            name="fk_fee_invoices_tenant_term",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_fee_invoices_tenant_program",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$'",
            name="ck_fee_invoices_currency_iso3",
        ),
        CheckConstraint("subtotal_amount >= 0", name="ck_fee_invoices_subtotal_nonneg"),
        CheckConstraint("total_amount >= 0", name="ck_fee_invoices_total_nonneg"),
        CheckConstraint(
            "total_amount = subtotal_amount + adjustment_amount",
            name="ck_fee_invoices_total_math",
        ),
        CheckConstraint(
            "paid_amount >= 0 AND paid_amount <= total_amount",
            name="ck_fee_invoices_paid_bounds",
        ),
        CheckConstraint(
            "outstanding_amount >= 0 AND outstanding_amount = total_amount - paid_amount",
            name="ck_fee_invoices_outstanding_math",
        ),
        CheckConstraint(
            "status IN ('draft', 'issued', 'partially_paid', 'paid', 'overdue', 'cancelled')",
            name="ck_fee_invoices_status",
        ),
        CheckConstraint(
            "(status = 'draft' AND invoice_number IS NULL) OR "
            "(status <> 'draft' AND invoice_number IS NOT NULL)",
            name="ck_fee_invoices_number_on_issue",
        ),
        Index(
            "uq_fee_invoices_tenant_number",
            "tenant_id",
            "invoice_number",
            unique=True,
            postgresql_where=text("invoice_number IS NOT NULL"),
        ),
        Index(
            "uq_fee_invoices_tenant_idem",
            "tenant_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index("ix_fee_invoices_tenant_student", "tenant_id", "student_id", "status"),
        Index("ix_fee_invoices_tenant_status_due", "tenant_id", "status", "due_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    invoice_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    academic_year_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    academic_term_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    program_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    issue_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    subtotal_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    adjustment_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00")
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    paid_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00")
    )
    outstanding_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    issued_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


class FeeInvoiceItem(Base, TimestampMixin):
    """
    Immutable charge line items within a `FeeInvoice` (`fee_invoice_items` table).

    Protected by PostgreSQL trigger blocking INSERT/UPDATE/DELETE once the parent
    invoice leaves `draft` status.
    """

    __tablename__ = "fee_invoice_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "student_id", "currency", "invoice_id"],
            [
                "fee_invoices.tenant_id",
                "fee_invoices.student_id",
                "fee_invoices.currency",
                "fee_invoices.id",
            ],
            name="fk_fee_inv_items_tenant_inv_ctx",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "student_id", "currency", "student_fee_assignment_id"],
            [
                "student_fee_assignments.tenant_id",
                "student_fee_assignments.student_id",
                "student_fee_assignments.currency",
                "student_fee_assignments.id",
            ],
            name="fk_fee_inv_items_tenant_assign_ctx",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "fee_category_id"],
            ["fee_categories.tenant_id", "fee_categories.id"],
            name="fk_fee_inv_items_tenant_cat",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$'",
            name="ck_fee_inv_items_currency_iso3",
        ),
        CheckConstraint("quantity >= 1", name="ck_fee_inv_items_qty_pos"),
        CheckConstraint("unit_amount >= 0", name="ck_fee_inv_items_unit_nonneg"),
        CheckConstraint(
            "line_total >= 0 AND line_total = unit_amount * quantity",
            name="ck_fee_inv_items_total_math",
        ),
        Index(
            "uq_fee_inv_items_assign_once",
            "tenant_id",
            "student_fee_assignment_id",
            unique=True,
            postgresql_where=text("student_fee_assignment_id IS NOT NULL"),
        ),
        Index("ix_fee_inv_items_tenant_invoice", "tenant_id", "invoice_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    invoice_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    student_fee_assignment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    fee_category_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    category_code_snapshot: Mapped[str] = mapped_column(String(32), nullable=False)
    category_name_snapshot: Mapped[str] = mapped_column(String(120), nullable=False)
    description_snapshot: Mapped[str] = mapped_column(String(240), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    quantity: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1)
    unit_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    line_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)


class FeeInvoiceAdjustment(Base):
    """
    Append-only reasoned post-issue adjustments on an invoice (`fee_invoice_adjustments`).
    """

    __tablename__ = "fee_invoice_adjustments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "currency", "invoice_id"],
            ["fee_invoices.tenant_id", "fee_invoices.currency", "fee_invoices.id"],
            name="fk_fee_inv_adj_tenant_inv",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "adjustment_type IN ('waiver', 'discount', 'late_fee', 'correction')",
            name="ck_fee_inv_adj_type",
        ),
        CheckConstraint("amount <> 0", name="ck_fee_inv_adj_nonzero"),
        CheckConstraint("char_length(btrim(reason)) >= 5", name="ck_fee_inv_adj_reason"),
        Index("ix_fee_inv_adj_tenant_invoice", "tenant_id", "invoice_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    invoice_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    adjustment_type: Mapped[str] = mapped_column(String(32), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )


class FeePayment(Base, TimestampMixin):
    """
    Staff-recorded student fee payment (`fee_payments` table).

    Recorded as `pending_verification` and must be verified by a distinct authorized
    finance user (subject to `FinancePolicy.allow_self_payment_verification`) before
    allocations or receipts can be created.
    """

    __tablename__ = "fee_payments"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_fee_payments_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "student_id",
            "currency",
            "id",
            name="uq_fee_payments_tenant_stu_curr_id",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_fee_payments_tenant_student",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "student_id", "currency", "target_invoice_id"],
            [
                "fee_invoices.tenant_id",
                "fee_invoices.student_id",
                "fee_invoices.currency",
                "fee_invoices.id",
            ],
            name="fk_fee_payments_tenant_target_inv",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$'",
            name="ck_fee_payments_currency_iso3",
        ),
        CheckConstraint("amount > 0", name="ck_fee_payments_amount_pos"),
        CheckConstraint(
            "allocated_amount >= 0 AND refunded_amount >= 0 "
            "AND allocated_amount + refunded_amount <= amount",
            name="ck_fee_payments_allocation_refund_bounds",
        ),
        CheckConstraint(
            "payment_method IN "
            "('cash', 'bank_transfer', 'card_external', 'upi_external', 'cheque', 'other_manual')",
            name="ck_fee_payments_method",
        ),
        CheckConstraint(
            "status IN ('pending_verification', 'verified', 'rejected', 'reversed')",
            name="ck_fee_payments_status",
        ),
        Index(
            "uq_fee_payments_tenant_method_ref",
            "tenant_id",
            "payment_method",
            text("upper(btrim(external_reference))"),
            unique=True,
            postgresql_where=text("external_reference IS NOT NULL AND status <> 'rejected'"),
        ),
        Index(
            "uq_fee_payments_tenant_idem",
            "tenant_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index("ix_fee_payments_tenant_student", "tenant_id", "student_id", "status"),
        Index("ix_fee_payments_tenant_status", "tenant_id", "status", "payment_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    target_invoice_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    allocated_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00")
    )
    refunded_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00")
    )
    payment_date: Mapped[date] = mapped_column(Date, nullable=False)
    payment_method: Mapped[str] = mapped_column(String(32), nullable=False)
    external_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payer_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending_verification")
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    recorded_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    verified_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verification_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    reversed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reversal_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class FeePaymentAllocation(Base):
    """
    Transactional allocation linking a verified `FeePayment` to an eligible `FeeInvoice`
    (`fee_payment_allocations` table).

    Composite FKs guarantee identical `(tenant_id, student_id, currency)` across payment
    and invoice; PostgreSQL triggers forbid allocations for unverified payments, non-payable
    invoices, or over-allocations beyond payment/invoice bounds.
    """

    __tablename__ = "fee_payment_allocations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "student_id", "currency", "payment_id"],
            [
                "fee_payments.tenant_id",
                "fee_payments.student_id",
                "fee_payments.currency",
                "fee_payments.id",
            ],
            name="fk_fee_alloc_tenant_payment",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "student_id", "currency", "invoice_id"],
            [
                "fee_invoices.tenant_id",
                "fee_invoices.student_id",
                "fee_invoices.currency",
                "fee_invoices.id",
            ],
            name="fk_fee_alloc_tenant_invoice",
            ondelete="RESTRICT",
        ),
        CheckConstraint("amount > 0", name="ck_fee_alloc_amount_pos"),
        CheckConstraint("status IN ('active', 'reversed')", name="ck_fee_alloc_status"),
        Index("ix_fee_alloc_tenant_payment", "tenant_id", "payment_id", "status"),
        Index("ix_fee_alloc_tenant_invoice", "tenant_id", "invoice_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    payment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    invoice_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    reversed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reversal_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class FeeReceipt(Base, TimestampMixin):
    """
    Institutional payment receipt issued only after payment verification (`fee_receipts` table).

    Original receipts remain immutable and preserved upon payment reversal with explicit
    `reversed` status and reversal metadata.
    """

    __tablename__ = "fee_receipts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "receipt_number", name="uq_fee_receipts_tenant_number"),
        UniqueConstraint("tenant_id", "payment_id", name="uq_fee_receipts_tenant_payment"),
        ForeignKeyConstraint(
            ["tenant_id", "student_id", "currency", "payment_id"],
            [
                "fee_payments.tenant_id",
                "fee_payments.student_id",
                "fee_payments.currency",
                "fee_payments.id",
            ],
            name="fk_fee_receipts_tenant_payment_ctx",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$'",
            name="ck_fee_receipts_currency_iso3",
        ),
        CheckConstraint("amount > 0", name="ck_fee_receipts_amount_pos"),
        CheckConstraint("status IN ('issued', 'reversed')", name="ck_fee_receipts_status"),
        Index("ix_fee_receipts_tenant_student", "tenant_id", "student_id", "issued_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    receipt_number: Mapped[str] = mapped_column(String(32), nullable=False)
    payment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    student_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    payment_method: Mapped[str] = mapped_column(String(32), nullable=False)
    payment_date: Mapped[date] = mapped_column(Date, nullable=False)
    external_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="issued")
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    issued_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reversed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    reversal_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class FinanceAuditEvent(Base):
    """
    Append-only institutional finance & fees audit trail (`finance_audit_events` table).

    Protected by `SELECT, INSERT` least-privilege grants, trigger-blocking UPDATE/DELETE,
    and trigger-enforced `xid8` transaction provenance (`created_txid`).
    """

    __tablename__ = "finance_audit_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_fin_audit_tenant_student",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "entity_type IN ("
            "'policy', 'category', 'fee_structure', 'assignment', "
            "'invoice', 'payment', 'allocation', 'receipt'"
            ")",
            name="ck_fin_audit_entity_type",
        ),
        Index("ix_fin_audit_tenant_entity", "tenant_id", "entity_type", "entity_id", "created_at"),
        Index("ix_fin_audit_tenant_student", "tenant_id", "student_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    student_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_value_json: Mapped[dict[str, object] | None] = mapped_column(JSONB, nullable=True)
    new_value_json: Mapped[dict[str, object] | None] = mapped_column(JSONB, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_txid: Mapped[int | None] = mapped_column(
        _PgXid8(),
        nullable=True,
        server_default=text("pg_current_xact_id()"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
