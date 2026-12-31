"""Communication service: announcements, audiences, acknowledgements, inbox & preferences."""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, delete, func, or_, select, text, update
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.security import PermissionScope, UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.access.dependencies import record_authz_denial
from app.modules.access.models import InstitutionalMembership, MembershipRoleAssignment, Role
from app.modules.comms_workflows.helpers import (
    add_cwf_audit_event,
    allocate_cwf_code,
    build_published_audience_sql_filter,
    dispatch_internal_notifications,
    has_cwf_permission,
    raise_cwf_conflict,
    resolve_cwf_scope,
    workflow_instance_audit_snapshot,
    workflow_task_audit_snapshot,
)
from app.modules.comms_workflows.models import (
    CommsAnnouncement,
    CommsAnnouncementAudience,
    CommsAnnouncementRead,
    CommsNotification,
    CommsNotificationPreference,
    WorkflowDefinition,
    WorkflowHistory,
    WorkflowInstance,
    WorkflowStep,
    WorkflowTask,
)
from app.modules.comms_workflows.schemas import (
    AnnouncementAcknowledgeRequest,
    AnnouncementAudienceInput,
    AnnouncementAudienceItem,
    AnnouncementCreateRequest,
    AnnouncementDecisionRequest,
    AnnouncementItem,
    AnnouncementListResponse,
    AnnouncementPublishRequest,
    AnnouncementUpdateRequest,
    AttachmentRefItem,
    NotificationDispatchRequest,
    NotificationDispatchResponse,
    NotificationItem,
    NotificationListResponse,
    NotificationPreferenceResponse,
    NotificationPreferenceUpdateRequest,
)
from app.modules.sis.models import Student, StudentAcademicAssociation


