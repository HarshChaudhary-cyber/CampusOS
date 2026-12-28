"""Unit tests for Student Services & Support Management (`CAMPUSOS-020`)."""

from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError

from app.core.errors import CampusOSError
from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity
from app.modules.access.catalog import (
    PERMISSION_CATALOG,
    ROLE_PERMISSION_MATRIX,
    STUDENT_SERVICES_PERMISSION_CATALOG,
)
from app.modules.access.evaluator import (
    ResourceTarget,
    evaluate_institutional_authorization,
    resolve_institutional_scope_filter,
)
from app.modules.student_services.schemas import (
    CategoryCreateRequest,
    RequestAssignRequest,
    RequestTransitionRequest,
    StaffMessageCreateRequest,
    StudentMessageCreateRequest,
    StudentReopenRequest,
    StudentRequestCreateRequest,
    StudentServicesSummaryResponse,
)
from app.modules.student_services.service import _ALLOWED_STAFF_TRANSITIONS, raise_service_conflict


def _identity(
    role: RoleKey,
    *,
    scope: PermissionScope,
    tenant_id: object | None = None,
    scope_id: object | None = None,
    user_id: object | None = None,
) -> UserIdentity:
    uid = user_id or uuid4()
    tid = tenant_id or uuid4()
    return UserIdentity(
        user_id=uid,  # type: ignore[arg-type]
        tenant_id=tid,  # type: ignore[arg-type]
        email=f"{role.value}@alpha.edu",
        roles=(RoleBinding(role=role, scope_type=scope, scope_id=scope_id),),  # type: ignore[arg-type]
        membership_id=uuid4(),
        membership_status="active",
        permissions=frozenset(ROLE_PERMISSION_MATRIX[role]),
    )


def test_student_services_permission_catalog_and_role_matrix() -> None:
    expected = {
        "student_service.category.view",
        "student_service.category.manage",
        "student_service.self.view",
        "student_service.self.create",
        "student_service.self.update",
        "student_service.request.view",
        "student_service.request.assign",
        "student_service.request.manage",
        "student_service.request.respond",
        "student_service.request.internal_note",
        "student_service.report.view",
    }
    assert {p.code for p in STUDENT_SERVICES_PERMISSION_CATALOG} == expected
    assert expected <= {p.code for p in PERMISSION_CATALOG}

    assert {
        p
        for p in ROLE_PERMISSION_MATRIX[RoleKey.STUDENT_SUPPORT_STAFF]
        if p.startswith("student_service.")
    } == (
        expected
        - {
            "student_service.self.view",
            "student_service.self.create",
            "student_service.self.update",
        }
    )
    assert {
        p
        for p in ROLE_PERMISSION_MATRIX[RoleKey.UNIVERSITY_ADMIN]
        if p.startswith("student_service.")
    } == (
        expected
        - {
            "student_service.self.view",
            "student_service.self.create",
            "student_service.self.update",
        }
    )
    assert {
        p
        for p in ROLE_PERMISSION_MATRIX[RoleKey.DEPARTMENT_HEAD]
        if p.startswith("student_service.")
    } == (
        expected
        - {
            "student_service.category.manage",
            "student_service.self.view",
            "student_service.self.create",
            "student_service.self.update",
        }
    )
    assert {
        p for p in ROLE_PERMISSION_MATRIX[RoleKey.REGISTRAR] if p.startswith("student_service.")
    } == {
        "student_service.category.view",
        "student_service.request.view",
        "student_service.report.view",
    }
    assert {
        p for p in ROLE_PERMISSION_MATRIX[RoleKey.STUDENT] if p.startswith("student_service.")
    } == {
        "student_service.category.view",
        "student_service.self.view",
        "student_service.self.create",
        "student_service.self.update",
    }
    assert {
        p for p in ROLE_PERMISSION_MATRIX[RoleKey.FACULTY] if p.startswith("student_service.")
    } == {"student_service.category.view"}

    for unrelated in (
        RoleKey.LIBRARIAN,
        RoleKey.HR_STAFF,
        RoleKey.FINANCE_STAFF,
        RoleKey.MAINTENANCE_STAFF,
        RoleKey.PLACEMENT_STAFF,
        RoleKey.EXAM_CONTROLLER,
    ):
        perms_for_role = {
            p for p in ROLE_PERMISSION_MATRIX[unrelated] if p.startswith("student_service.")
        }
        assert perms_for_role == set()


def test_student_services_rbac_and_department_scope_evaluation() -> None:
    tid = uuid4()
    dept_cs = uuid4()
    dept_me = uuid4()

    stu_uid = uuid4()
    student = _identity(
        RoleKey.STUDENT,
        scope=PermissionScope.SELF,
        tenant_id=tid,
        scope_id=stu_uid,
        user_id=stu_uid,
    )
    hod_cs = _identity(
        RoleKey.DEPARTMENT_HEAD, scope=PermissionScope.DEPARTMENT, tenant_id=tid, scope_id=dept_cs
    )
    support = _identity(
        RoleKey.STUDENT_SUPPORT_STAFF, scope=PermissionScope.INSTITUTION, tenant_id=tid
    )

    assert evaluate_institutional_authorization(
        identity=student,
        permission="student_service.category.view",
        target=ResourceTarget(tenant_id=tid),
    ).allowed
    assert evaluate_institutional_authorization(
        identity=student,
        permission="student_service.self.create",
        target=ResourceTarget(tenant_id=tid, owner_user_id=student.user_id),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=student,
        permission="student_service.request.internal_note",
        target=ResourceTarget(tenant_id=tid),
    ).allowed

    # HOD sees and manages CS requests, not ME or central (department_id=None) requests
    assert evaluate_institutional_authorization(
        identity=hod_cs,
        permission="student_service.request.manage",
        target=ResourceTarget(tenant_id=tid, department_id=dept_cs),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=hod_cs,
        permission="student_service.request.manage",
        target=ResourceTarget(tenant_id=tid, department_id=dept_me),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=hod_cs,
        permission="student_service.request.manage",
        target=ResourceTarget(tenant_id=tid, department_id=None),
    ).allowed

    # Support staff at institution scope can view/manage central and departmental requests
    assert evaluate_institutional_authorization(
        identity=support,
        permission="student_service.request.internal_note",
        target=ResourceTarget(tenant_id=tid, department_id=None),
    ).allowed

    hod_scope = resolve_institutional_scope_filter(
        identity=hod_cs, permission="student_service.request.view"
    )
    assert hod_scope.has_access
    assert not hod_scope.institution_wide
    assert hod_scope.department_ids == frozenset({dept_cs})


