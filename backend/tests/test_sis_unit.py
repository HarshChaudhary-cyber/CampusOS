from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity
from app.modules.access.catalog import PERM_BY_CODE, ROLE_PERMISSION_MATRIX, SIS_PERMISSION_CATALOG
from app.modules.access.evaluator import (
    ResourceTarget,
    evaluate_institutional_authorization,
    resolve_institutional_scope_filter,
)
from app.modules.sis.schemas import (
    StudentAcademicUpdateRequest,
    StudentConvertRequest,
    StudentUpdateRequest,
)
from app.modules.sis.service import _ALLOWED_STUDENT_TRANSITIONS


def _identity(
    role: RoleKey,
    *,
    scope: PermissionScope,
    scope_id=None,
    tenant_id=None,
) -> UserIdentity:
    tid = tenant_id or uuid4()
    return UserIdentity(
        user_id=uuid4(),
        tenant_id=tid,
        email="staff@campusos.edu",
        roles=(RoleBinding(role=role, scope_type=scope, scope_id=scope_id),),
        mfa_verified=True,
        membership_id=uuid4(),
        membership_status="active",
        permissions=frozenset(ROLE_PERMISSION_MATRIX[role]),
    )


def test_sis_dto_validation_normalization_and_mass_assignment_blocking() -> None:
    req = StudentConvertRequest(
        application_id=uuid4(),
        preferred_name="  Ananya R.  ",
        institutional_email="  Ananya.R@Alpha.EDU ",
    )
    assert req.institutional_email == "ananya.r@alpha.edu"

    # Reject extra immutable attributes on convert/update
    with pytest.raises(ValidationError):
        StudentConvertRequest.model_validate(
            {
                "application_id": str(uuid4()),
                "student_number": "STU-FAKE-999999",
            }
        )
    with pytest.raises(ValidationError):
        StudentUpdateRequest.model_validate(
            {
                "preferred_name": "Updated",
                "student_number": "STU-HACKED-000001",
            }
        )
    with pytest.raises(ValidationError):
        StudentUpdateRequest.model_validate(
            {
                "tenant_id": str(uuid4()),
            }
        )

    # Phone & email validation
    upd = StudentUpdateRequest(
        institutional_email="student.new@alpha.edu",
        phone_number="+91 98765-43210",
        emergency_contact_phone="9876500000",
        status="on_leave",
    )
    assert upd.phone_number == "+919876543210"
    assert upd.emergency_contact_phone == "9876500000"

    with pytest.raises(ValidationError, match="Invalid institutional email"):
        StudentUpdateRequest(institutional_email="not-an-email")

    with pytest.raises(ValidationError, match="Invalid phone number"):
        StudentUpdateRequest(phone_number="abc-invalid")

    assoc_req = StudentAcademicUpdateRequest(academic_status="deferred", cohort_label="2027")
    assert assoc_req.academic_status == "deferred"


def test_sis_permission_catalog_and_scoped_authorization() -> None:
    perm_codes = {p.code for p in SIS_PERMISSION_CATALOG}
    assert perm_codes == {
        "sis.student.view",
        "sis.student.convert",
        "sis.student.manage",
        "sis.academic.view",
        "sis.academic.manage",
    }
    for code in perm_codes:
        assert code in PERM_BY_CODE

    tenant_id = uuid4()
    dept_cs = uuid4()
    dept_me = uuid4()

    registrar = _identity(RoleKey.REGISTRAR, scope=PermissionScope.INSTITUTION, tenant_id=tenant_id)
    assert evaluate_institutional_authorization(
        identity=registrar,
        permission="sis.student.convert",
        target=ResourceTarget(tenant_id=tenant_id, department_id=dept_me),
    ).allowed
    assert resolve_institutional_scope_filter(
        identity=registrar, permission="sis.student.view"
    ).institution_wide

    hod_cs = _identity(
        RoleKey.DEPARTMENT_HEAD,
        scope=PermissionScope.DEPARTMENT,
        scope_id=dept_cs,
        tenant_id=tenant_id,
    )
    assert evaluate_institutional_authorization(
        identity=hod_cs,
        permission="sis.student.convert",
        target=ResourceTarget(tenant_id=tenant_id, department_id=dept_cs),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=hod_cs,
        permission="sis.student.convert",
        target=ResourceTarget(tenant_id=tenant_id, department_id=dept_me),
    ).allowed
    hod_filter = resolve_institutional_scope_filter(identity=hod_cs, permission="sis.student.view")
    assert hod_filter.has_access
    assert not hod_filter.institution_wide
    assert hod_filter.department_ids == frozenset({dept_cs})

    # Students and faculty must NOT access institution-wide SIS directory or conversion
    student = _identity(
        RoleKey.STUDENT,
        scope=PermissionScope.SELF,
        scope_id=uuid4(),
        tenant_id=tenant_id,
    )
    faculty = _identity(
        RoleKey.FACULTY,
        scope=PermissionScope.COURSE,
        scope_id=uuid4(),
        tenant_id=tenant_id,
    )
    for blocked in (student, faculty):
        for perm in perm_codes:
            assert not evaluate_institutional_authorization(
                identity=blocked,
                permission=perm,
                target=ResourceTarget(tenant_id=tenant_id, department_id=dept_cs),
            ).allowed
        assert not resolve_institutional_scope_filter(
            identity=blocked, permission="sis.student.view"
        ).has_access


def test_student_status_transition_matrix() -> None:
    assert "on_leave" in _ALLOWED_STUDENT_TRANSITIONS["enrolled"]
    assert "graduated" in _ALLOWED_STUDENT_TRANSITIONS["enrolled"]
    assert "enrolled" in _ALLOWED_STUDENT_TRANSITIONS["on_leave"]
    assert "enrolled" not in _ALLOWED_STUDENT_TRANSITIONS["graduated"]
    assert "enrolled" not in _ALLOWED_STUDENT_TRANSITIONS["withdrawn"]
