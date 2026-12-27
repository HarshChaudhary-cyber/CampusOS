from datetime import UTC, datetime
from typing import NoReturn
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.logging import correlation_id_ctx
from app.core.security import UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.academics.models import AcademicRoom
from app.modules.access.dependencies import record_authz_denial
from app.modules.access.evaluator import resolve_institutional_scope_filter
from app.modules.access.models import (
    Department,
    InstitutionalMembership,
    MembershipRoleAssignment,
    Role,
)
from app.modules.auth.models import User
from app.modules.facilities.availability import (
    acquire_academic_room_link_advisory_lock,
    compute_room_schedule_impact,
)
from app.modules.facilities.models import (
    FacilityAsset,
    FacilityAuditEvent,
    FacilityBuilding,
    FacilityCampus,
    FacilityFloor,
    FacilityMaintenanceHistory,
    FacilityMaintenanceRequest,
    FacilityRoom,
)
from app.modules.facilities.schemas import (
    BuildingCreateRequest,
    BuildingUpdateRequest,
    CampusCreateRequest,
    CampusUpdateRequest,
    FacilitiesCampusBreakdownItem,
    FacilitiesSummaryResponse,
    FacilityAssetCreateRequest,
    FacilityAssetItem,
    FacilityAssetUpdateRequest,
    FacilityAuditEventItem,
    FacilityBuildingItem,
    FacilityCampusItem,
    FacilityFloorItem,
    FacilityRoomCreateRequest,
    FacilityRoomItem,
    FacilityRoomStatusRequest,
    FacilityRoomUpdateRequest,
    FloorCreateRequest,
    FloorUpdateRequest,
    LinkAcademicRoomRequest,
    MaintenanceAssigneeItem,
    MaintenanceCreateRequest,
    MaintenanceHistoryItem,
    MaintenanceImpactResponse,
    MaintenanceRequestDetailItem,
    MaintenanceRequestItem,
    MaintenanceTransitionRequest,
    UnlinkedAcademicRoomItem,
)

_ALLOWED_MAINTENANCE_TRANSITIONS: dict[str, frozenset[str]] = {
    "submitted": frozenset({"acknowledged", "assigned", "cancelled"}),
    "acknowledged": frozenset({"assigned", "in_progress", "cancelled"}),
    "assigned": frozenset({"in_progress", "cancelled"}),
    "in_progress": frozenset({"resolved", "cancelled"}),
    "resolved": frozenset({"closed", "in_progress"}),
    "closed": frozenset(),
    "cancelled": frozenset(),
}

_FACILITY_ROOM_TO_ACADEMIC_TYPE: dict[str, str] = {
    "classroom": "classroom",
    "lecture_hall": "lecture_hall",
    "laboratory": "laboratory",
    "computer_lab": "laboratory",
    "seminar_room": "seminar_room",
    "auditorium": "auditorium",
    "meeting_room": "seminar_room",
    "library_space": "seminar_room",
    "sports_facility": "auditorium",
    "office": "seminar_room",
    "other": "classroom",
}

_FACILITY_TO_ACADEMIC_STATUS: dict[str, str] = {
    "operational": "active",
    "maintenance": "maintenance",
    "closed": "inactive",
    "decommissioned": "archived",
}


def _extract_pg_detail(exc: DBAPIError) -> tuple[str, str, str]:
    cause = getattr(exc.orig, "__cause__", None)
    constraint = getattr(cause, "constraint_name", None) or getattr(
        exc.orig, "constraint_name", None
    )
    sqlstate = getattr(cause, "sqlstate", None) or getattr(exc.orig, "sqlstate", None)
    msg = str(exc.orig or exc)
    return (
        constraint if isinstance(constraint, str) else "",
        sqlstate if isinstance(sqlstate, str) else "",
        msg,
    )


def _raise_facilities_conflict(exc: DBAPIError, *, fallback_detail: str) -> NoReturn:
    constraint, sqlstate, msg = _extract_pg_detail(exc)
    if sqlstate in {"40P01", "40001"}:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FACILITIES_CONCURRENCY_CONFLICT",
            title="Concurrent Facility Modification",
            detail="A concurrent facility update conflicted with this request. Please retry.",
        ) from exc
    if "uq_fac_campuses_tenant_code" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FACILITIES_CAMPUS_CODE_EXISTS",
            title="Duplicate Campus Code",
            detail="A campus with this code already exists in this institution.",
        ) from exc
    if "uq_fac_bldgs_tenant_campus_code" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FACILITIES_BUILDING_CODE_EXISTS",
            title="Duplicate Building Code",
            detail="A building with this code already exists on this campus.",
        ) from exc
    if "uq_fac_floors_tenant_bldg_code" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FACILITIES_FLOOR_CODE_EXISTS",
            title="Duplicate Floor Code",
            detail="A floor with this code already exists in this building.",
        ) from exc
    if "uq_fac_rooms_tenant_bldg_code" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FACILITIES_ROOM_CODE_EXISTS",
            title="Duplicate Room Code",
            detail="A room with this code already exists in this building.",
        ) from exc
    if "uq_fac_assets_tenant_code" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FACILITIES_ASSET_CODE_EXISTS",
            title="Duplicate Asset Code",
            detail="An asset with this identifier already exists in this institution.",
        ) from exc
    if "uq_fac_mnt_tenant_req_number" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FACILITIES_REQUEST_NUMBER_EXISTS",
            title="Duplicate Maintenance Request Number",
            detail="A maintenance request with this number already exists.",
        ) from exc
    if "uq_academic_rooms_tenant_facility_room" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FACILITIES_ACADEMIC_LINK_EXISTS",
            title="Academic Room Already Linked",
            detail="This facility room is already linked to an academic scheduling room.",
        ) from exc
    if "uq_academic_rooms_tenant_code" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="ACADEMIC_ROOM_CODE_EXISTS",
            title="Duplicate Academic Room Code",
            detail="An academic room with this code already exists; link it instead.",
        ) from exc
    if "FACILITIES_INVALID_MAINTENANCE_TRANSITION" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="FACILITIES_INVALID_MAINTENANCE_TRANSITION",
            title="Invalid Maintenance Transition",
            detail=fallback_detail,
        ) from exc
    if (
        "FACILITIES_HIERARCHY_MISMATCH" in msg
        or "FACILITIES_ACADEMIC_CAPACITY_EXCEEDED" in msg
        or sqlstate == "23503"
        or sqlstate == "23514"
    ):
        raise CampusOSError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="FACILITIES_INVARIANT_VIOLATION",
            title="Facility Reference or Constraint Invalid",
            detail=fallback_detail,
        ) from exc
    raise CampusOSError(
        status_code=status.HTTP_409_CONFLICT,
        code="FACILITIES_CONFLICT",
        title="Facility Constraint Conflict",
        detail=fallback_detail,
    ) from exc


async def _allocate_facility_code(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    counter_type: str,
    prefix: str,
    year: int,
) -> str:
    period_key = str(year)
    seq = (
        await db.execute(
            text(
                "INSERT INTO facility_counters (id, tenant_id, counter_type, period_key, last_seq) "
                "VALUES (gen_random_uuid(), :tid, :ctype, :pkey, 1) "
                "ON CONFLICT (tenant_id, counter_type, period_key) DO UPDATE "
                "SET last_seq = facility_counters.last_seq + 1, updated_at = now() "
                "RETURNING last_seq"
            ),
            {"tid": tenant_id, "ctype": counter_type, "pkey": period_key},
        )
    ).scalar_one()
    return f"{prefix}-{period_key}-{int(seq):06d}"


def _add_facility_audit(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_user_id: UUID | None,
    entity_type: str,
    entity_id: UUID,
    action: str,
    previous_value: dict[str, object] | None = None,
    new_value: dict[str, object] | None = None,
    reason: str | None = None,
) -> None:
    db.add(
        FacilityAuditEvent(
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            previous_value_json=previous_value,
            new_value_json=new_value,
            reason=reason,
            correlation_id=correlation_id_ctx.get(),
        )
    )


