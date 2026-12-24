from datetime import date
from typing import NoReturn
from uuid import UUID

from fastapi import status
from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.logging import correlation_id_ctx
from app.core.security import UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.academics.models import (
    AcademicTerm,
    AcademicYear,
    Course,
    Program,
    ProgramCurriculum,
)
from app.modules.academics.schemas import (
    AcademicLifecycleStatusRequest,
    AcademicTermCreateRequest,
    AcademicTermItem,
    AcademicTermUpdateRequest,
    AcademicYearCreateRequest,
    AcademicYearItem,
    AcademicYearUpdateRequest,
    CourseCreateRequest,
    CourseItem,
    CourseUpdateRequest,
    CurriculumCreateRequest,
    CurriculumEntryItem,
    CurriculumUpdateRequest,
    ProgramCreateRequest,
    ProgramItem,
    ProgramUpdateRequest,
)
from app.modules.access.evaluator import (
    ResourceTarget,
    evaluate_institutional_authorization,
    resolve_institutional_scope_filter,
)
from app.modules.access.models import AuthzAuditEvent, Department

_ALLOWED_ACADEMIC_LIFECYCLE_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"active", "archived"}),
    "active": frozenset({"completed"}),
    "completed": frozenset({"archived"}),
    "archived": frozenset(),
}

_LIFECYCLE_AUDIT_ACTIONS: dict[tuple[str, str], str] = {
    ("year", "active"): "academic.year.activated",
    ("year", "completed"): "academic.year.completed",
    ("year", "archived"): "academic.year.archived",
    ("term", "active"): "academic.term.activated",
    ("term", "completed"): "academic.term.completed",
    ("term", "archived"): "academic.term.archived",
}


def _extract_constraint_name(exc: IntegrityError) -> str:
    cause = getattr(exc.orig, "__cause__", None)
    name = getattr(cause, "constraint_name", None) or getattr(exc.orig, "constraint_name", None)
    if isinstance(name, str) and name:
        return name
    return str(exc.orig or exc)


def _raise_academic_conflict(exc: IntegrityError, *, fallback_detail: str) -> NoReturn:
    constraint = _extract_constraint_name(exc)
    if "excl_academic_years_no_overlap" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="ACADEMIC_YEAR_OVERLAP",
            title="Overlapping Academic Year",
            detail="Date range overlaps with an existing non-archived academic year.",
        ) from exc
    if "uq_academic_years_one_active_per_tenant" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="ACTIVE_ACADEMIC_YEAR_EXISTS",
            title="Active Academic Year Already Exists",
            detail=(
                "Another academic year is already active in this university. "
                "Complete it before activating another."
            ),
        ) from exc
    if "uq_academic_years_tenant_code" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="ACADEMIC_YEAR_CODE_EXISTS",
            title="Duplicate Academic Year Code",
            detail="Academic year code already exists in this university.",
        ) from exc
    if "excl_academic_terms_no_overlap" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="ACADEMIC_TERM_OVERLAP",
            title="Overlapping Academic Term",
            detail=(
                "Date range overlaps with an existing non-archived term in this academic year."
            ),
        ) from exc
    if "uq_academic_terms_year_code" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="ACADEMIC_TERM_CODE_EXISTS",
            title="Duplicate Academic Term Code",
            detail="Term code already exists in this academic year.",
        ) from exc
    if "uq_programs_tenant_code" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="PROGRAM_CODE_EXISTS",
            title="Duplicate Program Code",
            detail="Program code already exists in this university.",
        ) from exc
    if "uq_courses_tenant_code" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="COURSE_CODE_EXISTS",
            title="Duplicate Course Code",
            detail="Course code already exists in this university.",
        ) from exc
    if "uq_curricula_program_version_course" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="DUPLICATE_CURRICULUM_COURSE",
            title="Duplicate Curriculum Course",
            detail="Course is already mapped in this program curriculum version.",
        ) from exc
    raise CampusOSError(
        status_code=status.HTTP_409_CONFLICT,
        code="ACADEMIC_INTEGRITY_CONFLICT",
        title="Academic Integrity Conflict",
        detail=fallback_detail,
    ) from exc


def _normalize_code(raw: str) -> str:
    cleaned = raw.strip().upper()
    if not cleaned:
        raise CampusOSError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_CODE",
            title="Invalid Code",
            detail="Code must not be empty.",
        )
    return cleaned


def _normalize_name(raw: str) -> str:
    cleaned = " ".join(raw.split())
    if len(cleaned) < 2:
        raise CampusOSError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_NAME",
            title="Invalid Name",
            detail="Name must contain at least 2 non-whitespace characters.",
        )
    return cleaned


def _audit(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_user_id: UUID,
    membership_id: UUID | None,
    action: str,
    outcome: str = "success",
    resource_type: str,
    resource_id: str | None = None,
    reason: str | None = None,
) -> None:
    db.add(
        AuthzAuditEvent(
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            target_user_id=None,
            membership_id=membership_id,
            action=action,
            outcome=outcome,
            resource_type=resource_type,
            resource_id=resource_id,
            reason=reason[:255] if reason else None,
            correlation_id=correlation_id_ctx.get("-"),
        )
    )


async def _record_scope_denial(
    db_manager: DatabaseManager,
    *,
    identity: UserIdentity,
    tenant_id: UUID,
    resource_type: str,
    resource_id: str | None,
    reason: str,
) -> None:
    async with db_manager.unscoped_session() as audit_db:
        await audit_db.execute(
            text("SELECT set_config('app.current_tenant_id', :tid, true)"),
            {"tid": str(tenant_id)},
        )
        _audit(
            audit_db,
            tenant_id=tenant_id,
            actor_user_id=identity.user_id,
            membership_id=identity.membership_id,
            action="authz.denied",
            outcome="denied",
            resource_type=resource_type,
            resource_id=resource_id,
            reason=reason,
        )


async def _acquire_calendar_lock(db: AsyncSession, tenant_id: UUID) -> None:
    """
    Acquire a transaction-local PostgreSQL advisory lock scoped to a tenant's
    academic calendar so concurrent inserts/updates/transitions never suffer
    GiST exclusion deadlocks while still preserving cross-tenant parallelism.
    """
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('campusos_acad_calendar'), hashtext(:tid))"),
        {"tid": str(tenant_id)},
    )


def _dates_overlap(start_a: date, end_a: date, start_b: date, end_b: date) -> bool:
    return start_a <= end_b and start_b <= end_a


