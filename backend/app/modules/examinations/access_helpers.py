from datetime import UTC, datetime
from typing import Any, NoReturn
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, exists, or_, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.errors import CampusOSError
from app.core.logging import correlation_id_ctx
from app.core.security import PermissionScope, RoleKey, UserIdentity
from app.database.session import DatabaseManager
from app.modules.academics.models import CourseSection, Timetable, TimetableSession
from app.modules.access.catalog import ROLE_PERMISSION_MATRIX
from app.modules.access.dependencies import record_authz_denial
from app.modules.access.evaluator import ResourceTarget, evaluate_institutional_authorization
from app.modules.examinations.models import (
    Examination,
    ExaminationAuditEvent,
    ExaminationSession,
)


def extract_pg_detail(exc: DBAPIError) -> tuple[str, str, str]:
    cause = getattr(exc.orig, "__cause__", None)
    constraint = getattr(cause, "constraint_name", None) or getattr(
        exc.orig, "constraint_name", None
    )
    sqlstate = getattr(cause, "sqlstate", None) or getattr(exc.orig, "sqlstate", None)
    msg = str(exc.orig or exc)
    return (
        (constraint if isinstance(constraint, str) else ""),
        (sqlstate if isinstance(sqlstate, str) else ""),
        msg,
    )


def raise_exam_conflict(exc: DBAPIError, *, fallback_detail: str) -> NoReturn:
    constraint, sqlstate, msg = extract_pg_detail(exc)
    if sqlstate in {"40P01", "40001"}:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="EXAM_CONCURRENCY_CONFLICT",
            title="Concurrent Examination Modification",
            detail=(
                "A concurrent examination update or lifecycle transition conflicted with this "
                "operation. Please reload and retry."
            ),
        ) from exc
    if "uq_exam_cycles_tenant_code" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="EXAM_CYCLE_CODE_EXISTS",
            title="Duplicate Examination Cycle Code",
            detail="An examination cycle with this code already exists for this institution.",
        ) from exc
    if "uq_examinations_tenant_cycle_code" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="EXAM_CODE_EXISTS",
            title="Duplicate Examination Code",
            detail="An examination with this code already exists in this cycle.",
        ) from exc
    if "uq_exam_comp_tenant_exam_code" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="EXAM_COMPONENT_CODE_EXISTS",
            title="Duplicate Component Code",
            detail="An assessment component with this code already exists for this examination.",
        ) from exc
    if "uq_exam_cand_tenant_exam_student" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="EXAM_CANDIDATE_EXISTS",
            title="Candidate Already Exists",
            detail="This student is already registered as a candidate for this examination.",
        ) from exc
    if "uq_exam_seating_active_seat" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="EXAM_SEAT_ALREADY_OCCUPIED",
            title="Seat Already Occupied",
            detail="This seat code is already assigned in this examination session.",
        ) from exc
    if (
        "uq_exam_seating_active_cand" in constraint
        or "uq_exam_seating_active_exam_cand" in constraint
    ):
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="EXAM_CANDIDATE_ALREADY_SEATED",
            title="Candidate Already Seated",
            detail="This candidate already has an active seat assignment in this examination.",
        ) from exc
    if "EXAM_SESSION_CAPACITY_EXCEEDED" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="EXAM_SESSION_CAPACITY_EXCEEDED",
            title="Session Capacity Exceeded",
            detail=(
                "Assigned seats would exceed the allocated capacity of this examination session."
            ),
        ) from exc
    if "EXAM_SESSION_CANCELLED" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="EXAM_SESSION_CANCELLED",
            title="Examination Session Cancelled",
            detail="Seats cannot be assigned to a cancelled examination session.",
        ) from exc
    if "EXAM_MARK_OUT_OF_RANGE" in msg or "ck_exam_marks_value_bounds" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="EXAM_MARK_OUT_OF_RANGE",
            title="Marks Out of Range",
            detail="Entered marks must be between 0 and the assessment component maximum.",
        ) from exc
    if "EXAM_MARK_PUBLISHED_LOCKED" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="EXAM_MARK_PUBLISHED_LOCKED",
            title="Published Marks Locked",
            detail=(
                "Component marks are immutable after result publication. "
                "Use an authorized post-publication result correction workflow."
            ),
        ) from exc
    if "EXAM_RESULT_AUDIT_REQUIRED" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="EXAM_RESULT_AUDIT_REQUIRED",
            title="Published Result Audit Required",
            detail=(
                "Published result corrections require a matching audit event recorded "
                "in the same transaction."
            ),
        ) from exc
    if "EXAM_RESULT_PUBLISHED_IMMUTABLE" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="EXAM_RESULT_PUBLISHED_IMMUTABLE",
            title="Published Result Immutable",
            detail="Published results cannot be modified silently without audited correction.",
        ) from exc
    raise CampusOSError(
        status_code=status.HTTP_409_CONFLICT,
        code="EXAM_INTEGRITY_CONFLICT",
        title="Examination Integrity Conflict",
        detail=fallback_detail,
    ) from exc


