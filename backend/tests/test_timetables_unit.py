from datetime import UTC, date, time
from uuid import uuid4
from zoneinfo import ZoneInfoNotFoundError

import pytest
from pydantic import ValidationError

from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity
from app.modules.academics import conflict_service
from app.modules.academics.conflict_service import (
    SessionSnapshot,
    dates_overlap,
    evaluate_sessions_conflicts,
    resolve_iana_tzinfo,
    sessions_temporally_overlap,
    times_overlap,
)
from app.modules.academics.schemas import (
    AcademicRoomCreateRequest,
    TimetableCreateRequest,
    TimetableSessionCreateRequest,
)
from app.modules.access.catalog import (
    ACADEMIC_TIMETABLE_PERMISSION_CATALOG,
    PERM_BY_CODE,
    ROLE_PERMISSION_MATRIX,
)
from app.modules.access.evaluator import (
    ResourceTarget,
    evaluate_institutional_authorization,
    resolve_institutional_scope_filter,
)


def _identity(
    role: RoleKey,
    *,
    scope: PermissionScope,
    scope_id=None,
    tenant_id=None,
) -> UserIdentity:
    return UserIdentity(
        user_id=uuid4(),
        tenant_id=tenant_id or uuid4(),
        email="staff@alpha.edu",
        roles=(RoleBinding(role=role, scope_type=scope, scope_id=scope_id),),
        mfa_verified=True,
        membership_id=uuid4(),
        membership_status="active",
        permissions=frozenset(ROLE_PERMISSION_MATRIX[role]),
    )


def _snap(
    *,
    course_code: str = "CS301",
    section_code: str = "SEC-A",
    section_id=None,
    offering_id=None,
    room_id=None,
    room_code: str = "AB-101",
    room_capacity: int = 60,
    room_status: str = "active",
    section_enrollment: int = 20,
    section_max_capacity: int = 60,
    faculty_user_id=None,
    faculty_name: str | None = "Dr. Priya",
    day: str = "monday",
    start: time = time(9, 0),
    end: time = time(10, 0),
    eff_start: date = date(2029, 8, 1),
    eff_end: date = date(2029, 12, 15),
    tz: str = "Asia/Kolkata",
) -> SessionSnapshot:
    return SessionSnapshot(
        session_id=uuid4(),
        timetable_id=uuid4(),
        timetable_timezone=tz,
        course_offering_id=offering_id or uuid4(),
        course_code=course_code,
        course_section_id=section_id or uuid4(),
        section_code=section_code,
        section_enrollment=section_enrollment,
        section_max_capacity=section_max_capacity,
        faculty_user_id=faculty_user_id,
        faculty_name=faculty_name,
        room_id=room_id or uuid4(),
        room_code=room_code,
        room_capacity=room_capacity,
        room_status=room_status,
        day_of_week=day,
        start_time=start,
        end_time=end,
        effective_start_date=eff_start,
        effective_end_date=eff_end,
    )


def test_time_date_and_timezone_overlap_logic() -> None:
    # Exact boundary / adjacent slots do NOT overlap
    assert times_overlap(time(9, 0), time(10, 0), time(10, 0), time(11, 0)) is False
    assert times_overlap(time(10, 0), time(11, 0), time(9, 0), time(10, 0)) is False
    # Partial overlaps DO overlap
    assert times_overlap(time(9, 0), time(10, 30), time(10, 0), time(11, 0)) is True
    assert times_overlap(time(9, 15), time(9, 45), time(9, 0), time(10, 0)) is True

    # Date window inclusivity
    assert dates_overlap(date(2029, 8, 1), date(2029, 9, 30), date(2029, 9, 30), date(2029, 11, 1))
    assert not dates_overlap(
        date(2029, 8, 1), date(2029, 9, 29), date(2029, 9, 30), date(2029, 11, 1)
    )

    # Cross-timezone normalization (09:00-10:00 UTC == 14:30-15:30 Asia/Kolkata)
    ov_false, _, _ = sessions_temporally_overlap(
        day_a="monday",
        start_a=time(9, 0),
        end_a=time(10, 0),
        eff_start_a=date(2029, 8, 1),
        eff_end_a=date(2029, 12, 15),
        tz_a="Asia/Kolkata",
        day_b="monday",
        start_b=time(9, 0),
        end_b=time(10, 0),
        eff_start_b=date(2029, 8, 1),
        eff_end_b=date(2029, 12, 15),
        tz_b="UTC",
    )
    assert ov_false is False

    ov_true, _, _ = sessions_temporally_overlap(
        day_a="monday",
        start_a=time(14, 45),
        end_a=time(15, 45),
        eff_start_a=date(2029, 8, 1),
        eff_end_a=date(2029, 12, 15),
        tz_a="Asia/Kolkata",
        day_b="monday",
        start_b=time(9, 0),
        end_b=time(10, 0),
        eff_start_b=date(2029, 8, 1),
        eff_end_b=date(2029, 12, 15),
        tz_b="UTC",
    )
    assert ov_true is True


