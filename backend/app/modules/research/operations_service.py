"""Research Funding, Milestones, Publications, Reports & Audit service (`CAMPUSOS-021`)."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.security import RoleKey, UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.access.dependencies import record_authz_denial
from app.modules.access.models import Department
from app.modules.auth.models import User
from app.modules.research.helpers import (
    ResearchAccessScope,
    add_research_audit_event,
    allocate_research_code,
    allocation_audit_snapshot,
    award_audit_snapshot,
    has_staff_research_permission,
    milestone_audit_snapshot,
    money_str,
    project_visibility_clauses,
    publication_audit_snapshot,
    raise_research_conflict,
    resolve_research_access,
)
from app.modules.research.models import (
    ResearchAuditEvent,
    ResearchFundingAllocation,
    ResearchFundingAward,
    ResearchMilestone,
    ResearchProject,
    ResearchProposal,
    ResearchPublication,
    ResearchPublicationAuthor,
    ResearchTeamMember,
)
from app.modules.research.schemas import (
    FundingAllocationCreateRequest,
    FundingAllocationItem,
    FundingAllocationUpdateRequest,
    FundingAwardCreateRequest,
    FundingAwardDetailResponse,
    FundingAwardItem,
    FundingAwardListResponse,
    FundingAwardUpdateRequest,
    MilestoneCreateRequest,
    MilestoneDeliverableSubmitRequest,
    MilestoneItem,
    MilestoneListResponse,
    MilestoneReviewRequest,
    MilestoneUpdateRequest,
    PublicationAuthorItem,
    PublicationCreateRequest,
    PublicationItem,
    PublicationListResponse,
    PublicationUpdateRequest,
    PublicationVerifyRequest,
    ResearchAuditEventItem,
    ResearchAuditListResponse,
    ResearchCurrencyTotal,
    ResearchDepartmentSummary,
    ResearchReportsResponse,
    ResearchSummaryResponse,
)

_ALLOWED_AWARD_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"active", "cancelled"}),
    "active": frozenset({"on_hold", "completed", "cancelled"}),
    "on_hold": frozenset({"active", "cancelled"}),
    "completed": frozenset(),
    "cancelled": frozenset(),
}


def _funding_visibility_clauses(identity: UserIdentity, scope: ResearchAccessScope) -> list[Any]:
    clauses: list[Any] = []
    if scope.institution_wide:
        return clauses
    if scope.department_ids:
        clauses.append(ResearchFundingAward.department_id.in_(scope.department_ids))
    if scope.faculty_own_only:
        is_proj_member = exists(
            select(ResearchProject.id).where(
                ResearchProject.tenant_id == ResearchFundingAward.tenant_id,
                ResearchProject.id == ResearchFundingAward.project_id,
                or_(
                    ResearchProject.pi_user_id == identity.user_id,
                    ResearchProject.created_by_user_id == identity.user_id,
                    exists(
                        select(ResearchTeamMember.id).where(
                            ResearchTeamMember.tenant_id == ResearchProject.tenant_id,
                            ResearchTeamMember.project_id == ResearchProject.id,
                            ResearchTeamMember.user_id == identity.user_id,
                            ResearchTeamMember.is_active.is_(True),
                        )
                    ),
                ),
            )
        )
        clauses.append(is_proj_member)
    if not clauses:
        return [ResearchFundingAward.id.is_(None)]
    return [or_(*clauses)]


def _publication_visibility_clauses(
    identity: UserIdentity, scope: ResearchAccessScope
) -> list[Any]:
    clauses: list[Any] = []
    if scope.institution_wide:
        return clauses
    if scope.department_ids:
        clauses.append(ResearchPublication.department_id.in_(scope.department_ids))
    if scope.faculty_own_only:
        is_author = exists(
            select(ResearchPublicationAuthor.id).where(
                ResearchPublicationAuthor.tenant_id == ResearchPublication.tenant_id,
                ResearchPublicationAuthor.publication_id == ResearchPublication.id,
                ResearchPublicationAuthor.user_id == identity.user_id,
                ResearchPublicationAuthor.is_active.is_(True),
            )
        )
        is_proj_member = exists(
            select(ResearchProject.id).where(
                ResearchProject.tenant_id == ResearchPublication.tenant_id,
                ResearchProject.id == ResearchPublication.project_id,
                or_(
                    ResearchProject.pi_user_id == identity.user_id,
                    ResearchProject.created_by_user_id == identity.user_id,
                    exists(
                        select(ResearchTeamMember.id).where(
                            ResearchTeamMember.tenant_id == ResearchProject.tenant_id,
                            ResearchTeamMember.project_id == ResearchProject.id,
                            ResearchTeamMember.user_id == identity.user_id,
                            ResearchTeamMember.is_active.is_(True),
                        )
                    ),
                ),
            )
        )
        clauses.append(
            or_(
                ResearchPublication.created_by_user_id == identity.user_id,
                is_author,
                and_(ResearchPublication.project_id.is_not(None), is_proj_member),
            )
        )
    if scope.student_own_only:
        is_stu_author = exists(
            select(ResearchPublicationAuthor.id).where(
                ResearchPublicationAuthor.tenant_id == ResearchPublication.tenant_id,
                ResearchPublicationAuthor.publication_id == ResearchPublication.id,
                ResearchPublicationAuthor.user_id == identity.user_id,
                ResearchPublicationAuthor.is_active.is_(True),
            )
        )
        is_stu_proj = exists(
            select(ResearchProject.id).where(
                ResearchProject.tenant_id == ResearchPublication.tenant_id,
                ResearchProject.id == ResearchPublication.project_id,
                ResearchProject.confidentiality_level != "restricted",
                exists(
                    select(ResearchTeamMember.id).where(
                        ResearchTeamMember.tenant_id == ResearchProject.tenant_id,
                        ResearchTeamMember.project_id == ResearchProject.id,
                        ResearchTeamMember.user_id == identity.user_id,
                        ResearchTeamMember.is_active.is_(True),
                    )
                ),
            )
        )
        clauses.append(
            or_(
                is_stu_author,
                and_(
                    ResearchPublication.project_id.is_not(None),
                    is_stu_proj,
                    ResearchPublication.is_public_metadata.is_(True),
                ),
            )
        )
    if not clauses:
        return [ResearchPublication.id.is_(None)]
    return [or_(*clauses)]


class ResearchOperationsService:
    """Service layer for Funding, Milestones, Publications, Reports, and Audit Trail."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db_manager = db_manager

    async def _deny(
        self,
        *,
        identity: UserIdentity,
        tenant_id: UUID,
        resource_type: str,
        resource_id: str | None,
        reason: str,
    ) -> None:
        await record_authz_denial(
            self._db_manager,
            actor_user_id=identity.user_id,
            tenant_id=tenant_id,
            membership_id=identity.membership_id,
            action="authz.denied",
            resource_type=resource_type,
            resource_id=resource_id,
            reason=reason,
        )
        raise CampusOSError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="AUTHORIZATION_DENIED",
            title="Access Denied",
            detail=reason,
        )

    # ------------------------------------------------------------------
    # Funding Awards & Allocations
    # ------------------------------------------------------------------

    async def _hydrate_awards(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        awards: list[ResearchFundingAward],
        identity: UserIdentity,
    ) -> list[FundingAwardItem]:
        if not awards:
            return []
        award_ids = [a.id for a in awards]
        proj_ids = {a.project_id for a in awards}
        dept_ids = {a.department_id for a in awards}

        projs = {
            p.id: p
            for p in (
                await db.execute(
                    select(ResearchProject).where(
                        ResearchProject.tenant_id == tenant_id, ResearchProject.id.in_(proj_ids)
                    )
                )
            ).scalars()
        }
        depts = {
            d.id: d
            for d in (
                await db.execute(
                    select(Department).where(
                        Department.tenant_id == tenant_id, Department.id.in_(dept_ids)
                    )
                )
            ).scalars()
        }
        alloc_totals = {
            row[0]: (row[1] or Decimal("0.00"), row[2] or Decimal("0.00"))
            for row in (
                await db.execute(
                    select(
                        ResearchFundingAllocation.award_id,
                        func.coalesce(func.sum(ResearchFundingAllocation.allocated_amount), 0),
                        func.coalesce(func.sum(ResearchFundingAllocation.utilized_amount), 0),
                    )
                    .where(
                        ResearchFundingAllocation.tenant_id == tenant_id,
                        ResearchFundingAllocation.award_id.in_(award_ids),
                    )
                    .group_by(ResearchFundingAllocation.award_id)
                )
            ).all()
        }
        is_finance_viewer = any(b.role == RoleKey.FINANCE_STAFF for b in identity.roles)

        items: list[FundingAwardItem] = []
        for a in awards:
            proj = projs.get(a.project_id)
            dept = depts.get(a.department_id)
            alloc_sum, util_sum = alloc_totals.get(a.id, (Decimal("0.00"), Decimal("0.00")))
            alloc_dec = Decimal(str(alloc_sum)).quantize(Decimal("0.01"))
            util_dec = Decimal(str(util_sum)).quantize(Decimal("0.01"))
            unalloc_dec = (a.awarded_amount - alloc_dec).quantize(Decimal("0.01"))
            can_see_notes = (
                has_staff_research_permission(identity, "research.funding.manage", a.department_id)
                or is_finance_viewer
            )
            items.append(
                FundingAwardItem(
                    id=a.id,
                    tenant_id=a.tenant_id,
                    award_code=a.award_code,
                    project_id=a.project_id,
                    project_code=proj.project_code if proj else None,
                    project_title=proj.title if proj else None,
                    proposal_id=a.proposal_id,
                    department_id=a.department_id,
                    department_code=dept.code if dept else None,
                    department_name=dept.name if dept else None,
                    funding_source=a.funding_source,
                    funding_type=a.funding_type,  # type: ignore[arg-type]
                    sponsor_name=a.sponsor_name,
                    award_reference_number=a.award_reference_number,
                    awarded_amount=money_str(a.awarded_amount),
                    allocated_total=money_str(alloc_dec),
                    utilized_total=money_str(util_dec),
                    unallocated_amount=money_str(unalloc_dec),
                    currency=a.currency,
                    start_date=a.start_date,
                    end_date=a.end_date,
                    status=a.status,  # type: ignore[arg-type]
                    finance_cost_center_code=a.finance_cost_center_code,
                    notes=a.notes if can_see_notes else None,
                    created_at=a.created_at,
                    updated_at=a.updated_at,
                )
            )
        return items

    def _serialize_allocation(self, al: ResearchFundingAllocation) -> FundingAllocationItem:
        rem = (al.allocated_amount - al.utilized_amount).quantize(Decimal("0.01"))
        return FundingAllocationItem(
            id=al.id,
            tenant_id=al.tenant_id,
            award_id=al.award_id,
            budget_head=al.budget_head,  # type: ignore[arg-type]
            description=al.description,
            fiscal_year=al.fiscal_year,
            allocated_amount=money_str(al.allocated_amount),
            utilized_amount=money_str(al.utilized_amount),
            remaining_amount=money_str(rem),
            currency=al.currency,
            status=al.status,  # type: ignore[arg-type]
            created_at=al.created_at,
            updated_at=al.updated_at,
        )

    async def list_funding_awards(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        project_id: UUID | None = None,
        status_filter: str | None = None,
        funding_type: str | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> FundingAwardListResponse:
        scope = resolve_research_access(identity, "research.funding.view")
        if not scope.has_access:
            await self._deny(
                identity=identity,
                tenant_id=tenant_context.tenant_id,
                resource_type="research_funding_award",
                resource_id=None,
                reason="Missing permission 'research.funding.view'.",
            )

        async with self._db_manager.tenant_session(tenant_context) as db:
            filters: list[Any] = [
                ResearchFundingAward.tenant_id == tenant_context.tenant_id,
                *_funding_visibility_clauses(identity, scope),
            ]
            if project_id is not None:
                filters.append(ResearchFundingAward.project_id == project_id)
            if status_filter:
                filters.append(ResearchFundingAward.status == status_filter)
            if funding_type:
                filters.append(ResearchFundingAward.funding_type == funding_type)
            if search and search.strip():
                like = f"%{search.strip()}%"
                filters.append(
                    or_(
                        ResearchFundingAward.award_code.ilike(like),
                        ResearchFundingAward.sponsor_name.ilike(like),
                        ResearchFundingAward.funding_source.ilike(like),
                        ResearchFundingAward.award_reference_number.ilike(like),
                    )
                )

            total = (
                await db.execute(select(func.count(ResearchFundingAward.id)).where(*filters))
            ).scalar_one()
            rows = (
                (
                    await db.execute(
                        select(ResearchFundingAward)
                        .where(*filters)
                        .order_by(ResearchFundingAward.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = await self._hydrate_awards(
                db, tenant_id=tenant_context.tenant_id, awards=list(rows), identity=identity
            )
            return FundingAwardListResponse(
                items=items, total=int(total), limit=limit, offset=offset
            )

    async def get_funding_award_detail(
        self, *, tenant_context: TenantContext, identity: UserIdentity, award_id: UUID
    ) -> FundingAwardDetailResponse:
        scope = resolve_research_access(identity, "research.funding.view")
        if not scope.has_access:
            await self._deny(
                identity=identity,
                tenant_id=tenant_context.tenant_id,
                resource_type="research_funding_award",
                resource_id=str(award_id),
                reason="Missing permission 'research.funding.view'.",
            )
        async with self._db_manager.tenant_session(tenant_context) as db:
            award = (
                await db.execute(
                    select(ResearchFundingAward).where(
                        ResearchFundingAward.tenant_id == tenant_context.tenant_id,
                        ResearchFundingAward.id == award_id,
                        *_funding_visibility_clauses(identity, scope),
                    )
                )
            ).scalar_one_or_none()
            if award is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_AWARD_NOT_FOUND",
                    title="Funding award not found",
                    detail="Funding award was not found within your authorized scope.",
                )
            award_dto = (
                await self._hydrate_awards(
                    db, tenant_id=tenant_context.tenant_id, awards=[award], identity=identity
                )
            )[0]
            allocs = (
                (
                    await db.execute(
                        select(ResearchFundingAllocation)
                        .where(
                            ResearchFundingAllocation.tenant_id == tenant_context.tenant_id,
                            ResearchFundingAllocation.award_id == award.id,
                        )
                        .order_by(ResearchFundingAllocation.created_at.asc())
                    )
                )
                .scalars()
                .all()
            )
            return FundingAwardDetailResponse(
                award=award_dto,
                allocations=[self._serialize_allocation(al) for al in allocs],
            )

    async def create_funding_award(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: FundingAwardCreateRequest,
    ) -> FundingAwardDetailResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            proj = (
                await db.execute(
                    select(ResearchProject)
                    .where(
                        ResearchProject.tenant_id == tenant_context.tenant_id,
                        ResearchProject.id == payload.project_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if proj is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_PROJECT_NOT_FOUND",
                    title="Research project not found",
                    detail="Linked research project was not found.",
                )

            if not has_staff_research_permission(
                identity, "research.funding.manage", proj.department_id
            ):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    resource_type="research_funding_award",
                    resource_id=str(proj.id),
                    reason="Actor lacks research.funding.manage for project department.",
                )

            if payload.proposal_id is not None:
                prop = (
                    await db.execute(
                        select(ResearchProposal.id).where(
                            ResearchProposal.tenant_id == tenant_context.tenant_id,
                            ResearchProposal.id == payload.proposal_id,
                        )
                    )
                ).scalar_one_or_none()
                if prop is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="RESEARCH_PROPOSAL_NOT_FOUND",
                        title="Proposal not found",
                        detail="Linked research proposal was not found.",
                    )

            code = await allocate_research_code(
                db, tenant_id=tenant_context.tenant_id, counter_type="award", prefix="RFA"
            )
            award = ResearchFundingAward(
                tenant_id=tenant_context.tenant_id,
                award_code=code,
                project_id=proj.id,
                proposal_id=payload.proposal_id,
                department_id=proj.department_id,
                funding_source=payload.funding_source,
                funding_type=payload.funding_type,
                sponsor_name=payload.sponsor_name,
                award_reference_number=payload.award_reference_number,
                normalized_award_ref=payload.award_reference_number.strip().upper(),
                awarded_amount=payload.awarded_amount,
                currency=payload.currency,
                start_date=payload.start_date,
                end_date=payload.end_date,
                status=payload.status,
                finance_cost_center_code=payload.finance_cost_center_code,
                notes=payload.notes,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            try:
                db.add(award)
                await db.flush()
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="funding_award",
                    entity_id=award.id,
                    actor_user_id=identity.user_id,
                    action="research.funding_award.created",
                    new_value=award_audit_snapshot(award),
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to create funding award.")

            award_dto = (
                await self._hydrate_awards(
                    db, tenant_id=tenant_context.tenant_id, awards=[award], identity=identity
                )
            )[0]
            return FundingAwardDetailResponse(award=award_dto, allocations=[])

    async def update_funding_award(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        award_id: UUID,
        payload: FundingAwardUpdateRequest,
    ) -> FundingAwardDetailResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            award = (
                await db.execute(
                    select(ResearchFundingAward)
                    .where(
                        ResearchFundingAward.tenant_id == tenant_context.tenant_id,
                        ResearchFundingAward.id == award_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if award is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_AWARD_NOT_FOUND",
                    title="Funding award not found",
                    detail="Funding award was not found.",
                )

            if not has_staff_research_permission(
                identity, "research.funding.manage", award.department_id
            ):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    resource_type="research_funding_award",
                    resource_id=str(award.id),
                    reason="Actor lacks research.funding.manage for award department.",
                )

            if award.status in ("completed", "cancelled"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="RESEARCH_FUNDING_TERMINAL",
                    title="Funding award terminal",
                    detail=f"Terminal award '{award.status}' cannot be updated.",
                )

            prev_snapshot = award_audit_snapshot(award)
            if payload.status is not None and payload.status != award.status:
                if payload.status not in _ALLOWED_AWARD_TRANSITIONS.get(award.status, frozenset()):
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="RESEARCH_INVALID_TRANSITION",
                        title="Invalid funding award transition",
                        detail=(
                            f"Cannot transition award from '{award.status}' to '{payload.status}'."
                        ),
                    )
                award.status = payload.status

            if payload.end_date is not None:
                if payload.end_date < award.start_date:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        code="RESEARCH_INVALID_DATES",
                        title="Invalid dates",
                        detail="end_date cannot be earlier than start_date.",
                    )
                award.end_date = payload.end_date

            if payload.awarded_amount is not None:
                alloc_sum = (
                    await db.execute(
                        select(
                            func.coalesce(func.sum(ResearchFundingAllocation.allocated_amount), 0)
                        ).where(
                            ResearchFundingAllocation.tenant_id == tenant_context.tenant_id,
                            ResearchFundingAllocation.award_id == award.id,
                        )
                    )
                ).scalar_one()
                if payload.awarded_amount < Decimal(str(alloc_sum)):
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="RESEARCH_ALLOCATION_EXCEEDS_AWARD",
                        title="Award amount below allocations",
                        detail="awarded_amount cannot be reduced below already allocated funds.",
                    )
                award.awarded_amount = payload.awarded_amount

            if payload.funding_source is not None:
                award.funding_source = payload.funding_source
            if payload.sponsor_name is not None:
                award.sponsor_name = payload.sponsor_name
            if payload.finance_cost_center_code is not None:
                award.finance_cost_center_code = payload.finance_cost_center_code
            if payload.notes is not None:
                award.notes = payload.notes
            award.updated_by_user_id = identity.user_id

            try:
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="funding_award",
                    entity_id=award.id,
                    actor_user_id=identity.user_id,
                    action="research.funding_award.updated",
                    previous_value=prev_snapshot,
                    new_value=award_audit_snapshot(award),
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to update funding award.")

            await db.refresh(award)
            award_dto = (
                await self._hydrate_awards(
                    db, tenant_id=tenant_context.tenant_id, awards=[award], identity=identity
                )
            )[0]
            allocs = (
                (
                    await db.execute(
                        select(ResearchFundingAllocation)
                        .where(
                            ResearchFundingAllocation.tenant_id == tenant_context.tenant_id,
                            ResearchFundingAllocation.award_id == award.id,
                        )
                        .order_by(ResearchFundingAllocation.created_at.asc())
                    )
                )
                .scalars()
                .all()
            )
            return FundingAwardDetailResponse(
                award=award_dto,
                allocations=[self._serialize_allocation(al) for al in allocs],
            )

    async def create_funding_allocation(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        award_id: UUID,
        payload: FundingAllocationCreateRequest,
    ) -> FundingAllocationItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            award = (
                await db.execute(
                    select(ResearchFundingAward)
                    .where(
                        ResearchFundingAward.tenant_id == tenant_context.tenant_id,
                        ResearchFundingAward.id == award_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if award is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_AWARD_NOT_FOUND",
                    title="Funding award not found",
                    detail="Funding award was not found.",
                )

            if not has_staff_research_permission(
                identity, "research.funding.manage", award.department_id
            ):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    resource_type="research_funding_allocation",
                    resource_id=str(award.id),
                    reason="Actor lacks research.funding.manage for award department.",
                )

            alloc = ResearchFundingAllocation(
                tenant_id=tenant_context.tenant_id,
                award_id=award.id,
                budget_head=payload.budget_head,
                description=payload.description,
                fiscal_year=payload.fiscal_year,
                allocated_amount=payload.allocated_amount,
                utilized_amount=payload.utilized_amount,
                currency=award.currency,
                status="exhausted"
                if payload.utilized_amount == payload.allocated_amount
                and payload.allocated_amount > Decimal("0")
                else "active",
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            try:
                db.add(alloc)
                await db.flush()
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="funding_allocation",
                    entity_id=alloc.id,
                    actor_user_id=identity.user_id,
                    action="research.funding_allocation.created",
                    new_value=allocation_audit_snapshot(alloc),
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to allocate research funding.")

            return self._serialize_allocation(alloc)

    async def update_funding_allocation(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        allocation_id: UUID,
        payload: FundingAllocationUpdateRequest,
    ) -> FundingAllocationItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            alloc = (
                await db.execute(
                    select(ResearchFundingAllocation)
                    .where(
                        ResearchFundingAllocation.tenant_id == tenant_context.tenant_id,
                        ResearchFundingAllocation.id == allocation_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if alloc is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_ALLOCATION_NOT_FOUND",
                    title="Allocation not found",
                    detail="Funding allocation record was not found.",
                )

            award = (
                await db.execute(
                    select(ResearchFundingAward)
                    .where(
                        ResearchFundingAward.tenant_id == tenant_context.tenant_id,
                        ResearchFundingAward.id == alloc.award_id,
                    )
                    .with_for_update()
                )
            ).scalar_one()

            if not has_staff_research_permission(
                identity, "research.funding.manage", award.department_id
            ):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    resource_type="research_funding_allocation",
                    resource_id=str(alloc.id),
                    reason="Actor lacks research.funding.manage.",
                )

            prev_snapshot = allocation_audit_snapshot(alloc)
            new_alloc = (
                payload.allocated_amount
                if payload.allocated_amount is not None
                else alloc.allocated_amount
            )
            new_util = (
                payload.utilized_amount
                if payload.utilized_amount is not None
                else alloc.utilized_amount
            )
            if new_util > new_alloc:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="RESEARCH_INVALID_UTILIZATION",
                    title="Utilization exceeds allocation",
                    detail="utilized_amount cannot exceed allocated_amount.",
                )

            alloc.allocated_amount = new_alloc
            alloc.utilized_amount = new_util
            if payload.description is not None:
                alloc.description = payload.description
            if payload.status is not None:
                alloc.status = payload.status
            alloc.updated_by_user_id = identity.user_id

            try:
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="funding_allocation",
                    entity_id=alloc.id,
                    actor_user_id=identity.user_id,
                    action="research.funding_allocation.updated",
                    previous_value=prev_snapshot,
                    new_value=allocation_audit_snapshot(alloc),
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to update allocation.")

            await db.refresh(alloc)
            return self._serialize_allocation(alloc)

    # ------------------------------------------------------------------
    # Milestones & Deliverables
    # ------------------------------------------------------------------

    async def _hydrate_milestones(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        milestones: list[ResearchMilestone],
    ) -> list[MilestoneItem]:
        if not milestones:
            return []
        proj_ids = {m.project_id for m in milestones}
        mem_ids = {
            m.responsible_member_id for m in milestones if m.responsible_member_id is not None
        }
        projs = {
            p.id: p
            for p in (
                await db.execute(
                    select(ResearchProject).where(
                        ResearchProject.tenant_id == tenant_id, ResearchProject.id.in_(proj_ids)
                    )
                )
            ).scalars()
        }
        members = (
            {
                tm.id: tm
                for tm in (
                    await db.execute(
                        select(ResearchTeamMember).where(
                            ResearchTeamMember.tenant_id == tenant_id,
                            ResearchTeamMember.id.in_(mem_ids),
                        )
                    )
                ).scalars()
            }
            if mem_ids
            else {}
        )
        uids = {tm.user_id for tm in members.values() if tm.user_id is not None}
        users = (
            {u.id: u for u in (await db.execute(select(User).where(User.id.in_(uids)))).scalars()}
            if uids
            else {}
        )

        items: list[MilestoneItem] = []
        for m in milestones:
            proj = projs.get(m.project_id)
            tm = members.get(m.responsible_member_id) if m.responsible_member_id else None
            tm_name: str | None = None
            if tm is not None:
                u = users.get(tm.user_id) if tm.user_id else None
                tm_name = u.full_name if u else tm.external_name
            items.append(
                MilestoneItem(
                    id=m.id,
                    tenant_id=m.tenant_id,
                    project_id=m.project_id,
                    project_code=proj.project_code if proj else None,
                    project_title=proj.title if proj else None,
                    title=m.title,
                    description=m.description,
                    responsible_member_id=m.responsible_member_id,
                    responsible_member_name=tm_name,
                    planned_due_date=m.planned_due_date,
                    actual_completion_date=m.actual_completion_date,
                    status=m.status,  # type: ignore[arg-type]
                    submission_state=m.submission_state,  # type: ignore[arg-type]
                    deliverable_description=m.deliverable_description,
                    evidence_reference_code=m.evidence_reference_code,
                    evidence_summary=m.evidence_summary,
                    review_feedback=m.review_feedback,
                    submitted_at=m.submitted_at,
                    reviewed_at=m.reviewed_at,
                    created_at=m.created_at,
                    updated_at=m.updated_at,
                )
            )
        return items

    async def list_milestones(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        project_id: UUID | None = None,
        status_filter: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> MilestoneListResponse:
        scope = resolve_research_access(identity, "research.milestone.view")
        if not scope.has_access:
            await self._deny(
                identity=identity,
                tenant_id=tenant_context.tenant_id,
                resource_type="research_milestone",
                resource_id=None,
                reason="Missing permission 'research.milestone.view'.",
            )

        async with self._db_manager.tenant_session(tenant_context) as db:
            vis_proj = exists(
                select(ResearchProject.id).where(
                    ResearchProject.tenant_id == ResearchMilestone.tenant_id,
                    ResearchProject.id == ResearchMilestone.project_id,
                    *project_visibility_clauses(identity, scope),
                )
            )
            filters: list[Any] = [
                ResearchMilestone.tenant_id == tenant_context.tenant_id,
                vis_proj,
            ]
            if project_id is not None:
                filters.append(ResearchMilestone.project_id == project_id)
            if status_filter:
                filters.append(ResearchMilestone.status == status_filter)

            total = (
                await db.execute(select(func.count(ResearchMilestone.id)).where(*filters))
            ).scalar_one()
            rows = (
                (
                    await db.execute(
                        select(ResearchMilestone)
                        .where(*filters)
                        .order_by(ResearchMilestone.planned_due_date.asc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = await self._hydrate_milestones(
                db, tenant_id=tenant_context.tenant_id, milestones=list(rows)
            )
            return MilestoneListResponse(items=items, total=int(total), limit=limit, offset=offset)

    async def create_milestone(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: MilestoneCreateRequest,
    ) -> MilestoneItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            proj = (
                await db.execute(
                    select(ResearchProject)
                    .where(
                        ResearchProject.tenant_id == tenant_context.tenant_id,
                        ResearchProject.id == payload.project_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if proj is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_PROJECT_NOT_FOUND",
                    title="Research project not found",
                    detail="Linked research project was not found.",
                )

            if not has_staff_research_permission(
                identity, "research.milestone.manage", proj.department_id
            ):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    resource_type="research_milestone",
                    resource_id=str(proj.id),
                    reason="Actor lacks research.milestone.manage for project department.",
                )

            if payload.responsible_member_id is not None:
                tm = (
                    await db.execute(
                        select(ResearchTeamMember).where(
                            ResearchTeamMember.tenant_id == tenant_context.tenant_id,
                            ResearchTeamMember.project_id == proj.id,
                            ResearchTeamMember.id == payload.responsible_member_id,
                            ResearchTeamMember.is_active.is_(True),
                        )
                    )
                ).scalar_one_or_none()
                if tm is None:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        code="RESEARCH_INVALID_MILESTONE_MEMBER",
                        title="Invalid responsible member",
                        detail="Responsible member must be an active member of this project.",
                    )

            mile = ResearchMilestone(
                tenant_id=tenant_context.tenant_id,
                project_id=proj.id,
                title=payload.title,
                description=payload.description,
                responsible_member_id=payload.responsible_member_id,
                planned_due_date=payload.planned_due_date,
                status="pending",
                submission_state="not_submitted",
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            try:
                db.add(mile)
                await db.flush()
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="milestone",
                    entity_id=mile.id,
                    actor_user_id=identity.user_id,
                    action="research.milestone.created",
                    new_value=milestone_audit_snapshot(mile),
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to create milestone.")

            return (
                await self._hydrate_milestones(
                    db, tenant_id=tenant_context.tenant_id, milestones=[mile]
                )
            )[0]

    async def update_milestone(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        milestone_id: UUID,
        payload: MilestoneUpdateRequest,
    ) -> MilestoneItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            mile = (
                await db.execute(
                    select(ResearchMilestone)
                    .where(
                        ResearchMilestone.tenant_id == tenant_context.tenant_id,
                        ResearchMilestone.id == milestone_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if mile is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_MILESTONE_NOT_FOUND",
                    title="Milestone not found",
                    detail="Research milestone was not found.",
                )

            proj = (
                await db.execute(
                    select(ResearchProject).where(
                        ResearchProject.tenant_id == tenant_context.tenant_id,
                        ResearchProject.id == mile.project_id,
                    )
                )
            ).scalar_one()

            has_manage = has_staff_research_permission(
                identity, "research.milestone.manage", proj.department_id
            )
            sub_scope = resolve_research_access(identity, "research.milestone.submit")
            is_team_submitter = False
            if sub_scope.faculty_own_only:
                is_tm = (
                    await db.execute(
                        select(ResearchTeamMember.id).where(
                            ResearchTeamMember.tenant_id == tenant_context.tenant_id,
                            ResearchTeamMember.project_id == proj.id,
                            ResearchTeamMember.user_id == identity.user_id,
                            ResearchTeamMember.is_active.is_(True),
                        )
                    )
                ).scalar_one_or_none()
                is_team_submitter = (
                    proj.pi_user_id == identity.user_id
                    or proj.created_by_user_id == identity.user_id
                    or is_tm is not None
                )

            needs_manage = (
                payload.title is not None
                or payload.planned_due_date is not None
                or payload.responsible_member_id is not None
                or payload.clear_responsible_member
                or payload.status == "cancelled"
            )
            if (needs_manage and not has_manage) or (not has_manage and not is_team_submitter):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    resource_type="research_milestone",
                    resource_id=str(mile.id),
                    reason="Actor lacks permission to update this milestone.",
                )

            if mile.status in ("completed", "cancelled"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="RESEARCH_MILESTONE_TERMINAL",
                    title="Milestone terminal",
                    detail=f"Terminal milestone '{mile.status}' cannot be modified.",
                )

            prev_snapshot = milestone_audit_snapshot(mile)
            old_status = mile.status
            if payload.title is not None:
                mile.title = payload.title
            if payload.description is not None:
                mile.description = payload.description
            if payload.clear_responsible_member:
                mile.responsible_member_id = None
            elif payload.responsible_member_id is not None:
                mile.responsible_member_id = payload.responsible_member_id
            if payload.planned_due_date is not None:
                mile.planned_due_date = payload.planned_due_date
            if payload.status is not None:
                mile.status = payload.status
            mile.updated_by_user_id = identity.user_id

            milestone_action = (
                "research.milestone.cancelled"
                if mile.status == "cancelled" and old_status != "cancelled"
                else "research.milestone.updated"
            )
            try:
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="milestone",
                    entity_id=mile.id,
                    actor_user_id=identity.user_id,
                    action=milestone_action,
                    previous_value=prev_snapshot,
                    new_value=milestone_audit_snapshot(mile),
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to update milestone.")

            await db.refresh(mile)
            return (
                await self._hydrate_milestones(
                    db, tenant_id=tenant_context.tenant_id, milestones=[mile]
                )
            )[0]

    async def submit_milestone_deliverable(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        milestone_id: UUID,
        payload: MilestoneDeliverableSubmitRequest,
    ) -> MilestoneItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            mile = (
                await db.execute(
                    select(ResearchMilestone)
                    .where(
                        ResearchMilestone.tenant_id == tenant_context.tenant_id,
                        ResearchMilestone.id == milestone_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if mile is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_MILESTONE_NOT_FOUND",
                    title="Milestone not found",
                    detail="Research milestone was not found.",
                )

            proj = (
                await db.execute(
                    select(ResearchProject).where(
                        ResearchProject.tenant_id == tenant_context.tenant_id,
                        ResearchProject.id == mile.project_id,
                    )
                )
            ).scalar_one()

            has_manage = has_staff_research_permission(
                identity, "research.milestone.manage", proj.department_id
            )
            sub_scope = resolve_research_access(identity, "research.milestone.submit")
            can_sub = has_manage or sub_scope.covers_staff_department(proj.department_id)
            if not can_sub and sub_scope.faculty_own_only:
                is_tm = (
                    await db.execute(
                        select(ResearchTeamMember.id).where(
                            ResearchTeamMember.tenant_id == tenant_context.tenant_id,
                            ResearchTeamMember.project_id == proj.id,
                            ResearchTeamMember.user_id == identity.user_id,
                            ResearchTeamMember.is_active.is_(True),
                        )
                    )
                ).scalar_one_or_none()
                can_sub = (
                    proj.pi_user_id == identity.user_id
                    or proj.created_by_user_id == identity.user_id
                    or is_tm is not None
                )
            if not can_sub:
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    resource_type="research_milestone",
                    resource_id=str(mile.id),
                    reason="Actor lacks permission to submit deliverables for this milestone.",
                )

            if mile.status in ("completed", "cancelled"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="RESEARCH_MILESTONE_TERMINAL",
                    title="Milestone terminal",
                    detail=f"Cannot submit deliverable for '{mile.status}' milestone.",
                )

            prev_snapshot = milestone_audit_snapshot(mile)
            mile.deliverable_description = payload.deliverable_description
            mile.evidence_reference_code = payload.evidence_reference_code
            mile.evidence_summary = payload.evidence_summary
            mile.status = "submitted"
            mile.submission_state = "submitted"
            mile.submitted_at = datetime.now(UTC)
            mile.submitted_by_user_id = identity.user_id
            mile.updated_by_user_id = identity.user_id

            try:
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="milestone",
                    entity_id=mile.id,
                    actor_user_id=identity.user_id,
                    action="research.milestone.submitted",
                    previous_value=prev_snapshot,
                    new_value=milestone_audit_snapshot(mile),
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to submit deliverable.")

            await db.refresh(mile)
            return (
                await self._hydrate_milestones(
                    db, tenant_id=tenant_context.tenant_id, milestones=[mile]
                )
            )[0]

    async def review_milestone(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        milestone_id: UUID,
        payload: MilestoneReviewRequest,
    ) -> MilestoneItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            mile = (
                await db.execute(
                    select(ResearchMilestone)
                    .where(
                        ResearchMilestone.tenant_id == tenant_context.tenant_id,
                        ResearchMilestone.id == milestone_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if mile is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_MILESTONE_NOT_FOUND",
                    title="Milestone not found",
                    detail="Research milestone was not found.",
                )

            proj = (
                await db.execute(
                    select(ResearchProject).where(
                        ResearchProject.tenant_id == tenant_context.tenant_id,
                        ResearchProject.id == mile.project_id,
                    )
                )
            ).scalar_one()

            if not has_staff_research_permission(
                identity, "research.milestone.manage", proj.department_id
            ):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    resource_type="research_milestone",
                    resource_id=str(mile.id),
                    reason="Actor lacks research.milestone.manage to review deliverables.",
                )

            if mile.submission_state != "submitted":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="RESEARCH_INVALID_TRANSITION",
                    title="Milestone not submitted",
                    detail="Milestone deliverable must be in 'submitted' state before review.",
                )

            prev_snapshot = milestone_audit_snapshot(mile)
            now = datetime.now(UTC)
            mile.review_feedback = payload.review_feedback
            mile.reviewed_at = now
            mile.reviewed_by_user_id = identity.user_id
            mile.updated_by_user_id = identity.user_id
            if payload.decision == "approved":
                mile.submission_state = "approved"
                mile.status = "completed"
                mile.actual_completion_date = payload.actual_completion_date or now.date()
            else:
                mile.submission_state = "revision_requested"
                mile.status = "in_progress"
                mile.actual_completion_date = None

            try:
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="milestone",
                    entity_id=mile.id,
                    actor_user_id=identity.user_id,
                    action=f"research.milestone.{payload.decision}",
                    previous_value=prev_snapshot,
                    new_value=milestone_audit_snapshot(mile),
                    reason=payload.review_feedback,
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to review milestone.")

            await db.refresh(mile)
            return (
                await self._hydrate_milestones(
                    db, tenant_id=tenant_context.tenant_id, milestones=[mile]
                )
            )[0]

    # ------------------------------------------------------------------
    # Publications & Outputs
    # ------------------------------------------------------------------

    async def _hydrate_publications(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        pubs: list[ResearchPublication],
        identity: UserIdentity,
    ) -> list[PublicationItem]:
        if not pubs:
            return []
        pub_ids = [p.id for p in pubs]
        dept_ids = {p.department_id for p in pubs}
        proj_ids = {p.project_id for p in pubs if p.project_id is not None}

        depts = {
            d.id: d
            for d in (
                await db.execute(
                    select(Department).where(
                        Department.tenant_id == tenant_id, Department.id.in_(dept_ids)
                    )
                )
            ).scalars()
        }
        projs = (
            {
                pr.id: pr
                for pr in (
                    await db.execute(
                        select(ResearchProject).where(
                            ResearchProject.tenant_id == tenant_id,
                            ResearchProject.id.in_(proj_ids),
                        )
                    )
                ).scalars()
            }
            if proj_ids
            else {}
        )
        authors_rows = (
            (
                await db.execute(
                    select(ResearchPublicationAuthor)
                    .where(
                        ResearchPublicationAuthor.tenant_id == tenant_id,
                        ResearchPublicationAuthor.publication_id.in_(pub_ids),
                        ResearchPublicationAuthor.is_active.is_(True),
                    )
                    .order_by(ResearchPublicationAuthor.author_order.asc())
                )
            )
            .scalars()
            .all()
        )
        authors_by_pub: dict[UUID, list[PublicationAuthorItem]] = {}
        for a in authors_rows:
            authors_by_pub.setdefault(a.publication_id, []).append(
                PublicationAuthorItem(
                    id=a.id,
                    team_member_id=a.team_member_id,
                    user_id=a.user_id,
                    author_name=a.author_name,
                    author_order=a.author_order,
                    is_corresponding=a.is_corresponding,
                    affiliation=a.affiliation,
                )
            )

        items: list[PublicationItem] = []
        for p in pubs:
            dept = depts.get(p.department_id)
            proj = projs.get(p.project_id) if p.project_id else None
            can_see_internal = has_staff_research_permission(
                identity, "research.publication.verify", p.department_id
            ) or has_staff_research_permission(
                identity, "research.publication.manage", p.department_id
            )
            items.append(
                PublicationItem(
                    id=p.id,
                    tenant_id=p.tenant_id,
                    output_code=p.output_code,
                    project_id=p.project_id,
                    project_code=proj.project_code if proj else None,
                    project_title=proj.title if proj else None,
                    department_id=p.department_id,
                    department_code=dept.code if dept else None,
                    department_name=dept.name if dept else None,
                    title=p.title,
                    output_type=p.output_type,  # type: ignore[arg-type]
                    publication_date=p.publication_date,
                    publication_year=p.publication_year,
                    doi=p.doi,
                    external_identifier=p.external_identifier,
                    venue_name=p.venue_name,
                    publisher=p.publisher,
                    volume_issue_pages=p.volume_issue_pages,
                    public_summary=p.public_summary,
                    is_public_metadata=p.is_public_metadata,
                    internal_notes=p.internal_notes if can_see_internal else None,
                    verification_status=p.verification_status,  # type: ignore[arg-type]
                    verification_notes=p.verification_notes,
                    verified_by_user_id=p.verified_by_user_id,
                    verified_at=p.verified_at,
                    authors=authors_by_pub.get(p.id, []),
                    created_at=p.created_at,
                    updated_at=p.updated_at,
                )
            )
        return items

    async def list_publications(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        project_id: UUID | None = None,
        output_type: str | None = None,
        verification_status: str | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> PublicationListResponse:
        scope = resolve_research_access(identity, "research.publication.view")
        if not scope.has_access:
            await self._deny(
                identity=identity,
                tenant_id=tenant_context.tenant_id,
                resource_type="research_publication",
                resource_id=None,
                reason="Missing permission 'research.publication.view'.",
            )

        async with self._db_manager.tenant_session(tenant_context) as db:
            filters: list[Any] = [
                ResearchPublication.tenant_id == tenant_context.tenant_id,
                *_publication_visibility_clauses(identity, scope),
            ]
            if project_id is not None:
                filters.append(ResearchPublication.project_id == project_id)
            if output_type:
                filters.append(ResearchPublication.output_type == output_type)
            if verification_status:
                filters.append(ResearchPublication.verification_status == verification_status)
            if search and search.strip():
                like = f"%{search.strip()}%"
                filters.append(
                    or_(
                        ResearchPublication.output_code.ilike(like),
                        ResearchPublication.title.ilike(like),
                        ResearchPublication.doi.ilike(like),
                        ResearchPublication.venue_name.ilike(like),
                    )
                )

            total = (
                await db.execute(select(func.count(ResearchPublication.id)).where(*filters))
            ).scalar_one()
            rows = (
                (
                    await db.execute(
                        select(ResearchPublication)
                        .where(*filters)
                        .order_by(ResearchPublication.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = await self._hydrate_publications(
                db, tenant_id=tenant_context.tenant_id, pubs=list(rows), identity=identity
            )
            return PublicationListResponse(
                items=items, total=int(total), limit=limit, offset=offset
            )

    async def get_publication_detail(
        self, *, tenant_context: TenantContext, identity: UserIdentity, publication_id: UUID
    ) -> PublicationItem:
        scope = resolve_research_access(identity, "research.publication.view")
        if not scope.has_access:
            await self._deny(
                identity=identity,
                tenant_id=tenant_context.tenant_id,
                resource_type="research_publication",
                resource_id=str(publication_id),
                reason="Missing permission 'research.publication.view'.",
            )
        async with self._db_manager.tenant_session(tenant_context) as db:
            pub = (
                await db.execute(
                    select(ResearchPublication).where(
                        ResearchPublication.tenant_id == tenant_context.tenant_id,
                        ResearchPublication.id == publication_id,
                        *_publication_visibility_clauses(identity, scope),
                    )
                )
            ).scalar_one_or_none()
            if pub is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_PUBLICATION_NOT_FOUND",
                    title="Publication not found",
                    detail="Research output was not found within your authorized scope.",
                )
            return (
                await self._hydrate_publications(
                    db, tenant_id=tenant_context.tenant_id, pubs=[pub], identity=identity
                )
            )[0]

    async def create_publication(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: PublicationCreateRequest,
    ) -> PublicationItem:
        scope = resolve_research_access(identity, "research.publication.manage")
        allowed_dept = (
            scope.institution_wide
            or payload.department_id in scope.department_ids
            or (
                scope.faculty_own_only
                and (
                    scope.faculty_any_dept or payload.department_id in scope.faculty_create_dept_ids
                )
            )
        )
        if not scope.has_access or not allowed_dept:
            await self._deny(
                identity=identity,
                tenant_id=tenant_context.tenant_id,
                resource_type="research_publication",
                resource_id=str(payload.department_id),
                reason="Actor lacks research.publication.manage for department.",
            )

        async with self._db_manager.tenant_session(tenant_context) as db:
            dept = (
                await db.execute(
                    select(Department).where(
                        Department.tenant_id == tenant_context.tenant_id,
                        Department.id == payload.department_id,
                    )
                )
            ).scalar_one_or_none()
            if dept is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_DEPARTMENT_NOT_FOUND",
                    title="Department not found",
                    detail="Department was not found.",
                )
            if payload.project_id is not None:
                proj = (
                    await db.execute(
                        select(ResearchProject).where(
                            ResearchProject.tenant_id == tenant_context.tenant_id,
                            ResearchProject.id == payload.project_id,
                        )
                    )
                ).scalar_one_or_none()
                if proj is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="RESEARCH_PROJECT_NOT_FOUND",
                        title="Research project not found",
                        detail="Linked research project was not found.",
                    )
                if proj.department_id != payload.department_id:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        code="RESEARCH_DEPARTMENT_MISMATCH",
                        title="Department mismatch",
                        detail="Publication department must match linked project department.",
                    )

            code = await allocate_research_code(
                db, tenant_id=tenant_context.tenant_id, counter_type="output", prefix="ROP"
            )
            # Supplying a DOI NEVER claims verification; explicit verify workflow is required.
            initial_ver_status = (
                "pending_verification" if payload.submit_for_verification else "unverified"
            )
            pub = ResearchPublication(
                tenant_id=tenant_context.tenant_id,
                output_code=code,
                project_id=payload.project_id,
                department_id=payload.department_id,
                title=payload.title,
                output_type=payload.output_type,
                publication_date=payload.publication_date,
                publication_year=payload.publication_year,
                doi=payload.doi,
                normalized_doi=payload.doi.lower() if payload.doi else None,
                external_identifier=payload.external_identifier,
                normalized_external_id=payload.external_identifier.strip().lower()
                if payload.external_identifier
                else None,
                venue_name=payload.venue_name,
                publisher=payload.publisher,
                volume_issue_pages=payload.volume_issue_pages,
                public_summary=payload.public_summary,
                is_public_metadata=payload.is_public_metadata,
                internal_notes=payload.internal_notes,
                verification_status=initial_ver_status,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            try:
                db.add(pub)
                await db.flush()
                for auth in payload.authors:
                    db.add(
                        ResearchPublicationAuthor(
                            tenant_id=tenant_context.tenant_id,
                            publication_id=pub.id,
                            team_member_id=auth.team_member_id,
                            user_id=auth.user_id,
                            author_name=auth.author_name,
                            author_order=auth.author_order,
                            is_corresponding=auth.is_corresponding,
                            affiliation=auth.affiliation,
                            is_active=True,
                        )
                    )
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="publication",
                    entity_id=pub.id,
                    actor_user_id=identity.user_id,
                    action="research.publication.created",
                    new_value=publication_audit_snapshot(pub),
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to register research output.")

            return (
                await self._hydrate_publications(
                    db, tenant_id=tenant_context.tenant_id, pubs=[pub], identity=identity
                )
            )[0]

    async def update_publication(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        publication_id: UUID,
        payload: PublicationUpdateRequest,
    ) -> PublicationItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            pub = (
                await db.execute(
                    select(ResearchPublication)
                    .where(
                        ResearchPublication.tenant_id == tenant_context.tenant_id,
                        ResearchPublication.id == publication_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if pub is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_PUBLICATION_NOT_FOUND",
                    title="Publication not found",
                    detail="Research output was not found.",
                )

            scope = resolve_research_access(identity, "research.publication.manage")
            can_edit = scope.covers_staff_department(pub.department_id) or (
                scope.faculty_own_only and pub.created_by_user_id == identity.user_id
            )
            if not can_edit:
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    resource_type="research_publication",
                    resource_id=str(pub.id),
                    reason="Actor lacks permission to edit this publication.",
                )

            prev_snapshot = publication_audit_snapshot(pub)
            old_ver_status = pub.verification_status
            if payload.title is not None:
                pub.title = payload.title
            if payload.publication_date is not None:
                pub.publication_date = payload.publication_date
            if payload.publication_year is not None:
                pub.publication_year = payload.publication_year
            if payload.doi is not None:
                pub.doi = payload.doi
                pub.normalized_doi = payload.doi.lower()
            if payload.external_identifier is not None:
                pub.external_identifier = payload.external_identifier
                pub.normalized_external_id = payload.external_identifier.strip().lower()
            if payload.venue_name is not None:
                pub.venue_name = payload.venue_name
            if payload.publisher is not None:
                pub.publisher = payload.publisher
            if payload.volume_issue_pages is not None:
                pub.volume_issue_pages = payload.volume_issue_pages
            if payload.public_summary is not None:
                pub.public_summary = payload.public_summary
            if payload.is_public_metadata is not None:
                pub.is_public_metadata = payload.is_public_metadata
            if payload.internal_notes is not None:
                pub.internal_notes = payload.internal_notes
            if payload.submit_for_verification and pub.verification_status in (
                "unverified",
                "needs_revision",
            ):
                pub.verification_status = "pending_verification"
            pub.updated_by_user_id = identity.user_id

            pub_action = (
                "research.publication.submitted_for_verification"
                if (
                    pub.verification_status == "pending_verification"
                    and old_ver_status in ("unverified", "needs_revision")
                )
                else "research.publication.updated"
            )
            try:
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="publication",
                    entity_id=pub.id,
                    actor_user_id=identity.user_id,
                    action=pub_action,
                    previous_value=prev_snapshot,
                    new_value=publication_audit_snapshot(pub),
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to update publication.")

            await db.refresh(pub)
            return (
                await self._hydrate_publications(
                    db, tenant_id=tenant_context.tenant_id, pubs=[pub], identity=identity
                )
            )[0]

    async def verify_publication(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        publication_id: UUID,
        payload: PublicationVerifyRequest,
    ) -> PublicationItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            pub = (
                await db.execute(
                    select(ResearchPublication)
                    .where(
                        ResearchPublication.tenant_id == tenant_context.tenant_id,
                        ResearchPublication.id == publication_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if pub is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_PUBLICATION_NOT_FOUND",
                    title="Publication not found",
                    detail="Research output was not found.",
                )

            if not has_staff_research_permission(
                identity, "research.publication.verify", pub.department_id
            ):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    resource_type="research_publication",
                    resource_id=str(pub.id),
                    reason="Actor lacks research.publication.verify for department.",
                )

            prev_snapshot = publication_audit_snapshot(pub)
            pub.verification_status = payload.verification_status
            pub.verification_notes = payload.verification_notes
            if payload.verification_status == "verified":
                pub.verified_by_user_id = identity.user_id
                pub.verified_at = datetime.now(UTC)
            else:
                pub.verified_by_user_id = None
                pub.verified_at = None
            pub.updated_by_user_id = identity.user_id

            try:
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="publication",
                    entity_id=pub.id,
                    actor_user_id=identity.user_id,
                    action=f"research.publication.{payload.verification_status}",
                    previous_value=prev_snapshot,
                    new_value=publication_audit_snapshot(pub),
                    reason=payload.verification_notes,
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to verify publication.")

            await db.refresh(pub)
            return (
                await self._hydrate_publications(
                    db, tenant_id=tenant_context.tenant_id, pubs=[pub], identity=identity
                )
            )[0]

    # ------------------------------------------------------------------
    # Summary, Reports & Audit Trail
    # ------------------------------------------------------------------

    async def get_summary(
        self, *, tenant_context: TenantContext, identity: UserIdentity
    ) -> ResearchSummaryResponse:
        scope = resolve_research_access(identity, "research.report.view")
        if not scope.has_access or (not scope.institution_wide and not scope.department_ids):
            await self._deny(
                identity=identity,
                tenant_id=tenant_context.tenant_id,
                resource_type="research_report",
                resource_id=None,
                reason="Missing permission 'research.report.view'.",
            )

        async with self._db_manager.tenant_session(tenant_context) as db:
            return await self._compute_summary(db, tenant_id=tenant_context.tenant_id, scope=scope)

    async def _compute_summary(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        scope: ResearchAccessScope,
    ) -> ResearchSummaryResponse:
        dept_filter_proj = (
            [ResearchProject.department_id.in_(scope.department_ids)]
            if not scope.institution_wide
            else []
        )
        dept_filter_prop = (
            [ResearchProposal.department_id.in_(scope.department_ids)]
            if not scope.institution_wide
            else []
        )
        dept_filter_fund = (
            [ResearchFundingAward.department_id.in_(scope.department_ids)]
            if not scope.institution_wide
            else []
        )
        dept_filter_pub = (
            [ResearchPublication.department_id.in_(scope.department_ids)]
            if not scope.institution_wide
            else []
        )

        proj_agg = (
            await db.execute(
                select(
                    func.count(ResearchProject.id),
                    func.coalesce(
                        func.sum(case((ResearchProject.status == "active", 1), else_=0)), 0
                    ),
                    func.coalesce(
                        func.sum(
                            case(
                                (ResearchProject.status.in_(("submitted", "under_review")), 1),
                                else_=0,
                            )
                        ),
                        0,
                    ),
                ).where(ResearchProject.tenant_id == tenant_id, *dept_filter_proj)
            )
        ).one()

        prop_agg = (
            await db.execute(
                select(
                    func.count(ResearchProposal.id),
                    func.coalesce(
                        func.sum(
                            case(
                                (ResearchProposal.status.in_(("submitted", "under_review")), 1),
                                else_=0,
                            )
                        ),
                        0,
                    ),
                ).where(ResearchProposal.tenant_id == tenant_id, *dept_filter_prop)
            )
        ).one()

        fund_count = (
            await db.execute(
                select(func.count(ResearchFundingAward.id)).where(
                    ResearchFundingAward.tenant_id == tenant_id, *dept_filter_fund
                )
            )
        ).scalar_one()

        mile_q = (
            select(
                func.count(ResearchMilestone.id),
                func.coalesce(
                    func.sum(case((ResearchMilestone.submission_state == "submitted", 1), else_=0)),
                    0,
                ),
            )
            .join(
                ResearchProject,
                and_(
                    ResearchProject.tenant_id == ResearchMilestone.tenant_id,
                    ResearchProject.id == ResearchMilestone.project_id,
                ),
            )
            .where(ResearchMilestone.tenant_id == tenant_id, *dept_filter_proj)
        )
        mile_agg = (await db.execute(mile_q)).one()

        pub_agg = (
            await db.execute(
                select(
                    func.count(ResearchPublication.id),
                    func.coalesce(
                        func.sum(
                            case(
                                (ResearchPublication.verification_status == "verified", 1), else_=0
                            )
                        ),
                        0,
                    ),
                ).where(ResearchPublication.tenant_id == tenant_id, *dept_filter_pub)
            )
        ).one()

        award_by_curr = {
            row[0]: Decimal(str(row[1] or 0))
            for row in (
                await db.execute(
                    select(
                        ResearchFundingAward.currency,
                        func.coalesce(func.sum(ResearchFundingAward.awarded_amount), 0),
                    )
                    .where(
                        ResearchFundingAward.tenant_id == tenant_id,
                        ResearchFundingAward.status != "cancelled",
                        *dept_filter_fund,
                    )
                    .group_by(ResearchFundingAward.currency)
                )
            ).all()
        }
        alloc_by_curr = {
            row[0]: (Decimal(str(row[1] or 0)), Decimal(str(row[2] or 0)))
            for row in (
                await db.execute(
                    select(
                        ResearchFundingAllocation.currency,
                        func.coalesce(func.sum(ResearchFundingAllocation.allocated_amount), 0),
                        func.coalesce(func.sum(ResearchFundingAllocation.utilized_amount), 0),
                    )
                    .join(
                        ResearchFundingAward,
                        and_(
                            ResearchFundingAward.tenant_id == ResearchFundingAllocation.tenant_id,
                            ResearchFundingAward.id == ResearchFundingAllocation.award_id,
                        ),
                    )
                    .where(
                        ResearchFundingAllocation.tenant_id == tenant_id,
                        ResearchFundingAward.status != "cancelled",
                        *dept_filter_fund,
                    )
                    .group_by(ResearchFundingAllocation.currency)
                )
            ).all()
        }
        currency_totals = [
            ResearchCurrencyTotal(
                currency=curr,
                awarded_total=money_str(amt),
                allocated_total=money_str(alloc_by_curr.get(curr, (Decimal("0"), Decimal("0")))[0]),
                utilized_total=money_str(alloc_by_curr.get(curr, (Decimal("0"), Decimal("0")))[1]),
            )
            for curr, amt in sorted(award_by_curr.items())
        ]

        return ResearchSummaryResponse(
            total_projects=int(proj_agg[0] or 0),
            active_projects=int(proj_agg[1] or 0),
            pending_review_projects=int(proj_agg[2] or 0),
            total_proposals=int(prop_agg[0] or 0),
            pending_review_proposals=int(prop_agg[1] or 0),
            total_funding_awards=int(fund_count or 0),
            total_milestones=int(mile_agg[0] or 0),
            pending_milestone_reviews=int(mile_agg[1] or 0),
            total_publications=int(pub_agg[0] or 0),
            verified_publications=int(pub_agg[1] or 0),
            funding_totals_by_currency=currency_totals,
        )

    async def get_reports(
        self, *, tenant_context: TenantContext, identity: UserIdentity
    ) -> ResearchReportsResponse:
        scope = resolve_research_access(identity, "research.report.view")
        if not scope.has_access or (not scope.institution_wide and not scope.department_ids):
            await self._deny(
                identity=identity,
                tenant_id=tenant_context.tenant_id,
                resource_type="research_report",
                resource_id=None,
                reason="Missing permission 'research.report.view'.",
            )

        async with self._db_manager.tenant_session(tenant_context) as db:
            summary = await self._compute_summary(
                db, tenant_id=tenant_context.tenant_id, scope=scope
            )
            dept_filter_proj = (
                [ResearchProject.department_id.in_(scope.department_ids)]
                if not scope.institution_wide
                else []
            )
            dept_filter_prop = (
                [ResearchProposal.department_id.in_(scope.department_ids)]
                if not scope.institution_wide
                else []
            )
            dept_filter_pub = (
                [ResearchPublication.department_id.in_(scope.department_ids)]
                if not scope.institution_wide
                else []
            )

            proj_status_rows = (
                await db.execute(
                    select(ResearchProject.status, func.count(ResearchProject.id))
                    .where(ResearchProject.tenant_id == tenant_context.tenant_id, *dept_filter_proj)
                    .group_by(ResearchProject.status)
                )
            ).all()
            prop_status_rows = (
                await db.execute(
                    select(ResearchProposal.status, func.count(ResearchProposal.id))
                    .where(
                        ResearchProposal.tenant_id == tenant_context.tenant_id, *dept_filter_prop
                    )
                    .group_by(ResearchProposal.status)
                )
            ).all()
            pub_type_rows = (
                await db.execute(
                    select(ResearchPublication.output_type, func.count(ResearchPublication.id))
                    .where(
                        ResearchPublication.tenant_id == tenant_context.tenant_id, *dept_filter_pub
                    )
                    .group_by(ResearchPublication.output_type)
                )
            ).all()
            pub_ver_rows = (
                await db.execute(
                    select(
                        ResearchPublication.verification_status,
                        func.count(ResearchPublication.id),
                    )
                    .where(
                        ResearchPublication.tenant_id == tenant_context.tenant_id, *dept_filter_pub
                    )
                    .group_by(ResearchPublication.verification_status)
                )
            ).all()

            dept_rows = (
                (
                    await db.execute(
                        select(Department)
                        .where(
                            Department.tenant_id == tenant_context.tenant_id,
                            Department.status == "active",
                            *(
                                [Department.id.in_(scope.department_ids)]
                                if not scope.institution_wide
                                else []
                            ),
                        )
                        .order_by(Department.name.asc())
                    )
                )
                .scalars()
                .all()
            )
            proj_by_dept = {
                row[0]: (int(row[1] or 0), int(row[2] or 0))
                for row in (
                    await db.execute(
                        select(
                            ResearchProject.department_id,
                            func.count(ResearchProject.id),
                            func.coalesce(
                                func.sum(case((ResearchProject.status == "active", 1), else_=0)), 0
                            ),
                        )
                        .where(
                            ResearchProject.tenant_id == tenant_context.tenant_id, *dept_filter_proj
                        )
                        .group_by(ResearchProject.department_id)
                    )
                ).all()
            }
            prop_by_dept = {
                row[0]: int(row[1] or 0)
                for row in (
                    await db.execute(
                        select(ResearchProposal.department_id, func.count(ResearchProposal.id))
                        .where(
                            ResearchProposal.tenant_id == tenant_context.tenant_id,
                            *dept_filter_prop,
                        )
                        .group_by(ResearchProposal.department_id)
                    )
                ).all()
            }
            ver_pub_by_dept = {
                row[0]: int(row[1] or 0)
                for row in (
                    await db.execute(
                        select(
                            ResearchPublication.department_id,
                            func.count(ResearchPublication.id),
                        )
                        .where(
                            ResearchPublication.tenant_id == tenant_context.tenant_id,
                            ResearchPublication.verification_status == "verified",
                            *dept_filter_pub,
                        )
                        .group_by(ResearchPublication.department_id)
                    )
                ).all()
            }

            breakdown = [
                ResearchDepartmentSummary(
                    department_id=d.id,
                    department_code=d.code,
                    department_name=d.name,
                    project_count=proj_by_dept.get(d.id, (0, 0))[0],
                    active_project_count=proj_by_dept.get(d.id, (0, 0))[1],
                    proposal_count=prop_by_dept.get(d.id, 0),
                    verified_publication_count=ver_pub_by_dept.get(d.id, 0),
                )
                for d in dept_rows
            ]

            return ResearchReportsResponse(
                summary=summary,
                projects_by_status={str(k): int(v) for k, v in proj_status_rows},
                proposals_by_status={str(k): int(v) for k, v in prop_status_rows},
                publications_by_type={str(k): int(v) for k, v in pub_type_rows},
                publications_by_verification={str(k): int(v) for k, v in pub_ver_rows},
                department_breakdown=breakdown,
            )

    async def list_audit_events(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        entity_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> ResearchAuditListResponse:
        scope = resolve_research_access(identity, "research.report.view")
        if not scope.has_access or not scope.institution_wide:
            await self._deny(
                identity=identity,
                tenant_id=tenant_context.tenant_id,
                resource_type="research_audit_event",
                resource_id=None,
                reason="Institutional research.report.view is required to view audit trail.",
            )

        async with self._db_manager.tenant_session(tenant_context) as db:
            filters: list[Any] = [ResearchAuditEvent.tenant_id == tenant_context.tenant_id]
            if entity_type:
                filters.append(ResearchAuditEvent.entity_type == entity_type)
            total = (
                await db.execute(select(func.count(ResearchAuditEvent.id)).where(*filters))
            ).scalar_one()
            rows = (
                (
                    await db.execute(
                        select(ResearchAuditEvent)
                        .where(*filters)
                        .order_by(ResearchAuditEvent.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            uids = {r.actor_user_id for r in rows if r.actor_user_id is not None}
            users = (
                {
                    u.id: u.full_name
                    for u in (await db.execute(select(User).where(User.id.in_(uids)))).scalars()
                }
                if uids
                else {}
            )
            return ResearchAuditListResponse(
                items=[
                    ResearchAuditEventItem(
                        id=r.id,
                        entity_type=r.entity_type,
                        entity_id=r.entity_id,
                        actor_user_id=r.actor_user_id,
                        actor_name=users.get(r.actor_user_id) if r.actor_user_id else None,
                        action=r.action,
                        previous_value_json=r.previous_value_json,
                        new_value_json=r.new_value_json,
                        reason=r.reason,
                        correlation_id=r.correlation_id,
                        created_at=r.created_at,
                    )
                    for r in rows
                ],
                total=int(total),
                limit=limit,
                offset=offset,
            )
