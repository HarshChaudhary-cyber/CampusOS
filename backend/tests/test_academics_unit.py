import uuid
from datetime import date

import pytest
from pydantic import ValidationError

from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity
from app.modules.academics.schemas import (
    AcademicTermCreateRequest,
    AcademicYearCreateRequest,
    CourseCreateRequest,
    CurriculumCreateRequest,
    ProgramCreateRequest,
)
from app.modules.access.catalog import ACADEMIC_ROLE_PERMISSION_MATRIX, PERMISSION_CATALOG
from app.modules.access.evaluator import (
    ResourceTarget,
    evaluate_institutional_authorization,
    resolve_institutional_scope_filter,
)


def test_academic_schema_validations_reject_invalid_ranges_and_values() -> None:
    with pytest.raises(ValidationError):
        AcademicYearCreateRequest(
            name="Invalid Year",
            code="AY-2027",
            start_date=date(2028, 5, 1),
            end_date=date(2027, 8, 1),
        )

    valid_year = AcademicYearCreateRequest(
        name="2027-2028 Academic Year",
        code="AY-2027",
        start_date=date(2027, 8, 1),
        end_date=date(2028, 5, 31),
    )
    assert valid_year.code == "AY-2027"
    assert valid_year.name == "2027-2028 Academic Year"

    with pytest.raises(ValidationError):
        AcademicTermCreateRequest(
            academic_year_id=uuid.uuid4(),
            name="Term 1",
            code="SEM1",
            start_date=date(2027, 12, 20),
            end_date=date(2027, 12, 20),
        )

    with pytest.raises(ValidationError):
        ProgramCreateRequest(
            department_id=uuid.uuid4(),
            name="B.Tech CSE",
            code="BTCSE",
            degree_type="undergraduate",
            duration_semesters=0,
        )

    with pytest.raises(ValidationError):
        CourseCreateRequest(
            department_id=uuid.uuid4(),
            code="CS101",
            title="Algorithms",
            credits=0,
            course_type="core",
        )

    valid_course = CourseCreateRequest(
        department_id=uuid.uuid4(),
        code="CS499",
        title="Capstone Research",
        credits=40,
        course_type="project",
    )
    assert valid_course.credits == 40

    with pytest.raises(ValidationError):
        CourseCreateRequest(
            department_id=uuid.uuid4(),
            code="CS500",
            title="Excess Credits",
            credits=40.5,
            course_type="project",
        )

    with pytest.raises(ValidationError):
        CurriculumCreateRequest(
            program_id=uuid.uuid4(),
            course_id=uuid.uuid4(),
            semester_number=17,
            course_category="core",
        )


def test_academic_permission_catalog_and_role_matrix() -> None:
    perm_keys = {p.code for p in PERMISSION_CATALOG}
    expected_academic = {
        "academic.structure.view",
        "academic.year.manage",
        "academic.term.manage",
        "academic.program.view",
        "academic.program.manage",
        "academic.course.view",
        "academic.course.manage",
        "academic.curriculum.view",
        "academic.curriculum.manage",
    }
    assert expected_academic.issubset(perm_keys)
    assert set(ACADEMIC_ROLE_PERMISSION_MATRIX[RoleKey.UNIVERSITY_ADMIN]) == expected_academic
    assert set(ACADEMIC_ROLE_PERMISSION_MATRIX[RoleKey.REGISTRAR]) == expected_academic
    assert "academic.year.manage" not in ACADEMIC_ROLE_PERMISSION_MATRIX[RoleKey.DEPARTMENT_HEAD]
    assert "academic.term.manage" not in ACADEMIC_ROLE_PERMISSION_MATRIX[RoleKey.DEPARTMENT_HEAD]
    assert set(ACADEMIC_ROLE_PERMISSION_MATRIX[RoleKey.FACULTY]) == {
        "academic.structure.view",
        "academic.program.view",
        "academic.course.view",
        "academic.curriculum.view",
    }
    assert RoleKey.STUDENT not in ACADEMIC_ROLE_PERMISSION_MATRIX
    assert RoleKey.PLATFORM_SUPER_ADMIN not in ACADEMIC_ROLE_PERMISSION_MATRIX


