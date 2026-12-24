from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status

from app.modules.access.dependencies import (
    AuthorizedTenantContext,
    require_institutional_permission,
)
from app.modules.admissions.schemas import (
    AdmissionCycleCreateRequest,
    AdmissionCycleDetailItem,
    AdmissionCycleListResponse,
    AdmissionCycleStatusRequest,
    AdmissionCycleUpdateRequest,
    ApplicantCreateRequest,
    ApplicantDetailItem,
    ApplicantListResponse,
    ApplicantUpdateRequest,
    ApplicationCreateRequest,
    ApplicationDecisionRequest,
    ApplicationDetailItem,
    ApplicationListResponse,
    ApplicationReviewRequest,
    ApplicationUpdateDraftRequest,
    ApplicationWithdrawRequest,
)
from app.modules.admissions.service import AdmissionsService
from app.modules.auth.dependencies import get_db_manager_required

router = APIRouter(prefix="/admissions", tags=["Admissions"])

_DEP_CYCLE_VIEW = Depends(
    require_institutional_permission("admissions.cycle.view", allow_subscope=True)
)
_DEP_CYCLE_MANAGE = Depends(
    require_institutional_permission("admissions.cycle.manage", require_csrf=True)
)
_DEP_APPLICANT_VIEW = Depends(require_institutional_permission("admissions.applicant.view"))
_DEP_APPLICANT_MANAGE = Depends(
    require_institutional_permission("admissions.applicant.manage", require_csrf=True)
)
_DEP_APP_VIEW = Depends(
    require_institutional_permission("admissions.application.view", allow_subscope=True)
)
_DEP_APP_CREATE = Depends(
    require_institutional_permission(
        "admissions.application.create", require_csrf=True, allow_subscope=True
    )
)
_DEP_APP_REVIEW = Depends(
    require_institutional_permission(
        "admissions.application.review", require_csrf=True, allow_subscope=True
    )
)
_DEP_APP_DECIDE = Depends(
    require_institutional_permission(
        "admissions.application.decide", require_csrf=True, allow_subscope=True
    )
)


def _service(request: Request) -> AdmissionsService:
    return AdmissionsService(get_db_manager_required(request))


# ---------------------------------------------------------------------------
# Admission Cycles
# ---------------------------------------------------------------------------


@router.get("/cycles", response_model=AdmissionCycleListResponse, summary="List admission cycles")
async def list_admission_cycles(
    request: Request,
    status_filter: str | None = Query(default=None, alias="status"),
    academic_year_id: Annotated[UUID | None, Query()] = None,
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    authz: AuthorizedTenantContext = _DEP_CYCLE_VIEW,
) -> AdmissionCycleListResponse:
    items, total = await _service(request).list_cycles(
        tenant_ctx=authz.tenant_ctx,
        status_filter=status_filter,
        academic_year_id=academic_year_id,
        q=q,
        limit=limit,
        offset=offset,
    )
    return AdmissionCycleListResponse(
        tenant_id=authz.tenant_ctx.tenant_id,
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/cycles",
    response_model=AdmissionCycleDetailItem,
    status_code=status.HTTP_201_CREATED,
    summary="Create an admission cycle in draft status",
)
async def create_admission_cycle(
    payload: AdmissionCycleCreateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_CYCLE_MANAGE,
) -> AdmissionCycleDetailItem:
    return await _service(request).create_cycle(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payload=payload,
    )


@router.get(
    "/cycles/{cycle_id}",
    response_model=AdmissionCycleDetailItem,
    summary="Get admission cycle details including form schema and supported programs",
)
async def get_admission_cycle(
    cycle_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_CYCLE_VIEW,
) -> AdmissionCycleDetailItem:
    return await _service(request).get_cycle(
        tenant_ctx=authz.tenant_ctx,
        cycle_id=cycle_id,
    )


@router.patch(
    "/cycles/{cycle_id}",
    response_model=AdmissionCycleDetailItem,
    summary="Update a mutable admission cycle",
)
async def update_admission_cycle(
    cycle_id: UUID,
    payload: AdmissionCycleUpdateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_CYCLE_MANAGE,
) -> AdmissionCycleDetailItem:
    return await _service(request).update_cycle(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        cycle_id=cycle_id,
        payload=payload,
    )


@router.post(
    "/cycles/{cycle_id}/status",
    response_model=AdmissionCycleDetailItem,
    summary="Transition admission cycle status (draft/scheduled/open/closed/archived)",
)
async def transition_admission_cycle_status(
    cycle_id: UUID,
    payload: AdmissionCycleStatusRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_CYCLE_MANAGE,
) -> AdmissionCycleDetailItem:
    return await _service(request).transition_cycle_status(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        cycle_id=cycle_id,
        payload=payload,
    )


# ---------------------------------------------------------------------------
# Applicants
# ---------------------------------------------------------------------------