class CommunicationService:
    """Service layer for institutional announcements, read/ack tracking, inbox & preferences."""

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
            code="COMMS_ACCESS_DENIED",
            title="Communication Access Denied",
            detail=reason,
        )

    async def _actor_student_context(
        self, db: AsyncSession, *, tenant_id: UUID, user_id: UUID
    ) -> tuple[tuple[UUID, ...], tuple[UUID, ...]]:
        rows = (
            await db.execute(
                select(
                    StudentAcademicAssociation.department_id,
                    StudentAcademicAssociation.program_id,
                )
                .join(
                    Student,
                    and_(
                        Student.tenant_id == StudentAcademicAssociation.tenant_id,
                        Student.id == StudentAcademicAssociation.student_id,
                    ),
                )
                .where(
                    Student.tenant_id == tenant_id,
                    Student.user_id == user_id,
                    StudentAcademicAssociation.is_primary.is_(True),
                )
            )
        ).all()
        depts = tuple(d for d, _ in rows if d is not None)
        progs = tuple(p for _, p in rows if p is not None)
        return (depts, progs)

    async def _resolve_announcement_recipient_users(
        self,
        db: AsyncSession,
        *,
        ann: CommsAnnouncement,
        audiences: list[CommsAnnouncementAudience],
    ) -> list[UUID]:
        if not audiences:
            if ann.audience_scope == "institution":
                rows = (
                    (
                        await db.execute(
                            select(InstitutionalMembership.user_id).where(
                                InstitutionalMembership.tenant_id == ann.tenant_id,
                                InstitutionalMembership.status == "active",
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                return list(rows)
            if ann.audience_scope == "department" and ann.department_id is not None:
                return await self._users_for_department(
                    db, tenant_id=ann.tenant_id, department_id=ann.department_id
                )
            if ann.audience_scope == "program" and ann.program_id is not None:
                return await self._users_for_program(
                    db, tenant_id=ann.tenant_id, program_id=ann.program_id
                )
            return []

        collected: list[UUID] = []
        for aud in audiences:
            if aud.target_type == "all_institution":
                rows = (
                    (
                        await db.execute(
                            select(InstitutionalMembership.user_id).where(
                                InstitutionalMembership.tenant_id == ann.tenant_id,
                                InstitutionalMembership.status == "active",
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                collected.extend(rows)
            elif aud.target_type == "department" and aud.department_id is not None:
                collected.extend(
                    await self._users_for_department(
                        db, tenant_id=ann.tenant_id, department_id=aud.department_id
                    )
                )
            elif aud.target_type == "program" and aud.program_id is not None:
                collected.extend(
                    await self._users_for_program(
                        db, tenant_id=ann.tenant_id, program_id=aud.program_id
                    )
                )
            elif aud.target_type == "role" and aud.role_key is not None:
                rows = (
                    (
                        await db.execute(
                            select(InstitutionalMembership.user_id)
                            .join(
                                MembershipRoleAssignment,
                                and_(
                                    MembershipRoleAssignment.tenant_id
                                    == InstitutionalMembership.tenant_id,
                                    MembershipRoleAssignment.membership_id
                                    == InstitutionalMembership.id,
                                ),
                            )
                            .join(Role, Role.id == MembershipRoleAssignment.role_id)
                            .where(
                                InstitutionalMembership.tenant_id == ann.tenant_id,
                                InstitutionalMembership.status == "active",
                                Role.key == aud.role_key,
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                collected.extend(rows)
        return list(dict.fromkeys(collected))

    async def _users_for_department(
        self, db: AsyncSession, *, tenant_id: UUID, department_id: UUID
    ) -> list[UUID]:
        staff_q = (
            select(InstitutionalMembership.user_id)
            .join(
                MembershipRoleAssignment,
                and_(
                    MembershipRoleAssignment.tenant_id == InstitutionalMembership.tenant_id,
                    MembershipRoleAssignment.membership_id == InstitutionalMembership.id,
                ),
            )
            .where(
                InstitutionalMembership.tenant_id == tenant_id,
                InstitutionalMembership.status == "active",
                MembershipRoleAssignment.scope_type == PermissionScope.DEPARTMENT.value,
                MembershipRoleAssignment.scope_id == department_id,
            )
        )
        stu_q = (
            select(Student.user_id)
            .join(
                StudentAcademicAssociation,
                and_(
                    StudentAcademicAssociation.tenant_id == Student.tenant_id,
                    StudentAcademicAssociation.student_id == Student.id,
                ),
            )
            .where(
                Student.tenant_id == tenant_id,
                Student.user_id.is_not(None),
                StudentAcademicAssociation.is_primary.is_(True),
                StudentAcademicAssociation.department_id == department_id,
            )
        )
        staff_ids = (await db.execute(staff_q)).scalars().all()
        stu_ids = [uid for uid in (await db.execute(stu_q)).scalars().all() if uid is not None]
        return list(dict.fromkeys([*staff_ids, *stu_ids]))

    async def _users_for_program(
        self, db: AsyncSession, *, tenant_id: UUID, program_id: UUID
    ) -> list[UUID]:
        stu_q = (
            select(Student.user_id)
            .join(
                StudentAcademicAssociation,
                and_(
                    StudentAcademicAssociation.tenant_id == Student.tenant_id,
                    StudentAcademicAssociation.student_id == Student.id,
                ),
            )
            .where(
                Student.tenant_id == tenant_id,
                Student.user_id.is_not(None),
                StudentAcademicAssociation.is_primary.is_(True),
                StudentAcademicAssociation.program_id == program_id,
            )
        )
        return [uid for uid in (await db.execute(stu_q)).scalars().all() if uid is not None]

    def _validate_staff_audience_scope(
        self,
        *,
        identity: UserIdentity,
        permission: str,
        audience_scope: str,
        department_id: UUID | None,
        audiences: list[AnnouncementAudienceInput],
    ) -> str | None:
        _, inst_wide, dept_ids = resolve_cwf_scope(identity, permission)
        if inst_wide:
            return None
        if not dept_ids:
            return f"Actor lacks '{permission}' for this announcement."
        if audience_scope == "institution":
            return (
                "Department-scoped staff cannot create or publish institution-wide announcements."
            )
        if audience_scope == "department" and (
            department_id is None or department_id not in dept_ids
        ):
            return "Announcement department must belong to actor's assigned department scope."
        if department_id is not None and department_id not in dept_ids:
            return "Announcement department must belong to actor's assigned department scope."
        if audience_scope in ("role", "program") and (
            department_id is None or department_id not in dept_ids
        ):
            return "Department-scoped staff must anchor targeted announcements to their department."
        for aud in audiences:
            if aud.target_type == "all_institution":
                return "Department-scoped staff cannot target all_institution audience."
            if aud.target_type == "department" and aud.department_id not in dept_ids:
                return "Targeted department must belong to actor's assigned department scope."
        return None

    async def _build_announcement_item(
        self,
        db: AsyncSession,
        *,
        ann: CommsAnnouncement,
        identity: UserIdentity,
    ) -> AnnouncementItem:
        if sa_inspect(ann).expired_attributes:
            await db.refresh(ann)
        auds = (
            (
                await db.execute(
                    select(CommsAnnouncementAudience)
                    .where(
                        CommsAnnouncementAudience.tenant_id == ann.tenant_id,
                        CommsAnnouncementAudience.announcement_id == ann.id,
                    )
                    .order_by(CommsAnnouncementAudience.created_at)
                )
            )
            .scalars()
            .all()
        )

        my_read = (
            await db.execute(
                select(CommsAnnouncementRead).where(
                    CommsAnnouncementRead.tenant_id == ann.tenant_id,
                    CommsAnnouncementRead.announcement_id == ann.id,
                    CommsAnnouncementRead.user_id == identity.user_id,
                )
            )
        ).scalar_one_or_none()

        is_staff_viewer = has_cwf_permission(
            identity, "comms.announcement.manage", ann.department_id
        ) or has_cwf_permission(identity, "comms.announcement.publish", ann.department_id)

        read_count = 0
        ack_count = 0
        if is_staff_viewer:
            read_count = int(
                (
                    await db.execute(
                        select(func.count(CommsAnnouncementRead.id)).where(
                            CommsAnnouncementRead.tenant_id == ann.tenant_id,
                            CommsAnnouncementRead.announcement_id == ann.id,
                        )
                    )
                ).scalar_one()
            )
            ack_count = int(
                (
                    await db.execute(
                        select(func.count(CommsAnnouncementRead.id)).where(
                            CommsAnnouncementRead.tenant_id == ann.tenant_id,
                            CommsAnnouncementRead.announcement_id == ann.id,
                            CommsAnnouncementRead.acknowledged_at.is_not(None),
                        )
                    )
                ).scalar_one()
            )

        return AnnouncementItem(
            id=ann.id,
            tenant_id=ann.tenant_id,
            announcement_code=ann.announcement_code,
            title=ann.title,
            summary=ann.summary,
            body=ann.body,
            internal_notes=ann.internal_notes if is_staff_viewer else None,
            reviewer_comments=ann.reviewer_comments if is_staff_viewer else None,
            category=ann.category,  # type: ignore[arg-type]
            priority=ann.priority,  # type: ignore[arg-type]
            audience_scope=ann.audience_scope,  # type: ignore[arg-type]
            department_id=ann.department_id,
            academic_year_id=ann.academic_year_id,
            academic_term_id=ann.academic_term_id,
            program_id=ann.program_id,
            status=ann.status,  # type: ignore[arg-type]
            requires_approval=ann.requires_approval,
            requires_acknowledgement=ann.requires_acknowledgement,
            is_mandatory=ann.is_mandatory,
            attachment_refs=[AttachmentRefItem(**r) for r in (ann.attachment_refs_json or [])],
            publish_at=ann.publish_at,
            starts_at=ann.starts_at,
            expires_at=ann.expires_at,
            submitted_by_user_id=ann.submitted_by_user_id if is_staff_viewer else None,
            approved_by_user_id=ann.approved_by_user_id if is_staff_viewer else None,
            approved_at=ann.approved_at if is_staff_viewer else None,
            published_by_user_id=ann.published_by_user_id if is_staff_viewer else None,
            published_at=ann.published_at,
            archived_at=ann.archived_at,
            workflow_instance_id=ann.workflow_instance_id if is_staff_viewer else None,
            audiences=[AnnouncementAudienceItem.model_validate(a) for a in auds],
            my_read_at=my_read.read_at if my_read else None,
            my_acknowledged_at=my_read.acknowledged_at if my_read else None,
            read_count=read_count,
            acknowledged_count=ack_count,
            created_at=ann.created_at,
            updated_at=ann.updated_at,
        )

    def _announcement_visibility_clause(
        self,
        *,
        tenant_id: UUID,
        identity: UserIdentity,
        student_dept_ids: tuple[UUID, ...],
        student_prog_ids: tuple[UUID, ...],
    ) -> object:
        now = datetime.now(UTC)
        _, manage_inst, manage_depts = resolve_cwf_scope(identity, "comms.announcement.manage")
        _, pub_inst, pub_depts = resolve_cwf_scope(identity, "comms.announcement.publish")
        staff_inst = manage_inst or pub_inst
        staff_depts = set(manage_depts) | set(pub_depts)

        published_targeted = and_(
            CommsAnnouncement.status == "published",
            or_(CommsAnnouncement.starts_at.is_(None), CommsAnnouncement.starts_at <= now),
            or_(CommsAnnouncement.expires_at.is_(None), CommsAnnouncement.expires_at > now),
            build_published_audience_sql_filter(
                tenant_id=tenant_id,
                identity=identity,
                student_dept_ids=student_dept_ids,
                student_prog_ids=student_prog_ids,
            ),
        )

        if staff_inst:
            return text("true")
        if staff_depts:
            return or_(
                published_targeted,
                CommsAnnouncement.department_id.in_(staff_depts),
            )
        return published_targeted

    async def list_announcements(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        status_filter: str | None = None,
        category: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> AnnouncementListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            stu_depts, stu_progs = await self._actor_student_context(
                db, tenant_id=tenant_context.tenant_id, user_id=identity.user_id
            )
            vis_clause = self._announcement_visibility_clause(
                tenant_id=tenant_context.tenant_id,
                identity=identity,
                student_dept_ids=stu_depts,
                student_prog_ids=stu_progs,
            )
            filters = [CommsAnnouncement.tenant_id == tenant_context.tenant_id, vis_clause]
            if status_filter:
                filters.append(CommsAnnouncement.status == status_filter)
            if category:
                filters.append(CommsAnnouncement.category == category)

            total = int(
                (
                    await db.execute(select(func.count(CommsAnnouncement.id)).where(*filters))
                ).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        select(CommsAnnouncement)
                        .where(*filters)
                        .order_by(
                            CommsAnnouncement.published_at.desc().nullslast(),
                            CommsAnnouncement.created_at.desc(),
                        )
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )

            items = [
                await self._build_announcement_item(db, ann=row, identity=identity) for row in rows
            ]
            return AnnouncementListResponse(items=items, total=total, limit=limit, offset=offset)

    async def get_announcement_detail(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        announcement_id: UUID,
    ) -> AnnouncementItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            stu_depts, stu_progs = await self._actor_student_context(
                db, tenant_id=tenant_context.tenant_id, user_id=identity.user_id
            )
            vis_clause = self._announcement_visibility_clause(
                tenant_id=tenant_context.tenant_id,
                identity=identity,
                student_dept_ids=stu_depts,
                student_prog_ids=stu_progs,
            )
            ann = (
                await db.execute(
                    select(CommsAnnouncement).where(
                        CommsAnnouncement.tenant_id == tenant_context.tenant_id,
                        CommsAnnouncement.id == announcement_id,
                    )
                )
            ).scalar_one_or_none()
            if ann is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="COMMS_ANNOUNCEMENT_NOT_FOUND",
                    title="Announcement not found",
                    detail="Announcement was not found.",
                )

            visible = (
                await db.execute(
                    select(CommsAnnouncement.id).where(
                        CommsAnnouncement.tenant_id == tenant_context.tenant_id,
                        CommsAnnouncement.id == announcement_id,
                        vis_clause,
                    )
                )
            ).scalar_one_or_none()
            if visible is None:
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="comms.announcement.view",
                    resource_type="announcement",
                    resource_id=str(announcement_id),
                    reason="Announcement is not targeted to your authorized audience or scope.",
                )

            return await self._build_announcement_item(db, ann=ann, identity=identity)

    async def create_announcement(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: AnnouncementCreateRequest,
    ) -> AnnouncementItem:
        err = self._validate_staff_audience_scope(
            identity=identity,
            permission="comms.announcement.manage",
            audience_scope=payload.audience_scope,
            department_id=payload.department_id,
            audiences=payload.audiences,
        )
        if err:
            await self._deny(
                identity=identity,
                tenant_id=tenant_context.tenant_id,
                action="comms.announcement.create",
                resource_type="announcement",
                resource_id=None,
                reason=err,
            )
        if payload.audiences and not has_cwf_permission(
            identity, "comms.announcement.audience.manage", payload.department_id
        ):
            await self._deny(
                identity=identity,
                tenant_id=tenant_context.tenant_id,
                action="comms.announcement.audience.manage",
                resource_type="announcement_audience",
                resource_id=None,
                reason="Missing comms.announcement.audience.manage permission.",
            )

        async with self._db_manager.tenant_session(tenant_context) as db:
            code = await allocate_cwf_code(
                db, tenant_id=tenant_context.tenant_id, counter_type="announcement", prefix="ANN"
            )
            ann = CommsAnnouncement(
                tenant_id=tenant_context.tenant_id,
                announcement_code=code,
                title=payload.title,
                summary=payload.summary,
                body=payload.body,
                internal_notes=payload.internal_notes,
                category=payload.category,
                priority=payload.priority,
                audience_scope=payload.audience_scope,
                department_id=payload.department_id,
                academic_year_id=payload.academic_year_id,
                academic_term_id=payload.academic_term_id,
                program_id=payload.program_id,
                status="draft",
                requires_approval=payload.requires_approval,
                requires_acknowledgement=payload.requires_acknowledgement,
                is_mandatory=payload.is_mandatory,
                attachment_refs_json=[r.model_dump(mode="json") for r in payload.attachment_refs],
                starts_at=payload.starts_at,
                expires_at=payload.expires_at,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(ann)
            try:
                await db.flush()
                for aud in payload.audiences:
                    db.add(
                        CommsAnnouncementAudience(
                            tenant_id=tenant_context.tenant_id,
                            announcement_id=ann.id,
                            target_type=aud.target_type,
                            department_id=aud.department_id,
                            role_key=aud.role_key,
                            program_id=aud.program_id,
                            created_by_user_id=identity.user_id,
                        )
                    )
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="announcement",
                    entity_id=ann.id,
                    action="announcement.created",
                    actor_user_id=identity.user_id,
                    new_snapshot={"status": ann.status, "audience_scope": ann.audience_scope},
                )
                await db.flush()
                return await self._build_announcement_item(db, ann=ann, identity=identity)
            except DBAPIError as exc:
                raise_cwf_conflict(exc, fallback_detail="Unable to create announcement.")

    async def update_announcement(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        announcement_id: UUID,
        payload: AnnouncementUpdateRequest,
    ) -> AnnouncementItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            ann = (
                await db.execute(
                    select(CommsAnnouncement)
                    .where(
                        CommsAnnouncement.tenant_id == tenant_context.tenant_id,
                        CommsAnnouncement.id == announcement_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if ann is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="COMMS_ANNOUNCEMENT_NOT_FOUND",
                    title="Announcement not found",
                    detail="Announcement was not found.",
                )
            if ann.status not in ("draft", "rejected"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="COMMS_ANNOUNCEMENT_NOT_EDITABLE",
                    title="Announcement not editable",
                    detail=f"Cannot edit announcement in '{ann.status}' status.",
                )
            next_scope = payload.audience_scope or ann.audience_scope
            next_dept = (
                payload.department_id if payload.department_id is not None else ann.department_id
            )
            err = self._validate_staff_audience_scope(
                identity=identity,
                permission="comms.announcement.manage",
                audience_scope=next_scope,
                department_id=next_dept,
                audiences=payload.audiences or [],
            )
            if err:
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="comms.announcement.update",
                    resource_type="announcement",
                    resource_id=str(ann.id),
                    reason=err,
                )

            prev_status = ann.status
            for field in (
                "title",
                "summary",
                "body",
                "internal_notes",
                "category",
                "priority",
                "audience_scope",
                "department_id",
                "academic_year_id",
                "academic_term_id",
                "program_id",
                "requires_approval",
                "requires_acknowledgement",
                "is_mandatory",
                "starts_at",
                "expires_at",
            ):
                val = getattr(payload, field)
                if val is not None:
                    setattr(ann, field, val)
            if payload.attachment_refs is not None:
                ann.attachment_refs_json = [
                    r.model_dump(mode="json") for r in payload.attachment_refs
                ]
            if ann.status == "rejected":
                ann.status = "draft"
            ann.updated_by_user_id = identity.user_id

            try:
                if payload.audiences is not None:
                    if not has_cwf_permission(
                        identity, "comms.announcement.audience.manage", ann.department_id
                    ):
                        await self._deny(
                            identity=identity,
                            tenant_id=tenant_context.tenant_id,
                            action="comms.announcement.audience.manage",
                            resource_type="announcement_audience",
                            resource_id=str(ann.id),
                            reason="Missing comms.announcement.audience.manage permission.",
                        )
                    await db.execute(
                        delete(CommsAnnouncementAudience).where(
                            CommsAnnouncementAudience.tenant_id == tenant_context.tenant_id,
                            CommsAnnouncementAudience.announcement_id == ann.id,
                        )
                    )
                    for aud in payload.audiences:
                        db.add(
                            CommsAnnouncementAudience(
                                tenant_id=tenant_context.tenant_id,
                                announcement_id=ann.id,
                                target_type=aud.target_type,
                                department_id=aud.department_id,
                                role_key=aud.role_key,
                                program_id=aud.program_id,
                                created_by_user_id=identity.user_id,
                            )
                        )
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="announcement",
                    entity_id=ann.id,
                    action="announcement.updated",
                    actor_user_id=identity.user_id,
                    previous_snapshot={"status": prev_status},
                    new_snapshot={"status": ann.status, "audience_scope": ann.audience_scope},
                )
                await db.flush()
                return await self._build_announcement_item(db, ann=ann, identity=identity)
            except DBAPIError as exc:
                raise_cwf_conflict(exc, fallback_detail="Unable to update announcement.")

    async def submit_for_approval(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        announcement_id: UUID,
        comment: str | None = None,
    ) -> AnnouncementItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            ann = (
                await db.execute(
                    select(CommsAnnouncement)
                    .where(
                        CommsAnnouncement.tenant_id == tenant_context.tenant_id,
                        CommsAnnouncement.id == announcement_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if ann is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="COMMS_ANNOUNCEMENT_NOT_FOUND",
                    title="Announcement not found",
                    detail="Announcement was not found.",
                )
            if not has_cwf_permission(identity, "comms.announcement.manage", ann.department_id):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="comms.announcement.submit",
                    resource_type="announcement",
                    resource_id=str(ann.id),
                    reason="Missing comms.announcement.manage for announcement.",
                )
            if ann.status != "draft":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="COMMS_INVALID_TRANSITION",
                    title="Invalid announcement transition",
                    detail=f"Cannot submit announcement in '{ann.status}' status.",
                )

            ann.status = "pending_approval"
            ann.requires_approval = True
            ann.submitted_by_user_id = identity.user_id
            ann.updated_by_user_id = identity.user_id

            # If an active announcement workflow definition exists, automatically start
            # a linked workflow instance & step-1 approval task inside the same transaction!
            active_def = (
                await db.execute(
                    select(WorkflowDefinition)
                    .where(
                        WorkflowDefinition.tenant_id == tenant_context.tenant_id,
                        WorkflowDefinition.target_domain == "announcement",
                        WorkflowDefinition.status == "active",
                    )
                    .order_by(WorkflowDefinition.version_number.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()

            try:
                if active_def is not None and identity.membership_id is not None:
                    first_step = (
                        await db.execute(
                            select(WorkflowStep)
                            .where(
                                WorkflowStep.tenant_id == tenant_context.tenant_id,
                                WorkflowStep.definition_id == active_def.id,
                                WorkflowStep.step_order == 1,
                            )
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    if first_step is not None:
                        wf_code = await allocate_cwf_code(
                            db,
                            tenant_id=tenant_context.tenant_id,
                            counter_type="workflow_instance",
                            prefix="WFI",
                        )
                        clean_comment = (comment or "").strip() or None
                        ann_start_reason = clean_comment[:255] if clean_comment else None
                        wf_inst = WorkflowInstance(
                            tenant_id=tenant_context.tenant_id,
                            instance_code=wf_code,
                            definition_id=active_def.id,
                            definition_version=active_def.version_number,
                            target_domain="announcement",
                            entity_type="comms_announcement",
                            entity_id=ann.id,
                            department_id=ann.department_id,
                            title=f"Approve Announcement: {ann.title}"[:240],
                            summary=clean_comment,
                            status="in_progress",
                            current_step_order=1,
                            requester_user_id=identity.user_id,
                            requester_membership_id=identity.membership_id,
                            updated_by_user_id=identity.user_id,
                            status_reason=ann_start_reason,
                            domain_action_status="not_required",
                            domain_action_attempt_count=0,
                        )
                        db.add(wf_inst)
                        await db.flush()
                        ann.workflow_instance_id = wf_inst.id
                        wf_task = WorkflowTask(
                            tenant_id=tenant_context.tenant_id,
                            instance_id=wf_inst.id,
                            step_id=first_step.id,
                            step_order=1,
                            assignment_type=first_step.assignment_type,
                            assigned_role_key=first_step.assigned_role_key,
                            assigned_department_id=first_step.assigned_department_id
                            or ann.department_id,
                            assigned_user_id=first_step.assigned_user_id,
                            required_domain_permission=first_step.required_domain_permission
                            or "comms.announcement.publish",
                            status="pending",
                            created_by_user_id=identity.user_id,
                            updated_by_user_id=identity.user_id,
                        )
                        db.add(wf_task)
                        await db.flush()
                        db.add(
                            WorkflowHistory(
                                tenant_id=tenant_context.tenant_id,
                                instance_id=wf_inst.id,
                                task_id=wf_task.id,
                                event_type="started",
                                from_status=None,
                                to_status="in_progress",
                                step_order=1,
                                actor_user_id=identity.user_id,
                                comment=clean_comment,
                                reason=ann_start_reason,
                                snapshot_json={"announcement_id": str(ann.id)},
                            )
                        )
                        add_cwf_audit_event(
                            db,
                            tenant_id=tenant_context.tenant_id,
                            entity_type="workflow_instance",
                            entity_id=wf_inst.id,
                            action="workflow_instance.started",
                            actor_user_id=identity.user_id,
                            reason=ann_start_reason,
                            new_snapshot=workflow_instance_audit_snapshot(wf_inst),
                        )
                        add_cwf_audit_event(
                            db,
                            tenant_id=tenant_context.tenant_id,
                            entity_type="workflow_task",
                            entity_id=wf_task.id,
                            action="workflow_task.assigned",
                            actor_user_id=identity.user_id,
                            new_snapshot=workflow_task_audit_snapshot(wf_task),
                        )
                        await db.flush()
                        from app.modules.comms_workflows.helpers import (
                            resolve_eligible_role_users,
                        )

                        if wf_task.assignment_type == "specific_user" and wf_task.assigned_user_id:
                            recs = [wf_task.assigned_user_id]
                        elif wf_task.assigned_role_key:
                            recs = await resolve_eligible_role_users(
                                db,
                                tenant_id=tenant_context.tenant_id,
                                role_key=wf_task.assigned_role_key,
                                department_id=wf_task.assigned_department_id,
                            )
                        else:
                            recs = []
                        recs = [uid for uid in recs if uid != identity.user_id]
                        await dispatch_internal_notifications(
                            db,
                            tenant_id=tenant_context.tenant_id,
                            recipient_user_ids=recs,
                            category="workflow_task",
                            priority="normal",
                            is_mandatory=False,
                            title=f"Announcement Approval Needed [{ann.announcement_code}]",
                            body=f"Announcement '{ann.title}' submitted for approval.",
                            entity_type="workflow_task",
                            entity_id=wf_task.id,
                            action_url="/workspace/communications",
                            dedupe_key=f"wf_task:{wf_task.id}",
                            source_event_type="workflow.task.assigned",
                            actor_user_id=identity.user_id,
                        )

                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="announcement",
                    entity_id=ann.id,
                    action="announcement.submitted",
                    actor_user_id=identity.user_id,
                    reason=comment,
                    previous_snapshot={"status": "draft"},
                    new_snapshot={"status": "pending_approval"},
                )
                await db.flush()
                return await self._build_announcement_item(db, ann=ann, identity=identity)
            except DBAPIError as exc:
                raise_cwf_conflict(exc, fallback_detail="Unable to submit announcement.")

    async def decide_announcement(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        announcement_id: UUID,
        payload: AnnouncementDecisionRequest,
    ) -> AnnouncementItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            ann = (
                await db.execute(
                    select(CommsAnnouncement)
                    .where(
                        CommsAnnouncement.tenant_id == tenant_context.tenant_id,
                        CommsAnnouncement.id == announcement_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if ann is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="COMMS_ANNOUNCEMENT_NOT_FOUND",
                    title="Announcement not found",
                    detail="Announcement was not found.",
                )
            if not has_cwf_permission(identity, "comms.announcement.publish", ann.department_id):
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="comms.announcement.decide",
                    resource_type="announcement",
                    resource_id=str(ann.id),
                    reason="Missing comms.announcement.publish permission.",
                )
            err = self._validate_staff_audience_scope(
                identity=identity,
                permission="comms.announcement.publish",
                audience_scope=ann.audience_scope,
                department_id=ann.department_id,
                audiences=[],
            )
            if err:
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="comms.announcement.decide",
                    resource_type="announcement",
                    resource_id=str(ann.id),
                    reason=err,
                )
            if ann.status != "pending_approval":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="COMMS_INVALID_TRANSITION",
                    title="Invalid announcement transition",
                    detail=f"Announcement is '{ann.status}', expected 'pending_approval'.",
                )
            if ann.submitted_by_user_id == identity.user_id:
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="comms.announcement.decide_self_denied",
                    resource_type="announcement",
                    resource_id=str(ann.id),
                    reason=(
                        "Maker-checker violation: submitter cannot approve their own announcement."
                    ),
                )

            now = datetime.now(UTC)
            ann.status = payload.decision
            ann.reviewer_comments = payload.reviewer_comments
            ann.updated_by_user_id = identity.user_id
            if payload.decision == "approved":
                ann.approved_by_user_id = identity.user_id
                ann.approved_at = now

            try:
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="announcement",
                    entity_id=ann.id,
                    action=f"announcement.{payload.decision}",
                    actor_user_id=identity.user_id,
                    reason=payload.reviewer_comments,
                    previous_snapshot={"status": "pending_approval"},
                    new_snapshot={"status": ann.status},
                )
                await db.flush()
                return await self._build_announcement_item(db, ann=ann, identity=identity)
            except DBAPIError as exc:
                raise_cwf_conflict(exc, fallback_detail="Unable to decide announcement.")

    async def publish_announcement(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        announcement_id: UUID,
        payload: AnnouncementPublishRequest,
    ) -> AnnouncementItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            ann = (
                await db.execute(
                    select(CommsAnnouncement)
                    .where(
                        CommsAnnouncement.tenant_id == tenant_context.tenant_id,
                        CommsAnnouncement.id == announcement_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if ann is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="COMMS_ANNOUNCEMENT_NOT_FOUND",
                    title="Announcement not found",
                    detail="Announcement was not found.",
                )
            err = self._validate_staff_audience_scope(
                identity=identity,
                permission="comms.announcement.publish",
                audience_scope=ann.audience_scope,
                department_id=ann.department_id,
                audiences=[],
            )
            if err:
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="comms.announcement.publish",
                    resource_type="announcement",
                    resource_id=str(ann.id),
                    reason=err,
                )

            if ann.requires_approval and ann.status not in ("approved", "scheduled"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="COMMS_APPROVAL_REQUIRED",
                    title="Approval required before publishing",
                    detail=(
                        "Announcement requires approval before it can be scheduled or published."
                    ),
                )
            if not ann.requires_approval and ann.status not in (
                "draft",
                "approved",
                "scheduled",
            ):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="COMMS_INVALID_TRANSITION",
                    title="Invalid announcement transition",
                    detail=f"Cannot publish announcement in '{ann.status}' status.",
                )

            now = datetime.now(UTC)
            prev_status = ann.status
            if payload.publish_at is not None and payload.publish_at > now:
                ann.status = "scheduled"
                ann.publish_at = payload.publish_at
            else:
                ann.status = "published"
                ann.publish_at = payload.publish_at or now
                ann.published_by_user_id = identity.user_id
                ann.published_at = now
                if ann.starts_at is None:
                    ann.starts_at = now
            ann.updated_by_user_id = identity.user_id

            try:
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="announcement",
                    entity_id=ann.id,
                    action=f"announcement.{ann.status}",
                    actor_user_id=identity.user_id,
                    previous_snapshot={"status": prev_status},
                    new_snapshot={"status": ann.status},
                )
                await db.flush()

                if ann.status == "published" and payload.dispatch_notifications:
                    auds = list(
                        (
                            await db.execute(
                                select(CommsAnnouncementAudience).where(
                                    CommsAnnouncementAudience.tenant_id == tenant_context.tenant_id,
                                    CommsAnnouncementAudience.announcement_id == ann.id,
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    uids = await self._resolve_announcement_recipient_users(
                        db, ann=ann, audiences=auds
                    )
                    await dispatch_internal_notifications(
                        db,
                        tenant_id=tenant_context.tenant_id,
                        recipient_user_ids=uids,
                        category="announcement",
                        priority=ann.priority,
                        is_mandatory=ann.is_mandatory,
                        title=f"[{ann.announcement_code}] {ann.title}"[:200],
                        body=ann.summary or ann.body[:300],
                        entity_type="comms_announcement",
                        entity_id=ann.id,
                        action_url="/workspace/communications",
                        dedupe_key=f"ann_pub:{ann.id}",
                        source_event_type="comms.announcement.published",
                        actor_user_id=identity.user_id,
                    )
                return await self._build_announcement_item(db, ann=ann, identity=identity)
            except DBAPIError as exc:
                raise_cwf_conflict(exc, fallback_detail="Unable to publish announcement.")

    async def archive_announcement(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        announcement_id: UUID,
        reason: str | None = None,
    ) -> AnnouncementItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            ann = (
                await db.execute(
                    select(CommsAnnouncement)
                    .where(
                        CommsAnnouncement.tenant_id == tenant_context.tenant_id,
                        CommsAnnouncement.id == announcement_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if ann is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="COMMS_ANNOUNCEMENT_NOT_FOUND",
                    title="Announcement not found",
                    detail="Announcement was not found.",
                )
            err = self._validate_staff_audience_scope(
                identity=identity,
                permission="comms.announcement.publish",
                audience_scope=ann.audience_scope,
                department_id=ann.department_id,
                audiences=[],
            )
            if err:
                await self._deny(
                    identity=identity,
                    tenant_id=tenant_context.tenant_id,
                    action="comms.announcement.archive",
                    resource_type="announcement",
                    resource_id=str(ann.id),
                    reason=err,
                )
            if ann.status == "archived":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="COMMS_ALREADY_ARCHIVED",
                    title="Announcement already archived",
                    detail="Announcement is already archived.",
                )

            prev = ann.status
            ann.status = "archived"
            ann.archived_by_user_id = identity.user_id
            ann.archived_at = datetime.now(UTC)
            ann.updated_by_user_id = identity.user_id
            try:
                add_cwf_audit_event(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="announcement",
                    entity_id=ann.id,
                    action="announcement.archived",
                    actor_user_id=identity.user_id,
                    reason=reason,
                    previous_snapshot={"status": prev},
                    new_snapshot={"status": "archived"},
                )
                await db.flush()
                return await self._build_announcement_item(db, ann=ann, identity=identity)
            except DBAPIError as exc:
                raise_cwf_conflict(exc, fallback_detail="Unable to archive announcement.")

    async def acknowledge_announcement(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        announcement_id: UUID,
        payload: AnnouncementAcknowledgeRequest,
        mark_ack: bool = True,
    ) -> AnnouncementItem:
        # Enforce exact same audience visibility before recording read/ack!
        await self.get_announcement_detail(
            tenant_context=tenant_context,
            identity=identity,
            announcement_id=announcement_id,
        )
        if identity.membership_id is None:
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="MEMBERSHIP_REQUIRED",
                title="Membership required",
                detail="Active institutional membership is required.",
            )

        async with self._db_manager.tenant_session(tenant_context) as db:
            ann = (
                await db.execute(
                    select(CommsAnnouncement).where(
                        CommsAnnouncement.tenant_id == tenant_context.tenant_id,
                        CommsAnnouncement.id == announcement_id,
                    )
                )
            ).scalar_one()
            if ann.status != "published":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="COMMS_ANNOUNCEMENT_NOT_PUBLISHED",
                    title="Announcement not published",
                    detail="Only published announcements can be marked read or acknowledged.",
                )

            now = datetime.now(UTC)
            existing = (
                await db.execute(
                    select(CommsAnnouncementRead)
                    .where(
                        CommsAnnouncementRead.tenant_id == tenant_context.tenant_id,
                        CommsAnnouncementRead.announcement_id == announcement_id,
                        CommsAnnouncementRead.user_id == identity.user_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if existing is None:
                stmt = pg_insert(CommsAnnouncementRead).values(
                    tenant_id=tenant_context.tenant_id,
                    announcement_id=announcement_id,
                    user_id=identity.user_id,
                    membership_id=identity.membership_id,
                    read_at=now,
                    acknowledged_at=now if mark_ack else None,
                    acknowledgement_note=payload.acknowledgement_note if mark_ack else None,
                )
                stmt = stmt.on_conflict_do_nothing(
                    index_elements=["tenant_id", "announcement_id", "user_id"]
                )
                await db.execute(stmt)
            elif mark_ack and existing.acknowledged_at is None:
                existing.acknowledged_at = now
                existing.acknowledgement_note = payload.acknowledgement_note

            await db.flush()
            return await self._build_announcement_item(db, ann=ann, identity=identity)

    async def list_notifications(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        status_filter: str | None = None,
        category: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> NotificationListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            base = [
                CommsNotification.tenant_id == tenant_context.tenant_id,
                CommsNotification.recipient_user_id == identity.user_id,
            ]
            unread_count = int(
                (
                    await db.execute(
                        select(func.count(CommsNotification.id)).where(
                            *base, CommsNotification.status == "unread"
                        )
                    )
                ).scalar_one()
            )
            filters = list(base)
            if status_filter:
                filters.append(CommsNotification.status == status_filter)
            if category:
                filters.append(CommsNotification.category == category)

            total = int(
                (
                    await db.execute(select(func.count(CommsNotification.id)).where(*filters))
                ).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        select(CommsNotification)
                        .where(*filters)
                        .order_by(CommsNotification.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            return NotificationListResponse(
                items=[NotificationItem.model_validate(r) for r in rows],
                total=total,
                unread_count=unread_count,
                limit=limit,
                offset=offset,
            )

    async def mark_notification_read(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        notification_id: UUID,
    ) -> NotificationItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            notif = (
                await db.execute(
                    select(CommsNotification)
                    .where(
                        CommsNotification.tenant_id == tenant_context.tenant_id,
                        CommsNotification.id == notification_id,
                        CommsNotification.recipient_user_id == identity.user_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if notif is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="COMMS_NOTIFICATION_NOT_FOUND",
                    title="Notification not found",
                    detail="Notification was not found in your inbox.",
                )
            if notif.status == "unread":
                notif.status = "read"
                notif.read_at = datetime.now(UTC)
                await db.flush()
            return NotificationItem.model_validate(notif)

    async def mark_all_notifications_read(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
    ) -> int:
        async with self._db_manager.tenant_session(tenant_context) as db:
            now = datetime.now(UTC)
            res = await db.execute(
                update(CommsNotification)
                .where(
                    CommsNotification.tenant_id == tenant_context.tenant_id,
                    CommsNotification.recipient_user_id == identity.user_id,
                    CommsNotification.status == "unread",
                )
                .values(status="read", read_at=now)
                .returning(CommsNotification.id)
            )
            return len(res.all())

    async def get_preferences(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
    ) -> NotificationPreferenceResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            pref = (
                await db.execute(
                    select(CommsNotificationPreference).where(
                        CommsNotificationPreference.tenant_id == tenant_context.tenant_id,
                        CommsNotificationPreference.user_id == identity.user_id,
                    )
                )
            ).scalar_one_or_none()
            if pref is None:
                return NotificationPreferenceResponse(
                    tenant_id=tenant_context.tenant_id,
                    user_id=identity.user_id,
                )
            return NotificationPreferenceResponse.model_validate(pref)

    async def update_preferences(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: NotificationPreferenceUpdateRequest,
    ) -> NotificationPreferenceResponse:
        if identity.membership_id is None:
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="MEMBERSHIP_REQUIRED",
                title="Membership required",
                detail="Active institutional membership is required.",
            )
        async with self._db_manager.tenant_session(tenant_context) as db:
            pref = (
                await db.execute(
                    select(CommsNotificationPreference)
                    .where(
                        CommsNotificationPreference.tenant_id == tenant_context.tenant_id,
                        CommsNotificationPreference.user_id == identity.user_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if pref is None:
                pref = CommsNotificationPreference(
                    tenant_id=tenant_context.tenant_id,
                    user_id=identity.user_id,
                    membership_id=identity.membership_id,
                )
                db.add(pref)
                await db.flush()

            for field in (
                "announcements_enabled",
                "workflow_tasks_enabled",
                "academics_exams_enabled",
                "finance_enabled",
                "placement_services_enabled",
                "digest_mode",
            ):
                val = getattr(payload, field)
                if val is not None:
                    setattr(pref, field, val)
            add_cwf_audit_event(
                db,
                tenant_id=tenant_context.tenant_id,
                entity_type="notification_preference",
                entity_id=pref.id,
                action="notification_preference.updated",
                actor_user_id=identity.user_id,
                new_snapshot={
                    "announcements_enabled": pref.announcements_enabled,
                    "workflow_tasks_enabled": pref.workflow_tasks_enabled,
                    "academics_exams_enabled": pref.academics_exams_enabled,
                    "finance_enabled": pref.finance_enabled,
                    "placement_services_enabled": pref.placement_services_enabled,
                    "digest_mode": pref.digest_mode,
                },
            )
            await db.flush()
            if sa_inspect(pref).expired_attributes:
                await db.refresh(pref)
            return NotificationPreferenceResponse.model_validate(pref)

    async def dispatch_notifications_api(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: NotificationDispatchRequest,
    ) -> NotificationDispatchResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            created, deduped, suppressed = await dispatch_internal_notifications(
                db,
                tenant_id=tenant_context.tenant_id,
                recipient_user_ids=payload.recipient_user_ids,
                category=payload.category,
                priority=payload.priority,
                is_mandatory=payload.is_mandatory,
                title=payload.title,
                body=payload.body,
                entity_type=payload.entity_type,
                entity_id=payload.entity_id,
                action_url=payload.action_url,
                dedupe_key=payload.dedupe_key,
                source_event_type=payload.source_event_type,
                actor_user_id=identity.user_id,
            )
            return NotificationDispatchResponse(
                requested=len(list(dict.fromkeys(payload.recipient_user_ids))),
                created=created,
                deduplicated_skipped=deduped,
                suppressed_by_preference=suppressed,
            )
