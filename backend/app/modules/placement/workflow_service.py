"""Placement workflows: Eligibility, Applications, Interviews, Offers, and Verified Outcomes."""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.security import UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.academics.models import Program
from app.modules.access.dependencies import record_authz_denial
from app.modules.access.evaluator import resolve_institutional_scope_filter
from app.modules.access.models import Department
from app.modules.admissions.models import Applicant
from app.modules.auth.models import User
from app.modules.placement.helpers import (
    acquire_placement_app_advisory_lock,
    add_application_history,
    add_placement_audit_event,
    allocate_placement_code,
    apply_application_department_scope_filter,
    build_student_academic_snapshot,
    drive_visibility_conditions,
    evaluate_opportunity_eligibility_for_student,
    has_perm,
    money_str,
    opportunity_visibility_conditions,
    raise_placement_conflict,
    require_placement_perm,
    resolve_placement_scope_or_403,
    resolve_student_for_user,
)
from app.modules.placement.models import (
    PlacementApplication,
    PlacementApplicationStatusHistory,
    PlacementDrive,
    PlacementEmployer,
    PlacementInterview,
    PlacementInterviewStage,
    PlacementOffer,
    PlacementOpportunity,
    PlacementOutcome,
)
from app.modules.placement.schemas import (
    ApplicationCreateRequest,
    ApplicationDetailResponse,
    ApplicationItem,
    ApplicationListResponse,
    ApplicationStaffReviewRequest,
    ApplicationStatusHistoryItem,
    ApplicationWithdrawRequest,
    EligibilityEvaluationResponse,
    EligibilityReasonItem,
    EligibilityVerificationRequest,
    InterviewItem,
    InterviewListResponse,
    InterviewScheduleRequest,
    InterviewStageCreateRequest,
    InterviewStageItem,
    InterviewUpdateRequest,
    OfferCreateRequest,
    OfferItem,
    OfferListResponse,
    OfferStudentRespondRequest,
    OfferWithdrawRequest,
    OutcomeCorrectRequest,
    OutcomeItem,
    OutcomeListResponse,
    OutcomeVerifyRequest,
)
from app.modules.sis.models import Student


