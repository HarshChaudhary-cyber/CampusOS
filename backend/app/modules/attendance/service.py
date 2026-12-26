from datetime import UTC, date, datetime, timedelta
from typing import Any, NoReturn
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, case, func, or_, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.logging import correlation_id_ctx
from app.core.security import PermissionScope, RoleKey, UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.academics.models import (
    AcademicRoom,
    AcademicTerm,
    Course,
    CourseOffering,
    CourseRegistration,
    CourseSection,
    Timetable,
    TimetableSession,
)
from app.modules.access.catalog import ROLE_PERMISSION_MATRIX
from app.modules.access.dependencies import record_authz_denial
from app.modules.access.evaluator import (
    ResourceTarget,
    evaluate_institutional_authorization,
    resolve_institutional_scope_filter,
)
from app.modules.access.models import Department
from app.modules.admissions.models import Applicant
from app.modules.attendance.models import (
    AttendanceAuditEvent,
    AttendanceRecord,
    AttendanceSession,
)
from app.modules.attendance.schemas import (
    AttendanceAuditEventItem,
    AttendanceCorrectionRequest,
    AttendanceRecordMarkInput,
    AttendanceRecordsUpsertRequest,
    AttendanceReopenRequest,
    AttendanceRosterEntry,
    AttendanceSessionCreateRequest,
    AttendanceSessionDetailItem,
    AttendanceSessionItem,
    AttendanceSummaryCounts,
    ScheduledOccurrenceItem,
    SectionAttendanceSummaryItem,
    StudentAttendanceSummaryItem,
    StudentSelfAttendanceResponse,
)
from app.modules.auth.models import User
from app.modules.sis.models import Student

_PYTHON_WEEKDAY_TO_NAME: tuple[str, ...] = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)

_MAX_OCCURRENCE_RANGE_DAYS = 62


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


def _raise_attendance_conflict(exc: DBAPIError, *, fallback_detail: str) -> NoReturn:
    constraint, sqlstate, msg = _extract_pg_detail(exc)
    if sqlstate in {"40P01", "40001"}:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="ATTENDANCE_CONCURRENCY_CONFLICT",
            title="Concurrent Attendance Modification",
            detail=(
                "A concurrent attendance update or lifecycle change conflicted with this "
                "operation. Please reload and retry."
            ),
        ) from exc
    if "uq_att_sessions_tenant_tt_occ_date" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="ATTENDANCE_SESSION_ALREADY_EXISTS",
            title="Attendance Session Already Exists",
            detail="An attendance session has already been opened for this class occurrence.",
        ) from exc
    if "uq_att_records_session_student" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="ATTENDANCE_RECORD_CONFLICT",
            title="Concurrent Student Attendance Write",
            detail="A concurrent attendance update occurred for the same student; please retry.",
        ) from exc
    if "ATTENDANCE_SESSION_LOCKED" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="ATTENDANCE_SESSION_LOCKED",
            title="Attendance Session Locked",
            detail="Attendance session is locked; authorized correction/reopen is required.",
        ) from exc
    if "ATTENDANCE_SESSION_SUBMITTED" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="ATTENDANCE_SESSION_NOT_OPEN",
            title="Attendance Session Submitted",
            detail="Attendance session is already submitted; reopen or use correction.",
        ) from exc
    raise CampusOSError(
        status_code=status.HTTP_409_CONFLICT,
        code="ATTENDANCE_INTEGRITY_CONFLICT",
        title="Attendance Integrity Conflict",
        detail=fallback_detail,
    ) from exc


def _binding_covers_target(
    *,
    role_scope_type: PermissionScope,
    role_scope_id: UUID | None,
    department_id: UUID,
    course_id: UUID | None,
) -> bool:
    if role_scope_type == PermissionScope.INSTITUTION:
        return True
    if role_scope_type == PermissionScope.DEPARTMENT:
        return role_scope_id is not None and role_scope_id == department_id
    if role_scope_type == PermissionScope.COURSE:
        return role_scope_id is not None and course_id is not None and role_scope_id == course_id
    return False


def _has_non_faculty_oversight(
    *,
    identity: UserIdentity,
    permission: str,
    department_id: UUID,
    course_id: UUID | None,
) -> bool:
    for binding in identity.roles:
        if binding.role == RoleKey.FACULTY:
            continue
        if permission not in ROLE_PERMISSION_MATRIX.get(binding.role, ()):
            continue
        if _binding_covers_target(
            role_scope_type=binding.scope_type,
            role_scope_id=binding.scope_id,
            department_id=department_id,
            course_id=course_id,
        ):
            return True
    return False


def _oversight_scope_breakdown(
    *,
    identity: UserIdentity,
    permission: str,
) -> tuple[bool, set[UUID], set[UUID], bool, set[UUID], set[UUID]]:
    """
    Separate institutional/departmental oversight bindings from `RoleKey.FACULTY` bindings
    so faculty users only see/manage classes where `faculty_user_id == identity.user_id`.
    """
    oversight_inst = False
    oversight_depts: set[UUID] = set()
    oversight_courses: set[UUID] = set()
    faculty_inst = False
    faculty_depts: set[UUID] = set()
    faculty_courses: set[UUID] = set()

    for binding in identity.roles:
        if permission not in ROLE_PERMISSION_MATRIX.get(binding.role, ()):
            continue
        if binding.role == RoleKey.FACULTY:
            if binding.scope_type == PermissionScope.INSTITUTION:
                faculty_inst = True
            elif binding.scope_type == PermissionScope.DEPARTMENT and binding.scope_id is not None:
                faculty_depts.add(binding.scope_id)
            elif binding.scope_type == PermissionScope.COURSE and binding.scope_id is not None:
                faculty_courses.add(binding.scope_id)
        else:
            if binding.scope_type == PermissionScope.INSTITUTION:
                oversight_inst = True
            elif binding.scope_type == PermissionScope.DEPARTMENT and binding.scope_id is not None:
                oversight_depts.add(binding.scope_id)
            elif binding.scope_type == PermissionScope.COURSE and binding.scope_id is not None:
                oversight_courses.add(binding.scope_id)

    return (
        oversight_inst,
        oversight_depts,
        oversight_courses,
        faculty_inst,
        faculty_depts,
        faculty_courses,
    )


def _compute_attendance_rate(
    *, present_count: int, late_count: int, excused_count: int, total_marked: int
) -> float | None:
    if total_marked <= 0:
        return None
    attended = present_count + late_count + excused_count
    return round((attended / total_marked) * 100.0, 2)


def _empty_summary(eligible_count: int = 0) -> AttendanceSummaryCounts:
    return AttendanceSummaryCounts(
        eligible_count=eligible_count,
        marked_count=0,
        unmarked_count=eligible_count,
        present_count=0,
        absent_count=0,
        late_count=0,
        excused_count=0,
    )


def _build_summary_from_records(
    *,
    eligible_count: int,
    present_count: int,
    absent_count: int,
    late_count: int,
    excused_count: int,
) -> AttendanceSummaryCounts:
    marked = present_count + absent_count + late_count + excused_count
    return AttendanceSummaryCounts(
        eligible_count=eligible_count,
        marked_count=marked,
        unmarked_count=max(0, eligible_count - marked),
        present_count=present_count,
        absent_count=absent_count,
        late_count=late_count,
        excused_count=excused_count,
    )


