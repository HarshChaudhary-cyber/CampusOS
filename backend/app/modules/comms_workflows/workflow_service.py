"""Workflow foundation & controlled domain integration adapter service."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.security import PermissionScope, UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.academics.models import Program
from app.modules.access.dependencies import record_authz_denial
from app.modules.access.evaluator import ResourceTarget, evaluate_institutional_authorization
from app.modules.admissions.models import Application as AdmissionApplication
from app.modules.admissions.schemas import ApplicationDecisionRequest
from app.modules.admissions.service import AdmissionsService
from app.modules.comms_workflows.helpers import (
    add_cwf_audit_event,
    allocate_cwf_code,
    dispatch_internal_notifications,
    has_cwf_permission,
    raise_cwf_conflict,
    resolve_cwf_scope,
    resolve_eligible_role_users,
    sanitize_domain_action_error,
    workflow_instance_audit_snapshot,
    workflow_task_audit_snapshot,
)
from app.modules.comms_workflows.models import (
    CommsAnnouncement,
    CommsWorkflowAuditEvent,
    WorkflowDefinition,
    WorkflowHistory,
    WorkflowInstance,
    WorkflowStep,
    WorkflowTask,
)
from app.modules.comms_workflows.schemas import (
    CommsWorkflowAuditEventItem,
    CommsWorkflowAuditListResponse,
    WorkflowDefinitionCreateRequest,
    WorkflowDefinitionItem,
    WorkflowDefinitionListResponse,
    WorkflowDomainReconcileRequest,
    WorkflowHistoryItem,
    WorkflowInstanceCancelRequest,
    WorkflowInstanceItem,
    WorkflowInstanceListResponse,
    WorkflowInstanceResubmitRequest,
    WorkflowInstanceStartRequest,
    WorkflowStepItem,
    WorkflowTaskActionRequest,
    WorkflowTaskEscalateRequest,
    WorkflowTaskItem,
    WorkflowTaskListResponse,
)
from app.modules.examinations.access_helpers import assert_exam_access
from app.modules.examinations.marks_results_service import ExaminationMarksResultsService
from app.modules.examinations.models import Examination, ExaminationResult
from app.modules.examinations.schemas import ResultApproveRequest
from app.modules.finance.access_helpers import (
    acquire_tenant_finance_policy_lock,
    get_tenant_finance_policy,
)
from app.modules.finance.models import FeePayment
from app.modules.finance.payments_service import FinancePaymentsService
from app.modules.finance.schemas import PaymentVerifyRequest
from app.modules.research.helpers import has_staff_research_permission
from app.modules.research.models import ResearchProposal
from app.modules.research.proposals_service import ResearchProposalsService
from app.modules.research.schemas import ProposalDecisionRequest

_EXTERNAL_DOMAIN_ENTITIES = frozenset(
    {"research_proposal", "admission_application", "fee_payment", "examination"}
)


class WorkflowService:
    """
    Service layer for institutional workflow governance, runtime task execution,
    and controlled adapters into existing CampusOS domain approval flows.
    """

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db_manager = db_manager

    async def _deny(
        self,
        *,
        identity: UserIdentity,
        tenant_id: UUID,
        action: str,
        resource_type: str,
        resource_id: str | None,
        reason: str,
    ) -> None:
        await record_authz_denial(
            self._db_manager,
            actor_user_id=identity.user_id,
            tenant_id=tenant_id,
            membership_id=identity.membership_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            reason=reason,
        )
        raise CampusOSError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="WORKFLOW_ACCESS_DENIED",
            title="Workflow Access Denied",
            detail=reason,
        )

    async def _build_definition_item(
        self, db: AsyncSession, def_obj: WorkflowDefinition
    ) -> WorkflowDefinitionItem:
        if sa_inspect(def_obj).expired_attributes:
            await db.refresh(def_obj)
        steps = (
            (
                await db.execute(
                    select(WorkflowStep)
                    .where(
                        WorkflowStep.tenant_id == def_obj.tenant_id,
                        WorkflowStep.definition_id == def_obj.id,
                    )
                    .order_by(WorkflowStep.step_order)
                )
            )
            .scalars()
            .all()
        )
        return WorkflowDefinitionItem(
            id=def_obj.id,
            tenant_id=def_obj.tenant_id,
            definition_key=def_obj.definition_key,
            version_number=def_obj.version_number,
            name=def_obj.name,
            description=def_obj.description,
            target_domain=def_obj.target_domain,  # type: ignore[arg-type]
            status=def_obj.status,  # type: ignore[arg-type]
            require_maker_checker=def_obj.require_maker_checker,
            sla_hours=def_obj.sla_hours,
            steps=[WorkflowStepItem.model_validate(s) for s in steps],
            created_at=def_obj.created_at,
            updated_at=def_obj.updated_at,
        )

    async def _build_instance_item(
        self, db: AsyncSession, inst: WorkflowInstance
    ) -> WorkflowInstanceItem:
        if sa_inspect(inst).expired_attributes:
            await db.refresh(inst)
        tasks = (
            (
                await db.execute(
                    select(WorkflowTask)
                    .where(
                        WorkflowTask.tenant_id == inst.tenant_id,
                        WorkflowTask.instance_id == inst.id,
                    )
                    .order_by(WorkflowTask.step_order, WorkflowTask.created_at)
                )
            )
            .scalars()
            .all()
        )
        hist = (
            (
                await db.execute(
                    select(WorkflowHistory)
                    .where(
                        WorkflowHistory.tenant_id == inst.tenant_id,
                        WorkflowHistory.instance_id == inst.id,
                    )
                    .order_by(WorkflowHistory.created_at)
                )
            )
            .scalars()
            .all()
        )
        return WorkflowInstanceItem(
            id=inst.id,
            tenant_id=inst.tenant_id,
            instance_code=inst.instance_code,
            definition_id=inst.definition_id,
            definition_version=inst.definition_version,
            target_domain=inst.target_domain,  # type: ignore[arg-type]
            entity_type=inst.entity_type,  # type: ignore[arg-type]
            entity_id=inst.entity_id,
            department_id=inst.department_id,
            title=inst.title,
            summary=inst.summary,
            status=inst.status,  # type: ignore[arg-type]
            current_step_order=inst.current_step_order,
            requester_user_id=inst.requester_user_id,
            completed_at=inst.completed_at,
            cancelled_reason=inst.cancelled_reason,
            status_reason=inst.status_reason,
            domain_action_status=inst.domain_action_status,  # type: ignore[arg-type]
            domain_action_type=inst.domain_action_type,
            domain_action_attempt_count=inst.domain_action_attempt_count,
            domain_action_last_error=inst.domain_action_last_error,
            domain_action_executed_at=inst.domain_action_executed_at,
            tasks=[
                WorkflowTaskItem(
                    id=t.id,
                    tenant_id=t.tenant_id,
                    instance_id=t.instance_id,
                    step_id=t.step_id,
                    step_order=t.step_order,
                    assignment_type=t.assignment_type,  # type: ignore[arg-type]
                    assigned_role_key=t.assigned_role_key,
                    assigned_department_id=t.assigned_department_id,
                    assigned_user_id=t.assigned_user_id,
                    required_domain_permission=t.required_domain_permission,
                    status=t.status,  # type: ignore[arg-type]
                    due_at=t.due_at,
                    escalated_at=t.escalated_at,
                    escalated_to_role_key=t.escalated_to_role_key,
                    escalation_reason=t.escalation_reason,
                    acted_by_user_id=t.acted_by_user_id,
                    acted_at=t.acted_at,
                    decision_comment=t.decision_comment,
                    decision_reason=t.decision_reason,
                    instance_code=inst.instance_code,
                    instance_title=inst.title,
                    target_domain=inst.target_domain,  # type: ignore[arg-type]
                    entity_type=inst.entity_type,  # type: ignore[arg-type]
                    entity_id=inst.entity_id,
                    department_id=inst.department_id,
                    requester_user_id=inst.requester_user_id,
                    created_at=t.created_at,
                )
                for t in tasks
            ],
            history=[WorkflowHistoryItem.model_validate(h) for h in hist],
            created_at=inst.created_at,
            updated_at=inst.updated_at,
        )

    async def list_definitions(
        self,
        *,
        tenant_context: TenantContext,
        target_domain: str | None = None,
        status_filter: str | None = None,
    ) -> WorkflowDefinitionListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            filters = [WorkflowDefinition.tenant_id == tenant_context.tenant_id]
            if target_domain:
                filters.append(WorkflowDefinition.target_domain == target_domain)
            if status_filter:
                filters.append(WorkflowDefinition.status == status_filter)
            rows = (
                (
                    await db.execute(
                        select(WorkflowDefinition)
                        .where(*filters)
                        .order_by(
                            WorkflowDefinition.definition_key,
                            WorkflowDefinition.version_number.desc(),
                        )
                    )
                )
                .scalars()
                .all()
            )
            items = [await self._build_definition_item(db, r) for r in rows]
            return WorkflowDefinitionListResponse(items=items, total=len(items))

    async def create_definition_version(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: WorkflowDefinitionCreateRequest,
    ) -> WorkflowDefinitionItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            max_ver = (
                await db.execute(
                    select(func.max(WorkflowDefinition.version_number)).where(
                        WorkflowDefinition.tenant_id == tenant_context.tenant_id,
                        WorkflowDefinition.definition_key == payload.definition_key,
                    )
                )
            ).scalar_one()
            next_ver = int(max_ver or 0) + 1
            def_obj = WorkflowDefinition(
                tenant_id=tenant_context.tenant_id,
                definition_key=payload.definition_key,
                version_number=next_ver,
                name=payload.name.strip(),
                description=payload.description,
                target_domain=payload.target_domain,
                status="draft",
                require_maker_checker=payload.require_maker_checker,
                sla_hours=payload.sla_hours,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(def_obj)
            try:
                await db.flush()
                for step in payload.steps:
                    db.add(
                        WorkflowStep(
                            tenant_id=tenant_context.tenant_id,
                            definition_id=def_obj.id,
                            step_order=step.step_order,
                            step_key=step.step_key,
                            name=step.name,
                            assignment_type=step.assignment_type,
                            assigned_role_key=step.assigned_role_key,
                            assigned_department_id=step.assigned_department_id,
                            assigned_user_id=step.assigned_user_id,
                            required_domain_permission=step.required_domain_permission,
                            min_approvals=step.min_approvals,
                            allow_return_for_correction=step.allow_return_for_correction,
                            escalation_hours=step.escalation_hours,
                            escalate_to_role_key=step.escalate_to_role_key,
                        )
                    )
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="workflow_definition",
                    entity_id=def_obj.id,
                    action="workflow_definition.created",
                    actor_user_id=identity.user_id,
                    new_snapshot={
                        "definition_key": def_obj.definition_key,
                        "version_number": next_ver,
                        "status": "draft",
                    },
                )
                await db.flush()
                return await self._build_definition_item(db, def_obj)
            except DBAPIError as exc:
                raise_cwf_conflict(exc, fallback_detail="Unable to create workflow definition.")

    async def activate_definition(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        definition_id: UUID,
    ) -> WorkflowDefinitionItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            def_obj = (
                await db.execute(
                    select(WorkflowDefinition)
                    .where(
                        WorkflowDefinition.tenant_id == tenant_context.tenant_id,
                        WorkflowDefinition.id == definition_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if def_obj is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="WF_DEF_NOT_FOUND",
                    title="Workflow definition not found",
                    detail="Workflow definition was not found.",
                )
            if def_obj.status != "draft":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="WF_DEF_NOT_DRAFT",
                    title="Workflow definition not draft",
                    detail=f"Cannot activate workflow definition in '{def_obj.status}' status.",
                )

            # Deprecate any prior active version for the same key atomically.
            prior_active = (
                (
                    await db.execute(
                        select(WorkflowDefinition)
                        .where(
                            WorkflowDefinition.tenant_id == tenant_context.tenant_id,
                            WorkflowDefinition.definition_key == def_obj.definition_key,
                            WorkflowDefinition.status == "active",
                        )
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            )
            for old_def in prior_active:
                old_def.status = "deprecated"
                old_def.updated_by_user_id = identity.user_id

            def_obj.status = "active"
            def_obj.updated_by_user_id = identity.user_id
            try:
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="workflow_definition",
                    entity_id=def_obj.id,
                    action="workflow_definition.activated",
                    actor_user_id=identity.user_id,
                    previous_snapshot={"status": "draft"},
                    new_snapshot={"status": "active"},
                )
                await db.flush()
                return await self._build_definition_item(db, def_obj)
            except DBAPIError as exc:
                raise_cwf_conflict(exc, fallback_detail="Unable to activate workflow definition.")

    async def deprecate_definition(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        definition_id: UUID,
    ) -> WorkflowDefinitionItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            def_obj = (
                await db.execute(
                    select(WorkflowDefinition)
                    .where(
                        WorkflowDefinition.tenant_id == tenant_context.tenant_id,
                        WorkflowDefinition.id == definition_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if def_obj is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="WF_DEF_NOT_FOUND",
                    title="Workflow definition not found",
                    detail="Workflow definition was not found.",
                )
            if def_obj.status == "deprecated":
                return await self._build_definition_item(db, def_obj)
            prev = def_obj.status
            def_obj.status = "deprecated"
            def_obj.updated_by_user_id = identity.user_id
            try:
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="workflow_definition",
                    entity_id=def_obj.id,
                    action="workflow_definition.deprecated",
                    actor_user_id=identity.user_id,
                    previous_snapshot={"status": prev},
                    new_snapshot={"status": "deprecated"},
                )
                await db.flush()
                return await self._build_definition_item(db, def_obj)
            except DBAPIError as exc:
                raise_cwf_conflict(exc, fallback_detail="Unable to deprecate workflow definition.")

    async def _verify_domain_entity_for_start(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        entity_type: str,
        entity_id: UUID,
    ) -> UUID | None:
        """Verify linked domain entity exists in tenant & return its department_id if any."""
        if entity_type == "institutional_request":
            return None
        if entity_type == "comms_announcement":
            row = (
                await db.execute(
                    select(CommsAnnouncement.id, CommsAnnouncement.department_id).where(
                        CommsAnnouncement.tenant_id == tenant_id,
                        CommsAnnouncement.id == entity_id,
                    )
                )
            ).one_or_none()
            if row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="WF_TARGET_ENTITY_NOT_FOUND",
                    title="Target announcement not found",
                    detail="Referenced announcement does not exist in this institution.",
                )
            return row[1]
        if entity_type == "research_proposal":
            row = (
                await db.execute(
                    select(ResearchProposal.id, ResearchProposal.department_id).where(
                        ResearchProposal.tenant_id == tenant_id,
                        ResearchProposal.id == entity_id,
                    )
                )
            ).one_or_none()
            if row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="WF_TARGET_ENTITY_NOT_FOUND",
                    title="Target research proposal not found",
                    detail="Referenced research proposal does not exist in this institution.",
                )
            return row[1]
        if entity_type == "admission_application":
            row = (
                await db.execute(
                    select(AdmissionApplication.id, Program.department_id)
                    .join(
                        Program,
                        and_(
                            Program.tenant_id == AdmissionApplication.tenant_id,
                            Program.id == AdmissionApplication.program_id,
                        ),
                    )
                    .where(
                        AdmissionApplication.tenant_id == tenant_id,
                        AdmissionApplication.id == entity_id,
                    )
                )
            ).one_or_none()
            if row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="WF_TARGET_ENTITY_NOT_FOUND",
                    title="Target admission application not found",
                    detail="Referenced admission application does not exist in this institution.",
                )
            return row[1]
        if entity_type == "fee_payment":
            row = (
                await db.execute(
                    select(FeePayment.id).where(
                        FeePayment.tenant_id == tenant_id,
                        FeePayment.id == entity_id,
                    )
                )
            ).one_or_none()
            if row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="WF_TARGET_ENTITY_NOT_FOUND",
                    title="Target fee payment not found",
                    detail="Referenced fee payment does not exist in this institution.",
                )
            return None
        if entity_type == "examination":
            # Accepts examination_id (Examination) for result approval workflow tracking.
            from app.modules.examinations.models import Examination

            row = (
                await db.execute(
                    select(Examination.id).where(
                        Examination.tenant_id == tenant_id,
                        Examination.id == entity_id,
                    )
                )
            ).one_or_none()
            if row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="WF_TARGET_ENTITY_NOT_FOUND",
                    title="Target examination not found",
                    detail="Referenced examination does not exist in this institution.",
                )
            return None
        return None

    async def start_instance(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: WorkflowInstanceStartRequest,
    ) -> WorkflowInstanceItem:
        if identity.membership_id is None:
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="MEMBERSHIP_REQUIRED",
                title="Membership required",
                detail="Active institutional membership is required.",
            )

        async with self._db_manager.tenant_session(tenant_context) as db:
            if payload.definition_id is not None:
                def_obj = (
                    await db.execute(
                        select(WorkflowDefinition).where(
                            WorkflowDefinition.tenant_id == tenant_context.tenant_id,
                            WorkflowDefinition.id == payload.definition_id,
                        )
                    )
                ).scalar_one_or_none()
            elif payload.definition_key:
                def_obj = (
                    await db.execute(
                        select(WorkflowDefinition).where(
                            WorkflowDefinition.tenant_id == tenant_context.tenant_id,
                            WorkflowDefinition.definition_key == payload.definition_key,
                            WorkflowDefinition.status == "active",
                        )
                    )
                ).scalar_one_or_none()
            else:
                def_obj = (
                    await db.execute(
                        select(WorkflowDefinition)
                        .where(
                            WorkflowDefinition.tenant_id == tenant_context.tenant_id,
                            WorkflowDefinition.target_domain == payload.target_domain,
                            WorkflowDefinition.status == "active",
                        )
                        .order_by(WorkflowDefinition.version_number.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()

            if def_obj is None or def_obj.status != "active":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="WF_ACTIVE_DEF_REQUIRED",
                    title="Active workflow definition required",
                    detail="No active workflow definition found for this request.",
                )

            resolved_dept = payload.department_id
            entity_dept = await self._verify_domain_entity_for_start(
                db,
                tenant_id=tenant_context.tenant_id,
                entity_type=payload.entity_type,
                entity_id=payload.entity_id,
            )
            if resolved_dept is None:
                resolved_dept = entity_dept

            step1 = (
                await db.execute(
                    select(WorkflowStep).where(
                        WorkflowStep.tenant_id == tenant_context.tenant_id,
                        WorkflowStep.definition_id == def_obj.id,
                        WorkflowStep.step_order == 1,
                    )
                )
            ).scalar_one_or_none()
            if step1 is None:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="WF_DEF_NO_STEPS",
                    title="Workflow definition has no steps",
                    detail="Workflow definition must have step 1 configured.",
                )

            clean_comment = (payload.comment or "").strip() or None
            start_reason = clean_comment[:255] if clean_comment else None
            wf_code = await allocate_cwf_code(
                db,
                tenant_id=tenant_context.tenant_id,
                counter_type="workflow_instance",
                prefix="WFI",
            )
            inst = WorkflowInstance(
                tenant_id=tenant_context.tenant_id,
                instance_code=wf_code,
                definition_id=def_obj.id,
                definition_version=def_obj.version_number,
                target_domain=def_obj.target_domain,
                entity_type=payload.entity_type,
                entity_id=payload.entity_id,
                department_id=resolved_dept,
                title=payload.title.strip(),
                summary=payload.summary,
                status="in_progress",
                current_step_order=1,
                requester_user_id=identity.user_id,
                requester_membership_id=identity.membership_id,
                updated_by_user_id=identity.user_id,
                status_reason=start_reason,
                domain_action_status=(
                    "pending"
                    if payload.entity_type in _EXTERNAL_DOMAIN_ENTITIES
                    else "not_required"
                ),
            )
            db.add(inst)
            try:
                await db.flush()
                due_at = datetime.now(UTC) + timedelta(hours=def_obj.sla_hours)
                task = WorkflowTask(
                    tenant_id=tenant_context.tenant_id,
                    instance_id=inst.id,
                    step_id=step1.id,
                    step_order=1,
                    assignment_type=step1.assignment_type,
                    assigned_role_key=step1.assigned_role_key,
                    assigned_department_id=step1.assigned_department_id or resolved_dept,
                    assigned_user_id=step1.assigned_user_id,
                    required_domain_permission=step1.required_domain_permission,
                    status="pending",
                    due_at=due_at,
                    created_by_user_id=identity.user_id,
                    updated_by_user_id=identity.user_id,
                )
                db.add(task)
                await db.flush()

                db.add(
                    WorkflowHistory(
                        tenant_id=tenant_context.tenant_id,
                        instance_id=inst.id,
                        task_id=task.id,
                        event_type="started",
                        from_status=None,
                        to_status="in_progress",
                        step_order=1,
                        actor_user_id=identity.user_id,
                        comment=clean_comment,
                        reason=start_reason,
                        snapshot_json={
                            "definition_key": def_obj.definition_key,
                            "version": def_obj.version_number,
                            "entity_type": payload.entity_type,
                        },
                    )
                )
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="workflow_instance",
                    entity_id=inst.id,
                    action="workflow_instance.started",
                    actor_user_id=identity.user_id,
                    reason=start_reason,
                    new_snapshot=workflow_instance_audit_snapshot(inst),
                )
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="workflow_task",
                    entity_id=task.id,
                    action="workflow_task.assigned",
                    actor_user_id=identity.user_id,
                    new_snapshot=workflow_task_audit_snapshot(task),
                )
                await db.flush()

                recipients = await self._resolve_task_recipients(
                    db, tenant_id=tenant_context.tenant_id, task=task
                )
                recipients = [uid for uid in recipients if uid != identity.user_id]
                await dispatch_internal_notifications(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    recipient_user_ids=recipients,
                    category="workflow_task",
                    priority="normal",
                    is_mandatory=False,
                    title=f"Approval Needed [{inst.instance_code}]",
                    body=f"Task pending for '{inst.title}' (Step 1: {step1.name}).",
                    entity_type="workflow_task",
                    entity_id=task.id,
                    action_url="/workspace/communications",
                    dedupe_key=f"wf_task:{task.id}",
                    source_event_type="workflow.task.assigned",
                    actor_user_id=identity.user_id,
                )
                return await self._build_instance_item(db, inst)
            except DBAPIError as exc:
                raise_cwf_conflict(exc, fallback_detail="Unable to start workflow instance.")

    async def _resolve_task_recipients(
        self, db: AsyncSession, *, tenant_id: UUID, task: WorkflowTask
    ) -> list[UUID]:
        if task.assignment_type == "specific_user" and task.assigned_user_id is not None:
            return [task.assigned_user_id]
        if task.assigned_role_key is not None:
            return await resolve_eligible_role_users(
                db,
                tenant_id=tenant_id,
                role_key=task.assigned_role_key,
                department_id=task.assigned_department_id,
            )
        return []

    def _actor_task_assignment_clause(self, identity: UserIdentity) -> object:
        clauses: list[object] = [
            and_(
                WorkflowTask.assignment_type == "specific_user",
                WorkflowTask.assigned_user_id == identity.user_id,
            )
        ]
        for binding in identity.roles:
            if binding.scope_type == PermissionScope.PLATFORM:
                continue
            if binding.scope_type == PermissionScope.INSTITUTION:
                clauses.append(
                    and_(
                        WorkflowTask.assignment_type.in_(["role", "department_role"]),
                        WorkflowTask.assigned_role_key == binding.role.value,
                    )
                )
            elif binding.scope_type == PermissionScope.DEPARTMENT and binding.scope_id is not None:
                clauses.append(
                    and_(
                        WorkflowTask.assignment_type.in_(["role", "department_role"]),
                        WorkflowTask.assigned_role_key == binding.role.value,
                        or_(
                            WorkflowTask.assigned_department_id == binding.scope_id,
                            and_(
                                WorkflowTask.assigned_department_id.is_(None),
                                WorkflowInstance.department_id == binding.scope_id,
                            ),
                        ),
                    )
                )
        return or_(*clauses)

    def _task_visibility_clause(self, identity: UserIdentity) -> object:
        _, wf_inst_wide, wf_depts = resolve_cwf_scope(identity, "workflow.report.view")
        if wf_inst_wide:
            return text("true")

        clauses: list[object] = [
            self._actor_task_assignment_clause(identity),
            WorkflowInstance.requester_user_id == identity.user_id,
        ]
        if wf_depts:
            clauses.append(WorkflowInstance.department_id.in_(wf_depts))
        return or_(*clauses)

    async def list_tasks(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        status_filter: str | None = None,
        my_actionable_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> WorkflowTaskListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            vis = self._task_visibility_clause(identity)
            filters = [WorkflowTask.tenant_id == tenant_context.tenant_id, vis]
            if status_filter:
                filters.append(WorkflowTask.status == status_filter)
            if my_actionable_only:
                filters.append(WorkflowTask.status.in_(["pending", "escalated"]))
                filters.append(WorkflowInstance.requester_user_id != identity.user_id)
                filters.append(self._actor_task_assignment_clause(identity))

            base_q = (
                select(WorkflowTask, WorkflowInstance)
                .join(
                    WorkflowInstance,
                    and_(
                        WorkflowInstance.tenant_id == WorkflowTask.tenant_id,
                        WorkflowInstance.id == WorkflowTask.instance_id,
                    ),
                )
                .where(*filters)
            )
            total = int(
                (await db.execute(select(func.count()).select_from(base_q.subquery()))).scalar_one()
            )
            rows = (
                await db.execute(
                    base_q.order_by(WorkflowTask.created_at.desc()).limit(limit).offset(offset)
                )
            ).all()
            items = [
                WorkflowTaskItem(
                    id=t.id,
                    tenant_id=t.tenant_id,
                    instance_id=t.instance_id,
                    step_id=t.step_id,
                    step_order=t.step_order,
                    assignment_type=t.assignment_type,  # type: ignore[arg-type]
                    assigned_role_key=t.assigned_role_key,
                    assigned_department_id=t.assigned_department_id,
                    assigned_user_id=t.assigned_user_id,
                    required_domain_permission=t.required_domain_permission,
                    status=t.status,  # type: ignore[arg-type]
                    due_at=t.due_at,
                    escalated_at=t.escalated_at,
                    escalated_to_role_key=t.escalated_to_role_key,
                    escalation_reason=t.escalation_reason,
                    acted_by_user_id=t.acted_by_user_id,
                    acted_at=t.acted_at,
                    decision_comment=t.decision_comment,
                    decision_reason=t.decision_reason,
                    instance_code=inst.instance_code,
                    instance_title=inst.title,
                    target_domain=inst.target_domain,  # type: ignore[arg-type]
                    entity_type=inst.entity_type,  # type: ignore[arg-type]
                    entity_id=inst.entity_id,
                    department_id=inst.department_id,
                    requester_user_id=inst.requester_user_id,
                    created_at=t.created_at,
                )
                for t, inst in rows
            ]
            return WorkflowTaskListResponse(items=items, total=total, limit=limit, offset=offset)

    async def list_instances(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        status_filter: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> WorkflowInstanceListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            _, wf_inst_wide, wf_depts = resolve_cwf_scope(identity, "workflow.report.view")
            filters = [WorkflowInstance.tenant_id == tenant_context.tenant_id]
            if not wf_inst_wide:
                if wf_depts:
                    filters.append(
                        or_(
                            WorkflowInstance.department_id.in_(wf_depts),
                            WorkflowInstance.requester_user_id == identity.user_id,
                        )
                    )
                else:
                    filters.append(WorkflowInstance.requester_user_id == identity.user_id)
            if status_filter:
                filters.append(WorkflowInstance.status == status_filter)

            total = int(
                (
                    await db.execute(select(func.count(WorkflowInstance.id)).where(*filters))
                ).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        select(WorkflowInstance)
                        .where(*filters)
                        .order_by(WorkflowInstance.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = [await self._build_instance_item(db, r) for r in rows]
            return WorkflowInstanceListResponse(
                items=items, total=total, limit=limit, offset=offset
            )

    async def _after_domain_action_hook(
        self,
        *,
        inst: WorkflowInstance,
        task: WorkflowTask,
        action: str,
    ) -> None:
        """Internal orchestration hook (no-op in production; testable failure seam)."""
        _ = (inst, task, action)

    async def _assert_domain_action_permission(
        self,
        db: AsyncSession,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        inst: WorkflowInstance,
    ) -> None:
        if inst.entity_type == "research_proposal":
            prop_dept = (
                await db.execute(
                    select(ResearchProposal.department_id).where(
                        ResearchProposal.tenant_id == tenant_context.tenant_id,
                        ResearchProposal.id == inst.entity_id,
                    )
                )
            ).scalar_one_or_none()
            if prop_dept is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_PROPOSAL_NOT_FOUND",
                    title="Research proposal not found",
                    detail="Research proposal was not found.",
                )
            if not has_staff_research_permission(identity, "research.proposal.decide", prop_dept):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="workflow.domain_action.denied",
                    resource_type="research_proposal",
                    resource_id=str(inst.entity_id),
                    reason="Actor lacks research.proposal.decide for proposal department.",
                )
        elif inst.entity_type == "admission_application":
            row = (
                await db.execute(
                    select(AdmissionApplication.id, Program.department_id)
                    .join(
                        Program,
                        and_(
                            Program.tenant_id == AdmissionApplication.tenant_id,
                            Program.id == AdmissionApplication.program_id,
                        ),
                    )
                    .where(
                        AdmissionApplication.tenant_id == tenant_context.tenant_id,
                        AdmissionApplication.id == inst.entity_id,
                    )
                )
            ).one_or_none()
            if row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="APPLICATION_NOT_FOUND",
                    title="Application Not Found",
                    detail="Application not found in this university.",
                )
            dec = evaluate_institutional_authorization(
                identity=identity,
                permission="admissions.application.decide",
                target=ResourceTarget(tenant_id=tenant_context.tenant_id, department_id=row[1]),
            )
            if not dec.allowed:
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="workflow.domain_action.denied",
                    resource_type="admission_application",
                    resource_id=str(inst.entity_id),
                    reason=dec.reason,
                )
        elif inst.entity_type == "fee_payment":
            dec = evaluate_institutional_authorization(
                identity=identity,
                permission="finance.payment.verify",
                target=ResourceTarget(tenant_id=tenant_context.tenant_id),
            )
            if not dec.allowed:
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="workflow.domain_action.denied",
                    resource_type="fee_payment",
                    resource_id=str(inst.entity_id),
                    reason=dec.reason,
                )
        elif inst.entity_type == "examination":
            exam = (
                await db.execute(
                    select(Examination).where(
                        Examination.tenant_id == tenant_context.tenant_id,
                        Examination.id == inst.entity_id,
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
                tenant_id=tenant_context.tenant_id,
                permission="exams.results.approve",
                exam=exam,
                db_manager=self._db_manager,
            )

    async def _inspect_domain_entity_state(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        entity_type: str,
        entity_id: UUID,
        intended_action: str,
    ) -> tuple[str, str, object | None]:
        """
        Inspect authoritative domain state inside the shared transaction.

        Returns `(state_kind, current_status, locked_obj)` where `state_kind` is one of:
        - `'ready'`: ready to invoke domain service
        - `'already_matching'`: domain entity is already in exact target terminal state
        - `'conflicting'`: domain entity is finalized in a conflicting terminal state
        - `'invalid_precondition'`: entity exists in a non-actionable state
        """
        if entity_type == "research_proposal":
            prop = (
                await db.execute(
                    select(ResearchProposal)
                    .where(
                        ResearchProposal.tenant_id == tenant_id,
                        ResearchProposal.id == entity_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if prop is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="RESEARCH_PROPOSAL_NOT_FOUND",
                    title="Research proposal not found",
                    detail="Research proposal was not found.",
                )
            target = "approved" if intended_action == "approve" else "rejected"
            if prop.status == target:
                return ("already_matching", prop.status, prop)
            if prop.status in ("approved", "rejected"):
                return ("conflicting", prop.status, prop)
            if prop.status in ("submitted", "under_review"):
                return ("ready", prop.status, prop)
            return ("invalid_precondition", prop.status, prop)

        if entity_type == "admission_application":
            app_obj = (
                await db.execute(
                    select(AdmissionApplication)
                    .where(
                        AdmissionApplication.tenant_id == tenant_id,
                        AdmissionApplication.id == entity_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if app_obj is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="APPLICATION_NOT_FOUND",
                    title="Application Not Found",
                    detail="Application not found in this university.",
                )
            target = "approved" if intended_action == "approve" else "rejected"
            if app_obj.status == target:
                return ("already_matching", app_obj.status, app_obj)
            if app_obj.status in ("approved", "rejected", "withdrawn"):
                return ("conflicting", app_obj.status, app_obj)
            if app_obj.status == "under_review":
                return ("ready", app_obj.status, app_obj)
            return ("invalid_precondition", app_obj.status, app_obj)

        if entity_type == "fee_payment":
            await acquire_tenant_finance_policy_lock(db, tenant_id=tenant_id, exclusive=False)
            pay = (
                await db.execute(
                    select(FeePayment)
                    .where(
                        FeePayment.tenant_id == tenant_id,
                        FeePayment.id == entity_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if pay is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="FINANCE_PAYMENT_NOT_FOUND",
                    title="Payment Not Found",
                    detail="Payment record was not found in this institution.",
                )
            if pay.status == "verified":
                return ("already_matching", pay.status, pay)
            if pay.status in ("rejected", "reversed"):
                return ("conflicting", pay.status, pay)
            return ("ready", pay.status, pay)

        if entity_type == "examination":
            exam = (
                await db.execute(
                    select(Examination)
                    .where(
                        Examination.tenant_id == tenant_id,
                        Examination.id == entity_id,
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
            all_res = (
                (
                    await db.execute(
                        select(ExaminationResult)
                        .where(
                            ExaminationResult.tenant_id == tenant_id,
                            ExaminationResult.examination_id == entity_id,
                        )
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            )
            if not all_res:
                return ("invalid_precondition", "no_results", exam)
            pending_unpub = [
                r for r in all_res if not r.is_published and r.approval_status == "pending"
            ]
            if pending_unpub:
                return ("ready", exam.status, exam)
            if all(r.approval_status in ("approved", "withheld") for r in all_res):
                return ("already_matching", "approved", exam)
            return ("invalid_precondition", exam.status, exam)

        return ("ready", "unknown", None)

    async def _assert_domain_maker_checker_on_reconcile(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        identity: UserIdentity,
        entity_type: str,
        domain_obj: object | None,
        action: str,
    ) -> None:
        if entity_type == "research_proposal" and isinstance(domain_obj, ResearchProposal):
            if identity.user_id == domain_obj.submitted_by_user_id:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="RESEARCH_SELF_DECISION_FORBIDDEN",
                    title="Self-approval forbidden",
                    detail="Submitting researcher cannot decide or reconcile their own proposal.",
                )
        elif (
            entity_type == "admission_application"
            and isinstance(domain_obj, AdmissionApplication)
            and action == "approve"
            and identity.user_id in (domain_obj.created_by_user_id, domain_obj.submitted_by_user_id)
        ):
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="MAKER_CHECKER_VIOLATION",
                title="Maker-Checker Violation",
                detail="Users cannot approve applications they created or submitted.",
            )
        elif entity_type == "fee_payment" and isinstance(domain_obj, FeePayment):
            policy = await get_tenant_finance_policy(db, tenant_id=tenant_id, lock_mode="for_share")
            allow_self = policy.allow_self_payment_verification if policy is not None else False
            if not allow_self and domain_obj.recorded_by_user_id == identity.user_id:
                raise CampusOSError(
                    status_code=status.HTTP_403_FORBIDDEN,
                    code="FINANCE_SELF_VERIFICATION_FORBIDDEN",
                    title="Maker-Checker Separation Violation",
                    detail="The staff member who recorded this payment cannot verify it.",
                )

    async def _execute_domain_action_in_tx(
        self,
        db: AsyncSession,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        entity_type: str,
        entity_id: UUID,
        action: str,
        comment: str | None,
    ) -> None:
        """
        Execute controlled domain integration inside the SAME database transaction
        (`session=db`) as the workflow task/instance transition.

        Preserves every domain module's RBAC, maker-checker, RLS, locks, and audit triggers.
        """
        if entity_type == "research_proposal" and action in ("approve", "reject"):
            decision = "approved" if action == "approve" else "rejected"
            await ResearchProposalsService(self._db_manager).decide_proposal(
                tenant_context=tenant_context,
                identity=identity,
                proposal_id=entity_id,
                payload=ProposalDecisionRequest(
                    decision=decision,
                    decision_reason=comment or f"Decided via institutional workflow ({decision}).",
                    applicant_feedback=comment,
                ),
                session=db,
            )
        elif entity_type == "admission_application" and action in ("approve", "reject"):
            decision = "approved" if action == "approve" else "rejected"
            await AdmissionsService(self._db_manager).decide_application(
                identity=identity,
                tenant_ctx=tenant_context,
                application_id=entity_id,
                payload=ApplicationDecisionRequest(decision=decision, notes=comment),
                session=db,
            )
        elif entity_type == "fee_payment" and action == "approve":
            await FinancePaymentsService(self._db_manager).verify_payment(
                identity=identity,
                tenant_ctx=tenant_context,
                payment_id=entity_id,
                payload=PaymentVerifyRequest(
                    auto_allocate=True,
                    verification_note=comment or "Verified via institutional workflow.",
                ),
                session=db,
            )
        elif entity_type == "examination" and action == "approve":
            cand_ids = list(
                (
                    await db.execute(
                        select(ExaminationResult.candidate_id).where(
                            ExaminationResult.tenant_id == tenant_context.tenant_id,
                            ExaminationResult.examination_id == entity_id,
                            ExaminationResult.is_published.is_(False),
                        )
                    )
                )
                .scalars()
                .all()
            )
            await ExaminationMarksResultsService(self._db_manager).approve_results(
                identity=identity,
                tenant_ctx=tenant_context,
                examination_id=entity_id,
                payload=ResultApproveRequest(candidate_ids=cand_ids),
                session=db,
            )

    async def _record_domain_action_failure(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        instance_id: UUID,
        action_type: str,
        idempotency_key: str,
        error_summary: str,
    ) -> None:
        """Persist non-secret retryable failure state while keeping workflow in_progress."""
        async with self._db_manager.tenant_session(tenant_context) as db:
            inst = (
                await db.execute(
                    select(WorkflowInstance)
                    .where(
                        WorkflowInstance.tenant_id == tenant_context.tenant_id,
                        WorkflowInstance.id == instance_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if inst is None or inst.status != "in_progress":
                return
            prev_snap = workflow_instance_audit_snapshot(inst)
            inst.domain_action_status = "failed_retryable"
            inst.domain_action_type = action_type
            inst.domain_action_idempotency_key = idempotency_key
            inst.domain_action_attempt_count = int(inst.domain_action_attempt_count or 0) + 1
            inst.domain_action_last_error = error_summary[:500]
            inst.updated_by_user_id = identity.user_id
            add_cwf_audit_event(
                db,
                tenant_id=tenant_context.tenant_id,
                entity_type="workflow_instance",
                entity_id=inst.id,
                action="workflow_instance.domain_action_failed",
                actor_user_id=identity.user_id,
                reason=error_summary[:255],
                previous_snapshot=prev_snap,
                new_snapshot=workflow_instance_audit_snapshot(inst),
            )
            await db.flush()

    def _is_actor_eligible_for_task(
        self,
        *,
        identity: UserIdentity,
        task: WorkflowTask,
        inst: WorkflowInstance,
    ) -> str | None:
        if not has_cwf_permission(
            identity,
            "workflow.task.act",
            task.assigned_department_id or inst.department_id,
        ):
            return "Actor lacks workflow.task.act for this task scope."

        if task.assignment_type == "specific_user":
            if task.assigned_user_id != identity.user_id:
                return "Task is assigned to a different user."
        else:
            dept_anchor = task.assigned_department_id or inst.department_id
            matched_role = False
            for binding in identity.roles:
                if binding.scope_type == PermissionScope.PLATFORM:
                    continue
                if binding.role.value != task.assigned_role_key:
                    continue
                if binding.scope_type == PermissionScope.INSTITUTION:
                    matched_role = True
                    break
                if (
                    binding.scope_type == PermissionScope.DEPARTMENT
                    and dept_anchor is not None
                    and binding.scope_id == dept_anchor
                ):
                    matched_role = True
                    break
            if not matched_role:
                return f"Task requires role '{task.assigned_role_key}' within assigned scope."

        if task.required_domain_permission:
            domain_dec = evaluate_institutional_authorization(
                identity=identity,
                permission=task.required_domain_permission,
                target=ResourceTarget(
                    tenant_id=inst.tenant_id,
                    department_id=task.assigned_department_id or inst.department_id,
                ),
            )
            if not domain_dec.allowed:
                return f"Missing required module permission '{task.required_domain_permission}'."
        return None

    async def act_on_task(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        task_id: UUID,
        payload: WorkflowTaskActionRequest,
    ) -> WorkflowInstanceItem:
        failure_record: tuple[UUID, str, str, str] | None = None
        raised_err: Exception | None = None

        try:
            # Canonical lock order inside ONE PostgreSQL transaction:
            # workflow_instances -> workflow_tasks -> domain entities / comms_announcements
            async with self._db_manager.tenant_session(tenant_context) as db:
                task_peek = (
                    await db.execute(
                        select(WorkflowTask.instance_id).where(
                            WorkflowTask.tenant_id == tenant_context.tenant_id,
                            WorkflowTask.id == task_id,
                        )
                    )
                ).scalar_one_or_none()
                if task_peek is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="WF_TASK_NOT_FOUND",
                        title="Workflow task not found",
                        detail="Workflow task was not found.",
                    )

                inst = (
                    await db.execute(
                        select(WorkflowInstance)
                        .where(
                            WorkflowInstance.tenant_id == tenant_context.tenant_id,
                            WorkflowInstance.id == task_peek,
                        )
                        .with_for_update()
                    )
                ).scalar_one()
                task = (
                    await db.execute(
                        select(WorkflowTask)
                        .where(
                            WorkflowTask.tenant_id == tenant_context.tenant_id,
                            WorkflowTask.id == task_id,
                        )
                        .with_for_update()
                    )
                ).scalar_one()
                def_obj = (
                    await db.execute(
                        select(WorkflowDefinition).where(
                            WorkflowDefinition.tenant_id == tenant_context.tenant_id,
                            WorkflowDefinition.id == inst.definition_id,
                        )
                    )
                ).scalar_one()
                step_obj = (
                    await db.execute(
                        select(WorkflowStep).where(
                            WorkflowStep.tenant_id == tenant_context.tenant_id,
                            WorkflowStep.id == task.step_id,
                        )
                    )
                ).scalar_one()

                if task.status not in ("pending", "escalated") or inst.status != "in_progress":
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="WF_TASK_NOT_OPEN",
                        title="Workflow task already processed",
                        detail=f"Cannot act on workflow task in '{task.status}' status.",
                    )

                if def_obj.require_maker_checker and inst.requester_user_id == identity.user_id:
                    await self._deny(
                        identity=identity,
                        tenant_id=tenant_context.tenant_id,
                        action="workflow.task.maker_checker_denied",
                        resource_type="workflow_task",
                        resource_id=str(task_id),
                        reason="Maker-checker violation: requester cannot decide their own task.",
                    )
                err = self._is_actor_eligible_for_task(identity=identity, task=task, inst=inst)
                if err:
                    await self._deny(
                        identity=identity,
                        tenant_id=tenant_context.tenant_id,
                        action="workflow.task.act_denied",
                        resource_type="workflow_task",
                        resource_id=str(task_id),
                        reason=err,
                    )

                if (
                    payload.action == "return_for_correction"
                    and not step_obj.allow_return_for_correction
                ):
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="WF_RETURN_NOT_ALLOWED",
                        title="Return for correction disabled",
                        detail="This workflow step does not permit returning for correction.",
                    )

                next_step: WorkflowStep | None = None
                if payload.action == "approve":
                    next_step = (
                        await db.execute(
                            select(WorkflowStep).where(
                                WorkflowStep.tenant_id == tenant_context.tenant_id,
                                WorkflowStep.definition_id == inst.definition_id,
                                WorkflowStep.step_order == task.step_order + 1,
                            )
                        )
                    ).scalar_one_or_none()

                will_finalize_external = (
                    inst.entity_type in ("research_proposal", "admission_application")
                    and (
                        payload.action == "reject"
                        or (payload.action == "approve" and next_step is None)
                    )
                ) or (
                    inst.entity_type in ("fee_payment", "examination")
                    and payload.action == "approve"
                    and next_step is None
                )

                now = datetime.now(UTC)
                prev_inst_snap = workflow_instance_audit_snapshot(inst)
                prev_task_snap = workflow_task_audit_snapshot(task)
                prev_inst_status = inst.status
                clean_comment = (payload.comment or "").strip() or None
                clean_reason = (payload.reason or "").strip()[:255] or None
                eff_reason = clean_reason or (clean_comment[:255] if clean_comment else None)

                if will_finalize_external:
                    await self._assert_domain_action_permission(
                        db,
                        tenant_context=tenant_context,
                        identity=identity,
                        inst=inst,
                    )
                    target_label = "approved" if payload.action == "approve" else "rejected"
                    action_type = f"{inst.entity_type}.{target_label}"
                    idem_key = f"cwf:{inst.id}:{task.id}:{payload.action}"

                    try:
                        (
                            state_kind,
                            cur_domain_status,
                            domain_obj,
                        ) = await self._inspect_domain_entity_state(
                            db,
                            tenant_id=tenant_context.tenant_id,
                            entity_type=inst.entity_type,
                            entity_id=inst.entity_id,
                            intended_action=payload.action,
                        )
                        if state_kind == "conflicting":
                            raise CampusOSError(
                                status_code=status.HTTP_409_CONFLICT,
                                code="WF_DOMAIN_ENTITY_CONFLICT",
                                title="Domain entity already finalized in conflicting state",
                                detail=(
                                    f"Target {inst.entity_type} is already finalized as "
                                    f"'{cur_domain_status}'."
                                ),
                            )
                        if state_kind == "already_matching":
                            await self._assert_domain_maker_checker_on_reconcile(
                                db,
                                tenant_id=tenant_context.tenant_id,
                                identity=identity,
                                entity_type=inst.entity_type,
                                domain_obj=domain_obj,
                                action=payload.action,
                            )
                            domain_outcome = "reconciled"
                        else:
                            await self._execute_domain_action_in_tx(
                                db,
                                tenant_context=tenant_context,
                                identity=identity,
                                entity_type=inst.entity_type,
                                entity_id=inst.entity_id,
                                action=payload.action,
                                comment=clean_comment or clean_reason,
                            )
                            domain_outcome = "succeeded"

                        await self._after_domain_action_hook(
                            inst=inst, task=task, action=payload.action
                        )
                        inst.domain_action_status = domain_outcome
                        inst.domain_action_type = action_type
                        inst.domain_action_idempotency_key = idem_key
                        inst.domain_action_attempt_count = (
                            int(inst.domain_action_attempt_count or 0) + 1
                        )
                        inst.domain_action_last_error = None
                        inst.domain_action_executed_at = now
                    except CampusOSError as dom_err:
                        if dom_err.status_code != status.HTTP_403_FORBIDDEN:
                            failure_record = (
                                inst.id,
                                action_type,
                                idem_key,
                                sanitize_domain_action_error(dom_err),
                            )
                        raised_err = dom_err
                        raise
                    except Exception as dom_err:
                        failure_record = (
                            inst.id,
                            action_type,
                            idem_key,
                            sanitize_domain_action_error(dom_err),
                        )
                        raised_err = dom_err
                        raise

                task.acted_by_user_id = identity.user_id
                task.updated_by_user_id = identity.user_id
                task.acted_at = now
                task.decision_comment = clean_comment
                task.decision_reason = clean_reason

                if payload.action == "approve":
                    task.status = "approved"
                    if next_step is not None:
                        inst.current_step_order = next_step.step_order
                        inst.status_reason = eff_reason
                        inst.updated_by_user_id = identity.user_id
                        hist_event = "approved"
                        inst_action = "workflow_instance.step_approved"
                    else:
                        inst.status = "approved"
                        inst.completed_at = now
                        inst.status_reason = eff_reason
                        inst.updated_by_user_id = identity.user_id
                        hist_event = "approved"
                        inst_action = "workflow_instance.approved"
                elif payload.action == "reject":
                    task.status = "rejected"
                    inst.status = "rejected"
                    inst.completed_at = now
                    inst.status_reason = eff_reason
                    inst.updated_by_user_id = identity.user_id
                    if inst.entity_type in ("fee_payment", "examination"):
                        inst.domain_action_status = "not_required"
                        inst.domain_action_last_error = None
                    hist_event = "rejected"
                    inst_action = "workflow_instance.rejected"
                else:
                    task.status = "returned"
                    inst.status = "returned_for_correction"
                    inst.status_reason = eff_reason
                    inst.updated_by_user_id = identity.user_id
                    hist_event = "returned"
                    inst_action = "workflow_instance.returned"

                try:
                    await db.flush()
                    if inst.entity_type == "comms_announcement" and inst.status in (
                        "approved",
                        "rejected",
                    ):
                        ann = (
                            await db.execute(
                                select(CommsAnnouncement)
                                .where(
                                    CommsAnnouncement.tenant_id == tenant_context.tenant_id,
                                    CommsAnnouncement.id == inst.entity_id,
                                )
                                .with_for_update()
                            )
                        ).scalar_one_or_none()
                        if ann is not None and ann.status == "pending_approval":
                            ann.status = inst.status
                            ann.reviewer_comments = clean_comment or clean_reason
                            ann.updated_by_user_id = identity.user_id
                            if inst.status == "approved":
                                ann.approved_by_user_id = identity.user_id
                                ann.approved_at = now
                            add_cwf_audit_event(
                                db,
                                tenant_id=tenant_context.tenant_id,
                                entity_type="announcement",
                                entity_id=ann.id,
                                action=f"announcement.{ann.status}",
                                actor_user_id=identity.user_id,
                                reason=eff_reason,
                                previous_snapshot={"status": "pending_approval"},
                                new_snapshot={"status": ann.status},
                            )

                    db.add(
                        WorkflowHistory(
                            tenant_id=tenant_context.tenant_id,
                            instance_id=inst.id,
                            task_id=task.id,
                            event_type=hist_event,
                            from_status=prev_inst_status,
                            to_status=inst.status,
                            step_order=task.step_order,
                            actor_user_id=identity.user_id,
                            comment=clean_comment,
                            reason=eff_reason,
                            snapshot_json={
                                "task_status": task.status,
                                "step_order": task.step_order,
                                "domain_action_status": inst.domain_action_status,
                            },
                        )
                    )
                    add_cwf_audit_event(
                        db,
                        tenant_id=tenant_context.tenant_id,
                        entity_type="workflow_task",
                        entity_id=task.id,
                        action=f"workflow_task.{task.status}",
                        actor_user_id=identity.user_id,
                        reason=eff_reason,
                        previous_snapshot=prev_task_snap,
                        new_snapshot=workflow_task_audit_snapshot(task),
                    )
                    add_cwf_audit_event(
                        db,
                        tenant_id=tenant_context.tenant_id,
                        entity_type="workflow_instance",
                        entity_id=inst.id,
                        action=inst_action,
                        actor_user_id=identity.user_id,
                        reason=eff_reason,
                        previous_snapshot=prev_inst_snap,
                        new_snapshot=workflow_instance_audit_snapshot(inst),
                    )

                    next_task: WorkflowTask | None = None
                    if next_step is not None:
                        next_task = WorkflowTask(
                            tenant_id=tenant_context.tenant_id,
                            instance_id=inst.id,
                            step_id=next_step.id,
                            step_order=next_step.step_order,
                            assignment_type=next_step.assignment_type,
                            assigned_role_key=next_step.assigned_role_key,
                            assigned_department_id=next_step.assigned_department_id
                            or inst.department_id,
                            assigned_user_id=next_step.assigned_user_id,
                            required_domain_permission=next_step.required_domain_permission,
                            status="pending",
                            due_at=now + timedelta(hours=def_obj.sla_hours),
                            created_by_user_id=identity.user_id,
                            updated_by_user_id=identity.user_id,
                        )
                        db.add(next_task)
                        await db.flush()
                        add_cwf_audit_event(
                            db,
                            tenant_id=tenant_context.tenant_id,
                            entity_type="workflow_task",
                            entity_id=next_task.id,
                            action="workflow_task.assigned",
                            actor_user_id=identity.user_id,
                            new_snapshot=workflow_task_audit_snapshot(next_task),
                        )
                        db.add(
                            WorkflowHistory(
                                tenant_id=tenant_context.tenant_id,
                                instance_id=inst.id,
                                task_id=next_task.id,
                                event_type="task_assigned",
                                from_status=inst.status,
                                to_status=inst.status,
                                step_order=next_step.step_order,
                                actor_user_id=identity.user_id,
                                comment=(
                                    f"Advanced to step {next_step.step_order}: {next_step.name}"
                                ),
                            )
                        )

                    await db.flush()

                    if next_task is not None:
                        recs = await self._resolve_task_recipients(
                            db, tenant_id=tenant_context.tenant_id, task=next_task
                        )
                        recs = [uid for uid in recs if uid != inst.requester_user_id]
                        await dispatch_internal_notifications(
                            db,
                            tenant_id=tenant_context.tenant_id,
                            recipient_user_ids=recs,
                            category="workflow_task",
                            priority="normal",
                            is_mandatory=False,
                            title=f"Approval Needed [{inst.instance_code}]",
                            body=(
                                f"Step {next_task.step_order} awaiting review for '{inst.title}'."
                            ),
                            entity_type="workflow_task",
                            entity_id=next_task.id,
                            action_url="/workspace/communications",
                            dedupe_key=f"wf_task:{next_task.id}",
                            source_event_type="workflow.task.assigned",
                            actor_user_id=identity.user_id,
                        )
                    else:
                        await dispatch_internal_notifications(
                            db,
                            tenant_id=tenant_context.tenant_id,
                            recipient_user_ids=[inst.requester_user_id],
                            category="workflow_task",
                            priority="high" if inst.status == "rejected" else "normal",
                            is_mandatory=False,
                            title=(
                                f"Workflow {inst.status.replace('_', ' ').title()} "
                                f"[{inst.instance_code}]"
                            ),
                            body=payload.comment
                            or f"Your workflow '{inst.title}' is now '{inst.status}'.",
                            entity_type="workflow_instance",
                            entity_id=inst.id,
                            action_url="/workspace/communications",
                            dedupe_key=f"wf_outcome:{inst.id}:{inst.status}",
                            source_event_type=f"workflow.instance.{inst.status}",
                            actor_user_id=identity.user_id,
                        )
                    return await self._build_instance_item(db, inst)
                except DBAPIError as exc:
                    if will_finalize_external:
                        target_label = "approved" if payload.action == "approve" else "rejected"
                        failure_record = (
                            inst.id,
                            f"{inst.entity_type}.{target_label}",
                            f"cwf:{inst.id}:{task.id}:{payload.action}",
                            sanitize_domain_action_error(exc),
                        )
                    raise
                except Exception as post_err:
                    if will_finalize_external and failure_record is None:
                        target_label = "approved" if payload.action == "approve" else "rejected"
                        failure_record = (
                            inst.id,
                            f"{inst.entity_type}.{target_label}",
                            f"cwf:{inst.id}:{task.id}:{payload.action}",
                            sanitize_domain_action_error(post_err),
                        )
                    raised_err = post_err
                    raise
        except Exception as exc:
            if failure_record is not None:
                f_inst_id, f_act_type, f_idem, f_msg = failure_record
                await self._record_domain_action_failure(
                    tenant_context=tenant_context,
                    identity=identity,
                    instance_id=f_inst_id,
                    action_type=f_act_type,
                    idempotency_key=f_idem,
                    error_summary=f_msg,
                )
            if isinstance(exc, CampusOSError):
                raise
            if isinstance(exc, DBAPIError):
                raise_cwf_conflict(exc, fallback_detail="Unable to process workflow task action.")
            if raised_err is not None and isinstance(raised_err, CampusOSError):
                raise raised_err from exc
            raise CampusOSError(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                code="WF_ORCHESTRATION_FAILED",
                title="Workflow processing interrupted",
                detail=(
                    "Workflow action did not complete safely; any domain change was rolled back "
                    "and the workflow remains open for retry."
                ),
            ) from exc

    async def reconcile_domain_action(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        instance_id: UUID,
        payload: WorkflowDomainReconcileRequest,
    ) -> WorkflowInstanceItem:
        """
        Safely retry or reconcile an external domain-linked workflow step by verifying
        authoritative domain state under `FOR UPDATE` locking and executing or reconciling
        inside a single atomic transaction.
        """
        async with self._db_manager.tenant_session(tenant_context) as db:
            inst = (
                await db.execute(
                    select(WorkflowInstance)
                    .where(
                        WorkflowInstance.tenant_id == tenant_context.tenant_id,
                        WorkflowInstance.id == instance_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if inst is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="WF_INST_NOT_FOUND",
                    title="Workflow instance not found",
                    detail="Workflow instance was not found.",
                )
            if inst.entity_type not in _EXTERNAL_DOMAIN_ENTITIES:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="WF_NO_EXTERNAL_DOMAIN_ACTION",
                    title="No external domain action configured",
                    detail="This workflow instance does not bridge to an external domain entity.",
                )
            if inst.status in ("approved", "rejected") and inst.domain_action_status in (
                "succeeded",
                "reconciled",
            ):
                expected_final = "approved" if payload.action == "approve" else "rejected"
                if inst.status != expected_final:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="WF_DOMAIN_ACTION_ALREADY_FINALIZED",
                        title="Workflow already finalized with different outcome",
                        detail=f"Workflow is already '{inst.status}'.",
                    )
                return await self._build_instance_item(db, inst)
            if inst.status != "in_progress":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="WF_INST_NOT_RECONCILABLE",
                    title="Workflow cannot be reconciled",
                    detail=f"Workflow in '{inst.status}' status cannot be reconciled.",
                )

            open_task = (
                await db.execute(
                    select(WorkflowTask).where(
                        WorkflowTask.tenant_id == tenant_context.tenant_id,
                        WorkflowTask.instance_id == inst.id,
                        WorkflowTask.status.in_(["pending", "escalated"]),
                    )
                )
            ).scalar_one_or_none()
            if open_task is None:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="WF_TASK_NOT_OPEN",
                    title="No open task for reconciliation",
                    detail="No active workflow task is open on this instance.",
                )
            next_step_exists = (
                await db.execute(
                    select(WorkflowStep.id).where(
                        WorkflowStep.tenant_id == tenant_context.tenant_id,
                        WorkflowStep.definition_id == inst.definition_id,
                        WorkflowStep.step_order == open_task.step_order + 1,
                    )
                )
            ).scalar_one_or_none()
            if payload.action == "approve" and next_step_exists is not None:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="WF_NOT_FINAL_STEP",
                    title="Workflow not at final approval step",
                    detail="Complete intermediate workflow steps before final reconciliation.",
                )
            open_task_id = open_task.id

        return await self.act_on_task(
            tenant_context=tenant_context,
            identity=identity,
            task_id=open_task_id,
            payload=WorkflowTaskActionRequest(
                action=payload.action,
                comment=payload.comment,
                reason=payload.reason,
            ),
        )

    async def resubmit_instance(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        instance_id: UUID,
        payload: WorkflowInstanceResubmitRequest,
    ) -> WorkflowInstanceItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            inst = (
                await db.execute(
                    select(WorkflowInstance)
                    .where(
                        WorkflowInstance.tenant_id == tenant_context.tenant_id,
                        WorkflowInstance.id == instance_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if inst is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="WF_INST_NOT_FOUND",
                    title="Workflow instance not found",
                    detail="Workflow instance was not found.",
                )
            if inst.requester_user_id != identity.user_id and not has_cwf_permission(
                identity, "workflow.definition.manage"
            ):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="workflow.instance.resubmit",
                    resource_type="workflow_instance",
                    resource_id=str(inst.id),
                    reason="Only the requester or workflow admin can resubmit a returned workflow.",
                )
            if inst.status != "returned_for_correction":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="WF_INST_NOT_RETURNED",
                    title="Workflow not returned for correction",
                    detail=f"Cannot resubmit workflow in '{inst.status}' status.",
                )

            step_obj = (
                await db.execute(
                    select(WorkflowStep).where(
                        WorkflowStep.tenant_id == tenant_context.tenant_id,
                        WorkflowStep.definition_id == inst.definition_id,
                        WorkflowStep.step_order == inst.current_step_order,
                    )
                )
            ).scalar_one()
            prev_inst_snap = workflow_instance_audit_snapshot(inst)
            clean_comment = (payload.comment or "").strip() or None
            eff_reason = clean_comment[:255] if clean_comment else None
            inst.status = "in_progress"
            inst.status_reason = eff_reason
            inst.updated_by_user_id = identity.user_id

            try:
                new_task = WorkflowTask(
                    tenant_id=tenant_context.tenant_id,
                    instance_id=inst.id,
                    step_id=step_obj.id,
                    step_order=inst.current_step_order,
                    assignment_type=step_obj.assignment_type,
                    assigned_role_key=step_obj.assigned_role_key,
                    assigned_department_id=step_obj.assigned_department_id or inst.department_id,
                    assigned_user_id=step_obj.assigned_user_id,
                    required_domain_permission=step_obj.required_domain_permission,
                    status="pending",
                    due_at=datetime.now(UTC) + timedelta(hours=72),
                    created_by_user_id=identity.user_id,
                    updated_by_user_id=identity.user_id,
                )
                db.add(new_task)
                await db.flush()
                db.add(
                    WorkflowHistory(
                        tenant_id=tenant_context.tenant_id,
                        instance_id=inst.id,
                        task_id=new_task.id,
                        event_type="resubmitted",
                        from_status="returned_for_correction",
                        to_status="in_progress",
                        step_order=inst.current_step_order,
                        actor_user_id=identity.user_id,
                        comment=clean_comment,
                        reason=eff_reason,
                    )
                )
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="workflow_instance",
                    entity_id=inst.id,
                    action="workflow_instance.resubmitted",
                    actor_user_id=identity.user_id,
                    reason=eff_reason,
                    previous_snapshot=prev_inst_snap,
                    new_snapshot=workflow_instance_audit_snapshot(inst),
                )
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="workflow_task",
                    entity_id=new_task.id,
                    action="workflow_task.reassigned",
                    actor_user_id=identity.user_id,
                    new_snapshot=workflow_task_audit_snapshot(new_task),
                )
                await db.flush()
                return await self._build_instance_item(db, inst)
            except DBAPIError as exc:
                raise_cwf_conflict(exc, fallback_detail="Unable to resubmit workflow.")

    async def cancel_instance(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        instance_id: UUID,
        payload: WorkflowInstanceCancelRequest,
    ) -> WorkflowInstanceItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            inst = (
                await db.execute(
                    select(WorkflowInstance)
                    .where(
                        WorkflowInstance.tenant_id == tenant_context.tenant_id,
                        WorkflowInstance.id == instance_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if inst is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="WF_INST_NOT_FOUND",
                    title="Workflow instance not found",
                    detail="Workflow instance was not found.",
                )
            if inst.requester_user_id != identity.user_id and not has_cwf_permission(
                identity, "workflow.definition.manage"
            ):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="workflow.instance.cancel",
                    resource_type="workflow_instance",
                    resource_id=str(inst.id),
                    reason="Only the requester or workflow admin can cancel a workflow.",
                )
            if inst.status not in ("in_progress", "returned_for_correction"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="WF_INST_TERMINAL",
                    title="Workflow already completed",
                    detail=f"Cannot cancel workflow in '{inst.status}' status.",
                )

            open_tasks = (
                (
                    await db.execute(
                        select(WorkflowTask)
                        .where(
                            WorkflowTask.tenant_id == tenant_context.tenant_id,
                            WorkflowTask.instance_id == inst.id,
                            WorkflowTask.status.in_(["pending", "escalated"]),
                        )
                        .with_for_update()
                    )
                )
                .scalars()
                .all()
            )
            prev_inst_snap = workflow_instance_audit_snapshot(inst)
            prev = inst.status
            now = datetime.now(UTC)
            eff_reason = payload.reason.strip()[:255]
            inst.status = "cancelled"
            inst.completed_at = now
            inst.cancelled_by_user_id = identity.user_id
            inst.cancelled_reason = payload.reason.strip()
            inst.status_reason = eff_reason
            inst.updated_by_user_id = identity.user_id
            if inst.entity_type in _EXTERNAL_DOMAIN_ENTITIES and inst.domain_action_status in (
                "pending",
                "failed_retryable",
            ):
                inst.domain_action_status = "not_required"

            try:
                for ot in open_tasks:
                    prev_ot_snap = workflow_task_audit_snapshot(ot)
                    ot.status = "cancelled"
                    ot.decision_reason = eff_reason
                    ot.updated_by_user_id = identity.user_id
                    add_cwf_audit_event(
                        db,
                        tenant_id=tenant_context.tenant_id,
                        entity_type="workflow_task",
                        entity_id=ot.id,
                        action="workflow_task.cancelled",
                        actor_user_id=identity.user_id,
                        reason=eff_reason,
                        previous_snapshot=prev_ot_snap,
                        new_snapshot=workflow_task_audit_snapshot(ot),
                    )
                db.add(
                    WorkflowHistory(
                        tenant_id=tenant_context.tenant_id,
                        instance_id=inst.id,
                        task_id=open_tasks[0].id if open_tasks else None,
                        event_type="cancelled",
                        from_status=prev,
                        to_status="cancelled",
                        step_order=inst.current_step_order,
                        actor_user_id=identity.user_id,
                        reason=eff_reason,
                    )
                )
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="workflow_instance",
                    entity_id=inst.id,
                    action="workflow_instance.cancelled",
                    actor_user_id=identity.user_id,
                    reason=eff_reason,
                    previous_snapshot=prev_inst_snap,
                    new_snapshot=workflow_instance_audit_snapshot(inst),
                )
                await db.flush()
                return await self._build_instance_item(db, inst)
            except DBAPIError as exc:
                raise_cwf_conflict(exc, fallback_detail="Unable to cancel workflow instance.")

    async def escalate_task(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        task_id: UUID,
        payload: WorkflowTaskEscalateRequest,
    ) -> WorkflowInstanceItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            task = (
                await db.execute(
                    select(WorkflowTask)
                    .where(
                        WorkflowTask.tenant_id == tenant_context.tenant_id,
                        WorkflowTask.id == task_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if task is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="WF_TASK_NOT_FOUND",
                    title="Workflow task not found",
                    detail="Workflow task was not found.",
                )
            inst = (
                await db.execute(
                    select(WorkflowInstance)
                    .where(
                        WorkflowInstance.tenant_id == tenant_context.tenant_id,
                        WorkflowInstance.id == task.instance_id,
                    )
                    .with_for_update()
                )
            ).scalar_one()
            dept_anchor = task.assigned_department_id or inst.department_id
            if not (
                has_cwf_permission(identity, "workflow.definition.manage", dept_anchor)
                or has_cwf_permission(identity, "workflow.report.view", dept_anchor)
            ):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="workflow.task.escalate_denied",
                    resource_type="workflow_task",
                    resource_id=str(task_id),
                    reason="Missing workflow escalation permission for task scope.",
                )
            if task.status != "pending":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="WF_TASK_NOT_PENDING",
                    title="Task cannot be escalated",
                    detail=f"Cannot escalate task in '{task.status}' status.",
                )
            prev_task_snap = workflow_task_audit_snapshot(task)
            now = datetime.now(UTC)
            task.status = "escalated"
            task.escalated_at = now
            task.escalated_to_role_key = payload.escalate_to_role_key
            task.escalation_reason = payload.reason
            task.updated_by_user_id = identity.user_id
            try:
                db.add(
                    WorkflowHistory(
                        tenant_id=tenant_context.tenant_id,
                        instance_id=inst.id,
                        task_id=task.id,
                        event_type="escalated",
                        from_status=inst.status,
                        to_status=inst.status,
                        step_order=task.step_order,
                        actor_user_id=identity.user_id,
                        reason=payload.reason,
                        snapshot_json={"escalate_to": payload.escalate_to_role_key},
                    )
                )
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="workflow_task",
                    entity_id=task.id,
                    action="workflow_task.escalated",
                    actor_user_id=identity.user_id,
                    reason=payload.reason,
                    previous_snapshot=prev_task_snap,
                    new_snapshot=workflow_task_audit_snapshot(task),
                )
                await db.flush()
                esc_users = await resolve_eligible_role_users(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    role_key=payload.escalate_to_role_key,
                    department_id=inst.department_id,
                )
                await dispatch_internal_notifications(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    recipient_user_ids=esc_users,
                    category="workflow_task",
                    priority="urgent",
                    is_mandatory=True,
                    title=f"Escalated Task [{inst.instance_code}]",
                    body=f"Task escalated to {payload.escalate_to_role_key}: {payload.reason}",
                    entity_type="workflow_task",
                    entity_id=task.id,
                    action_url="/workspace/communications",
                    dedupe_key=f"wf_esc:{task.id}",
                    source_event_type="workflow.task.escalated",
                    actor_user_id=identity.user_id,
                )
                return await self._build_instance_item(db, inst)
            except DBAPIError as exc:
                raise_cwf_conflict(exc, fallback_detail="Unable to escalate workflow task.")

    async def list_audit_events(
        self,
        *,
        tenant_context: TenantContext,
        limit: int = 100,
    ) -> CommsWorkflowAuditListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            total = int(
                (
                    await db.execute(
                        select(func.count(CommsWorkflowAuditEvent.id)).where(
                            CommsWorkflowAuditEvent.tenant_id == tenant_context.tenant_id
                        )
                    )
                ).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        select(CommsWorkflowAuditEvent)
                        .where(CommsWorkflowAuditEvent.tenant_id == tenant_context.tenant_id)
                        .order_by(CommsWorkflowAuditEvent.created_at.desc())
                        .limit(limit)
                    )
                )
                .scalars()
                .all()
            )
            return CommsWorkflowAuditListResponse(
                items=[CommsWorkflowAuditEventItem.model_validate(r) for r in rows],
                total=total,
            )
