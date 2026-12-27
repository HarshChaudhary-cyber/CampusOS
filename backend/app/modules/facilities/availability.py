"""Shared concurrency-safe room availability and scheduling impact verification."""

from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.modules.academics.conflict_service import resolve_iana_tzinfo
from app.modules.academics.models import (
    AcademicRoom,
    Course,
    CourseOffering,
    Timetable,
    TimetableSession,
)
from app.modules.examinations.models import Examination, ExaminationSession
from app.modules.facilities.models import (
    FacilityBuilding,
    FacilityCampus,
    FacilityFloor,
    FacilityMaintenanceRequest,
    FacilityRoom,
)
from app.modules.facilities.schemas import RoomScheduleImpactSlot

# Transaction-local advisory lock namespace (`FACR`) serializing legacy room linking
# against concurrent academic/exam room scheduling.
_FACILITY_ROOM_LINK_LOCK_NS = 0x46414352


async def acquire_academic_room_link_advisory_lock(
    db: AsyncSession,
    *,
    academic_room_id: UUID,
    exclusive: bool,
) -> None:
    """
    Serialize academic room linking (`link_academic_room` EXCLUSIVE) against unlinked room
    availability checks (`validate_academic_room_operational_and_lock` SHARED) using strict DAG:
    `[Academic/Exam locks] -> FACR(academic_room_id) -> facility_rooms -> academic_rooms`.
    """
    fn = "pg_advisory_xact_lock" if exclusive else "pg_advisory_xact_lock_shared"
    await db.execute(
        text(f"SELECT {fn}(:ns, hashtext(CAST(:rid AS text)))"),
        {"ns": _FACILITY_ROOM_LINK_LOCK_NS, "rid": str(academic_room_id)},
    )


def _resolve_session_utc_interval(
    occ_date: date, start_t: time, end_t: time, tz_name: str
) -> tuple[datetime, datetime]:
    tz = resolve_iana_tzinfo(tz_name or "UTC")
    utc_s = datetime.combine(occ_date, start_t, tzinfo=tz).astimezone(UTC)
    utc_e = datetime.combine(occ_date, end_t, tzinfo=tz).astimezone(UTC)
    return utc_s, utc_e


def _utc_intervals_overlap(
    a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime
) -> bool:
    return a_start < b_end and b_start < a_end


def _window_overlaps_maintenance(
    req: FacilityMaintenanceRequest,
    *,
    start_date: date | None,
    end_date: date | None,
    tz_name: str | None,
    start_time: time | None,
    end_time: time | None,
) -> bool:
    """
    Determine whether a blocking maintenance request overlaps the proposed schedule.

    Policy:
      - Unbounded blocking maintenance (`maintenance_start_at` and `maintenance_end_at` both NULL)
        blocks all new academic and examination assignments.
      - Open-ended start (`maintenance_start_at IS NOT NULL, maintenance_end_at IS NULL`) blocks
        schedules from `maintenance_start_at` onward.
      - Bounded `[maintenance_start_at, maintenance_end_at)` blocks overlapping exact exam windows
        (when `start_date == end_date` and `start_time`/`end_time` are supplied) or overlapping
        timetable date spans `[start_date, end_date]` (conservative calendar-day overlap in
        `tz_name` so recurring weekly classes do not schedule across active maintenance closures).
    """
    m_start = req.maintenance_start_at
    m_end = req.maintenance_end_at
    if m_start is None and m_end is None:
        return True
    if start_date is None and end_date is None:
        return True

    tz = resolve_iana_tzinfo(tz_name or "UTC")
    eff_start_d = start_date or end_date
    eff_end_d = end_date or start_date
    assert eff_start_d is not None and eff_end_d is not None

    if start_time is not None and end_time is not None and eff_start_d == eff_end_d:
        sched_start_utc, sched_end_utc = _resolve_session_utc_interval(
            eff_start_d, start_time, end_time, tz_name or "UTC"
        )
    else:
        sched_start_utc = datetime.combine(eff_start_d, time.min, tzinfo=tz).astimezone(UTC)
        sched_end_utc = datetime.combine(
            eff_end_d + timedelta(days=1), time.min, tzinfo=tz
        ).astimezone(UTC)

    return not (m_start is not None and sched_end_utc <= m_start) and not (
        m_end is not None and sched_start_utc >= m_end
    )


