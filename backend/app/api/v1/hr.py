from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status

from app.modules.access.dependencies import (
    AuthorizedTenantContext,
    require_institutional_permission,
)
from app.modules.auth.dependencies import get_db_manager_required
from app.modules.hr.schemas import (
    EligibleFacultyHrListResponse,
    EmployeeCreateRequest,
    EmployeeDepartmentTransferRequest,
    EmployeeDetailItem,
    EmployeeListResponse,
    EmployeeStatusTransitionRequest,
    EmployeeType,
    EmployeeUpdateRequest,
    EmploymentHistoryListResponse,
    EmploymentStatus,
    EmploymentType,
    FacultyListResponse,
    FacultyProfileCreateRequest,
    FacultyProfileItem,
    FacultyProfileUpdateRequest,
    FacultyStatus,
    HrAuditEventListResponse,
    HrReportSummaryResponse,
    HrSortField,
    LinkableUserListResponse,
    MyHrProfileResponse,
)
from app.modules.hr.service import HrService

router = APIRouter(prefix="/hr", tags=["hr"])

_DEP_EMP_VIEW = Depends(require_institutional_permission("hr.employee.view", allow_subscope=True))
_DEP_EMP_CREATE = Depends(
    require_institutional_permission("hr.employee.create", require_csrf=True, allow_subscope=True)
)
_DEP_EMP_MANAGE = Depends(
    require_institutional_permission("hr.employee.manage", require_csrf=True, allow_subscope=True)
)
_DEP_EMP_STATUS = Depends(
    require_institutional_permission(
        "hr.employee.status.manage", require_csrf=True, allow_subscope=True
    )
)
_DEP_HIST_VIEW = Depends(
    require_institutional_permission("hr.employee.history.view", allow_subscope=True)
)
_DEP_FAC_VIEW = Depends(require_institutional_permission("hr.faculty.view", allow_subscope=True))
_DEP_FAC_MANAGE = Depends(
    require_institutional_permission("hr.faculty.manage", require_csrf=True, allow_subscope=True)
)
_DEP_DEPT_ASSIGN = Depends(
    require_institutional_permission(
        "hr.department.assignment.manage", require_csrf=True, allow_subscope=True
    )
)
_DEP_REPORT_VIEW = Depends(require_institutional_permission("hr.report.view", allow_subscope=True))
_DEP_SELF_VIEW = Depends(require_institutional_permission("hr.self.view", allow_subscope=True))


def _service(request: Request) -> HrService:
    return HrService(get_db_manager_required(request))


# ---------------------------------------------------------------------------
# Employee Directory, Profiles, Lifecycle & History
# ---------------------------------------------------------------------------


@router.get("/employees", response_model=EmployeeListResponse)
async def list_employees(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_EMP_VIEW],
    q: str | None = Query(default=None, max_length=120),
    department_id: Annotated[UUID | None, Query()] = None,
    employee_type: EmployeeType | None = None,
    employment_status: EmploymentStatus | None = None,
    employment_type: EmploymentType | None = None,
    sort: HrSortField = "full_name_asc",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> EmployeeListResponse:
    items, total = await _service(request).list_employees(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        q=q,
        department_id=department_id,
        employee_type=employee_type,
        employment_status=employment_status,
        employment_type=employment_type,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return EmployeeListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post("/employees", response_model=EmployeeDetailItem, status_code=status.HTTP_201_CREATED)
async def create_employee(
    request: Request,
    payload: EmployeeCreateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_EMP_CREATE],
) -> EmployeeDetailItem:
    return await _service(request).create_employee(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payload=payload,
    )


@router.get("/employees/{employee_id}", response_model=EmployeeDetailItem)
async def get_employee(
    request: Request,
    employee_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_EMP_VIEW],
) -> EmployeeDetailItem:
    return await _service(request).get_employee(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        employee_id=employee_id,
    )


@router.patch("/employees/{employee_id}", response_model=EmployeeDetailItem)
async def update_employee(
    request: Request,
    employee_id: UUID,
    payload: EmployeeUpdateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_EMP_MANAGE],
) -> EmployeeDetailItem:
    return await _service(request).update_employee(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        employee_id=employee_id,
        payload=payload,
    )


