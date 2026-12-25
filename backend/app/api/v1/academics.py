from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status

from app.api.v1.academics_timetables import router as timetables_router
from app.modules.academics.offerings_service import AcademicOfferingsService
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
    CourseOfferingCreateRequest,
    CourseOfferingItem,
    CourseOfferingLifecycleRequest,
    CourseOfferingListResponse,
    CourseOfferingUpdateRequest,
    CourseRegistrationCreateRequest,
    CourseRegistrationDropRequest,
    CourseRegistrationItem,
    CourseRegistrationListResponse,
    CourseSectionCreateRequest,
    CourseSectionItem,
    CourseSectionListResponse,
    CourseSectionUpdateRequest,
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
router.include_router(timetables_router)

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
_DEP_OFFERING_VIEW = Depends(
    require_institutional_permission("academic.offering.view", allow_subscope=True)
)
_DEP_OFFERING_MANAGE = Depends(
    require_institutional_permission(
        "academic.offering.manage", require_csrf=True, allow_subscope=True
    )
)
_DEP_SECTION_VIEW = Depends(
    require_institutional_permission("academic.section.view", allow_subscope=True)
)
_DEP_SECTION_MANAGE = Depends(
    require_institutional_permission(
        "academic.section.manage", require_csrf=True, allow_subscope=True
    )
)
_DEP_REGISTRATION_VIEW = Depends(
    require_institutional_permission("academic.registration.view", allow_subscope=True)
)
_DEP_REGISTRATION_MANAGE = Depends(
    require_institutional_permission(
        "academic.registration.manage", require_csrf=True, allow_subscope=True
    )
)
_DEP_REGISTRATION_DROP = Depends(
    require_institutional_permission(
        "academic.registration.drop", require_csrf=True, allow_subscope=True
    )
)


def _service(request: Request) -> AcademicFoundationService:
    return AcademicFoundationService(get_db_manager_required(request))


def _offerings_service(request: Request) -> AcademicOfferingsService:
    return AcademicOfferingsService(get_db_manager_required(request))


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


# ---------------------------------------------------------------------------
# Course Offerings
# ---------------------------------------------------------------------------


@router.get(
    "/offerings",
    response_model=CourseOfferingListResponse,
    summary="List course offerings",
)
async def list_offerings(
    request: Request,
    academic_term_id: Annotated[UUID | None, Query()] = None,
    program_id: Annotated[UUID | None, Query()] = None,
    department_id: Annotated[UUID | None, Query()] = None,
    status_filter: str | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    authz: AuthorizedTenantContext = _DEP_OFFERING_VIEW,
) -> CourseOfferingListResponse:
    items, total = await _offerings_service(request).list_offerings(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        academic_term_id=academic_term_id,
        program_id=program_id,
        department_id=department_id,
        status_filter=status_filter,
        q=q,
        limit=limit,
        offset=offset,
    )
    return CourseOfferingListResponse(
        tenant_id=authz.tenant_ctx.tenant_id,
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/offerings",
    response_model=CourseOfferingItem,
    status_code=status.HTTP_201_CREATED,
    summary="Create a course offering for an academic term",
)
async def create_offering(
    payload: CourseOfferingCreateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_OFFERING_MANAGE,
) -> CourseOfferingItem:
    return await _offerings_service(request).create_offering(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payload=payload,
    )


@router.get(
    "/offerings/{offering_id}",
    response_model=CourseOfferingItem,
    summary="Retrieve a course offering",
)
async def get_offering(
    offering_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_OFFERING_VIEW,
) -> CourseOfferingItem:
    return await _offerings_service(request).get_offering(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        offering_id=offering_id,
    )


@router.patch(
    "/offerings/{offering_id}",
    response_model=CourseOfferingItem,
    summary="Update a course offering",
)
async def update_offering(
    offering_id: UUID,
    payload: CourseOfferingUpdateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_OFFERING_MANAGE,
) -> CourseOfferingItem:
    return await _offerings_service(request).update_offering(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        offering_id=offering_id,
        payload=payload,
    )


