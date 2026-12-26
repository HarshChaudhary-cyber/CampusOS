from datetime import UTC, datetime
from typing import NoReturn
from uuid import UUID

from fastapi import status
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import CampusOSError
from app.core.logging import correlation_id_ctx
from app.core.security import UserIdentity
from app.core.tenancy import TenantContext
from app.database.session import DatabaseManager
from app.modules.academics.models import AcademicTerm, AcademicYear, Program
from app.modules.access.dependencies import record_authz_denial
from app.modules.access.evaluator import (
    ResourceTarget,
    evaluate_institutional_authorization,
    resolve_institutional_scope_filter,
)
from app.modules.access.models import AuthzAuditEvent, Department, InstitutionalMembership
from app.modules.admissions.models import AdmissionCycle, Applicant, Application
from app.modules.sis.models import (
    Student,
    StudentAcademicAssociation,
    StudentNumberCounter,
)
from app.modules.sis.schemas import (
    StudentAcademicAssociationItem,
    StudentAcademicUpdateRequest,
    StudentConvertRequest,
    StudentDetailItem,
    StudentSummaryItem,
    StudentUpdateRequest,
)

_ALLOWED_STUDENT_TRANSITIONS: dict[str, frozenset[str]] = {
    "enrolled": frozenset({"enrolled", "on_leave", "graduated", "withdrawn", "suspended"}),
    "on_leave": frozenset({"on_leave", "enrolled", "withdrawn", "suspended"}),
    "suspended": frozenset({"suspended", "enrolled", "withdrawn"}),
    "graduated": frozenset({"graduated"}),
    "withdrawn": frozenset({"withdrawn"}),
}


def _extract_constraint_name(exc: IntegrityError) -> str:
    cause = getattr(exc.orig, "__cause__", None)
    name = getattr(cause, "constraint_name", None) or getattr(exc.orig, "constraint_name", None)
    if isinstance(name, str) and name:
        return name
    return str(exc.orig or exc)


def _raise_sis_conflict(exc: IntegrityError, *, fallback_detail: str) -> NoReturn:
    constraint = _extract_constraint_name(exc)
    if "uq_students_tenant_application" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="APPLICATION_ALREADY_CONVERTED",
            title="Application Already Converted",
            detail="A student record has already been created from this admission application.",
        ) from exc
    if "uq_students_tenant_number" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="DUPLICATE_STUDENT_NUMBER",
            title="Duplicate Student Number",
            detail="Allocated student number conflicted; retry the operation.",
        ) from exc
    if "uq_students_tenant_user" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="STUDENT_USER_ALREADY_LINKED",
            title="User Already Linked",
            detail=(
                "This user identity is already linked to another student record in this university."
            ),
        ) from exc
    if "uq_student_assoc_one_primary" in constraint:
        raise CampusOSError(
            status_code=status.HTTP_409_CONFLICT,
            code="PRIMARY_ASSOCIATION_CONFLICT",
            title="Primary Academic Association Conflict",
            detail="Student already has a primary academic association.",
        ) from exc
    raise CampusOSError(
        status_code=status.HTTP_409_CONFLICT,
        code="SIS_INTEGRITY_CONFLICT",
        title="Student Information System Conflict",
        detail=fallback_detail,
    ) from exc


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


def _audit(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    actor_user_id: UUID,
    membership_id: UUID | None,
    action: str,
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
            outcome="success",
            resource_type=resource_type,
            resource_id=resource_id,
            reason=reason[:255] if reason else None,
            correlation_id=correlation_id_ctx.get("-"),
        )
    )


