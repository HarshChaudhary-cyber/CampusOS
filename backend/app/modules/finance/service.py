import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError  # noqa: I001
from app.core.security import UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.academics.models import AcademicTerm, AcademicYear, Program
from app.modules.admissions.models import Applicant
from app.modules.finance.access_helpers import (
    acquire_tenant_finance_policy_lock,
    add_finance_audit_event,
    allocate_next_finance_number,
    get_tenant_finance_policy,
    raise_finance_conflict,
    resolve_default_currency,
)
from app.modules.finance.models import (
    FeeCategory,
    FeeInvoice,
    FeeInvoiceAdjustment,
    FeeInvoiceItem,
    FeeStructure,
    FinancePolicy,
    StudentFeeAssignment,
)
from app.modules.finance.schemas import (
    BulkAssignmentExclusion,
    CategoryStatus,
    FeeAssignmentCancelRequest,
    FeeAssignmentCreateRequest,
    FeeAssignmentItem,
    FeeBulkAssignmentRequest,
    FeeBulkAssignmentResponse,
    FeeCategoryCreateRequest,
    FeeCategoryItem,
    FeeCategoryUpdateRequest,
    FeeInvoiceAdjustmentDTO,
    FeeInvoiceItemDTO,
    FeeStructureCreateRequest,
    FeeStructureItem,
    FeeStructureStatus,
    FeeStructureUpdateRequest,
    FinancePolicyItem,
    FinancePolicyUpdateRequest,
    InvoiceAdjustRequest,
    InvoiceCancelRequest,
    InvoiceCreateRequest,
    InvoiceIssueRequest,
    InvoiceStatus,
)
from app.modules.finance.schemas import FeeInvoiceItem as FeeInvoiceDTO
from app.modules.sis.models import Student, StudentAcademicAssociation


def _money_str(val: Decimal) -> str:
    return f"{val.quantize(Decimal('0.01'))}"


