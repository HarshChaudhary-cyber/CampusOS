"""Server-side, explainable student placement eligibility evaluation (`CAMPUSOS-019`)."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.modules.placement.schemas import EligibilityReasonItem, EligibilityStatus


@dataclass(frozen=True, slots=True)
class StudentAcademicSnapshot:
    student_id: UUID
    student_number: str
    student_status: str
    department_id: UUID | None
    department_code: str | None
    program_id: UUID | None
    program_code: str | None
    cohort_label: str | None
    academic_status: str | None
    published_exam_count: int
    average_published_percentage: Decimal | None
    failed_published_exam_count: int | None
    cumulative_cgpa: Decimal | None = None


@dataclass(frozen=True, slots=True)
class OpportunityCriteriaSnapshot:
    opportunity_id: UUID
    opportunity_criteria_version: int
    eligible_department_ids: tuple[UUID, ...]
    eligible_program_ids: tuple[UUID, ...]
    eligible_cohorts: tuple[str, ...]
    min_cgpa: Decimal | None
    min_percentage_score: Decimal | None
    max_active_backlogs: int | None
    drive_id: UUID | None = None
    drive_criteria_version: int | None = None
    drive_department_ids: tuple[UUID, ...] = ()
    drive_program_ids: tuple[UUID, ...] = ()
    drive_cohorts: tuple[str, ...] = ()
    drive_min_cgpa: Decimal | None = None
    drive_min_percentage: Decimal | None = None
    drive_max_backlogs: int | None = None


@dataclass(frozen=True, slots=True)
class EligibilityResult:
    student_id: UUID
    student_number: str
    opportunity_id: UUID
    drive_id: UUID | None
    eligibility_status: EligibilityStatus
    criteria_version: int
    evaluated_criteria: dict[str, Any]
    reasons: list[EligibilityReasonItem]
    can_submit_application: bool


def _intersect_or_pick(opp_vals: tuple[Any, ...], drv_vals: tuple[Any, ...]) -> tuple[Any, ...]:
    if opp_vals and drv_vals:
        return tuple(v for v in opp_vals if v in drv_vals)
    return drv_vals or opp_vals


def _strictest_min(a: Decimal | None, b: Decimal | None) -> Decimal | None:
    if a is not None and b is not None:
        return max(a, b)
    return a if a is not None else b


def _strictest_max(a: int | None, b: int | None) -> int | None:
    if a is not None and b is not None:
        return min(a, b)
    return a if a is not None else b


def evaluate_student_eligibility(
    *,
    student: StudentAcademicSnapshot,
    criteria: OpportunityCriteriaSnapshot,
) -> EligibilityResult:
    """
    Evaluate placement eligibility strictly from authoritative CampusOS records.

    - Never invents missing academic metrics.
    - Never silently interprets unknown values as eligible.
    - Never auto-rejects students purely because cumulative CGPA or published exam
      metrics do not yet exist; marks such cases `requires_review`.
    """
    reasons: list[EligibilityReasonItem] = []
    has_ineligible = False
    has_unknown = False

    eff_depts = _intersect_or_pick(criteria.eligible_department_ids, criteria.drive_department_ids)
    eff_progs = _intersect_or_pick(criteria.eligible_program_ids, criteria.drive_program_ids)
    eff_cohorts = _intersect_or_pick(criteria.eligible_cohorts, criteria.drive_cohorts)
    eff_min_cgpa = _strictest_min(criteria.min_cgpa, criteria.drive_min_cgpa)
    eff_min_pct = _strictest_min(criteria.min_percentage_score, criteria.drive_min_percentage)
    eff_max_backlogs = _strictest_max(criteria.max_active_backlogs, criteria.drive_max_backlogs)

    combined_version = criteria.opportunity_criteria_version + (
        (criteria.drive_criteria_version or 0) * 1000
    )

    # 1. Student & primary academic status
    if student.student_status != "enrolled":
        has_ineligible = True
        reasons.append(
            EligibilityReasonItem(
                rule="student_status",
                status="failed",
                message=(
                    f"Student institutional status is '{student.student_status}'; "
                    "must be 'enrolled' to apply for placements."
                ),
                observed_value=student.student_status,
                required_value="enrolled",
            )
        )
    elif (
        student.academic_status != "active"
        or student.program_id is None
        or student.department_id is None
    ):
        has_ineligible = True
        reasons.append(
            EligibilityReasonItem(
                rule="academic_association",
                status="failed",
                message=(
                    "Student does not hold an active primary academic program/department "
                    f"association (observed status: {student.academic_status or 'missing'})."
                ),
                observed_value=student.academic_status or "none",
                required_value="active",
            )
        )
    else:
        reasons.append(
            EligibilityReasonItem(
                rule="student_academic_standing",
                status="passed",
                message="Student holds an enrolled status and active primary academic association.",
                observed_value=f"{student.student_status}/{student.academic_status}",
                required_value="enrolled/active",
            )
        )

    # 2. Eligible departments
    if criteria.eligible_department_ids and criteria.drive_department_ids and not eff_depts:
        has_ineligible = True
        reasons.append(
            EligibilityReasonItem(
                rule="department",
                status="failed",
                message=(
                    "Configured drive departments and opportunity departments have no overlap."
                ),
                observed_value=student.department_code or str(student.department_id or "none"),
                required_value="non-empty department intersection",
            )
        )
    elif eff_depts:
        if student.department_id in eff_depts:
            reasons.append(
                EligibilityReasonItem(
                    rule="department",
                    status="passed",
                    message=(
                        f"Department {student.department_code or student.department_id} "
                        "is eligible."
                    ),
                    observed_value=student.department_code or str(student.department_id),
                    required_value=", ".join(str(x) for x in eff_depts),
                )
            )
        else:
            has_ineligible = True
            reasons.append(
                EligibilityReasonItem(
                    rule="department",
                    status="failed",
                    message=(
                        f"Student department ({student.department_code or 'unknown'}) is not in "
                        "the eligible departments for this opportunity/drive."
                    ),
                    observed_value=student.department_code or str(student.department_id or "none"),
                    required_value=", ".join(str(x) for x in eff_depts),
                )
            )
    else:
        reasons.append(
            EligibilityReasonItem(
                rule="department",
                status="passed",
                message="Open to all academic departments.",
            )
        )

    # 3. Eligible programs
    if criteria.eligible_program_ids and criteria.drive_program_ids and not eff_progs:
        has_ineligible = True
        reasons.append(
            EligibilityReasonItem(
                rule="program",
                status="failed",
                message="Configured drive programs and opportunity programs have no overlap.",
                observed_value=student.program_code or str(student.program_id or "none"),
                required_value="non-empty program intersection",
            )
        )
    elif eff_progs:
        if student.program_id in eff_progs:
            reasons.append(
                EligibilityReasonItem(
                    rule="program",
                    status="passed",
                    message=f"Program {student.program_code or student.program_id} is eligible.",
                    observed_value=student.program_code or str(student.program_id),
                    required_value=", ".join(str(x) for x in eff_progs),
                )
            )
        else:
            has_ineligible = True
            reasons.append(
                EligibilityReasonItem(
                    rule="program",
                    status="failed",
                    message=(
                        f"Student program ({student.program_code or 'unknown'}) is not eligible "
                        "for this opportunity/drive."
                    ),
                    observed_value=student.program_code or str(student.program_id or "none"),
                    required_value=", ".join(str(x) for x in eff_progs),
                )
            )
    else:
        reasons.append(
            EligibilityReasonItem(
                rule="program",
                status="passed",
                message="Open to all academic programs.",
            )
        )

    # 4. Eligible graduation cohorts
    if criteria.eligible_cohorts and criteria.drive_cohorts and not eff_cohorts:
        has_ineligible = True
        reasons.append(
            EligibilityReasonItem(
                rule="cohort",
                status="failed",
                message="Configured drive cohorts and opportunity cohorts have no overlap.",
                observed_value=student.cohort_label or "none",
                required_value="non-empty cohort intersection",
            )
        )
    elif eff_cohorts:
        normalized_allowed = {c.strip().lower() for c in eff_cohorts}
        stu_cohort = (student.cohort_label or "").strip().lower()
        if stu_cohort and stu_cohort in normalized_allowed:
            reasons.append(
                EligibilityReasonItem(
                    rule="cohort",
                    status="passed",
                    message=f"Cohort '{student.cohort_label}' matches eligible batches.",
                    observed_value=student.cohort_label,
                    required_value=", ".join(eff_cohorts),
                )
            )
        elif not stu_cohort:
            has_unknown = True
            reasons.append(
                EligibilityReasonItem(
                    rule="cohort",
                    status="unknown_requires_review",
                    message=(
                        "Student graduation cohort label is unavailable in CampusOS; "
                        "placement staff review is required."
                    ),
                    observed_value="unavailable",
                    required_value=", ".join(eff_cohorts),
                )
            )
        else:
            has_ineligible = True
            reasons.append(
                EligibilityReasonItem(
                    rule="cohort",
                    status="failed",
                    message=(
                        f"Student cohort '{student.cohort_label}' is outside eligible cohorts "
                        f"({', '.join(eff_cohorts)})."
                    ),
                    observed_value=student.cohort_label,
                    required_value=", ".join(eff_cohorts),
                )
            )

    # 5. Minimum CGPA criterion (only verified if an authoritative source exists)
    if eff_min_cgpa is not None:
        if student.cumulative_cgpa is None:
            has_unknown = True
            reasons.append(
                EligibilityReasonItem(
                    rule="min_cgpa",
                    status="unknown_requires_review",
                    message=(
                        f"Minimum CGPA ({eff_min_cgpa}) requires manual verification because an "
                        "authoritative cumulative CGPA is not stored for this student yet."
                    ),
                    observed_value="unavailable",
                    required_value=str(eff_min_cgpa),
                )
            )
        elif student.cumulative_cgpa >= eff_min_cgpa:
            reasons.append(
                EligibilityReasonItem(
                    rule="min_cgpa",
                    status="passed",
                    message=(
                        f"Cumulative CGPA {student.cumulative_cgpa} meets minimum {eff_min_cgpa}."
                    ),
                    observed_value=str(student.cumulative_cgpa),
                    required_value=str(eff_min_cgpa),
                )
            )
        else:
            has_ineligible = True
            reasons.append(
                EligibilityReasonItem(
                    rule="min_cgpa",
                    status="failed",
                    message=(
                        f"Cumulative CGPA {student.cumulative_cgpa} is below required "
                        f"minimum {eff_min_cgpa}."
                    ),
                    observed_value=str(student.cumulative_cgpa),
                    required_value=str(eff_min_cgpa),
                )
            )

    # 6. Published examination percentage score (authoritative Examinations module results)
    if eff_min_pct is not None:
        if student.published_exam_count <= 0 or student.average_published_percentage is None:
            has_unknown = True
            reasons.append(
                EligibilityReasonItem(
                    rule="min_percentage_score",
                    status="unknown_requires_review",
                    message=(
                        f"Minimum published exam score ({eff_min_pct}%) cannot be auto-verified: "
                        "no published examination results exist yet for this student."
                    ),
                    observed_value="unavailable",
                    required_value=f"{eff_min_pct}%",
                )
            )
        elif student.average_published_percentage >= eff_min_pct:
            reasons.append(
                EligibilityReasonItem(
                    rule="min_percentage_score",
                    status="passed",
                    message=(
                        f"Published exam average ({student.average_published_percentage:.2f}%) "
                        f"meets minimum ({eff_min_pct}%)."
                    ),
                    observed_value=f"{student.average_published_percentage:.2f}%",
                    required_value=f"{eff_min_pct}%",
                )
            )
        else:
            has_ineligible = True
            reasons.append(
                EligibilityReasonItem(
                    rule="min_percentage_score",
                    status="failed",
                    message=(
                        f"Published exam average ({student.average_published_percentage:.2f}%) "
                        f"is below required minimum ({eff_min_pct}%)."
                    ),
                    observed_value=f"{student.average_published_percentage:.2f}%",
                    required_value=f"{eff_min_pct}%",
                )
            )

    # 7. Active backlogs from published examination results
    if eff_max_backlogs is not None:
        if student.published_exam_count <= 0 or student.failed_published_exam_count is None:
            has_unknown = True
            reasons.append(
                EligibilityReasonItem(
                    rule="max_active_backlogs",
                    status="unknown_requires_review",
                    message=(
                        f"Backlog limit (max {eff_max_backlogs}) requires staff review: "
                        "no published examination results are available for this student."
                    ),
                    observed_value="unavailable",
                    required_value=str(eff_max_backlogs),
                )
            )
        elif student.failed_published_exam_count <= eff_max_backlogs:
            reasons.append(
                EligibilityReasonItem(
                    rule="max_active_backlogs",
                    status="passed",
                    message=(
                        f"Published non-passing exam count ({student.failed_published_exam_count}) "
                        f"is within allowed limit ({eff_max_backlogs})."
                    ),
                    observed_value=str(student.failed_published_exam_count),
                    required_value=str(eff_max_backlogs),
                )
            )
        else:
            has_ineligible = True
            reasons.append(
                EligibilityReasonItem(
                    rule="max_active_backlogs",
                    status="failed",
                    message=(
                        f"Published non-passing exam count ({student.failed_published_exam_count}) "
                        f"exceeds allowed limit ({eff_max_backlogs})."
                    ),
                    observed_value=str(student.failed_published_exam_count),
                    required_value=str(eff_max_backlogs),
                )
            )

    if has_ineligible:
        final_status: EligibilityStatus = "ineligible"
    elif has_unknown:
        final_status = "requires_review"
    else:
        final_status = "eligible"

    criteria_dict = {
        "opportunity_criteria_version": criteria.opportunity_criteria_version,
        "drive_criteria_version": criteria.drive_criteria_version,
        "eligible_department_ids": [str(d) for d in eff_depts],
        "eligible_program_ids": [str(p) for p in eff_progs],
        "eligible_cohorts": list(eff_cohorts),
        "min_cgpa": str(eff_min_cgpa) if eff_min_cgpa is not None else None,
        "min_percentage_score": str(eff_min_pct) if eff_min_pct is not None else None,
        "max_active_backlogs": eff_max_backlogs,
    }

    return EligibilityResult(
        student_id=student.student_id,
        student_number=student.student_number,
        opportunity_id=criteria.opportunity_id,
        drive_id=criteria.drive_id,
        eligibility_status=final_status,
        criteria_version=combined_version,
        evaluated_criteria=criteria_dict,
        reasons=reasons,
        can_submit_application=final_status in ("eligible", "requires_review"),
    )
