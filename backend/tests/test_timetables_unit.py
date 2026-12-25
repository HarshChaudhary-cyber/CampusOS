from datetime import date, time
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity
from app.modules.academics.conflict_service import (
    SessionSnapshot,
    dates_overlap,
    evaluate_sessions_conflicts,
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