class FinanceManagementService:
    """
    Service layer for institutional Finance policies, Fee Categories, Fee Structures,
    Student Fee Assignments (individual & bulk), and Fee Invoices / Adjustments.
    """

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db_manager = db_manager

    # -----------------------------------------------------------------------
    # Hydration helpers
    # -----------------------------------------------------------------------

    async def _build_structure_item(self, db: AsyncSession, fs: FeeStructure) -> FeeStructureItem:
        cat = (
            await db.execute(
                select(FeeCategory).where(
                    FeeCategory.tenant_id == fs.tenant_id,
                    FeeCategory.id == fs.fee_category_id,
                )
            )
        ).scalar_one()
        yr = (
            await db.execute(
                select(AcademicYear).where(
                    AcademicYear.tenant_id == fs.tenant_id,
                    AcademicYear.id == fs.academic_year_id,
                )
            )
        ).scalar_one()
        term_code: str | None = None
        if fs.academic_term_id is not None:
            term = (
                await db.execute(
                    select(AcademicTerm.code).where(
                        AcademicTerm.tenant_id == fs.tenant_id,
                        AcademicTerm.id == fs.academic_term_id,
                    )
                )
            ).scalar_one_or_none()
            term_code = str(term) if term is not None else None
        prog_code: str | None = None
        prog_name: str | None = None
        if fs.program_id is not None:
            prog_row = (
                await db.execute(
                    select(Program.code, Program.name).where(
                        Program.tenant_id == fs.tenant_id,
                        Program.id == fs.program_id,
                    )
                )
            ).first()
            if prog_row is not None:
                prog_code, prog_name = str(prog_row[0]), str(prog_row[1])
        return FeeStructureItem(
            id=fs.id,
            fee_category_id=fs.fee_category_id,
            category_code=cat.code,
            category_name=cat.name,
            academic_year_id=fs.academic_year_id,
            academic_year_code=yr.code,
            academic_year_name=yr.name,
            academic_term_id=fs.academic_term_id,
            academic_term_code=term_code,
            program_id=fs.program_id,
            program_code=prog_code,
            program_name=prog_name,
            name=fs.name,
            description=fs.description,
            currency=fs.currency,
            amount=fs.amount,
            effective_from=fs.effective_from,
            effective_to=fs.effective_to,
            is_mandatory=fs.is_mandatory,
            status=fs.status,  # type: ignore[arg-type]
            created_at=fs.created_at,
            updated_at=fs.updated_at,
        )

    async def _build_assignment_item(
        self, db: AsyncSession, assign: StudentFeeAssignment
    ) -> FeeAssignmentItem:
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
                .where(Student.tenant_id == assign.tenant_id, Student.id == assign.student_id)
            )
        ).one()
        prog_code: str | None = None
        if assign.program_id is not None:
            prog_code = (
                await db.execute(
                    select(Program.code).where(
                        Program.tenant_id == assign.tenant_id,
                        Program.id == assign.program_id,
                    )
                )
            ).scalar_one_or_none()
        return FeeAssignmentItem(
            id=assign.id,
            student_id=assign.student_id,
            student_number=str(stu_row[0]),
            student_name=str((stu_row[1] or stu_row[2]).strip()),
            student_academic_association_id=assign.student_academic_association_id,
            fee_structure_id=assign.fee_structure_id,
            fee_category_id=assign.fee_category_id,
            academic_year_id=assign.academic_year_id,
            academic_term_id=assign.academic_term_id,
            program_id=assign.program_id,
            program_code=str(prog_code) if prog_code is not None else None,
            structure_name_snapshot=assign.structure_name_snapshot,
            category_code_snapshot=assign.category_code_snapshot,
            currency=assign.currency,
            amount_snapshot=assign.amount_snapshot,
            due_date=assign.due_date,
            status=assign.status,  # type: ignore[arg-type]
            bulk_batch_id=assign.bulk_batch_id,
            notes=assign.notes,
            created_at=assign.created_at,
            updated_at=assign.updated_at,
        )

    async def build_invoice_dto(self, db: AsyncSession, inv: FeeInvoice) -> FeeInvoiceDTO:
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
                .where(Student.tenant_id == inv.tenant_id, Student.id == inv.student_id)
            )
        ).one()
        prog_code: str | None = None
        if inv.program_id is not None:
            prog_code = (
                await db.execute(
                    select(Program.code).where(
                        Program.tenant_id == inv.tenant_id,
                        Program.id == inv.program_id,
                    )
                )
            ).scalar_one_or_none()
        item_rows = (
            (
                await db.execute(
                    select(FeeInvoiceItem)
                    .where(
                        FeeInvoiceItem.tenant_id == inv.tenant_id,
                        FeeInvoiceItem.invoice_id == inv.id,
                    )
                    .order_by(FeeInvoiceItem.created_at.asc(), FeeInvoiceItem.id.asc())
                )
            )
            .scalars()
            .all()
        )
        adj_rows = (
            (
                await db.execute(
                    select(FeeInvoiceAdjustment)
                    .where(
                        FeeInvoiceAdjustment.tenant_id == inv.tenant_id,
                        FeeInvoiceAdjustment.invoice_id == inv.id,
                    )
                    .order_by(FeeInvoiceAdjustment.created_at.asc(), FeeInvoiceAdjustment.id.asc())
                )
            )
            .scalars()
            .all()
        )
        today = datetime.now(UTC).date()
        is_overdue = (
            inv.status in {"issued", "partially_paid", "overdue"}
            and inv.outstanding_amount > Decimal("0.00")
            and inv.due_date < today
        )
        return FeeInvoiceDTO(
            id=inv.id,
            invoice_number=inv.invoice_number,
            student_id=inv.student_id,
            student_number=str(stu_row[0]),
            student_name=str((stu_row[1] or stu_row[2]).strip()),
            academic_year_id=inv.academic_year_id,
            academic_term_id=inv.academic_term_id,
            program_id=inv.program_id,
            program_code=str(prog_code) if prog_code is not None else None,
            issue_date=inv.issue_date,
            due_date=inv.due_date,
            is_overdue=is_overdue,
            currency=inv.currency,
            subtotal_amount=inv.subtotal_amount,
            adjustment_amount=inv.adjustment_amount,
            total_amount=inv.total_amount,
            paid_amount=inv.paid_amount,
            outstanding_amount=inv.outstanding_amount,
            status=inv.status,  # type: ignore[arg-type]
            notes=inv.notes,
            issued_at=inv.issued_at,
            cancelled_at=inv.cancelled_at,
            cancellation_reason=inv.cancellation_reason,
            items=[
                FeeInvoiceItemDTO(
                    id=it.id,
                    student_fee_assignment_id=it.student_fee_assignment_id,
                    fee_category_id=it.fee_category_id,
                    category_code_snapshot=it.category_code_snapshot,
                    category_name_snapshot=it.category_name_snapshot,
                    description_snapshot=it.description_snapshot,
                    currency=it.currency,
                    quantity=it.quantity,
                    unit_amount=it.unit_amount,
                    line_total=it.line_total,
                )
                for it in item_rows
            ],
            adjustments=[
                FeeInvoiceAdjustmentDTO(
                    id=adj.id,
                    adjustment_type=adj.adjustment_type,  # type: ignore[arg-type]
                    currency=adj.currency,
                    amount=adj.amount,
                    reason=adj.reason,
                    created_by_user_id=adj.created_by_user_id,
                    created_at=adj.created_at,
                )
                for adj in adj_rows
            ],
            created_at=inv.created_at,
            updated_at=inv.updated_at,
        )

    # -----------------------------------------------------------------------
    # Policies
    # -----------------------------------------------------------------------

    async def get_policy(self, *, tenant_ctx: TenantContext) -> FinancePolicyItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            pol = await get_tenant_finance_policy(db, tenant_id=tenant_ctx.tenant_id)
            if pol is None:
                return FinancePolicyItem(
                    tenant_id=tenant_ctx.tenant_id,
                    default_currency="INR",
                    allow_self_payment_verification=False,
                    updated_by_user_id=None,
                    updated_at=None,
                )
            return FinancePolicyItem(
                tenant_id=pol.tenant_id,
                default_currency=pol.default_currency,
                allow_self_payment_verification=pol.allow_self_payment_verification,
                updated_by_user_id=pol.updated_by_user_id,
                updated_at=pol.updated_at,
            )

    async def upsert_policy(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: FinancePolicyUpdateRequest,
    ) -> FinancePolicyItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            # Lock hierarchy step 1 -> step 2: serialize against concurrent policy
            # updates and active maker-checker payment verifications/rejections.
            await acquire_tenant_finance_policy_lock(
                db, tenant_id=tenant_ctx.tenant_id, exclusive=True
            )
            pol = await get_tenant_finance_policy(
                db, tenant_id=tenant_ctx.tenant_id, lock_mode="for_update"
            )
            prev = (
                {
                    "default_currency": pol.default_currency,
                    "allow_self_payment_verification": pol.allow_self_payment_verification,
                }
                if pol is not None
                else None
            )
            if pol is None:
                pol = FinancePolicy(
                    tenant_id=tenant_ctx.tenant_id,
                    default_currency=payload.default_currency,
                    allow_self_payment_verification=payload.allow_self_payment_verification,
                    updated_by_user_id=identity.user_id,
                )
                db.add(pol)
            else:
                pol.default_currency = payload.default_currency
                pol.allow_self_payment_verification = payload.allow_self_payment_verification
                pol.updated_by_user_id = identity.user_id
            await db.flush()
            add_finance_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                entity_type="policy",
                entity_id=pol.id,
                action="policy_updated",
                previous_value=prev,
                new_value={
                    "default_currency": pol.default_currency,
                    "allow_self_payment_verification": pol.allow_self_payment_verification,
                },
            )
            await db.refresh(pol)
            return FinancePolicyItem(
                tenant_id=pol.tenant_id,
                default_currency=pol.default_currency,
                allow_self_payment_verification=pol.allow_self_payment_verification,
                updated_by_user_id=pol.updated_by_user_id,
                updated_at=pol.updated_at,
            )

    # -----------------------------------------------------------------------
    # Fee Categories
    # -----------------------------------------------------------------------

    async def list_categories(
        self,
        *,
        tenant_ctx: TenantContext,
        status_filter: CategoryStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[FeeCategoryItem], int]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            conds = [FeeCategory.tenant_id == tenant_ctx.tenant_id]
            if status_filter is not None:
                conds.append(FeeCategory.status == status_filter)
            total = int(
                (await db.execute(select(func.count(FeeCategory.id)).where(*conds))).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        select(FeeCategory)
                        .where(*conds)
                        .order_by(FeeCategory.code.asc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            return (
                [
                    FeeCategoryItem(
                        id=r.id,
                        code=r.code,
                        name=r.name,
                        description=r.description,
                        is_mandatory_default=r.is_mandatory_default,
                        status=r.status,  # type: ignore[arg-type]
                        created_at=r.created_at,
                        updated_at=r.updated_at,
                    )
                    for r in rows
                ],
                total,
            )

    async def create_category(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: FeeCategoryCreateRequest,
    ) -> FeeCategoryItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            cat = FeeCategory(
                tenant_id=tenant_ctx.tenant_id,
                code=payload.code,
                name=payload.name,
                description=payload.description,
                is_mandatory_default=payload.is_mandatory_default,
                status="active",
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            try:
                db.add(cat)
                await db.flush()
                add_finance_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="category",
                    entity_id=cat.id,
                    action="category_created",
                    new_value={"code": cat.code, "name": cat.name, "status": cat.status},
                )
                await db.flush()
            except DBAPIError as exc:
                raise_finance_conflict(exc, fallback_detail="Could not create fee category.")
            await db.refresh(cat)
            return FeeCategoryItem(
                id=cat.id,
                code=cat.code,
                name=cat.name,
                description=cat.description,
                is_mandatory_default=cat.is_mandatory_default,
                status=cat.status,  # type: ignore[arg-type]
                created_at=cat.created_at,
                updated_at=cat.updated_at,
            )

    async def update_category(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        category_id: UUID,
        payload: FeeCategoryUpdateRequest,
    ) -> FeeCategoryItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            cat = (
                await db.execute(
                    select(FeeCategory)
                    .where(
                        FeeCategory.tenant_id == tenant_ctx.tenant_id,
                        FeeCategory.id == category_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if cat is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FINANCE_CATEGORY_NOT_FOUND",
                    title="Fee Category Not Found",
                    detail="Fee category was not found in this institution.",
                )
            prev = {"name": cat.name, "status": cat.status}
            if payload.name is not None:
                cat.name = payload.name
            if payload.description is not None:
                cat.description = payload.description
            if payload.is_mandatory_default is not None:
                cat.is_mandatory_default = payload.is_mandatory_default
            if payload.status is not None:
                cat.status = payload.status
            cat.updated_by_user_id = identity.user_id
            add_finance_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                entity_type="category",
                entity_id=cat.id,
                action="category_updated",
                previous_value=prev,
                new_value={"name": cat.name, "status": cat.status},
            )
            await db.flush()
            await db.refresh(cat)
            return FeeCategoryItem(
                id=cat.id,
                code=cat.code,
                name=cat.name,
                description=cat.description,
                is_mandatory_default=cat.is_mandatory_default,
                status=cat.status,  # type: ignore[arg-type]
                created_at=cat.created_at,
                updated_at=cat.updated_at,
            )

    # -----------------------------------------------------------------------
    # Fee Structures
    # -----------------------------------------------------------------------

    async def list_structures(
        self,
        *,
        tenant_ctx: TenantContext,
        academic_year_id: UUID | None = None,
        program_id: UUID | None = None,
        fee_category_id: UUID | None = None,
        status_filter: FeeStructureStatus | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[FeeStructureItem], int]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            conds = [FeeStructure.tenant_id == tenant_ctx.tenant_id]
            if academic_year_id is not None:
                conds.append(FeeStructure.academic_year_id == academic_year_id)
            if program_id is not None:
                conds.append(FeeStructure.program_id == program_id)
            if fee_category_id is not None:
                conds.append(FeeStructure.fee_category_id == fee_category_id)
            if status_filter is not None:
                conds.append(FeeStructure.status == status_filter)
            total = int(
                (await db.execute(select(func.count(FeeStructure.id)).where(*conds))).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        select(FeeStructure)
                        .where(*conds)
                        .order_by(FeeStructure.created_at.desc(), FeeStructure.name.asc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            return ([await self._build_structure_item(db, r) for r in rows], total)

    async def create_structure(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: FeeStructureCreateRequest,
    ) -> FeeStructureItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            cat = (
                await db.execute(
                    select(FeeCategory).where(
                        FeeCategory.tenant_id == tenant_ctx.tenant_id,
                        FeeCategory.id == payload.fee_category_id,
                    )
                )
            ).scalar_one_or_none()
            if cat is None or cat.status != "active":
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="FINANCE_CATEGORY_INACTIVE_OR_MISSING",
                    title="Invalid Fee Category",
                    detail="Fee structure requires an active fee category in this institution.",
                )

            year = (
                await db.execute(
                    select(AcademicYear).where(
                        AcademicYear.tenant_id == tenant_ctx.tenant_id,
                        AcademicYear.id == payload.academic_year_id,
                    )
                )
            ).scalar_one_or_none()
            if year is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ACADEMIC_YEAR_NOT_FOUND",
                    title="Academic Year Not Found",
                    detail="Referenced academic year was not found in this institution.",
                )

            if payload.academic_term_id is not None:
                term = (
                    await db.execute(
                        select(AcademicTerm).where(
                            AcademicTerm.tenant_id == tenant_ctx.tenant_id,
                            AcademicTerm.id == payload.academic_term_id,
                        )
                    )
                ).scalar_one_or_none()
                if term is None or term.academic_year_id != year.id:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        code="ACADEMIC_TERM_YEAR_MISMATCH",
                        title="Invalid Academic Term",
                        detail="Academic term must belong to the selected academic year.",
                    )

            if payload.program_id is not None:
                prog = (
                    await db.execute(
                        select(Program).where(
                            Program.tenant_id == tenant_ctx.tenant_id,
                            Program.id == payload.program_id,
                        )
                    )
                ).scalar_one_or_none()
                if prog is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PROGRAM_NOT_FOUND",
                        title="Program Not Found",
                        detail="Referenced program was not found in this institution.",
                    )

            currency = payload.currency or await resolve_default_currency(
                db, tenant_id=tenant_ctx.tenant_id
            )
            fs = FeeStructure(
                tenant_id=tenant_ctx.tenant_id,
                fee_category_id=cat.id,
                academic_year_id=year.id,
                academic_term_id=payload.academic_term_id,
                program_id=payload.program_id,
                name=payload.name,
                description=payload.description,
                currency=currency,
                amount=payload.amount,
                effective_from=payload.effective_from,
                effective_to=payload.effective_to,
                is_mandatory=payload.is_mandatory,
                status="active" if payload.activate else "draft",
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            try:
                db.add(fs)
                await db.flush()
                add_finance_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="fee_structure",
                    entity_id=fs.id,
                    action="fee_structure_created",
                    new_value={
                        "name": fs.name,
                        "currency": fs.currency,
                        "amount": _money_str(fs.amount),
                        "status": fs.status,
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                raise_finance_conflict(exc, fallback_detail="Could not create fee structure.")
            await db.refresh(fs)
            return await self._build_structure_item(db, fs)

    async def update_structure(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        structure_id: UUID,
        payload: FeeStructureUpdateRequest,
    ) -> FeeStructureItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            fs = (
                await db.execute(
                    select(FeeStructure)
                    .where(
                        FeeStructure.tenant_id == tenant_ctx.tenant_id,
                        FeeStructure.id == structure_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if fs is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FINANCE_STRUCTURE_NOT_FOUND",
                    title="Fee Structure Not Found",
                    detail="Fee structure was not found in this institution.",
                )
            prev = {
                "name": fs.name,
                "amount": _money_str(fs.amount),
                "status": fs.status,
            }
            if payload.status is not None and payload.status != fs.status:
                if fs.status == "archived":
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="FINANCE_STRUCTURE_ARCHIVED",
                        title="Fee Structure Archived",
                        detail="Archived fee structures cannot be reopened.",
                    )
                if payload.status == "draft" and fs.status == "active":
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="FINANCE_INVALID_STRUCTURE_TRANSITION",
                        title="Invalid Status Transition",
                        detail="Active fee structures may be archived, not reverted to draft.",
                    )
                fs.status = payload.status
            if payload.name is not None:
                fs.name = payload.name
            if payload.description is not None:
                fs.description = payload.description
            if payload.amount is not None:
                fs.amount = payload.amount
            if payload.effective_from is not None:
                fs.effective_from = payload.effective_from
            if payload.clear_effective_to:
                fs.effective_to = None
            elif payload.effective_to is not None:
                fs.effective_to = payload.effective_to
            if fs.effective_to is not None and fs.effective_to < fs.effective_from:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="FINANCE_INVALID_DATES",
                    title="Invalid Effective Dates",
                    detail="effective_to must not precede effective_from.",
                )
            if payload.is_mandatory is not None:
                fs.is_mandatory = payload.is_mandatory
            fs.updated_by_user_id = identity.user_id

            try:
                add_finance_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="fee_structure",
                    entity_id=fs.id,
                    action="fee_structure_updated",
                    previous_value=prev,
                    new_value={
                        "name": fs.name,
                        "amount": _money_str(fs.amount),
                        "status": fs.status,
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                raise_finance_conflict(exc, fallback_detail="Could not update fee structure.")
            await db.refresh(fs)
            return await self._build_structure_item(db, fs)

    # -----------------------------------------------------------------------
    # Student Fee Assignments (Individual & Bulk)
    # -----------------------------------------------------------------------

    async def _evaluate_student_eligibility(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        student: Student,
        fs: FeeStructure,
    ) -> tuple[StudentAcademicAssociation | None, str | None]:
        if student.status != "enrolled":
            return None, f"Student status is '{student.status}' (must be 'enrolled')."

        assocs = (
            (
                await db.execute(
                    select(StudentAcademicAssociation)
                    .where(
                        StudentAcademicAssociation.tenant_id == tenant_id,
                        StudentAcademicAssociation.student_id == student.id,
                        StudentAcademicAssociation.academic_status == "active",
                    )
                    .order_by(
                        StudentAcademicAssociation.is_primary.desc(),
                        StudentAcademicAssociation.created_at.desc(),
                    )
                )
            )
            .scalars()
            .all()
        )
        if not assocs:
            return None, "Student has no active academic program association."

        chosen: StudentAcademicAssociation | None = None
        for assoc in assocs:
            if fs.program_id is not None and assoc.program_id != fs.program_id:
                continue
            if assoc.academic_year_id is not None and assoc.academic_year_id != fs.academic_year_id:
                continue
            if (
                fs.academic_term_id is not None
                and assoc.academic_term_id is not None
                and assoc.academic_term_id != fs.academic_term_id
            ):
                continue
            chosen = assoc
            break

        if chosen is None:
            return (
                None,
                "Student's active academic association does not match the fee structure's "
                "program/academic year/term scope.",
            )

        existing = (
            await db.execute(
                select(StudentFeeAssignment.id).where(
                    StudentFeeAssignment.tenant_id == tenant_id,
                    StudentFeeAssignment.student_id == student.id,
                    StudentFeeAssignment.fee_structure_id == fs.id,
                    StudentFeeAssignment.status.in_(("assigned", "invoiced")),
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return None, "Student already holds an active or invoiced assignment for this fee."

        return chosen, None

    async def list_assignments(
        self,
        *,
        tenant_ctx: TenantContext,
        student_id: UUID | None = None,
        fee_structure_id: UUID | None = None,
        status_filter: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[FeeAssignmentItem], int]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            conds = [StudentFeeAssignment.tenant_id == tenant_ctx.tenant_id]
            if student_id is not None:
                conds.append(StudentFeeAssignment.student_id == student_id)
            if fee_structure_id is not None:
                conds.append(StudentFeeAssignment.fee_structure_id == fee_structure_id)
            if status_filter is not None:
                conds.append(StudentFeeAssignment.status == status_filter)
            total = int(
                (
                    await db.execute(select(func.count(StudentFeeAssignment.id)).where(*conds))
                ).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        select(StudentFeeAssignment)
                        .where(*conds)
                        .order_by(StudentFeeAssignment.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            return ([await self._build_assignment_item(db, r) for r in rows], total)

    async def create_assignment(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: FeeAssignmentCreateRequest,
    ) -> FeeAssignmentItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            fs = (
                await db.execute(
                    select(FeeStructure).where(
                        FeeStructure.tenant_id == tenant_ctx.tenant_id,
                        FeeStructure.id == payload.fee_structure_id,
                    )
                )
            ).scalar_one_or_none()
            if fs is None or fs.status != "active":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="FINANCE_STRUCTURE_NOT_ACTIVE",
                    title="Fee Structure Not Active",
                    detail="Only active fee structures can be assigned to students.",
                )
            cat = (
                await db.execute(
                    select(FeeCategory).where(
                        FeeCategory.tenant_id == tenant_ctx.tenant_id,
                        FeeCategory.id == fs.fee_category_id,
                    )
                )
            ).scalar_one()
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
                    detail="Student record was not found in this institution.",
                )

            assoc, rejection = await self._evaluate_student_eligibility(
                db, tenant_id=tenant_ctx.tenant_id, student=student, fs=fs
            )
            if assoc is None:
                if rejection and "already holds" in rejection:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="FINANCE_ASSIGNMENT_EXISTS",
                        title="Duplicate Student Fee Assignment",
                        detail=rejection,
                    )
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="FINANCE_STUDENT_NOT_ELIGIBLE",
                    title="Student Not Eligible for Fee Structure",
                    detail=rejection or "Student is not eligible for this fee structure.",
                )

            assign = StudentFeeAssignment(
                tenant_id=tenant_ctx.tenant_id,
                student_id=student.id,
                student_academic_association_id=assoc.id,
                fee_structure_id=fs.id,
                fee_category_id=fs.fee_category_id,
                academic_year_id=fs.academic_year_id,
                academic_term_id=fs.academic_term_id,
                program_id=assoc.program_id,
                structure_name_snapshot=fs.name,
                category_code_snapshot=cat.code,
                currency=fs.currency,
                amount_snapshot=fs.amount,
                due_date=payload.due_date,
                status="assigned",
                notes=payload.notes,
                assigned_by_user_id=identity.user_id,
            )
            try:
                db.add(assign)
                await db.flush()
                add_finance_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="assignment",
                    entity_id=assign.id,
                    student_id=student.id,
                    action="fee_assigned",
                    new_value={
                        "fee_structure_id": str(fs.id),
                        "currency": assign.currency,
                        "amount_snapshot": _money_str(assign.amount_snapshot),
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                raise_finance_conflict(exc, fallback_detail="Could not assign fee to student.")
            await db.refresh(assign)
            return await self._build_assignment_item(db, assign)

    async def bulk_assign(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: FeeBulkAssignmentRequest,
    ) -> FeeBulkAssignmentResponse:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            fs = (
                await db.execute(
                    select(FeeStructure).where(
                        FeeStructure.tenant_id == tenant_ctx.tenant_id,
                        FeeStructure.id == payload.fee_structure_id,
                    )
                )
            ).scalar_one_or_none()
            if fs is None or fs.status != "active":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="FINANCE_STRUCTURE_NOT_ACTIVE",
                    title="Fee Structure Not Active",
                    detail="Bulk assignment requires an active fee structure.",
                )
            if (
                payload.program_id is not None
                and fs.program_id is not None
                and payload.program_id != fs.program_id
            ):
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="FINANCE_FILTER_MISMATCH",
                    title="Program Filter Mismatch",
                    detail="Filter program_id does not match the fee structure's program.",
                )
            if (
                payload.academic_year_id is not None
                and payload.academic_year_id != fs.academic_year_id
            ):
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="FINANCE_FILTER_MISMATCH",
                    title="Academic Year Filter Mismatch",
                    detail="Filter academic_year_id does not match the fee structure.",
                )

            cat = (
                await db.execute(
                    select(FeeCategory).where(
                        FeeCategory.tenant_id == tenant_ctx.tenant_id,
                        FeeCategory.id == fs.fee_category_id,
                    )
                )
            ).scalar_one()

            if payload.student_ids is not None:
                stu_rows = (
                    await db.execute(
                        select(Student, Applicant.full_name)
                        .join(
                            Applicant,
                            and_(
                                Applicant.tenant_id == Student.tenant_id,
                                Applicant.id == Student.applicant_id,
                            ),
                        )
                        .where(
                            Student.tenant_id == tenant_ctx.tenant_id,
                            Student.id.in_(payload.student_ids),
                        )
                        .order_by(Student.student_number.asc())
                    )
                ).all()
            else:
                target_prog = payload.program_id or fs.program_id
                assoc_conds = [
                    StudentAcademicAssociation.tenant_id == tenant_ctx.tenant_id,
                    StudentAcademicAssociation.academic_status == "active",
                ]
                if target_prog is not None:
                    assoc_conds.append(StudentAcademicAssociation.program_id == target_prog)
                if payload.cohort_label is not None:
                    assoc_conds.append(
                        StudentAcademicAssociation.cohort_label == payload.cohort_label
                    )
                candidate_ids = list(
                    (
                        await db.execute(
                            select(StudentAcademicAssociation.student_id)
                            .where(*assoc_conds)
                            .distinct()
                        )
                    )
                    .scalars()
                    .all()
                )
                if not candidate_ids:
                    return FeeBulkAssignmentResponse(
                        fee_structure_id=fs.id,
                        dry_run=payload.dry_run,
                        bulk_batch_id=None,
                        assigned_count=0,
                        excluded_count=0,
                        assigned=[],
                        excluded=[],
                    )
                stu_rows = (
                    await db.execute(
                        select(Student, Applicant.full_name)
                        .join(
                            Applicant,
                            and_(
                                Applicant.tenant_id == Student.tenant_id,
                                Applicant.id == Student.applicant_id,
                            ),
                        )
                        .where(
                            Student.tenant_id == tenant_ctx.tenant_id,
                            Student.id.in_(candidate_ids),
                        )
                        .order_by(Student.student_number.asc())
                    )
                ).all()

            batch_id = uuid.uuid4() if not payload.dry_run else None
            created_assigns: list[StudentFeeAssignment] = []
            excluded: list[BulkAssignmentExclusion] = []
            dry_preview: list[FeeAssignmentItem] = []

            for student, app_name in stu_rows:
                assoc, reason = await self._evaluate_student_eligibility(
                    db, tenant_id=tenant_ctx.tenant_id, student=student, fs=fs
                )
                stu_display = (student.preferred_name or app_name).strip()
                if assoc is None:
                    excluded.append(
                        BulkAssignmentExclusion(
                            student_id=student.id,
                            student_number=student.student_number,
                            student_name=stu_display,
                            reason=reason or "Ineligible.",
                        )
                    )
                    continue
                if payload.dry_run:
                    now = datetime.now(UTC)
                    dry_preview.append(
                        FeeAssignmentItem(
                            id=uuid.uuid4(),
                            student_id=student.id,
                            student_number=student.student_number,
                            student_name=stu_display,
                            student_academic_association_id=assoc.id,
                            fee_structure_id=fs.id,
                            fee_category_id=fs.fee_category_id,
                            academic_year_id=fs.academic_year_id,
                            academic_term_id=fs.academic_term_id,
                            program_id=assoc.program_id,
                            program_code=None,
                            structure_name_snapshot=fs.name,
                            category_code_snapshot=cat.code,
                            currency=fs.currency,
                            amount_snapshot=fs.amount,
                            due_date=payload.due_date,
                            status="assigned",
                            bulk_batch_id=None,
                            notes=payload.notes,
                            created_at=now,
                            updated_at=now,
                        )
                    )
                else:
                    assign = StudentFeeAssignment(
                        tenant_id=tenant_ctx.tenant_id,
                        student_id=student.id,
                        student_academic_association_id=assoc.id,
                        fee_structure_id=fs.id,
                        fee_category_id=fs.fee_category_id,
                        academic_year_id=fs.academic_year_id,
                        academic_term_id=fs.academic_term_id,
                        program_id=assoc.program_id,
                        structure_name_snapshot=fs.name,
                        category_code_snapshot=cat.code,
                        currency=fs.currency,
                        amount_snapshot=fs.amount,
                        due_date=payload.due_date,
                        status="assigned",
                        bulk_batch_id=batch_id,
                        notes=payload.notes,
                        assigned_by_user_id=identity.user_id,
                    )
                    created_assigns.append(assign)

            if payload.dry_run:
                return FeeBulkAssignmentResponse(
                    fee_structure_id=fs.id,
                    dry_run=True,
                    bulk_batch_id=None,
                    assigned_count=len(dry_preview),
                    excluded_count=len(excluded),
                    assigned=dry_preview,
                    excluded=excluded,
                )

            try:
                for assign in created_assigns:
                    db.add(assign)
                await db.flush()
                if created_assigns:
                    add_finance_audit_event(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=identity.user_id,
                        entity_type="assignment",
                        entity_id=batch_id or fs.id,
                        action="fee_bulk_assigned",
                        new_value={
                            "fee_structure_id": str(fs.id),
                            "assigned_count": len(created_assigns),
                            "excluded_count": len(excluded),
                        },
                    )
                    await db.flush()
            except DBAPIError as exc:
                raise_finance_conflict(exc, fallback_detail="Bulk fee assignment failed.")

            assigned_items = [await self._build_assignment_item(db, a) for a in created_assigns]
            return FeeBulkAssignmentResponse(
                fee_structure_id=fs.id,
                dry_run=False,
                bulk_batch_id=batch_id,
                assigned_count=len(assigned_items),
                excluded_count=len(excluded),
                assigned=assigned_items,
                excluded=excluded,
            )

    async def cancel_or_waive_assignment(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        assignment_id: UUID,
        payload: FeeAssignmentCancelRequest,
    ) -> FeeAssignmentItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            assign = (
                await db.execute(
                    select(StudentFeeAssignment)
                    .where(
                        StudentFeeAssignment.tenant_id == tenant_ctx.tenant_id,
                        StudentFeeAssignment.id == assignment_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if assign is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FINANCE_ASSIGNMENT_NOT_FOUND",
                    title="Fee Assignment Not Found",
                    detail="Student fee assignment was not found.",
                )
            if assign.status != "assigned":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="FINANCE_ASSIGNMENT_NOT_MUTABLE",
                    title="Assignment Cannot Be Changed",
                    detail=f"Cannot transition assignment from '{assign.status}'.",
                )
            prev_status = assign.status
            assign.status = payload.status
            assign.cancelled_by_user_id = identity.user_id
            assign.cancellation_reason = payload.reason
            add_finance_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                entity_type="assignment",
                entity_id=assign.id,
                student_id=assign.student_id,
                action=f"fee_assignment_{payload.status}",
                previous_value={"status": prev_status},
                new_value={"status": assign.status},
                reason=payload.reason,
            )
            await db.flush()
            await db.refresh(assign)
            return await self._build_assignment_item(db, assign)

    # -----------------------------------------------------------------------
    # Fee Invoices, Issuing, Adjustments & Cancellation
    # -----------------------------------------------------------------------

    async def list_invoices(
        self,
        *,
        tenant_ctx: TenantContext,
        student_id: UUID | None = None,
        status_filter: InvoiceStatus | None = None,
        overdue_only: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[FeeInvoiceDTO], int]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            conds = [FeeInvoice.tenant_id == tenant_ctx.tenant_id]
            if student_id is not None:
                conds.append(FeeInvoice.student_id == student_id)
            if status_filter is not None:
                conds.append(FeeInvoice.status == status_filter)
            if overdue_only:
                today = datetime.now(UTC).date()
                conds.append(FeeInvoice.status.in_(("issued", "partially_paid", "overdue")))
                conds.append(FeeInvoice.outstanding_amount > Decimal("0.00"))
                conds.append(FeeInvoice.due_date < today)
            total = int(
                (await db.execute(select(func.count(FeeInvoice.id)).where(*conds))).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        select(FeeInvoice)
                        .where(*conds)
                        .order_by(FeeInvoice.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            return ([await self.build_invoice_dto(db, inv) for inv in rows], total)

    async def get_invoice(self, *, tenant_ctx: TenantContext, invoice_id: UUID) -> FeeInvoiceDTO:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            inv = (
                await db.execute(
                    select(FeeInvoice).where(
                        FeeInvoice.tenant_id == tenant_ctx.tenant_id,
                        FeeInvoice.id == invoice_id,
                    )
                )
            ).scalar_one_or_none()
            if inv is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FINANCE_INVOICE_NOT_FOUND",
                    title="Invoice Not Found",
                    detail="Invoice was not found in this institution.",
                )
            return await self.build_invoice_dto(db, inv)

    async def create_invoice(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: InvoiceCreateRequest,
    ) -> FeeInvoiceDTO:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            if payload.idempotency_key is not None:
                existing = (
                    await db.execute(
                        select(FeeInvoice).where(
                            FeeInvoice.tenant_id == tenant_ctx.tenant_id,
                            FeeInvoice.idempotency_key == payload.idempotency_key,
                        )
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    if existing.student_id != payload.student_id:
                        raise CampusOSError(
                            status_code=status.HTTP_409_CONFLICT,
                            code="FINANCE_IDEMPOTENCY_CONFLICT",
                            title="Idempotency Key Conflict",
                            detail="Idempotency key already belongs to another student invoice.",
                        )
                    return await self.build_invoice_dto(db, existing)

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
            subtotal = Decimal("0.00")
            item_models: list[FeeInvoiceItem] = []

            year_id = payload.academic_year_id
            term_id = payload.academic_term_id
            prog_id = payload.program_id

            if payload.assignment_ids:
                unique_ids = sorted(set(payload.assignment_ids))
                assigns = (
                    (
                        await db.execute(
                            select(StudentFeeAssignment)
                            .where(
                                StudentFeeAssignment.tenant_id == tenant_ctx.tenant_id,
                                StudentFeeAssignment.id.in_(unique_ids),
                            )
                            .order_by(StudentFeeAssignment.id.asc())
                            .with_for_update()
                        )
                    )
                    .scalars()
                    .all()
                )
                if len(assigns) != len(unique_ids):
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="FINANCE_ASSIGNMENT_NOT_FOUND",
                        title="Fee Assignment Not Found",
                        detail="One or more fee assignments were not found.",
                    )
                for assign in assigns:
                    if assign.student_id != student.id:
                        raise CampusOSError(
                            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            code="FINANCE_ASSIGNMENT_STUDENT_MISMATCH",
                            title="Assignment Student Mismatch",
                            detail=(
                                "All fee assignments on an invoice must belong to the same student."
                            ),
                        )
                    if assign.status != "assigned":
                        raise CampusOSError(
                            status_code=status.HTTP_409_CONFLICT,
                            code="FINANCE_ASSIGNMENT_ALREADY_INVOICED",
                            title="Assignment Not Invoiceable",
                            detail=(
                                f"Assignment '{assign.structure_name_snapshot}' has status "
                                f"'{assign.status}'."
                            ),
                        )
                    if assign.currency != currency:
                        raise CampusOSError(
                            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            code="FINANCE_CURRENCY_MISMATCH",
                            title="Currency Mismatch",
                            detail=(
                                f"Assignment currency '{assign.currency}' does not match "
                                f"invoice currency '{currency}'."
                            ),
                        )
                    cat = (
                        await db.execute(
                            select(FeeCategory).where(
                                FeeCategory.tenant_id == tenant_ctx.tenant_id,
                                FeeCategory.id == assign.fee_category_id,
                            )
                        )
                    ).scalar_one()
                    assign.status = "invoiced"
                    year_id = year_id or assign.academic_year_id
                    term_id = term_id or assign.academic_term_id
                    prog_id = prog_id or assign.program_id
                    line_amt = assign.amount_snapshot.quantize(Decimal("0.01"))
                    subtotal += line_amt
                    item_models.append(
                        FeeInvoiceItem(
                            tenant_id=tenant_ctx.tenant_id,
                            student_id=student.id,
                            student_fee_assignment_id=assign.id,
                            fee_category_id=assign.fee_category_id,
                            category_code_snapshot=cat.code,
                            category_name_snapshot=cat.name,
                            description_snapshot=assign.structure_name_snapshot,
                            currency=currency,
                            quantity=1,
                            unit_amount=line_amt,
                            line_total=line_amt,
                        )
                    )

            for manual in payload.items:
                cat = (
                    await db.execute(
                        select(FeeCategory).where(
                            FeeCategory.tenant_id == tenant_ctx.tenant_id,
                            FeeCategory.id == manual.fee_category_id,
                        )
                    )
                ).scalar_one_or_none()
                if cat is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="FINANCE_CATEGORY_NOT_FOUND",
                        title="Fee Category Not Found",
                        detail="Referenced fee category was not found in this institution.",
                    )
                line_total = (manual.unit_amount * manual.quantity).quantize(Decimal("0.01"))
                subtotal += line_total
                item_models.append(
                    FeeInvoiceItem(
                        tenant_id=tenant_ctx.tenant_id,
                        student_id=student.id,
                        student_fee_assignment_id=None,
                        fee_category_id=cat.id,
                        category_code_snapshot=cat.code,
                        category_name_snapshot=cat.name,
                        description_snapshot=manual.description,
                        currency=currency,
                        quantity=manual.quantity,
                        unit_amount=manual.unit_amount,
                        line_total=line_total,
                    )
                )

            issue_dt: date | None = None
            inv_num: str | None = None
            issued_at: datetime | None = None
            issued_by: UUID | None = None
            inv_status: str = "draft"
            if payload.issue_immediately:
                issue_dt = payload.issue_date or datetime.now(UTC).date()
                inv_num = await allocate_next_finance_number(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    counter_type="invoice",
                    year=issue_dt.year,
                )
                issued_at = datetime.now(UTC)
                issued_by = identity.user_id
                inv_status = "paid" if subtotal == Decimal("0.00") else "issued"

            # Insert parent invoice in draft so trg_protect_issued_fee_invoice_items
            # permits line-item creation before locking the snapshot via issue transition.
            inv = FeeInvoice(
                tenant_id=tenant_ctx.tenant_id,
                invoice_number=None,
                student_id=student.id,
                academic_year_id=year_id,
                academic_term_id=term_id,
                program_id=prog_id,
                issue_date=None,
                due_date=payload.due_date,
                currency=currency,
                subtotal_amount=subtotal,
                adjustment_amount=Decimal("0.00"),
                total_amount=subtotal,
                paid_amount=Decimal("0.00"),
                outstanding_amount=subtotal,
                status="draft",
                notes=payload.notes,
                idempotency_key=payload.idempotency_key,
                issued_at=None,
                issued_by_user_id=None,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            try:
                db.add(inv)
                await db.flush()
                for it in item_models:
                    it.invoice_id = inv.id
                    db.add(it)
                await db.flush()
                if payload.issue_immediately:
                    inv.invoice_number = inv_num
                    inv.issue_date = issue_dt
                    inv.issued_at = issued_at
                    inv.issued_by_user_id = issued_by
                    inv.status = inv_status
                    await db.flush()
                add_finance_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="invoice",
                    entity_id=inv.id,
                    student_id=student.id,
                    action="invoice_issued" if payload.issue_immediately else "invoice_created",
                    new_value={
                        "invoice_number": inv.invoice_number,
                        "currency": inv.currency,
                        "total_amount": _money_str(inv.total_amount),
                        "status": inv.status,
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                raise_finance_conflict(exc, fallback_detail="Could not create invoice.")
            await db.refresh(inv)
            return await self.build_invoice_dto(db, inv)

    async def issue_invoice(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        invoice_id: UUID,
        payload: InvoiceIssueRequest,
    ) -> FeeInvoiceDTO:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            inv = (
                await db.execute(
                    select(FeeInvoice)
                    .where(
                        FeeInvoice.tenant_id == tenant_ctx.tenant_id,
                        FeeInvoice.id == invoice_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if inv is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FINANCE_INVOICE_NOT_FOUND",
                    title="Invoice Not Found",
                    detail="Invoice was not found in this institution.",
                )
            if inv.status != "draft":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="FINANCE_INVOICE_NOT_DRAFT",
                    title="Invoice Already Issued or Closed",
                    detail=f"Cannot issue invoice in status '{inv.status}'.",
                )
            item_count = int(
                (
                    await db.execute(
                        select(func.count(FeeInvoiceItem.id)).where(
                            FeeInvoiceItem.tenant_id == tenant_ctx.tenant_id,
                            FeeInvoiceItem.invoice_id == inv.id,
                        )
                    )
                ).scalar_one()
            )
            if item_count < 1:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="FINANCE_INVOICE_EMPTY",
                    title="Invoice Has No Line Items",
                    detail="Cannot issue an invoice with zero line items.",
                )

            issue_dt = payload.issue_date or datetime.now(UTC).date()
            inv_num = await allocate_next_finance_number(
                db,
                tenant_id=tenant_ctx.tenant_id,
                counter_type="invoice",
                year=issue_dt.year,
            )
            inv.invoice_number = inv_num
            inv.issue_date = issue_dt
            inv.issued_at = datetime.now(UTC)
            inv.issued_by_user_id = identity.user_id
            inv.updated_by_user_id = identity.user_id
            inv.status = "paid" if inv.total_amount == Decimal("0.00") else "issued"

            try:
                add_finance_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="invoice",
                    entity_id=inv.id,
                    student_id=inv.student_id,
                    action="invoice_issued",
                    previous_value={"status": "draft", "invoice_number": None},
                    new_value={
                        "status": inv.status,
                        "invoice_number": inv.invoice_number,
                        "total_amount": _money_str(inv.total_amount),
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                raise_finance_conflict(exc, fallback_detail="Could not issue invoice.")
            await db.refresh(inv)
            return await self.build_invoice_dto(db, inv)

    async def adjust_invoice(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        invoice_id: UUID,
        payload: InvoiceAdjustRequest,
    ) -> FeeInvoiceDTO:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            inv = (
                await db.execute(
                    select(FeeInvoice)
                    .where(
                        FeeInvoice.tenant_id == tenant_ctx.tenant_id,
                        FeeInvoice.id == invoice_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if inv is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FINANCE_INVOICE_NOT_FOUND",
                    title="Invoice Not Found",
                    detail="Invoice was not found.",
                )
            if inv.status not in {"issued", "partially_paid", "overdue"}:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="FINANCE_INVOICE_NOT_ADJUSTABLE",
                    title="Invoice Not Adjustable",
                    detail=f"Cannot adjust invoice in status '{inv.status}'.",
                )
            if payload.adjustment_type in {"waiver", "discount"} and payload.amount > Decimal("0"):
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="FINANCE_ADJUSTMENT_SIGN_INVALID",
                    title="Invalid Adjustment Sign",
                    detail=f"'{payload.adjustment_type}' adjustments must use a negative amount.",
                )
            if payload.adjustment_type == "late_fee" and payload.amount < Decimal("0"):
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="FINANCE_ADJUSTMENT_SIGN_INVALID",
                    title="Invalid Adjustment Sign",
                    detail="late_fee adjustments must use a positive amount.",
                )

            new_adj = (inv.adjustment_amount + payload.amount).quantize(Decimal("0.01"))
            new_total = (inv.subtotal_amount + new_adj).quantize(Decimal("0.01"))
            if new_total < inv.paid_amount or new_total < Decimal("0.00"):
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="FINANCE_NEGATIVE_BALANCE_FORBIDDEN",
                    title="Adjustment Exceeds Remaining Balance",
                    detail=(
                        "Adjustment cannot reduce invoice total below already-paid verified amount."
                    ),
                )

            prev = {
                "adjustment_amount": _money_str(inv.adjustment_amount),
                "total_amount": _money_str(inv.total_amount),
                "outstanding_amount": _money_str(inv.outstanding_amount),
                "status": inv.status,
            }
            adj_row = FeeInvoiceAdjustment(
                tenant_id=tenant_ctx.tenant_id,
                invoice_id=inv.id,
                currency=inv.currency,
                adjustment_type=payload.adjustment_type,
                amount=payload.amount,
                reason=payload.reason,
                created_by_user_id=identity.user_id,
            )
            db.add(adj_row)
            await db.flush()

            inv.adjustment_amount = new_adj
            inv.total_amount = new_total
            inv.outstanding_amount = (new_total - inv.paid_amount).quantize(Decimal("0.01"))
            inv.status = (
                "paid"
                if inv.outstanding_amount == Decimal("0.00")
                else ("partially_paid" if inv.paid_amount > Decimal("0.00") else "issued")
            )
            inv.updated_by_user_id = identity.user_id

            try:
                add_finance_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="invoice",
                    entity_id=inv.id,
                    student_id=inv.student_id,
                    action="invoice_adjusted",
                    previous_value=prev,
                    new_value={
                        "adjustment_amount": _money_str(inv.adjustment_amount),
                        "total_amount": _money_str(inv.total_amount),
                        "outstanding_amount": _money_str(inv.outstanding_amount),
                        "status": inv.status,
                    },
                    reason=payload.reason,
                )
                await db.flush()
            except DBAPIError as exc:
                raise_finance_conflict(exc, fallback_detail="Could not apply invoice adjustment.")
            await db.refresh(inv)
            return await self.build_invoice_dto(db, inv)

    async def cancel_invoice(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        invoice_id: UUID,
        payload: InvoiceCancelRequest,
    ) -> FeeInvoiceDTO:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            inv = (
                await db.execute(
                    select(FeeInvoice)
                    .where(
                        FeeInvoice.tenant_id == tenant_ctx.tenant_id,
                        FeeInvoice.id == invoice_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if inv is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FINANCE_INVOICE_NOT_FOUND",
                    title="Invoice Not Found",
                    detail="Invoice was not found.",
                )
            if inv.status == "cancelled":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="FINANCE_INVOICE_ALREADY_CANCELLED",
                    title="Invoice Already Cancelled",
                    detail="This invoice is already cancelled.",
                )
            if inv.paid_amount > Decimal("0.00"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="FINANCE_INVOICE_HAS_PAYMENTS",
                    title="Invoice Has Verified Payments",
                    detail="Reverse verified payment allocations before cancelling this invoice.",
                )

            prev = {"status": inv.status, "invoice_number": inv.invoice_number}
            if inv.status == "draft":
                # Satisfy ck_fee_invoices_number_on_issue when cancelling a draft
                inv.invoice_number = await allocate_next_finance_number(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    counter_type="invoice",
                    year=datetime.now(UTC).year,
                )
                # Release draft assignments so they can be re-invoiced cleanly
                assign_ids = list(
                    (
                        await db.execute(
                            select(FeeInvoiceItem.student_fee_assignment_id).where(
                                FeeInvoiceItem.tenant_id == tenant_ctx.tenant_id,
                                FeeInvoiceItem.invoice_id == inv.id,
                                FeeInvoiceItem.student_fee_assignment_id.is_not(None),
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                if assign_ids:
                    for assign in (
                        (
                            await db.execute(
                                select(StudentFeeAssignment)
                                .where(
                                    StudentFeeAssignment.tenant_id == tenant_ctx.tenant_id,
                                    StudentFeeAssignment.id.in_(assign_ids),
                                )
                                .with_for_update()
                            )
                        )
                        .scalars()
                        .all()
                    ):
                        assign.status = "cancelled"
                        assign.cancelled_by_user_id = identity.user_id
                        assign.cancellation_reason = payload.reason

            inv.status = "cancelled"
            inv.cancelled_at = datetime.now(UTC)
            inv.cancelled_by_user_id = identity.user_id
            inv.cancellation_reason = payload.reason
            inv.updated_by_user_id = identity.user_id

            try:
                add_finance_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="invoice",
                    entity_id=inv.id,
                    student_id=inv.student_id,
                    action="invoice_cancelled",
                    previous_value=prev,
                    new_value={"status": "cancelled", "invoice_number": inv.invoice_number},
                    reason=payload.reason,
                )
                await db.flush()
            except DBAPIError as exc:
                raise_finance_conflict(exc, fallback_detail="Could not cancel invoice.")
            await db.refresh(inv)
            return await self.build_invoice_dto(db, inv)
