from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status

from app.modules.academics.schemas import (
    AcademicLifecycleStatusRequest,
    AcademicTermCreateRequest,
    AcademicTermItem,
    AcademicTermListResponse,
    AcademicTermUpdateRequest,
    AcademicYearCreateRequest,
    AcademicYearItem,
    AcademicYearListResponse,
    AcademicYearUpdateRequest,
    CourseCreateRequest,
    CourseItem,
    CourseListResponse,
    CourseUpdateRequest,
    CurriculumCreateRequest,
    CurriculumEntryItem,
    CurriculumListResponse,
    CurriculumUpdateRequest,
    ProgramCreateRequest,
    ProgramItem,
    ProgramListResponse,
    ProgramUpdateRequest,
)
from app.modules.academics.service import AcademicFoundationService
from app.modules.access.dependencies import (
    AuthorizedTenantContext,
    require_institutional_permission,
)
from app.modules.auth.dependencies import get_db_manager_required
from app.modules.auth.schemas import AuthStatusMessage

router = APIRouter(prefix="/academics", tags=["Institutional Academic Foundation"])

_DEP_ACAD_STRUCT_VIEW = Depends(
    require_institutional_permission("academic.structure.view", allow_subscope=True)
)
_DEP_YEAR_MANAGE = Depends(
    require_institutional_permission("academic.year.manage", require_csrf=True)
)
_DEP_TERM_MANAGE = Depends(
    require_institutional_permission("academic.term.manage", require_csrf=True)
)
_DEP_PROG_VIEW = Depends(
    require_institutional_permission("academic.program.view", allow_subscope=True)
)
_DEP_PROG_MANAGE = Depends(
    require_institutional_permission(
        "academic.program.manage", require_csrf=True, allow_subscope=True
    )
)
_DEP_COURSE_VIEW = Depends(
    require_institutional_permission("academic.course.view", allow_subscope=True)
)
_DEP_COURSE_MANAGE = Depends(
    require_institutional_permission(
        "academic.course.manage", require_csrf=True, allow_subscope=True
    )
)
_DEP_CURRICULUM_VIEW = Depends(
    require_institutional_permission("academic.curriculum.view", allow_subscope=True)
)
_DEP_CURRICULUM_MANAGE = Depends(
    require_institutional_permission(
        "academic.curriculum.manage", require_csrf=True, allow_subscope=True
    )
)


def _service(request: Request) -> AcademicFoundationService:
    return AcademicFoundationService(get_db_manager_required(request))


# ---------------------------------------------------------------------------
# Academic Years
# ---------------------------------------------------------------------------


@router.get("/years", response_model=AcademicYearListResponse, summary="List academic years")
async def list_academic_years(
    request: Request,
    status_filter: str | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    authz: AuthorizedTenantContext = _DEP_ACAD_STRUCT_VIEW,
) -> AcademicYearListResponse:
    items, total = await _service(request).list_academic_years(
        tenant_ctx=authz.tenant_ctx,
        status_filter=status_filter,
        q=q,
        limit=limit,
        offset=offset,
    )
    return AcademicYearListResponse(
        tenant_id=authz.tenant_ctx.tenant_id,
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/years",
    response_model=AcademicYearItem,
    status_code=status.HTTP_201_CREATED,
    summary="Create an academic year",
)
async def create_academic_year(
    payload: AcademicYearCreateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_YEAR_MANAGE,
) -> AcademicYearItem:
    return await _service(request).create_academic_year(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payload=payload,
    )


@router.patch(
    "/years/{year_id}",
    response_model=AcademicYearItem,
    summary="Update an academic year",
)
async def update_academic_year(
    year_id: UUID,
    payload: AcademicYearUpdateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_YEAR_MANAGE,
) -> AcademicYearItem:
    return await _service(request).update_academic_year(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        year_id=year_id,
        payload=payload,
    )