class FacilitiesService:
    """Tenant-isolated, role-scoped Campus Facilities & Maintenance service."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db_manager = db_manager

    async def _require_scope(
        self,
        *,
        identity: UserIdentity,
        tenant_id: UUID,
        permission: str,
        department_id: UUID | None = None,
        allow_campus_shared_for_dept: bool = False,
        resource_type: str = "facility",
        resource_id: UUID | None = None,
    ) -> tuple[bool, frozenset[UUID]]:
        scope = resolve_institutional_scope_filter(identity=identity, permission=permission)
        if not scope.has_access:
            await record_authz_denial(
                self._db_manager,
                actor_user_id=identity.user_id,
                tenant_id=tenant_id,
                membership_id=identity.membership_id,
                action=permission,
                resource_type=resource_type,
                resource_id=str(resource_id) if resource_id else None,
                reason=f"Missing permission '{permission}'.",
            )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="FORBIDDEN",
                title="Permission Denied",
                detail=f"Permission '{permission}' is required.",
            )
        if scope.institution_wide:
            return True, frozenset()
        if department_id is None:
            if allow_campus_shared_for_dept:
                return False, scope.department_ids
            await record_authz_denial(
                self._db_manager,
                actor_user_id=identity.user_id,
                tenant_id=tenant_id,
                membership_id=identity.membership_id,
                action=permission,
                resource_type=resource_type,
                resource_id=str(resource_id) if resource_id else None,
                reason="Institution-wide scope required.",
            )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="FORBIDDEN_SCOPE",
                title="Scope Denied",
                detail="This operation requires institution-wide scope.",
            )
        if department_id not in scope.department_ids:
            await record_authz_denial(
                self._db_manager,
                actor_user_id=identity.user_id,
                tenant_id=tenant_id,
                membership_id=identity.membership_id,
                action=permission,
                resource_type=resource_type,
                resource_id=str(resource_id) if resource_id else None,
                reason=f"Resource department {department_id} outside allowed scope.",
            )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="FORBIDDEN_SCOPE",
                title="Department Scope Denied",
                detail="You do not hold scope over this department facility.",
            )
        return False, scope.department_ids

    @staticmethod
    def _has_permission(identity: UserIdentity, permission: str) -> bool:
        return permission in identity.permissions

    # -----------------------------------------------------------------------
    # Campuses
    # -----------------------------------------------------------------------

    async def list_campuses(
        self,
        *,
        tenant_ctx: TenantContext,
        q: str | None = None,
        operational_status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[FacilityCampusItem], int]:
        filters = [FacilityCampus.tenant_id == tenant_ctx.tenant_id]
        if operational_status:
            filters.append(FacilityCampus.operational_status == operational_status)
        if q and q.strip():
            term = f"%{q.strip()}%"
            filters.append(or_(FacilityCampus.code.ilike(term), FacilityCampus.name.ilike(term)))

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            total = (
                await db.execute(select(func.count(FacilityCampus.id)).where(*filters))
            ).scalar_one()
            rows = (
                (
                    await db.execute(
                        select(FacilityCampus)
                        .where(*filters)
                        .order_by(FacilityCampus.name.asc(), FacilityCampus.code.asc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            c_ids = [c.id for c in rows]
            b_counts: dict[UUID, int] = {}
            r_counts: dict[UUID, int] = {}
            if c_ids:
                for cid, cnt in (
                    await db.execute(
                        select(FacilityBuilding.campus_id, func.count(FacilityBuilding.id))
                        .where(
                            FacilityBuilding.tenant_id == tenant_ctx.tenant_id,
                            FacilityBuilding.campus_id.in_(c_ids),
                        )
                        .group_by(FacilityBuilding.campus_id)
                    )
                ).all():
                    b_counts[cid] = int(cnt)
                for cid, cnt in (
                    await db.execute(
                        select(FacilityRoom.campus_id, func.count(FacilityRoom.id))
                        .where(
                            FacilityRoom.tenant_id == tenant_ctx.tenant_id,
                            FacilityRoom.campus_id.in_(c_ids),
                        )
                        .group_by(FacilityRoom.campus_id)
                    )
                ).all():
                    r_counts[cid] = int(cnt)
            return [
                FacilityCampusItem(
                    id=c.id,
                    tenant_id=c.tenant_id,
                    code=c.code,
                    name=c.name,
                    address=c.address,
                    city=c.city,
                    state_region=c.state_region,
                    country_code=c.country_code,
                    postal_code=c.postal_code,
                    location_description=c.location_description,
                    timezone=c.timezone,
                    operational_status=c.operational_status,  # type: ignore[arg-type]
                    contact_name=c.contact_name,
                    contact_email=c.contact_email,
                    contact_phone=c.contact_phone,
                    building_count=b_counts.get(c.id, 0),
                    room_count=r_counts.get(c.id, 0),
                    created_at=c.created_at,
                    updated_at=c.updated_at,
                )
                for c in rows
            ], int(total)

    async def create_campus(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: CampusCreateRequest,
    ) -> FacilityCampusItem:
        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="facilities.campus.manage",
            resource_type="facility_campus",
        )
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            campus = FacilityCampus(
                tenant_id=tenant_ctx.tenant_id,
                code=payload.code,
                name=payload.name,
                address=payload.address,
                city=payload.city,
                state_region=payload.state_region,
                country_code=payload.country_code,
                postal_code=payload.postal_code,
                location_description=payload.location_description,
                timezone=payload.timezone,
                operational_status=payload.operational_status,
                contact_name=payload.contact_name,
                contact_email=payload.contact_email,
                contact_phone=payload.contact_phone,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(campus)
            try:
                await db.flush()
                _add_facility_audit(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="campus",
                    entity_id=campus.id,
                    action="campus_created",
                    new_value={
                        "code": campus.code,
                        "name": campus.name,
                        "operational_status": campus.operational_status,
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                _raise_facilities_conflict(exc, fallback_detail="Could not create campus.")
            await db.refresh(campus)
            return FacilityCampusItem(
                id=campus.id,
                tenant_id=campus.tenant_id,
                code=campus.code,
                name=campus.name,
                address=campus.address,
                city=campus.city,
                state_region=campus.state_region,
                country_code=campus.country_code,
                postal_code=campus.postal_code,
                location_description=campus.location_description,
                timezone=campus.timezone,
                operational_status=campus.operational_status,  # type: ignore[arg-type]
                contact_name=campus.contact_name,
                contact_email=campus.contact_email,
                contact_phone=campus.contact_phone,
                created_at=campus.created_at,
                updated_at=campus.updated_at,
            )

    async def update_campus(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        campus_id: UUID,
        payload: CampusUpdateRequest,
    ) -> FacilityCampusItem:
        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="facilities.campus.manage",
            resource_type="facility_campus",
            resource_id=campus_id,
        )
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            campus = (
                await db.execute(
                    select(FacilityCampus)
                    .where(
                        FacilityCampus.tenant_id == tenant_ctx.tenant_id,
                        FacilityCampus.id == campus_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if campus is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FACILITIES_CAMPUS_NOT_FOUND",
                    title="Campus Not Found",
                    detail="Campus was not found in this institution.",
                )

            fields = payload.model_fields_set
            prev_vals: dict[str, object] = {}
            new_vals: dict[str, object] = {}
            for attr in (
                "name",
                "address",
                "city",
                "state_region",
                "country_code",
                "postal_code",
                "location_description",
                "timezone",
                "operational_status",
                "contact_name",
                "contact_email",
                "contact_phone",
            ):
                if attr not in fields:
                    continue
                val = getattr(payload, attr)
                if attr in ("name", "timezone", "operational_status") and val is None:
                    continue
                old_val = getattr(campus, attr)
                if val != old_val:
                    prev_vals[attr] = old_val
                    new_vals[attr] = val
                    setattr(campus, attr, val)
            campus.updated_by_user_id = identity.user_id

            try:
                if new_vals:
                    _add_facility_audit(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=identity.user_id,
                        entity_type="campus",
                        entity_id=campus.id,
                        action="campus_updated",
                        previous_value=prev_vals,
                        new_value=new_vals,
                    )
                await db.flush()
            except DBAPIError as exc:
                _raise_facilities_conflict(exc, fallback_detail="Could not update campus.")
            await db.refresh(campus)
            items, _ = await self.list_campuses(tenant_ctx=tenant_ctx, q=campus.code, limit=5)
            for item in items:
                if item.id == campus.id:
                    return item
            raise AssertionError("Updated campus missing")

    # -----------------------------------------------------------------------
    # Buildings & Floors
    # -----------------------------------------------------------------------

    async def _build_building_item(
        self, db: AsyncSession, bldg: FacilityBuilding
    ) -> FacilityBuildingItem:
        campus = (
            await db.execute(
                select(FacilityCampus.code, FacilityCampus.name).where(
                    FacilityCampus.tenant_id == bldg.tenant_id,
                    FacilityCampus.id == bldg.campus_id,
                )
            )
        ).one()
        floor_cnt = (
            await db.execute(
                select(func.count(FacilityFloor.id)).where(
                    FacilityFloor.tenant_id == bldg.tenant_id,
                    FacilityFloor.building_id == bldg.id,
                )
            )
        ).scalar_one()
        room_cnt = (
            await db.execute(
                select(func.count(FacilityRoom.id)).where(
                    FacilityRoom.tenant_id == bldg.tenant_id,
                    FacilityRoom.building_id == bldg.id,
                )
            )
        ).scalar_one()
        return FacilityBuildingItem(
            id=bldg.id,
            tenant_id=bldg.tenant_id,
            campus_id=bldg.campus_id,
            campus_code=str(campus[0]),
            campus_name=str(campus[1]),
            code=bldg.code,
            name=bldg.name,
            description=bldg.description,
            total_floors=bldg.total_floors,
            building_type=bldg.building_type,  # type: ignore[arg-type]
            operational_status=bldg.operational_status,  # type: ignore[arg-type]
            contact_name=bldg.contact_name,
            contact_email=bldg.contact_email,
            contact_phone=bldg.contact_phone,
            floor_count=int(floor_cnt),
            room_count=int(room_cnt),
            created_at=bldg.created_at,
            updated_at=bldg.updated_at,
        )

    async def list_buildings(
        self,
        *,
        tenant_ctx: TenantContext,
        campus_id: UUID | None = None,
        building_type: str | None = None,
        operational_status: str | None = None,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[FacilityBuildingItem], int]:
        filters = [FacilityBuilding.tenant_id == tenant_ctx.tenant_id]
        if campus_id is not None:
            filters.append(FacilityBuilding.campus_id == campus_id)
        if building_type:
            filters.append(FacilityBuilding.building_type == building_type)
        if operational_status:
            filters.append(FacilityBuilding.operational_status == operational_status)
        if q and q.strip():
            term = f"%{q.strip()}%"
            filters.append(
                or_(FacilityBuilding.code.ilike(term), FacilityBuilding.name.ilike(term))
            )

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            total = (
                await db.execute(select(func.count(FacilityBuilding.id)).where(*filters))
            ).scalar_one()
            rows = (
                (
                    await db.execute(
                        select(FacilityBuilding)
                        .where(*filters)
                        .order_by(FacilityBuilding.name.asc(), FacilityBuilding.code.asc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            return [await self._build_building_item(db, b) for b in rows], int(total)

    async def create_building(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: BuildingCreateRequest,
    ) -> FacilityBuildingItem:
        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="facilities.building.manage",
            resource_type="facility_building",
        )
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            campus = (
                await db.execute(
                    select(FacilityCampus).where(
                        FacilityCampus.tenant_id == tenant_ctx.tenant_id,
                        FacilityCampus.id == payload.campus_id,
                    )
                )
            ).scalar_one_or_none()
            if campus is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FACILITIES_CAMPUS_NOT_FOUND",
                    title="Campus Not Found",
                    detail="Target campus does not exist in this institution.",
                )

            bldg = FacilityBuilding(
                tenant_id=tenant_ctx.tenant_id,
                campus_id=campus.id,
                code=payload.code,
                name=payload.name,
                description=payload.description,
                total_floors=payload.total_floors,
                building_type=payload.building_type,
                operational_status=payload.operational_status,
                contact_name=payload.contact_name,
                contact_email=payload.contact_email,
                contact_phone=payload.contact_phone,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(bldg)
            try:
                await db.flush()
                _add_facility_audit(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="building",
                    entity_id=bldg.id,
                    action="building_created",
                    new_value={
                        "campus_id": str(bldg.campus_id),
                        "code": bldg.code,
                        "name": bldg.name,
                        "operational_status": bldg.operational_status,
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                _raise_facilities_conflict(exc, fallback_detail="Could not create building.")
            await db.refresh(bldg)
            return await self._build_building_item(db, bldg)

    async def update_building(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        building_id: UUID,
        payload: BuildingUpdateRequest,
    ) -> FacilityBuildingItem:
        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="facilities.building.manage",
            resource_type="facility_building",
            resource_id=building_id,
        )
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            bldg = (
                await db.execute(
                    select(FacilityBuilding)
                    .where(
                        FacilityBuilding.tenant_id == tenant_ctx.tenant_id,
                        FacilityBuilding.id == building_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if bldg is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FACILITIES_BUILDING_NOT_FOUND",
                    title="Building Not Found",
                    detail="Building was not found in this institution.",
                )

            fields = payload.model_fields_set
            prev_vals: dict[str, object] = {}
            new_vals: dict[str, object] = {}
            for attr in (
                "name",
                "description",
                "total_floors",
                "building_type",
                "operational_status",
                "contact_name",
                "contact_email",
                "contact_phone",
            ):
                if attr not in fields:
                    continue
                val = getattr(payload, attr)
                if attr in ("name", "total_floors", "building_type", "operational_status") and (
                    val is None
                ):
                    continue
                old_val = getattr(bldg, attr)
                if val != old_val:
                    prev_vals[attr] = old_val
                    new_vals[attr] = val
                    setattr(bldg, attr, val)
            bldg.updated_by_user_id = identity.user_id

            try:
                if new_vals:
                    _add_facility_audit(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=identity.user_id,
                        entity_type="building",
                        entity_id=bldg.id,
                        action="building_updated",
                        previous_value=prev_vals,
                        new_value=new_vals,
                    )
                await db.flush()
            except DBAPIError as exc:
                _raise_facilities_conflict(exc, fallback_detail="Could not update building.")
            await db.refresh(bldg)
            return await self._build_building_item(db, bldg)

    async def list_floors(
        self,
        *,
        tenant_ctx: TenantContext,
        building_id: UUID,
    ) -> list[FacilityFloorItem]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            bldg = (
                await db.execute(
                    select(FacilityBuilding).where(
                        FacilityBuilding.tenant_id == tenant_ctx.tenant_id,
                        FacilityBuilding.id == building_id,
                    )
                )
            ).scalar_one_or_none()
            if bldg is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FACILITIES_BUILDING_NOT_FOUND",
                    title="Building Not Found",
                    detail="Building was not found in this institution.",
                )
            rows = (
                (
                    await db.execute(
                        select(FacilityFloor)
                        .where(
                            FacilityFloor.tenant_id == tenant_ctx.tenant_id,
                            FacilityFloor.building_id == building_id,
                        )
                        .order_by(FacilityFloor.sort_order.asc(), FacilityFloor.floor_code.asc())
                    )
                )
                .scalars()
                .all()
            )
            f_ids = [f.id for f in rows]
            r_counts: dict[UUID, int] = {}
            if f_ids:
                for fid, cnt in (
                    await db.execute(
                        select(FacilityRoom.floor_id, func.count(FacilityRoom.id))
                        .where(
                            FacilityRoom.tenant_id == tenant_ctx.tenant_id,
                            FacilityRoom.floor_id.in_(f_ids),
                        )
                        .group_by(FacilityRoom.floor_id)
                    )
                ).all():
                    r_counts[fid] = int(cnt)
            return [
                FacilityFloorItem(
                    id=f.id,
                    tenant_id=f.tenant_id,
                    campus_id=f.campus_id,
                    building_id=f.building_id,
                    building_code=bldg.code,
                    building_name=bldg.name,
                    floor_code=f.floor_code,
                    display_name=f.display_name,
                    sort_order=f.sort_order,
                    description=f.description,
                    operational_status=f.operational_status,  # type: ignore[arg-type]
                    room_count=r_counts.get(f.id, 0),
                    created_at=f.created_at,
                    updated_at=f.updated_at,
                )
                for f in rows
            ]

    async def create_floor(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        building_id: UUID,
        payload: FloorCreateRequest,
    ) -> FacilityFloorItem:
        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="facilities.building.manage",
            resource_type="facility_floor",
        )
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            bldg = (
                await db.execute(
                    select(FacilityBuilding).where(
                        FacilityBuilding.tenant_id == tenant_ctx.tenant_id,
                        FacilityBuilding.id == building_id,
                    )
                )
            ).scalar_one_or_none()
            if bldg is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FACILITIES_BUILDING_NOT_FOUND",
                    title="Building Not Found",
                    detail="Building was not found in this institution.",
                )
            floor = FacilityFloor(
                tenant_id=tenant_ctx.tenant_id,
                campus_id=bldg.campus_id,
                building_id=bldg.id,
                floor_code=payload.floor_code,
                display_name=payload.display_name,
                sort_order=payload.sort_order,
                description=payload.description,
                operational_status=payload.operational_status,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(floor)
            try:
                await db.flush()
                _add_facility_audit(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="floor",
                    entity_id=floor.id,
                    action="floor_created",
                    new_value={
                        "building_id": str(bldg.id),
                        "floor_code": floor.floor_code,
                        "display_name": floor.display_name,
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                _raise_facilities_conflict(exc, fallback_detail="Could not create floor.")
            await db.refresh(floor)
            return FacilityFloorItem(
                id=floor.id,
                tenant_id=floor.tenant_id,
                campus_id=floor.campus_id,
                building_id=floor.building_id,
                building_code=bldg.code,
                building_name=bldg.name,
                floor_code=floor.floor_code,
                display_name=floor.display_name,
                sort_order=floor.sort_order,
                description=floor.description,
                operational_status=floor.operational_status,  # type: ignore[arg-type]
                room_count=0,
                created_at=floor.created_at,
                updated_at=floor.updated_at,
            )

    async def update_floor(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        floor_id: UUID,
        payload: FloorUpdateRequest,
    ) -> FacilityFloorItem:
        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="facilities.building.manage",
            resource_type="facility_floor",
            resource_id=floor_id,
        )
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            floor = (
                await db.execute(
                    select(FacilityFloor)
                    .where(
                        FacilityFloor.tenant_id == tenant_ctx.tenant_id,
                        FacilityFloor.id == floor_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if floor is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FACILITIES_FLOOR_NOT_FOUND",
                    title="Floor Not Found",
                    detail="Floor was not found in this institution.",
                )
            fields = payload.model_fields_set
            prev_vals: dict[str, object] = {}
            new_vals: dict[str, object] = {}
            for attr in ("display_name", "sort_order", "description", "operational_status"):
                if attr not in fields:
                    continue
                val = getattr(payload, attr)
                if attr in ("display_name", "sort_order", "operational_status") and val is None:
                    continue
                old_val = getattr(floor, attr)
                if val != old_val:
                    prev_vals[attr] = old_val
                    new_vals[attr] = val
                    setattr(floor, attr, val)
            floor.updated_by_user_id = identity.user_id
            try:
                if new_vals:
                    _add_facility_audit(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=identity.user_id,
                        entity_type="floor",
                        entity_id=floor.id,
                        action="floor_updated",
                        previous_value=prev_vals,
                        new_value=new_vals,
                    )
                await db.flush()
            except DBAPIError as exc:
                _raise_facilities_conflict(exc, fallback_detail="Could not update floor.")
            items = await self.list_floors(tenant_ctx=tenant_ctx, building_id=floor.building_id)
            for item in items:
                if item.id == floor.id:
                    return item
            raise AssertionError("Updated floor missing")

    # -----------------------------------------------------------------------
    # Rooms & Academic Room Integration
    # -----------------------------------------------------------------------

    async def _build_room_item(self, db: AsyncSession, room: FacilityRoom) -> FacilityRoomItem:
        loc_row = (
            await db.execute(
                select(
                    FacilityCampus.code,
                    FacilityCampus.name,
                    FacilityBuilding.code,
                    FacilityBuilding.name,
                    FacilityFloor.floor_code,
                    FacilityFloor.display_name,
                )
                .join(
                    FacilityBuilding,
                    and_(
                        FacilityBuilding.tenant_id == FacilityCampus.tenant_id,
                        FacilityBuilding.campus_id == FacilityCampus.id,
                    ),
                )
                .join(
                    FacilityFloor,
                    and_(
                        FacilityFloor.tenant_id == FacilityBuilding.tenant_id,
                        FacilityFloor.building_id == FacilityBuilding.id,
                    ),
                )
                .where(
                    FacilityCampus.tenant_id == room.tenant_id,
                    FacilityCampus.id == room.campus_id,
                    FacilityBuilding.id == room.building_id,
                    FacilityFloor.id == room.floor_id,
                )
            )
        ).one()
        dept_code: str | None = None
        dept_name: str | None = None
        if room.department_id is not None:
            d_row = (
                await db.execute(
                    select(Department.code, Department.name).where(
                        Department.tenant_id == room.tenant_id,
                        Department.id == room.department_id,
                    )
                )
            ).one_or_none()
            if d_row is not None:
                dept_code, dept_name = str(d_row[0]), str(d_row[1])
        acad_row = (
            await db.execute(
                select(AcademicRoom.id, AcademicRoom.room_code, AcademicRoom.status).where(
                    AcademicRoom.tenant_id == room.tenant_id,
                    AcademicRoom.facility_room_id == room.id,
                )
            )
        ).one_or_none()
        open_mnt_cnt = (
            await db.execute(
                select(func.count(FacilityMaintenanceRequest.id)).where(
                    FacilityMaintenanceRequest.tenant_id == room.tenant_id,
                    FacilityMaintenanceRequest.room_id == room.id,
                    FacilityMaintenanceRequest.status.in_(
                        ("submitted", "acknowledged", "assigned", "in_progress")
                    ),
                )
            )
        ).scalar_one()
        blocking_mnt_cnt = (
            await db.execute(
                select(func.count(FacilityMaintenanceRequest.id)).where(
                    FacilityMaintenanceRequest.tenant_id == room.tenant_id,
                    FacilityMaintenanceRequest.room_id == room.id,
                    FacilityMaintenanceRequest.blocks_scheduling.is_(True),
                    FacilityMaintenanceRequest.status.in_(
                        ("submitted", "acknowledged", "assigned", "in_progress")
                    ),
                )
            )
        ).scalar_one()
        asset_cnt = (
            await db.execute(
                select(func.count(FacilityAsset.id)).where(
                    FacilityAsset.tenant_id == room.tenant_id,
                    FacilityAsset.room_id == room.id,
                )
            )
        ).scalar_one()
        return FacilityRoomItem(
            id=room.id,
            tenant_id=room.tenant_id,
            campus_id=room.campus_id,
            campus_code=str(loc_row[0]),
            campus_name=str(loc_row[1]),
            building_id=room.building_id,
            building_code=str(loc_row[2]),
            building_name=str(loc_row[3]),
            floor_id=room.floor_id,
            floor_code=str(loc_row[4]),
            floor_name=str(loc_row[5]),
            department_id=room.department_id,
            department_code=dept_code,
            department_name=dept_name,
            room_code=room.room_code,
            room_name=room.room_name,
            room_type=room.room_type,  # type: ignore[arg-type]
            capacity=room.capacity,
            operational_status=room.operational_status,  # type: ignore[arg-type]
            is_accessible=room.is_accessible,
            accessibility_notes=room.accessibility_notes,
            description=room.description,
            notes=room.notes,
            linked_academic_room_id=acad_row[0] if acad_row else None,
            linked_academic_room_code=str(acad_row[1]) if acad_row else None,
            linked_academic_room_status=str(acad_row[2]) if acad_row else None,
            active_blocking_maintenance_count=int(blocking_mnt_cnt),
            open_maintenance_count=int(open_mnt_cnt),
            asset_count=int(asset_cnt),
            created_at=room.created_at,
            updated_at=room.updated_at,
        )

    async def _validate_department(
        self, db: AsyncSession, *, tenant_id: UUID, department_id: UUID
    ) -> Department:
        dept = (
            await db.execute(
                select(Department).where(
                    Department.tenant_id == tenant_id,
                    Department.id == department_id,
                    Department.status == "active",
                )
            )
        ).scalar_one_or_none()
        if dept is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="DEPARTMENT_NOT_FOUND",
                title="Department Not Found",
                detail="Referenced department was not found or is inactive.",
            )
        return dept

    async def list_rooms(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        campus_id: UUID | None = None,
        building_id: UUID | None = None,
        floor_id: UUID | None = None,
        department_id: UUID | None = None,
        room_type: str | None = None,
        operational_status: str | None = None,
        linked_only: bool | None = None,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[FacilityRoomItem], int]:
        inst_wide, dept_ids = await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="facilities.room.view",
            department_id=department_id,
            allow_campus_shared_for_dept=True,
            resource_type="facility_room",
        )
        filters = [FacilityRoom.tenant_id == tenant_ctx.tenant_id]
        if not inst_wide:
            filters.append(
                or_(
                    FacilityRoom.department_id.is_(None),
                    FacilityRoom.department_id.in_(dept_ids) if dept_ids else False,
                )
            )
        if campus_id is not None:
            filters.append(FacilityRoom.campus_id == campus_id)
        if building_id is not None:
            filters.append(FacilityRoom.building_id == building_id)
        if floor_id is not None:
            filters.append(FacilityRoom.floor_id == floor_id)
        if department_id is not None:
            filters.append(FacilityRoom.department_id == department_id)
        if room_type:
            filters.append(FacilityRoom.room_type == room_type)
        if operational_status:
            filters.append(FacilityRoom.operational_status == operational_status)
        if q and q.strip():
            term = f"%{q.strip()}%"
            filters.append(
                or_(FacilityRoom.room_code.ilike(term), FacilityRoom.room_name.ilike(term))
            )

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            stmt = select(FacilityRoom).where(*filters)
            if linked_only is True:
                stmt = stmt.join(
                    AcademicRoom,
                    and_(
                        AcademicRoom.tenant_id == FacilityRoom.tenant_id,
                        AcademicRoom.facility_room_id == FacilityRoom.id,
                    ),
                )
            elif linked_only is False:
                stmt = stmt.outerjoin(
                    AcademicRoom,
                    and_(
                        AcademicRoom.tenant_id == FacilityRoom.tenant_id,
                        AcademicRoom.facility_room_id == FacilityRoom.id,
                    ),
                ).where(AcademicRoom.id.is_(None))
            total = (
                await db.execute(select(func.count()).select_from(stmt.subquery()))
            ).scalar_one()
            rows = (
                (
                    await db.execute(
                        stmt.order_by(FacilityRoom.room_code.asc(), FacilityRoom.room_name.asc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            return [await self._build_room_item(db, r) for r in rows], int(total)

    async def get_room(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        room_id: UUID,
    ) -> FacilityRoomItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            room = (
                await db.execute(
                    select(FacilityRoom).where(
                        FacilityRoom.tenant_id == tenant_ctx.tenant_id,
                        FacilityRoom.id == room_id,
                    )
                )
            ).scalar_one_or_none()
            if room is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FACILITIES_ROOM_NOT_FOUND",
                    title="Room Not Found",
                    detail="Facility room was not found in this institution.",
                )
            await self._require_scope(
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="facilities.room.view",
                department_id=room.department_id,
                allow_campus_shared_for_dept=True,
                resource_type="facility_room",
                resource_id=room.id,
            )
            return await self._build_room_item(db, room)

    async def create_room(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: FacilityRoomCreateRequest,
    ) -> FacilityRoomItem:
        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="facilities.room.manage",
            department_id=payload.department_id,
            allow_campus_shared_for_dept=False,
            resource_type="facility_room",
        )
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            floor = (
                await db.execute(
                    select(FacilityFloor).where(
                        FacilityFloor.tenant_id == tenant_ctx.tenant_id,
                        FacilityFloor.id == payload.floor_id,
                    )
                )
            ).scalar_one_or_none()
            if floor is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FACILITIES_FLOOR_NOT_FOUND",
                    title="Floor Not Found",
                    detail="Referenced floor was not found in this institution.",
                )
            bldg = (
                await db.execute(
                    select(FacilityBuilding).where(
                        FacilityBuilding.tenant_id == tenant_ctx.tenant_id,
                        FacilityBuilding.id == floor.building_id,
                    )
                )
            ).scalar_one()
            if payload.department_id is not None:
                await self._validate_department(
                    db, tenant_id=tenant_ctx.tenant_id, department_id=payload.department_id
                )

            if payload.link_academic_room_id is not None:
                await acquire_academic_room_link_advisory_lock(
                    db, academic_room_id=payload.link_academic_room_id, exclusive=True
                )

            room = FacilityRoom(
                tenant_id=tenant_ctx.tenant_id,
                campus_id=floor.campus_id,
                building_id=floor.building_id,
                floor_id=floor.id,
                department_id=payload.department_id,
                room_code=payload.room_code,
                room_name=payload.room_name,
                room_type=payload.room_type,
                capacity=payload.capacity,
                operational_status=payload.operational_status,
                is_accessible=payload.is_accessible,
                accessibility_notes=payload.accessibility_notes,
                description=payload.description,
                notes=payload.notes,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(room)
            try:
                await db.flush()
                if payload.link_academic_room_id is not None:
                    await self._attach_existing_academic_room(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=identity.user_id,
                        fac_room=room,
                        bldg_name=bldg.name,
                        academic_room_id=payload.link_academic_room_id,
                    )
                elif payload.register_for_academics:
                    await self._create_linked_academic_room(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=identity.user_id,
                        fac_room=room,
                        bldg_name=bldg.name,
                    )
                _add_facility_audit(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="room",
                    entity_id=room.id,
                    action="room_created",
                    new_value={
                        "room_code": room.room_code,
                        "capacity": room.capacity,
                        "operational_status": room.operational_status,
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                _raise_facilities_conflict(exc, fallback_detail="Could not create facility room.")
            await db.refresh(room)
            return await self._build_room_item(db, room)

    async def _attach_existing_academic_room(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        actor_user_id: UUID,
        fac_room: FacilityRoom,
        bldg_name: str,
        academic_room_id: UUID,
    ) -> AcademicRoom:
        if fac_room.capacity > 5000:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="FACILITIES_ACADEMIC_CAPACITY_EXCEEDED",
                title="Capacity Exceeds Academic Limit",
                detail="Rooms linked to academic scheduling cannot exceed capacity 5000.",
            )
        acad_room = (
            await db.execute(
                select(AcademicRoom)
                .where(
                    AcademicRoom.tenant_id == tenant_id,
                    AcademicRoom.id == academic_room_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if acad_room is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="ROOM_NOT_FOUND",
                title="Academic Room Not Found",
                detail="Referenced academic room was not found in this institution.",
            )
        if acad_room.facility_room_id is not None and acad_room.facility_room_id != fac_room.id:
            raise CampusOSError(
                status_code=status.HTTP_409_CONFLICT,
                code="FACILITIES_ACADEMIC_LINK_EXISTS",
                title="Academic Room Already Linked",
                detail=(
                    f"Academic room '{acad_room.room_code}' is already linked to another "
                    "canonical facility room."
                ),
            )
        acad_room.facility_room_id = fac_room.id
        acad_room.capacity = fac_room.capacity
        acad_room.room_name = fac_room.room_name
        acad_room.room_type = _FACILITY_ROOM_TO_ACADEMIC_TYPE.get(fac_room.room_type, "classroom")
        acad_room.department_id = fac_room.department_id
        acad_room.building = bldg_name[:120]
        acad_room.status = _FACILITY_TO_ACADEMIC_STATUS[fac_room.operational_status]
        acad_room.updated_by_user_id = actor_user_id
        _add_facility_audit(
            db,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            entity_type="academic_room_link",
            entity_id=fac_room.id,
            action="academic_room_linked",
            new_value={
                "academic_room_id": str(acad_room.id),
                "academic_room_code": acad_room.room_code,
                "facility_room_code": fac_room.room_code,
            },
        )
        return acad_room

    async def _create_linked_academic_room(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        actor_user_id: UUID,
        fac_room: FacilityRoom,
        bldg_name: str,
    ) -> AcademicRoom:
        if fac_room.capacity > 5000:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="FACILITIES_ACADEMIC_CAPACITY_EXCEEDED",
                title="Capacity Exceeds Academic Limit",
                detail="Rooms linked to academic scheduling cannot exceed capacity 5000.",
            )
        acad_room = AcademicRoom(
            tenant_id=tenant_id,
            department_id=fac_room.department_id,
            facility_room_id=fac_room.id,
            room_code=fac_room.room_code,
            room_name=fac_room.room_name,
            building=bldg_name[:120],
            capacity=fac_room.capacity,
            room_type=_FACILITY_ROOM_TO_ACADEMIC_TYPE.get(fac_room.room_type, "classroom"),
            status=_FACILITY_TO_ACADEMIC_STATUS[fac_room.operational_status],
            created_by_user_id=actor_user_id,
            updated_by_user_id=actor_user_id,
        )
        db.add(acad_room)
        await db.flush()
        _add_facility_audit(
            db,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            entity_type="academic_room_link",
            entity_id=fac_room.id,
            action="academic_room_provisioned",
            new_value={
                "academic_room_id": str(acad_room.id),
                "academic_room_code": acad_room.room_code,
            },
        )
        return acad_room

    async def update_room(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        room_id: UUID,
        payload: FacilityRoomUpdateRequest,
    ) -> FacilityRoomItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            # Canonical lock order: facility_rooms (FOR UPDATE) -> academic_rooms (sync trigger)
            room = (
                await db.execute(
                    select(FacilityRoom)
                    .where(
                        FacilityRoom.tenant_id == tenant_ctx.tenant_id,
                        FacilityRoom.id == room_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if room is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FACILITIES_ROOM_NOT_FOUND",
                    title="Room Not Found",
                    detail="Facility room was not found in this institution.",
                )
            await self._require_scope(
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="facilities.room.manage",
                department_id=room.department_id,
                allow_campus_shared_for_dept=False,
                resource_type="facility_room",
                resource_id=room.id,
            )

            fields = payload.model_fields_set
            prev_vals: dict[str, object] = {}
            new_vals: dict[str, object] = {}
            if "department_id" in fields and payload.department_id != room.department_id:
                if payload.department_id is not None:
                    await self._validate_department(
                        db, tenant_id=tenant_ctx.tenant_id, department_id=payload.department_id
                    )
                prev_vals["department_id"] = str(room.department_id) if room.department_id else None
                new_vals["department_id"] = (
                    str(payload.department_id) if payload.department_id else None
                )
                room.department_id = payload.department_id

            for attr in (
                "room_name",
                "room_type",
                "capacity",
                "operational_status",
                "is_accessible",
                "accessibility_notes",
                "description",
                "notes",
            ):
                if attr not in fields:
                    continue
                val = getattr(payload, attr)
                if (
                    attr
                    in ("room_name", "room_type", "capacity", "operational_status", "is_accessible")
                    and val is None
                ):
                    continue
                old_val = getattr(room, attr)
                if val != old_val:
                    prev_vals[attr] = old_val
                    new_vals[attr] = val
                    setattr(room, attr, val)

            room.updated_by_user_id = identity.user_id
            try:
                if new_vals:
                    _add_facility_audit(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=identity.user_id,
                        entity_type="room",
                        entity_id=room.id,
                        action="room_updated",
                        previous_value=prev_vals,
                        new_value=new_vals,
                    )
                await db.flush()
            except DBAPIError as exc:
                _raise_facilities_conflict(exc, fallback_detail="Could not update facility room.")
            await db.refresh(room)
            return await self._build_room_item(db, room)

    async def transition_room_status(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        room_id: UUID,
        payload: FacilityRoomStatusRequest,
    ) -> FacilityRoomItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            room = (
                await db.execute(
                    select(FacilityRoom)
                    .where(
                        FacilityRoom.tenant_id == tenant_ctx.tenant_id,
                        FacilityRoom.id == room_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if room is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FACILITIES_ROOM_NOT_FOUND",
                    title="Room Not Found",
                    detail="Facility room was not found in this institution.",
                )
            await self._require_scope(
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="facilities.room.manage",
                department_id=room.department_id,
                allow_campus_shared_for_dept=False,
                resource_type="facility_room",
                resource_id=room.id,
            )
            old_status = room.operational_status
            if payload.operational_status != old_status:
                room.operational_status = payload.operational_status
                room.updated_by_user_id = identity.user_id
                try:
                    _add_facility_audit(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=identity.user_id,
                        entity_type="room",
                        entity_id=room.id,
                        action="room_status_changed",
                        previous_value={"operational_status": old_status},
                        new_value={"operational_status": payload.operational_status},
                        reason=payload.reason,
                    )
                    await db.flush()
                except DBAPIError as exc:
                    _raise_facilities_conflict(
                        exc, fallback_detail="Could not update room operational status."
                    )
            await db.refresh(room)
            return await self._build_room_item(db, room)

    async def link_academic_room(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        room_id: UUID,
        payload: LinkAcademicRoomRequest,
    ) -> FacilityRoomItem:
        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="facilities.room.manage",
            resource_type="facility_room",
            resource_id=room_id,
        )
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            if payload.academic_room_id is not None:
                await acquire_academic_room_link_advisory_lock(
                    db, academic_room_id=payload.academic_room_id, exclusive=True
                )
            room = (
                await db.execute(
                    select(FacilityRoom)
                    .where(
                        FacilityRoom.tenant_id == tenant_ctx.tenant_id,
                        FacilityRoom.id == room_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if room is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FACILITIES_ROOM_NOT_FOUND",
                    title="Room Not Found",
                    detail="Facility room was not found in this institution.",
                )
            bldg = (
                await db.execute(
                    select(FacilityBuilding).where(
                        FacilityBuilding.tenant_id == tenant_ctx.tenant_id,
                        FacilityBuilding.id == room.building_id,
                    )
                )
            ).scalar_one()

            existing_link = (
                await db.execute(
                    select(AcademicRoom)
                    .where(
                        AcademicRoom.tenant_id == tenant_ctx.tenant_id,
                        AcademicRoom.facility_room_id == room.id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if existing_link is not None and (
                payload.create_if_unlinked or existing_link.id != payload.academic_room_id
            ):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="FACILITIES_ACADEMIC_LINK_EXISTS",
                    title="Facility Room Already Linked",
                    detail=(
                        f"Facility room '{room.room_code}' is already linked to academic room "
                        f"'{existing_link.room_code}'."
                    ),
                )

            try:
                if payload.academic_room_id is not None:
                    await self._attach_existing_academic_room(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=identity.user_id,
                        fac_room=room,
                        bldg_name=bldg.name,
                        academic_room_id=payload.academic_room_id,
                    )
                elif payload.create_if_unlinked and existing_link is None:
                    await self._create_linked_academic_room(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=identity.user_id,
                        fac_room=room,
                        bldg_name=bldg.name,
                    )
                await db.flush()
            except DBAPIError as exc:
                _raise_facilities_conflict(exc, fallback_detail="Could not link academic room.")
            await db.refresh(room)
            return await self._build_room_item(db, room)

    async def list_unlinked_academic_rooms(
        self,
        *,
        tenant_ctx: TenantContext,
    ) -> list[UnlinkedAcademicRoomItem]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            rows = (
                (
                    await db.execute(
                        select(AcademicRoom)
                        .where(
                            AcademicRoom.tenant_id == tenant_ctx.tenant_id,
                            AcademicRoom.facility_room_id.is_(None),
                        )
                        .order_by(AcademicRoom.room_code.asc())
                    )
                )
                .scalars()
                .all()
            )
            return [
                UnlinkedAcademicRoomItem(
                    id=r.id,
                    room_code=r.room_code,
                    room_name=r.room_name,
                    building=r.building,
                    room_type=r.room_type,
                    capacity=r.capacity,
                    status=r.status,
                    department_id=r.department_id,
                )
                for r in rows
            ]

    async def get_room_maintenance_impact(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        room_id: UUID,
        window_start: datetime | None = None,
        window_end: datetime | None = None,
    ) -> MaintenanceImpactResponse:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            room = (
                await db.execute(
                    select(FacilityRoom).where(
                        FacilityRoom.tenant_id == tenant_ctx.tenant_id,
                        FacilityRoom.id == room_id,
                    )
                )
            ).scalar_one_or_none()
            if room is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FACILITIES_ROOM_NOT_FOUND",
                    title="Room Not Found",
                    detail="Facility room was not found in this institution.",
                )
            await self._require_scope(
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="facilities.room.view",
                department_id=room.department_id,
                allow_campus_shared_for_dept=True,
                resource_type="facility_room",
                resource_id=room.id,
            )

            acad_room_id = (
                await db.execute(
                    select(AcademicRoom.id).where(
                        AcademicRoom.tenant_id == tenant_ctx.tenant_id,
                        AcademicRoom.facility_room_id == room.id,
                    )
                )
            ).scalar_one_or_none()

            tt_impacts, ex_impacts = await compute_room_schedule_impact(
                db,
                tenant_id=tenant_ctx.tenant_id,
                academic_room_id=acad_room_id,
                window_start=window_start,
                window_end=window_end,
            )

            blocking_reqs = (
                (
                    await db.execute(
                        select(FacilityMaintenanceRequest)
                        .where(
                            FacilityMaintenanceRequest.tenant_id == tenant_ctx.tenant_id,
                            FacilityMaintenanceRequest.room_id == room.id,
                            FacilityMaintenanceRequest.blocks_scheduling.is_(True),
                            FacilityMaintenanceRequest.status.in_(
                                ("submitted", "acknowledged", "assigned", "in_progress")
                            ),
                        )
                        .order_by(FacilityMaintenanceRequest.created_at.desc())
                    )
                )
                .scalars()
                .all()
            )
            blocking_items = [await self._build_maintenance_item(db, r) for r in blocking_reqs]

            unavailable_reason: str | None = None
            available = room.operational_status == "operational" and len(blocking_items) == 0
            if room.operational_status != "operational":
                unavailable_reason = f"Room operational status is '{room.operational_status}'."
            elif blocking_items:
                unavailable_reason = (
                    f"{len(blocking_items)} active blocking maintenance "
                    "request(s) target this room."
                )

            return MaintenanceImpactResponse(
                facility_room_id=room.id,
                linked_academic_room_id=acad_room_id,
                room_code=room.room_code,
                operational_status=room.operational_status,  # type: ignore[arg-type]
                scheduling_available=available,
                unavailable_reason=unavailable_reason,
                impacted_timetable_sessions=tt_impacts,
                impacted_examination_sessions=ex_impacts,
                active_blocking_maintenance=blocking_items,
            )

    # -----------------------------------------------------------------------
    # Assets & Equipment
    # -----------------------------------------------------------------------

    async def _build_asset_item(self, db: AsyncSession, asset: FacilityAsset) -> FacilityAssetItem:
        campus = (
            await db.execute(
                select(FacilityCampus.code, FacilityCampus.name).where(
                    FacilityCampus.tenant_id == asset.tenant_id,
                    FacilityCampus.id == asset.campus_id,
                )
            )
        ).one()
        b_code: str | None = None
        b_name: str | None = None
        if asset.building_id is not None:
            b_row = (
                await db.execute(
                    select(FacilityBuilding.code, FacilityBuilding.name).where(
                        FacilityBuilding.tenant_id == asset.tenant_id,
                        FacilityBuilding.id == asset.building_id,
                    )
                )
            ).one_or_none()
            if b_row:
                b_code, b_name = str(b_row[0]), str(b_row[1])
        r_code: str | None = None
        r_name: str | None = None
        if asset.room_id is not None:
            r_row = (
                await db.execute(
                    select(FacilityRoom.room_code, FacilityRoom.room_name).where(
                        FacilityRoom.tenant_id == asset.tenant_id,
                        FacilityRoom.id == asset.room_id,
                    )
                )
            ).one_or_none()
            if r_row:
                r_code, r_name = str(r_row[0]), str(r_row[1])
        return FacilityAssetItem(
            id=asset.id,
            tenant_id=asset.tenant_id,
            campus_id=asset.campus_id,
            campus_code=str(campus[0]),
            campus_name=str(campus[1]),
            building_id=asset.building_id,
            building_code=b_code,
            building_name=b_name,
            room_id=asset.room_id,
            room_code=r_code,
            room_name=r_name,
            asset_code=asset.asset_code,
            name=asset.name,
            category=asset.category,  # type: ignore[arg-type]
            manufacturer=asset.manufacturer,
            model_number=asset.model_number,
            serial_number=asset.serial_number,
            installation_date=asset.installation_date,
            operational_status=asset.operational_status,  # type: ignore[arg-type]
            notes=asset.notes,
            created_at=asset.created_at,
            updated_at=asset.updated_at,
        )

    async def list_assets(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        campus_id: UUID | None = None,
        building_id: UUID | None = None,
        room_id: UUID | None = None,
        category: str | None = None,
        operational_status: str | None = None,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[FacilityAssetItem], int]:
        inst_wide, dept_ids = await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="facilities.asset.view",
            allow_campus_shared_for_dept=True,
            resource_type="facility_asset",
        )
        filters = [FacilityAsset.tenant_id == tenant_ctx.tenant_id]
        if campus_id is not None:
            filters.append(FacilityAsset.campus_id == campus_id)
        if building_id is not None:
            filters.append(FacilityAsset.building_id == building_id)
        if room_id is not None:
            filters.append(FacilityAsset.room_id == room_id)
        if category:
            filters.append(FacilityAsset.category == category)
        if operational_status:
            filters.append(FacilityAsset.operational_status == operational_status)
        if q and q.strip():
            term = f"%{q.strip()}%"
            filters.append(
                or_(
                    FacilityAsset.asset_code.ilike(term),
                    FacilityAsset.name.ilike(term),
                    FacilityAsset.serial_number.ilike(term),
                )
            )

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            stmt = select(FacilityAsset).outerjoin(
                FacilityRoom,
                and_(
                    FacilityRoom.tenant_id == FacilityAsset.tenant_id,
                    FacilityRoom.id == FacilityAsset.room_id,
                ),
            )
            if not inst_wide:
                filters.append(
                    or_(
                        FacilityAsset.room_id.is_(None),
                        FacilityRoom.department_id.is_(None),
                        FacilityRoom.department_id.in_(dept_ids) if dept_ids else False,
                    )
                )
            stmt = stmt.where(*filters)
            total = (
                await db.execute(select(func.count()).select_from(stmt.subquery()))
            ).scalar_one()
            rows = (
                (
                    await db.execute(
                        stmt.order_by(FacilityAsset.asset_code.asc()).limit(limit).offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            return [await self._build_asset_item(db, a) for a in rows], int(total)

    async def create_asset(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: FacilityAssetCreateRequest,
    ) -> FacilityAssetItem:
        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="facilities.asset.manage",
            resource_type="facility_asset",
        )
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            campus = (
                await db.execute(
                    select(FacilityCampus.id).where(
                        FacilityCampus.tenant_id == tenant_ctx.tenant_id,
                        FacilityCampus.id == payload.campus_id,
                    )
                )
            ).scalar_one_or_none()
            if campus is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FACILITIES_CAMPUS_NOT_FOUND",
                    title="Campus Not Found",
                    detail="Referenced campus was not found in this institution.",
                )
            if payload.building_id is not None:
                b_ok = (
                    await db.execute(
                        select(FacilityBuilding.id).where(
                            FacilityBuilding.tenant_id == tenant_ctx.tenant_id,
                            FacilityBuilding.campus_id == payload.campus_id,
                            FacilityBuilding.id == payload.building_id,
                        )
                    )
                ).scalar_one_or_none()
                if b_ok is None:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        code="FACILITIES_HIERARCHY_MISMATCH",
                        title="Building Campus Mismatch",
                        detail="Referenced building does not belong to the specified campus.",
                    )
            if payload.room_id is not None:
                r_ok = (
                    await db.execute(
                        select(FacilityRoom.id).where(
                            FacilityRoom.tenant_id == tenant_ctx.tenant_id,
                            FacilityRoom.campus_id == payload.campus_id,
                            FacilityRoom.building_id == payload.building_id,
                            FacilityRoom.id == payload.room_id,
                        )
                    )
                ).scalar_one_or_none()
                if r_ok is None:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        code="FACILITIES_HIERARCHY_MISMATCH",
                        title="Room Location Mismatch",
                        detail=(
                            "Referenced room does not belong to the specified building and campus."
                        ),
                    )

            code_year = (payload.installation_date or datetime.now(UTC).date()).year
            asset_code = payload.asset_code or await _allocate_facility_code(
                db,
                tenant_id=tenant_ctx.tenant_id,
                counter_type="asset",
                prefix="AST",
                year=code_year,
            )
            asset = FacilityAsset(
                tenant_id=tenant_ctx.tenant_id,
                campus_id=payload.campus_id,
                building_id=payload.building_id,
                room_id=payload.room_id,
                asset_code=asset_code,
                name=payload.name,
                category=payload.category,
                manufacturer=payload.manufacturer,
                model_number=payload.model_number,
                serial_number=payload.serial_number,
                installation_date=payload.installation_date,
                operational_status=payload.operational_status,
                notes=payload.notes,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(asset)
            try:
                await db.flush()
                _add_facility_audit(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="asset",
                    entity_id=asset.id,
                    action="asset_created",
                    new_value={
                        "asset_code": asset.asset_code,
                        "category": asset.category,
                        "operational_status": asset.operational_status,
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                _raise_facilities_conflict(
                    exc, fallback_detail="Could not register facility asset."
                )
            await db.refresh(asset)
            return await self._build_asset_item(db, asset)

    async def update_asset(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        asset_id: UUID,
        payload: FacilityAssetUpdateRequest,
    ) -> FacilityAssetItem:
        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="facilities.asset.manage",
            resource_type="facility_asset",
            resource_id=asset_id,
        )
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            asset = (
                await db.execute(
                    select(FacilityAsset)
                    .where(
                        FacilityAsset.tenant_id == tenant_ctx.tenant_id,
                        FacilityAsset.id == asset_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if asset is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FACILITIES_ASSET_NOT_FOUND",
                    title="Asset Not Found",
                    detail="Facility asset was not found in this institution.",
                )

            fields = payload.model_fields_set
            prev_vals: dict[str, object] = {}
            new_vals: dict[str, object] = {}
            next_bldg = payload.building_id if "building_id" in fields else asset.building_id
            next_room = payload.room_id if "room_id" in fields else asset.room_id
            if next_room is not None and next_bldg is None:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="FACILITIES_HIERARCHY_MISMATCH",
                    title="Invalid Asset Location",
                    detail="building_id is required when assigning an asset to a room.",
                )
            if next_bldg != asset.building_id:
                prev_vals["building_id"] = str(asset.building_id) if asset.building_id else None
                new_vals["building_id"] = str(next_bldg) if next_bldg else None
                asset.building_id = next_bldg
            if next_room != asset.room_id:
                prev_vals["room_id"] = str(asset.room_id) if asset.room_id else None
                new_vals["room_id"] = str(next_room) if next_room else None
                asset.room_id = next_room

            for attr in (
                "name",
                "category",
                "manufacturer",
                "model_number",
                "serial_number",
                "installation_date",
                "operational_status",
                "notes",
            ):
                if attr not in fields:
                    continue
                val = getattr(payload, attr)
                if attr in ("name", "category", "operational_status") and val is None:
                    continue
                old_val = getattr(asset, attr)
                if val != old_val:
                    if attr != "notes":
                        prev_vals[attr] = (
                            old_val.isoformat() if hasattr(old_val, "isoformat") else old_val
                        )
                        new_vals[attr] = val.isoformat() if hasattr(val, "isoformat") else val
                    else:
                        prev_vals[attr] = "[updated]" if old_val else None
                        new_vals[attr] = "[updated]" if val else None
                    setattr(asset, attr, val)
            asset.updated_by_user_id = identity.user_id

            try:
                if new_vals:
                    _add_facility_audit(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=identity.user_id,
                        entity_type="asset",
                        entity_id=asset.id,
                        action="asset_updated",
                        previous_value=prev_vals,
                        new_value=new_vals,
                    )
                await db.flush()
            except DBAPIError as exc:
                _raise_facilities_conflict(exc, fallback_detail="Could not update facility asset.")
            await db.refresh(asset)
            return await self._build_asset_item(db, asset)

    # -----------------------------------------------------------------------
    # Maintenance Requests & Work-Order Lifecycle
    # -----------------------------------------------------------------------

    async def _build_maintenance_item(
        self, db: AsyncSession, req: FacilityMaintenanceRequest
    ) -> MaintenanceRequestItem:
        campus = (
            await db.execute(
                select(FacilityCampus.code, FacilityCampus.name).where(
                    FacilityCampus.tenant_id == req.tenant_id,
                    FacilityCampus.id == req.campus_id,
                )
            )
        ).one()
        b_code: str | None = None
        b_name: str | None = None
        if req.building_id is not None:
            b_row = (
                await db.execute(
                    select(FacilityBuilding.code, FacilityBuilding.name).where(
                        FacilityBuilding.tenant_id == req.tenant_id,
                        FacilityBuilding.id == req.building_id,
                    )
                )
            ).one_or_none()
            if b_row:
                b_code, b_name = str(b_row[0]), str(b_row[1])
        r_code: str | None = None
        r_name: str | None = None
        if req.room_id is not None:
            r_row = (
                await db.execute(
                    select(FacilityRoom.room_code, FacilityRoom.room_name).where(
                        FacilityRoom.tenant_id == req.tenant_id,
                        FacilityRoom.id == req.room_id,
                    )
                )
            ).one_or_none()
            if r_row:
                r_code, r_name = str(r_row[0]), str(r_row[1])
        a_code: str | None = None
        a_name: str | None = None
        if req.asset_id is not None:
            a_row = (
                await db.execute(
                    select(FacilityAsset.asset_code, FacilityAsset.name).where(
                        FacilityAsset.tenant_id == req.tenant_id,
                        FacilityAsset.id == req.asset_id,
                    )
                )
            ).one_or_none()
            if a_row:
                a_code, a_name = str(a_row[0]), str(a_row[1])

        rep_name = (
            await db.execute(select(User.full_name).where(User.id == req.reported_by_user_id))
        ).scalar_one_or_none()
        asg_name: str | None = None
        if req.assigned_to_user_id is not None:
            asg_name = (
                await db.execute(select(User.full_name).where(User.id == req.assigned_to_user_id))
            ).scalar_one_or_none()

        return MaintenanceRequestItem(
            id=req.id,
            tenant_id=req.tenant_id,
            request_number=req.request_number,
            campus_id=req.campus_id,
            campus_code=str(campus[0]),
            campus_name=str(campus[1]),
            building_id=req.building_id,
            building_code=b_code,
            building_name=b_name,
            room_id=req.room_id,
            room_code=r_code,
            room_name=r_name,
            asset_id=req.asset_id,
            asset_code=a_code,
            asset_name=a_name,
            category=req.category,  # type: ignore[arg-type]
            priority=req.priority,  # type: ignore[arg-type]
            title=req.title,
            description=req.description,
            blocks_scheduling=req.blocks_scheduling,
            maintenance_start_at=req.maintenance_start_at,
            maintenance_end_at=req.maintenance_end_at,
            status=req.status,  # type: ignore[arg-type]
            reported_by_user_id=req.reported_by_user_id,
            reported_by_name=str(rep_name) if rep_name else None,
            assigned_to_user_id=req.assigned_to_user_id,
            assigned_to_name=str(asg_name) if asg_name else None,
            acknowledged_at=req.acknowledged_at,
            assigned_at=req.assigned_at,
            started_at=req.started_at,
            resolved_at=req.resolved_at,
            closed_at=req.closed_at,
            cancelled_at=req.cancelled_at,
            resolution_notes=req.resolution_notes,
            created_at=req.created_at,
            updated_at=req.updated_at,
        )

    async def _list_maintenance_history_rows(
        self, db: AsyncSession, *, tenant_id: UUID, request_id: UUID
    ) -> list[MaintenanceHistoryItem]:
        rows = (
            (
                await db.execute(
                    select(FacilityMaintenanceHistory)
                    .where(
                        FacilityMaintenanceHistory.tenant_id == tenant_id,
                        FacilityMaintenanceHistory.maintenance_request_id == request_id,
                    )
                    .order_by(
                        FacilityMaintenanceHistory.created_at.desc(),
                        FacilityMaintenanceHistory.id.desc(),
                    )
                )
            )
            .scalars()
            .all()
        )
        user_ids = {
            uid for h in rows for uid in (h.actor_user_id, h.assigned_to_user_id) if uid is not None
        }
        names: dict[UUID, str] = {}
        if user_ids:
            for uid, fn in (
                await db.execute(select(User.id, User.full_name).where(User.id.in_(user_ids)))
            ).all():
                names[uid] = str(fn)
        return [
            MaintenanceHistoryItem(
                id=h.id,
                maintenance_request_id=h.maintenance_request_id,
                event_type=h.event_type,  # type: ignore[arg-type]
                from_status=h.from_status,  # type: ignore[arg-type]
                to_status=h.to_status,  # type: ignore[arg-type]
                assigned_to_user_id=h.assigned_to_user_id,
                assigned_to_name=names.get(h.assigned_to_user_id)
                if h.assigned_to_user_id
                else None,
                reason=h.reason,
                actor_user_id=h.actor_user_id,
                actor_name=names.get(h.actor_user_id) if h.actor_user_id else None,
                created_at=h.created_at,
            )
            for h in rows
        ]

    async def list_maintenance_requests(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        campus_id: UUID | None = None,
        building_id: UUID | None = None,
        room_id: UUID | None = None,
        asset_id: UUID | None = None,
        status_filter: str | None = None,
        priority: str | None = None,
        category: str | None = None,
        blocks_scheduling: bool | None = None,
        assigned_to_me: bool = False,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[MaintenanceRequestItem], int]:
        has_view = "facilities.maintenance.view" in identity.permissions
        has_create = "facilities.maintenance.create" in identity.permissions
        if not has_view and not has_create:
            await self._require_scope(
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="facilities.maintenance.view",
                resource_type="facility_maintenance_request",
            )

        filters = [FacilityMaintenanceRequest.tenant_id == tenant_ctx.tenant_id]
        if not has_view:
            # Reporters (Faculty / Student without maintenance.view) see ONLY their own requests
            filters.append(FacilityMaintenanceRequest.reported_by_user_id == identity.user_id)
        else:
            inst_wide, dept_ids = await self._require_scope(
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="facilities.maintenance.view",
                allow_campus_shared_for_dept=True,
                resource_type="facility_maintenance_request",
            )
            if not inst_wide:
                filters.append(
                    or_(
                        FacilityMaintenanceRequest.reported_by_user_id == identity.user_id,
                        FacilityMaintenanceRequest.assigned_to_user_id == identity.user_id,
                        FacilityMaintenanceRequest.room_id.is_(None),
                        FacilityRoom.department_id.is_(None),
                        FacilityRoom.department_id.in_(dept_ids) if dept_ids else False,
                    )
                )

        if campus_id is not None:
            filters.append(FacilityMaintenanceRequest.campus_id == campus_id)
        if building_id is not None:
            filters.append(FacilityMaintenanceRequest.building_id == building_id)
        if room_id is not None:
            filters.append(FacilityMaintenanceRequest.room_id == room_id)
        if asset_id is not None:
            filters.append(FacilityMaintenanceRequest.asset_id == asset_id)
        if status_filter:
            filters.append(FacilityMaintenanceRequest.status == status_filter)
        if priority:
            filters.append(FacilityMaintenanceRequest.priority == priority)
        if category:
            filters.append(FacilityMaintenanceRequest.category == category)
        if blocks_scheduling is not None:
            filters.append(FacilityMaintenanceRequest.blocks_scheduling.is_(blocks_scheduling))
        if assigned_to_me:
            filters.append(FacilityMaintenanceRequest.assigned_to_user_id == identity.user_id)
        if q and q.strip():
            term = f"%{q.strip()}%"
            filters.append(
                or_(
                    FacilityMaintenanceRequest.request_number.ilike(term),
                    FacilityMaintenanceRequest.title.ilike(term),
                )
            )

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            stmt = (
                select(FacilityMaintenanceRequest)
                .outerjoin(
                    FacilityRoom,
                    and_(
                        FacilityRoom.tenant_id == FacilityMaintenanceRequest.tenant_id,
                        FacilityRoom.id == FacilityMaintenanceRequest.room_id,
                    ),
                )
                .where(*filters)
            )
            total = (
                await db.execute(select(func.count()).select_from(stmt.subquery()))
            ).scalar_one()
            rows = (
                (
                    await db.execute(
                        stmt.order_by(FacilityMaintenanceRequest.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            return [await self._build_maintenance_item(db, r) for r in rows], int(total)

    async def get_maintenance_request(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        request_id: UUID,
    ) -> MaintenanceRequestDetailItem:
        has_view = "facilities.maintenance.view" in identity.permissions
        has_create = "facilities.maintenance.create" in identity.permissions
        if not has_view and not has_create:
            await self._require_scope(
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="facilities.maintenance.view",
                resource_type="facility_maintenance_request",
                resource_id=request_id,
            )

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            req = (
                await db.execute(
                    select(FacilityMaintenanceRequest).where(
                        FacilityMaintenanceRequest.tenant_id == tenant_ctx.tenant_id,
                        FacilityMaintenanceRequest.id == request_id,
                    )
                )
            ).scalar_one_or_none()
            if req is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FACILITIES_MAINTENANCE_NOT_FOUND",
                    title="Maintenance Request Not Found",
                    detail="Maintenance request was not found in this institution.",
                )
            if not has_view:
                if req.reported_by_user_id != identity.user_id:
                    raise CampusOSError(
                        status_code=status.HTTP_403_FORBIDDEN,
                        code="FORBIDDEN",
                        title="Permission Denied",
                        detail="You may only view maintenance requests you submitted.",
                    )
            else:
                room_dept_id: UUID | None = None
                if req.room_id is not None:
                    room_dept_id = (
                        await db.execute(
                            select(FacilityRoom.department_id).where(
                                FacilityRoom.tenant_id == tenant_ctx.tenant_id,
                                FacilityRoom.id == req.room_id,
                            )
                        )
                    ).scalar_one_or_none()
                if req.reported_by_user_id != identity.user_id:
                    await self._require_scope(
                        identity=identity,
                        tenant_id=tenant_ctx.tenant_id,
                        permission="facilities.maintenance.view",
                        department_id=room_dept_id,
                        allow_campus_shared_for_dept=True,
                        resource_type="facility_maintenance_request",
                        resource_id=req.id,
                    )

            item = await self._build_maintenance_item(db, req)
            history = await self._list_maintenance_history_rows(
                db, tenant_id=tenant_ctx.tenant_id, request_id=req.id
            )
            tt_impacts: list = []
            ex_impacts: list = []
            if req.room_id is not None:
                acad_room_id = (
                    await db.execute(
                        select(AcademicRoom.id).where(
                            AcademicRoom.tenant_id == tenant_ctx.tenant_id,
                            AcademicRoom.facility_room_id == req.room_id,
                        )
                    )
                ).scalar_one_or_none()
                tt_impacts, ex_impacts = await compute_room_schedule_impact(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    academic_room_id=acad_room_id,
                    window_start=req.maintenance_start_at,
                    window_end=req.maintenance_end_at,
                )
            return MaintenanceRequestDetailItem(
                **item.model_dump(),
                history=history,
                impacted_timetable_sessions=tt_impacts,
                impacted_examination_sessions=ex_impacts,
            )

    async def create_maintenance_request(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: MaintenanceCreateRequest,
    ) -> MaintenanceRequestDetailItem:
        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="facilities.maintenance.create",
            allow_campus_shared_for_dept=True,
            resource_type="facility_maintenance_request",
        )
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            campus = (
                await db.execute(
                    select(FacilityCampus).where(
                        FacilityCampus.tenant_id == tenant_ctx.tenant_id,
                        FacilityCampus.id == payload.campus_id,
                    )
                )
            ).scalar_one_or_none()
            if campus is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FACILITIES_CAMPUS_NOT_FOUND",
                    title="Campus Not Found",
                    detail="Referenced campus does not exist in this institution.",
                )
            if payload.building_id is not None:
                b_ok = (
                    await db.execute(
                        select(FacilityBuilding.id).where(
                            FacilityBuilding.tenant_id == tenant_ctx.tenant_id,
                            FacilityBuilding.campus_id == payload.campus_id,
                            FacilityBuilding.id == payload.building_id,
                        )
                    )
                ).scalar_one_or_none()
                if b_ok is None:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        code="FACILITIES_HIERARCHY_MISMATCH",
                        title="Building Campus Mismatch",
                        detail="Referenced building does not belong to the specified campus.",
                    )

            fac_room: FacilityRoom | None = None
            if payload.room_id is not None:
                if payload.blocks_scheduling and "facilities.maintenance.manage" not in (
                    identity.permissions
                ):
                    raise CampusOSError(
                        status_code=status.HTTP_403_FORBIDDEN,
                        code="FORBIDDEN",
                        title="Blocking Maintenance Requires Management Permission",
                        detail=(
                            "Only facilities managers or maintenance staff may mark a new "
                            "request as blocking academic scheduling immediately."
                        ),
                    )
                # Exclusive lock on facility_rooms when creating a scheduling-blocking request so
                # concurrent timetable/examination scheduling serializes cleanly in canonical order:
                # facility_rooms (FOR UPDATE) -> facility_maintenance_requests.
                stmt_room = select(FacilityRoom).where(
                    FacilityRoom.tenant_id == tenant_ctx.tenant_id,
                    FacilityRoom.campus_id == payload.campus_id,
                    FacilityRoom.building_id == payload.building_id,
                    FacilityRoom.id == payload.room_id,
                )
                if payload.blocks_scheduling:
                    stmt_room = stmt_room.with_for_update()
                fac_room = (await db.execute(stmt_room)).scalar_one_or_none()
                if fac_room is None:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        code="FACILITIES_HIERARCHY_MISMATCH",
                        title="Room Location Mismatch",
                        detail=(
                            "Referenced room does not belong to the specified building and campus."
                        ),
                    )

            if payload.asset_id is not None:
                asset = (
                    await db.execute(
                        select(FacilityAsset).where(
                            FacilityAsset.tenant_id == tenant_ctx.tenant_id,
                            FacilityAsset.campus_id == payload.campus_id,
                            FacilityAsset.id == payload.asset_id,
                        )
                    )
                ).scalar_one_or_none()
                if asset is None:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        code="FACILITIES_HIERARCHY_MISMATCH",
                        title="Asset Location Mismatch",
                        detail="Referenced asset does not belong to the specified campus.",
                    )
                if (
                    payload.building_id is not None
                    and asset.building_id is not None
                    and asset.building_id != payload.building_id
                ) or (
                    payload.room_id is not None
                    and asset.room_id is not None
                    and asset.room_id != payload.room_id
                ):
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        code="FACILITIES_HIERARCHY_MISMATCH",
                        title="Asset Location Mismatch",
                        detail="Referenced asset is assigned to a different building or room.",
                    )

            now = datetime.now(UTC)
            req_number = await _allocate_facility_code(
                db,
                tenant_id=tenant_ctx.tenant_id,
                counter_type="maintenance",
                prefix="MNT",
                year=now.year,
            )
            req = FacilityMaintenanceRequest(
                tenant_id=tenant_ctx.tenant_id,
                request_number=req_number,
                campus_id=payload.campus_id,
                building_id=payload.building_id,
                room_id=payload.room_id,
                asset_id=payload.asset_id,
                category=payload.category,
                priority=payload.priority,
                title=payload.title,
                description=payload.description,
                blocks_scheduling=payload.blocks_scheduling,
                maintenance_start_at=payload.maintenance_start_at,
                maintenance_end_at=payload.maintenance_end_at,
                status="submitted",
                reported_by_user_id=identity.user_id,
            )
            db.add(req)
            try:
                await db.flush()
                db.add(
                    FacilityMaintenanceHistory(
                        tenant_id=tenant_ctx.tenant_id,
                        maintenance_request_id=req.id,
                        event_type="created",
                        from_status=None,
                        to_status="submitted",
                        reason=f"Maintenance request '{req.title}' submitted ({req.priority})",
                        actor_user_id=identity.user_id,
                    )
                )
                # Redact free-text description in generic governance audit events
                _add_facility_audit(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="maintenance_request",
                    entity_id=req.id,
                    action="maintenance_request_created",
                    new_value={
                        "request_number": req.request_number,
                        "category": req.category,
                        "priority": req.priority,
                        "status": req.status,
                        "blocks_scheduling": req.blocks_scheduling,
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                _raise_facilities_conflict(
                    exc, fallback_detail="Could not create maintenance request."
                )

            await db.refresh(req)
            item = await self._build_maintenance_item(db, req)
            history = await self._list_maintenance_history_rows(
                db, tenant_id=tenant_ctx.tenant_id, request_id=req.id
            )
            tt_impacts: list = []
            ex_impacts: list = []
            if req.room_id is not None:
                acad_room_id = (
                    await db.execute(
                        select(AcademicRoom.id).where(
                            AcademicRoom.tenant_id == tenant_ctx.tenant_id,
                            AcademicRoom.facility_room_id == req.room_id,
                        )
                    )
                ).scalar_one_or_none()
                tt_impacts, ex_impacts = await compute_room_schedule_impact(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    academic_room_id=acad_room_id,
                    window_start=req.maintenance_start_at,
                    window_end=req.maintenance_end_at,
                )
            return MaintenanceRequestDetailItem(
                **item.model_dump(),
                history=history,
                impacted_timetable_sessions=tt_impacts,
                impacted_examination_sessions=ex_impacts,
            )

    async def transition_maintenance_request(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        request_id: UUID,
        payload: MaintenanceTransitionRequest,
    ) -> MaintenanceRequestDetailItem:
        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="facilities.maintenance.manage",
            allow_campus_shared_for_dept=True,
            resource_type="facility_maintenance_request",
            resource_id=request_id,
        )
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            # Read room_id first so lock acquisition preserves canonical order:
            # facility_rooms (FOR UPDATE) -> academic_rooms -> facility_maintenance_requests
            meta = (
                await db.execute(
                    select(FacilityMaintenanceRequest.room_id).where(
                        FacilityMaintenanceRequest.tenant_id == tenant_ctx.tenant_id,
                        FacilityMaintenanceRequest.id == request_id,
                    )
                )
            ).one_or_none()
            if meta is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FACILITIES_MAINTENANCE_NOT_FOUND",
                    title="Maintenance Request Not Found",
                    detail="Maintenance request was not found in this institution.",
                )

            fac_room: FacilityRoom | None = None
            if meta[0] is not None:
                fac_room = (
                    await db.execute(
                        select(FacilityRoom)
                        .where(
                            FacilityRoom.tenant_id == tenant_ctx.tenant_id,
                            FacilityRoom.id == meta[0],
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()

            req = (
                await db.execute(
                    select(FacilityMaintenanceRequest)
                    .where(
                        FacilityMaintenanceRequest.tenant_id == tenant_ctx.tenant_id,
                        FacilityMaintenanceRequest.id == request_id,
                    )
                    .with_for_update()
                )
            ).scalar_one()

            old_status = req.status
            target = payload.target_status
            if target == old_status:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="FACILITIES_STATUS_UNCHANGED",
                    title="Maintenance Status Unchanged",
                    detail=f"Maintenance request is already in status '{old_status}'.",
                )
            allowed = _ALLOWED_MAINTENANCE_TRANSITIONS.get(old_status, frozenset())
            if target not in allowed:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="FACILITIES_INVALID_MAINTENANCE_TRANSITION",
                    title="Invalid Maintenance Status Transition",
                    detail=(
                        f"Cannot transition maintenance request from '{old_status}' to '{target}'."
                    ),
                )

            if payload.assigned_to_user_id is not None:
                assignee_ok = (
                    await db.execute(
                        select(User.id)
                        .join(InstitutionalMembership, InstitutionalMembership.user_id == User.id)
                        .join(
                            MembershipRoleAssignment,
                            and_(
                                MembershipRoleAssignment.tenant_id
                                == InstitutionalMembership.tenant_id,
                                MembershipRoleAssignment.membership_id
                                == InstitutionalMembership.id,
                            ),
                        )
                        .join(Role, Role.id == MembershipRoleAssignment.role_id)
                        .where(
                            InstitutionalMembership.tenant_id == tenant_ctx.tenant_id,
                            InstitutionalMembership.user_id == payload.assigned_to_user_id,
                            InstitutionalMembership.status == "active",
                            MembershipRoleAssignment.revoked_at.is_(None),
                            User.status == "active",
                            Role.key.in_(
                                (
                                    "university_admin",
                                    "lab_manager",
                                    "maintenance_staff",
                                    "department_head",
                                )
                            ),
                        )
                    )
                ).scalar_one_or_none()
                if assignee_ok is None:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        code="FACILITIES_INVALID_ASSIGNEE",
                        title="Invalid Maintenance Assignee",
                        detail=(
                            "Maintenance requests may only be assigned to active facilities, "
                            "maintenance, lab, or administrative staff in this university."
                        ),
                    )
                req.assigned_to_user_id = payload.assigned_to_user_id
            elif target == "assigned" and req.assigned_to_user_id is None:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="FACILITIES_ASSIGNEE_REQUIRED",
                    title="Assignee Required",
                    detail="Transitioning to 'assigned' requires assigned_to_user_id.",
                )

            now = datetime.now(UTC)
            req.status = target
            if target == "acknowledged" and req.acknowledged_at is None:
                req.acknowledged_at = now
            elif target == "assigned":
                if req.acknowledged_at is None:
                    req.acknowledged_at = now
                req.assigned_at = now
            elif target == "in_progress":
                if req.acknowledged_at is None:
                    req.acknowledged_at = now
                if req.started_at is None:
                    req.started_at = now
            elif target == "resolved":
                req.resolved_at = now
                if payload.resolution_notes:
                    req.resolution_notes = payload.resolution_notes
            elif target == "closed":
                req.closed_at = now
                if payload.resolution_notes:
                    req.resolution_notes = payload.resolution_notes
            elif target == "cancelled":
                req.cancelled_at = now
                if payload.resolution_notes:
                    req.resolution_notes = payload.resolution_notes

            # Optional explicit room maintenance toggle (without silencing published schedules)
            if fac_room is not None and payload.set_room_under_maintenance is True:
                if target in ("acknowledged", "assigned", "in_progress") and (
                    fac_room.operational_status == "operational"
                ):
                    prev_room_st = fac_room.operational_status
                    fac_room.operational_status = "maintenance"
                    fac_room.updated_by_user_id = identity.user_id
                    _add_facility_audit(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=identity.user_id,
                        entity_type="room",
                        entity_id=fac_room.id,
                        action="room_maintenance_entered",
                        previous_value={"operational_status": prev_room_st},
                        new_value={"operational_status": "maintenance"},
                        reason=payload.reason,
                    )
            elif (
                fac_room is not None
                and payload.set_room_under_maintenance is False
                and target in ("resolved", "closed", "cancelled")
                and fac_room.operational_status == "maintenance"
            ):
                other_blocking = (
                    await db.execute(
                        select(FacilityMaintenanceRequest.id).where(
                            FacilityMaintenanceRequest.tenant_id == tenant_ctx.tenant_id,
                            FacilityMaintenanceRequest.room_id == fac_room.id,
                            FacilityMaintenanceRequest.id != req.id,
                            FacilityMaintenanceRequest.blocks_scheduling.is_(True),
                            FacilityMaintenanceRequest.status.in_(
                                ("submitted", "acknowledged", "assigned", "in_progress")
                            ),
                        )
                    )
                ).first()
                if other_blocking is None:
                    fac_room.operational_status = "operational"
                    fac_room.updated_by_user_id = identity.user_id
                    _add_facility_audit(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        actor_user_id=identity.user_id,
                        entity_type="room",
                        entity_id=fac_room.id,
                        action="room_maintenance_cleared",
                        previous_value={"operational_status": "maintenance"},
                        new_value={"operational_status": "operational"},
                        reason=payload.reason,
                    )

            event_type = (
                "reopened"
                if old_status == "resolved" and target == "in_progress"
                else ("started" if target == "in_progress" else target)
            )
            try:
                db.add(
                    FacilityMaintenanceHistory(
                        tenant_id=tenant_ctx.tenant_id,
                        maintenance_request_id=req.id,
                        event_type=event_type,
                        from_status=old_status,
                        to_status=target,
                        assigned_to_user_id=req.assigned_to_user_id,
                        reason=payload.reason,
                        actor_user_id=identity.user_id,
                    )
                )
                _add_facility_audit(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    entity_type="maintenance_request",
                    entity_id=req.id,
                    action=f"maintenance_{event_type}",
                    previous_value={"status": old_status},
                    new_value={"status": target},
                    reason=payload.reason,
                )
                await db.flush()
            except DBAPIError as exc:
                _raise_facilities_conflict(
                    exc, fallback_detail="Could not transition maintenance request."
                )

            await db.refresh(req)
            item = await self._build_maintenance_item(db, req)
            history = await self._list_maintenance_history_rows(
                db, tenant_id=tenant_ctx.tenant_id, request_id=req.id
            )
            tt_impacts: list = []
            ex_impacts: list = []
            if req.room_id is not None:
                acad_room_id = (
                    await db.execute(
                        select(AcademicRoom.id).where(
                            AcademicRoom.tenant_id == tenant_ctx.tenant_id,
                            AcademicRoom.facility_room_id == req.room_id,
                        )
                    )
                ).scalar_one_or_none()
                tt_impacts, ex_impacts = await compute_room_schedule_impact(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    academic_room_id=acad_room_id,
                    window_start=req.maintenance_start_at,
                    window_end=req.maintenance_end_at,
                )
            return MaintenanceRequestDetailItem(
                **item.model_dump(),
                history=history,
                impacted_timetable_sessions=tt_impacts,
                impacted_examination_sessions=ex_impacts,
            )

    async def get_maintenance_history(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        request_id: UUID,
    ) -> list[MaintenanceHistoryItem]:
        detail = await self.get_maintenance_request(
            identity=identity, tenant_ctx=tenant_ctx, request_id=request_id
        )
        return detail.history

    async def list_maintenance_assignees(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
    ) -> list[MaintenanceAssigneeItem]:
        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="facilities.maintenance.manage",
            allow_campus_shared_for_dept=True,
            resource_type="facility_maintenance_request",
        )
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            rows = (
                await db.execute(
                    select(User.id, User.full_name, User.email, Role.key)
                    .join(InstitutionalMembership, InstitutionalMembership.user_id == User.id)
                    .join(
                        MembershipRoleAssignment,
                        and_(
                            MembershipRoleAssignment.tenant_id == InstitutionalMembership.tenant_id,
                            MembershipRoleAssignment.membership_id == InstitutionalMembership.id,
                        ),
                    )
                    .join(Role, Role.id == MembershipRoleAssignment.role_id)
                    .where(
                        InstitutionalMembership.tenant_id == tenant_ctx.tenant_id,
                        InstitutionalMembership.status == "active",
                        MembershipRoleAssignment.revoked_at.is_(None),
                        User.status == "active",
                        Role.key.in_(
                            (
                                "university_admin",
                                "lab_manager",
                                "maintenance_staff",
                                "department_head",
                            )
                        ),
                    )
                    .order_by(User.full_name.asc())
                )
            ).all()
            by_user: dict[UUID, MaintenanceAssigneeItem] = {}
            for uid, fn, em, rk in rows:
                item = by_user.get(uid)
                if item is None:
                    by_user[uid] = MaintenanceAssigneeItem(
                        user_id=uid,
                        full_name=str(fn),
                        email=str(em),
                        role_keys=[str(rk)],
                    )
                elif str(rk) not in item.role_keys:
                    item.role_keys.append(str(rk))
            return list(by_user.values())

    # -----------------------------------------------------------------------
    # Reports & Audit Events
    # -----------------------------------------------------------------------

    async def get_summary_report(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
    ) -> FacilitiesSummaryResponse:
        inst_wide, dept_ids = await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="facilities.report.view",
            allow_campus_shared_for_dept=True,
            resource_type="facility_report",
        )
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            campuses = (
                (
                    await db.execute(
                        select(FacilityCampus)
                        .where(FacilityCampus.tenant_id == tenant_ctx.tenant_id)
                        .order_by(FacilityCampus.name.asc())
                    )
                )
                .scalars()
                .all()
            )
            bldgs_cnt = int(
                (
                    await db.execute(
                        select(func.count(FacilityBuilding.id)).where(
                            FacilityBuilding.tenant_id == tenant_ctx.tenant_id
                        )
                    )
                ).scalar_one()
            )

            room_filters = [FacilityRoom.tenant_id == tenant_ctx.tenant_id]
            if not inst_wide:
                room_filters.append(
                    or_(
                        FacilityRoom.department_id.is_(None),
                        FacilityRoom.department_id.in_(dept_ids) if dept_ids else False,
                    )
                )
            rooms = (await db.execute(select(FacilityRoom).where(*room_filters))).scalars().all()
            linked_acad = int(
                (
                    await db.execute(
                        select(func.count(AcademicRoom.id)).where(
                            AcademicRoom.tenant_id == tenant_ctx.tenant_id,
                            AcademicRoom.facility_room_id.is_not(None),
                        )
                    )
                ).scalar_one()
            )
            unlinked_acad = int(
                (
                    await db.execute(
                        select(func.count(AcademicRoom.id)).where(
                            AcademicRoom.tenant_id == tenant_ctx.tenant_id,
                            AcademicRoom.facility_room_id.is_(None),
                        )
                    )
                ).scalar_one()
            )
            total_assets = int(
                (
                    await db.execute(
                        select(func.count(FacilityAsset.id)).where(
                            FacilityAsset.tenant_id == tenant_ctx.tenant_id
                        )
                    )
                ).scalar_one()
            )
            op_assets = int(
                (
                    await db.execute(
                        select(func.count(FacilityAsset.id)).where(
                            FacilityAsset.tenant_id == tenant_ctx.tenant_id,
                            FacilityAsset.operational_status == "operational",
                        )
                    )
                ).scalar_one()
            )
            open_reqs = (
                (
                    await db.execute(
                        select(FacilityMaintenanceRequest).where(
                            FacilityMaintenanceRequest.tenant_id == tenant_ctx.tenant_id,
                            FacilityMaintenanceRequest.status.in_(
                                ("submitted", "acknowledged", "assigned", "in_progress")
                            ),
                        )
                    )
                )
                .scalars()
                .all()
            )

            b_per_c: dict[UUID, int] = {}
            for cid, cnt in (
                await db.execute(
                    select(FacilityBuilding.campus_id, func.count(FacilityBuilding.id))
                    .where(FacilityBuilding.tenant_id == tenant_ctx.tenant_id)
                    .group_by(FacilityBuilding.campus_id)
                )
            ).all():
                b_per_c[cid] = int(cnt)

            breakdown: list[FacilitiesCampusBreakdownItem] = []
            for c in campuses:
                c_rooms = [r for r in rooms if r.campus_id == c.id]
                c_open = [m for m in open_reqs if m.campus_id == c.id]
                breakdown.append(
                    FacilitiesCampusBreakdownItem(
                        campus_id=c.id,
                        campus_code=c.code,
                        campus_name=c.name,
                        buildings=b_per_c.get(c.id, 0),
                        rooms=len(c_rooms),
                        operational_rooms=sum(
                            1 for r in c_rooms if r.operational_status == "operational"
                        ),
                        open_maintenance_requests=len(c_open),
                    )
                )

            return FacilitiesSummaryResponse(
                total_campuses=len(campuses),
                active_campuses=sum(1 for c in campuses if c.operational_status == "active"),
                total_buildings=bldgs_cnt,
                total_rooms=len(rooms),
                operational_rooms=sum(1 for r in rooms if r.operational_status == "operational"),
                maintenance_rooms=sum(1 for r in rooms if r.operational_status == "maintenance"),
                closed_rooms=sum(
                    1 for r in rooms if r.operational_status in ("closed", "decommissioned")
                ),
                total_room_capacity=sum(r.capacity for r in rooms),
                linked_academic_rooms=linked_acad,
                unlinked_academic_rooms=unlinked_acad,
                total_assets=total_assets,
                operational_assets=op_assets,
                open_maintenance_requests=len(open_reqs),
                critical_open_requests=sum(1 for m in open_reqs if m.priority == "critical"),
                campus_breakdown=breakdown,
            )

    async def list_audit_events(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        entity_type: str | None = None,
        entity_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[FacilityAuditEventItem], int]:
        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="facilities.report.view",
            allow_campus_shared_for_dept=False,
            resource_type="facility_audit",
        )
        filters = [FacilityAuditEvent.tenant_id == tenant_ctx.tenant_id]
        if entity_type:
            filters.append(FacilityAuditEvent.entity_type == entity_type)
        if entity_id is not None:
            filters.append(FacilityAuditEvent.entity_id == entity_id)

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            total = (
                await db.execute(select(func.count(FacilityAuditEvent.id)).where(*filters))
            ).scalar_one()
            rows = (
                await db.execute(
                    select(FacilityAuditEvent, User.full_name)
                    .outerjoin(User, User.id == FacilityAuditEvent.actor_user_id)
                    .where(*filters)
                    .order_by(FacilityAuditEvent.created_at.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
            return [
                FacilityAuditEventItem(
                    id=ev.id,
                    tenant_id=ev.tenant_id,
                    entity_type=ev.entity_type,
                    entity_id=ev.entity_id,
                    actor_user_id=ev.actor_user_id,
                    actor_name=str(actor_name) if actor_name else None,
                    action=ev.action,
                    previous_value_json=ev.previous_value_json,
                    new_value_json=ev.new_value_json,
                    reason=ev.reason,
                    correlation_id=ev.correlation_id,
                    created_at=ev.created_at,
                )
                for ev, actor_name in rows
            ], int(total)
