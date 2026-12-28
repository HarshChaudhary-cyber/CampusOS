"""Shared persistence, RBAC, counter, audit, and eligibility helpers for Placement."""

import zlib
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, NoReturn
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, exists, func, or_, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.logging import correlation_id_ctx
from app.core.security import UserIdentity
from app.database.session import DatabaseManager
from app.modules.academics.models import Program
from app.modules.access.dependencies import record_authz_denial
from app.modules.access.evaluator import (
    InstitutionalScopeFilter,
    ResourceTarget,
    evaluate_institutional_authorization,
    resolve_institutional_scope_filter,
)
from app.modules.access.models import Department
from app.modules.examinations.models import ExaminationResult
from app.modules.placement.eligibility import (
    EligibilityResult,
    OpportunityCriteriaSnapshot,
    StudentAcademicSnapshot,
    evaluate_student_eligibility,
)
from app.modules.placement.models import (
    PlacementApplication,
    PlacementApplicationStatusHistory,
    PlacementAuditEvent,
    PlacementDrive,
    PlacementDriveOpportunity,
    PlacementOpportunity,
)
from app.modules.sis.models import Student, StudentAcademicAssociation

_COUNTER_PREFIXES: dict[str, str] = {
    "employer": "EMPR",
    "opportunity": "OPP",
    "drive": "DRV",
    "application": "PLC",
    "offer": "OFR",
    "outcome": "OUT",
}


def extract_pg_detail(exc: DBAPIError) -> tuple[str, str, str]:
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