class SisService:
    """
    Scope-aware Student Information System (SIS) domain service.

    All database queries run inside tenant-scoped RLS transactions (`tenant_session`),
    enforcing department-level authorization for sub-scoped roles and atomic
    concurrency-safe student number allocation during admission conversion.
    """

    def __init__(self, db_manager: DatabaseManager) -> None:
        self._db = db_manager

    async def _assert_department_scope(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        permission: str,
        department_id: UUID,
        resource_type: str,
        resource_id: str,
    ) -> None:
        decision = evaluate_institutional_authorization(
            identity=identity,
            permission=permission,
            target=ResourceTarget(tenant_id=tenant_ctx.tenant_id, department_id=department_id),
        )
        if not decision.allowed:
            await record_authz_denial(
                self._db,
                actor_user_id=identity.user_id,
                tenant_id=tenant_ctx.tenant_id,
                membership_id=identity.membership_id,
                action=f"{permission}.denied",
                resource_type=resource_type,
                resource_id=resource_id,
                reason=decision.reason,
            )
            raise CampusOSError(
                status_code=status.HTTP_403_FORBIDDEN,
                code="FORBIDDEN",
                title="Institutional Access Denied",
                detail=decision.reason,
            )

    async def _validate_year_and_term(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        academic_year_id: UUID | None,
        academic_term_id: UUID | None,
    ) -> tuple[AcademicYear | None, AcademicTerm | None]:
        year_obj: AcademicYear | None = None
        term_obj: AcademicTerm | None = None

        if academic_year_id is not None:
            year_obj = (
                await db.execute(
                    select(AcademicYear).where(
                        AcademicYear.tenant_id == tenant_id,
                        AcademicYear.id == academic_year_id,
                    )
                )
            ).scalar_one_or_none()
            if year_obj is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ACADEMIC_YEAR_NOT_FOUND",
                    title="Academic Year Not Found",
                    detail="Academic year not found in this university.",
                )

        if academic_term_id is not None:
            term_obj = (
                await db.execute(
                    select(AcademicTerm).where(
                        AcademicTerm.tenant_id == tenant_id,
                        AcademicTerm.id == academic_term_id,
                    )
                )
            ).scalar_one_or_none()
            if term_obj is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="ACADEMIC_TERM_NOT_FOUND",
                    title="Academic Term Not Found",
                    detail="Academic term not found in this university.",
                )
            if year_obj is None:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="ACADEMIC_YEAR_REQUIRED_FOR_TERM",
                    title="Academic Year Required",
                    detail="An academic year must be present when associating an academic term.",
                )
            if term_obj.academic_year_id != year_obj.id:
                raise CampusOSError(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    code="ACADEMIC_TERM_YEAR_MISMATCH",
                    title="Academic Term Year Mismatch",
                    detail=(
                        "Selected academic term does not belong to the associated academic year."
                    ),
                )

        return year_obj, term_obj

    async def _load_associations(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        student_id: UUID,
    ) -> list[StudentAcademicAssociationItem]:
        rows = (
            await db.execute(
                select(
                    StudentAcademicAssociation,
                    Department.code,
                    Department.name,
                    Program.code,
                    Program.name,
                    AcademicYear.code,
                    AcademicYear.name,
                    AcademicTerm.code,
                    AcademicTerm.name,
                )
                .join(
                    Department,
                    (Department.tenant_id == StudentAcademicAssociation.tenant_id)
                    & (Department.id == StudentAcademicAssociation.department_id),
                )
                .join(
                    Program,
                    (Program.tenant_id == StudentAcademicAssociation.tenant_id)
                    & (Program.id == StudentAcademicAssociation.program_id),
                )
                .outerjoin(
                    AcademicYear,
                    (AcademicYear.tenant_id == StudentAcademicAssociation.tenant_id)
                    & (AcademicYear.id == StudentAcademicAssociation.academic_year_id),
                )
                .outerjoin(
                    AcademicTerm,
                    (AcademicTerm.tenant_id == StudentAcademicAssociation.tenant_id)
                    & (AcademicTerm.id == StudentAcademicAssociation.academic_term_id),
                )
                .where(
                    StudentAcademicAssociation.tenant_id == tenant_id,
                    StudentAcademicAssociation.student_id == student_id,
                )
                .order_by(
                    StudentAcademicAssociation.is_primary.desc(),
                    StudentAcademicAssociation.created_at.desc(),
                )
            )
        ).all()
        return [
            StudentAcademicAssociationItem(
                id=assoc.id,
                student_id=assoc.student_id,
                department_id=assoc.department_id,
                department_code=d_code,
                department_name=d_name,
                program_id=assoc.program_id,
                program_code=p_code,
                program_name=p_name,
                academic_year_id=assoc.academic_year_id,
                academic_year_code=y_code,
                academic_year_name=y_name,
                academic_term_id=assoc.academic_term_id,
                academic_term_code=t_code,
                academic_term_name=t_name,
                cohort_label=assoc.cohort_label,
                academic_status=assoc.academic_status,
                is_primary=assoc.is_primary,
                effective_from=assoc.effective_from,
                notes=assoc.notes,
                created_at=assoc.created_at,
                updated_at=assoc.updated_at,
            )
            for (
                assoc,
                d_code,
                d_name,
                p_code,
                p_name,
                y_code,
                y_name,
                t_code,
                t_name,
            ) in rows
        ]

    async def _load_student_detail(
        self,
        db: AsyncSession,
        *,
        tenant_id: UUID,
        student_id: UUID,
    ) -> tuple[StudentDetailItem, UUID]:
        row = (
            await db.execute(
                select(
                    Student,
                    Applicant.full_name,
                    Application.application_number,
                    Application.cycle_id,
                    AdmissionCycle.code,
                    AdmissionCycle.name,
                    StudentAcademicAssociation,
                    Department.code,
                    Department.name,
                    Program.code,
                    Program.name,
                    AcademicYear.code,
                )
                .join(
                    Applicant,
                    (Applicant.tenant_id == Student.tenant_id)
                    & (Applicant.id == Student.applicant_id),
                )
                .join(
                    Application,
                    (Application.tenant_id == Student.tenant_id)
                    & (Application.id == Student.admission_application_id),
                )
                .join(
                    AdmissionCycle,
                    (AdmissionCycle.tenant_id == Application.tenant_id)
                    & (AdmissionCycle.id == Application.cycle_id),
                )
                .join(
                    StudentAcademicAssociation,
                    (StudentAcademicAssociation.tenant_id == Student.tenant_id)
                    & (StudentAcademicAssociation.student_id == Student.id)
                    & (StudentAcademicAssociation.is_primary.is_(True)),
                )
                .join(
                    Department,
                    (Department.tenant_id == StudentAcademicAssociation.tenant_id)
                    & (Department.id == StudentAcademicAssociation.department_id),
                )
                .join(
                    Program,
                    (Program.tenant_id == StudentAcademicAssociation.tenant_id)
                    & (Program.id == StudentAcademicAssociation.program_id),
                )
                .outerjoin(
                    AcademicYear,
                    (AcademicYear.tenant_id == StudentAcademicAssociation.tenant_id)
                    & (AcademicYear.id == StudentAcademicAssociation.academic_year_id),
                )
                .where(Student.tenant_id == tenant_id, Student.id == student_id)
            )
        ).one_or_none()
        if row is None:
            raise CampusOSError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="STUDENT_NOT_FOUND",
                title="Student Not Found",
                detail="Student record not found in this university.",
            )
        (
            student_obj,
            full_name,
            app_number,
            cycle_id,
            cycle_code,
            cycle_name,
            primary_assoc,
            dept_code,
            dept_name,
            prog_code,
            prog_name,
            year_code,
        ) = row
        associations = await self._load_associations(db, tenant_id=tenant_id, student_id=student_id)
        detail = StudentDetailItem(
            id=student_obj.id,
            tenant_id=student_obj.tenant_id,
            student_number=student_obj.student_number,
            full_name=full_name,
            preferred_name=student_obj.preferred_name,
            status=student_obj.status,
            enrolled_at=student_obj.enrolled_at,
            program_id=primary_assoc.program_id,
            program_code=prog_code,
            program_name=prog_name,
            department_id=primary_assoc.department_id,
            department_code=dept_code,
            department_name=dept_name,
            academic_year_id=primary_assoc.academic_year_id,
            academic_year_code=year_code,
            cohort_label=primary_assoc.cohort_label,
            academic_status=primary_assoc.academic_status,
            created_at=student_obj.created_at,
            updated_at=student_obj.updated_at,
            admission_application_id=student_obj.admission_application_id,
            application_number=app_number,
            cycle_id=cycle_id,
            cycle_code=cycle_code,
            cycle_name=cycle_name,
            applicant_id=student_obj.applicant_id,
            user_id=student_obj.user_id,
            institutional_email=student_obj.institutional_email,
            phone_number=student_obj.phone_number,
            emergency_contact_name=student_obj.emergency_contact_name,
            emergency_contact_phone=student_obj.emergency_contact_phone,
            created_by_user_id=student_obj.created_by_user_id,
            updated_by_user_id=student_obj.updated_by_user_id,
            academic_associations=associations,
        )
        return detail, primary_assoc.department_id

    async def list_students(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        program_id: UUID | None = None,
        academic_year_id: UUID | None = None,
        status_filter: str | None = None,
        q: str | None = None,
        limit: int = 25,
        offset: int = 0,
    ) -> tuple[list[StudentSummaryItem], int]:
        scope = resolve_institutional_scope_filter(
            identity=identity,
            permission="sis.student.view",
        )
        if not scope.has_access:
            return [], 0

        async with self._db.tenant_session(tenant_ctx) as db:
            base = (
                select(
                    Student,
                    Applicant.full_name,
                    StudentAcademicAssociation,
                    Department.code,
                    Department.name,
                    Program.code,
                    Program.name,
                    AcademicYear.code,
                )
                .join(
                    Applicant,
                    (Applicant.tenant_id == Student.tenant_id)
                    & (Applicant.id == Student.applicant_id),
                )
                .join(
                    StudentAcademicAssociation,
                    (StudentAcademicAssociation.tenant_id == Student.tenant_id)
                    & (StudentAcademicAssociation.student_id == Student.id)
                    & (StudentAcademicAssociation.is_primary.is_(True)),
                )
                .join(
                    Department,
                    (Department.tenant_id == StudentAcademicAssociation.tenant_id)
                    & (Department.id == StudentAcademicAssociation.department_id),
                )
                .join(
                    Program,
                    (Program.tenant_id == StudentAcademicAssociation.tenant_id)
                    & (Program.id == StudentAcademicAssociation.program_id),
                )
                .outerjoin(
                    AcademicYear,
                    (AcademicYear.tenant_id == StudentAcademicAssociation.tenant_id)
                    & (AcademicYear.id == StudentAcademicAssociation.academic_year_id),
                )
                .where(Student.tenant_id == tenant_ctx.tenant_id)
            )
            if not scope.institution_wide:
                if not scope.department_ids:
                    return [], 0
                base = base.where(
                    StudentAcademicAssociation.department_id.in_(scope.department_ids)
                )

            if program_id is not None:
                base = base.where(StudentAcademicAssociation.program_id == program_id)
            if academic_year_id is not None:
                base = base.where(StudentAcademicAssociation.academic_year_id == academic_year_id)
            if status_filter:
                base = base.where(Student.status == status_filter)
            if q:
                pattern = f"%{q.strip()}%"
                base = base.where(
                    Student.student_number.ilike(pattern)
                    | Applicant.full_name.ilike(pattern)
                    | Student.preferred_name.ilike(pattern)
                )

            total = (
                await db.execute(select(func.count()).select_from(base.subquery()))
            ).scalar_one()
            rows = (
                await db.execute(
                    base.order_by(Student.created_at.desc()).limit(limit).offset(offset)
                )
            ).all()

            items = [
                StudentSummaryItem(
                    id=student_obj.id,
                    tenant_id=student_obj.tenant_id,
                    student_number=student_obj.student_number,
                    full_name=full_name,
                    preferred_name=student_obj.preferred_name,
                    status=student_obj.status,
                    enrolled_at=student_obj.enrolled_at,
                    program_id=assoc.program_id,
                    program_code=prog_code,
                    program_name=prog_name,
                    department_id=assoc.department_id,
                    department_code=dept_code,
                    department_name=dept_name,
                    academic_year_id=assoc.academic_year_id,
                    academic_year_code=year_code,
                    cohort_label=assoc.cohort_label,
                    academic_status=assoc.academic_status,
                    created_at=student_obj.created_at,
                    updated_at=student_obj.updated_at,
                )
                for (
                    student_obj,
                    full_name,
                    assoc,
                    dept_code,
                    dept_name,
                    prog_code,
                    prog_name,
                    year_code,
                ) in rows
            ]
            return items, int(total)

    async def get_student(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        student_id: UUID,
    ) -> StudentDetailItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            detail, dept_id = await self._load_student_detail(
                db, tenant_id=tenant_ctx.tenant_id, student_id=student_id
            )
        await self._assert_department_scope(
            identity=identity,
            tenant_ctx=tenant_ctx,
            permission="sis.student.view",
            department_id=dept_id,
            resource_type="student",
            resource_id=str(student_id),
        )
        return detail

    async def get_student_academic_associations(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        student_id: UUID,
    ) -> list[StudentAcademicAssociationItem]:
        async with self._db.tenant_session(tenant_ctx) as db:
            _, dept_id = await self._load_student_detail(
                db, tenant_id=tenant_ctx.tenant_id, student_id=student_id
            )
        await self._assert_department_scope(
            identity=identity,
            tenant_ctx=tenant_ctx,
            permission="sis.academic.view",
            department_id=dept_id,
            resource_type="student",
            resource_id=str(student_id),
        )
        async with self._db.tenant_session(tenant_ctx) as db:
            return await self._load_associations(
                db, tenant_id=tenant_ctx.tenant_id, student_id=student_id
            )

    async def convert_approved_application(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        payload: StudentConvertRequest,
    ) -> StudentDetailItem:
        # 1. Read application + program department first so unauthorized scoped actors fail cleanly
        async with self._db.tenant_session(tenant_ctx) as db:
            pre_row = (
                await db.execute(
                    select(Application.id, Program.department_id)
                    .join(
                        Program,
                        (Program.tenant_id == Application.tenant_id)
                        & (Program.id == Application.program_id),
                    )
                    .where(
                        Application.tenant_id == tenant_ctx.tenant_id,
                        Application.id == payload.application_id,
                    )
                )
            ).one_or_none()
            if pre_row is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="APPLICATION_NOT_FOUND",
                    title="Application Not Found",
                    detail="Admission application not found in this university.",
                )
            dept_id = pre_row[1]

        await self._assert_department_scope(
            identity=identity,
            tenant_ctx=tenant_ctx,
            permission="sis.student.convert",
            department_id=dept_id,
            resource_type="application",
            resource_id=str(payload.application_id),
        )

        # 2. Single ACID transaction: lock application, check status & uniqueness,
        # allocate student number atomically, create student + academic association + audit.
        async with self._db.tenant_session(tenant_ctx) as db:
            locked = (
                await db.execute(
                    select(Application, AdmissionCycle, Applicant, Program)
                    .join(
                        AdmissionCycle,
                        (AdmissionCycle.tenant_id == Application.tenant_id)
                        & (AdmissionCycle.id == Application.cycle_id),
                    )
                    .join(
                        Applicant,
                        (Applicant.tenant_id == Application.tenant_id)
                        & (Applicant.id == Application.applicant_id),
                    )
                    .join(
                        Program,
                        (Program.tenant_id == Application.tenant_id)
                        & (Program.id == Application.program_id),
                    )
                    .where(
                        Application.tenant_id == tenant_ctx.tenant_id,
                        Application.id == payload.application_id,
                    )
                    .with_for_update(of=Application)
                )
            ).one_or_none()
            if locked is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="APPLICATION_NOT_FOUND",
                    title="Application Not Found",
                    detail="Admission application not found in this university.",
                )
            app_obj, cycle_obj, applicant_obj, program_obj = locked

            existing_student = (
                await db.execute(
                    select(Student.id, Student.student_number).where(
                        Student.tenant_id == tenant_ctx.tenant_id,
                        Student.admission_application_id == app_obj.id,
                    )
                )
            ).one_or_none()
            if existing_student is not None:
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="APPLICATION_ALREADY_CONVERTED",
                    title="Application Already Converted",
                    detail=(
                        f"Application {app_obj.application_number} has already been converted "
                        f"to student record {existing_student[1]}."
                    ),
                )

            if app_obj.status != "approved":
                raise CampusOSError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="APPLICATION_NOT_ELIGIBLE",
                    title="Application Not Eligible for Conversion",
                    detail=(
                        f"Only approved admission applications may be converted to student "
                        f"records (current status: '{app_obj.status}')."
                    ),
                )

            resolved_year_id = payload.academic_year_id or cycle_obj.academic_year_id
            year_obj, term_obj = await self._validate_year_and_term(
                db,
                tenant_id=tenant_ctx.tenant_id,
                academic_year_id=resolved_year_id,
                academic_term_id=payload.academic_term_id,
            )

            cohort_year = (
                year_obj.start_date.year if year_obj is not None else cycle_obj.start_date.year
            )
            cohort_key = str(cohort_year)
            cohort_label = year_obj.code if year_obj is not None else cohort_key

            if payload.user_id is not None:
                member_row = (
                    await db.execute(
                        select(InstitutionalMembership.id).where(
                            InstitutionalMembership.tenant_id == tenant_ctx.tenant_id,
                            InstitutionalMembership.user_id == payload.user_id,
                            InstitutionalMembership.status == "active",
                        )
                    )
                ).one_or_none()
                if member_row is None:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="STUDENT_USER_NOT_MEMBER",
                        title="Invalid Institutional User Link",
                        detail=(
                            "Target user must hold an active institutional membership "
                            "in this university before being linked to a student record."
                        ),
                    )
                existing_user_student = (
                    await db.execute(
                        select(Student.id, Student.student_number).where(
                            Student.tenant_id == tenant_ctx.tenant_id,
                            Student.user_id == payload.user_id,
                        )
                    )
                ).one_or_none()
                if existing_user_student is not None:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="STUDENT_USER_ALREADY_LINKED",
                        title="User Already Linked to Student Record",
                        detail=(
                            f"Target user is already linked to student record "
                            f"{existing_user_student[1]}."
                        ),
                    )

            # Atomic concurrency-safe sequence allocation (rolls back cleanly if insert fails)
            upsert_stmt = (
                pg_insert(StudentNumberCounter)
                .values(
                    tenant_id=tenant_ctx.tenant_id,
                    cohort_key=cohort_key,
                    last_seq=1,
                )
                .on_conflict_do_update(
                    index_elements=["tenant_id", "cohort_key"],
                    set_={
                        "last_seq": StudentNumberCounter.last_seq + 1,
                        "updated_at": text("now()"),
                    },
                )
                .returning(StudentNumberCounter.last_seq)
            )
            allocated_seq = (await db.execute(upsert_stmt)).scalar_one()
            student_number = f"STU-{cohort_year}-{int(allocated_seq):06d}"

            now = datetime.now(UTC)
            student = Student(
                tenant_id=tenant_ctx.tenant_id,
                student_number=student_number,
                admission_application_id=app_obj.id,
                applicant_id=applicant_obj.id,
                user_id=payload.user_id,
                preferred_name=_clean_optional_text(payload.preferred_name),
                institutional_email=payload.institutional_email,
                phone_number=applicant_obj.phone_number,
                emergency_contact_name=applicant_obj.guardian_name,
                emergency_contact_phone=applicant_obj.guardian_phone,
                status="enrolled",
                enrolled_at=now,
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(student)
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_sis_conflict(exc, fallback_detail="Failed to create student record.")

            assoc = StudentAcademicAssociation(
                tenant_id=tenant_ctx.tenant_id,
                student_id=student.id,
                department_id=program_obj.department_id,
                program_id=program_obj.id,
                academic_year_id=year_obj.id if year_obj else None,
                academic_term_id=term_obj.id if term_obj else None,
                cohort_label=cohort_label,
                academic_status="active",
                is_primary=True,
                effective_from=now.date(),
                notes=_clean_optional_text(payload.notes),
                created_by_user_id=identity.user_id,
                updated_by_user_id=identity.user_id,
            )
            db.add(assoc)
            try:
                await db.flush()
            except IntegrityError as exc:
                _raise_sis_conflict(
                    exc, fallback_detail="Failed to create student academic association."
                )

            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="sis.student.converted_from_application",
                resource_type="student",
                resource_id=str(student.id),
                reason=(
                    f"Converted application {app_obj.application_number} -> "
                    f"student {student_number}"
                ),
            )
            await db.flush()
            detail, _ = await self._load_student_detail(
                db, tenant_id=tenant_ctx.tenant_id, student_id=student.id
            )
            return detail

    async def update_student(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        student_id: UUID,
        payload: StudentUpdateRequest,
    ) -> StudentDetailItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            _, dept_id = await self._load_student_detail(
                db, tenant_id=tenant_ctx.tenant_id, student_id=student_id
            )
        await self._assert_department_scope(
            identity=identity,
            tenant_ctx=tenant_ctx,
            permission="sis.student.manage",
            department_id=dept_id,
            resource_type="student",
            resource_id=str(student_id),
        )

        async with self._db.tenant_session(tenant_ctx) as db:
            student_obj = (
                await db.execute(
                    select(Student)
                    .where(Student.tenant_id == tenant_ctx.tenant_id, Student.id == student_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if student_obj is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="STUDENT_NOT_FOUND",
                    title="Student Not Found",
                    detail="Student record not found in this university.",
                )

            changed_fields: list[str] = []
            if payload.status is not None:
                if payload.status not in _ALLOWED_STUDENT_TRANSITIONS[student_obj.status]:
                    raise CampusOSError(
                        status_code=status.HTTP_409_CONFLICT,
                        code="INVALID_STUDENT_STATUS_TRANSITION",
                        title="Invalid Student Status Transition",
                        detail=(
                            f"Cannot transition student status from '{student_obj.status}' "
                            f"to '{payload.status}'."
                        ),
                    )
                if payload.status != student_obj.status:
                    student_obj.status = payload.status
                    changed_fields.append("status")

            for text_field in ("preferred_name", "emergency_contact_name"):
                if text_field in payload.model_fields_set:
                    setattr(
                        student_obj,
                        text_field,
                        _clean_optional_text(getattr(payload, text_field)),
                    )
                    changed_fields.append(text_field)

            for direct_field in (
                "institutional_email",
                "phone_number",
                "emergency_contact_phone",
            ):
                if direct_field in payload.model_fields_set:
                    setattr(student_obj, direct_field, getattr(payload, direct_field))
                    changed_fields.append(direct_field)

            student_obj.updated_by_user_id = identity.user_id
            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="sis.student.updated",
                resource_type="student",
                resource_id=str(student_obj.id),
                reason=f"Updated student fields: {', '.join(changed_fields) or 'none'}",
            )
            await db.flush()
            detail, _ = await self._load_student_detail(
                db, tenant_id=tenant_ctx.tenant_id, student_id=student_obj.id
            )
            return detail

    async def update_student_academic_association(
        self,
        *,
        identity: UserIdentity,
        tenant_ctx: TenantContext,
        student_id: UUID,
        payload: StudentAcademicUpdateRequest,
    ) -> StudentDetailItem:
        async with self._db.tenant_session(tenant_ctx) as db:
            _, dept_id = await self._load_student_detail(
                db, tenant_id=tenant_ctx.tenant_id, student_id=student_id
            )
        await self._assert_department_scope(
            identity=identity,
            tenant_ctx=tenant_ctx,
            permission="sis.academic.manage",
            department_id=dept_id,
            resource_type="student",
            resource_id=str(student_id),
        )

        async with self._db.tenant_session(tenant_ctx) as db:
            assoc = (
                await db.execute(
                    select(StudentAcademicAssociation)
                    .where(
                        StudentAcademicAssociation.tenant_id == tenant_ctx.tenant_id,
                        StudentAcademicAssociation.student_id == student_id,
                        StudentAcademicAssociation.is_primary.is_(True),
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if assoc is None:
                raise CampusOSError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="STUDENT_ACADEMIC_ASSOC_NOT_FOUND",
                    title="Academic Association Not Found",
                    detail="Primary academic association not found for this student.",
                )

            next_year_id = (
                payload.academic_year_id
                if "academic_year_id" in payload.model_fields_set
                else assoc.academic_year_id
            )
            next_term_id = (
                payload.academic_term_id
                if "academic_term_id" in payload.model_fields_set
                else assoc.academic_term_id
            )
            if (
                "academic_year_id" in payload.model_fields_set
                and next_year_id is None
                and "academic_term_id" not in payload.model_fields_set
            ):
                next_term_id = None

            await self._validate_year_and_term(
                db,
                tenant_id=tenant_ctx.tenant_id,
                academic_year_id=next_year_id,
                academic_term_id=next_term_id,
            )

            assoc.academic_year_id = next_year_id
            assoc.academic_term_id = next_term_id
            if payload.cohort_label is not None:
                assoc.cohort_label = (
                    _clean_optional_text(payload.cohort_label) or assoc.cohort_label
                )
            if payload.academic_status is not None:
                assoc.academic_status = payload.academic_status
            if "notes" in payload.model_fields_set:
                assoc.notes = _clean_optional_text(payload.notes)
            assoc.updated_by_user_id = identity.user_id

            _audit(
                db,
                tenant_id=tenant_ctx.tenant_id,
                actor_user_id=identity.user_id,
                membership_id=identity.membership_id,
                action="sis.academic_association.updated",
                resource_type="student",
                resource_id=str(student_id),
                reason="Updated primary student academic association",
            )
            await db.flush()
            detail, _ = await self._load_student_detail(
                db, tenant_id=tenant_ctx.tenant_id, student_id=student_id
            )
            return detail
