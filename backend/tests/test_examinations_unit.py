import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.core.security import PermissionScope, RoleBinding, RoleKey, UserIdentity
from app.modules.access.catalog import ROLE_PERMISSION_MATRIX
from app.modules.access.evaluator import ResourceTarget, evaluate_institutional_authorization
from app.modules.examinations.marks_results_service import compute_candidate_result_values
from app.modules.examinations.schemas import (
    AssessmentComponentInput,
    BulkMarksUpsertRequest,
    ExamCycleCreateRequest,
    ExaminationCreateRequest,
    GradingBandInput,
    GradingScaleConfig,
    MarkEntryInput,
)


def test_rbac_matrix_exam_controller_student_faculty_boundaries() -> None:
    exam_ctrl_perms = set(ROLE_PERMISSION_MATRIX[RoleKey.EXAM_CONTROLLER])
    assert "exams.cycle.manage" in exam_ctrl_perms
    assert "exams.results.approve" in exam_ctrl_perms
    assert "exams.results.publish" in exam_ctrl_perms
    assert "exams.results.correct" in exam_ctrl_perms
    assert "academic.offering.view" in exam_ctrl_perms
    assert "academic.room.view" in exam_ctrl_perms
    assert "academic.registration.view" in exam_ctrl_perms
    assert "sis.student.view" in exam_ctrl_perms
    # Privacy boundary: Exam Controller must NOT receive attendance report authority by default
    assert "attendance.report.view" not in exam_ctrl_perms
    assert "exams.self.view" not in exam_ctrl_perms

    hod_perms = set(ROLE_PERMISSION_MATRIX[RoleKey.DEPARTMENT_HEAD])
    assert "exams.results.approve" in hod_perms
    assert "exams.results.publish" not in hod_perms
    assert "exams.results.correct" not in hod_perms

    faculty_perms = set(ROLE_PERMISSION_MATRIX[RoleKey.FACULTY])
    assert {
        "exams.cycle.view",
        "exams.exam.view",
        "exams.candidate.view",
        "exams.marks.enter",
    } <= faculty_perms
    assert "exams.marks.verify" not in faculty_perms
    assert "exams.results.approve" not in faculty_perms
    assert "exams.results.publish" not in faculty_perms

    student_perms = set(ROLE_PERMISSION_MATRIX[RoleKey.STUDENT])
    assert "exams.self.view" in student_perms
    assert not any(p.startswith("exams.") and p != "exams.self.view" for p in student_perms)


def test_department_scope_allows_exam_cycle_view_and_isolates_departments() -> None:
    tenant_id = uuid.uuid4()
    dept_cs = uuid.uuid4()
    dept_me = uuid.uuid4()
    hod = UserIdentity(
        user_id=uuid.uuid4(),
        tenant_id=tenant_id,
        email="hod@alpha.edu",
        membership_status="active",
        roles=(
            RoleBinding(
                role=RoleKey.DEPARTMENT_HEAD,
                scope_type=PermissionScope.DEPARTMENT,
                scope_id=dept_cs,
            ),
        ),
    )
    assert evaluate_institutional_authorization(
        identity=hod,
        permission="exams.cycle.view",
        target=ResourceTarget(tenant_id=tenant_id),
    ).allowed
    assert evaluate_institutional_authorization(
        identity=hod,
        permission="exams.exam.manage",
        target=ResourceTarget(tenant_id=tenant_id, department_id=dept_cs),
    ).allowed
    assert not evaluate_institutional_authorization(
        identity=hod,
        permission="exams.exam.manage",
        target=ResourceTarget(tenant_id=tenant_id, department_id=dept_me),
    ).allowed


def test_schema_validation_cycle_components_grading_and_marks() -> None:
    with pytest.raises(ValidationError):
        ExamCycleCreateRequest(
            academic_year_id=uuid.uuid4(),
            academic_term_id=uuid.uuid4(),
            name="Bad Window Cycle",
            code="BAD1",
            exam_type="end_term",
            start_date=date(2026, 12, 20),
            end_date=date(2026, 12, 1),
        )

    with pytest.raises(ValidationError):
        GradingScaleConfig(
            bands=[
                GradingBandInput(
                    grade="A", min_percentage=Decimal("75"), max_percentage=Decimal("100")
                ),
                GradingBandInput(
                    grade="B", min_percentage=Decimal("60"), max_percentage=Decimal("75")
                ),
            ]
        )

    with pytest.raises(ValidationError):
        ExaminationCreateRequest(
            cycle_id=uuid.uuid4(),
            course_section_id=uuid.uuid4(),
            code="CS101-EX",
            title="Component Sum Mismatch",
            max_marks=Decimal("100"),
            passing_marks=Decimal("40"),
            components=[
                AssessmentComponentInput(
                    code="TH", name="Theory", max_marks=Decimal("60"), passing_marks=Decimal("24")
                ),
                AssessmentComponentInput(
                    code="PR",
                    name="Practical",
                    max_marks=Decimal("30"),
                    passing_marks=Decimal("12"),
                ),
            ],
        )

    with pytest.raises(ValidationError):
        MarkEntryInput(
            candidate_id=uuid.uuid4(),
            component_id=uuid.uuid4(),
            attendance_status="present",
            marks_obtained=None,
        )

    with pytest.raises(ValidationError):
        MarkEntryInput(
            candidate_id=uuid.uuid4(),
            component_id=uuid.uuid4(),
            attendance_status="absent",
            marks_obtained=Decimal("10"),
        )

    with pytest.raises(ValidationError):
        cid = uuid.uuid4()
        comp_id = uuid.uuid4()
        BulkMarksUpsertRequest(
            entries=[
                MarkEntryInput(
                    candidate_id=cid,
                    component_id=comp_id,
                    attendance_status="present",
                    marks_obtained=Decimal("50"),
                ),
                MarkEntryInput(
                    candidate_id=cid,
                    component_id=comp_id,
                    attendance_status="present",
                    marks_obtained=Decimal("60"),
                ),
            ]
        )


