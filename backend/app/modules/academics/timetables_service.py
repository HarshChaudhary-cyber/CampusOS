"""Service layer for Academic Rooms, Versioned Timetables, Sessions, and Conflict Detection."""

from datetime import UTC, datetime
from typing import NoReturn
from uuid import UUID

from fastapi import status
from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.logging import correlation_id_ctx
from app.core.security import UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.academics.conflict_service import (
    SessionSnapshot,
    evaluate_sessions_conflicts,
)
from app.modules.academics.models import (
    AcademicRoom,
    AcademicTerm,
    AcademicYear,
    Course,
    CourseOffering,
    CourseRegistration,
    CourseSection,
    Program,
    Timetable,
    TimetableSession,
)
from app.modules.academics.schemas import (
    AcademicRoomCreateRequest,
    AcademicRoomItem,
    AcademicRoomStatusRequest,
    AcademicRoomUpdateRequest,
    EligibleFacultyItem,
    RoomAvailabilityResponse,
    RoomAvailabilitySlot,
    TimetableCreateRequest,
    TimetableDetailItem,
    TimetableItem,
    TimetableSessionCheckRequest,
    TimetableSessionCreateRequest,
    TimetableSessionItem,
    TimetableSessionUpdateRequest,
    TimetableSessionWriteResponse,
    TimetableUpdateRequest,
    TimetableValidationResponse,
)
from app.modules.access.dependencies import record_authz_denial
from app.modules.access.evaluator import (
    ResourceTarget,
    evaluate_institutional_authorization,
    resolve_institutional_scope_filter,
)
from app.modules.access.models import (
    AuthzAuditEvent,
    Department,
    InstitutionalMembership,
    MembershipRoleAssignment,
    Role,
)
from app.modules.auth.models import User
from app.modules.tenants.models import TenantProfile

_ALLOWED_ROOM_TRANSITIONS: dict[str, frozenset[str]] = {
    "active": frozenset({"inactive", "maintenance", "archived"}),
    "inactive": frozenset({"active", "maintenance", "archived"}),
    "maintenance": frozenset({"active", "inactive", "archived"}),
    "archived": frozenset(),
}

_DAY_SORT_ORDER: dict[str, int] = {
    "monday": 1,
    "tuesday": 2,
    "wednesday": 3,
    "thursday": 4,
    "friday": 5,
    "saturday": 6,
    "sunday": 7,
}


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


def _clean_code(value: str) -> str:
    return value.strip().upper()


def _extract_pg_detail(exc: DBAPIError) -> tuple[str, str, str]:
    cause = getattr(exc.orig, "__cause__", None)
    constraint = getattr(cause, "constraint_name", None) or getattr(
        exc.orig, "constraint_name", None
    )
    sqlstate = getattr(cause, "sqlstate", None) or getattr(exc.orig, "sqlstate", None)
    msg = str(exc.orig or exc)
    return (
        (constraint if isinstance(constraint, str) else ""),
        (sqlstate if isinstance(sqlstate, str) else ""),
        msg,
    )


def _raise_timetable_conflict(exc: DBAPIError, *, fallback_detail: str) -> NoReturn:
    constraint, sqlstate, msg = _extract_pg_detail(exc)
    if sqlstate in {"40P01", "40001"}:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="TIMETABLE_CONCURRENCY_CONFLICT",
            title="Concurrent Timetable Modification",
            detail=(
                "A concurrent timetable lock or lifecycle change aborted this operation; "
                "reload and retry."
            ),
        ) from exc
    if "uq_academic_rooms_tenant_code" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="ROOM_CODE_EXISTS",
            title="Duplicate Room Code",
            detail="A room with this code already exists in this university.",
        ) from exc
    if "uq_timetables_ctx_" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="TIMETABLE_VERSION_CONFLICT",
            title="Timetable Version Conflict",
            detail="A concurrent version creation conflicted; please retry.",
        ) from exc
    if "TIMETABLE_SESSION_TENANT_IMMUTABLE" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="TIMETABLE_SESSION_TENANT_IMMUTABLE",
            title="Session Tenant Immutable",
            detail="Timetable sessions cannot be transferred across universities.",
        ) from exc
    if "TIMETABLE_PUBLISHED_IMMUTABLE" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="TIMETABLE_PUBLISHED_IMMUTABLE",
            title="Published Timetable Immutable",
            detail="Published timetable versions are immutable; create a new draft version.",
        ) from exc
    if "TIMETABLE_NOT_DRAFT" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="TIMETABLE_NOT_DRAFT",
            title="Timetable Not Editable",
            detail="Sessions may only be added, modified, or removed on draft timetables.",
        ) from exc
    raise CampusOSError(
        status_code=status.HTTP_409_CONFLICT,
        code="TIMETABLE_CONFLICT",
        title="Timetable Conflict",
        detail=fallback_detail,
    ) from exc