class PlacementWorkflowService:
    """Service layer for student eligibility, applications, interviews, offers, and outcomes."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db_manager = db_manager

    # ------------------------------------------------------------------
    # Hydration helpers
    # ------------------------------------------------------------------

    async def _student_display_name(
        self, db: AsyncSession, *, tenant_id: UUID, student: Student
    ) -> str:
        if student.preferred_name:
            return student.preferred_name
        app_name = (
            await db.execute(
                select(Applicant.full_name).where(
                    Applicant.tenant_id == tenant_id,
                    Applicant.id == student.applicant_id,
                )
            )
        ).scalar_one_or_none()
        return app_name or student.student_number

    async def _build_application_item(
        self,
        db: AsyncSession,
        app: PlacementApplication,
        *,
        include_staff_notes: bool,
    ) -> ApplicationItem:
        opp, emp_name = (
            await db.execute(
                select(PlacementOpportunity, PlacementEmployer.name)
                .join(
                    PlacementEmployer,
                    and_(
                        PlacementEmployer.tenant_id == PlacementOpportunity.tenant_id,
                        PlacementEmployer.id == PlacementOpportunity.employer_id,
                    ),
                )
                .where(
                    PlacementOpportunity.tenant_id == app.tenant_id,
                    PlacementOpportunity.id == app.opportunity_id,
                )
            )
        ).one()

        drv_code: str | None = None
        drv_name: str | None = None
        if app.drive_id is not None:
            drv = (
                await db.execute(
                    select(PlacementDrive.drive_code, PlacementDrive.name).where(
                        PlacementDrive.tenant_id == app.tenant_id,
                        PlacementDrive.id == app.drive_id,
                    )
                )
            ).one_or_none()
            if drv is not None:
                drv_code, drv_name = drv.drive_code, drv.name

        stu = (
            await db.execute(
                select(Student).where(
                    Student.tenant_id == app.tenant_id, Student.id == app.student_id
                )
            )
        ).scalar_one()
        stu_name = await self._student_display_name(db, tenant_id=app.tenant_id, student=stu)
        dept_code = (
            await db.execute(
                select(Department.code).where(
                    Department.tenant_id == app.tenant_id,
                    Department.id == app.department_id,
                )
            )
        ).scalar_one()
        prog_code = (
            await db.execute(
                select(Program.code).where(
                    Program.tenant_id == app.tenant_id,
                    Program.id == app.program_id,
                )
            )
        ).scalar_one()

        return ApplicationItem(
            id=app.id,
            tenant_id=app.tenant_id,
            application_number=app.application_number,
            opportunity_id=app.opportunity_id,
            opportunity_code=opp.opportunity_code,
            opportunity_title=opp.title,
            employer_id=opp.employer_id,
            employer_name=emp_name,
            drive_id=app.drive_id,
            drive_code=drv_code,
            drive_name=drv_name,
            student_id=app.student_id,
            student_number=stu.student_number,
            student_name=stu_name,
            department_id=app.department_id,
            department_code=dept_code,
            program_id=app.program_id,
            program_code=prog_code,
            eligibility_status=app.eligibility_status,  # type: ignore[arg-type]
            eligibility_reasons=[
                EligibilityReasonItem(**r) for r in (app.eligibility_reasons_json or [])
            ],
            evaluated_criteria_version=app.evaluated_criteria_version,
            evaluated_criteria=app.evaluated_criteria_json or {},
            is_eligibility_verified=(
                app.eligibility_verified_by_user_id is not None
                and app.eligibility_verified_at is not None
            ),
            pending_staff_verification=app.eligibility_status == "requires_review",
            eligibility_verified_by_user_id=(
                app.eligibility_verified_by_user_id if include_staff_notes else None
            ),
            eligibility_verified_at=app.eligibility_verified_at,
            eligibility_verification_notes=(
                app.eligibility_verification_notes if include_staff_notes else None
            ),
            status=app.status,  # type: ignore[arg-type]
            student_statement=app.student_statement,
            staff_review_notes=app.staff_review_notes if include_staff_notes else None,
            submitted_at=app.submitted_at,
            shortlisted_at=app.shortlisted_at,
            rejected_at=app.rejected_at,
            selected_at=app.selected_at,
            withdrawn_at=app.withdrawn_at,
            decision_reason=app.decision_reason,
            created_at=app.created_at,
            updated_at=app.updated_at,
        )

    async def _build_interview_item(
        self,
        db: AsyncSession,
        iv: PlacementInterview,
        *,
        include_staff_notes: bool,
    ) -> InterviewItem:
        app = (
            await db.execute(
                select(PlacementApplication).where(
                    PlacementApplication.tenant_id == iv.tenant_id,
                    PlacementApplication.id == iv.application_id,
                )
            )
        ).scalar_one()
        opp_title = (
            await db.execute(
                select(PlacementOpportunity.title).where(
                    PlacementOpportunity.tenant_id == iv.tenant_id,
                    PlacementOpportunity.id == iv.opportunity_id,
                )
            )
        ).scalar_one()
        stage = (
            await db.execute(
                select(PlacementInterviewStage).where(
                    PlacementInterviewStage.tenant_id == iv.tenant_id,
                    PlacementInterviewStage.id == iv.stage_id,
                )
            )
        ).scalar_one()
        stu = (
            await db.execute(
                select(Student).where(
                    Student.tenant_id == iv.tenant_id, Student.id == iv.student_id
                )
            )
        ).scalar_one()
        stu_name = await self._student_display_name(db, tenant_id=iv.tenant_id, student=stu)
        return InterviewItem(
            id=iv.id,
            tenant_id=iv.tenant_id,
            application_id=iv.application_id,
            application_number=app.application_number,
            opportunity_id=iv.opportunity_id,
            opportunity_title=opp_title,
            student_id=iv.student_id,
            student_name=stu_name,
            student_number=stu.student_number,
            stage_id=iv.stage_id,
            stage_name=stage.name,
            stage_order=stage.stage_order,
            interviewer_user_id=iv.interviewer_user_id,
            interviewer_name=iv.interviewer_name,
            scheduled_start_at=iv.scheduled_start_at,
            scheduled_end_at=iv.scheduled_end_at,
            mode=iv.mode,  # type: ignore[arg-type]
            location_or_instructions=iv.location_or_instructions,
            student_instructions=iv.student_instructions,
            status=iv.status,  # type: ignore[arg-type]
            outcome=iv.outcome,  # type: ignore[arg-type]
            staff_notes=iv.staff_notes if include_staff_notes else None,
            outcome_recorded_at=iv.outcome_recorded_at,
            created_at=iv.created_at,
        )

    async def _build_offer_item(
        self,
        db: AsyncSession,
        off: PlacementOffer,
        *,
        include_staff_notes: bool,
    ) -> OfferItem:
        app = (
            await db.execute(
                select(PlacementApplication).where(
                    PlacementApplication.tenant_id == off.tenant_id,
                    PlacementApplication.id == off.application_id,
                )
            )
        ).scalar_one()
        opp_title = (
            await db.execute(
                select(PlacementOpportunity.title).where(
                    PlacementOpportunity.tenant_id == off.tenant_id,
                    PlacementOpportunity.id == off.opportunity_id,
                )
            )
        ).scalar_one()
        emp_name = (
            await db.execute(
                select(PlacementEmployer.name).where(
                    PlacementEmployer.tenant_id == off.tenant_id,
                    PlacementEmployer.id == off.employer_id,
                )
            )
        ).scalar_one()
        stu = (
            await db.execute(
                select(Student).where(
                    Student.tenant_id == off.tenant_id, Student.id == off.student_id
                )
            )
        ).scalar_one()
        stu_name = await self._student_display_name(db, tenant_id=off.tenant_id, student=stu)
        return OfferItem(
            id=off.id,
            tenant_id=off.tenant_id,
            offer_number=off.offer_number,
            application_id=off.application_id,
            application_number=app.application_number,
            opportunity_id=off.opportunity_id,
            opportunity_title=opp_title,
            employer_id=off.employer_id,
            employer_name=emp_name,
            student_id=off.student_id,
            student_number=stu.student_number,
            student_name=stu_name,
            compensation_amount=money_str(off.compensation_amount),
            compensation_currency=off.compensation_currency,
            compensation_interval=off.compensation_interval,  # type: ignore[arg-type]
            offer_date=off.offer_date,
            response_deadline=off.response_deadline,
            offer_terms_summary=off.offer_terms_summary,
            status=off.status,  # type: ignore[arg-type]
            student_response_at=off.student_response_at,
            student_response_note=off.student_response_note,
            verified_by_user_id=off.verified_by_user_id,
            verified_at=off.verified_at,
            staff_notes=off.staff_notes if include_staff_notes else None,
            created_at=off.created_at,
        )

    async def _build_outcome_item(self, db: AsyncSession, out: PlacementOutcome) -> OutcomeItem:
        off_num = (
            await db.execute(
                select(PlacementOffer.offer_number).where(
                    PlacementOffer.tenant_id == out.tenant_id,
                    PlacementOffer.id == out.offer_id,
                )
            )
        ).scalar_one()
        opp_title = (
            await db.execute(
                select(PlacementOpportunity.title).where(
                    PlacementOpportunity.tenant_id == out.tenant_id,
                    PlacementOpportunity.id == out.opportunity_id,
                )
            )
        ).scalar_one()
        emp_name = (
            await db.execute(
                select(PlacementEmployer.name).where(
                    PlacementEmployer.tenant_id == out.tenant_id,
                    PlacementEmployer.id == out.employer_id,
                )
            )
        ).scalar_one()
        stu = (
            await db.execute(
                select(Student).where(
                    Student.tenant_id == out.tenant_id, Student.id == out.student_id
                )
            )
        ).scalar_one()
        stu_name = await self._student_display_name(db, tenant_id=out.tenant_id, student=stu)
        dept_code = (
            await db.execute(
                select(Department.code).where(
                    Department.tenant_id == out.tenant_id,
                    Department.id == out.department_id,
                )
            )
        ).scalar_one()
        prog_code = (
            await db.execute(
                select(Program.code).where(
                    Program.tenant_id == out.tenant_id,
                    Program.id == out.program_id,
                )
            )
        ).scalar_one()
        return OutcomeItem(
            id=out.id,
            tenant_id=out.tenant_id,
            outcome_number=out.outcome_number,
            offer_id=out.offer_id,
            offer_number=off_num,
            application_id=out.application_id,
            opportunity_id=out.opportunity_id,
            opportunity_title=opp_title,
            employer_id=out.employer_id,
            employer_name=emp_name,
            student_id=out.student_id,
            student_number=stu.student_number,
            student_name=stu_name,
            department_id=out.department_id,
            department_code=dept_code,
            program_id=out.program_id,
            program_code=prog_code,
            outcome_category=out.outcome_category,  # type: ignore[arg-type]
            verification_status=out.verification_status,  # type: ignore[arg-type]
            verified_compensation_amount=money_str(out.verified_compensation_amount),
            verified_compensation_currency=out.verified_compensation_currency,
            joining_date=out.joining_date,
            verification_notes=out.verification_notes,
            verified_by_user_id=out.verified_by_user_id,
            verified_at=out.verified_at,
            correction_reason=out.correction_reason,
            last_corrected_at=out.last_corrected_at,
            created_at=out.created_at,
        )

    # ------------------------------------------------------------------
    # Student Eligibility Evaluation & Manual Verification
    # ------------------------------------------------------------------

    async def evaluate_eligibility_for_me(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        opportunity_id: UUID,
        drive_id: UUID | None = None,
    ) -> EligibilityEvaluationResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.self.view",
                owner_user_id=identity.user_id,
            )
            stu = await resolve_student_for_user(
                db, tenant_id=tenant_context.tenant_id, user_id=identity.user_id
            )
            opp = (
                await db.execute(
                    select(PlacementOpportunity).where(
                        PlacementOpportunity.tenant_id == tenant_context.tenant_id,
                        PlacementOpportunity.id == opportunity_id,
                        *opportunity_visibility_conditions(identity=identity),
                    )
                )
            ).scalar_one_or_none()
            if opp is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="PLACEMENT_OPPORTUNITY_NOT_FOUND",
                    title="Opportunity not found",
                    detail="Placement opportunity was not found.",
                )
            drv: PlacementDrive | None = None
            if drive_id is not None:
                drv = (
                    await db.execute(
                        select(PlacementDrive).where(
                            PlacementDrive.tenant_id == tenant_context.tenant_id,
                            PlacementDrive.id == drive_id,
                            *drive_visibility_conditions(identity=identity),
                        )
                    )
                ).scalar_one_or_none()
                if drv is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_DRIVE_NOT_FOUND",
                        title="Drive not found",
                        detail="Placement drive was not found.",
                    )

            res = await evaluate_opportunity_eligibility_for_student(
                db,
                tenant_id=tenant_context.tenant_id,
                student=stu,
                opp=opp,
                drive=drv,
            )
            effective_status = (
                "ineligible" if res.eligibility_status == "ineligible" else "requires_review"
            )
            requires_verif = res.eligibility_status != "ineligible"
            notice = (
                "Did not meet preliminary opportunity eligibility criteria."
                if res.eligibility_status == "ineligible"
                else (
                    "Preliminary checks passed; final application eligibility remains pending "
                    "placement staff verification after submission."
                    if res.eligibility_status == "eligible"
                    else "Academic or cohort requirements require placement staff verification "
                    "after submission."
                )
            )
            return EligibilityEvaluationResponse(
                student_id=res.student_id,
                student_number=res.student_number,
                opportunity_id=res.opportunity_id,
                drive_id=res.drive_id,
                eligibility_status=effective_status,
                preliminary_status=res.eligibility_status,
                requires_staff_verification=requires_verif,
                verification_notice=notice,
                criteria_version=res.criteria_version,
                evaluated_criteria={
                    **res.evaluated_criteria,
                    "preliminary_eligibility_status": res.eligibility_status,
                    "staff_verification_required": requires_verif,
                },
                reasons=res.reasons,
                can_submit_application=res.can_submit_application,
            )

    async def evaluate_eligibility_for_student(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        student_id: UUID,
        opportunity_id: UUID,
        drive_id: UUID | None = None,
    ) -> EligibilityEvaluationResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            stu = (
                await db.execute(
                    select(Student).where(
                        Student.tenant_id == tenant_context.tenant_id,
                        Student.id == student_id,
                    )
                )
            ).scalar_one_or_none()
            if stu is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="PLACEMENT_STUDENT_NOT_FOUND",
                    title="Student not found",
                    detail="Student record was not found.",
                )
            snap = await build_student_academic_snapshot(
                db, tenant_id=tenant_context.tenant_id, student=stu
            )
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.eligibility.evaluate",
                department_id=snap.department_id,
                resource_type="student",
                resource_id=student_id,
            )
            opp = (
                await db.execute(
                    select(PlacementOpportunity).where(
                        PlacementOpportunity.tenant_id == tenant_context.tenant_id,
                        PlacementOpportunity.id == opportunity_id,
                        *opportunity_visibility_conditions(identity=identity),
                    )
                )
            ).scalar_one_or_none()
            if opp is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="PLACEMENT_OPPORTUNITY_NOT_FOUND",
                    title="Opportunity not found",
                    detail="Placement opportunity was not found.",
                )
            drv: PlacementDrive | None = None
            if drive_id is not None:
                drv = (
                    await db.execute(
                        select(PlacementDrive).where(
                            PlacementDrive.tenant_id == tenant_context.tenant_id,
                            PlacementDrive.id == drive_id,
                            *drive_visibility_conditions(identity=identity),
                        )
                    )
                ).scalar_one_or_none()
                if drv is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_DRIVE_NOT_FOUND",
                        title="Drive not found",
                        detail="Placement drive was not found.",
                    )

            res = await evaluate_opportunity_eligibility_for_student(
                db,
                tenant_id=tenant_context.tenant_id,
                student=stu,
                opp=opp,
                drive=drv,
            )
            effective_status = (
                "ineligible" if res.eligibility_status == "ineligible" else "requires_review"
            )
            requires_verif = res.eligibility_status != "ineligible"
            notice = (
                "Did not meet preliminary opportunity eligibility criteria."
                if res.eligibility_status == "ineligible"
                else (
                    "Preliminary checks passed; final application eligibility remains pending "
                    "placement staff verification after submission."
                    if res.eligibility_status == "eligible"
                    else "Academic or cohort requirements require placement staff verification "
                    "after submission."
                )
            )
            return EligibilityEvaluationResponse(
                student_id=res.student_id,
                student_number=res.student_number,
                opportunity_id=res.opportunity_id,
                drive_id=res.drive_id,
                eligibility_status=effective_status,
                preliminary_status=res.eligibility_status,
                requires_staff_verification=requires_verif,
                verification_notice=notice,
                criteria_version=res.criteria_version,
                evaluated_criteria={
                    **res.evaluated_criteria,
                    "preliminary_eligibility_status": res.eligibility_status,
                    "staff_verification_required": requires_verif,
                },
                reasons=res.reasons,
                can_submit_application=res.can_submit_application,
            )

    async def verify_application_eligibility(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        application_id: UUID,
        payload: EligibilityVerificationRequest,
    ) -> ApplicationItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            try:
                app = (
                    await db.execute(
                        select(PlacementApplication)
                        .where(
                            PlacementApplication.tenant_id == tenant_context.tenant_id,
                            PlacementApplication.id == application_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if app is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_APPLICATION_NOT_FOUND",
                        title="Application not found",
                        detail="Placement application was not found.",
                    )
                await require_placement_perm(
                    self._db_manager,
                    identity=identity,
                    permission="placement.eligibility.evaluate",
                    department_id=app.department_id,
                    resource_type="placement_application",
                    resource_id=app.id,
                )
                if app.eligibility_status == payload.eligibility_status:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="PLACEMENT_ELIGIBILITY_UNCHANGED",
                        title="Eligibility decision unchanged",
                        detail=(
                            f"Application eligibility is already '{app.eligibility_status}'; "
                            "only a distinct eligibility transition may be verified."
                        ),
                    )
                prev_elig = app.eligibility_status
                prev_status = app.status
                now = datetime.now(UTC)
                app.eligibility_status = payload.eligibility_status
                app.eligibility_verified_by_user_id = identity.user_id
                app.eligibility_verified_at = now
                app.eligibility_verification_notes = payload.notes
                app.updated_by_user_id = identity.user_id

                # An application marked ineligible cannot remain in post-draft states
                auto_rejected_from: str | None = None
                if payload.eligibility_status == "ineligible" and app.status in (
                    "submitted",
                    "shortlisted",
                    "selected",
                ):
                    auto_rejected_from = app.status
                    app.status = "rejected"
                    app.rejected_at = now
                    app.decision_reason = payload.notes

                await db.flush()
                if auto_rejected_from is not None:
                    await add_application_history(
                        db,
                        tenant_id=tenant_context.tenant_id,
                        application_id=app.id,
                        from_status=auto_rejected_from,
                        to_status="rejected",
                        reason=payload.notes,
                        actor_user_id=identity.user_id,
                    )
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="application",
                    entity_id=app.id,
                    actor_user_id=identity.user_id,
                    action="application_eligibility_verified",
                    previous_value={
                        "eligibility_status": prev_elig,
                        "status": prev_status,
                    },
                    new_value={"eligibility_status": app.eligibility_status, "status": app.status},
                    reason=payload.notes,
                )
                await db.flush()
                await db.refresh(app)
                return await self._build_application_item(
                    db,
                    app,
                    include_staff_notes=has_perm(identity, "placement.application.review"),
                )
            except DBAPIError as exc:
                raise_placement_conflict(
                    exc, fallback_detail="Unable to verify application eligibility."
                )

    # ------------------------------------------------------------------
    # Student & Staff Applications
    # ------------------------------------------------------------------

    async def list_my_applications(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        limit: int = 20,
        offset: int = 0,
    ) -> ApplicationListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.self.view",
                owner_user_id=identity.user_id,
            )
            stu = await resolve_student_for_user(
                db, tenant_id=tenant_context.tenant_id, user_id=identity.user_id
            )
            conds = [
                PlacementApplication.tenant_id == tenant_context.tenant_id,
                PlacementApplication.student_id == stu.id,
            ]
            total = int(
                (
                    await db.execute(select(func.count(PlacementApplication.id)).where(*conds))
                ).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        select(PlacementApplication)
                        .where(*conds)
                        .order_by(PlacementApplication.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = [
                await self._build_application_item(db, r, include_staff_notes=False) for r in rows
            ]
            return ApplicationListResponse(items=items, total=total, limit=limit, offset=offset)

    async def list_applications(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        opportunity_id: UUID | None = None,
        drive_id: UUID | None = None,
        status_filter: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> ApplicationListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            scope = resolve_placement_scope_or_403(identity, "placement.application.view")
            stmt = select(PlacementApplication).where(
                PlacementApplication.tenant_id == tenant_context.tenant_id
            )
            stmt = apply_application_department_scope_filter(stmt, scope=scope)
            if opportunity_id:
                stmt = stmt.where(PlacementApplication.opportunity_id == opportunity_id)
            if drive_id:
                stmt = stmt.where(PlacementApplication.drive_id == drive_id)
            if status_filter:
                stmt = stmt.where(PlacementApplication.status == status_filter)

            count_stmt = select(func.count()).select_from(stmt.subquery())
            total = int((await db.execute(count_stmt)).scalar_one())
            rows = (
                (
                    await db.execute(
                        stmt.order_by(PlacementApplication.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            include_notes = has_perm(identity, "placement.application.review")
            items = [
                await self._build_application_item(db, r, include_staff_notes=include_notes)
                for r in rows
            ]
            return ApplicationListResponse(items=items, total=total, limit=limit, offset=offset)

    async def get_application_detail(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        application_id: UUID,
    ) -> ApplicationDetailResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            app = (
                await db.execute(
                    select(PlacementApplication).where(
                        PlacementApplication.tenant_id == tenant_context.tenant_id,
                        PlacementApplication.id == application_id,
                    )
                )
            ).scalar_one_or_none()
            if app is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="PLACEMENT_APPLICATION_NOT_FOUND",
                    title="Application not found",
                    detail="Placement application was not found.",
                )

            is_staff = False
            if resolve_institutional_scope_filter(
                identity=identity, permission="placement.application.view"
            ).has_access:
                await require_placement_perm(
                    self._db_manager,
                    identity=identity,
                    permission="placement.application.view",
                    department_id=app.department_id,
                    resource_type="placement_application",
                    resource_id=app.id,
                )
                is_staff = True
            else:
                stu = await resolve_student_for_user(
                    db, tenant_id=tenant_context.tenant_id, user_id=identity.user_id
                )
                if app.student_id != stu.id:
                    await record_authz_denial(
                        self._db_manager,
                        actor_user_id=identity.user_id,
                        tenant_id=tenant_context.tenant_id,
                        membership_id=identity.membership_id,
                        action="placement.self.view.denied",
                        resource_type="placement_application",
                        resource_id=str(app.id),
                        reason="You may only view your own placement applications.",
                    )
                    raise CampusOSError(
                        status_code=status.HTTP_403_FORBIDDEN,
                        code="FORBIDDEN",
                        title="Access denied",
                        detail="You may only view your own placement applications.",
                    )
                await require_placement_perm(
                    self._db_manager,
                    identity=identity,
                    permission="placement.self.view",
                    owner_user_id=identity.user_id,
                    resource_type="placement_application",
                    resource_id=app.id,
                )

            hist_rows = (
                await db.execute(
                    select(PlacementApplicationStatusHistory, User.full_name)
                    .outerjoin(User, User.id == PlacementApplicationStatusHistory.actor_user_id)
                    .where(
                        PlacementApplicationStatusHistory.tenant_id == tenant_context.tenant_id,
                        PlacementApplicationStatusHistory.application_id == app.id,
                    )
                    .order_by(PlacementApplicationStatusHistory.created_at.asc())
                )
            ).all()
            iv_rows = (
                (
                    await db.execute(
                        select(PlacementInterview)
                        .where(
                            PlacementInterview.tenant_id == tenant_context.tenant_id,
                            PlacementInterview.application_id == app.id,
                        )
                        .order_by(PlacementInterview.scheduled_start_at.asc())
                    )
                )
                .scalars()
                .all()
            )
            off = (
                await db.execute(
                    select(PlacementOffer)
                    .where(
                        PlacementOffer.tenant_id == tenant_context.tenant_id,
                        PlacementOffer.application_id == app.id,
                    )
                    .order_by(PlacementOffer.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()

            include_app_notes = is_staff and has_perm(identity, "placement.application.review")
            include_iv_notes = is_staff and has_perm(identity, "placement.interview.manage")
            include_offer_notes = is_staff and has_perm(identity, "placement.offer.manage")
            return ApplicationDetailResponse(
                application=await self._build_application_item(
                    db, app, include_staff_notes=include_app_notes
                ),
                history=[
                    ApplicationStatusHistoryItem(
                        id=h.id,
                        from_status=h.from_status,
                        to_status=h.to_status,
                        reason=h.reason,
                        actor_user_id=h.actor_user_id,
                        actor_name=uname,
                        created_at=h.created_at,
                    )
                    for h, uname in hist_rows
                ],
                interviews=[
                    await self._build_interview_item(db, iv, include_staff_notes=include_iv_notes)
                    for iv in iv_rows
                ],
                active_offer=(
                    await self._build_offer_item(db, off, include_staff_notes=include_offer_notes)
                    if off is not None
                    else None
                ),
            )

    async def create_application_for_me(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: ApplicationCreateRequest,
    ) -> ApplicationItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.self.apply",
                owner_user_id=identity.user_id,
            )
            stu = await resolve_student_for_user(
                db, tenant_id=tenant_context.tenant_id, user_id=identity.user_id
            )
            try:
                # Advisory lock before opportunity lock serializes concurrent duplicate submissions
                await acquire_placement_app_advisory_lock(
                    db, student_id=stu.id, opportunity_id=payload.opportunity_id
                )
                opp = (
                    await db.execute(
                        select(PlacementOpportunity)
                        .where(
                            PlacementOpportunity.tenant_id == tenant_context.tenant_id,
                            PlacementOpportunity.id == payload.opportunity_id,
                        )
                        .with_for_update(read=True)
                    )
                ).scalar_one_or_none()
                if opp is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_OPPORTUNITY_NOT_FOUND",
                        title="Opportunity not found",
                        detail="Placement opportunity was not found.",
                    )

                drv: PlacementDrive | None = None
                if payload.drive_id is not None:
                    drv = (
                        await db.execute(
                            select(PlacementDrive)
                            .where(
                                PlacementDrive.tenant_id == tenant_context.tenant_id,
                                PlacementDrive.id == payload.drive_id,
                            )
                            .with_for_update(read=True)
                        )
                    ).scalar_one_or_none()
                    if drv is None:
                        raise CampusOSError(
                            status_code=status.HTTP_404_NOT_FOUND,
                            code="PLACEMENT_DRIVE_NOT_FOUND",
                            title="Drive not found",
                            detail="Placement drive was not found.",
                        )

                elig = await evaluate_opportunity_eligibility_for_student(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    student=stu,
                    opp=opp,
                    drive=drv,
                )
                snap = await build_student_academic_snapshot(
                    db, tenant_id=tenant_context.tenant_id, student=stu
                )
                if snap.department_id is None or snap.program_id is None:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="PLACEMENT_STUDENT_INELIGIBLE",
                        title="Academic association missing",
                        detail="An active academic program association is required to apply.",
                    )

                if payload.submit_immediately and elig.eligibility_status == "ineligible":
                    fail_msgs = [r.message for r in elig.reasons if r.status == "failed"]
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="PLACEMENT_STUDENT_INELIGIBLE",
                        title="Student is ineligible",
                        detail=" ".join(fail_msgs) or "Student does not meet eligibility criteria.",
                    )

                now = datetime.now(UTC)
                initial_status = "submitted" if payload.submit_immediately else "draft"
                initial_eligibility = (
                    "ineligible" if elig.eligibility_status == "ineligible" else "requires_review"
                )
                evaluated_criteria_snapshot = {
                    **elig.evaluated_criteria,
                    "preliminary_eligibility_status": elig.eligibility_status,
                    "staff_verification_required": initial_eligibility != "ineligible",
                }
                app_no = await allocate_placement_code(
                    db, tenant_id=tenant_context.tenant_id, counter_type="application"
                )
                app = PlacementApplication(
                    tenant_id=tenant_context.tenant_id,
                    application_number=app_no,
                    opportunity_id=opp.id,
                    drive_id=drv.id if drv else None,
                    student_id=stu.id,
                    department_id=snap.department_id,
                    program_id=snap.program_id,
                    eligibility_status=initial_eligibility,
                    eligibility_reasons_json=[r.model_dump(mode="json") for r in elig.reasons],
                    evaluated_criteria_json=evaluated_criteria_snapshot,
                    evaluated_criteria_version=elig.criteria_version,
                    status=initial_status,
                    student_statement=payload.student_statement,
                    submitted_at=now if payload.submit_immediately else None,
                    created_by_user_id=identity.user_id,
                    updated_by_user_id=identity.user_id,
                )
                db.add(app)
                await db.flush()
                await add_application_history(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    application_id=app.id,
                    from_status=None,
                    to_status=initial_status,
                    reason="Application created and submitted"
                    if payload.submit_immediately
                    else "Draft application saved",
                    actor_user_id=identity.user_id,
                )
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="application",
                    entity_id=app.id,
                    actor_user_id=identity.user_id,
                    action="application_submitted"
                    if payload.submit_immediately
                    else "application_draft_created",
                    new_value={
                        "application_number": app.application_number,
                        "status": app.status,
                        "eligibility_status": app.eligibility_status,
                        "preliminary_eligibility_status": elig.eligibility_status,
                        "criteria_version": app.evaluated_criteria_version,
                    },
                )
                await db.flush()
                await db.refresh(app)
                return await self._build_application_item(db, app, include_staff_notes=False)
            except DBAPIError as exc:
                raise_placement_conflict(
                    exc, fallback_detail="Unable to create placement application."
                )

    async def submit_my_application(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        application_id: UUID,
    ) -> ApplicationItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.self.apply",
                owner_user_id=identity.user_id,
                resource_type="placement_application",
                resource_id=application_id,
            )
            stu = await resolve_student_for_user(
                db, tenant_id=tenant_context.tenant_id, user_id=identity.user_id
            )
            try:
                app = (
                    await db.execute(
                        select(PlacementApplication)
                        .where(
                            PlacementApplication.tenant_id == tenant_context.tenant_id,
                            PlacementApplication.id == application_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if app is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_APPLICATION_NOT_FOUND",
                        title="Application not found",
                        detail="Placement application was not found.",
                    )
                if app.student_id != stu.id:
                    raise CampusOSError(
                        status_code=status.HTTP_403_FORBIDDEN,
                        code="FORBIDDEN",
                        title="Access denied",
                        detail="You may only submit your own placement applications.",
                    )
                opp = (
                    await db.execute(
                        select(PlacementOpportunity).where(
                            PlacementOpportunity.tenant_id == tenant_context.tenant_id,
                            PlacementOpportunity.id == app.opportunity_id,
                        )
                    )
                ).scalar_one()
                drv: PlacementDrive | None = None
                if app.drive_id is not None:
                    drv = (
                        await db.execute(
                            select(PlacementDrive).where(
                                PlacementDrive.tenant_id == tenant_context.tenant_id,
                                PlacementDrive.id == app.drive_id,
                            )
                        )
                    ).scalar_one()
                # Re-evaluate at submission time against current authoritative criteria.
                # Unverified applications remain in `requires_review` until staff verifies.
                elig = await evaluate_opportunity_eligibility_for_student(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    student=stu,
                    opp=opp,
                    drive=drv,
                )
                if (
                    elig.eligibility_status == "ineligible"
                    or app.eligibility_status == "ineligible"
                ):
                    fail_msgs = [r.message for r in elig.reasons if r.status == "failed"]
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="PLACEMENT_STUDENT_INELIGIBLE",
                        title="Student is ineligible",
                        detail=" ".join(fail_msgs) or "Student does not meet eligibility criteria.",
                    )
                if app.eligibility_verified_by_user_id is None:
                    app.eligibility_status = "requires_review"
                app.eligibility_reasons_json = [r.model_dump(mode="json") for r in elig.reasons]
                app.evaluated_criteria_json = {
                    **elig.evaluated_criteria,
                    "preliminary_eligibility_status": elig.eligibility_status,
                    "staff_verification_required": app.eligibility_status == "requires_review",
                }
                app.evaluated_criteria_version = elig.criteria_version

                prev_status = app.status
                app.status = "submitted"
                app.submitted_at = datetime.now(UTC)
                app.updated_by_user_id = identity.user_id
                await db.flush()
                await add_application_history(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    application_id=app.id,
                    from_status=prev_status,
                    to_status="submitted",
                    reason="Submitted by student",
                    actor_user_id=identity.user_id,
                )
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="application",
                    entity_id=app.id,
                    actor_user_id=identity.user_id,
                    action="application_submitted",
                    previous_value={"status": prev_status},
                    new_value={"status": "submitted", "eligibility_status": app.eligibility_status},
                )
                await db.flush()
                await db.refresh(app)
                return await self._build_application_item(db, app, include_staff_notes=False)
            except DBAPIError as exc:
                raise_placement_conflict(
                    exc, fallback_detail="Unable to submit placement application."
                )

    async def withdraw_my_application(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        application_id: UUID,
        payload: ApplicationWithdrawRequest,
    ) -> ApplicationItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.self.apply",
                owner_user_id=identity.user_id,
                resource_type="placement_application",
                resource_id=application_id,
            )
            stu = await resolve_student_for_user(
                db, tenant_id=tenant_context.tenant_id, user_id=identity.user_id
            )
            try:
                app = (
                    await db.execute(
                        select(PlacementApplication)
                        .where(
                            PlacementApplication.tenant_id == tenant_context.tenant_id,
                            PlacementApplication.id == application_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if app is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_APPLICATION_NOT_FOUND",
                        title="Application not found",
                        detail="Placement application was not found.",
                    )
                if app.student_id != stu.id:
                    raise CampusOSError(
                        status_code=status.HTTP_403_FORBIDDEN,
                        code="FORBIDDEN",
                        title="Access denied",
                        detail="You may only withdraw your own placement applications.",
                    )
                prev_status = app.status
                reason = payload.reason or "Withdrawn by student"
                app.status = "withdrawn"
                app.withdrawn_at = datetime.now(UTC)
                app.decision_reason = reason
                app.updated_by_user_id = identity.user_id
                await db.flush()
                await add_application_history(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    application_id=app.id,
                    from_status=prev_status,
                    to_status="withdrawn",
                    reason=reason,
                    actor_user_id=identity.user_id,
                )
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="application",
                    entity_id=app.id,
                    actor_user_id=identity.user_id,
                    action="application_withdrawn",
                    previous_value={"status": prev_status},
                    new_value={"status": "withdrawn"},
                    reason=reason,
                )
                await db.flush()
                await db.refresh(app)
                return await self._build_application_item(db, app, include_staff_notes=False)
            except DBAPIError as exc:
                raise_placement_conflict(
                    exc, fallback_detail="Unable to withdraw placement application."
                )

    async def review_application(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        application_id: UUID,
        payload: ApplicationStaffReviewRequest,
    ) -> ApplicationItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            try:
                app = (
                    await db.execute(
                        select(PlacementApplication)
                        .where(
                            PlacementApplication.tenant_id == tenant_context.tenant_id,
                            PlacementApplication.id == application_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if app is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_APPLICATION_NOT_FOUND",
                        title="Application not found",
                        detail="Placement application was not found.",
                    )
                await require_placement_perm(
                    self._db_manager,
                    identity=identity,
                    permission="placement.application.review",
                    department_id=app.department_id,
                    resource_type="placement_application",
                    resource_id=app.id,
                )
                if app.eligibility_status == "requires_review" and payload.target_status in (
                    "shortlisted",
                    "selected",
                ):
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="PLACEMENT_ELIGIBILITY_REVIEW_PENDING",
                        title="Eligibility verification pending",
                        detail=(
                            "Verify manual eligibility ('eligible' or 'ineligible') before "
                            "shortlisting or selecting an application flagged requires_review."
                        ),
                    )
                now = datetime.now(UTC)
                prev_status = app.status
                app.status = payload.target_status
                app.decision_reason = payload.reason
                if payload.staff_review_notes is not None:
                    app.staff_review_notes = payload.staff_review_notes
                if payload.target_status == "shortlisted":
                    app.shortlisted_at = now
                elif payload.target_status == "rejected":
                    app.rejected_at = now
                elif payload.target_status == "selected":
                    app.selected_at = now
                app.updated_by_user_id = identity.user_id
                await db.flush()
                await add_application_history(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    application_id=app.id,
                    from_status=prev_status,
                    to_status=payload.target_status,
                    reason=payload.reason,
                    actor_user_id=identity.user_id,
                )
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="application",
                    entity_id=app.id,
                    actor_user_id=identity.user_id,
                    action=f"application_{payload.target_status}",
                    previous_value={"status": prev_status},
                    new_value={"status": payload.target_status},
                    reason=payload.reason,
                )
                await db.flush()
                await db.refresh(app)
                return await self._build_application_item(db, app, include_staff_notes=True)
            except DBAPIError as exc:
                raise_placement_conflict(
                    exc, fallback_detail="Unable to update application review status."
                )

    # ------------------------------------------------------------------
    # Interview Stages & Scheduled Interviews
    # ------------------------------------------------------------------

    async def list_interview_stages(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        opportunity_id: UUID,
    ) -> list[InterviewStageItem]:
        async with self._db_manager.tenant_session(tenant_context) as db:
            if not has_perm(identity, "placement.opportunity.view") and not has_perm(
                identity, "placement.self.view"
            ):
                await require_placement_perm(
                    self._db_manager, identity=identity, permission="placement.opportunity.view"
                )
            opp_visible = (
                await db.execute(
                    select(PlacementOpportunity.id).where(
                        PlacementOpportunity.tenant_id == tenant_context.tenant_id,
                        PlacementOpportunity.id == opportunity_id,
                        *opportunity_visibility_conditions(identity=identity),
                    )
                )
            ).scalar_one_or_none()
            if opp_visible is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="PLACEMENT_OPPORTUNITY_NOT_FOUND",
                    title="Opportunity not found",
                    detail="Placement opportunity was not found.",
                )
            rows = (
                (
                    await db.execute(
                        select(PlacementInterviewStage)
                        .where(
                            PlacementInterviewStage.tenant_id == tenant_context.tenant_id,
                            PlacementInterviewStage.opportunity_id == opportunity_id,
                        )
                        .order_by(PlacementInterviewStage.stage_order.asc())
                    )
                )
                .scalars()
                .all()
            )
            return [
                InterviewStageItem(
                    id=s.id,
                    tenant_id=s.tenant_id,
                    opportunity_id=s.opportunity_id,
                    drive_id=s.drive_id,
                    stage_order=s.stage_order,
                    name=s.name,
                    stage_type=s.stage_type,  # type: ignore[arg-type]
                    description=s.description,
                    is_mandatory=s.is_mandatory,
                    status=s.status,  # type: ignore[arg-type]
                    created_at=s.created_at,
                )
                for s in rows
            ]

    async def create_interview_stage(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: InterviewStageCreateRequest,
    ) -> InterviewStageItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager, identity=identity, permission="placement.interview.manage"
            )
            try:
                opp = (
                    await db.execute(
                        select(PlacementOpportunity.id).where(
                            PlacementOpportunity.tenant_id == tenant_context.tenant_id,
                            PlacementOpportunity.id == payload.opportunity_id,
                        )
                    )
                ).scalar_one_or_none()
                if opp is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_OPPORTUNITY_NOT_FOUND",
                        title="Opportunity not found",
                        detail="Placement opportunity was not found.",
                    )
                stage = PlacementInterviewStage(
                    tenant_id=tenant_context.tenant_id,
                    opportunity_id=payload.opportunity_id,
                    drive_id=payload.drive_id,
                    stage_order=payload.stage_order,
                    name=payload.name,
                    stage_type=payload.stage_type,
                    description=payload.description,
                    is_mandatory=payload.is_mandatory,
                    status="active",
                    created_by_user_id=identity.user_id,
                    updated_by_user_id=identity.user_id,
                )
                db.add(stage)
                await db.flush()
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="interview_stage",
                    entity_id=stage.id,
                    actor_user_id=identity.user_id,
                    action="interview_stage_created",
                    new_value={"name": stage.name, "stage_order": stage.stage_order},
                )
                await db.flush()
                await db.refresh(stage)
                return InterviewStageItem(
                    id=stage.id,
                    tenant_id=stage.tenant_id,
                    opportunity_id=stage.opportunity_id,
                    drive_id=stage.drive_id,
                    stage_order=stage.stage_order,
                    name=stage.name,
                    stage_type=stage.stage_type,  # type: ignore[arg-type]
                    description=stage.description,
                    is_mandatory=stage.is_mandatory,
                    status=stage.status,  # type: ignore[arg-type]
                    created_at=stage.created_at,
                )
            except DBAPIError as exc:
                raise_placement_conflict(exc, fallback_detail="Unable to create interview stage.")

    async def list_interviews(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        application_id: UUID | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> InterviewListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            scope = resolve_placement_scope_or_403(identity, "placement.application.view")
            stmt = (
                select(PlacementInterview)
                .join(
                    PlacementApplication,
                    and_(
                        PlacementApplication.tenant_id == PlacementInterview.tenant_id,
                        PlacementApplication.id == PlacementInterview.application_id,
                    ),
                )
                .where(PlacementInterview.tenant_id == tenant_context.tenant_id)
            )
            stmt = apply_application_department_scope_filter(stmt, scope=scope)
            if application_id:
                stmt = stmt.where(PlacementInterview.application_id == application_id)
            total = int(
                (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        stmt.order_by(PlacementInterview.scheduled_start_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            include_notes = has_perm(identity, "placement.interview.manage")
            items = [
                await self._build_interview_item(db, r, include_staff_notes=include_notes)
                for r in rows
            ]
            return InterviewListResponse(items=items, total=total, limit=limit, offset=offset)

    async def list_my_interviews(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        limit: int = 20,
        offset: int = 0,
    ) -> InterviewListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.self.view",
                owner_user_id=identity.user_id,
            )
            stu = await resolve_student_for_user(
                db, tenant_id=tenant_context.tenant_id, user_id=identity.user_id
            )
            conds = [
                PlacementInterview.tenant_id == tenant_context.tenant_id,
                PlacementInterview.student_id == stu.id,
            ]
            total = int(
                (
                    await db.execute(select(func.count(PlacementInterview.id)).where(*conds))
                ).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        select(PlacementInterview)
                        .where(*conds)
                        .order_by(PlacementInterview.scheduled_start_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = [
                await self._build_interview_item(db, r, include_staff_notes=False) for r in rows
            ]
            return InterviewListResponse(items=items, total=total, limit=limit, offset=offset)

    async def schedule_interview(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: InterviewScheduleRequest,
    ) -> InterviewItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager, identity=identity, permission="placement.interview.manage"
            )
            try:
                app = (
                    await db.execute(
                        select(PlacementApplication)
                        .where(
                            PlacementApplication.tenant_id == tenant_context.tenant_id,
                            PlacementApplication.id == payload.application_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if app is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_APPLICATION_NOT_FOUND",
                        title="Application not found",
                        detail="Placement application was not found.",
                    )
                stage = (
                    await db.execute(
                        select(PlacementInterviewStage).where(
                            PlacementInterviewStage.tenant_id == tenant_context.tenant_id,
                            PlacementInterviewStage.id == payload.stage_id,
                            PlacementInterviewStage.opportunity_id == app.opportunity_id,
                        )
                    )
                ).scalar_one_or_none()
                if stage is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_STAGE_NOT_FOUND",
                        title="Interview stage not found",
                        detail="Interview stage does not belong to this application's opportunity.",
                    )
                iv = PlacementInterview(
                    tenant_id=tenant_context.tenant_id,
                    application_id=app.id,
                    opportunity_id=app.opportunity_id,
                    student_id=app.student_id,
                    stage_id=stage.id,
                    interviewer_user_id=payload.interviewer_user_id,
                    interviewer_name=payload.interviewer_name,
                    scheduled_start_at=payload.scheduled_start_at,
                    scheduled_end_at=payload.scheduled_end_at,
                    mode=payload.mode,
                    location_or_instructions=payload.location_or_instructions,
                    status="scheduled",
                    outcome="pending",
                    staff_notes=payload.staff_notes,
                    student_instructions=payload.student_instructions,
                    created_by_user_id=identity.user_id,
                    updated_by_user_id=identity.user_id,
                )
                db.add(iv)
                await db.flush()
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="interview",
                    entity_id=iv.id,
                    actor_user_id=identity.user_id,
                    action="interview_scheduled",
                    new_value={
                        "application_id": str(app.id),
                        "stage_id": str(stage.id),
                        "mode": iv.mode,
                    },
                )
                await db.flush()
                await db.refresh(iv)
                return await self._build_interview_item(db, iv, include_staff_notes=True)
            except DBAPIError as exc:
                raise_placement_conflict(exc, fallback_detail="Unable to schedule interview.")

    async def update_interview(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        interview_id: UUID,
        payload: InterviewUpdateRequest,
    ) -> InterviewItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.interview.manage",
                resource_type="placement_interview",
                resource_id=interview_id,
            )
            try:
                iv = (
                    await db.execute(
                        select(PlacementInterview)
                        .where(
                            PlacementInterview.tenant_id == tenant_context.tenant_id,
                            PlacementInterview.id == interview_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if iv is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_INTERVIEW_NOT_FOUND",
                        title="Interview not found",
                        detail="Placement interview was not found.",
                    )
                prev_outcome = iv.outcome
                for field in (
                    "scheduled_start_at",
                    "scheduled_end_at",
                    "mode",
                    "location_or_instructions",
                    "student_instructions",
                    "status",
                    "outcome",
                    "staff_notes",
                ):
                    val = getattr(payload, field)
                    if val is not None:
                        setattr(iv, field, val)
                if iv.scheduled_end_at <= iv.scheduled_start_at:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        code="PLACEMENT_INVALID_WINDOW",
                        title="Invalid interview window",
                        detail="scheduled_end_at must be later than scheduled_start_at.",
                    )
                if payload.outcome is not None and payload.outcome != "pending":
                    iv.outcome_recorded_at = datetime.now(UTC)
                    iv.outcome_recorded_by_user_id = identity.user_id
                iv.updated_by_user_id = identity.user_id
                await db.flush()
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="interview",
                    entity_id=iv.id,
                    actor_user_id=identity.user_id,
                    action="interview_updated",
                    previous_value={"outcome": prev_outcome},
                    new_value={"status": iv.status, "outcome": iv.outcome},
                )
                await db.flush()
                await db.refresh(iv)
                return await self._build_interview_item(db, iv, include_staff_notes=True)
            except DBAPIError as exc:
                raise_placement_conflict(exc, fallback_detail="Unable to update interview.")

    # ------------------------------------------------------------------
    # Offers & Student Decisions
    # ------------------------------------------------------------------

    async def list_offers(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        status_filter: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> OfferListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            scope = resolve_placement_scope_or_403(identity, "placement.application.view")
            stmt = (
                select(PlacementOffer)
                .join(
                    PlacementApplication,
                    and_(
                        PlacementApplication.tenant_id == PlacementOffer.tenant_id,
                        PlacementApplication.id == PlacementOffer.application_id,
                    ),
                )
                .where(PlacementOffer.tenant_id == tenant_context.tenant_id)
            )
            stmt = apply_application_department_scope_filter(stmt, scope=scope)
            if status_filter:
                stmt = stmt.where(PlacementOffer.status == status_filter)
            total = int(
                (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        stmt.order_by(PlacementOffer.created_at.desc()).limit(limit).offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            include_notes = has_perm(identity, "placement.offer.manage")
            items = [
                await self._build_offer_item(db, r, include_staff_notes=include_notes) for r in rows
            ]
            return OfferListResponse(items=items, total=total, limit=limit, offset=offset)

    async def list_my_offers(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        limit: int = 20,
        offset: int = 0,
    ) -> OfferListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.self.view",
                owner_user_id=identity.user_id,
            )
            stu = await resolve_student_for_user(
                db, tenant_id=tenant_context.tenant_id, user_id=identity.user_id
            )
            conds = [
                PlacementOffer.tenant_id == tenant_context.tenant_id,
                PlacementOffer.student_id == stu.id,
            ]
            total = int(
                (await db.execute(select(func.count(PlacementOffer.id)).where(*conds))).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        select(PlacementOffer)
                        .where(*conds)
                        .order_by(PlacementOffer.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = [await self._build_offer_item(db, r, include_staff_notes=False) for r in rows]
            return OfferListResponse(items=items, total=total, limit=limit, offset=offset)

    async def create_offer(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: OfferCreateRequest,
    ) -> OfferItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager, identity=identity, permission="placement.offer.manage"
            )
            try:
                app = (
                    await db.execute(
                        select(PlacementApplication)
                        .where(
                            PlacementApplication.tenant_id == tenant_context.tenant_id,
                            PlacementApplication.id == payload.application_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if app is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_APPLICATION_NOT_FOUND",
                        title="Application not found",
                        detail="Placement application was not found.",
                    )
                opp = (
                    await db.execute(
                        select(PlacementOpportunity)
                        .where(
                            PlacementOpportunity.tenant_id == tenant_context.tenant_id,
                            PlacementOpportunity.id == app.opportunity_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one()

                off_no = await allocate_placement_code(
                    db, tenant_id=tenant_context.tenant_id, counter_type="offer"
                )
                offer = PlacementOffer(
                    tenant_id=tenant_context.tenant_id,
                    offer_number=off_no,
                    application_id=app.id,
                    opportunity_id=opp.id,
                    employer_id=opp.employer_id,
                    student_id=app.student_id,
                    compensation_amount=payload.compensation_amount,
                    compensation_currency=payload.compensation_currency,
                    compensation_interval=payload.compensation_interval,
                    offer_date=payload.offer_date,
                    response_deadline=payload.response_deadline,
                    offer_terms_summary=payload.offer_terms_summary,
                    status="pending_student_response",
                    staff_notes=payload.staff_notes,
                    created_by_user_id=identity.user_id,
                    updated_by_user_id=identity.user_id,
                )
                db.add(offer)
                prev_app_status = app.status
                if app.status == "selected":
                    app.status = "offer_issued"
                    app.updated_by_user_id = identity.user_id
                await db.flush()
                if prev_app_status != app.status:
                    await add_application_history(
                        db,
                        tenant_id=tenant_context.tenant_id,
                        application_id=app.id,
                        from_status=prev_app_status,
                        to_status=app.status,
                        reason=f"Offer {off_no} recorded",
                        actor_user_id=identity.user_id,
                    )
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="offer",
                    entity_id=offer.id,
                    actor_user_id=identity.user_id,
                    action="offer_issued",
                    new_value={
                        "offer_number": offer.offer_number,
                        "application_id": str(app.id),
                        "status": offer.status,
                    },
                )
                await db.flush()
                await db.refresh(offer)
                return await self._build_offer_item(db, offer, include_staff_notes=True)
            except DBAPIError as exc:
                raise_placement_conflict(exc, fallback_detail="Unable to record offer.")

    async def respond_to_my_offer(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        offer_id: UUID,
        payload: OfferStudentRespondRequest,
    ) -> OfferItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.self.apply",
                owner_user_id=identity.user_id,
                resource_type="placement_offer",
                resource_id=offer_id,
            )
            stu = await resolve_student_for_user(
                db, tenant_id=tenant_context.tenant_id, user_id=identity.user_id
            )
            try:
                # Read offer identifiers first without lock, then follow exact lock DAG:
                # placement_opportunities -> placement_applications -> placement_offers
                off_meta = (
                    await db.execute(
                        select(
                            PlacementOffer.id,
                            PlacementOffer.opportunity_id,
                            PlacementOffer.application_id,
                            PlacementOffer.student_id,
                        ).where(
                            PlacementOffer.tenant_id == tenant_context.tenant_id,
                            PlacementOffer.id == offer_id,
                        )
                    )
                ).one_or_none()
                if off_meta is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_OFFER_NOT_FOUND",
                        title="Offer not found",
                        detail="Placement offer was not found.",
                    )
                if off_meta.student_id != stu.id:
                    raise CampusOSError(
                        status_code=status.HTTP_403_FORBIDDEN,
                        code="FORBIDDEN",
                        title="Access denied",
                        detail="You may only respond to your own placement offers.",
                    )

                await db.execute(
                    select(PlacementOpportunity.id)
                    .where(
                        PlacementOpportunity.tenant_id == tenant_context.tenant_id,
                        PlacementOpportunity.id == off_meta.opportunity_id,
                    )
                    .with_for_update()
                )
                app = (
                    await db.execute(
                        select(PlacementApplication)
                        .where(
                            PlacementApplication.tenant_id == tenant_context.tenant_id,
                            PlacementApplication.id == off_meta.application_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one()
                offer = (
                    await db.execute(
                        select(PlacementOffer)
                        .where(
                            PlacementOffer.tenant_id == tenant_context.tenant_id,
                            PlacementOffer.id == offer_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one()

                prev_offer_status = offer.status
                prev_app_status = app.status
                now = datetime.now(UTC)
                offer.status = payload.decision
                offer.student_response_at = now
                offer.student_response_note = payload.note
                offer.updated_by_user_id = identity.user_id

                target_app_status = (
                    "offer_accepted" if payload.decision == "accepted" else "offer_declined"
                )
                app.status = target_app_status
                app.updated_by_user_id = identity.user_id
                await db.flush()
                await add_application_history(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    application_id=app.id,
                    from_status=prev_app_status,
                    to_status=target_app_status,
                    reason=payload.note or f"Student {payload.decision} offer {offer.offer_number}",
                    actor_user_id=identity.user_id,
                )
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="offer",
                    entity_id=offer.id,
                    actor_user_id=identity.user_id,
                    action=f"offer_{payload.decision}_by_student",
                    previous_value={"status": prev_offer_status},
                    new_value={"status": offer.status},
                    reason=payload.note,
                )
                await db.flush()
                await db.refresh(offer)
                return await self._build_offer_item(db, offer, include_staff_notes=False)
            except DBAPIError as exc:
                raise_placement_conflict(exc, fallback_detail="Unable to record offer response.")

    async def withdraw_offer(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        offer_id: UUID,
        payload: OfferWithdrawRequest,
    ) -> OfferItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.offer.manage",
                resource_type="placement_offer",
                resource_id=offer_id,
            )
            try:
                offer = (
                    await db.execute(
                        select(PlacementOffer)
                        .where(
                            PlacementOffer.tenant_id == tenant_context.tenant_id,
                            PlacementOffer.id == offer_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if offer is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_OFFER_NOT_FOUND",
                        title="Offer not found",
                        detail="Placement offer was not found.",
                    )
                prev_status = offer.status
                offer.status = payload.target_status
                offer.updated_by_user_id = identity.user_id
                await db.flush()
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="offer",
                    entity_id=offer.id,
                    actor_user_id=identity.user_id,
                    action=f"offer_{payload.target_status}",
                    previous_value={"status": prev_status},
                    new_value={"status": offer.status},
                    reason=payload.reason,
                )
                await db.flush()
                await db.refresh(offer)
                return await self._build_offer_item(db, offer, include_staff_notes=True)
            except DBAPIError as exc:
                raise_placement_conflict(exc, fallback_detail="Unable to withdraw/expire offer.")

    # ------------------------------------------------------------------
    # Outcomes & Reasoned Corrections
    # ------------------------------------------------------------------

    async def list_outcomes(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        verification_status: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> OutcomeListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            scope = resolve_placement_scope_or_403(identity, "placement.report.view")
            stmt = select(PlacementOutcome).where(
                PlacementOutcome.tenant_id == tenant_context.tenant_id
            )
            if not scope.institution_wide:
                stmt = stmt.where(PlacementOutcome.department_id.in_(list(scope.department_ids)))
            if verification_status:
                stmt = stmt.where(PlacementOutcome.verification_status == verification_status)
            total = int(
                (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        stmt.order_by(PlacementOutcome.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = [await self._build_outcome_item(db, r) for r in rows]
            return OutcomeListResponse(items=items, total=total, limit=limit, offset=offset)

    async def list_my_outcomes(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        limit: int = 20,
        offset: int = 0,
    ) -> OutcomeListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.self.view",
                owner_user_id=identity.user_id,
            )
            stu = await resolve_student_for_user(
                db, tenant_id=tenant_context.tenant_id, user_id=identity.user_id
            )
            conds = [
                PlacementOutcome.tenant_id == tenant_context.tenant_id,
                PlacementOutcome.student_id == stu.id,
            ]
            total = int(
                (
                    await db.execute(select(func.count(PlacementOutcome.id)).where(*conds))
                ).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        select(PlacementOutcome)
                        .where(*conds)
                        .order_by(PlacementOutcome.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = [await self._build_outcome_item(db, r) for r in rows]
            return OutcomeListResponse(items=items, total=total, limit=limit, offset=offset)

    async def verify_outcome(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: OutcomeVerifyRequest,
    ) -> OutcomeItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager, identity=identity, permission="placement.outcome.verify"
            )
            try:
                off_meta = (
                    await db.execute(
                        select(
                            PlacementOffer.id,
                            PlacementOffer.opportunity_id,
                            PlacementOffer.application_id,
                        ).where(
                            PlacementOffer.tenant_id == tenant_context.tenant_id,
                            PlacementOffer.id == payload.offer_id,
                        )
                    )
                ).one_or_none()
                if off_meta is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_OFFER_NOT_FOUND",
                        title="Offer not found",
                        detail="Placement offer was not found.",
                    )

                opp = (
                    await db.execute(
                        select(PlacementOpportunity)
                        .where(
                            PlacementOpportunity.tenant_id == tenant_context.tenant_id,
                            PlacementOpportunity.id == off_meta.opportunity_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one()
                app = (
                    await db.execute(
                        select(PlacementApplication)
                        .where(
                            PlacementApplication.tenant_id == tenant_context.tenant_id,
                            PlacementApplication.id == off_meta.application_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one()
                offer = (
                    await db.execute(
                        select(PlacementOffer)
                        .where(
                            PlacementOffer.tenant_id == tenant_context.tenant_id,
                            PlacementOffer.id == payload.offer_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one()

                existing_out = (
                    await db.execute(
                        select(PlacementOutcome).where(
                            PlacementOutcome.tenant_id == tenant_context.tenant_id,
                            PlacementOutcome.offer_id == offer.id,
                        )
                    )
                ).scalar_one_or_none()
                if existing_out is not None:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="PLACEMENT_OUTCOME_EXISTS",
                        title="Outcome already recorded",
                        detail="A placement outcome already exists for this offer.",
                    )

                if offer.status != "accepted":
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="PLACEMENT_OUTCOME_REQUIRES_ACCEPTED_OFFER",
                        title="Offer not accepted",
                        detail="Only student-accepted offers can be verified as final placements.",
                    )

                now = datetime.now(UTC)
                out_no = await allocate_placement_code(
                    db, tenant_id=tenant_context.tenant_id, counter_type="outcome"
                )
                comp_amt = (
                    payload.verified_compensation_amount
                    if payload.verified_compensation_amount is not None
                    else offer.compensation_amount
                )
                comp_cur = (
                    payload.verified_compensation_currency
                    if payload.verified_compensation_currency is not None
                    else offer.compensation_currency
                )
                outcome = PlacementOutcome(
                    tenant_id=tenant_context.tenant_id,
                    outcome_number=out_no,
                    offer_id=offer.id,
                    application_id=app.id,
                    opportunity_id=opp.id,
                    employer_id=offer.employer_id,
                    student_id=offer.student_id,
                    department_id=app.department_id,
                    program_id=app.program_id,
                    outcome_category=payload.outcome_category or opp.opportunity_type,
                    verification_status="verified",
                    verified_compensation_amount=comp_amt,
                    verified_compensation_currency=comp_cur,
                    joining_date=payload.joining_date,
                    verification_notes=payload.verification_notes,
                    verified_by_user_id=identity.user_id,
                    verified_at=now,
                    created_by_user_id=identity.user_id,
                    updated_by_user_id=identity.user_id,
                )
                db.add(outcome)
                prev_app_status = app.status
                offer.status = "verified_placed"
                offer.verified_by_user_id = identity.user_id
                offer.verified_at = now
                offer.updated_by_user_id = identity.user_id
                app.status = "placed"
                app.updated_by_user_id = identity.user_id
                await db.flush()
                await add_application_history(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    application_id=app.id,
                    from_status=prev_app_status,
                    to_status="placed",
                    reason=f"Final outcome {out_no} verified",
                    actor_user_id=identity.user_id,
                )
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="outcome",
                    entity_id=outcome.id,
                    actor_user_id=identity.user_id,
                    action="outcome_verified",
                    new_value={
                        "outcome_number": outcome.outcome_number,
                        "verification_status": outcome.verification_status,
                        "outcome_category": outcome.outcome_category,
                    },
                    reason=payload.verification_notes,
                )
                await db.flush()
                await db.refresh(outcome)
                return await self._build_outcome_item(db, outcome)
            except DBAPIError as exc:
                raise_placement_conflict(exc, fallback_detail="Unable to verify placement outcome.")

    async def correct_outcome(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        outcome_id: UUID,
        payload: OutcomeCorrectRequest,
    ) -> OutcomeItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await require_placement_perm(
                self._db_manager,
                identity=identity,
                permission="placement.outcome.verify",
                resource_type="placement_outcome",
                resource_id=outcome_id,
            )
            try:
                outcome = (
                    await db.execute(
                        select(PlacementOutcome)
                        .where(
                            PlacementOutcome.tenant_id == tenant_context.tenant_id,
                            PlacementOutcome.id == outcome_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if outcome is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="PLACEMENT_OUTCOME_NOT_FOUND",
                        title="Outcome not found",
                        detail="Placement outcome was not found.",
                    )
                prev = {
                    "verification_status": outcome.verification_status,
                    "joining_date": str(outcome.joining_date) if outcome.joining_date else None,
                    "verified_compensation_amount": money_str(outcome.verified_compensation_amount),
                }
                if payload.verification_status is not None:
                    outcome.verification_status = payload.verification_status
                if payload.joining_date is not None:
                    outcome.joining_date = payload.joining_date
                if payload.verified_compensation_amount is not None:
                    outcome.verified_compensation_amount = payload.verified_compensation_amount
                if payload.verified_compensation_currency is not None:
                    outcome.verified_compensation_currency = payload.verified_compensation_currency
                if payload.verification_notes is not None:
                    outcome.verification_notes = payload.verification_notes
                outcome.correction_reason = payload.correction_reason
                outcome.last_corrected_by_user_id = identity.user_id
                outcome.last_corrected_at = datetime.now(UTC)
                outcome.updated_by_user_id = identity.user_id
                await db.flush()
                await add_placement_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="outcome",
                    entity_id=outcome.id,
                    actor_user_id=identity.user_id,
                    action="outcome_corrected",
                    previous_value=prev,
                    new_value={
                        "verification_status": outcome.verification_status,
                        "joining_date": str(outcome.joining_date) if outcome.joining_date else None,
                        "verified_compensation_amount": money_str(
                            outcome.verified_compensation_amount
                        ),
                    },
                    reason=payload.correction_reason,
                )
                await db.flush()
                await db.refresh(outcome)
                return await self._build_outcome_item(db, outcome)
            except DBAPIError as exc:
                raise_placement_conflict(
                    exc, fallback_detail="Unable to correct placement outcome."
                )
