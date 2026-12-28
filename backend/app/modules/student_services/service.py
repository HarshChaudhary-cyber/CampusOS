"""Student Services & Support Management service (`CAMPUSOS-020`)."""

from datetime import UTC, datetime, time, timedelta
from typing import Any, NoReturn
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, case, func, or_, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.logging import correlation_id_ctx
from app.core.security import PermissionScope, UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.access.dependencies import record_authz_denial
from app.modules.access.evaluator import (
    InstitutionalScopeFilter,
    ResourceTarget,
    evaluate_institutional_authorization,
    resolve_institutional_scope_filter,
)
from app.modules.access.models import (
    Department,
    InstitutionalMembership,
    MembershipRoleAssignment,
    Permission,
    Role,
    RolePermission,
)
from app.modules.auth.models import User
from app.modules.sis.models import Student
from app.modules.student_services.models import (
    StudentServiceAssignment,
    StudentServiceAuditEvent,
    StudentServiceCategory,
    StudentServiceMessage,
    StudentServiceRequest,
    StudentServiceStatusHistory,
)
from app.modules.student_services.schemas import (
    AssigneeCandidateItem,
    CategoryBreakdownItem,
    CategoryCreateRequest,
    CategoryItem,
    CategoryListResponse,
    CategoryUpdateRequest,
    DepartmentOptionItem,
    RequestAssignRequest,
    RequestTransitionRequest,
    ServiceAssignmentHistoryItem,
    ServiceAuditEventItem,
    ServiceAuditEventListResponse,
    ServiceMessageItem,
    ServiceRequestDetailResponse,
    ServiceRequestFilterParams,
    ServiceRequestItem,
    ServiceRequestListResponse,
    ServiceStatusHistoryItem,
    StaffMessageCreateRequest,
    StudentMessageCreateRequest,
    StudentReopenRequest,
    StudentRequestCreateRequest,
    StudentServicesSummaryResponse,
    StudentWithdrawRequest,
)

_REOPEN_MAX_COUNT = 2
_REOPEN_WINDOW_DAYS = 14
_ACTIVE_STATUSES: tuple[str, ...] = ("submitted", "triaged", "in_progress", "waiting_for_student")
_TERMINAL_STATUSES: tuple[str, ...] = ("closed", "withdrawn", "cancelled")

_ALLOWED_STAFF_TRANSITIONS: dict[str, frozenset[str]] = {
    "submitted": frozenset(
        {"triaged", "in_progress", "waiting_for_student", "resolved", "cancelled"}
    ),
    "triaged": frozenset({"in_progress", "waiting_for_student", "resolved", "cancelled"}),
    "in_progress": frozenset({"waiting_for_student", "resolved", "cancelled"}),
    "waiting_for_student": frozenset({"in_progress", "resolved", "cancelled"}),
    "resolved": frozenset({"closed", "in_progress"}),
    "closed": frozenset(),
    "withdrawn": frozenset(),
    "cancelled": frozenset(),
}


def _extract_pg_detail(exc: DBAPIError) -> tuple[str, str, str]:
    cause = getattr(exc.orig, "__cause__", None)
    constraint = getattr(cause, "constraint_name", None) or getattr(
        exc.orig, "constraint_name", None
    )
    sqlstate = getattr(cause, "sqlstate", None) or getattr(exc.orig, "sqlstate", None)
    msg = str(exc.orig or exc)
    return (
        constraint if isinstance(constraint, str) else "",
        sqlstate if isinstance(sqlstate, str) else "",
        msg,
    )


def raise_service_conflict(exc: DBAPIError, *, fallback_detail: str) -> NoReturn:
    constraint, sqlstate, msg = _extract_pg_detail(exc)
    if sqlstate in {"40P01", "40001"}:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="STUDENT_SERVICE_CONCURRENT_CONFLICT",
            title="Concurrent service update conflict",
            detail="A concurrent update is in progress; please retry cleanly.",
        ) from exc
    if "uq_ssvc_cat_tenant_code" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="STUDENT_SERVICE_DUPLICATE_CATEGORY",
            title="Duplicate category code",
            detail="A service category with this code already exists in this university.",
        ) from exc
    if "STUDENT_SERVICE_ASSIGNEE_PERMISSION_DENIED" in msg:
        detail = (
            msg.split("STUDENT_SERVICE_ASSIGNEE_PERMISSION_DENIED:", 1)[-1].strip()
            if "STUDENT_SERVICE_ASSIGNEE_PERMISSION_DENIED:" in msg
            else msg
        )
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="STUDENT_SERVICE_ASSIGNEE_PERMISSION_DENIED",
            title="Assignee lacks authorization",
            detail=detail.splitlines()[0],
        ) from exc
    for marker in (
        "STUDENT_SERVICE_CATEGORY_INACTIVE",
        "STUDENT_SERVICE_STUDENT_MISMATCH",
        "STUDENT_SERVICE_INVALID_TRANSITION",
        "STUDENT_SERVICE_RESOLUTION_REQUIRED",
        "STUDENT_SERVICE_SELF_ASSIGNMENT_FORBIDDEN",
        "STUDENT_SERVICE_INVALID_ASSIGNEE_MEMBERSHIP",
        "STUDENT_SERVICE_REQUEST_CLOSED",
        "STUDENT_SERVICE_INTERNAL_NOTE_FORBIDDEN",
        "STUDENT_SERVICE_OWNERSHIP_REQUIRED",
        "STUDENT_SERVICE_STAFF_PERMISSION_DENIED",
        "STUDENT_SERVICE_HISTORY_REQUIRED",
        "STUDENT_SERVICE_AUDIT_REQUIRED",
        "STUDENT_SERVICE_ASSIGNMENT_LOG_REQUIRED",
        "STUDENT_SERVICE_ACTOR_REQUIRED",
        "STUDENT_SERVICE_ACTOR_MISMATCH",
        "STUDENT_SERVICE_INVALID_ACTOR_MEMBERSHIP",
        "STUDENT_SERVICE_ACTOR_PERMISSION_DENIED",
        "STUDENT_SERVICE_INVALID_STUDENT_TRANSITION",
        "STUDENT_SERVICE_PRIORITY_FORBIDDEN",
        "STUDENT_SERVICE_ASSIGN_PERMISSION_DENIED",
    ):
        if marker in msg:
            detail = msg.split(f"{marker}:", 1)[-1].strip() if f"{marker}:" in msg else msg
            raise CampusOSError(
                status_code=status.HTTP_409_CONFLICT,
                code=marker,
                title="Student service workflow conflict",
                detail=detail.splitlines()[0],
            ) from exc
    if sqlstate in {"23505", "23503"}:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="STUDENT_SERVICE_INTEGRITY_CONFLICT",
            title="Service constraint conflict",
            detail=fallback_detail,
        ) from exc
    raise CampusOSError(
        status_code=status.HTTP_409_CONFLICT,
        code="STUDENT_SERVICE_CONFLICT",
        title="Student service conflict",
        detail=fallback_detail,
    ) from exc