def test_conflict_detection_covers_all_types_and_omits_student_pii() -> None:
    room_a = uuid4()
    room_b = uuid4()
    fac_a = uuid4()
    sec_1 = uuid4()
    sec_2 = uuid4()
    stu_1 = uuid4()

    # Adjacent sessions in same room & same faculty & shared student -> 0 conflicts
    adj_1 = _snap(
        course_code="CS301",
        section_id=sec_1,
        room_id=room_a,
        faculty_user_id=fac_a,
        start=time(9, 0),
        end=time(10, 0),
    )
    adj_2 = _snap(
        course_code="CS302",
        section_id=sec_2,
        room_id=room_a,
        faculty_user_id=fac_a,
        start=time(10, 0),
        end=time(11, 0),
    )
    assert (
        evaluate_sessions_conflicts(
            primary_sessions=[adj_1, adj_2],
            comparison_sessions=[],
            students_by_section={sec_1: {stu_1}, sec_2: {stu_1}},
        )
        == []
    )

    # Room + Faculty + Student overlap
    ov_1 = _snap(
        course_code="CS301",
        section_id=sec_1,
        room_id=room_a,
        faculty_user_id=fac_a,
        start=time(9, 0),
        end=time(10, 30),
    )
    ov_2 = _snap(
        course_code="CS302",
        section_id=sec_2,
        room_id=room_a,
        faculty_user_id=fac_a,
        start=time(10, 0),
        end=time(11, 0),
    )
    conflicts = evaluate_sessions_conflicts(
        primary_sessions=[ov_1, ov_2],
        comparison_sessions=[],
        students_by_section={sec_1: {stu_1}, sec_2: {stu_1}},
    )
    types = {c.conflict_type for c in conflicts}
    assert types == {"ROOM_CONFLICT", "FACULTY_CONFLICT", "STUDENT_CONFLICT"}
    stu_conflict = next(c for c in conflicts if c.conflict_type == "STUDENT_CONFLICT")
    assert stu_conflict.affected_student_count == 1
    assert str(stu_1) not in stu_conflict.explanation

    # Section overlap + capacity exceeded + room inactive + capacity warning
    sec_dup_1 = _snap(
        section_id=sec_1,
        room_id=room_a,
        room_capacity=15,
        room_status="inactive",
        section_enrollment=20,
        section_max_capacity=25,
        start=time(11, 0),
        end=time(12, 0),
    )
    sec_dup_2 = _snap(
        section_id=sec_1,
        room_id=room_b,
        room_capacity=22,
        section_enrollment=20,
        section_max_capacity=25,
        start=time(11, 30),
        end=time(12, 30),
    )
    sec_conflicts = evaluate_sessions_conflicts(
        primary_sessions=[sec_dup_1, sec_dup_2],
        comparison_sessions=[],
        students_by_section={},
    )
    sec_types = {(c.conflict_type, c.severity) for c in sec_conflicts}
    assert ("SECTION_CONFLICT", "blocking") in sec_types
    assert ("ROOM_CAPACITY_EXCEEDED", "blocking") in sec_types
    assert ("ROOM_INACTIVE", "blocking") in sec_types
    assert ("ROOM_CAPACITY_WARNING", "warning") in sec_types


def test_timetable_schema_validation_and_rbac_boundaries() -> None:
    with pytest.raises(ValidationError, match="Invalid IANA timezone"):
        TimetableCreateRequest(
            academic_term_id=uuid4(),
            department_id=uuid4(),
            name="Invalid TZ",
            timezone="Mars/Olympus",
        )

    with pytest.raises(ValidationError, match="start_time must be strictly earlier"):
        TimetableSessionCreateRequest(
            course_section_id=uuid4(),
            room_id=uuid4(),
            day_of_week="monday",
            start_time=time(10, 0),
            end_time=time(10, 0),
        )

    with pytest.raises(ValidationError):
        AcademicRoomCreateRequest.model_validate(
            {
                "room_code": "R1",
                "room_name": "Room 1",
                "capacity": 0,
            }
        )

    with pytest.raises(ValidationError):
        TimetableCreateRequest.model_validate(
            {
                "academic_term_id": str(uuid4()),
                "department_id": str(uuid4()),
                "name": "Bad Injection",
                "status": "published",
            }
        )

    codes = {p.code for p in ACADEMIC_TIMETABLE_PERMISSION_CATALOG}
    assert codes == {
        "academic.room.view",
        "academic.room.manage",
        "academic.timetable.view",
        "academic.timetable.manage",
        "academic.timetable.review",
        "academic.timetable.approve",
        "academic.timetable.publish",
        "academic.timetable.conflict.view",
    }
    for code in codes:
        assert code in PERM_BY_CODE

    tenant_id = uuid4()
    dept_cs = uuid4()
    dept_me = uuid4()

    for rk in (RoleKey.UNIVERSITY_ADMIN, RoleKey.REGISTRAR):
        ident = _identity(rk, scope=PermissionScope.INSTITUTION, tenant_id=tenant_id)
        for p in codes:
            assert (
                evaluate_institutional_authorization(
                    identity=ident,
                    permission=p,
                    target=ResourceTarget(tenant_id=tenant_id, department_id=dept_me),
                ).allowed
                is True
            )

    hod = _identity(
        RoleKey.DEPARTMENT_HEAD,
        scope=PermissionScope.DEPARTMENT,
        scope_id=dept_cs,
        tenant_id=tenant_id,
    )
    assert (
        evaluate_institutional_authorization(
            identity=hod,
            permission="academic.timetable.manage",
            target=ResourceTarget(tenant_id=tenant_id, department_id=dept_cs),
        ).allowed
        is True
    )
    assert (
        evaluate_institutional_authorization(
            identity=hod,
            permission="academic.timetable.publish",
            target=ResourceTarget(tenant_id=tenant_id, department_id=dept_cs),
        ).allowed
        is False
    )
    assert (
        evaluate_institutional_authorization(
            identity=hod,
            permission="academic.timetable.view",
            target=ResourceTarget(tenant_id=tenant_id, department_id=dept_me),
        ).allowed
        is False
    )
    hod_filter = resolve_institutional_scope_filter(
        identity=hod, permission="academic.timetable.view"
    )
    assert hod_filter.department_ids == frozenset({dept_cs})

    for unpriv, scope_type in (
        (RoleKey.FACULTY, PermissionScope.DEPARTMENT),
        (RoleKey.STUDENT, PermissionScope.SELF),
    ):
        ident = _identity(unpriv, scope=scope_type, scope_id=dept_cs, tenant_id=tenant_id)
        for p in codes:
            assert (
                evaluate_institutional_authorization(
                    identity=ident,
                    permission=p,
                    target=ResourceTarget(tenant_id=tenant_id, department_id=dept_cs),
                ).allowed
                is False
            )


