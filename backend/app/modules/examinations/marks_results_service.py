from contextlib import nullcontext
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, case, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.security import UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.academics.models import AcademicTerm, Course, CourseSection
from app.modules.admissions.models import Applicant
from app.modules.auth.models import User
from app.modules.examinations.access_helpers import (
    add_exam_audit_event,
    assert_exam_access,
    exam_assignment_filter_clause,
    raise_exam_conflict,
)
from app.modules.examinations.models import (
    Examination,
    ExaminationAssessmentComponent,
    ExaminationAuditEvent,
    ExaminationCandidate,
    ExaminationCycle,
    ExaminationMark,
    ExaminationResult,
    ExaminationSeating,
)
from app.modules.examinations.schemas import (
    BulkMarksUpsertRequest,
    ExaminationAuditEventItem,
    ExaminationMarkItem,
    ExaminationResultItem,
    ExaminationSummaryReportItem,
    GradingScaleConfig,
    MarksVerifyRequest,
    ResultApproveRequest,
    ResultCalculateRequest,
    ResultCorrectRequest,
    ResultPublishRequest,
    StudentPublishedResultItem,
    StudentPublishedResultListResponse,
)
from app.modules.sis.models import Student


def resolve_grade_from_scale(
    percentage: Decimal,
    scale: GradingScaleConfig | None,
) -> str | None:
    """
    Match `percentage` against an explicitly configured `GradingScaleConfig`.
    Returns `None` when no institutional grading scale is configured (no hardcoded scale).
    """
    if scale is None:
        return None
    for band in scale.bands:
        if band.min_percentage <= percentage <= band.max_percentage:
            return band.grade
    return None


