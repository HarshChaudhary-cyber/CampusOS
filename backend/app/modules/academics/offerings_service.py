"""Service layer for Course Offerings, Sections, and Student Course Registration."""

from datetime import UTC, datetime
from typing import NoReturn
from uuid import UUID

from fastapi import status
from sqlalchemy import func, or_, select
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
    CourseOffering,
    CourseRegistration,
    CourseSection,
    Program,
    ProgramCurriculum,
)
from app.modules.academics.schemas import (
    CourseOfferingCreateRequest,
    CourseOfferingItem,
    CourseOfferingLifecycleRequest,
    CourseOfferingUpdateRequest,
    CourseRegistrationCreateRequest,
    CourseRegistrationDropRequest,
    CourseRegistrationItem,
    CourseSectionCreateRequest,
    CourseSectionItem,
    CourseSectionUpdateRequest,
)
from app.modules.access.dependencies import record_authz_denial
from app.modules.access.evaluator import (
    ResourceTarget,
    evaluate_institutional_authorization,
    resolve_institutional_scope_filter,
)
from app.modules.access.models import AuthzAuditEvent, Department, InstitutionalMembership
from app.modules.admissions.models import Applicant
from app.modules.sis.models import Student, StudentAcademicAssociation

_ALLOWED_OFFERING_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"open", "archived"}),
    "open": frozenset({"closed"}),
    "closed": frozenset({"open", "archived"}),
    "archived": frozenset(),
}


def _extract_constraint_name(exc: IntegrityError) -> str:
    cause = getattr(exc.orig, "__cause__", None)
    name = getattr(cause, "constraint_name", None) or getattr(exc.orig, "constraint_name", None)
    if isinstance(name, str) and name:
        return name
    return str(exc.orig or exc)


def _raise_offerings_conflict(exc: IntegrityError, *, fallback_detail: str) -> NoReturn:
    constraint = _extract_constraint_name(exc)
    if (
        "uq_course_offerings_term_course_program" in constraint
        or "uq_course_offerings_term_course_general" in constraint
    ):
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="OFFERING_ALREADY_EXISTS",
            title="Duplicate Course Offering",
            detail=(
                "A non-archived course offering for this course and term context already exists."
            ),
        ) from exc
    if "uq_course_sections_offering_code" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="SECTION_CODE_EXISTS",
            title="Duplicate Section Code",
            detail="A section with this code already exists in the selected course offering.",
        ) from exc
    if "uq_course_registrations_one_active" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="STUDENT_ALREADY_REGISTERED",
            title="Student Already Registered",
            detail=(
                "This student already has an active registration in an offering of this course."
            ),
        ) from exc
    if "ck_section_enrollment_bounds" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="SECTION_CAPACITY_EXCEEDED",
            title="Section Capacity Exceeded",
            detail="Section enrollment cannot exceed max capacity or fall below zero.",
        ) from exc
    raise CampusOSError(
        status_code=status.HTTP_409_CONFLICT,
        code="ACADEMIC_OFFERING_CONFLICT",
        title="Course Offering Conflict",
        detail=fallback_detail,
    ) from exc


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


def _clean_code(value: str) -> str:
    return value.strip().upper()


