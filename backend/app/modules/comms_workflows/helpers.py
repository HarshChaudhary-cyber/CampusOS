"""Shared RBAC, scope, counter, notification dispatch, and DB error helpers."""

from datetime import UTC, datetime
from typing import Any, NoReturn
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, exists, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.logging import correlation_id_ctx
from app.core.security import PermissionScope, RoleKey, UserIdentity
from app.modules.access.catalog import ROLE_PERMISSION_MATRIX
from app.modules.access.models import InstitutionalMembership, MembershipRoleAssignment, Role
from app.modules.comms_workflows.models import (
    CommsAnnouncement,
    CommsAnnouncementAudience,
    CommsNotification,
    CommsNotificationPreference,
    CommsWorkflowAuditEvent,
    WorkflowInstance,
    WorkflowTask,
)

_ROLE_PERMS: dict[RoleKey, frozenset[str]] = {
    rk: frozenset(perms) for rk, perms in ROLE_PERMISSION_MATRIX.items()
}

_PREFERENCE_COLUMN_BY_CATEGORY: dict[str, str] = {
    "announcement": "announcements_enabled",
    "workflow_task": "workflow_tasks_enabled",
    "academic": "academics_exams_enabled",
    "examination": "academics_exams_enabled",
    "finance": "finance_enabled",
    "placement": "placement_services_enabled",
    "student_service": "placement_services_enabled",
}