def binding_covers_target(
    *,
    role_scope_type: PermissionScope,
    role_scope_id: UUID | None,
    department_id: UUID,
    course_id: UUID | None,
) -> bool:
    if role_scope_type == PermissionScope.INSTITUTION:
        return True
    if role_scope_type == PermissionScope.DEPARTMENT:
        return role_scope_id is not None and role_scope_id == department_id
    if role_scope_type == PermissionScope.COURSE:
        return role_scope_id is not None and course_id is not None and role_scope_id == course_id
    return False


def has_non_faculty_oversight(
    *,
    identity: UserIdentity,
    permission: str,
    department_id: UUID,
    course_id: UUID | None,
) -> bool:
    for binding in identity.roles:
        if binding.role == RoleKey.FACULTY:
            continue
        if permission not in ROLE_PERMISSION_MATRIX.get(binding.role, ()):
            continue
        if binding_covers_target(
            role_scope_type=binding.scope_type,
            role_scope_id=binding.scope_id,
            department_id=department_id,
            course_id=course_id,
        ):
            return True
    return False


def oversight_scope_breakdown(
    *,
    identity: UserIdentity,
    permission: str,
) -> tuple[bool, set[UUID], set[UUID], bool, set[UUID], set[UUID]]:
    """
    Separate non-faculty institutional/departmental oversight bindings from `RoleKey.FACULTY`
    bindings so faculty users only view/enter marks on assigned examinations/sections/sittings.
    """
    oversight_inst = False
    oversight_depts: set[UUID] = set()
    oversight_courses: set[UUID] = set()
    faculty_inst = False
    faculty_depts: set[UUID] = set()
    faculty_courses: set[UUID] = set()

    for binding in identity.roles:
        if permission not in ROLE_PERMISSION_MATRIX.get(binding.role, ()):
            continue
        if binding.role == RoleKey.FACULTY:
            if binding.scope_type == PermissionScope.INSTITUTION:
                faculty_inst = True
            elif binding.scope_type == PermissionScope.DEPARTMENT and binding.scope_id is not None:
                faculty_depts.add(binding.scope_id)
            elif binding.scope_type == PermissionScope.COURSE and binding.scope_id is not None:
                faculty_courses.add(binding.scope_id)
        else:
            if binding.scope_type == PermissionScope.INSTITUTION:
                oversight_inst = True
            elif binding.scope_type == PermissionScope.DEPARTMENT and binding.scope_id is not None:
                oversight_depts.add(binding.scope_id)
            elif binding.scope_type == PermissionScope.COURSE and binding.scope_id is not None:
                oversight_courses.add(binding.scope_id)

    return (
        oversight_inst,
        oversight_depts,
        oversight_courses,
        faculty_inst,
        faculty_depts,
        faculty_courses,
    )


