from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status

from app.modules.access.dependencies import (
    AuthorizedTenantContext,
    require_institutional_permission,
)
from app.modules.attendance.schemas import (
    AttendanceAuditListResponse,
    AttendanceCorrectionRequest,
    AttendanceCourseSummariesResponse,
    AttendanceRecordsUpsertRequest,
    AttendanceReopenRequest,
    AttendanceSessionCreateRequest,
    AttendanceSessionDetailItem,
    AttendanceSessionListResponse,
    AttendanceSessionStatus,
    ScheduledOccurrenceListResponse,
    StudentSelfAttendanceResponse,
)
from app.modules.attendance.service import AttendanceManagementService
from app.modules.auth.dependencies import get_db_manager_required

router = APIRouter(prefix="/attendance", tags=["Attendance Management"])

_DEP_SESSION_VIEW = Depends(
    require_institutional_permission("attendance.session.view", allow_subscope=True)
)
_DEP_SESSION_CREATE = Depends(
    require_institutional_permission(
        "attendance.session.create", allow_subscope=True, require_csrf=True
    )
)
_DEP_RECORD_MARK = Depends(
    require_institutional_permission(
        "attendance.record.mark", allow_subscope=True, require_csrf=True
    )
)
_DEP_SESSION_SUBMIT = Depends(
    require_institutional_permission(
        "attendance.session.submit", allow_subscope=True, require_csrf=True
    )
)
_DEP_SESSION_LOCK = Depends(
    require_institutional_permission(
        "attendance.session.lock", allow_subscope=True, require_csrf=True
    )
)
_DEP_RECORD_CORRECT = Depends(
    require_institutional_permission(
        "attendance.record.correct", allow_subscope=True, require_csrf=True
    )
)
_DEP_REPORT_VIEW = Depends(
    require_institutional_permission("attendance.report.view", allow_subscope=True)
)
_DEP_SELF_VIEW = Depends(
    require_institutional_permission("attendance.self.view", allow_subscope=True)
)


@router.get("/occurrences", response_model=ScheduledOccurrenceListResponse)
async def list_scheduled_occurrences(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_SESSION_VIEW],
    from_date: Annotated[date | None, Query()] = None,
    to_date: Annotated[date | None, Query()] = None,
    academic_term_id: Annotated[UUID | None, Query()] = None,
    department_id: Annotated[UUID | None, Query()] = None,
    course_section_id: Annotated[UUID | None, Query()] = None,
    only_mine: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> ScheduledOccurrenceListResponse:
    service = AttendanceManagementService(get_db_manager_required(request))
    items, total = await service.list_scheduled_occurrences(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        from_date=from_date,
        to_date=to_date,
        academic_term_id=academic_term_id,
        department_id=department_id,
        course_section_id=course_section_id,
        only_mine=only_mine,
        limit=limit,
        offset=offset,
    )
    return ScheduledOccurrenceListResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/sessions", response_model=AttendanceSessionListResponse)
async def list_attendance_sessions(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_SESSION_VIEW],
    from_date: Annotated[date | None, Query()] = None,
    to_date: Annotated[date | None, Query()] = None,
    academic_term_id: Annotated[UUID | None, Query()] = None,
    department_id: Annotated[UUID | None, Query()] = None,
    course_section_id: Annotated[UUID | None, Query()] = None,
    status_filter: Annotated[AttendanceSessionStatus | None, Query(alias="status")] = None,
    only_mine: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> AttendanceSessionListResponse:
    service = AttendanceManagementService(get_db_manager_required(request))
    items, total = await service.list_attendance_sessions(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        from_date=from_date,
        to_date=to_date,
        academic_term_id=academic_term_id,
        department_id=department_id,
        course_section_id=course_section_id,
        status_filter=status_filter,
        only_mine=only_mine,
        limit=limit,
        offset=offset,
    )
    return AttendanceSessionListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post(
    "/sessions",
    response_model=AttendanceSessionDetailItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_attendance_session(
    request: Request,
    payload: AttendanceSessionCreateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_SESSION_CREATE],
) -> AttendanceSessionDetailItem:
    service = AttendanceManagementService(get_db_manager_required(request))
    return await service.create_attendance_session(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payload=payload,
    )