@router.post(
    "/years/{year_id}/status",
    response_model=AcademicYearItem,
    summary="Transition academic year lifecycle status (draft/active/completed/archived)",
)
async def transition_academic_year_status(
    year_id: UUID,
    payload: AcademicLifecycleStatusRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_YEAR_MANAGE,
) -> AcademicYearItem:
    return await _service(request).transition_academic_year_status(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        year_id=year_id,
        payload=payload,
    )


# ---------------------------------------------------------------------------
# Academic Terms
# ---------------------------------------------------------------------------


@router.get("/terms", response_model=AcademicTermListResponse, summary="List academic terms")
async def list_academic_terms(
    request: Request,
    academic_year_id: Annotated[UUID | None, Query()] = None,
    status_filter: str | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    authz: AuthorizedTenantContext = _DEP_ACAD_STRUCT_VIEW,
) -> AcademicTermListResponse:
    items, total = await _service(request).list_academic_terms(
        tenant_ctx=authz.tenant_ctx,
        academic_year_id=academic_year_id,
        status_filter=status_filter,
        q=q,
        limit=limit,
        offset=offset,
    )
    return AcademicTermListResponse(
        tenant_id=authz.tenant_ctx.tenant_id,
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/terms",
    response_model=AcademicTermItem,
    status_code=status.HTTP_201_CREATED,
    summary="Create an academic term inside an academic year",
)
async def create_academic_term(
    payload: AcademicTermCreateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_TERM_MANAGE,
) -> AcademicTermItem:
    return await _service(request).create_academic_term(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payload=payload,
    )


@router.patch(
    "/terms/{term_id}",
    response_model=AcademicTermItem,
    summary="Update an academic term",
)
async def update_academic_term(
    term_id: UUID,
    payload: AcademicTermUpdateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_TERM_MANAGE,
) -> AcademicTermItem:
    return await _service(request).update_academic_term(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        term_id=term_id,
        payload=payload,
    )


@router.post(
    "/terms/{term_id}/status",
    response_model=AcademicTermItem,
    summary="Transition academic term lifecycle status",
)
async def transition_academic_term_status(
    term_id: UUID,
    payload: AcademicLifecycleStatusRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_TERM_MANAGE,
) -> AcademicTermItem:
    return await _service(request).transition_academic_term_status(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        term_id=term_id,
        payload=payload,
    )


# ---------------------------------------------------------------------------
# Programs
# ---------------------------------------------------------------------------


@router.get("/programs", response_model=ProgramListResponse, summary="List academic programs")
async def list_programs(
    request: Request,
    department_id: Annotated[UUID | None, Query()] = None,
    degree_type: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    authz: AuthorizedTenantContext = _DEP_PROG_VIEW,
) -> ProgramListResponse:
    items, total = await _service(request).list_programs(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        department_id=department_id,
        degree_type=degree_type,
        status_filter=status_filter,
        q=q,
        limit=limit,
        offset=offset,
    )
    return ProgramListResponse(
        tenant_id=authz.tenant_ctx.tenant_id,
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/programs",
    response_model=ProgramItem,
    status_code=status.HTTP_201_CREATED,
    summary="Create an academic program inside an authorized department",
)
async def create_program(
    payload: ProgramCreateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_PROG_MANAGE,
) -> ProgramItem:
    return await _service(request).create_program(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payload=payload,
    )


@router.patch(
    "/programs/{program_id}",
    response_model=ProgramItem,
    summary="Update or archive an academic program within authorized scope",
)
async def update_program(
    program_id: UUID,
    payload: ProgramUpdateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_PROG_MANAGE,
) -> ProgramItem:
    return await _service(request).update_program(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        program_id=program_id,
        payload=payload,
    )


@router.post(
    "/programs/{program_id}/archive",
    response_model=ProgramItem,
    summary="Archive an academic program without destructive deletion",
)
async def archive_program(
    program_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_PROG_MANAGE,
) -> ProgramItem:
    return await _service(request).update_program(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        program_id=program_id,
        payload=ProgramUpdateRequest(status="archived"),
    )