async def validate_academic_room_operational_and_lock(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    academic_room_id: UUID,
    start_date: date | None = None,
    end_date: date | None = None,
    tz_name: str | None = None,
    start_time: time | None = None,
    end_time: time | None = None,
    lock_academic_exclusive: bool = False,
    not_found_code: str = "ROOM_NOT_FOUND",
) -> AcademicRoom:
    """
    Lock and verify an `AcademicRoom` and its linked canonical `FacilityRoom` (if linked) in
    canonical deadlock-free order:
    `facility_rooms -> academic_rooms -> facility_maintenance_requests`.

    Locks remain held until the calling academic/examination transaction commits, preventing
    blocking-maintenance creation (`facility_rooms FOR UPDATE`), room status transitions
    (`facility_rooms FOR UPDATE`), and maintenance status changes from racing concurrently
    with new room assignments.
    """
    initial_link = (
        await db.execute(
            select(AcademicRoom.facility_room_id).where(
                AcademicRoom.tenant_id == tenant_id,
                AcademicRoom.id == academic_room_id,
            )
        )
    ).one_or_none()
    if initial_link is None:
        raise CampusOSError(
            status_code=status.HTTP_404_NOT_FOUND,
            code=not_found_code,
            title="Room Not Found",
            detail="Assigned room not found in this university.",
        )

    linked_fac_id: UUID | None = initial_link[0]
    if linked_fac_id is None:
        await acquire_academic_room_link_advisory_lock(
            db, academic_room_id=academic_room_id, exclusive=False
        )
        refreshed_link = (
            await db.execute(
                select(AcademicRoom.facility_room_id).where(
                    AcademicRoom.tenant_id == tenant_id,
                    AcademicRoom.id == academic_room_id,
                )
            )
        ).one_or_none()
        if refreshed_link is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code=not_found_code,
                title="Room Not Found",
                detail="Assigned room not found in this university.",
            )
        linked_fac_id = refreshed_link[0]

    fac_room: FacilityRoom | None = None
    if linked_fac_id is not None:
        fac_room = (
            await db.execute(
                select(FacilityRoom)
                .where(
                    FacilityRoom.tenant_id == tenant_id,
                    FacilityRoom.id == linked_fac_id,
                )
                .with_for_update(read=True)
            )
        ).scalar_one_or_none()

    room = (
        await db.execute(
            select(AcademicRoom)
            .where(
                AcademicRoom.tenant_id == tenant_id,
                AcademicRoom.id == academic_room_id,
            )
            .with_for_update(read=not lock_academic_exclusive)
        )
    ).scalar_one_or_none()
    if room is None:
        raise CampusOSError(
            status_code=status.HTTP_404_NOT_FOUND,
            code=not_found_code,
            title="Room Not Found",
            detail="Assigned room not found in this university.",
        )

    if room.facility_room_id is not None and (
        fac_room is None or fac_room.id != room.facility_room_id
    ):
        fac_room = (
            await db.execute(
                select(FacilityRoom)
                .where(
                    FacilityRoom.tenant_id == tenant_id,
                    FacilityRoom.id == room.facility_room_id,
                )
                .with_for_update(read=True)
            )
        ).scalar_one_or_none()

    if fac_room is not None:
        if fac_room.operational_status != "operational":
            raise CampusOSError(
                status_code=status.HTTP_409_CONFLICT,
                code="ROOM_NOT_ACTIVE",
                title="Facility Room Unavailable",
                detail=(
                    f"Facility room '{fac_room.room_code}' is currently "
                    f"'{fac_room.operational_status}' and cannot receive new scheduling."
                ),
            )
        hierarchy = (
            await db.execute(
                select(
                    FacilityCampus.operational_status,
                    FacilityBuilding.operational_status,
                    FacilityFloor.operational_status,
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
                    FacilityCampus.tenant_id == tenant_id,
                    FacilityCampus.id == fac_room.campus_id,
                    FacilityBuilding.id == fac_room.building_id,
                    FacilityFloor.id == fac_room.floor_id,
                )
            )
        ).one()
        c_status, b_status, f_status = hierarchy
        if c_status != "active" or b_status != "active" or f_status != "active":
            raise CampusOSError(
                status_code=status.HTTP_409_CONFLICT,
                code="ROOM_NOT_ACTIVE",
                title="Facility Location Unavailable",
                detail=(
                    f"Facility location for room '{fac_room.room_code}' is currently inactive or "
                    f"under maintenance (campus={c_status}, building={b_status}, floor={f_status})."
                ),
            )

        blocking_reqs = (
            (
                await db.execute(
                    select(FacilityMaintenanceRequest)
                    .where(
                        FacilityMaintenanceRequest.tenant_id == tenant_id,
                        FacilityMaintenanceRequest.room_id == fac_room.id,
                        FacilityMaintenanceRequest.blocks_scheduling.is_(True),
                        FacilityMaintenanceRequest.status.in_(
                            ("submitted", "acknowledged", "assigned", "in_progress")
                        ),
                    )
                    .with_for_update(read=True)
                )
            )
            .scalars()
            .all()
        )
        for req in blocking_reqs:
            if _window_overlaps_maintenance(
                req,
                start_date=start_date,
                end_date=end_date,
                tz_name=tz_name,
                start_time=start_time,
                end_time=end_time,
            ):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="ROOM_MAINTENANCE_BLOCKED",
                    title="Room Blocked by Maintenance",
                    detail=(
                        f"Room '{fac_room.room_code}' has active blocking maintenance request "
                        f"'{req.request_number}' ({req.status})."
                    ),
                )

    if room.status != "active":
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="ROOM_NOT_ACTIVE",
            title="Room Inactive",
            detail=f"Room {room.room_code} is '{room.status}' and cannot be scheduled.",
        )
    return room


