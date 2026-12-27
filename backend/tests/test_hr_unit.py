from datetime import date
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity
from app.modules.access.catalog import HR_PERMISSION_CATALOG, ROLE_PERMISSION_MATRIX
from app.modules.access.evaluator import (
    ResourceTarget,
    evaluate_institutional_authorization,
    resolve_institutional_scope_filter,
)
from app.modules.hr.schemas import (
    EmployeeCreateRequest,
    EmployeeStatusTransitionRequest,
    FacultyProfileCreateRequest,
    FacultyProfileInlineInput,
)


def _identity(
    role: RoleKey,
    *,
    scope: PermissionScope,
    tenant_id: object | None = None,
    scope_id: object | None = None,
) -> UserIdentity:
    tid = tenant_id or uuid4()
    return UserIdentity(
        user_id=uuid4(),
        tenant_id=tid,  # type: ignore[arg-type]
        email=f"{role.value}@alpha.edu",
        roles=(RoleBinding(role=role, scope_type=scope, scope_id=scope_id),),  # type: ignore[arg-type]
        membership_id=uuid4(),
        membership_status="active",
        permissions=frozenset(ROLE_PERMISSION_MATRIX[role]),
    )


def test_hr_permission_catalog_and_role_matrix() -> None:
    expected = {
        "hr.employee.view",
        "hr.employee.create",
        "hr.employee.manage",
        "hr.employee.status.manage",
        "hr.employee.history.view",
        "hr.faculty.view",
        "hr.faculty.manage",
        "hr.department.assignment.manage",
        "hr.report.view",
        "hr.self.view",
    }
    assert expected <= {p.code for p in HR_PERMISSION_CATALOG}

    # HR Officer & University Admin hold institutional HR permissions (not self-service student)
    for role in (RoleKey.HR_STAFF, RoleKey.UNIVERSITY_ADMIN):
        perms = set(ROLE_PERMISSION_MATRIX[role])
        assert expected - {"hr.self.view"} <= perms

    # Department Head has dept-scoped views, history, faculty management, and reports
    hod_perms = {c for c in ROLE_PERMISSION_MATRIX[RoleKey.DEPARTMENT_HEAD] if c.startswith("hr.")}
    assert hod_perms == {
        "hr.employee.view",
        "hr.employee.history.view",
        "hr.faculty.view",
        "hr.faculty.manage",
        "hr.report.view",
    }

    # Registrar has read-only faculty eligibility view ONLY (no private employee directory)
    reg_perms = {c for c in ROLE_PERMISSION_MATRIX[RoleKey.REGISTRAR] if c.startswith("hr.")}
    assert reg_perms == {"hr.faculty.view"}

    # Faculty holds ONLY hr.self.view
    fac_perms = {c for c in ROLE_PERMISSION_MATRIX[RoleKey.FACULTY] if c.startswith("hr.")}
    assert fac_perms == {"hr.self.view"}

    # Student, Finance, Exam Controller hold zero HR permissions
    for blocked in (RoleKey.STUDENT, RoleKey.FINANCE_STAFF, RoleKey.EXAM_CONTROLLER):
        assert not any(c.startswith("hr.") for c in ROLE_PERMISSION_MATRIX[blocked])


def test_hr_scope_enforcement_for_hod_and_faculty() -> None:
    tenant_id = uuid4()
    dept_cs = uuid4()
    dept_me = uuid4()
    hod = _identity(
        RoleKey.DEPARTMENT_HEAD,
        scope=PermissionScope.DEPARTMENT,
        tenant_id=tenant_id,
        scope_id=dept_cs,
    )

    cs_decision = evaluate_institutional_authorization(
        identity=hod,
        permission="hr.faculty.manage",
        target=ResourceTarget(tenant_id=tenant_id, department_id=dept_cs),
    )
    assert cs_decision.allowed is True

    me_decision = evaluate_institutional_authorization(
        identity=hod,
        permission="hr.faculty.manage",
        target=ResourceTarget(tenant_id=tenant_id, department_id=dept_me),
    )
    assert me_decision.allowed is False

    hod_scope = resolve_institutional_scope_filter(identity=hod, permission="hr.employee.view")
    assert hod_scope.has_access is True
    assert hod_scope.institution_wide is False
    assert hod_scope.department_ids == frozenset({dept_cs})

    fac = _identity(
        RoleKey.FACULTY,
        scope=PermissionScope.DEPARTMENT,
        tenant_id=tenant_id,
        scope_id=dept_cs,
    )
    assert (
        resolve_institutional_scope_filter(identity=fac, permission="hr.employee.view").has_access
        is False
    )
    assert (
        resolve_institutional_scope_filter(identity=fac, permission="hr.self.view").has_access
        is True
    )


def test_hr_schema_validation_rules() -> None:
    # Unlinked staff employee creation without login account succeeds cleanly
    unlinked = EmployeeCreateRequest(
        department_id=uuid4(),
        full_name="  Ramesh   Kumar  ",
        employee_type="technical",
        employment_status="active",
        employment_type="permanent",
        designation="Senior Lab Technician",
        job_title="Network & Systems Technician",
        work_email="  Ramesh.Kumar@Alpha.EDU ",
        joining_date=date(2026, 7, 1),
    )
    assert unlinked.user_id is None
    assert unlinked.full_name == "Ramesh Kumar"
    assert unlinked.work_email == "ramesh.kumar@alpha.edu"

    # Non-faculty employee cannot include a faculty_profile
    with pytest.raises(ValidationError):
        EmployeeCreateRequest(
            department_id=uuid4(),
            full_name="Admin Clerk",
            employee_type="administrative",
            designation="Coordinator",
            job_title="Admin Coordinator",
            joining_date=date(2026, 7, 1),
            faculty_profile=FacultyProfileInlineInput(academic_rank="lecturer"),
        )

    # Draft faculty cannot initialize with active faculty_status
    with pytest.raises(ValidationError):
        EmployeeCreateRequest(
            department_id=uuid4(),
            full_name="Dr. Draft",
            employee_type="faculty",
            employment_status="draft",
            designation="Lecturer",
            job_title="Lecturer",
            joining_date=date(2026, 7, 1),
            faculty_profile=FacultyProfileInlineInput(
                academic_rank="lecturer", faculty_status="active"
            ),
        )

    # Status transition reason rejects blank/short values
    with pytest.raises(ValidationError):
        EmployeeStatusTransitionRequest(target_status="terminated", reason="   no  ")

    # Non-active faculty profile cannot claim teaching eligibility
    with pytest.raises(ValidationError):
        FacultyProfileInlineInput(faculty_status="inactive", is_eligible_for_teaching=True)
    with pytest.raises(ValidationError):
        FacultyProfileCreateRequest(
            employee_id=uuid4(), faculty_status="on_leave", is_eligible_for_teaching=True
        )
    # Inactive faculty profile without explicit flag safely defaults eligibility to False
    inactive_inline = FacultyProfileInlineInput(faculty_status="inactive")
    assert inactive_inline.is_eligible_for_teaching is False
