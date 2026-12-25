"""Pure and database-backed timetable conflict-detection engine."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone, tzinfo
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.modules.academics.schemas import ScheduleConflictItem

_FALLBACK_FIXED_ZONES: dict[str, tzinfo] = {
    "UTC": UTC,
    "Etc/UTC": UTC,
    "Asia/Kolkata": timezone(timedelta(hours=5, minutes=30), "IST"),
    "Asia/Calcutta": timezone(timedelta(hours=5, minutes=30), "IST"),
    "Asia/Dubai": timezone(timedelta(hours=4), "GST"),
    "Asia/Singapore": timezone(timedelta(hours=8), "SGT"),
    "Asia/Tokyo": timezone(timedelta(hours=9), "JST"),
    "Europe/London": UTC,
}


def resolve_iana_tzinfo(tz_name: str) -> tzinfo:
    """
    Resolve an IANA timezone to a tzinfo object using stdlib zoneinfo with
    portable Windows fixed-offset fallbacks when system tzdata is unavailable.
    """
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError as exc:
        fallback = _FALLBACK_FIXED_ZONES.get(tz_name)
        if fallback is not None:
            return fallback
        raise ValueError(f"Invalid IANA timezone: {tz_name}") from exc


def times_overlap(a_start: time, a_end: time, b_start: time, b_end: time) -> bool:
    """Return True if half-open daily intervals [a_start, a_end) and [b_start, b_end) overlap."""
    return a_start < b_end and b_start < a_end


def dates_overlap(a_start: date, a_end: date, b_start: date, b_end: date) -> bool:
    """Return True if inclusive date windows [a_start, a_end] and [b_start, b_end] intersect."""
    return a_start <= b_end and b_start <= a_end


def sessions_temporally_overlap(
    *,
    day_a: str,
    start_a: time,
    end_a: time,
    eff_start_a: date,
    eff_end_a: date,
    tz_a: str,
    day_b: str,
    start_b: time,
    end_b: time,
    eff_start_b: date,
    eff_end_b: date,
    tz_b: str,
) -> tuple[bool, time, time]:
    """
    Determine whether two weekly recurring sessions overlap on day, date window, and time.

    When both timetables use the same IANA timezone, wall-clock interval comparison is exact.
    When timezones differ, both intervals are converted to UTC on the first shared date
    for accurate cross-campus overlap comparison, returning A's intersecting time bounds.
    """
    if day_a != day_b:
        return False, start_a, end_a
    if not dates_overlap(eff_start_a, eff_end_a, eff_start_b, eff_end_b):
        return False, start_a, end_a

    if tz_a == tz_b:
        if not times_overlap(start_a, end_a, start_b, end_b):
            return False, start_a, end_a
        return True, max(start_a, start_b), min(end_a, end_b)

    ref_date = max(eff_start_a, eff_start_b)
    za = resolve_iana_tzinfo(tz_a)
    zb = resolve_iana_tzinfo(tz_b)
    dt_a_start = datetime.combine(ref_date, start_a, tzinfo=za)
    dt_a_end = datetime.combine(ref_date, end_a, tzinfo=za)
    dt_b_start = datetime.combine(ref_date, start_b, tzinfo=zb)
    dt_b_end = datetime.combine(ref_date, end_b, tzinfo=zb)
    if not (dt_a_start < dt_b_end and dt_b_start < dt_a_end):
        return False, start_a, end_a
    return True, start_a, end_a


@dataclass(frozen=True, slots=True)
class SessionSnapshot:
    session_id: UUID
    timetable_id: UUID
    timetable_timezone: str
    course_offering_id: UUID
    course_code: str
    course_section_id: UUID
    section_code: str
    section_enrollment: int
    section_max_capacity: int
    faculty_user_id: UUID | None
    faculty_name: str | None
    room_id: UUID
    room_code: str
    room_capacity: int
    room_status: str
    day_of_week: str
    start_time: time
    end_time: time
    effective_start_date: date
    effective_end_date: date


def evaluate_sessions_conflicts(
    *,
    primary_sessions: list[SessionSnapshot],
    comparison_sessions: list[SessionSnapshot],
    students_by_section: dict[UUID, set[UUID]],
) -> list[ScheduleConflictItem]:
    """
    Detect room, faculty, section, active-student-registration, and room-suitability conflicts.

    `primary_sessions` are evaluated against:
    - each other (pair index i < j)
    - `comparison_sessions` (latest published versions of other contexts in the same term)
    """
    conflicts: list[ScheduleConflictItem] = []

    # 1. Per-session room status & capacity checks
    for sess in primary_sessions:
        if sess.room_status != "active":
            conflicts.append(
                ScheduleConflictItem(
                    conflict_type="ROOM_INACTIVE",
                    severity="blocking",
                    day_of_week=sess.day_of_week,
                    start_time=sess.start_time,
                    end_time=sess.end_time,
                    affected_session_ids=[sess.session_id],
                    room_id=sess.room_id,
                    room_code=sess.room_code,
                    course_section_id=sess.course_section_id,
                    section_codes=[sess.section_code],
                    course_codes=[sess.course_code],
                    explanation=(
                        f"Room {sess.room_code} has status '{sess.room_status}' and cannot be "
                        f"scheduled for {sess.course_code} ({sess.section_code})."
                    ),
                    suggested_resolution=(
                        f"Assign an active room or reactivate {sess.room_code} before review."
                    ),
                )
            )
        if sess.room_capacity < sess.section_enrollment:
            conflicts.append(
                ScheduleConflictItem(
                    conflict_type="ROOM_CAPACITY_EXCEEDED",
                    severity="blocking",
                    day_of_week=sess.day_of_week,
                    start_time=sess.start_time,
                    end_time=sess.end_time,
                    affected_session_ids=[sess.session_id],
                    room_id=sess.room_id,
                    room_code=sess.room_code,
                    course_section_id=sess.course_section_id,
                    section_codes=[sess.section_code],
                    course_codes=[sess.course_code],
                    affected_student_count=sess.section_enrollment,
                    explanation=(
                        f"Room {sess.room_code} seats {sess.room_capacity}, which is smaller than "
                        f"{sess.course_code} ({sess.section_code}) current enrollment "
                        f"({sess.section_enrollment})."
                    ),
                    suggested_resolution=(
                        f"Select a room with capacity >= {sess.section_enrollment}."
                    ),
                )
            )
        elif sess.room_capacity < sess.section_max_capacity:
            conflicts.append(
                ScheduleConflictItem(
                    conflict_type="ROOM_CAPACITY_WARNING",
                    severity="warning",
                    day_of_week=sess.day_of_week,
                    start_time=sess.start_time,
                    end_time=sess.end_time,
                    affected_session_ids=[sess.session_id],
                    room_id=sess.room_id,
                    room_code=sess.room_code,
                    course_section_id=sess.course_section_id,
                    section_codes=[sess.section_code],
                    course_codes=[sess.course_code],
                    explanation=(
                        f"Room {sess.room_code} capacity ({sess.room_capacity}) is below section "
                        f"max capacity ({sess.section_max_capacity}); {sess.section_enrollment} "
                        "students are currently enrolled."
                    ),
                    suggested_resolution=(
                        "Consider assigning a larger room or reducing section max capacity."
                    ),
                )
            )

    # 2. Pairwise overlap checks: intra-timetable (i < j) and vs comparison sessions
    by_day_primary: dict[str, list[int]] = defaultdict(list)
    for idx, s in enumerate(primary_sessions):
        by_day_primary[s.day_of_week].append(idx)

    by_day_comp: dict[str, list[SessionSnapshot]] = defaultdict(list)
    for cs in comparison_sessions:
        by_day_comp[cs.day_of_week].append(cs)

    def _compare_pair(a: SessionSnapshot, b: SessionSnapshot) -> None:
        if a.session_id == b.session_id:
            return
        overlaps, ov_start, ov_end = sessions_temporally_overlap(
            day_a=a.day_of_week,
            start_a=a.start_time,
            end_a=a.end_time,
            eff_start_a=a.effective_start_date,
            eff_end_a=a.effective_end_date,
            tz_a=a.timetable_timezone,
            day_b=b.day_of_week,
            start_b=b.start_time,
            end_b=b.end_time,
            eff_start_b=b.effective_start_date,
            eff_end_b=b.effective_end_date,
            tz_b=b.timetable_timezone,
        )
        if not overlaps:
            return

        session_pair = [a.session_id, b.session_id]
        section_pair = [a.section_code, b.section_code]
        course_pair = [a.course_code, b.course_code]

        if a.room_id == b.room_id:
            conflicts.append(
                ScheduleConflictItem(
                    conflict_type="ROOM_CONFLICT",
                    severity="blocking",
                    day_of_week=a.day_of_week,
                    start_time=ov_start,
                    end_time=ov_end,
                    affected_session_ids=session_pair,
                    room_id=a.room_id,
                    room_code=a.room_code,
                    section_codes=section_pair,
                    course_codes=course_pair,
                    explanation=(
                        f"Room {a.room_code} is double-booked on {a.day_of_week.title()} "
                        f"({ov_start.strftime('%H:%M')}–{ov_end.strftime('%H:%M')}) for "
                        f"{a.course_code} ({a.section_code}) and {b.course_code} "
                        f"({b.section_code})."
                    ),
                    suggested_resolution=(
                        f"Reassign one session to another active room or move its "
                        f"{a.day_of_week.title()} time slot."
                    ),
                )
            )

        if a.faculty_user_id is not None and a.faculty_user_id == b.faculty_user_id:
            faculty_label = a.faculty_name or str(a.faculty_user_id)
            conflicts.append(
                ScheduleConflictItem(
                    conflict_type="FACULTY_CONFLICT",
                    severity="blocking",
                    day_of_week=a.day_of_week,
                    start_time=ov_start,
                    end_time=ov_end,
                    affected_session_ids=session_pair,
                    faculty_user_id=a.faculty_user_id,
                    faculty_name=a.faculty_name,
                    section_codes=section_pair,
                    course_codes=course_pair,
                    explanation=(
                        f"Faculty member {faculty_label} is assigned to overlapping sessions on "
                        f"{a.day_of_week.title()} "
                        f"({ov_start.strftime('%H:%M')}–{ov_end.strftime('%H:%M')}): "
                        f"{a.course_code} ({a.section_code}) and {b.course_code} "
                        f"({b.section_code})."
                    ),
                    suggested_resolution=(
                        "Assign another qualified faculty member or shift one session's slot."
                    ),
                )
            )

        if a.course_section_id == b.course_section_id:
            conflicts.append(
                ScheduleConflictItem(
                    conflict_type="SECTION_CONFLICT",
                    severity="blocking",
                    day_of_week=a.day_of_week,
                    start_time=ov_start,
                    end_time=ov_end,
                    affected_session_ids=session_pair,
                    course_section_id=a.course_section_id,
                    section_codes=section_pair,
                    course_codes=course_pair,
                    explanation=(
                        f"Section {a.course_code} ({a.section_code}) has overlapping sessions "
                        f"on {a.day_of_week.title()} "
                        f"({ov_start.strftime('%H:%M')}–{ov_end.strftime('%H:%M')})."
                    ),
                    suggested_resolution=(
                        "Reschedule one of the duplicate section sessions to a non-overlapping "
                        "time slot or day."
                    ),
                )
            )
        else:
            students_a = students_by_section.get(a.course_section_id)
            students_b = students_by_section.get(b.course_section_id)
            if students_a and students_b:
                shared = students_a.intersection(students_b)
                if shared:
                    cnt = len(shared)
                    conflicts.append(
                        ScheduleConflictItem(
                            conflict_type="STUDENT_CONFLICT",
                            severity="blocking",
                            day_of_week=a.day_of_week,
                            start_time=ov_start,
                            end_time=ov_end,
                            affected_session_ids=session_pair,
                            section_codes=section_pair,
                            course_codes=course_pair,
                            affected_student_count=cnt,
                            explanation=(
                                f"{cnt} actively registered student(s) share both "
                                f"{a.course_code} ({a.section_code}) and "
                                f"{b.course_code} ({b.section_code}) on "
                                f"{a.day_of_week.title()} "
                                f"({ov_start.strftime('%H:%M')}–{ov_end.strftime('%H:%M')})."
                            ),
                            suggested_resolution=(
                                "Move one of the conflicting course sections to a non-overlapping "
                                "time slot or day."
                            ),
                        )
                    )

    for idx_i, sess_i in enumerate(primary_sessions):
        for idx_j in by_day_primary[sess_i.day_of_week]:
            if idx_j > idx_i:
                _compare_pair(sess_i, primary_sessions[idx_j])
        for comp in by_day_comp[sess_i.day_of_week]:
            _compare_pair(sess_i, comp)

    return conflicts