@router.get("/sessions/{session_id}", response_model=AttendanceSessionDetailItem)
async def get_attendance_session_detail(
    request: Request,
    session_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_SESSION_VIEW],
) -> AttendanceSessionDetailItem:
    service = AttendanceManagementService(get_db_manager_required(request))
    return await service.get_attendance_session_detail(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        session_id=session_id,
    )


@router.put("/sessions/{session_id}/records", response_model=AttendanceSessionDetailItem)
async def mark_attendance_records(
    request: Request,
    session_id: UUID,
    payload: AttendanceRecordsUpsertRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_RECORD_MARK],
) -> AttendanceSessionDetailItem:
    service = AttendanceManagementService(get_db_manager_required(request))
    return await service.mark_attendance_records(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        session_id=session_id,
        payload=payload,
    )


@router.post("/sessions/{session_id}/submit", response_model=AttendanceSessionDetailItem)
async def submit_attendance_session(
    request: Request,
    session_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_SESSION_SUBMIT],
) -> AttendanceSessionDetailItem:
    service = AttendanceManagementService(get_db_manager_required(request))
    return await service.submit_attendance_session(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        session_id=session_id,
    )


@router.post("/sessions/{session_id}/lock", response_model=AttendanceSessionDetailItem)
async def lock_attendance_session(
    request: Request,
    session_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_SESSION_LOCK],
) -> AttendanceSessionDetailItem:
    service = AttendanceManagementService(get_db_manager_required(request))
    return await service.lock_attendance_session(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        session_id=session_id,
    )


@router.post("/sessions/{session_id}/reopen", response_model=AttendanceSessionDetailItem)
async def reopen_attendance_session(
    request: Request,
    session_id: UUID,
    payload: AttendanceReopenRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_RECORD_CORRECT],
) -> AttendanceSessionDetailItem:
    service = AttendanceManagementService(get_db_manager_required(request))
    return await service.reopen_attendance_session(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        session_id=session_id,
        payload=payload,
    )


@router.post("/sessions/{session_id}/correct", response_model=AttendanceSessionDetailItem)
async def correct_attendance_records(
    request: Request,
    session_id: UUID,
    payload: AttendanceCorrectionRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_RECORD_CORRECT],
) -> AttendanceSessionDetailItem:
    service = AttendanceManagementService(get_db_manager_required(request))
    return await service.correct_attendance_records(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        session_id=session_id,
        payload=payload,
    )


@router.get("/sessions/{session_id}/audit", response_model=AttendanceAuditListResponse)
async def list_session_audit_events(
    request: Request,
    session_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_REPORT_VIEW],
) -> AttendanceAuditListResponse:
    service = AttendanceManagementService(get_db_manager_required(request))
    items, total = await service.list_session_audit_events(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        session_id=session_id,
    )
    return AttendanceAuditListResponse(items=items, total=total)


@router.get("/summaries/courses", response_model=AttendanceCourseSummariesResponse)
async def get_course_attendance_summaries(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_REPORT_VIEW],
    academic_term_id: Annotated[UUID | None, Query()] = None,
    department_id: Annotated[UUID | None, Query()] = None,
    course_section_id: Annotated[UUID | None, Query()] = None,
    from_date: Annotated[date | None, Query()] = None,
    to_date: Annotated[date | None, Query()] = None,
    only_mine: Annotated[bool, Query()] = False,
) -> AttendanceCourseSummariesResponse:
    service = AttendanceManagementService(get_db_manager_required(request))
    sections, students = await service.get_course_summaries(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        academic_term_id=academic_term_id,
        department_id=department_id,
        course_section_id=course_section_id,
        from_date=from_date,
        to_date=to_date,
        only_mine=only_mine,
    )
    return AttendanceCourseSummariesResponse(sections=sections, students=students)


@router.get("/self/summary", response_model=StudentSelfAttendanceResponse)
async def get_student_self_attendance(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_SELF_VIEW],
) -> StudentSelfAttendanceResponse:
    service = AttendanceManagementService(get_db_manager_required(request))
    return await service.get_student_self_attendance(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
    )
