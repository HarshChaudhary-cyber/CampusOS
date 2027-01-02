"""Role-authorized, SQL-pushed operational analytics across all 12 CampusOS modules."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.security import UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.academics.models import Program
from app.modules.access.dependencies import record_authz_denial
from app.modules.admissions.models import AdmissionCycle, AdmissionCycleProgram, Application
from app.modules.attendance.models import AttendanceRecord, AttendanceSession
from app.modules.comms_workflows.helpers import (
    has_cwf_permission,
    resolve_cwf_scope,
)
from app.modules.comms_workflows.models import (
    CommsAnnouncement,
    CommsAnnouncementRead,
    CommsNotification,
    WorkflowInstance,
    WorkflowTask,
)
from app.modules.comms_workflows.schemas import (
    AnalyticsCategorySection,
    AnalyticsDashboardResponse,
    MetricDefinitionItem,
)
from app.modules.examinations.models import Examination, ExaminationResult
from app.modules.facilities.models import FacilityMaintenanceRequest, FacilityRoom
from app.modules.finance.models import FeeInvoice, FeePayment, FeePaymentAllocation
from app.modules.hr.models import Employee, FacultyProfile
from app.modules.placement.models import (
    PlacementApplication,
    PlacementOpportunity,
    PlacementOutcome,
)
from app.modules.research.models import (
    ResearchFundingAward,
    ResearchProject,
    ResearchPublication,
)
from app.modules.sis.models import Student, StudentAcademicAssociation
from app.modules.student_services.models import StudentServiceRequest

METRIC_DEFINITIONS: tuple[MetricDefinitionItem, ...] = (
    MetricDefinitionItem(
        key="admissions.total_applications",
        category="admissions",
        label="Applications in Window",
        formula="COUNT(applications) created within window_days (dept-filtered via program)",
        unit="count",
    ),
    MetricDefinitionItem(
        key="sis.enrolled_students",
        category="sis",
        label="Active Students",
        formula="COUNT(DISTINCT students) with active primary association",
        unit="count",
    ),
    MetricDefinitionItem(
        key="attendance.present_rate_pct",
        category="attendance",
        label="Attendance Rate (%)",
        formula="(present + late) * 100.0 / total marked records in window",
        unit="percent",
    ),
    MetricDefinitionItem(
        key="examinations.published_pass_rate_pct",
        category="examinations",
        label="Published Pass Rate (%)",
        formula="passed * 100.0 / published examination_results in window",
        unit="percent",
    ),
    MetricDefinitionItem(
        key="finance.collected_total",
        category="finance",
        label="Verified Fee Collections",
        formula="SUM(fee_payments.amount) WHERE status = 'verified' within window",
        unit="currency_units",
    ),
    MetricDefinitionItem(
        key="hr.active_employees",
        category="hr",
        label="Active Employees",
        formula="COUNT(employees) WHERE employment_status = 'active'",
        unit="count",
    ),
    MetricDefinitionItem(
        key="facilities.open_blocking_maintenance",
        category="facilities",
        label="Blocking Maintenance Requests",
        formula="COUNT(facility_maintenance_requests) active with blocks_scheduling = true",
        unit="count",
    ),
    MetricDefinitionItem(
        key="placement.verified_outcomes",
        category="placement",
        label="Verified Placements",
        formula="COUNT(placement_outcomes) WHERE verification_status = 'verified'",
        unit="count",
    ),
    MetricDefinitionItem(
        key="student_services.open_requests",
        category="student_services",
        label="Open Service Tickets",
        formula=(
            "COUNT(student_service_requests) NOT IN ('resolved','closed','withdrawn','cancelled')"
        ),
        unit="count",
    ),
    MetricDefinitionItem(
        key="research.active_projects",
        category="research",
        label="Active Research Projects",
        formula="COUNT(research_projects) WHERE status IN ('approved','active')",
        unit="count",
    ),
    MetricDefinitionItem(
        key="announcements.published_count",
        category="announcements",
        label="Published Announcements",
        formula="COUNT(comms_announcements) WHERE status = 'published'",
        unit="count",
    ),
    MetricDefinitionItem(
        key="workflows.avg_turnaround_hours",
        category="workflows",
        label="Avg Workflow Turnaround (hrs)",
        formula="AVG(completed_at - created_at) across completed workflow_instances in window",
        unit="hours",
    ),
)

DEFERRED_METRICS: tuple[str, ...] = (
    "Multi-channel email/SMS/push delivery bounce and open telemetry (deferred until external "
    "provider integration).",
    "Predictive student dropout or financial default risk scores (intentionally omitted — "
    "analytics reports authoritative historical facts only).",
    "Real-time WebSocket SLA breach alerts and cross-campus power/IoT energy utilization.",
)


class AnalyticsService:
    """Bounded, permission-aware institutional & departmental analytics engine."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db_manager = db_manager

    def _authorized_depts_for_domain_perm(
        self, identity: UserIdentity, perm: str, requested_depts: tuple[UUID, ...]
    ) -> tuple[bool, tuple[UUID, ...]]:
        """
        Resolve SQL-enforceable department scope for a specific domain report permission.

        Returns `(allowed, filter_dept_ids)`:
        - If the actor holds `perm` at INSTITUTION scope, returns `(True, requested_depts)`.
        - Otherwise, intersects `requested_depts` (if any) with the actor's DEPARTMENT bindings
          for `perm` so no unauthorized department is ever queried or aggregated.
        """
        if perm not in identity.permissions:
            return (False, ())
        if has_cwf_permission(identity, perm, None, allow_institution=True):
            return (True, requested_depts)

        _, _, perm_depts = resolve_cwf_scope(identity, perm)
        if not perm_depts:
            return (False, ())
        if requested_depts:
            scoped = tuple(sorted((set(requested_depts) & set(perm_depts)), key=str))
            return (bool(scoped), scoped)
        return (True, tuple(sorted(perm_depts, key=str)))

    async def get_dashboard(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        requested_department_id: UUID | None = None,
        window_days: int = 90,
    ) -> AnalyticsDashboardResponse:
        bounded_days = max(1, min(365, window_days))
        since_dt = datetime.now(UTC) - timedelta(days=bounded_days)

        has_inst, inst_wide, _ = resolve_cwf_scope(identity, "analytics.institution.view")
        if "analytics.institution.view" not in identity.permissions:
            has_inst, inst_wide = False, False
        has_dept, dept_inst, dept_ids = resolve_cwf_scope(identity, "analytics.department.view")
        if "analytics.department.view" not in identity.permissions:
            has_dept, dept_inst, dept_ids = False, False, frozenset()
        has_self = "analytics.self.view" in identity.permissions

        if has_inst and inst_wide:
            filter_depts: tuple[UUID, ...] = (
                (requested_department_id,) if requested_department_id else ()
            )
            scope_mode = "department" if filter_depts else "institution"
        elif has_dept and (dept_inst or dept_ids):
            if dept_inst:
                filter_depts = (requested_department_id,) if requested_department_id else ()
                scope_mode = "department" if filter_depts else "institution"
            else:
                if requested_department_id and requested_department_id not in dept_ids:
                    await record_authz_denial(
                        self._db_manager,
                        actor_user_id=identity.user_id,
                        tenant_id=tenant_context.tenant_id,
                        membership_id=identity.membership_id,
                        action="analytics.department.denied",
                        resource_type="department",
                        resource_id=str(requested_department_id),
                        reason="Requested department is outside actor's analytics scope.",
                    )
                    raise CampusOSError(
                        status_code=status.HTTP_403_FORBIDDEN,
                        code="ANALYTICS_SCOPE_DENIED",
                        title="Analytics scope denied",
                        detail="Requested department is outside your authorized scope.",
                    )
                scope_mode = "department"
                filter_depts = (
                    (requested_department_id,) if requested_department_id else tuple(dept_ids)
                )
        elif has_self:
            scope_mode = "self"
            filter_depts = ()
        else:
            await record_authz_denial(
                self._db_manager,
                actor_user_id=identity.user_id,
                tenant_id=tenant_context.tenant_id,
                membership_id=identity.membership_id,
                action="analytics.dashboard.denied",
                resource_type="analytics",
                resource_id=None,
                reason="Missing analytics view permission.",
            )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="ANALYTICS_ACCESS_DENIED",
                title="Analytics Access Denied",
                detail="You do not have permission to view analytics dashboards.",
            )

        async with self._db_manager.tenant_session(tenant_context) as db:
            if scope_mode == "self":
                sections = await self._build_self_sections(
                    db, tenant_id=tenant_context.tenant_id, identity=identity, since_dt=since_dt
                )
            else:
                sections = await self._build_staff_sections(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    identity=identity,
                    scope_mode=scope_mode,  # type: ignore[arg-type]
                    dept_ids=filter_depts,
                    since_dt=since_dt,
                )

            return AnalyticsDashboardResponse(
                scope_mode=scope_mode,  # type: ignore[arg-type]
                department_id=filter_depts[0] if len(filter_depts) == 1 else None,
                window_days=bounded_days,
                generated_at=datetime.now(UTC),
                deferred_metrics=list(DEFERRED_METRICS),
                metric_definitions=list(METRIC_DEFINITIONS),
                sections=sections,
            )

    async def _build_self_sections(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        identity: UserIdentity,
        since_dt: datetime,
    ) -> list[AnalyticsCategorySection]:
        unread_notif = int(
            (
                await db.execute(
                    select(func.count(CommsNotification.id)).where(
                        CommsNotification.tenant_id == tenant_id,
                        CommsNotification.recipient_user_id == identity.user_id,
                        CommsNotification.status == "unread",
                    )
                )
            ).scalar_one()
        )
        my_acks = int(
            (
                await db.execute(
                    select(func.count(CommsAnnouncementRead.id)).where(
                        CommsAnnouncementRead.tenant_id == tenant_id,
                        CommsAnnouncementRead.user_id == identity.user_id,
                        CommsAnnouncementRead.acknowledged_at.is_not(None),
                    )
                )
            ).scalar_one()
        )
        my_tickets = int(
            (
                await db.execute(
                    select(func.count(StudentServiceRequest.id)).where(
                        StudentServiceRequest.tenant_id == tenant_id,
                        StudentServiceRequest.requester_user_id == identity.user_id,
                        StudentServiceRequest.created_at >= since_dt,
                    )
                )
            ).scalar_one()
        )
        my_wf = int(
            (
                await db.execute(
                    select(func.count(WorkflowInstance.id)).where(
                        WorkflowInstance.tenant_id == tenant_id,
                        WorkflowInstance.requester_user_id == identity.user_id,
                        WorkflowInstance.status == "in_progress",
                    )
                )
            ).scalar_one()
        )
        stu = (
            await db.execute(
                select(Student.id).where(
                    Student.tenant_id == tenant_id, Student.user_id == identity.user_id
                )
            )
        ).scalar_one_or_none()
        att_metrics: dict[str, int | float | str | None] = {}
        att_available = False
        att_reason: str | None = "No linked student attendance records."
        if stu is not None:
            row = (
                await db.execute(
                    select(
                        func.count(AttendanceRecord.id),
                        func.coalesce(
                            func.sum(
                                case((AttendanceRecord.status.in_(["present", "late"]), 1), else_=0)
                            ),
                            0,
                        ),
                    ).where(
                        AttendanceRecord.tenant_id == tenant_id,
                        AttendanceRecord.student_id == stu,
                        AttendanceRecord.created_at >= since_dt,
                    )
                )
            ).one()
            total_att = int(row[0] or 0)
            present_att = int(row[1] or 0)
            att_available = True
            att_reason = None
            att_metrics = {
                "marked_sessions": total_att,
                "present_or_late": present_att,
                "attendance_rate_pct": round((present_att * 100.0 / total_att), 1)
                if total_att > 0
                else None,
            }

        return [
            AnalyticsCategorySection(
                category="attendance",
                title="My Attendance",
                available=att_available,
                scope="self" if att_available else "unavailable",
                unavailable_reason=att_reason,
                metrics=att_metrics,
            ),
            AnalyticsCategorySection(
                category="student_services",
                title="My Support Requests",
                available=True,
                scope="self",
                metrics={"requests_in_window": my_tickets},
            ),
            AnalyticsCategorySection(
                category="announcements",
                title="My Communications",
                available=True,
                scope="self",
                metrics={
                    "unread_notifications": unread_notif,
                    "announcements_acknowledged": my_acks,
                },
            ),
            AnalyticsCategorySection(
                category="workflows",
                title="My Workflow Requests",
                available=True,
                scope="self",
                metrics={"in_progress_requests": my_wf},
            ),
        ]

    async def _build_staff_sections(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        identity: UserIdentity,
        scope_mode: str,
        dept_ids: tuple[UUID, ...],
        since_dt: datetime,
    ) -> list[AnalyticsCategorySection]:
        _ = scope_mode
        sections: list[AnalyticsCategorySection] = []

        # 1. Admissions Pipeline
        adm_app_ok, adm_app_depts = self._authorized_depts_for_domain_perm(
            identity, "admissions.application.view", dept_ids
        )
        adm_cyc_ok, adm_cyc_depts = self._authorized_depts_for_domain_perm(
            identity, "admissions.cycle.view", dept_ids
        )
        if not (adm_app_ok or adm_cyc_ok):
            sections.append(
                AnalyticsCategorySection(
                    category="admissions",
                    title="Admissions Pipeline",
                    available=False,
                    scope="unavailable",
                    unavailable_reason="Requires admissions view permission.",
                )
            )
        else:
            eff_adm_depts = (
                adm_app_depts
                if adm_app_ok and adm_app_depts
                else adm_cyc_depts
                if adm_cyc_ok and adm_cyc_depts
                else ()
            )
            if not eff_adm_depts and dept_ids:
                eff_adm_depts = dept_ids
            adm_scope = "department" if eff_adm_depts else "institution"

            adm_q = (
                select(
                    func.count(Application.id),
                    func.coalesce(
                        func.sum(case((Application.status == "submitted", 1), else_=0)), 0
                    ),
                    func.coalesce(
                        func.sum(case((Application.status == "under_review", 1), else_=0)), 0
                    ),
                    func.coalesce(
                        func.sum(case((Application.status == "approved", 1), else_=0)), 0
                    ),
                    func.coalesce(
                        func.sum(case((Application.status == "rejected", 1), else_=0)), 0
                    ),
                )
                .join(
                    Program,
                    and_(
                        Program.tenant_id == Application.tenant_id,
                        Program.id == Application.program_id,
                    ),
                )
                .where(Application.tenant_id == tenant_id, Application.created_at >= since_dt)
            )
            cycles_q = select(func.count(func.distinct(AdmissionCycle.id))).where(
                AdmissionCycle.tenant_id == tenant_id,
                AdmissionCycle.status == "open",
            )
            if eff_adm_depts:
                adm_q = adm_q.where(Program.department_id.in_(eff_adm_depts))
                cycles_q = cycles_q.where(
                    exists(
                        select(1)
                        .select_from(AdmissionCycleProgram)
                        .join(
                            Program,
                            and_(
                                Program.tenant_id == AdmissionCycleProgram.tenant_id,
                                Program.id == AdmissionCycleProgram.program_id,
                            ),
                        )
                        .where(
                            AdmissionCycleProgram.tenant_id == AdmissionCycle.tenant_id,
                            AdmissionCycleProgram.cycle_id == AdmissionCycle.id,
                            AdmissionCycleProgram.is_active.is_(True),
                            Program.department_id.in_(eff_adm_depts),
                        )
                    )
                )
            adm_row = (await db.execute(adm_q)).one()
            open_cycles = int((await db.execute(cycles_q)).scalar_one())
            sections.append(
                AnalyticsCategorySection(
                    category="admissions",
                    title="Admissions Pipeline",
                    available=True,
                    scope=adm_scope,  # type: ignore[arg-type]
                    metrics={
                        "open_cycles": open_cycles,
                        "total_applications": int(adm_row[0] or 0),
                        "submitted": int(adm_row[1] or 0),
                        "under_review": int(adm_row[2] or 0),
                        "approved": int(adm_row[3] or 0),
                        "rejected": int(adm_row[4] or 0),
                    },
                )
            )

        # 2. Student Enrollment & Progression
        sis_ok, sis_depts = self._authorized_depts_for_domain_perm(
            identity, "sis.student.view", dept_ids
        )
        if not sis_ok:
            sections.append(
                AnalyticsCategorySection(
                    category="sis",
                    title="Student Enrollment & Progression",
                    available=False,
                    scope="unavailable",
                    unavailable_reason="Requires sis.student.view permission.",
                )
            )
        else:
            sis_q = (
                select(
                    func.count(func.distinct(Student.id)),
                    func.coalesce(func.sum(case((Student.status == "enrolled", 1), else_=0)), 0),
                    func.coalesce(func.sum(case((Student.status == "graduated", 1), else_=0)), 0),
                )
                .join(
                    StudentAcademicAssociation,
                    and_(
                        StudentAcademicAssociation.tenant_id == Student.tenant_id,
                        StudentAcademicAssociation.student_id == Student.id,
                        StudentAcademicAssociation.is_primary.is_(True),
                    ),
                )
                .where(Student.tenant_id == tenant_id)
            )
            if sis_depts:
                sis_q = sis_q.where(StudentAcademicAssociation.department_id.in_(sis_depts))
            sis_row = (await db.execute(sis_q)).one()
            sections.append(
                AnalyticsCategorySection(
                    category="sis",
                    title="Student Enrollment & Progression",
                    available=True,
                    scope="department" if sis_depts else "institution",
                    metrics={
                        "enrolled_students": int(sis_row[0] or 0),
                        "active_students": int(sis_row[1] or 0),
                        "graduated_students": int(sis_row[2] or 0),
                    },
                )
            )

        # 3. Attendance Summaries
        att_ok, att_depts = self._authorized_depts_for_domain_perm(
            identity, "attendance.report.view", dept_ids
        )
        if not att_ok:
            sections.append(
                AnalyticsCategorySection(
                    category="attendance",
                    title="Attendance Summaries",
                    available=False,
                    scope="unavailable",
                    unavailable_reason="Requires attendance.report.view permission.",
                )
            )
        else:
            att_q = (
                select(
                    func.count(AttendanceRecord.id),
                    func.coalesce(
                        func.sum(
                            case((AttendanceRecord.status.in_(["present", "late"]), 1), else_=0)
                        ),
                        0,
                    ),
                )
                .join(
                    AttendanceSession,
                    and_(
                        AttendanceSession.tenant_id == AttendanceRecord.tenant_id,
                        AttendanceSession.id == AttendanceRecord.attendance_session_id,
                    ),
                )
                .where(
                    AttendanceRecord.tenant_id == tenant_id,
                    AttendanceRecord.created_at >= since_dt,
                )
            )
            sess_q = select(func.count(AttendanceSession.id)).where(
                AttendanceSession.tenant_id == tenant_id,
                AttendanceSession.created_at >= since_dt,
            )
            if att_depts:
                att_q = att_q.where(AttendanceSession.department_id.in_(att_depts))
                sess_q = sess_q.where(AttendanceSession.department_id.in_(att_depts))
            att_row = (await db.execute(att_q)).one()
            sess_cnt = int((await db.execute(sess_q)).scalar_one())
            total_rec = int(att_row[0] or 0)
            present_rec = int(att_row[1] or 0)
            sections.append(
                AnalyticsCategorySection(
                    category="attendance",
                    title="Attendance Summaries",
                    available=True,
                    scope="department" if att_depts else "institution",
                    metrics={
                        "sessions_in_window": sess_cnt,
                        "marked_records": total_rec,
                        "present_rate_pct": round(present_rec * 100.0 / total_rec, 1)
                        if total_rec > 0
                        else None,
                    },
                )
            )

        # 4. Examination & Results Summaries
        exam_ok, exam_depts = self._authorized_depts_for_domain_perm(
            identity, "exams.reports.view", dept_ids
        )
        if not exam_ok:
            sections.append(
                AnalyticsCategorySection(
                    category="examinations",
                    title="Examination & Results",
                    available=False,
                    scope="unavailable",
                    unavailable_reason="Requires exams.reports.view permission.",
                )
            )
        else:
            exam_q = (
                select(
                    func.count(ExaminationResult.id),
                    func.coalesce(
                        func.sum(case((ExaminationResult.result_status == "pass", 1), else_=0)), 0
                    ),
                )
                .join(
                    Examination,
                    and_(
                        Examination.tenant_id == ExaminationResult.tenant_id,
                        Examination.id == ExaminationResult.examination_id,
                    ),
                )
                .where(
                    ExaminationResult.tenant_id == tenant_id,
                    ExaminationResult.is_published.is_(True),
                    ExaminationResult.created_at >= since_dt,
                )
            )
            if exam_depts:
                exam_q = exam_q.where(Examination.department_id.in_(exam_depts))
            ex_row = (await db.execute(exam_q)).one()
            pub_res = int(ex_row[0] or 0)
            pass_res = int(ex_row[1] or 0)
            sections.append(
                AnalyticsCategorySection(
                    category="examinations",
                    title="Examination & Results",
                    available=True,
                    scope="department" if exam_depts else "institution",
                    metrics={
                        "published_results": pub_res,
                        "passed_results": pass_res,
                        "published_pass_rate_pct": round(pass_res * 100.0 / pub_res, 1)
                        if pub_res > 0
                        else None,
                    },
                )
            )

        # 5. Finance & Fees (strictly protected by finance.report.view!)
        fin_ok, fin_depts = self._authorized_depts_for_domain_perm(
            identity, "finance.report.view", dept_ids
        )
        if fin_ok:
            inv_q = (
                select(
                    func.count(FeeInvoice.id),
                    func.coalesce(func.sum(FeeInvoice.total_amount), 0),
                    func.coalesce(func.sum(FeeInvoice.outstanding_amount), 0),
                )
                .join(
                    Program,
                    and_(
                        Program.tenant_id == FeeInvoice.tenant_id,
                        Program.id == FeeInvoice.program_id,
                    ),
                )
                .where(
                    FeeInvoice.tenant_id == tenant_id,
                    FeeInvoice.status != "cancelled",
                    FeeInvoice.created_at >= since_dt,
                )
            )
            if fin_depts:
                inv_q = inv_q.where(Program.department_id.in_(fin_depts))
                alloc_match = exists(
                    select(1)
                    .select_from(FeePaymentAllocation)
                    .join(
                        FeeInvoice,
                        and_(
                            FeeInvoice.tenant_id == FeePaymentAllocation.tenant_id,
                            FeeInvoice.id == FeePaymentAllocation.invoice_id,
                        ),
                    )
                    .join(
                        Program,
                        and_(
                            Program.tenant_id == FeeInvoice.tenant_id,
                            Program.id == FeeInvoice.program_id,
                        ),
                    )
                    .where(
                        FeePaymentAllocation.tenant_id == FeePayment.tenant_id,
                        FeePaymentAllocation.payment_id == FeePayment.id,
                        FeePaymentAllocation.status == "active",
                        Program.department_id.in_(fin_depts),
                    )
                )
                any_alloc = exists(
                    select(1).where(
                        FeePaymentAllocation.tenant_id == FeePayment.tenant_id,
                        FeePaymentAllocation.payment_id == FeePayment.id,
                        FeePaymentAllocation.status == "active",
                    )
                )
                target_match = exists(
                    select(1)
                    .select_from(FeeInvoice)
                    .join(
                        Program,
                        and_(
                            Program.tenant_id == FeeInvoice.tenant_id,
                            Program.id == FeeInvoice.program_id,
                        ),
                    )
                    .where(
                        FeeInvoice.tenant_id == FeePayment.tenant_id,
                        FeeInvoice.id == FeePayment.target_invoice_id,
                        Program.department_id.in_(fin_depts),
                    )
                )
                pay_count_q = select(func.count(func.distinct(FeePayment.id))).where(
                    FeePayment.tenant_id == tenant_id,
                    FeePayment.status == "verified",
                    FeePayment.created_at >= since_dt,
                    or_(alloc_match, and_(~any_alloc, target_match)),
                )
                alloc_sum_q = (
                    select(func.coalesce(func.sum(FeePaymentAllocation.amount), 0))
                    .select_from(FeePaymentAllocation)
                    .join(
                        FeePayment,
                        and_(
                            FeePayment.tenant_id == FeePaymentAllocation.tenant_id,
                            FeePayment.id == FeePaymentAllocation.payment_id,
                        ),
                    )
                    .join(
                        FeeInvoice,
                        and_(
                            FeeInvoice.tenant_id == FeePaymentAllocation.tenant_id,
                            FeeInvoice.id == FeePaymentAllocation.invoice_id,
                        ),
                    )
                    .join(
                        Program,
                        and_(
                            Program.tenant_id == FeeInvoice.tenant_id,
                            Program.id == FeeInvoice.program_id,
                        ),
                    )
                    .where(
                        FeePaymentAllocation.tenant_id == tenant_id,
                        FeePaymentAllocation.status == "active",
                        FeePayment.status == "verified",
                        FeePayment.created_at >= since_dt,
                        Program.department_id.in_(fin_depts),
                    )
                )
                inv_row = (await db.execute(inv_q)).one()
                verified_cnt = int((await db.execute(pay_count_q)).scalar_one())
                alloc_collected = float((await db.execute(alloc_sum_q)).scalar_one() or 0)
                fin_metrics: dict[str, int | float | str | None] = {
                    "active_invoices": int(inv_row[0] or 0),
                    "billed_total": float(inv_row[1] or 0),
                    "outstanding_total": float(inv_row[2] or 0),
                    "verified_payments": verified_cnt,
                    "allocated_collected_total": alloc_collected,
                    # Whole-payment total omitted (None) under department scope because
                    # unallocated advance payments cannot be attributed to one department.
                    "collected_total": None,
                }
            else:
                pay_q = select(
                    func.count(FeePayment.id),
                    func.coalesce(func.sum(FeePayment.amount), 0),
                ).where(
                    FeePayment.tenant_id == tenant_id,
                    FeePayment.status == "verified",
                    FeePayment.created_at >= since_dt,
                )
                inv_row = (await db.execute(inv_q)).one()
                pay_row = (await db.execute(pay_q)).one()
                fin_metrics = {
                    "active_invoices": int(inv_row[0] or 0),
                    "billed_total": float(inv_row[1] or 0),
                    "outstanding_total": float(inv_row[2] or 0),
                    "verified_payments": int(pay_row[0] or 0),
                    "collected_total": float(pay_row[1] or 0),
                }
            sections.append(
                AnalyticsCategorySection(
                    category="finance",
                    title="Fee Collection & Balances",
                    available=True,
                    scope="department" if fin_depts else "institution",
                    metrics=fin_metrics,
                )
            )
        else:
            sections.append(
                AnalyticsCategorySection(
                    category="finance",
                    title="Fee Collection & Balances",
                    available=False,
                    scope="unavailable",
                    unavailable_reason="Protected financial metrics require finance.report.view.",
                )
            )

        # 6. Faculty & HR (strictly protected by hr.report.view!)
        hr_ok, hr_depts = self._authorized_depts_for_domain_perm(
            identity, "hr.report.view", dept_ids
        )
        if hr_ok:
            emp_q = select(func.count(Employee.id)).where(
                Employee.tenant_id == tenant_id,
                Employee.employment_status == "active",
            )
            fac_q = select(func.count(FacultyProfile.id)).where(
                FacultyProfile.tenant_id == tenant_id,
                FacultyProfile.is_eligible_for_teaching.is_(True),
            )
            if hr_depts:
                emp_q = emp_q.where(Employee.department_id.in_(hr_depts))
                fac_q = fac_q.where(FacultyProfile.department_id.in_(hr_depts))
            sections.append(
                AnalyticsCategorySection(
                    category="hr",
                    title="Faculty & HR Summaries",
                    available=True,
                    scope="department" if hr_depts else "institution",
                    metrics={
                        "active_employees": int((await db.execute(emp_q)).scalar_one()),
                        "teaching_eligible_faculty": int((await db.execute(fac_q)).scalar_one()),
                    },
                )
            )
        else:
            sections.append(
                AnalyticsCategorySection(
                    category="hr",
                    title="Faculty & HR Summaries",
                    available=False,
                    scope="unavailable",
                    unavailable_reason="Protected HR workforce metrics require hr.report.view.",
                )
            )

        # 7. Facilities & Maintenance
        fac_ok, fac_depts = self._authorized_depts_for_domain_perm(
            identity, "facilities.report.view", dept_ids
        )
        if not fac_ok:
            sections.append(
                AnalyticsCategorySection(
                    category="facilities",
                    title="Facility Maintenance & Rooms",
                    available=False,
                    scope="unavailable",
                    unavailable_reason="Requires facilities.report.view permission.",
                )
            )
        else:
            room_q = select(
                func.count(FacilityRoom.id),
                func.coalesce(
                    func.sum(case((FacilityRoom.operational_status == "operational", 1), else_=0)),
                    0,
                ),
            ).where(FacilityRoom.tenant_id == tenant_id)
            mnt_q = (
                select(
                    func.count(FacilityMaintenanceRequest.id),
                    func.coalesce(
                        func.sum(
                            case(
                                (FacilityMaintenanceRequest.blocks_scheduling.is_(True), 1),
                                else_=0,
                            )
                        ),
                        0,
                    ),
                )
                .outerjoin(
                    FacilityRoom,
                    and_(
                        FacilityRoom.tenant_id == FacilityMaintenanceRequest.tenant_id,
                        FacilityRoom.id == FacilityMaintenanceRequest.room_id,
                    ),
                )
                .where(
                    FacilityMaintenanceRequest.tenant_id == tenant_id,
                    FacilityMaintenanceRequest.status.in_(
                        ["submitted", "acknowledged", "assigned", "in_progress"]
                    ),
                )
            )
            if fac_depts:
                room_q = room_q.where(FacilityRoom.department_id.in_(fac_depts))
                mnt_q = mnt_q.where(FacilityRoom.department_id.in_(fac_depts))
            r_row = (await db.execute(room_q)).one()
            m_row = (await db.execute(mnt_q)).one()
            sections.append(
                AnalyticsCategorySection(
                    category="facilities",
                    title="Facility Maintenance & Rooms",
                    available=True,
                    scope="department" if fac_depts else "institution",
                    metrics={
                        "total_rooms": int(r_row[0] or 0),
                        "operational_rooms": int(r_row[1] or 0),
                        "active_maintenance_requests": int(m_row[0] or 0),
                        "open_blocking_maintenance": int(m_row[1] or 0),
                    },
                )
            )

        # 8. Placement Outcomes
        plc_ok, plc_depts = self._authorized_depts_for_domain_perm(
            identity, "placement.report.view", dept_ids
        )
        if not plc_ok:
            sections.append(
                AnalyticsCategorySection(
                    category="placement",
                    title="Placement Outcomes",
                    available=False,
                    scope="unavailable",
                    unavailable_reason="Requires placement.report.view permission.",
                )
            )
        else:
            opp_q = select(func.count(PlacementOpportunity.id)).where(
                PlacementOpportunity.tenant_id == tenant_id,
                PlacementOpportunity.status == "open",
            )
            papp_q = select(func.count(PlacementApplication.id)).where(
                PlacementApplication.tenant_id == tenant_id,
                PlacementApplication.created_at >= since_dt,
            )
            pout_q = select(func.count(PlacementOutcome.id)).where(
                PlacementOutcome.tenant_id == tenant_id,
                PlacementOutcome.verification_status == "verified",
            )
            if plc_depts:
                # Strictly department-owned opportunities only; campus-wide opportunities
                # (department_id IS NULL) are excluded to avoid institution-wide aggregation.
                opp_q = opp_q.where(PlacementOpportunity.department_id.in_(plc_depts))
                papp_q = papp_q.where(PlacementApplication.department_id.in_(plc_depts))
                pout_q = pout_q.where(PlacementOutcome.department_id.in_(plc_depts))
            sections.append(
                AnalyticsCategorySection(
                    category="placement",
                    title="Placement Outcomes",
                    available=True,
                    scope="department" if plc_depts else "institution",
                    metrics={
                        "open_opportunities": int((await db.execute(opp_q)).scalar_one()),
                        "applications_in_window": int((await db.execute(papp_q)).scalar_one()),
                        "verified_outcomes": int((await db.execute(pout_q)).scalar_one()),
                    },
                )
            )

        # 9. Student Services
        ss_ok, ss_depts = self._authorized_depts_for_domain_perm(
            identity, "student_service.report.view", dept_ids
        )
        if not ss_ok:
            sections.append(
                AnalyticsCategorySection(
                    category="student_services",
                    title="Student Service Requests",
                    available=False,
                    scope="unavailable",
                    unavailable_reason="Requires student_service.report.view permission.",
                )
            )
        else:
            ss_q = select(
                func.count(StudentServiceRequest.id),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                ~StudentServiceRequest.status.in_(
                                    ["resolved", "closed", "withdrawn", "cancelled"]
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
                        case((StudentServiceRequest.status.in_(["resolved", "closed"]), 1), else_=0)
                    ),
                    0,
                ),
            ).where(
                StudentServiceRequest.tenant_id == tenant_id,
                StudentServiceRequest.created_at >= since_dt,
            )
            if ss_depts:
                ss_q = ss_q.where(StudentServiceRequest.department_id.in_(ss_depts))
            ss_row = (await db.execute(ss_q)).one()
            sections.append(
                AnalyticsCategorySection(
                    category="student_services",
                    title="Student Service Requests",
                    available=True,
                    scope="department" if ss_depts else "institution",
                    metrics={
                        "requests_in_window": int(ss_row[0] or 0),
                        "open_requests": int(ss_row[1] or 0),
                        "resolved_requests": int(ss_row[2] or 0),
                    },
                )
            )

        # 10. Research & Institutional Development
        res_ok, res_depts = self._authorized_depts_for_domain_perm(
            identity, "research.report.view", dept_ids
        )
        if not res_ok:
            sections.append(
                AnalyticsCategorySection(
                    category="research",
                    title="Research Projects & Funding",
                    available=False,
                    scope="unavailable",
                    unavailable_reason="Requires research.report.view permission.",
                )
            )
        else:
            rp_q = select(
                func.count(ResearchProject.id),
                func.coalesce(
                    func.sum(
                        case((ResearchProject.status.in_(["approved", "active"]), 1), else_=0)
                    ),
                    0,
                ),
            ).where(ResearchProject.tenant_id == tenant_id)
            ra_q = select(func.coalesce(func.sum(ResearchFundingAward.awarded_amount), 0)).where(
                ResearchFundingAward.tenant_id == tenant_id,
                ResearchFundingAward.status.in_(["active", "completed"]),
            )
            rpub_q = select(func.count(ResearchPublication.id)).where(
                ResearchPublication.tenant_id == tenant_id,
                ResearchPublication.verification_status == "verified",
            )
            if res_depts:
                rp_q = rp_q.where(ResearchProject.department_id.in_(res_depts))
                ra_q = ra_q.where(ResearchFundingAward.department_id.in_(res_depts))
                rpub_q = rpub_q.where(ResearchPublication.department_id.in_(res_depts))
            rp_row = (await db.execute(rp_q)).one()
            sections.append(
                AnalyticsCategorySection(
                    category="research",
                    title="Research Projects & Funding",
                    available=True,
                    scope="department" if res_depts else "institution",
                    metrics={
                        "total_projects": int(rp_row[0] or 0),
                        "active_projects": int(rp_row[1] or 0),
                        "active_awarded_funding": float((await db.execute(ra_q)).scalar_one() or 0),
                        "verified_publications": int((await db.execute(rpub_q)).scalar_one()),
                    },
                )
            )

        # 11. Announcement Engagement (strictly protected by comms.announcement.view)
        ann_ok, ann_depts = self._authorized_depts_for_domain_perm(
            identity, "comms.announcement.view", dept_ids
        )
        if not ann_ok:
            sections.append(
                AnalyticsCategorySection(
                    category="announcements",
                    title="Announcement Engagement",
                    available=False,
                    scope="unavailable",
                    unavailable_reason="Requires comms.announcement.view permission.",
                )
            )
        else:
            ann_q = select(func.count(CommsAnnouncement.id)).where(
                CommsAnnouncement.tenant_id == tenant_id,
                CommsAnnouncement.status == "published",
            )
            ack_q = (
                select(
                    func.count(CommsAnnouncementRead.id),
                    func.coalesce(
                        func.sum(
                            case((CommsAnnouncementRead.acknowledged_at.is_not(None), 1), else_=0)
                        ),
                        0,
                    ),
                )
                .join(
                    CommsAnnouncement,
                    and_(
                        CommsAnnouncement.tenant_id == CommsAnnouncementRead.tenant_id,
                        CommsAnnouncement.id == CommsAnnouncementRead.announcement_id,
                    ),
                )
                .where(CommsAnnouncementRead.tenant_id == tenant_id)
            )
            if ann_depts:
                # Exclude institution-wide notices so department metrics never report
                # institution-wide reads or notices under a 'department' scope label.
                dept_ann_filter = or_(
                    CommsAnnouncement.department_id.in_(ann_depts),
                    and_(
                        CommsAnnouncement.audience_scope == "program",
                        exists(
                            select(1)
                            .select_from(Program)
                            .where(
                                Program.tenant_id == CommsAnnouncement.tenant_id,
                                Program.id == CommsAnnouncement.program_id,
                                Program.department_id.in_(ann_depts),
                            )
                        ),
                    ),
                )
                ann_q = ann_q.where(dept_ann_filter)
                ack_q = ack_q.where(dept_ann_filter)
            ack_row = (await db.execute(ack_q)).one()
            sections.append(
                AnalyticsCategorySection(
                    category="announcements",
                    title="Announcement Engagement",
                    available=True,
                    scope="department" if ann_depts else "institution",
                    metrics={
                        "published_count": int((await db.execute(ann_q)).scalar_one()),
                        "total_reads": int(ack_row[0] or 0),
                        "total_acknowledgements": int(ack_row[1] or 0),
                    },
                )
            )

        # 12. Workflow Backlog & Turnaround (strictly protected by workflow.report.view)
        wf_ok, wf_depts = self._authorized_depts_for_domain_perm(
            identity, "workflow.report.view", dept_ids
        )
        if not wf_ok:
            sections.append(
                AnalyticsCategorySection(
                    category="workflows",
                    title="Workflow Backlog & Turnaround",
                    available=False,
                    scope="unavailable",
                    unavailable_reason="Requires workflow.report.view permission.",
                )
            )
        else:
            wf_pending_q = (
                select(func.count(WorkflowTask.id))
                .join(
                    WorkflowInstance,
                    and_(
                        WorkflowInstance.tenant_id == WorkflowTask.tenant_id,
                        WorkflowInstance.id == WorkflowTask.instance_id,
                    ),
                )
                .where(
                    WorkflowTask.tenant_id == tenant_id,
                    WorkflowTask.status.in_(["pending", "escalated"]),
                )
            )
            wf_esc_q = (
                select(func.count(WorkflowTask.id))
                .join(
                    WorkflowInstance,
                    and_(
                        WorkflowInstance.tenant_id == WorkflowTask.tenant_id,
                        WorkflowInstance.id == WorkflowTask.instance_id,
                    ),
                )
                .where(
                    WorkflowTask.tenant_id == tenant_id,
                    WorkflowTask.status == "escalated",
                )
            )
            wf_turn_q = select(
                func.avg(
                    func.extract(
                        "epoch",
                        WorkflowInstance.completed_at - WorkflowInstance.created_at,
                    )
                    / 3600.0
                )
            ).where(
                WorkflowInstance.tenant_id == tenant_id,
                WorkflowInstance.completed_at.is_not(None),
                WorkflowInstance.created_at >= since_dt,
            )
            if wf_depts:
                wf_pending_q = wf_pending_q.where(WorkflowInstance.department_id.in_(wf_depts))
                wf_esc_q = wf_esc_q.where(WorkflowInstance.department_id.in_(wf_depts))
                wf_turn_q = wf_turn_q.where(WorkflowInstance.department_id.in_(wf_depts))
            avg_hrs = (await db.execute(wf_turn_q)).scalar_one()
            sections.append(
                AnalyticsCategorySection(
                    category="workflows",
                    title="Workflow Backlog & Turnaround",
                    available=True,
                    scope="department" if wf_depts else "institution",
                    metrics={
                        "pending_tasks": int((await db.execute(wf_pending_q)).scalar_one()),
                        "escalated_tasks": int((await db.execute(wf_esc_q)).scalar_one()),
                        "avg_turnaround_hours": round(float(avg_hrs), 2)
                        if avg_hrs is not None
                        else None,
                    },
                )
            )

        return sections