class AttendanceManagementService:
    """Service layer for CampusOS Attendance Management Foundation (CAMPUSOS-014)."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db_manager = db_manager

    def _add_audit_event(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        attendance_session_id: UUID,
        actor_user_id: UUID,
        action: str,
        attendance_record_id: UUID | None = None,
        student_id: UUID | None = None,
        previous_status: str | None = None,
        new_status: str | None = None,
        reason: str | None = None,
        metadata_json: dict[str, Any] | None = None,
    ) -> None:
        db.add(
            AttendanceAuditEvent(
                tenant_id=tenant_id,
                attendance_session_id=attendance_session_id,
                attendance_record_id=attendance_record_id,
                student_id=student_id,
                actor_user_id=actor_user_id,
                action=action,
                previous_status=previous_status,
                new_status=new_status,
                reason=reason,
                metadata_json=metadata_json,
                correlation_id=correlation_id_ctx.get("-"),
                created_at=datetime.now(UTC),
            )
        )

    async def _authorize_teaching_target(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        permission: str,
        department_id: UUID,
        course_id: UUID,
        faculty_user_id: UUID | None,
        resource_type: str,
        resource_id: UUID,
    ) -> None:
        decision = evaluate_institutional_authorization(
            identity=identity,
            permission=permission,
            target=ResourceTarget(
                tenant_id=tenant_ctx.tenant_id,
                department_id=department_id,
                course_id=course_id,
                course_department_id=department_id,
            ),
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

        if not _has_non_faculty_oversight(
            identity=identity,
            permission=permission,
            department_id=department_id,
            course_id=course_id,
        ) and (faculty_user_id is None or faculty_user_id != identity.user_id):
            reason = (
                "Faculty may only view or manage attendance for their own assigned "
                "teaching sessions."
            )
            await record_authz_denial(
                self._db_manager,
                actor_user_id=identity.user_id,
                tenant_id=tenant_ctx.tenant_id,
                membership_id=identity.membership_id,
                action=f"{permission}.faculty_scope_denied",
                resource_type=resource_type,
                resource_id=str(resource_id),
                reason=reason,
            )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="ATTENDANCE_FACULTY_NOT_ASSIGNED",
                title="Assigned Teaching Session Required",
                detail=reason,
            )

    def _build_teaching_scope_clause(
        self,
        *,
        identity: UserIdentity,
        permission: str,
        only_mine: bool,
    ) -> Any:
        scope = resolve_institutional_scope_filter(identity=identity, permission=permission)
        if not scope.has_access:
            return None

        (
            oversight_inst,
            oversight_depts,
            oversight_courses,
            faculty_inst,
            faculty_depts,
            faculty_courses,
        ) = _oversight_scope_breakdown(identity=identity, permission=permission)

        if only_mine:
            clauses = []
            if oversight_inst or faculty_inst:
                clauses.append(TimetableSession.faculty_user_id == identity.user_id)
            else:
                all_depts = oversight_depts | faculty_depts
                all_courses = oversight_courses | faculty_courses
                dept_course_ors = []
                if all_depts:
                    dept_course_ors.append(CourseOffering.department_id.in_(all_depts))
                if all_courses:
                    dept_course_ors.append(CourseOffering.course_id.in_(all_courses))
                if not dept_course_ors:
                    return None
                clauses.append(
                    and_(
                        TimetableSession.faculty_user_id == identity.user_id,
                        or_(*dept_course_ors),
                    )
                )
            return or_(*clauses)

        clauses: list[Any] = []
        if oversight_inst:
            return text("TRUE")
        if oversight_depts:
            clauses.append(CourseOffering.department_id.in_(oversight_depts))
        if oversight_courses:
            clauses.append(CourseOffering.course_id.in_(oversight_courses))

        if faculty_inst:
            clauses.append(TimetableSession.faculty_user_id == identity.user_id)
        else:
            fac_ors = []
            if faculty_depts:
                fac_ors.append(CourseOffering.department_id.in_(faculty_depts))
            if faculty_courses:
                fac_ors.append(CourseOffering.course_id.in_(faculty_courses))
            if fac_ors:
                clauses.append(
                    and_(
                        TimetableSession.faculty_user_id == identity.user_id,
                        or_(*fac_ors),
                    )
                )

        if not clauses:
            return None
        return or_(*clauses)

    async def _fetch_section_eligible_counts(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        section_ids: set[UUID],
    ) -> dict[UUID, int]:
        if not section_ids:
            return {}
        rows = (
            await db.execute(
                select(
                    CourseRegistration.section_id,
                    func.count(CourseRegistration.id),
                )
                .join(
                    Student,
                    and_(
                        Student.tenant_id == CourseRegistration.tenant_id,
                        Student.id == CourseRegistration.student_id,
                    ),
                )
                .where(
                    CourseRegistration.tenant_id == tenant_id,
                    CourseRegistration.section_id.in_(section_ids),
                    CourseRegistration.status == "registered",
                    Student.status == "enrolled",
                )
                .group_by(CourseRegistration.section_id)
            )
        ).all()
        return {sid: int(cnt) for sid, cnt in rows}

    async def _fetch_session_record_aggregates(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        session_ids: set[UUID],
    ) -> dict[UUID, tuple[int, int, int, int]]:
        if not session_ids:
            return {}
        rows = (
            await db.execute(
                select(
                    AttendanceRecord.attendance_session_id,
                    func.coalesce(
                        func.sum(case((AttendanceRecord.status == "present", 1), else_=0)),
                        0,
                    ),
                    func.coalesce(
                        func.sum(case((AttendanceRecord.status == "absent", 1), else_=0)),
                        0,
                    ),
                    func.coalesce(
                        func.sum(case((AttendanceRecord.status == "late", 1), else_=0)),
                        0,
                    ),
                    func.coalesce(
                        func.sum(case((AttendanceRecord.status == "excused", 1), else_=0)),
                        0,
                    ),
                )
                .where(
                    AttendanceRecord.tenant_id == tenant_id,
                    AttendanceRecord.attendance_session_id.in_(session_ids),
                )
                .group_by(AttendanceRecord.attendance_session_id)
            )
        ).all()
        return {sid: (int(p), int(a), int(late_cnt), int(e)) for sid, p, a, late_cnt, e in rows}

    # -----------------------------------------------------------------------
    # Scheduled Occurrences
    # -----------------------------------------------------------------------

    async def list_scheduled_occurrences(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        from_date: date | None = None,
        to_date: date | None = None,
        academic_term_id: UUID | None = None,
        department_id: UUID | None = None,
        course_section_id: UUID | None = None,
        only_mine: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[ScheduledOccurrenceItem], int]:
        start_d = from_date or date.today()
        end_d = to_date or (start_d + timedelta(days=6))
        if end_d < start_d:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="INVALID_DATE_RANGE",
                title="Invalid Date Range",
                detail="to_date must be on or after from_date.",
            )
        if (end_d - start_d).days > _MAX_OCCURRENCE_RANGE_DAYS:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="DATE_RANGE_TOO_WIDE",
                title="Date Range Too Wide",
                detail=(
                    "Scheduled occurrence lookup supports at most "
                    f"{_MAX_OCCURRENCE_RANGE_DAYS} days."
                ),
            )

        scope_clause = self._build_teaching_scope_clause(
            identity=identity,
            permission="attendance.session.view",
            only_mine=only_mine,
        )
        if scope_clause is None:
            return [], 0

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            filters = [
                TimetableSession.tenant_id == tenant_ctx.tenant_id,
                Timetable.status == "published",
                AcademicTerm.status != "archived",
                TimetableSession.effective_start_date <= end_d,
                TimetableSession.effective_end_date >= start_d,
                Timetable.effective_start_date <= end_d,
                Timetable.effective_end_date >= start_d,
                AcademicTerm.start_date <= end_d,
                AcademicTerm.end_date >= start_d,
                scope_clause,
            ]
            if academic_term_id is not None:
                filters.append(Timetable.academic_term_id == academic_term_id)
            if department_id is not None:
                filters.append(CourseOffering.department_id == department_id)
            if course_section_id is not None:
                filters.append(TimetableSession.course_section_id == course_section_id)

            stmt = (
                select(
                    TimetableSession,
                    Timetable,
                    AcademicTerm,
                    Department,
                    CourseOffering,
                    Course,
                    CourseSection,
                    AcademicRoom,
                    User.full_name,
                )
                .join(
                    Timetable,
                    and_(
                        Timetable.tenant_id == TimetableSession.tenant_id,
                        Timetable.id == TimetableSession.timetable_id,
                    ),
                )
                .join(
                    AcademicTerm,
                    and_(
                        AcademicTerm.tenant_id == Timetable.tenant_id,
                        AcademicTerm.id == Timetable.academic_term_id,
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
                    Department,
                    and_(
                        Department.tenant_id == CourseOffering.tenant_id,
                        Department.id == CourseOffering.department_id,
                    ),
                )
                .join(
                    Course,
                    and_(
                        Course.tenant_id == CourseOffering.tenant_id,
                        Course.id == CourseOffering.course_id,
                    ),
                )
                .join(
                    CourseSection,
                    and_(
                        CourseSection.tenant_id == TimetableSession.tenant_id,
                        CourseSection.offering_id == TimetableSession.course_offering_id,
                        CourseSection.id == TimetableSession.course_section_id,
                    ),
                )
                .join(
                    AcademicRoom,
                    and_(
                        AcademicRoom.tenant_id == TimetableSession.tenant_id,
                        AcademicRoom.id == TimetableSession.room_id,
                    ),
                )
                .outerjoin(User, User.id == TimetableSession.faculty_user_id)
                .where(*filters)
            )
            tt_rows = (await db.execute(stmt)).all()
            if not tt_rows:
                return [], 0

            # Expand scheduled weekday occurrences in the requested inclusive range.
            expanded: list[tuple[date, Any]] = []
            for row in tt_rows:
                tt_sess, tt, term = row[0], row[1], row[2]
                win_start = max(
                    start_d,
                    tt_sess.effective_start_date,
                    tt.effective_start_date,
                    term.start_date,
                )
                win_end = min(
                    end_d,
                    tt_sess.effective_end_date,
                    tt.effective_end_date,
                    term.end_date,
                )
                if win_end < win_start:
                    continue
                target_wd = _PYTHON_WEEKDAY_TO_NAME.index(tt_sess.day_of_week)
                delta_days = (target_wd - win_start.weekday()) % 7
                cur = win_start + timedelta(days=delta_days)
                while cur <= win_end:
                    expanded.append((cur, row))
                    cur += timedelta(days=7)

            expanded.sort(
                key=lambda pair: (
                    pair[0],
                    pair[1][0].start_time,
                    pair[1][5].code,
                    pair[1][6].section_code,
                )
            )
            total = len(expanded)
            paged = expanded[offset : offset + limit]
            if not paged:
                return [], total

            tt_session_ids = {row[0].id for _, row in paged}
            section_ids = {row[6].id for _, row in paged}
            dates_needed = {occ_date for occ_date, _ in paged}

            existing_sessions_rows = (
                (
                    await db.execute(
                        select(AttendanceSession).where(
                            AttendanceSession.tenant_id == tenant_ctx.tenant_id,
                            AttendanceSession.timetable_session_id.in_(tt_session_ids),
                            AttendanceSession.occurrence_date.in_(dates_needed),
                        )
                    )
                )
                .scalars()
                .all()
            )
            existing_map = {
                (s.timetable_session_id, s.occurrence_date): s for s in existing_sessions_rows
            }
            existing_ids = {s.id for s in existing_sessions_rows}
            eligible_counts = await self._fetch_section_eligible_counts(
                db, tenant_id=tenant_ctx.tenant_id, section_ids=section_ids
            )
            record_aggs = await self._fetch_session_record_aggregates(
                db, tenant_id=tenant_ctx.tenant_id, session_ids=existing_ids
            )

            items: list[ScheduledOccurrenceItem] = []
            for occ_date, row in paged:
                tt_sess, tt, term, dept, offering, course, section, room, fac_name = row
                existing = existing_map.get((tt_sess.id, occ_date))
                elig_cnt = eligible_counts.get(section.id, 0)
                if existing is not None:
                    p, a, late_cnt, e = record_aggs.get(existing.id, (0, 0, 0, 0))
                    summary: AttendanceSummaryCounts | None = _build_summary_from_records(
                        eligible_count=elig_cnt,
                        present_count=p,
                        absent_count=a,
                        late_count=late_cnt,
                        excused_count=e,
                    )
                else:
                    summary = None

                occ_target = ResourceTarget(
                    tenant_id=tenant_ctx.tenant_id,
                    department_id=offering.department_id,
                    course_id=offering.course_id,
                    course_department_id=offering.department_id,
                )
                can_create_perm = evaluate_institutional_authorization(
                    identity=identity,
                    permission="attendance.session.create",
                    target=occ_target,
                ).allowed
                can_mark_perm = evaluate_institutional_authorization(
                    identity=identity,
                    permission="attendance.record.mark",
                    target=occ_target,
                ).allowed
                is_assigned_or_oversight = (
                    tt_sess.faculty_user_id == identity.user_id
                    or _has_non_faculty_oversight(
                        identity=identity,
                        permission="attendance.session.create",
                        department_id=offering.department_id,
                        course_id=offering.course_id,
                    )
                )
                is_mark_assigned_or_oversight = (
                    tt_sess.faculty_user_id == identity.user_id
                    or _has_non_faculty_oversight(
                        identity=identity,
                        permission="attendance.record.mark",
                        department_id=offering.department_id,
                        course_id=offering.course_id,
                    )
                )
                can_open = existing is None and can_create_perm and is_assigned_or_oversight
                can_mark = (
                    existing is not None
                    and existing.status == "open"
                    and can_mark_perm
                    and is_mark_assigned_or_oversight
                )

                items.append(
                    ScheduledOccurrenceItem(
                        timetable_id=tt.id,
                        timetable_name=tt.name,
                        timetable_timezone=tt.timezone,
                        timetable_session_id=tt_sess.id,
                        academic_year_id=tt.academic_year_id,
                        academic_term_id=term.id,
                        academic_term_code=term.code,
                        academic_term_name=term.name,
                        department_id=dept.id,
                        department_code=dept.code,
                        department_name=dept.name,
                        course_offering_id=offering.id,
                        course_code=course.code,
                        course_title=course.title,
                        course_section_id=section.id,
                        section_code=section.section_code,
                        section_name=section.section_name,
                        room_id=room.id,
                        room_code=room.room_code,
                        room_name=room.room_name,
                        faculty_user_id=tt_sess.faculty_user_id,
                        faculty_name=fac_name,
                        session_type=tt_sess.session_type,
                        day_of_week=tt_sess.day_of_week,
                        occurrence_date=occ_date,
                        scheduled_start_time=tt_sess.start_time,
                        scheduled_end_time=tt_sess.end_time,
                        eligible_student_count=elig_cnt,
                        attendance_session_id=existing.id if existing else None,
                        attendance_status=existing.status if existing else None,  # type: ignore[arg-type]
                        summary=summary,
                        can_open=can_open,
                        can_mark=can_mark,
                    )
                )
            return items, total

    # -----------------------------------------------------------------------
    # Attendance Sessions
    # -----------------------------------------------------------------------

    async def list_attendance_sessions(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        from_date: date | None = None,
        to_date: date | None = None,
        academic_term_id: UUID | None = None,
        department_id: UUID | None = None,
        course_section_id: UUID | None = None,
        status_filter: str | None = None,
        only_mine: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AttendanceSessionItem], int]:
        scope_clause = self._build_teaching_scope_clause(
            identity=identity,
            permission="attendance.session.view",
            only_mine=only_mine,
        )
        if scope_clause is None:
            return [], 0

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            filters: list[Any] = [
                AttendanceSession.tenant_id == tenant_ctx.tenant_id,
                scope_clause,
            ]
            if from_date is not None:
                filters.append(AttendanceSession.occurrence_date >= from_date)
            if to_date is not None:
                filters.append(AttendanceSession.occurrence_date <= to_date)
            if academic_term_id is not None:
                filters.append(AttendanceSession.academic_term_id == academic_term_id)
            if department_id is not None:
                filters.append(AttendanceSession.department_id == department_id)
            if course_section_id is not None:
                filters.append(AttendanceSession.course_section_id == course_section_id)
            if status_filter is not None:
                filters.append(AttendanceSession.status == status_filter)

            base_from = (
                select(
                    AttendanceSession,
                    TimetableSession,
                    Timetable,
                    AcademicTerm,
                    Department,
                    CourseOffering,
                    Course,
                    CourseSection,
                    User.full_name,
                )
                .join(
                    TimetableSession,
                    and_(
                        TimetableSession.tenant_id == AttendanceSession.tenant_id,
                        TimetableSession.id == AttendanceSession.timetable_session_id,
                    ),
                )
                .join(
                    Timetable,
                    and_(
                        Timetable.tenant_id == AttendanceSession.tenant_id,
                        Timetable.id == AttendanceSession.timetable_id,
                    ),
                )
                .join(
                    AcademicTerm,
                    and_(
                        AcademicTerm.tenant_id == AttendanceSession.tenant_id,
                        AcademicTerm.id == AttendanceSession.academic_term_id,
                    ),
                )
                .join(
                    Department,
                    and_(
                        Department.tenant_id == AttendanceSession.tenant_id,
                        Department.id == AttendanceSession.department_id,
                    ),
                )
                .join(
                    CourseOffering,
                    and_(
                        CourseOffering.tenant_id == AttendanceSession.tenant_id,
                        CourseOffering.id == AttendanceSession.course_offering_id,
                    ),
                )
                .join(
                    Course,
                    and_(
                        Course.tenant_id == CourseOffering.tenant_id,
                        Course.id == CourseOffering.course_id,
                    ),
                )
                .join(
                    CourseSection,
                    and_(
                        CourseSection.tenant_id == AttendanceSession.tenant_id,
                        CourseSection.offering_id == AttendanceSession.course_offering_id,
                        CourseSection.id == AttendanceSession.course_section_id,
                    ),
                )
                .outerjoin(User, User.id == AttendanceSession.faculty_user_id)
                .where(*filters)
            )
            total = int(
                (
                    await db.execute(select(func.count()).select_from(base_from.subquery()))
                ).scalar_one()
            )
            if total == 0:
                return [], 0

            rows = (
                await db.execute(
                    base_from.order_by(
                        AttendanceSession.occurrence_date.desc(),
                        AttendanceSession.scheduled_start_time.desc(),
                        AttendanceSession.created_at.desc(),
                    )
                    .limit(limit)
                    .offset(offset)
                )
            ).all()

            session_ids = {r[0].id for r in rows}
            section_ids = {r[0].course_section_id for r in rows}
            eligible_counts = await self._fetch_section_eligible_counts(
                db, tenant_id=tenant_ctx.tenant_id, section_ids=section_ids
            )
            record_aggs = await self._fetch_session_record_aggregates(
                db, tenant_id=tenant_ctx.tenant_id, session_ids=session_ids
            )

            items = [
                self._serialize_session_item(
                    sess=r[0],
                    tt=r[2],
                    term=r[3],
                    dept=r[4],
                    course=r[6],
                    section=r[7],
                    faculty_name=r[8],
                    summary=_build_summary_from_records(
                        eligible_count=eligible_counts.get(r[0].course_section_id, 0),
                        present_count=record_aggs.get(r[0].id, (0, 0, 0, 0))[0],
                        absent_count=record_aggs.get(r[0].id, (0, 0, 0, 0))[1],
                        late_count=record_aggs.get(r[0].id, (0, 0, 0, 0))[2],
                        excused_count=record_aggs.get(r[0].id, (0, 0, 0, 0))[3],
                    ),
                )
                for r in rows
            ]
            return items, total

    def _serialize_session_item(
        self,
        *,
        sess: AttendanceSession,
        tt: Timetable,
        term: AcademicTerm,
        dept: Department,
        course: Course,
        section: CourseSection,
        faculty_name: str | None,
        summary: AttendanceSummaryCounts,
    ) -> AttendanceSessionItem:
        return AttendanceSessionItem(
            id=sess.id,
            tenant_id=sess.tenant_id,
            academic_year_id=sess.academic_year_id,
            academic_term_id=sess.academic_term_id,
            academic_term_code=term.code,
            academic_term_name=term.name,
            department_id=sess.department_id,
            department_code=dept.code,
            department_name=dept.name,
            timetable_id=sess.timetable_id,
            timetable_name=tt.name,
            timetable_session_id=sess.timetable_session_id,
            course_offering_id=sess.course_offering_id,
            course_code=course.code,
            course_title=course.title,
            course_section_id=sess.course_section_id,
            section_code=section.section_code,
            section_name=section.section_name,
            faculty_user_id=sess.faculty_user_id,
            faculty_name=faculty_name,
            occurrence_date=sess.occurrence_date,
            scheduled_start_time=sess.scheduled_start_time,
            scheduled_end_time=sess.scheduled_end_time,
            timezone=sess.timezone,
            status=sess.status,  # type: ignore[arg-type]
            notes=sess.notes,
            opened_at=sess.opened_at,
            opened_by_user_id=sess.opened_by_user_id,
            submitted_at=sess.submitted_at,
            submitted_by_user_id=sess.submitted_by_user_id,
            locked_at=sess.locked_at,
            locked_by_user_id=sess.locked_by_user_id,
            last_reopened_at=sess.last_reopened_at,
            last_reopened_by_user_id=sess.last_reopened_by_user_id,
            last_reopen_reason=sess.last_reopen_reason,
            created_at=sess.created_at,
            updated_at=sess.updated_at,
            summary=summary,
        )

    async def create_attendance_session(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: AttendanceSessionCreateRequest,
    ) -> AttendanceSessionDetailItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            row = (
                await db.execute(
                    select(
                        TimetableSession,
                        Timetable,
                        AcademicTerm,
                        CourseOffering,
                    )
                    .join(
                        Timetable,
                        and_(
                            Timetable.tenant_id == TimetableSession.tenant_id,
                            Timetable.id == TimetableSession.timetable_id,
                        ),
                    )
                    .join(
                        AcademicTerm,
                        and_(
                            AcademicTerm.tenant_id == Timetable.tenant_id,
                            AcademicTerm.id == Timetable.academic_term_id,
                        ),
                    )
                    .join(
                        CourseOffering,
                        and_(
                            CourseOffering.tenant_id == TimetableSession.tenant_id,
                            CourseOffering.id == TimetableSession.course_offering_id,
                        ),
                    )
                    .where(
                        TimetableSession.tenant_id == tenant_ctx.tenant_id,
                        TimetableSession.id == payload.timetable_session_id,
                    )
                )
            ).one_or_none()
            if row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="TIMETABLE_SESSION_NOT_FOUND",
                    title="Timetable Session Not Found",
                    detail="Timetable session not found in this university.",
                )

            tt_sess, tt, term, offering = row
            await self._authorize_teaching_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="attendance.session.create",
                department_id=offering.department_id,
                course_id=offering.course_id,
                faculty_user_id=tt_sess.faculty_user_id,
                resource_type="timetable_session",
                resource_id=tt_sess.id,
            )

            if tt.status != "published":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="TIMETABLE_NOT_PUBLISHED",
                    title="Published Timetable Required",
                    detail=(
                        "Attendance sessions can only be opened from published timetables "
                        f"(current status: '{tt.status}')."
                    ),
                )
            if term.status == "archived":
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="ACADEMIC_TERM_ARCHIVED",
                    title="Archived Academic Term",
                    detail="Cannot open attendance for an archived academic term.",
                )
            if not (term.start_date <= payload.occurrence_date <= term.end_date):
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="OCCURRENCE_OUTSIDE_TERM_DATES",
                    title="Occurrence Outside Academic Term",
                    detail=(
                        f"Occurrence date {payload.occurrence_date} falls outside term bounds "
                        f"[{term.start_date}, {term.end_date}]."
                    ),
                )
            if not (
                tt.effective_start_date <= payload.occurrence_date <= tt.effective_end_date
                and tt_sess.effective_start_date
                <= payload.occurrence_date
                <= tt_sess.effective_end_date
            ):
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="OCCURRENCE_OUTSIDE_EFFECTIVE_DATES",
                    title="Occurrence Outside Scheduled Window",
                    detail=(
                        f"Occurrence date {payload.occurrence_date} falls outside the "
                        "timetable session effective date range."
                    ),
                )
            expected_wd = _PYTHON_WEEKDAY_TO_NAME[payload.occurrence_date.weekday()]
            if expected_wd != tt_sess.day_of_week:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="OCCURRENCE_WEEKDAY_MISMATCH",
                    title="Occurrence Weekday Mismatch",
                    detail=(
                        f"Occurrence date {payload.occurrence_date} ({expected_wd}) does not "
                        f"match scheduled weekday '{tt_sess.day_of_week}'."
                    ),
                )

            now = datetime.now(UTC)
            att_session = AttendanceSession(
                tenant_id=tenant_ctx.tenant_id,
                academic_year_id=tt.academic_year_id,
                academic_term_id=tt.academic_term_id,
                department_id=offering.department_id,
                timetable_id=tt.id,
                timetable_session_id=tt_sess.id,
                course_offering_id=offering.id,
                course_section_id=tt_sess.course_section_id,
                faculty_user_id=tt_sess.faculty_user_id,
                occurrence_date=payload.occurrence_date,
                scheduled_start_time=tt_sess.start_time,
                scheduled_end_time=tt_sess.end_time,
                timezone=tt.timezone,
                status="open",
                notes=payload.notes,
                opened_at=now,
                opened_by_user_id=identity.user_id,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(att_session)
            try:
                await db.flush()
            except DBAPIError as exc:
                _raise_attendance_conflict(
                    exc,
                    fallback_detail="An attendance session already exists for this occurrence.",
                )

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                attendance_session_id=att_session.id,
                actor_user_id=identity.user_id,
                action="session_opened",
                previous_status=None,
                new_status="open",
                metadata_json={
                    "timetable_session_id": str(tt_sess.id),
                    "occurrence_date": payload.occurrence_date.isoformat(),
                },
            )
            await db.flush()
            detail = await self._load_session_detail(
                db,
                identity=identity,
                tenant_ctx=tenant_ctx,
                session_id=att_session.id,
            )
            assert detail is not None
            return detail

    async def get_attendance_session_detail(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        session_id: UUID,
    ) -> AttendanceSessionDetailItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            meta = (
                await db.execute(
                    select(
                        AttendanceSession.department_id,
                        CourseOffering.course_id,
                        TimetableSession.faculty_user_id,
                    )
                    .join(
                        CourseOffering,
                        and_(
                            CourseOffering.tenant_id == AttendanceSession.tenant_id,
                            CourseOffering.id == AttendanceSession.course_offering_id,
                        ),
                    )
                    .join(
                        TimetableSession,
                        and_(
                            TimetableSession.tenant_id == AttendanceSession.tenant_id,
                            TimetableSession.id == AttendanceSession.timetable_session_id,
                        ),
                    )
                    .where(
                        AttendanceSession.tenant_id == tenant_ctx.tenant_id,
                        AttendanceSession.id == session_id,
                    )
                )
            ).one_or_none()
            if meta is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ATTENDANCE_SESSION_NOT_FOUND",
                    title="Attendance Session Not Found",
                    detail="Attendance session not found in this university.",
                )
            dept_id, course_id, faculty_uid = meta
            await self._authorize_teaching_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="attendance.session.view",
                department_id=dept_id,
                course_id=course_id,
                faculty_user_id=faculty_uid,
                resource_type="attendance_session",
                resource_id=session_id,
            )
            detail = await self._load_session_detail(
                db,
                identity=identity,
                tenant_ctx=tenant_ctx,
                session_id=session_id,
            )
            assert detail is not None
            return detail

    async def _load_session_detail(
        self,
        db: AsyncSession,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        session_id: UUID,
    ) -> AttendanceSessionDetailItem | None:
        row = (
            await db.execute(
                select(
                    AttendanceSession,
                    TimetableSession,
                    Timetable,
                    AcademicTerm,
                    Department,
                    CourseOffering,
                    Course,
                    CourseSection,
                    User.full_name,
                )
                .join(
                    TimetableSession,
                    and_(
                        TimetableSession.tenant_id == AttendanceSession.tenant_id,
                        TimetableSession.id == AttendanceSession.timetable_session_id,
                    ),
                )
                .join(
                    Timetable,
                    and_(
                        Timetable.tenant_id == AttendanceSession.tenant_id,
                        Timetable.id == AttendanceSession.timetable_id,
                    ),
                )
                .join(
                    AcademicTerm,
                    and_(
                        AcademicTerm.tenant_id == AttendanceSession.tenant_id,
                        AcademicTerm.id == AttendanceSession.academic_term_id,
                    ),
                )
                .join(
                    Department,
                    and_(
                        Department.tenant_id == AttendanceSession.tenant_id,
                        Department.id == AttendanceSession.department_id,
                    ),
                )
                .join(
                    CourseOffering,
                    and_(
                        CourseOffering.tenant_id == AttendanceSession.tenant_id,
                        CourseOffering.id == AttendanceSession.course_offering_id,
                    ),
                )
                .join(
                    Course,
                    and_(
                        Course.tenant_id == CourseOffering.tenant_id,
                        Course.id == CourseOffering.course_id,
                    ),
                )
                .join(
                    CourseSection,
                    and_(
                        CourseSection.tenant_id == AttendanceSession.tenant_id,
                        CourseSection.offering_id == AttendanceSession.course_offering_id,
                        CourseSection.id == AttendanceSession.course_section_id,
                    ),
                )
                .outerjoin(User, User.id == AttendanceSession.faculty_user_id)
                .where(
                    AttendanceSession.tenant_id == tenant_ctx.tenant_id,
                    AttendanceSession.id == session_id,
                )
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if row is None:
            return None

        sess, tt_sess, tt, term, dept, offering, course, section, fac_name = row

        # Eligible active registrations + any historical records whose registration later dropped.
        reg_rows = (
            await db.execute(
                select(
                    CourseRegistration,
                    Student,
                    Applicant.full_name,
                )
                .join(
                    Student,
                    and_(
                        Student.tenant_id == CourseRegistration.tenant_id,
                        Student.id == CourseRegistration.student_id,
                    ),
                )
                .join(
                    Applicant,
                    and_(
                        Applicant.tenant_id == Student.tenant_id,
                        Applicant.id == Student.applicant_id,
                    ),
                )
                .where(
                    CourseRegistration.tenant_id == tenant_ctx.tenant_id,
                    CourseRegistration.section_id == sess.course_section_id,
                    CourseRegistration.status == "registered",
                    Student.status == "enrolled",
                )
                .order_by(Student.student_number.asc())
            )
        ).all()

        existing_records = (
            (
                await db.execute(
                    select(AttendanceRecord)
                    .where(
                        AttendanceRecord.tenant_id == tenant_ctx.tenant_id,
                        AttendanceRecord.attendance_session_id == sess.id,
                    )
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )
        record_by_student: dict[UUID, AttendanceRecord] = {
            r.student_id: r for r in existing_records
        }

        active_reg_by_student: dict[UUID, tuple[CourseRegistration, Student, str]] = {
            s.id: (reg, s, app_name) for reg, s, app_name in reg_rows
        }

        # Historical students who have records in this session even if later dropped.
        historical_student_ids = {
            sid for sid in record_by_student if sid not in active_reg_by_student
        }
        historical_map: dict[UUID, tuple[CourseRegistration, Student, str]] = {}
        if historical_student_ids:
            hist_rows = (
                await db.execute(
                    select(
                        CourseRegistration,
                        Student,
                        Applicant.full_name,
                    )
                    .join(
                        Student,
                        and_(
                            Student.tenant_id == CourseRegistration.tenant_id,
                            Student.id == CourseRegistration.student_id,
                        ),
                    )
                    .join(
                        Applicant,
                        and_(
                            Applicant.tenant_id == Student.tenant_id,
                            Applicant.id == Student.applicant_id,
                        ),
                    )
                    .where(
                        CourseRegistration.tenant_id == tenant_ctx.tenant_id,
                        CourseRegistration.id.in_(
                            {
                                record_by_student[sid].course_registration_id
                                for sid in historical_student_ids
                            }
                        ),
                    )
                )
            ).all()
            for reg, s, app_name in hist_rows:
                historical_map[s.id] = (reg, s, app_name)

        actor_ids: set[UUID] = set()
        for rec in existing_records:
            if rec.marked_by_user_id is not None:
                actor_ids.add(rec.marked_by_user_id)
            if rec.last_corrected_by_user_id is not None:
                actor_ids.add(rec.last_corrected_by_user_id)

        audit_rows = (
            await db.execute(
                select(AttendanceAuditEvent, Student.student_number, Applicant.full_name)
                .outerjoin(
                    Student,
                    and_(
                        Student.tenant_id == AttendanceAuditEvent.tenant_id,
                        Student.id == AttendanceAuditEvent.student_id,
                    ),
                )
                .outerjoin(
                    Applicant,
                    and_(
                        Applicant.tenant_id == Student.tenant_id,
                        Applicant.id == Student.applicant_id,
                    ),
                )
                .where(
                    AttendanceAuditEvent.tenant_id == tenant_ctx.tenant_id,
                    AttendanceAuditEvent.attendance_session_id == sess.id,
                )
                .order_by(AttendanceAuditEvent.created_at.desc())
                .limit(50)
            )
        ).all()
        for ev, _, _ in audit_rows:
            if ev.actor_user_id is not None:
                actor_ids.add(ev.actor_user_id)

        user_names: dict[UUID, str] = {}
        if actor_ids:
            u_rows = (
                await db.execute(select(User.id, User.full_name).where(User.id.in_(actor_ids)))
            ).all()
            user_names = {uid: name for uid, name in u_rows}

        roster: list[AttendanceRosterEntry] = []
        present_cnt = absent_cnt = late_cnt = excused_cnt = 0

        combined_entries = list(active_reg_by_student.values()) + list(historical_map.values())
        combined_entries.sort(key=lambda item: item[1].student_number)

        for reg, stud, app_name in combined_entries:
            rec = record_by_student.get(stud.id)
            reg_active = reg.status == "registered" and stud.status == "enrolled"
            if rec is not None:
                if rec.status == "present":
                    present_cnt += 1
                elif rec.status == "absent":
                    absent_cnt += 1
                elif rec.status == "late":
                    late_cnt += 1
                elif rec.status == "excused":
                    excused_cnt += 1

            display_name = (stud.preferred_name or app_name).strip()
            roster.append(
                AttendanceRosterEntry(
                    student_id=stud.id,
                    student_number=stud.student_number,
                    student_name=display_name,
                    institutional_email=stud.institutional_email,
                    student_status=stud.status,
                    course_registration_id=reg.id,
                    registration_status=reg.status,
                    registration_active=reg_active,
                    attendance_record_id=rec.id if rec else None,
                    attendance_status=rec.status if rec else None,  # type: ignore[arg-type]
                    remark=rec.remark if rec else None,
                    marked_at=rec.marked_at if rec else None,
                    marked_by_user_id=rec.marked_by_user_id if rec else None,
                    marked_by_name=(
                        user_names.get(rec.marked_by_user_id)
                        if rec and rec.marked_by_user_id
                        else None
                    ),
                    last_corrected_at=rec.last_corrected_at if rec else None,
                    last_corrected_by_user_id=rec.last_corrected_by_user_id if rec else None,
                    last_corrected_by_name=(
                        user_names.get(rec.last_corrected_by_user_id)
                        if rec and rec.last_corrected_by_user_id
                        else None
                    ),
                    last_correction_reason=rec.last_correction_reason if rec else None,
                )
            )

        summary = _build_summary_from_records(
            eligible_count=len(active_reg_by_student),
            present_count=present_cnt,
            absent_count=absent_cnt,
            late_count=late_cnt,
            excused_count=excused_cnt,
        )

        audit_items = [
            AttendanceAuditEventItem(
                id=ev.id,
                tenant_id=ev.tenant_id,
                attendance_session_id=ev.attendance_session_id,
                attendance_record_id=ev.attendance_record_id,
                student_id=ev.student_id,
                student_number=s_num,
                student_name=app_name,
                actor_user_id=ev.actor_user_id,
                actor_name=user_names.get(ev.actor_user_id) if ev.actor_user_id else None,
                action=ev.action,  # type: ignore[arg-type]
                previous_status=ev.previous_status,
                new_status=ev.new_status,
                reason=ev.reason,
                metadata_json=ev.metadata_json,
                correlation_id=ev.correlation_id,
                created_at=ev.created_at,
            )
            for ev, s_num, app_name in audit_rows
        ]

        base = self._serialize_session_item(
            sess=sess,
            tt=tt,
            term=term,
            dept=dept,
            course=course,
            section=section,
            faculty_name=fac_name,
            summary=summary,
        )

        def _can(perm: str, *, require_assignment: bool = True) -> bool:
            res = evaluate_institutional_authorization(
                identity=identity,
                permission=perm,
                target=ResourceTarget(
                    tenant_id=tenant_ctx.tenant_id,
                    department_id=offering.department_id,
                    course_id=offering.course_id,
                    course_department_id=offering.department_id,
                ),
            ).allowed
            if not res:
                return False
            if not require_assignment:
                return True
            if _has_non_faculty_oversight(
                identity=identity,
                permission=perm,
                department_id=offering.department_id,
                course_id=offering.course_id,
            ):
                return True
            return tt_sess.faculty_user_id == identity.user_id

        can_mark = sess.status == "open" and _can("attendance.record.mark")
        can_submit = sess.status == "open" and _can("attendance.session.submit")
        can_lock = sess.status == "submitted" and _can("attendance.session.lock")
        can_correct = sess.status in ("submitted", "locked") and _can("attendance.record.correct")

        return AttendanceSessionDetailItem(
            **base.model_dump(),
            roster=roster,
            audit_events=audit_items,
            can_mark=can_mark,
            can_submit=can_submit,
            can_lock=can_lock,
            can_correct=can_correct,
        )

    # -----------------------------------------------------------------------
    # Mark, Submit, Lock, Reopen & Correct
    # -----------------------------------------------------------------------

    async def mark_attendance_records(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        session_id: UUID,
        payload: AttendanceRecordsUpsertRequest,
    ) -> AttendanceSessionDetailItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            locked = (
                await db.execute(
                    select(
                        AttendanceSession,
                        CourseOffering.course_id,
                        TimetableSession.faculty_user_id,
                    )
                    .join(
                        CourseOffering,
                        and_(
                            CourseOffering.tenant_id == AttendanceSession.tenant_id,
                            CourseOffering.id == AttendanceSession.course_offering_id,
                        ),
                    )
                    .join(
                        TimetableSession,
                        and_(
                            TimetableSession.tenant_id == AttendanceSession.tenant_id,
                            TimetableSession.id == AttendanceSession.timetable_session_id,
                        ),
                    )
                    .where(
                        AttendanceSession.tenant_id == tenant_ctx.tenant_id,
                        AttendanceSession.id == session_id,
                    )
                    .with_for_update(of=AttendanceSession)
                )
            ).one_or_none()
            if locked is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ATTENDANCE_SESSION_NOT_FOUND",
                    title="Attendance Session Not Found",
                    detail="Attendance session not found in this university.",
                )

            att_session, course_id, faculty_uid = locked
            await self._authorize_teaching_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="attendance.record.mark",
                department_id=att_session.department_id,
                course_id=course_id,
                faculty_user_id=faculty_uid,
                resource_type="attendance_session",
                resource_id=att_session.id,
            )

            if att_session.status != "open":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code=(
                        "ATTENDANCE_SESSION_LOCKED"
                        if att_session.status == "locked"
                        else "ATTENDANCE_SESSION_NOT_OPEN"
                    ),
                    title="Attendance Session Not Open",
                    detail=(
                        f"Attendance session is '{att_session.status}' and cannot be edited "
                        "via normal marking. Authorized correction or reopening is required."
                    ),
                )

            active_regs = (
                await db.execute(
                    select(CourseRegistration.student_id, CourseRegistration.id)
                    .join(
                        Student,
                        and_(
                            Student.tenant_id == CourseRegistration.tenant_id,
                            Student.id == CourseRegistration.student_id,
                        ),
                    )
                    .where(
                        CourseRegistration.tenant_id == tenant_ctx.tenant_id,
                        CourseRegistration.section_id == att_session.course_section_id,
                        CourseRegistration.status == "registered",
                        Student.status == "enrolled",
                    )
                )
            ).all()
            reg_map: dict[UUID, UUID] = {sid: rid for sid, rid in active_regs}

            for item in payload.records:
                if item.student_id not in reg_map:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        code="STUDENT_NOT_ELIGIBLE_FOR_SESSION",
                        title="Student Not Registered in Section",
                        detail=(
                            f"Student '{item.student_id}' does not hold an active enrolled "
                            "registration in this course section."
                        ),
                    )

            existing_records = (
                (
                    await db.execute(
                        select(AttendanceRecord)
                        .where(
                            AttendanceRecord.tenant_id == tenant_ctx.tenant_id,
                            AttendanceRecord.attendance_session_id == att_session.id,
                            AttendanceRecord.student_id.in_(
                                [r.student_id for r in payload.records]
                            ),
                        )
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            )
            existing_by_student = {r.student_id: r for r in existing_records}

            now = datetime.now(UTC)
            status_counts: dict[str, int] = {"present": 0, "absent": 0, "late": 0, "excused": 0}
            for item in payload.records:
                status_counts[item.status] += 1
                rec = existing_by_student.get(item.student_id)
                if rec is None:
                    db.add(
                        AttendanceRecord(
                            tenant_id=tenant_ctx.tenant_id,
                            attendance_session_id=att_session.id,
                            course_section_id=att_session.course_section_id,
                            student_id=item.student_id,
                            course_registration_id=reg_map[item.student_id],
                            status=item.status,
                            remark=item.remark,
                            marked_at=now,
                            marked_by_user_id=identity.user_id,
                            created_by_user_id=identity.user_id,
                            updated_by_user_id=identity.user_id,
                        )
                    )
                else:
                    rec.status = item.status
                    rec.remark = item.remark
                    rec.marked_at = now
                    rec.marked_by_user_id = identity.user_id
                    rec.updated_by_user_id = identity.user_id

            att_session.updated_by_user_id = identity.user_id
            try:
                await db.flush()
            except DBAPIError as exc:
                _raise_attendance_conflict(
                    exc, fallback_detail="Unable to save attendance marks due to conflict."
                )

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                attendance_session_id=att_session.id,
                actor_user_id=identity.user_id,
                action="records_marked",
                previous_status="open",
                new_status="open",
                metadata_json={
                    "record_count": len(payload.records),
                    "breakdown": status_counts,
                },
            )
            await db.flush()
            detail = await self._load_session_detail(
                db,
                identity=identity,
                tenant_ctx=tenant_ctx,
                session_id=att_session.id,
            )
            assert detail is not None
            return detail

    async def submit_attendance_session(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        session_id: UUID,
    ) -> AttendanceSessionDetailItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            locked = (
                await db.execute(
                    select(
                        AttendanceSession,
                        CourseOffering.course_id,
                        TimetableSession.faculty_user_id,
                    )
                    .join(
                        CourseOffering,
                        and_(
                            CourseOffering.tenant_id == AttendanceSession.tenant_id,
                            CourseOffering.id == AttendanceSession.course_offering_id,
                        ),
                    )
                    .join(
                        TimetableSession,
                        and_(
                            TimetableSession.tenant_id == AttendanceSession.tenant_id,
                            TimetableSession.id == AttendanceSession.timetable_session_id,
                        ),
                    )
                    .where(
                        AttendanceSession.tenant_id == tenant_ctx.tenant_id,
                        AttendanceSession.id == session_id,
                    )
                    .with_for_update(of=AttendanceSession)
                )
            ).one_or_none()
            if locked is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ATTENDANCE_SESSION_NOT_FOUND",
                    title="Attendance Session Not Found",
                    detail="Attendance session not found in this university.",
                )

            att_session, course_id, faculty_uid = locked
            await self._authorize_teaching_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="attendance.session.submit",
                department_id=att_session.department_id,
                course_id=course_id,
                faculty_user_id=faculty_uid,
                resource_type="attendance_session",
                resource_id=att_session.id,
            )

            if att_session.status == "submitted":
                detail = await self._load_session_detail(
                    db, identity=identity, tenant_ctx=tenant_ctx, session_id=att_session.id
                )
                assert detail is not None
                return detail

            if att_session.status == "locked":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="ATTENDANCE_SESSION_LOCKED",
                    title="Attendance Session Already Locked",
                    detail="Locked attendance sessions cannot be re-submitted directly.",
                )

            active_student_ids = set(
                (
                    await db.execute(
                        select(CourseRegistration.student_id)
                        .join(
                            Student,
                            and_(
                                Student.tenant_id == CourseRegistration.tenant_id,
                                Student.id == CourseRegistration.student_id,
                            ),
                        )
                        .where(
                            CourseRegistration.tenant_id == tenant_ctx.tenant_id,
                            CourseRegistration.section_id == att_session.course_section_id,
                            CourseRegistration.status == "registered",
                            Student.status == "enrolled",
                        )
                    )
                )
                .scalars()
                .all()
            )
            marked_student_ids = set(
                (
                    await db.execute(
                        select(AttendanceRecord.student_id).where(
                            AttendanceRecord.tenant_id == tenant_ctx.tenant_id,
                            AttendanceRecord.attendance_session_id == att_session.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            missing = active_student_ids - marked_student_ids
            if missing:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="ATTENDANCE_ROSTER_INCOMPLETE",
                    title="Incomplete Attendance Roster",
                    detail=(
                        f"Cannot submit attendance: {len(missing)} active registered student(s) "
                        "remain unmarked."
                    ),
                )

            now = datetime.now(UTC)
            att_session.status = "submitted"
            att_session.submitted_at = now
            att_session.submitted_by_user_id = identity.user_id
            att_session.updated_by_user_id = identity.user_id

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                attendance_session_id=att_session.id,
                actor_user_id=identity.user_id,
                action="session_submitted",
                previous_status="open",
                new_status="submitted",
                metadata_json={"eligible_students": len(active_student_ids)},
            )
            await db.flush()
            detail = await self._load_session_detail(
                db, identity=identity, tenant_ctx=tenant_ctx, session_id=att_session.id
            )
            assert detail is not None
            return detail

    async def lock_attendance_session(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        session_id: UUID,
    ) -> AttendanceSessionDetailItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            locked = (
                await db.execute(
                    select(
                        AttendanceSession,
                        CourseOffering.course_id,
                        TimetableSession.faculty_user_id,
                    )
                    .join(
                        CourseOffering,
                        and_(
                            CourseOffering.tenant_id == AttendanceSession.tenant_id,
                            CourseOffering.id == AttendanceSession.course_offering_id,
                        ),
                    )
                    .join(
                        TimetableSession,
                        and_(
                            TimetableSession.tenant_id == AttendanceSession.tenant_id,
                            TimetableSession.id == AttendanceSession.timetable_session_id,
                        ),
                    )
                    .where(
                        AttendanceSession.tenant_id == tenant_ctx.tenant_id,
                        AttendanceSession.id == session_id,
                    )
                    .with_for_update(of=AttendanceSession)
                )
            ).one_or_none()
            if locked is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ATTENDANCE_SESSION_NOT_FOUND",
                    title="Attendance Session Not Found",
                    detail="Attendance session not found in this university.",
                )

            att_session, course_id, faculty_uid = locked
            await self._authorize_teaching_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="attendance.session.lock",
                department_id=att_session.department_id,
                course_id=course_id,
                faculty_user_id=faculty_uid,
                resource_type="attendance_session",
                resource_id=att_session.id,
            )

            if att_session.status == "locked":
                detail = await self._load_session_detail(
                    db, identity=identity, tenant_ctx=tenant_ctx, session_id=att_session.id
                )
                assert detail is not None
                return detail

            if att_session.status != "submitted":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="ATTENDANCE_SESSION_MUST_BE_SUBMITTED",
                    title="Submission Required Before Locking",
                    detail=(
                        f"Attendance session must be 'submitted' before locking "
                        f"(current status: '{att_session.status}')."
                    ),
                )

            now = datetime.now(UTC)
            att_session.status = "locked"
            att_session.locked_at = now
            att_session.locked_by_user_id = identity.user_id
            att_session.updated_by_user_id = identity.user_id

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                attendance_session_id=att_session.id,
                actor_user_id=identity.user_id,
                action="session_locked",
                previous_status="submitted",
                new_status="locked",
            )
            await db.flush()
            detail = await self._load_session_detail(
                db, identity=identity, tenant_ctx=tenant_ctx, session_id=att_session.id
            )
            assert detail is not None
            return detail

    async def reopen_attendance_session(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        session_id: UUID,
        payload: AttendanceReopenRequest,
    ) -> AttendanceSessionDetailItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            locked = (
                await db.execute(
                    select(
                        AttendanceSession,
                        CourseOffering.course_id,
                        TimetableSession.faculty_user_id,
                    )
                    .join(
                        CourseOffering,
                        and_(
                            CourseOffering.tenant_id == AttendanceSession.tenant_id,
                            CourseOffering.id == AttendanceSession.course_offering_id,
                        ),
                    )
                    .join(
                        TimetableSession,
                        and_(
                            TimetableSession.tenant_id == AttendanceSession.tenant_id,
                            TimetableSession.id == AttendanceSession.timetable_session_id,
                        ),
                    )
                    .where(
                        AttendanceSession.tenant_id == tenant_ctx.tenant_id,
                        AttendanceSession.id == session_id,
                    )
                    .with_for_update(of=AttendanceSession)
                )
            ).one_or_none()
            if locked is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ATTENDANCE_SESSION_NOT_FOUND",
                    title="Attendance Session Not Found",
                    detail="Attendance session not found in this university.",
                )

            att_session, course_id, faculty_uid = locked
            await self._authorize_teaching_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="attendance.record.correct",
                department_id=att_session.department_id,
                course_id=course_id,
                faculty_user_id=faculty_uid,
                resource_type="attendance_session",
                resource_id=att_session.id,
            )

            if att_session.status == "open":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="ATTENDANCE_SESSION_ALREADY_OPEN",
                    title="Attendance Session Already Open",
                    detail="Attendance session is already open for marking.",
                )

            prev = att_session.status
            now = datetime.now(UTC)
            att_session.status = "open"
            att_session.last_reopened_at = now
            att_session.last_reopened_by_user_id = identity.user_id
            att_session.last_reopen_reason = payload.reason
            att_session.updated_by_user_id = identity.user_id

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                attendance_session_id=att_session.id,
                actor_user_id=identity.user_id,
                action="session_reopened",
                previous_status=prev,
                new_status="open",
                reason=payload.reason,
            )
            await db.flush()
            detail = await self._load_session_detail(
                db, identity=identity, tenant_ctx=tenant_ctx, session_id=att_session.id
            )
            assert detail is not None
            return detail

    async def correct_attendance_records(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        session_id: UUID,
        payload: AttendanceCorrectionRequest,
    ) -> AttendanceSessionDetailItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            locked = (
                await db.execute(
                    select(
                        AttendanceSession,
                        CourseOffering.course_id,
                        TimetableSession.faculty_user_id,
                    )
                    .join(
                        CourseOffering,
                        and_(
                            CourseOffering.tenant_id == AttendanceSession.tenant_id,
                            CourseOffering.id == AttendanceSession.course_offering_id,
                        ),
                    )
                    .join(
                        TimetableSession,
                        and_(
                            TimetableSession.tenant_id == AttendanceSession.tenant_id,
                            TimetableSession.id == AttendanceSession.timetable_session_id,
                        ),
                    )
                    .where(
                        AttendanceSession.tenant_id == tenant_ctx.tenant_id,
                        AttendanceSession.id == session_id,
                    )
                    .with_for_update(of=AttendanceSession)
                )
            ).one_or_none()
            if locked is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ATTENDANCE_SESSION_NOT_FOUND",
                    title="Attendance Session Not Found",
                    detail="Attendance session not found in this university.",
                )

            att_session, course_id, faculty_uid = locked
            await self._authorize_teaching_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="attendance.record.correct",
                department_id=att_session.department_id,
                course_id=course_id,
                faculty_user_id=faculty_uid,
                resource_type="attendance_session",
                resource_id=att_session.id,
            )

            if att_session.status == "open":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="ATTENDANCE_SESSION_IS_OPEN",
                    title="Session Currently Open",
                    detail=(
                        "Session is currently open; save marks directly via the marking endpoint."
                    ),
                )

            orig_status = att_session.status

            # Eligible registrations OR students who already have a record in this session.
            active_regs = (
                await db.execute(
                    select(CourseRegistration.student_id, CourseRegistration.id)
                    .join(
                        Student,
                        and_(
                            Student.tenant_id == CourseRegistration.tenant_id,
                            Student.id == CourseRegistration.student_id,
                        ),
                    )
                    .where(
                        CourseRegistration.tenant_id == tenant_ctx.tenant_id,
                        CourseRegistration.section_id == att_session.course_section_id,
                        CourseRegistration.status == "registered",
                        Student.status == "enrolled",
                    )
                )
            ).all()
            reg_map: dict[UUID, UUID] = {sid: rid for sid, rid in active_regs}

            target_student_ids = [c.student_id for c in payload.corrections]
            existing_records = (
                (
                    await db.execute(
                        select(AttendanceRecord)
                        .where(
                            AttendanceRecord.tenant_id == tenant_ctx.tenant_id,
                            AttendanceRecord.attendance_session_id == att_session.id,
                            AttendanceRecord.student_id.in_(target_student_ids),
                        )
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            )
            existing_by_student = {r.student_id: r for r in existing_records}

            for item in payload.corrections:
                if item.student_id not in reg_map and item.student_id not in existing_by_student:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        code="STUDENT_NOT_ELIGIBLE_FOR_SESSION",
                        title="Student Not Registered in Section",
                        detail=(
                            f"Student '{item.student_id}' has no eligible registration or "
                            "existing attendance record in this session."
                        ),
                    )

            # While holding FOR UPDATE on attendance_sessions, move status to 'open' cleanly
            # so PostgreSQL child-write trigger permits audited mutations, then restore lock.
            att_session.status = "open"
            await db.flush()

            now = datetime.now(UTC)
            changes: list[tuple[AttendanceRecord, str | None, AttendanceRecordMarkInput]] = []
            for item in payload.corrections:
                rec = existing_by_student.get(item.student_id)
                if rec is None:
                    rec = AttendanceRecord(
                        tenant_id=tenant_ctx.tenant_id,
                        attendance_session_id=att_session.id,
                        course_section_id=att_session.course_section_id,
                        student_id=item.student_id,
                        course_registration_id=reg_map[item.student_id],
                        status=item.status,
                        remark=item.remark,
                        marked_at=now,
                        marked_by_user_id=identity.user_id,
                        last_corrected_at=now,
                        last_corrected_by_user_id=identity.user_id,
                        last_correction_reason=payload.reason,
                        created_by_user_id=identity.user_id,
                        updated_by_user_id=identity.user_id,
                    )
                    db.add(rec)
                    changes.append((rec, None, item))
                else:
                    prev_rec_status = rec.status
                    rec.status = item.status
                    if item.remark is not None:
                        rec.remark = item.remark
                    rec.last_corrected_at = now
                    rec.last_corrected_by_user_id = identity.user_id
                    rec.last_correction_reason = payload.reason
                    rec.updated_by_user_id = identity.user_id
                    changes.append((rec, prev_rec_status, item))

            try:
                await db.flush()
            except DBAPIError as exc:
                _raise_attendance_conflict(
                    exc, fallback_detail="Unable to apply attendance corrections."
                )

            for rec, prev_rec_status, item in changes:
                self._add_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    attendance_session_id=att_session.id,
                    attendance_record_id=rec.id,
                    student_id=item.student_id,
                    actor_user_id=identity.user_id,
                    action="record_corrected",
                    previous_status=prev_rec_status,
                    new_status=item.status,
                    reason=payload.reason,
                    metadata_json={"session_status": orig_status},
                )

            att_session.status = orig_status
            att_session.updated_by_user_id = identity.user_id
            await db.flush()

            detail = await self._load_session_detail(
                db, identity=identity, tenant_ctx=tenant_ctx, session_id=att_session.id
            )
            assert detail is not None
            return detail

    # -----------------------------------------------------------------------
    # Audit & Reports
    # -----------------------------------------------------------------------

    async def list_session_audit_events(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        session_id: UUID,
    ) -> tuple[list[AttendanceAuditEventItem], int]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            meta = (
                await db.execute(
                    select(
                        AttendanceSession.department_id,
                        CourseOffering.course_id,
                        TimetableSession.faculty_user_id,
                    )
                    .join(
                        CourseOffering,
                        and_(
                            CourseOffering.tenant_id == AttendanceSession.tenant_id,
                            CourseOffering.id == AttendanceSession.course_offering_id,
                        ),
                    )
                    .join(
                        TimetableSession,
                        and_(
                            TimetableSession.tenant_id == AttendanceSession.tenant_id,
                            TimetableSession.id == AttendanceSession.timetable_session_id,
                        ),
                    )
                    .where(
                        AttendanceSession.tenant_id == tenant_ctx.tenant_id,
                        AttendanceSession.id == session_id,
                    )
                )
            ).one_or_none()
            if meta is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ATTENDANCE_SESSION_NOT_FOUND",
                    title="Attendance Session Not Found",
                    detail="Attendance session not found in this university.",
                )
            dept_id, course_id, faculty_uid = meta
            await self._authorize_teaching_target(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="attendance.report.view",
                department_id=dept_id,
                course_id=course_id,
                faculty_user_id=faculty_uid,
                resource_type="attendance_session",
                resource_id=session_id,
            )

            rows = (
                await db.execute(
                    select(AttendanceAuditEvent, Student.student_number, Applicant.full_name)
                    .outerjoin(
                        Student,
                        and_(
                            Student.tenant_id == AttendanceAuditEvent.tenant_id,
                            Student.id == AttendanceAuditEvent.student_id,
                        ),
                    )
                    .outerjoin(
                        Applicant,
                        and_(
                            Applicant.tenant_id == Student.tenant_id,
                            Applicant.id == Student.applicant_id,
                        ),
                    )
                    .where(
                        AttendanceAuditEvent.tenant_id == tenant_ctx.tenant_id,
                        AttendanceAuditEvent.attendance_session_id == session_id,
                    )
                    .order_by(AttendanceAuditEvent.created_at.desc())
                )
            ).all()

            actor_ids = {ev.actor_user_id for ev, _, _ in rows if ev.actor_user_id is not None}
            actor_names: dict[UUID, str] = {}
            if actor_ids:
                u_rows = (
                    await db.execute(select(User.id, User.full_name).where(User.id.in_(actor_ids)))
                ).all()
                actor_names = {uid: name for uid, name in u_rows}

            items = [
                AttendanceAuditEventItem(
                    id=ev.id,
                    tenant_id=ev.tenant_id,
                    attendance_session_id=ev.attendance_session_id,
                    attendance_record_id=ev.attendance_record_id,
                    student_id=ev.student_id,
                    student_number=s_num,
                    student_name=s_name,
                    actor_user_id=ev.actor_user_id,
                    actor_name=actor_names.get(ev.actor_user_id) if ev.actor_user_id else None,
                    action=ev.action,  # type: ignore[arg-type]
                    previous_status=ev.previous_status,
                    new_status=ev.new_status,
                    reason=ev.reason,
                    metadata_json=ev.metadata_json,
                    correlation_id=ev.correlation_id,
                    created_at=ev.created_at,
                )
                for ev, s_num, s_name in rows
            ]
            return items, len(items)

    async def get_course_summaries(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        academic_term_id: UUID | None = None,
        department_id: UUID | None = None,
        course_section_id: UUID | None = None,
        from_date: date | None = None,
        to_date: date | None = None,
        only_mine: bool = False,
    ) -> tuple[list[SectionAttendanceSummaryItem], list[StudentAttendanceSummaryItem]]:
        scope_clause = self._build_teaching_scope_clause(
            identity=identity,
            permission="attendance.report.view",
            only_mine=only_mine,
        )
        if scope_clause is None:
            return [], []

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            filters: list[Any] = [
                AttendanceSession.tenant_id == tenant_ctx.tenant_id,
                scope_clause,
            ]
            if academic_term_id is not None:
                filters.append(AttendanceSession.academic_term_id == academic_term_id)
            if department_id is not None:
                filters.append(AttendanceSession.department_id == department_id)
            if course_section_id is not None:
                filters.append(AttendanceSession.course_section_id == course_section_id)
            if from_date is not None:
                filters.append(AttendanceSession.occurrence_date >= from_date)
            if to_date is not None:
                filters.append(AttendanceSession.occurrence_date <= to_date)

            sess_rows = (
                await db.execute(
                    select(
                        AttendanceSession,
                        CourseOffering,
                        Course,
                        CourseSection,
                        Department,
                        AcademicTerm,
                    )
                    .join(
                        TimetableSession,
                        and_(
                            TimetableSession.tenant_id == AttendanceSession.tenant_id,
                            TimetableSession.id == AttendanceSession.timetable_session_id,
                        ),
                    )
                    .join(
                        CourseOffering,
                        and_(
                            CourseOffering.tenant_id == AttendanceSession.tenant_id,
                            CourseOffering.id == AttendanceSession.course_offering_id,
                        ),
                    )
                    .join(
                        Course,
                        and_(
                            Course.tenant_id == CourseOffering.tenant_id,
                            Course.id == CourseOffering.course_id,
                        ),
                    )
                    .join(
                        CourseSection,
                        and_(
                            CourseSection.tenant_id == AttendanceSession.tenant_id,
                            CourseSection.offering_id == AttendanceSession.course_offering_id,
                            CourseSection.id == AttendanceSession.course_section_id,
                        ),
                    )
                    .join(
                        Department,
                        and_(
                            Department.tenant_id == AttendanceSession.tenant_id,
                            Department.id == AttendanceSession.department_id,
                        ),
                    )
                    .join(
                        AcademicTerm,
                        and_(
                            AcademicTerm.tenant_id == AttendanceSession.tenant_id,
                            AcademicTerm.id == AttendanceSession.academic_term_id,
                        ),
                    )
                    .where(*filters)
                )
            ).all()
            if not sess_rows:
                return [], []

            session_ids = {r[0].id for r in sess_rows}
            rec_aggs = await self._fetch_session_record_aggregates(
                db, tenant_id=tenant_ctx.tenant_id, session_ids=session_ids
            )

            sec_buckets: dict[tuple[UUID, UUID], dict[str, Any]] = {}
            for sess, offering, course, section, dept, term in sess_rows:
                key = (section.id, term.id)
                bucket = sec_buckets.get(key)
                if bucket is None:
                    bucket = {
                        "course_offering_id": offering.id,
                        "course_code": course.code,
                        "course_title": course.title,
                        "course_section_id": section.id,
                        "section_code": section.section_code,
                        "section_name": section.section_name,
                        "department_id": dept.id,
                        "department_code": dept.code,
                        "department_name": dept.name,
                        "academic_term_id": term.id,
                        "academic_term_code": term.code,
                        "academic_term_name": term.name,
                        "total_sessions": 0,
                        "open_sessions": 0,
                        "submitted_sessions": 0,
                        "locked_sessions": 0,
                        "present": 0,
                        "absent": 0,
                        "late": 0,
                        "excused": 0,
                    }
                    sec_buckets[key] = bucket

                bucket["total_sessions"] += 1
                if sess.status == "open":
                    bucket["open_sessions"] += 1
                elif sess.status == "submitted":
                    bucket["submitted_sessions"] += 1
                elif sess.status == "locked":
                    bucket["locked_sessions"] += 1
                p, a, late_cnt, e = rec_aggs.get(sess.id, (0, 0, 0, 0))
                bucket["present"] += p
                bucket["absent"] += a
                bucket["late"] += late_cnt
                bucket["excused"] += e

            sections = []
            for b in sec_buckets.values():
                total_marked = b["present"] + b["absent"] + b["late"] + b["excused"]
                sections.append(
                    SectionAttendanceSummaryItem(
                        course_offering_id=b["course_offering_id"],
                        course_code=b["course_code"],
                        course_title=b["course_title"],
                        course_section_id=b["course_section_id"],
                        section_code=b["section_code"],
                        section_name=b["section_name"],
                        department_id=b["department_id"],
                        department_code=b["department_code"],
                        department_name=b["department_name"],
                        academic_term_id=b["academic_term_id"],
                        academic_term_code=b["academic_term_code"],
                        academic_term_name=b["academic_term_name"],
                        total_sessions=b["total_sessions"],
                        open_sessions=b["open_sessions"],
                        submitted_sessions=b["submitted_sessions"],
                        locked_sessions=b["locked_sessions"],
                        total_marked_records=total_marked,
                        present_count=b["present"],
                        late_count=b["late"],
                        excused_count=b["excused"],
                        absent_count=b["absent"],
                        attendance_rate_percent=_compute_attendance_rate(
                            present_count=b["present"],
                            late_count=b["late"],
                            excused_count=b["excused"],
                            total_marked=total_marked,
                        ),
                    )
                )
            sections.sort(key=lambda s: (s.course_code, s.section_code))

            stud_rows = (
                await db.execute(
                    select(
                        Student.id,
                        Student.student_number,
                        Student.preferred_name,
                        Applicant.full_name,
                        AttendanceSession.course_offering_id,
                        Course.code,
                        Course.title,
                        AttendanceSession.course_section_id,
                        CourseSection.section_code,
                        func.coalesce(
                            func.sum(case((AttendanceRecord.status == "present", 1), else_=0)),
                            0,
                        ),
                        func.coalesce(
                            func.sum(case((AttendanceRecord.status == "late", 1), else_=0)),
                            0,
                        ),
                        func.coalesce(
                            func.sum(case((AttendanceRecord.status == "excused", 1), else_=0)),
                            0,
                        ),
                        func.coalesce(
                            func.sum(case((AttendanceRecord.status == "absent", 1), else_=0)),
                            0,
                        ),
                    )
                    .join(
                        AttendanceSession,
                        and_(
                            AttendanceSession.tenant_id == AttendanceRecord.tenant_id,
                            AttendanceSession.id == AttendanceRecord.attendance_session_id,
                        ),
                    )
                    .join(
                        Student,
                        and_(
                            Student.tenant_id == AttendanceRecord.tenant_id,
                            Student.id == AttendanceRecord.student_id,
                        ),
                    )
                    .join(
                        Applicant,
                        and_(
                            Applicant.tenant_id == Student.tenant_id,
                            Applicant.id == Student.applicant_id,
                        ),
                    )
                    .join(
                        CourseOffering,
                        and_(
                            CourseOffering.tenant_id == AttendanceSession.tenant_id,
                            CourseOffering.id == AttendanceSession.course_offering_id,
                        ),
                    )
                    .join(
                        Course,
                        and_(
                            Course.tenant_id == CourseOffering.tenant_id,
                            Course.id == CourseOffering.course_id,
                        ),
                    )
                    .join(
                        CourseSection,
                        and_(
                            CourseSection.tenant_id == AttendanceSession.tenant_id,
                            CourseSection.offering_id == AttendanceSession.course_offering_id,
                            CourseSection.id == AttendanceSession.course_section_id,
                        ),
                    )
                    .where(
                        AttendanceRecord.tenant_id == tenant_ctx.tenant_id,
                        AttendanceRecord.attendance_session_id.in_(session_ids),
                    )
                    .group_by(
                        Student.id,
                        Student.student_number,
                        Student.preferred_name,
                        Applicant.full_name,
                        AttendanceSession.course_offering_id,
                        Course.code,
                        Course.title,
                        AttendanceSession.course_section_id,
                        CourseSection.section_code,
                    )
                    .order_by(Course.code.asc(), Student.student_number.asc())
                )
            ).all()

            students: list[StudentAttendanceSummaryItem] = []
            for (
                st_id,
                st_num,
                pref_name,
                app_name,
                off_id,
                c_code,
                c_title,
                sec_id,
                sec_code,
                p,
                late_cnt,
                e,
                a,
            ) in stud_rows:
                p_i, l_i, e_i, a_i = int(p), int(late_cnt), int(e), int(a)
                total_marked = p_i + l_i + e_i + a_i
                attended = p_i + l_i + e_i
                students.append(
                    StudentAttendanceSummaryItem(
                        student_id=st_id,
                        student_number=st_num,
                        student_name=(pref_name or app_name).strip(),
                        course_offering_id=off_id,
                        course_code=c_code,
                        course_title=c_title,
                        course_section_id=sec_id,
                        section_code=sec_code,
                        total_marked_sessions=total_marked,
                        present_count=p_i,
                        late_count=l_i,
                        excused_count=e_i,
                        absent_count=a_i,
                        attended_count=attended,
                        attendance_rate_percent=_compute_attendance_rate(
                            present_count=p_i,
                            late_count=l_i,
                            excused_count=e_i,
                            total_marked=total_marked,
                        ),
                    )
                )
            return sections, students

    async def get_student_self_attendance(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
    ) -> StudentSelfAttendanceResponse:
        decision = evaluate_institutional_authorization(
            identity=identity,
            permission="attendance.self.view",
            target=ResourceTarget(
                tenant_id=tenant_ctx.tenant_id,
                owner_user_id=identity.user_id,
            ),
        )
        if not decision.allowed:
            await record_authz_denial(
                self._db_manager,
                actor_user_id=identity.user_id,
                tenant_id=tenant_ctx.tenant_id,
                membership_id=identity.membership_id,
                action="attendance.self.view.denied",
                resource_type="student_self_attendance",
                resource_id=str(identity.user_id),
                reason=decision.reason,
            )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="FORBIDDEN",
                title="Institutional Access Denied",
                detail=decision.reason,
            )

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            stud_row = (
                await db.execute(
                    select(Student, Applicant.full_name)
                    .join(
                        Applicant,
                        and_(
                            Applicant.tenant_id == Student.tenant_id,
                            Applicant.id == Student.applicant_id,
                        ),
                    )
                    .where(
                        Student.tenant_id == tenant_ctx.tenant_id,
                        Student.user_id == identity.user_id,
                    )
                )
            ).one_or_none()
            if stud_row is None:
                return StudentSelfAttendanceResponse(
                    student_id=None,
                    student_number=None,
                    student_name=None,
                    course_summaries=[],
                    recent_records=[],
                )

            student, app_name = stud_row
            student_name = (student.preferred_name or app_name).strip()

            summary_rows = (
                await db.execute(
                    select(
                        AttendanceSession.course_offering_id,
                        Course.code,
                        Course.title,
                        AttendanceSession.course_section_id,
                        CourseSection.section_code,
                        func.coalesce(
                            func.sum(case((AttendanceRecord.status == "present", 1), else_=0)),
                            0,
                        ),
                        func.coalesce(
                            func.sum(case((AttendanceRecord.status == "late", 1), else_=0)),
                            0,
                        ),
                        func.coalesce(
                            func.sum(case((AttendanceRecord.status == "excused", 1), else_=0)),
                            0,
                        ),
                        func.coalesce(
                            func.sum(case((AttendanceRecord.status == "absent", 1), else_=0)),
                            0,
                        ),
                    )
                    .join(
                        AttendanceSession,
                        and_(
                            AttendanceSession.tenant_id == AttendanceRecord.tenant_id,
                            AttendanceSession.id == AttendanceRecord.attendance_session_id,
                        ),
                    )
                    .join(
                        CourseOffering,
                        and_(
                            CourseOffering.tenant_id == AttendanceSession.tenant_id,
                            CourseOffering.id == AttendanceSession.course_offering_id,
                        ),
                    )
                    .join(
                        Course,
                        and_(
                            Course.tenant_id == CourseOffering.tenant_id,
                            Course.id == CourseOffering.course_id,
                        ),
                    )
                    .join(
                        CourseSection,
                        and_(
                            CourseSection.tenant_id == AttendanceSession.tenant_id,
                            CourseSection.offering_id == AttendanceSession.course_offering_id,
                            CourseSection.id == AttendanceSession.course_section_id,
                        ),
                    )
                    .where(
                        AttendanceRecord.tenant_id == tenant_ctx.tenant_id,
                        AttendanceRecord.student_id == student.id,
                    )
                    .group_by(
                        AttendanceSession.course_offering_id,
                        Course.code,
                        Course.title,
                        AttendanceSession.course_section_id,
                        CourseSection.section_code,
                    )
                    .order_by(Course.code.asc())
                )
            ).all()

            course_summaries = []
            for off_id, c_code, c_title, sec_id, sec_code, p, late_cnt, e, a in summary_rows:
                p_i, l_i, e_i, a_i = int(p), int(late_cnt), int(e), int(a)
                total_marked = p_i + l_i + e_i + a_i
                attended = p_i + l_i + e_i
                course_summaries.append(
                    StudentAttendanceSummaryItem(
                        student_id=student.id,
                        student_number=student.student_number,
                        student_name=student_name,
                        course_offering_id=off_id,
                        course_code=c_code,
                        course_title=c_title,
                        course_section_id=sec_id,
                        section_code=sec_code,
                        total_marked_sessions=total_marked,
                        present_count=p_i,
                        late_count=l_i,
                        excused_count=e_i,
                        absent_count=a_i,
                        attended_count=attended,
                        attendance_rate_percent=_compute_attendance_rate(
                            present_count=p_i,
                            late_count=l_i,
                            excused_count=e_i,
                            total_marked=total_marked,
                        ),
                    )
                )

            rec_rows = (
                await db.execute(
                    select(
                        AttendanceRecord.id,
                        AttendanceRecord.status,
                        AttendanceRecord.remark,
                        AttendanceRecord.marked_at,
                        AttendanceSession.id,
                        AttendanceSession.occurrence_date,
                        AttendanceSession.scheduled_start_time,
                        AttendanceSession.scheduled_end_time,
                        AttendanceSession.status,
                        Course.code,
                        Course.title,
                        CourseSection.section_code,
                    )
                    .join(
                        AttendanceSession,
                        and_(
                            AttendanceSession.tenant_id == AttendanceRecord.tenant_id,
                            AttendanceSession.id == AttendanceRecord.attendance_session_id,
                        ),
                    )
                    .join(
                        CourseOffering,
                        and_(
                            CourseOffering.tenant_id == AttendanceSession.tenant_id,
                            CourseOffering.id == AttendanceSession.course_offering_id,
                        ),
                    )
                    .join(
                        Course,
                        and_(
                            Course.tenant_id == CourseOffering.tenant_id,
                            Course.id == CourseOffering.course_id,
                        ),
                    )
                    .join(
                        CourseSection,
                        and_(
                            CourseSection.tenant_id == AttendanceSession.tenant_id,
                            CourseSection.offering_id == AttendanceSession.course_offering_id,
                            CourseSection.id == AttendanceSession.course_section_id,
                        ),
                    )
                    .where(
                        AttendanceRecord.tenant_id == tenant_ctx.tenant_id,
                        AttendanceRecord.student_id == student.id,
                    )
                    .order_by(
                        AttendanceSession.occurrence_date.desc(),
                        AttendanceSession.scheduled_start_time.desc(),
                    )
                    .limit(30)
                )
            ).all()

            recent_records = [
                {
                    "attendance_record_id": str(rec_id),
                    "attendance_session_id": str(sess_id),
                    "occurrence_date": occ_date.isoformat(),
                    "scheduled_start_time": st.strftime("%H:%M"),
                    "scheduled_end_time": et.strftime("%H:%M"),
                    "session_status": sess_status,
                    "course_code": c_code,
                    "course_title": c_title,
                    "section_code": sec_code,
                    "status": rec_status,
                    "remark": remark,
                    "marked_at": marked_at.isoformat(),
                }
                for (
                    rec_id,
                    rec_status,
                    remark,
                    marked_at,
                    sess_id,
                    occ_date,
                    st,
                    et,
                    sess_status,
                    c_code,
                    c_title,
                    sec_code,
                ) in rec_rows
            ]

            return StudentSelfAttendanceResponse(
                student_id=student.id,
                student_number=student.student_number,
                student_name=student_name,
                course_summaries=course_summaries,
                recent_records=recent_records,
            )
