from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status

from app.modules.access.dependencies import (
    AuthorizedTenantContext,
    require_any_institutional_permission,
    require_institutional_permission,
)
from app.modules.auth.dependencies import get_db_manager_required
from app.modules.facilities.schemas import (
    BuildingCreateRequest,
    BuildingUpdateRequest,
    CampusCreateRequest,
    CampusUpdateRequest,
    FacilitiesSummaryResponse,
    FacilityAssetCreateRequest,
    FacilityAssetItem,
    FacilityAssetListResponse,
    FacilityAssetUpdateRequest,
    FacilityAuditListResponse,
    FacilityBuildingItem,
    FacilityBuildingListResponse,
    FacilityCampusItem,
    FacilityCampusListResponse,
    FacilityFloorItem,
    FacilityFloorListResponse,
    FacilityRoomCreateRequest,
    FacilityRoomItem,
    FacilityRoomListResponse,
    FacilityRoomStatusRequest,
    FacilityRoomUpdateRequest,
    FloorCreateRequest,
    FloorUpdateRequest,
    LinkAcademicRoomRequest,
    MaintenanceAssigneeListResponse,
    MaintenanceCreateRequest,
    MaintenanceHistoryItem,
    MaintenanceImpactResponse,
    MaintenanceListResponse,
    MaintenanceRequestDetailItem,
    MaintenanceTransitionRequest,
    UnlinkedAcademicRoomListResponse,
)
from app.modules.facilities.service import FacilitiesService

router = APIRouter(prefix="/facilities", tags=["Facilities"])

_DEP_CAMPUS_VIEW = Depends(
    require_institutional_permission("facilities.campus.view", allow_subscope=True)
)
_DEP_CAMPUS_MANAGE = Depends(
    require_institutional_permission(
        "facilities.campus.manage", require_csrf=True, allow_subscope=True
    )
)
_DEP_BLDG_VIEW = Depends(
    require_institutional_permission("facilities.building.view", allow_subscope=True)
)
_DEP_BLDG_MANAGE = Depends(
    require_institutional_permission(
        "facilities.building.manage", require_csrf=True, allow_subscope=True
    )
)
_DEP_ROOM_VIEW = Depends(
    require_institutional_permission("facilities.room.view", allow_subscope=True)
)
_DEP_ROOM_MANAGE_READ = Depends(
    require_institutional_permission("facilities.room.manage", allow_subscope=True)
)
_DEP_ROOM_MANAGE = Depends(
    require_institutional_permission(
        "facilities.room.manage", require_csrf=True, allow_subscope=True
    )
)
_DEP_ASSET_VIEW = Depends(
    require_institutional_permission("facilities.asset.view", allow_subscope=True)
)
_DEP_ASSET_MANAGE = Depends(
    require_institutional_permission(
        "facilities.asset.manage", require_csrf=True, allow_subscope=True
    )
)
_DEP_MAINT_CREATE = Depends(
    require_institutional_permission(
        "facilities.maintenance.create", require_csrf=True, allow_subscope=True
    )
)
_DEP_MAINT_READ = Depends(
    require_any_institutional_permission(
        "facilities.maintenance.view",
        "facilities.maintenance.create",
        allow_subscope=True,
    )
)
_DEP_MAINT_MANAGE_READ = Depends(
    require_institutional_permission("facilities.maintenance.manage", allow_subscope=True)
)
_DEP_MAINT_MANAGE = Depends(
    require_institutional_permission(
        "facilities.maintenance.manage", require_csrf=True, allow_subscope=True
    )
)
_DEP_REPORT_VIEW = Depends(
    require_institutional_permission("facilities.report.view", allow_subscope=True)
)


def _get_service(request: Request) -> FacilitiesService:
    return FacilitiesService(get_db_manager_required(request))


# ---------------------------------------------------------------------------
# Campuses
# ---------------------------------------------------------------------------


@router.get("/campuses", response_model=FacilityCampusListResponse)
async def list_campuses(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_CAMPUS_VIEW],
    q: Annotated[str | None, Query(max_length=120)] = None,
    operational_status: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FacilityCampusListResponse:
    items, total = await _get_service(request).list_campuses(
        tenant_ctx=authz.tenant_ctx,
        q=q,
        operational_status=operational_status,
        limit=limit,
        offset=offset,
    )
    return FacilityCampusListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post(
    "/campuses",
    response_model=FacilityCampusItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_campus(
    request: Request,
    payload: CampusCreateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_CAMPUS_MANAGE],
) -> FacilityCampusItem:
    return await _get_service(request).create_campus(
        identity=authz.identity, tenant_ctx=authz.tenant_ctx, payload=payload
    )


