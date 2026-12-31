"""API router for Communication, Workflows & Analytics (`/api/v1/comms-workflows`)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import select

from app.database.session import DatabaseManager
from app.modules.academics.models import AcademicTerm, AcademicYear, Program
from app.modules.access.dependencies import (
    AuthorizedTenantContext,
    require_any_institutional_permission,
    require_institutional_permission,
)
from app.modules.access.models import Department
from app.modules.comms_workflows.analytics_service import AnalyticsService
from app.modules.comms_workflows.communication_service import CommunicationService
from app.modules.comms_workflows.helpers import resolve_cwf_scope
from app.modules.comms_workflows.schemas import (
    ALLOWED_ROLES_FOR_TARGETING,
    AnalyticsDashboardResponse,
    AnnouncementAcknowledgeRequest,
    AnnouncementArchiveRequest,
    AnnouncementCategory,
    AnnouncementCreateRequest,
    AnnouncementDecisionRequest,
    AnnouncementItem,
    AnnouncementListResponse,
    AnnouncementPublishRequest,
    AnnouncementStatus,
    AnnouncementSubmitRequest,
    AnnouncementUpdateRequest,
    CommsWorkflowAuditListResponse,
    CwfContextOptionsResponse,
    CwfDepartmentOption,
    NotificationCategory,
    NotificationDispatchRequest,
    NotificationDispatchResponse,
    NotificationItem,
    NotificationListResponse,
    NotificationPreferenceResponse,
    NotificationPreferenceUpdateRequest,
    NotificationStatus,
    WorkflowDefinitionCreateRequest,
    WorkflowDefinitionItem,
    WorkflowDefinitionListResponse,
    WorkflowDefinitionStatus,
    WorkflowDomain,
    WorkflowDomainReconcileRequest,
    WorkflowInstanceCancelRequest,
    WorkflowInstanceItem,
    WorkflowInstanceListResponse,
    WorkflowInstanceResubmitRequest,
    WorkflowInstanceStartRequest,
    WorkflowInstanceStatus,
    WorkflowTaskActionRequest,
    WorkflowTaskEscalateRequest,
    WorkflowTaskListResponse,
    WorkflowTaskStatus,
)
from app.modules.comms_workflows.workflow_service import WorkflowService

router = APIRouter(prefix="/comms-workflows", tags=["comms-workflows"])


def _comm_svc(request: Request) -> CommunicationService:
    db_manager: DatabaseManager = request.app.state.db_manager
    return CommunicationService(db_manager)


def _wf_svc(request: Request) -> WorkflowService:
    db_manager: DatabaseManager = request.app.state.db_manager
    return WorkflowService(db_manager)


def _analytics_svc(request: Request) -> AnalyticsService:
    db_manager: DatabaseManager = request.app.state.db_manager
    return AnalyticsService(db_manager)


_DEP_ANY_ENTRY = Depends(
    require_any_institutional_permission(
        "comms.announcement.view",
        "comms.notification.self",
        "workflow.definition.view",
        "workflow.task.view",
        "workflow.report.view",
        "analytics.self.view",
        "analytics.department.view",
        "analytics.institution.view",
        allow_subscope=True,
    )
)
_DEP_ANN_VIEW = Depends(
    require_institutional_permission("comms.announcement.view", allow_subscope=True)
)
_DEP_ANN_MANAGE = Depends(
    require_institutional_permission(
        "comms.announcement.manage", require_csrf=True, allow_subscope=True
    )
)
_DEP_ANN_PUBLISH = Depends(
    require_institutional_permission(
        "comms.announcement.publish", require_csrf=True, allow_subscope=True
    )
)
_DEP_ANN_ACK = Depends(
    require_institutional_permission(
        "comms.announcement.view", require_csrf=True, allow_subscope=True
    )
)
_DEP_NOTIF_SELF = Depends(
    require_institutional_permission("comms.notification.self", allow_subscope=True)
)
_DEP_NOTIF_SELF_MUT = Depends(
    require_institutional_permission(
        "comms.notification.self", require_csrf=True, allow_subscope=True
    )
)
_DEP_NOTIF_SEND = Depends(
    require_institutional_permission("comms.notification.send", require_csrf=True)
)
_DEP_WF_DEF_VIEW = Depends(
    require_institutional_permission("workflow.definition.view", allow_subscope=True)
)
_DEP_WF_DEF_MANAGE = Depends(
    require_institutional_permission("workflow.definition.manage", require_csrf=True)
)
_DEP_WF_TASK_VIEW = Depends(
    require_institutional_permission("workflow.task.view", allow_subscope=True)
)
_DEP_WF_TASK_ACT = Depends(
    require_institutional_permission("workflow.task.act", require_csrf=True, allow_subscope=True)
)
_DEP_WF_START = Depends(
    require_any_institutional_permission(
        "workflow.task.view",
        "workflow.task.act",
        "workflow.definition.manage",
        require_csrf=True,
        allow_subscope=True,
    )
)
_DEP_WF_ESCALATE = Depends(
    require_any_institutional_permission(
        "workflow.report.view",
        "workflow.definition.manage",
        require_csrf=True,
        allow_subscope=True,
    )
)
_DEP_WF_INST_VIEW = Depends(
    require_any_institutional_permission(
        "workflow.task.view",
        "workflow.report.view",
        "workflow.definition.view",
        allow_subscope=True,
    )
)
_DEP_AUDIT_VIEW = Depends(
    require_any_institutional_permission(
        "workflow.report.view",
        "audit.view",
        allow_subscope=True,
    )
)
_DEP_ANALYTICS_VIEW = Depends(
    require_any_institutional_permission(
        "analytics.institution.view",
        "analytics.department.view",
        "analytics.self.view",
        allow_subscope=True,
    )
)


@router.get("/context-options", response_model=CwfContextOptionsResponse)
async def get_cwf_context_options(
    request: Request,
    ctx: AuthorizedTenantContext = _DEP_ANY_ENTRY,
) -> CwfContextOptionsResponse:
    db_manager: DatabaseManager = request.app.state.db_manager
    _, inst_wide, dept_ids = resolve_cwf_scope(ctx.identity, "comms.announcement.manage")
    if not inst_wide and not dept_ids:
        _, inst_wide, dept_ids = resolve_cwf_scope(ctx.identity, "analytics.department.view")
    if not inst_wide and not dept_ids:
        _, inst_wide, _ = resolve_cwf_scope(ctx.identity, "analytics.institution.view")

    async with db_manager.tenant_session(ctx.tenant_ctx) as db:
        dept_q = select(Department).where(
            Department.tenant_id == ctx.tenant_ctx.tenant_id,
            Department.status == "active",
        )
        if not inst_wide and dept_ids:
            dept_q = dept_q.where(Department.id.in_(dept_ids))
        depts = (await db.execute(dept_q.order_by(Department.code))).scalars().all()

        prog_q = select(Program).where(Program.tenant_id == ctx.tenant_ctx.tenant_id)
        if not inst_wide and dept_ids:
            prog_q = prog_q.where(Program.department_id.in_(dept_ids))
        progs = (await db.execute(prog_q.order_by(Program.code))).scalars().all()

        years = (
            (
                await db.execute(
                    select(AcademicYear)
                    .where(AcademicYear.tenant_id == ctx.tenant_ctx.tenant_id)
                    .order_by(AcademicYear.start_date.desc())
                )
            )
            .scalars()
            .all()
        )
        terms = (
            (
                await db.execute(
                    select(AcademicTerm)
                    .where(AcademicTerm.tenant_id == ctx.tenant_ctx.tenant_id)
                    .order_by(AcademicTerm.start_date.desc())
                )
            )
            .scalars()
            .all()
        )

    return CwfContextOptionsResponse(
        departments=[CwfDepartmentOption(id=d.id, code=d.code, name=d.name) for d in depts],
        programs=[
            {"id": str(p.id), "code": p.code, "name": p.name, "department_id": str(p.department_id)}
            for p in progs
        ],
        academic_years=[{"id": str(y.id), "code": y.code, "name": y.name} for y in years],
        academic_terms=[{"id": str(t.id), "code": t.code, "name": t.name} for t in terms],
        roles=sorted(ALLOWED_ROLES_FOR_TARGETING),
    )


# --- Announcements ---


@router.get("/announcements", response_model=AnnouncementListResponse)
async def list_announcements(
    ctx: AuthorizedTenantContext = _DEP_ANN_VIEW,
    svc: CommunicationService = Depends(_comm_svc),  # noqa: B008
    status_filter: Annotated[AnnouncementStatus | None, Query(alias="status")] = None,
    category: Annotated[AnnouncementCategory | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AnnouncementListResponse:
    return await svc.list_announcements(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        status_filter=status_filter,
        category=category,
        limit=limit,
        offset=offset,
    )


@router.get("/announcements/{announcement_id}", response_model=AnnouncementItem)
async def get_announcement_detail(
    announcement_id: UUID,
    ctx: AuthorizedTenantContext = _DEP_ANN_VIEW,
    svc: CommunicationService = Depends(_comm_svc),  # noqa: B008
) -> AnnouncementItem:
    return await svc.get_announcement_detail(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        announcement_id=announcement_id,
    )


@router.post("/announcements", response_model=AnnouncementItem, status_code=status.HTTP_201_CREATED)
async def create_announcement(
    payload: AnnouncementCreateRequest,
    ctx: AuthorizedTenantContext = _DEP_ANN_MANAGE,
    svc: CommunicationService = Depends(_comm_svc),  # noqa: B008
) -> AnnouncementItem:
    return await svc.create_announcement(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        payload=payload,
    )


@router.patch("/announcements/{announcement_id}", response_model=AnnouncementItem)
async def update_announcement(
    announcement_id: UUID,
    payload: AnnouncementUpdateRequest,
    ctx: AuthorizedTenantContext = _DEP_ANN_MANAGE,
    svc: CommunicationService = Depends(_comm_svc),  # noqa: B008
) -> AnnouncementItem:
    return await svc.update_announcement(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        announcement_id=announcement_id,
        payload=payload,
    )


@router.post("/announcements/{announcement_id}/submit", response_model=AnnouncementItem)
async def submit_announcement(
    announcement_id: UUID,
    payload: AnnouncementSubmitRequest,
    ctx: AuthorizedTenantContext = _DEP_ANN_MANAGE,
    svc: CommunicationService = Depends(_comm_svc),  # noqa: B008
) -> AnnouncementItem:
    return await svc.submit_for_approval(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        announcement_id=announcement_id,
        comment=payload.comment,
    )


@router.post("/announcements/{announcement_id}/decide", response_model=AnnouncementItem)
async def decide_announcement(
    announcement_id: UUID,
    payload: AnnouncementDecisionRequest,
    ctx: AuthorizedTenantContext = _DEP_ANN_PUBLISH,
    svc: CommunicationService = Depends(_comm_svc),  # noqa: B008
) -> AnnouncementItem:
    return await svc.decide_announcement(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        announcement_id=announcement_id,
        payload=payload,
    )


@router.post("/announcements/{announcement_id}/publish", response_model=AnnouncementItem)
async def publish_announcement(
    announcement_id: UUID,
    payload: AnnouncementPublishRequest,
    ctx: AuthorizedTenantContext = _DEP_ANN_PUBLISH,
    svc: CommunicationService = Depends(_comm_svc),  # noqa: B008
) -> AnnouncementItem:
    return await svc.publish_announcement(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        announcement_id=announcement_id,
        payload=payload,
    )


@router.post("/announcements/{announcement_id}/archive", response_model=AnnouncementItem)
async def archive_announcement(
    announcement_id: UUID,
    payload: AnnouncementArchiveRequest,
    ctx: AuthorizedTenantContext = _DEP_ANN_PUBLISH,
    svc: CommunicationService = Depends(_comm_svc),  # noqa: B008
) -> AnnouncementItem:
    return await svc.archive_announcement(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        announcement_id=announcement_id,
        reason=payload.reason,
    )


@router.post("/announcements/{announcement_id}/acknowledge", response_model=AnnouncementItem)
async def acknowledge_announcement(
    announcement_id: UUID,
    payload: AnnouncementAcknowledgeRequest,
    mark_ack: Annotated[bool, Query()] = True,
    ctx: AuthorizedTenantContext = _DEP_ANN_ACK,
    svc: CommunicationService = Depends(_comm_svc),  # noqa: B008
) -> AnnouncementItem:
    return await svc.acknowledge_announcement(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        announcement_id=announcement_id,
        payload=payload,
        mark_ack=mark_ack,
    )


# --- Notifications & Preferences ---


@router.get("/notifications", response_model=NotificationListResponse)
async def list_notifications(
    ctx: AuthorizedTenantContext = _DEP_NOTIF_SELF,
    svc: CommunicationService = Depends(_comm_svc),  # noqa: B008
    status_filter: Annotated[NotificationStatus | None, Query(alias="status")] = None,
    category: Annotated[NotificationCategory | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> NotificationListResponse:
    return await svc.list_notifications(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        status_filter=status_filter,
        category=category,
        limit=limit,
        offset=offset,
    )


@router.post("/notifications/{notification_id}/read", response_model=NotificationItem)
async def mark_notification_read(
    notification_id: UUID,
    ctx: AuthorizedTenantContext = _DEP_NOTIF_SELF_MUT,
    svc: CommunicationService = Depends(_comm_svc),  # noqa: B008
) -> NotificationItem:
    return await svc.mark_notification_read(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        notification_id=notification_id,
    )


@router.post("/notifications/read-all")
async def mark_all_notifications_read(
    ctx: AuthorizedTenantContext = _DEP_NOTIF_SELF_MUT,
    svc: CommunicationService = Depends(_comm_svc),  # noqa: B008
) -> dict[str, int]:
    updated = await svc.mark_all_notifications_read(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
    )
    return {"updated_count": updated}


@router.get("/notifications/preferences", response_model=NotificationPreferenceResponse)
async def get_notification_preferences(
    ctx: AuthorizedTenantContext = _DEP_NOTIF_SELF,
    svc: CommunicationService = Depends(_comm_svc),  # noqa: B008
) -> NotificationPreferenceResponse:
    return await svc.get_preferences(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
    )


@router.put("/notifications/preferences", response_model=NotificationPreferenceResponse)
async def update_notification_preferences(
    payload: NotificationPreferenceUpdateRequest,
    ctx: AuthorizedTenantContext = _DEP_NOTIF_SELF_MUT,
    svc: CommunicationService = Depends(_comm_svc),  # noqa: B008
) -> NotificationPreferenceResponse:
    return await svc.update_preferences(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        payload=payload,
    )


@router.post("/notifications/dispatch", response_model=NotificationDispatchResponse)
async def dispatch_notifications(
    payload: NotificationDispatchRequest,
    ctx: AuthorizedTenantContext = _DEP_NOTIF_SEND,
    svc: CommunicationService = Depends(_comm_svc),  # noqa: B008
) -> NotificationDispatchResponse:
    return await svc.dispatch_notifications_api(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        payload=payload,
    )


# --- Workflows ---


@router.get("/workflows/definitions", response_model=WorkflowDefinitionListResponse)
async def list_workflow_definitions(
    ctx: AuthorizedTenantContext = _DEP_WF_DEF_VIEW,
    svc: WorkflowService = Depends(_wf_svc),  # noqa: B008
    target_domain: Annotated[WorkflowDomain | None, Query()] = None,
    status_filter: Annotated[WorkflowDefinitionStatus | None, Query(alias="status")] = None,
) -> WorkflowDefinitionListResponse:
    return await svc.list_definitions(
        tenant_context=ctx.tenant_ctx,
        target_domain=target_domain,
        status_filter=status_filter,
    )


@router.post(
    "/workflows/definitions",
    response_model=WorkflowDefinitionItem,
    status_code=status.HTTP_201_CREATED,
)
async def create_workflow_definition(
    payload: WorkflowDefinitionCreateRequest,
    ctx: AuthorizedTenantContext = _DEP_WF_DEF_MANAGE,
    svc: WorkflowService = Depends(_wf_svc),  # noqa: B008
) -> WorkflowDefinitionItem:
    return await svc.create_definition_version(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        payload=payload,
    )


@router.post(
    "/workflows/definitions/{definition_id}/activate",
    response_model=WorkflowDefinitionItem,
)
async def activate_workflow_definition(
    definition_id: UUID,
    ctx: AuthorizedTenantContext = _DEP_WF_DEF_MANAGE,
    svc: WorkflowService = Depends(_wf_svc),  # noqa: B008
) -> WorkflowDefinitionItem:
    return await svc.activate_definition(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        definition_id=definition_id,
    )


@router.post(
    "/workflows/definitions/{definition_id}/deprecate",
    response_model=WorkflowDefinitionItem,
)
async def deprecate_workflow_definition(
    definition_id: UUID,
    ctx: AuthorizedTenantContext = _DEP_WF_DEF_MANAGE,
    svc: WorkflowService = Depends(_wf_svc),  # noqa: B008
) -> WorkflowDefinitionItem:
    return await svc.deprecate_definition(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        definition_id=definition_id,
    )


@router.get("/workflows/instances", response_model=WorkflowInstanceListResponse)
async def list_workflow_instances(
    ctx: AuthorizedTenantContext = _DEP_WF_INST_VIEW,
    svc: WorkflowService = Depends(_wf_svc),  # noqa: B008
    status_filter: Annotated[WorkflowInstanceStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> WorkflowInstanceListResponse:
    return await svc.list_instances(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/workflows/instances",
    response_model=WorkflowInstanceItem,
    status_code=status.HTTP_201_CREATED,
)
async def start_workflow_instance(
    payload: WorkflowInstanceStartRequest,
    ctx: AuthorizedTenantContext = _DEP_WF_START,
    svc: WorkflowService = Depends(_wf_svc),  # noqa: B008
) -> WorkflowInstanceItem:
    return await svc.start_instance(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        payload=payload,
    )


@router.post(
    "/workflows/instances/{instance_id}/resubmit",
    response_model=WorkflowInstanceItem,
)
async def resubmit_workflow_instance(
    instance_id: UUID,
    payload: WorkflowInstanceResubmitRequest,
    ctx: AuthorizedTenantContext = _DEP_WF_START,
    svc: WorkflowService = Depends(_wf_svc),  # noqa: B008
) -> WorkflowInstanceItem:
    return await svc.resubmit_instance(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        instance_id=instance_id,
        payload=payload,
    )


@router.post(
    "/workflows/instances/{instance_id}/cancel",
    response_model=WorkflowInstanceItem,
)
async def cancel_workflow_instance(
    instance_id: UUID,
    payload: WorkflowInstanceCancelRequest,
    ctx: AuthorizedTenantContext = _DEP_WF_START,
    svc: WorkflowService = Depends(_wf_svc),  # noqa: B008
) -> WorkflowInstanceItem:
    return await svc.cancel_instance(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        instance_id=instance_id,
        payload=payload,
    )


@router.get("/workflows/tasks", response_model=WorkflowTaskListResponse)
async def list_workflow_tasks(
    ctx: AuthorizedTenantContext = _DEP_WF_TASK_VIEW,
    svc: WorkflowService = Depends(_wf_svc),  # noqa: B008
    status_filter: Annotated[WorkflowTaskStatus | None, Query(alias="status")] = None,
    my_actionable_only: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> WorkflowTaskListResponse:
    return await svc.list_tasks(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        status_filter=status_filter,
        my_actionable_only=my_actionable_only,
        limit=limit,
        offset=offset,
    )


@router.post("/workflows/tasks/{task_id}/act", response_model=WorkflowInstanceItem)
async def act_on_workflow_task(
    task_id: UUID,
    payload: WorkflowTaskActionRequest,
    ctx: AuthorizedTenantContext = _DEP_WF_TASK_ACT,
    svc: WorkflowService = Depends(_wf_svc),  # noqa: B008
) -> WorkflowInstanceItem:
    return await svc.act_on_task(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        task_id=task_id,
        payload=payload,
    )


@router.post("/workflows/tasks/{task_id}/escalate", response_model=WorkflowInstanceItem)
async def escalate_workflow_task(
    task_id: UUID,
    payload: WorkflowTaskEscalateRequest,
    ctx: AuthorizedTenantContext = _DEP_WF_ESCALATE,
    svc: WorkflowService = Depends(_wf_svc),  # noqa: B008
) -> WorkflowInstanceItem:
    return await svc.escalate_task(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        task_id=task_id,
        payload=payload,
    )


@router.post(
    "/workflows/instances/{instance_id}/reconcile-domain-action",
    response_model=WorkflowInstanceItem,
)
async def reconcile_workflow_domain_action(
    instance_id: UUID,
    payload: WorkflowDomainReconcileRequest,
    ctx: AuthorizedTenantContext = _DEP_WF_TASK_ACT,
    svc: WorkflowService = Depends(_wf_svc),  # noqa: B008
) -> WorkflowInstanceItem:
    return await svc.reconcile_domain_action(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        instance_id=instance_id,
        payload=payload,
    )


@router.get("/audit-events", response_model=CommsWorkflowAuditListResponse)
async def list_comms_workflow_audit_events(
    ctx: AuthorizedTenantContext = _DEP_AUDIT_VIEW,
    svc: WorkflowService = Depends(_wf_svc),  # noqa: B008
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> CommsWorkflowAuditListResponse:
    return await svc.list_audit_events(tenant_context=ctx.tenant_ctx, limit=limit)


# --- Analytics ---


@router.get("/analytics/dashboard", response_model=AnalyticsDashboardResponse)
async def get_analytics_dashboard(
    ctx: AuthorizedTenantContext = _DEP_ANALYTICS_VIEW,
    svc: AnalyticsService = Depends(_analytics_svc),  # noqa: B008
    department_id: Annotated[UUID | None, Query()] = None,
    window_days: Annotated[int, Query(ge=1, le=365)] = 90,
) -> AnalyticsDashboardResponse:
    return await svc.get_dashboard(
        tenant_context=ctx.tenant_ctx,
        identity=ctx.identity,
        requested_department_id=department_id,
        window_days=window_days,
    )