class StudentServicesService:
    """Service layer for Student Services & Support Management (`CAMPUSOS-020`)."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db_manager = db_manager

    # ------------------------------------------------------------------
    # Internal RBAC, scope, counter & audit helpers
    # ------------------------------------------------------------------

    def _has_perm(self, identity: UserIdentity, permission: str) -> bool:
        return evaluate_institutional_authorization(
            identity=identity,
            permission=permission,
            target=ResourceTarget(tenant_id=identity.tenant_id),
        ).allowed

    async def _require_perm(
        self,
        *,
        identity: UserIdentity,
        permission: str,
        department_id: UUID | None = None,
        owner_user_id: UUID | None = None,
        resource_type: str = "student_service",
        resource_id: UUID | None = None,
    ) -> None:
        decision = evaluate_institutional_authorization(
            identity=identity,
            permission=permission,
            target=ResourceTarget(
                tenant_id=identity.tenant_id,
                department_id=department_id,
                owner_user_id=owner_user_id,
            ),
        )
        if not decision.allowed:
            await record_authz_denial(
                self._db_manager,
                actor_user_id=identity.user_id,
                tenant_id=identity.tenant_id,
                membership_id=identity.membership_id,
                action=f"{permission}.denied",
                resource_type=resource_type,
                resource_id=str(resource_id) if resource_id is not None else None,
                reason=decision.reason,
            )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="FORBIDDEN",
                title="Access denied",
                detail=decision.reason,
            )

    def _resolve_scope_or_403(
        self, identity: UserIdentity, permission: str
    ) -> InstitutionalScopeFilter:
        scope = resolve_institutional_scope_filter(identity=identity, permission=permission)
        if not scope.has_access:
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="FORBIDDEN",
                title="Access denied",
                detail=f"Missing required permission '{permission}'.",
            )
        return scope

    def _apply_request_scope_filter(self, stmt: Any, *, scope: InstitutionalScopeFilter) -> Any:
        if scope.institution_wide:
            return stmt
        if scope.department_ids:
            return stmt.where(StudentServiceRequest.department_id.in_(list(scope.department_ids)))
        return stmt.where(or_(False))

    async def _allocate_request_number(self, db: AsyncSession, *, tenant_id: UUID) -> str:
        yr = str(datetime.now(UTC).year)
        seq = (
            await db.execute(
                text(
                    "INSERT INTO student_service_counters "
                    "(id, tenant_id, counter_type, period_key, last_seq) "
                    "VALUES (gen_random_uuid(), :tid, 'request', :pkey, 1) "
                    "ON CONFLICT (tenant_id, counter_type, period_key) DO UPDATE "
                    "SET last_seq = student_service_counters.last_seq + 1, updated_at = now() "
                    "RETURNING last_seq"
                ),
                {"tid": tenant_id, "pkey": yr},
            )
        ).scalar_one()
        return f"SSR-{yr}-{int(seq):06d}"

    async def _resolve_student(
        self, db: AsyncSession, *, tenant_id: UUID, user_id: UUID
    ) -> Student:
        stu = (
            await db.execute(
                select(Student).where(
                    Student.tenant_id == tenant_id,
                    Student.user_id == user_id,
                )
            )
        ).scalar_one_or_none()
        if stu is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="STUDENT_SERVICE_STUDENT_NOT_LINKED",
                title="Student record not linked",
                detail="No student record is linked to your institutional account.",
            )
        return stu

    def _add_audit(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        entity_type: str,
        entity_id: UUID,
        actor_user_id: UUID | None,
        action: str,
        previous_value: dict[str, Any] | None = None,
        new_value: dict[str, Any] | None = None,
        reason: str | None = None,
    ) -> None:
        db.add(
            StudentServiceAuditEvent(
                tenant_id=tenant_id,
                entity_type=entity_type,
                entity_id=entity_id,
                actor_user_id=actor_user_id,
                action=action,
                previous_value_json=previous_value,
                new_value_json=new_value,
                reason=reason,
                correlation_id=correlation_id_ctx.get(),
            )
        )

    def _add_status_history(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        request_id: UUID,
        from_status: str | None,
        to_status: str,
        actor_user_id: UUID | None,
        reason: str | None,
        public_reason: str | None = None,
    ) -> None:
        db.add(
            StudentServiceStatusHistory(
                tenant_id=tenant_id,
                request_id=request_id,
                from_status=from_status,
                to_status=to_status,
                actor_user_id=actor_user_id,
                reason=reason,
                public_reason=public_reason,
            )
        )

    async def _build_category_item(
        self, db: AsyncSession, cat: StudentServiceCategory
    ) -> CategoryItem:
        dept_code: str | None = None
        dept_name: str | None = None
        if cat.department_id is not None:
            row = (
                await db.execute(
                    select(Department.code, Department.name).where(
                        Department.tenant_id == cat.tenant_id,
                        Department.id == cat.department_id,
                    )
                )
            ).one_or_none()
            if row is not None:
                dept_code, dept_name = row.code, row.name
        return CategoryItem(
            id=cat.id,
            tenant_id=cat.tenant_id,
            code=cat.code,
            name=cat.name,
            description=cat.description,
            department_id=cat.department_id,
            department_code=dept_code,
            department_name=dept_name,
            default_priority=cat.default_priority,  # type: ignore[arg-type]
            display_order=cat.display_order,
            status=cat.status,  # type: ignore[arg-type]
            created_at=cat.created_at,
            updated_at=cat.updated_at,
        )

    async def _build_request_item(
        self,
        db: AsyncSession,
        req: StudentServiceRequest,
        *,
        include_staff_assignee_identity: bool,
    ) -> ServiceRequestItem:
        cat = (
            await db.execute(
                select(StudentServiceCategory).where(
                    StudentServiceCategory.tenant_id == req.tenant_id,
                    StudentServiceCategory.id == req.category_id,
                )
            )
        ).scalar_one()
        stu = (
            await db.execute(
                select(Student).where(
                    Student.tenant_id == req.tenant_id,
                    Student.id == req.student_id,
                )
            )
        ).scalar_one()
        stu_name = (
            stu.preferred_name
            or (
                await db.execute(select(User.full_name).where(User.id == req.requester_user_id))
            ).scalar_one_or_none()
            or stu.student_number
        )
        dept_code: str | None = None
        dept_name: str | None = None
        if req.department_id is not None:
            drow = (
                await db.execute(
                    select(Department.code, Department.name).where(
                        Department.tenant_id == req.tenant_id,
                        Department.id == req.department_id,
                    )
                )
            ).one_or_none()
            if drow is not None:
                dept_code, dept_name = drow.code, drow.name

        assignee_name: str | None = None
        if include_staff_assignee_identity and req.assigned_to_user_id is not None:
            assignee_name = (
                await db.execute(select(User.full_name).where(User.id == req.assigned_to_user_id))
            ).scalar_one_or_none()

        team_label = (
            f"{dept_name} Support Team"
            if dept_name is not None
            else (
                "Assigned Service Officer"
                if req.assigned_to_user_id is not None
                else "Central Student Support Queue"
            )
        )
        now = datetime.now(UTC)
        can_reopen = (
            req.status == "resolved"
            and req.reopen_count < _REOPEN_MAX_COUNT
            and req.resolved_at is not None
            and (now - req.resolved_at) <= timedelta(days=_REOPEN_WINDOW_DAYS)
        )
        return ServiceRequestItem(
            id=req.id,
            tenant_id=req.tenant_id,
            request_number=req.request_number,
            category_id=req.category_id,
            category_code=cat.code,
            category_name=cat.name,
            student_id=req.student_id,
            student_number=stu.student_number,
            student_name=stu_name,
            department_id=req.department_id,
            department_code=dept_code,
            department_name=dept_name,
            assigned_service_team=team_label,
            assigned_to_user_id=(
                req.assigned_to_user_id if include_staff_assignee_identity else None
            ),
            assigned_to_name=assignee_name,
            assigned_at=req.assigned_at,
            subject=req.subject,
            description=req.description,
            priority=req.priority,  # type: ignore[arg-type]
            status=req.status,  # type: ignore[arg-type]
            resolution_summary=req.resolution_summary,
            resolved_at=req.resolved_at,
            closed_at=req.closed_at,
            withdrawn_at=req.withdrawn_at,
            cancelled_at=req.cancelled_at,
            status_reason=(
                req.status_reason if include_staff_assignee_identity else req.public_status_reason
            ),
            public_status_reason=req.public_status_reason,
            reopen_count=req.reopen_count,
            last_reopened_at=req.last_reopened_at,
            can_student_reply=req.status in _ACTIVE_STATUSES,
            can_student_withdraw=req.status in _ACTIVE_STATUSES,
            can_student_reopen=can_reopen,
            created_at=req.created_at,
            updated_at=req.updated_at,
        )

    async def _build_request_detail(
        self,
        db: AsyncSession,
        req: StudentServiceRequest,
        *,
        include_internal_notes: bool,
        include_staff_assignee_identity: bool,
    ) -> ServiceRequestDetailResponse:
        msg_stmt = (
            select(StudentServiceMessage, User.full_name)
            .outerjoin(User, User.id == StudentServiceMessage.author_user_id)
            .where(
                StudentServiceMessage.tenant_id == req.tenant_id,
                StudentServiceMessage.request_id == req.id,
            )
            .order_by(StudentServiceMessage.created_at.asc())
        )
        if not include_internal_notes:
            msg_stmt = msg_stmt.where(StudentServiceMessage.visibility == "public")
        msg_rows = (await db.execute(msg_stmt)).all()

        hist_rows = (
            await db.execute(
                select(StudentServiceStatusHistory, User.full_name)
                .outerjoin(User, User.id == StudentServiceStatusHistory.actor_user_id)
                .where(
                    StudentServiceStatusHistory.tenant_id == req.tenant_id,
                    StudentServiceStatusHistory.request_id == req.id,
                )
                .order_by(StudentServiceStatusHistory.created_at.asc())
            )
        ).all()

        assign_rows = (
            (
                await db.execute(
                    select(StudentServiceAssignment)
                    .where(
                        StudentServiceAssignment.tenant_id == req.tenant_id,
                        StudentServiceAssignment.request_id == req.id,
                    )
                    .order_by(StudentServiceAssignment.created_at.asc())
                )
            )
            .scalars()
            .all()
        )

        dept_ids = {
            d
            for a in assign_rows
            for d in (a.from_department_id, a.to_department_id)
            if d is not None
        }
        dept_names: dict[UUID, str] = {}
        if dept_ids:
            for did, dname in (
                await db.execute(
                    select(Department.id, Department.name).where(
                        Department.tenant_id == req.tenant_id,
                        Department.id.in_(list(dept_ids)),
                    )
                )
            ).all():
                dept_names[did] = dname

        user_ids = {
            u
            for a in assign_rows
            for u in (a.from_assignee_user_id, a.to_assignee_user_id, a.actor_user_id)
            if u is not None
        }
        user_names: dict[UUID, str] = {}
        if user_ids and include_staff_assignee_identity:
            for uid, uname in (
                await db.execute(select(User.id, User.full_name).where(User.id.in_(list(user_ids))))
            ).all():
                user_names[uid] = uname

        return ServiceRequestDetailResponse(
            request=await self._build_request_item(
                db,
                req,
                include_staff_assignee_identity=include_staff_assignee_identity,
            ),
            messages=[
                ServiceMessageItem(
                    id=m.id,
                    request_id=m.request_id,
                    author_user_id=(
                        m.author_user_id
                        if include_staff_assignee_identity or m.sender_role == "student"
                        else None
                    ),
                    author_name=(
                        uname
                        if (include_staff_assignee_identity or m.sender_role == "student")
                        else "Student Support Staff"
                    ),
                    sender_role=m.sender_role,  # type: ignore[arg-type]
                    visibility=m.visibility,  # type: ignore[arg-type]
                    body=m.body,
                    created_at=m.created_at,
                )
                for m, uname in msg_rows
            ],
            status_history=[
                ServiceStatusHistoryItem(
                    id=h.id,
                    from_status=h.from_status,
                    to_status=h.to_status,
                    actor_user_id=h.actor_user_id if include_staff_assignee_identity else None,
                    actor_name=(
                        uname
                        if (
                            include_staff_assignee_identity
                            or h.actor_user_id == req.requester_user_id
                        )
                        else "Student Support Team"
                    ),
                    reason=(h.reason if include_staff_assignee_identity else h.public_reason),
                    public_reason=h.public_reason,
                    created_at=h.created_at,
                )
                for h, uname in hist_rows
            ],
            assignment_history=[
                ServiceAssignmentHistoryItem(
                    id=a.id,
                    event_type=a.event_type,  # type: ignore[arg-type]
                    from_department_id=a.from_department_id,
                    to_department_id=a.to_department_id,
                    from_department_name=(
                        dept_names.get(a.from_department_id) if a.from_department_id else None
                    ),
                    to_department_name=(
                        dept_names.get(a.to_department_id) if a.to_department_id else None
                    ),
                    from_assignee_user_id=(
                        a.from_assignee_user_id if include_staff_assignee_identity else None
                    ),
                    to_assignee_user_id=(
                        a.to_assignee_user_id if include_staff_assignee_identity else None
                    ),
                    from_assignee_name=(
                        user_names.get(a.from_assignee_user_id)
                        if include_staff_assignee_identity and a.from_assignee_user_id
                        else None
                    ),
                    to_assignee_name=(
                        user_names.get(a.to_assignee_user_id)
                        if include_staff_assignee_identity and a.to_assignee_user_id
                        else None
                    ),
                    actor_user_id=a.actor_user_id if include_staff_assignee_identity else None,
                    actor_name=(
                        user_names.get(a.actor_user_id)
                        if include_staff_assignee_identity and a.actor_user_id
                        else None
                    ),
                    reason=a.reason if include_staff_assignee_identity else None,
                    created_at=a.created_at,
                )
                for a in assign_rows
            ],
        )

    # ------------------------------------------------------------------
    # Categories & Departments
    # ------------------------------------------------------------------

    async def list_departments(
        self, *, tenant_context: TenantContext, identity: UserIdentity
    ) -> list[DepartmentOptionItem]:
        async with self._db_manager.tenant_session(tenant_context) as db:
            if not (
                self._has_perm(identity, "student_service.category.manage")
                or self._has_perm(identity, "student_service.request.view")
            ):
                await self._require_perm(
                    identity=identity, permission="student_service.category.view"
                )

            inst_wide = False
            allowed_depts: set[UUID] = set()
            for perm in (
                "student_service.category.manage",
                "student_service.request.assign",
                "student_service.request.view",
            ):
                sc = resolve_institutional_scope_filter(identity=identity, permission=perm)
                if not sc.has_access:
                    continue
                if sc.institution_wide:
                    inst_wide = True
                    break
                allowed_depts.update(sc.department_ids)

            if not inst_wide and not allowed_depts:
                # Student / Faculty catalog-only callers should not enumerate all departments.
                return []

            stmt = select(Department).where(
                Department.tenant_id == tenant_context.tenant_id,
                Department.status == "active",
            )
            if not inst_wide:
                stmt = stmt.where(Department.id.in_(list(allowed_depts)))

            rows = (await db.execute(stmt.order_by(Department.code.asc()))).scalars().all()
            return [DepartmentOptionItem(id=d.id, code=d.code, name=d.name) for d in rows]

    async def list_categories(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> CategoryListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await self._require_perm(identity=identity, permission="student_service.category.view")
            is_cat_mgr = self._has_perm(identity, "student_service.category.manage")
            scope = self._resolve_scope_or_403(identity, "student_service.category.view")

            stmt = select(StudentServiceCategory).where(
                StudentServiceCategory.tenant_id == tenant_context.tenant_id
            )
            if not (is_cat_mgr and include_inactive):
                stmt = stmt.where(StudentServiceCategory.status == "active")
            if not scope.institution_wide:
                if scope.department_ids:
                    stmt = stmt.where(
                        or_(
                            StudentServiceCategory.department_id.is_(None),
                            StudentServiceCategory.department_id.in_(list(scope.department_ids)),
                        )
                    )
                else:
                    stmt = stmt.where(StudentServiceCategory.department_id.is_(None))

            total = int(
                (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        stmt.order_by(
                            StudentServiceCategory.display_order.asc(),
                            StudentServiceCategory.name.asc(),
                        )
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = [await self._build_category_item(db, r) for r in rows]
            return CategoryListResponse(items=items, total=total, limit=limit, offset=offset)

    async def create_category(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: CategoryCreateRequest,
    ) -> CategoryItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await self._require_perm(
                identity=identity,
                permission="student_service.category.manage",
                department_id=payload.department_id,
            )
            if payload.department_id is not None:
                dept_ok = (
                    await db.execute(
                        select(Department.id).where(
                            Department.tenant_id == tenant_context.tenant_id,
                            Department.id == payload.department_id,
                            Department.status == "active",
                        )
                    )
                ).scalar_one_or_none()
                if dept_ok is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="STUDENT_SERVICE_DEPARTMENT_NOT_FOUND",
                        title="Department not found",
                        detail="Selected department was not found or is inactive.",
                    )
            try:
                cat = StudentServiceCategory(
                    tenant_id=tenant_context.tenant_id,
                    code=payload.code,
                    name=payload.name,
                    description=payload.description,
                    department_id=payload.department_id,
                    default_priority=payload.default_priority,
                    display_order=payload.display_order,
                    status="active",
                    created_by_user_id=identity.user_id,
                    updated_by_user_id=identity.user_id,
                )
                db.add(cat)
                await db.flush()
                self._add_audit(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="category",
                    entity_id=cat.id,
                    actor_user_id=identity.user_id,
                    action="category_created",
                    new_value={"code": cat.code, "name": cat.name, "status": cat.status},
                )
                await db.flush()
                await db.refresh(cat)
                return await self._build_category_item(db, cat)
            except DBAPIError as exc:
                raise_service_conflict(exc, fallback_detail="Unable to create service category.")

    async def update_category(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        category_id: UUID,
        payload: CategoryUpdateRequest,
    ) -> CategoryItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await self._require_perm(
                identity=identity,
                permission="student_service.category.manage",
                resource_type="student_service_category",
                resource_id=category_id,
            )
            cat = (
                await db.execute(
                    select(StudentServiceCategory)
                    .where(
                        StudentServiceCategory.tenant_id == tenant_context.tenant_id,
                        StudentServiceCategory.id == category_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if cat is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="STUDENT_SERVICE_CATEGORY_NOT_FOUND",
                    title="Category not found",
                    detail="Student service category was not found.",
                )

            prev = {
                "name": cat.name,
                "status": cat.status,
                "default_priority": cat.default_priority,
                "department_id": str(cat.department_id) if cat.department_id else None,
            }
            if payload.name is not None:
                cat.name = payload.name
            if payload.description is not None:
                cat.description = payload.description
            if payload.clear_department:
                cat.department_id = None
            elif payload.department_id is not None:
                dept_ok = (
                    await db.execute(
                        select(Department.id).where(
                            Department.tenant_id == tenant_context.tenant_id,
                            Department.id == payload.department_id,
                            Department.status == "active",
                        )
                    )
                ).scalar_one_or_none()
                if dept_ok is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="STUDENT_SERVICE_DEPARTMENT_NOT_FOUND",
                        title="Department not found",
                        detail="Selected department was not found or is inactive.",
                    )
                cat.department_id = payload.department_id
            if payload.default_priority is not None:
                cat.default_priority = payload.default_priority
            if payload.display_order is not None:
                cat.display_order = payload.display_order
            if payload.status is not None:
                cat.status = payload.status
            cat.updated_by_user_id = identity.user_id

            try:
                await db.flush()
                self._add_audit(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="category",
                    entity_id=cat.id,
                    actor_user_id=identity.user_id,
                    action="category_updated",
                    previous_value=prev,
                    new_value={
                        "name": cat.name,
                        "status": cat.status,
                        "default_priority": cat.default_priority,
                        "department_id": str(cat.department_id) if cat.department_id else None,
                    },
                )
                await db.flush()
                await db.refresh(cat)
                return await self._build_category_item(db, cat)
            except DBAPIError as exc:
                raise_service_conflict(exc, fallback_detail="Unable to update service category.")

    # ------------------------------------------------------------------
    # Student Self-Service Workflows
    # ------------------------------------------------------------------

    async def list_my_requests(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        status_filter: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> ServiceRequestListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await self._require_perm(
                identity=identity,
                permission="student_service.self.view",
                owner_user_id=identity.user_id,
            )
            stu = await self._resolve_student(
                db, tenant_id=tenant_context.tenant_id, user_id=identity.user_id
            )
            conds = [
                StudentServiceRequest.tenant_id == tenant_context.tenant_id,
                StudentServiceRequest.student_id == stu.id,
            ]
            if status_filter:
                conds.append(StudentServiceRequest.status == status_filter)
            total = int(
                (
                    await db.execute(select(func.count(StudentServiceRequest.id)).where(*conds))
                ).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        select(StudentServiceRequest)
                        .where(*conds)
                        .order_by(StudentServiceRequest.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = [
                await self._build_request_item(db, r, include_staff_assignee_identity=False)
                for r in rows
            ]
            return ServiceRequestListResponse(items=items, total=total, limit=limit, offset=offset)

    async def create_my_request(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        payload: StudentRequestCreateRequest,
    ) -> ServiceRequestItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await self._require_perm(
                identity=identity,
                permission="student_service.self.create",
                owner_user_id=identity.user_id,
            )
            stu = await self._resolve_student(
                db, tenant_id=tenant_context.tenant_id, user_id=identity.user_id
            )
            cat = (
                await db.execute(
                    select(StudentServiceCategory)
                    .where(
                        StudentServiceCategory.tenant_id == tenant_context.tenant_id,
                        StudentServiceCategory.id == payload.category_id,
                    )
                    .with_for_update(read=True)
                )
            ).scalar_one_or_none()
            if cat is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="STUDENT_SERVICE_CATEGORY_NOT_FOUND",
                    title="Category not found",
                    detail="Selected student service category was not found.",
                )
            if cat.status != "active":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="STUDENT_SERVICE_CATEGORY_INACTIVE",
                    title="Category inactive",
                    detail="Cannot submit a request under an inactive service category.",
                )

            resolved_prio = (
                payload.priority
                if payload.priority is not None
                else ("high" if cat.default_priority == "urgent" else cat.default_priority)
            )
            req_num = await self._allocate_request_number(db, tenant_id=tenant_context.tenant_id)
            try:
                req = StudentServiceRequest(
                    tenant_id=tenant_context.tenant_id,
                    request_number=req_num,
                    category_id=cat.id,
                    student_id=stu.id,
                    requester_user_id=identity.user_id,
                    department_id=cat.department_id,
                    subject=payload.subject,
                    description=payload.description,
                    priority=resolved_prio,
                    status="submitted",
                    created_by_user_id=identity.user_id,
                    updated_by_user_id=identity.user_id,
                )
                db.add(req)
                await db.flush()
                self._add_status_history(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    request_id=req.id,
                    from_status=None,
                    to_status="submitted",
                    actor_user_id=identity.user_id,
                    reason="Submitted by student",
                    public_reason="Submitted by student",
                )
                self._add_audit(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="request",
                    entity_id=req.id,
                    actor_user_id=identity.user_id,
                    action="request_submitted",
                    new_value={
                        "request_number": req.request_number,
                        "category_code": cat.code,
                        "priority": req.priority,
                        "status": req.status,
                        "status_reason": req.status_reason,
                        "public_status_reason": req.public_status_reason,
                    },
                )
                await db.flush()
                await db.refresh(req)
                return await self._build_request_item(
                    db, req, include_staff_assignee_identity=False
                )
            except DBAPIError as exc:
                raise_service_conflict(exc, fallback_detail="Unable to create service request.")

    async def _load_owned_student_request(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        identity: UserIdentity,
        request_id: UUID,
        for_update: bool = False,
    ) -> StudentServiceRequest:
        stu = await self._resolve_student(db, tenant_id=tenant_id, user_id=identity.user_id)
        stmt = select(StudentServiceRequest).where(
            StudentServiceRequest.tenant_id == tenant_id,
            StudentServiceRequest.id == request_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        req = (await db.execute(stmt)).scalar_one_or_none()
        if req is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="STUDENT_SERVICE_REQUEST_NOT_FOUND",
                title="Request not found",
                detail="Student service request was not found.",
            )
        if req.student_id != stu.id or req.requester_user_id != identity.user_id:
            await record_authz_denial(
                self._db_manager,
                actor_user_id=identity.user_id,
                tenant_id=tenant_id,
                membership_id=identity.membership_id,
                action="student_service.self.view.denied",
                resource_type="student_service_request",
                resource_id=str(req.id),
                reason="Students may only access their own service requests.",
            )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="FORBIDDEN",
                title="Access denied",
                detail="You may only access your own service requests.",
            )
        return req

    async def get_my_request_detail(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        request_id: UUID,
    ) -> ServiceRequestDetailResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await self._require_perm(
                identity=identity,
                permission="student_service.self.view",
                owner_user_id=identity.user_id,
                resource_type="student_service_request",
                resource_id=request_id,
            )
            req = await self._load_owned_student_request(
                db,
                tenant_id=tenant_context.tenant_id,
                identity=identity,
                request_id=request_id,
            )
            return await self._build_request_detail(
                db,
                req,
                include_internal_notes=False,
                include_staff_assignee_identity=False,
            )

    async def post_my_message(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        request_id: UUID,
        payload: StudentMessageCreateRequest,
    ) -> ServiceRequestDetailResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await self._require_perm(
                identity=identity,
                permission="student_service.self.update",
                owner_user_id=identity.user_id,
                resource_type="student_service_request",
                resource_id=request_id,
            )
            req = await self._load_owned_student_request(
                db,
                tenant_id=tenant_context.tenant_id,
                identity=identity,
                request_id=request_id,
                for_update=True,
            )
            if req.status not in _ACTIVE_STATUSES:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="STUDENT_SERVICE_REQUEST_CLOSED",
                    title="Replies disabled",
                    detail=(f"Follow-up messages are not allowed while request is '{req.status}'."),
                )
            try:
                db.add(
                    StudentServiceMessage(
                        tenant_id=tenant_context.tenant_id,
                        request_id=req.id,
                        author_user_id=identity.user_id,
                        sender_role="student",
                        visibility="public",
                        body=payload.body,
                    )
                )
                if req.status == "waiting_for_student":
                    prev_status = req.status
                    prev_status_reason = req.status_reason
                    prev_public_status_reason = req.public_status_reason
                    reply_reason = "Student provided requested follow-up response"
                    req.status = "in_progress"
                    req.status_reason = reply_reason
                    req.public_status_reason = reply_reason
                    req.updated_by_user_id = identity.user_id
                    await db.flush()
                    self._add_status_history(
                        db,
                        tenant_id=tenant_context.tenant_id,
                        request_id=req.id,
                        from_status=prev_status,
                        to_status="in_progress",
                        actor_user_id=identity.user_id,
                        reason=reply_reason,
                        public_reason=reply_reason,
                    )
                    self._add_audit(
                        db,
                        tenant_id=tenant_context.tenant_id,
                        entity_type="request",
                        entity_id=req.id,
                        actor_user_id=identity.user_id,
                        action="request_student_replied",
                        previous_value={
                            "status": prev_status,
                            "priority": req.priority,
                            "status_reason": prev_status_reason,
                            "public_status_reason": prev_public_status_reason,
                        },
                        new_value={
                            "status": "in_progress",
                            "priority": req.priority,
                            "status_reason": reply_reason,
                            "public_status_reason": reply_reason,
                        },
                        reason=reply_reason,
                    )
                else:
                    self._add_audit(
                        db,
                        tenant_id=tenant_context.tenant_id,
                        entity_type="message",
                        entity_id=req.id,
                        actor_user_id=identity.user_id,
                        action="request_student_message_added",
                    )
                await db.flush()
                await db.refresh(req)
                return await self._build_request_detail(
                    db,
                    req,
                    include_internal_notes=False,
                    include_staff_assignee_identity=False,
                )
            except DBAPIError as exc:
                raise_service_conflict(exc, fallback_detail="Unable to post follow-up message.")

    async def withdraw_my_request(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        request_id: UUID,
        payload: StudentWithdrawRequest,
    ) -> ServiceRequestItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await self._require_perm(
                identity=identity,
                permission="student_service.self.update",
                owner_user_id=identity.user_id,
                resource_type="student_service_request",
                resource_id=request_id,
            )
            req = await self._load_owned_student_request(
                db,
                tenant_id=tenant_context.tenant_id,
                identity=identity,
                request_id=request_id,
                for_update=True,
            )
            if req.status not in _ACTIVE_STATUSES:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="STUDENT_SERVICE_INVALID_TRANSITION",
                    title="Cannot withdraw request",
                    detail=f"Requests in '{req.status}' status cannot be withdrawn.",
                )
            prev_status = req.status
            prev_status_reason = req.status_reason
            prev_public_status_reason = req.public_status_reason
            reason = payload.reason or "Withdrawn by student"
            now = datetime.now(UTC)
            req.status = "withdrawn"
            req.withdrawn_at = now
            req.status_reason = reason
            req.public_status_reason = reason
            req.updated_by_user_id = identity.user_id
            try:
                await db.flush()
                self._add_status_history(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    request_id=req.id,
                    from_status=prev_status,
                    to_status="withdrawn",
                    actor_user_id=identity.user_id,
                    reason=reason,
                    public_reason=reason,
                )
                self._add_audit(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="request",
                    entity_id=req.id,
                    actor_user_id=identity.user_id,
                    action="request_withdrawn",
                    previous_value={
                        "status": prev_status,
                        "priority": req.priority,
                        "status_reason": prev_status_reason,
                        "public_status_reason": prev_public_status_reason,
                    },
                    new_value={
                        "status": "withdrawn",
                        "priority": req.priority,
                        "status_reason": reason,
                        "public_status_reason": reason,
                    },
                    reason=reason,
                )
                await db.flush()
                await db.refresh(req)
                return await self._build_request_item(
                    db, req, include_staff_assignee_identity=False
                )
            except DBAPIError as exc:
                raise_service_conflict(exc, fallback_detail="Unable to withdraw request.")

    async def reopen_my_request(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        request_id: UUID,
        payload: StudentReopenRequest,
    ) -> ServiceRequestItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await self._require_perm(
                identity=identity,
                permission="student_service.self.update",
                owner_user_id=identity.user_id,
                resource_type="student_service_request",
                resource_id=request_id,
            )
            req = await self._load_owned_student_request(
                db,
                tenant_id=tenant_context.tenant_id,
                identity=identity,
                request_id=request_id,
                for_update=True,
            )
            if req.status != "resolved":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="STUDENT_SERVICE_INVALID_TRANSITION",
                    title="Request cannot be reopened",
                    detail="Only resolved requests may be reopened by a student.",
                )
            now = datetime.now(UTC)
            if req.reopen_count >= _REOPEN_MAX_COUNT:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="STUDENT_SERVICE_REOPEN_LIMIT_REACHED",
                    title="Reopen limit reached",
                    detail=f"Requests may be reopened at most {_REOPEN_MAX_COUNT} times.",
                )
            if req.resolved_at is not None and (now - req.resolved_at) > timedelta(
                days=_REOPEN_WINDOW_DAYS
            ):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="STUDENT_SERVICE_REOPEN_WINDOW_EXPIRED",
                    title="Reopen window expired",
                    detail=(
                        f"Resolved requests can only be reopened within {_REOPEN_WINDOW_DAYS} days."
                    ),
                )
            prev_status_reason = req.status_reason
            prev_public_status_reason = req.public_status_reason
            req.status = "in_progress"
            req.reopen_count += 1
            req.last_reopened_at = now
            req.status_reason = payload.reason
            req.public_status_reason = payload.reason
            req.updated_by_user_id = identity.user_id
            try:
                await db.flush()
                self._add_status_history(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    request_id=req.id,
                    from_status="resolved",
                    to_status="in_progress",
                    actor_user_id=identity.user_id,
                    reason=payload.reason,
                    public_reason=payload.reason,
                )
                self._add_audit(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="request",
                    entity_id=req.id,
                    actor_user_id=identity.user_id,
                    action="request_reopened_by_student",
                    previous_value={
                        "status": "resolved",
                        "priority": req.priority,
                        "status_reason": prev_status_reason,
                        "public_status_reason": prev_public_status_reason,
                        "reopen_count": req.reopen_count - 1,
                    },
                    new_value={
                        "status": "in_progress",
                        "priority": req.priority,
                        "status_reason": payload.reason,
                        "public_status_reason": payload.reason,
                        "reopen_count": req.reopen_count,
                    },
                    reason=payload.reason,
                )
                await db.flush()
                await db.refresh(req)
                return await self._build_request_item(
                    db, req, include_staff_assignee_identity=False
                )
            except DBAPIError as exc:
                raise_service_conflict(exc, fallback_detail="Unable to reopen service request.")

    # ------------------------------------------------------------------
    # Staff Request Queue, Assignment, Lifecycle & Messaging
    # ------------------------------------------------------------------

    async def list_requests(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        filters: ServiceRequestFilterParams,
        limit: int = 20,
        offset: int = 0,
    ) -> ServiceRequestListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            scope = self._resolve_scope_or_403(identity, "student_service.request.view")
            stmt = select(StudentServiceRequest).where(
                StudentServiceRequest.tenant_id == tenant_context.tenant_id
            )
            stmt = self._apply_request_scope_filter(stmt, scope=scope)
            if filters.status is not None:
                stmt = stmt.where(StudentServiceRequest.status == filters.status)
            if filters.category_id is not None:
                stmt = stmt.where(StudentServiceRequest.category_id == filters.category_id)
            if filters.priority is not None:
                stmt = stmt.where(StudentServiceRequest.priority == filters.priority)
            if filters.unassigned_only:
                stmt = stmt.where(StudentServiceRequest.assigned_to_user_id.is_(None))
            elif filters.assigned_to_user_id is not None:
                stmt = stmt.where(
                    StudentServiceRequest.assigned_to_user_id == filters.assigned_to_user_id
                )
            if filters.date_from is not None:
                start_dt = datetime.combine(filters.date_from, time.min, tzinfo=UTC)
                stmt = stmt.where(StudentServiceRequest.created_at >= start_dt)
            if filters.date_to is not None:
                end_dt = datetime.combine(filters.date_to, time.max, tzinfo=UTC)
                stmt = stmt.where(StudentServiceRequest.created_at <= end_dt)
            if filters.search:
                pattern = f"%{filters.search.strip()}%"
                stmt = stmt.where(
                    or_(
                        StudentServiceRequest.request_number.ilike(pattern),
                        StudentServiceRequest.subject.ilike(pattern),
                    )
                )

            total = int(
                (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
            )
            rows = (
                (
                    await db.execute(
                        stmt.order_by(StudentServiceRequest.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            items = [
                await self._build_request_item(db, r, include_staff_assignee_identity=True)
                for r in rows
            ]
            return ServiceRequestListResponse(items=items, total=total, limit=limit, offset=offset)

    async def _load_staff_request(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        identity: UserIdentity,
        request_id: UUID,
        permission: str,
        for_update: bool = False,
    ) -> StudentServiceRequest:
        stmt = select(StudentServiceRequest).where(
            StudentServiceRequest.tenant_id == tenant_id,
            StudentServiceRequest.id == request_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        req = (await db.execute(stmt)).scalar_one_or_none()
        if req is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="STUDENT_SERVICE_REQUEST_NOT_FOUND",
                title="Request not found",
                detail="Student service request was not found.",
            )
        await self._require_perm(
            identity=identity,
            permission=permission,
            department_id=req.department_id,
            resource_type="student_service_request",
            resource_id=req.id,
        )
        return req

    async def get_request_detail(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        request_id: UUID,
    ) -> ServiceRequestDetailResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            req = await self._load_staff_request(
                db,
                tenant_id=tenant_context.tenant_id,
                identity=identity,
                request_id=request_id,
                permission="student_service.request.view",
            )
            include_notes = self._has_perm(identity, "student_service.request.internal_note")
            return await self._build_request_detail(
                db,
                req,
                include_internal_notes=include_notes,
                include_staff_assignee_identity=True,
            )

    async def list_assignees(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        department_id: UUID | None = None,
    ) -> list[AssigneeCandidateItem]:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await self._require_perm(
                identity=identity,
                permission="student_service.request.assign",
                department_id=department_id,
            )
            scope = self._resolve_scope_or_403(identity, "student_service.request.assign")
            now = datetime.now(UTC)
            scope_cond = (
                and_(
                    MembershipRoleAssignment.scope_type == PermissionScope.INSTITUTION,
                    MembershipRoleAssignment.scope_id.is_(None),
                )
                if department_id is None
                else or_(
                    and_(
                        MembershipRoleAssignment.scope_type == PermissionScope.INSTITUTION,
                        MembershipRoleAssignment.scope_id.is_(None),
                    ),
                    and_(
                        MembershipRoleAssignment.scope_type == PermissionScope.DEPARTMENT,
                        MembershipRoleAssignment.scope_id == department_id,
                    ),
                )
            )
            _ = scope
            rows = (
                await db.execute(
                    select(
                        User.id,
                        User.full_name,
                        User.email,
                        Role.key,
                        Role.name,
                        MembershipRoleAssignment.scope_type,
                        MembershipRoleAssignment.scope_id,
                    )
                    .join(InstitutionalMembership, InstitutionalMembership.user_id == User.id)
                    .join(
                        MembershipRoleAssignment,
                        and_(
                            MembershipRoleAssignment.tenant_id == InstitutionalMembership.tenant_id,
                            MembershipRoleAssignment.membership_id == InstitutionalMembership.id,
                        ),
                    )
                    .join(Role, Role.id == MembershipRoleAssignment.role_id)
                    .join(RolePermission, RolePermission.role_id == Role.id)
                    .join(Permission, Permission.id == RolePermission.permission_id)
                    .where(
                        InstitutionalMembership.tenant_id == tenant_context.tenant_id,
                        InstitutionalMembership.status == "active",
                        or_(
                            InstitutionalMembership.starts_at.is_(None),
                            InstitutionalMembership.starts_at <= now,
                        ),
                        or_(
                            InstitutionalMembership.ends_at.is_(None),
                            InstitutionalMembership.ends_at > now,
                        ),
                        MembershipRoleAssignment.revoked_at.is_(None),
                        Role.scope_category == "institutional",
                        Permission.code.in_(
                            ("student_service.request.manage", "student_service.request.respond")
                        ),
                        scope_cond,
                    )
                    .order_by(User.full_name.asc())
                )
            ).all()
            seen: set[UUID] = set()
            result: list[AssigneeCandidateItem] = []
            for uid, fname, em, rkey, rname, stype, scid in rows:
                if uid in seen:
                    continue
                seen.add(uid)
                result.append(
                    AssigneeCandidateItem(
                        user_id=uid,
                        full_name=fname,
                        email=em,
                        role_key=rkey,
                        role_name=rname,
                        scope_type=stype,
                        scope_id=scid,
                    )
                )
            return result

    async def assign_request(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        request_id: UUID,
        payload: RequestAssignRequest,
    ) -> ServiceRequestItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            req = await self._load_staff_request(
                db,
                tenant_id=tenant_context.tenant_id,
                identity=identity,
                request_id=request_id,
                permission="student_service.request.assign",
                for_update=True,
            )
            if req.status in _TERMINAL_STATUSES:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="STUDENT_SERVICE_INVALID_TRANSITION",
                    title="Request already terminal",
                    detail=f"Cannot reassign a request in '{req.status}' status.",
                )

            scope = self._resolve_scope_or_403(identity, "student_service.request.assign")
            prev_dept = req.department_id
            prev_assignee = req.assigned_to_user_id

            target_dept = req.department_id
            if payload.clear_department:
                if not scope.institution_wide:
                    raise CampusOSError(
                        status_code=status.HTTP_403_FORBIDDEN,
                        code="FORBIDDEN",
                        title="Access denied",
                        detail="Department-scoped staff cannot move requests outside departments.",
                    )
                target_dept = None
            elif payload.department_id is not None:
                if not scope.institution_wide and payload.department_id not in scope.department_ids:
                    raise CampusOSError(
                        status_code=status.HTTP_403_FORBIDDEN,
                        code="FORBIDDEN",
                        title="Access denied",
                        detail="Cannot reassign request to another department outside your scope.",
                    )
                dept_ok = (
                    await db.execute(
                        select(Department.id).where(
                            Department.tenant_id == tenant_context.tenant_id,
                            Department.id == payload.department_id,
                            Department.status == "active",
                        )
                    )
                ).scalar_one_or_none()
                if dept_ok is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="STUDENT_SERVICE_DEPARTMENT_NOT_FOUND",
                        title="Department not found",
                        detail="Target department was not found or is inactive.",
                    )
                target_dept = payload.department_id

            target_assignee = req.assigned_to_user_id
            if payload.unassign_staff:
                target_assignee = None
            elif payload.assigned_to_user_id is not None:
                target_assignee = payload.assigned_to_user_id

            if target_dept == prev_dept and target_assignee == prev_assignee:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="STUDENT_SERVICE_ASSIGNMENT_UNCHANGED",
                    title="No assignment change",
                    detail="Target department and assignee match the current assignment.",
                )

            now = datetime.now(UTC)
            if target_assignee is None and target_dept is None:
                ev_type = "unassigned"
            elif prev_assignee is None and prev_dept is None:
                ev_type = "assigned"
            elif target_assignee is None and payload.unassign_staff and target_dept == prev_dept:
                ev_type = "unassigned"
            elif prev_assignee is None and target_assignee is not None and target_dept == prev_dept:
                ev_type = "assigned"
            else:
                ev_type = "reassigned"

            req.department_id = target_dept
            req.assigned_to_user_id = target_assignee
            req.assigned_at = now if target_assignee is not None else None
            req.assigned_by_user_id = identity.user_id if target_assignee is not None else None
            req.updated_by_user_id = identity.user_id

            try:
                await db.flush()
                db.add(
                    StudentServiceAssignment(
                        tenant_id=tenant_context.tenant_id,
                        request_id=req.id,
                        event_type=ev_type,
                        from_department_id=prev_dept,
                        to_department_id=target_dept,
                        from_assignee_user_id=prev_assignee,
                        to_assignee_user_id=target_assignee,
                        actor_user_id=identity.user_id,
                        reason=payload.reason,
                    )
                )
                self._add_audit(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="request",
                    entity_id=req.id,
                    actor_user_id=identity.user_id,
                    action=f"request_{ev_type}",
                    previous_value={
                        "department_id": str(prev_dept) if prev_dept else None,
                        "assigned_to_user_id": str(prev_assignee) if prev_assignee else None,
                    },
                    new_value={
                        "department_id": str(target_dept) if target_dept else None,
                        "assigned_to_user_id": str(target_assignee) if target_assignee else None,
                    },
                    reason=payload.reason,
                )
                await db.flush()
                await db.refresh(req)
                return await self._build_request_item(db, req, include_staff_assignee_identity=True)
            except DBAPIError as exc:
                raise_service_conflict(exc, fallback_detail="Unable to assign service request.")

    async def transition_request(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        request_id: UUID,
        payload: RequestTransitionRequest,
    ) -> ServiceRequestItem:
        async with self._db_manager.tenant_session(tenant_context) as db:
            req = await self._load_staff_request(
                db,
                tenant_id=tenant_context.tenant_id,
                identity=identity,
                request_id=request_id,
                permission="student_service.request.manage",
                for_update=True,
            )
            allowed_targets = _ALLOWED_STAFF_TRANSITIONS.get(req.status, frozenset())
            if payload.target_status not in allowed_targets:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="STUDENT_SERVICE_INVALID_TRANSITION",
                    title="Invalid status transition",
                    detail=f"Cannot move request from '{req.status}' to '{payload.target_status}'.",
                )
            if payload.target_status == "resolved":
                res_txt = payload.resolution_summary or req.resolution_summary
                if not res_txt or len(res_txt.strip()) < 5:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        code="STUDENT_SERVICE_RESOLUTION_REQUIRED",
                        title="Resolution summary required",
                        detail="Resolving a request requires a resolution summary (>= 5 chars).",
                    )
                req.resolution_summary = res_txt.strip()

            if payload.target_status == "cancelled":
                c_reason = payload.reason or payload.student_visible_reason
                if not c_reason or len(c_reason.strip()) < 3:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        code="STUDENT_SERVICE_CANCELLATION_REASON_REQUIRED",
                        title="Cancellation reason required",
                        detail="Cancelling a request requires a reason (>= 3 chars).",
                    )

            if payload.target_status == "in_progress" and req.status == "resolved":
                r_reason = payload.reason or payload.student_visible_reason
                if not r_reason or len(r_reason.strip()) < 3:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        code="STUDENT_SERVICE_REOPEN_REASON_REQUIRED",
                        title="Reopen reason required",
                        detail="Reopening a resolved request requires a brief reason.",
                    )
                req.reopen_count += 1
                req.last_reopened_at = datetime.now(UTC)

            now = datetime.now(UTC)
            prev_status = req.status
            prev_priority = req.priority
            prev_status_reason = req.status_reason
            prev_public_status_reason = req.public_status_reason
            effective_staff_reason = (
                payload.reason
                or payload.student_visible_reason
                or (payload.resolution_summary if payload.target_status == "resolved" else None)
            )
            req.status = payload.target_status
            if payload.priority is not None:
                req.priority = payload.priority
            req.status_reason = effective_staff_reason
            req.public_status_reason = payload.student_visible_reason
            if payload.target_status == "resolved":
                req.resolved_at = now
                req.resolved_by_user_id = identity.user_id
            elif payload.target_status == "closed":
                req.closed_at = now
                req.closed_by_user_id = identity.user_id
            elif payload.target_status == "cancelled":
                req.cancelled_at = now
            req.updated_by_user_id = identity.user_id

            try:
                await db.flush()
                self._add_status_history(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    request_id=req.id,
                    from_status=prev_status,
                    to_status=payload.target_status,
                    actor_user_id=identity.user_id,
                    reason=effective_staff_reason,
                    public_reason=payload.student_visible_reason,
                )
                self._add_audit(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="request",
                    entity_id=req.id,
                    actor_user_id=identity.user_id,
                    action=f"request_{payload.target_status}",
                    previous_value={
                        "status": prev_status,
                        "priority": prev_priority,
                        "status_reason": prev_status_reason,
                        "public_status_reason": prev_public_status_reason,
                    },
                    new_value={
                        "status": payload.target_status,
                        "priority": req.priority,
                        "status_reason": req.status_reason,
                        "public_status_reason": req.public_status_reason,
                    },
                    reason=effective_staff_reason,
                )
                await db.flush()
                await db.refresh(req)
                return await self._build_request_item(db, req, include_staff_assignee_identity=True)
            except DBAPIError as exc:
                raise_service_conflict(
                    exc, fallback_detail="Unable to update student service request status."
                )

    async def post_staff_message(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        request_id: UUID,
        payload: StaffMessageCreateRequest,
    ) -> ServiceRequestDetailResponse:
        required_perm = (
            "student_service.request.internal_note"
            if payload.visibility == "internal_note"
            else "student_service.request.respond"
        )
        async with self._db_manager.tenant_session(tenant_context) as db:
            req = await self._load_staff_request(
                db,
                tenant_id=tenant_context.tenant_id,
                identity=identity,
                request_id=request_id,
                permission=required_perm,
                for_update=True,
            )
            if req.status in _TERMINAL_STATUSES:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="STUDENT_SERVICE_REQUEST_CLOSED",
                    title="Request closed",
                    detail=f"Cannot add messages or notes while request is '{req.status}'.",
                )
            try:
                db.add(
                    StudentServiceMessage(
                        tenant_id=tenant_context.tenant_id,
                        request_id=req.id,
                        author_user_id=identity.user_id,
                        sender_role="staff",
                        visibility=payload.visibility,
                        body=payload.body,
                    )
                )
                self._add_audit(
                    db,
                    tenant_id=tenant_context.tenant_id,
                    entity_type="message",
                    entity_id=req.id,
                    actor_user_id=identity.user_id,
                    action=(
                        "request_internal_note_added"
                        if payload.visibility == "internal_note"
                        else "request_public_response_added"
                    ),
                )
                await db.flush()
                include_notes = self._has_perm(identity, "student_service.request.internal_note")
                return await self._build_request_detail(
                    db,
                    req,
                    include_internal_notes=include_notes,
                    include_staff_assignee_identity=True,
                )
            except DBAPIError as exc:
                raise_service_conflict(exc, fallback_detail="Unable to add staff response.")

    # ------------------------------------------------------------------
    # Workload Reports & Audit Events
    # ------------------------------------------------------------------

    async def get_summary_report(
        self, *, tenant_context: TenantContext, identity: UserIdentity
    ) -> StudentServicesSummaryResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            scope = self._resolve_scope_or_403(identity, "student_service.report.view")
            base = select(StudentServiceRequest).where(
                StudentServiceRequest.tenant_id == tenant_context.tenant_id
            )
            base = self._apply_request_scope_filter(base, scope=scope)
            reqs = (await db.execute(base)).scalars().all()

            counts = {
                "submitted": 0,
                "triaged": 0,
                "in_progress": 0,
                "waiting_for_student": 0,
                "resolved": 0,
                "closed": 0,
                "withdrawn": 0,
                "cancelled": 0,
            }
            unassigned_active = 0
            urgent_active = 0
            by_cat: dict[UUID, dict[str, int]] = {}
            for r in reqs:
                counts[r.status] = counts.get(r.status, 0) + 1
                if r.status in _ACTIVE_STATUSES:
                    if r.assigned_to_user_id is None:
                        unassigned_active += 1
                    if r.priority == "urgent":
                        urgent_active += 1
                bucket = by_cat.setdefault(r.category_id, {"total": 0, "open": 0})
                bucket["total"] += 1
                if r.status in _ACTIVE_STATUSES:
                    bucket["open"] += 1

            cat_stmt = select(StudentServiceCategory).where(
                StudentServiceCategory.tenant_id == tenant_context.tenant_id
            )
            if not scope.institution_wide:
                if scope.department_ids:
                    cat_stmt = cat_stmt.where(
                        or_(
                            StudentServiceCategory.department_id.is_(None),
                            StudentServiceCategory.department_id.in_(list(scope.department_ids)),
                        )
                    )
                else:
                    cat_stmt = cat_stmt.where(StudentServiceCategory.department_id.is_(None))
            cats = (
                (await db.execute(cat_stmt.order_by(StudentServiceCategory.display_order.asc())))
                .scalars()
                .all()
            )
            active_cats = sum(1 for c in cats if c.status == "active")
            breakdown = [
                CategoryBreakdownItem(
                    category_id=c.id,
                    category_code=c.code,
                    category_name=c.name,
                    total_requests=by_cat.get(c.id, {}).get("total", 0),
                    open_requests=by_cat.get(c.id, {}).get("open", 0),
                )
                for c in cats
                if c.id in by_cat or c.status == "active"
            ]

            return StudentServicesSummaryResponse(
                total_requests=len(reqs),
                submitted_count=counts["submitted"],
                triaged_count=counts["triaged"],
                in_progress_count=counts["in_progress"],
                waiting_for_student_count=counts["waiting_for_student"],
                resolved_count=counts["resolved"],
                closed_count=counts["closed"],
                withdrawn_count=counts["withdrawn"],
                cancelled_count=counts["cancelled"],
                unassigned_active_count=unassigned_active,
                urgent_active_count=urgent_active,
                active_categories_count=active_cats,
                category_breakdown=breakdown,
            )

    async def list_audit_events(
        self,
        *,
        tenant_context: TenantContext,
        identity: UserIdentity,
        entity_id: UUID | None = None,
        limit: int = 40,
        offset: int = 0,
    ) -> ServiceAuditEventListResponse:
        async with self._db_manager.tenant_session(tenant_context) as db:
            await self._require_perm(identity=identity, permission="audit.view")
            await self._require_perm(identity=identity, permission="student_service.report.view")
            scope = self._resolve_scope_or_403(identity, "student_service.report.view")

            stmt = (
                select(StudentServiceAuditEvent, User.full_name)
                .outerjoin(User, User.id == StudentServiceAuditEvent.actor_user_id)
                .where(StudentServiceAuditEvent.tenant_id == tenant_context.tenant_id)
            )
            if entity_id is not None:
                stmt = stmt.where(StudentServiceAuditEvent.entity_id == entity_id)
            if not scope.institution_wide:
                allowed_req_subq = select(StudentServiceRequest.id).where(
                    StudentServiceRequest.tenant_id == tenant_context.tenant_id,
                    StudentServiceRequest.department_id.in_(list(scope.department_ids)),
                )
                stmt = stmt.where(
                    and_(
                        StudentServiceAuditEvent.entity_type.in_(("request", "message")),
                        StudentServiceAuditEvent.entity_id.in_(allowed_req_subq),
                    )
                )

            total = int(
                (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
            )
            rows = (
                await db.execute(
                    stmt.order_by(StudentServiceAuditEvent.created_at.desc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
            return ServiceAuditEventListResponse(
                items=[
                    ServiceAuditEventItem(
                        id=ev.id,
                        tenant_id=ev.tenant_id,
                        entity_type=ev.entity_type,
                        entity_id=ev.entity_id,
                        actor_user_id=ev.actor_user_id,
                        actor_name=uname,
                        action=ev.action,
                        previous_value=ev.previous_value_json,
                        new_value=ev.new_value_json,
                        reason=ev.reason,
                        correlation_id=ev.correlation_id,
                        created_at=ev.created_at,
                    )
                    for ev, uname in rows
                ],
                total=total,
                limit=limit,
                offset=offset,
            )


_ = case  # keep case available for future SQL aggregations without unused import warnings
