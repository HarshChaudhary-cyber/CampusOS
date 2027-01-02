import uuid
from datetime import UTC, date, datetime, time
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
from app.modules.examinations.service import (
    _advisory_lock_key,
    resolve_session_utc_interval,
    utc_intervals_overlap,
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


def test_resolve_session_utc_interval_and_cross_timezone_overlaps() -> None:
    # 1. Same instant expressed in UTC (04:00-07:00) and Asia/Kolkata (09:30-12:30)
    ist_s, ist_e = resolve_session_utc_interval(
        date(2026, 12, 10), time(9, 30), time(12, 30), "Asia/Kolkata"
    )
    utc_s, utc_e = resolve_session_utc_interval(
        date(2026, 12, 10), time(4, 0), time(7, 0), "UTC"
    )
    assert ist_s == datetime(2026, 12, 10, 4, 0, tzinfo=UTC)
    assert ist_e == datetime(2026, 12, 10, 7, 0, tzinfo=UTC)
    assert (ist_s, ist_e) == (utc_s, utc_e)
    assert utc_intervals_overlap(ist_s, ist_e, utc_s, utc_e) is True

    # 2. Same local clock strings (09:30-11:30) in IST vs UTC are non-overlapping in UTC
    utc_later_s, utc_later_e = resolve_session_utc_interval(
        date(2026, 12, 10), time(9, 30), time(11, 30), "UTC"
    )
    assert utc_intervals_overlap(ist_s, ist_e, utc_later_s, utc_later_e) is False

    # 3. Half-open boundary: [04:00Z, 07:00Z) vs [07:00Z, 09:00Z) do NOT overlap
    ist_next_s, ist_next_e = resolve_session_utc_interval(
        date(2026, 12, 10), time(12, 30), time(14, 30), "Asia/Kolkata"
    )
    assert ist_next_s == utc_e
    assert utc_intervals_overlap(utc_s, utc_e, ist_next_s, ist_next_e) is False

    # 4. UTC date-boundary rollover: 2026-12-11 00:30-02:30 IST == 2026-12-10 19:00-21:00 UTC
    ist_night_s, ist_night_e = resolve_session_utc_interval(
        date(2026, 12, 11), time(0, 30), time(2, 30), "Asia/Kolkata"
    )
    utc_eve_s, utc_eve_e = resolve_session_utc_interval(
        date(2026, 12, 10), time(20, 0), time(22, 0), "UTC"
    )
    assert ist_night_s == datetime(2026, 12, 10, 19, 0, tzinfo=UTC)
    assert utc_intervals_overlap(ist_night_s, ist_night_e, utc_eve_s, utc_eve_e) is True

    # 5. DST nonexistent & ambiguous intervals fail closed without silent fold fallback
    with pytest.raises(ValueError, match="spring-forward"):
        resolve_session_utc_interval(
            date(2026, 3, 29), time(0, 30), time(2, 30), "Europe/London"
        )
    with pytest.raises(ValueError, match="ambiguous"):
        resolve_session_utc_interval(
            date(2026, 10, 25), time(0, 30), time(2, 30), "Europe/London"
        )

    # 6. Unknown timezone fails closed
    with pytest.raises(ValueError, match="Invalid IANA timezone"):
        resolve_session_utc_interval(date(2026, 12, 10), time(9, 0), time(11, 0), "Mars/Olympus")

    # 7. Deterministic advisory lock key across calls and resource kinds
    tid = uuid.UUID("11111111-1111-1111-1111-111111111111")
    rid = uuid.UUID("22222222-2222-2222-2222-222222222222")
    assert _advisory_lock_key("room", tid, rid) == _advisory_lock_key("room", tid, rid)
    assert _advisory_lock_key("room", tid, rid) != _advisory_lock_key("invig", tid, rid)


@pytest.mark.asyncio
async def test_transition_examination_blocks_workflow_gated_targets() -> None:
    from contextlib import asynccontextmanager

    from app.core.errors import CampusOSError
    from app.core.tenancy import TenantContext
    from app.modules.examinations.schemas import ExaminationTransitionRequest
    from app.modules.examinations.service import (
        _ALLOWED_EXAM_TRANSITIONS,
        ExaminationManagementService,
    )

    # Generic transition map must not allow direct entry into verified/approved/published
    assert "verified" not in _ALLOWED_EXAM_TRANSITIONS["marks_entry"]
    assert "approved" not in _ALLOWED_EXAM_TRANSITIONS["verified"]
    assert "published" not in _ALLOWED_EXAM_TRANSITIONS["approved"]
    assert _ALLOWED_EXAM_TRANSITIONS["published"] == {"archived"}

    tenant_id = uuid.uuid4()
    dept_cs = uuid.uuid4()
    exam_id = uuid.uuid4()
    tenant_ctx = TenantContext(tenant_id=tenant_id, tenant_slug="alpha", source="test")
    controller = UserIdentity(
        user_id=uuid.uuid4(),
        tenant_id=tenant_id,
        email="ctrl@alpha.edu",
        membership_status="active",
        roles=(
            RoleBinding(
                role=RoleKey.EXAM_CONTROLLER,
                scope_type=PermissionScope.INSTITUTION,
                scope_id=None,
            ),
        ),
    )
    faculty = UserIdentity(
        user_id=uuid.uuid4(),
        tenant_id=tenant_id,
        email="fac@alpha.edu",
        membership_status="active",
        roles=(
            RoleBinding(
                role=RoleKey.FACULTY,
                scope_type=PermissionScope.DEPARTMENT,
                scope_id=dept_cs,
            ),
        ),
    )

    def _make_exam(st: str) -> SimpleNamespace:
        return SimpleNamespace(
            id=exam_id,
            tenant_id=tenant_id,
            cycle_id=uuid.uuid4(),
            department_id=dept_cs,
            course_id=uuid.uuid4(),
            course_section_id=uuid.uuid4(),
            primary_examiner_user_id=None,
            status=st,
            updated_by_user_id=None,
        )

    class _FakeExecResult:
        def __init__(self, scalar=None) -> None:
            self._scalar = scalar

        def scalar_one_or_none(self):
            return self._scalar

    class _FakeDbMgr:
        def __init__(self, exam_obj: SimpleNamespace, *, extra_scalar=None) -> None:
            self.exam = exam_obj
            self.extra = extra_scalar

        @asynccontextmanager
        async def tenant_session(self, _tenant_ctx):
            mgr = self

            class _FakeSession:
                def __init__(self) -> None:
                    self._calls = 0

                async def execute(self, *_args, **_kwargs):
                    self._calls += 1
                    if self._calls == 1:
                        return _FakeExecResult(mgr.exam)
                    return _FakeExecResult(mgr.extra)

                def add(self, _obj) -> None:
                    return None

            yield _FakeSession()

        @asynccontextmanager
        async def unscoped_session(self):
            class _AuditSession:
                async def execute(self, *_args, **_kwargs):
                    return _FakeExecResult()

                def add(self, _obj) -> None:
                    return None

            yield _AuditSession()

    for current_status, target_status, expected_code in (
        ("marks_entry", "verified", "EXAM_VERIFICATION_WORKFLOW_REQUIRED"),
        ("verified", "approved", "EXAM_APPROVAL_WORKFLOW_REQUIRED"),
        ("approved", "published", "EXAM_PUBLICATION_WORKFLOW_REQUIRED"),
    ):
        svc = ExaminationManagementService(_FakeDbMgr(_make_exam(current_status)))  # type: ignore[arg-type]
        with pytest.raises(CampusOSError) as exc_info:
            await svc.transition_examination(
                identity=controller,
                tenant_ctx=tenant_ctx,
                examination_id=exam_id,
                payload=ExaminationTransitionRequest(target_status=target_status),  # type: ignore[arg-type]
            )
        assert exc_info.value.status_code == 409
        assert exc_info.value.code == expected_code

        # Unauthorized actor is still denied with 403 before lifecycle errors
        with pytest.raises(CampusOSError) as auth_exc:
            await svc.transition_examination(
                identity=faculty,
                tenant_ctx=tenant_ctx,
                examination_id=exam_id,
                payload=ExaminationTransitionRequest(target_status=target_status),  # type: ignore[arg-type]
            )
        assert auth_exc.value.status_code == 403

    # Reopening marks entry from verified is blocked when approved/published results exist
    svc_reopen = ExaminationManagementService(
        _FakeDbMgr(_make_exam("verified"), extra_scalar=uuid.uuid4())  # type: ignore[arg-type]
    )
    with pytest.raises(CampusOSError) as reopen_exc:
        await svc_reopen.transition_examination(
            identity=controller,
            tenant_ctx=tenant_ctx,
            examination_id=exam_id,
            payload=ExaminationTransitionRequest(target_status="marks_entry"),
        )
    assert reopen_exc.value.status_code == 409
    assert reopen_exc.value.code == "INVALID_EXAM_TRANSITION"
