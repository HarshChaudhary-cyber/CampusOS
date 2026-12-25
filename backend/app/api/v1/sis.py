from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status

from app.modules.access.dependencies import (
    AuthorizedTenantContext,
    require_institutional_permission,
)
from app.modules.auth.dependencies import get_db_manager_required
from app.modules.sis.schemas import (
    StudentAcademicAssociationListResponse,
    StudentAcademicUpdateRequest,
    StudentConvertRequest,
    StudentDetailItem,
    StudentListResponse,
    StudentStatus,
    StudentUpdateRequest,
)
from app.modules.sis.service import SisService

router = APIRouter(prefix="/sis", tags=["Student Information System"])

_DEP_STUDENT_VIEW = Depends(
    require_institutional_permission("sis.student.view", allow_subscope=True)
)
_DEP_STUDENT_CONVERT = Depends(
    require_institutional_permission("sis.student.convert", require_csrf=True, allow_subscope=True)
)
_DEP_STUDENT_MANAGE = Depends(
    require_institutional_permission("sis.student.manage", require_csrf=True, allow_subscope=True)
)
_DEP_ACADEMIC_VIEW = Depends(
    require_institutional_permission("sis.academic.view", allow_subscope=True)
)
_DEP_ACADEMIC_MANAGE = Depends(
    require_institutional_permission("sis.academic.manage", require_csrf=True, allow_subscope=True)
)


def _service(request: Request) -> SisService:
    return SisService(get_db_manager_required(request))


@router.get("/students", response_model=StudentListResponse, summary="List students")
async def list_students(
    request: Request,
    program_id: Annotated[UUID | None, Query()] = None,
    academic_year_id: Annotated[UUID | None, Query()] = None,
    status_filter: Annotated[StudentStatus | None, Query(alias="status")] = None,
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    authz: AuthorizedTenantContext = _DEP_STUDENT_VIEW,
) -> StudentListResponse:
    items, total = await _service(request).list_students(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        program_id=program_id,
        academic_year_id=academic_year_id,
        status_filter=status_filter,
        q=q,
        limit=limit,
        offset=offset,
    )
    return StudentListResponse(
        tenant_id=authz.tenant_ctx.tenant_id,
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/students/convert",
    response_model=StudentDetailItem,
    status_code=status.HTTP_201_CREATED,
    summary="Convert approved admission application into student record",
)
async def convert_approved_application(
    request: Request,
    payload: StudentConvertRequest,
    authz: AuthorizedTenantContext = _DEP_STUDENT_CONVERT,
) -> StudentDetailItem:
    return await _service(request).convert_approved_application(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payload=payload,
    )


@router.get(
    "/students/{student_id}",
    response_model=StudentDetailItem,
    summary="Get student profile",
)
async def get_student_profile(
    request: Request,
    student_id: UUID,
    authz: AuthorizedTenantContext = _DEP_STUDENT_VIEW,
) -> StudentDetailItem:
    return await _service(request).get_student(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        student_id=student_id,
    )


@router.patch(
    "/students/{student_id}",
    response_model=StudentDetailItem,
    summary="Update permitted student profile fields",
)
async def update_student_profile(
    request: Request,
    student_id: UUID,
    payload: StudentUpdateRequest,
    authz: AuthorizedTenantContext = _DEP_STUDENT_MANAGE,
) -> StudentDetailItem:
    return await _service(request).update_student(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        student_id=student_id,
        payload=payload,
    )


@router.get(
    "/students/{student_id}/academic",
    response_model=StudentAcademicAssociationListResponse,
    summary="View student academic associations",
)
async def get_student_academic_associations(
    request: Request,
    student_id: UUID,
    authz: AuthorizedTenantContext = _DEP_ACADEMIC_VIEW,
) -> StudentAcademicAssociationListResponse:
    items = await _service(request).get_student_academic_associations(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        student_id=student_id,
    )
    return StudentAcademicAssociationListResponse(
        tenant_id=authz.tenant_ctx.tenant_id,
        student_id=student_id,
        items=items,
    )


@router.patch(
    "/students/{student_id}/academic",
    response_model=StudentDetailItem,
    summary="Update student primary academic association",
)
async def update_student_academic_association(
    request: Request,
    student_id: UUID,
    payload: StudentAcademicUpdateRequest,
    authz: AuthorizedTenantContext = _DEP_ACADEMIC_MANAGE,
) -> StudentDetailItem:
    return await _service(request).update_student_academic_association(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        student_id=student_id,
        payload=payload,
    )