async def compute_room_schedule_impact(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    academic_room_id: UUID | None,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> tuple[list[RoomScheduleImpactSlot], list[RoomScheduleImpactSlot]]:
    """
    Inspect non-cancelled / active timetable & examination schedules using `academic_room_id`
    without modifying or cancelling any historical or published schedule.
    """
    if academic_room_id is None:
        return [], []

    tt_rows = (
        await db.execute(
            select(TimetableSession, Timetable, Course.code)
            .join(
                Timetable,
                and_(
                    Timetable.tenant_id == TimetableSession.tenant_id,
                    Timetable.id == TimetableSession.timetable_id,
                ),
            )
            .join(
                CourseOffering,
                and_(
                    CourseOffering.tenant_id == TimetableSession.tenant_id,
                    CourseOffering.id == TimetableSession.course_offering_id,
                ),
            )
            .join(
                Course,
                and_(
                    Course.tenant_id == CourseOffering.tenant_id,
                    Course.id == CourseOffering.course_id,
                ),
            )
            .where(
                TimetableSession.tenant_id == tenant_id,
                TimetableSession.room_id == academic_room_id,
            )
            .order_by(TimetableSession.day_of_week.asc(), TimetableSession.start_time.asc())
        )
    ).all()

    tt_impacts: list[RoomScheduleImpactSlot] = []
    for sess, tt, course_code in tt_rows:
        if window_start is not None or window_end is not None:
            tz = resolve_iana_tzinfo(tt.timezone)
            sess_start = datetime.combine(
                sess.effective_start_date, time.min, tzinfo=tz
            ).astimezone(UTC)
            sess_end = datetime.combine(
                sess.effective_end_date + timedelta(days=1), time.min, tzinfo=tz
            ).astimezone(UTC)
            if window_end is not None and sess_start >= window_end:
                continue
            if window_start is not None and sess_end <= window_start:
                continue
        tt_impacts.append(
            RoomScheduleImpactSlot(
                schedule_kind="timetable_session",
                schedule_id=sess.id,
                parent_id=tt.id,
                parent_status=tt.status,
                code_or_name=tt.name,
                course_code=str(course_code),
                day_or_date=(
                    f"{sess.day_of_week} ({sess.effective_start_date.isoformat()}.."
                    f"{sess.effective_end_date.isoformat()})"
                ),
                start_time=sess.start_time,
                end_time=sess.end_time,
                timezone=tt.timezone,
            )
        )

    ex_rows = (
        await db.execute(
            select(ExaminationSession, Examination, Course.code)
            .join(
                Examination,
                and_(
                    Examination.tenant_id == ExaminationSession.tenant_id,
                    Examination.id == ExaminationSession.examination_id,
                ),
            )
            .join(
                CourseOffering,
                and_(
                    CourseOffering.tenant_id == Examination.tenant_id,
                    CourseOffering.id == Examination.course_offering_id,
                ),
            )
            .join(
                Course,
                and_(
                    Course.tenant_id == CourseOffering.tenant_id,
                    Course.id == CourseOffering.course_id,
                ),
            )
            .where(
                ExaminationSession.tenant_id == tenant_id,
                ExaminationSession.room_id == academic_room_id,
                ExaminationSession.status != "cancelled",
            )
            .order_by(
                ExaminationSession.session_date.asc(),
                ExaminationSession.start_time.asc(),
            )
        )
    ).all()

    ex_impacts: list[RoomScheduleImpactSlot] = []
    for ex_sess, exam, course_code in ex_rows:
        if window_start is not None or window_end is not None:
            ex_utc_s, ex_utc_e = _resolve_session_utc_interval(
                ex_sess.session_date,
                ex_sess.start_time,
                ex_sess.end_time,
                ex_sess.timezone,
            )
            if window_start is not None and window_end is not None:
                if not _utc_intervals_overlap(ex_utc_s, ex_utc_e, window_start, window_end):
                    continue
            elif (window_end is not None and ex_utc_s >= window_end) or (
                window_start is not None and ex_utc_e <= window_start
            ):
                continue
        ex_impacts.append(
            RoomScheduleImpactSlot(
                schedule_kind="examination_session",
                schedule_id=ex_sess.id,
                parent_id=exam.id,
                parent_status=exam.status,
                code_or_name=exam.code,
                course_code=str(course_code),
                day_or_date=ex_sess.session_date.isoformat(),
                start_time=ex_sess.start_time,
                end_time=ex_sess.end_time,
                timezone=ex_sess.timezone,
            )
        )

    return tt_impacts, ex_impacts
