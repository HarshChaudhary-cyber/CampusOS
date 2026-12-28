"""API router for Student Services & Support Management (`/api/v1/student-services`)."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status

from app.database.session import DatabaseManager
from app.modules.access.dependencies import (
    AuthorizedTenantContext,
    require_any_institutional_permission,
    require_institutional_permission,
)
from app.modules.student_services.schemas import (
    AssigneeCandidateItem,
    CategoryCreateRequest,
    CategoryItem,
    CategoryListResponse,
    CategoryUpdateRequest,
    DepartmentOptionItem,
    RequestAssignRequest,
    RequestPriority,
    RequestStatus,
    RequestTransitionRequest,
    ServiceAuditEventListResponse,
    ServiceRequestDetailResponse,
    ServiceRequestFilterParams,
    ServiceRequestItem,
    ServiceRequestListResponse,
    StaffMessageCreateRequest,
    StudentMessageCreateRequest,
    StudentReopenRequest,
    StudentRequestCreateRequest,
    StudentServicesSummaryResponse,
    StudentWithdrawRequest,
)
from app.modules.student_services.service import StudentServicesService

router = APIRouter(prefix="/student-services", tags=["student-services"])


def _get_service(request: Request) -> StudentServicesService:
    db_manager: DatabaseManager = request.app.state.db_manager
    return StudentServicesService(db_manager)


_DEP_CAT_VIEW = Depends(
    require_institutional_permission("student_service.category.view", allow_subscope=True)
)
_DEP_CAT_MANAGE = Depends(
    require_institutional_permission(
        "student_service.category.manage", require_csrf=True, allow_subscope=True
    )
)
_DEP_SELF_VIEW = Depends(
    require_institutional_permission("student_service.self.view", allow_subscope=True)
)
_DEP_SELF_CREATE = Depends(
    require_institutional_permission(
        "student_service.self.create", require_csrf=True, allow_subscope=True
    )
)
_DEP_SELF_UPDATE = Depends(
    require_institutional_permission(
        "student_service.self.update", require_csrf=True, allow_subscope=True
    )
)
_DEP_REQ_VIEW = Depends(
    require_institutional_permission("student_service.request.view", allow_subscope=True)
)
_DEP_REQ_ASSIGN = Depends(
    require_institutional_permission(
        "student_service.request.assign", require_csrf=True, allow_subscope=True
    )
)
_DEP_REQ_ASSIGN_VIEW = Depends(
    require_institutional_permission("student_service.request.assign", allow_subscope=True)
)
_DEP_REQ_MANAGE = Depends(
    require_institutional_permission(
        "student_service.request.manage", require_csrf=True, allow_subscope=True
    )
)
_DEP_STAFF_MESSAGE = Depends(
    require_any_institutional_permission(
        "student_service.request.respond",
        "student_service.request.internal_note",
        require_csrf=True,
        allow_subscope=True,
    )
)
_DEP_REPORT_VIEW = Depends(
    require_institutional_permission("student_service.report.view", allow_subscope=True)
)
_DEP_AUDIT_VIEW = Depends(require_institutional_permission("audit.view", allow_subscope=True))


@router.get("/departments", response_model=list[DepartmentOptionItem])
async def list_service_departments(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_CAT_VIEW],
) -> list[DepartmentOptionItem]:
    return await _get_service(request).list_departments(
        tenant_context=auth.tenant_ctx, identity=auth.identity
    )


@router.get("/categories", response_model=CategoryListResponse)
async def list_service_categories(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_CAT_VIEW],
    include_inactive: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CategoryListResponse:
    return await _get_service(request).list_categories(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        include_inactive=include_inactive,
        limit=limit,
        offset=offset,
    )


@router.post("/categories", response_model=CategoryItem, status_code=status.HTTP_201_CREATED)
async def create_service_category(
    request: Request,
    payload: CategoryCreateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_CAT_MANAGE],
) -> CategoryItem:
    return await _get_service(request).create_category(
        tenant_context=auth.tenant_ctx, identity=auth.identity, payload=payload
    )


@router.patch("/categories/{category_id}", response_model=CategoryItem)
async def update_service_category(
    request: Request,
    category_id: UUID,
    payload: CategoryUpdateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_CAT_MANAGE],
) -> CategoryItem:
    return await _get_service(request).update_category(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        category_id=category_id,
        payload=payload,
    )


# ------------------------------------------------------------------
# Student Self-Service Endpoints
# ------------------------------------------------------------------


@router.get("/me/requests", response_model=ServiceRequestListResponse)
async def list_my_service_requests(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_SELF_VIEW],
    status_filter: Annotated[RequestStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ServiceRequestListResponse:
    return await _get_service(request).list_my_requests(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )


@router.post("/me/requests", response_model=ServiceRequestItem, status_code=status.HTTP_201_CREATED)
async def create_my_service_request(
    request: Request,
    payload: StudentRequestCreateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_SELF_CREATE],
) -> ServiceRequestItem:
    return await _get_service(request).create_my_request(
        tenant_context=auth.tenant_ctx, identity=auth.identity, payload=payload
    )


@router.get("/me/requests/{request_id}", response_model=ServiceRequestDetailResponse)
async def get_my_service_request_detail(
    request: Request,
    request_id: UUID,
    auth: Annotated[AuthorizedTenantContext, _DEP_SELF_VIEW],
) -> ServiceRequestDetailResponse:
    return await _get_service(request).get_my_request_detail(
        tenant_context=auth.tenant_ctx, identity=auth.identity, request_id=request_id
    )


@router.post(
    "/me/requests/{request_id}/messages",
    response_model=ServiceRequestDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_my_service_message(
    request: Request,
    request_id: UUID,
    payload: StudentMessageCreateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_SELF_UPDATE],
) -> ServiceRequestDetailResponse:
    return await _get_service(request).post_my_message(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        request_id=request_id,
        payload=payload,
    )


@router.post("/me/requests/{request_id}/withdraw", response_model=ServiceRequestItem)
async def withdraw_my_service_request(
    request: Request,
    request_id: UUID,
    payload: StudentWithdrawRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_SELF_UPDATE],
) -> ServiceRequestItem:
    return await _get_service(request).withdraw_my_request(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        request_id=request_id,
        payload=payload,
    )


@router.post("/me/requests/{request_id}/reopen", response_model=ServiceRequestItem)
async def reopen_my_service_request(
    request: Request,
    request_id: UUID,
    payload: StudentReopenRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_SELF_UPDATE],
) -> ServiceRequestItem:
    return await _get_service(request).reopen_my_request(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        request_id=request_id,
        payload=payload,
    )


# ------------------------------------------------------------------
# Staff Operations, Assignment & Reporting Endpoints
# ------------------------------------------------------------------


@router.get("/assignees", response_model=list[AssigneeCandidateItem])
async def list_service_assignees(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_REQ_ASSIGN_VIEW],
    department_id: Annotated[UUID | None, Query()] = None,
) -> list[AssigneeCandidateItem]:
    return await _get_service(request).list_assignees(
        tenant_context=auth.tenant_ctx, identity=auth.identity, department_id=department_id
    )


@router.get("/requests", response_model=ServiceRequestListResponse)
async def list_service_requests(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_REQ_VIEW],
    status_filter: Annotated[RequestStatus | None, Query(alias="status")] = None,
    category_id: Annotated[UUID | None, Query()] = None,
    priority: Annotated[RequestPriority | None, Query()] = None,
    assigned_to_user_id: Annotated[UUID | None, Query()] = None,
    unassigned_only: Annotated[bool, Query()] = False,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ServiceRequestListResponse:
    return await _get_service(request).list_requests(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        filters=ServiceRequestFilterParams(
            status=status_filter,
            category_id=category_id,
            priority=priority,
            assigned_to_user_id=assigned_to_user_id,
            unassigned_only=unassigned_only,
            date_from=date_from,
            date_to=date_to,
            search=search,
        ),
        limit=limit,
        offset=offset,
    )


@router.get("/requests/{request_id}", response_model=ServiceRequestDetailResponse)
async def get_service_request_detail(
    request: Request,
    request_id: UUID,
    auth: Annotated[AuthorizedTenantContext, _DEP_REQ_VIEW],
) -> ServiceRequestDetailResponse:
    return await _get_service(request).get_request_detail(
        tenant_context=auth.tenant_ctx, identity=auth.identity, request_id=request_id
    )


@router.post("/requests/{request_id}/assign", response_model=ServiceRequestItem)
async def assign_service_request(
    request: Request,
    request_id: UUID,
    payload: RequestAssignRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_REQ_ASSIGN],
) -> ServiceRequestItem:
    return await _get_service(request).assign_request(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        request_id=request_id,
        payload=payload,
    )


@router.post("/requests/{request_id}/transition", response_model=ServiceRequestItem)
async def transition_service_request(
    request: Request,
    request_id: UUID,
    payload: RequestTransitionRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_REQ_MANAGE],
) -> ServiceRequestItem:
    return await _get_service(request).transition_request(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        request_id=request_id,
        payload=payload,
    )


@router.post(
    "/requests/{request_id}/messages",
    response_model=ServiceRequestDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_staff_service_message(
    request: Request,
    request_id: UUID,
    payload: StaffMessageCreateRequest,
    auth: Annotated[AuthorizedTenantContext, _DEP_STAFF_MESSAGE],
) -> ServiceRequestDetailResponse:
    return await _get_service(request).post_staff_message(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        request_id=request_id,
        payload=payload,
    )


@router.get("/reports/summary", response_model=StudentServicesSummaryResponse)
async def get_student_services_summary(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_REPORT_VIEW],
) -> StudentServicesSummaryResponse:
    return await _get_service(request).get_summary_report(
        tenant_context=auth.tenant_ctx, identity=auth.identity
    )


@router.get("/audit-events", response_model=ServiceAuditEventListResponse)
async def list_student_service_audit_events(
    request: Request,
    auth: Annotated[AuthorizedTenantContext, _DEP_REPORT_VIEW],
    _audit_guard: Annotated[AuthorizedTenantContext, _DEP_AUDIT_VIEW],
    entity_id: Annotated[UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 40,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ServiceAuditEventListResponse:
    return await _get_service(request).list_audit_events(
        tenant_context=auth.tenant_ctx,
        identity=auth.identity,
        entity_id=entity_id,
        limit=limit,
        offset=offset,
    )
