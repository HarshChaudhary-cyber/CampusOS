"""Pure and database-backed timetable conflict-detection engine."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone, tzinfo
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.modules.academics.schemas import ScheduleConflictItem

# Strictly non-DST zones whose UTC offset is fixed year-round.
# DST-observing zones (e.g., Europe/London, America/New_York) MUST resolve from IANA tzdata
# and never silently fall back to a constant offset.
_FALLBACK_FIXED_ZONES: dict[str, tzinfo] = {
    "UTC": UTC,
    "Etc/UTC": UTC,
    "Asia/Kolkata": timezone(timedelta(hours=5, minutes=30), "IST"),
    "Asia/Calcutta": timezone(timedelta(hours=5, minutes=30), "IST"),
    "Asia/Dubai": timezone(timedelta(hours=4), "GST"),
    "Asia/Singapore": timezone(timedelta(hours=8), "SGT"),
    "Asia/Tokyo": timezone(timedelta(hours=9), "JST"),
}

_WEEKDAY_TO_INT: dict[str, int] = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}
_INT_TO_WEEKDAY: dict[int, str] = {v: k for k, v in _WEEKDAY_TO_INT.items()}


def resolve_iana_tzinfo(tz_name: str) -> tzinfo:
    """
    Resolve an IANA timezone to a tzinfo object using stdlib zoneinfo (backed by tzdata
    on Windows/minimal environments), falling back ONLY for verified fixed-offset zones.
    Fails closed for invalid identifiers or DST-observing zones if tzdata is missing.
    """
    if not tz_name or not tz_name.strip():
        raise ValueError("Invalid IANA timezone: empty")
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


def _local_overlap_bounds(
    dt_start_a: datetime,
    dt_end_a: datetime,
    dt_start_b: datetime,
    dt_end_b: datetime,
    za: tzinfo,
    fallback_start: time,
    fallback_end: time,
) -> tuple[time, time]:
    ov_start = max(dt_start_a, dt_start_b).astimezone(za)
    ov_end = min(dt_end_a, dt_end_b).astimezone(za)
    if ov_end.date() == ov_start.date() and ov_start.time() < ov_end.time():
        return ov_start.time(), ov_end.time()
    clamped_start = max(fallback_start, ov_start.time())
    clamped_end = min(fallback_end, time(23, 59, 59))
    if clamped_start < clamped_end:
        return clamped_start, clamped_end
    return fallback_start, fallback_end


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

    Algorithm & Complexity:
    - Same timezone (`tz_a == tz_b`): O(1). Different weekdays cannot overlap; same weekday
      verifies that at least one matching weekday occurrence lies in the intersecting date
      window [max(eff_start_a, eff_start_b), min(eff_end_a, eff_end_b)] and compares half-open
      wall-clock intervals [start, end).
    - Cross-timezone (`tz_a != tz_b`): O(W) time, O(1) space, where W is the count of weekly
      occurrences across the intersecting date range (~15-22 iterations per academic term vs
      O(D) daily checks). Evaluates actual recurring weekday instants in UTC on each weekly
      occurrence so daylight-saving offset transitions are detected accurately, returning the
      overlapping bounds converted back into primary timetable A's local timezone.
    """
    if not dates_overlap(eff_start_a, eff_end_a, eff_start_b, eff_end_b):
        return False, start_a, end_a

    wd_a = _WEEKDAY_TO_INT.get(day_a)
    wd_b = _WEEKDAY_TO_INT.get(day_b)
    if wd_a is None or wd_b is None:
        return False, start_a, end_a

    if tz_a == tz_b:
        if wd_a != wd_b:
            return False, start_a, end_a
        ov_start_date = max(eff_start_a, eff_start_b)
        ov_end_date = min(eff_end_a, eff_end_b)
        first_occ = ov_start_date + timedelta(days=(wd_a - ov_start_date.weekday()) % 7)
        if first_occ > ov_end_date:
            return False, start_a, end_a
        if not times_overlap(start_a, end_a, start_b, end_b):
            return False, start_a, end_a
        return True, max(start_a, start_b), min(end_a, end_b)

    raw_delta = (wd_b - wd_a) % 7
    if raw_delta in (2, 3, 4, 5):
        return False, start_a, end_a
    day_delta = 0 if raw_delta == 0 else (1 if raw_delta == 1 else -1)

    za = resolve_iana_tzinfo(tz_a)
    zb = resolve_iana_tzinfo(tz_b)

    span_start = max(eff_start_a, eff_start_b - timedelta(days=day_delta))
    span_end = min(eff_end_a, eff_end_b - timedelta(days=day_delta))
    if span_start > span_end:
        return False, start_a, end_a

    occ_a = span_start + timedelta(days=(wd_a - span_start.weekday()) % 7)
    step = timedelta(days=7)
    while occ_a <= span_end:
        occ_b = occ_a + timedelta(days=day_delta)
        dt_a_start = datetime.combine(occ_a, start_a, tzinfo=za).astimezone(UTC)
        dt_a_end = datetime.combine(occ_a, end_a, tzinfo=za).astimezone(UTC)
        dt_b_start = datetime.combine(occ_b, start_b, tzinfo=zb).astimezone(UTC)
        dt_b_end = datetime.combine(occ_b, end_b, tzinfo=zb).astimezone(UTC)
        if dt_a_start < dt_b_end and dt_b_start < dt_a_end:
            ov_t_start, ov_t_end = _local_overlap_bounds(
                dt_a_start,
                dt_a_end,
                dt_b_start,
                dt_b_end,
                za,
                start_a,
                end_a,
            )
            return True, ov_t_start, ov_t_end
        occ_a += step

    return False, start_a, end_a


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
        wd_i = _WEEKDAY_TO_INT.get(sess_i.day_of_week)
        if wd_i is not None:
            adj_days = (
                _INT_TO_WEEKDAY[(wd_i - 1) % 7],
                _INT_TO_WEEKDAY[(wd_i + 1) % 7],
            )
        else:
            adj_days = ()

        for idx_j in by_day_primary[sess_i.day_of_week]:
            if idx_j > idx_i:
                _compare_pair(sess_i, primary_sessions[idx_j])
        for adj_day in adj_days:
            for idx_j in by_day_primary[adj_day]:
                if (
                    idx_j > idx_i
                    and primary_sessions[idx_j].timetable_timezone != sess_i.timetable_timezone
                ):
                    _compare_pair(sess_i, primary_sessions[idx_j])

        for comp in by_day_comp[sess_i.day_of_week]:
            _compare_pair(sess_i, comp)
        for adj_day in adj_days:
            for comp in by_day_comp[adj_day]:
                if comp.timetable_timezone != sess_i.timetable_timezone:
                    _compare_pair(sess_i, comp)

    return conflicts
