"""API router for Research & Institutional Development (`/api/v1/research`)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status

from app.database.session import DatabaseManager
from app.modules.access.dependencies import (
    AuthorizedTenantContext,
    require_any_institutional_permission,
    require_institutional_permission,
)
from app.modules.research.operations_service import ResearchOperationsService
from app.modules.research.projects_service import ResearchProjectsService
from app.modules.research.proposals_service import ResearchProposalsService
from app.modules.research.schemas import (
    ConfidentialityLevel,
    FundingAllocationCreateRequest,
    FundingAllocationItem,
    FundingAllocationUpdateRequest,
    FundingAwardCreateRequest,
    FundingAwardDetailResponse,
    FundingAwardListResponse,
    FundingAwardUpdateRequest,
    FundingStatus,
    FundingType,
    MilestoneCreateRequest,
    MilestoneDeliverableSubmitRequest,
    MilestoneItem,
    MilestoneListResponse,
    MilestoneReviewRequest,
    MilestoneStatus,
    MilestoneUpdateRequest,
    OutputType,
    ProjectCreateRequest,
    ProjectDetailResponse,
    ProjectListResponse,
    ProjectStatus,
    ProjectStatusTransitionRequest,
    ProjectTeamMemberCreateRequest,
    ProjectTeamMemberItem,
    ProjectTeamMemberUpdateRequest,
    ProjectUpdateRequest,
    ProposalAssignReviewerRequest,
    ProposalCreateRequest,
    ProposalDecisionRequest,
    ProposalDetailResponse,
    ProposalListResponse,
    ProposalReviewNoteRequest,
    ProposalReviseRequest,
    ProposalStatus,
    ProposalUpdateRequest,
    PublicationCreateRequest,
    PublicationItem,
    PublicationListResponse,
    PublicationUpdateRequest,
    PublicationVerificationStatus,
    PublicationVerifyRequest,
    ResearchAcademicOptionsResponse,
    ResearchAuditListResponse,
    ResearchCategory,
    ResearchDepartmentOption,
    ResearchParticipantCandidateItem,
    ResearchReportsResponse,
    ResearchSummaryResponse,
)

router = APIRouter(prefix="/research", tags=["research"])


def _proj_svc(request: Request) -> ResearchProjectsService:
    db_manager: DatabaseManager = request.app.state.db_manager
    return ResearchProjectsService(db_manager)


def _prop_svc(request: Request) -> ResearchProposalsService:
    db_manager: DatabaseManager = request.app.state.db_manager
    return ResearchProposalsService(db_manager)


def _ops_svc(request: Request) -> ResearchOperationsService:
    db_manager: DatabaseManager = request.app.state.db_manager
    return ResearchOperationsService(db_manager)


_DEP_ANY_VIEW = Depends(
    require_any_institutional_permission(
        "research.project.view",
        "research.proposal.view",
        "research.funding.view",
        "research.milestone.view",
        "research.publication.view",
        "research.report.view",
        allow_subscope=True,
    )
)
_DEP_CANDIDATES = Depends(
    require_any_institutional_permission(
        "research.project.create",
        "research.team.manage",
        "research.proposal.review",
        allow_subscope=True,
    )
)
_DEP_PROJ_VIEW = Depends(
    require_institutional_permission("research.project.view", allow_subscope=True)
)
_DEP_PROJ_CREATE = Depends(
    require_institutional_permission(
        "research.project.create", require_csrf=True, allow_subscope=True
    )
)
_DEP_PROJ_UPDATE = Depends(
    require_any_institutional_permission(
        "research.project.update",
        "research.project.manage",
        require_csrf=True,
        allow_subscope=True,
    )
)
_DEP_PROJ_STATUS = Depends(
    require_any_institutional_permission(
        "research.project.create",
        "research.project.manage",
        require_csrf=True,
        allow_subscope=True,
    )
)
_DEP_TEAM_VIEW = Depends(
    require_institutional_permission("research.team.view", allow_subscope=True)
)
_DEP_TEAM_MANAGE = Depends(
    require_institutional_permission("research.team.manage", require_csrf=True, allow_subscope=True)
)
_DEP_PROP_VIEW = Depends(
    require_institutional_permission("research.proposal.view", allow_subscope=True)
)
_DEP_PROP_SUBMIT = Depends(
    require_institutional_permission(
        "research.proposal.submit", require_csrf=True, allow_subscope=True
    )
)
_DEP_PROP_REVIEW = Depends(
    require_institutional_permission(
        "research.proposal.review", require_csrf=True, allow_subscope=True
    )
)
_DEP_PROP_DECIDE = Depends(
    require_institutional_permission(
        "research.proposal.decide", require_csrf=True, allow_subscope=True
    )
)
_DEP_FUND_VIEW = Depends(
    require_institutional_permission("research.funding.view", allow_subscope=True)
)
_DEP_FUND_MANAGE = Depends(
    require_institutional_permission(
        "research.funding.manage", require_csrf=True, allow_subscope=True
    )
)
_DEP_MILE_VIEW = Depends(
    require_institutional_permission("research.milestone.view", allow_subscope=True)
)
_DEP_MILE_MANAGE = Depends(
    require_institutional_permission(
        "research.milestone.manage", require_csrf=True, allow_subscope=True
    )
)
_DEP_MILE_SUBMIT = Depends(
    require_any_institutional_permission(
        "research.milestone.submit",
        "research.milestone.manage",
        require_csrf=True,
        allow_subscope=True,
    )
)
_DEP_PUB_VIEW = Depends(
    require_institutional_permission("research.publication.view", allow_subscope=True)
)
_DEP_PUB_MANAGE = Depends(
    require_institutional_permission(
        "research.publication.manage", require_csrf=True, allow_subscope=True
    )
)
_DEP_PUB_VERIFY = Depends(
    require_institutional_permission(
        "research.publication.verify", require_csrf=True, allow_subscope=True
    )
)
_DEP_REPORT_VIEW = Depends(
    require_institutional_permission("research.report.view", allow_subscope=True)
)
_DEP_AUDIT_VIEW = Depends(require_institutional_permission("audit.view", allow_subscope=True))


# ------------------------------------------------------------------
# Reference Lookups & Summary / Reports
# ------------------------------------------------------------------


@router.get("/departments", response_model=list[ResearchDepartmentOption])
async def list_research_departments(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_ANY_VIEW],
) -> list[ResearchDepartmentOption]:
    return await _proj_svc(request).list_departments(
        tenant_context=auth.tenant_ctx, identity=auth.identity
    )


@router.get("/academic-options", response_model=ResearchAcademicOptionsResponse)
async def list_research_academic_options(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_ANY_VIEW],
) -> ResearchAcademicOptionsResponse:
    return await _proj_svc(request).list_academic_options(
        tenant_context=auth.tenant_ctx, identity=auth.identity
    )


@router.get("/participant-candidates", response_model=list[ResearchParticipantCandidateItem])
async def list_research_participant_candidates(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_CANDIDATES],
    participant_type: Annotated[str | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[ResearchParticipantCandidateItem]:
    return await _proj_svc(request).list_participant_candidates(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        participant_type=participant_type,
        search=search,
        limit=limit,
    )


@router.get("/summary", response_model=ResearchSummaryResponse)
async def get_research_summary(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_REPORT_VIEW],
) -> ResearchSummaryResponse:
    return await _ops_svc(request).get_summary(
        tenant_context=auth.tenant_ctx, identity=auth.identity
    )


@router.get("/reports", response_model=ResearchReportsResponse)
async def get_research_reports(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_REPORT_VIEW],
) -> ResearchReportsResponse:
    return await _ops_svc(request).get_reports(
        tenant_context=auth.tenant_ctx, identity=auth.identity
    )


@router.get("/audit-events", response_model=ResearchAuditListResponse)
async def list_research_audit_events(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_REPORT_VIEW],
    _audit_auth: Annotated[AuthorizedTenantContext, _DEP_AUDIT_VIEW],
    entity_type: Annotated[str | None, Query(max_length=32)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ResearchAuditListResponse:
    return await _ops_svc(request).list_audit_events(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        entity_type=entity_type,
        limit=limit,
        offset=offset,
    )


# ------------------------------------------------------------------
# Projects & Project Team Members
# ------------------------------------------------------------------


@router.get("/projects", response_model=ProjectListResponse)
async def list_projects(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_PROJ_VIEW],
    status_filter: Annotated[ProjectStatus | None, Query(alias="status")] = None,
    department_id: Annotated[UUID | None, Query()] = None,
    research_category: Annotated[ResearchCategory | None, Query()] = None,
    confidentiality_level: Annotated[ConfidentialityLevel | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ProjectListResponse:
    return await _proj_svc(request).list_projects(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        status_filter=status_filter,
        department_id=department_id,
        research_category=research_category,
        confidentiality_level=confidentiality_level,
        search=search,
        limit=limit,
        offset=offset,
    )


@router.post("/projects", response_model=ProjectDetailResponse, status_code=status.HTTP_201_CREATED)
async def create_project(
    request: Request,
    payload: ProjectCreateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_PROJ_CREATE],
) -> ProjectDetailResponse:
    return await _proj_svc(request).create_project(
        tenant_context=auth.tenant_ctx, identity=auth.identity, payload=payload
    )


@router.get("/projects/{project_id}", response_model=ProjectDetailResponse)
async def get_project_detail(
    request: Request,
    project_id: UUID,
    auth: Annotated[AuthorizedTenantContext, _DEP_PROJ_VIEW],
) -> ProjectDetailResponse:
    return await _proj_svc(request).get_project_detail(
        tenant_context=auth.tenant_ctx, identity=auth.identity, project_id=project_id
    )


@router.patch("/projects/{project_id}", response_model=ProjectDetailResponse)
async def update_project(
    request: Request,
    project_id: UUID,
    payload: ProjectUpdateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_PROJ_UPDATE],
) -> ProjectDetailResponse:
    return await _proj_svc(request).update_project(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        project_id=project_id,
        payload=payload,
    )


@router.post("/projects/{project_id}/status", response_model=ProjectDetailResponse)
async def transition_project_status(
    request: Request,
    project_id: UUID,
    payload: ProjectStatusTransitionRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_PROJ_STATUS],
) -> ProjectDetailResponse:
    return await _proj_svc(request).transition_project_status(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        project_id=project_id,
        payload=payload,
    )


@router.get("/projects/{project_id}/team", response_model=list[ProjectTeamMemberItem])
async def list_project_team(
    request: Request,
    project_id: UUID,
    auth: Annotated[AuthorizedTenantContext, _DEP_TEAM_VIEW],
) -> list[ProjectTeamMemberItem]:
    return await _proj_svc(request).list_project_team(
        tenant_context=auth.tenant_ctx, identity=auth.identity, project_id=project_id
    )


@router.post(
    "/projects/{project_id}/team",
    response_model=ProjectTeamMemberItem,
    status_code=status.HTTP_201_CREATED,
)
async def add_project_team_member(
    request: Request,
    project_id: UUID,
    payload: ProjectTeamMemberCreateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_TEAM_MANAGE],
) -> ProjectTeamMemberItem:
    return await _proj_svc(request).add_project_team_member(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        project_id=project_id,
        payload=payload,
    )


@router.patch("/projects/{project_id}/team/{member_id}", response_model=ProjectTeamMemberItem)
async def update_project_team_member(
    request: Request,
    project_id: UUID,
    member_id: UUID,
    payload: ProjectTeamMemberUpdateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_TEAM_MANAGE],
) -> ProjectTeamMemberItem:
    return await _proj_svc(request).update_project_team_member(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        project_id=project_id,
        member_id=member_id,
        payload=payload,
    )


# ------------------------------------------------------------------
# Proposals & Review Workflow
# ------------------------------------------------------------------


@router.get("/proposals", response_model=ProposalListResponse)
async def list_proposals(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_PROP_VIEW],
    status_filter: Annotated[ProposalStatus | None, Query(alias="status")] = None,
    department_id: Annotated[UUID | None, Query()] = None,
    project_id: Annotated[UUID | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ProposalListResponse:
    return await _prop_svc(request).list_proposals(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        status_filter=status_filter,
        department_id=department_id,
        project_id=project_id,
        search=search,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/proposals", response_model=ProposalDetailResponse, status_code=status.HTTP_201_CREATED
)
async def create_proposal(
    request: Request,
    payload: ProposalCreateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_PROP_SUBMIT],
) -> ProposalDetailResponse:
    return await _prop_svc(request).create_proposal(
        tenant_context=auth.tenant_ctx, identity=auth.identity, payload=payload
    )


@router.get("/proposals/{proposal_id}", response_model=ProposalDetailResponse)
async def get_proposal_detail(
    request: Request,
    proposal_id: UUID,
    auth: Annotated[AuthorizedTenantContext, _DEP_PROP_VIEW],
) -> ProposalDetailResponse:
    return await _prop_svc(request).get_proposal_detail(
        tenant_context=auth.tenant_ctx, identity=auth.identity, proposal_id=proposal_id
    )


@router.patch("/proposals/{proposal_id}", response_model=ProposalDetailResponse)
async def update_proposal(
    request: Request,
    proposal_id: UUID,
    payload: ProposalUpdateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_PROP_SUBMIT],
) -> ProposalDetailResponse:
    return await _prop_svc(request).update_proposal(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        proposal_id=proposal_id,
        payload=payload,
    )


@router.post("/proposals/{proposal_id}/submit", response_model=ProposalDetailResponse)
async def submit_proposal(
    request: Request,
    proposal_id: UUID,
    auth: Annotated[AuthorizedTenantContext, _DEP_PROP_SUBMIT],
) -> ProposalDetailResponse:
    return await _prop_svc(request).submit_proposal(
        tenant_context=auth.tenant_ctx, identity=auth.identity, proposal_id=proposal_id
    )


@router.post("/proposals/{proposal_id}/revise", response_model=ProposalDetailResponse)
async def revise_proposal(
    request: Request,
    proposal_id: UUID,
    payload: ProposalReviseRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_PROP_SUBMIT],
) -> ProposalDetailResponse:
    return await _prop_svc(request).revise_proposal(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        proposal_id=proposal_id,
        payload=payload,
    )


@router.post("/proposals/{proposal_id}/assign-reviewer", response_model=ProposalDetailResponse)
async def assign_proposal_reviewer(
    request: Request,
    proposal_id: UUID,
    payload: ProposalAssignReviewerRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_PROP_REVIEW],
) -> ProposalDetailResponse:
    return await _prop_svc(request).assign_reviewer(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        proposal_id=proposal_id,
        payload=payload,
    )


@router.post("/proposals/{proposal_id}/review-note", response_model=ProposalDetailResponse)
async def record_proposal_review_note(
    request: Request,
    proposal_id: UUID,
    payload: ProposalReviewNoteRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_PROP_REVIEW],
) -> ProposalDetailResponse:
    return await _prop_svc(request).record_review_note(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        proposal_id=proposal_id,
        payload=payload,
    )


@router.post("/proposals/{proposal_id}/decide", response_model=ProposalDetailResponse)
async def decide_proposal(
    request: Request,
    proposal_id: UUID,
    payload: ProposalDecisionRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_PROP_DECIDE],
) -> ProposalDetailResponse:
    return await _prop_svc(request).decide_proposal(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        proposal_id=proposal_id,
        payload=payload,
    )


# ------------------------------------------------------------------
# Funding Awards & Allocations
# ------------------------------------------------------------------


@router.get("/funding/awards", response_model=FundingAwardListResponse)
async def list_funding_awards(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_FUND_VIEW],
    project_id: Annotated[UUID | None, Query()] = None,
    status_filter: Annotated[FundingStatus | None, Query(alias="status")] = None,
    funding_type: Annotated[FundingType | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FundingAwardListResponse:
    return await _ops_svc(request).list_funding_awards(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        project_id=project_id,
        status_filter=status_filter,
        funding_type=funding_type,
        search=search,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/funding/awards",
    response_model=FundingAwardDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_funding_award(
    request: Request,
    payload: FundingAwardCreateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_FUND_MANAGE],
) -> FundingAwardDetailResponse:
    return await _ops_svc(request).create_funding_award(
        tenant_context=auth.tenant_ctx, identity=auth.identity, payload=payload
    )


@router.get("/funding/awards/{award_id}", response_model=FundingAwardDetailResponse)
async def get_funding_award_detail(
    request: Request,
    award_id: UUID,
    auth: Annotated[AuthorizedTenantContext, _DEP_FUND_VIEW],
) -> FundingAwardDetailResponse:
    return await _ops_svc(request).get_funding_award_detail(
        tenant_context=auth.tenant_ctx, identity=auth.identity, award_id=award_id
    )


@router.patch("/funding/awards/{award_id}", response_model=FundingAwardDetailResponse)
async def update_funding_award(
    request: Request,
    award_id: UUID,
    payload: FundingAwardUpdateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_FUND_MANAGE],
) -> FundingAwardDetailResponse:
    return await _ops_svc(request).update_funding_award(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        award_id=award_id,
        payload=payload,
    )


@router.post(
    "/funding/awards/{award_id}/allocations",
    response_model=FundingAllocationItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_funding_allocation(
    request: Request,
    award_id: UUID,
    payload: FundingAllocationCreateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_FUND_MANAGE],
) -> FundingAllocationItem:
    return await _ops_svc(request).create_funding_allocation(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        award_id=award_id,
        payload=payload,
    )


@router.patch("/funding/allocations/{allocation_id}", response_model=FundingAllocationItem)
async def update_funding_allocation(
    request: Request,
    allocation_id: UUID,
    payload: FundingAllocationUpdateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_FUND_MANAGE],
) -> FundingAllocationItem:
    return await _ops_svc(request).update_funding_allocation(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        allocation_id=allocation_id,
        payload=payload,
    )


# ------------------------------------------------------------------
# Milestones & Deliverables
# ------------------------------------------------------------------


@router.get("/milestones", response_model=MilestoneListResponse)
async def list_milestones(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_MILE_VIEW],
    project_id: Annotated[UUID | None, Query()] = None,
    status_filter: Annotated[MilestoneStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> MilestoneListResponse:
    return await _ops_svc(request).list_milestones(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        project_id=project_id,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )


@router.post("/milestones", response_model=MilestoneItem, status_code=status.HTTP_201_CREATED)
async def create_milestone(
    request: Request,
    payload: MilestoneCreateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_MILE_MANAGE],
) -> MilestoneItem:
    return await _ops_svc(request).create_milestone(
        tenant_context=auth.tenant_ctx, identity=auth.identity, payload=payload
    )


@router.patch("/milestones/{milestone_id}", response_model=MilestoneItem)
async def update_milestone(
    request: Request,
    milestone_id: UUID,
    payload: MilestoneUpdateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_MILE_SUBMIT],
) -> MilestoneItem:
    return await _ops_svc(request).update_milestone(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        milestone_id=milestone_id,
        payload=payload,
    )


@router.post("/milestones/{milestone_id}/submit", response_model=MilestoneItem)
async def submit_milestone_deliverable(
    request: Request,
    milestone_id: UUID,
    payload: MilestoneDeliverableSubmitRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_MILE_SUBMIT],
) -> MilestoneItem:
    return await _ops_svc(request).submit_milestone_deliverable(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        milestone_id=milestone_id,
        payload=payload,
    )


@router.post("/milestones/{milestone_id}/review", response_model=MilestoneItem)
async def review_milestone(
    request: Request,
    milestone_id: UUID,
    payload: MilestoneReviewRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_MILE_MANAGE],
) -> MilestoneItem:
    return await _ops_svc(request).review_milestone(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        milestone_id=milestone_id,
        payload=payload,
    )


# ------------------------------------------------------------------
# Publications & Outputs
# ------------------------------------------------------------------


@router.get("/publications", response_model=PublicationListResponse)
async def list_publications(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_PUB_VIEW],
    project_id: Annotated[UUID | None, Query()] = None,
    output_type: Annotated[OutputType | None, Query()] = None,
    verification_status: Annotated[PublicationVerificationStatus | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PublicationListResponse:
    return await _ops_svc(request).list_publications(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        project_id=project_id,
        output_type=output_type,
        verification_status=verification_status,
        search=search,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/publications",
    response_model=PublicationItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_publication(
    request: Request,
    payload: PublicationCreateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_PUB_MANAGE],
) -> PublicationItem:
    return await _ops_svc(request).create_publication(
        tenant_context=auth.tenant_ctx, identity=auth.identity, payload=payload
    )


@router.get("/publications/{publication_id}", response_model=PublicationItem)
async def get_publication_detail(
    request: Request,
    publication_id: UUID,
    auth: Annotated[AuthorizedTenantContext, _DEP_PUB_VIEW],
) -> PublicationItem:
    return await _ops_svc(request).get_publication_detail(
        tenant_context=auth.tenant_ctx, identity=auth.identity, publication_id=publication_id
    )


@router.patch("/publications/{publication_id}", response_model=PublicationItem)
async def update_publication(
    request: Request,
    publication_id: UUID,
    payload: PublicationUpdateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_PUB_MANAGE],
) -> PublicationItem:
    return await _ops_svc(request).update_publication(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        publication_id=publication_id,
        payload=payload,
    )


@router.post("/publications/{publication_id}/verify", response_model=PublicationItem)
async def verify_publication(
    request: Request,
    publication_id: UUID,
    payload: PublicationVerifyRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_PUB_VERIFY],
) -> PublicationItem:
    return await _ops_svc(request).verify_publication(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        publication_id=publication_id,
        payload=payload,
    )
