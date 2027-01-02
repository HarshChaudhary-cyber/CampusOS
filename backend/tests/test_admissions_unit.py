from datetime import date, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity
from app.modules.access.catalog import PERM_BY_CODE, ROLE_PERMISSION_MATRIX
from app.modules.access.evaluator import ResourceTarget, evaluate_institutional_authorization
from app.modules.admissions.schemas import (
    AdmissionCycleCreateRequest,
    ApplicantCreateRequest,
    ApplicationCreateRequest,
    ApplicationDecisionRequest,
    FormSchemaDefinition,
    validate_submitted_form_data,
)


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


def test_form_schema_and_submitted_data_validation() -> None:
    schema = FormSchemaDefinition.model_validate(
        {
            "fields": [
                {
                    "key": "statement_of_purpose",
                    "label": "Statement of Purpose",
                    "field_type": "textarea",
                    "required": True,
                    "min_length": 10,
                    "max_length": 500,
                },
                {
                    "key": "entrance_score",
                    "label": "Entrance Score",
                    "field_type": "number",
                    "required": True,
                    "min_value": 0,
                    "max_value": 100,
                },
                {
                    "key": "admission_category",
                    "label": "Category",
                    "field_type": "select",
                    "required": True,
                    "options": ["General", "OBC", "SC", "ST", "EWS"],
                },
                {
                    "key": "birth_certificate_verified",
                    "label": "DOB Checked",
                    "field_type": "boolean",
                    "required": False,
                },
                {
                    "key": "exam_date",
                    "label": "Qualifying Exam Date",
                    "field_type": "date",
                    "required": False,
                },
            ]
        }
    )

    # Duplicate field key rejected
    with pytest.raises(ValidationError, match="Duplicate form field key"):
        FormSchemaDefinition.model_validate(
            {
                "fields": [
                    {"key": "gpa", "label": "GPA", "field_type": "number"},
                    {"key": "gpa", "label": "GPA 2", "field_type": "number"},
                ]
            }
        )

    # Draft allows omitting required fields, but rejects unknown keys or wrong types
    normalized_draft, draft_errors = validate_submitted_form_data(
        schema.model_dump(),
        {"entrance_score": 88.5},
        require_required=False,
    )
    assert draft_errors == []
    assert normalized_draft == {"entrance_score": 88.5}

    _, unknown_err = validate_submitted_form_data(
        schema.model_dump(),
        {"injected_admin_flag": True},
        require_required=False,
    )
    assert any("Unexpected form fields" in err for err in unknown_err)

    # Submit enforces all required fields
    _, missing_err = validate_submitted_form_data(
        schema.model_dump(),
        {"entrance_score": 91},
        require_required=True,
    )
    assert any("statement_of_purpose" in err for err in missing_err)
    assert any("admission_category" in err for err in missing_err)

    # Valid complete submission normalizes ISO dates and strings
    normalized_full, full_err = validate_submitted_form_data(
        schema.model_dump(),
        {
            "statement_of_purpose": "  Strong systems engineering background.  ",
            "entrance_score": 94.5,
            "admission_category": "General",
            "birth_certificate_verified": True,
            "exam_date": "2026-05-15",
        },
        require_required=True,
    )
    assert full_err == []
    assert normalized_full["statement_of_purpose"] == "Strong systems engineering background."
    assert normalized_full["exam_date"] == "2026-05-15"


def test_admissions_dto_normalization_and_mass_assignment_blocking() -> None:
    applicant = ApplicantCreateRequest(
        full_name="Aarav Mehta",
        email="  Aarav.Mehta+2027@Example.EDU  ",
        phone_number="+91 98765-43210",
        date_of_birth=date(2007, 8, 12),
        country_code="in",
    )
    assert applicant.email == "aarav.mehta+2027@example.edu"
    assert applicant.phone_number == "+919876543210"
    assert applicant.country_code == "IN"

    # Rejects arbitrary server-controlled fields (extra="forbid")
    with pytest.raises(ValidationError):
        ApplicantCreateRequest.model_validate(
            {
                "full_name": "Aarav Mehta",
                "email": "aarav@example.edu",
                "tenant_id": str(uuid4()),
            }
        )

    with pytest.raises(ValidationError):
        ApplicationCreateRequest.model_validate(
            {
                "cycle_id": str(uuid4()),
                "applicant_id": str(uuid4()),
                "program_id": str(uuid4()),
                "status": "approved",
            }
        )

    with pytest.raises(ValidationError):
        ApplicationDecisionRequest.model_validate({"decision": "rejected", "notes": "   "})

    today = date.today()
    with pytest.raises(ValidationError, match="fall within cycle"):
        AdmissionCycleCreateRequest(
            name="2027 Fall Admissions",
            code="FALL2027",
            start_date=today + timedelta(days=5),
            end_date=today + timedelta(days=60),
            application_open_date=today,
            application_close_date=today + timedelta(days=30),
        )


