import hashlib
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, case, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.security import UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.academics.conflict_service import (
    check_interval_dst,
    dates_overlap,
    resolve_iana_tzinfo,
)
from app.modules.academics.models import (
    AcademicRoom,
    AcademicTerm,
    AcademicYear,
    Course,
    CourseOffering,
    CourseRegistration,
    CourseSection,
    Timetable,
    TimetableSession,
)
from app.modules.access.dependencies import record_authz_denial
from app.modules.access.evaluator import ResourceTarget, evaluate_institutional_authorization
from app.modules.access.models import Department
from app.modules.admissions.models import Applicant
from app.modules.attendance.models import AttendanceRecord, AttendanceSession
from app.modules.auth.models import User
from app.modules.examinations.access_helpers import (
    add_exam_audit_event,
    assert_exam_access,
    can_view_informational_attendance,
    exam_assignment_filter_clause,
    raise_exam_conflict,
)
from app.modules.examinations.models import (
    Examination,
    ExaminationAssessmentComponent,
    ExaminationCandidate,
    ExaminationCycle,
    ExaminationResult,
    ExaminationSeating,
    ExaminationSession,
)
from app.modules.examinations.schemas import (
    AssessmentComponentItem,
    AssessmentComponentUpsertRequest,
    CandidateAttendanceInfo,
    CandidateEligibilityDecisionRequest,
    CandidateEvaluateRequest,
    ExamConflictCheckResponse,
    ExamConflictItem,
    ExamCycleCreateRequest,
    ExamCycleItem,
    ExamCycleTransitionRequest,
    ExamCycleUpdateRequest,
    ExaminationCandidateItem,
    ExaminationCreateRequest,
    ExaminationItem,
    ExaminationSeatingItem,
    ExaminationTransitionRequest,
    ExaminationUpdateRequest,
    ExamSessionCreateRequest,
    ExamSessionItem,
    ExamSessionUpdateRequest,
    GradingScaleConfig,
    SeatCancelRequest,
    SessionSeatingAssignRequest,
    SessionSeatingAutoAssignRequest,
)
from app.modules.facilities.availability import validate_academic_room_operational_and_lock
from app.modules.hr.eligibility import validate_eligible_faculty_user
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

_ALLOWED_CYCLE_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"scheduled", "open", "archived"},
    "scheduled": {"draft", "open", "archived"},
    "open": {"scheduled", "in_progress", "archived"},
    "in_progress": {"completed", "archived"},
    "completed": {"results_processing", "archived"},
    "results_processing": {"completed", "results_published", "archived"},
    "results_published": {"archived"},
    "archived": set(),
}

_ALLOWED_EXAM_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"scheduled", "active", "archived"},
    "scheduled": {"draft", "active", "archived"},
    "active": {"marks_entry", "archived"},
    "marks_entry": {"active"},
    "verified": {"marks_entry"},
    "approved": {"archived"},
    "published": {"archived"},
    "archived": set(),
}

_CATEGORY_TO_COMPONENT_TYPE: dict[str, str] = {
    "written": "theory",
    "practical": "practical",
    "viva": "viva",
    "project": "project",
    "internal": "internal",
    "combined": "theory",
}


def resolve_session_utc_interval(
    session_date: date,
    start_t: time,
    end_t: time,
    tz_name: str,
) -> tuple[datetime, datetime]:
    """
    Convert a single-day local interval `[start_t, end_t)` on `session_date` in `tz_name`
    into an unambiguous UTC half-open interval `[utc_start, utc_end)`.

    Fails closed (raises `ValueError`) for unknown timezones, non-positive intervals, and
    DST spring-forward gaps or fall-back ambiguous hours.
    """
    if start_t >= end_t:
        raise ValueError("start_time must be earlier than end_time.")
    tz = resolve_iana_tzinfo(tz_name)
    dst_res = check_interval_dst(session_date, start_t, end_t, tz)
    if dst_res.status == "nonexistent":
        raise ValueError(
            f"Interval {start_t.isoformat()}-{end_t.isoformat()} on {session_date.isoformat()} "
            f"crosses or falls inside a DST spring-forward gap in '{tz_name}'."
        )
    if dst_res.status == "ambiguous":
        raise ValueError(
            f"Interval {start_t.isoformat()}-{end_t.isoformat()} on {session_date.isoformat()} "
            f"crosses or falls inside a DST fall-back ambiguous hour in '{tz_name}'."
        )
    utc_start = datetime.combine(session_date, start_t).replace(tzinfo=tz, fold=0).astimezone(UTC)
    utc_end = datetime.combine(session_date, end_t).replace(tzinfo=tz, fold=0).astimezone(UTC)
    return utc_start, utc_end


def utc_intervals_overlap(
    a_start: datetime,
    a_end: datetime,
    b_start: datetime,
    b_end: datetime,
) -> bool:
    """Return True if half-open UTC intervals `[a_start, a_end)` and `[b_start, b_end)` clash."""
    return a_start < b_end and b_start < a_end


