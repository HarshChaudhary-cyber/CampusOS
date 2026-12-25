from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.core.errors import CampusOSError
from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity
from app.modules.academics.offerings_service import (
    _ALLOWED_OFFERING_TRANSITIONS,
    _raise_offerings_conflict,
)
from app.modules.academics.schemas import (
    CourseOfferingCreateRequest,
    CourseOfferingLifecycleRequest,
    CourseOfferingUpdateRequest,
    CourseRegistrationCreateRequest,
    CourseRegistrationDropRequest,
    CourseRegistrationItem,
    CourseSectionCreateRequest,
    CourseSectionUpdateRequest,
)
from app.modules.access.catalog import (
    ACADEMIC_REGISTRATION_PERMISSION_CATALOG,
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


def test_offerings_and_registration_dto_validation_and_mass_assignment() -> None:
    req = CourseOfferingCreateRequest(
        course_id=uuid4(),
        academic_term_id=uuid4(),
        program_id=uuid4(),
        notes="  Core CSE cohort  ",
    )
    assert req.notes == "  Core CSE cohort  "

    with pytest.raises(ValidationError):
        CourseOfferingCreateRequest.model_validate(
            {
                "course_id": str(uuid4()),
                "academic_term_id": str(uuid4()),
                "department_id": str(uuid4()),
            }
        )
    with pytest.raises(ValidationError):
        CourseOfferingUpdateRequest.model_validate({"status": "open"})

    lifecycle = CourseOfferingLifecycleRequest(status="open")
    assert lifecycle.status == "open"

    sec = CourseSectionCreateRequest(
        section_code="SEC-A",
        section_name="Lecture A",
        max_capacity=40,
        room_reference="AB-101",
    )
    assert sec.status == "open"

    with pytest.raises(ValidationError):
        CourseSectionCreateRequest(
            section_code="SEC-A",
            section_name="Zero Cap",
            max_capacity=0,
        )
    with pytest.raises(ValidationError):
        CourseSectionCreateRequest(
            section_code="SEC-A",
            section_name="Huge Cap",
            max_capacity=2001,
        )
    with pytest.raises(ValidationError):
        CourseSectionCreateRequest.model_validate(
            {
                "section_code": "SEC-A",
                "section_name": "Invalid Injection",
                "max_capacity": 10,
                "current_enrollment": 0,
            }
        )
    with pytest.raises(ValidationError):
        CourseSectionUpdateRequest.model_validate({"current_enrollment": 100})

    reg = CourseRegistrationCreateRequest(student_id=uuid4(), section_id=uuid4())
    assert reg.student_id is not None
    with pytest.raises(ValidationError):
        CourseRegistrationCreateRequest.model_validate(
            {
                "student_id": str(uuid4()),
                "section_id": str(uuid4()),
                "status": "registered",
            }
        )

    drop = CourseRegistrationDropRequest(reason="Schedule conflict")
    assert drop.reason == "Schedule conflict"


def test_registration_item_minimizes_sensitive_pii() -> None:
    fields = set(CourseRegistrationItem.model_fields.keys())
    forbidden_pii = {
        "email",
        "normalized_email",
        "institutional_email",
        "phone_number",
        "date_of_birth",
        "contact_address",
        "guardian_name",
        "guardian_phone",
    }
    assert fields.isdisjoint(forbidden_pii)

    sample = CourseRegistrationItem(
        id=uuid4(),
        tenant_id=uuid4(),
        student_id=uuid4(),
        student_number="STU-2026-000001",
        student_name="Ananya Sharma",
        student_status="enrolled",
        program_id=uuid4(),
        program_code="BTCSE",
        cohort_label="2026",
        offering_id=uuid4(),
        course_id=uuid4(),
        course_code="CS201",
        course_title="Data Structures",
        course_credits=4,
        academic_term_id=uuid4(),
        academic_term_code="FALL26",
        academic_term_name="Fall 2026",
        section_id=uuid4(),
        section_code="SEC-A",
        section_name="Lecture A",
        status="registered",
        registered_at=datetime.now(UTC),
        dropped_at=None,
        drop_reason=None,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    assert sample.student_number == "STU-2026-000001"


def test_offering_lifecycle_transitions_and_conflict_mapping() -> None:
    assert _ALLOWED_OFFERING_TRANSITIONS["draft"] == frozenset({"open", "archived"})
    assert _ALLOWED_OFFERING_TRANSITIONS["open"] == frozenset({"closed"})
    assert _ALLOWED_OFFERING_TRANSITIONS["closed"] == frozenset({"open", "archived"})
    assert _ALLOWED_OFFERING_TRANSITIONS["archived"] == frozenset()

    for constraint_name, expected_code in (
        ("uq_course_offerings_term_course_program", "OFFERING_ALREADY_EXISTS"),
        ("uq_course_offerings_term_course_general", "OFFERING_ALREADY_EXISTS"),
        ("uq_course_sections_offering_code", "SECTION_CODE_EXISTS"),
        ("uq_course_registrations_one_active", "STUDENT_ALREADY_REGISTERED"),
        ("ck_section_enrollment_bounds", "SECTION_CAPACITY_EXCEEDED"),
    ):
        fake_orig = type("Orig", (), {"constraint_name": constraint_name})()
        fake_exc = IntegrityError("stmt", {}, fake_orig)
        with pytest.raises(CampusOSError) as err_info:
            _raise_offerings_conflict(fake_exc, fallback_detail="fallback")
        assert err_info.value.status_code == 409
        assert err_info.value.code == expected_code


def test_offerings_and_registration_rbac_matrix_and_department_scoping() -> None:
    codes = {p.code for p in ACADEMIC_REGISTRATION_PERMISSION_CATALOG}
    assert codes == {
        "academic.offering.view",
        "academic.offering.manage",
        "academic.section.view",
        "academic.section.manage",
        "academic.registration.view",
        "academic.registration.manage",
        "academic.registration.drop",
    }
    for code in codes:
        assert code in PERM_BY_CODE

    tenant_id = uuid4()
    dept_cs = uuid4()
    dept_me = uuid4()

    for role_key in (RoleKey.UNIVERSITY_ADMIN, RoleKey.REGISTRAR):
        ident = _identity(role_key, scope=PermissionScope.INSTITUTION, tenant_id=tenant_id)
        for perm in codes:
            d = evaluate_institutional_authorization(
                identity=ident,
                permission=perm,
                target=ResourceTarget(tenant_id=tenant_id, department_id=dept_me),
            )
            assert d.allowed is True
        scope = resolve_institutional_scope_filter(
            identity=ident,
            permission="academic.offering.view",
        )
        assert scope.has_access is True
        assert scope.institution_wide is True

    hod = _identity(
        RoleKey.DEPARTMENT_HEAD,
        scope=PermissionScope.DEPARTMENT,
        scope_id=dept_cs,
        tenant_id=tenant_id,
    )
    for perm in codes:
        assert (
            evaluate_institutional_authorization(
                identity=hod,
                permission=perm,
                target=ResourceTarget(tenant_id=tenant_id, department_id=dept_cs),
            ).allowed
            is True
        )
        assert (
            evaluate_institutional_authorization(
                identity=hod,
                permission=perm,
                target=ResourceTarget(tenant_id=tenant_id, department_id=dept_me),
            ).allowed
            is False
        )
    hod_scope = resolve_institutional_scope_filter(
        identity=hod,
        permission="academic.registration.view",
    )
    assert hod_scope.has_access is True
    assert hod_scope.institution_wide is False
    assert hod_scope.department_ids == frozenset({dept_cs})

    for unprivileged, scope_type in (
        (RoleKey.FACULTY, PermissionScope.DEPARTMENT),
        (RoleKey.STUDENT, PermissionScope.SELF),
    ):
        ident = _identity(unprivileged, scope=scope_type, scope_id=dept_cs, tenant_id=tenant_id)
        for perm in codes:
            assert (
                evaluate_institutional_authorization(
                    identity=ident,
                    permission=perm,
                    target=ResourceTarget(tenant_id=tenant_id, department_id=dept_cs),
                ).allowed
                is False
            )