def test_cross_timezone_dst_recurring_conflicts_and_adjacent_slots() -> None:
    """
    Verify weekly recurring DST behavior across Asia/Kolkata (fixed UTC+05:30),
    Europe/London (BST UTC+01:00 -> GMT UTC+00:00 on Sunday 2029-10-28),
    and America/New_York (EST UTC-05:00 -> EDT UTC-04:00 on Sunday 2030-03-10).
    """
    # 1. No overlap on first shared Monday (2029-10-01: BST 08:30-09:30 == 07:30-08:30 UTC),
    #    adjacent to IST 14:00-15:00 (08:30-09:30 UTC).
    #    After DST ends 2029-10-28 -> Monday 2029-10-29 GMT 08:30-09:30 == 08:30-09:30 UTC:
    #    NOW overlaps IST 14:00-15:00 (returned in primary timezone Asia/Kolkata).
    ov_after_dst, ov_start, ov_end = sessions_temporally_overlap(
        day_a="monday",
        start_a=time(14, 0),
        end_a=time(15, 0),
        eff_start_a=date(2029, 10, 1),
        eff_end_a=date(2029, 11, 30),
        tz_a="Asia/Kolkata",
        day_b="monday",
        start_b=time(8, 30),
        end_b=time(9, 30),
        eff_start_b=date(2029, 10, 1),
        eff_end_b=date(2029, 11, 30),
        tz_b="Europe/London",
    )
    assert ov_after_dst is True
    assert (ov_start, ov_end) == (time(14, 0), time(15, 0))

    # Same sessions strictly inside BST window (2029-10-01..2029-10-27): adjacent, NO conflict
    ov_bst_only, _, _ = sessions_temporally_overlap(
        day_a="monday",
        start_a=time(14, 0),
        end_a=time(15, 0),
        eff_start_a=date(2029, 10, 1),
        eff_end_a=date(2029, 10, 27),
        tz_a="Asia/Kolkata",
        day_b="monday",
        start_b=time(8, 30),
        end_b=time(9, 30),
        eff_start_b=date(2029, 10, 1),
        eff_end_b=date(2029, 10, 27),
        tz_b="Europe/London",
    )
    assert ov_bst_only is False

    # 2. Overlaps initially (IST 13:00-14:00 == 07:30-08:30 UTC vs BST 08:30-09:30),
    #    stops overlapping after 2029-10-28 when GMT becomes 08:30-09:30 UTC (adjacent).
    ov_initial_only, ov_s2, ov_e2 = sessions_temporally_overlap(
        day_a="monday",
        start_a=time(13, 0),
        end_a=time(14, 0),
        eff_start_a=date(2029, 10, 1),
        eff_end_a=date(2029, 11, 30),
        tz_a="Asia/Kolkata",
        day_b="monday",
        start_b=time(8, 30),
        end_b=time(9, 30),
        eff_start_b=date(2029, 10, 1),
        eff_end_b=date(2029, 11, 30),
        tz_b="Europe/London",
    )
    assert ov_initial_only is True
    assert (ov_s2, ov_e2) == (time(13, 0), time(14, 0))

    # Starting on/after 2029-10-29 (GMT-only) stops overlapping completely
    ov_post_gmt, _, _ = sessions_temporally_overlap(
        day_a="monday",
        start_a=time(13, 0),
        end_a=time(14, 0),
        eff_start_a=date(2029, 10, 29),
        eff_end_a=date(2029, 11, 30),
        tz_a="Asia/Kolkata",
        day_b="monday",
        start_b=time(8, 30),
        end_b=time(9, 30),
        eff_start_b=date(2029, 10, 29),
        eff_end_b=date(2029, 11, 30),
        tz_b="Europe/London",
    )
    assert ov_post_gmt is False

    # 3. Spring-forward DST: America/New_York EST -> EDT on Sunday 2030-03-10.
    #    NY Mon 08:00-09:00 = 13:00-14:00 UTC on 2030-03-04, then 12:00-13:00 UTC on 2030-03-11.
    #    IST Mon 17:30-18:30 = 12:00-13:00 UTC -> no conflict 03-04, full overlap 03-11.
    ov_ny, ny_s, ny_e = sessions_temporally_overlap(
        day_a="monday",
        start_a=time(17, 30),
        end_a=time(18, 30),
        eff_start_a=date(2030, 3, 4),
        eff_end_a=date(2030, 3, 25),
        tz_a="Asia/Kolkata",
        day_b="monday",
        start_b=time(8, 0),
        end_b=time(9, 0),
        eff_start_b=date(2030, 3, 4),
        eff_end_b=date(2030, 3, 25),
        tz_b="America/New_York",
    )
    assert ov_ny is True
    assert (ny_s, ny_e) == (time(17, 30), time(18, 30))

    # 4. Evaluate full conflict report across timezones & omit student PII
    room_shared = uuid4()
    fac_shared = uuid4()
    sec_a = uuid4()
    sec_b = uuid4()
    stu_secret = uuid4()
    snap_ist = _snap(
        course_code="CS410",
        section_code="SEC-IST",
        section_id=sec_a,
        room_id=room_shared,
        faculty_user_id=fac_shared,
        day="monday",
        start=time(14, 0),
        end=time(15, 0),
        eff_start=date(2029, 10, 1),
        eff_end=date(2029, 11, 30),
        tz="Asia/Kolkata",
    )
    snap_ldn = _snap(
        course_code="CS411",
        section_code="SEC-LDN",
        section_id=sec_b,
        room_id=room_shared,
        faculty_user_id=fac_shared,
        day="monday",
        start=time(8, 30),
        end=time(9, 30),
        eff_start=date(2029, 10, 1),
        eff_end=date(2029, 11, 30),
        tz="Europe/London",
    )
    dst_conflicts = evaluate_sessions_conflicts(
        primary_sessions=[snap_ist],
        comparison_sessions=[snap_ldn],
        students_by_section={sec_a: {stu_secret}, sec_b: {stu_secret}},
    )
    assert {c.conflict_type for c in dst_conflicts} == {
        "ROOM_CONFLICT",
        "FACULTY_CONFLICT",
        "STUDENT_CONFLICT",
    }
    for item in dst_conflicts:
        assert (item.start_time, item.end_time) == (time(14, 0), time(15, 0))
        assert str(stu_secret) not in item.explanation

    # 5. Intersecting range containing NO occurrences of the weekday -> False
    no_occ, _, _ = sessions_temporally_overlap(
        day_a="monday",
        start_a=time(9, 0),
        end_a=time(10, 0),
        eff_start_a=date(2029, 10, 1),
        eff_end_a=date(2029, 10, 5),
        tz_a="Asia/Kolkata",
        day_b="monday",
        start_b=time(9, 0),
        end_b=time(10, 0),
        eff_start_b=date(2029, 10, 2),
        eff_end_b=date(2029, 10, 5),
        tz_b="Asia/Kolkata",
    )
    assert no_occ is False

    # 6. Cross-midnight adjacent-weekday overlap (LA Mon 20:00-21:00 PDT == Tue 03:00-04:00 UTC
    #    == Tue 08:30-09:30 IST on 2029-10-02)
    ov_midnight, _, _ = sessions_temporally_overlap(
        day_a="tuesday",
        start_a=time(8, 30),
        end_a=time(9, 30),
        eff_start_a=date(2029, 10, 1),
        eff_end_a=date(2029, 10, 14),
        tz_a="Asia/Kolkata",
        day_b="monday",
        start_b=time(20, 0),
        end_b=time(21, 0),
        eff_start_b=date(2029, 10, 1),
        eff_end_b=date(2029, 10, 14),
        tz_b="America/Los_Angeles",
    )
    assert ov_midnight is True