@router.patch("/campuses/{campus_id}", response_model=FacilityCampusItem)
async def update_campus(
    request: Request,
    campus_id: UUID,
    payload: CampusUpdateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_CAMPUS_MANAGE],
) -> FacilityCampusItem:
    return await _get_service(request).update_campus(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        campus_id=campus_id,
        payload=payload,
    )


# ---------------------------------------------------------------------------
# Buildings & Floors
# ---------------------------------------------------------------------------


@router.get("/buildings", response_model=FacilityBuildingListResponse)
async def list_buildings(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_BLDG_VIEW],
    campus_id: Annotated[UUID | None, Query()] = None,
    building_type: Annotated[str | None, Query()] = None,
    operational_status: Annotated[str | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FacilityBuildingListResponse:
    items, total = await _get_service(request).list_buildings(
        tenant_ctx=authz.tenant_ctx,
        campus_id=campus_id,
        building_type=building_type,
        operational_status=operational_status,
        q=q,
        limit=limit,
        offset=offset,
    )
    return FacilityBuildingListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post(
    "/buildings",
    response_model=FacilityBuildingItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_building(
    request: Request,
    payload: BuildingCreateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_BLDG_MANAGE],
) -> FacilityBuildingItem:
    return await _get_service(request).create_building(
        identity=authz.identity, tenant_ctx=authz.tenant_ctx, payload=payload
    )


@router.patch("/buildings/{building_id}", response_model=FacilityBuildingItem)
async def update_building(
    request: Request,
    building_id: UUID,
    payload: BuildingUpdateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_BLDG_MANAGE],
) -> FacilityBuildingItem:
    return await _get_service(request).update_building(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        building_id=building_id,
        payload=payload,
    )


@router.get("/buildings/{building_id}/floors", response_model=FacilityFloorListResponse)
async def list_building_floors(
    request: Request,
    building_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_BLDG_VIEW],
) -> FacilityFloorListResponse:
    items = await _get_service(request).list_floors(
        tenant_ctx=authz.tenant_ctx, building_id=building_id
    )
    return FacilityFloorListResponse(items=items, total=len(items))


@router.post(
    "/buildings/{building_id}/floors",
    response_model=FacilityFloorItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_building_floor(
    request: Request,
    building_id: UUID,
    payload: FloorCreateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_BLDG_MANAGE],
) -> FacilityFloorItem:
    return await _get_service(request).create_floor(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        building_id=building_id,
        payload=payload,
    )


@router.patch("/floors/{floor_id}", response_model=FacilityFloorItem)
async def update_floor(
    request: Request,
    floor_id: UUID,
    payload: FloorUpdateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_BLDG_MANAGE],
) -> FacilityFloorItem:
    return await _get_service(request).update_floor(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        floor_id=floor_id,
        payload=payload,
    )


# ---------------------------------------------------------------------------
# Rooms & Academic Scheduling Integration
# ---------------------------------------------------------------------------


@router.get("/rooms", response_model=FacilityRoomListResponse)
async def list_rooms(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_ROOM_VIEW],
    campus_id: Annotated[UUID | None, Query()] = None,
    building_id: Annotated[UUID | None, Query()] = None,
    floor_id: Annotated[UUID | None, Query()] = None,
    department_id: Annotated[UUID | None, Query()] = None,
    room_type: Annotated[str | None, Query()] = None,
    operational_status: Annotated[str | None, Query()] = None,
    linked_only: Annotated[bool | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FacilityRoomListResponse:
    items, total = await _get_service(request).list_rooms(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        campus_id=campus_id,
        building_id=building_id,
        floor_id=floor_id,
        department_id=department_id,
        room_type=room_type,
        operational_status=operational_status,
        linked_only=linked_only,
        q=q,
        limit=limit,
        offset=offset,
    )
    return FacilityRoomListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post(
    "/rooms",
    response_model=FacilityRoomItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_room(
    request: Request,
    payload: FacilityRoomCreateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_ROOM_MANAGE],
) -> FacilityRoomItem:
    return await _get_service(request).create_room(
        identity=authz.identity, tenant_ctx=authz.tenant_ctx, payload=payload
    )


@router.get("/rooms/{room_id}", response_model=FacilityRoomItem)
async def get_room(
    request: Request,
    room_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_ROOM_VIEW],
) -> FacilityRoomItem:
    return await _get_service(request).get_room(
        identity=authz.identity, tenant_ctx=authz.tenant_ctx, room_id=room_id
    )


