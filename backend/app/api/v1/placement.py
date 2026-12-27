from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status

from app.modules.access.dependencies import (
    AuthorizedTenantContext,
    require_any_institutional_permission,
    require_institutional_permission,
)
from app.modules.auth.dependencies import get_db_manager_required
from app.modules.placement.schemas import (
    ApplicationCreateRequest,
    ApplicationDetailResponse,
    ApplicationItem,
    ApplicationListResponse,
    ApplicationStaffReviewRequest,
    ApplicationWithdrawRequest,
    DriveCreateRequest,
    DriveItem,
    DriveListResponse,
    DriveTransitionRequest,
    DriveUpdateRequest,
    EligibilityEvaluationResponse,
    EligibilityVerificationRequest,
    EmployerContactCreateRequest,
    EmployerContactItem,
    EmployerContactUpdateRequest,
    EmployerCreateRequest,
    EmployerItem,
    EmployerListResponse,
    EmployerUpdateRequest,
    InterviewItem,
    InterviewListResponse,
    InterviewScheduleRequest,
    InterviewStageCreateRequest,
    InterviewStageItem,
    InterviewUpdateRequest,
    OfferCreateRequest,
    OfferItem,
    OfferListResponse,
    OfferStudentRespondRequest,
    OfferWithdrawRequest,
    OpportunityCreateRequest,
    OpportunityItem,
    OpportunityListResponse,
    OpportunityTransitionRequest,
    OpportunityUpdateRequest,
    OutcomeCorrectRequest,
    OutcomeItem,
    OutcomeListResponse,
    OutcomeVerifyRequest,
    PlacementAuditListResponse,
    PlacementSummaryResponse,
)
from app.modules.placement.service import PlacementCatalogService
from app.modules.placement.workflow_service import PlacementWorkflowService

router = APIRouter(prefix="/placement", tags=["Placement"])

_DEP_EMP_VIEW = Depends(
    require_institutional_permission("placement.employer.view", allow_subscope=True)
)
_DEP_EMP_MANAGE = Depends(
    require_institutional_permission("placement.employer.manage", require_csrf=True)
)
_DEP_OPP_VIEW = Depends(
    require_any_institutional_permission(
        "placement.opportunity.view",
        "placement.self.view",
        allow_subscope=True,
    )
)
_DEP_OPP_MANAGE = Depends(
    require_institutional_permission("placement.opportunity.manage", require_csrf=True)
)
_DEP_DRIVE_VIEW = Depends(
    require_any_institutional_permission(
        "placement.drive.view",
        "placement.self.view",
        allow_subscope=True,
    )
)
_DEP_DRIVE_MANAGE = Depends(
    require_institutional_permission("placement.drive.manage", require_csrf=True)
)
_DEP_ELIG_EVAL = Depends(
    require_institutional_permission("placement.eligibility.evaluate", allow_subscope=True)
)
_DEP_ELIG_VERIFY = Depends(
    require_institutional_permission(
        "placement.eligibility.evaluate", require_csrf=True, allow_subscope=True
    )
)
_DEP_APP_VIEW = Depends(
    require_institutional_permission("placement.application.view", allow_subscope=True)
)
_DEP_APP_OR_SELF_VIEW = Depends(
    require_any_institutional_permission(
        "placement.application.view",
        "placement.self.view",
        allow_subscope=True,
    )
)
_DEP_APP_REVIEW = Depends(
    require_institutional_permission(
        "placement.application.review", require_csrf=True, allow_subscope=True
    )
)
_DEP_INT_MANAGE = Depends(
    require_institutional_permission("placement.interview.manage", require_csrf=True)
)
_DEP_OFFER_MANAGE = Depends(
    require_institutional_permission("placement.offer.manage", require_csrf=True)
)
_DEP_OUTCOME_VERIFY = Depends(
    require_institutional_permission("placement.outcome.verify", require_csrf=True)
)
_DEP_REPORT_VIEW = Depends(
    require_institutional_permission("placement.report.view", allow_subscope=True)
)
_DEP_AUDIT_VIEW = Depends(
    require_institutional_permission("placement.report.view", allow_subscope=True)
)
_DEP_SELF_VIEW = Depends(
    require_institutional_permission("placement.self.view", allow_subscope=True)
)
_DEP_SELF_APPLY = Depends(
    require_institutional_permission("placement.self.apply", require_csrf=True, allow_subscope=True)
)


def _catalog(request: Request) -> PlacementCatalogService:
    return PlacementCatalogService(get_db_manager_required(request))


def _workflow(request: Request) -> PlacementWorkflowService:
    return PlacementWorkflowService(get_db_manager_required(request))


# ------------------------------------------------------------------
# Employers & Contacts
# ------------------------------------------------------------------