# ---------------------------------------------------------------------------
# Course Catalog
# ---------------------------------------------------------------------------


@router.get("/courses", response_model=CourseListResponse, summary="List course catalog items")
async def list_courses(
    request: Request,
    department_id: Annotated[UUID | None, Query()] = None,
    course_type: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    authz: AuthorizedTenantContext = _DEP_COURSE_VIEW,
) -> CourseListResponse:
    items, total = await _service(request).list_courses(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        department_id=department_id,
        course_type=course_type,
        status_filter=status_filter,
        q=q,
        limit=limit,
        offset=offset,
    )
    return CourseListResponse(
        tenant_id=authz.tenant_ctx.tenant_id,
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/courses",
    response_model=CourseItem,
    status_code=status.HTTP_201_CREATED,
    summary="Create a course catalog item inside an authorized department",
)
async def create_course(
    payload: CourseCreateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_COURSE_MANAGE,
) -> CourseItem:
    return await _service(request).create_course(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payload=payload,
    )


@router.patch(
    "/courses/{course_id}",
    response_model=CourseItem,
    summary="Update or archive a course catalog item within authorized scope",
)
async def update_course(
    course_id: UUID,
    payload: CourseUpdateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_COURSE_MANAGE,
) -> CourseItem:
    return await _service(request).update_course(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        course_id=course_id,
        payload=payload,
    )


@router.post(
    "/courses/{course_id}/archive",
    response_model=CourseItem,
    summary="Archive a course catalog item without deleting historical records",
)
async def archive_course(
    course_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_COURSE_MANAGE,
) -> CourseItem:
    return await _service(request).update_course(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        course_id=course_id,
        payload=CourseUpdateRequest(status="archived"),
    )


# ---------------------------------------------------------------------------
# Program Curricula
# ---------------------------------------------------------------------------


@router.get("/curricula", response_model=CurriculumListResponse, summary="List program curricula")
async def list_curricula(
    request: Request,
    program_id: Annotated[UUID | None, Query()] = None,
    curriculum_version: int | None = Query(default=None, ge=1),
    semester_number: int | None = Query(default=None, ge=1, le=16),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    authz: AuthorizedTenantContext = _DEP_CURRICULUM_VIEW,
) -> CurriculumListResponse:
    items, total = await _service(request).list_curricula(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        program_id=program_id,
        curriculum_version=curriculum_version,
        semester_number=semester_number,
        limit=limit,
        offset=offset,
    )
    return CurriculumListResponse(
        tenant_id=authz.tenant_ctx.tenant_id,
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/curricula",
    response_model=CurriculumEntryItem,
    status_code=status.HTTP_201_CREATED,
    summary="Assign a course to a program curriculum semester slot",
)
async def create_curriculum_entry(
    payload: CurriculumCreateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_CURRICULUM_MANAGE,
) -> CurriculumEntryItem:
    return await _service(request).create_curriculum_entry(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payload=payload,
    )


@router.patch(
    "/curricula/{entry_id}",
    response_model=CurriculumEntryItem,
    summary="Update a program curriculum entry",
)
async def update_curriculum_entry(
    entry_id: UUID,
    payload: CurriculumUpdateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_CURRICULUM_MANAGE,
) -> CurriculumEntryItem:
    return await _service(request).update_curriculum_entry(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        entry_id=entry_id,
        payload=payload,
    )


@router.delete(
    "/curricula/{entry_id}",
    response_model=AuthStatusMessage,
    summary="Remove a curriculum entry within authorized scope",
)
async def delete_curriculum_entry(
    entry_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_CURRICULUM_MANAGE,
) -> AuthStatusMessage:
    await _service(request).delete_curriculum_entry(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        entry_id=entry_id,
    )
    return AuthStatusMessage(status="curriculum_removed", detail="Curriculum entry removed.")