@router.post(
    "/offerings/{offering_id}/status",
    response_model=CourseOfferingItem,
    summary="Transition course offering lifecycle status",
)
async def transition_offering_status(
    offering_id: UUID,
    payload: CourseOfferingLifecycleRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_OFFERING_MANAGE,
) -> CourseOfferingItem:
    return await _offerings_service(request).transition_offering_status(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        offering_id=offering_id,
        payload=payload,
    )


# ---------------------------------------------------------------------------
# Course Sections
# ---------------------------------------------------------------------------


@router.get(
    "/offerings/{offering_id}/sections",
    response_model=CourseSectionListResponse,
    summary="List sections of a course offering",
)
async def list_sections(
    offering_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_SECTION_VIEW,
) -> CourseSectionListResponse:
    items = await _offerings_service(request).list_sections(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        offering_id=offering_id,
    )
    return CourseSectionListResponse(
        tenant_id=authz.tenant_ctx.tenant_id,
        offering_id=offering_id,
        items=items,
        total=len(items),
    )


@router.post(
    "/offerings/{offering_id}/sections",
    response_model=CourseSectionItem,
    status_code=status.HTTP_201_CREATED,
    summary="Create a section within a course offering",
)
async def create_section(
    offering_id: UUID,
    payload: CourseSectionCreateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_SECTION_MANAGE,
) -> CourseSectionItem:
    return await _offerings_service(request).create_section(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        offering_id=offering_id,
        payload=payload,
    )


@router.patch(
    "/sections/{section_id}",
    response_model=CourseSectionItem,
    summary="Update a course section",
)
async def update_section(
    section_id: UUID,
    payload: CourseSectionUpdateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_SECTION_MANAGE,
) -> CourseSectionItem:
    return await _offerings_service(request).update_section(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        section_id=section_id,
        payload=payload,
    )


@router.get(
    "/sections/{section_id}/registrations",
    response_model=CourseRegistrationListResponse,
    summary="List student registrations for a course section",
)
async def list_section_registrations(
    section_id: UUID,
    request: Request,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    authz: AuthorizedTenantContext = _DEP_REGISTRATION_VIEW,
) -> CourseRegistrationListResponse:
    items, total = await _offerings_service(request).list_registrations(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        section_id=section_id,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )
    return CourseRegistrationListResponse(
        tenant_id=authz.tenant_ctx.tenant_id,
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


# ---------------------------------------------------------------------------
# Student Course Registrations
# ---------------------------------------------------------------------------


@router.get(
    "/registrations",
    response_model=CourseRegistrationListResponse,
    summary="List student course registrations",
)
async def list_registrations(
    request: Request,
    student_id: Annotated[UUID | None, Query()] = None,
    section_id: Annotated[UUID | None, Query()] = None,
    offering_id: Annotated[UUID | None, Query()] = None,
    academic_term_id: Annotated[UUID | None, Query()] = None,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    authz: AuthorizedTenantContext = _DEP_REGISTRATION_VIEW,
) -> CourseRegistrationListResponse:
    items, total = await _offerings_service(request).list_registrations(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        student_id=student_id,
        section_id=section_id,
        offering_id=offering_id,
        academic_term_id=academic_term_id,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )
    return CourseRegistrationListResponse(
        tenant_id=authz.tenant_ctx.tenant_id,
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/registrations",
    response_model=CourseRegistrationItem,
    status_code=status.HTTP_201_CREATED,
    summary="Register an eligible student in a course section",
)
async def register_student(
    payload: CourseRegistrationCreateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_REGISTRATION_MANAGE,
) -> CourseRegistrationItem:
    return await _offerings_service(request).register_student(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payload=payload,
    )


@router.post(
    "/registrations/{registration_id}/drop",
    response_model=CourseRegistrationItem,
    summary="Drop a student course registration and restore section capacity",
)
async def drop_registration(
    registration_id: UUID,
    payload: CourseRegistrationDropRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_REGISTRATION_DROP,
) -> CourseRegistrationItem:
    return await _offerings_service(request).drop_registration(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        registration_id=registration_id,
        payload=payload,
    )