def raise_cwf_conflict(exc: DBAPIError, *, fallback_detail: str) -> NoReturn:
    cause = getattr(exc.orig, "__cause__", None)
    constraint = getattr(cause, "constraint_name", None) or getattr(
        exc.orig, "constraint_name", None
    )
    sqlstate = getattr(cause, "sqlstate", None) or getattr(exc.orig, "sqlstate", None)
    msg = str(exc.orig or exc)

    if sqlstate in {"40P01", "40001"}:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="CWF_CONCURRENT_CONFLICT",
            title="Concurrent update conflict",
            detail="A concurrent workflow or communication update is in progress; please retry.",
        ) from exc

    constraint_map: dict[str, tuple[int, str, str, str]] = {
        "uq_wf_def_tenant_key_ver": (
            status.HTTP_409_CONFLICT,
            "WF_DUPLICATE_DEFINITION_VERSION",
            "Duplicate workflow definition version",
            "This workflow definition key and version number already exist.",
        ),
        "uq_wf_def_one_active_per_key": (
            status.HTTP_409_CONFLICT,
            "WF_ACTIVE_DEFINITION_EXISTS",
            "Active workflow definition exists",
            "Deprecate the current active workflow version before activating another.",
        ),
        "uq_wf_inst_active_entity": (
            status.HTTP_409_CONFLICT,
            "WF_ACTIVE_INSTANCE_EXISTS",
            "Active workflow instance already exists",
            "An open workflow instance already exists for this entity.",
        ),
        "uq_wf_task_one_open_per_instance": (
            status.HTTP_409_CONFLICT,
            "WF_OPEN_TASK_EXISTS",
            "Open workflow task already exists",
            "This workflow instance already has an active task.",
        ),
    }
    if isinstance(constraint, str) and constraint in constraint_map:
        st, code, title, detail = constraint_map[constraint]
        raise CampusOSError(status_code=st, code=code, title=title, detail=detail) from exc

    for prefix, (st, code, title) in {
        "WF_MAKER_CHECKER_VIOLATION": (
            status.HTTP_403_FORBIDDEN,
            "WF_MAKER_CHECKER_VIOLATION",
            "Maker-checker violation",
        ),
        "COMMS_MAKER_CHECKER_VIOLATION": (
            status.HTTP_403_FORBIDDEN,
            "COMMS_MAKER_CHECKER_VIOLATION",
            "Maker-checker violation",
        ),
        "WF_TASK_ASSIGNEE_DENIED": (
            status.HTTP_403_FORBIDDEN,
            "WF_TASK_ASSIGNEE_DENIED",
            "Not authorized to act on workflow task",
        ),
        "WF_TASK_DOMAIN_PERM_DENIED": (
            status.HTTP_403_FORBIDDEN,
            "WF_TASK_DOMAIN_PERM_DENIED",
            "Missing required domain permission",
        ),
        "COMMS_ANNOUNCEMENT_SCOPE_DENIED": (
            status.HTTP_403_FORBIDDEN,
            "COMMS_ANNOUNCEMENT_SCOPE_DENIED",
            "Announcement scope not permitted",
        ),
        "COMMS_PUBLISH_DENIED": (
            status.HTTP_403_FORBIDDEN,
            "COMMS_PUBLISH_DENIED",
            "Announcement publish denied",
        ),
        "WF_TASK_TERMINAL": (
            status.HTTP_409_CONFLICT,
            "WF_TASK_TERMINAL",
            "Workflow task is already completed",
        ),
        "WF_INST_TERMINAL": (
            status.HTTP_409_CONFLICT,
            "WF_INST_TERMINAL",
            "Workflow instance is already terminal",
        ),
        "WF_DOMAIN_FINALITY_REQUIRED": (
            status.HTTP_409_CONFLICT,
            "WF_DOMAIN_FINALITY_REQUIRED",
            "Domain action must succeed before workflow completion",
        ),
        "WF_MISSING_AUDIT": (
            status.HTTP_409_CONFLICT,
            "WF_MISSING_AUDIT",
            "Exact same-transaction workflow audit required",
        ),
        "WF_MISSING_HISTORY": (
            status.HTTP_409_CONFLICT,
            "WF_MISSING_HISTORY",
            "Exact same-transaction workflow history required",
        ),
        "WF_TASK_MISSING_AUDIT": (
            status.HTTP_409_CONFLICT,
            "WF_TASK_MISSING_AUDIT",
            "Exact same-transaction task audit required",
        ),
        "WF_TASK_HISTORY_REQUIRED": (
            status.HTTP_409_CONFLICT,
            "WF_TASK_HISTORY_REQUIRED",
            "Exact same-transaction task history required",
        ),
        "WF_TASK_ESCALATION_DENIED": (
            status.HTTP_403_FORBIDDEN,
            "WF_TASK_ESCALATION_DENIED",
            "Not authorized to escalate workflow task",
        ),
        "WF_TASK_DUE_DATE_DENIED": (
            status.HTTP_403_FORBIDDEN,
            "WF_TASK_DUE_DATE_DENIED",
            "Not authorized to change workflow task due date",
        ),
        "WF_TASK_MEMBERSHIP_INVALID": (
            status.HTTP_403_FORBIDDEN,
            "WF_TASK_MEMBERSHIP_INVALID",
            "Actor lacks an active institutional membership",
        ),
        "WF_TASK_TIMESTAMP_INVALID": (
            status.HTTP_409_CONFLICT,
            "WF_TASK_TIMESTAMP_INVALID",
            "Workflow task timestamps violate lifecycle constraints",
        ),
        "WF_INST_TIMESTAMP_INVALID": (
            status.HTTP_409_CONFLICT,
            "WF_INST_TIMESTAMP_INVALID",
            "Workflow instance timestamps violate lifecycle constraints",
        ),
        "WF_INST_CANCEL_DENIED": (
            status.HTTP_403_FORBIDDEN,
            "WF_INST_CANCEL_DENIED",
            "Not authorized to cancel workflow instance",
        ),
        "COMMS_AUDIENCE_LOCKED": (
            status.HTTP_409_CONFLICT,
            "COMMS_AUDIENCE_LOCKED",
            "Announcement audience is locked",
        ),
    }.items():
        if prefix in msg:
            raise CampusOSError(
                status_code=st, code=code, title=title, detail=fallback_detail
            ) from exc

    raise CampusOSError(
        status_code=status.HTTP_409_CONFLICT,
        code="CWF_DATABASE_CONFLICT",
        title="Communication/Workflow constraint conflict",
        detail=fallback_detail,
    ) from exc


async def allocate_cwf_code(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    counter_type: str,
    prefix: str,
) -> str:
    year_key = str(datetime.now(UTC).year)
    lock_key = hash(f"cwf:{tenant_id}:{counter_type}:{year_key}") & 0x7FFFFFFFFFFFFFFF
    await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": lock_key})
    seq_row = (
        await db.execute(
            text(
                "INSERT INTO comms_workflow_counters "
                "(id, tenant_id, counter_type, period_key, last_seq) "
                "VALUES (gen_random_uuid(), :tid, :ctype, :pkey, 1) "
                "ON CONFLICT (tenant_id, counter_type, period_key) "
                "DO UPDATE SET last_seq = comms_workflow_counters.last_seq + 1, updated_at = now() "
                "RETURNING last_seq"
            ),
            {"tid": tenant_id, "ctype": counter_type, "pkey": year_key},
        )
    ).scalar_one()
    return f"{prefix}-{year_key}-{int(seq_row):06d}"