def test_admissions_permission_catalog_and_scoped_authorization() -> None:
    expected_perms = {
        "admissions.cycle.view",
        "admissions.cycle.manage",
        "admissions.applicant.view",
        "admissions.applicant.manage",
        "admissions.application.view",
        "admissions.application.create",
        "admissions.application.review",
        "admissions.application.decide",
    }
    assert expected_perms.issubset(PERM_BY_CODE.keys())

    # University Admin and Registrar receive full admissions foundation permissions
    for role_key in (RoleKey.UNIVERSITY_ADMIN, RoleKey.REGISTRAR):
        assert expected_perms.issubset(ROLE_PERMISSION_MATRIX[role_key])

    # Least privilege: unrelated institutional & platform roles have zero admissions permissions
    for denied_role in (
        RoleKey.PLATFORM_SUPER_ADMIN,
        RoleKey.FACULTY,
        RoleKey.STUDENT,
        RoleKey.FINANCE_STAFF,
        RoleKey.EXAM_CONTROLLER,
        RoleKey.LIBRARIAN,
    ):
        assert not (expected_perms & set(ROLE_PERMISSION_MATRIX[denied_role]))

    # Department Head has cycle read + department-scoped application view/review/decide ONLY
    tid = uuid4()
    dept_cs = uuid4()
    dept_me = uuid4()
    dept_head = _identity(
        RoleKey.DEPARTMENT_HEAD,
        scope=PermissionScope.DEPARTMENT,
        scope_id=dept_cs,
        tenant_id=tid,
    )
    assert "admissions.applicant.view" not in dept_head.permissions
    assert "admissions.cycle.manage" not in dept_head.permissions
    assert "admissions.application.create" not in dept_head.permissions

    assert evaluate_institutional_authorization(
        identity=dept_head,
        permission="admissions.cycle.view",
        target=ResourceTarget(tenant_id=tid),
    ).allowed

    assert evaluate_institutional_authorization(
        identity=dept_head,
        permission="admissions.application.decide",
        target=ResourceTarget(tenant_id=tid, department_id=dept_cs),
    ).allowed

    assert not evaluate_institutional_authorization(
        identity=dept_head,
        permission="admissions.application.decide",
        target=ResourceTarget(tenant_id=tid, department_id=dept_me),
    ).allowed


def test_shared_application_window_inclusive_boundaries() -> None:
    from app.core.errors import CampusOSError
    from app.modules.admissions.service import _assert_within_application_window

    open_dt = date(2027, 4, 10)
    close_dt = date(2027, 4, 20)

    # One day before open_date -> rejected
    with pytest.raises(CampusOSError) as before_exc:
        _assert_within_application_window(
            application_open_date=open_dt,
            application_close_date=close_dt,
            today=date(2027, 4, 9),
            operation="create applications",
        )
    assert before_exc.value.status_code == 409
    assert before_exc.value.code == "APPLICATION_WINDOW_NOT_OPEN"

    # Exact opening date, mid-window date, and exact closing date -> accepted
    for valid_day in (date(2027, 4, 10), date(2027, 4, 15), date(2027, 4, 20)):
        _assert_within_application_window(
            application_open_date=open_dt,
            application_close_date=close_dt,
            today=valid_day,
            operation="submit applications",
        )

    # One day after close_date -> rejected
    with pytest.raises(CampusOSError) as after_exc:
        _assert_within_application_window(
            application_open_date=open_dt,
            application_close_date=close_dt,
            today=date(2027, 4, 21),
            operation="update draft applications",
        )
    assert after_exc.value.status_code == 409
    assert after_exc.value.code == "APPLICATION_WINDOW_CLOSED"