def test_academic_department_scope_and_role_authorization() -> None:
    uid = uuid.uuid4()
    tid = uuid.uuid4()
    other_tid = uuid.uuid4()
    dept_cse = uuid.uuid4()
    dept_ece = uuid.uuid4()

    hod = UserIdentity(
        user_id=uid,
        tenant_id=tid,
        email="hod.cse@alpha.edu",
        roles=(
            RoleBinding(
                role=RoleKey.DEPARTMENT_HEAD,
                scope_type=PermissionScope.DEPARTMENT,
                scope_id=dept_cse,
            ),
        ),
        membership_status="active",
    )
    # HOD can view institutional academic calendar and manage assigned CSE department only
    assert evaluate_institutional_authorization(
        identity=hod,
        permission="academic.structure.view",
        target=ResourceTarget(tenant_id=tid),
    ).allowed
    assert evaluate_institutional_authorization(
        identity=hod,
        permission="academic.program.manage",
        target=ResourceTarget(tenant_id=tid, department_id=dept_cse),
    ).allowed
    assert evaluate_institutional_authorization(
        identity=hod,
        permission="academic.curriculum.manage",
        target=ResourceTarget(tenant_id=tid, department_id=dept_cse),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=hod,
        permission="academic.program.manage",
        target=ResourceTarget(tenant_id=tid, department_id=dept_ece),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=hod,
        permission="academic.year.manage",
        target=ResourceTarget(tenant_id=tid),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=hod,
        permission="academic.course.manage",
        target=ResourceTarget(tenant_id=other_tid, department_id=dept_cse),
    ).allowed

    # Faculty is strictly read-only on academic catalog
    faculty = UserIdentity(
        user_id=uid,
        tenant_id=tid,
        email="faculty@alpha.edu",
        roles=(
            RoleBinding(
                role=RoleKey.FACULTY,
                scope_type=PermissionScope.DEPARTMENT,
                scope_id=dept_cse,
            ),
        ),
        membership_status="active",
    )
    assert evaluate_institutional_authorization(
        identity=faculty,
        permission="academic.course.view",
        target=ResourceTarget(tenant_id=tid, department_id=dept_cse),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=faculty,
        permission="academic.course.manage",
        target=ResourceTarget(tenant_id=tid, department_id=dept_cse),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=faculty,
        permission="academic.course.view",
        target=ResourceTarget(tenant_id=tid, department_id=dept_ece),
    ).allowed

    # Student is denied staff academic management/catalog endpoints
    student = UserIdentity(
        user_id=uid,
        tenant_id=tid,
        email="student@alpha.edu",
        roles=(
            RoleBinding(
                role=RoleKey.STUDENT,
                scope_type=PermissionScope.SELF,
                scope_id=uid,
            ),
        ),
        membership_status="active",
    )
    assert not evaluate_institutional_authorization(
        identity=student,
        permission="academic.structure.view",
        target=ResourceTarget(tenant_id=tid),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=student,
        permission="academic.program.view",
        target=ResourceTarget(tenant_id=tid),
    ).allowed

    # SQL scope pushdown resolver matches evaluator rules
    hod_scope = resolve_institutional_scope_filter(
        identity=hod,
        permission="academic.program.view",
    )
    assert hod_scope.has_access is True
    assert hod_scope.institution_wide is False
    assert hod_scope.department_ids == frozenset({dept_cse})

    student_scope = resolve_institutional_scope_filter(
        identity=student,
        permission="academic.program.view",
    )
    assert student_scope.has_access is False

    course_faculty = UserIdentity(
        user_id=uid,
        tenant_id=tid,
        email="adjunct@alpha.edu",
        roles=(
            RoleBinding(
                role=RoleKey.FACULTY,
                scope_type=PermissionScope.COURSE,
                scope_id=uuid.UUID("11111111-1111-1111-1111-111111111111"),
            ),
        ),
        membership_status="active",
    )
    cf_prog_scope = resolve_institutional_scope_filter(
        identity=course_faculty,
        permission="academic.program.view",
    )
    assert cf_prog_scope.department_ids == frozenset()
    cf_course_scope = resolve_institutional_scope_filter(
        identity=course_faculty,
        permission="academic.course.view",
    )
    assert cf_course_scope.has_access is True
    assert len(cf_course_scope.course_ids) == 1