def resolve_cwf_scope(
    identity: UserIdentity, permission: str
) -> tuple[bool, bool, frozenset[UUID]]:
    """Return `(has_any, institution_wide, department_ids)` for `permission`."""
    if identity.tenant_id is None or identity.membership_status != "active":
        return (False, False, frozenset())

    dept_ids: set[UUID] = set()
    for binding in identity.roles:
        if binding.scope_type == PermissionScope.PLATFORM:
            continue
        if permission not in _ROLE_PERMS.get(binding.role, frozenset()):
            continue
        if binding.scope_type == PermissionScope.INSTITUTION:
            return (True, True, frozenset())
        if binding.scope_type == PermissionScope.DEPARTMENT and binding.scope_id is not None:
            dept_ids.add(binding.scope_id)

    if dept_ids:
        return (True, False, frozenset(dept_ids))
    return (False, False, frozenset())


def has_cwf_permission(
    identity: UserIdentity,
    permission: str,
    department_id: UUID | None = None,
    *,
    allow_institution: bool = True,
) -> bool:
    if identity.tenant_id is None or identity.membership_status != "active":
        return False
    for binding in identity.roles:
        if binding.scope_type == PermissionScope.PLATFORM:
            continue
        if permission not in _ROLE_PERMS.get(binding.role, frozenset()):
            continue
        if binding.scope_type == PermissionScope.INSTITUTION and allow_institution:
            return True
        if (
            department_id is not None
            and binding.scope_type == PermissionScope.DEPARTMENT
            and binding.scope_id == department_id
        ):
            return True
    return False


def add_cwf_audit_event(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    entity_type: str,
    entity_id: UUID,
    action: str,
    actor_user_id: UUID,
    reason: str | None = None,
    previous_snapshot: dict[str, Any] | None = None,
    new_snapshot: dict[str, Any] | None = None,
) -> None:
    db.add(
        CommsWorkflowAuditEvent(
            tenant_id=tenant_id,
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            actor_user_id=actor_user_id,
            reason=reason[:255] if reason else None,
            previous_snapshot=previous_snapshot,
            new_snapshot=new_snapshot,
            correlation_id=correlation_id_ctx.get("-"),
        )
    )


