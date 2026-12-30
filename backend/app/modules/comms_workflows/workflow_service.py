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
from app.modules.examinations.marks_results_service import ExaminationMarksResultsService
from app.modules.examinations.models import ExaminationResult
from app.modules.examinations.schemas import ResultApproveRequest
from app.modules.finance.models import FeePayment
from app.modules.finance.payments_service import FinancePaymentsService
from app.modules.finance.schemas import PaymentVerifyRequest
from app.modules.research.models import ResearchProposal
from app.modules.research.proposals_service import ResearchProposalsService
from app.modules.research.schemas import ProposalDecisionRequest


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
                    select(AdmissionApplication.id).where(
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
            return None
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
                        comment=payload.comment,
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
                    new_snapshot={"status": "in_progress", "current_step_order": 1},
                )
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="workflow_task",
                    entity_id=task.id,
                    action="workflow_task.assigned",
                    actor_user_id=identity.user_id,
                    new_snapshot={"status": "pending", "step_order": 1},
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

    async def _bridge_external_domain_action(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        entity_type: str,
        entity_id: UUID,
        action: str,
        comment: str | None,
    ) -> None:
        """
        Execute controlled domain integration inside the authoritative domain service
        whenever a final workflow approval/rejection applies to an external module entity.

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
            )
        elif entity_type == "admission_application" and action in ("approve", "reject"):
            decision = "approved" if action == "approve" else "rejected"
            await AdmissionsService(self._db_manager).decide_application(
                identity=identity,
                tenant_ctx=tenant_context,
                application_id=entity_id,
                payload=ApplicationDecisionRequest(decision=decision, notes=comment),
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
            )
        elif entity_type == "examination" and action == "approve":
            async with self._db_manager.tenant_session(tenant_context) as db:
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
            if cand_ids:
                await ExaminationMarksResultsService(self._db_manager).approve_results(
                    identity=identity,
                    tenant_ctx=tenant_context,
                    examination_id=entity_id,
                    payload=ResultApproveRequest(candidate_ids=cand_ids),
                )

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
        # Step 1: Preflight authorization, assignment, maker-checker, and whether this is
        # the final approval/rejection on an external module entity.
        bridge_info: tuple[str, UUID, bool] | None = None
        async with self._db_manager.tenant_session(tenant_context) as pre_db:
            pre_task = (
                await pre_db.execute(
                    select(WorkflowTask).where(
                        WorkflowTask.tenant_id == tenant_context.tenant_id,
                        WorkflowTask.id == task_id,
                    )
                )
            ).scalar_one_or_none()
            if pre_task is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="WF_TASK_NOT_FOUND",
                    title="Workflow task not found",
                    detail="Workflow task was not found.",
                )
            pre_inst = (
                await pre_db.execute(
                    select(WorkflowInstance).where(
                        WorkflowInstance.tenant_id == tenant_context.tenant_id,
                        WorkflowInstance.id == pre_task.instance_id,
                    )
                )
            ).scalar_one()
            pre_def = (
                await pre_db.execute(
                    select(WorkflowDefinition).where(
                        WorkflowDefinition.tenant_id == tenant_context.tenant_id,
                        WorkflowDefinition.id == pre_inst.definition_id,
                    )
                )
            ).scalar_one()
            if pre_def.require_maker_checker and pre_inst.requester_user_id == identity.user_id:
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="workflow.task.maker_checker_denied",
                    resource_type="workflow_task",
                    resource_id=str(task_id),
                    reason="Maker-checker violation: requester cannot decide their own task.",
                )
            err = self._is_actor_eligible_for_task(identity=identity, task=pre_task, inst=pre_inst)
            if err:
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="workflow.task.act_denied",
                    resource_type="workflow_task",
                    resource_id=str(task_id),
                    reason=err,
                )

            next_step_exists = (
                await pre_db.execute(
                    select(WorkflowStep.id).where(
                        WorkflowStep.tenant_id == tenant_context.tenant_id,
                        WorkflowStep.definition_id == pre_inst.definition_id,
                        WorkflowStep.step_order == pre_task.step_order + 1,
                    )
                )
            ).scalar_one_or_none()
            will_finalize_external = pre_inst.entity_type in (
                "research_proposal",
                "admission_application",
                "fee_payment",
                "examination",
            ) and (
                payload.action == "reject"
                or (payload.action == "approve" and next_step_exists is None)
            )
            if will_finalize_external:
                bridge_info = (pre_inst.entity_type, pre_inst.entity_id, True)

        # Execute authoritative external module action before updating workflow ledger so
        # any domain invariant / trigger failure cleanly aborts before workflow state changes.
        if bridge_info is not None:
            etype, eid, _ = bridge_info
            await self._bridge_external_domain_action(
                tenant_context=tenant_context,
                identity=identity,
                entity_type=etype,
                entity_id=eid,
                action=payload.action,
                comment=payload.comment or payload.reason,
            )

        # Canonical lock order: workflow_instances -> workflow_tasks -> comms_announcements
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

            now = datetime.now(UTC)
            prev_inst_status = inst.status
            prev_task_status = task.status
            task.acted_by_user_id = identity.user_id
            task.acted_at = now
            task.decision_comment = payload.comment
            task.decision_reason = payload.reason

            next_step: WorkflowStep | None = None
            if payload.action == "approve":
                task.status = "approved"
                next_step = (
                    await db.execute(
                        select(WorkflowStep).where(
                            WorkflowStep.tenant_id == tenant_context.tenant_id,
                            WorkflowStep.definition_id == inst.definition_id,
                            WorkflowStep.step_order == task.step_order + 1,
                        )
                    )
                ).scalar_one_or_none()
                if next_step is not None:
                    inst.current_step_order = next_step.step_order
                    inst.updated_by_user_id = identity.user_id
                    hist_event = "approved"
                else:
                    inst.status = "approved"
                    inst.completed_at = now
                    inst.updated_by_user_id = identity.user_id
                    hist_event = "approved"
            elif payload.action == "reject":
                task.status = "rejected"
                inst.status = "rejected"
                inst.completed_at = now
                inst.updated_by_user_id = identity.user_id
                hist_event = "rejected"
            else:
                task.status = "returned"
                inst.status = "returned_for_correction"
                inst.updated_by_user_id = identity.user_id
                hist_event = "returned"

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
                        ann.reviewer_comments = payload.comment or payload.reason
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
                            reason=payload.reason or payload.comment,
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
                        comment=payload.comment,
                        reason=payload.reason,
                        snapshot_json={"task_status": task.status, "step_order": task.step_order},
                    )
                )
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="workflow_task",
                    entity_id=task.id,
                    action=f"workflow_task.{task.status}",
                    actor_user_id=identity.user_id,
                    reason=payload.reason or payload.comment,
                    previous_snapshot={"status": prev_task_status},
                    new_snapshot={"status": task.status},
                )
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="workflow_instance",
                    entity_id=inst.id,
                    action=f"workflow_instance.{hist_event}",
                    actor_user_id=identity.user_id,
                    reason=payload.reason or payload.comment,
                    previous_snapshot={"status": prev_inst_status},
                    new_snapshot={
                        "status": inst.status,
                        "current_step_order": inst.current_step_order,
                    },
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
                        new_snapshot={"status": "pending", "step_order": next_step.step_order},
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
                            comment=f"Advanced to step {next_step.step_order}: {next_step.name}",
                        )
                    )

                await db.flush()

                # Notify requester on outcome or next approver on advancement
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
                        body=f"Step {next_task.step_order} awaiting review for '{inst.title}'.",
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
                raise_cwf_conflict(exc, fallback_detail="Unable to process workflow task action.")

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
            inst.status = "in_progress"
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
                        comment=payload.comment,
                    )
                )
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="workflow_instance",
                    entity_id=inst.id,
                    action="workflow_instance.resubmitted",
                    actor_user_id=identity.user_id,
                    previous_snapshot={"status": "returned_for_correction"},
                    new_snapshot={"status": "in_progress"},
                )
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="workflow_task",
                    entity_id=new_task.id,
                    action="workflow_task.reassigned",
                    actor_user_id=identity.user_id,
                    new_snapshot={"status": "pending", "step_order": new_task.step_order},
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
            prev = inst.status
            now = datetime.now(UTC)
            inst.status = "cancelled"
            inst.completed_at = now
            inst.cancelled_by_user_id = identity.user_id
            inst.cancelled_reason = payload.reason
            inst.updated_by_user_id = identity.user_id

            try:
                for ot in open_tasks:
                    old_ts = ot.status
                    ot.status = "cancelled"
                    ot.decision_reason = payload.reason
                    add_cwf_audit_event(
                        db,
                        tenant_id=tenant_context.tenant_id,
                        entity_type="workflow_task",
                        entity_id=ot.id,
                        action="workflow_task.cancelled",
                        actor_user_id=identity.user_id,
                        reason=payload.reason,
                        previous_snapshot={"status": old_ts},
                        new_snapshot={"status": "cancelled"},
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
                        reason=payload.reason,
                    )
                )
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="workflow_instance",
                    entity_id=inst.id,
                    action="workflow_instance.cancelled",
                    actor_user_id=identity.user_id,
                    reason=payload.reason,
                    previous_snapshot={"status": prev},
                    new_snapshot={"status": "cancelled"},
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
            if task.status != "pending":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="WF_TASK_NOT_PENDING",
                    title="Task cannot be escalated",
                    detail=f"Cannot escalate task in '{task.status}' status.",
                )
            now = datetime.now(UTC)
            task.status = "escalated"
            task.escalated_at = now
            task.escalated_to_role_key = payload.escalate_to_role_key
            task.escalation_reason = payload.reason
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
                    previous_snapshot={"status": "pending"},
                    new_snapshot={
                        "status": "escalated",
                        "escalated_to_role_key": payload.escalate_to_role_key,
                    },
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
