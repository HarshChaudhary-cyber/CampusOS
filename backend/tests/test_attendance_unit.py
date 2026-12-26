from datetime import date
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity
from app.modules.access.catalog import (
    ATTENDANCE_PERMISSION_CATALOG,
    ATTENDANCE_ROLE_PERMISSION_MATRIX,
    PERM_BY_CODE,
    ROLE_PERMISSION_MATRIX,
)
from app.modules.attendance.schemas import (
    AttendanceCorrectionRequest,
    AttendanceRecordsUpsertRequest,
    AttendanceReopenRequest,
    AttendanceSessionCreateRequest,
)
from app.modules.attendance.service import (
    _compute_attendance_rate,
    _has_non_faculty_oversight,
    _oversight_scope_breakdown,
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
        email="user@alpha.edu",
        roles=(RoleBinding(role=role, scope_type=scope, scope_id=scope_id),),
        mfa_verified=True,
        membership_id=uuid4(),
        membership_status="active",
        permissions=frozenset(ROLE_PERMISSION_MATRIX[role]),
    )


def test_attendance_permissions_catalog_and_role_matrix() -> None:
    expected_codes = {
        "attendance.session.view",
        "attendance.session.create",
        "attendance.record.mark",
        "attendance.session.submit",
        "attendance.session.lock",
        "attendance.record.correct",
        "attendance.report.view",
        "attendance.self.view",
    }
    assert {p.code for p in ATTENDANCE_PERMISSION_CATALOG} == expected_codes
    for code in expected_codes:
        assert code in PERM_BY_CODE

    for rk in (RoleKey.UNIVERSITY_ADMIN, RoleKey.REGISTRAR, RoleKey.DEPARTMENT_HEAD):
        assert set(ATTENDANCE_ROLE_PERMISSION_MATRIX[rk]) == expected_codes - {
            "attendance.self.view"
        }

    # Faculty can view/create/mark/submit/report but never lock or rewrite locked sessions.
    faculty_perms = set(ROLE_PERMISSION_MATRIX[RoleKey.FACULTY])
    assert {
        "attendance.session.view",
        "attendance.session.create",
        "attendance.record.mark",
        "attendance.session.submit",
        "attendance.report.view",
    }.issubset(faculty_perms)
    assert "attendance.session.lock" not in faculty_perms
    assert "attendance.record.correct" not in faculty_perms

    # Student self view only.
    student_perms = set(ROLE_PERMISSION_MATRIX[RoleKey.STUDENT])
    assert "attendance.self.view" in student_perms
    assert "attendance.session.view" not in student_perms
    assert "attendance.record.mark" not in student_perms


def test_faculty_vs_oversight_scope_isolation() -> None:
    dept_cs = uuid4()
    dept_me = uuid4()
    course_cs = uuid4()

    fac_dept = _identity(RoleKey.FACULTY, scope=PermissionScope.DEPARTMENT, scope_id=dept_cs)
    hod_cs = _identity(RoleKey.DEPARTMENT_HEAD, scope=PermissionScope.DEPARTMENT, scope_id=dept_cs)
    registrar = _identity(RoleKey.REGISTRAR, scope=PermissionScope.INSTITUTION)

    assert not _has_non_faculty_oversight(
        identity=fac_dept,
        permission="attendance.session.view",
        department_id=dept_cs,
        course_id=course_cs,
    )
    assert _has_non_faculty_oversight(
        identity=hod_cs,
        permission="attendance.session.view",
        department_id=dept_cs,
        course_id=course_cs,
    )
    assert not _has_non_faculty_oversight(
        identity=hod_cs,
        permission="attendance.session.view",
        department_id=dept_me,
        course_id=course_cs,
    )
    assert _has_non_faculty_oversight(
        identity=registrar,
        permission="attendance.record.correct",
        department_id=dept_me,
        course_id=course_cs,
    )

    o_inst, o_depts, o_courses, f_inst, f_depts, f_courses = _oversight_scope_breakdown(
        identity=fac_dept,
        permission="attendance.session.view",
    )
    assert o_inst is False and not o_depts and not o_courses
    assert f_inst is False and f_depts == {dept_cs} and not f_courses


def test_attendance_schema_validation_and_rate_calculation() -> None:
    sid = uuid4()
    with pytest.raises(ValidationError):
        AttendanceSessionCreateRequest(
            timetable_session_id=uuid4(),
            occurrence_date=date(2029, 9, 3),
            extra_field="blocked",  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError, match="Duplicate student_id"):
        AttendanceRecordsUpsertRequest(
            records=[
                {"student_id": sid, "status": "present"},
                {"student_id": sid, "status": "late"},
            ]
        )

    with pytest.raises(ValidationError, match="at least 5 non-space characters"):
        AttendanceReopenRequest(reason="   no  ")

    with pytest.raises(ValidationError, match="Duplicate student_id"):
        AttendanceCorrectionRequest(
            reason="Medical leave note verified",
            corrections=[
                {"student_id": sid, "status": "excused"},
                {"student_id": sid, "status": "absent"},
            ],
        )

    assert (
        _compute_attendance_rate(present_count=0, late_count=0, excused_count=0, total_marked=0)
        is None
    )
    assert (
        _compute_attendance_rate(present_count=3, late_count=1, excused_count=0, total_marked=5)
        == 80.0
    )