class AcademicOfferingsService:
    """Service layer for Course Offerings, Course Sections, and Student Course Registration."""

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db_manager = db_manager

    def _add_audit_event(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        actor_user_id: UUID,
        membership_id: UUID | None = None,
        action: str,
        resource_type: str,
        resource_id: UUID,
        department_id: UUID | None = None,
        metadata_json: dict[str, object] | None = None,
    ) -> None:
        detail_parts = []
        if department_id is not None:
            detail_parts.append(f"dept={department_id}")
        if metadata_json:
            detail_parts.extend(f"{k}={v}" for k, v in metadata_json.items() if v is not None)
        reason_text = ", ".join(detail_parts)[:255] if detail_parts else None
        db.add(
            AuthzAuditEvent(
                tenant_id=tenant_id,
                actor_user_id=actor_user_id,
                target_user_id=None,
                membership_id=membership_id,
                action=action,
                outcome="success",
                resource_type=resource_type,
                resource_id=str(resource_id),
                reason=reason_text,
                correlation_id=correlation_id_ctx.get("-"),
            )
        )

    async def _authorize_department_scope(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        permission: str,
        department_id: UUID,
        resource_type: str,
        resource_id: UUID,
    ) -> None:
        decision = evaluate_institutional_authorization(
            identity=identity,
            permission=permission,
            target=ResourceTarget(tenant_id=tenant_ctx.tenant_id, department_id=department_id),
        )
        if not decision.allowed:
            await record_authz_denial(
                self._db_manager,
                actor_user_id=identity.user_id,
                tenant_id=tenant_ctx.tenant_id,
                membership_id=identity.membership_id,
                action=f"{permission}.denied",
                resource_type=resource_type,
                resource_id=str(resource_id),
                reason=decision.reason,
            )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="FORBIDDEN",
                title="Institutional Access Denied",
                detail=decision.reason,
            )

    async def _validate_faculty_member(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        faculty_user_id: UUID | None,
    ) -> None:
        if faculty_user_id is None:
            return
        member_id = (
            await db.execute(
                select(InstitutionalMembership.id).where(
                    InstitutionalMembership.tenant_id == tenant_id,
                    InstitutionalMembership.user_id == faculty_user_id,
                    InstitutionalMembership.status == "active",
                )
            )
        ).scalar_one_or_none()
        if member_id is None:
            raise CampusOSError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="INVALID_FACULTY_MEMBERSHIP",
                title="Invalid Faculty Reference",
                detail="Assigned faculty user must hold an active membership in this university.",
            )

    async def _offering_stats_map(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        offering_ids: list[UUID],
    ) -> dict[UUID, tuple[int, int, int]]:
        if not offering_ids:
            return {}
        rows = (
            await db.execute(
                select(
                    CourseSection.offering_id,
                    func.count(CourseSection.id),
                    func.coalesce(func.sum(CourseSection.max_capacity), 0),
                    func.coalesce(func.sum(CourseSection.current_enrollment), 0),
                )
                .where(
                    CourseSection.tenant_id == tenant_id,
                    CourseSection.offering_id.in_(offering_ids),
                    CourseSection.status != "archived",
                )
                .group_by(CourseSection.offering_id)
            )
        ).all()
        return {
            offering_id: (int(count), int(cap), int(enrolled))
            for offering_id, count, cap, enrolled in rows
        }

    def _serialize_offering(
        self,
        offering: CourseOffering,
        *,
        dept_code: str,
        dept_name: str,
        course: Course,
        year: AcademicYear,
        term: AcademicTerm,
        program: Program | None,
        stats: tuple[int, int, int],
    ) -> CourseOfferingItem:
        section_count, total_capacity, total_enrolled = stats
        return CourseOfferingItem(
            id=offering.id,
            tenant_id=offering.tenant_id,
            department_id=offering.department_id,
            department_code=dept_code,
            department_name=dept_name,
            course_id=course.id,
            course_code=course.code,
            course_title=course.title,
            course_credits=course.credits,
            course_type=course.course_type,
            academic_year_id=year.id,
            academic_year_code=year.code,
            academic_year_name=year.name,
            academic_term_id=term.id,
            academic_term_code=term.code,
            academic_term_name=term.name,
            academic_term_status=term.status,
            program_id=program.id if program else None,
            program_code=program.code if program else None,
            program_name=program.name if program else None,
            status=offering.status,
            notes=offering.notes,
            section_count=section_count,
            total_capacity=total_capacity,
            total_enrolled=total_enrolled,
            created_at=offering.created_at,
            updated_at=offering.updated_at,
        )

    def _serialize_section(self, section: CourseSection) -> CourseSectionItem:
        remaining = max(0, section.max_capacity - section.current_enrollment)
        return CourseSectionItem(
            id=section.id,
            tenant_id=section.tenant_id,
            offering_id=section.offering_id,
            section_code=section.section_code,
            section_name=section.section_name,
            max_capacity=section.max_capacity,
            current_enrollment=section.current_enrollment,
            remaining_seats=remaining,
            status=section.status,
            faculty_user_id=section.faculty_user_id,
            room_reference=section.room_reference,
            created_at=section.created_at,
            updated_at=section.updated_at,
        )

    async def _load_offering_item(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        offering_id: UUID,
    ) -> CourseOfferingItem | None:
        row = (
            await db.execute(
                select(
                    CourseOffering,
                    Department.code,
                    Department.name,
                    Course,
                    AcademicYear,
                    AcademicTerm,
                    Program,
                )
                .join(
                    Department,
                    (Department.tenant_id == CourseOffering.tenant_id)
                    & (Department.id == CourseOffering.department_id),
                )
                .join(
                    Course,
                    (Course.tenant_id == CourseOffering.tenant_id)
                    & (Course.id == CourseOffering.course_id),
                )
                .join(
                    AcademicYear,
                    (AcademicYear.tenant_id == CourseOffering.tenant_id)
                    & (AcademicYear.id == CourseOffering.academic_year_id),
                )
                .join(
                    AcademicTerm,
                    (AcademicTerm.tenant_id == CourseOffering.tenant_id)
                    & (AcademicTerm.id == CourseOffering.academic_term_id),
                )
                .outerjoin(
                    Program,
                    (Program.tenant_id == CourseOffering.tenant_id)
                    & (Program.id == CourseOffering.program_id),
                )
                .where(
                    CourseOffering.tenant_id == tenant_id,
                    CourseOffering.id == offering_id,
                )
            )
        ).one_or_none()
        if row is None:
            return None
        offering, dept_code, dept_name, course, year, term, program = row
        stats = await self._offering_stats_map(db, tenant_id=tenant_id, offering_ids=[offering.id])
        return self._serialize_offering(
            offering,
            dept_code=dept_code,
            dept_name=dept_name,
            course=course,
            year=year,
            term=term,
            program=program,
            stats=stats.get(offering.id, (0, 0, 0)),
        )

    # -----------------------------------------------------------------------
    # Course Offerings
    # -----------------------------------------------------------------------

    async def list_offerings(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        academic_term_id: UUID | None = None,
        program_id: UUID | None = None,
        department_id: UUID | None = None,
        status_filter: str | None = None,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[CourseOfferingItem], int]:
        scope = resolve_institutional_scope_filter(
            identity=identity,
            permission="academic.offering.view",
        )
        if not scope.has_access:
            return [], 0
        filters = [CourseOffering.tenant_id == tenant_ctx.tenant_id]
        if not scope.institution_wide:
            if not scope.department_ids:
                return [], 0
            filters.append(CourseOffering.department_id.in_(scope.department_ids))
        if academic_term_id is not None:
            filters.append(CourseOffering.academic_term_id == academic_term_id)
        if program_id is not None:
            filters.append(CourseOffering.program_id == program_id)
        if department_id is not None:
            filters.append(CourseOffering.department_id == department_id)
        if status_filter is not None:
            filters.append(CourseOffering.status == status_filter)
        if q and q.strip():
            term_q = f"%{q.strip()}%"
            filters.append(
                or_(
                    Course.code.ilike(term_q),
                    Course.title.ilike(term_q),
                    AcademicTerm.code.ilike(term_q),
                    AcademicTerm.name.ilike(term_q),
                )
            )

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            total = int(
                (
                    await db.execute(
                        select(func.count(CourseOffering.id))
                        .select_from(CourseOffering)
                        .join(
                            Course,
                            (Course.tenant_id == CourseOffering.tenant_id)
                            & (Course.id == CourseOffering.course_id),
                        )
                        .join(
                            AcademicTerm,
                            (AcademicTerm.tenant_id == CourseOffering.tenant_id)
                            & (AcademicTerm.id == CourseOffering.academic_term_id),
                        )
                        .where(*filters)
                    )
                ).scalar_one()
            )
            rows = (
                await db.execute(
                    select(
                        CourseOffering,
                        Department.code,
                        Department.name,
                        Course,
                        AcademicYear,
                        AcademicTerm,
                        Program,
                    )
                    .join(
                        Department,
                        (Department.tenant_id == CourseOffering.tenant_id)
                        & (Department.id == CourseOffering.department_id),
                    )
                    .join(
                        Course,
                        (Course.tenant_id == CourseOffering.tenant_id)
                        & (Course.id == CourseOffering.course_id),
                    )
                    .join(
                        AcademicYear,
                        (AcademicYear.tenant_id == CourseOffering.tenant_id)
                        & (AcademicYear.id == CourseOffering.academic_year_id),
                    )
                    .join(
                        AcademicTerm,
                        (AcademicTerm.tenant_id == CourseOffering.tenant_id)
                        & (AcademicTerm.id == CourseOffering.academic_term_id),
                    )
                    .outerjoin(
                        Program,
                        (Program.tenant_id == CourseOffering.tenant_id)
                        & (Program.id == CourseOffering.program_id),
                    )
                    .where(*filters)
                    .order_by(AcademicTerm.start_date.desc(), Course.code.asc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
            stats_map = await self._offering_stats_map(
                db,
                tenant_id=tenant_ctx.tenant_id,
                offering_ids=[row[0].id for row in rows],
            )
            items = [
                self._serialize_offering(
                    offering,
                    dept_code=dept_code,
                    dept_name=dept_name,
                    course=course,
                    year=year,
                    term=term,
                    program=program,
                    stats=stats_map.get(offering.id, (0, 0, 0)),
                )
                for offering, dept_code, dept_name, course, year, term, program in rows
            ]
            return items, total

    async def get_offering(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        offering_id: UUID,
    ) -> CourseOfferingItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            item = await self._load_offering_item(
                db,
                tenant_id=tenant_ctx.tenant_id,
                offering_id=offering_id,
            )
            if item is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="OFFERING_NOT_FOUND",
                    title="Course Offering Not Found",
                    detail="Course offering not found in this university.",
                )
        await self._authorize_department_scope(
            identity=identity,
            tenant_ctx=tenant_ctx,
            permission="academic.offering.view",
            department_id=item.department_id,
            resource_type="course_offering",
            resource_id=offering_id,
        )
        return item

    async def create_offering(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: CourseOfferingCreateRequest,
    ) -> CourseOfferingItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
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
                    detail="Course not found in this university.",
                )
            if course.status == "archived":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="COURSE_ARCHIVED",
                    title="Course Archived",
                    detail="Archived courses cannot be scheduled as new offerings.",
                )

            await self._authorize_department_scope(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.offering.manage",
                department_id=course.department_id,
                resource_type="course",
                resource_id=course.id,
            )

            term = (
                await db.execute(
                    select(AcademicTerm).where(
                        AcademicTerm.tenant_id == tenant_ctx.tenant_id,
                        AcademicTerm.id == payload.academic_term_id,
                    )
                )
            ).scalar_one_or_none()
            if term is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ACADEMIC_TERM_NOT_FOUND",
                    title="Academic Term Not Found",
                    detail="Academic term not found in this university.",
                )
            if term.status not in {"draft", "active"}:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="TERM_NOT_ELIGIBLE_FOR_OFFERING",
                    title="Academic Term Closed",
                    detail=(
                        "Course offerings can only be created in draft or active academic terms."
                    ),
                )

            if payload.program_id is not None:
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
                        detail="Selected program does not exist in this university.",
                    )
                if program.status == "archived":
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="PROGRAM_ARCHIVED",
                        title="Program Archived",
                        detail="Archived programs cannot be assigned to new course offerings.",
                    )

            offering = CourseOffering(
                tenant_id=tenant_ctx.tenant_id,
                department_id=course.department_id,
                course_id=course.id,
                academic_year_id=term.academic_year_id,
                academic_term_id=term.id,
                program_id=payload.program_id,
                status="draft",
                notes=_clean_text(payload.notes),
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(offering)
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_offerings_conflict(
                    exc, fallback_detail="Unable to create duplicate course offering."
                )

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="academic.offering.created",
                resource_type="course_offering",
                resource_id=offering.id,
                department_id=offering.department_id,
                metadata_json={
                    "course_code": course.code,
                    "term_code": term.code,
                    "program_id": str(payload.program_id) if payload.program_id else None,
                },
            )
            item = await self._load_offering_item(
                db,
                tenant_id=tenant_ctx.tenant_id,
                offering_id=offering.id,
            )
            assert item is not None
            return item

    async def update_offering(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        offering_id: UUID,
        payload: CourseOfferingUpdateRequest,
    ) -> CourseOfferingItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            offering = (
                await db.execute(
                    select(CourseOffering)
                    .where(
                        CourseOffering.tenant_id == tenant_ctx.tenant_id,
                        CourseOffering.id == offering_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if offering is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="OFFERING_NOT_FOUND",
                    title="Course Offering Not Found",
                    detail="Course offering not found in this university.",
                )

            await self._authorize_department_scope(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.offering.manage",
                department_id=offering.department_id,
                resource_type="course_offering",
                resource_id=offering.id,
            )

            if offering.status == "archived":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="OFFERING_ARCHIVED",
                    title="Course Offering Archived",
                    detail="Archived course offerings are read-only.",
                )

            if (
                "program_id" in payload.model_fields_set
                and payload.program_id != offering.program_id
            ):
                active_regs = int(
                    (
                        await db.execute(
                            select(func.count(CourseRegistration.id)).where(
                                CourseRegistration.tenant_id == tenant_ctx.tenant_id,
                                CourseRegistration.offering_id == offering.id,
                                CourseRegistration.status == "registered",
                            )
                        )
                    ).scalar_one()
                )
                if active_regs > 0:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="OFFERING_HAS_REGISTRATIONS",
                        title="Active Registrations Present",
                        detail=("Cannot change program restriction once students are registered."),
                    )
                if payload.program_id is not None:
                    program = (
                        await db.execute(
                            select(Program).where(
                                Program.tenant_id == tenant_ctx.tenant_id,
                                Program.id == payload.program_id,
                            )
                        )
                    ).scalar_one_or_none()
                    if program is None or program.status == "archived":
                        raise CampusOSError(
                            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            code="PROGRAM_NOT_ELIGIBLE",
                            title="Program Not Eligible",
                            detail="Program must exist and must not be archived.",
                        )
                offering.program_id = payload.program_id

            if "notes" in payload.model_fields_set:
                offering.notes = _clean_text(payload.notes)

            offering.updated_by_user_id = identity.user_id
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_offerings_conflict(exc, fallback_detail="Unable to update course offering.")

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="academic.offering.updated",
                resource_type="course_offering",
                resource_id=offering.id,
                department_id=offering.department_id,
            )
            item = await self._load_offering_item(
                db,
                tenant_id=tenant_ctx.tenant_id,
                offering_id=offering.id,
            )
            assert item is not None
            return item

    async def transition_offering_status(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        offering_id: UUID,
        payload: CourseOfferingLifecycleRequest,
    ) -> CourseOfferingItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            offering = (
                await db.execute(
                    select(CourseOffering)
                    .where(
                        CourseOffering.tenant_id == tenant_ctx.tenant_id,
                        CourseOffering.id == offering_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if offering is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="OFFERING_NOT_FOUND",
                    title="Course Offering Not Found",
                    detail="Course offering not found in this university.",
                )

            await self._authorize_department_scope(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.offering.manage",
                department_id=offering.department_id,
                resource_type="course_offering",
                resource_id=offering.id,
            )

            target_status = payload.status
            if offering.status == target_status:
                item = await self._load_offering_item(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    offering_id=offering.id,
                )
                assert item is not None
                return item

            allowed_targets = _ALLOWED_OFFERING_TRANSITIONS.get(offering.status, frozenset())
            if target_status not in allowed_targets:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="INVALID_OFFERING_STATUS_TRANSITION",
                    title="Invalid Course Offering Transition",
                    detail=(
                        f"Course offering cannot transition from '{offering.status}' "
                        f"to '{target_status}'."
                    ),
                )

            if target_status == "open":
                course = (
                    await db.execute(
                        select(Course).where(
                            Course.tenant_id == tenant_ctx.tenant_id,
                            Course.id == offering.course_id,
                        )
                    )
                ).scalar_one()
                term = (
                    await db.execute(
                        select(AcademicTerm).where(
                            AcademicTerm.tenant_id == tenant_ctx.tenant_id,
                            AcademicTerm.id == offering.academic_term_id,
                        )
                    )
                ).scalar_one()
                if course.status != "active":
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="COURSE_NOT_ACTIVE",
                        title="Course Not Active",
                        detail="Only active catalog courses can be opened for registration.",
                    )
                if term.status not in {"draft", "active"}:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="TERM_NOT_ELIGIBLE_FOR_OFFERING",
                        title="Academic Term Closed",
                        detail=("Cannot open a course offering for a completed or archived term."),
                    )
                if offering.program_id is not None:
                    prog_status = (
                        await db.execute(
                            select(Program.status).where(
                                Program.tenant_id == tenant_ctx.tenant_id,
                                Program.id == offering.program_id,
                            )
                        )
                    ).scalar_one()
                    if prog_status != "active":
                        raise CampusOSError(
                            status_code=status.HTTP_409_CONFLICT,
                            code="PROGRAM_NOT_ACTIVE",
                            title="Program Not Active",
                            detail="Restricted offering program must be active before opening.",
                        )

            previous_status = offering.status
            offering.status = target_status
            offering.updated_by_user_id = identity.user_id
            await db.flush()

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action=f"academic.offering.{target_status}",
                resource_type="course_offering",
                resource_id=offering.id,
                department_id=offering.department_id,
                metadata_json={"from_status": previous_status, "to_status": target_status},
            )
            item = await self._load_offering_item(
                db,
                tenant_id=tenant_ctx.tenant_id,
                offering_id=offering.id,
            )
            assert item is not None
            return item

    # -----------------------------------------------------------------------
    # Course Sections
    # -----------------------------------------------------------------------

    async def list_sections(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        offering_id: UUID,
    ) -> list[CourseSectionItem]:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            offering = (
                await db.execute(
                    select(CourseOffering).where(
                        CourseOffering.tenant_id == tenant_ctx.tenant_id,
                        CourseOffering.id == offering_id,
                    )
                )
            ).scalar_one_or_none()
            if offering is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="OFFERING_NOT_FOUND",
                    title="Course Offering Not Found",
                    detail="Course offering not found in this university.",
                )

            await self._authorize_department_scope(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.section.view",
                department_id=offering.department_id,
                resource_type="course_offering",
                resource_id=offering_id,
            )

            sections = (
                await db.execute(
                    select(CourseSection)
                    .where(
                        CourseSection.tenant_id == tenant_ctx.tenant_id,
                        CourseSection.offering_id == offering_id,
                    )
                    .order_by(CourseSection.section_code.asc())
                )
            ).scalars()
            return [self._serialize_section(section) for section in sections]

    async def create_section(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        offering_id: UUID,
        payload: CourseSectionCreateRequest,
    ) -> CourseSectionItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            offering = (
                await db.execute(
                    select(CourseOffering).where(
                        CourseOffering.tenant_id == tenant_ctx.tenant_id,
                        CourseOffering.id == offering_id,
                    )
                )
            ).scalar_one_or_none()
            if offering is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="OFFERING_NOT_FOUND",
                    title="Course Offering Not Found",
                    detail="Course offering not found in this university.",
                )

            await self._authorize_department_scope(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.section.manage",
                department_id=offering.department_id,
                resource_type="course_offering",
                resource_id=offering_id,
            )

            if offering.status == "archived":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="OFFERING_ARCHIVED",
                    title="Course Offering Archived",
                    detail="Cannot add sections to an archived course offering.",
                )

            await self._validate_faculty_member(
                db,
                tenant_id=tenant_ctx.tenant_id,
                faculty_user_id=payload.faculty_user_id,
            )

            section = CourseSection(
                tenant_id=tenant_ctx.tenant_id,
                offering_id=offering.id,
                section_code=_clean_code(payload.section_code),
                section_name=_clean_text(payload.section_name) or payload.section_code.strip(),
                max_capacity=payload.max_capacity,
                current_enrollment=0,
                status=payload.status,
                faculty_user_id=payload.faculty_user_id,
                room_reference=_clean_text(payload.room_reference),
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(section)
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_offerings_conflict(
                    exc, fallback_detail="Unable to create duplicate course section."
                )

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="academic.section.created",
                resource_type="course_section",
                resource_id=section.id,
                department_id=offering.department_id,
                metadata_json={
                    "offering_id": str(offering.id),
                    "section_code": section.section_code,
                    "max_capacity": section.max_capacity,
                },
            )
            await db.refresh(section)
            return self._serialize_section(section)

    async def update_section(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        section_id: UUID,
        payload: CourseSectionUpdateRequest,
    ) -> CourseSectionItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            section = (
                await db.execute(
                    select(CourseSection)
                    .where(
                        CourseSection.tenant_id == tenant_ctx.tenant_id,
                        CourseSection.id == section_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if section is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="SECTION_NOT_FOUND",
                    title="Course Section Not Found",
                    detail="Course section not found in this university.",
                )

            offering = (
                await db.execute(
                    select(CourseOffering).where(
                        CourseOffering.tenant_id == tenant_ctx.tenant_id,
                        CourseOffering.id == section.offering_id,
                    )
                )
            ).scalar_one()

            await self._authorize_department_scope(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.section.manage",
                department_id=offering.department_id,
                resource_type="course_section",
                resource_id=section.id,
            )

            if section.status == "archived":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="SECTION_ARCHIVED",
                    title="Course Section Archived",
                    detail="Archived sections are read-only.",
                )

            if payload.section_name is not None:
                section.section_name = _clean_text(payload.section_name) or section.section_name

            if payload.max_capacity is not None:
                if payload.max_capacity < section.current_enrollment:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="CAPACITY_BELOW_CURRENT_ENROLLMENT",
                        title="Capacity Below Current Enrollment",
                        detail=(
                            f"Cannot reduce capacity to {payload.max_capacity} because "
                            f"{section.current_enrollment} students are currently registered."
                        ),
                    )
                section.max_capacity = payload.max_capacity

            if payload.status is not None and payload.status != section.status:
                if payload.status == "archived" and section.current_enrollment > 0:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="SECTION_HAS_ACTIVE_REGISTRATIONS",
                        title="Active Registrations Present",
                        detail="Cannot archive a section with active student registrations.",
                    )
                section.status = payload.status

            if "faculty_user_id" in payload.model_fields_set:
                await self._validate_faculty_member(
                    db,
                    tenant_id=tenant_ctx.tenant_id,
                    faculty_user_id=payload.faculty_user_id,
                )
                section.faculty_user_id = payload.faculty_user_id

            if "room_reference" in payload.model_fields_set:
                section.room_reference = _clean_text(payload.room_reference)

            section.updated_by_user_id = identity.user_id
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_offerings_conflict(exc, fallback_detail="Unable to update course section.")

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="academic.section.updated",
                resource_type="course_section",
                resource_id=section.id,
                department_id=offering.department_id,
            )
            await db.refresh(section)
            return self._serialize_section(section)

    # -----------------------------------------------------------------------
    # Student Course Registrations
    # -----------------------------------------------------------------------

    def _serialize_registration(
        self,
        reg: CourseRegistration,
        *,
        student: Student,
        student_full_name: str,
        assoc_program_id: UUID | None,
        assoc_program_code: str | None,
        assoc_cohort: str | None,
        course: Course,
        term: AcademicTerm,
        section: CourseSection,
    ) -> CourseRegistrationItem:
        return CourseRegistrationItem(
            id=reg.id,
            tenant_id=reg.tenant_id,
            student_id=student.id,
            student_number=student.student_number,
            student_name=student.preferred_name or student_full_name,
            student_status=student.status,
            program_id=assoc_program_id,
            program_code=assoc_program_code,
            cohort_label=assoc_cohort,
            offering_id=reg.offering_id,
            course_id=course.id,
            course_code=course.code,
            course_title=course.title,
            course_credits=course.credits,
            academic_term_id=term.id,
            academic_term_code=term.code,
            academic_term_name=term.name,
            section_id=section.id,
            section_code=section.section_code,
            section_name=section.section_name,
            status=reg.status,
            registered_at=reg.registered_at,
            dropped_at=reg.dropped_at,
            drop_reason=reg.drop_reason,
            created_at=reg.created_at,
            updated_at=reg.updated_at,
        )

    async def _load_registration_item(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        registration_id: UUID,
    ) -> CourseRegistrationItem | None:
        row = (
            await db.execute(
                select(
                    CourseRegistration,
                    Student,
                    Applicant.full_name,
                    StudentAcademicAssociation.program_id,
                    Program.code,
                    StudentAcademicAssociation.cohort_label,
                    Course,
                    AcademicTerm,
                    CourseSection,
                )
                .join(
                    Student,
                    (Student.tenant_id == CourseRegistration.tenant_id)
                    & (Student.id == CourseRegistration.student_id),
                )
                .join(
                    Applicant,
                    (Applicant.tenant_id == Student.tenant_id)
                    & (Applicant.id == Student.applicant_id),
                )
                .outerjoin(
                    StudentAcademicAssociation,
                    (StudentAcademicAssociation.tenant_id == Student.tenant_id)
                    & (StudentAcademicAssociation.student_id == Student.id)
                    & (StudentAcademicAssociation.is_primary.is_(True)),
                )
                .outerjoin(
                    Program,
                    (Program.tenant_id == StudentAcademicAssociation.tenant_id)
                    & (Program.id == StudentAcademicAssociation.program_id),
                )
                .join(
                    CourseOffering,
                    (CourseOffering.tenant_id == CourseRegistration.tenant_id)
                    & (CourseOffering.id == CourseRegistration.offering_id),
                )
                .join(
                    Course,
                    (Course.tenant_id == CourseOffering.tenant_id)
                    & (Course.id == CourseOffering.course_id),
                )
                .join(
                    AcademicTerm,
                    (AcademicTerm.tenant_id == CourseOffering.tenant_id)
                    & (AcademicTerm.id == CourseOffering.academic_term_id),
                )
                .join(
                    CourseSection,
                    (CourseSection.tenant_id == CourseRegistration.tenant_id)
                    & (CourseSection.id == CourseRegistration.section_id),
                )
                .where(
                    CourseRegistration.tenant_id == tenant_id,
                    CourseRegistration.id == registration_id,
                )
            )
        ).one_or_none()
        if row is None:
            return None
        (
            reg,
            student,
            full_name,
            assoc_prog_id,
            assoc_prog_code,
            assoc_cohort,
            course,
            term,
            section,
        ) = row
        return self._serialize_registration(
            reg,
            student=student,
            student_full_name=full_name,
            assoc_program_id=assoc_prog_id,
            assoc_program_code=assoc_prog_code,
            assoc_cohort=assoc_cohort,
            course=course,
            term=term,
            section=section,
        )

    async def list_registrations(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        student_id: UUID | None = None,
        section_id: UUID | None = None,
        offering_id: UUID | None = None,
        academic_term_id: UUID | None = None,
        status_filter: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[CourseRegistrationItem], int]:
        scope = resolve_institutional_scope_filter(
            identity=identity,
            permission="academic.registration.view",
        )
        if not scope.has_access:
            return [], 0
        filters = [CourseRegistration.tenant_id == tenant_ctx.tenant_id]
        if not scope.institution_wide:
            if not scope.department_ids:
                return [], 0
            filters.append(CourseOffering.department_id.in_(scope.department_ids))
        if student_id is not None:
            filters.append(CourseRegistration.student_id == student_id)
        if section_id is not None:
            filters.append(CourseRegistration.section_id == section_id)
        if offering_id is not None:
            filters.append(CourseRegistration.offering_id == offering_id)
        if academic_term_id is not None:
            filters.append(CourseOffering.academic_term_id == academic_term_id)
        if status_filter is not None:
            filters.append(CourseRegistration.status == status_filter)

        async with self._db_manager.tenant_session(tenant_ctx) as db:
            if section_id is not None:
                section_dept = (
                    await db.execute(
                        select(CourseOffering.department_id)
                        .join(
                            CourseSection,
                            (CourseSection.tenant_id == CourseOffering.tenant_id)
                            & (CourseSection.offering_id == CourseOffering.id),
                        )
                        .where(
                            CourseSection.tenant_id == tenant_ctx.tenant_id,
                            CourseSection.id == section_id,
                        )
                    )
                ).scalar_one_or_none()
                if section_dept is None:
                    raise CampusOSError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        code="SECTION_NOT_FOUND",
                        title="Course Section Not Found",
                        detail="Course section not found in this university.",
                    )
                await self._authorize_department_scope(
                    identity=identity,
                    tenant_ctx=tenant_ctx,
                    permission="academic.registration.view",
                    department_id=section_dept,
                    resource_type="course_section",
                    resource_id=section_id,
                )

            total = int(
                (
                    await db.execute(
                        select(func.count(CourseRegistration.id))
                        .select_from(CourseRegistration)
                        .join(
                            CourseOffering,
                            (CourseOffering.tenant_id == CourseRegistration.tenant_id)
                            & (CourseOffering.id == CourseRegistration.offering_id),
                        )
                        .where(*filters)
                    )
                ).scalar_one()
            )
            rows = (
                await db.execute(
                    select(
                        CourseRegistration,
                        Student,
                        Applicant.full_name,
                        StudentAcademicAssociation.program_id,
                        Program.code,
                        StudentAcademicAssociation.cohort_label,
                        Course,
                        AcademicTerm,
                        CourseSection,
                    )
                    .join(
                        Student,
                        (Student.tenant_id == CourseRegistration.tenant_id)
                        & (Student.id == CourseRegistration.student_id),
                    )
                    .join(
                        Applicant,
                        (Applicant.tenant_id == Student.tenant_id)
                        & (Applicant.id == Student.applicant_id),
                    )
                    .outerjoin(
                        StudentAcademicAssociation,
                        (StudentAcademicAssociation.tenant_id == Student.tenant_id)
                        & (StudentAcademicAssociation.student_id == Student.id)
                        & (StudentAcademicAssociation.is_primary.is_(True)),
                    )
                    .outerjoin(
                        Program,
                        (Program.tenant_id == StudentAcademicAssociation.tenant_id)
                        & (Program.id == StudentAcademicAssociation.program_id),
                    )
                    .join(
                        CourseOffering,
                        (CourseOffering.tenant_id == CourseRegistration.tenant_id)
                        & (CourseOffering.id == CourseRegistration.offering_id),
                    )
                    .join(
                        Course,
                        (Course.tenant_id == CourseOffering.tenant_id)
                        & (Course.id == CourseOffering.course_id),
                    )
                    .join(
                        AcademicTerm,
                        (AcademicTerm.tenant_id == CourseOffering.tenant_id)
                        & (AcademicTerm.id == CourseOffering.academic_term_id),
                    )
                    .join(
                        CourseSection,
                        (CourseSection.tenant_id == CourseRegistration.tenant_id)
                        & (CourseSection.id == CourseRegistration.section_id),
                    )
                    .where(*filters)
                    .order_by(CourseRegistration.registered_at.desc(), Student.student_number.asc())
                    .limit(limit)
                    .offset(offset)
                )
            ).all()
            items = [
                self._serialize_registration(
                    reg,
                    student=student,
                    student_full_name=full_name,
                    assoc_program_id=assoc_prog_id,
                    assoc_program_code=assoc_prog_code,
                    assoc_cohort=assoc_cohort,
                    course=course,
                    term=term,
                    section=section,
                )
                for (
                    reg,
                    student,
                    full_name,
                    assoc_prog_id,
                    assoc_prog_code,
                    assoc_cohort,
                    course,
                    term,
                    section,
                ) in rows
            ]
            return items, total

    async def register_student(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: CourseRegistrationCreateRequest,
    ) -> CourseRegistrationItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            section = (
                await db.execute(
                    select(CourseSection)
                    .where(
                        CourseSection.tenant_id == tenant_ctx.tenant_id,
                        CourseSection.id == payload.section_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if section is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="SECTION_NOT_FOUND",
                    title="Course Section Not Found",
                    detail="Course section not found in this university.",
                )

            offering = (
                await db.execute(
                    select(CourseOffering).where(
                        CourseOffering.tenant_id == tenant_ctx.tenant_id,
                        CourseOffering.id == section.offering_id,
                    )
                )
            ).scalar_one()

            await self._authorize_department_scope(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.registration.manage",
                department_id=offering.department_id,
                resource_type="course_section",
                resource_id=section.id,
            )

            term = (
                await db.execute(
                    select(AcademicTerm).where(
                        AcademicTerm.tenant_id == tenant_ctx.tenant_id,
                        AcademicTerm.id == offering.academic_term_id,
                    )
                )
            ).scalar_one()
            course = (
                await db.execute(
                    select(Course).where(
                        Course.tenant_id == tenant_ctx.tenant_id,
                        Course.id == offering.course_id,
                    )
                )
            ).scalar_one()

            if term.academic_year_id != offering.academic_year_id:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="ACADEMIC_TERM_YEAR_MISMATCH",
                    title="Academic Term Mismatch",
                    detail="Offering term does not align with its academic year.",
                )
            if term.status != "active":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="ACADEMIC_TERM_NOT_ACTIVE",
                    title="Academic Term Not Active",
                    detail=(
                        "Student registration is only permitted when the offering's "
                        "academic term is active."
                    ),
                )
            if course.status != "active":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="COURSE_NOT_ACTIVE",
                    title="Course Not Active",
                    detail="Registrations are only allowed for active catalog courses.",
                )
            if offering.status != "open":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="OFFERING_NOT_OPEN",
                    title="Course Offering Not Open",
                    detail="Course offering must be open before registering students.",
                )
            if section.status != "open":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="SECTION_NOT_OPEN",
                    title="Course Section Not Open",
                    detail="Selected course section is not open for registration.",
                )

            student = (
                await db.execute(
                    select(Student).where(
                        Student.tenant_id == tenant_ctx.tenant_id,
                        Student.id == payload.student_id,
                    )
                )
            ).scalar_one_or_none()
            if student is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="STUDENT_NOT_FOUND",
                    title="Student Not Found",
                    detail="Student record not found in this university.",
                )
            if student.status != "enrolled":
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="STUDENT_NOT_ELIGIBLE_STATUS",
                    title="Student Not Eligible for Registration",
                    detail=(
                        f"Student with status '{student.status}' cannot register for courses; "
                        "status must be 'enrolled'."
                    ),
                )

            primary_assoc = (
                await db.execute(
                    select(StudentAcademicAssociation).where(
                        StudentAcademicAssociation.tenant_id == tenant_ctx.tenant_id,
                        StudentAcademicAssociation.student_id == student.id,
                        StudentAcademicAssociation.is_primary.is_(True),
                    )
                )
            ).scalar_one_or_none()
            if primary_assoc is None or primary_assoc.academic_status != "active":
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="STUDENT_ACADEMIC_ASSOCIATION_INACTIVE",
                    title="Active Academic Program Required",
                    detail=(
                        "Student must hold an active primary academic program association "
                        "to register for courses."
                    ),
                )

            if offering.program_id is not None and primary_assoc.program_id != offering.program_id:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="PROGRAM_OFFERING_MISMATCH",
                    title="Program Mismatch",
                    detail=("This course offering is restricted to a different academic program."),
                )

            curriculum_count = int(
                (
                    await db.execute(
                        select(func.count(ProgramCurriculum.id)).where(
                            ProgramCurriculum.tenant_id == tenant_ctx.tenant_id,
                            ProgramCurriculum.program_id == primary_assoc.program_id,
                        )
                    )
                ).scalar_one()
            )
            if curriculum_count > 0:
                matching_curriculum = (
                    await db.execute(
                        select(ProgramCurriculum.id)
                        .where(
                            ProgramCurriculum.tenant_id == tenant_ctx.tenant_id,
                            ProgramCurriculum.program_id == primary_assoc.program_id,
                            ProgramCurriculum.course_id == offering.course_id,
                        )
                        .limit(1)
                    )
                ).scalar_one_or_none()
                if matching_curriculum is None:
                    raise CampusOSError(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        code="COURSE_NOT_IN_CURRICULUM",
                        title="Course Not in Student Curriculum",
                        detail=(
                            "This course is not mapped in the student's academic program "
                            "curriculum."
                        ),
                    )

            existing_active = (
                await db.execute(
                    select(CourseRegistration.id).where(
                        CourseRegistration.tenant_id == tenant_ctx.tenant_id,
                        CourseRegistration.student_id == student.id,
                        CourseRegistration.offering_id == offering.id,
                        CourseRegistration.status == "registered",
                    )
                )
            ).scalar_one_or_none()
            if existing_active is not None:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="STUDENT_ALREADY_REGISTERED",
                    title="Student Already Registered",
                    detail=(
                        "Student already holds an active registration for this course offering."
                    ),
                )

            if section.current_enrollment >= section.max_capacity:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="SECTION_CAPACITY_EXCEEDED",
                    title="Section Full",
                    detail=(
                        f"Section '{section.section_code}' is at full capacity "
                        f"({section.max_capacity}/{section.max_capacity})."
                    ),
                )

            now = datetime.now(UTC)
            section.current_enrollment += 1
            section.updated_by_user_id = identity.user_id

            registration = CourseRegistration(
                tenant_id=tenant_ctx.tenant_id,
                student_id=student.id,
                offering_id=offering.id,
                section_id=section.id,
                status="registered",
                registered_at=now,
                registered_by_user_id=identity.user_id,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(registration)
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_offerings_conflict(
                    exc, fallback_detail="Unable to complete course registration."
                )

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="academic.registration.created",
                resource_type="course_registration",
                resource_id=registration.id,
                department_id=offering.department_id,
                metadata_json={
                    "student_id": str(student.id),
                    "offering_id": str(offering.id),
                    "section_id": str(section.id),
                },
            )
            item = await self._load_registration_item(
                db,
                tenant_id=tenant_ctx.tenant_id,
                registration_id=registration.id,
            )
            assert item is not None
            return item

    async def drop_registration(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        registration_id: UUID,
        payload: CourseRegistrationDropRequest,
    ) -> CourseRegistrationItem:
        async with self._db_manager.tenant_session(tenant_ctx) as db:
            reg_ref = (
                await db.execute(
                    select(
                        CourseRegistration.id,
                        CourseRegistration.section_id,
                        CourseRegistration.offering_id,
                    ).where(
                        CourseRegistration.tenant_id == tenant_ctx.tenant_id,
                        CourseRegistration.id == registration_id,
                    )
                )
            ).one_or_none()
            if reg_ref is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="REGISTRATION_NOT_FOUND",
                    title="Course Registration Not Found",
                    detail="Course registration record not found in this university.",
                )

            _, section_id, offering_id = reg_ref
            offering = (
                await db.execute(
                    select(CourseOffering).where(
                        CourseOffering.tenant_id == tenant_ctx.tenant_id,
                        CourseOffering.id == offering_id,
                    )
                )
            ).scalar_one()

            await self._authorize_department_scope(
                identity=identity,
                tenant_ctx=tenant_ctx,
                permission="academic.registration.drop",
                department_id=offering.department_id,
                resource_type="course_registration",
                resource_id=registration_id,
            )

            # Lock CourseSection before CourseRegistration consistently with register_student
            section = (
                await db.execute(
                    select(CourseSection)
                    .where(
                        CourseSection.tenant_id == tenant_ctx.tenant_id,
                        CourseSection.id == section_id,
                    )
                    .with_for_update()
                )
            ).scalar_one()
            registration = (
                await db.execute(
                    select(CourseRegistration)
                    .where(
                        CourseRegistration.tenant_id == tenant_ctx.tenant_id,
                        CourseRegistration.id == registration_id,
                    )
                    .with_for_update()
                )
            ).scalar_one()

            if registration.status == "dropped":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="REGISTRATION_ALREADY_DROPPED",
                    title="Registration Already Dropped",
                    detail="This course registration has already been dropped.",
                )

            term_status = (
                await db.execute(
                    select(AcademicTerm.status).where(
                        AcademicTerm.tenant_id == tenant_ctx.tenant_id,
                        AcademicTerm.id == offering.academic_term_id,
                    )
                )
            ).scalar_one()
            if term_status in {"completed", "archived"} or offering.status == "archived":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="DROP_WINDOW_CLOSED",
                    title="Registration Drop Not Permitted",
                    detail=(
                        "Registrations cannot be dropped for completed or archived academic terms."
                    ),
                )

            now = datetime.now(UTC)
            registration.status = "dropped"
            registration.dropped_at = now
            registration.dropped_by_user_id = identity.user_id
            registration.drop_reason = _clean_text(payload.reason)
            registration.updated_by_user_id = identity.user_id

            if section.current_enrollment > 0:
                section.current_enrollment -= 1
            section.updated_by_user_id = identity.user_id

            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_offerings_conflict(
                    exc, fallback_detail="Unable to drop course registration."
                )

            self._add_audit_event(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                action="academic.registration.dropped",
                resource_type="course_registration",
                resource_id=registration.id,
                department_id=offering.department_id,
                metadata_json={
                    "student_id": str(registration.student_id),
                    "offering_id": str(registration.offering_id),
                    "section_id": str(section.id),
                },
            )
            item = await self._load_registration_item(
                db,
                tenant_id=tenant_ctx.tenant_id,
                registration_id=registration.id,
            )
            assert item is not None
            return item
