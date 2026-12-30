"""Role-authorized, SQL-pushed operational analytics across all 12 CampusOS modules."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.security import UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.academics.models import Program
from app.modules.access.dependencies import record_authz_denial
from app.modules.admissions.models import AdmissionCycle, Application
from app.modules.attendance.models import AttendanceRecord, AttendanceSession
from app.modules.comms_workflows.helpers import has_cwf_permission, resolve_cwf_scope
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
from app.modules.finance.models import FeeInvoice, FeePayment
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
        formula="COUNT(placement_outcomes) WHERE verification_status = 'verified_placed'",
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

    def _has_domain_report_perm(
        self, identity: UserIdentity, perm: str, dept_ids: tuple[UUID, ...]
    ) -> bool:
        if has_cwf_permission(identity, perm, None, allow_institution=True):
            return True
        if dept_ids:
            return any(
                has_cwf_permission(identity, perm, did, allow_institution=False) for did in dept_ids
            )
        return False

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
        has_dept, dept_inst, dept_ids = resolve_cwf_scope(identity, "analytics.department.view")
        has_self = "analytics.self.view" in identity.permissions

        if has_inst and inst_wide:
            scope_mode = "institution"
            filter_depts: tuple[UUID, ...] = (
                (requested_department_id,) if requested_department_id else ()
            )
        elif has_dept and (dept_inst or dept_ids):
            if dept_inst:
                scope_mode = "department" if requested_department_id else "institution"
                filter_depts = (requested_department_id,) if requested_department_id else ()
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
        sections: list[AnalyticsCategorySection] = []
        eff_scope = "department" if dept_ids else "institution"

        # 1. Admissions Pipeline
        if not (
            self._has_domain_report_perm(identity, "admissions.application.view", dept_ids)
            or self._has_domain_report_perm(identity, "admissions.cycle.view", dept_ids)
        ):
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
            if dept_ids:
                adm_q = adm_q.where(Program.department_id.in_(dept_ids))
            adm_row = (await db.execute(adm_q)).one()
            open_cycles = int(
                (
                    await db.execute(
                        select(func.count(AdmissionCycle.id)).where(
                            AdmissionCycle.tenant_id == tenant_id,
                            AdmissionCycle.status == "open",
                        )
                    )
                ).scalar_one()
            )
            sections.append(
                AnalyticsCategorySection(
                    category="admissions",
                    title="Admissions Pipeline",
                    available=True,
                    scope=eff_scope,  # type: ignore[arg-type]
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
        if not self._has_domain_report_perm(identity, "sis.student.view", dept_ids):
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
            if dept_ids:
                sis_q = sis_q.where(StudentAcademicAssociation.department_id.in_(dept_ids))
            sis_row = (await db.execute(sis_q)).one()
            sections.append(
                AnalyticsCategorySection(
                    category="sis",
                    title="Student Enrollment & Progression",
                    available=True,
                    scope=eff_scope,  # type: ignore[arg-type]
                    metrics={
                        "enrolled_students": int(sis_row[0] or 0),
                        "active_students": int(sis_row[1] or 0),
                        "graduated_students": int(sis_row[2] or 0),
                    },
                )
            )

        # 3. Attendance Summaries
        if not self._has_domain_report_perm(identity, "attendance.report.view", dept_ids):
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
            if dept_ids:
                att_q = att_q.where(AttendanceSession.department_id.in_(dept_ids))
                sess_q = sess_q.where(AttendanceSession.department_id.in_(dept_ids))
            att_row = (await db.execute(att_q)).one()
            sess_cnt = int((await db.execute(sess_q)).scalar_one())
            total_rec = int(att_row[0] or 0)
            present_rec = int(att_row[1] or 0)
            sections.append(
                AnalyticsCategorySection(
                    category="attendance",
                    title="Attendance Summaries",
                    available=True,
                    scope=eff_scope,  # type: ignore[arg-type]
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
        if not self._has_domain_report_perm(identity, "exams.reports.view", dept_ids):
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
            if dept_ids:
                exam_q = exam_q.where(Examination.department_id.in_(dept_ids))
            ex_row = (await db.execute(exam_q)).one()
            pub_res = int(ex_row[0] or 0)
            pass_res = int(ex_row[1] or 0)
            sections.append(
                AnalyticsCategorySection(
                    category="examinations",
                    title="Examination & Results",
                    available=True,
                    scope=eff_scope,  # type: ignore[arg-type]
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
        if self._has_domain_report_perm(identity, "finance.report.view", dept_ids):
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
            pay_q = select(
                func.count(FeePayment.id),
                func.coalesce(func.sum(FeePayment.amount), 0),
            ).where(
                FeePayment.tenant_id == tenant_id,
                FeePayment.status == "verified",
                FeePayment.created_at >= since_dt,
            )
            if dept_ids:
                inv_q = inv_q.where(Program.department_id.in_(dept_ids))
            inv_row = (await db.execute(inv_q)).one()
            pay_row = (await db.execute(pay_q)).one()
            sections.append(
                AnalyticsCategorySection(
                    category="finance",
                    title="Fee Collection & Balances",
                    available=True,
                    scope=eff_scope,  # type: ignore[arg-type]
                    metrics={
                        "active_invoices": int(inv_row[0] or 0),
                        "billed_total": float(inv_row[1] or 0),
                        "outstanding_total": float(inv_row[2] or 0),
                        "verified_payments": int(pay_row[0] or 0),
                        "collected_total": float(pay_row[1] or 0) if not dept_ids else None,
                    },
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
        if self._has_domain_report_perm(identity, "hr.report.view", dept_ids):
            emp_q = select(func.count(Employee.id)).where(
                Employee.tenant_id == tenant_id,
                Employee.employment_status == "active",
            )
            fac_q = select(func.count(FacultyProfile.id)).where(
                FacultyProfile.tenant_id == tenant_id,
                FacultyProfile.is_eligible_for_teaching.is_(True),
            )
            if dept_ids:
                emp_q = emp_q.where(Employee.department_id.in_(dept_ids))
                fac_q = fac_q.where(FacultyProfile.department_id.in_(dept_ids))
            sections.append(
                AnalyticsCategorySection(
                    category="hr",
                    title="Faculty & HR Summaries",
                    available=True,
                    scope=eff_scope,  # type: ignore[arg-type]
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
        if not self._has_domain_report_perm(identity, "facilities.report.view", dept_ids):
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
            if dept_ids:
                room_q = room_q.where(FacilityRoom.department_id.in_(dept_ids))
                mnt_q = mnt_q.where(FacilityRoom.department_id.in_(dept_ids))
            r_row = (await db.execute(room_q)).one()
            m_row = (await db.execute(mnt_q)).one()
            sections.append(
                AnalyticsCategorySection(
                    category="facilities",
                    title="Facility Maintenance & Rooms",
                    available=True,
                    scope=eff_scope,  # type: ignore[arg-type]
                    metrics={
                        "total_rooms": int(r_row[0] or 0),
                        "operational_rooms": int(r_row[1] or 0),
                        "active_maintenance_requests": int(m_row[0] or 0),
                        "open_blocking_maintenance": int(m_row[1] or 0),
                    },
                )
            )

        # 8. Placement Outcomes
        if not self._has_domain_report_perm(identity, "placement.report.view", dept_ids):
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
                PlacementOutcome.verification_status == "verified_placed",
            )
            if dept_ids:
                opp_q = opp_q.where(
                    or_(
                        PlacementOpportunity.department_id.is_(None),
                        PlacementOpportunity.department_id.in_(dept_ids),
                    )
                )
                papp_q = papp_q.where(PlacementApplication.department_id.in_(dept_ids))
                pout_q = pout_q.where(PlacementOutcome.department_id.in_(dept_ids))
            sections.append(
                AnalyticsCategorySection(
                    category="placement",
                    title="Placement Outcomes",
                    available=True,
                    scope=eff_scope,  # type: ignore[arg-type]
                    metrics={
                        "open_opportunities": int((await db.execute(opp_q)).scalar_one()),
                        "applications_in_window": int((await db.execute(papp_q)).scalar_one()),
                        "verified_outcomes": int((await db.execute(pout_q)).scalar_one()),
                    },
                )
            )

        # 9. Student Services
        if not self._has_domain_report_perm(identity, "student_service.report.view", dept_ids):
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
            if dept_ids:
                ss_q = ss_q.where(StudentServiceRequest.department_id.in_(dept_ids))
            ss_row = (await db.execute(ss_q)).one()
            sections.append(
                AnalyticsCategorySection(
                    category="student_services",
                    title="Student Service Requests",
                    available=True,
                    scope=eff_scope,  # type: ignore[arg-type]
                    metrics={
                        "requests_in_window": int(ss_row[0] or 0),
                        "open_requests": int(ss_row[1] or 0),
                        "resolved_requests": int(ss_row[2] or 0),
                    },
                )
            )

        # 10. Research & Institutional Development
        if not self._has_domain_report_perm(identity, "research.report.view", dept_ids):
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
            if dept_ids:
                rp_q = rp_q.where(ResearchProject.department_id.in_(dept_ids))
                ra_q = ra_q.where(ResearchFundingAward.department_id.in_(dept_ids))
                rpub_q = rpub_q.where(ResearchPublication.department_id.in_(dept_ids))
            rp_row = (await db.execute(rp_q)).one()
            sections.append(
                AnalyticsCategorySection(
                    category="research",
                    title="Research Projects & Funding",
                    available=True,
                    scope=eff_scope,  # type: ignore[arg-type]
                    metrics={
                        "total_projects": int(rp_row[0] or 0),
                        "active_projects": int(rp_row[1] or 0),
                        "active_awarded_funding": float((await db.execute(ra_q)).scalar_one() or 0),
                        "verified_publications": int((await db.execute(rpub_q)).scalar_one()),
                    },
                )
            )

        # 11. Announcement Engagement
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
        if dept_ids:
            ann_q = ann_q.where(
                or_(
                    CommsAnnouncement.audience_scope == "institution",
                    CommsAnnouncement.department_id.in_(dept_ids),
                )
            )
            ack_q = ack_q.where(
                or_(
                    CommsAnnouncement.audience_scope == "institution",
                    CommsAnnouncement.department_id.in_(dept_ids),
                )
            )
        ack_row = (await db.execute(ack_q)).one()
        sections.append(
            AnalyticsCategorySection(
                category="announcements",
                title="Announcement Engagement",
                available=True,
                scope=eff_scope,  # type: ignore[arg-type]
                metrics={
                    "published_count": int((await db.execute(ann_q)).scalar_one()),
                    "total_reads": int(ack_row[0] or 0),
                    "total_acknowledgements": int(ack_row[1] or 0),
                },
            )
        )

        # 12. Workflow Backlog & Turnaround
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
        if dept_ids:
            wf_pending_q = wf_pending_q.where(WorkflowInstance.department_id.in_(dept_ids))
            wf_esc_q = wf_esc_q.where(WorkflowInstance.department_id.in_(dept_ids))
            wf_turn_q = wf_turn_q.where(WorkflowInstance.department_id.in_(dept_ids))
        avg_hrs = (await db.execute(wf_turn_q)).scalar_one()
        sections.append(
            AnalyticsCategorySection(
                category="workflows",
                title="Workflow Backlog & Turnaround",
                available=True,
                scope=eff_scope,  # type: ignore[arg-type]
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