def canonical_workflow_timestamp(value: datetime | None) -> str | None:
    """Serialize an optional datetime canonically in UTC with microsecond precision."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC).isoformat()
    return value.astimezone(UTC).isoformat()


def workflow_instance_audit_snapshot(inst: WorkflowInstance) -> dict[str, Any]:
    """Canonical full-row audit snapshot matching `campusos_cwf_match_wf_instance_snapshot`."""
    return {
        "instance_code": inst.instance_code,
        "definition_id": str(inst.definition_id),
        "definition_version": inst.definition_version,
        "target_domain": inst.target_domain,
        "entity_type": inst.entity_type,
        "entity_id": str(inst.entity_id),
        "department_id": str(inst.department_id) if inst.department_id else None,
        "title": inst.title,
        "summary": inst.summary,
        "status": inst.status,
        "current_step_order": inst.current_step_order,
        "requester_user_id": str(inst.requester_user_id),
        "requester_membership_id": str(inst.requester_membership_id),
        "completed_at": canonical_workflow_timestamp(inst.completed_at),
        "cancelled_reason": inst.cancelled_reason,
        "cancelled_by_user_id": (
            str(inst.cancelled_by_user_id) if inst.cancelled_by_user_id else None
        ),
        "updated_by_user_id": str(inst.updated_by_user_id) if inst.updated_by_user_id else None,
        "status_reason": inst.status_reason,
        "domain_action_status": inst.domain_action_status,
        "domain_action_type": inst.domain_action_type,
        "domain_action_idempotency_key": inst.domain_action_idempotency_key,
        "domain_action_attempt_count": inst.domain_action_attempt_count,
        "domain_action_last_error": inst.domain_action_last_error,
        "domain_action_executed_at": canonical_workflow_timestamp(inst.domain_action_executed_at),
    }


def workflow_task_audit_snapshot(task: WorkflowTask) -> dict[str, Any]:
    """Canonical full-row audit snapshot matching `campusos_cwf_match_wf_task_snapshot`."""
    return {
        "instance_id": str(task.instance_id),
        "step_id": str(task.step_id),
        "step_order": task.step_order,
        "assignment_type": task.assignment_type,
        "assigned_role_key": task.assigned_role_key,
        "assigned_department_id": (
            str(task.assigned_department_id) if task.assigned_department_id else None
        ),
        "assigned_user_id": str(task.assigned_user_id) if task.assigned_user_id else None,
        "required_domain_permission": task.required_domain_permission,
        "status": task.status,
        "due_at": canonical_workflow_timestamp(task.due_at),
        "escalated_at": canonical_workflow_timestamp(task.escalated_at),
        "escalated_to_role_key": task.escalated_to_role_key,
        "escalation_reason": task.escalation_reason,
        "acted_by_user_id": str(task.acted_by_user_id) if task.acted_by_user_id else None,
        "acted_at": canonical_workflow_timestamp(task.acted_at),
        "decision_comment": task.decision_comment,
        "decision_reason": task.decision_reason,
        "created_by_user_id": str(task.created_by_user_id) if task.created_by_user_id else None,
        "updated_by_user_id": str(task.updated_by_user_id) if task.updated_by_user_id else None,
    }


def sanitize_domain_action_error(err: Exception) -> str:
    """Produce a secret-free, bounded diagnostic summary for durable workflow retry state."""
    if isinstance(err, CampusOSError):
        return f"[{err.code}] {err.detail}"[:500]
    if isinstance(err, DBAPIError):
        return "[DB_CONFLICT] Domain database transaction failed; safe to inspect and retry."
    return "[DOMAIN_ACTION_FAILED] External domain action did not complete."


def actor_role_keys(identity: UserIdentity) -> tuple[str, ...]:
    return tuple(
        binding.role.value
        for binding in identity.roles
        if binding.scope_type != PermissionScope.PLATFORM
    )


def actor_department_ids(identity: UserIdentity) -> tuple[UUID, ...]:
    return tuple(
        binding.scope_id
        for binding in identity.roles
        if binding.scope_type == PermissionScope.DEPARTMENT and binding.scope_id is not None
    )


def build_published_audience_sql_filter(
    *,
    tenant_id: UUID,
    identity: UserIdentity,
    student_dept_ids: tuple[UUID, ...],
    student_prog_ids: tuple[UUID, ...],
) -> Any:
    """
    SQL filter verifying a published announcement is targeted to `identity`.

    Students/faculty/department staff see announcements matching:
    - `audience_scope = 'institution'` (or explicit `all_institution` audience row), OR
    - their department (via role binding department scope OR enrolled student dept), OR
    - their program (via enrolled student program), OR
    - one of their active institutional role keys.
    """
    dept_pool = set(actor_department_ids(identity)) | set(student_dept_ids)
    role_keys = actor_role_keys(identity)

    explicit_match = exists(
        select(1).where(
            CommsAnnouncementAudience.tenant_id == tenant_id,
            CommsAnnouncementAudience.announcement_id == CommsAnnouncement.id,
            or_(
                CommsAnnouncementAudience.target_type == "all_institution",
                (
                    and_(
                        CommsAnnouncementAudience.target_type == "department",
                        CommsAnnouncementAudience.department_id.in_(dept_pool),
                    )
                    if dept_pool
                    else text("false")
                ),
                (
                    and_(
                        CommsAnnouncementAudience.target_type == "role",
                        CommsAnnouncementAudience.role_key.in_(role_keys),
                    )
                    if role_keys
                    else text("false")
                ),
                (
                    and_(
                        CommsAnnouncementAudience.target_type == "program",
                        CommsAnnouncementAudience.program_id.in_(student_prog_ids),
                    )
                    if student_prog_ids
                    else text("false")
                ),
            ),
        )
    )

    implicit_match = or_(
        CommsAnnouncement.audience_scope == "institution",
        and_(
            CommsAnnouncement.audience_scope == "department",
            CommsAnnouncement.department_id.in_(dept_pool),
        )
        if dept_pool
        else text("false"),
        and_(
            CommsAnnouncement.audience_scope == "program",
            CommsAnnouncement.program_id.in_(student_prog_ids),
        )
        if student_prog_ids
        else text("false"),
    )

    has_explicit = exists(
        select(1).where(
            CommsAnnouncementAudience.tenant_id == tenant_id,
            CommsAnnouncementAudience.announcement_id == CommsAnnouncement.id,
        )
    )

    return or_(
        explicit_match,
        and_(~has_explicit, implicit_match),
    )


async def dispatch_internal_notifications(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    recipient_user_ids: list[UUID],
    category: str,
    priority: str,
    is_mandatory: bool,
    title: str,
    body: str,
    entity_type: str | None,
    entity_id: UUID | None,
    action_url: str | None,
    dedupe_key: str,
    source_event_type: str,
    actor_user_id: UUID | None,
) -> tuple[int, int, int]:
    """
    Create deduplicated internal notifications for active tenant members.

    Returns `(created, deduplicated_skipped, suppressed_by_preference)`.
    Mandatory notifications (`is_mandatory=True`) bypass non-mandatory preferences.
    """
    unique_uids = list(dict.fromkeys(recipient_user_ids))
    if not unique_uids:
        return (0, 0, 0)

    mem_rows = (
        await db.execute(
            select(InstitutionalMembership.user_id, InstitutionalMembership.id).where(
                InstitutionalMembership.tenant_id == tenant_id,
                InstitutionalMembership.user_id.in_(unique_uids),
                InstitutionalMembership.status == "active",
            )
        )
    ).all()
    mem_by_uid = {uid: mid for uid, mid in mem_rows}
    if not mem_by_uid:
        return (0, 0, 0)

    pref_rows = (
        (
            await db.execute(
                select(CommsNotificationPreference).where(
                    CommsNotificationPreference.tenant_id == tenant_id,
                    CommsNotificationPreference.user_id.in_(list(mem_by_uid.keys())),
                )
            )
        )
        .scalars()
        .all()
    )
    pref_by_uid = {p.user_id: p for p in pref_rows}

    pref_attr = _PREFERENCE_COLUMN_BY_CATEGORY.get(category)
    created = 0
    deduped = 0
    suppressed = 0

    for uid, mid in mem_by_uid.items():
        if not is_mandatory and pref_attr is not None:
            pref = pref_by_uid.get(uid)
            if pref is not None and not bool(getattr(pref, pref_attr, True)):
                suppressed += 1
                continue

        stmt = (
            pg_insert(CommsNotification)
            .values(
                tenant_id=tenant_id,
                recipient_user_id=uid,
                recipient_membership_id=mid,
                category=category,
                priority=priority,
                is_mandatory=is_mandatory,
                title=title,
                body=body,
                entity_type=entity_type,
                entity_id=entity_id,
                action_url=action_url,
                dedupe_key=dedupe_key,
                status="unread",
                read_at=None,
                source_event_type=source_event_type,
                created_by_user_id=actor_user_id,
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "recipient_user_id", "dedupe_key"])
            .returning(CommsNotification.id)
        )
        inserted_id = (await db.execute(stmt)).scalar_one_or_none()
        if inserted_id is None:
            deduped += 1
        else:
            created += 1

    return (created, deduped, suppressed)


async def resolve_eligible_role_users(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    role_key: str,
    department_id: UUID | None = None,
) -> list[UUID]:
    """Find active tenant users holding `role_key` for notifications."""
    q = (
        select(InstitutionalMembership.user_id)
        .join(
            MembershipRoleAssignment,
            and_(
                MembershipRoleAssignment.tenant_id == InstitutionalMembership.tenant_id,
                MembershipRoleAssignment.membership_id == InstitutionalMembership.id,
            ),
        )
        .join(Role, Role.id == MembershipRoleAssignment.role_id)
        .where(
            InstitutionalMembership.tenant_id == tenant_id,
            InstitutionalMembership.status == "active",
            Role.key == role_key,
            (
                or_(
                    MembershipRoleAssignment.scope_type == PermissionScope.INSTITUTION.value,
                    and_(
                        MembershipRoleAssignment.scope_type == PermissionScope.DEPARTMENT.value,
                        MembershipRoleAssignment.scope_id == department_id,
                    ),
                )
                if department_id is not None
                else text("true")
            ),
        )
    )
    return list((await db.execute(q)).scalars().all())