def test_timezone_resolution_and_safe_fallback_behavior(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Verify invalid timezone identifiers fail cleanly and DST-observing timezones
    NEVER silently fall back to fixed offsets when ZoneInfo tzdata is missing.
    """
    for bad in ("", "   ", "Invalid/Zone", "Mars/Olympus"):
        with pytest.raises(ValueError, match="Invalid IANA timezone"):
            resolve_iana_tzinfo(bad)

    # Confirm tzdata is loaded so DST transitions work directly
    ldn = resolve_iana_tzinfo("Europe/London")
    from datetime import datetime as dt

    assert (
        dt(2029, 10, 1, 9, 0, tzinfo=ldn).utcoffset()
        != dt(2029, 11, 5, 9, 0, tzinfo=ldn).utcoffset()
    )

    # Simulate an environment lacking system/package tzdata
    def _raise_not_found(key: str):
        raise ZoneInfoNotFoundError(key)

    monkeypatch.setattr(conflict_service, "ZoneInfo", _raise_not_found)

    assert resolve_iana_tzinfo("UTC") is UTC
    assert resolve_iana_tzinfo("Asia/Kolkata").utcoffset(None) is not None
    with pytest.raises(ValueError, match="Invalid IANA timezone"):
        resolve_iana_tzinfo("Europe/London")
    with pytest.raises(ValueError, match="Invalid IANA timezone"):
        resolve_iana_tzinfo("America/New_York")


def test_extreme_timezone_utc_plus_14_vs_utc_minus_12_and_weekday_window() -> None:
    """
    Verify mathematical completeness across Earth's maximum offset spread (+14h vs -12h = 26h):
    - Session A: Pacific/Kiritimati (+14:00) Wednesday 00:00-02:00 == Tuesday 10:00-12:00 UTC.
    - Session B: Etc/GMT+12 (-12:00) Monday 22:00-23:59 == Tuesday 10:00-11:59 UTC.
    Even though A is 'wednesday' and B is 'monday' (2 weekdays apart), they collide in UTC!
    """
    # Multi-week overlapping ranges (k = -2 and k = +2)
    ov_kw, s_kw, e_kw = sessions_temporally_overlap(
        day_a="wednesday",
        start_a=time(0, 0),
        end_a=time(2, 0),
        eff_start_a=date(2029, 10, 1),
        eff_end_a=date(2029, 10, 14),
        tz_a="Pacific/Kiritimati",
        day_b="monday",
        start_b=time(22, 0),
        end_b=time(23, 59),
        eff_start_b=date(2029, 10, 1),
        eff_end_b=date(2029, 10, 14),
        tz_b="Etc/GMT+12",
    )
    assert ov_kw is True
    assert (s_kw, e_kw) == (time(0, 0), time(1, 59))

    # Reverse direction (primary = Etc/GMT+12 Monday vs Pacific/Kiritimati Wednesday)
    ov_rev, s_rev, e_rev = sessions_temporally_overlap(
        day_a="monday",
        start_a=time(22, 0),
        end_a=time(23, 59),
        eff_start_a=date(2029, 10, 1),
        eff_end_a=date(2029, 10, 14),
        tz_a="Etc/GMT+12",
        day_b="wednesday",
        start_b=time(0, 0),
        end_b=time(2, 0),
        eff_start_b=date(2029, 10, 1),
        eff_end_b=date(2029, 10, 14),
        tz_b="Pacific/Kiritimati",
    )
    assert ov_rev is True
    assert (s_rev, e_rev) == (time(22, 0), time(23, 59))

    # Single-day schedules whose local dates differ (Wed 2029-10-03 vs Mon 2029-10-01)
    # still collide identically at Tuesday 2029-10-02 10:00-11:59 UTC!
    ov_single, _, _ = sessions_temporally_overlap(
        day_a="wednesday",
        start_a=time(0, 0),
        end_a=time(2, 0),
        eff_start_a=date(2029, 10, 3),
        eff_end_a=date(2029, 10, 3),
        tz_a="Pacific/Kiritimati",
        day_b="monday",
        start_b=time(22, 0),
        end_b=time(23, 59),
        eff_start_b=date(2029, 10, 1),
        eff_end_b=date(2029, 10, 1),
        tz_b="Etc/GMT+12",
    )
    assert ov_single is True

    # Half-open boundary at the exact UTC transition instant (11:30Z vs 11:30Z -> NO overlap):
    #   Etc/GMT+12 Mon 22:00-23:30 == Tue 10:00-11:30 UTC
    #   Pacific/Kiritimati Wed 01:30-03:00 == Tue 11:30-13:00 UTC
    ov_adj, _, _ = sessions_temporally_overlap(
        day_a="wednesday",
        start_a=time(1, 30),
        end_a=time(3, 0),
        eff_start_a=date(2029, 10, 1),
        eff_end_a=date(2029, 10, 14),
        tz_a="Pacific/Kiritimati",
        day_b="monday",
        start_b=time(22, 0),
        end_b=time(23, 30),
        eff_start_b=date(2029, 10, 1),
        eff_end_b=date(2029, 10, 14),
        tz_b="Etc/GMT+12",
    )
    assert ov_adj is False

    # 3 local weekdays apart (Monday vs Thursday) cannot overlap even at UTC+14 vs UTC-12
    #   Etc/GMT+12 Mon 23:00-23:59 == Tue 11:00-11:59 UTC
    #   Pacific/Kiritimati Thu 00:00-02:00 == Wed 10:00-12:00 UTC
    ov_3d, _, _ = sessions_temporally_overlap(
        day_a="thursday",
        start_a=time(0, 0),
        end_a=time(2, 0),
        eff_start_a=date(2029, 10, 1),
        eff_end_a=date(2029, 10, 14),
        tz_a="Pacific/Kiritimati",
        day_b="monday",
        start_b=time(23, 0),
        end_b=time(23, 59),
        eff_start_b=date(2029, 10, 1),
        eff_end_b=date(2029, 10, 14),
        tz_b="Etc/GMT+12",
    )
    assert ov_3d is False

    # Full evaluate_sessions_conflicts integration (|k|=2, room & faculty conflict, no PII)
    shared_rm = uuid4()
    s_kiri = _snap(
        course_code="KIRI101",
        room_id=shared_rm,
        day="wednesday",
        start=time(0, 0),
        end=time(2, 0),
        eff_start=date(2029, 10, 1),
        eff_end=date(2029, 10, 14),
        tz="Pacific/Kiritimati",
    )
    s_baker = _snap(
        course_code="BAKER101",
        room_id=shared_rm,
        day="monday",
        start=time(22, 0),
        end=time(23, 59),
        eff_start=date(2029, 10, 1),
        eff_end=date(2029, 10, 14),
        tz="Etc/GMT+12",
    )
    extreme_conflicts = evaluate_sessions_conflicts(
        primary_sessions=[s_kiri],
        comparison_sessions=[s_baker],
        students_by_section={},
    )
    assert [c.conflict_type for c in extreme_conflicts] == ["ROOM_CONFLICT"]
    assert (extreme_conflicts[0].start_time, extreme_conflicts[0].end_time) == (
        time(0, 0),
        time(1, 59),
    )


def test_dst_ambiguous_and_nonexistent_local_time_policy() -> None:
    """
    Verify fail-closed detection & clear validation results for ambiguous (fall-back)
    and nonexistent (spring-forward) DST transition hours while keeping boundary slots valid.
    """
    # 1. Spring-forward gap: Europe/London Sunday 2029-03-25 skips 01:00 -> 02:00
    gap_sess = _snap(
        course_code="UK101",
        day="sunday",
        start=time(1, 15),
        end=time(1, 45),
        eff_start=date(2029, 3, 1),
        eff_end=date(2029, 4, 30),
        tz="Europe/London",
    )
    gap_conflicts = evaluate_sessions_conflicts(
        primary_sessions=[gap_sess],
        comparison_sessions=[],
        students_by_section={},
    )
    assert any(
        c.conflict_type == "DST_NONEXISTENT_TIME"
        and c.severity == "blocking"
        and "2029-03-25" in c.explanation
        for c in gap_conflicts
    )

    # America/New_York spring-forward Sunday 2030-03-10 skips 02:00 -> 03:00
    ny_gap = _snap(
        course_code="US201",
        day="sunday",
        start=time(2, 0),
        end=time(3, 0),
        eff_start=date(2030, 3, 1),
        eff_end=date(2030, 3, 31),
        tz="America/New_York",
    )
    ny_conflicts = evaluate_sessions_conflicts(
        primary_sessions=[ny_gap],
        comparison_sessions=[],
        students_by_section={},
    )
    assert any(
        c.conflict_type == "DST_NONEXISTENT_TIME"
        and c.severity == "blocking"
        and "2030-03-10" in c.explanation
        for c in ny_conflicts
    )

    # 2. Fall-back repeated hour: Europe/London Sunday 2029-10-28 repeats 01:00-02:00
    ambig_sess = _snap(
        course_code="UK102",
        day="sunday",
        start=time(1, 15),
        end=time(1, 45),
        eff_start=date(2029, 10, 1),
        eff_end=date(2029, 11, 30),
        tz="Europe/London",
    )
    ambig_conflicts = evaluate_sessions_conflicts(
        primary_sessions=[ambig_sess],
        comparison_sessions=[],
        students_by_section={},
    )
    assert any(
        c.conflict_type == "DST_AMBIGUOUS_TIME"
        and c.severity == "blocking"
        and "2029-10-28" in c.explanation
        for c in ambig_conflicts
    )

    # Ambiguous fall-back fold envelope conservatively detects UTC 01:15-01:45 (fold=1) overlap
    ov_fold, _, _ = sessions_temporally_overlap(
        day_a="sunday",
        start_a=time(1, 15),
        end_a=time(1, 45),
        eff_start_a=date(2029, 10, 28),
        eff_end_a=date(2029, 10, 28),
        tz_a="Europe/London",
        day_b="sunday",
        start_b=time(1, 15),
        end_b=time(1, 45),
        eff_start_b=date(2029, 10, 28),
        eff_end_b=date(2029, 10, 28),
        tz_b="UTC",
    )
    assert ov_fold is True

    # 3. Clean half-open boundaries directly adjacent to transitions remain valid (0 conflicts)
    clean_before = _snap(
        course_code="UK103",
        day="sunday",
        start=time(0, 0),
        end=time(1, 0),
        eff_start=date(2029, 3, 1),
        eff_end=date(2029, 11, 30),
        tz="Europe/London",
    )
    clean_daytime = _snap(
        course_code="UK104",
        day="monday",
        start=time(9, 0),
        end=time(10, 0),
        eff_start=date(2029, 3, 1),
        eff_end=date(2029, 11, 30),
        tz="Europe/London",
    )
    assert (
        evaluate_sessions_conflicts(
            primary_sessions=[clean_before, clean_daytime],
            comparison_sessions=[],
            students_by_section={},
        )
        == []
    )


def test_dst_interval_spanning_transitions_and_clean_boundaries() -> None:
    """
    CAMPUSOS-013T: Verify interval-wide DST transition detection when sessions span
    ACROSS a transition (both endpoints individually valid) vs inside vs clean adjacent bounds.
    """
    # --- SPRING-FORWARD: Europe/London Sunday 2029-03-25 (01:00 GMT -> 02:00 BST) ---
    # 1. Spanning 00:30-02:30 (endpoints valid, crosses gap) over multi-week range
    ldn_spring_span = _snap(
        course_code="UK201",
        day="sunday",
        start=time(0, 30),
        end=time(2, 30),
        eff_start=date(2029, 3, 4),
        eff_end=date(2029, 4, 29),
        tz="Europe/London",
    )
    c_ldn_ss = evaluate_sessions_conflicts(
        primary_sessions=[ldn_spring_span],
        comparison_sessions=[],
        students_by_section={},
    )
    assert len(c_ldn_ss) == 1
    assert c_ldn_ss[0].conflict_type == "DST_NONEXISTENT_TIME"
    assert c_ldn_ss[0].severity == "blocking"
    assert "2029-03-25" in c_ldn_ss[0].explanation
    assert "Europe/London" in c_ldn_ss[0].explanation

    # 2. Purely nonexistent 01:15-01:45 must NOT silently normalize to 02:15-02:45 BST
    ov_phantom, _, _ = sessions_temporally_overlap(
        day_a="sunday",
        start_a=time(1, 15),
        end_a=time(1, 45),
        eff_start_a=date(2029, 3, 25),
        eff_end_a=date(2029, 3, 25),
        tz_a="Europe/London",
        day_b="sunday",
        start_b=time(1, 15),
        end_b=time(1, 45),
        eff_start_b=date(2029, 3, 25),
        eff_end_b=date(2029, 3, 25),
        tz_b="UTC",
    )
    assert ov_phantom is False

    # 3. Clean sessions ending AT transition (00:00-01:00) & starting AFTER (02:00-03:00)
    ldn_before_sp = _snap(
        course_code="UK202",
        day="sunday",
        start=time(0, 0),
        end=time(1, 0),
        eff_start=date(2029, 3, 4),
        eff_end=date(2029, 4, 29),
        tz="Europe/London",
    )
    ldn_after_sp = _snap(
        course_code="UK203",
        day="sunday",
        start=time(2, 0),
        end=time(3, 0),
        eff_start=date(2029, 3, 4),
        eff_end=date(2029, 4, 29),
        tz="Europe/London",
    )
    assert (
        evaluate_sessions_conflicts(
            primary_sessions=[ldn_before_sp, ldn_after_sp],
            comparison_sessions=[],
            students_by_section={},
        )
        == []
    )

    # 4. Equivalent America/New_York spring-forward (2030-03-10 skips 02:00 EST -> 03:00 EDT)
    ny_span = _snap(
        course_code="US301",
        day="sunday",
        start=time(1, 30),
        end=time(3, 30),
        eff_start=date(2030, 3, 3),
        eff_end=date(2030, 3, 31),
        tz="America/New_York",
    )
    ny_ss = evaluate_sessions_conflicts(
        primary_sessions=[ny_span], comparison_sessions=[], students_by_section={}
    )
    assert len(ny_ss) == 1
    assert ny_ss[0].conflict_type == "DST_NONEXISTENT_TIME"
    assert ny_ss[0].severity == "blocking"
    assert "2030-03-10" in ny_ss[0].explanation
    assert "America/New_York" in ny_ss[0].explanation

    ny_before = _snap(
        course_code="US302",
        day="sunday",
        start=time(1, 0),
        end=time(2, 0),
        eff_start=date(2030, 3, 3),
        eff_end=date(2030, 3, 31),
        tz="America/New_York",
    )
    ny_after = _snap(
        course_code="US303",
        day="sunday",
        start=time(3, 0),
        end=time(4, 0),
        eff_start=date(2030, 3, 3),
        eff_end=date(2030, 3, 31),
        tz="America/New_York",
    )
    assert (
        evaluate_sessions_conflicts(
            primary_sessions=[ny_before, ny_after],
            comparison_sessions=[],
            students_by_section={},
        )
        == []
    )

    # --- FALL-BACK: Europe/London Sunday 2029-10-28 (repeats 01:00-02:00) ---
    # 5. Spanning 00:30-02:30 (endpoints valid, crosses repeated hour)
    ldn_fall_span = _snap(
        course_code="UK204",
        day="sunday",
        start=time(0, 30),
        end=time(2, 30),
        eff_start=date(2029, 9, 30),
        eff_end=date(2029, 11, 25),
        tz="Europe/London",
    )
    c_ldn_fs = evaluate_sessions_conflicts(
        primary_sessions=[ldn_fall_span],
        comparison_sessions=[],
        students_by_section={},
    )
    assert len(c_ldn_fs) == 1
    assert c_ldn_fs[0].conflict_type == "DST_AMBIGUOUS_TIME"
    assert c_ldn_fs[0].severity == "blocking"
    assert "2029-10-28" in c_ldn_fs[0].explanation
    assert "Europe/London" in c_ldn_fs[0].explanation

    # Spanning 00:30-02:30 must detect overlap with BOTH folds (BST 00:15-00:45Z & GMT 01:15-01:45Z)
    for utc_start_t, utc_end_t in ((time(0, 15), time(0, 45)), (time(1, 15), time(1, 45))):
        ov_f, _, _ = sessions_temporally_overlap(
            day_a="sunday",
            start_a=time(0, 30),
            end_a=time(2, 30),
            eff_start_a=date(2029, 10, 28),
            eff_end_a=date(2029, 10, 28),
            tz_a="Europe/London",
            day_b="sunday",
            start_b=utc_start_t,
            end_b=utc_end_t,
            eff_start_b=date(2029, 10, 28),
            eff_end_b=date(2029, 10, 28),
            tz_b="UTC",
        )
        assert ov_f is True

    # Also verify 01:15-01:45 detects fold=0 (00:15-00:45Z) as well as fold=1 (01:15-01:45Z)
    ov_fold0, _, _ = sessions_temporally_overlap(
        day_a="sunday",
        start_a=time(1, 15),
        end_a=time(1, 45),
        eff_start_a=date(2029, 10, 28),
        eff_end_a=date(2029, 10, 28),
        tz_a="Europe/London",
        day_b="sunday",
        start_b=time(0, 15),
        end_b=time(0, 45),
        eff_start_b=date(2029, 10, 28),
        eff_end_b=date(2029, 10, 28),
        tz_b="UTC",
    )
    assert ov_fold0 is True

    # 6. Clean fall-back boundaries (00:00-01:00 and 02:00-03:00 on 2029-10-28):
    #    Valid + exact adjacent non-overlap against 00:15-00:45Z and 01:15-01:45Z
    ldn_before_fb = _snap(
        course_code="UK205",
        day="sunday",
        start=time(0, 0),
        end=time(1, 0),
        eff_start=date(2029, 9, 30),
        eff_end=date(2029, 11, 25),
        tz="Europe/London",
    )
    ldn_after_fb = _snap(
        course_code="UK206",
        day="sunday",
        start=time(2, 0),
        end=time(3, 0),
        eff_start=date(2029, 9, 30),
        eff_end=date(2029, 11, 25),
        tz="Europe/London",
    )
    assert (
        evaluate_sessions_conflicts(
            primary_sessions=[ldn_before_fb, ldn_after_fb],
            comparison_sessions=[],
            students_by_section={},
        )
        == []
    )
    ov_clean_b, _, _ = sessions_temporally_overlap(
        day_a="sunday",
        start_a=time(0, 0),
        end_a=time(1, 0),
        eff_start_a=date(2029, 10, 28),
        eff_end_a=date(2029, 10, 28),
        tz_a="Europe/London",
        day_b="sunday",
        start_b=time(0, 0),
        end_b=time(1, 0),
        eff_start_b=date(2029, 10, 28),
        eff_end_b=date(2029, 10, 28),
        tz_b="UTC",
    )
    assert ov_clean_b is False

    # 7. Equivalent America/New_York fall-back (2029-11-04 repeats 01:00-02:00)
    ny_fall_span = _snap(
        course_code="US304",
        day="sunday",
        start=time(0, 30),
        end=time(2, 30),
        eff_start=date(2029, 10, 7),
        eff_end=date(2029, 11, 25),
        tz="America/New_York",
    )
    ny_fs = evaluate_sessions_conflicts(
        primary_sessions=[ny_fall_span], comparison_sessions=[], students_by_section={}
    )
    assert len(ny_fs) == 1
    assert ny_fs[0].conflict_type == "DST_AMBIGUOUS_TIME"
    assert ny_fs[0].severity == "blocking"
    assert "2029-11-04" in ny_fs[0].explanation
    assert "America/New_York" in ny_fs[0].explanation

    # 8. Non-1-hour DST shift: Australia/Lord_Howe 30-min spring-forward on 2029-10-07
    lh_span = _snap(
        course_code="LH101",
        day="sunday",
        start=time(1, 45),
        end=time(2, 45),
        eff_start=date(2029, 10, 7),
        eff_end=date(2029, 10, 14),
        tz="Australia/Lord_Howe",
    )
    lh_res = evaluate_sessions_conflicts(
        primary_sessions=[lh_span], comparison_sessions=[], students_by_section={}
    )
    assert len(lh_res) == 1
    assert lh_res[0].conflict_type == "DST_NONEXISTENT_TIME"
    assert "2029-10-07" in lh_res[0].explanation
    assert "Australia/Lord_Howe" in lh_res[0].explanation