@pytest.mark.asyncio
async def test_admissions_application_flows_use_single_tenant_transaction() -> None:
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    from app.core.errors import CampusOSError
    from app.core.tenancy import TenantContext
    from app.modules.admissions.schemas import (
        ApplicationReviewRequest,
        ApplicationUpdateDraftRequest,
        ApplicationWithdrawRequest,
    )
    from app.modules.admissions.service import AdmissionsService

    class _FakeScalarResult:
        def __init__(self, *, scalar=None, row=None) -> None:
            self._scalar = scalar
            self._row = row

        def scalar_one_or_none(self):
            return self._scalar

        def scalar_one(self):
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
    cycle_id = uuid4()
    app_id = uuid4()
    prog_id = uuid4()
    applicant_id = uuid4()
    tenant_ctx = TenantContext(tenant_id=tenant_id, tenant_slug="alpha", source="test")
    me_hod = _identity(
        RoleKey.DEPARTMENT_HEAD,
        scope=PermissionScope.DEPARTMENT,
        scope_id=dept_me,
        tenant_id=tenant_id,
    )

    # create_application unauthorized dept fails inside a single tenant_session
    db_create = _CountingDbManager(
        [_FakeScalarResult(scalar=SimpleNamespace(id=prog_id, department_id=dept_cs))]
    )
    with pytest.raises(CampusOSError) as exc_info:
        await AdmissionsService(db_create).create_application(  # type: ignore[arg-type]
            identity=me_hod,
            tenant_ctx=tenant_ctx,
            payload=ApplicationCreateRequest(
                cycle_id=cycle_id,
                applicant_id=applicant_id,
                program_id=prog_id,
                submitted_data={},
            ),
        )
    assert exc_info.value.status_code == 403
    assert db_create.tenant_tx_count == 1
    assert db_create.unscoped_tx_count == 1

    # update_application_draft unauthorized dept fails inside a single tenant_session
    db_upd = _CountingDbManager([_FakeScalarResult(row=(cycle_id, dept_cs))])
    with pytest.raises(CampusOSError) as exc_info:
        await AdmissionsService(db_upd).update_application_draft(  # type: ignore[arg-type]
            identity=me_hod,
            tenant_ctx=tenant_ctx,
            application_id=app_id,
            payload=ApplicationUpdateDraftRequest(submitted_data={}),
        )
    assert exc_info.value.status_code == 403
    assert db_upd.tenant_tx_count == 1

    # submit/review/decide/withdraw each open 1 tenant_session
    for call_coro in (
        lambda mgr: AdmissionsService(mgr).submit_application(  # type: ignore[arg-type]
            identity=me_hod, tenant_ctx=tenant_ctx, application_id=app_id
        ),
    ):
        mgr = _CountingDbManager([_FakeScalarResult(row=(cycle_id, dept_cs))])
        with pytest.raises(CampusOSError) as exc_info:
            await call_coro(mgr)
        assert exc_info.value.status_code == 403
        assert mgr.tenant_tx_count == 1

    fake_app = SimpleNamespace(
        id=app_id,
        status="submitted",
        created_by_user_id=uuid4(),
        submitted_by_user_id=uuid4(),
    )
    fake_cycle = SimpleNamespace(id=cycle_id)
    for fn in (
        lambda svc: svc.review_application(
            identity=me_hod,
            tenant_ctx=tenant_ctx,
            application_id=app_id,
            payload=ApplicationReviewRequest(notes="chk"),
        ),
        lambda svc: svc.decide_application(
            identity=me_hod,
            tenant_ctx=tenant_ctx,
            application_id=app_id,
            payload=ApplicationDecisionRequest(decision="approved", notes="chk"),
        ),
        lambda svc: svc.withdraw_application(
            identity=me_hod,
            tenant_ctx=tenant_ctx,
            application_id=app_id,
            payload=ApplicationWithdrawRequest(reason="applicant requested"),
        ),
    ):
        mgr = _CountingDbManager([_FakeScalarResult(row=(fake_app, fake_cycle, dept_cs))])
        with pytest.raises(CampusOSError) as exc_info:
            await fn(AdmissionsService(mgr))  # type: ignore[arg-type]
        assert exc_info.value.status_code == 403
        assert mgr.tenant_tx_count == 1

    # decide_application with an injected session opens 0 tenant_sessions
    mgr_ext = _CountingDbManager([])

    class _ExternalSession:
        async def execute(self, *_args, **_kwargs):
            return _FakeScalarResult(row=(fake_app, fake_cycle, dept_cs))

    with pytest.raises(CampusOSError) as exc_info:
        await AdmissionsService(mgr_ext).decide_application(  # type: ignore[arg-type]
            identity=me_hod,
            tenant_ctx=tenant_ctx,
            application_id=app_id,
            payload=ApplicationDecisionRequest(decision="approved", notes="chk"),
            session=_ExternalSession(),  # type: ignore[arg-type]
        )
    assert exc_info.value.status_code == 403
    assert mgr_ext.tenant_tx_count == 0
