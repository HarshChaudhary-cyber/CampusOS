"""Pure and database-backed timetable conflict-detection engine."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone, tzinfo
from typing import Literal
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


@dataclass(frozen=True, slots=True)
class IntervalDstResult:
    status: Literal["valid", "ambiguous", "nonexistent"]
    crosses_transition: bool


def classify_local_dst_status(
    occ_date: date, local_t: time, tz: tzinfo
) -> Literal["valid", "ambiguous", "nonexistent"]:
    """
    Classify whether `(occ_date, local_t)` in `tz` is valid/unambiguous, ambiguous
    (repeated fall-back DST hour), or nonexistent (skipped spring-forward DST gap).
    """
    dt_naive = datetime.combine(occ_date, local_t)
    dt0 = dt_naive.replace(tzinfo=tz, fold=0)
    utc0 = dt0.astimezone(UTC)
    rt0 = utc0.astimezone(tz)
    if (rt0.date(), rt0.time()) != (occ_date, local_t):
        return "nonexistent"
    utc1 = dt_naive.replace(tzinfo=tz, fold=1).astimezone(UTC)
    if utc0 != utc1:
        return "ambiguous"
    return "valid"


def check_interval_dst(occ_date: date, start_t: time, end_t: time, tz: tzinfo) -> IntervalDstResult:
    """
    Evaluate DST validity across the ENTIRE half-open interval `[start_t, end_t)` on `occ_date`.

    Method & Correctness Proof:
    - Because every single-day session satisfies `00:00 <= start_t < end_t < 24:00` and Earth
      IANA timezones experience at most one DST transition per local calendar day, any gap or
      fold inside `[start_t, end_t)` falls into one of two cases:
      1. Endpoint case: `start_t` or `end_probe = end_t - 1us` lies inside a skipped gap
         (`nonexistent`) or repeated fold (`ambiguous`).
      2. Spanning case: both endpoints are individually valid, yet the UTC offset changes inside
         `[start_t, end_probe]` (`utcoffset(end_probe) > utcoffset(start_t)` for spring-forward
         gaps; `utcoffset(end_probe) < utcoffset(start_t)` for fall-back repeated hours).
    - Probing `end_probe = end_t - 1us` ensures intervals ending cleanly AT a transition boundary
      (e.g., `00:00-01:00`) do not cross the transition, while detecting transitions of arbitrary
      shift magnitude (30m, 45m, 60m) and sessions of arbitrary duration without coarse sampling.
    """
    end_probe = (datetime.combine(occ_date, end_t) - timedelta(microseconds=1)).time()
    s_stat = classify_local_dst_status(occ_date, start_t, tz)
    e_stat = classify_local_dst_status(occ_date, end_probe, tz)
    if "nonexistent" in (s_stat, e_stat):
        return IntervalDstResult("nonexistent", crosses_transition=False)
    if "ambiguous" in (s_stat, e_stat):
        return IntervalDstResult("ambiguous", crosses_transition=False)

    off_s = datetime.combine(occ_date, start_t).replace(tzinfo=tz, fold=0).utcoffset()
    off_e = datetime.combine(occ_date, end_probe).replace(tzinfo=tz, fold=0).utcoffset()
    if off_s is not None and off_e is not None:
        if off_e > off_s:
            return IntervalDstResult("nonexistent", crosses_transition=True)
        if off_e < off_s:
            return IntervalDstResult("ambiguous", crosses_transition=True)

    return IntervalDstResult("valid", crosses_transition=False)


def check_interval_dst_status(
    occ_date: date, start_t: time, end_t: time, tz: tzinfo
) -> Literal["valid", "ambiguous", "nonexistent"]:
    """Convenience wrapper returning the categorical DST status for `[start_t, end_t)`."""
    return check_interval_dst(occ_date, start_t, end_t, tz).status


def _occurrence_utc_interval(
    occ_date: date, start_t: time, end_t: time, tz: tzinfo
) -> tuple[datetime, datetime] | None:
    """
    Resolve a local half-open occurrence `[start_t, end_t)` on `occ_date` into a UTC
    interval `[utc_start, utc_end)`.

    Policy:
    - Nonexistent endpoint (`nonexistent`, `crosses_transition=False`): at least one endpoint
      does not exist in real wall-clock time; return `None` rather than silently normalizing a
      nonexistent time into an ordinary UTC instant (blocked via `DST_NONEXISTENT_TIME`).
    - Spring-forward spanning (`nonexistent`, `crosses_transition=True`): both endpoints are real
      UTC instants (`[u_s0, u_e0)`), returned for peer overlap checks while also blocked via
      `DST_NONEXISTENT_TIME`.
    - Ambiguous (`ambiguous`, endpoint or spanning): conservatively return the union envelope
      `[min(fold=0), max(fold=1))` so conflicts in either repeated pass are never missed, while
      also blocked via `DST_AMBIGUOUS_TIME`.
    """
    dt_naive_s = datetime.combine(occ_date, start_t)
    dt_naive_e = datetime.combine(occ_date, end_t)
    u_s0 = dt_naive_s.replace(tzinfo=tz, fold=0).astimezone(UTC)
    u_s1 = dt_naive_s.replace(tzinfo=tz, fold=1).astimezone(UTC)
    u_e0 = dt_naive_e.replace(tzinfo=tz, fold=0).astimezone(UTC)
    u_e1 = dt_naive_e.replace(tzinfo=tz, fold=1).astimezone(UTC)

    dst_res = check_interval_dst(occ_date, start_t, end_t, tz)
    if dst_res.status == "nonexistent":
        if not dst_res.crosses_transition:
            return None
        return (u_s0, u_e0) if u_s0 < u_e0 else None
    if dst_res.status == "ambiguous":
        utc_start = min(u_s0, u_s1)
        utc_end = max(u_e0, u_e1)
        return (utc_start, utc_end) if utc_start < utc_end else None
    return (u_s0, u_e0) if u_s0 < u_e0 else None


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

    Mathematical Proof of Weekday Search Window:
    - Each session is a single-day local wall-clock interval `[start, end)` within `[00:00, 24:00)`.
    - Across all valid Earth IANA timezone offsets `O_A, O_B in [-12h, +14h]`, the maximum offset
      spread is `|O_B - O_A| <= 26 hours`.
    - Comparing `[0 + s_A - O_A, 0 + e_A - O_A)` against `[24k + s_B - O_B, 24k + e_B - O_B)`
      yields `(s_A - e_B) + (O_B - O_A) < 24k < (e_A - s_B) + (O_B - O_A)`.
    - Substituting `s - e in (-24h, +24h)` and `O_B - O_A in [-26h, +26h]`:
      `-50h < 24k < +50h` => `k in {-2, -1, 0, +1, +2}` (all `|k| >= 3` yield `|24k| >= 72h > 50h`).
    - Example for `|k| = 2`: `Etc/GMT+12` (UTC-12) Monday `22:00-23:59` (`Tue 10:00-11:59 UTC`)
      overlaps `Pacific/Kiritimati` (UTC+14) Wednesday `00:00-02:00` (`Tue 10:00-12:00 UTC`).

    Complexity:
    - Same timezone (`tz_a == tz_b`): O(1).
    - Cross-timezone (`tz_a != tz_b`): O(W) time, O(1) space, where W is weekly occurrences.
    """
    wd_a = _WEEKDAY_TO_INT.get(day_a)
    wd_b = _WEEKDAY_TO_INT.get(day_b)
    if wd_a is None or wd_b is None:
        return False, start_a, end_a

    if tz_a == tz_b:
        if wd_a != wd_b:
            return False, start_a, end_a
        if not dates_overlap(eff_start_a, eff_end_a, eff_start_b, eff_end_b):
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
    if raw_delta == 0:
        day_delta = 0
    elif raw_delta == 1:
        day_delta = 1
    elif raw_delta == 2:
        day_delta = 2
    elif raw_delta == 5:
        day_delta = -2
    elif raw_delta == 6:
        day_delta = -1
    else:
        return False, start_a, end_a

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
        iv_a = _occurrence_utc_interval(occ_a, start_a, end_a, za)
        iv_b = _occurrence_utc_interval(occ_b, start_b, end_b, zb)
        if iv_a is not None and iv_b is not None:
            dt_a_start, dt_a_end = iv_a
            dt_b_start, dt_b_end = iv_b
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

        # 1b. DST ambiguous/nonexistent occurrence detection (O(W) skipped for fixed-offset zones)
        if sess.timetable_timezone not in _FALLBACK_FIXED_ZONES:
            wd_s = _WEEKDAY_TO_INT.get(sess.day_of_week)
            if wd_s is not None:
                tz_obj = resolve_iana_tzinfo(sess.timetable_timezone)
                occ = sess.effective_start_date + timedelta(
                    days=(wd_s - sess.effective_start_date.weekday()) % 7
                )
                step = timedelta(days=7)
                seen_nonexist: tuple[date, bool] | None = None
                seen_ambig: tuple[date, bool] | None = None
                while occ <= sess.effective_end_date:
                    dst_res = check_interval_dst(occ, sess.start_time, sess.end_time, tz_obj)
                    if dst_res.status == "nonexistent" and seen_nonexist is None:
                        seen_nonexist = (occ, dst_res.crosses_transition)
                    elif dst_res.status == "ambiguous" and seen_ambig is None:
                        seen_ambig = (occ, dst_res.crosses_transition)
                    if seen_nonexist is not None and seen_ambig is not None:
                        break
                    occ += step

                if seen_nonexist is not None:
                    nx_date, nx_crosses = seen_nonexist
                    nx_detail = (
                        "spans across a spring-forward daylight-saving transition gap "
                        "(elapsed real duration differs from local wall-clock duration)."
                        if nx_crosses
                        else "falls inside a spring-forward daylight-saving gap "
                        "(nonexistent local clock time)."
                    )
                    conflicts.append(
                        ScheduleConflictItem(
                            conflict_type="DST_NONEXISTENT_TIME",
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
                                f"Session {sess.course_code} ({sess.section_code}) on "
                                f"{nx_date.isoformat()} ({sess.start_time.strftime('%H:%M')}"
                                f"–{sess.end_time.strftime('%H:%M')} {sess.timetable_timezone}) "
                                f"{nx_detail}"
                            ),
                            suggested_resolution=(
                                "Shift the session time outside the spring-forward transition "
                                "hour or exclude that transition date from effective dates."
                            ),
                        )
                    )
                if seen_ambig is not None:
                    am_date, am_crosses = seen_ambig
                    am_detail = (
                        "spans across a fall-back daylight-saving repeated hour "
                        "(contains repeated local clock times)."
                        if am_crosses
                        else "falls in a fall-back daylight-saving repeated hour "
                        "(ambiguous local time)."
                    )
                    conflicts.append(
                        ScheduleConflictItem(
                            conflict_type="DST_AMBIGUOUS_TIME",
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
                                f"Session {sess.course_code} ({sess.section_code}) on "
                                f"{am_date.isoformat()} ({sess.start_time.strftime('%H:%M')}"
                                f"–{sess.end_time.strftime('%H:%M')} {sess.timetable_timezone}) "
                                f"{am_detail}"
                            ),
                            suggested_resolution=(
                                "Shift the session time outside the repeated transition hour or "
                                "split the effective dates around the transition date."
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
                _INT_TO_WEEKDAY[(wd_i - 2) % 7],
                _INT_TO_WEEKDAY[(wd_i - 1) % 7],
                _INT_TO_WEEKDAY[(wd_i + 1) % 7],
                _INT_TO_WEEKDAY[(wd_i + 2) % 7],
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
