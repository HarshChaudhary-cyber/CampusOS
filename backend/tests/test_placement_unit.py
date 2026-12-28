from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError

from app.core.errors import CampusOSError
from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity
from app.modules.access.catalog import (
    PERMISSION_CATALOG,
    PLACEMENT_PERMISSION_CATALOG,
    ROLE_PERMISSION_MATRIX,
)
from app.modules.access.evaluator import (
    ResourceTarget,
    evaluate_institutional_authorization,
    resolve_institutional_scope_filter,
)
from app.modules.placement.eligibility import (
    OpportunityCriteriaSnapshot,
    StudentAcademicSnapshot,
    evaluate_student_eligibility,
)
from app.modules.placement.helpers import raise_placement_conflict
from app.modules.placement.schemas import (
    ApplicationCreateRequest,
    DriveCreateRequest,
    EmployerCreateRequest,
    InterviewScheduleRequest,
    OfferCreateRequest,
    OpportunityCreateRequest,
    OutcomeVerifyRequest,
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


def test_placement_permission_catalog_and_role_matrix() -> None:
    expected = {
        "placement.employer.view",
        "placement.employer.contact.view",
        "placement.employer.manage",
        "placement.opportunity.view",
        "placement.opportunity.manage",
        "placement.drive.view",
        "placement.drive.manage",
        "placement.eligibility.evaluate",
        "placement.application.view",
        "placement.application.review",
        "placement.interview.manage",
        "placement.offer.manage",
        "placement.outcome.verify",
        "placement.report.view",
        "placement.self.view",
        "placement.self.apply",
    }
    assert {p.code for p in PLACEMENT_PERMISSION_CATALOG} == expected
    assert expected <= {p.code for p in PERMISSION_CATALOG}

    assert {
        p for p in ROLE_PERMISSION_MATRIX[RoleKey.PLACEMENT_STAFF] if p.startswith("placement.")
    } == (expected - {"placement.self.view", "placement.self.apply"})
    assert {
        p for p in ROLE_PERMISSION_MATRIX[RoleKey.UNIVERSITY_ADMIN] if p.startswith("placement.")
    } == (expected - {"placement.self.view", "placement.self.apply"})

    assert set(ROLE_PERMISSION_MATRIX[RoleKey.STUDENT]) & expected == {
        "placement.self.view",
        "placement.self.apply",
    }
    assert set(ROLE_PERMISSION_MATRIX[RoleKey.FACULTY]) & expected == {
        "placement.opportunity.view",
        "placement.drive.view",
    }
    assert set(ROLE_PERMISSION_MATRIX[RoleKey.DEPARTMENT_HEAD]) & expected == {
        "placement.employer.view",
        "placement.opportunity.view",
        "placement.drive.view",
        "placement.eligibility.evaluate",
        "placement.application.view",
        "placement.report.view",
    }
    # HR, Finance, and Maintenance receive zero placement permissions
    for role in (RoleKey.HR_STAFF, RoleKey.FINANCE_STAFF, RoleKey.MAINTENANCE_STAFF):
        assert not (set(ROLE_PERMISSION_MATRIX[role]) & expected)


def test_placement_scope_and_privacy_boundaries() -> None:
    tid = uuid4()
    dept_cs = uuid4()
    dept_me = uuid4()

    hod = _identity(
        RoleKey.DEPARTMENT_HEAD, scope=PermissionScope.DEPARTMENT, tenant_id=tid, scope_id=dept_cs
    )
    student = _identity(RoleKey.STUDENT, scope=PermissionScope.SELF, tenant_id=tid)

    # HOD can view CS applications, denied ME applications & employer contacts
    assert evaluate_institutional_authorization(
        identity=hod,
        permission="placement.application.view",
        target=ResourceTarget(tenant_id=tid, department_id=dept_cs),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=hod,
        permission="placement.application.view",
        target=ResourceTarget(tenant_id=tid, department_id=dept_me),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=hod,
        permission="placement.employer.contact.view",
        target=ResourceTarget(tenant_id=tid),
    ).allowed

    hod_scope = resolve_institutional_scope_filter(
        identity=hod, permission="placement.application.view"
    )
    assert hod_scope.has_access and not hod_scope.institution_wide
    assert hod_scope.department_ids == frozenset({dept_cs})

    hod_opp_scope = resolve_institutional_scope_filter(
        identity=hod, permission="placement.opportunity.view"
    )
    assert hod_opp_scope.has_access and not hod_opp_scope.institution_wide
    assert hod_opp_scope.department_ids == frozenset({dept_cs})

    hod_drv_scope = resolve_institutional_scope_filter(
        identity=hod, permission="placement.drive.view"
    )
    assert hod_drv_scope.has_access and not hod_drv_scope.institution_wide
    assert hod_drv_scope.department_ids == frozenset({dept_cs})

    # Student only accesses own SELF records, never staff actions or reports
    assert evaluate_institutional_authorization(
        identity=student,
        permission="placement.self.view",
        target=ResourceTarget(tenant_id=tid, owner_user_id=student.user_id),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=student,
        permission="placement.self.view",
        target=ResourceTarget(tenant_id=tid, owner_user_id=uuid4()),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=student,
        permission="placement.application.review",
        target=ResourceTarget(tenant_id=tid),
    ).allowed


def test_eligibility_evaluation_distinguishes_eligible_ineligible_and_unknown_data() -> None:
    dept_cs = uuid4()
    dept_me = uuid4()
    prog_cs = uuid4()
    prog_me = uuid4()
    opp_id = uuid4()

    cs_student = StudentAcademicSnapshot(
        student_id=uuid4(),
        student_number="STU-2026-000001",
        student_status="enrolled",
        department_id=dept_cs,
        department_code="CS",
        program_id=prog_cs,
        program_code="BTCSE",
        cohort_label="2026-2030",
        academic_status="active",
        published_exam_count=2,
        authoritative_cumulative_percentage=None,
        authoritative_active_backlogs=None,
        cumulative_cgpa=None,
    )

    # 1. Eligible match when criteria use authoritative fields present on student
    res_ok = evaluate_student_eligibility(
        student=cs_student,
        criteria=OpportunityCriteriaSnapshot(
            opportunity_id=opp_id,
            opportunity_criteria_version=1,
            eligible_department_ids=(dept_cs,),
            eligible_program_ids=(prog_cs,),
            eligible_cohorts=("2026-2030",),
            min_cgpa=None,
            min_percentage_score=None,
            max_active_backlogs=None,
        ),
    )
    assert res_ok.eligibility_status == "eligible"
    assert res_ok.can_submit_application is True

    # 2. Missing authoritative CGPA, percentage, and backlogs -> ALL report unknown_requires_review
    # and NEVER auto-reject a student whose structural standing matches
    res_unknown_all = evaluate_student_eligibility(
        student=cs_student,
        criteria=OpportunityCriteriaSnapshot(
            opportunity_id=opp_id,
            opportunity_criteria_version=2,
            eligible_department_ids=(dept_cs,),
            eligible_program_ids=(prog_cs,),
            eligible_cohorts=(),
            min_cgpa=Decimal("7.50"),
            min_percentage_score=Decimal("70.00"),
            max_active_backlogs=0,
        ),
    )
    assert res_unknown_all.eligibility_status == "requires_review"
    assert res_unknown_all.can_submit_application is True
    by_rule = {r.rule: r for r in res_unknown_all.reasons}
    assert by_rule["min_cgpa"].status == "unknown_requires_review"
    assert by_rule["min_percentage_score"].status == "unknown_requires_review"
    assert "not averaged" in by_rule["min_percentage_score"].message
    assert by_rule["max_active_backlogs"].status == "unknown_requires_review"
    assert "retakes" in by_rule["max_active_backlogs"].message
    assert res_unknown_all.evaluated_criteria["metric_sources"] == {
        "cgpa": "unavailable_requires_review",
        "cumulative_percentage": "unavailable_requires_review",
        "active_backlogs": "unavailable_requires_review",
    }

    # 2b. Genuine authoritative sources ARE evaluated cleanly and name the source used
    auth_student = StudentAcademicSnapshot(
        student_id=uuid4(),
        student_number="STU-2026-000010",
        student_status="enrolled",
        department_id=dept_cs,
        department_code="CS",
        program_id=prog_cs,
        program_code="BTCSE",
        cohort_label="2026-2030",
        academic_status="active",
        published_exam_count=4,
        authoritative_cumulative_percentage=Decimal("78.50"),
        authoritative_percentage_source="official_transcript_aggregate",
        authoritative_active_backlogs=0,
        authoritative_backlog_source="academic_progression_register",
        cumulative_cgpa=Decimal("8.20"),
        cumulative_cgpa_source="official_transcript_cgpa",
    )
    res_auth = evaluate_student_eligibility(
        student=auth_student,
        criteria=OpportunityCriteriaSnapshot(
            opportunity_id=opp_id,
            opportunity_criteria_version=3,
            eligible_department_ids=(dept_cs,),
            eligible_program_ids=(prog_cs,),
            eligible_cohorts=("2026-2030",),
            min_cgpa=Decimal("7.50"),
            min_percentage_score=Decimal("75.00"),
            max_active_backlogs=0,
        ),
    )
    assert res_auth.eligibility_status == "eligible"
    auth_by_rule = {r.rule: r for r in res_auth.reasons}
    assert auth_by_rule["min_cgpa"].status == "passed"
    assert "official_transcript_cgpa" in auth_by_rule["min_cgpa"].message
    assert auth_by_rule["min_percentage_score"].status == "passed"
    assert "official_transcript_aggregate" in auth_by_rule["min_percentage_score"].message
    assert auth_by_rule["max_active_backlogs"].status == "passed"
    assert "academic_progression_register" in auth_by_rule["max_active_backlogs"].message

    # 3. Wrong department/program -> ineligible (even if CGPA also unknown!)
    me_student = StudentAcademicSnapshot(
        student_id=uuid4(),
        student_number="STU-2026-000002",
        student_status="enrolled",
        department_id=dept_me,
        department_code="ME",
        program_id=prog_me,
        program_code="BTME",
        cohort_label="2026-2030",
        academic_status="active",
        published_exam_count=0,
    )
    res_bad = evaluate_student_eligibility(
        student=me_student,
        criteria=OpportunityCriteriaSnapshot(
            opportunity_id=opp_id,
            opportunity_criteria_version=2,
            eligible_department_ids=(dept_cs,),
            eligible_program_ids=(prog_cs,),
            eligible_cohorts=(),
            min_cgpa=Decimal("7.50"),
            min_percentage_score=None,
            max_active_backlogs=None,
        ),
    )
    assert res_bad.eligibility_status == "ineligible"
    assert res_bad.can_submit_application is False

    # 4. Suspended student -> ineligible
    susp_student = StudentAcademicSnapshot(
        student_id=uuid4(),
        student_number="STU-2026-000003",
        student_status="suspended",
        department_id=dept_cs,
        department_code="CS",
        program_id=prog_cs,
        program_code="BTCSE",
        cohort_label="2026-2030",
        academic_status="active",
        published_exam_count=1,
    )
    res_susp = evaluate_student_eligibility(
        student=susp_student,
        criteria=OpportunityCriteriaSnapshot(
            opportunity_id=opp_id,
            opportunity_criteria_version=1,
            eligible_department_ids=(),
            eligible_program_ids=(),
            eligible_cohorts=(),
            min_cgpa=None,
            min_percentage_score=None,
            max_active_backlogs=None,
        ),
    )
    assert res_susp.eligibility_status == "ineligible"
    assert res_susp.can_submit_application is False


def test_placement_dto_validation_and_conflict_translation() -> None:
    now = datetime.now(UTC)

    # Extra keys blocked
    with pytest.raises(ValidationError):
        EmployerCreateRequest.model_validate(
            {"name": "Acme Corp", "industry": "Tech", "status": "inactive"}
        )

    # Currency validation & unpaid compensation check
    with pytest.raises(ValidationError):
        OpportunityCreateRequest.model_validate(
            {
                "employer_id": str(uuid4()),
                "title": "Graduate Engineer",
                "compensation_amount": "100000",
                "compensation_currency": "IN",  # invalid 2-letter code
                "applications_open_at": now.isoformat(),
                "applications_close_at": (now + timedelta(days=5)).isoformat(),
            }
        )
    with pytest.raises(ValidationError):
        OpportunityCreateRequest.model_validate(
            {
                "employer_id": str(uuid4()),
                "title": "Volunteer Intern",
                "compensation_interval": "unpaid",
                "compensation_amount": "5000",
                "applications_open_at": now.isoformat(),
                "applications_close_at": (now + timedelta(days=5)).isoformat(),
            }
        )
    with pytest.raises(ValidationError):
        OpportunityCreateRequest.model_validate(
            {
                "employer_id": str(uuid4()),
                "title": "Invalid Window",
                "applications_open_at": (now + timedelta(days=5)).isoformat(),
                "applications_close_at": now.isoformat(),
            }
        )

    # Drive, Interview, Offer & Outcome validations
    with pytest.raises(ValidationError):
        DriveCreateRequest.model_validate(
            {
                "name": "Bad Dates Drive",
                "application_open_at": now.isoformat(),
                "application_close_at": (now + timedelta(days=2)).isoformat(),
                "drive_start_date": "2027-02-10",
                "drive_end_date": "2027-02-05",
            }
        )
    with pytest.raises(ValidationError):
        InterviewScheduleRequest.model_validate(
            {
                "application_id": str(uuid4()),
                "stage_id": str(uuid4()),
                "scheduled_start_at": (now + timedelta(hours=2)).isoformat(),
                "scheduled_end_at": now.isoformat(),
            }
        )
    with pytest.raises(ValidationError):
        OfferCreateRequest.model_validate(
            {
                "application_id": str(uuid4()),
                "offer_date": date(2027, 2, 10).isoformat(),
                "response_deadline": date(2027, 2, 5).isoformat(),
            }
        )
    with pytest.raises(ValidationError):
        OutcomeVerifyRequest.model_validate(
            {
                "offer_id": str(uuid4()),
                "verified_compensation_amount": "1200000.00",
                "verified_compensation_currency": None,
            }
        )

    # Extra field on application blocked (student cannot set eligibility_status directly)
    with pytest.raises(ValidationError):
        ApplicationCreateRequest.model_validate(
            {"opportunity_id": str(uuid4()), "eligibility_status": "eligible"}
        )

    # DB conflict mapping
    for c_name, expected_code in (
        ("uq_plc_employers_active_norm_name", "PLACEMENT_DUPLICATE_EMPLOYER"),
        ("uq_plc_apps_no_drive_active", "PLACEMENT_DUPLICATE_APPLICATION"),
        ("uq_plc_offers_one_active_per_app", "PLACEMENT_ACTIVE_OFFER_EXISTS"),
    ):
        err = DBAPIError("stmt", {}, Exception(c_name))
        err.orig = SimpleNamespace(constraint_name=c_name, sqlstate="23505")
        with pytest.raises(CampusOSError) as raised:
            raise_placement_conflict(err, fallback_detail="fallback")
        assert raised.value.code == expected_code

    class _VacOrig(Exception):
        constraint_name = ""
        sqlstate = "P0001"

    vac_err = DBAPIError(
        "stmt",
        {},
        _VacOrig("PLACEMENT_VACANCY_LIMIT_REACHED: opportunity vacancy limit (1) reached"),
    )
    with pytest.raises(CampusOSError) as raised_vac:
        raise_placement_conflict(vac_err, fallback_detail="fallback")
    assert raised_vac.value.code == "PLACEMENT_VACANCY_LIMIT_REACHED"

    for marker, expected_status in (
        ("PLACEMENT_UNVERIFIED_INITIAL_ELIGIBILITY", 409),
        ("PLACEMENT_ELIGIBILITY_REVIEW_PENDING", 409),
        ("PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_REQUIRED", 409),
        ("PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_IMMUTABLE", 409),
        ("PLACEMENT_INVALID_VERIFIER_MEMBERSHIP", 409),
        ("PLACEMENT_VERIFIER_PERMISSION_DENIED", 403),
        ("PLACEMENT_SELF_ELIGIBILITY_VERIFICATION_FORBIDDEN", 409),
        ("PLACEMENT_ELIGIBILITY_AUDIT_REQUIRED", 409),
    ):
        err = DBAPIError("stmt", {}, _VacOrig(f"{marker}: detail"))
        with pytest.raises(CampusOSError) as raised_m:
            raise_placement_conflict(err, fallback_detail="fallback")
        assert raised_m.value.code == marker
        assert raised_m.value.status_code == expected_status