class AcademicFoundationService:
    """
    Tenant-isolated service for Academic Years, Terms, Programs, Courses, and Curricula.

    Operates strictly inside transaction-local PostgreSQL RLS (`tenant_session`) and
    enforces scope-aware department checks on programs, courses, and curricula.
    """

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager

    # ------------------------------------------------------------------
    # Academic Years
    # ------------------------------------------------------------------

    async def list_academic_years(
        self,
        *,
        tenant_ctx: TenantContext,
        status_filter: str | None = None,
        q: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[list[AcademicYearItem], int]:
        async with self._db.tenant_session(tenant_ctx) as db:
            base = select(AcademicYear).where(AcademicYear.tenant_id == tenant_ctx.tenant_id)
            if status_filter:
                base = base.where(AcademicYear.status == status_filter)
            if q:
                pattern = f"%{q.strip()}%"
                base = base.where(
                    AcademicYear.name.ilike(pattern) | AcademicYear.code.ilike(pattern)
                )

            total = (
                await db.execute(select(func.count()).select_from(base.subquery()))
            ).scalar_one()
            rows = (
                (
                    await db.execute(
                        base.order_by(AcademicYear.start_date.desc()).limit(limit).offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            return [
                AcademicYearItem(
                    id=y.id,
                    tenant_id=y.tenant_id,
                    name=y.name,
                    code=y.code,
                    start_date=y.start_date,
                    end_date=y.end_date,
                    status=y.status,
                    created_at=y.created_at,
                    updated_at=y.updated_at,
                )
                for y in rows
            ], int(total)

    async def _assert_no_year_overlap(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        start_date: date,
        end_date: date,
        exclude_year_id: UUID | None = None,
    ) -> None:
        stmt = select(AcademicYear).where(
            AcademicYear.tenant_id == tenant_id,
            AcademicYear.status != "archived",
        )
        if exclude_year_id is not None:
            stmt = stmt.where(AcademicYear.id != exclude_year_id)
        existing_years = (await db.execute(stmt)).scalars().all()
        for existing in existing_years:
            if _dates_overlap(start_date, end_date, existing.start_date, existing.end_date):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="ACADEMIC_YEAR_OVERLAP",
                    title="Overlapping Academic Year",
                    detail=(
                        f"Date range overlaps with non-archived academic year '{existing.code}'."
                    ),
                )

    async def create_academic_year(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: AcademicYearCreateRequest,
    ) -> AcademicYearItem:
        code = _normalize_code(payload.code)
        name = _normalize_name(payload.name)

        async with self._db.tenant_session(tenant_ctx) as db:
            await _acquire_calendar_lock(db, tenant_ctx.tenant_id)
            await self._assert_no_year_overlap(
                db,
                tenant_id=tenant_ctx.tenant_id,
                start_date=payload.start_date,
                end_date=payload.end_date,
            )
            year = AcademicYear(
                tenant_id=tenant_ctx.tenant_id,
                name=name,
                code=code,
                start_date=payload.start_date,
                end_date=payload.end_date,
                status="draft",
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(year)
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_academic_conflict(
                    exc,
                    fallback_detail=(
                        f"Academic year '{code}' conflicts with an existing university record."
                    ),
                )
            await db.refresh(year)
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.year.created",
                resource_type="academic_year",
                resource_id=str(year.id),
                reason=code,
            )
            return AcademicYearItem(
                id=year.id,
                tenant_id=year.tenant_id,
                name=year.name,
                code=year.code,
                start_date=year.start_date,
                end_date=year.end_date,
                status=year.status,
                created_at=year.created_at,
                updated_at=year.updated_at,
            )

    async def update_academic_year(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        year_id: UUID,
        payload: AcademicYearUpdateRequest,
    ) -> AcademicYearItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            await _acquire_calendar_lock(db, tenant_ctx.tenant_id)
            year = (
                await db.execute(
                    select(AcademicYear)
                    .where(
                        AcademicYear.tenant_id == tenant_ctx.tenant_id,
                        AcademicYear.id == year_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if year is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ACADEMIC_YEAR_NOT_FOUND",
                    title="Academic Year Not Found",
                    detail="Academic year not found in this university.",
                )
            if year.status == "archived":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="ACADEMIC_YEAR_ARCHIVED",
                    title="Academic Year Archived",
                    detail="Archived academic years cannot be modified.",
                )

            new_start = payload.start_date or year.start_date
            new_end = payload.end_date or year.end_date
            year_code = year.code
            if new_start >= new_end:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="INVALID_DATE_RANGE",
                    title="Invalid Date Range",
                    detail="start_date must be strictly before end_date.",
                )

            await self._assert_no_year_overlap(
                db,
                tenant_id=tenant_ctx.tenant_id,
                start_date=new_start,
                end_date=new_end,
                exclude_year_id=year.id,
            )

            # Ensure child terms remain enclosed by the updated date range
            child_terms = (
                (
                    await db.execute(
                        select(AcademicTerm).where(
                            AcademicTerm.tenant_id == tenant_ctx.tenant_id,
                            AcademicTerm.academic_year_id == year.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            for term in child_terms:
                if term.start_date < new_start or term.end_date > new_end:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        code="TERM_BOUNDS_CONFLICT",
                        title="Term Date Bounds Conflict",
                        detail=(
                            f"Existing term '{term.code}' falls outside the proposed year dates."
                        ),
                    )

            if payload.name is not None:
                year.name = _normalize_name(payload.name)
            year.start_date = new_start
            year.end_date = new_end
            year.updated_by_user_id = identity.user_id
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_academic_conflict(
                    exc,
                    fallback_detail=(
                        f"Academic year '{year_code}' date update violates constraints."
                    ),
                )
            await db.refresh(year)
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.year.updated",
                resource_type="academic_year",
                resource_id=str(year.id),
                reason=year.code,
            )
            return AcademicYearItem(
                id=year.id,
                tenant_id=year.tenant_id,
                name=year.name,
                code=year.code,
                start_date=year.start_date,
                end_date=year.end_date,
                status=year.status,
                created_at=year.created_at,
                updated_at=year.updated_at,
            )

    async def transition_academic_year_status(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        year_id: UUID,
        payload: AcademicLifecycleStatusRequest,
    ) -> AcademicYearItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            await _acquire_calendar_lock(db, tenant_ctx.tenant_id)
            year = (
                await db.execute(
                    select(AcademicYear)
                    .where(
                        AcademicYear.tenant_id == tenant_ctx.tenant_id,
                        AcademicYear.id == year_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if year is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ACADEMIC_YEAR_NOT_FOUND",
                    title="Academic Year Not Found",
                    detail="Academic year not found in this university.",
                )

            year_code = year.code
            target_status = payload.status
            allowed_targets = _ALLOWED_ACADEMIC_LIFECYCLE_TRANSITIONS.get(year.status, frozenset())
            if target_status not in allowed_targets:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="INVALID_LIFECYCLE_TRANSITION",
                    title="Invalid Lifecycle Transition",
                    detail=(
                        f"Academic year cannot transition from '{year.status}' "
                        f"to '{target_status}'."
                    ),
                )

            if target_status == "active":
                other_active = (
                    await db.execute(
                        select(AcademicYear).where(
                            AcademicYear.tenant_id == tenant_ctx.tenant_id,
                            AcademicYear.status == "active",
                            AcademicYear.id != year.id,
                        )
                    )
                ).scalar_one_or_none()
                if other_active is not None:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="ACTIVE_ACADEMIC_YEAR_EXISTS",
                        title="Active Academic Year Already Exists",
                        detail=(
                            f"Academic year '{other_active.code}' is already active. "
                            "Complete it before activating another."
                        ),
                    )
            elif target_status in ("completed", "archived"):
                active_term = (
                    await db.execute(
                        select(AcademicTerm.id).where(
                            AcademicTerm.tenant_id == tenant_ctx.tenant_id,
                            AcademicTerm.academic_year_id == year.id,
                            AcademicTerm.status == "active",
                        )
                    )
                ).scalar_one_or_none()
                if active_term is not None:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="ACTIVE_TERMS_EXIST",
                        title="Active Terms Present",
                        detail=(
                            "Complete or archive active terms before changing this academic "
                            f"year to '{target_status}'."
                        ),
                    )

            year.status = target_status
            year.updated_by_user_id = identity.user_id
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_academic_conflict(
                    exc,
                    fallback_detail=(
                        f"Cannot transition academic year '{year_code}' to '{target_status}'."
                    ),
                )
            await db.refresh(year)
            action = _LIFECYCLE_AUDIT_ACTIONS.get(
                ("year", target_status),
                "academic.year.updated",
            )
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action=action,
                resource_type="academic_year",
                resource_id=str(year.id),
                reason=f"{year.code} -> {target_status}",
            )
            return AcademicYearItem(
                id=year.id,
                tenant_id=year.tenant_id,
                name=year.name,
                code=year.code,
                start_date=year.start_date,
                end_date=year.end_date,
                status=year.status,
                created_at=year.created_at,
                updated_at=year.updated_at,
            )

    # ------------------------------------------------------------------
    # Academic Terms
    # ------------------------------------------------------------------

    async def list_academic_terms(
        self,
        *,
        tenant_ctx: TenantContext,
        academic_year_id: UUID | None = None,
        status_filter: str | None = None,
        q: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[list[AcademicTermItem], int]:
        async with self._db.tenant_session(tenant_ctx) as db:
            base = (
                select(AcademicTerm, AcademicYear)
                .join(
                    AcademicYear,
                    (AcademicYear.id == AcademicTerm.academic_year_id)
                    & (AcademicYear.tenant_id == AcademicTerm.tenant_id),
                )
                .where(AcademicTerm.tenant_id == tenant_ctx.tenant_id)
            )
            if academic_year_id is not None:
                base = base.where(AcademicTerm.academic_year_id == academic_year_id)
            if status_filter:
                base = base.where(AcademicTerm.status == status_filter)
            if q:
                pattern = f"%{q.strip()}%"
                base = base.where(
                    AcademicTerm.name.ilike(pattern) | AcademicTerm.code.ilike(pattern)
                )

            total = (
                await db.execute(select(func.count()).select_from(base.subquery()))
            ).scalar_one()
            rows = (
                await db.execute(
                    base.order_by(AcademicTerm.start_date.asc()).limit(limit).offset(offset)
                )
            ).all()
            return [
                AcademicTermItem(
                    id=t.id,
                    tenant_id=t.tenant_id,
                    academic_year_id=t.academic_year_id,
                    academic_year_code=y.code,
                    academic_year_name=y.name,
                    name=t.name,
                    code=t.code,
                    start_date=t.start_date,
                    end_date=t.end_date,
                    status=t.status,
                    created_at=t.created_at,
                    updated_at=t.updated_at,
                )
                for t, y in rows
            ], int(total)

    async def _assert_no_term_overlap(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        academic_year_id: UUID,
        start_date: date,
        end_date: date,
        exclude_term_id: UUID | None = None,
    ) -> None:
        stmt = select(AcademicTerm).where(
            AcademicTerm.tenant_id == tenant_id,
            AcademicTerm.academic_year_id == academic_year_id,
            AcademicTerm.status != "archived",
        )
        if exclude_term_id is not None:
            stmt = stmt.where(AcademicTerm.id != exclude_term_id)
        existing_terms = (await db.execute(stmt)).scalars().all()
        for existing in existing_terms:
            if _dates_overlap(start_date, end_date, existing.start_date, existing.end_date):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="ACADEMIC_TERM_OVERLAP",
                    title="Overlapping Academic Term",
                    detail=f"Date range overlaps with non-archived term '{existing.code}'.",
                )

    async def create_academic_term(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: AcademicTermCreateRequest,
    ) -> AcademicTermItem:
        code = _normalize_code(payload.code)
        name = _normalize_name(payload.name)

        async with self._db.tenant_session(tenant_ctx) as db:
            await _acquire_calendar_lock(db, tenant_ctx.tenant_id)
            year = (
                await db.execute(
                    select(AcademicYear)
                    .where(
                        AcademicYear.tenant_id == tenant_ctx.tenant_id,
                        AcademicYear.id == payload.academic_year_id,
                    )
                    .with_for_update(read=True)
                )
            ).scalar_one_or_none()
            if year is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ACADEMIC_YEAR_NOT_FOUND",
                    title="Academic Year Not Found",
                    detail="Parent academic year was not found in this university.",
                )
            if year.status in ("completed", "archived"):
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="ACADEMIC_YEAR_CLOSED",
                    title="Academic Year Closed",
                    detail=f"Cannot create terms inside a {year.status} academic year.",
                )
            if payload.start_date < year.start_date or payload.end_date > year.end_date:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="TERM_OUTSIDE_ACADEMIC_YEAR",
                    title="Term Dates Out of Range",
                    detail="Term start and end dates must fall within the parent academic year.",
                )

            await self._assert_no_term_overlap(
                db,
                tenant_id=tenant_ctx.tenant_id,
                academic_year_id=year.id,
                start_date=payload.start_date,
                end_date=payload.end_date,
            )

            term = AcademicTerm(
                tenant_id=tenant_ctx.tenant_id,
                academic_year_id=year.id,
                name=name,
                code=code,
                start_date=payload.start_date,
                end_date=payload.end_date,
                status="draft",
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            year_code = year.code
            db.add(term)
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_academic_conflict(
                    exc,
                    fallback_detail=(
                        f"Term '{code}' conflicts with existing terms in '{year_code}'."
                    ),
                )
            await db.refresh(term)
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.term.created",
                resource_type="academic_term",
                resource_id=str(term.id),
                reason=f"{year.code}/{code}",
            )
            return AcademicTermItem(
                id=term.id,
                tenant_id=term.tenant_id,
                academic_year_id=term.academic_year_id,
                academic_year_code=year.code,
                academic_year_name=year.name,
                name=term.name,
                code=term.code,
                start_date=term.start_date,
                end_date=term.end_date,
                status=term.status,
                created_at=term.created_at,
                updated_at=term.updated_at,
            )

    async def update_academic_term(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        term_id: UUID,
        payload: AcademicTermUpdateRequest,
    ) -> AcademicTermItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            await _acquire_calendar_lock(db, tenant_ctx.tenant_id)
            row = (
                await db.execute(
                    select(AcademicTerm, AcademicYear)
                    .join(
                        AcademicYear,
                        (AcademicYear.id == AcademicTerm.academic_year_id)
                        & (AcademicYear.tenant_id == AcademicTerm.tenant_id),
                    )
                    .where(
                        AcademicTerm.tenant_id == tenant_ctx.tenant_id,
                        AcademicTerm.id == term_id,
                    )
                    .with_for_update(of=AcademicTerm)
                )
            ).one_or_none()
            if row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ACADEMIC_TERM_NOT_FOUND",
                    title="Academic Term Not Found",
                    detail="Academic term not found in this university.",
                )
            term, _ = row
            year = (
                await db.execute(
                    select(AcademicYear)
                    .where(
                        AcademicYear.tenant_id == tenant_ctx.tenant_id,
                        AcademicYear.id == term.academic_year_id,
                    )
                    .with_for_update(read=True)
                )
            ).scalar_one()
            if term.status == "archived":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="ACADEMIC_TERM_ARCHIVED",
                    title="Academic Term Archived",
                    detail="Archived academic terms cannot be modified.",
                )

            term_code = term.code
            new_start = payload.start_date or term.start_date
            new_end = payload.end_date or term.end_date
            if new_start >= new_end:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="INVALID_DATE_RANGE",
                    title="Invalid Date Range",
                    detail="start_date must be strictly before end_date.",
                )
            if new_start < year.start_date or new_end > year.end_date:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="TERM_OUTSIDE_ACADEMIC_YEAR",
                    title="Term Dates Out of Range",
                    detail="Term start and end dates must fall within the parent academic year.",
                )
            await self._assert_no_term_overlap(
                db,
                tenant_id=tenant_ctx.tenant_id,
                academic_year_id=year.id,
                start_date=new_start,
                end_date=new_end,
                exclude_term_id=term.id,
            )

            if payload.name is not None:
                term.name = _normalize_name(payload.name)
            term.start_date = new_start
            term.end_date = new_end
            term.updated_by_user_id = identity.user_id
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_academic_conflict(
                    exc,
                    fallback_detail=(
                        f"Academic term '{term_code}' date update violates constraints."
                    ),
                )
            await db.refresh(term)
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.term.updated",
                resource_type="academic_term",
                resource_id=str(term.id),
                reason=term.code,
            )
            return AcademicTermItem(
                id=term.id,
                tenant_id=term.tenant_id,
                academic_year_id=term.academic_year_id,
                academic_year_code=year.code,
                academic_year_name=year.name,
                name=term.name,
                code=term.code,
                start_date=term.start_date,
                end_date=term.end_date,
                status=term.status,
                created_at=term.created_at,
                updated_at=term.updated_at,
            )

    async def transition_academic_term_status(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        term_id: UUID,
        payload: AcademicLifecycleStatusRequest,
    ) -> AcademicTermItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            await _acquire_calendar_lock(db, tenant_ctx.tenant_id)
            term_meta = (
                await db.execute(
                    select(AcademicTerm.id, AcademicTerm.academic_year_id).where(
                        AcademicTerm.tenant_id == tenant_ctx.tenant_id,
                        AcademicTerm.id == term_id,
                    )
                )
            ).one_or_none()
            if term_meta is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ACADEMIC_TERM_NOT_FOUND",
                    title="Academic Term Not Found",
                    detail="Academic term not found in this university.",
                )
            # Top-down lock: parent AcademicYear (FOR SHARE) -> child AcademicTerm (FOR UPDATE)
            year = (
                await db.execute(
                    select(AcademicYear)
                    .where(
                        AcademicYear.tenant_id == tenant_ctx.tenant_id,
                        AcademicYear.id == term_meta.academic_year_id,
                    )
                    .with_for_update(read=True)
                )
            ).scalar_one()
            term = (
                await db.execute(
                    select(AcademicTerm)
                    .where(
                        AcademicTerm.tenant_id == tenant_ctx.tenant_id,
                        AcademicTerm.id == term_id,
                    )
                    .with_for_update()
                )
            ).scalar_one()

            term_code = term.code
            target_status = payload.status
            allowed_targets = _ALLOWED_ACADEMIC_LIFECYCLE_TRANSITIONS.get(term.status, frozenset())
            if target_status not in allowed_targets:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="INVALID_LIFECYCLE_TRANSITION",
                    title="Invalid Lifecycle Transition",
                    detail=(
                        f"Academic term cannot transition from '{term.status}' "
                        f"to '{target_status}'."
                    ),
                )

            if target_status == "active" and year.status != "active":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="PARENT_ACADEMIC_YEAR_NOT_ACTIVE",
                    title="Parent Academic Year Not Active",
                    detail=(
                        f"Parent academic year '{year.code}' is '{year.status}'. "
                        "Activate the parent academic year before activating a term."
                    ),
                )

            term.status = target_status
            term.updated_by_user_id = identity.user_id
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_academic_conflict(
                    exc,
                    fallback_detail=(
                        f"Cannot transition academic term '{term_code}' to '{target_status}'."
                    ),
                )
            await db.refresh(term)
            action = _LIFECYCLE_AUDIT_ACTIONS.get(
                ("term", target_status),
                "academic.term.updated",
            )
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action=action,
                resource_type="academic_term",
                resource_id=str(term.id),
                reason=f"{term.code} -> {target_status}",
            )
            return AcademicTermItem(
                id=term.id,
                tenant_id=term.tenant_id,
                academic_year_id=term.academic_year_id,
                academic_year_code=year.code,
                academic_year_name=year.name,
                name=term.name,
                code=term.code,
                start_date=term.start_date,
                end_date=term.end_date,
                status=term.status,
                created_at=term.created_at,
                updated_at=term.updated_at,
            )

    # ------------------------------------------------------------------
    # Programs (reusing existing departments)
    # ------------------------------------------------------------------

    async def _require_scope(
        self,
        *,
        identity: UserIdentity,
        tenant_id: UUID,
        permission: str,
        resource_type: str,
        resource_id: str | None = None,
        department_id: UUID | None = None,
        course_id: UUID | None = None,
    ) -> None:
        dec = evaluate_institutional_authorization(
            identity=identity,
            permission=permission,
            target=ResourceTarget(
                tenant_id=tenant_id,
                department_id=department_id,
                course_id=course_id,
            ),
        )
        if not dec.allowed:
            await _record_scope_denial(
                self._db,
                identity=identity,
                tenant_id=tenant_id,
                resource_type=resource_type,
                resource_id=resource_id,
                reason=dec.reason,
            )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="AUTHORIZATION_DENIED",
                title="Access Denied",
                detail=dec.reason,
            )

    async def list_programs(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        department_id: UUID | None = None,
        degree_type: str | None = None,
        status_filter: str | None = None,
        q: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[list[ProgramItem], int]:
        scope = resolve_institutional_scope_filter(
            identity=identity,
            permission="academic.program.view",
        )
        if not scope.has_access or (not scope.institution_wide and not scope.department_ids):
            return [], 0

        async with self._db.tenant_session(tenant_ctx) as db:
            base = (
                select(Program, Department)
                .join(
                    Department,
                    (Department.id == Program.department_id)
                    & (Department.tenant_id == Program.tenant_id),
                )
                .where(Program.tenant_id == tenant_ctx.tenant_id)
            )
            if not scope.institution_wide:
                base = base.where(Program.department_id.in_(scope.department_ids))
            if department_id is not None:
                base = base.where(Program.department_id == department_id)
            if degree_type:
                base = base.where(Program.degree_type == degree_type)
            if status_filter:
                base = base.where(Program.status == status_filter)
            if q:
                pattern = f"%{q.strip()}%"
                base = base.where(Program.name.ilike(pattern) | Program.code.ilike(pattern))

            total = (
                await db.execute(select(func.count()).select_from(base.subquery()))
            ).scalar_one()
            rows = (
                await db.execute(base.order_by(Program.code.asc()).limit(limit).offset(offset))
            ).all()
            return [
                ProgramItem(
                    id=p.id,
                    tenant_id=p.tenant_id,
                    department_id=p.department_id,
                    department_code=d.code,
                    department_name=d.name,
                    name=p.name,
                    code=p.code,
                    description=p.description,
                    degree_type=p.degree_type,
                    duration_semesters=p.duration_semesters,
                    status=p.status,
                    created_at=p.created_at,
                    updated_at=p.updated_at,
                )
                for p, d in rows
            ], int(total)

    async def create_program(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: ProgramCreateRequest,
    ) -> ProgramItem:
        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="academic.program.manage",
            resource_type="program",
            department_id=payload.department_id,
        )
        code = _normalize_code(payload.code)
        name = _normalize_name(payload.name)

        async with self._db.tenant_session(tenant_ctx) as db:
            dept = (
                await db.execute(
                    select(Department).where(
                        Department.tenant_id == tenant_ctx.tenant_id,
                        Department.id == payload.department_id,
                    )
                )
            ).scalar_one_or_none()
            if dept is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="DEPARTMENT_NOT_FOUND",
                    title="Department Not Found",
                    detail="Target department was not found in this university.",
                )

            program = Program(
                tenant_id=tenant_ctx.tenant_id,
                department_id=dept.id,
                name=name,
                code=code,
                description=payload.description.strip() if payload.description else None,
                degree_type=payload.degree_type,
                duration_semesters=payload.duration_semesters,
                status=payload.status,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(program)
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_academic_conflict(
                    exc,
                    fallback_detail=(
                        f"Program '{code}' conflicts with an existing university record."
                    ),
                )
            await db.refresh(program)
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.program.created",
                resource_type="program",
                resource_id=str(program.id),
                reason=code,
            )
            return ProgramItem(
                id=program.id,
                tenant_id=program.tenant_id,
                department_id=program.department_id,
                department_code=dept.code,
                department_name=dept.name,
                name=program.name,
                code=program.code,
                description=program.description,
                degree_type=program.degree_type,
                duration_semesters=program.duration_semesters,
                status=program.status,
                created_at=program.created_at,
                updated_at=program.updated_at,
            )

    async def update_program(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        program_id: UUID,
        payload: ProgramUpdateRequest,
    ) -> ProgramItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            row = (
                await db.execute(
                    select(Program, Department)
                    .join(
                        Department,
                        (Department.id == Program.department_id)
                        & (Department.tenant_id == Program.tenant_id),
                    )
                    .where(
                        Program.tenant_id == tenant_ctx.tenant_id,
                        Program.id == program_id,
                    )
                )
            ).one_or_none()
            if row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="PROGRAM_NOT_FOUND",
                    title="Program Not Found",
                    detail="Program not found in this university.",
                )
            program, dept = row

        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="academic.program.manage",
            resource_type="program",
            resource_id=str(program_id),
            department_id=dept.id,
        )
        if payload.department_id is not None and payload.department_id != dept.id:
            await self._require_scope(
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="academic.program.manage",
                resource_type="program",
                resource_id=str(program_id),
                department_id=payload.department_id,
            )

        async with self._db.tenant_session(tenant_ctx) as db:
            program = (
                await db.execute(
                    select(Program)
                    .where(
                        Program.tenant_id == tenant_ctx.tenant_id,
                        Program.id == program_id,
                    )
                    .with_for_update()
                )
            ).scalar_one()

            if payload.department_id is not None:
                new_dept = (
                    await db.execute(
                        select(Department).where(
                            Department.tenant_id == tenant_ctx.tenant_id,
                            Department.id == payload.department_id,
                        )
                    )
                ).scalar_one_or_none()
                if new_dept is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="DEPARTMENT_NOT_FOUND",
                        title="Department Not Found",
                        detail="Target department not found in this university.",
                    )
                program.department_id = new_dept.id
                dept = new_dept

            if payload.duration_semesters is not None:
                max_used_sem = (
                    await db.execute(
                        select(func.max(ProgramCurriculum.semester_number)).where(
                            ProgramCurriculum.tenant_id == tenant_ctx.tenant_id,
                            ProgramCurriculum.program_id == program.id,
                        )
                    )
                ).scalar_one_or_none()
                if max_used_sem is not None and payload.duration_semesters < max_used_sem:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        code="DURATION_BELOW_CURRICULUM",
                        title="Invalid Duration",
                        detail=(
                            f"Cannot reduce duration_semesters below existing curriculum "
                            f"semester {max_used_sem}."
                        ),
                    )
                program.duration_semesters = payload.duration_semesters

            if payload.name is not None:
                program.name = _normalize_name(payload.name)
            if payload.description is not None:
                program.description = payload.description.strip() or None
            if payload.degree_type is not None:
                program.degree_type = payload.degree_type
            if payload.status is not None:
                program.status = payload.status
            program_code = program.code
            program.updated_by_user_id = identity.user_id

            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_academic_conflict(
                    exc,
                    fallback_detail=f"Program '{program_code}' update violates constraints.",
                )
            await db.refresh(program)
            action = (
                "academic.program.archived"
                if payload.status == "archived"
                else "academic.program.updated"
            )
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action=action,
                resource_type="program",
                resource_id=str(program.id),
                reason=program.code,
            )
            return ProgramItem(
                id=program.id,
                tenant_id=program.tenant_id,
                department_id=program.department_id,
                department_code=dept.code,
                department_name=dept.name,
                name=program.name,
                code=program.code,
                description=program.description,
                degree_type=program.degree_type,
                duration_semesters=program.duration_semesters,
                status=program.status,
                created_at=program.created_at,
                updated_at=program.updated_at,
            )

    # ------------------------------------------------------------------
    # Courses
    # ------------------------------------------------------------------

    async def list_courses(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        department_id: UUID | None = None,
        course_type: str | None = None,
        status_filter: str | None = None,
        q: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[list[CourseItem], int]:
        scope = resolve_institutional_scope_filter(
            identity=identity,
            permission="academic.course.view",
        )
        if not scope.has_access:
            return [], 0

        async with self._db.tenant_session(tenant_ctx) as db:
            base = (
                select(Course, Department)
                .join(
                    Department,
                    (Department.id == Course.department_id)
                    & (Department.tenant_id == Course.tenant_id),
                )
                .where(Course.tenant_id == tenant_ctx.tenant_id)
            )
            if not scope.institution_wide:
                scope_clauses = []
                if scope.department_ids:
                    scope_clauses.append(Course.department_id.in_(scope.department_ids))
                if scope.course_ids:
                    scope_clauses.append(Course.id.in_(scope.course_ids))
                if not scope_clauses:
                    return [], 0
                base = base.where(or_(*scope_clauses))
            if department_id is not None:
                base = base.where(Course.department_id == department_id)
            if course_type:
                base = base.where(Course.course_type == course_type)
            if status_filter:
                base = base.where(Course.status == status_filter)
            if q:
                pattern = f"%{q.strip()}%"
                base = base.where(Course.title.ilike(pattern) | Course.code.ilike(pattern))

            total = (
                await db.execute(select(func.count()).select_from(base.subquery()))
            ).scalar_one()
            rows = (
                await db.execute(base.order_by(Course.code.asc()).limit(limit).offset(offset))
            ).all()
            return [
                CourseItem(
                    id=c.id,
                    tenant_id=c.tenant_id,
                    department_id=c.department_id,
                    department_code=d.code,
                    department_name=d.name,
                    code=c.code,
                    title=c.title,
                    description=c.description,
                    credits=c.credits,
                    course_type=c.course_type,
                    status=c.status,
                    created_at=c.created_at,
                    updated_at=c.updated_at,
                )
                for c, d in rows
            ], int(total)

    async def create_course(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: CourseCreateRequest,
    ) -> CourseItem:
        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="academic.course.manage",
            resource_type="course",
            department_id=payload.department_id,
        )
        code = _normalize_code(payload.code)
        title = _normalize_name(payload.title)

        async with self._db.tenant_session(tenant_ctx) as db:
            dept = (
                await db.execute(
                    select(Department).where(
                        Department.tenant_id == tenant_ctx.tenant_id,
                        Department.id == payload.department_id,
                    )
                )
            ).scalar_one_or_none()
            if dept is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="DEPARTMENT_NOT_FOUND",
                    title="Department Not Found",
                    detail="Target department was not found in this university.",
                )

            course = Course(
                tenant_id=tenant_ctx.tenant_id,
                department_id=dept.id,
                code=code,
                title=title,
                description=payload.description.strip() if payload.description else None,
                credits=payload.credits,
                course_type=payload.course_type,
                status=payload.status,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(course)
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_academic_conflict(
                    exc,
                    fallback_detail=(
                        f"Course '{code}' conflicts with an existing university record."
                    ),
                )
            await db.refresh(course)
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.course.created",
                resource_type="course",
                resource_id=str(course.id),
                reason=code,
            )
            return CourseItem(
                id=course.id,
                tenant_id=course.tenant_id,
                department_id=course.department_id,
                department_code=dept.code,
                department_name=dept.name,
                code=course.code,
                title=course.title,
                description=course.description,
                credits=course.credits,
                course_type=course.course_type,
                status=course.status,
                created_at=course.created_at,
                updated_at=course.updated_at,
            )

    async def update_course(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        course_id: UUID,
        payload: CourseUpdateRequest,
    ) -> CourseItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            row = (
                await db.execute(
                    select(Course, Department)
                    .join(
                        Department,
                        (Department.id == Course.department_id)
                        & (Department.tenant_id == Course.tenant_id),
                    )
                    .where(
                        Course.tenant_id == tenant_ctx.tenant_id,
                        Course.id == course_id,
                    )
                )
            ).one_or_none()
            if row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="COURSE_NOT_FOUND",
                    title="Course Not Found",
                    detail="Course not found in this university.",
                )
            course, dept = row

        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="academic.course.manage",
            resource_type="course",
            resource_id=str(course_id),
            department_id=dept.id,
        )
        if payload.department_id is not None and payload.department_id != dept.id:
            await self._require_scope(
                identity=identity,
                tenant_id=tenant_ctx.tenant_id,
                permission="academic.course.manage",
                resource_type="course",
                resource_id=str(course_id),
                department_id=payload.department_id,
            )

        async with self._db.tenant_session(tenant_ctx) as db:
            course = (
                await db.execute(
                    select(Course).where(
                        Course.tenant_id == tenant_ctx.tenant_id,
                        Course.id == course_id,
                    )
                )
            ).scalar_one()

            if payload.department_id is not None:
                new_dept = (
                    await db.execute(
                        select(Department).where(
                            Department.tenant_id == tenant_ctx.tenant_id,
                            Department.id == payload.department_id,
                        )
                    )
                ).scalar_one_or_none()
                if new_dept is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="DEPARTMENT_NOT_FOUND",
                        title="Department Not Found",
                        detail="Target department not found in this university.",
                    )
                course.department_id = new_dept.id
                dept = new_dept

            if payload.title is not None:
                course.title = _normalize_name(payload.title)
            if payload.description is not None:
                course.description = payload.description.strip() or None
            if payload.credits is not None:
                course.credits = payload.credits
            if payload.course_type is not None:
                course.course_type = payload.course_type
            if payload.status is not None:
                course.status = payload.status
            course_code = course.code
            course.updated_by_user_id = identity.user_id

            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_academic_conflict(
                    exc,
                    fallback_detail=f"Course '{course_code}' update violates constraints.",
                )
            await db.refresh(course)
            action = (
                "academic.course.archived"
                if payload.status == "archived"
                else "academic.course.updated"
            )
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action=action,
                resource_type="course",
                resource_id=str(course.id),
                reason=course.code,
            )
            return CourseItem(
                id=course.id,
                tenant_id=course.tenant_id,
                department_id=course.department_id,
                department_code=dept.code,
                department_name=dept.name,
                code=course.code,
                title=course.title,
                description=course.description,
                credits=course.credits,
                course_type=course.course_type,
                status=course.status,
                created_at=course.created_at,
                updated_at=course.updated_at,
            )

    # ------------------------------------------------------------------
    # Program Curricula
    # ------------------------------------------------------------------

    async def list_curricula(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        program_id: UUID | None = None,
        curriculum_version: int | None = None,
        semester_number: int | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[CurriculumEntryItem], int]:
        scope = resolve_institutional_scope_filter(
            identity=identity,
            permission="academic.curriculum.view",
        )
        if not scope.has_access:
            return [], 0

        async with self._db.tenant_session(tenant_ctx) as db:
            base = (
                select(ProgramCurriculum, Program, Course)
                .join(
                    Program,
                    (Program.id == ProgramCurriculum.program_id)
                    & (Program.tenant_id == ProgramCurriculum.tenant_id),
                )
                .join(
                    Course,
                    (Course.id == ProgramCurriculum.course_id)
                    & (Course.tenant_id == ProgramCurriculum.tenant_id),
                )
                .where(ProgramCurriculum.tenant_id == tenant_ctx.tenant_id)
            )
            if not scope.institution_wide:
                scope_clauses = []
                if scope.department_ids:
                    scope_clauses.append(Program.department_id.in_(scope.department_ids))
                if scope.course_ids:
                    scope_clauses.append(ProgramCurriculum.course_id.in_(scope.course_ids))
                if not scope_clauses:
                    return [], 0
                base = base.where(or_(*scope_clauses))
            if program_id is not None:
                base = base.where(ProgramCurriculum.program_id == program_id)
            if curriculum_version is not None:
                base = base.where(ProgramCurriculum.curriculum_version == curriculum_version)
            if semester_number is not None:
                base = base.where(ProgramCurriculum.semester_number == semester_number)

            total = (
                await db.execute(select(func.count()).select_from(base.subquery()))
            ).scalar_one()
            rows = (
                await db.execute(
                    base.order_by(
                        Program.code.asc(),
                        ProgramCurriculum.curriculum_version.asc(),
                        ProgramCurriculum.semester_number.asc(),
                        Course.code.asc(),
                    )
                    .limit(limit)
                    .offset(offset)
                )
            ).all()

            return [
                CurriculumEntryItem(
                    id=entry.id,
                    tenant_id=entry.tenant_id,
                    program_id=program.id,
                    program_code=program.code,
                    program_name=program.name,
                    department_id=program.department_id,
                    course_id=course.id,
                    course_code=course.code,
                    course_title=course.title,
                    course_credits=course.credits,
                    curriculum_version=entry.curriculum_version,
                    academic_year_id=entry.academic_year_id,
                    semester_number=entry.semester_number,
                    course_category=entry.course_category,
                    is_mandatory=entry.is_mandatory,
                    created_at=entry.created_at,
                    updated_at=entry.updated_at,
                )
                for entry, program, course in rows
            ], int(total)

    async def create_curriculum_entry(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: CurriculumCreateRequest,
    ) -> CurriculumEntryItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            program = (
                await db.execute(
                    select(Program).where(
                        Program.tenant_id == tenant_ctx.tenant_id,
                        Program.id == payload.program_id,
                    )
                )
            ).scalar_one_or_none()
            if program is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="PROGRAM_NOT_FOUND",
                    title="Program Not Found",
                    detail="Program was not found in this university.",
                )
            program_dept_id = program.department_id
            program_duration = program.duration_semesters

        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="academic.curriculum.manage",
            resource_type="program_curriculum",
            resource_id=str(payload.program_id),
            department_id=program_dept_id,
        )

        if payload.semester_number > program_duration:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="SEMESTER_OUT_OF_RANGE",
                title="Invalid Semester Number",
                detail=(
                    f"Semester {payload.semester_number} exceeds program duration "
                    f"({program_duration} semesters)."
                ),
            )

        async with self._db.tenant_session(tenant_ctx) as db:
            program = (
                await db.execute(
                    select(Program)
                    .where(
                        Program.tenant_id == tenant_ctx.tenant_id,
                        Program.id == payload.program_id,
                    )
                    .with_for_update(read=True)
                )
            ).scalar_one()
            if program.status == "archived":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="PROGRAM_ARCHIVED",
                    title="Program Archived",
                    detail="Archived programs cannot be used to create new curriculum entries.",
                )
            if payload.semester_number > program.duration_semesters:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="SEMESTER_OUT_OF_RANGE",
                    title="Invalid Semester Number",
                    detail=(
                        f"Semester {payload.semester_number} exceeds program duration "
                        f"({program.duration_semesters} semesters)."
                    ),
                )
            course = (
                await db.execute(
                    select(Course).where(
                        Course.tenant_id == tenant_ctx.tenant_id,
                        Course.id == payload.course_id,
                    )
                )
            ).scalar_one_or_none()
            if course is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="COURSE_NOT_FOUND",
                    title="Course Not Found",
                    detail="Course was not found in this university.",
                )
            if course.status == "archived":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="COURSE_ARCHIVED",
                    title="Course Archived",
                    detail="Archived courses cannot be added to new curriculum entries.",
                )

            if payload.academic_year_id is not None:
                year = (
                    await db.execute(
                        select(AcademicYear.id).where(
                            AcademicYear.tenant_id == tenant_ctx.tenant_id,
                            AcademicYear.id == payload.academic_year_id,
                        )
                    )
                ).scalar_one_or_none()
                if year is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="ACADEMIC_YEAR_NOT_FOUND",
                        title="Academic Year Not Found",
                        detail="Referenced academic year was not found in this university.",
                    )

            entry = ProgramCurriculum(
                tenant_id=tenant_ctx.tenant_id,
                program_id=program.id,
                course_id=course.id,
                curriculum_version=payload.curriculum_version,
                academic_year_id=payload.academic_year_id,
                semester_number=payload.semester_number,
                course_category=payload.course_category,
                is_mandatory=payload.is_mandatory,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            program_code = program.code
            course_code = course.code
            db.add(entry)
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_academic_conflict(
                    exc,
                    fallback_detail=(
                        f"Course '{course_code}' conflicts with curriculum v"
                        f"{payload.curriculum_version} of '{program_code}'."
                    ),
                )
            await db.refresh(entry)
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.curriculum.created",
                resource_type="program_curriculum",
                resource_id=str(entry.id),
                reason=f"{program.code} v{entry.curriculum_version} <- {course.code}",
            )
            return CurriculumEntryItem(
                id=entry.id,
                tenant_id=entry.tenant_id,
                program_id=program.id,
                program_code=program.code,
                program_name=program.name,
                department_id=program.department_id,
                course_id=course.id,
                course_code=course.code,
                course_title=course.title,
                course_credits=course.credits,
                curriculum_version=entry.curriculum_version,
                academic_year_id=entry.academic_year_id,
                semester_number=entry.semester_number,
                course_category=entry.course_category,
                is_mandatory=entry.is_mandatory,
                created_at=entry.created_at,
                updated_at=entry.updated_at,
            )

    async def update_curriculum_entry(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        entry_id: UUID,
        payload: CurriculumUpdateRequest,
    ) -> CurriculumEntryItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            row = (
                await db.execute(
                    select(ProgramCurriculum, Program, Course)
                    .join(
                        Program,
                        (Program.id == ProgramCurriculum.program_id)
                        & (Program.tenant_id == ProgramCurriculum.tenant_id),
                    )
                    .join(
                        Course,
                        (Course.id == ProgramCurriculum.course_id)
                        & (Course.tenant_id == ProgramCurriculum.tenant_id),
                    )
                    .where(
                        ProgramCurriculum.tenant_id == tenant_ctx.tenant_id,
                        ProgramCurriculum.id == entry_id,
                    )
                )
            ).one_or_none()
            if row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="CURRICULUM_ENTRY_NOT_FOUND",
                    title="Curriculum Entry Not Found",
                    detail="Curriculum entry not found in this university.",
                )
            entry, program, course = row
            program_dept_id = program.department_id
            program_duration = program.duration_semesters

        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="academic.curriculum.manage",
            resource_type="program_curriculum",
            resource_id=str(entry_id),
            department_id=program_dept_id,
        )

        if payload.semester_number is not None and payload.semester_number > program_duration:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="SEMESTER_OUT_OF_RANGE",
                title="Invalid Semester Number",
                detail=(
                    f"Semester {payload.semester_number} exceeds program duration "
                    f"({program_duration} semesters)."
                ),
            )

        async with self._db.tenant_session(tenant_ctx) as db:
            entry = (
                await db.execute(
                    select(ProgramCurriculum)
                    .where(
                        ProgramCurriculum.tenant_id == tenant_ctx.tenant_id,
                        ProgramCurriculum.id == entry_id,
                    )
                    .with_for_update()
                )
            ).scalar_one()
            program = (
                await db.execute(
                    select(Program)
                    .where(
                        Program.tenant_id == tenant_ctx.tenant_id,
                        Program.id == entry.program_id,
                    )
                    .with_for_update(read=True)
                )
            ).scalar_one()
            if (
                payload.semester_number is not None
                and payload.semester_number > program.duration_semesters
            ):
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="SEMESTER_OUT_OF_RANGE",
                    title="Invalid Semester Number",
                    detail=(
                        f"Semester {payload.semester_number} exceeds program duration "
                        f"({program.duration_semesters} semesters)."
                    ),
                )
            if payload.semester_number is not None:
                entry.semester_number = payload.semester_number
            if payload.course_category is not None:
                entry.course_category = payload.course_category
            if payload.is_mandatory is not None:
                entry.is_mandatory = payload.is_mandatory
            entry.updated_by_user_id = identity.user_id

            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_academic_conflict(
                    exc,
                    fallback_detail="Curriculum entry update violates constraints.",
                )
            await db.refresh(entry)
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.curriculum.updated",
                resource_type="program_curriculum",
                resource_id=str(entry.id),
                reason=f"{program.code} / {course.code}",
            )
            return CurriculumEntryItem(
                id=entry.id,
                tenant_id=entry.tenant_id,
                program_id=program.id,
                program_code=program.code,
                program_name=program.name,
                department_id=program.department_id,
                course_id=course.id,
                course_code=course.code,
                course_title=course.title,
                course_credits=course.credits,
                curriculum_version=entry.curriculum_version,
                academic_year_id=entry.academic_year_id,
                semester_number=entry.semester_number,
                course_category=entry.course_category,
                is_mandatory=entry.is_mandatory,
                created_at=entry.created_at,
                updated_at=entry.updated_at,
            )

    async def delete_curriculum_entry(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        entry_id: UUID,
    ) -> None:
        async with self._db.tenant_session(tenant_ctx) as db:
            row = (
                await db.execute(
                    select(ProgramCurriculum, Program)
                    .join(
                        Program,
                        (Program.id == ProgramCurriculum.program_id)
                        & (Program.tenant_id == ProgramCurriculum.tenant_id),
                    )
                    .where(
                        ProgramCurriculum.tenant_id == tenant_ctx.tenant_id,
                        ProgramCurriculum.id == entry_id,
                    )
                )
            ).one_or_none()
            if row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="CURRICULUM_ENTRY_NOT_FOUND",
                    title="Curriculum Entry Not Found",
                    detail="Curriculum entry not found in this university.",
                )
            _, program = row
            program_dept_id = program.department_id
            program_code = program.code

        await self._require_scope(
            identity=identity,
            tenant_id=tenant_ctx.tenant_id,
            permission="academic.curriculum.manage",
            resource_type="program_curriculum",
            resource_id=str(entry_id),
            department_id=program_dept_id,
        )

        async with self._db.tenant_session(tenant_ctx) as db:
            deleted_id = (
                await db.execute(
                    delete(ProgramCurriculum)
                    .where(
                        ProgramCurriculum.tenant_id == tenant_ctx.tenant_id,
                        ProgramCurriculum.id == entry_id,
                    )
                    .returning(ProgramCurriculum.id)
                )
            ).scalar_one_or_none()
            if deleted_id is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="CURRICULUM_ENTRY_NOT_FOUND",
                    title="Curriculum Entry Not Found",
                    detail="Curriculum entry not found in this university.",
                )
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="academic.curriculum.removed",
                resource_type="program_curriculum",
                resource_id=str(entry_id),
                reason=program_code,
            )