@router.patch("/rooms/{room_id}", response_model=FacilityRoomItem)
async def update_room(
    request: Request,
    room_id: UUID,
    payload: FacilityRoomUpdateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_ROOM_MANAGE],
) -> FacilityRoomItem:
    return await _get_service(request).update_room(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        room_id=room_id,
        payload=payload,
    )


@router.post("/rooms/{room_id}/status", response_model=FacilityRoomItem)
async def transition_room_status(
    request: Request,
    room_id: UUID,
    payload: FacilityRoomStatusRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_ROOM_MANAGE],
) -> FacilityRoomItem:
    return await _get_service(request).transition_room_status(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        room_id=room_id,
        payload=payload,
    )


@router.post("/rooms/{room_id}/link-academic-room", response_model=FacilityRoomItem)
async def link_academic_room(
    request: Request,
    room_id: UUID,
    payload: LinkAcademicRoomRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_ROOM_MANAGE],
) -> FacilityRoomItem:
    return await _get_service(request).link_academic_room(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        room_id=room_id,
        payload=payload,
    )


@router.get("/rooms/{room_id}/availability", response_model=MaintenanceImpactResponse)
async def get_room_availability(
    request: Request,
    room_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_ROOM_VIEW],
    window_start: Annotated[datetime | None, Query()] = None,
    window_end: Annotated[datetime | None, Query()] = None,
) -> MaintenanceImpactResponse:
    return await _get_service(request).get_room_maintenance_impact(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        room_id=room_id,
        window_start=window_start,
        window_end=window_end,
    )


@router.get("/rooms/{room_id}/maintenance-impact", response_model=MaintenanceImpactResponse)
async def get_room_maintenance_impact(
    request: Request,
    room_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_ROOM_VIEW],
    window_start: Annotated[datetime | None, Query()] = None,
    window_end: Annotated[datetime | None, Query()] = None,
) -> MaintenanceImpactResponse:
    return await _get_service(request).get_room_maintenance_impact(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        room_id=room_id,
        window_start=window_start,
        window_end=window_end,
    )


@router.get("/academic-rooms/unlinked", response_model=UnlinkedAcademicRoomListResponse)
async def list_unlinked_academic_rooms(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_ROOM_MANAGE_READ],
) -> UnlinkedAcademicRoomListResponse:
    items = await _get_service(request).list_unlinked_academic_rooms(tenant_ctx=authz.tenant_ctx)
    return UnlinkedAcademicRoomListResponse(items=items, total=len(items))


# ---------------------------------------------------------------------------
# Assets
# ---------------------------------------------------------------------------


@router.get("/assets", response_model=FacilityAssetListResponse)
async def list_assets(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_ASSET_VIEW],
    campus_id: Annotated[UUID | None, Query()] = None,
    building_id: Annotated[UUID | None, Query()] = None,
    room_id: Annotated[UUID | None, Query()] = None,
    category: Annotated[str | None, Query()] = None,
    operational_status: Annotated[str | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FacilityAssetListResponse:
    items, total = await _get_service(request).list_assets(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        campus_id=campus_id,
        building_id=building_id,
        room_id=room_id,
        category=category,
        operational_status=operational_status,
        q=q,
        limit=limit,
        offset=offset,
    )
    return FacilityAssetListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post(
    "/assets",
    response_model=FacilityAssetItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_asset(
    request: Request,
    payload: FacilityAssetCreateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_ASSET_MANAGE],
) -> FacilityAssetItem:
    return await _get_service(request).create_asset(
        identity=authz.identity, tenant_ctx=authz.tenant_ctx, payload=payload
    )


@router.patch("/assets/{asset_id}", response_model=FacilityAssetItem)
async def update_asset(
    request: Request,
    asset_id: UUID,
    payload: FacilityAssetUpdateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_ASSET_MANAGE],
) -> FacilityAssetItem:
    return await _get_service(request).update_asset(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        asset_id=asset_id,
        payload=payload,
    )


# ---------------------------------------------------------------------------
# Maintenance Requests & Work Orders
# ---------------------------------------------------------------------------