def compute_candidate_result_values(
    *,
    components: list[ExaminationAssessmentComponent],
    marks_by_component_id: dict[UUID, ExaminationMark],
    exam_max_marks: Decimal,
    exam_passing_marks: Decimal,
    grading_scale: GradingScaleConfig | None,
) -> tuple[Decimal, Decimal, Decimal, str | None, str]:
    """
    Pure deterministic calculator for candidate total marks, max marks, percentage,
    optional explicit-scale grade, and `result_status` (`pass`/`fail`/`absent`/`incomplete`).
    """
    total_obtained = Decimal("0.00")
    effective_max = Decimal("0.00")
    required_missing = False
    all_absent = True
    failed_component = False

    for comp in components:
        mark = marks_by_component_id.get(comp.id)
        if mark is None:
            if comp.is_required:
                required_missing = True
            effective_max += comp.max_marks
            continue

        if mark.attendance_status == "exempted":
            continue

        effective_max += comp.max_marks
        if mark.attendance_status == "absent":
            if comp.is_required:
                failed_component = True
            continue

        all_absent = False
        obtained = mark.marks_obtained if mark.marks_obtained is not None else Decimal("0.00")
        total_obtained += obtained
        if obtained < comp.passing_marks:
            failed_component = True

    max_for_calc = effective_max if effective_max > Decimal("0") else exam_max_marks
    if max_for_calc <= Decimal("0"):
        max_for_calc = Decimal("1.00")

    percentage = ((total_obtained / max_for_calc) * Decimal("100")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    if percentage > Decimal("100.00"):
        percentage = Decimal("100.00")

    if required_missing:
        result_status = "incomplete"
        grade = None
    elif all_absent:
        result_status = "absent"
        grade = resolve_grade_from_scale(percentage, grading_scale)
    elif failed_component or total_obtained < exam_passing_marks:
        result_status = "fail"
        grade = resolve_grade_from_scale(percentage, grading_scale)
    else:
        result_status = "pass"
        grade = resolve_grade_from_scale(percentage, grading_scale)

    return (
        total_obtained.quantize(Decimal("0.01")),
        max_for_calc.quantize(Decimal("0.01")),
        percentage,
        grade,
        result_status,
    )


class ExaminationMarksResultsService:
    """
    Service layer for Marks Entry, Verification, Result Calculation, Maker-Checker
    Approval, Result Publication, Post-Publication Audited Corrections, Student Self-View,
    Reports, and Audit Events (CAMPUSOS-015).
    """

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db_manager = db_manager

    # -----------------------------------------------------------------------
    # Marks Entry & Verification
    # -----------------------------------------------------------------------

    async def list_marks(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        examination_id: UUID,
        candidate_id: UUID | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[list[ExaminationMarkItem], int]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            exam = (
                await db.execute(
                    select(Examination).where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == examination_id,
                    )
                )
            ).scalar_one_or_none()
            if exam is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_NOT_FOUND",
                    title="Examination Not Found",
                    detail="Examination does not exist.",
                )
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.exam.view",
                exam=exam,
                db_manager=self._db_manager,
            )

            filters = [
                ExaminationMark.tenant_id == tenant_ctx.tenant_id,
                ExaminationMark.examination_id == exam.id,
            ]
            if candidate_id is not None:
                filters.append(ExaminationMark.candidate_id == candidate_id)

            total = (
                await db.execute(select(func.count(ExaminationMark.id)).where(*filters))
            ).scalar_one()
            rows = (
                await db.execute(
                    select(
                        ExaminationMark,
                        ExaminationAssessmentComponent.code,
                        ExaminationAssessmentComponent.name,
                        Student.student_number,
                        func.coalesce(Student.preferred_name, Applicant.full_name),
                    )
                    .join(
                        ExaminationAssessmentComponent,
                        and_(
                            ExaminationAssessmentComponent.tenant_id == ExaminationMark.tenant_id,
                            ExaminationAssessmentComponent.id == ExaminationMark.component_id,
                        ),
                    )
                    .join(
                        Student,
                        and_(
                            Student.tenant_id == ExaminationMark.tenant_id,
                            Student.id == ExaminationMark.student_id,
                        ),
                    )
                    .join(
                        Applicant,
                        and_(
                            Applicant.tenant_id == Student.tenant_id,
                            Applicant.id == Student.applicant_id,
                        ),
                    )
                    .where(*filters)
                    .order_by(
                        Student.student_number.asc(),
                        ExaminationAssessmentComponent.display_order.asc(),
                    )
                    .limit(limit)
                    .offset(offset)
                )
            ).all()

            items = [
                ExaminationMarkItem(
                    id=mark.id,
                    examination_id=mark.examination_id,
                    component_id=mark.component_id,
                    component_code=comp_code,
                    component_name=comp_name,
                    candidate_id=mark.candidate_id,
                    student_id=mark.student_id,
                    student_number=stu_num,
                    student_full_name=stu_name,
                    attendance_status=mark.attendance_status,  # type: ignore[arg-type]
                    marks_obtained=mark.marks_obtained,
                    max_marks_snapshot=mark.max_marks_snapshot,
                    status=mark.status,  # type: ignore[arg-type]
                    moderation_delta=mark.moderation_delta,
                    moderation_reason=mark.moderation_reason,
                    remarks=mark.remarks,
                    entered_by_user_id=mark.entered_by_user_id,
                    entered_at=mark.entered_at,
                    verified_by_user_id=mark.verified_by_user_id,
                    verified_at=mark.verified_at,
                    updated_at=mark.updated_at,
                )
                for mark, comp_code, comp_name, stu_num, stu_name in rows
            ]
            return items, int(total)

    async def upsert_marks(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        examination_id: UUID,
        payload: BulkMarksUpsertRequest,
    ) -> list[ExaminationMarkItem]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            exam = (
                await db.execute(
                    select(Examination)
                    .where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == examination_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if exam is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_NOT_FOUND",
                    title="Examination Not Found",
                    detail="Examination does not exist.",
                )
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.marks.enter",
                exam=exam,
                db_manager=self._db_manager,
            )
            if exam.status not in ("active", "marks_entry"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="EXAM_NOT_OPEN_FOR_MARKS",
                    title="Marks Entry Closed",
                    detail=(
                        f"Marks can only be entered when examination is 'active' or "
                        f"'marks_entry' (current status: '{exam.status}')."
                    ),
                )

            comp_by_id = {
                c.id: c
                for c in (
                    await db.execute(
                        select(ExaminationAssessmentComponent).where(
                            ExaminationAssessmentComponent.tenant_id == tenant_ctx.tenant_id,
                            ExaminationAssessmentComponent.examination_id == exam.id,
                        )
                    )
                )
                .scalars()
                .all()
            }
            cand_ids = list({e.candidate_id for e in payload.entries})
            cand_by_id = {
                c.id: c
                for c in (
                    await db.execute(
                        select(ExaminationCandidate)
                        .where(
                            ExaminationCandidate.tenant_id == tenant_ctx.tenant_id,
                            ExaminationCandidate.examination_id == exam.id,
                            ExaminationCandidate.id.in_(cand_ids),
                        )
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            }
            existing_marks = {
                (m.candidate_id, m.component_id): m
                for m in (
                    await db.execute(
                        select(ExaminationMark)
                        .where(
                            ExaminationMark.tenant_id == tenant_ctx.tenant_id,
                            ExaminationMark.examination_id == exam.id,
                            ExaminationMark.candidate_id.in_(cand_ids),
                        )
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            }

            now = datetime.now(UTC)
            target_status = "submitted" if payload.submit_for_verification else "draft"

            for entry in payload.entries:
                comp = comp_by_id.get(entry.component_id)
                if comp is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="EXAM_COMPONENT_NOT_FOUND",
                        title="Component Not Found",
                        detail=f"Component '{entry.component_id}' does not belong to this exam.",
                    )
                cand = cand_by_id.get(entry.candidate_id)
                if cand is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="EXAM_CANDIDATE_NOT_FOUND",
                        title="Candidate Not Found",
                        detail=f"Candidate '{entry.candidate_id}' does not belong to this exam.",
                    )
                if (
                    cand.eligibility_status not in ("eligible", "exempted")
                    or cand.enrollment_status != "enrolled"
                ):
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        code="EXAM_CANDIDATE_NOT_ELIGIBLE",
                        title="Candidate Not Eligible",
                        detail=(
                            f"Cannot enter marks for ineligible/withdrawn candidate '{cand.id}'."
                        ),
                    )
                if entry.attendance_status == "present":
                    assert entry.marks_obtained is not None
                    if entry.marks_obtained < Decimal("0") or entry.marks_obtained > comp.max_marks:
                        raise CampusOSError(
                            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            code="EXAM_MARK_OUT_OF_RANGE",
                            title="Marks Exceed Maximum",
                            detail=(
                                f"Entered marks ({entry.marks_obtained}) exceed component "
                                f"'{comp.code}' maximum ({comp.max_marks})."
                            ),
                        )

                existing = existing_marks.get((cand.id, comp.id))
                if existing is not None:
                    if existing.status in ("verified", "moderated"):
                        raise CampusOSError(
                            status_code=status.HTTP_409_CONFLICT,
                            code="EXAM_MARKS_ALREADY_VERIFIED",
                            title="Marks Already Verified",
                            detail=(
                                "Verified marks cannot be overwritten directly via marks entry."
                            ),
                        )
                    existing.attendance_status = entry.attendance_status
                    existing.marks_obtained = entry.marks_obtained
                    existing.max_marks_snapshot = comp.max_marks
                    existing.status = target_status
                    existing.remarks = entry.remarks
                    existing.entered_by_user_id = identity.user_id
                    existing.entered_at = now
                    existing.updated_by_user_id = identity.user_id
                else:
                    db.add(
                        ExaminationMark(
                            tenant_id=tenant_ctx.tenant_id,
                            examination_id=exam.id,
                            component_id=comp.id,
                            candidate_id=cand.id,
                            student_id=cand.student_id,
                            attendance_status=entry.attendance_status,
                            marks_obtained=entry.marks_obtained,
                            max_marks_snapshot=comp.max_marks,
                            status=target_status,
                            remarks=entry.remarks,
                            entered_by_user_id=identity.user_id,
                            entered_at=now,
                            created_by_user_id=identity.user_id,
                            updated_by_user_id=identity.user_id,
                        )
                    )

            if payload.submit_for_verification or exam.status == "active":
                exam.status = "marks_entry"
                exam.updated_by_user_id = identity.user_id

            add_exam_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="marks_entered",
                cycle_id=exam.cycle_id,
                examination_id=exam.id,
                new_value={
                    "entries_count": len(payload.entries),
                    "mark_status": target_status,
                },
            )
            try:
                await db.flush()
            except DBAPIError as exc:
                raise_exam_conflict(exc, fallback_detail="Could not save examination marks.")

        items, _ = await self.list_marks(
            identity=identity, tenant_ctx=tenant_ctx, examination_id=examination_id
        )
        return items

    async def verify_marks(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        examination_id: UUID,
        payload: MarksVerifyRequest,
    ) -> list[ExaminationMarkItem]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            exam = (
                await db.execute(
                    select(Examination)
                    .where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == examination_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if exam is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_NOT_FOUND",
                    title="Examination Not Found",
                    detail="Examination does not exist.",
                )
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.marks.verify",
                exam=exam,
                db_manager=self._db_manager,
            )
            if exam.status not in ("active", "marks_entry", "verified"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="EXAM_NOT_VERIFYABLE",
                    title="Marks Cannot Be Verified",
                    detail=f"Cannot verify marks while examination is '{exam.status}'.",
                )

            mark_filters = [
                ExaminationMark.tenant_id == tenant_ctx.tenant_id,
                ExaminationMark.examination_id == exam.id,
            ]
            if payload.candidate_ids:
                mark_filters.append(ExaminationMark.candidate_id.in_(payload.candidate_ids))

            marks = (
                (await db.execute(select(ExaminationMark).where(*mark_filters).with_for_update()))
                .scalars()
                .all()
            )
            if not marks:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="NO_MARKS_TO_VERIFY",
                    title="No Marks Entered",
                    detail="Enter candidate marks before verifying.",
                )

            now = datetime.now(UTC)
            verified_count = 0
            for mark in marks:
                if mark.status != "verified":
                    mark.status = "verified"
                    mark.verified_by_user_id = identity.user_id
                    mark.verified_at = now
                    mark.updated_by_user_id = identity.user_id
                    verified_count += 1

            exam.status = "verified"
            exam.updated_by_user_id = identity.user_id

            add_exam_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="marks_verified",
                cycle_id=exam.cycle_id,
                examination_id=exam.id,
                new_value={"verified_count": verified_count},
                reason=payload.notes,
            )
            try:
                await db.flush()
            except DBAPIError as exc:
                raise_exam_conflict(exc, fallback_detail="Could not verify marks.")

        items, _ = await self.list_marks(
            identity=identity, tenant_ctx=tenant_ctx, examination_id=examination_id
        )
        return items

    # -----------------------------------------------------------------------
    # Result Calculation, Maker-Checker Approval, Publication & Correction
    # -----------------------------------------------------------------------

    async def _hydrate_result_items(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        examination_id: UUID | None = None,
        cycle_id: UUID | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[list[ExaminationResultItem], int]:
        filters = [ExaminationResult.tenant_id == tenant_id]
        if examination_id is not None:
            filters.append(ExaminationResult.examination_id == examination_id)
        if cycle_id is not None:
            filters.append(Examination.cycle_id == cycle_id)

        base_q = (
            select(
                ExaminationResult,
                Examination.code,
                Examination.title,
                Examination.cycle_id,
                ExaminationCycle.code,
                ExaminationCycle.name,
                Course.code,
                Course.title,
                CourseSection.section_code,
                Student.student_number,
                func.coalesce(Student.preferred_name, Applicant.full_name),
            )
            .join(
                Examination,
                and_(
                    Examination.tenant_id == ExaminationResult.tenant_id,
                    Examination.id == ExaminationResult.examination_id,
                ),
            )
            .join(
                ExaminationCycle,
                and_(
                    ExaminationCycle.tenant_id == Examination.tenant_id,
                    ExaminationCycle.id == Examination.cycle_id,
                ),
            )
            .join(
                Course,
                and_(
                    Course.tenant_id == Examination.tenant_id,
                    Course.id == Examination.course_id,
                ),
            )
            .join(
                CourseSection,
                and_(
                    CourseSection.tenant_id == Examination.tenant_id,
                    CourseSection.id == Examination.course_section_id,
                ),
            )
            .join(
                Student,
                and_(
                    Student.tenant_id == ExaminationResult.tenant_id,
                    Student.id == ExaminationResult.student_id,
                ),
            )
            .join(
                Applicant,
                and_(
                    Applicant.tenant_id == Student.tenant_id,
                    Applicant.id == Student.applicant_id,
                ),
            )
            .where(*filters)
        )
        total = (await db.execute(select(func.count()).select_from(base_q.subquery()))).scalar_one()
        rows = (
            await db.execute(
                base_q.order_by(Student.student_number.asc()).limit(limit).offset(offset)
            )
        ).all()
        items = [
            ExaminationResultItem(
                id=res.id,
                examination_id=res.examination_id,
                examination_code=exam_code,
                examination_title=exam_title,
                cycle_id=c_id,
                cycle_code=c_code,
                cycle_name=c_name,
                course_code=course_code,
                course_title=course_title,
                section_code=sec_code,
                candidate_id=res.candidate_id,
                student_id=res.student_id,
                student_number=stu_num,
                student_full_name=stu_name,
                total_marks_obtained=res.total_marks_obtained,
                max_marks=res.max_marks,
                percentage=res.percentage,
                grade=res.grade,
                result_status=res.result_status,  # type: ignore[arg-type]
                approval_status=res.approval_status,  # type: ignore[arg-type]
                calculated_at=res.calculated_at,
                approved_at=res.approved_at,
                is_published=res.is_published,
                published_at=res.published_at,
                last_corrected_at=res.last_corrected_at,
                last_correction_reason=res.last_correction_reason,
            )
            for (
                res,
                exam_code,
                exam_title,
                c_id,
                c_code,
                c_name,
                course_code,
                course_title,
                sec_code,
                stu_num,
                stu_name,
            ) in rows
        ]
        return items, int(total)

    async def list_examination_results(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        examination_id: UUID,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[list[ExaminationResultItem], int]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            exam = (
                await db.execute(
                    select(Examination).where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == examination_id,
                    )
                )
            ).scalar_one_or_none()
            if exam is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_NOT_FOUND",
                    title="Examination Not Found",
                    detail="Examination does not exist.",
                )
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.exam.view",
                exam=exam,
                db_manager=self._db_manager,
            )
            return await self._hydrate_result_items(
                db,
                tenant_id=tenant_ctx.tenant_id,
                examination_id=exam.id,
                limit=limit,
                offset=offset,
            )

    async def calculate_results(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        examination_id: UUID,
        payload: ResultCalculateRequest,
    ) -> list[ExaminationResultItem]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            exam = (
                await db.execute(
                    select(Examination)
                    .where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == examination_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if exam is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_NOT_FOUND",
                    title="Examination Not Found",
                    detail="Examination does not exist.",
                )
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.marks.verify",
                exam=exam,
                db_manager=self._db_manager,
            )
            cycle = (
                await db.execute(
                    select(ExaminationCycle).where(
                        ExaminationCycle.tenant_id == tenant_ctx.tenant_id,
                        ExaminationCycle.id == exam.cycle_id,
                    )
                )
            ).scalar_one()
            scale = (
                GradingScaleConfig.model_validate(cycle.grading_scale_json)
                if cycle.grading_scale_json is not None
                else None
            )
            components = (
                (
                    await db.execute(
                        select(ExaminationAssessmentComponent)
                        .where(
                            ExaminationAssessmentComponent.tenant_id == tenant_ctx.tenant_id,
                            ExaminationAssessmentComponent.examination_id == exam.id,
                        )
                        .order_by(ExaminationAssessmentComponent.display_order.asc())
                    )
                )
                .scalars()
                .all()
            )

            cand_filters = [
                ExaminationCandidate.tenant_id == tenant_ctx.tenant_id,
                ExaminationCandidate.examination_id == exam.id,
                ExaminationCandidate.eligibility_status.in_(["eligible", "exempted"]),
                ExaminationCandidate.enrollment_status == "enrolled",
            ]
            if payload.candidate_ids:
                cand_filters.append(ExaminationCandidate.id.in_(payload.candidate_ids))

            cands = (
                (
                    await db.execute(
                        select(ExaminationCandidate).where(*cand_filters).with_for_update()
                    )
                )
                .scalars()
                .all()
            )
            if not cands:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="NO_ELIGIBLE_CANDIDATES",
                    title="No Eligible Candidates",
                    detail="No eligible candidates exist to calculate results for.",
                )

            all_marks = (
                (
                    await db.execute(
                        select(ExaminationMark).where(
                            ExaminationMark.tenant_id == tenant_ctx.tenant_id,
                            ExaminationMark.examination_id == exam.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            marks_by_cand: dict[UUID, dict[UUID, ExaminationMark]] = {}
            for m in all_marks:
                marks_by_cand.setdefault(m.candidate_id, {})[m.component_id] = m

            existing_results = {
                r.candidate_id: r
                for r in (
                    await db.execute(
                        select(ExaminationResult)
                        .where(
                            ExaminationResult.tenant_id == tenant_ctx.tenant_id,
                            ExaminationResult.examination_id == exam.id,
                        )
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            }

            now = datetime.now(UTC)
            calculated_count = 0
            for cand in cands:
                existing_res = existing_results.get(cand.id)
                if existing_res is not None and existing_res.is_published:
                    # Leave already-published results untouched; post-publication corrections
                    # must go through correct_published_result.
                    continue

                total_obt, max_m, pct, grade, res_status = compute_candidate_result_values(
                    components=components,
                    marks_by_component_id=marks_by_cand.get(cand.id, {}),
                    exam_max_marks=exam.max_marks,
                    exam_passing_marks=exam.passing_marks,
                    grading_scale=scale,
                )
                if existing_res is None:
                    db.add(
                        ExaminationResult(
                            tenant_id=tenant_ctx.tenant_id,
                            examination_id=exam.id,
                            candidate_id=cand.id,
                            student_id=cand.student_id,
                            total_marks_obtained=total_obt,
                            max_marks=max_m,
                            percentage=pct,
                            grade=grade,
                            result_status=res_status,
                            approval_status="pending",
                            calculated_at=now,
                            calculated_by_user_id=identity.user_id,
                            is_published=False,
                            created_by_user_id=identity.user_id,
                            updated_by_user_id=identity.user_id,
                        )
                    )
                else:
                    existing_res.total_marks_obtained = total_obt
                    existing_res.max_marks = max_m
                    existing_res.percentage = pct
                    existing_res.grade = grade
                    existing_res.result_status = res_status
                    existing_res.approval_status = "pending"
                    existing_res.calculated_at = now
                    existing_res.calculated_by_user_id = identity.user_id
                    existing_res.updated_by_user_id = identity.user_id
                calculated_count += 1

            add_exam_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="results_calculated",
                cycle_id=exam.cycle_id,
                examination_id=exam.id,
                new_value={"calculated_count": calculated_count},
            )
            try:
                await db.flush()
            except DBAPIError as exc:
                raise_exam_conflict(exc, fallback_detail="Could not calculate results.")

        items, _ = await self._hydrate_result_items_tx(
            tenant_ctx=tenant_ctx, examination_id=examination_id
        )
        return items

    async def _hydrate_result_items_tx(
        self, *, tenant_ctx: TenantContext, examination_id: UUID
    ) -> tuple[list[ExaminationResultItem], int]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            return await self._hydrate_result_items(
                db, tenant_id=tenant_ctx.tenant_id, examination_id=examination_id
            )

    async def approve_results(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        examination_id: UUID,
        payload: ResultApproveRequest,
        session: AsyncSession | None = None,
    ) -> list[ExaminationResultItem]:
        cm = (
            nullcontext(session)
            if session is not None
            else self._db_manager.tenant_session(tenant_ctx)
        )
        async with cm as db:
            exam = (
                await db.execute(
                    select(Examination)
                    .where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == examination_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if exam is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_NOT_FOUND",
                    title="Examination Not Found",
                    detail="Examination does not exist.",
                )
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.results.approve",
                exam=exam,
                db_manager=self._db_manager,
            )
            cycle = (
                await db.execute(
                    select(ExaminationCycle).where(
                        ExaminationCycle.tenant_id == tenant_ctx.tenant_id,
                        ExaminationCycle.id == exam.cycle_id,
                    )
                )
            ).scalar_one()

            res_filters = [
                ExaminationResult.tenant_id == tenant_ctx.tenant_id,
                ExaminationResult.examination_id == exam.id,
                ExaminationResult.is_published.is_(False),
            ]
            if payload.candidate_ids:
                res_filters.append(ExaminationResult.candidate_id.in_(payload.candidate_ids))

            results = (
                (await db.execute(select(ExaminationResult).where(*res_filters).with_for_update()))
                .scalars()
                .all()
            )
            if not results:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="NO_RESULTS_TO_APPROVE",
                    title="No Calculated Results",
                    detail="Calculate candidate results before approval.",
                )

            withhold_set = set(payload.withhold_candidate_ids or ())
            marks_rows = (
                (
                    await db.execute(
                        select(ExaminationMark).where(
                            ExaminationMark.tenant_id == tenant_ctx.tenant_id,
                            ExaminationMark.examination_id == exam.id,
                            ExaminationMark.candidate_id.in_([r.candidate_id for r in results]),
                        )
                    )
                )
                .scalars()
                .all()
            )
            marks_by_cand: dict[UUID, list[ExaminationMark]] = {}
            for m in marks_rows:
                marks_by_cand.setdefault(m.candidate_id, []).append(m)

            now = datetime.now(UTC)
            approved_count = 0
            withheld_count = 0
            for res in results:
                cand_marks = marks_by_cand.get(res.candidate_id, [])
                if not cand_marks or any(
                    m.status not in ("verified", "moderated") for m in cand_marks
                ):
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="EXAM_MARKS_NOT_VERIFIED",
                        title="Marks Verification Required",
                        detail="All candidate marks must be verified before approving results.",
                    )
                if not cycle.allow_self_approval and any(
                    m.entered_by_user_id == identity.user_id for m in cand_marks
                ):
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="MAKER_CHECKER_VIOLATION",
                        title="Maker-Checker Separation Required",
                        detail=(
                            "The user who entered component marks cannot also approve those "
                            "results unless the examination cycle explicitly allows self-approval."
                        ),
                    )
                if res.candidate_id in withhold_set:
                    res.approval_status = "withheld"
                    res.result_status = "withheld"
                    res.approved_at = now
                    res.approved_by_user_id = identity.user_id
                    res.updated_by_user_id = identity.user_id
                    withheld_count += 1
                else:
                    if res.result_status == "incomplete":
                        raise CampusOSError(
                            status_code=status.HTTP_409_CONFLICT,
                            code="RESULT_INCOMPLETE_CANNOT_APPROVE",
                            title="Incomplete Result",
                            detail=(
                                "Candidate is missing required component marks and cannot be "
                                "approved unless explicitly withheld."
                            ),
                        )
                    res.approval_status = "approved"
                    res.approved_at = now
                    res.approved_by_user_id = identity.user_id
                    res.updated_by_user_id = identity.user_id
                    approved_count += 1

            if approved_count > 0 and exam.status in ("marks_entry", "verified", "approved"):
                exam.status = "approved"
                exam.updated_by_user_id = identity.user_id

            add_exam_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="results_approved",
                cycle_id=exam.cycle_id,
                examination_id=exam.id,
                new_value={"approved_count": approved_count, "withheld_count": withheld_count},
                reason=payload.notes,
            )
            await db.flush()
            if session is not None:
                items, _ = await self._hydrate_result_items(
                    db, tenant_id=tenant_ctx.tenant_id, examination_id=examination_id
                )
                return items

        items, _ = await self._hydrate_result_items_tx(
            tenant_ctx=tenant_ctx, examination_id=examination_id
        )
        return items

    async def publish_results(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        examination_id: UUID,
        payload: ResultPublishRequest,
    ) -> list[ExaminationResultItem]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            exam = (
                await db.execute(
                    select(Examination)
                    .where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == examination_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if exam is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_NOT_FOUND",
                    title="Examination Not Found",
                    detail="Examination does not exist.",
                )
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.results.publish",
                exam=exam,
                db_manager=self._db_manager,
            )

            res_filters = [
                ExaminationResult.tenant_id == tenant_ctx.tenant_id,
                ExaminationResult.examination_id == exam.id,
                ExaminationResult.approval_status == "approved",
                ExaminationResult.is_published.is_(False),
            ]
            if payload.candidate_ids:
                res_filters.append(ExaminationResult.candidate_id.in_(payload.candidate_ids))

            results = (
                (await db.execute(select(ExaminationResult).where(*res_filters).with_for_update()))
                .scalars()
                .all()
            )
            if not results:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="EXAM_RESULTS_NOT_APPROVED",
                    title="No Approved Results to Publish",
                    detail="Only un-published results with 'approved' status can be published.",
                )

            now = datetime.now(UTC)
            for res in results:
                res.is_published = True
                res.published_at = now
                res.published_by_user_id = identity.user_id
                res.updated_by_user_id = identity.user_id

            exam.status = "published"
            exam.updated_by_user_id = identity.user_id

            add_exam_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="results_published",
                cycle_id=exam.cycle_id,
                examination_id=exam.id,
                new_value={"published_count": len(results)},
                reason=payload.notes,
            )
            try:
                await db.flush()
            except DBAPIError as exc:
                raise_exam_conflict(exc, fallback_detail="Could not publish results.")

        items, _ = await self._hydrate_result_items_tx(
            tenant_ctx=tenant_ctx, examination_id=examination_id
        )
        return items

    async def correct_published_result(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        result_id: UUID,
        payload: ResultCorrectRequest,
    ) -> ExaminationResultItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            res = (
                await db.execute(
                    select(ExaminationResult)
                    .where(
                        ExaminationResult.tenant_id == tenant_ctx.tenant_id,
                        ExaminationResult.id == result_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if res is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="EXAM_RESULT_NOT_FOUND",
                    title="Examination Result Not Found",
                    detail="Examination result does not exist.",
                )
            exam = (
                await db.execute(
                    select(Examination).where(
                        Examination.tenant_id == tenant_ctx.tenant_id,
                        Examination.id == res.examination_id,
                    )
                )
            ).scalar_one()
            await assert_exam_access(
                db,
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="exams.results.correct",
                exam=exam,
                db_manager=self._db_manager,
            )
            if not res.is_published:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="RESULT_NOT_PUBLISHED",
                    title="Result Not Published Yet",
                    detail=(
                        "Use marks entry and recalculation workflows for un-published results; "
                        "post-publication correction applies only after publication."
                    ),
                )
            if payload.total_marks_obtained > res.max_marks:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="EXAM_MARK_OUT_OF_RANGE",
                    title="Corrected Marks Exceed Maximum",
                    detail=(
                        f"Corrected marks ({payload.total_marks_obtained}) cannot exceed "
                        f"max_marks ({res.max_marks})."
                    ),
                )

            cycle = (
                await db.execute(
                    select(ExaminationCycle).where(
                        ExaminationCycle.tenant_id == tenant_ctx.tenant_id,
                        ExaminationCycle.id == exam.cycle_id,
                    )
                )
            ).scalar_one()
            scale = (
                GradingScaleConfig.model_validate(cycle.grading_scale_json)
                if cycle.grading_scale_json is not None
                else None
            )

            prev_snapshot = {
                "total_marks_obtained": str(res.total_marks_obtained),
                "percentage": str(res.percentage),
                "grade": res.grade,
                "result_status": res.result_status,
            }
            new_total = payload.total_marks_obtained.quantize(Decimal("0.01"))
            new_pct = ((new_total / res.max_marks) * Decimal("100")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            new_status = payload.result_status or (
                "pass" if new_total >= exam.passing_marks else "fail"
            )
            new_grade = resolve_grade_from_scale(new_pct, scale)

            now = datetime.now(UTC)
            res.total_marks_obtained = new_total
            res.percentage = new_pct
            res.result_status = new_status
            res.grade = new_grade
            res.last_corrected_at = now
            res.last_corrected_by_user_id = identity.user_id
            res.last_correction_reason = payload.reason
            res.updated_by_user_id = identity.user_id

            add_exam_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="result_corrected_post_publication",
                cycle_id=exam.cycle_id,
                examination_id=exam.id,
                candidate_id=res.candidate_id,
                result_id=res.id,
                student_id=res.student_id,
                previous_value=prev_snapshot,
                new_value={
                    "total_marks_obtained": str(res.total_marks_obtained),
                    "percentage": str(res.percentage),
                    "grade": res.grade,
                    "result_status": res.result_status,
                },
                reason=payload.reason,
            )
            try:
                await db.flush()
            except DBAPIError as exc:
                raise_exam_conflict(exc, fallback_detail="Could not record result correction.")

            items, _ = await self._hydrate_result_items(
                db, tenant_id=tenant_ctx.tenant_id, examination_id=exam.id
            )
            for item in items:
                if item.id == res.id:
                    return item
            raise CampusOSError(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                code="RESULT_HYDRATION_FAILED",
                title="Internal Error",
                detail="Corrected result could not be loaded.",
            )

    # -----------------------------------------------------------------------
    # Student Self-View (Published Results ONLY)
    # -----------------------------------------------------------------------

    async def list_student_published_results(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        limit: int = 100,
        offset: int = 0,
    ) -> StudentPublishedResultListResponse:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            stu_row = (
                await db.execute(
                    select(
                        Student.id,
                        Student.student_number,
                        func.coalesce(Student.preferred_name, Applicant.full_name),
                    )
                    .join(
                        Applicant,
                        and_(
                            Applicant.tenant_id == Student.tenant_id,
                            Applicant.id == Student.applicant_id,
                        ),
                    )
                    .where(
                        Student.tenant_id == tenant_ctx.tenant_id,
                        Student.user_id == identity.user_id,
                    )
                )
            ).first()
            if stu_row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="STUDENT_PROFILE_NOT_FOUND",
                    title="Student Record Not Linked",
                    detail="No student record is linked to your account in this institution.",
                )
            student_id, student_number, student_full_name = stu_row

            filters = [
                ExaminationResult.tenant_id == tenant_ctx.tenant_id,
                ExaminationResult.student_id == student_id,
                ExaminationResult.is_published.is_(True),
            ]
            base_q = (
                select(
                    ExaminationResult,
                    Examination.code,
                    Examination.title,
                    ExaminationCycle.code,
                    ExaminationCycle.name,
                    ExaminationCycle.exam_type,
                    AcademicTerm.code,
                    AcademicTerm.name,
                    Course.code,
                    Course.title,
                    CourseSection.section_code,
                )
                .join(
                    Examination,
                    and_(
                        Examination.tenant_id == ExaminationResult.tenant_id,
                        Examination.id == ExaminationResult.examination_id,
                    ),
                )
                .join(
                    ExaminationCycle,
                    and_(
                        ExaminationCycle.tenant_id == Examination.tenant_id,
                        ExaminationCycle.id == Examination.cycle_id,
                    ),
                )
                .join(
                    AcademicTerm,
                    and_(
                        AcademicTerm.tenant_id == Examination.tenant_id,
                        AcademicTerm.id == Examination.academic_term_id,
                    ),
                )
                .join(
                    Course,
                    and_(
                        Course.tenant_id == Examination.tenant_id,
                        Course.id == Examination.course_id,
                    ),
                )
                .join(
                    CourseSection,
                    and_(
                        CourseSection.tenant_id == Examination.tenant_id,
                        CourseSection.id == Examination.course_section_id,
                    ),
                )
                .where(*filters)
            )
            total = (
                await db.execute(select(func.count()).select_from(base_q.subquery()))
            ).scalar_one()
            rows = (
                await db.execute(
                    base_q.order_by(ExaminationResult.published_at.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
            items = [
                StudentPublishedResultItem(
                    result_id=res.id,
                    examination_id=res.examination_id,
                    examination_code=exam_code,
                    examination_title=exam_title,
                    cycle_code=c_code,
                    cycle_name=c_name,
                    exam_type=c_type,  # type: ignore[arg-type]
                    academic_term_code=term_code,
                    academic_term_name=term_name,
                    course_code=course_code,
                    course_title=course_title,
                    section_code=sec_code,
                    total_marks_obtained=res.total_marks_obtained,
                    max_marks=res.max_marks,
                    percentage=res.percentage,
                    grade=res.grade,
                    result_status=res.result_status,  # type: ignore[arg-type]
                    published_at=res.published_at or res.updated_at,
                    last_corrected_at=res.last_corrected_at,
                )
                for (
                    res,
                    exam_code,
                    exam_title,
                    c_code,
                    c_name,
                    c_type,
                    term_code,
                    term_name,
                    course_code,
                    course_title,
                    sec_code,
                ) in rows
            ]
            return StudentPublishedResultListResponse(
                student_id=student_id,
                student_number=student_number,
                student_full_name=student_full_name,
                items=items,
                total=int(total),
                limit=limit,
                offset=offset,
            )

    # -----------------------------------------------------------------------
    # Examination Summary Reports & Audit Events
    # -----------------------------------------------------------------------

    async def get_examination_summaries(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        cycle_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[ExaminationSummaryReportItem], int]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            filters = [Examination.tenant_id == tenant_ctx.tenant_id]
            if cycle_id is not None:
                filters.append(Examination.cycle_id == cycle_id)
            scope_clause = exam_assignment_filter_clause(identity, "exams.reports.view")
            if scope_clause is not None:
                filters.append(scope_clause)

            base_q = (
                select(
                    Examination,
                    ExaminationCycle.code,
                    Course.code,
                    CourseSection.section_code,
                )
                .join(
                    ExaminationCycle,
                    and_(
                        ExaminationCycle.tenant_id == Examination.tenant_id,
                        ExaminationCycle.id == Examination.cycle_id,
                    ),
                )
                .join(
                    Course,
                    and_(
                        Course.tenant_id == Examination.tenant_id,
                        Course.id == Examination.course_id,
                    ),
                )
                .join(
                    CourseSection,
                    and_(
                        CourseSection.tenant_id == Examination.tenant_id,
                        CourseSection.id == Examination.course_section_id,
                    ),
                )
                .where(*filters)
            )
            total = (
                await db.execute(select(func.count()).select_from(base_q.subquery()))
            ).scalar_one()
            rows = (
                await db.execute(
                    base_q.order_by(Examination.created_at.desc()).limit(limit).offset(offset)
                )
            ).all()

            items: list[ExaminationSummaryReportItem] = []
            for exam, cycle_code, course_code, sec_code in rows:
                cand_counts = (
                    await db.execute(
                        select(
                            func.count(ExaminationCandidate.id),
                            func.coalesce(
                                func.sum(
                                    case(
                                        (
                                            ExaminationCandidate.eligibility_status.in_(
                                                ["eligible", "exempted"]
                                            ),
                                            1,
                                        ),
                                        else_=0,
                                    )
                                ),
                                0,
                            ),
                            func.coalesce(
                                func.sum(
                                    case(
                                        (
                                            ExaminationCandidate.eligibility_status == "ineligible",
                                            1,
                                        ),
                                        else_=0,
                                    )
                                ),
                                0,
                            ),
                            func.coalesce(
                                func.sum(
                                    case(
                                        (
                                            ExaminationCandidate.eligibility_status == "pending",
                                            1,
                                        ),
                                        else_=0,
                                    )
                                ),
                                0,
                            ),
                        ).where(
                            ExaminationCandidate.tenant_id == tenant_ctx.tenant_id,
                            ExaminationCandidate.examination_id == exam.id,
                        )
                    )
                ).one()
                seated_count = (
                    await db.execute(
                        select(func.count(ExaminationSeating.id)).where(
                            ExaminationSeating.tenant_id == tenant_ctx.tenant_id,
                            ExaminationSeating.examination_id == exam.id,
                            ExaminationSeating.status == "assigned",
                        )
                    )
                ).scalar_one()
                verified_marks_count = (
                    await db.execute(
                        select(func.count(ExaminationMark.id)).where(
                            ExaminationMark.tenant_id == tenant_ctx.tenant_id,
                            ExaminationMark.examination_id == exam.id,
                            ExaminationMark.status.in_(["verified", "moderated"]),
                        )
                    )
                ).scalar_one()
                res_counts = (
                    await db.execute(
                        select(
                            func.coalesce(
                                func.sum(
                                    case(
                                        (ExaminationResult.approval_status == "approved", 1),
                                        else_=0,
                                    )
                                ),
                                0,
                            ),
                            func.coalesce(
                                func.sum(
                                    case((ExaminationResult.is_published.is_(True), 1), else_=0)
                                ),
                                0,
                            ),
                            func.coalesce(
                                func.sum(
                                    case((ExaminationResult.result_status == "pass", 1), else_=0)
                                ),
                                0,
                            ),
                            func.coalesce(
                                func.sum(
                                    case((ExaminationResult.result_status == "fail", 1), else_=0)
                                ),
                                0,
                            ),
                            func.coalesce(
                                func.sum(
                                    case((ExaminationResult.result_status == "absent", 1), else_=0)
                                ),
                                0,
                            ),
                        ).where(
                            ExaminationResult.tenant_id == tenant_ctx.tenant_id,
                            ExaminationResult.examination_id == exam.id,
                        )
                    )
                ).one()
                items.append(
                    ExaminationSummaryReportItem(
                        examination_id=exam.id,
                        examination_code=exam.code,
                        examination_title=exam.title,
                        cycle_code=cycle_code,
                        course_code=course_code,
                        section_code=sec_code,
                        status=exam.status,  # type: ignore[arg-type]
                        candidate_count=int(cand_counts[0]),
                        eligible_count=int(cand_counts[1]),
                        ineligible_count=int(cand_counts[2]),
                        pending_eligibility_count=int(cand_counts[3]),
                        seated_count=int(seated_count),
                        marks_verified_count=int(verified_marks_count),
                        result_approved_count=int(res_counts[0]),
                        result_published_count=int(res_counts[1]),
                        pass_count=int(res_counts[2]),
                        fail_count=int(res_counts[3]),
                        absent_count=int(res_counts[4]),
                    )
                )
            return items, int(total)

    async def list_audit_events(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        cycle_id: UUID | None = None,
        examination_id: UUID | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[ExaminationAuditEventItem], int]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            filters: list[Any] = [ExaminationAuditEvent.tenant_id == tenant_ctx.tenant_id]
            if examination_id is not None:
                exam = (
                    await db.execute(
                        select(Examination).where(
                            Examination.tenant_id == tenant_ctx.tenant_id,
                            Examination.id == examination_id,
                        )
                    )
                ).scalar_one_or_none()
                if exam is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="EXAM_NOT_FOUND",
                        title="Examination Not Found",
                        detail="Examination does not exist.",
                    )
                await assert_exam_access(
                    db,
                    identity=identity,
                    tenant_id=tenant_ctx.tenant_id,
                    permission="exams.reports.view",
                    exam=exam,
                )
                filters.append(ExaminationAuditEvent.examination_id == exam.id)
            else:
                scope_clause = exam_assignment_filter_clause(identity, "exams.reports.view")
                if scope_clause is not None:
                    allowed_exam_ids = (
                        select(Examination.id)
                        .join(
                            CourseSection,
                            and_(
                                CourseSection.tenant_id == Examination.tenant_id,
                                CourseSection.id == Examination.course_section_id,
                            ),
                        )
                        .where(Examination.tenant_id == tenant_ctx.tenant_id, scope_clause)
                    )
                    filters.append(ExaminationAuditEvent.examination_id.in_(allowed_exam_ids))
            if cycle_id is not None:
                filters.append(ExaminationAuditEvent.cycle_id == cycle_id)

            total = (
                await db.execute(select(func.count(ExaminationAuditEvent.id)).where(*filters))
            ).scalar_one()
            rows = (
                await db.execute(
                    select(ExaminationAuditEvent, User.full_name)
                    .outerjoin(User, User.id == ExaminationAuditEvent.actor_user_id)
                    .where(*filters)
                    .order_by(ExaminationAuditEvent.created_at.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
            items = [
                ExaminationAuditEventItem(
                    id=ev.id,
                    tenant_id=ev.tenant_id,
                    cycle_id=ev.cycle_id,
                    examination_id=ev.examination_id,
                    examination_session_id=ev.examination_session_id,
                    candidate_id=ev.candidate_id,
                    mark_id=ev.mark_id,
                    result_id=ev.result_id,
                    student_id=ev.student_id,
                    actor_user_id=ev.actor_user_id,
                    actor_name=actor_name,
                    action=ev.action,
                    previous_value_json=ev.previous_value_json,
                    new_value_json=ev.new_value_json,
                    reason=ev.reason,
                    correlation_id=ev.correlation_id,
                    created_at=ev.created_at,
                )
                for ev, actor_name in rows
            ]
            return items, int(total)
