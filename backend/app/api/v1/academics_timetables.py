"""API routes for Academic Rooms, Versioned Timetables, Sessions, and Conflict Detection."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, Request, status

from app.modules.academics.schemas import (
    AcademicRoomCreateRequest,
    AcademicRoomItem,
    AcademicRoomListResponse,
    AcademicRoomStatusRequest,
    AcademicRoomUpdateRequest,
    EligibleFacultyListResponse,
    RoomAvailabilityResponse,
    TimetableActionNoteRequest,
    TimetableCreateRequest,
    TimetableDetailItem,
    TimetableItem,
    TimetableListResponse,
    TimetableSessionCheckRequest,
    TimetableSessionCreateRequest,
    TimetableSessionItem,
    TimetableSessionListResponse,
    TimetableSessionUpdateRequest,
    TimetableSessionWriteResponse,
    TimetableUpdateRequest,
    TimetableValidationResponse,
    TimetableVersionListResponse,
)
from app.modules.academics.timetables_service import AcademicTimetableService
from app.modules.access.dependencies import (
    AuthorizedTenantContext,
    require_institutional_permission,
)
from app.modules.auth.dependencies import get_db_manager_required

router = APIRouter()

_DEP_ROOM_VIEW = Depends(
    require_institutional_permission("academic.room.view", allow_subscope=True)
)
_DEP_ROOM_MANAGE = Depends(
    require_institutional_permission("academic.room.manage", require_csrf=True, allow_subscope=True)
)
_DEP_TT_VIEW = Depends(
    require_institutional_permission("academic.timetable.view", allow_subscope=True)
)
_DEP_TT_MANAGE = Depends(
    require_institutional_permission(
        "academic.timetable.manage", require_csrf=True, allow_subscope=True
    )
)
_DEP_TT_REVIEW = Depends(
    require_institutional_permission(
        "academic.timetable.review", require_csrf=True, allow_subscope=True
    )
)
_DEP_TT_APPROVE = Depends(
    require_institutional_permission(
        "academic.timetable.approve", require_csrf=True, allow_subscope=True
    )
)
_DEP_TT_PUBLISH = Depends(
    require_institutional_permission(
        "academic.timetable.publish", require_csrf=True, allow_subscope=True
    )
)
_DEP_TT_CONFLICT_VIEW = Depends(
    require_institutional_permission("academic.timetable.conflict.view", allow_subscope=True)
)
_DEP_TT_CONFLICT_CHECK = Depends(
    require_institutional_permission(
        "academic.timetable.conflict.view", require_csrf=True, allow_subscope=True
    )
)


def _tt_service(request: Request) -> AcademicTimetableService:
    return AcademicTimetableService(get_db_manager_required(request))


# ---------------------------------------------------------------------------
# Academic Rooms
# ---------------------------------------------------------------------------


@router.get("/rooms", response_model=AcademicRoomListResponse, summary="List academic rooms")
async def list_rooms(
    request: Request,
    department_id: Annotated[UUID | None, Query()] = None,
    room_type: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    authz: AuthorizedTenantContext = _DEP_ROOM_VIEW,
) -> AcademicRoomListResponse:
    items, total = await _tt_service(request).list_rooms(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        department_id=department_id,
        room_type=room_type,
        status_filter=status_filter,
        q=q,
        limit=limit,
        offset=offset,
    )
    return AcademicRoomListResponse(
        tenant_id=authz.tenant_ctx.tenant_id,
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/rooms",
    response_model=AcademicRoomItem,
    status_code=status.HTTP_201_CREATED,
    summary="Create an academic room",
)
async def create_room(
    payload: AcademicRoomCreateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_ROOM_MANAGE,
) -> AcademicRoomItem:
    return await _tt_service(request).create_room(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payload=payload,
    )


@router.patch("/rooms/{room_id}", response_model=AcademicRoomItem, summary="Update room metadata")
async def update_room(
    room_id: UUID,
    payload: AcademicRoomUpdateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_ROOM_MANAGE,
) -> AcademicRoomItem:
    return await _tt_service(request).update_room(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        room_id=room_id,
        payload=payload,
    )


@router.post(
    "/rooms/{room_id}/status",
    response_model=AcademicRoomItem,
    summary="Activate, deactivate, or maintain an academic room",
)
async def transition_room_status(
    room_id: UUID,
    payload: AcademicRoomStatusRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_ROOM_MANAGE,
) -> AcademicRoomItem:
    return await _tt_service(request).transition_room_status(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        room_id=room_id,
        payload=payload,
    )


@router.get(
    "/rooms/{room_id}/availability",
    response_model=RoomAvailabilityResponse,
    summary="List scheduled weekly bookings for a room",
)
async def get_room_availability(
    room_id: UUID,
    request: Request,
    academic_term_id: Annotated[UUID | None, Query()] = None,
    authz: AuthorizedTenantContext = _DEP_ROOM_VIEW,
) -> RoomAvailabilityResponse:
    return await _tt_service(request).get_room_availability(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        room_id=room_id,
        academic_term_id=academic_term_id,
    )


# ---------------------------------------------------------------------------
# Timetables, Versioning & Lifecycle
# ---------------------------------------------------------------------------


@router.get(
    "/timetables/eligible-faculty",
    response_model=EligibleFacultyListResponse,
    summary="List active faculty role holders eligible for timetable assignment",
)
async def list_eligible_faculty(
    request: Request,
    department_id: Annotated[UUID | None, Query()] = None,
    authz: AuthorizedTenantContext = _DEP_TT_VIEW,
) -> EligibleFacultyListResponse:
    items = await _tt_service(request).list_eligible_faculty(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        department_id=department_id,
    )
    return EligibleFacultyListResponse(
        tenant_id=authz.tenant_ctx.tenant_id,
        items=items,
        total=len(items),
    )


@router.get("/timetables", response_model=TimetableListResponse, summary="List timetables")
async def list_timetables(
    request: Request,
    academic_term_id: Annotated[UUID | None, Query()] = None,
    department_id: Annotated[UUID | None, Query()] = None,
    program_id: Annotated[UUID | None, Query()] = None,
    status_filter: str | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    authz: AuthorizedTenantContext = _DEP_TT_VIEW,
) -> TimetableListResponse:
    items, total = await _tt_service(request).list_timetables(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        academic_term_id=academic_term_id,
        department_id=department_id,
        program_id=program_id,
        status_filter=status_filter,
        q=q,
        limit=limit,
        offset=offset,
    )
    return TimetableListResponse(
        tenant_id=authz.tenant_ctx.tenant_id,
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/timetables",
    response_model=TimetableItem,
    status_code=status.HTTP_201_CREATED,
    summary="Create a draft timetable version",
)
async def create_timetable(
    payload: TimetableCreateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_TT_MANAGE,
) -> TimetableItem:
    return await _tt_service(request).create_timetable(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        payload=payload,
    )


@router.get(
    "/timetables/{timetable_id}",
    response_model=TimetableDetailItem,
    summary="Get full timetable detail, sessions, and live conflict report",
)
async def get_timetable_detail(
    timetable_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_TT_VIEW,
) -> TimetableDetailItem:
    return await _tt_service(request).get_timetable_detail(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        timetable_id=timetable_id,
    )


@router.patch(
    "/timetables/{timetable_id}",
    response_model=TimetableItem,
    summary="Update draft timetable metadata",
)
async def update_timetable(
    timetable_id: UUID,
    payload: TimetableUpdateRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_TT_MANAGE,
) -> TimetableItem:
    return await _tt_service(request).update_timetable(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        timetable_id=timetable_id,
        payload=payload,
    )


@router.get(
    "/timetables/{timetable_id}/versions",
    response_model=TimetableVersionListResponse,
    summary="List all versions for the timetable's academic context",
)
async def get_timetable_versions(
    timetable_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_TT_VIEW,
) -> TimetableVersionListResponse:
    items = await _tt_service(request).get_timetable_versions(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        timetable_id=timetable_id,
    )
    return TimetableVersionListResponse(
        tenant_id=authz.tenant_ctx.tenant_id,
        items=items,
        total=len(items),
    )


@router.post(
    "/timetables/{timetable_id}/new-version",
    response_model=TimetableDetailItem,
    status_code=status.HTTP_201_CREATED,
    summary="Fork a new editable draft version preserving prior published history",
)
async def create_new_draft_version(
    timetable_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_TT_MANAGE,
) -> TimetableDetailItem:
    return await _tt_service(request).create_new_draft_version(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        source_timetable_id=timetable_id,
    )


@router.post(
    "/timetables/{timetable_id}/submit-review",
    response_model=TimetableItem,
    summary="Submit a conflict-free draft timetable for review",
)
async def submit_timetable_for_review(
    timetable_id: UUID,
    request: Request,
    payload: Annotated[TimetableActionNoteRequest | None, Body()] = None,
    authz: AuthorizedTenantContext = _DEP_TT_MANAGE,
) -> TimetableItem:
    return await _tt_service(request).submit_for_review(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        timetable_id=timetable_id,
        notes=payload.notes if payload else None,
    )


@router.post(
    "/timetables/{timetable_id}/return-draft",
    response_model=TimetableItem,
    summary="Return a review or approved timetable back to draft for revision",
)
async def return_timetable_to_draft(
    timetable_id: UUID,
    request: Request,
    payload: Annotated[TimetableActionNoteRequest | None, Body()] = None,
    authz: AuthorizedTenantContext = _DEP_TT_REVIEW,
) -> TimetableItem:
    return await _tt_service(request).return_to_draft(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        timetable_id=timetable_id,
        notes=payload.notes if payload else None,
    )


@router.post(
    "/timetables/{timetable_id}/approve",
    response_model=TimetableItem,
    summary="Approve a conflict-free reviewed timetable",
)
async def approve_timetable(
    timetable_id: UUID,
    request: Request,
    payload: Annotated[TimetableActionNoteRequest | None, Body()] = None,
    authz: AuthorizedTenantContext = _DEP_TT_APPROVE,
) -> TimetableItem:
    return await _tt_service(request).approve_timetable(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        timetable_id=timetable_id,
        notes=payload.notes if payload else None,
    )


@router.post(
    "/timetables/{timetable_id}/publish",
    response_model=TimetableItem,
    summary="Publish an approved timetable into immutable institutional schedule",
)
async def publish_timetable(
    timetable_id: UUID,
    request: Request,
    payload: Annotated[TimetableActionNoteRequest | None, Body()] = None,
    authz: AuthorizedTenantContext = _DEP_TT_PUBLISH,
) -> TimetableItem:
    return await _tt_service(request).publish_timetable(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        timetable_id=timetable_id,
        notes=payload.notes if payload else None,
    )


# ---------------------------------------------------------------------------
# Sessions & Conflict Detection
# ---------------------------------------------------------------------------


@router.get(
    "/timetables/{timetable_id}/sessions",
    response_model=TimetableSessionListResponse,
    summary="List sessions scheduled in a timetable",
)
async def list_sessions(
    timetable_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_TT_VIEW,
) -> TimetableSessionListResponse:
    items = await _tt_service(request).list_sessions(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        timetable_id=timetable_id,
    )
    return TimetableSessionListResponse(
        tenant_id=authz.tenant_ctx.tenant_id,
        timetable_id=timetable_id,
        items=items,
        total=len(items),
    )


@router.post(
    "/timetables/{timetable_id}/sessions/check",
    response_model=TimetableValidationResponse,
    summary="Dry-run conflict detection for a proposed timetable session",
)
async def check_proposed_session(
    timetable_id: UUID,
    payload: TimetableSessionCheckRequest,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_TT_CONFLICT_CHECK,
) -> TimetableValidationResponse:
    return await _tt_service(request).check_proposed_session(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        timetable_id=timetable_id,
        payload=payload,
    )


@router.post(
    "/timetables/{timetable_id}/sessions",
    response_model=TimetableSessionWriteResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a session to a draft timetable",
)
async def create_session(
    timetable_id: UUID,
    payload: TimetableSessionCreateRequest,
    request: Request,
    strict_conflicts: bool = Query(default=False),
    authz: AuthorizedTenantContext = _DEP_TT_MANAGE,
) -> TimetableSessionWriteResponse:
    return await _tt_service(request).create_session(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        timetable_id=timetable_id,
        payload=payload,
        strict_conflicts=strict_conflicts,
    )


@router.get(
    "/timetable-sessions/{session_id}",
    response_model=TimetableSessionItem,
    summary="Retrieve single timetable session details",
)
async def get_session(
    session_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_TT_VIEW,
) -> TimetableSessionItem:
    return await _tt_service(request).get_session(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        session_id=session_id,
    )


@router.patch(
    "/timetable-sessions/{session_id}",
    response_model=TimetableSessionWriteResponse,
    summary="Update a session in a draft timetable",
)
async def update_session(
    session_id: UUID,
    payload: TimetableSessionUpdateRequest,
    request: Request,
    strict_conflicts: bool = Query(default=False),
    authz: AuthorizedTenantContext = _DEP_TT_MANAGE,
) -> TimetableSessionWriteResponse:
    return await _tt_service(request).update_session(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        session_id=session_id,
        payload=payload,
        strict_conflicts=strict_conflicts,
    )


@router.delete(
    "/timetable-sessions/{session_id}",
    response_model=TimetableValidationResponse,
    summary="Remove a session from a draft timetable and return updated conflict validation",
)
async def delete_session(
    session_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_TT_MANAGE,
) -> TimetableValidationResponse:
    return await _tt_service(request).delete_session(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        session_id=session_id,
    )


@router.post(
    "/timetables/{timetable_id}/validate",
    response_model=TimetableValidationResponse,
    summary="Validate a timetable against room, faculty, section, and student registration rules",
)
async def validate_timetable(
    timetable_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_TT_CONFLICT_CHECK,
) -> TimetableValidationResponse:
    return await _tt_service(request).validate_timetable(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        timetable_id=timetable_id,
    )


@router.get(
    "/timetables/{timetable_id}/conflicts",
    response_model=TimetableValidationResponse,
    summary="Retrieve live timetable conflict validation report",
)
async def get_timetable_conflicts(
    timetable_id: UUID,
    request: Request,
    authz: AuthorizedTenantContext = _DEP_TT_CONFLICT_VIEW,
) -> TimetableValidationResponse:
    return await _tt_service(request).validate_timetable(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        timetable_id=timetable_id,
    )