@router.get("/maintenance/requests", response_model=MaintenanceListResponse)
async def list_maintenance_requests(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_MAINT_READ],
    campus_id: Annotated[UUID | None, Query()] = None,
    building_id: Annotated[UUID | None, Query()] = None,
    room_id: Annotated[UUID | None, Query()] = None,
    asset_id: Annotated[UUID | None, Query()] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    priority: Annotated[str | None, Query()] = None,
    category: Annotated[str | None, Query()] = None,
    blocks_scheduling: Annotated[bool | None, Query()] = None,
    assigned_to_me: Annotated[bool, Query()] = False,
    q: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> MaintenanceListResponse:
    items, total = await _get_service(request).list_maintenance_requests(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        campus_id=campus_id,
        building_id=building_id,
        room_id=room_id,
        asset_id=asset_id,
        status_filter=status_filter,
        priority=priority,
        category=category,
        blocks_scheduling=blocks_scheduling,
        assigned_to_me=assigned_to_me,
        q=q,
        limit=limit,
        offset=offset,
    )
    return MaintenanceListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post(
    "/maintenance/requests",
    response_model=MaintenanceRequestDetailItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_maintenance_request(
    request: Request,
    payload: MaintenanceCreateRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_MAINT_CREATE],
) -> MaintenanceRequestDetailItem:
    return await _get_service(request).create_maintenance_request(
        identity=authz.identity, tenant_ctx=authz.tenant_ctx, payload=payload
    )


@router.get("/maintenance/requests/{request_id}", response_model=MaintenanceRequestDetailItem)
async def get_maintenance_request(
    request: Request,
    request_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_MAINT_READ],
) -> MaintenanceRequestDetailItem:
    return await _get_service(request).get_maintenance_request(
        identity=authz.identity, tenant_ctx=authz.tenant_ctx, request_id=request_id
    )


@router.post(
    "/maintenance/requests/{request_id}/transition",
    response_model=MaintenanceRequestDetailItem,
)
async def transition_maintenance_request(
    request: Request,
    request_id: UUID,
    payload: MaintenanceTransitionRequest,
    authz: Annotated[AuthorizedTenantContext, _DEP_MAINT_MANAGE],
) -> MaintenanceRequestDetailItem:
    return await _get_service(request).transition_maintenance_request(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        request_id=request_id,
        payload=payload,
    )


@router.get(
    "/maintenance/requests/{request_id}/history",
    response_model=list[MaintenanceHistoryItem],
)
async def get_maintenance_history(
    request: Request,
    request_id: UUID,
    authz: Annotated[AuthorizedTenantContext, _DEP_MAINT_READ],
) -> list[MaintenanceHistoryItem]:
    return await _get_service(request).get_maintenance_history(
        identity=authz.identity, tenant_ctx=authz.tenant_ctx, request_id=request_id
    )


@router.get("/maintenance/assignees", response_model=MaintenanceAssigneeListResponse)
async def list_maintenance_assignees(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_MAINT_MANAGE_READ],
) -> MaintenanceAssigneeListResponse:
    items = await _get_service(request).list_maintenance_assignees(
        identity=authz.identity, tenant_ctx=authz.tenant_ctx
    )
    return MaintenanceAssigneeListResponse(items=items)


# ---------------------------------------------------------------------------
# Reports & Audit Events
# ---------------------------------------------------------------------------


@router.get("/reports/summary", response_model=FacilitiesSummaryResponse)
async def get_facilities_summary_report(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_REPORT_VIEW],
) -> FacilitiesSummaryResponse:
    return await _get_service(request).get_summary_report(
        identity=authz.identity, tenant_ctx=authz.tenant_ctx
    )


@router.get("/audit-events", response_model=FacilityAuditListResponse)
async def list_facilities_audit_events(
    request: Request,
    authz: Annotated[AuthorizedTenantContext, _DEP_REPORT_VIEW],
    entity_type: Annotated[str | None, Query()] = None,
    entity_id: Annotated[UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FacilityAuditListResponse:
    items, total = await _get_service(request).list_audit_events(
        identity=authz.identity,
        tenant_ctx=authz.tenant_ctx,
        entity_type=entity_type,
        entity_id=entity_id,
        limit=limit,
        offset=offset,
    )
    return FacilityAuditListResponse(items=items, total=total, limit=limit, offset=offset)