class AcademicTimetableService:
    """Scope-aware, concurrency-safe service for Rooms, Versioned Timetables & Scheduling."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db_manager = db_manager

    def _add_audit_event(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        actor_user_id: UUID,
        membership_id: UUID | None,
        action: str,
        resource_type: str,
        resource_id: UUID,
        department_id: UUID | None = None,
        reason_detail: str | None = None,
    ) -> None:
        parts = []
        if department_id is not None:
            parts.append(f"dept={department_id}")
        if reason_detail:
            parts.append(reason_detail)
        db.add(
            AuthzAuditEvent(
                tenant_id=tenant_id,
                actor_user_id=actor_user_id,
                target_user_id=None,
                membership_id=membership_id,
                action=action,
                outcome="success",
                resource_type=resource_type,
                resource_id=str(resource_id),
                reason=", ".join(parts)[:255] if parts else None,
                correlation_id=correlation_id_ctx.get("-"),
            )
        )

    async def _authorize_target(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        permission: str,
        department_id: UUID | None,
        resource_type: str,
        resource_id: UUID,
    ) -> None:
        decision = evaluate_institutional_authorization(
            identity=identity,
            permission=permission,
            target=ResourceTarget(tenant_id=tenant_ctx.tenant_id, department_id=department_id),
        )
        if not decision.allowed:
            await record_authz_denial(
                self._db_manager,
                actor_user_id=identity.user_id,
                tenant_id=tenant_ctx.tenant_id,
                membership_id=identity.membership_id,
                action=f"{permission}.denied",
                resource_type=resource_type,
                resource_id=str(resource_id),
                reason=decision.reason,
            )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="FORBIDDEN",
                title="Institutional Access Denied",
                detail=decision.reason,
            )

    async def _acquire_context_lock(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        academic_term_id: UUID,
        department_id: UUID,
    ) -> None:
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('campusos_tt_ctx'), hashtext(:k))"),
            {"k": f"{tenant_id}:{academic_term_id}:{department_id}"},
        )

    async def _acquire_publication_lock(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        academic_term_id: UUID,
    ) -> None:
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('campusos_tt_pub'), hashtext(:k))"),
            {"k": f"{tenant_id}:{academic_term_id}"},
        )

    # -----------------------------------------------------------------------
    # Rooms
    # -----------------------------------------------------------------------

    def _serialize_room(
        self,
        room: AcademicRoom,
        *,
        dept_code: str | None,
        dept_name: str | None,
    ) -> AcademicRoomItem:
        return AcademicRoomItem(
            id=room.id,
            tenant_id=room.tenant_id,
            department_id=room.department_id,
            department_code=dept_code,
            department_name=dept_name,
            room_code=room.room_code,
            room_name=room.room_name,
            building=room.building,
            capacity=room.capacity,
            room_type=room.room_type,
            status=room.status,
            created_at=room.created_at,
            updated_at=room.updated_at,
        )

    async def _load_room_item(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        room_id: UUID,
    ) -> AcademicRoomItem | None:
        row = (
            await db.execute(
                select(AcademicRoom, Department.code, Department.name)
                .outerjoin(
                    Department,
                    (Department.tenant_id == AcademicRoom.tenant_id)
                    & (Department.id == AcademicRoom.department_id),
                )
                .where(
                    AcademicRoom.tenant_id == tenant_id,
                    AcademicRoom.id == room_id,
                )
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if row is None:
            return None
        room, dept_code, dept_name = row
        return self._serialize_room(room, dept_code=dept_code, dept_name=dept_name)

    async def list_rooms(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        department_id: UUID | None = None,
        room_type: str | None = None,
        status_filter: str | None = None,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AcademicRoomItem], int]:
        scope = resolve_institutional_scope_filter(
            identity=identity,
            permission="academic.room.view",
        )
        if not scope.has_access:
            return [], 0
        filters = [AcademicRoom.tenant_id == tenant_ctx.tenant_id]
        if not scope.institution_wide:
            if not scope.department_ids:
                return [], 0
            # Department staff can view shared campus rooms (department_id IS NULL) & own dept.
            filters.append(
                or_(
                    AcademicRoom.department_id.is_(None),
                    AcademicRoom.department_id.in_(scope.department_ids),
                )
            )
        if department_id is not None:
            filters.append(AcademicRoom.department_id == department_id)
        if room_type is not None:
            filters.append(AcademicRoom.room_type == room_type)
        if status_filter is not None:
            filters.append(AcademicRoom.status == status_filter)
        if q and q.strip():
            term_q = f"%{q.strip()}%"
            filters.append(
                or_(
                    AcademicRoom.room_code.ilike(term_q),
                    AcademicRoom.room_name.ilike(term_q),
                    AcademicRoom.building.ilike(term_q),
                )
            )

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            total = int(
                (await db.execute(select(func.count(AcademicRoom.id)).where(*filters))).scalar_one()
            )
            rows = (
                await db.execute(
                    select(AcademicRoom, Department.code, Department.name)
                    .outerjoin(
                        Department,
                        (Department.tenant_id == AcademicRoom.tenant_id)
                        & (Department.id == AcademicRoom.department_id),
                    )
                    .where(*filters)
                    .order_by(AcademicRoom.room_code.asc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
            return [
                self._serialize_room(room, dept_code=dcode, dept_name=dname)
                for room, dcode, dname in rows
            ], total

    async def create_room(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: AcademicRoomCreateRequest,
    ) -> AcademicRoomItem:
        await self._authorize_target(
            identity=identity,
            tenant_ctx=tenant_ctx,
            permission="academic.room.manage",
            department_id=payload.department_id,
            resource_type="academic_room",
            resource_id=tenant_ctx.tenant_id,
        )
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            if payload.department_id is not None:
                dept = (
                    await db.execute(
                        select(Department.id).where(
                            Department.tenant_id == tenant_ctx.tenant_id,
                            Department.id == payload.department_id,
                            Department.status == "active",
                        )
                    )
                ).scalar_one_or_none()
                if dept is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="DEPARTMENT_NOT_FOUND",
                        title="Department Not Found",
                        detail="Target department must exist and be active in this university.",
                    )

            room = AcademicRoom(
                tenant_id=tenant_ctx.tenant_id,
                department_id=payload.department_id,
                room_code=_clean_code(payload.room_code),
                room_name=_clean_text(payload.room_name) or payload.room_code.strip(),
                building=_clean_text(payload.building),
                capacity=payload.capacity,
                room_type=payload.room_type,
                status="active",
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(room)
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_timetable_conflict(exc, fallback_detail="Unable to create room.")

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.room.created",
                resource_type="academic_room",
                resource_id=room.id,
                department_id=room.department_id,
                reason_detail=f"code={room.room_code}",
            )
            item = await self._load_room_item(db, tenant_id=tenant_ctx.tenant_id, room_id=room.id)
            assert item is not None
            return item

    async def update_room(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        room_id: UUID,
        payload: AcademicRoomUpdateRequest,
    ) -> AcademicRoomItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            room = (
                await db.execute(
                    select(AcademicRoom)
                    .where(
                        AcademicRoom.tenant_id == tenant_ctx.tenant_id,
                        AcademicRoom.id == room_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if room is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ROOM_NOT_FOUND",
                    title="Room Not Found",
                    detail="Academic room not found in this university.",
                )

            await self._authorize_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.room.manage",
                department_id=room.department_id,
                resource_type="academic_room",
                resource_id=room.id,
            )

            if room.status == "archived":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="ROOM_ARCHIVED",
                    title="Room Archived",
                    detail="Archived rooms cannot be modified.",
                )

            if "department_id" in payload.model_fields_set:
                await self._authorize_target(
                    identity=identity,
                    tenant_ctx=tenant_ctx,
                    permission="academic.room.manage",
                    department_id=payload.department_id,
                    resource_type="academic_room",
                    resource_id=room.id,
                )
                if payload.department_id is not None:
                    dept = (
                        await db.execute(
                            select(Department.id).where(
                                Department.tenant_id == tenant_ctx.tenant_id,
                                Department.id == payload.department_id,
                                Department.status == "active",
                            )
                        )
                    ).scalar_one_or_none()
                    if dept is None:
                        raise CampusOSError(
                            status_code=status.HTTP_404_NOT_FOUND,
                            code="DEPARTMENT_NOT_FOUND",
                            title="Department Not Found",
                            detail="Target department not found or inactive.",
                        )
                room.department_id = payload.department_id

            if payload.room_name is not None:
                room.room_name = _clean_text(payload.room_name) or room.room_name
            if "building" in payload.model_fields_set:
                room.building = _clean_text(payload.building)
            if payload.capacity is not None:
                room.capacity = payload.capacity
            if payload.room_type is not None:
                room.room_type = payload.room_type
            room.updated_by_user_id = identity.user_id

            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_timetable_conflict(exc, fallback_detail="Unable to update room.")

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.room.updated",
                resource_type="academic_room",
                resource_id=room.id,
                department_id=room.department_id,
            )
            item = await self._load_room_item(db, tenant_id=tenant_ctx.tenant_id, room_id=room.id)
            assert item is not None
            return item

    async def transition_room_status(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        room_id: UUID,
        payload: AcademicRoomStatusRequest,
    ) -> AcademicRoomItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            room = (
                await db.execute(
                    select(AcademicRoom)
                    .where(
                        AcademicRoom.tenant_id == tenant_ctx.tenant_id,
                        AcademicRoom.id == room_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if room is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ROOM_NOT_FOUND",
                    title="Room Not Found",
                    detail="Academic room not found in this university.",
                )

            await self._authorize_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.room.manage",
                department_id=room.department_id,
                resource_type="academic_room",
                resource_id=room.id,
            )

            if payload.status != room.status:
                allowed = _ALLOWED_ROOM_TRANSITIONS.get(room.status, frozenset())
                if payload.status not in allowed:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="INVALID_ROOM_STATUS_TRANSITION",
                        title="Invalid Room Status Transition",
                        detail=(
                            f"Cannot transition room from '{room.status}' to '{payload.status}'."
                        ),
                    )
                room.status = payload.status
                room.updated_by_user_id = identity.user_id
                await db.flush()
                self._add_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    membership_id=identity.membership_id,
                    action=f"academic.room.{payload.status}",
                    resource_type="academic_room",
                    resource_id=room.id,
                    department_id=room.department_id,
                )

            item = await self._load_room_item(db, tenant_id=tenant_ctx.tenant_id, room_id=room.id)
            assert item is not None
            return item

    async def get_room_availability(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        room_id: UUID,
        academic_term_id: UUID | None = None,
    ) -> RoomAvailabilityResponse:
        scope = resolve_institutional_scope_filter(
            identity=identity,
            permission="academic.room.view",
        )
        if not scope.has_access:
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="FORBIDDEN",
                title="Permission Denied",
                detail="Room view permission is required.",
            )

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            room = (
                await db.execute(
                    select(AcademicRoom).where(
                        AcademicRoom.tenant_id == tenant_ctx.tenant_id,
                        AcademicRoom.id == room_id,
                    )
                )
            ).scalar_one_or_none()
            if room is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ROOM_NOT_FOUND",
                    title="Room Not Found",
                    detail="Academic room not found in this university.",
                )
            if (
                room.department_id is not None
                and not scope.institution_wide
                and room.department_id not in scope.department_ids
            ):
                await self._authorize_target(
                    identity=identity,
                    tenant_ctx=tenant_ctx,
                    permission="academic.room.view",
                    department_id=room.department_id,
                    resource_type="academic_room",
                    resource_id=room.id,
                )

            stmt = (
                select(TimetableSession, Timetable, Course.code, CourseSection.section_code)
                .join(
                    Timetable,
                    (Timetable.tenant_id == TimetableSession.tenant_id)
                    & (Timetable.id == TimetableSession.timetable_id),
                )
                .join(
                    CourseOffering,
                    (CourseOffering.tenant_id == TimetableSession.tenant_id)
                    & (CourseOffering.id == TimetableSession.course_offering_id),
                )
                .join(
                    Course,
                    (Course.tenant_id == CourseOffering.tenant_id)
                    & (Course.id == CourseOffering.course_id),
                )
                .join(
                    CourseSection,
                    (CourseSection.tenant_id == TimetableSession.tenant_id)
                    & (CourseSection.id == TimetableSession.course_section_id),
                )
                .where(
                    TimetableSession.tenant_id == tenant_ctx.tenant_id,
                    TimetableSession.room_id == room.id,
                )
            )
            if academic_term_id is not None:
                stmt = stmt.where(Timetable.academic_term_id == academic_term_id)
            rows = (await db.execute(stmt)).all()

            slots = [
                RoomAvailabilitySlot(
                    timetable_id=tt.id,
                    timetable_name=tt.name,
                    timetable_status=tt.status,
                    timetable_version=tt.version_number,
                    timezone=tt.timezone,
                    session_id=sess.id,
                    course_code=c_code,
                    section_code=sec_code,
                    day_of_week=sess.day_of_week,
                    start_time=sess.start_time,
                    end_time=sess.end_time,
                    effective_start_date=sess.effective_start_date,
                    effective_end_date=sess.effective_end_date,
                    session_type=sess.session_type,
                )
                for sess, tt, c_code, sec_code in rows
            ]
            slots.sort(key=lambda s: (_DAY_SORT_ORDER.get(s.day_of_week, 99), s.start_time))
            return RoomAvailabilityResponse(
                room_id=room.id,
                room_code=room.room_code,
                room_name=room.room_name,
                slots=slots,
            )

    # -----------------------------------------------------------------------
    # Faculty & Offering/Room Validation Helpers
    # -----------------------------------------------------------------------

    async def list_eligible_faculty(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        department_id: UUID | None = None,
    ) -> list[EligibleFacultyItem]:
        scope = resolve_institutional_scope_filter(
            identity=identity,
            permission="academic.timetable.view",
        )
        if not scope.has_access:
            return []

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            rows = (
                await db.execute(
                    select(
                        User.id,
                        User.full_name,
                        User.email,
                        MembershipRoleAssignment.scope_type,
                        MembershipRoleAssignment.scope_id,
                    )
                    .join(
                        InstitutionalMembership,
                        InstitutionalMembership.user_id == User.id,
                    )
                    .join(
                        MembershipRoleAssignment,
                        (MembershipRoleAssignment.tenant_id == InstitutionalMembership.tenant_id)
                        & (MembershipRoleAssignment.membership_id == InstitutionalMembership.id),
                    )
                    .join(Role, Role.id == MembershipRoleAssignment.role_id)
                    .where(
                        InstitutionalMembership.tenant_id == tenant_ctx.tenant_id,
                        InstitutionalMembership.status == "active",
                        MembershipRoleAssignment.revoked_at.is_(None),
                        Role.key == "faculty",
                        User.status == "active",
                    )
                    .order_by(User.full_name.asc())
                )
            ).all()

            items: list[EligibleFacultyItem] = []
            seen: set[tuple[UUID, str, UUID | None]] = set()
            for uid, full_name, email, stype, sid in rows:
                if department_id is not None and stype == "DEPARTMENT" and sid != department_id:
                    continue
                if (
                    not scope.institution_wide
                    and stype == "DEPARTMENT"
                    and sid not in scope.department_ids
                ):
                    continue
                key = (uid, stype, sid)
                if key in seen:
                    continue
                seen.add(key)
                items.append(
                    EligibleFacultyItem(
                        user_id=uid,
                        full_name=full_name,
                        email=email,
                        scope_type=stype,
                        scope_id=sid,
                    )
                )
            return items

    async def _validate_faculty_assignment(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        faculty_user_id: UUID,
        department_id: UUID,
        course_id: UUID,
    ) -> User:
        row = (
            await db.execute(
                select(User, InstitutionalMembership)
                .join(
                    InstitutionalMembership,
                    InstitutionalMembership.user_id == User.id,
                )
                .where(
                    InstitutionalMembership.tenant_id == tenant_id,
                    InstitutionalMembership.user_id == faculty_user_id,
                    InstitutionalMembership.status == "active",
                    User.status == "active",
                )
            )
        ).one_or_none()
        if row is None:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="INVALID_FACULTY_MEMBERSHIP",
                title="Invalid Faculty Assignment",
                detail=(
                    "Assigned faculty member must have an active user account and active "
                    "membership in this university."
                ),
            )
        user_obj, membership_obj = row

        bindings = (
            await db.execute(
                select(MembershipRoleAssignment.scope_type, MembershipRoleAssignment.scope_id)
                .join(Role, Role.id == MembershipRoleAssignment.role_id)
                .where(
                    MembershipRoleAssignment.tenant_id == tenant_id,
                    MembershipRoleAssignment.membership_id == membership_obj.id,
                    MembershipRoleAssignment.revoked_at.is_(None),
                    Role.key == "faculty",
                )
            )
        ).all()
        if not bindings:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="USER_NOT_FACULTY_ROLE",
                title="Faculty Role Required",
                detail=(
                    "Active institutional membership alone is insufficient; assigned user must "
                    "hold an active Faculty role binding."
                ),
            )

        scope_matched = any(
            stype == "INSTITUTION"
            or (stype == "DEPARTMENT" and sid == department_id)
            or (stype == "COURSE" and sid == course_id)
            for stype, sid in bindings
        )
        if not scope_matched:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="FACULTY_SCOPE_MISMATCH",
                title="Faculty Department or Course Scope Mismatch",
                detail=(
                    "Assigned faculty member's scope does not authorize teaching in this "
                    "department or course."
                ),
            )
        return user_obj

    # -----------------------------------------------------------------------
    # Snapshot & Conflict Evaluation Helpers
    # -----------------------------------------------------------------------

    async def _fetch_session_rows(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        timetable_ids: list[UUID],
    ) -> list[tuple[TimetableSessionItem, SessionSnapshot]]:
        if not timetable_ids:
            return []
        rows = (
            await db.execute(
                select(
                    TimetableSession,
                    Timetable.timezone,
                    CourseOffering.course_id,
                    Course.code,
                    Course.title,
                    Course.credits,
                    CourseSection.section_code,
                    CourseSection.section_name,
                    CourseSection.current_enrollment,
                    CourseSection.max_capacity,
                    User.full_name,
                    AcademicRoom.room_code,
                    AcademicRoom.room_name,
                    AcademicRoom.capacity,
                    AcademicRoom.status,
                )
                .join(
                    Timetable,
                    (Timetable.tenant_id == TimetableSession.tenant_id)
                    & (Timetable.id == TimetableSession.timetable_id),
                )
                .join(
                    CourseOffering,
                    (CourseOffering.tenant_id == TimetableSession.tenant_id)
                    & (CourseOffering.id == TimetableSession.course_offering_id),
                )
                .join(
                    Course,
                    (Course.tenant_id == CourseOffering.tenant_id)
                    & (Course.id == CourseOffering.course_id),
                )
                .join(
                    CourseSection,
                    (CourseSection.tenant_id == TimetableSession.tenant_id)
                    & (CourseSection.id == TimetableSession.course_section_id),
                )
                .join(
                    AcademicRoom,
                    (AcademicRoom.tenant_id == TimetableSession.tenant_id)
                    & (AcademicRoom.id == TimetableSession.room_id),
                )
                .outerjoin(User, User.id == TimetableSession.faculty_user_id)
                .where(
                    TimetableSession.tenant_id == tenant_id,
                    TimetableSession.timetable_id.in_(timetable_ids),
                )
                .execution_options(populate_existing=True)
            )
        ).all()

        results: list[tuple[TimetableSessionItem, SessionSnapshot]] = []
        for (
            sess,
            tt_tz,
            c_id,
            c_code,
            c_title,
            c_credits,
            sec_code,
            sec_name,
            sec_enr,
            sec_cap,
            fac_name,
            r_code,
            r_name,
            r_cap,
            r_status,
        ) in rows:
            dto = TimetableSessionItem(
                id=sess.id,
                tenant_id=sess.tenant_id,
                timetable_id=sess.timetable_id,
                course_offering_id=sess.course_offering_id,
                course_id=c_id,
                course_code=c_code,
                course_title=c_title,
                course_credits=c_credits,
                course_section_id=sess.course_section_id,
                section_code=sec_code,
                section_name=sec_name,
                section_enrollment=sec_enr,
                section_max_capacity=sec_cap,
                faculty_user_id=sess.faculty_user_id,
                faculty_name=fac_name,
                room_id=sess.room_id,
                room_code=r_code,
                room_name=r_name,
                room_capacity=r_cap,
                day_of_week=sess.day_of_week,
                start_time=sess.start_time,
                end_time=sess.end_time,
                effective_start_date=sess.effective_start_date,
                effective_end_date=sess.effective_end_date,
                session_type=sess.session_type,
                notes=sess.notes,
                created_at=sess.created_at,
                updated_at=sess.updated_at,
            )
            snap = SessionSnapshot(
                session_id=sess.id,
                timetable_id=sess.timetable_id,
                timetable_timezone=tt_tz,
                course_offering_id=sess.course_offering_id,
                course_code=c_code,
                course_section_id=sess.course_section_id,
                section_code=sec_code,
                section_enrollment=sec_enr,
                section_max_capacity=sec_cap,
                faculty_user_id=sess.faculty_user_id,
                faculty_name=fac_name,
                room_id=sess.room_id,
                room_code=r_code,
                room_capacity=r_cap,
                room_status=r_status,
                day_of_week=sess.day_of_week,
                start_time=sess.start_time,
                end_time=sess.end_time,
                effective_start_date=sess.effective_start_date,
                effective_end_date=sess.effective_end_date,
            )
            results.append((dto, snap))

        results.sort(
            key=lambda pair: (
                _DAY_SORT_ORDER.get(pair[0].day_of_week, 99),
                pair[0].start_time,
                pair[0].course_code,
                pair[0].section_code,
            )
        )
        return results

    async def _load_cross_context_published_ids(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        timetable: Timetable,
    ) -> list[UUID]:
        """Return latest published timetable IDs for OTHER contexts in the same term."""
        rows = (
            await db.execute(
                select(
                    Timetable.id,
                    Timetable.department_id,
                    Timetable.program_id,
                    Timetable.version_number,
                ).where(
                    Timetable.tenant_id == tenant_id,
                    Timetable.academic_term_id == timetable.academic_term_id,
                    Timetable.status == "published",
                )
            )
        ).all()

        latest_by_ctx: dict[tuple[UUID, UUID | None], tuple[int, UUID]] = {}
        own_ctx = (timetable.department_id, timetable.program_id)
        for tt_id, dept_id, prog_id, ver in rows:
            ctx = (dept_id, prog_id)
            if ctx == own_ctx:
                continue
            prev = latest_by_ctx.get(ctx)
            if prev is None or ver > prev[0]:
                latest_by_ctx[ctx] = (ver, tt_id)
        return [item[1] for item in latest_by_ctx.values()]

    async def _load_students_by_section(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        section_ids: set[UUID],
    ) -> dict[UUID, set[UUID]]:
        if not section_ids:
            return {}
        rows = (
            await db.execute(
                select(CourseRegistration.section_id, CourseRegistration.student_id).where(
                    CourseRegistration.tenant_id == tenant_id,
                    CourseRegistration.section_id.in_(list(section_ids)),
                    CourseRegistration.status == "registered",
                )
            )
        ).all()
        mapping: dict[UUID, set[UUID]] = {}
        for sec_id, stu_id in rows:
            mapping.setdefault(sec_id, set()).add(stu_id)
        return mapping

    async def _run_validation_for_timetable(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        timetable: Timetable,
        extra_candidate: SessionSnapshot | None = None,
        exclude_session_id: UUID | None = None,
    ) -> tuple[list[TimetableSessionItem], TimetableValidationResponse]:
        primary_pairs = await self._fetch_session_rows(
            db,
            tenant_id=tenant_id,
            timetable_ids=[timetable.id],
        )
        dtos = [pair[0] for pair in primary_pairs if pair[0].id != exclude_session_id]
        primary_snaps = [
            pair[1] for pair in primary_pairs if pair[1].session_id != exclude_session_id
        ]
        if extra_candidate is not None:
            primary_snaps.append(extra_candidate)

        comp_ids = await self._load_cross_context_published_ids(
            db,
            tenant_id=tenant_id,
            timetable=timetable,
        )
        comp_pairs = await self._fetch_session_rows(
            db,
            tenant_id=tenant_id,
            timetable_ids=comp_ids,
        )
        comp_snaps = [pair[1] for pair in comp_pairs]

        all_sec_ids = {s.course_section_id for s in primary_snaps} | {
            s.course_section_id for s in comp_snaps
        }
        students_by_sec = await self._load_students_by_section(
            db,
            tenant_id=tenant_id,
            section_ids=all_sec_ids,
        )
        conflicts = evaluate_sessions_conflicts(
            primary_sessions=primary_snaps,
            comparison_sessions=comp_snaps,
            students_by_section=students_by_sec,
        )
        blocking_count = sum(1 for c in conflicts if c.severity == "blocking")
        warning_count = sum(1 for c in conflicts if c.severity == "warning")
        validation = TimetableValidationResponse(
            timetable_id=timetable.id,
            tenant_id=tenant_id,
            status=timetable.status,
            checked_at=datetime.now(UTC),
            session_count=len(primary_snaps),
            has_blocking_conflicts=blocking_count > 0,
            blocking_count=blocking_count,
            warning_count=warning_count,
            conflicts=conflicts,
        )
        return dtos, validation

    # -----------------------------------------------------------------------
    # Timetable CRUD & Versioning
    # -----------------------------------------------------------------------

    def _serialize_timetable(
        self,
        tt: Timetable,
        *,
        year: AcademicYear,
        term: AcademicTerm,
        dept_code: str,
        dept_name: str,
        program: Program | None,
        session_count: int,
        blocking_conflict_count: int = 0,
    ) -> TimetableItem:
        return TimetableItem(
            id=tt.id,
            tenant_id=tt.tenant_id,
            academic_year_id=year.id,
            academic_year_code=year.code,
            academic_year_name=year.name,
            academic_term_id=term.id,
            academic_term_code=term.code,
            academic_term_name=term.name,
            academic_term_status=term.status,
            department_id=tt.department_id,
            department_code=dept_code,
            department_name=dept_name,
            program_id=program.id if program else None,
            program_code=program.code if program else None,
            program_name=program.name if program else None,
            version_number=tt.version_number,
            source_timetable_id=tt.source_timetable_id,
            name=tt.name,
            status=tt.status,
            timezone=tt.timezone,
            effective_start_date=tt.effective_start_date,
            effective_end_date=tt.effective_end_date,
            notes=tt.notes,
            session_count=session_count,
            blocking_conflict_count=blocking_conflict_count,
            submitted_for_review_at=tt.submitted_for_review_at,
            approved_at=tt.approved_at,
            published_at=tt.published_at,
            created_at=tt.created_at,
            updated_at=tt.updated_at,
        )

    async def _load_timetable_item(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        timetable_id: UUID,
    ) -> tuple[Timetable, TimetableItem] | None:
        row = (
            await db.execute(
                select(
                    Timetable,
                    AcademicYear,
                    AcademicTerm,
                    Department.code,
                    Department.name,
                    Program,
                )
                .join(
                    AcademicYear,
                    (AcademicYear.tenant_id == Timetable.tenant_id)
                    & (AcademicYear.id == Timetable.academic_year_id),
                )
                .join(
                    AcademicTerm,
                    (AcademicTerm.tenant_id == Timetable.tenant_id)
                    & (AcademicTerm.id == Timetable.academic_term_id),
                )
                .join(
                    Department,
                    (Department.tenant_id == Timetable.tenant_id)
                    & (Department.id == Timetable.department_id),
                )
                .outerjoin(
                    Program,
                    (Program.tenant_id == Timetable.tenant_id)
                    & (Program.id == Timetable.program_id),
                )
                .where(
                    Timetable.tenant_id == tenant_id,
                    Timetable.id == timetable_id,
                )
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if row is None:
            return None
        tt, year, term, dcode, dname, prog = row
        _, validation = await self._run_validation_for_timetable(
            db,
            tenant_id=tenant_id,
            timetable=tt,
        )
        return tt, self._serialize_timetable(
            tt,
            year=year,
            term=term,
            dept_code=dcode,
            dept_name=dname,
            program=prog,
            session_count=validation.session_count,
            blocking_conflict_count=validation.blocking_count,
        )

    async def list_timetables(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        academic_term_id: UUID | None = None,
        department_id: UUID | None = None,
        program_id: UUID | None = None,
        status_filter: str | None = None,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[TimetableItem], int]:
        scope = resolve_institutional_scope_filter(
            identity=identity,
            permission="academic.timetable.view",
        )
        if not scope.has_access:
            return [], 0
        filters = [Timetable.tenant_id == tenant_ctx.tenant_id]
        if not scope.institution_wide:
            if not scope.department_ids:
                return [], 0
            filters.append(Timetable.department_id.in_(scope.department_ids))
        if academic_term_id is not None:
            filters.append(Timetable.academic_term_id == academic_term_id)
        if department_id is not None:
            filters.append(Timetable.department_id == department_id)
        if program_id is not None:
            filters.append(Timetable.program_id == program_id)
        if status_filter is not None:
            filters.append(Timetable.status == status_filter)
        if q and q.strip():
            term_q = f"%{q.strip()}%"
            filters.append(or_(Timetable.name.ilike(term_q), AcademicTerm.code.ilike(term_q)))

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            total = int(
                (
                    await db.execute(
                        select(func.count(Timetable.id))
                        .select_from(Timetable)
                        .join(
                            AcademicTerm,
                            (AcademicTerm.tenant_id == Timetable.tenant_id)
                            & (AcademicTerm.id == Timetable.academic_term_id),
                        )
                        .where(*filters)
                    )
                ).scalar_one()
            )
            rows = (
                await db.execute(
                    select(
                        Timetable,
                        AcademicYear,
                        AcademicTerm,
                        Department.code,
                        Department.name,
                        Program,
                    )
                    .join(
                        AcademicYear,
                        (AcademicYear.tenant_id == Timetable.tenant_id)
                        & (AcademicYear.id == Timetable.academic_year_id),
                    )
                    .join(
                        AcademicTerm,
                        (AcademicTerm.tenant_id == Timetable.tenant_id)
                        & (AcademicTerm.id == Timetable.academic_term_id),
                    )
                    .join(
                        Department,
                        (Department.tenant_id == Timetable.tenant_id)
                        & (Department.id == Timetable.department_id),
                    )
                    .outerjoin(
                        Program,
                        (Program.tenant_id == Timetable.tenant_id)
                        & (Program.id == Timetable.program_id),
                    )
                    .where(*filters)
                    .order_by(AcademicTerm.start_date.desc(), Timetable.version_number.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()

            tt_ids = [r[0].id for r in rows]
            count_map: dict[UUID, int] = {}
            if tt_ids:
                cnt_rows = (
                    await db.execute(
                        select(TimetableSession.timetable_id, func.count(TimetableSession.id))
                        .where(
                            TimetableSession.tenant_id == tenant_ctx.tenant_id,
                            TimetableSession.timetable_id.in_(tt_ids),
                        )
                        .group_by(TimetableSession.timetable_id)
                    )
                ).all()
                count_map = {tid: int(cnt) for tid, cnt in cnt_rows}

            items = []
            for tt, year, term, dcode, dname, prog in rows:
                _, validation = await self._run_validation_for_timetable(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    timetable=tt,
                )
                items.append(
                    self._serialize_timetable(
                        tt,
                        year=year,
                        term=term,
                        dept_code=dcode,
                        dept_name=dname,
                        program=prog,
                        session_count=count_map.get(tt.id, 0),
                        blocking_conflict_count=validation.blocking_count,
                    )
                )
            return items, total

    async def get_timetable_detail(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        timetable_id: UUID,
    ) -> TimetableDetailItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            loaded = await self._load_timetable_item(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable_id=timetable_id,
            )
            if loaded is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="TIMETABLE_NOT_FOUND",
                    title="Timetable Not Found",
                    detail="Timetable not found in this university.",
                )
            tt, summary = loaded
            await self._authorize_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.timetable.view",
                department_id=tt.department_id,
                resource_type="timetable",
                resource_id=tt.id,
            )
            sessions, validation = await self._run_validation_for_timetable(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable=tt,
            )
            return TimetableDetailItem(
                **summary.model_dump(),
                sessions=sessions,
                validation=validation,
            )

    async def get_timetable_versions(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        timetable_id: UUID,
    ) -> list[TimetableItem]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            anchor = (
                await db.execute(
                    select(Timetable).where(
                        Timetable.tenant_id == tenant_ctx.tenant_id,
                        Timetable.id == timetable_id,
                    )
                )
            ).scalar_one_or_none()
            if anchor is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="TIMETABLE_NOT_FOUND",
                    title="Timetable Not Found",
                    detail="Timetable not found in this university.",
                )
            await self._authorize_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.timetable.view",
                department_id=anchor.department_id,
                resource_type="timetable",
                resource_id=anchor.id,
            )
            prog_clause = (
                Timetable.program_id == anchor.program_id
                if anchor.program_id is not None
                else Timetable.program_id.is_(None)
            )
            rows = (
                await db.execute(
                    select(
                        Timetable,
                        AcademicYear,
                        AcademicTerm,
                        Department.code,
                        Department.name,
                        Program,
                    )
                    .join(
                        AcademicYear,
                        (AcademicYear.tenant_id == Timetable.tenant_id)
                        & (AcademicYear.id == Timetable.academic_year_id),
                    )
                    .join(
                        AcademicTerm,
                        (AcademicTerm.tenant_id == Timetable.tenant_id)
                        & (AcademicTerm.id == Timetable.academic_term_id),
                    )
                    .join(
                        Department,
                        (Department.tenant_id == Timetable.tenant_id)
                        & (Department.id == Timetable.department_id),
                    )
                    .outerjoin(
                        Program,
                        (Program.tenant_id == Timetable.tenant_id)
                        & (Program.id == Timetable.program_id),
                    )
                    .where(
                        Timetable.tenant_id == tenant_ctx.tenant_id,
                        Timetable.academic_term_id == anchor.academic_term_id,
                        Timetable.department_id == anchor.department_id,
                        prog_clause,
                    )
                    .order_by(Timetable.version_number.desc())
                )
            ).all()
            items = []
            for tt, year, term, dcode, dname, prog in rows:
                _, validation = await self._run_validation_for_timetable(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    timetable=tt,
                )
                items.append(
                    self._serialize_timetable(
                        tt,
                        year=year,
                        term=term,
                        dept_code=dcode,
                        dept_name=dname,
                        program=prog,
                        session_count=validation.session_count,
                        blocking_conflict_count=validation.blocking_count,
                    )
                )
            return items

    async def create_timetable(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: TimetableCreateRequest,
    ) -> TimetableItem:
        await self._authorize_target(
            identity=identity,
            tenant_ctx=tenant_ctx,
            permission="academic.timetable.manage",
            department_id=payload.department_id,
            resource_type="department",
            resource_id=payload.department_id,
        )
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            term = (
                await db.execute(
                    select(AcademicTerm).where(
                        AcademicTerm.tenant_id == tenant_ctx.tenant_id,
                        AcademicTerm.id == payload.academic_term_id,
                    )
                )
            ).scalar_one_or_none()
            if term is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ACADEMIC_TERM_NOT_FOUND",
                    title="Academic Term Not Found",
                    detail="Academic term not found in this university.",
                )
            if term.status not in {"draft", "active"}:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="TERM_NOT_ELIGIBLE_FOR_TIMETABLE",
                    title="Academic Term Closed",
                    detail="Timetables can only be created for draft or active academic terms.",
                )

            dept = (
                await db.execute(
                    select(Department).where(
                        Department.tenant_id == tenant_ctx.tenant_id,
                        Department.id == payload.department_id,
                        Department.status == "active",
                    )
                )
            ).scalar_one_or_none()
            if dept is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="DEPARTMENT_NOT_FOUND",
                    title="Department Not Found",
                    detail="Target department must exist and be active in this university.",
                )

            if payload.program_id is not None:
                prog = (
                    await db.execute(
                        select(Program).where(
                            Program.tenant_id == tenant_ctx.tenant_id,
                            Program.id == payload.program_id,
                        )
                    )
                ).scalar_one_or_none()
                if prog is None or prog.status == "archived":
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        code="PROGRAM_NOT_ELIGIBLE",
                        title="Program Not Eligible",
                        detail="Selected program does not exist or is archived.",
                    )
                if prog.department_id != payload.department_id:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        code="PROGRAM_DEPARTMENT_MISMATCH",
                        title="Program Department Mismatch",
                        detail="Selected program does not belong to the timetable department.",
                    )

            eff_start = payload.effective_start_date or term.start_date
            eff_end = payload.effective_end_date or term.end_date
            if eff_start < term.start_date or eff_end > term.end_date or eff_start > eff_end:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="TIMETABLE_DATES_OUT_OF_TERM",
                    title="Effective Dates Outside Term",
                    detail=(
                        f"Timetable dates must fall within term dates "
                        f"({term.start_date} to {term.end_date})."
                    ),
                )

            tz = payload.timezone
            if tz is None:
                tz = (
                    await db.execute(
                        select(TenantProfile.default_timezone).where(
                            TenantProfile.tenant_id == tenant_ctx.tenant_id
                        )
                    )
                ).scalar_one_or_none() or "Asia/Kolkata"

            await self._acquire_context_lock(
                db,
                tenant_id=tenant_ctx.tenant_id,
                academic_term_id=term.id,
                department_id=payload.department_id,
            )
            prog_clause = (
                Timetable.program_id == payload.program_id
                if payload.program_id is not None
                else Timetable.program_id.is_(None)
            )
            max_ver = int(
                (
                    await db.execute(
                        select(func.coalesce(func.max(Timetable.version_number), 0)).where(
                            Timetable.tenant_id == tenant_ctx.tenant_id,
                            Timetable.academic_term_id == term.id,
                            Timetable.department_id == payload.department_id,
                            prog_clause,
                        )
                    )
                ).scalar_one()
            )
            tt = Timetable(
                tenant_id=tenant_ctx.tenant_id,
                academic_year_id=term.academic_year_id,
                academic_term_id=term.id,
                department_id=payload.department_id,
                program_id=payload.program_id,
                version_number=max_ver + 1,
                source_timetable_id=None,
                name=_clean_text(payload.name) or payload.name.strip(),
                status="draft",
                timezone=tz,
                effective_start_date=eff_start,
                effective_end_date=eff_end,
                notes=_clean_text(payload.notes),
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(tt)
            try:
                await db.flush()
            except DBAPIError as exc:
                _raise_timetable_conflict(exc, fallback_detail="Unable to create timetable.")

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.timetable.created",
                resource_type="timetable",
                resource_id=tt.id,
                department_id=tt.department_id,
                reason_detail=f"v{tt.version_number}",
            )
            loaded = await self._load_timetable_item(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable_id=tt.id,
            )
            assert loaded is not None
            return loaded[1]

    async def update_timetable(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        timetable_id: UUID,
        payload: TimetableUpdateRequest,
    ) -> TimetableItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            tt = (
                await db.execute(
                    select(Timetable)
                    .where(
                        Timetable.tenant_id == tenant_ctx.tenant_id,
                        Timetable.id == timetable_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if tt is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="TIMETABLE_NOT_FOUND",
                    title="Timetable Not Found",
                    detail="Timetable not found in this university.",
                )
            await self._authorize_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.timetable.manage",
                department_id=tt.department_id,
                resource_type="timetable",
                resource_id=tt.id,
            )
            if tt.status == "published":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="TIMETABLE_PUBLISHED_IMMUTABLE",
                    title="Published Timetable Immutable",
                    detail="Published timetables cannot be modified; create a new draft version.",
                )
            if tt.status != "draft":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="TIMETABLE_NOT_DRAFT",
                    title="Timetable Not Editable",
                    detail="Return timetable to draft status before editing metadata.",
                )

            term = (
                await db.execute(
                    select(AcademicTerm).where(
                        AcademicTerm.tenant_id == tenant_ctx.tenant_id,
                        AcademicTerm.id == tt.academic_term_id,
                    )
                )
            ).scalar_one()

            new_start = payload.effective_start_date or tt.effective_start_date
            new_end = payload.effective_end_date or tt.effective_end_date
            if new_start < term.start_date or new_end > term.end_date or new_start > new_end:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="TIMETABLE_DATES_OUT_OF_TERM",
                    title="Effective Dates Outside Term",
                    detail="Effective dates must stay within parent academic term bounds.",
                )

            out_of_bounds_sessions = int(
                (
                    await db.execute(
                        select(func.count(TimetableSession.id)).where(
                            TimetableSession.tenant_id == tenant_ctx.tenant_id,
                            TimetableSession.timetable_id == tt.id,
                            or_(
                                TimetableSession.effective_start_date < new_start,
                                TimetableSession.effective_end_date > new_end,
                            ),
                        )
                    )
                ).scalar_one()
            )
            if out_of_bounds_sessions > 0:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="SESSIONS_OUTSIDE_TIMETABLE_DATES",
                    title="Sessions Outside Date Range",
                    detail="One or more existing sessions fall outside the proposed date range.",
                )

            if payload.name is not None:
                tt.name = _clean_text(payload.name) or tt.name
            if payload.timezone is not None:
                tt.timezone = payload.timezone
            tt.effective_start_date = new_start
            tt.effective_end_date = new_end
            if "notes" in payload.model_fields_set:
                tt.notes = _clean_text(payload.notes)
            tt.updated_by_user_id = identity.user_id

            try:
                await db.flush()
            except DBAPIError as exc:
                _raise_timetable_conflict(exc, fallback_detail="Unable to update timetable.")

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.timetable.updated",
                resource_type="timetable",
                resource_id=tt.id,
                department_id=tt.department_id,
            )
            loaded = await self._load_timetable_item(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable_id=tt.id,
            )
            assert loaded is not None
            return loaded[1]

    async def create_new_draft_version(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        source_timetable_id: UUID,
    ) -> TimetableDetailItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            source = (
                await db.execute(
                    select(Timetable).where(
                        Timetable.tenant_id == tenant_ctx.tenant_id,
                        Timetable.id == source_timetable_id,
                    )
                )
            ).scalar_one_or_none()
            if source is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="TIMETABLE_NOT_FOUND",
                    title="Timetable Not Found",
                    detail="Source timetable not found in this university.",
                )

            await self._authorize_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.timetable.manage",
                department_id=source.department_id,
                resource_type="timetable",
                resource_id=source.id,
            )

            await self._acquire_context_lock(
                db,
                tenant_id=tenant_ctx.tenant_id,
                academic_term_id=source.academic_term_id,
                department_id=source.department_id,
            )
            prog_clause = (
                Timetable.program_id == source.program_id
                if source.program_id is not None
                else Timetable.program_id.is_(None)
            )
            max_ver = int(
                (
                    await db.execute(
                        select(func.coalesce(func.max(Timetable.version_number), 0)).where(
                            Timetable.tenant_id == tenant_ctx.tenant_id,
                            Timetable.academic_term_id == source.academic_term_id,
                            Timetable.department_id == source.department_id,
                            prog_clause,
                        )
                    )
                ).scalar_one()
            )

            new_tt = Timetable(
                tenant_id=tenant_ctx.tenant_id,
                academic_year_id=source.academic_year_id,
                academic_term_id=source.academic_term_id,
                department_id=source.department_id,
                program_id=source.program_id,
                version_number=max_ver + 1,
                source_timetable_id=source.id,
                name=source.name,
                status="draft",
                timezone=source.timezone,
                effective_start_date=source.effective_start_date,
                effective_end_date=source.effective_end_date,
                notes=source.notes,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(new_tt)
            try:
                await db.flush()
            except DBAPIError as exc:
                _raise_timetable_conflict(exc, fallback_detail="Unable to fork timetable version.")

            source_sessions = (
                await db.execute(
                    select(TimetableSession).where(
                        TimetableSession.tenant_id == tenant_ctx.tenant_id,
                        TimetableSession.timetable_id == source.id,
                    )
                )
            ).scalars()
            for sess in source_sessions:
                db.add(
                    TimetableSession(
                        tenant_id=tenant_ctx.tenant_id,
                        timetable_id=new_tt.id,
                        course_offering_id=sess.course_offering_id,
                        course_section_id=sess.course_section_id,
                        faculty_user_id=sess.faculty_user_id,
                        room_id=sess.room_id,
                        day_of_week=sess.day_of_week,
                        start_time=sess.start_time,
                        end_time=sess.end_time,
                        effective_start_date=sess.effective_start_date,
                        effective_end_date=sess.effective_end_date,
                        session_type=sess.session_type,
                        notes=sess.notes,
                        created_by_user_id=identity.user_id,
                        updated_by_user_id=identity.user_id,
                    )
                )
            await db.flush()

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.timetable.version_created",
                resource_type="timetable",
                resource_id=new_tt.id,
                department_id=new_tt.department_id,
                reason_detail=f"v{new_tt.version_number} from v{source.version_number}",
            )
            loaded = await self._load_timetable_item(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable_id=new_tt.id,
            )
            assert loaded is not None
            tt_obj, summary = loaded
            sessions, validation = await self._run_validation_for_timetable(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable=tt_obj,
            )
            return TimetableDetailItem(
                **summary.model_dump(),
                sessions=sessions,
                validation=validation,
            )

    # -----------------------------------------------------------------------
    # Timetable Lifecycle Transitions
    # -----------------------------------------------------------------------

    async def submit_for_review(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        timetable_id: UUID,
        notes: str | None = None,
    ) -> TimetableItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            tt = (
                await db.execute(
                    select(Timetable)
                    .where(
                        Timetable.tenant_id == tenant_ctx.tenant_id,
                        Timetable.id == timetable_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if tt is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="TIMETABLE_NOT_FOUND",
                    title="Timetable Not Found",
                    detail="Timetable not found in this university.",
                )
            await self._authorize_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.timetable.manage",
                department_id=tt.department_id,
                resource_type="timetable",
                resource_id=tt.id,
            )
            if tt.status != "draft":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="INVALID_TIMETABLE_TRANSITION",
                    title="Invalid Lifecycle Transition",
                    detail=f"Cannot submit timetable in '{tt.status}' status for review.",
                )

            _, validation = await self._run_validation_for_timetable(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable=tt,
            )
            if validation.session_count == 0:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="TIMETABLE_EMPTY",
                    title="Timetable Has No Sessions",
                    detail="Schedule at least one session before submitting for review.",
                )
            if validation.has_blocking_conflicts:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="TIMETABLE_HAS_CONFLICTS",
                    title="Unresolved Schedule Conflicts",
                    detail=(
                        f"Resolve {validation.blocking_count} blocking conflict(s) before "
                        "submitting timetable for review."
                    ),
                )

            tt.status = "review"
            tt.submitted_for_review_at = datetime.now(UTC)
            tt.submitted_for_review_by_user_id = identity.user_id
            if notes is not None:
                tt.notes = _clean_text(notes)
            tt.updated_by_user_id = identity.user_id
            await db.flush()

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.timetable.submitted_for_review",
                resource_type="timetable",
                resource_id=tt.id,
                department_id=tt.department_id,
            )
            loaded = await self._load_timetable_item(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable_id=tt.id,
            )
            assert loaded is not None
            return loaded[1]

    async def return_to_draft(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        timetable_id: UUID,
        notes: str | None = None,
    ) -> TimetableItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            tt = (
                await db.execute(
                    select(Timetable)
                    .where(
                        Timetable.tenant_id == tenant_ctx.tenant_id,
                        Timetable.id == timetable_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if tt is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="TIMETABLE_NOT_FOUND",
                    title="Timetable Not Found",
                    detail="Timetable not found in this university.",
                )
            # Review or manage permission within scope can return a pre-published revision to draft
            decision_rev = evaluate_institutional_authorization(
                identity=identity,
                permission="academic.timetable.review",
                target=ResourceTarget(
                    tenant_id=tenant_ctx.tenant_id, department_id=tt.department_id
                ),
            )
            if not decision_rev.allowed:
                await self._authorize_target(
                    identity=identity,
                    tenant_ctx=tenant_ctx,
                    permission="academic.timetable.manage",
                    department_id=tt.department_id,
                    resource_type="timetable",
                    resource_id=tt.id,
                )

            if tt.status == "published":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="TIMETABLE_PUBLISHED_IMMUTABLE",
                    title="Published Timetable Immutable",
                    detail="Published timetables cannot revert to draft; fork a new version.",
                )
            if tt.status not in {"review", "approved"}:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="INVALID_TIMETABLE_TRANSITION",
                    title="Invalid Lifecycle Transition",
                    detail=f"Timetable in '{tt.status}' status cannot return to draft.",
                )

            tt.status = "draft"
            tt.approved_at = None
            tt.approved_by_user_id = None
            if notes is not None:
                tt.notes = _clean_text(notes)
            tt.updated_by_user_id = identity.user_id
            await db.flush()

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.timetable.returned_to_draft",
                resource_type="timetable",
                resource_id=tt.id,
                department_id=tt.department_id,
            )
            loaded = await self._load_timetable_item(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable_id=tt.id,
            )
            assert loaded is not None
            return loaded[1]

    async def approve_timetable(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        timetable_id: UUID,
        notes: str | None = None,
    ) -> TimetableItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            tt = (
                await db.execute(
                    select(Timetable)
                    .where(
                        Timetable.tenant_id == tenant_ctx.tenant_id,
                        Timetable.id == timetable_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if tt is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="TIMETABLE_NOT_FOUND",
                    title="Timetable Not Found",
                    detail="Timetable not found in this university.",
                )
            await self._authorize_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.timetable.approve",
                department_id=tt.department_id,
                resource_type="timetable",
                resource_id=tt.id,
            )
            if tt.status != "review":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="INVALID_TIMETABLE_TRANSITION",
                    title="Review Required Before Approval",
                    detail=(
                        f"Timetable must be in 'review' status before approval (got '{tt.status}')."
                    ),
                )

            _, validation = await self._run_validation_for_timetable(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable=tt,
            )
            if validation.has_blocking_conflicts:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="TIMETABLE_HAS_CONFLICTS",
                    title="Unresolved Schedule Conflicts",
                    detail=(
                        f"Cannot approve timetable with {validation.blocking_count} "
                        "blocking conflict(s)."
                    ),
                )

            tt.status = "approved"
            tt.approved_at = datetime.now(UTC)
            tt.approved_by_user_id = identity.user_id
            if notes is not None:
                tt.notes = _clean_text(notes)
            tt.updated_by_user_id = identity.user_id
            await db.flush()

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.timetable.approved",
                resource_type="timetable",
                resource_id=tt.id,
                department_id=tt.department_id,
            )
            loaded = await self._load_timetable_item(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable_id=tt.id,
            )
            assert loaded is not None
            return loaded[1]

    async def publish_timetable(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        timetable_id: UUID,
        notes: str | None = None,
    ) -> TimetableItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            # First locate term_id to serialize concurrent cross-department publications per term
            tt_pre = (
                await db.execute(
                    select(Timetable).where(
                        Timetable.tenant_id == tenant_ctx.tenant_id,
                        Timetable.id == timetable_id,
                    )
                )
            ).scalar_one_or_none()
            if tt_pre is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="TIMETABLE_NOT_FOUND",
                    title="Timetable Not Found",
                    detail="Timetable not found in this university.",
                )

            await self._authorize_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.timetable.publish",
                department_id=tt_pre.department_id,
                resource_type="timetable",
                resource_id=tt_pre.id,
            )

            await self._acquire_publication_lock(
                db,
                tenant_id=tenant_ctx.tenant_id,
                academic_term_id=tt_pre.academic_term_id,
            )
            tt = (
                await db.execute(
                    select(Timetable)
                    .where(
                        Timetable.tenant_id == tenant_ctx.tenant_id,
                        Timetable.id == timetable_id,
                    )
                    .with_for_update()
                )
            ).scalar_one()

            if tt.status == "published":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="TIMETABLE_ALREADY_PUBLISHED",
                    title="Already Published",
                    detail="This timetable version has already been published.",
                )
            if tt.status != "approved":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="INVALID_TIMETABLE_TRANSITION",
                    title="Approval Required Before Publication",
                    detail=(
                        f"Timetable must be 'approved' before publication (got '{tt.status}')."
                    ),
                )

            _, validation = await self._run_validation_for_timetable(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable=tt,
            )
            if validation.has_blocking_conflicts:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="TIMETABLE_HAS_CONFLICTS",
                    title="Blocking Conflicts Prevent Publication",
                    detail=(
                        f"Cannot publish timetable while {validation.blocking_count} blocking "
                        "conflict(s) exist."
                    ),
                )

            tt.status = "published"
            tt.published_at = datetime.now(UTC)
            tt.published_by_user_id = identity.user_id
            if notes is not None:
                tt.notes = _clean_text(notes)
            tt.updated_by_user_id = identity.user_id
            await db.flush()

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.timetable.published",
                resource_type="timetable",
                resource_id=tt.id,
                department_id=tt.department_id,
                reason_detail=f"v{tt.version_number}",
            )
            loaded = await self._load_timetable_item(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable_id=tt.id,
            )
            assert loaded is not None
            return loaded[1]

    # -----------------------------------------------------------------------
    # Session Management & Validation
    # -----------------------------------------------------------------------

    async def _prepare_session_candidate(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        timetable: Timetable,
        course_section_id: UUID,
        room_id: UUID,
        faculty_user_id: UUID | None,
        day_of_week: str,
        start_time,
        end_time,
        eff_start,
        eff_end,
        candidate_session_id: UUID,
    ) -> tuple[CourseOffering, SessionSnapshot]:
        if start_time >= end_time:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="INVALID_SESSION_TIME_WINDOW",
                title="Invalid Time Window",
                detail="Session start_time must be strictly earlier than end_time.",
            )
        if eff_start > eff_end:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="INVALID_SESSION_DATE_RANGE",
                title="Invalid Date Range",
                detail="Session effective_start_date must be on or before effective_end_date.",
            )
        if eff_start < timetable.effective_start_date or eff_end > timetable.effective_end_date:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="SESSION_OUTSIDE_TIMETABLE_DATES",
                title="Session Outside Timetable Dates",
                detail=(
                    f"Session effective dates must stay within timetable window "
                    f"({timetable.effective_start_date} to {timetable.effective_end_date})."
                ),
            )

        sec_row = (
            await db.execute(
                select(CourseSection, CourseOffering, Course)
                .join(
                    CourseOffering,
                    (CourseOffering.tenant_id == CourseSection.tenant_id)
                    & (CourseOffering.id == CourseSection.offering_id),
                )
                .join(
                    Course,
                    (Course.tenant_id == CourseOffering.tenant_id)
                    & (Course.id == CourseOffering.course_id),
                )
                .where(
                    CourseSection.tenant_id == tenant_id,
                    CourseSection.id == course_section_id,
                )
            )
        ).one_or_none()
        if sec_row is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="SECTION_NOT_FOUND",
                title="Course Section Not Found",
                detail="Course section not found in this university.",
            )
        section, offering, course = sec_row

        if section.status == "archived" or offering.status == "archived":
            raise CampusOSError(
                status_code=status.HTTP_409_CONFLICT,
                code="SECTION_OR_OFFERING_ARCHIVED",
                title="Section Archived",
                detail="Archived offerings or sections cannot be scheduled.",
            )
        if offering.academic_term_id != timetable.academic_term_id:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="TERM_MISMATCH",
                title="Academic Term Mismatch",
                detail="Course offering belongs to a different academic term than this timetable.",
            )
        if offering.department_id != timetable.department_id:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="DEPARTMENT_MISMATCH",
                title="Department Mismatch",
                detail="Course offering belongs to a different department than this timetable.",
            )
        if (
            timetable.program_id is not None
            and offering.program_id is not None
            and offering.program_id != timetable.program_id
        ):
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="PROGRAM_MISMATCH",
                title="Program Mismatch",
                detail="Course offering is restricted to a different program.",
            )

        room = (
            await db.execute(
                select(AcademicRoom).where(
                    AcademicRoom.tenant_id == tenant_id,
                    AcademicRoom.id == room_id,
                )
            )
        ).scalar_one_or_none()
        if room is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="ROOM_NOT_FOUND",
                title="Room Not Found",
                detail="Assigned room not found in this university.",
            )
        if room.status != "active":
            raise CampusOSError(
                status_code=status.HTTP_409_CONFLICT,
                code="ROOM_NOT_ACTIVE",
                title="Room Inactive",
                detail=f"Room {room.room_code} is '{room.status}' and cannot be scheduled.",
            )
        if room.department_id is not None and room.department_id != timetable.department_id:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="ROOM_DEPARTMENT_MISMATCH",
                title="Room Department Mismatch",
                detail="Assigned room is restricted to another department.",
            )

        faculty_name: str | None = None
        if faculty_user_id is not None:
            fac_user = await self._validate_faculty_assignment(
                db,
                tenant_id=tenant_id,
                faculty_user_id=faculty_user_id,
                department_id=offering.department_id,
                course_id=course.id,
            )
            faculty_name = fac_user.full_name

        snap = SessionSnapshot(
            session_id=candidate_session_id,
            timetable_id=timetable.id,
            timetable_timezone=timetable.timezone,
            course_offering_id=offering.id,
            course_code=course.code,
            course_section_id=section.id,
            section_code=section.section_code,
            section_enrollment=section.current_enrollment,
            section_max_capacity=section.max_capacity,
            faculty_user_id=faculty_user_id,
            faculty_name=faculty_name,
            room_id=room.id,
            room_code=room.room_code,
            room_capacity=room.capacity,
            room_status=room.status,
            day_of_week=day_of_week,
            start_time=start_time,
            end_time=end_time,
            effective_start_date=eff_start,
            effective_end_date=eff_end,
        )
        return offering, snap

    async def list_sessions(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        timetable_id: UUID,
    ) -> list[TimetableSessionItem]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            tt = (
                await db.execute(
                    select(Timetable).where(
                        Timetable.tenant_id == tenant_ctx.tenant_id,
                        Timetable.id == timetable_id,
                    )
                )
            ).scalar_one_or_none()
            if tt is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="TIMETABLE_NOT_FOUND",
                    title="Timetable Not Found",
                    detail="Timetable not found in this university.",
                )
            await self._authorize_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.timetable.view",
                department_id=tt.department_id,
                resource_type="timetable",
                resource_id=tt.id,
            )
            pairs = await self._fetch_session_rows(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable_ids=[tt.id],
            )
            return [pair[0] for pair in pairs]

    async def get_session(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        session_id: UUID,
    ) -> TimetableSessionItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            row = (
                await db.execute(
                    select(TimetableSession.timetable_id, Timetable.department_id)
                    .join(
                        Timetable,
                        (Timetable.tenant_id == TimetableSession.tenant_id)
                        & (Timetable.id == TimetableSession.timetable_id),
                    )
                    .where(
                        TimetableSession.tenant_id == tenant_ctx.tenant_id,
                        TimetableSession.id == session_id,
                    )
                )
            ).one_or_none()
            if row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="SESSION_NOT_FOUND",
                    title="Timetable Session Not Found",
                    detail="Timetable session not found in this university.",
                )
            tt_id, dept_id = row
            await self._authorize_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.timetable.view",
                department_id=dept_id,
                resource_type="timetable_session",
                resource_id=session_id,
            )
            pairs = await self._fetch_session_rows(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable_ids=[tt_id],
            )
            found = next((pair[0] for pair in pairs if pair[0].id == session_id), None)
            assert found is not None
            return found

    async def check_proposed_session(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        timetable_id: UUID,
        payload: TimetableSessionCheckRequest,
    ) -> TimetableValidationResponse:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            tt = (
                await db.execute(
                    select(Timetable).where(
                        Timetable.tenant_id == tenant_ctx.tenant_id,
                        Timetable.id == timetable_id,
                    )
                )
            ).scalar_one_or_none()
            if tt is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="TIMETABLE_NOT_FOUND",
                    title="Timetable Not Found",
                    detail="Timetable not found in this university.",
                )
            await self._authorize_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.timetable.conflict.view",
                department_id=tt.department_id,
                resource_type="timetable",
                resource_id=tt.id,
            )
            eff_start = payload.effective_start_date or tt.effective_start_date
            eff_end = payload.effective_end_date or tt.effective_end_date
            candidate_id = payload.exclude_session_id or UUID(int=0)
            _, candidate_snap = await self._prepare_session_candidate(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable=tt,
                course_section_id=payload.course_section_id,
                room_id=payload.room_id,
                faculty_user_id=payload.faculty_user_id,
                day_of_week=payload.day_of_week,
                start_time=payload.start_time,
                end_time=payload.end_time,
                eff_start=eff_start,
                eff_end=eff_end,
                candidate_session_id=candidate_id,
            )
            _, validation = await self._run_validation_for_timetable(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable=tt,
                extra_candidate=candidate_snap,
                exclude_session_id=payload.exclude_session_id,
            )
            return validation

    async def create_session(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        timetable_id: UUID,
        payload: TimetableSessionCreateRequest,
        strict_conflicts: bool = False,
    ) -> TimetableSessionWriteResponse:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            tt = (
                await db.execute(
                    select(Timetable)
                    .where(
                        Timetable.tenant_id == tenant_ctx.tenant_id,
                        Timetable.id == timetable_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if tt is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="TIMETABLE_NOT_FOUND",
                    title="Timetable Not Found",
                    detail="Timetable not found in this university.",
                )
            await self._authorize_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.timetable.manage",
                department_id=tt.department_id,
                resource_type="timetable",
                resource_id=tt.id,
            )
            if tt.status == "published":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="TIMETABLE_PUBLISHED_IMMUTABLE",
                    title="Published Timetable Immutable",
                    detail="Cannot add sessions to a published timetable; fork a new version.",
                )
            if tt.status != "draft":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="TIMETABLE_NOT_DRAFT",
                    title="Timetable Not Editable",
                    detail="Sessions can only be added while timetable is in draft status.",
                )

            eff_start = payload.effective_start_date or tt.effective_start_date
            eff_end = payload.effective_end_date or tt.effective_end_date
            offering, candidate_snap = await self._prepare_session_candidate(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable=tt,
                course_section_id=payload.course_section_id,
                room_id=payload.room_id,
                faculty_user_id=payload.faculty_user_id,
                day_of_week=payload.day_of_week,
                start_time=payload.start_time,
                end_time=payload.end_time,
                eff_start=eff_start,
                eff_end=eff_end,
                candidate_session_id=UUID(int=0),
            )

            if strict_conflicts:
                _, pre_val = await self._run_validation_for_timetable(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    timetable=tt,
                    extra_candidate=candidate_snap,
                )
                if pre_val.has_blocking_conflicts:
                    first = next(c for c in pre_val.conflicts if c.severity == "blocking")
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="SCHEDULE_CONFLICT_DETECTED",
                        title="Schedule Conflict Detected",
                        detail=first.explanation,
                    )

            sess = TimetableSession(
                tenant_id=tenant_ctx.tenant_id,
                timetable_id=tt.id,
                course_offering_id=offering.id,
                course_section_id=payload.course_section_id,
                faculty_user_id=payload.faculty_user_id,
                room_id=payload.room_id,
                day_of_week=payload.day_of_week,
                start_time=payload.start_time,
                end_time=payload.end_time,
                effective_start_date=eff_start,
                effective_end_date=eff_end,
                session_type=payload.session_type,
                notes=_clean_text(payload.notes),
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(sess)
            try:
                await db.flush()
            except DBAPIError as exc:
                _raise_timetable_conflict(exc, fallback_detail="Unable to add timetable session.")

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.timetable.session_created",
                resource_type="timetable_session",
                resource_id=sess.id,
                department_id=tt.department_id,
                reason_detail=f"{sess.day_of_week} {sess.start_time}-{sess.end_time}",
            )
            items, validation = await self._run_validation_for_timetable(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable=tt,
            )
            created_item = next(item for item in items if item.id == sess.id)
            return TimetableSessionWriteResponse(session=created_item, validation=validation)

    async def update_session(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        session_id: UUID,
        payload: TimetableSessionUpdateRequest,
        strict_conflicts: bool = False,
    ) -> TimetableSessionWriteResponse:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            sess = (
                await db.execute(
                    select(TimetableSession)
                    .where(
                        TimetableSession.tenant_id == tenant_ctx.tenant_id,
                        TimetableSession.id == session_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if sess is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="SESSION_NOT_FOUND",
                    title="Timetable Session Not Found",
                    detail="Timetable session not found in this university.",
                )

            tt = (
                await db.execute(
                    select(Timetable)
                    .where(
                        Timetable.tenant_id == tenant_ctx.tenant_id,
                        Timetable.id == sess.timetable_id,
                    )
                    .with_for_update()
                )
            ).scalar_one()

            await self._authorize_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.timetable.manage",
                department_id=tt.department_id,
                resource_type="timetable_session",
                resource_id=sess.id,
            )
            if tt.status == "published":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="TIMETABLE_PUBLISHED_IMMUTABLE",
                    title="Published Timetable Immutable",
                    detail="Sessions in a published timetable cannot be modified.",
                )
            if tt.status != "draft":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="TIMETABLE_NOT_DRAFT",
                    title="Timetable Not Editable",
                    detail="Return timetable to draft status before editing sessions.",
                )

            new_sec_id = payload.course_section_id or sess.course_section_id
            new_room_id = payload.room_id or sess.room_id
            new_faculty_id = (
                payload.faculty_user_id
                if "faculty_user_id" in payload.model_fields_set
                else sess.faculty_user_id
            )
            new_day = payload.day_of_week or sess.day_of_week
            new_start = payload.start_time or sess.start_time
            new_end = payload.end_time or sess.end_time
            new_eff_start = payload.effective_start_date or sess.effective_start_date
            new_eff_end = payload.effective_end_date or sess.effective_end_date

            offering, candidate_snap = await self._prepare_session_candidate(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable=tt,
                course_section_id=new_sec_id,
                room_id=new_room_id,
                faculty_user_id=new_faculty_id,
                day_of_week=new_day,
                start_time=new_start,
                end_time=new_end,
                eff_start=new_eff_start,
                eff_end=new_eff_end,
                candidate_session_id=sess.id,
            )

            if strict_conflicts:
                _, pre_val = await self._run_validation_for_timetable(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    timetable=tt,
                    extra_candidate=candidate_snap,
                    exclude_session_id=sess.id,
                )
                if pre_val.has_blocking_conflicts:
                    first = next(c for c in pre_val.conflicts if c.severity == "blocking")
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="SCHEDULE_CONFLICT_DETECTED",
                        title="Schedule Conflict Detected",
                        detail=first.explanation,
                    )

            sess.course_offering_id = offering.id
            sess.course_section_id = new_sec_id
            sess.room_id = new_room_id
            sess.faculty_user_id = new_faculty_id
            sess.day_of_week = new_day
            sess.start_time = new_start
            sess.end_time = new_end
            sess.effective_start_date = new_eff_start
            sess.effective_end_date = new_eff_end
            if payload.session_type is not None:
                sess.session_type = payload.session_type
            if "notes" in payload.model_fields_set:
                sess.notes = _clean_text(payload.notes)
            sess.updated_by_user_id = identity.user_id

            try:
                await db.flush()
            except DBAPIError as exc:
                _raise_timetable_conflict(
                    exc, fallback_detail="Unable to update timetable session."
                )

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.timetable.session_updated",
                resource_type="timetable_session",
                resource_id=sess.id,
                department_id=tt.department_id,
            )
            items, validation = await self._run_validation_for_timetable(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable=tt,
            )
            updated_item = next(item for item in items if item.id == sess.id)
            return TimetableSessionWriteResponse(session=updated_item, validation=validation)

    async def delete_session(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        session_id: UUID,
    ) -> TimetableValidationResponse:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            sess = (
                await db.execute(
                    select(TimetableSession)
                    .where(
                        TimetableSession.tenant_id == tenant_ctx.tenant_id,
                        TimetableSession.id == session_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if sess is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="SESSION_NOT_FOUND",
                    title="Timetable Session Not Found",
                    detail="Timetable session not found in this university.",
                )

            tt = (
                await db.execute(
                    select(Timetable)
                    .where(
                        Timetable.tenant_id == tenant_ctx.tenant_id,
                        Timetable.id == sess.timetable_id,
                    )
                    .with_for_update()
                )
            ).scalar_one()

            await self._authorize_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.timetable.manage",
                department_id=tt.department_id,
                resource_type="timetable_session",
                resource_id=sess.id,
            )
            if tt.status == "published":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="TIMETABLE_PUBLISHED_IMMUTABLE",
                    title="Published Timetable Immutable",
                    detail="Sessions cannot be removed from a published timetable.",
                )
            if tt.status != "draft":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="TIMETABLE_NOT_DRAFT",
                    title="Timetable Not Editable",
                    detail="Return timetable to draft status before removing sessions.",
                )

            await db.execute(
                delete(TimetableSession).where(
                    TimetableSession.tenant_id == tenant_ctx.tenant_id,
                    TimetableSession.id == sess.id,
                )
            )
            try:
                await db.flush()
            except DBAPIError as exc:
                _raise_timetable_conflict(
                    exc, fallback_detail="Unable to remove timetable session."
                )

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.timetable.session_removed",
                resource_type="timetable_session",
                resource_id=sess.id,
                department_id=tt.department_id,
            )
            _, validation = await self._run_validation_for_timetable(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable=tt,
            )
            return validation

    async def validate_timetable(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        timetable_id: UUID,
    ) -> TimetableValidationResponse:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            tt = (
                await db.execute(
                    select(Timetable).where(
                        Timetable.tenant_id == tenant_ctx.tenant_id,
                        Timetable.id == timetable_id,
                    )
                )
            ).scalar_one_or_none()
            if tt is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="TIMETABLE_NOT_FOUND",
                    title="Timetable Not Found",
                    detail="Timetable not found in this university.",
                )
            await self._authorize_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.timetable.conflict.view",
                department_id=tt.department_id,
                resource_type="timetable",
                resource_id=tt.id,
            )
            _, validation = await self._run_validation_for_timetable(
                db,
                tenant_id=tenant_ctx.tenant_id,
                timetable=tt,
            )
            return validation