def raise_placement_conflict(exc: DBAPIError, *, fallback_detail: str) -> NoReturn:
    constraint, sqlstate, msg = extract_pg_detail(exc)
    if sqlstate in {"40P01", "40001"}:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="PLACEMENT_CONCURRENT_CONFLICT",
            title="Concurrent placement update conflict",
            detail="A concurrent placement change is in progress; please retry cleanly.",
        ) from exc
    if "uq_plc_employers_active_norm_name" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="PLACEMENT_DUPLICATE_EMPLOYER",
            title="Duplicate active employer",
            detail=(
                "An active employer with this normalized name already exists in this university."
            ),
        ) from exc
    if "uq_plc_contacts_active_email" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="PLACEMENT_DUPLICATE_CONTACT",
            title="Duplicate employer contact email",
            detail="An active contact with this email already exists for this employer.",
        ) from exc
    if "uq_plc_apps_no_drive_active" in constraint or "uq_plc_apps_with_drive_active" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="PLACEMENT_DUPLICATE_APPLICATION",
            title="Duplicate placement application",
            detail="You already hold an active application for this opportunity/drive.",
        ) from exc
    if "uq_plc_offers_one_active_per_app" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="PLACEMENT_ACTIVE_OFFER_EXISTS",
            title="Active offer already exists",
            detail="This application already has an active or accepted offer.",
        ) from exc
    if "uq_plc_stages_opp_order" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="PLACEMENT_STAGE_ORDER_CONFLICT",
            title="Duplicate interview stage order",
            detail="This opportunity already has an interview stage with that sequence order.",
        ) from exc
    if "PLACEMENT_VACANCY_LIMIT_REACHED" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="PLACEMENT_VACANCY_LIMIT_REACHED",
            title="Opportunity vacancies filled",
            detail="All available vacancies for this opportunity have already been allocated.",
        ) from exc
    if "PLACEMENT_APPLICATION_WINDOW_CLOSED" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="PLACEMENT_APPLICATION_WINDOW_CLOSED",
            title="Application window closed",
            detail=(
                "Applications cannot be submitted outside the active opportunity or drive window."
            ),
        ) from exc
    if "PLACEMENT_VERIFIER_PERMISSION_DENIED" in msg:
        detail = (
            msg.split("PLACEMENT_VERIFIER_PERMISSION_DENIED:", 1)[-1].strip()
            if "PLACEMENT_VERIFIER_PERMISSION_DENIED:" in msg
            else msg
        )
        raise CampusOSError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="PLACEMENT_VERIFIER_PERMISSION_DENIED",
            title="Verifier lacks authorization",
            detail=detail.splitlines()[0],
        ) from exc
    if "PLACEMENT_STUDENT_INELIGIBLE" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="PLACEMENT_STUDENT_INELIGIBLE",
            title="Student ineligible for opportunity",
            detail="Ineligible applications cannot be submitted or advanced past draft.",
        ) from exc
    if "PLACEMENT_OFFER_DEADLINE_PASSED" in msg:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="PLACEMENT_OFFER_DEADLINE_PASSED",
            title="Offer response deadline passed",
            detail="Cannot accept this offer because the response deadline has passed.",
        ) from exc
    for marker in (
        "PLACEMENT_EMPLOYER_INACTIVE",
        "PLACEMENT_INVALID_OPPORTUNITY_TRANSITION",
        "PLACEMENT_INVALID_DRIVE_TRANSITION",
        "PLACEMENT_DRIVE_EMPLOYER_MISMATCH",
        "PLACEMENT_DRIVE_OPPORTUNITY_NOT_LINKED",
        "PLACEMENT_INVALID_APPLICATION_TRANSITION",
        "PLACEMENT_OPPORTUNITY_NOT_OPEN",
        "PLACEMENT_DRIVE_NOT_OPEN",
        "PLACEMENT_INTERVIEW_INVALID_APP_STATE",
        "PLACEMENT_OFFER_EMPLOYER_MISMATCH",
        "PLACEMENT_OFFER_REQUIRES_SELECTED",
        "PLACEMENT_INVALID_OFFER_TRANSITION",
        "PLACEMENT_OUTCOME_REQUIRES_ACCEPTED_OFFER",
        "PLACEMENT_OUTCOME_CORRECTION_REASON_REQUIRED",
        "PLACEMENT_UNVERIFIED_INITIAL_ELIGIBILITY",
        "PLACEMENT_ELIGIBILITY_REVIEW_PENDING",
        "PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_REQUIRED",
        "PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_IMMUTABLE",
        "PLACEMENT_INVALID_VERIFIER_MEMBERSHIP",
        "PLACEMENT_SELF_ELIGIBILITY_VERIFICATION_FORBIDDEN",
        "PLACEMENT_ELIGIBILITY_AUDIT_REQUIRED",
    ):
        if marker in msg:
            detail = msg.split(f"{marker}:", 1)[-1].strip() if f"{marker}:" in msg else msg
            raise CampusOSError(
                status_code=status.HTTP_409_CONFLICT,
                code=marker,
                title="Placement workflow conflict",
                detail=detail.splitlines()[0],
            ) from exc
    if sqlstate in {"23505", "23503"}:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="PLACEMENT_INTEGRITY_CONFLICT",
            title="Placement data constraint conflict",
            detail=fallback_detail,
        ) from exc
    raise CampusOSError(
        status_code=status.HTTP_409_CONFLICT,
        code="PLACEMENT_CONFLICT",
        title="Placement conflict",
        detail=fallback_detail,
    ) from exc


async def allocate_placement_code(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    counter_type: str,
    year_num: int | None = None,
) -> str:
    prefix = _COUNTER_PREFIXES[counter_type]
    yr = str(year_num or datetime.now(UTC).year)
    seq = (
        await db.execute(
            text(
                "INSERT INTO placement_counters "
                "(id, tenant_id, counter_type, period_key, last_seq) "
                "VALUES (gen_random_uuid(), :tid, :ctype, :pkey, 1) "
                "ON CONFLICT (tenant_id, counter_type, period_key) DO UPDATE "
                "SET last_seq = placement_counters.last_seq + 1, updated_at = now() "
                "RETURNING last_seq"
            ),
            {"tid": tenant_id, "ctype": counter_type, "pkey": yr},
        )
    ).scalar_one()
    return f"{prefix}-{yr}-{int(seq):06d}"