@router.get(
    "/applicants",
    response_model=ApplicantListResponse,
    summary="List applicants (sensitive fields omitted from list projection)",
)
async def list_applicants(
    request: Request,
    status_filter: str | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    authz: AuthorizedTenantContext = _DEP_APPLICANT_VIEW,
) -> ApplicantListResponse:
    items, total = await _service(request).list_applicants(
        tenant_ctx=authz.tenant_ctx,
        status_filter=status_filter,
        q=q,
        limit=limit,
        offset=offset,
    )
    return ApplicantListResponse(
        tenant_id=authz.tenant_ctx.tenant_id,
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/applicants",
    response_model=ApplicantDetailItem,
    status_code=status.HTTP_201_CREATED,
    summary="Create a tenant-scoped applicant record",
)
async def create_applicant(
    payload: ApplicantCreateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_APPLICANT_MANAGE,
) -> ApplicantDetailItem:
    return await _service(request).create_applicant(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payload=payload,
    )


@router.get(
    "/applicants/{applicant_id}",
    response_model=ApplicantDetailItem,
    summary="Get full applicant details",
)
async def get_applicant(
    applicant_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_APPLICANT_VIEW,
) -> ApplicantDetailItem:
    return await _service(request).get_applicant(
        tenant_ctx=authz.tenant_ctx,
        applicant_id=applicant_id,
    )


@router.patch(
    "/applicants/{applicant_id}",
    response_model=ApplicantDetailItem,
    summary="Update an applicant record",
)
async def update_applicant(
    applicant_id: UUID,
    payload: ApplicantUpdateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_APPLICANT_MANAGE,
) -> ApplicantDetailItem:
    return await _service(request).update_applicant(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        applicant_id=applicant_id,
        payload=payload,
    )


# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------


@router.get(
    "/applications",
    response_model=ApplicationListResponse,
    summary="List applications within authorized tenant/department scope",
)
async def list_applications(
    request: Request,
    cycle_id: Annotated[UUID | None, Query()] = None,
    program_id: Annotated[UUID | None, Query()] = None,
    applicant_id: Annotated[UUID | None, Query()] = None,
    status_filter: str | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    authz: AuthorizedTenantContext = _DEP_APP_VIEW,
) -> ApplicationListResponse:
    items, total = await _service(request).list_applications(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        cycle_id=cycle_id,
        program_id=program_id,
        applicant_id=applicant_id,
        status_filter=status_filter,
        q=q,
        limit=limit,
        offset=offset,
    )
    return ApplicationListResponse(
        tenant_id=authz.tenant_ctx.tenant_id,
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/applications",
    response_model=ApplicationDetailItem,
    status_code=status.HTTP_201_CREATED,
    summary="Create a draft application for an open admission cycle",
)
async def create_application(
    payload: ApplicationCreateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_APP_CREATE,
) -> ApplicationDetailItem:
    return await _service(request).create_application(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payload=payload,
    )


@router.get(
    "/applications/{application_id}",
    response_model=ApplicationDetailItem,
    summary="Get application details and status transition history",
)
async def get_application(
    application_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_APP_VIEW,
) -> ApplicationDetailItem:
    return await _service(request).get_application(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        application_id=application_id,
    )


@router.patch(
    "/applications/{application_id}",
    response_model=ApplicationDetailItem,
    summary="Update submitted_data on a draft application",
)
async def update_application_draft(
    application_id: UUID,
    payload: ApplicationUpdateDraftRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_APP_CREATE,
) -> ApplicationDetailItem:
    return await _service(request).update_application_draft(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        application_id=application_id,
        payload=payload,
    )


@router.post(
    "/applications/{application_id}/submit",
    response_model=ApplicationDetailItem,
    summary="Submit a draft application for review",
)
async def submit_application(
    application_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_APP_CREATE,
) -> ApplicationDetailItem:
    return await _service(request).submit_application(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        application_id=application_id,
    )


@router.post(
    "/applications/{application_id}/review",
    response_model=ApplicationDetailItem,
    summary="Move a submitted application into under_review",
)
async def review_application(
    application_id: UUID,
    payload: ApplicationReviewRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_APP_REVIEW,
) -> ApplicationDetailItem:
    return await _service(request).review_application(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        application_id=application_id,
        payload=payload,
    )


@router.post(
    "/applications/{application_id}/decision",
    response_model=ApplicationDetailItem,
    summary="Approve or reject an application under review (enforces maker-checker on approval)",
)
async def decide_application(
    application_id: UUID,
    payload: ApplicationDecisionRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_APP_DECIDE,
) -> ApplicationDetailItem:
    return await _service(request).decide_application(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        application_id=application_id,
        payload=payload,
    )


@router.post(
    "/applications/{application_id}/withdraw",
    response_model=ApplicationDetailItem,
    summary="Withdraw an application (allowed from draft/submitted/under_review/approved)",
)
async def withdraw_application(
    application_id: UUID,
    payload: ApplicationWithdrawRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_APP_CREATE,
) -> ApplicationDetailItem:
    return await _service(request).withdraw_application(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        application_id=application_id,
        payload=payload,
    )