@router.get("/employers", response_model=EmployerListResponse)
async def list_employers(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_EMP_VIEW],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    q: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> EmployerListResponse:
    return await _catalog(request).list_employers(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        status_filter=status_filter,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.post("/employers", response_model=EmployerItem, status_code=status.HTTP_201_CREATED)
async def create_employer(
    request: Request,
    payload: EmployerCreateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_EMP_MANAGE],
) -> EmployerItem:
    return await _catalog(request).create_employer(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        payload=payload,
    )


@router.get("/employers/{employer_id}", response_model=EmployerItem)
async def get_employer(
    request: Request,
    employer_id: UUID,
    auth: Annotated[AuthorizedTenantContext, _DEP_EMP_VIEW],
) -> EmployerItem:
    return await _catalog(request).get_employer(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        employer_id=employer_id,
    )


@router.patch("/employers/{employer_id}", response_model=EmployerItem)
async def update_employer(
    request: Request,
    employer_id: UUID,
    payload: EmployerUpdateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_EMP_MANAGE],
) -> EmployerItem:
    return await _catalog(request).update_employer(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        employer_id=employer_id,
        payload=payload,
    )


@router.post(
    "/employers/{employer_id}/contacts",
    response_model=EmployerContactItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_employer_contact(
    request: Request,
    employer_id: UUID,
    payload: EmployerContactCreateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_EMP_MANAGE],
) -> EmployerContactItem:
    return await _catalog(request).create_employer_contact(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        employer_id=employer_id,
        payload=payload,
    )


@router.patch("/employer-contacts/{contact_id}", response_model=EmployerContactItem)
async def update_employer_contact(
    request: Request,
    contact_id: UUID,
    payload: EmployerContactUpdateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_EMP_MANAGE],
) -> EmployerContactItem:
    return await _catalog(request).update_employer_contact(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        contact_id=contact_id,
        payload=payload,
    )


# ------------------------------------------------------------------
# Opportunities & Interview Stages
# ------------------------------------------------------------------


@router.get("/opportunities", response_model=OpportunityListResponse)
async def list_opportunities(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_OPP_VIEW],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    employer_id: UUID | None = None,
    opportunity_type: str | None = None,
    q: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OpportunityListResponse:
    return await _catalog(request).list_opportunities(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        status_filter=status_filter,
        employer_id=employer_id,
        opportunity_type=opportunity_type,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.post("/opportunities", response_model=OpportunityItem, status_code=status.HTTP_201_CREATED)
async def create_opportunity(
    request: Request,
    payload: OpportunityCreateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_OPP_MANAGE],
) -> OpportunityItem:
    return await _catalog(request).create_opportunity(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        payload=payload,
    )


@router.get("/opportunities/{opportunity_id}", response_model=OpportunityItem)
async def get_opportunity(
    request: Request,
    opportunity_id: UUID,
    auth: Annotated[AuthorizedTenantContext, _DEP_OPP_VIEW],
) -> OpportunityItem:
    return await _catalog(request).get_opportunity(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        opportunity_id=opportunity_id,
    )


@router.patch("/opportunities/{opportunity_id}", response_model=OpportunityItem)
async def update_opportunity(
    request: Request,
    opportunity_id: UUID,
    payload: OpportunityUpdateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_OPP_MANAGE],
) -> OpportunityItem:
    return await _catalog(request).update_opportunity(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        opportunity_id=opportunity_id,
        payload=payload,
    )


@router.post("/opportunities/{opportunity_id}/transition", response_model=OpportunityItem)
async def transition_opportunity(
    request: Request,
    opportunity_id: UUID,
    payload: OpportunityTransitionRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_OPP_MANAGE],
) -> OpportunityItem:
    return await _catalog(request).transition_opportunity(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        opportunity_id=opportunity_id,
        payload=payload,
    )


@router.get("/opportunities/{opportunity_id}/stages", response_model=list[InterviewStageItem])
async def list_interview_stages(
    request: Request,
    opportunity_id: UUID,
    auth: Annotated[AuthorizedTenantContext, _DEP_OPP_VIEW],
) -> list[InterviewStageItem]:
    return await _workflow(request).list_interview_stages(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        opportunity_id=opportunity_id,
    )


@router.post(
    "/interview-stages",
    response_model=InterviewStageItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_interview_stage(
    request: Request,
    payload: InterviewStageCreateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_INT_MANAGE],
) -> InterviewStageItem:
    return await _workflow(request).create_interview_stage(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        payload=payload,
    )


# ------------------------------------------------------------------
# Placement Drives
# ------------------------------------------------------------------


@router.get("/drives", response_model=DriveListResponse)
async def list_drives(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_DRIVE_VIEW],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DriveListResponse:
    return await _catalog(request).list_drives(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )


@router.post("/drives", response_model=DriveItem, status_code=status.HTTP_201_CREATED)
async def create_drive(
    request: Request,
    payload: DriveCreateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_DRIVE_MANAGE],
) -> DriveItem:
    return await _catalog(request).create_drive(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        payload=payload,
    )


@router.get("/drives/{drive_id}", response_model=DriveItem)
async def get_drive(
    request: Request,
    drive_id: UUID,
    auth: Annotated[AuthorizedTenantContext, _DEP_DRIVE_VIEW],
) -> DriveItem:
    return await _catalog(request).get_drive(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        drive_id=drive_id,
    )


@router.patch("/drives/{drive_id}", response_model=DriveItem)
async def update_drive(
    request: Request,
    drive_id: UUID,
    payload: DriveUpdateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_DRIVE_MANAGE],
) -> DriveItem:
    return await _catalog(request).update_drive(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        drive_id=drive_id,
        payload=payload,
    )


@router.post("/drives/{drive_id}/transition", response_model=DriveItem)
async def transition_drive(
    request: Request,
    drive_id: UUID,
    payload: DriveTransitionRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_DRIVE_MANAGE],
) -> DriveItem:
    return await _catalog(request).transition_drive(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        drive_id=drive_id,
        payload=payload,
    )


# ------------------------------------------------------------------
# Eligibility Evaluation
# ------------------------------------------------------------------


@router.get("/me/eligibility", response_model=EligibilityEvaluationResponse)
async def evaluate_my_eligibility(
    request: Request,
    opportunity_id: UUID,
    auth: Annotated[AuthorizedTenantContext, _DEP_SELF_VIEW],
    drive_id: UUID | None = None,
) -> EligibilityEvaluationResponse:
    return await _workflow(request).evaluate_eligibility_for_me(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        opportunity_id=opportunity_id,
        drive_id=drive_id,
    )


@router.get("/eligibility/evaluate", response_model=EligibilityEvaluationResponse)
async def evaluate_student_eligibility_endpoint(
    request: Request,
    student_id: UUID,
    opportunity_id: UUID,
    auth: Annotated[AuthorizedTenantContext, _DEP_ELIG_EVAL],
    drive_id: UUID | None = None,
) -> EligibilityEvaluationResponse:
    return await _workflow(request).evaluate_eligibility_for_student(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        student_id=student_id,
        opportunity_id=opportunity_id,
        drive_id=drive_id,
    )


@router.post(
    "/applications/{application_id}/verify-eligibility",
    response_model=ApplicationItem,
)
async def verify_application_eligibility(
    request: Request,
    application_id: UUID,
    payload: EligibilityVerificationRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_ELIG_VERIFY],
) -> ApplicationItem:
    return await _workflow(request).verify_application_eligibility(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        application_id=application_id,
        payload=payload,
    )


# ------------------------------------------------------------------
# Applications (Student & Staff)
# ------------------------------------------------------------------


@router.get("/me/applications", response_model=ApplicationListResponse)
async def list_my_applications(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_SELF_VIEW],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ApplicationListResponse:
    return await _workflow(request).list_my_applications(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/me/applications",
    response_model=ApplicationItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_my_application(
    request: Request,
    payload: ApplicationCreateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_SELF_APPLY],
) -> ApplicationItem:
    return await _workflow(request).create_application_for_me(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        payload=payload,
    )


@router.post("/me/applications/{application_id}/submit", response_model=ApplicationItem)
async def submit_my_application(
    request: Request,
    application_id: UUID,
    auth: Annotated[AuthorizedTenantContext, _DEP_SELF_APPLY],
) -> ApplicationItem:
    return await _workflow(request).submit_my_application(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        application_id=application_id,
    )


@router.post("/me/applications/{application_id}/withdraw", response_model=ApplicationItem)
async def withdraw_my_application(
    request: Request,
    application_id: UUID,
    payload: ApplicationWithdrawRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_SELF_APPLY],
) -> ApplicationItem:
    return await _workflow(request).withdraw_my_application(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        application_id=application_id,
        payload=payload,
    )


@router.get("/applications", response_model=ApplicationListResponse)
async def list_applications(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_APP_VIEW],
    opportunity_id: UUID | None = None,
    drive_id: UUID | None = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ApplicationListResponse:
    return await _workflow(request).list_applications(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        opportunity_id=opportunity_id,
        drive_id=drive_id,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )


@router.get("/applications/{application_id}", response_model=ApplicationDetailResponse)
async def get_application_detail(
    request: Request,
    application_id: UUID,
    auth: Annotated[AuthorizedTenantContext, _DEP_APP_OR_SELF_VIEW],
) -> ApplicationDetailResponse:
    return await _workflow(request).get_application_detail(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        application_id=application_id,
    )