async def acquire_placement_app_advisory_lock(
    db: AsyncSession, *, student_id: UUID, opportunity_id: UUID
) -> None:
    """Serialize concurrent duplicate application creations/submissions for one student+opp."""
    lock_key = zlib.crc32(f"{student_id}:{opportunity_id}".encode()) & 0x7FFFFFFF
    await db.execute(
        text("SELECT pg_advisory_xact_lock(:ns, :k)"),
        {"ns": 0x504C434D, "k": int(lock_key)},
    )


async def add_placement_audit_event(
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
        PlacementAuditEvent(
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


async def add_application_history(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    application_id: UUID,
    from_status: str | None,
    to_status: str,
    reason: str | None,
    actor_user_id: UUID | None,
) -> None:
    db.add(
        PlacementApplicationStatusHistory(
            tenant_id=tenant_id,
            application_id=application_id,
            from_status=from_status,
            to_status=to_status,
            reason=reason,
            actor_user_id=actor_user_id,
        )
    )


async def require_placement_perm(
    db_manager: DatabaseManager,
    *,
    identity: UserIdentity,
    permission: str,
    department_id: UUID | None = None,
    owner_user_id: UUID | None = None,
    resource_type: str = "placement",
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
            db_manager,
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


def resolve_placement_scope_or_403(
    identity: UserIdentity, permission: str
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


def has_perm(identity: UserIdentity, permission: str) -> bool:
    return evaluate_institutional_authorization(
        identity=identity,
        permission=permission,
        target=ResourceTarget(tenant_id=identity.tenant_id),
    ).allowed


async def resolve_student_for_user(db: AsyncSession, *, tenant_id: UUID, user_id: UUID) -> Student:
    student = (
        await db.execute(
            select(Student).where(
                Student.tenant_id == tenant_id,
                Student.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if student is None:
        raise CampusOSError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="PLACEMENT_STUDENT_RECORD_NOT_FOUND",
            title="Student record not linked",
            detail="No student record is linked to your institutional account.",
        )
    return student


async def build_student_academic_snapshot(
    db: AsyncSession, *, tenant_id: UUID, student: Student
) -> StudentAcademicSnapshot:
    assoc_row = (
        await db.execute(
            select(StudentAcademicAssociation, Department, Program)
            .join(
                Department,
                and_(
                    Department.tenant_id == StudentAcademicAssociation.tenant_id,
                    Department.id == StudentAcademicAssociation.department_id,
                ),
            )
            .join(
                Program,
                and_(
                    Program.tenant_id == StudentAcademicAssociation.tenant_id,
                    Program.id == StudentAcademicAssociation.program_id,
                ),
            )
            .where(
                StudentAcademicAssociation.tenant_id == tenant_id,
                StudentAcademicAssociation.student_id == student.id,
            )
            .order_by(
                StudentAcademicAssociation.is_primary.desc(),
                StudentAcademicAssociation.effective_from.desc(),
            )
            .limit(1)
        )
    ).first()

    dept_id: UUID | None = None
    dept_code: str | None = None
    prog_id: UUID | None = None
    prog_code: str | None = None
    cohort_label: str | None = None
    academic_status: str | None = None
    if assoc_row is not None:
        assoc, dept, prog = assoc_row
        dept_id = assoc.department_id
        dept_code = dept.code
        prog_id = assoc.program_id
        prog_code = prog.code
        cohort_label = assoc.cohort_label
        academic_status = assoc.academic_status

    # Count only approved+published exam records as informational context.
    # CampusOS does not yet have an authoritative credit-weighted cumulative
    # percentage table, cumulative CGPA ledger, or course-level active backlog
    # progression register (historical fail/absent/incomplete rows may have retakes
    # or excused deferrals), so authoritative aggregates remain None and trigger
    # manual verification (`requires_review`) instead of fabricating/mis-rejecting.
    pub_count = int(
        (
            await db.execute(
                select(func.count(ExaminationResult.id)).where(
                    ExaminationResult.tenant_id == tenant_id,
                    ExaminationResult.student_id == student.id,
                    ExaminationResult.is_published.is_(True),
                    ExaminationResult.approval_status == "approved",
                )
            )
        ).scalar_one()
    )

    return StudentAcademicSnapshot(
        student_id=student.id,
        student_number=student.student_number,
        student_status=student.status,
        department_id=dept_id,
        department_code=dept_code,
        program_id=prog_id,
        program_code=prog_code,
        cohort_label=cohort_label,
        academic_status=academic_status,
        published_exam_count=pub_count,
        authoritative_cumulative_percentage=None,
        authoritative_percentage_source=None,
        authoritative_active_backlogs=None,
        authoritative_backlog_source=None,
        cumulative_cgpa=None,
        cumulative_cgpa_source=None,
    )


async def evaluate_opportunity_eligibility_for_student(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    student: Student,
    opp: PlacementOpportunity,
    drive: PlacementDrive | None = None,
) -> EligibilityResult:
    if drive is not None:
        linked = (
            await db.execute(
                select(PlacementDriveOpportunity.id).where(
                    PlacementDriveOpportunity.tenant_id == tenant_id,
                    PlacementDriveOpportunity.drive_id == drive.id,
                    PlacementDriveOpportunity.opportunity_id == opp.id,
                )
            )
        ).scalar_one_or_none()
        if linked is None:
            raise CampusOSError(
                status_code=status.HTTP_409_CONFLICT,
                code="PLACEMENT_DRIVE_OPPORTUNITY_NOT_LINKED",
                title="Opportunity not in placement drive",
                detail="The specified opportunity is not linked to this placement drive.",
            )

    stu_snap = await build_student_academic_snapshot(db, tenant_id=tenant_id, student=student)
    criteria = OpportunityCriteriaSnapshot(
        opportunity_id=opp.id,
        opportunity_criteria_version=opp.criteria_version,
        eligible_department_ids=tuple(
            UUID(str(x)) for x in (opp.eligible_department_ids_json or [])
        ),
        eligible_program_ids=tuple(UUID(str(x)) for x in (opp.eligible_program_ids_json or [])),
        eligible_cohorts=tuple(str(x) for x in (opp.eligible_cohorts_json or [])),
        min_cgpa=opp.min_cgpa,
        min_percentage_score=opp.min_percentage_score,
        max_active_backlogs=opp.max_active_backlogs,
        drive_id=drive.id if drive else None,
        drive_criteria_version=drive.criteria_version if drive else None,
        drive_department_ids=tuple(
            UUID(str(x)) for x in ((drive.participating_department_ids_json if drive else []) or [])
        ),
        drive_program_ids=tuple(
            UUID(str(x)) for x in ((drive.participating_program_ids_json if drive else []) or [])
        ),
        drive_cohorts=tuple(str(x) for x in ((drive.eligible_cohorts_json if drive else []) or [])),
        drive_min_cgpa=drive.min_cgpa_override if drive else None,
        drive_min_percentage=drive.min_percentage_override if drive else None,
        drive_max_backlogs=drive.max_backlogs_override if drive else None,
    )
    return evaluate_student_eligibility(student=stu_snap, criteria=criteria)


CATALOG_VISIBLE_OPPORTUNITY_STATUSES: tuple[str, ...] = ("open", "closed", "filled")
STUDENT_VISIBLE_OPPORTUNITY_STATUSES: tuple[str, ...] = ("open", "closed", "filled")
CATALOG_VISIBLE_DRIVE_STATUSES: tuple[str, ...] = (
    "scheduled",
    "open",
    "in_progress",
    "completed",
    "closed",
)
STUDENT_VISIBLE_DRIVE_STATUSES: tuple[str, ...] = (
    "scheduled",
    "open",
    "in_progress",
    "completed",
)


def is_opportunity_institution_wide(opp: PlacementOpportunity) -> bool:
    return opp.department_id is None and len(opp.eligible_department_ids_json or []) == 0


def is_drive_institution_wide(drv: PlacementDrive) -> bool:
    return len(drv.participating_department_ids_json or []) == 0


def opportunity_visibility_conditions(*, identity: UserIdentity) -> list[Any]:
    """
    SQL-side visibility and department-scope filter for `placement_opportunities`.

    Operational staff (`placement.opportunity.manage`) see all lifecycle statuses
    institution-wide. Catalog-only callers (`placement.opportunity.view` without manage)
    and Students (`placement.self.view`) never see draft/cancelled/archived postings,
    and Department Heads only see postings targeting their department(s) or explicitly
    classified as institution-wide.
    """
    if has_perm(identity, "placement.opportunity.manage"):
        return []

    if has_perm(identity, "placement.opportunity.view"):
        conds: list[Any] = [PlacementOpportunity.status.in_(CATALOG_VISIBLE_OPPORTUNITY_STATUSES)]
        scope = resolve_institutional_scope_filter(
            identity=identity, permission="placement.opportunity.view"
        )
        if not scope.has_access:
            return [or_(False)]
        if scope.institution_wide:
            return conds
        if not scope.department_ids:
            return [or_(False)]
        dept_list = list(scope.department_ids)
        conds.append(
            or_(
                PlacementOpportunity.department_id.in_(dept_list),
                or_(
                    *(
                        PlacementOpportunity.eligible_department_ids_json.contains([str(d)])
                        for d in dept_list
                    )
                ),
                and_(
                    PlacementOpportunity.department_id.is_(None),
                    func.jsonb_array_length(PlacementOpportunity.eligible_department_ids_json) == 0,
                ),
            )
        )
        return conds

    if has_perm(identity, "placement.self.view"):
        return [PlacementOpportunity.status.in_(STUDENT_VISIBLE_OPPORTUNITY_STATUSES)]

    return [or_(False)]


def drive_visibility_conditions(*, identity: UserIdentity) -> list[Any]:
    """
    SQL-side visibility and department-scope filter for `placement_drives`.

    Distinguishes operational drive managers (`placement.drive.manage`), department-scoped
    oversight (`DEPARTMENT_HEAD`), faculty/registrar catalog views, and students.
    """
    if has_perm(identity, "placement.drive.manage"):
        return []

    if has_perm(identity, "placement.drive.view"):
        conds: list[Any] = [PlacementDrive.status.in_(CATALOG_VISIBLE_DRIVE_STATUSES)]
        scope = resolve_institutional_scope_filter(
            identity=identity, permission="placement.drive.view"
        )
        if not scope.has_access:
            return [or_(False)]
        if scope.institution_wide:
            return conds
        if not scope.department_ids:
            return [or_(False)]
        dept_list = list(scope.department_ids)
        opp_vis = opportunity_visibility_conditions(identity=identity)
        has_any_linked_opp = exists(
            select(PlacementDriveOpportunity.id).where(
                PlacementDriveOpportunity.tenant_id == PlacementDrive.tenant_id,
                PlacementDriveOpportunity.drive_id == PlacementDrive.id,
            )
        )
        has_visible_linked_opp = exists(
            select(PlacementDriveOpportunity.id)
            .join(
                PlacementOpportunity,
                and_(
                    PlacementOpportunity.tenant_id == PlacementDriveOpportunity.tenant_id,
                    PlacementOpportunity.id == PlacementDriveOpportunity.opportunity_id,
                ),
            )
            .where(
                PlacementDriveOpportunity.tenant_id == PlacementDrive.tenant_id,
                PlacementDriveOpportunity.drive_id == PlacementDrive.id,
                *opp_vis,
            )
        )
        conds.append(
            or_(
                *(
                    PlacementDrive.participating_department_ids_json.contains([str(d)])
                    for d in dept_list
                ),
                and_(
                    func.jsonb_array_length(PlacementDrive.participating_department_ids_json) == 0,
                    or_(~has_any_linked_opp, has_visible_linked_opp),
                ),
            )
        )
        return conds

    if has_perm(identity, "placement.self.view"):
        return [PlacementDrive.status.in_(STUDENT_VISIBLE_DRIVE_STATUSES)]

    return [or_(False)]


def apply_application_department_scope_filter(stmt: Any, *, scope: InstitutionalScopeFilter) -> Any:
    if scope.institution_wide:
        return stmt
    if scope.department_ids:
        return stmt.where(PlacementApplication.department_id.in_(list(scope.department_ids)))
    return stmt.where(or_(False))


def money_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return f"{value.quantize(Decimal('0.01'))}"