def test_student_services_dto_validation_and_priority_caps() -> None:
    cat = CategoryCreateRequest(
        code="bonafide_cert",
        name="  Bonafide   Certificate ",
        description="Official enrollment verification letter",
        default_priority="normal",
    )
    assert cat.code == "BONAFIDE_CERT"
    assert cat.name == "Bonafide Certificate"

    with pytest.raises(ValidationError):
        CategoryCreateRequest(code="bad code!", name="Invalid")

    # Students cannot request urgent priority
    with pytest.raises(ValidationError):
        StudentRequestCreateRequest(
            category_id=uuid4(),
            subject="Need urgent help",
            description="Detailed explanation of issue exceeding ten characters.",
            priority="urgent",  # type: ignore[arg-type]
        )

    valid_stu = StudentRequestCreateRequest(
        category_id=uuid4(),
        subject="  Transcript copy request  ",
        description="Please issue an official transcript for internship verification.",
        priority="high",
    )
    assert valid_stu.subject == "Transcript copy request"
    assert valid_stu.priority == "high"

    with pytest.raises(ValidationError):
        StudentMessageCreateRequest(body="   ")

    with pytest.raises(ValidationError):
        StudentReopenRequest(reason="ok")

    staff_msg = StaffMessageCreateRequest(
        visibility="internal_note", body="Verified with registrar."
    )
    assert staff_msg.visibility == "internal_note"

    with pytest.raises(ValidationError):
        RequestAssignRequest(reason="no")

    with pytest.raises(ValidationError):
        RequestTransitionRequest(target_status="submitted")  # type: ignore[arg-type]

    tr = RequestTransitionRequest(
        target_status="waiting_for_student",
        reason="  Internal escalation check  ",
        student_visible_reason="  Please upload latest transcript.  ",
    )
    assert tr.reason == "Internal escalation check"
    assert tr.student_visible_reason == "Please upload latest transcript."

    summary = StudentServicesSummaryResponse(
        total_requests=0,
        submitted_count=0,
        triaged_count=0,
        in_progress_count=0,
        waiting_for_student_count=0,
        resolved_count=0,
        closed_count=0,
        withdrawn_count=0,
        cancelled_count=0,
        unassigned_active_count=0,
        urgent_active_count=0,
        active_categories_count=0,
        category_breakdown=[],
    )
    assert summary.total_requests == 0


def test_staff_transition_matrix_and_conflict_translation() -> None:
    assert "triaged" in _ALLOWED_STAFF_TRANSITIONS["submitted"]
    assert "resolved" in _ALLOWED_STAFF_TRANSITIONS["in_progress"]
    assert _ALLOWED_STAFF_TRANSITIONS["closed"] == frozenset()
    assert _ALLOWED_STAFF_TRANSITIONS["withdrawn"] == frozenset()
    assert _ALLOWED_STAFF_TRANSITIONS["cancelled"] == frozenset()

    class _FakeOrig(Exception):
        def __init__(self, msg: str, *, constraint: str = "", sqlstate: str = "P0001") -> None:
            super().__init__(msg)
            self.constraint_name = constraint
            self.sqlstate = sqlstate

    dup = DBAPIError(
        "INSERT ...",
        {},
        _FakeOrig("duplicate key", constraint="uq_ssvc_cat_tenant_code", sqlstate="23505"),
    )
    with pytest.raises(CampusOSError) as ei:
        raise_service_conflict(dup, fallback_detail="fallback")
    assert ei.value.code == "STUDENT_SERVICE_DUPLICATE_CATEGORY"
    assert ei.value.status_code == 409

    for marker in (
        "STUDENT_SERVICE_ASSIGNEE_PERMISSION_DENIED",
        "STUDENT_SERVICE_CATEGORY_INACTIVE",
        "STUDENT_SERVICE_INVALID_TRANSITION",
        "STUDENT_SERVICE_INTERNAL_NOTE_FORBIDDEN",
        "STUDENT_SERVICE_ACTOR_REQUIRED",
        "STUDENT_SERVICE_ACTOR_MISMATCH",
        "STUDENT_SERVICE_INVALID_ACTOR_MEMBERSHIP",
        "STUDENT_SERVICE_ACTOR_PERMISSION_DENIED",
        "STUDENT_SERVICE_INVALID_STUDENT_TRANSITION",
        "STUDENT_SERVICE_PRIORITY_FORBIDDEN",
        "STUDENT_SERVICE_ASSIGN_PERMISSION_DENIED",
    ):
        err = DBAPIError("UPDATE ...", {}, _FakeOrig(f"{marker}: detail"))
        with pytest.raises(CampusOSError) as m_err:
            raise_service_conflict(err, fallback_detail="fallback")
        assert m_err.value.code == marker
