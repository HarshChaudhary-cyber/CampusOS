"""Research Proposals, Versioning & Review Workflow service (`CAMPUSOS-021`)."""

from contextlib import nullcontext
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.security import UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.access.dependencies import record_authz_denial
from app.modules.access.models import Department, InstitutionalMembership
from app.modules.auth.models import User
from app.modules.research.helpers import (
    ResearchAccessScope,
    add_research_audit_event,
    allocate_research_code,
    has_staff_research_permission,
    money_str,
    proposal_audit_snapshot,
    raise_research_conflict,
    resolve_research_access,
)
from app.modules.research.models import (
    ResearchProject,
    ResearchProposal,
    ResearchProposalReview,
    ResearchProposalVersion,
    ResearchTeamMember,
)
from app.modules.research.schemas import (
    ProposalAssignReviewerRequest,
    ProposalCreateRequest,
    ProposalDecisionRequest,
    ProposalDetailResponse,
    ProposalItem,
    ProposalListResponse,
    ProposalReviewHistoryItem,
    ProposalReviewNoteRequest,
    ProposalReviseRequest,
    ProposalUpdateRequest,
    ProposalVersionItem,
)


def _proposal_visibility_clauses(identity: UserIdentity, scope: ResearchAccessScope) -> list[Any]:
    clauses: list[Any] = []
    if scope.institution_wide:
        return clauses
    if scope.department_ids:
        clauses.append(ResearchProposal.department_id.in_(scope.department_ids))
    if scope.faculty_own_only:
        is_proj_member = exists(
            select(ResearchProject.id).where(
                ResearchProject.tenant_id == ResearchProposal.tenant_id,
                ResearchProject.id == ResearchProposal.project_id,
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
                ResearchProposal.submitted_by_user_id == identity.user_id,
                and_(ResearchProposal.project_id.is_not(None), is_proj_member),
            )
        )
    if scope.student_own_only:
        is_student_proj = exists(
            select(ResearchProject.id).where(
                ResearchProject.tenant_id == ResearchProposal.tenant_id,
                ResearchProject.id == ResearchProposal.project_id,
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
        clauses.append(and_(ResearchProposal.project_id.is_not(None), is_student_proj))
    if not clauses:
        return [ResearchProposal.id.is_(None)]
    return [or_(*clauses)]


class ResearchProposalsService:
    """Service layer for proposal submissions, versions, reviews, and decisions."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db_manager = db_manager

    async def _deny(
        self,
        *,
        identity: UserIdentity,
        tenant_id: UUID,
        resource_id: str | None,
        reason: str,
    ) -> None:
        await record_authz_denial(
            self._db_manager,
            actor_user_id=identity.user_id,
            tenant_id=tenant_id,
            membership_id=identity.membership_id,
            action="authz.denied",
            resource_type="research_proposal",
            resource_id=resource_id,
            reason=reason,
        )
        raise CampusOSError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="AUTHORIZATION_DENIED",
            title="Access Denied",
            detail=reason,
        )

    async def _hydrate_proposals(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        proposals: list[ResearchProposal],
        identity: UserIdentity,
    ) -> list[ProposalItem]:
        if not proposals:
            return []
        dept_ids = {p.department_id for p in proposals}
        proj_ids = {p.project_id for p in proposals if p.project_id is not None}
        user_ids = {p.submitted_by_user_id for p in proposals} | {
            p.assigned_reviewer_user_id for p in proposals if p.assigned_reviewer_user_id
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
        users = {
            u.id: u for u in (await db.execute(select(User).where(User.id.in_(user_ids)))).scalars()
        }

        items: list[ProposalItem] = []
        for p in proposals:
            dept = depts.get(p.department_id)
            proj = projs.get(p.project_id) if p.project_id else None
            sub_u = users.get(p.submitted_by_user_id)
            rev_u = users.get(p.assigned_reviewer_user_id) if p.assigned_reviewer_user_id else None

            can_see_internal = has_staff_research_permission(
                identity, "research.proposal.review", p.department_id
            ) or has_staff_research_permission(
                identity, "research.proposal.decide", p.department_id
            )

            items.append(
                ProposalItem(
                    id=p.id,
                    tenant_id=p.tenant_id,
                    proposal_code=p.proposal_code,
                    project_id=p.project_id,
                    project_code=proj.project_code if proj else None,
                    project_title=proj.title if proj else None,
                    department_id=p.department_id,
                    department_code=dept.code if dept else None,
                    department_name=dept.name if dept else None,
                    submitted_by_user_id=p.submitted_by_user_id,
                    submitted_by_name=sub_u.full_name if sub_u else None,
                    title=p.title,
                    abstract=p.abstract,
                    research_area=p.research_area,
                    estimated_budget=money_str(p.estimated_budget),
                    requested_funding_amount=money_str(p.requested_funding_amount),
                    currency=p.currency,
                    version_number=p.version_number,
                    submission_date=p.submission_date,
                    submitted_at=p.submitted_at,
                    status=p.status,  # type: ignore[arg-type]
                    assigned_reviewer_user_id=p.assigned_reviewer_user_id,
                    assigned_reviewer_name=rev_u.full_name if rev_u else None,
                    review_decision=p.review_decision,  # type: ignore[arg-type]
                    decision_reason=p.decision_reason,
                    applicant_feedback=p.applicant_feedback,
                    internal_reviewer_notes=p.internal_reviewer_notes if can_see_internal else None,
                    decided_by_user_id=p.decided_by_user_id,
                    decided_at=p.decided_at,
                    created_at=p.created_at,
                    updated_at=p.updated_at,
                )
            )
        return items

    async def _build_detail(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        proposal: ResearchProposal,
        identity: UserIdentity,
    ) -> ProposalDetailResponse:
        prop_dto = (
            await self._hydrate_proposals(
                db, tenant_id=tenant_id, proposals=[proposal], identity=identity
            )
        )[0]
        can_see_internal = has_staff_research_permission(
            identity, "research.proposal.review", proposal.department_id
        ) or has_staff_research_permission(
            identity, "research.proposal.decide", proposal.department_id
        )

        ver_rows = (
            (
                await db.execute(
                    select(ResearchProposalVersion)
                    .where(
                        ResearchProposalVersion.tenant_id == tenant_id,
                        ResearchProposalVersion.proposal_id == proposal.id,
                    )
                    .order_by(ResearchProposalVersion.version_number.asc())
                )
            )
            .scalars()
            .all()
        )

        rev_rows = (
            (
                await db.execute(
                    select(ResearchProposalReview)
                    .where(
                        ResearchProposalReview.tenant_id == tenant_id,
                        ResearchProposalReview.proposal_id == proposal.id,
                    )
                    .order_by(ResearchProposalReview.created_at.asc())
                )
            )
            .scalars()
            .all()
        )

        uids = {r.reviewer_user_id for r in rev_rows if r.reviewer_user_id} | {
            r.actor_user_id for r in rev_rows if r.actor_user_id
        }
        users = (
            {
                u.id: u.full_name
                for u in (await db.execute(select(User).where(User.id.in_(uids)))).scalars()
            }
            if uids
            else {}
        )

        return ProposalDetailResponse(
            proposal=prop_dto,
            versions=[
                ProposalVersionItem(
                    id=v.id,
                    version_number=v.version_number,
                    title=v.title,
                    abstract=v.abstract,
                    research_area=v.research_area,
                    estimated_budget=money_str(v.estimated_budget),
                    requested_funding_amount=money_str(v.requested_funding_amount),
                    currency=v.currency,
                    created_at=v.created_at,
                )
                for v in ver_rows
            ],
            reviews=[
                ProposalReviewHistoryItem(
                    id=r.id,
                    version_number=r.version_number,
                    event_type=r.event_type,
                    from_status=r.from_status,
                    to_status=r.to_status,
                    decision=r.decision,
                    decision_reason=r.decision_reason,
                    applicant_feedback=r.applicant_feedback,
                    internal_reviewer_notes=(
                        r.internal_reviewer_notes if can_see_internal else None
                    ),
                    reviewer_user_id=r.reviewer_user_id,
                    reviewer_name=users.get(r.reviewer_user_id) if r.reviewer_user_id else None,
                    actor_user_id=r.actor_user_id,
                    actor_name=users.get(r.actor_user_id) if r.actor_user_id else None,
                    created_at=r.created_at,
                )
                for r in rev_rows
            ],
        )

    async def list_proposals(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        status_filter: str | None = None,
        department_id: UUID | None = None,
        project_id: UUID | None = None,
        search: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> ProposalListResponse:
        scope = resolve_research_access(identity, "research.proposal.view")
        if not scope.has_access:
            await self._deny(
                identity=identity,
                tenant_id=tenant_context.tenant_id,
                resource_id=None,
                reason="Missing permission 'research.proposal.view'.",
            )

        async with self._db_manager.tenant_session(tenant_context) as db:
            filters: list[Any] = [
                ResearchProposal.tenant_id == tenant_context.tenant_id,
                *_proposal_visibility_clauses(identity, scope),
            ]
            if status_filter:
                filters.append(ResearchProposal.status == status_filter)
            if department_id is not None:
                filters.append(ResearchProposal.department_id == department_id)
            if project_id is not None:
                filters.append(ResearchProposal.project_id == project_id)
            if search and search.strip():
                like = f"%{search.strip()}%"
                filters.append(
                    or_(
                        ResearchProposal.proposal_code.ilike(like),
                        ResearchProposal.title.ilike(like),
                        ResearchProposal.research_area.ilike(like),
                    )
                )

            total = (
                await db.execute(select(func.count(ResearchProposal.id)).where(*filters))
            ).scalar_one()
            rows = (
                (
                    await db.execute(
                        select(ResearchProposal)
                        .where(*filters)
                        .order_by(ResearchProposal.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = await self._hydrate_proposals(
                db, tenant_id=tenant_context.tenant_id, proposals=list(rows), identity=identity
            )
            return ProposalListResponse(items=items, total=int(total), limit=limit, offset=offset)

    async def get_proposal_detail(
        self, *, tenant_context: TenantContext, identity: UserIdentity, proposal_id: UUID
    ) -> ProposalDetailResponse:
        scope = resolve_research_access(identity, "research.proposal.view")
        if not scope.has_access:
            await self._deny(
                identity=identity,
                tenant_id=tenant_context.tenant_id,
                resource_id=str(proposal_id),
                reason="Missing permission 'research.proposal.view'.",
            )

        async with self._db_manager.tenant_session(tenant_context) as db:
            prop = (
                await db.execute(
                    select(ResearchProposal).where(
                        ResearchProposal.tenant_id == tenant_context.tenant_id,
                        ResearchProposal.id == proposal_id,
                        *_proposal_visibility_clauses(identity, scope),
                    )
                )
            ).scalar_one_or_none()
            if prop is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_PROPOSAL_NOT_FOUND",
                    title="Research proposal not found",
                    detail="Research proposal was not found within your authorized scope.",
                )
            return await self._build_detail(
                db, tenant_id=tenant_context.tenant_id, proposal=prop, identity=identity
            )

    async def create_proposal(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: ProposalCreateRequest,
    ) -> ProposalDetailResponse:
        scope = resolve_research_access(identity, "research.proposal.submit")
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
                resource_id=str(payload.department_id),
                reason="Actor lacks research.proposal.submit for selected department.",
            )

        async with self._db_manager.tenant_session(tenant_context) as db:
            dept = (
                await db.execute(
                    select(Department).where(
                        Department.tenant_id == tenant_context.tenant_id,
                        Department.id == payload.department_id,
                        Department.status == "active",
                    )
                )
            ).scalar_one_or_none()
            if dept is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_DEPARTMENT_NOT_FOUND",
                    title="Department not found",
                    detail="Selected department does not exist or is inactive.",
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

            mem = (
                await db.execute(
                    select(InstitutionalMembership).where(
                        InstitutionalMembership.tenant_id == tenant_context.tenant_id,
                        InstitutionalMembership.user_id == identity.user_id,
                        InstitutionalMembership.status == "active",
                    )
                )
            ).scalar_one_or_none()
            if mem is None:
                raise CampusOSError(
                    status_code=status.HTTP_403_FORBIDDEN,
                    code="RESEARCH_INVALID_SUBMITTER",
                    title="Active membership required",
                    detail="Active institutional membership is required to submit proposals.",
                )

            code = await allocate_research_code(
                db, tenant_id=tenant_context.tenant_id, counter_type="proposal", prefix="RPR"
            )
            prop = ResearchProposal(
                tenant_id=tenant_context.tenant_id,
                proposal_code=code,
                project_id=payload.project_id,
                department_id=payload.department_id,
                submitted_by_user_id=identity.user_id,
                submitted_by_membership_id=mem.id,
                title=payload.title,
                abstract=payload.abstract,
                research_area=payload.research_area,
                estimated_budget=payload.estimated_budget,
                requested_funding_amount=payload.requested_funding_amount,
                currency=payload.currency,
                version_number=1,
                status="draft",
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            try:
                db.add(prop)
                await db.flush()
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="proposal",
                    entity_id=prop.id,
                    actor_user_id=identity.user_id,
                    action="research.proposal.created",
                    new_value=proposal_audit_snapshot(prop),
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to create research proposal.")

            return await self._build_detail(
                db, tenant_id=tenant_context.tenant_id, proposal=prop, identity=identity
            )

    async def update_proposal(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        proposal_id: UUID,
        payload: ProposalUpdateRequest,
    ) -> ProposalDetailResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            prop = (
                await db.execute(
                    select(ResearchProposal)
                    .where(
                        ResearchProposal.tenant_id == tenant_context.tenant_id,
                        ResearchProposal.id == proposal_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if prop is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_PROPOSAL_NOT_FOUND",
                    title="Research proposal not found",
                    detail="Research proposal was not found.",
                )

            scope = resolve_research_access(identity, "research.proposal.submit")
            can_edit = scope.covers_staff_department(prop.department_id) or (
                scope.faculty_own_only and prop.submitted_by_user_id == identity.user_id
            )
            if not can_edit:
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    resource_id=str(prop.id),
                    reason="Actor lacks permission to edit this proposal.",
                )

            if prop.status != "draft":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="RESEARCH_PROPOSAL_LOCKED",
                    title="Proposal is locked",
                    detail="Proposals can only be edited while in draft status.",
                )

            prev_snapshot = proposal_audit_snapshot(prop)
            target_dept = payload.department_id or prop.department_id
            new_est = (
                payload.estimated_budget
                if payload.estimated_budget is not None
                else prop.estimated_budget
            )
            new_req = (
                payload.requested_funding_amount
                if payload.requested_funding_amount is not None
                else prop.requested_funding_amount
            )
            if new_req > new_est:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="RESEARCH_INVALID_BUDGET",
                    title="Invalid proposal budget",
                    detail="requested_funding_amount cannot exceed estimated_budget.",
                )

            if payload.project_id is not None:
                proj = (
                    await db.execute(
                        select(ResearchProject.id).where(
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
                prop.project_id = payload.project_id
            elif payload.clear_project:
                prop.project_id = None

            if payload.title is not None:
                prop.title = payload.title
            if payload.abstract is not None:
                prop.abstract = payload.abstract
            if payload.research_area is not None:
                prop.research_area = payload.research_area
            prop.department_id = target_dept
            prop.estimated_budget = new_est
            prop.requested_funding_amount = new_req
            if payload.currency is not None:
                prop.currency = payload.currency
            prop.updated_by_user_id = identity.user_id

            try:
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="proposal",
                    entity_id=prop.id,
                    actor_user_id=identity.user_id,
                    action="research.proposal.updated",
                    previous_value=prev_snapshot,
                    new_value=proposal_audit_snapshot(prop),
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to update proposal.")

            await db.refresh(prop)
            return await self._build_detail(
                db, tenant_id=tenant_context.tenant_id, proposal=prop, identity=identity
            )

    async def submit_proposal(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        proposal_id: UUID,
    ) -> ProposalDetailResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            prop = (
                await db.execute(
                    select(ResearchProposal)
                    .where(
                        ResearchProposal.tenant_id == tenant_context.tenant_id,
                        ResearchProposal.id == proposal_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if prop is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_PROPOSAL_NOT_FOUND",
                    title="Research proposal not found",
                    detail="Research proposal was not found.",
                )

            scope = resolve_research_access(identity, "research.proposal.submit")
            can_sub = scope.covers_staff_department(prop.department_id) or (
                scope.faculty_own_only and prop.submitted_by_user_id == identity.user_id
            )
            if not can_sub:
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    resource_id=str(prop.id),
                    reason="Actor lacks permission to submit this proposal.",
                )

            if prop.status != "draft":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="RESEARCH_INVALID_TRANSITION",
                    title="Invalid proposal transition",
                    detail=f"Cannot submit proposal from '{prop.status}' status.",
                )

            prev_snapshot = proposal_audit_snapshot(prop)
            now = datetime.now(UTC)
            prop.status = "submitted"
            prop.submitted_at = now
            prop.submission_date = now.date()
            prop.updated_by_user_id = identity.user_id

            try:
                db.add(
                    ResearchProposalVersion(
                        tenant_id=tenant_context.tenant_id,
                        proposal_id=prop.id,
                        version_number=prop.version_number,
                        title=prop.title,
                        abstract=prop.abstract,
                        research_area=prop.research_area,
                        estimated_budget=prop.estimated_budget,
                        requested_funding_amount=prop.requested_funding_amount,
                        currency=prop.currency,
                        submitted_by_user_id=prop.submitted_by_user_id,
                        created_by_user_id=identity.user_id,
                    )
                )
                db.add(
                    ResearchProposalReview(
                        tenant_id=tenant_context.tenant_id,
                        proposal_id=prop.id,
                        version_number=prop.version_number,
                        event_type="submitted",
                        from_status="draft",
                        to_status="submitted",
                        actor_user_id=identity.user_id,
                    )
                )
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="proposal",
                    entity_id=prop.id,
                    actor_user_id=identity.user_id,
                    action="research.proposal.submitted",
                    previous_value=prev_snapshot,
                    new_value=proposal_audit_snapshot(prop),
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to submit proposal.")

            await db.refresh(prop)
            return await self._build_detail(
                db, tenant_id=tenant_context.tenant_id, proposal=prop, identity=identity
            )

    async def revise_proposal(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        proposal_id: UUID,
        payload: ProposalReviseRequest,
    ) -> ProposalDetailResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            prop = (
                await db.execute(
                    select(ResearchProposal)
                    .where(
                        ResearchProposal.tenant_id == tenant_context.tenant_id,
                        ResearchProposal.id == proposal_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if prop is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_PROPOSAL_NOT_FOUND",
                    title="Research proposal not found",
                    detail="Research proposal was not found.",
                )

            scope = resolve_research_access(identity, "research.proposal.submit")
            can_rev = scope.covers_staff_department(prop.department_id) or (
                scope.faculty_own_only and prop.submitted_by_user_id == identity.user_id
            )
            if not can_rev:
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    resource_id=str(prop.id),
                    reason="Actor lacks permission to revise this proposal.",
                )

            if prop.status != "rejected":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="RESEARCH_INVALID_TRANSITION",
                    title="Revision not allowed",
                    detail="Only rejected proposals can be reopened for a new revision.",
                )

            prev_snapshot = proposal_audit_snapshot(prop)
            prev_version = prop.version_number
            prop.version_number = prev_version + 1
            prop.status = "draft"
            prop.review_decision = None
            prop.decision_reason = None
            prop.decided_by_user_id = None
            prop.decided_at = None
            prop.submitted_at = None
            prop.submission_date = None
            prop.updated_by_user_id = identity.user_id

            try:
                db.add(
                    ResearchProposalReview(
                        tenant_id=tenant_context.tenant_id,
                        proposal_id=prop.id,
                        version_number=prop.version_number,
                        event_type="revised",
                        from_status="rejected",
                        to_status="draft",
                        applicant_feedback=payload.reason,
                        actor_user_id=identity.user_id,
                    )
                )
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="proposal",
                    entity_id=prop.id,
                    actor_user_id=identity.user_id,
                    action="research.proposal.revised",
                    previous_value=prev_snapshot,
                    new_value=proposal_audit_snapshot(prop),
                    reason=payload.reason,
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to revise proposal.")

            await db.refresh(prop)
            return await self._build_detail(
                db, tenant_id=tenant_context.tenant_id, proposal=prop, identity=identity
            )

    async def assign_reviewer(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        proposal_id: UUID,
        payload: ProposalAssignReviewerRequest,
    ) -> ProposalDetailResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            prop = (
                await db.execute(
                    select(ResearchProposal)
                    .where(
                        ResearchProposal.tenant_id == tenant_context.tenant_id,
                        ResearchProposal.id == proposal_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if prop is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_PROPOSAL_NOT_FOUND",
                    title="Research proposal not found",
                    detail="Research proposal was not found.",
                )

            if not has_staff_research_permission(
                identity, "research.proposal.review", prop.department_id
            ):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    resource_id=str(prop.id),
                    reason="Actor lacks research.proposal.review for proposal department.",
                )

            if prop.status not in ("submitted", "under_review"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="RESEARCH_INVALID_TRANSITION",
                    title="Cannot assign reviewer",
                    detail=(
                        "Reviewers can only be assigned when proposal is submitted or under_review."
                    ),
                )

            if payload.reviewer_user_id == prop.submitted_by_user_id:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="RESEARCH_SELF_REVIEW_FORBIDDEN",
                    title="Self-review forbidden",
                    detail="The submitting researcher cannot be assigned as reviewer.",
                )

            rev_mem = (
                await db.execute(
                    select(InstitutionalMembership).where(
                        InstitutionalMembership.tenant_id == tenant_context.tenant_id,
                        InstitutionalMembership.user_id == payload.reviewer_user_id,
                        InstitutionalMembership.status == "active",
                    )
                )
            ).scalar_one_or_none()
            if rev_mem is None:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="RESEARCH_INVALID_REVIEWER",
                    title="Invalid reviewer",
                    detail="Assigned reviewer must hold an active membership in this university.",
                )

            prev_snapshot = proposal_audit_snapshot(prop)
            old_status = prop.status
            new_status = (
                "under_review"
                if (payload.start_review and prop.status == "submitted")
                else prop.status
            )
            prop.assigned_reviewer_user_id = payload.reviewer_user_id
            prop.assigned_reviewer_membership_id = rev_mem.id
            prop.status = new_status
            if payload.internal_notes is not None:
                prop.internal_reviewer_notes = payload.internal_notes
            prop.updated_by_user_id = identity.user_id

            try:
                db.add(
                    ResearchProposalReview(
                        tenant_id=tenant_context.tenant_id,
                        proposal_id=prop.id,
                        version_number=prop.version_number,
                        event_type="reviewer_assigned",
                        from_status=old_status,
                        to_status=new_status,
                        internal_reviewer_notes=payload.internal_notes,
                        reviewer_user_id=payload.reviewer_user_id,
                        actor_user_id=identity.user_id,
                    )
                )
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="proposal",
                    entity_id=prop.id,
                    actor_user_id=identity.user_id,
                    action="research.proposal.reviewer_assigned",
                    previous_value=prev_snapshot,
                    new_value=proposal_audit_snapshot(prop),
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to assign proposal reviewer.")

            await db.refresh(prop)
            return await self._build_detail(
                db, tenant_id=tenant_context.tenant_id, proposal=prop, identity=identity
            )

    async def record_review_note(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        proposal_id: UUID,
        payload: ProposalReviewNoteRequest,
    ) -> ProposalDetailResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            prop = (
                await db.execute(
                    select(ResearchProposal)
                    .where(
                        ResearchProposal.tenant_id == tenant_context.tenant_id,
                        ResearchProposal.id == proposal_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if prop is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_PROPOSAL_NOT_FOUND",
                    title="Research proposal not found",
                    detail="Research proposal was not found.",
                )

            if not has_staff_research_permission(
                identity, "research.proposal.review", prop.department_id
            ):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    resource_id=str(prop.id),
                    reason="Actor lacks research.proposal.review for proposal department.",
                )

            if prop.status not in ("submitted", "under_review"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="RESEARCH_INVALID_TRANSITION",
                    title="Review notes locked",
                    detail=(
                        "Review notes can only be recorded while proposal is submitted "
                        "or under_review."
                    ),
                )

            prev_snapshot = proposal_audit_snapshot(prop)
            old_status = prop.status
            if prop.status == "submitted":
                prop.status = "under_review"
            if payload.applicant_feedback is not None:
                prop.applicant_feedback = payload.applicant_feedback
            if payload.internal_reviewer_notes is not None:
                prop.internal_reviewer_notes = payload.internal_reviewer_notes
            prop.updated_by_user_id = identity.user_id

            try:
                db.add(
                    ResearchProposalReview(
                        tenant_id=tenant_context.tenant_id,
                        proposal_id=prop.id,
                        version_number=prop.version_number,
                        event_type="review_noted",
                        from_status=old_status,
                        to_status=prop.status,
                        applicant_feedback=payload.applicant_feedback,
                        internal_reviewer_notes=payload.internal_reviewer_notes,
                        reviewer_user_id=prop.assigned_reviewer_user_id,
                        actor_user_id=identity.user_id,
                    )
                )
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="proposal",
                    entity_id=prop.id,
                    actor_user_id=identity.user_id,
                    action="research.proposal.review_noted",
                    previous_value=prev_snapshot,
                    new_value=proposal_audit_snapshot(prop),
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to record review notes.")

            await db.refresh(prop)
            return await self._build_detail(
                db, tenant_id=tenant_context.tenant_id, proposal=prop, identity=identity
            )

    async def decide_proposal(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        proposal_id: UUID,
        payload: ProposalDecisionRequest,
        session: AsyncSession | None = None,
    ) -> ProposalDetailResponse:
        cm = (
            nullcontext(session)
            if session is not None
            else self._db_manager.tenant_session(tenant_context)
        )
        async with cm as db:
            prop = (
                await db.execute(
                    select(ResearchProposal)
                    .where(
                        ResearchProposal.tenant_id == tenant_context.tenant_id,
                        ResearchProposal.id == proposal_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if prop is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_PROPOSAL_NOT_FOUND",
                    title="Research proposal not found",
                    detail="Research proposal was not found.",
                )

            if not has_staff_research_permission(
                identity, "research.proposal.decide", prop.department_id
            ):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    resource_id=str(prop.id),
                    reason="Actor lacks research.proposal.decide for proposal department.",
                )

            if prop.status not in ("submitted", "under_review"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="RESEARCH_INVALID_TRANSITION",
                    title="Decision not allowed",
                    detail=f"Cannot decide proposal in '{prop.status}' status.",
                )

            if identity.user_id == prop.submitted_by_user_id:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="RESEARCH_SELF_DECISION_FORBIDDEN",
                    title="Self-approval forbidden",
                    detail="Submitting researcher cannot decide their own proposal.",
                )

            prev_snapshot = proposal_audit_snapshot(prop)
            old_status = prop.status
            now = datetime.now(UTC)
            prop.status = payload.decision
            prop.review_decision = payload.decision
            prop.decision_reason = payload.decision_reason
            if payload.applicant_feedback is not None:
                prop.applicant_feedback = payload.applicant_feedback
            if payload.internal_reviewer_notes is not None:
                prop.internal_reviewer_notes = payload.internal_reviewer_notes
            prop.decided_by_user_id = identity.user_id
            prop.decided_at = now
            prop.updated_by_user_id = identity.user_id

            try:
                db.add(
                    ResearchProposalReview(
                        tenant_id=tenant_context.tenant_id,
                        proposal_id=prop.id,
                        version_number=prop.version_number,
                        event_type=payload.decision,
                        from_status=old_status,
                        to_status=payload.decision,
                        decision=payload.decision,
                        decision_reason=payload.decision_reason,
                        applicant_feedback=payload.applicant_feedback,
                        internal_reviewer_notes=payload.internal_reviewer_notes,
                        reviewer_user_id=prop.assigned_reviewer_user_id,
                        actor_user_id=identity.user_id,
                    )
                )
                add_research_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="proposal",
                    entity_id=prop.id,
                    actor_user_id=identity.user_id,
                    action=f"research.proposal.{payload.decision}",
                    previous_value=prev_snapshot,
                    new_value=proposal_audit_snapshot(prop),
                    reason=payload.decision_reason,
                )
                await db.flush()
            except DBAPIError as exc:
                raise_research_conflict(exc, fallback_detail="Unable to record proposal decision.")

            await db.refresh(prop)
            return await self._build_detail(
                db, tenant_id=tenant_context.tenant_id, proposal=prop, identity=identity
            )