def _advisory_lock_key(kind: str, tenant_id: UUID, resource_id: UUID) -> int:
    """Derive a deterministic signed 64-bit PostgreSQL advisory lock key."""
    digest = hashlib.sha256(f"exam_sched:{kind}:{tenant_id}:{resource_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


class ExaminationManagementService:
    """
    Service layer for Examination Cycles, Examinations, Assessment Components,
    Scheduling & Conflict Detection, Candidate Eligibility, and Seating (CAMPUSOS-015).
    """

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db_manager = db_manager

    # -----------------------------------------------------------------------
    # Internal hydration & conflict helpers
    # -----------------------------------------------------------------------

    async def _build_cycle_item(
        self, db: AsyncSession, cycle: ExaminationCycle, *, tenant_id: UUID
    ) -> ExamCycleItem:
        yr_term = (
            await db.execute(
                select(
                    AcademicYear.code,
                    AcademicYear.name,
                    AcademicTerm.code,
                    AcademicTerm.name,
                )
                .select_from(AcademicTerm)
                .join(
                    AcademicYear,
                    and_(
                        AcademicYear.tenant_id == AcademicTerm.tenant_id,
                        AcademicYear.id == AcademicTerm.academic_year_id,
                    ),
                )
                .where(
                    AcademicTerm.tenant_id == tenant_id,
                    AcademicTerm.id == cycle.academic_term_id,
                )
            )
        ).one()
        exam_count = (
            await db.execute(
                select(func.count(Examination.id)).where(
                    Examination.tenant_id == tenant_id,
                    Examination.cycle_id == cycle.id,
                )
            )
        ).scalar_one()
        scale = (
            GradingScaleConfig.model_validate(cycle.grading_scale_json)
            if cycle.grading_scale_json is not None
            else None
        )
        return ExamCycleItem(
            id=cycle.id,
            tenant_id=cycle.tenant_id,
            academic_year_id=cycle.academic_year_id,
            academic_year_code=yr_term[0],
            academic_year_name=yr_term[1],
            academic_term_id=cycle.academic_term_id,
            academic_term_code=yr_term[2],
            academic_term_name=yr_term[3],
            name=cycle.name,
            code=cycle.code,
            exam_type=cycle.exam_type,  # type: ignore[arg-type]
            start_date=cycle.start_date,
            end_date=cycle.end_date,
            eligibility_open_date=cycle.eligibility_open_date,
            eligibility_close_date=cycle.eligibility_close_date,
            grading_scale=scale,
            allow_self_approval=cycle.allow_self_approval,
            status=cycle.status,  # type: ignore[arg-type]
            notes=cycle.notes,
            exam_count=int(exam_count),
            approved_at=cycle.approved_at,
            approved_by_user_id=cycle.approved_by_user_id,
            published_at=cycle.published_at,
            published_by_user_id=cycle.published_by_user_id,
            created_at=cycle.created_at,
            updated_at=cycle.updated_at,
        )

    async def _build_examination_item(
        self, db: AsyncSession, exam: Examination, *, tenant_id: UUID
    ) -> ExaminationItem:
        row = (
            await db.execute(
                select(
                    ExaminationCycle.code,
                    ExaminationCycle.name,
                    ExaminationCycle.status,
                    AcademicTerm.code,
                    AcademicTerm.name,
                    Department.code,
                    Department.name,
                    Course.code,
                    Course.title,
                    CourseSection.section_code,
                    CourseSection.section_name,
                    CourseSection.faculty_user_id,
                )
                .select_from(Examination)
                .join(
                    ExaminationCycle,
                    and_(
                        ExaminationCycle.tenant_id == Examination.tenant_id,
                        ExaminationCycle.id == Examination.cycle_id,
                    ),
                )
                .join(
                    AcademicTerm,
                    and_(
                        AcademicTerm.tenant_id == Examination.tenant_id,
                        AcademicTerm.id == Examination.academic_term_id,
                    ),
                )
                .join(
                    Department,
                    and_(
                        Department.tenant_id == Examination.tenant_id,
                        Department.id == Examination.department_id,
                    ),
                )
                .join(
                    Course,
                    and_(
                        Course.tenant_id == Examination.tenant_id,
                        Course.id == Examination.course_id,
                    ),
                )
                .join(
                    CourseSection,
                    and_(
                        CourseSection.tenant_id == Examination.tenant_id,
                        CourseSection.id == Examination.course_section_id,
                    ),
                )
                .where(
                    Examination.tenant_id == tenant_id,
                    Examination.id == exam.id,
                )
            )
        ).first()
        # Query directly anchored by exam columns using independent subselects via tuple
        if row is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="EXAM_NOT_FOUND",
                title="Examination Not Found",
                detail="Examination metadata could not be resolved.",
            )

        examiner_name: str | None = None
        if exam.primary_examiner_user_id is not None:
            examiner_name = (
                await db.execute(
                    select(User.full_name).where(User.id == exam.primary_examiner_user_id)
                )
            ).scalar_one_or_none()

        comp_rows = (
            (
                await db.execute(
                    select(ExaminationAssessmentComponent)
                    .where(
                        ExaminationAssessmentComponent.tenant_id == tenant_id,
                        ExaminationAssessmentComponent.examination_id == exam.id,
                    )
                    .order_by(
                        ExaminationAssessmentComponent.display_order.asc(),
                        ExaminationAssessmentComponent.code.asc(),
                    )
                )
            )
            .scalars()
            .all()
        )
        components = [
            AssessmentComponentItem(
                id=c.id,
                examination_id=c.examination_id,
                code=c.code,
                name=c.name,
                component_type=c.component_type,  # type: ignore[arg-type]
                max_marks=c.max_marks,
                passing_marks=c.passing_marks,
                display_order=c.display_order,
                is_required=c.is_required,
                created_at=c.created_at,
                updated_at=c.updated_at,
            )
            for c in comp_rows
        ]

        counts = (
            await db.execute(
                select(
                    func.count(ExaminationCandidate.id),
                    func.coalesce(
                        func.sum(
                            case(
                                (
                                    ExaminationCandidate.eligibility_status.in_(
                                        ["eligible", "exempted"]
                                    ),
                                    1,
                                ),
                                else_=0,
                            )
                        ),
                        0,
                    ),
                ).where(
                    ExaminationCandidate.tenant_id == tenant_id,
                    ExaminationCandidate.examination_id == exam.id,
                )
            )
        ).one()
        pub_count = (
            await db.execute(
                select(func.count(ExaminationResult.id)).where(
                    ExaminationResult.tenant_id == tenant_id,
                    ExaminationResult.examination_id == exam.id,
                    ExaminationResult.is_published.is_(True),
                )
            )
        ).scalar_one()

        return ExaminationItem(
            id=exam.id,
            tenant_id=exam.tenant_id,
            cycle_id=exam.cycle_id,
            cycle_code=row[0],
            cycle_name=row[1],
            cycle_status=row[2],  # type: ignore[arg-type]
            academic_term_id=exam.academic_term_id,
            academic_term_code=row[3],
            academic_term_name=row[4],
            department_id=exam.department_id,
            department_code=row[5],
            department_name=row[6],
            course_id=exam.course_id,
            course_code=row[7],
            course_title=row[8],
            course_offering_id=exam.course_offering_id,
            course_section_id=exam.course_section_id,
            section_code=row[9],
            section_name=row[10],
            section_faculty_user_id=row[11],
            code=exam.code,
            title=exam.title,
            category=exam.category,  # type: ignore[arg-type]
            max_marks=exam.max_marks,
            passing_marks=exam.passing_marks,
            duration_minutes=exam.duration_minutes,
            primary_examiner_user_id=exam.primary_examiner_user_id,
            primary_examiner_name=examiner_name,
            instructions=exam.instructions,
            status=exam.status,  # type: ignore[arg-type]
            components=components,
            candidate_count=int(counts[0]),
            eligible_count=int(counts[1]),
            published_result_count=int(pub_count),
            created_at=exam.created_at,
            updated_at=exam.updated_at,
        )

    async def _build_session_item(
        self, db: AsyncSession, sess: ExaminationSession, *, tenant_id: UUID
    ) -> ExamSessionItem:
        meta = (
            await db.execute(
                select(
                    Examination.code,
                    Examination.title,
                    AcademicRoom.room_code,
                    AcademicRoom.room_name,
                    AcademicRoom.capacity,
                )
                .select_from(ExaminationSession)
                .join(
                    Examination,
                    and_(
                        Examination.tenant_id == ExaminationSession.tenant_id,
                        Examination.id == ExaminationSession.examination_id,
                    ),
                )
                .join(
                    AcademicRoom,
                    and_(
                        AcademicRoom.tenant_id == ExaminationSession.tenant_id,
                        AcademicRoom.id == ExaminationSession.room_id,
                    ),
                )
                .where(
                    ExaminationSession.tenant_id == tenant_id,
                    ExaminationSession.id == sess.id,
                )
                .limit(1)
            )
        ).first()
        invig_name: str | None = None
        if sess.invigilator_user_id is not None:
            invig_name = (
                await db.execute(select(User.full_name).where(User.id == sess.invigilator_user_id))
            ).scalar_one_or_none()
        assigned_count = (
            await db.execute(
                select(func.count(ExaminationSeating.id)).where(
                    ExaminationSeating.tenant_id == tenant_id,
                    ExaminationSeating.examination_session_id == sess.id,
                    ExaminationSeating.status == "assigned",
                )
            )
        ).scalar_one()
        return ExamSessionItem(
            id=sess.id,
            tenant_id=sess.tenant_id,
            examination_id=sess.examination_id,
            examination_code=meta[0] if meta else "",
            examination_title=meta[1] if meta else "",
            room_id=sess.room_id,
            room_code=meta[2] if meta else "",
            room_name=meta[3] if meta else "",
            room_capacity=int(meta[4]) if meta else 0,
            invigilator_user_id=sess.invigilator_user_id,
            invigilator_name=invig_name,
            session_date=sess.session_date,
            start_time=sess.start_time,
            end_time=sess.end_time,
            timezone=sess.timezone,
            allocated_capacity=sess.allocated_capacity,
            assigned_seats_count=int(assigned_count),
            status=sess.status,  # type: ignore[arg-type]
            notes=sess.notes,
            created_at=sess.created_at,
            updated_at=sess.updated_at,
        )

    async def _acquire_scheduling_locks(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        exam_id: UUID,
        room_ids: Sequence[UUID],
        invigilator_user_ids: Sequence[UUID | None],
        student_ids: Sequence[UUID],
    ) -> None:
        """
        Acquire transaction-local PostgreSQL advisory locks (`pg_advisory_xact_lock`) for
        all shared scheduling resources (examination, rooms, invigilators, and students) in
        strictly sorted key order to eliminate concurrent cross-exam races and ABBA deadlocks.
        """
        keys: set[int] = {_advisory_lock_key("exam", tenant_id, exam_id)}
        for rid in room_ids:
            keys.add(_advisory_lock_key("room", tenant_id, rid))
        for inv_id in invigilator_user_ids:
            if inv_id is not None:
                keys.add(_advisory_lock_key("invig", tenant_id, inv_id))
        for sid in student_ids:
            keys.add(_advisory_lock_key("student", tenant_id, sid))

        for lock_key in sorted(keys):
            await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": lock_key})

    async def _get_section_student_ids(
        self, db: AsyncSession, *, tenant_id: UUID, course_section_id: UUID
    ) -> list[UUID]:
        return list(
            (
                await db.execute(
                    select(CourseRegistration.student_id)
                    .where(
                        CourseRegistration.tenant_id == tenant_id,
                        CourseRegistration.section_id == course_section_id,
                        CourseRegistration.status == "registered",
                    )
                    .order_by(CourseRegistration.student_id.asc())
                )
            )
            .scalars()
            .all()
        )

    async def _detect_session_conflicts(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        exam: Examination,
        cycle: ExaminationCycle,
        room: AcademicRoom,
        session_date: date,
        start_t: time,
        end_t: time,
        tz_name: str,
        allocated_capacity: int,
        invigilator_user_id: UUID | None,
        exclude_session_id: UUID | None = None,
    ) -> list[ExamConflictItem]:
        conflicts: list[ExamConflictItem] = []

        # 1. Cycle window & room capacity checks
        if not (cycle.start_date <= session_date <= cycle.end_date):
            conflicts.append(
                ExamConflictItem(
                    conflict_type="OUTSIDE_CYCLE_DATES",
                    severity="blocking",
                    message=(
                        f"Session date {session_date.isoformat()} falls outside examination cycle "
                        f"window ({cycle.start_date.isoformat()} to {cycle.end_date.isoformat()})."
                    ),
                    conflicting_entity_id=cycle.id,
                    conflicting_code=cycle.code,
                )
            )

        if allocated_capacity > room.capacity:
            conflicts.append(
                ExamConflictItem(
                    conflict_type="ROOM_CAPACITY_EXCEEDED",
                    severity="blocking",
                    message=(
                        f"Allocated capacity ({allocated_capacity}) exceeds room "
                        f"'{room.room_code}' capacity ({room.capacity})."
                    ),
                    conflicting_entity_id=room.id,
                    conflicting_code=room.room_code,
                )
            )

        # 2. DST transition & timezone validation
        try:
            tz = resolve_iana_tzinfo(tz_name)
        except ValueError as exc:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="INVALID_TIMEZONE",
                title="Invalid IANA Timezone",
                detail=str(exc),
            ) from exc

        dst_res = check_interval_dst(session_date, start_t, end_t, tz)
        if dst_res.status == "nonexistent":
            conflicts.append(
                ExamConflictItem(
                    conflict_type="DST_NONEXISTENT_TIME",
                    severity="blocking",
                    message=(
                        f"Session interval {start_t.isoformat()}-{end_t.isoformat()} on "
                        f"{session_date.isoformat()} crosses or falls inside a DST spring-forward "
                        f"gap in '{tz_name}'."
                    ),
                )
            )
            return conflicts
        if dst_res.status == "ambiguous":
            conflicts.append(
                ExamConflictItem(
                    conflict_type="DST_AMBIGUOUS_TIME",
                    severity="blocking",
                    message=(
                        f"Session interval {start_t.isoformat()}-{end_t.isoformat()} on "
                        f"{session_date.isoformat()} falls inside or crosses a DST fall-back "
                        f"ambiguous hour in '{tz_name}'."
                    ),
                )
            )
            return conflicts

        utc_start, utc_end = resolve_session_utc_interval(session_date, start_t, end_t, tz_name)
        # Any Earth IANA zone (UTC-12 to UTC+14) local calendar date intersecting
        # `[utc_start, utc_end)` must lie within `[utc_start.date() - 1d, utc_end.date() + 1d]`.
        min_cand_date = utc_start.date() - timedelta(days=1)
        max_cand_date = utc_end.date() + timedelta(days=1)
        cand_dates = [
            min_cand_date + timedelta(days=offset)
            for offset in range((max_cand_date - min_cand_date).days + 1)
        ]
        cand_weekdays = sorted({_PYTHON_WEEKDAY_TO_NAME[d.weekday()] for d in cand_dates})

        # 3. Room conflicts with other active examination sessions across all timezones
        other_exam_sess_q = (
            select(ExaminationSession, Examination.code)
            .join(
                Examination,
                and_(
                    Examination.tenant_id == ExaminationSession.tenant_id,
                    Examination.id == ExaminationSession.examination_id,
                ),
            )
            .where(
                ExaminationSession.tenant_id == tenant_id,
                ExaminationSession.session_date.between(min_cand_date, max_cand_date),
                ExaminationSession.status != "cancelled",
                ExaminationSession.room_id == room.id,
            )
        )
        if exclude_session_id is not None:
            other_exam_sess_q = other_exam_sess_q.where(ExaminationSession.id != exclude_session_id)
        for other_sess, other_exam_code in (await db.execute(other_exam_sess_q)).all():
            other_utc_s, other_utc_e = resolve_session_utc_interval(
                other_sess.session_date,
                other_sess.start_time,
                other_sess.end_time,
                other_sess.timezone,
            )
            if utc_intervals_overlap(utc_start, utc_end, other_utc_s, other_utc_e):
                conflicts.append(
                    ExamConflictItem(
                        conflict_type="ROOM_CONFLICT",
                        severity="blocking",
                        message=(
                            f"Room '{room.room_code}' is already booked by exam "
                            f"'{other_exam_code}' "
                            f"({other_sess.session_date.isoformat()} "
                            f"{other_sess.start_time.strftime('%H:%M')}-"
                            f"{other_sess.end_time.strftime('%H:%M')} {other_sess.timezone})."
                        ),
                        conflicting_entity_id=other_sess.id,
                        conflicting_code=other_exam_code,
                    )
                )

        # 4. Room conflicts against published TimetableSessions (UTC via Timetable.timezone)
        tt_room_rows = (
            await db.execute(
                select(TimetableSession, Timetable.name, Timetable.timezone)
                .join(
                    Timetable,
                    and_(
                        Timetable.tenant_id == TimetableSession.tenant_id,
                        Timetable.id == TimetableSession.timetable_id,
                    ),
                )
                .where(
                    TimetableSession.tenant_id == tenant_id,
                    Timetable.status == "published",
                    TimetableSession.room_id == room.id,
                    TimetableSession.day_of_week.in_(cand_weekdays),
                    TimetableSession.effective_start_date <= max_cand_date,
                    TimetableSession.effective_end_date >= min_cand_date,
                )
            )
        ).all()
        for tt_sess, tt_name, tt_tz_name in tt_rows_iterable(tt_room_rows):
            for occ_date in cand_dates:
                if _PYTHON_WEEKDAY_TO_NAME[occ_date.weekday()] != tt_sess.day_of_week:
                    continue
                if not (tt_sess.effective_start_date <= occ_date <= tt_sess.effective_end_date):
                    continue
                tt_utc_s, tt_utc_e = resolve_session_utc_interval(
                    occ_date, tt_sess.start_time, tt_sess.end_time, tt_tz_name
                )
                if utc_intervals_overlap(utc_start, utc_end, tt_utc_s, tt_utc_e):
                    conflicts.append(
                        ExamConflictItem(
                            conflict_type="ROOM_TIMETABLE_CONFLICT",
                            severity="blocking",
                            message=(
                                f"Room '{room.room_code}' has a published class in timetable "
                                f"'{tt_name}' on {occ_date.isoformat()} "
                                f"({tt_sess.start_time.strftime('%H:%M')}-"
                                f"{tt_sess.end_time.strftime('%H:%M')} {tt_tz_name})."
                            ),
                            conflicting_entity_id=tt_sess.id,
                            conflicting_code=tt_name,
                        )
                    )
                    break

        # 5. Invigilator conflicts (other exam sessions + published timetable sessions in UTC)
        if invigilator_user_id is not None:
            invig_sess_q = (
                select(ExaminationSession, Examination.code)
                .join(
                    Examination,
                    and_(
                        Examination.tenant_id == ExaminationSession.tenant_id,
                        Examination.id == ExaminationSession.examination_id,
                    ),
                )
                .where(
                    ExaminationSession.tenant_id == tenant_id,
                    ExaminationSession.session_date.between(min_cand_date, max_cand_date),
                    ExaminationSession.status != "cancelled",
                    ExaminationSession.invigilator_user_id == invigilator_user_id,
                )
            )
            if exclude_session_id is not None:
                invig_sess_q = invig_sess_q.where(ExaminationSession.id != exclude_session_id)
            for other_sess, other_exam_code in (await db.execute(invig_sess_q)).all():
                other_utc_s, other_utc_e = resolve_session_utc_interval(
                    other_sess.session_date,
                    other_sess.start_time,
                    other_sess.end_time,
                    other_sess.timezone,
                )
                if utc_intervals_overlap(utc_start, utc_end, other_utc_s, other_utc_e):
                    conflicts.append(
                        ExamConflictItem(
                            conflict_type="INVIGILATOR_CONFLICT",
                            severity="blocking",
                            message=(
                                f"Assigned invigilator is already scheduled for exam "
                                f"'{other_exam_code}' ({other_sess.session_date.isoformat()} "
                                f"{other_sess.start_time.strftime('%H:%M')}-"
                                f"{other_sess.end_time.strftime('%H:%M')} {other_sess.timezone})."
                            ),
                            conflicting_entity_id=other_sess.id,
                            conflicting_code=other_exam_code,
                        )
                    )

            invig_tt_rows = (
                await db.execute(
                    select(TimetableSession, Timetable.name, Timetable.timezone)
                    .join(
                        Timetable,
                        and_(
                            Timetable.tenant_id == TimetableSession.tenant_id,
                            Timetable.id == TimetableSession.timetable_id,
                        ),
                    )
                    .where(
                        TimetableSession.tenant_id == tenant_id,
                        Timetable.status == "published",
                        TimetableSession.faculty_user_id == invigilator_user_id,
                        TimetableSession.day_of_week.in_(cand_weekdays),
                        TimetableSession.effective_start_date <= max_cand_date,
                        TimetableSession.effective_end_date >= min_cand_date,
                    )
                )
            ).all()
            for tt_sess, tt_name, tt_tz_name in invig_tt_rows:
                for occ_date in cand_dates:
                    if _PYTHON_WEEKDAY_TO_NAME[occ_date.weekday()] != tt_sess.day_of_week:
                        continue
                    if not (tt_sess.effective_start_date <= occ_date <= tt_sess.effective_end_date):
                        continue
                    tt_utc_s, tt_utc_e = resolve_session_utc_interval(
                        occ_date, tt_sess.start_time, tt_sess.end_time, tt_tz_name
                    )
                    if utc_intervals_overlap(utc_start, utc_end, tt_utc_s, tt_utc_e):
                        conflicts.append(
                            ExamConflictItem(
                                conflict_type="INVIGILATOR_TIMETABLE_CONFLICT",
                                severity="blocking",
                                message=(
                                    f"Assigned invigilator has a published teaching session in "
                                    f"'{tt_name}' on {occ_date.isoformat()} "
                                    f"({tt_sess.start_time.strftime('%H:%M')}-"
                                    f"{tt_sess.end_time.strftime('%H:%M')} {tt_tz_name})."
                                ),
                                conflicting_entity_id=tt_sess.id,
                                conflicting_code=tt_name,
                            )
                        )
                        break

        # 6. Student exam clash checks in UTC across timezones & date boundaries:
        #    any actively registered student in this exam's section who also holds an
        #    active/eligible/pending candidacy in another exam with overlapping UTC sitting.
        section_student_ids = await self._get_section_student_ids(
            db, tenant_id=tenant_id, course_section_id=exam.course_section_id
        )
        if section_student_ids:
            other_stu_exams = (
                await db.execute(
                    select(
                        ExaminationSession,
                        Examination.code,
                        Student.student_number,
                    )
                    .join(
                        Examination,
                        and_(
                            Examination.tenant_id == ExaminationSession.tenant_id,
                            Examination.id == ExaminationSession.examination_id,
                        ),
                    )
                    .join(
                        ExaminationCandidate,
                        and_(
                            ExaminationCandidate.tenant_id == Examination.tenant_id,
                            ExaminationCandidate.examination_id == Examination.id,
                        ),
                    )
                    .join(
                        Student,
                        and_(
                            Student.tenant_id == ExaminationCandidate.tenant_id,
                            Student.id == ExaminationCandidate.student_id,
                        ),
                    )
                    .where(
                        ExaminationSession.tenant_id == tenant_id,
                        ExaminationSession.session_date.between(min_cand_date, max_cand_date),
                        ExaminationSession.status != "cancelled",
                        ExaminationSession.examination_id != exam.id,
                        ExaminationCandidate.student_id.in_(section_student_ids),
                        ExaminationCandidate.eligibility_status.in_(
                            ["pending", "eligible", "exempted"]
                        ),
                        ExaminationCandidate.enrollment_status == "enrolled",
                    )
                )
            ).all()
            seen_clash_pairs: set[tuple[UUID, str]] = set()
            for other_sess, other_exam_code, stu_num in other_stu_exams:
                other_utc_s, other_utc_e = resolve_session_utc_interval(
                    other_sess.session_date,
                    other_sess.start_time,
                    other_sess.end_time,
                    other_sess.timezone,
                )
                if utc_intervals_overlap(utc_start, utc_end, other_utc_s, other_utc_e):
                    key = (other_sess.id, stu_num)
                    if key in seen_clash_pairs:
                        continue
                    seen_clash_pairs.add(key)
                    conflicts.append(
                        ExamConflictItem(
                            conflict_type="STUDENT_EXAM_CONFLICT",
                            severity="blocking",
                            message=(
                                f"Student '{stu_num}' is also scheduled for exam "
                                f"'{other_exam_code}' on {other_sess.session_date.isoformat()} "
                                f"({other_sess.start_time.strftime('%H:%M')}-"
                                f"{other_sess.end_time.strftime('%H:%M')} {other_sess.timezone})."
                            ),
                            conflicting_entity_id=other_sess.id,
                            conflicting_code=other_exam_code,
                        )
                    )

        # Explicitly use dates_overlap to keep cycle date overlap consistent if multi-day exams
        _ = dates_overlap(session_date, session_date, cycle.start_date, cycle.end_date)
        return conflicts

    # -----------------------------------------------------------------------
    # Examination Cycles
    # -----------------------------------------------------------------------

    async def list_cycles(
        self,
        *,
        tenant_ctx: TenantContext,
        academic_term_id: UUID | None = None,
        status_filter: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[ExamCycleItem], int]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            filters = [ExaminationCycle.tenant_id == tenant_ctx.tenant_id]
            if academic_term_id is not None:
                filters.append(ExaminationCycle.academic_term_id == academic_term_id)
            if status_filter is not None:
                filters.append(ExaminationCycle.status == status_filter)

            total = (
                await db.execute(select(func.count(ExaminationCycle.id)).where(*filters))
            ).scalar_one()
            rows = (
                (
                    await db.execute(
                        select(ExaminationCycle)
                        .where(*filters)
                        .order_by(ExaminationCycle.start_date.desc(), ExaminationCycle.code.asc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = [
                await self._build_cycle_item(db, row, tenant_id=tenant_ctx.tenant_id)
                for row in rows
            ]
            return items, int(total)

    async def create_cycle(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: ExamCycleCreateRequest,
    ) -> ExamCycleItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            year = (
                await db.execute(
                    select(AcademicYear).where(
                        AcademicYear.tenant_id == tenant_ctx.tenant_id,
                        AcademicYear.id == payload.academic_year_id,
                    )
                )
            ).scalar_one_or_none()
            if year is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ACADEMIC_YEAR_NOT_FOUND",
                    title="Academic Year Not Found",
                    detail="Referenced academic year was not found in this institution.",
                )

            term = (
                await db.execute(
                    select(AcademicTerm).where(
                        AcademicTerm.tenant_id == tenant_ctx.tenant_id,
                        AcademicTerm.id == payload.academic_term_id,
                    )
                )
            ).scalar_one_or_none()
            if term is None or term.academic_year_id != year.id:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="ACADEMIC_TERM_YEAR_MISMATCH",
                    title="Invalid Academic Term",
                    detail="Academic term must exist and belong to the specified academic year.",
                )

            cycle = ExaminationCycle(
                tenant_id=tenant_ctx.tenant_id,
                academic_year_id=payload.academic_year_id,
                academic_term_id=payload.academic_term_id,
                name=payload.name,
                code=payload.code,
                exam_type=payload.exam_type,
                start_date=payload.start_date,
                end_date=payload.end_date,
                eligibility_open_date=payload.eligibility_open_date,
                eligibility_close_date=payload.eligibility_close_date,
                grading_scale_json=(
                    payload.grading_scale.model_dump(mode="json")
                    if payload.grading_scale is not None
                    else None
                ),
                allow_self_approval=payload.allow_self_approval,
                status="draft",
                notes=payload.notes,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            try:
                db.add(cycle)
                await db.flush()
                add_exam_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    action="cycle_created",
                    cycle_id=cycle.id,
                    new_value={
                        "code": cycle.code,
                        "exam_type": cycle.exam_type,
                        "status": cycle.status,
                        "start_date": cycle.start_date.isoformat(),
                        "end_date": cycle.end_date.isoformat(),
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                raise_exam_conflict(exc, fallback_detail="Could not create examination cycle.")
            await db.refresh(cycle)
            return await self._build_cycle_item(db, cycle, tenant_id=tenant_ctx.tenant_id)

    async def update_cycle(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        cycle_id: UUID,
        payload: ExamCycleUpdateRequest,
    ) -> ExamCycleItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            cycle = (
                await db.execute(
                    select(ExaminationCycle)
                    .where(
                        ExaminationCycle.tenant_id == tenant_ctx.tenant_id,
                        ExaminationCycle.id == cycle_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if cycle is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_CYCLE_NOT_FOUND",
                    title="Examination Cycle Not Found",
                    detail="Examination cycle does not exist in this institution.",
                )
            if cycle.status in ("results_published", "archived"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="EXAM_CYCLE_LOCKED",
                    title="Examination Cycle Locked",
                    detail=f"Cannot modify examination cycle while in '{cycle.status}' status.",
                )

            prev_snapshot = {
                "name": cycle.name,
                "start_date": cycle.start_date.isoformat(),
                "end_date": cycle.end_date.isoformat(),
                "allow_self_approval": cycle.allow_self_approval,
            }
            if payload.name is not None:
                cycle.name = payload.name
            if payload.exam_type is not None:
                cycle.exam_type = payload.exam_type
            if payload.start_date is not None:
                cycle.start_date = payload.start_date
            if payload.end_date is not None:
                cycle.end_date = payload.end_date
            if cycle.start_date > cycle.end_date:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="INVALID_DATE_RANGE",
                    title="Invalid Cycle Dates",
                    detail="Cycle start_date must be on or before end_date.",
                )

            if payload.clear_eligibility_window:
                cycle.eligibility_open_date = None
                cycle.eligibility_close_date = None
            elif (
                payload.eligibility_open_date is not None
                or payload.eligibility_close_date is not None
            ):
                new_open = payload.eligibility_open_date or cycle.eligibility_open_date
                new_close = payload.eligibility_close_date or cycle.eligibility_close_date
                if new_open is None or new_close is None or new_open > new_close:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        code="INVALID_ELIGIBILITY_WINDOW",
                        title="Invalid Eligibility Window",
                        detail=("Eligibility window requires valid dates with open <= close."),
                    )
                cycle.eligibility_open_date = new_open
                cycle.eligibility_close_date = new_close

            if payload.clear_grading_scale:
                cycle.grading_scale_json = None
            elif payload.grading_scale is not None:
                cycle.grading_scale_json = payload.grading_scale.model_dump(mode="json")

            if payload.allow_self_approval is not None:
                cycle.allow_self_approval = payload.allow_self_approval
            if payload.notes is not None:
                cycle.notes = payload.notes
            cycle.updated_by_user_id = identity.user_id

            add_exam_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="cycle_updated",
                cycle_id=cycle.id,
                previous_value=prev_snapshot,
                new_value={
                    "name": cycle.name,
                    "start_date": cycle.start_date.isoformat(),
                    "end_date": cycle.end_date.isoformat(),
                    "allow_self_approval": cycle.allow_self_approval,
                },
            )
            try:
                await db.flush()
            except DBAPIError as exc:
                raise_exam_conflict(exc, fallback_detail="Could not update examination cycle.")
            await db.refresh(cycle)
            return await self._build_cycle_item(db, cycle, tenant_id=tenant_ctx.tenant_id)

    async def transition_cycle(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        cycle_id: UUID,
        payload: ExamCycleTransitionRequest,
    ) -> ExamCycleItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            cycle = (
                await db.execute(
                    select(ExaminationCycle)
                    .where(
                        ExaminationCycle.tenant_id == tenant_ctx.tenant_id,
                        ExaminationCycle.id == cycle_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if cycle is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_CYCLE_NOT_FOUND",
                    title="Examination Cycle Not Found",
                    detail="Examination cycle does not exist in this institution.",
                )

            allowed_targets = _ALLOWED_CYCLE_TRANSITIONS.get(cycle.status, set())
            if payload.target_status not in allowed_targets:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="INVALID_CYCLE_TRANSITION",
                    title="Invalid Cycle Lifecycle Transition",
                    detail=(
                        f"Examination cycle cannot transition from '{cycle.status}' to "
                        f"'{payload.target_status}'."
                    ),
                )

            now = datetime.now(UTC)
            prev_status = cycle.status
            cycle.status = payload.target_status
            cycle.updated_by_user_id = identity.user_id
            if payload.target_status == "results_published":
                cycle.published_at = now
                cycle.published_by_user_id = identity.user_id

            add_exam_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="cycle_transitioned",
                cycle_id=cycle.id,
                previous_value={"status": prev_status},
                new_value={"status": cycle.status},
                reason=payload.notes,
            )
            await db.flush()
            await db.refresh(cycle)
            return await self._build_cycle_item(db, cycle, tenant_id=tenant_ctx.tenant_id)

    # -----------------------------------------------------------------------
    # Examinations & Assessment Components
    # -----------------------------------------------------------------------

    async def list_examinations(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        cycle_id: UUID | None = None,
        department_id: UUID | None = None,
        course_section_id: UUID | None = None,
        status_filter: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[ExaminationItem], int]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            filters = [Examination.tenant_id == tenant_ctx.tenant_id]
            if cycle_id is not None:
                filters.append(Examination.cycle_id == cycle_id)
            if department_id is not None:
                filters.append(Examination.department_id == department_id)
            if course_section_id is not None:
                filters.append(Examination.course_section_id == course_section_id)
            if status_filter is not None:
                filters.append(Examination.status == status_filter)

            scope_clause = exam_assignment_filter_clause(identity, "exams.exam.view")
            if scope_clause is not None:
                filters.append(scope_clause)

            base_q = (
                select(Examination)
                .join(
                    CourseSection,
                    and_(
                        CourseSection.tenant_id == Examination.tenant_id,
                        CourseSection.id == Examination.course_section_id,
                    ),
                )
                .where(*filters)
            )
            total = (
                await db.execute(select(func.count()).select_from(base_q.subquery()))
            ).scalar_one()
            rows = (
                (
                    await db.execute(
                        base_q.order_by(Examination.created_at.desc(), Examination.code.asc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = [
                await self._build_examination_item(db, exam, tenant_id=tenant_ctx.tenant_id)
                for exam in rows
            ]
            return items, int(total)

    async def get_examination(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        examination_id: UUID,
    ) -> ExaminationItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            exam = (
                await db.execute(
                    select(Examination).where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == examination_id,
                    )
                )
            ).scalar_one_or_none()
            if exam is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_NOT_FOUND",
                    title="Examination Not Found",
                    detail="Examination does not exist in this institution.",
                )
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.exam.view",
                exam=exam,
                db_manager=self._db_manager,
            )
            return await self._build_examination_item(db, exam, tenant_id=tenant_ctx.tenant_id)

    async def create_examination(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: ExaminationCreateRequest,
    ) -> ExaminationItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            cycle = (
                await db.execute(
                    select(ExaminationCycle).where(
                        ExaminationCycle.tenant_id == tenant_ctx.tenant_id,
                        ExaminationCycle.id == payload.cycle_id,
                    )
                )
            ).scalar_one_or_none()
            if cycle is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_CYCLE_NOT_FOUND",
                    title="Examination Cycle Not Found",
                    detail="Referenced examination cycle does not exist in this institution.",
                )
            if cycle.status in ("results_published", "archived"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="EXAM_CYCLE_LOCKED",
                    title="Cycle Locked",
                    detail=f"Cannot add examinations to cycle in '{cycle.status}' status.",
                )

            sec_row = (
                await db.execute(
                    select(CourseSection, CourseOffering)
                    .join(
                        CourseOffering,
                        and_(
                            CourseOffering.tenant_id == CourseSection.tenant_id,
                            CourseOffering.id == CourseSection.offering_id,
                        ),
                    )
                    .where(
                        CourseSection.tenant_id == tenant_ctx.tenant_id,
                        CourseSection.id == payload.course_section_id,
                    )
                )
            ).first()
            if sec_row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="COURSE_SECTION_NOT_FOUND",
                    title="Course Section Not Found",
                    detail="Referenced course section does not exist in this institution.",
                )
            section, offering = sec_row

            if offering.academic_term_id != cycle.academic_term_id:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="EXAM_TERM_MISMATCH",
                    title="Academic Term Mismatch",
                    detail=(
                        "Course section belongs to a different academic term than the selected "
                        "examination cycle."
                    ),
                )

            decision = evaluate_institutional_authorization(
                identity=identity,
                permission="exams.exam.manage",
                target=ResourceTarget(
                    tenant_id=tenant_ctx.tenant_id,
                    department_id=offering.department_id,
                    course_id=offering.course_id,
                ),
            )
            if not decision.allowed:
                await record_authz_denial(
                    self._db_manager,
                    actor_user_id=identity.user_id,
                    tenant_id=tenant_ctx.tenant_id,
                    membership_id=identity.membership_id,
                    action="authz.denied.exams.exam.manage",
                    resource_type="course_section",
                    resource_id=str(section.id),
                    reason=decision.reason,
                )
                raise CampusOSError(
                    status_code=status.HTTP_403_FORBIDDEN,
                    code="FORBIDDEN_SCOPE",
                    title="Insufficient Examination Permissions",
                    detail="You are not authorized to create examinations for this department.",
                )

            exam = Examination(
                tenant_id=tenant_ctx.tenant_id,
                cycle_id=cycle.id,
                academic_term_id=cycle.academic_term_id,
                department_id=offering.department_id,
                course_id=offering.course_id,
                course_offering_id=offering.id,
                course_section_id=section.id,
                code=payload.code,
                title=payload.title,
                category=payload.category,
                max_marks=payload.max_marks,
                passing_marks=payload.passing_marks,
                duration_minutes=payload.duration_minutes,
                primary_examiner_user_id=payload.primary_examiner_user_id,
                instructions=payload.instructions,
                status="draft",
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            try:
                db.add(exam)
                await db.flush()

                if payload.components:
                    for comp in payload.components:
                        db.add(
                            ExaminationAssessmentComponent(
                                tenant_id=tenant_ctx.tenant_id,
                                examination_id=exam.id,
                                code=comp.code,
                                name=comp.name,
                                component_type=comp.component_type,
                                max_marks=comp.max_marks,
                                passing_marks=comp.passing_marks,
                                display_order=comp.display_order,
                                is_required=comp.is_required,
                                created_by_user_id=identity.user_id,
                                updated_by_user_id=identity.user_id,
                            )
                        )
                else:
                    db.add(
                        ExaminationAssessmentComponent(
                            tenant_id=tenant_ctx.tenant_id,
                            examination_id=exam.id,
                            code="MAIN",
                            name=payload.title[:120],
                            component_type=_CATEGORY_TO_COMPONENT_TYPE.get(
                                payload.category, "theory"
                            ),
                            max_marks=payload.max_marks,
                            passing_marks=payload.passing_marks,
                            display_order=1,
                            is_required=True,
                            created_by_user_id=identity.user_id,
                            updated_by_user_id=identity.user_id,
                        )
                    )

                add_exam_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    action="exam_created",
                    cycle_id=cycle.id,
                    examination_id=exam.id,
                    new_value={
                        "code": exam.code,
                        "course_section_id": str(exam.course_section_id),
                        "max_marks": str(exam.max_marks),
                        "passing_marks": str(exam.passing_marks),
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                raise_exam_conflict(exc, fallback_detail="Could not create examination.")
            await db.refresh(exam)
            return await self._build_examination_item(db, exam, tenant_id=tenant_ctx.tenant_id)

    async def update_examination(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        examination_id: UUID,
        payload: ExaminationUpdateRequest,
    ) -> ExaminationItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            exam = (
                await db.execute(
                    select(Examination)
                    .where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == examination_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if exam is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_NOT_FOUND",
                    title="Examination Not Found",
                    detail="Examination does not exist.",
                )
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.exam.manage",
                exam=exam,
                db_manager=self._db_manager,
            )
            if exam.status in ("approved", "published", "archived"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="EXAM_LOCKED",
                    title="Examination Locked",
                    detail=f"Cannot modify examination in '{exam.status}' status.",
                )

            if payload.title is not None:
                exam.title = payload.title
            if payload.category is not None:
                exam.category = payload.category
            if payload.max_marks is not None:
                exam.max_marks = payload.max_marks
            if payload.passing_marks is not None:
                exam.passing_marks = payload.passing_marks
            if exam.passing_marks > exam.max_marks:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="INVALID_MARKS_CONFIGURATION",
                    title="Invalid Marks Thresholds",
                    detail="passing_marks cannot exceed max_marks.",
                )
            if payload.duration_minutes is not None:
                exam.duration_minutes = payload.duration_minutes
            if payload.clear_primary_examiner:
                exam.primary_examiner_user_id = None
            elif payload.primary_examiner_user_id is not None:
                exam.primary_examiner_user_id = payload.primary_examiner_user_id
            if payload.instructions is not None:
                exam.instructions = payload.instructions
            exam.updated_by_user_id = identity.user_id

            add_exam_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="exam_updated",
                cycle_id=exam.cycle_id,
                examination_id=exam.id,
                new_value={
                    "title": exam.title,
                    "max_marks": str(exam.max_marks),
                    "passing_marks": str(exam.passing_marks),
                },
            )
            await db.flush()
            await db.refresh(exam)
            return await self._build_examination_item(db, exam, tenant_id=tenant_ctx.tenant_id)

    async def replace_components(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        examination_id: UUID,
        payload: AssessmentComponentUpsertRequest,
    ) -> ExaminationItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            exam = (
                await db.execute(
                    select(Examination)
                    .where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == examination_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if exam is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_NOT_FOUND",
                    title="Examination Not Found",
                    detail="Examination does not exist.",
                )
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.exam.manage",
                exam=exam,
                db_manager=self._db_manager,
            )
            if exam.status not in ("draft", "scheduled", "active"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="EXAM_COMPONENTS_LOCKED",
                    title="Components Locked",
                    detail="Assessment components cannot be redefined after marks entry begins.",
                )

            total_comp_max = sum((c.max_marks for c in payload.components), Decimal("0"))
            if total_comp_max != exam.max_marks:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="COMPONENT_MAX_MISMATCH",
                    title="Component Total Mismatch",
                    detail=(
                        f"Component max marks ({total_comp_max}) must equal examination "
                        f"max_marks ({exam.max_marks})."
                    ),
                )

            # Check existing components & marks before modifying
            existing = (
                (
                    await db.execute(
                        select(ExaminationAssessmentComponent).where(
                            ExaminationAssessmentComponent.tenant_id == tenant_ctx.tenant_id,
                            ExaminationAssessmentComponent.examination_id == exam.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            existing_by_code = {c.code: c for c in existing}
            incoming_codes = {c.code for c in payload.components}

            # Cannot remove a component if any marks already exist on this exam
            from app.modules.examinations.models import ExaminationMark

            marks_exist = (
                await db.execute(
                    select(ExaminationMark.id)
                    .where(
                        ExaminationMark.tenant_id == tenant_ctx.tenant_id,
                        ExaminationMark.examination_id == exam.id,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if marks_exist is not None:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="EXAM_MARKS_ALREADY_EXIST",
                    title="Marks Already Entered",
                    detail=(
                        "Cannot restructure assessment components after marks have been entered."
                    ),
                )

            for code in existing_by_code:
                if code not in incoming_codes:
                    # Note: campusos_app has no DELETE privilege, so disallow dropping existing
                    # component codes once created unless updating in place.
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="COMPONENT_CODE_RETAINED",
                        title="Existing Component Retained",
                        detail=(
                            f"Existing component '{code}' cannot be removed once created; "
                            "update existing codes or specify all components at exam creation."
                        ),
                    )

            for comp in payload.components:
                if comp.code in existing_by_code:
                    row = existing_by_code[comp.code]
                    row.name = comp.name
                    row.component_type = comp.component_type
                    row.max_marks = comp.max_marks
                    row.passing_marks = comp.passing_marks
                    row.display_order = comp.display_order
                    row.is_required = comp.is_required
                    row.updated_by_user_id = identity.user_id
                else:
                    db.add(
                        ExaminationAssessmentComponent(
                            tenant_id=tenant_ctx.tenant_id,
                            examination_id=exam.id,
                            code=comp.code,
                            name=comp.name,
                            component_type=comp.component_type,
                            max_marks=comp.max_marks,
                            passing_marks=comp.passing_marks,
                            display_order=comp.display_order,
                            is_required=comp.is_required,
                            created_by_user_id=identity.user_id,
                            updated_by_user_id=identity.user_id,
                        )
                    )

            add_exam_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="exam_components_updated",
                cycle_id=exam.cycle_id,
                examination_id=exam.id,
                new_value={"codes": [c.code for c in payload.components]},
            )
            try:
                await db.flush()
            except DBAPIError as exc:
                raise_exam_conflict(exc, fallback_detail="Could not update assessment components.")
            await db.refresh(exam)
            return await self._build_examination_item(db, exam, tenant_id=tenant_ctx.tenant_id)

    async def transition_examination(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        examination_id: UUID,
        payload: ExaminationTransitionRequest,
    ) -> ExaminationItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            exam = (
                await db.execute(
                    select(Examination)
                    .where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == examination_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if exam is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_NOT_FOUND",
                    title="Examination Not Found",
                    detail="Examination does not exist.",
                )

            required_perm = "exams.exam.manage"
            if payload.target_status == "verified":
                required_perm = "exams.marks.verify"
            elif payload.target_status == "approved":
                required_perm = "exams.results.approve"
            elif payload.target_status == "published":
                required_perm = "exams.results.publish"

            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission=required_perm,
                exam=exam,
                db_manager=self._db_manager,
            )

            if payload.target_status == "verified":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="EXAM_VERIFICATION_WORKFLOW_REQUIRED",
                    title="Marks Verification Workflow Required",
                    detail=(
                        "Examination cannot transition to 'verified' via generic lifecycle "
                        "transition; use the authoritative marks verification endpoint."
                    ),
                )
            if payload.target_status == "approved":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="EXAM_APPROVAL_WORKFLOW_REQUIRED",
                    title="Result Approval Workflow Required",
                    detail=(
                        "Examination cannot transition to 'approved' via generic lifecycle "
                        "transition; use the authoritative result approval workflow."
                    ),
                )
            if payload.target_status == "published":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="EXAM_PUBLICATION_WORKFLOW_REQUIRED",
                    title="Result Publication Workflow Required",
                    detail=(
                        "Examination cannot transition to 'published' via generic lifecycle "
                        "transition; use the authoritative result publication endpoint."
                    ),
                )

            if exam.status == "verified" and payload.target_status == "marks_entry":
                decided_result_exists = (
                    await db.execute(
                        select(ExaminationResult.id)
                        .where(
                            ExaminationResult.tenant_id == tenant_ctx.tenant_id,
                            ExaminationResult.examination_id == exam.id,
                            (ExaminationResult.approval_status.in_(("approved", "withheld")))
                            | ExaminationResult.is_published.is_(True),
                        )
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if decided_result_exists is not None:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="INVALID_EXAM_TRANSITION",
                        title="Invalid Examination Lifecycle Transition",
                        detail=(
                            "Cannot reopen marks entry after candidate results have been "
                            "approved, withheld, or published."
                        ),
                    )

            allowed = _ALLOWED_EXAM_TRANSITIONS.get(exam.status, set())
            if payload.target_status not in allowed:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="INVALID_EXAM_TRANSITION",
                    title="Invalid Examination Lifecycle Transition",
                    detail=(
                        f"Examination cannot transition from '{exam.status}' to "
                        f"'{payload.target_status}'."
                    ),
                )

            prev_status = exam.status
            exam.status = payload.target_status
            exam.updated_by_user_id = identity.user_id
            add_exam_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="exam_transitioned",
                cycle_id=exam.cycle_id,
                examination_id=exam.id,
                previous_value={"status": prev_status},
                new_value={"status": exam.status},
                reason=payload.notes,
            )
            await db.flush()
            await db.refresh(exam)
            return await self._build_examination_item(db, exam, tenant_id=tenant_ctx.tenant_id)

    # -----------------------------------------------------------------------
    # Scheduling, Rooms, Invigilators & Conflict Detection
    # -----------------------------------------------------------------------

    async def list_sessions(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        examination_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[ExamSessionItem], int]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            filters = [ExaminationSession.tenant_id == tenant_ctx.tenant_id]
            if examination_id is not None:
                exam = (
                    await db.execute(
                        select(Examination).where(
                            Examination.tenant_id == tenant_ctx.tenant_id,
                            Examination.id == examination_id,
                        )
                    )
                ).scalar_one_or_none()
                if exam is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="EXAM_NOT_FOUND",
                        title="Examination Not Found",
                        detail="Examination does not exist in this institution.",
                    )
                await assert_exam_access(
                    db,
                    identity=identity,
                    tenant_id=tenant_ctx.tenant_id,
                    permission="exams.exam.view",
                    exam=exam,
                    db_manager=self._db_manager,
                )
                filters.append(ExaminationSession.examination_id == examination_id)

            scope_clause = exam_assignment_filter_clause(identity, "exams.exam.view")
            if scope_clause is not None:
                filters.append(scope_clause)

            base_q = (
                select(ExaminationSession)
                .join(
                    Examination,
                    and_(
                        Examination.tenant_id == ExaminationSession.tenant_id,
                        Examination.id == ExaminationSession.examination_id,
                    ),
                )
                .join(
                    CourseSection,
                    and_(
                        CourseSection.tenant_id == Examination.tenant_id,
                        CourseSection.id == Examination.course_section_id,
                    ),
                )
                .where(*filters)
            )
            total = (
                await db.execute(select(func.count()).select_from(base_q.subquery()))
            ).scalar_one()
            rows = (
                (
                    await db.execute(
                        base_q.order_by(
                            ExaminationSession.session_date.asc(),
                            ExaminationSession.start_time.asc(),
                        )
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = [
                await self._build_session_item(db, sess, tenant_id=tenant_ctx.tenant_id)
                for sess in rows
            ]
            return items, int(total)

    async def create_session(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        examination_id: UUID,
        payload: ExamSessionCreateRequest,
    ) -> ExamSessionItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            exam_meta = (
                await db.execute(
                    select(Examination).where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == examination_id,
                    )
                )
            ).scalar_one_or_none()
            if exam_meta is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_NOT_FOUND",
                    title="Examination Not Found",
                    detail="Examination does not exist.",
                )
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.schedule.manage",
                exam=exam_meta,
                db_manager=self._db_manager,
            )

            section_student_ids = await self._get_section_student_ids(
                db,
                tenant_id=tenant_ctx.tenant_id,
                course_section_id=exam_meta.course_section_id,
            )
            try:
                # Acquire shared-resource advisory locks BEFORE row locking & conflict reads so
                # concurrent cross-exam writes serialize cleanly in READ COMMITTED.
                await self._acquire_scheduling_locks(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    exam_id=exam_meta.id,
                    room_ids=[payload.room_id],
                    invigilator_user_ids=[payload.invigilator_user_id],
                    student_ids=section_student_ids,
                )

                exam = (
                    await db.execute(
                        select(Examination)
                        .where(
                            Examination.tenant_id == tenant_ctx.tenant_id,
                            Examination.id == examination_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one()
                if exam.status in ("approved", "published", "archived"):
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="EXAM_LOCKED",
                        title="Examination Locked",
                        detail=(
                            "Cannot schedule sessions for an approved, published, or archived exam."
                        ),
                    )

                cycle = (
                    await db.execute(
                        select(ExaminationCycle).where(
                            ExaminationCycle.tenant_id == tenant_ctx.tenant_id,
                            ExaminationCycle.id == exam.cycle_id,
                        )
                    )
                ).scalar_one()
                room = await validate_academic_room_operational_and_lock(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    academic_room_id=payload.room_id,
                    start_date=payload.session_date,
                    end_date=payload.session_date,
                    tz_name=payload.timezone,
                    start_time=payload.start_time,
                    end_time=payload.end_time,
                    lock_academic_exclusive=True,
                    not_found_code="ACADEMIC_ROOM_NOT_FOUND",
                )

                if payload.invigilator_user_id is not None:
                    await validate_eligible_faculty_user(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        faculty_user_id=payload.invigilator_user_id,
                    )

                conflicts = await self._detect_session_conflicts(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    exam=exam,
                    cycle=cycle,
                    room=room,
                    session_date=payload.session_date,
                    start_t=payload.start_time,
                    end_t=payload.end_time,
                    tz_name=payload.timezone,
                    allocated_capacity=payload.allocated_capacity,
                    invigilator_user_id=payload.invigilator_user_id,
                )
                blocking = [c for c in conflicts if c.severity == "blocking"]
                if blocking:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="EXAM_SCHEDULING_CONFLICT",
                        title="Examination Scheduling Conflict",
                        detail=" ".join(c.message for c in blocking[:3]),
                    )

                sess = ExaminationSession(
                    tenant_id=tenant_ctx.tenant_id,
                    examination_id=exam.id,
                    room_id=room.id,
                    invigilator_user_id=payload.invigilator_user_id,
                    session_date=payload.session_date,
                    start_time=payload.start_time,
                    end_time=payload.end_time,
                    timezone=payload.timezone,
                    allocated_capacity=payload.allocated_capacity,
                    status="scheduled",
                    notes=payload.notes,
                    created_by_user_id=identity.user_id,
                    updated_by_user_id=identity.user_id,
                )
                db.add(sess)
                await db.flush()
                if exam.status == "draft":
                    exam.status = "scheduled"
                    exam.updated_by_user_id = identity.user_id
                add_exam_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    action="exam_session_scheduled",
                    cycle_id=exam.cycle_id,
                    examination_id=exam.id,
                    examination_session_id=sess.id,
                    new_value={
                        "room_code": room.room_code,
                        "session_date": sess.session_date.isoformat(),
                        "start_time": sess.start_time.isoformat(),
                        "end_time": sess.end_time.isoformat(),
                        "allocated_capacity": sess.allocated_capacity,
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                raise_exam_conflict(exc, fallback_detail="Could not create examination session.")
            await db.refresh(sess)
            return await self._build_session_item(db, sess, tenant_id=tenant_ctx.tenant_id)

    async def update_session(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        session_id: UUID,
        payload: ExamSessionUpdateRequest,
    ) -> ExamSessionItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            sess_meta = (
                await db.execute(
                    select(ExaminationSession).where(
                        ExaminationSession.tenant_id == tenant_ctx.tenant_id,
                        ExaminationSession.id == session_id,
                    )
                )
            ).scalar_one_or_none()
            if sess_meta is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_SESSION_NOT_FOUND",
                    title="Examination Session Not Found",
                    detail="Examination session does not exist.",
                )
            exam_meta = (
                await db.execute(
                    select(Examination).where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == sess_meta.examination_id,
                    )
                )
            ).scalar_one()
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.schedule.manage",
                exam=exam_meta,
                db_manager=self._db_manager,
            )

            target_room_id = payload.room_id or sess_meta.room_id
            target_invig = (
                None
                if payload.clear_invigilator
                else (
                    payload.invigilator_user_id
                    if payload.invigilator_user_id is not None
                    else sess_meta.invigilator_user_id
                )
            )
            section_student_ids = await self._get_section_student_ids(
                db,
                tenant_id=tenant_ctx.tenant_id,
                course_section_id=exam_meta.course_section_id,
            )
            try:
                await self._acquire_scheduling_locks(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    exam_id=exam_meta.id,
                    room_ids=[sess_meta.room_id, target_room_id],
                    invigilator_user_ids=[sess_meta.invigilator_user_id, target_invig],
                    student_ids=section_student_ids,
                )

                sess = (
                    await db.execute(
                        select(ExaminationSession)
                        .where(
                            ExaminationSession.tenant_id == tenant_ctx.tenant_id,
                            ExaminationSession.id == session_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one()
                exam = (
                    await db.execute(
                        select(Examination)
                        .where(
                            Examination.tenant_id == tenant_ctx.tenant_id,
                            Examination.id == sess.examination_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one()
                if exam.status in ("approved", "published", "archived"):
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="EXAM_LOCKED",
                        title="Examination Locked",
                        detail=(
                            "Cannot update sessions of an approved, published, or archived exam."
                        ),
                    )

                new_room_id = payload.room_id or sess.room_id
                new_date = payload.session_date or sess.session_date
                new_start = payload.start_time or sess.start_time
                new_end = payload.end_time or sess.end_time
                new_tz = payload.timezone or sess.timezone
                new_cap = (
                    payload.allocated_capacity
                    if payload.allocated_capacity is not None
                    else sess.allocated_capacity
                )
                new_invig = (
                    None
                    if payload.clear_invigilator
                    else (
                        payload.invigilator_user_id
                        if payload.invigilator_user_id is not None
                        else sess.invigilator_user_id
                    )
                )
                new_status = payload.status or sess.status
                if new_start >= new_end:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        code="INVALID_TIME_RANGE",
                        title="Invalid Session Time Range",
                        detail="start_time must be earlier than end_time.",
                    )

                if new_status != "cancelled":
                    room = await validate_academic_room_operational_and_lock(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        academic_room_id=new_room_id,
                        start_date=new_date,
                        end_date=new_date,
                        tz_name=new_tz,
                        start_time=new_start,
                        end_time=new_end,
                        lock_academic_exclusive=True,
                        not_found_code="ACADEMIC_ROOM_NOT_FOUND",
                    )
                else:
                    room = (
                        await db.execute(
                            select(AcademicRoom)
                            .where(
                                AcademicRoom.tenant_id == tenant_ctx.tenant_id,
                                AcademicRoom.id == new_room_id,
                            )
                            .with_for_update()
                        )
                    ).scalar_one_or_none()
                    if room is None:
                        raise CampusOSError(
                            status_code=status.HTTP_404_NOT_FOUND,
                            code="ACADEMIC_ROOM_NOT_FOUND",
                            title="Room Not Found",
                            detail="Academic room does not exist.",
                        )
                if (
                    new_status != "cancelled"
                    and new_invig is not None
                    and new_invig != sess.invigilator_user_id
                ):
                    await validate_eligible_faculty_user(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        faculty_user_id=new_invig,
                    )

                if new_status != "cancelled":
                    cycle = (
                        await db.execute(
                            select(ExaminationCycle).where(
                                ExaminationCycle.tenant_id == tenant_ctx.tenant_id,
                                ExaminationCycle.id == exam.cycle_id,
                            )
                        )
                    ).scalar_one()
                    conflicts = await self._detect_session_conflicts(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        exam=exam,
                        cycle=cycle,
                        room=room,
                        session_date=new_date,
                        start_t=new_start,
                        end_t=new_end,
                        tz_name=new_tz,
                        allocated_capacity=new_cap,
                        invigilator_user_id=new_invig,
                        exclude_session_id=sess.id,
                    )
                    blocking = [c for c in conflicts if c.severity == "blocking"]
                    if blocking:
                        raise CampusOSError(
                            status_code=status.HTTP_409_CONFLICT,
                            code="EXAM_SCHEDULING_CONFLICT",
                            title="Examination Scheduling Conflict",
                            detail=" ".join(c.message for c in blocking[:3]),
                        )

                assigned_count = (
                    await db.execute(
                        select(func.count(ExaminationSeating.id)).where(
                            ExaminationSeating.tenant_id == tenant_ctx.tenant_id,
                            ExaminationSeating.examination_session_id == sess.id,
                            ExaminationSeating.status == "assigned",
                        )
                    )
                ).scalar_one()
                if new_cap < int(assigned_count):
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="EXAM_SESSION_CAPACITY_EXCEEDED",
                        title="Capacity Below Assigned Seats",
                        detail=(
                            f"Cannot reduce allocated capacity ({new_cap}) below already assigned "
                            f"seats ({assigned_count})."
                        ),
                    )

                sess.room_id = new_room_id
                sess.session_date = new_date
                sess.start_time = new_start
                sess.end_time = new_end
                sess.timezone = new_tz
                sess.allocated_capacity = new_cap
                sess.invigilator_user_id = new_invig
                sess.status = new_status
                if payload.notes is not None:
                    sess.notes = payload.notes
                sess.updated_by_user_id = identity.user_id

                add_exam_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    action="exam_session_updated",
                    cycle_id=exam.cycle_id,
                    examination_id=exam.id,
                    examination_session_id=sess.id,
                    new_value={
                        "status": sess.status,
                        "allocated_capacity": sess.allocated_capacity,
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                raise_exam_conflict(exc, fallback_detail="Could not update examination session.")
            await db.refresh(sess)
            return await self._build_session_item(db, sess, tenant_id=tenant_ctx.tenant_id)

    async def check_examination_conflicts(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        examination_id: UUID,
    ) -> ExamConflictCheckResponse:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            exam = (
                await db.execute(
                    select(Examination).where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == examination_id,
                    )
                )
            ).scalar_one_or_none()
            if exam is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_NOT_FOUND",
                    title="Examination Not Found",
                    detail="Examination does not exist.",
                )
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.exam.view",
                exam=exam,
                db_manager=self._db_manager,
            )
            cycle = (
                await db.execute(
                    select(ExaminationCycle).where(
                        ExaminationCycle.tenant_id == tenant_ctx.tenant_id,
                        ExaminationCycle.id == exam.cycle_id,
                    )
                )
            ).scalar_one()
            sessions = (
                (
                    await db.execute(
                        select(ExaminationSession).where(
                            ExaminationSession.tenant_id == tenant_ctx.tenant_id,
                            ExaminationSession.examination_id == exam.id,
                            ExaminationSession.status != "cancelled",
                        )
                    )
                )
                .scalars()
                .all()
            )
            all_conflicts: list[ExamConflictItem] = []
            for sess in sessions:
                room = (
                    await db.execute(
                        select(AcademicRoom).where(
                            AcademicRoom.tenant_id == tenant_ctx.tenant_id,
                            AcademicRoom.id == sess.room_id,
                        )
                    )
                ).scalar_one()
                all_conflicts.extend(
                    await self._detect_session_conflicts(
                        db,
                        tenant_id=tenant_ctx.tenant_id,
                        exam=exam,
                        cycle=cycle,
                        room=room,
                        session_date=sess.session_date,
                        start_t=sess.start_time,
                        end_t=sess.end_time,
                        tz_name=sess.timezone,
                        allocated_capacity=sess.allocated_capacity,
                        invigilator_user_id=sess.invigilator_user_id,
                        exclude_session_id=sess.id,
                    )
                )
            return ExamConflictCheckResponse(
                examination_id=exam.id,
                has_blocking_conflicts=any(c.severity == "blocking" for c in all_conflicts),
                conflicts=all_conflicts,
            )

    # -----------------------------------------------------------------------
    # Candidate Eligibility & Attendance Privacy Boundary
    # -----------------------------------------------------------------------

    async def _compute_section_attendance_snapshots(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        course_section_id: UUID,
        student_ids: list[UUID],
    ) -> dict[UUID, tuple[int, int, Decimal | None]]:
        if not student_ids:
            return {}
        rows = (
            await db.execute(
                select(
                    AttendanceRecord.student_id,
                    func.count(AttendanceRecord.id),
                    func.coalesce(
                        func.sum(
                            case(
                                (AttendanceRecord.status.in_(["present", "late", "excused"]), 1),
                                else_=0,
                            )
                        ),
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
                .where(
                    AttendanceRecord.tenant_id == tenant_id,
                    AttendanceSession.course_section_id == course_section_id,
                    AttendanceSession.status.in_(["submitted", "locked"]),
                    AttendanceRecord.student_id.in_(student_ids),
                )
                .group_by(AttendanceRecord.student_id)
            )
        ).all()
        result: dict[UUID, tuple[int, int, Decimal | None]] = {}
        for stu_id, marked, attended in rows:
            marked_i = int(marked)
            attended_i = int(attended)
            rate = Decimal(str(round((attended_i / marked_i) * 100.0, 2))) if marked_i > 0 else None
            result[stu_id] = (marked_i, attended_i, rate)
        return result

    async def _hydrate_candidate_item(
        self,
        db: AsyncSession,
        cand: ExaminationCandidate,
        *,
        tenant_id: UUID,
        attendance_visible: bool,
        live_attendance: tuple[int, int, Decimal | None] | None,
    ) -> ExaminationCandidateItem:
        stu_row = (
            await db.execute(
                select(
                    Student.student_number,
                    func.coalesce(Student.preferred_name, Applicant.full_name),
                    CourseRegistration.status,
                )
                .join(
                    Applicant,
                    and_(
                        Applicant.tenant_id == Student.tenant_id,
                        Applicant.id == Student.applicant_id,
                    ),
                )
                .join(
                    CourseRegistration,
                    and_(
                        CourseRegistration.tenant_id == tenant_id,
                        CourseRegistration.id == cand.course_registration_id,
                    ),
                )
                .where(Student.tenant_id == tenant_id, Student.id == cand.student_id)
            )
        ).one()
        seat_row = (
            await db.execute(
                select(
                    ExaminationSeating.seat_code,
                    AcademicRoom.room_code,
                    ExaminationSeating.examination_session_id,
                )
                .join(
                    AcademicRoom,
                    and_(
                        AcademicRoom.tenant_id == ExaminationSeating.tenant_id,
                        AcademicRoom.id == ExaminationSeating.room_id,
                    ),
                )
                .where(
                    ExaminationSeating.tenant_id == tenant_id,
                    ExaminationSeating.candidate_id == cand.id,
                    ExaminationSeating.status == "assigned",
                )
                .limit(1)
            )
        ).first()

        att_info: CandidateAttendanceInfo | None = None
        if attendance_visible:
            if live_attendance is not None:
                marked_s, att_s, rate_s = live_attendance
            elif cand.attendance_marked_sessions_snapshot is not None:
                marked_s = cand.attendance_marked_sessions_snapshot
                att_s = cand.attendance_attended_sessions_snapshot or 0
                rate_s = cand.attendance_rate_snapshot
            else:
                marked_s, att_s, rate_s = 0, 0, None
            att_info = CandidateAttendanceInfo(
                informational_only=True,
                marked_sessions=marked_s,
                attended_sessions=att_s,
                attendance_rate=rate_s,
            )

        return ExaminationCandidateItem(
            id=cand.id,
            tenant_id=cand.tenant_id,
            examination_id=cand.examination_id,
            course_section_id=cand.course_section_id,
            student_id=cand.student_id,
            student_number=stu_row[0],
            student_full_name=stu_row[1],
            course_registration_id=cand.course_registration_id,
            registration_status=stu_row[2],
            examination_session_id=seat_row[2] if seat_row else None,
            seat_code=seat_row[0] if seat_row else None,
            room_code=seat_row[1] if seat_row else None,
            hall_ticket_number=cand.hall_ticket_number,
            eligibility_status=cand.eligibility_status,  # type: ignore[arg-type]
            eligibility_reason=cand.eligibility_reason,
            eligibility_decided_at=cand.eligibility_decided_at,
            eligibility_decided_by_user_id=cand.eligibility_decided_by_user_id,
            enrollment_status=cand.enrollment_status,  # type: ignore[arg-type]
            attendance_visible=attendance_visible,
            attendance_info=att_info,
            created_at=cand.created_at,
            updated_at=cand.updated_at,
        )

    async def evaluate_candidates(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        examination_id: UUID,
        payload: CandidateEvaluateRequest,
    ) -> list[ExaminationCandidateItem]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            exam = (
                await db.execute(
                    select(Examination)
                    .where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == examination_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if exam is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_NOT_FOUND",
                    title="Examination Not Found",
                    detail="Examination does not exist.",
                )
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.eligibility.evaluate",
                exam=exam,
                db_manager=self._db_manager,
            )

            cycle = (
                await db.execute(
                    select(ExaminationCycle).where(
                        ExaminationCycle.tenant_id == tenant_ctx.tenant_id,
                        ExaminationCycle.id == exam.cycle_id,
                    )
                )
            ).scalar_one()
            if cycle.eligibility_open_date is not None and cycle.eligibility_close_date is not None:
                today = datetime.now(UTC).date()
                if not (cycle.eligibility_open_date <= today <= cycle.eligibility_close_date):
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="EXAM_ELIGIBILITY_WINDOW_CLOSED",
                        title="Eligibility Evaluation Window Closed",
                        detail=(
                            f"Candidate eligibility evaluation is allowed only between "
                            f"{cycle.eligibility_open_date.isoformat()} and "
                            f"{cycle.eligibility_close_date.isoformat()}."
                        ),
                    )

            reg_filters = [
                CourseRegistration.tenant_id == tenant_ctx.tenant_id,
                CourseRegistration.section_id == exam.course_section_id,
                CourseRegistration.status == "registered",
            ]
            if payload.student_ids:
                reg_filters.append(CourseRegistration.student_id.in_(payload.student_ids))
            regs = (
                await db.execute(
                    select(CourseRegistration, Student)
                    .join(
                        Student,
                        and_(
                            Student.tenant_id == CourseRegistration.tenant_id,
                            Student.id == CourseRegistration.student_id,
                        ),
                    )
                    .where(*reg_filters)
                    .order_by(Student.student_number.asc())
                )
            ).all()

            att_visible = can_view_informational_attendance(
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                department_id=exam.department_id,
                course_id=exam.course_id,
            )
            att_map = (
                await self._compute_section_attendance_snapshots(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    course_section_id=exam.course_section_id,
                    student_ids=[stu.id for _, stu in regs],
                )
                if att_visible
                else {}
            )

            existing_cands = {
                c.student_id: c
                for c in (
                    await db.execute(
                        select(ExaminationCandidate)
                        .where(
                            ExaminationCandidate.tenant_id == tenant_ctx.tenant_id,
                            ExaminationCandidate.examination_id == exam.id,
                        )
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            }

            now = datetime.now(UTC)
            touched: list[ExaminationCandidate] = []
            for reg, stu in regs:
                cand = existing_cands.get(stu.id)
                att_snap = att_map.get(stu.id)
                if stu.status != "enrolled":
                    target_status = "ineligible"
                    reason = f"Student academic status is '{stu.status}'."
                    hall_ticket = None
                elif payload.default_eligible_if_registered:
                    target_status = "eligible"
                    reason = (
                        "Confirmed active course section registration and enrolled student status."
                    )
                    hall_ticket = (
                        f"{exam.code}-{stu.student_number}" if payload.assign_hall_tickets else None
                    )
                else:
                    target_status = "pending"
                    reason = "Registered in section; awaiting explicit eligibility decision."
                    hall_ticket = None

                if cand is None:
                    cand = ExaminationCandidate(
                        tenant_id=tenant_ctx.tenant_id,
                        examination_id=exam.id,
                        course_section_id=exam.course_section_id,
                        student_id=stu.id,
                        course_registration_id=reg.id,
                        eligibility_status=target_status,
                        eligibility_reason=reason,
                        eligibility_decided_at=now if target_status != "pending" else None,
                        eligibility_decided_by_user_id=(
                            identity.user_id if target_status != "pending" else None
                        ),
                        hall_ticket_number=hall_ticket,
                        attendance_marked_sessions_snapshot=att_snap[0] if att_snap else None,
                        attendance_attended_sessions_snapshot=att_snap[1] if att_snap else None,
                        attendance_rate_snapshot=att_snap[2] if att_snap else None,
                        enrollment_status="enrolled",
                        created_by_user_id=identity.user_id,
                        updated_by_user_id=identity.user_id,
                    )
                    db.add(cand)
                else:
                    if cand.eligibility_status == "pending" or stu.status != "enrolled":
                        cand.eligibility_status = target_status
                        cand.eligibility_reason = reason
                        cand.eligibility_decided_at = now if target_status != "pending" else None
                        cand.eligibility_decided_by_user_id = (
                            identity.user_id if target_status != "pending" else None
                        )
                    if (
                        cand.eligibility_status in ("eligible", "exempted")
                        and payload.assign_hall_tickets
                        and cand.hall_ticket_number is None
                    ):
                        cand.hall_ticket_number = f"{exam.code}-{stu.student_number}"
                    if att_snap is not None:
                        cand.attendance_marked_sessions_snapshot = att_snap[0]
                        cand.attendance_attended_sessions_snapshot = att_snap[1]
                        cand.attendance_rate_snapshot = att_snap[2]
                    cand.updated_by_user_id = identity.user_id
                touched.append(cand)

            await db.flush()
            add_exam_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="candidates_evaluated",
                cycle_id=exam.cycle_id,
                examination_id=exam.id,
                new_value={"evaluated_count": len(touched)},
            )
            try:
                await db.flush()
            except DBAPIError as exc:
                raise_exam_conflict(exc, fallback_detail="Could not evaluate candidates.")

            return [
                await self._hydrate_candidate_item(
                    db,
                    cand,
                    tenant_id=tenant_ctx.tenant_id,
                    attendance_visible=att_visible,
                    live_attendance=att_map.get(cand.student_id),
                )
                for cand in touched
            ]

    async def list_candidates(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        examination_id: UUID,
        eligibility_status: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[ExaminationCandidateItem], int]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            exam = (
                await db.execute(
                    select(Examination).where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == examination_id,
                    )
                )
            ).scalar_one_or_none()
            if exam is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_NOT_FOUND",
                    title="Examination Not Found",
                    detail="Examination does not exist.",
                )
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.candidate.view",
                exam=exam,
                db_manager=self._db_manager,
            )

            filters = [
                ExaminationCandidate.tenant_id == tenant_ctx.tenant_id,
                ExaminationCandidate.examination_id == exam.id,
            ]
            if eligibility_status is not None:
                filters.append(ExaminationCandidate.eligibility_status == eligibility_status)

            total = (
                await db.execute(select(func.count(ExaminationCandidate.id)).where(*filters))
            ).scalar_one()
            rows = (
                (
                    await db.execute(
                        select(ExaminationCandidate)
                        .join(
                            Student,
                            and_(
                                Student.tenant_id == ExaminationCandidate.tenant_id,
                                Student.id == ExaminationCandidate.student_id,
                            ),
                        )
                        .where(*filters)
                        .order_by(Student.student_number.asc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )

            att_visible = can_view_informational_attendance(
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                department_id=exam.department_id,
                course_id=exam.course_id,
            )
            att_map = (
                await self._compute_section_attendance_snapshots(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    course_section_id=exam.course_section_id,
                    student_ids=[c.student_id for c in rows],
                )
                if att_visible
                else {}
            )
            items = [
                await self._hydrate_candidate_item(
                    db,
                    cand,
                    tenant_id=tenant_ctx.tenant_id,
                    attendance_visible=att_visible,
                    live_attendance=att_map.get(cand.student_id),
                )
                for cand in rows
            ]
            return items, int(total)

    async def decide_candidate_eligibility(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        candidate_id: UUID,
        payload: CandidateEligibilityDecisionRequest,
    ) -> ExaminationCandidateItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            cand = (
                await db.execute(
                    select(ExaminationCandidate)
                    .where(
                        ExaminationCandidate.tenant_id == tenant_ctx.tenant_id,
                        ExaminationCandidate.id == candidate_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if cand is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_CANDIDATE_NOT_FOUND",
                    title="Candidate Not Found",
                    detail="Examination candidate does not exist.",
                )
            exam = (
                await db.execute(
                    select(Examination).where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == cand.examination_id,
                    )
                )
            ).scalar_one()
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.eligibility.evaluate",
                exam=exam,
                db_manager=self._db_manager,
            )

            stu = (
                await db.execute(
                    select(Student).where(
                        Student.tenant_id == tenant_ctx.tenant_id,
                        Student.id == cand.student_id,
                    )
                )
            ).scalar_one()
            if stu.status != "enrolled" and payload.eligibility_status in ("eligible", "exempted"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="STUDENT_NOT_ENROLLED",
                    title="Student Status Ineligible",
                    detail=f"Cannot mark student '{stu.status}' as eligible for examination.",
                )

            prev_status = cand.eligibility_status
            cand.eligibility_status = payload.eligibility_status
            cand.eligibility_reason = payload.reason
            cand.eligibility_decided_at = datetime.now(UTC)
            cand.eligibility_decided_by_user_id = identity.user_id
            cand.updated_by_user_id = identity.user_id

            if payload.eligibility_status in ("eligible", "exempted"):
                if payload.assign_hall_ticket and cand.hall_ticket_number is None:
                    cand.hall_ticket_number = f"{exam.code}-{stu.student_number}"
            else:
                cand.hall_ticket_number = None

            add_exam_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="candidate_eligibility_decided",
                cycle_id=exam.cycle_id,
                examination_id=exam.id,
                candidate_id=cand.id,
                student_id=cand.student_id,
                previous_value={"eligibility_status": prev_status},
                new_value={"eligibility_status": cand.eligibility_status},
                reason=payload.reason,
            )
            await db.flush()
            await db.refresh(cand)

            att_visible = can_view_informational_attendance(
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                department_id=exam.department_id,
                course_id=exam.course_id,
            )
            att_map = (
                await self._compute_section_attendance_snapshots(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    course_section_id=exam.course_section_id,
                    student_ids=[cand.student_id],
                )
                if att_visible
                else {}
            )
            return await self._hydrate_candidate_item(
                db,
                cand,
                tenant_id=tenant_ctx.tenant_id,
                attendance_visible=att_visible,
                live_attendance=att_map.get(cand.student_id),
            )

    # -----------------------------------------------------------------------
    # Room Seating Assignment & Capacity Enforcement
    # -----------------------------------------------------------------------

    async def list_session_seating(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        session_id: UUID,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[list[ExaminationSeatingItem], int]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            sess = (
                await db.execute(
                    select(ExaminationSession).where(
                        ExaminationSession.tenant_id == tenant_ctx.tenant_id,
                        ExaminationSession.id == session_id,
                    )
                )
            ).scalar_one_or_none()
            if sess is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_SESSION_NOT_FOUND",
                    title="Examination Session Not Found",
                    detail="Examination session does not exist.",
                )
            exam = (
                await db.execute(
                    select(Examination).where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == sess.examination_id,
                    )
                )
            ).scalar_one()
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.candidate.view",
                exam=exam,
                db_manager=self._db_manager,
            )

            filters = [
                ExaminationSeating.tenant_id == tenant_ctx.tenant_id,
                ExaminationSeating.examination_session_id == sess.id,
            ]
            total = (
                await db.execute(select(func.count(ExaminationSeating.id)).where(*filters))
            ).scalar_one()
            rows = (
                await db.execute(
                    select(
                        ExaminationSeating,
                        ExaminationCandidate.hall_ticket_number,
                        Student.id,
                        Student.student_number,
                        func.coalesce(Student.preferred_name, Applicant.full_name),
                        AcademicRoom.room_code,
                        AcademicRoom.room_name,
                    )
                    .join(
                        ExaminationCandidate,
                        and_(
                            ExaminationCandidate.tenant_id == ExaminationSeating.tenant_id,
                            ExaminationCandidate.id == ExaminationSeating.candidate_id,
                        ),
                    )
                    .join(
                        Student,
                        and_(
                            Student.tenant_id == ExaminationCandidate.tenant_id,
                            Student.id == ExaminationCandidate.student_id,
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
                        AcademicRoom,
                        and_(
                            AcademicRoom.tenant_id == ExaminationSeating.tenant_id,
                            AcademicRoom.id == ExaminationSeating.room_id,
                        ),
                    )
                    .where(*filters)
                    .order_by(ExaminationSeating.seat_code.asc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
            items = [
                ExaminationSeatingItem(
                    id=seat.id,
                    examination_id=seat.examination_id,
                    examination_session_id=seat.examination_session_id,
                    candidate_id=seat.candidate_id,
                    student_id=stu_id,
                    student_number=stu_num,
                    student_full_name=stu_name,
                    hall_ticket_number=ticket,
                    room_id=seat.room_id,
                    room_code=room_code,
                    room_name=room_name,
                    seat_code=seat.seat_code,
                    status=seat.status,  # type: ignore[arg-type]
                    notes=seat.notes,
                    assigned_at=seat.assigned_at,
                    assigned_by_user_id=seat.assigned_by_user_id,
                )
                for seat, ticket, stu_id, stu_num, stu_name, room_code, room_name in rows
            ]
            return items, int(total)

    async def assign_session_seating(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        session_id: UUID,
        payload: SessionSeatingAssignRequest,
    ) -> list[ExaminationSeatingItem]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            sess = (
                await db.execute(
                    select(ExaminationSession)
                    .where(
                        ExaminationSession.tenant_id == tenant_ctx.tenant_id,
                        ExaminationSession.id == session_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if sess is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_SESSION_NOT_FOUND",
                    title="Examination Session Not Found",
                    detail="Examination session does not exist.",
                )
            if sess.status == "cancelled":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="EXAM_SESSION_CANCELLED",
                    title="Session Cancelled",
                    detail="Cannot assign seating to a cancelled examination session.",
                )
            exam = (
                await db.execute(
                    select(Examination).where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == sess.examination_id,
                    )
                )
            ).scalar_one()
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.seating.manage",
                exam=exam,
                db_manager=self._db_manager,
            )

            current_assigned = (
                await db.execute(
                    select(func.count(ExaminationSeating.id)).where(
                        ExaminationSeating.tenant_id == tenant_ctx.tenant_id,
                        ExaminationSeating.examination_session_id == sess.id,
                        ExaminationSeating.status == "assigned",
                    )
                )
            ).scalar_one()
            if int(current_assigned) + len(payload.assignments) > sess.allocated_capacity:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="EXAM_SESSION_CAPACITY_EXCEEDED",
                    title="Session Capacity Exceeded",
                    detail=(
                        f"Assigning {len(payload.assignments)} additional seats would exceed "
                        f"session allocated capacity ({sess.allocated_capacity})."
                    ),
                )

            cand_ids = [a.candidate_id for a in payload.assignments]
            if len(set(cand_ids)) != len(cand_ids):
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="EXAM_DUPLICATE_CANDIDATE_IN_REQUEST",
                    title="Duplicate Candidate in Request",
                    detail="Each candidate may only be assigned once per seating request.",
                )
            cands = (
                (
                    await db.execute(
                        select(ExaminationCandidate)
                        .where(
                            ExaminationCandidate.tenant_id == tenant_ctx.tenant_id,
                            ExaminationCandidate.examination_id == exam.id,
                            ExaminationCandidate.id.in_(cand_ids),
                        )
                        .order_by(ExaminationCandidate.id.asc())
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            )
            cand_by_id = {c.id: c for c in cands}
            if len(cand_by_id) != len(cand_ids):
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_CANDIDATE_NOT_FOUND",
                    title="Candidate Not Found",
                    detail="One or more candidate IDs do not belong to this examination.",
                )

            now = datetime.now(UTC)
            for item in payload.assignments:
                cand = cand_by_id[item.candidate_id]
                if (
                    cand.eligibility_status not in ("eligible", "exempted")
                    or cand.enrollment_status != "enrolled"
                ):
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        code="EXAM_CANDIDATE_NOT_ELIGIBLE",
                        title="Candidate Not Eligible for Seating",
                        detail=(
                            f"Candidate '{cand.id}' has eligibility_status="
                            f"'{cand.eligibility_status}' and cannot be seated."
                        ),
                    )
                existing_seat = (
                    await db.execute(
                        select(ExaminationSeating.id).where(
                            ExaminationSeating.tenant_id == tenant_ctx.tenant_id,
                            ExaminationSeating.examination_id == exam.id,
                            ExaminationSeating.candidate_id == cand.id,
                            ExaminationSeating.status == "assigned",
                        )
                    )
                ).scalar_one_or_none()
                if existing_seat is not None:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="EXAM_CANDIDATE_ALREADY_SEATED",
                        title="Candidate Already Seated",
                        detail=(
                            "Candidate already has an active seat assignment in this examination; "
                            "cancel it before reassigning."
                        ),
                    )

                cand.updated_by_user_id = identity.user_id

            try:
                await db.flush()
                for item in payload.assignments:
                    db.add(
                        ExaminationSeating(
                            tenant_id=tenant_ctx.tenant_id,
                            examination_id=exam.id,
                            examination_session_id=sess.id,
                            candidate_id=item.candidate_id,
                            room_id=sess.room_id,
                            seat_code=item.seat_code,
                            status="assigned",
                            notes=item.notes,
                            assigned_at=now,
                            assigned_by_user_id=identity.user_id,
                            created_by_user_id=identity.user_id,
                            updated_by_user_id=identity.user_id,
                        )
                    )
                add_exam_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    action="seating_assigned",
                    cycle_id=exam.cycle_id,
                    examination_id=exam.id,
                    examination_session_id=sess.id,
                    new_value={
                        "assigned_count": len(payload.assignments),
                        "seats": [a.seat_code for a in payload.assignments],
                    },
                )
                await db.flush()
            except DBAPIError as exc:
                raise_exam_conflict(exc, fallback_detail="Could not assign examination seating.")

        items, _ = await self.list_session_seating(
            identity=identity, tenant_ctx=tenant_ctx, session_id=session_id, limit=5000
        )
        return items

    async def auto_assign_session_seating(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        session_id: UUID,
        payload: SessionSeatingAutoAssignRequest,
    ) -> list[ExaminationSeatingItem]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            sess = (
                await db.execute(
                    select(ExaminationSession)
                    .where(
                        ExaminationSession.tenant_id == tenant_ctx.tenant_id,
                        ExaminationSession.id == session_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if sess is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_SESSION_NOT_FOUND",
                    title="Examination Session Not Found",
                    detail="Examination session does not exist.",
                )
            exam = (
                await db.execute(
                    select(Examination).where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == sess.examination_id,
                    )
                )
            ).scalar_one()
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.seating.manage",
                exam=exam,
                db_manager=self._db_manager,
            )

            occupied_seats = set(
                (
                    await db.execute(
                        select(ExaminationSeating.seat_code).where(
                            ExaminationSeating.tenant_id == tenant_ctx.tenant_id,
                            ExaminationSeating.examination_session_id == sess.id,
                            ExaminationSeating.status == "assigned",
                        )
                    )
                )
                .scalars()
                .all()
            )
            remaining_capacity = sess.allocated_capacity - len(occupied_seats)
            if remaining_capacity <= 0:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="EXAM_SESSION_CAPACITY_EXCEEDED",
                    title="Session Full",
                    detail="All allocated seats in this examination session are already assigned.",
                )

            seated_cand_ids = select(ExaminationSeating.candidate_id).where(
                ExaminationSeating.tenant_id == tenant_ctx.tenant_id,
                ExaminationSeating.examination_id == exam.id,
                ExaminationSeating.status == "assigned",
            )
            cand_filters = [
                ExaminationCandidate.tenant_id == tenant_ctx.tenant_id,
                ExaminationCandidate.examination_id == exam.id,
                ExaminationCandidate.eligibility_status.in_(["eligible", "exempted"]),
                ExaminationCandidate.enrollment_status == "enrolled",
                ~ExaminationCandidate.id.in_(seated_cand_ids),
            ]
            if payload.candidate_ids:
                cand_filters.append(ExaminationCandidate.id.in_(payload.candidate_ids))

            unseated = (
                (
                    await db.execute(
                        select(ExaminationCandidate)
                        .join(
                            Student,
                            and_(
                                Student.tenant_id == ExaminationCandidate.tenant_id,
                                Student.id == ExaminationCandidate.student_id,
                            ),
                        )
                        .where(*cand_filters)
                        .order_by(Student.student_number.asc())
                        .limit(remaining_capacity)
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            )

            if not unseated:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="NO_UNSEATED_ELIGIBLE_CANDIDATES",
                    title="No Eligible Unseated Candidates",
                    detail="No eligible unseated candidates remain for this examination.",
                )

            seq = 1
            now = datetime.now(UTC)
            generated_codes: list[str] = []
            pairs: list[tuple[ExaminationCandidate, str]] = []
            for cand in unseated:
                while f"{payload.seat_prefix}{seq:03d}" in occupied_seats:
                    seq += 1
                seat_code = f"{payload.seat_prefix}{seq:03d}"
                occupied_seats.add(seat_code)
                seq += 1
                cand.updated_by_user_id = identity.user_id
                pairs.append((cand, seat_code))
                generated_codes.append(seat_code)

            try:
                await db.flush()
                for cand, seat_code in pairs:
                    db.add(
                        ExaminationSeating(
                            tenant_id=tenant_ctx.tenant_id,
                            examination_id=exam.id,
                            examination_session_id=sess.id,
                            candidate_id=cand.id,
                            room_id=sess.room_id,
                            seat_code=seat_code,
                            status="assigned",
                            assigned_at=now,
                            assigned_by_user_id=identity.user_id,
                            created_by_user_id=identity.user_id,
                            updated_by_user_id=identity.user_id,
                        )
                    )
                add_exam_audit_event(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    actor_user_id=identity.user_id,
                    action="seating_auto_assigned",
                    cycle_id=exam.cycle_id,
                    examination_id=exam.id,
                    examination_session_id=sess.id,
                    new_value={"assigned_count": len(pairs), "seats": generated_codes},
                )
                await db.flush()
            except DBAPIError as exc:
                raise_exam_conflict(
                    exc, fallback_detail="Could not auto-assign examination seating."
                )

        items, _ = await self.list_session_seating(
            identity=identity, tenant_ctx=tenant_ctx, session_id=session_id, limit=5000
        )
        return items

    async def cancel_seating_assignment(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        seating_id: UUID,
        payload: SeatCancelRequest,
    ) -> ExaminationSeatingItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            seat = (
                await db.execute(
                    select(ExaminationSeating)
                    .where(
                        ExaminationSeating.tenant_id == tenant_ctx.tenant_id,
                        ExaminationSeating.id == seating_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if seat is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_SEATING_NOT_FOUND",
                    title="Seating Assignment Not Found",
                    detail="Seating assignment does not exist.",
                )
            exam = (
                await db.execute(
                    select(Examination).where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == seat.examination_id,
                    )
                )
            ).scalar_one()
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.seating.manage",
                exam=exam,
                db_manager=self._db_manager,
            )
            if seat.status == "cancelled":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="EXAM_SEATING_ALREADY_CANCELLED",
                    title="Seating Already Cancelled",
                    detail="This seating assignment is already cancelled.",
                )

            cand = (
                await db.execute(
                    select(ExaminationCandidate)
                    .where(
                        ExaminationCandidate.tenant_id == tenant_ctx.tenant_id,
                        ExaminationCandidate.id == seat.candidate_id,
                    )
                    .with_for_update()
                )
            ).scalar_one()

            seat.status = "cancelled"
            seat.notes = payload.reason
            seat.updated_by_user_id = identity.user_id
            # Historical cancelled seating row stays preserved in `examination_seating`;
            # active candidate uniqueness is enforced via `uq_exam_seating_active_exam_cand`
            # (`status = 'assigned'`), freeing the candidate for reassignment to any session
            # within the same examination.

            add_exam_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="seating_cancelled",
                cycle_id=exam.cycle_id,
                examination_id=exam.id,
                examination_session_id=seat.examination_session_id,
                candidate_id=seat.candidate_id,
                student_id=cand.student_id,
                previous_value={"status": "assigned", "seat_code": seat.seat_code},
                new_value={"status": "cancelled"},
                reason=payload.reason,
            )
            await db.flush()
            seat_session_id = seat.examination_session_id
            seat_row_id = seat.id

        items, _ = await self.list_session_seating(
            identity=identity,
            tenant_ctx=tenant_ctx,
            session_id=seat_session_id,
            limit=5000,
        )
        for item in items:
            if item.id == seat_row_id:
                return item
        raise CampusOSError(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            code="SEAT_HYDRATION_FAILED",
            title="Internal Error",
            detail="Updated seating row could not be hydrated.",
        )


def tt_rows_iterable(rows):
    return rows