@router.post("/employees/{employee_id}/status", response_model=EmployeeDetailItem)
async def transition_employee_status(
    request: Request,
    employee_id: UUID,
    payload: EmployeeStatusTransitionRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_EMP_STATUS],
) -> EmployeeDetailItem:
    return await _service(request).transition_employee_status(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        employee_id=employee_id,
        payload=payload,
    )


@router.post("/employees/{employee_id}/department-transfer", response_model=EmployeeDetailItem)
async def transfer_employee_department(
    request: Request,
    employee_id: UUID,
    payload: EmployeeDepartmentTransferRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_DEPT_ASSIGN],
) -> EmployeeDetailItem:
    return await _service(request).transfer_department(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        employee_id=employee_id,
        payload=payload,
    )


@router.get("/employees/{employee_id}/history", response_model=EmploymentHistoryListResponse)
async def list_employee_history(
    request: Request,
    employee_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_HIST_VIEW],
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> EmploymentHistoryListResponse:
    items, total = await _service(request).get_employee_history(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        employee_id=employee_id,
        limit=limit,
        offset=offset,
    )
    return EmploymentHistoryListResponse(items=items, total=total, limit=limit, offset=offset)


# ---------------------------------------------------------------------------
# Faculty Profiles & Eligibility
# ---------------------------------------------------------------------------


@router.get("/faculty", response_model=FacultyListResponse)
async def list_faculty_profiles(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_FAC_VIEW],
    q: str | None = Query(default=None, max_length=120),
    department_id: Annotated[UUID | None, Query()] = None,
    faculty_status: FacultyStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> FacultyListResponse:
    items, total = await _service(request).list_faculty(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        q=q,
        department_id=department_id,
        faculty_status=faculty_status,
        limit=limit,
        offset=offset,
    )
    return FacultyListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post("/faculty", response_model=FacultyProfileItem, status_code=status.HTTP_201_CREATED)
async def create_faculty_profile(
    request: Request,
    payload: FacultyProfileCreateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_FAC_MANAGE],
) -> FacultyProfileItem:
    return await _service(request).create_faculty_profile(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payload=payload,
    )


@router.patch("/faculty/{profile_id}", response_model=FacultyProfileItem)
async def update_faculty_profile(
    request: Request,
    profile_id: UUID,
    payload: FacultyProfileUpdateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_FAC_MANAGE],
) -> FacultyProfileItem:
    return await _service(request).update_faculty_profile(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        profile_id=profile_id,
        payload=payload,
    )


@router.get("/eligibility/faculty", response_model=EligibleFacultyHrListResponse)
async def list_hr_eligible_faculty(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_FAC_VIEW],
    department_id: Annotated[UUID | None, Query()] = None,
) -> EligibleFacultyHrListResponse:
    items = await _service(request).list_eligible_faculty(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        department_id=department_id,
    )
    return EligibleFacultyHrListResponse(items=items, total=len(items))


@router.get("/linkable-users", response_model=LinkableUserListResponse)
async def list_linkable_users(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_EMP_VIEW],
    q: str | None = Query(default=None, max_length=120),
) -> LinkableUserListResponse:
    # Restricted to callers who can view employee directory (HR / Admin / Dept Head)
    _ = authz.identity
    items = await _service(request).list_linkable_users(tenant_ctx=authz.tenant_ctx, q=q)
    return LinkableUserListResponse(items=items, total=len(items))


# ---------------------------------------------------------------------------
# Summary Reporting, Audit Log & Self Profile
# ---------------------------------------------------------------------------


@router.get("/reports/summary", response_model=HrReportSummaryResponse)
async def get_hr_summary_report(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_REPORT_VIEW],
) -> HrReportSummaryResponse:
    return await _service(request).get_summary_report(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
    )


@router.get("/audit-events", response_model=HrAuditEventListResponse)
async def list_hr_audit_events(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_HIST_VIEW],
    entity_type: str | None = Query(default=None),
    limit: Annotated[int, Query(ge=1, le=200)] = 80,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> HrAuditEventListResponse:
    items, total = await _service(request).list_audit_events(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        entity_type=entity_type,
        limit=limit,
        offset=offset,
    )
    return HrAuditEventListResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/my/profile", response_model=MyHrProfileResponse)
async def get_my_hr_profile(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_SELF_VIEW],
) -> MyHrProfileResponse:
    return await _service(request).get_my_hr_profile(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
    )