async def is_faculty_assigned_to_exam(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    user_id: UUID,
    exam: Examination,
) -> bool:
    if exam.primary_examiner_user_id == user_id:
        return True
    section_match = (
        await db.execute(
            select(CourseSection.id).where(
                CourseSection.tenant_id == tenant_id,
                CourseSection.id == exam.course_section_id,
                CourseSection.faculty_user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if section_match is not None:
        return True
    invig_match = (
        await db.execute(
            select(ExaminationSession.id).where(
                ExaminationSession.tenant_id == tenant_id,
                ExaminationSession.examination_id == exam.id,
                ExaminationSession.invigilator_user_id == user_id,
                ExaminationSession.status != "cancelled",
            )
        )
    ).scalar_one_or_none()
    if invig_match is not None:
        return True
    tt_match = (
        await db.execute(
            select(TimetableSession.id)
            .join(
                Timetable,
                and_(
                    Timetable.tenant_id == TimetableSession.tenant_id,
                    Timetable.id == TimetableSession.timetable_id,
                ),
            )
            .where(
                TimetableSession.tenant_id == tenant_id,
                TimetableSession.course_section_id == exam.course_section_id,
                TimetableSession.faculty_user_id == user_id,
                Timetable.status == "published",
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return tt_match is not None


def exam_assignment_filter_clause(identity: UserIdentity, permission: str) -> Any:
    """
    SQLAlchemy predicate constraining visible/accessible `Examination` rows strictly to
    the caller's oversight scopes + assigned faculty classes/exams.
    """
    (
        oversight_inst,
        oversight_depts,
        oversight_courses,
        faculty_inst,
        faculty_depts,
        faculty_courses,
    ) = oversight_scope_breakdown(identity=identity, permission=permission)

    if oversight_inst:
        return None

    clauses: list[Any] = []
    if oversight_depts:
        clauses.append(Examination.department_id.in_(oversight_depts))
    if oversight_courses:
        clauses.append(Examination.course_id.in_(oversight_courses))

    has_faculty_perm = faculty_inst or bool(faculty_depts) or bool(faculty_courses)
    if has_faculty_perm:
        invig_sess = aliased(ExaminationSession)
        tt_sess = aliased(TimetableSession)
        tt = aliased(Timetable)
        assigned_clause = or_(
            Examination.primary_examiner_user_id == identity.user_id,
            CourseSection.faculty_user_id == identity.user_id,
            exists(
                select(invig_sess.id)
                .where(
                    invig_sess.tenant_id == Examination.tenant_id,
                    invig_sess.examination_id == Examination.id,
                    invig_sess.invigilator_user_id == identity.user_id,
                    invig_sess.status != "cancelled",
                )
                .correlate(Examination)
            ),
            exists(
                select(tt_sess.id)
                .join(
                    tt,
                    and_(
                        tt.tenant_id == tt_sess.tenant_id,
                        tt.id == tt_sess.timetable_id,
                    ),
                )
                .where(
                    tt_sess.tenant_id == Examination.tenant_id,
                    tt_sess.course_section_id == Examination.course_section_id,
                    tt_sess.faculty_user_id == identity.user_id,
                    tt.status == "published",
                )
                .correlate(Examination)
            ),
        )
        if faculty_inst:
            clauses.append(assigned_clause)
        else:
            sub_clauses: list[Any] = []
            if faculty_depts:
                sub_clauses.append(Examination.department_id.in_(faculty_depts))
            if faculty_courses:
                sub_clauses.append(Examination.course_id.in_(faculty_courses))
            clauses.append(and_(assigned_clause, or_(*sub_clauses)))

    if not clauses:
        return Examination.id.is_(None)
    return or_(*clauses)


async def assert_exam_access(
    db: AsyncSession,
    *,
    identity: UserIdentity,
    tenant_id: UUID,
    permission: str,
    exam: Examination,
    db_manager: DatabaseManager | None = None,
) -> None:
    target = ResourceTarget(
        tenant_id=tenant_id,
        department_id=exam.department_id,
        course_id=exam.course_id,
    )
    decision = evaluate_institutional_authorization(
        identity=identity,
        permission=permission,
        target=target,
    )
    if not decision.allowed:
        if db_manager is not None:
            await record_authz_denial(
                db_manager,
                actor_user_id=identity.user_id,
                tenant_id=tenant_id,
                membership_id=identity.membership_id,
                action=f"authz.denied.{permission}",
                resource_type="examination",
                resource_id=str(exam.id),
                reason=decision.reason,
            )
        raise CampusOSError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="FORBIDDEN_SCOPE",
            title="Insufficient Examination Permissions",
            detail="You are not authorized to access this examination.",
        )

    if has_non_faculty_oversight(
        identity=identity,
        permission=permission,
        department_id=exam.department_id,
        course_id=exam.course_id,
    ):
        return

    if await is_faculty_assigned_to_exam(
        db, tenant_id=tenant_id, user_id=identity.user_id, exam=exam
    ):
        return

    if db_manager is not None:
        await record_authz_denial(
            db_manager,
            actor_user_id=identity.user_id,
            tenant_id=tenant_id,
            membership_id=identity.membership_id,
            action=f"authz.denied.{permission}",
            resource_type="examination",
            resource_id=str(exam.id),
            reason="Faculty user is not assigned to this examination or section.",
        )
    raise CampusOSError(
        status_code=status.HTTP_403_FORBIDDEN,
        code="EXAM_FACULTY_ASSIGNMENT_REQUIRED",
        title="Examination Assignment Required",
        detail="Faculty members may only access examinations they are assigned to.",
    )


def can_view_informational_attendance(
    *,
    identity: UserIdentity,
    tenant_id: UUID,
    department_id: UUID,
    course_id: UUID,
) -> bool:
    """
    Attendance summary during examination eligibility checks is strictly informational-only
    and visible ONLY when the caller also holds `attendance.report.view` in matching scope.
    """
    decision = evaluate_institutional_authorization(
        identity=identity,
        permission="attendance.report.view",
        target=ResourceTarget(
            tenant_id=tenant_id,
            department_id=department_id,
            course_id=course_id,
        ),
    )
    return decision.allowed


def add_exam_audit_event(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_user_id: UUID | None,
    action: str,
    cycle_id: UUID | None = None,
    examination_id: UUID | None = None,
    examination_session_id: UUID | None = None,
    candidate_id: UUID | None = None,
    mark_id: UUID | None = None,
    result_id: UUID | None = None,
    student_id: UUID | None = None,
    previous_value: dict[str, Any] | None = None,
    new_value: dict[str, Any] | None = None,
    reason: str | None = None,
) -> None:
    db.add(
        ExaminationAuditEvent(
            tenant_id=tenant_id,
            cycle_id=cycle_id,
            examination_id=examination_id,
            examination_session_id=examination_session_id,
            candidate_id=candidate_id,
            mark_id=mark_id,
            result_id=result_id,
            student_id=student_id,
            actor_user_id=actor_user_id,
            action=action,
            previous_value_json=previous_value,
            new_value_json=new_value,
            reason=reason,
            correlation_id=correlation_id_ctx.get(),
            created_at=datetime.now(UTC),
        )
    )