def test_result_computation_explicit_grading_and_component_pass_rules() -> None:
    comp_th = SimpleNamespace(
        id=uuid.uuid4(),
        max_marks=Decimal("70.00"),
        passing_marks=Decimal("28.00"),
        is_required=True,
    )
    comp_pr = SimpleNamespace(
        id=uuid.uuid4(),
        max_marks=Decimal("30.00"),
        passing_marks=Decimal("12.00"),
        is_required=True,
    )
    scale = GradingScaleConfig(
        bands=[
            GradingBandInput(
                grade="A", min_percentage=Decimal("80"), max_percentage=Decimal("100")
            ),
            GradingBandInput(
                grade="B", min_percentage=Decimal("60"), max_percentage=Decimal("79.99")
            ),
            GradingBandInput(
                grade="P", min_percentage=Decimal("40"), max_percentage=Decimal("59.99")
            ),
            GradingBandInput(
                grade="F", min_percentage=Decimal("0"), max_percentage=Decimal("39.99")
            ),
        ]
    )

    # 1. Pass with no grading scale -> grade MUST be None (never invented)
    tot, mx, pct, grade, status = compute_candidate_result_values(
        components=[comp_th, comp_pr],  # type: ignore[list-item]
        marks_by_component_id={
            comp_th.id: SimpleNamespace(attendance_status="present", marks_obtained=Decimal("60")),  # type: ignore[dict-item]
            comp_pr.id: SimpleNamespace(attendance_status="present", marks_obtained=Decimal("25")),  # type: ignore[dict-item]
        },
        exam_max_marks=Decimal("100"),
        exam_passing_marks=Decimal("40"),
        grading_scale=None,
    )
    assert (tot, mx, pct, grade, status) == (
        Decimal("85.00"),
        Decimal("100.00"),
        Decimal("85.00"),
        None,
        "pass",
    )

    # 2. Explicit grading scale assigns A
    _, _, _, grade_with_scale, status_with_scale = compute_candidate_result_values(
        components=[comp_th, comp_pr],  # type: ignore[list-item]
        marks_by_component_id={
            comp_th.id: SimpleNamespace(attendance_status="present", marks_obtained=Decimal("60")),  # type: ignore[dict-item]
            comp_pr.id: SimpleNamespace(attendance_status="present", marks_obtained=Decimal("25")),  # type: ignore[dict-item]
        },
        exam_max_marks=Decimal("100"),
        exam_passing_marks=Decimal("40"),
        grading_scale=scale,
    )
    assert grade_with_scale == "A"
    assert status_with_scale == "pass"

    # 3. Fails required practical component despite total >= 40
    tot_f, _, _, _, status_f = compute_candidate_result_values(
        components=[comp_th, comp_pr],  # type: ignore[list-item]
        marks_by_component_id={
            comp_th.id: SimpleNamespace(attendance_status="present", marks_obtained=Decimal("55")),  # type: ignore[dict-item]
            comp_pr.id: SimpleNamespace(attendance_status="present", marks_obtained=Decimal("8")),  # type: ignore[dict-item]
        },
        exam_max_marks=Decimal("100"),
        exam_passing_marks=Decimal("40"),
        grading_scale=scale,
    )
    assert tot_f == Decimal("63.00")
    assert status_f == "fail"

    # 4. Missing required component -> incomplete
    _, _, _, grade_inc, status_inc = compute_candidate_result_values(
        components=[comp_th, comp_pr],  # type: ignore[list-item]
        marks_by_component_id={
            comp_th.id: SimpleNamespace(attendance_status="present", marks_obtained=Decimal("50")),  # type: ignore[dict-item]
        },
        exam_max_marks=Decimal("100"),
        exam_passing_marks=Decimal("40"),
        grading_scale=scale,
    )
    assert status_inc == "incomplete"
    assert grade_inc is None

    # 5. Exempted practical component scales cleanly over theory 70 max marks
    tot_ex, mx_ex, pct_ex, grade_ex, status_ex = compute_candidate_result_values(
        components=[comp_th, comp_pr],  # type: ignore[list-item]
        marks_by_component_id={
            comp_th.id: SimpleNamespace(attendance_status="present", marks_obtained=Decimal("56")),  # type: ignore[dict-item]
            comp_pr.id: SimpleNamespace(attendance_status="exempted", marks_obtained=None),  # type: ignore[dict-item]
        },
        exam_max_marks=Decimal("100"),
        exam_passing_marks=Decimal("40"),
        grading_scale=scale,
    )
    assert (tot_ex, mx_ex, pct_ex, grade_ex, status_ex) == (
        Decimal("56.00"),
        Decimal("70.00"),
        Decimal("80.00"),
        "A",
        "pass",
    )
