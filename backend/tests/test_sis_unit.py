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


@pytest.mark.asyncio
async def test_sis_operations_use_single_tenant_transaction() -> None:
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from app.core.errors import CampusOSError
    from app.core.tenancy import TenantContext
    from app.modules.sis.service import SisService

    class _FakeScalarResult:
        def __init__(self, *, scalar=None, row=None) -> None:
            self._scalar = scalar
            self._row = row

        def scalar_one_or_none(self):
            return self._scalar

        def one_or_none(self):
            return self._row

    class _CountingDbManager:
        def __init__(self, results: list[_FakeScalarResult]) -> None:
            self.tenant_tx_count = 0
            self.unscoped_tx_count = 0
            self._results = list(results)

        @asynccontextmanager
        async def tenant_session(self, _tenant_ctx):
            self.tenant_tx_count += 1
            mgr = self

            class _FakeSession:
                async def execute(self, *_args, **_kwargs):
                    return mgr._results.pop(0) if mgr._results else _FakeScalarResult()

                def add(self, _obj) -> None:
                    return None

                async def flush(self) -> None:
                    return None

            yield _FakeSession()

        @asynccontextmanager
        async def unscoped_session(self):
            self.unscoped_tx_count += 1

            class _AuditSession:
                async def execute(self, *_args, **_kwargs):
                    return _FakeScalarResult()

                def add(self, _obj) -> None:
                    return None

            yield _AuditSession()

    tenant_id = uuid4()
    dept_cs = uuid4()
    dept_me = uuid4()
    student_id = uuid4()
    app_id = uuid4()
    tenant_ctx = TenantContext(tenant_id=tenant_id, tenant_slug="alpha", source="test")
    me_hod = _identity(
        RoleKey.DEPARTMENT_HEAD,
        scope=PermissionScope.DEPARTMENT,
        scope_id=dept_me,
        tenant_id=tenant_id,
    )

    # convert_approved_application uses a single tenant_session
    mgr_conv = _CountingDbManager(
        [
            _FakeScalarResult(
                row=(
                    SimpleNamespace(id=app_id, status="approved"),
                    SimpleNamespace(id=uuid4()),
                    SimpleNamespace(id=uuid4()),
                    SimpleNamespace(id=uuid4(), department_id=dept_cs),
                )
            )
        ]
    )
    with pytest.raises(CampusOSError) as exc_info:
        await SisService(mgr_conv).convert_approved_application(  # type: ignore[arg-type]
            identity=me_hod,
            tenant_ctx=tenant_ctx,
            payload=StudentConvertRequest(application_id=app_id),
        )
    assert exc_info.value.status_code == 403
    assert mgr_conv.tenant_tx_count == 1
    assert mgr_conv.unscoped_tx_count == 1

    # update_student uses a single tenant_session
    mgr_upd = _CountingDbManager([_FakeScalarResult(row=(SimpleNamespace(id=student_id), dept_cs))])
    with pytest.raises(CampusOSError) as exc_info:
        await SisService(mgr_upd).update_student(  # type: ignore[arg-type]
            identity=me_hod,
            tenant_ctx=tenant_ctx,
            student_id=student_id,
            payload=StudentUpdateRequest(preferred_name="Blocked"),
        )
    assert exc_info.value.status_code == 403
    assert mgr_upd.tenant_tx_count == 1

    # update_student_academic_association uses a single tenant_session
    mgr_assoc = _CountingDbManager(
        [
            _FakeScalarResult(scalar=student_id),
            _FakeScalarResult(scalar=SimpleNamespace(student_id=student_id, department_id=dept_cs)),
        ]
    )
    with pytest.raises(CampusOSError) as exc_info:
        await SisService(mgr_assoc).update_student_academic_association(  # type: ignore[arg-type]
            identity=me_hod,
            tenant_ctx=tenant_ctx,
            student_id=student_id,
            payload=StudentAcademicUpdateRequest(notes="Blocked"),
        )
    assert exc_info.value.status_code == 403
    assert mgr_assoc.tenant_tx_count == 1