@router.post("/applications/{application_id}/review", response_model=ApplicationItem)
async def review_application(
    request: Request,
    application_id: UUID,
    payload: ApplicationStaffReviewRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_APP_REVIEW],
) -> ApplicationItem:
    return await _workflow(request).review_application(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        application_id=application_id,
        payload=payload,
    )


# ------------------------------------------------------------------
# Interviews
# ------------------------------------------------------------------


@router.get("/me/interviews", response_model=InterviewListResponse)
async def list_my_interviews(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_SELF_VIEW],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> InterviewListResponse:
    return await _workflow(request).list_my_interviews(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        limit=limit,
        offset=offset,
    )


@router.get("/interviews", response_model=InterviewListResponse)
async def list_interviews(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_APP_VIEW],
    application_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> InterviewListResponse:
    return await _workflow(request).list_interviews(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        application_id=application_id,
        limit=limit,
        offset=offset,
    )


@router.post("/interviews", response_model=InterviewItem, status_code=status.HTTP_201_CREATED)
async def schedule_interview(
    request: Request,
    payload: InterviewScheduleRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_INT_MANAGE],
) -> InterviewItem:
    return await _workflow(request).schedule_interview(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        payload=payload,
    )


@router.patch("/interviews/{interview_id}", response_model=InterviewItem)
async def update_interview(
    request: Request,
    interview_id: UUID,
    payload: InterviewUpdateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_INT_MANAGE],
) -> InterviewItem:
    return await _workflow(request).update_interview(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        interview_id=interview_id,
        payload=payload,
    )


# ------------------------------------------------------------------
# Offers & Decisions
# ------------------------------------------------------------------


@router.get("/me/offers", response_model=OfferListResponse)
async def list_my_offers(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_SELF_VIEW],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OfferListResponse:
    return await _workflow(request).list_my_offers(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        limit=limit,
        offset=offset,
    )


@router.post("/me/offers/{offer_id}/respond", response_model=OfferItem)
async def respond_to_my_offer(
    request: Request,
    offer_id: UUID,
    payload: OfferStudentRespondRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_SELF_APPLY],
) -> OfferItem:
    return await _workflow(request).respond_to_my_offer(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        offer_id=offer_id,
        payload=payload,
    )


@router.get("/offers", response_model=OfferListResponse)
async def list_offers(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_APP_VIEW],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OfferListResponse:
    return await _workflow(request).list_offers(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )


@router.post("/offers", response_model=OfferItem, status_code=status.HTTP_201_CREATED)
async def create_offer(
    request: Request,
    payload: OfferCreateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_OFFER_MANAGE],
) -> OfferItem:
    return await _workflow(request).create_offer(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        payload=payload,
    )


@router.post("/offers/{offer_id}/withdraw", response_model=OfferItem)
async def withdraw_offer(
    request: Request,
    offer_id: UUID,
    payload: OfferWithdrawRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_OFFER_MANAGE],
) -> OfferItem:
    return await _workflow(request).withdraw_offer(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        offer_id=offer_id,
        payload=payload,
    )


# ------------------------------------------------------------------
# Verified Outcomes & Reporting
# ------------------------------------------------------------------


@router.get("/me/outcomes", response_model=OutcomeListResponse)
async def list_my_outcomes(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_SELF_VIEW],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OutcomeListResponse:
    return await _workflow(request).list_my_outcomes(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        limit=limit,
        offset=offset,
    )


@router.get("/outcomes", response_model=OutcomeListResponse)
async def list_outcomes(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_REPORT_VIEW],
    verification_status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OutcomeListResponse:
    return await _workflow(request).list_outcomes(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        verification_status=verification_status,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/outcomes/verify",
    response_model=OutcomeItem,
    status_code=status.HTTP_201_CREATED,
)
async def verify_outcome(
    request: Request,
    payload: OutcomeVerifyRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_OUTCOME_VERIFY],
) -> OutcomeItem:
    return await _workflow(request).verify_outcome(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        payload=payload,
    )


@router.patch("/outcomes/{outcome_id}", response_model=OutcomeItem)
async def correct_outcome(
    request: Request,
    outcome_id: UUID,
    payload: OutcomeCorrectRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_OUTCOME_VERIFY],
) -> OutcomeItem:
    return await _workflow(request).correct_outcome(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        outcome_id=outcome_id,
        payload=payload,
    )


@router.get("/reports/summary", response_model=PlacementSummaryResponse)
async def get_summary_report(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_REPORT_VIEW],
) -> PlacementSummaryResponse:
    return await _catalog(request).get_summary_report(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
    )


@router.get("/audit-events", response_model=PlacementAuditListResponse)
async def list_audit_events(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_AUDIT_VIEW],
    entity_type: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PlacementAuditListResponse:
    return await _catalog(request).list_audit_events(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        entity_type=entity_type,
        limit=limit,
        offset=offset,
    )
